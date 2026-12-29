"""Trusted adapters and close lane. No side effects on import; feature flags off."""
from __future__ import annotations
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import json
import math
import os
from uuid import UUID, uuid5

from api.manual_medium import (
    CAIRO, EGX_SESSION_CLOSE, MAX_PENDING_WATCHES, PLAN_KEY_PREFIX, CheckpointLedger,
    Policy, RegistrationAdapter, ReviewedManualDecision, _decimal, _prior_session, _display_window,
    _project_watch_payload, _utc_stamp, confirm_watched_entry, stage_watch_list,
    validated_close_rules,
)
from api.recommendation_freshness import close_quote_health, load_current_close_quote_evidence, quote_health

AUTO_UUID_NS = UUID("ecf114e9-3f81-4afe-9cb0-41067c4d5461")


def enabled(name):
    return os.getenv(name, "").strip().lower() in {"true","1","yes","on"}


def _policy():
    from api.daily_bot_run import _profit_protection_policy
    return Policy(max(1,min(5,int(os.getenv("PUBLIC_RECOMMENDATION_DAILY_LIMIT","2")))),
                  max(1,min(30,int(os.getenv("PUBLIC_RECOMMENDATION_ROLLING_LIMIT","20")))),
                  max(1,min(20,int(os.getenv("PUBLIC_RECOMMENDATION_OPEN_LIMIT","10")))),
                  max(1,int(os.getenv("PUBLIC_RECOMMENDATION_MAX_HOLD_SESSIONS","20"))),
                  _profit_protection_policy() if os.getenv("PUBLIC_PROFIT_PROTECTION_ENABLED","true").lower()
                    in {"1","true","yes","on"} else {})


def _rows(result):
    data = result.data
    if not isinstance(data,list):
        raise ValueError("unexpected_database_result")
    return data


def _by_symbol(rows, symbols, exchange="EGX"):
    acc = {}
    for row in rows:
        sym = row.get("symbol")
        if row.get("exchange") != exchange or sym not in symbols or sym in acc:
            raise ValueError("unexpected_or_duplicate_symbol_row")
        acc[sym] = row
    return acc


def _sector_evidence(rows, session, inventory, market_gate, now):
    from api.market_strategy import sector_snapshot
    grouped = defaultdict(list)
    prior = _prior_session(date.fromisoformat(session))
    for row in rows:
        if row.get("exchange") != "EGX" or row.get("symbol") not in inventory:
            continue
        t = _utc_stamp(row.get("captured_at"))
        day = t.astimezone(CAIRO).date()
        if day.isoformat() in {session,prior} and datetime.combine(day, EGX_SESSION_CLOSE, CAIRO) <= t <= now:
            grouped[t].append(row)
    picked = {}
    for stamp in sorted(grouped, reverse=True):
        group = grouped[stamp]
        day_s = stamp.astimezone(CAIRO).date().isoformat()
        # Never mix symbols from multiple captures or fallback to an earlier
        # cohort when a newer same-day capture is incomplete.
        if day_s in picked:
            continue
        if len({r["symbol"] for r in group}) != len(group) or len(group) < math.ceil(0.8*len(inventory)):
            picked[day_s] = []
        else:
            picked[day_s] = group
    if not picked.get(session):
        return {"date":None,"sectors":{}}
    previous = picked.get(prior, [])
    # Existing sector policy treats first-ten-day timestamps as dates; normalize
    # only after selecting whole cohorts in Cairo to preserve session identity.
    both = [{**r,"captured_at":day+"T14:35:00+02:00"} for day,g in ((prior,previous),(session,picked[session])) for r in g]
    return sector_snapshot(both,market_stress=bool((market_gate.get("market_context") or {}).get("market_stress")))


def fetch_admission(client, symbols, session, *, verified_quotes=None, now=None):
    from api.egx_inventory import CACHE_KEY, _validated_snapshot
    from api.market_status_gate import should_reject_new_buys
    from api.trade_liquidity import candidate_liquidity

    now = _utc_stamp(now or datetime.now(timezone.utc))
    symbols = list(dict.fromkeys(symbols))
    if not symbols or len(symbols)>MAX_PENDING_WATCHES:
        raise ValueError("bounded_symbol_set_required")
    day = date.fromisoformat(session)
    ver = (load_current_close_quote_evidence(client, session)
           if verified_quotes is None else verified_quotes)
    gate = should_reject_new_buys()
    inv_data = _rows(client.table("market_cache").select("payload").eq("cache_key",CACHE_KEY).eq("country","Egypt").limit(2).execute())
    if len(inv_data)!=1:
        raise ValueError("inventory_missing_or_not_unique")
    inv_rows, inv_meta, observed = _validated_snapshot(inv_data[0]["payload"])
    inv_set = {r["Symbol"] for r in inv_rows}
    inv = {"source":inv_meta["source"],"observed_at":observed.isoformat(),"symbols":inv_set}
    bars = _by_symbol(_rows(client.table("stock_prices").select("symbol,exchange,date,open,high,low,close,volume,updated_at")
               .eq("exchange","EGX").eq("date",session).in_("symbol",symbols).limit(2*len(symbols)).execute()),symbols)
    funds = _by_symbol(_rows(client.table("stock_fundamentals").select("symbol,exchange,data,name,name_ar")
                .eq("exchange","EGX").in_("symbol",symbols).limit(2*len(symbols)).execute()),symbols)
    lo = datetime.combine(date.fromisoformat(_prior_session(day)), EGX_SESSION_CLOSE, CAIRO).astimezone(timezone.utc)
    up = datetime.combine(day+timedelta(days=1),datetime.min.time(),CAIRO).astimezone(timezone.utc)
    market_rows = _rows(client.table("market_heatmap").select("symbol,exchange,sector,change_pct,cmf_20,cap,captured_at")
                  .eq("exchange","EGX").gte("captured_at",lo.isoformat()).lt("captured_at",up.isoformat())
                  .order("captured_at",desc=True).limit(1000).execute())
    sectors = _sector_evidence(market_rows,session,inv_set,gate,now)
    liquid = candidate_liquidity(client,symbols,session)
    result = {}
    for symbol in symbols:
        row, f = bars.get(symbol), funds.get(symbol) or {}
        details = f.get("data") or {}
        if isinstance(details,str):
            details=json.loads(details)
        if not isinstance(details,dict):
            raise ValueError("invalid_fundamentals")
        inactive = details.get("isListed") is False or str(details.get("listingStatus","")).strip().lower() in {"delisted","suspended"}
        result[symbol] = dict(quote=row,verified_quotes=ver,market_gate=gate,inventory=inv,
                              eligible={} if inactive or not row else dict(symbol=symbol,exchange="EGX",date=session,
                                        last_close=row["close"],entry_liquidity=liquid[symbol]),
                              sectors=sectors,sector=str(details.get("Sector") or details.get("sector") or details.get("industry") or "").strip(),
                              name=f.get("name_ar") or f.get("name") or symbol)
    return result


def admin_stage_reviewed_watch(client, approval, *, now=None):
    now=_utc_stamp(now or datetime.now(timezone.utc))
    from api.egx_trading_calendar import is_egx_session
    day = date.fromisoformat(approval.session)
    if day != now.astimezone(CAIRO).date() or not is_egx_session(day):
        return {"status":"rejected","reason":"session_not_current"}
    if now >= datetime.combine(day,EGX_SESSION_CLOSE,CAIRO):
        return {"status":"rejected","reason":"session_expired"}
    prior = _prior_session(day)
    evidence=fetch_admission(client,[p.symbol for p in approval.items],prior,now=now)
    return stage_watch_list(CheckpointLedger(client),approval,evidence,now,_policy(),home_support_verified=True)


def _technical_values(client, symbol, session, evidence):
    import pandas as pd
    from api.stock_ai import add_technical_indicators
    from api.recommendation_policy import is_corporate_action_gap
    rows = _rows(client.table("stock_prices").select("symbol,exchange,date,open,high,low,close,volume,updated_at")
                 .eq("exchange","EGX").eq("symbol",symbol).lte("date",session).order("date",desc=True).limit(80).execute())
    rows.sort(key=lambda r:str(r.get("date") or ""))
    if len(rows)<50 or len({r.get("date") for r in rows})!=len(rows):
        raise ValueError("technical_history_incomplete")
    if rows[-1] != evidence["quote"]:
        raise ValueError("technical_reference_changed")
    for ix,row in enumerate(rows):
        if row.get("exchange")!="EGX" or row.get("symbol")!=symbol or quote_health(row,row.get("date"))!="verified":
            raise ValueError("technical_history_invalid")
        if ix>=max(1,len(rows)-50) and is_corporate_action_gap(rows[ix-1]["close"],row["open"],row["close"]):
            raise ValueError("technical_history_corporate_action")
    df=pd.DataFrame(rows).set_index("date")[["open","high","low","close","volume"]].astype(float)
    last=add_technical_indicators(df).iloc[-1]
    return {"adx_14":float(last["ADX_14"]), "cmf_20":float(last["CMF_20"]),
            "r_vol":float(last["R_VOL"]), "close_to_ema50":float(last["Close"]/last["EMA_50"])}


def activate_reviewed_watches_at_close(client, verified_quotes, *, now=None, loader=fetch_admission, technical=_technical_values):
    if not enabled("PUBLIC_MANUAL_MEDIUM_ACTIVATION_ENABLED"):
        return {"status":"disabled","confirmed_count":0,"outcomes":[]}
    now=_utc_stamp(now or datetime.now(timezone.utc))
    day=now.astimezone(CAIRO).date()
    from api.egx_trading_calendar import is_egx_session
    if not is_egx_session(day) or now < datetime.combine(day,EGX_SESSION_CLOSE,CAIRO):
        return {"status":"pending","confirmed_count":0,"outcomes":[]}
    if now >= _display_window(day)[1]:
        return {"status":"expired","confirmed_count":0,"outcomes":[]}
    ledger=CheckpointLedger(client)
    cp=ledger.read(PLAN_KEY_PREFIX+day.isoformat())
    if not cp:
        return {"status":"no_plans","confirmed_count":0,"outcomes":[]}
    payload=cp["payload"]
    plans=_project_watch_payload(payload,day)
    if not plans:
        return {"status":"invalid_plan","confirmed_count":0,"outcomes":[]}
    outcomes=[]
    for row in plans:
        symbol=row["symbol"]
        try:
            rules=validated_close_rules((payload.get("close_rules") or {}).get(row["id"],[]))
            if not rules:
                outcomes.append({"symbol":symbol,"status":"manual_review_needed"})
                continue
            def check_fresh(_=None):
                e=loader(client,[symbol],day.isoformat(),verified_quotes=verified_quotes,now=now)[symbol]
                if close_quote_health(e["quote"],symbol,day.isoformat(),verified_quotes,require_trading=True)!="verified":
                    raise ValueError("current_close_unverified")
                entry=_decimal(e["quote"]["close"])
                if not _decimal(row["entry_trigger"])<=entry<=_decimal(row["entry_ceiling"]):
                    raise ValueError("outside_approved_entry_range")
                values=technical(client,symbol,day.isoformat(),e)
                if not all(metric in values and math.isfinite(values[metric]) and values[metric]>=minimum
                           for metric,minimum in rules):
                    raise ValueError("reviewed_technical_conditions_not_met")
                return e
            e=check_fresh()
            q=e["quote"]
            # Stable approval identity derived from the reviewed immutable plan.
            # The activation timestamp is the quote version; not a human claim
            # of having submitted a broker order or voted via an AI model.
            activation_id=uuid5(AUTO_UUID_NS,row["id"])
            review=ReviewedManualDecision(activation_id,symbol,e["name"],day.isoformat(),str(q["close"]),
                        str(row["target_price"]),str(row["stop_loss"]),q["updated_at"],_utc_stamp(q["updated_at"]),
                        watch_plan_id=UUID(row["id"]),technical_conditions_confirmed=True,activation_mode="approved_numeric_rules")
            adapter=RegistrationAdapter(client,check_fresh,clock=lambda:now)
            out=confirm_watched_entry(ledger,adapter,review,_policy(),presentation_ready=True)
            outcomes.append({"symbol":symbol,"status":out["status"],"reason":out["reason"],
                             **({"row_id":out["row_id"]} if out.get("row_id") else {})})
        except ValueError as exc:
            outcomes.append({"symbol":symbol,"status":"not_activated","reason":str(exc)[:100]})
        except Exception:
            outcomes.append({"symbol":symbol,"status":"unavailable","reason":"activation_evidence_unavailable"})
    confirmed=sum(x["status"]=="confirmed" for x in outcomes)
    return {"status":"evaluated","confirmed_count":confirmed,"outcomes":outcomes}

