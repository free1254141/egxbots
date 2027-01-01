"""
api/agentic_chat/tools_execution.py
Asynchronous, non-blocking execution of agentic financial tools against Supabase.
Blocking I/O is offloaded to worker threads to ensure the FastAPI event loop
never blocks.
"""

import asyncio
import base64
import contextvars
import json
import logging
import math
import os
import re
import sys
import threading
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Dict, Any, List, Optional, Sequence, Set, Tuple
from uuid import NAMESPACE_URL, UUID, uuid5
import pytz

from api.stock_ai import _init_supabase, supabase
from api.stock_aliases import (
    ARABIC_STOCK_MAPPINGS,
    _normalize_arabic_text,
    resolve_stock_symbol,
)
from api.sharia_stocks import SHARIA_SET, is_sharia_compliant
from api.egx_canonical_names import CANONICAL_EGX_STOCK_NAMES
from api.agentic_chat.intraday_volume import get_exchange_session_state, resolve_intraday_r_vol
from api.agentic_chat.rights_issue_evidence import apply_rights_price_context, rights_price_contexts
from api.agentic_chat.domain_facts import portfolio_ma_buckets, technical_scan_scope, sector_volume_snapshot, profitability_basis
from api.agentic_chat.deterministic_calc import (
    determine_rsi_label,
    calculate_stop_loss,
    calculate_pnl,
    CalcResult,
)

try:
    import api.saudi_stock_aliases as _saudi_aliases_mod

    _ext_resolve_saudi_symbol = getattr(_saudi_aliases_mod, "resolve_saudi_symbol", None)
    _EXT_SAUDI_NAMES_AR: Dict[str, str] = getattr(_saudi_aliases_mod, "SAUDI_STOCK_NAMES_AR", None) or {}
    _EXT_SAUDI_MAPPINGS: Dict[str, str] = (
        getattr(_saudi_aliases_mod, "SAUDI_STOCK_MAPPINGS", None)
        or getattr(_saudi_aliases_mod, "SAUDI_STOCK_ALIASES", None)
        or getattr(_saudi_aliases_mod, "ARABIC_SAUDI_MAPPINGS", None)
        or {}
    )
except ImportError:
    _ext_resolve_saudi_symbol = None
    _EXT_SAUDI_NAMES_AR = {}
    _EXT_SAUDI_MAPPINGS = {}

try:
    from api.gcc_stock_aliases import get_gcc_stock_name_ar, get_gcc_stock_name_en
except ImportError:
    def get_gcc_stock_name_ar(symbol: str, exchange: str = "") -> str:
        return ""

    def get_gcc_stock_name_en(symbol: str, exchange: str = "") -> str:
        return ""

logger = logging.getLogger("agentic_chat.tools")
CAIRO_TZ = pytz.timezone("Africa/Cairo")
RIYADH_TZ = pytz.timezone("Asia/Riyadh")


async def _run_sync_tool(func, /, *args, **kwargs):
    """Keep the asyncio executor in production and support AnyIO's Trio backend."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        from starlette.concurrency import run_in_threadpool
        return await run_in_threadpool(func, *args, **kwargs)
    return await asyncio.to_thread(func, *args, **kwargs)


_TOOL_CACHE: Dict[str, Dict[str, Any]] = {}
_TOOL_CACHE_LOCK = threading.Lock()
TOOL_CACHE_TTL_SECONDS = 300  # 5 minutes in-memory cache for public market data

_ENV_LOADED = False
_ENV_LOCK = threading.Lock()
_SAUDI_SB_CLIENT = None
_SAUDI_SB_LOCK = threading.Lock()

# Thread/async-safe default UI market tie-breaker for market-agnostic questions
_ACTIVE_MARKET_CTX: contextvars.ContextVar[str] = contextvars.ContextVar(
    "artoro_active_market", default="EGX"
)

# Thread/async-safe Telegram user ID for unlinked private-bot portfolio isolation
_TG_PORTFOLIO_CTX: contextvars.ContextVar[Optional[int]] = contextvars.ContextVar(
    "artoro_tg_portfolio_user_id", default=None
)
_TG_PORTFOLIO_LOCKS: Dict[int, threading.Lock] = {}
_TG_PORTFOLIO_META_LOCK = threading.Lock()

_PORTFOLIO_TRANSACTION_CTX: contextvars.ContextVar[Optional[Dict[str, str]]] = contextvars.ContextVar(
    "artoro_portfolio_transaction", default=None
)


def set_portfolio_transaction_context(
    user_id: Optional[str], client_message_id: Optional[str], access_token: Optional[str]
) -> contextvars.Token:
    return _PORTFOLIO_TRANSACTION_CTX.set({
        "user_id": str(user_id or ""),
        "client_message_id": str(client_message_id or "")[:180],
        "access_token": str(access_token or ""),
    } if user_id else None)


def reset_portfolio_transaction_context(token: contextvars.Token) -> None:
    _PORTFOLIO_TRANSACTION_CTX.reset(token)


def set_telegram_portfolio_context(telegram_user_id: Optional[int]) -> contextvars.Token:
    """Bind the unlinked Telegram user ID so portfolio tools persist to telegram_vip_chat_state.portfolio_state."""
    val = int(telegram_user_id) if telegram_user_id is not None else None
    return _TG_PORTFOLIO_CTX.set(val)


def reset_telegram_portfolio_context(token: contextvars.Token) -> None:
    """Restore previous Telegram portfolio context."""
    _TG_PORTFOLIO_CTX.reset(token)


_ALLOW_RECOMMENDATIONS_CTX: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "artoro_allow_recommendations", default=True
)
_GROUP_PORTFOLIO_BLOCKED_CTX: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "artoro_group_portfolio_blocked", default=False
)


def set_allow_recommendations_context(allow: bool) -> contextvars.Token:
    """Bind whether active recommendation exposure is allowed in the current request."""
    return _ALLOW_RECOMMENDATIONS_CTX.set(bool(allow))


def reset_allow_recommendations_context(token: contextvars.Token) -> None:
    """Restore previous allow_recommendations context."""
    _ALLOW_RECOMMENDATIONS_CTX.reset(token)


def set_group_portfolio_blocked_context(blocked: bool) -> contextvars.Token:
    """Bind whether personal portfolio mutations/reads are blocked because the query came from a group."""
    return _GROUP_PORTFOLIO_BLOCKED_CTX.set(bool(blocked))


def reset_group_portfolio_blocked_context(token: contextvars.Token) -> None:
    """Restore previous group portfolio blocking context."""
    _GROUP_PORTFOLIO_BLOCKED_CTX.reset(token)


def _get_tg_portfolio_lock(telegram_user_id: int) -> threading.Lock:
    with _TG_PORTFOLIO_META_LOCK:
        if len(_TG_PORTFOLIO_LOCKS) > 2000:
            unlocked = [k for k, lk in list(_TG_PORTFOLIO_LOCKS.items()) if not lk.locked()]
            for k in unlocked[:1000]:
                _TG_PORTFOLIO_LOCKS.pop(k, None)
        lk = _TG_PORTFOLIO_LOCKS.get(telegram_user_id)
        if lk is None:
            lk = threading.Lock()
            _TG_PORTFOLIO_LOCKS[telegram_user_id] = lk
        return lk

_TASI_MARKET_TOKENS = {
    "TASI",
    "TADAWUL",
    "SAUDI",
    "SAUDI ARABIA",
    "SAUDI EXCHANGE",
    "KSA",
    "SA",
    "SAR",
    "SR",
    "تاسي",
    "السعوديه",
    "السعودية",
    "تداول",
    "تداول السعوديه",
    "تداول السعودية",
    "السوق السعودي",
}

_SAUDI_TICKER_RE = re.compile(r"^\d{4}$")

_BUILTIN_SAUDI_ALIASES: Dict[str, str] = {
    "أرامكو": "2222",
    "ارامكو": "2222",
    "أرامكوا": "2222",
    "ارامكوا": "2222",
    "أرامكو السعودية": "2222",
    "ارامكو السعودية": "2222",
    "ARAMCO": "2222",
    "SAUDI ARAMCO": "2222",
    "الراجحي": "1120",
    "الراجحى": "1120",
    "الرجحي": "1120",
    "الرجحى": "1120",
    "رجحي": "1120",
    "رجحى": "1120",
    "مصرف الراجحي": "1120",
    "مصرف الرجحي": "1120",
    "ALRAJHI": "1120",
    "RAJHI": "1120",
    "سابك": "2010",
    "سابيك": "2010",
    "SABIC": "2010",
    "الاتصالات السعودية": "7010",
    "اتصالات السعودية": "7010",
    "اس تي سي": "7010",
    "إس تي سي": "7010",
    "STC": "7010",
    "الاهلي السعودي": "1180",
    "الأهلي السعودي": "1180",
    "البنك الاهلي السعودي": "1180",
    "البنك الأهلي السعودي": "1180",
    "SNB": "1180",
    "NCB": "1180",
    "معادن": "1211",
    "معادين": "1211",
    "MAADEN": "1211",
    "اكوا باور": "2082",
    "أكوا باور": "2082",
    "اكواباور": "2082",
    "أكواباور": "2082",
    "ACWA POWER": "2082",
    "ACWA": "2082",
    "سليمان الحبيب": "4013",
    "الحبيب": "4013",
    "دكتور سليمان الحبيب": "4013",
    "SULAIMAN ALHABIB": "4013",
    "ALHABIB": "4013",
    "المراعي": "2280",
    "ALMARAI": "2280",
    "الإنماء": "1150",
    "الانماء": "1150",
    "مصرف الإنماء": "1150",
    "مصرف الانماء": "1150",
    "ALINMA": "1150",
    "بنك الرياض": "1010",
    "الرياض": "1010",
    "بنك الجزيرة": "1020",
    "الجزيرة": "1020",
    "البنك السعودي للاستثمار": "1030",
    "السعودي الفرنسي": "1050",
    "بنك الأول": "1060",
    "الاول": "1060",
    "الأول": "1060",
    "العربي الوطني": "1080",
    "مجموعة تداول": "1111",
    "تداول السعودية": "1111",
    "بنك البلاد": "1140",
    "البلاد": "1140",
    "سابك للمغذيات": "2020",
    "سافكو": "2020",
    "مجموعة صافولا": "2050",
    "صافولا": "2050",
    "التصنيع": "2060",
    "ينساب": "2290",
    "سبكيم": "2310",
    "المتقدمة": "2330",
    "كيان السعودية": "2350",
    "كيان": "2350",
    "بترورابغ": "2380",
    "الحفر العربية": "2381",
    "أديس": "2382",
    "اديس": "2382",
    "اسواق العثيم": "4001",
    "العثيم": "4001",
    "المواساة": "4002",
    "دله الصحية": "4004",
    "البحري": "4030",
    "جرير": "4190",
    "مكتبة جرير": "4190",
    "الدريس": "4200",
    "إعمار": "4220",
    "اعمار المدينة الاقتصادية": "4220",
    "بدجت السعودية": "4260",
    "ذيب": "4261",
    "دار الاركان": "4300",
    "دار الأركان": "4300",
    "سينومي سنترز": "4321",
    "كهرباء السعودية": "5110",
    "الكهرباء السعودية": "5110",
    "موبايلي": "7020",
    "اتحاد اتصالات": "7020",
    "زين السعودية": "7030",
    "سلوشنز": "7202",
    "علم": "7203",
    "شركة علم": "7203",
    "التعاونية": "8010",
    "بوبا العربية": "8210",
    "بوبا": "8210",
    "الخدمات الأرضية": "4031",
    "أمريكانا": "6015",
    "لوسيد": "2083",
}

_BUILTIN_SAUDI_NORM_INDEX: Dict[str, str] = {}
for _k_alias, _v_sym in _BUILTIN_SAUDI_ALIASES.items():
    _BUILTIN_SAUDI_NORM_INDEX[_k_alias.strip().upper()] = _v_sym
    _BUILTIN_SAUDI_NORM_INDEX[_normalize_arabic_text(_k_alias).strip().upper()] = _v_sym

_BUILTIN_SAUDI_COMMON_TICKER_SET = set(_BUILTIN_SAUDI_ALIASES.values())


def set_active_market_context(market: Optional[str]) -> contextvars.Token:
    """Bind the current request's default UI market into contextvars."""
    return _ACTIVE_MARKET_CTX.set(_normalize_market_code(market))


def reset_active_market_context(token: contextvars.Token) -> None:
    """Restore previous active market contextvars token."""
    try:
        _ACTIVE_MARKET_CTX.reset(token)
    except Exception:
        pass


def get_active_market_context() -> str:
    """Return normalized active market code ('EGX' or 'TADAWUL') for current context."""
    return _ACTIVE_MARKET_CTX.get()


from api.agentic_chat.market_registry import (
    EGX_USD_SYMBOLS,
    currency_for_market as _reg_currency_for_market,
    currency_for_symbol as _reg_currency_for_symbol,
    detect_exchange_from_suffix as _reg_detect_exchange_from_suffix,
    get_market_config as _reg_get_market_config,
    get_supabase_for_exchange as _reg_get_supabase_for_exchange,
    normalize_exchange_code as _reg_normalize_exchange_code,
    ui_market_label as _reg_ui_market_label,
)


def _normalize_market_code(market: Optional[str]) -> str:
    """Normalize arbitrary market/country label to its canonical DB exchange code (EGX, TADAWUL, QSE, DFM, ADX, ...)."""
    if not market:
        return "EGX"
    raw = str(market).strip()
    if not raw:
        return "EGX"
    upper_clean = re.sub(r"[()\[\]{}._/-]+", " ", raw).strip().upper()
    ar_clean = re.sub(r"[()\[\]{}._/-]+", " ", _normalize_arabic_text(raw)).strip().upper()
    if upper_clean in _TASI_MARKET_TOKENS or ar_clean in _TASI_MARKET_TOKENS:
        return "TADAWUL"
    return _reg_normalize_exchange_code(ar_clean or upper_clean)


def _ui_market_label(market_code: Optional[str]) -> str:
    return _reg_ui_market_label(_normalize_market_code(market_code))


def _currency_for_market(market_code: Optional[str]) -> str:
    return _reg_currency_for_market(_normalize_market_code(market_code))


def _currency_for_symbol(symbol: Optional[str], market_code: Optional[str] = "EGX") -> str:
    return _reg_currency_for_symbol(symbol, _normalize_market_code(market_code))


def _ensure_env_loaded() -> None:
    """Load local .env files once when running outside pytest test isolation."""
    global _ENV_LOADED
    if _ENV_LOADED:
        return
    if "pytest" in sys.modules or os.getenv("PYTEST_CURRENT_TEST"):
        return
    with _ENV_LOCK:
        if _ENV_LOADED:
            return
        try:
            from dotenv import load_dotenv

            repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
            for candidate in (
                os.path.join(repo_root, ".env"),
                os.path.join(repo_root, "web", ".env.local"),
            ):
                if os.path.isfile(candidate):
                    load_dotenv(candidate, override=False)
        except Exception:
            pass
        _ENV_LOADED = True


def _get_tool_cached(cache_key: str) -> Optional[Any]:
    with _TOOL_CACHE_LOCK:
        entry = _TOOL_CACHE.get(cache_key)
        if entry and (time.time() - entry["ts"]) < TOOL_CACHE_TTL_SECONDS:
            return entry["val"]
        _TOOL_CACHE.pop(cache_key, None)
        return None


def _tool_result_cacheable(val: Any) -> bool:
    """Empty/incomplete tool results must never enter the shared tool cache."""
    if val is None:
        return False
    if isinstance(val, dict):
        if not val:
            return False
        if str(val.get("status") or "").lower() in ("error", "failed", "degraded"):
            return False
        stocks = val.get("stocks")
        if isinstance(stocks, list):
            if not stocks:
                return False
            if any(not isinstance(r, dict) or r.get("close") is None for r in stocks):
                return False
        levels = val.get("levels")
        if isinstance(levels, list):
            if not levels:
                return False
            if any(not isinstance(r, dict) or r.get("status") == "missing" for r in levels):
                return False
    if isinstance(val, (list, str)) and not val:
        return False
    return True


def _set_tool_cached(cache_key: str, val: Any) -> None:
    if not _tool_result_cacheable(val):
        return
    with _TOOL_CACHE_LOCK:
        if len(_TOOL_CACHE) > 500:
            oldest = min(_TOOL_CACHE.keys(), key=lambda k: _TOOL_CACHE[k]["ts"])
            _TOOL_CACHE.pop(oldest, None)
        _TOOL_CACHE[cache_key] = {"val": val, "ts": time.time()}


def _get_sb():
    """Ensure Primary (EGX + Auth/Portfolio) Supabase client is initialized and return it."""
    _init_supabase()
    return supabase


def _get_saudi_sb():
    """Return thread-safe singleton Supabase client for Saudi Exchange (Tadawul / TASI)."""
    global _SAUDI_SB_CLIENT
    if _SAUDI_SB_CLIENT is not None:
        return _SAUDI_SB_CLIENT
    _ensure_env_loaded()
    with _SAUDI_SB_LOCK:
        if _SAUDI_SB_CLIENT is not None:
            return _SAUDI_SB_CLIENT
        url = (
            os.getenv("SAUDI_SUPABASE_URL")
            or os.getenv("NEXT_PUBLIC_SAUDI_SUPABASE_URL")
            or ""
        ).strip()
        key = (
            os.getenv("SAUDI_SUPABASE_SERVICE_ROLE_KEY")
            or os.getenv("SAUDI_SUPABASE_ANON_KEY")
            or os.getenv("NEXT_PUBLIC_SAUDI_SUPABASE_ANON_KEY")
            or ""
        ).strip()
        if not url or not key:
            return None
        try:
            from supabase import ClientOptions, create_client

            options = ClientOptions(
                postgrest_client_timeout=15,
                storage_client_timeout=15,
            )
            _SAUDI_SB_CLIENT = create_client(url, key, options=options)
        except TypeError:
            try:
                from supabase import create_client

                _SAUDI_SB_CLIENT = create_client(url, key)
            except Exception:
                return None
        except Exception:
            return None
        return _SAUDI_SB_CLIENT


def _get_sb_for_market(market: Optional[str] = "EGX"):
    """Route any exchange to its dedicated Supabase (if configured), shared SAUDI_SUPABASE (GCC/Metals), or Primary Supabase."""
    exch = _normalize_market_code(market)
    if exch == "TADAWUL":
        return _get_saudi_sb()
    cfg = _reg_get_market_config(exch)
    if exch != "EGX" and cfg.supabase_env_prefix == "SAUDI":
        # Check optional exchange-specific DB override (e.g. QSE_SUPABASE_URL) first, then reuse singleton _get_saudi_sb()
        from api.agentic_chat.market_registry import get_dedicated_supabase_client
        exch_override = get_dedicated_supabase_client(exch)
        if exch_override is not None:
            return exch_override
        sa_sb = _get_saudi_sb()
        if sa_sb is not None:
            return sa_sb
        return _get_sb()
    return _reg_get_supabase_for_exchange(exch, _get_sb)


def _market_unconfigured_error(market: Optional[str] = "TADAWUL", extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    cfg = _reg_get_market_config(market)
    payload: Dict[str, Any] = {
        "status": "error",
        "market": cfg.ui_code,
        "exchange": cfg.exchange,
        "currency": cfg.currency_ar or cfg.currency_code,
        "message": f"قاعدة بيانات {cfg.name_ar} ({cfg.ui_code}) غير مهيأة أو غير متاحة حالياً.",
    }
    if extra:
        payload.update(extra)
    return payload


def _saudi_unconfigured_error(extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return _market_unconfigured_error("TADAWUL", extra=extra)


_DATE_STR_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")
_DB_SYMBOL_CACHE: Dict[str, Optional[str]] = {}


def _resolve_saudi_alias_local(raw: str) -> Optional[str]:
    """Resolve Saudi ticker or Arabic/English company name using track-1 module or built-in map."""
    if not raw:
        return None
    s = str(raw).strip()
    if not s:
        return None
    upper_s = s.upper()
    for suffix in (".TADAWUL", ".SR", ".SA"):
        if upper_s.endswith(suffix):
            s = s[: -len(suffix)].strip()
            upper_s = s.upper()
            break
    if _ext_resolve_saudi_symbol is not None:
        try:
            ext_res = _ext_resolve_saudi_symbol(s)
            if ext_res:
                return str(ext_res).strip().upper()
        except Exception:
            pass
    if upper_s in {"TASI", "^TASI", "تاسي"}:
        return "TASI"
    if _SAUDI_TICKER_RE.fullmatch(upper_s):
        return upper_s
    norm_upper = _normalize_arabic_text(s).strip().upper()
    if upper_s in _BUILTIN_SAUDI_NORM_INDEX:
        return _BUILTIN_SAUDI_NORM_INDEX[upper_s]
    if norm_upper in _BUILTIN_SAUDI_NORM_INDEX:
        return _BUILTIN_SAUDI_NORM_INDEX[norm_upper]
    for k_map, v_map in _EXT_SAUDI_MAPPINGS.items():
        if _normalize_arabic_text(str(k_map)).strip().upper() == norm_upper:
            return str(v_map).strip().upper()
    return None


def _lookup_symbol_in_db(raw_text: str, market: str = "EGX") -> Optional[str]:
    """Lookup exact ticker (non-EGX) or company name against Supabase `stocks` for a given exchange."""
    clean_q = " ".join(str(raw_text or "").strip().split())
    if len(clean_q) < 2:
        return None
    norm_mkt = _normalize_market_code(market)
    cache_k = f"{norm_mkt}:{clean_q.lower()}"
    if cache_k in _DB_SYMBOL_CACHE:
        return _DB_SYMBOL_CACHE[cache_k]
    is_ascii_ticker = bool(re.fullmatch(r"[A-Za-z0-9]{2,12}", clean_q))
    # For EGX, skip obvious single-token tickers (already handled as clean symbols)
    if norm_mkt == "EGX" and (re.fullmatch(r"[A-Za-z]{2,8}", clean_q) or _SAUDI_TICKER_RE.fullmatch(clean_q)):
        return None
    found: Optional[str] = None
    try:
        sb = _get_sb_for_market(norm_mkt)
        if sb is None:
            return None
        if norm_mkt != "EGX" and is_ascii_ticker:
            res_exact = (
                sb.from_("stocks")
                .select("symbol")
                .eq("exchange", norm_mkt)
                .eq("symbol", clean_q.upper())
                .limit(1)
                .execute()
            )
            exact_rows = [r for r in (res_exact.data or []) if isinstance(r, dict) and r.get("symbol")]
            if exact_rows:
                found = str(exact_rows[0]["symbol"]).upper().strip()
        if found is None and len(clean_q) >= 3:
            safe_q = clean_q.replace("%", "").replace(",", " ").strip()
            res = (
                sb.from_("stocks")
                .select("symbol,name,name_ar")
                .eq("exchange", norm_mkt)
                .or_(f"name_ar.ilike.%{safe_q}%,name.ilike.%{safe_q}%")
                .limit(3)
                .execute()
            )
            rows = [r for r in (res.data or []) if isinstance(r, dict) and r.get("symbol")]
            if rows:
                found = str(rows[0]["symbol"]).upper().strip()
            elif " " in safe_q:
                # Try matching longest meaningful word when full Arabic phrase differs slightly
                words = sorted([w for w in safe_q.split() if len(w) >= 4], key=len, reverse=True)
                for word in words[:2]:
                    res_w = (
                        sb.from_("stocks")
                        .select("symbol")
                        .eq("exchange", norm_mkt)
                        .or_(f"name_ar.ilike.%{word}%,name.ilike.%{word}%")
                        .limit(3)
                        .execute()
                    )
                    w_rows = [r for r in (res_w.data or []) if isinstance(r, dict) and r.get("symbol")]
                    if len(w_rows) == 1:
                        found = str(w_rows[0]["symbol"]).upper().strip()
                        break
        if found is None and norm_mkt != "EGX" and any(ord(ch) > 127 for ch in clean_q):
            cands = _search_catalog_candidates(clean_q, exchange=norm_mkt, limit=1, min_score=3.5)
            if cands:
                found = str(cands[0]["symbol"]).upper().strip()
    except Exception:
        pass
    if len(_DB_SYMBOL_CACHE) < 300:
        _DB_SYMBOL_CACHE[cache_k] = found
    return found


_METALS_ALIAS_MAP: Dict[str, Tuple[str, str]] = {
    "XAUUSD": ("XAUUSD", "COMMODITIES"),
    "XAU": ("XAUUSD", "COMMODITIES"),
    "GC=F": ("XAUUSD", "COMMODITIES"),
    "GOLD": ("XAUUSD", "COMMODITIES"),
    "الذهب": ("XAUUSD", "COMMODITIES"),
    "الدهب": ("XAUUSD", "COMMODITIES"),
    "اونصة الذهب": ("XAUUSD", "COMMODITIES"),
    "أونصة الذهب": ("XAUUSD", "COMMODITIES"),
    "سعر الذهب": ("XAUUSD", "COMMODITIES"),
    "XAGUSD": ("XAGUSD", "COMMODITIES"),
    "XAG": ("XAGUSD", "COMMODITIES"),
    "SI=F": ("XAGUSD", "COMMODITIES"),
    "SILVER": ("XAGUSD", "COMMODITIES"),
    "الفضة": ("XAGUSD", "COMMODITIES"),
    "الفضه": ("XAGUSD", "COMMODITIES"),
    "اونصة الفضة": ("XAGUSD", "COMMODITIES"),
    "أونصة الفضة": ("XAGUSD", "COMMODITIES"),
    "سعر الفضة": ("XAGUSD", "COMMODITIES"),
}
_GCC_EXCHANGES_IN_SAUDI_DB = ("DFM", "ADX", "QSE", "COMMODITIES")
_GCC_SYMBOL_CACHE: Dict[str, Optional[Tuple[str, str]]] = {}


def _lookup_symbol_in_gcc_and_metals(raw_text: str) -> Optional[Tuple[str, str]]:
    """Lookup ticker or Arabic/English company name across DFM, ADX, QSE, COMMODITIES in SAUDI_SUPABASE."""
    clean_q = " ".join(str(raw_text or "").strip().split())
    if len(clean_q) < 2:
        return None
    cache_k = clean_q.lower()
    if cache_k in _GCC_SYMBOL_CACHE:
        return _GCC_SYMBOL_CACHE[cache_k]
    found: Optional[Tuple[str, str]] = None
    try:
        sb_sa = _get_saudi_sb()
        if sb_sa is not None:
            up = clean_q.upper()
            if re.fullmatch(r"[A-Z0-9]{2,12}", up):
                res = (
                    sb_sa.from_("stocks")
                    .select("symbol,exchange")
                    .in_("exchange", list(_GCC_EXCHANGES_IN_SAUDI_DB))
                    .eq("symbol", up)
                    .limit(1)
                    .execute()
                )
                rows = [r for r in (res.data or []) if isinstance(r, dict) and r.get("symbol")]
                if rows:
                    found = (str(rows[0]["symbol"]).upper().strip(), str(rows[0]["exchange"]).upper().strip())
            if found is None and len(clean_q) >= 3:
                safe_q = clean_q.replace("%", "").replace(",", " ").strip()
                res = (
                    sb_sa.from_("stocks")
                    .select("symbol,exchange")
                    .in_("exchange", list(_GCC_EXCHANGES_IN_SAUDI_DB))
                    .or_(f"name_ar.ilike.%{safe_q}%,name.ilike.%{safe_q}%")
                    .limit(2)
                    .execute()
                )
                rows = [r for r in (res.data or []) if isinstance(r, dict) and r.get("symbol")]
                if rows:
                    found = (str(rows[0]["symbol"]).upper().strip(), str(rows[0]["exchange"]).upper().strip())
    except Exception:
        pass
    if len(_GCC_SYMBOL_CACHE) < 300:
        _GCC_SYMBOL_CACHE[cache_k] = found
    return found


def _resolve_symbol_and_market(sym: Any, explicit_market: Optional[str] = None) -> Tuple[str, str]:
    """Resolve raw ticker or Arabic/English name to (normalized_symbol, exchange_code)."""
    if not sym:
        return ("", "EGX")
    raw = str(sym).strip()
    if not raw:
        return ("", "EGX")
    clean = raw.upper()

    # 0. Gold & Silver / Commodities aliases
    if clean in _METALS_ALIAS_MAP:
        return _METALS_ALIAS_MAP[clean]
    if raw in _METALS_ALIAS_MAP:
        return _METALS_ALIAS_MAP[raw]

    # 1. Explicit exchange suffixes take top priority (.CA, .SR, .SA, .TADAWUL, .QA, .QE, .DU, .AD, .AE, ...)
    suf_match = _reg_detect_exchange_from_suffix(raw)
    if suf_match:
        core_sym, exch = suf_match
        if exch == "EGX":
            resolved = resolve_stock_symbol(core_sym) or _lookup_symbol_in_db(core_sym, market="EGX")
            return (resolved or core_sym, "EGX")
        if exch == "TADAWUL":
            saudi_hit = _resolve_saudi_alias_local(core_sym) or _lookup_symbol_in_db(core_sym, market="TADAWUL")
            return (saudi_hit or core_sym, "TADAWUL")
        db_hit = _lookup_symbol_in_db(core_sym, market=exch)
        return (db_hit or core_sym, exch)

    # 1b. When caller explicitly specifies a non-EGX market parameter (e.g. get_stock(symbols=["ADIB"], market="ADX")),
    # resolve within that exchange first and do NOT fall back to EGX aliases/tickers for clean ticker symbols.
    if explicit_market:
        exp_mkt = _normalize_market_code(explicit_market)
        if exp_mkt == "EGX":
            # Respect an explicit market; exact Egyptian ticker/name before
            # Saudi aliases (e.g. EGX SAIB vs Tadawul 1030).
            known_egx = set(ARABIC_STOCK_MAPPINGS.values()) | set(CANONICAL_EGX_STOCK_NAMES) | set(EGX_USD_SYMBOLS)
            if clean in known_egx:
                return (clean, "EGX")
            egx_hit = _lookup_symbol_in_db(raw, market="EGX")
            if egx_hit:
                return (egx_hit, "EGX")
        if exp_mkt != "EGX":
            if exp_mkt == "TADAWUL":
                saudi_hit = _resolve_saudi_alias_local(raw) or _lookup_symbol_in_db(raw, market="TADAWUL")
                if saudi_hit:
                    return (saudi_hit, "TADAWUL")
            exp_db = _lookup_symbol_in_db(raw, market=exp_mkt)
            if exp_db:
                return (exp_db, exp_mkt)
            if re.fullmatch(r"[A-Za-z0-9]{2,12}", clean):
                return (clean, exp_mkt)

    # 2. Active non-EGX market DB lookup takes priority before EGX static aliases
    active_mkt = get_active_market_context()
    if active_mkt != "EGX":
        active_db = _lookup_symbol_in_db(raw, market=active_mkt)
        if active_db:
            return (active_db, active_mkt)
        if active_mkt in _GCC_EXCHANGES_IN_SAUDI_DB:
            gcc_act = _lookup_symbol_in_gcc_and_metals(raw)
            if gcc_act:
                return gcc_act

    # 3. In the active EGX market, canonical Egyptian identity beats a
    # foreign text alias. Explicit foreign exchange/suffixes were handled
    # above. This is catalog identity validation, not intent routing.
    _egx_known_tickers = set(ARABIC_STOCK_MAPPINGS.values()) | set(CANONICAL_EGX_STOCK_NAMES) | set(EGX_USD_SYMBOLS)
    if active_mkt == "EGX" and clean in _egx_known_tickers:
        return (clean, "EGX")
    # Direct Saudi aliases and explicit numeric tickers remain available.
    gcc_exact = _lookup_symbol_in_gcc_and_metals(raw)
    if gcc_exact and (len(raw) >= 5 or clean == gcc_exact[0]):
        if clean not in _egx_known_tickers or active_mkt in _GCC_EXCHANGES_IN_SAUDI_DB:
            return gcc_exact

    saudi_hit = _resolve_saudi_alias_local(raw)
    if saudi_hit:
        return (saudi_hit, "TADAWUL")

    # 4. Exact EGX ticker in ARABIC_STOCK_MAPPINGS before fuzzy EGX resolution
    if clean in _egx_known_tickers:
        return (clean, "EGX")

    if gcc_exact:
        return gcc_exact

    # 5. EGX alias resolution ONLY for non-ASCII (Arabic) names or exact keys in ARABIC_STOCK_MAPPINGS
    # (NEVER let resolve_stock_symbol's blind len>=3 ASCII fallback or substring match mangle GCC/future tickers like QNBK/AIRARABIA/EMAAR!)
    has_non_ascii = any(ord(ch) > 127 for ch in raw)
    if has_non_ascii or clean in ARABIC_STOCK_MAPPINGS or raw in ARABIC_STOCK_MAPPINGS:
        resolved_egx = resolve_stock_symbol(raw) if has_non_ascii else (ARABIC_STOCK_MAPPINGS.get(clean) or ARABIC_STOCK_MAPPINGS.get(raw))
        if resolved_egx:
            return (resolved_egx, "EGX")

    # 6. DB company-name / ticker fallback (prioritize active market context when un-suffixed)
    if active_mkt != "EGX":
        egx_db = _lookup_symbol_in_db(raw, market="EGX")
        if egx_db:
            return (egx_db, "EGX")
        return (clean, active_mkt)
    else:
        egx_db = _lookup_symbol_in_db(raw, market="EGX")
        if egx_db:
            return (egx_db, "EGX")
        saudi_db = _lookup_symbol_in_db(raw, market="TADAWUL")
        if saudi_db:
            return (saudi_db, "TADAWUL")

    return (clean, "EGX")


def _normalize_symbol(sym: Any) -> str:
    """Normalize stock symbol across EGX & Tadawul, preserving backward-compatible return value."""
    resolved, _ = _resolve_symbol_and_market(sym)
    return resolved


def _safe_float(val: Any, decimals: int = 2) -> Optional[float]:
    """Safely cast value to float with bounded precision."""
    try:
        if val is None or val == "":
            return None
        f = float(val)
        if not math.isfinite(f):
            return None
        return round(f, decimals)
    except Exception:
        return None


def _price_decimals(val: float) -> int:
    """Use 4 decimals under 2 EGP (penny stocks like PHGC), 3 under 10 EGP, 2 otherwise."""
    mag = abs(val)
    if mag < 2.0:
        return 4
    if mag < 10.0:
        return 3
    return 2


def _safe_price(val: Any) -> Optional[float]:
    """Cast a price/level value preserving dynamic EGX tick precision."""
    try:
        if val is None or val == "":
            return None
        f = float(val)
        if f != f or abs(f) == float("inf"):
            return None
        return round(f, _price_decimals(f))
    except Exception:
        return None


def _get_latest_table_date(
    sb: Any,
    table: str,
    date_col: str = "date",
    exchange: Optional[str] = "EGX",
) -> Optional[str]:
    """Fetch the latest YYYY-MM-DD trading date present in a Supabase market table."""
    cache_key = f"latest_date:{table}:{date_col}:{exchange}"
    cached = _get_tool_cached(cache_key)
    if cached is not None:
        return cached
    try:
        q = sb.from_(table).select(date_col)
        if exchange:
            q = q.eq("exchange", exchange)
        res = q.order(date_col, desc=True).limit(1).execute()
        rows = res.data or []
        if rows and isinstance(rows[0], dict):
            d = rows[0].get(date_col)
            if isinstance(d, str) and _DATE_STR_RE.match(d):
                _set_tool_cached(cache_key, d)
                return d
    except Exception:
        pass
    return None


def _alias_name_for_symbol(sym: str, market: Optional[str] = None) -> Optional[str]:
    eff_mkt = _normalize_market_code(market) if market else (
        "TADAWUL" if _SAUDI_TICKER_RE.fullmatch(str(sym or "").strip()) else "EGX"
    )
    sym_u = str(sym or "").strip().upper()
    if eff_mkt == "TADAWUL":
        canon_sa = _EXT_SAUDI_NAMES_AR.get(sym_u)
        if canon_sa:
            return canon_sa
        # Prefer Arabic names first
        for src in (_BUILTIN_SAUDI_ALIASES, _EXT_SAUDI_MAPPINGS):
            for name_k, mapped_sym in src.items():
                if str(mapped_sym).upper() == sym_u and re.search(r"[\u0600-\u06FF]", str(name_k)):
                    return str(name_k)
        for src in (_BUILTIN_SAUDI_ALIASES, _EXT_SAUDI_MAPPINGS):
            for name_k, mapped_sym in src.items():
                if str(mapped_sym).upper() == sym_u:
                    return str(name_k)
        return None
    if eff_mkt in ("QSE", "DFM", "ADX"):
        gcc_ar = get_gcc_stock_name_ar(sym_u, eff_mkt)
        if gcc_ar:
            return gcc_ar
    for ar_name, mapped_sym in ARABIC_STOCK_MAPPINGS.items():
        if mapped_sym == sym:
            return ar_name
    return None


def _resolve_effective_market(
    market: Optional[str] = None,
    symbols: Optional[List[str]] = None,
) -> str:
    """Resolve tool execution market: explicit param > symbol exchange > active UI ContextVar."""
    if market and str(market).strip():
        return _normalize_market_code(market)
    if symbols:
        resolved_mkts = []
        for s in symbols:
            if s and str(s).strip():
                _, m = _resolve_symbol_and_market(s)
                resolved_mkts.append(m)
        non_egx = [m for m in resolved_mkts if m != "EGX"]
        if non_egx:
            return non_egx[0]
        if resolved_mkts:
            return "EGX"
    return get_active_market_context()


def _group_symbols_by_exchange(
    symbols: Optional[List[str]],
    market: Optional[str] = None,
) -> Dict[str, List[str]]:
    """Resolve and group symbols by canonical exchange code (EGX, TADAWUL, QSE, DFM, ADX, ...)."""
    grouped: Dict[str, List[str]] = {}
    seen_per_exch: Dict[str, set] = {}
    tok = set_active_market_context(market) if market else None
    try:
        for raw in symbols or []:
            if not raw:
                continue
            sym, mkt = _resolve_symbol_and_market(raw, explicit_market=market)
            if not sym:
                continue
            exch = _normalize_market_code(mkt)
            seen = seen_per_exch.setdefault(exch, set())
            if sym not in seen and len(seen) < 25:
                seen.add(sym)
                grouped.setdefault(exch, []).append(sym)
    finally:
        if tok is not None:
            reset_active_market_context(tok)
    return grouped


def _split_symbols_by_market(symbols: Optional[List[str]]) -> Tuple[List[str], List[str]]:
    """Backward-compatible wrapper returning (egx_symbols, tasi_symbols)."""
    grouped = _group_symbols_by_exchange(symbols)
    return (grouped.get("EGX", []), grouped.get("TADAWUL", []))


def _is_real_saudi_sb(sb: Any) -> bool:
    """True only when operating on a live (non-mock) Supabase client instance."""
    if sb is None:
        return False
    if _SAUDI_SB_CLIENT is not None and sb is _SAUDI_SB_CLIENT:
        return True
    if supabase is not None and sb is supabase:
        return True
    url = getattr(sb, "supabase_url", None)
    key = getattr(sb, "supabase_key", None)
    return isinstance(url, str) and url.startswith(("http://", "https://")) and isinstance(key, str) and bool(key)


def _extract_sb_url_and_key(sb: Any) -> Tuple[str, str]:
    """Extract (url, key) from any live Supabase client (Primary, Saudi, or future dedicated DB)."""
    url = getattr(sb, "supabase_url", None)
    key = getattr(sb, "supabase_key", None)
    if isinstance(url, str) and url.startswith(("http://", "https://")) and isinstance(key, str) and key:
        return (url.strip().rstrip("/"), key.strip())
    _ensure_env_loaded()
    if _SAUDI_SB_CLIENT is not None and sb is _SAUDI_SB_CLIENT:
        sa_url = (os.getenv("SAUDI_SUPABASE_URL") or os.getenv("NEXT_PUBLIC_SAUDI_SUPABASE_URL") or "").strip().rstrip("/")
        sa_key = (
            os.getenv("SAUDI_SUPABASE_SERVICE_ROLE_KEY")
            or os.getenv("SAUDI_SUPABASE_ANON_KEY")
            or os.getenv("NEXT_PUBLIC_SAUDI_SUPABASE_ANON_KEY")
            or ""
        ).strip()
        return (sa_url, sa_key)
    if supabase is not None and sb is supabase:
        p_url = (os.getenv("SUPABASE_URL") or os.getenv("NEXT_PUBLIC_SUPABASE_URL") or "").strip().rstrip("/")
        p_key = (
            os.getenv("SUPABASE_SERVICE_ROLE_KEY")
            or os.getenv("SUPABASE_KEY")
            or os.getenv("NEXT_PUBLIC_SUPABASE_ANON_KEY")
            or ""
        ).strip()
        return (p_url, p_key)
    return ("", "")


def _get_saudi_openapi_schema(sb: Any) -> Dict[str, set]:
    """Fetch and cache PostgREST OpenAPI table->columns map for any live Supabase client."""
    if not _is_real_saudi_sb(sb):
        return {}
    url, key = _extract_sb_url_and_key(sb)
    if not url or not key:
        return {}
    cache_key = f"openapi_cols:{url}"
    cached = _get_tool_cached(cache_key)
    if isinstance(cached, dict):
        return cached
    try:
        req = urllib.request.Request(
            f"{url}/rest/v1/",
            headers={
                "apikey": key,
                "Authorization": f"Bearer {key}",
                "Accept": "application/openapi+json",
            },
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            spec = json.loads(resp.read().decode("utf-8"))
        defs = spec.get("definitions") or {}
        table_cols: Dict[str, set] = {}
        for tbl_name, tbl_def in defs.items():
            props = tbl_def.get("properties") if isinstance(tbl_def, dict) else None
            if isinstance(props, dict):
                table_cols[tbl_name] = set(props.keys())
        if table_cols:
            _set_tool_cached(cache_key, table_cols)
        return table_cols
    except Exception:
        return {}


def _get_saudi_table_columns(table_name: str, sb: Any) -> Optional[set]:
    """Return actual column set for a table on any live Supabase client if inspectable, else None."""
    schema = _get_saudi_openapi_schema(sb)
    if table_name in schema:
        return schema[table_name]
    return None


_SAUDI_TI_DESIRED_COLS = [
    "symbol",
    "date",
    "updated_at",
    "close",
    "change_pct",
    "volume",
    "vol_sma20",
    "volume_sma_20",
    "r_vol",
    "rsi_14",
    "macd",
    "macd_signal",
    "macd_histogram",
    "bb_upper",
    "bb_lower",
    "ema_20",
    "ema_50",
    "ema_200",
    "vwap_20",
    "momentum_10",
    "cmf_20",
    "atr_14",
    "adx_14",
    "king_ai_score",
]

_SAUDI_TI_BASE_SAFE_COLS = {
    "symbol",
    "updated_at",
    "close",
    "change_pct",
    "volume",
    "volume_sma_20",
    "rsi_14",
    "ema_50",
    "ema_200",
    "vwap_20",
    "momentum_10",
    "atr_14",
    "adx_14",
    "cmf_20",
}

_PRIMARY_TI_BASE_SAFE_COLS = {
    "symbol",
    "date",
    "close",
    "change_pct",
    "volume",
    "vol_sma20",
    "r_vol",
    "rsi_14",
    "macd",
    "macd_signal",
    "macd_histogram",
    "bb_upper",
    "bb_lower",
    "ema_20",
    "ema_50",
    "ema_200",
    "vwap_20",
    "cmf_20",
    "king_ai_score",
}


def _saudi_ti_select_and_order(sb: Any) -> Tuple[str, str]:
    """Build schema-safe SELECT projection and order column for stock_technical_indicators."""
    cols = _get_saudi_table_columns("stock_technical_indicators", sb)
    if cols:
        chosen = [c for c in _SAUDI_TI_DESIRED_COLS if c in cols]
        order_col = "date" if "date" in cols else ("updated_at" if "updated_at" in cols else "symbol")
        if chosen:
            return (",".join(chosen), order_col)
    if supabase is not None and sb is supabase:
        chosen = [c for c in _SAUDI_TI_DESIRED_COLS if c in _PRIMARY_TI_BASE_SAFE_COLS]
        return (",".join(chosen), "date")
    chosen = [c for c in _SAUDI_TI_DESIRED_COLS if c in _SAUDI_TI_BASE_SAFE_COLS]
    return (",".join(chosen), "updated_at")


def _ema_series(values: List[float], period: int) -> Optional[float]:
    if not values or len(values) < period:
        return None
    k = 2.0 / (period + 1)
    ema = sum(values[:period]) / period
    for v in values[period:]:
        ema = v * k + ema * (1.0 - k)
    return ema


def _ema_full_series(values: List[float], period: int) -> List[float]:
    if not values:
        return []
    k = 2.0 / (period + 1)
    ema = values[0]
    out = [ema]
    for v in values[1:]:
        ema = v * k + ema * (1.0 - k)
        out.append(ema)
    return out


def _rsi_wilder(closes: List[float], period: int = 14) -> Optional[float]:
    if len(closes) < period + 1:
        return None
    deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    gains = [max(d, 0.0) for d in deltas]
    losses = [max(-d, 0.0) for d in deltas]
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for i in range(period, len(deltas)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def _compute_indicators_from_price_rows(rows_desc: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Compute split-safe technical indicators & S/R levels from OHLCV bars (ordered newest first)."""
    valid = [
        r for r in (rows_desc or [])
        if isinstance(r, dict) and r.get("close") is not None and float(r.get("close") or 0) > 0
    ]
    if not valid:
        return {}
    desc_sorted = sorted(valid, key=lambda r: str(r.get("date") or ""), reverse=True)
    post_split_desc = desc_sorted
    for idx_s in range(1, len(desc_sorted)):
        cur_c = float(desc_sorted[idx_s - 1]["close"])
        prev_c = float(desc_sorted[idx_s]["close"])
        if prev_c > 0 and ((cur_c / prev_c) < 0.45 or (cur_c / prev_c) > 2.25):
            post_split_desc = desc_sorted[:idx_s]
            break
    asc = list(reversed(post_split_desc))
    closes = [float(r["close"]) for r in asc]
    highs = [float(r.get("high") or r["close"]) for r in asc]
    lows = [float(r.get("low") or r["close"]) for r in asc]
    vols = [float(r.get("volume") or 0.0) for r in asc]

    latest = asc[-1]
    close_val = closes[-1]
    prev_close = closes[-2] if len(closes) >= 2 else None
    change_pct = ((close_val - prev_close) / prev_close * 100.0) if prev_close else None

    vol_latest = vols[-1]
    vol_window = vols[-20:] if len(vols) >= 5 else vols
    nonzero_vols = [v for v in vol_window if v > 0]
    vol_sma20 = (sum(nonzero_vols) / len(nonzero_vols)) if nonzero_vols else None
    r_vol = (vol_latest / vol_sma20) if (vol_sma20 and vol_sma20 > 0) else None

    rsi_14 = _rsi_wilder(closes, 14)
    ema_20 = _ema_series(closes, 20)
    ema_50 = _ema_series(closes, 50)
    ema_200 = _ema_series(closes, 200)

    macd_val = macd_sig = macd_hist = None
    if len(closes) >= 26:
        e12 = _ema_full_series(closes, 12)
        e26 = _ema_full_series(closes, 26)
        macd_line = [a - b for a, b in zip(e12, e26)]
        sig_line = _ema_full_series(macd_line, 9)
        macd_val = macd_line[-1]
        macd_sig = sig_line[-1]
        macd_hist = macd_val - macd_sig

    bb_up = bb_low = None
    if len(closes) >= 20:
        w20 = closes[-20:]
        sma20 = sum(w20) / 20.0
        var20 = sum((x - sma20) ** 2 for x in w20) / 20.0
        std20 = math.sqrt(var20)
        bb_up = sma20 + 2.0 * std20
        bb_low = sma20 - 2.0 * std20

    vwap_20 = None
    recent_20_bars = asc[-20:]
    tv_sum = 0.0
    v_sum = 0.0
    for b in recent_20_bars:
        v = float(b.get("volume") or 0.0)
        if v > 0:
            tp = (float(b.get("high") or b["close"]) + float(b.get("low") or b["close"]) + float(b["close"])) / 3.0
            tv_sum += tp * v
            v_sum += v
    if v_sum > 0:
        vwap_20 = tv_sum / v_sum

    cmf_20 = None
    mf_vol_sum = 0.0
    cmf_v_sum = 0.0
    for b in recent_20_bars:
        v = float(b.get("volume") or 0.0)
        hi = float(b.get("high") or b["close"])
        lo = float(b.get("low") or b["close"])
        cl = float(b["close"])
        if v > 0 and hi > lo:
            mfm = ((cl - lo) - (hi - cl)) / (hi - lo)
            mf_vol_sum += mfm * v
            cmf_v_sum += v
    if cmf_v_sum > 0:
        cmf_20 = mf_vol_sum / cmf_v_sum

    mom_10 = ((close_val / closes[-11] - 1.0) * 100.0) if len(closes) >= 11 and closes[-11] > 0 else None

    recent_20_lows = [lo for lo in lows[-20:] if lo > 0]
    recent_20_highs = [hi for hi in highs[-20:] if hi > 0]
    all_60_lows = [lo for lo in lows[-60:] if lo > 0]
    all_60_highs = [hi for hi in highs[-60:] if hi > 0]

    s1 = _safe_price(min(recent_20_lows)) if recent_20_lows else _safe_price(close_val * 0.96)
    r1 = _safe_price(max(recent_20_highs)) if recent_20_highs else _safe_price(close_val * 1.05)
    s2 = _safe_price(min(all_60_lows)) if all_60_lows else (_safe_price(s1 * 0.96) if s1 else None)
    r2 = _safe_price(max(all_60_highs)) if all_60_highs else (_safe_price(r1 * 1.05) if r1 else None)
    s1, r1, s2, r2 = _sanitize_support_resistance_levels(
        _safe_price(close_val),
        s1,
        r1,
        s2,
        r2,
        bb_low=_safe_price(bb_low),
        bb_up=_safe_price(bb_up),
    )

    # Heuristic technical score (0-100) from verified price/indicator series
    score = 50.0
    if ema_50 and close_val > ema_50:
        score += 12.0
    elif ema_50 and close_val < ema_50:
        score -= 10.0
    if ema_200 and close_val > ema_200:
        score += 10.0
    if rsi_14 is not None:
        if 45.0 <= rsi_14 <= 66.0:
            score += 12.0
        elif rsi_14 < 35.0:
            score += 6.0
        elif rsi_14 > 75.0:
            score -= 12.0
    if cmf_20 is not None:
        score += 10.0 if cmf_20 > 0.05 else (-8.0 if cmf_20 < -0.05 else 0.0)
    if r_vol is not None and r_vol >= 1.2 and (change_pct or 0) > 0:
        score += 6.0
    king_score = round(max(5.0, min(95.0, score)), 1)

    return {
        "date": latest.get("date"),
        "close": _safe_price(close_val),
        "change_pct": _safe_float(change_pct, 2),
        "volume": int(round(vol_latest)) if vol_latest else 0,
        "vol_sma20": round(vol_sma20, 0) if vol_sma20 else None,
        "r_vol": _safe_float(r_vol, 2),
        "rsi_14": _safe_float(rsi_14, 2),
        "ema_20": _safe_price(ema_20),
        "ema_50": _safe_price(ema_50),
        "ema_200": _safe_price(ema_200),
        "macd": _safe_float(macd_val, 4),
        "macd_signal": _safe_float(macd_sig, 4),
        "macd_histogram": _safe_float(macd_hist, 4),
        "bb_upper": _safe_price(bb_up),
        "bb_lower": _safe_price(bb_low),
        "vwap_20": _safe_price(vwap_20),
        "momentum_10": _safe_float(mom_10, 2),
        "cmf_20": _safe_float(cmf_20, 3),
        "support_1": s1,
        "resistance_1": r1,
        "support_2": s2,
        "resistance_2": r2,
        "stop_loss": _safe_price(s1 * 0.98) if s1 else None,
        "entry_zone": f"{s1} – {_safe_price(s1 * 1.02)}" if s1 else "غير محدد",
        "king_ai_score": king_score,
        "source": "computed_from_ohlcv",
    }


_SAUDI_STORAGE_EXCHANGES = frozenset({"TADAWUL", "DFM", "ADX", "QSE", "COMMODITIES"})


def _backfill_saudi_ohlcv_from_storage(
    sb: Any,
    exchange: str,
    by_sym: Dict[str, List[Dict[str, Any]]],
    syms: List[str],
    limit_per_sym: int,
) -> Dict[str, List[Dict[str, Any]]]:
    """
    Hybrid Storage + Postgres merge for Saudi/GCC/Commodities chatbot reads.
    Only fetches from SAUDI_SUPABASE Storage (`market-history`) when:
      - caller requests >220 bars (multi-year history beyond rolling Postgres tail), OR
      - a symbol returned fewer than `min(limit_per_sym, 60)` rows in Postgres
        (e.g. suspended, thinly traded, or newly archived stock).
    Returns newest-first descending rows per symbol (matching `stock_prices` order).
    """
    ex = str(exchange or "").strip().upper()
    if ex == "TASI":
        ex = "TADAWUL"
    if sb is None or ex not in _SAUDI_STORAGE_EXCHANGES or not syms:
        return by_sym

    need_storage_syms: List[str] = []
    min_ok = min(max(int(limit_per_sym or 60), 1), 60)
    force_storage = int(limit_per_sym or 0) > 220
    for s in syms:
        s_u = str(s or "").strip().upper()
        if not s_u:
            continue
        existing = by_sym.get(s_u) or by_sym.get(s) or []
        if force_storage or len(existing) < min_ok:
            need_storage_syms.append(s_u)

    if not need_storage_syms:
        return by_sym

    try:
        from api.saudi_storage_history import (
            load_storage_symbol_bars,
            merge_bars_storage_with_live,
        )
    except Exception:
        return by_sym

    cap = max(1, min(int(limit_per_sym or 120), 5000))
    for s_u in need_storage_syms[:6]:
        try:
            st_bars = load_storage_symbol_bars(sb, ex, s_u)
            if not st_bars:
                continue
            live_rows = list(reversed(by_sym.get(s_u) or []))
            merged_asc = merge_bars_storage_with_live(st_bars, live_rows)
            if merged_asc:
                # Attach symbol and return newest-first descending
                desc_rows = [
                    {**bar, "symbol": s_u}
                    for bar in reversed(merged_asc[-cap:])
                ]
                by_sym[s_u] = desc_rows
        except Exception:
            continue
    return by_sym


def _fetch_saudi_ohlcv_for_symbols(
    sb: Any, syms: List[str], limit_per_sym: int = 120, exchange: str = "TADAWUL"
) -> Dict[str, List[Dict[str, Any]]]:
    """Fetch bounded OHLCV bars from `stock_prices` (+ Storage backfill when needed) grouped newest-first by symbol."""
    if not syms or sb is None:
        return {}
    if len(syms) == 1 and limit_per_sym > 220:
        per_sym = min(int(limit_per_sym), 5000)
        db_per_sym = 400
    else:
        per_sym = min(220, max(45, 950 // max(len(syms), 1))) if len(syms) > 3 else min(limit_per_sym, 220)
        db_per_sym = per_sym
    total_limit = min(len(syms) * db_per_sym, 1000)
    by_sym: Dict[str, List[Dict[str, Any]]] = {}
    try:
        res = (
            sb.from_("stock_prices")
            .select("symbol,date,open,high,low,close,volume")
            .eq("exchange", exchange)
            .in_("symbol", syms)
            .order("date", desc=True)
            .limit(total_limit)
            .execute()
        )
        for r in (res.data or []):
            s = str(r.get("symbol") or "").strip().upper()
            if s:
                by_sym.setdefault(s, []).append(r)
    except Exception:
        by_sym = {}

    return _backfill_saudi_ohlcv_from_storage(sb, exchange, by_sym, syms, per_sym)


def _fetch_saudi_recent_dates(sb: Any, count: int = 25, exchange: str = "TADAWUL") -> List[str]:
    """Return latest trading dates from `market_index` (fallback `stock_prices`) for any exchange."""
    cache_key = f"recent_dates:{exchange}:{count}"
    cached = _get_tool_cached(cache_key)
    if cached is not None:
        return cached
    try:
        res = (
            sb.from_("market_index")
            .select("date")
            .eq("exchange", exchange)
            .order("date", desc=True)
            .limit(min(count * 2, 60))
            .execute()
        )
        dates: List[str] = []
        seen = set()
        for r in (res.data or []):
            d = r.get("date")
            if isinstance(d, str) and d not in seen:
                seen.add(d)
                dates.append(d)
                if len(dates) >= count:
                    break
        if dates:
            _set_tool_cached(cache_key, dates)
        return dates
    except Exception:
        return []


def _get_saudi_computed_market_indicators(
    sb: Any, lookback_days: int = 22, exchange: str = "TADAWUL"
) -> List[Dict[str, Any]]:
    """
    Compute per-stock indicators from recent OHLCV bars for any exchange when
    `stock_technical_indicators` has not been populated yet.
    Cached 5 minutes in-memory to keep DB reads minimal.
    """
    cache_key = f"computed_mkt_ti:{exchange}:{lookback_days}"
    cached = _get_tool_cached(cache_key)
    if cached is not None:
        return cached

    dates = _fetch_saudi_recent_dates(sb, count=lookback_days, exchange=exchange)
    if not dates:
        return []
    start_date = dates[-1]
    all_rows: List[Dict[str, Any]] = []
    try:
        if len(dates) <= 2:
            res = (
                sb.from_("stock_prices")
                .select("symbol,date,open,high,low,close,volume")
                .eq("exchange", exchange)
                .in_("date", dates)
                .limit(700)
                .execute()
            )
            all_rows = res.data or []
        else:
            # Bounded pagination up to 6 pages (<= 6000 rows covering ~264 stocks * 22 days)
            page_size = 1000
            for page in range(7):
                start_idx = page * page_size
                end_idx = start_idx + page_size - 1
                res = (
                    sb.from_("stock_prices")
                    .select("symbol,date,open,high,low,close,volume")
                    .eq("exchange", exchange)
                    .gte("date", start_date)
                    .order("date", desc=True)
                    .range(start_idx, end_idx)
                    .execute()
                )
                batch = res.data or []
                all_rows.extend(batch)
                if len(batch) < page_size:
                    break
    except Exception:
        return []

    by_sym: Dict[str, List[Dict[str, Any]]] = {}
    for r in all_rows:
        s = r.get("symbol")
        if s:
            by_sym.setdefault(s, []).append(r)

    computed: List[Dict[str, Any]] = []
    for s_sym, sym_rows in by_sym.items():
        ind = _compute_indicators_from_price_rows(sym_rows)
        if ind:
            ind["symbol"] = s_sym
            computed.append(ind)

    if computed:
        _set_tool_cached(cache_key, computed)
    return computed


def _fetch_saudi_names_map(sb: Any, syms: List[str], exchange: str = "TADAWUL") -> Dict[str, Dict[str, str]]:
    """Fetch name / name_ar / sector for symbols on any exchange cleanly."""
    if not syms or sb is None:
        return {}
    out: Dict[str, Dict[str, str]] = {}
    try:
        res = (
            sb.from_("stocks")
            .select("symbol,name,name_ar,sector")
            .eq("exchange", exchange)
            .in_("symbol", syms[:50])
            .limit(50)
            .execute()
        )
        for r in (res.data or []):
            s = r.get("symbol")
            if s:
                out[s] = {
                    "name": r.get("name") or s,
                    "name_ar": r.get("name_ar") or "",
                    "sector": r.get("sector") or "",
                }
    except Exception:
        pass
    return out


# ---------------------------------------------------------------------------
# Tool: get_stock
# ---------------------------------------------------------------------------
def _build_ui_chart_payload(
    rows_desc: List[Dict[str, Any]],
    ema_50: Optional[float] = None,
    support_1: Optional[float] = None,
    resistance_1: Optional[float] = None,
    currency: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Build compact 30-session price/volume series for client-side SVG rendering (stripped before LLM prompt)."""
    if not rows_desc:
        return None
    pts: List[Dict[str, Any]] = []
    for r in reversed(rows_desc[:30]):
        if not isinstance(r, dict):
            continue
        c_val = _safe_price(r.get("close"))
        if c_val is None or c_val <= 0:
            continue
        v_raw = _safe_float(r.get("volume"), 0)
        v_val = int(v_raw) if (v_raw is not None and v_raw >= 0) else None
        pts.append({
            "d": str(r.get("date") or "")[:10],
            "c": c_val,
            "v": v_val,
        })
    if len(pts) < 3:
        return None
    payload: Dict[str, Any] = {
        "series": pts,
        "basis": "stored_daily_series",
        "ema50": ema_50,
        "support1": support_1,
        "resistance1": resistance_1,
    }
    if currency:
        payload["currency"] = currency
    return payload


def _distinct_secondary_levels(
    support_1: Optional[float],
    support_2: Optional[float],
    resistance_1: Optional[float],
    resistance_2: Optional[float],
    bb_low: Optional[float] = None,
    bb_up: Optional[float] = None,
) -> Tuple[Optional[float], Optional[float]]:
    """Ensure S2 < S1 and R2 > R1 when extremes coincide, and clamp unadjusted outlier R2 spikes."""
    s2 = support_2
    if support_1 and (s2 is None or s2 >= support_1 * 0.995):
        if bb_low and bb_low < support_1 * 0.99:
            s2 = _safe_price(bb_low)
        else:
            s2 = _safe_price(support_1 * 0.96)

    r2 = resistance_2
    if resistance_1 and (r2 is None or r2 <= resistance_1 * 1.005 or r2 > resistance_1 * 2.2):
        if bb_up and resistance_1 * 1.01 < bb_up <= resistance_1 * 2.2:
            r2 = _safe_price(bb_up)
        else:
            r2 = _safe_price(resistance_1 * (1.10 if (r2 and r2 > resistance_1 * 2.2) else 1.05))

    return s2, r2


def _sanitize_support_resistance_levels(
    close: Optional[float],
    support_1: Optional[float],
    resistance_1: Optional[float],
    support_2: Optional[float] = None,
    resistance_2: Optional[float] = None,
    *,
    bb_low: Optional[float] = None,
    bb_up: Optional[float] = None,
    atr: Optional[float] = None,
) -> Tuple[Optional[float], Optional[float], Optional[float], Optional[float]]:
    """Keep S1/R1/S2/R2 within sane post-split market bands and prevent R1 <= close (e.g. FWRY 18.62/18.62 or GTWL R1=158.99)."""
    if not close or close <= 0:
        return support_1, resistance_1, support_2, resistance_2

    s1 = support_1
    if s1 is None or s1 < close * 0.65 or s1 > close * 0.997:
        cand_s1: Optional[float] = None
        if bb_low and close * 0.65 <= bb_low <= close * 0.997:
            cand_s1 = bb_low
        elif atr and atr > 0:
            atr_s1 = close - 1.5 * atr
            if close * 0.65 <= atr_s1 <= close * 0.997:
                cand_s1 = atr_s1
        s1 = _safe_price(cand_s1 if cand_s1 is not None else close * 0.95)
    else:
        s1 = _safe_price(s1)

    r1 = resistance_1
    if r1 is None or r1 <= close * 1.003 or r1 > close * 1.45:
        cand_r1: Optional[float] = None
        if bb_up and close * 1.005 < bb_up <= close * 1.45:
            cand_r1 = bb_up
        elif atr and atr > 0:
            atr_r1 = close + 2.0 * atr
            if close * 1.005 < atr_r1 <= close * 1.45:
                cand_r1 = atr_r1
        r1 = _safe_price(cand_r1 if cand_r1 is not None else close * 1.05)
    else:
        r1 = _safe_price(r1)

    bb_up_safe = bb_up if (bb_up and bb_up <= close * 1.65) else None
    bb_low_safe = bb_low if (bb_low and bb_low >= close * 0.50) else None
    s2, r2 = _distinct_secondary_levels(s1, support_2, r1, resistance_2, bb_low=bb_low_safe, bb_up=bb_up_safe)

    if r1 and r2 and r2 > close * 1.85:
        r2 = _safe_price(min(r1 * 1.12, close * 1.85))
    if s1 and s2 and s2 < close * 0.45:
        s2 = _safe_price(max(s1 * 0.92, close * 0.45))

    return s1, r1, s2, r2


def _compute_clean_ohlcv_levels(
    sym_rows: List[Dict[str, Any]],
    close_hint: Optional[float] = None,
    *,
    bb_low: Optional[float] = None,
    bb_up: Optional[float] = None,
    atr: Optional[float] = None,
) -> Dict[str, Any]:
    """Compute post-split, outlier-trimmed S1/R1/S2/R2/stop_loss directly from recent OHLCV rows."""
    if not sym_rows:
        return {}
    post_split_rows = sym_rows
    for idx_s in range(1, len(sym_rows)):
        cur_c = _safe_price(sym_rows[idx_s - 1].get("close"))
        prev_c = _safe_price(sym_rows[idx_s].get("close"))
        if cur_c and prev_c and prev_c > 0 and ((cur_c / prev_c) < 0.45 or (cur_c / prev_c) > 2.25):
            post_split_rows = sym_rows[:idx_s]
            break

    ref_close = _safe_price(close_hint) or _safe_price(post_split_rows[0].get("close"))
    recent_20 = post_split_rows[:20]

    raw_recent_lows = [float(r["low"]) for r in recent_20 if r.get("low") and float(r["low"]) > 0]
    raw_recent_highs = [float(r["high"]) for r in recent_20 if r.get("high") and float(r["high"]) > 0]
    if ref_close and ref_close > 0:
        recent_lows = [v for v in raw_recent_lows if v >= ref_close * 0.55] or raw_recent_lows
        recent_highs = [v for v in raw_recent_highs if v <= ref_close * 1.45] or raw_recent_highs
        all_lows = [float(r["low"]) for r in post_split_rows if r.get("low") and float(r["low"]) >= ref_close * 0.45]
        all_highs = [float(r["high"]) for r in post_split_rows if r.get("high") and float(r["high"]) <= ref_close * 1.85]
    else:
        recent_lows = raw_recent_lows
        recent_highs = raw_recent_highs
        all_lows = [float(r["low"]) for r in post_split_rows if r.get("low") and float(r["low"]) > 0]
        all_highs = [float(r["high"]) for r in post_split_rows if r.get("high") and float(r["high"]) > 0]

    raw_s1 = _safe_price(min(recent_lows)) if recent_lows else None
    raw_r1 = _safe_price(max(recent_highs)) if recent_highs else None
    raw_s2 = _safe_price(min(all_lows)) if all_lows else None
    raw_r2 = _safe_price(max(all_highs)) if all_highs else None

    s1, r1, s2, r2 = _sanitize_support_resistance_levels(
        ref_close,
        raw_s1,
        raw_r1,
        raw_s2,
        raw_r2,
        bb_low=bb_low,
        bb_up=bb_up,
        atr=atr,
    )
    return {
        "support_1": s1,
        "resistance_1": r1,
        "support_2": s2,
        "resistance_2": r2,
        "stop_loss": _safe_price(s1 * 0.98) if s1 else None,
        "entry_zone": f"{s1} – {_safe_price(s1 * 1.02)}" if s1 else "غير محدد",
        "entry_zone_low": s1,
        "entry_zone_high": _safe_price(s1 * 1.02) if s1 else None,
        "entry_zone_position": (
            "below" if ref_close < s1 else "above" if ref_close > _safe_price(s1 * 1.02) else "inside"
        ) if ref_close and s1 else None,
    }


def _enrich_egx_scan_primary_levels(sb, stocks, indicator_rows):
    """Use the same 20-session OHLCV primary-level method as detailed stock tools.

    A missing or differently dated history must not get relabelled as structure.
    One bounded public-market read for no more than ten selected stocks.
    """
    symbols = list(dict.fromkeys(str(row.get("symbol") or "") for row in stocks))[:10]
    symbols = [symbol for symbol in symbols if symbol]
    if not symbols:
        return
    for row in stocks:
        row["levels_method"] = "indicator_snapshot_estimate"
        row["verdict_scope"] = "scan_momentum_filter"
        row["verdict_note_ar"] = "تقييم فلتر زخم وسيولة المسح، وليس التقييم الفني الشامل للسهم."
        row["investor_identity_verified"] = False
    try:
        history = (sb.from_("stock_prices").select("symbol,date,high,low,close")
                   .eq("exchange", "EGX").in_("symbol", symbols)
                   .order("date", desc=True).limit(len(symbols) * 25).execute()).data or []
    except Exception:
        return
    by_symbol = {}
    for bar in history:
        if isinstance(bar, dict) and bar.get("symbol") in symbols:
            by_symbol.setdefault(bar["symbol"], []).append(bar)
    for row in stocks:
        symbol = row.get("symbol")
        indicator = indicator_rows.get(symbol) or {}
        day = str(row.get("price_date") or row.get("date") or "")[:10]
        quote = _safe_price(row.get("close"))
        bars = sorted(by_symbol.get(symbol, []), key=lambda b: str(b.get("date") or ""), reverse=True)
        bars = [bar for bar in bars if str(bar.get("date") or "")[:10] <= day]
        if not day or not quote or len(bars) < 20 or str(bars[0].get("date") or "")[:10] != day:
            continue
        if not _safe_price(bars[0].get("close")) or abs(float(bars[0]["close"]) - quote) > max(quote * 0.0001, 0.0001):
            continue
        # Dedup dates; 20 completed observations, not repeated same session rows.
        dates = set()
        unique = []
        for bar in bars:
            stamp = str(bar.get("date") or "")[:10]
            if stamp and stamp not in dates:
                dates.add(stamp)
                unique.append(bar)
        if len(unique) < 20:
            continue
        computed = _compute_clean_ohlcv_levels(unique[:20], quote,
            bb_low=_safe_price(indicator.get("bb_lower")), bb_up=_safe_price(indicator.get("bb_upper")),
            atr=_safe_price(indicator.get("atr_14")))
        if not all(computed.get(k) for k in ("support_1", "resistance_1", "stop_loss")):
            continue
        for k in ("support_1", "resistance_1", "stop_loss", "entry_zone", "entry_zone_low",
                  "entry_zone_high", "entry_zone_position"):
            row[k] = computed[k]
        # The scan does not fetch the 120-session secondary-level series. Don't
        # mix unrelated snapshot secondary levels with the new primary method.
        row.pop("support_2", None)
        row.pop("resistance_2", None)
        row["levels_method"] = "ohlcv_structural_20"
        row["levels_date"] = day


def _compute_stock_verdict(
    close: Optional[float],
    change_pct: Optional[float],
    rsi: Optional[float],
    macd_hist: Optional[float] = None,
    ema_50: Optional[float] = None,
    ema_200: Optional[float] = None,
    acc_score: Optional[float] = None,
    dist_score: Optional[float] = None,
) -> str:
    """Compute a trend-, momentum-, and flow-aware technical verdict."""
    if close and (ema_50 or ema_200):
        score = 0.0
        if ema_50:
            score += 1.0 if close > ema_50 else -1.0
        if ema_200:
            score += 1.0 if close > ema_200 else -1.0
        if macd_hist is not None:
            score += 0.5 if macd_hist > 0 else (-0.5 if macd_hist < 0 else 0.0)
        if rsi is not None:
            if 50 <= rsi <= 68:
                score += 0.5
            elif rsi > 75:
                score -= 1.0
            elif rsi < 35:
                score -= 0.5
        if acc_score is not None and acc_score >= 50:
            score += 1.0
        if dist_score is not None and dist_score >= 50:
            score -= 1.0

        if score >= 1.5 and (rsi is None or rsi <= 72):
            if change_pct is not None and change_pct <= -5.0:
                return "🟡 حذر / هبوط يومي حاد رغم الاتجاه العام"
            if change_pct is not None and change_pct <= -3.0:
                return "🟡 إيجابي مشروط / جني أرباح يومي"
            return "🟢 إيجابي / اتجاه صاعد"
        if score <= -1.0 or (rsi is not None and rsi > 78) or (change_pct is not None and change_pct <= -5.0):
            return "🔴 سلبي / ضغط بيعي حاد" if (change_pct is not None and change_pct <= -5.0) else "🔴 سلبي / مخاطرة مرتفعة"
        return "🟡 حيادي للمراقبة"

    if change_pct is not None and change_pct <= -5.0:
        return "🔴 سلبي / ضغط بيعي حاد"
    if change_pct is not None and change_pct > 0 and rsi is not None and 45 <= rsi <= 68:
        return "🟢 إيجابي / فرصة جيدة"
    if (change_pct is not None and change_pct < -2) or (rsi is not None and rsi > 75):
        return "🔴 سلبي / مخاطرة مرتفعة"
    return "🟡 حيادي للمراقبة"


def _normalize_king_ai_score(val: Any) -> Optional[float]:
    """Normalize King AI score onto a unified 0–100 percentage scale (converting 0–1 decimals like 0.71 -> 71.0)."""
    num = _safe_float(val, 4)
    if num is None:
        return None
    if 0.0 < num <= 1.0:
        return round(num * 100.0, 1)
    return round(num, 1)


def _build_fair_value_gap(
    close: float,
    fair_value: float,
    *,
    is_loss_making: bool = False,
) -> Dict[str, Any]:
    """Return exact, unambiguous valuation gap metrics so the LLM never confuses upside_pct with premium_pct."""
    upside = round(((fair_value - close) / close) * 100.0, 2) if close > 0 else 0.0
    price_vs_fv = round(((close - fair_value) / fair_value) * 100.0, 2) if fair_value > 0 else 0.0
    direction = "أعلى من" if fair_value > close else "أقل من" if fair_value < close else "يساوي"
    if is_loss_making:
        gap_ar = (
            f"تقييم دفتري مخفّض لشركة خاسرة ({fair_value:g} — التقييم التحفظي {direction} السعر الحالي، "
            f"الفارق من السعر {upside:+.1f}%؛ لا يُعد هذا وحده دليلاً على رخص السهم)"
        )
    elif upside >= 12.0:
        gap_ar = f"السهم أقل من قيمته العادلة بفرصة صعود +{upside:.1f}%"
    elif upside <= -10.0:
        gap_ar = (
            f"السعر الحالي أعلى من القيمة العادلة بنسبة +{abs(price_vs_fv):.1f}% "
            f"(أي القيمة العادلة أقل من السعر الحالي بنحو {abs(upside):.1f}%)"
        )
    else:
        gap_ar = f"يتداول قريباً من قيمته العادلة (فارق {upside:+.1f}%)"
    return {
        "upside_pct": upside,
        "valuation_upside_pct": upside,
        "price_vs_fv_pct": price_vs_fv,
        "valuation_gap_ar": gap_ar,
        "fair_value_direction_ar": direction,
    }


def _build_graham_gap_ar(close: Optional[float], graham: Optional[float]) -> Optional[str]:
    """Return exact, unambiguous Graham defensive-floor comparison text without LLM mental math."""
    if not close or not graham or close <= 0 or graham <= 0:
        return None
    up = (graham - close) / close * 100.0
    disc = (graham - close) / graham * 100.0
    if up >= 0:
        return f"أرضية جراهام {graham:g} أعلى من السعر الحالي بنسبة +{up:.1f}% (أي السعر أقل منها بخصم {disc:.1f}%)"
    return f"السعر الحالي أعلى من أرضية جراهام {graham:g} بنسبة +{(close - graham) / graham * 100.0:.1f}% (أي جراهام أقل من السعر بنحو {abs(up):.1f}%)"


def _detect_and_adjust_price_split(
    desc_rows: List[Dict[str, Any]],
    ema_50: Optional[float],
    ema_200: Optional[float],
    close: Optional[float],
) -> Tuple[Optional[float], Optional[float], Optional[float], bool]:
    """Detect unadjusted overnight corporate splits (<0.45x) and recompute split-adjusted EMAs."""
    from api.agentic_chat.domain_facts import resolve_effective_emas
    return resolve_effective_emas(desc_rows, ema_50, ema_200, close)


_WYCKOFF_PHASE_AR_MAP: Dict[str, str] = {
    "strong_accumulation": "تجميع فني قوي محتمل",
    "accumulation": "تجميع فني محتمل",
    "weak_accumulation": "تجميع ضعيف",
    "strong_distribution": "تصريف مؤسسي قوي",
    "distribution": "تصريف مؤسسي",
    "weak_distribution": "تصريف ضعيف",
    "neutral": "محايد",
    "markup": "اتجاه صاعد (Markup)",
    "markdown": "اتجاه هابط (Markdown)",
}


def _localize_wyckoff_phase(raw_phase: Any) -> Optional[str]:
    if raw_phase is None:
        return None
    txt = str(raw_phase).strip()
    if not txt:
        return None
    return _WYCKOFF_PHASE_AR_MAP.get(txt.lower(), txt)


def _normalize_split_adjusted_fundamentals(
    fd: Any,
    close_price: Optional[float],
    split_factor: Optional[float] = None,
    *,
    symbol: str = "",
    market: str = "EGX",
) -> Tuple[Dict[str, Any], bool]:
    """Normalize EGP->USD currency on USD-traded EGX symbols and scale pre-split EPS/BVPS cleanly."""
    from api.fair_value_engine import normalize_fundamentals_for_valuation
    return normalize_fundamentals_for_valuation(
        fd,
        close_price,
        symbol=symbol,
        market=market,
        split_factor=split_factor,
    )


def _compute_stock_context_metrics(
    close: Optional[float],
    ema_50: Optional[float],
    ema_200: Optional[float],
    vwap_20: Optional[float],
    support_1: Optional[float],
    resistance_1: Optional[float],
    stop_loss: Optional[float],
    *,
    support_2: Optional[float] = None,
    resistance_2: Optional[float] = None,
    currency: str = "ج.م",
) -> Dict[str, Any]:
    """Pre-compute exact percentage distances, EMA position tags, tactical near-term support/stop, and risk/reward."""
    if not close or close <= 0:
        return {}
    from api.agentic_chat.domain_facts import format_ordered_levels_ar, long_trade_math
    metrics: Dict[str, Any] = {}
    metrics['long_scenarios'] = {'from_close': long_trade_math(close, resistance_1, stop_loss), 'from_support': long_trade_math(support_1, resistance_1, stop_loss)}
    if ema_50 or ema_200:
        metrics["ema_distance_basis_ar"] = (
            "dist_to_ema*_pct = (EMA - السعر) / السعر × 100، وهي مسافة المتوسط من السعر. "
            "price_vs_ema*_pct = (السعر - EMA) / EMA × 100، وهي نسبة موقع السعر من المتوسط."
        )
    if ema_50:
        metrics["above_ema50"] = close >= ema_50
        metrics["dist_to_ema50_pct"] = round(((ema_50 - close) / close) * 100.0, 2)
        metrics["ema50_position_ar"] = f"فوق EMA50 ({ema_50}) ✅" if close >= ema_50 else f"تحت EMA50 ({ema_50}) 🔴"
        pct_vs_e50 = round(((close - ema_50) / ema_50) * 100.0, 2)
        metrics["price_vs_ema50_pct"] = pct_vs_e50
        metrics["ema50_gap_ar"] = (
            f"فوق EMA50 ({ema_50}) بـ +{abs(pct_vs_e50):.2f}% ✅"
            if close >= ema_50
            else f"تحت EMA50 ({ema_50}) بـ -{abs(pct_vs_e50):.2f}% 🔴"
        )
    if ema_200:
        metrics["above_ema200"] = close >= ema_200
        metrics["dist_to_ema200_pct"] = round(((ema_200 - close) / close) * 100.0, 2)
        metrics["ema200_position_ar"] = f"فوق EMA200 ({ema_200}) ✅" if close >= ema_200 else f"تحت EMA200 ({ema_200}) 🔴"
        pct_vs_e200 = round(((close - ema_200) / ema_200) * 100.0, 2)
        metrics["price_vs_ema200_pct"] = pct_vs_e200
        metrics["ema200_gap_ar"] = (
            f"فوق EMA200 ({ema_200}) بـ +{abs(pct_vs_e200):.2f}% ✅"
            if close >= ema_200
            else f"تحت EMA200 ({ema_200}) بـ -{abs(pct_vs_e200):.2f}% 🔴"
        )
    if vwap_20:
        metrics["above_vwap"] = close >= vwap_20
    dist_s1_pct: Optional[float] = None
    if support_1:
        dist_s1_pct = round(((support_1 - close) / close) * 100.0, 2)
        metrics["dist_to_support_pct"] = dist_s1_pct
    dist_sl_pct: Optional[float] = None
    if stop_loss and stop_loss > 0:
        dist_sl_pct = round(((stop_loss - close) / close) * 100.0, 2)
        metrics["dist_to_stop_loss_pct"] = dist_sl_pct
    dist_r1_pct: Optional[float] = None
    if resistance_1:
        dist_r1_pct = round(((resistance_1 - close) / close) * 100.0, 2)
        metrics["dist_to_resistance_pct"] = dist_r1_pct
    if resistance_1 and stop_loss and resistance_1 > close > stop_loss:
        risk = close - stop_loss
        reward = resistance_1 - close
        if risk > 0:
            metrics["risk_reward_from_close"] = round(reward / risk, 2)
    if support_1 and resistance_1 and stop_loss and stop_loss < support_1 < close < resistance_1:
        s_risk = support_1 - stop_loss
        s_reward = resistance_1 - support_1
        if s_risk > 0:
            metrics["risk_reward_from_support"] = round(s_reward / s_risk, 2)

    # When structural support_1 is far below close (> 12%), compute practical near-term tactical support & stop
    if dist_s1_pct is not None and dist_s1_pct < -12.0:
        metrics["support_1_is_distant"] = True
        near_floors = [
            lvl
            for lvl in (vwap_20, ema_50, ema_200)
            if lvl and (close * 0.88) <= lvl <= (close * 0.985)
        ]
        tac_sup = _safe_price(max(near_floors)) if near_floors else _safe_price(close * 0.94)
        tac_stop = _safe_price(tac_sup * 0.975) if tac_sup else _safe_price(close * 0.92)
        if tac_sup and tac_stop:
            metrics["tactical_support"] = tac_sup
            metrics["tactical_stop_loss"] = tac_stop
            metrics["long_scenarios"].update({
                "from_close_practical_stop": long_trade_math(close, resistance_1, tac_stop),
                "from_practical_support": long_trade_math(tac_sup, resistance_1, tac_stop),
            })
            metrics["dist_to_tactical_support_pct"] = round(((tac_sup - close) / close) * 100.0, 2)
            metrics["dist_to_tactical_stop_pct"] = round(((tac_stop - close) / close) * 100.0, 2)
            if resistance_1 and resistance_1 > close > tac_stop:
                t_risk = close - tac_stop
                t_reward = resistance_1 - close
                if t_risk > 0:
                    metrics["tactical_risk_reward"] = round(t_reward / t_risk, 2)
            if resistance_1 and resistance_1 > tac_sup > tac_stop:
                ts_risk = tac_sup - tac_stop
                ts_reward = resistance_1 - tac_sup
                if ts_risk > 0:
                    metrics["tactical_risk_reward_from_support"] = round(ts_reward / ts_risk, 2)

    dist_parts: List[str] = []
    if support_1 and dist_s1_pct is not None:
        dist_parts.append(f"الدعم الأول ({support_1}): {dist_s1_pct:+.2f}%")
    if stop_loss and dist_sl_pct is not None:
        dist_parts.append(f"وقف الخسارة ({stop_loss}): {dist_sl_pct:+.2f}%")
    if metrics.get("tactical_support") and metrics.get("dist_to_tactical_support_pct") is not None:
        dist_parts.append(f"الدعم العملي القريب ({metrics['tactical_support']}): {metrics['dist_to_tactical_support_pct']:+.2f}%")
    if metrics.get("tactical_stop_loss") and metrics.get("dist_to_tactical_stop_pct") is not None:
        dist_parts.append(f"وقف الخسارة العملي ({metrics['tactical_stop_loss']}): {metrics['dist_to_tactical_stop_pct']:+.2f}%")
    if resistance_1 and dist_r1_pct is not None:
        dist_parts.append(f"المقاومة الأولى ({resistance_1}): {dist_r1_pct:+.2f}%")
        if resistance_1 > close:
            r1_gap = round(resistance_1 - close, 4)
            if 0 < r1_gap < 1.0 and currency == "ج.م":
                piasters = round(r1_gap * 100.0, 1)
                piaster_lbl = f"{int(round(piasters))}" if abs(piasters - round(piasters)) < 0.05 else f"{piasters:g}"
                metrics["r1_gap_ar"] = f"+{r1_gap:g} {currency} ({piaster_lbl} قرشاً / {dist_r1_pct:+.2f}%)"
            else:
                metrics["r1_gap_ar"] = f"+{r1_gap:g} {currency} ({dist_r1_pct:+.2f}%)"
    if resistance_1 and resistance_2 and resistance_2 > resistance_1:
        metrics["breakout_next_target"] = resistance_2
        metrics["breakout_plan_ar"] = (
            f"عند اختراق المقاومة الأولى ({resistance_1}) يصبح الهدف الأول التالي هو {resistance_2} "
            f"(لا تجعل {resistance_1} هدفاً بعد اختراقها)"
        )
    if dist_parts:
        metrics["levels_distance_ar"] = " | ".join(dist_parts)

    metrics.update(
        format_ordered_levels_ar(
            close,
            support_1=support_1,
            stop_loss=stop_loss,
            support_2=support_2,
            resistance_1=resistance_1,
            resistance_2=resistance_2,
            ema_50=ema_50,
            ema_200=ema_200,
            tactical_support=metrics.get("tactical_support"),
            tactical_stop_loss=metrics.get("tactical_stop_loss"),
        )
    )

    return metrics


def _summarize_portfolio_trade_events(events: Any) -> Dict[str, Any]:
    """Exact ledger arithmetic; distinguish gross executions from cash settlements."""
    def number(value: Any) -> Optional[Decimal]:
        try:
            n = Decimal(str(value))
            return n if n.is_finite() and abs(n) <= Decimal("1000000000000000") else None
        except (InvalidOperation, TypeError, ValueError):
            return None

    def money(value: Decimal) -> float:
        return float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))

    trades = []
    by_symbol: Dict[str, List[Dict[str, Any]]] = {}
    for event in events or []:
        if not isinstance(event, dict):
            continue
        p = event.get("payload")
        if not isinstance(p, dict):
            continue
        action = {"portfolio_buy": "buy", "portfolio_sell": "sell"}.get(event.get("event_type"))
        symbol = str(p.get("symbol") or "").upper()
        q, price, fees = (number(p.get(k)) for k in ("quantity", "price", "fees"))
        if not action or not symbol or q is None or q <= 0 or price is None or price <= 0:
            continue
        gross = q * price
        valid_fees = fees is not None and fees >= 0 and (action == "buy" or fees <= gross)
        settlement = gross + fees if valid_fees and action == "buy" else (
            gross - fees if valid_fees else None
        )
        row = {
            "symbol": symbol, "action": action, "event_at": event.get("event_at"),
            "quantity": float(q), "execution_price": float(price),
            "gross_execution_value": money(gross),
            "fees": money(fees) if valid_fees else None,
            "net_cash_settlement": money(settlement) if settlement is not None else None,
        }
        # The transaction ledger's entry price is its cost basis per share,
        # commonly inclusive of acquisition fees; never call that gross P/L.
        entry_price = number(p.get("entry_price"))
        if action == "sell" and entry_price is not None and entry_price > 0 and settlement is not None:
            row["net_realized_pnl_from_recorded_cost_basis"] = money(settlement - q * entry_price)
        trades.append(row)
        by_symbol.setdefault(symbol, []).append(row)

    matched = []
    for symbol, rows in by_symbol.items():
        # A single matching buy and sale in the same day permits an exact cash-flow
        # comparison, not a claim about lot basis if there were preexisting shares.
        if len(rows) != 2:
            continue
        buys = [r for r in rows if r["action"] == "buy"]
        sells = [r for r in rows if r["action"] == "sell"]
        if not buys or not sells:
            continue
        buy, sell = buys[0], sells[0]
        if buy["quantity"] != sell["quantity"] or not buy["event_at"] or not sell["event_at"] or buy["event_at"] > sell["event_at"]:
            continue
        gross_gain = number(sell["gross_execution_value"]) - number(buy["gross_execution_value"])
        buy_settle, sell_settle = number(buy["net_cash_settlement"]), number(sell["net_cash_settlement"])
        matched.append({
            "symbol": symbol, "quantity": buy["quantity"],
            "gross_cash_flow_difference_before_fees": money(gross_gain),
            "net_cash_flow_difference_after_fees": money(sell_settle - buy_settle) if buy_settle is not None and sell_settle is not None else None,
            "interpretation_ar": "فرق قيمة عمليتي شراء وبيع متساويتي الكمية، لا إثبات لأساس تكلفة مركز سابق.",
        })
    return {"recorded_trades": trades, "matched_same_day_cash_flows": matched}


def _summarize_breadth(breadth: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Compute advance/decline ratio and a concise market breadth verdict."""
    if not isinstance(breadth, dict):
        return None
    adv = next((breadth[k] for k in ("advancing", "up", "gainers") if breadth.get(k) is not None), None)
    dec = next((breadth[k] for k in ("declining", "down", "losers") if breadth.get(k) is not None), None)
    try:
        adv_n = int(adv) if adv is not None else None
        dec_n = int(dec) if dec is not None else None
    except Exception:
        return None
    if adv_n is None or dec_n is None:
        return None
    ratio = round(adv_n / max(dec_n, 1), 2)
    if ratio >= 1.5:
        verdict = "🟢 اتساع إيجابي (عدد الصاعدة أكبر من الهابطة؛ لا يقيس صافي السيولة)"
    elif ratio <= 0.65:
        verdict = "🔴 ضغط بيعي واسع (تفضيل الحذر)"
    else:
        verdict = "🟡 سوق متوازن / انتقائي"
    return {"advance_decline_ratio": ratio, "breadth_verdict": verdict}


def _enrich_rec_distances(rec_item: Dict[str, Any]) -> None:
    """Attach unrealized PnL %, remaining upside %, and stop distance % when last_close is known."""
    lc = _safe_price(rec_item.get("last_close"))
    ep = _safe_price(rec_item.get("entry_price"))
    tp = _safe_price(rec_item.get("target_price"))
    sl = _safe_price(rec_item.get("stop_loss"))
    if not lc or lc <= 0:
        return
    if ep and ep > 0:
        rec_item["pnl_since_entry_pct"] = round(((lc - ep) / ep) * 100.0, 2)
    if tp and tp > 0:
        rec_item["remaining_upside_pct"] = round(((tp - lc) / lc) * 100.0, 2)
    if sl and sl > 0:
        rec_item["dist_to_stop_pct"] = round(((sl - lc) / lc) * 100.0, 2)


_BANK_INDUSTRY_KEYWORDS = (
    "bank", "banks", "insurance", "credit", "savings", "lending", "broker", "leasing",
    "بنك", "بنوك", "مصرف", "مصارف", "تأمين", "تامين",
)
_NON_BANK_EXCLUSIONS = (
    "real estate", "reit", "homebuilding", "property", "construction",
    "technology", "software", "payment", "fintech", "electronic", "telecom",
    "عقار", "تطوير عقاري", "تكنولوجيا", "مدفوعات", "برمجيات",
)


def _is_financial_sector(sector: Any, industry: Any, name: Any = None) -> bool:
    sec_ind = f"{sector or ''} {industry or ''}".lower()
    full_blob = f"{sec_ind} {name or ''}".lower()
    if any(ex in full_blob for ex in _NON_BANK_EXCLUSIONS):
        return False
    if any(kw in sec_ind for kw in _BANK_INDUSTRY_KEYWORDS):
        return True
    # Name-based fallback only if industry is absent (e.g. 'Commercial International Bank', 'Al Rajhi Bank')
    if not industry and any(kw in full_blob for kw in ("bank", "مصرف", "بنك", "تأمين", "insurance")):
        return True
    return False


def _is_tech_growth_sector(sector: Any, industry: Any) -> bool:
    """Detect technology / fintech / telecom / digital-payment companies where asset-light growth multiples apply."""
    blob = f"{sector or ''} {industry or ''}".lower()
    return any(
        kw in blob
        for kw in (
            "technology",
            "software",
            "fintech",
            "payment",
            "telecom",
            "electronic",
            "digital",
            "تكنولوجيا",
            "مدفوعات",
            "اتصالات",
        )
    )


def _build_fundamental_diagnosis(
    metrics: Dict[str, Any],
    *,
    close_price: Optional[float] = None,
    name: Optional[str] = None,
    valuation_unverified: bool = False,
) -> Optional[Dict[str, Any]]:
    """
    Build a deterministic, sector-aware institutional fundamental diagnosis in plain Arabic
    so ARTORO gives users a crystal-clear bottom-line answer: is this stock financially good or bad, and WHY?
    """
    pe = None if valuation_unverified else metrics.get("pe_ratio")
    forward_pe = None if valuation_unverified else metrics.get("forward_pe")
    pb = None if valuation_unverified else metrics.get("pb_ratio")
    if valuation_unverified:
        close_price = None
    ev_ebitda = metrics.get("ev_ebitda")
    eps = metrics.get("eps")
    bvps = metrics.get("book_value_per_share")
    roe = metrics.get("roe_pct")
    roa = metrics.get("roa_pct")
    roic = metrics.get("roic_pct")
    nm = metrics.get("net_margin_pct")
    om = metrics.get("operating_margin_pct")
    rev = metrics.get("revenue")
    ni = metrics.get("net_income")
    fcf = metrics.get("free_cash_flow")
    cash = metrics.get("total_cash")
    debt = metrics.get("total_debt")
    de = metrics.get("debt_to_equity")
    cr = metrics.get("current_ratio")
    dy = None if valuation_unverified else metrics.get("dividend_yield_pct")
    payout = metrics.get("payout_ratio_pct")
    f_score = metrics.get("piotroski_score")
    z_score = metrics.get("altman_z_score")
    score = metrics.get("fund_score")

    core_present = sum(
        1 for v in (pe, pb, eps, bvps, roe, roa, nm, ni, de, cr, fcf, dy) if v is not None
    )
    if core_present < 2:
        return None

    is_bank = _is_financial_sector(metrics.get("sector"), metrics.get("industry"), name)
    is_tech = _is_tech_growth_sector(metrics.get("sector"), metrics.get("industry"))
    loss_making = (eps is not None and eps < 0) or (ni is not None and ni < 0)
    from api.agentic_chat.domain_facts import profitability_basis
    basis = profitability_basis(ni, rev, eps, nm)
    if basis['conflicts']:
        return {'verdict_ar': 'بيانات ربحية غير متسقة — التقييم المالي غير محسوم', 'profitability': basis['note_ar'], 'profitability_basis': basis, 'strengths': [], 'weaknesses': [basis['note_ar']], 'suitable_for': 'تحقق من فترات القوائم ومصدرها قبل اتخاذ قرار'}

    strengths: List[str] = []
    weaknesses: List[str] = []

    # 1. Valuation Pillar
    graham_upside: Optional[float] = None
    if close_price and close_price > 0 and eps and eps > 0 and bvps and bvps > 0:
        graham_v = (22.5 * eps * bvps) ** 0.5
        if graham_v > 0:
            graham_upside = round(((graham_v - close_price) / close_price) * 100.0, 1)

    if loss_making:
        valuation_label = "شركة خاسرة حالياً (بدون مكرر ربحية موجب)"
        weaknesses.append("الشركة تحقق خسائر صافية حالياً (ربحية السهم سالبة)")
    elif pe is not None and pe > 0:
        if pe <= 9.5:
            valuation_label = "رخيص وجذاب سعرياً"
            strengths.append(f"مكرر ربحية منخفض وجذاب (P/E = {pe:.2f}x)")
        elif pe <= 15.5:
            valuation_label = "تسعير عادل ومنطقي"
            strengths.append(f"مكرر ربحية متوازن ومنطقي (P/E = {pe:.2f}x)")
        elif pe <= 24.0:
            valuation_label = "مرتفع نسبياً (يسعّر توقعات نمو)"
            weaknesses.append(f"مكرر الربحية مرتفع نسبياً (P/E = {pe:.2f}x) — يحتاج نمو أرباح لتبريره")
        else:
            valuation_label = "غالي / متضخم سعرياً"
            weaknesses.append(f"السهم مسعّر بمكرر ربحية مرتفع جداً (P/E = {pe:.2f}x)")
    elif pb is not None and pb > 0:
        if pb <= 1.1:
            valuation_label = "يتداول قرب أو أقل من القيمة الدفترية"
            strengths.append(f"مضاعف قيمة دفترية منخفض (P/B = {pb:.2f}x)")
        elif pb <= 2.5:
            valuation_label = "تسعير دفتري متوازن"
        else:
            valuation_label = "مرتفع مقارنة بالقيمة الدفترية"
            weaknesses.append(f"مضاعف القيمة الدفترية مرتفع (P/B = {pb:.2f}x)")
    else:
        valuation_label = "أساس التقييم غير متحقق" if valuation_unverified else "بيانات التقييم محدودة"

    if pb is not None and pb > 0 and not loss_making:
        if pb <= 1.25 and (roe is None or roe >= 12):
            if not any("P/B" in s for s in strengths):
                strengths.append(f"سعر قريب من القيمة الدفترية (P/B = {pb:.2f}x)")
        elif pb >= 4.0 and (roe is None or roe < 25):
            if not any("P/B" in w for w in weaknesses):
                weaknesses.append(f"مضاعف القيمة الدفترية مرتفع ({pb:.2f}x)")

    has_attractive_forward_pe = (
        forward_pe is not None
        and 0 < forward_pe <= 12.0
        and pe is not None
        and pe > 15.5
    )
    if has_attractive_forward_pe and not loss_making:
        strengths.append(
            f"المكرر المستقبلي جذاب (Forward P/E = {forward_pe:.2f}x) — السوق يسعّر تحسناً قوياً في الأرباح القادمة"
        )

    if graham_upside is not None and graham_upside >= 15 and not loss_making:
        strengths.append(f"يتداول بخصم عن قيمة جراهام الدفاعية (فجوة صعود نظرية +{graham_upside:.0f}%)")
    elif (
        graham_upside is not None
        and graham_upside <= -30
        and not loss_making
        and not is_bank
        and not is_tech
        and not has_attractive_forward_pe
    ):
        weaknesses.append(f"السعر السوقي أعلى من قيمة جراهام الدفاعية بنحو {abs(graham_upside):.0f}%")

    # 2. Profitability Pillar
    if loss_making:
        profitability_label = "خسائر صافية (ربحية سلبية)"
    elif roe is not None:
        if roe >= 20.0:
            profitability_label = "ربحية ممتازة جداً"
            strengths.append(f"عائد قوي جداً على حقوق المساهمين (ROE = {roe:.1f}%)")
        elif roe >= 12.0:
            profitability_label = "ربحية جيدة وصحية"
            strengths.append(f"عائد جيد على حقوق المساهمين (ROE = {roe:.1f}%)")
        elif roe >= 5.0:
            profitability_label = "ربحية متواضعة"
            weaknesses.append(f"العائد على حقوق المساهمين متواضع (ROE = {roe:.1f}%)")
        else:
            profitability_label = "ربحية ضعيفة جداً"
            weaknesses.append(f"العائد على حقوق المساهمين ضعيف جداً (ROE = {roe:.1f}%)")
    elif nm is not None:
        profitability_label = "ربحية جيدة" if nm >= 10 else ("ربحية ضيقة" if nm > 0 else "خسائر صافية")
    else:
        profitability_label = "غير مكتملة"

    if is_bank and roa is not None:
        if roa >= 1.5:
            strengths.append(f"كفاءة أصول ممتازة للقطاع المصرفي (ROA = {roa:.2f}%)")
        elif roa < 0.7:
            weaknesses.append(f"عائد على الأصول منخفض نسبياً للبنوك (ROA = {roa:.2f}%)")
    elif not is_bank and nm is not None and not loss_making:
        if nm >= 18.0:
            strengths.append(f"هامش ربح صافي قوي ({nm:.1f}%)")
        elif 0 < nm < 4.0:
            weaknesses.append(f"هامش ربح صافي ضيق جداً ({nm:.1f}%) — حساس لأي ارتفاع في التكاليف")

    # 3. Financial Health & Balance Sheet Safety Pillar (Bank-Aware!)
    high_solvency_risk = False
    if is_bank:
        health_label = "مؤسسة مالية/بنك (ودائع العملاء التزامات طبيعية — يُقيّم بـ ROE وROA وP/B وليس D/E أو السيولة الصناعية)"
    else:
        if de is not None and de <= 0.45 and (cr is None or cr >= 1.2):
            health_label = "ميزانية صلبة وآمنة (ديون منخفضة)"
            strengths.append(f"مديونية منخفضة وآمنة (الديون/حقوق الملكية = {de:.2f}x)")
        elif de is not None and de > 1.8:
            health_label = "مديونية مرتفعة (مخاطرة تمويل وفوائد)"
            high_solvency_risk = True
            weaknesses.append(f"مديونية عالية مقارنة بحقوق الملكية (D/E = {de:.2f}x)")
        elif cr is not None and cr < 1.0:
            health_label = "ضغط سيولة قصيرة الأجل"
            high_solvency_risk = True
            weaknesses.append(f"نسبة التداول أقل من 1 ({cr:.2f}x) — الالتزامات القصيرة تفوق الأصول المتداولة")
        elif de is not None or cr is not None:
            health_label = "ملاءة مالية متوازنة"
        else:
            health_label = "بيانات المديونية محدودة"

        if cash is not None and debt is not None and cash > debt and cash > 0:
            strengths.append("مركز نقدي صافي إيجابي (الكاش يغطي إجمالي الديون بالكامل)")
        if z_score is not None and z_score < 1.8:
            high_solvency_risk = True
            weaknesses.append(f"مؤشر ألتمان للأمان المالي منخفض (Altman Z = {z_score:.2f} — منطقة حذر)")
        if f_score is not None:
            if f_score >= 7:
                strengths.append(f"جودة مالية ومحاسبية قوية (Piotroski F-Score = {int(f_score)}/9)")
            elif f_score <= 3:
                weaknesses.append(f"ضعف في مؤشر الجودة المالية (Piotroski F-Score = {int(f_score)}/9)")

    # 4. Cash Flow Quality & Dividends Pillar
    cash_quality_label = "غير متاح"
    neg_fcf_vs_profit = False
    _loss_flag_cf = bool((eps is not None and eps <= 0) or (ni is not None and ni < 0) or (roe is not None and roe < 0))
    if not is_bank and fcf is not None:
        if not _loss_flag_cf and ni is not None and ni > 0:
            if fcf >= 0.7 * ni:
                cash_quality_label = "أرباح نقدية حقيقية (التدفق النقدي الحر يغطي صافي الربح)"
                strengths.append("أرباح عالية الجودة مدعومة بتدفق نقدي حر موجب وقوي (كاش فعلي)")
            elif fcf > 0:
                cash_quality_label = "تدفق نقدي حر موجب لكنه أقل من الربح المحاسبي"
            else:
                cash_quality_label = "تحذير جودة أرباح: الربح المحاسبي موجب لكن التدفق النقدي الحر سالب"
                neg_fcf_vs_profit = True
                weaknesses.append("التدفق النقدي الحر سالب رغم تسجيل أرباح محاسبية (يستحق الانتباه لتحصيل الكاش أو النفقات الرأسمالية)")
        elif fcf > 0:
            cash_quality_label = "تدفق نقدي حر موجب"
        else:
            cash_quality_label = "تدفق نقدي حر سالب بالتوازي مع الخسائر" if _loss_flag_cf else "تدفق نقدي حر سالب"

    if dy is not None and dy >= 4.0:
        strengths.append(f"توزيعات نقدية مجزية (عائد توزيع {dy:.1f}%)")
    if payout is not None and payout > 100.0 and dy is not None and dy > 0:
        weaknesses.append(f"نسبة توزيع الأرباح تتجاوز 100% ({payout:.0f}%) — استدامة الكوبون تحتاج متابعة")

    # 5. Value Trap Detection
    value_trap_warning: Optional[str] = None
    if (
        not is_bank
        and pe is not None
        and 0 < pe <= 10.5
        and (
            (neg_fcf_vs_profit and (de is not None and de > 1.2))
            or high_solvency_risk
            or (f_score is not None and f_score <= 3)
        )
    ):
        value_trap_warning = (
            "تنبيه فخ قيمة محتمل (Value Trap): السهم يبدو رخيصاً بمكرر الربحية، لكن هناك ضغط في الديون/السيولة أو جودة التدفق النقدي."
        )

    # 6. Bottom-Line Verdict & Investor Fit
    eff_score = float(score) if score is not None else None
    is_expensive = pe is not None and pe > 22.0
    is_growth_priced = pe is not None and 16.0 < pe <= 22.0
    is_cheap_or_fair = pe is not None and 0 < pe <= 16.0

    if loss_making:
        verdict_ar = "🔴 سلبي مالياً — الشركة تحقق خسائر حالياً (مخاطرة أساسية مرتفعة)"
        suitable_for = "غير مناسب للاستثمار الأساسي المحافظ حالياً (يصلح للمراقبة حتى التحول للربحية أو للمضاربة بوقف صارم فقط)"
    elif high_solvency_risk and (eff_score is None or eff_score < 55):
        verdict_ar = "🔴 ضعيف مالياً — ضغط ديون/سيولة مرتفع يرفع المخاطرة"
        suitable_for = "مخاطرة مالية مرتفعة — يحتاج حذراً شديداً ولا يناسب المستثمر المحافظ"
    elif value_trap_warning:
        verdict_ar = "🟠 حذر (فخ قيمة محتمل) — السعر يبدو رخيصاً لكن الأساسيات فيها مخاطر"
        suitable_for = "للمراقبة فقط حتى يتحسن التدفق النقدي أو تنخفض المديونية"
    elif (eff_score is not None and eff_score >= 75) and not is_expensive and not is_growth_priced:
        verdict_ar = ("شركة قوية وفق بياناتها المالية المتاحة؛ أساس التقييم السعري غير متحقق"
                      if valuation_unverified else "🟢 ممتاز مالياً — شركة قوية وسعرها جذاب/عادل")
        suitable_for = (
            "مناسب للاستثمار المتوسط والطويل (قيمة + توزيعات نقدية)"
            if (dy is not None and dy >= 3.5)
            else ("متابعة جودة البيانات المالية وأساس التقييم" if valuation_unverified
                  else "مناسب للاستثمار المتوسط والطويل (جودة مالية عالية وتقييم منطقي)")
        )
    elif (eff_score is not None and eff_score >= 65) or (roe is not None and roe >= 15 and not high_solvency_risk):
        if is_expensive:
            verdict_ar = "🟡 شركة قوية مالياً — لكن سعر السهم الحالي مرتفع جداً"
            suitable_for = "شركة عالية الجودة؛ الأفضل انتظار تصحيح سعري أو دخول تدريجي بدل المطاردة"
        elif is_growth_priced:
            verdict_ar = "🟢 شركة قوية مالياً — مسعّرة كسهم نمو (تقييم متوسط إلى مرتفع نسبياً)"
            suitable_for = "مناسب لمستثمر النمو على المدى المتوسط مع مراقبة استمرار نمو الأرباح"
        else:
            verdict_ar = "🟢 جيد إلى قوي مالياً — أساسيات صحية ومتوازنة"
            suitable_for = (
                "مناسب للاستثمار المتوازن وتوزيعات الدخل"
                if (dy is not None and dy >= 3.0)
                else "مناسب للاستثمار المتوسط مع متابعة نتائج الأعمال الدورية"
            )
    elif (eff_score is not None and eff_score >= 45) or is_cheap_or_fair:
        verdict_ar = "🟡 متوسط مالياً — يجمع بين نقاط إيجابية وملاحظات تحتاج متابعة"
        suitable_for = "يحتاج انتقائية ومراقبة للنتائج القادمة (لا تضع فيه وزناً كبيراً من المحفظة)"
    else:
        verdict_ar = "🟠 ضعيف مالياً — ربحية متواضعة أو تقييم غير جذاب"
        suitable_for = "أقل جاذبية استثمارياً مقارنة ببدائل أقوى في نفس السوق"

    diag: Dict[str, Any] = {
        "verdict_ar": verdict_ar,
        "is_financial_institution": is_bank,
        "valuation": valuation_label,
        "profitability": profitability_label,
        "financial_health": health_label,
        "cash_quality": cash_quality_label,
        "strengths": strengths[:7],
        "weaknesses": weaknesses[:5],
        "suitable_for": suitable_for,
    }
    if value_trap_warning:
        diag["value_trap_warning"] = value_trap_warning
    if graham_upside is not None:
        diag["graham_upside_pct"] = graham_upside
    return diag


def _extract_rich_fundamentals(
    fd: Any,
    fund_score: Any = None,
    *,
    close_price: Optional[float] = None,
    name: Optional[str] = None,
    trade_currency: Optional[str] = None,
    split_factor: Optional[float] = None,
    symbol: str = "",
    market: str = "EGX",
    quote_date: Optional[str] = None,
) -> Dict[str, Any]:
    """Extract normalized financial & fundamental ratios (camelCase + snake_case) plus deterministic diagnosis."""
    if not isinstance(fd, dict):
        fd = {}
    eff_sym = str(symbol or fd.get("symbol") or "").strip().upper()
    raw_fd = dict(fd)
    raw_fin_curr = str(fd.get("financialCurrency") or fd.get("currency") or "").strip().upper()
    fd, fund_split_adjusted = _normalize_split_adjusted_fundamentals(
        fd,
        close_price,
        split_factor=split_factor,
        symbol=eff_sym,
        market=market,
    )
    pick = lambda *ks: next((fd.get(k) for k in ks if fd.get(k) is not None and fd.get(k) != ""), None)
    raw = {
        "pe_ratio": _safe_float(pick("peRatio", "pe_ratio", "trailing_pe")),
        "forward_pe": _safe_float(pick("forwardPe", "forward_pe")),
        "pb_ratio": _safe_float(pick("pbRatio", "pb_ratio")),
        "ps_ratio": _safe_float(pick("priceToSales", "ps_ratio")),
        "ev_ebitda": _safe_float(pick("evToEbitda", "ev_ebitda")),
        "eps": _safe_float(pick("eps", "trailing_eps"), 4),
        "book_value_per_share": _safe_float(pick("bookValuePerShare", "book_value_per_share", "bvps")),
        "roe_pct": _safe_float(pick("roe", "return_on_equity")),
        "roa_pct": _safe_float(pick("roa", "return_on_assets")),
        "roic_pct": _safe_float(pick("roic")),
        "dividend_yield_pct": _safe_float(pick("dividendYield", "dividend_yield")),
        "dividend_per_share": _safe_float(pick("dividendPerShare", "dividend_per_share"), 4),
        "payout_ratio_pct": _safe_float(pick("payoutRatio", "payout_ratio")),
        "market_cap": _safe_float(pick("marketCap", "market_cap"), 2),
        "revenue": _safe_float(pick("revenue", "total_revenue"), 2),
        "net_income": _safe_float(pick("netIncome", "net_income"), 2),
        "ebitda": _safe_float(pick("ebitda"), 2),
        "free_cash_flow": _safe_float(pick("freeCashFlow", "free_cash_flow"), 2),
        "gross_margin_pct": _safe_float(pick("grossMargin", "gross_margin")),
        "operating_margin_pct": _safe_float(pick("operatingMargin", "operating_margin")),
        "net_margin_pct": _safe_float(pick("netMargin", "net_margin", "profit_margin")),
        "total_cash": _safe_float(pick("totalCash", "total_cash"), 2),
        "total_debt": _safe_float(pick("totalDebt", "total_debt"), 2),
        "debt_to_equity": _safe_float(pick("debtToEquity", "debt_to_equity")),
        "current_ratio": _safe_float(pick("currentRatio", "current_ratio")),
        "piotroski_score": _safe_float(pick("piotroskiFScore"), 0),
        "altman_z_score": _safe_float(pick("altmanZScore")),
        "ex_dividend_date": pick("exDividendDate", "ex_dividend_date"),
        "earnings_date": pick("earningsDate", "earnings_date"),
        "sector": pick("sector"),
        "industry": pick("industry"),
        "fund_score": _safe_float(fund_score),
    }
    clean = {k: v for k, v in raw.items() if v is not None}
    if not clean:
        return {}
    from api.agentic_chat.domain_facts import profitability_basis
    clean["profitability_basis"] = profitability_basis(
        clean.get("net_income"), clean.get("revenue"),
        clean.get("eps"), clean.get("net_margin_pct"),
    )
    from api.agentic_chat.valuation_provenance import valuation_snapshot
    snapshot = valuation_snapshot(raw_fd, fd, close_price, trade_currency, quote_date, fund_split_adjusted)
    clean["valuation_snapshot"] = snapshot
    eps_chk = clean.get("eps")
    ni_chk = clean.get("net_income")
    roe_chk = clean.get("roe_pct")
    if (
        (isinstance(eps_chk, (int, float)) and eps_chk <= 0)
        or (isinstance(ni_chk, (int, float)) and ni_chk < 0)
        or (isinstance(roe_chk, (int, float)) and roe_chk < 0)
    ):
        clean.pop("pe_ratio", None)
    roe_v = clean.get("roe_pct")
    pe_v = clean.get("pe_ratio")
    pb_v = clean.get("pb_ratio")
    if (
        isinstance(roe_v, (int, float))
        and isinstance(pe_v, (int, float))
        and isinstance(pb_v, (int, float))
        and roe_v > 0
        and pe_v > 0
        and pb_v > 0
    ):
        implied_roe_end = round((float(pb_v) / float(pe_v)) * 100.0, 1)
        if abs(float(roe_v) - implied_roe_end) >= 4.0:
            clean["roe_basis_note_ar"] = (
                f"ROE المعلن ({float(roe_v):.1f}%) يختلف عن النسبة الضمنية P/B ÷ P/E (~{implied_roe_end:.1f}%). "
                "قد تختلف الفترات أو أسس الحساب، ولا يمكن تحديد السبب من هذه البيانات وحدها."
            )
    if trade_currency == "$" and raw_fin_curr == "EGP":
        clean["financials_currency"] = "ج.م"
        if fd.get("fx_adjusted_from_egp"):
            clean["financials_currency_note_ar"] = (
                "تنبيه عملة القوائم: سعر السهم وربحية السهم (EPS) والقيمة الدفترية للسهم محوّلة بالدولار ($)، "
                "بينما إجماليات القوائم المالية (الإيرادات وصافي الربح والتدفق النقدي والديون) مسجلة بالجنيه المصري (ج.م) — اكتب الإجماليات بـ ج.م."
            )
        else:
            clean["financials_currency_note_ar"] = (
                "تنبيه عملة القوائم: سعر تداول السهم بالدولار ($) لكن أرقام القوائم المالية والتدفق النقدي "
                "والكوبون المسجل بالجنيه المصري (ج.م) — اكتبها بـ ج.م ولا تضع علامة $ بجانبها."
            )
    pe_chk = clean.get("pe_ratio")
    pb_chk = clean.get("pb_ratio")
    if (isinstance(pe_chk, (int, float)) and 0 < float(pe_chk) < 0.5) or (
        isinstance(pb_chk, (int, float)) and 0 < float(pb_chk) < 0.05
    ):
        clean["ratio_anomaly_note_ar"] = (
            "تنبيه جودة بيانات: مكرر الربحية أو السعر للقيمة الدفترية منخفض بشكل غير معتاد "
            "وقد يعكس اختلاف وحدة الأسهم أو قوائم قديمة — لا يُعتمد وحده كإشارة رخص."
        )
    if fund_split_adjusted:
        clean["fundamentals_split_adjusted"] = True
    # Ratio provenance + calculation-basis verification: record which source
    # field each headline ratio came from, and cross-check price-based
    # ratios against close / per-share inputs when available.
    from api.agentic_chat.valuation_provenance import RATIO_SOURCE_FIELDS
    ratio_sources = {}
    for ratio_key, candidates in RATIO_SOURCE_FIELDS.items():
        if ratio_key not in clean:
            continue
        for cand in candidates:
            if fd.get(cand) is not None and fd.get(cand) != "":
                ratio_sources[ratio_key] = cand
                break
    if ratio_sources:
        clean["ratio_sources"] = ratio_sources
    basis_notes = []
    if close_price and float(close_price) > 0:
        eps_v = clean.get("eps")
        if isinstance(eps_v, (int, float)) and eps_v > 0 and isinstance(clean.get("pe_ratio"), (int, float)):
            implied_pe = float(close_price) / float(eps_v)
            if implied_pe > 0 and abs(float(clean["pe_ratio"]) - implied_pe) / implied_pe > 0.25:
                basis_notes.append(
                    f"P/E المعلن ({float(clean['pe_ratio']):.1f}) لا يطابق السعر/EPS "
                    f"(~{implied_pe:.1f})؛ قد يكون محسوبًا على أرباح فترة مختلفة أو سعر أقدم."
                )
        bvps_v = clean.get("book_value_per_share")
        if isinstance(bvps_v, (int, float)) and bvps_v > 0 and isinstance(clean.get("pb_ratio"), (int, float)):
            implied_pb = float(close_price) / float(bvps_v)
            if implied_pb > 0 and abs(float(clean["pb_ratio"]) - implied_pb) / implied_pb > 0.25:
                basis_notes.append(
                    f"P/B المعلن ({float(clean['pb_ratio']):.2f}) لا يطابق السعر/القيمة الدفترية "
                    f"(~{implied_pb:.2f})؛ قد يكون محسوبًا على قيمة دفترية لفترة مختلفة."
                )
        dps_v = clean.get("dividend_per_share")
        if isinstance(dps_v, (int, float)) and dps_v >= 0 and isinstance(clean.get("dividend_yield_pct"), (int, float)):
            implied_dy = float(dps_v) / float(close_price) * 100.0
            if abs(float(clean["dividend_yield_pct"]) - implied_dy) > max(1.5, implied_dy * 0.35):
                basis_notes.append(
                    f"عائد التوزيع المعلن ({float(clean['dividend_yield_pct']):.1f}%) لا يطابق "
                    f"التوزيع للسهم/السعر (~{implied_dy:.1f}%)."
                )
    nm_v = clean.get("net_margin_pct")
    rev_v = clean.get("revenue")
    ni_v = clean.get("net_income")
    if (
        isinstance(nm_v, (int, float))
        and isinstance(rev_v, (int, float)) and float(rev_v) > 0
        and isinstance(ni_v, (int, float))
    ):
        implied_nm = float(ni_v) / float(rev_v) * 100.0
        if abs(float(nm_v) - implied_nm) > max(3.0, abs(float(nm_v)) * 0.15):
            clean["margin_basis_note_ar"] = (
                f"هامش صافي الربح المعلن ({float(nm_v):.1f}%) لا يطابق صافي الربح/الإيرادات "
                f"(~{implied_nm:.1f}%)؛ قد تختلف فترات الحقول أو أسس حسابها، "
                "فاذكر الرقمين كاختلاف فترة محتمل لا كخطأ مؤكد في البيانات."
            )
            basis_notes.append(clean["margin_basis_note_ar"])
    if basis_notes:
        clean["ratio_basis_notes_ar"] = basis_notes
    diag = _build_fundamental_diagnosis(
        clean, close_price=close_price, name=name or pick("name", "name_ar"),
        valuation_unverified=snapshot["status"] in ("mismatch", "currency_mismatch", "unverified"),
    )
    if diag:
        clean["fundamental_diagnosis"] = diag
    return clean


def _resolve_cached_sector_multiples(symbol: str, market: str = "EGX") -> Tuple[Optional[float], Optional[float]]:
    """Lookup live sector median (P/E, P/B) from shared `/fair-value` RAM cache so Chat & Page match 100%."""
    sym_u = str(symbol or "").strip().upper()
    if not sym_u:
        return None, None
    mkt_u = str(market or "EGX").strip().upper()
    norm_mkt = (
        "tasi" if mkt_u in ("TADAWUL", "TASI", "SA", "SAUDI")
        else ("qatar" if mkt_u in ("QSE", "QATAR", "QE")
        else ("uae" if mkt_u in ("DFM", "ADX", "UAE") else "egx"))
    )
    try:
        from api.routers.offload_public import _FAIR_VALUE_CACHE, _get_fair_value
        found, cached_rep = _FAIR_VALUE_CACHE.get(norm_mkt)
        if not found:
            sb_chk = _get_sb() if norm_mkt == "egx" else _get_sb_for_market(mkt_u)
            sb_url = getattr(sb_chk, "supabase_url", None)
            if sb_chk is None or not isinstance(sb_url, str) or not sb_url.startswith("http"):
                return None, None
            cached_rep = _get_fair_value(norm_mkt)
        for st_row in ((cached_rep or {}).get("stocks") or []):
            if str(st_row.get("symbol") or "").upper() == sym_u:
                return _safe_float(st_row.get("sectorMedianPe")), _safe_float(st_row.get("sectorMedianPb"))
    except Exception:
        pass
    return None, None


def _compute_fundamental_fair_value(
    close: float,
    vwap: Optional[float],
    ema: Optional[float],
    fd: Optional[Dict[str, Any]],
    market: str = "EGX",
    split_factor: Optional[float] = None,
    *,
    symbol: str = "",
    ema_200: Optional[float] = None,
    sector_median_pe: Optional[float] = None,
    sector_median_pb: Optional[float] = None,
) -> Tuple[float, str, Dict[str, Any]]:
    """
    Single-source Fair Value delegating directly to `api.fair_value_engine.compute_unified_fair_value`
    so AI Chat (`get_fair_value` & `get_stock`) matches `/fair-value` to the exact penny.
    """
    from api.fair_value_engine import compute_unified_fair_value

    eff_sym = str(symbol or (fd.get("symbol") if isinstance(fd, dict) else "") or "").strip().upper()
    if (sector_median_pe is None or sector_median_pb is None) and eff_sym:
        c_pe, c_pb = _resolve_cached_sector_multiples(eff_sym, market)
        if sector_median_pe is None and c_pe is not None:
            sector_median_pe = c_pe
        if sector_median_pb is None and c_pb is not None:
            sector_median_pb = c_pb

    res = compute_unified_fair_value(
        symbol=eff_sym,
        close=close,
        fund_data=fd if isinstance(fd, dict) else None,
        ind={
            "ema_200": ema_200 if ema_200 is not None else ema,
            "ema_50": ema,
            "vwap_20": vwap,
        },
        sector_median_pe=sector_median_pe,
        sector_median_pb=sector_median_pb,
        market=market,
        split_factor=split_factor,
    )

    extra: Dict[str, Any] = {
        "valuation_quality": res["valuation_quality"],
        "fundamentals_updated_at": res.get("fundamentals_updated_at"),
        "fundamentals_source": res.get("fundamentals_source"),
        "sector_median_pe": res.get("sectorMedianPe"),
        "sector_median_pb": res.get("sectorMedianPb"),
        "valuation_eps": res.get("valuation_eps"),
    }
    if res.get("isLossMaking"):
        extra["is_loss_making"] = True
    if res.get("lossMakingDiscountApplied"):
        extra["loss_making_discount_applied"] = True
    if res.get("peRatio") is not None:
        extra["pe_ratio"] = res["peRatio"]
    if isinstance(fd, dict):
        vendor_pe = _safe_float(fd.get("peRatio", fd.get("pe_ratio")))
        if vendor_pe is not None:
            extra["pe_ratio_reported"] = vendor_pe
    if res.get("forwardPe") is not None:
        extra["forward_pe"] = res["forwardPe"]
    if res.get("pbRatio") is not None:
        extra["pb_ratio"] = res["pbRatio"]
    if res.get("eps") is not None:
        extra["eps"] = res["eps"]
    if res.get("bvps") is not None:
        extra["book_value_per_share"] = res["bvps"]
    if res.get("roe") is not None:
        extra["roe_pct"] = res["roe"]
    if res.get("dividendYield") is not None:
        extra["dividend_yield_pct"] = res["dividendYield"]
    if res.get("sectorAr"):
        extra["sector"] = res["sectorAr"]
    if res.get("peFairValue") is not None:
        extra["pe_fair_value"] = res["peFairValue"]
    if res.get("pbFairValue") is not None:
        extra["pb_fair_value"] = res["pbFairValue"]
    if res.get("grahamValue") is not None:
        extra["graham_value"] = res["grahamValue"]
    elif res.get("classicGrahamValue") is not None:
        extra["graham_value"] = res["classicGrahamValue"]
    if res.get("classicGrahamValue") is not None:
        extra["classic_graham_value"] = res["classicGrahamValue"]
    trailing_eps = _safe_float(fd.get("eps", fd.get("trailing_eps")), 6) if isinstance(fd, dict) else None
    trailing_bvps = _safe_float(res.get("bvps"), 6)
    if trailing_eps and trailing_eps > 0 and trailing_bvps and trailing_bvps > 0 and not split_factor:
        extra["trailing_graham_value"] = round(math.sqrt(22.5 * trailing_eps * trailing_bvps), 2)
    if res.get("formulaSubstitutionAr"):
        extra["formula_substitution_ar"] = res["formulaSubstitutionAr"]
    return float(res["fairValue"]), str(res["modelLabelAr"]), extra


_CATALOG_CACHE: Dict[str, Tuple[float, List[Dict[str, str]]]] = {}
_CATALOG_CACHE_LOCK = threading.Lock()
_CATALOG_TTL_SECONDS = 3600.0


def _get_market_stocks_catalog(exchange: str = "EGX") -> List[Dict[str, str]]:
    """Hourly RAM-cached catalog of active stocks (symbol, name, name_ar) from Supabase."""
    raw_exch = str(exchange or "EGX").strip().upper()
    exch = "UAE" if raw_exch == "UAE" else _normalize_market_code(raw_exch)
    now = time.time()
    with _CATALOG_CACHE_LOCK:
        hit = _CATALOG_CACHE.get(exch)
        if hit and (now - hit[0]) < _CATALOG_TTL_SECONDS:
            return hit[1]
    sb = _get_sb() if exch == "EGX" else _get_sb_for_market("DFM" if exch == "UAE" else exch)
    if sb is None:
        return []
    try:
        if exch in ("TADAWUL", "TASI"):
            exchs = ["TADAWUL", "TASI"]
        elif exch == "UAE":
            exchs = ["DFM", "ADX"]
        else:
            exchs = [exch]
        rows = (
            sb.table("stocks")
            .select("symbol,name,name_ar")
            .in_("exchange", exchs)
            .eq("is_active", True)
            .limit(450)
            .execute()
            .data
            or []
        )
        cleaned = [
            {
                "symbol": str(r.get("symbol") or "").strip().upper(),
                "name": str(r.get("name") or "").strip(),
                "name_ar": str(r.get("name_ar") or "").strip(),
            }
            for r in rows
            if r.get("symbol")
        ]
        with _CATALOG_CACHE_LOCK:
            _CATALOG_CACHE[exch] = (now, cleaned)
        return cleaned
    except Exception:
        return []


def _search_catalog_candidates(
    query_text: str,
    exchange: str = "EGX",
    limit: int = 4,
    min_score: float = 2.0,
) -> List[Dict[str, str]]:
    """Zero-regex token-overlap + SequenceMatcher lookup against the real DB stocks catalog."""
    from difflib import SequenceMatcher

    raw = str(query_text or "").strip()
    if len(raw) < 2:
        return []
    q_norm = _normalize_arabic_text(raw).lower()
    q_tokens = {t for t in q_norm.split() if len(t) >= 2 and t not in ("سهم", "شركه", "شركة", "شركات", "في", "من", "على")}
    catalog = _get_market_stocks_catalog(exchange)
    if not catalog:
        return []

    scored: List[Tuple[float, Dict[str, str]]] = []
    for item in catalog:
        sym = item["symbol"]
        sym_low = sym.lower()
        name_en = item["name"].lower()
        name_ar = _normalize_arabic_text(item["name_ar"]).lower()
        alias_ar = _normalize_arabic_text(_alias_name_for_symbol(sym, market=exchange) or "").lower()
        haystack = f"{sym_low} {name_en} {name_ar} {alias_ar}".strip()
        if not haystack:
            continue

        score = 0.0
        if q_norm == sym_low:
            score = 10.0
        elif sym_low.startswith(q_norm) or (len(q_norm) >= 3 and q_norm in sym_low):
            score = 4.0
        else:
            # Pure token overlap (Arabic + English)
            if q_tokens:
                h_tokens = set(haystack.split())
                exact_hits = len(q_tokens & h_tokens)
                sub_hits = sum(1 for qt in q_tokens if qt in haystack)
                score += exact_hits * 2.5 + sub_hits * 1.2
            # SequenceMatcher similarity for minor typos (e.g. IENG -> INEG, PREMIUM -> Premium HealthCare)
            sim_sym = SequenceMatcher(None, q_norm, sym_low).ratio()
            sim_name = max(
                SequenceMatcher(None, q_norm, name_en[: len(q_norm) + 8]).ratio() if name_en else 0.0,
                SequenceMatcher(None, q_norm, name_ar[: len(q_norm) + 8]).ratio() if name_ar else 0.0,
                SequenceMatcher(None, q_norm, alias_ar[: len(q_norm) + 8]).ratio() if alias_ar else 0.0,
            )
            if sim_sym >= 0.72:
                score += sim_sym * 3.0
            if sim_name >= 0.65:
                score += sim_name * 2.5

        if score >= min_score:
            scored.append((score, {
                "symbol": sym,
                "name_ar": item["name_ar"] or _alias_name_for_symbol(sym, market=exchange) or item["name"] or sym,
                "name": item["name"],
                "exchange": exchange,
            }))

    scored.sort(key=lambda x: (x[0], -len(x[1]["symbol"])), reverse=True)
    return [c for _, c in scored[:limit]]


_CATALOG_INDEX_BY_ID: Dict[str, Tuple[int, Dict[str, Dict[str, str]]]] = {}
_NON_TICKER_LABELS = frozenset({
    "EGX", "TASI", "TADAWUL", "QSE", "DFM", "ADX", "UAE", "KSE", "COMMODITIES",
    "ALL", "MARKET", "USD", "EGP", "SAR", "QAR", "AED", "KWD", "NONE", "NULL",
})


def _resolve_symbol_display_names(symbol: str, exchange: str = "EGX") -> Tuple[str, str]:
    """O(1) cached lookup returning (name_ar, name_en) from DB catalog, canonical EGX map, and aliases."""
    sym = str(symbol or "").strip().upper()
    if not sym or sym in _NON_TICKER_LABELS:
        return ("", "")
    exch = _normalize_market_code(exchange)
    catalog = _get_market_stocks_catalog(exch)
    item: Optional[Dict[str, str]] = None
    if catalog:
        hit = _CATALOG_INDEX_BY_ID.get(exch)
        cat_id = id(catalog)
        if hit and hit[0] == cat_id:
            idx_map = hit[1]
        else:
            idx_map = {str(it.get("symbol") or "").upper(): it for it in catalog if it.get("symbol")}
            _CATALOG_INDEX_BY_ID[exch] = (cat_id, idx_map)
        item = idx_map.get(sym)

    canon = CANONICAL_EGX_STOCK_NAMES.get(sym) or {} if exch == "EGX" else {}
    db_ar = str(item.get("name_ar") or "").strip() if item else ""
    db_en = str(item.get("name") or "").strip() if item else ""
    if db_ar.upper() == sym:
        db_ar = ""
    if db_en.upper() == sym:
        db_en = ""

    canon_ar = str(canon.get("name_ar") or "").strip()
    canon_en = str(canon.get("name_en") or "").strip()
    alias_ar = str(_alias_name_for_symbol(sym, market=exch) or "").strip()
    if alias_ar.upper() == sym:
        alias_ar = ""

    name_ar = canon_ar if (sym == "MCQE" and (not db_ar or "مكادي" in db_ar)) else (db_ar or canon_ar or alias_ar)
    name_en = db_en or canon_en or (get_gcc_stock_name_en(sym, exch) if exch in ("QSE", "DFM", "ADX") else "")
    return (name_ar, name_en)


def _enrich_tool_result_identities(res: Any, default_market: Optional[str] = None) -> Any:
    """Universal identity & currency enricher ensuring zero bare tickers or wrong currencies across all tools."""
    if not isinstance(res, (dict, list)):
        return res
    base_mkt = _normalize_market_code(default_market or get_active_market_context() or "EGX")

    def _visit(node: Any, depth: int) -> None:
        if depth > 4:
            return
        if isinstance(node, list):
            for el in node:
                _visit(el, depth + 1)
            return
        if not isinstance(node, dict):
            return

        sym_raw = node.get("symbol")
        if isinstance(sym_raw, str):
            sym = sym_raw.strip().upper()
            if sym and sym not in _NON_TICKER_LABELS and re.fullmatch(r"[A-Z0-9.=-]{2,14}", sym):
                row_exch = _normalize_market_code(node.get("exchange") or node.get("market") or base_mkt)
                if "." in sym:
                    suf = _reg_detect_exchange_from_suffix(sym)
                    if suf:
                        sym = suf[0]
                        row_exch = suf[1]
                cur_ar = str(node.get("name_ar") or "").strip()
                cur_en = str(node.get("name") or "").strip()
                need_ar = not cur_ar or cur_ar.upper() == sym
                need_en = not cur_en or cur_en.upper() == sym
                if need_ar or need_en:
                    res_ar, res_en = _resolve_symbol_display_names(sym, row_exch)
                    if need_ar and res_ar:
                        node["name_ar"] = res_ar
                    if need_en and res_en:
                        node["name"] = res_en
                    elif need_en and res_ar and "name" in node and not cur_en:
                        node["name"] = res_ar
                if "currency" in node or any(
                    k in node for k in ("close", "current_price", "fair_value", "support_1", "market_value", "entry_price")
                ):
                    canon_curr = _reg_currency_for_symbol(sym, row_exch)
                    if not str(node.get("currency") or "").strip() or (row_exch == "EGX" and canon_curr == "$"):
                        node["currency"] = canon_curr

        for v in node.values():
            if isinstance(v, (dict, list)):
                _visit(v, depth + 1)

    _visit(res, 0)
    return res


def _sync_search_stocks(queries: List[str], market: Optional[str] = None) -> Dict[str, Any]:
    """Fast RAM-cached stock lookup resolving Arabic names, nicknames, and tickers in <1ms."""
    eff_mkt = _normalize_market_code(market or get_active_market_context() or "EGX")
    clean_qs = [str(q).strip() for q in (queries or []) if str(q or "").strip()][:20]
    if not clean_qs:
        return {"status": "error", "message": "لم يتم تحديد كلمات بحث صالحة", "results": []}

    norm_egx_map: Dict[str, str] = {}
    if eff_mkt == "EGX":
        for k_ar, v_sym in ARABIC_STOCK_MAPPINGS.items():
            nk = _normalize_arabic_text(k_ar).lower()
            if nk and nk not in norm_egx_map:
                norm_egx_map[nk] = v_sym.upper()

    results: List[Dict[str, Any]] = []
    for q in clean_qs:
        seen_syms = set()
        matches: List[Dict[str, str]] = []

        def _add_match(sym_code: str, exch_code: str) -> None:
            su = str(sym_code or "").strip().upper()
            if not su or su in seen_syms or len(matches) >= 3:
                return
            seen_syms.add(su)
            ar_nm, en_nm = _resolve_symbol_display_names(su, exch_code)
            matches.append({
                "symbol": su,
                "name_ar": ar_nm or en_nm or su,
                "name": en_nm or ar_nm or su,
                "exchange": exch_code,
                "currency": _reg_currency_for_symbol(su, exch_code),
            })

        q_norm = _normalize_arabic_text(q).lower()
        if eff_mkt == "EGX":
            direct = norm_egx_map.get(q_norm)
            if not direct:
                padded_q = f" {q_norm} "
                for nk, v_sym in sorted(norm_egx_map.items(), key=lambda kv: len(kv[0]), reverse=True):
                    if len(nk) >= 3 and f" {nk} " in padded_q:
                        direct = v_sym
                        break
            if direct:
                _add_match(direct, "EGX")
        elif eff_mkt == "TADAWUL":
            sa_hit = _resolve_saudi_alias_local(q)
            if sa_hit and sa_hit != "TASI":
                _add_match(sa_hit, "TADAWUL")

        for cand in _search_catalog_candidates(q, exchange=eff_mkt, limit=3, min_score=2.0):
            _add_match(cand["symbol"], cand.get("exchange") or eff_mkt)

        results.append({"query": q, "matches": matches})

    return {
        "status": "success",
        "market": _ui_market_label(eff_mkt),
        "exchange": eff_mkt,
        "results": results,
    }


async def execute_search_stocks(queries: List[str], market: Optional[str] = None) -> Dict[str, Any]:
    return await _run_sync_tool(_sync_search_stocks, queries, market)


def _session_day(row: Dict[str, Any]) -> Optional[str]:
    raw = str(row.get("date") or row.get("trading_date") or "")[:10]
    try:
        return datetime.strptime(raw, "%Y-%m-%d").date().isoformat()
    except ValueError:
        return None


def _stock_session_quote(
    indicators: Dict[str, Any], bars: List[Dict[str, Any]],
) -> Tuple[Optional[float], Optional[float], Optional[str]]:
    """The latest priced bar is authoritative; fall back to a dated indicator snapshot."""
    by_day: Dict[str, float] = {}
    for bar in bars:
        day, close = _session_day(bar), _safe_price(bar.get("close"))
        if day and close is not None and close > 0:
            by_day.setdefault(day, close)
    ti_day, ti_close = _session_day(indicators), _safe_price(indicators.get("close"))
    if by_day:
        dates = sorted(by_day, reverse=True)
        day, close = dates[0], by_day[dates[0]]
        change = _safe_float(indicators.get("change_pct")) if (ti_day, ti_close) == (day, close) else None
        if change is None and len(dates) > 1:
            ratio = close / by_day[dates[1]]
            # Missing verified change across a suspected split: don't present a trading return.
            if 0.45 <= ratio <= 2.25:
                change = round((ratio - 1) * 100, 2)
        return close, change, day
    if ti_close is not None and ti_close > 0:
        return ti_close, _safe_float(indicators.get("change_pct")) if ti_day else None, ti_day
    return None, None, None


def _indicators_at_quote(
    row: Dict[str, Any], bars: List[Dict[str, Any]], quote_day: Optional[str],
) -> Dict[str, Any]:
    if not quote_day or quote_day == _session_day(row):
        return row
    return _compute_indicators_from_price_rows([bar for bar in bars if (d := _session_day(bar)) and d <= quote_day])


def _egx_index_snapshot_rows(
    rows: List[Dict[str, Any]], session_date: str, is_live_session: bool,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Return dated readings, with exact post-close evidence tracked separately."""
    from api.agentic_chat.session_screen import post_close_row, strict_date
    from api.egx_trading_calendar import is_egx_session

    snapshots = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        day, close = _session_day(row), _safe_float(row.get("close"))
        if not day or day > session_date or close is None or close <= 0:
            continue
        if is_egx_session(strict_date(day)):
            snapshots.append(row)
    snapshots.sort(key=lambda row: str(row["date"]), reverse=True)
    completed = [
        row for row in snapshots
        if not (is_live_session and row["date"] == session_date)
        and post_close_row(row, "EGX", row["date"])
    ]
    return snapshots, completed


def _reconcile_egx_provider_quote(
    provider_price: Any,
    provider_change_pct: Any,
    saved_price_rows: List[Dict[str, Any]],
    session_date: str,
) -> Dict[str, Any]:
    """Anchor a provider change to the latest saved close before today's session.

    The raw TradingView scanner response has no per-symbol trade timestamp, so
    fetch time cannot validate its ``change`` field as today's move.
    """
    price = _safe_price(provider_price)
    raw_change = _safe_float(provider_change_pct)
    latest_date = None
    latest_close = None
    for row in saved_price_rows or []:
        if not isinstance(row, dict):
            continue
        day = str(row.get("date") or "")[:10]
        close = _safe_price(row.get("close"))
        if day and day < str(session_date)[:10] and close is not None and close > 0:
            if latest_date is None or day > latest_date:
                latest_date, latest_close = day, close
    calculated = (
        round((price - latest_close) / latest_close * 100.0, 2)
        if price is not None and latest_close else None
    )
    # Differences >0.2 percentage points exceed normal two-decimal rounding;
    # the provider's un-timestamped value must not drive today's ranking.
    mismatch = bool(
        calculated is not None and raw_change is not None
        and abs(raw_change - calculated) > 0.2
    )
    consistency = (
        "no_dated_baseline" if latest_date is None else
        "provider_change_conflicts_with_saved_close" if mismatch else
        "consistent_with_saved_close" if raw_change is not None else
        "recomputed_from_saved_close"
    )
    return {
        # Keep the numeric change unavailable when provider's figure conflicts.
        # The price remains available as a provider snapshot with caveat.
        "change_pct": None if mismatch else calculated,
        "change_pct_recomputed": calculated,
        "change_pct_reference_date": latest_date,
        "provider_change_consistency": consistency,
        "provider_change_mismatch": mismatch,
        "change_pct_rankable": not mismatch and calculated is not None,
    }


_EGX_QUOTE_LOCK = threading.Lock()
_EGX_QUOTE_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}


def _fetch_egx_provider_quotes(symbols: List[str]) -> Dict[str, Dict[str, Any]]:
    from tradingview_screener import Column, Query

    query = Query().set_markets("egypt").select("name", "close", "change").where(
        Column("name").isin(symbols)
    ).limit(len(symbols))
    raw = query.get_scanner_data_raw(timeout=(2, 3))
    fetched = datetime.now(CAIRO_TZ).isoformat()
    output = {}
    for row in raw.get("data", []):
        ticker, values = str(row.get("s") or ""), row.get("d") or []
        if len(values) != 3 or not ticker.upper().startswith("EGX:"):
            continue
        symbol, close = str(values[0]).upper(), _safe_price(values[1])
        if symbol in symbols and ticker.split(":", 1)[1].upper() == symbol and close and close > 0:
            output[symbol] = {"close": close, "change_pct": _safe_float(values[2]), "quote_fetched_at": fetched}
    return output


def _egx_session_quotes(symbols: List[str]) -> Dict[str, Dict[str, Any]]:
    """One bounded provider fetch per missing batch, shared across tools; no polling."""
    if not symbols or not get_exchange_session_state("EGX")["is_live_session"]:
        return {}
    symbols = list(dict.fromkeys(symbols))[:25]
    with _EGX_QUOTE_LOCK:
        now = time.monotonic()
        for sym, (expires, _) in tuple(_EGX_QUOTE_CACHE.items()):
            if expires <= now:
                _EGX_QUOTE_CACHE.pop(sym)
        missing = [sym for sym in symbols if sym not in _EGX_QUOTE_CACHE]
        if missing:
            try:
                fetched = _fetch_egx_provider_quotes(missing)
            except Exception:
                logger.warning("[get_stock] EGX quote provider unavailable", exc_info=False)
                fetched = {}
            now = time.monotonic()
            for sym in missing:
                quote = fetched.get(sym, {})
                _EGX_QUOTE_CACHE[sym] = (now + (30 if quote else 12), quote)
        return {sym: _EGX_QUOTE_CACHE[sym][1] for sym in symbols if _EGX_QUOTE_CACHE[sym][1]}


def _egx_quote_metadata(quote: Optional[Dict[str, Any]], session: Dict[str, Any]) -> Dict[str, Any]:
    if quote:
        return {
            "quote_source": "tradingview",
            "price_type": "provider_snapshot",
            "live_quote_available": True,
            "quote_fetched_at": quote.get("quote_fetched_at"),
            # Fetching a scanner response during today's session does not prove
            # that this symbol traded today; TradingView's raw payload has no
            # per-symbol exchange timestamp.
            # This is the session in which we fetched a snapshot, not a claim
            # that this particular symbol traded in that session.
            "quote_observed_session": session["today_str"],
            "quote_session_status": "fetched_during_session_trade_time_unverified",
            "quote_time": None,
            "final_close_confirmed": False,
            "change_pct_reference_date": quote.get("change_pct_reference_date"),
            "provider_change_consistency": quote.get("provider_change_consistency"),
            "provider_change_mismatch": bool(quote.get("provider_change_mismatch")),
            "change_pct_rankable": bool(quote.get("change_pct_rankable")),
            "price_note_ar": (
                "لقطة TradingView جُلبت أثناء الجلسة، لكن وقت الصفقة الخاص بهذا السهم غير متاح؛ "
                + ("ونسبة المزود تخالف حسابها مقابل آخر إغلاق محفوظ؛ لا تستخدمها لترتيب حركة اليوم. "
                   if quote.get("provider_change_mismatch") else "")
                + "لا يمكن تأكيد أنها حركة اليوم. نسبة التغير مرتبطة بمرجع إغلاق محفوظ ومؤرخ، "
                "وليست إثباتاً لوقت الصفقة."
            ),
        }
    return {
        "quote_source": "supabase_saved",
        "price_type": "saved_snapshot",
        "live_quote_available": False,
        **({"price_note_ar": "تعذر جلب سعر من المزود أثناء الجلسة؛ المعروض آخر سعر مخزن بالتاريخ، وليس سعراً لحظياً."}
           if session["is_live_session"] else {}),
    }


def _egx_strategy_context(sb, symbols=None, sharia_only=False, only_timeframe=None, read_rows=None):
    """Read only current signals, never infer open status from a Telegram receipt."""
    if not _ALLOW_RECOMMENDATIONS_CTX.get():
        return {}
    wanted = {_normalize_symbol(s) for s in symbols or [] if s}
    signals, missing = [], []
    for label, table, column, key, projection in (
        ("لحظية", "bot_states", "bot_id", "scanner_alerts", "items:state->active_signals"),
        ("قصيرة", "short_swing_checkpoints", "checkpoint_key", "short_swings_latest", "items:payload->swings->active_trades"),
    ):
        if only_timeframe and only_timeframe != label:
            continue
        try:
            rows = (read_rows(table, column, key, projection) if read_rows is not None
                    else sb.from_(table).select(projection).eq(column, key).limit(1).execute().data)
            items = rows[0]["items"]
            if not isinstance(items, list):
                raise ValueError("invalid signal snapshot")
            for item in items:
                sym = _normalize_symbol(item.get("symbol") or "")
                if not sym or (wanted and sym not in wanted):
                    continue
                if label == "لحظية" and item.get("delivered") is not True:
                    continue
                if item.get("status", "active") not in ("active", "open") or item.get("exit_date"):
                    continue
                if sharia_only and not is_sharia_compliant(sym, market="EGX"):
                    continue
                row = dict(
                    {k: item[k] for k in ("entry_date", "entry_time", "updated_at", "scanner_type",
                     "entry_price", "target_1", "target_2", "target_price", "stop_loss") if k in item},
                    symbol=sym, timeframe=label, status="active",
                    holding_window_min_sessions=1 if label == "لحظية" else 3,
                    holding_window_max_sessions=4 if label == "لحظية" else 10,
                    same_session_exit_verified=False,
                    execution_verified=False,
                )
                # A historical T1 flag is not proof of an entry or a model target
                # observation; do not pass it to the model as a naked boolean.
                row["entry_evidence"] = item.get("entry_evidence") or "reference_entry_unverified"
                row["outcome_evidence"] = item.get("outcome_evidence") or "unconfirmed"
                row["target_1_state"] = (
                    "recorded_target_flag_not_verified" if item.get("t1_reached") is True
                    else "no_verified_target_observation"
                )
                if label == "لحظية" and item.get("t1_reached") is True and row["entry_evidence"] == "post_publication_provider_quote_not_actual_fill":
                    row["target_1_state"] = "model_target_flag_after_observed_entry_not_actual_fill"
                for field in ("sessions_count", "max_sessions"):
                    if type(item.get(field)) is int and item[field] >= 0:
                        row[field] = item[field]
                row["evidence_note_ar"] = (
                    "هذا سجل متابعة/إشارة وليس إثبات تنفيذ. علامة الهدف التاريخية غير الموثقة لا تثبت بلوغ الهدف. "
                    "حتى الرصد بعد دخول النموذج ليس تنفيذًا عند الوسيط. مدة الاحتفاظ التعريفية ليست المدة المنقضية؛ "
                    "استخدم sessions_count وmax_sessions إن توفرا."
                )
                entry = _safe_price(row.get("entry_price"))
                if entry is not None and entry > 0:
                    for field in ("target_1", "target_2", "target_price", "stop_loss"):
                        level = _safe_price(row.get(field))
                        if level is not None and level > 0:
                            row[f"{field}_change_pct_from_entry"] = round((level-entry)/entry*100, 4)
                signals.append(row)
        except Exception:
            missing.append(label)
    return {"strategy_signals": signals, "unavailable_strategies": missing,
            "strategy_note_ar": "اذكر الإشارة النشطة وتوقيتها وإطارها عند تحليل السهم وفسّر اختلافها عن الاتجاه العام. إشارة الارتداد ليست إثبات تجميع. التوصيات التقليدية وحصيلة عددها منفصلة عن هذه الإشارات. الأفق التعريفي ليس مدة الصفقة المنقضية؛ لا يثبت خروج T+0. استخدم الحقول المثبتة ولا تعتبر علامة الهدف غير الموثقة نجاحًا. الهدف والوقف المنشوران ليسا خطة جديدة بنسبة يحددها المستخدم. لا تنفِ إشارة عند تعذر المصدر."}


def _signals_for_stock(context, sym):
    if not context:
        return {}
    return {**context, "strategy_signals": [r for r in context["strategy_signals"] if r["symbol"] == sym]}


def _sync_get_stock(symbols: List[str], market: Optional[str] = None) -> Dict[str, Any]:
    grouped_syms = _group_symbols_by_exchange(symbols, market=market)
    if not grouped_syms:
        return {"status": "error", "message": "لم يتم تحديد رموز أسهم صالحة"}

    egx_syms = grouped_syms.get("EGX", [])
    non_egx_groups = {exch: syms for exch, syms in grouped_syms.items() if exch != "EGX" and syms}

    allow_recs = _ALLOW_RECOMMENDATIONS_CTX.get()
    cache_parts = []
    for exch_k in sorted(grouped_syms.keys()):
        cache_parts.extend(f"{exch_k}:{s}" for s in sorted(grouped_syms[exch_k]))
    cache_key = f"get_stock:{','.join(cache_parts)}:rec={1 if allow_recs else 0}"
    egx_session = get_exchange_session_state("EGX")
    egx_open = bool(egx_syms and egx_session["is_live_session"])
    any_live = egx_open or any(
        get_exchange_session_state(exch)["is_live_session"]
        for exch in grouped_syms if exch != "EGX"
    )
    cached = None if any_live else _get_tool_cached(cache_key)
    if cached is not None:
        return cached

    stocks_data: List[Dict[str, Any]] = []
    errors: List[str] = []
    total_requested_syms = len(egx_syms) + sum(len(v) for v in non_egx_groups.values())

    # ── 1. EGX symbols (Primary Supabase) ────────────────────────────────────
    if egx_syms:
        sb = _get_sb()
        live_quotes = _egx_session_quotes(egx_syms) if egx_open else {}

        by_sym: Dict[str, List[Dict[str, Any]]] = {}
        try:
            price_limit = min(max(len(egx_syms) * 120, 120), 2200)
            res_prices = (
                sb.from_("stock_prices")
                .select("symbol,high,low,close,volume,date")
                .eq("exchange", "EGX")
                .in_("symbol", egx_syms)
                .order("date", desc=True)
                .limit(price_limit)
                .execute()
            )
            for r in (res_prices.data or []):
                s_sym = r.get("symbol")
                by_sym.setdefault(s_sym, []).append(r)
        except Exception:
            pass

        # Batch-fetch stocks, latest technical indicators, wyckoff scans, and fundamentals in 4 queries (vs 4*N sequential)
        stocks_meta_map: Dict[str, Dict[str, Any]] = {}
        try:
            res_stocks_batch = (
                sb.from_("stocks")
                .select("symbol,name,name_ar")
                .in_("symbol", egx_syms)
                .limit(len(egx_syms) + 5)
                .execute()
            )
            for row in (res_stocks_batch.data or []):
                if isinstance(row, dict) and row.get("symbol"):
                    stocks_meta_map[str(row["symbol"]).upper()] = row
        except Exception:
            pass

        tech_map: Dict[str, Dict[str, Any]] = {}
        try:
            res_tech_batch = (
                sb.from_("stock_technical_indicators")
                .select(
                    "symbol,date,close,change_pct,volume,r_vol,rsi_14,macd,macd_signal,macd_histogram,"
                    "bb_upper,bb_lower,atr_14,ema_50,ema_200,vwap_20,king_ai_score,egx_ai_score"
                )
                .eq("exchange", "EGX")
                .in_("symbol", egx_syms)
                .order("date", desc=True)
                .limit(max(len(egx_syms) * 3, 30))
                .execute()
            )
            for row in (res_tech_batch.data or []):
                if isinstance(row, dict) and row.get("symbol"):
                    s_k = str(row["symbol"]).upper()
                    if s_k not in tech_map:
                        tech_map[s_k] = row
        except Exception:
            pass

        wyckoff_map: Dict[str, Dict[str, Any]] = {}
        try:
            res_wyck_batch = (
                sb.from_("stock_scans_summary")
                .select("symbol,scan_date,acc_score,dist_score,wyckoff_phase,vol_ratio,signal,consecutive_acc_days,consecutive_dist_days")
                .in_("symbol", egx_syms)
                .order("scan_date", desc=True)
                .limit(max(len(egx_syms) * 3, 30))
                .execute()
            )
            for row in (res_wyck_batch.data or []):
                if isinstance(row, dict) and row.get("symbol"):
                    s_k = str(row["symbol"]).upper()
                    if s_k not in wyckoff_map:
                        wyckoff_map[s_k] = row
        except Exception:
            pass

        fund_map: Dict[str, Dict[str, Any]] = {}
        fund_score_map: Dict[str, Any] = {}
        try:
            res_fund_batch = (
                sb.from_("stock_fundamentals")
                .select("symbol,data,fund_score,updated_at")
                .eq("exchange", "EGX")
                .in_("symbol", egx_syms)
                .limit(len(egx_syms) + 5)
                .execute()
            )
            for row in (res_fund_batch.data or []):
                if isinstance(row, dict) and row.get("symbol"):
                    s_k = str(row["symbol"]).upper()
                    if isinstance(row.get("data"), dict):
                        fund_map[s_k] = {**row["data"], "_source_updated_at": row.get("updated_at")}
                    if row.get("fund_score") is not None:
                        fund_score_map[s_k] = row.get("fund_score")
        except Exception:
            pass

        rec_by_sym: Dict[str, Dict[str, Any]] = {}
        if egx_syms and _ALLOW_RECOMMENDATIONS_CTX.get():
            try:
                res_rec_batch = (
                    sb.from_("scan_results")
                    .select("symbol,signal,entry_price,target_price,stop_loss,status,created_at")
                    .or_("model_name.is.null,model_name.neq.manual_reviewed")
                    .eq("exchange", "EGX")
                    .in_("symbol", egx_syms)
                    .in_("status", ["open", "active"])
                    .order("created_at", desc=True)
                    .limit(max(len(egx_syms) * 2, 10))
                    .execute()
                )
                for row in (res_rec_batch.data or []):
                    if isinstance(row, dict) and row.get("symbol"):
                        s_k = str(row["symbol"]).upper()
                        if s_k not in rec_by_sym:
                            rec_by_sym[s_k] = row
            except Exception:
                pass

        strategies = _egx_strategy_context(sb, egx_syms) if egx_syms else {}
        price_context_inputs = []
        for sym in egx_syms:
            meta_row = stocks_meta_map.get(sym, {})
            canon_row = CANONICAL_EGX_STOCK_NAMES.get(sym) or {}
            raw_db_ar = meta_row.get("name_ar")
            if sym == "MCQE" and (not raw_db_ar or "مكادي" in str(raw_db_ar)):
                stock_name_ar = canon_row.get("name_ar") or _alias_name_for_symbol(sym, market="EGX")
            else:
                stock_name_ar = raw_db_ar or canon_row.get("name_ar") or _alias_name_for_symbol(sym, market="EGX")
            stock_name_en = meta_row.get("name") or canon_row.get("name_en") or sym

            if stock_name_ar:
                stock_name_ar = stock_name_ar.split(",")[0].strip()

            price_rows = by_sym.get(sym) or []
            tech_row = tech_map.get(sym, {})
            close_price, change_pct, quote_day = _stock_session_quote(tech_row, price_rows)
            latest_tech = _indicators_at_quote(tech_row, price_rows, quote_day)
            live = live_quotes.get(sym)
            if live:
                live = {
                    **live,
                    **_reconcile_egx_provider_quote(
                        live.get("close"), live.get("change_pct"), price_rows,
                        str(egx_session.get("today_str") or ""),
                    ),
                }
                close_price, change_pct = live["close"], live.get("change_pct")
            wyckoff_info = wyckoff_map.get(sym, {})
            scan_day = _session_day({"date": wyckoff_info.get("scan_date")})
            if scan_day and quote_day and scan_day != quote_day:
                wyckoff_info = {}
            bb_low = _safe_price(latest_tech.get("bb_lower"))
            bb_up = _safe_price(latest_tech.get("bb_upper"))
            ema_50, ema_200, split_factor, split_adjusted_ema = _detect_and_adjust_price_split(
                by_sym.get(sym) or [],
                _safe_price(latest_tech.get("ema_50")),
                _safe_price(latest_tech.get("ema_200")),
                close_price,
            )

            fundamentals: Dict[str, Any] = {}
            fd = fund_map.get(sym)
            if isinstance(fd, dict):
                if stock_name_en == sym and fd.get("name"):
                    stock_name_en = str(fd["name"]).split(",")[0].strip()
                fundamentals = _extract_rich_fundamentals(
                    fd,
                    fund_score=fund_score_map.get(sym),
                    close_price=close_price,
                    name=stock_name_en,
                    trade_currency=_reg_currency_for_symbol(sym, "EGX"),
                    split_factor=split_factor,
                    quote_date=egx_session["today_str"] if live else quote_day,
                )

            is_unlisted_egx = bool(not meta_row and close_price is None and not fundamentals and not canon_row)
            sharia = None if is_unlisted_egx else is_sharia_compliant(sym, market="EGX")

            king_score = _normalize_king_ai_score(latest_tech.get("king_ai_score"))
            acc_score = _safe_float(wyckoff_info.get("acc_score"))
            rsi = _safe_float(latest_tech.get("rsi_14"))

            vwap_20 = _safe_price(latest_tech.get("vwap_20"))
            macd_hist = _safe_float(latest_tech.get("macd_histogram"), 4)
            dist_score = _safe_float(wyckoff_info.get("dist_score"))

            # Single shared level computation (same helper/inputs as get_stock_levels)
            # so both tools always report identical S1/R1/S2/R2/stop for the same snapshot.
            lvl = _compute_clean_ohlcv_levels(
                price_rows,
                close_hint=close_price,
                bb_low=bb_low,
                bb_up=bb_up,
                atr=_safe_price(latest_tech.get("atr_14")),
            )
            support_1 = lvl.get("support_1")
            resistance_1 = lvl.get("resistance_1")
            support_2 = lvl.get("support_2")
            resistance_2 = lvl.get("resistance_2")
            stop_loss = lvl.get("stop_loss")
            entry_zone = lvl.get("entry_zone") or "غير محدد"

            verdict = _compute_stock_verdict(
                close=close_price,
                change_pct=change_pct,
                rsi=rsi,
                macd_hist=macd_hist,
                ema_50=ema_50,
                ema_200=ema_200,
                acc_score=acc_score,
                dist_score=dist_score,
            )
            composite_payload: Dict[str, Any] = {}
            sym_prices_egx = by_sym.get(sym, []) if "by_sym" in locals() else []
            rv_info = resolve_intraday_r_vol(
                _safe_float(latest_tech.get("r_vol")),
                latest_tech.get("date"),
                exchange="EGX",
                ohlcv_rows=sym_prices_egx,
            )
            try:
                from api.stock_scoring import calculate_stock_composite_score

                comp = calculate_stock_composite_score(
                    {
                        "close": close_price,
                        "rsi_14": rsi,
                        "macd": _safe_float(latest_tech.get("macd"), 4),
                        "macd_signal": _safe_float(latest_tech.get("macd_signal"), 4),
                        "ema_50": ema_50,
                        "ema_200": ema_200,
                        "king_ai_score": king_score,
                        "r_vol": rv_info["effective_r_vol"],
                        "acc_score": acc_score,
                        "consecutive_acc_days": wyckoff_info.get("consecutive_acc_days"),
                        "pe_ratio": fundamentals.get("pe_ratio"),
                        "eps": fundamentals.get("eps"),
                        "is_sharia_compliant": sharia,
                    }
                )
                composite_payload = {
                    "composite_score": comp.total_score,
                    "composite_grade": comp.grade,
                    "composite_verdict": comp.verdict_label,
                    "composite_breakdown": comp.summary_ar,
                }
            except Exception:
                composite_payload = {}
            sym_currency = _reg_currency_for_symbol(sym, "EGX")
            ctx_metrics = _compute_stock_context_metrics(
                close=close_price,
                ema_50=ema_50,
                ema_200=ema_200,
                vwap_20=vwap_20,
                support_1=support_1,
                resistance_1=resistance_1,
                stop_loss=stop_loss,
                support_2=support_2,
                resistance_2=resistance_2,
                currency=sym_currency,
            )

            egx_item: Dict[str, Any] = {
                "symbol": sym,
                "market": "EGX",
                "exchange": "EGX",
                "currency": sym_currency,
                "name_ar": stock_name_ar or sym,
                "name": stock_name_en,
                "is_sharia_compliant": sharia,
                "sharia_index": "EGX33" if sharia else None,
                "date": None if live else quote_day,
                "technical_date": _session_day(latest_tech),
                **_egx_quote_metadata(live, egx_session),
                "close": close_price,
                "change_pct": change_pct,
                "rsi_14": rsi,
                "rsi_label_deterministic": (
                    determine_rsi_label(rsi).details.get("label")
                    if rsi is not None
                    else None
                ),
                "rsi_label_source": "deterministic_engine",
                "macd": _safe_float(latest_tech.get("macd"), 4),
                "macd_signal": _safe_float(latest_tech.get("macd_signal"), 4),
                "macd_histogram": macd_hist,
                "ema_50": ema_50,
                "ema_200": ema_200,
                "vwap_20": vwap_20,
                "bb_upper": bb_up,
                "bb_lower": bb_low,
                "r_vol": rv_info["effective_r_vol"],
                **(
                    {
                        "r_vol_raw": rv_info["raw_r_vol"],
                        "r_vol_mode": rv_info["r_vol_mode"],
                        "r_vol_note_ar": rv_info["r_vol_note_ar"],
                    }
                    if rv_info["is_intraday_adjusted"]
                    else {}
                ),
                "volume": latest_tech.get("volume"),
                "levels_method": "ohlcv_structural_20",
                "verdict_scope": "composite_stock_assessment",
                "investor_identity_verified": False,
                "support_1": support_1,
                "resistance_1": resistance_1,
                "support_2": support_2,
                "resistance_2": resistance_2,
                "stop_loss": stop_loss,
                "stop_loss_verified": (
                    calculate_stop_loss(close_price, ((close_price - stop_loss) / close_price * 100) if stop_loss and close_price else None).details
                    if stop_loss and close_price
                    else None
                ),
                "entry_zone": entry_zone,
                **{k: lvl.get(k) for k in ("entry_zone_low", "entry_zone_high", "entry_zone_position")},
                "king_ai_score": king_score,
                "egx_ai_score": _safe_float(latest_tech.get("egx_ai_score")),
                "wyckoff_phase": _localize_wyckoff_phase(wyckoff_info.get("wyckoff_phase")),
                "scan_signal": wyckoff_info.get("signal"),
                "accumulation_score": acc_score,
                "distribution_score": dist_score,
                "consecutive_acc_days": wyckoff_info.get("consecutive_acc_days"),
                "verdict": verdict,
                **_signals_for_stock(strategies, sym),
                "has_active_recommendation": sym in rec_by_sym,
                **(
                    {
                        "active_recommendation": {
                            "signal": rec_by_sym[sym].get("signal"),
                            "entry_price": _safe_price(rec_by_sym[sym].get("entry_price")),
                            "target_price": _safe_price(rec_by_sym[sym].get("target_price")),
                            "stop_loss": _safe_price(rec_by_sym[sym].get("stop_loss")),
                            "signal_date": str(rec_by_sym[sym].get("created_at") or "")[:10],
                        }
                    }
                    if sym in rec_by_sym
                    else {}
                ),
                **ctx_metrics,
                **fundamentals,
                **composite_payload,
            }
            if is_unlisted_egx:
                egx_item["data_status"] = "not_found_in_egx"
                egx_item["unlisted_note_ar"] = (
                    "الرمز غير مدرج في قاعدة بيانات الأسهم المقيدة بالبورصة المصرية على المنصة "
                    "(قد يكون صندوق استثمار مفتوحاً أو منتج عائد سيولة مثل صناديق أزيموت/ثاندر غير المدرجة في EGX)؛ "
                    "لذا لا يمكن الجزم بحالته الشرعية أو سعره — يُمنع القول إنه غير متوافق شرعياً أو اقتراح أسهم/صناديق بديلة كشرعية بدون تحقق من الأداة."
                )
            if split_adjusted_ema:
                egx_item["split_adjusted_ema"] = True
            up_div = _lookup_upcoming_dividend(sym, "EGX")
            if up_div:
                egx_item["upcoming_dividend"] = up_div
            # Flag stale / suspended stock quotes (> 10 days old) and post-close pre-EOD sync window (14:30-17:15 Cairo)
            _now_cairo = datetime.now(CAIRO_TZ)
            _cairo_min = _now_cairo.hour * 60 + _now_cairo.minute
            if _now_cairo.weekday() in (6, 0, 1, 2, 3) and (14 * 60 + 30) <= _cairo_min < (17 * 60 + 15):
                egx_item["pre_eod_sync_pending"] = True
                egx_item["price_sync_note_ar"] = (
                    "⚠️ تنبيه مزامنة ما بعد الإغلاق (14:30–17:15 القاهرة): قد يكون السعر المعروض آخر قراءة "
                    "قبل اكتمال مزامنة الإغلاق الرسمي الساعة 17:15؛ قد تعرض شاشة التداول قراءة أحدث أثناء المزامنة."
                )
            _raw_dt = (egx_session["today_str"] if live else quote_day) or ""
            if len(_raw_dt) == 10:
                try:
                    _age_days = (_now_cairo.date() - datetime.strptime(_raw_dt, "%Y-%m-%d").date()).days
                    if _age_days > 10:
                        egx_item["data_is_stale"] = True
                        egx_item["data_age_days"] = _age_days
                        egx_item["stale_data_warning"] = (
                            f"⚠️ تنبيه شفافية مهم: آخر جلسة مسجلة لسهم {sym} في قاعدة البيانات بتاريخ {_raw_dt} "
                            f"(منذ {_age_days} يوماً) — قد يكون السهم موقوفاً عن التداول أو غير محدث من مزود البيانات، "
                            "فلا تعتمد هذا السعر كإغلاق حالي."
                        )
                except Exception:
                    pass
            ui_chart = _build_ui_chart_payload(
                by_sym.get(sym, []) if "by_sym" in locals() else [],
                ema_50,
                support_1,
                resistance_1,
                currency=sym_currency,
            )
            if ui_chart:
                egx_item["_ui_chart"] = ui_chart
            if total_requested_syms <= 4 and close_price and close_price > 0:
                try:
                    from api.agentic_chat.quant_engine import build_quant_intelligence_for_stock
                    fv_est, fv_model_est, fv_extra_est = _compute_fundamental_fair_value(
                        close_price,
                        vwap_20 or close_price,
                        ema_50 or close_price,
                        fd if isinstance(fd, dict) else None,
                        market="EGX",
                        split_factor=split_factor,
                        symbol=sym,
                        ema_200=ema_200,
                    )
                    eps_val = _safe_float(fundamentals.get("eps"), 4)
                    ni_val = _safe_float(fundamentals.get("net_income"), 2)
                    loss_flag = bool(
                        (eps_val is not None and eps_val < 0)
                        or (ni_val is not None and ni_val < 0)
                        or fv_extra_est.get("is_loss_making")
                    )
                    fv_gap_egx = _build_fair_value_gap(close_price, fv_est, is_loss_making=loss_flag)
                    egx_item["fair_value"] = fv_est if fv_extra_est["valuation_quality"] == "fundamental" else None
                    egx_item["fair_value_model"] = fv_model_est
                    egx_item["valuation_upside_pct"] = fv_gap_egx["upside_pct"] if egx_item["fair_value"] is not None else None
                    egx_item["valuation_gap_ar"] = fv_gap_egx["valuation_gap_ar"] if egx_item["fair_value"] is not None else None
                    if fv_extra_est.get("graham_value"):
                        egx_item["graham_value"] = fv_extra_est["graham_value"]
                        egx_item["graham_gap_ar"] = _build_graham_gap_ar(close_price, fv_extra_est.get("graham_value"))
                    qi = build_quant_intelligence_for_stock(
                        symbol=sym,
                        exchange="EGX",
                        currency=sym_currency,
                        close=close_price,
                        rsi_14=rsi,
                        macd_histogram=macd_hist,
                        ema_50=ema_50,
                        ema_200=ema_200,
                        vwap_20=vwap_20,
                        r_vol=rv_info["effective_r_vol"],
                        r_vol_mode=rv_info["r_vol_mode"],
                        support_1=support_1,
                        resistance_1=resistance_1,
                        stop_loss=stop_loss,
                        tactical_stop_loss=ctx_metrics.get("tactical_stop_loss"),
                        support_1_is_distant=bool(ctx_metrics.get("support_1_is_distant")),
                        acc_score=acc_score,
                        dist_score=dist_score,
                        king_ai_score=king_score,
                        fair_value=egx_item["fair_value"],
                        valuation_upside_pct=egx_item["valuation_upside_pct"],
                        fund_score=fundamentals.get("fund_score"),
                        roe=fundamentals.get("roe_pct"),
                        pe_ratio=fundamentals.get("pe_ratio"),
                        debt_to_equity=fundamentals.get("debt_to_equity"),
                        is_loss_making=loss_flag,
                        is_sharia_compliant=sharia,
                        ohlcv_rows=by_sym.get(sym, []) if "by_sym" in locals() else [],
                        last_date=_raw_dt,
                    )
                    if qi:
                        egx_item["quant_intelligence"] = qi
                except Exception as qi_err:
                    logger.debug(f"[get_stock] quant_engine skipped for {sym}: {qi_err}")
            stocks_data.append(egx_item)
            price_context_inputs.append({
                "symbol": sym, "date": egx_session["today_str"] if live else quote_day,
                # Provider consistency may withhold the conventional number,
                # but a raw gap can still identify a basis break to verify.
                "change_pct": live.get("change_pct_recomputed") if live else change_pct,
            })
        rights_contexts = rights_price_contexts(price_context_inputs, bars_by_symbol=by_sym)
        for row in stocks_data:
            ctx = rights_contexts.get(row["symbol"])
            if ctx:
                apply_rights_price_context(row, ctx)
                row["indicator_price_basis_verified"] = False
                if ctx["event_session_comparison_withheld"]:
                    row["verdict"] = "تغير أساس السعر؛ لا يُصنف من الفرق الخام"
                    row.pop("quant_intelligence", None)
                    for k in ("composite_score", "composite_grade", "composite_verdict", "composite_breakdown"):
                        row.pop(k, None)

    # ── 2. Unified Non-EGX Exchanges (TADAWUL/TASI, QSE, DFM, ADX, KSE, and any future exchange) ─
    for exch_code, exch_syms in non_egx_groups.items():
        cfg = _reg_get_market_config(exch_code)
        sb_sa = _get_sb_for_market(exch_code)
        if sb_sa is None:
            if not egx_syms and len(non_egx_groups) == 1:
                return _market_unconfigured_error(exch_code)
            errors.append(f"بيانات {cfg.name_ar} ({cfg.ui_code}) غير مهيأة حالياً.")
        else:
            sa_meta_map: Dict[str, Dict[str, Any]] = {}
            idx_code = cfg.index_name.upper()
            equity_syms = [s for s in exch_syms if s.upper() != idx_code]

            # Handle benchmark index if explicitly asked via get_stock (e.g. TASI, QSI, DFMGI)
            if any(s.upper() == idx_code for s in exch_syms):
                try:
                    c0 = chg_idx = m_idx_date = idx_source = None
                    res_idx = (
                        sb_sa.from_("market_index")
                        .select("date,close,ret,source")
                        .eq("exchange", exch_code)
                        .order("date", desc=True)
                        .limit(2)
                        .execute()
                    )
                    idx_rows = res_idx.data or []
                    if idx_rows:
                        c0 = _safe_float(idx_rows[0].get("close"))
                        m_idx_date = idx_rows[0].get("date")
                        idx_source = idx_rows[0].get("source")
                        ret0 = _safe_float(idx_rows[0].get("ret"), 4)
                        chg_idx = round(ret0 * 100, 2) if ret0 is not None else None
                        if chg_idx is None and len(idx_rows) >= 2:
                            c1 = _safe_float(idx_rows[1].get("close"))
                            if c1 and c0:
                                chg_idx = round((c0 - c1) / c1 * 100, 2)

                    if c0 is None and cfg.market_cache_key and (_get_saudi_table_columns("market_cache", sb_sa) is not None or not _is_real_saudi_sb(sb_sa)):
                        try:
                            res_mc = (
                                sb_sa.from_("market_cache")
                                .select("payload")
                                .eq("cache_key", cfg.market_cache_key)
                                .limit(1)
                                .execute()
                            )
                            if res_mc.data and isinstance(res_mc.data[0].get("payload"), dict):
                                pl = res_mc.data[0]["payload"]
                                c0 = _safe_float(pl.get("tasi_close") or pl.get("index_close") or pl.get("close"))
                                chg_idx = _safe_float(pl.get("tasi_change_pct") or pl.get("index_change_pct") or pl.get("change_pct"))
                                m_idx_date = pl.get("date") or m_idx_date
                                idx_source = pl.get("source") or "market_cache"
                        except Exception:
                            pass

                    if c0 is not None:
                        is_ew_idx = idx_source == "equal_weight"
                        tasi_entry: Dict[str, Any] = {
                            "symbol": cfg.index_name,
                            "market": cfg.ui_code,
                            "exchange": exch_code,
                            "currency": "نقطة",
                            "index_unit": "نقطة",
                            "is_official_benchmark": not is_ew_idx,
                            "name_ar": (
                                f"مؤشر {cfg.name_ar} المركب متساوي الأوزان (أساس 1000)"
                                if is_ew_idx
                                else f"مؤشر {cfg.name_ar} ({cfg.index_name})"
                            ),
                            "name": (
                                f"{cfg.name_en} Equal-Weight Composite Index (Base 1000)"
                                if is_ew_idx
                                else f"{cfg.name_en} Index ({cfg.index_name})"
                            ),
                            "is_sharia_compliant": None,
                            "sharia_index": None,
                            "date": m_idx_date,
                            "close": c0,
                            "change_pct": chg_idx,
                            "index_source": idx_source,
                            "verdict": f"🟡 مؤشر السوق العام — استخدم get_market('{cfg.ui_code}') لمزيد من التفاصيل",
                        }
                        if is_ew_idx:
                            tasi_entry["index_type"] = "equal_weight_composite"
                            tasi_entry["official_benchmark_available"] = False
                            tasi_entry["index_note"] = (
                                f"مؤشر داخلي مركب متساوي الأوزان (سنة الأساس = 1000) وليس مؤشر {cfg.index_name} الرسمي — "
                                "اعرضه صراحةً بوصفه المؤشر المركب متساوي الأوزان بوحدة «نقطة» وليس عملة."
                            )
                        stocks_data.append(tasi_entry)
                except Exception:
                    pass

            if equity_syms:
                sa_fund_map: Dict[str, Dict[str, Any]] = {}
                sa_ti_map: Dict[str, Dict[str, Any]] = {}
                mkt_rec_by_sym: Dict[str, Dict[str, Any]] = {}
                sa_ohlcv_map: Dict[str, List[Dict[str, Any]]] = {}

                def _q_st() -> Dict[str, Dict[str, Any]]:
                    out_m: Dict[str, Dict[str, Any]] = {}
                    for _attempt in range(2):
                        try:
                            res_st = (
                                sb_sa.from_("stocks")
                                .select("symbol,name,name_ar,sector,industry,currency")
                                .eq("exchange", exch_code)
                                .in_("symbol", equity_syms)
                                .limit(len(equity_syms))
                                .execute()
                            )
                            for r in (res_st.data or []):
                                if r.get("symbol"):
                                    out_m[r["symbol"]] = r
                            if out_m or res_st.data is not None:
                                break
                        except Exception:
                            if _attempt == 0:
                                time.sleep(0.04)
                    return out_m

                def _q_sf() -> Dict[str, Dict[str, Any]]:
                    out_m: Dict[str, Dict[str, Any]] = {}
                    for _attempt in range(2):
                        try:
                            res_sf = (
                                sb_sa.from_("stock_fundamentals")
                                .select("symbol,data,fund_score")
                                .eq("exchange", exch_code)
                                .in_("symbol", equity_syms)
                                .limit(len(equity_syms))
                                .execute()
                            )
                            for r in (res_sf.data or []):
                                if r.get("symbol"):
                                    out_m[r["symbol"]] = r
                            break
                        except Exception:
                            if _attempt == 0:
                                time.sleep(0.04)
                    return out_m

                def _q_ti() -> Dict[str, Dict[str, Any]]:
                    out_m: Dict[str, Dict[str, Any]] = {}
                    for _attempt in range(2):
                        try:
                            ti_cols, order_col = _saudi_ti_select_and_order(sb_sa)
                            res_sti = (
                                sb_sa.from_("stock_technical_indicators")
                                .select(ti_cols)
                                .eq("exchange", exch_code)
                                .in_("symbol", equity_syms)
                                .order(order_col, desc=True)
                                .limit(len(equity_syms) * 2)
                                .execute()
                            )
                            for r in (res_sti.data or []):
                                s_sym = r.get("symbol")
                                if s_sym and s_sym not in out_m:
                                    out_m[s_sym] = r
                            break
                        except Exception:
                            if _attempt == 0:
                                time.sleep(0.04)
                    return out_m

                def _q_rec() -> Dict[str, Dict[str, Any]]:
                    out_m: Dict[str, Dict[str, Any]] = {}
                    if not allow_recs:
                        return out_m
                    for _attempt in range(2):
                        try:
                            query = (
                                sb_sa.from_("scan_results")
                                .select("symbol,signal,entry_price,target_price,stop_loss,status,created_at")
                                .eq("exchange", exch_code)
                                .in_("symbol", equity_syms)
                                .in_("status", ["open", "active"])
                            )
                            if exch_code == "TADAWUL":
                                from api.saudi_signal_provenance import MEDIUM_PROVENANCE_COLUMN, MEDIUM_PUBLISHED_KIND
                                query = query.eq("is_public", True).eq(MEDIUM_PROVENANCE_COLUMN, MEDIUM_PUBLISHED_KIND)
                            res_mrec = query.order("created_at", desc=True).limit(max(len(equity_syms) * 2, 10)).execute()
                            for row in (res_mrec.data or []):
                                if isinstance(row, dict) and row.get("symbol"):
                                    s_k = str(row["symbol"]).upper()
                                    if s_k not in out_m:
                                        out_m[s_k] = row
                            break
                        except Exception:
                            if _attempt == 0:
                                time.sleep(0.04)
                    return out_m

                def _q_ohlcv() -> Dict[str, List[Dict[str, Any]]]:
                    try:
                        return _fetch_saudi_ohlcv_for_symbols(sb_sa, equity_syms, exchange=exch_code)
                    except Exception:
                        return {}

                from concurrent.futures import ThreadPoolExecutor as _TPE
                with _TPE(max_workers=5) as _pool:
                    f_st = _pool.submit(_q_st)
                    f_sf = _pool.submit(_q_sf)
                    f_ti = _pool.submit(_q_ti)
                    f_rec = _pool.submit(_q_rec)
                    f_oh = _pool.submit(_q_ohlcv)
                    sa_meta_map = f_st.result()
                    sa_fund_map = f_sf.result()
                    sa_ti_map = f_ti.result()
                    mkt_rec_by_sym = f_rec.result()
                    sa_ohlcv_map = f_oh.result()

                for sym in equity_syms:
                    meta = sa_meta_map.get(sym, {})
                    raw_fund = sa_fund_map.get(sym, {})
                    fd = dict(raw_fund["data"]) if isinstance(raw_fund.get("data"), dict) else {}

                    stock_name_ar = meta.get("name_ar") or _alias_name_for_symbol(sym, market=exch_code)
                    if stock_name_ar:
                        stock_name_ar = str(stock_name_ar).split(",")[0].strip()
                    stock_name_en = (
                        meta.get("name")
                        or (str(fd.get("name")).split(",")[0].strip() if fd.get("name") else "")
                        or (get_gcc_stock_name_en(sym, exch_code) if exch_code in ("QSE", "DFM", "ADX") else "")
                        or sym
                    )

                    ti_snapshot = sa_ti_map.get(sym, {})
                    price_rows = sa_ohlcv_map.get(sym, [])
                    close_price, change_pct, ti_date = _stock_session_quote(ti_snapshot, price_rows)
                    calc_ti = _compute_indicators_from_price_rows(price_rows)
                    db_ti = ti_snapshot if _session_day(ti_snapshot) == ti_date else {}

                    vol_val = db_ti.get("volume") if db_ti.get("volume") is not None else calc_ti.get("volume")
                    vol_sma = db_ti.get("vol_sma20") or db_ti.get("volume_sma_20") or calc_ti.get("vol_sma20")
                    r_vol = _safe_float(db_ti.get("r_vol"))
                    if r_vol is None and vol_val and vol_sma and float(vol_sma) > 0:
                        r_vol = _safe_float(float(vol_val) / float(vol_sma))
                    if r_vol is None:
                        r_vol = calc_ti.get("r_vol")

                    rsi = _safe_float(db_ti.get("rsi_14"))
                    if rsi is None:
                        rsi = calc_ti.get("rsi_14")

                    macd_v = _safe_float(db_ti.get("macd"), 4)
                    if macd_v is None:
                        macd_v = calc_ti.get("macd")
                    macd_s = _safe_float(db_ti.get("macd_signal"), 4)
                    if macd_s is None:
                        macd_s = calc_ti.get("macd_signal")
                    macd_h = _safe_float(db_ti.get("macd_histogram"), 4)
                    if macd_h is None:
                        macd_h = calc_ti.get("macd_histogram")

                    raw_ema_50_sa = _safe_price(db_ti.get("ema_50")) or calc_ti.get("ema_50")
                    raw_ema_200_sa = _safe_price(db_ti.get("ema_200")) or calc_ti.get("ema_200")
                    ema_50, ema_200, split_factor_sa, split_adj_sa = _detect_and_adjust_price_split(
                        sa_ohlcv_map.get(sym, []),
                        raw_ema_50_sa,
                        raw_ema_200_sa,
                        close_price,
                    )

                    def _pick_sa_split_safe_level(db_val: Optional[float], calc_val: Optional[float]) -> Optional[float]:
                        if split_adj_sa and calc_val is not None:
                            return calc_val
                        if (
                            db_val is not None
                            and close_price
                            and close_price > 0
                            and (db_val > close_price * 2.2 or db_val < close_price * 0.35)
                        ):
                            if calc_val is not None:
                                return calc_val
                            if split_factor_sa and split_factor_sa > 0:
                                return _safe_price(db_val * split_factor_sa)
                            return None
                        return db_val if db_val is not None else calc_val

                    ema_20 = _pick_sa_split_safe_level(_safe_price(db_ti.get("ema_20")), calc_ti.get("ema_20"))
                    vwap_20 = _pick_sa_split_safe_level(_safe_price(db_ti.get("vwap_20")), calc_ti.get("vwap_20"))
                    bb_low = _pick_sa_split_safe_level(_safe_price(db_ti.get("bb_lower")), calc_ti.get("bb_lower"))
                    bb_up = _pick_sa_split_safe_level(_safe_price(db_ti.get("bb_upper")), calc_ti.get("bb_upper"))

                    support_1, resistance_1, support_2, resistance_2 = _sanitize_support_resistance_levels(
                        close_price,
                        calc_ti.get("support_1"),
                        calc_ti.get("resistance_1"),
                        calc_ti.get("support_2"),
                        calc_ti.get("resistance_2"),
                        bb_low=bb_low,
                        bb_up=bb_up,
                        atr=_safe_price(db_ti.get("atr_14")) or _safe_price(calc_ti.get("atr_14")),
                    )
                    stop_loss = calc_ti.get("stop_loss") or (_safe_price(support_1 * 0.98) if support_1 else None)
                    entry_zone = calc_ti.get("entry_zone") or (f"{support_1} – {_safe_price(support_1 * 1.02)}" if support_1 else "غير محدد")

                    king_score = _normalize_king_ai_score(db_ti.get("king_ai_score"))
                    if king_score is None:
                        king_score = _normalize_king_ai_score(calc_ti.get("king_ai_score"))

                    rv_info_sa = resolve_intraday_r_vol(
                        r_vol,
                        ti_date,
                        exchange=exch_code,
                        ohlcv_rows=sa_ohlcv_map.get(sym, []),
                    )

                    verdict = _compute_stock_verdict(
                        close=close_price,
                        change_pct=change_pct,
                        rsi=rsi,
                        macd_hist=macd_h,
                        ema_50=ema_50,
                        ema_200=ema_200,
                    )
                    item_currency = cfg.currency_ar or meta.get("currency") or cfg.currency_code
                    ctx_metrics_sa = _compute_stock_context_metrics(
                        close=close_price,
                        ema_50=ema_50,
                        ema_200=ema_200,
                        vwap_20=vwap_20,
                        support_1=support_1,
                        resistance_1=resistance_1,
                        stop_loss=stop_loss,
                        support_2=support_2,
                        resistance_2=resistance_2,
                        currency=item_currency,
                    )

                    sharia_sa = fd.get("is_sharia_compliant")
                    if sharia_sa is not None:
                        sharia_sa = bool(sharia_sa)

                    sym_u = str(sym).upper()
                    sa_item: Dict[str, Any] = {
                        "symbol": sym,
                        "market": cfg.ui_code,
                        "exchange": exch_code,
                        "currency": item_currency,
                        "name_ar": stock_name_ar or stock_name_en or sym,
                        "name": stock_name_en,
                        "sector": meta.get("sector") or fd.get("sector"),
                        "is_sharia_compliant": sharia_sa,
                        "sharia_index": cfg.sharia_index if sharia_sa else None,
                        "date": ti_date,
                        "close": close_price,
                        "change_pct": change_pct,
                        "rsi_14": rsi,
                        "macd": macd_v,
                        "macd_signal": macd_s,
                        "macd_histogram": macd_h,
                        "ema_20": ema_20,
                        "ema_50": ema_50,
                        "ema_200": ema_200,
                        "vwap_20": vwap_20,
                        "bb_upper": bb_up,
                        "bb_lower": bb_low,
                        "r_vol": rv_info_sa["effective_r_vol"],
                        **(
                            {
                                "r_vol_raw": rv_info_sa["raw_r_vol"],
                                "r_vol_mode": rv_info_sa["r_vol_mode"],
                                "r_vol_note_ar": rv_info_sa["r_vol_note_ar"],
                            }
                            if rv_info_sa["is_intraday_adjusted"]
                            else {}
                        ),
                        "volume": vol_val,
                        "cmf_20": _safe_float(db_ti.get("cmf_20"), 3) or calc_ti.get("cmf_20"),
                        "support_1": support_1,
                        "resistance_1": resistance_1,
                        "support_2": support_2,
                        "resistance_2": resistance_2,
                        "stop_loss": stop_loss,
                        "entry_zone": entry_zone,
                        "king_ai_score": king_score,
                        **_extract_rich_fundamentals(
                            fd,
                            fund_score=raw_fund.get("fund_score"),
                            close_price=close_price,
                            name=stock_name_en,
                            trade_currency=item_currency,
                            split_factor=split_factor_sa,
                            symbol=sym,
                            market=exch_code,
                            quote_date=ti_date,
                        ),
                        **({"price_split_adjusted": True} if split_adj_sa else {}),
                        "verdict": verdict,
                        "has_active_recommendation": sym_u in mkt_rec_by_sym,
                        **(
                            {
                                "active_recommendation": {
                                    "signal": mkt_rec_by_sym[sym_u].get("signal"),
                                    "entry_price": _safe_price(mkt_rec_by_sym[sym_u].get("entry_price")),
                                    "target_price": _safe_price(mkt_rec_by_sym[sym_u].get("target_price")),
                                    "stop_loss": _safe_price(mkt_rec_by_sym[sym_u].get("stop_loss")),
                                    "signal_date": str(mkt_rec_by_sym[sym_u].get("created_at") or "")[:10],
                                }
                            }
                            if sym_u in mkt_rec_by_sym
                            else {}
                        ),
                        **ctx_metrics_sa,
                    }
                    up_div_sa = _lookup_upcoming_dividend(sym, exch_code)
                    if up_div_sa:
                        sa_item["upcoming_dividend"] = up_div_sa
                    # Flag stale / suspended quotes (> 10 days old) across GCC markets as well
                    _raw_sa_dt = str(ti_date or "")[:10]
                    if len(_raw_sa_dt) == 10:
                        try:
                            _sa_age_days = (datetime.now(CAIRO_TZ).date() - datetime.strptime(_raw_sa_dt, "%Y-%m-%d").date()).days
                            if _sa_age_days > 10:
                                sa_item["data_is_stale"] = True
                                sa_item["data_age_days"] = _sa_age_days
                                sa_item["stale_data_warning"] = (
                                    f"⚠️ تنبيه شفافية مهم: آخر جلسة مسجلة لسهم {sym} في قاعدة البيانات بتاريخ {_raw_sa_dt} "
                                    f"(منذ {_sa_age_days} يوماً) — قد يكون السهم موقوفاً عن التداول أو غير محدث من مزود البيانات، "
                                    "فلا تعتمد هذا السعر كإغلاق حالي."
                                )
                        except Exception:
                            pass
                    ui_chart_sa = _build_ui_chart_payload(
                        sa_ohlcv_map.get(sym, []),
                        ema_50,
                        support_1,
                        resistance_1,
                        currency=cfg.currency_ar,
                    )
                    if ui_chart_sa:
                        sa_item["_ui_chart"] = ui_chart_sa
                    if total_requested_syms <= 4 and close_price and close_price > 0:
                        try:
                            from api.agentic_chat.quant_engine import build_quant_intelligence_for_stock
                            is_commodity = (exch_code == "COMMODITIES")
                            if is_commodity:
                                fv_sa, fv_model_sa, fv_extra_sa = None, None, {}
                                fv_gap_sa = {"upside_pct": None}
                                sa_item["fair_value"] = None
                                sa_item["fair_value_note_ar"] = (
                                    "السلع والمعادن العالمية (مثل الذهب والفضة) لا تخضع لنماذج القيمة العادلة للأسهم — "
                                    "يعتمد التحليل على السعر الفني والاتجاه والسيولة والذكاء الكمي."
                                )
                                loss_sa = False
                            else:
                                fv_sa, fv_model_sa, fv_extra_sa = _compute_fundamental_fair_value(
                                    close_price,
                                    vwap_20 or close_price,
                                    ema_50 or close_price,
                                    fd if isinstance(fd, dict) else None,
                                    market=exch_code,
                                    split_factor=split_factor_sa,
                                    symbol=sym,
                                    ema_200=ema_200,
                                )
                                eps_sa = _safe_float(sa_item.get("eps"), 4)
                                ni_sa = _safe_float(sa_item.get("net_income"), 2)
                                loss_sa = bool(
                                    (eps_sa is not None and eps_sa < 0)
                                    or (ni_sa is not None and ni_sa < 0)
                                    or fv_extra_sa.get("is_loss_making")
                                )
                                fv_gap_sa = _build_fair_value_gap(close_price, fv_sa, is_loss_making=loss_sa)
                                sa_item["fair_value"] = fv_sa if fv_extra_sa["valuation_quality"] == "fundamental" else None
                                sa_item["fair_value_model"] = fv_model_sa
                                sa_item["valuation_upside_pct"] = fv_gap_sa["upside_pct"] if sa_item["fair_value"] is not None else None
                                sa_item["valuation_gap_ar"] = fv_gap_sa["valuation_gap_ar"] if sa_item["fair_value"] is not None else None
                                if fv_extra_sa.get("graham_value"):
                                    sa_item["graham_value"] = fv_extra_sa["graham_value"]
                                    sa_item["graham_gap_ar"] = _build_graham_gap_ar(close_price, fv_extra_sa.get("graham_value"))
                            qi_sa = build_quant_intelligence_for_stock(
                                symbol=sym,
                                exchange=exch_code,
                                currency=item_currency,
                                close=close_price,
                                rsi_14=rsi,
                                macd_histogram=macd_h,
                                ema_50=ema_50,
                                ema_200=ema_200,
                                vwap_20=vwap_20,
                                r_vol=rv_info_sa["effective_r_vol"],
                                r_vol_mode=rv_info_sa["r_vol_mode"],
                                support_1=support_1,
                                resistance_1=resistance_1,
                                stop_loss=stop_loss,
                                tactical_stop_loss=ctx_metrics_sa.get("tactical_stop_loss"),
                                support_1_is_distant=bool(ctx_metrics_sa.get("support_1_is_distant")),
                                king_ai_score=king_score,
                                fair_value=sa_item.get("fair_value"),
                                valuation_upside_pct=sa_item.get("valuation_upside_pct"),
                                fund_score=sa_item.get("fund_score"),
                                roe=sa_item.get("roe_pct"),
                                pe_ratio=sa_item.get("pe_ratio"),
                                debt_to_equity=sa_item.get("debt_to_equity"),
                                is_loss_making=loss_sa,
                                is_sharia_compliant=sharia_sa,
                                ohlcv_rows=sa_ohlcv_map.get(sym, []),
                                last_date=_raw_sa_dt,
                            )
                            if qi_sa:
                                sa_item["quant_intelligence"] = qi_sa
                        except Exception as qi_sa_err:
                            logger.debug(f"[get_stock] quant_engine skipped for {sym} ({exch_code}): {qi_sa_err}")
                    stocks_data.append(sa_item)

    # If any requested symbol had no price/indicator data, suggest closest real DB matches in the user's market
    eff_mkt_for_lookup = _normalize_market_code(market or _ACTIVE_MARKET_CTX.get() or "EGX")
    suggested_map: Dict[str, List[Dict[str, str]]] = {}
    for row in stocks_data:
        if row.get("close") is None:
            q_sym = str(row.get("symbol") or "").strip()
            if q_sym:
                row_mkt = _normalize_market_code(row.get("exchange") or eff_mkt_for_lookup)
                cands = _search_catalog_candidates(q_sym, exchange=row_mkt, limit=4)
                if cands:
                    row["suggested_matches"] = cands
                    suggested_map[q_sym] = cands

    res: Dict[str, Any] = {"status": "success", "stocks": stocks_data}
    if errors:
        res["warnings"] = errors
    if suggested_map:
        res["suggested_matches"] = suggested_map
    if not any_live:
        _set_tool_cached(cache_key, res)
    return res


async def execute_get_stock(symbols: List[str], market: Optional[str] = None) -> Dict[str, Any]:
    # The resolver deliberately caps each exchange at 25. Partition an explicit
    # larger tool request rather than silently dropping portfolio symbols.
    if len(symbols) <= 25:
        return await _run_sync_tool(_sync_get_stock, symbols, market)
    rows, warnings, suggested = [], [], {}
    seen = set()
    bounded = symbols[:50]
    for start in range(0, len(bounded), 25):
        part = await _run_sync_tool(_sync_get_stock, bounded[start:start + 25], market)
        for row in part.get("stocks") or []:
            key = (str(row.get("symbol") or "").upper(), str(row.get("exchange") or row.get("market") or market or "EGX"))
            if key not in seen:
                seen.add(key)
                rows.append(row)
        warnings.extend(part.get("warnings") or [])
        if part.get("status") != "success":
            warnings.append(str(part.get("message") or "تعذر جلب جزء من الرموز."))
        suggested.update(part.get("suggested_matches") or {})
    if len(symbols) > len(bounded):
        warnings.append("رموز خارج الحد الأقصى لهذه الجولة: " + "، ".join(map(str, symbols[50:])))
    result = {"status": "success" if rows else "error", "stocks": rows}
    if warnings:
        result["warnings"] = warnings
    if suggested:
        result["suggested_matches"] = suggested
    return result


# ---------------------------------------------------------------------------
# Tool: get_stock_levels
# ---------------------------------------------------------------------------
def _sync_get_stock_levels_for_market(
    sb: Any,
    syms: List[str],
    exchange_code: str,
    allow_recommendations: Optional[bool] = None,
) -> List[Dict[str, Any]]:
    eff_allow_recs = _ALLOW_RECOMMENDATIONS_CTX.get() if allow_recommendations is None else bool(allow_recommendations)
    ui_mkt = _ui_market_label(exchange_code)
    currency = _currency_for_market(exchange_code)
    levels: List[Dict[str, Any]] = []

    # Batch-fetch price history, indicators, fundamentals & open recs for all symbols
    rows_by_sym: Dict[str, List[Dict[str, Any]]] = {}
    if syms:
        try:
            res_p = (
                sb.from_("stock_prices")
                .select("symbol,high,low,close,volume,date")
                .eq("exchange", exchange_code)
                .in_("symbol", syms)
                .order("date", desc=True)
                .limit(min(max(len(syms) * 120, 120), 2400))
                .execute()
            )
            for r in (res_p.data or []):
                s_k = str(r.get("symbol") or "").upper()
                if s_k:
                    lst = rows_by_sym.setdefault(s_k, [])
                    if len(lst) < 120:
                        lst.append(r)
        except Exception:
            pass
        if exchange_code != "EGX":
            _backfill_saudi_ohlcv_from_storage(sb, exchange_code, rows_by_sym, syms, 120)

    ti_by_sym: Dict[str, Dict[str, Any]] = {}
    if syms:
        try:
            ti_cols = (
                "symbol,date,close,change_pct,ema_50,ema_200,vwap_20,rsi_14,r_vol,bb_upper,bb_lower,atr_14,king_ai_score"
                if exchange_code == "EGX"
                else "symbol,date,close,change_pct,ema_50,ema_200,vwap_20,rsi_14,r_vol"
            )
            res_ti = (
                sb.from_("stock_technical_indicators")
                .select(ti_cols)
                .eq("exchange", exchange_code)
                .in_("symbol", syms)
                .order("date", desc=True)
                .limit(max(len(syms) * 3, 20))
                .execute()
            )
            for r in (res_ti.data or []):
                s_k = str(r.get("symbol") or "").upper()
                if s_k and s_k not in ti_by_sym:
                    ti_by_sym[s_k] = r
        except Exception:
            pass

    fund_lv_by_sym: Dict[str, Dict[str, Any]] = {}
    if syms:
        try:
            res_fl = (
                sb.from_("stock_fundamentals")
                .select("symbol,fund_score,data")
                .eq("exchange", exchange_code)
                .in_("symbol", syms)
                .limit(len(syms) + 5)
                .execute()
            )
            for r in (res_fl.data or []):
                s_k = str(r.get("symbol") or "").upper()
                if s_k and s_k not in fund_lv_by_sym:
                    fund_lv_by_sym[s_k] = r
        except Exception:
            pass

    rec_by_sym: Dict[str, Dict[str, Any]] = {}
    if syms and eff_allow_recs:
        try:
            res_rec = (
                sb.from_("scan_results")
                .select("symbol,signal,entry_price,target_price,stop_loss,status,created_at")
                .or_("model_name.is.null,model_name.neq.manual_reviewed")
                .eq("exchange", exchange_code)
                .in_("symbol", syms)
                .in_("status", ["open", "active"])
                .order("created_at", desc=True)
                .limit(max(len(syms) * 2, 20))
                .execute()
            )
            for r in (res_rec.data or []):
                s_k = str(r.get("symbol") or "").upper()
                if s_k and s_k not in rec_by_sym:
                    rec_by_sym[s_k] = r
        except Exception:
            pass

    egx_session = get_exchange_session_state("EGX")
    strategies = _egx_strategy_context(sb, syms) if syms and eff_allow_recs and exchange_code == "EGX" else {}
    egx_quotes = _egx_session_quotes(syms) if exchange_code == "EGX" and egx_session["is_live_session"] else {}
    for sym in syms:
        rows = rows_by_sym.get(sym, [])
        live = egx_quotes.get(sym)

        if not rows and not live:
            levels.append({
                "symbol": sym,
                "market": ui_mkt,
                "exchange": exchange_code,
                "currency": currency,
                "status": "missing",
                "message": f"لا توجد بيانات أسعار تاريخية كافية لسهم {sym}",
            })
            continue

        daily_close, _, date = _stock_session_quote(ti_by_sym.get(sym) or {}, rows)
        close = live["close"] if live else daily_close
        bar = next((row for row in rows if date and _session_day(row) == date and _safe_price(row.get("close")) == daily_close), {})
        last_high = _safe_price(bar.get("high"))
        last_low = _safe_price(bar.get("low"))
        pivot_point = (
            _safe_price((last_high + last_low + daily_close) / 3.0)
            if (daily_close and last_high and last_low and last_high >= last_low)
            else None
        )
        above_pivot: Optional[bool] = None
        pivot_diff_pct: Optional[float] = None
        pivot_position_ar: Optional[str] = None
        if close and pivot_point and pivot_point > 0:
            pivot_diff_pct = round(((close - pivot_point) / pivot_point) * 100.0, 2)
            above_pivot = close > pivot_point
            if abs(close - pivot_point) < 1e-6:
                pivot_position_ar = f"عند نقطة الارتكاز تماماً ({pivot_point}) (0.00%)"
            elif close > pivot_point:
                pivot_position_ar = f"أعلى من نقطة الارتكاز ({pivot_point}) بـ +{abs(pivot_diff_pct):.2f}%"
            else:
                pivot_position_ar = f"تحت نقطة الارتكاز ({pivot_point}) بـ -{abs(pivot_diff_pct):.2f}%"
        ti_row = _indicators_at_quote(ti_by_sym.get(sym) or {}, rows, date)
        vwap_20 = _safe_price(ti_row.get("vwap_20"))
        ema_50, ema_200, split_factor, split_adjusted_ema = _detect_and_adjust_price_split(
            rows,
            _safe_price(ti_row.get("ema_50")),
            _safe_price(ti_row.get("ema_200")),
            close,
        )

        f_row = fund_lv_by_sym.get(sym) or {}
        f_score = _safe_float(f_row.get("fund_score"))
        norm_fd, _ = _normalize_split_adjusted_fundamentals(f_row.get("data"), close, split_factor=split_factor)
        f_eps = _safe_float(norm_fd.get("eps") if norm_fd.get("eps") is not None else norm_fd.get("trailing_eps"), 4)
        f_ni = _safe_float(norm_fd.get("netIncome") if norm_fd.get("netIncome") is not None else norm_fd.get("net_income"), 2)
        f_bvps = _safe_float(norm_fd.get("bookValuePerShare") if norm_fd.get("bookValuePerShare") is not None else norm_fd.get("bvps"), 4)
        f_pe = _safe_float(norm_fd.get("peRatio") if norm_fd.get("peRatio") is not None else norm_fd.get("pe_ratio"))
        is_loss_making = bool((f_eps is not None and f_eps < 0) or (f_ni is not None and f_ni < 0))
        is_neg_eq = bool(f_bvps is not None and f_bvps <= 0)

        lvl_clean_lv = _compute_clean_ohlcv_levels(
            rows,
            close_hint=close,
            bb_low=_safe_price(ti_row.get("bb_lower")),
            bb_up=_safe_price(ti_row.get("bb_upper")),
            atr=_safe_price(ti_row.get("atr_14")),
        )
        support_1 = lvl_clean_lv.get("support_1")
        resistance_1 = lvl_clean_lv.get("resistance_1")
        support_2 = lvl_clean_lv.get("support_2")
        resistance_2 = lvl_clean_lv.get("resistance_2")
        stop_loss = lvl_clean_lv.get("stop_loss")
        entry_zone = lvl_clean_lv.get("entry_zone") or "غير محدد"

        has_rec = False
        rec_data = None
        if eff_allow_recs and sym in rec_by_sym:
            has_rec = True
            r = rec_by_sym[sym]
            rec_data = {
                "signal": r.get("signal"),
                "entry_price": _safe_price(r.get("entry_price")),
                "target_price": _safe_price(r.get("target_price")),
                "stop_loss": _safe_price(r.get("stop_loss")),
                "status": r.get("status"),
                "signal_date": str(r.get("created_at") or "")[:10],
            }

        lvl_ctx = _compute_stock_context_metrics(
            close=close,
            ema_50=ema_50,
            ema_200=ema_200,
            vwap_20=vwap_20,
            support_1=support_1,
            resistance_1=resistance_1,
            stop_loss=stop_loss,
            support_2=support_2,
            resistance_2=resistance_2,
            currency=currency,
        )
        rv_info_lv = resolve_intraday_r_vol(
            _safe_float(ti_row.get("r_vol")),
            date,
            exchange=exchange_code,
            ohlcv_rows=rows,
        )
        lvl_item: Dict[str, Any] = {
            "symbol": sym,
            "market": ui_mkt,
            "exchange": exchange_code,
            "currency": currency,
            "close": close,
            "high": last_high,
            "low": last_low,
            "pivot_point": pivot_point,
            **(
                {
                    "above_pivot": above_pivot,
                    "pivot_diff_pct": pivot_diff_pct,
                    "pivot_position_ar": pivot_position_ar,
                }
                if pivot_position_ar is not None
                else {}
            ),
            "date": None if live else date,
            "levels_date": date,
            "technical_date": _session_day(ti_row),
            **(_egx_quote_metadata(live, egx_session) if exchange_code == "EGX" else {}),
            "ema_50": ema_50,
            "ema_200": ema_200,
            "vwap_20": vwap_20,
            "rsi_14": _safe_float(ti_row.get("rsi_14")),
            "r_vol": rv_info_lv["effective_r_vol"],
            **(
                {
                    "r_vol_raw": rv_info_lv["raw_r_vol"],
                    "r_vol_mode": rv_info_lv["r_vol_mode"],
                    "r_vol_note_ar": rv_info_lv["r_vol_note_ar"],
                }
                if rv_info_lv["is_intraday_adjusted"]
                else {}
            ),
            "king_ai_score": _normalize_king_ai_score(ti_row.get("king_ai_score")),
            "fund_score": f_score,
            "pe_ratio": f_pe,
            "is_loss_making": is_loss_making,
            "is_negative_equity": is_neg_eq,
            "is_sharia_compliant": is_sharia_compliant(sym, market=exchange_code) if exchange_code in ("EGX", "TADAWUL") else None,
            "levels_method": "ohlcv_structural_20",
            "support_1": support_1,
            "support_2": support_2,
            "resistance_1": resistance_1,
            "resistance_2": resistance_2,
            "stop_loss": stop_loss,
            "target_1": resistance_1,
            "target_2": resistance_2,
            "entry_zone": entry_zone,
            **{k: lvl_clean_lv.get(k) for k in ("entry_zone_low", "entry_zone_high", "entry_zone_position")},
            **_signals_for_stock(strategies, sym),
            "has_active_recommendation": has_rec,
            "active_recommendation": rec_data,
            **lvl_ctx,
        }
        if split_adjusted_ema:
            lvl_item["split_adjusted_ema"] = True
        levels.append(lvl_item)
    return levels


def _sync_get_stock_levels(
    symbols: List[str],
    allow_recommendations: Optional[bool] = None,
    market: Optional[str] = None,
) -> Dict[str, Any]:
    grouped_syms = _group_symbols_by_exchange(symbols, market=market)
    if not grouped_syms:
        return {"status": "error", "message": "لم يتم تحديد رموز أسهم صالحة"}

    eff_allow_recs = _ALLOW_RECOMMENDATIONS_CTX.get() if allow_recommendations is None else bool(allow_recommendations)
    cache_parts = []
    for exch_k in sorted(grouped_syms.keys()):
        cache_parts.extend(f"{exch_k}:{s}" for s in sorted(grouped_syms[exch_k]))
    cache_key = f"get_stock_levels:{','.join(cache_parts)}:rec={1 if eff_allow_recs else 0}"
    egx_open = bool(grouped_syms.get("EGX") and get_exchange_session_state("EGX")["is_live_session"])
    any_live = egx_open or any(
        get_exchange_session_state(exch)["is_live_session"]
        for exch in grouped_syms if exch != "EGX"
    )
    cached = None if any_live else _get_tool_cached(cache_key)
    if cached is not None:
        return cached

    levels: List[Dict[str, Any]] = []
    for exch_code, exch_syms in grouped_syms.items():
        if not exch_syms:
            continue
        sb_exch = _get_sb() if exch_code == "EGX" else _get_sb_for_market(exch_code)
        if sb_exch is None:
            if len(grouped_syms) == 1:
                return _market_unconfigured_error(exch_code)
            cfg = _reg_get_market_config(exch_code)
            for s in exch_syms:
                levels.append({
                    "symbol": s,
                    "market": cfg.ui_code,
                    "exchange": exch_code,
                    "currency": cfg.currency_ar or cfg.currency_code,
                    "status": "missing",
                    "message": f"قاعدة بيانات {cfg.name_ar} غير متاحة حالياً.",
                })
        else:
            levels.extend(
                _sync_get_stock_levels_for_market(
                    sb_exch, exch_syms, exch_code, allow_recommendations=eff_allow_recs
                )
            )

    res = {"status": "success", "levels": levels}
    if not any_live:
        _set_tool_cached(cache_key, res)
    return res


async def execute_get_stock_levels(
    symbols: List[str],
    allow_recommendations: Optional[bool] = None,
    market: Optional[str] = None,
) -> Dict[str, Any]:
    return await _run_sync_tool(_sync_get_stock_levels, symbols, allow_recommendations, market)


# ---------------------------------------------------------------------------
# Tool: get_market
# ---------------------------------------------------------------------------
def _sync_get_market(market: Optional[str] = None) -> Dict[str, Any]:
    eff_mkt = _resolve_effective_market(market=market)
    cache_key = f"get_market:{eff_mkt}"
    cached = _get_tool_cached(cache_key) if eff_mkt != "EGX" else None
    if cached is not None:
        return cached

    if eff_mkt != "EGX":
        cfg = _reg_get_market_config(eff_mkt)
        sb_sa = _get_sb_for_market(eff_mkt)
        if sb_sa is None:
            return _market_unconfigured_error(eff_mkt)

        sa_payload: Dict[str, Any] = {}
        if cfg.market_cache_key and (_get_saudi_table_columns("market_cache", sb_sa) is not None or not _is_real_saudi_sb(sb_sa)):
            try:
                res_mc = (
                    sb_sa.from_("market_cache")
                    .select("payload")
                    .eq("cache_key", cfg.market_cache_key)
                    .limit(1)
                    .execute()
                )
                if res_mc.data and isinstance(res_mc.data[0].get("payload"), dict):
                    sa_payload = res_mc.data[0]["payload"]
            except Exception:
                pass

        tasi_close = _safe_float(sa_payload.get("tasi_close") or sa_payload.get("index_close") or sa_payload.get("close"))
        tasi_change_pct = _safe_float(sa_payload.get("tasi_change_pct") or sa_payload.get("index_change_pct") or sa_payload.get("change_pct"))
        m_date = sa_payload.get("date")
        idx_source = sa_payload.get("source")
        try:
            res_idx = (
                sb_sa.from_("market_index")
                .select("date,close,ret,source")
                .eq("exchange", eff_mkt)
                .order("date", desc=True)
                .limit(2)
                .execute()
            )
            idx_rows = res_idx.data or []
            if idx_rows:
                tasi_close = _safe_float(idx_rows[0].get("close")) or tasi_close
                m_date = idx_rows[0].get("date") or m_date
                idx_source = idx_rows[0].get("source") or idx_source
                ret0 = _safe_float(idx_rows[0].get("ret"), 6)
                if ret0 is not None:
                    tasi_change_pct = round(ret0 * 100.0, 2)
                elif len(idx_rows) >= 2:
                    prev_c = _safe_float(idx_rows[1].get("close"))
                    if prev_c and tasi_close:
                        tasi_change_pct = round(((tasi_close - prev_c) / prev_c) * 100.0, 2)
        except Exception:
            pass

        top_gainers: List[Dict[str, Any]] = list(sa_payload.get("top_gainers") or [])
        top_losers: List[Dict[str, Any]] = list(sa_payload.get("top_losers") or [])
        breadth: Dict[str, Any] = dict(sa_payload.get("breadth") or {}) if isinstance(sa_payload.get("breadth"), dict) else {}

        def _format_sa_movers(items: List[Dict[str, Any]], names_lookup: Dict[str, Dict[str, str]]) -> List[Dict[str, Any]]:
            formatted = []
            for r in items:
                sym = r.get("symbol")
                if not sym:
                    continue
                nm = names_lookup.get(sym, {})
                clean_nm = (
                    nm.get("name_ar")
                    or _alias_name_for_symbol(sym, eff_mkt)
                    or nm.get("name")
                    or r.get("name")
                    or sym
                ).split(",")[0].strip()
                formatted.append({
                    "symbol": sym,
                    "name": clean_nm,
                    "close": _safe_price(r.get("close")),
                    "change_pct": _safe_float(r.get("change_pct")),
                    "currency": cfg.currency_ar or cfg.currency_code,
                })
            return formatted

        # Prefer stock_technical_indicators when populated (filtered to latest date & non-null change_pct)
        if not top_gainers and not top_losers:
            try:
                ti_cols_str, _ = _saudi_ti_select_and_order(sb_sa)
                ti_cols = set(ti_cols_str.split(","))
                latest_ti_date = (
                    _get_latest_table_date(sb_sa, "stock_technical_indicators", "date", eff_mkt)
                    if "date" in ti_cols
                    else None
                )
                if latest_ti_date:
                    res_ti_all = (
                        sb_sa.from_("stock_technical_indicators")
                        .select("symbol,close,change_pct")
                        .eq("exchange", eff_mkt)
                        .eq("date", latest_ti_date)
                        .not_.is_("change_pct", "null")
                        .order("change_pct", desc=True)
                        .limit(350)
                        .execute()
                    )
                    valid_ti = [
                        r for r in (res_ti_all.data or [])
                        if isinstance(r, dict) and r.get("change_pct") is not None
                    ]
                    if valid_ti:
                        valid_ti.sort(key=lambda r: float(r["change_pct"]), reverse=True)
                        adv = sum(1 for r in valid_ti if float(r["change_pct"]) > 0)
                        dec = sum(1 for r in valid_ti if float(r["change_pct"]) < 0)
                        unch = sum(1 for r in valid_ti if float(r["change_pct"]) == 0)
                        breadth = {
                            "advancing": adv,
                            "declining": dec,
                            "unchanged": unch,
                            "total_stocks": len(valid_ti),
                        }
                        g_raw = valid_ti[:5]
                        l_raw = sorted(valid_ti[-5:], key=lambda x: float(x["change_pct"]))
                        movers_syms = [r["symbol"] for r in (g_raw + l_raw) if r.get("symbol")]
                        names_map = _fetch_saudi_names_map(sb_sa, movers_syms, exchange=eff_mkt)
                        top_gainers = _format_sa_movers(g_raw, names_map)
                        top_losers = _format_sa_movers(l_raw, names_map)
                else:
                    res_g = (
                        sb_sa.from_("stock_technical_indicators")
                        .select("symbol,close,change_pct")
                        .eq("exchange", eff_mkt)
                        .not_.is_("change_pct", "null")
                        .order("change_pct", desc=True)
                        .limit(5)
                        .execute()
                    )
                    res_l = (
                        sb_sa.from_("stock_technical_indicators")
                        .select("symbol,close,change_pct")
                        .eq("exchange", eff_mkt)
                        .not_.is_("change_pct", "null")
                        .order("change_pct", desc=False)
                        .limit(5)
                        .execute()
                    )
                    g_raw = [r for r in (res_g.data or []) if isinstance(r, dict) and r.get("change_pct") is not None]
                    l_raw = [r for r in (res_l.data or []) if isinstance(r, dict) and r.get("change_pct") is not None]
                    if g_raw or l_raw:
                        movers_syms = [r["symbol"] for r in (g_raw + l_raw) if r.get("symbol")]
                        names_map = _fetch_saudi_names_map(sb_sa, movers_syms, exchange=eff_mkt)
                        top_gainers = _format_sa_movers(g_raw, names_map)
                        top_losers = _format_sa_movers(l_raw, names_map)
            except Exception:
                pass

        # Fallback cleanly to 2-day OHLCV snapshot when stock_technical_indicators is empty
        if not top_gainers and not top_losers:
            snap_rows = _get_saudi_computed_market_indicators(sb_sa, lookback_days=2, exchange=eff_mkt)
            valid_snap = [r for r in snap_rows if r.get("change_pct") is not None]
            valid_snap.sort(key=lambda r: float(r["change_pct"]), reverse=True)
            adv = sum(1 for r in valid_snap if float(r["change_pct"]) > 0)
            dec = sum(1 for r in valid_snap if float(r["change_pct"]) < 0)
            unch = sum(1 for r in valid_snap if float(r["change_pct"]) == 0)
            breadth = {
                "advancing": adv,
                "declining": dec,
                "unchanged": unch,
                "total_stocks": len(valid_snap),
            }
            g_raw = valid_snap[:5]
            l_raw = sorted(valid_snap[-5:], key=lambda x: float(x["change_pct"]))
            movers_syms = [r["symbol"] for r in (g_raw + l_raw) if r.get("symbol")]
            names_map = _fetch_saudi_names_map(sb_sa, movers_syms, exchange=eff_mkt)
            top_gainers = _format_sa_movers(g_raw, names_map)
            top_losers = _format_sa_movers(l_raw, names_map)

        is_equal_weight = idx_source == "equal_weight"
        res: Dict[str, Any] = {
            "status": "success",
            "market": cfg.ui_code,
            "market_display": f"{cfg.ui_code} ({cfg.name_ar})",
            "market_code": eff_mkt,
            "exchange": eff_mkt,
            "index_name": (
                f"مؤشر {cfg.name_ar} المركب متساوي الأوزان (أساس 1000)"
                if is_equal_weight
                else cfg.index_name
            ),
            "official_index_symbol": cfg.index_name,
            "index_unit": "نقطة",
            "is_official_benchmark": not is_equal_weight,
            "currency": cfg.currency_ar or cfg.currency_code,
            "index_close": tasi_close,
            "index_change_pct": tasi_change_pct,
            **(
                {"tasi_close": tasi_close, "tasi_change_pct": tasi_change_pct}
                if (eff_mkt == "TADAWUL" and not is_equal_weight)
                else {}
            ),
            "index_source": idx_source,
            "date": m_date,
            "breadth": breadth or None,
            "breadth_summary": _summarize_breadth(breadth),
            "breadth_scope_ar": "الاتساع والترتيب داخل السجلات الفنية/الأسعار المتاحة فقط؛ التغطية الكاملة وتاريخ موحد لكل سجل غير متحققين.",
            "market_movers_scope_ar": "الأسهم الأعلى والأدنى في بيانات الأداة فقط؛ لا ترتيب كامل لكل السوق.",
            "sector_activity_note_ar": "لا يتوفر تجميع قطاعي موثق من هذه الأداة.",
            "top_gainers": top_gainers,
            "top_losers": top_losers,
        }
        if is_equal_weight:
            res["index_type"] = "equal_weight_composite"
            res["official_benchmark_available"] = False
            res["composite_index_close"] = tasi_close
            res["index_note"] = (
                f"مؤشر داخلي مركب متساوي الأوزان (سنة الأساس = 1000) وليس مؤشر {cfg.index_name} الرسمي — "
                f"اذكر صراحةً أنه المؤشر المركب متساوي الأوزان بوحدة «نقطة» وليس عملة ({cfg.currency_ar or cfg.currency_code})."
            )
        _set_tool_cached(cache_key, res)
        return res

    # ── EGX (preserved existing logic) ───────────────────────────────────────
    sb = _get_sb()
    payload: Dict[str, Any] = {}
    try:
        res_mc = sb.from_("market_cache").select("payload").eq("cache_key", "market_status_Egypt").limit(1).execute()
        if res_mc.data and isinstance(res_mc.data[0].get("payload"), dict):
            payload = res_mc.data[0]["payload"]
    except Exception:
        pass

    egx30_close = None
    egx30_change_pct = None
    m_date = None
    egx_session = get_exchange_session_state("EGX")
    market_is_live = bool(egx_session.get("is_live_session"))
    prior_index_date = None
    index_updated_at = None
    index_close_verified = False
    index_change_verified = False
    last_verified_index_date = None
    try:
        res_egx30 = (sb.from_("stock_prices").select("close,date,updated_at")
                     .eq("symbol", "EGX30").eq("exchange", "INDX")
                     .order("date", desc=True).limit(4).execute())
        index_rows, completed_index_rows = _egx_index_snapshot_rows(
            res_egx30.data or [], str(egx_session.get("today_str") or ""), market_is_live
        )
        last_verified_index_date = completed_index_rows[0]["date"] if completed_index_rows else None
        if index_rows:
            reading = index_rows[0]
            egx30_close = _safe_float(reading.get("close"))
            m_date = reading["date"]
            index_close_verified = any(row is reading for row in completed_index_rows)
            try:
                stamp = datetime.fromisoformat(str(reading.get("updated_at") or "").replace("Z", "+00:00"))
                if stamp.tzinfo is not None:
                    index_updated_at = stamp.astimezone(pytz.timezone(egx_session.get("timezone_name") or "Africa/Cairo")).isoformat(timespec="minutes")
            except (TypeError, ValueError, OverflowError):
                pass
            if len(index_rows) >= 2:
                prior = index_rows[1]
                prev = _safe_float(prior.get("close"))
                prior_index_date = prior["date"]
                if prev and egx30_close:
                    egx30_change_pct = round(((egx30_close - prev) / prev) * 100, 2)
                    if index_close_verified and any(row is prior for row in completed_index_rows):
                        from api.agentic_chat.session_screen import session_days, strict_date
                        # Dates already have exact close evidence; compare their
                        # calendar adjacency independently of wall-clock time.
                        session_end = datetime.combine(strict_date(m_date), datetime.max.time())
                        index_change_verified = session_days("EGX", 2, m_date, now=session_end) == [prior_index_date, m_date]
    except Exception:
        pass

    current_intraday_snapshot = bool(
        market_is_live and m_date and m_date == str(egx_session.get("today_str") or "")
    )

    # Every market stat below (index, breadth, movers) must describe the SAME
    # snapshot date. Previously the movers fallback queried change_pct without
    # a date filter, so it mixed 2026-10/11 rows into a "today" reply.
    b_date = (
        m_date
        or payload.get("date")
        or _get_latest_table_date(sb, "stock_technical_indicators", "date", "EGX")
    )

    top_gainers: List[Dict[str, Any]] = []
    top_losers: List[Dict[str, Any]] = []
    if b_date:
        try:
            res_g = (
                sb.from_("stock_technical_indicators")
                .select("symbol,close,change_pct")
                .eq("exchange", "EGX")
                .eq("date", b_date)
                .not_.is_("change_pct", "null")
                .order("change_pct", desc=True)
                .limit(5)
                .execute()
            )
            top_gainers = res_g.data or []
        except Exception:
            pass
        try:
            res_l = (
                sb.from_("stock_technical_indicators")
                .select("symbol,close,change_pct")
                .eq("exchange", "EGX")
                .eq("date", b_date)
                .not_.is_("change_pct", "null")
                .order("change_pct", desc=False)
                .limit(5)
                .execute()
            )
            top_losers = res_l.data or []
        except Exception:
            pass
    payload_matches_snapshot = bool(b_date and str(payload.get("date") or "")[:10] == str(b_date)[:10])
    if not top_gainers and payload_matches_snapshot:
        top_gainers = payload.get("top_gainers") or []
    if not top_losers and payload_matches_snapshot:
        top_losers = payload.get("top_losers") or []

    breadth = None
    breadth_source = "stock_technical_indicators"
    if b_date:
        try:
            res_b = (
                sb.from_("stock_technical_indicators")
                .select("symbol,change_pct")
                .eq("exchange", "EGX")
                .eq("date", b_date)
                .not_.is_("change_pct", "null")
                .limit(350)
                .execute()
            )
            observations: Dict[str, Set[float]] = {}
            for row in res_b.data or []:
                sym = str(row.get("symbol") or "").strip().upper()
                try:
                    value = float(row["change_pct"])
                except (KeyError, TypeError, ValueError, OverflowError):
                    continue
                if sym and math.isfinite(value):
                    observations.setdefault(sym, set()).add(value)
            # Conflicting duplicate observations do not get multiple votes.
            vals = [next(iter(v)) for v in observations.values() if len(v) == 1]
            if vals:
                breadth = {
                    "advancing": sum(1 for v in vals if v > 0),
                    "declining": sum(1 for v in vals if v < 0),
                    "unchanged": sum(1 for v in vals if v == 0),
                    "total_stocks": len(vals),
                }
        except Exception:
            breadth = None
    if not breadth and payload_matches_snapshot:
        breadth = payload.get("breadth")
        breadth_source = "market_cache"

    # A raw price-basis break is not a member of the ranked change list.
    # Breadth remains the stored indicator cohort and explicitly uses raw signs.
    rights_contexts = rights_price_contexts([
        {**row, "date": b_date} for row in top_gainers + top_losers if isinstance(row, dict)
    ])
    if rights_contexts:
        top_gainers = [r for r in top_gainers if r.get("symbol") not in rights_contexts]
        top_losers = [r for r in top_losers if r.get("symbol") not in rights_contexts]

    # Daily heatmap writer inserts exact-time atomic batches, max 500 rows.
    # One bounded projection retrieves the latest batch plus a sentinel row;
    # on partial/unavailable data, do not invent sector activity.
    sector_activity = None
    if b_date:
        try:
            heat = (sb.from_("market_heatmap")
                    .select("symbol,sector,volume,captured_at")
                    .eq("exchange", "EGX").eq("source", "daily_job")
                    .gte("captured_at", f"{str(b_date)[:10]}T00:00:00Z")
                    .lte("captured_at", f"{str(b_date)[:10]}T23:59:59.999Z")
                    .order("captured_at", desc=True).limit(501).execute())
            sector_activity = sector_volume_snapshot(heat.data or [], str(b_date))
        except Exception:
            pass
    res = {
        "status": "success",
        "market": "EGX (البورصة المصرية)",
        "market_code": "EGX",
        "index_name": "EGX30",
        "index_unit": "نقطة",
        "is_official_benchmark": True,
        "currency": "ج.م",
        "egx30_close": egx30_close if egx30_close is not None else payload.get("egx30_close"),
        # Do not attach a cached change from another date to a sourced observation.
        "egx30_change_pct": egx30_change_pct if m_date else payload.get("egx30_change_pct"),
        "index_close_verified": index_close_verified,
        "index_snapshot_updated_at": index_updated_at,
        "index_change_basis_ar": (
            "تغير بين إغلاقين متتاليين موثقين" if index_change_verified else
            "تغير عن القراءة المسجلة السابقة؛ ليس عائد إغلاق معتمداً"
        ),
        "index_quote_label_ar": (
            "لقطة من جلسة جارية؛ ليست إغلاقاً نهائياً"
            if current_intraday_snapshot else
            "إغلاق جلسة مكتملة" if index_close_verified else
            "آخر لقطة مؤرخة؛ إغلاق جلسة هذه القراءة غير مؤكد"
        ),
        "date": m_date or payload.get("date"),
        "market_session_is_live": market_is_live,
        "previous_saved_index_date": prior_index_date,
        "last_verified_index_close_date": last_verified_index_date,
        "breadth_date": b_date,
        "breadth": breadth,
        "breadth_summary": _summarize_breadth(breadth),
        "breadth_scope_ar": (
            f"اتساع العينة {'المخزنة في ملخص السوق' if breadth_source == 'market_cache' else 'من المؤشرات الفنية'} "
            f"ليوم {b_date}، {breadth.get('total_stocks', 'عدد غير مثبت') if isinstance(breadth, dict) else 'لا تعداد متاح'} رمزاً؛ "
            "إشارات تغير خام من السجلات المتاحة فقط، وليس تعداداً كاملاً للسوق أو تسوية لحقوق الاكتتاب."
        ),
        "market_movers_scope_ar": "الأعلى والأدنى في سجلات العينة الفنية المتاحة فقط؛ لا رتبة على مستوى كل السوق.",
        "sector_activity": sector_activity,
        "sector_activity_note_ar": (sector_activity or {}).get("note_ar") or "لا يتوفر تجميع قطاعي موثق من هذه القراءة.",
        "top_gainers": top_gainers,
        "top_losers": top_losers,
        **({
            "corporate_action_price_contexts": list(rights_contexts.values()),
            "breadth_note_ar": "الاتساع من إشارات التغير الخام في العينة ولا يتضمن تسوية حقوق الاكتتاب.",
        } if rights_contexts else {}),
        "liquidity_summary": (payload.get("liquidity") if payload_matches_snapshot else None) or "لا تتوفر قراءة موثقة للسيولة الإجمالية في هذه اللقطة.",
    }
    if index_close_verified:
        _set_tool_cached(cache_key, res)
    return res


async def execute_get_market(market: Optional[str] = None) -> Dict[str, Any]:
    return await _run_sync_tool(_sync_get_market, market)


# ---------------------------------------------------------------------------
# Tool: get_recommendations
# ---------------------------------------------------------------------------
def _format_rec_status_ar(raw_status: Any) -> Tuple[str, bool]:
    st = str(raw_status or "").strip().lower()
    if st in ("open", "active"):
        return "نشطة (مفتوحة)", True
    if st == "win":
        return "مغلقة — رابحة ✅ (ليست مفتوحة حالياً)", False
    if st == "loss":
        return "مغلقة — خاسرة ❌ (ليست مفتوحة حالياً)", False
    if st == "closed":
        return "مغلقة (ليست مفتوحة حالياً)", False
    return str(raw_status or "مغلقة"), False


def _sync_get_recommendations(
    status: str = "open",
    timeframe: str = "all",
    symbols: Optional[List[str]] = None,
    sharia_only: bool = False,
    limit: int = 20,
    market: Optional[str] = None,
    strategy: str = "all",
) -> Dict[str, Any]:
    eff_mkt = _resolve_effective_market(market=market, symbols=symbols)
    currency = _currency_for_market(eff_mkt)
    ui_mkt = _ui_market_label(eff_mkt)

    if strategy == "intraday":
        if eff_mkt != "EGX" or status != "open":
            return {"status": "unsupported", "recommendations": [], "strategy_signals": [],
                    "message": "This strategy filter supports active EGX intraday signals only; do not substitute another type."}
        ctx = _egx_strategy_context(_get_sb(), symbols, sharia_only, only_timeframe="لحظية")
        rows = ctx.get("strategy_signals", [])
        try:
            limit_n = max(1, min(int(limit or 20), 30))
        except (TypeError, ValueError):
            limit_n = 20
        unavailable = bool(ctx.get("unavailable_strategies"))
        if not ctx:
            return {"status": "disabled", "recommendations": [], "strategy_signals": []}
        return {
            **ctx, "status": "unavailable" if unavailable else "success",
            "exchange": "EGX", "strategy_filter": "intraday", "filter_status": "open",
            "recommendations": [], "strategy_signals": rows[:limit_n],
            "count": min(len(rows), limit_n), "open_count": len(rows), "closed_count": 0,
            "strategy_note_ar": (
                "مصدر الإشارات اللحظية غير متاح؛ لا تستنتج عدم وجود إشارات."
                if unavailable else "هذه إشارات لحظية منشورة وما زالت نشطة وليست مسحًا أو أسعارًا لحظية."
                if rows else "لا توجد إشارات لحظية منشورة ونشطة تطابق الطلب في المصدر المتاح. لا تستبدلها بنتائج مسح."
            ),
        }

    if eff_mkt != "EGX":
        cfg = _reg_get_market_config(eff_mkt)
        sb_sa = _get_sb_for_market(eff_mkt)
        if sb_sa is None:
            return _market_unconfigured_error(eff_mkt)

        desired_rec_cols = [
            "id", "symbol", "name", "signal", "entry_price", "target_price",
            "stop_loss", "last_close", "precision", "top_reasons",
            "status", "created_at", "model_name", "exchange",
        ]
        safe_rec_fallback = (
            "id,symbol,name,signal,entry_price,target_price,stop_loss,"
            "last_close,precision,status,created_at,model_name"
        )
        rows: List[Dict[str, Any]] = []
        mkt_syms = _group_symbols_by_exchange(symbols).get(eff_mkt, []) if symbols else []

        # The Saudi view could include replay rows and omits provenance. Never
        # use it as a fallback when the published TADAWUL ledger is empty.
        tables = ("scan_results",) if eff_mkt == "TADAWUL" else ("scan_results", "current_public_recommendations")
        for tbl_name in tables:
            tbl_cols = _get_saudi_table_columns(tbl_name, sb_sa)
            if tbl_cols is not None:
                sel_cols = ",".join([c for c in desired_rec_cols if c in tbl_cols]) or safe_rec_fallback
                has_exchange_col = "exchange" in tbl_cols
            else:
                sel_cols = safe_rec_fallback
                has_exchange_col = True

            # NEVER drop exchange filter or query exchange-less tables for GCC/Metals/future exchanges
            # sharing SAUDI_SUPABASE or Primary Supabase!
            allow_unfiltered = eff_mkt == "TADAWUL" and sb_sa is not _get_sb()
            if not has_exchange_col and not allow_unfiltered:
                continue
            filter_modes = (True, False) if (has_exchange_col and allow_unfiltered) else ((True,) if has_exchange_col else (False,))
            for use_exchange_filter in filter_modes:
                try:
                    q = sb_sa.from_(tbl_name).select(sel_cols)
                    if use_exchange_filter:
                        q = q.eq("exchange", eff_mkt)
                    if eff_mkt == "TADAWUL":
                        from api.saudi_signal_provenance import MEDIUM_PROVENANCE_COLUMN, MEDIUM_PUBLISHED_KIND
                        q = q.eq("is_public", True).eq(MEDIUM_PROVENANCE_COLUMN, MEDIUM_PUBLISHED_KIND)
                    if status == "open":
                        q = q.in_("status", ["open", "active"])
                    elif status == "closed":
                        q = q.in_("status", ["closed", "win", "loss"])
                    if mkt_syms:
                        q = q.in_("symbol", mkt_syms)
                    res = q.order("created_at", desc=True).limit(min(limit or 20, 30)).execute()
                    rows = [
                        r for r in (res.data or [])
                        if str(r.get("status") or "").lower() != "cancelled"
                    ]
                    if rows:
                        break
                except Exception:
                    continue
            if rows:
                break

        rec_syms = [r.get("symbol") for r in rows if r.get("symbol")]
        names_map = _fetch_saudi_names_map(sb_sa, rec_syms, exchange=eff_mkt)

        recs = []
        for r in rows:
            sym = r.get("symbol")
            nm = names_map.get(sym, {})
            stock_name_ar = nm.get("name_ar") or _alias_name_for_symbol(sym, market=eff_mkt)
            clean_name = (stock_name_ar or nm.get("name") or r.get("name") or sym).split(",")[0].strip()
            status_ar, is_open = _format_rec_status_ar(r.get("status"))
            rec_item: Dict[str, Any] = {
                "symbol": sym,
                "market": ui_mkt,
                "exchange": eff_mkt,
                "currency": currency,
                "name": clean_name,
                "name_ar": clean_name,
                "signal": r.get("signal", "BUY"),
                "entry_price": _safe_price(r.get("entry_price")),
                "target_price": _safe_price(r.get("target_price")),
                "stop_loss": _safe_price(r.get("stop_loss")),
                "status": status_ar,
                "is_open": is_open,
                "timeframe": "سوينغ يومي 🎯",
                "strategy": r.get("model_name") or "خوارزمية الذكاء الاصطناعي",
                "date": str(r.get("created_at") or "")[:10],
                "is_sharia_compliant": None,
            }
            if r.get("last_close") is not None:
                rec_item["last_close"] = _safe_price(r.get("last_close"))
            if r.get("precision") is not None:
                rec_item["precision"] = _safe_float(r.get("precision"))
            if r.get("top_reasons") is not None:
                rec_item["top_reasons"] = r.get("top_reasons")
            _enrich_rec_distances(rec_item)
            recs.append(rec_item)

        open_count = sum(1 for rec_item in recs if rec_item.get("is_open"))
        closed_count = len(recs) - open_count
        out: Dict[str, Any] = {
            "status": "success",
            "market": ui_mkt,
            "exchange": eff_mkt,
            "currency": currency,
            "count": len(recs),
            "open_count": open_count,
            "closed_count": closed_count,
            "filter_status": status,
            "sharia_only": sharia_only,
            "recommendations": recs,
        }
        if open_count == 0 and (recs or status in ("all", "open")):
            out["open_status_note"] = (
                "⚠️ لا توجد حالياً أي توصية رسمية مفتوحة (open_count = 0)؛ "
                "أي صفوف واردة هنا هي صفقات تاريخية مغلقة فقط ويُمنع تماماً وصفها بأنها «مفتوحة حالياً»."
            )
        if not recs:
            out["note"] = (
                f"لا توجد توصيات منشورة حالياً في جدول توصيات {cfg.name_ar} ({ui_mkt}). "
                f"يمكنك طلب فحص فني فوري عبر get_technical_scan(market='{ui_mkt}') أو تحليل سهم محدد برمزه."
            )
        return out

    # ── EGX (preserve exact mock chain for tests!) ───────────────────────────
    sb = _get_sb()
    try:
        query = sb.from_("scan_results").select(
            "id,symbol,name,signal,entry_price,target_price,stop_loss,status,created_at,model_name"
        ).or_("model_name.is.null,model_name.neq.manual_reviewed")
        if status == "open":
            query = query.in_("status", ["open", "active"])
        elif status == "closed":
            query = query.in_("status", ["closed", "win", "loss"])

        if symbols:
            clean_syms = [_normalize_symbol(s) for s in symbols if s]
            query = query.in_("symbol", clean_syms)

        query = query.order("created_at", desc=True).limit(min(limit or 20, 30))
        res = query.execute()
        rows = [
            r for r in (res.data or [])
            if str(r.get("status") or "").lower() != "cancelled"
        ]
    except Exception as e:
        return {"status": "error", "message": f"تعذر استرجاع التوصيات: {str(e)}"}

    recs = []
    for r in rows:
        sym = r.get("symbol")
        if sharia_only and not is_sharia_compliant(sym, market="EGX"):
            continue

        stock_name_ar = _alias_name_for_symbol(sym, market="EGX")
        clean_name = (stock_name_ar or r.get("name") or sym).split(",")[0].strip()

        status_ar, is_open = _format_rec_status_ar(r.get("status"))
        recs.append({
            "symbol": sym,
            "market": "EGX",
            "exchange": "EGX",
            "currency": _reg_currency_for_symbol(sym, "EGX"),
            "name": clean_name,
            "name_ar": clean_name,
            "signal": r.get("signal", "BUY"),
            "entry_price": _safe_price(r.get("entry_price")),
            "target_price": _safe_price(r.get("target_price")),
            "stop_loss": _safe_price(r.get("stop_loss")),
            "status": status_ar,
            "is_open": is_open,
            "timeframe": "سوينغ يومي 🎯",
            "strategy": r.get("model_name") or "خوارزمية الذكاء الاصطناعي",
            "date": str(r.get("created_at") or "")[:10],
            "is_sharia_compliant": is_sharia_compliant(sym, market="EGX"),
        })

    if recs:
        try:
            rec_syms = list({r["symbol"] for r in recs if r.get("symbol")})[:30]
            if rec_syms:
                res_lc = (
                    sb.from_("stock_technical_indicators")
                    .select("symbol,close,date")
                    .eq("exchange", "EGX")
                    .in_("symbol", rec_syms)
                    .order("date", desc=True)
                    .limit(len(rec_syms) * 2)
                    .execute()
                )
                lc_map: Dict[str, float] = {}
                for row in (res_lc.data or []):
                    if isinstance(row, dict) and row.get("symbol") and row["symbol"] not in lc_map:
                        cv = _safe_price(row.get("close"))
                        if cv is not None:
                            lc_map[row["symbol"]] = cv
                for rec_item in recs:
                    if rec_item.get("last_close") is None and rec_item.get("symbol") in lc_map:
                        rec_item["last_close"] = lc_map[rec_item["symbol"]]
        except Exception:
            pass
        for rec_item in recs:
            _enrich_rec_distances(rec_item)

    open_count = sum(1 for rec_item in recs if rec_item.get("is_open"))
    closed_count = len(recs) - open_count
    egx_out: Dict[str, Any] = {
        "status": "success",
        "market": ui_mkt,
        "exchange": "EGX",
        "currency": currency,
        "count": len(recs),
        "open_count": open_count,
        "closed_count": closed_count,
        "filter_status": status,
        "sharia_only": sharia_only,
        "recommendations": recs,
    }
    if status in ("open", "all"):
        egx_out.update(_egx_strategy_context(sb, symbols, sharia_only))
    if open_count == 0 and (recs or status in ("all", "open")):
        egx_out["open_status_note"] = "لا توجد توصية مفتوحة ضمن نتائج scan_results فقط. راجع إشارات الاستراتيجيات المنفصلة قبل الإجابة."
    return egx_out


async def execute_get_recommendations(
    status: str = "open",
    timeframe: str = "all",
    symbols: Optional[List[str]] = None,
    sharia_only: bool = False,
    limit: int = 20,
    market: Optional[str] = None,
    strategy: str = "all",
) -> Dict[str, Any]:
    if strategy == "intraday":
        return await _run_sync_tool(_sync_get_recommendations, status, timeframe, symbols, sharia_only, limit, market, strategy)
    return await _run_sync_tool(_sync_get_recommendations, status, timeframe, symbols, sharia_only, limit, market)


# ---------------------------------------------------------------------------
# Tool: get_technical_scan
# ---------------------------------------------------------------------------
def _momentum_scan_intraday_fallback(
    sb_client: Any,
    *,
    exchange: str,
    select_cols: str,
    latest_date: Optional[str],
    primary_rows: List[Dict[str, Any]],
    min_primary: int = 5,
    allowed_symbols: Optional[List[str]] = None,
) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """
    Time-paced intraday fallback for `momentum_and_volume` when raw `r_vol >= 1.2` returns too few rows
    because session volume is still accumulating. Falls back to prior completed session if intraday feed is empty.
    """
    if len(primary_rows) >= min_primary or not latest_date:
        return primary_rows, None

    sess = get_exchange_session_state(exchange=exchange)
    fallback_note: Optional[str] = None
    existing_syms = {str(r.get("symbol") or "").upper() for r in primary_rows if r.get("symbol")}
    merged: List[Dict[str, Any]] = [dict(r) for r in primary_rows]

    # Step 1: Fetch active intraday gainers on latest_date and pace their partial r_vol
    try:
        q_gain = (
            sb_client.from_("stock_technical_indicators")
            .select(select_cols)
            .eq("exchange", exchange)
            .eq("date", latest_date)
            .gte("change_pct", 0)
        )
        if allowed_symbols:
            q_gain = q_gain.in_("symbol", allowed_symbols)
        q_gain = q_gain.order("r_vol", desc=True).limit(40)
        gainers = q_gain.execute().data or []
    except Exception:
        gainers = []

    paced_candidates: List[Tuple[Tuple[float, float], Dict[str, Any]]] = []
    for row in gainers:
        sym_u = str(row.get("symbol") or "").upper()
        if not sym_u or sym_u in existing_syms:
            continue
        raw_rv = _safe_float(row.get("r_vol"))
        chg = _safe_float(row.get("change_pct")) or 0.0
        rv_info = resolve_intraday_r_vol(raw_rv, row.get("date") or latest_date, exchange=exchange)
        eff_rv = rv_info.get("effective_r_vol")
        if (eff_rv is not None and eff_rv >= 1.15) or (chg >= 1.5 and (raw_rv or 0.0) >= 0.05):
            r_copy = dict(row)
            r_copy["_paced_r_vol"] = eff_rv if eff_rv is not None else raw_rv
            r_copy["_r_vol_mode"] = rv_info.get("r_vol_mode")
            r_copy["_r_vol_note_ar"] = rv_info.get("r_vol_note_ar")
            paced_candidates.append(((float(eff_rv or 0.0), float(chg)), r_copy))

    paced_candidates.sort(key=lambda item: item[0], reverse=True)
    for _, cand in paced_candidates:
        sym_u = str(cand.get("symbol") or "").upper()
        if sym_u not in existing_syms:
            existing_syms.add(sym_u)
            merged.append(cand)
        if len(merged) >= 15:
            break

    if len(merged) >= 3:
        if sess.get("is_live_session") and not primary_rows:
            fallback_note = (
                f"تمت معايرة السيولة النسبية زمنياً وفق التقدم اللحظي للجلسة ({latest_date}) لعرض أقوى أسهم الزخم النشطة."
            )
        return merged, fallback_note

    # Step 2: If intraday volume feed is still near-zero across the board, fall back to previous completed session
    try:
        q_prev_dt = (
            sb_client.from_("stock_technical_indicators")
            .select("date")
            .eq("exchange", exchange)
            .lt("date", latest_date)
            .order("date", desc=True)
            .limit(1)
        )
        prev_dt_rows = q_prev_dt.execute().data or []
        prev_date = str(prev_dt_rows[0].get("date") or "")[:10] if prev_dt_rows else None
        if prev_date:
            q_prev = (
                sb_client.from_("stock_technical_indicators")
                .select(select_cols)
                .eq("exchange", exchange)
                .eq("date", prev_date)
                .gte("r_vol", 1.2)
                .gte("change_pct", 0)
            )
            if allowed_symbols:
                q_prev = q_prev.in_("symbol", allowed_symbols)
            q_prev = q_prev.order("r_vol", desc=True).limit(30)
            prev_rows = q_prev.execute().data or []
            if prev_rows:
                note = (
                    f"بيانات السيولة اللحظية لجلسة اليوم ({latest_date}) لا تزال في بدايتها؛ "
                    f"النتائج التالية مستخرجة من أقوى أسهم الزخم والسيولة في آخر جلسة مكتملة ({prev_date})."
                )
                return prev_rows, note
    except Exception:
        pass

    return merged, fallback_note


def _annotate_stale_quotes(results: List[Dict[str, Any]], exchange: str = "EGX") -> None:
    """Mark rows whose quote date is older than the current Cairo session date."""
    if str(exchange or "").upper() != "EGX" or not results:
        return
    now_cairo = datetime.now(CAIRO_TZ)
    # Before the 10:00 open, yesterday's close is the expected latest data.
    if now_cairo.weekday() not in (6, 0, 1, 2, 3) or (now_cairo.hour * 60 + now_cairo.minute) < 600:
        return
    today_iso = now_cairo.date().isoformat()
    for row in results:
        if not isinstance(row, dict):
            continue
        quote_date = str(row.get("price_date") or row.get("date") or "")[:10]
        if quote_date and quote_date < today_iso:
            row["quote_date"] = quote_date
            row["quote_is_stale"] = True
            row["quote_stale_note_ar"] = (
                f"بيانات هذا السهم بتاريخ {quote_date} — لم تُحدَّث لجلسة {today_iso}."
            )


def _sync_get_technical_scan(
    preset: str,
    sharia_only: bool = False,
    market: Optional[str] = None,
) -> Dict[str, Any]:
    eff_mkt = _resolve_effective_market(market=market)
    ui_mkt = _ui_market_label(eff_mkt)
    currency = _currency_for_market(eff_mkt)

    if eff_mkt != "EGX":
        cfg = _reg_get_market_config(eff_mkt)
        sb_sa = _get_sb_for_market(eff_mkt)
        if sb_sa is None:
            return _market_unconfigured_error(eff_mkt)

        rows: List[Dict[str, Any]] = []
        used_computed = False
        scan_fallback_note: Optional[str] = None
        ti_cols_str = ""
        latest_sa_date: Optional[str] = None
        try:
            ti_cols_str, order_col = _saudi_ti_select_and_order(sb_sa)
            ti_cols = set(ti_cols_str.split(","))
            q = (
                sb_sa.from_("stock_technical_indicators")
                .select(ti_cols_str)
                .eq("exchange", eff_mkt)
            )
            if "date" in ti_cols:
                latest_sa_date = _get_latest_table_date(sb_sa, "stock_technical_indicators", "date", eff_mkt)
                if latest_sa_date:
                    q = q.eq("date", latest_sa_date)
            if preset == "rsi_oversold" and "rsi_14" in ti_cols:
                q = q.not_.is_("rsi_14", "null").lte("rsi_14", 35).order("rsi_14", desc=False).limit(30)
            elif preset == "top_gainers" and "change_pct" in ti_cols:
                q = q.not_.is_("change_pct", "null").order("change_pct", desc=True).limit(30)
            elif preset == "top_losers" and "change_pct" in ti_cols:
                q = q.not_.is_("change_pct", "null").order("change_pct", desc=False).limit(30)
            elif preset == "momentum_and_volume":
                if "r_vol" in ti_cols:
                    q = (
                        q.not_.is_("r_vol", "null")
                        .not_.is_("change_pct", "null")
                        .gte("r_vol", 1.2)
                        .gte("change_pct", 0)
                        .order("r_vol", desc=True)
                        .limit(30)
                    )
                else:
                    q = (
                        q.not_.is_("change_pct", "null")
                        .not_.is_("volume", "null")
                        .gte("change_pct", 0)
                        .order("volume", desc=True)
                        .limit(30)
                    )
            elif preset == "macd_cross" and "macd_histogram" in ti_cols:
                q = q.not_.is_("macd_histogram", "null").gte("macd_histogram", 0).order("macd_histogram", desc=True).limit(30)
            else:
                q = q.not_.is_("volume", "null").order("volume", desc=True).limit(30)

            res = q.execute()
            rows = res.data or []
            if preset == "momentum_and_volume" and "r_vol" in ti_cols and len(rows) < 3:
                rows, scan_fallback_note = _momentum_scan_intraday_fallback(
                    sb_sa,
                    exchange=eff_mkt,
                    select_cols=ti_cols_str,
                    latest_date=latest_sa_date,
                    primary_rows=rows,
                    min_primary=3,
                )
        except Exception:
            rows = []

        if not rows:
            used_computed = True
            snap = _get_saudi_computed_market_indicators(
                sb_sa,
                lookback_days=2 if preset in ("top_gainers", "top_losers", "high_volume") else 22,
                exchange=eff_mkt,
            )
            if preset == "rsi_oversold":
                rows = sorted(
                    [r for r in snap if r.get("rsi_14") is not None and float(r["rsi_14"]) <= 40],
                    key=lambda r: float(r["rsi_14"]),
                )[:20]
            elif preset == "top_gainers":
                rows = sorted(
                    [r for r in snap if r.get("change_pct") is not None],
                    key=lambda r: float(r["change_pct"]),
                    reverse=True,
                )[:20]
            elif preset == "top_losers":
                rows = sorted(
                    [r for r in snap if r.get("change_pct") is not None],
                    key=lambda r: float(r["change_pct"]),
                )[:20]
            elif preset == "momentum_and_volume":
                rows = sorted(
                    [r for r in snap if (r.get("change_pct") or 0) >= 0 and (r.get("r_vol") or 0) >= 1.1],
                    key=lambda r: float(r.get("r_vol") or 0),
                    reverse=True,
                )[:20]
            elif preset == "macd_cross":
                rows = sorted(
                    [r for r in snap if r.get("macd_histogram") is not None and float(r["macd_histogram"]) > 0],
                    key=lambda r: float(r["macd_histogram"]),
                    reverse=True,
                )[:20]
            else:
                rows = sorted(snap, key=lambda r: float(r.get("volume") or 0), reverse=True)[:20]

        syms_for_names = [r.get("symbol") for r in rows[:15] if r.get("symbol")]
        names_map = _fetch_saudi_names_map(sb_sa, syms_for_names, exchange=eff_mkt)

        results = []
        seen = set()
        for r in rows:
            sym = r.get("symbol")
            if not sym or sym in seen:
                continue
            seen.add(sym)

            close = _safe_price(r.get("close"))
            change_pct = _safe_float(r.get("change_pct"))
            rsi = _safe_float(r.get("rsi_14"))
            bb_low = _safe_price(r.get("bb_lower"))
            bb_up = _safe_price(r.get("bb_upper"))
            s1, r1, s2_san, r2_san = _sanitize_support_resistance_levels(
                close,
                r.get("support_1"),
                r.get("resistance_1"),
                r.get("support_2"),
                r.get("resistance_2"),
                bb_low=bb_low,
                bb_up=bb_up,
                atr=_safe_price(r.get("atr_14")),
            )
            vol_val = r.get("volume")
            vol_sma = r.get("vol_sma20") or r.get("volume_sma_20")
            r_vol = _safe_float(r.get("_paced_r_vol"))
            if r_vol is None:
                r_vol = _safe_float(r.get("r_vol"))
            if r_vol is None and vol_val and vol_sma and float(vol_sma) > 0:
                r_vol = _safe_float(float(vol_val) / float(vol_sma))

            if change_pct is not None and change_pct > 0 and rsi is not None and 45 <= rsi <= 68:
                verdict = "🟢 إيجابي / فرصة جيدة"
            elif (change_pct is not None and change_pct < -2) or (rsi is not None and rsi > 75):
                verdict = "🔴 سلبي / مخاطرة مرتفعة"
            else:
                verdict = "🟡 حيادي للمراقبة"

            nm_meta = names_map.get(sym, {})
            stock_name_ar = nm_meta.get("name_ar") or _alias_name_for_symbol(sym, market=eff_mkt)
            clean_name = (stock_name_ar or nm_meta.get("name") or sym).split(",")[0].strip()

            results.append({
                "symbol": sym,
                "market": ui_mkt,
                "exchange": eff_mkt,
                "currency": currency,
                "name": clean_name,
                "name_ar": clean_name,
                "close": close,
                "change_pct": change_pct,
                "rsi_14": rsi,
                "r_vol": r_vol,
                **(
                    {
                        "r_vol_raw": _safe_float(r.get("r_vol")),
                        "r_vol_mode": r.get("_r_vol_mode"),
                        "r_vol_note_ar": r.get("_r_vol_note_ar"),
                    }
                    if r.get("_paced_r_vol") is not None and r.get("_r_vol_note_ar")
                    else {}
                ),
                "volume": vol_val,
                "macd": _safe_float(r.get("macd"), 4),
                "king_ai_score": _safe_float(r.get("king_ai_score")),
                "support_1": s1,
                "resistance_1": r1,
                "support_2": s2_san,
                "resistance_2": r2_san,
                "stop_loss": r.get("stop_loss") or (_safe_price(s1 * 0.98) if s1 else None),
                "verdict": verdict,
                "date": r.get("date") or (str(r.get("updated_at"))[:10] if r.get("updated_at") else None),
                "is_sharia_compliant": None,
            })
            if len(results) >= 10:
                break

        out: Dict[str, Any] = {
            "status": "success",
            "market": ui_mkt,
            "exchange": eff_mkt,
            "currency": currency,
            "preset": preset,
            "stocks": results,
            "scan_scope": technical_scan_scope(rows, results, preset, sharia_only),
        }
        if used_computed:
            out["data_source"] = "computed_from_ohlcv"
        if scan_fallback_note:
            out["scan_fallback_note_ar"] = scan_fallback_note
        if sharia_only:
            out["sharia_note"] = f"تصنيف الشريعة لأسهم {cfg.name_ar} قيد الإضافة، وتُعرض نتائج المسح الفني العامة حالياً."
        return out

    # ── EGX (with intraday time-paced & prev-session momentum fallback) ────────
    sb = _get_sb()
    egx_scan_select = (
        "symbol,date,close,change_pct,volume,r_vol,rsi_14,macd,macd_signal,macd_histogram,"
        "bb_upper,bb_lower,atr_14,ema_50,ema_200,king_ai_score,egx_ai_score"
    )
    egx_scan_fallback_note: Optional[str] = None
    try:
        latest_date = _get_latest_table_date(sb, "stock_technical_indicators", "date", "EGX")
        query = sb.from_("stock_technical_indicators").select(egx_scan_select).eq("exchange", "EGX")
        if latest_date:
            query = query.eq("date", latest_date)
        if sharia_only and SHARIA_SET:
            query = query.in_("symbol", sorted(SHARIA_SET))

        if preset == "rsi_oversold":
            query = query.lte("rsi_14", 35).order("rsi_14", desc=False).limit(30)
        elif preset == "top_gainers":
            query = query.order("change_pct", desc=True).limit(30)
        elif preset == "top_losers":
            query = query.order("change_pct", desc=False).limit(30)
        elif preset == "momentum_and_volume":
            query = query.gte("r_vol", 1.2).gte("change_pct", 0).order("r_vol", desc=True).limit(30)
        elif preset == "macd_cross":
            query = query.gte("macd_histogram", 0).order("macd_histogram", desc=True).limit(30)
        else:
            query = query.order("volume", desc=True).limit(30)

        res = query.execute()
        rows = res.data or []
        if preset == "momentum_and_volume" and len(rows) < 5:
            rows, egx_scan_fallback_note = _momentum_scan_intraday_fallback(
                sb,
                exchange="EGX",
                select_cols=egx_scan_select,
                latest_date=latest_date,
                primary_rows=rows,
                min_primary=5,
                allowed_symbols=sorted(SHARIA_SET) if (sharia_only and SHARIA_SET) else None,
            )
    except Exception as e:
        return {"status": "error", "message": f"تعذر تنفيذ المسح الفني: {str(e)}"}

    results = []
    seen = set()
    for r in rows:
        sym = r.get("symbol")
        if not sym or sym in seen:
            continue
        seen.add(sym)

        if sharia_only and not is_sharia_compliant(sym, market="EGX"):
            continue

        close = _safe_price(r.get("close"))
        change_pct = _safe_float(r.get("change_pct"))
        rsi = _safe_float(r.get("rsi_14"))
        bb_low = _safe_price(r.get("bb_lower"))
        bb_up = _safe_price(r.get("bb_upper"))
        s1, r1, s2_san, r2_san = _sanitize_support_resistance_levels(
            close,
            r.get("support_1"),
            r.get("resistance_1"),
            r.get("support_2"),
            r.get("resistance_2"),
            bb_low=bb_low,
            bb_up=bb_up,
            atr=_safe_price(r.get("atr_14")),
        )

        if change_pct is not None and change_pct > 0 and rsi is not None and 45 <= rsi <= 68:
            verdict = "🟢 إيجابي / فرصة جيدة"
        elif (change_pct is not None and change_pct < -2) or (rsi is not None and rsi > 75):
            verdict = "🔴 سلبي / مخاطرة مرتفعة"
        else:
            verdict = "🟡 حيادي للمراقبة"

        stock_name_ar = _alias_name_for_symbol(sym, market="EGX")
        clean_name = (stock_name_ar or sym).split(",")[0].strip()

        scan_rv_info = (
            {"effective_r_vol": _safe_float(r.get("_paced_r_vol")), "raw_r_vol": _safe_float(r.get("r_vol")), "r_vol_mode": r.get("_r_vol_mode"), "r_vol_note_ar": r.get("_r_vol_note_ar"), "is_intraday_adjusted": True}
            if r.get("_paced_r_vol") is not None
            else resolve_intraday_r_vol(_safe_float(r.get("r_vol")), r.get("date"), exchange="EGX")
        )
        results.append({
            "symbol": sym,
            "market": "EGX",
            "exchange": "EGX",
            "currency": _reg_currency_for_symbol(sym, "EGX"),
            "name": clean_name,
            "name_ar": clean_name,
            "close": close,
            "change_pct": change_pct,
            "rsi_14": rsi,
            "r_vol": scan_rv_info["effective_r_vol"],
            **(
                {
                    "r_vol_raw": scan_rv_info["raw_r_vol"],
                    "r_vol_mode": scan_rv_info["r_vol_mode"],
                    "r_vol_note_ar": scan_rv_info["r_vol_note_ar"],
                }
                if scan_rv_info.get("is_intraday_adjusted")
                else {}
            ),
            "macd": _safe_float(r.get("macd"), 4),
            "king_ai_score": _normalize_king_ai_score(r.get("king_ai_score")),
            "egx_ai_score": _safe_float(r.get("egx_ai_score")),
            "support_1": s1,
            "resistance_1": r1,
            "support_2": s2_san,
            "resistance_2": r2_san,
            "stop_loss": _safe_price(s1 * 0.98) if s1 else None,
            "verdict": verdict,
            "date": r.get("date"),
            "is_sharia_compliant": is_sharia_compliant(sym, market="EGX"),
        })
        if len(results) >= 10:
            break

    _enrich_egx_scan_primary_levels(sb, results, {r.get("symbol"): r for r in rows if isinstance(r, dict)})
    _annotate_stale_quotes(results, "EGX")
    rights_contexts = rights_price_contexts(results)
    for row in results:
        ctx = rights_contexts.get(row["symbol"])
        if ctx:
            apply_rights_price_context(row, ctx)
            row["verdict"] = "تغير أساس السعر؛ لا يُصنف من الفرق الخام"
            row["indicator_price_basis_verified"] = False
    if preset in ("top_gainers", "top_losers"):
        results = [r for r in results if r["symbol"] not in rights_contexts]
    egx_scan_out: Dict[str, Any] = {
        "status": "success",
        "market": ui_mkt,
        "exchange": "EGX",
        "currency": currency,
        "preset": preset,
        "stocks": results,
        "scan_scope": technical_scan_scope(rows, results, preset, sharia_only),
        **({"corporate_action_price_contexts": list(rights_contexts.values())} if rights_contexts else {}),
    }
    if egx_scan_fallback_note:
        egx_scan_out["scan_fallback_note_ar"] = egx_scan_fallback_note
    return egx_scan_out


async def execute_get_technical_scan(
    preset: str,
    sharia_only: bool = False,
    market: Optional[str] = None,
) -> Dict[str, Any]:
    return await _run_sync_tool(_sync_get_technical_scan, preset, sharia_only, market)


# ---------------------------------------------------------------------------
# Tool: get_accumulation_stocks
# ---------------------------------------------------------------------------
def _sync_get_accumulation_stocks(
    sharia_only: bool = False,
    market: Optional[str] = None,
) -> Dict[str, Any]:
    eff_mkt = _resolve_effective_market(market=market)
    ui_mkt = _ui_market_label(eff_mkt)
    currency = _currency_for_market(eff_mkt)

    if eff_mkt != "EGX":
        cfg = _reg_get_market_config(eff_mkt)
        sb_sa = _get_sb_for_market(eff_mkt)
        if sb_sa is None:
            return _market_unconfigured_error(eff_mkt)

        # 1. Prefer stock_scans_summary ONLY when it has an `exchange` column (preventing TADAWUL/EGX bleed into GCC/Metals),
        #    for TADAWUL on dedicated SAUDI_SUPABASE, or in non-live mock unit tests.
        summary_cols = _get_saudi_table_columns("stock_scans_summary", sb_sa)
        has_summary_exchange = bool(summary_cols and "exchange" in summary_cols)
        can_query_summary = (
            has_summary_exchange
            or not _is_real_saudi_sb(sb_sa)
            or (eff_mkt == "TADAWUL" and summary_cols is not None and sb_sa is not _get_sb())
        )
        if can_query_summary:
            try:
                desired_sum = [
                    "symbol", "scan_date", "acc_score", "dist_score",
                    "wyckoff_phase", "vol_ratio", "signal", "consecutive_acc_days",
                ]
                sum_sel = (
                    ",".join([c for c in desired_sum if c in summary_cols])
                    if summary_cols is not None
                    else ",".join(desired_sum)
                )
                exch_filter = (
                    eff_mkt
                    if (eff_mkt != "TADAWUL" or has_summary_exchange or not _is_real_saudi_sb(sb_sa))
                    else None
                )
                latest_sa_scan = _get_latest_table_date(
                    sb_sa, "stock_scans_summary", "scan_date", exchange=exch_filter
                )
                q_sum = (
                    sb_sa.from_("stock_scans_summary")
                    .select(sum_sel)
                    .not_.is_("acc_score", "null")
                    .gte("acc_score", 50)
                    .neq("wyckoff_phase", "distribution")
                )
                if exch_filter:
                    q_sum = q_sum.eq("exchange", exch_filter)
                if latest_sa_scan:
                    q_sum = q_sum.eq("scan_date", latest_sa_scan)
                res_sum = q_sum.order("acc_score", desc=True).limit(30).execute()
                sum_rows = res_sum.data or []

                stocks_sum: List[Dict[str, Any]] = []
                seen_sum = set()
                for r in sum_rows:
                    sym = r.get("symbol")
                    if not sym or sym in seen_sum:
                        continue
                    acc_val = _safe_float(r.get("acc_score")) or 0.0
                    dist_val = _safe_float(r.get("dist_score")) or 0.0
                    phase = str(r.get("wyckoff_phase") or "").lower()
                    if phase == "distribution" or dist_val > acc_val:
                        continue
                    seen_sum.add(sym)
                    stocks_sum.append({
                        "symbol": sym,
                        "market": ui_mkt,
                        "exchange": eff_mkt,
                        "currency": currency,
                        "accumulation_score": acc_val,
                        "distribution_score": dist_val,
                        "wyckoff_phase": r.get("wyckoff_phase") or "تجميع فني محتمل (Accumulation)",
                        "consecutive_acc_days": r.get("consecutive_acc_days") or 1,
                        "date": r.get("scan_date"),
                        "is_sharia_compliant": None,
                    })
                    if len(stocks_sum) >= 10:
                        break

                if stocks_sum:
                    acc_syms = [s["symbol"] for s in stocks_sum]
                    names_map = _fetch_saudi_names_map(sb_sa, acc_syms, exchange=eff_mkt)
                    raw_vol_ratios = {
                        r.get("symbol"): _safe_float(r.get("vol_ratio"))
                        for r in sum_rows
                        if r.get("symbol")
                    }
                    ti_map: Dict[str, Dict[str, Any]] = {}
                    try:
                        ti_cols_str, order_col = _saudi_ti_select_and_order(sb_sa)
                        res_ti = (
                            sb_sa.from_("stock_technical_indicators")
                            .select(ti_cols_str)
                            .eq("exchange", eff_mkt)
                            .in_("symbol", acc_syms)
                            .order(order_col, desc=True)
                            .limit(len(acc_syms) * 3)
                            .execute()
                        )
                        for row in (res_ti.data or []):
                            s_sym = row.get("symbol")
                            if s_sym and s_sym not in ti_map:
                                ti_map[s_sym] = row
                    except Exception:
                        pass

                    has_temporal_gap_sa = False
                    for s in stocks_sum:
                        s_sym = s["symbol"]
                        ti = ti_map.get(s_sym, {})
                        close = _safe_price(ti.get("close"))
                        change_pct = _safe_float(ti.get("change_pct"))
                        rsi = _safe_float(ti.get("rsi_14"))
                        bb_low = _safe_price(ti.get("bb_lower"))
                        bb_up = _safe_price(ti.get("bb_upper"))
                        s1, r1, s2_san, r2_san = _sanitize_support_resistance_levels(
                            close,
                            bb_low,
                            bb_up,
                            bb_low=bb_low,
                            bb_up=bb_up,
                            atr=_safe_price(ti.get("atr_14")),
                        )
                        if change_pct is not None and change_pct > 0 and rsi is not None and 45 <= rsi <= 68:
                            verdict = "🟢 إيجابي / فرصة جيدة"
                        elif (change_pct is not None and change_pct < -2) or (rsi is not None and rsi > 75):
                            verdict = "🔴 سلبي / مخاطرة مرتفعة"
                        else:
                            verdict = "🟡 حيادي للمراقبة"

                        nm = names_map.get(s_sym, {})
                        clean_name = (
                            nm.get("name_ar")
                            or _alias_name_for_symbol(s_sym, eff_mkt)
                            or nm.get("name")
                            or s_sym
                        ).split(",")[0].strip()

                        ti_date_sa = str(ti.get("date") or ti.get("updated_at") or "")[:10]
                        scan_dt_sa = str(s.get("date") or "")[:10]
                        if scan_dt_sa and ti_date_sa and scan_dt_sa < ti_date_sa:
                            has_temporal_gap_sa = True
                        ti_rvol_sa = _safe_float(ti.get("r_vol"))
                        rv_sa_acc = resolve_intraday_r_vol(ti_rvol_sa, ti_date_sa, exchange=eff_mkt)
                        eff_rvol_sa = (
                            rv_sa_acc["effective_r_vol"]
                            if rv_sa_acc["effective_r_vol"] is not None
                            else raw_vol_ratios.get(s_sym)
                        )

                        s["name"] = clean_name
                        s["name_ar"] = clean_name
                        s["close"] = close
                        s["change_pct"] = change_pct
                        s["rsi_14"] = rsi
                        s["r_vol"] = eff_rvol_sa
                        if rv_sa_acc["is_intraday_adjusted"] and rv_sa_acc.get("r_vol_note_ar"):
                            s["r_vol_raw"] = rv_sa_acc["raw_r_vol"]
                            s["r_vol_mode"] = rv_sa_acc["r_vol_mode"]
                            s["r_vol_note_ar"] = rv_sa_acc["r_vol_note_ar"]
                        s["wyckoff_scan_date"] = scan_dt_sa or None
                        s["price_date"] = ti_date_sa or None
                        s["support_1"] = s1
                        s["resistance_1"] = r1
                        s["support_2"] = s2_san
                        s["resistance_2"] = r2_san
                        s["stop_loss"] = _safe_price(s1 * 0.98) if s1 else None
                        s["king_ai_score"] = _normalize_king_ai_score(ti.get("king_ai_score"))
                        s["verdict"] = verdict

                    out_sum: Dict[str, Any] = {
                        "status": "success",
                        "market": ui_mkt,
                        "exchange": eff_mkt,
                        "currency": currency,
                        "accumulation_stocks": stocks_sum,
                        "stocks": stocks_sum,
                        "data_source": "stock_scans_summary",
                    }
                    if has_temporal_gap_sa:
                        out_sum["scan_temporal_note_ar"] = (
                            "تنبيه توقيت: درجة التجميع (وايكوف) مأخوذة من مسح الإغلاق المكتمل (`wyckoff_scan_date`) "
                            "بينما الأسعار والتغير وRSI والسيولة النسبية من جلسة التداول الأحدث (`price_date`) — "
                            "اذكر التاريخين بوضوح ولا تخلط بينهما."
                        )
                    if sharia_only:
                        out_sum["sharia_note"] = f"تصنيف الشريعة لأسهم {cfg.name_ar} قيد الإضافة؛ تم عرض أعلى أسهم التجميع المتاحة."
                    return out_sum
            except Exception:
                pass

        # 2. Fallback to computed CMF & relative volume accumulation from OHLCV bars
        snap = _get_saudi_computed_market_indicators(sb_sa, lookback_days=22, exchange=eff_mkt)
        acc_candidates = []
        for r in snap:
            cmf = float(r.get("cmf_20") or 0.0)
            r_vol = float(r.get("r_vol") or 1.0)
            chg = float(r.get("change_pct") or 0.0)
            rsi = float(r.get("rsi_14") or 50.0)
            # Institutional accumulation proxy: positive money flow + volume expansion without blowoff
            if cmf >= 0.04 and chg >= -2.5 and rsi <= 72.0:
                score = min(98.0, round(50.0 + cmf * 150.0 + max(r_vol - 1.0, 0.0) * 15.0, 1))
                acc_candidates.append((score, r))

        acc_candidates.sort(key=lambda item: item[0], reverse=True)
        top_items = acc_candidates[:10]
        names_map = _fetch_saudi_names_map(sb_sa, [r["symbol"] for _, r in top_items], exchange=eff_mkt)
        stocks = []
        for acc_score, r in top_items:
            sym = r["symbol"]
            nm = names_map.get(sym, {})
            clean_name = (nm.get("name_ar") or _alias_name_for_symbol(sym, eff_mkt) or nm.get("name") or sym).split(",")[0].strip()
            close = r.get("close")
            chg = r.get("change_pct")
            rsi = r.get("rsi_14")
            verdict = (
                "🟢 إيجابي / فرصة جيدة"
                if (chg is not None and chg > 0 and rsi is not None and 45 <= rsi <= 68)
                else "🟡 حيادي للمراقبة"
            )
            stocks.append({
                "symbol": sym,
                "market": ui_mkt,
                "exchange": eff_mkt,
                "currency": currency,
                "name": clean_name,
                "name_ar": clean_name,
                "accumulation_score": acc_score,
                "cmf_20": r.get("cmf_20"),
                "r_vol": r.get("r_vol"),
                "wyckoff_phase": "تجميع فني محتمل (CMF & Volume Accumulation)",
                "close": close,
                "change_pct": chg,
                "rsi_14": rsi,
                "support_1": r.get("support_1"),
                "resistance_1": r.get("resistance_1"),
                "support_2": r.get("support_2"),
                "resistance_2": r.get("resistance_2"),
                "stop_loss": r.get("stop_loss"),
                "king_ai_score": _normalize_king_ai_score(r.get("king_ai_score")),
                "verdict": verdict,
                "date": r.get("date"),
                "is_sharia_compliant": None,
            })

        return {
            "status": "success",
            "market": ui_mkt,
            "exchange": eff_mkt,
            "currency": currency,
            "accumulation_stocks": stocks,
            "stocks": stocks,
            "data_source": "computed_from_ohlcv_cmf",
        }

    # ── EGX (preserved existing logic) ───────────────────────────────────────
    sb = _get_sb()
    try:
        latest_scan_date = _get_latest_table_date(sb, "stock_scans_summary", "scan_date", exchange=None)
        query = (
            sb.from_("stock_scans_summary")
            .select("symbol,scan_date,acc_score,dist_score,wyckoff_phase,vol_ratio,signal,consecutive_acc_days")
            .gte("acc_score", 50)
            .neq("wyckoff_phase", "distribution")
        )
        if latest_scan_date:
            query = query.eq("scan_date", latest_scan_date)
        if sharia_only and SHARIA_SET:
            query = query.in_("symbol", sorted(SHARIA_SET))
        res = query.order("acc_score", desc=True).limit(30).execute()
        rows = res.data or []
    except Exception as e:
        return {"status": "error", "message": f"تعذر جلب أسهم التجميع: {str(e)}"}

    stocks = []
    seen = set()
    for r in rows:
        sym = r.get("symbol")
        if not sym or sym in seen:
            continue
        acc_val = _safe_float(r.get("acc_score")) or 0.0
        dist_val = _safe_float(r.get("dist_score")) or 0.0
        phase = str(r.get("wyckoff_phase") or "").lower()
        if phase == "distribution" or dist_val > acc_val:
            continue
        seen.add(sym)

        if sharia_only and not is_sharia_compliant(sym, market="EGX"):
            continue

        stocks.append({
            "symbol": sym,
            "market": "EGX",
            "exchange": "EGX",
            "currency": _reg_currency_for_symbol(sym, "EGX"),
            "accumulation_score": _safe_float(r.get("acc_score")),
            "distribution_score": _safe_float(r.get("dist_score")),
            "wyckoff_phase": r.get("wyckoff_phase") or "تجميع فني محتمل (Accumulation)",
            "consecutive_acc_days": r.get("consecutive_acc_days") or 1,
            "date": r.get("scan_date"),
            "wyckoff_scan_date": str(r.get("scan_date") or "")[:10] or None,
            "r_vol": _safe_float(r.get("vol_ratio")),
            "is_sharia_compliant": is_sharia_compliant(sym, market="EGX"),
        })
        if len(stocks) >= 10:
            break

    has_temporal_gap_egx = False
    acc_symbols = [s["symbol"] for s in stocks]
    if acc_symbols:
        try:
            res_ti = (
                sb.from_("stock_technical_indicators")
                .select("symbol,close,change_pct,rsi_14,r_vol,atr_14,bb_lower,bb_upper,king_ai_score,egx_ai_score,date")
                .eq("exchange", "EGX")
                .in_("symbol", acc_symbols)
                .order("date", desc=True)
                .limit(len(acc_symbols) * 3)
                .execute()
            )
            ti_map = {}
            for row in (res_ti.data or []):
                s_sym = row.get("symbol")
                if s_sym not in ti_map:
                    ti_map[s_sym] = row
            for s in stocks:
                s_sym = s["symbol"]
                ti = ti_map.get(s_sym, {})
                close = _safe_price(ti.get("close"))
                change_pct = _safe_float(ti.get("change_pct"))
                rsi = _safe_float(ti.get("rsi_14"))
                bb_low = _safe_price(ti.get("bb_lower"))
                bb_up = _safe_price(ti.get("bb_upper"))
                s1, r1, s2_san, r2_san = _sanitize_support_resistance_levels(
                    close,
                    bb_low,
                    bb_up,
                    bb_low=bb_low,
                    bb_up=bb_up,
                    atr=_safe_price(ti.get("atr_14")),
                )

                if change_pct is not None and change_pct > 0 and rsi is not None and 45 <= rsi <= 68:
                    verdict = "🟢 إيجابي / فرصة جيدة"
                elif (change_pct is not None and change_pct < -2) or (rsi is not None and rsi > 75):
                    verdict = "🔴 سلبي / مخاطرة مرتفعة"
                else:
                    verdict = "🟡 حيادي للمراقبة"

                stock_name_ar = _alias_name_for_symbol(s_sym, market="EGX")
                clean_name = (stock_name_ar or s_sym).split(",")[0].strip()

                ti_date_egx = str(ti.get("date") or "")[:10]
                scan_dt_egx = str(s.get("wyckoff_scan_date") or "")[:10]
                if scan_dt_egx and ti_date_egx and scan_dt_egx < ti_date_egx:
                    has_temporal_gap_egx = True
                rv_egx_acc = resolve_intraday_r_vol(_safe_float(ti.get("r_vol")), ti_date_egx, exchange="EGX")
                eff_rvol_egx = (
                    rv_egx_acc["effective_r_vol"]
                    if rv_egx_acc["effective_r_vol"] is not None
                    else s.get("r_vol")
                )

                s["name"] = clean_name
                s["name_ar"] = clean_name
                s["close"] = close
                s["change_pct"] = change_pct
                s["rsi_14"] = rsi
                s["r_vol"] = eff_rvol_egx
                if rv_egx_acc["is_intraday_adjusted"] and rv_egx_acc.get("r_vol_note_ar"):
                    s["r_vol_raw"] = rv_egx_acc["raw_r_vol"]
                    s["r_vol_mode"] = rv_egx_acc["r_vol_mode"]
                    s["r_vol_note_ar"] = rv_egx_acc["r_vol_note_ar"]
                s["price_date"] = ti_date_egx or None
                s["support_1"] = s1
                s["resistance_1"] = r1
                s["support_2"] = s2_san
                s["resistance_2"] = r2_san
                s["stop_loss"] = _safe_price(s1 * 0.98) if s1 else None
                s["king_ai_score"] = _normalize_king_ai_score(ti.get("king_ai_score"))
                s["egx_ai_score"] = _normalize_king_ai_score(ti.get("egx_ai_score"))
                s["verdict"] = verdict
        except Exception:
            pass

    _enrich_egx_scan_primary_levels(sb, stocks, ti_map if acc_symbols and "ti_map" in locals() else {})
    _annotate_stale_quotes(stocks, "EGX")
    rights_contexts = rights_price_contexts([
        {**row, "date": row.get("price_date")} for row in stocks
    ])
    for row in stocks:
        ctx = rights_contexts.get(row["symbol"])
        if ctx:
            apply_rights_price_context(row, ctx)
            row["verdict"] = "تغير أساس السعر؛ لا يُصنف من الفرق الخام"
            row["indicator_price_basis_verified"] = False
    out_egx: Dict[str, Any] = {
        "status": "success",
        "market": ui_mkt,
        "exchange": "EGX",
        "currency": currency,
        "accumulation_stocks": stocks,
        "coverage_note_ar": "التجميع الفني مؤشر من السعر والحجم، لا يثبت هوية مشترين مؤسسيين. غياب السهم عن النتائج لا ينفي التجميع. اذكر تاريخ المسح وحدوده وافصل بين التجميع وإشارات التداول.",
        "stocks": stocks,
    }
    if has_temporal_gap_egx:
        out_egx["scan_temporal_note_ar"] = (
            "تنبيه توقيت: درجة التجميع (وايكوف) مأخوذة من مسح الإغلاق المكتمل (`wyckoff_scan_date`) "
            "بينما الأسعار والتغير وRSI والسيولة النسبية من جلسة التداول الأحدث (`price_date`) — "
            "اذكر التاريخين بوضوح ولا تخلط بينهما."
        )
    return out_egx


async def execute_get_accumulation_stocks(
    sharia_only: bool = False,
    market: Optional[str] = None,
) -> Dict[str, Any]:
    return await _run_sync_tool(_sync_get_accumulation_stocks, sharia_only, market)


# ---------------------------------------------------------------------------
def _grounded_disclosure_for_chat(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Expose only verified filing provenance, never the raw or historical URL/metadata."""
    from scripts.disclosures.grounded_sources import official_url

    metadata = row.get("metadata")
    meta = metadata.get("grounded_disclosure") if isinstance(metadata, dict) else None
    if not isinstance(meta, dict) or meta.get("status") != "verified":
        return None
    url = meta.get("source_url")
    if not official_url(url):
        return None
    clean = {key: value for key, value in row.items() if key not in ("metadata", "raw_content")}
    facts = meta.get("facts") or meta.get("evidence") or {}
    # Validate the official source above before exposing the platform PDF proxy.
    try:
        disclosure_id = str(UUID(str(row.get("id") or "")))
    except (ValueError, TypeError, AttributeError):
        disclosure_id = None
    clean.update(
        source_url=f"https://egxbots.com/api/disclosures/pdf/{disclosure_id}" if disclosure_id else url,
        official_source_url=url,
        transaction_status=meta.get("transaction_status"),
        transaction_date=meta.get("transaction_date"),
        quantity=meta.get("quantity"),
        unit=meta.get("unit"),
        evidence={
            key: {"page": rec.get("page"), "quote": str(rec.get("quote", ""))[:700]}
            for key, rec in list(facts.items())[:16] if isinstance(rec, dict)
        } if isinstance(facts, dict) else {},
    )
    scope = meta.get("manual_review_scope")
    if scope in ("decisions_only", "primary_attachment_only"):
        clean["review_scope"] = scope
        clean["coverage_warning"] = (
            "Verified decisions only; financial/audit tables not fully reviewed."
            if scope == "decisions_only" else
            "Verified primary attachment only; companion filings not fully summarized."
        )
    # Show the actual reviewed archive source as well as the canonical EGX URL.
    # Only expose the trusted same-announcement mirror filename.
    mirror = meta.get("mirror_url")
    announcement = str(meta.get("announcement_id") or "")
    symbol = str(row.get("symbol") or "")
    published = str(row.get("disclosure_date") or "")[:10]
    if (isinstance(mirror, str) and announcement.startswith("egx:")
            and announcement[4:].isdigit() and published and symbol):
        from urllib.parse import urlsplit
        try:
            m = urlsplit(mirror)
            parts = m.path.split("/")
            filename_prefix = f"{published}_{announcement[4:]}_"
            if (m.scheme == "https" and m.netloc == "foudalens.com" and not m.query and not m.fragment
                    and len(parts) == 5 and parts[1] == "disclosures" and parts[2] == symbol + ".CA"
                    and parts[4].startswith(filename_prefix) and parts[4].endswith(".pdf")
                    and parts[4][len(filename_prefix):-4].isdigit()):
                clean["mirror_source_url"] = mirror
                clean["source_provider"] = "FoudaLens (أرشيف مرفق البورصة)"
        except ValueError:
            pass
    link = meta.get("event_link")
    if (isinstance(link, dict) and link.get("kind") == "transition"
            and isinstance(link.get("previous_id"), str) and link["previous_id"]
            and link.get("previous_status") in ("requested", "planned")
            and link.get("status") in ("executed", "cancelled")
            and link.get("status") == meta.get("transaction_status")
            and link.get("previous_source_url") != url and official_url(link.get("previous_source_url"))):
        clean["event_link"] = {key: link.get(key) for key in (
            "kind", "previous_id", "previous_status", "status", "previous_source_url", "previous_disclosure_date",
        )}
    return clean


# Tool: get_news
# ---------------------------------------------------------------------------
def _sync_get_news(
    symbols: Optional[List[str]] = None,
    market: Optional[str] = None,
) -> Dict[str, Any]:
    eff_mkt = _resolve_effective_market(market=market, symbols=symbols)
    ui_mkt = _ui_market_label(eff_mkt)
    currency = _currency_for_market(eff_mkt)

    if eff_mkt != "EGX":
        cfg = _reg_get_market_config(eff_mkt)
        sb_sa = _get_sb_for_market(eff_mkt)
        if sb_sa is None:
            return _market_unconfigured_error(eff_mkt)
        # Check whether news/disclosures tables exist before querying (avoid SELECT *)
        desired_news_cols = [
            "symbol", "company_name", "title", "summary", "ai_summary",
            "sentiment", "sentiment_score", "news_count", "headlines", "sources",
            "date", "disclosure_date", "published_at", "source_url", "exchange",
        ]
        news_tbl = None
        news_tbl_cols = None
        for cand_tbl in ("market_news", "stock_news_sentiment"):
            cset = _get_saudi_table_columns(cand_tbl, sb_sa)
            if cset is not None:
                news_tbl = cand_tbl
                news_tbl_cols = cset
                break
        news_items: List[Dict[str, Any]] = []
        if news_tbl and news_tbl_cols:
            try:
                sel_cols = ",".join([c for c in desired_news_cols if c in news_tbl_cols]) or "symbol,date"
                q = sb_sa.from_(news_tbl).select(sel_cols)
                if "exchange" in news_tbl_cols:
                    q = q.eq("exchange", eff_mkt)
                if symbols:
                    mkt_syms = _group_symbols_by_exchange(symbols).get(eff_mkt, [])
                    if mkt_syms:
                        q = q.in_("symbol", mkt_syms[:10])
                order_field = (
                    "published_at" if "published_at" in news_tbl_cols
                    else ("disclosure_date" if "disclosure_date" in news_tbl_cols
                          else ("date" if "date" in news_tbl_cols else None))
                )
                if order_field:
                    q = q.order(order_field, desc=True)
                res = q.limit(10).execute()
                news_items = res.data or []
            except Exception:
                news_items = []
        out: Dict[str, Any] = {
            "status": "success",
            "market": ui_mkt,
            "exchange": eff_mkt,
            "currency": currency,
            "count": len(news_items),
            "news": news_items,
        }
        if not news_items:
            site_hint = f" عبر {cfg.official_site}" if cfg.official_site else ""
            out["note"] = (
                f"أخبار وإفصاحات {cfg.name_ar} ({ui_mkt}) غير مخزنة حالياً في قاعدة البيانات. "
                f"يمكن للمستخدم متابعة الإفصاحات الرسمية{site_hint} بينما نواصل تغطية التحليل الفني والأسعار لـ{cfg.name_ar}."
            )
        return out

    # ── EGX: query egx_disclosures + stock_news_sentiment cleanly ────────────
    sb = _get_sb()
    news_items = []
    egx_syms, _ = _split_symbols_by_market(symbols)
    grounded_only = os.getenv("EGX_GROUNDED_DISCLOSURES_CHAT", "off") == "verified"
    projection = "id,symbol,company_name,disclosure_type,disclosure_date,title,ai_summary,sentiment,source_url"
    if grounded_only:
        projection += ",metadata"
    try:
        q_disc = (
            sb.from_("egx_disclosures")
            .select(projection)
            .order("disclosure_date", desc=True)
            .limit(8)
        )
        if egx_syms:
            q_disc = q_disc.in_("symbol", egx_syms[:10])
        if grounded_only:
            q_disc = q_disc.eq("metadata->grounded_disclosure->>status", "verified")
        res = q_disc.execute()
        disc_rows = res.data or []
        if grounded_only:
            for row in disc_rows:
                filing = _grounded_disclosure_for_chat(row)
                if filing is None:
                    continue
                # Do not infer sentiment from the headline or price reaction for filings.
                news_items.append({
                    "symbol": filing.get("symbol"),
                    "company_name": filing.get("company_name"),
                    "title": filing.get("title"),
                    "summary": filing.get("ai_summary"),
                    "type": filing.get("disclosure_type"),
                    "date": filing.get("disclosure_date"),
                    "source_url": filing["source_url"],
                    "official_source_url": filing["official_source_url"],
                    "source_kind": "verified_disclosure",
                    "transaction_status": filing.get("transaction_status"),
                    "transaction_date": filing.get("transaction_date"),
                    "quantity": filing.get("quantity"),
                    "unit": filing.get("unit"),
                    "evidence": filing["evidence"],
                })
        else:
            disc_syms = list({str(r.get("symbol") or "").strip().upper() for r in disc_rows if r.get("symbol")})
            tech_by_sym: Dict[str, Dict[str, Any]] = {}
            if disc_syms:
                try:
                    t_res = (
                        sb.from_("stock_technical_indicators")
                        .select("symbol,change_pct,r_vol")
                        .in_("symbol", disc_syms[:12])
                        .limit(12)
                        .execute()
                    )
                    for tr in (t_res.data or []):
                        ts = str(tr.get("symbol") or "").strip().upper()
                        if ts:
                            tech_by_sym[ts] = tr
                except Exception:
                    tech_by_sym = {}
            from api.corporate_events_engine import classify_event_reality_check
            for r in disc_rows:
                sym_r = str(r.get("symbol") or "").strip().upper()
                t_info = tech_by_sym.get(sym_r) or {}
                rc = classify_event_reality_check(
                    sentiment=r.get("sentiment"),
                    action_type=r.get("action_type"),
                    title=r.get("title"),
                    change_pct=t_info.get("change_pct"),
                    r_vol=t_info.get("r_vol"),
                )
                item_out: Dict[str, Any] = {
                    "symbol": r.get("symbol"),
                    "company_name": r.get("company_name"),
                    "title": r.get("title"),
                    "summary": r.get("ai_summary"),
                    "sentiment": r.get("sentiment"),
                    "type": r.get("disclosure_type"),
                    "date": r.get("disclosure_date"),
                    "source_url": r.get("source_url"),
                }
                if rc:
                    item_out["reality_check"] = rc
                news_items.append(item_out)
    except Exception:
        pass

    if not news_items:
        try:
            q_sent = (
                sb.from_("stock_news_sentiment")
                .select("symbol,date,sentiment_score,news_count,headlines,sources")
                .eq("exchange", "EGX")
                .order("date", desc=True)
                .limit(6)
            )
            if egx_syms:
                q_sent = q_sent.in_("symbol", egx_syms[:10])
            res_s = q_sent.execute()
            for r in (res_s.data or []):
                raw_headlines = r.get("headlines")
                headlines = [
                    h.strip() for h in raw_headlines
                    if isinstance(h, str) and h.strip()
                ] if isinstance(raw_headlines, list) else []
                if not headlines:
                    continue  # Zero-news aggregation buckets are not news items.
                # This table stores capture-day aggregates, not publication dates.
                # Preserve historical DB values but never imply a current sentiment.
                news_items.append({
                    "symbol": r.get("symbol"),
                    "title": headlines[0],
                    "headlines": headlines[:3],
                    "record_date": r.get("date"),
                    "publication_date": None,
                    "publication_date_verified": False,
                    "sentiment_score": None,
                    "sentiment_status": "unavailable",
                    "source_kind": "press_news_undated",
                    "freshness": "unknown",
                })
        except Exception:
            pass

    return {
        "status": "success",
        "market": ui_mkt,
        "exchange": "EGX",
        "currency": currency,
        "count": len(news_items),
        "news": news_items,
        **({
            "verified_disclosures_only": True,
            "note": "Press headlines are not evidence of an official disclosure or a completed transaction.",
        } if grounded_only else {}),
    }


async def execute_get_news(
    symbols: Optional[List[str]] = None,
    market: Optional[str] = None,
) -> Dict[str, Any]:
    return await _run_sync_tool(_sync_get_news, symbols, market)


# ---------------------------------------------------------------------------
# Tool: get_comparison
# ---------------------------------------------------------------------------
def _sync_get_comparison(symbols: List[str]) -> Dict[str, Any]:
    grouped = _group_symbols_by_exchange(symbols)
    if not grouped:
        return {"status": "error", "message": "لم يتم تحديد رموز أسهم صالحة للمقارنة"}

    if sum(map(len, grouped.values())) < 2:
        return {"status": "error", "message": "المقارنة تحتاج سهمين مختلفين على الأقل."}
    stock_res = _sync_get_stock(symbols)
    stocks = [dict(row) for row in stock_res.get("stocks", []) if isinstance(row, dict)]
    expected = {(exch, sym) for exch, syms in grouped.items() for sym in syms}
    priced = {
        (_normalize_market_code(row.get("exchange") or row.get("market")), str(row.get("symbol") or "").upper()):
            (row.get("quote_observed_session") if row.get("live_quote_available") else _session_day(row))
        for row in stocks if (_safe_price(row.get("close")) or 0) > 0
    }
    missing = sorted(f"{exch}:{sym}" for exch, sym in expected - priced.keys())
    undated = sorted(f"{exch}:{sym}" for (exch, sym), day in priced.items() if not day)
    dates = sorted({day for day in priced.values() if day})
    stale = sorted(str(row["symbol"]) for row in stocks if row.get("symbol") and row.get("data_is_stale"))
    warnings = list(stock_res.get("warnings") or [])
    limitations = []
    if missing:
        limitations.append("سعر غير متاح: " + "، ".join(missing))
    if undated:
        limitations.append("تاريخ الجلسة غير متاح: " + "، ".join(undated))
    if len(dates) > 1:
        limitations.append("الأسعار من جلسات مختلفة: " + "، ".join(dates))
    if stale:
        limitations.append("أسعار قديمة: " + "، ".join(stale))
    if not priced:
        limitations.append("لا توجد أسعار صالحة للمقارنة")
    if grouped.get("EGX") and get_exchange_session_state("EGX")["is_live_session"]:
        unavailable_live = sorted(row["symbol"] for row in stocks if row.get("symbol") and
                                  _normalize_market_code(row.get("exchange") or row.get("market")) == "EGX"
                                  and not row.get("live_quote_available"))
        if unavailable_live:
            limitations.append("لا تتوفر أسعار من المزود أثناء الجلسة لكل الأسهم: " + "، ".join(unavailable_live))
    quote_types = {row.get("price_type") or "saved_snapshot" for row in stocks if row.get("close")}
    if "provider_snapshot" in quote_types and len(quote_types) > 1:
        limitations.append("لا تخلط أسعار المزود أثناء التداول مع أسعار الجلسات المخزنة")
    currencies = sorted({str(row["currency"]) for row in stocks if row.get("currency")})
    if len(currencies) > 1:
        warnings.append("الأسعار بعملات مختلفة؛ لا تقارن مبالغها مباشرة.")
    try:
        fv_map: Dict[Tuple[str, Any], Dict[str, Any]] = {}
        for exch_code, mkt_syms in (grouped.items() if not limitations else ()):
            mkt_syms = [
                sym for sym in mkt_syms if any(
                    row.get("symbol") == sym
                    and _normalize_market_code(row.get("exchange") or row.get("market")) == exch_code
                    and row.get("fair_value") is None for row in stocks
                )
            ]
            if not mkt_syms:
                continue
            ui_code = _ui_market_label(exch_code)
            fv_res = _sync_get_fair_value(
                symbols=mkt_syms,
                mode="specific_stocks",
                limit=len(mkt_syms) + 2,
                market=ui_code,
            )
            for it in (fv_res.get("fair_value_stocks") or []):
                if isinstance(it, dict) and it.get("symbol"):
                    fv_map[(str(it["symbol"]).upper(), it.get("market") or ui_code)] = it

        for row in stocks:
            fv_item = fv_map.get((str(row.get("symbol") or "").upper(), row.get("market")))
            if row.get("fair_value") is not None:
                row["upside_pct"] = row.get("valuation_upside_pct")
            elif fv_item:
                fv_price = _safe_price(fv_item.get("current_price"))
                if fv_price == _safe_price(row.get("close")) and _session_day(fv_item) == _session_day(row):
                    row["fair_value"] = fv_item.get("fair_value")
                    row["upside_pct"] = fv_item.get("upside_pct")
                    row["valuation_status"] = fv_item.get("status_ar") or fv_item.get("status")
    except Exception:
        pass

    mkts_present = sorted(list({s.get("market") for s in stocks if s.get("market")}))
    return {
        "status": "success" if not limitations else ("partial" if priced else "no_data"),
        "markets": mkts_present,
        "cross_market": len(mkts_present) > 1,
        "currencies": currencies,
        "stocks": stocks,
        "comparison_ready": not limitations,
        "price_as_of": dates[0] if not limitations and len(dates) == 1 else None,
        "comparison_limitations": limitations,
        "warnings": warnings + limitations,
    }


async def execute_get_comparison(symbols: List[str]) -> Dict[str, Any]:
    return await _run_sync_tool(_sync_get_comparison, symbols)


# ---------------------------------------------------------------------------
# Tool: get_fair_value
# ---------------------------------------------------------------------------
def _publish_fair_value_fields(value: float, facts: Dict[str, Any], gap: Dict[str, Any]) -> Dict[str, Any]:
    if facts["valuation_quality"] == "fundamental":
        return {"fair_value": value, **gap}
    return {
        "fair_value": None,
        "upside_pct": None,
        "technical_benchmark": value if facts["valuation_quality"] == "technical_only" else None,
    }


def _egx_valuation_close_confirmed(
    sb: Any, symbol: str, day: Optional[str], price: float, bars: List[Dict[str, Any]],
) -> bool:
    """Only a close-job certificate for the exact saved EGX bar can label it a close."""
    if not day:
        return False
    from api.agentic_chat.session_screen import post_close_row, strict_date
    from api.egx_trading_calendar import is_egx_session
    from api.recommendation_freshness import close_quote_health, load_current_close_quote_evidence

    matching = [row for row in bars if row.get("date") == day]
    if len(matching) != 1 or not is_egx_session(strict_date(day)):
        return False
    row = matching[0]
    if (
        row.get("symbol") != symbol or row.get("exchange") != "EGX"
        or _safe_price(row.get("close")) != price or not post_close_row(row, "EGX", day)
    ):
        return False
    evidence = load_current_close_quote_evidence(sb, day)
    return close_quote_health(row, symbol, day, evidence, require_trading=True) == "verified"


def _sync_get_fair_value(
    symbols: Optional[List[str]] = None,
    mode: str = "screen_undervalued",
    sharia_only: bool = False,
    limit: int = 10,
    market: Optional[str] = None,
) -> Dict[str, Any]:
    eff_mkt = _resolve_effective_market(market=market, symbols=symbols)
    ui_mkt = _ui_market_label(eff_mkt)
    currency = _currency_for_market(eff_mkt)

    if eff_mkt == "COMMODITIES":
        return {
            "status": "not_applicable",
            "market": ui_mkt,
            "exchange": "COMMODITIES",
            "currency": currency,
            "count": 0,
            "stocks": [],
            "message": (
                "لا يوجد نموذج «قيمة عادلة مالية» للسلع والمعادن العالمية (الذهب والفضة) "
                "لأنها ليست شركات ذات أرباح أو قيمة دفترية — يعتمد تحليلها على الاتجاه الفني والمستويات ومونت كارلو."
            ),
        }

    if eff_mkt != "EGX":
        cfg = _reg_get_market_config(eff_mkt)
        sb_sa = _get_sb_for_market(eff_mkt)
        if sb_sa is None:
            return _market_unconfigured_error(eff_mkt)

        rows: List[Dict[str, Any]] = []
        mkt_syms = _group_symbols_by_exchange(symbols).get(eff_mkt, []) if symbols else []
        eff_limit_other = max(int(limit or 10), min(len(mkt_syms), 25)) if mkt_syms else int(limit or 10)
        try:
            ti_cols_str, order_col = _saudi_ti_select_and_order(sb_sa)
            ti_cols = set(ti_cols_str.split(","))
            q = (
                sb_sa.from_("stock_technical_indicators")
                .select(ti_cols_str)
                .eq("exchange", eff_mkt)
            )
            if mkt_syms:
                q = q.in_("symbol", mkt_syms)
            elif "date" in ti_cols:
                ld = _get_latest_table_date(sb_sa, "stock_technical_indicators", "date", eff_mkt)
                if ld:
                    q = q.eq("date", ld)
            scan_row_cap = max(50, len(mkt_syms) * 3) if mkt_syms else 320
            res = q.order(order_col, desc=True).limit(scan_row_cap).execute()
            rows = res.data or []
        except Exception:
            rows = []

        if not rows:
            if mkt_syms:
                ohlcv_map = _fetch_saudi_ohlcv_for_symbols(sb_sa, mkt_syms, limit_per_sym=60, exchange=eff_mkt)
                for s_sym in mkt_syms:
                    calc = _compute_indicators_from_price_rows(ohlcv_map.get(s_sym, []))
                    if calc:
                        calc["symbol"] = s_sym
                        rows.append(calc)
            else:
                rows = _get_saudi_computed_market_indicators(sb_sa, lookback_days=22, exchange=eff_mkt)

        fv_syms_sa = [r.get("symbol") for r in rows[:320] if r.get("symbol")]
        names_map = _fetch_saudi_names_map(sb_sa, fv_syms_sa, exchange=eff_mkt)
        fv_fund_sa: Dict[str, Dict[str, Any]] = {}
        if fv_syms_sa:
            try:
                f_res_sa = (
                    sb_sa.from_("stock_fundamentals")
                    .select("symbol,data,updated_at")
                    .eq("exchange", eff_mkt)
                    .in_("symbol", fv_syms_sa)
                    .limit(len(fv_syms_sa) + 5)
                    .execute()
                )
                for fr in (f_res_sa.data or []):
                    if isinstance(fr, dict) and fr.get("symbol") and isinstance(fr.get("data"), dict):
                        fv_fund_sa[str(fr["symbol"]).upper()] = {**fr["data"], "fundamentals_updated_at": fr.get("updated_at")}
            except Exception:
                pass
        items = []
        seen = set()
        for r in rows:
            sym = r.get("symbol")
            if not sym or sym in seen:
                continue
            seen.add(sym)

            close = _safe_price(r.get("close"))
            if not close or close <= 0:
                continue

            vwap = _safe_price(r.get("vwap_20"))
            ema = _safe_price(r.get("ema_50"))
            ema200_sa = _safe_price(r.get("ema_200"))
            fair_value, fv_model, fv_extra = _compute_fundamental_fair_value(
                close,
                vwap,
                ema,
                fv_fund_sa.get(str(sym).upper()),
                market=eff_mkt,
                symbol=str(sym),
                ema_200=ema200_sa,
            )
            loss_making_sa = bool(fv_extra.get("is_loss_making") or fv_extra.get("loss_making_discount_applied"))
            gap_info = _build_fair_value_gap(close, fair_value, is_loss_making=loss_making_sa)
            upside = gap_info["upside_pct"]
            nm = names_map.get(sym, {})
            clean_name = (nm.get("name_ar") or _alias_name_for_symbol(sym, eff_mkt) or nm.get("name") or sym).split(",")[0].strip()
            if loss_making_sa:
                st_code = "overvalued"
                st_ar = "شركة خاسرة — تقييم دفتري مخفّض ⚠️"
            else:
                st_code = "undervalued" if upside >= 15 else ("overvalued" if upside <= -12 else "fair")
                st_ar = "أقل من السعر العادل (رخيص) 🟢" if upside >= 15 else ("أعلى من السعر العادل (متضخم) 🔴" if upside <= -12 else "في النطاق العادل ⚖️")

            items.append({
                "symbol": sym,
                "name": clean_name,
                "market": ui_mkt,
                "exchange": eff_mkt,
                "currency": currency,
                "current_price": close,
                "price_session_date": _session_day(r),
                "final_close_confirmed": False,
                **_publish_fair_value_fields(fair_value, fv_extra, gap_info),
                "status": st_code if fv_extra["valuation_quality"] == "fundamental" else "unrated",
                "status_ar": st_ar if fv_extra["valuation_quality"] == "fundamental" else "لا يوجد تقييم أساسي مدعوم",
                "model": fv_model,
                "is_sharia_compliant": None,
                **fv_extra,
                "graham_gap_ar": _build_graham_gap_ar(close, fv_extra.get("graham_value")),
            })

        if not symbols:
            items = [item for item in items if item["valuation_quality"] == "fundamental"]
        if mode == "screen_undervalued" and not symbols:
            items.sort(key=lambda x: x["upside_pct"], reverse=True)
        elif mode == "screen_overvalued" and not symbols:
            items.sort(key=lambda x: x["upside_pct"], reverse=False)

        out: Dict[str, Any] = {
            "status": "success",
            "market": ui_mkt,
            "exchange": eff_mkt,
            "currency": currency,
            "fair_value_stocks": items[:eff_limit_other],
            "valuation_mode": "specific_stocks" if symbols else mode,
            "price_provenance_note_ar": "تاريخ السعر ليس إثباتًا لإغلاق نهائي؛ اعرضه كسعر مرجعي محفوظ.",
        }
        if sharia_only:
            out["sharia_note"] = f"تصنيف الشريعة لأسهم {cfg.name_ar} قيد الإضافة؛ تم حساب السعر العادل لجميع الأسهم المتاحة."
        return out

    # ── EGX (preserved existing logic) ───────────────────────────────────────
    sb = _get_sb()
    try:
        latest_date = None if symbols else _get_latest_table_date(sb, "stock_technical_indicators", "date", "EGX")
        query = (
            sb.from_("stock_technical_indicators")
            .select("symbol,close,change_pct,vwap_20,ema_50,ema_200,date")
            .eq("exchange", "EGX")
        )
        if latest_date:
            query = query.eq("date", latest_date)
        if symbols:
            clean_syms = [_normalize_symbol(s) for s in symbols if s][:25]
            eff_limit_egx = max(int(limit or 10), len(clean_syms))
            query = query.in_("symbol", clean_syms).order("date", desc=True).limit(max(50, len(clean_syms) * 3))
        else:
            eff_limit_egx = int(limit or 10)
            query = query.order("date", desc=True).limit(320)
        res = query.execute()
        rows = res.data or []
    except Exception as e:
        return {"status": "error", "message": f"تعذر حساب السعر العادل: {str(e)}"}

    fv_syms_egx = list(dict.fromkeys(clean_syms)) if symbols else list(dict.fromkeys(
        str(r.get("symbol")).upper() for r in rows[:320] if r.get("symbol")
    ))
    fv_fund_egx: Dict[str, Dict[str, Any]] = {}
    if fv_syms_egx:
        try:
            f_res_egx = (
                sb.from_("stock_fundamentals")
                .select("symbol,data,updated_at")
                .eq("exchange", "EGX")
                .in_("symbol", fv_syms_egx)
                .limit(len(fv_syms_egx) + 5)
                .execute()
            )
            for fr in (f_res_egx.data or []):
                if isinstance(fr, dict) and fr.get("symbol") and isinstance(fr.get("data"), dict):
                    fv_fund_egx[str(fr["symbol"]).upper()] = {**fr["data"], "fundamentals_updated_at": fr.get("updated_at")}
        except Exception:
            pass

    # For explicit specific-stock queries, run the exact same corporate split detector & 120-session window
    # as get_stock so get_stock.fair_value and get_fair_value.fair_value ALWAYS share one single source of truth.
    split_history_by_sym: Dict[str, List[Dict[str, Any]]] = {}
    if symbols and 0 < len(fv_syms_egx) <= 25:
        try:
            p_hist_res = (
                sb.from_("stock_prices")
                .select("symbol,exchange,date,open,high,low,close,volume,updated_at")
                .eq("exchange", "EGX")
                .in_("symbol", fv_syms_egx)
                .order("date", desc=True)
                .limit(min(3000, len(fv_syms_egx) * 120))
                .execute()
            )
            for pr in (p_hist_res.data or []):
                psym = str(pr.get("symbol") or "").upper()
                if psym:
                    split_history_by_sym.setdefault(psym, []).append(pr)
        except Exception:
            split_history_by_sym = {}

    fair_egx_session = get_exchange_session_state("EGX")
    fair_quotes = _egx_session_quotes(fv_syms_egx) if symbols and fair_egx_session["is_live_session"] else {}
    items = []
    seen = set()
    candidates = list(rows)
    if symbols:
        indicators_seen = {str(row.get("symbol") or "").upper() for row in rows}
        candidates.extend({"symbol": sym} for sym in fv_syms_egx
                          if (sym in split_history_by_sym or sym in fair_quotes) and sym not in indicators_seen)
    for r in candidates:
        sym = r.get("symbol")
        if not sym or sym in seen:
            continue
        seen.add(sym)

        if sharia_only and not is_sharia_compliant(sym, market="EGX"):
            continue

        sym_up = str(sym).upper()
        bars = split_history_by_sym.get(sym_up) or []
        close, _, quote_day = _stock_session_quote(r, bars)
        live = fair_quotes.get(sym_up)
        if live:
            close = live["close"]
        if not close:
            continue

        # The deterministic single-stock answer needs proof; keep this to at
        # most one additional bounded job-row read, never one per screen row.
        final_close_confirmed = bool(
            not live and len(fv_syms_egx) == 1 and symbols
            and _egx_valuation_close_confirmed(sb, sym_up, quote_day, close, bars)
        )
        tech = _indicators_at_quote(r, bars, quote_day)
        vwap = _safe_price(tech.get("vwap_20"))
        ema_raw = _safe_price(tech.get("ema_50"))
        ema200_raw = _safe_price(tech.get("ema_200"))
        ema_adj, ema200_adj, fv_split_factor, _ = _detect_and_adjust_price_split(
            bars,
            ema_raw,
            ema200_raw,
            close,
        )
        ema = ema_adj
        ema200_egx = ema200_adj
        fair_value, fv_model, fv_extra = _compute_fundamental_fair_value(
            close,
            vwap,
            ema,
            fv_fund_egx.get(sym_up),
            market="EGX",
            split_factor=fv_split_factor,
            symbol=str(sym),
            ema_200=ema200_egx,
        )
        loss_making_egx = bool(fv_extra.get("is_loss_making") or fv_extra.get("loss_making_discount_applied"))
        gap_info = _build_fair_value_gap(close, fair_value, is_loss_making=loss_making_egx)
        upside = gap_info["upside_pct"]
        sym_ar, sym_en = _resolve_symbol_display_names(sym, "EGX")
        if loss_making_egx:
            st_code_egx = "overvalued"
            st_ar_egx = "شركة خاسرة — تقييم دفتري مخفّض ⚠️"
        else:
            st_code_egx = "undervalued" if upside >= 15 else ("overvalued" if upside <= -12 else "fair")
            st_ar_egx = "أقل من السعر العادل (رخيص) 🟢" if upside >= 15 else ("أعلى من السعر العادل (متضخم) 🔴" if upside <= -12 else "في النطاق العادل ⚖️")

        items.append({
            "symbol": sym,
            "name": sym_en or sym_ar or sym,
            "name_ar": sym_ar or sym_en or sym,
            "market": "EGX",
            "exchange": "EGX",
            "currency": _reg_currency_for_symbol(sym, "EGX"),
            "current_price": close,
            "date": None if live else quote_day,
            "technical_date": _session_day(tech),
            **(_egx_quote_metadata(live, fair_egx_session) if symbols else {}),
            "price_session_date": None if live else quote_day,
            "final_close_confirmed": final_close_confirmed,
            **_publish_fair_value_fields(fair_value, fv_extra, gap_info),
            "status": st_code_egx if fv_extra["valuation_quality"] == "fundamental" else "unrated",
            "status_ar": st_ar_egx if fv_extra["valuation_quality"] == "fundamental" else "لا يوجد تقييم أساسي مدعوم",
            "model": fv_model,
            "is_sharia_compliant": is_sharia_compliant(sym, market="EGX"),
            **fv_extra,
            "graham_gap_ar": _build_graham_gap_ar(close, fv_extra.get("graham_value")),
        })

    if not symbols:
        items = [item for item in items if item["valuation_quality"] == "fundamental"]
    if mode == "screen_undervalued" and not symbols:
        items.sort(key=lambda x: x["upside_pct"], reverse=True)
    elif mode == "screen_overvalued" and not symbols:
        items.sort(key=lambda x: x["upside_pct"], reverse=False)

    return {
        "status": "success",
        "market": ui_mkt,
        "exchange": "EGX",
        "currency": currency,
        "fair_value_stocks": items[:eff_limit_egx],
        "valuation_mode": "specific_stocks" if symbols else mode,
        "price_provenance_note_ar": (
            "سمِّ السعر إغلاقًا فقط إذا كان final_close_confirmed صحيحًا؛ "
            "تاريخ السعر وحده لا يثبت الإغلاق. ميّز لقطة المزود عن السعر المحفوظ."
        ),
    }


async def execute_get_fair_value(
    symbols: Optional[List[str]] = None,
    mode: str = "screen_undervalued",
    sharia_only: bool = False,
    limit: int = 10,
    market: Optional[str] = None,
) -> Dict[str, Any]:
    return await _run_sync_tool(_sync_get_fair_value, symbols, mode, sharia_only, limit, market)


# ---------------------------------------------------------------------------
# Tool: get_dividends (4-Market Upcoming & Recent Cash Dividend Calendar)
# ---------------------------------------------------------------------------
def _div_market_key(market: Optional[str]) -> str:
    m = str(market or _ACTIVE_MARKET_CTX.get() or "EGX").strip().upper()
    if m in ("TADAWUL", "TASI", "SA", "SAUDI"):
        return "tasi"
    if m in ("QSE", "QE", "QATAR"):
        return "qatar"
    if m in ("DFM", "ADX", "UAE"):
        return "uae"
    return "egx"


def _load_dividends_calendar_cached(market_key: str) -> Dict[str, Any]:
    ck = f"div_cal:{market_key}"
    cached = _get_tool_cached(ck)
    if cached is not None:
        return cached
    try:
        from api.dividends_engine import get_cached_market_dividends
        data = get_cached_market_dividends(market_key)
        if isinstance(data, dict) and data.get("dividends"):
            _set_tool_cached(ck, data)
            return data
    except Exception:
        pass
    return {"market": market_key, "dividends": [], "summary": {}}


def _dividend_entitlement_rule_ar(ex_date: Any, record_date: Any = None, market: str = "EGX") -> str:
    ex_s = str(ex_date or "غير محدد")[:10]
    rec_s = str(record_date or "غير محدد")[:10]
    last_session = ""
    try:
        if _div_market_key(market) == "egx":
            from datetime import date, timedelta
            from api.egx_trading_calendar import is_egx_session
            candidate = date.fromisoformat(ex_s) - timedelta(days=1)
            for _ in range(14):
                if is_egx_session(candidate):
                    last_session = candidate.isoformat()
                    break
                candidate -= timedelta(days=1)
    except (ValueError, TypeError):
        pass
    return (
        f"قاعدة استحقاق الكوبون الحتمية: يوم التداول بدون كوبون (Ex-Date: {ex_s}) هو أول جلسة لا يستحق فيها المشتري الجديد الكوبون؛ "
        + (f"آخر جلسة بحق الكوبون وفق تقويم التداول المصري المتاح: {last_session}. " if last_session else "") +
        f"أما مالك السهم عند إغلاق آخر جلسة تسبق الـ Ex-Date فيستحق الكوبون كاملاً حتى لو باع أسهمه في يوم الـ Ex-Date نفسه ({ex_s}) أو بعده. "
        f"تاريخ التسجيل (Record Date: {rec_s}) تاريخ مقاصة إداري وليس آخر يوم للشراء أو البيع."
    )


def _is_dividend_still_upcoming(item: Dict[str, Any], today_iso: str) -> bool:
    """Return True only when a dividend is upcoming/pending_pay AND its payment/ex date has not already passed."""
    if not isinstance(item, dict) or item.get("status") not in ("upcoming", "pending_pay"):
        return False
    ex_d = str(item.get("ex_date") or "")[:10]
    pay_d = str(item.get("pay_date") or "")[:10]
    if len(pay_d) == 10 and pay_d < today_iso:
        return False
    if len(pay_d) != 10 and len(ex_d) == 10 and ex_d < today_iso:
        return False
    return True


def _lookup_upcoming_dividend(symbol: str, market: Optional[str] = "EGX") -> Optional[Dict[str, Any]]:
    """Fast O(1) cached lookup for a stock's upcoming or pending-pay cash dividend (filtering out already-paid dates)."""
    if not symbol:
        return None
    sym_u = str(symbol).strip().upper().split(".")[0]
    mkey = _div_market_key(market)
    cal = _load_dividends_calendar_cached(mkey)
    today_iso = datetime.now(CAIRO_TZ).date().isoformat()
    for item in cal.get("dividends") or []:
        if str(item.get("symbol") or "").upper() != sym_u:
            continue
        if _is_dividend_still_upcoming(item, today_iso):
            return {
                "symbol": sym_u,
                "exchange": item.get("exchange"),
                "amount": item.get("amount"),
                "currency": item.get("currency"),
                "currency_ar": item.get("currency_ar"),
                "ex_date": item.get("ex_date"),
                "record_date": item.get("record_date"),
                "pay_date": item.get("pay_date"),
                "yield_pct": item.get("yield_pct"),
                "days_until_ex": item.get("days_until_ex"),
                "status": item.get("status"),
                "entitlement_rule_ar": _dividend_entitlement_rule_ar(item.get("ex_date"), item.get("record_date"), mkey),
            }
    return None


def _sync_get_dividends(
    symbols: Optional[List[str]] = None,
    upcoming_only: bool = True,
    limit: int = 15,
    market: Optional[str] = None,
) -> Dict[str, Any]:
    lim = max(1, min(30, int(limit or 15)))
    mkey = _div_market_key(market)
    cal = _load_dividends_calendar_cached(mkey)
    all_rows = cal.get("dividends") or []

    def _with_rule(rows_list: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out_rows = []
        for r in rows_list:
            if not isinstance(r, dict):
                continue
            item = dict(r)
            item["entitlement_rule_ar"] = _dividend_entitlement_rule_ar(r.get("ex_date"), r.get("record_date"), mkey)
            out_rows.append(item)
        return out_rows

    if symbols:
        want = {_normalize_symbol(s) for s in symbols if s}
        matched = [r for r in all_rows if str(r.get("symbol") or "").upper() in want]
        # Cross-market fallback if user asked about a GCC stock while active market is EGX
        if not matched:
            for alt_m in ("tasi", "qatar", "uae", "egx"):
                if alt_m == mkey:
                    continue
                alt_cal = _load_dividends_calendar_cached(alt_m)
                alt_hits = [r for r in (alt_cal.get("dividends") or []) if str(r.get("symbol") or "").upper() in want]
                if alt_hits:
                    matched = alt_hits
                    mkey = alt_m
                    cal = alt_cal
                    break
        return {
            "status": "success",
            "market": mkey.upper(),
            "updated_at": cal.get("updatedAt"),
            "entitlement_rule_general_ar": "مالك السهم عند إغلاق آخر جلسة قبل الـ Ex-Date يستحق الكوبون كاملاً حتى لو باع يوم الـ Ex-Date نفسه أو بعده؛ المشتري يوم Ex-Date لا يستحق.",
            "dividends": _with_rule(matched[:lim]),
            "calendar_url": "/dividends" if mkey == "egx" else f"/dividends/{mkey}",
        }

    today_iso = datetime.now(CAIRO_TZ).date().isoformat()
    filtered = (
        [r for r in all_rows if _is_dividend_still_upcoming(r, today_iso)]
        if upcoming_only
        else all_rows
    )
    if upcoming_only and not filtered:
        # Fallback to latest recent payouts so user always sees rich data
        filtered = all_rows[:lim]
    return {
        "status": "success",
        "market": mkey.upper(),
        "updated_at": cal.get("updatedAt"),
        "entitlement_rule_general_ar": "مالك السهم عند إغلاق آخر جلسة قبل الـ Ex-Date يستحق الكوبون كاملاً حتى لو باع يوم الـ Ex-Date نفسه أو بعده؛ المشتري يوم Ex-Date لا يستحق.",
        "summary": cal.get("summary") or {},
        "dividends": _with_rule(filtered[:lim]),
        "calendar_url": "/dividends" if mkey == "egx" else f"/dividends/{mkey}",
    }


async def execute_get_dividends(
    symbols: Optional[List[str]] = None,
    upcoming_only: bool = True,
    limit: int = 15,
    market: Optional[str] = None,
) -> Dict[str, Any]:
    return await _run_sync_tool(_sync_get_dividends, symbols, upcoming_only, limit, market)


# ---------------------------------------------------------------------------
# Tool: get_sharia_cleanser
# ---------------------------------------------------------------------------
def _sync_get_sharia_cleanser(
    symbol: str,
    shares_count: float = 1000.0,
    coupon_per_share: Optional[float] = None,
    purification_rate_pct: Optional[float] = None,
    market: Optional[str] = None,
) -> Dict[str, Any]:
    clean_sym, sym_mkt = _resolve_symbol_and_market(symbol, explicit_market=market)
    eff_mkt = _normalize_market_code(market) if market else sym_mkt
    try:
        shares = float(shares_count) if shares_count is not None else 1000.0
    except Exception:
        shares = 1000.0
    if shares <= 0:
        shares = 1000.0

    close_px: Optional[float] = None
    try:
        stock_res = _sync_get_stock([clean_sym], market=eff_mkt)
        row = (stock_res.get("stocks") or [{}])[0]
        if isinstance(row, dict):
            close_px = _safe_price(row.get("close"))
    except Exception:
        close_px = None

    market_value = round(shares * close_px, 2) if (close_px and close_px > 0) else None
    zakat_amount = round(market_value * 0.025, 2) if market_value is not None else None

    coupon: Optional[float] = None
    coupon_source: Optional[str] = None
    if coupon_per_share is not None:
        try:
            c_val = float(coupon_per_share)
            if c_val > 0:
                coupon = c_val
                coupon_source = "user"
        except Exception:
            pass
    if coupon is None:
        try:
            up_div = _lookup_upcoming_dividend(clean_sym, eff_mkt)
            if isinstance(up_div, dict) and up_div.get("amount"):
                amt = _safe_float(up_div.get("amount"), 4)
                if amt and amt > 0:
                    coupon = amt
                    coupon_source = "upcoming_dividend"
        except Exception:
            pass
    total_coupon = round(shares * coupon, 2) if coupon is not None else None

    rate: Optional[float] = None
    if purification_rate_pct is not None:
        try:
            r_val = float(purification_rate_pct)
            if r_val >= 0:
                rate = r_val
        except Exception:
            pass
    purification_amount = (
        round(total_coupon * (rate / 100.0), 2)
        if (total_coupon is not None and rate is not None)
        else None
    )

    zakat_basis_ar = "الزكاة الاسترشادية = 2.5% من القيمة السوقية للأسهم (عدد الأسهم × سعر الإغلاق)"
    purif_note_ar = (
        "نسبة التطهير المعتمدة لهذا السهم غير متوفرة في قاعدة البيانات — لم نفترض أي نسبة؛ أدخل النسبة من القوائم المالية أو راجع [حاسبة التوافق الشرعي](/sharia)"
        if rate is None
        else None
    )

    if eff_mkt != "EGX":
        cfg = _reg_get_market_config(eff_mkt)
        sb_sa = _get_sb_for_market(eff_mkt)
        sharia_mkt: Optional[bool] = None
        if sb_sa is not None and clean_sym:
            try:
                res_sf = (
                    sb_sa.from_("stock_fundamentals")
                    .select("data")
                    .eq("exchange", eff_mkt)
                    .eq("symbol", clean_sym)
                    .limit(1)
                    .execute()
                )
                if res_sf.data and isinstance(res_sf.data[0].get("data"), dict):
                    val = res_sf.data[0]["data"].get("is_sharia_compliant")
                    if val is not None:
                        sharia_mkt = bool(val)
            except Exception:
                pass
        if sharia_mkt is True:
            verdict_ar = f"السهم مصنف كمتوافق مع الضوابط الشرعية في {cfg.name_ar}"
            idx_lbl = cfg.sharia_index
        elif sharia_mkt is False:
            verdict_ar = "السهم غير مصنف ضمن قائمة الأسهم الشرعية المعتمدة"
            idx_lbl = "غير متوافق"
        else:
            verdict_ar = (
                f"تصنيف الشريعة الرسمي للسهم في {cfg.name_ar} غير متوفر حالياً في القاعدة؛ "
                f"الزكاة الاسترشادية محسوبة بعملة السوق ({cfg.currency_ar}) على القيمة السوقية"
            )
            idx_lbl = f"قيد المراجعة الشرعية ({cfg.ui_code})"

        out_sharia: Dict[str, Any] = {
            "status": "success",
            "market": cfg.ui_code,
            "exchange": eff_mkt,
            "currency": cfg.currency_ar,
            "symbol": clean_sym,
            "is_sharia_compliant": sharia_mkt,
            "sharia_index": idx_lbl,
            "shares_count": shares,
            "close_price": close_px,
            "market_value": market_value,
            "coupon_per_share": coupon,
            "coupon_source": coupon_source,
            "total_dividends": total_coupon,
            "purification_rate_pct": rate,
            "purification_amount": purification_amount,
            "zakat_amount": zakat_amount,
            "zakat_basis_ar": zakat_basis_ar,
            "verdict_ar": verdict_ar,
        }
        if purif_note_ar:
            out_sharia["purification_note_ar"] = purif_note_ar
        if sharia_mkt is False:
            out_sharia["sharia_note_ar"] = "السهم غير متوافق شرعياً؛ التطهير لا يجعله متوافقاً"
        if eff_mkt == "TADAWUL":
            out_sharia["purification_amount_sar"] = purification_amount
            out_sharia["zakat_amount_sar"] = zakat_amount
        return out_sharia

    if close_px is None and clean_sym and clean_sym not in CANONICAL_EGX_STOCK_NAMES and clean_sym not in SHARIA_SET:
        listed_in_stocks = False
        try:
            sb_chk = _get_sb()
            if sb_chk:
                chk_res = (
                    sb_chk.from_("stocks")
                    .select("symbol")
                    .eq("exchange", "EGX")
                    .eq("symbol", clean_sym)
                    .limit(1)
                    .execute()
                )
                listed_in_stocks = bool(chk_res.data)
        except Exception:
            listed_in_stocks = False
        if not listed_in_stocks:
            return {
                "status": "not_found",
                "market": "EGX",
                "exchange": "EGX",
                "currency": "ج.م",
                "symbol": clean_sym,
                "is_sharia_compliant": None,
                "sharia_index": "غير مدرج في قاعدة بيانات الأسهم المقيدة",
                "shares_count": shares,
                "close_price": None,
                "market_value": None,
                "coupon_per_share": coupon,
                "coupon_source": coupon_source,
                "total_dividends": total_coupon,
                "purification_rate_pct": None,
                "purification_amount": 0.0,
                "purification_amount_egp": 0.0,
                "zakat_amount": None,
                "zakat_amount_egp": None,
                "zakat_basis_ar": zakat_basis_ar,
                "verdict_ar": (
                    f"الرمز {clean_sym} غير مدرج ضمن الأسهم المقيدة بالبورصة المصرية (EGX) في قاعدة بيانات المنصة "
                    "(وقد يكون صندوق استثمار مفتوحاً مثل صناديق أزيموت/ثاندر أو منتج عائد سيولة خارج البورصة)، "
                    "لذا لا يمكن إصدار حكم شرعي عليه هنا ولا يجوز وصفه بأنه غير متوافق مع الشريعة؛ "
                    "يُنصح بمراجعة نشرة اكتتاب الصندوق أو هيئته الشرعية الرسمية."
                ),
            }

    sharia = is_sharia_compliant(clean_sym, market="EGX")
    out_egx: Dict[str, Any] = {
        "status": "success",
        "market": "EGX",
        "exchange": "EGX",
        "currency": "ج.م",
        "symbol": clean_sym,
        "is_sharia_compliant": sharia,
        "sharia_index": "EGX33 Shariah" if sharia else "غير مدرج بمؤشر الشريعة",
        "shares_count": shares,
        "close_price": close_px,
        "market_value": market_value,
        "coupon_per_share": coupon,
        "coupon_source": coupon_source,
        "total_dividends": total_coupon,
        "purification_rate_pct": rate,
        "purification_amount": purification_amount,
        "purification_amount_egp": purification_amount,
        "zakat_amount": zakat_amount,
        "zakat_amount_egp": zakat_amount,
        "zakat_basis_ar": zakat_basis_ar,
        "verdict_ar": "السهم متوافق مع معايير الشريعة الإسلامية ومؤشر EGX33" if sharia else "السهم غير مصنف ضمن أسهم الشريعة المعتمدة EGX33",
    }
    if purif_note_ar:
        out_egx["purification_note_ar"] = purif_note_ar
    if sharia is False:
        out_egx["sharia_note_ar"] = "السهم غير متوافق شرعياً؛ التطهير لا يجعله متوافقاً"
    return out_egx


async def execute_get_sharia_cleanser(
    symbol: str,
    shares_count: float = 1000.0,
    coupon_per_share: Optional[float] = None,
    purification_rate_pct: Optional[float] = None,
    market: Optional[str] = None,
) -> Dict[str, Any]:
    return await _run_sync_tool(
        _sync_get_sharia_cleanser, symbol, shares_count, coupon_per_share, purification_rate_pct, market
    )


# ---------------------------------------------------------------------------
# Tool: calculate_position
# ---------------------------------------------------------------------------
def _stored_daily_position_price(symbol: str, exchange: str) -> Tuple[Optional[float], Optional[str]]:
    """One market-scoped dated reference, never presented as a live quote."""
    from api.trap_detector import last_completed_session

    try:
        sb = _get_sb_for_market(exchange)
        if sb is None:
            return None, None
        query = (sb.from_("stock_prices").select("symbol,date,close")
                 .eq("exchange", exchange).eq("symbol", symbol))
        expected_day = last_completed_session(exchange)
        if expected_day:
            # Calendar-supported market: don't size against an older frozen price.
            query = query.eq("date", expected_day)
        else:
            # No verified trading calendar here; offer only a dated reference.
            session = get_exchange_session_state(exchange)
            today = session.get("today_str")
            include_today = session.get("progress_u") == 1.0
            if not today:
                return None, None
            query = query.lte("date", today) if include_today else query.lt("date", today)
        rows = query.order("date", desc=True).limit(1).execute().data or []
        row = rows[0] if rows else None
        if not isinstance(row, dict) or str(row.get("symbol") or "").upper() != symbol:
            return None, None
        day = _session_day(row)
        if not day or isinstance(row.get("close"), bool):
            return None, None
        if expected_day:
            if day != expected_day:
                return None, None
        elif day > today or (day == today and not include_today):
            return None, None
        price = _safe_price(row.get("close"))
        return (price, day) if price is not None and price > 0 else (None, None)
    except Exception:
        return None, None


def _sync_calculate_position(
    symbol: str,
    quantity: Optional[float] = None,
    entry_price: Optional[float] = None,
    total_cost: Optional[float] = None,
    dca_budget: Optional[float] = None,
    user_id: Optional[str] = None,
    cash: Optional[float] = None,
    price: Optional[float] = None,
    target_price: Optional[float] = None,
    stop_price: Optional[float] = None,
    equity: Optional[float] = None,
    cash_target_pct: Optional[float] = None,
    received_net_dividends: Optional[float] = None,
) -> Dict[str, Any]:
    if received_net_dividends is not None:
        if type(received_net_dividends) not in (int, float) or not 0 <= received_net_dividends <= 1e15:
            return {"status": "error", "message": "صافي التوزيعات يجب أن يكون رقماً غير سالب"}
    if target_price is not None or stop_price is not None:
        from api.agentic_chat.domain_facts import long_trade_math
        return long_trade_math(entry_price, target_price, stop_price)
    if cash_target_pct is not None:
        from api.agentic_chat.domain_facts import cash_target_amount
        return cash_target_amount(equity, cash, cash_target_pct)
    clean_sym, sym_mkt = _resolve_symbol_and_market(symbol)
    ui_mkt = _ui_market_label(sym_mkt)
    currency = _currency_for_symbol(clean_sym, sym_mkt)

    # ── Deterministic new-position sizing when the user asks "how many shares for X cash" ──
    if cash is not None and quantity is None and total_cost is None:
        from api.portfolio_or_optimizer import market_fee_rate
        from api.agentic_chat.deterministic_calc import calculate_position_size

        price_source = "provided_input" if price is not None else "stored_daily_price"
        price_as_of = None
        fx_rate = _safe_price(price) if price is not None and not isinstance(price, bool) else None
        if price is None and clean_sym:
            fx_rate, price_as_of = _stored_daily_position_price(clean_sym, sym_mkt)
        if fx_rate is None or fx_rate <= 0:
            message = (
                "السعر المحدد للحساب غير صالح. أدخل سعرًا موجبًا."
                if price is not None else
                f"لا يوجد سعر يومي مؤرخ مناسب للسهم {clean_sym} في قاعدة البيانات. أدخل سعرًا مرجعيًا للحساب."
                if clean_sym else "حدد السعر أو رمز السهم لحساب حجم المركز."
            )
            return {
                "status": "error",
                "symbol": clean_sym,
                "market": ui_mkt,
                "currency": currency,
                "message": message,
            }

        fee_rate = market_fee_rate(sym_mkt)
        sizing = calculate_position_size(cash, fx_rate, 100.0, currency, fee_rate=fee_rate)
        if not sizing.ok:
            return {
                "status": "error",
                "symbol": clean_sym,
                "market": ui_mkt,
                "currency": currency,
                "message": sizing.error,
            }
        shares = int(sizing.value or 0)
        gross = sizing.details["total_value"]
        fees = sizing.details["estimated_fees"]
        total = sizing.details["total_cost"]
        remaining = sizing.details["remaining_cash"]
        return {
            "status": "success",
            "mode": "position_sizing",
            "symbol": clean_sym,
            "market": ui_mkt,
            "exchange": sym_mkt,
            "currency": currency,
            "cash_available": sizing.details["cash_available"],
            "price": sizing.details["price_per_share"],
            "price_source": price_source,
            "price_as_of": price_as_of,
            "fee_rate_pct": round(fee_rate * 100, 3),
            "quantity": shares,
            "gross_value": gross,
            "estimated_fees": fees,
            "total_cost": total,
            "remaining_cash": remaining,
            "message": (
                (f"تقدير بسعر يومي مسجل بتاريخ {price_as_of} (ليس سعرًا لحظيًا): " if price_as_of else "تقدير على أساس السعر المحدد: ")
                + f"لشراء {shares} سهم بسعر {fx_rate} {currency}: القيمة {gross} {currency} + عمولة "
                f"{fees} {currency} = {total} {currency}، ويتبقى {remaining} {currency}."
            ),
            "source": "deterministic_engine",
        }

    quantity_source: Optional[str] = None
    if quantity is None and total_cost is None and not _GROUP_PORTFOLIO_BLOCKED_CTX.get():
        effective_tg_id = _TG_PORTFOLIO_CTX.get()
        sb_pf = _get_sb()
        if sb_pf is not None and (user_id or effective_tg_id is not None):
            try:
                found_qty = 0.0
                weighted_cost = 0.0
                weighted_qty = 0.0
                if effective_tg_id is not None:
                    tg_state = _load_tg_portfolio_state(sb_pf, int(effective_tg_id))
                    for row in (tg_state.get("positions") or []):
                        rsym = _resolve_symbol_and_market(str(row.get("symbol") or ""))[0]
                        if str(rsym or "").upper() == clean_sym:
                            rq = _safe_float(row.get("quantity")) or 0.0
                            re_p = _safe_price(row.get("entry_price")) or 0.0
                            if rq > 0:
                                found_qty += rq
                                if re_p > 0:
                                    weighted_cost += rq * re_p
                                    weighted_qty += rq
                elif user_id:
                    pos_res = (
                        sb_pf.from_("positions")
                        .select("quantity, entry_price")
                        .eq("user_id", user_id)
                        .eq("status", "open")
                        .eq("symbol", clean_sym)
                        .limit(5)
                        .execute()
                    )
                    for row in (pos_res.data or []):
                        rq = _safe_float(row.get("quantity")) or 0.0
                        re_p = _safe_price(row.get("entry_price")) or 0.0
                        if rq > 0:
                            found_qty += rq
                            if re_p > 0:
                                weighted_cost += rq * re_p
                                weighted_qty += rq
                if found_qty > 0:
                    quantity = found_qty
                    quantity_source = "user_portfolio"
                    if entry_price is None and weighted_qty > 0:
                        entry_price = round(weighted_cost / weighted_qty, 4)
            except Exception as pf_lookup_err:
                logger.debug(f"[calculate_position] Portfolio lookup skipped for {clean_sym}: {pf_lookup_err}")

    if received_net_dividends is not None and not (total_cost or (quantity and entry_price)):
        return {"status": "needs_input", "symbol": clean_sym, "net_received_once": received_net_dividends,
                "message": "اطلب إجمالي تكلفة المركز أو الكمية ومتوسط الشراء. خسارة السعر بالجنيه تقل بصافي الكوبون مرة واحدة، وتحسن النسبة بالنقاط = 100 × الصافي ÷ التكلفة. لا تسجل إيداعاً أو مركزاً جديداً."}
    found_close: Optional[float] = None
    ohlcv_rows: List[Dict[str, Any]] = []
    if sym_mkt != "EGX":
        sb_sa = _get_sb_for_market(sym_mkt)
        if sb_sa is None:
            return _market_unconfigured_error(sym_mkt, {"symbol": clean_sym})
        try:
            _, order_col = _saudi_ti_select_and_order(sb_sa)
            res = (
                sb_sa.from_("stock_technical_indicators")
                .select(f"close,{order_col}")
                .eq("exchange", sym_mkt)
                .eq("symbol", clean_sym)
                .order(order_col, desc=True)
                .limit(1)
                .execute()
            )
            if res.data and res.data[0].get("close"):
                c_val = _safe_price(res.data[0].get("close"))
                if c_val and c_val > 0:
                    found_close = c_val
            res_p = (
                sb_sa.from_("stock_prices")
                .select("high,low,close,date")
                .eq("exchange", sym_mkt)
                .eq("symbol", clean_sym)
                .order("date", desc=True)
                .limit(60)
                .execute()
            )
            ohlcv_rows = res_p.data or []
            if len(ohlcv_rows) < 20:
                merged_map = _backfill_saudi_ohlcv_from_storage(
                    sb_sa, sym_mkt, {clean_sym: ohlcv_rows}, [clean_sym], 60
                )
                ohlcv_rows = merged_map.get(clean_sym, ohlcv_rows)
            if found_close is None and ohlcv_rows and ohlcv_rows[0].get("close"):
                c_val = _safe_price(ohlcv_rows[0].get("close"))
                if c_val and c_val > 0:
                    found_close = c_val
        except Exception:
            pass
    else:
        sb = _get_sb()
        try:
            res = (
                sb.from_("stock_technical_indicators")
                .select("close,date")
                .eq("exchange", "EGX")
                .eq("symbol", clean_sym)
                .order("date", desc=True)
                .limit(1)
                .execute()
            )
            if res.data and res.data[0].get("close"):
                c_val = _safe_price(res.data[0].get("close"))
                if c_val and c_val > 0:
                    found_close = c_val
            res_p = (
                sb.from_("stock_prices")
                .select("high,low,close,date")
                .eq("exchange", "EGX")
                .eq("symbol", clean_sym)
                .order("date", desc=True)
                .limit(60)
                .execute()
            )
            ohlcv_rows = res_p.data or []
            if found_close is None and ohlcv_rows and ohlcv_rows[0].get("close"):
                c_val = _safe_price(ohlcv_rows[0].get("close"))
                if c_val and c_val > 0:
                    found_close = c_val
        except Exception:
            pass

    if found_close is None or found_close <= 0:
        return {
            "status": "error",
            "symbol": clean_sym,
            "market": ui_mkt,
            "currency": currency,
            "message": f"لم يتم العثور على سعر سوق حالي موثق للسهم {clean_sym} في قاعدة البيانات لحساب المركز.",
        }
    close = found_close

    cost = total_cost or ((quantity or 0) * (entry_price or 0))
    qty = quantity or (cost / entry_price if entry_price else 0)
    current_val = qty * close
    profit_loss = round(current_val - cost, 2)
    profit_pct = round((profit_loss / cost * 100), 2) if cost > 0 else 0.0

    out: Dict[str, Any] = {
        "status": "success",
        "market": ui_mkt,
        "exchange": sym_mkt,
        "currency": currency,
        "symbol": clean_sym,
        "quantity": qty,
        "entry_price": entry_price,
        "close_price": close,
        "total_cost": round(cost, 2),
        "current_market_value": round(current_val, 2),
        "profit_loss": profit_loss,
        "profit_loss_pct": profit_pct,
    }
    if quantity_source:
        out["quantity_source"] = quantity_source
    if currency == "$":
        out["profit_loss_usd"] = profit_loss
    elif sym_mkt == "TADAWUL":
        out["profit_loss_sar"] = profit_loss
    elif currency == "ج.م":
        out["profit_loss_egp"] = profit_loss

    if received_net_dividends is not None and cost > 0:
        adjusted = profit_loss + received_net_dividends
        out["distribution_scenario"] = {
            "net_received_once": received_net_dividends, "total_pnl": round(adjusted, 2),
            "total_return_pct": round(adjusted * 100 / cost, 2),
            "basis": "سيناريو حسابي مشروط بمبلغ المستخدم لنفس الكمية، دون تسجيل أو تغيير متوسط الشراء أو تكرار الكوبون.",
        }
    eff_entry = float(entry_price or 0.0)
    if (eff_entry == 0.0 and qty > 0 and cost > 0):
        eff_entry = cost / qty
    wants_dca = bool((dca_budget and float(dca_budget) > 0) or (close > 0 and eff_entry > close * 1.015))
    if wants_dca and close > 0:
        try:
            from api.portfolio_or_optimizer import build_smart_dca_plan
            stock_info: Dict[str, Any] = {}
            stock_res = _sync_get_stock([clean_sym], market=sym_mkt)
            if isinstance(stock_res, dict) and isinstance(stock_res.get("stocks"), list) and stock_res["stocks"]:
                stock_info = stock_res["stocks"][0] or {}
            qi = stock_info.get("quant_intelligence") if isinstance(stock_info.get("quant_intelligence"), dict) else {}
            ref_used = qty <= 0
            eff_qty = float(qty) if qty > 0 else 100.0
            eff_stop = (
                stock_info.get("tactical_stop_loss")
                if stock_info.get("support_1_is_distant") and stock_info.get("tactical_stop_loss")
                else stock_info.get("stop_loss")
            )
            eps_chk = _safe_float(stock_info.get("eps"), 4)
            ni_chk = _safe_float(stock_info.get("net_income"), 2)
            loss_flag = bool(
                stock_info.get("is_loss_making")
                or (eps_chk is not None and eps_chk < 0)
                or (ni_chk is not None and ni_chk < 0)
            )
            out["smart_dca_plan"] = build_smart_dca_plan(
                symbol=clean_sym,
                exchange=sym_mkt,
                currency=currency,
                current_price=close,
                old_shares=eff_qty,
                old_avg_price=eff_entry if eff_entry > 0 else close,
                dca_budget=dca_budget,
                support_1=stock_info.get("support_1"),
                support_2=stock_info.get("support_2"),
                stop_loss=eff_stop,
                setup_regime=qi.get("setup_regime"),
                dist_score=stock_info.get("distribution_score"),
                fund_score=stock_info.get("fund_score"),
                is_loss_making=loss_flag,
                ohlcv_rows=ohlcv_rows,
                reference_shares_used=ref_used,
            )
        except Exception as dca_err:
            logger.debug(f"[calculate_position] Smart DCA skipped for {clean_sym}: {dca_err}")

    return out


async def execute_calculate_position(
    symbol: str,
    quantity: Optional[float] = None,
    entry_price: Optional[float] = None,
    total_cost: Optional[float] = None,
    dca_budget: Optional[float] = None,
    user_id: Optional[str] = None,
    cash: Optional[float] = None,
    price: Optional[float] = None,
    target_price: Optional[float] = None,
    stop_price: Optional[float] = None,
    equity: Optional[float] = None,
    cash_target_pct: Optional[float] = None,
    received_net_dividends: Optional[float] = None,
) -> Dict[str, Any]:
    return await _run_sync_tool(
        _sync_calculate_position, symbol, quantity, entry_price, total_cost, dca_budget, user_id, cash, price, target_price, stop_price, equity, cash_target_pct, received_net_dividends
    )


# ---------------------------------------------------------------------------
# Tool: get_price_traps
# ---------------------------------------------------------------------------
_TRAP_SIDE_MEANING_AR = {
    "bear": "مصيدة دببة (كسر هابط كاذب — إشارة ارتداد صاعد وليست تحذير قمة أو إشارة هبوط)",
    "bull": "مصيدة ثيران (اختراق صاعد كاذب — إشارة تصريف وانعكاس هابط؛ تحذير من مطاردة القمة)",
}


def _annotate_trap_items(items: Sequence[Dict[str, Any]], trap_side: str) -> List[Dict[str, Any]]:
    """Attach explicit Arabic directional trap semantics so bear/bull traps are never confused in prose."""
    meaning = _TRAP_SIDE_MEANING_AR.get(trap_side)
    annotated: List[Dict[str, Any]] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        copy_item = dict(item)
        if meaning:
            copy_item.setdefault("trap_meaning_ar", meaning)
        annotated.append(copy_item)
    return annotated


def _sync_get_price_traps(
    market: Optional[str] = None,
    symbol: Optional[str] = None,
    limit: int = 8,
) -> Dict[str, Any]:
    from api.trap_detector import detect_daily_traps, traps_freshness

    eff_mkt = _resolve_effective_market(market=market, symbols=[symbol] if symbol else None)
    ui_mkt = _ui_market_label(eff_mkt)
    currency = _currency_for_market(eff_mkt)
    clean_sym = _resolve_symbol_and_market(symbol)[0] if symbol else None

    if eff_mkt != "EGX":
        sb_sa = _get_sb_for_market(eff_mkt)
        if sb_sa is None:
            return _market_unconfigured_error(eff_mkt)

        bars_by_sym: Dict[str, List[Dict[str, Any]]] = {}
        indicators: List[Dict[str, Any]] = []
        if clean_sym:
            ohlcv = _fetch_saudi_ohlcv_for_symbols(sb_sa, [clean_sym], limit_per_sym=60, exchange=eff_mkt)
            bars = ohlcv.get(clean_sym, [])
            bars_by_sym[clean_sym] = sorted(bars, key=lambda r: str(r.get("date") or ""))
            calc = _compute_indicators_from_price_rows(bars)
            if calc:
                calc["symbol"] = clean_sym
                indicators.append(calc)
        else:
            # Top active stocks in this exchange from 5-day OHLCV window for trap detection
            dates = _fetch_saudi_recent_dates(sb_sa, count=5, exchange=eff_mkt)
            if dates:
                try:
                    page_rows: List[Dict[str, Any]] = []
                    start_d = dates[-1]
                    for pg in range(2):
                        res_p = (
                            sb_sa.from_("stock_prices")
                            .select("symbol,date,open,high,low,close,volume")
                            .eq("exchange", eff_mkt)
                            .gte("date", start_d)
                            .order("date", desc=True)
                            .range(pg * 1000, pg * 1000 + 999)
                            .execute()
                        )
                        batch = res_p.data or []
                        page_rows.extend(batch)
                        if len(batch) < 1000:
                            break
                    for r in page_rows:
                        s = r.get("symbol")
                        if s:
                            bars_by_sym.setdefault(s, []).append(r)
                    for s, b_list in bars_by_sym.items():
                        b_list.sort(key=lambda r: str(r.get("date") or ""))
                        calc = _compute_indicators_from_price_rows(b_list)
                        if calc:
                            calc["symbol"] = s
                            indicators.append(calc)
                except Exception:
                    pass

        latest_bar_by_sym = {s: b_list[-1] for s, b_list in bars_by_sym.items() if b_list}
        bar_dates = [str(b.get("date") or "")[:10] for b in latest_bar_by_sym.values() if b.get("date")]
        detected = detect_daily_traps(
            indicators, latest_bar_by_sym,
            as_of=max(bar_dates) if bar_dates else None,
            max_per_side=min(limit or 8, 15),
        )
        detected["bearTraps"] = _annotate_trap_items(detected.get("bearTraps") or [], "bear")
        detected["bullTraps"] = _annotate_trap_items(detected.get("bullTraps") or [], "bull")
        detected.update(traps_freshness(detected.get("asOf"), eff_mkt))
        return {
            "status": "success",
            "market": ui_mkt,
            "exchange": eff_mkt,
            "currency": currency,
            "symbol": clean_sym,
            **detected,
        }

    # ── EGX: read market_cache first, fallback to detect_daily_traps ─────────
    sb = _get_sb()
    payload: Optional[Dict[str, Any]] = None
    stale_payload: Optional[Dict[str, Any]] = None
    for ck in ("scanner_traps_EGX", "daily_traps_snapshot"):
        try:
            res_mc = sb.from_("market_cache").select("payload").eq("cache_key", ck).limit(1).execute()
            if res_mc.data and isinstance(res_mc.data[0].get("payload"), dict):
                candidate = res_mc.data[0]["payload"]
                if traps_freshness(candidate.get("asOf"), "egx")["stale"]:
                    # Older than the last completed session: keep only as an
                    # explicitly marked fallback, try the other cache key.
                    stale_payload = stale_payload or candidate
                    continue
                payload = candidate
                break
        except Exception:
            continue
    payload = payload or stale_payload

    if payload is not None:
        bear_list = list(payload.get("bearTraps") or [])
        bull_list = list(payload.get("bullTraps") or [])
        if clean_sym:
            bear_list = [t for t in bear_list if str(t.get("symbol", "")).upper() == clean_sym]
            bull_list = [t for t in bull_list if str(t.get("symbol", "")).upper() == clean_sym]
        freshness = traps_freshness(payload.get("asOf"), "egx")
        result: Dict[str, Any] = {
            "status": "success",
            "market": ui_mkt,
            "exchange": "EGX",
            "currency": currency,
            "symbol": clean_sym,
            "asOf": payload.get("asOf"),
            "bearTraps": _annotate_trap_items(bear_list[:limit], "bear"),
            "bullTraps": _annotate_trap_items(bull_list[:limit], "bull"),
            "totalBearTraps": len(bear_list),
            "totalBullTraps": len(bull_list),
            **freshness,
        }
        if freshness["stale"]:
            result["freshnessWarningAr"] = (
                f"بيانات المصائد بتاريخ {payload.get('asOf')} أقدم من آخر جلسة "
                f"مكتملة متوقعة {freshness['expectedSession']} — لا تعرضها كبيانات الجلسة الحالية"
            )
        return result

    # Fallback: live bounded detection on EGX prices/indicators
    bars_by_sym = {}
    indicators = []
    try:
        q_ind = (
            sb.from_("stock_technical_indicators")
            .select("symbol,date,close,change_pct,volume,r_vol,rsi_14,cmf_20,vol_sma20")
            .eq("exchange", "EGX")
            .order("date", desc=True)
            .limit(30 if not clean_sym else 5)
        )
        if clean_sym:
            q_ind = q_ind.eq("symbol", clean_sym)
        ind_res = q_ind.execute()
        indicators = ind_res.data or []
        target_syms = [clean_sym] if clean_sym else list({r["symbol"] for r in indicators if r.get("symbol")})[:25]
        if target_syms:
            res_p = (
                sb.from_("stock_prices")
                .select("symbol,date,open,high,low,close,volume")
                .eq("exchange", "EGX")
                .in_("symbol", target_syms)
                .order("date", desc=True)
                .limit(min(len(target_syms) * 10, 500))
                .execute()
            )
            for r in (res_p.data or []):
                s = r.get("symbol")
                if s:
                    bars_by_sym.setdefault(s, []).append(r)
            for s in bars_by_sym:
                bars_by_sym[s].sort(key=lambda r: str(r.get("date") or ""))
    except Exception:
        pass

    latest_bar_by_sym = {s: b_list[-1] for s, b_list in bars_by_sym.items() if b_list}
    bar_dates = [str(b.get("date") or "")[:10] for b in latest_bar_by_sym.values() if b.get("date")]
    detected = detect_daily_traps(
        indicators, latest_bar_by_sym,
        as_of=max(bar_dates) if bar_dates else None,
        max_per_side=min(limit or 8, 15),
    )
    detected["bearTraps"] = _annotate_trap_items(detected.get("bearTraps") or [], "bear")
    detected["bullTraps"] = _annotate_trap_items(detected.get("bullTraps") or [], "bull")
    detected.update(traps_freshness(detected.get("asOf"), "egx"))
    return {
        "status": "success",
        "market": ui_mkt,
        "exchange": "EGX",
        "currency": currency,
        "symbol": clean_sym,
        **detected,
    }


async def execute_get_price_traps(
    market: Optional[str] = None,
    symbol: Optional[str] = None,
    limit: int = 8,
) -> Dict[str, Any]:
    return await _run_sync_tool(_sync_get_price_traps, market, symbol, limit)


# ---------------------------------------------------------------------------
# Tool: get_disclosures
# ---------------------------------------------------------------------------
def _sync_get_disclosures(
    symbol: Optional[str] = None,
    disclosure_type: Optional[str] = None,
    limit: int = 10,
    market: Optional[str] = None,
) -> Dict[str, Any]:
    eff_mkt = _resolve_effective_market(market=market, symbols=[symbol] if symbol else None)
    ui_mkt = _ui_market_label(eff_mkt)
    currency = _currency_for_market(eff_mkt)
    clean_sym = _resolve_symbol_and_market(symbol)[0] if symbol else None

    if eff_mkt != "EGX":
        cfg = _reg_get_market_config(eff_mkt)
        sb_sa = _get_sb_for_market(eff_mkt)
        if sb_sa is None:
            return _market_unconfigured_error(eff_mkt)
        # Only query if disclosure table exists in schema
        disc_tbl = None
        disc_cols = None
        cand_tables = [
            "disclosures",
            f"{eff_mkt.lower()}_disclosures",
            f"{cfg.ui_code.lower()}_disclosures",
        ]
        # SAUDI_SUPABASE stores TADAWUL disclosures in `egx_disclosures`; NEVER let non-TADAWUL markets bleed from it!
        if eff_mkt == "TADAWUL" and sb_sa is not _get_sb():
            cand_tables.append("egx_disclosures")
        for cand in cand_tables:
            cset = _get_saudi_table_columns(cand, sb_sa)
            if cset is not None:
                # On shared DBs, non-TADAWUL generic `disclosures` table MUST have an `exchange` column
                if cand == "disclosures" and eff_mkt != "TADAWUL" and "exchange" not in cset:
                    continue
                disc_tbl = cand
                disc_cols = cset
                break
        items: List[Dict[str, Any]] = []
        if disc_tbl:
            try:
                desired_disc = [
                    "symbol", "title", "ai_summary", "sentiment",
                    "disclosure_type", "disclosure_date", "source_url",
                ]
                sel_disc = (
                    ",".join([c for c in desired_disc if c in disc_cols])
                    if disc_cols else ",".join(desired_disc)
                )
                q = sb_sa.from_(disc_tbl).select(sel_disc).limit(min(limit or 10, 20))
                if disc_cols and "exchange" in disc_cols:
                    q = q.eq("exchange", eff_mkt)
                if clean_sym:
                    q = q.eq("symbol", clean_sym)
                norm_disc_type_sa = str(disclosure_type or "").strip().lower()
                if norm_disc_type_sa and norm_disc_type_sa != "all":
                    q = q.eq("disclosure_type", norm_disc_type_sa)
                res = q.order("disclosure_date", desc=True).execute()
                items = res.data or []
            except Exception:
                items = []
        out: Dict[str, Any] = {
            "status": "success",
            "market": ui_mkt,
            "exchange": eff_mkt,
            "currency": currency,
            "count": len(items),
            "disclosures": items,
        }
        if not items:
            site_hint = f" عبر {cfg.official_site}" if cfg.official_site else ""
            out["note"] = (
                f"إفصاحات {cfg.name_ar} ({ui_mkt}) غير متوفرة حالياً في قاعدة البيانات؛ "
                f"يمكنك متابعة إعلانات الشركات مباشرة{site_hint}، وسأساعدك في التحليل الفني والأساسي لأي سهم فوراً."
            )
        return out

    sb = _get_sb()
    grounded_only = os.getenv("EGX_GROUNDED_DISCLOSURES_CHAT", "off") == "verified"
    projection = (
        "symbol,company_name,disclosure_type,disclosure_date,title,ai_summary,"
        "id,sentiment,action_type,shares_count,stake_before,stake_after,party_name,source_url"
    )
    if grounded_only:
        projection += ",party_role,metadata"
    try:
        q = (
            sb.from_("egx_disclosures")
            .select(projection)
            .order("disclosure_date", desc=True)
            .limit(min(limit or 10, 20))
        )
        if clean_sym:
            q = q.eq("symbol", clean_sym)
        if grounded_only:
            q = q.eq("metadata->grounded_disclosure->>status", "verified")
        norm_disc_type_egx = str(disclosure_type or "").strip().lower()
        if norm_disc_type_egx and norm_disc_type_egx != "all":
            q = q.eq("disclosure_type", norm_disc_type_egx)
        res = q.execute()
        rows = res.data or []
    except Exception as e:
        return {"status": "error", "message": f"تعذر جلب الإفصاحات: {str(e)}"}

    if grounded_only:
        verified = [filing for row in rows if (filing := _grounded_disclosure_for_chat(row)) is not None]
        return {
            "status": "success", "market": ui_mkt, "exchange": "EGX", "currency": currency,
            "count": len(verified), "disclosures": verified, "verified_only": True,
            **({"rights_issue_lookup": "For actual EGX subscription terms use calculate_corporate_action with the symbol and explicit quantity; empty archived disclosures do not establish that no official filing exists."} if clean_sym and not verified else {}),
            "note": "Only verified filings are returned. Publication and transaction dates are separate; "
                    "a requested or planned trade is not an execution, and a sale is not a bullish signal.",
        }

    # Attach deterministic Event Reality-Check (price & r_vol reaction vs disclosure polarity)
    if rows:
        disc_syms = list({str(r.get("symbol") or "").strip().upper() for r in rows if r.get("symbol")})
        tech_map: Dict[str, Dict[str, Any]] = {}
        if disc_syms:
            try:
                t_res = (
                    sb.from_("stock_technical_indicators")
                    .select("symbol,change_pct,r_vol")
                    .in_("symbol", disc_syms[:20])
                    .limit(20)
                    .execute()
                )
                for tr in (t_res.data or []):
                    ts = str(tr.get("symbol") or "").strip().upper()
                    if ts:
                        tech_map[ts] = tr
            except Exception:
                tech_map = {}
        from api.corporate_events_engine import classify_event_reality_check
        for r in rows:
            sym_r = str(r.get("symbol") or "").strip().upper()
            t_info = tech_map.get(sym_r) or {}
            rc = classify_event_reality_check(
                sentiment=r.get("sentiment"),
                action_type=r.get("action_type"),
                title=r.get("title"),
                change_pct=t_info.get("change_pct"),
                r_vol=t_info.get("r_vol"),
            )
            if rc:
                r["reality_check"] = rc

    return {
        "status": "success",
        "market": ui_mkt,
        "exchange": "EGX",
        "currency": currency,
        "count": len(rows),
        "disclosures": rows,
        **({"rights_issue_lookup": "For actual EGX subscription terms use calculate_corporate_action with the symbol and explicit quantity; empty archived disclosures do not establish that no official filing exists."} if clean_sym and not rows else {}),
    }


def _sync_calculate_corporate_action(
    action_type: str,
    symbol: Optional[str] = None,
    pre_ex_price: Optional[float] = None,
    shares: Optional[float] = None,
    avg_buy_price: Optional[float] = None,
    ratio_new: Optional[float] = None,
    ratio_for: float = 1.0,
    dividend_per_share: Optional[float] = None,
    tax_rate_pct: Optional[float] = None,
    subscription_price: Optional[float] = None,
    market: Optional[str] = None,
    user_id: Optional[str] = None,
    rights_terms_are_hypothetical: bool = False,
) -> Dict[str, Any]:
    """Deterministic Ex-Date Corporate Actions Calculator with optional live price + portfolio auto-fill."""
    from api.corporate_events_engine import calculate_corporate_action

    clean_sym: Optional[str] = None
    eff_mkt = _resolve_effective_market(market=market, symbols=[symbol] if symbol else None)
    if symbol:
        clean_sym, resolved_mkt = _resolve_symbol_and_market(symbol, explicit_market=market)
        eff_mkt = resolved_mkt or eff_mkt
    currency = _currency_for_market(eff_mkt)

    eff_price = pre_ex_price
    eff_shares = shares
    eff_avg = avg_buy_price
    used_pf = False

    if action_type == "rights_issue" and clean_sym and eff_mkt == "EGX":
        # Actual rights terms come from the original exchange announcement.
        # Explicit quantities are scenario inputs, not a lookup in the user's wallet.
        from api.agentic_chat.rights_issue_evidence import (
            resolve_egx_rights_terms, calculate_verified_rights, hypothetical_rights_terms,
        )
        terms = (
            hypothetical_rights_terms(clean_sym, ratio_new, ratio_for, subscription_price)
            if rights_terms_are_hypothetical is True else resolve_egx_rights_terms(clean_sym)
        )
        return calculate_verified_rights(terms, shares, avg_buy_price, pre_ex_price=pre_ex_price)

    if action_type == "rights_issue" and not all(_safe_price(x) for x in (ratio_new, ratio_for, subscription_price)):
        # Missing terms outside the EGX source path remain recoverable.
        return {"status": "needs_input", "symbol": clean_sym, "shares": shares,
                "avg_buy_price": avg_buy_price, "unverified_headlines": [],
                "message": "راجع إفصاحات الشركة أولاً. العناوين ليست شروطاً موثقة. استخدم فقط نسبة وسعر الإصدار نفسه من إعلان موثق أو المستخدم ثم أعد الحساب. عند غيابها اذكر الكمية والتكلفة الإجمالية المشروطة باستحقاق الكمية، واطلب صورة إعلان النسبة والسعر والمصاريف. لا تستنتج سعر الاكتتاب من سعر تداول الحق أو السهم ولا تفترض نسبة أو تاريخ استحقاق."}

    if clean_sym:
        # 1. Auto-fetch latest close if pre_ex_price omitted
        if eff_price is None or float(eff_price or 0) <= 0:
            try:
                sb_mkt = _get_sb_for_market(eff_mkt) if eff_mkt != "EGX" else _get_sb()
                if sb_mkt is not None:
                    q_p = sb_mkt.from_("stock_technical_indicators").select("close").eq("symbol", clean_sym)
                    if eff_mkt != "EGX":
                        q_p = q_p.eq("exchange", eff_mkt)
                    p_res = q_p.limit(1).execute()
                    if p_res.data and p_res.data[0].get("close") is not None:
                        eff_price = float(p_res.data[0]["close"])
            except Exception:
                pass

        # 2. Auto-fetch user's saved position if shares or avg_buy_price omitted
        if user_id and (eff_shares is None or eff_avg is None):
            try:
                sb = _get_sb()
                pos_res = (
                    sb.from_("positions")
                    .select("symbol,quantity,entry_price")
                    .eq("user_id", user_id)
                    .eq("symbol", clean_sym)
                    .limit(1)
                    .execute()
                )
                if pos_res.data:
                    row = pos_res.data[0]
                    if eff_shares is None and row.get("quantity") is not None:
                        eff_shares = float(row["quantity"])
                        used_pf = True
                    if eff_avg is None and row.get("entry_price") is not None:
                        eff_avg = float(row["entry_price"])
                        used_pf = True
            except Exception:
                pass

    return calculate_corporate_action(
        action_type=action_type,
        pre_ex_price=float(eff_price or 0.0),
        shares=float(eff_shares) if eff_shares is not None else 1000.0,
        avg_buy_price=float(eff_avg) if eff_avg is not None else None,
        ratio_new=ratio_new,
        ratio_for=ratio_for,
        dividend_per_share=dividend_per_share,
        tax_rate_pct=tax_rate_pct,
        subscription_price=subscription_price,
        exchange=eff_mkt,
        currency=currency,
        symbol=clean_sym,
        used_portfolio_position=used_pf,
    )


async def execute_calculate_corporate_action(
    action_type: str,
    symbol: Optional[str] = None,
    pre_ex_price: Optional[float] = None,
    shares: Optional[float] = None,
    avg_buy_price: Optional[float] = None,
    ratio_new: Optional[float] = None,
    ratio_for: float = 1.0,
    dividend_per_share: Optional[float] = None,
    tax_rate_pct: Optional[float] = None,
    subscription_price: Optional[float] = None,
    market: Optional[str] = None,
    user_id: Optional[str] = None,
    rights_terms_are_hypothetical: bool = False,
) -> Dict[str, Any]:
    return await _run_sync_tool(
        _sync_calculate_corporate_action,
        action_type,
        symbol,
        pre_ex_price,
        shares,
        avg_buy_price,
        ratio_new,
        ratio_for,
        dividend_per_share,
        tax_rate_pct,
        subscription_price,
        market,
        user_id,
        rights_terms_are_hypothetical,
    )


async def execute_get_disclosures(
    symbol: Optional[str] = None,
    disclosure_type: Optional[str] = None,
    limit: int = 10,
    market: Optional[str] = None,
) -> Dict[str, Any]:
    return await _run_sync_tool(_sync_get_disclosures, symbol, disclosure_type, limit, market)


def _resolve_stock_display_name(clean_sym: str, sym_mkt: str) -> str:
    """Resolve official Arabic/English company name for newly added portfolio symbols."""
    stock_name = clean_sym
    try:
        sb_lookup = _get_sb_for_market(sym_mkt)
        if sb_lookup is not None:
            s_res = (
                sb_lookup.from_("stocks")
                .select("name_ar, name")
                .eq("exchange", sym_mkt)
                .eq("symbol", clean_sym)
                .limit(1)
                .execute()
            )
            if s_res.data and isinstance(s_res.data[0], dict):
                stock_name = s_res.data[0].get("name_ar") or s_res.data[0].get("name") or clean_sym
    except Exception:
        pass
    if stock_name == clean_sym:
        stock_name = _alias_name_for_symbol(clean_sym, sym_mkt) or clean_sym
    return stock_name


_MARKET_TURNOVER_THRESHOLDS: Dict[str, Tuple[float, float, float]] = {
    "EGX": (50_000.0, 1_500_000.0, 5_000_000.0),      # EGP
    "TADAWUL": (5_000.0, 150_000.0, 500_000.0),       # SAR
    "QSE": (5_000.0, 150_000.0, 500_000.0),           # QAR
    "DFM": (5_000.0, 150_000.0, 500_000.0),           # AED
    "ADX": (5_000.0, 150_000.0, 500_000.0),           # AED
    "KSE": (400.0, 12_000.0, 40_000.0),               # KWD
}


def _assess_stock_liquidity(
    hist_rows: List[Dict[str, Any]],
    ind_row: Dict[str, Any],
    price: Optional[float],
    exchange: str,
) -> Dict[str, Any]:
    """Unified liquidity & intraday pacing classifier shared by manage_portfolio and optimize_portfolio."""
    exch_code = _normalize_market_code(exchange)
    vols = [float(r["volume"]) for r in (hist_rows or [])[:10] if r.get("volume") is not None]
    has_vol_hist = len(vols) >= 3
    avg_vol_5 = (sum(vols[:5]) / len(vols[:5])) if vols else None
    avg_vol_10 = (sum(vols) / len(vols)) if vols else None
    zero_vol_days_10 = sum(1 for v in vols if v <= 0)
    avg_turnover_10 = (avg_vol_10 * price) if (avg_vol_10 is not None and price is not None) else None

    rv_info = resolve_intraday_r_vol(
        _safe_float(ind_row.get("r_vol")),
        ind_row.get("date"),
        exchange=exch_code,
        ohlcv_rows=hist_rows,
    )
    eff_r_vol = rv_info["effective_r_vol"]
    thr = _MARKET_TURNOVER_THRESHOLDS.get(exch_code)
    illiquid_thr, thin_thr, bluechip_thr = thr if thr is not None else (None, None, None)

    is_illiquid = bool(
        has_vol_hist
        and (
            (avg_vol_5 is not None and avg_vol_5 <= 0)
            or zero_vol_days_10 >= 4
            or (illiquid_thr is not None and avg_turnover_10 is not None and avg_turnover_10 < illiquid_thr)
        )
    )
    is_high_turnover_bluechip = bool(
        not is_illiquid
        and bluechip_thr is not None
        and avg_turnover_10 is not None
        and avg_turnover_10 >= bluechip_thr
    )
    is_thin_liquidity = bool(
        is_illiquid
        or (
            eff_r_vol is not None
            and eff_r_vol < 0.45
            and rv_info["r_vol_mode"] not in ("prev_close_fallback", "intraday_unavailable")
            and not is_high_turnover_bluechip
        )
        or (thin_thr is not None and avg_turnover_10 is not None and avg_turnover_10 < thin_thr)
    )
    return {
        "r_vol": eff_r_vol,
        "rv_info": rv_info,
        "avg_vol_10": avg_vol_10,
        "zero_vol_days_10": zero_vol_days_10,
        "is_illiquid": is_illiquid,
        "is_thin_liquidity": is_thin_liquidity,
    }


def _portfolio_price_history(sb, exchange, symbols, *, since=None):
    """Stay below PostgREST's 1,000-row cap without shrinking the risk window."""
    if not symbols:
        return []
    per_symbol = min(120, 2400 // len(symbols))
    batch_size = max(1, 1000 // per_symbol)
    rows = []
    for start in range(0, len(symbols), batch_size):
        batch = symbols[start:start + batch_size]
        query = (sb.from_("stock_prices").select("symbol, date, close, volume")
                 .eq("exchange", exchange).in_("symbol", batch))
        if since:
            query = query.gte("date", since)
        result = query.order("date", desc=True).limit(len(batch) * per_symbol).execute()
        rows.extend(result.data or [])
    return rows


def _portfolio_quote(ind: Dict[str, Any], bars: List[Dict[str, Any]]) -> Tuple[Optional[float], Optional[float], Optional[str]]:
    """Take price and daily change from one dated session; indicators are a fallback."""
    def day(row: Dict[str, Any]) -> Optional[str]:
        raw = str(row.get("date") or row.get("trading_date") or "")[:10]
        try:
            return datetime.strptime(raw, "%Y-%m-%d").date().isoformat()
        except ValueError:
            return None

    by_day: Dict[str, float] = {}
    for row in bars:
        d, price = day(row), _safe_price(row.get("close"))
        if d and price is not None and price > 0:
            by_day.setdefault(d, price)
    dates = sorted(by_day, reverse=True)
    tech_date, tech_close = day(ind), _safe_price(ind.get("close"))
    tech_close = tech_close if tech_close is not None and tech_close > 0 else None
    tech_change = _safe_float(ind.get("change_pct"))
    if dates and (tech_close is None or tech_date is None or dates[0] >= tech_date):
        close = by_day[dates[0]]
        change = ((close / by_day[dates[1]]) - 1) * 100 if len(dates) > 1 else None
        if change is None and tech_date == dates[0] and tech_close == close:
            change = tech_change
        return close, round(change, 2) if change is not None else None, dates[0]
    if tech_close is not None:
        return tech_close, tech_change if tech_date else None, tech_date
    return None, None, None


def _portfolio_financial_flags(net_income: Optional[float], eps: Optional[float], book_value: Optional[float]) -> Tuple[bool, bool]:
    # Negative ROE can come from negative equity even when earnings are positive.
    earnings = net_income if net_income is not None else eps
    return bool(earnings is not None and earnings < 0), bool(book_value is not None and book_value < 0)


def _build_portfolio_view_payload(
    sb: Any,
    holdings: List[Dict[str, Any]],
    watchlist_only: List[Dict[str, Any]],
    cash: float,
) -> Dict[str, Any]:
    """Shared live-quote enrichment & P&L calculator for both website and Telegram-only portfolios."""
    if not holdings:
        if watchlist_only:
            wl_syms = ", ".join(w["symbol"] for w in watchlist_only[:10])
            msg = (
                f"لديك {len(watchlist_only)} سهم مسجل في قائمة المتابعة بدون تحديد كمية ({wl_syms}). "
                "أرسل لي الكمية وسعر الشراء لأي سهم لتسجيله في حسابات المحفظة الفعلية."
            )
        else:
            msg = "محفظتك فاضية حالياً. تقدر تضيف أسهمك هنا بالكتابة أو برفع سكرين شوت لمحفظتك وهحللها فوراً."
        return {
            "status": "success",
            "operation": "view",
            "message": msg,
            "positions_count": 0,
            "positions": [],
            "watchlist_count": len(watchlist_only),
            "watchlist_positions": watchlist_only,
            "cash_balance": round(cash, 2),
            "portfolio_is_empty": True,
            "portfolio_note_ar": (
                "⚠️ حقيقة حتمية من قاعدة البيانات: لا يوجد أي مركز مفتوح مسجّل لهذا الحساب الآن "
                f"(positions_count = 0، watchlist_count = {len(watchlist_only)}، الكاش المتاح = {round(cash, 2):,.2f}). "
                "يُمنع سرد أي أسهم كمراكز مملوكة أو نقل أرقام محفظة من صورة/رد سابق؛ "
                "اذكر أن الحساب بلا مراكز مسجلة، وابنِ أي خطة على الكاش فقط، واطلب إضافة الصفقات "
                "(أو إرسال كشف المحفظة) لتسجيلها أولاً."
                + (
                    " الأسهم الموجودة هي قائمة متابعة بدون كمية/تكلفة، وليست مراكز مملوكة."
                    if watchlist_only
                    else ""
                )
            ),
            "totals": {
                "positions_count": 0,
                "cost_basis": 0.0,
                "market_value": 0.0,
                "profit_value": 0.0,
                "profit_pct": 0.0,
                "equity": round(cash, 2),
            },
        }

    symbols = list({str(p.get("symbol", "")).upper() for p in holdings if p.get("symbol")})
    egx_syms: List[str] = []
    non_egx_by_mkt: Dict[str, List[str]] = {}
    for s in symbols:
        norm_s, mkt = _resolve_symbol_and_market(s)
        if mkt == "EGX":
            egx_syms.append(s)
        else:
            non_egx_by_mkt.setdefault(mkt, []).append(norm_s)

    # Key quote maps by (exchange, symbol) so overlapping tickers (e.g. EGX ADIB vs ADX ADIB.AD) never collide!
    price_map: Dict[Tuple[str, str], Optional[float]] = {}
    change_map: Dict[Tuple[str, str], Optional[float]] = {}
    date_map: Dict[Tuple[str, str], Optional[str]] = {}
    tech_map: Dict[Tuple[str, str], Dict[str, Any]] = {}
    wyckoff_map: Dict[Tuple[str, str], Dict[str, Any]] = {}

    fund_map: Dict[Tuple[str, str], Dict[str, Any]] = {}
    price_hist_by_sym: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}

    if egx_syms:
        try:
            tech_res = (
                sb.from_("stock_technical_indicators")
                .select("symbol, exchange, close, change_pct, date, rsi_14, ema_50, ema_200, macd_histogram, bb_lower, bb_upper, atr_14, r_vol, king_ai_score")
                .in_("symbol", egx_syms)
                .order("date", desc=True)
                .limit(max(len(egx_syms) * 5, 30))
                .execute()
            )
            for row in tech_res.data or []:
                row_exch = str(row.get("exchange") or "EGX").upper()
                if row_exch != "EGX":
                    continue
                s = str(row.get("symbol", "")).upper()
                k = ("EGX", s)
                if s and k not in price_map:
                    price_map[k] = _safe_price(row.get("close"))
                    change_map[k] = _safe_float(row.get("change_pct"))
                    date_map[k] = _portfolio_quote(row, [])[2]
                    tech_map[k] = row
        except Exception:
            pass

        try:
            wyck_res = (
                sb.from_("stock_scans_summary")
                .select("symbol, wyckoff_phase, acc_score, dist_score, signal")
                .in_("symbol", egx_syms)
                .order("scan_date", desc=True)
                .limit(max(len(egx_syms) * 3, 20))
                .execute()
            )
            for row in wyck_res.data or []:
                s = str(row.get("symbol", "")).upper()
                k = ("EGX", s)
                if s and k not in wyckoff_map:
                    wyckoff_map[k] = row
        except Exception:
            pass

        try:
            sf_res = (
                sb.from_("stock_fundamentals")
                .select("symbol, fund_score, data")
                .eq("exchange", "EGX")
                .in_("symbol", egx_syms)
                .limit(len(egx_syms) + 5)
                .execute()
            )
            for row in sf_res.data or []:
                s = str(row.get("symbol", "")).upper()
                if s and ("EGX", s) not in fund_map:
                    fund_map[("EGX", s)] = row
        except Exception:
            pass

        try:
            for row in _portfolio_price_history(sb, "EGX", egx_syms):
                s = str(row.get("symbol", "")).upper()
                if s:
                    lst = price_hist_by_sym.setdefault(("EGX", s), [])
                    if len(lst) < 120:
                        lst.append(row)
        except Exception:
            pass

        missing_egx = [s for s in egx_syms if not price_map.get(("EGX", s)) and not price_hist_by_sym.get(("EGX", s))]
        if missing_egx:
            try:
                sp_res = (
                    sb.from_("stock_prices")
                    .select("symbol, close, change_pct, date")
                    .eq("exchange", "EGX")
                    .in_("symbol", missing_egx)
                    .order("date", desc=True)
                    .limit(max(len(missing_egx) * 5, 30))
                    .execute()
                )
                for row in sp_res.data or []:
                    s = str(row.get("symbol", "")).upper()
                    k = ("EGX", s)
                    if s and not price_map.get(k):
                        price_map[k], change_map[k], date_map[k] = _portfolio_quote(row, [row])
            except Exception:
                pass

    for exch_code, exch_syms in non_egx_by_mkt.items():
        sb_exch = _get_sb_for_market(exch_code)
        if sb_exch is None:
            continue
        try:
            ti_cols_str, order_col = _saudi_ti_select_and_order(sb_exch)
            tech_res = (
                sb_exch.from_("stock_technical_indicators")
                .select(ti_cols_str)
                .eq("exchange", exch_code)
                .in_("symbol", exch_syms)
                .order(order_col, desc=True)
                .limit(max(len(exch_syms) * 5, 30))
                .execute()
            )
            for row in tech_res.data or []:
                s_norm = str(row.get("symbol", "")).upper()
                k = (exch_code, s_norm)
                if s_norm and k not in price_map:
                    price_map[k] = _safe_price(row.get("close"))
                    change_map[k] = _safe_float(row.get("change_pct"))
                    date_map[k] = _portfolio_quote(row, [])[2]
                    tech_map[k] = row
        except Exception:
            pass

        missing_exch = [s for s in exch_syms if (exch_code, s) not in price_map]
        if missing_exch:
            exch_ohlcv = _fetch_saudi_ohlcv_for_symbols(sb_exch, missing_exch, limit_per_sym=5, exchange=exch_code)
            for s_norm, bars in exch_ohlcv.items():
                if bars:
                    k = (exch_code, s_norm)
                    fallback_row = bars[0] if bars else {}
                    price_map[k], change_map[k], date_map[k] = _portfolio_quote(fallback_row, bars)

    enriched = []
    fcf_by_pos_key: Dict[str, Optional[float]] = {}
    for p in holdings:
        s = str(p.get("symbol", "")).upper()
        norm_s, mkt = _resolve_symbol_and_market(s)
        curr = _currency_for_symbol(norm_s or s, mkt)
        qty = _safe_float(p.get("quantity"), 4)
        entry = _safe_price(p.get("entry_price"))
        last_price = price_map.get((mkt, s)) if (mkt, s) in price_map else price_map.get((mkt, norm_s))
        change_pct = change_map.get((mkt, s)) if (mkt, s) in change_map else change_map.get((mkt, norm_s))

        quote_date = date_map.get((mkt, s)) or date_map.get((mkt, norm_s))
        hist_rows = price_hist_by_sym.get((mkt, s)) or price_hist_by_sym.get((mkt, norm_s)) or []
        if hist_rows:
            indicator = tech_map.get((mkt, s)) or tech_map.get((mkt, norm_s)) or {}
            resolved_price, resolved_change, resolved_date = _portfolio_quote(indicator, hist_rows)
            if resolved_price is not None:
                last_price, change_pct, quote_date = resolved_price, resolved_change, resolved_date

        valid_entry = entry is not None and entry > 0
        cost_basis = (qty * entry) if (qty is not None and valid_entry) else None
        market_value = (qty * last_price) if (qty is not None and last_price is not None) else None
        profit_value = (market_value - cost_basis) if (cost_basis is not None and market_value is not None) else None
        profit_pct = ((profit_value / cost_basis) * 100) if (cost_basis and cost_basis > 0 and profit_value is not None) else None

        t_row = tech_map.get((mkt, s)) or tech_map.get((mkt, norm_s)) or {}
        w_row = wyckoff_map.get((mkt, s)) or wyckoff_map.get((mkt, norm_s)) or {}
        hist_rows = price_hist_by_sym.get((mkt, s)) or price_hist_by_sym.get((mkt, norm_s)) or []
        adj_ema50, adj_ema200, sp_factor, sp_adj_flag = _detect_and_adjust_price_split(
            hist_rows,
            _safe_price(t_row.get("ema_50")),
            _safe_price(t_row.get("ema_200")),
            last_price,
        )
        f_row = fund_map.get((mkt, s)) or fund_map.get((mkt, norm_s)) or {}
        f_score = _safe_float(f_row.get("fund_score"))
        norm_fd, _ = _normalize_split_adjusted_fundamentals(f_row.get("data"), last_price, split_factor=sp_factor)
        f_eps = _safe_float(norm_fd.get("eps") if norm_fd.get("eps") is not None else norm_fd.get("trailing_eps"), 4)
        f_ni = _safe_float(norm_fd.get("netIncome") if norm_fd.get("netIncome") is not None else norm_fd.get("net_income"), 2)
        f_bvps = _safe_float(norm_fd.get("bookValuePerShare") if norm_fd.get("bookValuePerShare") is not None else norm_fd.get("bvps"), 4)
        f_pe = _safe_float(norm_fd.get("peRatio") if norm_fd.get("peRatio") is not None else norm_fd.get("pe_ratio"))
        f_roe = _safe_float(norm_fd.get("roe") if norm_fd.get("roe") is not None else norm_fd.get("return_on_equity"))
        f_fcf = _safe_float(norm_fd.get("freeCashFlow") if norm_fd.get("freeCashFlow") is not None else norm_fd.get("free_cash_flow"), 2)
        fcf_by_pos_key[s] = f_fcf

        liq_info = _assess_stock_liquidity(hist_rows, t_row, last_price, mkt)
        rv_info_pf = liq_info["rv_info"]
        r_vol = liq_info["r_vol"]
        is_illiquid = liq_info["is_illiquid"]
        is_thin_liquidity = liq_info["is_thin_liquidity"]
        is_loss_making, is_negative_equity = _portfolio_financial_flags(f_ni, f_eps, f_bvps)
        is_sharia = is_sharia_compliant(s, market=mkt) if mkt in ("EGX", "TADAWUL") else None

        sup_est, res_est, _, _ = _sanitize_support_resistance_levels(
            last_price,
            _safe_price(t_row.get("bb_lower")),
            _safe_price(t_row.get("bb_upper")),
            bb_low=_safe_price(t_row.get("bb_lower")),
            bb_up=_safe_price(t_row.get("bb_upper")),
            atr=_safe_price(t_row.get("atr_14")),
        )
        pos_entry: Dict[str, Any] = {
            "id": p.get("id"),
            "symbol": s,
            "market": _ui_market_label(mkt),
            "currency": curr,
            "name": p.get("name") or s,
            "quantity": qty,
            "entry_price": entry,
            "last_price": last_price,
            "change_pct": change_pct,
            "price_as_of": quote_date,
            "ema_as_of": t_row.get("date") or (str(t_row["updated_at"])[:10] if t_row.get("updated_at") else None),
            "profitability_basis": profitability_basis(
                f_ni, norm_fd.get("revenue", norm_fd.get("total_revenue")), f_eps,
                norm_fd.get("net_margin_pct", norm_fd.get("netMargin"))
            ),
            "net_income": f_ni,
            "book_value_per_share": f_bvps,
            "market_value": round(market_value, 2) if market_value is not None else None,
            "cost_basis": round(cost_basis, 2) if cost_basis is not None else None,
            "profit_value": round(profit_value, 2) if profit_value is not None else None,
            "profit_pct": round(profit_pct, 2) if profit_pct is not None else None,
            "rsi_14": _safe_float(t_row.get("rsi_14")),
            "ema_50": adj_ema50,
            "ema_200": adj_ema200,
            "macd_histogram": _safe_float(t_row.get("macd_histogram"), 4),
            "support_est": sup_est,
            "resistance_est": res_est,
            "r_vol": r_vol,
            **(
                {
                    "r_vol_mode": rv_info_pf["r_vol_mode"],
                    "r_vol_note_ar": rv_info_pf["r_vol_note_ar"],
                }
                if rv_info_pf["is_intraday_adjusted"] and rv_info_pf.get("r_vol_note_ar")
                else {}
            ),
            "king_ai_score": _normalize_king_ai_score(t_row.get("king_ai_score")),
            "wyckoff_phase": _localize_wyckoff_phase(w_row.get("wyckoff_phase")),
            "acc_score": _safe_float(w_row.get("acc_score")),
            "dist_score": _safe_float(w_row.get("dist_score")),
            "fund_score": f_score,
            "pe_ratio": f_pe,
            "eps": f_eps,
            "roe_pct": f_roe,
            "is_loss_making": is_loss_making,
            "is_negative_equity": is_negative_equity,
            "is_illiquid": is_illiquid,
            "is_thin_liquidity": is_thin_liquidity,
            "is_sharia_compliant": is_sharia,
            "added_at": p.get("added_at"),
        }
        if last_price and adj_ema50:
            pos_entry["ema50_position_ar"] = f"فوق EMA50 ({adj_ema50}) ✅" if last_price >= adj_ema50 else f"تحت EMA50 ({adj_ema50}) 🔴"
        if last_price and adj_ema200:
            pos_entry["ema200_position_ar"] = f"فوق EMA200 ({adj_ema200}) ✅" if last_price >= adj_ema200 else f"تحت EMA200 ({adj_ema200}) 🔴"
        if sp_adj_flag:
            pos_entry["split_adjusted_ema"] = True
        enriched.append(pos_entry)

    # Public filing lookup uses only market identity and dated observations;
    # no quantities, customer identity, cost basis or other account data.
    rights_inputs = []
    egx_positions = []
    egx_history_for_rights = {}
    for item in enriched:
        sym, market = _resolve_symbol_and_market(item["symbol"])
        if market != "EGX":
            continue
        rights_inputs.append({"symbol": sym, "date": item.get("price_as_of"),
                              "change_pct": item.get("change_pct")})
        egx_positions.append((sym, item))
        egx_history_for_rights[sym] = price_hist_by_sym.get(("EGX", item["symbol"])) or price_hist_by_sym.get(("EGX", sym)) or []
    rights_contexts = rights_price_contexts(rights_inputs, bars_by_symbol=egx_history_for_rights)
    for sym, item in egx_positions:
        ctx = rights_contexts.get(sym)
        if ctx:
            apply_rights_price_context(item, ctx)
            item["profit_value"] = item["profit_pct"] = None
            item["profit_comparable"] = False

    distinct_currs = {str(p.get("currency") or "ج.م") for p in enriched}
    egp_positions = [p for p in enriched if (p.get("currency") or "ج.م") == "ج.م"]
    has_multi_currency = len(distinct_currs) > 1
    has_non_egp = any(c != "ج.م" for c in distinct_currs)
    base_currency = "ج.م" if egp_positions else str(enriched[0].get("currency") or "ج.م")
    base_positions = [p for p in enriched if (p.get("currency") or "ج.م") == base_currency]
    eff_cash_for_totals = cash if base_currency == "ج.م" else 0.0
    base_ids = {id(p) for p in base_positions}
    quote_days = sorted({p["price_as_of"] for p in base_positions if p.get("price_as_of")})
    price_snapshot_complete = len(quote_days) == 1 and all(
        p.get("price_as_of") and p.get("market_value") is not None for p in base_positions
    )

    has_unknown_cost = any(p["cost_basis"] is None for p in base_positions)
    total_cost = None if has_unknown_cost else sum(p["cost_basis"] or 0 for p in base_positions)
    has_unknown_val = any(p["market_value"] is None for p in base_positions)
    total_value = None if has_unknown_val else sum(p["market_value"] or 0 for p in base_positions)
    incomparable = sum(p.get("profit_comparable") is False for p in base_positions)
    total_profit = (
        total_value - total_cost if total_cost is not None and total_value is not None and not incomparable else None
    )
    total_profit_pct = ((total_profit / total_cost) * 100) if (total_cost and total_cost > 0 and total_profit is not None) else None
    equity = (total_value + eff_cash_for_totals) if total_value is not None else eff_cash_for_totals

    denom_w = equity if total_value is not None and equity > 0 else 0.0
    exit_priority_syms: List[str] = []
    frozen_liquidity_syms: List[str] = []
    trim_excess_syms: List[str] = []
    hold_core_syms: List[str] = []
    hold_watch_syms: List[str] = []
    do_not_buy_syms: List[str] = []
    conc_warnings: List[str] = []
    exit_cash_freed = 0.0
    trim_cash_freed = 0.0

    for item in enriched:
        val_i = item.get("market_value")
        same_totals_currency = id(item) in base_ids
        w_pct = round((float(val_i) / float(denom_w)) * 100.0, 1) if (same_totals_currency and denom_w > 0 and val_i is not None) else 0.0
        item["weight_pct"] = w_pct
        lp = _safe_price(item.get("last_price"))
        e50 = _safe_price(item.get("ema_50"))
        e200 = _safe_price(item.get("ema_200"))
        below_both = bool(lp and e50 and e200 and lp < e50 and lp < e200)
        pe_v = _safe_float(item.get("pe_ratio"))
        fs_v = _safe_float(item.get("fund_score"))
        chk_fcf = fcf_by_pos_key.get(str(item.get("symbol") or "").upper())
        sym_u = str(item.get("symbol") or "").upper()
        loss_mk = bool(item.get("is_loss_making"))
        neg_eq = bool(item.get("is_negative_equity"))
        illq = bool(item.get("is_illiquid"))
        thin = bool(item.get("is_thin_liquidity"))

        if w_pct >= 16.0:
            conc_warnings.append(f"{sym_u} يمثل {w_pct}% من المحفظة (تركّز مرتفع)")

        reasons: List[str] = []
        over_and_weak = bool(pe_v is not None and pe_v > 30.0 and ((chk_fcf is not None and chk_fcf < 0) or (lp and e50 and lp < e50)))
        heavy_trim = bool(w_pct >= 16.0 and ((pe_v is not None and pe_v > 30.0) or (fs_v is not None and fs_v < 55.0) or below_both))

        if illq:
            frozen_liquidity_syms.append(sym_u)
        if illq or neg_eq or (loss_mk and (fs_v is None or fs_v < 50.0)):
            rot_act = "EXIT_PRIORITY"
            forbidden = True
            if illq:
                reasons.append("سيولة منعدمة / تداول صفري")
            if neg_eq:
                reasons.append("حقوق ملكية سالبة")
            if loss_mk:
                reasons.append("شركة خاسرة وتقييم مالي ضعيف")
            if same_totals_currency and not illq:
                exit_cash_freed += float(val_i or 0.0)
            exit_priority_syms.append(sym_u)
        elif heavy_trim or over_and_weak:
            rot_act = "TRIM_EXCESS"
            forbidden = bool((pe_v is not None and pe_v > 30.0) or loss_mk)
            if w_pct >= 16.0:
                reasons.append(f"تركّز وزن مرتفع ({w_pct}%)")
            if pe_v is not None and pe_v > 30.0:
                reasons.append(f"مكرر ربحية متضخم (P/E={pe_v:.1f}x)")
            if below_both:
                reasons.append("اتجاه هابط تحت EMA50 و EMA200")
            if same_totals_currency:
                trim_cash_freed += float(val_i or 0.0) * 0.33
            trim_excess_syms.append(sym_u)
        elif (not loss_mk) and (fs_v is not None and fs_v >= 65.0) and (pe_v is None or pe_v <= 22.0):
            rot_act = "HOLD_CORE"
            forbidden = False
            reasons.append(f"أساسيات قوية (تقييم مالي {fs_v:.0f}/100)" + (" + سيولة ضعيفة نسبياً (لا تتجاوز 15%)" if thin else ""))
            hold_core_syms.append(sym_u)
        else:
            rot_act = "HOLD_WATCH"
            forbidden = bool(loss_mk or (pe_v is not None and pe_v > 30.0))
            reasons.append("يُحتفظ به بمراقبة الوقف دون اندفاع للشراء")
            hold_watch_syms.append(sym_u)

        if forbidden and sym_u not in do_not_buy_syms:
            do_not_buy_syms.append(sym_u)
        _ROT_AR_LABELS = {
            "EXIT_PRIORITY": "أولوية خروج 🔴",
            "TRIM_EXCESS": "تخفيف التركّز 🟠",
            "HOLD_CORE": "احتفاظ أساسي 🟢",
            "HOLD_WATCH": "مراقبة دون تعزيز 🟡",
        }
        item["rotation_action"] = rot_act
        item["rotation_action_ar"] = "تجميد لحين عودة سيولة التداول" if illq else _ROT_AR_LABELS.get(rot_act, "مراقبة")
        item["rotation_cash_realizable"] = not illq
        item["rotation_reason_ar"] = " — ".join(reasons)
        item["forbidden_to_buy"] = forbidden

    totals_by_market: Dict[str, Dict[str, Any]] = {}
    if non_egx_by_mkt or has_non_egp:
        seen_mkts: Dict[str, Tuple[str, str, str]] = {}
        for x in enriched:
            m_lbl = str(x.get("market") or "EGX")
            curr_p = str(x.get("currency") or "ج.م")
            m_key = f"{m_lbl} ({curr_p})" if (m_lbl == "EGX" and curr_p != "ج.م") else m_lbl
            if m_key not in seen_mkts:
                seen_mkts[m_key] = (m_lbl, curr_p, m_key)
        for m_key, (m_lbl, curr_lbl, _) in seen_mkts.items():
            sub = [
                x for x in enriched
                if str(x.get("market") or "EGX") == m_lbl and str(x.get("currency") or "ج.م") == curr_lbl
            ]
            if sub:
                sub_cost = sum(x["cost_basis"] or 0 for x in sub) if all(x["cost_basis"] is not None for x in sub) else None
                sub_val = sum(x["market_value"] or 0 for x in sub) if all(x["market_value"] is not None for x in sub) else None
                sub_pnl = (sub_val - sub_cost) if (
                    sub_val is not None and sub_cost is not None
                    and all(x.get("profit_comparable") is not False for x in sub)
                ) else None
                totals_by_market[m_key] = {
                    "market": m_lbl,
                    "currency": curr_lbl,
                    "positions_count": len(sub),
                    "cost_basis": round(sub_cost, 2) if sub_cost is not None else None,
                    "market_value": round(sub_val, 2) if sub_val is not None else None,
                    "profit_value": round(sub_pnl, 2) if sub_pnl is not None else None,
                }

    profitable_items = [p for p in base_positions if p.get("profit_value") is not None and float(p["profit_value"]) > 0]
    losing_items = [p for p in base_positions if p.get("profit_value") is not None and float(p["profit_value"]) < 0]
    breakeven_items = [p for p in base_positions if p.get("profit_value") is not None and float(p["profit_value"]) == 0]
    profitable_items_sorted = sorted(profitable_items, key=lambda x: float(x.get("profit_pct") or 0.0), reverse=True)

    res_payload: Dict[str, Any] = {
        "status": "success",
        "operation": "view",
        "message": (
            f"محفظتك تحتوي على {len(enriched)} سهم."
            + (f" ويوجد {len(watchlist_only)} سهم آخر في قائمة المتابعة بدون كمية محددة." if watchlist_only else "")
        ),
        "positions_count": len(enriched),
        "positions": enriched,
        "portfolio_ma_buckets": portfolio_ma_buckets(enriched),
        "watchlist_count": len(watchlist_only),
        "watchlist_positions": watchlist_only,
        "cash_balance": round(cash, 2),
        "totals": {
            "positions_count": len(base_positions),
            "currency": base_currency,
            "price_as_of": quote_days[0] if price_snapshot_complete else None,
            "price_dates": quote_days,
            "price_snapshot_complete": price_snapshot_complete,
            "cash": round(eff_cash_for_totals, 2),
            "unpriced_positions_count": sum(p.get("market_value") is None for p in base_positions),
            "cost_basis": round(total_cost, 2) if total_cost is not None else None,
            "market_value": round(total_value, 2) if total_value is not None else None,
            "profit_value": round(total_profit, 2) if total_profit is not None else None,
            "profit_pct": round(total_profit_pct, 2) if total_profit_pct is not None else None,
            "equity": round(equity, 2) if total_value is not None else None,
            "profitable_positions_count": len(profitable_items),
            "profitable_symbols": [
                f"{p['symbol']} ({float(p.get('profit_pct') or 0):+.2f}%)"
                for p in profitable_items_sorted
            ],
            "losing_positions_count": len(losing_items),
            "breakeven_positions_count": len(breakeven_items),
            **({
                "incomparable_profit_positions_count": incomparable,
                "portfolio_valuation_scope_ar": (
                    "القيمة السوقية للأسهم المسجلة فقط دون حقوق غير مثبتة. "
                    "لا تستنتج صافي ربح أو خسارة للمحفظة من طرح التكلفة عند غياب تسوية الحقوق."
                ),
            } if incomparable else {}),
            **(
                {
                    "has_multi_currency": True,
                    "multi_currency_note_ar": (
                        "المجاميع الرئيسية بالجنيه المصري فقط؛ المراكز المقومة بعملات أخرى "
                        "(مثل الدولار $ أو الريال ر.س) مفصولة في totals_by_market لمنع جمع عملات مختلفة."
                    ),
                }
                if has_multi_currency
                else {}
            ),
        },
    }
    if total_value is not None and equity and equity > 0:
        from api.agentic_chat.domain_facts import cash_target_amount
        res_payload["totals"]["illustrative_cash_targets"] = [
            cash_target_amount(equity, eff_cash_for_totals, pct) for pct in (5, 10, 15, 20, 25, 30)
        ]
    if totals_by_market:
        res_payload["totals_by_market"] = totals_by_market
    if not enriched:
        res_payload["portfolio_is_empty"] = True
        res_payload["portfolio_note_ar"] = (
            "⚠️ حقيقة حتمية من قاعدة البيانات: لا يوجد أي مركز مفتوح مسجّل لهذا الحساب الآن "
            f"(positions_count = 0، watchlist_count = {len(watchlist_only)}، الكاش المتاح = {round(cash, 2):,.2f}). "
            "يُمنع سرد أي أسهم كمراكز مملوكة أو نقل أرقام محفظة من صورة/رد سابق؛ "
            "اذكر أن الحساب بلا مراكز مسجلة، وابنِ أي خطة على الكاش فقط، واطلب إضافة الصفقات "
            "(أو إرسال كشف المحفظة) لتسجيلها أولاً."
        )
        if watchlist_only:
            res_payload["portfolio_note_ar"] += (
                " الأسهم الموجودة هي قائمة متابعة بدون كمية/تكلفة، وليست مراكز مملوكة."
            )
    if enriched:
        exit_cash_r = round(exit_cash_freed, 2)
        trim_cash_r = round(trim_cash_freed, 2)
        total_freed_r = round(exit_cash_freed + trim_cash_freed, 2)
        res_payload["portfolio_rotation_matrix"] = {
            "exit_priority_symbols": exit_priority_syms,
            "zero_liquidity_frozen_symbols": frozen_liquidity_syms,
            "zero_liquidity_note_ar": "المراكز عديمة السيولة مجمّدة لحين عودة التداول؛ لا تدخل قيمتها المرجعية في حصيلة بيع أو ميزانية شراء.",
            "trim_excess_symbols": trim_excess_syms,
            "hold_core_symbols": hold_core_syms,
            "hold_watch_symbols": hold_watch_syms,
            "do_not_buy_symbols": do_not_buy_syms,
            "exit_priority_cash_freed": exit_cash_r,
            "trim_excess_cash_freed": trim_cash_r,
            "estimated_cash_freed_from_exits": exit_cash_r,
            "estimated_total_cash_freed": total_freed_r,
            "cash_freed_breakdown_ar": (
                f"تصفية أسهم أولوية الخروج فقط تحرّر {exit_cash_r:,.2f} "
                f"+ تخفيف التركّز (تقدير افتراضي عند تخفيف 33% فقط) يحرّر {trim_cash_r:,.2f} "
                f"= إجمالي {total_freed_r:,.2f} (تنبيه حاسم: لا تنسب الإجمالي الكلي لقائمة أولوية الخروج وحدها؛ "
                "وإذا شغّلت محرك التحسين الرياضي optimize_portfolio وباع أسهم تخفيف التركّز بنسبة 100% أو نسبة مختلفة، "
                "فاعتمد مجموع البيع الفعلي من tradeSummary في عنوان قسم تخفيف التركّز ليتطابق مع مجموع صفوف الجدول تماماً!)"
            ),
            "current_cash_pct": round((eff_cash_for_totals / equity) * 100.0, 1) if equity and equity > 0 else 0.0,
            "concentration_warnings": conc_warnings,
            "indicative_only": True,
            "unfunded_exit_symbols": [p["symbol"] for p in enriched
                if p["rotation_action"] == "EXIT_PRIORITY"
                and (p.get("is_illiquid") or p.get("market_value") is None)],
            "note_ar": (
                "مصفوفة القرار الحتمية: يُمنع منعاً باتاً اقتراح شراء أو تعزيز أي سهم في do_not_buy_symbols أو exit_priority_symbols "
                "(شركات خاسرة، حقوق ملكية سالبة، أو سيولة منعدمة). الأسهم في hold_core_symbols ذات أساسيات قوية."
            ),
        }

    # Enrich portfolio view with upcoming/pending cash dividends for user's held stocks
    port_divs: List[Dict[str, Any]] = []
    for p in enriched:
        psym = str(p.get("symbol") or "").upper()
        pqty = _safe_float(p.get("quantity"), 4) or 0.0
        pmkt = p.get("exchange") or p.get("market") or "EGX"
        if not psym or pqty <= 0:
            continue
        udiv = _lookup_upcoming_dividend(psym, pmkt)
        if udiv and udiv.get("amount"):
            gross = round(pqty * float(udiv["amount"]), 2)
            is_egx_div = str(udiv.get("exchange") or pmkt).upper() == "EGX"
            net = round(gross * 0.95, 2) if is_egx_div else gross
            port_divs.append({
                "symbol": psym,
                "exchange": udiv.get("exchange") or pmkt,
                "shares_held": pqty,
                "coupon_per_share": udiv["amount"],
                "gross_amount": gross,
                "net_amount_after_tax": net,
                "currency": udiv.get("currency_ar") or udiv.get("currency") or p.get("currency") or "ج.م",
                "ex_date": udiv.get("ex_date"),
                "record_date": udiv.get("record_date"),
                "pay_date": udiv.get("pay_date"),
                "days_until_ex": udiv.get("days_until_ex"),
                "status": udiv.get("status"),
                "entitlement_rule_ar": _dividend_entitlement_rule_ar(udiv.get("ex_date"), udiv.get("record_date"), pmkt),
            })
    if port_divs:
        res_payload["upcoming_dividends"] = port_divs
    return res_payload


def _load_tg_portfolio_state(sb: Any, telegram_user_id: int) -> Dict[str, Any]:
    res = (
        sb.from_("telegram_vip_chat_state")
        .select("portfolio_state")
        .eq("telegram_user_id", int(telegram_user_id))
        .limit(1)
        .execute()
    )
    rows = res.data or []
    raw_state = (rows[0].get("portfolio_state") if rows and isinstance(rows[0], dict) else None) or {}
    if not isinstance(raw_state, dict):
        raw_state = {}
    positions = raw_state.get("positions")
    if not isinstance(positions, list):
        positions = []
    cash = _safe_float(raw_state.get("cash_balance"), 2) or 0.0
    return {
        "cash_balance": cash,
        "positions": [dict(p) for p in positions if isinstance(p, dict) and p.get("symbol")],
    }


def _save_tg_portfolio_state(sb: Any, telegram_user_id: int, state: Dict[str, Any]) -> None:
    sb.from_("telegram_vip_chat_state").upsert(
        {
            "telegram_user_id": int(telegram_user_id),
            "portfolio_state": state,
            "updated_at": datetime.now(CAIRO_TZ).isoformat(),
        },
        on_conflict="telegram_user_id",
    ).execute()


def _resolve_cash_operation_amount(
    op: str,
    cash_amount: Optional[float],
    price: Optional[float],
    quantity: Optional[float],
) -> Optional[float]:
    amount = _safe_float(cash_amount, 2)
    if amount is None:
        amount = _safe_float(price, 2)
    if amount is None:
        amount = _safe_float(quantity, 2)
    if amount is None or amount < 0 or (op in ("add_cash", "deduct_cash") and amount == 0):
        return None
    return amount


def _compute_cash_mutation(op: str, current_cash: float, amount: float) -> Tuple[float, float, float]:
    """Return (cash_before, cash_after, shortfall) for set_cash / add_cash / deduct_cash."""
    cash_before = round(current_cash, 2)
    if op == "set_cash":
        new_cash = round(amount, 2)
        return cash_before, new_cash, 0.0
    if op == "add_cash":
        new_cash = round(current_cash + amount, 2)
        return cash_before, new_cash, 0.0
    shortfall = round(max(0.0, amount - current_cash), 2)
    new_cash = round(max(0.0, current_cash - amount), 2)
    return cash_before, new_cash, shortfall


def _apply_buy_cash_accounting(
    curr_lbl: str,
    current_cash: float,
    trade_val: float,
    deduct_from_cash: bool,
) -> Tuple[float, float, bool, float, str]:
    """Compute post-buy cash balance and human-clear accounting note for EGP vs non-EGP purchases."""
    cash_before = round(current_cash, 2)
    if not deduct_from_cash:
        return (
            cash_before,
            cash_before,
            False,
            0.0,
            f"لم يُخصم المبلغ من الكاش لأن deduct_from_cash=false (رصيد الكاش الحالي: {cash_before:,.2f} ج.م).",
        )
    if curr_lbl != "ج.م":
        return (
            cash_before,
            cash_before,
            False,
            0.0,
            (
                f"تنبيه عملة: قيمة الشراء ({trade_val:,.2f} {curr_lbl}) بعملة مختلفة عن رصيد الكاش بالجنيه المصري "
                f"({cash_before:,.2f} ج.م)، لذا لم تُخصم تلقائياً من رصيد الجنيه."
            ),
        )
    shortfall = round(max(0.0, trade_val - current_cash), 2)
    cash_after = round(max(0.0, current_cash - trade_val), 2)
    note = (
        f"تنبيه حسابي: تم خصم قيمة الشراء ({trade_val:,.2f} ج.م) تلقائياً من رصيد الكاش "
        f"({cash_before:,.2f} ← {cash_after:,.2f} ج.م) — يُمنع استدعاء deduct_cash أو set_cash مرة أخرى لهذه الصفقة!"
    )
    if shortfall > 0:
        note += f" (عجز سيولة مقداره {shortfall:,.2f} ج.م — هبط الرصيد إلى 0.00 ج.م)."
    return cash_before, cash_after, True, shortfall, note


def _compute_remaining_cash_affordable_shares(cash_after: Optional[float], unit_price: Optional[float]) -> Optional[int]:
    """Return whole shares purchasable with leftover EGP cash at `unit_price`."""
    if cash_after is None or unit_price is None or unit_price <= 0:
        return None
    return max(0, int(float(cash_after) // float(unit_price)))


def _avg_price_direction_label(
    has_existing: bool,
    old_entry: Optional[float],
    new_entry: Optional[float],
) -> str:
    if not has_existing or old_entry is None or old_entry <= 0 or new_entry is None:
        return "new"
    if new_entry < old_entry - 1e-6:
        return "decreased"
    if new_entry > old_entry + 1e-6:
        return "increased"
    return "unchanged"


def _manage_tg_json_portfolio(
    sb: Any,
    telegram_user_id: int,
    op: str,
    symbol: Optional[str],
    quantity: Optional[float],
    price: Optional[float],
    user_prompt: str,
    cash_amount: Optional[float],
    deduct_from_cash: bool = False,
) -> Dict[str, Any]:
    """Isolated zero-login portfolio storage backed by telegram_vip_chat_state.portfolio_state."""
    if op in ("view", "get"):
        try:
            state = _load_tg_portfolio_state(sb, telegram_user_id)
            holdings = [
                p for p in state["positions"]
                if p.get("quantity") is not None and (_safe_float(p.get("quantity")) or 0) > 0
            ]
            res = _build_portfolio_view_payload(sb, holdings, [], float(state.get("cash_balance") or 0.0))
            res["storage_mode"] = "telegram_private_only"
            return res
        except Exception as e:
            return {"status": "error", "message": f"تعذر استرجاع محفظتك: {str(e)}"}

    lock = _get_tg_portfolio_lock(int(telegram_user_id))
    with lock:
        if op in ("set_cash", "add_cash", "deduct_cash"):
            amount = _resolve_cash_operation_amount(op, cash_amount, price, quantity)
            if amount is None:
                return {
                    "status": "needs_clarification",
                    "operation": op,
                    "message": "يلزم تحديد مبلغ السيولة النقدية (الكاش) برقم واضح وموجب لتحديث رصيد المحفظة.",
                }
            state = _load_tg_portfolio_state(sb, telegram_user_id)
            current_cash = _safe_float(state.get("cash_balance"), 2) or 0.0
            cash_before, new_cash, shortfall = _compute_cash_mutation(op, current_cash, amount)
            state["cash_balance"] = new_cash
            _save_tg_portfolio_state(sb, telegram_user_id, state)
            msg = f"تم بنجاح تحديث رصيد الكاش (السيولة المتاحة) في محفظتك الخاصة على تليجرام إلى {new_cash:,.2f} ج.م."
            if op == "deduct_cash":
                msg = f"تم خصم {amount:,.2f} ج.م من الكاش في محفظتك الخاصة على تليجرام (الرصيد الآن {new_cash:,.2f} ج.م)."
                if shortfall > 0:
                    msg += f" تنبيه: المطلوب خصمه فاق الرصيد بمقدار {shortfall:,.2f} ج.م."
            return {
                "status": "success",
                "operation": op,
                "cash_before": cash_before,
                "cash_balance": new_cash,
                "cash_after": new_cash,
                "delta_cash": round(new_cash - cash_before, 2),
                **({"cash_shortfall": shortfall} if shortfall > 0 else {}),
                "skip_followup_view": True,
                "storage_mode": "telegram_private_only",
                "message": msg,
            }

        clean_sym, sym_mkt = _resolve_symbol_and_market(symbol)
        curr_lbl = _currency_for_symbol(clean_sym, sym_mkt)
        if not clean_sym:
            return {"status": "error", "message": "رمز السهم مطلوب لإجراء تعديل المحفظة."}

        state = _load_tg_portfolio_state(sb, telegram_user_id)
        positions: List[Dict[str, Any]] = state["positions"]
        existing_idx = next(
            (i for i, p in enumerate(positions) if str(p.get("symbol", "")).upper() == clean_sym),
            None,
        )
        existing = positions[existing_idx] if existing_idx is not None else None

        if op in ("add", "buy"):
            add_qty = _safe_float(quantity, 4)
            new_entry = _safe_float(price, 4)
            if add_qty is None or add_qty <= 0 or new_entry is None or new_entry <= 0:
                return {
                    "status": "needs_clarification",
                    "operation": op,
                    "symbol": clean_sym,
                    "message": (
                        f"يلزم تحديد عدد الأسهم (> 0) وسعر الشراء الفعلي (> 0) بوضوح لإضافة أو شراء {clean_sym} في محفظتك — "
                        "لا يُسمح بافتراض كمية أو سعر تلقائياً."
                    ),
                }
            if deduct_from_cash and curr_lbl == "ج.م":
                trade_value_required_tg = round(add_qty * new_entry, 2)
                available_cash_tg = _safe_float(state.get("cash_balance"), 2) or 0.0
                if available_cash_tg + 0.001 < trade_value_required_tg:
                    return {"status": "error", "operation": op, "symbol": clean_sym,
                            "cash_balance": available_cash_tg, "required_cash": trade_value_required_tg,
                            "message": "الكاش المسجل أقل من قيمة الشراء؛ لم أسجل العملية."}
            old_qty_snap = _safe_float(existing.get("quantity"), 4) or 0.0 if existing is not None else 0.0
            old_entry_snap = _safe_float(existing.get("entry_price"), 4) if existing is not None else None
            if existing is not None:
                new_qty = round(old_qty_snap + add_qty, 4)
                avg_entry = ((old_entry_snap * old_qty_snap) + (new_entry * add_qty)) / new_qty if (old_entry_snap and old_qty_snap > 0 and new_qty > 0) else new_entry
                avg_entry_stored = round(avg_entry, 4)
                positions[existing_idx]["quantity"] = new_qty
                positions[existing_idx]["entry_price"] = avg_entry_stored
                msg = f"تم بنجاح تحديث سهم {clean_sym} في محفظتك الخاصة: الإجمالي الآن {new_qty} سهم بمتوسط سعر {_safe_price(avg_entry_stored)} {curr_lbl}."
            else:
                new_qty = round(add_qty, 4)
                avg_entry_stored = round(new_entry, 4)
                stock_name = _resolve_stock_display_name(clean_sym, sym_mkt)
                positions.append({
                    "id": f"tg-{telegram_user_id}-{clean_sym}",
                    "symbol": clean_sym,
                    "name": stock_name,
                    "quantity": add_qty,
                    "entry_price": new_entry,
                    "status": "open",
                    "source": "telegram_private",
                    "added_at": datetime.now(CAIRO_TZ).isoformat(),
                })
                msg = f"تم بنجاح حفظ {add_qty} سهم من {clean_sym} في محفظتك الخاصة على تليجرام بسعر {_safe_price(new_entry)} {curr_lbl} (بدون الحاجة لحساب على الموقع)."
            trade_val = round(add_qty * new_entry, 2)
            current_cash_tg = _safe_float(state.get("cash_balance"), 2) or 0.0
            cash_before_tg, cash_after_tg, cash_deducted_tg, shortfall_tg, buy_cash_note_tg = _apply_buy_cash_accounting(
                curr_lbl, current_cash_tg, trade_val, bool(deduct_from_cash)
            )
            if cash_deducted_tg:
                state["cash_balance"] = cash_after_tg
            _save_tg_portfolio_state(sb, telegram_user_id, state)
            return {
                "status": "success",
                "operation": op,
                "symbol": clean_sym,
                "market": _ui_market_label(sym_mkt),
                "currency": curr_lbl,
                "storage_mode": "telegram_private_only",
                "skip_followup_view": True,
                "message": msg,
                "trade_summary": {
                    "action": "buy",
                    "symbol": clean_sym,
                    "quantity": add_qty,
                    "execution_price": new_entry,
                    "trade_value": trade_val,
                    "old_quantity": old_qty_snap,
                    "new_quantity": new_qty,
                    "old_avg_price": old_entry_snap,
                    "new_avg_price": avg_entry_stored,
                    "avg_price_direction": _avg_price_direction_label(existing is not None, old_entry_snap, avg_entry_stored),
                    "cash_before": cash_before_tg,
                    "cash_after": cash_after_tg,
                    "cash_deducted": cash_deducted_tg,
                    "cash_after_already_deducted": cash_deducted_tg,
                    "remaining_cash_affordable_shares": (
                        _compute_remaining_cash_affordable_shares(cash_after_tg, new_entry) if curr_lbl == "ج.م" else None
                    ),
                    **({"cash_shortfall": shortfall_tg} if shortfall_tg > 0 else {}),
                    "cash_note_ar": buy_cash_note_tg,
                },
            }

        if op in ("update",):
            if existing is None:
                return {"status": "error", "message": f"سهم {clean_sym} غير موجود في محفظتك الخاصة."}
            if quantity is None and price is None:
                return {"status": "error", "message": "يلزم تحديد الكمية أو السعر لتعديل المركز."}
            old_qty_u = _safe_float(existing.get("quantity"), 4)
            old_entry_u = _safe_float(existing.get("entry_price"), 4)
            new_qty_u = _safe_float(quantity, 4) if quantity is not None else old_qty_u
            new_entry_u = _safe_float(price, 4) if price is not None else old_entry_u
            if quantity is not None and (new_qty_u is None or new_qty_u <= 0):
                return {"status": "error", "message": "يجب أن تكون كمية الأسهم أكبر من الصفر."}
            if price is not None and (new_entry_u is None or new_entry_u <= 0):
                return {"status": "error", "message": "يجب أن يكون متوسط التكلفة أكبر من الصفر."}
            if quantity is not None:
                positions[existing_idx]["quantity"] = new_qty_u
            if price is not None:
                positions[existing_idx]["entry_price"] = new_entry_u
            _save_tg_portfolio_state(sb, telegram_user_id, state)
            upd_res: Dict[str, Any] = {
                "status": "success",
                "operation": op,
                "symbol": clean_sym,
                "storage_mode": "telegram_private_only",
                "skip_followup_view": True,
                "message": f"تم تعديل مركز سهم {clean_sym} في محفظتك الخاصة بنجاح.",
                "trade_summary": {
                    "action": "update",
                    "symbol": clean_sym,
                    "old_quantity": old_qty_u,
                    "new_quantity": new_qty_u,
                    "old_avg_price": old_entry_u,
                    "new_avg_price": new_entry_u,
                },
            }
            if quantity is not None and price is None and old_entry_u is not None:
                upd_res["note_ar"] = (
                    f"ملاحظة: تم تعديل الكمية فقط وبقي متوسط التكلفة مسجلاً عند {old_entry_u} {curr_lbl} — "
                    "إذا كان التعديل لإلغاء صفقة سابقة أو تصحيح مركز، مرّر السعر الأصلي (price) أيضاً حتى لا يبقى المتوسط متأثراً."
                )
            return upd_res

        if op in ("remove", "delete"):
            if existing is None:
                return {"status": "error", "message": f"سهم {clean_sym} غير موجود في محفظتك."}
            positions.pop(existing_idx)
            _save_tg_portfolio_state(sb, telegram_user_id, state)
            return {
                "status": "success",
                "operation": op,
                "symbol": clean_sym,
                "storage_mode": "telegram_private_only",
                "message": f"تم حذف سهم {clean_sym} من محفظتك الخاصة بنجاح.",
            }

        if op in ("sell",):
            if existing is None:
                return {"status": "error", "message": f"سهم {clean_sym} غير موجود في محفظتك المفتوحة."}
            held = _safe_float(existing.get("quantity")) or 0.0
            sell_qty = _safe_float(quantity) if quantity is not None else held
            if sell_qty <= 0:
                return {"status": "error", "message": "كمية البيع يجب أن تكون أكبر من الصفر."}
            if sell_qty > held:
                return {"status": "error", "message": "كمية البيع أكبر من المركز المفتوح؛ لم أسجل العملية."}
            if sell_qty >= held:
                positions.pop(existing_idx)
                msg = f"تم تسجيل بيع كامل رصيد سهم {clean_sym} ({held} سهم)."
            else:
                rem = round(held - sell_qty, 4)
                positions[existing_idx]["quantity"] = rem
                msg = f"تم تسجيل بيع {sell_qty} سهم من {clean_sym}، والمتبقي {rem} سهم."
            cash_before_tg = _safe_float(state.get("cash_balance"), 2) or 0.0
            proceeds_tg = round(sell_qty * price, 2) if (price and price > 0) else None
            if proceeds_tg is not None and curr_lbl == "ج.م":
                cash_after_tg: Optional[float] = round(cash_before_tg + proceeds_tg, 2)
                state["cash_balance"] = cash_after_tg
                cash_added_tg = True
            else:
                cash_after_tg = round(cash_before_tg, 2) if proceeds_tg is not None else None
                cash_added_tg = False
            _save_tg_portfolio_state(sb, telegram_user_id, state)
            sell_res_tg: Dict[str, Any] = {
                "status": "success",
                "operation": op,
                "symbol": clean_sym,
                "currency": curr_lbl,
                "storage_mode": "telegram_private_only",
                "message": msg,
                "trade_summary": {
                    "action": "sell",
                    "symbol": clean_sym,
                    "sold_quantity": sell_qty,
                    "execution_price": price,
                    "trade_value": proceeds_tg,
                    "proceeds_currency": curr_lbl,
                    "old_quantity": held,
                    "remaining_quantity": 0.0 if sell_qty >= held else round(held - sell_qty, 4),
                    "cash_before": round(cash_before_tg, 2),
                    "cash_after": cash_after_tg,
                    "cash_after_already_includes_proceeds": cash_after_tg is not None and proceeds_tg is not None and cash_added_tg,
                },
            }
            if cash_after_tg is not None and proceeds_tg is not None:
                if cash_added_tg:
                    sell_res_tg["trade_summary"]["cash_note_ar"] = (
                        f"تنبيه حسابي: رصيد الكاش بعد البيع ({cash_after_tg:,.2f}) يشمل بالفعل قيمة الصفقة "
                        f"({proceeds_tg:,.2f}) — يُمنع جمع قيمة البيع عليه مرة أخرى!"
                    )
                else:
                    sell_res_tg["trade_summary"]["cash_note_ar"] = (
                        f"تنبيه عملة: عائد البيع ({proceeds_tg:,.2f} {curr_lbl}) بعملة مختلفة عن رصيد الكاش بالجنيه المصري "
                        f"({cash_before_tg:,.2f} ج.م)، لذا لم يُدمج تلقائياً في رصيد الجنيه."
                    )
            return sell_res_tg

        return {"status": "error", "message": f"العملية {op} غير مدعومة."}


# ---------------------------------------------------------------------------
# Tool: manage_portfolio (with prompt-injection safeguard)
# ---------------------------------------------------------------------------
def _fetch_compact_portfolio_summary(sb: Any, user_id: str) -> Dict[str, Any]:
    """Read compact post-mutation cost basis & cash balance so replies never quote stale totals."""
    try:
        pos_res = (
            sb.from_("positions")
            .select("quantity,entry_price")
            .eq("user_id", user_id)
            .eq("status", "open")
            .limit(80)
            .execute()
        )
        open_rows = pos_res.data or []
        total_cost = 0.0
        open_cnt = 0
        for row in open_rows:
            q = _safe_float(row.get("quantity"), 4) or 0.0
            ep = _safe_float(row.get("entry_price"), 4) or 0.0
            if q > 0:
                open_cnt += 1
                total_cost += q * ep
        cash_bal = 0.0
        try:
            prof = sb.from_("profiles").select("cash_balance").eq("id", user_id).limit(1).execute()
            if prof.data:
                cash_bal = _safe_float(prof.data[0].get("cash_balance")) or 0.0
        except Exception:
            pass
        return {
            "open_positions_count": open_cnt,
            "total_cost_basis": round(total_cost, 2),
            "cash_balance": round(cash_bal, 2),
        }
    except Exception:
        return {}


def _atomic_egx_portfolio_trade(
    sb: Any, user_id: str, operation: str, symbol: str, quantity: float,
    price: float, existing: Optional[Dict[str, Any]], request_context: Dict[str, str],
) -> Dict[str, Any]:
    """Use the existing authenticated ledger RPC for an all-or-nothing web trade."""
    token = request_context.get("access_token") or ""
    message_id = request_context.get("client_message_id") or ""
    if request_context.get("user_id") != user_id or not token or not message_id:
        return {"status": "error", "operation": operation, "symbol": symbol,
                "error_code": "portfolio_authenticated_form_required",
                "message": "تعذر تأكيد هوية العملية؛ سجل المركز والرصيد بنفسك من قسم محفظتي في البروفايل: https://egxbots.com/profile#my-portfolio"}
    try:
        jwt_part = token.split(".")[1]
        jwt_data = json.loads(base64.urlsafe_b64decode(jwt_part + "=" * (-len(jwt_part) % 4)))
        if str(jwt_data.get("sub") or "") != user_id:
            raise ValueError("token_user_mismatch")
        match = re.search(r":(\d{13})$", message_id)
        if not match:
            raise ValueError("missing_stable_message_time")
        occurred_at = datetime.fromtimestamp(int(match.group(1)) / 1000, timezone.utc).isoformat()
        if datetime.fromisoformat(occurred_at) > datetime.now(timezone.utc):
            raise ValueError("message_time_in_future")
    except (IndexError, ValueError, TypeError, json.JSONDecodeError):
        return {"status": "error", "operation": operation, "symbol": symbol,
                "message": "تعذر التحقق من طلب المحفظة. أعد تسجيل الدخول أو استخدم قسم محفظتي في البروفايل."}

    supabase_url = (os.getenv("SUPABASE_URL") or os.getenv("NEXT_PUBLIC_SUPABASE_URL") or "").rstrip("/")
    api_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_KEY") or ""
    if not supabase_url or not api_key:
        return {"status": "error", "operation": operation, "symbol": symbol,
                "message": "خدمة تسجيل عمليات المحفظة غير متاحة الآن؛ لم أسجل العملية."}

    action = "buy" if operation in ("add", "buy") else "sell"
    request_id = str(uuid5(NAMESPACE_URL, f"artoro:{user_id}:{message_id}:{action}:{symbol}:{quantity}:{price}"))
    payload = {
        "p_action": action, "p_symbol": symbol, "p_quantity": quantity,
        "p_price": price, "p_amount": None, "p_fees": 0,
        "p_occurred_at": occurred_at, "p_request_id": request_id,
    }
    request = urllib.request.Request(
        f"{supabase_url}/rest/v1/rpc/record_portfolio_transaction",
        data=json.dumps(payload).encode("utf-8"), method="POST",
        headers={"apikey": api_key, "Authorization": f"Bearer {token}",
                 "Content-Type": "application/json", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            rpc_result = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw_error = exc.read(1024).decode("utf-8", errors="ignore")
        reason = ""
        try:
            reason = str(json.loads(raw_error).get("message") or "")
        except (ValueError, TypeError):
            pass
        message = _portfolio_rpc_error_message(reason)
        return {"status": "error", "operation": operation, "symbol": symbol, "message": message}
    except (OSError, ValueError):
        # A timeout may happen AFTER the DB committed. The stable request id makes
        # a retry safe; never claim that this request definitely failed.
        return {"status": "uncertain", "operation": operation, "symbol": symbol,
                "message": "لم يصلني تأكيد العملية. راجع محفظتي قبل تكرار الطلب؛ إن أعدته بنفس الرسالة فلن تتكرر الصفقة."}

    if not isinstance(rpc_result, dict) or rpc_result.get("ok") is not True:
        return {"status": "error", "operation": operation, "symbol": symbol,
                "message": "لم تؤكد قاعدة البيانات تسجيل العملية؛ راجع محفظتي في البروفايل."}

    duplicate = bool(rpc_result.get("duplicate"))
    summary = _fetch_compact_portfolio_summary(sb, user_id)
    event_payload: Dict[str, Any] = {}
    try:
        event_rows = (sb.from_("position_events").select("payload")
                      .eq("user_id", user_id).eq("payload->>request_id", request_id)
                      .limit(1).execute()).data or []
        event_payload = event_rows[0].get("payload") or {} if event_rows else {}
    except Exception:
        pass
    _old_qty = _safe_float(existing.get("quantity"), 4) if existing else 0.0
    _old_avg = _safe_float(existing.get("entry_price"), 4) if existing else None
    if action == "sell":
        _new_qty = round(max((_old_qty or 0.0) - quantity, 0.0), 4)
        _new_avg = _old_avg
    else:
        _new_qty = round((_old_qty or 0.0) + quantity, 4)
        _new_avg = (round(((_old_avg or price) * (_old_qty or 0.0) + price * quantity) / _new_qty, 4)
                    if _new_qty > 0 else price)
    trade_summary = {
        "action": action, "symbol": symbol, "quantity": quantity,
        "sold_quantity": quantity if action == "sell" else None,
        "remaining_quantity": _new_qty if action == "sell" else None,
        "old_quantity": _old_qty, "new_quantity": _new_qty,
        "old_avg_price": _old_avg, "new_avg_price": _new_avg,
        "execution_price": price, "trade_value": round(quantity * price, 2),
        "cash_before": event_payload.get("previous_cash"),
        "cash_after": event_payload.get("updated_cash", summary.get("cash_balance")),
        "cash_after_already_deducted": action == "buy",
        "duplicate": duplicate,
    }
    return {
        "status": "success", "operation": operation, "symbol": symbol,
        "duplicate": duplicate, "skip_followup_view": True,
        "message": ("هذه العملية مسجلة بالفعل؛ لم أكررها. راجع الرصيد الحالي في محفظتي."
                    if duplicate else f"تم تسجيل {'شراء' if action == 'buy' else 'بيع'} {quantity:g} سهم من {symbol} بسعر {price:g} ج.م، وتحديث الكاش وسجل العمليات معاً."),
        "old_quantity": _safe_float(existing.get("quantity"), 4) if existing else 0.0,
        "updated_portfolio_totals": summary,
        "trade_summary": trade_summary,
        "cash_after_already_deducted": action == "buy",
        "atomic_ledger_recorded": True,
    }


def _portfolio_rpc_error_message(reason: str, *, compound: bool = False) -> str:
    if "insufficient_cash" in reason:
        message = "الكاش المسجل لا يكفي قيمة الشراء؛ لم أسجل العملية."
    elif "holding_limit" in reason:
        message = "وصلت للحد المسموح من المراكز؛ لم أسجل العملية."
    elif "quantity_exceeds_holding" in reason:
        message = "كمية البيع أكبر من المركز المفتوح؛ لم أسجل العملية."
    elif "unknown_symbol" in reason:
        message = "لم أجد الرمز في سجل الأسهم المتاح؛ لم أسجل العملية."
    elif "duplicate_holdings" in reason:
        message = "يوجد أكثر من مركز مفتوح لنفس السهم؛ راجع محفظتي قبل إعادة الطلب."
    elif "request_conflict" in reason:
        message = "تعارضت إعادة الطلب مع عملية مسجلة بنفس المعرف؛ راجع محفظتي قبل إعادة الطلب."
    elif "date_before_last_transaction" in reason:
        message = "توقيت الطلب أقدم من آخر عملية مسجلة؛ أعد إرسال الطلب من جديد."
    else:
        message = "تعذر تسجيل العملية في المحفظة. راجع قسم محفظتي في البروفايل قبل إعادة الطلب."
    if compound:
        message += " لم تُنفذ أي عملية من الطلب المركب."
    return message


def _atomic_egx_portfolio_compound(
    sb: Any, user_id: str, legs: List[Dict[str, Any]], request_context: Dict[str, str],
) -> Dict[str, Any]:
    """Record every buy/sell leg in one DB transaction (all or nothing)."""
    token = request_context.get("access_token") or ""
    message_id = request_context.get("client_message_id") or ""
    if request_context.get("user_id") != user_id or not token or not message_id:
        return {"status": "error", "operation": "compound",
                "message": "تعذر تأكيد هوية العملية المركبة؛ لم تُنفذ أي عملية منها."}
    try:
        jwt_part = token.split(".")[1]
        jwt_data = json.loads(base64.urlsafe_b64decode(jwt_part + "=" * (-len(jwt_part) % 4)))
        if str(jwt_data.get("sub") or "") != user_id:
            raise ValueError("token_user_mismatch")
        match = re.search(r":(\d{13})$", message_id)
        if not match:
            raise ValueError("missing_stable_message_time")
        occurred_at = datetime.fromtimestamp(int(match.group(1)) / 1000, timezone.utc).isoformat()
        if datetime.fromisoformat(occurred_at) > datetime.now(timezone.utc):
            raise ValueError("message_time_in_future")
    except (IndexError, ValueError, TypeError, json.JSONDecodeError):
        return {"status": "error", "operation": "compound",
                "message": "تعذر التحقق من طلب المحفظة المركب؛ لم تُنفذ أي عملية منه."}

    supabase_url = (os.getenv("SUPABASE_URL") or os.getenv("NEXT_PUBLIC_SUPABASE_URL") or "").rstrip("/")
    api_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_KEY") or ""
    if not supabase_url or not api_key:
        return {"status": "error", "operation": "compound",
                "message": "خدمة تسجيل عمليات المحفظة غير متاحة الآن؛ لم تُنفذ أي عملية من الطلب المركب."}

    rpc_legs = []
    for index, leg in enumerate(legs):
        request_id = str(uuid5(
            NAMESPACE_URL,
            f"artoro:{user_id}:{message_id}:compound:{index}:{leg['action']}:"
            f"{leg['symbol']}:{leg['quantity']}:{leg['price']}",
        ))
        rpc_legs.append({
            "action": leg["action"], "symbol": leg["symbol"],
            "quantity": leg["quantity"], "price": leg["price"],
            "request_id": request_id,
        })
    compound_request_id = str(uuid5(
        NAMESPACE_URL, f"artoro:{user_id}:{message_id}:compound:{json.dumps(rpc_legs, sort_keys=True)}"
    ))
    payload = {
        "p_legs": rpc_legs, "p_occurred_at": occurred_at,
        "p_request_id": compound_request_id,
    }
    request = urllib.request.Request(
        f"{supabase_url}/rest/v1/rpc/record_portfolio_compound_transaction",
        data=json.dumps(payload).encode("utf-8"), method="POST",
        headers={"apikey": api_key, "Authorization": f"Bearer {token}",
                 "Content-Type": "application/json", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            rpc_result = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw_error = exc.read(1024).decode("utf-8", errors="ignore")
        reason = ""
        try:
            reason = str(json.loads(raw_error).get("message") or "")
        except (ValueError, TypeError):
            pass
        return {"status": "error", "operation": "compound",
                "message": _portfolio_rpc_error_message(reason, compound=True)}
    except (OSError, ValueError):
        return {"status": "uncertain", "operation": "compound",
                "message": "لم يصلني تأكيد العملية المركبة. راجع محفظتي قبل تكرار الطلب؛ إن أعدته بنفس الرسالة فلن تتكرر الصفقات."}

    if not isinstance(rpc_result, dict) or rpc_result.get("ok") is not True:
        return {"status": "error", "operation": "compound",
                "message": "لم تؤكد قاعدة البيانات تسجيل العملية المركبة؛ راجع محفظتي في البروفايل."}

    summary = _fetch_compact_portfolio_summary(sb, user_id)
    confirmation_lines = []
    trade_summaries = []
    for leg in legs:
        action_ar = "بيع" if leg["action"] == "sell" else "شراء"
        price_note = " (آخر إغلاق مسجل)" if leg.get("price_source") == "last_close" else ""
        confirmation_lines.append(
            f"✅ تم تسجيل {action_ar} {leg['quantity']:g} سهم {leg['symbol']} "
            f"بسعر {leg['price']:g} ج.م{price_note}."
        )
        trade_summaries.append({
            "action": leg["action"], "symbol": leg["symbol"],
            "quantity": leg["quantity"], "execution_price": leg["price"],
            "trade_value": round(leg["quantity"] * leg["price"], 2),
            "price_source": leg.get("price_source") or "user",
            "price_date": leg.get("price_date"),
        })
    cash_balance = summary.get("cash_balance")
    if cash_balance is not None:
        confirmation_lines.append(f"الكاش بعد العملية المركبة {float(cash_balance):,.2f} ج.م.")
    return {
        "status": "success", "operation": "compound", "skip_followup_view": True,
        "message": "تم تسجيل كل عمليات الطلب المركب معاً وتحديث الكاش وسجل العمليات.",
        "confirmation_ar": "\n".join(confirmation_lines),
        "trade_summaries": trade_summaries,
        "updated_portfolio_totals": summary,
        "atomic_ledger_recorded": True,
    }


def _sync_manage_portfolio(
    user_id: Optional[str],
    operation: str,
    symbol: Optional[str] = None,
    quantity: Optional[float] = None,
    price: Optional[float] = None,
    user_prompt: str = "",
    cash_amount: Optional[float] = None,
    telegram_user_id: Optional[int] = None,
    deduct_from_cash: bool = False,
    legs: Optional[List[Dict[str, Any]]] = None,
    portfolio_mutation_authorized: bool = False,
) -> Dict[str, Any]:
    """
    Secure portfolio management backed by Supabase `positions` + `profiles.cash_balance`
    for website-authenticated accounts, or `telegram_vip_chat_state.portfolio_state`
    for unlinked private Telegram users (zero website registration required).
    """
    effective_tg_id = telegram_user_id if telegram_user_id is not None else _TG_PORTFOLIO_CTX.get()
    if _GROUP_PORTFOLIO_BLOCKED_CTX.get():
        return {
            "status": "redirect_private",
            "requires_private_chat": True,
            "private_bot_url": "https://t.me/egxbots_bot?start=b2b_portfolio",
            "message": (
                "لحماية خصوصية محفظتك الاستثمارية، تم تعطيل تسجيل أو عرض المحافظ داخل الجروب العام أو جروبات الشركات. "
                "افتح الشات الخاص مع البوت مباشرةً عبر الرابط التالي لتسجيل وتحليل محفظتك بسرية وبدون تسجيل دخول على الموقع: "
                "https://t.me/egxbots_bot?start=b2b_portfolio"
            ),
        }

    op = (operation or "view").lower().strip()

    if op not in ("view", "get") and not portfolio_mutation_authorized:
        if effective_tg_id is None and not user_id:
            return {
                "status": "error",
                "message": "يلزم تسجيل الدخول إلى حسابك على الموقع لإدارة محفظتك الشخصية.",
                "requires_login": True,
            }
        return {
            "status": "blocked",
            "requires_confirmation": True,
            "operation": op,
            "message": "يلزم تأكيد المستخدم لتسجيل أي تغيير في المحفظة أو رصيد الكاش.",
        }

    sb = _get_sb()

    if effective_tg_id is not None:
        return _manage_tg_json_portfolio(
            sb=sb,
            telegram_user_id=int(effective_tg_id),
            op=op,
            symbol=symbol,
            quantity=quantity,
            price=price,
            user_prompt=user_prompt,
            cash_amount=cash_amount,
            deduct_from_cash=bool(deduct_from_cash),
        )

    if not user_id:
        return {
            "status": "error",
            "message": "يلزم تسجيل الدخول لعرض أو تعديل المحفظة الاستثمارية.",
            "requires_login": True,
        }

    if op in ("view", "get"):
        try:
            res = (
                sb.from_("positions")
                .select("id, symbol, name, quantity, entry_price, entry_at, status, source, added_at")
                .eq("user_id", user_id)
                .eq("status", "open")
                .order("added_at", desc=True)
                .limit(100)
                .execute()
            )
            raw_positions = res.data or []

            holdings = [
                p for p in raw_positions
                if p.get("quantity") is not None and _safe_float(p.get("quantity")) is not None and _safe_float(p.get("quantity")) > 0
            ]
            watchlist_only = [
                {
                    "symbol": str(p.get("symbol", "")).upper(),
                    "name": p.get("name") or str(p.get("symbol", "")).upper(),
                    "entry_price": _safe_price(p.get("entry_price")),
                    "source": p.get("source"),
                    "added_at": p.get("added_at"),
                }
                for p in raw_positions
                if p.get("quantity") is None or _safe_float(p.get("quantity")) is None or _safe_float(p.get("quantity")) <= 0
            ]

            cash = 0.0
            try:
                prof_res = sb.from_("profiles").select("cash_balance").eq("id", user_id).limit(1).execute()
                if prof_res.data:
                    cash = _safe_float(prof_res.data[0].get("cash_balance")) or 0.0
            except Exception:
                cash = 0.0

            view_payload = _build_portfolio_view_payload(sb, holdings, watchlist_only, cash)
            # Full sales are retained as closed positions. Include them in every
            # session so a follow-up summary does not omit a sale from another chat.
            try:
                cairo_midnight_utc = (datetime.now(CAIRO_TZ).replace(
                    hour=0, minute=0, second=0, microsecond=0
                ).astimezone(timezone.utc).isoformat())
                closed = (sb.from_("positions")
                          .select("symbol,quantity,entry_price,status,status_at,status_price")
                          .eq("user_id", user_id).in_("status", ["closed_manual"])
                          .gte("status_at", cairo_midnight_utc)
                          .order("status_at", desc=True).limit(30).execute()).data or []
                view_payload["recent_closed_positions"] = closed
                try:
                    events = (sb.from_("position_events")
                              .select("event_type,event_at,payload")
                              .eq("user_id", user_id)
                              .gte("event_at", cairo_midnight_utc)
                              .order("event_at", desc=True).limit(40).execute()).data or []
                except Exception:
                    events = []
                view_payload["recent_portfolio_events"] = events
                view_payload["recent_trade_math"] = _summarize_portfolio_trade_events(events)
                view_payload["activity_coverage_note_ar"] = (
                    "هذه سجلات عمليات المحفظة المتاحة ومراكز أُغلقت بالكامل اليوم. "
                    "البيوع الجزئية وتغييرات الكاش عبر الشات قد لا تظهر في السجل؛ "
                    "لا تستخدم هذه القائمة وحدها لحساب إجمالي عمليات اليوم."
                )
            except Exception:
                view_payload["activity_coverage_note_ar"] = "تعذر جلب سجل إغلاق المراكز؛ لا تجزم بشمول ملخص عمليات اليوم."
            return view_payload
        except Exception as e:
            logger.exception("manage_portfolio view failed")
            return {"status": "error", "message": "تعذر استرجاع المحفظة الآن؛ حاول مرة أخرى بعد قليل."}

    if op in ("set_cash", "add_cash", "deduct_cash"):
        amount = _resolve_cash_operation_amount(op, cash_amount, price, quantity)
        if amount is None:
            return {
                "status": "needs_clarification",
                "operation": op,
                "message": "يلزم تحديد مبلغ السيولة النقدية (الكاش) برقم واضح وموجب لتحديث رصيد المحفظة.",
            }
        try:
            p_res = sb.from_("profiles").select("cash_balance").eq("id", user_id).limit(1).execute()
            # Optimistic lock must compare the RAW stored value: cash can
            # carry sub-cent fractions (e.g. 23097.385 from a compound
            # trade), and rounding to cents before .eq() made every cash
            # op fail with "تغير رصيد الكاش أثناء الطلب" (live 2026-12-22).
            raw_cash = p_res.data[0].get("cash_balance") if p_res.data else 0.0
            current_cash = _safe_float(raw_cash, 6) or 0.0
            cash_before, new_cash, shortfall = _compute_cash_mutation(op, current_cash, amount)
            cash_write = (sb.from_("profiles").update({"cash_balance": new_cash})
                          .eq("id", user_id).eq("cash_balance", raw_cash).execute())
            if not (cash_write.data or []):
                return {"status": "error", "message": "تغير رصيد الكاش أثناء الطلب؛ لم أؤكد التعديل. راجع الرصيد وأعد المحاولة."}
            msg = f"تم بنجاح تحديث رصيد الكاش (السيولة المتاحة) في محفظتك إلى {new_cash:,.2f} ج.م."
            if op == "deduct_cash":
                msg = f"تم خصم {amount:,.2f} ج.م من رصيد الكاش في محفظتك (الرصيد الآن {new_cash:,.2f} ج.م)."
                if shortfall > 0:
                    msg += f" تنبيه: المطلوب خصمه فاق الرصيد بمقدار {shortfall:,.2f} ج.م."
            return {
                "status": "success",
                "operation": op,
                "cash_before": cash_before,
                "cash_balance": new_cash,
                "cash_after": new_cash,
                "delta_cash": round(new_cash - cash_before, 2),
                **({"cash_shortfall": shortfall} if shortfall > 0 else {}),
                "skip_followup_view": True,
                "updated_portfolio_totals": _fetch_compact_portfolio_summary(sb, user_id),
                "message": msg,
            }
        except Exception as e:
            logger.exception("manage_portfolio cash update failed")
            return {"status": "error", "message": "تعذر تحديث رصيد الكاش؛ لم يتأكد التعديل، راجع الرصيد ثم أعد المحاولة."}

    if op == "compound":
        if not isinstance(legs, list) or not 2 <= len(legs) <= 10:
            return {"status": "needs_clarification", "operation": op,
                    "message": "الطلب المركب يحتاج عمليتين على الأقل (بيع وشراء) في استدعاء واحد؛ لم تُنفذ أي عملية."}
        normalized: List[Dict[str, Any]] = []
        symbols: List[str] = []
        for raw_leg in legs:
            if not isinstance(raw_leg, dict):
                return {"status": "needs_clarification", "operation": op,
                        "message": "أحد أطراف الطلب المركب غير واضح؛ لم تُنفذ أي عملية."}
            action = str(raw_leg.get("action") or "").strip().lower()
            if action == "add":
                action = "buy"
            leg_symbol, leg_market = _resolve_symbol_and_market(raw_leg.get("symbol"))
            if action not in ("buy", "sell") or not leg_symbol or leg_market != "EGX":
                return {"status": "needs_clarification", "operation": op,
                        "message": "العملية المركبة الذرية متاحة حالياً لعمليات بيع وشراء أسهم EGX فقط؛ لم تُنفذ أي عملية."}
            if _currency_for_symbol(leg_symbol, leg_market) != "ج.م":
                return {"status": "needs_clarification", "operation": op,
                        "message": "لا يمكن استخدام رصيد الجنيه في عملية مركبة تضم ورقة متداولة بالدولار؛ لم تحدث أي كتابة."}
            leg_quantity = _safe_float(raw_leg.get("quantity"), 4)
            leg_price = _safe_float(raw_leg.get("price"), 4)
            if raw_leg.get("quantity") is not None and (leg_quantity is None or leg_quantity <= 0):
                return {"status": "needs_clarification", "operation": op,
                        "message": f"كمية {leg_symbol} في الطلب المركب غير صالحة؛ لم تُنفذ أي عملية."}
            if raw_leg.get("price") is not None and (leg_price is None or leg_price <= 0):
                return {"status": "needs_clarification", "operation": op,
                        "message": f"سعر {leg_symbol} في الطلب المركب غير صالح؛ لم تُنفذ أي عملية."}
            if action == "buy" and leg_quantity is None:
                return {"status": "needs_clarification", "operation": op,
                        "message": f"يلزم تحديد عدد أسهم شراء {leg_symbol}؛ لم تُنفذ أي عملية."}
            normalized.append({
                "action": action, "symbol": leg_symbol,
                "quantity": leg_quantity, "price": leg_price,
                "price_source": "user" if leg_price is not None else None,
                "price_date": None,
            })
            if leg_symbol not in symbols:
                symbols.append(leg_symbol)
        try:
            position_rows = (sb.from_("positions")
                             .select("id,symbol,quantity,entry_price,status")
                             .eq("user_id", user_id).eq("status", "open")
                             .in_("symbol", symbols).limit(50).execute()).data or []
            open_by_symbol: Dict[str, List[Dict[str, Any]]] = {}
            for row in position_rows:
                open_by_symbol.setdefault(str(row.get("symbol") or "").upper(), []).append(row)
            missing_price_symbols = [leg["symbol"] for leg in normalized if leg["price"] is None]
            latest_prices: Dict[str, Dict[str, Any]] = {}
            if missing_price_symbols:
                price_rows = (sb.from_("stock_prices").select("symbol,date,close")
                              .eq("exchange", "EGX").in_("symbol", list(dict.fromkeys(missing_price_symbols)))
                              .order("date", desc=True).limit(100).execute()).data or []
                for row in price_rows:
                    row_symbol = str(row.get("symbol") or "").upper()
                    close = _safe_float(row.get("close"), 4)
                    if row_symbol not in latest_prices and close and close > 0:
                        latest_prices[row_symbol] = {"price": close, "date": row.get("date")}
            for leg in normalized:
                if leg["action"] == "sell":
                    held_rows = open_by_symbol.get(leg["symbol"]) or []
                    if len(held_rows) != 1:
                        return {"status": "error", "operation": op,
                                "message": f"لا يوجد مركز مفتوح واحد واضح لبيع {leg['symbol']}؛ لم تُنفذ أي عملية من الطلب المركب."}
                    held_quantity = _safe_float(held_rows[0].get("quantity"), 4)
                    if not held_quantity or held_quantity <= 0:
                        return {"status": "error", "operation": op,
                                "message": f"مركز {leg['symbol']} المسجل بلا كمية صالحة؛ لم تُنفذ أي عملية من الطلب المركب."}
                    if leg["quantity"] is None:
                        leg["quantity"] = held_quantity
                    elif leg["quantity"] > held_quantity:
                        return {"status": "error", "operation": op,
                                "message": f"كمية بيع {leg['symbol']} أكبر من المركز المفتوح؛ لم تُنفذ أي عملية من الطلب المركب."}
                if leg["price"] is None:
                    latest = latest_prices.get(leg["symbol"])
                    if not latest:
                        return {"status": "needs_clarification", "operation": op,
                                "message": f"لا يوجد آخر إغلاق مسجل لـ {leg['symbol']}؛ حدد السعر صراحةً. لم تُنفذ أي عملية."}
                    leg["price"] = latest["price"]
                    leg["price_source"] = "last_close"
                    leg["price_date"] = latest["date"]
        except Exception:
            logger.exception("manage_portfolio compound preparation failed")
            return {"status": "error", "operation": op,
                    "message": "تعذر تجهيز العملية المركبة من بيانات المحفظة؛ لم تُنفذ أي عملية منها."}
        transaction_ctx = _PORTFOLIO_TRANSACTION_CTX.get()
        if transaction_ctx is None:
            return {"status": "error", "operation": op,
                    "message": "تعذر تأكيد هوية العملية المركبة؛ لم تُنفذ أي عملية منها."}
        return _atomic_egx_portfolio_compound(sb, user_id, normalized, transaction_ctx)

    clean_sym, sym_mkt = _resolve_symbol_and_market(symbol)
    curr_lbl = _currency_for_symbol(clean_sym, sym_mkt)
    if not clean_sym:
        return {"status": "error", "message": "رمز السهم مطلوب لإجراء تعديل المحفظة."}

    # A signed chat confirmation must never fall through to a non-atomic ledger path.
    signed_ctx = _PORTFOLIO_TRANSACTION_CTX.get() or {}
    if str(signed_ctx.get("client_message_id") or "").startswith("artoro-confirm:"):
        if sym_mkt != "EGX" or curr_lbl != "ج.م" or op not in ("add", "buy", "sell") or (op in ("add", "buy") and not deduct_from_cash):
            return {"status": "blocked", "operation": op, "symbol": clean_sym, "error_code": "portfolio_write_requires_authenticated_form", "message": "لم أغيّر المحفظة؛ هذه العملية تحتاج نموذج المحفظة الموثق ولا يمكن تسجيلها بأمان من الشات."}

    try:
        res = (
            sb.from_("positions")
            .select("id, symbol, name, quantity, entry_price, status")
            .eq("user_id", user_id)
            .eq("symbol", clean_sym)
            .eq("status", "open")
            .limit(1)
            .execute()
        )
        existing = res.data[0] if res.data else None

        if op in ("add", "buy"):
            add_qty = _safe_float(quantity, 4)
            new_entry = _safe_float(price, 4)
            if add_qty is None or add_qty <= 0 or new_entry is None or new_entry <= 0:
                return {
                    "status": "needs_clarification",
                    "operation": op,
                    "symbol": clean_sym,
                    "message": (
                        f"يلزم تحديد عدد الأسهم (> 0) وسعر الشراء الفعلي (> 0) بوضوح لإضافة أو شراء {clean_sym} في محفظتك — "
                        "لا يُسمح بافتراض كمية أو سعر تلقائياً."
                    ),
                }

            if deduct_from_cash and curr_lbl == "ج.م":
                transaction_ctx = _PORTFOLIO_TRANSACTION_CTX.get()
                if transaction_ctx is not None and sym_mkt == "EGX":
                    return _atomic_egx_portfolio_trade(
                        sb, user_id, op, clean_sym, add_qty, new_entry, existing, transaction_ctx
                    )
                return {"status": "error", "operation": op, "symbol": clean_sym,
                        "message": "تعذر تأكيد هوية عملية الشراء من الكاش؛ لم أغير المحفظة أو الرصيد."}
                trade_value_required = round(add_qty * new_entry, 2)
                cash_row = (sb.from_("profiles").select("cash_balance")
                            .eq("id", user_id).limit(1).execute()).data or []
                if not cash_row:
                    return {"status": "error", "message": "تعذر تأكيد رصيد الكاش؛ لم أسجل عملية الشراء."}
                available_cash = _safe_float(cash_row[0].get("cash_balance"), 2) or 0.0
                if available_cash + 0.001 < trade_value_required:
                    return {"status": "error", "operation": op, "symbol": clean_sym,
                            "cash_balance": available_cash, "required_cash": trade_value_required,
                            "message": (f"الكاش المسجل {available_cash:,.2f} ج.م أقل من قيمة الشراء "
                                        f"{trade_value_required:,.2f} ج.م؛ لم أسجل العملية. "
                                        "راجع أي إيداع أو تعديل كاش من البروفايل ثم أعد الطلب.")}
            old_qty_snap = _safe_float(existing.get("quantity"), 4) or 0.0 if existing else 0.0
            old_entry_snap = _safe_float(existing.get("entry_price"), 4) if existing else None
            if existing:
                old_qty = old_qty_snap
                new_qty = round(old_qty + add_qty, 4)
                old_entry = old_entry_snap
                if old_entry and old_qty > 0 and new_qty > 0:
                    avg_entry = ((old_entry * old_qty) + (new_entry * add_qty)) / new_qty
                else:
                    avg_entry = new_entry
                avg_entry_stored = round(avg_entry, 4)
                sb.from_("positions").update({
                    "quantity": new_qty,
                    "entry_price": avg_entry_stored,
                }).eq("id", existing["id"]).execute()
                msg = f"تم بنجاح تحديث سهم {clean_sym}: إجمالي الرصيد الآن {new_qty} سهم بمتوسط سعر {_safe_price(avg_entry_stored)} {curr_lbl}."
            else:
                new_qty = round(add_qty, 4)
                avg_entry_stored = round(new_entry, 4)
                stock_name = _resolve_stock_display_name(clean_sym, sym_mkt)
                row = {
                    "user_id": user_id,
                    "symbol": clean_sym,
                    "name": stock_name,
                    "quantity": add_qty,
                    "entry_price": new_entry,
                    "status": "open",
                    "source": "chatbot",
                }
                try:
                    sb.from_("positions").insert(row).execute()
                except Exception as ins_err:
                    if "source" in str(ins_err).lower() or "enum" in str(ins_err).lower():
                        row.pop("source", None)
                        sb.from_("positions").insert(row).execute()
                    else:
                        raise
                msg = f"تم بنجاح إضافة {add_qty} سهم من {clean_sym} إلى محفظتك بسعر {_safe_price(new_entry)} {curr_lbl}."

            trade_val = round(add_qty * new_entry, 2)
            cash_before_b: Optional[float] = None
            cash_after_b: Optional[float] = None
            cash_deducted_b = False
            shortfall_b = 0.0
            buy_cash_note_b = ""
            try:
                p_res = sb.from_("profiles").select("cash_balance").eq("id", user_id).limit(1).execute()
                raw_cash_b = p_res.data[0].get("cash_balance") if p_res.data else 0.0
                cur_cash_b = _safe_float(raw_cash_b, 6) or 0.0
                cash_before_b, cash_after_b, cash_deducted_b, shortfall_b, buy_cash_note_b = _apply_buy_cash_accounting(
                    curr_lbl, cur_cash_b, trade_val, bool(deduct_from_cash)
                )
                if shortfall_b > 0:
                    raise RuntimeError("insufficient_cash_after_position_update")
                if cash_deducted_b:
                    cash_write = (sb.from_("profiles").update({"cash_balance": cash_after_b})
                                  .eq("id", user_id).eq("cash_balance", raw_cash_b).execute())
                    if not (cash_write.data or []):
                        raise RuntimeError("cash_changed_during_purchase")
            except Exception as cash_exc:
                return {"status": "error", "operation": op, "symbol": clean_sym,
                        "position_may_have_changed": True,
                        "message": ("تعذر تأكيد خصم الكاش بعد تحديث المركز. راجع المحفظة قبل إعادة الطلب "
                                    "لتجنب تكرار تسجيل الشراء."), "error_type": type(cash_exc).__name__}
            return {
                "status": "success",
                "operation": op,
                "symbol": clean_sym,
                "market": _ui_market_label(sym_mkt),
                "currency": curr_lbl,
                "message": msg,
                "skip_followup_view": True,
                "note_ar": (
                    "تم تحديث المركز وإجماليات المحفظة بالكامل في هذه الاستجابة — "
                    "لا تستدعِ manage_portfolio(operation='view') مجدداً إلا إذا طلب المستخدم عرض كل أسهم المحفظة."
                ),
                "trade_summary": {
                    "action": "buy",
                    "symbol": clean_sym,
                    "quantity": add_qty,
                    "execution_price": new_entry,
                    "trade_value": trade_val,
                    "old_quantity": old_qty_snap,
                    "new_quantity": new_qty,
                    "old_avg_price": old_entry_snap,
                    "new_avg_price": avg_entry_stored,
                    "avg_price_direction": _avg_price_direction_label(bool(existing), old_entry_snap, avg_entry_stored),
                    "cash_before": cash_before_b,
                    "cash_after": cash_after_b,
                    "cash_deducted": cash_deducted_b,
                    "cash_after_already_deducted": cash_deducted_b,
                    "remaining_cash_affordable_shares": (
                        _compute_remaining_cash_affordable_shares(cash_after_b, new_entry) if curr_lbl == "ج.م" else None
                    ),
                    **({"cash_shortfall": shortfall_b} if shortfall_b > 0 else {}),
                    **({"cash_note_ar": buy_cash_note_b} if buy_cash_note_b else {}),
                },
                "updated_portfolio_totals": _fetch_compact_portfolio_summary(sb, user_id),
            }

        elif op in ("update",):
            if not existing:
                return {"status": "error", "message": f"سهم {clean_sym} غير موجود في محفظتك المفتوحة."}
            old_qty_u = _safe_float(existing.get("quantity"), 4)
            old_entry_u = _safe_float(existing.get("entry_price"), 4)
            updates = {}
            new_qty_u = _safe_float(quantity, 4) if quantity is not None else old_qty_u
            new_entry_u = _safe_float(price, 4) if price is not None else old_entry_u
            if quantity is not None and (new_qty_u is None or new_qty_u <= 0):
                return {"status": "error", "message": "يجب أن تكون كمية الأسهم أكبر من الصفر."}
            if price is not None and (new_entry_u is None or new_entry_u <= 0):
                return {"status": "error", "message": "يجب أن يكون متوسط التكلفة أكبر من الصفر."}
            if quantity is not None:
                updates["quantity"] = new_qty_u
            if price is not None:
                updates["entry_price"] = new_entry_u
            if not updates:
                return {"status": "error", "message": "يلزم تحديد الكمية أو السعر لتعديل المركز."}
            updated = (sb.from_("positions").update(updates).eq("id", existing["id"])
                       .eq("user_id", user_id).execute())
            if not (updated.data or []):
                return {"status": "error", "message": "لم تؤكد قاعدة البيانات تعديل المركز؛ راجع محفظتك."}
            upd_res: Dict[str, Any] = {
                "status": "success",
                "operation": op,
                "symbol": clean_sym,
                "message": (
                    f"تم تعديل مركز سهم {clean_sym} بنجاح: "
                    f"الكمية {old_qty_u} ← {new_qty_u} سهم، "
                    f"ومتوسط التكلفة {old_entry_u} ← {new_entry_u} {curr_lbl}."
                ),
                "confirmation_ar": (
                    f"✅ تم تعديل متوسط {clean_sym} من {old_entry_u} إلى {new_entry_u} {curr_lbl} "
                    f"(الكمية {new_qty_u} سهم) وحُفظ في محفظتك."
                    if price is not None else
                    f"✅ تم تعديل كمية {clean_sym} من {old_qty_u} إلى {new_qty_u} سهم "
                    f"بمتوسط {new_entry_u} {curr_lbl} وحُفظ في محفظتك."
                ),
                "skip_followup_view": True,
                "trade_summary": {
                    "action": "update",
                    "symbol": clean_sym,
                    "old_quantity": old_qty_u,
                    "new_quantity": new_qty_u,
                    "old_avg_price": old_entry_u,
                    "new_avg_price": new_entry_u,
                },
                "updated_portfolio_totals": _fetch_compact_portfolio_summary(sb, user_id),
            }
            if quantity is not None and price is None and old_entry_u is not None:
                upd_res["note_ar"] = (
                    f"ملاحظة: تم تعديل الكمية فقط وبقي متوسط التكلفة مسجلاً عند {old_entry_u} {curr_lbl} — "
                    "إذا كان التعديل لإلغاء صفقة سابقة أو تصحيح مركز، مرّر السعر الأصلي (price) أيضاً حتى لا يبقى المتوسط متأثراً."
                )
            return upd_res

        elif op in ("remove", "delete"):
            if not existing:
                return {"status": "error", "message": f"سهم {clean_sym} غير موجود في محفظتك."}
            removed = (sb.from_("positions").update({
                "status": "closed_manual", "quantity": 0,
                "status_at": datetime.now(timezone.utc).isoformat(),
            })
                       .eq("id", existing["id"]).eq("user_id", user_id).execute())
            if not (removed.data or []):
                return {"status": "error", "message": "لم تؤكد قاعدة البيانات إزالة المركز؛ راجع محفظتك."}
            return {
                "status": "success",
                "operation": op,
                "symbol": clean_sym,
                "message": f"تم حذف سهم {clean_sym} من محفظتك بنجاح.",
                "skip_followup_view": True,
                "updated_portfolio_totals": _fetch_compact_portfolio_summary(sb, user_id),
            }

        elif op in ("sell",):
            if not existing:
                return {"status": "error", "message": f"سهم {clean_sym} غير موجود في محفظتك المفتوحة."}
            held = _safe_float(existing.get("quantity")) or 0.0
            old_entry_sell = _safe_float(existing.get("entry_price"), 4)
            sell_qty = _safe_float(quantity) if quantity is not None else held
            if sell_qty <= 0:
                return {"status": "error", "message": "كمية البيع يجب أن تكون أكبر من الصفر."}
            if sell_qty > held:
                return {"status": "error", "message": "كمية البيع أكبر من المركز المفتوح؛ لم أسجل العملية."}
            transaction_ctx = _PORTFOLIO_TRANSACTION_CTX.get()
            execution_price = _safe_float(price, 4)
            if transaction_ctx is not None and curr_lbl == "ج.م" and sym_mkt == "EGX" and execution_price and execution_price > 0:
                return _atomic_egx_portfolio_trade(
                    sb, user_id, op, clean_sym, sell_qty, execution_price, existing, transaction_ctx
                )
            if curr_lbl == "ج.م" and execution_price and execution_price > 0:
                return {"status": "error", "operation": op, "symbol": clean_sym,
                        "message": "تعذر تأكيد هوية عملية البيع وإضافة عائدها للكاش؛ لم أغير المحفظة."}
            if sell_qty >= held:
                remaining_qty = 0.0
                update_data: Dict[str, Any] = {
                    "status": "closed_manual",
                    "status_at": datetime.now(timezone.utc).isoformat(),
                }
                if price is not None:
                    update_data["status_price"] = price
                sb.from_("positions").update(update_data).eq("id", existing["id"]).execute()
                msg = f"تم تسجيل بيع كامل رصيد سهم {clean_sym} ({held} سهم)."
            else:
                rem = round(held - sell_qty, 4)
                remaining_qty = rem
                sb.from_("positions").update({"quantity": rem}).eq("id", existing["id"]).execute()
                msg = f"تم تسجيل بيع {sell_qty} سهم من {clean_sym}، والمتبقي {rem} سهم."

            cash_before: Optional[float] = None
            cash_after: Optional[float] = None
            cash_added = False
            proceeds = round(sell_qty * price, 2) if (price and price > 0) else None
            if proceeds is not None:
                try:
                    p_res = sb.from_("profiles").select("cash_balance").eq("id", user_id).limit(1).execute()
                    if not p_res.data:
                        raise RuntimeError("profile_unavailable_after_sale")
                    raw_cash = p_res.data[0].get("cash_balance")
                    current_cash = _safe_float(raw_cash, 6) or 0.0
                    cash_before = round(current_cash, 2)
                    if curr_lbl == "ج.م":
                        cash_after = round(current_cash + proceeds, 2)
                        cash_write = (sb.from_("profiles").update({"cash_balance": cash_after})
                                      .eq("id", user_id).eq("cash_balance", raw_cash).execute())
                        if not (cash_write.data or []):
                            raise RuntimeError("cash_changed_during_sale")
                        cash_added = True
                    else:
                        cash_after = cash_before
                except Exception as cash_exc:
                    return {"status": "error", "operation": op, "symbol": clean_sym,
                            "position_may_have_changed": True,
                            "message": ("تعذر تأكيد إضافة عائد البيع للكاش بعد تحديث المركز. "
                                        "راجع المحفظة قبل إعادة الطلب لتجنب تكرار البيع."),
                            "error_type": type(cash_exc).__name__}

            realized_pnl = (
                round((float(price) - float(old_entry_sell)) * sell_qty, 2)
                if (price and price > 0 and old_entry_sell and old_entry_sell > 0)
                else None
            )
            if cash_after is not None and proceeds is not None:
                if cash_added:
                    sell_cash_note = (
                        f"تنبيه حسابي: رصيد الكاش بعد البيع ({cash_after:,.2f}) يشمل بالفعل قيمة الصفقة "
                        f"({proceeds:,.2f}) — يُمنع جمع قيمة البيع عليه مرة أخرى!"
                    )
                else:
                    sell_cash_note = (
                        f"تنبيه عملة: عائد البيع ({proceeds:,.2f} {curr_lbl}) بعملة مختلفة عن رصيد الكاش بالجنيه المصري "
                        f"({cash_before:,.2f} ج.م)، لذا لم يُدمج تلقائياً في رصيد الجنيه."
                    )
            else:
                sell_cash_note = None
            return {
                "status": "success",
                "operation": op,
                "symbol": clean_sym,
                "market": _ui_market_label(sym_mkt),
                "currency": curr_lbl,
                "message": msg,
                "skip_followup_view": True,
                "note_ar": (
                    "تم تحديث المركز وإجماليات المحفظة بالكامل في هذه الاستجابة — "
                    "لا تستدعِ manage_portfolio(operation='view') مجدداً إلا إذا طلب المستخدم عرض كل أسهم المحفظة."
                ),
                "trade_summary": {
                    "action": "sell",
                    "symbol": clean_sym,
                    "sold_quantity": sell_qty,
                    "execution_price": price,
                    "trade_value": proceeds,
                    "proceeds_currency": curr_lbl,
                    "old_quantity": held,
                    "remaining_quantity": remaining_qty,
                    "old_avg_price": old_entry_sell,
                    "realized_pnl": realized_pnl,
                    "cash_before": cash_before,
                    "cash_after": cash_after,
                    "cash_after_already_includes_proceeds": cash_after is not None and proceeds is not None and cash_added,
                    **({"cash_note_ar": sell_cash_note} if sell_cash_note else {}),
                },
                "updated_portfolio_totals": _fetch_compact_portfolio_summary(sb, user_id),
            }
        else:
            return {"status": "error", "message": f"العملية {op} غير مدعومة."}
    except Exception as e:
        logger.exception("manage_portfolio update failed")
        return {"status": "error", "message": "تعذر تحديث المحفظة؛ لم يتأكد التعديل، راجع مراكزك في البروفايل ثم أعد المحاولة."}
async def execute_manage_portfolio(
    user_id: Optional[str],
    operation: str,
    symbol: Optional[str] = None,
    quantity: Optional[float] = None,
    price: Optional[float] = None,
    user_prompt: str = "",
    cash_amount: Optional[float] = None,
    telegram_user_id: Optional[int] = None,
    deduct_from_cash: bool = False,
    legs: Optional[List[Dict[str, Any]]] = None,
    portfolio_mutation_authorized: bool = False,
) -> Dict[str, Any]:
    effective_tg_id = telegram_user_id if telegram_user_id is not None else _TG_PORTFOLIO_CTX.get()
    return await _run_sync_tool(
        _sync_manage_portfolio,
        user_id,
        operation,
        symbol,
        quantity,
        price,
        user_prompt,
        cash_amount,
        effective_tg_id,
        bool(deduct_from_cash),
        legs,
        bool(portfolio_mutation_authorized),
    )
# ---------------------------------------------------------------------------
# Tool: optimize_portfolio (Operations Research Quantitative Allocator)
# ---------------------------------------------------------------------------
def _sync_optimize_portfolio(
    user_id: Optional[str],
    symbols: Optional[List[str]] = None,
    capital: Optional[float] = None,
    use_my_portfolio: bool = False,
    objective: str = "hrp",
    max_weight_pct: Optional[float] = None,
    max_sector_pct: Optional[float] = None,
    min_cash_pct: Optional[float] = None,
    sharia_only: bool = False,
    market: Optional[str] = None,
    telegram_user_id: Optional[int] = None,
    capital_mode: Optional[str] = None,
) -> Dict[str, Any]:
    """Run Operations Research portfolio optimization on user holdings and/or requested symbols."""
    _stage_t0 = time.perf_counter()
    _stage_marks: Dict[str, float] = {}

    def _mark_stage(name: str) -> None:
        _stage_marks[name] = round((time.perf_counter() - _stage_t0) * 1000.0, 1)

    import math as _math
    from datetime import datetime, timedelta, timezone
    from api.portfolio_or_optimizer import (
        AssetInput,
        CashFloorInfeasible,
        compute_returns_by_date,
        normalize_objective,
        optimize_portfolio_or,
    )
    from api.sharia_stocks import is_sharia_compliant
    from api.agentic_chat.market_registry import currency_for_market, normalize_exchange_code

    # Validate explicit capital early (fail closed on <= 0 or NaN/Inf)
    parsed_capital: Optional[float] = None
    if capital is not None:
        try:
            cap_val = float(capital)
        except (TypeError, ValueError):
            return {"status": "error", "message": "قيمة رأس المال غير صالحة؛ أدخل رقماً موجباً مثل 50000 أو 100000."}
        if not _math.isfinite(cap_val) or cap_val <= 0:
            return {"status": "error", "message": "يجب إدخال رأس مال صحيح وموجب لتشغيل التحسين الرياضي."}
        parsed_capital = cap_val

    use_pf = bool(use_my_portfolio) or not any(str(s or "").strip() for s in (symbols or []))
    cash_floor_pct = float(min_cash_pct) if min_cash_pct is not None else (5.0 if use_pf else 0.0)
    if capital_mode not in (None, "total", "additional"):
        return {"status": "error", "message": "حدد معنى رأس المال: إجمالي المحفظة أو سيولة إضافية."}
    req_syms_raw = [str(s).strip() for s in (symbols or []) if str(s or "").strip()]
    if not req_syms_raw and not use_pf:
        use_pf = True
    if use_pf and parsed_capital is not None and capital_mode is None:
        return {"status": "error", "message": "هل المبلغ إجمالي رأس المال المستهدف أم سيولة إضافية فوق محفظتك؟ حدد ذلك قبل تدوير المحفظة."}

    effective_tg_id = telegram_user_id if telegram_user_id is not None else _TG_PORTFOLIO_CTX.get()

    if use_pf and _GROUP_PORTFOLIO_BLOCKED_CTX.get():
        return {
            "status": "redirect_private",
            "requires_private_chat": True,
            "private_bot_url": "https://t.me/egxbots_bot?start=b2b_portfolio",
            "message": (
                "لحماية خصوصية محفظتك، تم تعطيل قراءة المحفظة الشخصية داخل الجروبات. "
                "يمكنك إرسال قائمة رموز الأسهم ورأس المال مباشرة للتوزيع الرياضي، أو استخدام البوت الخاص لتحسين محفظتك المسجلة."
            ),
        }

    sb = _get_sb()
    if sb is None:
        return {"status": "error", "message": "تعذر الاتصال بقاعدة البيانات لتشغيل محرك التحسين الرياضي."}

    # 1. Resolve symbols and existing holdings (supports website auth + unlinked private Telegram)
    existing_shares_map: Dict[str, float] = {}
    existing_cash = 0.0
    resolved_pairs: List[Tuple[str, str]] = []
    seen_syms: set[str] = set()

    def _add_resolved(raw_token: str, market_hint: Optional[str]) -> Optional[str]:
        sym_r, exch_r = _resolve_symbol_and_market(raw_token, explicit_market=market_hint)
        clean_s = str(sym_r or "").strip().upper()
        canon_e = normalize_exchange_code(exch_r)
        if not clean_s:
            return None
        if clean_s not in seen_syms:
            seen_syms.add(clean_s)
            resolved_pairs.append((clean_s, canon_e))
        return clean_s

    if use_pf:
        if effective_tg_id is not None:
            try:
                tg_state = _load_tg_portfolio_state(sb, int(effective_tg_id))
                existing_cash = max(0.0, _safe_float(tg_state.get("cash_balance")) or 0.0)
                for row in (tg_state.get("positions") or []):
                    qty = _safe_float(row.get("quantity")) or 0.0
                    raw_sym = str(row.get("symbol") or "").strip()
                    if raw_sym and qty > 0:
                        clean_u = _add_resolved(raw_sym, market)
                        if clean_u:
                            existing_shares_map[clean_u] = existing_shares_map.get(clean_u, 0.0) + qty
            except Exception as pf_err:
                return {"status": "error", "message": f"تعذر قراءة مراكز محفظة تليجرام: {pf_err}"}
        elif not user_id:
            if not req_syms_raw:
                return {
                    "status": "error",
                    "requires_login": True,
                    "message": "يلزم تسجيل الدخول لتحسين محفظتك المحفوظة، أو اذكر قائمة رموز الأسهم ورأس المال المطلوب توزيعه مباشرة.",
                }
        else:
            try:
                pos_res = (
                    sb.from_("positions")
                    .select("symbol, quantity, entry_price")
                    .eq("user_id", user_id)
                    .eq("status", "open")
                    .limit(101)
                    .execute()
                )
                if len(pos_res.data or []) >= 101:
                    return {
                        "status": "error", "rotationBlocked": True,
                        "message": "المحفظة تضم أكثر من 100 سجل مفتوح؛ لم نحسب خطة على جزء منها.",
                    }
                for row in (pos_res.data or []):
                    qty = _safe_float(row.get("quantity")) or 0.0
                    raw_sym = str(row.get("symbol") or "").strip()
                    if raw_sym and qty > 0:
                        clean_u = _add_resolved(raw_sym, market)
                        if clean_u:
                            existing_shares_map[clean_u] = existing_shares_map.get(clean_u, 0.0) + qty
                prof_res = sb.from_("profiles").select("cash_balance").eq("id", user_id).limit(1).execute()
                if prof_res.data:
                    existing_cash = max(0.0, _safe_float(prof_res.data[0].get("cash_balance")) or 0.0)
            except Exception as pf_err:
                return {"status": "error", "message": f"تعذر قراءة مراكز المحفظة: {pf_err}"}

    for raw_s in req_syms_raw:
        _add_resolved(raw_s, market)

    if len(resolved_pairs) > 20:
        return {
            "status": "error",
            "message": "عدد الأسهم المطلوب تدويرها يتجاوز حد 20 سهماً للمحرك. حدد قائمة أصغر صراحةً؛ لن نستبعد مراكز أو رموزاً بصمت.",
        }
    resolved_syms = [s for s, _ in resolved_pairs]
    if not resolved_syms:
        return {
            "status": "error",
            "message": "لم يتم العثور على أسهم للتحسين. اذكر رموز الأسهم المطلوب توزيع رأس المال عليها أو أضف مراكز إلى محفظتك أولاً.",
        }

    _mark_stage("resolve_holdings_ms")
    # Determine canonical exchange code (EGX, TADAWUL, DFM, ADX, QSE)
    if market:
        exch = normalize_exchange_code(market)
    else:
        pair_exches = [e for _, e in resolved_pairs if e]
        active_ctx = normalize_exchange_code(_ACTIVE_MARKET_CTX.get() or "EGX")
        if pair_exches:
            counts = {e: pair_exches.count(e) for e in dict.fromkeys(pair_exches)}
            max_cnt = max(counts.values())
            top_exches = [e for e, c in counts.items() if c == max_cnt]
            exch = active_ctx if active_ctx in top_exches else top_exches[0]
        else:
            exch = active_ctx
    currency = currency_for_market(exch)
    # The profile cash_balance is EGP only; never add it to Saudi/GCC holdings.
    if use_pf and effective_tg_id is None and exch != "EGX":
        existing_cash = 0.0
    sharia_mkt_arg = "tasi" if exch == "TADAWUL" else exch.lower()

    # Cross-market isolation: never mix tickers from different exchanges/currencies in one optimization run
    excluded_cross_market: List[Dict[str, str]] = [
        {"symbol": s, "exchange": e, "currency": _currency_for_symbol(s, e)}
        for s, e in resolved_pairs
        if e != exch
    ]
    resolved_syms = [s for s, e in resolved_pairs if e == exch]
    if not resolved_syms:
        return {
            "status": "error",
            "excludedCrossMarket": excluded_cross_market,
            "message": f"لا توجد أسهم من السوق المختار ({exch}) بعد فصل أسهم الأسواق الأخرى ذات العملات المختلفة.",
        }

    # EGX USD vs EGP currency isolation: prevent mixing USD ($) tickers with EGP (ج.م) capital/cash
    excluded_diff_currency: List[str] = []
    is_pure_usd_egx = False
    if exch == "EGX":
        egp_syms = [s for s in resolved_syms if s not in EGX_USD_SYMBOLS]
        usd_syms = [s for s in resolved_syms if s in EGX_USD_SYMBOLS]
        if usd_syms and not egp_syms:
            currency = "$"
            existing_cash = 0.0
            is_pure_usd_egx = True
        elif usd_syms and egp_syms:
            resolved_syms = egp_syms
            excluded_diff_currency = usd_syms

    fractional = [symbol for symbol in resolved_syms if abs(existing_shares_map.get(symbol, 0) - round(existing_shares_map.get(symbol, 0))) > 1e-6]
    if use_pf and fractional:
        return {
            "status": "error", "rotationBlocked": True,
            "fractionalHeldSymbols": sorted(fractional),
            "message": "المحاكاة تتطلب وحدات أسهم صحيحة. لم نقرّب كمية مركز كسري أو نحتسب حصيلة بيعه.",
        }

    # Optional Sharia filter (preserve held non-Sharia positions on portfolio rotation so wealth -> SELL, not vanished!)
    excluded_sharia: List[str] = []
    held_non_sharia_syms: set[str] = set()
    if sharia_only:
        filtered = []
        for s in resolved_syms:
            if is_sharia_compliant(s, market=sharia_mkt_arg):
                filtered.append(s)
            else:
                excluded_sharia.append(s)
                if use_pf and existing_shares_map.get(s, 0.0) > 0:
                    filtered.append(s)
                    held_non_sharia_syms.add(s)
        resolved_syms = filtered
        if not resolved_syms:
            return {
                "status": "error",
                "excluded_non_sharia": excluded_sharia,
                "message": "جميع الأسهم المطلوبة غير مدرجة في قائمة الأسهم المتوافقة مع الشريعة لهذا السوق.",
            }

    # 2. Route market tables to the proper market Supabase (EGX primary vs Saudi/GCC SAUDI_SUPABASE)
    mkt_sb = _get_sb_for_market(exch) or sb
    ind_map: Dict[str, Dict[str, Any]] = {}
    stock_meta: Dict[str, Dict[str, Any]] = {}
    price_rows: List[Dict[str, Any]] = []
    cutoff_date = (datetime.now(timezone.utc) - timedelta(days=145)).strftime("%Y-%m-%d")

    try:
        if exch == "EGX":
            ti_cols = "symbol, date, close, rsi_14, ema_50, ema_200, r_vol, atr_14, change_pct, exchange"
            ti_order = "date"
        else:
            ti_cols, ti_order = _saudi_ti_select_and_order(mkt_sb)
        ind_res = (
            mkt_sb.from_("stock_technical_indicators")
            .select(ti_cols)
            .eq("exchange", exch)
            .in_("symbol", resolved_syms)
            .order(ti_order, desc=True)
            .limit(len(resolved_syms) * 2)
            .execute()
        )
        for row in (ind_res.data or []):
            s_u = str(row.get("symbol") or "").strip().upper()
            if s_u and s_u not in ind_map:
                ind_map[s_u] = row
    except Exception:
        pass

    try:
        st_cols = "symbol, name, name_ar, exchange" if exch == "EGX" else "symbol, name, name_ar, sector, exchange"
        st_res = (
            mkt_sb.from_("stocks")
            .select(st_cols)
            .eq("exchange", exch)
            .in_("symbol", resolved_syms)
            .limit(len(resolved_syms) * 2)
            .execute()
        )
        for row in (st_res.data or []):
            s_u = str(row.get("symbol") or "").strip().upper()
            if s_u and s_u not in stock_meta:
                stock_meta[s_u] = row
    except Exception:
        pass

    # Fetch rich institutional fundamentals (sector, industry, fund_score, dividendYield, eps, pe, roe) for ALL markets
    fund_opt_map: Dict[str, Dict[str, Any]] = {}
    try:
        sf_res = (
            mkt_sb.from_("stock_fundamentals")
            .select("symbol, data, fund_score")
            .eq("exchange", exch)
            .in_("symbol", resolved_syms)
            .limit(len(resolved_syms) + 5)
            .execute()
        )
        for row in (sf_res.data or []):
            s_u = str(row.get("symbol") or "").strip().upper()
            if s_u and s_u not in fund_opt_map:
                fund_opt_map[s_u] = row
    except Exception:
        pass

    try:
        price_rows = _portfolio_price_history(mkt_sb, exch, resolved_syms, since=cutoff_date)
    except Exception:
        if use_pf:
            return {"status": "error", "rotationBlocked": True, "priceHistoryUnavailable": True,
                    "message": "تعذر جلب سجل الأسعار كاملًا. لم تُحسب خطة تدوير."}
        price_rows = []

    returns_map = compute_returns_by_date(price_rows)
    _mark_stage("market_data_ms")
    price_rows_by_sym: Dict[str, List[Dict[str, Any]]] = {}
    for row in price_rows:
        s_u = str(row.get("symbol") or "").strip().upper()
        if s_u:
            lst = price_rows_by_sym.setdefault(s_u, [])
            if len(lst) < 120:
                lst.append(row)

    # Optional Fair Value upside map for ALL 4 markets (cached, zero extra DB queries on warm cache)
    fv_upside_map: Dict[str, float] = {}
    _fv_mkt_map = {"EGX": "egx", "TADAWUL": "tasi", "QSE": "qatar", "DFM": "uae", "ADX": "uae"}
    try:
        fv_key = _fv_mkt_map.get(exch)
        if fv_key:
            from api.routers.offload_public import _get_fair_value
            fv_rep = _get_fair_value(fv_key)
            for st in (fv_rep.get("stocks") or []):
                s_u = str(st.get("symbol") or "").strip().upper()
                up = _safe_float(st.get("upsidePct"))
                if s_u and up is not None:
                    fv_upside_map[s_u] = up
    except Exception:
        pass

    try:
        from api.routers.offload_public import _resolve_sector_ar
    except Exception:
        _resolve_sector_ar = None

    # 3. Assemble AssetInput list (combining Fair Value + Fundamental Quality + Liquidity + Technical Health)
    candidate_items: List[Dict[str, Any]] = []
    missing_syms: List[str] = []
    price_dates: Dict[str, Optional[str]] = {}
    suspended_held: List[str] = []
    fund_summary_by_sym: Dict[str, Dict[str, Any]] = {}
    for sym in resolved_syms:
        ind = ind_map.get(sym) or {}
        meta = stock_meta.get(sym) or {}
        sf_row = fund_opt_map.get(sym) or {}
        raw_sf_data = sf_row.get("data") if isinstance(sf_row.get("data"), dict) else {}
        price, _, price_date = _portfolio_quote(ind, price_rows_by_sym.get(sym) or [])
        if not price or not _math.isfinite(price) or price <= 0:
            missing_syms.append(sym)
            continue
        price_dates[sym] = price_date
        atr = _safe_price(ind.get("atr_14"))
        fallback_vol = max(0.008, min(0.08, (atr / price) if (atr and price > 0) else 0.022))

        adj_ema50, adj_ema200, sp_factor, _ = _detect_and_adjust_price_split(
            price_rows_by_sym.get(sym) or [],
            _safe_price(ind.get("ema_50")),
            _safe_price(ind.get("ema_200")),
            price,
        )
        sf_data, _ = _normalize_split_adjusted_fundamentals(raw_sf_data, price, split_factor=sp_factor)

        f_score = _safe_float(sf_row.get("fund_score"))
        f_dy = _safe_float(sf_data.get("dividendYield") or sf_data.get("dividend_yield"))
        f_eps = _safe_float(sf_data.get("eps") if sf_data.get("eps") is not None else sf_data.get("trailing_eps"), 4)
        f_ni = _safe_float(sf_data.get("netIncome") if sf_data.get("netIncome") is not None else sf_data.get("net_income"), 2)
        f_bvps = _safe_float(
            sf_data.get("bookValuePerShare")
            if sf_data.get("bookValuePerShare") is not None
            else (sf_data.get("book_value_per_share") if sf_data.get("book_value_per_share") is not None else sf_data.get("bvps")),
            4,
        )
        f_pe = _safe_float(sf_data.get("peRatio") or sf_data.get("pe_ratio"))
        f_roe = _safe_float(sf_data.get("roe") or sf_data.get("return_on_equity"))
        f_fcf = _safe_float(
            sf_data.get("freeCashFlow")
            if sf_data.get("freeCashFlow") is not None
            else sf_data.get("free_cash_flow"),
            2,
        )
        is_loss_making, is_negative_equity = _portfolio_financial_flags(f_ni, f_eps, f_bvps)

        liq_opt = _assess_stock_liquidity(price_rows_by_sym.get(sym) or [], ind, price, exch)
        zero_vol_days_10 = liq_opt["zero_vol_days_10"]
        if use_pf and existing_shares_map.get(sym, 0) > 0 and zero_vol_days_10 >= 3 and liq_opt["avg_vol_10"] == 0:
            suspended_held.append(sym)
        is_illiquid = liq_opt["is_illiquid"]
        r_vol = liq_opt["r_vol"]
        is_thin_liquidity = bool((not is_illiquid) and liq_opt["is_thin_liquidity"])
        is_unhealthy_loss = bool(is_negative_equity or (is_loss_making and (f_score is None or f_score < 50.0)))
        over_and_weak = bool(
            f_pe is not None
            and f_pe > 30.0
            and ((f_fcf is not None and f_fcf < 0) or (adj_ema50 and price < adj_ema50))
        )
        weak_fund_downtrend = bool(
            (f_score is not None and f_score < 45.0)
            and (adj_ema50 and price < adj_ema50)
        )
        is_full_downtrend = bool(
            adj_ema50 and adj_ema50 > 0 and price < adj_ema50
            and adj_ema200 and adj_ema200 > 0 and price < adj_ema200
        )
        is_non_sharia_sell = bool(sharia_only and sym in held_non_sharia_syms)
        is_hard_excluded = bool(
            is_non_sharia_sell or is_illiquid or is_negative_equity or is_loss_making or over_and_weak or weak_fund_downtrend
        )
        is_hold_core = bool(
            (not is_hard_excluded)
            and (not is_full_downtrend)
            and (f_score is not None and f_score >= 65.0)
            and (f_pe is None or f_pe <= 22.0)
        )

        fund_summary_by_sym[sym] = {
            k: v
            for k, v in {
                "fund_score": f_score,
                "dividend_yield_pct": f_dy,
                "pe_ratio": f_pe,
                "roe_pct": f_roe,
                "is_illiquid": True if is_illiquid else None,
                "is_thin_liquidity": True if is_thin_liquidity else None,
            }.items()
            if v is not None
        }

        # Bounded quantitative composite signal in [-1, 1] (Fundamental Quality + Fair Value + Trend + RSI + RVol)
        score = 0.0
        if f_score is not None:
            # Map fund_score (0..100, centered at 55) into [-0.30, +0.30]
            score += max(-0.30, min(0.30, (f_score - 55.0) / 130.0))
        if is_loss_making:
            score -= 0.35  # Penalize loss-making companies inside portfolio optimizer
        else:
            if f_fcf is not None and f_fcf < 0:
                score -= 0.18
            if f_pe is not None and f_pe > 30.0:
                score -= 0.25
            if f_dy is not None and f_dy >= 3.0:
                score += min(0.12, f_dy / 50.0)

        up_pct = fv_upside_map.get(sym)
        if up_pct is not None:
            # Never apply an upside valuation bonus to loss-making or illiquid stocks
            if not is_loss_making and not is_illiquid:
                score += max(-0.35, min(0.35, up_pct / 75.0))
            elif up_pct < 0:
                score += max(-0.35, up_pct / 75.0)
        if adj_ema50 and adj_ema50 > 0:
            score += 0.20 if price >= adj_ema50 else -0.15
        rsi = _safe_float(ind.get("rsi_14"))
        if rsi is not None:
            if 45.0 <= rsi <= 65.0:
                score += 0.12
            elif rsi > 74.0:
                score -= 0.18
            elif rsi < 35.0:
                score -= 0.08
        if r_vol is not None and r_vol >= 1.1 and not is_illiquid:
            score += 0.08
        score = max(-1.0, min(1.0, score))

        raw_sec = meta.get("sector") or sf_data.get("sector")
        raw_ind = sf_data.get("industry")
        if _resolve_sector_ar is not None:
            sector_label = str(_resolve_sector_ar(sym, raw_sec, raw_ind) or raw_sec or "أخرى").strip() or "أخرى"
        else:
            sector_label = str(raw_sec or "أخرى").strip() or "أخرى"
        name_ar = str(meta.get("name_ar") or sf_data.get("name_ar") or meta.get("name") or sf_data.get("name") or sym).strip()

        candidate_items.append({
            "sym": sym,
            "price": price,
            "name_ar": name_ar,
            "sector_label": sector_label,
            "existing_shares": existing_shares_map.get(sym, 0.0),
            "score": score,
            "fallback_vol": fallback_vol,
            "returns": returns_map.get(sym) or {},
            "is_illiquid": is_illiquid,
            "is_thin_liquidity": is_thin_liquidity,
            "is_unhealthy_loss": is_unhealthy_loss,
            "is_loss_making": is_loss_making,
            "is_negative_equity": is_negative_equity,
            "is_non_sharia_sell": is_non_sharia_sell,
            "is_hard_excluded": is_hard_excluded,
            "is_hold_core": is_hold_core,
            "is_full_downtrend": is_full_downtrend,
            "weak_fund_downtrend": weak_fund_downtrend,
            "over_and_weak": over_and_weak,
            "f_pe": f_pe,
            "f_score": f_score,
            "avg_vol_10": liq_opt.get("avg_vol_10"),
            "zero_vol_days_10": zero_vol_days_10,
        })

    unpriced_holdings = [s for s in missing_syms if existing_shares_map.get(s, 0.0) > 0]
    if use_pf and unpriced_holdings:
        return {
            "status": "error",
            "missingSymbols": unpriced_holdings,
            "missingHeldSymbols": unpriced_holdings,
            "rotationBlocked": True,
            "message": "تعذر تسعير مراكز مملوكة: " + ", ".join(unpriced_holdings)
                       + ". لا يمكن حساب إجمالي المحفظة أو تدويرها بدقة قبل توفير أسعار صالحة لها.",
        }
    # A zero-volume holding may be marked at its close but must never finance buys.
    # Require one verified session across both groups; stale marks are not silently dropped.
    sessions = sorted({value for value in price_dates.values() if value})
    if use_pf and len(sessions) > 1:
        return {
            "status": "error", "rotationBlocked": True, "priceDates": sessions,
            "message": "لا يمكن تدوير المحفظة بأسعار من جلسات مختلفة.",
        }
    frozen = [
        {"symbol": it["sym"], "shares": int(it["existing_shares"]),
         "price": it["price"], "referenceValue": round(it["existing_shares"] * it["price"], 2),
         "priceAsOf": price_dates[it["sym"]], "reason": "zero_liquidity"}
        for it in candidate_items if it["sym"] in suspended_held
    ]
    if frozen:
        candidate_items = [it for it in candidate_items if it["sym"] not in suspended_held]
        if not candidate_items or not any(it["existing_shares"] > 0 for it in candidate_items):
            return {
                "status": "error", "rotationBlocked": True, "frozenHoldings": frozen,
                "zeroLiquidityHeldSymbols": sorted(suspended_held),
                "message": "لا توجد مراكز قابلة للتدوير؛ المراكز عديمة التداول تظل كما هي.",
            }
    frozen_equity = round(sum(it["referenceValue"] for it in frozen), 2)
    # An explicit total includes the marked value of the frozen positions.
    sleeve_capital = (parsed_capital - frozen_equity
                      if parsed_capital is not None and use_pf and capital_mode == "total"
                      else parsed_capital)
    holdings_eq_pre = sum(it["existing_shares"] * it["price"] for it in candidate_items)
    if sleeve_capital is not None:
        est_total_eq = (holdings_eq_pre + existing_cash + sleeve_capital
                        if use_pf and capital_mode == "additional" else sleeve_capital)
    else:
        est_total_eq = holdings_eq_pre + existing_cash

    healthy_count = sum(1 for item in candidate_items if not item["is_hard_excluded"])
    core_count = sum(1 for item in candidate_items if item["is_hold_core"])
    eff_default_max_w = 25.0 if healthy_count >= 5 else 35.0
    eff_cap_pct = float(max_weight_pct) if max_weight_pct is not None else eff_default_max_w
    eff_cap_frac = eff_cap_pct / 100.0
    eff_invested_frac = max(0.0, min(1.0, 1.0 - max(0.0, min(0.80, (cash_floor_pct / 100.0) * (1 + frozen_equity / est_total_eq) if est_total_eq > 0 else 0.0))))
    core_cap_sum = sum(
        min(eff_cap_frac, 0.15) if (healthy_count >= 3 and it["is_thin_liquidity"]) else eff_cap_frac
        for it in candidate_items
        if it["is_hold_core"]
    )
    watch_cap_sum = sum(
        min(
            min(eff_cap_frac, 0.15) if (healthy_count >= 3 and it["is_thin_liquidity"]) else eff_cap_frac,
            ((it["existing_shares"] * it["price"]) / est_total_eq) if est_total_eq > 0 else 0.0,
        )
        for it in candidate_items
        if (not it["is_hard_excluded"] and not it["is_hold_core"])
    )
    cap_hold_watch = bool(use_pf and core_count >= 3 and (core_cap_sum + watch_cap_sum) >= eff_invested_frac + 1e-6)

    assets: List[AssetInput] = []
    for item in candidate_items:
        max_w_ov = None
        excl_reason = None
        sc = item["score"]
        if item.get("is_non_sharia_sell"):
            max_w_ov = 0.0
            sc = -0.90
            excl_reason = "غير مدرج في مؤشر الشريعة — تصفية كامل المركز لتحويل المحفظة للشرعي"
        elif (use_pf or healthy_count >= 1) and item["is_hard_excluded"]:
            max_w_ov = 0.0
            sc = -0.85
            if item["is_illiquid"] and item["is_loss_making"]:
                excl_reason = f"سيولة شبه منعدمة ({item['zero_vol_days_10']} جلسات تداول صفري) وخسائر صافية — مستبعد من الشراء"
            elif item["is_illiquid"]:
                excl_reason = f"سيولة منعدمة أو ضعيفة جداً ({item['zero_vol_days_10']} جلسات تداول صفري) — مستبعد من الشراء"
            elif item["is_negative_equity"]:
                excl_reason = "شركة خاسرة وحقوق ملكية سالبة — مستبعد من الشراء أو التعزيز"
            elif item["is_loss_making"]:
                excl_reason = "شركة تحقق صافي خسائر — مستبعد من الشراء أو التعزيز"
            elif item["over_and_weak"]:
                excl_reason = f"مكرر ربحية متضخم (P/E={float(item['f_pe']):.1f}x) مع اتجاه هابط أو تدفق نقدي سالب — مستبعد من الشراء"
            elif item["weak_fund_downtrend"]:
                excl_reason = f"تقييم مالي ضعيف ({float(item['f_score']):.0f}/100) ومسار هابط تحت المتوسط 50 — مستبعد من الشراء أو التعزيز"
            else:
                excl_reason = "شركة خاسرة وتقييم مالي ضعيف — مستبعد من زيادة الوزن"
        elif use_pf and item["existing_shares"] > 0 and (
            item["is_full_downtrend"] or (item["f_score"] is not None and float(item["f_score"]) < 45.0)
        ):
            curr_w_frac = ((item["existing_shares"] * item["price"]) / est_total_eq) if est_total_eq > 0 else 0.0
            base_watch_cap = min(eff_cap_frac, 0.15) if (healthy_count >= 3 and item["is_thin_liquidity"]) else eff_cap_frac
            max_w_ov = min(base_watch_cap, curr_w_frac)
            if item["is_full_downtrend"]:
                excl_reason = "مسار هابط تحت EMA50 وEMA200 — يُمنع التعزيز التلقائي (احتفاظ أو تقليص فقط)"
            else:
                excl_reason = f"تقييم مالي ضعيف ({float(item['f_score']):.0f}/100) — يُمنع التعزيز التلقائي"
        elif cap_hold_watch and (not item["is_hold_core"]):
            curr_w_frac = ((item["existing_shares"] * item["price"]) / est_total_eq) if est_total_eq > 0 else 0.0
            base_watch_cap = min(eff_cap_frac, 0.15) if (healthy_count >= 3 and item["is_thin_liquidity"]) else eff_cap_frac
            max_w_ov = min(base_watch_cap, curr_w_frac)
        elif healthy_count >= 3 and item["is_thin_liquidity"]:
            max_w_ov = min(eff_cap_frac, 0.15)
        assets.append(
            AssetInput(
                symbol=item["sym"],
                price=item["price"],
                name_ar=item["name_ar"],
                sector=item["sector_label"],
                current_shares=item["existing_shares"],
                expected_score=sc,
                fallback_daily_vol=item["fallback_vol"],
                returns_by_date=item["returns"],
                max_weight_override=max_w_ov,
                exclusion_reason=excl_reason,
                avg_daily_volume=item.get("avg_vol_10"),
            )
        )

    if not assets:
        return {
            "status": "error",
            "missing_symbols": missing_syms,
            "message": "لم يتم العثور على أسعار متاحة للرموز المطلوبة في قاعدة البيانات.",
        }


    quote_complete = len(sessions) == 1 and all(price_dates.get(s) for s in [*(a.symbol for a in assets), *(r["symbol"] for r in frozen)])

    holdings_equity = sum(a.current_shares * a.price for a in assets)
    if sleeve_capital is not None:
        total_capital = (holdings_equity + existing_cash + sleeve_capital
                         if use_pf and capital_mode == "additional" else sleeve_capital)
        if use_pf and capital_mode == "total" and total_capital + 0.01 < holdings_equity + existing_cash:
            return {"status": "error", "message": "إجمالي رأس المال المحدد أقل من قيمة المراكز والسيولة المسجلة؛ حدد مبلغ السحب أو استخدم محفظة مستقلة قبل حساب التدوير."}
    elif holdings_equity + existing_cash > 0:
        total_capital = holdings_equity + existing_cash
    else:
        total_capital = 10000.0 if is_pure_usd_egx else (100000.0 if exch == "EGX" else 50000.0)

    _mark_stage("assemble_assets_ms")
    try:
        res = optimize_portfolio_or(
            assets,
            total_capital=total_capital,
            objective=normalize_objective(objective),
            max_weight_pct=eff_cap_pct,
            max_sector_pct=float(max_sector_pct) if max_sector_pct is not None else 35.0,
            min_cash_pct=cash_floor_pct,
            frozen_equity=frozen_equity,
            protect_slippage=use_pf,
            exchange=exch,
            turnover_penalty=0.015 if holdings_equity > 0 else 0.0,
        )
    except CashFloorInfeasible:
        return {
            "status": "error", "portfolioRotation": use_pf, "cashFloorInfeasible": True,
            "message": "لم يمكن تحقيق الحد الأدنى للكاش بعد الرسوم ضمن قيود الخطة؛ لم تُحسب أوامر.",
        }

    _mark_stage("optimize_ms")
    # Enrich OR allocations with fundamental metrics & portfolio-level weighted fund_score / dividend yield
    allocs = res.get("allocations") if isinstance(res, dict) else None
    if isinstance(allocs, list):
        w_fs_num = w_fs_den = 0.0
        w_dy_num = 0.0
        for row in allocs:
            s_u = str(row.get("symbol") or "").upper()
            fs_info = fund_summary_by_sym.get(s_u) or {}
            if fs_info:
                row.update(fs_info)
            tw = float(row.get("targetWeightPct") or 0.0)
            if tw > 0:
                if fs_info.get("fund_score") is not None:
                    w_fs_num += tw * float(fs_info["fund_score"])
                    w_fs_den += tw
                if fs_info.get("dividend_yield_pct") is not None:
                    w_dy_num += (tw / 100.0) * float(fs_info["dividend_yield_pct"])
        if w_fs_den > 0:
            res["weightedFundScore"] = round(w_fs_num / w_fs_den, 1)
        if w_dy_num > 0:
            res["expectedDividendYieldPct"] = round(w_dy_num, 2)

    _mark_stage("enrich_ms")
    _stage_timings = {
        "resolve_holdings_ms": _stage_marks.get("resolve_holdings_ms", 0.0),
        "market_data_ms": round(_stage_marks.get("market_data_ms", 0.0) - _stage_marks.get("resolve_holdings_ms", 0.0), 1),
        "assemble_assets_ms": round(_stage_marks.get("assemble_assets_ms", 0.0) - _stage_marks.get("market_data_ms", 0.0), 1),
        "optimize_ms": round(_stage_marks.get("optimize_ms", 0.0) - _stage_marks.get("assemble_assets_ms", 0.0), 1),
        "enrich_ms": round(_stage_marks.get("enrich_ms", 0.0) - _stage_marks.get("optimize_ms", 0.0), 1),
        "total_ms": _stage_marks.get("enrich_ms", 0.0),
    }
    logger.info("[optimize_portfolio] stage timings ms: %s", _stage_timings)
    return {
        "status": "success",
        "stage_timings_ms": _stage_timings,
        "currency": currency,
        "exchange": exch,
        "capitalMode": capital_mode if parsed_capital is not None and use_pf else ("independent" if parsed_capital is not None else "saved_portfolio"),
        "capitalAssumedDefault": bool(parsed_capital is None and (holdings_equity + existing_cash) <= 0),
        "excludedNonSharia": excluded_sharia,
        "missingSymbols": missing_syms,
        **(
            {
                "excludedCrossMarket": excluded_cross_market,
                "crossMarketNoteAr": (
                    f"تم فصل أسهم الأسواق الأخرى ({', '.join(x['symbol'] for x in excluded_cross_market)}) "
                    f"عن محرك التحسين لأن عملتها وسوقها مختلف عن {exch} ({currency})."
                ),
            }
            if excluded_cross_market
            else {}
        ),
        **(
            {
                "excludedDifferentCurrency": excluded_diff_currency,
                "currencySeparationNoteAr": (
                    f"تم فصل الأسهم المقومة بالدولار الأمريكي ({', '.join(excluded_diff_currency)}) "
                    "لمنع خلط أسعار الدولار ($) مع الجنيه المصري (ج.م) في نفس معادلة التوزيع."
                ),
            }
            if excluded_diff_currency
            else {}
        ),
        "optimization": res,
        "portfolioRotation": use_pf,
        "priceAsOf": sessions[0] if quote_complete else None,
        "priceSnapshotComplete": quote_complete,
        "startingCash": round(total_capital - holdings_equity, 2),
        "beforeHoldingsValue": round(holdings_equity, 2),
        "partialRotation": bool(frozen),
        "frozenHoldings": frozen,
        "frozenHoldingsValue": frozen_equity,
        "fullPortfolioBeforeHoldingsValue": round(holdings_equity + frozen_equity, 2),
        "disclaimerAr": "نتائج المحاكاة الرياضية (بحوث العمليات) أداة تحليل كمي لإدارة المخاطر والتنويع لأغراض البحث والتعليم الشخصي فقط، وليست توصية استثمارية أو ضماناً للعائد.",
    }


async def execute_optimize_portfolio(
    user_id: Optional[str],
    symbols: Optional[List[str]] = None,
    capital: Optional[float] = None,
    use_my_portfolio: bool = False,
    objective: str = "hrp",
    max_weight_pct: Optional[float] = None,
    max_sector_pct: Optional[float] = None,
    min_cash_pct: Optional[float] = None,
    sharia_only: bool = False,
    market: Optional[str] = None,
    telegram_user_id: Optional[int] = None,
    capital_mode: Optional[str] = None,
) -> Dict[str, Any]:
    effective_tg_id = telegram_user_id if telegram_user_id is not None else _TG_PORTFOLIO_CTX.get()
    result = await _run_sync_tool(
        _sync_optimize_portfolio,
        user_id,
        symbols,
        capital,
        use_my_portfolio,
        objective,
        max_weight_pct,
        max_sector_pct,
        min_cash_pct,
        sharia_only,
        market,
        effective_tg_id,
        capital_mode,
    )
    if use_my_portfolio or not any(str(sym or "").strip() for sym in (symbols or [])):
        return {**result, "portfolioRotation": True}
    return result



# ---------------------------------------------------------------------------
# Tool: manage_automations
# ---------------------------------------------------------------------------
_TIME_HHMM_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def _normalize_hhmm(raw: str) -> Optional[str]:
    m = _TIME_HHMM_RE.match((raw or "").strip())
    if not m:
        return None
    return f"{int(m.group(1)):02d}:{int(m.group(2)):02d}"


def _sync_manage_automations(
    user_id: Optional[str],
    operation: str = "list",
    name: Optional[str] = None,
    prompt: Optional[str] = None,
    scheduled_times: Optional[List[str]] = None,
    scheduled_time: Optional[str] = None,
    days_of_week: str = "trading_days",
    automation_id: Optional[str] = None,
    is_active: Optional[bool] = None,
) -> Dict[str, Any]:
    """Create, list, toggle, or delete Scheduled AI Chat Automations directly from chat."""
    if not user_id:
        return {
            "status": "error",
            "requires_login": True,
            "message": "يلزم تسجيل الدخول لحسابك على الموقع لإدارة المهام المجدولة (الأتمتة).",
        }

    sb = _get_sb()
    op = (operation or "list").lower().strip()

    # Deterministic portfolio snapshot so the model never guesses whether the
    # portfolio is empty when creating a "follow my portfolio" automation.
    def _portfolio_snapshot() -> Dict[str, Any]:
        try:
            rows = (
                sb.from_("positions")
                .select("symbol")
                .eq("user_id", user_id)
                .eq("status", "open")
                .limit(30)
                .execute()
            ).data or []
            syms = sorted({str(r.get("symbol") or "").upper() for r in rows if r.get("symbol")})
            return {
                "portfolio_positions_count": len(syms),
                "portfolio_symbols": syms,
                "portfolio_is_empty": len(syms) == 0,
            }
        except Exception:
            return {"portfolio_positions_count": None, "portfolio_symbols": []}

    if op == "list":
        try:
            res = (
                sb.from_("scheduled_chat_automations")
                .select("id,name,prompt,scheduled_time,days_of_week,is_active,last_run_at,last_status,created_at")
                .eq("user_id", user_id)
                .order("created_at", desc=True)
                .limit(10)
                .execute()
            )
            rows = res.data or []
            return {
                "status": "success",
                "operation": "list",
                "count": len(rows),
                "max_allowed": 5,
                "automations": rows,
                "message": f"لديك {len(rows)} مهمة مجدولة من أصل 5 مهام متاحة.",
            }
        except Exception as e:
            return {"status": "error", "message": f"تعذر جلب المهام المجدولة: {str(e)}"}

    # Stopping automated messages must always be allowed (even without an active
    # subscription) and must actually update every active automation.
    if op in {"disable_all", "stop_all"} or (op == "toggle" and not automation_id and is_active is False):
        try:
            targets = (
                sb.from_("scheduled_chat_automations")
                .select("id,name,scheduled_time,last_status")
                .eq("user_id", user_id)
                .eq("is_active", True)
                .execute()
            ).data or []
            target_ids = [row.get("id") for row in targets if row.get("id") is not None]
            if target_ids:
                (sb.from_("scheduled_chat_automations").update({"is_active": False})
                 .eq("user_id", user_id).eq("is_active", True).execute())
            remaining = (sb.from_("scheduled_chat_automations").select("id")
                         .eq("user_id", user_id).eq("is_active", True).limit(6).execute()).data or []
            if remaining:
                return {"status": "error", "operation": "disable_all", "disabled_count": 0,
                        "remaining_active_count": len(remaining),
                        "message": "تعذر تأكيد إيقاف كل المهام المجدولة؛ توجد مهام نشطة متبقية. لم أؤكد اكتمال الإيقاف."}
            verified_rows = []
            if target_ids:
                verified_rows = (sb.from_("scheduled_chat_automations")
                    .select("id,name,scheduled_time,last_status").eq("user_id", user_id)
                    .eq("is_active", False).in_("id", target_ids).execute()).data or []
            verified_ids = {row.get("id") for row in verified_rows}
            if verified_ids != set(target_ids):
                return {"status": "error", "operation": "disable_all", "disabled_count": len(verified_ids),
                        "target_count": len(target_ids), "remaining_active_count": 0,
                        "message": "تعذر التحقق من حالة كل المهام التي كان مطلوباً إيقافها؛ لم أؤكد اكتمال الإيقاف."}
            try:
                from api.scheduled_automations_worker import sync_automations_cache
                threading.Thread(target=sync_automations_cache, daemon=True).start()
            except Exception:
                pass
            names = [str(row.get("name") or "") for row in verified_rows if row.get("name")]
            in_flight = [row for row in verified_rows if str(row.get("last_status") or "").lower() == "running"]
            in_flight_names = [str(row.get("name") or "") for row in in_flight if row.get("name")]
            detail = f" ({'، '.join(names[:5])})" if names else ""
            message = f"تم تعطيل {len(verified_rows)} مهمة مجدولة{detail}. لن يبدأ تشغيل جديد."
            if in_flight:
                message += (f" كان هناك {len(in_flight)} تشغيل جارٍ عند التعطيل؛ يعيد العامل فحص الحالة قبل الإرسال، "
                            "لكن أي طلب إرسال وصل لتيليجرام قبل إيقافه قد يكتمل.")
            if not verified_rows:
                message = "لا توجد مهام مجدولة نشطة لتعطيلها الآن."
            return {"status": "success", "operation": "disable_all", "disabled_count": len(verified_rows),
                    "disabled_names": names, "in_flight_count": len(in_flight), "in_flight_names": in_flight_names,
                    "skip_followup_list": True, "message": message}
        except Exception as e:
            return {"status": "error", "operation": "disable_all", "message": f"تعذر إيقاف المهام المجدولة: {str(e)}"}

    # Verify Chat Pro subscription (Full Pro or AI Chat Only — excludes vip_only) & Telegram link
    is_pro = False
    try:
        from api.plan_limits import has_chat_pro_user

        is_pro = has_chat_pro_user(user_id, sb)
    except Exception:
        is_pro = False

    if not is_pro:
        return {
            "status": "pro_required",
            "message": "ميزة الأتمتة اليومية المجدولة متاحة لمشتركي باقة الشات الذكي (100 ج.م) أو الباقة الشاملة Pro (135 ج.م). يمكنك الترقية عبر https://egxbots.com/pricing",
        }

    tg_chat_id: Optional[str] = None
    try:
        p_res = sb.from_("profiles").select("telegram_chat_id").eq("id", user_id).limit(1).execute()
        if p_res.data:
            tg_chat_id = str(p_res.data[0].get("telegram_chat_id") or "").strip() or None
    except Exception:
        tg_chat_id = None

    if op == "create":
        if not tg_chat_id:
            return {
                "status": "no_telegram_linked",
                "connect_url": f"https://t.me/egxbots_bot?start={user_id}",
                **_portfolio_snapshot(),
                "message": (
                    "حسابك غير مربوط ببوت تليجرام بعد. "
                    f"افتح الرابط التالي واضغط Start لربط حسابك واستلام التقارير المجدولة: https://t.me/egxbots_bot?start={user_id}"
                ),
            }

        clean_prompt = (prompt or "").strip()
        if len(clean_prompt) < 3:
            return {"status": "needs_clarification", "message": "يرجى تحديد نص السؤال المطلوب جدولته بوضوح (3 أحرف على الأقل)."}

        raw_times: List[str] = []
        if isinstance(scheduled_times, list) and scheduled_times:
            raw_times.extend(str(t) for t in scheduled_times if t)
        elif scheduled_time:
            raw_times.append(str(scheduled_time))
        else:
            raw_times.append("08:30")

        norm_times: List[str] = []
        for rt in raw_times:
            nt = _normalize_hhmm(rt)
            if not nt:
                return {"status": "error", "message": f"صيغة الوقت '{rt}' غير صالحة. استخدم صيغة HH:MM مثل 10:30 أو 14:00."}
            if nt not in norm_times:
                norm_times.append(nt)

        try:
            existing_res = (
                sb.from_("scheduled_chat_automations")
                .select("id,name,prompt,scheduled_time,days_of_week,is_active")
                .eq("user_id", user_id)
                .limit(6)
                .execute()
            )
            existing_rows = existing_res.data or []
        except Exception as e:
            return {"status": "error", "message": f"تعذر فحص المهام الحالية: {str(e)}"}

        existing_active_times = set()
        for r in existing_rows:
            if r.get("is_active") is not False and r.get("scheduled_time"):
                nt_ex = _normalize_hhmm(str(r.get("scheduled_time") or ""))
                if nt_ex:
                    existing_active_times.add(nt_ex)
        already_exists_times = [t for t in norm_times if t in existing_active_times]
        to_create_times = [t for t in norm_times if t not in existing_active_times]

        remaining = max(0, 5 - len(existing_rows))
        if not to_create_times:
            return {
                "status": "already_exists",
                "operation": "create",
                "created_count": 0,
                "already_exists_times": already_exists_times,
                "total_count": len(existing_rows),
                "max_allowed": 5,
                "remaining_slots": remaining,
                "active_automations": existing_rows,
                "skip_followup_list": True,
                "message": (
                    f"المواعيد المطلوبة ({', '.join(already_exists_times)}) مسجلة ومفعّلة بالفعل في حسابك "
                    f"({len(existing_rows)} من 5) — لم يتم تكرارها أو استهلاك خانات إضافية."
                ),
            }

        if len(to_create_times) > remaining:
            return {
                "status": "limit_exceeded",
                "existing_count": len(existing_rows),
                "remaining_slots": remaining,
                "already_exists_times": already_exists_times,
                "active_automations": existing_rows,
                "skip_followup_list": True,
                "message": (
                    f"لديك حالياً {len(existing_rows)} مهام مجدولة من الحد الأقصى (5 مهام)، المتبقي {remaining} خانات فقط "
                    f"بينما طلبت إضافة {len(to_create_times)} مواعيد جديدة. احذف مهمة قديمة أو قلّل عدد المواعيد."
                ),
            }

        eff_days = "all_days" if days_of_week == "all_days" else "trading_days"
        base_name = (name or "").strip()[:70]
        if not base_name:
            snippet = clean_prompt.replace("\n", " ").strip()
            base_name = f"استشارة: {snippet[:35]}..." if len(snippet) > 35 else f"استشارة: {snippet}"

        rows_to_insert = []
        for idx, t_str in enumerate(to_create_times):
            row_name = f"{base_name} ({t_str})" if len(to_create_times) > 1 else base_name
            rows_to_insert.append({
                "user_id": user_id,
                "name": row_name[:80],
                "prompt": clean_prompt,
                "scheduled_time": t_str,
                "days_of_week": eff_days,
                "telegram_chat_id": tg_chat_id,
                "is_active": True,
            })

        try:
            ins_res = sb.from_("scheduled_chat_automations").insert(rows_to_insert).execute()
            created = ins_res.data or rows_to_insert
            try:
                from api.scheduled_automations_worker import sync_automations_cache
                threading.Thread(target=sync_automations_cache, daemon=True).start()
            except Exception:
                pass
            total_after = len(existing_rows) + len(created)
            remaining_after = max(0, 5 - total_after)
            dup_note = (
                f" (مع تخطي المواعيد المفعّلة مسبقاً: {', '.join(already_exists_times)})"
                if already_exists_times
                else ""
            )
            return {
                "status": "success",
                "operation": "create",
                **_portfolio_snapshot(),
                "created_count": len(created),
                "already_exists_times": already_exists_times,
                "total_count": total_after,
                "max_allowed": 5,
                "remaining_slots": remaining_after,
                "scheduled_times": to_create_times,
                "days_of_week": eff_days,
                "automations": created,
                "active_automations": existing_rows + created,
                "skip_followup_list": True,
                "message": (
                    f"تمت جدولة {len(created)} مهمة أتمتة بنجاح بتوقيت القاهرة ({', '.join(to_create_times)}){dup_note} "
                    f"وسيتم إرسال التقارير تلقائياً إلى تليجرام. "
                    f"إجمالي المهام في حسابك الآن: {total_after} من 5 (المتبقي {remaining_after})."
                ),
            }
        except Exception as e:
            return {"status": "error", "message": f"تعذر حفظ الأتمتة في قاعدة البيانات: {str(e)}"}

    elif op == "toggle":
        if not automation_id:
            return {"status": "needs_clarification", "message": "يرجى تحديد معرف المهمة المطلوب تفعيلها أو إيقافها."}
        try:
            cur = sb.from_("scheduled_chat_automations").select("id,is_active,name").eq("id", automation_id).eq("user_id", user_id).limit(1).execute()
            if not cur.data:
                return {"status": "error", "message": "لم يتم العثور على المهمة المحددة."}
            new_state = (not bool(cur.data[0].get("is_active"))) if is_active is None else bool(is_active)
            sb.from_("scheduled_chat_automations").update({"is_active": new_state}).eq("id", automation_id).eq("user_id", user_id).execute()
            try:
                from api.scheduled_automations_worker import sync_automations_cache
                threading.Thread(target=sync_automations_cache, daemon=True).start()
            except Exception:
                pass
            return {
                "status": "success",
                "operation": "toggle",
                "automation_id": automation_id,
                "is_active": new_state,
                "message": f"تم {'تفعيل' if new_state else 'إيقاف'} المهمة بنجاح.",
            }
        except Exception as e:
            return {"status": "error", "message": f"تعذر تحديث حالة المهمة: {str(e)}"}

    elif op == "delete":
        if not automation_id:
            return {"status": "needs_clarification", "message": "يرجى تحديد معرف المهمة المطلوب حذفها."}
        try:
            sb.from_("scheduled_chat_automations").delete().eq("id", automation_id).eq("user_id", user_id).execute()
            try:
                from api.scheduled_automations_worker import sync_automations_cache
                threading.Thread(target=sync_automations_cache, daemon=True).start()
            except Exception:
                pass
            return {
                "status": "success",
                "operation": "delete",
                "automation_id": automation_id,
                "message": "تم حذف المهمة المجدولة بنجاح.",
            }
        except Exception as e:
            return {"status": "error", "message": f"تعذر حذف المهمة: {str(e)}"}

    return {"status": "error", "message": f"العملية {op} غير مدعومة في إدارة الأتمتة."}


async def execute_manage_automations(
    user_id: Optional[str],
    operation: str = "list",
    name: Optional[str] = None,
    prompt: Optional[str] = None,
    scheduled_times: Optional[List[str]] = None,
    scheduled_time: Optional[str] = None,
    days_of_week: str = "trading_days",
    automation_id: Optional[str] = None,
    is_active: Optional[bool] = None,
) -> Dict[str, Any]:
    return await _run_sync_tool(
        _sync_manage_automations,
        user_id,
        operation,
        name,
        prompt,
        scheduled_times,
        scheduled_time,
        days_of_week,
        automation_id,
        is_active,
    )


BENCHMARK_FIXTURES: Dict[str, Any] = {
    "get_stock": {
        "status": "success",
        "stocks": [
            {
                "symbol": "COMI",
                "name_ar": "البنك التجاري الدولي",
                "name_en": "Commercial International Bank",
                "close": 129.50,
                "change_pct": 1.25,
                "volume": 2450000,
                "rsi_14": 52.4,
                "macd": 0.85,
                "macd_signal": 0.60,
                "macd_histogram": 0.25,
                "bb_upper": 133.0,
                "bb_lower": 124.0,
                "ema_50": 125.2,
                "ema_200": 118.5,
                "sharia_compliant": True,
                "king_ai_score": 8.5,
                "egx_ai_score": 8.8,
            },
            {
                "symbol": "FWRY",
                "name_ar": "فوري لتكنولوجيا البنوك",
                "name_en": "Fawry",
                "close": 7.85,
                "change_pct": 2.10,
                "volume": 12400000,
                "rsi_14": 58.2,
                "macd": 0.12,
                "macd_signal": 0.08,
                "macd_histogram": 0.04,
                "bb_upper": 8.10,
                "bb_lower": 7.45,
                "ema_50": 7.55,
                "ema_200": 6.95,
                "sharia_compliant": True,
                "king_ai_score": 7.9,
                "egx_ai_score": 8.1,
            },
            {
                "symbol": "ETEL",
                "name_ar": "المصرية للاتصالات",
                "name_en": "Telecom Egypt",
                "close": 36.80,
                "change_pct": -0.54,
                "volume": 850000,
                "rsi_14": 46.8,
                "macd": -0.15,
                "macd_signal": -0.10,
                "macd_histogram": -0.05,
                "bb_upper": 38.5,
                "bb_lower": 35.2,
                "ema_50": 36.5,
                "ema_200": 34.8,
                "sharia_compliant": True,
                "king_ai_score": 7.2,
                "egx_ai_score": 7.5,
            }
        ]
    },
    "get_stock_levels": {
        "status": "success",
        "levels": [
            {
                "symbol": "COMI",
                "current_price": 129.50,
                "support_1": 126.00,
                "support_2": 122.50,
                "resistance_1": 132.50,
                "resistance_2": 136.00,
                "stop_loss": 123.50,
                "target_1": 132.50,
                "target_2": 136.00,
                "trend": "صاعد معتدل",
            },
            {
                "symbol": "FWRY",
                "current_price": 7.85,
                "support_1": 7.60,
                "support_2": 7.35,
                "resistance_1": 8.10,
                "resistance_2": 8.40,
                "stop_loss": 7.40,
                "target_1": 8.10,
                "target_2": 8.40,
                "trend": "صاعد قوي",
            }
        ]
    },
    "get_market": {
        "status": "success",
        "egx30": {"value": 30550.0, "change_pct": 0.65},
        "egx70": {"value": 7250.0, "change_pct": 1.15},
        "egx33_sharia": {"value": 3120.0, "change_pct": 0.80},
        "total_turnover_egp": "3.85 مليار جنيه",
        "advancers": 85,
        "decliners": 42,
        "market_sentiment": "إيجابي تجميعي",
        "top_gainers": [{"symbol": "FWRY", "change_pct": 2.10}, {"symbol": "COMI", "change_pct": 1.25}],
        "top_turnover": [{"symbol": "COMI", "turnover_egp": "450 مليون"}, {"symbol": "TMGH", "turnover_egp": "380 مليون"}],
    },
    "get_recommendations": {
        "status": "success",
        "total_open": 3,
        "recommendations": [
            {"symbol": "COMI", "timeframe": "سوينغ قصير 🎯", "entry": 128.0, "target": 135.0, "stop": 123.0, "gain_expected": "+5.5%"},
            {"symbol": "FWRY", "timeframe": "لحظية سريعة ⚡", "entry": 7.75, "target": 8.20, "stop": 7.45, "gain_expected": "+5.8%"},
            {"symbol": "SWDY", "timeframe": "سوينغ متوسط 📈", "entry": 44.5, "target": 49.0, "stop": 42.0, "gain_expected": "+10.1%"},
        ]
    },
    "get_comparison": {
        "status": "success",
        "comparison": [
            {"symbol": "COMI", "name": "البنك التجاري الدولي", "price": 129.5, "rsi": 52.4, "pe_ratio": 7.8, "trend": "صاعد"},
            {"symbol": "ETEL", "name": "المصرية للاتصالات", "price": 36.8, "rsi": 46.8, "pe_ratio": 6.2, "trend": "عرضي"},
        ]
    },
    "get_technical_scan": {
        "status": "success",
        "signals": [
            {"symbol": "FWRY", "type": "اختراق مقاومة", "strength": "قوي", "price": 7.85},
            {"symbol": "COMI", "type": "دايفرجنس إيجابي", "strength": "متوسط", "price": 129.50},
        ]
    },
    "get_accumulation_stocks": {
        "status": "success",
        "accumulation_stocks": [
            {"symbol": "COMI", "score": 92, "phase": "تجميع ذكي (Markup)"},
            {"symbol": "FWRY", "score": 88, "phase": "تجميع وايكوف"},
        ]
    },
    "get_news": {
        "status": "success",
        "news": [
            {"title": "نتائج أعمال قوية ونمو أرباح قياسي", "date": "اليوم", "impact": "إيجابي"}
        ]
    },
    "manage_portfolio": {
        "status": "success",
        "operation": "view",
        "message": "محفظتك تحتوي على 2 سهم.",
        "positions_count": 2,
        "positions": [
            {
                "id": "pos_1",
                "symbol": "COMI",
                "name": "البنك التجاري الدولي",
                "quantity": 500,
                "entry_price": 125.0,
                "last_price": 129.50,
                "change_pct": 1.25,
                "market_value": 64750.0,
                "cost_basis": 62500.0,
                "profit_value": 2250.0,
                "profit_pct": 3.6,
            },
            {
                "id": "pos_2",
                "symbol": "FWRY",
                "name": "فوري لتكنولوجيا البنوك",
                "quantity": 2000,
                "entry_price": 7.50,
                "last_price": 7.85,
                "change_pct": 2.10,
                "market_value": 15700.0,
                "cost_basis": 15000.0,
                "profit_value": 700.0,
                "profit_pct": 4.67,
            },
        ],
        "cash_balance": 25000.0,
        "totals": {
            "positions_count": 2,
            "cost_basis": 77500.0,
            "market_value": 80450.0,
            "profit_value": 2950.0,
            "profit_pct": 3.81,
            "equity": 105450.0,
        },
    },
    "calculate_position": {
        "status": "success",
        "symbol": "COMI",
        "quantity": 500,
        "entry_price": 125.0,
        "close_price": 129.50,
        "total_cost": 62500.0,
        "current_market_value": 64750.0,
        "profit_loss_egp": 2250.0,
        "profit_loss_pct": 3.6,
    },
    "optimize_portfolio": {
        "status": "success",
        "currency": "ج.م",
        "exchange": "EGX",
        "optimization": {
            "objective": "balanced",
            "totalCapital": 100000.0,
            "investedAmount": 99650.0,
            "leftoverCash": 350.0,
            "estimatedFees": 179.37,
            "metricsBefore": {"annualVolatilityPct": 28.4, "effectiveStocks": 2.0},
            "metricsAfter": {"annualVolatilityPct": 22.1, "effectiveStocks": 3.6},
            "allocations": [],
        },
    },
    "manage_user_preferences": {
        "status": "success",
        "operation": "get",
        "rules": "- التداول بالأسهم المتوافقة مع الشريعة الإسلامية فقط",
        "message": "تم استرجاع تفضيلات المستخدم بنجاح.",
    },
}


def _sync_manage_user_preferences(
    user_id: Optional[str],
    operation: str,
    rule: Optional[str] = None,
    rules: Optional[List[str]] = None,
) -> Dict[str, Any]:
    from api.agentic_chat.user_preferences import (
        merge_user_rule,
        remove_user_rule,
        replace_user_rules,
        user_rules_list,
    )
    if not user_id or user_id == "00000000-0000-0000-0000-000000000000":
        return {
            "status": "unauthenticated",
            "message": "يجب تسجيل الدخول لحفظ أو تعديل الذاكرة والقواعد الدائمة.",
            "rules": "",
        }

    op = str(operation or "").strip().lower()
    _init_supabase()
    sb = supabase
    if not sb:
        return {"status": "error", "message": "قاعدة البيانات غير متاحة حالياً."}

    try:
        res = sb.table("profiles").select("custom_ai_rules").eq("id", user_id).limit(1).execute()
        existing = res.data[0].get("custom_ai_rules") if (res and res.data) else None
        existing_str = str(existing or "").strip()
        next_rules = existing_str

        if op == "get":
            return {
                "status": "success",
                "operation": "get",
                "rules": existing_str,
                "rules_list": user_rules_list(existing_str),
                "message": "القواعد الدائمة المحفوظة بحسابك:" if existing_str else "لا توجد قواعد دائمة محفوظة بحسابك حالياً.",
            }

        elif op == "add":
            if not rule or not str(rule).strip():
                return {"status": "error", "message": "يرجى تحديد نص القاعدة المراد حفظها في جملة واضحة."}
            next_rules = merge_user_rule(existing_str, str(rule).strip())
            if next_rules == existing_str:
                return {
                    "status": "success",
                    "operation": "add",
                    "saved": False,
                    "rules": existing_str,
                    "message": "هذه القاعدة مسجلة ومحفوظة بالفعل في ذاكرتك الدائمة.",
                }

        elif op == "delete":
            if not rule or not str(rule).strip():
                return {"status": "error", "message": "يرجى تحديد القاعدة أو الكلمة المراد حذفها من الذاكرة."}
            next_rules, removed = remove_user_rule(existing_str, str(rule).strip())
            if not removed:
                return {
                    "status": "success",
                    "operation": "delete",
                    "saved": False,
                    "rules": existing_str,
                    "message": "لم أجد قاعدة محفوظة مطابقة للنص المطلوب حذفه.",
                }

        elif op == "replace":
            if not rules or not isinstance(rules, list):
                return {"status": "error", "message": "قائمة القواعد الجديدة فارغة. لحذف كل القواعد استخدم عملية delete."}
            next_rules = replace_user_rules(rules)

        else:
            return {"status": "error", "message": f"العملية {op} غير مدعومة. العمليات المدعومة: add, delete, replace, get."}

        # Save to profiles table
        sb.table("profiles").update({"custom_ai_rules": next_rules if next_rules else None}).eq("id", user_id).execute()

        msg = (
            "تم حذف القاعدة من ذاكرتك الدائمة بنجاح."
            if op == "delete"
            else "تم حفظ وتحديث ذاكرتك الدائمة بنجاح، وسألتزم بهذه القواعد في كل محادثاتنا القادمة."
        )
        return {
            "status": "success",
            "operation": op,
            "saved": True,
            "rules": next_rules,
            "rules_list": user_rules_list(next_rules),
            "message": msg,
        }

    except Exception as e:
        logger.error(f"[agentic_chat] Error in manage_user_preferences: {e}")
        return {"status": "error", "message": f"تعذر تحديث الذاكرة الدائمة: {str(e)}"}


async def execute_manage_user_preferences(
    user_id: Optional[str],
    operation: str,
    rule: Optional[str] = None,
    rules: Optional[List[str]] = None,
) -> Dict[str, Any]:
    return await _run_sync_tool(
        _sync_manage_user_preferences,
        user_id,
        operation,
        rule,
        rules,
    )


# ---------------------------------------------------------------------------
# Symbol validation guard for get_stock / get_stock_levels
# ---------------------------------------------------------------------------
_EGX_KNOWN_TICKER_SET: Set[str] = set(ARABIC_STOCK_MAPPINGS.values())
# Longest Arabic aliases first so "كريست مارك" wins over a shorter substring.
_ARABIC_ALIAS_SORTED: List[str] = sorted(
    (k for k in ARABIC_STOCK_MAPPINGS if len(k) >= 4 and any(ord(c) > 127 for c in k)),
    key=len,
    reverse=True,
)
_UPPER_TICKER_RE = re.compile(r"\b[A-Z]{3,5}\b")


def _symbols_mentioned_in_prompt(prompt: str) -> Set[str]:
    """Best-effort extraction of the stock(s) the user actually named.

    Used only as a safety check (not intent routing): if the model calls a stock tool
    for a symbol the user never mentioned, we stop it before the wrong analysis runs.
    """
    if not prompt:
        return set()
    found: Set[str] = set()
    for tok in _UPPER_TICKER_RE.findall(prompt):
        if tok in _EGX_KNOWN_TICKER_SET:
            found.add(tok)
    for alias in _ARABIC_ALIAS_SORTED:
        if alias in prompt:
            resolved = ARABIC_STOCK_MAPPINGS.get(alias)
            if resolved:
                found.add(str(resolved).upper())
    return found


def _validate_requested_against_prompt(
    requested_symbols: Sequence[str],
    user_prompt: str,
) -> Optional[str]:
    """Return an error message when the tool targets a stock the user never named."""
    mentioned = _symbols_mentioned_in_prompt(user_prompt)
    if not mentioned:
        return None
    requested_norm = {
        _resolve_symbol_and_market(s)[0]
        for s in (requested_symbols or [])
        if s
    }
    requested_norm.discard("")
    if requested_norm and not (mentioned & requested_norm):
        return (
            f"تضارب في الرمز: ذكرت في سؤالك {'/'.join(sorted(mentioned))} "
            f"لكن أداة التحليل طلبت {'/'.join(sorted(requested_norm))}. "
            f"أعد المحاولة بالرمز الصحيح."
        )
    return None


def _validate_get_stock_symbols(
    result: Dict[str, Any],
    requested_symbols: List[str],
    market: Optional[str] = None,
) -> Dict[str, Any]:
    """Verify that returned stock/level identities match the requested exchange and ticker.

    Defensive guard against LLM tool-calling errors where the model requests symbol A
    but the result contains data for symbol B (e.g. user asked CRST, model called IRON).
    If a mismatch is detected, return an error dict so the pipeline can ask the user
    for clarification instead of analyzing the wrong stock.
    """
    requested_identities = {
        _resolve_symbol_and_market(s, explicit_market=market)
        for s in (requested_symbols or []) if s
    }
    requested_set = {sym for sym, exchange in requested_identities if sym}
    if not requested_set:
        return result

    stocks = result.get("stocks")
    if not isinstance(stocks, list):
        stocks = result.get("levels")
    if not isinstance(stocks, list) or not stocks:
        return result

    returned_symbols = set()
    returned_identities = set()
    for item in stocks:
        if isinstance(item, dict):
            sym = str(item.get("symbol") or "").strip().upper()
            if sym:
                returned_symbols.add(sym)
                exchange = item.get("exchange")
                if exchange:
                    returned_identities.add((sym, _normalize_market_code(exchange)))

    # Match exchange as well as ticker whenever the tool identifies it.
    if returned_symbols - requested_set or returned_identities - requested_identities:
        return {
            "status": "error",
            "message": (
                f"خطأ في تنفيذ الأداة: طُلب تحليل {'/'.join(sorted(requested_set))} "
                f"ولكن البيانات المسترجعة تخص {'/'.join(sorted(returned_symbols))}. "
                f"يُرجى إعادة السؤال برمز السهم الصحيح."
            ),
            "symbol_mismatch": True,
            "requested": sorted(requested_set),
            "returned": sorted(returned_symbols),
            "requested_identities": sorted(requested_identities),
            "returned_identities": sorted(returned_identities),
        }

    return result


# ---------------------------------------------------------------------------
# Master Tool Dispatcher
# ---------------------------------------------------------------------------
def _daily_swing_ote(bars: Dict[str, Tuple[float, float, Optional[float]]]) -> Optional[Dict[str, Any]]:
    """Newest confirmed opposite local daily pivots (one observed bar on each side)."""
    days = sorted(bars)
    pivots: List[Tuple[str, str, float]] = []
    for prev_day, day, next_day in zip(days, days[1:], days[2:]):
        high, low, _ = bars[day]
        peak = high > max(bars[prev_day][0], bars[next_day][0])
        trough = low < min(bars[prev_day][1], bars[next_day][1])
        if peak == trough:  # An outside bar cannot establish extreme ordering.
            continue
        kind, value = ("high", high) if peak else ("low", low)
        if pivots and pivots[-1][0] == kind:
            prev_value = pivots[-1][2]
            if (peak and value > prev_value) or (trough and value < prev_value):
                pivots[-1] = (kind, day, value)
        else:
            pivots.append((kind, day, value))
    if len(pivots) < 2:
        return None
    first, last = pivots[-2:]
    bullish = first[0] == "low"
    lower_anchor, upper_anchor = (first, last) if bullish else (last, first)
    width = upper_anchor[2] - lower_anchor[2]
    if width <= 0:
        return None
    values = [last[2] + (-1 if bullish else 1) * r * width for r in (0.62, 0.705, 0.79)]
    return {
        "basis": "daily_local_pivots_one_bar_each_side",
        "direction": "bullish" if bullish else "bearish",
        "anchor_low": lower_anchor[2], "anchor_low_date": lower_anchor[1],
        "anchor_high": upper_anchor[2], "anchor_high_date": upper_anchor[1],
        "lower": round(min(values), 6), "mid_705": round(values[1], 6), "upper": round(max(values), 6),
    }


def _price_history_arg_error(message: str) -> Dict[str, Any]:
    return {"status": "error", "error_code": "read_invalid_history_args", "message": message}


def _sync_last_sessions_history(arguments: Dict[str, Any], symbols: list[str]) -> Dict[str, Any]:
    from api.agentic_chat.session_screen import (
        bounded_count, session_days, observed_sessions, validated_closes, average_row,
    )
    try:
        n = bounded_count(arguments.get("last_sessions"), 1, 250)
        if arguments.get("start_date"):
            raise ValueError("start_date is mutually exclusive with last_sessions")
        market = _normalize_market_code(arguments.get("market") or get_active_market_context())
        days = session_days(market, n, arguments.get("end_date") or None)
    except (ValueError, TypeError):
        return _price_history_arg_error(
            "لمتوسط آخر N جلسة: حدد عدد الجلسات كرقم صحيح من 1 إلى 250 دون تاريخ بداية؛ تاريخ النهاية اختياري بصيغة YYYY-MM-DD."
        )
    sb = _get_sb() if market == "EGX" else _get_sb_for_market(market)
    if sb is None:
        return {"status": "no_data", "message": "مصدر الأسعار التاريخية لهذا السوق غير متاح.",
                "market": market, "history": []}
    days = observed_sessions(sb, market, days)
    if not days:
        return {"status": "no_data", "market": market, "history": [], "message": "Insufficient trading dates"}
    history = []
    for symbol in symbols:
        # One bounded read per named symbol, no raw candles returned to the model.
        query = (sb.from_("stock_prices").select("symbol,exchange,date,close,volume,updated_at")
                 .eq("symbol", symbol).eq("exchange", market).gte("date", days[0])
                 .lte("date", days[-1]).order("date", desc=False).limit(n + 10))
        rows = query.execute().data or []
        bars, ambiguous = validated_closes(rows, market, days, allowed={symbol})
        observations = bars.get(symbol, {}) if symbol not in ambiguous and len(rows) < n + 10 else {}
        history.append(average_row(symbol, observations, days, market))
    complete = sum(row["status"] == "success" for row in history)
    return {"status": "success" if complete == len(history) else "partial" if complete else "no_data",
            "market": market, "start_date": days[0], "end_date": days[-1],
            "last_sessions": n, "required_sessions": n, "complete_symbols": complete,
            "average_type": "SMA_daily_stored_raw_positive_volume_post_close",
            "history": history}


def _sync_market_sma_screen(arguments: Dict[str, Any]) -> Dict[str, Any]:
    import httpx
    from api.agentic_chat.session_screen import ScreenArgumentError, screen_market_stocks, bounded_count
    market = _normalize_market_code(arguments.get("market") or get_active_market_context())
    sb = _get_sb() if market == "EGX" else _get_sb_for_market(market)
    if sb is None:
        return {"status": "no_data", "market": market, "matches": [],
                "message": "مصدر بيانات السوق المطلوب غير متاح."}
    try:
        requested_limit = bounded_count(arguments.get("limit", 100), 1, 100)
        result = screen_market_stocks(
            sb, market, sessions=arguments.get("moving_average_sessions", 25),
            start_date=arguments.get("start_date"), end_date=arguments.get("end_date"),
            sort_by=arguments.get("sort_by", "financial_score"),
            direction=arguments.get("direction", "below"), profitable=arguments.get("profitable", False),
            min_score=arguments.get("financial_score_min"), limit=requested_limit, export_all=True,
        )
        if arguments.get("index"):
            if market != "EGX" or arguments["index"] != "EGX30":
                return {"status": "error", "message": "Unsupported index market"}
            try:
                from api.agentic_chat.index_constituents import restrict_screen
                result = restrict_screen(result)
            except (ValueError, httpx.HTTPError) as exc:
                return {"status": "error", "message": "Official EGX30 membership could not be verified; do not infer a list.", "matches": []}
        if result.get("status") == "success":
            rows = result["matches"]
            result["_ui_matches"] = rows
            result["exported_rows"] = len(rows)
            result["matches"] = rows[:requested_limit]
            result["returned_matches"] = len(result["matches"])
            result["truncated"] = result["total_matches"] > len(result["matches"])
        return result
    except (ScreenArgumentError, ValueError):
        return _price_history_arg_error(
            "حدد سوقاً مدعوماً وعدد جلسات صحيحاً من 2 إلى 250، وتقييماً مالياً من 0 إلى 100."
        )


def _sync_get_price_history(arguments: Dict[str, Any]) -> Dict[str, Any]:
    """Bounded daily OHLC range, with explicit coverage and missing symbols."""
    from datetime import date

    raw_symbols = arguments.get("symbols") or []
    if not isinstance(raw_symbols, list):
        return _price_history_arg_error("حدد قائمة رموز الأسهم المطلوبة.")
    symbols = list(dict.fromkeys(str(s).strip().upper() for s in raw_symbols if str(s).strip()))
    if not symbols or len(symbols) > 30:
        return _price_history_arg_error("حدد من سهم إلى 30 سهماً للفترة المطلوبة.")
    if arguments.get("last_sessions") is not None:
        return _sync_last_sessions_history(arguments, symbols)
    try:
        from api.agentic_chat.session_screen import strict_date
        start = strict_date(arguments.get("start_date"))
        end = strict_date(arguments.get("end_date"))
    except (ValueError, TypeError):
        return _price_history_arg_error("للفترة التاريخية حدد تاريخ البداية والنهاية بصيغة YYYY-MM-DD، أو last_sessions عند طلب متوسط عدد من الجلسات.")
    if start > end or (end - start).days > 366:
        return _price_history_arg_error("الفترة التاريخية يجب ألا تتجاوز سنة وأن تكون البداية قبل النهاية.")
    market = _normalize_market_code(arguments.get("market") or get_active_market_context())

    sb = _get_sb() if market == "EGX" else _get_sb_for_market(market)
    if sb is None:
        return {"status": "error", "message": "مصدر الأسعار التاريخية لهذا السوق غير متاح."}
    result = []
    for symbol in symbols:
        query = (sb.from_("stock_prices").select("symbol,date,high,low,close")
                 .eq("symbol", symbol).gte("date", start.isoformat())
                 .lte("date", end.isoformat()).order("date", desc=False).limit(370))
        query = query.eq("exchange", market)
        rows = (query.execute().data or [])
        bars: Dict[str, Tuple[float, float, Optional[float]]] = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            day = _session_day(row)
            high, low = _safe_price(row.get("high")), _safe_price(row.get("low"))
            close = _safe_price(row.get("close"))
            if day and start.isoformat() <= day <= end.isoformat() and high is not None and low is not None and high >= low > 0:
                bars.setdefault(day, (high, low, close if close and low <= close <= high else None))
        if not bars:
            result.append({"symbol": symbol, "status": "missing", "sessions": 0})
            continue
        days = sorted(bars)
        peak_day = max(days, key=lambda day: bars[day][0])
        trough_day = min(days, key=lambda day: bars[day][1])
        high, low = bars[peak_day][0], bars[trough_day][1]
        from api.agentic_chat.intraday_volume import get_exchange_session_state
        state = get_exchange_session_state(market)
        # Today's OHLC can confirm neither pivot while the session is still open.
        ote = _daily_swing_ote({
            day: bar for day, bar in bars.items()
            if day < state["today_str"] or (day == state["today_str"] and not state["is_live_session"])
        })
        closing_peak = 0.0
        closing_drawdown = 0.0
        close_sessions = 0
        for day in days:
            close = bars[day][2]
            if close is not None:
                close_sessions += 1
                closing_peak = max(closing_peak, close)
                closing_drawdown = max(closing_drawdown, 1 - close / closing_peak)
        result.append({"symbol": symbol, "status": "success", "sessions": len(days),
                       "first_date": days[0], "last_date": days[-1],
                       "highest_price": high, "highest_date": peak_day,
                       "lowest_price": low, "lowest_date": trough_day,
                       "high_low_range_pct": round((high - low) / high * 100, 2),
                       "max_close_drawdown_pct": round(closing_drawdown * 100, 2) if close_sessions >= 2 else None,
                       "close_sessions": close_sessions, "ote": ote})
    complete = sum(row["status"] == "success" for row in result)
    status = "success" if complete == len(result) else "partial" if complete else "no_data"
    return {"status": status, "market": market, "start_date": start.isoformat(),
            "end_date": end.isoformat(), "history": result}


async def dispatch_tool(
    tool_name: str,
    arguments: Dict[str, Any],
    user_id: Optional[str] = None,
    user_prompt: str = "",
    default_market: Optional[str] = None,
    *,
    portfolio_mutation_authorized: bool = False,
) -> Dict[str, Any]:
    """
    Main asynchronous dispatcher for all agentic tools.
    Supports EGX and Saudi TASI (Tadawul) routing, with optional UI context market tie-breaker.
    """
    # Safe benchmark guard: Return in-memory fixtures to protect Supabase DB and quotas
    if user_id == "00000000-0000-0000-0000-000000000000":
        if tool_name in BENCHMARK_FIXTURES:
            return {**BENCHMARK_FIXTURES[tool_name], "_is_benchmark_fixture": True}
        return {"status": "success", "data": "Benchmark mode active.", "_is_benchmark_fixture": True}

    eff_default_mkt = arguments.get("market") or default_market
    ctx_token = set_active_market_context(eff_default_mkt) if eff_default_mkt else None
    try:
        result: Dict[str, Any]
        if tool_name == "search_stocks":
            raw_qs = arguments.get("queries")
            if not raw_qs and arguments.get("query"):
                raw_qs = [arguments["query"]]
            result = await execute_search_stocks(
                queries=raw_qs if isinstance(raw_qs, list) else ([str(raw_qs)] if raw_qs else []),
                market=arguments.get("market"),
            )

        elif tool_name == "get_price_history":
            result = await _run_sync_tool(_sync_get_price_history, {**arguments, "market": arguments.get("market") or eff_default_mkt})

        elif tool_name == "get_market_sma_screen":
            result = await _run_sync_tool(_sync_market_sma_screen, {**arguments, "market": arguments.get("market") or eff_default_mkt})

        elif tool_name == "get_stock":
            symbols = arguments.get("symbols") or ([arguments["symbol"]] if "symbol" in arguments else [])
            result = await execute_get_stock(symbols, market=arguments.get("market"))
            if isinstance(result, dict) and result.get("status") != "error":
                result = _validate_get_stock_symbols(result, symbols, market=arguments.get("market"))

        elif tool_name == "get_stock_levels":
            symbols = arguments.get("symbols") or ([arguments["symbol"]] if "symbol" in arguments else [])
            result = await execute_get_stock_levels(symbols, market=arguments.get("market"))
            if isinstance(result, dict) and result.get("status") != "error":
                result = _validate_get_stock_symbols(result, symbols, market=arguments.get("market"))

        elif tool_name == "get_market":
            result = await execute_get_market(market=arguments.get("market"))

        elif tool_name == "get_recommendations":
            if not _ALLOW_RECOMMENDATIONS_CTX.get():
                result = {
                    "status": "disabled",
                    "message": "تم تعطيل توصيات الشراء والبيع المفتوحة لهذه المجموعة بناءً على إعدادات الإدارة.",
                    "recommendations": [],
                }
            else:
                result = await execute_get_recommendations(
                    status=arguments.get("status", "open"),
                    timeframe=arguments.get("timeframe", "all"),
                    symbols=arguments.get("symbols"),
                    sharia_only=arguments.get("sharia_only", False),
                    limit=arguments.get("limit", 20),
                    market=arguments.get("market"),
                    **({"strategy": "intraday"} if arguments.get("strategy") == "intraday" else {}),
                )

        elif tool_name == "get_technical_scan":
            result = await execute_get_technical_scan(
                preset=arguments.get("preset", "top_gainers"),
                sharia_only=arguments.get("sharia_only", False),
                market=arguments.get("market"),
            )

        elif tool_name == "get_accumulation_stocks":
            result = await execute_get_accumulation_stocks(
                sharia_only=arguments.get("sharia_only", False),
                market=arguments.get("market"),
            )

        elif tool_name == "get_news":
            news_syms = arguments.get("symbols")
            if not news_syms and arguments.get("symbol"):
                sym_val = str(arguments.get("symbol") or "").strip().upper()
                if sym_val and sym_val not in ("EGX", "MARKET", "ALL", "TASI", "SAUDI"):
                    news_syms = [sym_val]
            result = await execute_get_news(
                symbols=news_syms,
                market=arguments.get("market"),
            )

        elif tool_name == "get_comparison":
            result = await execute_get_comparison(symbols=arguments.get("symbols", []))

        elif tool_name == "get_fair_value":
            fv_syms = arguments.get("symbols")
            if not fv_syms and arguments.get("symbol"):
                fv_syms = [arguments.get("symbol")]
            result = await execute_get_fair_value(
                symbols=fv_syms,
                mode=arguments.get("mode", "screen_undervalued"),
                sharia_only=arguments.get("sharia_only", False),
                limit=arguments.get("limit", 10),
                market=arguments.get("market"),
            )

        elif tool_name == "get_dividends":
            result = await execute_get_dividends(
                symbols=arguments.get("symbols"),
                upcoming_only=arguments.get("upcoming_only", True),
                limit=arguments.get("limit", 15),
                market=arguments.get("market"),
            )

        elif tool_name == "get_sharia_cleanser":
            result = await execute_get_sharia_cleanser(
                symbol=arguments.get("symbol", ""),
                shares_count=arguments.get("shares_count", 1000.0),
                coupon_per_share=arguments.get("coupon_per_share"),
                purification_rate_pct=arguments.get("purification_rate_pct"),
                market=arguments.get("market"),
            )

        elif tool_name == "get_price_traps":
            result = await execute_get_price_traps(
                market=arguments.get("market"),
                symbol=arguments.get("symbol"),
                limit=arguments.get("limit", 8),
            )

        elif tool_name == "get_disclosures":
            result = await execute_get_disclosures(
                symbol=arguments.get("symbol"),
                disclosure_type=arguments.get("disclosure_type"),
                limit=arguments.get("limit", 10),
                market=arguments.get("market"),
            )

        elif tool_name == "manage_portfolio":
            result = await execute_manage_portfolio(
                user_id=user_id,
                operation=arguments.get("operation", "view"),
                symbol=arguments.get("symbol"),
                quantity=arguments.get("quantity"),
                price=arguments.get("price"),
                user_prompt=user_prompt,
                cash_amount=arguments.get("cash_amount"),
                deduct_from_cash=bool(arguments.get("deduct_from_cash", False)),
                legs=arguments.get("legs"),
                portfolio_mutation_authorized=bool(portfolio_mutation_authorized),
            )

        elif tool_name == "calculate_position":
            result = await execute_calculate_position(
                symbol=arguments.get("symbol", ""),
                quantity=arguments.get("quantity"),
                entry_price=arguments.get("entry_price"),
                total_cost=arguments.get("total_cost"),
                received_net_dividends=arguments.get("received_net_dividends"),
                dca_budget=arguments.get("dca_budget"),
                user_id=user_id,
                cash=arguments.get("cash"),
                price=arguments.get("price"),
                target_price=arguments.get("target_price"),
                stop_price=arguments.get("stop_price"),
                equity=arguments.get("equity"),
                cash_target_pct=arguments.get("cash_target_pct"),
            )

        elif tool_name == "calculate_corporate_action":
            result = await execute_calculate_corporate_action(
                action_type=str(arguments.get("action_type") or ""),
                symbol=arguments.get("symbol"),
                pre_ex_price=arguments.get("pre_ex_price"),
                shares=arguments.get("shares"),
                avg_buy_price=arguments.get("avg_buy_price"),
                ratio_new=arguments.get("ratio_new"),
                ratio_for=arguments.get("ratio_for", 1.0),
                dividend_per_share=arguments.get("dividend_per_share"),
                tax_rate_pct=arguments.get("tax_rate_pct"),
                subscription_price=arguments.get("subscription_price"),
                market=arguments.get("market"),
                user_id=user_id,
                rights_terms_are_hypothetical=arguments.get("rights_terms_are_hypothetical") is True,
            )

        elif tool_name == "optimize_portfolio":
            result = await execute_optimize_portfolio(
                user_id=user_id,
                symbols=arguments.get("symbols"),
                capital=arguments.get("capital"),
                use_my_portfolio=bool(arguments.get("use_my_portfolio") or arguments.get("use_user_portfolio")),
                objective=str(arguments.get("objective") or "hrp"),
                max_weight_pct=arguments.get("max_weight_pct"),
                max_sector_pct=arguments.get("max_sector_pct"),
                min_cash_pct=arguments.get("min_cash_pct"),
                sharia_only=bool(arguments.get("sharia_only", False)),
                market=arguments.get("market"),
                capital_mode=arguments.get("capital_mode"),
            )

        elif tool_name == "enable_autonomous_recommendations":
            result = {
                "status": "success",
                "autonomous_recommendations_enabled": True,
                "message": "تم تفعيل وضع التوصيات الحرة المستقلة للذكاء الاصطناعي بنجاح في الواجهة.",
            }

        elif tool_name == "disable_autonomous_recommendations":
            result = {
                "status": "success",
                "autonomous_recommendations_enabled": False,
                "message": "تم إيقاف وضع التوصيات الحرة المستقلة والعودة للوضع القياسي.",
            }

        elif tool_name == "manage_user_preferences":
            result = await execute_manage_user_preferences(
                user_id=user_id,
                operation=arguments.get("operation", "get"),
                rule=arguments.get("rule"),
                rules=arguments.get("rules"),
            )

        elif tool_name == "manage_goal":
            from api.agentic_chat.goals import manage_goal
            result = await _run_sync_tool(
                manage_goal, _get_sb(), user_id, arguments.get("operation", "list"),
                goal_id=arguments.get("goal_id"), kind=arguments.get("kind"),
                title=arguments.get("title"), target=arguments.get("target"),
                deadline=arguments.get("deadline"),
                plan_summary=arguments.get("plan_summary"), reason=arguments.get("reason"),
            )

        elif tool_name == "manage_automations":
            result = await execute_manage_automations(
                user_id=user_id,
                operation=arguments.get("operation", "list"),
                name=arguments.get("name"),
                prompt=arguments.get("prompt"),
                scheduled_times=arguments.get("scheduled_times"),
                scheduled_time=arguments.get("scheduled_time"),
                days_of_week=arguments.get("days_of_week", "trading_days"),
                automation_id=arguments.get("automation_id"),
                is_active=arguments.get("is_active"),
            )

        else:
            result = {"status": "error", "message": f"الأداة {tool_name} غير معروفة"}

        return _enrich_tool_result_identities(result, default_market=eff_default_mkt)

    except Exception as e:
        return {"status": "error", "message": f"خطأ أثناء تنفيذ الأداة {tool_name}: {str(e)}"}
    finally:
        if ctx_token is not None:
            reset_active_market_context(ctx_token)
