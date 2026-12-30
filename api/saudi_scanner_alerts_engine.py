"""
Native Python Intraday Scanner Alerts Engine for Saudi Market (TASI / Tadawul).
Mirrors EGX scanner_alerts_engine (System 3 — Fast Scanner) with:
- Tadawul hours (Sun-Thu 10:00-15:00 Asia/Riyadh) via is_saudi_session
- SAUDI_SCANNER_PROFILES (volume_surge, breakout, rsi_oversold) & breadth-adaptive gate
- Active/Closed signal lifecycle (T1, T2, Breakeven lock, Stop-Loss, Max Sessions)
- Durable storage in SAUDI_SUPABASE.market_cache (saudi_scanner_alerts_live_v2 + saudi_scanner_state_live_v2)
- VIP-ONLY Telegram alerts in SAR (ر.س) to SAUDI_TELEGRAM_PRO_CHAT_ID (NO Free channel).
"""
from __future__ import annotations

import datetime as dt
import time
from typing import Any, Dict, List, Optional, Set, Tuple
from zoneinfo import ZoneInfo

from api.agentic_chat.intraday_volume import resolve_intraday_r_vol
from api.saudi_trading_calendar import is_saudi_session
from api.saudi_signal_provenance import (
    FAST_LEGACY_PUBLIC_KEY, FAST_LEGACY_STATE_KEY, FAST_LIVE_ORIGIN,
    FAST_PUBLIC_KEY as PUBLIC_CACHE_KEY, FAST_STATE_KEY as STATE_CACHE_KEY,
    MEDIUM_PROVENANCE_COLUMN, MEDIUM_PUBLISHED_KIND, filter_fast_live_payload,
    fast_signal_published, parsed_aware_timestamp, telegram_message_id,
)
from api.scanner_alerts_engine import (
    SAUDI_SCANNER_PROFILES,
    TV_DATA_DELAY_SECONDS,
    TV_PRICE_SOURCE,
    TV_PROVIDER,
    _fetch_live_tv_market_snapshot,
    _filter_runaway_live_gap_candidates,
    _merge_live_tv_snapshot_into_latest,
    calculate_trade_plan,
    compute_scanner_signals_kpis,
    evaluate_scanner_candidates,
    resolve_confirmed_action_dates_for_active,
    step_scanner_lifecycle,
)
from api.web_origin import get_web_origin

RIYADH_TZ = ZoneInfo("Asia/Riyadh")
SAUDI_COUNTRY = "Saudi Arabia"


def get_riyadh_now() -> Dict[str, Any]:
    now = dt.datetime.now(RIYADH_TZ)
    total_minutes = now.hour * 60 + now.minute
    is_trading_day = is_saudi_session(now)
    # Tadawul regular session: 10:00 (600) .. 15:00 (900)
    is_trading_hours = is_trading_day and (600 <= total_minutes <= 900)
    return {
        "now": now,
        "date_str": now.date().isoformat(),
        "time_str": now.strftime("%H:%M"),
        "is_trading_day": is_trading_day,
        "is_trading_hours": is_trading_hours,
    }


def _read_cache(sb, cache_key: str, *, strict=False) -> Dict[str, Any]:
    try:
        res = (
            sb.table("market_cache")
            .select("payload")
            .eq("cache_key", cache_key)
            .eq("country", SAUDI_COUNTRY)
            .limit(1)
            .execute()
        )
        data = getattr(res, "data", None)
        row = data[0] if isinstance(data, list) and data else data
        if isinstance(row, dict) and isinstance(row.get("payload"), dict):
            return dict(row["payload"])
        if strict and row:
            raise ValueError("invalid Saudi scanner state payload")
    except Exception:
        if strict:
            raise
    return {}


def _write_cache(sb, cache_key: str, payload: Dict[str, Any]) -> None:
    sb.table("market_cache").upsert(
        {
            "cache_key": cache_key,
            "country": SAUDI_COUNTRY,
            "payload": payload,
            "computed_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        },
        on_conflict="cache_key,country",
    ).execute()


def _load_saudi_cross_system_open_symbols(sb) -> Set[str]:
    """Collect symbols currently open in Saudi System 1 (scan_results) or System 2 (Short Swings)."""
    blocked: Set[str] = set()
    if sb is None:
        return blocked
    try:
        res = (
            sb.table("scan_results")
            .select("symbol")
            .eq("exchange", "TADAWUL")
            .eq("is_public", True)
            .eq("status", "open")
            .eq(MEDIUM_PROVENANCE_COLUMN, MEDIUM_PUBLISHED_KIND)
            .limit(50)
            .execute()
        )
        for row in res.data or []:
            sym = str(row.get("symbol") or "").strip().split(".")[0].upper()
            if sym:
                blocked.add(sym)
    except Exception as exc:
        print(f"[SAUDI-SCANNER] cross-system scan_results check skipped: {exc}")

    try:
        swings_payload = _read_cache(sb, "saudi_short_swings_v1")
        for t in swings_payload.get("active_trades") or []:
            if not isinstance(t, dict) or t.get("published") is not True:
                continue
            sym = str(t.get("symbol") or "").strip().split(".")[0].upper()
            if sym:
                blocked.add(sym)
    except Exception as exc:
        print(f"[SAUDI-SCANNER] cross-system short_swings check skipped: {exc}")
    return blocked


def _send_saudi_vip_html(text: str, chat_id: Optional[str] = None, dry_run: bool = False) -> Dict[str, Any]:
    from api.saudi_telegram_dispatch import _send_telegram_message

    return _send_telegram_message(text=text, chat_id=chat_id, parse_mode="HTML", dry_run=dry_run)


def _build_riyadh_datetime(riyadh: Dict[str, Any]) -> dt.datetime:
    """Build a Riyadh-timezone-aware datetime defensively from get_riyadh_now() fields."""
    raw_now = riyadh.get("now")
    if isinstance(raw_now, dt.datetime):
        return raw_now.replace(tzinfo=RIYADH_TZ) if raw_now.tzinfo is None else raw_now.astimezone(RIYADH_TZ)
    date_str = str(riyadh.get("date_str") or "")[:10]
    time_str = str(riyadh.get("time_str") or "")[:5]
    try:
        if len(date_str) == 10 and len(time_str) == 5 and ":" in time_str:
            hour, minute = [int(p) for p in time_str.split(":", 1)]
            base_dt = dt.datetime.strptime(date_str, "%Y-%m-%d")
            return dt.datetime(base_dt.year, base_dt.month, base_dt.day, hour, minute, tzinfo=RIYADH_TZ)
    except Exception:
        pass
    return dt.datetime.now(RIYADH_TZ)


def _fetch_live_saudi_market_snapshot(
    limit: int = 450,
    meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Dict[str, float]]:
    """Fetch a single batch live Tadawul (KSA) snapshot from TradingView Screener."""
    return _fetch_live_tv_market_snapshot("ksa", limit=limit, meta=meta)


def _merge_live_saudi_snapshot_into_latest(
    latest_by_symbol: Dict[str, Dict[str, Any]],
    live_snapshot: Dict[str, Dict[str, float]],
    *,
    riyadh_now: Optional[dt.datetime] = None,
    today_str: Optional[str] = None,
    is_trading_hours: bool = False,
    data_delay_seconds: int = TV_DATA_DELAY_SECONDS,
    price_as_of: Optional[str] = None,
) -> Tuple[Dict[str, Dict[str, Any]], int]:
    """Overlay live TradingView KSA quotes/volume onto baseline DB indicators with intraday pacing."""
    return _merge_live_tv_snapshot_into_latest(
        latest_by_symbol,
        live_snapshot,
        exchange="TADAWUL",
        now_dt=riyadh_now,
        today_str=today_str,
        is_trading_hours=is_trading_hours,
        data_delay_seconds=data_delay_seconds,
        price_as_of=price_as_of,
    )


def _build_latest_saudi_map(
    ind_rows: List[Dict[str, Any]],
    price_map: Dict[str, Dict[str, float]],
    as_of_date: str,
) -> Dict[str, Dict[str, Any]]:
    """Combine DB technical indicators and daily/intraday OHLCV prices into scanner input map."""
    latest_by_symbol: Dict[str, Dict[str, Any]] = {}
    for r in ind_rows:
        sym = str(r.get("symbol") or "").strip().split(".")[0]
        if not sym:
            continue
        r_date = str(r.get("date") or "")[:10]
        if r_date and r_date != as_of_date:
            continue
        prev = latest_by_symbol.get(sym)
        if prev and r_date and prev.get("_date", "") > r_date:
            continue
        p_info = price_map.get(sym, {})
        c_val = float(p_info.get("close") or r.get("close") or 0.0)
        if c_val <= 0:
            continue
        vol_val = float(p_info.get("volume") or r.get("volume") or 0.0)
        vol_sma20 = float(r.get("vol_sma20") or 0.0)
        chg_pct = float(r.get("change_pct") or 0.0)
        r_vol = float(r.get("r_vol") or 1.0)
        if p_info:
            r_close = float(r.get("close") or 0.0)
            denom = 1.0 + (chg_pct / 100.0)
            if r_close > 0 and denom > 0:
                prev_close = r_close / denom
                if prev_close > 0:
                    chg_pct = round(((c_val / prev_close) - 1.0) * 100.0, 4)
            if vol_sma20 > 0 and vol_val > 0:
                r_vol = round(vol_val / vol_sma20, 4)
        latest_by_symbol[sym] = {
            "_date": r_date,
            "symbol": sym,
            "close": c_val,
            "change_pct": chg_pct,
            "volume": vol_val,
            "vol_sma20": vol_sma20,
            "r_vol": r_vol,
            "rsi_14": float(r.get("rsi_14") or 50.0),
            "ema_10": 0.0,
            "ema_20": float(r.get("ema_20") or 0.0),
            "ema_50": float(r.get("ema_50") or 0.0),
            "bb_upper": float(r.get("bb_upper") or 0.0),
            "open": p_info.get("open", c_val),
            "high": p_info.get("high", c_val),
            "low": p_info.get("low", c_val),
        }
    return latest_by_symbol


def _load_saudi_price_map(sb, price_date: str) -> Dict[str, Dict[str, float]]:
    price_res = (
        sb.table("stock_prices")
        .select("symbol,open,high,low,close,volume")
        .eq("exchange", "TADAWUL")
        .eq("date", price_date)
        .limit(350)
        .execute()
    )
    price_map: Dict[str, Dict[str, float]] = {}
    for p in price_res.data or []:
        sym = str(p.get("symbol") or "").strip().split(".")[0]
        if sym:
            c = float(p.get("close") or 0.0)
            price_map[sym] = {
                "open": float(p.get("open") or c),
                "high": float(p.get("high") or c),
                "low": float(p.get("low") or c),
                "close": c,
                "volume": float(p.get("volume") or 0.0),
            }
    return price_map


def execute_saudi_scanner_alerts_native(
    force: bool = False,
    force_dispatch: bool = False,
    refresh_prices: bool = True,
    dry_run: bool = False,
    sb=None,
    chat_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Run Saudi intraday scanner (System 3) and send VIP-only SAR alerts."""
    start_ts = time.time()
    riyadh = get_riyadh_now()
    riyadh_now_dt = _build_riyadh_datetime(riyadh)
    if sb is None:
        from api.saudi_telegram_dispatch import get_saudi_supabase
        sb = get_saudi_supabase()

    # v2 state is authoritative, including deliberately empty lists. Read old keys
    # only on first access; never overwrite them or use synthetic rows as live.
    try:
        state = _read_cache(sb, STATE_CACHE_KEY, strict=True)
        if not state:
            old_state = _read_cache(sb, FAST_LEGACY_STATE_KEY, strict=True)
            old_public = _read_cache(sb, FAST_LEGACY_PUBLIC_KEY, strict=True)
            state_live = filter_fast_live_payload(old_state, published_only=False)
            public_live = filter_fast_live_payload(old_public, published_only=False)
            old_state_at = parsed_aware_timestamp((state_live["last_scan"] or {}).get("timestamp"))
            old_public_at = parsed_aware_timestamp((public_live["last_scan"] or {}).get("timestamp"))
            use_public = old_public_at is not None and (old_state_at is None or old_public_at > old_state_at)
            recovered = public_live if use_public else state_live
            state = {
                **recovered,
                **{k: old_state[k] for k in ("is_active", "market_hours_only", "sent_today") if k in old_state},
            }
        state = filter_fast_live_payload(state, published_only=False)
    except Exception:
        return {"ok": False, "error": "Saudi scanner state unavailable; no edits or dispatch attempted"}
    if not state.get("is_active", True) and not force:
        return {"ok": False, "skipped": True, "reason": "saudi scanner disabled"}
    if state.get("market_hours_only", True) and not riyadh["is_trading_hours"] and not force:
        return {"ok": False, "skipped": True, "reason": "outside tadawul hours", "riyadh_time": riyadh["time_str"]}

    # Load indicators & prices from SAUDI_SUPABASE (newest date first)
    ind_res = (
        sb.table("stock_technical_indicators")
        .select("symbol,date,close,change_pct,volume,vol_sma20,r_vol,rsi_14,bb_upper,ema_20,ema_50")
        .eq("exchange", "TADAWUL")
        .order("date", desc=True)
        .limit(350)
        .execute()
    )
    ind_rows = list(ind_res.data or [])
    if not ind_rows:
        return {"ok": False, "error": "No TADAWUL technical indicators found"}

    as_of_date = max(str(r.get("date") or "")[:10] for r in ind_rows if r.get("date")) or riyadh["date_str"]
    price_map = _load_saudi_price_map(sb, as_of_date)
    latest_by_symbol = _build_latest_saudi_map(ind_rows, price_map, as_of_date)

    # Overlay live TradingView KSA batch quotes & volume during trading hours (or forced scans)
    live_snapshot: Dict[str, Dict[str, float]] = {}
    live_meta: Dict[str, Any] = {}
    live_overlay_count = 0
    if riyadh["is_trading_hours"] or force:
        live_snapshot = _fetch_live_saudi_market_snapshot(meta=live_meta)
        if live_snapshot:
            latest_by_symbol, live_overlay_count = _merge_live_saudi_snapshot_into_latest(
                latest_by_symbol,
                live_snapshot,
                riyadh_now=riyadh_now_dt,
                today_str=riyadh["date_str"],
                is_trading_hours=bool(riyadh["is_trading_hours"]),
                data_delay_seconds=int(live_meta.get("data_delay_seconds") or TV_DATA_DELAY_SECONDS),
                price_as_of=live_meta.get("price_as_of"),
            )

    min_live_required = 50 if len(latest_by_symbol) >= 80 else max(1, len(latest_by_symbol) // 2)
    live_overlay_applied = bool(live_snapshot and live_overlay_count >= min_live_required)

    # Fallback intraday Yahoo/TV sync only when live batch overlay did not cover the market
    if refresh_prices and not dry_run and riyadh["is_trading_hours"] and not live_overlay_applied:
        try:
            from api.saudi_price_sync import sync_saudi_daily_prices
            sync_saudi_daily_prices(phase="intraday", lookback_days=3, sb=sb)
            price_map = _load_saudi_price_map(sb, as_of_date)
            if price_map:
                latest_by_symbol = _build_latest_saudi_map(ind_rows, price_map, as_of_date)
        except Exception as sync_exc:
            print(f"[SAUDI-SCANNER] Intraday price sync warning: {sync_exc}")

    # Apply Bayesian intraday volume pacing on DB fallback during live session hours
    if not live_overlay_applied and riyadh["is_trading_hours"] and as_of_date == riyadh["date_str"]:
        for row in latest_by_symbol.values():
            raw_r_vol = float(row.get("r_vol") or 0.0)
            vol_val = float(row.get("volume") or 0.0)
            row["raw_r_vol"] = raw_r_vol
            row["r_vol_mode"] = "eod"
            if raw_r_vol >= 0.20 and vol_val >= 25_000:
                paced = resolve_intraday_r_vol(
                    raw_r_vol,
                    riyadh["date_str"],
                    exchange="TADAWUL",
                    prev_r_vol=None,
                    now_dt=riyadh_now_dt,
                )
                if paced.get("r_vol_mode") == "intraday_paced" and paced.get("effective_r_vol") is not None:
                    row["r_vol"] = float(paced["effective_r_vol"])
                    row["r_vol_mode"] = "intraday_paced"

    effective_as_of_date = riyadh["date_str"] if live_overlay_applied else as_of_date
    data_source = TV_PRICE_SOURCE if live_overlay_applied else "supabase_indicators"
    data_delay_seconds = int(live_meta.get("data_delay_seconds") or TV_DATA_DELAY_SECONDS)
    price_as_of = live_meta.get("price_as_of")

    sent_today = state.get("sent_today") or {}
    if sent_today.get("date") != riyadh["date_str"]:
        sent_today = {"date": riyadh["date_str"], "sent_keys": []}
    sent_keys: Set[str] = set(sent_today.get("sent_keys") or [])

    market_status = _read_cache(sb, f"market_status_{SAUDI_COUNTRY}")
    regime = str(market_status.get("regime") or "neutral").lower()
    regime_blocked = regime == "panic"
    cross_open_syms = _load_saudi_cross_system_open_symbols(sb)
    has_today_data = effective_as_of_date == riyadh["date_str"]
    allow_new_entries = bool((force or (has_today_data and riyadh["time_str"] < "14:50")) and (force or not regime_blocked))
    if live_overlay_applied and as_of_date != riyadh["date_str"]:
        eval_universe = {sym: row for sym, row in latest_by_symbol.items() if row.get("is_live_overlay")}
    else:
        eval_universe = latest_by_symbol

    eval_res = evaluate_scanner_candidates(
        eval_universe,
        sent_keys=sent_keys,
        force=force,
        limit_per_category=2,
        exchange="TADAWUL",
        blocked_symbols=cross_open_syms,
        market_downtrend=regime_blocked,
    )
    final_vol = eval_res["final_vol"] if allow_new_entries else []
    final_bo = eval_res["final_bo"] if allow_new_entries else []
    final_os = eval_res["final_os"] if allow_new_entries else []
    if allow_new_entries and not force and live_overlay_applied and (final_vol or final_bo or final_os):
        cand_syms = [c["symbol"] for c in (final_vol + final_bo + final_os) if c.get("symbol")]
        live_quotes = {sym: float(live_snapshot[sym]["close"]) for sym in cand_syms if sym in live_snapshot}
        final_vol = _filter_runaway_live_gap_candidates(final_vol, live_quotes, latest_by_symbol)
        final_bo = _filter_runaway_live_gap_candidates(final_bo, live_quotes, latest_by_symbol)
        final_os = _filter_runaway_live_gap_candidates(final_os, live_quotes, latest_by_symbol)

    # Unified causal lifecycle shared with EGX & Saudi Systems Parity (no entry-day OHLC leakage)
    current_active = state["active_signals"]
    current_closed = state["closed_signals"]
    prev_active_ids = {str(s.get("id") or f"{s.get('symbol')}_{s.get('entry_date')}_{s.get('scanner_type')}") for s in current_active}
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    confirmed_action_dates = resolve_confirmed_action_dates_for_active(
        sb,
        current_active,
        latest_by_symbol,
        as_of_date=effective_as_of_date,
        action_date=riyadh["date_str"],
        exchange="TADAWUL",
    )

    (
        still_active,
        current_closed,
        hit_target_signals,
        stopped_out_signals,
    ) = step_scanner_lifecycle(
        current_active,
        current_closed,
        latest_by_symbol,
        final_vol=final_vol,
        final_bo=final_bo,
        final_os=final_os,
        as_of_date=effective_as_of_date,
        action_date=riyadh["date_str"],
        action_time=riyadh["time_str"],
        now_iso=now_iso,
        causal_be_prev_only=False,
        intraday_live=True,
        allow_new_entries=allow_new_entries,
        exchange="TADAWUL",
        confirmed_action_dates=confirmed_action_dates,
        blocked_symbols=cross_open_syms,
        data_delay_seconds=data_delay_seconds,
        price_as_of=price_as_of,
        price_source=data_source,
        # Tadawul closes at 15:00 Riyadh; 14:00 leaves the same ~60-minute buffer
        # that 13:30 gives the EGX session.
        late_signal_cutoff="14:00",
    )

    newly_hit_targets = [s for s in hit_target_signals if s.get("exit_date") == riyadh["date_str"] and fast_signal_published(s)]
    newly_hit_stops = [s for s in stopped_out_signals if s.get("exit_date") == riyadh["date_str"] and fast_signal_published(s)]
    new_signals: List[Dict[str, Any]] = []
    for sig in still_active:
        sig_id = str(sig.get("id") or f"{sig.get('symbol')}_{sig.get('entry_date')}_{sig.get('scanner_type')}")
        if sig_id not in prev_active_ids and sig.get("entry_date") == riyadh["date_str"]:
            sig["signal_origin"] = FAST_LIVE_ORIGIN
            prof = SAUDI_SCANNER_PROFILES.get(sig.get("scanner_type") or "volume_surge", SAUDI_SCANNER_PROFILES["volume_surge"])
            plan = calculate_trade_plan(float(sig.get("entry_price") or 0.0), sig.get("scanner_type") or "volume_surge", exchange="TADAWUL")
            live_sym = latest_by_symbol.get(str(sig.get("symbol") or ""), {})
            new_signals.append(
                {
                    **sig,
                    "title_ar": prof["title_ar"],
                    "r_vol": round(float(live_sym.get("r_vol") or 1.0), 2),
                    "target_2": sig.get("target_2") or plan["target_2"],
                }
            )

    origin = get_web_origin()
    alerts_dispatched = 0

    # VIP-ONLY Telegram Dispatch (Strictly NO Free channel for Saudi)
    if newly_hit_targets:
        lines = ["🇸🇦 🎯 <b>تحقيق هدف / تأمين أرباح — الرادار اللحظي تداول VIP</b>", f"📅 <code>{as_of_date}</code>", "━━━━━━━━━━━━━━━━━━━━"]
        for s in newly_hit_targets:
            is_be = bool(s.get("is_breakeven"))
            badge = "🛡️" if is_be else "🟢"
            label = " (حماية أرباح / وقف التعادل)" if is_be else ""
            lines.append(
                f"{badge} <b>{s['symbol']}</b>{label} | الدخول: {s['entry_price']:.2f} ر.س → الخروج: {s['exit_price']:.2f} ر.س (<b>{s['return_pct']:+.2f}%</b>)"
            )
        lines.append(f"\n📲 <a href=\"{origin}/scanner/backtests?market=sa&tab=fast_scanner\">لوحة الرادار اللحظي تداول</a>")
        if not dry_run and telegram_message_id(_send_saudi_vip_html("\n".join(lines), chat_id=chat_id)):
            alerts_dispatched += 1

    if newly_hit_stops:
        lines = ["🇸🇦 🛑 <b>تفعيل وقف الخسارة — الرادار اللحظي تداول VIP</b>", f"📅 <code>{as_of_date}</code>", "━━━━━━━━━━━━━━━━━━━━"]
        for s in newly_hit_stops:
            lines.append(
                f"🔴 <b>{s['symbol']}</b> | الدخول: {s['entry_price']:.2f} ر.س → الوقف: {s['exit_price']:.2f} ر.س (<b>{s['return_pct']:+.2f}%</b>)"
            )
        lines.append(f"\n📲 <a href=\"{origin}/scanner/backtests?market=sa&tab=fast_scanner\">مراجعة السجل اللحظي تداول</a>")
        if not dry_run and telegram_message_id(_send_saudi_vip_html("\n".join(lines), chat_id=chat_id)):
            alerts_dispatched += 1

    if new_signals:
        lines = [
            "🇸🇦 ⚡ <b>رادار المضاربة — تداول VIP</b>",
            f"📅 <code>{as_of_date} {riyadh['time_str']} الرياض</code>",
            "🕒 <b>مصدر السعر:</b> TradingView — متأخر ~15 دقيقة عن تداول، فالسعر الحالي قد يختلف.",
            "━━━━━━━━━━━━━━━━━━━━",
        ]
        for s in new_signals:
            plan = calculate_trade_plan(float(s["entry_price"]), s.get("scanner_type") or "volume_surge", exchange="TADAWUL")
            lines.append(
                f"🔹 <b>{s['symbol']}</b> ({s['title_ar']}) — سيولة نسبية <b>{s['r_vol']}x</b>"
            )
            lines.append(
                f"   💵 الدخول: <b>{s['entry_price']:.2f} ر.س</b> | 🎯 هدف 1: {s['target_1']:.2f} | هدف 2: {s['target_2']:.2f} | 🛑 وقف: {s['stop_loss']:.2f} ر.س"
            )
            lines.append(
                f"   ⛔ أقصى سعر دخول: <b>{plan['max_entry_price']:.2f} ر.س</b> (+0.5%) — فوقه لا تُنفَّذ"
            )
            if s.get("is_extended_from_open"):
                lines.append(
                    f"   ⚠️ ممتد +{float(s.get('distance_from_open_pct') or 0):.1f}% عن الافتتاح — لا تطارده"
                )
            if s.get("is_late_session"):
                lines.append("   🌙 إشارة متأخرة: <b>للمتابعة في الجلسة القادمة</b>")
        lines.extend(
            [
                "\n━━━━━━━━━━━━━━━━━━━━",
                f"📲 <a href=\"{origin}/scanner/backtests?market=sa&tab=fast_scanner\">فتح رادار السوق السعودي</a>",
            ]
        )
        message_id = None if dry_run else telegram_message_id(_send_saudi_vip_html("\n".join(lines), chat_id=chat_id))
        if message_id is not None:
            alerts_dispatched += 1
            delivered_ids = {str(s.get("id") or f"{s.get('symbol')}_{s.get('entry_date')}_{s.get('scanner_type')}") for s in new_signals}
            accepted_at = dt.datetime.now(dt.timezone.utc).isoformat()
            for active_sig in still_active:
                active_id = str(active_sig.get("id") or f"{active_sig.get('symbol')}_{active_sig.get('entry_date')}_{active_sig.get('scanner_type')}")
                if active_id in delivered_ids:
                    active_sig.update(delivered=True, delivered_at=accepted_at, delivered_message_id=message_id)
            for s in new_signals:
                sym = s.get("symbol")
                if sym:
                    sent_keys.add(f"{sym}:volume_surge")
                    sent_keys.add(f"{sym}:breakout")
                    sent_keys.add(f"{sym}:rsi_oversold")

    final_closed = current_closed[:1000]
    published_closed = [s for s in final_closed if fast_signal_published(s)]
    published_active = [s for s in still_active if fast_signal_published(s)]
    kpis = compute_scanner_signals_kpis(published_closed, published_active)
    duration_ms = int((time.time() - start_ts) * 1000)
    stage_results = {
        "volume_surge": [
            {
                "symbol": s["symbol"],
                "close": s["close"],
                "change_pct": s["change_pct"],
                "r_vol": s["r_vol"],
                **({"raw_r_vol": (latest_by_symbol.get(s["symbol"]) or {}).get("raw_r_vol")} if (latest_by_symbol.get(s["symbol"]) or {}).get("raw_r_vol") is not None else {}),
                **({"r_vol_mode": (latest_by_symbol.get(s["symbol"]) or {}).get("r_vol_mode")} if (latest_by_symbol.get(s["symbol"]) or {}).get("r_vol_mode") else {}),
            }
            for s in final_vol
        ],
        "breakout": [
            {
                "symbol": s["symbol"],
                "close": s["close"],
                "change_pct": s["change_pct"],
                "r_vol": s["r_vol"],
                **({"raw_r_vol": (latest_by_symbol.get(s["symbol"]) or {}).get("raw_r_vol")} if (latest_by_symbol.get(s["symbol"]) or {}).get("raw_r_vol") is not None else {}),
                **({"r_vol_mode": (latest_by_symbol.get(s["symbol"]) or {}).get("r_vol_mode")} if (latest_by_symbol.get(s["symbol"]) or {}).get("r_vol_mode") else {}),
            }
            for s in final_bo
        ],
        "rsi_oversold": [{"symbol": s["symbol"], "close": s["close"], "change_pct": s["change_pct"], "rsi_14": s["rsi_14"]} for s in final_os],
    }
    last_scan = {
        "timestamp": now_iso,
        "duration_ms": duration_ms,
        "total_symbols_scanned": len(latest_by_symbol),
        "live_overlay_count": live_overlay_count,
        "data_source": data_source,
        "provider": TV_PROVIDER,
        "update_mode": live_meta.get("update_mode"),
        "data_delay_seconds": data_delay_seconds,
        "price_as_of": price_as_of,
        "effective_as_of_date": effective_as_of_date,
        "stage_results": stage_results,
        "alerts_dispatched": alerts_dispatched,
        "runner": "python-saudi-native",
    }
    history_entry = {
        "timestamp": now_iso,
        "duration_ms": duration_ms,
        "volume_count": len(final_vol),
        "breakout_count": len(final_bo),
        "oversold_count": len(final_os),
        "recipients_count": alerts_dispatched,
        "triggered_by": "Saudi 5m Scheduler",
        "stage_results": stage_results,
    }
    past_history = state["history"]
    new_history = [history_entry] + past_history[:59]

    if not dry_run:
        _write_cache(
            sb,
            STATE_CACHE_KEY,
            {
                "is_active": state.get("is_active", True),
                "market_hours_only": state.get("market_hours_only", True),
                "sent_today": {"date": riyadh["date_str"], "sent_keys": list(sent_keys)[-200:]},
                "active_signals": still_active,
                "closed_signals": final_closed,
                "history": new_history,
                "last_scan": last_scan,
            },
        )
        _write_cache(
            sb,
            PUBLIC_CACHE_KEY,
            {
                "ok": True,
                "as_of": effective_as_of_date,
                "live_publication_basis": "telegram_provider_acceptance_not_customer_fills",
                "is_pro": True,
                "market": "TASI",
                "currency": "SAR",
                "active_signals": published_active,
                "closed_signals": published_closed[:200],
                "history": new_history,
                "signals_kpis": kpis,
                "last_scan": last_scan,
                "computed_at": now_iso,
            },
        )

    return {
        "ok": True,
        "vip_only": True,
        "as_of": effective_as_of_date,
        "effective_as_of_date": effective_as_of_date,
        "data_source": data_source,
        "update_mode": live_meta.get("update_mode"),
        "data_delay_seconds": data_delay_seconds,
        "price_as_of": price_as_of,
        "live_overlay_count": live_overlay_count,
        "alerts_dispatched": alerts_dispatched,
        "new_signals": len(new_signals),
        "targets_hit": len(newly_hit_targets),
        "stops_hit": len(newly_hit_stops),
        "active_count": len(still_active),
        "duration_ms": duration_ms,
    }
