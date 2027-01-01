import sys
import time
from decimal import Decimal
# Force UTF-8 encoding on standard output and error to prevent UnicodeEncodeError under Windows console
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

import os
import json
import uuid
import math
import threading
from functools import lru_cache
import numpy as np
import pandas as pd
from datetime import datetime, timedelta, timezone
from typing import List, Dict, Any, Tuple, Optional, Set
from api.stock_ai import add_technical_indicators, get_supabase_symbols
import api.stock_ai as stock_ai

_thread_local = threading.local()
MIN_SIMILARITY_SCORE = max(0.0, min(1.0, float(os.getenv("SIMILARITY_MIN_SCORE", "0.8"))))

def _get_thread_local_supabase():
    client = getattr(_thread_local, "client", None)
    if client is None:
        stock_ai._init_supabase()
        client = stock_ai.supabase
        _thread_local.client = client
    return client

def sanitize_json_floats(obj):
    if isinstance(obj, dict):
        return {k: sanitize_json_floats(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [sanitize_json_floats(x) for x in obj]
    elif isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            return 0.0
        return obj
    elif isinstance(obj, np.floating):
        val = float(obj)
        if math.isnan(val) or math.isinf(val):
            return 0.0
        return val
    elif isinstance(obj, np.integer):
        return int(obj)
    elif isinstance(obj, np.ndarray):
        return sanitize_json_floats(obj.tolist())
    return obj

def load_symbol_prices_direct(symbol: str, limit: int = 1500) -> pd.DataFrame:
    """
    Directly query Supabase for a single symbol's daily prices.
    Bypasses the slow bulk exchange loader.
    Pages below the PostgREST row cap.
    """
    stock_ai._init_supabase()
    client = stock_ai.supabase
    if not client:
        return pd.DataFrame()
        
    s, e = stock_ai._infer_symbol_exchange(symbol, None)
    if e in ["CC", "CA"]:
        e = "EGX"

    # During the daily job, EGX has already been read once for indicators and
    # ML scores. Reuse that bounded in-process snapshot rather than issuing one
    # query per symbol. Interactive calls still use the narrow query below when
    # no daily snapshot exists.
    cached = stock_ai.get_cached_exchange_symbol_prices(s, e, max_age_seconds=7200)
    if not cached.empty:
        cached = cached.tail(limit).copy()
        cached.columns = [str(column).lower() for column in cached.columns]
        cached.index.name = "date"
        return cached
        
    all_data = []
    for attempt in range(2):
        try:
            all_data = []
            for offset in range(0, limit, 500):
                size = min(500, limit - offset)
                page = (client.table("stock_prices")
                        .select("date,open,high,low,close,volume")
                        .eq("symbol", s).eq("exchange", e)
                        .order("date", desc=True).range(offset, offset + size - 1)
                        .execute().data or [])
                all_data.extend(page)
                if len(page) < size:
                    break
            break
        except Exception as query_err:
            if "57014" in str(query_err) or "timeout" in str(query_err).lower():
                if attempt:
                    raise
                time.sleep(1.0)
                continue
            raise
        
    if not all_data:
        return pd.DataFrame()
        
    df = pd.DataFrame(all_data)
    df = df.dropna(subset=['close'])
    if df.empty:
        return pd.DataFrame()
    df['date'] = pd.to_datetime(df['date'])
    df = df.set_index('date')
    df = df[~df.index.duplicated(keep='last')]
    df = df.sort_index()
    return df

def _load_saved_cases() -> List[Dict[str, Any]]:
    """Load saved similarity cases from Supabase."""
    try:
        supabase = _get_supabase()
        if not supabase:
            print("⚠️ Supabase not initialized")
            return []
        
        response = supabase.table("similarity_cases").select("*").execute()
        cases = response.data if response.data else []
        return cases
    except Exception as e:
        print(f"❌ Error loading saved similarity cases from Supabase: {e}")
        return []

def _save_saved_cases(cases: List[Dict[str, Any]]):
    """Save similarity cases to Supabase (utility function for bulk operations)."""
    try:
        supabase = _get_supabase()
        if not supabase:
            print("⚠️ Supabase not initialized")
            return
        
        # This function is typically called with a single case update, not bulk
        # Individual saves are handled in save_similarity_case
        print("💾 Cases updated in Supabase")
    except Exception as e:
        print(f"❌ Error saving similarity cases to Supabase: {e}")

def get_similarity_cases() -> List[Dict[str, Any]]:
    """Get all saved similarity scan profiles from Supabase."""
    try:
        supabase = _get_supabase()
        if not supabase:
            print("⚠️ Supabase not initialized")
            return []
        
        response = supabase.table("similarity_cases").select("*").order("created_at", desc=True).execute()
        return response.data if response.data else []
    except Exception as e:
        print(f"❌ Error getting similarity cases from Supabase: {e}")
        return []

def save_similarity_case(profile: Dict[str, Any]) -> Dict[str, Any]:
    """Save or update a similarity scan profile to Supabase."""
    try:
        supabase = _get_supabase()
        if not supabase:
            print("❌ Supabase not initialized")
            raise Exception("Supabase client not available")
        
        case_id = profile.get("id")
        
        # Prepare data for Supabase
        case_data = {
            "name": profile.get("name", "Unnamed Case"),
            "symbol": profile.get("symbol", ""),
            "k": profile.get("k", 10),
            "forward_days": profile.get("forward_days", 10),
            "target_return": profile.get("target_return", 0.05),
            "stop_loss": profile.get("stop_loss", -0.03),
            "features": json.dumps(profile.get("features", [])) if isinstance(profile.get("features"), list) else profile.get("features"),
            "search_scope": profile.get("search_scope", "same_symbol"),
            "updated_at": datetime.now().isoformat()
        }
        
        if case_id:
            # Update existing case
            response = supabase.table("similarity_cases").update(case_data).eq("id", case_id).execute()
            if response.data:
                updated_case = response.data[0]
                profile["id"] = updated_case.get("id")
                profile["updated_at"] = updated_case.get("updated_at")
                print(f"✅ Case updated in Supabase (ID: {case_id})")
        else:
            # Insert new case
            case_data["created_at"] = datetime.now().isoformat()
            response = supabase.table("similarity_cases").insert(case_data).execute()
            if response.data:
                new_case = response.data[0]
                profile["id"] = new_case.get("id")
                profile["created_at"] = new_case.get("created_at")
                profile["updated_at"] = new_case.get("updated_at")
                print(f"✅ Case created in Supabase (ID: {new_case.get('id')})")
        
        return profile
    except Exception as e:
        print(f"❌ Error saving similarity case to Supabase: {e}")
        raise e

def delete_similarity_case(case_id: str) -> bool:
    """Delete a saved similarity scan profile from Supabase."""
    try:
        supabase = _get_supabase()
        if not supabase:
            print("⚠️ Supabase not initialized")
            return False
        
        response = supabase.table("similarity_cases").delete().eq("id", case_id).execute()
        print(f"✅ Case deleted from Supabase (ID: {case_id})")
        return True
    except Exception as e:
        print(f"❌ Error deleting similarity case from Supabase: {e}")
        return False
    return False

def compute_similarity_features(df: pd.DataFrame, selected_features: List[str]) -> Tuple[pd.DataFrame, List[str]]:
    """
    Computes scale-invariant feature vectors based on selected feature keys.
    Returns:
        DataFrame containing computed features, and the actual column list to use in comparison.
    """
    # 1. Calculate base technical indicators
    df_ind = add_technical_indicators(df, similarity_only=True)
    
    # 2. Extract selected features
    features = pd.DataFrame(index=df_ind.index)
    col_names = []
    
    # Pre-checks & helper values
    close = df_ind["Close"]
    
    # RSI (normalized to 0-1)
    if "RSI" in selected_features:
        features["RSI"] = (df_ind["RSI"] / 100.0).fillna(0.5)
        col_names.append("RSI")
        
    # Bollinger %B (normalized to 0-1)
    if "BB_pB" in selected_features:
        if all(c in df_ind.columns for c in ["BB_Upper", "BB_Lower"]):
            denom = df_ind["BB_Upper"] - df_ind["BB_Lower"]
            # Replace 0 to avoid division by zero
            denom = denom.replace(0.0, np.nan)
            features["BB_pB"] = ((close - df_ind["BB_Lower"]) / denom).fillna(0.5)
        else:
            features["BB_pB"] = 0.5
        col_names.append("BB_pB")
        
    # Close distance to SMA50
    if "Close_to_SMA50" in selected_features:
        if "SMA_50" in df_ind.columns:
            features["Close_to_SMA50"] = (close / df_ind["SMA_50"] - 1.0).fillna(0.0)
        else:
            features["Close_to_SMA50"] = 0.0
        col_names.append("Close_to_SMA50")
        
    # Close distance to SMA200
    if "Close_to_SMA200" in selected_features:
        if "SMA_200" in df_ind.columns:
            features["Close_to_SMA200"] = (close / df_ind["SMA_200"] - 1.0).fillna(0.0)
        else:
            features["Close_to_SMA200"] = 0.0
        col_names.append("Close_to_SMA200")
        
    # MACD normalized by Close
    if "MACD_Norm" in selected_features:
        if "MACD" in df_ind.columns:
            features["MACD_Norm"] = (df_ind["MACD"] / close).fillna(0.0)
        else:
            features["MACD_Norm"] = 0.0
        col_names.append("MACD_Norm")
        
    # Relative Volume
    if "R_VOL" in selected_features:
        if "R_VOL" in df_ind.columns:
            features["R_VOL"] = df_ind["R_VOL"].fillna(1.0)
        else:
            features["R_VOL"] = 1.0
        col_names.append("R_VOL")
        
    # Rolling Returns
    returns_to_check = {
        "Return_3d": 3,
        "Return_5d": 5,
        "Return_10d": 10,
        "Return_20d": 20
    }
    for ret_key, window in returns_to_check.items():
        if ret_key in selected_features:
            features[ret_key] = close.pct_change(window).fillna(0.0)
            col_names.append(ret_key)
            
    # Chart Shape (Lagged return shape over last 5 days)
    if "ChartShape" in selected_features:
        for lag in range(1, 6):
            lag_col = f"Price_Lag_{lag}"
            features[lag_col] = (close.shift(lag) / close - 1.0).fillna(0.0)
            col_names.append(lag_col)
            
    return features, col_names

# Same assumptions as the EGX optimizer (per side) and scanner (round trip).
FEE_PER_SIDE = 0.0018
ROUND_TRIP_SLIPPAGE = 0.005


def net_return(gross):
    return (1 + gross) * (1 - FEE_PER_SIDE) / (1 + FEE_PER_SIDE) - 1 - ROUND_TRIP_SLIPPAGE


def _exit_bar(entry, bar, stop, target):
    """Compare price levels as decimals. Open is known before intraday extremes."""
    base = Decimal(str(entry))
    floor = base * (1 + Decimal(str(stop))) if stop is not None else None
    ceiling = base * (1 + Decimal(str(target))) if target is not None else None
    opening = Decimal(str(bar["open"])) if "open" in bar else None
    if opening is not None:
        if floor is not None and opening <= floor:
            return "stop", float(opening / base - 1), False
        if ceiling is not None and opening >= ceiling:
            # Do not credit unverified price improvement on a limit order.
            return "target", target, False
    hit_stop = floor is not None and Decimal(str(bar["low"])) <= floor
    hit_target = ceiling is not None and Decimal(str(bar["high"])) >= ceiling
    if hit_stop:
        return "stop", stop, hit_target
    if hit_target:
        return "target", target, False
    return None, None, False


def _clean_prices(frame, as_of, sessions=None):
    """Never impute a trade. Mark breaks before indicators or path extraction."""
    df = frame.sort_index()
    df = df[~df.index.duplicated(keep="last")]
    if as_of is not None:
        df = df.loc[:pd.Timestamp(as_of)]
    if df.empty:
        return df
    cols = ["low", "high", "close", "volume"] + (["open"] if "open" in df else [])
    vals = df[cols].apply(pd.to_numeric, errors="coerce")
    ok = (np.isfinite(vals) & (vals > 0)).all(axis=1)
    for field in ("open", "close"):
        if field in vals:
            ok &= vals[field].between(vals.low, vals.high)
    df = vals.loc[ok].copy()
    broken = df.index.to_series().diff().dt.days.gt(7) | df.close.pct_change().abs().gt(.30 + 1e-10)
    broken |= pd.Series(np.flatnonzero(ok), index=df.index).diff().gt(1)
    if sessions is not None and len(sessions):
        # Missing stock observation on a broad-market trading date.
        ranks = sessions.union(df.index).get_indexer(df.index)
        broken |= pd.Series(ranks, index=df.index).diff().gt(1)
    df["_segment"] = broken.cumsum()
    return df


def _eligible_features(df, selected):
    # Reset long moving averages after a structural break. Do not standardize
    # against invalid bars or use a synthetic start-up value as a signal.
    parts = []
    for _, part in df.groupby("_segment", sort=False):
        if len(part) >= 20:
            features, cols = compute_similarity_features(part, selected)
            parts.append(features.iloc[19:].copy())
    if not parts:
        raise ValueError("Insufficient consecutive trading history")
    return pd.concat(parts), cols


FOLLOWUP_KEY = "egx_similarity_followups_v3"


def evaluate_published_pick(frame, sessions, day, target=.05, stop=-.03):
    """Freeze the actual pick. Entry is next session open, not the previous close."""
    dates = sessions[sessions > pd.Timestamp(day)][:20]
    result = {"sessions": 0, "hold": {}, "exit": None, "status": "pending"}
    if not len(dates):
        return result
    if frame.empty:
        return None  # no cache available: preserve earlier measurements
    bars = frame.rename(columns=str.lower)
    bars = _clean_prices(bars, dates[-1], sessions)
    for i, date in enumerate(dates, 1):
        if date not in bars.index or (i > 1 and bars.at[date, "_segment"] != segment):
            result["status"] = "interrupted"
            break
        bar = bars.loc[date]
        if i == 1:
            entry = float(bar["open"])
            segment = bar["_segment"]
            result.update(entry_price=entry, entry_date=str(date.date()))
        result["sessions"] = i
        gross = float(bar["close"]) / entry - 1
        if i in (5, 10, 20):
            result["hold"][str(i)] = {"gross": gross, "net": net_return(gross), "date": str(date.date())}
        if result["exit"] is None:
            reason, value, ambiguous = _exit_bar(entry, bar, stop, target)
            if i == 20 and not reason:
                reason, value = "horizon", gross
            if reason:
                result["exit"] = {"day": i, "date": str(date.date()), "reason": reason,
                                  "gross": value, "net": net_return(value), "ambiguous": ambiguous}
        result["status"] = "complete" if i == 20 else "tracking"
    return result


def update_similarity_followups(client, published):
    """Small rolling ledger independent of the heavy report retention period."""
    previous = (client.table("market_cache").select("payload").eq("cache_key", FOLLOWUP_KEY)
                .eq("country", "Egypt").limit(1).execute().data or [])
    payload = previous[0]["payload"] if previous else {"cohorts": []}
    scans = published["scans"]
    as_of = max(s["target_date"] for s in scans)
    cohorts = payload["cohorts"]
    if not any(c["id"] == published["id"] for c in cohorts):
        picks = [s["symbol"] for s in scans if s.get("highlight_eligible") and s["target_date"] == as_of][:6]
        cohorts.append({"id": published["id"], "day": as_of, "symbols": picks, "version": 3,
                        "target": published["target_return"], "stop": published["stop_loss"]})
    sessions = stock_ai.cached_trading_sessions("EGX")
    sessions = sessions[sessions <= pd.Timestamp(as_of)]
    for cohort in cohorts[-260:]:
        if not len(sessions) or sessions[0] > pd.Timestamp(cohort["day"]):
            continue
        results = cohort.setdefault("results", {})
        for symbol in cohort["symbols"]:
            prior = results.get(symbol, {})
            if prior.get("status") == "complete":
                continue
            frame = stock_ai.get_cached_exchange_symbol_prices(symbol.split(".")[0], "EGX")
            value = evaluate_published_pick(frame, sessions, cohort["day"], float(cohort["target"]), float(cohort["stop"]))
            if value and value["sessions"] >= prior.get("sessions", 0):
                results[symbol] = value
    client.table("market_cache").upsert({
        "cache_key": FOLLOWUP_KEY, "country": "Egypt",
        "payload": {"cohorts": cohorts[-260:], "as_of": as_of},
        "computed_at": datetime.now(timezone.utc).isoformat(),
    }, on_conflict="cache_key,country").execute()


def _rank(scan):
    st = scan["stats"]
    n = st["total_matches"]
    # Lower Wilson bound prevents a single 1/1 outranking a larger sample.
    p = st["wins"] / n if n else 0
    z = 1.96
    bound = ((p + z*z/(2*n) - z*math.sqrt((p*(1-p)+z*z/(4*n))/n)) /
             (1+z*z/n)) if n else 0
    return (not scan["highlight_eligible"], n < 5, -bound, -st["average_return"], scan["symbol"])


def run_historical_similarity(
    symbol: str,
    target_date: Optional[str] = None,
    k: int = 10,
    forward_days: int = 10,
    target_return: float = 0.05,
    stop_loss: float = -0.03,
    features_to_use: Optional[List[str]] = None,
    exclusion_window: int = 20,
    search_scope: str = "same_symbol",
    min_similarity: float = MIN_SIMILARITY_SCORE,
    sessions: Optional[pd.DatetimeIndex] = None,
) -> Dict[str, Any]:
    """
    Main matching and evaluation pipeline.
    """
    if not features_to_use:
        features_to_use = ["RSI", "BB_pB", "Close_to_SMA50", "Close_to_SMA200", "MACD_Norm", "R_VOL", "Return_5d", "ChartShape"]
        
    if k < 1 or forward_days < 1:
        raise ValueError("k and forward_days must be positive")
    # 1. Resolve Exchange & Clean Symbol
    sb_symbol = symbol
    sb_exchange = "US"
    if "." in symbol:
        parts = symbol.split(".")
        sb_symbol = parts[0]
        sb_exchange = parts[1]
        if sb_exchange in ["CC", "CA"]:
            sb_exchange = "EGX"

    # 2. Fetch target stock historical prices
    raw = load_symbol_prices_direct(symbol)
    if sessions is None and sb_exchange == "EGX":
        sessions = stock_ai.cached_trading_sessions("EGX")
    df_target = _clean_prices(raw, target_date, sessions)
    if len(df_target) < 30:
        raise ValueError(f"Insufficient trading data for {symbol}")
    target_ts = df_target.index[-1]
    last_raw = raw.index.max() if not target_date else raw.index[raw.index <= pd.Timestamp(target_date)].max()
    if target_ts != last_raw:
        raise ValueError(f"Invalid latest bar for {symbol}")
    target_segment = df_target[df_target._segment == df_target._segment.iloc[-1]]
    if len(target_segment) < 20:
        raise ValueError(f"Insufficient continuous trading for {symbol}")
    df_target_ind = add_technical_indicators(target_segment)

    # 4. Build feature matrices
    search_data_list = []
    
    if search_scope == "all_symbols":
        from api.stock_ai import get_supabase_symbols
        db_symbols = get_supabase_symbols(country=None)
        exch_symbols = []
        for s_info in db_symbols:
            s_symbol = s_info.get("symbol")
            s_exch = s_info.get("exchange", "EGX")
            if s_exch == sb_exchange:
                exch_symbols.append(f"{s_symbol}.{s_exch}")
                
        # Limit symbols to 80 for reasonable performance
        exch_symbols = exch_symbols[:80]
        if symbol not in exch_symbols:
            exch_symbols.append(symbol)
            
        for s_t in exch_symbols:
            try:
                df_s = df_target if s_t == symbol else _clean_prices(load_symbol_prices_direct(s_t), target_ts, sessions)
                if s_t == symbol or len(df_s) >= 40:
                    feat_df, cols = _eligible_features(df_s, features_to_use)
                    feat_df["symbol_source"] = s_t
                    search_data_list.append((s_t, df_s, feat_df, cols))
            except Exception:
                continue
    else:
        feat_df, cols = _eligible_features(df_target, features_to_use)
        feat_df["symbol_source"] = symbol
        search_data_list.append((symbol, df_target, feat_df, cols))
        
    if not search_data_list:
        raise ValueError("No searchable symbol database could be built.")
        
    comparison_cols = search_data_list[0][3]
    if not comparison_cols:
        raise ValueError("No valid features selected or computed.")
        
    combined_feats = pd.concat([item[2] for item in search_data_list])
    combined_feats_clean = combined_feats.dropna(subset=comparison_cols)
    # A historical target may only search information available as of its date.
    combined_feats_clean = combined_feats_clean[combined_feats_clean.index <= target_ts]
    
    # 5. Extract target feature vector
    target_rows = combined_feats_clean[
        (combined_feats_clean.index == target_ts) & 
        (combined_feats_clean["symbol_source"] == symbol)
    ]
    
    if target_rows.empty:
        raise ValueError(f"No valid features at {target_ts} for {symbol}")

    # Keep the displayed target metadata aligned with the date actually matched.
    target_close = float(df_target_ind.loc[target_ts, "Close"])
    target_rsi = float(df_target_ind.loc[target_ts, "RSI"]) if "RSI" in df_target_ind.columns and pd.notna(df_target_ind.loc[target_ts, "RSI"]) else None
    target_sma50 = float(df_target_ind.loc[target_ts, "SMA_50"]) if "SMA_50" in df_target_ind.columns else target_close
    target_sma200 = float(df_target_ind.loc[target_ts, "SMA_200"]) if "SMA_200" in df_target_ind.columns else target_close
    target_volume = float(df_target_ind.loc[target_ts, "Volume"])
        
    target_vector = target_rows.iloc[0][comparison_cols].values.astype(float)
    
    # 6. Standardize all features
    search_matrix_raw = combined_feats_clean[comparison_cols].values.astype(float)
    mean_vec = np.mean(search_matrix_raw, axis=0)
    std_vec = np.std(search_matrix_raw, axis=0)
    std_vec[std_vec == 0.0] = 1.0
    
    target_vector_std = (target_vector - mean_vec) / std_vec
    search_matrix_std = (search_matrix_raw - mean_vec) / std_vec
    
    # 7. Apply exclusion window (prevent target date from matching itself or nearby dates)
    # Use observed sessions, not calendar days. Every candidate needs
    # a full potential evaluation window as of the target.
    cutoff = target_ts - pd.Timedelta(days=exclusion_window)
    exclude_mask = np.zeros(len(combined_feats_clean), dtype=bool)
    for source, prices, _, _ in search_data_list:
        if len(prices) > forward_days:
            exclude_mask |= ((combined_feats_clean["symbol_source"].to_numpy() == source)
                             & (combined_feats_clean.index < cutoff)
                             & (combined_feats_clean.index <= prices.index[-forward_days - 1]))

    search_matrix_filtered = search_matrix_std[exclude_mask]
    filtered_index_df = combined_feats_clean[exclude_mask]
    
    # 8. Compute Cosine Similarity
    target_norm = np.linalg.norm(target_vector_std)
    if target_norm == 0.0:
        target_norm = 1.0
        
    row_norms = np.linalg.norm(search_matrix_filtered, axis=1)
    row_norms[row_norms == 0.0] = 1.0
    
    dot_products = np.dot(search_matrix_filtered, target_vector_std)
    similarities = dot_products / (row_norms * target_norm)
    
    filtered_index_df = filtered_index_df.copy()
    filtered_index_df["similarity"] = similarities
    
    # Sort and get top K, then apply exclusion window to prevent temporal clustering
    top_matches_df = filtered_index_df.sort_values(by="similarity", ascending=False)
    # A requested K is a maximum, never a reason to include unrelated patterns.
    top_matches_df = top_matches_df[top_matches_df["similarity"] >= min_similarity]
    source_prices = {item[0]: item[1] for item in search_data_list}
    
    # Apply temporal exclusion: ensure matches are at least exclusion_window days apart
    final_matches = []
    excluded_dates = set()
    
    for match_ts_candidate, row in top_matches_df.iterrows():
        # Check if this date is too close to any already selected match
        is_excluded = False
        for selected_ts, selected_row in final_matches:
            if selected_row["symbol_source"] == row["symbol_source"]:
                index = source_prices[row["symbol_source"]].index
                gap = abs(index.get_loc(match_ts_candidate) - index.get_loc(selected_ts))
            else:
                gap = abs((match_ts_candidate - selected_ts).days)
            if gap <= max(exclusion_window, forward_days):
                is_excluded = True
                break
        
        if not is_excluded:
            final_matches.append((match_ts_candidate, row))
            excluded_dates.add(match_ts_candidate)
            
            # Stop when we have k matches
            if len(final_matches) >= k:
                break
    
    # Convert back to DataFrame
    if final_matches:
        top_matches_df = pd.DataFrame([row for _, row in final_matches], 
                                      index=[ts for ts, _ in final_matches])
    else:
        top_matches_df = pd.DataFrame()
    
    # 9. Evaluate matches
    matches = []
    wins = 0
    losses = 0
    completed_matches = 0
    total_return = 0.0
    gross_gains = 0.0
    gross_losses = 0.0
    
    price_dfs = {item[0]: item[1] for item in search_data_list}
    
    # Target price path
    target_hist_df = target_segment
    target_hist_before = target_hist_df[target_hist_df.index <= target_ts].tail(10)
    target_hist_path = []
    if not target_hist_before.empty:
        t_ref_close = target_hist_before.iloc[-1]["close"]
        for dt_idx, r_val in target_hist_before.iterrows():
            target_hist_path.append({
                "date": dt_idx.strftime("%Y-%m-%d"),
                "close": float(r_val["close"]),
                "rel_change": float((r_val["close"] - t_ref_close) / t_ref_close) if t_ref_close else 0.0
            })
            
    for match_ts, row in top_matches_df.iterrows():
        match_symbol = row["symbol_source"]
        similarity_score = float(row["similarity"])
        
        source = price_dfs[match_symbol]
        match_price_df = source[source._segment == source.at[match_ts, "_segment"]]
        
        # 10-day history path leading to match
        match_before_df = match_price_df[match_price_df.index <= match_ts].tail(10)
        match_before_path = []
        if not match_before_df.empty:
            m_ref_close = match_before_df.iloc[-1]["close"]
            for dt_idx, r_val in match_before_df.iterrows():
                match_before_path.append({
                    "date": dt_idx.strftime("%Y-%m-%d"),
                    "close": float(r_val["close"]),
                    "rel_change": float((r_val["close"] - m_ref_close) / m_ref_close) if m_ref_close else 0.0
                })
                
        # Forward path
        end = min(target_ts, match_ts + pd.Timedelta(days=2 * forward_days + 5))
        match_after_df = match_price_df[(match_price_df.index > match_ts) & (match_price_df.index <= end)].head(forward_days)
        
        forward_path = []
        outcome = "open"
        mfe = 0.0
        mae = 0.0
        final_ret = 0.0
        exit_date = None
        exit_day_index = None
        exit_reason = "incomplete"
        ambiguous = False
        
        if not match_before_df.empty and not match_after_df.empty:
            entry_price = float(match_before_df.iloc[-1]["close"])
            
            for idx_after, (dt_idx, r_val) in enumerate(match_after_df.iterrows()):
                hi = float(r_val["high"]) if "high" in r_val and not pd.isna(r_val["high"]) else float(r_val["close"])
                lo = float(r_val["low"]) if "low" in r_val and not pd.isna(r_val["low"]) else float(r_val["close"])
                cl = float(r_val["close"])
                
                ret_high = (hi - entry_price) / entry_price if entry_price else 0.0
                ret_low = (lo - entry_price) / entry_price if entry_price else 0.0
                ret_close = (cl - entry_price) / entry_price if entry_price else 0.0
                
                mfe = max(mfe, ret_high)
                mae = min(mae, ret_low)
                
                forward_path.append({
                    "day": idx_after + 1,
                    "date": dt_idx.strftime("%Y-%m-%d"),
                    "close": cl,
                    "return": ret_close
                })
                
                if outcome == "open":
                    reason, realized, ambiguous = _exit_bar(entry_price, r_val, stop_loss, target_return)
                    if reason:
                        exit_reason = reason
                        final_ret = realized
                        outcome = "loss" if reason == "stop" else "win"
                        exit_date = dt_idx.strftime("%Y-%m-%d")
                        exit_day_index = idx_after + 1

            if outcome == "open" and len(forward_path) >= forward_days:
                final_ret = forward_path[forward_days - 1]["return"]
                outcome = "win" if final_ret > 0 else "loss" if final_ret < 0 else "flat"
                exit_date = forward_path[forward_days - 1]["date"]
                exit_day_index = forward_days
                exit_reason = "horizon_positive" if final_ret > 0 else "horizon_negative" if final_ret < 0 else "horizon_flat"

        is_completed = outcome in {"win", "loss", "flat"}
        if is_completed:
            completed_matches += 1

        if outcome == "win":
            wins += 1
            gross_gains += max(0.0, final_ret)
        elif outcome == "loss":
            losses += 1
            gross_losses += abs(min(0.0, final_ret))

        if is_completed:
            total_return += final_ret
        
        matches.append({
            "date": match_ts.strftime("%Y-%m-%d"),
            "symbol": match_symbol,
            "similarity": similarity_score,
            "entry_price": float(match_before_df.iloc[-1]["close"]) if not match_before_df.empty else 0.0,
            "outcome": outcome if is_completed else "incomplete",
            "final_return": float(final_ret) if is_completed else None,
            "net_return": net_return(final_ret) if is_completed else None,
            "ambiguous_bar": ambiguous,
            "path_interrupted": len(forward_path) < forward_days,
            "mfe": float(mfe),
            "mae": float(mae),
            "exit_date": exit_date,
            "exit_day_index": exit_day_index,
            "exit_reason": exit_reason,
            "before_path": match_before_path,
            "forward_path": forward_path
        })
        
    observed_matches = len(matches)
    total_matches = completed_matches
    win_rate = (wins / total_matches) if total_matches > 0 else 0.0
    average_return = (total_return / total_matches) if total_matches > 0 else 0.0
    profit_factor = (gross_gains / gross_losses) if gross_losses > 0 else None
    profit_factor_unbounded = gross_losses == 0 and gross_gains > 0
    # Observed mean return on completed cases is the sample expectancy.
    expected_value = average_return

    horizon_stats = {}
    for horizon in (h for h in (5, 10, 20) if h <= forward_days):
        if horizon <= 0:
            continue
        horizon_returns = [
            float(match["forward_path"][horizon - 1]["return"])
            for match in matches
            if len(match.get("forward_path") or []) >= horizon
        ]
        sorted_returns = sorted(horizon_returns)
        count = len(sorted_returns)
        median_return = (
            sorted_returns[count // 2]
            if count % 2
            else (sorted_returns[count // 2 - 1] + sorted_returns[count // 2]) / 2
        ) if count else 0.0
        horizon_stats[str(horizon)] = {
            "sessions": horizon,
            "sample_size": count,
            "positive_rate": sum(1 for value in sorted_returns if value > 0) / count if count else 0.0,
            "negative_rate": sum(1 for value in sorted_returns if value < 0) / count if count else 0.0,
            "average_return": sum(sorted_returns) / count if count else 0.0,
            "median_return": median_return,
            "best_return": max(sorted_returns) if count else 0.0,
            "worst_return": min(sorted_returns) if count else 0.0,
        }
    
    # Restrict highlights, not the research universe, for thinly traded stocks.
    turnover = float((target_segment.close * target_segment.volume).tail(20).median())
    res = {
        "highlight_eligible": total_matches >= 5 and turnover >= 250_000,
        "median_turnover_20": turnover,
        "symbol": symbol,
        "target_date": target_ts.strftime("%Y-%m-%d"),
        "method_version": 3,
        "cost_model": {"fee_per_side": FEE_PER_SIDE, "round_trip_slippage": ROUND_TRIP_SLIPPAGE},
        "minimum_similarity": min_similarity,
        "features": features_to_use,
        "target_values": {
            "close": target_close,
            "rsi": target_rsi,
            "sma50": target_sma50,
            "sma200": target_sma200,
            "volume": target_volume
        },
        "target_path": target_hist_path,
        "matches": matches,
        "stats": {
            "win_rate": float(win_rate),
            "average_return": float(average_return),
            "profit_factor": float(profit_factor) if profit_factor is not None else None,
            "profit_factor_unbounded": profit_factor_unbounded,
            "expected_value": float(expected_value),
            "total_matches": int(total_matches),
            "observed_matches": int(observed_matches),
            "horizon_stats": horizon_stats,
            "flat": int(total_matches - wins - losses),
            "net_average_return": net_return(average_return) if total_matches else None,
            "net_wins": sum(1 for m in matches if (m["net_return"] or 0) > 0),
            "wins": int(wins),
            "losses": int(losses)
        }
    }
    return sanitize_json_floats(res)


# ─── Market Wide Scanner & Publishing Logic ──────────────────────────────
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

# Initialize Supabase client
def _get_supabase():
    """Get thread-local Supabase client instance"""
    return _get_thread_local_supabase()


@lru_cache(maxsize=1)
def _get_recent_active_symbol_bases(max_stale_days: int = 30) -> Set[str]:
    """Return symbols that still have recent daily price data."""
    supabase = _get_supabase()
    if not supabase:
        return set()

    cutoff_date = (datetime.utcnow() - timedelta(days=max_stale_days)).date().isoformat()
    # 1. Prefer stock_scans_summary which has only ~280 active symbols per day and avoids full scan
    try:
        scan_res = (
            supabase.table("stock_scans_summary")
            .select("symbol")
            .gte("scan_date", cutoff_date)
            .limit(3000)
            .execute()
        )
        if scan_res.data:
            symbols = {r["symbol"].split(".")[0].upper() for r in scan_res.data if r.get("symbol")}
            if symbols:
                return symbols
    except Exception:
        pass

    # 2. Fallback to stock_prices scoped by exchange to utilize the composite index
    response = (
        supabase.table("stock_prices")
        .select("symbol,date")
        .eq("exchange", "EGX")
        .gte("date", cutoff_date)
        .order("date", desc=True)
        .limit(5000)
        .execute()
    )

    recent_symbols: Set[str] = set()
    for row in response.data or []:
        symbol_value = row.get("symbol")
        if symbol_value:
            recent_symbols.add(symbol_value.split(".")[0].upper())
    return recent_symbols


def _filter_report_scans(scans: List[Dict[str, Any]], max_stale_days: int = 30) -> List[Dict[str, Any]]:
    """Keep one scan per symbol and require recent market data."""
    try:
        active_symbols_data = get_supabase_symbols(country=None)
        active_symbols_set: Set[str] = {
            s.get("symbol").split(".")[0].upper()
            for s in active_symbols_data
            if s.get("symbol")
        }
    except Exception as e:
        print(f"⚠️ Could not fetch active symbols for similarity filtering: {e}")
        active_symbols_set = set()

    try:
        recent_symbols_set = _get_recent_active_symbol_bases(max_stale_days=max_stale_days)
    except Exception as e:
        print(f"⚠️ Could not fetch recent price symbols for similarity filtering: {e}")
        recent_symbols_set = set()

    filtered_scans: List[Dict[str, Any]] = []
    seen_symbols: Set[str] = set()

    for scan in scans:
        sym = scan.get("symbol")
        if not sym:
            continue

        sym_base = sym.split(".")[0].upper()

        if active_symbols_set and sym_base not in active_symbols_set:
            print(f"🚫 Filtering inactive symbol from similarity report: {sym}")
            continue

        if recent_symbols_set and sym_base not in recent_symbols_set:
            print(f"🚫 Filtering stale symbol with no recent prices from similarity report: {sym}")
            continue

        if sym_base in seen_symbols:
            continue

        seen_symbols.add(sym_base)
        filtered_scans.append(scan)

    return filtered_scans


def run_market_wide_similarity_scan(
    k: int = 10,
    forward_days: int = 10,
    target_return: float = 0.05,
    stop_loss: float = -0.03,
    features_to_use: Optional[List[str]] = None,
    min_win_rate: float = 0.0,  # Changed: include all results, no filtering
    max_workers: int = 10,
    search_scope: str = "same_symbol",
    progress_callback=None
) -> List[Dict[str, Any]]:
    """
    Scans ALL symbols in the exchange concurrently and finds similarity matches.
    Returns ALL results (no minimum win rate filter) so they can be displayed in UI.
    
    Args:
        k: Number of historical matches to find
        forward_days: Days to look forward for matching
        target_return: Target return percentage
        stop_loss: Stop loss percentage
        features_to_use: Specific features to use
        min_win_rate: Minimum win rate filter (0.0 = no filter, include all)
        max_workers: Number of concurrent workers
        search_scope: 'same_symbol' or 'all_symbols' (cross-symbol similarity)
        progress_callback: Callback function for progress updates
    """
    max_workers = int(os.getenv("SIMILARITY_MAX_WORKERS", str(max_workers)))
    from api.stock_ai import get_supabase_symbols
    
    print(f"🔄 Starting market-wide similarity scan...")
    print(f"   K={k}, Forward Days={forward_days}, Target={target_return}, Stop Loss={stop_loss}")
    
    # 1. Fetch active EGX symbols
    try:
        db_symbols = get_supabase_symbols(country=None)
    except Exception as e:
        print(f"❌ Error fetching symbols: {e}")
        return []
        
    exch_symbols = []
    for s_info in db_symbols:
        s_symbol = s_info.get("symbol")
        s_exch = s_info.get("exchange", "EGX")
        if s_exch == "EGX":
            exch_symbols.append(f"{s_symbol}.{s_exch}")
            
    # Scan all EGX symbols
    exch_symbols = list(set(exch_symbols))
    if not exch_symbols:
        print("❌ No EGX symbols found")
        return []
    
    print(f"📊 Found {len(exch_symbols)} symbols to scan")
    
    results = []
    scanned_count = 0
    failed_count = 0
    
    sessions = stock_ai.cached_trading_sessions("EGX")
    if not len(sessions):
        # A manual market-wide run may not have the daily snapshot yet.
        stock_ai._get_exchange_bulk_data("EGX")
        sessions = stock_ai.cached_trading_sessions("EGX")
    if not len(sessions):
        raise ValueError("No market session history available for EGX scan")

    def scan_one(sym):
        nonlocal scanned_count, failed_count
        try:
            res = run_historical_similarity(
                symbol=sym,
                target_date=None,
                k=k,
                forward_days=forward_days,
                target_return=target_return,
                stop_loss=stop_loss,
                features_to_use=features_to_use,
                exclusion_window=20,
                search_scope=search_scope, sessions=sessions
            )
            scanned_count += 1
            
            # Include all results (no minimum win rate filter)
            return res
            
        except Exception as e:
            failed_count += 1
            print(f"⚠️ Error scanning {sym}: {str(e)[:50]}")
            pass
        return None

    print(f"🚀 Running parallel scan with {max_workers} workers...")
    
    # Run in parallel with configurable workers
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(scan_one, sym): sym for sym in exch_symbols}
        completed = 0
        total = len(futures)
        
        for future in as_completed(futures):
            completed += 1
            res = future.result()
            if res:
                results.append(res)
            
            # Progress callback
            if progress_callback:
                progress_callback({
                    "completed": completed,
                    "total": total,
                    "percentage": round(completed / total * 100, 1),
                    "found": len(results)
                })
            
            if completed % 10 == 0:
                print(f"   Progress: {completed}/{total} ({round(completed/total*100, 1)}%) - Found: {len(results)}")
    
    as_of = max((s["target_date"] for s in results), default=None)
    if len(sessions):
        as_of = max(as_of or "", sessions[-1].strftime("%Y-%m-%d"))
    results = sorted((s for s in results if s["target_date"] == as_of), key=_rank)

    print(f"✅ Scan completed!")
    print(f"   Total scanned: {scanned_count}")
    print(f"   Failed: {failed_count}")
    print(f"   Results found: {len(results)}")
    print(f"   Best win rate: {max([r['stats'].get('win_rate', 0) for r in results], default=0) * 100:.1f}%")
    
    return results

_cached_similarity_report = None
_cached_report_timestamp = 0.0
CACHE_TTL_SECONDS = 300  # 5 minutes

def get_published_similarity_report() -> Dict[str, Any]:
    """Get the currently published similarity scan results from Supabase."""
    global _cached_similarity_report, _cached_report_timestamp
    import time
    now = time.time()
    if _cached_similarity_report is not None and (now - _cached_report_timestamp) < CACHE_TTL_SECONDS:
        return _cached_similarity_report

    try:
        supabase = _get_supabase()
        if not supabase:
            print("⚠️ Supabase not initialized, returning empty report")
            return {"scans": [], "updated_at": None, "name": "Market Similarity Report"}

        def _parse_scans(value: Any) -> List[Dict[str, Any]]:
            if isinstance(value, list):
                return value
            if isinstance(value, dict):
                return [value]
            if isinstance(value, str):
                try:
                    parsed = json.loads(value)
                    if isinstance(parsed, list):
                        return parsed
                    if isinstance(parsed, dict):
                        return [parsed]
                except Exception:
                    return []
            return []
        
        # Fetch the latest report from similarity_reports table
        response = supabase.table("similarity_reports").select("*").order("updated_at", desc=True).limit(1).execute()
        
        if response.data and len(response.data) > 0:
            report_row = response.data[0]
            raw_scans = _parse_scans(report_row.get("scans", []))
            
            # Optimization: raw_scans is already filtered during publication.
            # Bypassing _filter_report_scans (which queries 50k prices and all symbols from Supabase)
            # avoids huge performance degradation on every page load.
            filtered_scans = raw_scans

            report_dict = {
                    "id": report_row.get("id"),
                    "name": report_row.get("name", "Market Similarity Report"),
                    "scans": filtered_scans,
                    "k": report_row.get("k", 10),
                    "forward_days": report_row.get("forward_days", 10),
                    "target_return": report_row.get("target_return", 0.05),
                    "stop_loss": report_row.get("stop_loss", -0.03),
                    "updated_at": report_row.get("updated_at")
                }
            _cached_similarity_report = report_dict
            _cached_report_timestamp = now
            return report_dict
        else:
            print("📝 No published reports found in Supabase")
            return {"scans": [], "updated_at": None, "name": "Market Similarity Report"}
            
    except Exception as e:
        print(f"❌ Error loading published reports from Supabase: {e}")
        try:
            import api.stock_ai as stock_ai
            stock_ai._init_supabase(force=True)
        except Exception:
            pass
        return {"scans": [], "updated_at": None, "name": "Market Similarity Report"}

def publish_similarity_report(report_data: Dict[str, Any], *, invalidate_web: bool = True) -> Dict[str, Any]:
    """Save/Publish a new similarity scan report to Supabase."""
    global _cached_similarity_report, _cached_report_timestamp
    # Invalidate cache
    _cached_similarity_report = None
    _cached_report_timestamp = 0.0

    try:
        supabase = _get_supabase()
        if not supabase:
            print("❌ Supabase not initialized, cannot publish report")
            raise Exception("Supabase client not available")
        
        raw_scans = report_data.get("scans", [])
        filtered_scans = _filter_report_scans(raw_scans)
        if not filtered_scans or any(s.get("method_version") != 3 for s in filtered_scans):
            raise ValueError("Recalculate a valid v3 report before publication")
        filtered_scans.sort(key=_rank)

        report = {
            "name": report_data.get("name", "Market Similarity Report"),
            "scans": json.dumps(filtered_scans),  # Store filtered scans only
            "k": report_data.get("k", 10),
            "forward_days": report_data.get("forward_days", 10),
            "target_return": report_data.get("target_return", 0.05),
            "stop_loss": report_data.get("stop_loss", -0.03),
            "updated_at": datetime.now().isoformat()
        }
        
        # Insert into similarity_reports table
        response = supabase.table("similarity_reports").insert(report).execute()
        
        if response.data:
            published_report = response.data[0]
            print(f"✅ Report published to Supabase (ID: {published_report.get('id')})")
            update_similarity_followups(supabase, {**report, "id": published_report["id"], "scans": filtered_scans})
            if invalidate_web:
                # Manual publication must also refresh the shared Vercel generation.
                # The daily run handles its full invalidation once at completion.
                def refresh_web():
                    from api.cache_invalidation import invalidate_cache_tags, TAG_MARKET
                    try:
                        res = invalidate_cache_tags([TAG_MARKET], timeout=60.0) or {}
                        if res.get("error"):
                            print(f"[SIMILARITY] Web cache refresh deferred: {res.get('error')}")
                        elif res.get("invalidated"):
                            print(f"[SIMILARITY] Web cache refreshed: HTTP {res.get('status', 200)}")
                    except Exception as error:
                        print(f"[SIMILARITY] Web cache refresh deferred: {type(error).__name__}")
                threading.Thread(target=refresh_web, daemon=True).start()
            
            # Return the saved report
            return {
                "id": published_report.get("id"),
                "name": published_report.get("name"),
                "scans": json.loads(published_report.get("scans")) if isinstance(published_report.get("scans"), str) else published_report.get("scans"),
                "k": published_report.get("k"),
                "forward_days": published_report.get("forward_days"),
                "target_return": published_report.get("target_return"),
                "stop_loss": published_report.get("stop_loss"),
                "updated_at": published_report.get("updated_at")
            }
        else:
            raise Exception("No data returned from Supabase insert")
            
    except Exception as e:
        print(f"❌ Error publishing similarity report to Supabase: {e}")
        raise e
