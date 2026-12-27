"""Shared market-status helpers for post-model buy gating.

This module intentionally reads the generated cache only. It does not create
training features, so existing model artifacts keep their feature schema.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from typing import Any, Dict
from api.egx_index_identity import normalize_egx_market_status, benchmark_context_current


def _market_status_path() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "symbols_data", "market_status.json")


def _normalize_cached_market_status(payload, updated_at, max_age_hours):
    stale = True
    if updated_at:
        try:
            parsed = dt.datetime.fromisoformat(str(updated_at).replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=dt.timezone.utc)
            age = dt.datetime.now(dt.timezone.utc) - parsed.astimezone(dt.timezone.utc)
            stale = not (dt.timedelta(0) <= age <= dt.timedelta(hours=max_age_hours))
        except (ValueError, TypeError, OverflowError):
            pass
    result = normalize_egx_market_status(payload, force_unavailable=stale)
    result["reason"] = _market_gate_reason(result)
    return result


def load_market_status_cache(max_age_hours: int = 36) -> Dict[str, Any]:
    """Read actual EGX cache, fail closed if stale or benchmark evidence invalid."""
    # An unavailable Supabase row can be backed by a validated local cache.
    # A present but explicitly invalid row is not replaced with a more favorable older local view.
    try:
        from api import stock_ai
        stock_ai._init_supabase()
        if stock_ai.supabase:
            res = (stock_ai.supabase.table("market_cache").select("payload,computed_at")
                   .eq("cache_key", "market_status_Egypt").eq("country", "Egypt").maybe_single().execute())
            if res.data and isinstance(res.data.get("payload"), dict):
                data = res.data["payload"]
                return _normalize_cached_market_status(data, res.data.get("computed_at") or data.get("updated_at"), max_age_hours)
    except Exception as e_sb:
        print(f"[MARKET_STATUS] Supabase load failed: {type(e_sb).__name__}")

    try:
        path = _market_status_path()
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return _normalize_cached_market_status(data, data.get("updated_at"), max_age_hours)
    except Exception as exc:
        print(f"[MARKET_STATUS] local read failed: {type(exc).__name__}")
    result = normalize_egx_market_status({}, force_unavailable=True)
    result["reason"] = _market_gate_reason(result)
    return result


def should_reject_new_buys(max_age_hours: int = 36) -> Dict[str, Any]:
    """Return a normalized gate payload for code that creates new BUY signals."""
    status = load_market_status_cache(max_age_hours=max_age_hours)
    return {
        "blocked": bool(status.get("reject_buys")) or bool(status.get("stale", True)) or not bool(status.get("available", False)),
        "reason": status.get("reason") or _market_gate_reason(status),
        "regime": status.get("regime"),
        "egx30_return": status.get("egx30_return"),
        "market_context": status.get("market_context") or {},
        "updated_at": status.get("updated_at"),
        "stale": bool(status.get("stale", True)),
        "available": bool(status.get("available", False)),
    }


def _market_gate_reason(status: Dict[str, Any]) -> str:
    if not status.get("available", True):
        return "market status cache unavailable; new BUYs are paused"
    if status.get("stale"):
        return "market status cache is stale; new BUYs are paused"
    if bool(status.get("reject_buys")):
        regime = status.get("regime") or "unknown"
        context = status.get("market_context") or {}
        reasons = context.get("reasons") or []
        if reasons:
            return f"market regime rejects new BUYs ({regime}: {', '.join(map(str, reasons))})"
        ret = status.get("egx30_return")
        if isinstance(ret, (int, float)):
            return f"market regime rejects new BUYs ({regime}, EGX30 {ret:.2%})"
        return f"market regime rejects new BUYs ({regime})"
    return "market status allows new BUYs"


def publication_market_gate_problem(gate: Dict[str, Any], session: str) -> str | None:
    """A freshly computed cache is not proof its underlying index bars are fresh."""
    if not gate.get("available") or gate.get("stale"):
        return "market_gate_unavailable"
    context = gate.get("market_context") or {}
    if not benchmark_context_current(context, session):
        return "market_gate_data_not_aligned"
    return None
