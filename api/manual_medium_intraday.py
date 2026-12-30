"""Unwired, side-effect-free manual EGX intraday admission and exit reference."""
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
import math
from uuid import UUID, uuid5

from api.egx_trading_calendar import is_egx_session
from api.manual_medium import CAIRO, _decimal, _manual_geometry, _utc_stamp

VERSION = "manual_medium_delayed_observation_v1"
PROVIDER = "tradingview_quote_cache"
MODE = "delayed_streaming_900"
DELAY = timedelta(seconds=900)
LAG = timedelta(minutes=10)
RUN_PHASES = {"morning", "midday", "close"}
RANGE_MODE = "approved_range_only_v1"
NAMESPACE = UUID("43a8088e-2761-41d5-8553-ca8ce1dae9fb")


@dataclass(frozen=True)
class Quote:
    symbol: str
    session: str
    price: Decimal
    as_of: datetime
    recorded_at: datetime
    volume: Decimal

    def evidence(self):
        return {"source":PROVIDER,"version":VERSION,"update_mode":MODE,"quote_delay_seconds":900,
                "symbol":self.symbol,"exchange":"EGX","price":str(self.price),
                "as_of":self.as_of.isoformat(),"recorded_at":self.recorded_at.isoformat(),
                "volume":str(self.volume),"execution":"observed_price_not_broker_fill"}


def parse_observation(symbol, row, session, now, *, allow_index=False):
    """Reject synthetic timestamps/current cache and all but the actual delayed last price."""
    clock=_utc_stamp(now)
    day=clock.astimezone(CAIRO).date()
    if session!=day.isoformat() or not is_egx_session(day):
        raise ValueError("invalid_session")
    if (row.get("observation_provider")!=PROVIDER or row.get("update_mode")!=MODE
            or type(row.get("data_delay_seconds")) is not int or row["data_delay_seconds"]!=900
            or row.get("price_as_of_verified") is not True or row.get("ohlc_verified") is not True
            or row.get("symbol",symbol)!=symbol or row.get("exchange","EGX")!="EGX"):
        raise ValueError("unverified_price_or_provider")
    timestamp=_utc_stamp(row["price_as_of"])
    local=timestamp.astimezone(CAIRO)
    minute=local.hour*60+local.minute
    if (local.date()!=day or not 600<=minute<=870 or (minute==870 and (local.second or local.microsecond))
            or not DELAY<=clock-timestamp<=DELAY+LAG):
        raise ValueError("price_timestamp_outside_delayed_window")
    observed,opening,high,low=(_decimal(row[key]) for key in ("close","open","high","low"))
    typed_index=(allow_index is True and symbol in {"EGX30","EGX100EWI"} and row.get("instrument")=="index")
    volume=Decimal(0) if typed_index and type(row.get("volume")) in {int,float} and row["volume"]==0 else _decimal(row["volume"])
    if (allow_index is True and not typed_index) or not low<=min(observed,opening)<=max(observed,opening)<=high:
        raise ValueError("invalid_ohlc")
    return Quote(symbol,session,observed,timestamp,clock,volume)


RULE_BOUNDS={"adx_14":(0,100),"cmf_20":(-1,1),"r_vol":(.01,50),
             "close_to_ema50":(.5,2),"relative_strength_pct":(-100,100)}


def validated_intraday_rules(rules):
    if not isinstance(rules,(list,tuple)) or not 1<=len(rules)<=len(RULE_BOUNDS):
        raise ValueError("invalid_intraday_rules")
    result=[]
    seen=set()
    for raw in rules:
        if isinstance(raw,dict) and set(raw)=={"metric","op","limit"}:
            name,op,limit=raw["metric"],raw["op"],raw["limit"]
        elif isinstance(raw,(list,tuple)) and len(raw)==2:
            name,limit=raw
            op="gte"
        else:
            raise ValueError("invalid_intraday_rules")
        if (name not in RULE_BOUNDS or name in seen or op not in {"gte","gt"} or type(limit) not in {int,float}
                or not math.isfinite(limit) or not RULE_BOUNDS[name][0]<=limit<=RULE_BOUNDS[name][1]):
            raise ValueError("invalid_intraday_rules")
        seen.add(name)
        result.append((name,op,limit))
    return result


def prepare_observed_admission(plan,row,now,context):
    """Returns a dry-run signal candidate for the observed point, never a historical bar touch."""
    try:
        if (plan["status"]!="pending" or plan["kind"]!="manual_conditional_plan"
                or plan["exchange"]!="EGX" or plan["source"]!="manual"
                or plan["needs_confirmation"] is not True):
            return {"status":"pending","reason":"approval_not_pending"}
        if _utc_stamp(now)>=_utc_stamp(plan["expires_at"]):
            return {"status":"expired","reason":"watch_expired"}
        plan_id=str(UUID(plan["id"]))
        quote=parse_observation(plan["symbol"],row,plan["session"],now)
        if quote.as_of < _utc_stamp(context["approved_from"]):
            return {"status":"pending","reason":"quote_predates_review"}
        price=quote.price
        if not _decimal(plan["entry_trigger"])<=price<=_decimal(plan["entry_ceiling"]):
            return {"status":"pending","reason":"last_price_outside_approved_range"}
        target,stop=(_decimal(plan[k]) for k in ("target_price","stop_loss"))
        geometry=_manual_geometry({"last_close":price,"target_price":target,"stop_loss":stop})
        if not geometry["accepted"]:
            return {"status":"pending","reason":geometry["reason"]}
        if context.get("activation_mode") == RANGE_MODE:
            from api.recommendation_policy import is_corporate_action_gap
            # Preserve the existing price-basis discontinuity guard, not the
            # automated model's market, liquidity or technical thresholds.
            if is_corporate_action_gap(plan["reference_close"], row["open"], price):
                return {"status":"pending","reason":"price_basis_review_required"}
            # The reviewed watch itself is the entry strategy. Geometry and
            # exact fresh delayed quote remain mandatory; model filters do not.
            return {"status":"verified_candidate","reason":"observed_quote_inside_approved_range_not_filled",
                    "proposal_id":str(uuid5(NAMESPACE,plan_id)), "plan_id":plan_id,"session":quote.session,
                    "quote_receipt":quote.evidence(),"target":str(target),"stop":str(stop),
                    "risk_reward":geometry["risk_reward"]}
        if context.get("active_or_in_cooldown") is not False:
            return {"status":"pending","reason":"existing_or_cooldown_unknown"}
        if context.get("listed_verified") is not True or context.get("historical_liquidity") is not True:
            return {"status":"pending","reason":"inventory_or_liquidity_unconfirmed"}
        if price*quote.volume<Decimal("250000"):
            return {"status":"pending","reason":"observed_turnover_below_minimum"}
        for name in ("market","sector"):
            gate=context[name]
            gate_as_of=_utc_stamp(gate["observed_at"])
            if (gate.get("session")!=quote.session or gate.get("available") is not True
                    or gate.get("blocked") is not False or gate_as_of>quote.as_of
                    or quote.as_of-gate_as_of>timedelta(minutes=5)):
                return {"status":"pending","reason":f"{name}_risk_or_not_causal"}
        if context.get("corporate_action_ok") is not True:
            return {"status":"pending","reason":"corporate_action_unverified"}
        raw_rules=context.get("approved_intraday_numeric_rules") or ()
        if not raw_rules or context.get("numeric_rule_source")!="bound_to_this_exact_watch_approval":
            return {"status":"pending","reason":"structured_intraday_rules_not_approved"}
        rules=validated_intraday_rules(raw_rules)
        proof=context["features"]
        if (_utc_stamp(proof["as_of"])!=quote.as_of or proof["source"]!="causal_same_quote_and_daily_history"
                or _decimal(proof["reference_price"])!=price):
            return {"status":"pending","reason":"condition_evidence_mismatch"}
        values=proof["values"]
        for name,op,minval in rules:
            value=values.get(name)
            if (type(value) not in {float,int} or not math.isfinite(value)
                    or (value<=minval if op=="gt" else value<minval)):
                return {"status":"pending","reason":"numeric_condition_not_met"}
        return {"status":"verified_candidate","reason":"observed_quote_inside_approved_range_not_filled",
                "proposal_id":str(uuid5(NAMESPACE,plan_id)), "plan_id":plan_id,"session":quote.session,
                "quote_receipt":quote.evidence(),"target":str(target),"stop":str(stop),
                "risk_reward":geometry["risk_reward"]}
    except (ValueError,TypeError,AttributeError,KeyError,OverflowError):
        return {"status":"pending","reason":"invalid_or_missing_observation_evidence"}


def pending_phase_snapshot(phase, plans, observations, contexts, durable_states, now):
    """Review (not publish) every unknown watch again, one pass per daily run."""
    if phase not in RUN_PHASES:
        return {"phase":phase,"status":"invalid_phase","plans":{}}
    outcomes={}
    for plan in plans:
        pid=plan.get("id")
        if durable_states.get(pid) in {"confirmed","attempt_claimed","unknown"}:
            outcomes[pid]={"status":"unchanged","reason":"reconcile_existing_durable_attempt"}
            continue
        outcomes[pid]=prepare_observed_admission(
            plan,observations.get(plan.get("symbol"),{}),now,contexts.get(pid,{}),
        )
    return {"phase":phase,"status":"evaluated_no_writes","plans":outcomes}


def compare_same_day_verified_point(entry_receipt, row, now, *, published_at, target, stop, last_seen=None,
                                    stop_only=False):
    """A real later quote is required to validate a same-day stop or target.

    Never evaluate cumulative OHLC against entry-day thresholds. A delayed
    observed value is a monitored reference, not a claimed fill.
    """
    try:
        if (entry_receipt["version"]!=VERSION or entry_receipt["source"]!=PROVIDER
                or entry_receipt["execution"]!="observed_price_not_broker_fill"
                or entry_receipt["quote_delay_seconds"]!=900 or entry_receipt["exchange"]!="EGX"):
            return {"status":"unchanged","reason":"invalid_entry_receipt"}
        admitted=_utc_stamp(entry_receipt["as_of"])
        recorded=_utc_stamp(entry_receipt["recorded_at"])
        published=_utc_stamp(published_at)
        day=admitted.astimezone(CAIRO).date()
        if (not DELAY<=recorded-admitted<=DELAY+LAG or not recorded<=published<=_utc_stamp(now)
                or published.astimezone(CAIRO).date()!=day):
            return {"status":"unchanged","reason":"invalid_entry_receipt"}
        # No pre-publication observations, even if after the market observation
        # chosen for entry. A delayed quote was not visible to users then.
        baseline=max(admitted,published,_utc_stamp(last_seen)) if last_seen else max(admitted,published)
        quote=parse_observation(entry_receipt["symbol"],row,day.isoformat(),now)
        if quote.as_of<=baseline:
            return {"status":"unchanged","reason":"same_or_pre_publication_quote"}
        sell=None
        stop_level=_decimal(stop)
        stop_broken=quote.price<stop_level if stop_only else quote.price<=stop_level
        if stop_broken:
            sell="observed_stop_hit"
        elif not stop_only and quote.price>=_decimal(target):
            sell="observed_target_hit"
        return {"status":"verified_exit_point" if sell else "holding",
                "reason":sell or "between_barriers","observation":quote.evidence()}
    except (ValueError,TypeError,KeyError,AttributeError,OverflowError):
        return {"status":"unchanged","reason":"missing_same_day_proof"}
