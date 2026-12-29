import os
import pickle
import time
import datetime
import random
import numpy as np
import pandas as pd
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, HTTPException, Query

from api.symbols_local import load_symbols_for_country
from api import stock_ai
from api import medium_shadow_audit as medium_shadow
from api.acceleration_score import (
    calculate_acceleration_score,
    calculate_dynamic_risk,
    calculate_momentum_sentiment,
)
from api.stock_ai import (
    _get_exchange_bulk_data,
    _get_data_with_indicators_cached,
    _get_massive_features_cached,
    _get_model_cached,
    _set_model_cache,
    _ensure_feature_columns,
    add_technical_indicators,
    add_trade_levels,
    get_distribution_gate,
    prepare_for_ai,
    get_top_reasons,
    LGBM_PREDICTORS,
    RF_PREDICTORS,
    _PcaTransformer,
    _LgbmBoosterClassifier,
    _MetaLabelingClassifier,
)
from api.train_exchange_model import add_massive_features, add_market_context
from api.council import TheCouncil
from api.council_validator import CouncilValidator, load_council_validator_from_path
from api.market_status_gate import should_reject_new_buys
from api.model_utils import align_pandas_categories_to_booster, safe_model_path

router = APIRouter(prefix="/scan/fast", tags=["scan-fast"])

# Number of parallel workers for feature calculation
MAX_WORKERS = 4

# Fundamentals cache (per exchange)
_FUNDAMENTALS_CACHE: Dict[str, Dict[str, Any]] = {}
_FUNDAMENTALS_CACHE_TTL_SECONDS = 900


def _normalize_exchange(value: str) -> str:
    ex = (value or "").strip().upper()
    if not ex:
        return ex
    for sep in ("(", " ", "/"):
        if sep in ex:
            ex = ex.split(sep)[0].strip()
    return ex


def _get_exchange_fundamentals_map(exchange: str) -> Dict[str, Dict[str, Any]]:
    stock_ai._init_supabase()
    sb = stock_ai.supabase
    if not sb:
        return {}
    ex = _normalize_exchange(exchange)
    if not ex:
        return {}
    now = time.time()
    debug_on = os.getenv("DEBUG_FUNDAMENTALS") == "1"
    cached = _FUNDAMENTALS_CACHE.get(ex)
    
    if cached and (now - cached.get("ts", 0) < _FUNDAMENTALS_CACHE_TTL_SECONDS) and not debug_on:
        return cached.get("data", {})
    if cached and debug_on:
        print(f"DEBUG FUND: cache bypass for {ex} (cached rows={len(cached.get('data', {}))})")

    try:
        if debug_on:
            try:
                url = os.getenv("NEXT_PUBLIC_SUPABASE_URL") or ""
                host = url.replace("https://", "").replace("http://", "").split("/")[0]
                res_count = sb.table("stock_fundamentals").select("symbol", count="exact").limit(1).execute()
                print(f"DEBUG FUND: table count={getattr(res_count, 'count', None)} host={host}")
            except Exception as e:
                print(f"DEBUG FUND: count query failed: {e}")

        res = (
            sb.table("stock_fundamentals")
            .select("symbol, exchange, data, fund_score")
            .filter("exchange", "ilike", f"%{ex}%")
            .limit(5000)
            .execute()
        )
        rows = res.data or []
        if debug_on:
            sample = [str(r.get("exchange")) for r in rows[:10]]
            print(f"DEBUG FUND: query ilike(%{ex}%) rows={len(rows)} sample_ex={sample}")
        if not rows:
            if debug_on:
                print(f"DEBUG FUND: no rows for exchange={ex}, trying fallback without filter")
            res = sb.table("stock_fundamentals").select("symbol, exchange, data, fund_score").execute()
            rows = res.data or []
            if debug_on:
                sample_ex = [str(r.get("exchange")) for r in rows[:10]]
                print(f"DEBUG FUND: fallback rows={len(rows)} sample_ex={sample_ex}")

        fmap: Dict[str, Dict[str, Any]] = {}
        if debug_on and rows:
            sample_ex = sorted({str(r.get("exchange") or "").strip() for r in rows[:50]})
            print(f"DEBUG FUND: sample exchanges (first 50 rows)={sample_ex}")

        for row in rows:
            row_ex = _normalize_exchange(str(row.get("exchange") or ""))
            if row_ex != ex:
                continue
            symbol = (row.get("symbol") or "").upper()
            if not symbol:
                continue
            data = row.get("data") or {}
            if isinstance(data, str):
                try:
                    import json
                    data = json.loads(data)
                except Exception:
                    data = {}
            col_fund_score = row.get("fund_score")
            sector_val = str(data.get("sector") or data.get("Sector") or "").strip()
            industry_val = data.get("industry") or data.get("Industry")
            industry_val = industry_val.strip() if isinstance(industry_val, str) else ""
            fmap[symbol] = {
                "peRatio": data.get("peRatio"),
                "eps": data.get("eps"),
                "dividendYield": data.get("dividendYield"),
                "marketCap": data.get("marketCap"),
                "fund_score": col_fund_score if col_fund_score is not None else data.get("fund_score") or data.get("fundamental_score"),
                "sector": sector_val or "Unknown",
                "industry": industry_val or "Unknown",
                "isListed": data.get("isListed"),
                "listingStatus": data.get("listingStatus"),
            }
        _FUNDAMENTALS_CACHE[ex] = {"ts": now, "data": fmap}
        return fmap
    except Exception as e:
        print(f"DEBUG FUND: fundamentals fetch failed for {ex}: {e}")
        return {}


def _load_strict_egx_universe():
    """Use validated listing inventory, not a possibly incomplete price picker."""
    from api.egx_inventory import CACHE_KEY, _validated_snapshot
    stock_ai._init_supabase()
    if stock_ai.supabase is None:
        raise RuntimeError("Publication inventory unavailable")
    result = (stock_ai.supabase.table("market_cache").select("payload")
              .eq("cache_key", CACHE_KEY).eq("country", "Egypt").limit(1).execute()).data or []
    if not result:
        raise RuntimeError("Publication inventory unavailable")
    rows, metadata, observed = _validated_snapshot(result[0]["payload"])
    return rows, {"source": metadata["source"], "observed_at": observed.isoformat(), "count": len(rows)}


def _explicit_listing_inactive(row, fund):
    """Unknown history is never evidence a listed instrument stopped trading."""
    for src in (row, fund):
        if isinstance(src, dict) and (src.get("isListed") is False or
                str(src.get("listingStatus") or "").strip().lower() in {"delisted", "suspended"}):
            return True
    return False


def _inventory_freshness_problem(inventory_meta, required_session):
    """Weekly inventory needs a real observation no more than two weeks old."""
    from zoneinfo import ZoneInfo
    try:
        expected = datetime.date.fromisoformat(required_session)
        observed = datetime.datetime.fromisoformat(inventory_meta["observed_at"])
        if observed.tzinfo is None:
            raise ValueError("Missing timezone")
        age = (expected - observed.astimezone(ZoneInfo("Africa/Cairo")).date()).days
        if age < 0:
            return "publication_inventory_invalid", age
        return ("publication_inventory_stale" if age > 14 else None), age
    except (TypeError, ValueError, KeyError, AttributeError):
        return "publication_inventory_invalid", None


class FastScanResult(Dict[str, Any]):
    pass


def _load_model(model_name: str, return_raw_prob: bool = False):
    """Load a model artifact, supporting meta_labeling_system, lgbm_booster, and legacy formats.
    Uses the same loading logic as stock_ai.py to ensure PCA support.
    """
    models_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "models"))
    # Security: reject traversal/absolute paths before opening + pickle.load
    try:
        model_path = safe_model_path(model_name, models_dir)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    cached = _get_model_cached(model_path, return_raw_prob=return_raw_prob)
    if cached:
        return cached

    if not os.path.exists(model_path):
        raise FileNotFoundError(f"Model file not found: {model_path}")

    # Guard against git-lfs pointer files (missing large binary LFS objects).
    # These deserialize as a small text pointer and break pickle with
    # "invalid load key, 'v'" — surface the real cause instead.
    from api.model_utils import ensure_real_model_artifact, is_git_lfs_pointer
    if is_git_lfs_pointer(model_path):
        ensure_real_model_artifact(model_path)
    if is_git_lfs_pointer(model_path):
        raise FileNotFoundError(
            f"Model file is an unresolved git-lfs pointer: {model_path}. "
            "Set HF_SPACE_REPO_ID/HF_TOKEN or upload the real artifact."
        )

    with open(model_path, "rb") as f:
        artifact = pickle.load(f)

    predictors: Optional[List[str]] = None
    is_lgbm = False
    model = artifact

    try:
        import lightgbm as lgb
        import xgboost as xgb_mod
    except Exception:
        lgb = None
        xgb_mod = None

    # ── meta_labeling_system artifact (NEW format) ──────────────────────────
    if isinstance(artifact, dict) and artifact.get("kind") == "meta_labeling_system":
        if lgb is None:
            raise ValueError("lightgbm is required to load meta_labeling_system artifacts")

        primary_art = artifact.get("primary_model")
        if not isinstance(primary_art, dict) or primary_art.get("kind") != "lgbm_booster":
            raise ValueError("Invalid meta_labeling_system artifact: missing primary_model")

        model_str = primary_art.get("model_str")
        if not isinstance(model_str, str) or not model_str.strip():
            raise ValueError("Invalid meta_labeling_system artifact: missing primary model_str")

        booster = lgb.Booster(model_str=model_str)

        # PCA extraction
        pca = primary_art.get("pca")
        scaler = primary_art.get("scaler")
        pca_features = primary_art.get("pca_features")
        pca_transformer = None
        if pca is not None and scaler is not None and pca_features:
            pca_transformer = _PcaTransformer(pca, scaler, pca_features)

        primary_clf = _LgbmBoosterClassifier(booster, 0.5, pca_transformer=pca_transformer)

        f_names = primary_art.get("feature_names")
        if isinstance(f_names, list) and f_names:
            if pca_features:
                predictors = [c for c in f_names if not c.startswith("PCA_Momentum_")] + list(pca_features)
            else:
                predictors = f_names
        else:
            try:
                predictors = list(booster.feature_name())
            except Exception:
                predictors = LGBM_PREDICTORS

        meta_model = artifact.get("meta_model")
        meta_feature_names = artifact.get("meta_feature_names") or []
        meta_threshold = artifact.get("meta_threshold", 0.7)

        model = _MetaLabelingClassifier(primary_clf, meta_model, meta_feature_names, meta_threshold, return_raw_prob=return_raw_prob)
        try:
            model._primary_booster = booster
            model.categorical_features = list(primary_art.get("categorical_features") or [])
            opt_th = artifact.get("optimal_threshold") or artifact.get("buyThreshold")
            if isinstance(opt_th, (int, float)) and 0.05 < float(opt_th) < 0.95:
                model.optimal_threshold = float(opt_th)
            preset_val = artifact.get("feature_preset") or artifact.get("featurePreset")
            if preset_val:
                model.feature_preset = str(preset_val)
        except Exception:
            pass
        is_lgbm = True

    # ── lgbm_booster artifact ────────────────────────────────────────────────
    elif isinstance(artifact, dict) and artifact.get("kind") == "lgbm_booster":
        if lgb is None:
            raise ValueError("lightgbm is required to load lgbm_booster artifacts")

        model_str = artifact.get("model_str")
        if not isinstance(model_str, str) or not model_str.strip():
            raise ValueError("Invalid lgbm_booster artifact: missing model_str")

        booster = lgb.Booster(model_str=model_str)

        # PCA extraction
        pca = artifact.get("pca")
        scaler = artifact.get("scaler")
        pca_features = artifact.get("pca_features")
        pca_transformer = None
        if pca is not None and scaler is not None and pca_features:
            pca_transformer = _PcaTransformer(pca, scaler, pca_features)

        threshold = artifact.get("threshold", 0.5)
        model = _LgbmBoosterClassifier(
            booster,
            threshold if isinstance(threshold, (int, float)) else 0.5,
            pca_transformer=pca_transformer
        )
        is_lgbm = True

        f_names = artifact.get("feature_names")
        if isinstance(f_names, list) and f_names:
            if pca_features:
                predictors = [c for c in f_names if not c.startswith("PCA_Momentum_")] + list(pca_features)
            else:
                predictors = f_names
        else:
            try:
                predictors = list(booster.feature_name())
            except Exception:
                predictors = LGBM_PREDICTORS

    # ── legacy dict with primary_model key ──────────────────────────────────
    elif isinstance(artifact, dict) and "primary_model" in artifact:
        predictors = artifact.get("predictors")
        is_lgbm = artifact.get("is_lgbm", False)
        artifact = artifact["primary_model"]
        model = artifact

    # ── standard sklearn-like object ────────────────────────────────────────
    else:
        try:
            is_lgbm = lgb is not None and (
                isinstance(artifact, lgb.Booster) or "lightgbm" in type(artifact).__module__
            )
        except Exception:
            is_lgbm = False

        if hasattr(artifact, "feature_names_"):
            predictors = list(getattr(artifact, "feature_names_") or [])
        if predictors is None and hasattr(artifact, "feature_name_"):
            predictors = list(getattr(artifact, "feature_name_"))
        if predictors is None and hasattr(artifact, "feature_names_in_"):
            predictors = list(getattr(artifact, "feature_names_in_"))
        if predictors is None and hasattr(artifact, "predictors"):
            try:
                predictors = list(getattr(artifact, "predictors"))
            except Exception:
                predictors = None

    # Extract optimal_threshold_by_regime & calibrated metadata from artifact if present
    optimal_threshold_by_regime = None
    if isinstance(artifact, dict):
        optimal_threshold_by_regime = artifact.get("optimal_threshold_by_regime")

    # Final fallback to defaults
    if predictors is None or len(predictors) == 0:
        predictors = LGBM_PREDICTORS if is_lgbm else RF_PREDICTORS

    if optimal_threshold_by_regime is not None and model is not None:
        try:
            model.optimal_threshold_by_regime = optimal_threshold_by_regime
        except Exception:
            pass
    if isinstance(artifact, dict) and model is not None:
        try:
            if getattr(model, "optimal_threshold", None) is None:
                opt_th = artifact.get("optimal_threshold") or artifact.get("buyThreshold")
                if isinstance(opt_th, (int, float)) and 0.05 < float(opt_th) < 0.95:
                    model.optimal_threshold = float(opt_th)
            if getattr(model, "feature_preset", None) is None:
                preset_val = artifact.get("feature_preset") or artifact.get("featurePreset")
                if preset_val:
                    model.feature_preset = str(preset_val)
            if getattr(model, "categorical_features", None) is None:
                model.categorical_features = list(artifact.get("categorical_features") or [])
        except Exception:
            pass

    _set_model_cache(model_path, model, predictors, is_lgbm, return_raw_prob=return_raw_prob)
    return _get_model_cached(model_path, return_raw_prob=return_raw_prob)


class _BoosterWrapper:
    """Wrapper to give LightGBM Booster a sklearn-like predict interface."""
    def __init__(self, booster, threshold: float = 0.45): # Match stock_ai
        self.booster = booster
        self.threshold = threshold

    def predict(self, X):
        import numpy as np
        raw = self.booster.predict(X)
        return (np.asarray(raw) >= self.threshold).astype(int)

    @property
    def feature_importances_(self):
        try:
            return self.booster.feature_importance()
        except Exception:
            return []

    def predict_proba(self, X):
        import numpy as np
        raw = self.booster.predict(X)
        probs = np.asarray(raw)
        # Return 2-column format: [prob_class_0, prob_class_1]
        return np.column_stack([1 - probs, probs])


def _is_stock_active(df: pd.DataFrame, max_stale_days: int = 30, current_date=None) -> Tuple[bool, str]:
    """
    Check if a stock is still actively trading based on recent price data.
    Returns (is_active, reason).
    """
    if df is None or df.empty:
        return False, "No price data"

    last_row = df.iloc[-1]
    last_close = float(last_row.get("Close", last_row.get("close", 0)))
    if last_close <= 0:
        return False, f"Last close is zero ({last_close})"

    # Check last date
    last_date = None
    if isinstance(df.index, pd.DatetimeIndex):
        last_date = df.index[-1]
    elif "date" in df.columns:
        last_date = pd.to_datetime(df["date"].iloc[-1], errors="coerce")
    elif "timestamp" in df.columns:
        last_date = pd.to_datetime(df["timestamp"].iloc[-1], errors="coerce")

    if last_date is not None:
        if current_date:
            now_dt = pd.to_datetime(current_date)
        else:
            now_dt = pd.Timestamp.now()
        days_since = (now_dt - last_date).days
        if days_since > max_stale_days:
            return False, f"Last data {days_since} days ago (>{max_stale_days})"

    # Check recent volume (last 5 days)
    recent_volume = df.tail(5).get("Volume", df.tail(5).get("volume", pd.Series([0])))
    recent_volume = pd.to_numeric(recent_volume, errors="coerce").fillna(0)
    if recent_volume.sum() == 0:
        return False, "Zero trading volume in last 5 days"

    return True, "Active"


def _diagnostic_number(value: Any) -> Optional[float]:
    """Return a JSON-safe float for audit logging, or None if not finite."""
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if np.isfinite(number) else None


def _diagnostic_int(value: Any) -> Optional[int]:
    """Return an int for audit logging, or None if it cannot be converted."""
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _stock_quality_failures(
    *,
    ema50_ratio: float,
    sma50_ratio: float,
    rsi_val: float,
    adx_val_gate: float,
    pos_52w: float,
    cmf_val: float,
    mm_dist: float,
    rvol_val: float,
    rel_str: float,
) -> List[Dict[str, Any]]:
    """List every failed stock-quality condition, in gate order.

    Logging only: these are exactly the conditions and thresholds the
    quality gate has always applied, so a non-empty list rejects exactly
    the candidates the previous compound ``or`` expression rejected.
    """
    raw_inputs = {
        "ema50_ratio":ema50_ratio,"sma50_ratio":sma50_ratio,"rsi":rsi_val,
        "adx_14":adx_val_gate,"position_52w":pos_52w,"cmf_20":cmf_val,
        "mm_distribution":mm_dist,"r_vol":rvol_val,"relative_strength":rel_str,
    }
    invalid = [
        {"condition":key,"value":None,"threshold":None,"reason":"missing_or_nonfinite"}
        for key,value in raw_inputs.items()
        if _diagnostic_number(value) is None or isinstance(value,(bool,np.bool_))
    ]
    if invalid:
        return invalid
    checks = (
        ("ema50_ratio", ema50_ratio, 0.0, ema50_ratio <= 0.0),
        ("sma50_ratio", sma50_ratio, 0.0, sma50_ratio <= 0.0),
        ("rsi_below_min", rsi_val, 35.0, rsi_val < 35.0),
        ("rsi_above_max", rsi_val, 70.0, rsi_val > 70.0),
        ("adx_14", adx_val_gate, 18.0, adx_val_gate < 18.0),
        ("position_52w", pos_52w, 0.45, pos_52w < 0.45),
        ("cmf_20", cmf_val, 0.0, cmf_val < 0.0),
        ("mm_distribution", mm_dist, 0.30, mm_dist > 0.30),
        ("r_vol", rvol_val, 0.90, rvol_val < 0.90),
        ("relative_strength", rel_str, 0.0, rel_str < 0.0),
    )
    return [
        {
            "condition": condition,
            "value": _diagnostic_number(value),
            "threshold": threshold,
        }
        for condition, value, threshold, failed in checks
        if failed
    ]


def _news_sentiment_veto_detail(news_sentiment: Dict[str, Any]) -> Dict[str, Any]:
    """Audit detail for the negative-news veto (logging only)."""
    return {
        "negative_flag": _diagnostic_int(news_sentiment.get("negative_flag")),
        "sentiment_score": _diagnostic_number(news_sentiment.get("sentiment_score", 0.0)),
        "news_count": _diagnostic_int(news_sentiment.get("news_count", 0)),
    }


def _top_model_scores(
    diagnostics: Dict[str, Dict[str, Any]], limit: int = 10
) -> List[Dict[str, Any]]:
    """Top evaluated candidates with their recorded rejection reason.

    ``scan_health`` (and therefore the recommendation decision audit log,
    which copies it verbatim) is built from this, so the reason recorded
    in each candidate's diagnostic must survive into the returned rows.
    """
    rows = []
    for sym, row in diagnostics.items():
        if row.get("status") != "evaluated":
            continue
        rejection = row.get("rejection", "unknown")
        rows.append(
            {
                "symbol": sym,
                "probability": row["probability"],
                "model_buy": row["model_buy"],
                "rejection": rejection,
                "reason_code": row.get("reason_code") or rejection,
                "rejection_detail": row.get("rejection_detail"),
            }
        )
    return sorted(rows, key=lambda row: row["probability"], reverse=True)[:limit]


def _process_symbol(
    sym: str,
    ex: str,
    name: str,
    df,
    model,
    predictors: List[str],
    min_precision: float,
    target_pct: float = 2.0,
    stop_loss_pct: float = 1.0,
    look_forward_days: int = 20,
    buy_threshold: float = 0.45,
    fundamentals_map: Optional[Dict[str, Dict[str, Any]]] = None,
    council: Optional[TheCouncil] = None,
    market_df: Optional[pd.DataFrame] = None,
    validator: Optional[CouncilValidator] = None,
    sector_returns_df: Optional[pd.DataFrame] = None,
    to_date: Optional[str] = None,
    return_raw_prob: bool = False,
    diagnostic: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Process a single symbol - called in parallel."""
    if diagnostic is not None:
        diagnostic["status"] = "filtered"
    try:
        raw = df
        if len(raw) > 500:
            raw = raw.iloc[-500:].copy()

        # 🚫 Skip delisted/suspended stocks
        is_active, reason = _is_stock_active(raw, current_date=to_date)
        if not is_active:
            if diagnostic is not None:
                diagnostic.update(status="filtered", rejection="inactive")
            return None
        
        # 1. Technical Indicators (Fast + Massive) - Using Cached Versions
        feat = _get_data_with_indicators_cached(sym, ex or "EGX", raw, add_technical_indicators)
        
        # Merge fundamentals and sector returns BEFORE massive features to match training pipeline
        feat['symbol'] = sym
        symbol_sector = "Unknown"
        symbol_industry = "Unknown"
        if fundamentals_map:
            fund = fundamentals_map.get(sym.upper()) or fundamentals_map.get(sym)
            if fund:
                # Map fundamentals to columns expected by the models (assign to reduce fragmentation)
                fund_data = {key: fund.get(key) for key in ["peRatio", "eps", "dividendYield", "marketCap", "fund_score"]}
                feat = feat.assign(**fund_data)
                symbol_sector = fund.get("sector", "Unknown") or "Unknown"
                symbol_industry = fund.get("industry") or "Unknown"
        
        feat["sector"] = symbol_sector
        
        if sector_returns_df is not None and not sector_returns_df.empty:
            sec_df = sector_returns_df[sector_returns_df["sector"] == symbol_sector]
            if not sec_df.empty:
                sec_map = dict(zip(sec_df["date_only"], sec_df["daily_return"]))
                if isinstance(feat.index, pd.DatetimeIndex):
                    date_keys = feat.index.date
                elif "date" in feat.columns:
                    date_keys = pd.to_datetime(feat["date"]).dt.date
                else:
                    date_keys = pd.to_datetime(feat.index).date
                feat["sector_avg_return"] = pd.Series(date_keys, index=feat.index).map(sec_map)

        feat = _get_massive_features_cached(sym, ex or "EGX", feat)
        # Categorical fundamentals are independent of the OHLC feature cache.
        feat = feat.assign(industry=symbol_industry)

        # 2. Market Context
        if market_df is not None:
            feat = add_market_context(feat, market_df)
        
        # prepare_for_ai fills numeric NaNs with zero; validate critical observed
        # EGX publication inputs *before* that imputation can erase missingness.
        medium_shadow.features(diagnostic, feat, section="observed_features")
        missing_critical = []
        if diagnostic is not None and str(ex).upper() == "EGX" and buy_threshold > 0.0 and not return_raw_prob and not feat.empty:
            observed = feat.iloc[-1]
            keys = ("RSI","ADX_14","feat_52w_position","CMF_20","MM_Distribution","R_VOL","feat_rel_strength")
            missing_critical = [key for key in keys
                if _diagnostic_number(observed.get(key)) is None
                or isinstance(observed.get(key),(bool,np.bool_))]
            for ratio,raw_ma in (("EMA_50_Ratio","EMA_50"),("SMA_50_Ratio","SMA_50")):
                value = observed.get(ratio) if ratio in feat.columns else observed.get(raw_ma)
                number = _diagnostic_number(value)
                if (number is None or isinstance(value,(bool,np.bool_))
                        or (ratio not in feat.columns and number <= 0.0)):
                    missing_critical.append(ratio)
        # 4. Labeling & Candidate Prep
        candidate = prepare_for_ai(feat, target_pct=target_pct, stop_loss_pct=stop_loss_pct, look_forward_days=look_forward_days, drop_labels=False)
        
        if len(candidate) < 60:
            if diagnostic is not None:
                diagnostic.update(status="filtered", rejection="insufficient_features")
            return None

        # Stationary ratios expected by stationary meta_labeling_system models (matches training)
        close_s = pd.to_numeric(candidate["Close"], errors="coerce").replace(0.0, np.nan)
        ratio_cols: Dict[str, Any] = {}
        if "ATR_14" in candidate.columns and "ATR_pct" not in candidate.columns:
            ratio_cols["ATR_pct"] = (pd.to_numeric(candidate["ATR_14"], errors="coerce") / close_s).fillna(0.02)
        if "SMA_50" in candidate.columns and "SMA_50_Ratio" not in candidate.columns:
            ratio_cols["SMA_50_Ratio"] = (close_s / pd.to_numeric(candidate["SMA_50"], errors="coerce").replace(0.0, np.nan) - 1.0).fillna(0.0)
        if "EMA_50" in candidate.columns and "EMA_50_Ratio" not in candidate.columns:
            ratio_cols["EMA_50_Ratio"] = (close_s / pd.to_numeric(candidate["EMA_50"], errors="coerce").replace(0.0, np.nan) - 1.0).fillna(0.0)
        if ratio_cols:
            candidate = candidate.assign(**ratio_cols)

        medium_shadow.features(diagnostic, candidate)
        # Liquidity guard for Egypt: Reject illiquid stocks with low trading volume
        if str(ex).upper() == "EGX" and buy_threshold > 0.0 and not return_raw_prob:
            recent_close = candidate["Close"]
            recent_vol = candidate["Volume"]
            recent_turnover = recent_close * recent_vol
            curr_turnover = float(recent_turnover.iloc[-1]) if len(recent_turnover) > 0 else 0.0
            avg_turnover_20 = float(recent_turnover.tail(20).mean()) if len(recent_turnover) >= 20 else float(recent_turnover.mean())
            active_sessions = int((recent_vol.tail(20) > 0).sum()) if len(recent_vol) >= 20 else int((recent_vol > 0).sum())
            if diagnostic is not None and medium_shadow.SECTION in diagnostic:
                medium_shadow.sample(diagnostic, "entry_liquidity", {
                    "turnover": curr_turnover, "average_turnover_20": avg_turnover_20,
                    "active_sessions_20": active_sessions,
                })
            if curr_turnover < 250_000 or avg_turnover_20 < 500_000 or active_sessions < 10:
                if diagnostic is not None:
                    diagnostic.update(status="filtered", rejection="liquidity")
                return None
        
        # Liquidity/inactive/history vetoes already made a decision where possible.
        # Only now demand complete critical evidence for rows that need model evaluation.
        if missing_critical:
            diagnostic.update(status="invalid_quality_data",rejection="quality_data_invalid",
                                  reason="missing_or_nonfinite_quality_features",
                              rejection_detail={"missing_features":missing_critical})
            return None

        # We only care about the last row for the real-time scan.
        # A preparation/feature cache dropping the closing row must not be
        # treated as a valid same-session HOLD (eligibility checks only BUYs).
        if diagnostic is not None and to_date is not None:
            model_day = pd.to_datetime(candidate.index[-1], errors="coerce")
            if pd.isna(model_day) or model_day.date().isoformat() != to_date:
                diagnostic.update(status="stale_feature_data", rejection="stale_model_features",
                                  reason="stale_model_features")
                return None
        candidate = candidate.iloc[[-1]].copy()

        if diagnostic is not None and str(ex).upper() == "EGX" and buy_threshold > 0.0 and not return_raw_prob:
            quality_keys = ("EMA_50_Ratio","SMA_50_Ratio","RSI","ADX_14",
                            "feat_52w_position","CMF_20","MM_Distribution","R_VOL","feat_rel_strength")
            row_for_quality = candidate.iloc[-1]
            missing_quality = [
                key for key in quality_keys
                if _diagnostic_number(row_for_quality.get(key)) is None
                or isinstance(row_for_quality.get(key),(bool,np.bool_))
            ]
            if missing_quality:
                diagnostic.update(status="invalid_quality_data",rejection="quality_data_invalid",
                                  reason="missing_or_nonfinite_quality_features",
                                  rejection_detail={"missing_features":missing_quality})
                return None

        _ensure_feature_columns(candidate, predictors)
        # Preserve raw categories/PCA inputs before the base member alignment;
        # KING may have different category levels than the primary model.
        council_candidate = candidate.copy() if council else None
        available_predictors = [p for p in predictors if p in candidate.columns]
        primary_booster = getattr(model, "_primary_booster", None) or getattr(getattr(model, "primary_model", None), "booster", None)
        cat_cols = [c for c in (getattr(model, "categorical_features", None) or ["sector"]) if c in candidate.columns]
        if primary_booster is not None and cat_cols:
            candidate = align_pandas_categories_to_booster(
                candidate,
                cat_cols=cat_cols,
                booster=primary_booster,
                cat_cols_order=cat_cols,
            )

        if os.getenv("DEBUG_FUNDAMENTALS") == "1" and random.random() < 0.02:
            r = candidate.iloc[0]
            sample = {
                "peRatio": r.get("peRatio") if "peRatio" in r else None,
                "eps": r.get("eps") if "eps" in r else None,
                "dividendYield": r.get("dividendYield") if "dividendYield" in r else None,
                "marketCap": r.get("marketCap") if "marketCap" in r else None,
                "fund_score": r.get("fund_score") if "fund_score" in r else None,
            }
            present = [k for k, v in sample.items() if v not in (None, "", 0, 0.0)]
            print(f"DEBUG FUND: {sym}.{ex} present={present} sample={sample}")
        
        if not available_predictors:
            if diagnostic is not None:
                diagnostic["status"] = "model_error"
                diagnostic["reason"] = "no_predictors"
            return None
        
        prob = None
        if hasattr(model, "predict_proba"):
            try:
                prob = float(model.predict_proba(candidate[available_predictors])[0][1])
                pred = 1 if prob >= buy_threshold else 0
            except Exception:
                if diagnostic is not None:
                    raise
                pred = int(model.predict(candidate[available_predictors])[0])
        else:
            pred = int(model.predict(candidate[available_predictors])[0])
        
        precision = prob if prob is not None else 0.5
        if diagnostic is not None:
            if prob is None or not np.isfinite(prob) or not 0.0 <= prob <= 1.0:
                raise ValueError("Invalid model probability")
            diagnostic.update(status="evaluated", probability=prob, model_buy=bool(pred))
            if pred != 1 and buy_threshold > 0.0:
                # The primary model already rejected this candidate. No
                # publication depends on secondary votes; avoid running their
                # interactive categorical-recovery path on a shared model.
                diagnostic.update(
                    rejection="model_threshold",
                    reason_code="model_threshold:probability_below_threshold",
                    rejection_detail={
                        "condition": "probability",
                        "value": _diagnostic_number(prob),
                        "threshold": _diagnostic_number(buy_threshold),
                    },
                )
                return None

        # Optional validator gating (trained on base-model BUY candidates)
        validator_score = None
        if validator is not None and precision is not None:
            try:
                validator_score = float(
                    validator.predict_proba(candidate, primary_conf=np.asarray([float(precision)]))[0][1]
                )
            except Exception:
                if diagnostic is not None and pred == 1:
                    raise ValueError("Configured validator inference failed")
                validator_score = None
            if diagnostic is not None and pred == 1:
                approval = float(getattr(validator, "approval_threshold", 0.5))
                if (validator_score is None or not np.isfinite(validator_score) or not 0.0 <= validator_score <= 1.0
                        or not np.isfinite(approval) or not 0.0 <= approval <= 1.0):
                    raise ValueError("Configured validator score or threshold invalid")
        
        if diagnostic is not None and medium_shadow.SECTION in diagnostic:
            medium_shadow.sample(diagnostic, "validator", {"score":validator_score,
                "threshold":getattr(validator,"approval_threshold",None)})
        # Phase 2: Council Filtering
        council_score = 0.0
        consensus_ratio = ""
        detailed_votes = {}
        if council:
            # Evaluate weighted consensus and per-model votes in a single inference pass
            scores, votes = (council.evaluate(council_candidate, strict=True)
                             if diagnostic is not None and pred == 1 else council.evaluate(council_candidate))
            if diagnostic is not None and pred == 1:
                if len(scores) != 1 or not np.isfinite(scores[0]) or not 0.0 <= float(scores[0]) <= 1.0:
                    raise ValueError("Invalid configured council score")
                if not votes or any(len(v) != 1 or not np.isfinite(v[0]) or not 0.0 <= float(v[0]) <= 1.0 for v in votes.values()):
                    raise ValueError("Invalid configured council votes")
            if len(scores) > 0:
                council_score = float(scores[0])

            detailed_votes = {m: float(v[0]) for m, v in votes.items() if len(v) > 0}

            # Consensus Ratio string e.g. "2/4" using calibrated threshold per voter when available
            def _voter_threshold(m_name: str) -> float:
                m_obj = (getattr(council, "models", None) or {}).get(m_name)
                if isinstance(m_obj, dict):
                    val = m_obj.get("optimal_threshold") or m_obj.get("buyThreshold")
                    if isinstance(val, (int, float)) and 0.05 < float(val) < 0.95:
                        return float(val)
                elif m_obj is not None:
                    val = getattr(m_obj, "optimal_threshold", None)
                    if isinstance(val, (int, float)) and 0.05 < float(val) < 0.95:
                        return float(val)
                if isinstance(buy_threshold, (int, float)) and 0.05 < float(buy_threshold) < 0.95:
                    return float(buy_threshold)
                return 0.55

            passing_votes = sum(1 for m_name, v in detailed_votes.items() if v >= _voter_threshold(m_name))
            total_voters = len(detailed_votes)
            consensus_ratio = f"{passing_votes}/{total_voters}"

        if diagnostic is not None and medium_shadow.SECTION in diagnostic:
            medium_shadow.sample(diagnostic, "council", {"score":council_score if council else None, "votes":detailed_votes})
        # Fast path for raw probability export (e.g. update_ml_scores):
        # skip heavy news DB calls, dynamic risk/explanation scoring, and per-stock stdout logs.
        if return_raw_prob:
            if buy_threshold > 0.0:
                if validator is not None and validator_score is not None:
                    try:
                        if float(validator_score) < float(getattr(validator, "approval_threshold", 0.5)):
                            return None
                    except Exception:
                        pass
                distribution_gate = get_distribution_gate(candidate.iloc[-1])
                if distribution_gate["blocked"]:
                    return None
                news_sentiment = stock_ai._get_latest_news_sentiment(sym)
                if news_sentiment.get("negative_flag") == 1:
                    return None

            last_close = float(candidate.iloc[-1]["Close"])
            return {
                "date": str(candidate.index[-1].date()) if hasattr(candidate.index, 'date') else str(pd.to_datetime(candidate.index[-1]).date()),
                "symbol": sym,
                "exchange": ex,
                "name": name,
                "precision": float(precision),
                "last_close": last_close,
                **({"last_volume": float(candidate.iloc[-1]["Volume"])} if diagnostic is not None else {}),
                "signal": "BUY" if pred == 1 else "HOLD",
            }

        # Debug logging for BUY predictions or interesting scores (skip spam when threshold <= 0)
        if (buy_threshold > 0.0 or os.getenv("DEBUG_RAW_SCAN") == "1") and (pred == 1 or council_score > 0.4):
            debug_msg = f"DEBUG SCAN: {sym} | radar_prob={precision:.3f} | council={council_score:.2f} [{consensus_ratio}]"
            if pred == 1:
                debug_msg += " | [OK] RADAR BUY"
            if council_score >= 0.55:
                debug_msg += " | [OK] COUNCIL PASS"
            try:
                print(debug_msg)
                if detailed_votes:
                    print(f"   Votes: {detailed_votes}")
            except Exception:
                pass
        
        # Filter logic: Must pass Radar Buy (pred=1) or buy_threshold <= 0.0 for raw scanning
        if pred == 1 or buy_threshold <= 0.0:
            if validator is not None and validator_score is not None:
                try:
                    approval_threshold = float(getattr(validator, "approval_threshold", 0.5))
                    if float(validator_score) < approval_threshold and buy_threshold > 0.0:
                        if diagnostic is not None:
                            diagnostic.update(
                                rejection="validator",
                                reason_code="validator:score_below_threshold",
                                rejection_detail={
                                    "condition": "validator_score",
                                    "value": _diagnostic_number(validator_score),
                                    "threshold": _diagnostic_number(approval_threshold),
                                },
                            )
                        return None
                except Exception:
                    pass
            
            distribution_gate = get_distribution_gate(candidate.iloc[-1])
            if diagnostic is not None and medium_shadow.SECTION in diagnostic:
                medium_shadow.sample(diagnostic, "distribution", {k:distribution_gate.get(k) for k in
                    ("blocked","reason","mm_distribution","cmf_20","cmf_threshold")})
            if distribution_gate["blocked"] and buy_threshold > 0.0:
                if diagnostic is not None:
                    gate_reason = distribution_gate.get("reason") or "blocked"
                    diagnostic.update(
                        rejection="distribution",
                        reason_code=f"distribution:{gate_reason}",
                        rejection_detail={
                            "condition": gate_reason,
                            "mm_distribution": _diagnostic_number(
                                distribution_gate.get("mm_distribution")
                            ),
                            "cmf_20": _diagnostic_number(distribution_gate.get("cmf_20")),
                            "cmf_threshold": _diagnostic_number(
                                distribution_gate.get("cmf_threshold")
                            ),
                        },
                    )
                print(
                    f"[FILTER] Rejecting {sym} due to {distribution_gate['reason']} "
                    f"(MM_Distribution={distribution_gate['mm_distribution']:.0f}, "
                    f"CMF={distribution_gate['cmf_20']:.2f})"
                )
                return None

            news_sentiment = stock_ai._get_latest_news_sentiment(sym)
            if diagnostic is not None and medium_shadow.SECTION in diagnostic:
                medium_shadow.sample(diagnostic, "news", {k:news_sentiment.get(k) for k in
                    ("negative_flag","sentiment_score","news_count","date","updated_at")})
            if news_sentiment.get("negative_flag") == 1 and buy_threshold > 0.0:
                if diagnostic is not None:
                    diagnostic.update(
                        rejection="sentiment",
                        reason_code="sentiment:negative_flag",
                        rejection_detail=_news_sentiment_veto_detail(news_sentiment),
                    )
                print(
                    f"[SENTIMENT_VETO] Rejecting {sym} due to negative news "
                    f"sentiment ({news_sentiment.get('sentiment_score', 0.0)})"
                )
                return None

            # Proven OOS stock-quality gate for EGX live BUY setups (matches OOS simulation PF=1.79)
            if str(ex).upper() == "EGX" and buy_threshold > 0.0:
                last_r = candidate.iloc[-1]
                ema50_ratio = float(last_r.get("EMA_50_Ratio") or 0.0)
                sma50_ratio = float(last_r.get("SMA_50_Ratio") or 0.0)
                rsi_val = float(last_r["RSI"]) if diagnostic is not None else float(last_r.get("RSI") or 50.0)
                adx_val_gate = float(last_r.get("ADX_14") or 0.0)
                cmf_val = float(last_r.get("CMF_20") or 0.0)
                mm_dist = float(last_r.get("MM_Distribution") or 0.0)
                rvol_val = float(last_r.get("R_VOL") or 0.0)
                rel_str = float(last_r.get("feat_rel_strength") or 0.0)
                pos_52w = float(last_r.get("feat_52w_position")) if "feat_52w_position" in last_r and pd.notna(last_r.get("feat_52w_position")) else 0.5
                quality_failures = _stock_quality_failures(
                    ema50_ratio=ema50_ratio,
                    sma50_ratio=sma50_ratio,
                    rsi_val=rsi_val,
                    adx_val_gate=adx_val_gate,
                    pos_52w=pos_52w,
                    cmf_val=cmf_val,
                    mm_dist=mm_dist,
                    rvol_val=rvol_val,
                    rel_str=rel_str,
                )
                if diagnostic is not None and medium_shadow.SECTION in diagnostic:
                    medium_shadow.sample(diagnostic, "quality_gate_failures", quality_failures)
                if quality_failures:
                    if diagnostic is not None:
                        diagnostic.update(
                            rejection="stock_quality",
                            reason_code=(
                                "stock_quality:" + quality_failures[0]["condition"]
                            ),
                            rejection_detail={"failed_conditions": quality_failures},
                        )
                    print(
                        f"[QUALITY_GATE] Rejecting {sym}: EMA50_R={ema50_ratio:.3f}, SMA50_R={sma50_ratio:.3f}, "
                        f"RSI={rsi_val:.1f}, ADX={adx_val_gate:.1f}, CMF={cmf_val:.2f}, RVOL={rvol_val:.2f}, RS={rel_str:.3f}"
                    )
                    return None

            last_close = float(candidate.iloc[-1]["Close"])

            # ── Acceleration Score + Dynamic Risk ──
            accel_score = calculate_acceleration_score(candidate)
            
            # Extract ATR, ADX, R_VOL for dynamic risk fine-tuning
            atr_val = float(candidate.iloc[-1].get("ATR_14", 0)) if "ATR_14" in candidate.columns else 0
            adx_val = float(candidate.iloc[-1].get("ADX_14", 0)) if "ADX_14" in candidate.columns else 0
            r_vol_val = float(candidate.iloc[-1].get("R_VOL", 1.0)) if "R_VOL" in candidate.columns else 1.0
            
            dynamic_risk = calculate_dynamic_risk(
                score=accel_score,
                last_close=last_close,
                atr=atr_val,
                adx=adx_val,
                r_vol=r_vol_val,
            )
            tp = dynamic_risk["target_price"]
            sl = dynamic_risk["stop_loss"]
            
            # Convert numpy types to native Python types for JSON serialization
            features_list = candidate[available_predictors].iloc[0].tolist()
            # Ensure all values are JSON-serializable (not numpy types)
            features_list = [float(f) if hasattr(f, 'item') else f for f in features_list]
            
            # Calculate AI Scores (using new acceleration-based scoring)
            technical_score = accel_score  # Use acceleration score as technical score
            fundamental_score = _calculate_fundamental_score(candidate)
            sentiment_score = calculate_momentum_sentiment(candidate)
            if news_sentiment.get("news_count", 0) > 0:
                sentiment_score = stock_ai.rescale_news_sentiment(float(news_sentiment.get("sentiment_score", 0.0)))
            ai_score = _calculate_ai_score(float(precision), buy_threshold)
            
            price_dec = 3 if last_close < 2.0 else 2
            if diagnostic is not None and medium_shadow.SECTION in diagnostic:
                medium_shadow.sample(diagnostic, "risk", {"entry":last_close,
                    "target":round(tp, price_dec), "stop":round(sl, price_dec)})
            if diagnostic is not None:
                diagnostic.update(
                    rejection="none", reason_code="none", rejection_detail=None
                )
            return {
                "date": str(candidate.index[-1].date()) if hasattr(candidate.index, 'date') else str(pd.to_datetime(candidate.index[-1]).date()),
                "symbol": sym,
                "exchange": ex,
                "name": name,
                "precision": float(precision),
                "ai_score": ai_score,
                "last_close": last_close,
                "target_price": round(tp, price_dec),
                "stop_loss": round(sl, price_dec),
                "signal": "BUY",
                "top_reasons": get_top_reasons(model, available_predictors),
                "features": features_list,
                "feature_names": available_predictors,
                "technical_score": technical_score,
                "fundamental_score": fundamental_score,
                "sentiment_score": sentiment_score,
                "news_sentiment": news_sentiment,
                "acceleration_score": accel_score,
                "risk_profile": dynamic_risk.get("risk_profile", ""),
                "risk_profile_ar": dynamic_risk.get("risk_profile_ar", ""),
                "target_pct": dynamic_risk.get("target_pct", 0.0),
                "stop_loss_pct": dynamic_risk.get("stop_loss_pct", 0.0),
                "council_score": round(council_score * 100, 1),
                "consensus_ratio": consensus_ratio,
                "detailed_votes": detailed_votes,
                "validator_score": (round(float(validator_score) * 100, 1) if validator_score is not None else None),
                "distribution_gate": distribution_gate,
            }
        if diagnostic is not None:
            diagnostic.update(
                rejection="model_threshold",
                reason_code="model_threshold:probability_below_threshold",
                rejection_detail={
                    "condition": "probability",
                    "value": _diagnostic_number(prob),
                    "threshold": _diagnostic_number(buy_threshold),
                },
            )
        return None
    except Exception as e:
        if diagnostic is not None:
            diagnostic.update(status="model_error", reason=type(e).__name__)
        msg = str(e)
        if sym == "TMGH":
            print(f"DEBUG SCAN ERROR TMGH: {msg}")
        # Silently skip assets with categorical mismatch or known data-type issues
        if "categorical_feature do not match" in msg:
            return None

        # Log other exceptions for debugging (occasionally)
        import random
        if random.random() < 0.05:
            try:
                print(f"DEBUG SCAN ERROR: {sym} | {msg}")
            except Exception:
                pass
        return None


def _calculate_ai_score(prob: float, buy_threshold: float = 0.5) -> int:
    """Map model prediction probability to a simplified score from 1 to 10."""
    try:
        if prob >= buy_threshold:
            # Scale [buy_threshold, 1.0] -> [6, 10]
            denom = (1.0 - buy_threshold)
            if denom <= 0: denom = 0.01
            scaled = 6 + (prob - buy_threshold) / denom * 4
            return int(round(min(max(scaled, 6), 10)))
        else:
            # Scale [0.0, buy_threshold) -> [1, 5]
            denom = buy_threshold
            if denom <= 0: denom = 0.01
            scaled = 1 + (prob / denom) * 4
            return int(round(min(max(scaled, 1), 5)))
    except Exception:
        return 5


def _calculate_sentiment_score(row) -> int:
    """Calculate sentiment score using momentum-first philosophy.
    
    Delegates to the acceleration_score module for consistency.
    High RSI is rewarded (strong momentum), not penalized.
    """
    return calculate_momentum_sentiment(row)


def _calculate_technical_score(row) -> int:
    """Calculate technical score using Acceleration Score methodology.
    
    Delegates to the acceleration_score module for consistency.
    This uses momentum-first philosophy: high RSI = strong momentum (good),
    not overbought (bad). TYCN had RSI=96 and gained +72.8%.
    """
    return calculate_acceleration_score(row)


def _calculate_fundamental_score(row) -> int:
    """Calculate fundamental score (0-10) based on key fundamentals."""
    score = 0
    try:
        r = row.iloc[0] if hasattr(row, 'iloc') else row

        fund_fields = ["peRatio", "eps", "dividendYield", "marketCap", "fund_score", "fundamental_score"]
        has_any = False
        for f in fund_fields:
            if f in r:
                v = r.get(f)
                if v not in (None, "", 0, 0.0):
                    has_any = True
                    break
        if not has_any:
            if os.getenv("DEBUG_FUNDAMENTALS") == "1" and random.random() < 0.02:
                print("DEBUG FUND: no fundamentals in row -> score 0")
            return 0
        
        # PE Ratio (0-3 points): Lower is better
        pe = float(r.get("peRatio", 0)) if "peRatio" in r else 0
        if 0 < pe <= 15:
            score += 3
        elif 15 < pe <= 25:
            score += 2
        elif 25 < pe <= 40:
            score += 1
        
        # EPS (0-3 points): Positive earnings
        eps = float(r.get("eps", 0)) if "eps" in r else 0
        if eps > 1:
            score += 3
        elif eps > 0:
            score += 2
        elif eps > -0.5:
            score += 1
        
        # Dividend Yield (0-2 points)
        div_yield = float(r.get("dividendYield", 0)) if "dividendYield" in r else 0
        if div_yield > 3:
            score += 2
        elif div_yield > 1:
            score += 1
        
        # Market Cap (0-2 points): Larger = more stable
        mkt_cap = float(r.get("marketCap", 0)) if "marketCap" in r else 0
        if mkt_cap > 10_000_000_000:  # > 10B
            score += 2
        elif mkt_cap > 1_000_000_000:  # > 1B
            score += 1
            
    except Exception:
        pass
    
    return min(10, max(0, score))


@router.get("")
def fast_scan(
    country: str = "Egypt",
    limit: int = 200,
    min_precision: float = 0.5,
    model_name: str = "model_EGX.bin",
    from_date: str = None,
    to_date: str = None,
    target_pct: float = 2.0,
    stop_loss_pct: float = 1.0,
    look_forward_days: int = 20,
    buy_threshold: float = 0.60,
    council_model: Optional[str] = None,
    validator_model: Optional[str] = None,
    return_raw_prob: bool = False,
    bulk_cache_ttl_seconds: Optional[int] = None,
    allow_blocked_gate: bool = False,
    required_session: Optional[str] = None,
):
    start = time.time()
    # Score exports also need a verified session and full inventory, but never
    # inherit the publication buy gate or create a recommendation.
    strict_scan = bool(required_session and country == "Egypt")
    publication_scan = strict_scan and not return_raw_prob
    shadow_tape = medium_shadow.active_tape() if publication_scan else None
    if shadow_tape is not None:
        shadow_tape["scan_attempted"] = True
    if strict_scan:
        # Use the complete, date-verified daily universe for either audited path.
        # Keep all prices/model context causal even when replaying a past date.
        to_date = required_session
    # Calculate default from_date as 300 days ago for performance optimization
    if from_date is None:
        from_date = (datetime.date.today() - datetime.timedelta(days=300)).isoformat()
    
    inventory_meta = None
    try:
        if strict_scan:
            symbols_data, inventory_meta = _load_strict_egx_universe()
            inventory_problem, inventory_age = _inventory_freshness_problem(inventory_meta, required_session)
            inventory_meta = {**inventory_meta, "age_days": inventory_age}
            if inventory_problem:
                return {"results": [], "scanned_count": 0, "scan_health": {
                    "complete": False, "reason": inventory_problem,
                    "inventory": inventory_meta, "inventory_age_days": inventory_age}}
        else:
            symbols_data = load_symbols_for_country(country)
    except Exception as e:
        if strict_scan:
            return {"results": [], "scanned_count": 0, "scan_health": {
                "complete": False, "reason": "publication_inventory_unavailable"}}
        raise HTTPException(status_code=500, detail=f"Failed to load symbols: {e}")

    try:
        model, predictors, is_lgbm = _load_model(model_name, return_raw_prob=return_raw_prob)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to load model: {e}")

    # Warm bulk cache for all exchanges in this country
    exchanges = {_normalize_exchange(str(row.get("Exchange", ""))) for row in symbols_data if isinstance(row, dict)}
    bulk_map: Dict[str, Dict[str, Any]] = {}
    fundamentals_map_by_ex: Dict[str, Dict[str, Any]] = {}
    for ex in exchanges:
        if not ex:
            continue
        bulk_map[ex] = _get_exchange_bulk_data(
            ex,
            bypass_min_limit=True,
            cache_ttl_seconds=bulk_cache_ttl_seconds,
        )
        fundamentals_map_by_ex[ex] = _get_exchange_fundamentals_map(ex)

    if os.getenv("DEBUG_FUNDAMENTALS") == "1":
        for ex, fmap in fundamentals_map_by_ex.items():
            any_count = 0
            for _, v in (fmap or {}).items():
                if any(vv not in (None, "", 0, 0.0) for vv in (v or {}).values()):
                    any_count += 1
            print(f"DEBUG FUND: exchange={ex} fundamentals={len(fmap or {})} with_any={any_count}")

    model_entry = _load_model(model_name, return_raw_prob=return_raw_prob)
    if not model_entry:
        raise HTTPException(status_code=400, detail=f"Model '{model_name}' not loaded")
    model, predictors, _ = model_entry
    if not predictors:
        raise HTTPException(status_code=400, detail="Model predictors not found")

    market_gate = ({"blocked": False, "reason": "score export is not a buy decision"}
                   if strict_scan and return_raw_prob else
                   should_reject_new_buys() if country == "Egypt" else
                   {"blocked": False, "reason": "market gate not applicable"})
    if market_gate.get("blocked") and not return_raw_prob and not allow_blocked_gate:
        duration = time.time() - start
        print(f"[MARKET_GATE] Fast scan blocked: {market_gate.get('reason')}")
        return {
            "results": [],
            "scanned_count": 0,
            "duration_seconds": round(duration, 2),
            "model": model_name,
            "limit": limit,
            "min_precision": min_precision,
            "market_gate": market_gate,
        }
    if market_gate.get("blocked") and allow_blocked_gate:
        print(f"[MARKET_GATE] Fast scan running in shadow/audit mode (gate blocked: {market_gate.get('reason')})")

    # Prepare Market Context (EGX30 index)
    market_df = None
    if strict_scan:
        from api.market_status_gate import publication_market_gate_problem
        gate_problem = publication_market_gate_problem(market_gate, required_session) if publication_scan else None
        if gate_problem:
            return {"results": [], "scanned_count": 0, "scan_health": {
                "complete": False, "reason": gate_problem}, "market_gate": market_gate}
        # Do not prefer a static JSON over a date-verified current index.
        try:
            stock_ai._init_supabase()
            rows = (stock_ai.supabase.table("stock_prices").select("date,close")
                    .eq("symbol", "EGX30").eq("exchange", "INDX")
                    .lte("date", required_session).order("date", desc=True).limit(600).execute()).data or []
            index = pd.DataFrame(rows)
            if not index.empty:
                index["date"] = pd.to_datetime(index["date"], errors="coerce")
                index["close"] = pd.to_numeric(index["close"], errors="coerce")
                index = index.set_index("date").sort_index()
                from api.egx_trading_calendar import is_egx_session
                prior_session = datetime.date.fromisoformat(required_session) - datetime.timedelta(days=1)
                for _ in range(14):
                    if is_egx_session(prior_session):
                        break
                    prior_session -= datetime.timedelta(days=1)
                else:
                    raise ValueError("Previous EGX session unavailable")
                if (index.index.is_unique and not index.index.hasnans and len(index) >= 200
                        and index["close"].notna().all() and (index["close"] > 0).all()
                        and str(index.index[-1].date()) == required_session
                        and index.index[-2].date() == prior_session):
                    market_df = index
        except Exception as exc:
            print(f"[PUBLICATION_SCAN] index unavailable: {type(exc).__name__}")
        if market_df is None:
            return {"results": [], "scanned_count": 0, "scan_health": {
                "complete": False, "reason": "model_index_unavailable"}, "market_gate": market_gate}
    if country == "Egypt" and not strict_scan:
        import json
        try:
            base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            index_path = os.path.join(base_dir, "symbols_data", "EGX30-INDEX.json")
            if os.path.exists(index_path):
                with open(index_path, "r") as f:
                    idx_data = json.load(f)
                market_df = pd.DataFrame(idx_data)
                market_df['date'] = pd.to_datetime(market_df['date'])
                market_df.set_index('date', inplace=True)
                print("DEBUG SCAN: Market context (EGX30) loaded from JSON.")
        except Exception as e:
            print(f"DEBUG SCAN: Failed to load market context from JSON: {e}")
            
        if market_df is None or market_df.empty:
            try:
                from api.stock_ai import _init_supabase, supabase
                _init_supabase()
                if supabase:
                    print("DEBUG SCAN: Loading EGX30 index from Supabase...")
                    offset = 0
                    # This is the index query's page size, not the user's
                    # symbol limit. Do not expand bounded inference requests.
                    index_page_size = 1000
                    all_data = []
                    while True:
                        idx_res = (
                            supabase.table("stock_prices")
                            .select("date, close")
                            .eq("symbol", "EGX30")
                            .eq("exchange", "INDX")
                            .order("date", desc=False)
                            .range(offset, offset + index_page_size - 1)
                            .execute()
                        )
                        if not idx_res.data:
                            break
                        all_data.extend(idx_res.data)
                        if len(idx_res.data) < index_page_size:
                            break
                        offset += index_page_size
                    
                    if all_data:
                        market_df = pd.DataFrame(all_data)
                        market_df["date"] = pd.to_datetime(market_df["date"])
                        market_df = market_df.set_index("date").sort_index()
                        
                        if to_date:
                            try:
                                target_dt = pd.to_datetime(to_date)
                                market_df = market_df[market_df.index <= target_dt]
                            except Exception:
                                pass
                                
                        print(f"DEBUG SCAN: Loaded {len(market_df)} EGX30 index rows from Supabase.")
            except Exception as db_err:
                print(f"DEBUG SCAN: Failed to load market context from Supabase: {db_err}")

    # Resolve dynamic threshold based on market regime (Bull/Bear)
    regime_thresholds = getattr(model, "optimal_threshold_by_regime", None)
    if regime_thresholds and isinstance(regime_thresholds, dict) and country == "Egypt":
        active_regime = "bull"  # Default
        if market_df is not None and not market_df.empty:
            try:
                mkt_df_sorted = market_df.sort_index()
                close_col = "close" if "close" in mkt_df_sorted.columns else ("Close" if "Close" in mkt_df_sorted.columns else None)
                if close_col and len(mkt_df_sorted) >= 50:
                    latest_close = float(mkt_df_sorted[close_col].iloc[-1])
                    latest_sma50 = float(mkt_df_sorted[close_col].rolling(50).mean().iloc[-1])
                    if latest_close < latest_sma50:
                        active_regime = "bear"
                    print(f"DEBUG SCAN: Market Regime determined as {active_regime.upper()} (Close={latest_close:.2f}, SMA50={latest_sma50:.2f})")
            except Exception as e:
                print(f"WARNING SCAN: Failed to determine active market regime: {e}")
        
        calibrated_threshold = regime_thresholds.get(active_regime)
        if calibrated_threshold and buy_threshold > 0.0 and not return_raw_prob:
            print(f"DEBUG SCAN: Dynamically overriding buy_threshold with model's calibrated {active_regime.upper()} threshold: {calibrated_threshold}")
            buy_threshold = calibrated_threshold
    elif not return_raw_prob and buy_threshold > 0.0 and getattr(model, "feature_preset", None) == "stationary":
        cal_th = getattr(model, "optimal_threshold", None)
        if isinstance(cal_th, (int, float)) and 0.05 < float(cal_th) < 0.95:
            buy_threshold = float(cal_th)
            print(f"DEBUG SCAN: Using calibrated stationary optimal_threshold={buy_threshold:.4f} for {model_name}")

    # Initialize Council if requested
    council = None
    if council_model and council_model.lower() not in ["none", "null", ""]:
        print(f"DEBUG SCAN: Initializing Council with {council_model}")
        try:
            # Load council model
            council_entry = _load_model(council_model)
            if council_entry:
                c_model, _, _ = council_entry
                # Build council dictionary using actual file names
                # AI Model (e.g. KING 👑.pkl) + Council Model (e.g. The_Council_Validator.pkl)
                # No more static names like 'collector' or 'king'
                council_models = {
                    model_name: model,
                    council_model: c_model
                }
                council = TheCouncil(models_dict=council_models)
        except Exception as e:
            print(f"DEBUG SCAN: Failed to init council: {e}")

    # Optional Council Validator (gates Radar BUYs)
    validator: Optional[CouncilValidator] = None
    if validator_model and validator_model.lower() not in ["none", "null", ""]:
        try:
            models_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "models"))
            # Security: resolve validator name inside models_dir only
            v_path = safe_model_path(str(validator_model), models_dir)
            safe_name = os.path.basename(v_path)
            validator = load_council_validator_from_path(v_path)
            if validator is not None:
                print(f"DEBUG SCAN: Loaded validator: {safe_name}")
            else:
                print(f"DEBUG SCAN: Validator not loaded: {safe_name}")
        except Exception as e:
            print(f"DEBUG SCAN: Failed to load validator: {e}")

    if strict_scan and ((council_model and council is None) or (validator_model and validator is None)):
        return {"results": [], "scanned_count": 0, "scan_health": {
            "complete": False, "reason": "configured_model_unavailable"}, "market_gate": market_gate}

    # Prepare symbols to process
    symbols_to_process = []
    diagnostics = {}
    seen = set()
    inventory_count = 0
    for row in symbols_data:
        if not strict_scan and len(symbols_to_process) >= limit:
            break
        if not isinstance(row, dict):
            continue
        sym = str(row.get("Code", row.get("Symbol", ""))).upper()
        ex = _normalize_exchange(str(row.get("Exchange", "")))
        name = str(row.get("Name", sym))
        if not sym or not ex:
            continue
        if strict_scan:
            if ex != "EGX" or (sym, ex) in seen:
                continue
            seen.add((sym, ex))
            inventory_count += 1
            fund = fundamentals_map_by_ex.get(ex.upper(), {}).get(sym, {})
            if _explicit_listing_inactive(row, fund):
                diagnostics[sym] = {"status": "listing_inactive"}
                continue

        df_map = bulk_map.get(ex.upper(), {})
        df = df_map.get(sym)
        if df is None or df.empty:
            if strict_scan:
                diagnostics[sym] = {"status": "missing_history"}
            continue

        if to_date:
            try:
                target_dt = pd.to_datetime(to_date)
                if 'date' in df.columns:
                    df = df[df['date'] <= to_date]
                else:
                    df = df[df.index <= target_dt]
            except Exception:
                if strict_scan:
                    diagnostics[sym] = {"status": "invalid_history"}
                    continue
                
        if df.empty:
            if strict_scan:
                diagnostics[sym] = {"status": "missing_history"}
            continue
        if strict_scan:
            dates = pd.to_datetime(df.index, errors="coerce")
            if dates.hasnans or not dates.is_unique or not dates.is_monotonic_increasing:
                diagnostics[sym] = {"status": "invalid_history"}
                continue
            if str(dates[-1].date()) != required_session:
                recently_active, activity_reason = _is_stock_active(df, max_stale_days=30, current_date=required_session)
                # A 30-day stale history can itself be a feed outage. Only
                # actual observed zero-volume bars establish inactivity.
                raw_volume = df.tail(5).get("Volume", df.tail(5).get("volume"))
                volume = pd.to_numeric(raw_volume, errors="coerce") if raw_volume is not None else None
                confirmed_inactive = (activity_reason == "Zero trading volume in last 5 days"
                                      and volume is not None and len(volume) == 5
                                      and volume.notna().all() and (volume == 0).all())
                diagnostics[sym] = {"status": "stale_history",
                                    "recently_active": bool(recently_active or not confirmed_inactive),
                                    "confirmed_inactive": bool(confirmed_inactive)}
                continue
            try:
                last = df.iloc[-1]
                o, h, l, c, v = (float(last[k]) for k in ("Open", "High", "Low", "Close", "Volume"))
                if not all(np.isfinite(x) for x in (o, h, l, c, v)) or not 0 < l <= min(o, c) <= max(o, c) <= h or v < 0:
                    raise ValueError("Invalid closing candle")
            except (KeyError, TypeError, ValueError, OverflowError):
                diagnostics[sym] = {"status": "invalid_history", "reason": "invalid_closing_candle"}
                continue
            diagnostics[sym] = {"status": "pending"}
            if shadow_tape is not None:
                diagnostics[sym][medium_shadow.SECTION] = {}

        symbols_to_process.append((sym, ex, name, df))

    scanned = len(symbols_to_process)
    results: List[FastScanResult] = []

    # Precalculate sector returns if any model expects sector relative strength
    uses_sector_rel = "feat_sector_rel_strength" in predictors
    sector_returns_df = pd.DataFrame()
    if uses_sector_rel:
        try:
            print("Calculating sector average returns for fast scan...")
            all_list = []
            for sym, ex, name, df in symbols_to_process:
                fmap = fundamentals_map_by_ex.get(ex.upper(), {})
                fund = fmap.get(sym.upper()) or fmap.get(sym) or {}
                sector = fund.get("sector", "Unknown") or "Unknown"
                
                temp = df.copy()
                temp["symbol"] = sym
                temp["sector"] = sector
                all_list.append(temp)
            if all_list:
                df_all_scan = pd.concat(all_list)
                df_all_scan = df_all_scan.reset_index()
                date_col = "date" if "date" in df_all_scan.columns else "timestamp" if "timestamp" in df_all_scan.columns else "index"
                if date_col in df_all_scan.columns:
                    df_all_scan["date_only"] = pd.to_datetime(df_all_scan[date_col]).dt.date
                    df_all_scan = df_all_scan.sort_values(["symbol", "date_only"])
                    df_all_scan["daily_return"] = df_all_scan.groupby("symbol")["Close"].pct_change().fillna(0.0)
                    sector_returns_df = df_all_scan.groupby(["date_only", "sector"], observed=False)["daily_return"].mean().reset_index()
                    print(f"Calculated sector average returns for {len(sector_returns_df)} date-sector combinations in fast scan.")
        except Exception as e:
            print(f"Warning: Failed to calculate sector returns in fast scan: {e}")

    # Process symbols in parallel using ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = {
            executor.submit(
                _process_symbol, sym, ex, name, df, model, predictors, min_precision,
                target_pct, stop_loss_pct, look_forward_days, buy_threshold, 
                fundamentals_map_by_ex.get(ex.upper()), council, market_df, validator,
                sector_returns_df, to_date, return_raw_prob,
                diagnostics[sym] if strict_scan else None,
            ): sym
            for sym, ex, name, df in symbols_to_process
        }
        
        for future in as_completed(futures):
            result = future.result()
            if result:
                results.append(result)

    results.sort(key=lambda x: x.get("precision", 0), reverse=True)
    duration = time.time() - start
    health = None
    if strict_scan:
        from collections import Counter
        counts = dict(Counter(row["status"] for row in diagnostics.values()))
        pred_count = counts.get("evaluated", 0)
        filtered_count = counts.get("filtered", 0)
        errors = counts.get("model_error", 0) + counts.get("invalid_history", 0) + counts.get("pending", 0)
        from api.price_sync_policy import bounded_setting
        # Use the existing daily price-coverage policy, not an entry filter.
        recently_active_missing = sum(bool(row.get("recently_active"))
                                      for row in diagnostics.values())
        unknown_missing = counts.get("missing_history", 0)
        # Missing listing history is unknown, not a proven inactive listing.
        expected_active = scanned + recently_active_missing + unknown_missing + counts.get("invalid_history", 0)
        coverage = scanned / expected_active if expected_active else 0.0
        # A stock-local critical-feature defect is not an inference error.
        # It consumes decision coverage, but must not veto other verified BUYs
        # when the existing market coverage requirement remains satisfied.
        invalid_quality = counts.get("invalid_quality_data", 0)
        stale_feature = counts.get("stale_feature_data", 0)
        decision_coverage = ((scanned - invalid_quality - stale_feature) / expected_active if expected_active else 0.0)
        min_cov = bounded_setting("PRICE_SYNC_MIN_COVERAGE", 0.8, 0.05, 1.0)
        rejects = dict(Counter(row.get("rejection", "unknown") for row in diagnostics.values()
                               if row["status"] in {"filtered", "evaluated","invalid_quality_data","stale_feature_data"}))
        # A fully evaluated liquidity-only day is a real hold, unlike missing
        # model output or missing/unusable features.
        liquidity_only = bool(scanned and rejects.get("liquidity", 0) == scanned)
        # An audited raw export needs actual probabilities, not publication
        # liquidity vetoes counted as completed decisions.
        score_coverage = pred_count / expected_active if expected_active else 0.0
        complete = bool(scanned and (pred_count or liquidity_only) and not errors
                        and coverage >= min_cov and decision_coverage >= min_cov
                        and (not return_raw_prob or score_coverage >= min_cov))
        health = {
            "complete": complete,
            "reason": "model_or_history_error" if errors else (
                "price_coverage_incomplete" if coverage < min_cov else (
                    "decision_feature_coverage_incomplete" if decision_coverage < min_cov else (
                    "no_model_evaluation" if not (pred_count or liquidity_only) else (
                        "score_coverage_incomplete" if return_raw_prob and score_coverage < min_cov else None)))),
            "current_active_coverage": round(coverage, 4),
            "decision_input_coverage": round(decision_coverage,4),
            **({"score_coverage": round(score_coverage, 4)} if return_raw_prob else {}),
            "invalid_quality_data_count":invalid_quality,
            "stale_feature_data_count":stale_feature,
            "recently_active_missing": recently_active_missing,
            "unknown_missing_history": unknown_missing,
            "expected_active": expected_active,
            "confirmed_inactive_listing": counts.get("listing_inactive", 0),
            "inventory": inventory_meta,
            "rejection_counts": rejects,
            "liquidity_only": liquidity_only,
            "inventory_count": inventory_count, "scanned": scanned,
            "model_evaluated": pred_count, "filtered_before_model": filtered_count,
            "status_counts": counts,
            "top_model_scores": _top_model_scores(diagnostics),
            "invalid_quality_data_sample": [
                {"symbol":sym,"reason":row.get("reason"),"rejection_detail":row.get("rejection_detail")}
                for sym,row in diagnostics.items() if row["status"] == "invalid_quality_data"
            ][:20],
            "stale_feature_data_sample": [
                {"symbol":sym,"reason":row.get("reason")}
                for sym,row in diagnostics.items() if row["status"] == "stale_feature_data"
            ][:20],
            "error_sample": [{"symbol": sym, **{k:v for k,v in row.items() if k != medium_shadow.SECTION}} for sym, row in diagnostics.items()
                             if row["status"] in {"model_error", "invalid_history", "pending"}][:20],
        }
        if shadow_tape is not None:
            # Hashes are observations of disk files, not proof of a cached artifact.
            try:
                identity = {}
                models_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "models"))
                for name in (model_name, council_model, validator_model):
                    if name:
                        try:
                            identity[name] = medium_shadow.artifact_disk_fingerprint(safe_model_path(name, models_dir))
                        except Exception:
                            identity[name] = None
                medium_shadow.collect_scan(shadow_tape, diagnostics, health, {
                    "session":required_session, "effective_buy_threshold":buy_threshold,
                    "min_precision":min_precision, "model_name":model_name,
                    "council_model":council_model,"validator_model":validator_model,
                    "observed_disk_artifact_sha256":identity,
                    "observed_scan_source_sha256":medium_shadow.artifact_disk_fingerprint(__file__),
                    "market_gate":market_gate.get("market_context"),
                })
            except Exception:
                shadow_tape["capture_error"] = True
    return {
        "results": results,
        "scanned_count": scanned,
        "duration_seconds": round(duration, 2),
        "model": model_name,
        "limit": limit,
        "min_precision": min_precision,
        "market_gate": market_gate,
        **({"scan_health": health} if strict_scan else {}),
    }


@router.get("/evaluate/{batch_id}")
def evaluate_scan(batch_id: str):
    """
    Refresh performance for a specific scan by iterating through historical price data
    from the 'to_date' (Scan Reference Date) until now.
    Checks for Target Price or Stop Loss hits chronologically.
    """
    stock_ai._init_supabase()
    sb = stock_ai.supabase
    if not sb:
        raise HTTPException(status_code=500, detail="Supabase not initialized")

    try:
        # 1. Fetch results for this batch
        res = sb.table("scan_results").select("*").eq("batch_id", batch_id).execute()
        results = res.data
        if not results:
            return {"count": 0, "message": "No results found for this batch"}

        updated_count = 0
        for r in results:
            # Public recommendations are settled by the scheduled daily job.
            # Browsing scan history must not close one or emit Telegram events.
            if r.get("is_public") and r.get("exchange") == "EGX":
                continue
            # Skip results already closed. Re-evaluating a win/loss row would
            # re-stamp updated_at (pulling it back into the 7-day weekly report)
            # and re-emit a duplicate Telegram exit notification.
            if r.get("status") in ("win", "loss"):
                continue

            symbol = r["symbol"]
            exchange = r.get("exchange", "EGX")
            entry_price = float(r["entry_price"]) if r.get("entry_price") else float(r["last_close"])
            target_price = float(r["target_price"]) if r.get("target_price") else None
            stop_loss = float(r["stop_loss"]) if r.get("stop_loss") else None
            start_date = r.get("to_date") # Evaluation starts from the Scan Reference Date
            
            if not start_date:
                # Fallback to created_at if to_date is missing
                start_date = r["created_at"].split("T")[0]

            # 2. Fetch all historical prices for this symbol from start_date to now
            # Ordered by date ASCENDING for chronological check
            p_res = sb.table("stock_prices")\
                .select("date,high,low,close")\
                .eq("symbol", symbol)\
                .eq("exchange", exchange)\
                .gte("date", start_date)\
                .order("date", desc=False)\
                .execute()
            
            prices = p_res.data
            if not prices:
                continue

            status = "open"
            exit_price = None
            pl_pct = 0.0
            found_event = False

            # 3. Iterate day by day
            eps = 0.00001
            current_stop = float(stop_loss) if stop_loss else None
            for p in prices:
                hi = float(p["high"]) if p.get("high") else float(p["close"])
                lo = float(p["low"]) if p.get("low") else float(p["close"])
                dt = p["date"]

                # Check Stop Loss Hit (Loss) - Prioritize loss on same-day hits for conservative evaluation
                if current_stop is not None and lo <= (current_stop + eps):
                    exit_price = current_stop
                    pl_pct = ((current_stop - entry_price) / entry_price) * 100
                    status = "win" if pl_pct >= 0 else "loss"
                    found_event = True
                    break

                # Check Target Hit (Win)
                if target_price and hi >= (target_price - eps):
                    status = "win"
                    exit_price = target_price
                    pl_pct = ((target_price - entry_price) / entry_price) * 100
                    found_event = True
                    break

                # Trailing Stop (effective next bar; avoids ambiguous intraday ordering)
                if current_stop is not None:
                    be_price = float(entry_price)
                    lock_price = float(entry_price * 1.05)
                    if hi >= float(entry_price * 1.08) and current_stop < lock_price:
                        current_stop = lock_price
                    elif hi >= float(entry_price * 1.05) and current_stop < be_price:
                        current_stop = be_price

            # 4. If neither hit, calculate current P/L based on latest close
            if not found_event and prices:
                latest = prices[-1]
                current_price = float(latest["close"])
                status = "open"
                exit_price = current_price
                pl_pct = ((current_price - entry_price) / entry_price) * 100

            # 5. Update Supabase — only close a row that is still open so two
            # concurrent evaluations cannot both emit an exit event.
            close_res = (
                sb.table("scan_results").update({
                    "exit_price": exit_price,
                    "profit_loss_pct": round(pl_pct, 4),
                    "status": status,
                    "updated_at": datetime.datetime.utcnow().isoformat()
                })
                .eq("id", r["id"])
                .eq("status", "open")
                .execute()
            )
            if not getattr(close_res, "data", None):
                print(f"[EVALUATE] {symbol}: status changed concurrently; skipping exit event.")
                continue
            updated_count += 1

            # Keep Telegram in lockstep with website-initiated evaluations.
            # Previously this endpoint closed scan_results silently, so the site
            # showed a closed trade while Telegram never emitted an exit event.
            if status in ("win", "loss"):
                try:
                    from api.recommendation_events import record_event, update_telegram_delivery, claim_event_delivery, event_values
                    from api.daily_bot_run import _send_telegram_exit, _telegram_recommendation_writes_enabled

                    event_rec = record_event(
                        sb,
                        r["id"],
                        "recommendation_closed",
                        old_values=event_values({**r, "status": "open"}),
                        new_values={
                            "status": status,
                            "exit_price": exit_price,
                            "profit_loss_pct": round(pl_pct, 4),
                        },
                        price_at_event=exit_price,
                        source="scan_evaluate_endpoint",
                    )
                    if event_rec and event_rec.get("id") and _telegram_recommendation_writes_enabled():
                        claim_token = claim_event_delivery(sb, event_rec["id"])
                        if claim_token:
                            delivered = _send_telegram_exit(
                                symbol,
                                exchange,
                                entry_price,
                                exit_price,
                                pl_pct,
                                status,
                                created_at=str(r.get("created_at") or "")[:10],
                                event_id=event_rec["id"],
                                claim_token=claim_token,
                                event_client=sb,
                            )
                            update_telegram_delivery(sb, event_rec["id"], success=delivered, claim_token=claim_token)
                except Exception as event_err:
                    print(f"Evaluation Telegram sync failed for {symbol}: {event_err}")

        return {"count": updated_count, "message": f"Successfully evaluated {updated_count} results chronologically."}
    except Exception as e:
        print(f"Error evaluating scan performance: {e}")
        raise HTTPException(status_code=500, detail=str(e))
