"""Saudi publication provenance: live state is never reconstructed from replay."""
from datetime import datetime

COUNTRY = "Saudi Arabia"
FAST_STATE_KEY = "saudi_scanner_state_live_v2"
FAST_PUBLIC_KEY = "saudi_scanner_alerts_live_v2"
FAST_LEGACY_STATE_KEY = "saudi_scanner_state"
FAST_LEGACY_PUBLIC_KEY = "saudi_scanner_alerts_v1"
FAST_SIMULATION_KEY = "saudi_scanner_simulation_v1"
MEDIUM_SIMULATION_KEY = "saudi_medium_simulation_v1"
MEDIUM_PROVENANCE_COLUMN = "rich_details->recommendation_source->>kind"
MEDIUM_PUBLISHED_KIND = "saudi_live_published"
SIMULATION_BASIS = "historical_simulation_not_published"
FAST_LIVE_ORIGIN = "saudi_native_live"
_FAST_PRICE_SOURCES = frozenset({"tradingview_delayed_900", "supabase_indicators"})


def parsed_aware_timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt if dt.utcoffset() is not None else None
    except (ValueError, OverflowError):
        return None


def telegram_message_id(receipt):
    if not isinstance(receipt, dict) or receipt.get("ok") is not True or receipt.get("dry_run"):
        return None
    value = receipt.get("message_id")
    return value if type(value) is int and value > 0 else None


def fast_signal_origin(row):
    if not isinstance(row, dict):
        return None
    if row.get("price_source") == "simulation" or row.get("signal_origin") == SIMULATION_BASIS:
        return SIMULATION_BASIS
    if row.get("signal_origin") == FAST_LIVE_ORIGIN or row.get("price_source") in _FAST_PRICE_SOURCES:
        return FAST_LIVE_ORIGIN
    return None


def fast_signal_published(row):
    if fast_signal_origin(row) != FAST_LIVE_ORIGIN or row.get("delivered") is not True:
        return False
    return bool(parsed_aware_timestamp(row.get("delivered_at"))
                and telegram_message_id({"ok": True, "message_id": row.get("delivered_message_id")}))


def filter_fast_live_payload(payload, *, published_only):
    """Copy live state, stripping replay rows and synthetic lifecycle metadata.

    Rows from the prior native writer can be retained operationally, but the old
    sender persisted no receipt ID: they cannot enter publication metrics or
    produce new exit messages unless acceptance evidence actually exists.
    """
    predicate = fast_signal_published if published_only else lambda row: fast_signal_origin(row) == FAST_LIVE_ORIGIN
    def valid_scan(scan):
        return isinstance(scan, dict) and scan.get("runner") == "python-saudi-native"
    def valid_history(scan):
        return isinstance(scan, dict) and scan.get("triggered_by") == "Saudi 5m Scheduler"
    return {
        **payload,
        "active_signals": [r for r in (payload.get("active_signals") or []) if predicate(r)],
        "closed_signals": [r for r in (payload.get("closed_signals") or []) if predicate(r)],
        "last_scan": payload.get("last_scan") if valid_scan(payload.get("last_scan")) else None,
        "history": [h for h in (payload.get("history") or []) if valid_history(h)][:60],
    }


def historical_kpi_summary(payload):
    """Expose only research aggregates, never a legacy publication claim."""
    if not isinstance(payload, dict) or payload.get("performance_basis") != SIMULATION_BASIS:
        return None
    kpis = payload.get("historical_simulation_kpis")
    if not isinstance(kpis, dict) or kpis.get("performance_basis") != SIMULATION_BASIS:
        return None
    return {**{k: kpis.get(k) for k in (
        "total_closed", "counted_closed", "win_rate_pct", "avg_return_pct", "profit_factor",
        "net_avg_return_pct", "net_profit_factor", "slippage_pct",
    )}, "as_of": payload.get("as_of"), "performance_basis": SIMULATION_BASIS}
