"""Bounded, causal EGX evidence for authorized manual followups.

Prior completed history + raw TradingView observations no later than the
candidate's own last trade. Never use a market-cache computed_at as a tick.
"""
from datetime import date, datetime, timedelta, timezone
import math

from api.egx_inventory import CACHE_KEY, _validated_snapshot
from api.egx_trading_calendar import EGX_SESSION_CLOSE, is_egx_session
from api.manual_medium import CAIRO, _decimal, _prior_session, _utc_stamp
from api.manual_medium_intraday import parse_observation
from api.market_strategy import market_context
from api.recommendation_freshness import close_quote_health, load_current_close_quote_evidence, quote_health
from api.recommendation_policy import is_corporate_action_gap
from api.trade_liquidity import assess_entry_liquidity

OHLC="symbol,exchange,date,open,high,low,close,volume,updated_at"
BENCHMARKS=(("EGX30","EGX30"),("EGX100EWI","EGX100"))
MAX_SECTOR_STOCKS=120
MIN_COVERAGE=.75
CONTEXT_WINDOW=timedelta(minutes=5)


def _data(query):
    rows=query.execute().data
    if not isinstance(rows,list):
        raise ValueError("query_result_unavailable")
    return rows


def _latest_prior_sector(client,day,sector,inv_symbols):
    """Read one whole prior-close cohort, not a truncated multi-capture window."""
    close=datetime.combine(date.fromisoformat(day),EGX_SESSION_CLOSE,CAIRO).astimezone(timezone.utc)
    end=datetime.combine(date.fromisoformat(day)+timedelta(days=1),datetime.min.time(),CAIRO).astimezone(timezone.utc)
    query=lambda:client.table("market_heatmap").select("symbol,captured_at,sector,cap,exchange")
    stamp=_data(query().eq("exchange","EGX").gte("captured_at",close.isoformat())
          .lt("captured_at",end.isoformat()).order("captured_at",desc=True).limit(1))
    if len(stamp)!=1:
        raise ValueError("prior_sector_cohort_unavailable")
    captured=_utc_stamp(stamp[0]["captured_at"]).isoformat()
    rows=_data(query().eq("exchange","EGX").eq("captured_at",captured).limit(500))
    ids=[r["symbol"] for r in rows if r["symbol"] in inv_symbols]
    if len(ids)!=len(set(ids)) or len(ids)<math.ceil(len(inv_symbols)*.8):
        raise ValueError("prior_sector_cohort_incomplete")
    peer=[r["symbol"] for r in rows if r["symbol"] in inv_symbols and
          str(r.get("sector") or "").strip().lower()==sector.lower() and float(r.get("cap") or 0)>0]
    if not 5<=len(peer)<=MAX_SECTOR_STOCKS:
        raise ValueError("sector_peer_universe_unavailable")
    return peer


def _prior_history(client,symbol,day,*,market="EGX"):
    rows=_data(client.table("stock_prices").select(OHLC).eq("exchange",market).eq("symbol",symbol)
               .lte("date",day).order("date",desc=True).limit(90))
    if len(rows)<55 or len({r["date"] for r in rows})!=len(rows):
        raise ValueError("incomplete_history")
    rows.sort(key=lambda r:r["date"])
    if rows[-1]["date"]!=day:
        raise ValueError("wrong_prior_trading_day")
    for idx,r in enumerate(rows):
        if (r["symbol"]!=symbol or r["exchange"]!=market or not is_egx_session(date.fromisoformat(r["date"]))
                or quote_health(r,r["date"])!="verified"):
            raise ValueError("corrupt_identity_or_history")
        if idx and is_corporate_action_gap(rows[idx-1]["close"],r["open"],r["close"]):
            raise ValueError("historical_price_basis_break")
    return rows


def _point_within(event, candidate):
    return event.session==candidate.session and timedelta(0)<=candidate.as_of-event.as_of<=CONTEXT_WINDOW


def _fundamental_listing(client,symbol,day):
    rows=_data(client.table("stock_fundamentals").select("symbol,exchange,data,name,name_ar")
               .eq("exchange","EGX").eq("symbol",symbol).limit(2))
    inventories=_data(client.table("market_cache").select("payload").eq("country","Egypt")
               .eq("cache_key",CACHE_KEY).limit(2))
    if len(rows)!=1 or len(inventories)!=1:
        raise ValueError("listing_inventory_unavailable")
    base=rows[0]
    details=base.get("data") or {}
    if not isinstance(details,dict) or details.get("isListed") is False or str(details.get("listingStatus") or "").lower() in {
        "suspended","delisted",
    }:
        raise ValueError("stock_not_eligible")
    inv,source,seen=_validated_snapshot(inventories[0]["payload"])
    invset={r["Symbol"] for r in inv}
    if (source.get("source")!="EODHD" or symbol not in invset
            or not 0<=(date.fromisoformat(day)-seen.astimezone(CAIRO).date()).days<=14):
        raise ValueError("symbol_inventory_unverified")
    sector=str(details.get("Sector") or details.get("sector") or details.get("industry") or "").strip()
    if not sector:
        raise ValueError("sector_unverified")
    return base,sector,invset


def _verified_sector(quotes, names, candidate, clock):
    values=[]
    for sym in names:
        try:
            raw=quotes.get(sym) or {}
            price=parse_observation(sym,raw,candidate.session,clock)
            if not _point_within(price,candidate):
                continue
            change=float(raw["change_pct"])
            if not math.isfinite(change) or abs(change)>25:
                continue
            values.append((price,float(price.price*price.volume),change))
        except (ValueError,KeyError,TypeError,OverflowError):
            continue
    if len(values)<max(5,math.ceil(len(names)*MIN_COVERAGE)):
        raise ValueError("sector_latest_quote_coverage_unverified")
    turnover=sum(x[1] for x in values)
    if turnover<=0:
        raise ValueError("sector_turnover_unverified")
    decline=sum(x[2]<0 for x in values)/len(values)
    weighted_return=sum(x[1]*x[2] for x in values)/turnover
    # Independent conservative veto: if breadth and price are both under
    # pressure, never presume missing intraday CMF would exempt this watch.
    block=weighted_return<=-1 and decline>=.6
    return {"available":True,"blocked":block,"session":candidate.session,
            "observed_at":min(x[0].as_of for x in values).isoformat(),"samples":len(values),
            "expected_samples":len(names),"weighted_change_pct":weighted_return,
            "declining_fraction":decline,"basis":"delayed_verified_quotes_conservative_sector_pressure"}


def _verified_benchmark(client,quotes,candidate,clock,prior):
    histories=[]
    timestamps=[]
    for provider,stored in BENCHMARKS:
        point=parse_observation(provider,quotes.get(provider) or {},candidate.session,clock,allow_index=True)
        if not _point_within(point,candidate):
            raise ValueError("official_benchmark_quote_not_causal")
        history=_prior_history(client,stored,prior,market="INDX")
        market_px=float(point.price)
        reported=float((quotes[provider] or {}).get("change_pct"))
        computed=100*(market_px/float(history[-1]["close"])-1)
        if not math.isfinite(reported) or abs(computed-reported)>.04:
            raise ValueError("official_benchmark_quote_basis_mismatch")
        timestamps.append(point.as_of)
        series=history+[{"date":candidate.session,"close":market_px}]
        histories.append((series,computed))
    data=market_context(histories[0][0],histories[1][0])
    if data.get("date")!=candidate.session or data.get("data_incomplete") is not False:
        raise ValueError("official_benchmark_stale_or_duplicate")
    return {"available":True,"blocked":data.get("reject_buys") is not False,
            "session":candidate.session,"observed_at":min(timestamps).isoformat(),
            "regime":data.get("regime"),"egx30_return_pct":histories[0][1],
            "egx100_return_pct":histories[1][1],"basis":"canonical_egx_indexes_delayed_verified_point"}


def _technical_features(prices,raw,point,market):
    import pandas as pd
    from api.stock_ai import add_technical_indicators
    fields=("open","high","low","close","volume")
    overlay=dict(date=point.session,**{k:float(_decimal(raw[k])) for k in fields})
    if _decimal(overlay["close"])!=point.price:
        raise ValueError("technical_quote_changed")
    data=pd.DataFrame(prices+[overlay]).set_index("date")[list(fields)].astype(float)
    calculated=add_technical_indicators(data).iloc[-1]
    ratio=float(point.price)/float(calculated["EMA_50"])
    baseline=sum(float(r["volume"]) for r in prices[-20:])/20
    rvol=float(point.volume)/baseline
    change_pct=100*(float(point.price)/float(prices[-1]["close"])-1)
    if not math.isfinite(float(raw["change_pct"])) or abs(change_pct-float(raw["change_pct"]))>.04:
        raise ValueError("stock_change_basis_mismatch")
    values={"adx_14":float(calculated["ADX_14"]),"cmf_20":float(calculated["CMF_20"]),
            "close_to_ema50":ratio,"r_vol":rvol,"relative_strength_pct":change_pct-market["egx30_return_pct"]}
    if not all(math.isfinite(v) for v in values.values()):
        raise ValueError("intraday_indicators_unverified")
    return {"values":values,"as_of":point.as_of.isoformat(),"reference_price":str(point.price),
            "source":"causal_same_quote_and_daily_history"}


def load_causal_intraday_context(client,review,candidate,raw,clock,*,quote_fetch=None):
    """No external model/GSC/EODHD calls; a bounded second quote batch for actual peers."""
    plan=review["plan"]
    day,sym=candidate.session,candidate.symbol
    prior=_prior_session(date.fromisoformat(day))
    base,sector,inventory=_fundamental_listing(client,sym,day)
    histories=_prior_history(client,sym,prior)
    verified=load_current_close_quote_evidence(client,prior)
    if close_quote_health(histories[-1],sym,prior,verified,require_trading=True)!="verified":
        raise ValueError("previous_cash_quote_unverified")
    if _decimal(histories[-1]["close"])!=_decimal(plan["reference_close"]):
        raise ValueError("approved_prior_close_changed")
    peers=_latest_prior_sector(client,prior,sector,inventory)
    if sym not in peers:
        raise ValueError("watch_missing_from_verified_sector_cohort")
    live_source=quote_fetch is None
    if live_source:
        from api.scanner_alerts_engine import _fetch_egx_timestamped_quotes
        def quote_fetch(symbols,stamp,diag):
            return _fetch_egx_timestamped_quotes(symbols,stamp,diag,allow_egx_benchmark_indices=True)
    names=list(dict.fromkeys([p for p,_ in BENCHMARKS]+[s for s in peers if s!=sym]))
    points=quote_fetch(names,clock,{})
    if not isinstance(points,dict):
        raise ValueError("causal_context_quote_map_unverified")
    points[sym]=raw
    # A pending watch verified at clock may have become stale while retrieving
    # context. Observe the returned timing again; the publication adapter
    # independently rechecks the original candidate after its durable claim.
    final_clock=max(_utc_stamp(clock),datetime.now(timezone.utc)) if live_source else _utc_stamp(clock)
    cap_context=_verified_benchmark(client,points,candidate,final_clock,prior)
    sector_context=_verified_sector(points,peers,candidate,final_clock)
    from api.corporate_actions_engine import PRICE_ADJUSTING_ACTION_TYPES, _price_adjusting_evidence
    raw_actions=_data(client.table("corporate_actions").select("symbol,action_type,action_date,published_at,details,url,source")
           .eq("exchange","EGX").eq("symbol",sym).in_("action_type",list(PRICE_ADJUSTING_ACTION_TYPES))
           .gte("action_date",day).lte("action_date",day).limit(20))
    action_safe=not any(_price_adjusting_evidence(a) for a in raw_actions) and not is_corporate_action_gap(
        histories[-1]["close"],raw["open"],raw["close"])
    existing=_data(client.table("scan_results").select("id,created_at,status").eq("exchange","EGX")
                   .eq("symbol",sym).eq("is_public",True).eq("signal","BUY")
                   .gte("created_at",(_utc_stamp(clock)-timedelta(days=7)).isoformat()).limit(2))
    open_rows=_data(client.table("scan_results").select("id,status").eq("exchange","EGX")
                    .eq("symbol",sym).eq("is_public",True).eq("status","open").limit(2))
    causal_quote={"date":day,"close":str(candidate.price),"volume":str(candidate.volume)}
    liquidity=assess_entry_liquidity(histories+[causal_quote],day)
    return {"market":cap_context,"sector":sector_context,"listed_verified":True,
            "historical_liquidity":liquidity.get("eligible") is True,"corporate_action_ok":action_safe,
            "active_or_in_cooldown":bool(existing or open_rows),
            "features":_technical_features(histories,raw,candidate,cap_context),
            "display_name":base.get("name_ar") or base.get("name") or sym}
