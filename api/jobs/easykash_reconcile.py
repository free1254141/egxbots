"""Reconcile locally pending EasyKash orders with the gateway.

Why this exists
---------------
An order is only reconciled today when the buyer's browser polls
``/api/payment/easykash/status``. If the buyer pays and closes the tab, or the
gateway callback never lands, the row stays ``pending`` forever: the buyer has
paid and has no access, and abandoned checkouts are never closed, so the admin
dashboard fills up with zombie orders.

This sweep is bounded, idempotent and safe to run repeatedly:
  * only EasyKash ``pending`` / ``submitted`` rows from the last 45 days are
    touched (other providers such as ``admin_telegram`` / ``direct_wallet`` are
    never sent to the EasyKash gateway);
  * ``sync_easykash_order_status`` re-checks the amount before activating;
  * an already approved order is never re-activated.

It never sends messages. Notification lives in the dedicated recovery jobs.
"""
from __future__ import annotations

import os
import sys
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

sys.stdout.reconfigure(encoding="utf-8")

LOOKBACK_DAYS = 45
DEFAULT_LIMIT = 50


def _client():
    from api.easykash_payments import _init_supabase
    import api.easykash_payments as easykash

    _init_supabase()
    return easykash, easykash.supabase


def run_easykash_reconcile(limit: int = DEFAULT_LIMIT, dry_run: bool = False) -> Dict[str, Any]:
    """Ask EasyKash about every locally pending order and apply the real state."""
    try:
        easykash, sb = _client()
    except Exception as exc:  # noqa: BLE001
        print(f"[EASYKASH-RECONCILE] [fatal] client init failed: {exc}")
        return {"status": "error", "error": str(exc)[:300]}

    if sb is None:
        return {"status": "error", "error": "supabase unavailable"}

    if not (os.getenv("EASYKASH_API_KEY") or "").strip():
        print("[EASYKASH-RECONCILE] [skip] EASYKASH_API_KEY not configured")
        return {"status": "skipped", "reason": "no_api_key", "checked": 0}

    cutoff = (datetime.now(timezone.utc) - timedelta(days=LOOKBACK_DAYS)).isoformat()
    try:
        rows: List[Dict[str, Any]] = (
            sb.table("local_payment_orders")
            .select("id,user_id,plan_id,amount_egp,duration_days,status,provider,updated_at,customer_note,affiliate_id,affiliate_code,commission_amount_egp,commission_status")
            .eq("provider", "easykash")
            .in_("status", ["pending", "submitted"])
            .gte("created_at", cutoff)
            .order("created_at", desc=False)
            .limit(max(1, min(int(limit), 200)))
            .execute()
            .data
            or []
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[EASYKASH-RECONCILE] [fatal] query failed: {exc}")
        return {"status": "error", "error": str(exc)[:300]}

    stats = {"checked": 0, "changed": 0, "approved": 0, "failed": 0, "expired": 0, "errors": 0}
    for order in rows:
        if dry_run:
            print(f"[EASYKASH-RECONCILE] [dry-run] would inquire order={order.get('id')} status={order.get('status')}")
            stats["checked"] += 1
            continue

        before = str(order.get("status") or "")
        try:
            updated = easykash.sync_easykash_order_status(dict(order))
        except Exception as exc:  # noqa: BLE001
            stats["errors"] += 1
            print(f"[EASYKASH-RECONCILE] [error] order={order.get('id')}: {exc}")
            continue

        stats["checked"] += 1
        after = str((updated or {}).get("status") or before)
        if after != before:
            stats["changed"] += 1
            if after in stats:
                stats[after] += 1
            print(f"[EASYKASH-RECONCILE] [changed] order={order.get('id')} {before} -> {after}")

        # Be gentle with the gateway: this is a background sweep, not a burst.
        time.sleep(0.25)

    summary = {"status": "completed", **stats, "candidates": len(rows)}
    print(f"[EASYKASH-RECONCILE] Summary: {summary}")
    return summary


def main() -> int:
    try:
        res = run_easykash_reconcile()
        return 0 if res.get("status") != "error" else 1
    except Exception as exc:  # noqa: BLE001
        print(f"[EASYKASH-RECONCILE] [fatal] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
