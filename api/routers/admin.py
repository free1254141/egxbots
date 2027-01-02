import json
import os
import threading
import time
import uuid
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Tuple
from zoneinfo import ZoneInfo

import joblib
import numpy as np
import pandas as pd
import requests
from dotenv import load_dotenv
from eodhd import APIClient
from api.eodhd_policy import allow_eodhd_market_data, is_egx_instrument, egx_ticker
from api.egx_index_identity import resolve_egx_benchmark, tradingview_index_rows
from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel

from api import stock_ai
from api.stock_ai import (
    _finite_float,
    _init_supabase,
    _supabase_read_with_retry,
    _supabase_upsert_with_retry,
    add_technical_indicators,
    get_company_fundamentals,
    get_stock_data,
    get_stock_data_eodhd,
    get_supabase_inventory,
    update_stock_data,
    upsert_technical_indicators,
    check_local_cache,
    get_cached_tickers,
    get_supabase_symbols,
)
from api.smart_sync import get_smart_sync
from api.intraday_downloader import _fetch_egx_symbols
from api.web_origin import get_web_origin

try:
    from api.adaptive_learning import ActiveLearner, ManualRetrainer
    from api.adaptive_learning import update_actuals as update_actuals_logic
except ImportError:
    pass


def _verify_admin_key(
    x_admin_key: Optional[str] = Header(default=None),
    authorization: Optional[str] = Header(default=None)
):
    """
    Enforce security on admin endpoints.
    Allows access if:
      1. x-admin-key matches ADMIN_SECRET_KEY (if ADMIN_SECRET_KEY is configured).
      2. OR authorization header contains a valid Supabase JWT for an admin user.
    """
    # 1. Check x-admin-key header
    import hmac
    secret = os.getenv("ADMIN_SECRET_KEY", "").strip()
    if secret and x_admin_key and hmac.compare_digest(x_admin_key.strip(), secret):
        return

    cron_secret = os.getenv("CRON_SECRET", "").strip()
    if cron_secret and authorization and hmac.compare_digest(authorization.strip(), f"Bearer {cron_secret}"):
        return

    # 2. Check Supabase Authorization token
    if authorization and authorization.startswith("Bearer "):
        token = authorization.split(" ")[1]
        try:
            _init_supabase()
            if stock_ai.supabase:
                user_res = stock_ai.supabase.auth.get_user(token)
                if user_res and user_res.user:
                    user = user_res.user
                    role = user.app_metadata.get("role") if user.app_metadata else None
                    email = user.email
                    if role == "admin" or email == "weeeessd57@gmail.com":
                        return
        except Exception as e:
            print(f"[ADMIN_AUTH] Supabase token auth failed: {e}")

    # Neither is valid: raise 403 Forbidden
    raise HTTPException(status_code=403, detail="Forbidden: invalid admin credentials")


router = APIRouter(
    prefix="/admin",
    tags=["admin"],
    dependencies=[Depends(_verify_admin_key)],
)


from api.manual_medium_admin import bind_manual_medium_admin
bind_manual_medium_admin(router)

from api.admin_telegram_message import bind_admin_telegram_message
bind_admin_telegram_message(router)


def _chunks(items: list, size: int):
    """Yield successive n-sized chunks from items."""
    for i in range(0, len(items), size):
        yield items[i : i + size]


class UpdateRequest(BaseModel):
    symbols: List[str]
    country: Optional[str] = None
    updatePrices: bool = True
    updateFundamentals: bool = False
    maxPriceDays: int = 365
    timeframe: Optional[str] = "1d"


class SyncRequest(BaseModel):
    exchange: Optional[str] = None
    force: bool = False


class SmartSyncRequest(BaseModel):
    exchange: str
    days: int = 365
    updatePrices: bool = True
    updateFunds: bool = False
    unified: bool = False


class ScheduleDispatchRequest(BaseModel):
    workflow: str
    when: str
    exchange: Optional[str] = None
    days: Optional[int] = None
    updatePrices: Optional[bool] = None
    updateFunds: Optional[bool] = None
    unified: Optional[bool] = None


class LogoDownloadRequest(BaseModel):
    exchange: Optional[str] = None
    country: Optional[str] = None


class CronTriggerRequest(BaseModel):
    action: str
    secret: str
    exchange: Optional[str] = None


class RecommendationReconcileRequest(BaseModel):
    bot_id: str
    state_id: int
    recommendation_id: str


class ScheduleRequest(BaseModel):
    cron: str
    startTime: str = "22:30"
    endTime: str = "04:00"


# Valid sources
PRICE_SOURCES = ["eodhd", "tradingview", "cache"]
FUND_SOURCES = ["auto", "mubasher", "tradingview", "eodhd"]

CONFIG_FILE = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "admin_config.json")
)
ENV_ROOT_FILE = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", ".env")
)

# Uses centralized stock_ai._init_supabase()

LOCAL_TRAINING_STATE = {
    "running": False,
    "exchange": None,
    "started_at": None,
    "completed_at": None,
    "error": None,
    "last_message": None,
    "phase": None,
    "stats": {},
    "version": 0,
    "last_update": None,
}
_local_training_lock = threading.RLock()

LIVE_BOT_ONCE_STATE: Dict[str, Any] = {
    "running": False,
    "job_id": None,
    "started_at": None,
    "completed_at": None,
    "error": None,
    "last_message": "Idle",
    "phase": "idle",
    "stats": {},
    "report_path": None,
    "markdown": None,
    "version": 0,
    "last_update": None,
}
_live_bot_once_lock = threading.RLock()

# ----------------------
# PPO State Tracking
# ----------------------


def get_local_model_filenames() -> List[str]:
    base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    models_dir = os.path.join(base_dir, "models")
    if not os.path.exists(models_dir):
        return []
    models = [f for f in os.listdir(models_dir) if f.endswith(".pkl")]
    models.append("THE_COUNCIL")
    return models


@router.get("/download-model/{filename}")
def download_local_model(filename: str):
    """
    Download a local model .pkl file from the api/models directory.
    Useful for retrieving models trained inside the Hugging Face container.
    """
    # Sanitize and validate filename
    if not filename.endswith(".pkl"):
        raise HTTPException(status_code=400, detail="Only .pkl files can be downloaded")

    # Prevent path traversal
    filename = os.path.basename(filename)

    base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    models_dir = os.path.join(base_dir, "models")
    file_path = os.path.join(models_dir, filename)

    if not os.path.exists(file_path):
        # List available models to help the user if they got the name wrong
        avail = [f for f in os.listdir(models_dir) if f.endswith(".pkl")]
        raise HTTPException(
            status_code=404,
            detail=f"Model file '{filename}' not found. Available: {avail}",
        )

    return FileResponse(
        path=file_path, filename=filename, media_type="application/octet-stream"
    )


@router.get("/db-inventory")
def get_db_inventory_endpoint():
    print("DEBUG: Fetching DB inventory...", flush=True)
    start = time.time()
    res = get_supabase_inventory()
    print(f"DEBUG: DB inventory fetched in {time.time() - start:.3f}s", flush=True)
    return res


@router.get("/plans")
def get_plans():
    # Return Free and Pro plans directly to ensure beautiful presentation and remove Enterprise plan
    return [
        {
            "name": "Free",
            "price": 0,
            "period": "forever",
            "desc": "الخطة المجانية للمبتدئين",
            "features": [
                "Max 2 active bot subscriptions (2 بوت تداول كحد أقصى)",
                "Limited technical scanning (ماسح فني محدود)",
                "Basic strategy simulation (محاكاة أساسية للمؤشرات)",
                "No instant Telegram alerts (لا توجد تنبيهات فورية)",
            ],
            "featured": False,
            "button_text": "Current Plan",
        },
        {
            "name": "Pro",
            "price": 29,
            "period": "month",
            "desc": "الخطة الاحترافية للمستثمرين والشركات",
            "features": [
                "Unlimited active bot subscriptions (اشتراك في بوتات غير محدودة)",
                "Instant Telegram Buy Signals (إشارات شراء فورية على تليجرام)",
                "24/7 AI Quant Trading Bots (تشغيل بوتات التداول على مدار الساعة)",
                "Full Strategy Simulator & Backtesting (محاكاة كاملة للأداء التاريخي)",
                "Technical Scanner & Alerting (الماسح الفني المتقدم والتنبيهات)",
            ],
            "featured": True,
            "button_text": "Go Pro",
        },
    ]


def _reload_env() -> None:
    load_dotenv(ENV_ROOT_FILE, override=True)


def _load_config():
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r") as f:
                cfg = json.load(f)
                if not isinstance(cfg, dict):
                    cfg = {}
                price_source = cfg.get("priceSource") or cfg.get("source") or "eodhd"
                fund_source = cfg.get("fundSource") or "auto"
                max_workers = cfg.get("maxWorkers")
                if not isinstance(max_workers, int) or max_workers <= 0:
                    max_workers = 8
                return {
                    "source": price_source,
                    "priceSource": price_source,
                    "fundSource": fund_source,
                    "maxWorkers": max_workers,
                    "enabledModels": cfg.get("enabledModels") or [],
                    "modelAliases": cfg.get("modelAliases") or {},
                    "scanDays": cfg.get("scanDays") or 450,
                }
        except Exception:
            pass
    return {
        "source": "eodhd",
        "priceSource": "eodhd",
        "fundSource": "auto",
        "maxWorkers": 8,
        "enabledModels": [],
        "modelAliases": {},
        "scanDays": 450,
    }


def _save_config(cfg):
    with open(CONFIG_FILE, "w") as f:
        json.dump(cfg, f)


@router.get("/config")
def get_config():
    return _load_config()


class ConfigUpdate(BaseModel):
    priceSource: Optional[str] = None
    fundSource: Optional[str] = None
    maxWorkers: Optional[int] = None
    enabledModels: Optional[List[str]] = None
    modelAliases: Optional[dict] = None
    scanDays: Optional[int] = None


@router.post("/config")
def set_config(cfg: ConfigUpdate):
    current = _load_config()
    if cfg.priceSource is not None:
        current["priceSource"] = cfg.priceSource
        current["source"] = cfg.priceSource
    if cfg.fundSource is not None:
        current["fundSource"] = cfg.fundSource
    if cfg.maxWorkers is not None:
        current["maxWorkers"] = cfg.maxWorkers
    if cfg.enabledModels is not None:
        current["enabledModels"] = cfg.enabledModels
    if cfg.modelAliases is not None:
        current["modelAliases"] = cfg.modelAliases
    if cfg.scanDays is not None:
        current["scanDays"] = cfg.scanDays
    _save_config(current)
    try:
        from api.routers.admin import get_local_model_filenames

        all_models = get_local_model_filenames()
        sync_data = [
            {
                "filename": m,
                "display_name": current.get("modelAliases", {}).get(
                    m, m.replace(".pkl", "")
                ),
                "is_enabled": m in current.get("enabledModels", []),
                "updated_at": datetime.now().isoformat(),
            }
            for m in all_models
            if isinstance(m, str)
        ]
        if sync_data:
            _supabase_upsert_with_retry("public_models_config", sync_data)
    except Exception as e:
        print(f"Supabase scan_config sync failed: {e}")
    return current


@router.get("/fundamentals/{ticker}")
def get_fundamentals(ticker: str, source: Optional[str] = None):
    _reload_env()
    cfg = _load_config()
    selected = source or cfg.get("fundSource") or "auto"
    data, meta = get_company_fundamentals(ticker, return_meta=True, source=selected)
    return {"ticker": ticker, "data": data, "meta": meta}


@router.post("/update_batch")
def update_batch(req: UpdateRequest, background_tasks: BackgroundTasks):
    _reload_env()
    api_key = os.getenv("EODHD_API_KEY")
    if not api_key:
        # Only strict if using eodhd?
        # For now, let's keep it safe.
        pass

    config = _load_config()
    price_source = config.get("priceSource") or config.get("source") or "eodhd"
    fund_source_cfg = config.get("fundSource") or "auto"
    max_workers = config.get("maxWorkers")
    if not isinstance(max_workers, int) or max_workers <= 0:
        max_workers = int(os.getenv("ADMIN_MAX_WORKERS", "8"))

    if req.updatePrices and price_source == "eodhd" and not api_key and any(allow_eodhd_market_data(s, req.country) for s in req.symbols):
        raise HTTPException(status_code=500, detail="EODHD_API_KEY not set")

    client = APIClient(api_key) if api_key else None
    results: List[dict] = []
    unauthorized = False
    unauthorized_lock = threading.Lock()

    def _trim_fund_data(d: dict) -> dict:
        if not isinstance(d, dict):
            return {}
        keys = [
            "marketCap",
            "peRatio",
            "eps",
            "dividendYield",
            "high52",
            "low52",
            "beta",
            "sector",
            "industry",
            "name",
            "country",
            "currency",
        ]
        out = {}
        for k in keys:
            if k in d:
                out[k] = d.get(k)
        return out

    def _has_core_fund_metrics(d: dict) -> bool:
        if not isinstance(d, dict):
            return False
        core = [
            "marketCap",
            "peRatio",
            "eps",
            "dividendYield",
            "beta",
            "high52",
            "low52",
        ]
        for k in core:
            if d.get(k) is not None:
                return True
        return False

    def _tradingview_market_for_symbol(sym: str) -> str:
        """Get TradingView market name from symbol - wrapper for module function."""
        from api.tradingview_integration import get_tradingview_market

        return get_tradingview_market(sym)

    def _bulk_tradingview_fundamentals(tickers: List[str]) -> dict:
        """Bulk fetch fundamentals from TradingView - wrapper for module function."""
        from api.tradingview_integration import fetch_tradingview_fundamentals_bulk

        return fetch_tradingview_fundamentals_bulk(tickers)

    # 1) Prices stage (threaded)
    price_out: dict = {}

    def _price_one(sym: str) -> tuple:
        ok = True
        msg = ""
        saw_unauthorized = False
        egypt = is_egx_instrument(sym, req.country)
        if egypt and "." in sym and not is_egx_instrument(sym):
            return sym, False, "Ticker and Egyptian market disagree", False
        effective_source = "tradingview" if egypt and price_source == "eodhd" else price_source
        if effective_source == "tradingview":
            from api.tradingview_integration import fetch_tradingview_prices

            tf = getattr(req, "timeframe", "1d") or "1d"

            up = sym.upper()
            if "/" in up or ".BINANCE" in up or up.endswith("USD") or up.endswith("USDT"):
                return {"ok": False, "message": "BINANCE/crypto market support has been removed"}

            ok, msg = fetch_tradingview_prices(
                egx_ticker(sym) if egypt else sym, max_days=req.maxPriceDays, timeframe=tf
            )

            # General EODHD fallback for any stock if TV fails
            if not ok:
                if client and allow_eodhd_market_data(sym, req.country):
                    print(
                        f"DEBUG: TradingView failed for {sym}. Attempting EODHD fallback..."
                    )
                    try:
                        from api.stock_ai import update_stock_data
                        ok_eod, fallback_msg = update_stock_data(
                            client, sym, source="eodhd", max_days=req.maxPriceDays
                        )
                        if ok_eod:
                            ok = True
                            msg = f"OK (EODHD fallback) - {fallback_msg}"
                        else:
                            msg = f"TV: {msg} | EODHD fallback: {fallback_msg}"
                    except Exception as ee:
                        print(f"DEBUG: EODHD fallback failed for {sym}: {ee}")
                        msg = f"TV: {msg} | EODHD fallback exception: {ee}"
                else:
                    msg = f"TV: {msg} | EODHD fallback unavailable or disallowed for this market"
        elif effective_source == "eodhd":
            paid_symbol = sym
            if "." not in sym and req.country:
                clean, exch = stock_ai._infer_symbol_exchange(sym, req.country)
                paid_symbol = f"{clean}.{exch}"
            ok, msg = update_stock_data(
                client, paid_symbol, source="eodhd", max_days=req.maxPriceDays
            )
        else:
            # Fallback to Supabase check
            exists = check_local_cache(sym)
            ok = exists
            msg = f"OK ({price_source})" if exists else "Missing in Cloud"

        if (not ok) and ("401" in str(msg) or "Unauthorized" in str(msg)):
            saw_unauthorized = True

        return sym, ok, msg, saw_unauthorized

    if req.updatePrices:
        with ThreadPoolExecutor(max_workers=max_workers) as ex:
            future_map = {ex.submit(_price_one, sym): sym for sym in req.symbols}
            for fut in as_completed(future_map):
                sym, ok, msg, saw_unauthorized = fut.result()
                price_out[sym] = (ok, msg)
                if saw_unauthorized:
                    with unauthorized_lock:
                        unauthorized = True
    else:
        for sym in req.symbols:
            price_out[sym] = (True, "Skipped (price update disabled)")

    # 2) Fundamentals stage
    fund_out: dict = {}
    fund_ttl_seconds = int(os.getenv("FUND_TTL_SECONDS", str(60 * 60 * 24 * 30)))
    fund_error_ttl_seconds = int(os.getenv("FUND_ERROR_TTL_SECONDS", str(60 * 60 * 6)))
    now_ts = int(time.time())

    def _load_fund_cache(sym: str) -> Optional[tuple]:
        return None
        for cand_path in []:
            if not os.path.exists(cand_path):
                continue
            try:
                with open(cand_path, "r") as f:
                    obj = json.load(f)

                if isinstance(obj, dict) and "data" in obj and "_meta" in obj:
                    data = obj.get("data") or {}
                    meta = obj.get("_meta") or {}
                elif isinstance(obj, dict):
                    data = obj
                    meta = {}
                else:
                    continue

                if not isinstance(data, dict) or not data:
                    # Might be an error cache
                    if isinstance(meta, dict) and meta.get("status") == "error":
                        fetched_at = meta.get("fetchedAt")
                        if (
                            isinstance(fetched_at, int)
                            and (now_ts - fetched_at) <= fund_error_ttl_seconds
                        ):
                            return {}, {**meta, "servedFrom": "error_cached"}
                    continue

                if not _has_core_fund_metrics(data):
                    # Do not treat non-core-only payloads as fresh cache
                    continue

                if not isinstance(meta, dict) or not meta:
                    return data, {"servedFrom": "cache_legacy"}

                fetched_at = meta.get("fetchedAt")
                if (
                    isinstance(fetched_at, int)
                    and (now_ts - fetched_at) <= fund_ttl_seconds
                ):
                    return data, {**meta, "servedFrom": "cache_fresh"}

            except Exception:
                continue
        return None

    if req.updateFundamentals:
        # Determine desired provider per symbol
        per_symbol_provider: dict = {}
        tv_symbols: List[str] = []
        other_symbols: List[str] = []

        for sym in req.symbols:
            up = (sym or "").strip().upper()
            is_egx = up.endswith(".EGX") or up.endswith(".CC")

            if fund_source_cfg == "auto":
                # Do not force "mubasher" if auto. stock_ai.get_company_fundamentals handles the order (Mubasher -> TV).
                # provider = "mubasher" if is_egx else "tradingview"
                provider = "auto"
            else:
                provider = fund_source_cfg

            per_symbol_provider[sym] = provider
            # If auto (or tradingview), add to TV list for bulk fetch attempt
            if provider == "tradingview" or provider == "auto":
                tv_symbols.append(sym)
            else:
                other_symbols.append(sym)

        # 2a) TradingView bulk
        if tv_symbols:
            tv_to_fetch: List[str] = []
            for sym in tv_symbols:
                cached = _load_fund_cache(sym)
                if cached is not None:
                    fund_out[sym] = cached
                else:
                    tv_to_fetch.append(sym)

            if tv_to_fetch:
                bulk = _bulk_tradingview_fundamentals(tv_to_fetch)
                for sym in tv_to_fetch:
                    if sym in bulk:
                        fund_out[sym] = bulk[sym]

        # 2b) Per-symbol fundamentals for the rest + fallback for missing TradingView
        remaining: List[str] = [s for s in other_symbols if s not in fund_out]
        remaining += [s for s in tv_symbols if s not in fund_out]

        def _fund_one(sym: str) -> tuple:
            provider = per_symbol_provider.get(sym, fund_source_cfg)
            data, meta = get_company_fundamentals(
                sym, return_meta=True, source=provider
            )
            return (
                sym,
                (data if isinstance(data, dict) else {}),
                (meta if isinstance(meta, dict) else {}),
            )

        if remaining:
            with ThreadPoolExecutor(max_workers=max_workers) as ex:
                future_map = {ex.submit(_fund_one, sym): sym for sym in remaining}
                for fut in as_completed(future_map):
                    sym, data, meta = fut.result()
                    fund_out[sym] = (data, meta)
    else:
        for sym in req.symbols:
            fund_out[sym] = ({}, {"servedFrom": "skipped"})

    # 3) Merge
    for sym in req.symbols:
        price_ok, price_msg = price_out.get(sym, (False, "No price result"))

        fund_data, fund_meta = fund_out.get(sym, ({}, {}))
        fund_success = bool(fund_data)
        fund_status = (
            fund_meta.get("servedFrom") if isinstance(fund_meta, dict) else None
        )
        if not fund_status:
            fund_status = "ok" if fund_success else "unavailable"

        results.append(
            {
                "symbol": sym,
                "success": bool(price_ok),
                "message": f"{price_msg} | Fund: {fund_status}",
                "fund": {
                    "success": fund_success,
                    "source": fund_meta.get("source")
                    if isinstance(fund_meta, dict)
                    else None,
                    "servedFrom": fund_meta.get("servedFrom")
                    if isinstance(fund_meta, dict)
                    else None,
                    "data": _trim_fund_data(
                        fund_data if isinstance(fund_data, dict) else {}
                    ),
                    "meta": fund_meta,
                },
            }
        )

    if unauthorized and price_source == "eodhd":
        return JSONResponse(
            status_code=401,
            content={
                "detail": "EODHD unauthorized. Check EODHD_API_KEY.",
                "results": results,
                "priceSource": price_source,
                "fundSource": fund_source_cfg,
            },
        )

    # Trigger background evaluation of published signals that might have hit targets
    background_tasks.add_task(evaluate_open_signals)

    return {
        "results": results,
        "priceSource": price_source,
        "fundSource": fund_source_cfg,
        "debug_config_path": CONFIG_FILE,
    }


def evaluate_open_signals():
    """Evaluate all 'open' status signals across all batches."""
    from api.routers.scan_ai_fast import evaluate_scan

    _init_supabase()
    if not stock_ai.supabase:
        return

    try:

        def _fetch_batches(sb):
            return (
                sb.table("scan_results")
                .select("batch_id")
                .eq("status", "open")
                .execute()
            )

        res = _supabase_read_with_retry(_fetch_batches, table_name="scan_results")
        if not res.data:
            return

        batch_ids = list(set([r["batch_id"] for r in res.data]))
        for b_id in batch_ids:
            try:
                evaluate_scan(b_id)
            except Exception as e:
                print(f"Background evaluation failed for batch {b_id}: {e}")
    except Exception as e:
        print(f"Failed to fetch open batches for evaluation: {e}")


class IndexSyncRequest(BaseModel):
    symbol: str  # e.g. "EGX30.INDX" or "EGX30"
    source: str = "eodhd"  # "eodhd" or "tradingview"
    exchange: Optional[str] = None  # Required for TradingView, e.g. "EGX"
    from_date: str = "2020-01-01"


@router.post("/sync-index")
def sync_index(req: IndexSyncRequest, background_tasks: BackgroundTasks):
    """
    Syncs a market index (e.g., EGX30.INDX) from EODHD or TradingView.
    """

    try:
        identity = resolve_egx_benchmark(req.symbol, req.exchange)
        if identity:
            from_date = pd.Timestamp(req.from_date).date()
    except (ValueError, TypeError, OverflowError) as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    effective_source = "tradingview" if req.source.lower() == "eodhd" and is_egx_instrument(req.symbol, req.exchange) else req.source.lower()
    target_symbol = identity[0] if identity else req.symbol

    def _do_sync():
        try:
            print(f"Starting index sync for {target_symbol} via {effective_source}...")

            df = None

            # --- EODHD Source ---
            if effective_source == "eodhd":
                if not allow_eodhd_market_data(req.symbol, req.exchange):
                    print("EODHD index sync requires an explicit non-EGX market")
                    return
                api_token = os.getenv("EODHD_API_KEY")
                if not api_token:
                    print("Error: EODHD_API_KEY not found.")
                    return
                api_token = api_token.strip('"').strip("'")

                # Construct URL as requested by user
                eodhd_symbol = req.symbol
                if req.symbol.endswith(".EGX"):
                    eodhd_symbol = req.symbol.replace(".EGX", ".EG")
                url = f"https://eodhd.com/api/eod/{eodhd_symbol}"
                params = {"api_token": api_token, "fmt": "json", "from": req.from_date}

                print(f"Fetching index {req.symbol} from EODHD...")
                resp = requests.get(url, params=params, timeout=30)
                resp.raise_for_status()

                data = resp.json()
                if not data or not isinstance(data, list):
                    print(f"Error: Invalid data received for {req.symbol}")
                    return

                df = pd.DataFrame(data)
                # Ensure columns match Supabase schema
                if "date" in df.columns:
                    df["date"] = pd.to_datetime(df["date"])

            # --- TradingView Source ---
            elif effective_source == "tradingview":
                try:
                    from tvDatafeed import Interval, TvDatafeed
                except ImportError:
                    print("Error: tvDatafeed not installed.")
                    return

                tv = TvDatafeed()

                # Normalize symbol/exchange
                sym_raw = (req.symbol or "").strip()
                sym_up = sym_raw.upper()
                tv_symbol = sym_raw
                tv_exchange = (req.exchange or "").strip().upper()

                # Handle EODHD-style input (e.g. EGX30.INDX)
                if sym_up.endswith(".INDX"):
                    tv_symbol = sym_raw[:-5]  # drop ".INDX"
                elif ".INDX" in sym_up:
                    tv_symbol = sym_up.replace(".INDX", "")

                # Robust defaults for known indices if exchange is missing or identical to symbol
                tv_symbol_up = (tv_symbol or "").strip().upper()
                if (not tv_exchange) or (
                    tv_exchange == (req.symbol or "").strip().upper()
                ):
                    if tv_symbol_up == "EGX30" or tv_symbol_up.startswith("EGX"):
                        tv_exchange = "EGX"
                    elif tv_symbol_up in {"GSPC", "SPX"}:
                        tv_exchange = "TVC"  # S&P 500 is often on TVC
                        tv_symbol = "SPX"

                # Benchmark provider identity takes precedence over any generic default.
                if identity:
                    _, tv_symbol, tv_exchange = identity

                # Final fallback: infer exchange from original raw symbol for EGX indices
                if not tv_exchange and sym_up.startswith("EGX"):
                    tv_exchange = "EGX"

                if not tv_exchange:
                    print(
                        "Error: 'exchange' is required for TradingView source (e.g., EGX)."
                    )
                    return

                print(f"Fetching {tv_symbol} from TradingView ({tv_exchange})...")

                # Fetch data
                tv_df = tv.get_hist(
                    symbol=tv_symbol,
                    exchange=tv_exchange,
                    interval=Interval.in_daily,
                    n_bars=5000,
                )

                if tv_df is None or tv_df.empty:
                    print(f"Error: No data found for {req.symbol} on {req.exchange}")
                    return

                if identity:
                    records = tradingview_index_rows(tv_df, tv_symbol)
                    records = [row for row in records if row["date"] >= from_date.isoformat()]
                    if not records:
                        print(f"No validated benchmark data for {target_symbol}; existing rows retained")
                        return
                    tv_df = pd.DataFrame(records)

                # Clean and standardize
                df = tv_df.reset_index()
                df.rename(
                    columns={
                        "datetime": "date",
                        "open": "open",
                        "high": "high",
                        "low": "low",
                        "close": "close",
                        "volume": "volume",
                    },
                    inplace=True,
                )

                # Ensure date is datetime
                df["date"] = pd.to_datetime(df["date"])
                # Add adjusted_close if missing
                if "adjusted_close" not in df.columns:
                    df["adjusted_close"] = df["close"]

            if df is None or df.empty:
                print(f"Error: No dataframe created for {req.symbol}")
                return

            # Known EGX benchmark aliases always write to the canonical INDX key.
            # Explicit other-market inputs retain their previous target identifier.
            _init_supabase()
            from api.stock_ai import sync_df_to_supabase

            success, msg = sync_df_to_supabase(target_symbol, df)

            if success:
                print(f"Successfully synced index {target_symbol}: {msg}")
            else:
                print(f"Failed to sync index {target_symbol}: {msg}")

        except Exception as e:
            print(f"Exception syncing index {req.symbol}: {e}")

    background_tasks.add_task(_do_sync)
    return {
        "status": "queued",
        "message": f"Sync started for {target_symbol} from {effective_source}",
        "source": effective_source,
        "symbol": target_symbol,
    }


def get_db_inventory():
    """Retrieve accurate summary stats for all exchanges in Supabase using unified logic."""
    from api.stock_ai import get_supabase_inventory

    try:
        inventory = get_supabase_inventory()
        # Admin expects 'status' field for UI markers
        for item in inventory:
            item["status"] = (
                "healthy"
                if item.get("price_count", 0) > 0 or item.get("fund_count", 0) > 0
                else "empty"
            )
            # Use price_count for symbolCount to match backtest expectations
            item["symbolCount"] = item.get("price_count", 0)

        # Sort for admin UI consistency
        inventory.sort(
            key=lambda x: (
                x.get("priceCount", 0) == 0 and x.get("fundCount", 0) == 0,
                x.get("exchange", ""),
            )
        )
        return inventory
    except Exception as e:
        print(f"Error fetching inventory: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/get_db_inventory")
def get_db_inventory_endpoint():
    return get_db_inventory()


@router.get("/supabase-stats")
def get_supabase_stats():
    """Returns durable daily-price stats; intraday Supabase storage is retired."""
    _init_supabase()
    if not stock_ai.supabase:
        raise HTTPException(status_code=503, detail="Supabase not configured")

    try:
        # Get count of daily prices
        prices_res = (
            stock_ai.supabase.table("stock_prices")
            .select("*", count="exact")
            .limit(1)
            .execute()
        )
        prices_total = prices_res.count if prices_res else 0

        # Last daily price date
        last_daily = (
            stock_ai.supabase.table("stock_prices")
            .select("date")
            .order("date", desc=True)
            .limit(1)
            .execute()
        )
        last_date = last_daily.data[0]["date"] if last_daily.data else "n/a"

        return {
            "stock_bars_intraday": {"rows": 0, "by_timeframe": {}, "storage": "retired_local_crypto_only"},
            "stock_prices": {"rows": prices_total, "last_date": last_date},
        }
    except Exception as e:
        print(f"Error in supabase-stats: {e}")
        return {
            "stock_bars_intraday": {"rows": 0, "by_timeframe": {}},
            "stock_prices": {"rows": 0, "last_date": "error"},
        }


@router.get("/crypto-symbols-stats")
def get_crypto_symbols_stats(timeframe: str = "1h"):
    """Returns detailed stats for each crypto symbol in local storage."""
    try:
        from api.local_storage import get_crypto_symbols_stats_local

        return get_crypto_symbols_stats_local(timeframe)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/bulk_delete_bars")
def bulk_delete_bars(symbols: List[str], timeframe: str):
    """Deletes intraday bars for specific symbols and timeframe."""
    if not symbols:
        return {"success": True, "count": 0}

    try:
        from api.local_storage import delete_crypto_bars_local, is_crypto_symbol

        total_deleted = 0
        for symbol in symbols:
            if is_crypto_symbol(symbol):
                if delete_crypto_bars_local(symbol, timeframe):
                    total_deleted += 1
        return {"success": True, "message": f"Deleted data for {total_deleted} symbols"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/db-symbols/{exchange}")
def get_db_symbols(exchange: str, mode: str = "prices"):
    """List all symbols for a specific exchange based on durable data."""
    if mode == "intraday":
        raise HTTPException(status_code=410, detail="Intraday Supabase storage is retired")
    # Map common country names to exchanges if passed incorrectly
    # Using lowercase keys for case-insensitive lookup
    country_map = {
        "egypt": "EGX",
        "egx": "EGX",
        "usa": "US",
        "us": "US",
        "argentina": "BA",
        "brazil": "SA",
        "south korea": "KQ",
        "canada": "TO",
        "uk": "LSE",
        "france": "PA",
        "germany": "F",
    }
    # Standardize
    lookup_key = exchange.strip().lower()
    exchange = country_map.get(lookup_key, exchange).upper()

    _init_supabase()
    if not stock_ai.supabase:
        return []

    try:
        symbols_info = {}
        if mode == "fundamentals":

            def _fetch_fund(sb):
                return (
                    sb.table("stock_fundamentals")
                    .select("symbol,updated_at,data")
                    .eq("exchange", exchange)
                    .execute()
                )

            res = _supabase_read_with_retry(
                _fetch_fund, table_name="stock_fundamentals"
            )
            if res.data:
                for row in res.data:
                    s = row.get("symbol")
                    if not s:
                        continue
                    d = row.get("data") or {}
                    symbols_info[s] = {
                        "symbol": s,
                        "name": d.get("name", "N/A"),
                        "sector": d.get("sector", "N/A"),
                        "last_sync": row.get("updated_at"),
                        "last_price_date": None,
                    }
        elif mode == "intraday":

            def _fetch_rpc(sb):
                return sb.rpc(
                    "get_intraday_symbol_stats",
                    {"p_exchange": exchange, "p_timeframe": "15m"},
                ).execute()

            res = _supabase_read_with_retry(
                _fetch_rpc, table_name="intraday_symbols_rpc"
            )
            if res.data:
                for row in res.data:
                    s = row.get("symbol")
                    if not s:
                        continue
                    symbols_info[s] = {
                        "symbol": s,
                        "name": "N/A",
                        "sector": "N/A",
                        "last_sync": None,
                        "last_price_date": row.get("last_ts"),
                        "row_count": row.get("bars_count", 0),
                    }
        else:
            # Better logic: Fetch every unique symbol and its latest date for this exchange
            # We use an RPC for speed OR a more targeted query
            def _fetch_rpc(sb):
                return sb.rpc(
                    "get_exchange_symbols_prices", {"p_exchange": exchange}
                ).execute()

            res = _supabase_read_with_retry(
                _fetch_rpc, table_name="exchange_symbols_rpc"
            )
            if res.data:
                for row in res.data:
                    s = row.get("symbol")
                    if not s:
                        continue
                    symbols_info[s] = {
                        "symbol": s,
                        "name": "N/A",
                        "sector": "N/A",
                        "last_sync": None,
                        "last_price_date": row.get("last_date"),
                        "row_count": row.get("count", 0),
                    }

        missing_meta = [s for s, info in symbols_info.items() if info["name"] == "N/A"]
        if missing_meta:
            # Chunking to avoid Supabase 500-symbol .in_ limit
            for chunk in _chunks(missing_meta, 500):

                def _fetch_meta(sb):
                    return (
                        sb.table("stock_fundamentals")
                        .select("symbol,data")
                        .eq("exchange", exchange)
                        .in_("symbol", chunk)
                        .execute()
                    )

                res_meta = _supabase_read_with_retry(
                    _fetch_meta, table_name="stock_fundamentals"
                )
                if res_meta.data:
                    for row in res_meta.data:
                        s = row.get("symbol")
                        d = row.get("data") or {}
                        if s in symbols_info:
                            symbols_info[s]["name"] = d.get(
                                "name", d.get("Name", "N/A")
                            )
                            symbols_info[s]["sector"] = d.get(
                                "sector", d.get("Sector", "N/A")
                            )

        if mode in ("prices", "intraday"):
            all_syms = list(symbols_info.keys())
            for chunk in _chunks(all_syms, 500):

                def _fetch_updated(sb):
                    return (
                        sb.table("stock_fundamentals")
                        .select("symbol,updated_at")
                        .eq("exchange", exchange)
                        .in_("symbol", chunk)
                        .execute()
                    )

                res_meta = _supabase_read_with_retry(
                    _fetch_updated, table_name="stock_fundamentals"
                )
                if res_meta.data:
                    for row in res_meta.data:
                        s = row.get("symbol")
                        if s in symbols_info:
                            symbols_info[s]["last_sync"] = row.get("updated_at")

        return sorted(list(symbols_info.values()), key=lambda x: x["symbol"])
    except Exception as e:
        print(f"Error fetching symbols for {exchange}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/export-prices/{exchange}")
def export_prices_csv(exchange: str, symbol: Optional[str] = None):
    """Export historical prices for an exchange or symbol as CSV."""
    _init_supabase()
    if not stock_ai.supabase:
        raise HTTPException(status_code=500, detail="Supabase not initialized")

    try:

        def _fetch_export(sb):
            q = sb.table("stock_prices").select("*").eq("exchange", exchange)
            if symbol:
                q = q.eq("symbol", symbol)
            return q.order("date", desc=True).limit(50000).execute()

        res = _supabase_read_with_retry(_fetch_export, table_name="stock_prices")

        if not res.data:
            raise HTTPException(status_code=404, detail="No price data found")

        import pandas as pd

        df = pd.DataFrame(res.data)

        # Clean up for CSV
        if "id" in df.columns:
            df = df.drop(columns=["id"])

        csv_data = df.to_csv(index=False)
        filename = f"{exchange}_{symbol or 'all'}_prices.csv"

        return StreamingResponse(
            iter([csv_data]),
            media_type="text/csv",
            headers={"Content-Disposition": f"attachment; filename={filename}"},
        )
    except Exception as e:
        print(f"Export error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/export-intraday/{exchange}")
def export_intraday_csv(
    exchange: str, symbol: Optional[str] = None, timeframe: str = "15m"
):
    """Intraday Supabase exports were retired with stock_bars_intraday."""
    raise HTTPException(
        status_code=410,
        detail="Intraday Supabase storage is retired; export daily stock_prices or local crypto data instead",
    )


@router.get("/export-fundamentals/{exchange}")
def export_fundamentals_csv(exchange: str):
    """Export fundamentals for an exchange as CSV."""
    _init_supabase()
    if not stock_ai.supabase:
        raise HTTPException(status_code=500, detail="Supabase not initialized")

    try:

        def _fetch_export_fund(sb):
            return (
                sb.table("stock_fundamentals")
                .select("symbol, data, updated_at")
                .eq("exchange", exchange)
                .execute()
            )

        res = _supabase_read_with_retry(
            _fetch_export_fund, table_name="stock_fundamentals"
        )

        if not res.data:
            raise HTTPException(status_code=404, detail="No fundamental data found")

        rows = []
        for item in res.data:
            data = item.get("data") or {}
            row = {"symbol": item["symbol"], "updated_at": item["updated_at"], **data}
            rows.append(row)

        import pandas as pd

        df = pd.DataFrame(rows)
        csv_data = df.to_csv(index=False)
        filename = f"{exchange}_fundamentals.csv"

        return StreamingResponse(
            iter([csv_data]),
            media_type="text/csv",
            headers={"Content-Disposition": f"attachment; filename={filename}"},
        )
    except Exception as e:
        print(f"Export fundamentals error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/sync-history")
def get_sync_history(limit: int = 50):
    _init_supabase()
    if not stock_ai.supabase:
        return []
    try:

        def _fetch_history(sb):
            return (
                sb.table("data_sync_logs")
                .select("*")
                .order("started_at", desc=True)
                .limit(limit)
                .execute()
            )

        res = _supabase_read_with_retry(_fetch_history, table_name="data_sync_logs")
        return res.data
    except Exception as e:
        print(f"Error fetching sync history: {e}")
        return []


@router.get("/recent-fundamentals")
def get_recent_fundamentals(limit: int = 15):
    """Fetch the most recently updated fundamental records."""
    _init_supabase()
    if not stock_ai.supabase:
        return []
    try:

        def _fetch_recent(sb):
            return (
                sb.table("stock_fundamentals")
                .select("*")
                .order("updated_at", desc=True)
                .limit(limit)
                .execute()
            )

        res = _supabase_read_with_retry(_fetch_recent, table_name="stock_fundamentals")
        return res.data
    except Exception as e:
        print(f"Error fetching recent fundamentals: {e}")
        return []


@router.post("/clear-prices")
def clear_prices():
    from api.stock_ai import clear_supabase_stock_prices

    ok, msg = clear_supabase_stock_prices()
    if not ok:
        raise HTTPException(status_code=500, detail=msg)
    return {"status": "success", "message": msg}


class RecalculateTechRequest(BaseModel):
    symbols: List[str]
    exchange: Optional[str] = None


class DeletePricesRequest(BaseModel):
    exchange: str
    symbols: List[str]
    mode: Optional[str] = "prices"  # "prices" or "fundamentals"


@router.post("/delete-prices")
def delete_prices(req: DeletePricesRequest):
    """Delete price, fundamental, or intraday data for selected symbols from a given exchange."""
    _init_supabase()
    if not req.symbols:
        raise HTTPException(status_code=400, detail="No symbols provided")

    if req.mode == "fundamentals":
        table_name = "stock_fundamentals"
    elif req.mode == "intraday":
        raise HTTPException(status_code=410, detail="Intraday Supabase storage is retired")
    else:
        table_name = "stock_prices"

    deleted_total = 0

    # Process in chunks of 10 symbols to avoid Supabase statement_timeout (57014)
    # with large datasets (e.g., EGX symbols with years of data).
    BATCH_SIZE = 10

    try:
        for chunk in _chunks(req.symbols, BATCH_SIZE):
            q = (
                stock_ai.supabase.table(table_name)
                .delete()
                .eq("exchange", req.exchange)
                .in_("symbol", chunk)
            )
            res = q.execute()
            if res.data:
                deleted_total += len(res.data)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Delete failed: {str(e)}")

    return {"status": "success", "deleted_rows": deleted_total, "symbols": req.symbols}


@router.post("/recalculate-indicators")
def recalculate_indicators(
    req: RecalculateTechRequest, background_tasks: BackgroundTasks
):
    """
    Recalculate technical indicators for the given symbols and save them to Supabase.
    Runs in background as it can be slow.
    """
    _reload_env()
    _init_supabase()
    api_key = os.getenv("EODHD_API_KEY")
    client = APIClient(api_key) if api_key else None

    symbols = list(req.symbols)
    if not symbols and req.exchange:
        # Fetch all symbols from stock_prices for this exchange using reliable RPC
        try:

            def _fetch_exchange_symbols(sb):
                return sb.rpc(
                    "get_exchange_symbols_prices", {"p_exchange": req.exchange}
                ).execute()

            res = _supabase_read_with_retry(
                _fetch_exchange_symbols, table_name="exchange_symbols_rpc"
            )
            if res.data:
                # RPC returns list of dicts with 'symbol' key
                symbols = [r["symbol"] for r in res.data]
                print(f"Recalculating ALL {len(symbols)} symbols for {req.exchange}")
            else:
                print(f"No symbols found via RPC for exchange {req.exchange}")
                return {
                    "status": "error",
                    "message": f"No symbols found for exchange {req.exchange}",
                }
        except Exception as e:
            print(f"Failed to fetch symbols for exchange {req.exchange} via RPC: {e}")
            raise HTTPException(status_code=500, detail=str(e))

    def _worker(symbols_to_process: List[str], exchange_hint: Optional[str]):
        # Removed local symbols resolution as it's now handled in the main function

        for symbol in symbols_to_process:
            try:
                # 1. Infer exchange if not provided
                from api.stock_ai import _infer_symbol_exchange

                s, e = _infer_symbol_exchange(symbol, exchange_hint=req.exchange)
                full_symbol = f"{s}.{e}"

                # 2. Get historical data (force local if we already have it, otherwise fetch)
                # We need enough history for SMA_200 (at least 200 days)
                df = get_stock_data_eodhd(
                    client if allow_eodhd_market_data(symbol, req.exchange) else None, full_symbol, from_date="2023-01-01", exchange=e
                )

                if df is None or df.empty:
                    print(f"No data for {full_symbol} during recalculation")
                    continue

                # 3. Add technical indicators
                df_tech = add_technical_indicators(df)
                if df_tech.empty:
                    continue

                # 4. Extract latest row and sync
                last_row = df_tech.iloc[-1]
                date_str = df_tech.index[-1].strftime("%Y-%m-%d")

                # Daily change calculation
                close = float(last_row.get("Close", 0))
                prev_close = (
                    float(df_tech.iloc[-2].get("Close", close))
                    if len(df_tech) > 1
                    else close
                )
                change_p = (
                    ((close - prev_close) / prev_close * 100) if prev_close != 0 else 0
                )

                indicators = last_row.to_dict()
                indicators["change_p"] = change_p

                ok, msg = upsert_technical_indicators(
                    symbol=s,
                    exchange=e,
                    date=date_str,
                    close=close,
                    volume=int(last_row.get("Volume", 0)),
                    indicators=indicators,
                )

                print(f"Recalculated {full_symbol}: {ok} - {msg}")

            except Exception as ex:
                print(f"Error recalculating {symbol}: {ex}")
                continue

    background_tasks.add_task(_worker, symbols, req.exchange)
    return {
        "status": "success",
        "message": f"Recalculation started for {len(symbols)} symbols in background",
    }


class LiveBotOnceRequest(BaseModel):
    exchange: str = "EGX"
    days: int = 365
    update_prices: bool = True
    update_indicators: bool = True
    unified: bool = True
    top_n: int = 20
    min_score: int = 60
    background: bool = True


def _set_live_bot_once_state(patch: Dict[str, Any]) -> None:
    with _live_bot_once_lock:
        LIVE_BOT_ONCE_STATE.update(patch)
        LIVE_BOT_ONCE_STATE["last_update"] = datetime.utcnow().isoformat()
        LIVE_BOT_ONCE_STATE["version"] = int(LIVE_BOT_ONCE_STATE.get("version", 0)) + 1


def _get_live_bot_once_state() -> Dict[str, Any]:
    with _live_bot_once_lock:
        return dict(LIVE_BOT_ONCE_STATE)


def _normalize_symbol_exchange(symbol: str, exchange: str) -> Tuple[str, str]:
    raw = (symbol or "").strip().upper()
    ex = (exchange or "US").strip().upper()
    if ex in {"CC", "CA"}:
        ex = "EGX"
    if "." in raw:
        base, suffix = raw.split(".", 1)
        suffix = suffix.upper()
        if suffix in {"CC", "CA"}:
            suffix = "EGX"
        return base, suffix
    return raw, ex


def _format_symbol_exchange(symbol: str, exchange: str) -> str:
    base, ex = _normalize_symbol_exchange(symbol, exchange)
    return f"{base}.{ex}"


def _fetch_symbols_by_exchange(exchange: str) -> Dict[str, List[str]]:
    ex = (exchange or "EGX").upper()
    _init_supabase()

    if ex == "ALL":
        if not stock_ai.supabase:
            return {}
        res = stock_ai.supabase.table("stock_prices").select("symbol, exchange").execute()
        by_exchange: Dict[str, set] = defaultdict(set)
        for row in res.data or []:
            base, row_ex = _normalize_symbol_exchange(row.get("symbol", ""), row.get("exchange", "US"))
            if base:
                by_exchange[row_ex].add(base)
        if not by_exchange:
            for symbol, row_ex in get_cached_tickers():
                by_exchange[row_ex.upper()].add(symbol.upper())
        return {key: sorted(value) for key, value in sorted(by_exchange.items())}

    if ex == "EGX":
        return {"EGX": sorted(set(_fetch_egx_symbols()))}

    if not stock_ai.supabase:
        return {}

    res = (
        stock_ai.supabase.table("stock_prices")
        .select("symbol")
        .eq("exchange", ex)
        .execute()
    )
    symbols = sorted(
        set(_normalize_symbol_exchange(row.get("symbol", ""), ex)[0] for row in res.data or [] if row.get("symbol"))
    )
    if symbols:
        return {ex: symbols}

    cached_symbols = set()
    for symbol, row_ex in get_cached_tickers():
        if row_ex.upper() == ex:
            cached_symbols.add(symbol.upper())
    return {ex: sorted(cached_symbols)} if cached_symbols else {}


def _fetch_price_df_from_supabase(symbol: str, exchange: str, days: int) -> pd.DataFrame:
    base, ex = _normalize_symbol_exchange(symbol, exchange)
    start_date = (datetime.utcnow().date() - timedelta(days=int(days) + 90)).isoformat()

    def _fetch(sb):
        return (
            sb.table("stock_prices")
            .select("date,open,high,low,close,volume")
            .eq("symbol", base)
            .eq("exchange", ex)
            .gte("date", start_date)
            .order("date", desc=False)
            .execute()
        )

    res = _supabase_read_with_retry(_fetch, table_name="stock_prices")
    data = res.data if res and res.data else []
    if not data:
        return pd.DataFrame()

    df = pd.DataFrame(data)
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df = df.dropna(subset=["date"]).sort_values("date").drop_duplicates("date", keep="last")
    df = df.set_index("date")
    return df


def _indicator_float(value: Any, default: float = 0.0) -> float:
    try:
        out = float(value)
        if not np.isfinite(out):
            return float(default)
        return out
    except Exception:
        return float(default)


def _score_live_bot_candidate(row: Dict[str, Any]) -> int:
    close = _indicator_float(row.get("Close") or row.get("close"))
    sma_50 = _indicator_float(row.get("SMA_50") or row.get("sma_50"), close)
    sma_200 = _indicator_float(row.get("SMA_200") or row.get("sma_200"), close)
    rsi = _indicator_float(row.get("RSI") or row.get("rsi"), 50.0)
    roc = _indicator_float(row.get("ROC_12") or row.get("roc_12"))
    adx = _indicator_float(row.get("ADX_14") or row.get("adx_14"))
    r_vol = _indicator_float(row.get("R_VOL") or row.get("r_vol"), 1.0)
    bb_lower = _indicator_float(row.get("BB_Lower") or row.get("bb_lower"), close)
    bb_upper = _indicator_float(row.get("BB_Upper") or row.get("bb_upper"), close)

    score = 0
    if close > sma_50:
        score += 2
    if sma_50 > sma_200:
        score += 2
    if 35 <= rsi <= 65:
        score += 2
    elif 30 <= rsi < 35:
        score += 1
    elif rsi > 70:
        score -= 1
    if roc > 0:
        score += 2
    if roc > 3:
        score += 1
    if adx >= 20:
        score += 1
    if r_vol >= 1.2:
        score += 1
    if close <= bb_lower * 1.02:
        score += 1
    if close >= bb_upper * 0.98:
        score -= 1
    return max(0, min(10, score))


def _fetch_fundamentals(symbol: str, exchange: str) -> Dict[str, Any]:
    base, ex = _normalize_symbol_exchange(symbol, exchange)
    try:
        res = (
            stock_ai.supabase.table("stock_fundamentals")
            .select("data")
            .eq("symbol", base)
            .eq("exchange", ex)
            .limit(1)
            .execute()
        )
        data = (res.data or [{}])[0].get("data", {}) or {}
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _candidate_rationale(item: Dict[str, Any]) -> str:
    close = item["close"]
    sma_50 = item.get("sma_50", close)
    sma_200 = item.get("sma_200", close)
    rsi = item.get("rsi", 50.0)
    roc = item.get("roc_12", 0.0)
    r_vol = item.get("r_vol", 1.0)

    if close > sma_50 and sma_50 > sma_200:
        trend = "صاعد"
    elif close < sma_50 and sma_50 < sma_200:
        trend = "هابط"
    else:
        trend = "عرضي"

    if rsi < 35:
        rsi_text = "قريب من تشبع بيعي وقد يدعم ارتداداً فنياً"
    elif rsi > 70:
        rsi_text = "مرتفع وقد يحتاج إلى تهدئة قبل دخول جديد"
    else:
        rsi_text = "متوازن دون تشبع واضح"

    volume_text = "أعلى من المتوسط" if r_vol >= 1.2 else "قريب من المتوسط"
    return (
        f"الاتجاه الفني العام {trend}، السعر {close:.2f} مقابل SMA50 {sma_50:.2f} وSMA200 {sma_200:.2f}. "
        f"RSI عند {rsi:.1f} وهو {rsi_text}. العائد خلال 12 جلسة {roc:.2f}% والحجم {volume_text}."
    )


def _format_live_bot_once_markdown(
    job_id: str,
    exchange: str,
    total_symbols: int,
    upserted_count: int,
    price_results: Dict[str, Any],
    indicator_results: List[Dict[str, Any]],
    important: List[Dict[str, Any]],
) -> str:
    updated_count = sum(
        int(result.get("success", 0))
        for exchange_result in price_results.values()
        for result in exchange_result.get("results", {}).values()
    )
    lines = [
        f"# تقرير Live Bot - Run Once",
        "",
        f"- Job ID: `{job_id}`",
        f"- التاريخ: `{datetime.utcnow().isoformat()}Z`",
        f"- البورصة: `{exchange}`",
        f"- إجمالي الأسهم: `{total_symbols}`",
        f"- الأسهم المحدثة سعرياً: `{updated_count}`",
        f"- الأسهم المحدثة لها مؤشرات: `{upserted_count}`",
        f"- أهم الأسهم المختارة: `{len(important)}`",
        "",
        "## ملخص التشغيل",
        "",
    ]

    for ex, result in price_results.items():
        lines.append(f"- {ex}: {result.get('success', 0)}/{result.get('total', 0)} symbols synced")
    lines.extend(["", "## أهم الأسهم", ""])

    if not important:
        lines.append("لا توجد أسهم وصلت لحد النتيجة المطلوب.")
    else:
        for idx, item in enumerate(important, start=1):
            lines.extend(
                [
                    f"### {idx}. {item['symbol']}.{item['exchange']}",
                    "",
                    f"- النتيجة الفنية: **{item['score']}/10**",
                    f"- السعر: `{item['close']:.2f}`",
                    f"- RSI: `{item['rsi']:.1f}`",
                    f"- ROC 12: `{item['roc_12']:.2f}%`",
                    f"- ADX: `{item['adx_14']:.1f}`",
                    f"- الحجم النسبي: `{item['r_vol']:.2f}x`",
                    "",
                    _candidate_rationale(item),
                    "",
                ]
            )

    lines.extend(["", "## تفاصيل المؤشرات", "", "| الرمز | السعر | RSI | ROC12 | ADX | الحجم | النتيجة |", "|---|---:|---:|---:|---:|---:|---:|"])
    for item in indicator_results[:50]:
        lines.append(
            f"| {item['symbol']}.{item['exchange']} | {item['close']:.2f} | {item['rsi']:.1f} | {item['roc_12']:.2f} | {item['adx_14']:.1f} | {item['r_vol']:.2f} | {item['score']}/10 |"
        )

    return "\n".join(lines) + "\n"


def _save_live_bot_once_markdown(markdown: str, job_id: str) -> str:
    project_root = Path(__file__).resolve().parents[2]
    reports_dir = project_root / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    path = reports_dir / f"live_bot_once_{job_id}.md"
    path.write_text(markdown, encoding="utf-8")
    return str(path.relative_to(project_root)).replace("\\", "/")


def _run_live_bot_once_job(payload: Dict[str, Any]) -> Dict[str, Any]:
    try:
        return _run_live_bot_once_job_inner(payload)
    except Exception as exc:
        job_id = str(payload.get("job_id") or "unknown")
        _set_live_bot_once_state(
            {
                "running": False,
                "completed_at": datetime.utcnow().isoformat(),
                "error": str(exc),
                "last_message": f"Live Bot Once failed: {exc}",
                "phase": "error",
            }
        )
        return {
            "status": "error",
            "job_id": job_id,
            "error": str(exc),
        }


def _run_live_bot_once_job_inner(payload: Dict[str, Any]) -> Dict[str, Any]:
    req = LiveBotOnceRequest(**payload)
    job_id = str(payload.get("job_id") or uuid.uuid4())
    _set_live_bot_once_state(
        {
            "running": True,
            "job_id": job_id,
            "started_at": datetime.utcnow().isoformat(),
            "phase": "starting",
            "last_message": "Live Bot Once starting",
        }
    )
    _init_supabase()
    if not stock_ai.supabase:
        raise RuntimeError("Supabase is not initialized")

    symbols_by_exchange = _fetch_symbols_by_exchange(req.exchange)
    total_symbols = sum(len(symbols) for symbols in symbols_by_exchange.values())
    if total_symbols == 0:
        raise RuntimeError(f"No symbols found for exchange={req.exchange}")

    price_results: Dict[str, Any] = {}
    indicator_rows: List[Dict[str, Any]] = []
    upserted_count = 0
    errors: List[str] = []
    syncer = get_smart_sync()

    for exchange, symbols in symbols_by_exchange.items():
        formatted_symbols = [_format_symbol_exchange(symbol, exchange) for symbol in symbols]
        _set_live_bot_once_state(
            {
                "running": True,
                "job_id": job_id,
                "phase": f"Updating prices: {exchange}",
                "last_message": f"Updating {len(formatted_symbols)} symbols for {exchange}",
                "stats": {"current_exchange": exchange, "current_symbol": None},
            }
        )

        if req.update_prices:
            price_results[exchange] = syncer.sync_exchange_prices(
                exchange, formatted_symbols, max_days=req.days, unified_dates=req.unified
            )
        else:
            price_results[exchange] = {
                "exchange": exchange,
                "total": len(formatted_symbols),
                "success": 0,
                "results": {symbol: {"success": True, "message": "Skipped"} for symbol in formatted_symbols},
                "unified": req.unified,
            }

        if not req.update_indicators:
            continue

        _set_live_bot_once_state(
            {
                "phase": f"Updating indicators: {exchange}",
                "last_message": f"Calculating indicators for {exchange}",
            }
        )

        for symbol in formatted_symbols:
            base, ex = _normalize_symbol_exchange(symbol, exchange)
            try:
                df = _fetch_price_df_from_supabase(base, ex, req.days)
                if df.empty or len(df) < 30:
                    errors.append(f"{symbol}: insufficient price data")
                    continue

                df_tech = add_technical_indicators(df)
                if df_tech.empty:
                    errors.append(f"{symbol}: indicator calculation returned empty")
                    continue

                last = df_tech.iloc[-1]
                close = _indicator_float(last.get("Close", 0.0))
                if close <= 0:
                    continue

                indicators = last.to_dict()
                indicators["VOL_SMA20"] = _indicator_float(indicators.get("VOL_SMA20"), 0.0)
                prev_close = _indicator_float(df_tech.iloc[-2].get("Close", close), close)
                indicators["change_p"] = ((close - prev_close) / prev_close * 100) if prev_close else 0.0
                ok, msg = upsert_technical_indicators(
                    symbol=base,
                    exchange=ex,
                    date=df_tech.index[-1].strftime("%Y-%m-%d"),
                    close=close,
                    volume=int(_indicator_float(last.get("Volume", 0))),
                    indicators=indicators,
                )
                if not ok:
                    errors.append(f"{symbol}: {msg}")
                    continue
                upserted_count += 1

                score = _score_live_bot_candidate(indicators)
                if score < req.min_score:
                    continue

                indicator_rows.append(
                    {
                        "symbol": base,
                        "exchange": ex,
                        "date": df_tech.index[-1].strftime("%Y-%m-%d"),
                        "close": close,
                        "rsi": _indicator_float(indicators.get("RSI"), 50.0),
                        "roc_12": _indicator_float(indicators.get("ROC_12"), 0.0),
                        "adx_14": _indicator_float(indicators.get("ADX_14"), 0.0),
                        "r_vol": _indicator_float(indicators.get("R_VOL"), 1.0),
                        "sma_50": _indicator_float(indicators.get("SMA_50"), close),
                        "sma_200": _indicator_float(indicators.get("SMA_200"), close),
                        "score": score,
                    }
                )
                _set_live_bot_once_state(
                    {
                        "last_message": f"Calculated indicators for {symbol} score={score}/10",
                        "stats": {
                            "current_exchange": exchange,
                            "current_symbol": symbol,
                            "indicator_count": len(indicator_rows),
                        },
                    }
                )
            except Exception as exc:
                errors.append(f"{symbol}: {exc}")
                continue

    indicator_rows.sort(key=lambda x: x["score"], reverse=True)
    important = indicator_rows[: req.top_n]
    markdown = _format_live_bot_once_markdown(
        job_id=job_id,
        exchange=req.exchange,
        total_symbols=total_symbols,
        upserted_count=upserted_count,
        price_results=price_results,
        indicator_results=indicator_rows,
        important=important,
    )
    report_path = _save_live_bot_once_markdown(markdown, job_id)

    result = {
        "status": "completed",
        "job_id": job_id,
        "exchange": req.exchange,
        "total_symbols": total_symbols,
        "price_results": price_results,
        "upserted_indicator_count": upserted_count,
        "indicator_count": len(indicator_rows),
        "important_count": len(important),
        "errors": errors[:50],
        "report_path": report_path,
        "markdown": markdown,
    }
    _set_live_bot_once_state(
        {
            "running": False,
            "completed_at": datetime.utcnow().isoformat(),
            "error": None,
            "last_message": "Live Bot Once completed",
            "phase": "completed",
            "stats": result,
            "report_path": report_path,
            "markdown": markdown,
        }
    )
    return result


@router.post("/live-bot-once")
def run_live_bot_once(req: LiveBotOnceRequest, background_tasks: BackgroundTasks):
    if _get_live_bot_once_state().get("running"):
        raise HTTPException(status_code=409, detail="Live Bot Once is already running")

    payload = req.dict()
    payload["job_id"] = str(uuid.uuid4())

    _set_live_bot_once_state(
        {
            "running": True,
            "job_id": payload["job_id"],
            "phase": "queued",
            "last_message": f"Queued Live Bot Once for {req.exchange}",
        }
    )

    if not req.background:
        return _run_live_bot_once_job(payload)

    background_tasks.add_task(_run_live_bot_once_job, payload)
    return {"status": "queued", "job_id": payload["job_id"], "exchange": req.exchange}


@router.get("/live-bot-once/status")
def live_bot_once_status():
    return _get_live_bot_once_state()


class AISimulateRequest(BaseModel):
    modelName: str
    featureValues: Dict[str, float]


class AIHeatmapRequest(BaseModel):
    modelName: str
    featureX: str
    featureY: str
    fixedValues: Dict[str, float]
    gridRes: Optional[int] = 50


class TrainTriggerRequest(BaseModel):
    exchange: str
    useEarlyStopping: bool = True
    nEstimators: Optional[int] = None
    modelName: Optional[str] = None
    featurePreset: Optional[str] = None  # "core" | "extended" | "max"
    trainingStrategy: Optional[str] = (
        None  # "golden" | "grid_small" | "random" | "optuna"
    )
    randomSearchIter: Optional[int] = None
    optunaTrials: int = 30
    maxFeatures: Optional[int] = None
    targetPct: float = 0.15  # Percent for CRYPTO, ATR multiplier for non-crypto unless barrierMode overrides
    stopLossPct: float = 0.05  # Percent for CRYPTO, ATR multiplier for non-crypto unless barrierMode overrides
    lookForwardDays: int = 20  # Look-ahead window in trading days
    learningRate: float = 0.05
    patience: int = 50
    useMetaLabeling: bool = True
    metaThreshold: float = 0.7
    useIntraday: bool = False
    timeframe: Literal["1m", "1h", "1d"] = "1h"
    barrierMode: Optional[Literal["atr", "percent"]] = None


class PPOTrainRequest(BaseModel):
    exchange: str
    model_name: Optional[str] = None
    net_arch: List[int] = [64, 64]
    total_timesteps: int = 50000
    learning_rate: float = 3e-4
    n_steps: int = 2048
    batch_size: int = 64
    n_epochs: int = 10
    gamma: float = 0.99
    clip_range: float = 0.2
    ent_coef: float = 0.0
    vf_coef: float = 0.5
    initial_balance: float = 10000.0
    max_steps: int = 1000
    reward_mode: str = "differential"


class PPOBacktestRequest(BaseModel):
    model_name: str
    exchange: Optional[str] = None
    symbol: Optional[str] = None
    initial_balance: float = 10000.0
    start_date: Optional[str] = "2024-01-01"
    end_date: Optional[str] = None
    save_result: bool = True


@router.post("/train/trigger")
async def trigger_training(req: TrainTriggerRequest):
    _reload_env()
    github_pat = os.getenv("GITHUB_PAT")
    if not github_pat:
        # Fallback to checking if it's a local request, maybe we warn user?
        # For now, just raise error but maybe we can suggest local training
        raise HTTPException(
            status_code=500,
            detail="GITHUB_PAT not set. Configure it or use Local Training.",
        )

    # Repository details
    owner = "weeasd57"
    repo = "stokscanai"
    workflow_id = "ai-training.yml"

    url = f"https://api.github.com/repos/{owner}/{repo}/actions/workflows/{workflow_id}/dispatches"
    headers = {
        "Authorization": f"token {github_pat}",
        "Accept": "application/vnd.github.v3+json",
    }
    payload = {
        "ref": "main",  # Or the current branch
        "inputs": {
            "exchange": req.exchange,
            "barrier_mode": req.barrierMode or "",
        },
    }

    try:
        response = requests.post(url, headers=headers, json=payload)
        if response.status_code == 204:
            return {
                "status": "success",
                "message": f"Training triggered for {req.exchange}",
            }
        else:
            print(f"GitHub API Error: {response.status_code} - {response.text}")
            raise HTTPException(
                status_code=response.status_code,
                detail=f"Failed to trigger GitHub Action: {response.text}",
            )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/train/local")
async def trigger_local_training(
    req: TrainTriggerRequest, background_tasks: BackgroundTasks
):
    try:
        from api.train_exchange_model import train_model
    except ImportError as e:
        print(f"Import Error: {e}")
        if "lightgbm" in str(e):
            raise HTTPException(
                status_code=500,
                detail="LightGBM not installed. Server restarting... please try again in a moment.",
            )
        raise HTTPException(
            status_code=500, detail=f"Failed to import training module: {e}"
        )

    url = os.getenv("NEXT_PUBLIC_SUPABASE_URL")
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY")

    if not url or not key:
        raise HTTPException(
            status_code=500, detail="Supabase credentials not configured"
        )

    with _local_training_lock:
        LOCAL_TRAINING_STATE["running"] = True
        LOCAL_TRAINING_STATE["exchange"] = req.exchange
        LOCAL_TRAINING_STATE["started_at"] = datetime.utcnow().isoformat()
        LOCAL_TRAINING_STATE["completed_at"] = None
        LOCAL_TRAINING_STATE["error"] = None
        LOCAL_TRAINING_STATE["last_message"] = (
            f"Starting local training for {req.exchange}"
        )

    def _train_worker(
        ex,
        u,
        k,
        use_early_stopping: bool,
        n_estimators: Optional[int],
        model_name: Optional[str],
        training_strategy: Optional[str],
        random_search_iter: Optional[int],
        max_features: Optional[int],
        target_pct: float,
        stop_loss_pct: float,
        look_forward_days: int,
        barrier_mode: Optional[str],
        learning_rate: float,
        patience: int,
        use_meta_labeling: bool,
        meta_threshold: float,
        optimize: bool = False,
        n_trials: int = 30,
    ):
        try:
            print(f"Starting local training for {ex}")

            def _progress_cb(msg) -> None:
                # Keep the admin UI responsive by updating last_message frequently.
                # This is best-effort and should never fail the training.
                try:
                    with _local_training_lock:
                        if isinstance(msg, dict):
                            message = msg.get("message")
                            if message is not None:
                                LOCAL_TRAINING_STATE["last_message"] = str(message)
                            phase = msg.get("phase")
                            if phase is not None:
                                LOCAL_TRAINING_STATE["phase"] = str(phase)
                            stats = msg.get("stats")
                            if isinstance(stats, dict):
                                LOCAL_TRAINING_STATE["stats"] = stats
                        else:
                            LOCAL_TRAINING_STATE["last_message"] = str(msg)
                        LOCAL_TRAINING_STATE["version"] = (
                            int(LOCAL_TRAINING_STATE.get("version") or 0) + 1
                        )
                        LOCAL_TRAINING_STATE["last_update"] = (
                            datetime.utcnow().isoformat()
                        )
                except Exception:
                    pass

            train_model(
                ex,
                u,
                k,
                use_early_stopping=use_early_stopping,
                n_estimators=n_estimators,
                model_name=model_name,
                upload_to_cloud=False,
                feature_preset=(req.featurePreset or "extended"),
                training_strategy=(training_strategy or "golden"),
                random_search_iter=random_search_iter,
                max_features=max_features,
                progress_cb=_progress_cb,
                target_pct=target_pct,
                stop_loss_pct=stop_loss_pct,
                look_forward_days=look_forward_days,
                barrier_mode=barrier_mode,
                learning_rate=learning_rate,
                patience=patience,
                use_meta_labeling=use_meta_labeling,
                meta_threshold=meta_threshold,
                use_intraday=bool(req.useIntraday),
                timeframe=(req.timeframe or "1h"),
                optimize=optimize,
                n_trials=n_trials,
            )
            print(f"Local training for {ex} completed")
            with _local_training_lock:
                LOCAL_TRAINING_STATE["running"] = False
                LOCAL_TRAINING_STATE["completed_at"] = datetime.utcnow().isoformat()
                LOCAL_TRAINING_STATE["error"] = None
                LOCAL_TRAINING_STATE["last_message"] = (
                    f"Local training for {ex} completed"
                )
                LOCAL_TRAINING_STATE["version"] = (
                    int(LOCAL_TRAINING_STATE.get("version") or 0) + 1
                )
                LOCAL_TRAINING_STATE["last_update"] = datetime.utcnow().isoformat()
        except Exception as e:
            print(f"Local training failed: {e}")
            with _local_training_lock:
                LOCAL_TRAINING_STATE["running"] = False
                LOCAL_TRAINING_STATE["completed_at"] = datetime.utcnow().isoformat()
                LOCAL_TRAINING_STATE["error"] = str(e)
                LOCAL_TRAINING_STATE["last_message"] = f"Local training failed: {e}"
                LOCAL_TRAINING_STATE["version"] = (
                    int(LOCAL_TRAINING_STATE.get("version") or 0) + 1
                )
                LOCAL_TRAINING_STATE["last_update"] = datetime.utcnow().isoformat()

    background_tasks.add_task(
        _train_worker,
        req.exchange,
        url,
        key,
        req.useEarlyStopping,
        req.nEstimators,
        req.modelName,
        req.trainingStrategy,
        req.randomSearchIter,
        req.maxFeatures,
        req.targetPct,
        req.stopLossPct,
        req.lookForwardDays,
        req.barrierMode,
        req.learningRate,
        req.patience,
        req.useMetaLabeling,
        req.metaThreshold,
        optimize=(req.trainingStrategy == "optuna"),
        n_trials=req.optunaTrials,
    )
    return {
        "status": "success",
        "message": f"Local training started for {req.exchange}. Check server logs for progress.",
    }


@router.get("/train/summary")
async def get_last_training_summary():
    """Return last training summary JSON written by train_exchange_model.py, if present."""
    try:
        api_dir = os.path.abspath(
            os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
        )
        summary_path = os.path.join(api_dir, "training_summary.json")
        if not os.path.exists(summary_path):
            return {"status": "empty"}
        with open(summary_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return {"status": "ok", "summary": data}
    except Exception as e:
        print(f"Failed to read training summary: {e}")
        raise HTTPException(status_code=500, detail="Failed to read training summary")


@router.get("/train/status")
async def get_local_training_status():
    with _local_training_lock:
        return dict(LOCAL_TRAINING_STATE)


@router.get("/train/stream")
async def stream_local_training_status():
    def _event_stream():
        while True:
            with _local_training_lock:
                payload = dict(LOCAL_TRAINING_STATE)
            yield f"data: {json.dumps(payload)}\n\n"
            time.sleep(1)

    return StreamingResponse(
        _event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
        },
    )


@router.get("/train/models")
async def list_models():
    """Expose local model artifacts for the admin UI using the same format as /admin/models/list.

    This avoids hitting Supabase storage and keeps the admin panel focused on server-side .pkl files.
    """
    return list_local_models()


@router.get("/train/download/{filename}")
async def get_model_download_url(filename: str):
    _init_supabase()
    if not stock_ai.supabase:
        raise HTTPException(status_code=500, detail="Supabase not initialized")

    try:

        def _fetch_signed_url(sb):
            return sb.storage.from_("ai-models").create_signed_url(filename, 3600)

        res = _supabase_read_with_retry(
            _fetch_signed_url, table_name="storage_signed_url"
        )
        if "signedURL" in res:
            return {"url": res["signedURL"]}
        elif "signedUrl" in res:
            return {"url": res["signedUrl"]}
        else:
            raise HTTPException(status_code=500, detail="Failed to generate signed URL")
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"Model not found: {str(e)}")


@router.post("/sync/trigger")
async def trigger_smart_sync(req: SmartSyncRequest):
    github_pat = os.getenv("GITHUB_PAT")
    if not github_pat:
        raise HTTPException(status_code=500, detail="GITHUB_PAT not configured")

    owner = "weeasd57"
    repo = "stokscanai"
    workflow_id = "data-sync.yml"

    url = f"https://api.github.com/repos/{owner}/{repo}/actions/workflows/{workflow_id}/dispatches"
    headers = {
        "Authorization": f"token {github_pat}",
        "Accept": "application/vnd.github.v3+json",
    }
    payload = {
        "ref": "main",
        "inputs": {
            "exchange": req.exchange,
            "days": str(req.days),
            "update_prices": "true" if req.updatePrices else "false",
            "update_funds": "true" if req.updateFunds else "false",
            "unified_dates": "true" if req.unified else "false",
        },
    }

    try:
        response = requests.post(url, headers=headers, json=payload)
        if response.status_code == 204:
            return {
                "status": "success",
                "message": f"Smart Sync triggered for {req.exchange}",
            }
        else:
            raise HTTPException(
                status_code=response.status_code,
                detail=f"GH API Error: {response.text}",
            )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/actions/schedule")
async def schedule_action(
    req: ScheduleDispatchRequest, background_tasks: BackgroundTasks
):
    """Schedule a one-time GitHub Actions dispatch at a future datetime."""
    _reload_env()
    github_pat = os.getenv("GITHUB_PAT")
    if not github_pat:
        raise HTTPException(status_code=500, detail="GITHUB_PAT not configured")

    owner = "weeasd57"
    repo = "stokscanai"

    wf = req.workflow.strip().lower()
    if wf in ("ai-training", "ai_training", "training"):
        workflow_id = "ai-training.yml"
        inputs = {"exchange": req.exchange or "US"}
    elif wf in ("data-sync", "data_sync", "sync"):
        workflow_id = "data-sync.yml"
        inputs = {
            "exchange": req.exchange or "US",
            "days": str(req.days or 365),
            "update_prices": "true"
            if (req.updatePrices is None or req.updatePrices)
            else "false",
            "update_funds": "true" if (req.updateFunds or False) else "false",
            "unified_dates": "true" if (req.unified or False) else "false",
        }
    else:
        raise HTTPException(
            status_code=400,
            detail="Invalid workflow. Use 'ai-training' or 'data-sync'.",
        )

    try:
        # Parse the target datetime
        when_str = req.when
        target_dt = (
            datetime.fromisoformat(when_str.replace("Z", "+00:00"))
            if when_str
            else datetime.utcnow()
        )
        # If naive, treat as UTC
        if target_dt.tzinfo is None:
            target_dt = target_dt.replace(tzinfo=None)
            now_utc = datetime.utcnow()
            delay = max(0, (target_dt - now_utc).total_seconds())
        else:
            now_utc_ts = datetime.utcnow().timestamp()
            delay = max(0, target_dt.timestamp() - now_utc_ts)
    except Exception:
        raise HTTPException(
            status_code=400, detail="Invalid 'when' datetime format. Use ISO 8601."
        )

    url = f"https://api.github.com/repos/{owner}/{repo}/actions/workflows/{workflow_id}/dispatches"
    headers = {
        "Authorization": f"token {github_pat}",
        "Accept": "application/vnd.github.v3+json",
    }
    payload = {"ref": "main", "inputs": inputs}

    def _delayed_dispatch(wait_s: float, u: str, h: dict, p: dict):
        try:
            if wait_s > 0:
                time.sleep(wait_s)
            resp = requests.post(u, headers=h, json=p)
            if resp.status_code != 204:
                print(f"Schedule dispatch failed: {resp.status_code} - {resp.text}")
        except Exception as ex:
            print(f"Error during scheduled dispatch: {ex}")

    background_tasks.add_task(_delayed_dispatch, delay, url, headers, payload)
    return {"status": "scheduled", "workflow": workflow_id, "delay_seconds": int(delay)}


@router.post("/sync/schedule")
async def update_sync_schedule(req: ScheduleRequest):
    # This is a placeholder for updating the GHA YAML.
    # In a real scenario, this would involve git commit/push to the repo.
    # For now, we'll log it and return success for UI verification.
    print(
        f"Schedule update requested: {req.cron} (Window: {req.startTime} - {req.endTime})"
    )
    return {
        "status": "success",
        "message": "Schedule preference updated (Log recorded).",
    }


@router.post("/logos/download")
def trigger_logo_download(req: LogoDownloadRequest, background_tasks: BackgroundTasks):
    try:
        from api.download_logos import download_logos

        background_tasks.add_task(
            download_logos, exchange=req.exchange, country=req.country
        )
        return {"status": "success", "message": "Logo download started in background"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/cron/trigger")
async def trigger_cron(req: CronTriggerRequest, background_tasks: BackgroundTasks):
    _reload_env()
    secret = os.getenv("CRON_SECRET")
    if not secret or req.secret != secret:
        raise HTTPException(status_code=401, detail="Invalid cron secret")

    def _cron_worker(action, ex_target):
        try:
            from api.stock_ai import get_supabase_inventory, get_supabase_symbols

            exchanges = (
                [ex_target]
                if ex_target
                else [
                    i["exchange"]
                    for i in get_supabase_inventory()
                    if i["fund_count"] > 0
                ]
            )

            for ex in exchanges:
                print(f"CRON [{action}]: Processing {ex}")
                if action == "recalculate_technicals":
                    # We call the existing logic
                    from api.routers.admin import (
                        RecalculateTechRequest,
                        recalculate_indicators,
                    )

                    recalculate_indicators(
                        RecalculateTechRequest(symbols=[], exchange=ex),
                        background_tasks,
                    )
                elif action in ["update_prices", "update_funds"]:
                    syms = [s["symbol"] for s in get_supabase_symbols() if s.get("exchange", "").upper() == ex.upper()]
                    for chunk in _chunks(syms, 50):
                        from api.routers.admin import UpdateRequest, update_batch

                        update_batch(
                            UpdateRequest(
                                symbols=chunk,
                                updatePrices=(action == "update_prices"),
                                updateFundamentals=(action == "update_funds"),
                            ),
                            background_tasks,
                        )
                        time.sleep(1)
        except Exception as e:
            print(f"CRON Error: {e}")

    background_tasks.add_task(_cron_worker, req.action, req.exchange)
    return {
        "status": "success",
        "message": f"Cron action {req.action} started for {req.exchange or 'all exchanges'}",
    }


# Global in-memory cache for model metadata
# Key: absolute path of the model file
# Value: dict containing:
#   "mtime": float,
#   "size": int,
#   "metadata": dict
MODEL_METADATA_CACHE = {}


@router.get("/models/list")
def list_local_models():
    """List local model files from api/models directory, with optional metadata.

    Attempts to read basic metadata (num_features, num_parameters) when possible,
    but never fails the listing if a model cannot be loaded.
    """
    try:
        with _local_training_lock:
            is_training = bool(LOCAL_TRAINING_STATE.get("running"))
    except Exception:
        is_training = False

    try:
        import pickle

        from api.train_exchange_model import QuantitativeModelPipeline
    except Exception:
        pickle = None

    try:
        # 1. Determine the models directory path robustly for local and Vercel environments
        # Start with the path relative to this file
        base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        models_dir = os.path.join(base_dir, "models")

        # Fallback: check relative to current working directory (Vercel /var/task)
        if not os.path.exists(models_dir):
            models_dir = os.path.join(os.getcwd(), "api", "models")

        # 2. Check if the directory exists
        if not os.path.exists(models_dir):
            print(f"Warning: Models directory not found at {models_dir}")
            return {"models": [], "error": "Models directory not found on server"}

        models = []
        seen_pkls = set()
        for filename in os.listdir(models_dir):
            if filename.endswith(".pkl"):
                seen_pkls.add(filename)

        for filename in os.listdir(models_dir):
            is_pkl = filename.endswith(".pkl")
            is_card = filename.endswith(".pkl.model_card.json")

            if not is_pkl and not is_card:
                continue

            filepath = os.path.join(models_dir, filename)
            if not os.path.isfile(filepath):
                continue

            if is_card:
                pkl_name = filename.replace(".model_card.json", "")
                if pkl_name in seen_pkls:
                    continue
                # Pretend we are the pkl
                filename = pkl_name
                size_bytes = 0
                size_mb = 0.0
                stat = os.stat(filepath)
            else:
                stat = os.stat(filepath)
                size_bytes = stat.st_size
                size_mb = round(size_bytes / 1024 / 1024, 2)

            info = {
                "name": filename,
                "size_bytes": size_bytes,
                "size_mb": size_mb,
                "created_at": datetime.fromtimestamp(stat.st_ctime).isoformat(),
                "modified_at": datetime.fromtimestamp(stat.st_mtime).isoformat(),
                "type": "pkl",
            }

            # Check cache
            cache_key = filepath
            mtime = stat.st_mtime
            cached = MODEL_METADATA_CACHE.get(cache_key)
            if (
                cached
                and cached.get("mtime") == mtime
                and cached.get("size") == size_bytes
            ):
                info.update(cached.get("metadata", {}))
                models.append(info)
                continue

            # Best-effort metadata extraction
            model = None
            if is_pkl and pickle is not None and (not is_training):
                try:
                    # Optimize: if model_card.json exists, load it instead of the heavy pickle file
                    card_path = filepath + ".model_card.json"
                    if os.path.exists(card_path):
                        with open(card_path, "r", encoding="utf-8") as f:
                            card_data = json.load(f)
                        # Build a mock model dict to feed the rest of the parsing logic
                        if card_data.get("artifact_kind") == "meta_labeling_system":
                            preset = card_data.get("feature_preset")
                            feat_count = (
                                8
                                if preset == "core"
                                else (
                                    26
                                    if preset == "extended"
                                    else (36 if preset == "max" else 0)
                                )
                            )
                            model = {
                                "primary_model": {
                                    "exchange": card_data.get("exchange"),
                                    "featurePreset": preset,
                                    "trainingSamples": card_data.get(
                                        "training", {}
                                    ).get("training_samples"),
                                    "learning_rate": card_data.get("training", {}).get(
                                        "learning_rate"
                                    ),
                                    "target_pct": card_data.get("training", {}).get(
                                        "target_pct"
                                    ),
                                    "stop_loss_pct": card_data.get("training", {}).get(
                                        "stop_loss_pct"
                                    ),
                                    "look_forward_days": card_data.get(
                                        "training", {}
                                    ).get("look_forward_days"),
                                    "feature_names": ["dummy"] * feat_count
                                    if feat_count > 0
                                    else None,
                                    "n_estimators": card_data.get("training", {}).get(
                                        "n_estimators"
                                    ),
                                    "bestIteration": card_data.get("training", {}).get(
                                        "best_iteration"
                                    ),
                                },
                                "meta_model": True,
                                "meta_threshold": card_data.get("capabilities", {}).get(
                                    "meta_threshold"
                                ),
                                "training_stats": card_data.get("training", {}).get(
                                    "metrics", {}
                                ),
                            }
                        else:
                            model = card_data  # Best effort
                    else:
                        with open(filepath, "rb") as f:
                            model = pickle.load(f)
                except Exception:
                    pass
            elif is_card:
                try:
                    with open(filepath, "r", encoding="utf-8") as f:
                        card_data = json.load(f)
                        # Build a mock model dict to feed the rest of the parsing logic
                        if card_data.get("artifact_kind") == "meta_labeling_system":
                            preset = card_data.get("feature_preset")
                            feat_count = (
                                8
                                if preset == "core"
                                else (
                                    26
                                    if preset == "extended"
                                    else (36 if preset == "max" else 0)
                                )
                            )
                            model = {
                                "primary_model": {
                                    "exchange": card_data.get("exchange"),
                                    "featurePreset": preset,
                                    "trainingSamples": card_data.get(
                                        "training", {}
                                    ).get("training_samples"),
                                    "learning_rate": card_data.get("training", {}).get(
                                        "learning_rate"
                                    ),
                                    "target_pct": card_data.get("training", {}).get(
                                        "target_pct"
                                    ),
                                    "stop_loss_pct": card_data.get("training", {}).get(
                                        "stop_loss_pct"
                                    ),
                                    "look_forward_days": card_data.get(
                                        "training", {}
                                    ).get("look_forward_days"),
                                    "feature_names": ["dummy"] * feat_count
                                    if feat_count > 0
                                    else None,
                                    "n_estimators": card_data.get("training", {}).get(
                                        "n_estimators"
                                    ),
                                    "bestIteration": card_data.get("training", {}).get(
                                        "best_iteration"
                                    ),
                                },
                                "meta_model": True,
                                "meta_threshold": card_data.get("capabilities", {}).get(
                                    "meta_threshold"
                                ),
                                "training_stats": card_data.get("training", {}).get(
                                    "metrics", {}
                                ),
                            }
                        else:
                            model = card_data  # Best effort
                except Exception:
                    pass

            if model is not None:
                try:
                    is_meta_labeling_artifact = False

                    # Meta-labeling system artifact (2-stage) support
                    if isinstance(model, dict) and (
                        "primary_model" in model and "meta_model" in model
                    ):
                        info["model_type"] = "meta_labeling"
                        info["has_meta_labeling"] = True
                        is_meta_labeling_artifact = True
                        try:
                            pm = model.get("primary_model")
                            if isinstance(pm, dict):
                                ex = pm.get("exchange")
                                if isinstance(ex, str):
                                    info.setdefault("exchange", ex)
                                fp = pm.get("featurePreset")
                                if isinstance(fp, str):
                                    info.setdefault("featurePreset", fp)
                                ts = pm.get("trainingSamples")
                                if isinstance(ts, (int, float)):
                                    info.setdefault("trainingSamples", int(ts))

                                # Surface key card fields for the UI (same shape as non-meta artifacts)
                                feat_names = pm.get("feature_names")
                                if isinstance(feat_names, list):
                                    info.setdefault(
                                        "num_features", int(len(feat_names))
                                    )

                                lr = pm.get("learning_rate")
                                if isinstance(lr, (int, float)):
                                    info.setdefault("learning_rate", float(lr))

                                for k in (
                                    "target_pct",
                                    "stop_loss_pct",
                                    "look_forward_days",
                                ):
                                    v = pm.get(k)
                                    if isinstance(v, (int, float)):
                                        info.setdefault(
                                            k,
                                            float(v)
                                            if k != "look_forward_days"
                                            else int(v),
                                        )

                                # Tree count / capacity (prefer best iteration if present)
                                best_it = pm.get("bestIteration")
                                if isinstance(best_it, (int, float)):
                                    info.setdefault("bestIteration", int(best_it))
                                    info.setdefault("num_parameters", int(best_it))
                                else:
                                    ne = pm.get("n_estimators")
                                    if isinstance(ne, (int, float)):
                                        info.setdefault("num_parameters", int(ne))
                        except Exception:
                            pass

                        # Meta threshold is stored at the top-level of the artifact
                        try:
                            mt = model.get("meta_threshold")
                            if isinstance(mt, (int, float)):
                                info.setdefault("meta_threshold", float(mt))
                        except Exception:
                            pass

                        # Strategy params are also stored at the top-level of the artifact
                        try:
                            for k in (
                                "target_pct",
                                "stop_loss_pct",
                                "look_forward_days",
                                "learning_rate",
                            ):
                                v = model.get(k)
                                if isinstance(v, (int, float)):
                                    info.setdefault(
                                        k,
                                        float(v)
                                        if k != "look_forward_days"
                                        else int(v),
                                    )
                        except Exception:
                            pass

                        # Try to surface basic stats when present
                        try:
                            stats = model.get("training_stats")
                            if isinstance(stats, dict):
                                info["training_stats"] = stats
                        except Exception:
                            pass

                    # Lightweight artifact format (fast to load)
                    if (
                        (not is_meta_labeling_artifact)
                        and isinstance(model, dict)
                        and model.get("kind") == "lgbm_booster"
                    ):
                        nf = model.get("num_features")
                        nt = model.get("num_trees")
                        ne = model.get("n_estimators")
                        if isinstance(nf, (int, float)):
                            info["num_features"] = int(nf)
                        # Prefer n_estimators (what the user configured) as Params; fall back to num_trees
                        if isinstance(ne, (int, float)):
                            info["num_parameters"] = int(ne)
                        elif isinstance(nt, (int, float)):
                            info["num_parameters"] = int(nt)
                        ts = model.get("trainingSamples")
                        if isinstance(ts, (int, float)):
                            info["trainingSamples"] = int(ts)

                        # New fields
                        info["n_estimators"] = (
                            int(ne) if isinstance(ne, (int, float)) else None
                        )
                        info["num_trees"] = (
                            int(nt) if isinstance(nt, (int, float)) else None
                        )
                        info["learning_rate"] = model.get("learning_rate")
                        info["exchange"] = model.get("exchange")
                        info["featurePreset"] = model.get("featurePreset")
                        info["bestIteration"] = model.get("bestIteration")

                    # Council validator artifact (meta-model that approves/rejects BUYs)
                    if (
                        isinstance(model, dict)
                        and (model.get("kind") or "").strip().lower()
                        == "council_validator"
                    ):
                        info["model_type"] = "council_validator"
                        info["has_meta_labeling"] = False
                        try:
                            md = model.get("metadata") or {}
                            if isinstance(md, dict):
                                ex = md.get("exchange")
                                if isinstance(ex, str):
                                    info.setdefault("exchange", ex)
                                fp = md.get("feature_preset")
                                if isinstance(fp, str):
                                    info.setdefault("featurePreset", fp)
                                metrics = md.get("metrics")
                                if isinstance(metrics, dict):
                                    info["training_stats"] = metrics
                        except Exception:
                            pass

                        # Derived flags (fallback when no model card exists)
                        try:
                            feat_names = model.get("feature_names")
                            if not isinstance(feat_names, list):
                                feat_names = []
                            fund_cols = {
                                "marketCap",
                                "peRatio",
                                "eps",
                                "dividendYield",
                                "sector",
                                "industry",
                            }
                            info.setdefault(
                                "uses_fundamentals",
                                any((f in fund_cols) for f in feat_names),
                            )
                        except Exception:
                            pass
                        try:
                            ex = model.get("exchange")
                            if isinstance(ex, str) and ex.upper() == "EGX":
                                project_root = os.path.abspath(
                                    os.path.join(models_dir, "..", "..")
                                )
                                cand = os.path.join(
                                    project_root, "symbols_data", "EGX30-INDEX.json"
                                )
                                if os.path.exists(cand):
                                    info.setdefault("uses_exchange_index_json", True)
                                    info.setdefault(
                                        "exchange_index_json_path",
                                        "symbols_data/EGX30-INDEX.json",
                                    )
                        except Exception:
                            pass

                        # Add Sniper Strategy Params
                        info["target_pct"] = model.get("target_pct")
                        info["stop_loss_pct"] = model.get("stop_loss_pct")
                        info["look_forward_days"] = model.get("look_forward_days")

                        # Done; avoid deeper inspection
                        metadata_to_cache = {
                            k: v
                            for k, v in info.items()
                            if k
                            not in (
                                "name",
                                "size_bytes",
                                "size_mb",
                                "created_at",
                                "modified_at",
                                "type",
                            )
                        }
                        MODEL_METADATA_CACHE[cache_key] = {
                            "mtime": mtime,
                            "size": size_bytes,
                            "metadata": metadata_to_cache,
                        }
                        models.append(info)
                        continue

                    # sklearn-style models often expose n_features_in_
                    if is_meta_labeling_artifact:
                        num_features = None
                    else:
                        num_features = getattr(model, "n_features_in_", None)
                    if isinstance(num_features, (int, float)):
                        num_features = int(num_features)
                        info["num_features"] = num_features

                    # Estimate an interpretable "parameter" count. The goal here is not exact
                    # theoretical parameters, but a relative measure of model capacity so that
                    # models with different n_estimators show different sizes in the UI.
                    num_params = getattr(model, "n_parameters_", None)
                    if isinstance(num_params, (int, float)):
                        # Some estimators expose an explicit parameter count
                        info["num_parameters"] = int(num_params)
                    else:
                        # Special handling for tree ensembles such as LightGBM / RandomForest
                        cls_name = type(model).__name__.lower()
                        if (
                            "lgbm" in cls_name
                            or "gradientboost" in cls_name
                            or "forest" in cls_name
                        ):
                            # For tree ensembles, surface the effective number of trees so that
                            # changing n_estimators (and early stopping) is visible in the UI.
                            trees = getattr(model, "n_estimators_", None)
                            if not isinstance(trees, (int, float)):
                                trees = getattr(model, "n_estimators", None)

                            if isinstance(trees, (int, float)):
                                info["num_parameters"] = int(trees)
                        else:
                            # Linear-style models: fall back to coef_ size when present
                            coef = getattr(model, "coef_", None)
                            if hasattr(coef, "size"):
                                try:
                                    info["num_parameters"] = int(coef.size)
                                except Exception:
                                    pass
                            else:
                                # As a last resort, try feature_importances_ length for tree models.
                                # This is less informative (usually == num_features), so only used
                                # when nothing else is available.
                                import numpy as _np  # local import to avoid top-level dependency if missing

                                fi = getattr(model, "feature_importances_", None)
                                if fi is not None:
                                    try:
                                        arr = _np.asarray(fi)
                                        info["num_parameters"] = int(arr.size)
                                    except Exception:
                                        pass
                except Exception as meta_err:
                    # Metadata is optional; just log and continue
                    print(
                        f"Warning: failed to read metadata for model {filename}: {meta_err}"
                    )

            # Attach per-model metadata from sidecar JSON when available
            try:
                meta_path = os.path.join(models_dir, f"{filename}.meta.json")
                if os.path.exists(meta_path):
                    with open(meta_path, "r", encoding="utf-8") as mf:
                        meta = json.load(mf)
                    if isinstance(meta, dict):
                        ts = meta.get("trainingSamples")
                        if isinstance(ts, (int, float)):
                            info["trainingSamples"] = int(ts)
                        # Optionally surface other fields like exchange or featurePreset if useful later
                        ex = meta.get("exchange")
                        if isinstance(ex, str):
                            info.setdefault("exchange", ex)
                        fp = meta.get("featurePreset")
                        if isinstance(fp, str):
                            info.setdefault("featurePreset", fp)
                        lr = meta.get("learning_rate")
                        if lr is not None:
                            info.setdefault("learning_rate", lr)
            except Exception as meta_err:
                print(
                    f"Warning: failed to read per-model meta for {filename}: {meta_err}"
                )

            # Attach Model Card when available (generated by training pipeline)
            try:
                card_path = os.path.join(models_dir, f"{filename}.model_card.json")
                if os.path.exists(card_path):
                    with open(card_path, "r", encoding="utf-8") as cf:
                        card = json.load(cf)
                    if isinstance(card, dict):
                        di = (
                            card.get("data_inputs")
                            if isinstance(card.get("data_inputs"), dict)
                            else {}
                        )
                        caps = (
                            card.get("capabilities")
                            if isinstance(card.get("capabilities"), dict)
                            else {}
                        )

                        info["model_card"] = card
                        info["uses_exchange_index_json"] = bool(
                            di.get("uses_exchange_index_json")
                        )
                        info["exchange_index_json_path"] = di.get(
                            "exchange_index_json_path"
                        )
                        info["uses_fundamentals"] = bool(di.get("uses_fundamentals"))
                        info["fundamentals_loaded"] = bool(
                            di.get("fundamentals_loaded")
                        )
                        info["has_meta_labeling"] = bool(caps.get("has_meta_labeling"))

                        # Flatten Metrics for easier UI access
                        metrics = card.get("training", {}).get("metrics", {})
                        if isinstance(metrics, dict):
                            for m in ("precision", "recall", "f1", "auc"):
                                if m in metrics:
                                    info[m] = metrics[m]
            except Exception as card_err:
                print(f"Warning: failed to read model card for {filename}: {card_err}")

            # Cache the extracted metadata fields
            metadata_to_cache = {
                k: v
                for k, v in info.items()
                if k
                not in (
                    "name",
                    "size_bytes",
                    "size_mb",
                    "created_at",
                    "modified_at",
                    "type",
                )
            }
            MODEL_METADATA_CACHE[cache_key] = {
                "mtime": mtime,
                "size": size_bytes,
                "metadata": metadata_to_cache,
            }

            models.append(info)

        return {"models": sorted(models, key=lambda x: x["modified_at"], reverse=True)}
    except Exception as e:
        print(f"Error listing local models: {e}")
        return {"models": []}
    # HTTPException(status_code=500, detail=str(e))


@router.get("/models/{model_name}/info")
def get_model_info(model_name: str):
    """Get model info including parameters and features count."""
    try:
        if ".." in model_name or "/" in model_name or "\\" in model_name:
            raise HTTPException(status_code=400, detail="Invalid model name")

        if not model_name.endswith(".pkl"):
            raise HTTPException(status_code=400, detail="Only .pkl files supported")

        models_dir = os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", "models")
        )
        filepath = os.path.join(models_dir, model_name)

        if not os.path.abspath(filepath).startswith(models_dir):
            raise HTTPException(status_code=400, detail="Invalid model path")

        if not os.path.exists(filepath):
            raise HTTPException(status_code=404, detail="Model not found")

        import pickle

        from api.train_exchange_model import QuantitativeModelPipeline

        with open(filepath, "rb") as f:
            model = pickle.load(f)

        # Lightweight artifact format
        if isinstance(model, dict) and model.get("kind") == "lgbm_booster":
            features = model.get("feature_names")
            if not isinstance(features, list):
                features = []
            nf = model.get("num_features")
            nt = model.get("num_trees")
            ne = model.get("n_estimators")

            # Prefer num_trees for parameter count if it exists and looks realistic
            param_count = 0
            if isinstance(nt, (int, float)) and nt > 0:
                param_count = int(nt)
            elif isinstance(ne, (int, float)) and ne > 0:
                param_count = int(ne)

            info = {
                "name": model_name,
                "num_features": int(nf)
                if isinstance(nf, (int, float))
                else len(features),
                "num_parameters": param_count,
                "model_type": "lgbm_booster",
                "features": features,
            }

            # Optional metadata
            for k in (
                "exchange",
                "featurePreset",
                "trainingStrategy",
                "timestamp",
                "trainingSamples",
                "learning_rate",
            ):
                v = model.get(k)
                if v is not None:
                    info[k] = v

            return info

        # Extract model info
        info = {
            "name": model_name,
            "num_features": 0,
            "num_parameters": 0,
            "model_type": type(model).__name__,
            "features": [],
        }

        # Get number of features
        if hasattr(model, "n_features_in_"):
            info["num_features"] = int(model.n_features_in_)

        # Get feature names
        if hasattr(model, "feature_names_in_"):
            info["features"] = list(model.feature_names_in_)

        # Get number of parameters/estimators
        if hasattr(model, "n_estimators"):
            info["num_parameters"] = int(model.n_estimators)
        elif hasattr(model, "n_components_"):
            info["num_parameters"] = int(model.n_components_)
        elif hasattr(model, "get_params"):
            info["num_parameters"] = len(model.get_params())

        return info

    except HTTPException:
        raise
    except Exception as e:
        print(f"Error getting model info: {e}")
        raise HTTPException(status_code=500, detail=str(e))


def _delete_local_model(model_name: str):
    """Delete a local model file."""
    try:
        # Validate filename to prevent path traversal
        if ".." in model_name or "/" in model_name or "\\" in model_name:
            raise HTTPException(status_code=400, detail="Invalid model name")

        if not model_name.endswith(".pkl"):
            raise HTTPException(
                status_code=400, detail="Only .pkl files can be deleted"
            )

        models_dir = os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", "models")
        )
        filepath = os.path.join(models_dir, model_name)

        # Ensure the filepath is within models_dir
        if not os.path.abspath(filepath).startswith(models_dir):
            raise HTTPException(status_code=400, detail="Invalid model path")

        deleted_anything = False
        if os.path.exists(filepath):
            os.remove(filepath)
            deleted_anything = True

        # Delete corresponding card, meta, and features JSON files if they exist
        for suffix in (".model_card.json", ".meta.json", ".features.json"):
            sidepath = os.path.join(models_dir, f"{model_name}{suffix}")
            if os.path.exists(sidepath):
                try:
                    os.remove(sidepath)
                    deleted_anything = True
                except Exception:
                    pass

        if not deleted_anything:
            print(f"DEBUG: Model files for {model_name} were already deleted.")

        try:
            stock_ai._init_supabase()
            if stock_ai.supabase:
                try:

                    def _delete_backtest(sb):
                        return (
                            sb.table("scan_results")
                            .delete()
                            .eq("model_name", model_name)
                            .eq("source", "backtest")
                            .execute()
                        )

                    _supabase_read_with_retry(
                        _delete_backtest, table_name="scan_results"
                    )
                except Exception:
                    # Fallback if source column isn't present yet
                    def _delete_scan(sb):
                        return (
                            sb.table("scan_results")
                            .delete()
                            .eq("model_name", model_name)
                            .execute()
                        )

                    _supabase_read_with_retry(_delete_scan, table_name="scan_results")
        except Exception:
            pass

        return {"status": "success", "message": f"Model {model_name} deleted"}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/models/{model_name}")
def delete_local_model(model_name: str):
    return _delete_local_model(model_name)


@router.delete("/train/models/{model_name}")
def delete_local_model_from_train(model_name: str):
    return _delete_local_model(model_name)


class RenameModelRequest(BaseModel):
    new_name: str


def _rename_local_model(model_name: str, req: RenameModelRequest):
    """Rename a local model file and its corresponding model card."""
    try:
        # Validate filenames to prevent path traversal
        if ".." in model_name or "/" in model_name or "\\" in model_name:
            raise HTTPException(status_code=400, detail="Invalid model name")

        new_name = req.new_name
        if ".." in new_name or "/" in new_name or "\\" in new_name:
            raise HTTPException(status_code=400, detail="Invalid new model name")

        if not model_name.endswith(".pkl") or not new_name.endswith(".pkl"):
            raise HTTPException(
                status_code=400, detail="Model names must end with .pkl"
            )

        models_dir = os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", "models")
        )
        # Fallback to absolute cwd-based path if needed
        if not os.path.exists(models_dir):
            models_dir = os.path.join(os.getcwd(), "api", "models")

        old_filepath = os.path.join(models_dir, model_name)
        new_filepath = os.path.join(models_dir, new_name)

        # Ensure the filepaths are within models_dir
        if not os.path.abspath(old_filepath).startswith(
            models_dir
        ) or not os.path.abspath(new_filepath).startswith(models_dir):
            raise HTTPException(status_code=400, detail="Invalid model path")

        if not os.path.exists(old_filepath):
            raise HTTPException(status_code=404, detail="Model not found")

        if os.path.exists(new_filepath):
            raise HTTPException(
                status_code=409, detail="A model with the new name already exists"
            )

        # Rename the main .pkl file
        os.rename(old_filepath, new_filepath)

        # Rename corresponding model card if it exists
        old_card_path = os.path.join(models_dir, f"{model_name}.model_card.json")
        new_card_path = os.path.join(models_dir, f"{new_name}.model_card.json")
        if os.path.exists(old_card_path):
            try:
                os.rename(old_card_path, new_card_path)
                # Also edit the model name INSIDE the model card JSON
                with open(new_card_path, "r", encoding="utf-8") as f:
                    card_data = json.load(f)
                if isinstance(card_data, dict):
                    card_data["model_name"] = new_name
                    with open(new_card_path, "w", encoding="utf-8") as f:
                        json.dump(card_data, f, ensure_ascii=False, indent=2)
            except Exception as e:
                print(f"Warning: failed to update model name inside card JSON: {e}")

        # Rename meta.json file if it exists
        old_meta_path = os.path.join(models_dir, f"{model_name}.meta.json")
        new_meta_path = os.path.join(models_dir, f"{new_name}.meta.json")
        if os.path.exists(old_meta_path):
            try:
                os.rename(old_meta_path, new_meta_path)
            except Exception:
                pass

        # Rename features.json file if it exists
        old_features_path = os.path.join(models_dir, f"{model_name}.features.json")
        new_features_path = os.path.join(models_dir, f"{new_name}.features.json")
        if os.path.exists(old_features_path):
            try:
                os.rename(old_features_path, new_features_path)
            except Exception:
                pass

        try:
            stock_ai._init_supabase()
            if stock_ai.supabase:

                def _update_scan_results(sb):
                    return (
                        sb.table("scan_results")
                        .update({"model_name": new_name})
                        .eq("model_name", model_name)
                        .execute()
                    )

                _supabase_read_with_retry(
                    _update_scan_results, table_name="scan_results"
                )

                def _update_backtests(sb):
                    return (
                        sb.table("backtests")
                        .update({"model_name": new_name})
                        .eq("model_name", model_name)
                        .execute()
                    )

                _supabase_read_with_retry(_update_backtests, table_name="backtests")
        except Exception as e:
            print(f"Warning: failed to update Supabase records: {e}")

        # Update local backtest JSON files in backtests_local
        try:
            project_root = os.path.abspath(
                os.path.join(os.path.dirname(__file__), "..")
            )
            backtests_local_dir = os.path.join(project_root, "backtests_local")
            if os.path.exists(backtests_local_dir):
                old_clean = model_name.replace(" ", "_")
                new_clean = new_name.replace(" ", "_")
                for filename in os.listdir(backtests_local_dir):
                    if old_clean in filename or model_name in filename:
                        filepath = os.path.join(backtests_local_dir, filename)
                        updated_content = None
                        try:
                            with open(filepath, "r", encoding="utf-8") as f:
                                data = json.load(f)
                            if isinstance(data, dict):
                                changed = False
                                if data.get("model") == model_name:
                                    data["model"] = new_name
                                    changed = True
                                if data.get("model_name") == model_name:
                                    data["model_name"] = new_name
                                    changed = True
                                if "result" in data and isinstance(
                                    data["result"], dict
                                ):
                                    if data["result"].get("model_name") == model_name:
                                        data["result"]["model_name"] = new_name
                                        changed = True
                                if changed:
                                    updated_content = data
                        except Exception as json_err:
                            print(
                                f"Warning: failed to read/parse local backtest file {filename}: {json_err}"
                            )

                        if updated_content is not None:
                            try:
                                with open(filepath, "w", encoding="utf-8") as f:
                                    json.dump(
                                        updated_content, f, ensure_ascii=False, indent=2
                                    )
                            except Exception as write_err:
                                print(
                                    f"Warning: failed to write back local backtest file {filename}: {write_err}"
                                )

                        # Rename the file itself
                        new_filename = filename.replace(old_clean, new_clean).replace(
                            model_name, new_name
                        )
                        new_filepath = os.path.join(backtests_local_dir, new_filename)
                        if filepath != new_filepath and not os.path.exists(
                            new_filepath
                        ):
                            try:
                                os.rename(filepath, new_filepath)
                            except Exception as rename_err:
                                print(
                                    f"Warning: failed to rename local backtest file {filename}: {rename_err}"
                                )
        except Exception as e:
            print(f"Warning: failed to update local backtest files: {e}")

        return {"status": "success", "message": f"Model renamed to {new_name}"}

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/models/{model_name}/rename")
def rename_local_model(model_name: str, req: RenameModelRequest):
    return _rename_local_model(model_name, req)


@router.post("/train/models/{model_name}/rename")
def rename_local_model_from_train(model_name: str, req: RenameModelRequest):
    return _rename_local_model(model_name, req)


@router.post("/ai-brain/simulate")
def simulate_ai_decision(req: AISimulateRequest):
    try:
        models_dir = os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", "models")
        )
        model_path = os.path.join(models_dir, req.modelName)
        if not os.path.exists(model_path):
            raise HTTPException(
                status_code=404, detail=f"Model not found: {req.modelName}"
            )

        from api.ai_brain_visualizer import AIBrainVisualizer

        visualizer = AIBrainVisualizer(model_path)
        result = visualizer.simulate_decision(req.featureValues)

        if "error" in result:
            raise HTTPException(status_code=400, detail=result["error"])
        return result
    except HTTPException:
        raise
    except Exception as e:
        print(f"Simulation error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/ai-brain/heatmap")
def get_ai_heatmap(req: AIHeatmapRequest):
    try:
        models_dir = os.path.abspath(
            os.path.join(os.path.dirname(__file__), "..", "models")
        )
        model_path = os.path.join(models_dir, req.modelName)
        if not os.path.exists(model_path):
            raise HTTPException(
                status_code=404, detail=f"Model not found: {req.modelName}"
            )

        from api.ai_brain_visualizer import AIBrainVisualizer

        visualizer = AIBrainVisualizer(model_path)
        result = visualizer.generate_heatmap(
            req.featureX, req.featureY, req.fixedValues, req.gridRes
        )

        if "error" in result:
            raise HTTPException(status_code=400, detail=result["error"])
        return result
    except HTTPException:
        raise
    except Exception as e:
        print(f"Heatmap error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/ai-brain/symbol-data/{symbol}")
def get_ai_brain_symbol_data(symbol: str):
    """Fetches latest indicators for a symbol from Supabase for AI Brain simulation."""
    try:
        _init_supabase()
        if not stock_ai.supabase:
            raise HTTPException(status_code=500, detail="Supabase not initialized")

        # Fetch enough data for indicators (at least 201 days for SMA_200)
        def _fetch_prices(sb):
            return (
                sb.table("stock_prices")
                .select("*")
                .eq("symbol", symbol)
                .order("date", desc=True)
                .limit(250)
                .execute()
            )

        res = _supabase_read_with_retry(_fetch_prices, table_name="stock_prices")

        if not res.data:
            raise HTTPException(
                status_code=404, detail=f"No data found for symbol: {symbol}"
            )

        df = pd.DataFrame(res.data)
        df["date"] = pd.to_datetime(df["date"])
        df = df.sort_values("date")

        # Calculate indicators
        from api.train_exchange_model import (
            add_massive_features,
            add_technical_indicators,
        )

        df = add_technical_indicators(df)
        df = add_massive_features(df)

        # Get latest row
        latest = df.iloc[-1].to_dict()

        # Clean up JSON serializable
        clean_data = {}
        for k, v in latest.items():
            if isinstance(v, (int, float, np.integer, np.floating)):
                if np.isnan(v) or np.isinf(v):
                    clean_data[k] = 0.0
                else:
                    clean_data[k] = float(v)
            elif isinstance(v, (datetime, pd.Timestamp)):
                clean_data[k] = v.isoformat()
            else:
                clean_data[k] = v

        return clean_data
    except HTTPException:
        raise
    except Exception as e:
        print(f"Error fetching symbol data: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/eodhd-quota")
def read_eodhd_quota():
    """Administrator-only, zero API-call account allowance check.

    Never exposes the API token or unrelated account/profile fields.
    """
    from api.egx_inventory import fetch_eodhd_quota
    token = os.getenv("EODHD_API_KEY") or os.getenv("EODHD_API_TOKEN")
    return JSONResponse(fetch_eodhd_quota(token), headers={"Cache-Control": "private, no-store"})


@router.post("/update-symbols-inventory")
async def update_symbols_inventory(
    background_tasks: BackgroundTasks, country: Optional[str] = None
):
    """
    Fetch latest exchange list and symbols inventory from EODHD.
    Updates files in symbols_data.
    """
    api_key = os.getenv("EODHD_API_KEY")
    if not api_key:
        raise HTTPException(status_code=500, detail="EODHD_API_KEY not set")

    def _inventory_worker():
        base_dir = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "..",
            "symbols_data",
        )
        os.makedirs(base_dir, exist_ok=True)

        def _cleanup_old_files(prefix: str):
            """Delete old files with the same prefix to prevent duplicates."""
            try:
                for f in os.listdir(base_dir):
                    if (
                        f.startswith(prefix)
                        and f.endswith(".json")
                        and "_all_symbols_" in f
                    ):
                        os.remove(os.path.join(base_dir, f))
                # Also cleanup summary if updating global
                if prefix in ["country_summary", "all_symbols_by_country"]:
                    for f in os.listdir(base_dir):
                        if f.startswith(prefix) and f.endswith(".json"):
                            os.remove(os.path.join(base_dir, f))
            except Exception as e:
                print(f"Cleanup error for {prefix}: {e}")

        try:
            # 1. Fetch Exchange List
            url = f"https://eodhd.com/api/exchanges-list/?api_token={api_key}&fmt=json"
            print(f"Fetching exchange list from EODHD...")
            import urllib.request

            with urllib.request.urlopen(url, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))

            # Save raw exchange list (always overwrite or cleanup)
            ex_list_path = os.path.join(base_dir, "exchanges_list.json")
            with open(ex_list_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)

            # 2. Process into a country summary
            from api.symbols_local import load_country_summary

            country_summary = load_country_summary() or {}
            all_symbols = []  # This will be the new global list if full update

            is_full_update = country is None
            target_country = country.strip() if country else None

            # Major exchanges to fetch by default in full update
            major_exchanges = (
                ["US", "EGX", "LSE", "TO", "V", "PA", "F", "MI"]
                if is_full_update
                else []
            )

            for ex in data:
                c_name = ex.get("Country", "Unknown")
                ex_code = ex.get("Code", "")

                # Filter logic
                should_fetch = False
                if not is_full_update:
                    if target_country and c_name.lower() == target_country.lower():
                        should_fetch = True
                elif ex_code in major_exchanges:
                    should_fetch = True

                if should_fetch:
                    try:
                        sym_url = f"https://eodhd.com/api/exchange-symbol-list/{ex_code}?api_token={api_key}&fmt=json"
                        if c_name.lower() == 'egypt':
                            sym_url += "&delisted=0"
                        print(f"Fetching symbol list for {ex_code} ({c_name})...")
                        with urllib.request.urlopen(sym_url, timeout=60) as sresp:
                            syms = json.loads(sresp.read().decode("utf-8"))

                            # Normalization: Map 'Code' to 'Symbol' for legacy compatibility
                            normalized_syms = []
                            for s in syms:
                                n = {
                                    "Symbol": s.get("Code"),
                                    "Name": s.get("Name"),
                                    "Exchange": ex_code,
                                    "Country": c_name,
                                    "Type": s.get("Type"),
                                    "Currency": s.get("Currency"),
                                    "Isin": s.get("Isin"),
                                }
                                normalized_syms.append(n)

                            if c_name.lower() == 'egypt':
                                from api.egx_inventory import refresh_egx_inventory
                                from api.daily_bot_run import _mark_non_listed_egx_symbols
                                stock_ai._init_supabase()
                                if stock_ai.supabase is None:
                                    print("[INVENTORY] Durable listing storage unavailable; existing inventory retained")
                                    continue
                                inv_ok, inv_symbols, inv_message = refresh_egx_inventory(base_dir, rows=syms, client=stock_ai.supabase)
                                if not inv_ok:
                                    print(inv_message)
                                    continue
                                mark_ok, mark_message, _ = _mark_non_listed_egx_symbols(inv_symbols)
                                if not mark_ok:
                                    print("[INVENTORY] Listing flags failed to reconcile; check before publication")
                                    continue
                            else:
                                # Other country inventories keep their existing naming convention.
                                _cleanup_old_files(f"{c_name}_all_symbols")
                                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                                ex_file = os.path.join(base_dir, f"{c_name}_all_symbols_{timestamp}.json")
                                with open(ex_file, "w", encoding="utf-8") as f:
                                    json.dump(normalized_syms, f, indent=2)

                            # Update counts in summary
                            if c_name not in country_summary:
                                country_summary[c_name] = {
                                    "TotalSymbols": 0,
                                    "Exchanges": {},
                                }

                            ex_count = len(normalized_syms)
                            # Reset count for this specific exchange to avoid double counting if partial update
                            old_ex_count = country_summary[c_name]["Exchanges"].get(
                                ex_code, 0
                            )
                            country_summary[c_name]["Exchanges"][ex_code] = ex_count
                            country_summary[c_name]["TotalSymbols"] = (
                                country_summary[c_name]["TotalSymbols"]
                                - old_ex_count
                                + ex_count
                            )

                            if is_full_update:
                                all_symbols.extend(normalized_syms)

                    except Exception as e:
                        print(f"Error fetching symbols for {ex_code}: {e}")

            # 3. Save Summary Files (Only in full update or to persist summary changes)
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

            _cleanup_old_files("country_summary")
            summary_path = os.path.join(base_dir, f"country_summary_{timestamp}.json")
            with open(summary_path, "w", encoding="utf-8") as f:
                json.dump(country_summary, f, indent=2)

            if is_full_update:
                _cleanup_old_files("all_symbols_by_country")
                all_syms_path = os.path.join(
                    base_dir, f"all_symbols_by_country_{timestamp}.json"
                )
                with open(all_syms_path, "w", encoding="utf-8") as f:
                    json.dump(all_symbols, f, indent=2)

            print("Symbol inventory update complete.")

        except Exception as e:
            print(f"Error updating symbol inventory: {e}")

    background_tasks.add_task(_inventory_worker)
    return {
        "status": "success",
        "message": f"Inventory update {'for ' + country if country else 'started'} in background",
    }


# --- ADAPTIVE LEARNING ENDPOINTS ---


class RetrainRequest(BaseModel):
    exchange: str = "EGX"
    lookback_days: int = 30
    model_name: Optional[str] = None


class UpdateActualsRequest(BaseModel):
    exchange: str = "EGX"
    look_forward_days: int = 20
    model_name: Optional[str] = None


@router.post("/train/adaptive/update-actuals")
def admin_update_actuals(req: UpdateActualsRequest, background_tasks: BackgroundTasks):
    def _task():
        # Signal start
        with _local_training_lock:
            LOCAL_TRAINING_STATE["running"] = True
            LOCAL_TRAINING_STATE["exchange"] = req.exchange
            LOCAL_TRAINING_STATE["last_message"] = (
                f"Updating actuals for {req.exchange}..."
            )
            LOCAL_TRAINING_STATE["started_at"] = datetime.utcnow().isoformat()
            LOCAL_TRAINING_STATE["error"] = None

        def _log_cb(msg):
            with _local_training_lock:
                LOCAL_TRAINING_STATE["last_message"] = str(msg)
                # Keep history for frontend if needed, but last_message is what updates the live log quickly
                # The frontend appends to its own list based on polling/stream
                LOCAL_TRAINING_STATE["version"] = (
                    int(LOCAL_TRAINING_STATE.get("version") or 0) + 1
                )
                LOCAL_TRAINING_STATE["last_update"] = datetime.utcnow().isoformat()

        try:
            _log_cb(f"Updating actuals for {req.exchange}...")
            # If model_name is provided, we might want to filter or use specific target_pct/look_forward
            # For now, we use standard logic but pass the name for potential future filtering
            update_actuals_logic(
                req.exchange, look_forward_days=req.look_forward_days, log_cb=_log_cb
            )
            _log_cb(f"Actuals updated for {req.exchange}")

        except Exception as e:
            print(f"Update actuals failed: {e}")
            with _local_training_lock:
                LOCAL_TRAINING_STATE["error"] = str(e)
                LOCAL_TRAINING_STATE["last_message"] = f"Update actuals failed: {e}"
        finally:
            with _local_training_lock:
                LOCAL_TRAINING_STATE["running"] = False
                LOCAL_TRAINING_STATE["completed_at"] = datetime.utcnow().isoformat()

    background_tasks.add_task(_task)
    return {"status": "queued", "message": "Updating actuals..."}


@router.post("/train/adaptive/retrain")
def admin_retrain_adaptive(req: RetrainRequest, background_tasks: BackgroundTasks):
    def _task():
        with _local_training_lock:
            LOCAL_TRAINING_STATE["running"] = True
            LOCAL_TRAINING_STATE["exchange"] = req.exchange
            LOCAL_TRAINING_STATE["last_message"] = (
                f"Starting adaptive retraining for {req.exchange}..."
            )
            LOCAL_TRAINING_STATE["started_at"] = datetime.utcnow().isoformat()
            LOCAL_TRAINING_STATE["error"] = None

        def _log_cb(msg):
            with _local_training_lock:
                LOCAL_TRAINING_STATE["last_message"] = str(msg)
                LOCAL_TRAINING_STATE["version"] = (
                    int(LOCAL_TRAINING_STATE.get("version") or 0) + 1
                )
                LOCAL_TRAINING_STATE["last_update"] = datetime.utcnow().isoformat()

        try:
            _log_cb(
                {
                    "phase": "adaptive_starting",
                    "message": f"Initializing retraining for {req.exchange}...",
                }
            )
            # Load current model
            # If model_name is set, load that specific picker, otherwise fallback to default
            target_model_name = req.model_name or f"model_{req.exchange}.pkl"

            learner = ActiveLearner(req.exchange, log_cb=_log_cb)
            # Override learner model if specific one requested
            if req.model_name:
                import joblib

                base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
                specific_path = os.path.join(base_dir, "models", req.model_name)
                if os.path.exists(specific_path):
                    _log_cb(f"Loading specific model: {req.model_name}")
                    learner.model = joblib.load(specific_path)

            current_model = learner.model
            if not current_model:
                _log_cb(f"No existing model {target_model_name} to retrain.")
                return

            retrainer = ManualRetrainer(req.exchange, log_cb=_log_cb)
            _log_cb(
                {
                    "phase": "adaptive_verifying",
                    "message": f"Fetching mistakes for {target_model_name}...",
                }
            )
            mistakes = retrainer.fetch_mistakes(
                req.lookback_days, model_name=req.model_name
            )
            if not mistakes:
                _log_cb(
                    f"No recent mistakes found for {target_model_name} to retrain on."
                )
                return

            _log_cb(f"Found {len(mistakes)} mistakes to learn from.")

            new_model = retrainer.retrain_on_mistakes(current_model, mistakes)

            # Save back to same path
            base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            models_dir = os.path.join(base_dir, "models")
            os.makedirs(models_dir, exist_ok=True)
            model_path = os.path.join(models_dir, target_model_name)

            # Backup
            if os.path.exists(model_path):
                backup_path = model_path + ".bak"
                try:
                    import shutil

                    shutil.copy2(model_path, backup_path)
                except:
                    pass

            import joblib

            joblib.dump(new_model, model_path)
            _log_cb(f"Retrained model saved to {target_model_name}")

        except Exception as e:
            print(f"Manual retraining failed: {e}")
            with _local_training_lock:
                LOCAL_TRAINING_STATE["error"] = str(e)
                LOCAL_TRAINING_STATE["last_message"] = f"Retraining failed: {e}"
        finally:
            with _local_training_lock:
                LOCAL_TRAINING_STATE["running"] = False
                LOCAL_TRAINING_STATE["completed_at"] = datetime.utcnow().isoformat()

    background_tasks.add_task(_task)
    return {"status": "queued", "message": "Retraining started..."}


@router.get("/train/adaptive/stats")
def get_adaptive_stats(exchange: str = "EGX", model_name: Optional[str] = None):
    _init_supabase()
    if not stock_ai.supabase:
        return {"total_logs": 0, "pending": 0, "mistakes_recent": 0}

    try:
        # Pending verification
        def _fetch_pending(sb):
            q_p = (
                sb.table("scan_results")
                .select("id", count="exact")
                .eq("exchange", exchange)
                .eq("status", "open")
            )
            if model_name:
                q_p = q_p.eq("model_name", model_name)
            return q_p.execute()

        p = _supabase_read_with_retry(_fetch_pending, table_name="scan_results")
        pending_count = p.count or 0

        # Total
        def _fetch_total(sb):
            q_t = (
                sb.table("scan_results")
                .select("id", count="exact")
                .eq("exchange", exchange)
            )
            if model_name:
                q_t = q_t.eq("model_name", model_name)
            return q_t.execute()

        t = _supabase_read_with_retry(_fetch_total, table_name="scan_results")
        total_count = t.count or 0

        return {
            "total_logs": total_count,
            "pending": pending_count,
        }
    except Exception as e:
        print(f"Error fetching stats: {e}")
        return {"total_logs": 0, "pending": 0, "error": str(e)}


@router.get("/train/adaptive/results")
def get_adaptive_results(
    exchange: str = "EGX", model_name: Optional[str] = None, limit: int = 20
):
    _init_supabase()
    if not stock_ai.supabase:
        return []
    try:

        def _fetch_results(sb):
            query = (
                sb.table("scan_results")
                .select("symbol, prediction, status, entry_price, date, created_at, model_name, model_version")
                .eq("exchange", exchange)
                .not_.eq("status", "open")
                .order("created_at", desc=True)
                .limit(limit)
            )

            if model_name:
                query = query.eq("model_name", model_name)
            return query.execute()

        res = _supabase_read_with_retry(_fetch_results, table_name="scan_results")
        return res.data
    except Exception as e:
        print(f"Error fetching results: {e}")
        return []


# ─── Daily Job Scheduler Endpoints ────────────────────────────────────

@router.get("/daily-jobs/history")
def get_daily_job_history(
    limit: int = Query(20, description="عدد السجلات"),
    job_type: Optional[str] = Query("daily_bot", description="نوع المهمة")
):
    try:
        _init_supabase()
        def _parse_steps(value):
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

        res = (
            stock_ai.supabase.table("daily_job_runs")
            .select("*")
            .eq("job_type", job_type)
            .order("started_at", desc=True)
            .limit(limit)
            .execute()
        )
        data = res.data or []
        for row in data:
            row["steps"] = _parse_steps(row.get("steps"))
            from api.daily_job_outcome import summarise_daily_steps, effective_daily_steps
            row.update(summarise_daily_steps(row["steps"]))
            row["effective_steps"] = effective_daily_steps(row["steps"])
        return {"status": "success", "total": len(data), "runs": data}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/daily-jobs/status")
def get_daily_job_status():
    try:
        _init_supabase()
        res = (
            stock_ai.supabase.table("daily_job_runs")
            .select("*")
            .eq("job_type", "daily_bot")
            .order("started_at", desc=True)
            .limit(1)
            .execute()
        )
        latest = (res.data or [None])[0]
        if latest:
            steps = latest.get("steps")
            if isinstance(steps, list):
                latest["steps"] = steps
            elif isinstance(steps, dict):
                latest["steps"] = [steps]
            elif isinstance(steps, str):
                try:
                    parsed = json.loads(steps)
                    latest["steps"] = parsed if isinstance(parsed, list) else ([parsed] if isinstance(parsed, dict) else [])
                except Exception:
                    latest["steps"] = []
            else:
                latest["steps"] = []
            from api.daily_job_outcome import summarise_daily_steps, effective_daily_steps
            latest.update(summarise_daily_steps(latest["steps"]))
            latest["effective_steps"] = effective_daily_steps(latest["steps"])
        return {"status": "success", "latest_run": latest}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/daily-jobs/trigger")
async def trigger_daily_job(
    background_tasks: BackgroundTasks,
    skip_sync: bool = Query(False, description="تخطي مزامنة الأسعار"),
    authorization: Optional[str] = Header(default=None),
):
    try:
        cron_secret = os.getenv("CRON_SECRET", "").strip()
        if authorization and cron_secret:
            provided = authorization.removeprefix("Bearer ").strip()
            if provided != cron_secret:
                raise HTTPException(status_code=401, detail="Invalid cron secret")
        from api.daily_bot_run import run_daily_job
        import uuid
        job_id = str(uuid.uuid4())

        async def _tracked_run():
            try:
                await run_daily_job(skip_sync=skip_sync, trigger="manual")
            except Exception as e:
                print(f"[DAILY-JOB-API] Manual trigger failed: {e}")

        background_tasks.add_task(_tracked_run)
        return {
            "status": "started",
            "job_id": job_id,
            "message": "Daily bot job has been started in the background."
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/daily-jobs/schedule")
def get_daily_job_schedule():
    try:
        from api.daily_job_scheduler import get_scheduler_state
        return get_scheduler_state()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/daily-jobs/schedule")
def update_daily_job_schedule(payload: dict):
    try:
        from api.daily_job_scheduler import update_scheduler_config
        return update_scheduler_config(payload)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/daily-jobs/recommendations-status")
def get_telegram_recommendations_status():
    try:
        from api.stock_ai import supabase
        # Fetch the telegram_recommendations_sent cache
        cache_res = supabase.table("market_cache").select("payload").eq("cache_key", "telegram_recommendations_sent").maybe_single().execute()
        sent_dates = []
        if cache_res.data and cache_res.data.get("payload"):
            sent_dates = cache_res.data["payload"].get("sent_dates", [])
        
        today_str = datetime.now().strftime("%Y-%m-%d")
        is_sent = today_str in sent_dates
        
        # Fetch today's recommendations (status = open, created in the last 24h)
        today_start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        recs_res = supabase.table("scan_results").select("symbol, name, last_close, target_price, stop_loss, precision, exchange, created_at").eq("status", "open").or_("model_name.is.null,model_name.neq.manual_reviewed").gte("created_at", today_start).order("precision", desc=True).limit(10).execute()
        
        # Query total profiles with linked telegram_chat_id
        subscriber_count = 0
        try:
            prof_res = supabase.table("profiles").select("id", count="exact").not_.is_("telegram_chat_id", "null").neq("telegram_chat_id", "").execute()
            subscriber_count = prof_res.count if hasattr(prof_res, "count") else len(prof_res.data or [])
        except Exception as sub_err:
            print(f"[RECS_STATUS] Failed to count telegram subscribers: {sub_err}")
            
        return {
            "is_sent": is_sent,
            "date": today_str,
            "sent_dates": sent_dates,
            "recommendations": recs_res.data or [],
            "subscriber_count": subscriber_count
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/daily-jobs/send-telegram-recommendations")
def send_telegram_recommendations():
    try:
        from api.stock_ai import supabase
        from api.daily_bot_run import (
            _build_daily_recommendations_message,
            _notify_central_telegram,
            _telegram_recommendation_writes_enabled,
        )
        if not _telegram_recommendation_writes_enabled():
            return {"status": "blocked_read_only", "message": "Telegram recommendation delivery is read-only/disabled."}

        cairo_now = datetime.now(ZoneInfo("Africa/Cairo"))
        today_start = cairo_now.replace(hour=0, minute=0, second=0, microsecond=0)
        tomorrow_start = today_start + timedelta(days=1)
        recs_res = (
            supabase.table("scan_results")
            .select("id,batch_id,symbol,exchange,name,entry_price,target_price,stop_loss,last_close,precision,status,created_at,top_reasons")
            .eq("status", "open")
            .or_("model_name.is.null,model_name.neq.manual_reviewed")
            .gte("created_at", today_start.astimezone(timezone.utc).isoformat())
            .lt("created_at", tomorrow_start.astimezone(timezone.utc).isoformat())
            .order("created_at")
            .limit(10)
            .execute()
        )
        
        recs = recs_res.data or []
        if not recs:
            return {"status": "skipped", "message": "No recommendations generated today to send."}
            
        web_origin = get_web_origin()
        current_date = cairo_now.strftime("%Y-%m-%d")
        message = _build_daily_recommendations_message(
            recs,
            current_date,
            web_origin,
        )
        delivered = _notify_central_telegram(message, "daily_recommendations_manual")
        from api.daily_bot_run import _add_medium_delivery, _telegram_receipts_with_ids
        receipts = _telegram_receipts_with_ids(delivered)
        if not delivered or not receipts:
            return {"status": "unconfirmed", "message": "No full Telegram receipt; check the channel before retrying."}

        cache_res = supabase.table("market_cache").select("payload").eq("cache_key", "telegram_recommendations_sent").maybe_single().execute()
        payload = cache_res.data["payload"] if (cache_res.data and cache_res.data.get("payload")) else {"sent_dates": []}
        _add_medium_delivery(payload, current_date, recs, receipts, manual=True)
        supabase.table("market_cache").upsert({
            "cache_key": "telegram_recommendations_sent",
            "country": "Egypt",
            "payload": payload,
            "computed_at": datetime.now(timezone.utc).isoformat()
        }).execute()
            
        return {"status": "success", "message": "Recommendations sent to subscribers successfully."}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ─── Telegram Dispatch Endpoints ───────────────────────────────────────

@router.get("/telegram-dispatch/preview")
def get_telegram_dispatch_preview(type: str = "recommendations"):
    try:
        import datetime as dt
        from api.stock_ai import supabase
        
        if type == "recommendations":
            from api.daily_bot_run import _build_daily_recommendations_message

            cairo_now = dt.datetime.now(ZoneInfo("Africa/Cairo"))
            today_start = cairo_now.replace(hour=0, minute=0, second=0, microsecond=0)
            tomorrow_start = today_start + dt.timedelta(days=1)
            current_date = cairo_now.strftime("%Y-%m-%d")
            res = (
                supabase.table("scan_results")
                .select("id,batch_id,symbol,exchange,name,entry_price,target_price,stop_loss,last_close,precision,status,created_at,top_reasons")
                .eq("status", "open")
                .or_("model_name.is.null,model_name.neq.manual_reviewed")
                .gte("created_at", today_start.astimezone(timezone.utc).isoformat())
                .lt("created_at", tomorrow_start.astimezone(timezone.utc).isoformat())
                .order("created_at")
                .limit(10)
                .execute()
            )
            today_recs = res.data or []
            if not today_recs:
                return {"preview": "لا توجد توصيات جديدة محفوظة اليوم.", "count": 0}

            web_origin = get_web_origin()
            preview = _build_daily_recommendations_message(
                today_recs,
                current_date,
                web_origin,
            )
            return {"preview": preview, "count": len(today_recs)}
            
        elif type == "weekly_report":
            import datetime as dt
            from api.stock_ai import supabase
            
            seven_days_ago = (dt.datetime.utcnow() - dt.timedelta(days=7)).isoformat()
            
            # Fetch closed recommendations in last 7 days
            res = (
                supabase.table("scan_results")
                .select("symbol, exchange, entry_price, exit_price, profit_loss_pct, status, updated_at")
                .in_("status", ["win", "loss"])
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
                sorted_recs = sorted(closed_recs, key=lambda x: float(x.get("profit_loss_pct") or 0.0))
                worst_trade = sorted_recs[0]
                best_trade = sorted_recs[-1]
                
            # Fetch current active/open recommendations (top 5 by creation date or precision)
            open_res = (
                supabase.table("scan_results")
                .select("symbol, exchange, entry_price, last_close, profit_loss_pct, precision, created_at")
                .eq("status", "open")
                .or_("model_name.is.null,model_name.neq.manual_reviewed")
                .order("created_at", desc=True)
                .limit(5)
                .execute()
            )
            open_recs = open_res.data or []
            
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
            
            best_str = "—"
            if best_trade:
                best_str = f"*{best_trade['symbol']}.{best_trade.get('exchange', 'EGX')}* بمكسب `{float(best_trade['profit_loss_pct']):+.2f}%` 🚀"
                
            worst_str = "—"
            if worst_trade:
                worst_str = f"*{worst_trade['symbol']}.{worst_trade.get('exchange', 'EGX')}* بخسارة `{float(worst_trade['profit_loss_pct']):+.2f}%` 🛡️"
                
            start_date_str = (dt.datetime.utcnow() - dt.timedelta(days=7)).strftime("%Y-%m-%d")
            end_date_str = dt.datetime.utcnow().strftime("%Y-%m-%d")
            
            web_origin = get_web_origin()
            
            msg = (
                f"📊 *التقرير الأسبوعي للأداء / Weekly Report* 📊\n"
                f"📅 *الفترة:* من `{start_date_str}` إلى `{end_date_str}`\n"
                f"━━━━━━━━━━━━━━━━━━━━\n\n"
                f"📈 *ملخص الأداء المغلق / Closed Performance Summary:*\n"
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
            
            return {"preview": msg, "count": total_closed}
            
        else:
            raise HTTPException(status_code=400, detail="Invalid preview type")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/telegram-dispatch/send")
def send_telegram_dispatch(payload: dict):
    try:
        from api.telegram_bot import get_telegram_bot
        from api.daily_bot_run import _telegram_recommendation_writes_enabled
        if not _telegram_recommendation_writes_enabled():
            return {"ok": False, "status": "blocked_read_only", "message": "Telegram recommendation delivery is read-only/disabled."}
        bot = get_telegram_bot()
        if not bot:
            raise HTTPException(status_code=503, detail="Telegram bot not initialized")
            
        message = payload.get("message")
        if not message or not message.strip():
            raise HTTPException(status_code=400, detail="Message content cannot be empty")
            
        chat_id = payload.get("chat_id") or os.getenv("TELEGRAM_CHAT_ID") or getattr(bot, "chat_id", None)
        if not str(chat_id or "").strip():
            chat_id = "-1002083067817_153"

        parse_mode = payload.get("parse_mode", "Markdown")
        buttons = payload.get("buttons")

        if buttons:
            bot.send_message_with_keyboard(
                text=message,
                chat_id=str(chat_id),
                buttons=buttons,
                parse_mode=parse_mode
            )
        else:
            bot.send_notification(message, chat_id=str(chat_id))

        return {"ok": True, "chat_id": chat_id, "message_thread_id": 153 if str(chat_id).startswith("-1002083067817") else None}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


class SingleSyncRequest(BaseModel):
    symbol: str
    timeframe: str = "15m"
    max_days: Optional[int] = 180


class IntradayBatchUpdateRequest(BaseModel):
    symbols: List[str]
    timeframe: str = "15m"
    max_days: int = 180


@router.get("/intraday-sync/state")
def get_intraday_sync_state():
    try:
        import api.stock_ai as stock_ai
        from api.intraday_downloader import _fetch_egx_symbols, load_state

        db_symbols = _fetch_egx_symbols()
        state = load_state()

        # Dynamic DB check
        completed_details = []
        try:
            stock_ai._init_supabase()
            timeframe = state.get("timeframe", "15m")
            res = stock_ai.supabase.rpc(
                "get_intraday_symbol_stats",
                {"p_exchange": "EGX", "p_timeframe": timeframe},
            ).execute()
            if res.data:
                completed_details = res.data
        except Exception as e:
            print(f"Error getting intraday stats: {e}")

        stats_map = {row["symbol"]: row for row in completed_details}

        completed_symbols = sorted([sym for sym in db_symbols if sym in stats_map])
        state_failed = state.get("failed_symbols", [])

        # A symbol is failed if it was marked failed and is not completed
        failed_symbols = sorted([sym for sym in state_failed if sym not in stats_map])

        # A symbol is missing if it is in db_symbols, not completed, and not failed
        missing_symbols = sorted(
            [
                sym
                for sym in db_symbols
                if sym not in stats_map and sym not in failed_symbols
            ]
        )

        # Filter failed reasons to match failed symbols
        failed_reasons = state.get("failed_reasons", {})
        filtered_failed_reasons = {
            sym: failed_reasons[sym] for sym in failed_symbols if sym in failed_reasons
        }

        state["total_symbols"] = len(db_symbols)
        state["symbols_list"] = db_symbols
        state["completed_symbols"] = completed_symbols
        state["failed_symbols"] = failed_symbols
        state["missing_symbols"] = missing_symbols
        state["completed_details"] = completed_details
        state["failed_reasons"] = filtered_failed_reasons

        return state
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/intraday-sync/toggle")
def toggle_intraday_sync(payload: dict, background_tasks: BackgroundTasks):
    try:
        from api.intraday_downloader import (
            load_state,
            run_intraday_sync_batch,
            save_state,
        )
        from api.intraday_provider import normalize_provider

        state = load_state()
        enabled = payload.get("enabled", False)
        state["status"] = "syncing" if enabled else "idle"
        if "batch_size" in payload:
            state["batch_size"] = int(payload["batch_size"])
        if "timeframe" in payload:
            state["timeframe"] = str(payload["timeframe"])
        if "provider" in payload:
            state["provider"] = normalize_provider(payload["provider"])
        if "sync_days" in payload:
            state["sync_days"] = int(payload["sync_days"])
        save_state(state)

        if enabled:
            # Trigger first batch immediately in background
            background_tasks.add_task(run_intraday_sync_batch)

        return {"ok": True, "status": state["status"]}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/intraday-sync/provider")
def set_intraday_provider(payload: dict):
    try:
        from api.intraday_downloader import load_state, save_state
        from api.intraday_provider import normalize_provider

        state = load_state()
        state["provider"] = normalize_provider(payload.get("provider"))
        save_state(state)
        return {"ok": True, "provider": state["provider"]}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/intraday-sync/smart-catchup")
def trigger_smart_catchup():
    try:
        from api.intraday_downloader import (
            get_last_market_close_date,
            start_smart_catchup_job,
        )

        started, msg = start_smart_catchup_job(source="manual")
        if not started:
            raise HTTPException(status_code=409, detail=msg)
        return {
            "ok": True,
            "message": msg,
            "last_market_close": get_last_market_close_date().isoformat(),
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/intraday-scheduler/state")
def get_intraday_scheduler_state():
    try:
        from api.intraday_scheduler import get_scheduler_state

        return get_scheduler_state()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/intraday-scheduler/config")
def set_intraday_scheduler_config(payload: dict):
    try:
        from api.intraday_scheduler import set_scheduler_config

        return set_scheduler_config(payload)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/intraday-sync/reset")
def reset_intraday_sync():
    try:
        from api.intraday_downloader import load_state, save_state

        state = load_state()
        state["completed_symbols"] = []
        state["failed_symbols"] = []
        state["status"] = "idle"
        state["last_run"] = None
        save_state(state)
        return {"ok": True}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/intraday-sync/single-sync")
def single_sync_intraday(req: SingleSyncRequest, background_tasks: BackgroundTasks):
    try:
        import datetime as dt

        from api.intraday_downloader import (
            get_last_market_close_date,
            load_state,
            save_state,
        )
        from api.intraday_provider import fetch_intraday_prices, normalize_provider

        def _task():
            state = load_state()
            provider = normalize_provider(state.get("provider"))
            last_date = get_last_market_close_date()
            days_to_fetch = req.max_days or int(state.get("sync_days", 180))
            start_date = last_date - dt.timedelta(days=days_to_fetch)

            success, msg = fetch_intraday_prices(
                req.symbol,
                max_days=365,
                timeframe=req.timeframe,
                start_date=start_date,
                end_date=last_date,
                provider=provider,
            )
            print(f"[SINGLE SYNC] {req.symbol} result: {success} - {msg}")

            # Save state update
            state = load_state()
            completed = set(state.get("completed_symbols", []))
            failed = set(state.get("failed_symbols", []))
            failed_reasons = dict(state.get("failed_reasons", {}))
            if success:
                completed.add(req.symbol)
                failed.discard(req.symbol)
                failed_reasons.pop(req.symbol, None)
            else:
                failed.add(req.symbol)
                completed.discard(req.symbol)
                failed_reasons[req.symbol] = msg

            state["completed_symbols"] = sorted(list(completed))
            state["failed_symbols"] = sorted(list(failed))
            state["failed_reasons"] = failed_reasons

            # Add a single sync log to last_batch_logs
            timestamp = dt.datetime.now().strftime("%I:%M:%S %p")
            status_str = "Success" if success else "Failed"
            state["last_batch_logs"] = [
                f"[{timestamp}] Single Sync {req.symbol}: {status_str} - {msg}"
            ]

            state["last_run"] = dt.datetime.now().isoformat()
            save_state(state)

        background_tasks.add_task(_task)
        return {"ok": True, "message": f"Sync started for {req.symbol}"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/intraday-sync/update-batch")
def update_intraday_batch(req: IntradayBatchUpdateRequest):
    try:
        import datetime as dt
        from concurrent.futures import ThreadPoolExecutor, as_completed

        from api.intraday_downloader import (
            get_last_market_close_date,
            load_state,
            save_state,
        )
        from api.intraday_provider import fetch_intraday_prices, normalize_provider

        last_date = get_last_market_close_date()
        start_date = last_date - dt.timedelta(days=req.max_days)
        timeframe = req.timeframe

        results = []
        state = load_state()
        provider = normalize_provider(state.get("provider"))
        completed = set(state.get("completed_symbols", []))
        failed = set(state.get("failed_symbols", []))
        failed_reasons = dict(state.get("failed_reasons", {}))

        def _sync_one(sym):
            success, msg = fetch_intraday_prices(
                sym,
                max_days=365,
                timeframe=timeframe,
                start_date=start_date,
                end_date=last_date,
                provider=provider,
            )
            return sym, success, msg

        processed_logs = []
        with ThreadPoolExecutor(max_workers=min(len(req.symbols), 5)) as executor:
            futures = {executor.submit(_sync_one, sym): sym for sym in req.symbols}
            for future in as_completed(futures):
                sym = futures[future]
                try:
                    sym, success, msg = future.result()
                    results.append({"symbol": sym, "success": success, "message": msg})
                    if success:
                        completed.add(sym)
                        failed.discard(sym)
                        failed_reasons.pop(sym, None)
                        processed_logs.append(f"{sym}: Success - {msg}")
                    else:
                        failed.add(sym)
                        failed_reasons[sym] = msg
                        processed_logs.append(f"{sym}: Failed - {msg}")
                except Exception as e:
                    results.append({"symbol": sym, "success": False, "message": str(e)})
                    failed.add(sym)
                    failed_reasons[sym] = str(e)
                    processed_logs.append(f"{sym}: Exception - {e}")

        # Update state
        state["completed_symbols"] = sorted(list(completed))
        state["failed_symbols"] = sorted(list(failed))
        state["failed_reasons"] = failed_reasons

        # Add logs to state feed
        timestamp = dt.datetime.now().strftime("%I:%M:%S %p")
        state["last_batch_logs"] = [f"[{timestamp}] {log}" for log in processed_logs]
        state["last_run"] = dt.datetime.now().isoformat()
        save_state(state)

        return {"ok": True, "results": results}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/data-growth")
def get_data_growth(days: int = 14):
    """
    Get daily stock price data growth statistics.
    Calls get_daily_data_growth RPC in Supabase.
    """
    _reload_env()
    _init_supabase()
    if not stock_ai.supabase:
        raise HTTPException(status_code=500, detail="Supabase not initialized")
    
    try:
        res = stock_ai.supabase.rpc("get_daily_data_growth", {"p_days": days}).execute()
        return res.data or []
    except Exception as e:
        print(f"Failed to fetch data growth stats: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ─── User Management Endpoints ──────────────────────────────────────────────


@router.get("/users")
def list_users(page: int = 0, page_size: int = 50, search: str = ""):
    _reload_env()
    _init_supabase()
    if not stock_ai.supabase:
        raise HTTPException(status_code=503, detail="Supabase not initialized")

    try:
        query = stock_ai.supabase.table("profiles").select(
            "id, username, display_name, avatar_url, language, telegram_chat_id, notification_channel, default_target_pct, default_stop_pct, custom_ai_rules, created_at, updated_at",
            count="exact"
        )

        if search:
            query = query.or_(f"username.ilike.%{search}%,display_name.ilike.%{search}%,telegram_chat_id.ilike.%{search}%")

        query = query.range(page * page_size, (page + 1) * page_size - 1).order("created_at", desc=True)
        res = query.execute()

        users = res.data or []
        total = res.count if hasattr(res, "count") and res.count is not None else len(users)

        uids = [u.get("id") for u in users if u.get("id")]
        
        subs_map = {}
        bots_map = defaultdict(list)
        
        if uids:
            # Bulk fetch subscriptions
            subs_res = stock_ai.supabase.table("subscriptions").select("user_id, plan_id, status, current_period_end").in_("user_id", uids).execute()
            subs_data = subs_res.data or []
            # Prefer the active, non-expired Pro record when users have
            # historical/cancelled subscriptions as well.
            now = datetime.now(timezone.utc)
            def subscription_rank(row):
                end = row.get("current_period_end")
                try:
                    valid = end and datetime.fromisoformat(str(end).replace("Z", "+00:00")) > now
                except ValueError:
                    valid = False
                return (row.get("status") == "active" and valid, row.get("plan_id") == "pro", str(end or ""))
            subs_map = {}
            for subscription in subs_data:
                uid = subscription.get("user_id")
                if uid and (uid not in subs_map or subscription_rank(subscription) > subscription_rank(subs_map[uid])):
                    subs_map[uid] = subscription
            
            # Bulk fetch bot subscriptions
            bots_res = stock_ai.supabase.table("bot_subscriptions").select("user_id, service_type, notifications_enabled").in_("user_id", uids).execute()
            bots_data = bots_res.data or []
            for b in bots_data:
                uid = b.get("user_id")
                if uid:
                    bots_map[uid].append(b)

        enriched = []
        for u in users:
            uid = u.get("id")
            sub = subs_map.get(uid)
            bots = bots_map.get(uid, [])
            enriched.append({
                **u,
                "subscription": sub,
                "bot_subscriptions": bots,
                "bot_count": len(bots),
            })

        return {"users": enriched, "total": total, "page": page, "page_size": page_size}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/users/{user_id}")
def get_user_detail(user_id: str):
    _reload_env()
    _init_supabase()
    if not stock_ai.supabase:
        raise HTTPException(status_code=503, detail="Supabase not initialized")

    try:
        profile_res = stock_ai.supabase.table("profiles").select(
            "id, username, display_name, avatar_url, language, telegram_chat_id, whatsapp_number, notification_channel, default_target_pct, default_stop_pct, custom_ai_rules, created_at, updated_at"
        ).eq("id", user_id).maybe_single().execute()
        if not (profile_res and profile_res.data):
            raise HTTPException(status_code=404, detail="User not found")
        profile = profile_res.data

        sub_res = stock_ai.supabase.table("subscriptions").select("*").eq("user_id", user_id).maybe_single().execute()
        subscription = sub_res.data if (sub_res and sub_res.data) else None

        bot_res = stock_ai.supabase.table("bot_subscriptions").select("*").eq("user_id", user_id).execute()
        bot_subs = bot_res.data or []

        pos_res = stock_ai.supabase.table("positions").select("symbol, exchange, status, entry_price, status_price, created_at").eq("user_id", user_id).eq("status", "open").execute()
        open_positions = pos_res.data or []

        scan_res = stock_ai.supabase.table("scan_results").select("symbol, signal, status, precision, created_at").eq("user_id", user_id).limit(10).order("created_at", desc=True).execute()
        recent_scans = scan_res.data or []

        return {
            "profile": profile,
            "subscription": subscription,
            "bot_subscriptions": bot_subs,
            "open_positions": open_positions,
            "recent_scans": recent_scans,
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


class UserUpdateRequest(BaseModel):
    display_name: Optional[str] = None
    language: Optional[str] = None
    telegram_chat_id: Optional[str] = None
    notification_channel: Optional[str] = None
    default_target_pct: Optional[float] = None
    default_stop_pct: Optional[float] = None
    custom_ai_rules: Optional[str] = None
    plan_id: Optional[str] = None


@router.patch("/users/{user_id}")
def update_user(user_id: str, body: UserUpdateRequest):
    _reload_env()
    _init_supabase()
    if not stock_ai.supabase:
        raise HTTPException(status_code=503, detail="Supabase not initialized")

    updates = {}
    if body.display_name is not None:
        updates["display_name"] = body.display_name
    if body.language is not None:
        updates["language"] = body.language
    if body.telegram_chat_id is not None:
        updates["telegram_chat_id"] = body.telegram_chat_id
    if body.notification_channel is not None:
        updates["notification_channel"] = body.notification_channel
    if body.default_target_pct is not None:
        updates["default_target_pct"] = body.default_target_pct
    if body.default_stop_pct is not None:
        updates["default_stop_pct"] = body.default_stop_pct
    if body.custom_ai_rules is not None:
        updates["custom_ai_rules"] = body.custom_ai_rules

    if not updates and body.plan_id is None:
        raise HTTPException(status_code=400, detail="No fields to update")

    updates["updated_at"] = datetime.utcnow().isoformat()

    try:
        if body.plan_id is not None:
            if body.plan_id not in {"free", "pro"}:
                raise HTTPException(status_code=400, detail="Invalid plan")
            if body.plan_id == "free":
                stock_ai.supabase.table("subscriptions").update({"status": "canceled", "updated_at": datetime.utcnow().isoformat()}).eq("user_id", user_id).eq("plan_id", "pro").eq("status", "active").execute()
            else:
                now = datetime.now(timezone.utc)
                end = now + timedelta(days=30)
                existing = stock_ai.supabase.table("subscriptions").select("id").eq("user_id", user_id).eq("plan_id", "pro").maybe_single().execute()
                payload = {"user_id": user_id, "plan_id": "pro", "status": "active", "current_period_start": now.isoformat(), "current_period_end": end.isoformat(), "provider": "admin", "updated_at": now.isoformat()}
                if existing.data:
                    stock_ai.supabase.table("subscriptions").update(payload).eq("id", existing.data["id"]).execute()
                else:
                    stock_ai.supabase.table("subscriptions").insert(payload).execute()
        res = stock_ai.supabase.table("profiles").update(updates).eq("id", user_id).execute()
        if not res.data:
            raise HTTPException(status_code=404, detail="User not found")
        return res.data[0]
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/users/{user_id}")
def delete_user(user_id: str):
    _reload_env()
    _init_supabase()
    if not stock_ai.supabase:
        raise HTTPException(status_code=503, detail="Supabase not initialized")

    try:
        stock_ai.supabase.table("bot_subscriptions").delete().eq("user_id", user_id).execute()
        stock_ai.supabase.table("positions").delete().eq("user_id", user_id).execute()
        stock_ai.supabase.table("scan_results").delete().eq("user_id", user_id).execute()
        stock_ai.supabase.table("subscriptions").delete().eq("user_id", user_id).execute()
        stock_ai.supabase.table("user_settings").delete().eq("user_id", user_id).execute()
        stock_ai.supabase.table("chart_drawings").delete().eq("user_id", user_id).execute()
        stock_ai.supabase.table("profiles").delete().eq("id", user_id).execute()
        return {"ok": True, "deleted": user_id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ─── Article Management Endpoints ───────────────────────────────────────────


class ArticleCreateRequest(BaseModel):
    title_en: str
    title_ar: str
    excerpt_en: str
    excerpt_ar: str
    content_en: str
    content_ar: str
    category_en: Optional[str] = "General"
    category_ar: Optional[str] = "عام"
    author: Optional[str] = "EGX Bots Team"
    image_url: Optional[str] = None
    slug: Optional[str] = None
    is_published: Optional[bool] = True


class ArticleUpdateRequest(BaseModel):
    title_en: Optional[str] = None
    title_ar: Optional[str] = None
    excerpt_en: Optional[str] = None
    excerpt_ar: Optional[str] = None
    content_en: Optional[str] = None
    content_ar: Optional[str] = None
    category_en: Optional[str] = None
    category_ar: Optional[str] = None
    author: Optional[str] = None
    image_url: Optional[str] = None
    slug: Optional[str] = None
    is_published: Optional[bool] = None


@router.get("/articles")
def list_admin_articles(page: int = 0, page_size: int = 50, search: str = ""):
    _reload_env()
    _init_supabase()
    if not stock_ai.supabase:
        raise HTTPException(status_code=503, detail="Supabase not initialized")

    try:
        query = stock_ai.supabase.table("articles").select("*", count="exact")
        if search:
            query = query.or_(f"title_en.ilike.%{search}%,title_ar.ilike.%{search}%,category_en.ilike.%{search}%,category_ar.ilike.%{search}%")
        
        query = query.range(page * page_size, (page + 1) * page_size - 1).order("created_at", desc=True)
        res = query.execute()
        
        articles = res.data or []
        total = res.count if hasattr(res, "count") and res.count is not None else len(articles)
        
        return {"articles": articles, "total": total, "page": page, "page_size": page_size}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/articles")
def create_article(body: ArticleCreateRequest):
    _reload_env()
    _init_supabase()
    if not stock_ai.supabase:
        raise HTTPException(status_code=503, detail="Supabase not initialized")

    # Generate slug if empty
    slug_val = body.slug
    if not slug_val:
        import re
        slug_val = body.title_en.lower().strip()
        slug_val = re.sub(r"[^\w\s-]", "", slug_val)
        slug_val = re.sub(r"[\s_-]+", "-", slug_val)
        
    if slug_val:
        slug_val = f"{slug_val}-{str(uuid.uuid4())[:8]}"

    data = {
        "title_en": body.title_en,
        "title_ar": body.title_ar,
        "excerpt_en": body.excerpt_en,
        "excerpt_ar": body.excerpt_ar,
        "content_en": body.content_en,
        "content_ar": body.content_ar,
        "category_en": body.category_en or "General",
        "category_ar": body.category_ar or "عام",
        "author": body.author or "EGX Bots Team",
        "image_url": body.image_url,
        "slug": slug_val,
        "is_published": body.is_published if body.is_published is not None else True,
        "created_at": datetime.utcnow().isoformat(),
        "updated_at": datetime.utcnow().isoformat()
    }

    try:
        res = stock_ai.supabase.table("articles").insert(data).execute()
        if not res.data:
            raise HTTPException(status_code=500, detail="Failed to create article")
        return res.data[0]
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.patch("/articles/{article_id}")
def update_article(article_id: str, body: ArticleUpdateRequest):
    _reload_env()
    _init_supabase()
    if not stock_ai.supabase:
        raise HTTPException(status_code=503, detail="Supabase not initialized")

    updates = {}
    if body.title_en is not None:
        updates["title_en"] = body.title_en
    if body.title_ar is not None:
        updates["title_ar"] = body.title_ar
    if body.excerpt_en is not None:
        updates["excerpt_en"] = body.excerpt_en
    if body.excerpt_ar is not None:
        updates["excerpt_ar"] = body.excerpt_ar
    if body.content_en is not None:
        updates["content_en"] = body.content_en
    if body.content_ar is not None:
        updates["content_ar"] = body.content_ar
    if body.category_en is not None:
        updates["category_en"] = body.category_en
    if body.category_ar is not None:
        updates["category_ar"] = body.category_ar
    if body.author is not None:
        updates["author"] = body.author
    if body.image_url is not None:
        updates["image_url"] = body.image_url
    if body.slug is not None:
        updates["slug"] = body.slug
    if body.is_published is not None:
        updates["is_published"] = body.is_published

    if not updates:
        raise HTTPException(status_code=400, detail="No fields to update")

    updates["updated_at"] = datetime.utcnow().isoformat()

    try:
        res = stock_ai.supabase.table("articles").update(updates).eq("id", article_id).execute()
        if not res.data:
            raise HTTPException(status_code=404, detail="Article not found")
        return res.data[0]
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/articles/{article_id}")
def delete_article(article_id: str):
    _reload_env()
    _init_supabase()
    if not stock_ai.supabase:
        raise HTTPException(status_code=503, detail="Supabase not initialized")

    try:
        res = stock_ai.supabase.table("articles").delete().eq("id", article_id).execute()
        if not res.data:
            raise HTTPException(status_code=404, detail="Article not found")
        return {"ok": True, "deleted": article_id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/recommendations/reconciliation")
def recommendation_reconciliation():
    """Return unresolved recommendation conflicts and bot-state orphans."""
    _reload_env()
    _init_supabase()
    if not stock_ai.supabase:
        raise HTTPException(status_code=503, detail="Supabase not initialized")
    try:
        conflicts = stock_ai.supabase.table("reconciliation_conflicts").select("*").execute()
        orphans = stock_ai.supabase.table("reconciliation_orphans").select("*").execute()
        return {"conflicts": conflicts.data or [], "orphans": orphans.data or []}
    except Exception as exc:
        print(f"[ADMIN_RECONCILIATION] Fetch failed: {exc}")
        raise HTTPException(status_code=500, detail="Could not load reconciliation data")


@router.post("/recommendations/reconciliation/bot-state")
def reconcile_bot_state(req: RecommendationReconcileRequest):
    """Explicitly link one bot state to one recommendation ID; never guesses."""
    _reload_env()
    _init_supabase()
    if not stock_ai.supabase:
        raise HTTPException(status_code=503, detail="Supabase not initialized")
    try:
        rec = stock_ai.supabase.table("scan_results").select("id, symbol, exchange, status, created_at").eq("id", req.recommendation_id).limit(1).execute()
        if not rec.data:
            raise HTTPException(status_code=404, detail="Recommendation not found")
        if rec.data[0].get("status") != "open":
            raise HTTPException(status_code=409, detail="Only open recommendations can be reconciled")
        target_state = (
            stock_ai.supabase.table("bot_states")
            .select("id, bot_id, state, recommendation_id")
            .eq("bot_id", req.bot_id)
            .eq("id", req.state_id)
            .execute()
        )
        if not target_state.data:
            raise HTTPException(status_code=404, detail="Bot state not found")
        if str(target_state.data[0].get("recommendation_id") or "") == str(req.recommendation_id):
            return {"ok": True, "already_linked": True, "bot_state": target_state.data[0]}
        state = target_state.data[0].get("state") or {}
        existing_link = target_state.data[0].get("recommendation_id")
        if existing_link and str(existing_link) != str(req.recommendation_id):
            raise HTTPException(status_code=409, detail="Bot state is already linked to another recommendation")
        state_symbol = str(state.get("symbol") or "").upper() if isinstance(state, dict) else ""
        state_exchange = str(state.get("exchange") or "").upper() if isinstance(state, dict) else ""
        keys = set((state.get("pos_state") or {}).keys()) if isinstance(state, dict) and isinstance(state.get("pos_state"), dict) else set()
        rec_symbol = str(rec.data[0].get("symbol") or "").upper()
        rec_exchange = str(rec.data[0].get("exchange") or "").upper()
        symbol_matches = rec_symbol == state_symbol or rec_symbol in {str(key).upper() for key in keys}
        exchange_matches = not state_exchange or not rec_exchange or state_exchange == rec_exchange
        if not symbol_matches or not exchange_matches:
            raise HTTPException(status_code=409, detail="Bot state symbol does not match recommendation")
        state_time = state.get("saved_at") if isinstance(state, dict) else None
        if state_time and rec.data[0].get("created_at") and rec.data[0]["created_at"] > state_time:
            raise HTTPException(status_code=409, detail="Recommendation was created after the bot state")
        updated = (
            stock_ai.supabase.table("bot_states")
            .update({"recommendation_id": req.recommendation_id})
            .eq("id", req.state_id)
            .is_("recommendation_id", "null")
            .select("id, bot_id, recommendation_id, saved_at, created_at")
            .limit(1)
            .execute()
        )
        if not updated.data:
            raise HTTPException(status_code=404, detail="Bot state not found")
        return {"ok": True, "bot_state": updated.data[0]}
    except HTTPException:
        raise
    except Exception as exc:
        print(f"[ADMIN_RECONCILIATION] Reconcile failed: {exc}")
        raise HTTPException(status_code=500, detail="Reconciliation operation failed")


# ─── Historical Similarity Endpoints (moved to similarity_admin.py) ──────


@router.get("/server-metrics")
def get_server_metrics():
    """Return real-time process CPU/RAM, HTTP request/latency, and cache hit-rate metrics."""
    from fastapi.responses import JSONResponse
    from api.perf_utils import SERVER_METRICS
    return JSONResponse(
        content=SERVER_METRICS.snapshot(),
        headers={"Cache-Control": "private, no-store, max-age=0"},
    )


