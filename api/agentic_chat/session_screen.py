"""Bounded, dated closing-price screening. No intent routing, provider calls or writes."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from api.agentic_chat.market_registry import (
    BUILTIN_MARKETS, get_market_config, get_market_now, currency_for_symbol,
)
from api.egx_trading_calendar import is_egx_session

PAGE_SIZE = 1000
MAX_STOCKS = 1500
MAX_PRICE_ROWS = 100_000


class ScreenArgumentError(ValueError):
    """Only caller arguments; never wrap provider failures in this type."""


def decimal_value(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return result if result.is_finite() else None


def positive(value: Any) -> Decimal | None:
    val = decimal_value(value)
    return val if val is not None and val > 0 else None


def strict_date(value: Any) -> date:
    if not isinstance(value, str):
        raise ValueError("date must be YYYY-MM-DD")
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("date must be YYYY-MM-DD")
    return parsed


def bounded_count(value: Any, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"session count must be an integer from {minimum} to {maximum}")
    return value


def session_days(market: str, count: int, end_date: str | None = None,
                 *, now: datetime | None = None) -> list[str]:
    """Return the N expected completed sessions, excluding today's incomplete or not-ready close."""
    if market not in BUILTIN_MARKETS or market == "COMMODITIES":
        raise ValueError("verified exchange calendar unavailable")
    count = bounded_count(count, 1, 250)
    cfg = get_market_config(market)
    now = now or get_market_now(market)
    day = now.date()
    if now.hour * 60 + now.minute < max(cfg.session_close_min, cfg.data_ready_min):
        day -= timedelta(days=1)
    if end_date is not None:
        requested = strict_date(end_date)
        if requested > now.date():
            raise ValueError("end date is in the future")
        day = min(day, requested)
    days: list[str] = []
    # Bound calendar traversal; missing holidays/observations fail completeness rather than being filled.
    for _ in range(count * 3 + 30):
        is_session = is_egx_session(day) if market == "EGX" else day.weekday() in cfg.trading_weekdays
        if is_session:
            days.append(day.isoformat())
            if len(days) == count:
                return list(reversed(days))
        day -= timedelta(days=1)
    raise ValueError("insufficient verified calendar sessions")


def observed_sessions(sb, market, expected):
    """Use common traded dates, never a different window for a suspended stock."""
    if market != "EGX":
        return expected
    end = expected[-1]
    start = (strict_date(expected[0]) - timedelta(days=65)).isoformat()
    anchors = ("COMI", "ETEL", "TMGH", "EAST")
    rows, complete = get_pages(lambda: sb.from_("stock_prices").select("date,symbol,volume,close")
        .eq("exchange", market).in_("symbol", list(anchors)).gte("date", start).lte("date", end)
        .order("date").order("symbol"), 2000)
    observed = {}
    for row in rows:
        day = row["date"]
        if (start <= day <= end and row["symbol"] in anchors and positive(row.get("volume"))
                and positive(row.get("close")) and is_egx_session(strict_date(day))):
            observed.setdefault(day, set()).add(row["symbol"])
    dates = sorted(day for day, symbols in observed.items() if len(symbols) >= 2)
    if not complete or len(dates) < len(expected) or dates[-1] != end:
        return []
    return dates[-len(expected):]


def post_close_row(row: dict, market: str, day: str) -> bool:
    """A dated stored observation must have been updated no earlier than its exchange close."""
    try:
        timestamp = datetime.fromisoformat(str(row.get("updated_at") or "").replace("Z", "+00:00"))
        if timestamp.tzinfo is None:
            return False
        local = timestamp.astimezone(get_market_now(market).tzinfo)
        observed_day = strict_date(day)
        close_min = get_market_config(market).session_close_min
        return local.date() > observed_day or (
            local.date() == observed_day and local.hour * 60 + local.minute >= close_min
        )
    except (ValueError, TypeError, OverflowError):
        return False


def get_pages(query_factory, cap: int) -> tuple[list[dict], bool]:
    """Order must be fixed by the caller. Extra row detects truncation rather than guessing coverage."""
    rows = []
    offset = 0
    while offset <= cap:
        size = min(PAGE_SIZE, cap + 1 - offset)
        if size <= 0:
            break
        page = query_factory().range(offset, offset + size - 1).execute().data or []
        if not isinstance(page, list) or len(page) > size or any(not isinstance(r, dict) for r in page):
            raise ValueError("invalid data page")
        rows.extend(page)
        if len(rows) > cap:
            return rows[:cap], False
        if not page:
            return rows, True
        offset += len(page)
    return rows, False


def validated_closes(rows: list[dict], market: str, days: list[str],
                     *, allowed: set[str] | None = None) -> tuple[dict[str, dict[str, Decimal]], set[str]]:
    expected = set(days)
    seen: set[tuple[str, str]] = set()
    invalid: set[str] = set()
    bars: dict[str, dict[str, Decimal]] = {}
    for row in rows:
        symbol, day = str(row.get("symbol") or "").upper(), str(row.get("date") or "")
        if not symbol or day not in expected or (allowed is not None and symbol not in allowed):
            continue
        # Verify market identity, even if a malformed provider result bypassed the query filter.
        if str(row.get("exchange") or "").upper() != market:
            continue
        key = symbol, day
        if key in seen:
            invalid.add(symbol)
            continue
        seen.add(key)
        close = positive(row.get("close"))
        if close is None or positive(row.get("volume")) is None or not post_close_row(row, market, day):
            continue
        bars.setdefault(symbol, {})[day] = close
    return bars, invalid


def rounded(value: Decimal, decimals: int = 6) -> float:
    return float(round(value, decimals))


def average_row(symbol: str, observations: dict[str, Decimal], days: list[str],
                market: str) -> dict:
    complete = len(observations) == len(days) and set(observations) == set(days)
    result = {
        "symbol": symbol, "status": "success" if complete else "incomplete",
        "required_sessions": len(days), "close_sessions": len(observations),
        "first_date": days[0], "last_date": days[-1],
        "average_close": None, "currency": currency_for_symbol(symbol, market),
    }
    if complete:
        values = [observations[day] for day in days]
        result.update(
            average_close=rounded(sum(values, Decimal(0)) / len(values)),
            last_close=rounded(values[-1]),
            max_abs_daily_change_pct=rounded(max(
                (abs(b/a-1)*100 for a,b in zip(values, values[1:])), default=Decimal(0)
            ), 2),
        )
    return result


def screen_market_stocks(sb, market: str, *, sessions=25, min_score=None, direction="below", profitable=False,
                         limit=100, now: datetime | None = None, start_date=None, end_date=None, sort_by="financial_score", export_all=False) -> dict:
    """Screen the market's active traded symbols; financial score is a screen, not an investment verdict."""
    try:
        if sort_by not in ("financial_score", "gap_ascending"):
            raise ValueError("unsupported screen ordering")
        sessions = bounded_count(sessions, 2, 250)
        limit = MAX_STOCKS if export_all else bounded_count(limit, 1, 100)
        if direction not in ("above", "below") or type(profitable) is not bool:
            raise ValueError("invalid SMA filter")
        financial = min_score is not None or profitable
        cutoff = decimal_value(min_score if min_score is not None else 0)
        if cutoff is None or not Decimal(0) <= cutoff <= Decimal(100):
            raise ValueError("financial score must be from 0 to 100")
        days = session_days(market, sessions, end_date=end_date, now=now)

    except (ValueError, TypeError) as exc:
        raise ScreenArgumentError(str(exc)) from exc
    days = observed_sessions(sb, market, days)
    if not days:
        return {"status": "incomplete", "market": market, "matches": [], "coverage_complete": False,
                "message": "Insufficient corroborated trading dates for requested period."}
    if start_date is not None and strict_date(days[0]) < strict_date(start_date):
        raise ScreenArgumentError("Requested interval contains fewer than N trading sessions")
    stock_rows, all_stocks = get_pages(lambda: sb.from_("stocks").select(
        "symbol,exchange,name_ar,name"
    ).eq("exchange", market).eq("is_active", True).order("symbol"), MAX_STOCKS)
    stocks = {str(r.get("symbol") or "").upper(): r for r in stock_rows
              if r.get("symbol") and str(r.get("exchange") or "").upper() == market}
    if not all_stocks or not stocks:
        return {"status": "incomplete", "market": market, "as_of": days[-1],
                "message": "Active stock universe unavailable or truncated; no complete market screen.",
                "matches": [], "coverage_complete": False}
    fundamentals, full_fund = get_pages(lambda: sb.from_("stock_fundamentals").select(
        "symbol,exchange,name_ar,fund_score,updated_at,"
        "net_income:data->>netIncome,eps:data->>eps,roe:data->>roe,"
        "net_margin:data->>netMargin,profit_growth:data->>netIncomeGrowthYoY,"
        "fundamental_date:data->>fundamentalsUpdatedAt,stock_type:data->>type,financial_currency:data->>currency"
    ).eq("exchange", market).order("symbol"), MAX_STOCKS) if financial else ([], True)
    if not full_fund:
        return {"status": "incomplete", "market": market, "as_of": days[-1],
                "message": "Fundamental records truncated; no complete market screen.",
                "matches": [], "coverage_complete": False}
    eligible = {}
    observed_fundamentals = set()
    records = set()
    duplicates = set()
    for f in fundamentals:
        symbol = str(f.get("symbol") or "").upper()
        score = decimal_value(f.get("fund_score"))
        if symbol not in stocks or str(f.get("exchange") or "").upper() != market:
            continue
        if symbol in records:
            duplicates.add(symbol)
        records.add(symbol)
        if ((min_score is None or score is not None)
                and (not profitable or (decimal_value(f.get("net_income")) is not None
                                        and decimal_value(f.get("eps")) is not None))):
            observed_fundamentals.add(symbol)
        if min_score is not None and (score is None or score < cutoff):
            continue
        if profitable and (positive(f.get("net_income")) is None or positive(f.get("eps")) is None):
            continue
        stock_type = str(f.get("stock_type") or "").strip().casefold()
        if stock_type and stock_type not in ("common stock", "stock", "equity", "ordinary shares"):
            continue
        eligible[symbol] = f
    for symbol in duplicates:
        eligible.pop(symbol, None)
        observed_fundamentals.discard(symbol)
    # Query exact trading dates across the exchange only, not arbitrary calendar days or other exchanges.
    # For long requests, use only eligible symbols to keep query cost bounded.
    if not financial:
        eligible = stocks
    restricted = sessions > 40 and financial
    hist = []
    complete_fetch = True
    chunks = [sorted(eligible)[i:i+75] for i in range(0, len(eligible), 75)] if restricted else [None]
    for chunk in chunks:
        def prices():
            q = sb.from_("stock_prices").select("symbol,exchange,date,close,volume,updated_at")
            q = q.eq("exchange", market).gte("date", days[0]).lte("date", days[-1])
            if chunk is not None:
                q = q.in_("symbol", chunk)
            return q.order("date").order("symbol")
        remaining = MAX_PRICE_ROWS - len(hist)
        if remaining <= 0:
            complete_fetch = False
            break
        rows, complete = get_pages(prices, remaining)
        hist.extend(rows)
        if not complete:
            complete_fetch = False
            break
    if not complete_fetch:
        return {"status": "incomplete", "market": market, "as_of": days[-1],
                "message": "Bounded price query truncated; no complete market screen.",
                "matches": [], "coverage_complete": False}
    bars, invalid = validated_closes(hist, market, days, allowed=set(stocks))
    # Catalog rows with no price observation at all in the window are stale
    # catalog entries, not a coverage failure of the traded universe. Count
    # them separately so the denominator reflects symbols the market priced.
    day_set = set(days)
    priced_symbols = {str(r.get("symbol") or "").upper() for r in hist
                      if str(r.get("exchange") or "").upper() == market
                      and str(r.get("date") or "") in day_set} & set(stocks)
    no_price_data = set(eligible) - priced_symbols
    rows_by_symbol: dict[str, int] = {}
    zero_volume_rows: dict[str, int] = {}
    for r in hist:
        sym = str(r.get("symbol") or "").upper()
        if sym not in priced_symbols or str(r.get("date") or "") not in day_set:
            continue
        rows_by_symbol[sym] = rows_by_symbol.get(sym, 0) + 1
        if positive(r.get("volume")) is None:
            zero_volume_rows[sym] = zero_volume_rows.get(sym, 0) + 1
    matches = []
    complete_symbols = {sym for sym, obs in bars.items() if sym not in invalid and set(obs) == set(days)}
    for sym in sorted(complete_symbols & set(eligible)):
        f = eligible[sym]
        avg = sum(bars[sym].values(), Decimal(0)) / sessions
        close = bars[sym][days[-1]]
        if (direction == "above" and close <= avg) or (direction == "below" and close >= avg):
            continue
        record = average_row(sym, bars[sym], days, market)
        if not financial:
            matches.append({"symbol": sym, "name": f.get("name_ar") or f.get("name") or sym,
                            "close": rounded(close), "sma": rounded(avg), "gap_pct": rounded((close/avg-1)*100, 2),
                            "currency": record["currency"], "market": market, "date": days[-1]})
            continue
        flags = []
        growth = decimal_value(f.get("profit_growth"))
        margin = decimal_value(f.get("net_margin"))
        if margin is not None and margin > 100:
            flags.append("margin_above_100_review_profit_quality")
        if record["max_abs_daily_change_pct"] >= 10:
            flags.append("large_price_move_review_corporate_actions")
        fund_date = str(f.get("fundamental_date") or f.get("updated_at") or "")[:10]
        # A record without a date cannot support an assertion about current financial quality.
        try:
            financial_age = (strict_date(days[-1]) - strict_date(fund_date)).days
            if financial_age < 0:
                flags.append("financial_snapshot_after_price_date")
        except ValueError:
            fund_date = None
            financial_age = None
        if financial_age is None or financial_age > 30:
            flags.append("financial_snapshot_stale_or_undated")
        if growth is not None and growth < 0:
            flags.append("recorded_profit_growth_negative")
        roe = decimal_value(f.get("roe"))
        matches.append({
            "symbol": sym, "name": f.get("name_ar") or stocks[sym].get("name_ar") or stocks[sym].get("name") or sym,
            "close": rounded(close), "sma": rounded(avg), "gap_pct": rounded((close/avg-1)*100, 2),
            "currency": record["currency"], "market": market, "date": days[-1],
            "financial_score": rounded(decimal_value(f["fund_score"]), 2) if decimal_value(f.get("fund_score")) is not None else None,
            "eps_positive": positive(f.get("eps")) is not None, "net_income_positive": positive(f.get("net_income")) is not None,
            "eps": f.get("eps"), "net_income": f.get("net_income"),
            "fundamental_currency": f.get("financial_currency") or None,
            "max_abs_daily_change_pct": record["max_abs_daily_change_pct"],
            "roe_pct": rounded(roe, 2) if roe is not None else None,
            "financial_snapshot_date": fund_date, "financial_age_days": financial_age,
            "quality_flags": flags,
        })
    if sort_by == "gap_ascending" or not financial:
        sign = -1 if direction == "above" and sort_by != "gap_ascending" else 1
        matches.sort(key=lambda row: (sign * row["gap_pct"], row["symbol"]))
    else:
        matches.sort(key=lambda row: (-(row["financial_score"] or 0), row["gap_pct"], row["symbol"]))
    eligible_complete = len(complete_symbols & set(eligible))
    eligible_priced = len(set(eligible) & priced_symbols)
    full_coverage = (not financial or len(observed_fundamentals) == len(stocks)) and eligible_complete == eligible_priced
    return {
        "status": "success" if eligible_complete or full_coverage else "no_data", "market": market,
        "screen_kind": "moving_average_fundamental_screen", "as_of": days[-1], "first_session": days[0], "sessions": sessions,
        "average_type": "SMA_daily_stored_raw_positive_volume_post_close",
        "direction": direction, "financial_filters": financial,
        "interpretation": "Count applies only to fully observed eligible securities. Above SMA does not prove an uptrend. Never infer an excluded stock is below SMA or substitute EMA.",
        "incomplete_closes": {sym: len(bars.get(sym, {})) for sym in sorted(set(eligible) - complete_symbols)
                              if sym not in invalid},
        "calendar_basis": "observed EGX trading dates (at least two liquid stocks)" if market == "EGX" else "exchange calendar",
        "financial_score_min": float(cutoff) if min_score is not None else None,
        "profitability": "positive_net_income_and_eps" if profitable else None,
        "active_symbols": len(stocks), "fundamental_record_symbols": len(records),
        "fundamental_observed_symbols": len(observed_fundamentals),
        "fundamental_missing_symbols": len(stocks) - len(observed_fundamentals) if financial else None,
        "eligible_financial_symbols": len(eligible),
        "coverage_scope": "eligible_financial_symbols_only_prices" if restricted else "active_market_prices",
        "valid_latest_symbols": sum(days[-1] in r for sym,r in bars.items() if sym not in invalid),
        "complete_history_symbols": len(complete_symbols), "eligible_complete_history": eligible_complete,
        "eligible_missing_history": eligible_priced - eligible_complete,
        "catalog_symbols": len(stocks), "priced_symbols": len(priced_symbols),
        "eligible_priced_symbols": eligible_priced,
        "no_price_data_symbols": len(no_price_data),
        "zero_volume_symbols": sum(1 for sym in set(eligible) & priced_symbols
                                   if sym not in complete_symbols and zero_volume_rows.get(sym)),
        "missing_row_symbols": sum(1 for sym in set(eligible) & priced_symbols
                                   if sym not in complete_symbols and rows_by_symbol.get(sym, 0) < len(days)),
        "coverage_complete": full_coverage,
        "total_matches": len(matches), "returned_matches": min(len(matches), limit),
        "truncated": len(matches) > limit, "matches": matches[:limit],
        "limitations": [*(["Financial strength uses dated fundamentals, not audited current earnings."] if financial else []),
                        "Raw historical stored closes; corporate action adjustments are not inferred.",
                        "Missing or zero-volume sessions and ambiguous duplicate bars excluded; no price guarantee.",
                        "For markets without a verified holiday list, an absent expected trading day is treated as missing, never filled."],
    }
