"""Reviewed pending followups: a bounded timestamp-evidence check, no active writes."""
from datetime import datetime, timezone
from os import getenv
from uuid import UUID

from api.daily_recovery_state import read_checkpoint, replace_checkpoint
from api.egx_trading_calendar import is_egx_session
from api.manual_medium import CAIRO, _decimal, _utc_stamp
from api.manual_medium_intraday import RUN_PHASES, parse_observation
from api.manual_medium_continuation import monitoring_groups, terminal_reason, record_terminal, record_review

STATE_KEY="manual_medium_watch_observation_v1:"
ATTEMPT_KEY="manual_medium_intraday_attempt_v1:"


def review_enabled():
    return getenv("MANUAL_MEDIUM_OBSERVATION_AUDIT_ENABLED","true").strip().lower() in {"true","1","on"}


def _available_plans(client, clock, *, persist_index=False):
    day=clock.astimezone(CAIRO).date()
    if not is_egx_session(day):
        return []
    return [p for group in monitoring_groups(client,clock,persist_index=persist_index).values() for p in group["plans"]]


def _reviewed_open_price(plan, row, clock):
    try:
        point=parse_observation(plan["symbol"],row,plan["session"],clock)
        lower,upper=(_decimal(plan[k]) for k in ("entry_trigger","entry_ceiling"))
        result={**point.evidence(),"session":point.session}
        result["in_approved_range"]=lower<=point.price<=upper
        return {"status":"checked_pending","reason":"in_range_not_activated" if result["in_approved_range"]
                else "outside_approved_range","quote":result,
                **({"range_evidence":{"kind":"verified_provider_point","session":plan["session"],"price":str(point.price)}} if result["in_approved_range"] else {})}
    except (ValueError,TypeError,AttributeError,OverflowError,KeyError) as exc:
        return {"status":"checked_pending","reason":str(exc) if isinstance(exc,ValueError)
                else "no_exact_provider_evidence"}


def _reviewed_close_price(plan, row, version, now):
    from api.recommendation_freshness import close_quote_health
    session,symbol=plan["session"],plan["symbol"]
    if close_quote_health(row,symbol,session,version,require_trading=True)!="verified":
        return {"status":"checked_pending","reason":"no_certified_closing_quote"}
    try:
        if _utc_stamp(version[symbol])>_utc_stamp(now):
            raise ValueError("future_closing_evidence")
        px=_decimal(row["close"])
        lower,upper=(_decimal(plan[k]) for k in ("entry_trigger","entry_ceiling"))
        inside=lower<=px<=upper
        opening=_decimal(row["open"])
        point=({"kind":"verified_session_close","session":session,"price":str(px)} if inside else
               {"kind":"verified_session_open","session":session,"price":str(opening)} if lower<=opening<=upper else None)
        return {"status":"checked_pending","reason":"certified_close_in_range_not_activated" if inside
                else "certified_close_outside_range",**({"range_evidence":point} if point else {}),"quote":{"kind":"certified_daily_close",
                "symbol":symbol,"exchange":"EGX","price":str(px),"session":session,
                "row_verified_at":_utc_stamp(version[symbol]).isoformat(),
                "in_approved_range":inside,"execution":"published_close_reference_not_broker_fill"}}
    except (KeyError,TypeError,ValueError,OverflowError):
        return {"status":"checked_pending","reason":"no_certified_closing_quote"}


def _recover_terminal(client,plan,claim):
    """The same one-shot claim as admission arbitrates the terminal race."""
    saved=claim["payload"]
    original={**plan,"session":saved["session"]}
    if saved.get("plan_id")!=plan["id"] or saved.get("symbol")!=plan["symbol"]:
        return False
    return record_terminal(client,original,saved["quote"],saved["reason"],_utc_stamp(saved["checked_at"]))

def _reserve_terminal(client,plan,quote,reason,now):
    key=ATTEMPT_KEY+plan["id"]
    old=read_checkpoint(client,key)
    if old and (old.get("payload") or {}).get("status")=="watch_ended_without_entry":
        return _recover_terminal(client,plan,old)
    if old and (old.get("payload") or {}).get("status")!="expired_without_rpc":
        return False
    claimed=replace_checkpoint(client,key,{"status":"watch_ended_without_entry","plan_id":plan["id"],
        "symbol":plan["symbol"],"session":plan["session"],"checked_at":_utc_stamp(now).isoformat(),
        "reason":reason,"quote":quote},expected=old)
    return bool(claimed and _recover_terminal(client,plan,claimed))

def audit_reviewed_watch_phase(client,phase,job_id,*,now=None,quote_fetch=None,close_quotes=None,
                              close_versions=None,persist=False,clock=None):
    """One review per actual job. Audit-only; never publishes, closes or sends."""
    if phase not in RUN_PHASES or type(persist) is not bool:
        return {"status":"invalid_phase"}
    try:
        job_id=str(UUID(str(job_id)))
        now=_utc_stamp(now or datetime.now(timezone.utc))
        day=now.astimezone(CAIRO).date().isoformat()
        plans=_available_plans(client,now,persist_index=persist)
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
            if claim and (claim.get("payload") or {}).get("status")=="watch_ended_without_entry":
                recovered=persist and _recover_terminal(client,p,claim)
                outcomes.append({"id":p["id"],"symbol":p["symbol"],"status":"ended_without_entry" if recovered else "checked_pending",
                                 "reason":"terminal_receipt_reconciled" if recovered else "terminal_receipt_unconfirmed"})
            elif claim and (claim.get("payload") or {}).get("status")!="expired_without_rpc":
                outcomes.append({"id":p["id"],"symbol":p["symbol"],"status":"checked_pending",
                                 "reason":"reconcile_existing_attempt_before_review"})
            else:
                pending.append(p)
        checked_now=now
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
            checker=lambda p:_reviewed_close_price(p,closing.get(p["symbol"]),verified,now)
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
                checked_now=after
                checker=lambda p:_reviewed_open_price(p,quotes.get(p["symbol"]) or {},after)
            else:
                checker=lambda _:{"status":"checked_pending","reason":"outside_observation_window"}
        for p in pending:
            outcome=checker(p)
            quote=outcome.get("quote")
            if quote:
                from api.recommendation_policy import is_corporate_action_gap
                # Do not treat an anomalous price-basis discontinuity as a
                # stop/target hit for an unentered watch. It needs fresh review.
                if is_corporate_action_gap(p["reference_close"],None,quote["price"]):
                    outcome={"status":"checked_pending","reason":"price_basis_review_required"}
                    quote=None
            reason=terminal_reason(p,quote)
            if reason:
                # Recheck the independent one-shot admission before changing a
                # watch. An ambiguous or real admission always wins.
                if persist and not _reserve_terminal(client,p,quote,reason,checked_now):
                    outcome={"status":"checked_pending","reason":"terminal_receipt_unconfirmed"}
                else:
                    outcome={**outcome,"status":"ended_without_entry" if persist else "would_end_without_entry","reason":reason}
            elif persist and not record_review(client,p,outcome,checked_now):
                outcome={"status":"checked_pending","reason":"review_receipt_unconfirmed"}
            outcomes.append({"id":p["id"],"symbol":p["symbol"],**outcome})
        if persist:
            receipt=replace_checkpoint(client,key,{"session":day,"phase":phase,"job_id":job_id,
                "checked_at":now.isoformat(),"checks":outcomes,"status":"checked_no_activation"},expected=None)
            if not receipt:
                return {"status":"check_receipt_unconfirmed","count":len(outcomes)}
        return {"status":"checked_no_activation","checks":outcomes,"count":len(outcomes)}
    except Exception:
        return {"status":"observation_check_unavailable"}
