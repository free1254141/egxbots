"""Offline bridge for immutable intraday receipt plus existing daily evaluator.

The production caller would need a private read-back of the durable claim for
this exact recommendation. This draft neither publishes rows nor calls a DB.
"""
from datetime import date
from uuid import UUID
from api.manual_medium import CAIRO, _decimal, _utc_stamp
from api.recommendation_freshness import close_quote_health, quote_health
from api.manual_medium_intraday import DELAY, LAG, MODE, PROVIDER, VERSION
from api.recommendation_policy import CorporateActionDiscontinuity, evaluate_bars, price_basis_matches


def validate_observed_entry(rec, claim):
    if (rec.get("status")!="open" or rec.get("is_public") is not True or rec.get("signal")!="BUY"
            or rec.get("exchange")!="EGX" or rec.get("model_name")!="manual_reviewed"
            or rec.get("precision") is not None or rec.get("risk_adjusted_return") is not None):
        raise ValueError("not_manual_active")
    if (claim["status"]!="confirmed" or str(claim["row_id"])!=str(rec["id"])
            or claim["batch_id"]!=rec["batch_id"]):
        raise ValueError("entry_claim_not_confirmed")
    details=rec["rich_details"]
    src=details["recommendation_source"]
    snap=details["entry_snapshot"]
    proposed=claim.get("proposed") or {}
    proposed_details=proposed.get("rich_details") or {}
    if proposed_details.get("entry_snapshot")!=snap or proposed_details.get("recommendation_source")!=src:
        raise ValueError("immutable_observed_snapshot_mismatch")
    receipt=snap["quote_receipt"]
    day=date.fromisoformat(snap["price_date"])
    public_at=_utc_stamp(rec["created_at"])
    market_at=_utc_stamp(receipt["as_of"])
    recorded=_utc_stamp(receipt["recorded_at"])
    if (src["kind"]!="manual" or src["watch_plan_id"]!=str(UUID(claim["plan_id"]))
            or claim["quote_receipt"]!=receipt or receipt["symbol"]!=rec["symbol"]
            or receipt["exchange"]!="EGX" or receipt["version"]!=VERSION or receipt["source"]!=PROVIDER
            or receipt["update_mode"]!=MODE or receipt["quote_delay_seconds"]!=900
            or receipt["execution"]!="observed_price_not_broker_fill"
            or not public_at>=recorded>=market_at or not DELAY<=recorded-market_at<=DELAY+LAG
            or market_at.astimezone(CAIRO).date()!=day or public_at.astimezone(CAIRO).date()!=day
            or _decimal(snap["entry_price"])!=_decimal(receipt["price"])):
        raise ValueError("entry_receipt_mismatch")
    return day.isoformat(),_decimal(receipt["price"])


def evaluate_observed_next_day(rec, claim, bars, current_session, verified_quotes, *, corporate_action_dates=(),
                               market_health_by_date=None, weak_symbols_by_date=None, sector=None):
    """Share existing stop/target/trend rules after the entry session is over."""
    try:
        entry_day,original=validate_observed_entry(rec,claim)
        details=rec["rich_details"]
        ev=details.get("evaluation") or {}
        cursor=str(ev.get("last_evaluated_date") or entry_day)
        if date.fromisoformat(cursor)<date.fromisoformat(entry_day):
            raise ValueError("retrograde_cursor")
        if current_session<=entry_day:
            return {"status":"open","reason":"same_day_observation_lane_only","updates":False}
        trusted=[]
        dates=set()
        for bar in bars:
            day=str(bar["date"])[:10]
            if (day in dates or day>current_session or bar["symbol"]!=rec["symbol"] or bar["exchange"]!="EGX"
                    or quote_health(bar,day)!="verified"):
                raise ValueError("mismatched_or_invalid_daily_bars")
            dates.add(day)
            trusted.append(bar)
        by_date={str(r["date"])[:10]:r for r in trusted}
        if entry_day not in by_date:
            return {"status":"open","reason":"missing_entry_session_daily_basis","updates":False}
        if close_quote_health(by_date.get(current_session),rec["symbol"],current_session,verified_quotes) != "verified":
            return {"status":"open","reason":"waiting_for_verified_daily_close","updates":False}
        if not ev.get("rebased") and not price_basis_matches(rec["entry_price"],original,tolerance=0):
            raise ValueError("persisted_entry_changed_without_rebase")
        policy=details["recommendation_policy"]
        return evaluate_bars(entry=rec["entry_price"],target=rec["target_price"],stop=rec["stop_loss"],
                            bars=trusted,entry_date=entry_day,cursor=cursor,
                            max_sessions=policy["max_sessions"],trail_pct=policy.get("trail_pct"),
                            recommendation_sector=sector,recommendation_symbol=rec["symbol"],
                            sector_risk_by_date=market_health_by_date,weak_symbols_by_date=weak_symbols_by_date,
                            profit_protection=details.get("management_policy"),corporate_action_dates=corporate_action_dates,
                            rebase_corporate_actions=True,verified_observed_entry=original)
    except CorporateActionDiscontinuity:
        return {"status":"open","reason":"corporate_action_needs_review","updates":False}
    except (KeyError,ValueError,TypeError,AttributeError,OverflowError):
        return {"status":"open","reason":"invalid_observed_lifecycle_evidence","updates":False}



def load_observed_entry_claim(client,rec):
    from api.daily_recovery_state import read_checkpoint
    from api.manual_medium_watch_checks import ATTEMPT_KEY
    pid=str(UUID(rec["rich_details"]["recommendation_source"]["watch_plan_id"]))
    claim=read_checkpoint(client,ATTEMPT_KEY+pid)
    if claim is None:
        raise ValueError("entry_claim_unavailable")
    return validate_observed_entry(rec,claim.get("payload") or {})
