"""Guarded manual medium admission with durable immutable one-shot claims.

Only an authorized private activation approval and the explicitly configured
runtime presentation/monitor gates can permit a publish RPC. No sends here.
"""
from datetime import date, datetime, timezone
from uuid import UUID, uuid5
import os
import threading
import time

from api.daily_recovery_state import read_checkpoint, replace_checkpoint
from api.egx_trading_calendar import is_egx_session
from api.manual_medium import (
    CAIRO, MANUAL_MODEL_MARKER, SOURCE_VERSION, Policy, PLAN_KEY_PREFIX, CheckpointLedger,
    _budget_ok, _decimal, _project_watch_payload, _utc_stamp,
)
from api.manual_medium_intraday import (
    RANGE_MODE, RUN_PHASES, prepare_observed_admission, parse_observation, validated_intraday_rules,
)
from api.manual_medium_watch_checks import ATTEMPT_KEY, _reserve_terminal
from api.manual_medium_continuation import monitoring_groups, terminal_reason, watch_ended
from api.recommendation_policy import POLICY_VERSION, is_corporate_action_gap

APPROVAL_KEY="manual_medium_intraday_approval_v1:"
APPROVAL_SCHEMA="manual_medium_intraday_approval_v1"
ONGOING_APPROVAL_KEY="manual_medium_ongoing_activation_v1:"
ONGOING_APPROVAL_SCHEMA="manual_medium_ongoing_activation_v1"
BATCH_NAMESPACE=UUID("a9666101-63fb-45af-88a9-4283c2fa318c")
_ACTIVATION_LOCK = threading.Lock()
_QUOTE_LOCK = threading.Lock()
_QUOTE_CACHE_SECONDS = 25
_QUOTE_MAX_SYMBOLS = 64  # Existing active lifecycle (50) plus pending plans (5).
_QUOTE_SESSION = None
_QUOTE_BACKOFF = None
_QUOTE_CACHE = {}


def intraday_activation_open(now):
    local = _utc_stamp(now).astimezone(CAIRO)
    return is_egx_session(local) and 615 <= local.hour * 60 + local.minute < 865


def fetch_reviewed_watch_quotes(symbols, now, diagnostics):
    """Coalesce nearby watch checks; revalidate observation age on each use."""
    global _QUOTE_SESSION, _QUOTE_BACKOFF
    requested = list(dict.fromkeys(symbols))
    if not requested or len(requested) > _QUOTE_MAX_SYMBOLS:
        return {}
    session = _utc_stamp(now).astimezone(CAIRO).date()
    with _QUOTE_LOCK:
        if _QUOTE_SESSION is None or session > _QUOTE_SESSION:
            _QUOTE_SESSION, _QUOTE_BACKOFF = session, None
            _QUOTE_CACHE.clear()
        if session != _QUOTE_SESSION:
            return {}
        if _QUOTE_BACKOFF:
            diagnostics["quote_error"] = _QUOTE_BACKOFF
            return {}
        started = time.monotonic()
        for symbol, (expires, _) in tuple(_QUOTE_CACHE.items()):
            if expires <= started:
                _QUOTE_CACHE.pop(symbol)
        missing = [symbol for symbol in requested if symbol not in _QUOTE_CACHE]
        if missing:
            from api.scanner_alerts_engine import _fetch_egx_timestamped_quotes
            rows = _fetch_egx_timestamped_quotes(missing, now, diagnostics)
            error = diagnostics.get("quote_error")
            if error in {"HTTP_401", "HTTP_403", "HTTP_429"}:
                # Explicit provider refusal is not permission to keep polling.
                _QUOTE_BACKOFF = error
                _QUOTE_CACHE.clear()
                return {}
            if not isinstance(rows, dict):
                raise ValueError("unrecognized_provider_payload")
            if len(_QUOTE_CACHE) + len(missing) > _QUOTE_MAX_SYMBOLS:
                retained = {symbol: _QUOTE_CACHE[symbol] for symbol in requested if symbol in _QUOTE_CACHE}
                _QUOTE_CACHE.clear()
                _QUOTE_CACHE.update(retained)
            for symbol in missing:
                _QUOTE_CACHE[symbol] = (started + _QUOTE_CACHE_SECONDS, rows.get(symbol))
        return {symbol: _QUOTE_CACHE[symbol][1] for symbol in requested if _QUOTE_CACHE[symbol][1] is not None}

def _range_review(payload,plan):
    """The original private owner's approved prices are the standing authority."""
    ref=str(UUID(payload["approval_ref"]))
    day=date.fromisoformat(payload["session"])
    if plan.get("original_session")!=day.isoformat():
        raise ValueError("missing_original_watch_session")
    original=next((p for p in _project_watch_payload(payload,day) if p["id"]==plan["id"]),None)
    if not original or any(plan.get(k)!=v for k,v in original.items() if k not in {"session","expires_at"}):
        raise ValueError("watch_prices_not_identical")
    return {"plan":plan,"rules":[],"approval_id":ref,"approved_at":_utc_stamp(payload["display_from"]),
            "watch_approval_ref":ref,"activation_mode":RANGE_MODE,
            "authority_key":PLAN_KEY_PREFIX+day.isoformat(),"original_plan":original}



def _flag(key):
    return os.getenv(key,"").strip().lower() in {"1","yes","true","on"}


def lifecycle_ready():
    return _flag("MANUAL_MEDIUM_OBSERVED_LIFECYCLE_READY")


def runtime_ready():
    return (lifecycle_ready() and _flag("MANUAL_MEDIUM_INTRADAY_ACTIVATION_ENABLED")
            and _flag("MANUAL_MEDIUM_OBSERVED_PRESENTATION_READY"))


def validated_live_approval(pending_payload,activation_payload,now,*,continued_plans=None,stage_only=False):
    clock=_utc_stamp(now)
    day=clock.astimezone(CAIRO).date()
    plans=_project_watch_payload(pending_payload,day) if continued_plans is None else continued_plans
    if not plans:
        return {}
    ongoing=activation_payload.get("schema_version")==ONGOING_APPROVAL_SCHEMA
    if (activation_payload.get("status")!="approved"
            or activation_payload.get("watch_approval_ref")!=pending_payload["approval_ref"]
            or (ongoing and activation_payload.get("scope")!="activate_after_verified_intraday_criteria_until_ended")
            or (not ongoing and (activation_payload.get("schema_version")!=APPROVAL_SCHEMA
                or activation_payload.get("scope")!="activate_after_verified_intraday_criteria"
                or activation_payload.get("session")!=day.isoformat()))):
        raise ValueError("activation_approval_mismatch")
    pub_approved_at=_utc_stamp(pending_payload["display_from"])
    active_approved_at=_utc_stamp(activation_payload["approved_at"])
    expiry=_utc_stamp(plans[0]["expires_at"])
    if ((not ongoing and active_approved_at.astimezone(CAIRO).date()!=day)
            or not pub_approved_at<=active_approved_at<=clock
            or (not stage_only and clock>=expiry)):
        raise ValueError("activation_approval_outside_session")
    authority=str(UUID(activation_payload["approval_id"]))
    plans_by_id={p["id"]:p for p in plans}
    raw=activation_payload["plan_rules"]
    if not isinstance(raw,list) or not 1<=len(raw)<=len(plans_by_id):
        raise ValueError("activation_plan_count_mismatch")
    ready={}
    for plan_rule in raw:
        if (not isinstance(plan_rule,dict) or set(plan_rule)!={"id","symbol","rules"}
                or plan_rule["id"] not in plans_by_id or plan_rule["id"] in ready):
            raise ValueError("activation_plan_id_mismatch")
        pid=plan_rule["id"]
        plan=plans_by_id[pid]
        if plan_rule["symbol"]!=plan["symbol"]:
            raise ValueError("activation_symbol_mismatch")
        if not isinstance(plan_rule["rules"],list) or not all(isinstance(r,dict) for r in plan_rule["rules"]):
            raise ValueError("explicit_numeric_criteria_required")
        validated_intraday_rules(plan_rule["rules"])
        ready[pid]={"plan":plan,"rules":plan_rule["rules"],"approval_id":authority,
                    "approved_at":active_approved_at,"watch_approval_ref":pending_payload["approval_ref"],
                    "approval_scope":activation_payload["scope"],"approval_schema":activation_payload["schema_version"],"authority_key":
                    ONGOING_APPROVAL_KEY+pending_payload["approval_ref"] if ongoing else APPROVAL_KEY+day.isoformat()}
    return ready


def _immutable_identity_matches(row,proposed):
    details=row.get("rich_details")
    desired=proposed["rich_details"]
    return (row.get("id") and row.get("batch_id")==proposed["batch_id"] and row.get("symbol")==proposed["symbol"]
            and row.get("exchange")=="EGX" and row.get("signal")=="BUY" and row.get("is_public") is True
            and row.get("model_name")==MANUAL_MODEL_MARKER and row.get("status") in {"open","win","loss","cancelled"}
            and row.get("precision") is None and row.get("risk_adjusted_return") is None
            and isinstance(details,dict) and details.get("recommendation_source")==desired["recommendation_source"]
            and details.get("entry_snapshot")==desired["entry_snapshot"])


def _make_row(review,candidate,policy,context):
    plan=review["plan"]
    sym=plan["symbol"]
    receipt=candidate["quote_receipt"]
    price=float(_decimal(receipt["price"]))
    stop=float(_decimal(candidate["stop"]))
    target=float(_decimal(candidate["target"]))
    mode=review.get("activation_mode","approved_numeric_intraday_rules")
    range_only=mode==RANGE_MODE
    return {
        "batch_id":str(uuid5(BATCH_NAMESPACE,plan["id"])),"symbol":sym,"exchange":"EGX",
        "country":"Egypt","user_id":None,"name":str(context.get("display_name") or sym)[:120],
        "signal":"BUY","status":"open","model_name":MANUAL_MODEL_MARKER,"is_public":True,
        "precision":None,"risk_adjusted_return":None,"features":[],"entry_price":price,"last_close":price,
        "target_price":target,"stop_loss":stop,
        "top_reasons":{"label_ar":"متابعة المدى المتوسط","label_en":"Medium-term follow-up",
                       "recommendation_source":"manual","entry_basis":"verified_delayed_provider_point"},
        "rich_details":{
            "recommendation_source":{"kind":"manual","version":SOURCE_VERSION,
                "decision_id":review["approval_id"],"approved_at":review["approved_at"].isoformat(),
                "watch_plan_id":plan["id"],"activation_mode":mode,
                "technical_conditions_confirmed":not range_only,
                **({"range_confirmed":True,"original_watch_session":plan["original_session"]} if range_only else {})},
            "entry_snapshot":{"entry_price":price,"target_price":target,"stop_loss":stop,
                "price_date":plan["session"],"quote_receipt":receipt,"risk_reward":candidate["risk_reward"],
                "reason_ar":plan["reason_ar"],"conditions_ar":plan["conditions_ar"],
                "entry_trigger":plan["entry_trigger"],"entry_ceiling":plan["entry_ceiling"],
                "reference_close":plan["reference_close"],"reference_session":plan["reference_session"],
                "technical_confirmation":None if range_only else context["features"],
                "market_as_observed":None if range_only else context["market"],
                "sector_as_observed":None if range_only else context["sector"]},
            "recommendation_policy":{"version":POLICY_VERSION,"max_sessions":policy.max_sessions,"trail_pct":None},
            "management_policy":dict(policy.management_policy),
            "evaluation":{"last_evaluated_date":plan["session"]},
        },
    }


def _read_batch(client, proposed):
    rows=(client.table("scan_results").select(
        "id,batch_id,symbol,exchange,status,signal,is_public,model_name,precision,risk_adjusted_return,rich_details")
          .eq("batch_id",proposed["batch_id"]).eq("exchange","EGX").limit(2).execute().data)
    if not isinstance(rows,list) or len(rows)>1:
        raise ValueError("exact_activation_row_unverified")
    if rows and not _immutable_identity_matches(rows[0],proposed):
        raise ValueError("ambiguous_existing_activation_row")
    return rows[0] if rows else None


def _finish_claim(client,key,prior,proposed,saved,status,reason=None):
    return replace_checkpoint(client,key,{**prior["payload"],"status":status,
        "row_id":str(saved["id"]) if saved else None,"reason":reason},expected=prior)


def _reconcile(client,key,existing,status):
    if status=="watch_ended_without_entry":
        return {"status":"pending","reason":"watch_ended_without_entry"}
    proposed=(existing.get("payload") or {}).get("proposed")
    if not isinstance(proposed,dict) or proposed.get("exchange")!="EGX":
        return {"status":"pending","reason":"existing_attempt_malformed"}
    found=_read_batch(client,proposed)
    if found:
        if status!="confirmed" and not _finish_claim(client,key,existing,proposed,found,"confirmed"):
            return {"status":"unknown","reason":"confirmed_scan_row_unconfirmed_claim"}
        return {"status":"already_confirmed","row_id":str(found["id"])}
    if status=="rejected":
        return {"status":"pending","reason":str((existing.get("payload") or {}).get("reason")
                                               or "previous_definitive_rejection")}
    return {"status":"unknown","reason":"unconfirmed_prior_attempt_no_retry"}


def _publication_clock(clock, session):
    instant=_utc_stamp(clock())
    local=instant.astimezone(CAIRO)
    if local.date().isoformat()!=session or not intraday_activation_open(instant):
        return None
    return instant


def _retryable_without_insert(claim):
    payload=(claim or {}).get("payload") or {}
    return (payload.get("status")=="expired_without_rpc" or
            (payload.get("status")=="rejected" and payload.get("row_id") is None
             and payload.get("reason") in {"daily_capacity","rolling_capacity","open_capacity","duplicate_or_cooldown","range_rpc_not_installed",
                         "quote_window_closed","quote_evidence_invalid"}))

def _activate_exact(client,review,row,context,policy,clock):
    plan=review["plan"]
    key=ATTEMPT_KEY+plan["id"]
    existing=read_checkpoint(client,key)
    if existing and not _retryable_without_insert(existing):
        return _reconcile(client,key,existing,(existing.get("payload") or {}).get("status"))
    if watch_ended(client,plan):
        return {"status":"pending","reason":"watch_ended_without_entry"}
    ctx=dict(context,approved_from=review["approved_at"],approved_intraday_numeric_rules=review["rules"],
             numeric_rule_source="bound_to_this_exact_watch_approval",activation_mode=review.get("activation_mode"))
    candidate=prepare_observed_admission(plan,row,clock(),ctx)
    if candidate["status"]!="verified_candidate":
        return candidate
    proposed=_make_row(review,candidate,policy,ctx)
    # A same-batch row without this exact approval claim must be reconciled
    # manually, even if it otherwise matches.
    if _read_batch(client,proposed):
        return {"status":"unknown","reason":"unclaimed_existing_scan_row"}
    # Quote acquisition, causal checks and DB reads can straddle the cutoff.
    # Never claim a late observation or assume the job start time still holds.
    if _publication_clock(clock,plan["session"]) is None:
        return {"status":"pending","reason":"activation_window_closed_before_claim"}
    claim=replace_checkpoint(client,key,{"status":"attempt_claimed","plan_id":plan["id"],
        "batch_id":proposed["batch_id"],"quote_receipt":candidate["quote_receipt"],"proposed":proposed},
        expected=existing)
    if not claim:
        return {"status":"unknown","reason":"one_shot_claim_unconfirmed"}
    latest=read_checkpoint(client,review.get("authority_key",APPROVAL_KEY+plan["session"]))
    authority=(latest or {}).get("payload") or {}
    rules=[row for row in authority.get("plan_rules") or [] if row.get("id")==plan["id"]]
    try:
        if review.get("activation_mode")==RANGE_MODE:
            authority_matches=(_range_review(authority,plan)==review)
        else:
            authority_matches=(
            authority.get("status")=="approved" and authority.get("approval_id")==review["approval_id"]
            and _utc_stamp(authority.get("approved_at"))==review["approved_at"]
            and authority.get("watch_approval_ref")==review.get("watch_approval_ref",authority.get("watch_approval_ref"))
            and authority.get("scope")==review.get("approval_scope",authority.get("scope"))
            and authority.get("schema_version")==review.get("approval_schema",authority.get("schema_version"))
            and len(rules)==1 and rules[0].get("rules")==review["rules"] and rules[0].get("symbol")==plan["symbol"])
    except (ValueError,TypeError,KeyError,AttributeError):
        authority_matches=False
    if (watch_ended(client,plan) or not runtime_ready() or not authority_matches):
        saved=_finish_claim(client,key,claim,proposed,None,"expired_without_rpc")
        return {"status":"pending" if saved else "unknown","reason":"activation_authority_changed_before_rpc"}
    # Check the current Cairo clock after the authority read, immediately
    # before the RPC; a still-fresh delayed quote is not permission after cutoff.
    publication_at=_publication_clock(clock,plan["session"])
    if publication_at is None:
        saved=_finish_claim(client,key,claim,proposed,None,"expired_without_rpc",
                            reason="activation_window_closed_before_rpc")
        return {"status":"pending" if saved else "unknown","reason":"activation_window_closed_before_rpc"}
    try:
        # Preserve the immutable entry snapshot; only revalidate its time.
        parse_observation(plan["symbol"],row,plan["session"],publication_at)
    except (ValueError,KeyError,TypeError):
        saved=_finish_claim(client,key,claim,proposed,None,"expired_without_rpc",
                            reason="quote_aged_out_without_rpc")
        return ({"status":"pending","reason":"quote_aged_out_without_rpc"}
                if saved else {"status":"unknown","reason":"quote_aged_out_after_claim_no_write"})
    try:
        if review.get("activation_mode")==RANGE_MODE:
            # Different RPC name: old schema must fail closed, not silently
            # apply the automated model's two-per-day budget.
            ack=client.rpc("publish_public_range_watch",{"p_row":proposed}).execute().data
        else:
            ack=client.rpc("publish_public_recommendation",{
                "p_row":proposed,"p_daily_limit":policy.daily_limit,"p_rolling_limit":policy.rolling_limit,
                "p_open_limit":policy.open_limit,"p_cooldown_days":7,
            }).execute().data
    except Exception as exc:
        ack=({"status":"rejected","reason":"range_rpc_not_installed"}
             if review.get("activation_mode")==RANGE_MODE and getattr(exc,"code",None)=="PGRST202" else None)
    recorded=_read_batch(client,proposed)
    if recorded:
        if not _finish_claim(client,key,claim,proposed,recorded,"confirmed"):
            return {"status":"unknown","reason":"confirmed_scan_row_unconfirmed_claim"}
        return {"status":"confirmed","row_id":str(recorded["id"])} if isinstance(ack,dict) and ack.get("status")=="inserted" else {
            "status":"already_confirmed","row_id":str(recorded["id"])}
    if isinstance(ack,dict) and ack.get("status")=="rejected":
        reason=str(ack.get("reason") or "existing_policy_rejected")[:120]
        if not _finish_claim(client,key,claim,proposed,None,"rejected",reason=reason):
            return {"status":"unknown","reason":"reject_claim_update_unconfirmed"}
        return {"status":"pending","reason":reason}
    return {"status":"unknown","reason":"rpc_unconfirmed_no_retry"}


def _deliver_confirmed_entries(client,outcomes,clock):
    for plan_id,result in outcomes.items():
        if result.get("status") not in {"confirmed","already_confirmed"}:
            continue
        try:
            from api.manual_medium_entry_delivery import dispatch_confirmed_manual_medium_entry
            result["entry_delivery"]=dispatch_confirmed_manual_medium_entry(client,plan_id,now=_utc_stamp(clock()))
        except Exception:
            # A notification failure never rolls back or fabricates a trade.
            result["entry_delivery"]={"status":"delivery_unavailable"}
    return outcomes

def run_approved_intraday_activation(client,phase,*,clock=None,quote_fetch=None,context_load=None,policy=None,
                                     record_terminal_observations=False):
    """One in-process admission check; durable claims still fence other instances."""
    if not _ACTIVATION_LOCK.acquire(blocking=False):
        return {"status":"activation_already_running","plans":{}}
    try:
        return _run_approved_intraday_activation(client,phase,clock=clock,quote_fetch=quote_fetch,policy=policy,
                                                record_terminal_observations=record_terminal_observations)
    finally:
        _ACTIVATION_LOCK.release()


def _run_approved_intraday_activation(client,phase,*,clock,quote_fetch,policy,record_terminal_observations):
    """Server-only: double activation gates and exact approval; fail closed by default."""
    if not runtime_ready():
        return {"status":"disabled_pending_watches_only","plans":{}}
    if phase not in RUN_PHASES:
        return {"status":"invalid_phase","plans":{}}
    if phase=="close":
        # This delayed-observation lane never claims that the 17:00 run has
        # a fresh trade price. Separately audited certified-close watches may
        # still be displayed but cannot bypass the intraday approval.
        return {"status":"certified_close_is_separate","plans":{}}
    try:
        clock=clock or (lambda:datetime.now(timezone.utc))
        now=_utc_stamp(clock())
        if not intraday_activation_open(now):
            return {"status":"outside_observation_window","plans":{}}
        groups=monitoring_groups(client,now)
        ready={}
        for group in groups.values():
            for plan in group["plans"]:
                review=_range_review(group["payload"],plan)
                ready[plan["id"]]=review
        if not ready:
            return {"status":"no_approved_pending_watches","plans":{}}
        if policy is None:
            from api.manual_medium_service import _policy
            policy=_policy()
        if not _budget_ok(policy):
            return {"status":"active_capacity_policy_unavailable","plans":{}}
        if quote_fetch is None:
            quote_fetch=fetch_reviewed_watch_quotes
        unclaimed=[]
        observed={}
        for pid,review in ready.items():
            key=ATTEMPT_KEY+pid
            attempt=read_checkpoint(client,key)
            attempt_status=(attempt.get("payload") or {}).get("status") if attempt else None
            if attempt and not _retryable_without_insert(attempt):
                observed[pid]=_reconcile(client,key,attempt,attempt_status)
            else:
                unclaimed.append(review)
        if not unclaimed:
            return {"status":"checked","plans":_deliver_confirmed_entries(client,observed,clock)}
        diagnostics={}
        quotes=quote_fetch([r["plan"]["symbol"] for r in unclaimed],now,diagnostics)
        if not isinstance(quotes,dict):
            raise ValueError("unrecognized_provider_payload")
        for review in unclaimed:
            p=review["plan"]
            q=quotes.get(p["symbol"]) or {}
            try:
                fresh=parse_observation(p["symbol"],q,p["session"],clock())
                if not _decimal(p["entry_trigger"])<=fresh.price<=_decimal(p["entry_ceiling"]):
                    quote={**fresh.evidence(),"session":fresh.session,"in_approved_range":False}
                    reason=terminal_reason(p,quote) if record_terminal_observations else None
                    if reason and fresh.as_of >= review["approved_at"]:
                        if is_corporate_action_gap(p["reference_close"],None,fresh.price):
                            observed[p["id"]]={"status":"pending","reason":"price_basis_review_required"}
                        elif _reserve_terminal(client,p,quote,reason,fresh.recorded_at):
                            observed[p["id"]]={"status":"ended_without_entry","reason":reason}
                        else:
                            observed[p["id"]]={"status":"unknown","reason":"terminal_receipt_unconfirmed"}
                    else:
                        observed[p["id"]]={"status":"pending","reason":"last_price_outside_approved_range"}
                    continue
                # Already approved range: no extra model-quality, breadth,
                # liquidity score or technical confirmation requirements.
                observed[p["id"]]=_activate_exact(client,review,q,{},policy,clock)
            except (ValueError,TypeError,KeyError,AttributeError,OverflowError):
                observed[p["id"]]={"status":"pending","reason":"causal_quote_or_context_unavailable"}
            except Exception:
                observed[p["id"]]={"status":"unknown","reason":"activation_transport_or_readback_unavailable"}
        return {"status":"checked","plans":_deliver_confirmed_entries(client,observed,clock),
                **({"quote_error":str(diagnostics["quote_error"])[:80]} if diagnostics.get("quote_error") else {})}
    except Exception:
        return {"status":"activation_preflight_unavailable","plans":{}}


def stage_owner_active_approval(client,proposal,*,now=None,confirmed_admin=False):
    """No public route. Exact one-time operator authority, no write to scan_results."""
    if confirmed_admin is not True:
        return {"status":"blocked","reason":"explicit_admin_approval_required"}
    try:
        if set(proposal)!={"schema_version","status","scope","session","watch_approval_ref",
                           "approved_at","approval_id","plan_rules"}:
            raise ValueError("unexpected_activation_approval_fields")
        now=_utc_stamp(now or datetime.now(timezone.utc))
        day=now.astimezone(CAIRO).date().isoformat()
        if proposal["session"]!=day:
            raise ValueError("activation_session_mismatch")
        group=monitoring_groups(client,now).get(proposal["watch_approval_ref"])
        if not group or not validated_live_approval(group["payload"],proposal,now,continued_plans=group["plans"]):
            raise ValueError("no_approved_pending_matches")
        key=APPROVAL_KEY+day
        old=read_checkpoint(client,key)
        if old:
            recorded={k:v for k,v in old["payload"].items() if k!="_version"}
            return {"status":"already_recorded"} if recorded==proposal else {
                "status":"blocked","reason":"conflicting_activation_approval"}
        saved=replace_checkpoint(client,key,proposal,expected=None)
        actual={k:v for k,v in (saved or {}).get("payload",{}).items() if k!="_version"}
        return {"status":"approved_not_activated"} if actual==proposal else {
            "status":"unknown","reason":"activation_approval_write_unconfirmed"}
    except (ValueError,KeyError,TypeError,AttributeError,OverflowError):
        return {"status":"blocked","reason":"invalid_activation_approval"}
    except Exception:
        return {"status":"unknown","reason":"activation_approval_write_unconfirmed"}


def stage_ongoing_active_approval(client,proposal,*,now=None,confirmed_admin=False):
    """Trusted operator-only authority. No public endpoint or immediate send."""
    if confirmed_admin is not True:
        return {"status":"blocked","reason":"explicit_admin_approval_required"}
    try:
        if set(proposal)!={"schema_version","status","scope","watch_approval_ref","approved_at","approval_id","plan_rules"}:
            raise ValueError("unexpected_activation_approval_fields")
        now=_utc_stamp(now or datetime.now(timezone.utc))
        group=monitoring_groups(client,now).get(proposal["watch_approval_ref"])
        if not group or not validated_live_approval(group["payload"],proposal,now,continued_plans=group["plans"],stage_only=True):
            raise ValueError("no_approved_pending_matches")
        key=ONGOING_APPROVAL_KEY+proposal["watch_approval_ref"]
        old=read_checkpoint(client,key)
        if old:
            stable={k:v for k,v in old["payload"].items() if k!="_version"}
            return {"status":"already_recorded"} if stable==proposal else {"status":"blocked","reason":"conflicting_activation_approval"}
        saved=replace_checkpoint(client,key,proposal,expected=None)
        stable={k:v for k,v in (saved or {}).get("payload",{}).items() if k!="_version"}
        return {"status":"approved_not_activated"} if stable==proposal else {"status":"unknown","reason":"activation_approval_write_unconfirmed"}
    except (ValueError,KeyError,TypeError,AttributeError,OverflowError):
        return {"status":"blocked","reason":"invalid_activation_approval"}
    except Exception:
        return {"status":"unknown","reason":"activation_approval_write_unconfirmed"}
