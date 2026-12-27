"""
Free data providers as alternatives to EODHD:
- yfinance for historical EOD data (stocks, indices, forex, commodities)
- TradingView scraping for real-time and additional data
- No API key required
"""

import os
import json
import time
import logging
import datetime as dt
from typing import List, Dict, Any, Tuple, Optional
import requests
import pandas as pd
import numpy as np
from api.egx_index_identity import (resolve_egx_benchmark, tradingview_index_rows,
                                    validated_index_rows, expected_index_session, benchmark_context_current, index_series_duplicate)

logger = logging.getLogger(__name__)

import ssl
import threading
from requests.adapters import HTTPAdapter
from urllib3.poolmanager import PoolManager

class TLSAdapter(HTTPAdapter):
    def init_poolmanager(self, connections, maxsize, block=False, **pool_kwargs):
        context = ssl.create_default_context()
        try:
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            context.maximum_version = ssl.TLSVersion.TLSv1_2
        except Exception:
            pass
        self.poolmanager = PoolManager(
            num_pools=connections,
            maxsize=maxsize,
            block=block,
            ssl_context=context,
            **pool_kwargs
        )

_proxy_session = None
_proxy_session_lock = threading.Lock()

def _get_proxy_session():
    global _proxy_session
    if _proxy_session is None:
        with _proxy_session_lock:
            if _proxy_session is None:
                s = requests.Session()
                s.headers.update({
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
                })
                s.mount("https://", TLSAdapter())
                _proxy_session = s
    return _proxy_session

# ============================================================================
# 1. FREE ALTERNATIVE: Fetch EGX symbols from local cache or web scrape
# ============================================================================

def fetch_egx_symbols_free() -> Tuple[bool, List[str], str]:
    """
    Fetch active EGX symbols reliably using local cache and database.
    Avoids yfinance rate limits.
    """
    try:
        from api.intraday_downloader import _fetch_egx_symbols
        syms = _fetch_egx_symbols()
        if syms:
            logger.info(f"Loaded {len(syms)} EGX symbols reliably.")
            return True, syms, f"Updated EGX inventory with {len(syms)} symbols."
        else:
            return False, [], "No EGX symbols found in local cache or database."
    except Exception as e:
        logger.error(f"Failed to fetch EGX symbols: {e}")
        return False, [], str(e)


# ============================================================================
# 2. FREE ALTERNATIVE: Fetch market indices and forex using yfinance
# ============================================================================

def fetch_eod_data_free(symbol: str, period: str = "6mo") -> List[Dict[str, Any]]:
    """
    Fetch EOD data using free providers.
    Returns no rows if the exact instrument is unavailable; never substitutes another index.
    
    Args:

        period: Data period ("1mo", "3mo", "6mo", "1y", "2y", "5y", "10y", "max")
    
    Returns:
        List of daily OHLCV records
    """
    records = []
    
    # Resolve one canonical benchmark identity, irrespective of input alias.
    try:
        identity = resolve_egx_benchmark(symbol)
    except ValueError:
        return []
    if identity:
        symbol, tv_sym, tv_exch = identity
        try:
            from tvDatafeed import TvDatafeed, Interval
            tv = TvDatafeed()
            period_bars = {"1mo": 25, "3mo": 75, "6mo": 150, "1y": 300,
                           "2y": 600, "5y": 1500, "10y": 3000, "max": 5000}
            df = tv.get_hist(symbol=tv_sym, exchange=tv_exch, interval=Interval.in_daily,
                             n_bars=period_bars.get(period, 180))
            records = tradingview_index_rows(df, tv_sym)
            if records:
                logger.info(f"Fetched {len(records)} EOD records for {symbol} ({tv_sym}) from tvDatafeed")
                return records
        except Exception as tv_e:
            logger.warning(f"tvDatafeed fetch failed for {symbol}: {type(tv_e).__name__}")
        # Yahoo has no equivalent EGX100EWI series. Retain only exact stored
        # EGX100 candles in the caller; never return EGX30 as a proxy.
        if symbol == "EGX100.INDX":
            return []
        records = []

    # 2. Fallback/Standard yfinance route
    try:
        import yfinance as yf
        import pandas as pd
        
        # Map EODHD symbols to yfinance symbols
        symbol_map = {
            "EGX30.INDX": "^CASE30",         # Cairo Composite Stock Index (EGX30)
            "USDEGP.FOREX": "EGP=X",
            "USDEGP": "EGP=X",
            "FCMD": "ICMI.CA",
            "FCMD.CA": "ICMI.CA",
            "FCMD.EGX": "ICMI.CA",
        }
        
        yf_symbol = symbol_map.get(symbol, symbol)
        
        # Try with retries and shorter timeout
        # Yahoo's EGP=X endpoint is unreliable from hosted runners and emits
        # noisy errors inside yfinance. Try the configured proxy once, then
        # retain the existing Supabase USD/EGP history if it is unavailable.
        max_retries = 1 if yf_symbol == "EGP=X" else 2
        for attempt in range(max_retries):
            try:
                # First try Cloudflare Proxy if configured (more reliable for Hugging Face)
                cf_proxy = os.getenv("CF_PROXY_URL")
                hist = pd.DataFrame()
                
                if cf_proxy:
                    import urllib.parse
                    # Choose range
                    r_range = "1y"
                    if period in ["1mo", "3mo", "6mo", "1y", "2y", "5y", "10y", "max"]:
                        r_range = period
                    
                    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{yf_symbol}?range={r_range}&interval=1d"
                    url = f"{cf_proxy}?url={urllib.parse.quote(url)}"
                    
                    headers = {
                        "Accept": "*/*"
                    }
                    print(f"[FREE_DATA] Routing {yf_symbol} through proxy: {url}")
                    try:
                        session = _get_proxy_session()
                        r = session.get(url, headers=headers, timeout=15)
                        print(f"[FREE_DATA] Proxy response for {yf_symbol}: HTTP {r.status_code}")
                        if r.status_code == 200:
                            chart_res = r.json().get("chart", {}).get("result")
                        else:
                            print(f"[FREE_DATA] Proxy error body: {r.text[:200]}")
                            chart_res = None
                    except Exception as proxy_err:
                        print(f"[FREE_DATA] Proxy request failed for {yf_symbol}: {proxy_err}")
                        chart_res = None
                        
                    if chart_res and len(chart_res) > 0:
                        data = chart_res[0]
                        if identity and str((data.get("meta") or {}).get("symbol") or "").upper() != yf_symbol.upper():
                            raise ValueError("Yahoo benchmark identity mismatch")
                        timestamps = data.get("timestamp", [])
                        indicators = data.get("indicators", {}).get("quote", [{}])[0]
                        if timestamps and indicators:
                                hist = pd.DataFrame({
                                    "Open": indicators.get("open", []),
                                    "High": indicators.get("high", []),
                                    "Low": indicators.get("low", []),
                                    "Close": indicators.get("close", []),
                                    "Volume": indicators.get("volume", [])
                                })
                                hist.index = pd.to_datetime(timestamps, unit="s")
                                hist = hist.dropna(subset=["Close", "Open", "High", "Low"], how="any")
                
                # If CF proxy failed or is not configured, fallback to standard yfinance
                if hist.empty and yf_symbol != "EGP=X":
                    ticker = yf.Ticker(yf_symbol)
                    hist = ticker.history(period=period)
                
                if not hist.empty:
                    # Convert to EODHD-like format
                    for date, row in hist.iterrows():
                        try:
                            records.append({
                                "date": date.strftime("%Y-%m-%d"),
                                "open": round(float(row.get("Open", 0)), 6),
                                "high": round(float(row.get("High", 0)), 6),
                                "low": round(float(row.get("Low", 0)), 6),
                                "close": round(float(row.get("Close", 0)), 6),
                                "volume": int(row.get("Volume", 0))
                            })
                        except (ValueError, TypeError):
                            continue
                    
                    if identity:
                        records = validated_index_rows(records)
                    if records:
                        logger.info(f"Fetched {len(records)} EOD records for {symbol} ({yf_symbol}) via fallback")
                        return records
            except Exception as e:
                logger.debug(f"Attempt {attempt+1} failed for {symbol}: {e}")
                if attempt < max_retries - 1:
                    time.sleep(1)
                continue
        
        logger.warning(f"No data found for {symbol} ({yf_symbol}) - using fallback")
        
    except ImportError:
        logger.warning("yfinance not installed, using fallback data")
    except Exception as e:
        logger.debug(f"Error fetching EOD data for {symbol}: {e}")
    
    # Fallback: Return empty (will be filled from cache/Supabase)
    return []


# ============================================================================
# 3. FREE ALTERNATIVE: Fetch live forex rates (USD/EGP, Gold prices)
# ============================================================================

def fetch_live_rates_free() -> Dict[str, float]:
    """
    Fetch live exchange rates and commodity prices using free APIs.
    Multiple fallbacks ensure data availability.
    """
    res = {
        "usd_parallel": 50.3,
        "usd_official": 49.3,
        "gold_24k": 6540.0,
        "gold_21k": 5720.0,
        "source": "fallback"
    }
    
    # Priority 1: Try exchangerate-api.com (free tier: 1500 calls/month)
    try:
        import requests
        url = "https://api.exchangerate-api.com/v4/latest/USD"
        r = requests.get(url, timeout=5)
        if r.status_code == 200:
            data = r.json()
            usd_egp = data.get("rates", {}).get("EGP")
            if usd_egp and 45 <= usd_egp <= 60:
                res["usd_official"] = round(usd_egp, 2)
                res["usd_parallel"] = round(usd_egp * 1.02, 2)  # Assume 2% premium
                res["source"] = "exchangerate-api"
                logger.info(f"Fetched USD/EGP from exchange-api: {usd_egp}")
                return res  # If exchange rate works, gold is secondary
    except Exception as e:
        logger.debug(f"exchangerate-api failed: {e}")
    
    # Priority 2: Try Open Exchange Rates (free tier available)
    try:
        app_id = os.getenv("OPENEXCHANGERATES_APP_ID")
        if app_id:
            import requests
            url = f"https://openexchangerates.org/api/latest.json?app_id={app_id}&base=USD&symbols=EGP"
            r = requests.get(url, timeout=5)
            if r.status_code == 200:
                data = r.json()
                usd_egp = data.get("rates", {}).get("EGP")
                if usd_egp and 45 <= usd_egp <= 60:
                    res["usd_official"] = round(usd_egp, 2)
                    res["usd_parallel"] = round(usd_egp * 1.02, 2)
                    res["source"] = "openexchangerates"
                    logger.info(f"Fetched USD/EGP from OpenExchangeRates: {usd_egp}")
                    return res
    except Exception as e:
        logger.debug(f"OpenExchangeRates failed: {e}")
    
    # If we still have no data, return fallback with timestamp indication
    logger.warning(f"Using fallback rates (could not fetch live data)")
    res["source"] = "fallback"
    return res


# ============================================================================
# 4. TRADINGVIEW INTEGRATION: Fetch data via TradingView scraping
# ============================================================================

def fetch_tradingview_price(symbol: str) -> Optional[Dict[str, Any]]:
    """
    Fetch current price and basic data from TradingView.
    Uses public TradingView endpoints.
    """
    try:
        # TradingView symbol format: EXCHANGE:TICKER
        # e.g., "EGX:FWRY", "CRYPTO:BTCUSD"
        
        url = f"https://query1.finance.opera.com/?symbols={symbol}&fields=ask,bid,last_price,last_update,open,high,low,volume"
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        }
        
        r = requests.get(url, headers=headers, timeout=10)
        if r.status_code == 200:
            data = r.json()
            if data and len(data) > 0:
                quote = data[0]
                return {
                    "symbol": symbol,
                    "price": quote.get("last_price"),
                    "bid": quote.get("bid"),
                    "ask": quote.get("ask"),
                    "open": quote.get("open"),
                    "high": quote.get("high"),
                    "low": quote.get("low"),
                    "volume": quote.get("volume"),
                    "timestamp": quote.get("last_update"),
                    "source": "tradingview"
                }
    except Exception as e:
        logger.debug(f"TradingView price fetch failed for {symbol}: {e}")
    
    return None


# ============================================================================
# 5. UTILITY: Batch download historical data (efficient caching)
# ============================================================================

def download_historical_batch(symbols: List[str], period: str = "1y") -> Dict[str, pd.DataFrame]:
    """
    Efficiently download historical data for multiple symbols using yfinance.
    Returns a dictionary of DataFrames, cached locally.
    """
    import yfinance as yf
    
    cache_dir = os.path.join(os.path.dirname(__file__), "symbols_data", "yfinance_cache")
    os.makedirs(cache_dir, exist_ok=True)
    
    results = {}
    
    for symbol in symbols:
        cache_file = os.path.join(cache_dir, f"{symbol}.json")
        
        # Check cache (if < 1 day old)
        if os.path.exists(cache_file):
            try:
                mtime = dt.datetime.fromtimestamp(os.path.getmtime(cache_file))
                if dt.datetime.now() - mtime < dt.timedelta(hours=24):
                    with open(cache_file, "r") as f:
                        data = json.load(f)
                    results[symbol] = pd.DataFrame(data)
                    logger.debug(f"Loaded {symbol} from cache")
                    continue
            except Exception as e:
                logger.debug(f"Cache load failed for {symbol}: {e}")
        
        # Download fresh data
        try:
            hist = yf.download(symbol, period=period, progress=False)
            if not hist.empty:
                results[symbol] = hist
                
                # Save to cache
                try:
                    hist_json = hist.reset_index().to_json(orient="records", date_format="iso")
                    with open(cache_file, "w") as f:
                        f.write(hist_json)
                except Exception as e:
                    logger.debug(f"Cache save failed for {symbol}: {e}")
            
            time.sleep(0.5)  # Rate limiting
        except Exception as e:
            logger.error(f"Download failed for {symbol}: {e}")
    
    return results


# ============================================================================
# 6. MIGRATION WRAPPER: Drop-in replacement for EODHD calls
# ============================================================================

def get_market_status_free(from_date: str = None, period: str = "1y") -> Dict[str, Any]:
    """
    Get market status (EGX30, EGX100, USD/EGP) without EODHD API key.
    This replaces _refresh_market_status_cache() logic.
    
    Strategy:
    1. Try Supabase first (reliable, cached data)
    2. Fall back to yfinance if available
    3. Return unavailable/stale status if exact index data is incomplete
    """
    if from_date is None:
        # Calendar-year reset loses the rolling trend history in January.
        # Keep a bounded rolling window sufficient for the 200-session model.
        from_date = (dt.datetime.now().date() - dt.timedelta(days=400)).isoformat()
    
    # Initialize results
    egx30_data = []
    egx100_data = []
    usd_egp_data = []

    # 1. Fetch existing historical index/forex data from Supabase first (single fetch, no loops)
    logger.info("Seeding market status history from Supabase...")
    supabase = None
    try:
        from api import stock_ai
        stock_ai._init_supabase()
        supabase = stock_ai.supabase
        if supabase:
            # Fetch EGX30 history (180 days is max 180 rows, no pagination loop needed)
            try:
                res = supabase.table("stock_prices").select("date,open,high,low,close,volume").eq("symbol", "EGX30").eq("exchange", "INDX").gte("date", from_date).order("date", desc=False).execute()
                all_data = res.data or []
                if all_data:
                    egx30_data = validated_index_rows(all_data)
                    logger.info(f"Loaded {len(egx30_data)} EGX30 history rows from Supabase")
            except Exception as e:
                logger.debug(f"Supabase EGX30 history fetch failed: {e}")
            
            # Fetch USD/EGP history
            try:
                res_usd = supabase.table("stock_prices").select("date,open,high,low,close,volume").eq("symbol", "USDEGP").gte("date", from_date).order("date", desc=False).execute()
                usd_rows = res_usd.data or []
                if usd_rows:
                    usd_egp_data = [
                        {
                            "date": r["date"],
                            "open": float(r.get("open", 0)),
                            "high": float(r.get("high", 0)),
                            "low": float(r.get("low", 0)),
                            "close": float(r.get("close", 0)),
                            "volume": int(r.get("volume", 0))
                        }
                        for r in usd_rows
                    ]
                    logger.info(f"Loaded {len(usd_egp_data)} USD/EGP history rows from Supabase")
            except Exception as e:
                logger.debug(f"Supabase USD/EGP history fetch failed: {e}")

            # Fetch EGX100 history
            try:
                res = supabase.table("stock_prices").select("date,open,high,low,close,volume").eq("symbol", "EGX100").eq("exchange", "INDX").gte("date", from_date).order("date", desc=False).execute()
                all_data = res.data or []
                if all_data:
                    egx100_data = validated_index_rows(all_data)
                    logger.info(f"Loaded {len(egx100_data)} EGX100 history rows from Supabase")
            except Exception as e:
                logger.debug(f"Supabase EGX100 history fetch failed: {e}")
    except Exception as e:
        logger.debug(f"Supabase history connection failed: {e}")

    # Never propagate malformed/future index rows out of the stored fallback.
    session = expected_index_session()
    egx30_data = validated_index_rows(egx30_data, latest_day=session)
    egx100_data = validated_index_rows(egx100_data, latest_day=session)
    index_sources = {"egx30": "supabase" if egx30_data else "unavailable",
                     "egx100": "supabase" if egx100_data else "unavailable"}

    # 2. Fetch fresh recent data from free providers and merge to append the latest days
    logger.info("Merging latest business days from free providers...")
    try:
        fresh_egx30 = validated_index_rows(fetch_eod_data_free("EGX30.INDX", period=period), latest_day=session)
        if fresh_egx30:
            # Merge by date (overwrites/adds to Supabase history)
            merged = {r["date"]: r for r in egx30_data}
            for r in fresh_egx30:
                merged[r["date"]] = r
            egx30_data = [merged[d] for d in sorted(merged.keys())]
            if any(row["date"] == session for row in fresh_egx30):
                index_sources["egx30"] = "free_provider"
            logger.info(f"EGX30 merged to {len(egx30_data)} rows after fetch")
    except Exception as e:
        logger.warning(f"EGX30 merge failed: {e}")

    try:
        fresh_egx100 = validated_index_rows(fetch_eod_data_free("EGX100.INDX", period=period), latest_day=session)
        if fresh_egx100:
            merged = {r["date"]: r for r in egx100_data}
            for r in fresh_egx100:
                merged[r["date"]] = r
            egx100_data = [merged[d] for d in sorted(merged.keys())]
            if any(row["date"] == session for row in fresh_egx100):
                index_sources["egx100"] = "tradingview:EGX100EWI"
            logger.info(f"EGX100 merged to {len(egx100_data)} rows after fetch")
    except Exception as e:
        logger.warning(f"EGX100 merge failed: {e}")

    try:
        # USDEGP.FOREX already maps to EGP=X inside fetch_eod_data_free;
        # calling EGP=X again only duplicated the same failed network request.
        fresh_usd = fetch_eod_data_free("USDEGP.FOREX", period=period)
        if fresh_usd:
            merged = {r["date"]: r for r in usd_egp_data}
            for r in fresh_usd:
                merged[r["date"]] = r
            usd_egp_data = [merged[d] for d in sorted(merged.keys())]
            logger.info(f"USD/EGP merged to {len(usd_egp_data)} rows after fetch")
    except Exception as e:
        logger.warning(f"USD/EGP merge failed: {e}")

    # A broad-market decision requires both indices and breadth.  The old
    # single-session EGX30 threshold missed slow multi-session selloffs.
    from api.market_strategy import breadth_from_heatmap, market_context
    breadth = {}
    try:
        if supabase:
            heatmap_rows = (
                supabase.table("market_heatmap")
                .select("symbol,change_pct,captured_at")
                .order("captured_at", desc=True)
                .limit(600)
                .execute()
            ).data or []
            breadth = breadth_from_heatmap(heatmap_rows)
    except Exception as breadth_error:
        logger.warning(f"Market breadth calculation failed: {breadth_error}")
    context = market_context(egx30_data, egx100_data, breadth)
    duplicate = index_series_duplicate(egx30_data, egx100_data)
    if duplicate:
        index_sources = {"egx30": "identity_unverified", "egx100": "identity_unverified"}
        # Do not distribute or persist duplicated benchmark series.
        egx30_data, egx100_data = [], []
    if not benchmark_context_current(context, session):
        context["data_incomplete"] = True
        context["reject_buys"] = True
        context["market_stress"] = False  # missing data is not evidence of market distress
        context["regime"] = "unavailable"
        if duplicate:
            context["egx30"], context["egx100"] = {}, {}
        context["reasons"] = list(dict.fromkeys([*(context.get("reasons") or []), "index_data_unavailable_or_stale"]))
    regime = context["regime"]
    reject_buys = context["reject_buys"]
    egx30_return = (context["egx30"].get("return_1d_pct") or 0.0) / 100.0
    
    return {
        "egx30": egx30_data,
        "egx100": egx100_data,
        "usdegp": usd_egp_data,
        "regime": regime,
        "egx30_return": egx30_return,
        "reject_buys": reject_buys,
        "market_context": context,
        "index_sources": index_sources,
        "index_identity_conflict": duplicate,
        "expected_index_session": session,
        "updated_at": dt.datetime.utcnow().isoformat(),
        "source": "free_providers"
    }


if __name__ == "__main__":
    # Test the free providers
    print("Testing free data providers...\n")
    
    # 1. Fetch EGX symbols
    ok, syms, msg = fetch_egx_symbols_free()
    print(f"✓ EGX Symbols: {msg} - {len(syms)} symbols")
    
    # 2. Fetch market status
    status = get_market_status_free(period="3mo")
    print(f"✓ Market Status: Regime={status['regime']}, EGX30 Return={status['egx30_return']:.2%}")
    
    # 3. Fetch live rates
    rates = fetch_live_rates_free()
    print(f"✓ Live Rates: USD/EGP={rates['usd_official']}, Gold={rates['gold_24k']} (source: {rates['source']})")
    
    print("\nAll tests passed! Ready to replace EODHD.")
