"""Small, validated conversational context stored with assistant messages.

This is context for language understanding only. It never authorizes portfolio
reads, mutations, or other tools.
"""
from __future__ import annotations

import math
import re
from typing import Any, Dict, Optional

STATE_KEY = "chat_state_v1"
MAX_TASK_TEXT = 240
_TASK_KEYS = {
    "scope", "source_symbols", "excluded_symbols", "sharia_only",
    "portfolio_action", "task", "predicates", "session_count", "date_bounds", "universe",
    "sort_by", "display_limit", "latest_change", "clarification_needed",
}
_CURRENCY_ALIASES = {
    "EGP": "EGP", "ج.م": "EGP", "جنيه": "EGP", "SAR": "SAR", "ر.س": "SAR",
    "USD": "USD", "$": "USD", "AED": "AED", "د.إ": "AED", "QAR": "QAR",
    "KWD": "KWD", "BHD": "BHD", "OMR": "OMR",
}


def new_session_state() -> Dict[str, Any]:
    return {"version": 1, "task": {}, "portfolio_snapshot": None}


def _clean_text(value: Any, limit: int = MAX_TASK_TEXT) -> Optional[str]:
    if not isinstance(value, str):
        return None
    value = re.sub(r"\s+", " ", value).strip()
    return value[:limit] if value else None


def _clean_scalar(value: Any, depth: int = 0) -> Any:
    if depth > 2:
        return None
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value if math.isfinite(float(value)) else None
    if isinstance(value, str):
        return _clean_text(value, 120)
    if isinstance(value, list):
        return [_clean_scalar(x, depth + 1) for x in value[:20] if isinstance(x, (str, int, float, bool)) or x is None]
    if isinstance(value, dict):
        return {str(k)[:40]: _clean_scalar(v, depth + 1) for k, v in list(value.items())[:20]
                if isinstance(k, str) and k not in {"user_id", "token", "authorization", "write_authority"}}
    return None


def sanitize_task(raw: Any) -> Dict[str, Any]:
    """Keep only read-only task context fields returned by the resolver."""
    if not isinstance(raw, dict):
        return {}
    clean: Dict[str, Any] = {}
    for key in _TASK_KEYS:
        if key not in raw:
            continue
        value = raw[key]
        if key == "scope":
            if value not in ("alternatives", "symbols", "portfolio", "market", "other"):
                continue
        elif key in {"source_symbols", "excluded_symbols"}:
            if not isinstance(value, list):
                continue
            value = list(dict.fromkeys(x.strip().upper() for x in value[:30]
                                      if isinstance(x, str) and 0 < len(x.strip()) <= 16
                                      and x.strip().isascii() and x.strip().isalnum()))
        elif key == "portfolio_action":
            if value not in ("assess", "allocate", "other"):
                continue
        elif key == "sharia_only":
            if type(value) is not bool:
                continue
        elif key in {"task", "sort_by", "universe", "latest_change"}:
            value = _clean_text(value)
        elif key == "session_count" or key == "display_limit":
            value = value if type(value) is int and 0 <= value <= 10000 else None
        elif key == "clarification_needed":
            value = value if type(value) is bool else None
        else:
            value = _clean_scalar(value)
        if value is not None:
            clean[key] = value
    return clean


def _clean_snapshot(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    raw_currency = str(raw.get("currency") or "").strip()
    currency = _CURRENCY_ALIASES.get(raw_currency, _CURRENCY_ALIASES.get(raw_currency.upper()))
    if not currency:
        return None
    out: Dict[str, Any] = {"currency": currency}
    for field in ("market_value", "cash", "equity", "profit_value"):
        value = raw.get(field)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
            return None
        out[field] = round(float(value), 2)
    if abs(out["cash"] + out["market_value"] - out["equity"]) > 0.05:
        return None
    as_of = _clean_text(raw.get("price_as_of"), 20)
    if as_of:
        out["price_as_of"] = as_of
    return out


def validate_session_state(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict) or raw.get("version") != 1:
        return new_session_state()
    snapshot = _clean_snapshot(raw.get("portfolio_snapshot"))
    return {"version": 1, "task": sanitize_task(raw.get("task")), "portfolio_snapshot": snapshot}


def serialize_session_state(state: Any) -> Dict[str, Any]:
    return validate_session_state(state)


def capture_tool_context(state: Dict[str, Any], tool_name: str, payload: Any, user_text: str = "") -> Dict[str, Any]:
    """Capture the first complete, single-currency portfolio view only."""
    safe = validate_session_state(state)
    if safe["portfolio_snapshot"] is not None or tool_name != "manage_portfolio" or not isinstance(payload, dict):
        state.clear(); state.update(safe)
        return state
    if str(payload.get("status", "")).lower() != "success" or str(payload.get("operation", "")).lower() != "view":
        state.clear(); state.update(safe)
        return state
    totals = payload.get("totals")
    if isinstance(totals, dict) and not totals.get("has_multi_currency") and totals.get("price_snapshot_complete") is True:
        snapshot = {
            "market_value": totals.get("market_value"), "cash": totals.get("cash"),
            "equity": totals.get("equity"), "profit_value": totals.get("profit_value"),
            "currency": totals.get("currency"), "price_as_of": totals.get("price_as_of"),
        }
        safe["portfolio_snapshot"] = _clean_snapshot(snapshot)
    state.clear(); state.update(safe)
    return state


def render_session_context(state: Any) -> str:
    safe = validate_session_state(state)
    parts = []
    snap = safe["portfolio_snapshot"]
    if snap:
        parts.append("Prior verified portfolio-view snapshot (context only; fetch current data for current questions): " + str(snap))
    return "\n".join(parts)

