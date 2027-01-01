import os
import sys
# Force UTF-8 encoding on standard output and error to prevent UnicodeEncodeError under Windows console
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

import datetime as dt
import time
import asyncio
import json
import uuid
import math
import urllib.request
import urllib.parse
from zoneinfo import ZoneInfo
from api.daily_job_outcome import summarise_daily_steps, social_reports_outcome
import pandas as pd
import numpy as np
from typing import List, Dict, Any, Tuple, Optional, Set

# Set project root path
project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, project_root)

from dotenv import load_dotenv
load_dotenv(os.path.join(project_root, ".env"))
load_dotenv(os.path.join(project_root, "web", ".env.local"), override=True)

import api.stock_ai as stock_ai
from api.stock_ai import _init_supabase

# Dynamically access the initialized client from stock_ai via a wrapper class

# But since supabase is used as a global variable, we can override or define it as a getter or wrap it
class SupabaseWrapper:
    def __getattr__(self, name):
        if not stock_ai.supabase:
            _init_supabase()
        return getattr(stock_ai.supabase, name)

supabase = SupabaseWrapper()
from api.smart_sync import get_smart_sync
from api.intraday_downloader import _fetch_egx_symbols
from api.routers.scan_ai_fast import fast_scan
from api.market_status_gate import should_reject_new_buys
from api.web_origin import get_web_origin
from api.marketing_links import telegram_tracked_url
from api.fundamentals_refresh import (
    should_run_quarterly_fundamentals as _should_run_quarterly_fundamentals,
    quarterly_fundamentals_due as _quarterly_fundamentals_due_for_client,
)


def _sync_latest_egx_inventory_from_eodhd() -> Tuple[bool, List[str], str]:
    from api.egx_inventory import refresh_egx_inventory
    return refresh_egx_inventory(os.path.join(project_root, "symbols_data"), trigger="scheduled", client=stock_ai.supabase)


def _mark_non_listed_egx_symbols(active_symbols: List[str]) -> Tuple[bool, str, int]:
    active_set = {str(sym).strip().upper() for sym in (active_symbols or []) if str(sym).strip()}
    if not active_set:
        return False, "No active EGX symbols provided", 0

    marked = 0
    page = 0
    page_size = 1000
    try:
        while True:
            res = (
                supabase.table("stock_fundamentals")
                .select("symbol,data")
                .eq("exchange", "EGX")
                .range(page * page_size, (page + 1) * page_size - 1)
                .execute()
            )
            rows = res.data or []
            if not rows:
                break

            updates = []
            for row in rows:
                symbol = str(row.get("symbol") or "").strip().upper()
                if not symbol:
                    continue
                is_listed = symbol in active_set
                data = row.get("data")
                if isinstance(data, str):
                    try:
                        data = json.loads(data)
                    except (ValueError, TypeError):
                        continue
                if not isinstance(data, dict):
                    continue
                prev_listed = data.get("isListed")
                prev_status = data.get("listingStatus")
                next_status = "listed" if is_listed else "not_in_eodhd_inventory"
                if prev_listed is is_listed and prev_status == next_status:
                    continue
                new_data = dict(data)
                new_data["isListed"] = is_listed
                new_data["listingStatus"] = next_status
                new_data["listingCheckedAt"] = dt.datetime.now(dt.timezone.utc).isoformat()
                new_data["listingSource"] = "EODHD"
                updates.append({
                    "symbol": symbol,
                    "exchange": "EGX",
                    "data": new_data,
                    "updated_at": dt.datetime.utcnow().isoformat(),
                })

            if updates:
                marked += len(updates)
                supabase.table("stock_fundamentals").upsert(updates, on_conflict="symbol,exchange").execute()

            if len(rows) < page_size:
                break
            page += 1

        return True, f"Marked {marked} EGX fundamentals rows against current listing", marked
    except Exception as e:
        return False, str(e), marked


def _refresh_egx_fundamentals_from_tradingview(symbols_raw: List[str], chunk_size: int = 50) -> Tuple[bool, str, int]:
    if not symbols_raw:
        return False, "No EGX symbols to refresh fundamentals", 0

    try:
        from api.tradingview_integration import fetch_tradingview_fundamentals_bulk

        total_updated = 0
        tickers = [f"{sym}.EGX" for sym in symbols_raw if sym]
        for i in range(0, len(tickers), chunk_size):
            chunk = tickers[i:i + chunk_size]
            result = fetch_tradingview_fundamentals_bulk(chunk)
            total_updated += len(result or {})
            time.sleep(1)
        if total_updated <= 0:
            return False, "TradingView returned no usable fundamentals", 0
        return True, f"Refreshed fundamentals for {total_updated} symbols from TradingView", total_updated
    except Exception as e:
        return False, str(e), 0


def _should_run_weekly_inventory(trigger: str = "manual") -> bool:
    if str(trigger or "").strip().lower() != "scheduled":
        return True
    # Use the timezone database so Cairo DST/UTC offset changes are handled correctly.
    cairo_now = dt.datetime.now(ZoneInfo("Africa/Cairo"))
    cairo_weekday = cairo_now.weekday()
    print(f"[ADAPTIVE] Checking weekly inventory trigger. Cairo weekday: {cairo_weekday} (6 is Sunday)")
    return cairo_weekday == 6


def _should_send_weekly_report(trigger: str = "manual") -> bool:
    """Weekly Telegram report is scheduled-only and Sunday-only."""
    if str(trigger or "").strip().lower() != "scheduled":
        return False
    cairo_now = dt.datetime.now(ZoneInfo("Africa/Cairo"))
    return cairo_now.weekday() == 6


def _filter_active_symbols(symbols_list: List[str]) -> List[str]:
    """
    Dynamically identify and exclude delisted/suspended/stale stocks.
    Priority order:
      1. If stock_fundamentals has listing status and isListed=false, exclude it.
      2. Otherwise, fall back to price staleness checks.
    If a stock has no records in the database at all, it is allowed so
    that we can sync its history for the first time.
    """
    print("[ACTIVE_FILTER] Dynamically filtering active symbols...")
    fundamentals_map: Dict[str, Dict[str, Any]] = {}
    fund_page = 0
    fund_page_size = 1000
    try:
        while True:
            fund_res = (
                supabase.table("stock_fundamentals")
                .select("symbol,data")
                .eq("exchange", "EGX")
                .range(fund_page * fund_page_size, (fund_page + 1) * fund_page_size - 1)
                .execute()
            )
            fund_rows = fund_res.data or []
            if not fund_rows:
                break
            for row in fund_rows:
                sym = str(row.get("symbol") or "").strip().upper()
                if sym:
                    fundamentals_map[sym] = row.get("data") if isinstance(row.get("data"), dict) else {}
            if len(fund_rows) < fund_page_size:
                break
            fund_page += 1
    except Exception as e:
        print(f"[ACTIVE_FILTER] Fundamentals listing fetch failed: {e}")

    all_data = []
    page = 0
    page_size = 1000
    while len(all_data) < 30000:
        try:
            res = (
                supabase.table("stock_prices")
                .select("symbol,close,date,volume")
                .eq("exchange", "EGX")
                .order("date", desc=True)
                .range(page * page_size, (page + 1) * page_size - 1)
                .execute()
            )
            if not res.data:
                break
            all_data.extend(res.data)
            if len(res.data) < page_size:
                break
            page += 1
        except Exception as e:
            print(f"[ACTIVE_FILTER] Error fetching page {page}: {e}")
            break

    if not all_data and not fundamentals_map:
        print("[ACTIVE_FILTER] No price/fundamental data found, using original symbols list.")
        return symbols_list

    try:
        inactive_symbols_set: Set[str] = set()

        for sym, data in fundamentals_map.items():
            if data.get("isListed") is False or str(data.get("listingStatus") or "").strip().lower() == "delisted":
                inactive_symbols_set.add(sym)

        if all_data:
            df = pd.DataFrame(all_data)
            df["date"] = pd.to_datetime(df["date"])

            # Get the latest record for each symbol
            latest_per_symbol = df.sort_values("date").groupby("symbol").last()

            now = pd.Timestamp.now()
            latest_per_symbol["days_since"] = (now - latest_per_symbol["date"]).dt.days

            stale_mask = (
                (latest_per_symbol["close"] <= 0) |
                (latest_per_symbol["days_since"] > 30) |
                (latest_per_symbol["volume"] == 0)
            )
            stale_symbols_set = set(str(sym).upper() for sym in latest_per_symbol[stale_mask].index)

            for sym in stale_symbols_set:
                data = fundamentals_map.get(sym)
                if not isinstance(data, dict) or data.get("isListed") is not True:
                    inactive_symbols_set.add(sym)

            # Also exclude legacy EODHD symbols that have been in `stocks` > 14 days
            # with zero price rows anywhere in `stock_prices` (e.g. renamed/delisted tickers).
            recent_price_syms = set(str(sym).upper() for sym in latest_per_symbol.index)
            missing_recent = [
                str(sym).strip().upper()
                for sym in symbols_list
                if str(sym).strip().upper() not in recent_price_syms
                and str(sym).strip().upper() not in inactive_symbols_set
            ]
            if missing_recent:
                try:
                    cutoff_iso = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=14)).isoformat()
                    stocks_meta_res = (
                        supabase.table("stocks")
                        .select("symbol,is_active,created_at")
                        .eq("exchange", "EGX")
                        .in_("symbol", missing_recent)
                        .execute()
                    )
                    old_candidates = []
                    for row in stocks_meta_res.data or []:
                        sym_u = str(row.get("symbol") or "").strip().upper()
                        if not sym_u:
                            continue
                        if row.get("is_active") is False:
                            inactive_symbols_set.add(sym_u)
                            continue
                        created_at = str(row.get("created_at") or "")
                        if created_at and created_at < cutoff_iso:
                            old_candidates.append(sym_u)
                    if old_candidates:
                        any_price_res = (
                            supabase.table("stock_prices")
                            .select("symbol")
                            .eq("exchange", "EGX")
                            .in_("symbol", old_candidates)
                            .limit(len(old_candidates) * 2)
                            .execute()
                        )
                        has_any_price = set(
                            str(r.get("symbol") or "").strip().upper()
                            for r in (any_price_res.data or [])
                        )
                        for sym_u in old_candidates:
                            if sym_u not in has_any_price:
                                inactive_symbols_set.add(sym_u)
                except Exception as meta_err:
                    print(f"[ACTIVE_FILTER] Legacy empty-price check skipped: {meta_err}")

        filtered_symbols = [sym for sym in symbols_list if str(sym).strip().upper() not in inactive_symbols_set]
        excluded = [sym for sym in symbols_list if str(sym).strip().upper() in inactive_symbols_set]
        if excluded:
            print(f"[ACTIVE_FILTER] Excluded {len(excluded)} inactive/delisted symbols: {excluded}")
        print(f"[ACTIVE_FILTER] Active symbols: {len(filtered_symbols)} / {len(symbols_list)}")
        return filtered_symbols
    except Exception as e:
        print(f"[ACTIVE_FILTER] Error during filtering: {e}")
        return symbols_list



def calculate_and_save_indicators(symbol: str, exchange: str = "EGX"):
    """Wrapper to calculate and save indicators for a single symbol (backward compatibility)."""
    records = calculate_indicators_for_symbol(symbol, exchange)
    if records:
        _batch_upsert_indicators(records, batch_size=len(records))


def _detect_single_divergence(prices: pd.Series, indicator: pd.Series, ind_name: str = "RSI") -> Tuple[str, float, int]:
    """
    Detects divergence between a price series and an indicator series over a 15-day window.
    Returns: (divergence_type, strength, periods)
    """
    prices = pd.to_numeric(prices, errors="coerce").ffill().fillna(0.0)
    indicator = pd.to_numeric(indicator, errors="coerce").ffill().fillna(0.0)
    
    if len(prices) < 15 or len(indicator) < 15:
        return "NONE", 0.0, 0

    try:
        # Split into recent (last 5 days) and previous (10 days before)
        price_recent = prices.iloc[-5:]
        price_prev = prices.iloc[-15:-5]
        
        ind_recent = indicator.iloc[-5:]
        ind_prev = indicator.iloc[-15:-5]
        
        price_low_recent = price_recent.min()
        price_low_prev = price_prev.min()
        ind_low_recent = ind_recent.min()
        ind_low_prev = ind_prev.min()
        
        price_high_recent = price_recent.max()
        price_high_prev = price_prev.max()
        ind_high_recent = ind_recent.max()
        ind_high_prev = ind_prev.max()
        
        # Bullish Divergence: Price makes a lower low, Indicator makes a higher low
        if price_low_recent < price_low_prev and ind_low_recent > ind_low_prev:
            price_drop_pct = (price_low_prev - price_low_recent) / (price_low_prev or 1.0)
            
            if ind_name == "MACD":
                ind_std = indicator.std() or 1.0
                ind_rise_norm = (ind_low_recent - ind_low_prev) / ind_std
            else:
                ind_rise_norm = (ind_low_recent - ind_low_prev) / 50.0
                
            strength = min(1.0, max(0.3, (price_drop_pct * 12.0) + (ind_rise_norm * 0.7)))
            
            try:
                p_low_rec_idx = price_recent.idxmin()
                p_low_prev_idx = price_prev.idxmin()
                pos_rec = prices.index.get_loc(p_low_rec_idx)
                pos_prev = prices.index.get_loc(p_low_prev_idx)
                periods = int(pos_rec - pos_prev)
            except Exception:
                periods = 10
                
            return "BULLISH", float(strength), int(periods)
            
        # Bearish Divergence: Price makes a higher high, Indicator makes a lower high
        if price_high_recent > price_high_prev and ind_high_recent < ind_high_prev:
            price_rise_pct = (price_high_recent - price_high_prev) / (price_high_prev or 1.0)
            
            if ind_name == "MACD":
                ind_std = indicator.std() or 1.0
                ind_drop_norm = (ind_high_prev - ind_high_recent) / ind_std
            else:
                ind_drop_norm = (ind_high_prev - ind_high_recent) / 50.0
                
            strength = min(1.0, max(0.3, (price_rise_pct * 12.0) + (ind_drop_norm * 0.7)))
            
            try:
                p_high_rec_idx = price_recent.idxmax()
                p_high_prev_idx = price_prev.idxmax()
                pos_rec = prices.index.get_loc(p_high_rec_idx)
                pos_prev = prices.index.get_loc(p_high_prev_idx)
                periods = int(pos_rec - pos_prev)
            except Exception:
                periods = 10
                
            return "BEARISH", float(strength), int(periods)
            
    except Exception as e:
        print(f"[DIVERGENCE] Error calculating {ind_name} divergence: {e}")
        
    return "NONE", 0.0, 0


def _build_divergence_summary(rsi_div: str, macd_div: str, stoch_div: str, strength: float, periods: int) -> Optional[str]:
    divs = []
    if rsi_div != "NONE":
        divs.append(f"RSI ({'صعودي' if rsi_div == 'BULLISH' else 'هبوطي'})")
    if macd_div != "NONE":
        divs.append(f"MACD ({'صعودي' if macd_div == 'BULLISH' else 'هبوطي'})")
    if stoch_div != "NONE":
        divs.append(f"Stochastic ({'صعودي' if stoch_div == 'BULLISH' else 'هبوطي'})")
        
    if not divs:
        return None
        
    strength_pct = int(strength * 100)
    return f"تباعد {' و '.join(divs)} خلال {periods} فترة بقوة {strength_pct}%"


def _adjust_df_for_unadjusted_splits(df: pd.DataFrame) -> pd.DataFrame:
    """Detect unadjusted corporate splits (>55% overnight close drop) and rebase prior bars backward."""
    if df is None or len(df) < 5 or "close" not in df.columns:
        return df
    out = df.copy()
    closes = pd.to_numeric(out["close"], errors="coerce")
    vals = closes.to_numpy(dtype=float, copy=True)
    price_cols = [c for c in ("open", "high", "low", "close") if c in out.columns]
    has_vol = "volume" in out.columns
    for i in range(1, len(vals)):
        prev_c = vals[i - 1]
        cur_c = vals[i]
        if prev_c > 0 and cur_c > 0 and np.isfinite(prev_c) and np.isfinite(cur_c):
            ratio = cur_c / prev_c
            if ratio < 0.45:
                for col in price_cols:
                    out.iloc[:i, out.columns.get_loc(col)] = pd.to_numeric(out.iloc[:i][col], errors="coerce") * ratio
                if has_vol and ratio > 0:
                    out.iloc[:i, out.columns.get_loc("volume")] = pd.to_numeric(out.iloc[:i]["volume"], errors="coerce") / ratio
                vals[:i] = vals[:i] * ratio
    return out


def calculate_indicators_for_symbol(
    symbol: str,
    exchange: str = "EGX",
    price_history: Optional[pd.DataFrame] = None,
) -> List[Dict[str, Any]]:
    """
    Calculate 20+ technical indicators for a given symbol.
    Returns a list of indicator records (for batch upsert) instead of
    upserting individually. Returns empty list on skip/error.
    """
    # The daily runner preloads the exchange once and passes each symbol's
    # history here.  Keep the narrow query as a fallback for direct callers.
    if price_history is not None and not price_history.empty:
        df = price_history.copy().tail(300)
        df.columns = [str(column).lower() for column in df.columns]
        if isinstance(df.index, pd.DatetimeIndex):
            df.index.name = "date"
        elif "date" in df.columns:
            df["date"] = pd.to_datetime(df["date"])
            df.set_index("date", inplace=True)
        else:
            return []
    else:
        res = (
            supabase.table("stock_prices")
            .select("date,open,high,low,close,volume")
            .eq("symbol", symbol)
            .eq("exchange", exchange)
            .order("date", desc=True)
            .limit(300)
            .execute()
        )
        data = res.data
        if not data or len(data) < 20:
            return []
        data.reverse()
        df = pd.DataFrame(data)
        df["date"] = pd.to_datetime(df["date"])
        df.set_index("date", inplace=True)

    if len(df) < 20:
        return []

    df = _adjust_df_for_unadjusted_splits(df)

    # Skip delisted/suspended stocks
    last_close_val = float(df["close"].iloc[-1]) if not df["close"].empty else 0.0
    last_date_val = df.index[-1]
    days_since = (pd.Timestamp.now() - last_date_val).days
    if last_close_val <= 0 or days_since > 30:
        return []

    close = pd.to_numeric(df["close"], errors="coerce").fillna(0.0)
    volume = pd.to_numeric(df["volume"], errors="coerce").fillna(0.0)
    high = pd.to_numeric(df["high"], errors="coerce").fillna(close) if "high" in df.columns else close
    low = pd.to_numeric(df["low"], errors="coerce").fillna(close) if "low" in df.columns else close
    
    # SMA
    sma_20 = close.rolling(20, min_periods=1).mean()
    sma_50 = close.rolling(50, min_periods=1).mean()
    sma_200 = close.rolling(200, min_periods=1).mean()
    
    # EMA
    ema_20 = close.ewm(span=20, adjust=False).mean()
    ema_50 = close.ewm(span=50, adjust=False).mean()
    ema_200 = close.ewm(span=200, adjust=False).mean()
    
    # RSI
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain_14 = gain.rolling(14, min_periods=1).mean()
    avg_loss_14 = loss.rolling(14, min_periods=1).mean()
    rs_14 = avg_gain_14 / avg_loss_14.replace(0.0, np.nan)
    rsi_14 = 100 - (100 / (1 + rs_14))
    rsi_14 = rsi_14.fillna(50)
    
    avg_gain_9 = gain.rolling(9, min_periods=1).mean()
    avg_loss_9 = loss.rolling(9, min_periods=1).mean()
    rs_9 = avg_gain_9 / avg_loss_9.replace(0.0, np.nan)
    rsi_9 = 100 - (100 / (1 + rs_9))
    rsi_9 = rsi_9.fillna(50)
    
    # MACD
    ema_12 = close.ewm(span=12, adjust=False).mean()
    ema_26 = close.ewm(span=26, adjust=False).mean()
    macd = ema_12 - ema_26
    macd_signal = macd.ewm(span=9, adjust=False).mean()
    macd_hist = macd - macd_signal
    
    # BB
    bb_middle = close.rolling(20, min_periods=1).mean()
    bb_std = close.rolling(20, min_periods=1).std().fillna(0.0)
    bb_upper = bb_middle + 2 * bb_std
    bb_lower = bb_middle - 2 * bb_std
    
    # ATR
    prev_close = close.shift(1)
    tr = pd.concat([
        (high - low).abs(),
        (high - prev_close).abs(),
        (low - prev_close).abs()
    ], axis=1).max(axis=1)
    atr_14 = tr.rolling(14, min_periods=1).mean()
    
    # ADX & DMI
    up_move = high.diff()
    down_move = -low.diff()
    plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
    minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)
    tr_sm = tr.rolling(14, min_periods=1).mean()
    plus_dm_sm = pd.Series(plus_dm, index=close.index).rolling(14, min_periods=1).mean()
    minus_dm_sm = pd.Series(minus_dm, index=close.index).rolling(14, min_periods=1).mean()
    plus_di = (plus_dm_sm / tr_sm.replace(0.0, np.nan)) * 100
    minus_di = (minus_dm_sm / tr_sm.replace(0.0, np.nan)) * 100
    plus_di = plus_di.fillna(0)
    minus_di = minus_di.fillna(0)
    dx = (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0.0, np.nan) * 100
    dx = dx.fillna(0)
    adx_14 = dx.rolling(14, min_periods=1).mean().fillna(0)
    
    # Stochastic
    low_14 = low.rolling(14, min_periods=1).min()
    high_14 = high.rolling(14, min_periods=1).max()
    stoch_k = (close - low_14) / (high_14 - low_14).replace(0.0, np.nan) * 100
    stoch_k = stoch_k.fillna(50)
    stoch_d = stoch_k.rolling(3, min_periods=1).mean().fillna(50)
    
    # CCI
    tp = (high + low + close) / 3
    sma_tp = tp.rolling(20, min_periods=1).mean()
    mad_tp = tp.rolling(20, min_periods=1).apply(lambda x: np.abs(x - x.mean()).mean(), raw=True)
    cci_20 = (tp - sma_tp) / (0.015 * mad_tp.replace(0.0, np.nan))
    cci_20 = cci_20.fillna(0)
    
    # VWAP
    vwap_20 = (close * volume).rolling(20, min_periods=1).sum() / volume.rolling(20, min_periods=1).sum().replace(0.0, np.nan)
    vwap_20 = vwap_20.fillna(close)

    # Chaikin Money Flow: signed volume pressure used by the sector heatmap.
    money_flow_multiplier = ((close - low) - (high - close)) / (high - low).replace(0.0, np.nan)
    money_flow_volume = money_flow_multiplier.fillna(0.0) * volume
    cmf_20 = (
        money_flow_volume.rolling(20, min_periods=1).sum()
        / volume.rolling(20, min_periods=1).sum().replace(0.0, np.nan)
    ).fillna(0.0)
    
    # ROC & Momentum & Volume indicators
    momentum_10 = close.diff(10).fillna(0.0)
    roc_12 = ((close - close.shift(12)) / close.shift(12).replace(0.0, np.nan) * 100).fillna(0.0)
    change_pct = (close.pct_change() * 100).fillna(0.0)
    vol_sma20 = volume.rolling(20, min_periods=1).mean().fillna(0.0)
    r_vol = (volume / vol_sma20.replace(0.0, np.nan)).fillna(1.0)
    
    # Build records for the last 5 days (returned for batch upsert)
    records = []
    calc_ts = dt.datetime.utcnow().isoformat()
    last_indices = df.index[-1:]
    for idx in last_indices:
        date_str = idx.strftime("%Y-%m-%d")
        
        # Calculate divergences at each date slice
        prices_slice = close.loc[:idx]
        rsi_slice = rsi_14.loc[:idx]
        macd_slice = macd.loc[:idx]
        stoch_slice = stoch_k.loc[:idx]
        
        rsi_div, rsi_str, rsi_per = _detect_single_divergence(prices_slice, rsi_slice, "RSI")
        macd_div, macd_str, macd_per = _detect_single_divergence(prices_slice, macd_slice, "MACD")
        stoch_div, stoch_str, stoch_per = _detect_single_divergence(prices_slice, stoch_slice, "STOCH")
        
        div_types = [rsi_div, macd_div, stoch_div]
        strengths = [rsi_str, macd_str, stoch_str]
        periods_list = [rsi_per, macd_per, stoch_per]
        
        dominant_type = "NONE"
        dominant_strength = 0.0
        dominant_periods = 0
        
        for d_t, d_s, d_p in zip(div_types, strengths, periods_list):
            if d_t != "NONE" and d_s > dominant_strength:
                dominant_type = d_t
                dominant_strength = d_s
                dominant_periods = d_p
                
        summary_desc = _build_divergence_summary(rsi_div, macd_div, stoch_div, dominant_strength, dominant_periods)
        
        record = {
            "symbol": symbol,
            "exchange": exchange,
            "date": date_str,
            "close": float(close.loc[idx]),
            "volume": int(volume.loc[idx]),
            "ema_20": float(ema_20.loc[idx]) if not pd.isna(ema_20.loc[idx]) else None,
            "ema_50": float(ema_50.loc[idx]) if not pd.isna(ema_50.loc[idx]) else None,
            "ema_200": float(ema_200.loc[idx]) if not pd.isna(ema_200.loc[idx]) else None,
            "sma_20": float(sma_20.loc[idx]) if not pd.isna(sma_20.loc[idx]) else None,
            "sma_50": float(sma_50.loc[idx]) if not pd.isna(sma_50.loc[idx]) else None,
            "sma_200": float(sma_200.loc[idx]) if not pd.isna(sma_200.loc[idx]) else None,
            "rsi_14": float(rsi_14.loc[idx]) if not pd.isna(rsi_14.loc[idx]) else None,
            "rsi_9": float(rsi_9.loc[idx]) if not pd.isna(rsi_9.loc[idx]) else None,
            "macd": float(macd.loc[idx]) if not pd.isna(macd.loc[idx]) else None,
            "macd_signal": float(macd_signal.loc[idx]) if not pd.isna(macd_signal.loc[idx]) else None,
            "macd_histogram": float(macd_hist.loc[idx]) if not pd.isna(macd_hist.loc[idx]) else None,
            "momentum_10": float(momentum_10.loc[idx]) if not pd.isna(momentum_10.loc[idx]) else None,
            "roc_12": float(roc_12.loc[idx]) if not pd.isna(roc_12.loc[idx]) else None,
            "atr_14": float(atr_14.loc[idx]) if not pd.isna(atr_14.loc[idx]) else None,
            "bb_upper": float(bb_upper.loc[idx]) if not pd.isna(bb_upper.loc[idx]) else None,
            "bb_middle": float(bb_middle.loc[idx]) if not pd.isna(bb_middle.loc[idx]) else None,
            "bb_lower": float(bb_lower.loc[idx]) if not pd.isna(bb_lower.loc[idx]) else None,
            "adx_14": float(adx_14.loc[idx]) if not pd.isna(adx_14.loc[idx]) else None,
            "plus_di": float(plus_di.loc[idx]) if not pd.isna(plus_di.loc[idx]) else None,
            "minus_di": float(minus_di.loc[idx]) if not pd.isna(minus_di.loc[idx]) else None,
            "stoch_k": float(stoch_k.loc[idx]) if not pd.isna(stoch_k.loc[idx]) else None,
            "stoch_d": float(stoch_d.loc[idx]) if not pd.isna(stoch_d.loc[idx]) else None,
            "vol_sma20": int(vol_sma20.loc[idx]) if not pd.isna(vol_sma20.loc[idx]) else None,
            "vwap_20": float(vwap_20.loc[idx]) if not pd.isna(vwap_20.loc[idx]) else None,
            "cmf_20": float(cmf_20.loc[idx]) if not pd.isna(cmf_20.loc[idx]) else None,
            "r_vol": float(r_vol.loc[idx]) if not pd.isna(r_vol.loc[idx]) else None,
            "cci_20": float(cci_20.loc[idx]) if not pd.isna(cci_20.loc[idx]) else None,
            "change_pct": float(change_pct.loc[idx]) if not pd.isna(change_pct.loc[idx]) else None,
            "rsi_divergence": rsi_div,
            "macd_divergence": macd_div,
            "stoch_divergence": stoch_div,
            "divergence_strength": float(dominant_strength),
            "divergence_periods": int(dominant_periods),
            "divergence_summary": summary_desc,
            "calculated_at": calc_ts
        }
        records.append(record)
    return records


def prune_technical_indicators_to_latest():
    """
    STRICT MAINTENANCE: Enforce exactly 1 single latest snapshot row per symbol in stock_technical_indicators.
    Deletes any older historical date rows so the table never accumulates duplicate date rows per stock.
    IMPORTANT: Paginates through the full table — Supabase default limit is 1000 rows.
    """
    try:
        # Paginate through ALL rows — don't rely on default 1000 limit
        all_rows = []
        page_size = 1000
        offset = 0
        while True:
            res = supabase.table("stock_technical_indicators").select("symbol, exchange, date").range(offset, offset + page_size - 1).execute()
            batch = res.data or []
            all_rows.extend(batch)
            if len(batch) < page_size:
                break
            offset += page_size

        if not all_rows:
            return

        from collections import defaultdict
        by_sym = defaultdict(list)
        for r in all_rows:
            by_sym[(r["symbol"], r.get("exchange", "EGX"))].append(r["date"])

        deleted_count = 0
        for (sym, ex), dates in by_sym.items():
            if len(dates) > 1:
                max_d = max(dates)
                try:
                    del_res = supabase.table("stock_technical_indicators").delete().eq("symbol", sym).eq("exchange", ex).lt("date", max_d).execute()
                    deleted_count += len(del_res.data or [])
                except Exception as del_err:
                    print(f"[PRUNE] Failed to prune old dates for {sym}: {del_err}")

        if deleted_count > 0:
            print(f"[PRUNE] Cleaned up {deleted_count} older date rows from stock_technical_indicators.")
        else:
            print(f"[PRUNE] Table is clean — {len(by_sym)} symbols, each with exactly 1 row.")
    except Exception as e:
        print(f"[PRUNE] Indicator table pruning error: {e}")



def _batch_upsert_indicators(all_records: List[Dict[str, Any]], batch_size: int = 200):
    """Upsert indicator records in large batches to minimize HTTP requests."""
    if not all_records:
        return
    failed_records = []
    for i in range(0, len(all_records), batch_size):
        batch = all_records[i:i + batch_size]
        try:
            # Read scores per exchange; never delete before a confirmed upsert.
            existing_scores = {}
            unavailable_exchanges = set()
            for ex in {r.get("exchange") for r in batch}:
                if not ex:
                    unavailable_exchanges.add(ex)
                    continue
                symbols = list({r["symbol"] for r in batch if r.get("exchange") == ex})
                try:
                    res = (supabase.table("stock_technical_indicators")
                           .select("symbol,exchange,date,close,volume,king_ai_score,egx_ai_score")
                           .eq("exchange",ex).in_("symbol",symbols)
                           .order("date",desc=True).limit(1000).execute())
                    for row in res.data or []:
                        existing_scores.setdefault((ex, row["symbol"], str(row.get("date"))[:10]), row)
                except Exception as e_score:
                    unavailable_exchanges.add(ex)
                    print(f"[INDICATORS] Score preservation read failed for {ex}: {type(e_score).__name__}")
            for rec in batch:
                if rec.get("exchange") in unavailable_exchanges:
                    failed_records.append((rec.get("exchange"),rec.get("symbol")))
            batch = [rec for rec in batch if rec.get("exchange") not in unavailable_exchanges]
            if not batch:
                continue
            for rec in batch:
                previous = existing_scores.get((rec.get("exchange"), rec.get("symbol"), str(rec.get("date"))[:10]), {})
                # A score belongs to the observed session and price/volume, not
                # to the symbol forever. Do not carry yesterday's probability
                # into a newly dated indicator record (or a changed quote).
                same_quote = (previous.get("close") is not None and previous.get("volume") is not None
                              and previous.get("close") == rec.get("close")
                              and previous.get("volume") == rec.get("volume"))
                for key in ("king_ai_score", "egx_ai_score"):
                    if rec.get(key) is None:
                        rec[key] = previous.get(key) if same_quote else None
            supabase.table("stock_technical_indicators").upsert(batch).execute()
        except Exception as e:
            print(f"[INDICATORS] Batch upsert failed for batch {i//batch_size}: {e}")
            for rec in batch:
                try:
                    supabase.table("stock_technical_indicators").upsert(rec).execute()
                except Exception as e2:
                    failed_records.append((rec.get("exchange"),rec.get("symbol")))
                    print(f"[INDICATORS] Individual upsert failed for {rec.get('symbol')}: {e2}")

    # Enforce strict 1-row-per-stock constraint across entire table
    prune_technical_indicators_to_latest()
    if failed_records:
        raise RuntimeError(f"{len(failed_records)} indicator rows failed to upsert; prior rows retained")


def _fetch_technical_snapshot(symbol: str, exchange: str) -> dict:
    """Fetch latest technical indicators for smart evaluation."""
    try:
        t_res = (
            supabase.table("stock_technical_indicators")
            .select("rsi_14,adx_14,ema_50,ema_200,volume,change_pct,macd,macd_signal,vol_sma20")
            .eq("symbol", symbol)
            .eq("exchange", exchange)
            .order("date", desc=True)
            .limit(1)
            .execute()
        )
        if t_res.data:
            row = t_res.data[0]
            return {
                "rsi": float(row.get("rsi_14", 50)),
                "adx": float(row.get("adx_14", 25)),
                "ema_50": float(row.get("ema_50", 0)),
                "ema_200": float(row.get("ema_200", 0)),
                "volume": int(row.get("volume", 0)),
                "change_pct": float(row.get("change_pct", 0)),
                "macd": float(row.get("macd", 0) or 0),
                "macd_signal": float(row.get("macd_signal", 0) or 0),
                "vol_sma20": float(row.get("vol_sma20", 0) or 0),
            }
    except Exception as e:
        print(f"[SMART_EVAL] Error fetching indicators for {symbol}: {e}")
    return {"rsi": 50, "adx": 25, "ema_50": 0, "ema_200": 0, "volume": 0, "change_pct": 0, "macd": 0, "macd_signal": 0, "vol_sma20": 0}


def _telegram_delivery_project_allowed() -> bool:
    """Only the configured production Supabase project may publish recommendations."""
    expected_ref = os.getenv("TELEGRAM_RECOMMENDATIONS_PROJECT_REF", "gfcmaxbtscmizsakarvc").strip().lower()
    supabase_url = (os.getenv("SUPABASE_URL") or os.getenv("NEXT_PUBLIC_SUPABASE_URL") or "").strip().lower()
    if not expected_ref or not supabase_url:
        return False
    try:
        return urllib.parse.urlparse(supabase_url).hostname == f"{expected_ref}.supabase.co"
    except ValueError:
        return False


def _has_valid_telegram_event_claim(event_client: Any, event_id: Optional[str], claim_token: Optional[str], allowed_types: Set[str]) -> bool:
    if not _telegram_delivery_project_allowed():
        print("[TELEGRAM] Recommendation send blocked: Supabase project is not the configured production project.")
        return False
    from api.recommendation_events import verify_event_delivery_claim
    valid = verify_event_delivery_claim(event_client, event_id, claim_token, allowed_types)
    if not valid:
        print(f"[TELEGRAM] Recommendation send blocked: invalid or missing durable event claim ({event_id}).")
    return valid


def _adjustment_change_pct(adjustment: Dict[str, Any]) -> float:
    """Return the largest absolute target/stop change represented by an adjustment."""
    changes: List[float] = []
    for old_key, new_key in (("old_target", "new_target"), ("old_stop", "new_stop")):
        try:
            old_value = float(adjustment.get(old_key))
            new_value = float(adjustment.get(new_key))
        except (TypeError, ValueError):
            continue
        if old_value:
            changes.append(abs((new_value - old_value) / old_value) * 100.0)
    return max(changes, default=0.0)


def _send_telegram_adjustment(
    symbol: str,
    exchange: str,
    adjustment: dict,
    *,
    event_id: Optional[str] = None,
    claim_token: Optional[str] = None,
    event_client: Any = None,
    recommendation_id: Any = None,
):
    """Send the complete adjustment to VIP and a masked material teaser to Free."""
    if not _telegram_recommendation_writes_enabled():
        return False
    if not _has_valid_telegram_event_claim(event_client, event_id, claim_token, {"target_or_stop_adjusted"}):
        return False
    try:
        adj_type = adjustment.get("type", "adjustment")
        emoji_map = {
            "target_raised": "🎯📈",
            "target_lowered": "🎯📉",
            "stop_raised": "🛡️📈",
            "stop_lowered": "🛡️📉",
            "trend_weakening": "⚠️📉",
            "trend_strengthening": "🚀📈",
            "acceleration_breakout": "🚀⚡",
            "corporate_action_rebase": "🏛️🔧",
        }
        emoji = emoji_map.get(adj_type, "📊")
        web_origin = get_web_origin()
        currency = "SAR" if str(exchange or "").upper() in {"TADAWUL", "TASI", "SA", "SR"} else "EGP"

        reason_ar = adjustment.get('reason_ar', adj_type)

        # The free channel receives only an upgrade notice for material moves;
        # never disclose the symbol, price, or target/stop values there. The
        # threshold is based on the actual target/stop change, not the stock's
        # current unrealised return. For public corporate-action price rebases,
        # publish the transparent level adjustment to both Free and VIP.
        material_change_pct = _adjustment_change_pct(adjustment)
        if adj_type != "corporate_action_rebase" and material_change_pct > 25:
            free_msg = (
                "📢 *إعلان: تحديث جوهري على إحدى التوصيات*\n"
                f"تم تعديل مستوى التوصية بنسبة تتجاوز `{material_change_pct:.1f}%`، "
                "والتفاصيل الكاملة متاحة حصرياً في قناة VIP.\n"
                f"🔗 اشترك الآن: {telegram_tracked_url('/pricing', 'tg_adjustment')}"
            )
            _notify_free_telegram(free_msg, "material_adjustment_teaser")

        header_title = (
            "*تحديث تلقائي لمستويات التوصية بعد حدث رأسمالي / تقسيم*"
            if adj_type == "corporate_action_rebase"
            else "*تحديث ذكي على التوصية* 🔧"
        )
        msg = (
            f"{emoji} {header_title}\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"💎 *السهم:* `{symbol}.{exchange}`\n"
            f"📌 {reason_ar}\n"
            f"💰 *السعر الحالي:* `{adjustment.get('current_price', '—')}` {currency}\n"
        )
        if adjustment.get("old_entry") and adjustment.get("new_entry"):
            try:
                old_e = float(adjustment["old_entry"])
                new_e = float(adjustment["new_entry"])
                msg += f"📈 *سعر الدخول:* `{old_e:.6g}` ➜ `{new_e:.6g}` {currency}\n"
            except (TypeError, ValueError):
                msg += f"📈 *سعر الدخول:* `{adjustment['old_entry']}` ➜ `{adjustment['new_entry']}` {currency}\n"
        if adjustment.get("old_target") and adjustment.get("new_target"):
            try:
                old_t = float(adjustment["old_target"])
                new_t = float(adjustment["new_target"])
                raise_pct = ((new_t - old_t) / old_t) * 100 if old_t > 0 else 0.0
                msg += f"🎯 *الهدف الأول:* `{old_t:.6g}` ➜ `{new_t:.6g}` {currency} (`{raise_pct:+.1f}%`)\n"
                if adj_type != "corporate_action_rebase":
                    msg += f"🚀 *الهدف الثاني:* `{round(new_t * 1.10, 2):.2f}` {currency}\n"
            except (TypeError, ValueError):
                msg += f"🎯 *الهدف الأول:* `{adjustment['old_target']}` ➜ `{adjustment['new_target']}` {currency}\n"
        if adjustment.get("old_stop") and adjustment.get("new_stop"):
            msg += f"🛡️ *وقف الخسارة:* `{adjustment['old_stop']}` ➜ `{adjustment['new_stop']}` {currency}\n"

        if adj_type != "corporate_action_rebase":
            msg += f"\n📊 RSI: `{adjustment.get('rsi', '—')}` | ADX: `{adjustment.get('adx', '—')}`\n"
        msg += f"📈 *العائد الحالي:* `{adjustment.get('pl_pct', '—')}`%\n"
        msg += f"━━━━━━━━━━━━━━━━━━━━\n"
        msg += f"🔗 رابط المنصة: {web_origin}/scanner/backtests?tab=bots\n"

        push_context = ({"recommendation_id": recommendation_id, "recommendation_exchange": exchange}
                        if recommendation_id is not None else {})
        if adj_type == "corporate_action_rebase":
            free_outcome = _notify_free_telegram(msg, "recommendation_adjustment", **push_context)
            vip_outcome = _notify_central_telegram(msg, "recommendation_adjustment", **push_context)
            combined_receipts = list(getattr(vip_outcome, "receipts", []) or []) + list(
                getattr(free_outcome, "receipts", []) or []
            )
            return TelegramNotificationOutcome(
                bool(vip_outcome) and bool(free_outcome),
                receipts=combined_receipts,
            )

        return _notify_central_telegram(msg, "recommendation_adjustment", **push_context)

    except Exception as e:
        print(f"[SMART_EVAL] Telegram notification failed: {e}")
        return False


def _telegram_recommendation_writes_enabled() -> bool:
    from api.recommendation_events import telegram_recommendations_read_only
    return not telegram_recommendations_read_only()


def _rollback_recommendation_change(recommendation_id: Any, expected_status: str, old_row: dict, failed_version: Optional[str] = None) -> bool:
    """Best-effort compensation when lifecycle event persistence fails."""
    restore = {
        key: old_row.get(key)
        for key in (
            "status", "entry_price", "exit_price", "last_close", "profit_loss_pct", "target_price",
            "stop_loss", "adjustments", "top_reasons", "features", "updated_at", "rich_details",
        )
        if key in old_row
    }
    try:
        (
            supabase.table("scan_results")
            .update(restore)
            .eq("id", recommendation_id)
            .eq("status", expected_status)
            .eq("updated_at", failed_version or old_row.get("updated_at"))
            .execute()
        )
        verify = (
            supabase.table("scan_results")
            .select("id,status,updated_at,entry_price,exit_price,last_close,profit_loss_pct,target_price,stop_loss")
            .eq("id", recommendation_id)
            .eq("status", expected_status)
            .eq("updated_at", restore.get("updated_at"))
            .execute()
        )
        rows = getattr(verify, "data", None) or []
        if not rows:
            return False
        row = rows[0]
        return all(row.get(key) == restore.get(key) for key in ("status", "updated_at", "entry_price", "exit_price", "last_close", "profit_loss_pct", "target_price", "stop_loss"))
    except Exception as error:
        print(f"[EVALUATE] Lifecycle compensation failed for {recommendation_id}: {error}")
        return False


def _send_telegram_exit(
    symbol: str,
    exchange: str,
    entry_price: float,
    exit_price: float,
    pl_pct: float,
    status: str,
    created_at: str = "",
    *,
    exit_reason: Optional[str] = None,
    closed_on: Optional[str] = None,
    corporate_action: Optional[dict] = None,
    event_id: Optional[str] = None,
    claim_token: Optional[str] = None,
    event_client: Any = None,
    recommendation_id: Any = None,
):
    """Send recommendation closures to both VIP and the Free channel."""
    if not _telegram_recommendation_writes_enabled():
        return False
    if not _has_valid_telegram_event_claim(event_client, event_id, claim_token, {"recommendation_closed", "recommendation_stale"}):
        return False
    try:
        web_origin = get_web_origin()
        actual_day = closed_on or dt.datetime.now(dt.timezone.utc).date().isoformat()
        if exit_reason == "corporate_action_adjustment":
            ca = corporate_action if isinstance(corporate_action, dict) else {}
            currency = "SAR" if str(exchange or "").upper() in {"TADAWUL", "TASI", "SA", "SR"} else "EGP"
            prior_val = float(ca.get("prior_close") or exit_price or entry_price)
            after_raw = ca.get("close") if ca.get("close") is not None else ca.get("open")
            after_line = ""
            if after_raw is not None:
                after_val = float(after_raw)
                chg_val = ca.get("change_pct")
                if chg_val is None and prior_val > 0:
                    chg_val = ((after_val / prior_val) - 1.0) * 100.0
                if chg_val is not None:
                    after_line = f"📉 *أول سعر بعد الحدث:* `{after_val:.6g}` {currency} (`{float(chg_val):+.2f}%`)\n"
                else:
                    after_line = f"📉 *أول سعر بعد الحدث:* `{after_val:.6g}` {currency}\n"
            msg = (
                "🏛️ *إلغاء تقني لتوصية — حدث رأسمالي* 🛡️\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                f"💎 *السهم:* `{symbol}.{exchange}`\n"
                "📌 *النتيجة:* إلغاء واستبعاد من سجل الأداء (0.00%)\n"
                f"📅 *تاريخ الحدث:* `{ca.get('day') or actual_day}`\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                f"📈 *سعر الدخول:* `{entry_price:.6g}` {currency}\n"
                f"⚖️ *السعر قبل الحدث:* `{prior_val:.6g}` {currency}\n"
                f"{after_line}"
                "━━━━━━━━━━━━━━━━━━━━\n"
                "📝 الفجوة السعرية ناتجة عن تعديل السعر المرجعي "
                "(حق اكتتاب/تجزئة/أسهم منحة/تخفيض رأس مال) "
                "وليست هبوطاً سوقياً أو ضرباً لوقف الخسارة.\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                f"🔗 رابط سجل الصفقات: {web_origin}/scanner/backtests?tab=bots"
            )
            return _notify_central_telegram(msg, "recommendation_exit")

        emoji = "🎉" if status == "win" else ("🧹" if status == "stale" else "🛡️")
        reason_labels = {
            "target_hit": ("تحقيق الهدف", "Target hit"),
            "stop_hit": ("تنفيذ الوقف", "Stop executed"),
            "time_exit": ("انتهاء مدة الاحتفاظ", "Holding period ended"),
            "sector_distribution_exit": ("تصفية بسبب خروج السيولة من القطاع وهبوط المؤشرات", "Sector liquidity outflow during broad-market decline"),
        }
        status_text_ar, status_text_en = reason_labels.get(exit_reason, (
            "إغلاق بربح" if status == "win" else ("بيانات قديمة / سهم غير نشط" if status == "stale" else "إغلاق بخسارة"),
            "Closed with profit" if status == "win" else ("Stale / Inactive" if status == "stale" else "Closed with loss"),
        ))

        pl_sign = "+" if pl_pct > 0 else ""

        duration_line = ""
        if created_at:
            try:
                start = dt.datetime.fromisoformat(str(created_at).replace("Z", ""))
                end = dt.datetime.fromisoformat(closed_on) if closed_on else dt.datetime.utcnow()
                days_held = max((end - start).days, 0)
                if days_held > 0:
                    duration_line = f"⏱️ *مدة الصفقة:* `{days_held}` يوم\n"
            except Exception:
                pass

        late_notice = (f"⚠️ *تصحيح متابعة متأخر:* تحقق شرط الإغلاق في جلسة `{actual_day}`؛ هذا إشعار تصحيح اليوم، وليس خروجًا جديدًا اليوم.\n"
                       if closed_on and closed_on < dt.datetime.now(dt.timezone.utc).date().isoformat() else "")
        promo_hook = ""
        if status == "win" or exit_reason == "target_hit":
            from api.payment_common import format_pro_cta_sentence

            promo_hook = (
                "\n━━━━━━━━━━━━━━━━━━━━\n"
                "🔥 *الصفقة دي وصلت لمشتركي VIP لحظياً وقت انطلاق السهم!*\n"
                f"{format_pro_cta_sentence(is_html=False)}\n"
                f"👉 {telegram_tracked_url('/pricing', 'tg_exit')}"
            )

        msg = (
            f"{emoji} *إغلاق توصية / Trade Closed* 🏁\n"
            f"{late_notice}"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"💎 *السهم:* `{symbol}.{exchange}`\n"
            f"📌 *النتيجة:* {status_text_ar} ({status_text_en})\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"📈 *سعر الدخول:* `{entry_price:.6g}` EGP\n"
            f"🏁 *سعر الخروج:* `{exit_price:.6g}` EGP\n"
            f"📊 *العائد قبل التكاليف:* `{pl_sign}{pl_pct:.2f}%`\n"
            f"{duration_line}"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"🔗 رابط سجل الصفقات: {web_origin}/scanner/backtests?tab=bots"
            f"{promo_hook}"
        )

        push_context = (
            {"recommendation_id": recommendation_id, "recommendation_exchange": exchange}
            if recommendation_id is not None and status in {"win", "loss"} else {}
        )
        return _notify_central_telegram(msg, "recommendation_exit", **push_context)

    except Exception as e:
        print(f"[SMART_EVAL] Telegram exit notification failed for {symbol}: {e}")
        return False


def retry_pending_recommendation_telegram_events(limit: int = 10) -> int:
    """Retry failed recommendation notifications after DB state is durable."""
    from api.recommendation_events import claim_pending_telegram_events, update_telegram_delivery

    sent = 0
    for event in claim_pending_telegram_events(supabase, limit=limit):
        event_id = event.get("id")
        claim_token = event.get("retry_claim_token")
        old_values = event.get("old_values") or {}
        new_values = event.get("new_values") or {}
        symbol = old_values.get("symbol") or new_values.get("symbol")
        exchange = old_values.get("exchange") or new_values.get("exchange") or "EGX"
        if not symbol:
            update_telegram_delivery(supabase, event_id, success=False, error="Missing symbol in event snapshot", attempts_already_claimed=True, claim_token=claim_token)
            continue

        event_type = event.get("event_type")
        if event_type in {"recommendation_closed", "recommendation_stale"}:
            entry = float(old_values.get("entry_price") or 0)
            exit_price = float(event.get("price_at_event") or new_values.get("exit_price") or entry)
            pl_pct = float(new_values.get("profit_loss_pct") or old_values.get("profit_loss_pct") or 0)
            status = str(new_values.get("status") or ("stale" if event_type == "recommendation_stale" else "loss"))
            delivered = _send_telegram_exit(
                symbol, exchange, entry, exit_price, pl_pct, status, old_values.get("created_at", ""),
                exit_reason=((new_values.get("rich_details") or {}).get("evaluation") or {}).get("exit_reason"),
                closed_on=((new_values.get("rich_details") or {}).get("evaluation") or {}).get("closed_on"),
                corporate_action=((new_values.get("rich_details") or {}).get("evaluation") or {}).get("corporate_action"),
                event_id=event_id, claim_token=claim_token, event_client=supabase,
                recommendation_id=event.get("recommendation_id"),
            )
        elif event_type == "target_or_stop_adjusted":
            adjustment_type = str((event.get("new_values") or {}).get("adjustment_type") or "target_raised")
            adjustment = {
                "type": adjustment_type,
                "reason_ar": "إعادة إرسال تحديث التوصية",
                "old_entry": old_values.get("entry_price"),
                "new_entry": new_values.get("entry_price"),
                "old_target": old_values.get("target_price"),
                "new_target": new_values.get("target_price"),
                "old_stop": old_values.get("stop_loss"),
                "new_stop": new_values.get("stop_loss"),
                "current_price": event.get("price_at_event"),
                "pl_pct": new_values.get("profit_loss_pct") or old_values.get("profit_loss_pct"),
            }
            saved_adjustments = new_values.get("adjustments") or []
            if isinstance(saved_adjustments, list) and saved_adjustments:
                typed = [a for a in saved_adjustments if isinstance(a, dict) and a.get("type") == adjustment_type]
                chosen = typed[-1] if typed else (saved_adjustments[-1] if isinstance(saved_adjustments[-1], dict) else None)
                if chosen:
                    adjustment.update(chosen)
            delivered = _send_telegram_adjustment(
                symbol, exchange, adjustment,
                event_id=event_id, claim_token=claim_token, event_client=supabase,
                recommendation_id=event.get("recommendation_id"),
            )
        else:
            update_telegram_delivery(supabase, event_id, success=False, error=f"Unsupported event type: {event_type}", attempts_already_claimed=True, claim_token=claim_token)
            continue

        update_telegram_delivery(supabase, event_id, success=delivered, error=None if delivered else "Telegram send failed", attempts_already_claimed=True, claim_token=claim_token)
        sent += int(bool(delivered))
    return sent


def generate_weekly_performance_report(trigger: str = "manual", chat_id: Optional[str] = None):
    """
    Calculate performance statistics for closed recommendations in the last 7 days
    and broadcast the report to all 'stock_score' subscribers (or send to a specific chat_id).
    """
    try:
        if not _should_send_weekly_report(trigger):
            print(f"[WEEKLY_REPORT] Skipped: scheduled Sunday only (trigger={trigger}).")
            return
        if not _telegram_recommendation_writes_enabled():
            print("[WEEKLY_REPORT] Telegram recommendation delivery is read-only/disabled.")
            return
        print("[WEEKLY_REPORT] Starting weekly performance report generation...")
        seven_days_ago = (dt.datetime.utcnow() - dt.timedelta(days=7)).isoformat()
        
        # Fetch closed recommendations in last 7 days
        res = (
            supabase.table("scan_results")
            .select("symbol, exchange, entry_price, exit_price, profit_loss_pct, status, updated_at")
            .in_("status", ["win", "loss"])
            .eq("is_public", True)
            .or_("model_name.is.null,model_name.neq.manual_reviewed")
            .gte("updated_at", seven_days_ago)
            .execute()
        )
        
        closed_recs = res.data or []
        total_closed = len(closed_recs)
        
        # Calculate stats
        win_count = sum(1 for r in closed_recs if r.get("status") == "win")
        win_rate = (win_count / total_closed * 100) if total_closed > 0 else 0.0
        
        total_pnl = sum(float(r.get("profit_loss_pct") or 0.0) for r in closed_recs)
        avg_pnl = (total_pnl / total_closed) if total_closed > 0 else 0.0
        
        best_trade = None
        worst_trade = None
        
        if closed_recs:
            # Sort by profit_loss_pct
            sorted_recs = sorted(closed_recs, key=lambda x: float(x.get("profit_loss_pct") or 0.0))
            worst_trade = sorted_recs[0]
            best_trade = sorted_recs[-1]
            
        # Fetch current active/open recommendations (top 5 by creation date or precision)
        open_res = (
            supabase.table("scan_results")
            .select("symbol, exchange, entry_price, last_close, profit_loss_pct, precision, created_at")
            .eq("status", "open")
            .eq("is_public", True)
            .or_("model_name.is.null,model_name.neq.manual_reviewed")
            .order("created_at", desc=True)
            .limit(5)
            .execute()
        )
        open_recs = open_res.data or []
        
        # Format active positions list
        active_lines = []
        for r in open_recs:
            sym = r["symbol"]
            ex = r.get("exchange", "EGX")
            ep = float(r.get("entry_price") or 0.0)
            cp = float(r.get("last_close") or ep)
            pnl = float(r.get("profit_loss_pct") or 0.0)
            score = round(float(r.get("precision") or 0.5) * 10)
            icon = "🟢" if pnl >= 0 else "🔴"
            active_lines.append(
                f"▪️ *{sym}.{ex}* | دخول: `{ep:.2f}` | حالي: `{cp:.2f}` ({icon} `{pnl:+.2f}%` | التقييم: `{score}/10`)"
            )
        active_positions_str = "\n".join(active_lines) if active_lines else "▫️ لا توجد توصيات مفتوحة حالياً."
        
        # Format the best and worst trade strings
        best_str = "—"
        if best_trade:
            best_str = f"*{best_trade['symbol']}.{best_trade.get('exchange', 'EGX')}* بمكسب `{float(best_trade['profit_loss_pct']):+.2f}%` 🚀"
            
        worst_str = "—"
        if worst_trade:
            worst_str = f"*{worst_trade['symbol']}.{worst_trade.get('exchange', 'EGX')}* بخسارة `{float(worst_trade['profit_loss_pct']):+.2f}%` 🛡️"
            
        # Date strings for title
        start_date_str = (dt.datetime.utcnow() - dt.timedelta(days=7)).strftime("%Y-%m-%d")
        end_date_str = dt.datetime.utcnow().strftime("%Y-%m-%d")
        
        web_origin = get_web_origin()
        
        # Build the final message
        msg = (
            f"📊 *التقرير الأسبوعي للأداء / Weekly Report* 📊\n"
            f"📅 *الفترة:* من `{start_date_str}` إلى `{end_date_str}`\n"
            f"━━━━━━━━━━━━━━━━━━━━\n\n"
            f"📈 *نتائج سجل المنصة، وليست أداء إشارات تليجرام المؤكدة:*\n"
            f"▪️ *الصفقات المغلقة:* `{total_closed}` صفقة\n"
            f"▪️ *نسبة النجاح (Win Rate):* `{win_rate:.1f}%` 🎯\n"
            f"▪️ *متوسط العائد لكل صفقة:* `{avg_pnl:+.2f}%`\n"
            f"▪️ *العائد التراكمي الإجمالي:* `{total_pnl:+.2f}%`\n\n"
            f"🏆 *أفضل صفقة (Best Trade):*\n"
            f"▫️ {best_str}\n\n"
            f"📉 *أسوأ صفقة (Worst Trade):*\n"
            f"▫️ {worst_str}\n\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"💼 *توصيات مفتوحة حالياً (آخر 5) / Active Positions:*\n"
            f"{active_positions_str}\n\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"🔗 *لمتابعة الصفقات والتقارير الفنية الكاملة:*\n"
            f"👉 رابط المنصة: {web_origin}/scanner/backtests?tab=bots\n"
        )
        
        # Same text as a website report so the app notification opens it.
        if not chat_id:
            try:
                from api.telegram_reports import save_telegram_report
                save_telegram_report(supabase, "weekly", end_date_str, msg)
            except Exception as save_exc:
                print(f"[WEEKLY_REPORT] Website report save failed ({type(save_exc).__name__})")

        # Delivery
        if chat_id:
            from api.telegram_bot import get_telegram_bot
            bot = get_telegram_bot()
            if bot:
                bot.send_notification(msg, chat_id=chat_id)
                print(f"[WEEKLY_REPORT] Sent report on-demand to chat_id: {chat_id}")
        else:
            _notify_vip_telegram(msg, "weekly_performance_report")
            free_msg = (
                f"📊 *ملخص سجل المنصة — لا يقيس إشارات تليجرام المؤكدة*\n"
                f"📅 `{start_date_str}` → `{end_date_str}`\n\n"
                f"▪️ الصفقات المغلقة: `{total_closed}`\n"
                f"▪️ نسبة النجاح: `{win_rate:.1f}%`\n"
                f"▪️ متوسط العائد: `{avg_pnl:+.2f}%`"
            )
            _notify_free_telegram(free_msg, "weekly_performance_report_free")
            print("[WEEKLY_REPORT] Broadcasted weekly report to all stock_score subscribers.")
            
    except Exception as e:
        print(f"[WEEKLY_REPORT] Error generating report: {e}")
        import traceback
        traceback.print_exc()


class TelegramNotificationOutcome:
    """Boolean-compatible delivery result with Telegram post receipts."""

    def __init__(self, delivered: bool, receipts: Optional[List[dict]] = None, error: Optional[dict] = None):
        self.delivered = bool(delivered)
        self.receipts = receipts or []
        self.error = error

    def __bool__(self) -> bool:
        return self.delivered


_VIP_TELEGRAM_SERVICE_TYPES = frozenset({
    "daily_recommendations",
    "daily_recommendations_manual",
    "recommendation_adjustment",
    "recommendation_exit_vip",
    "weekly_performance_report",
    "daily_market_outlook_vip",
    "short_swings_vip_entry",
    "short_swings_vip_exit",
    "short_swings_vip_update",
})

_FREE_TELEGRAM_SERVICE_TYPES = frozenset({
    "recommendation_exit",
    "weekly_performance_report_free",
    "free_summary",
    "daily_market_outlook_free",
    "short_swings_free_teaser",
    "short_swings_free_exit",
})

def _resolve_vip_chat_target() -> str:
    from api.plan_limits import telegram_pro_channel_target

    # VIP traffic must never fall back to a public/recommendations target.
    # A missing destination is safer as an explicit failed delivery than a
    # successful post to the free channel.
    return str(telegram_pro_channel_target() or "").strip()


def _format_telegram_delivery_error(bot: Any) -> str:
    err = bot.get_last_delivery_error() if bot else None
    if not err:
        return "no Telegram API response captured"
    code = err.get("error_code")
    desc = err.get("description") or err
    return f"error_code={code} description={desc}"


def _deliver_telegram_message(message: str, chat_id: str, service_type: str, channel_label: str, *, managed_delivery: bool = False, recommendation_id: Any = None, recommendation_exchange: Optional[str] = None) -> TelegramNotificationOutcome:
    if not chat_id:
        print(f"[{channel_label}] Missing chat target for {service_type}.")
        return TelegramNotificationOutcome(False, error={"error_code": 400, "description": "Missing target"})
    try:
        from api.telegram_bot import get_telegram_bot

        bot = get_telegram_bot()
        if not bot:
            print(f"[{channel_label}] No Telegram bot instance found for {service_type}.")
            return TelegramNotificationOutcome(False, error={"error_code": 400, "description": "Missing bot"})

        delivery_options = {"retry_failed": False, "mirror_to_vip": False} if managed_delivery else {}
        delivered = bot.send_notification(message, chat_id=str(chat_id), wait_for_delivery=True, **delivery_options)
        receipts = bot.get_last_delivery_receipts()
        error = bot.get_last_delivery_error() if not delivered else None
        if delivered:
            print(f"[{channel_label}] Delivered {service_type} to {chat_id} receipts={receipts}")
            try:
                from api.artoro_native_push import notify_from_telegram_delivery
                context = ({"recommendation_id": recommendation_id, "recommendation_exchange": recommendation_exchange}
                           if recommendation_id is not None else {})
                notify_from_telegram_delivery(supabase, message, service_type, channel_label, **context)
            except Exception as push_exc:
                print(f"[{channel_label}] Android push mirror failed ({type(push_exc).__name__})")
        else:
            print(
                f"[{channel_label}] Failed {service_type} to {chat_id}: "
                f"{_format_telegram_delivery_error(bot)}"
            )
        return TelegramNotificationOutcome(delivered, receipts, error)
    except Exception as exc:
        print(f"[{channel_label}] {service_type} notification error: {exc}")
        return TelegramNotificationOutcome(False, error={"description": type(exc).__name__})


def _notify_free_telegram(message: str, service_type: str = "free_summary", *, managed_delivery: bool = False, recommendation_id: Any = None, recommendation_exchange: Optional[str] = None):
    """Send the allowed free-channel content with the VIP upgrade footer."""
    from api.plan_limits import telegram_free_channel_target

    web_origin = get_web_origin()
    free_footer = (
        "━━━━━━━━━━━━━━━━━━━━\n"
        "📢 *إعلان Pro:* كل الإشارات الفنية وتعديلاتها والتفاصيل الكاملة تصل فوراً إلى قناة المشتركين.\n"
        "القناة المجانية تعرض الإغلاقات والملخص الأسبوعي والإعلانات المهمة فقط.\n"
        "⚠️ تنويه: إشارات مؤتمتة لأغراض الدراسة والبحث فقط وليست توصيات استثمارية.\n"
        f"🔗 التفاصيل والاشتراك: {telegram_tracked_url('/pricing', 'tg_free_summary')}"
    )
    message_with_footer = message.rstrip()
    if "كل الإشارات الفنية وتعديلاتها والتفاصيل الكاملة تصل" not in message_with_footer:
        message_with_footer = f"{message_with_footer}\n\n{free_footer}"

    outcome = _deliver_telegram_message(
        message_with_footer,
        telegram_free_channel_target(),
        service_type,
        "TELEGRAM_FREE",
        managed_delivery=managed_delivery,
        **({"recommendation_id": recommendation_id, "recommendation_exchange": recommendation_exchange}
           if recommendation_id is not None else {}),
    )
    return outcome


def _notify_vip_telegram(message: str, service_type: str = "vip", *, managed_delivery: bool = False, recommendation_id: Any = None, recommendation_exchange: Optional[str] = None) -> TelegramNotificationOutcome:
    """Send complete recommendations, updates, closures, and reports to VIP."""
    return _deliver_telegram_message(
        message,
        _resolve_vip_chat_target(),
        service_type,
        "VIP_NOTIFY",
        managed_delivery=managed_delivery,
        **({"recommendation_id": recommendation_id, "recommendation_exchange": recommendation_exchange}
           if recommendation_id is not None else {}),
    )


def _notify_subscribers_for_symbol(symbol: str, exchange: str, message: str):
    """Send notification to all users subscribed to bots that track this symbol."""
    pass # Disabled: channel publication is handled by the central VIP/Free policy.


def _notify_service_subscribers(service_type: str, message: str):
    """Route service/recommendation notifications through the channel policy."""
    _notify_central_telegram(message, service_type)


def _notify_central_telegram(message: str, service_type: str = "central", *, recommendation_id: Any = None, recommendation_exchange: Optional[str] = None):
    """Route Telegram notifications to VIP or free channels by service type."""
    if not _telegram_recommendation_writes_enabled():
        print(f"[CENTRAL_NOTIFY] Blocked {service_type} while recommendation delivery is read-only.")
        return False

    is_internal_report = service_type.endswith(("_digest", "_job_report", "_run_report", "similarity_report"))
    if service_type.startswith("step_failure") or service_type in {"central", "system_log"} or is_internal_report:
        print(f"[CENTRAL_NOTIFY] Blocked internal ops message ({service_type}).")
        return False

    if service_type == "recommendation_exit":
        context = ({"recommendation_id": recommendation_id, "recommendation_exchange": recommendation_exchange}
                   if recommendation_id is not None else {})
        vip_outcome = _notify_vip_telegram(message, "recommendation_exit_vip", **context)
        free_outcome = _notify_free_telegram(message, service_type, **context)
        combined_receipts = list(getattr(vip_outcome, "receipts", []) or []) + list(
            getattr(free_outcome, "receipts", []) or []
        )
        return TelegramNotificationOutcome(
            bool(vip_outcome) and bool(free_outcome),
            receipts=combined_receipts,
        )

    if service_type == "market_buy_hold":
        vip_outcome = _notify_vip_telegram(message, service_type)
        free_outcome = _notify_free_telegram(message, service_type)
        combined_receipts = list(getattr(vip_outcome, "receipts", []) or []) + list(
            getattr(free_outcome, "receipts", []) or []
        )
        return TelegramNotificationOutcome(
            bool(vip_outcome) and bool(free_outcome),
            receipts=combined_receipts,
        )

    context = ({"recommendation_id": recommendation_id, "recommendation_exchange": recommendation_exchange}
               if service_type == "recommendation_adjustment" and recommendation_id is not None else {})
    if service_type in _FREE_TELEGRAM_SERVICE_TYPES:
        return _notify_free_telegram(message, service_type, **context)

    if service_type in _VIP_TELEGRAM_SERVICE_TYPES:
        return _notify_vip_telegram(message, service_type, **context)

    # Legacy callers without an explicit route default to VIP for recommendation content.
    return _notify_vip_telegram(message, service_type)


def _telegram_receipts_with_ids(outcome: Any) -> List[Dict[str, Any]]:
    return [r for r in (getattr(outcome, "receipts", []) or [])
            if isinstance(r, dict) and type(r.get("message_id")) is int and r["message_id"] > 0]


def _add_medium_delivery(payload: Dict[str, Any], day: str, rows: List[Dict[str, Any]],
                         receipts: List[Dict[str, Any]], *, manual: bool = False) -> None:
    """Record all batches touched by an acknowledged send without changing website evaluation."""
    if not receipts or not rows:
        return
    if day not in payload.setdefault("sent_dates", []):
        payload["sent_dates"].append(day)
    previous = payload.get("delivery_batches")
    by_batch = dict(previous) if isinstance(previous, dict) else {}
    by_batch = {key: value for key, value in by_batch.items() if isinstance(value, dict)}
    deliveries = payload.get("deliveries")
    if not isinstance(deliveries, dict):
        deliveries = {}
    payload["deliveries"] = deliveries
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for row in rows:
        groups.setdefault(str(row.get("batch_id") or row.get("id") or "unknown"), []).append(row)
    last = receipts[-1]
    for batch_id, batch_rows in groups.items():
        rec = {"batch_id": batch_id, "acknowledged_at": now,
               "recommendation_ids": [str(row["id"]) for row in batch_rows if row.get("id")],
               "symbols": [str(row["symbol"]) for row in batch_rows if row.get("symbol")],
               "receipts": receipts, "manual": manual}
        deliveries[day] = rec  # Last-batch compatibility view for older consumers.
        by_batch[f"{day}:{batch_id}:{last.get('chat_id')}:{last['message_id']}"] = rec
    payload["delivery_batches"] = dict(sorted(
        by_batch.items(), key=lambda pair: str(pair[1].get("acknowledged_at") or "")
    )[-180:])


def _daily_cache_payload(cache_key: str) -> Dict[str, Any]:
    try:
        response = (supabase.table("market_cache").select("payload")
                    .eq("cache_key", cache_key).eq("country", "Egypt").maybe_single().execute())
        row = getattr(response, "data", None)
        payload = row.get("payload") if isinstance(row, dict) else None
        return payload if isinstance(payload, dict) else {}
    except Exception as exc:
        print(f"[DAILY_TELEGRAM] Could not read {cache_key}: {exc}")
        return {}


def _mark_daily_cache_payload(cache_key: str, payload: Dict[str, Any]) -> None:
    try:
        supabase.table("market_cache").upsert({
            "cache_key": cache_key,
            "country": "Egypt",
            "payload": payload,
            "computed_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        }, on_conflict="cache_key,country").execute()
    except Exception as exc:
        print(f"[DAILY_TELEGRAM] Could not persist {cache_key}: {exc}")


def _recommendation_decision_log_entry(audit: Dict[str, Any]) -> Dict[str, Any]:
    """Compact, append-only daily decision record for the medium system.

    Keeps the top candidates and how many candidates each internal gate
    rejected, so a silent day stays auditable instead of being overwritten
    by the next day's audit.
    """
    def _count(value):
        return len(value) if isinstance(value, list) else 0

    def _by_reason(rows):
        counts: Dict[str, int] = {}
        for row in rows if isinstance(rows, list) else []:
            reason = str((row or {}).get("reason") or "unknown")
            counts[reason] = counts.get(reason, 0) + 1
        return counts

    structure = audit.get("structure_checks") or []
    candidates = audit.get("candidates") or []
    return {
        "date": audit.get("date"),
        "reason_code": audit.get("reason_code"),
        "reason": audit.get("reason"),
        "technical_block": audit.get("technical_block"),
        "market_mode": audit.get("market_mode"),
        "market_gate_reason": audit.get("market_gate_reason"),
        "model": audit.get("model"),
        "model_card_provenance": audit.get("model_card_provenance"),
        "published": audit.get("published"),
        "publication_confirmation": audit.get("publication_confirmation"),
        "top_candidates": [
            {key: row.get(key) for key in (
                "symbol", "entry", "target", "stop", "risk_reward",
                "stop_distance_pct", "accepted", "reason", "council_score",
                "council_confirmed",
            ) if key in row}
            for row in candidates[:10] if isinstance(row, dict)
        ],
        "gate_rejections": {
            "data": _count(audit.get("data_rejected")),
            "data_by_reason": _by_reason(audit.get("data_rejected")),
            "council": _count(audit.get("council_rejected")),
            "structure": sum(1 for row in structure
                             if isinstance(row, dict) and not row.get("accepted")),
            "structure_by_reason": _by_reason(
                [row for row in structure
                 if isinstance(row, dict) and not row.get("accepted")]),
            "sector": int(audit.get("sector_rejected") or 0),
        },
        "candidate_count": _count(candidates),
        "scan_health": audit.get("scan_health"),
        "market_session": (audit.get("market_context") or {}).get("date"),
        "recorded_at": dt.datetime.now(dt.timezone.utc).isoformat(),
    }


def _persist_recommendation_decision_audit(audit: Dict[str, Any]) -> None:
    """Persist today's audit plus an accumulating per-day decision log.

    The single-day audit key keeps its existing shape for current readers;
    the log key accumulates one entry per date (a same-day rerun replaces
    that date's entry) capped at the most recent 180 days.
    """
    _mark_daily_cache_payload("recommendation_decision_audit", audit)
    try:
        entry = _recommendation_decision_log_entry(audit)
        existing = _daily_cache_payload("recommendation_decision_audit_log")
        entries = [row for row in (existing.get("entries") or [])
                   if isinstance(row, dict) and row.get("date") != entry["date"]]
        entries.append(entry)
        entries.sort(key=lambda row: str(row.get("date") or ""))
        _mark_daily_cache_payload(
            "recommendation_decision_audit_log", {"entries": entries[-180:]})
    except Exception as exc:
        print(f"[RECOMMENDATIONS] Could not append decision audit log: {exc}")


_SENT_MARKET_BUY_HOLD_DATES: set[str] = set()


def _send_market_buy_hold(gate: Dict[str, Any], market_date: str) -> bool:
    if not gate.get("blocked") and not gate.get("no_buy_reason"):
        return True
    enabled = os.getenv("TELEGRAM_MARKET_HOLD_ALERTS_ENABLED", "true").strip().lower()
    if enabled not in {"1", "true", "yes", "on"}:
        print("[MARKET_GATE] Buy-hold Telegram notice disabled pending approval of the message format.")
        return False

    if market_date in _SENT_MARKET_BUY_HOLD_DATES:
        print(f"[MARKET_GATE] Buy-hold notice already delivered in memory for {market_date}; skipping duplicate.")
        return True

    cache_key = "telegram_market_buy_hold_sent"
    payload = _daily_cache_payload(cache_key)
    if market_date in payload.get("sent_dates", []):
        print(f"[MARKET_GATE] Buy-hold notice already delivered for {market_date}; skipping duplicate.")
        _SENT_MARKET_BUY_HOLD_DATES.add(market_date)
        return True
    deliveries = payload.setdefault("deliveries", {})
    day_delivery = deliveries.setdefault(market_date, {})

    reason = str(gate.get("no_buy_reason") or gate.get("reason") or "قاطع الأمان الفني أوقف توصيات الشراء الجديدة.")
    close, sma50, gap = gate.get("latest_close"), gate.get("sma50"), gate.get("percent_vs_sma50")
    details = []
    if close is not None and sma50 is not None:
        details.extend([f"إغلاق EGX30: {float(close):,.2f} نقطة", f"SMA50: {float(sma50):,.2f} نقطة"])
    if gap is not None:
        details.append(f"الفارق عن المتوسط: {float(gap):+.2f}%")
    message = (
        f"⛔ امتناع فني عن توصيات شراء جديدة (سوينغ كونسل / التوصيات العامة) — {market_date}\n\nالسبب: {reason}"
        + ("\n" + "\n".join(details) if details else "")
        + "\n\nلم تُنشأ توصيات شراء جديدة لنظام سوينغ كونسل (المتوسطة) اليوم حفاظًا على ضوابط المخاطر. هذا قرار آلي مبني على بيانات السوق، وليس توصية بيع للمراكز القائمة."
        + "\n💡 ملاحظة: صفقات الزخم والمضاربة القصيرة (⚡ PRO) تخضع لقاطع اتساع وفلاتر سيولة مستقلة تمامًا."
    )
    try:
        from api.telegram_reports import save_telegram_report
        save_telegram_report(supabase, "no_buy", market_date, message)
    except Exception as save_exc:
        print(f"[MARKET_GATE] Website report save failed ({type(save_exc).__name__})")
    if not day_delivery.get("vip"):
        day_delivery["vip"] = bool(_notify_vip_telegram(message, "market_buy_hold"))
        _mark_daily_cache_payload(cache_key, payload)
    if int(gate.get("active_recommendations") or 0) > 0:
        message += "\n\nالتوصيات القائمة وتحديثاتها التفصيلية متاحة في قناة VIP: " + telegram_tracked_url("/pricing", "tg_market_buy_hold")
    if not day_delivery.get("free"):
        day_delivery["free"] = bool(_notify_free_telegram(message, "market_buy_hold"))
        _mark_daily_cache_payload(cache_key, payload)
    delivered = bool(day_delivery.get("vip") and day_delivery.get("free"))
    if delivered:
        _SENT_MARKET_BUY_HOLD_DATES.add(market_date)
        sent_dates = list(payload.get("sent_dates", []))
        if market_date not in sent_dates:
            sent_dates.append(market_date)
        payload.update({"sent_dates": sent_dates, "last_date": market_date, "reason": reason})
        _mark_daily_cache_payload(cache_key, payload)
    return delivered


def _generate_daily_market_outlook(market_date: str, gate: Dict[str, Any], recommendations_created: int) -> Optional[str]:
    # Execute natively in Python to prevent waking Vercel Serverless Functions
    try:
        from api.daily_market_outlook import compose_daily_market_outlook_native
        msg = compose_daily_market_outlook_native(market_date, gate, recommendations_created)
        if msg:
            print(f"[DAILY_OUTLOOK] Draft composed natively in Python for {market_date}.")
            return msg
    except Exception as e:
        print(f"[DAILY_OUTLOOK] Native composer failed, checking local fallback: {e}")

    admin_key = (os.getenv("ADMIN_SECRET_KEY") or "").strip()
    origin = get_web_origin() or ""
    # Only allow fallback to local development port 3000, never remote Vercel in production
    if not admin_key or ("localhost" not in origin and "127.0.0.1" not in origin):
        return None
    endpoint = f"{origin.rstrip('/')}/api/internal/daily-market-outlook"
    gate_context = {
        "blocked": bool(gate.get("blocked")), "reason": gate.get("reason"),
        "regime": gate.get("regime"), "latestClose": gate.get("latest_close"),
        "sma50": gate.get("sma50"), "percentVsSma50": gate.get("percent_vs_sma50"),
    }
    request = urllib.request.Request(
        endpoint,
        data=json.dumps({"date": market_date, "recommendationGate": gate_context,
                         "recommendationsCreated": max(0, int(recommendations_created or 0))}).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-admin-key": admin_key}, method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=55) as response:
            result = json.loads(response.read().decode("utf-8"))
        message = str(result.get("message") or "").strip()
        if result.get("date") != market_date or not message:
            print("[DAILY_OUTLOOK] Composer response omitted the requested date or message.")
            return None
        print(f"[DAILY_OUTLOOK] Draft composed by {result.get('model', 'DeepSeek')} from {result.get('sources', [])}.")
        return message
    except Exception as exc:
        print(f"[DAILY_OUTLOOK] Vercel composer request failed: {exc}")
        return None


def _send_daily_market_outlook(market_date: str, gate: Dict[str, Any], recommendations_created: int) -> bool:
    # A market outlook must not advertise a final recommendation count while
    # the canonical publication state is unresolved. Do not call the composer.
    if gate.get("no_buy_reason_code") in {"publication_confirmation_unavailable","publication_confirmation_incomplete"}:
        print("[DAILY_OUTLOOK] Deferred: recommendation publication confirmation unresolved.")
        return False
    enabled = os.getenv("TELEGRAM_DAILY_MARKET_OUTLOOK_ENABLED", "false").strip().lower()
    if enabled not in {"1", "true", "yes", "on"}:
        print("[DAILY_OUTLOOK] Telegram delivery disabled pending approval of the preview message.")
        return False
    cache_key = "telegram_daily_market_outlook_sent"
    payload = _daily_cache_payload(cache_key)
    if market_date in payload.get("sent_dates", []):
        print(f"[DAILY_OUTLOOK] Outlook already delivered for {market_date}; skipping duplicate.")
        return True
    deliveries = payload.setdefault("deliveries", {})
    day_delivery = deliveries.setdefault(market_date, {})
    message = _generate_daily_market_outlook(market_date, gate, recommendations_created)
    if not message:
        return False
    try:
        from api.telegram_reports import save_telegram_report
        save_telegram_report(supabase, "outlook", market_date, message)
    except Exception as save_exc:
        print(f"[DAILY_OUTLOOK] Website report save failed ({type(save_exc).__name__})")
    if not day_delivery.get("vip"):
        day_delivery["vip"] = bool(_notify_central_telegram(message, "daily_market_outlook_vip"))
        _mark_daily_cache_payload(cache_key, payload)
    vip_ok = bool(day_delivery.get("vip"))
    free_message = message
    if recommendations_created > 0:
        free_message += "\n\n📈 صدرت توصيات جديدة اليوم؛ التفاصيل الكاملة متاحة في قناة VIP."
    if not day_delivery.get("free"):
        day_delivery["free"] = bool(_notify_central_telegram(free_message, "daily_market_outlook_free"))
        _mark_daily_cache_payload(cache_key, payload)
    free_ok = bool(day_delivery.get("free"))
    if vip_ok and free_ok:
        sent_dates = list(payload.get("sent_dates", []))
        sent_dates.append(market_date)
        payload.update({"sent_dates": sent_dates, "last_date": market_date, "model": "deepseek-chat"})
        _mark_daily_cache_payload(cache_key, payload)
    print(f"[DAILY_OUTLOOK] Telegram receipts: vip={vip_ok} free={free_ok}.")
    return vip_ok and free_ok



def _profit_protection_policy():
    from zoneinfo import ZoneInfo
    return dict(version="atr_profit_protection_v1",
                effective_from=os.getenv("PUBLIC_PROFIT_PROTECTION_EFFECTIVE_FROM", dt.datetime.now(ZoneInfo("Africa/Cairo")).date().isoformat()),
                atr_window=14, atr_multiple=2, trend_atr_multiple=2.5,
                minimum_distance_pct=3, trigger_pct=5)


def _cancel_recommendation_for_corporate_action(
    rec: dict,
    details: dict,
    lifecycle: dict,
    ca: Any,
    entry_price: float,
    created_at_date: str,
    symbol: str,
    exchange: str,
    today: str,
    *,
    report: Optional[dict] = None,
) -> bool:
    """Auto-cancel an open recommendation at 0.00% on unadjusted corporate-action gaps."""
    corporate_action = dict(
        day=ca.day,
        prior_close=ca.prior_close,
        open=ca.opening,
        close=ca.close,
        change_pct=round(ca.change_pct, 2),
        confirmed=ca.confirmed,
    )
    new_lifecycle = dict(lifecycle or {})
    new_lifecycle.update(
        exit_reason="corporate_action_adjustment",
        closed_on=ca.day,
        exit_reason_ar="إلغاء تقني بسبب حدث رأسمالي (حق اكتتاب/تجزئة/منحة) — مستبعد من سجل الأداء",
        exit_reason_en="Technical cancellation: corporate action price adjustment — excluded from performance",
        corporate_action=corporate_action,
    )
    now_iso = dt.datetime.utcnow().isoformat()
    new_details = {
        **(details if isinstance(details, dict) else {}),
        "evaluation": new_lifecycle,
        "data_health": dict(reason="corporate_action_discontinuity", checked_on=today),
    }
    update_data = {
        "status": "cancelled",
        "profit_loss_pct": 0.0,
        "exit_price": None,
        "last_close": ca.prior_close,
        "rich_details": new_details,
        "updated_at": now_iso,
    }
    try:
        (
            supabase.table("scan_results")
            .update(update_data)
            .eq("id", rec["id"])
            .eq("status", "open")
            .eq("updated_at", rec.get("updated_at"))
            .execute()
        )
        verify = (
            supabase.table("scan_results")
            .select("id")
            .eq("id", rec["id"])
            .eq("status", "cancelled")
            .eq("updated_at", now_iso)
            .execute()
        )
        if not getattr(verify, "data", None):
            print(f"[EVALUATE] Corporate action cancel skipped for {symbol} ({rec['id']}): concurrent modification.")
            return False

        from api.recommendation_events import (
            claim_event_delivery,
            event_values,
            record_event,
            update_telegram_delivery,
        )

        event_rec = record_event(
            supabase,
            rec["id"],
            "recommendation_closed",
            old_values=event_values(rec),
            new_values=update_data,
            price_at_event=ca.prior_close,
        )
        if not event_rec:
            _rollback_recommendation_change(rec["id"], "cancelled", rec, now_iso)
            if report is not None:
                report["errors"] = report.get("errors", 0) + 1
            return False

        if event_rec and event_rec.get("id") and _telegram_recommendation_writes_enabled():
            claim_token = claim_event_delivery(supabase, event_rec["id"])
            if claim_token:
                delivered = _send_telegram_exit(
                    symbol,
                    exchange,
                    entry_price,
                    ca.prior_close,
                    0.0,
                    "cancelled",
                    created_at=created_at_date,
                    exit_reason="corporate_action_adjustment",
                    closed_on=ca.day,
                    corporate_action=corporate_action,
                    event_id=event_rec["id"],
                    claim_token=claim_token,
                    event_client=supabase,
                )
                update_telegram_delivery(
                    supabase,
                    event_rec["id"],
                    success=delivered,
                    claim_token=claim_token,
                )

        if report is not None:
            report["updated"] = report.get("updated", 0) + 1
            report["cancelled_corporate_action"] = report.get("cancelled_corporate_action", 0) + 1
            report.setdefault("blocked_symbols", []).append(
                dict(symbol=rec.get("symbol", symbol), reason="corporate_action_cancelled")
            )
        print(
            f"[EVALUATE] {symbol}: auto-cancelled (0.00%) due to corporate action on {ca.day} "
            f"(prior={ca.prior_close}, close={ca.close}, confirmed={ca.confirmed})."
        )
        return True
    except Exception as exc:
        print(f"[EVALUATE] Corporate action cancel failed for {symbol}: {exc}")
        if report is not None:
            report["errors"] = report.get("errors", 0) + 1
        return False


def evaluate_old_recommendations(batch_id=None, return_report=False, symbols=None, unverified_symbols=None, verified_quotes=None):
    """
    Evaluate open public EGX Medium recommendations, not portfolio positions.
    A verified stop breach is the only ordinary exit; a target is a trend
    milestone. Preserve the published entry snapshot and offline replay rules.
    """
    # PERF: Select only the columns we actually use — avoids pulling large JSONB fields like `top_reasons`/`features`
    query = supabase.table("scan_results").select(
        "id, symbol, exchange, entry_price, last_close, target_price, stop_loss, "
        "status, created_at, updated_at, profit_loss_pct, adjustments, rich_details, "
        "is_public, signal, batch_id, model_name, precision, risk_adjusted_return"
    ).eq("status", "open").eq("is_public", True).eq("exchange", "EGX")
    if batch_id is not None:
        query = query.eq("batch_id", batch_id)
    if symbols is not None:
        if not symbols:
            return dict(total=0,evaluated=0,updated=0,closed=0,adjusted=0,unchanged=0,blocked=0,errors=0,cancelled_corporate_action=0,blocked_symbols=[]) if return_report else 0
        query = query.in_('symbol', list(symbols))
    res = query.limit(500).execute()
    open_recs = res.data
    report = dict(total=len(open_recs or []), evaluated=0, updated=0, closed=0,
                  adjusted=0, unchanged=0, blocked=0, errors=0, cancelled_corporate_action=0, blocked_symbols=[])
    from zoneinfo import ZoneInfo
    today = dt.datetime.now(ZoneInfo("Africa/Cairo")).date().isoformat()

    def save_review(rec, details, reason):
        lifecycle = dict(details.get("evaluation") or {})
        lifecycle.setdefault("initial_review_cursor", str(rec.get("updated_at") or rec["created_at"])[:10])
        details = {**details, "evaluation": lifecycle,
                   "data_health": dict(reason=reason, checked_on=today)}
        try:
            supabase.table("scan_results").update({"rich_details": details}).eq("id", rec["id"]).eq("status", "open").eq("updated_at", rec.get("updated_at")).execute()
        except Exception as error:
            report["errors"] += 1
            print(f"[EVALUATE] Health checkpoint failed for {rec['symbol']}: {type(error).__name__}")

    def block(rec, reason, details=None):
        report["blocked"] += 1
        report["blocked_symbols"].append(dict(symbol=rec["symbol"], reason=reason))
        save_review(rec, details or (rec.get("rich_details") if isinstance(rec.get("rich_details"), dict) else {}), reason)
        print(f"[EVALUATE] {rec['symbol']}: needs review ({reason}); barriers/cursor preserved.")

    if not open_recs:
        print("[EVALUATE] No open recommendations to evaluate.")
        return report if return_report else 0

    from api.hf_history_cache import load_history_snapshot, merge_snapshot_with_live
    archive = load_history_snapshot("EGX")
    symbols = {str(row["symbol"]).upper() for row in open_recs}
    first_entry = min(str(row["created_at"])[:10] for row in open_recs)
    history_start = (dt.date.fromisoformat(first_entry) - dt.timedelta(days=60)).isoformat()
    archived_by_symbol = (
        {symbol: frame for symbol, frame in archive.loc[
            archive["symbol"].isin(symbols) & (archive["date"] >= history_start)
        ].groupby("symbol")}
        if not archive.empty else {}
    )

    try:
        from api.corporate_actions_engine import load_price_adjusting_action_dates
        action_dates_by_symbol = load_price_adjusting_action_dates(supabase, "EGX")
    except Exception as ca_err:
        print(f"[EVALUATE] Corporate action dates unavailable; continuing with hard gap detector: {ca_err}")
        action_dates_by_symbol = {}

    from api.recommendation_freshness import close_quote_health, expected_session
    session = expected_session()
    print(f"[EVALUATE] Smart-evaluating {len(open_recs)} open recommendations...")
    updated_count = 0

    for rec in open_recs:
        symbol = rec["symbol"]
        exchange = rec.get("exchange", "EGX")

        entry_val = rec.get("entry_price")
        if entry_val is None:
            print(f"[EVALUATE] Entry price missing for {symbol}.{exchange}. Skipping.")
            block(rec, "missing_entry_price")
            continue

        entry_price = float(entry_val)
        if entry_price <= 0.0:
            block(rec, "invalid_entry_price")
            continue

        target_price = float(rec["target_price"]) if rec.get("target_price") is not None else None
        stop_loss = float(rec["stop_loss"]) if rec.get("stop_loss") is not None else None
        created_at_date = (rec.get("created_at") or "")[:10]

        # Fetch price history
        p_res = (
            supabase.table("stock_prices")
            .select("symbol,exchange,date,open,high,low,close,volume,updated_at")
            .eq("symbol", symbol)
            .eq("exchange", exchange)
            .gte("date", (dt.date.fromisoformat(created_at_date) - dt.timedelta(days=60)).isoformat())
            .order("date", desc=False)
            .limit(5000).execute()
        )

        archived = archived_by_symbol.get(str(symbol).upper())
        session_rows = [row for row in (p_res.data or []) if str(row.get("date") or "")[:10] == session]
        current = session_rows[0] if len(session_rows) == 1 else None
        health = close_quote_health(current, symbol, session, verified_quotes)
        if symbol in (unverified_symbols or []):
            health = "awaiting_verified_session_price"

        def eligible_history(frame):
            if frame.empty:
                return frame
            # Repaired/archived bars cannot replace the current verified DB
            # row. Exclude future rows and re-insert only that exact evidence.
            past = frame.loc[(frame["date"] < pd.Timestamp(session))
                             & frame["symbol"].eq(symbol) & frame["exchange"].eq(exchange)]
            return merge_snapshot_with_live(past, [current]) if health == "verified" else past

        merged_prices = eligible_history(merge_snapshot_with_live(archived, p_res.data))
        from api.recommendation_policy import CorporateActionDiscontinuity, LIVE_MEDIUM_TREND_VERSION, evaluate_bars, resolve_signal_reference
        details = rec.get("rich_details") if isinstance(rec.get("rich_details"), dict) else {}
        existing_adjustments_raw = rec.get("adjustments") if isinstance(rec.get("adjustments"), list) else []
        already_rebased = bool(
            (details.get("evaluation") or {}).get("rebased")
            or any(isinstance(a, dict) and a.get("type") == "corporate_action_rebase" for a in existing_adjustments_raw)
        )
        price_date = (details.get("entry_snapshot") or {}).get("price_date")
        sym_action_dates = list(action_dates_by_symbol.get(str(symbol).upper(), []))
        def as_bars(frame):
            return frame.assign(date=frame["date"].dt.strftime("%Y-%m-%d")).to_dict("records") if not frame.empty else []
        def reference_bars(frame):
            bars = as_bars(frame)
            if already_rebased:
                lifecycle = details.get("evaluation") or {}
                persisted_cursor = lifecycle.get("last_evaluated_date") or lifecycle.get("initial_review_cursor")
                if not persisted_cursor:
                    return []
                bars = [bar for bar in bars if bar["date"] <= str(persisted_cursor)[:10]]
            return bars

        observed_reference = None
        intraday = rec.get("model_name") == "manual_reviewed" and bool((details.get("entry_snapshot") or {}).get("quote_receipt"))
        if intraday:
            try:
                from api.manual_medium_observed_lifecycle import load_observed_entry_claim
                observed_day, observed_reference = load_observed_entry_claim(supabase, rec)
                if observed_day != created_at_date:
                    raise ValueError("claimed_session_mismatch")
                if not already_rebased and float(observed_reference) != entry_price:
                    raise ValueError("unexplained_observed_entry_revision")
                if session <= observed_day:
                    # Only the distinct later-quote lane handles entry-day
                    # exits; full-session high/low and ATR may predate publication.
                    report["unchanged"] += 1
                    continue
                if merged_prices.empty or not any(str(row["date"])[:10] == observed_day for row in reference_bars(merged_prices)):
                    block(rec, "missing_observed_entry_session_daily_basis", details)
                    continue
                reference = {"ok": True, "reason": "confirmed_delayed_observed_price_not_fill",
                             "price_date": observed_day, "close": None, "observed_price": float(observed_reference)}
            except Exception:
                block(rec, "observed_entry_receipt_unverified", details)
                continue
        else:
            reference = resolve_signal_reference(
                entry_price, reference_bars(merged_prices), created_at_date, price_date,
                rebased=already_rebased, corporate_action_dates=sym_action_dates,
            )
            if not reference["ok"] or merged_prices.empty or merged_prices.date.max() < pd.Timestamp(created_at_date):
                from api.recommendation_data import repair_history
                merged_prices, repair = repair_history(supabase, rec, merged_prices, today)
                if repair.get("status") != "verified":
                    block(rec, "history_repair_failed", details)
                    continue
                merged_prices = eligible_history(merged_prices)
                reference = resolve_signal_reference(
                    entry_price, reference_bars(merged_prices), created_at_date, price_date,
                    rebased=already_rebased, corporate_action_dates=sym_action_dates,
                )
        prices = merged_prices.assign(
            date=merged_prices["date"].dt.strftime("%Y-%m-%d")
        ).to_dict("records") if not merged_prices.empty else []
        if not prices:
            block(rec, health if health != "verified" else "missing_price_history", details)
            continue

        # 🚫 Handle delisted/suspended stocks by closing them
        latest_close = float(prices[-1]["close"])
        latest_price_date = prices[-1].get("date", "")
        
        is_delisted_or_stale = False
        reason = ""
        
        if latest_close <= 0:
            is_delisted_or_stale = True
            reason = "last close is zero (delisted)"
        else:
            try:
                days_since = (dt.datetime.now() - dt.datetime.strptime(latest_price_date[:10], "%Y-%m-%d")).days
                if days_since > 30:
                    is_delisted_or_stale = True
                    reason = f"last data {days_since} days ago (stale)"
            except Exception:
                pass


        if not reference["ok"]:
            block(rec, reference["reason"], details)
            continue
        lifecycle = dict(details.get("evaluation") or {})
        lifecycle["signal_reference"] = reference
        management = dict(details.get("management_policy") or {})
        if not management and os.getenv("PUBLIC_PROFIT_PROTECTION_ENABLED", "true").lower() in {"1", "true", "yes", "on"}:
            management = _profit_protection_policy()
            details = {**details, "management_policy": management}
        # Legacy rows have no independent bar cursor. Bootstrap once from their
        # last review, without rewriting old exits using today's raised stop.
        legacy_cursor = min(
            str(rec.get("updated_at") or rec.get("created_at"))[:10],
            str(latest_price_date)[:10],
        )
        cursor = str(lifecycle.get("last_evaluated_date") or lifecycle.get("initial_review_cursor") or legacy_cursor)
        verified_ca_meta = None
        try:
            if latest_close <= 0:
                outcome = {"status": "open"}
            else:
                outcome = evaluate_bars(
                    entry=entry_price, target=target_price, stop=stop_loss, bars=prices,
                    entry_date=created_at_date, cursor=cursor,
                    live_medium_trend_session=session,
                    profit_protection=management,
                    corporate_action_dates=sym_action_dates,
                    rebase_corporate_actions=True,
                    **({"verified_observed_entry": observed_reference} if intraday else {}),
                )
        except CorporateActionDiscontinuity as ca:
            try:
                from api.corporate_actions_engine import verify_symbol_corporate_action_live
                verified_ca_meta = verify_symbol_corporate_action_live(supabase, symbol, exchange, ca.day)
            except Exception as verify_err:
                print(f"[EVALUATE] Corporate action live verify error for {symbol}: {verify_err}")
                verified_ca_meta = None

            if verified_ca_meta and verified_ca_meta.get("confirmed"):
                if verified_ca_meta not in sym_action_dates:
                    sym_action_dates.append(verified_ca_meta)
                try:
                    outcome = evaluate_bars(
                        entry=entry_price, target=target_price, stop=stop_loss, bars=prices,
                        entry_date=created_at_date, cursor=cursor,
                        live_medium_trend_session=session,
                        profit_protection=management,
                        corporate_action_dates=sym_action_dates,
                        rebase_corporate_actions=True,
                        **({"verified_observed_entry": observed_reference} if intraday else {}),
                    )
                except (ValueError, TypeError) as retry_err:
                    print(f"[EVALUATE] Verified rebase failed for {symbol}: {retry_err}; leaving checkpoint unchanged.")
                    block(rec, "corporate_action_discontinuity", details)
                    continue
            else:
                print(f"[EVALUATE] Unconfirmed corporate action discontinuity for {symbol} on {ca.day}; preserving original barriers.")
                block(rec, "unconfirmed_corporate_action_discontinuity", details)
                continue
        except (ValueError, TypeError) as error:
            err_text = str(error)
            reason_code = "corporate_action_discontinuity" if "corporate action" in err_text.lower() else "invalid_ohlc"
            print(f"[EVALUATE] Invalid data for {symbol}: {error}; leaving checkpoint unchanged.")
            block(rec, reason_code, details)
            continue
        if health != 'verified' and outcome['status'] == 'open':
            # Verified historical exits remain executable on their actual bar;
            # an open recommendation cannot advance on an old current quote.
            block(rec, health, details)
            continue
        if is_delisted_or_stale and outcome["status"] == "open":
            # Lack of fresh quotes does not prove an executable sale or delisting.
            block(rec, "stale_price_history", details)
            continue
        report["evaluated"] += 1
        if outcome.get("last_close") is None and not outcome.get("rebased"):
            report["unchanged"] += 1
            health = "no_trading_volume" if prices[-1].get("volume") == 0 else "no_new_trading_session"
            save_review(rec, {**details, "evaluation": lifecycle}, health)
            continue
        status = outcome["status"]
        exit_price = outcome["exit_price"]
        found_event = exit_price is not None
        effective_entry_for_pl = float(outcome.get("entry_price") or entry_price)
        pl_pct = (
            outcome["profit_loss_pct"]
            if outcome.get("profit_loss_pct") is not None
            else (((latest_close / effective_entry_for_pl) - 1.0) * 100.0)
        )
        new_stop = outcome["stop_loss"]
        new_target = outcome["target_price"]
        new_adjustments = outcome["adjustments"]
        update_applied = True
        trend_strength = LIVE_MEDIUM_TREND_VERSION
        existing_adjustments = rec.get("adjustments") or []
        if isinstance(existing_adjustments, str):
            try:
                existing_adjustments = json.loads(existing_adjustments)
            except (ValueError, TypeError):
                existing_adjustments = []
        if not isinstance(existing_adjustments, list):
            existing_adjustments = []
        lifecycle.update(
            last_evaluated_date=outcome["cursor"],
            sessions_held=outcome["sessions_held"],
            exit_reason=outcome["exit_reason"],
            closed_on=outcome["closed_on"],
            live_management_policy=LIVE_MEDIUM_TREND_VERSION,
        )
        if found_event:
            lifecycle["execution"] = "modeled_daily_reference_not_broker_fill"
        if outcome.get("rebased"):
            lifecycle["rebased"] = True
            lifecycle["rebase_factor"] = outcome.get("rebase_factor")
            if verified_ca_meta:
                lifecycle["verified_corporate_action"] = verified_ca_meta
                for adj_item in new_adjustments:
                    if (isinstance(adj_item, dict) and adj_item.get("type") == "corporate_action_rebase"
                            and (not intraday or str(adj_item.get("effective_after") or "")[:10] ==
                                 str(verified_ca_meta.get("action_date") or verified_ca_meta.get("date") or "")[:10])):
                        adj_item["confirmed"] = True
                        adj_item["evidence_title"] = verified_ca_meta.get("title")
                        adj_item["action_type"] = verified_ca_meta.get("action_type")
                        adj_item["action_date"] = verified_ca_meta.get("date")
            lifecycle.setdefault(
                "original_barriers",
                {"entry_price": entry_price, "target_price": target_price, "stop_loss": stop_loss},
            )
        details = {**details, "evaluation": lifecycle,
                   "data_health": dict(reason="verified" if float(prices[-1].get("volume") or 0) > 0 else "no_trading_volume", checked_on=today)}

        # ── UPDATE DATABASE ──
        all_adjustments = existing_adjustments + new_adjustments
        rebased_fields = {}
        if outcome.get("rebased") or (outcome.get("entry_price") is not None and outcome.get("entry_price") != entry_price):
            rebased_fields = {
                "entry_price": outcome["entry_price"],
                "target_price": outcome["target_price"],
                "stop_loss": outcome["stop_loss"],
            }

        if not found_event:
            update_data = {
                "rich_details": details,
                "last_close": latest_close,
                "profit_loss_pct": round(pl_pct, 4),
                "status": "open",
                "updated_at": dt.datetime.utcnow().isoformat(),
                **rebased_fields,
            }
            if new_stop is not None and new_stop != stop_loss:
                update_data["stop_loss"] = new_stop
            if new_target is not None and new_target != target_price:
                update_data["target_price"] = new_target
            if all_adjustments:
                update_data["adjustments"] = all_adjustments

            try:
                normal_update = (
                    supabase.table("scan_results")
                    .update(update_data)
                    .eq("id", rec["id"])
                    .eq("status", "open")
                    .eq("updated_at", rec.get("updated_at"))
                    .execute()
                )
                barrier_fields = [field for field in ("target_price", "stop_loss") if field in update_data]
                normal_verify = supabase.table("scan_results").select(",".join(["id", *barrier_fields])).eq(
                    "id", rec["id"]
                ).eq("status", "open").eq("updated_at", update_data["updated_at"]).execute()
                saved = getattr(normal_verify, "data", None) or []
                if len(saved) != 1 or any(saved[0].get(field) != update_data[field] for field in barrier_fields):
                    print(f"[EVALUATE] {symbol}: normal update skipped because recommendation changed concurrently.")
                    update_applied = False
                    new_adjustments = []
            except Exception as upd_err:
                print(f"[EVALUATE] Update failed for {symbol}: {upd_err}")
                update_applied = False
                new_adjustments = []
        else:
            _now_iso = dt.datetime.utcnow().isoformat()
            update_data = {
                "exit_price": exit_price,
                "rich_details": details,
                **rebased_fields,
                "stop_loss": new_stop,
                # BUG 3 FIX: update last_close to exit price so dashboard shows correct current value
                "last_close": exit_price,
                "profit_loss_pct": round(pl_pct, 4),
                "status": status,
                "updated_at": _now_iso,
            }
            if all_adjustments:
                update_data["adjustments"] = all_adjustments

            try:
                # OPTIMISTIC LOCK: only close if status is still 'open'
                close_res = (
                    supabase.table("scan_results")
                    .update(update_data)
                    .eq("id", rec["id"])
                    .eq("status", "open")
                    .eq("updated_at", rec.get("updated_at"))
                    .execute()
                )
                close_verify = supabase.table("scan_results").select("id").eq("id", rec["id"]).eq("status", status).eq("updated_at", update_data["updated_at"]).execute()
                if not getattr(close_verify, "data", None):
                    print(f"[EVALUATE] Recommendation {symbol} ({rec['id']}) already closed/changed by another process — skipping exit event.")
                    found_event = False
                    update_applied = False
                    new_adjustments = []
                else:
                    from api.recommendation_events import record_event, update_telegram_delivery, claim_event_delivery, event_values
                    event_rec = record_event(
                        supabase,
                        rec["id"],
                        "recommendation_closed",
                        old_values=event_values(rec),
                        new_values=update_data,
                        price_at_event=exit_price,
                        **({"source":"manual_medium_observed","initial_status":"blocked_read_only"} if intraday else {}),
                    )
                    if not event_rec:
                        _rollback_recommendation_change(rec["id"], status, rec, update_data.get("updated_at"))
                        found_event = False
                        update_applied = False
                        new_adjustments = []
                        continue
                    if event_rec and event_rec.get("id") and not intraday and _telegram_recommendation_writes_enabled():
                        claim_token = claim_event_delivery(supabase, event_rec["id"])
                        if claim_token:
                            delivered = _send_telegram_exit(
                                symbol, exchange, entry_price, exit_price, pl_pct, status,
                                exit_reason=outcome["exit_reason"],
                                closed_on=outcome["closed_on"],
                                created_at=created_at_date, event_id=event_rec["id"],
                                claim_token=claim_token, event_client=supabase,
                                recommendation_id=rec["id"],
                            )
                            update_telegram_delivery(supabase, event_rec["id"], success=delivered, claim_token=claim_token)
            except Exception as upd_err:
                print(f"[EVALUATE] Close update failed for {symbol}: {upd_err}")
                found_event = False
                update_applied = False
                new_adjustments = []

        # ── SEND TELEGRAM NOTIFICATIONS FOR ADJUSTMENTS ──
        # FIX: Only send adjustment notifications (e.g. "target raised") if we did
        # NOT close the position in the same run.
        if update_applied and not found_event and new_adjustments:
            from api.recommendation_events import record_event, update_telegram_delivery, invalidate_event, claim_event_delivery, event_values
            adjustment_event_ids = []
            for adj in new_adjustments:
                event_rec = record_event(
                    supabase,
                    rec["id"],
                    "target_or_stop_adjusted",
                    old_values=event_values(rec),
                    new_values={**update_data, "adjustment_type": adj.get("type")},
                    price_at_event=latest_close,
                    event_identity=(f"{adj['timestamp']}:{adj['type']}"
                                    if adj.get("policy_version") == LIVE_MEDIUM_TREND_VERSION
                                    else adj.get("timestamp") or adj.get("type")),
                    **({"source":"manual_medium_observed","initial_status":"blocked_read_only"} if intraday else {}),
                )
                if not event_rec:
                    _rollback_recommendation_change(rec["id"], "open", rec, update_data.get("updated_at"))
                    for created_event_id in adjustment_event_ids:
                        invalidate_event(supabase, created_event_id, "adjustment batch compensated after partial failure")
                    update_applied = False
                    break
                adjustment_event_ids.append(event_rec["id"])
                claim_token = (claim_event_delivery(supabase, event_rec["id"])
                               if not intraday and _telegram_recommendation_writes_enabled() else None)
                if claim_token:
                    delivered = _send_telegram_adjustment(
                        symbol, exchange, adj, event_id=event_rec["id"],
                        claim_token=claim_token, event_client=supabase,
                        recommendation_id=rec["id"],
                    )
                    update_telegram_delivery(supabase, event_rec["id"], success=delivered, claim_token=claim_token)

        print(f"[EVALUATE] {symbol}: status={status}, return={pl_pct:.2f}%, trend={trend_strength}, adjustments={len(new_adjustments)}")
        if update_applied:
            updated_count += 1
            report["updated"] += 1
            report["closed"] += int(found_event)
            report["adjusted"] += int(bool(new_adjustments) and not found_event)
        else:
            report["errors"] += 1
    report["date"] = today
    _mark_daily_cache_payload("recommendation_evaluation_summary", report)
    print(f"[EVALUATE_SUMMARY] {json.dumps(report, ensure_ascii=False)}")
    return report if return_report else updated_count


def _split_symbol_exchange(raw_symbol: str, default_exchange: str = "EGX") -> Tuple[str, str, str]:
    symbol = (raw_symbol or "").strip()
    if "." in symbol:
        base_symbol, exchange = symbol.rsplit(".", 1)
    else:
        base_symbol, exchange = symbol, default_exchange
    full_symbol = f"{base_symbol}.{exchange}"
    return base_symbol, exchange, full_symbol


def update_open_portfolio_positions(verified_quotes=None):
    """Monitor legacy bot positions only; never mutate the user portfolio ledger."""
    from math import isfinite
    from zoneinfo import ZoneInfo
    from api.recommendation_freshness import close_quote_health, expected_session
    session = expected_session()
    res = supabase.table("positions").select("*").eq("status", "open").execute()
    open_positions = res.data or []
    report = dict(total=len(open_positions), updated=0, closed=0, blocked=0, errors=0, skipped_personal=0)

    for pos in open_positions:
        # Only live_bot's documented scanner sources are bot lifecycle rows.
        # Do not trust bot_managed: an older daily run stamped that on every
        # open row, including positions created by the user or ARTORO.
        source = str(pos.get("source") or "").strip().lower()
        if source not in {"ai_scanner", "tech_scanner"}:
            report["skipped_personal"] += 1
            continue
        raw_symbol = str(pos.get("symbol") or "").strip()
        metadata = dict(pos["metadata"]) if isinstance(pos.get("metadata"), dict) else {}
        base_symbol, suffix, _ = _split_symbol_exchange(raw_symbol, default_exchange="")
        base_symbol = base_symbol.upper()
        identities = {str(value).strip().upper() for value in
                      (suffix, pos.get("exchange"), metadata.get("exchange")) if value and str(value).strip()}
        if not base_symbol or identities != {"EGX"} or ("." in raw_symbol and not suffix):
            report["blocked"] += 1
            print(f"[POSITIONS] Missing/conflicting EGX identity for {raw_symbol}; leave open.")
            continue
        exchange = "EGX"
        full_symbol = f"{base_symbol}.{exchange}"
        try:
            entry_at = dt.datetime.fromisoformat(str(pos.get("entry_at") or "").replace("Z", "+00:00"))
            if entry_at.tzinfo is None:
                raise ValueError("Entry timestamp has no offset")
            entry_day = entry_at.astimezone(ZoneInfo("Africa/Cairo")).date().isoformat()
            entry_price = float(pos["entry_price"])
            if not isfinite(entry_price) or entry_price <= 0:
                raise ValueError("Invalid entry price")
            target_price = float(pos["target_price"]) if pos.get("target_price") is not None else None
            stop_price = float(pos["stop_price"]) if pos.get("stop_price") is not None else None
            if any(not isfinite(x) or x <= 0 for x in (stop_price, target_price) if x is not None):
                raise ValueError("Invalid barriers")
            if stop_price is not None and target_price is not None and stop_price >= target_price:
                raise ValueError("Inverted barriers")
            cursor = metadata.get("last_verified_session")
            if cursor:
                cursor = dt.date.fromisoformat(str(cursor)).isoformat()
        except (KeyError, TypeError, ValueError):
            report["blocked"] += 1
            print(f"[POSITIONS] No trustworthy entry, barriers or cursor for {full_symbol}; leave open for review.")
            continue

        if cursor == session:
            continue
        if session <= entry_day or (cursor and cursor > session):
            report["blocked"] += 1
            continue
        try:
            rows = (
                supabase.table("stock_prices").select("symbol,exchange,date,open,high,low,close,volume,updated_at")
                .eq("symbol", base_symbol).eq("exchange", exchange).eq("date", session).limit(1).execute()
            ).data or []
        except Exception as error:
            print(f"[POSITIONS] Quote read failed for {full_symbol}: {type(error).__name__}")
            report["errors"] += 1
            continue
        latest = rows[0] if rows else None
        health = close_quote_health(latest, base_symbol, session, verified_quotes, require_trading=True)
        if health != "verified":
            print(f"[POSITIONS] Leave {full_symbol} open for review: {health}")
            report["blocked"] += 1
            continue

        opening, hi, lo, current_price = (float(latest[key]) for key in ("open", "high", "low", "close"))
        change_pct = ((current_price - entry_price) / entry_price) * 100.0
        metadata.update({
            "bot_managed": True, "symbol_base": base_symbol, "exchange": exchange,
            "entry_price": round(entry_price, 6), "current_price": round(current_price, 6),
            "price_change_pct": round(change_pct, 4), "latest_price_date": session,
            "last_verified_session": session, "latest_open": opening, "latest_high": hi,
            "latest_low": lo, "latest_volume": latest["volume"],
            "last_portfolio_update": dt.datetime.now(dt.timezone.utc).isoformat(),
        })

        # A known opening speaks before either intraday barrier. Otherwise, if
        # both were touched on an unordered daily candle, use risk-first.
        exit_price, status_val = current_price, "open"
        if stop_price is not None and opening <= stop_price:
            exit_price, status_val = opening, "hit_stop"
        elif target_price is not None and opening >= target_price:
            exit_price, status_val = opening, "hit_target"
        elif stop_price is not None and lo <= stop_price:
            exit_price, status_val = stop_price, "hit_stop"
        elif target_price is not None and hi >= target_price:
            exit_price, status_val = target_price, "hit_target"
        exited, exit_reason = status_val != "open", status_val

        def persist(update):
            query = supabase.table("positions").update(update).eq("id", pos["id"]).eq("status", "open")
            # A stale read must not overwrite a concurrently edited position.
            keys = ("symbol", "user_id", "entry_at", "entry_price", "target_price", "stop_price", "updated_at", "source")
            if "exchange" in pos:
                keys += ("exchange",)
            for key in keys:
                value = pos.get(key)
                query = query.is_(key, "null") if value is None else query.eq(key, value)
            rows = query.execute().data or []
            return (len(rows) == 1 and rows[0].get("id") == pos["id"]
                    and rows[0].get("status") == status_val)

        if exited:
            pnl_pct = ((exit_price - entry_price) / entry_price) * 100.0
            metadata["exit_reason"] = exit_reason
            metadata["exit_price"] = round(exit_price, 6)
            metadata["exit_pnl_pct"] = round(pnl_pct, 4)
            metadata["exit_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
            metadata["exit_session"] = session

            update_data = {
                "status": status_val,
                "status_price": exit_price,
                "status_at": metadata["exit_at"],
                "metadata": metadata,
                "updated_at": metadata["exit_at"],
            }
            try:
                if not persist(update_data):
                    report["blocked"] += 1
                    print(f"[POSITIONS] Exit update unconfirmed for {full_symbol}; no alert sent.")
                    continue
                report["closed"] += 1
                print(f"[POSITIONS] Exited position {raw_symbol}: {exit_reason} at {exit_price:.4f} ({pnl_pct:+.2f}%)")
            except Exception as upd_err:
                report["errors"] += 1
                print(f"[POSITIONS] Exit update failed for {raw_symbol}: {upd_err}")
                continue

            # Send Telegram Notification
            try:
                if not _telegram_recommendation_writes_enabled():
                    continue
                from api.telegram_bot import get_telegram_bot
                bot = get_telegram_bot()
                
                emoji = "🎉🎯" if status_val == "hit_target" else "🛡️⚠️"
                status_text_ar = "توصية ناجحة (تحقيق الهدف) ✅" if status_val == "hit_target" else "تفعيل وقف الخسارة 🛡️"
                status_text_en = "Target Hit (Profit) ✅" if status_val == "hit_target" else "Stop Loss Hit (Loss) 🛡️"
                
                msg = (
                    f"{emoji} *إغلاق صفقة في المحفظة / Closed Portfolio Position* 🏁\n"
                    f"━━━━━━━━━━━━━━━━━━━━\n"
                    f"💎 *السهم / Symbol:* `{raw_symbol}`\n"
                    f"📌 *النتيجة / Outcome:* {status_text_ar} / {status_text_en}\n"
                    f"📈 *سعر الدخول / Entry:* `{entry_price:.2f}` EGP\n"
                    f"💰 *سعر الخروج / Exit:* `{exit_price:.2f}` EGP\n"
                    f"📊 *صافي العائد / Return:* `{pnl_pct:+.2f}%`\n"
                    f"━━━━━━━━━━━━━━━━━━━━\n"
                )
                
                user_id = pos.get("user_id")
                telegram_chat_id = None
                if user_id:
                    prof_res = (
                        supabase.table("profiles")
                        .select("telegram_chat_id")
                        .eq("id", user_id)
                        .maybe_single()
                        .execute()
                    )
                    if prof_res and prof_res.data:
                        telegram_chat_id = prof_res.data.get("telegram_chat_id")
                
                if bot:
                    if telegram_chat_id:
                        bot.send_notification(msg, chat_id=str(telegram_chat_id))
                        print(f"[POSITIONS] Sent exit notification to user {user_id} (chat_id: {telegram_chat_id})")
                    else:
                        # Do not mix personal portfolio exits into the public
                        # recommendation channel. Public Telegram messages and
                        # weekly reports are sourced exclusively from scan_results.
                        print(f"[POSITIONS] No telegram_chat_id for user {user_id}; public delivery suppressed")
                else:
                    print(f"[POSITIONS] Telegram bot not initialized, could not send notification.")
            except Exception as e_notify:
                print(f"[POSITIONS] Telegram exit notification failed for {raw_symbol}: {e_notify}")
        else:
            update_data = {
                "status_price": current_price,
                "metadata": metadata,
                "updated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            }
            try:
                if persist(update_data):
                    report["updated"] += 1
                else:
                    report["blocked"] += 1
            except Exception as upd_err:
                report["errors"] += 1
                print(f"[POSITIONS] Update failed for {raw_symbol}: {upd_err}")
    return report


def generate_arabic_rationale(result: dict) -> dict:
    """
    Generate rich Arabic rationale text based on the calculated technical indicators
    and fundamentals of a stock, matching the deep-research-report format.
    """
    symbol = result["symbol"]
    exchange = result["exchange"]
    last_close = result["last_close"]
    precision = result["precision"]
    
    # 1. Fetch latest indicators from DB
    rsi = 50.0
    adx = 25.0
    ema_50 = last_close
    ema_200 = last_close
    volume = 0
    change_pct = 0.0
    
    try:
        t_res = (
            supabase.table("stock_technical_indicators")
            .select("rsi_14,adx_14,ema_50,ema_200,volume,change_pct")
            .eq("symbol", symbol)
            .eq("exchange", exchange)
            .order("date", desc=True)
            .limit(1)
            .execute()
        )
        if t_res.data:
            row = t_res.data[0]
            rsi = float(row.get("rsi_14", 50.0))
            adx = float(row.get("adx_14", 25.0))
            ema_50 = float(row.get("ema_50", last_close))
            ema_200 = float(row.get("ema_200", last_close))
            volume = int(row.get("volume", 0))
            change_pct = float(row.get("change_pct", 0.0))
    except Exception as e:
        print(f"[RATIONALE] Error fetching indicators for rationale: {e}")

    # 2. Fetch fundamentals
    sector = "Real Estate"
    pe = None
    eps = None
    
    try:
        f_res = (
            supabase.table("stock_fundamentals")
            .select("data")
            .eq("symbol", symbol)
            .eq("exchange", exchange)
            .execute()
        )
        if f_res.data:
            fund_data = f_res.data[0].get("data", {}) or {}
            sector = fund_data.get("Sector", fund_data.get("sector", fund_data.get("industry", "Real Estate")))
            pe = fund_data.get("peRatio", fund_data.get("pe", None))
            eps = fund_data.get("eps", None)
    except Exception as e:
        print(f"[RATIONALE] Error fetching fundamentals for rationale: {e}")

    # Map sector to Arabic
    sector_ar_map = {
        "Real Estate": "العقارات والتطوير العقاري",
        "Financial Services": "الخدمات المالية غير المصرفية",
        "Construction": "البناء والتشييد",
        "Materials": "المواد الخام والتعدين",
        "Utilities": "المرافق والطاقة",
        "Health Care": "الرعاية الصحية والأدوية",
        "Food & Beverage": "الأغذية والمشروبات",
        "Telecom": "الاتصالات وتكنولوجيا المعلومات",
        "Chemicals": "الكيماويات والأسمدة",
        "Industrial Goods": "الصناعات التحويلية والسلع الصناعية"
    }
    sector_ar = sector_ar_map.get(sector, "القطاع العام للمضاربة")
    
    # 3. Generate Technical Rationale
    tech_bullets = []
    if rsi >= 70:
        tech_bullets.append(f"مؤشر القوة النسبية (RSI) مرتفع عند ~{rsi:.0f} مما يوضح وجود اندفاع شرائي قوي وتواجد السهم في مناطق تشبع شراء.")
    elif rsi <= 35:
        tech_bullets.append(f"مؤشر القوة النسبية (RSI) منخفض عند ~{rsi:.0f} مما يدل على وصول السهم لمنطقة تشبع بيعي وبدء ارتداد شرائي فني.")
    else:
        tech_bullets.append(f"مؤشر القوة النسبية (RSI) مستقر عند ~{rsi:.0f} مما يفتح مجالاً لمزيد من الصعود الفني المستقر دون تشبع.")
        
    if adx >= 25:
        tech_bullets.append(f"مؤشر الاتجاه (ADX) عند ~{adx:.0f} يؤكد وجود اتجاه صاعد واضح قوي يدعم استمرار الزخم.")
    else:
        tech_bullets.append(f"مؤشر الاتجاه (ADX) عند ~{adx:.0f} يشير إلى مرحلة تجميع وبداية ترند فني جديد.")
        
    if last_close > ema_50:
        tech_bullets.append(f"يستقر سعر السهم فوق المتوسط المتحرك لـ 50 يوم ({ema_50:.2f} جنيه) مما يعطي إشارة إيجابية على المدى القصير.")
    else:
        tech_bullets.append(f"يتداول السهم بالقرب من دعم فني هام مع توقعات بارتداد صعودي فوق المتوسط 50 يوم.")
        
    tech_rationale = " ".join(tech_bullets)
    
    # 4. Generate Fundamental Rationale
    fund_bullets = []
    fund_bullets.append(f"ينتمي السهم لقطاع {sector_ar} وهو قطاع داعم وقوي.")
    if pe:
        try:
            pe_val = float(pe)
            fund_bullets.append(f"يتداول السهم بمكرر ربحية (P/E) معقول يقارب {pe_val:.1f}x مما يجعله خياراً جذاباً.")
        except:
            pass
    if eps:
        try:
            eps_val = float(eps)
            fund_bullets.append(f"سجلت الشركة ربحية سهم (EPS) بلغت {eps_val:.2f} جنيه مما يدعم النمو التشغيلي المستقبلي.")
        except:
            pass
            
    fund_rationale = " ".join(fund_bullets)
    
    # 5. Expected success rate
    win_rate_val = int(precision * 100)
    if win_rate_val < 50:
        win_rate_val = 52
    elif win_rate_val > 95:
        win_rate_val = 90 # Cap expected win rate conservatively
        
    win_rate = f"{win_rate_val}%"
    
    # 6. Targets
    p_dec = 3 if last_close < 2.0 else 2
    target_1 = result["target_price"]
    target_2 = round(target_1 * 1.10, p_dec)
    stop_loss = result["stop_loss"]
    
    # 7. Brief Rationale
    brief_rationale = (
        f"يُظهر سهم «{symbol}» فرصة مضاربية ممتازة بدعم من مؤشر القوة النسبية RSI ({rsi:.0f}) ومؤشر الاتجاه ADX ({adx:.0f}). "
        f"تم تحديد سعر دخول مقترح حول {last_close:.{p_dec}f} جنيه، مستهدفين هدفاً أولاً عند {target_1:.{p_dec}f} جنيه وهدفاً ثانياً عند {target_2:.{p_dec}f} جنيه، "
        f"مع وضع وقف خسارة عند {stop_loss:.{p_dec}f} جنيه لحماية المحفظة."
    )

    # 7.5 Fetch real news headlines
    news_source = f"نتائج الربع الأول وتقارير الإفصاح المالي لشركة ({symbol})"
    try:
        sym_clean = symbol.split(".")[0].upper()
        res = (
            supabase.table("stock_news_sentiment")
            .select("headlines, sources")
            .eq("symbol", sym_clean)
            .order("date", desc=True)
            .limit(1)
            .execute()
        )
        if res.data and res.data[0].get("headlines"):
            headlines = res.data[0]["headlines"]
            sources = res.data[0]["sources"]
            if headlines:
                headline_str = headlines[0]
                if " - " in headline_str:
                    headline_str = headline_str.split(" - ")[0]
                source_str = sources[0] if sources else "Google News"
                news_source = f"أخبار البورصة: «{headline_str}» (المصدر: {source_str})"
    except Exception as e:
        print(f"[RATIONALE] Error fetching news for rationale: {e}")
    
    return {
        "win_rate": win_rate,
        "target_2": target_2,
        "brief_rationale": brief_rationale,
        "technical_rationale": tech_rationale,
        "fundamental_rationale": fund_rationale,
        "expected_win_pct": win_rate_val,
        "news_source": news_source
    }


def _is_manual_medium_row(row):
    details = row.get("rich_details")
    source = details.get("recommendation_source") if isinstance(details, dict) else None
    return row.get("model_name") == "manual_reviewed" or (isinstance(source, dict) and source.get("kind") == "manual")


def _build_daily_recommendations_message(
    recommendations: List[Dict[str, Any]],
    current_date: str,
    web_origin: str,
    *,
    title: str = "توصيات الذكاء الاصطناعي الجديدة",
) -> str:
    """Render a daily card from canonical ``scan_results`` rows only."""
    msg_lines = [
        f"🤖 *{title}*",
        f"📅 {current_date} | 🇪🇬 البورصة المصرية",
        "🔐 *محتوى Pro كامل* — التوصيات والتعديلات والتفاصيل الفنية لمشتركي VIP.",
        "━━━━━━━━━━━━━━━━━━━━\n",
    ]

    model_rows = [row for row in recommendations if not _is_manual_medium_row(row)]
    if not model_rows:
        return ""
    for idx, row in enumerate(model_rows):
        symbol = row.get("symbol")
        entry_price = float(row.get("entry_price") or 0.0)
        target_price = float(row.get("target_price") or 0.0)
        stop_loss = float(row.get("stop_loss") or 0.0)
        rich_details = row.get("top_reasons")
        if isinstance(rich_details, str):
            try:
                rich_details = json.loads(rich_details)
            except (TypeError, ValueError):
                rich_details = None
        p_dec = 3 if (entry_price > 0 and entry_price < 2.0) else 2
        stored_target_2 = rich_details.get("target_2") if isinstance(rich_details, dict) else None
        target_2 = float(stored_target_2) if stored_target_2 is not None else round(target_price * 1.10, p_dec)
        score = max(0, min(round(float(row.get("precision") or 0.5) * 10), 10))
        name = row.get("name") or symbol

        target_1_pct = ((target_price / entry_price - 1) * 100) if entry_price > 0 else 0.0
        target_2_pct = ((target_2 / entry_price - 1) * 100) if entry_price > 0 else 0.0
        stop_pct = ((stop_loss / entry_price - 1) * 100) if entry_price > 0 else 0.0
        score_bar = "▰" * score + "▱" * (10 - score)

        msg_lines.append(
            f"🔥 *{idx+1}. {symbol}* — {name}\n"
            f"💰 الدخول: `{entry_price:.{p_dec}f}` EGP\n"
            f"🎯 هدف 1: `{target_price:.{p_dec}f}` (`{target_1_pct:+.1f}%`) ← 🚀 هدف 2: `{target_2:.{p_dec}f}` (`{target_2_pct:+.1f}%`)\n"
            f"🛑 الوقف: `{stop_loss:.{p_dec}f}` (`{stop_pct:+.1f}%`)\n"
            f"⭐ `{score_bar}` `{score}/10`\n"
            "━━━━━━━━━━━━━━━━━━━━"
        )

    msg_lines.append(
        f"📊 *إجمالي التوصيات الجديدة:* `{len(model_rows)}` أسهم\n\n"
        "🔗 *الرسوم البيانية والتفاصيل الكاملة:*\n"
        f"👉 [اضغط هنا لفتح المنصة]({web_origin}/scanner/backtests?tab=bots)"
    )
    return "\n".join(msg_lines)


# A zero published recommendation is a completed decision only when the market
# and the candidate set were actually evaluated. Data/publication failures must
# stay retryable instead of silently closing the session with zero output.
TECHNICAL_NO_BUY_CODES = frozenset({
    "capacity_check_unavailable",
    "market_gate_unavailable",
    "market_gate_data_not_aligned",
    "model_scan_unavailable",
    "publication_inventory_stale",
    "publication_inventory_invalid",
    "model_index_unavailable",
    "data_health_unavailable",
    "sector_check_unavailable",
    "sector_data_not_aligned",
    "publication_not_accepted",
    "publication_confirmation_unavailable",
    "publication_confirmation_incomplete",
    "council_unavailable",
})


def _model_card_matches_artifact(card, model_name, models_dir):
    """Never derive model calibration from an unbound sidecar."""
    import hashlib
    from api.model_utils import safe_model_path
    expected = card.get("artifact_sha256") if isinstance(card, dict) else None
    if (not isinstance(expected, str) or len(expected) != 64
            or not isinstance(model_name, str) or "/" in model_name or "\\" in model_name):
        return False
    try:
        path = safe_model_path(model_name, models_dir)
        with open(path, "rb") as artifact:
            return hashlib.file_digest(artifact, "sha256").hexdigest() == expected.lower()
    except (OSError, ValueError):
        return False


def is_technical_no_buy(code) -> bool:
    """Return True when zero recommendations came from an unverified/technical state."""
    return str(code or "").strip() in TECHNICAL_NO_BUY_CODES


def _revalidate_recommendation_cache() -> bool:
    """Invalidate the shared market query cache for published recommendations.

    Scheduled runs already invalidate at the end of the daily job. Manual
    publications bypass that path, so their rows would stay invisible behind the
    shared Supabase query cache until the next scheduled run.
    """
    from api.cache_invalidation import invalidate_cache_tags, TAG_RECOMMENDATIONS

    res = invalidate_cache_tags([TAG_RECOMMENDATIONS], timeout=45.0) or {}
    if res.get("error"):
        print(f"[RECOMMENDATIONS] Cache revalidation failed: {res.get('error')}")
        return False
    if res.get("reason") == "cooldown":
        print("[RECOMMENDATIONS] Cache revalidation debounced by cooldown.")
        return True
    if res.get("skipped"):
        print("[RECOMMENDATIONS] Cache revalidation skipped: endpoint or secret not configured.")
        return False
    print(f"[RECOMMENDATIONS] Cache revalidated with status {res.get('status', 200)}.")
    return True


def apply_council_confirmation_boost(results, primary_model=None):
    """Treat a meta-label voter as a confirmation bonus, never as a veto.

    A meta-labeling member (e.g. KING) returns 0.0 whenever its strict meta
    filter rejects. Averaging that zero with the base probability halves the
    score and blocks every candidate. Here the base probability remains the
    floor and the meta vote can only lift it, so a rejection never kills an
    otherwise strong setup while an approval adds confidence.
    """
    primary_key = None
    if primary_model:
        for item in results:
            votes = item.get("detailed_votes") or {}
            if primary_model in votes:
                primary_key = primary_model
                break

    adjusted = []
    for item in results:
        votes = {}
        for name, value in (item.get("detailed_votes") or {}).items():
            try:
                votes[str(name)] = float(value or 0.0)
            except (TypeError, ValueError):
                continue
        if not votes:
            adjusted.append(item)
            continue

        key = primary_key or max(votes, key=votes.get)
        base = votes.get(key, 0.0)
        active = [value for name, value in votes.items() if name != key and value > 0]
        score = max(base, (base + sum(active)) / (1 + len(active))) if active else base
        avg_active = (sum(active) / len(active)) if active else 0.0
        confirmation_mult = round(1.0 + min(0.15, avg_active * 0.15), 4) if active else 1.0

        row = dict(item)
        row["council_score"] = round(score * 100.0, 1)
        row["council_base_score"] = round(base * 100.0, 1)
        row["council_confirmed"] = bool(active)
        row["council_confirmation_mult"] = confirmation_mult
        row["council_mode"] = "confirmation_boost"
        adjusted.append(row)
    return adjusted


def ignore_dormant_council_voters(results):
    """Recompute consensus without a council voter that is silent for every candidate.

    The council is built from the base model plus KING with equal weights, so a
    loaded-but-dormant artifact that returns 0.0 for every stock halves the score
    and makes the 50% gate unreachable on an otherwise healthy market day. Only a
    voter that is zero for the entire candidate set is dropped; a genuinely
    negative vote on particular stocks is preserved. The hard gate is unchanged.

    Returns ``(results, dormant_voters, council_unavailable)``.
    """
    if not results or len(results) < 2:
        # Dormancy cannot be proven from a single candidate: a lone 0.0 vote
        # there may be a genuine rejection rather than a dead artifact.
        return results, [], False
    voters = set()
    for item in results or []:
        votes = item.get("detailed_votes")
        if isinstance(votes, dict):
            voters.update(name for name in votes if name)
    if not voters:
        return results, [], False

    def _vote(item, voter):
        try:
            return float((item.get("detailed_votes") or {}).get(voter) or 0.0)
        except (TypeError, ValueError):
            return 0.0

    dormant = sorted(voter for voter in voters
                     if all(_vote(item, voter) == 0.0 for item in results))
    if not dormant:
        return results, [], False

    adjusted = []
    for item in results:
        row = dict(item)
        values = []
        for name, value in (item.get("detailed_votes") or {}).items():
            if name in dormant:
                continue
            try:
                values.append(float(value))
            except (TypeError, ValueError):
                continue
        if values:
            # Council members share equal weight by construction; recompute the
            # same equal-weight mean over the voters that actually produced votes.
            row["council_score"] = round(sum(values) / len(values) * 100.0, 1)
            row["council_recomputed"] = True
        row["council_dormant_voters"] = dormant
        adjusted.append(row)
    return adjusted, dormant, not any(row.get("council_recomputed") for row in adjusted)


async def generate_daily_recommendations(
    model_name: Optional[str] = None,
    bulk_cache_ttl_seconds: Optional[int] = None,
    run_context: Optional[Dict[str, Any]] = None,
    preview_only: bool = False,
    verified_quotes: Optional[Dict[str, str]] = None,
):
    """
    Rank EGX candidates and publish only within the configured public capacity.
    """
    from typing import Optional
    from zoneinfo import ZoneInfo

    from api import medium_shadow_audit as medium_shadow
    shadow_tape = medium_shadow.make_tape(preview=preview_only)
    audit = {"date": dt.datetime.now(ZoneInfo("Africa/Cairo")).date().isoformat(), "candidates": [], "council_rejected": []}
    def no_buy(code, reason):
        audit.update(reason_code=code, reason=reason, technical_block=is_technical_no_buy(code))
        if run_context is not None:
            run_context["no_buy_reason"] = reason
            run_context["no_buy_reason_code"] = code
        if not preview_only:
            medium_shadow.save(shadow_tape, audit, session, verified_quotes)
            _persist_recommendation_decision_audit(audit)
        print(f"[RECOMMENDATION_DECISION] {json.dumps(audit, ensure_ascii=False)}")
        return 0 if not preview_only else {"preview": True, "reason_code": code, "reason": reason, "candidates": []}

    daily_limit = max(1, min(5, int(os.getenv("PUBLIC_RECOMMENDATION_DAILY_LIMIT", "2"))))
    rolling_limit = max(1, min(30, int(os.getenv("PUBLIC_RECOMMENDATION_ROLLING_LIMIT", "20"))))
    open_limit = max(1, min(20, int(os.getenv("PUBLIC_RECOMMENDATION_OPEN_LIMIT", "10"))))
    max_sessions = max(1, int(os.getenv("PUBLIC_RECOMMENDATION_MAX_HOLD_SESSIONS", "20")))
    from api.recommendation_freshness import expected_session
    from api.market_status_gate import publication_market_gate_problem
    session = expected_session()
    market_gate = should_reject_new_buys()
    audit["market_context"] = market_gate.get("market_context")
    gate_problem = publication_market_gate_problem(market_gate, session)
    if gate_problem:
        return no_buy(gate_problem, "تعذّر التحقق من بيانات المؤشرين لنفس جلسة التقييم؛ لم يصدر قرار شراء.")
    is_market_stressed = bool(market_gate.get("blocked"))
    if is_market_stressed:
        if run_context is not None:
            run_context.update(market_gate)
        reason_txt = market_gate.get("reason") or "تم تعليق توصيات الشراء الجديدة مؤقتاً بسبب ضعف اتجاه السوق العام."
        audit["market_mode"] = "blocked"
        audit["market_gate_reason"] = reason_txt
        if not preview_only:
            return no_buy("market_gate_blocked", reason_txt)
    if not verified_quotes:
        return no_buy("data_health_unavailable", "لم تتوفر أسعار إغلاق مؤكدة من تحديث هذه الجلسة لتقييم مرشحي الشراء.")
    try:
        _init_supabase()
        now_utc = dt.datetime.now(dt.timezone.utc)
        cairo_day = now_utc.astimezone(ZoneInfo("Africa/Cairo")).replace(
            hour=0, minute=0, second=0, microsecond=0,
        ).astimezone(dt.timezone.utc)
        base = lambda: (supabase.table("scan_results").select("id", count="exact")
                        .eq("is_public", True).eq("exchange", "EGX")
                        .or_("rich_details->recommendation_source->>activation_mode.is.null,"
                             "rich_details->recommendation_source->>activation_mode.neq.approved_range_only_v1")
                        .limit(1))
        # Legacy recommendations consume the daily model budget; independently
        # approved range-only watches do not. Keep the model rolling/open
        # policy scoped to versioned entries. The RPC enforces the same scope.
        governed = lambda: base().filter("rich_details->recommendation_policy->>version", "not.is", "null")
        daily_count = base().gte("created_at", cairo_day.isoformat()).execute().count or 0
        rolling_count = governed().gte("created_at", (now_utc - dt.timedelta(days=30)).isoformat()).execute().count or 0
        open_count = governed().eq("status", "open").execute().count or 0
        if not preview_only and (daily_count >= daily_limit or rolling_count >= rolling_limit or open_count >= open_limit):
            print(f"[RECOMMENDATIONS] Capacity reached: day={daily_count}/{daily_limit}, rolling={rolling_count}/{rolling_limit}, open={open_count}/{open_limit}.")
            return no_buy("capacity", f"تم بلوغ الحد المسموح للتوصيات: يومي {daily_count}/{daily_limit}، شهري {rolling_count}/{rolling_limit}، مفتوح {open_count}/{open_limit}.")
    except Exception as capacity_error:
        print(f"[RECOMMENDATIONS] Capacity check unavailable: {capacity_error}")
        return no_buy("capacity_check_unavailable", "تعذر التحقق من سعة التوصيات؛ تم إيقاف الشراء احترازيًا لخطأ تقني، وليس بسبب تقييم سلبي للسوق.")
    resolved_model = "model_EGX.bin"
    
    # Use the same verified closing session for the adaptive selector and scan.
    market_df = None
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        data = (supabase.table("stock_prices").select("date,close,open,high,low,volume")
                .eq("symbol", "EGX30").eq("exchange", "INDX").lte("date", session)
                .order("date", desc=True).limit(600).execute()).data or []
        if data:
            index = pd.DataFrame(data)
            index["date"] = pd.to_datetime(index["date"], errors="coerce")
            index["close"] = pd.to_numeric(index["close"], errors="coerce")
            index = index.set_index("date").sort_index()
            if (len(index) >= 200 and index.index.is_unique and not index.index.hasnans
                    and index["close"].notna().all() and (index["close"] > 0).all()
                    and str(index.index[-1].date()) == session):
                market_df = index
    except Exception as exc:
        print(f"[RECOMMENDATIONS] Index context unavailable: {type(exc).__name__}")
    if market_df is None:
        return no_buy("model_index_unavailable", "تعذر تحميل سجل المؤشر المؤكد حتى جلسة التقييم لتشغيل النموذج.")
    
    # Standardize column casing and ensure standard columns exist for trend/regime checks
    if market_df is not None and not market_df.empty:
        rename_map = {}
        for src, dst in {
            "close": "Close",
            "high": "High",
            "low": "Low",
            "volume": "Volume",
            "open": "Open",
        }.items():
            if src in market_df.columns:
                rename_map[src] = dst
        if rename_map:
            market_df = market_df.rename(columns=rename_map)

        if "Close" in market_df.columns:
            if "High" not in market_df.columns:
                market_df["High"] = market_df["Close"]
            if "Low" not in market_df.columns:
                market_df["Low"] = market_df["Close"]
            if "Volume" not in market_df.columns:
                market_df["Volume"] = 0.0

    if model_name:
        model_lower = model_name.lower().strip()
        if model_lower == "adaptive":
            print("[RECOMMENDATIONS] Resolving model using AdaptiveModelSelector...")
            try:
                from api.adaptive_model_selector import AdaptiveModelSelector
                if market_df is not None and not market_df.empty and "Close" in market_df.columns:
                    selector = AdaptiveModelSelector()
                    regime_info = selector.detect_market_regime(market_df)
                    recommended_path = regime_info.recommended_model
                    resolved_model = os.path.basename(recommended_path)
                    print(f"[RECOMMENDATIONS] Adaptive selector detected regime: {regime_info.regime} (confidence: {regime_info.confidence:.2f}) -> Selected: {resolved_model}")
                else:
                    print(f"[WARNING] Close column missing in index data. Falling back to default model: {resolved_model}")
            except Exception as e:
                print(f"[WARNING] Error running AdaptiveModelSelector: {e}. Falling back to default model: {resolved_model}")
        else:
            if not model_lower.endswith(".pkl") and not model_lower.endswith(".bin"):
                resolved_model = f"{model_name}.bin"
            else:
                resolved_model = model_name

    council_model = None
    validator_model = None
    if resolved_model in ["model_EGX.pkl", "model_EGX.bin"] or resolved_model.endswith("model_EGX.pkl") or resolved_model.endswith("model_EGX.bin"):
        council_model = "KING.bin"
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if os.path.exists(os.path.join(base_dir, "models", "The_Council_Validator.bin")):
            validator_model = "The_Council_Validator.bin"
        elif os.path.exists(os.path.join(base_dir, "api", "models", "The_Council_Validator.bin")):
            validator_model = "The_Council_Validator.bin"

    # Resolve calibrated stationary threshold if the selected model carries a stationary model card
    calibrated_preset = None
    calibrated_opt_th = None
    try:
        card_candidates = [
            os.path.join(base_dir, "api", "models", f"{resolved_model}.model_card.json"),
            os.path.join(base_dir, "api", "models", f"{resolved_model.replace('.bin', '.pkl')}.model_card.json"),
        ]
        for cpath in card_candidates:
            if os.path.exists(cpath):
                with open(cpath, "r", encoding="utf-8") as cf:
                    cdata = json.load(cf)
                # A card copied from a candidate is not the selected binary's
                # calibration evidence. Only explicitly hash-bound cards can
                # override the thresholds configured by the runtime model.
                if not _model_card_matches_artifact(cdata, resolved_model, os.path.join(base_dir, "api", "models")):
                    audit["model_card_provenance"] = "unbound_candidate_card"
                    continue
                audit["model_card_provenance"] = "artifact_sha256_verified"
                calibrated_preset = cdata.get("feature_preset") or cdata.get("featurePreset")
                raw_th = cdata.get("optimal_threshold") or cdata.get("buyThreshold") or (cdata.get("training") or {}).get("threshold")
                if isinstance(raw_th, (int, float)) and 0.05 < float(raw_th) < 0.95:
                    calibrated_opt_th = float(raw_th)
                break
    except Exception:
        pass

    is_stationary_calibrated = calibrated_preset == "stationary" and calibrated_opt_th is not None
    scan_min_precision = round(calibrated_opt_th, 4) if is_stationary_calibrated else (0.62 if is_market_stressed else 0.5)
    scan_buy_threshold = round(calibrated_opt_th, 4) if is_stationary_calibrated else 0.60

    print(f"[RECOMMENDATIONS] Running ML fast scan for EGX stocks using model: {resolved_model} (council: {council_model}, validator: {validator_model}, stressed={is_market_stressed}, threshold={scan_buy_threshold})...")
    try:
        with medium_shadow.capture_scan(shadow_tape):
            scan_resp = fast_scan(
                country="Egypt",
                limit=500,
                required_session=session,
                min_precision=scan_min_precision,
                model_name=resolved_model,
                buy_threshold=scan_buy_threshold,
                council_model=council_model,
                validator_model=validator_model,
                bulk_cache_ttl_seconds=bulk_cache_ttl_seconds,
                allow_blocked_gate=bool(preview_only),
            )
    except Exception:
        if shadow_tape is not None:
            shadow_tape["scan_exception"] = True
            medium_shadow.save(shadow_tape, {**audit,"reason_code":"scan_exception"},session,verified_quotes)
        raise
    
    results = scan_resp.get("results", [])
    raw_candidate_count = len(results)
    audit["scan_health"] = scan_resp.get("scan_health") or {}
    if shadow_tape is not None:
        shadow_tape["observed_daily_source_sha256"] = medium_shadow.artifact_disk_fingerprint(__file__)
    if not audit["scan_health"].get("complete"):
        inventory_problem = audit["scan_health"].get("reason")
        if inventory_problem in {"publication_inventory_stale", "publication_inventory_invalid"}:
            return no_buy(inventory_problem, "تعذر تأكيد حداثة قائمة الأسهم المعتمدة من مزود البيانات؛ لم تصدر توصية بسبب نقص دليل الإدراج وليس إشارة رفض من النموذج.")
        return no_buy("model_scan_unavailable", "لم يكتمل فحص بيانات السوق والنماذج؛ لا يمكن اعتبار غياب النتائج قرار رفض حقيقي.")
    # A successful scan cannot authorize publication using a missing or invalid
    # primary confidence. Do not coerce malformed evidence to a zero-ranked BUY.
    for item in results:
        precision = item.get("precision")
        if not medium_shadow.valid_primary_score(precision):
            return no_buy("model_scan_unavailable", "تعذر تأكيد درجة النموذج لأحد المرشحين؛ لم يصدر قرار شراء.")
    from api.recommendation_freshness import eligible_candidates
    try:
        results, audit['data_rejected'] = eligible_candidates(supabase, results, session, verified_quotes=verified_quotes)
    except Exception as eligibility_error:
        return no_buy('data_health_unavailable', f'تعذر التحقق من حداثة بيانات المرشحين: {type(eligibility_error).__name__}')
    from api.recommendation_policy import candidate_assessment
    audit.update(model=resolved_model, candidates=[{**candidate_assessment(item), "council_score": item.get("council_score"),
                                                 "entry_liquidity": item.get("entry_liquidity")} for item in results])
    if not results:
        if raw_candidate_count:
            data_reasons = {row.get("reason") for row in audit.get("data_rejected", [])}
            if data_reasons & {"missing_current_session", "invalid_current_ohlc", "invalid_volume", "stale_indicator_snapshot",
                               "awaiting_verified_session_price", "mismatched_quote_identity", "candidate_price_not_verified"}:
                return no_buy("data_health_unavailable", "تعذر تأكيد بيانات مرشحي النموذج لنفس جلسة التقييم.")
            return no_buy("candidate_eligibility_rejected", "وجد النموذج مرشحين، لكنهم لم يستوفوا شروط الإدراج أو السيولة المؤكدة.")
        if audit["scan_health"].get("liquidity_only"):
            return no_buy("liquidity_filter", "لم يستوف أي سهم شروط السيولة اللازمة لتقييم الدخول.")
        print("[RECOMMENDATIONS] ML scan returned no BUY recommendations.")
        invalid_quality_count = int(audit["scan_health"].get("invalid_quality_data_count") or 0)
        stale_feature_count = int(audit["scan_health"].get("stale_feature_data_count") or 0)
        excluded_data_count = invalid_quality_count + stale_feature_count
        if excluded_data_count:
            return no_buy("no_ml_signals", f"لم تُرصد إشارة مستوفية في الأسهم ذات البيانات المؤكدة؛ استُبعد {excluded_data_count} سهمًا بسبب نقص أو تأخر البيانات الفنية، وليس رفضًا من النموذج.")
        return no_buy("no_ml_signals", "لم يرصد المسح المكتمل إشارات شراء تستوفي حد الجودة المطلوب اليوم.")
        
    print(f"[RECOMMENDATIONS] ML scan found {len(results)} BUY signals.")

    if council_model:
        consensus_results, dormant_voters, council_unavailable = ignore_dormant_council_voters(results)
        if dormant_voters:
            audit["dormant_council_voters"] = dormant_voters
            print(f"[RECOMMENDATIONS] Council voter(s) with no signal for any candidate: {', '.join(dormant_voters)}")
        if council_unavailable:
            return no_buy("council_unavailable", "لم يصدر أي عضو في مجلس النماذج نتيجة صالحة لأي مرشح؛ تم تأجيل الشراء احترازيًا بدل اعتبار المرشحين مرفوضين.")
        council_mode = os.getenv("COUNCIL_AGGREGATION_MODE", "confirmation_boost").strip().lower()
        if council_mode == "confirmation_boost":
            results = apply_council_confirmation_boost(results, resolved_model)
            audit["council_aggregation"] = "confirmation_boost"
            audit["candidates"] = [{**candidate_assessment(item), "council_score": item.get("council_score"),
                                    "council_base_score": item.get("council_base_score"),
                                    "council_confirmed": item.get("council_confirmed"),
                                    "entry_liquidity": item.get("entry_liquidity")} for item in results]
            print("[RECOMMENDATIONS] Council mode: confirmation_boost (meta vote can only lift, never veto)")
        else:
            results = consensus_results
            if dormant_voters:
                audit["candidates"] = [{**candidate_assessment(item), "council_score": item.get("council_score"),
                                        "entry_liquidity": item.get("entry_liquidity")} for item in results]
        def _normalize_percent_score(value: object, default: float = 0.0) -> float:
            try:
                score = float(value)
            except Exception:
                return float(default)
            if not math.isfinite(score):
                return float(default)
            if score <= 1.0:
                score *= 100.0
            return score

        try:
            env_thresh = os.getenv("COUNCIL_THRESHOLD")
            if env_thresh:
                council_threshold = _normalize_percent_score(env_thresh, default=55.0)
            elif is_stationary_calibrated and calibrated_opt_th is not None:
                council_threshold = round(calibrated_opt_th * 100.0, 1)
            else:
                council_threshold = 50.0
        except Exception:
            council_threshold = round(calibrated_opt_th * 100.0, 1) if (is_stationary_calibrated and calibrated_opt_th is not None) else 50.0

        filtered_results = []
        for item in results:
            score = _normalize_percent_score(item.get("council_score", 0.0))
            item["council_score"] = round(score, 1)
            if score >= council_threshold:
                filtered_results.append(item)
            else:
                audit["council_rejected"].append(dict(symbol=item.get("symbol"), score=round(score, 1), threshold=council_threshold))
                print(f"[RECOMMENDATIONS] Filtered out {item.get('symbol')} due to low council score: {score:.1f}% < {council_threshold:.1f}%")
        
        print(f"[RECOMMENDATIONS] Council filtering: {len(results)} -> {len(filtered_results)} candidates remaining.")
        results = filtered_results
        if not results:
            print("[RECOMMENDATIONS] No candidates passed council consensus filtering.")
            return no_buy("council_rejection", f"كل المرشحين دون نسبة توافق مجلس النماذج المطلوبة ({council_threshold:.1f}%).")

    # Validate NEW setups only; a raised stop above entry on an existing trade
    # can be legitimate profit protection and is not an invalid historical setup.
    from api.recommendation_policy import valid_candidate, POLICY_VERSION
    valid_results = [item for item in results if valid_candidate(item)]
    audit["structure_checks"] = [candidate_assessment(item) for item in results]
    print(f"[RECOMMENDATIONS] Valid entry/stop/target and R:R >= 1.5: {len(valid_results)} / {len(results)}")
    results = valid_results
    if not results:
        print("[RECOMMENDATIONS] No candidates passed trade-structure quality filters.")
        return no_buy("trade_structure", f"رُفض {len(audit['council_rejected'])} مرشح بسبب ضعف توافق النماذج؛ والمرشحون الباقون لم يستوفوا ترتيب الدخول/الوقف/الهدف أو العائد إلى المخاطرة 1.5 على الأقل.")

    # Sector gate: do not publish a new BUY into broad distribution.  Keep the
    # sector snapshot on every accepted row so the entry decision is auditable.
    try:
        from api.market_strategy import sector_snapshot
        from api.routers.scan_tech import _fetch_company_fundamentals
        snapshot_rows = supabase.table("market_heatmap").select(
            "symbol,sector,change_pct,cmf_20,cap,captured_at"
        ).order("captured_at", desc=True).limit(1000).execute().data or []
        market_snapshot = market_gate.get("market_context") or {}
        sectors = sector_snapshot(snapshot_rows, market_stress=bool(market_snapshot.get("market_stress")))
        pairs = [(str(item.get("symbol") or "").upper(), str(item.get("exchange") or "EGX")) for item in results]
        fundamentals = _fetch_company_fundamentals(pairs)
        filtered_results = []
        audit["sector_rejected"] = 0
        aligned = bool(sectors.get("date") and sectors.get("date") == market_snapshot.get("date"))
        if not aligned:
            print("[RECOMMENDATIONS] Sector snapshot is missing or not aligned with the market session; pausing new recommendations.")
            return no_buy("sector_data_not_aligned", "بيانات سيولة القطاعات لا تطابق جلسة المؤشرات؛ تم تأجيل الشراء لحين تأكيد البيانات.")
        for item in results:
            symbol = str(item.get("symbol") or "").upper()
            exchange = str(item.get("exchange") or "EGX")
            fund = fundamentals.get(f"{symbol}|{exchange}") or {}
            sector_name = str(fund.get("Sector", fund.get("sector", fund.get("industry", "")))).strip()
            sector_state = (sectors.get("sectors") or {}).get(sector_name.lower(), {})
            if not sector_name or not sector_state:
                print(f"[RECOMMENDATIONS] Filtered out {symbol}: sector context is unavailable.")
                audit["sector_rejected"] += 1
                medium_shadow.stage(shadow_tape,"sector",symbol,{"result":"context_missing"})
                continue
            if sector_state.get("block_new_buys"):
                print(f"[RECOMMENDATIONS] Filtered out {symbol}: sector distribution in {sector_name}.")
                audit["sector_rejected"] += 1
                medium_shadow.stage(shadow_tape,"sector",symbol,{"result":"blocked","context":sector_state})
                continue
            medium_shadow.stage(shadow_tape,"sector",symbol,{"result":"passed","context":sector_state})
            change = float(sector_state.get("sector_change_pct") or 0.0)
            declining_pct = float(sector_state.get("declining_pct") or 50.0)
            item["sector_name"] = sector_name or None
            item["sector_context"] = sector_state
            item["market_context"] = market_snapshot
            item["sector_rank_multiplier"] = 1.10 if change >= 1.0 and declining_pct <= 40.0 else (0.90 if change < 0 else 1.0)
            filtered_results.append(item)
        results = filtered_results
    except Exception as sector_gate_error:
        print(f"[RECOMMENDATIONS] Sector gate unavailable; pausing new recommendations: {sector_gate_error}")
        return no_buy("sector_check_unavailable", "تعذر تأكيد اتجاه سيولة القطاع؛ تم تأجيل إصدار شراء جديد احترازيًا.")
    if not results:
        print("[RECOMMENDATIONS] No candidates remained after sector-flow filtering.")
        return no_buy("sector_filter", "لم يجتز المرشحون فحص سيولة القطاعات، أو لا تتوفر بيانات قطاع مؤكدة لهم.")
    
    # Calculate risk_adjusted_return for all candidates and adjust with news sentiment
    _init_supabase()
    for item in results:
        entry_p = float(item.get("last_close", 0.0)) if item.get("last_close") is not None else 0.0
        target_p = float(item.get("target_price", 0.0)) if item.get("target_price") is not None else 0.0
        stop_l = float(item.get("stop_loss", 0.0)) if item.get("stop_loss") is not None else 0.0
        prec = float(item.get("precision", 0.5)) if item.get("precision") is not None else 0.5
        if not math.isfinite(prec):
            prec = 0.0
        item["precision"] = prec
        
        expected_ret = target_p - entry_p
        expected_risk = entry_p - stop_l
        
        raw_rar = 0.0
        if expected_risk > 0:
            raw_rar = prec * (expected_ret / expected_risk)
            
        # Get today's news sentiment from Supabase
        sentiment_mult = 1.0
        try:
            if supabase:
                sym_clean = item.get("symbol", "").split(".")[0].upper()
                res = (
                    supabase.table("stock_news_sentiment")
                    .select("sentiment_score, news_count")
                    .eq("symbol", sym_clean)
                    .order("date", desc=True)
                    .limit(1)
                    .execute()
                )
                if res.data:
                    record = res.data[0]
                    if record.get("news_count", 0) > 0:
                        score = record.get("sentiment_score", 0.0)
                        # Adjustment formula: mult = 1 + score * 0.25
                        sentiment_mult = 1.0 + (float(score) * 0.25)
        except Exception as se_err:
            print(f"DEBUG: Error checking sentiment for rank adjustment of {item.get('symbol')}: {se_err}")
            
        adjusted_return = raw_rar * sentiment_mult * float(item.get("sector_rank_multiplier", 1.0)) * float(item.get("council_confirmation_mult", 1.0))
        item["risk_adjusted_return"] = adjusted_return if math.isfinite(adjusted_return) else 0.0

    # Sort by risk_adjusted_return descending to prioritize safer risk-reward profiles
    results.sort(key=lambda x: x.get("risk_adjusted_return", 0.0), reverse=True)

    # Long-running model/sector stages may outlive a quote replacement.
    # Re-check the exact certified row versions immediately before publication.
    from api.recommendation_freshness import _current_quotes, candidate_close_health
    try:
        candidate_symbols = [str(item.get("symbol") or "").split(".")[0].upper() for item in results]
        latest_quotes = _current_quotes(supabase, list(dict.fromkeys(candidate_symbols)), session)
        checked = []
        for item, candidate_symbol in zip(results, candidate_symbols):
            reason = candidate_close_health(item, latest_quotes.get(candidate_symbol), session, verified_quotes)
            medium_shadow.stage(shadow_tape,"final_quote",candidate_symbol,{"result":reason})
            if reason == "verified":
                checked.append(item)
            else:
                audit.setdefault("data_rejected", []).append({"symbol": candidate_symbol, "reason": reason})
        results = checked
    except Exception:
        return no_buy("data_health_unavailable", "تعذر إعادة تأكيد أسعار الإغلاق قبل النشر.")
    if not results:
        return no_buy("data_health_unavailable", "تغيرت بيانات أسعار الإغلاق الموثقة قبل النشر؛ لم تنشأ توصيات.")

    if preview_only:
        def _rr(item):
            entry_p = float(item.get("last_close") or 0.0)
            target_p = float(item.get("target_price") or 0.0)
            stop_p = float(item.get("stop_loss") or 0.0)
            risk = entry_p - stop_p
            return round((target_p - entry_p) / risk, 2) if risk > 0 else None

        return {
            "preview": True,
            "session": expected_session(),
            "market_gate": {
                "blocked": bool(market_gate.get("blocked")),
                "reason": market_gate.get("reason"),
                "regime": market_gate.get("regime"),
            },
            "total_passed": len(results),
            "daily_limit": daily_limit,
            "candidates": [
                {
                    "symbol": item.get("symbol"),
                    "name": item.get("name"),
                    "close": item.get("last_close"),
                    "target": item.get("target_price"),
                    "stop": item.get("stop_loss"),
                    "risk_reward": _rr(item),
                    "precision": item.get("precision"),
                    "council_score": item.get("council_score"),
                    "sector": item.get("sector_name"),
                    "signal_date": item.get("date"),
                }
                for item in results[: max(daily_limit, 10)]
            ],
        }

    
    # The database RPC checks and reserves capacity atomically across workers.

    # Preserve entry-time scores/features: rescanning must not rewrite the data
    # needed to audit the original decision or advance its evaluation checkpoint.
    inserted_count = 0
    attempted_symbols = set()
    acknowledged_symbols = set()
    rejection_reasons = []
    uncertain_symbol = None

    batch_id = str(uuid.uuid4())
    for i, res_item in enumerate(results):
        if inserted_count >= daily_limit:
            break
        symbol = res_item.get("symbol")
        exchange = res_item.get("exchange", "EGX")
        if not symbol:
            continue
            
        # Calculate rich details
        rich_details = generate_arabic_rationale(res_item)
        
        row_data = {
            "batch_id": batch_id,
            "user_id": None,
            "symbol": symbol,
            "exchange": exchange,
            "name": res_item.get("name", symbol),
            "model_name": scan_resp.get("model", "model_EGX.pkl"),
            "country": "Egypt",
            "last_close": float(res_item.get("last_close", 0.0)) if res_item.get("last_close") is not None else 0.0,
            "precision": float(res_item.get("precision", 0.5)) if res_item.get("precision") is not None else 0.5,
            "signal": "BUY",
            "status": "open",
            "entry_price": float(res_item.get("last_close", 0.0)) if res_item.get("last_close") is not None else 0.0,
            "target_price": float(res_item.get("target_price", 0.0)) if res_item.get("target_price") is not None else 0.0,
            "stop_loss": float(res_item.get("stop_loss", 0.0)) if res_item.get("stop_loss") is not None else 0.0,
            "risk_adjusted_return": float(res_item.get("risk_adjusted_return", 0.0)),
            "is_public": True,
            "top_reasons": rich_details,  # Stored as jsonb
            "features": res_item.get("features", []),  # Stored as jsonb
            "rich_details": {
                "recommendation_policy": {"version": POLICY_VERSION, "max_sessions": max_sessions, "trail_pct": None},
                "management_policy": _profit_protection_policy() if os.getenv("PUBLIC_PROFIT_PROTECTION_ENABLED", "true").lower() in {"1", "true", "yes", "on"} else {},
                "entry_snapshot": {
                    "target_price": res_item.get("target_price"), "stop_loss": res_item.get("stop_loss"),
                    "price_date": res_item.get("date"), "feature_names": res_item.get("feature_names", []),
                    "council_score": res_item.get("council_score"), "validator_score": res_item.get("validator_score"),
                    "market_context": res_item.get("market_context") or market_gate.get("market_context") or {},
                    "sector": res_item.get("sector_name"),
                    "sector_context": res_item.get("sector_context") or {},
                    "execution": "published_close_reference_not_broker_fill",
                    "entry_liquidity": res_item.get("entry_liquidity"),
                    "close_verified_at": verified_quotes.get(str(symbol).split(".")[0].upper()),
                },
                "evaluation": {"last_evaluated_date": str(res_item.get("date") or dt.datetime.now(dt.timezone.utc).date().isoformat())[:10]},
            },
            "created_at": dt.datetime.utcnow().isoformat(),
            "updated_at": dt.datetime.utcnow().isoformat()
        }
        
        attempted_symbols.add(str(symbol).upper())
        try:
            publication = supabase.rpc("publish_public_recommendation", {
                "p_row": row_data, "p_daily_limit": daily_limit,
                "p_rolling_limit": rolling_limit, "p_open_limit": open_limit,
                "p_cooldown_days": 7,
            }).execute()
            published = publication.data
            if not isinstance(published, dict) or published.get("status") not in {"inserted","rejected"}:
                # A missing/malformed acknowledgement is not proof of rollback.
                raise ValueError("Unrecognized publication acknowledgement")
            medium_shadow.stage(shadow_tape,"publication_rpc",symbol, {"status":published.get("status"),"reason":published.get("reason")})
            if published.get("status") == "inserted":
                inserted_count += 1
                acknowledged_symbols.add(str(symbol).upper())
            else:
                reason = published.get("reason", "unknown")
                rejection_reasons.append(reason)
                print(f"[RECOMMENDATIONS] Skipped {symbol}: {reason}")
                if reason in {"daily_capacity", "rolling_capacity", "open_capacity"}:
                    break
        except Exception as ins_err:
            uncertain_symbol = str(symbol).upper()
            medium_shadow.stage(shadow_tape,"publication_rpc",symbol,{"status":"error","reason":type(ins_err).__name__})
            # Stop issuing requests, but inspect this exact batch once. The
            # transaction may have committed before its acknowledgement failed.
            print(f"[RECOMMENDATIONS] Publication acknowledgement unavailable: {type(ins_err).__name__}")
            break

    # Re-read the rows created by this batch from the canonical table. Telegram
    # must use the exact same persisted snapshot that the website reads.
    persisted_recommendations = []
    confirmation_error = False
    if inserted_count or uncertain_symbol:
        try:
            persisted_res = (
                supabase.table("scan_results")
                .select(
                    "id,batch_id,symbol,exchange,name,entry_price,target_price,"
                    "stop_loss,last_close,precision,status,created_at,top_reasons"
                )
                .eq("batch_id", batch_id)
                .eq("status", "open")
                .eq("exchange", "EGX")
                .eq("is_public", True)
                .order("created_at")
                .limit(daily_limit + 1)
                .execute()
            )
            rows = persisted_res.data
            if not isinstance(rows, list):
                raise ValueError("Invalid publication confirmation response")
            seen_symbols, seen_ids = set(), set()
            for row in rows:
                if not isinstance(row, dict):
                    confirmation_error = True
                    continue
                symbol = str(row.get("symbol") or "").upper()
                row_id = row.get("id")
                if (not row_id or row_id in seen_ids or symbol in seen_symbols
                        or str(row.get("batch_id")) != batch_id or row.get("exchange") != "EGX"
                        or row.get("status") != "open" or symbol not in attempted_symbols):
                    confirmation_error = True
                    continue
                seen_ids.add(row_id)
                seen_symbols.add(symbol)
                persisted_recommendations.append(row)
            if len(persisted_recommendations) > daily_limit:
                confirmation_error = True
                persisted_recommendations = persisted_recommendations[:daily_limit]
        except Exception as read_err:
            confirmation_error = True
            persisted_recommendations = []
            print(f"[RECOMMENDATIONS] Publication confirmation unavailable: {type(read_err).__name__}")

    confirmed_symbols = {str(row["symbol"]).upper() for row in persisted_recommendations}
    unresolved = (confirmation_error or not acknowledged_symbols.issubset(confirmed_symbols)
                  or bool(uncertain_symbol and uncertain_symbol not in confirmed_symbols))
    audit["publication_confirmation"] = {
        "acknowledged":inserted_count, "confirmed":len(persisted_recommendations),
        "unresolved":unresolved, "rejection_reasons":rejection_reasons,
    }
    if not persisted_recommendations:
        if unresolved:
            audit["published"] = None
            return no_buy("publication_confirmation_unavailable", "تعذر تأكيد نتيجة طلب النشر؛ حالة التوصيات غير محسومة ولا يمكن الجزم بعدم إنشائها.")
        if rejection_reasons and all(r in {"duplicate_or_cooldown","daily_capacity","rolling_capacity","open_capacity"} for r in rejection_reasons):
            audit["published"] = 0
            return no_buy("publication_capacity_or_cooldown", "لم تُضف توصيات جديدة بسبب السعة أو وجود إشارة سابقة أو فترة التهدئة.")
        audit["published"] = 0
        return no_buy("publication_not_accepted", "لم يعتمد مخزن التوصيات نشر المرشحين.")
    print(f"[RECOMMENDATIONS] Batch result: {len(persisted_recommendations)} confirmed rows ready for publication.")
    audit.update(published=len(persisted_recommendations), reason_code="published",technical_block=False)
    if unresolved:
        partial_reason = "تم تأكيد بعض التوصيات، لكن نتيجة باقي طلبات النشر غير محسومة."
        audit.update(reason_code="publication_confirmation_incomplete", reason=partial_reason, technical_block=True)
        if run_context is not None:
            run_context.update(no_buy_reason_code="publication_confirmation_incomplete",no_buy_reason=partial_reason)
    if shadow_tape is not None:
        for confirmed in persisted_recommendations:
            medium_shadow.stage(shadow_tape,"publication_confirmed",confirmed.get("symbol"),{"status":"persisted"})
    medium_shadow.save(shadow_tape,audit,session,verified_quotes)
    _persist_recommendation_decision_audit(audit)

    # A manual publication does not pass through the daily job's cache step.
    # Without this, the website keeps serving the previous cached query result.
    if persisted_recommendations and str((run_context or {}).get("trigger", "")).startswith("manual"):
        _revalidate_recommendation_cache()

    # Notify Stocks Score subscribers with beautiful detailed summary card
    try:
        web_origin = get_web_origin()
        current_date = dt.datetime.now(ZoneInfo("Africa/Cairo")).strftime("%Y-%m-%d")

        # A confirmed manual observation is not an automatic model recommendation.
        model_delivery_rows = [row for row in persisted_recommendations if not _is_manual_medium_row(row)]
        if not model_delivery_rows:
            return len(persisted_recommendations)
        telegram_message = _build_daily_recommendations_message(
            model_delivery_rows,
            current_date,
            web_origin,
        )
        
        delivered = False
        if _telegram_recommendation_writes_enabled():
            delivered = _notify_central_telegram(telegram_message, "daily_recommendations")
        else:
            print("[RECOMMENDATIONS] Telegram recommendation delivery is read-only/disabled.")
        print(f"[RECOMMENDATIONS] {'Delivered' if delivered else 'Failed to deliver'} detailed recommendations for Telegram.")
        
        # Record today's date in market_cache to track sent status
        try:
            # The sender is asynchronous, so a queued message is not proof of
            # delivery. Keep the audit trail explicit and do not mark it sent
            # until the Telegram sender confirms ok=true.
            cache_res = supabase.table("market_cache").select("payload").eq("cache_key", "telegram_recommendations_sent").maybe_single().execute()
            existing_payload = getattr(cache_res, "data", None) if cache_res is not None else None
            payload = existing_payload.get("payload") if isinstance(existing_payload, dict) and existing_payload.get("payload") else {"sent_dates": [], "queued_dates": []}
            receipts = _telegram_receipts_with_ids(delivered)
            if delivered and receipts:
                _add_medium_delivery(payload, current_date, model_delivery_rows, receipts)
                supabase.table("market_cache").upsert({
                    "cache_key": "telegram_recommendations_sent",
                    "country": "Egypt",
                    "payload": payload,
                    "computed_at": dt.datetime.utcnow().isoformat()
                }).execute()
                print("[RECOMMENDATIONS] Recorded confirmed Telegram delivery status.")
        except Exception as cache_err:
            print(f"[RECOMMENDATIONS] Failed to record telegram sent status: {cache_err}")
    except Exception as e:
        print(f"[RECOMMENDATIONS] Telegram notify error: {e}")

    return len(persisted_recommendations)


def _daily_medium_quote_cache(fetch):
    """Share only verified provider responses across a single daily phase.

    A missing symbol stays missing for this phase; callers still validate the
    delayed timestamp against their own current clock. Do not retry a rejected
    provider after an HTTP/auth/rate-limit response.
    """
    attempted, cache = set(), {}
    blocked = False

    def shared(symbols, now, diagnostics):
        nonlocal blocked
        requested = list(dict.fromkeys(symbols))
        missing = [symbol for symbol in requested if symbol not in attempted]
        if missing and not blocked:
            attempted.update(missing)
            batch_diagnostics = {}
            result = fetch(missing, now, batch_diagnostics)
            diagnostics.update(batch_diagnostics)
            if not isinstance(result, dict):
                raise ValueError("unrecognized_provider_payload")
            cache.update({symbol: row for symbol, row in result.items() if symbol in missing})
            if batch_diagnostics.get("quote_error"):
                blocked = True
        return {symbol: cache[symbol] for symbol in requested if symbol in cache}

    return shared


def _refresh_market_status_cache():
    """Refresh exact benchmark history with free providers; missing series fail closed."""
    from api.free_data_provider import get_market_status_free
    from api.egx_index_identity import benchmark_context_current, expected_index_session, index_series_duplicate
    
    base_dir = os.path.dirname(os.path.abspath(__file__))
    
    try:
        # Fetch market data using free providers
        res_data = get_market_status_free(period="1y")
        egx30_data = res_data.get("egx30", [])
        egx100_data = res_data.get("egx100", [])
        usdegp_data = res_data.get("usdegp", [])
        context = res_data.get("market_context") or {}
        duplicate_indices = bool(res_data.get("index_identity_conflict")) or index_series_duplicate(egx30_data, egx100_data)
        gate_ready = benchmark_context_current(context, expected_index_session()) and not duplicate_indices
        if duplicate_indices:
            res_data["egx30"], res_data["egx100"] = [], []
            res_data["index_identity_conflict"] = True
            context["egx30"], context["egx100"] = {}, {}
        if not gate_ready:
            res_data["reject_buys"] = True
            res_data["regime"] = "unavailable"
            context.update(data_incomplete=True, reject_buys=True, market_stress=False, regime="unavailable")
            res_data["market_context"] = context

        regime = res_data.get("regime", "sideways")
        egx30_return = res_data.get("egx30_return", 0.0)
        
        print(f"[MARKET_STATUS] Fetched market data (FREE): {len(egx30_data)} EGX30 rows, {len(usdegp_data)} USD/EGP rows, regime={regime}")
        
        # Save to local file cache in api/symbols_data/market_status.json
        cache_path = os.path.join(base_dir, "symbols_data", "market_status.json")
        
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        with open(cache_path, "w", encoding="utf-8") as f:
            json.dump(res_data, f, ensure_ascii=False, indent=2)
        print(f"[MARKET_STATUS] Market status cache successfully saved to {cache_path}")

        # Save to market_cache table in Supabase
        cache_persisted = False
        try:
            stock_ai._init_supabase()
            _sb = stock_ai.supabase
            if _sb:
                _sb.table("market_cache").upsert({
                    "cache_key": "market_status_Egypt",
                    "country": "Egypt",
                    "payload": res_data,
                    "computed_at": dt.datetime.now(dt.timezone.utc).isoformat()
                }).execute()
                cache_persisted = True
                print("[MARKET_STATUS] Market status successfully upserted to market_cache in Supabase")
        except Exception as se_cache:
            print(f"[MARKET_STATUS] Failed to upsert to market_cache table in Supabase: {se_cache}")

        # Upsert index rows to Supabase so the runtime fallback always has fresh data
        failed_index_writes = set()
        try:
            stock_ai._init_supabase()
            _sb = stock_ai.supabase
            if _sb:
                INDEX_META = [
                    ("EGX30", "INDX", [] if duplicate_indices else egx30_data),
                    ("EGX100", "INDX", [] if duplicate_indices else egx100_data),
                    ("USDEGP", "FOREX", usdegp_data),
                ]
                
                # Ensure these index symbols exist in stock_fundamentals to satisfy foreign key constraints
                for idx_symbol, idx_exchange, _ in INDEX_META:
                    try:
                        _sb.table("stock_fundamentals").upsert({
                            "symbol": idx_symbol,
                            "exchange": idx_exchange,
                            "data": {
                                "company_name": f"{idx_symbol} Index/Rate",
                                "country": "Egypt"
                            },
                            "updated_at": dt.datetime.now(dt.timezone.utc).isoformat()
                        }, on_conflict="symbol,exchange").execute()
                    except Exception as fe:
                        print(f"[MARKET_STATUS] Warning: Failed to ensure {idx_symbol} in fundamentals: {fe}")
                        
                total_upserted = 0
                for idx_symbol, idx_exchange, idx_rows in INDEX_META:
                    if not idx_rows or not isinstance(idx_rows, list):
                        continue
                    batch = []
                    for r in idx_rows:
                        try:
                            d = r.get("date", r.get("Date"))
                            if not d:
                                continue
                            batch.append({
                                "symbol": idx_symbol,
                                "exchange": idx_exchange,
                                "date": str(d)[:10],
                                "open": float(r.get("open", r.get("Open", 0)) or 0),
                                "high": float(r.get("high", r.get("High", 0)) or 0),
                                "low": float(r.get("low", r.get("Low", 0)) or 0),
                                "close": float(r.get("close", r.get("Close", 0)) or 0),
                                "volume": int(float(r.get("volume", r.get("Volume", 0)) or 0)),
                            })
                        except Exception:
                            continue
                    # Chunk to avoid request size limits
                    for i in range(0, len(batch), 100):
                        chunk = batch[i:i + 100]
                        try:
                            _sb.table("stock_prices").upsert(chunk, on_conflict="symbol,exchange,date").execute()
                            total_upserted += len(chunk)
                        except Exception as ue:
                            if idx_exchange == "INDX":
                                failed_index_writes.add(idx_symbol)
                            print(f"[MARKET_STATUS] Index upsert chunk failed for {idx_symbol}: {ue}")
                if total_upserted:
                    print(f"[MARKET_STATUS] Upserted {total_upserted} index price rows to Supabase")
        except Exception as ie:
            failed_index_writes.add("index_write_unavailable")
            print(f"[MARKET_STATUS] Index Supabase upsert skipped: {ie}")
        
        # Update macro history correlation cache
        try:
            from api.macro_correlation import build_or_update_macro_history
            macro_history = build_or_update_macro_history()
            print("[MARKET_STATUS] Macro correlation history cache updated successfully")

            # Pre-calculate and cache individual stock macro correlations in Supabase
            try:
                from api.symbols_local import load_symbols_for_country
                from api.macro_correlation import calculate_macro_correlation
                symbols_data = load_symbols_for_country("Egypt")
                syms = sorted(set(
                    str(row.get("Symbol", row.get("symbol", row.get("Code", "")))).strip().upper()
                    for row in symbols_data
                    if str(row.get("Symbol", row.get("symbol", row.get("Code", "")))).strip()
                ))
                syms = [s for s in syms if s and s != "COMI"]
                bulk_prices = stock_ai._get_exchange_bulk_data("EGX", bypass_min_limit=True, cache_ttl_seconds=7200) or {}

                def _bulk_stock_series(sym_code: str):
                    df_sym = bulk_prices.get(sym_code)
                    if df_sym is None or df_sym.empty:
                        return None
                    close_col = "Close" if "Close" in df_sym.columns else ("close" if "close" in df_sym.columns else None)
                    if not close_col:
                        return None
                    s = df_sym[close_col]
                    idx_dates = [str(idx)[:10] for idx in df_sym.index]
                    rows = [
                        {"date": d_str, "close": float(val)}
                        for d_str, val in zip(idx_dates, s.values)
                        if d_str >= "2024-06-01" and val is not None and np.isfinite(val)
                    ]
                    return rows or None

                print(f"[MARKET_STATUS] Pre-calculating macro correlations for {len(syms)} EGX symbols...")
                correlation_cache_rows = []
                for sym in syms:
                    try:
                        res_corr = calculate_macro_correlation(
                            sym,
                            macro_data=macro_history,
                            stock_data=_bulk_stock_series(sym),
                        )
                        if res_corr and res_corr.get("symbol"):
                            correlation_cache_rows.append({
                                "cache_key": f"macro_correlation_{sym}",
                                "country": "Egypt",
                                "payload": res_corr,
                                "computed_at": dt.datetime.now(dt.timezone.utc).isoformat()
                            })
                    except Exception as sym_err:
                        print(f"[MARKET_STATUS] Error calculating correlation for {sym}: {sym_err}")

                if correlation_cache_rows:
                    from api.stock_ai import supabase as _sb
                    # Upsert in chunks of 50 to avoid request payload limits
                    for i in range(0, len(correlation_cache_rows), 50):
                        chunk = correlation_cache_rows[i:i + 50]
                        _sb.table("market_cache").upsert(chunk, on_conflict="cache_key,country").execute()
                    print(f"[MARKET_STATUS] Successfully cached {len(correlation_cache_rows)} individual stock correlations in Supabase")
            except Exception as e_indiv:
                print(f"[MARKET_STATUS] Failed to pre-calculate individual correlations: {e_indiv}")

        except Exception as me:
            print(f"[MARKET_STATUS] Error updating macro correlation cache: {me}")
            
        if not cache_persisted or failed_index_writes:
            return False, "Market status persistence incomplete (cache or index write failed)"
        if not gate_ready:
            return False, "Market status saved fail-closed: exact benchmark data incomplete, duplicate, or stale"
        return True, "Market status cache updated successfully (using FREE data providers)"
    except Exception as e:
        print(f"[MARKET_STATUS] Error fetching market status: {e}")
        return False, f"Error: {e}"


def update_market_heatmap():
    """
    Fetch all active EGX symbols, their latest prices, volume, percent change,
    and fundamentals (sector), then upsert into public.market_heatmap.
    """
    print("\n>>> STEP 2.7: Pre-computing and saving Sector Heatmap to Supabase...")
    try:
        from api.symbols_local import load_symbols_for_country
        symbols_data = load_symbols_for_country("Egypt")
        if not symbols_data:
            print("[HEATMAP] No symbols loaded for Egypt.")
            return False, "No symbols loaded"

        symbol_pairs = []
        company_names = {}
        for row in symbols_data:
            sym = str(row.get("Code", row.get("Symbol", ""))).strip()
            ex = str(row.get("Exchange", "")).strip()
            name = str(row.get("Name", row.get("Company", sym))).strip()
            if sym and ex:
                symbol_pairs.append((sym, ex))
                company_names[f"{sym}|{ex}"] = name

        # Fetch fundamentals and technicals
        from api.routers.scan_tech import _fetch_company_fundamentals, _fetch_latest_technical_indicators
        fundamentals = _fetch_company_fundamentals(symbol_pairs)
        tech_rows = _fetch_latest_technical_indicators(symbol_pairs)

        def _local_safe_float(val, default=0.0):
            try:
                if val is None:
                    return default
                return float(val)
            except Exception:
                return default

        # Build list of records to insert
        records_to_upsert = []
        captured_at = dt.datetime.now(dt.timezone.utc).isoformat()
        
        for sym, ex in symbol_pairs:
            key = f"{sym}|{ex}"
            tech = tech_rows.get(key)
            fund = fundamentals.get(key) or {}

            close = _local_safe_float(tech.get("close") if tech else None)
            volume = _local_safe_float(tech.get("volume") if tech else None)
            change_pct = _local_safe_float(tech.get("change_pct") if tech else None)
            cmf_20 = _local_safe_float(tech.get("cmf_20") if tech else None)
            raw_sec = fund.get("Sector", fund.get("sector", fund.get("industry", "Speculative Sector")))
            
            # Using close * volume as cap/money_flow proxy
            cap = (close * volume) if (close and volume) else 0.0

            records_to_upsert.append({
                "exchange": ex,
                "symbol": sym,
                "sector": raw_sec,
                "change_pct": change_pct,
                "cmf_20": cmf_20,
                "volume": volume,
                "cap": cap,
                "source": "daily_job",
                "captured_at": captured_at
            })

        if records_to_upsert:
            # Preserve the old data and gate semantics. One bounded PostgREST
            # insert avoids exposing a partly inserted cohort to readers.
            if len(records_to_upsert) > 500:
                return False, "Heatmap snapshot exceeds atomic 500-row bound"
            supabase.table("market_heatmap").insert(records_to_upsert).execute()
            # Prune only after the complete append succeeds.
            # Keep enough daily snapshots for the liquidity timeline and historical drill-down.
            try:
                retention_cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=120)).isoformat()
                supabase.table("market_heatmap").delete().lt("captured_at", retention_cutoff).execute()
            except Exception as del_err:
                print(f"[HEATMAP] Failed to prune old heatmap records: {del_err}")

            print(f"[HEATMAP] Successfully saved {len(records_to_upsert)} records to market_heatmap.")
            return True, f"Saved {len(records_to_upsert)} symbols"
        else:
            return False, "No records to save"
    except Exception as e:
        print(f"[HEATMAP] Error pre-computing heatmap: {e}")
        return False, str(e)


async def run_daily_job(dry_run: bool = False, model_filter: str = None, skip_sync: bool = False, trigger: str = "manual", phase: str = "close", resume_job_id: str = None):
    if phase not in {"morning", "midday", "close"}:
        raise ValueError("Invalid daily job phase")
    if dry_run:
        # Production job helpers write to the database and may send messages.
        # A safe dry-run must not initialize or execute any production stage.
        return {"status": "dry_run", "outcome": "not_executed", "phase": phase,
                "message": "Read-only dry-run: no stages executed; use isolated fixtures for full replay."}
    print(f"--- Daily Bot Run Job Started: {dt.datetime.now()} ---")
    if model_filter:
        print(f"[FILTER] Running only for model: {model_filter}")
    if skip_sync:
        print("[SKIP] Price synchronization will be skipped.")

    _init_supabase()
    if not stock_ai.supabase:
        print("[ERROR] Supabase client could not be initialized.")
        return {"outcome": "failed", "error": "Supabase client could not be initialized"}

    job_run_id = str(uuid.uuid4())
    job_start_time = dt.datetime.now(dt.timezone.utc).isoformat()
    steps_log = []
    active_steps = {}
    rss_stage_progress = {}
    symbols_raw = []
    total_symbols = 0
    market_gate_context: Dict[str, Any] = {"blocked": True, "reason": "Awaiting current-session market assessment."}
    generated_count = 0
    critical_lane = None
    evaluation = None
    daily_bulk_prices: Dict[str, pd.DataFrame] = {}
    daily_bulk_cache_ttl = 2 * 60 * 60
    observed_quotes = None
    job_status = "running"

    if resume_job_id:
        saved = (stock_ai.supabase.table('daily_job_runs').select('id,job_type,status,started_at,steps,total_symbols')
                 .eq('id', resume_job_id).limit(1).execute()).data or []
        if not saved:
            raise ValueError('Continuation job not found')
        original = saved[0]
        session_date = dt.datetime.fromisoformat(original['started_at'].replace('Z', '+00:00')).astimezone(ZoneInfo('Africa/Cairo')).date()
        if (original['status'] == 'running' or session_date != dt.datetime.now(ZoneInfo('Africa/Cairo')).date()
                or original['job_type'] != ('daily_morning' if phase == 'morning' else ('daily_midday' if phase == 'midday' else 'daily_bot'))):
            raise ValueError('Only the stopped current-session matching phase may continue')
        job_run_id, job_start_time = original['id'], original['started_at']
        steps_log = json.loads(original['steps']) if isinstance(original['steps'], str) else list(original['steps'] or [])
        from api.daily_job_outcome import effective_daily_steps
        from api.price_sync_policy import price_sync_coverage
        prior_prices = next((s for s in effective_daily_steps(steps_log) if s['step'] == 'sync_prices'), {})
        total_symbols = (price_sync_coverage(prior_prices) or (0, original.get('total_symbols') or 0))[1]
        prior_generation = next((s for s in effective_daily_steps(steps_log) if s['step'] == 'generate_recommendations'), {})
        generated_count = int(prior_generation.get('count') or 0)

    def _persist_job(status: str):
        nonlocal job_status
        job_status = status
        try:
            health = summarise_daily_steps(steps_log if status != "running" else [
                step for step in steps_log if step.get("status") != "started"
            ])
            stock_ai.supabase.table("daily_job_runs").upsert({
                "id": job_run_id,
                "job_type": "daily_morning" if phase == "morning" else ("daily_midday" if phase == "midday" else "daily_bot"),
                "status": status,
                "started_at": job_start_time,
                "completed_at": dt.datetime.utcnow().isoformat() if status in ("completed", "failed") else None,
                "steps": json.dumps(steps_log),
                "total_symbols": total_symbols,
                "trigger": "manual" if str(trigger).lower() == "manual" else "scheduled",
                "error": health["error"],
            }).execute()
        except Exception as e:
            print(f"[JOB] Failed to persist job run: {e}")

    def _append_step_log(step_name: str, status: str, details: str = "", count: int = 0, extra: Optional[Dict[str, Any]] = None):
        payload = {
            "step": step_name,
            "status": status,
            "details": str(details or "")[:1000],
            "count": int(count or 0),
            "timestamp": dt.datetime.utcnow().isoformat(),
            "sequence": len(steps_log) + 1,
        }
        if extra:
            payload.update(extra)
        if resume_job_id:
            payload['continuation_attempt'] = 1
        steps_log.append(payload)
        _persist_job(job_status)

    def _start_step(step_name: str, details: str = ""):
        active_steps[step_name] = time.time()
        _append_step_log(step_name, "started", details, 0)

    def _rss_progress(stage_name, progress):
        rss_stage_progress[stage_name] = progress
        # Update the active ledger entry instead of appending hundreds of rows.
        for entry in reversed(steps_log):
            if entry.get('step') == stage_name and entry.get('status') == 'started':
                entry.update(progress=progress, timestamp=dt.datetime.now(dt.timezone.utc).isoformat(),
                             details=f"RSS {progress['processed']}/{progress['total']}; {progress['rss_succeeded']} valid feeds")
                _persist_job('running')
                break

    def _stage_needed(step_name):
        if not resume_job_id:
            return True
        from api.daily_continuation import stage_decision
        action, reason = stage_decision(steps_log, step_name, phase)
        if action == 'blocked':
            _append_step_log(step_name, 'blocked', reason, 0, {'execution_started': False})
        print(f'[DAILY-CONTINUATION] {step_name}: {action} — {reason}')
        return action == 'execute'

    def _record_step(step_name: str, success: bool, details: str = "", count: int = 0, failed_symbols=None,
                     coverage=None, provider_success=None, failure_details=None, verified_quotes=None):
        started_at = active_steps.pop(step_name, None)
        status = "success" if success else "failed"
        if success and str(details or "").strip().lower().startswith("skipped"):
            status = "skipped"
        extra = {}
        if failed_symbols is not None:
            extra['failed_symbols'] = failed_symbols
        for field, value in (('coverage', coverage), ('provider_success', provider_success),
                             ('failure_details', failure_details), ('verified_quotes', verified_quotes)):
            if value is not None:
                extra[field] = value
        if started_at is not None:
            extra["duration_ms"] = int((time.time() - started_at) * 1000)
        _append_step_log(step_name, status, details, count, extra)

        if not success and status == "failed":
            alert_msg = (
                f"⚠️ *تنبيه فشل StokScan AI*:\n"
                f"• الخطوة: *{step_name}* فشلت\n"
                f"• التفاصيل: {str(details)[:300]}"
            )
            print(f"[TELEGRAM_ALERT] Immediate step failure (Telegram notification disabled): {alert_msg}")
            # Disabled sending system step failure alerts to the group
            # try:
            #     _notify_central_telegram(alert_msg, f"step_failure_{step_name}")
            # except Exception as e_alert:
            #     print(f"[TELEGRAM_ALERT] Failed to send immediate step failure alert: {e_alert}")

    def _close_quote_evidence():
        from api.recommendation_freshness import evidence_from_steps
        evidence = evidence_from_steps(steps_log)
        if critical_lane is not None:
            unresolved = set(critical_lane.unverified_symbols)
            evidence = {key: stamp for key, stamp in evidence.items() if key not in unresolved}
            evidence.update(critical_lane.verified_quotes)
        return evidence

    def _finish_critical_prices():
        nonlocal critical_lane, evaluation
        if critical_lane is None:
            return
        results = critical_lane.finish()
        verified_quotes = critical_lane.verified_quotes
        critical_lane = None
        repaired = [sym for sym, result in results.items() if result['verified'] and result['fetched']]
        unresolved = [sym for sym, result in results.items() if not result['verified']]
        _record_step('critical_recommendation_prices', not unresolved,
                     json.dumps(results, ensure_ascii=False), len(results) - len(unresolved), failed_symbols=unresolved, verified_quotes=verified_quotes)
        if repaired:
            try:
                stock_ai.clear_exchange_bulk_cache('EGX')
                bulk = stock_ai._get_exchange_bulk_data('EGX', bypass_min_limit=True, cache_ttl_seconds=daily_bulk_cache_ttl)
                records = []
                for sym in repaired:
                    records.extend(calculate_indicators_for_symbol(sym, 'EGX', bulk.get(sym)) or [])
                if records:
                    _batch_upsert_indicators(records, batch_size=200)
            except Exception as repair_error:
                _record_step('critical_recommendation_indicators', False, type(repair_error).__name__)
            pending = [sym for sym in repaired if evaluation is not None
                       and sym in {row['symbol'] for row in evaluation['blocked_symbols']}]
            if pending and phase == 'close' and _stage_needed('evaluate_recommendations_late'):
                _start_step('evaluate_recommendations_late', 'Review only repaired open recommendations')
                try:
                    late = evaluate_old_recommendations(return_report=True, symbols=pending, verified_quotes=_close_quote_evidence())
                except Exception as repair_error:
                    _record_step('evaluate_recommendations_late', False, type(repair_error).__name__)
                    return
                _record_step('evaluate_recommendations_late', not (late['blocked'] or late['errors']), json.dumps(late), late['evaluated'])
                if evaluation is not None:
                    evaluation['blocked_symbols'] = [r for r in evaluation['blocked_symbols'] if r['symbol'] not in pending] + late['blocked_symbols']
                    evaluation['blocked'] = len(evaluation['blocked_symbols'])
                    for field in ('evaluated', 'updated', 'closed', 'adjusted', 'unchanged', 'errors'):
                        evaluation[field] += late[field]
                    _record_step('evaluate_recommendations', not (evaluation['blocked'] or evaluation['errors']), json.dumps(evaluation), evaluation['evaluated'])

    async def _check_reviewed_pending_watches(*, after_price_sync=False):
        # Public Medium delayed-point checks; short and fast remain separate.
        try:
            from api.manual_medium_watch_checks import audit_reviewed_watch_phase, review_enabled
            from api.manual_medium_activate import (
                fetch_reviewed_watch_quotes, lifecycle_ready, run_approved_intraday_activation, runtime_ready,
            )
            shared_quote = None
            if phase in {"morning", "midday"}:
                shared_quote = _daily_medium_quote_cache(fetch_reviewed_watch_quotes)
            if not after_price_sync and (lifecycle_ready() or phase in {"morning","midday"}):
                from api.manual_medium_observed_exit import review_active_same_day_observed_watches
                lifecycle=await asyncio.to_thread(review_active_same_day_observed_watches, stock_ai.supabase, phase,
                                                  quote_fetch=shared_quote,
                                                  close_versions=_close_quote_evidence() if phase == "close" else None)
                prior_reviews=lifecycle.get("prior_reviews") or {}
                if prior_reviews:
                    counts={}
                    for verdict in prior_reviews.values():
                        label=str(verdict.get("reason") or verdict.get("status") or "unknown")
                        counts[label]=counts.get(label,0)+1
                    _append_step_log("public_medium_prior_session_stop_review","success",
                        json.dumps({"verdicts":counts,"capacity_reached":lifecycle.get("prior_capacity_reached")}),len(prior_reviews))
            if runtime_ready():
                activate = await asyncio.to_thread(run_approved_intraday_activation, stock_ai.supabase, phase,
                                                   quote_fetch=shared_quote)
                checked_active = activate.get("plans") or {}
                if checked_active:
                    verdict_counts = {}
                    for verdict in checked_active.values():
                        label = str(verdict.get("reason") or verdict.get("status") or "unknown")[:120]
                        verdict_counts[label] = verdict_counts.get(label, 0) + 1
                    timing = "After price sync" if after_price_sync else "Initial"
                    provider_error = activate.get("quote_error")
                    _append_step_log("manual_medium_intraday_activation", "success",
                                     f"{timing}; no presumed fills; {json.dumps(verdict_counts, ensure_ascii=False)}"
                                     + (f"; provider={provider_error}" if provider_error else ""),
                                     len(checked_active))
            if after_price_sync or not review_enabled():
                return
            result = await asyncio.to_thread(
                audit_reviewed_watch_phase, stock_ai.supabase, phase, job_run_id,
                quote_fetch=shared_quote,
                close_versions=_close_quote_evidence() if phase == "close" else None, persist=True,
            )
            state=result.get("status")
            checked=int(result.get("count",0))
            if state in {"checked_no_activation","already_checked"}:
                _append_step_log("manual_medium_watch_observation", "success",
                                 f"{state}; {checked} reviewed without activation", checked)
            elif state != "no_approved_pending_watches":
                _append_step_log("manual_medium_watch_observation", "skipped",
                                 f"Pending manual watch evidence: {state}", 0)
        except Exception as error:
            # This optional check must never block the tested daily pipeline.
            print(f"[MANUAL_MEDIUM] Watch evidence unavailable ({type(error).__name__})")

    try:
        # Initial status insert
        _persist_job("running")
        if not dry_run and phase in {"morning","midday"}:
            await _check_reviewed_pending_watches()
        # 0. Inventory refresh is an independent early-UTC weekly job.
        # Close only reads its evidence; no late paid retry after consuming quota.
        if phase == "close":
            if _stage_needed('sync_inventory'):
                _start_step("sync_inventory", "Checking early weekly EGX inventory evidence")
                from api.egx_inventory import weekly_inventory_status
                inv_ok, inv_count, inv_msg = weekly_inventory_status(stock_ai.supabase)
                _record_step("sync_inventory", inv_ok, inv_msg, inv_count)
                print(f"[INVENTORY] {inv_msg}")
        else:
            if _stage_needed('sync_inventory'):
                _record_step("sync_inventory", True, "Skipped - independent early weekly inventory worker", 0)

        # Fundamentals move slower than prices and indicators. Refresh them
        # once per quarter, in the Sunday close run, when the oldest persisted
        # snapshot is at least 90 days old. A failed provider call never
        # replaces the existing snapshot.
        if _stage_needed('quarterly_fundamentals'):
            _start_step("quarterly_fundamentals", "Checking quarterly EGX fundamentals refresh")
            if _should_run_quarterly_fundamentals(trigger, phase):
                due, due_reason = _quarterly_fundamentals_due_for_client(supabase)
                if due:
                    if not symbols_raw:
                        symbols_raw = _fetch_egx_symbols()
                        symbols_raw = _filter_active_symbols(symbols_raw)
                    try:
                        fund_ok, fund_msg, fund_count = _refresh_egx_fundamentals_from_tradingview(symbols_raw)
                        _record_step("quarterly_fundamentals", fund_ok, fund_msg, fund_count)
                    except Exception as fund_error:
                        _record_step("quarterly_fundamentals", False, str(fund_error)[:200], 0)
                else:
                    _record_step("quarterly_fundamentals", True, f"Skipped - {due_reason}", 0)
            else:
                _record_step("quarterly_fundamentals", True, "Skipped - scheduled Sunday close only", 0)

        # 1. Sync prices
        if not skip_sync:
            print("\n>>> STEP 1: Syncing daily prices from TradingView...")
            if _stage_needed('sync_prices'):
                _start_step("sync_prices", "Syncing EGX daily prices from TradingView")
                try:
                    if not symbols_raw:
                        symbols_raw = _fetch_egx_symbols()  # PERF: cached — reused across steps 1, 2, 2.5
                        symbols_raw = _filter_active_symbols(symbols_raw)
                    symbols = [f"{sym}.EGX" for sym in symbols_raw if sym]
                    total_symbols = len(symbols)
                    print(f"[SYNC] Found {total_symbols} symbols to sync.")
                    syncer = get_smart_sync()

                    def _price_progress(progress):
                        # Update the existing started entry instead of growing the
                        # audit on every stock. This is a heartbeat, never success.
                        entry = next(step for step in reversed(steps_log)
                                     if step['step'] == 'sync_prices' and step['status'] == 'started')
                        entry.update({
                            'details': f"Processing {progress['processed']}/{progress['total']} symbols; {progress['success']} synced",
                            'count': progress['processed'],
                            'timestamp': dt.datetime.now(dt.timezone.utc).isoformat(),
                            'progress': progress,
                        })
                        _persist_job('running')

                    verification_start = dt.datetime.now(dt.timezone.utc)
                    sync_result = syncer.sync_exchange_prices("EGX", symbols, max_days=365, refresh_latest=True,
                                                             on_progress=_price_progress)
                    from api.daily_price_verification import verify_daily_prices
                    from api.recommendation_freshness import expected_session
                    sync_result = verify_daily_prices(stock_ai.supabase, sync_result, expected_session(), verification_start,
                                                      fallback=not dry_run, expected_tickers=symbols)
                    # The sync provider must positively verify quote observation
                    # timestamps. Never turn a daily OHLC date into a live quote.
                    observed_quotes = sync_result.get('observed_quotes')
                    # The writer has finished: discard stale scanner data before the
                    # job preloads its one shared EGX snapshot below.
                    stock_ai.clear_exchange_bulk_cache("EGX")
                    from api.daily_stage_recovery import clear_egx_candle_cache
                    clear_egx_candle_cache()
                    _record_step("sync_prices", sync_result.get("success", 0) == total_symbols and total_symbols > 0,
                                 f"Synced {sync_result.get('success', 0)}/{total_symbols} symbols", total_symbols,
                                 failed_symbols=[sym for sym, outcome in sync_result.get('results', {}).items()
                                                 if not outcome.get('success')],
                                 coverage=sync_result.get('coverage'),
                                 provider_success=sync_result.get('provider_success'),
                                 failure_details=sync_result.get('failure_details'),
                                 verified_quotes=sync_result.get('verified_quotes'))
                except Exception as e:
                    _record_step("sync_prices", False, str(e)[:200], 0, verified_quotes={})
                    print(f"[SYNC] Error: {e}")
        else:
            print("\n>>> STEP 1: Skipping price sync (--skip-sync).")
            if _stage_needed('sync_prices'):
                _record_step("sync_prices", True, "Skipped", 0)

        if not dry_run and not skip_sync and phase in {"morning", "midday"}:
            # The opening snapshot can predate the first delayed print. Check
            # again with a new phase cache; sync success is not quote proof.
            await _check_reviewed_pending_watches(after_price_sync=True)

        if not dry_run and _stage_needed('critical_recommendation_prices'):
            _start_step('critical_recommendation_prices', 'Verify and repair open-recommendation quotes in a parallel bounded lane')
            try:
                from api.recommendation_freshness import CriticalPriceLane, expected_session
                from api.daily_job_outcome import effective_daily_steps
                price_result = next((s for s in effective_daily_steps(steps_log) if s['step']=='sync_prices'), {})
                critical_lane = CriticalPriceLane(
                    stock_ai.supabase, job_run_id, expected_session(), price_result.get('failed_symbols'),
                    verified_quotes=price_result.get('verified_quotes'), require_close=phase == 'close',
                )
            except Exception as critical_error:
                _record_step('critical_recommendation_prices', False, str(critical_error)[:300])

        # 2. Calculate technical indicators (parallel + batch upsert)
        print("\n>>> STEP 2: Calculating technical indicators (parallel)...")
        if _stage_needed('calculate_indicators'):
            _start_step("calculate_indicators", "Calculating technical indicators in parallel and upserting results")
            if not symbols_raw:
                symbols_raw = _fetch_egx_symbols()
                symbols_raw = _filter_active_symbols(symbols_raw)
                if not total_symbols:
                    total_symbols = len(symbols_raw)
            ind_success = 0
            ind_fail = 0
            all_indicator_records = []
            try:
                from concurrent.futures import ThreadPoolExecutor, as_completed

                # One exchange-level load replaces one Supabase request per symbol.
                # It is also reused by both ML scans and historical similarity.
                daily_bulk_prices = stock_ai._get_exchange_bulk_data(
                    "EGX",
                    bypass_min_limit=True,
                    cache_ttl_seconds=daily_bulk_cache_ttl,
                )
            
                # Persist the last completed session before this run replaces
                # mutable technical snapshots. Recovery uses this SAME bulk
                # history and cannot inspect bars from the current session.
                if not dry_run:
                    try:
                        from api.scanner_alerts_engine import (
                            _previous_egx_session, load_egx_scanner_baseline,
                        )
                        prior = _previous_egx_session(dt.datetime.now(ZoneInfo("Africa/Cairo")).date())
                        baseline = load_egx_scanner_baseline(
                            prior, price_history=daily_bulk_prices,
                            calculate=calculate_indicators_for_symbol,
                        )
                        print(f"[SCANNER_BASELINE] {prior}: {len(baseline.get('indicators', []))}/"
                              f"{baseline.get('expected_symbols', 0)} {baseline.get('reason')}")
                    except Exception as baseline_error:
                        print(f"[SCANNER_BASELINE] Preparation failed: {type(baseline_error).__name__}")

                def _calc_one(sym):
                    try:
                        return sym, calculate_indicators_for_symbol(
                            sym,
                            "EGX",
                            daily_bulk_prices.get(sym.upper()),
                        ), None
                    except Exception as e:
                        return sym, [], e

                import os as _os
                ind_workers = min(4, max(2, _os.cpu_count() or 2))
                with ThreadPoolExecutor(max_workers=ind_workers) as executor:
                    futures = {executor.submit(_calc_one, sym): sym for sym in symbols_raw}
                    for future in as_completed(futures):
                        sym, records, err = future.result()
                        if err:
                            ind_fail += 1
                            print(f"[INDICATORS] Error for {sym}: {err}")
                        else:
                            ind_success += 1
                            all_indicator_records.extend(records)
            
                # Batch upsert all records at once
                if all_indicator_records:
                    print(f"[INDICATORS] Batch upserting {len(all_indicator_records)} records...")
                    _batch_upsert_indicators(all_indicator_records, batch_size=200)
            
                from api.recommendation_freshness import current_indicator_symbols, expected_session
                from api.daily_job_outcome import effective_daily_steps
                sync_step = next((step for step in effective_daily_steps(steps_log) if step.get("step") == "sync_prices"), {})
                source_evidence = _close_quote_evidence() if sync_step.get("verified_quotes") is not None else None
                indicator_session = expected_session()
                current_symbols = current_indicator_symbols(all_indicator_records, symbols_raw, indicator_session, source_evidence)
                _record_step("calculate_indicators", ind_fail == 0 and bool(current_symbols),
                             f"{ind_success} processed, {ind_fail} failed, {len(all_indicator_records)} records; "
                             f"{len(current_symbols)} current-session symbols / "
                             f"{len(source_evidence) if source_evidence is not None else len(symbols_raw)} considered", len(current_symbols),
                             coverage={"scope": "indicators", "session": indicator_session,
                                       "current_symbols": sorted(current_symbols)})
            except Exception as e:
                _record_step("calculate_indicators", False, str(e)[:200], 0)
                print(f"[INDICATORS] Error: {e}")

        # Protect/monitor short positions promptly after prices and indicators;
        # heavy ML/news stages must not delay the trading lifecycle.
        if phase in {"morning", "midday"} and _stage_needed('refresh_market_status_for_gate'):
            _start_step("refresh_market_status_for_gate", "Refreshing intraday market status")
            try:
                ok_status, status_message = _refresh_market_status_cache()
                _record_step("refresh_market_status_for_gate", ok_status, status_message, 0)
            except Exception as error:
                _record_step("refresh_market_status_for_gate", False, str(error)[:200], 0)
        if _stage_needed('short_swings_daily'):
            _start_step("short_swings_daily", "Monitoring short positions after the price/indicator stages")
            try:
                from api.short_swings_daily import run_daily_short_swings
                from api.daily_job_outcome import effective_daily_steps
                effective_steps = effective_daily_steps(steps_log)
                prices_ok = any(step.get("status") == "success" for step in effective_steps
                                if step.get("step") == "sync_prices")
                indicators_ok = any(step.get("status") == "success" for step in effective_steps
                                    if step.get("step") == "calculate_indicators")
                swings_res = run_daily_short_swings(
                    trigger=trigger, dry_run=dry_run, phase=phase, job_run_id=job_run_id,
                    observed_quotes=observed_quotes,
                    verified_quotes=_close_quote_evidence() if phase == "close" else None,
                ) if (phase == "close" or prices_ok or indicators_ok) else {
                    "success": False, "message": "No usable price/indicator data; intraday short monitoring withheld"}
                _record_step("short_swings_daily", swings_res.get("success", False),
                             swings_res.get("message", ""), swings_res.get("count", 0))
            except Exception as error:
                _record_step("short_swings_daily", False, str(error)[:200], 0)

        # 2.2 Update AI Scores for all symbols in stock_technical_indicators
        print("\n>>> STEP 2.2: Updating AI ML Scores for all stocks in DB...")
        if _stage_needed('ml_scores_update'):
            _start_step("ml_scores_update", "Calculating KING and EGX model scores for all stocks")
            try:
                from api.update_ml_scores import update_all_scores
                ml_result = update_all_scores(bulk_cache_ttl_seconds=daily_bulk_cache_ttl)
                _record_step("ml_scores_update", bool(ml_result.get("success")),
                             ml_result.get("message", "ML score update unavailable"), ml_result.get("updated", 0),
                             coverage=ml_result.get("coverage"))
            except Exception as e:
                _record_step("ml_scores_update", False, str(e)[:200], 0)
                print(f"[ML_SCORES] Error updating scores: {e}")

        # 2.5 Fetch & Analyze News Sentiment
        print("\n>>> STEP 2.5: Fetching and analyzing news sentiment...")
        if _stage_needed('news_sentiment'):
            _start_step("news_sentiment", "Fetching and analyzing news sentiment from Google News RSS")
            try:
                from api.news_sentiment_engine import process_exchange_news
                if not symbols_raw:
                    symbols_raw = _fetch_egx_symbols()
                    symbols_raw = _filter_active_symbols(symbols_raw)
            
                # Fetch and process news sentiment for all active EGX symbols
                ok, count = process_exchange_news("EGX", symbols_raw, progress_callback=lambda p: _rss_progress("news_sentiment", p))
                _record_step("news_sentiment", ok, f"Processed news for {count} symbols; RSS: {json.dumps(rss_stage_progress.get('news_sentiment', {}))}", count)
            except Exception as e:
                _record_step("news_sentiment", False, str(e)[:200], 0)
                print(f"[NEWS_SENTIMENT] Error: {e}")

        # 2.6 Corporate Actions Sweep (rights issues / splits / dividends / bonus
        # shares) — targeted Google News RSS queries. Runs ONCE per day here;
        # the chat pipeline never invokes this (it only reads the table and
        # caches its own keyless web findings with origin = 'chat_cache').
        print("\n>>> STEP 2.6: Fetching corporate actions (اكتتابات/توزيعات/تجزئة/منح)...")
        if _stage_needed('corporate_actions'):
            _start_step("corporate_actions", "Fetching and classifying corporate actions from Google News RSS")
            try:
                from api.corporate_actions_engine import process_exchange_corporate_actions
                if not symbols_raw:
                    symbols_raw = _fetch_egx_symbols()
                    symbols_raw = _filter_active_symbols(symbols_raw)

                ok_ca, ca_count = process_exchange_corporate_actions("EGX", symbols_raw, days_back=30, progress_callback=lambda p: _rss_progress("corporate_actions", p))
                _record_step("corporate_actions", ok_ca, f"Stored/refreshed {ca_count} corporate actions; RSS: {json.dumps(rss_stage_progress.get('corporate_actions', {}))}", ca_count)
            except Exception as e:
                _record_step("corporate_actions", False, str(e)[:200], 0)
                print(f"[CORPORATE_ACTIONS] Error: {e}")

        # 2.6b Incremental EGX Disclosures & Insider Filings Sync
        print("\n>>> STEP 2.6b: Incremental EGX Disclosures & Insider Filings Sync...")
        if _stage_needed('egx_disclosures'):
            _start_step("egx_disclosures", "Syncing new EGX disclosures and insider transactions")
            try:
                from jobs.daily_disclosures_sync import run_incremental_sync, disclosure_step_result
                # The grounded downloader and verifier own a bounded asyncio.run().
                # Running the synchronous pipeline in the daily event loop caused
                # RuntimeError before either transport could run.
                disc_res = await asyncio.to_thread(run_incremental_sync)
                disc_ok, disc_details, disc_added, disc_evidence = disclosure_step_result(disc_res)
                _record_step("egx_disclosures", disc_ok, disc_details, disc_added,
                             failure_details=disc_evidence)
            except Exception as e:
                _record_step("egx_disclosures", False, str(e)[:200], 0)
                print(f"[EGX_DISCLOSURES] Error: {e}")

        # 2.7 Pre-compute and save Sector Heatmap
        print("\n>>> STEP 2.7: Pre-computing and saving Sector Heatmap...")
        if _stage_needed('precompute_heatmap'):
            _start_step("precompute_heatmap", "Pre-computing and saving Sector Heatmap to Supabase")
            try:
                ok_h, msg_h = update_market_heatmap()
                _record_step("precompute_heatmap", ok_h, msg_h, 0)
            except Exception as e:
                _record_step("precompute_heatmap", False, str(e)[:200], 0)
                print(f"[HEATMAP] Error pre-computing heatmap: {e}")

        if phase in {"morning", "midday"}:
            # Only shared site data and short-position monitoring run intraday.
            # Ordinary portfolio/recommendation lifecycle and LLM reports stay EOD.
            _finish_critical_prices()
            from api.daily_continuation import phase_min_coverage
            phase_min_cov = phase_min_coverage(phase)
            if _stage_needed('cache_revalidation'):
                _start_step('cache_revalidation', 'Refresh successful intraday datasets')
                try:
                    from api.cache_invalidation import invalidate_daily_cache
                    cache_result = invalidate_daily_cache(steps_log, min_coverage=phase_min_cov) or {}
                    _record_step('cache_revalidation', not cache_result.get('error'),
                                 ('Skipped - cache refresh not configured/eligible' if cache_result.get('skipped') else (json.dumps(cache_result) if cache_result else 'Done')), 0)
                except Exception as cache_error:
                    _record_step('cache_revalidation', False, str(cache_error)[:300])
            from api.price_sync_policy import price_sync_usable
            from api.daily_job_outcome import effective_daily_steps
            essential_ok = all((price_sync_usable(step, min_coverage=phase_min_cov) if step.get("step") == "sync_prices" else step.get("status") == "success")
                               for step in effective_daily_steps(steps_log)
                               if step.get("step") in {"sync_prices", "calculate_indicators"} and step.get("status") != "started")
            status = "completed" if essential_ok else "failed"
            _persist_job(status)
            return {"status": status, "phase": phase, "job_run_id": job_run_id, **summarise_daily_steps(steps_log)}

        if not dry_run and phase == "close":
            await _check_reviewed_pending_watches()

        # 3. Update open portfolio positions
        print("\n>>> STEP 3: Updating open portfolio positions...")
        if _stage_needed('update_positions'):
            _start_step("update_positions", "Updating open portfolio positions")
            try:
                positions = update_open_portfolio_positions(verified_quotes=_close_quote_evidence())
                _record_step("update_positions", not (positions['blocked'] or positions['errors']),
                             json.dumps(positions, ensure_ascii=False), positions['updated'] + positions['closed'])
            except Exception as e:
                _record_step("update_positions", False, str(e)[:200], 0)
                print(f"[POSITIONS] Error: {e}")

        # 4. Evaluate old recommendations
        print("\n>>> STEP 4: Evaluating old recommendations...")
        if _stage_needed('evaluate_recommendations'):
            _start_step("evaluate_recommendations", "Evaluating open/old recommendations")
            try:
                evaluation = evaluate_old_recommendations(return_report=True,
                    verified_quotes=_close_quote_evidence())
                _record_step("evaluate_recommendations", not (evaluation["blocked"] or evaluation["errors"]),
                             json.dumps(evaluation, ensure_ascii=False), evaluation["evaluated"])
            except Exception as e:
                _record_step("evaluate_recommendations", False, str(e)[:200], 0)
                print(f"[EVALUATE] Error: {e}")

        # Retry Telegram notifications only after all recommendation state
        # updates are durable in Supabase.
        print("\n>>> STEP 4.1: Retrying failed recommendation notifications...")
        if _stage_needed('recommendation_telegram_retries'):
            _start_step("recommendation_telegram_retries", "Retrying failed recommendation Telegram events")
            try:
                retry_count = retry_pending_recommendation_telegram_events(limit=10)
                _record_step("recommendation_telegram_retries", True, f"Retried {retry_count} Telegram events", retry_count)
            except Exception as e:
                _record_step("recommendation_telegram_retries", False, str(e)[:200], 0)
                print(f"[RECOMMENDATION_RETRY] Error: {e}")

        # 4.5 Refresh Market Status so Step 5 gate uses today's data, not yesterday's cache
        print("\n>>> STEP 4.5: Refreshing Market Status cache before recommendation gate...")
        gate_refreshed_market_status = False
        if _stage_needed('refresh_market_status_for_gate'):
            _start_step("refresh_market_status_for_gate", "Refreshing market status for buy gate")
            try:
                ok_gate_refresh, msg_gate_refresh = _refresh_market_status_cache()
                gate_refreshed_market_status = bool(ok_gate_refresh)
                _record_step("refresh_market_status_for_gate", ok_gate_refresh, (msg_gate_refresh or "")[:200], 0)
            except Exception as e:
                _record_step("refresh_market_status_for_gate", False, str(e)[:200], 0)
                print(f"[MARKET_GATE] Could not refresh market status before gate: {e}")

        # 5. Generate new recommendations
        print("\n>>> STEP 5: Generating new speculative recommendations...")
        if _stage_needed('generate_recommendations'):
            _start_step("generate_recommendations", f"Generating recommendations using {model_filter or 'default'} model")
            try:
                market_gate = should_reject_new_buys()
                market_gate_context = dict(market_gate or {})
                if evaluation is not None:
                    market_gate_context["active_recommendations"] = max(0, evaluation["total"] - evaluation["closed"])
                generated_count = await generate_daily_recommendations(
                    model_name=model_filter,
                    bulk_cache_ttl_seconds=daily_bulk_cache_ttl,
                    run_context=market_gate_context,
                    verified_quotes=_close_quote_evidence(),
                )
                no_buy_code = market_gate_context.get("no_buy_reason_code")
                technical_block = bool(is_technical_no_buy(no_buy_code))
                if technical_block:
                    decision_details = f"Retryable block ({no_buy_code}); confirmed={generated_count or 0} - {market_gate_context.get('no_buy_reason') or ''}"
                elif generated_count and generated_count > 0:
                    decision_details = f"Generated {generated_count} recommendations (Adaptive Mode)"
                elif market_gate.get("blocked") and not generated_count:
                    decision_details = f"Skipped - {market_gate.get('reason')}"
                else:
                    decision_details = market_gate_context.get("no_buy_reason") or f"Generated {generated_count} recommendations using {model_filter or 'default'}"
                # A technical block must not be recorded as a successful zero: that
                # would prevent the bounded stage recovery from retrying it after
                # the data refresh and close the session with no output at all.
                _record_step("generate_recommendations", not technical_block, decision_details[:1000], int(generated_count or 0))
                if not generated_count and no_buy_code not in {"publication_confirmation_unavailable","publication_confirmation_incomplete"}:
                    if technical_block:
                        market_gate_context["no_buy_reason"] = (
                            "تعذر تأكيد بيانات السوق أو القطاعات أو إتمام النشر الفني؛ "
                            "لم تُنشأ توصيات على بيانات غير مؤكدة، وستُعاد المحاولة تلقائيًا بعد تحديث البيانات."
                        )
                    market_gate_context.setdefault("no_buy_reason", "لم يجتز أي مرشح جميع ضوابط النماذج والمخاطر والسيولة اليوم.")
                    _send_market_buy_hold(
                        market_gate_context,
                        dt.datetime.now(ZoneInfo("Africa/Cairo")).date().isoformat(),
                    )
            except Exception as e:
                _record_step("generate_recommendations", False, str(e)[:200], 0)
                print(f"[RECOMMENDATIONS] Error: {e}")
                _send_market_buy_hold({"no_buy_reason": "تعذر استكمال فحص المرشحين بسبب خطأ تقني؛ لم تُنشأ توصيات شراء، ولا يعني ذلك ضعفًا مؤكدًا في السوق."}, dt.datetime.now(ZoneInfo("Africa/Cairo")).date().isoformat())

        # 6. Run Historical Similarity Scan
        print("\n>>> STEP 6: Running Historical Similarity market scan...")
        if _stage_needed('historical_similarity'):
            _start_step("historical_similarity", "Running market-wide historical similarity scan")
            try:
                import os as _os
                from api.historical_similarity import run_market_wide_similarity_scan, publish_similarity_report
                results = run_market_wide_similarity_scan(
                    k=10,
                    forward_days=20,
                    target_return=0.05,
                    stop_loss=-0.03,
                    search_scope="same_symbol",
                    max_workers=min(4, max(2, _os.cpu_count() or 2))
                )
                if not results:
                    raise ValueError("No eligible EGX similarity data. Previous report retained.")
                published = publish_similarity_report({
                    "name": f"Daily Similarity Scan - {dt.datetime.now().strftime('%Y-%m-%d %H:%M')}",
                    "scans": results,
                    "k": 10,
                    "forward_days": 20,
                    "target_return": 0.05,
                    "stop_loss": -0.03
                }, invalidate_web=False)
                # Only prune bulky reports after publication and compact follow-up persistence.
                try:
                    seven_days_ago = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=7)).isoformat()
                    supabase.table("similarity_reports").delete().lt("updated_at", seven_days_ago).execute()
                    print("[SIMILARITY] Pruned similarity reports older than 7 days.")
                except Exception as del_err:
                    print(f"[SIMILARITY] Failed to prune old similarity reports: {del_err}")

                _record_step("historical_similarity", True, f"{len(results)} symbols scanned", len(results))
            except Exception as e:
                _record_step("historical_similarity", False, str(e)[:200], 0)
                print(f"[SIMILARITY] Error: {e}")

        # 7. Run Weekly Performance Report (on Sunday)
        if _should_send_weekly_report(trigger):
            print("\n>>> STEP 7: Running Weekly Performance Report...")
            if _stage_needed('weekly_performance_report'):
                _start_step("weekly_performance_report", "Generating weekly performance report")
                try:
                    generate_weekly_performance_report(trigger=trigger)
                    _record_step("weekly_performance_report", True, "Weekly performance report generated and sent", 0)
                except Exception as e:
                    _record_step("weekly_performance_report", False, str(e)[:200], 0)
                    print(f"[WEEKLY_REPORT] Error: {e}")
        else:
            if _stage_needed('weekly_performance_report'):
                _record_step("weekly_performance_report", True, "Skipped - scheduled Sunday only", 0)

        # 8. Refresh Market Status (EGX30, EGX100, USD/EGP indices) from free providers
        print("\n>>> STEP 8: Prefetching and refreshing Market Status cache from free providers...")
        if _stage_needed('refresh_market_status'):
            if gate_refreshed_market_status:
                _record_step("refresh_market_status", True, "Reused fresh market status from Step 4.5", 0)
            else:
                _start_step("refresh_market_status", "Refreshing Market Status cache from free providers")
                try:
                    ok, msg = _refresh_market_status_cache()
                    _record_step("refresh_market_status", ok, msg, 0)
                except Exception as e:
                    _record_step("refresh_market_status", False, str(e)[:200], 0)
                    print(f"[MARKET_STATUS] Error: {e}")

        # 9.1 Rebase the immutable history archive infrequently. The scanner
        # already combines this archive with a 45-day live Supabase tail, so a
        # monthly Dataset commit keeps long history current without turning HF
        # storage into another high-frequency operational database.
        if trigger == "scheduled" and daily_bulk_prices:
            print("\n>>> STEP 9.1: Checking private HF history snapshot rebase...")
            if _stage_needed('hf_history_rebase'):
                _start_step("hf_history_rebase", "Checking whether the EGX history archive needs a monthly rebase")
                try:
                    from api.hf_history_cache import (
                        frame_from_symbol_map,
                        publish_history_snapshot,
                        should_rebase_snapshot,
                    )
                    rebase_days = int(os.getenv("HF_HISTORY_REBASE_DAYS", "30"))
                    if should_rebase_snapshot("EGX", days=rebase_days):
                        snapshot_frame = frame_from_symbol_map("EGX", daily_bulk_prices)
                        metadata = publish_history_snapshot("EGX", snapshot_frame)
                        _record_step(
                            "hf_history_rebase",
                            True,
                            f"Published {metadata.get('rows', 0)} rows through {metadata.get('last_date')}",
                            int(metadata.get("rows", 0)),
                        )
                    else:
                        _record_step("hf_history_rebase", True, "Skipped - current archive is within rebase window", 0)
                except Exception as history_err:
                    # HF is an optimization layer; a failed archive refresh must
                    # never invalidate the daily prices stored in Supabase.
                    _record_step("hf_history_rebase", False, str(history_err)[:200], 0)
                    print(f"[HF-HISTORY] Rebase failed: {history_err}")

        # ── STEP: Accumulation / Distribution Scan ──────────────────────────
        # يُشغَّل يومياً بعد الإغلاق لتحديث stock_scans_summary بإشارات Wyckoff
        print("\n>>> STEP: Running Accumulation & Distribution Scan...")
        if _stage_needed('accumulation_scan'):
            _start_step("accumulation_scan", "Wyckoff accumulation/distribution scanner — updates stock_scans_summary")
            try:
                import sys as _sys
                import os as _os
                _scripts_dir = _os.path.abspath(_os.path.join(_os.path.dirname(__file__), "..", "scripts"))
                if not _os.path.isdir(_scripts_dir):
                    _cwd_scripts = _os.path.abspath(_os.path.join(_os.getcwd(), "scripts"))
                    if _os.path.isdir(_cwd_scripts):
                        _scripts_dir = _cwd_scripts
                if _scripts_dir not in _sys.path:
                    _sys.path.insert(0, _scripts_dir)
                from accumulation_scanner import (
                    get_supabase as _acc_get_supabase,
                    fetch_all_symbols as _acc_fetch_symbols,
                    fetch_recent_technicals as _acc_fetch_tech,
                    analyze_symbol as _acc_analyze,
                    upsert_results as _acc_upsert,
                )
                _acc_sb = _acc_get_supabase()
                _acc_symbols = _acc_fetch_symbols(_acc_sb)
                _acc_tech = _acc_fetch_tech(_acc_sb, _acc_symbols, 30)
                _acc_results = []
                for _sym, _rows in _acc_tech.items():
                    _analysis = _acc_analyze(_rows)
                    if _analysis is not None:
                        _analysis["symbol"] = _sym
                        _acc_results.append(_analysis)
                _acc_saved = _acc_upsert(_acc_sb, _acc_results)
                _acc_acc_count = sum(1 for r in _acc_results if r.get("signal") == "accumulation")
                _acc_dist_count = sum(1 for r in _acc_results if r.get("signal") == "distribution")
                print(f"   ✅ Scan complete: {_acc_saved} records saved | acc={_acc_acc_count} dist={_acc_dist_count}")
                _record_step("accumulation_scan", True, f"Saved {_acc_saved} records (acc={_acc_acc_count}, dist={_acc_dist_count})", _acc_saved)
            except Exception as e_scan:
                print(f"   ⚠️  Accumulation scan failed: {e_scan}")
                _record_step("accumulation_scan", False, str(e_scan)[:300])

        _finish_critical_prices()

        if phase == "close" and not dry_run and _stage_needed('traps_sync'):
            # Registered step (was print-only): a failed/stale traps sync must
            # surface in daily_job_runs instead of silently leaving the
            # previous session's snapshot in market_cache.
            _start_step("traps_sync", "Syncing daily price traps (Spring/Upthrust) to market_cache")
            try:
                from api.trap_detector import sync_daily_traps_to_market_cache
                traps_res = await asyncio.to_thread(sync_daily_traps_to_market_cache, supabase)
                print(f"[TRAP_DETECTOR] {traps_res}")
                traps_ok = bool(traps_res.get("ok"))
                traps_count = int(traps_res.get("bearTraps") or 0) + int(traps_res.get("bullTraps") or 0)
                _record_step(
                    "traps_sync",
                    traps_ok,
                    (
                        f"asOf={traps_res.get('asOf')} bear={traps_res.get('bearTraps')} "
                        f"bull={traps_res.get('bullTraps')}"
                        if traps_ok
                        else str(traps_res.get("message") or traps_res)[:300]
                    ),
                    traps_count,
                )
            except Exception as traps_err:
                print(f"[TRAP_DETECTOR] Failed: {traps_err}")
                _record_step("traps_sync", False, str(traps_err)[:300], 0)

        if phase == "close" and not dry_run:
            try:
                from api.signal_performance import sync_signal_performance_to_market_cache
                perf_res = await asyncio.to_thread(sync_signal_performance_to_market_cache, supabase)
                print(f"[SIGNAL_PERF] {perf_res}")
            except Exception as perf_err:
                print(f"[SIGNAL_PERF] Failed: {perf_err}")

        if _stage_needed('cache_revalidation'):
            _start_step('cache_revalidation', 'Refresh only successfully completed daily datasets')
            try:
                from api.cache_invalidation import invalidate_daily_cache
                cache_result = invalidate_daily_cache(steps_log) or {}
                _record_step('cache_revalidation', not cache_result.get('error'),
                             ('Skipped - cache refresh not configured/eligible' if cache_result.get('skipped') else (json.dumps(cache_result) if cache_result else 'Done')), 0)
            except Exception as e_cache:
                _record_step('cache_revalidation', False, str(e_cache)[:300])
        # This is deliberately the final channel post in the daily run, after
        # closures, adjustments, new recommendations, and other scheduled reports.
        if trigger == "scheduled":
            outlook_date = dt.datetime.now(ZoneInfo("Africa/Cairo")).date().isoformat()
            if _stage_needed('daily_market_outlook'):
                _start_step("daily_market_outlook", "Composing the DeepSeek market outlook after all daily trade notifications")
                try:
                    outlook_sent = _send_daily_market_outlook(outlook_date, market_gate_context, generated_count)
                    _record_step(
                        "daily_market_outlook",
                        outlook_sent,
                        "DeepSeek market outlook delivered to both Telegram channels" if outlook_sent else "Not delivered (disabled, duplicate, composer failure, or channel delivery failure)",
                        1 if outlook_sent else 0,
                    )
                except Exception as outlook_error:
                    _record_step("daily_market_outlook", False, str(outlook_error)[:300], 0)
                    print(f"[DAILY_OUTLOOK] Error: {outlook_error}")
        _persist_job("completed")
        # Reports are generated only after the market job has been committed as
        # completed; a report/provider failure never invalidates market data.
        if _stage_needed('daily_social_reports'):
            _start_step('daily_social_reports', 'Generate reports after the completed market-data job')
            try:
                from api.daily_social_reports import generate_daily_social_reports
                social_reports = await asyncio.to_thread(
                    generate_daily_social_reports, job_run_id, steps_log, trigger, dry_run, client=supabase
                )
                reports_ok, reports_message, reports_count = social_reports_outcome(social_reports)
                _record_step("daily_social_reports", reports_ok, reports_message, reports_count)
                print(f"[SOCIAL_REPORTS] {social_reports}")
            except Exception as social_error:
                _record_step("daily_social_reports", False, type(social_error).__name__, 0)
                print(f"[SOCIAL_REPORTS] Generation unavailable: {type(social_error).__name__}")
        # Subscription renewal reminders run once after the scheduled close job only.
        # The reminder script is idempotent and records each delivery in Supabase.
        if trigger == "scheduled" and phase == "close" and not dry_run and _stage_needed('telegram_subscription_reminders'):
            _start_step('telegram_subscription_reminders', 'Send private Telegram renewal reminders due today')
            try:
                try:
                    from api.jobs.telegram_subscription_reminders import run_subscription_reminders
                except ImportError:
                    try:
                        from jobs.telegram_subscription_reminders import run_subscription_reminders
                    except ImportError:
                        import sys
                        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
                        from jobs.telegram_subscription_reminders import run_subscription_reminders
                reminder_res = await asyncio.to_thread(run_subscription_reminders)
                status_ok = reminder_res.get("status") in ("completed", "partial_success")
                summary_msg = f"Sent: {reminder_res.get('sent', 0)}, Failed: {reminder_res.get('failed', 0)}, Skipped: {reminder_res.get('skipped', 0)}"
                _record_step(
                    "telegram_subscription_reminders",
                    status_ok,
                    summary_msg,
                    reminder_res.get("sent", 0),
                )
                print(f"[SUBSCRIPTION_REMINDERS] {summary_msg}")
            except Exception as reminder_error:
                _record_step("telegram_subscription_reminders", False, str(reminder_error)[:500], 0)
                print(f"[SUBSCRIPTION_REMINDERS] Failed: {reminder_error}")
        # Automated VIP / free Telegram / active-free email report dispatch.
        # Isolated: a delivery failure never affects the market-data job result.
        if trigger == "scheduled" and phase == "close" and not dry_run and _stage_needed('daily_report_dispatch'):
            _start_step('daily_report_dispatch', 'Send daily VIP Telegram, free Telegram and active-free promo email')
            try:
                from api.daily_report_dispatch import run_daily_report_dispatch
                dispatch_res = await asyncio.to_thread(run_daily_report_dispatch, supabase)
                _record_step('daily_report_dispatch', dispatch_res.get('status') in ('completed', 'skipped'),
                             json.dumps(dispatch_res, ensure_ascii=False)[:500], 0)
                print(f"[REPORT_DISPATCH] {dispatch_res}")
            except Exception as dispatch_error:
                _record_step('daily_report_dispatch', False, str(dispatch_error)[:500], 0)
                print(f"[REPORT_DISPATCH] Failed: {dispatch_error}")
        # Sync 4-market upcoming dividend calendars + notify portfolio holders & credit pay-date cash.
        if phase == "close" and not dry_run and _stage_needed('dividends_sync'):
            _start_step('dividends_sync', 'Sync 4-market dividend calendars and process portfolio coupon alerts/credits')
            try:
                from api.dividends_engine import sync_all_markets_dividends, process_portfolio_dividends
                div_sync_res = await asyncio.to_thread(sync_all_markets_dividends, True)
                div_port_res = await asyncio.to_thread(process_portfolio_dividends, False)
                _record_step(
                    'dividends_sync',
                    True,
                    json.dumps({"sync": div_sync_res, "portfolio": div_port_res}, ensure_ascii=False)[:500],
                    sum(v.get("upcomingCount", 0) for v in div_sync_res.values() if isinstance(v, dict)),
                )
                print(f"[DIVIDENDS_SYNC] sync={div_sync_res} portfolio={div_port_res}")
            except Exception as div_error:
                _record_step('dividends_sync', False, str(div_error)[:500], 0)
                print(f"[DIVIDENDS_SYNC] Failed: {div_error}")
        print(f"\n--- Daily Bot Run Job Completed: {dt.datetime.now()} ---")
        return {"status": "completed", "job_run_id": job_run_id, **summarise_daily_steps(steps_log)}

    except Exception as e:
        if critical_lane is not None:
            _finish_critical_prices()
        _record_step("job", False, str(e)[:500], total_symbols)
        _persist_job("failed")
        print(f"\n--- Daily Bot Run Job FAILED: {dt.datetime.now()} — {e} ---")
        return {"status": "failed", "outcome": "failed", "job_run_id": job_run_id, "error": str(e)[:500]}


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-sync", action="store_true")
    args = parser.parse_args()
    asyncio.run(run_daily_job(skip_sync=args.skip_sync))
