"""Canonical identities and validation for EGX benchmark history.

The provider symbol and storage symbol are deliberately different for EGX100.
Never use a different index as a substitute for unavailable history.
"""
from datetime import date, datetime, timedelta
from math import isfinite
from zoneinfo import ZoneInfo

from api.egx_trading_calendar import EGX_SESSION_OPEN, is_egx_session
from api.eodhd_policy import EGX_ALIASES

# Canonical stock_prices key, TradingView symbol.
BENCHMARKS = {"EGX30": ("EGX30.INDX", "EGX30"),
              "EGX100": ("EGX100.INDX", "EGX100EWI"),
              "EGX100EWI": ("EGX100.INDX", "EGX100EWI")}


def resolve_egx_benchmark(symbol, exchange=None):
    """Return (canonical DB key, TV ticker, TV exchange), or None for another instrument."""
    raw = str(symbol or "").strip().upper()
    prefix, sep, value = raw.partition(":")
    if sep:
        raw = value
    else:
        prefix = ""
    base, dot, suffix = raw.partition(".")
    if base not in BENCHMARKS:
        return None
    hint = str(exchange or "").strip().upper()
    allowed = EGX_ALIASES | {"INDX"}
    if ((prefix and prefix not in EGX_ALIASES) or
            (dot and suffix not in allowed) or
            (hint and hint not in allowed and hint != base)):
        raise ValueError("Conflicting Egyptian benchmark market identity")
    target, tv_symbol = BENCHMARKS[base]
    return target, tv_symbol, "EGX"


def expected_index_session(now=None):
    """Current Cairo trading date once open, else last actual trading session."""
    now = now or datetime.now(ZoneInfo("Africa/Cairo"))
    if now.tzinfo is None:
        raise ValueError("Expected timezone-aware time")
    now = now.astimezone(ZoneInfo("Africa/Cairo"))
    day = now.date()
    if now.time() < EGX_SESSION_OPEN:
        day -= timedelta(days=1)
    while not is_egx_session(day):
        day -= timedelta(days=1)
    return day.isoformat()


def validated_index_rows(rows, *, latest_day=None):
    """Accept only dated, coherent positive index OHLCV. No manufactured candles."""
    limit = date.fromisoformat(latest_day or expected_index_session())
    valid, conflicts = {}, set()
    for row in rows or ():
        try:
            day = date.fromisoformat(str(row["date"])[:10])
            if day > limit or not is_egx_session(day):
                continue
            opening, high, low, close = (float(row[k]) for k in ("open", "high", "low", "close"))
            volume = float(row.get("volume") or 0)
            if not all(isfinite(p) and p > 0 for p in (opening, high, low, close)):
                continue
            if not low <= min(opening, close) <= max(opening, close) <= high:
                continue
            if not isfinite(volume) or volume < 0:
                continue
            key = day.isoformat()
            candle = {"date": key, "open": opening, "high": high,
                      "low": low, "close": close, "volume": int(volume)}
            if key in conflicts:
                continue
            if key in valid and valid[key] != candle:
                valid.pop(key)
                conflicts.add(key)
                continue
            valid[key] = candle
        except (TypeError, KeyError, ValueError, OverflowError):
            continue
    return [valid[d] for d in sorted(valid)]


def index_series_duplicate(egx30_rows, egx100_rows):
    """Detect repeated exact OHLC copies, not mere correlated index returns."""
    keys = ("open", "high", "low", "close")
    def by_day(rows):
        result = {}
        for row in rows or ():
            try:
                day = str(row["date"])[:10]
                prices = tuple(float(row[k]) for k in keys)
                if all(isfinite(p) and p > 0 for p in prices):
                    result[day] = prices
            except (KeyError, TypeError, ValueError):
                pass
        return result
    a, b = by_day(egx30_rows), by_day(egx100_rows)
    shared = sorted(a.keys() & b.keys())
    return sum(a[d] == b[d] for d in shared) >= 2


def benchmark_context_current(context, session):
    if not isinstance(context, dict) or context.get("data_incomplete") or context.get("date") != session:
        return False
    for name in ("egx30", "egx100"):
        index = context.get(name) or {}
        if not isinstance(index, dict):
            return False
        try:
            close = float(index.get("close"))
            if index.get("date") != session or not isfinite(close) or close <= 0 or int(index.get("sessions") or 0) < 50:
                return False
        except (TypeError, ValueError, OverflowError):
            return False
    return True


def tradingview_index_rows(frame, tv_symbol, *, latest_day=None):
    """Check provider identity when supplied and normalize the exact requested series."""
    if frame is None or frame.empty:
        return []
    frame = frame.reset_index()
    if "symbol" in frame.columns:
        received = {str(s).strip().upper() for s in frame["symbol"].dropna().unique()}
        if received != {"EGX:" + tv_symbol} and received != {tv_symbol}:
            return []
    if "datetime" in frame.columns:
        frame = frame.rename(columns={"datetime": "date"})
    return validated_index_rows(frame.to_dict("records"), latest_day=latest_day)


def normalize_egx_market_status(payload, *, session=None, force_unavailable=False):
    """Validate an actual EGX cache at all readers, not just when it is written.

    No provider access, no mutation of the input (which can be a shared cache object).
    Preserve genuine dated history for UI display; hide conflicting benchmark data.
    """
    incoming = payload if isinstance(payload, dict) else {}
    result = dict(incoming)
    session = session or expected_index_session()
    context = dict(incoming.get("market_context") or {}) if isinstance(incoming.get("market_context"), dict) else {}
    result["market_context"] = context
    a = validated_index_rows(incoming.get("egx30") if isinstance(incoming.get("egx30"), list) else [], latest_day=session)
    b = validated_index_rows(incoming.get("egx100") if isinstance(incoming.get("egx100"), list) else [], latest_day=session)
    duplicate = bool(incoming.get("index_identity_conflict")) or index_series_duplicate(a, b)
    def aligned(name, rows):
        index = context.get(name) or {}
        if not isinstance(index, dict):
            return False
        try:
            return len(rows) >= 50 and rows[-1]["date"] == session and abs(float(index.get("close")) - rows[-1]["close"]) <= 1e-6
        except (TypeError, ValueError, OverflowError):
            return False
    available = bool(not force_unavailable and not incoming.get("stale") and incoming.get("available") is not False and not duplicate
                     and benchmark_context_current(context, session)
                     and aligned("egx30", a) and aligned("egx100", b))
    result.update(available=available, stale=not available, expected_index_session=session)
    if duplicate:
        result.update(egx30=[], egx100=[], index_identity_conflict=True)
        context.update(egx30={}, egx100={})
    else:
        result.update(egx30=a, egx100=b)
    result.setdefault("usdegp", [])
    if not available:
        result.update(reject_buys=True, regime="unavailable", stale_reason="Market benchmark identity, coverage, or session unavailable")
        context.update(data_incomplete=True, reject_buys=True, market_stress=False, regime="unavailable")
        reasons = context.get("reasons") if isinstance(context.get("reasons"), list) else []
        context["reasons"] = list(dict.fromkeys([*reasons, "duplicate_index_series" if duplicate else "index_data_unavailable_or_stale"]))
    else:
        # Preserve existing strategy policy. Missing decision booleans fail closed.
        result["reject_buys"] = bool(incoming.get("reject_buys", context.get("reject_buys", True)))
    return result
