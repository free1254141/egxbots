"""Bounded delayed-point reviews for live public EGX Medium positions."""
from datetime import datetime, time, timedelta, timezone

from api.egx_trading_calendar import is_egx_session
from api.manual_medium import CAIRO, _decimal, _utc_stamp
from api.manual_medium_intraday import compare_same_day_verified_point, parse_observation
from api.manual_medium_observed_lifecycle import load_observed_entry_claim
from api.recommendation_freshness import close_quote_health
from api.recommendation_policy import LIVE_MEDIUM_TREND_VERSION, is_corporate_action_gap, medium_trend_adjustment

_ENTRY_DAY_LIMIT=20
_OLDER_POSITION_LIMIT=30
_SCAN_FIELDS=("id,status,updated_at,created_at,entry_price,exit_price,last_close,target_price,stop_loss,"
              "profit_loss_pct,rich_details,adjustments,batch_id,model_name,symbol,exchange,is_public,signal,"
              "precision,risk_adjusted_return")


def _rows(query):
    data=query.execute().data
    if not isinstance(data,list):
        raise ValueError("database_read_unavailable")
    return data


def _persist_point(client,rec,decision,now):
    proof=decision["observation"]
    day=now.astimezone(CAIRO).date().isoformat()
    entry=float(_decimal(rec["entry_price"]))
    px=float(_decimal(proof["price"]))
    pct=round((px/entry-1)*100,4)
    details=rec.get("rich_details") or {}
    old=dict(details.get("evaluation") or {})
    hold=decision["status"]=="holding"
    if not hold and decision["status"]!="verified_exit_point":
        return {"status":"unchanged"}
    clock=now.astimezone(timezone.utc).replace(tzinfo=None).isoformat()
    observed_at=proof.get("as_of")
    lifecycle=dict(old)
    lifecycle["last_intraday_observed_at"]=observed_at or old.get("last_intraday_observed_at")
    lifecycle["last_observed_point"]=proof
    lifecycle["live_management_policy"]=LIVE_MEDIUM_TREND_VERSION
    if not hold:
        lifecycle.update(exit_reason=decision["reason"],closed_on=day,
                         exit_evidence=proof,execution="observed_exit_price_not_broker_fill")
        if "prior_stop_basis" in decision:
            lifecycle["prior_stop_basis"]=decision["prior_stop_basis"]
        else:
            lifecycle["sessions_held"]=0
    data={"updated_at":clock,"last_close":px,"profit_loss_pct":pct,
          "rich_details":{**details,"evaluation":lifecycle}}
    adjustment=None
    if hold:
        # The same entry-day high/low may predate publication. Never give
        # them to the trend ratchet, even if this point is the official close.
        adjustment=medium_trend_adjustment(
            entry,rec["target_price"],rec["stop_loss"],px,effective_after=day,
            timestamp=observed_at or proof["row_verified_at"],
        )
        if adjustment:
            lifecycle["trend_adjusted_from"]=proof
            previous=rec.get("adjustments")
            data["adjustments"]=(previous if isinstance(previous,list) else [])+[adjustment]
            if "new_target" in adjustment:
                data["target_price"]=adjustment["new_target"]
            if "new_stop" in adjustment:
                data["stop_loss"]=adjustment["new_stop"]
    status="open" if hold else "win" if px>=entry else "loss"
    if not hold:
        data.update(status=status,exit_price=px)
    write=client.table("scan_results").update(data).eq("id",rec["id"]).eq("status","open").eq(
        "updated_at",rec["updated_at"])
    if "prior_stop_basis" in decision:
        write=write.eq("is_public",True).eq("exchange","EGX").eq("stop_loss",rec["stop_loss"])
    write.execute()
    found=_rows(client.table("scan_results").select("id,status,updated_at,rich_details,target_price,stop_loss,adjustments,exit_price")
                .eq("id",rec["id"]).eq("status",status).eq("updated_at",clock).limit(1))
    if (len(found)!=1 or (found[0].get("rich_details") or {}).get("evaluation")!=lifecycle
            or any(found[0].get(field)!=data[field] for field in ("target_price","stop_loss","adjustments","exit_price") if field in data)):
        return {"status":"unknown","reason":"observed_update_unconfirmed"}
    if hold:
        return {"status":"holding","reason":"verified_trend_levels_raised" if adjustment else "verified_point_stop_intact"}
    from api.recommendation_events import record_event,event_values
    event=record_event(client,rec["id"],"recommendation_closed",old_values=event_values(rec),new_values=data,
        price_at_event=px,source=("public_medium_delayed_stop" if "prior_stop_basis" in decision else "manual_medium_observed"),
        event_date=day,initial_status="blocked_read_only",
        event_identity=observed_at or "verified_session_close:"+proof["row_verified_at"])
    if not event:
        # Best-effort rollback, same as the existing daily evaluator. Never
        # overwrite a concurrent version and never notify on uncertain state.
        originals={field:rec.get(field) for field in ("status","last_close","profit_loss_pct","rich_details",
                 "exit_price","updated_at")}
        client.table("scan_results").update(originals).eq("id",rec["id"]).eq("status",status).eq(
            "updated_at",clock).execute()
        return {"status":"unknown","reason":"observed_exit_event_not_confirmed"}
    return {"status":"closed_observed","reason":decision["reason"],"provider_or_close_price":str(px)}


def _stored_utc(value):
    # scan_results.created_at/updated_at are UTC; legacy writers stored them
    # without offset. Never grant this exception to a provider quote clock.
    stamp=datetime.fromisoformat(str(value).replace("Z","+00:00"))
    return _utc_stamp(stamp if stamp.tzinfo is not None else stamp.replace(tzinfo=timezone.utc))


def _previous_session(day):
    prior=day-timedelta(days=1)
    for _ in range(15):
        if is_egx_session(prior):
            return prior.isoformat()
        prior-=timedelta(days=1)
    raise ValueError("prior_session_unavailable")


def _prior_stop_decision(rec,raw,now,previous_session):
    """Use only the exact later-session last price, not cumulative OHLC."""
    try:
        day=now.astimezone(CAIRO).date().isoformat()
        created=_stored_utc(rec["created_at"])
        changed=_stored_utc(rec["updated_at"])
        if (rec.get("exchange")!="EGX" or rec.get("is_public") is not True or rec.get("status")!="open"
                or rec.get("signal")!="BUY" or created.astimezone(CAIRO).date().isoformat()>=day
                or changed.astimezone(CAIRO).date().isoformat()>=day or changed<created):
            return {"status":"unchanged","reason":"prior_stop_version_not_stable"}
        details=rec.get("rich_details") or {}
        life=details.get("evaluation") or {}
        last=life.get("last_observed_point") or {}
        snap=details.get("entry_snapshot") or {}
        previous_close=_decimal(rec["last_close"])
        stop=_decimal(rec["stop_loss"])
        verified_close=(
            ((details.get("data_health") or {}).get("reason")=="verified")
            or (last.get("kind")=="certified_daily_close" and last.get("session")==previous_session
                and _decimal(last["price"])==previous_close)
            or (snap.get("price_date")==previous_session and snap.get("execution")=="published_close_reference_not_broker_fill"
                and _utc_stamp(snap["close_verified_at"])<=changed and previous_close==_decimal(rec["entry_price"]))
        )
        if life.get("last_evaluated_date")!=previous_session or not verified_close:
            return {"status":"unchanged","reason":"previous_close_and_barriers_unverified"}
        point=parse_observation(rec["symbol"],raw,day,now)
        if point.as_of<=changed:
            return {"status":"unchanged","reason":"quote_predates_last_published_levels"}
        if point.price>=stop:
            return {"status":"holding","reason":"prior_stop_intact"}
        if is_corporate_action_gap(previous_close,raw["open"],point.price,drop_threshold=.12):
            return {"status":"unchanged","reason":"possible_corporate_action_gap_wait_for_certified_close"}
        return {"status":"verified_exit_point","reason":"observed_stop_hit","observation":point.evidence(),
                "prior_stop_basis":{"session":previous_session,"stop_loss":float(stop),"version_at":changed.isoformat()}}
    except (AttributeError,KeyError,TypeError,ValueError,OverflowError):
        return {"status":"unchanged","reason":"prior_session_point_or_basis_unverified"}


def _possible_current_actions(client,symbols,day):
    """A known action is a veto, not an intraday price rebase."""
    from api.corporate_actions_engine import PRICE_ADJUSTING_ACTION_TYPES
    query_symbols=list(dict.fromkeys(code for sym in symbols for code in (sym,f"{sym}.EGX",f"{sym}.CA")))
    conditions=",".join(f"{field}.eq.{day}" for field in
                       ("action_date","details->>effective_ex_date","details->>ex_date","details->>effective_date"))
    rows=_rows(client.table("corporate_actions").select("symbol").eq("exchange","EGX")
               .in_("symbol",query_symbols).in_("action_type",list(PRICE_ADJUSTING_ACTION_TYPES))
               .or_(conditions).limit(100))
    if len(rows)>=100:
        raise ValueError("incomplete_action_veto_query")
    return {str(row["symbol"]).split(".",1)[0] for row in rows}


def _close_decision(rec,row,versions,now,entry_day):
    if close_quote_health(row,rec["symbol"],entry_day,versions,require_trading=True)!="verified":
        return {"status":"unchanged","reason":"same_day_close_unverified"}
    life=rec["rich_details"].get("evaluation") or {}
    stamp=_utc_stamp(versions[rec["symbol"]])
    if stamp>now or life.get("last_observed_point",{}).get("row_verified_at")==stamp.isoformat():
        return {"status":"unchanged","reason":"close_version_unusable_or_repeated"}
    from api.egx_trading_calendar import EGX_SESSION_CLOSE
    published=_utc_stamp(rec["created_at"])
    official_date=now.astimezone(CAIRO).date()
    settle=datetime.combine(official_date,EGX_SESSION_CLOSE,CAIRO)
    # Calendar's 14:35 is a settlement buffer, not the trading close.
    if published>=settle.replace(minute=30):
        return {"status":"unchanged","reason":"cannot_order_entry_and_close"}
    px=_decimal(row["close"])
    why="observed_stop_hit" if px<_decimal(rec["stop_loss"]) else None
    return {"status":"verified_exit_point" if why else "holding",
            "reason":why or "stop_intact",
            "observation":{"kind":"certified_daily_close","session":entry_day,"price":str(px),
                           "row_verified_at":stamp.isoformat(),"source":"certified_daily_close_not_tick"}}


def review_active_same_day_observed_watches(client,phase,*,clock=None,quote_fetch=None,close_versions=None):
    """Review entry-day manual watches plus a bounded older-trade stop lane."""
    from api.manual_medium_activate import lifecycle_ready
    manual_ready=lifecycle_ready()
    if phase not in {"morning","midday","close"}:
        return {"status":"invalid_phase"}
    if phase=="close" and not manual_ready:
        return {"status":"disabled_pending_watches_only"}
    try:
        clock=clock or (lambda:datetime.now(timezone.utc))
        at=_utc_stamp(clock())
        day=at.astimezone(CAIRO).date()
        lower=datetime.combine(day,datetime.min.time(),CAIRO).astimezone(timezone.utc).isoformat()
        if phase!="close" and (not is_egx_session(day) or
                not time(10,15)<=at.astimezone(CAIRO).time()<=time(14,55)):
            return {"status":"outside_delayed_quote_window"}
        entries=_rows(client.table("scan_results").select(_SCAN_FIELDS)
                      .eq("model_name","manual_reviewed").eq("exchange","EGX").eq("is_public",True)
                      .eq("status","open").gte("created_at",lower).limit(_ENTRY_DAY_LIMIT)) if manual_ready else []
        accepted=[]
        for rec in entries:
            try:
                if load_observed_entry_claim(client,rec)[0]==day.isoformat():
                    accepted.append(rec)
            except (AttributeError,TypeError,KeyError,ValueError):
                continue
        older=[]
        older_limit_hit=False
        if phase!="close":
            earlier=_rows(client.table("scan_results").select(_SCAN_FIELDS)
                          .eq("exchange","EGX").eq("is_public",True).eq("status","open").eq("signal","BUY")
                          .lt("created_at",lower).order("created_at",desc=False).order("id",desc=False)
                          .limit(_OLDER_POSITION_LIMIT+1))
            older_limit_hit=len(earlier)>_OLDER_POSITION_LIMIT
            previous_session=_previous_session(day)
            for rec in earlier[:_OLDER_POSITION_LIMIT]:
                if rec.get("model_name")=="manual_reviewed":
                    try:
                        if not manual_ready or load_observed_entry_claim(client,rec)[0]>=day.isoformat():
                            continue
                    except (AttributeError,TypeError,KeyError,ValueError):
                        continue
                older.append(rec)
        if not accepted and not older:
            return {"status":"no_confirmed_same_day_watches"}
        syms=list(dict.fromkeys(r["symbol"] for r in accepted+older))
        if phase=="close":
            cols="symbol,exchange,open,high,low,close,volume,date,updated_at"
            rows=_rows(client.table("stock_prices").select(cols).eq("exchange","EGX").eq("date",day.isoformat())
                        .in_("symbol",syms).limit(len(syms)*2))
            if len(rows)!=len({r["symbol"] for r in rows}):
                raise ValueError("ambiguous_same_day_closes")
            points={r["symbol"]:r for r in rows}
        else:
            if quote_fetch is None:
                from api.scanner_alerts_engine import _fetch_egx_timestamped_quotes
                quote_fetch=_fetch_egx_timestamped_quotes
            points=quote_fetch(syms,at,{})
        verified={}
        for rec in accepted:
            now=_utc_stamp(clock())
            if phase=="close":
                decision=_close_decision(rec,points.get(rec["symbol"]),close_versions or {},now,day.isoformat())
            else:
                details=rec["rich_details"]
                evaluation=details.get("evaluation") or {}
                if (evaluation.get("last_observed_point") or {}).get("kind")=="certified_daily_close":
                    decision={"status":"unchanged","reason":"session_close_already_observed"}
                else:
                    decision=compare_same_day_verified_point(details["entry_snapshot"]["quote_receipt"],
                        points.get(rec["symbol"]) or {},now,published_at=rec["created_at"],target=rec["target_price"],
                        stop=rec["stop_loss"],last_seen=evaluation.get("last_intraday_observed_at"),stop_only=True)
            if decision["status"] in {"verified_exit_point","holding"}:
                verified[str(rec["id"])]=_persist_point(client,rec,decision,now)
            else:
                verified[str(rec["id"])]=decision
        prior_reviews={}
        breaches=[]
        for rec in older:
            decision=_prior_stop_decision(rec, points.get(rec["symbol"]) or {}, _utc_stamp(clock()), previous_session)
            if decision["status"]=="verified_exit_point":
                breaches.append((rec,decision))
            else:
                prior_reviews[str(rec["id"])]=decision
        if breaches:
            try:
                vetoes=_possible_current_actions(client,{rec["symbol"] for rec,_ in breaches},day.isoformat())
            except Exception:
                vetoes=None
            for rec,decision in breaches:
                if vetoes is None or rec["symbol"] in vetoes:
                    verdict={"status":"unchanged","reason":"price_adjusting_action_review_required"}
                else:
                    verdict=_persist_point(client,rec,decision,_utc_stamp(clock()))
                prior_reviews[str(rec["id"])]=verdict
        return {"status":"checked","active_reviews":verified,"prior_reviews":prior_reviews,
                "prior_capacity_reached":older_limit_hit}
    except Exception:
        return {"status":"same_day_review_unavailable"}
