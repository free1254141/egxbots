"""
api/agentic_chat/analysis_cache.py
Shared Model-Driven & Two-Tier AI Analysis Cache (Tier 1 In-Memory + Tier 2 Supabase market_cache).
Port of the production Vercel caching architecture (web/src/lib/ai/analysis-cache.ts) to Python.

Rules & Mechanics:
1. Demand-driven warming ("السؤال يتسئل مره يتحدد نوعه ويتسخن"):
   - When a canonical repeatable question runs for the first time, the Agentic Pipeline executes and warms the cache.
2. Model-Driven Intent Resolution (Zero-Regex Intent Resolution):
   - In Round 0/1, when DeepSeek emits its tool call (e.g. get_stock(symbol="FWRY")), the system intercepts
     the model's tool call and resolves it to a canonical cache key (`vip_stock_FWRY`) without fragile regexes.
3. Two-Tier Storage:
   - Tier 1: In-Memory cache (0ms latency, 0 CPU).
   - Tier 2: Supabase `market_cache` table (persists across container restarts, deploys, and cold starts).
4. Session-Aware Freshness (Cairo market session):
   - During live trading (Sun-Thu 10:00 - 14:30 Cairo): 15-minute TTL.
   - Outside live trading (after 17:15 daily close job): valid all night and all weekend until the next session opens at 10:00 AM Cairo time.
   - Maximum retention: 4 days (to cover long holidays/weekends).
5. Dynamic Portfolio Personalization with Zero Privacy Leakage:
   - User-specific portfolio lines are sanitized before saving to shared cache.
   - When served, the requesting user's actual position is dynamically queried from Supabase `positions`
     and injected into the report in real time.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from api.stock_aliases import resolve_stock_symbol, ARABIC_STOCK_MAPPINGS, _KNOWN_SYMBOLS
from api.saudi_stock_aliases import SAUDI_STOCK_ALIASES, SAUDI_STOCK_NAMES_AR
from api.gcc_stock_aliases import GCC_UNAMBIGUOUS_ARABIC_ALIASES, GCC_VALID_TICKERS_BY_EXCHANGE
from api.egx_trading_calendar import is_egx_session
from api.agentic_chat.market_registry import (
    EGX_USD_SYMBOLS,
    currency_for_market,
    detect_exchange_from_suffix,
    get_last_completed_session_ready_ts_for_market,
    get_market_config,
    get_market_now,
    is_market_live_session,
    normalize_exchange_code,
)

# Canonical whitelist of known EGX tickers so arbitrary English words (e.g. "ANALYZE", "PRICE", "SWING")
# are never mistaken for ticker symbols in string-based cache key detection.
_VALID_LATIN_TICKERS = frozenset(
    _KNOWN_SYMBOLS
    | set(ARABIC_STOCK_MAPPINGS.values())
    | set(EGX_USD_SYMBOLS)
    | {
        "COMI", "FWRY", "TMGH", "SWDY", "PHDC", "SKPC", "ATQA",
        "CRST", "COSG", "INEG", "ACTF", "EPPK", "VALU", "BIOC",
        "POUL", "EFIC", "EFID", "CERA", "TAQA", "ETRS", "ORHD",
        "OIH", "GBCO", "PRCL", "HDBK", "AMOC", "SUGR", "MFPC",
        "ABUK", "MOSC", "RKAZ", "AIDC", "FTNS", "CNFN", "AMER",
        "CPME", "ICFC", "FERC", "HRHO", "ESRS", "ETEL", "EAST",
        "OCDI", "EMFD", "ADIB", "QNBA", "ISPH", "CLHO", "DSCW",
        "VLMRA", "VLMR", "HALN", "BONY", "AMII", "LUTS", "ACAP",
    }
)

_DYNAMIC_TICKERS_LOCK = threading.Lock()
_DYNAMIC_TICKERS_SET: frozenset[str] = _VALID_LATIN_TICKERS
_DYNAMIC_TICKERS_AT: float = 0.0
_DYNAMIC_TICKERS_TTL = 6 * 3600
_DYNAMIC_TICKERS_RETRY_BACKOFF = 5 * 60


def _get_valid_latin_tickers() -> frozenset[str]:
    """Return static + DB-synced EGX Latin ticker whitelist (cached 6h in RAM; 5m retry backoff on error)."""
    global _DYNAMIC_TICKERS_SET, _DYNAMIC_TICKERS_AT
    now_ts = time.time()
    if (now_ts - _DYNAMIC_TICKERS_AT) < _DYNAMIC_TICKERS_TTL or is_test_environment():
        return _DYNAMIC_TICKERS_SET
    with _DYNAMIC_TICKERS_LOCK:
        now_ts = time.time()
        if (now_ts - _DYNAMIC_TICKERS_AT) < _DYNAMIC_TICKERS_TTL:
            return _DYNAMIC_TICKERS_SET
        merged = set(_VALID_LATIN_TICKERS)
        fetched_ok = False
        try:
            from api.stock_ai import _init_supabase, supabase
            _init_supabase()
            if supabase is not None:
                res = supabase.table("stocks").select("symbol").limit(600).execute()
                rows = res.data or []
                for row in rows:
                    sym = str(row.get("symbol") or "").strip().upper().replace(".CA", "")
                    if sym and re.fullmatch(r"[A-Z0-9]{2,10}", sym):
                        merged.add(sym)
                fetched_ok = True
        except Exception:
            fetched_ok = False
        _DYNAMIC_TICKERS_SET = frozenset(merged)
        _DYNAMIC_TICKERS_AT = (
            now_ts if fetched_ok else (now_ts - _DYNAMIC_TICKERS_TTL + _DYNAMIC_TICKERS_RETRY_BACKOFF)
        )
        return _DYNAMIC_TICKERS_SET

logger = logging.getLogger("agentic_chat.cache")

CAIRO_TZ = ZoneInfo("Africa/Cairo")
LIVE_SESSION_TTL_SECONDS = 15 * 60  # 15 minutes during live trading
LIVE_EOD_SCAN_TTL_SECONDS = 60 * 60  # 60 minutes intraday for EOD-driven scans (Wyckoff accumulation / open recs / traps)
_EOD_SCAN_CACHE_KEYS = frozenset({
    "vip_accumulation",
    "vip_tech_screener",
    "vip_open_recommendations",
    "vip_open_recommendations_sharia",
    "vip_disclosures",
    "vip_price_traps",
})
MAX_OFF_HOURS_AGE_SECONDS = 4 * 24 * 3600  # Never serve anything older than 4 days
MAX_MEMORY_CACHE_ENTRIES = 1500

SESSION_OPEN_MIN = 10 * 60  # 10:00 Cairo
SESSION_CLOSE_MIN = 14 * 60 + 30  # 14:30 Cairo
DATA_READY_MIN = 17 * 60 + 15  # 17:15 Cairo (after 17:00 daily close job completes)
TRADING_WEEKDAYS = {6, 0, 1, 2, 3}  # Sunday(6), Monday(0), Tuesday(1), Wednesday(2), Thursday(3)

NEUTRAL_PORTFOLIO_LINE = "📌 **حالة السهم في محفظتك:** السهم غير مسجل ضمن مراكز محفظتك الاستثمارية المحفوظة."
PORTFOLIO_LINE_SOURCE = r"(?:•\s*)?📌\s*(?:\*\*)?حالة السهم في محفظتك:(?:\*\*)?[^\n]+"
PERSONAL_SYNTHESIS_REGEX = re.compile(r"مركزك الحالي عند [0-9.]+[^\n,،.]*[,،.]?\s*", re.IGNORECASE)
PERSONAL_SENTENCE_REGEX = re.compile(r"(?:مركزك|مراكزك|محفظتك|محفظتي|متوسط شراء|لديك\s+\d+\s+سهم)", re.IGNORECASE)
LINE_PLACEHOLDER = "\uE000"

# Tier 1 In-Memory Storage
_memory_cache: Dict[str, Dict[str, Any]] = {}
_memory_lock = threading.RLock()
_inflight_locks: Dict[str, threading.Lock] = {}
_inflight_meta_lock = threading.Lock()


def get_inflight_cache_lock(cache_key: str) -> threading.Lock:
    """Return a per-key lock for Single-Flight request coalescing so concurrent identical queries only compute once."""
    with _inflight_meta_lock:
        if len(_inflight_locks) > 2000:
            # Prune unlocked entries if dictionary grows large
            unlocked = [k for k, lk in list(_inflight_locks.items()) if not lk.locked()]
            for k in unlocked[:1000]:
                _inflight_locks.pop(k, None)
        lk = _inflight_locks.get(cache_key)
        if lk is None:
            lk = threading.Lock()
            _inflight_locks[cache_key] = lk
        return lk


def clear_analysis_cache() -> None:
    """Clear in-memory Tier 1 cache."""
    with _memory_lock:
        _memory_cache.clear()


def prune_memory_cache() -> None:
    """Prune expired and oldest items if memory cache exceeds capacity."""
    with _memory_lock:
        if len(_memory_cache) <= MAX_MEMORY_CACHE_ENTRIES:
            return
        now_ts = time.time()
        expired_keys = [
            k for k, v in _memory_cache.items()
            if (now_ts - v.get("computed_at", 0)) > MAX_OFF_HOURS_AGE_SECONDS
        ]
        for k in expired_keys:
            _memory_cache.pop(k, None)

        if len(_memory_cache) > MAX_MEMORY_CACHE_ENTRIES:
            # Drop oldest 100 entries
            sorted_keys = sorted(_memory_cache.keys(), key=lambda k: _memory_cache[k].get("computed_at", 0))
            for k in sorted_keys[:100]:
                _memory_cache.pop(k, None)


# ---------------------------------------------------------------------------
# Cairo Market Session & Freshness Helpers
# ---------------------------------------------------------------------------

def get_cairo_now() -> dt.datetime:
    try:
        return dt.datetime.now(CAIRO_TZ)
    except Exception:
        return dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=2)


def is_egx_live_session(now_cairo: Optional[dt.datetime] = None) -> bool:
    """True if currently inside EGX live trading session (Sun-Thu 10:00 - 14:30 Cairo, excl. holidays)."""
    cairo_dt = now_cairo or get_cairo_now()
    if cairo_dt.weekday() not in TRADING_WEEKDAYS or not is_egx_session(cairo_dt):
        return False
    current_minutes = cairo_dt.hour * 60 + cairo_dt.minute
    return SESSION_OPEN_MIN <= current_minutes < SESSION_CLOSE_MIN


def get_last_completed_session_ready_ts(now_cairo: dt.datetime) -> Optional[float]:
    """Return Cairo timestamp (17:15) of the most recently completed EGX trading session."""
    current_minutes = now_cairo.hour * 60 + now_cairo.minute
    today = now_cairo.date()
    for back in range(0, 14):
        candidate_day = today - dt.timedelta(days=back)
        if not is_egx_session(candidate_day):
            continue
        if back == 0 and current_minutes < SESSION_CLOSE_MIN:
            continue
        ready_hour, ready_min = divmod(DATA_READY_MIN, 60)
        ready_dt = dt.datetime(
            candidate_day.year,
            candidate_day.month,
            candidate_day.day,
            ready_hour,
            ready_min,
            0,
            tzinfo=CAIRO_TZ,
        )
        return ready_dt.timestamp()
    return None


def resolve_cache_validity(
    computed_at_ts: float,
    now_ts: Optional[float] = None,
    market: str = "EGX",
    *,
    cache_key: Optional[str] = None,
) -> bool:
    """
    Decide whether a cached entry may still be served for ANY registered exchange:
    - Always valid for the first 15 minutes (or 60 minutes for EOD-driven scans like `vip_accumulation`).
    - During live session of `market`: never valid beyond its live TTL.
    - Outside session: valid only if computed at or after the latest completed session's
      post-close ready time for `market`, so weekend/holiday checks never serve older sessions.
    """
    if now_ts is None:
        now_ts = time.time()
    age_seconds = now_ts - computed_at_ts

    if age_seconds < -60.0:
        return False  # Clock skew guard
    live_ttl = LIVE_EOD_SCAN_TTL_SECONDS if (cache_key in _EOD_SCAN_CACHE_KEYS) else LIVE_SESSION_TTL_SECONDS
    if age_seconds < live_ttl:
        return True
    if age_seconds > MAX_OFF_HOURS_AGE_SECONDS:
        return False

    exch = normalize_exchange_code(market)
    local_dt = get_market_now(exch, now_ts=now_ts)

    # If inside live trading session for this exchange, never serve anything older than 15 minutes
    if is_market_live_session(exch, local_dt):
        return False

    # Calendar/weekend rollover guard:
    # A Saturday holiday reply saying "النهارده السبت — الجلسة القادمة الأحد" must NEVER be served on Sunday morning,
    # and Thursday EOD cached text must not bleed across a multi-day weekend onto Sunday/holiday mornings when stale,
    # while Wednesday 17:30 -> Thursday 08:30 (trading day overnight, day_delta == 1) remains valid.
    computed_local_dt = get_market_now(exch, now_ts=computed_at_ts)
    if computed_local_dt.date() != local_dt.date():
        try:
            trading_weekdays = tuple(get_market_config(exch).trading_weekdays)
        except Exception:
            trading_weekdays = (6, 0, 1, 2, 3)
        day_delta = (local_dt.date() - computed_local_dt.date()).days
        if computed_local_dt.weekday() not in trading_weekdays or day_delta >= 2:
            return False

    try:
        ready_ts = (
            get_last_completed_session_ready_ts(local_dt)
            if exch == "EGX"
            else get_last_completed_session_ready_ts_for_market(exch, local_dt)
        )
        if ready_ts is not None:
            return computed_at_ts >= ready_ts
    except Exception as e:
        logger.warning(f"[analysis_cache] Freshness check warning ({exch}): {e}")

    return age_seconds < (60 * 60)  # Default 1 hour fallback outside session


def is_cache_entry_valid(
    entry_or_ts: Any,
    now: Optional[Any] = None,
) -> bool:
    """
    Check freshness for a cache entry dict or timestamp against a datetime or timestamp.
    """
    computed_at_ts = entry_or_ts.get("computed_at", 0.0) if isinstance(entry_or_ts, dict) else float(entry_or_ts)
    if now is None:
        now_ts = time.time()
    elif isinstance(now, (dt.datetime, dt.date)):
        now_ts = now.timestamp()
    else:
        now_ts = float(now)
    return resolve_cache_validity(computed_at_ts, now_ts)


# ---------------------------------------------------------------------------
# Privacy: Neutralize / Re-inject Portfolio Information
# ---------------------------------------------------------------------------

def sanitize_analysis_for_cache(reply: str, keep_portfolio_line: bool = True) -> str:
    """
    Remove anything user-specific from an answer before it enters the shared cache.
    Replaces personal position sentences with a neutral portfolio line.
    """
    if not reply:
        return reply

    text = PERSONAL_SYNTHESIS_REGEX.sub("", reply)
    text = re.sub(PORTFOLIO_LINE_SOURCE, LINE_PLACEHOLDER if keep_portfolio_line else "", text)

    cleaned_lines = []
    for line in text.split("\n"):
        if line.strip() == LINE_PLACEHOLDER:
            cleaned_lines.append(LINE_PLACEHOLDER)
            continue
        if not PERSONAL_SENTENCE_REGEX.search(line):
            cleaned_lines.append(line)
            continue
        if line.strip().startswith("|"):
            continue  # Drop personal table rows
        # Filter personal sentences within line
        kept = [
            s.strip() for s in re.split(r"(?<=[.؟!؛])\s+", line)
            if s.strip() and not PERSONAL_SENTENCE_REGEX.search(s)
        ]
        if kept:
            cleaned_lines.append(" ".join(kept))

    final_text = "\n".join(cleaned_lines).replace(LINE_PLACEHOLDER, NEUTRAL_PORTFOLIO_LINE)
    return final_text


def personalize_cached_analysis(
    base_reply: str,
    user_id: Optional[str],
    symbol: Optional[str],
    telegram_user_id: Optional[int] = None,
    market: str = "EGX",
) -> str:
    """
    Re-inject the requesting user's real position into a cached stock analysis.
    User A's holdings can never reach user B: the cache only stores the neutral line.
    Supports both website-linked accounts (`positions`) and unlinked Telegram private
    accounts (`telegram_vip_chat_state.portfolio_state`).
    """
    if not base_reply or not re.search(PORTFOLIO_LINE_SOURCE, base_reply):
        return base_reply

    user_portfolio_line = NEUTRAL_PORTFOLIO_LINE
    curr_lbl = currency_for_market(market)

    if symbol and (telegram_user_id is not None or user_id):
        try:
            from api.stock_ai import _init_supabase, supabase
            _init_supabase()
            sym = symbol.upper().strip()
            pos: Optional[Dict[str, Any]] = None
            if telegram_user_id is not None:
                tg_res = (
                    supabase.table("telegram_vip_chat_state")
                    .select("portfolio_state")
                    .eq("telegram_user_id", int(telegram_user_id))
                    .limit(1)
                    .execute()
                )
                tg_rows = tg_res.data or []
                raw_pf = (tg_rows[0].get("portfolio_state") if tg_rows and isinstance(tg_rows[0], dict) else None) or {}
                for item in raw_pf.get("positions") or []:
                    if isinstance(item, dict) and str(item.get("symbol", "")).upper() == sym:
                        pos = item
                        break
            elif user_id:
                res = (
                    supabase.table("positions")
                    .select("quantity, entry_price, status_price")
                    .eq("user_id", user_id)
                    .eq("symbol", sym)
                    .eq("status", "open")
                    .limit(1)
                    .execute()
                )
                positions = res.data or []
                if positions:
                    pos = positions[0]

            if pos and float(pos.get("quantity") or 0) > 0:
                qty = int(float(pos.get("quantity") or 0))
                entry = float(pos.get("entry_price") or 0)

                price_match = re.search(r"السعر الأخير:\s*`?([0-9.]+)", base_reply)
                current_price = float(price_match.group(1)) if price_match else float(pos.get("status_price") or 0)

                pnl_str = ""
                if entry > 0 and current_price > 0:
                    pnl_pct = ((current_price - entry) / entry) * 100
                    sign = "+" if pnl_pct >= 0 else ""
                    label = "أرباح غير محققة" if pnl_pct >= 0 else "خسارة غير محققة"
                    pnl_str = f" ({label}: {sign}{pnl_pct:.2f}%)"

                user_portfolio_line = (
                    f"📌 **حالة السهم في محفظتك:** مسجل لديك {qty} سهم بمتوسط شراء {entry:.2f} {curr_lbl}{pnl_str}."
                )
        except Exception as err:
            logger.warning(f"[analysis_cache] Error personalizing cached analysis: {err}")

    return re.sub(PORTFOLIO_LINE_SOURCE, lambda _: user_portfolio_line, base_reply)


# ---------------------------------------------------------------------------
# Model-Driven Tool Call Resolver (The Core Intelligence)
# ---------------------------------------------------------------------------

_TICKER_ALNUM_RE = re.compile(r"^[A-Z0-9]{2,12}$")
_MARKET_KEYWORDS = frozenset({"EGX", "MARKET", "ALL", "TASI", "SAUDI", "QSE", "DFM", "ADX", "KSE"})
_NON_TICKER_CACHE_WORDS = frozenset({
    "STOCKS", "STOCK", "PRICE", "PRICES", "CHART", "NEWS", "BUY", "SELL", "HOLD",
    "SCAN", "TRAPS", "TOP", "BEST", "PRO", "VIP", "HELP", "START", "VALUE",
})
_UNCACHEABLE_ERROR_MARKERS = (
    "لم يتم العثور على بيانات لسهم",
    "لم يتم العثور على السهم",
    "الرمز غير معروف",
    "الرمز غير متاح",
    "بدون أي بيانات سعر",
    "لا تتوفر بيانات فنية",
    "لا تتوفر بيانات حالياً",
    "البيانات غير متوفرة",
    "السهم غير متوفر",
    "الرمز غير متوفر",
    "غير متاح في قاعدة البيانات",
    "تعذر الاتصال بمحرك الذكاء الاصطناعي",
)


def is_uncacheable_error_reply(reply: Optional[str]) -> bool:
    """Return True if reply is a missing-symbol or transient-error message that must never enter shared cache."""
    if not reply:
        return True
    head = reply[:350]
    return any(marker in head for marker in _UNCACHEABLE_ERROR_MARKERS)


def _normalize_ticker_for_cache(raw_sym: Any) -> Optional[str]:
    """Normalize a symbol or Arabic/English company name to an ASCII uppercase ticker (EGX, TASI, QSE, DFM, ADX, ...)."""
    if not isinstance(raw_sym, str) or not raw_sym.strip():
        return None
    suf_hit = detect_exchange_from_suffix(raw_sym)
    sym = suf_hit[0] if suf_hit else raw_sym.strip().upper().replace(".CA", "")
    if sym in _MARKET_KEYWORDS or sym in _NON_TICKER_CACHE_WORDS:
        return None
    # Explicit non-EGX suffix (e.g. QNBK.QA, EMAAR.DU, 2222.SR): NEVER pass through EGX alias mangling!
    if suf_hit and suf_hit[1] != "EGX":
        return sym if _TICKER_ALNUM_RE.fullmatch(sym) else None
    if _TICKER_ALNUM_RE.fullmatch(sym):
        if sym in _KNOWN_SYMBOLS:
            return sym
        # Exact EGX alias override (e.g. CIB -> COMI) without blind substring mangling of QNBK/AIRARABIA/EMAAR
        exact_alias = ARABIC_STOCK_MAPPINGS.get(sym) or ARABIC_STOCK_MAPPINGS.get(raw_sym.strip())
        if exact_alias and _TICKER_ALNUM_RE.fullmatch(exact_alias.strip().upper()):
            return exact_alias.strip().upper()
        return sym
    resolved = resolve_stock_symbol(raw_sym)
    if resolved:
        clean = resolved.strip().upper().replace(".CA", "")
        if clean not in _MARKET_KEYWORDS and clean not in _NON_TICKER_CACHE_WORDS and _TICKER_ALNUM_RE.fullmatch(clean):
            return clean
    return None


def parse_tool_call_arguments(tc: Any) -> Dict[str, Any]:
    """Safely parse a DeepSeek tool call's arguments into a dict."""
    fn = tc.get("function", {}) if isinstance(tc, dict) else {}
    raw_args = fn.get("arguments", "{}")
    if isinstance(raw_args, dict):
        return dict(raw_args)
    try:
        parsed = json.loads(raw_args or "{}")
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def inspect_tool_calls_followup_flags(tool_calls: List[Dict[str, Any]]) -> Tuple[bool, bool]:
    """
    Inspect model-driven `is_contextual_followup` markers across Round-1 tool calls.
    Returns `(has_followup_true, explicit_standalone)`:
      - `has_followup_true`: True if any tool call explicitly set `is_contextual_followup=True`.
      - `explicit_standalone`: True iff non-empty, zero True flags, and >=1 tool explicitly set False.
    """
    if not tool_calls or not isinstance(tool_calls, list):
        return False, False
    has_true = False
    has_false = False
    for tc in tool_calls:
        t_args = parse_tool_call_arguments(tc)
        flag = t_args.get("is_contextual_followup")
        if flag is True:
            has_true = True
        elif flag is False:
            has_false = True
    return has_true, (not has_true and has_false)


def resolve_tool_call_to_cache_key(tool_name: str, args: Dict[str, Any]) -> Optional[str]:
    """
    Zero-Regex Intent Resolution:
    When DeepSeek decides the tool call in Round 0/1, resolve the canonical tool invocation
    into a standardized cache key.
    """
    if not tool_name:
        return None
    safe_args = args if isinstance(args, dict) else {}
    if safe_args.get("is_contextual_followup") is True:
        return None
    if (
        tool_name in ("get_news", "get_disclosures")
        and os.getenv("EGX_GROUNDED_DISCLOSURES_CHAT", "off") == "verified"
        and normalize_exchange_code(safe_args.get("market")) == "EGX"
    ):
        # These tools previously shared keys with legacy unverified data and compound replies.
        return None

    # 1. Single Stock Analysis & Levels (reject multi-symbol batches)
    if tool_name in ("get_stock", "get_stock_levels"):
        raw_symbols_list = safe_args.get("symbols")
        if isinstance(raw_symbols_list, list) and len(raw_symbols_list) > 1:
            return None
        raw_sym = safe_args.get("symbol")
        if not raw_sym and isinstance(raw_symbols_list, list) and len(raw_symbols_list) == 1:
            raw_sym = raw_symbols_list[0]
        sym = _normalize_ticker_for_cache(raw_sym)
        if not sym:
            return None
        return f"vip_stock_{sym}"

    # 2. Recommendations (reject filtered queries like sharia_only, specific symbols, or closed/historical status)
    if tool_name == "get_recommendations":
        if safe_args.get("sharia_only") or safe_args.get("symbols") or safe_args.get("symbol"):
            return None
        status = str(safe_args.get("status") or "").strip().lower()
        if status and status not in ("open", "active"):
            return None
        timeframe = str(safe_args.get("timeframe") or "").lower()
        if "last_week" in timeframe or "past" in timeframe:
            return "vip_recs_last_week"
        if "this_week" in timeframe:
            return "vip_recs_this_week"
        return "vip_open_recommendations"

    # 3. Accumulation & Wyckoff Smart Money Flow
    if tool_name == "get_accumulation_stocks":
        if (
            safe_args.get("sharia_only")
            or safe_args.get("sector")
            or safe_args.get("symbols")
            or safe_args.get("symbol")
        ):
            return None
        return "vip_accumulation"

    # 4. Market Overview & Top Movers
    if tool_name == "get_market":
        metric = str(safe_args.get("metric") or safe_args.get("type") or "").lower()
        if any(w in metric for w in ("top", "gainers", "losers", "movers")):
            return "vip_top_stocks"
        if "sector" in metric:
            return "vip_top_sectors"
        return "vip_market_summary"

    # 5. Technical Screener / Scans (scoped by preset so top_losers never collides with rsi_oversold)
    if tool_name in ("get_technical_scan", "screen_stocks"):
        if (
            safe_args.get("sharia_only")
            or safe_args.get("sector")
            or safe_args.get("symbols")
            or safe_args.get("symbol")
        ):
            return None
        raw_preset = str(safe_args.get("preset") or "").strip().lower()
        preset_slug = re.sub(r"[^a-z0-9_]+", "_", raw_preset).strip("_")
        if not preset_slug or preset_slug == "momentum_and_volume":
            return "vip_tech_screener"
        return f"vip_tech_screener_{preset_slug}"

    # 6. Two-Stock Comparison
    if tool_name == "get_comparison":
        raw_symbols = safe_args.get("symbols") or [safe_args.get("symbol1"), safe_args.get("symbol2")]
        valid_symbols = []
        for s in (raw_symbols or []):
            ns = _normalize_ticker_for_cache(s)
            if ns and ns not in valid_symbols:
                valid_symbols.append(ns)
        if len(valid_symbols) == 2:
            valid_symbols.sort()
            return f"vip_compare_{valid_symbols[0]}_{valid_symbols[1]}"
        return None

    # 7. Fair Value
    if tool_name == "get_fair_value":
        if safe_args.get("sharia_only"):
            return None
        raw_symbols_list = safe_args.get("symbols")
        if isinstance(raw_symbols_list, list) and len(raw_symbols_list) > 1:
            return None
        raw_sym = safe_args.get("symbol")
        if not raw_sym and isinstance(raw_symbols_list, list) and len(raw_symbols_list) == 1:
            raw_sym = raw_symbols_list[0]
        if raw_sym:
            sym = _normalize_ticker_for_cache(raw_sym)
            return f"vip_fair_value_{sym}" if sym else None
        return "vip_fair_value_undervalued"

    # 8. Market News (supports both singular symbol and plural symbols list)
    if tool_name == "get_news":
        raw_symbols_list = safe_args.get("symbols")
        if isinstance(raw_symbols_list, list) and len(raw_symbols_list) > 1:
            return None
        raw_sym = safe_args.get("symbol")
        if not raw_sym and isinstance(raw_symbols_list, list) and len(raw_symbols_list) == 1:
            raw_sym = raw_symbols_list[0]
        if raw_sym and str(raw_sym).strip().upper() not in _MARKET_KEYWORDS:
            sym = _normalize_ticker_for_cache(raw_sym)
            return f"vip_news_{sym}" if sym else None
        return "vip_market_news"

    # 9. Disclosures (market-wide shares vip_market_news with get_news; single stock shares vip_news_{sym})
    if tool_name == "get_disclosures":
        disc_type = str(safe_args.get("disclosure_type") or "").strip().lower()
        if disc_type and disc_type != "all":
            return None
        raw_sym = safe_args.get("symbol")
        if raw_sym and str(raw_sym).strip().upper() not in _MARKET_KEYWORDS:
            sym = _normalize_ticker_for_cache(raw_sym)
            return f"vip_news_{sym}" if sym else None
        return "vip_market_news"

    # 10. Price Traps Radar (single stock or market-wide)
    if tool_name == "get_price_traps":
        raw_sym = safe_args.get("symbol")
        if raw_sym and str(raw_sym).strip().upper() not in _MARKET_KEYWORDS:
            sym = _normalize_ticker_for_cache(raw_sym)
            return f"vip_traps_{sym}" if sym else None
        return "vip_price_traps"

    # 11. Sharia Cleanser (default non-custom stock check -> isolated vip_stock_{sym}_sharia; multi-tool batch resolves to vip_stock_{sym})
    if tool_name == "get_sharia_cleanser":
        if safe_args.get("coupon_per_share") is not None or safe_args.get("purification_rate_pct") is not None:
            return None
        sh = safe_args.get("shares_count")
        if sh not in (None, 1000, 1000.0):
            return None
        raw_sym = safe_args.get("symbol")
        if raw_sym:
            sym = _normalize_ticker_for_cache(raw_sym)
            return f"vip_stock_{sym}_sharia" if sym else None
        return None

    # 12. Dividends (single stock -> isolated vip_stock_{sym}_divs; multi-tool batch resolves to vip_stock_{sym})
    if tool_name == "get_dividends":
        raw_syms = safe_args.get("symbols")
        if isinstance(raw_syms, list) and len(raw_syms) == 1:
            sym = _normalize_ticker_for_cache(raw_syms[0])
            return f"vip_stock_{sym}_divs" if sym else None
        raw_sym = safe_args.get("symbol")
        if raw_sym and str(raw_sym).strip().upper() not in _MARKET_KEYWORDS:
            sym = _normalize_ticker_for_cache(raw_sym)
            return f"vip_stock_{sym}_divs" if sym else None
        return None

    return None


def resolve_tool_calls_to_cache_key(tool_calls: List[Dict[str, Any]]) -> Optional[str]:
    """
    Resolve 1 or more DeepSeek Round-1 tool calls into a single canonical cache key.
    Rejects compound batches if any tool call is non-cacheable (e.g. portfolio, sharia, filtered scan)
    or explicitly flagged as a contextual follow-up.
    """
    if not tool_calls or not isinstance(tool_calls, list):
        return None

    parsed: List[Tuple[str, Dict[str, Any], Optional[str]]] = []
    for tc in tool_calls:
        fn = tc.get("function", {}) if isinstance(tc, dict) else {}
        t_name = fn.get("name", "") or ""
        t_args = parse_tool_call_arguments(tc)
        if t_args.get("is_contextual_followup") is True:
            return None
        k = resolve_tool_call_to_cache_key(t_name, t_args)
        parsed.append((t_name, t_args, k))

    if len(parsed) == 1:
        return parsed[0][2]

    # Any non-cacheable tool in a parallel batch disqualifies the whole batch from shared caching
    if any(p[2] is None for p in parsed):
        return None

    keys = [p[2] for p in parsed]
    if len(set(keys)) == 1:
        return keys[0]

    # Parallel single-stock tools for one symbol (technical + fair value + news/disclosures + traps + sharia + dividends)
    stock_tool_names = {
        "get_stock",
        "get_stock_levels",
        "get_fair_value",
        "get_news",
        "get_disclosures",
        "get_price_traps",
        "get_sharia_cleanser",
        "get_dividends",
    }
    names_set = {p[0] for p in parsed}
    if names_set.issubset(stock_tool_names) and (
        "get_stock" in names_set or "get_stock_levels" in names_set
    ):
        syms = set()
        for _t_name, t_args, k in parsed:
            # Ensure supporting tools target the stock itself (not market-wide screens)
            if _t_name in ("get_news", "get_disclosures") and k == "vip_market_news":
                return None
            if _t_name == "get_fair_value" and k == "vip_fair_value_undervalued":
                return None
            if _t_name == "get_price_traps" and k == "vip_price_traps":
                return None
            raw_sym = t_args.get("symbol")
            if not raw_sym and isinstance(t_args.get("symbols"), list) and len(t_args["symbols"]) == 1:
                raw_sym = t_args["symbols"][0]
            clean_sym = _normalize_ticker_for_cache(raw_sym)
            if not clean_sym:
                return None
            syms.add(clean_sym)
        if len(syms) == 1:
            return f"vip_stock_{next(iter(syms))}"

    # Parallel open recommendations discovery (keep pure recommendations isolated from full market-pulse + screener)
    if "get_recommendations" in names_set and names_set.issubset(
        {
            "get_recommendations",
            "get_technical_scan",
            "screen_stocks",
            "get_accumulation_stocks",
            "get_market",
            "get_price_traps",
            "get_news",
            "get_disclosures",
        }
    ):
        recs_keys = [p[2] for p in parsed if p[0] == "get_recommendations"]
        market_ok = all(p[2] == "vip_market_summary" for p in parsed if p[0] == "get_market")
        if recs_keys and market_ok and len(set(recs_keys)) == 1:
            if names_set == {"get_recommendations", "get_market"}:
                return recs_keys[0]
            scan_ok = all(
                p[2] == "vip_tech_screener"
                for p in parsed
                if p[0] in ("get_technical_scan", "screen_stocks")
            )
            acc_ok = all(
                p[2] == "vip_accumulation"
                for p in parsed
                if p[0] == "get_accumulation_stocks"
            )
            traps_ok = all(
                p[2] == "vip_price_traps"
                for p in parsed
                if p[0] == "get_price_traps"
            )
            news_ok = all(
                p[2] == "vip_market_news"
                for p in parsed
                if p[0] in ("get_news", "get_disclosures")
            )
            if recs_keys[0] in ("vip_open_recommendations", "vip_recs_this_week"):
                if "get_market" in names_set and any(
                    t in names_set
                    for t in (
                        "get_technical_scan",
                        "screen_stocks",
                        "get_accumulation_stocks",
                        "get_price_traps",
                        "get_news",
                        "get_disclosures",
                    )
                ):
                    if scan_ok and acc_ok and traps_ok and news_ok:
                        return "vip_market_pulse_and_recs"
                    return None
                if recs_keys[0] == "vip_open_recommendations" and scan_ok and acc_ok and traps_ok and news_ok:
                    return "vip_open_recommendations"
                return None

    # Parallel Market / Technical Screener / Top Gainers discovery
    if names_set.issubset({"get_market", "get_accumulation_stocks", "get_technical_scan", "screen_stocks"}):
        market_ok = all(p[2] == "vip_market_summary" for p in parsed if p[0] == "get_market")
        if market_ok:
            if "get_accumulation_stocks" in names_set:
                acc_keys = [p[2] for p in parsed if p[0] == "get_accumulation_stocks"]
                if acc_keys and len(set(acc_keys)) == 1:
                    return acc_keys[0]
            scan_keys = [p[2] for p in parsed if p[0] in ("get_technical_scan", "screen_stocks")]
            if scan_keys and len(set(scan_keys)) == 1:
                if scan_keys[0] == "vip_tech_screener_top_gainers":
                    return "vip_top_stocks"
                if "get_market" in names_set and scan_keys[0] == "vip_tech_screener":
                    return "vip_market_and_screener"
                return scan_keys[0]

    # Parallel News / Disclosures without get_market -> canonical vip_market_news
    if not ("get_market" in names_set) and names_set.issubset({"get_news", "get_disclosures"}):
        news_keys = [p[2] for p in parsed]
        if news_keys and all(k == "vip_market_news" for k in news_keys):
            return "vip_market_news"

    # Parallel Market Summary + Market-Wide News/Disclosures -> canonical vip_market_summary
    if "get_market" in names_set and names_set.issubset({"get_market", "get_news", "get_disclosures"}):
        market_ok = all(p[2] == "vip_market_summary" for p in parsed if p[0] == "get_market")
        news_ok = all(p[2] == "vip_market_news" for p in parsed if p[0] in ("get_news", "get_disclosures"))
        if market_ok and news_ok:
            return "vip_market_summary"

    return None


# ---------------------------------------------------------------------------
# String-Based Canonical Key Resolver (Early Check Fallback)
# ---------------------------------------------------------------------------

_TASHKEEL_RE = re.compile(r"[\u0617-\u061A\u064B-\u0652\u0640]")


def _normalize_ar_for_cache(text: str) -> str:
    """Normalize Arabic character variants (hamza, alef maqsura, ta marbuta, tashkeel) for cache keys."""
    if not text:
        return ""
    s = _TASHKEEL_RE.sub("", text.lower())
    s = re.sub(r"[أإآٱ]", "ا", s)
    s = s.replace("ى", "ي").replace("ة", "ه").replace("ؤ", "و").replace("ئ", "ي")
    return s


PERSONAL_WORDS = {
    _normalize_ar_for_cache(w)
    for w in {
        "محفظتي", "محفظتك", "محفظه", "محفظة", "اسهمي", "أسهمي", "متوسطي",
        "شرائي", "اشتريت", "شريت", "بعت", "معايا", "عندي", "عالق", "متعلق",
        "خسران", "خسرت", "كسبان", "رصيدي", "فلوسي", "مركزي", "مراكزي",
    }
}

DIALOGUE_WORDS = {
    _normalize_ar_for_cache(w)
    for w in {
        "ليه", "لماذا", "ازاي", "كيف", "اشمعني", "اشمعنا", "امتي", "امتى", "متي", "متى",
        "لو", "اذا", "افرض", "تفتكر", "تتوقع", "اشرح", "اشرحلي", "فهمني", "باك", "backtest",
        "غلط", "خطا", "تفهم", "تفهمني", "فهمتني", "اقصد", "قصدي", "مقصود", "اخبرتك",
        "محدثه", "محدثة", "قديمه", "قديمة", "مصداقيه", "مصداقية", "مشكله", "مشكلة",
        "موقوف", "متوقف", "متاخر", "متأخر", "شكوى", "عطل", "يضعف", "تضعف",
    }
}

_MARKET_CONSTRAINT_PHRASES = tuple(
    _normalize_ar_for_cache(p)
    for p in (
        " خارج المقصور", " المقصور", " otc ",
        " شرعي", " الشرعي", " شريعه", " الشريعه", " حلال", " اسلامي", " الاسلامي", " sharia ", " egx33",
        " قطاع ", " لقطاع ", " بقطاع ", " اقل من ", " الاقل من ", " لاقل من ",
        " تحت سعر", " فوق سعر", " مضاربه لحظ", " غير ", " ماعدا ", " بدون ",
    )
)

_EXCHANGE_SCOPE_PHRASES: Dict[str, Tuple[str, ...]] = {
    "EGX": tuple(
        _normalize_ar_for_cache(p)
        for p in (" مصر", " المصري", " البورصه المصريه", " السوق المصري", " egx ")
    ),
    "TADAWUL": tuple(
        _normalize_ar_for_cache(p)
        for p in (" سعود", " السعود", " تاسي", " سوق تداول", " في تداول", " tadawul ")
    ),
    "QSE": tuple(
        _normalize_ar_for_cache(p)
        for p in (" قطر", " القطري", " القطريه", " سوق قطر", " بورصه قطر", " qse ")
    ),
    "DFM": tuple(
        _normalize_ar_for_cache(p)
        for p in (" دبي", " سوق دبي", " بورصه دبي", " الامارات", " الاماراتي", " الاماراتيه", " dfm ")
    ),
    "ADX": tuple(
        _normalize_ar_for_cache(p)
        for p in (" ابوظبي", " ابو ظبي", " سوق ابوظبي", " بورصه ابوظبي", " الامارات", " الاماراتي", " الاماراتيه", " adx ")
    ),
}
_SAUDI_SCOPE_PHRASES = frozenset(_EXCHANGE_SCOPE_PHRASES["TADAWUL"])


def _build_sorted_saudi_cache_aliases() -> Tuple[Tuple[str, str], ...]:
    merged: Dict[str, str] = {}
    for k, sym in SAUDI_STOCK_ALIASES.items():
        if k and sym and not str(k).strip().isdigit():
            merged.setdefault(_normalize_ar_for_cache(str(k)), str(sym).strip().upper())
    for sym, ar_name in SAUDI_STOCK_NAMES_AR.items():
        if sym and ar_name:
            merged.setdefault(_normalize_ar_for_cache(str(ar_name)), str(sym).strip().upper())
    return tuple(sorted(merged.items(), key=lambda kv: len(kv[0]), reverse=True))


_SAUDI_SORTED_CACHE_ALIASES: Tuple[Tuple[str, str], ...] = _build_sorted_saudi_cache_aliases()
_GCC_SORTED_CACHE_ALIASES: Dict[str, Tuple[Tuple[str, str], ...]] = {
    exch_k: tuple(
        sorted(
            ((_normalize_ar_for_cache(k), v) for k, v in alias_map.items()),
            key=lambda kv: len(kv[0]),
            reverse=True,
        )
    )
    for exch_k, alias_map in GCC_UNAMBIGUOUS_ARABIC_ALIASES.items()
}

_INTRADAY_CANONICAL_ALLOWED_WORDS = frozenset(
    _normalize_ar_for_cache(w)
    for w in (
        "اشارات", "اشاره", "توصيات", "توصيه", "المضاربه", "مضاربه", "اللحظيه", "اللحظي", "لحظيه", "لحظي",
        "اليوم", "النهارده", "النهاردة", "الان", "حاليا", "دلوقتي", "هات", "اعطني", "وريني", "قولي", "عايز", "عاوز",
        "اقوي", "افضل", "اهم", "احسن", "السوق", "البورصه", "المصريه", "المصري", "مصر", "في", "فى", "علي", "على", "من", "ل",
    )
)
_INTRADAY_EXCH_WORDS: Dict[str, frozenset] = {
    "TADAWUL": frozenset(_normalize_ar_for_cache(w) for w in ("السعودي", "السعوديه", "تاسي", "تداول")),
    "QSE": frozenset(_normalize_ar_for_cache(w) for w in ("قطر", "القطري", "القطريه")),
    "DFM": frozenset(_normalize_ar_for_cache(w) for w in ("دبي", "الامارات", "الاماراتي")),
    "ADX": frozenset(_normalize_ar_for_cache(w) for w in ("ابوظبي", "الامارات", "الاماراتي")),
}


_PURE_STOCK_QUERY_WORDS = {
    _normalize_ar_for_cache(w)
    for w in {
        # Direct analysis verbs & nouns
        "حلل", "حللي", "تحليل", "تحليلك", "وتحليلك", "تقرير", "تقييم", "وضع", "حالة", "اداء",
        "سهم", "سهك", "لسهم", "السهم", "للسهم", "شركة", "شركه", "لشركة", "لشركه",
        "بنك", "البنك", "مصرف", "المصرف", "مجموعة", "مجموعه", "المجموعة", "القابضة", "قابضة",
        # Technical & fundamental scope words
        "فني", "فنيا", "وفني", "مالي", "ماليا", "ومالي", "وماليا", "اساسي", "اساسيا", "واساسي",
        "شامل", "كامل", "مختصر", "سريع", "سعر", "مؤشرات", "مستويات", "مستوياته", "دعم", "دعوم", "دعومه", "مقاومة", "مقاومات", "مقاولات", "مقاوماته", "ومقاومة",
        "مناطق", "منطقة", "دخول", "خروج", "مناسبة", "مناسبه", "فرصة", "فرصه", "شراء", "نظامه", "نظامها",
        "اهداف", "اهدافه", "القيمة", "قيمة", "العادلة", "عادلة", "مضاعف", "قوائم", "ميزانية", "ديون", "ربحية", "قوة",
        "تجميع", "سيولة", "مؤسسي", "وايكوف", "اخبار", "خبر", "افصاح", "افصاحات", "اعلان", "اعلانات",
        "كوبون", "كوبونات", "توزيع", "توزيعات", "ارباح", "شرعي", "شرعية", "الشريعة", "شريعة", "حلال", "متوافق",
        # Neutral polite/connector filler words
        "عايز", "عاوز", "اريد", "ابغى", "هات", "اعطني", "وريني", "قولي", "لي", "ممكن",
        "هل", "ما", "ايه", "كام", "كم", "رايك", "رأيك", "في", "فى", "عن", "من", "مع", "على", "الى", "ل", "و", "هو", "هي",
        "النهارده", "النهاردة", "اليوم", "حاليا", "حالا", "حالاً", "الان", "الآن", "دلوقتي", "الجديد", "اخر", "احدث",
        "سوق", "بورصه", "البورصه", "قطريه", "اماراتيه", "ظبي",
        "مصر", "مصري", "المصري", "المصرية", "السعودي", "سعودي", "السعودية", "تداول", "تاسي", "قطر", "قطري", "الامارات", "اماراتي", "دبي", "ابوظبي",
        "egx", "tasi", "tadawul", "qse", "dfm", "adx", "ca", "sr", "sa", "qa", "qe", "du", "ad", "kw",
        "stock", "analyze", "analysis", "price", "of", "news", "financial", "technical", "dividend", "dividends", "fair", "value",
    }
}


_PURE_COMPARE_WORDS = {
    _normalize_ar_for_cache(w)
    for w in {
        "قارن", "مقارن", "مقارنه", "مقارنة", "بين", "مقابل", "ايهما", "أيهما",
        "ام", "أم", "او", "أو", "ولا", "افضل", "أفضل", "compare", "comparison", "vs", "versus",
    }
}


def _is_pure_single_stock_query(
    remaining_norm: str,
    found_sym: Any,
    *,
    allow_comparison: bool = False,
) -> bool:
    """True Strict Allowlist (zero regex): every word outside the matched stock name(s) must be a pure analysis/comparison word."""
    syms = [found_sym] if isinstance(found_sym, str) else list(found_sym or [])
    syms_low = [s.lower() for s in syms if s]
    rem = remaining_norm
    skip_tokens = set()
    for sym_low in syms_low:
        rem = rem.replace(f" {sym_low} ", " ")
        skip_tokens.update({sym_low, f"و{sym_low}", f"ل{sym_low}", f"ب{sym_low}"})
    extra_tokens = [t for t in rem.split() if t and t not in skip_tokens]
    max_words = 10
    if len(extra_tokens) > max_words:
        return False

    allowed = (_PURE_STOCK_QUERY_WORDS | _PURE_COMPARE_WORDS) if allow_comparison else _PURE_STOCK_QUERY_WORDS

    def _in_allowlist(tok: str) -> bool:
        if tok in allowed:
            return True
        for pref in ("وال", "بال", "كال", "لل", "ال", "و", "ب", "ل"):
            if tok.startswith(pref) and len(tok) > len(pref) + 1:
                if tok[len(pref):] in allowed:
                    return True
        return False

    return all(_in_allowlist(t) for t in extra_tokens)


_OFFICIAL_MARKET_SUMMARY_PROMPTS: Dict[str, str] = {
    "اشرح لي وضع السوق المصري ككل اليوم بالتفصيل: حالة المؤشر العام EGX30 واتجاه السوق، قوة واتساع السوق، السيولة الإجمالية وأهم القطاعات، وإيه الخلاصة للمستثمر حالياً؟": "EGX",
    "اشرح لي وضع السوق السعودي (تاسي TASI) ككل اليوم بالتفصيل: حالة المؤشر العام واتجاه السوق، قوة واتساع السوق، السيولة الإجمالية وأهم القطاعات، وإيه الخلاصة للمستثمر حالياً؟": "TADAWUL",
}


def build_analysis_cache_key(
    query: str,
    images: Optional[List[str]] = None,
    market: str = "EGX",
) -> Optional[str]:
    """
    String intent classifier matching Vercel analysis-cache.ts (now Multi-Market aware).
    Returns canonical key or None if conversational / personal / multi-stock / custom calculation / image.
    """
    if not query or (images and len(images) > 0):
        return None
    if query.strip().startswith("/"):
        return None
    # Official Web MarketClient "افهم وضع السوق ككل" quick-action prompts (bound to their exchange)
    compact_raw = " ".join(query.strip().split())
    expected_mkt = _OFFICIAL_MARKET_SUMMARY_PROMPTS.get(compact_raw)
    if expected_mkt is not None:
        return "vip_market_summary" if normalize_exchange_code(market) == expected_mkt else None

    cleaned = _normalize_ar_for_cache(query)
    norm = " " + re.sub(r"[^\w\s]", " ", cleaned).strip() + " "
    norm = re.sub(r"\s+", " ", norm)
    tokens = set(norm.split())

    # Skip personal & dialogue/correction questions
    if any(w in tokens or w in norm for w in PERSONAL_WORDS):
        return None
    if any(w in tokens for w in DIALOGUE_WORDS):
        return None

    # Skip custom numerical calculation & portfolio optimization queries (without shadowing dividend queries like توزيعات أرباح)
    if re.search(r"(?:وزع|توزيع\s+(?:راس|مبلغ|المخاطر|السيول|الوزن|الاوزان|الاسهم|المحفظ|فلوس)|توازن|تدوير|تحسين\s+المحفظ|rebalance|optimi[sz])", norm):
        return None
    has_number = bool(re.search(r"\b\d+\b", norm))
    if has_number and re.search(r"(?:زكاه|تطهير|حساب|احسب|احسبلي|مبلغ|كميه)", norm):
        return None

    exch = normalize_exchange_code(market)
    own_scope_phrases = frozenset(_EXCHANGE_SCOPE_PHRASES.get(exch, ()))
    foreign_scope_phrases = tuple(
        p
        for other_exch, phrases in _EXCHANGE_SCOPE_PHRASES.items()
        if other_exch != exch
        for p in phrases
        if p not in own_scope_phrases
    )
    active_constraints = _MARKET_CONSTRAINT_PHRASES + foreign_scope_phrases
    has_scope_constraint = any(phrase in norm for phrase in active_constraints)

    # Pure canonical Sharia recommendations query (no sector/OTC/price/stock constraints)
    _sharia_scope_phrases = {
        _normalize_ar_for_cache(p)
        for p in (" شرعي", " الشرعي", " الشريعة", " شريعة", " حلال", " إسلامي", " الإسلامي", " sharia ")
    }
    non_sharia_constraints = tuple(p for p in active_constraints if p not in _sharia_scope_phrases)
    if (
        not any(phrase in norm for phrase in non_sharia_constraints)
        and not re.search(r"\b[A-Za-z]{2,8}\b", query)
        and not any(tok in norm for tok in (" سهم ", " لسهم ", " شركه ", " لشركه "))
        and any(
            k in norm
            for k in (
                " التوصيات الشرعيه ",
                " التوصيات الشريعه ",
                " توصيات شرعيه ",
                " توصيات حلال ",
                " اسهم شرعيه للشراء ",
                " افضل اسهم شرعيه ",
            )
        )
    ):
        return "vip_open_recommendations_sharia"

    # Pure canonical Top/Most-Active Sectors query (exclude "قطاع" itself from scope constraints,
    # while rejecting comparisons, dividend filters, custom timeframes, or analytical "why" modifiers)
    non_sector_constraints = tuple(p for p in active_constraints if p != " قطاع ")
    if (
        not any(phrase in norm for phrase in non_sector_constraints)
        and not re.search(r"\b[A-Za-z]{2,8}\b", query)
        and not any(
            tok in norm
            for tok in (
                " سهم ", " لسهم ", " شركه ", " لشركه ", " اسهم ", " تجميع ", " سيوله ",
                " بين ", " قارن ", " مقارن", " توزيع", " كوبون", " ارباح ",
                " خلال ", " شهر", " سنه", " ولماذا ", " وليه ", " لماذا ", " ليه ",
            )
        )
        and any(
            k in norm
            for k in (
                " اقوي القطاعات ", " افضل القطاعات ", " انشط قطاع ", " انشط القطاعات ",
                " ما هو انشط قطاع ", " ايه انشط قطاع ", " اقوي قطاع ", " افضل قطاع ",
            )
        )
    ):
        return "vip_top_sectors"

    # Pure canonical Intraday Speculation Signals button / query
    # Guarded by a strict token allowlist + zero numbers so Sharia/sector/price/stock/foreign-market
    # filtered prompts NEVER collide with unfiltered `vip_intraday_signals` cache.
    non_intraday_constraints = tuple(p for p in active_constraints if p != " مضاربه لحظ")
    intraday_allowed = _INTRADAY_CANONICAL_ALLOWED_WORDS | _INTRADAY_EXCH_WORDS.get(exch, frozenset())
    if (
        not has_number
        and not any(phrase in norm for phrase in non_intraday_constraints)
        and not re.search(r"\b[A-Za-z]{2,8}\b", query)
        and tokens
        and tokens.issubset(intraday_allowed)
        and any(
            k in norm
            for k in (
                " اشارات المضاربه اللحظيه ",
                " توصيات المضاربه اللحظيه ",
                " توصيات اللحظي ",
                " هات توصيات اللحظي ",
                " اشارات اللحظي ",
            )
        )
    ):
        return "vip_intraday_signals"

    # Canonical Market-Wide Buttons & Direct Queries (only when NOT narrowed by OTC/Sharia/foreign-market/sector/price filters)
    if not has_scope_constraint:
        if not any(tok in norm for tok in (" سهم ", " لسهم ", " شركه ", " لشركه ")) and any(k in norm for k in (
            " ملخص السوق ", " حاله السوق ", " وضع السوق ", " market summary ",
            " تحليل السوق ", " تحليل السوق الان ", " وضع السوق الان ", " حاله السوق الان ",
            " ملخص سوق ", " حاله سوق ", " وضع سوق ", " تحليل سوق ",
            " ملخص بورصه ", " وضع بورصه ", " حاله بورصه ",
            " ملخص dfm ", " ملخص adx ", " ملخص qse ", " ملخص تاسي ",
            " وضع dfm ", " وضع adx ", " وضع qse ", " وضع تاسي ",
        )):
            return "vip_market_summary"
        # Never route a bespoke stock question via a market-wide phrase.
        if norm.strip() in {
            "اقوي اسهم التجميع والسيوله الذكيه اليوم",
            "ايه اقوي الاسهم اللي بتجمع سيوله واحجام تداول النهارده",
            "هل فيه اسهم في مناطق تجميع وايكوف ومؤشرات ايجابيه",
            "اسهم التجميع", "اقوي اسهم التجميع", "اسهم التجميع اليوم",
            "تجميع وايكوف", "السيوله الذكيه", "accumulation",
        }:
            return "vip_accumulation"
        if any(k in norm for k in (" المسح الفني ", " مسح فني ", " الماسح الذكي ", " tech screener ")):
            return "vip_tech_screener"
        if any(k in norm for k in (
            " اقوي الاسهم ", " افضل الاسهم ", " افضل اسهم السوق ", " اقوي اسهم السوق ", " top stocks ",
            " اكثر الاسهم ارتفاعا ", " اعلي الاسهم ارتفاعا ", " تصدرت حركه السوق ", " المتصدرون اليوم ",
        )) and not any(k in norm for k in ("تجميع", "تجمع", "بتجمع", "سيوله", "قطاع", "فني", "مسح")):
            return "vip_top_stocks"
        if any(k in norm for k in (
            " اخبار البورصه ", " اخبار السوق ", " افصاحات السوق ", " اخبار السوق الان ",
            " اخبار وافصاحات ", " اهم اخبار وافصاحات ", " افصاحات البورصه ", " market news ",
        )):
            return "vip_market_news"
        if any(k in norm for k in (
            " التوصيات المفتوحه ", " كل التوصيات المفتوحه ", " التوصيات المفتوحه حاليا ",
            " كل التوصيات المفتوحه حاليا ", " توصيات البرنامج المفتوحه ", " توصيات المنصه المفتوحه ",
            " توصيات مفتوحه ", " صفقات السوينغ ", " صفقات السوينج ", " توصيات اليوم ",
        )):
            return "vip_open_recommendations"
        if any(k in norm for k in (" توصيات الاسبوع الحالي ", " توصيات هذا الاسبوع ")):
            return "vip_recs_this_week"
        if any(k in norm for k in (" توصيات الاسبوع الماضي ", " توصيات الاسبوع السابق ")):
            return "vip_recs_last_week"

    # Single or Two-Stock Comparison query
    is_comparison_query = bool(re.search(r"\b(?:قارن|مقارن|مقارنه|ايهما|مقابل|vs|versus)\b", norm))
    latin_matches = re.findall(r"\b[A-Za-z]{2,14}\b", query)
    stopwords = {
        "THE", "AND", "FOR", "BUY", "SELL", "BOT", "EGX", "VIP", "AI", "CHAT", "RSI", "MACD", "VS",
        "QSE", "ADX", "TASI", "TADAWUL", "SAR", "QAR", "AED", "EGP", "USD", "UAE",
    }
    found_syms: List[str] = []
    if exch == "EGX":
        valid_tickers = _get_valid_latin_tickers()
        for tok in latin_matches:
            u = tok.upper()
            if u not in stopwords and u in valid_tickers:
                res = resolve_stock_symbol(u)
                sym_clean = (res or u).strip().upper().replace(".CA", "")
                if sym_clean and sym_clean not in found_syms:
                    found_syms.append(sym_clean)
    elif exch in GCC_VALID_TICKERS_BY_EXCHANGE:
        gcc_tickers = set(GCC_VALID_TICKERS_BY_EXCHANGE.get(exch, frozenset()))
        if not is_test_environment():
            try:
                from api.agentic_chat import tools_execution as _te_mod
                cached_cat = _te_mod._CATALOG_CACHE.get(exch)
                if cached_cat and isinstance(cached_cat[1], list):
                    for item in cached_cat[1]:
                        s_u = str(item.get("symbol") or "").strip().upper()
                        if s_u:
                            gcc_tickers.add(s_u)
            except Exception:
                pass
        has_stock_cue = any(tok in norm for tok in (" سهم ", " لسهم ", " stock "))
        for tok in latin_matches:
            u = tok.upper()
            if u in {"DFM", "ADX", "QSE"} and not has_stock_cue:
                continue
            if u not in stopwords and u in gcc_tickers and u not in found_syms:
                found_syms.append(u)

    # Also collect Arabic company aliases across the query (longest-first, masking matched span)
    # Match explicit suffixed tickers (e.g. 2222.SR, QNBK.QA, EMAAR.DU, EMIRATESNBD.AE) and 4-digit Tadawul codes
    for suf_tok in re.findall(r"\b[A-Za-z0-9]{2,14}\.(?:SR|SA|TADAWUL|QA|QE|QSE|DU|DFM|AD|ADX|AE|KW|KSE|CA)\b", query, re.IGNORECASE):
        hit = detect_exchange_from_suffix(suf_tok)
        if hit and hit[0] not in found_syms:
            found_syms.append(hit[0])
    if exch == "TADAWUL" or any(p in norm for p in _SAUDI_SCOPE_PHRASES):
        for m_num in re.finditer(r"(?<!\d)(\d{4})(?!\d)", query):
            num_code = m_num.group(1)
            n_val = int(num_code)
            if 1010 <= n_val <= 9999 and not (2015 <= n_val <= 2035) and n_val % 1000 != 0:
                if num_code not in found_syms:
                    found_syms.append(num_code)

    ar_scan_norm = norm
    if exch == "EGX":
        for ar_name, sym in sorted(ARABIC_STOCK_MAPPINGS.items(), key=lambda x: len(x[0]), reverse=True):
            ar_low = _normalize_ar_for_cache(ar_name)
            matched = False
            for prefix, rep_prefix in (("", " "), ("و", " و"), ("ب", " ب"), ("ل", " ل")):
                pat = f" {prefix}{ar_low} "
                if pat in ar_scan_norm:
                    matched = True
                    # Preserve conjunction/preposition prefix cleanly when removing matched alias
                    ar_scan_norm = ar_scan_norm.replace(pat, rep_prefix, 1)
                    break
            if matched and sym not in found_syms:
                found_syms.append(sym)
                if len(found_syms) >= 3:
                    break
        if not found_syms and not is_comparison_query:
            try:
                from api.stock_aliases import fuzzy_resolve_arabic_alias_match
                fuzzy_hit = fuzzy_resolve_arabic_alias_match(ar_scan_norm.strip())
                if fuzzy_hit:
                    f_gram, f_sym = fuzzy_hit
                    f_gram_norm = _normalize_ar_for_cache(f_gram)
                    if f_gram_norm and f" {f_gram_norm} " in ar_scan_norm:
                        ar_scan_norm = ar_scan_norm.replace(f" {f_gram_norm} ", " ", 1)
                        found_syms.append(f_sym)
            except Exception:
                pass
    elif exch in _GCC_SORTED_CACHE_ALIASES or exch == "TADAWUL":
        alias_pairs = _SAUDI_SORTED_CACHE_ALIASES if exch == "TADAWUL" else _GCC_SORTED_CACHE_ALIASES.get(exch, ())
        for ar_low, sym in alias_pairs:
            if not ar_low:
                continue
            matched = False
            for prefix, rep_prefix in (("", " "), ("و", " و"), ("ب", " ب"), ("ل", " ل")):
                pat = f" {prefix}{ar_low} "
                if pat in ar_scan_norm:
                    matched = True
                    ar_scan_norm = ar_scan_norm.replace(pat, rep_prefix, 1)
                    break
            if matched and sym not in found_syms:
                found_syms.append(sym)
                if len(found_syms) >= 3:
                    break

    if is_comparison_query:
        if len(found_syms) == 2 and _is_pure_single_stock_query(ar_scan_norm, found_syms, allow_comparison=True):
            s1, s2 = sorted(found_syms)
            return f"vip_compare_{s1}_{s2}"
        return None

    # Multi-stock non-comparison query (e.g. "حلل سهم COMI و PHDC") must not collapse to first symbol
    if len(found_syms) > 1:
        return None

    found_sym = found_syms[0] if found_syms else None

    # Reject numerical stock calculations (e.g. "500 سهم COMI", "10000 جنيه في COMI")
    # Exclude the matched symbol itself if numeric (e.g. "حلل سهم 2222")
    norm_without_sym = re.sub(rf"\b{re.escape(found_sym.lower())}\b", " ", norm) if found_sym else norm
    has_non_sym_number = bool(re.search(r"\b\d+\b", norm_without_sym))
    if found_sym and has_non_sym_number and re.search(r"(?:سهم|اسهم|جنيه|ريال|درهم|زكاه|تطهير|حساب|احسب|مبلغ)", norm):
        return None

    # Canonical recommendation & conversational market prompts (only when no stock symbol or comparison is present)
    if not found_sym and not has_scope_constraint and any(
        k in norm
        for k in (
            " وضع السوق الان ",
            " اداء السوق ",
            " رايك في السوق ",
            " رايك في اداء السوق ",
            " السوق الان ",
            " السوق دلوقتي ",
        )
    ):
        return "vip_market_summary"

    if (
        not found_sym
        and not has_scope_constraint
        and not has_number
        and not any(
            tok in norm
            for tok in (
                " مضاربه ", " مضارب ", " سريع ", " سريعه ", " لحظي ", " لحظيه ",
                " استثمار ", " طويل ", " قصير ", " توزيع", " كوبون",
                " تحت ", " اقل ", " فوق ", " بمبلغ ", " جنيه ", " ريال ", " درهم ",
                " اسبوع ", " شهر ", " سنه ",
            )
        )
        and any(
            k in norm
            for k in (
                " رشح لي ",
                " رشحلي ",
                " فرص شراء ",
                " فرصه شراء ",
                " افضل فرص الشراء ",
                " افضل سهم للدخول ",
                " افضل سهم للشراء ",
                " احسن سهم للدخول ",
                " ترشيح فرص بديله ",
            )
        )
    ):
        return "vip_open_recommendations"

    if found_sym:
        # True Strict Allowlist (zero regex, zero blacklist chasing): every word outside the matched
        # stock symbol/name MUST be a pure canonical analysis word. Any complaint, custom condition,
        # objection, or conversational word automatically bypasses blind cache!
        if not _is_pure_single_stock_query(ar_scan_norm, found_sym):
            return None
        # Specialized sub-intents take precedence so e.g. "تحليل مالي لسهم COMI" hits financials, not general analysis
        if re.search(r"اخبار|خبر|افصاح|اعلان", norm):
            return f"vip_stock_{found_sym}_news"
        if re.search(r"كوبون|توزيع|ارباح", norm):
            return f"vip_stock_{found_sym}_divs"
        if re.search(r"شرعي|حلال|حرام|شريعه|زكاه|تطهير", norm):
            return f"vip_stock_{found_sym}_sharia"
        if re.search(r"سيوله|تجميع|وايكوف", norm):
            return f"vip_stock_{found_sym}_liquidity"
        if re.search(r"قوائم|مالي|ماليا|اساسي|اساسيا|ربحيه|مضاعف|قيمه عادله|ميزانيه|ديون|قوه ماليه", norm):
            return f"vip_stock_{found_sym}_financials"
        return f"vip_stock_{found_sym}"

    return None


# ---------------------------------------------------------------------------
# Two-Tier Storage Implementation (Tier 1 RAM + Tier 2 Supabase market_cache)
# ---------------------------------------------------------------------------

import os
import sys

def is_test_environment() -> bool:
    return bool(
        "pytest" in sys.modules
        or os.getenv("PYTEST_CURRENT_TEST")
        or os.getenv("TESTING")
        or os.getenv("NODE_ENV") == "test"
    )


def get_minimum_required_length(cache_key: str) -> int:
    if is_test_environment():
        return 50
    if cache_key.startswith("vip_stock_"):
        return 600  # Detailed stock report
    return 300  # Market summary / scanner tables


def is_recommendation_cache_key(cache_key: Optional[str]) -> bool:
    """Return True if cache_key represents public open/weekly recommendations output."""
    return bool(
        cache_key
        and (
            cache_key == "vip_open_recommendations"
            or cache_key == "vip_open_recommendations_sharia"
            or cache_key == "vip_market_pulse_and_recs"
            or cache_key.startswith("vip_recs_")
        )
    )


_COMPATIBLE_MARKET_KEY_PAIRS = frozenset({
    ("vip_open_recommendations", "vip_market_pulse_and_recs"),
    ("vip_market_pulse_and_recs", "vip_open_recommendations"),
    ("vip_market_summary", "vip_market_and_screener"),
    ("vip_top_stocks", "vip_market_and_screener"),
    ("vip_top_stocks", "vip_market_pulse_and_recs"),
})

_ENTITY_CACHE_BLOCK_PHRASES = tuple(
    _normalize_ar_for_cache(p)
    for p in (
        " ابيع على ", " ابيع علي ", " ابيع بكام ", " ادني هبوط ", " ادنى هبوط ",
        " مرجح صعود ", " خلال شهر ", " خلال 10 ", " خلال ١٠ ", " افضل سعر لدخول ",
        " انشط قطاع ", " اقوي قطاع ", " أقوى قطاع ", " تعويض الخسارة ", " يعوض فيها ",
    )
)


_MARKET_WIDE_FAIR_VALUE_KEYS = frozenset({
    "vip_fair_value_undervalued",
    "vip_fair_value_overvalued",
    "vip_fair_value_screen",
})


def is_cache_write_intent_safe(
    query: str,
    cache_key: Optional[str],
    *,
    market: str = "EGX",
) -> bool:
    """
    Strict Write-Intent Parity Gate preventing cache cross-contamination across intents.
    - Market-wide shared buckets (`vip_accumulation`, `vip_market_summary`, `vip_open_recommendations`,
      `vip_fair_value_undervalued`, ...):
      ONLY allow writing when `build_analysis_cache_key(query)` explicitly classifies to the SAME bucket
      (or an allowlisted compatible market pair). Bespoke/sector/analytical questions (`query_key=None`)
      can NEVER overwrite a shared market bucket.
    - Entity buckets (`vip_stock_*`, `vip_compare_*`, `vip_news_*`, `vip_fair_value_<SYM>`, `vip_traps_*`):
      strip punctuation/spaces identically to `build_analysis_cache_key` and reject bespoke personal,
      dialogue, or conditional trading queries.
    """
    if not cache_key:
        return False

    is_entity_key = (
        cache_key not in _MARKET_WIDE_FAIR_VALUE_KEYS
        and cache_key.startswith(("vip_stock_", "vip_compare_", "vip_news_", "vip_fair_value_", "vip_traps_"))
    )
    if not is_entity_key:
        q_key = build_analysis_cache_key(query or "", market=market)
        if not q_key:
            return False
        return q_key == cache_key or (q_key, cache_key) in _COMPATIBLE_MARKET_KEY_PAIRS

    cleaned_norm = re.sub(r"[^\w\s]|_", " ", _normalize_ar_for_cache(query or ""))
    norm = " " + re.sub(r"\s+", " ", cleaned_norm).strip() + " "
    words = set(norm.split())
    if any(w in words or w in norm for w in PERSONAL_WORDS):
        return False
    if words & DIALOGUE_WORDS:
        return False
    if any(phrase in norm for phrase in _ENTITY_CACHE_BLOCK_PHRASES):
        return False
    return True


def resolve_scoped_cache_key(
    cache_key: str,
    *,
    is_b2b: bool = False,
    allow_recommendations: bool = True,
    market: str = "EGX",
) -> str:
    """
    Isolate Two-Tier cache entries across contexts AND exchanges so Web/VIP replies never
    contaminate B2B/locked groups and EGX/TADAWUL/QSE/DFM/ADX caches never collide.
    """
    exch = normalize_exchange_code(market)
    market_key = cache_key if exch == "EGX" else f"mkt_{exch}__{cache_key}"
    if exch == "EGX" and os.getenv("EGX_GROUNDED_DISCLOSURES_CHAT", "off") == "verified":
        # Legacy compound stock/market answers can also contain unverified
        # disclosures, so segregate all EGX answer storage in the verified mode.
        market_key = f"grounded_egx_v1__{market_key}"
    if not is_b2b and allow_recommendations:
        return market_key
    scope_prefix = f"{'b2b' if is_b2b else 'std'}_{'recs' if allow_recommendations else 'norecs'}"
    return f"{scope_prefix}:{market_key}"


def is_cached_reply_consistent_with_key(cache_key: str, reply: Optional[str]) -> bool:
    """
    Read- and Write-Time Sanity Guard: reject stale or cross-contaminated cached payloads.
    Normalizes scoped prefixes (`std_recs:`, `b2b_norecs:`, `mkt_TADAWUL__`) before matching so
    a mismatched row (e.g. a sector overview saved under `vip_accumulation`) is never written or served.
    """
    if not cache_key or not reply or is_uncacheable_error_reply(reply):
        return False
    base_key = str(cache_key).rsplit(":", 1)[-1].rsplit("__", 1)[-1]
    head_norm = _normalize_ar_for_cache(reply[:260])
    if base_key == "vip_accumulation":
        if any(bad in head_norm for bad in ("انشط قطاع", "القطاعات الاكثر نشاط", "اقوي القطاعات")):
            return False
    if base_key == "vip_open_recommendations_sharia":
        if any(bad in head_norm for bad in ("انشط قطاع", "القطاعات الاكثر نشاط")):
            return False
        if "غير متوافق مع الشريعه" in head_norm and not any(
            ok in head_norm for ok in ("استبعاد", "استبعد", "تم استبعاد", "بدون اي سهم", "مستبعد")
        ):
            return False
    return True


def _versioned_analysis_storage_key(cache_key: str, **scope: Any) -> str:
    key = resolve_scoped_cache_key(cache_key, **scope)
    # Old EGX cached news/stock answers may present capture-day headlines as
    # contemporary news. Re-key only those answer families; don't flush caches.
    if normalize_exchange_code(scope.get("market", "EGX")) == "EGX" and (
        cache_key == "vip_market_news" or cache_key.startswith(("vip_news_", "vip_stock_", "vip_compare_"))
    ):
        key = f"news_date_grounding_v1__{key}"
    if cache_key.startswith(("vip_stock_", "vip_compare_", "vip_fair_value_")):
        key = f"session_quote_valuation_v12__{key}"
    # Avoid serving old EGX prose with superseded security names or quote currency.
    if normalize_exchange_code(scope.get("market", "EGX")) == "EGX" and cache_key.startswith((
        "vip_stock_", "vip_compare_", "vip_fair_value_", "vip_market_", "vip_tech_screener",
        "vip_top_", "vip_recs_", "vip_open_recommendations", "vip_intraday", "vip_accumulation",
    )):
        key = f"egx_verified_security_v1__{key}"
    return key


def _bypass_stock_answer_cache(cache_key: str, market: str) -> bool:
    # EGX published signals and accumulation snapshots can change within a session.
    if normalize_exchange_code(market) == "EGX" and cache_key in {
        "vip_open_recommendations", "vip_open_recommendations_sharia", "vip_accumulation",
    }:
        return True
    # Live prices must never be served from (or written to) the shared
    # answer cache during ANY market's session, not only EGX.
    if not cache_key.startswith(("vip_stock_", "vip_compare_", "vip_fair_value_")):
        return False
    try:
        return bool(is_market_live_session(market))
    except Exception:
        return normalize_exchange_code(market) == "EGX" and is_egx_live_session()


def get_vip_analysis_cache(
    cache_key: str,
    user_id: Optional[str] = None,
    telegram_user_id: Optional[int] = None,
    *,
    is_b2b: bool = False,
    allow_recommendations: bool = True,
    market: str = "EGX",
) -> Optional[Dict[str, Any]]:
    """
    Query Two-Tier Cache:
    1. Tier 1: In-Memory RAM.
    2. Tier 2: Supabase `market_cache` table.
    If hit, dynamically personalizes portfolio line for requesting user.
    """
    if not cache_key:
        return None
    if not allow_recommendations and is_recommendation_cache_key(cache_key):
        return None

    now_ts = time.time()
    exch = normalize_exchange_code(market)
    min_length = get_minimum_required_length(cache_key)
    storage_key = _versioned_analysis_storage_key(
        cache_key, is_b2b=is_b2b, allow_recommendations=allow_recommendations, market=exch
    )

    # 1. Tier 1: In-Memory Check
    if _bypass_stock_answer_cache(cache_key, market):
        with _memory_lock:
            _memory_cache.pop(storage_key, None)
            if not is_b2b and allow_recommendations and exch == "EGX":
                _memory_cache.pop(cache_key, None)
        return None
    with _memory_lock:
        mem = _memory_cache.get(storage_key)
        if mem:
            computed_at = mem.get("computed_at", 0.0)
            if resolve_cache_validity(computed_at, now_ts, market=exch, cache_key=cache_key):
                reply = mem.get("reply", "")
                if reply and len(reply) >= min_length and is_cached_reply_consistent_with_key(cache_key, reply):
                    logger.info(f"[analysis_cache] Tier 1 Memory Hit for key: {storage_key}")
                    target_sym = cache_key.replace("vip_stock_", "").split("_")[0] if cache_key.startswith("vip_stock_") else None
                    personalized = personalize_cached_analysis(reply, user_id, target_sym, telegram_user_id=telegram_user_id, market=exch)
                    return {
                        "reply": personalized,
                        "tables": mem.get("tables") or [],
                        "recommendations": mem.get("recommendations") or [],
                        "answer_outcome_version": (mem.get("extra") or {}).get("answer_outcome_version"),
                        "origin": "memory",
                        "computed_at": computed_at,
                        "key": cache_key,
                    }
                elif reply and not is_cached_reply_consistent_with_key(cache_key, reply):
                    logger.warning(f"[analysis_cache] Evicting inconsistent Tier 1 cache entry for {storage_key}")
                    _memory_cache.pop(storage_key, None)
            else:
                _memory_cache.pop(storage_key, None)

    # 2. Tier 2: Supabase market_cache Table Check
    if is_test_environment():
        return None

    try:
        from api.stock_ai import _init_supabase, supabase
        _init_supabase()
        res = (
            supabase.table("market_cache")
            .select("payload, computed_at")
            .eq("cache_key", storage_key)
            .limit(1)
            .execute()
        )
        rows = res.data or []
        if rows:
            row = rows[0]
            computed_str = row.get("computed_at")
            payload = row.get("payload") or {}
            if computed_str and isinstance(payload, dict):
                computed_dt = dt.datetime.fromisoformat(computed_str.replace("Z", "+00:00"))
                computed_at_ts = computed_dt.timestamp()

                if resolve_cache_validity(computed_at_ts, now_ts, market=exch, cache_key=cache_key):
                    reply = payload.get("reply", "")
                    if reply and len(reply) >= min_length and is_cached_reply_consistent_with_key(cache_key, reply):
                        logger.info(f"[analysis_cache] Tier 2 Supabase Hit for key: {storage_key}")
                        # Populate Tier 1 Memory
                        extra = payload.get("extra")
                        entry = {
                            "extra": extra if isinstance(extra, dict) else {},
                            "reply": reply,
                            "tables": payload.get("tables") or [],
                            "recommendations": payload.get("recommendations") or [],
                            "computed_at": computed_at_ts,
                            "key": cache_key,
                        }
                        with _memory_lock:
                            _memory_cache[storage_key] = entry
                            prune_memory_cache()

                        target_sym = cache_key.replace("vip_stock_", "").split("_")[0] if cache_key.startswith("vip_stock_") else None
                        personalized = personalize_cached_analysis(reply, user_id, target_sym, telegram_user_id=telegram_user_id, market=exch)
                        return {
                            "reply": personalized,
                            "tables": entry["tables"],
                            "recommendations": entry["recommendations"],
                            "answer_outcome_version": entry["extra"].get("answer_outcome_version"),
                            "origin": "supabase_market_cache",
                            "computed_at": computed_at_ts,
                            "key": cache_key,
                        }
                    elif reply and not is_cached_reply_consistent_with_key(cache_key, reply):
                        logger.warning(f"[analysis_cache] Rejecting inconsistent Tier 2 cache entry for {storage_key}")
    except Exception as err:
        logger.warning(f"[analysis_cache] Tier 2 query warning for {storage_key}: {err}")

    return None


def set_vip_analysis_cache(
    cache_key: str,
    reply: str,
    tables: Optional[List[Any]] = None,
    recommendations: Optional[List[Any]] = None,
    extra: Optional[Dict[str, Any]] = None,
    *,
    is_b2b: bool = False,
    allow_recommendations: bool = True,
    market: str = "EGX",
) -> None:
    """
    Persist an analysis to the Two-Tier shared cache:
    1. Tier 1: In-Memory RAM.
    2. Tier 2: Supabase `market_cache` table (persists permanently across restarts).
    """
    if (not cache_key or not reply or not reply.strip()
            or is_uncacheable_error_reply(reply)
            or _bypass_stock_answer_cache(cache_key, market)
            or not is_cached_reply_consistent_with_key(cache_key, reply)):
        return
    if not allow_recommendations and is_recommendation_cache_key(cache_key):
        return

    min_length = get_minimum_required_length(cache_key)
    if len(reply) < min_length:
        return

    # Sanitize user-specific portfolio lines
    sanitized_reply = sanitize_analysis_for_cache(reply, keep_portfolio_line=cache_key.startswith("vip_stock_"))
    if len(sanitized_reply) < min_length:
        return

    exch = normalize_exchange_code(market)
    storage_key = _versioned_analysis_storage_key(
        cache_key, is_b2b=is_b2b, allow_recommendations=allow_recommendations, market=exch
    )
    now_ts = time.time()
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()

    entry = {
        "reply": sanitized_reply,
        "tables": tables or [],
        "recommendations": recommendations or [],
        "extra": extra or {},
        "computed_at": now_ts,
        "key": cache_key,
    }

    # 1. Store in Tier 1 RAM
    with _memory_lock:
        _memory_cache[storage_key] = entry
        prune_memory_cache()

    # 2. Store in Tier 2 Supabase market_cache Table (cross-instance, survives restarts)
    def _bg_upsert():
        if is_test_environment():
            return
        try:
            from api.stock_ai import _init_supabase, supabase
            _init_supabase()
            supabase.table("market_cache").upsert({
                "cache_key": storage_key,
                "country": "Egypt",
                "payload": {
                    "reply": sanitized_reply,
                    "tables": tables or [],
                    "recommendations": recommendations or [],
                    "extra": extra or {},
                },
                "computed_at": now_iso,
            }).execute()
            logger.info(f"[analysis_cache] Saved to Tier 2 market_cache: {storage_key}")
        except Exception as e:
            logger.warning(f"[analysis_cache] Tier 2 upsert error for {storage_key}: {e}")

    threading.Thread(target=_bg_upsert, daemon=True).start()


# Backward compatibility aliases
extract_canonical_cache_key = build_analysis_cache_key
get_cached_analysis = lambda query, user_id=None, images=None: (
    get_vip_analysis_cache(build_analysis_cache_key(query, images), user_id)
)
set_cached_analysis = lambda query, reply, tables=None, recommendations=None, images=None: (
    set_vip_analysis_cache(build_analysis_cache_key(query, images), reply, tables, recommendations)
    if build_analysis_cache_key(query, images) else None
)
