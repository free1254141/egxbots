"""Lifecycle updates for only the entry day of verified manual observations."""
from datetime import datetime, timezone

from api.manual_medium import CAIRO, _decimal, _utc_stamp
from api.manual_medium_intraday import compare_same_day_verified_point
from api.manual_medium_observed_lifecycle import load_observed_entry_claim
from api.recommendation_freshness import close_quote_health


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
    details=rec["rich_details"]
    old=dict(details.get("evaluation") or {})
    hold=decision["status"]=="holding"
    if not hold and decision["status"]!="verified_exit_point":
        return {"status":"unchanged"}
    clock=now.astimezone(timezone.utc).replace(tzinfo=None).isoformat()
    observed_at=proof.get("as_of")
    lifecycle=dict(old)
    lifecycle["last_intraday_observed_at"]=observed_at or old.get("last_intraday_observed_at")
    lifecycle["last_observed_point"]=proof
    if not hold:
        lifecycle.update(exit_reason=decision["reason"],closed_on=day,sessions_held=0,
                         exit_evidence=proof,execution="observed_exit_price_not_broker_fill")
    data={"updated_at":clock,"last_close":px,"profit_loss_pct":pct,
          "rich_details":{**details,"evaluation":lifecycle}}
    status="open" if hold else "win" if px>=entry else "loss"
    if not hold:
        data.update(status=status,exit_price=px)
    client.table("scan_results").update(data).eq("id",rec["id"]).eq("status","open").eq(
        "updated_at",rec["updated_at"]).execute()
    found=_rows(client.table("scan_results").select("id,status,updated_at,rich_details")
                .eq("id",rec["id"]).eq("status",status).eq("updated_at",clock).limit(1))
    if len(found)!=1 or (found[0].get("rich_details") or {}).get("evaluation")!=lifecycle:
        return {"status":"unknown","reason":"observed_update_unconfirmed"}
    if hold:
        return {"status":"holding","reason":"verified_point_between_barriers"}
    from api.recommendation_events import record_event,event_values
    event=record_event(client,rec["id"],"recommendation_closed",old_values=event_values(rec),new_values=data,
        price_at_event=px,source="manual_medium_observed",event_date=day,initial_status="blocked_read_only",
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
    why=("observed_stop_hit" if px<=_decimal(rec["stop_loss"])
         else "observed_target_hit" if px>=_decimal(rec["target_price"]) else None)
    return {"status":"verified_exit_point" if why else "holding",
            "reason":why or "between_barriers",
            "observation":{"kind":"certified_daily_close","session":entry_day,"price":str(px),
                           "row_verified_at":stamp.isoformat(),"source":"certified_daily_close_not_tick"}}


def review_active_same_day_observed_watches(client,phase,*,clock=None,quote_fetch=None,close_versions=None):
    """Only exact already-published records, no full entry-day OHLC barrier check."""
    from api.manual_medium_activate import lifecycle_ready
    if not lifecycle_ready():
        return {"status":"disabled_pending_watches_only"}
    if phase not in {"morning","midday","close"}:
        return {"status":"invalid_phase"}
    try:
        clock=clock or (lambda:datetime.now(timezone.utc))
        at=_utc_stamp(clock())
        day=at.astimezone(CAIRO).date()
        lower=datetime.combine(day,datetime.min.time(),CAIRO).astimezone(timezone.utc).isoformat()
        entries=_rows(client.table("scan_results").select("id,status,updated_at,created_at,entry_price,exit_price,last_close,"
             "target_price,stop_loss,profit_loss_pct,rich_details,batch_id,model_name,symbol,exchange,is_public,signal,"
             "precision,risk_adjusted_return").eq("model_name","manual_reviewed").eq("exchange","EGX").eq("is_public",True)
             .eq("status","open").gte("created_at",lower).limit(20))
        accepted=[]
        for rec in entries:
            try:
                if load_observed_entry_claim(client,rec)[0]==day.isoformat():
                    accepted.append(rec)
            except (AttributeError,TypeError,KeyError,ValueError):
                continue
        if not accepted:
            return {"status":"no_confirmed_same_day_watches"}
        syms=list(dict.fromkeys(r["symbol"] for r in accepted))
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
                decision=compare_same_day_verified_point(details["entry_snapshot"]["quote_receipt"],
                    points.get(rec["symbol"]) or {},now,published_at=rec["created_at"],target=rec["target_price"],
                    stop=rec["stop_loss"],last_seen=(details.get("evaluation") or {}).get("last_intraday_observed_at"))
            if decision["status"] in {"verified_exit_point","holding"}:
                verified[str(rec["id"])]=_persist_point(client,rec,decision,now)
            else:
                verified[str(rec["id"])]=decision
        return {"status":"checked","active_reviews":verified}
    except Exception:
        return {"status":"same_day_review_unavailable"}
