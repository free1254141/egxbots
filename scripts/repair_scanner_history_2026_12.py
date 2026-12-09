"""Repair historical Fast-Scanner signal data so published KPIs are honest.

What it fixes (idempotent, backs up first):
1. Every closed signal keeps its raw `entry_price` AND gets `signal_price` for audit.
2. Adds `net_return_pct` = gross return - 0.5% round-trip slippage.
3. Adds a delivery verdict from the immutable `scanner_dispatch_log`:
   delivered / not_delivered / unconfirmed / legacy_unknown.
4. Deduplicates closed rows by (symbol, exit_date, scanner_type).
5. Adds the documented provider delay + max entry price to published intraday
   short-swing entries in the immutable ledger.
6. Recomputes `signals_kpis` with the engine's own function.

Usage:
    python scripts/repair_scanner_history_2026_12.py            # dry run + backups
    python scripts/repair_scanner_history_2026_12.py --apply     # write changes
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from datetime import datetime, timezone

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from api.scanner_alerts_engine import (  # noqa: E402
    BOT_STATE_KEY,
    SLIPPAGE_PCT,
    TV_DATA_DELAY_SECONDS,
    compute_scanner_signals_kpis,
)

TMP_DIR = os.path.join(ROOT, "tmp")
LEDGER_KEY = "short_swings_published_signals"
MAX_INTRADAY_ENTRY_PCT = 0.5

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

try:
    from dotenv import load_dotenv

    load_dotenv(os.path.join(ROOT, ".env"))
except Exception:
    pass


def _client():
    url = (os.getenv("SUPABASE_URL") or "").rstrip("/")
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or ""
    if not url or not key:
        raise SystemExit("SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY missing")
    return url, {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}


URL, HEADERS = _client()


def _get(table: str, params: dict):
    resp = requests.get(f"{URL}/rest/v1/{table}", headers=HEADERS, params=params, timeout=30)
    resp.raise_for_status()
    return resp.json()


def _patch(table: str, params: dict, payload: dict):
    resp = requests.patch(f"{URL}/rest/v1/{table}", headers=HEADERS, params=params, json=payload, timeout=30)
    resp.raise_for_status()
    return resp.status_code


def _dump(name: str, data) -> str:
    os.makedirs(TMP_DIR, exist_ok=True)
    path = os.path.join(TMP_DIR, name)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=1)
    return path


def _delivery_index(dispatch_rows):
    """(date, symbol) -> verdict from the immutable dispatch ledger."""
    delivered, touched, unconfirmed = set(), set(), set()
    for row in dispatch_rows:
        if str(row.get("category") or "") != "intraday_scan":
            continue
        date = str(row.get("dispatch_date") or "")[:10]
        status = str(row.get("status") or "")
        for raw in row.get("symbols") or []:
            symbol = str(raw or "").upper().split(".")[0]
            if not symbol:
                continue
            touched.add((date, symbol))
            if status == "delivered":
                delivered.add((date, symbol))
            else:
                unconfirmed.add((date, symbol))
    first_date = min((d for d, _ in touched), default="")
    return delivered, touched, unconfirmed, first_date


def _delivery_verdict(signal, delivered, touched, unconfirmed, first_date) -> str:
    date = str(signal.get("entry_date") or "")[:10]
    symbol = str(signal.get("symbol") or "").upper().split(".")[0]
    if (date, symbol) in delivered:
        return "delivered"
    if (date, symbol) in unconfirmed:
        return "unconfirmed"
    if first_date and date >= first_date:
        return "not_delivered"
    return "legacy_unknown"


def _repair_closed(closed, delivered, touched, unconfirmed, first_date):
    fixed, seen = [], set()
    duplicates = 0
    for signal in closed:
        key = (str(signal.get("symbol") or "").upper(), str(signal.get("exit_date") or ""), signal.get("scanner_type"))
        if key in seen:
            duplicates += 1
            continue
        seen.add(key)
        row = dict(signal)
        gross = row.get("return_pct")
        if gross is not None:
            row["return_pct"] = round(float(gross), 2)
            row["net_return_pct"] = round(float(gross) - SLIPPAGE_PCT, 2)
        # Raw signal price stays untouched; signal_price is the audit copy.
        row.setdefault("signal_price", row.get("entry_price"))
        verdict = _delivery_verdict(row, delivered, touched, unconfirmed, first_date)
        row["delivery_status"] = verdict
        row["delivered"] = True if verdict == "delivered" else (False if verdict in ("not_delivered", "unconfirmed") else None)
        row["kpi_counted"] = verdict != "not_delivered" and verdict != "unconfirmed"
        fixed.append(row)
    return fixed, duplicates


def _repair_ledger(ledger_row):
    payload = (ledger_row or {}).get("payload") or {}
    signals = payload.get("signals") or {}
    changed = 0
    repaired = {}
    for key, signal in signals.items():
        row = dict(signal)
        if row.get("entry_kind") == "intraday_observed" or row.get("entry_mode") == "intraday":
            price = float(row.get("entry_price") or row.get("reference_close") or 0.0)
            if price > 0:
                max_entry = round(price * (1 + MAX_INTRADAY_ENTRY_PCT / 100.0), 3)
                if row.get("max_entry_price") != max_entry:
                    changed += 1
                row["entry_price"] = price
                row["reference_close"] = price
                row["max_entry_price"] = max_entry
                row["max_entry_pct"] = MAX_INTRADAY_ENTRY_PCT
                row.setdefault("data_delay_seconds", TV_DATA_DELAY_SECONDS)
                row.setdefault("price_source", "tradingview_delayed_900")
        repaired[key] = row
    return {"signals": repaired}, changed


def _metric_table(before_kpis, after_kpis):
    rows = [
        ("عدد الإشارات المغلقة", "total_closed", "{:d}"),
        ("الإشارات المحتسبة فعلياً", "counted_closed", "{:d}"),
        ("نسبة النجاح الإجمالية %", "win_rate_pct", "{:.1f}"),
        ("نسبة النجاح الصارمة %", "strict_win_rate_pct", "{:.1f}"),
        ("متوسط العائد الإجمالي %", "avg_return_pct", "{:+.2f}"),
        ("عامل الربح الإجمالي", "profit_factor", "{:.2f}"),
        ("العائد الصافي (بعد 0.5%) %", "net_avg_return_pct", "{:+.2f}"),
        ("نسبة النجاح الصافية %", "net_win_rate_pct", "{:.1f}"),
        ("عامل الربح الصافي", "net_profit_factor", "{:.2f}"),
    ]
    print("\n| المقياس | قبل | بعد |")
    print("|---|---|---|")
    for label, key, fmt in rows:
        before = before_kpis.get(key)
        after = after_kpis.get(key)
        b = fmt.format(before) if isinstance(before, (int, float)) else "—"
        a = fmt.format(after) if isinstance(after, (int, float)) else "—"
        print(f"| {label} | {b} | {a} |")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="write repaired data back to Supabase")
    args = parser.parse_args()

    state_rows = _get("bot_states", {"bot_id": f"eq.{BOT_STATE_KEY}", "select": "*"})
    if not state_rows:
        raise SystemExit("scanner_alerts state row not found")
    state_row = state_rows[0]
    state = state_row.get("state") or {}

    ledger_rows = _get("short_swing_checkpoints", {"checkpoint_key": f"eq.{LEDGER_KEY}", "select": "*"})
    ledger_row = ledger_rows[0] if ledger_rows else None

    dispatch_rows = _get(
        "scanner_dispatch_log",
        {
            "select": "dispatch_date,category,symbols,status,message_id,created_at",
            "order": "created_at.asc",
            "limit": "2000",
        },
    )

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    print("backup:", _dump(f"repair_backup_scanner_state_{stamp}.json", state_row))
    print("backup:", _dump(f"repair_backup_published_ledger_{stamp}.json", ledger_row or {}))
    print("backup:", _dump(f"repair_backup_dispatch_log_{stamp}.json", dispatch_rows))

    delivered, touched, unconfirmed, first_date = _delivery_index(dispatch_rows)
    closed = list(state.get("closed_signals") or [])
    active = list(state.get("active_signals") or [])
    before_kpis = compute_scanner_signals_kpis(closed, active)

    repaired_closed, duplicates = _repair_closed(closed, delivered, touched, unconfirmed, first_date)
    after_kpis = compute_scanner_signals_kpis(repaired_closed, active)

    verdicts = Counter(row["delivery_status"] for row in repaired_closed)
    print(f"\nclosed={len(closed)} duplicates_removed={duplicates} verdicts={dict(verdicts)}")
    print(f"first_dispatch_date={first_date} slippage={SLIPPAGE_PCT}%")

    repaired_ledger, ledger_changed = _repair_ledger(ledger_row)
    print(f"published ledger rows repaired: {ledger_changed}")

    _metric_table(before_kpis, after_kpis)

    if not args.apply:
        print("\nDRY RUN — nothing written. Re-run with --apply to persist.")
        return 0

    new_state = dict(state)
    new_state["closed_signals"] = repaired_closed
    new_state["signals_kpis"] = after_kpis
    new_state["data_quality"] = {
        "repaired_at": datetime.now(timezone.utc).isoformat(),
        "slippage_pct": SLIPPAGE_PCT,
        "delivery_verdicts": dict(verdicts),
        "duplicates_removed": duplicates,
        "provider_delay_seconds": TV_DATA_DELAY_SECONDS,
    }
    _patch(
        "bot_states",
        {"bot_id": f"eq.{BOT_STATE_KEY}"},
        {"state": new_state, "updated_at": datetime.now(timezone.utc).isoformat()},
    )
    if ledger_row and ledger_changed:
        _patch(
            "short_swing_checkpoints",
            {"checkpoint_key": f"eq.{LEDGER_KEY}"},
            {"payload": repaired_ledger, "computed_at": datetime.now(timezone.utc).isoformat()},
        )
    print("\nAPPLIED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
