"""Reviewed pending followups: a bounded timestamp-evidence check, no active writes."""
from datetime import datetime, timezone
from os import getenv
from uuid import UUID

from api.daily_recovery_state import read_checkpoint, replace_checkpoint
from api.egx_trading_calendar import is_egx_session
from api.manual_medium import CAIRO, CheckpointLedger, PLAN_KEY_PREFIX, _decimal, _project_watch_payload, _utc_stamp
from api.manual_medium_intraday import RUN_PHASES, parse_observation

STATE_KEY="manual_medium_watch_observation_v1:"
ATTEMPT_KEY="manual_medium_intraday_attempt_v1:"


def review_enabled():
    return getenv("MANUAL_MEDIUM_OBSERVATION_AUDIT_ENABLED","").strip().lower() in {"true","1","on"}


def _available_plans(client, clock):
    day=clock.astimezone(CAIRO).date()
    if not is_egx_session(day):
        return []
    saved=CheckpointLedger(client).read(PLAN_KEY_PREFIX+day.isoformat())
    payload=(saved or {}).get("payload") or {}
    if not payload or not _utc_stamp(payload["display_from"])<=clock<_utc_stamp(payload["expires_at"]):
        return []
    return _project_watch_payload(payload,day)


def _reviewed_open_price(plan, row, clock):
    try:
        point=parse_observation(plan["symbol"],row,plan["session"],clock)
        lower,upper=(_decimal(plan[k]) for k in ("entry_trigger","entry_ceiling"))
        result=point.evidence()
        result["in_approved_range"]=lower<=point.price<=upper
        return {"status":"checked_pending","reason":"in_range_not_activated" if result["in_approved_range"]
                else "outside_approved_range","quote":result}
    except (ValueError,TypeError,AttributeError,OverflowError,KeyError) as exc:
        return {"status":"checked_pending","reason":str(exc) if isinstance(exc,ValueError)
                else "no_exact_provider_evidence"}


def _reviewed_close_price(plan, row, version):
    from api.recommendation_freshness import close_quote_health
    session,symbol=plan["session"],plan["symbol"]
    if close_quote_health(row,symbol,session,version,require_trading=True)!="verified":
        return {"status":"checked_pending","reason":"no_certified_closing_quote"}
    try:
        px=_decimal(row["close"])
        lower,upper=(_decimal(plan[k]) for k in ("entry_trigger","entry_ceiling"))
        inside=lower<=px<=upper
        return {"status":"checked_pending","reason":"certified_close_in_range_not_activated" if inside
                else "certified_close_outside_range","quote":{"kind":"certified_daily_close",
                "symbol":symbol,"exchange":"EGX","price":str(px),"session":session,
                "row_verified_at":_utc_stamp(version[symbol]).isoformat(),
                "in_approved_range":inside,"execution":"published_close_reference_not_broker_fill"}}
    except (KeyError,TypeError,ValueError,OverflowError):
        return {"status":"checked_pending","reason":"no_certified_closing_quote"}


def audit_reviewed_watch_phase(client,phase,job_id,*,now=None,quote_fetch=None,close_quotes=None,
                              close_versions=None,persist=False,clock=None):
    """One review per actual job. Audit-only; never publishes, closes or sends."""
    if phase not in RUN_PHASES or type(persist) is not bool:
        return {"status":"invalid_phase"}
    try:
        job_id=str(UUID(str(job_id)))
        now=_utc_stamp(now or datetime.now(timezone.utc))
        day=now.astimezone(CAIRO).date().isoformat()
        plans=_available_plans(client,now)
        if not plans:
            return {"status":"no_approved_pending_watches","plans":[]}
        key=f"{STATE_KEY}{day}:{phase}:{job_id}"
        if persist:
            old=read_checkpoint(client,key)
            if old:
                return {"status":"already_checked","count":len((old.get("payload") or {}).get("checks") or [])}
        outcomes=[]
        pending=[]
        for p in plans:
            claim=read_checkpoint(client,ATTEMPT_KEY+p["id"])
            if claim:
                outcomes.append({"id":p["id"],"symbol":p["symbol"],"status":"checked_pending",
                                 "reason":"reconcile_existing_attempt_before_review"})
            else:
                pending.append(p)
        if phase=="close":
            verified=dict(close_versions or {})
            exact=[p["symbol"] for p in pending if p["symbol"] in verified]
            if close_quotes is None and exact:
                rows=(client.table("stock_prices")
                      .select("symbol,exchange,date,open,high,low,close,volume,updated_at")
                      .eq("exchange","EGX").eq("date",day).in_("symbol",exact).limit(len(exact)*2)
                      .execute().data)
                if not isinstance(rows,list) or len({r["symbol"] for r in rows})!=len(rows):
                    raise ValueError("unverified_closing_quote_rows")
                closing={r["symbol"]:r for r in rows if r["symbol"] in exact}
            else:
                closing=dict(close_quotes or {})
            checker=lambda p:_reviewed_close_price(p,closing.get(p["symbol"]),verified)
        else:
            local=now.astimezone(CAIRO)
            minute=local.hour*60+local.minute
            if pending and 615<=minute<=890:
                if quote_fetch is None:
                    from api.scanner_alerts_engine import _fetch_egx_timestamped_quotes
                    quote_fetch=_fetch_egx_timestamped_quotes
                    clock=lambda:datetime.now(timezone.utc)
                diagnostics={}
                quotes=quote_fetch([p["symbol"] for p in pending],now,diagnostics)
                if not isinstance(quotes,dict):
                    raise ValueError("unrecognized_provider_payload")
                after=_utc_stamp(clock() if clock else now)
                if after<now:
                    raise ValueError("non_monotonic_clock")
                checker=lambda p:_reviewed_open_price(p,quotes.get(p["symbol"]) or {},after)
            else:
                checker=lambda _:{"status":"checked_pending","reason":"outside_observation_window"}
        for p in pending:
            outcomes.append({"id":p["id"],"symbol":p["symbol"],**checker(p)})
        if persist:
            receipt=replace_checkpoint(client,key,{"session":day,"phase":phase,"job_id":job_id,
                "checked_at":now.isoformat(),"checks":outcomes,"status":"checked_no_activation"},expected=None)
            if not receipt:
                return {"status":"check_receipt_unconfirmed","count":len(outcomes)}
        return {"status":"checked_no_activation","checks":outcomes,"count":len(outcomes)}
    except Exception:
        return {"status":"observation_check_unavailable"}
