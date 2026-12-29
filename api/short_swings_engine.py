"""
Short Swings Engine (الصفقات القصيرة ⚡ PRO)
Independent, decoupled swing trading engine for high-conviction momentum & trend-riding setups.
Features:
- 20-Day Base Breakout with Volume Surge (>= 140% of 20MA) & rising EMA50 structure.
- Strict Relative Strength Leaders in selective breadth (30%-45%) with rising breadth guard.
- Market Breadth Gate (>= 45% of liquid stocks above EMA50 & non-collapsing breadth delta).
- Causal two-tier profit lock (+5.0% -> +0.8% floor; +9.0% -> +4.0% floor, positive-close required).
- Conservative gap-down stop loss & Day-0 close stop check.
- +13.0% causal take-profit target & EMA10 Trailing Stop.
- Separate modeled historical and published-reference performance; neither proves customer execution.
"""
import os
import sys
import json
import gzip
import math
import threading
import datetime as dt
from pathlib import Path
from collections import defaultdict
from typing import Dict, List, Any, Optional
import numpy as np
import pandas as pd

project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if project_root not in sys.path:
    sys.path.insert(0, project_root)


def _rsi_from_smoothed_averages(gain, loss):
    rs = gain / loss.replace(0, np.nan)
    rsi = 100.0 - (100.0 / (1.0 + rs))
    # A one-way uptrend has zero average loss and maximum (not neutral) RSI.
    rsi = rsi.mask((gain > 0) & (loss == 0), 100.0)
    rsi = rsi.mask((gain == 0) & (loss > 0), 0.0)
    return rsi.mask((gain == 0) & (loss == 0), 50.0).fillna(50.0)

from api.recommendation_policy import (
    corporate_action_factor_matches_gap,
    corporate_action_verified_factor,
    is_corporate_action_gap,
)
from api.short_swing_published import load_published_signals as _load_published_signals
from api.trade_liquidity import (EFFECTIVE_DATE, MIN_AVERAGE_TURNOVER,
                                MIN_MEDIAN_TURNOVER, MIN_CURRENT_TURNOVER,
                                MIN_ACTIVE_SESSIONS, POLICY_VERSION,
                                assess_entry_liquidity, recent_sessions)

CACHE_PATHS = [
    Path(__file__).parent / "data" / "short_swings_cache.json",
    Path("api/data/short_swings_cache.json"),
    Path("scratch/short_swings_cache.json"),
]

SAUDI_CACHE_PATHS = [
    Path(__file__).parent / "data" / "saudi_short_swings_cache.json",
    Path("api/data/saudi_short_swings_cache.json"),
    Path("scratch/saudi_short_swings_cache.json"),
]

SAUDI_SHORT_SWINGS_CACHE_KEY = "saudi_short_swings_v1"
SAUDI_HISTORY_CACHE_PATH = Path(__file__).parent / "data_cache" / "saudi_history_cache.pkl"

# Saudi institutional calibration (empirically optimized on 736k TASI price bars 2021-2026: WR 50.5%, PF 1.25)
SAUDI_BREADTH_MIN_TURNOVER = 2_000_000.0
SAUDI_ENTRY_AVG_TURNOVER = 35_000_000.0
SAUDI_ENTRY_MEDIAN_TURNOVER = 17_500_000.0
SAUDI_ENTRY_CURRENT_TURNOVER = 8_750_000.0
SAUDI_MIN_BREADTH = 0.45
SAUDI_START_DATE = "2021-01-01"

# Causal stop, profit-lock, and take-profit parameters (validated across 2024-2026 EGX)
INITIAL_SL_PCT = 0.04
BE_TRIGGER_PCT = 0.05
BE_LOCK_PCT = 0.008
TIER2_TRIGGER_PCT = 0.09
TIER2_LOCK_PCT = 0.04
TP_TARGET_PCT = 0.13
MIN_BREADTH_DELTA5 = -0.02

# Operational data health, not strategy/entry filters. A 45-day overlap repairs
# recent archived candles; snapshots older than 90 days need a separate repair.
EGX_HISTORY_POLICY = "egx-short-history-v3-close-evidence"
EGX_HISTORY_CORRECTION_DAYS = 45
EGX_HISTORY_MAX_TAIL_DAYS = 90
EGX_HISTORY_PAGE_SIZE = 1000
EGX_MIN_SESSION_COVERAGE_RATIO = 0.75


# The price provider lags the exchange by ~15 minutes. An intraday observation is
# published with that delay disclosed plus a hard max entry so the user never chases
# a stale print. 0.5% keeps the -4% initial risk / +13% target structure intact.
PROVIDER_DATA_DELAY_SECONDS = 900
MAX_INTRADAY_ENTRY_PCT = 0.5

# Known index identifiers are not equities, even when an EGX archive includes
# positive-volume index candles. Exact aliases only; never filter by prefix.
EGX_NON_EQUITY_INDEX_SYMBOLS = frozenset({"EGX30", "EGX70", "EGX100", "EGX30CAP"})
EGX_HISTORICAL_SIMULATION_POLICY = "prior_signal_liquidity_daily_price_proxy_v2"


def _egx_equity_rows(frame):
    symbols = frame["symbol"].astype(str).str.strip().str.upper().str.split(".").str[0]
    return frame.loc[~symbols.isin(EGX_NON_EQUITY_INDEX_SYMBOLS)].copy()


def _historical_next_session(signal_date, entry_date):
    from api.egx_trading_calendar import EGX_SESSION_CLOSE, is_egx_session, next_egx_session
    try:
        signal_day = dt.date.fromisoformat(signal_date)
        if not is_egx_session(signal_day):
            return False
        at_close = dt.datetime.combine(signal_day, EGX_SESSION_CLOSE)
        return next_egx_session(at_close).isoformat() == entry_date
    except (TypeError, ValueError):
        return False

_SNAPSHOT_BOOTSTRAP_LOCK = threading.Lock()
_SNAPSHOT_BOOTSTRAPPED = False
_SAUDI_SNAPSHOT_BOOTSTRAPPED = False


def _normalize_exchange(exchange: Optional[str]) -> str:
    raw = (exchange or "EGX").strip().upper()
    if raw in ("TASI", "TADAWUL", "SA", "SAUDI"):
        return "TADAWUL"
    return raw or "EGX"


def _write_snapshot_files(result, paths=None):
    """Write shared computed data, never rebuild history from a visitor request."""
    target_paths = paths or CACHE_PATHS
    for cp in target_paths:
        try:
            cp.parent.mkdir(parents=True, exist_ok=True)
            tmp = cp.with_suffix(f".tmp.{os.getpid()}")
            with open(tmp, "w", encoding="utf-8") as stream:
                json.dump(result, stream, ensure_ascii=False)
            os.replace(tmp, cp)
            return
        except OSError:
            continue


def _restore_saved_snapshot():
    """One bounded read per process restores the durable result after HF rebuilds."""
    from api import stock_ai
    from api.daily_recovery_state import read_checkpoint
    stock_ai._init_supabase()
    row = read_checkpoint(stock_ai.supabase, "short_swings_latest")
    return (row or {}).get("payload", {}).get("swings")


def _sanitize_json_value(value: Any) -> Any:
    """Recursively convert NaN/Inf and numpy scalars to strict Postgres-safe JSON types."""
    if isinstance(value, dict):
        return {k: _sanitize_json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize_json_value(v) for v in value]
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        fval = float(value)
        return fval if math.isfinite(fval) else None
    return value


def short_swings_snapshot_version(item):
    """Session close outranks late intraday delivery retries for the same date."""
    phase_rank = {"morning": 1, "midday": 2, "close": 3}
    return (item.get("as_of") or "", phase_rank.get(item.get("phase"), 0),
            item.get("computed_at") or "")


def _persist_saved_snapshot(client, result):
    from api.daily_recovery_state import read_checkpoint, replace_checkpoint
    clean_result = _sanitize_json_value(result)
    old = read_checkpoint(client, "short_swings_latest")
    saved = ((old or {}).get("payload") or {}).get("swings") or {}
    if short_swings_snapshot_version(saved) >= short_swings_snapshot_version(clean_result):
        # Equal calculation may already carry the durable publication receipt.
        # Do not overwrite it from the pre-delivery calculation.
        return False
    if not replace_checkpoint(client, "short_swings_latest", {"swings": clean_result}, old):
        raise RuntimeError("Cannot persist shared short-swings display snapshot")
    return True


def _get_saudi_supabase_client():
    """Initialize SAUDI_SUPABASE client safely if configured."""
    try:
        from dotenv import load_dotenv
        load_dotenv()
        load_dotenv(Path(__file__).parent / ".env")
    except Exception:
        pass
    url = (os.getenv("SAUDI_SUPABASE_URL") or os.getenv("NEXT_PUBLIC_SAUDI_SUPABASE_URL") or "").strip()
    key = (
        os.getenv("SAUDI_SUPABASE_SERVICE_ROLE_KEY")
        or os.getenv("SAUDI_SUPABASE_ANON_KEY")
        or os.getenv("NEXT_PUBLIC_SAUDI_SUPABASE_ANON_KEY")
        or ""
    ).strip()
    if not url or not key:
        return None
    from supabase import create_client
    return create_client(url, key)


def _restore_saudi_snapshot():
    """Read durable Saudi short swings payload from SAUDI_SUPABASE.market_cache."""
    sb = _get_saudi_supabase_client()
    if not sb:
        return None
    try:
        res = (
            sb.table("market_cache")
            .select("payload")
            .eq("cache_key", SAUDI_SHORT_SWINGS_CACHE_KEY)
            .eq("country", "Saudi Arabia")
            .limit(1)
            .execute()
        )
        rows = res.data or []
        if rows and isinstance(rows[0].get("payload"), dict):
            return rows[0]["payload"]
    except Exception as exc:
        print(f"[SHORT_SWINGS] Saudi snapshot restore failed: {type(exc).__name__}")
    return None


def _persist_saudi_snapshot(result: Dict[str, Any]) -> None:
    """Persist Saudi short swings payload into SAUDI_SUPABASE.market_cache."""
    sb = _get_saudi_supabase_client()
    if not sb:
        return
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    sb.table("market_cache").upsert(
        {
            "cache_key": SAUDI_SHORT_SWINGS_CACHE_KEY,
            "country": "Saudi Arabia",
            "payload": result,
            "computed_at": now_iso,
        },
        on_conflict="cache_key,country",
    ).execute()

EXIT_REASON_LABELS = {
    "take_profit": "تحقيق المستهدف وجني الأرباح (+13%)",
    "ema10_break": "كسر متوسط EMA10 (حماية أرباح)",
    "ema20_break": "كسر متوسط EMA20 (حماية أرباح)",
    "stop_be": "وقف حماية الأرباح والتعادل",
    "stop_loss": "وقف الخسارة الأولي (-4%)",
    "max_time": "انتهاء المدة الزمنية القصوى (20 جلسة)",
    "delisted_or_halted": "إغلاق لانتهاء المدة / توقف التداول"
}

def _price_date(value):
    """Use one session-date type for archive Timestamps and REST ISO strings."""
    if value is None or isinstance(value, (int, float, bool)):
        return None
    parsed = pd.to_datetime(value, errors="coerce")
    return None if pd.isna(parsed) else parsed.strftime("%Y-%m-%d")

class ShortHistoryUnavailable(RuntimeError):
    """A missing/partial history cannot be called a completed no-signal scan."""


def _load_verified_egx_tail(client, archive_date, session_date, page_size=EGX_HISTORY_PAGE_SIZE):
    """Read the bounded live correction window with explicit stable key order.

    PostgreSQL/PostgREST does not guarantee an order across LIMIT/OFFSET reads.
    A stable total key order and unique row/count checks prevent duplicate pages
    from silently creating holes in rolling features.
    """
    today = dt.date.fromisoformat(session_date)
    archive_end = dt.date.fromisoformat(archive_date)
    if archive_end > today or (today - archive_end).days > EGX_HISTORY_MAX_TAIL_DAYS:
        raise ShortHistoryUnavailable("archive_outside_verified_tail")
    start = min(archive_end, today - dt.timedelta(days=EGX_HISTORY_CORRECTION_DAYS)).isoformat()
    rows = []
    expected = None
    previous_day = None
    seen = set()
    offset = 0
    fields = "symbol,exchange,date,open,high,low,close,volume,updated_at"
    while expected is None or offset < expected:
        q = client.table("stock_prices")
        q = q.select(fields, count="exact") if offset == 0 else q.select(fields)
        response = (q.eq("exchange", "EGX").gte("date", start).lte("date", session_date)
                    .order("date", desc=False).order("symbol", desc=False)
                    .range(offset, offset + page_size - 1).execute())
        page = response.data or []
        if expected is None:
            expected = getattr(response, "count", None)
            if type(expected) is not int or expected <= 0:
                raise ShortHistoryUnavailable("missing_live_tail_count")
            # An unexpectedly large result is never an unbounded daily scan.
            if expected > EGX_HISTORY_MAX_TAIL_DAYS * 1000:
                raise ShortHistoryUnavailable("live_tail_count_out_of_bounds")
        if not page or len(page) != min(page_size, expected - offset):
            raise ShortHistoryUnavailable("incomplete_live_tail_page")
        for row in page:
            symbol, day = str(row.get("symbol") or ""), _price_date(row.get("date"))
            key = (day or "", symbol)
            if (not symbol or not day or row.get("exchange") != "EGX" or
                    not start <= day <= session_date or key in seen or (previous_day is not None and day < previous_day)):
                raise ShortHistoryUnavailable("duplicate_or_unordered_live_tail")
            previous_day = day
            seen.add(key)
            try:
                o, h, l, c, v = (float(row[k]) for k in ("open","high","low","close","volume"))
            except (TypeError, ValueError, KeyError, OverflowError):
                raise ShortHistoryUnavailable("invalid_live_tail_quote")
            if not all(math.isfinite(x) for x in (o, h, l, c, v)) or not 0 < l <= min(o, c) <= max(o, c) <= h or v < 0:
                raise ShortHistoryUnavailable("invalid_live_tail_quote")
            rows.append({**row, "date": day, "open": o, "high": h, "low": l, "close": c, "volume": v})
        offset += len(page)
    # Recheck count after reading all pages: a concurrent insert/delete means
    # offset-based pages aren't a verified snapshot and must be retried.
    verification = (client.table("stock_prices").select("symbol", count="exact")
                    .eq("exchange", "EGX").gte("date", start).lte("date", session_date)
                    .limit(1).execute())
    if getattr(verification, "count", None) != expected or len(rows) != expected:
        raise ShortHistoryUnavailable("live_tail_count_changed")
    return pd.DataFrame(rows), {"policy": EGX_HISTORY_POLICY, "status": "verified",
                               "tail_start": start, "tail_end": session_date,
                               "expected_rows": expected, "unique_rows": len(rows)}


def egx_close_evidence_fingerprint(evidence):
    """Deterministic comparison of exact readback identities, not row counts."""
    import hashlib
    normalized = sorted((str(symbol), str(stamp)) for symbol, stamp in (evidence or {}).items())
    return hashlib.sha256(json.dumps(normalized, separators=(",", ":")).encode("utf-8")).hexdigest()


def _verify_egx_final_session(live_frame, session_date, verified_quotes):
    """Keep only current-session rows matching certified exact readbacks."""
    from api.recommendation_freshness import close_quote_health
    if not verified_quotes or live_frame.empty:
        raise ShortHistoryUnavailable("missing_verified_close_evidence")
    current = live_frame[live_frame["date"] == session_date]
    valid_indices = []
    unresolved = {}
    for idx, row in current.iterrows():
        symbol = row["symbol"]
        health = close_quote_health(row.to_dict(), symbol, session_date, verified_quotes)
        if health == "verified":
            valid_indices.append(idx)
        else:
            unresolved[symbol] = health
    for symbol in set(verified_quotes) - set(current["symbol"]):
        unresolved[symbol] = "verified_close_row_missing"
    if not valid_indices:
        raise ShortHistoryUnavailable("no_verified_current_close_rows")
    filtered = pd.concat([live_frame[live_frame["date"] != session_date], current.loc[valid_indices]], ignore_index=True)
    certified_versions = {row["symbol"]: row["updated_at"] for _, row in current.loc[valid_indices].iterrows()}
    return filtered, {"close_evidence": "exact_verified_row_versions",
                      "close_certified_fingerprint": egx_close_evidence_fingerprint(certified_versions),
                      "close_input_evidence_fingerprint": egx_close_evidence_fingerprint(verified_quotes),
                      "close_verified_symbols": len(valid_indices),
                      "close_unresolved_symbols": dict(sorted(unresolved.items()))}


def _verify_egx_session_coverage(frame, live_frame, session_date):
    """Check calendar coverage and detect a suspiciously truncated session.

    Missing individual nontrading symbols are legitimate; a missing session or
    broad collapse in available rows is a technical failure, not illiquidity.
    """
    from api.egx_trading_calendar import is_egx_session
    current = dt.date.fromisoformat(session_date)
    if not is_egx_session(current):
        raise ShortHistoryUnavailable("not_an_egx_session")
    sessions = recent_sessions(session_date)
    counts = frame.groupby("date")["symbol"].nunique().to_dict()
    observed = live_frame.groupby("date")["symbol"].nunique().to_dict()
    if any(not counts.get(day) for day in sessions):
        raise ShortHistoryUnavailable("missing_calendar_session")
    typical = float(np.median([counts[day] for day in sessions[1:]]))
    if typical <= 0 or any(counts[day] < typical * EGX_MIN_SESSION_COVERAGE_RATIO for day in sessions):
        raise ShortHistoryUnavailable("incomplete_calendar_session_coverage")
    if observed.get(session_date, 0) < typical * EGX_MIN_SESSION_COVERAGE_RATIO:
        raise ShortHistoryUnavailable("incomplete_current_live_session")
    return {"calendar_sessions": len(sessions), "current_live_symbols": int(observed[session_date]),
            "median_prior_session_symbols": typical}


def _egx_unavailable(reason, session_date, phase):
    # Keep the last verified display snapshot intact: do not write this result
    # to shared caches, and do not generate a false completed no-signal status.
    print(f"[SHORT_SWINGS] EGX data unavailable: {reason}")
    return {"status": "unavailable", "as_of": session_date, "phase": phase,
            "session_complete": False, "reason": reason,
            "data_health": {"policy": EGX_HISTORY_POLICY, "status": "unavailable", "reason": reason},
            "active_trades": [], "closed_trades": []}



def compute_kpis_from_trades(trades: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Compute performance KPIs dynamically from the actual list of closed trades."""
    if not trades:
        return {
            "profit_factor": None,
            "win_rate_pct": 0.0,
            "total_return_pct": 0.0,
            "max_drawdown_pct": 0.0,
            "avg_holding_days": 0.0,
            "avg_win_pct": 0.0,
            "avg_loss_pct": 0.0,
            "top_win_pct": 0.0,
            "monthly_trades_avg": 0.0,
            "total_trades": 0,
            "wins_count": 0,
            "losses_count": 0,
        }

    def _date_key(value: Any) -> str:
        if value is None:
            return ""
        parsed = pd.to_datetime(value, errors="coerce")
        return "" if pd.isna(parsed) else parsed.strftime("%Y-%m-%d")

    # The engine publishes closed trades newest-first for the UI.  Performance
    # metrics must still be calculated chronologically or drawdown/compounding
    # changes when the API sort order changes.
    ordered_trades = sorted(trades, key=lambda t: _date_key(t.get("exit_date")))
    returns = [float(t.get("return_pct", 0.0)) for t in ordered_trades]
    sessions = [float(t.get("sessions") or t.get("holding_days") or 1) for t in ordered_trades]
    wins = [r for r in returns if r > 0]
    losses = [r for r in returns if r < 0]

    win_rate = (len(wins) / len(returns)) * 100.0 if returns else 0.0
    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))

    if gross_loss > 0:
        pf = round(gross_profit / gross_loss, 2)
    else:
        pf = None

    avg_win = round(float(np.mean(wins)), 2) if wins else 0.0
    avg_loss = round(float(np.mean(losses)), 2) if losses else 0.0
    top_win = round(float(max(wins)), 2) if wins else 0.0
    avg_holding = round(float(np.mean(sessions)), 1) if sessions else 0.0

    # Equity curve calculation assuming equal risk allocation (1/15th max simultaneous slots)
    trade_returns = np.array(returns) / 100.0
    equity_curve = np.cumprod(1.0 + (trade_returns / 15.0))
    total_return = round(float((equity_curve[-1] - 1.0) * 100.0), 1) if len(equity_curve) else 0.0

    # Include the initial cash level as a peak.  Without it, a first losing
    # trade incorrectly reports 0% drawdown.
    curve_with_initial = np.concatenate(([1.0], equity_curve))
    peak = np.maximum.accumulate(curve_with_initial)
    drawdowns = (curve_with_initial - peak) / peak
    max_dd = round(float(abs(np.min(drawdowns)) * 100.0), 1) if len(drawdowns) else 0.0

    # Monthly trades calculation
    exit_dates = [_date_key(t.get("exit_date")) for t in ordered_trades if t.get("exit_date")]
    if exit_dates:
        try:
            min_d = dt.date.fromisoformat(min(exit_dates))
            max_d = dt.date.fromisoformat(max(exit_dates))
            months_count = max(1, (max_d.year - min_d.year) * 12 + (max_d.month - min_d.month) + 1)
            monthly_avg = round(len(trades) / months_count, 1)
        except Exception:
            monthly_avg = round(len(trades) / 12.0, 1)
    else:
        monthly_avg = 0.0

    return {
        "profit_factor": pf,
        "win_rate_pct": round(win_rate, 1),
        "total_return_pct": total_return,
        "max_drawdown_pct": max_dd,
        "avg_holding_days": avg_holding,
        "avg_win_pct": avg_win,
        "avg_loss_pct": avg_loss,
        "top_win_pct": top_win,
        "monthly_trades_avg": monthly_avg,
        "total_trades": len(trades),
        "wins_count": len(wins),
        "losses_count": len(losses),
    }

def _resolve_archive_path() -> Optional[Path]:
    """Dynamically locate the latest valid EGX stock prices snapshot across environments."""
    hf_cache_dir = Path.home() / ".cache" / "huggingface" / "hub" / "datasets--weeasdwee--egx-historical-prices" / "snapshots"
    if hf_cache_dir.exists():
        egx_files = sorted(hf_cache_dir.glob("*/prices/EGX/stock_prices.json.gz"), key=lambda p: p.stat().st_mtime, reverse=True)
        if egx_files:
            return egx_files[0]
    
    project_candidates = [
        Path("api/data/stock_prices.json.gz"),
        Path("data/stock_prices.json.gz"),
        Path(__file__).parent / "data" / "stock_prices.json.gz",
    ]
    for p in project_candidates:
        if p.exists():
            return p
    return None

_METADATA_CACHE: Optional[Dict[str, Dict[str, Any]]] = None
_SAUDI_METADATA_CACHE: Optional[Dict[str, Dict[str, Any]]] = None


def _load_saudi_stock_metadata() -> Dict[str, Dict[str, Any]]:
    """Load Saudi Tadawul Arabic names & sectors from aliases + SAUDI_SUPABASE.stocks."""
    global _SAUDI_METADATA_CACHE
    if _SAUDI_METADATA_CACHE is not None:
        return _SAUDI_METADATA_CACHE

    meta_map: Dict[str, Dict[str, Any]] = {}
    try:
        from api.saudi_stock_aliases import SAUDI_STOCK_NAMES_AR
        for sym, name_ar in (SAUDI_STOCK_NAMES_AR or {}).items():
            ticker = str(sym).upper().split(".")[0]
            if ticker:
                meta_map[ticker] = {
                    "name_ar": name_ar or ticker,
                    "name_en": ticker,
                    "sector": "عام",
                    "logo": "",
                }
    except Exception as exc:
        print(f"[SHORT_SWINGS] Warning loading Saudi aliases: {exc}")

    try:
        sb = _get_saudi_supabase_client()
        if sb:
            res = (
                sb.table("stocks")
                .select("symbol,name,name_ar,sector")
                .eq("exchange", "TADAWUL")
                .limit(500)
                .execute()
            )
            for row in res.data or []:
                ticker = str(row.get("symbol") or "").upper().split(".")[0]
                if not ticker:
                    continue
                entry = meta_map.get(ticker, {"name_ar": ticker, "name_en": ticker, "sector": "عام", "logo": ""})
                if row.get("name_ar"):
                    entry["name_ar"] = row["name_ar"]
                elif row.get("name") and entry["name_ar"] == ticker:
                    entry["name_ar"] = row["name"]
                if row.get("name"):
                    entry["name_en"] = row["name"]
                if row.get("sector"):
                    entry["sector"] = row["sector"]
                meta_map[ticker] = entry
    except Exception as exc:
        print(f"[SHORT_SWINGS] Warning enriching Saudi metadata from SAUDI_SUPABASE: {exc}")

    _SAUDI_METADATA_CACHE = meta_map
    return meta_map


def _load_saudi_price_dataframe(start_date: str = SAUDI_START_DATE) -> pd.DataFrame:
    """Load Saudi TADAWUL historical OHLCV from local pickle cache + live tail from SAUDI_SUPABASE."""
    import pickle
    from concurrent.futures import ThreadPoolExecutor

    frames: List[pd.DataFrame] = []
    max_cached_date: Optional[str] = None
    candidates = [
        SAUDI_HISTORY_CACHE_PATH,
        Path("api/data_cache/saudi_history_cache.pkl"),
    ]
    for p in candidates:
        if p.exists():
            try:
                with open(p, "rb") as fp:
                    payload = pickle.load(fp)
                bars_map = payload.get("bars_by_symbol") or {}
                for sym, bdf in bars_map.items():
                    if bdf is None or bdf.empty:
                        continue
                    idx_dates = pd.to_datetime(bdf.index, errors="coerce").strftime("%Y-%m-%d")
                    part = pd.DataFrame({
                        "symbol": str(sym).upper().split(".")[0],
                        "exchange": "TADAWUL",
                        "date": idx_dates,
                        "open": pd.to_numeric(bdf["Open"], errors="coerce").values,
                        "high": pd.to_numeric(bdf["High"], errors="coerce").values,
                        "low": pd.to_numeric(bdf["Low"], errors="coerce").values,
                        "close": pd.to_numeric(bdf["Close"], errors="coerce").values,
                        "volume": pd.to_numeric(bdf["Volume"], errors="coerce").values,
                    })
                    part = part[part["date"] >= start_date]
                    if not part.empty:
                        frames.append(part)
                if frames:
                    max_cached_date = str(payload.get("max_price_date") or "")[:10] or None
                break
            except Exception as exc:
                print(f"[SHORT_SWINGS] Saudi pickle load warning ({p}): {exc}")

    df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    sb = _get_saudi_supabase_client()
    if df.empty and sb is not None:
        try:
            from api.saudi_storage_history import load_storage_exchange_df
            st_df = load_storage_exchange_df(sb, "TADAWUL")
            if st_df is not None and not st_df.empty and st_df["symbol"].nunique() >= 200:
                st_df = st_df[st_df["date"] >= start_date].copy()
                if not st_df.empty and st_df["symbol"].nunique() >= 200:
                    df = st_df
                    max_st_d = str(df["date"].max())[:10]
                    max_cached_date = (pd.Timestamp(max_st_d) - pd.Timedelta(days=14)).strftime("%Y-%m-%d")
        except Exception as st_err:
            print(f"[SHORT_SWINGS] Saudi Storage fallback warning: {st_err}")

    if sb:
        try:
            tail_start = max_cached_date or start_date
            if max_cached_date:
                # Only fetch incremental tail rows newer/equal to max_cached_date
                all_tail: List[Dict[str, Any]] = []
                page = 0
                page_size = 1000
                while True:
                    res = (
                        sb.table("stock_prices")
                        .select("symbol,exchange,date,open,high,low,close,volume")
                        .eq("exchange", "TADAWUL")
                        .gte("date", tail_start)
                        .range(page * page_size, (page + 1) * page_size - 1)
                        .execute()
                    )
                    rows = res.data or []
                    all_tail.extend(rows)
                    if len(rows) < page_size:
                        break
                    page += 1
                if all_tail:
                    df_tail = pd.DataFrame(all_tail)
                    df = pd.concat([df, df_tail], ignore_index=True) if not df.empty else df_tail
                    df = df.drop_duplicates(subset=["symbol", "date"], keep="last").reset_index(drop=True)
            else:
                # Parallel per-symbol fetch when local pickle cache is absent
                stocks_res = (
                    sb.table("stocks")
                    .select("symbol")
                    .eq("exchange", "TADAWUL")
                    .eq("is_active", True)
                    .limit(500)
                    .execute()
                )
                syms = sorted({
                    str(r.get("symbol") or "").strip()
                    for r in (stocks_res.data or [])
                    if str(r.get("symbol") or "").strip()
                })

                def _fetch_sym(sym: str) -> List[Dict[str, Any]]:
                    out: List[Dict[str, Any]] = []
                    pg = 0
                    while True:
                        r = (
                            sb.table("stock_prices")
                            .select("symbol,exchange,date,open,high,low,close,volume")
                            .eq("exchange", "TADAWUL")
                            .eq("symbol", sym)
                            .gte("date", start_date)
                            .order("date", desc=False)
                            .range(pg * 1000, (pg + 1) * 1000 - 1)
                            .execute()
                        )
                        chunk = r.data or []
                        out.extend(chunk)
                        if len(chunk) < 1000:
                            break
                        pg += 1
                    return out

                sym_rows: List[Dict[str, Any]] = []
                with ThreadPoolExecutor(max_workers=8) as pool:
                    for chunk in pool.map(_fetch_sym, syms):
                        sym_rows.extend(chunk)
                if sym_rows:
                    df = pd.DataFrame(sym_rows)
        except Exception as exc:
            print(f"[SHORT_SWINGS] Saudi Supabase price fetch warning: {exc}")

    return df


def load_stock_metadata(exchange: str = "EGX") -> Dict[str, Dict[str, Any]]:
    """Loads ticker names and sector metadata supporting case-insensitive schemas."""
    if _normalize_exchange(exchange) == "TADAWUL":
        return _load_saudi_stock_metadata()

    global _METADATA_CACHE
    if _METADATA_CACHE is not None:
        return _METADATA_CACHE

    meta_map: Dict[str, Dict[str, Any]] = {}
    
    # 1. Load from local symbol registries
    sym_dir = Path("symbols_data")
    if not sym_dir.exists():
        sym_dir = Path(__file__).parent / "symbols_data"
    if sym_dir.exists():
        for f in sym_dir.glob("Egypt_all_symbols_*.json"):
            try:
                with open(f, "r", encoding="utf-8") as fp:
                    data = json.load(fp)
                    for item in data:
                        raw_sym = item.get("Symbol") or item.get("symbol") or ""
                        ticker = raw_sym.upper().split(".")[0]
                        if ticker:
                            name_en = item.get("Name") or item.get("name") or item.get("name_en") or ticker
                            name_ar = item.get("ArabicName") or item.get("arabic_name") or item.get("NameAr") or item.get("name_ar") or name_en
                            sector = item.get("Sector") or item.get("sector") or "عام"
                            logo = item.get("Logo") or item.get("logo_url") or item.get("logo") or ""
                            meta_map[ticker] = {
                                "name_ar": name_ar,
                                "name_en": name_en,
                                "sector": sector,
                                "logo": logo
                            }
            except Exception as e:
                print(f"[SHORT_SWINGS] Warning loading metadata from {f}: {e}")

    # 2. Enrich from Supabase stocks table if available
    try:
        from api.stock_ai import _init_supabase, supabase
        _init_supabase()
        if supabase:
            res = supabase.table("stocks").select("symbol,name,name_ar").execute()
            for row in res.data or []:
                raw_sym = row.get("symbol") or ""
                ticker = raw_sym.upper().split(".")[0]
                if ticker:
                    if ticker not in meta_map:
                        meta_map[ticker] = {
                            "name_ar": row.get("name_ar") or row.get("name") or ticker,
                            "name_en": row.get("name") or ticker,
                            "sector": "عام",
                            "logo": ""
                        }
                    else:
                        if row.get("name_ar"):
                            meta_map[ticker]["name_ar"] = row["name_ar"]
                        if row.get("name"):
                            meta_map[ticker]["name_en"] = row["name"]
    except Exception as e:
        print(f"[SHORT_SWINGS] Warning enriching metadata from Supabase: {e}")

    _METADATA_CACHE = meta_map
    return meta_map

def _verified_intraday_quote(quote, now_cairo, close_minutes: int = 870):
    """Only an audited, fresh current-session observation can initiate a live entry."""
    if (not isinstance(quote, dict) or quote.get('verified') is not True
            or quote.get('market_timestamp_verified') is not True):
        return None
    if close_minutes == 870:
        from api.egx_trading_calendar import is_egx_session
        if not is_egx_session(now_cairo.date()):
            return None
    if now_cairo.weekday() in (4, 5) or not 600 <= now_cairo.hour * 60 + now_cairo.minute < close_minutes:
        return None
    try:
        observed = dt.datetime.fromisoformat(str(quote.get('observed_at') or '').replace('Z', '+00:00'))
        price, volume = float(quote.get('price') or 0), float(quote.get('volume') or 0)
        if observed.tzinfo is None or not np.isfinite(price) or not np.isfinite(volume) or price <= 0 or volume <= 0:
            return None
        observed_cairo = observed.astimezone(now_cairo.tzinfo)
        if quote.get('date') != now_cairo.date().isoformat() or observed_cairo.date() != now_cairo.date():
            return None
        age = (now_cairo - observed_cairo).total_seconds()
        if not 0 <= age <= 900:
            return None
        try:
            data_delay_seconds = int(quote.get('data_delay_seconds'))
        except (TypeError, ValueError):
            data_delay_seconds = PROVIDER_DATA_DELAY_SECONDS
        price_as_of = dt.datetime.fromisoformat(str(quote.get('price_as_of') or '').replace('Z', '+00:00'))
        if price_as_of.tzinfo is None:
            return None
        price_local = price_as_of.astimezone(now_cairo.tzinfo)
        price_min = price_local.hour * 60 + price_local.minute
        # Receipt time and bar date cannot certify the provider's last trade.
        # The disclosed delay is bounded, not a fabricated market timestamp.
        market_age = (now_cairo - price_local).total_seconds()
        if (price_local.date() != now_cairo.date() or not 600 <= price_min < close_minutes
                or not 0 <= market_age <= PROVIDER_DATA_DELAY_SECONDS + 300
                or price_as_of > observed or not 0 <= data_delay_seconds <= PROVIDER_DATA_DELAY_SECONDS + 300):
            return None
        return {'entry_price': price, 'observed_at': observed.isoformat(),
                'data_delay_seconds': data_delay_seconds,
                'price_as_of': price_as_of.isoformat(),
                'max_entry_price': round(price * (1 + MAX_INTRADAY_ENTRY_PCT / 100.0), 3)}
    except (ValueError, TypeError, OverflowError):
        return None


def _bounded_pending_candidates(candidates, published_symbols, reserved_symbols, cap=15):
    """Limit distinct names including previously persisted and claimed entries."""
    allocated = set(published_symbols or ()) | set(reserved_symbols or ())
    seen = set()
    result = []
    for row in candidates:
        symbol = row["symbol"]
        if symbol in seen:
            continue
        if symbol in allocated or len(allocated) < cap:
            allocated.add(symbol)
            seen.add(symbol)
            result.append(row)
    return result


def compute_short_swings(
    *,
    phase: str = None,
    observed_quotes=None,
    exchange: str = "EGX",
    preloaded_df: Optional[pd.DataFrame] = None,
    preloaded_meta: Optional[Dict[str, Dict[str, Any]]] = None,
    confirmed_action_dates: Optional[Dict[str, List[Any]]] = None,
    persist: bool = True,
    verified_quotes: Optional[Dict[str, str]] = None,
    reserved_entry_symbols=None,
) -> Dict[str, Any]:
    """Generates the latest active and closed short swings with dynamic performance stats."""
    from zoneinfo import ZoneInfo

    ex = _normalize_exchange(exchange)
    is_saudi = ex == "TADAWUL"
    tz_name = "Asia/Riyadh" if is_saudi else "Africa/Cairo"
    now_cairo = dt.datetime.now(ZoneInfo(tz_name))
    if phase is None:
        minutes = now_cairo.hour * 60 + now_cairo.minute
        market_close_min = (15 * 60 + 10) if is_saudi else (14 * 60 + 30)
        phase = "midday" if 10 * 60 <= minutes < market_close_min else "close"
    if phase not in {"morning", "midday", "close"}:
        raise ValueError("Invalid short-swings phase")
    session_date = now_cairo.date().isoformat()
    df = pd.DataFrame()
    cache_paths = SAUDI_CACHE_PATHS if is_saudi else CACHE_PATHS

    if preloaded_df is not None and not preloaded_df.empty:
        df = preloaded_df.copy()
    elif is_saudi:
        try:
            df = _load_saudi_price_dataframe(SAUDI_START_DATE)
        except Exception as e:
            print(f"[SHORT_SWINGS] Saudi loader failed: {e}")
    else:
        # 1. Try standard history snapshot loader from api.hf_history_cache
        try:
            from api.hf_history_cache import load_history_snapshot
            snapshot_df = load_history_snapshot("EGX")
            if snapshot_df is not None and not snapshot_df.empty:
                df = snapshot_df.copy()
        except Exception as e:
            print(f"[SHORT_SWINGS] Snapshot loader unavailable: {e}")

        # 2. Fall back to resolved archive file
        if df.empty:
            archive_path = _resolve_archive_path()
            if archive_path and archive_path.exists():
                try:
                    with gzip.open(archive_path, "rt", encoding="utf-8") as f:
                        raw = json.load(f)
                    df = pd.DataFrame(raw)
                except Exception as e:
                    print(f"[SHORT_SWINGS] Failed reading archive {archive_path}: {e}")

    # If no data is available at all, return cached result if valid or explicit unavailable state
    if df.empty:
        if not is_saudi and preloaded_df is None:
            return _egx_unavailable("archive_unavailable", session_date, phase)
        for cp in cache_paths:
            if cp.exists():
                try:
                    with open(cp, "r", encoding="utf-8") as fp:
                        cached = json.load(fp)
                        if cached and "kpis" in cached and cached.get("closed_trades"):
                            return cached
                except Exception:
                    pass
        unavailable_payload = {
            "status": "unavailable",
            "kpis": compute_kpis_from_trades([]),
            "active_trades": [],
            "closed_trades": [],
            "total_active": 0,
            "total_closed": 0,
            "as_of": dt.date.today().isoformat()
        }
        if is_saudi:
            unavailable_payload.update({"market": "TASI", "currency": "SAR"})
        return unavailable_payload

    # Normalize columns and filter valid prices for target exchange
    # HF parquet/JSON snapshots expose pandas timestamps while Supabase rows
    # usually expose ISO strings.  Normalize both sources before comparing or
    # serializing dates; otherwise the standard loader crashes on Timestamp >=
    # str when building the final closed-trade payload.
    df["date"] = df["date"].map(_price_date)
    df = df.dropna(subset=["date"])
    for col in ["open", "high", "low", "close", "volume"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["open", "high", "low", "close", "volume"])
    
    # Filter strictly for positive finite prices and valid candle geometry
    valid_mask = (
        np.isfinite(df["open"]) & np.isfinite(df["high"]) & np.isfinite(df["low"]) & np.isfinite(df["close"]) & np.isfinite(df["volume"])
        & (df["open"] > 0) & (df["high"] > 0) & (df["low"] > 0) & (df["close"] > 0) & (df["volume"] >= 0)
        & (df["high"] >= df[["open", "close", "low"]].max(axis=1))
        & (df["low"] <= df[["open", "close", "high"]].min(axis=1))
    )
    if "exchange" in df.columns:
        valid_mask = valid_mask & (df["exchange"].astype(str).str.upper() == ex)
        
    min_date = SAUDI_START_DATE if is_saudi else "2024-01-01"
    df = df[valid_mask].sort_values(["symbol", "date"]).reset_index(drop=True)
    df = df[df["date"] >= min_date].drop_duplicates(subset=["symbol", "date"], keep="last").reset_index(drop=True)

    if not is_saudi:
        df = _egx_equity_rows(df)

    # Operational EGX scans require a verified, bounded live tail. Offline
    # fixtures explicitly supply preloaded_df; Saudi remains unchanged.
    data_health = None
    supabase = None
    if not is_saudi and preloaded_df is None:
        try:
            from api import stock_ai
            stock_ai._init_supabase()
            supabase = stock_ai.supabase
            if supabase is None or df.empty:
                raise ShortHistoryUnavailable("live_source_unavailable")
            max_archive_date = str(df["date"].max())
            live, data_health = _load_verified_egx_tail(supabase, max_archive_date, session_date)
            if phase == "close":
                live, close_health = _verify_egx_final_session(live, session_date, verified_quotes)
                data_health.update(close_health)
                # Archive may contain current-day bars not present in the certified
                # subset; these must never be used in place of an exact readback.
                archive_current = set(df.loc[df["date"] == session_date, "symbol"])
                verified_current = set(live.loc[live["date"] == session_date, "symbol"])
                for symbol in archive_current - verified_current:
                    data_health["close_unresolved_symbols"].setdefault(symbol, "archive_current_without_verified_close")
                df = df[df["date"] != session_date]
            # Verify the whole supplied readback before deriving the equity-only universe.
            # This keeps the original close certificate/fingerprint contract intact.
            live = _egx_equity_rows(live)
            df = pd.concat([df, live], ignore_index=True)
            df = df.drop_duplicates(subset=["symbol", "date"], keep="last")
            df = df.sort_values(["symbol", "date"]).reset_index(drop=True)
            data_health.update(_verify_egx_session_coverage(df, live, session_date))
            print(f"[SHORT_SWINGS] Verified {data_health['unique_rows']} live rows; latest session {session_date}")
        except ShortHistoryUnavailable as error:
            return _egx_unavailable(str(error), session_date, phase)
        except Exception as error:
            return _egx_unavailable(f"live_tail_read_failed:{type(error).__name__}", session_date, phase)

    # Do not let an erroneous future candle enter the current-session replay.
    df = df[df["date"] <= session_date]
    if df.empty:
        return {"status": "unavailable", "as_of": None, "active_trades": [], "closed_trades": []}
    if preloaded_meta is not None:
        meta = preloaded_meta
    elif is_saudi:
        meta = load_stock_metadata(exchange="TADAWUL")
    else:
        meta = load_stock_metadata()  # Keep 0-arg call untouched for EGX monkeypatches
    dates = sorted(df["date"].unique())

    # Build causal features per symbol
    groups = []
    for symbol, g in df.groupby("symbol", sort=False):
        g = g.copy().reset_index(drop=True)
        c = g["close"]
        h = g["high"]
        l = g["low"]
        v = g["volume"]
        o = g["open"]

        g["ema10"] = c.ewm(span=10, adjust=False).mean()
        g["ema20"] = c.ewm(span=20, adjust=False).mean()
        g["ema50"] = c.ewm(span=50, adjust=False).mean()
        g["ema50_slope"] = g["ema50"] / g["ema50"].shift(5) - 1.0

        prev_c = c.shift(1)
        tr = pd.concat([h - l, (h - prev_c).abs(), (l - prev_c).abs()], axis=1).max(axis=1)
        g["atr14"] = tr.rolling(14).mean()
        g["atr_pct"] = g["atr14"] / c

        rsi_delta = c.diff()
        rsi_gain = rsi_delta.clip(lower=0.0).ewm(alpha=1.0 / 14.0, min_periods=14, adjust=False).mean()
        rsi_loss = (-rsi_delta.clip(upper=0.0)).ewm(alpha=1.0 / 14.0, min_periods=14, adjust=False).mean()
        g["rsi14"] = _rsi_from_smoothed_averages(rsi_gain, rsi_loss)

        g["vol_ma20"] = v.rolling(20).mean()
        g["turnover"] = (c * v).rolling(20).mean()
        g["median_turnover"] = (c * v).rolling(20).median()
        g["current_turnover"] = c * v
        g["active_days"] = v.gt(0).rolling(20).sum()
        g["high20"] = h.rolling(20).max().shift(1)
        g["ret20"] = c / c.shift(20) - 1.0

        if is_saudi:
            # Saudi: measure market breadth across active liquid TADAWUL stocks (>=2M SAR),
            # and restrict entry signals to institutional leaders (>=25M SAR avg, >=12.5M median, >=6.25M current).
            g["breadth_liquid"] = (
                (np.arange(len(g)) >= 30)
                & (g["turnover"] >= SAUDI_BREADTH_MIN_TURNOVER)
                & (g["active_days"] >= MIN_ACTIVE_SESSIONS)
            )
            g["liquid"] = (
                (np.arange(len(g)) >= 30)
                & (g["turnover"] >= SAUDI_ENTRY_AVG_TURNOVER)
                & (g["median_turnover"] >= SAUDI_ENTRY_MEDIAN_TURNOVER)
                & (g["current_turnover"] >= SAUDI_ENTRY_CURRENT_TURNOVER)
                & (g["active_days"] >= MIN_ACTIVE_SESSIONS)
            )
            g["entry_liquid"] = g["liquid"]
            g["above_ema50"] = g["breadth_liquid"] & (c > g["ema50"])
        else:
            g["liquid"] = (
                (np.arange(len(g)) >= 30)
                & (g["turnover"] >= 1_000_000)
                & (g["active_days"] >= 15)
            )
            # Preserve pre-rollout simulations and published history. New entry
            # decisions require typical and current turnover, not a single spike.
            policy_applies = g["date"].astype(str).str[:10] >= EFFECTIVE_DATE
            g["entry_liquid"] = g["liquid"] & (g["turnover"] >= MIN_AVERAGE_TURNOVER) & (
                g["median_turnover"] >= MIN_MEDIAN_TURNOVER) & (g["current_turnover"] >= MIN_CURRENT_TURNOVER) & (
                g["active_days"] >= MIN_ACTIVE_SESSIONS)
            calendar_rows = {r.date: {'date': r.date, 'close': r.close, 'volume': r.volume}
                             for r in g[['date', 'close', 'volume']].itertuples(index=False)}
            # Sparse histories must be measured over actual exchange sessions, not
            # twenty trades spread over several months. Only prospective decisions
            # use the stronger policy, so historical simulations are not rewritten.
            for index in g.index[policy_applies]:
                day = g.at[index, 'date']
                recent = [calendar_rows[d] for d in recent_sessions(day) if d in calendar_rows]
                g.at[index, 'entry_liquid'] = bool(g.at[index, 'liquid']) and assess_entry_liquidity(recent, day)['eligible']
            g.loc[policy_applies, "liquid"] = g.loc[policy_applies, "entry_liquid"]
            g["above_ema50"] = g["liquid"] & (c > g["ema50"])
            g["breadth_liquid"] = g["liquid"]
        groups.append(g)

    df = pd.concat(groups, ignore_index=True)

    # Market breadth (lagged 1 day) & 5-session breadth momentum
    breadth_raw = df[df["breadth_liquid"]].groupby("date")["above_ema50"].mean().sort_index()
    breadth_prev = breadth_raw.shift(1)
    breadth_d5 = breadth_prev - breadth_prev.shift(5)
    bmap = pd.DataFrame({
        "date": breadth_raw.index,
        "breadth": breadth_prev.values,
        "breadth_d5": breadth_d5.values,
    })
    df = df.merge(bmap, on="date", how="left")
    df["breadth"] = df["breadth"].fillna(0.5)
    df["breadth_d5"] = df["breadth_d5"].fillna(0.0)

    mkt_ok = (
        ((df["breadth"] >= SAUDI_MIN_BREADTH) & (df["breadth_d5"] >= MIN_BREADTH_DELTA5))
        if is_saudi
        else ((df["breadth"] >= 0.45) & (df["breadth_d5"] >= MIN_BREADTH_DELTA5))
    )
    trend_aligned = (
        df["liquid"]
        & (df["close"] > df["ema10"])
        & (df["ema10"] > df["ema20"])
        & (df["ema20"] > df["ema50"])
        & (df["ema50_slope"].fillna(0.0) > 0)
    )

    day_range = df["high"] - df["low"]
    close_pos = (df["close"] - df["low"]) / (day_range.replace(0, 1e-9))

    # Base Breakout
    sig_base_bo = (
        mkt_ok
        & trend_aligned
        & (df["close"] > df["high20"])
        & (df["volume"] >= df["vol_ma20"] * 1.4)
        & (df["close"] > df["open"])
        & (close_pos >= 0.70)
        & (df["ret20"] >= 0.05)
    )

    if is_saudi:
        # TADAWUL quality & anti-chasing guard: filter out erratic ATR spikes, extended runs >9% above EMA20, and parabolic RSI.
        saudi_quality = (
            (df["close"] >= 10.0)
            & (df["atr_pct"].fillna(0.0) <= 0.028)
            & (df["close"] <= df["ema20"] * 1.09)
            & (df["rsi14"].fillna(50.0) <= 74.0)
        )
        sig_base_bo = sig_base_bo & saudi_quality
        sig_power_pb = (
            mkt_ok
            & trend_aligned
            & saudi_quality
            & (df["ret20"] >= 0.08)
            & (df["low"] <= df["ema10"] * 1.01)
            & (df["close"] > df["ema10"])
            & (df["volume"] >= df["vol_ma20"] * 1.2)
            & (df["close"] > df["open"])
            & (close_pos >= 0.75)
        )
        sig_rs_leader = (
            (~mkt_ok)
            & (df["breadth"] >= 0.22)
            & (df["breadth_d5"] >= MIN_BREADTH_DELTA5)
            & trend_aligned
            & saudi_quality
            & (df["close"] >= df["high20"])
            & (df["volume"] >= df["vol_ma20"] * 1.5)
            & (df["close"] > df["open"])
            & (close_pos >= 0.70)
            & (df["ret20"] >= 0.06)
        )
        sig_defensive_pb = pd.Series(False, index=df.index)
    else:
        # EGX anti-blowoff & quality guard: avoid extreme vertical chasing (>25% above EMA20), extreme RSI, or erratic ATR spikes.
        egx_quality = (
            (df["close"] >= 1.5)
            & (df["atr_pct"].fillna(0.0) <= 0.085)
            & (df["close"] <= df["ema20"] * 1.25)
            & (df["rsi14"].fillna(50.0) <= 85.0)
        )
        sig_base_bo = sig_base_bo & egx_quality
        # Disable EGX Power Pullback & Defensive Pullback (1.29 / 0.56 PF in choppy regimes).
        sig_power_pb = pd.Series(False, index=df.index)
        # Strict Relative Strength Leader in selective breadth (30% <= breadth < bull threshold, breadth not collapsing):
        sig_rs_leader = (
            (~mkt_ok)
            & (df["breadth"] >= 0.30)
            & (df["breadth_d5"] >= MIN_BREADTH_DELTA5)
            & trend_aligned
            & egx_quality
            & (df["close"] >= df["high20"])
            & (df["volume"] >= df["vol_ma20"] * 1.5)
            & (df["close"] > df["open"])
            & (close_pos >= 0.70)
            & (df["ret20"] >= 0.08)
        )
        sig_defensive_pb = pd.Series(False, index=df.index)

    df["signal"] = sig_base_bo | sig_power_pb | sig_rs_leader | sig_defensive_pb
    df["sig_type"] = np.where(
        sig_rs_leader,
        "اختراق قمة مع قوة نسبية استثنائية (RS Leader)",
        np.where(
            sig_defensive_pb,
            "ارتداد زخم دفاعي في سوق متراجع",
            np.where(sig_base_bo, "اختراق قمة 20 جلسة مع انفجار سيولة", "ارتداد زخم من متوسط 10 أيام")
        )
    )

    next_date_map = dict(zip(dates, dates[1:]))
    market = {}
    for row in df[["symbol", "date", "open", "high", "low", "close", "volume", "turnover", "atr_pct", "ema10", "ema20", "entry_liquid"]].itertuples(index=False):
        market[(row.symbol, row.date)] = row

    sig_map = defaultdict(list)
    active_rows = df[df["signal"]][["symbol", "date", "close", "turnover", "sig_type", "ema10", "ema20"]]
    for row in active_rows.itertuples(index=False):
        nxt = next_date_map.get(row.date)
        if nxt:
            sig_map[nxt].append({
                "symbol": row.symbol,
                "signal_date": row.date,
                "date": nxt,
                "close": row.close,
                "turnover": row.turnover,
                "sig_type": row.sig_type,
                "ema10": row.ema10
            })

    # Publication is authoritative entry intent (EGX ledger; never contaminate TADAWUL).
    published_signals = [] if is_saudi else (_load_published_signals(supabase) if supabase else [])
    for published in published_signals:
        signal_date = published['signal_date']
        observed_entry = published.get('entry_kind') == 'intraday_observed' or published.get('entry_mode') == 'intraday'
        nxt = published.get('entry_date') if observed_entry else next_date_map.get(signal_date)
        if not nxt or nxt > session_date:
            continue
        if observed_entry and nxt not in dates:
            dates.append(nxt)
            dates.sort()
        symbol = published['symbol']
        prior_bar = market.get((symbol, signal_date))
        sig_map[nxt] = [s for s in sig_map[nxt] if s['symbol'] != symbol]
        sig_map[nxt].append({
            'symbol': symbol, 'signal_date': signal_date, 'date': nxt,
            'close': published['reference_close'],
            'turnover': prior_bar.turnover if prior_bar else 0,
            'sig_type': published.get('trigger_type') or 'إشارة منشورة محفوظة',
            'published': True,
            **({'entry_kind': 'intraday_observed', 'entry_price': published['entry_price'],
                'observed_at': published['observed_at']} if observed_entry else {}),
        })

    # A day's open/low predates a midday publication and cannot fill a new trade.
    sig_map[session_date] = [signal for signal in sig_map[session_date]
                             if signal.get('entry_kind') == 'intraday_observed' or signal.get('published')]
    quote_now = now_cairo
    if phase in {"morning", "midday"}:
        close_minutes = 900 if is_saudi else 870
        candidates_today = df[(df['date'] == session_date) & df['signal'] & (df['volume'] > 0)]
        quotes = dict(observed_quotes or {})
        # Daily price-sync bars normally carry no provider trade time.
        # Reuse the same single-batch verified EGX provider as the fast scanner
        # when there are candidates, instead of guessing from daily timestamps.
        if not is_saudi and persist and preloaded_df is None:
            prospective_and_held = set(candidates_today["symbol"]) | {
                p["symbol"] for p in published_signals if p.get("entry_date") == session_date
                and p.get("entry_kind") == "intraday_observed" and p.get("symbol")}
            needed = {str(sym).upper().split('.')[0] for sym in prospective_and_held
                      if not _verified_intraday_quote(quotes.get(sym) or quotes.get(str(sym).upper().split('.')[0]), now_cairo, close_minutes=close_minutes)}
            if needed:
                try:
                    from api.scanner_alerts_engine import _fetch_live_tv_market_snapshot, _valid_egx_observation
                    batch = _fetch_live_tv_market_snapshot("egypt", limit=350, quote_symbols=needed)
                    quote_now = dt.datetime.now(ZoneInfo(tz_name))
                    for sym in needed:
                        bar = batch.get(sym) or {}
                        timestamp = _valid_egx_observation(bar, quote_now)
                        if timestamp:
                            quotes[sym] = {"price": bar["close"], "volume": bar["volume"],
                                           "date": quote_now.date().isoformat(), "observed_at": quote_now.isoformat(),
                                           "price_as_of": timestamp.isoformat(), "verified": True,
                                           "market_timestamp_verified": True,
                                           "data_delay_seconds": bar.get("data_delay_seconds", PROVIDER_DATA_DELAY_SECONDS)}
                except Exception as error:
                    print(f"[SHORT_SWINGS] Verified quote fallback unavailable: {type(error).__name__}")
        observed_quotes = quotes
        for _, row in candidates_today.iterrows():
            quote = _verified_intraday_quote(quotes.get(row['symbol']) or quotes.get(row['symbol'].upper().split('.')[0]), quote_now, close_minutes=close_minutes)
            if quote and not any(s['symbol'] == row['symbol'] for s in sig_map[session_date]):
                sig_map[session_date].append({'symbol': row['symbol'], 'signal_date': session_date,
                    'date': session_date, 'close': row['close'], 'turnover': row['turnover'],
                    'sig_type': row['sig_type'], 'entry_kind': 'intraday_observed', **quote})

    def _record_closed_trade(sym: str, pos: Dict[str, Any], exit_date: str, fill_price: float, sessions_held: int, reason_code: str) -> None:
        """Append a finalized closed trade using consistent schema and localized labels."""
        ret_pct = (fill_price / pos["entry_price"] - 1) * 100
        m_info = meta.get(sym.upper().split(".")[0], {})
        closed_trades.append({
            "symbol": sym,
            "name_ar": m_info.get("name_ar", sym),
            "name_en": m_info.get("name_en", sym),
            "sector": m_info.get("sector", "عام"),
            "entry_date": pos["date"],
            "exit_date": exit_date,
            "published": bool(pos.get("published")),
            "entry_price": round(pos["entry_price"], 3),
            "exit_price": round(fill_price, 3),
            "return_pct": round(ret_pct, 2),
            "max_gain_pct": round(pos["max_gain"], 2),
            "sessions": sessions_held,
            "holding_days": sessions_held,
            "reason": reason_code,
            "exit_reason": EXIT_REASON_LABELS.get(reason_code, "إغلاق حسب الخطة"),
            "trigger_type": pos["sig_type"],
            "entry_mode": pos.get('entry_mode'), "observed_at": pos.get('observed_at'),
            **({"entry_price_basis": pos["entry_price_basis"],
                "customer_execution_verified": False,
                # A historical halted/missing bar can only leave a modeled
                # estimate, not a closed-out executable price.
                "historical_kpi_eligible": pos.get("missing_sessions", 0) == 0,
                "exit_price_basis": ("historical_missing_bar_last_price_estimate" if pos.get("missing_sessions", 0) > 0
                                     else "historical_daily_bar_exit_proxy")}
               if pos.get("historical_simulation") else
               ({"entry_price_basis": "published_signal_reference" if pos.get("published") else
                  "intraday_observation_reference", "customer_execution_verified": False}
                if not is_saudi else {}))
        })

    # Run execution simulation
    ca_client = (_get_saudi_supabase_client() if is_saudi else supabase) if preloaded_df is None else None
    if confirmed_action_dates is None and ca_client is not None:
        try:
            from api.corporate_actions_engine import load_price_adjusting_action_dates
            confirmed_action_dates_map = load_price_adjusting_action_dates(ca_client, ex)
        except Exception:
            confirmed_action_dates_map = {}
    else:
        confirmed_action_dates_map = {
            str(k).upper().split(".")[0]: list(v)
            for k, v in (confirmed_action_dates or {}).items()
        }

    _live_ca_cache: Dict[Tuple[str, str], Optional[Dict[str, Any]]] = {}

    def _confirm_ca_live_if_needed(sym_clean: str, day_str: str) -> Optional[Dict[str, Any]]:
        if not persist or ca_client is None or not sym_clean or not day_str:
            return None
        cache_key = (sym_clean, day_str)
        if cache_key in _live_ca_cache:
            return _live_ca_cache[cache_key]
        try:
            from api.corporate_actions_engine import verify_symbol_corporate_action_live
            verified = verify_symbol_corporate_action_live(ca_client, sym_clean, ex, day_str)
        except Exception:
            verified = None
        if verified and corporate_action_verified_factor(day_str, [verified]) is not None:
            _live_ca_cache[cache_key] = verified
            sym_list = confirmed_action_dates_map.setdefault(sym_clean, [])
            if verified not in sym_list:
                sym_list.append(verified)
            return verified
        _live_ca_cache[cache_key] = None
        return None

    positions = {}
    closed_trades = []
    rebased_trades = []
    unconfirmed_discontinuities = []

    for i, day in enumerate(dates):
        # 1. Update breakeven & tiered profit-lock activations scheduled from previous session
        for sym, p in positions.items():
            if p.get("basis_review_pending"):
                continue
            if p.get("pending_sl") is not None:
                p["sl_price"] = max(p["sl_price"], p["pending_sl"])
                p["pending_sl"] = None
            if p.get("be_pending_activation"):
                p["be_active"] = True
                p["sl_price"] = max(p["sl_price"], p["entry_price"] * (1 + BE_LOCK_PCT))
                p["be_pending_activation"] = False

        # 2. Check exits at Open for yesterday's pending signals
        for sym in list(positions):
            p = positions[sym]
            if p.get("basis_review_pending"):
                continue
            b = market.get((sym, day))
            age = i - p["index"]

            # If position has reached max holding limit (20 sessions), schedule/enforce exit
            if age >= 20 and not p.get("pending"):
                p["pending"] = "max_time"

            if not b or b.volume <= 0 or b.high == b.low:
                # A current row withheld for missing close evidence is not a
                # nontrading fill or a basis for modeled expiry either.
                if (not is_saudi and phase == "close" and day == session_date
                        and data_health is not None and not b):
                    continue
                # Stock is not trading today or missing bar
                p["missing_sessions"] = p.get("missing_sessions", 0) + 1
                # Actually published EGX positions are not historical simulations.
                # An exit decision is not a fill: no executable candle means
                # remain held/pending, and use the first valid future open.
                if not is_saudi and p.get("published"):
                    if not p.get("pending") and p["missing_sessions"] >= 5:
                        p["pending"] = "delisted_or_halted"
                    continue
                # Legacy simulated backtests retain their original accounting.
                # If exit was pending, or max time reached (age >= 20), or stock missing for >= 5 sessions:
                # Close the simulated trade at last recorded price.

                if p.get("pending") or age >= 20 or p["missing_sessions"] >= 5:
                    fill_price = p["last"] * (1 - 0.0015)
                    reason_code = p.get("pending") or ("max_time" if age >= 20 else "delisted_or_halted")
                    _record_closed_trade(sym, p, p.get("last_date") or day, fill_price, min(age, 20), reason_code)
                    del positions[sym]
                continue

            # Stock traded normally today
            p["missing_sessions"] = 0

            sym_clean = str(sym).upper().split(".")[0]
            action_records = confirmed_action_dates_map.get(sym_clean, ())
            verified_factor = corporate_action_verified_factor(day, action_records)
            # An immutable published observation may be on the original price
            # basis while the historical candles have already been adjusted.
            # A verified split alone does not prove which history basis is
            # correct. Do not close against incomparable entry/market prices.
            if (not is_saudi and age >= 1 and p.get("published")
                    and p.get("entry_kind") == "intraday_observed"
                    and verified_factor is not None
                    and not corporate_action_factor_matches_gap(verified_factor, p.get("last"), b.open, b.close)
                    and corporate_action_factor_matches_gap(verified_factor, p["entry_price"], b.open, b.close)
                    and corporate_action_factor_matches_gap(verified_factor, p["entry_price"], None, p.get("last"))):
                p["basis_review_pending"] = True
                p["basis_review_date"] = day
                p["basis_review_reason"] = "published_entry_history_already_adjusted"
                p["pending"] = None  # Prior bar's inferred stop was on a suspect basis.
                unconfirmed_discontinuities.append({
                    "symbol": sym, "entry_date": p["date"], "event_date": day,
                    "prior_close": p.get("last"), "close": b.close,
                    "reason": p["basis_review_reason"],
                    "documented_factor": verified_factor,
                })
                continue
            if verified_factor is not None and not corporate_action_factor_matches_gap(
                verified_factor, p.get("last"), b.open, b.close
            ):
                verified_factor = None
            is_confirmed = verified_factor is not None
            if age >= 1 and (is_confirmed or is_corporate_action_gap(p.get("last"), b.open, b.close, confirmed=is_confirmed)):
                if verified_factor is None:
                    verified_record = _confirm_ca_live_if_needed(sym_clean, day)
                    verified_factor = corporate_action_verified_factor(day, [verified_record]) if verified_record else None
                    if verified_factor is not None and not corporate_action_factor_matches_gap(
                        verified_factor, p.get("last"), b.open, b.close
                    ):
                        verified_factor = None
                if verified_factor is not None:
                    factor = verified_factor
                    old_entry = p["entry_price"]
                    p["entry_price"] = round(old_entry * factor, 4)
                    p["sl_price"] = round(p["sl_price"] * factor, 4)
                    p["highest_high"] = round(p["highest_high"] * factor, 4)
                    p["rebase_factor"] = round(float(p.get("rebase_factor") or 1.0) * factor, 6)
                    if p.get("pending_sl") is not None:
                        p["pending_sl"] = round(p["pending_sl"] * factor, 4)
                    rebased_trades.append({
                        "symbol": sym,
                        "entry_date": p["date"],
                        "event_date": day,
                        "prior_close": p.get("last"),
                        "close": b.close,
                        "rebase_factor": round(factor, 6),
                        "old_entry": round(old_entry, 3),
                        "new_entry": round(p["entry_price"], 3),
                    })
                else:
                    unconfirmed_discontinuities.append({
                        "symbol": sym,
                        "entry_date": p["date"],
                        "event_date": day,
                        "prior_close": p.get("last"),
                        "close": b.close,
                    })
                    if not is_saudi and p.get("published"):
                        # A split-sized discontinuity is not an exit. A later
                        # replay with confirmed action evidence can rebase it;
                        # meanwhile don't move the cost basis, stops or returns.
                        p["basis_review_pending"] = True
                        p["basis_review_date"] = day
                    else:
                        del positions[sym]
                    continue

            p["last_date"] = day
            if age >= 1 and p.get("pending"):
                fill_price = b.open * (1 - 0.0015)
                _record_closed_trade(sym, p, day, fill_price, age, p["pending"])
                del positions[sym]

        # 3. Enter new positions at today's open based on yesterday's signals
        day_signals = sorted(sig_map.get(day, []), key=lambda s: (not s.get('published', False), -s["turnover"]))
        for s in day_signals:
            if (len(positions) >= 15 and not s.get('published')) or s["symbol"] in positions:
                continue
            # Live policy enforcement: when published signals are active in live era,
            # unpublished signals cannot open ghost trades unless observed intraday.
            if (not is_saudi and (supabase is not None or published_signals)
                    and str(day)[:10] >= "2026-10-01" and not s.get("published")
                    and s.get("entry_kind") != "intraday_observed"):
                continue
            b = market.get((s["symbol"], day))
            preserved_observed = s.get('published') and s.get('entry_kind') == 'intraday_observed'
            if not preserved_observed and (not b or b.volume <= 0 or (b.high == b.low and s.get('entry_kind') != 'intraday_observed')):
                continue
            historical_simulation = (not is_saudi and not s.get("published")
                                     and s.get("entry_kind") != "intraday_observed")
            if historical_simulation:
                # The next session's completed turnover/close cannot approve
                # an opening fill retrospectively. The bar above establishes
                # only ex-post that trading was observed, not executable size.
                # Do not carry a signal across an unobserved expected session.
                prior = market.get((s["symbol"], s["signal_date"]))
                if (not prior or not _historical_next_session(s["signal_date"], day)
                        or (str(day)[:10] >= EFFECTIVE_DATE and not prior.entry_liquid)):
                    continue
            elif not preserved_observed and str(day)[:10] >= EFFECTIVE_DATE and not b.entry_liquid:
                continue

            limit_price = s["close"]
            entry_rebase_factor = 1.0
            s_sym_clean = str(s["symbol"]).upper().split(".")[0]
            entry_action_records = confirmed_action_dates_map.get(s_sym_clean, ())
            entry_verified_factor = corporate_action_verified_factor(day, entry_action_records)
            # At a historical opening/standing limit, the only opening-price
            # proxy is the archive open. Never veto it with its later close.
            entry_guard_price = (b.open if historical_simulation else b.close) if b else None
            if entry_verified_factor is not None and not corporate_action_factor_matches_gap(
                entry_verified_factor, limit_price, b.open if b else None, entry_guard_price
            ):
                entry_verified_factor = None
            is_confirmed_entry = entry_verified_factor is not None
            if s.get("entry_kind") != "intraday_observed" and b and (is_confirmed_entry or is_corporate_action_gap(limit_price, b.open, entry_guard_price, confirmed=is_confirmed_entry)):
                # An old modeled opening cannot query today's live source to
                # invent historical knowledge. Existing documented rebase
                # evidence is still a retrospective simulation, not a fill.
                if entry_verified_factor is None and not historical_simulation:
                    verified_record = _confirm_ca_live_if_needed(s_sym_clean, day)
                    entry_verified_factor = corporate_action_verified_factor(day, [verified_record]) if verified_record else None
                    if entry_verified_factor is not None and not corporate_action_factor_matches_gap(
                        entry_verified_factor, limit_price, b.open if b else None, entry_guard_price
                    ):
                        entry_verified_factor = None
                if entry_verified_factor is not None:
                    factor = entry_verified_factor
                    old_limit = limit_price
                    limit_price = limit_price * factor
                    entry_rebase_factor = round(factor, 6)
                    rebased_trades.append({
                        "symbol": s["symbol"],
                        "entry_date": s.get("signal_date") or day,
                        "event_date": day,
                        "prior_close": old_limit,
                        "close": b.close,
                        "rebase_factor": round(factor, 6),
                        "old_entry": round(old_limit, 3),
                        "new_entry": round(limit_price, 3),
                    })
                else:
                    unconfirmed_discontinuities.append({
                        "symbol": s["symbol"],
                        "entry_date": s.get("signal_date") or day,
                        "event_date": day,
                        "prior_close": limit_price,
                        "close": b.close,
                    })
                    continue
            opened_at_open = False
            # Max opening gap allowed: +2.0% (consistent with Telegram alerts & strategy docs)
            if s.get('entry_kind') == 'intraday_observed':
                exec_price = s['entry_price']
            elif b.open <= limit_price * 1.02:
                exec_price = b.open
                opened_at_open = True
            elif (b.low < limit_price if historical_simulation else b.low <= limit_price):
                # A strict low cross is a conservative daily-bar proxy for a
                # standing modeled limit; a touch alone is not execution.
                exec_price = limit_price
            else:
                continue

            fill = exec_price if s.get('entry_kind') == 'intraday_observed' else exec_price * (1 + 0.0015)
            positions[s["symbol"]] = {
                "symbol": s["symbol"],
                "date": day,
                "signal_date": s["signal_date"],
                "published": bool(s.get('published')),
                "index": i,
                "entry_price": fill,
                "sl_price": fill * (1 - INITIAL_SL_PCT),
                "highest_high": fill,
                "max_gain": 0.0,
                "be_active": False,
                "be_pending_activation": False,
                "pending_sl": None,
                "rebase_factor": entry_rebase_factor,
                "opened_at_open": opened_at_open,
                "last": b.close if b else fill,
                "sig_type": s["sig_type"],
                "pending": None,
                "entry_kind": s.get('entry_kind'), "observed_at": s.get('observed_at'),
                "entry_mode": 'intraday' if s.get('entry_kind') == 'intraday_observed' else None,
                "data_delay_seconds": s.get('data_delay_seconds'),
                "price_as_of": s.get('price_as_of'),
                "max_entry_price": s.get('max_entry_price'),
                "is_new_entry": s.get('entry_kind') == 'intraday_observed' and not s.get('published'),
                **({"historical_simulation": True,
                    "entry_price_basis": "historical_daily_open_proxy" if opened_at_open else
                                         "historical_daily_limit_cross_proxy"}
                   if historical_simulation else {}),
            }

        # 4. Intraday defensive stop checks & state updates (Strictly Causal Sequence)
        for sym in list(positions):
            p = positions[sym]
            if p.get("basis_review_pending"):
                continue
            b = market.get((sym, day))
            if not b or (not is_saudi and p.get("published") and (b.volume <= 0 or b.high == b.low)):
                continue
            p["last"] = b.close
            p["last_date"] = day
            p["missing_sessions"] = 0
            age = i - p["index"]
            if age == 0 and not p.get("opened_at_open"):
                # The daily range can precede an inferred limit fill or an
                # observed intraday entry. Never use it to arm profit locks,
                # record peaks, or claim a target/stop execution.
                final_session = day < session_date or phase == "close"
                if p.get("entry_kind") == "intraday_observed":
                    # A known final close after the observation is causal;
                    # prior extrema cannot establish a fill or a stop hit.
                    try:
                        from api.egx_trading_calendar import EGX_SESSION_CLOSE
                        close_time = dt.datetime.combine(
                            dt.date.fromisoformat(day), EGX_SESSION_CLOSE, ZoneInfo(tz_name))
                        observed_time = dt.datetime.fromisoformat(str(p.get("observed_at") or "").replace("Z", "+00:00"))
                        final_session = final_session and observed_time.tzinfo is not None and observed_time < close_time
                    except (ValueError, TypeError):
                        final_session = False
                if final_session and b.close <= p["sl_price"] and not p.get("pending"):
                    p["pending"] = "stop_loss"
                continue

            # An entry executed at the opening auction has a fully post-entry
            # session candle, so its same-day stop is observable. A limit fill
            # inferred only from the daily low (and an intraday observed entry)
            # does not: daily extrema may precede the actual fill.
            same_day_open_entry = age == 0 and bool(p.get("opened_at_open"))
            if (age >= 1 or same_day_open_entry) and b.low <= p["sl_price"]:
                # Realistic Gap Fill Policy:
                # If market opened at or below stop loss (gap-down below stop), execute at open with slippage.
                # Otherwise, execute at stop price. In all cases, fill price cannot exceed b.high.
                if b.open <= p["sl_price"]:
                    raw_fill = min(b.high, b.open) * (1 - 0.0015)
                else:
                    raw_fill = max(b.low, p["sl_price"]) * (1 - 0.0015)
                fill_price = max(b.low * (1 - 0.0015), min(b.high, raw_fill))
                reason_code = "stop_be" if p["be_active"] else "stop_loss"
                _record_closed_trade(sym, p, day, fill_price, max(1, age), reason_code)
                del positions[sym]
                continue

            # If not stopped out, update highest high and evaluate progression
            if b.high > p["highest_high"]:
                p["highest_high"] = b.high
                p["max_gain"] = max(p["max_gain"], (b.high / p["entry_price"] - 1) * 100)

            # Causal take-profit target (+13% on EGX; TADAWUL trails uncapped along EMA20).
            can_tp_today = (age >= 1) or bool(p.get("opened_at_open"))
            tp_price = p["entry_price"] * (1 + TP_TARGET_PCT)
            if (not is_saudi) and can_tp_today and b.high >= tp_price:
                fill_price = tp_price * (1 - 0.0015)
                _record_closed_trade(sym, p, day, fill_price, max(1, age), "take_profit")
                del positions[sym]
                continue

            # Two-tier profit lock starting NEXT session, requiring positive close to avoid intra-bar spike traps.
            gain = (b.high / p["entry_price"] - 1)
            positive_close = b.close > p["entry_price"]
            if positive_close and gain >= TIER2_TRIGGER_PCT:
                p["be_pending_activation"] = True
                p["pending_sl"] = max(p.get("pending_sl") or 0.0, p["entry_price"] * (1 + TIER2_LOCK_PCT))
            elif positive_close and not p["be_active"] and not p.get("be_pending_activation") and gain >= BE_TRIGGER_PCT:
                p["be_pending_activation"] = True
                p["pending_sl"] = max(p.get("pending_sl") or 0.0, p["entry_price"] * (1 + BE_LOCK_PCT))

            # Day-0 EOD stop guard: exit next open when entry session closes below initial -4% stop.
            if age == 0 and (day < session_date or phase == "close") and b.close <= p["sl_price"] and not p.get("pending"):
                p["pending"] = "stop_loss"

            # If already breakeven-secured and close falls below trailing MA (EMA20 for TADAWUL, EMA10 for EGX), exit next open
            if p["be_active"]:
                # Trail only from the next session: today's candle is already
                # past the open-fill decision above.  This keeps the displayed
                # trailing stop and the simulated exit rule consistent.
                trail_ma = float(b.ema20) if is_saudi else float(b.ema10)
                pos_rebase = float(p.get("rebase_factor") or 1.0)
                if pos_rebase != 1.0 and b.close > 0 and abs(trail_ma / float(b.close) - 1.0) > 0.15:
                    trail_ma = trail_ma * pos_rebase
                p["sl_price"] = max(p["sl_price"], trail_ma)
                if b.close < trail_ma and not p.get("pending"):
                    p["pending"] = "ema20_break" if is_saudi else "ema10_break"

            # Max holding period limit (20 sessions)
            if age >= 20 and not p["pending"]:
                p["pending"] = "max_time"

    last_date = dates[-1] if dates else dt.date.today().isoformat()
    active_output = []

    # 5. New Actionable Pending Signals detected for TOMORROW'S session:
    today_signals_df = df[(df["date"] == last_date) & (df["signal"])].sort_values("turnover", ascending=False)
    seen_symbols = set()
    today_rows = []
    for published in published_signals:
        if (published['signal_date'] == last_date and published.get('entry_kind') != 'intraday_observed'
                and published.get('entry_mode') != 'intraday'):
            bar = market.get((published['symbol'], last_date))
            today_rows.append({'symbol': published['symbol'], 'close': published['reference_close'],
                               'ema10': bar.ema10 if bar else published['reference_close'],
                               'ema20': bar.ema20 if bar else published['reference_close'],
                               'sig_type': published.get('trigger_type') or 'إشارة منشورة محفوظة',
                               'published': True})
    today_published = {p["symbol"] for p in published_signals
                       if p.get("signal_date") == last_date and p.get("entry_kind") != "intraday_observed"
                       and p.get("entry_mode") != "intraday"}
    if is_saudi:
        today_rows.extend(today_signals_df.head(15).to_dict('records'))
    else:
        today_rows.extend(_bounded_pending_candidates(
            today_signals_df.to_dict('records'), today_published, reserved_entry_symbols))
    # Allow actionable pending signals for the upcoming open when last_date is session_date,
    # or overnight/weekend before the next session opens (within 4 days, before 15:00 Cairo time).
    is_recent_close = (last_date == session_date) or (
        (dt.date.fromisoformat(session_date) - dt.date.fromisoformat(last_date)).days <= 4 and now_cairo.hour < 15
    )
    if (phase not in ('close', None)) or (not is_recent_close):
        today_rows = []
    for s_row in today_rows:
        sym = s_row["symbol"]
        if sym in positions or sym in seen_symbols:
            continue
        if last_date >= EFFECTIVE_DATE:
            bar = market.get((sym, last_date))
            if not bar or not bar.entry_liquid:
                continue
        seen_symbols.add(sym)
        close_price = round(float(s_row["close"]), 3)
        sl_price = round(close_price * (1 - INITIAL_SL_PCT), 3)
        m_info = meta.get(sym.upper().split(".")[0], {})
        trail_ref = float(s_row.get("ema20", s_row["ema10"])) if is_saudi else float(s_row["ema10"])
        active_output.append({
            "signal_id": f"{sym}_{last_date}",
            "symbol": sym,
            "name_ar": m_info.get("name_ar", sym),
            "name_en": m_info.get("name_en", sym),
            "sector": m_info.get("sector", "عام"),
            "entry_date": "جلسة الغد",
            "signal_date": last_date,
            "entry_price": close_price,
            "current_price": close_price,
            "reference_close": close_price,
            "return_pct": None,
            "published": s_row.get("published") is True,
            "stop_loss": sl_price,
            "trailing_stop": sl_price,
            "take_profit": None if is_saudi else round(close_price * (1 + TP_TARGET_PCT), 3),
            "ema10_trend": round(trail_ref, 3),
            "is_breakeven_protected": False,
            "max_gain_pct": 0.0,
            "trigger_type": s_row["sig_type"],
            "status": "إشارة منشورة بانتظار الدخول" if s_row.get("published") is True else "مرشح لجلسة الغد؛ لم يُتحقق نشره",
            "is_pending_entry": True,
            "as_of": last_date
        })

    # 6. Active running positions (Strict separation from pending entries)
    for sym, p in positions.items():
        b = market.get((sym, last_date))
        waiting_quote = bool(not is_saudi and p.get("published") and
                             (p.get("basis_review_pending") or not b or b.volume <= 0 or b.high == b.low))
        if waiting_quote:
            b = None  # Do not report a stale/flat price as a current fill or update.
        if not b and not p.get("published"):
            continue
        curr_price = b.close if b else p["entry_price"]
        if phase in {"morning", "midday"} and p.get('entry_kind') == 'intraday_observed' and p['date'] == session_date:
            quotes = observed_quotes or {}
            close_minutes = 900 if is_saudi else 870
            current_observation = _verified_intraday_quote(quotes.get(sym) or quotes.get(sym.upper().split('.')[0]), quote_now, close_minutes=close_minutes)
            if not current_observation:
                b = None
                waiting_quote = True
            curr_price = current_observation['entry_price'] if current_observation else p['entry_price']
        curr_gain = ((curr_price / p["entry_price"] - 1) * 100) if b else 0.0
        active_stop = p["sl_price"]
        m_info = meta.get(sym.upper().split(".")[0], {})
        
        active_output.append({
            "signal_id": f"{sym}_{p.get('signal_date', p['date'])}",
            "symbol": sym,
            "name_ar": m_info.get("name_ar", sym),
            "name_en": m_info.get("name_en", sym),
            "sector": m_info.get("sector", "عام"),
            "entry_date": p["date"],
            "signal_date": p.get("signal_date", p["date"]),
            "published": bool(p.get('published')),
            "entry_kind": p.get('entry_kind'), "observed_at": p.get('observed_at'),
            "entry_mode": p.get('entry_mode'),
            "data_delay_seconds": p.get('data_delay_seconds'),
            "price_as_of": p.get('price_as_of'),
            "max_entry_price": p.get('max_entry_price'),
            "is_new_entry": bool(p.get('is_new_entry')),
            "entry_price": round(p["entry_price"], 3),
            "current_price": round(curr_price, 3) if b else None,
            "price_date": b.date if b else None,
            "reference_close": round(curr_price, 3) if b else None,
            "return_pct": round(curr_gain, 2) if b else None,
            "stop_loss": round(p["entry_price"] * (1 - INITIAL_SL_PCT), 3),
            "trailing_stop": round(active_stop, 3),
            "take_profit": None if is_saudi else round(p["entry_price"] * (1 + TP_TARGET_PCT), 3),
            "ema10_trend": round(float(b.ema20 if is_saudi else b.ema10), 3) if b else None,
            "is_breakeven_protected": p["be_active"],
            "max_gain_pct": round(p["max_gain"], 2),
            "trigger_type": p["sig_type"],
            "status": ("مركز قائم؛ أساس السعر تحت المراجعة" if p.get("basis_review_pending") else ("خروج معلق لحين عودة التداول" if p.get("pending") else "مركز قائم؛ لا سعر تنفيذ متاح")) if waiting_quote
                       else (("مؤمنة بربح" if p["be_active"] else "قيد التداول") if b else "بيانات الجلسة غير متاحة"),
            **({"awaiting_executable_quote": True, "pending_exit_reason": p.get("pending"),
                "last_verified_close": round(float(p["last"]), 3),
                "last_verified_date": p.get("last_date") or p["date"],
                "basis_review_pending": bool(p.get("basis_review_pending")),
                "basis_review_date": p.get("basis_review_date"),
                "basis_review_reason": p.get("basis_review_reason")} if waiting_quote else {}),
            "is_pending_entry": False,
            **({"entry_price_basis": p["entry_price_basis"], "customer_execution_verified": False}
               if p.get("historical_simulation") else
               ({"entry_price_basis": "published_signal_reference" if p.get("published") else
                  "intraday_observation_reference", "customer_execution_verified": False}
                if not is_saudi else {})),
            "as_of": last_date
        })

    if not is_saudi and phase == "close" and data_health is not None:
        unresolved = data_health["close_unresolved_symbols"]
        for trade in active_output:
            if trade.get("published") is True and (trade["symbol"], session_date) not in market:
                unresolved.setdefault(trade["symbol"], "published_position_awaiting_verified_close")
        data_health["close_unresolved_symbols"] = dict(sorted(unresolved.items()))

    # Sort active output: pending signals first, then by return descending
    active_output.sort(key=lambda t: (0 if t.get("is_pending_entry") else 1, -float(t.get("return_pct", 0) or 0)))

    # Sort closed trades descending by exit date
    closed_trades.sort(key=lambda t: t["exit_date"], reverse=True)

    # Keep legacy position-state exit logic. Historical modeled estimates from
    # missing/halted bars, however, are not priced exits; do not count them as
    # P/L or mix them into the visible closed-outcome list. Published records
    # never enter this quarantine.
    historical_unpriced_exits = [t for t in closed_trades if t.get("historical_kpi_eligible") is False]
    closed_trades = [t for t in closed_trades if t.get("historical_kpi_eligible") is not False]

    # Calculate dynamic performance metrics directly from eligible closed trades
    kpis = compute_kpis_from_trades(closed_trades)
    modeled = [t for t in closed_trades if t.get("published") is not True]
    published = [t for t in closed_trades if t.get("published") is True]

    # Keep bounded evidence for operator review of a missing recent signal.
    # This is generated once with the daily calculation, never by visitors.
    audit_dates = dates[-2:]
    audit = df[df['date'].isin(audit_dates) & (df['volume'] >= df['vol_ma20'] * 1.2)].copy()
    signal_audit = []
    for _, row in audit.sort_values(['date', 'turnover'], ascending=False).head(120).iterrows():
        volume_ma20 = float(row['vol_ma20'] or 0.0)
        signal_audit.append({
            'symbol': row['symbol'], 'date': row['date'],
            'breadth': round(float(row['breadth']), 4),
            'volume_ratio': round(float(row['volume']) / volume_ma20, 3) if volume_ma20 > 0 else None,
            'liquid': bool(row['liquid']),
            'trend_aligned': bool(row['close'] > row['ema10'] > row['ema20'] > row['ema50']),
            'breakout': bool(row['close'] > row['high20']),
            'positive_candle': bool(row['close'] > row['open']),
            'return_20': round(float(row['ret20']), 4),
            'signal': bool(row['signal']),
        })

    closed_cutoff = "2025-01-01" if is_saudi else "2026-01-01"
    result = {
        "status": "ok",
        "kpis": kpis,
        "performance_basis": "modeled_historical_and_published_reference_outcomes_not_customer_fills",
        "historical_simulation_kpis": compute_kpis_from_trades(modeled) if modeled else None,
        "published_signal_kpis": compute_kpis_from_trades(published) if published else None,
        "active_trades": active_output,
        "closed_trades": [t for t in closed_trades if str(t.get("exit_date") or "") >= closed_cutoff],
        "total_active": len(active_output),
        "total_closed": len(closed_trades),
        "as_of": last_date,
        "phase": phase,
        "session_complete": phase == "close" and not bool((data_health or {}).get("close_unresolved_symbols")),
        "today_published_entry_symbols": sorted(today_published),
        "computed_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "signal_audit": signal_audit,
        "rebased_corporate_actions": rebased_trades[-50:],
        "unconfirmed_discontinuities": unconfirmed_discontinuities[-50:],
    }
    if not is_saudi:
        result.update({
            "historical_simulation_policy": EGX_HISTORICAL_SIMULATION_POLICY,
            "historical_simulation_basis": "daily_bar_price_proxies_not_verified_fills",
            "published_performance_basis": "published_signal_reference_outcomes_not_customer_fills",
            "historical_simulation_unpriced_exit_count": len(historical_unpriced_exits),
            "historical_simulation_unpriced_exit_records": historical_unpriced_exits[:50],
        })
    if not is_saudi and data_health is not None:
        latest_rows = df[df["date"] == last_date]
        data_health["liquid_symbols"] = int(latest_rows["liquid"].sum())
        data_health["qualified_signals"] = int(latest_rows["signal"].sum())
        result["data_health"] = data_health
    if is_saudi:
        result.update({"market": "TASI", "currency": "SAR", "exchange": "TADAWUL"})

    # Admin repair calculations must survive the next deployment too. Failed
    # persistence remains visible; the daily publisher retries it before sends.
    result = _sanitize_json_value(result)
    if not persist:
        return result
    try:
        if is_saudi:
            _persist_saudi_snapshot(result)
        elif supabase:
            if not _persist_saved_snapshot(supabase, result):
                return result  # Older or equal calculation must not win local display either.
    except Exception as error:
        print(f"[SHORT_SWINGS] Durable snapshot save failed: {type(error).__name__}: {str(error)[:200]}")
        result["snapshot_persistence_error"] = type(error).__name__

    # Atomic write to cache files
    for cp in cache_paths:
        try:
            cp.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = cp.with_suffix(f".tmp.{os.getpid()}")
            with open(tmp_path, "w", encoding="utf-8") as fp:
                json.dump(result, fp, indent=2, ensure_ascii=False)
            os.replace(tmp_path, cp)
            break
        except Exception as write_err:
            print(f"[SHORT_SWINGS] Cache write failed for {cp}: {write_err}")
            continue

    return result


def classify_egx_display_snapshot(data, now=None):
    """Never advertise a legacy or old archive as the current live result."""
    from zoneinfo import ZoneInfo
    from api.egx_trading_calendar import is_egx_session, EGX_SESSION_OPEN, EGX_SESSION_CLOSE
    now = now or dt.datetime.now(ZoneInfo("Africa/Cairo"))
    now = now.astimezone(ZoneInfo("Africa/Cairo"))
    day = now.date()
    trading_today = is_egx_session(day)
    intraday = trading_today and EGX_SESSION_OPEN <= now.time() < EGX_SESSION_CLOSE
    if not trading_today or now.time() < EGX_SESSION_OPEN:
        day -= dt.timedelta(days=1)
        while not is_egx_session(day):
            day -= dt.timedelta(days=1)
    expected = day.isoformat()
    value = dict(data or {})
    health = value.get("data_health") or {}
    validated = bool(value.get("status") == "ok" and health.get("policy") == EGX_HISTORY_POLICY
                     and health.get("status") == "verified" and value.get("as_of")
                     and value.get("phase") in {"morning", "midday", "close"})
    phase_ok = value.get("phase") in {"morning", "midday"} if intraday else value.get("phase") == "close"
    current = validated and value.get("as_of") == expected and phase_ok
    value["expected_session"] = expected
    value["display_freshness"] = (("current_partial" if value.get("phase") == "close" and not value.get("session_complete") else "current_verified") if current else "previous_verified" if validated
                                   else "legacy_unverified" if value.get("as_of") and value.get("status") == "ok"
                                   else "unavailable")
    if not current:
        value["active_trades"] = []
        value["total_active"] = None
        # Keep historical rows; don't fill missing KPIs with invented zero.
        if not validated:
            value["legacy_mixed_kpis"] = value.get("kpis")
            value.update(kpis=None, historical_simulation_kpis=None, published_signal_kpis=None,
                         performance_basis="legacy_unverified_archive_only")
    return value


def _read_cached_short_swings_snapshot(exchange: str = "EGX") -> Dict[str, Any]:
    """Read the existing shared snapshot and perform its one-time durable restore."""
    global _SNAPSHOT_BOOTSTRAPPED, _SAUDI_SNAPSHOT_BOOTSTRAPPED
    ex = _normalize_exchange(exchange)
    is_saudi = ex == "TADAWUL"
    target_paths = SAUDI_CACHE_PATHS if is_saudi else CACHE_PATHS

    # HF filesystems are ephemeral. A repository-shipped cache must not win
    # over the last successfully computed shared snapshot after a deployment.
    with _SNAPSHOT_BOOTSTRAP_LOCK:
        bootstrapped = _SAUDI_SNAPSHOT_BOOTSTRAPPED if is_saudi else _SNAPSHOT_BOOTSTRAPPED
        if not bootstrapped:
            try:
                saved = _restore_saudi_snapshot() if is_saudi else _restore_saved_snapshot()
                if saved and saved.get("status") == "ok" and saved.get("as_of"):
                    local = []
                    for cp in target_paths:
                        try:
                            with open(cp, encoding="utf-8") as stream:
                                local.append(json.load(stream))
                        except (OSError, ValueError):
                            pass
                    def rank(d):
                        health = d.get("data_health") or {}
                        verified = health.get("policy") == EGX_HISTORY_POLICY and health.get("status") == "verified"
                        return ((True, d.get("as_of") or "", d.get("computed_at") or "") if is_saudi else
                                (bool(verified), *short_swings_snapshot_version(d)))
                    if not local or rank(saved) >= max(rank(d) for d in local):
                        _write_snapshot_files(saved, paths=target_paths)
            except Exception as error:
                print(f"[SHORT_SWINGS] Durable snapshot restore failed: {type(error).__name__}")
            finally:
                if is_saudi:
                    _SAUDI_SNAPSHOT_BOOTSTRAPPED = True
                else:
                    _SNAPSHOT_BOOTSTRAPPED = True
    candidates = []
    for cp in target_paths:
        if cp.exists():
            try:
                with open(cp, "r", encoding="utf-8") as fp:
                    data = json.load(fp)
                    if data and "kpis" in data:
                        candidates.append(data)
            except Exception:
                continue
    if candidates:
        if is_saudi:
            return candidates[0]
        def rank(d):
            health = d.get("data_health") or {}
            return (health.get("policy") == EGX_HISTORY_POLICY and health.get("status") == "verified",
                    *short_swings_snapshot_version(d))
        return max(candidates, key=rank)
    fallback = {"status": "unavailable", "as_of": None, "active_trades": [],
                "closed_trades": [], "kpis": None}
    if is_saudi:
        fallback.update({"market": "TASI", "currency": "SAR"})
    return fallback


def get_cached_short_swings(exchange: str = "EGX") -> Dict[str, Any]:
    data = _read_cached_short_swings_snapshot(exchange)
    return data if _normalize_exchange(exchange) == "TADAWUL" else classify_egx_display_snapshot(data)


def get_internal_carried_short_exposure(now=None):
    """EGX-only exposure symbols; None = unknown, empty set = verified zero.

    The public display intentionally hides stale actionable rows. The internal
    overlap guard needs the carried pending/open inventory from today's verified
    snapshot or the *exact* prior exchange close. Read the same raw shared
    snapshot (including its existing one-time restore); never load history,
    quotes, model output, or make a separate query for overlap.
    """
    from zoneinfo import ZoneInfo
    from api.egx_trading_calendar import is_egx_session, EGX_SESSION_OPEN, EGX_SESSION_CLOSE
    try:
        cairo = ZoneInfo("Africa/Cairo")
        now = now or dt.datetime.now(cairo)
        if now.tzinfo is None:
            return None
        now = now.astimezone(cairo)
        today = now.date()
        previous = today - dt.timedelta(days=1)
        for _ in range(14):
            if is_egx_session(previous):
                break
            previous -= dt.timedelta(days=1)
        else:
            return None
        data = _read_cached_short_swings_snapshot("EGX")
        if not isinstance(data, dict) or data.get("status") != "ok":
            return None
        if str(data.get("exchange") or data.get("market") or "EGX").upper() != "EGX":
            return None
        health = data.get("data_health")
        if (not isinstance(health, dict) or health.get("policy") != EGX_HISTORY_POLICY
                or health.get("status") != "verified"):
            return None
        date = dt.date.fromisoformat(data["as_of"])
        phase = data.get("phase")
        if phase not in {"morning", "midday", "close"}:
            return None
        current = date == today and is_egx_session(today) and now.time() >= EGX_SESSION_OPEN
        if not current and (date != previous or phase != "close"):
            return None
        # Close completeness matters for a carry: unknown prices/positions in
        # a partial close cannot be treated as a complete zero-exposure list.
        if phase == "close" and (data.get("session_complete") is not True
                or health.get("close_evidence") != "exact_verified_row_versions"
                or bool(health.get("close_unresolved_symbols"))):
            return None
        stamp = dt.datetime.fromisoformat(str(data["computed_at"]).replace("Z", "+00:00"))
        if stamp.tzinfo is None or stamp > now:
            return None
        local = stamp.astimezone(cairo)
        if local.date() != date:
            return None
        if (phase == "close" and local.time() < EGX_SESSION_CLOSE
                or phase != "close" and not EGX_SESSION_OPEN <= local.time() < EGX_SESSION_CLOSE):
            return None
        active = data.get("active_trades")
        if (not isinstance(active, list) or type(data.get("total_active")) is not int
                or data["total_active"] != len(active)):
            return None
        symbols = set()
        for trade in active:
            if (not isinstance(trade, dict) or type(trade.get("is_pending_entry")) is not bool
                    or not isinstance(trade.get("symbol"), str)):
                return None
            symbol = trade["symbol"].strip().upper().split(".")[0]
            if (not symbol or not symbol.replace("_", "").replace("-", "").isalnum()
                    or symbol in symbols or symbol in EGX_NON_EQUITY_INDEX_SYMBOLS):
                return None
            symbols.add(symbol)
        return symbols
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None

if __name__ == "__main__":
    res = compute_short_swings()
    print("Computed short swings successfully:")
    print("KPIs:", res.get("kpis"))
    print("Active:", len(res.get("active_trades", [])))
    print("Closed:", len(res.get("closed_trades", [])))
