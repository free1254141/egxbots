"""Reviewed EGX medium watch plans and isolated close-reference registration.

The authorized staging path uses only a private watch namespace; it does not
create rows in scan_results. Registration is separate and disabled by default.
It must not be wired before the site and metric/notification consumers preserve
manual provenance without fabricating model scores.
"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import math
import re
from uuid import UUID, uuid5
from zoneinfo import ZoneInfo

from api.egx_trading_calendar import EGX_SESSION_CLOSE, is_egx_session
from api.market_status_gate import publication_market_gate_problem
from api.recommendation_freshness import close_quote_health
from api.recommendation_policy import POLICY_VERSION, MAX_STOP_LOSS_DISTANCE


SOURCE_VERSION = "manual_medium_v1"
MANUAL_MODEL_MARKER = "manual_reviewed"
CAIRO = ZoneInfo("Africa/Cairo")
BATCH_NS = UUID("bd24f142-c5e1-4969-85cd-cd464f72488e")


@dataclass(frozen=True)
class ReviewedManualDecision:
    """Immutable projection from an authenticated approval record, NOT a request DTO."""
    decision_id: UUID
    symbol: str
    name: str
    session: str
    entry_reference: str
    target: str
    stop: str
    quote_version: str
    approved_at: datetime
    watch_plan_id: UUID | None = None
    technical_conditions_confirmed: bool = False
    activation_mode: str = "separate_operator_review"


@dataclass(frozen=True)
class Policy:
    """Server policy only; supplied by the same settings as the daily generator."""
    daily_limit: int
    rolling_limit: int
    open_limit: int
    max_sessions: int
    management_policy: dict


def _decimal(value):
    if isinstance(value, bool) or value is None:
        raise ValueError("invalid_price")
    try:
        out = Decimal(str(value))
        if not out.is_finite() or out <= 0 or not math.isfinite(float(out)):
            raise ValueError("invalid_price")
        return out
    except (InvalidOperation, OverflowError):
        raise ValueError("invalid_price") from None


def _manual_geometry(values):
    """Exact decimal rule matches the RPC; 1.50 is an inclusive boundary."""
    entry, target, stop = (_decimal(values.get(k)) for k in ("last_close","target_price","stop_loss"))
    if not stop < entry < target:
        return {"accepted":False,"reason":"invalid_price_geometry"}
    risk, reward = entry-stop, target-entry
    if risk > entry*Decimal(str(MAX_STOP_LOSS_DISTANCE)):
        return {"accepted":False,"reason":"stop_loss_too_wide"}
    if reward < risk*Decimal("1.5"):
        return {"accepted":False,"reason":"risk_reward_below_minimum"}
    return {"accepted":True,"reason":"accepted","risk_reward":float(round(reward/risk,6))}


def _utc_stamp(s):
    if isinstance(s, datetime):
        value = s
    else:
        value = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("invalid_timestamp")
    return value.astimezone(timezone.utc)


def _result(status, reason, **extra):
    return {"status": status, "reason": reason, "should_notify": False, **extra}


def private_plan(symbol, session, now):
    """A private watch plan is not an active recommendation or a broker fill."""
    if not isinstance(symbol, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,14}", symbol):
        return _result("rejected", "invalid_symbol")
    day = date.fromisoformat(session)
    today = _utc_stamp(now).astimezone(CAIRO).date()
    if day != today or not is_egx_session(day):
        return _result("rejected", "session_not_current")
    return _result(
        "pending_private_plan", "requires_verified_current_close_and_review",
        symbol=symbol, session=session, entry_price=None, is_public=False,
        planned_source="manual",
    )


def _check_clock(intent, now):
    now = _utc_stamp(now)
    day = date.fromisoformat(intent.session)
    if intent.session != day.isoformat() or day != now.astimezone(CAIRO).date() or not is_egx_session(day):
        return "session_not_current"
    close = datetime.combine(day, EGX_SESSION_CLOSE, CAIRO)
    if now < close:
        return "awaiting_session_close"
    approved, version = _utc_stamp(intent.approved_at), _utc_stamp(intent.quote_version)
    if not (close <= version <= approved <= now):
        return "fresh_review_required"
    return None


def _budget_ok(policy):
    return (isinstance(policy, Policy)
            and all(type(x) is int for x in
                    (policy.daily_limit, policy.rolling_limit, policy.open_limit, policy.max_sessions))
            and 1 <= policy.daily_limit <= 5 and 1 <= policy.rolling_limit <= 30
            and 1 <= policy.open_limit <= 20 and policy.max_sessions >= 1
            and isinstance(policy.management_policy, dict))


def preview_registration(intent, evidence, now, policy):
    """Build the exact close-reference row, never a made-up entry or model score.

    Trusted evidence snapshot contract, recomputed immediately before RPC:
      - quote and verified_quotes are the exact daily-job certified price row/version
      - market_gate comes from should_reject_new_buys()
      - inventory is validated EODHD listing cache with source observation
      - eligible is the immutable result of eligible_candidates() for this symbol
      - sectors and sector are from sector_snapshot() and company fundamentals
    """
    try:
        if not isinstance(intent, ReviewedManualDecision) or not isinstance(intent.decision_id, UUID):
            return _result("rejected", "explicit_review_required")
        if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,14}", intent.symbol):
            return _result("rejected", "invalid_symbol")
        if not isinstance(intent.name, str) or not intent.name.strip() or len(intent.name) > 120:
            return _result("rejected", "invalid_display_name")
        clock_problem = _check_clock(intent, now)
        if clock_problem:
            return _result("pending" if clock_problem == "awaiting_session_close" else "rejected", clock_problem)
        if not _budget_ok(policy):
            return _result("rejected", "invalid_policy")
        quote = evidence["quote"]
        health = close_quote_health(quote, intent.symbol, intent.session, evidence["verified_quotes"], require_trading=True)
        if health != "verified":
            return _result("rejected", health)
        if _utc_stamp(quote["updated_at"]) != _utc_stamp(intent.quote_version):
            return _result("rejected", "approved_quote_changed")
        entry = _decimal(quote["close"])
        if entry != _decimal(intent.entry_reference):
            return _result("rejected", "approved_quote_changed")
        target, stop = _decimal(intent.target), _decimal(intent.stop)

        gate = evidence["market_gate"]
        gate_problem = publication_market_gate_problem(gate, intent.session)
        if gate_problem or gate.get("blocked") is not False:
            return _result("rejected", gate_problem or "market_gate_blocked")
        inv = evidence["inventory"]
        observed = _utc_stamp(inv["observed_at"]).astimezone(CAIRO).date()
        age = (date.fromisoformat(intent.session) - observed).days
        if inv.get("source") != "EODHD" or age < 0 or age > 14 or intent.symbol not in inv["symbols"]:
            return _result("rejected", "listing_inventory_unverified")
        candidate = evidence["eligible"]
        if (candidate.get("symbol") != intent.symbol or candidate.get("exchange") != "EGX"
                or candidate.get("date") != intent.session or _decimal(candidate["last_close"]) != entry
                or (candidate.get("entry_liquidity") or {}).get("eligible") is not True):
            return _result("rejected", "listing_or_liquidity_rejected")
        sector_name = str(evidence["sector"]).strip()
        sectors = evidence["sectors"]
        sector = (sectors.get("sectors") or {}).get(sector_name.lower()) or {}
        if sectors.get("date") != intent.session or not sector_name:
            return _result("rejected", "sector_data_not_aligned")
        if sector.get("block_new_buys") is not False:
            return _result("rejected", "sector_risk_or_unverified")

        prices = {"last_close": float(entry), "target_price": float(target), "stop_loss": float(stop)}
        check = _manual_geometry(prices)
        if not check["accepted"]:
            return _result("rejected", check["reason"])
        source = {
            "kind": "manual", "version": SOURCE_VERSION, "decision_id": str(intent.decision_id),
            "approved_at": _utc_stamp(intent.approved_at).isoformat(),
        }
        if intent.watch_plan_id is not None:
            if not isinstance(intent.watch_plan_id, UUID):
                return _result("rejected", "invalid_watch_plan_id")
            source["watch_plan_id"] = str(intent.watch_plan_id)
            source["technical_conditions_confirmed"] = intent.technical_conditions_confirmed is True
            if intent.activation_mode not in {"separate_operator_review", "approved_numeric_rules"}:
                return _result("rejected", "invalid_activation_mode")
            source["activation_mode"] = intent.activation_mode
        snapshot = {
            "entry_price": prices["last_close"], "price_date": intent.session,
            "close_verified_at": _utc_stamp(intent.quote_version).isoformat(),
            "execution": "published_close_reference_not_broker_fill",
            "target_price": prices["target_price"], "stop_loss": prices["stop_loss"],
            "market_context": gate["market_context"], "sector": sector_name, "sector_context": sector,
            "entry_liquidity": candidate["entry_liquidity"], "risk_reward": check["risk_reward"],
        }
        row = {
            "batch_id": str(uuid5(BATCH_NS, str(intent.decision_id))),
            "symbol": intent.symbol, "exchange": "EGX", "country": "Egypt",
            "name": intent.name, "signal": "BUY", "status": "open", "is_public": True, "user_id": None,
            "model_name": MANUAL_MODEL_MARKER, "precision": None, "risk_adjusted_return": None, "features": [],
            "entry_price": prices["last_close"], **prices,
            "top_reasons": {"recommendation_source": "manual", "label_ar": "اختيار يدوي",
                            "label_en": "Manually reviewed", "entry_basis": "verified_close_reference"},
            "rich_details": {
                "recommendation_source": source,
                "recommendation_policy": {"version": POLICY_VERSION, "max_sessions": policy.max_sessions, "trail_pct": None},
                "management_policy": dict(policy.management_policy),
                "entry_snapshot": snapshot,
                "evaluation": {"last_evaluated_date": intent.session},
            },
        }
        return _result("preview", "eligible_not_published", row=row)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return _result("rejected", "invalid_or_missing_evidence")


def _row_matches(saved, row):
    # Compare immutable origin and the initial levels, not today's raised stop
    # or post-corporate-action basis. Exact same approval cannot deliver twice.
    try:
        if (not saved.get("id") or saved["batch_id"] != row["batch_id"] or saved["symbol"] != row["symbol"]
                or saved.get("exchange") != "EGX" or saved.get("is_public") is not True
                or saved.get("model_name") != MANUAL_MODEL_MARKER or saved.get("precision") is not None
                or saved.get("signal") != "BUY" or saved.get("status") not in {"open", "win", "loss", "cancelled"}):
            return False
        d, expected = saved["rich_details"], row["rich_details"]
        a, b = d["entry_snapshot"], expected["entry_snapshot"]
        keys = ("entry_price", "target_price", "stop_loss", "price_date", "close_verified_at", "execution")
        return (d["recommendation_source"] == expected["recommendation_source"]
                and d["recommendation_policy"] == expected["recommendation_policy"]
                and all(a[k] == b[k] for k in keys))
    except (TypeError, KeyError, AttributeError):
        return False


def register_with_approved_adapter(adapter, intent, policy, *, presentation_ready=False):
    """Unwired adapter contract; tests use only an in-memory fake.

    Adapter holds an authenticated immutable approval, bounded batch reads, and
    the existing service-only RPC. It MUST implement an atomic, durable,
    one-attempt claim per decision before RPC. Neither a retry nor an unknown
    result may create another write. No Telegram or Android I/O occurs here.
    """
    if presentation_ready is not True:
        return _result("blocked", "manual_source_display_and_delivery_not_verified")
    if not isinstance(intent, ReviewedManualDecision) or not isinstance(intent.decision_id, UUID):
        return _result("rejected", "explicit_review_required")
    try:
        validated = preview_registration(intent, adapter.load_evidence(intent), adapter.now(), policy)
        if validated["status"] != "preview":
            return validated
        row = validated["row"]

        def checked_readback():
            saved = adapter.read_batch(row["batch_id"])  # bounded and unique
            if not isinstance(saved, list) or len(saved) > 1 or (saved and not _row_matches(saved[0], row)):
                raise ValueError("readback_unverified")
            return saved

        before = checked_readback()
        if before:
            return _result("already_confirmed", "idempotent_readback", row_id=before[0]["id"])
        if adapter.claim_once(intent.decision_id) is not True:
            return _result("unknown", "previous_attempt_needs_reconciliation")
        # Re-check exact source gate/quote after getting the one-shot claim.
        new_decision = preview_registration(intent, adapter.load_evidence(intent), adapter.now(), policy)
        if new_decision["status"] != "preview":
            return new_decision
        row = new_decision["row"]
    except Exception:
        return _result("unknown", "approval_or_readback_unavailable")

    try:
        ack = adapter.publish_egx_rpc({
            "p_row": row, "p_daily_limit": policy.daily_limit,
            "p_rolling_limit": policy.rolling_limit, "p_open_limit": policy.open_limit,
            "p_cooldown_days": 7,
        })
        definitive = isinstance(ack, dict) and ack.get("status") in ("inserted", "rejected")
    except Exception:
        definitive, ack = False, None
    try:
        after = checked_readback()
    except Exception:
        return _result("unknown", "publication_readback_unavailable")
    if after:
        # This path never dispatches: caller queues with exact ID and independent
        # idempotency, if a future reviewed integration explicitly allows it.
        if definitive and ack.get("status") == "inserted" and after[0]["status"] == "open":
            return _result("confirmed", "publication_confirmed", row_id=after[0]["id"])
        return _result("already_confirmed", "reconciled_without_redelivery", row_id=after[0]["id"])
    if definitive and ack.get("status") == "rejected":
        return _result("rejected", ack.get("reason") or "publication_rejected")
    return _result("unknown", "publication_confirmation_unavailable")


PLAN_SCHEMA = "manual_medium_plan_v1"
PLAN_KEY_PREFIX = "manual_medium_plan_day_v1:"
MAX_PENDING_WATCHES = 5
PLAN_NS = UUID("5db27bb4-81bb-49a7-b57d-5f16ec963004")


@dataclass(frozen=True)
class ReviewedPlan:
    """One explicitly reviewed watch idea; rationale and levels authored upstream."""
    symbol: str
    entry_trigger: str
    target: str
    stop: str
    reason_ar: str
    entry_ceiling: str | None = None
    conditions_ar: tuple[str, ...] = ()
    resistance_levels: tuple[str, ...] = ()
    close_rules: tuple[tuple[str, float], ...] = ()


@dataclass(frozen=True)
class ApprovedWatchList:
    """Trusted, separately authorized session approval; not a client payload."""
    decision_id: UUID
    session: str
    approved_at: datetime
    items: tuple[ReviewedPlan, ...]
    vip_dispatch_at: datetime | None = None


def _prior_session(day):
    d = day - timedelta(days=1)
    while not is_egx_session(d):
        d -= timedelta(days=1)
    return d.isoformat()


def _display_window(day):
    return datetime.combine(day, datetime.min.time(), CAIRO), datetime.combine(day, datetime.min.time().replace(hour=20), CAIRO)


def _rationale(text):
    # Do not reformat markup or forward private IDs, URLs or unbounded text.
    return (isinstance(text, str) and 8 <= len(text.strip()) <= 500
            and not any(c in text for c in "<>\r\n") and "://" not in text
            and all(c.isprintable() for c in text))


RULE_RANGES = {"adx_14":(0.0,100.0), "cmf_20":(-1.0,1.0), "r_vol":(0.01,50.0), "close_to_ema50":(0.5,2.0)}


def validated_close_rules(rules):
    if not isinstance(rules, (list, tuple)) or len(rules) > len(RULE_RANGES):
        raise ValueError("invalid_close_rules")
    seen, validated = set(), []
    for metric, minimum in rules:
        if metric not in RULE_RANGES or metric in seen or isinstance(minimum, bool):
            raise ValueError("invalid_close_rules")
        low, high = RULE_RANGES[metric]
        minimum = float(minimum)
        if not math.isfinite(minimum) or not low <= minimum <= high:
            raise ValueError("invalid_close_rules")
        seen.add(metric)
        validated.append([metric, minimum])
    return validated


def _make_watch_payload(approval, evidence_by_symbol, now, policy):
    if not isinstance(approval, ApprovedWatchList) or not isinstance(approval.decision_id, UUID):
        raise ValueError("review_required")
    cairo_dt = _utc_stamp(now).astimezone(CAIRO)
    day = date.fromisoformat(approval.session)
    if not is_egx_session(day) or day != cairo_dt.date():
        raise ValueError("session_not_current")
    display_from, expires_at = _display_window(day)
    if cairo_dt >= expires_at:
        raise ValueError("session_expired")
    if not _budget_ok(policy) or not (1 <= len(approval.items) <= MAX_PENDING_WATCHES):
        raise ValueError("watchlist_capacity")
    prior = _prior_session(day)
    if not datetime.combine(date.fromisoformat(prior), EGX_SESSION_CLOSE, CAIRO) <= _utc_stamp(approval.approved_at) <= cairo_dt:
        raise ValueError("fresh_review_required")
    display_from = max(display_from, _utc_stamp(approval.approved_at).astimezone(CAIRO))
    vip_slot = datetime.combine(day, datetime.min.time().replace(hour=7), CAIRO)
    if approval.vip_dispatch_at is not None and (_utc_stamp(approval.vip_dispatch_at) != vip_slot or display_from > vip_slot):
        raise ValueError("vip_dispatch_must_be_future_0700_of_reviewed_session")
    plans, seen, close_rules = [], set(), {}
    for idea in approval.items:
        if not isinstance(idea, ReviewedPlan) or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,14}", idea.symbol):
            raise ValueError("invalid_watch_symbol")
        if idea.symbol in seen:
            raise ValueError("duplicate_watch_symbol")
        seen.add(idea.symbol)
        if not _rationale(idea.reason_ar):
            raise ValueError("missing_reviewed_rationale")
        conditions = [c.strip() for c in idea.conditions_ar]
        if not (1 <= len(conditions) <= 4 and len(set(conditions)) == len(conditions)
                and all(_rationale(c) for c in conditions)):
            raise ValueError("missing_reviewed_conditions")
        resistances = [float(_decimal(p)) for p in idea.resistance_levels]
        if len(resistances) > 5 or resistances != sorted(set(resistances)):
            raise ValueError("invalid_resistance_levels")
        e = evidence_by_symbol[idea.symbol]
        quote = e["quote"]
        health = close_quote_health(quote, idea.symbol, prior, e["verified_quotes"], require_trading=True)
        if health != "verified" or _utc_stamp(quote["updated_at"]) > _utc_stamp(approval.approved_at):
            raise ValueError("prior_close_not_verified")
        gate = e["market_gate"]
        if publication_market_gate_problem(gate, prior) or gate.get("blocked") is not False:
            raise ValueError("prior_market_not_admissible")
        inventory = e["inventory"]
        inventory_age = (day - _utc_stamp(inventory["observed_at"]).astimezone(CAIRO).date()).days
        if inventory.get("source") != "EODHD" or not 0 <= inventory_age <= 14 or idea.symbol not in inventory["symbols"]:
            raise ValueError("listing_inventory_unverified")
        eligible = e["eligible"]
        if (eligible.get("symbol") != idea.symbol or eligible.get("exchange") != "EGX" or eligible.get("date") != prior
                or _decimal(eligible["last_close"]) != _decimal(quote["close"])
                or (eligible.get("entry_liquidity") or {}).get("eligible") is not True):
            raise ValueError("listing_or_liquidity_rejected")
        sector = e["sectors"]
        if sector.get("date") != prior or (sector.get("sectors") or {}).get(e["sector"].lower(), {}).get("block_new_buys") is not False:
            raise ValueError("prior_sector_not_admissible")
        reviewed_levels = {k: float(_decimal(v)) for k,v in
                           (("last_close", idea.entry_trigger), ("target_price", idea.target), ("stop_loss", idea.stop))}
        ceiling = float(_decimal(idea.entry_ceiling if idea.entry_ceiling is not None else idea.entry_trigger))
        if ceiling < reviewed_levels["last_close"]:
            raise ValueError("invalid_entry_range")
        for ref in (reviewed_levels["last_close"], ceiling):
            check = _manual_geometry({**reviewed_levels, "last_close": ref})
            if not check["accepted"]:
                raise ValueError(check["reason"])
        plan_id = str(uuid5(PLAN_NS, f"{approval.decision_id}:{idea.symbol}"))
        close_rules[plan_id] = validated_close_rules(idea.close_rules)
        plans.append({
            "id": plan_id, "symbol": idea.symbol, "exchange": "EGX",
            "kind": "manual_conditional_plan", "status": "pending", "session": approval.session,
            "entry_trigger": reviewed_levels["last_close"], "entry_ceiling": ceiling, "target_price": reviewed_levels["target_price"],
            "stop_loss": reviewed_levels["stop_loss"], "needs_confirmation": True, "source": "manual",
            "expires_at": expires_at.isoformat(), "reason_ar": idea.reason_ar.strip(),
            "reference_close": float(_decimal(quote["close"])), "reference_session": prior,
            "conditions_ar": conditions, "resistance_levels": resistances,
            "potential_pct_at_ceiling": round(100*(reviewed_levels["target_price"]/ceiling-1), 4),
        })
    payload = {"schema_version": PLAN_SCHEMA, "session": approval.session, "approval_ref": str(approval.decision_id),
               "status": "approved_pending", "display_from": display_from.isoformat(),
               "expires_at": expires_at.isoformat(), "plans": plans, "close_rules": close_rules,
               "vip_dispatch_at": vip_slot.isoformat() if approval.vip_dispatch_at is not None else None}
    return payload


def stage_watch_list(ledger, approval, evidence_by_symbol, now, policy, *, home_support_verified=False):
    """Future trusted administrative entrypoint only; no route registered.

    The ledger adapts read_checkpoint + replace_checkpoint(expected=None) on
    the private checkpoint table. Only this bounded namespace may be touched.
    Once a session is staged, differing approval cannot overwrite or delete it.
    """
    if home_support_verified is not True:
        return _result("blocked", "pending_home_and_entitlements_not_verified")
    try:
        payload = _make_watch_payload(approval, evidence_by_symbol, now, policy)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
        return _result("rejected", str(exc) if isinstance(exc, ValueError) else "invalid_or_missing_evidence")
    key = PLAN_KEY_PREFIX + approval.session
    try:
        previous = ledger.read(key)
        if previous:
            stable = {k: v for k,v in previous["payload"].items() if k != "_version"}
            return _result("already_staged" if stable == payload else "rejected",
                           "idempotent" if stable == payload else "session_plan_conflict")
        saved = ledger.insert_if_absent(key, payload)
        if saved:
            stable = {k: v for k,v in saved["payload"].items() if k != "_version"}
            if stable == payload:
                return _result("staged", "pending_not_an_active_recommendation", count=len(payload["plans"]))
        return _result("unknown", "plan_write_unconfirmed")
    except Exception:
        return _result("unknown", "plan_write_unconfirmed")


def _project_watch_payload(payload, day):
    display, expiry = _display_window(day)
    day_s = day.isoformat()
    actual_display = _utc_stamp(payload["display_from"])
    if (payload.get("schema_version") != PLAN_SCHEMA or payload.get("session") != day_s
            or payload.get("status") != "approved_pending" or not UUID(payload["approval_ref"])
            or not display <= actual_display < expiry or _utc_stamp(payload["expires_at"]) != expiry):
        return []
    rows = payload.get("plans")
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_PENDING_WATCHES:
        return []
    keys = ("id","symbol","exchange","kind","status","session","entry_trigger","entry_ceiling","target_price",
            "stop_loss","needs_confirmation","source","expires_at","reason_ar","reference_close","reference_session",
            "conditions_ar","resistance_levels","potential_pct_at_ceiling")
    seen, result = set(), []
    for row in rows:
        symbol = row["symbol"]
        trigger = _decimal(row["entry_trigger"])
        ceiling = _decimal(row["entry_ceiling"])
        if (not re.fullmatch(r"[A-Z][A-Z0-9_]{0,14}", symbol) or symbol in seen
                or row["id"] != str(uuid5(PLAN_NS, f"{payload['approval_ref']}:{symbol}"))
                or row["exchange"] != "EGX" or row["kind"] != "manual_conditional_plan"
                or row["status"] != "pending" or row["session"] != day_s
                or row["needs_confirmation"] is not True or row["source"] != "manual"
                or _utc_stamp(row["expires_at"]) != expiry or not _rationale(row["reason_ar"])
                or row["reference_session"] != _prior_session(day)
                or ceiling < trigger or not _decimal(row["reference_close"])):
            return []
        conditions, resistances = row["conditions_ar"], row["resistance_levels"]
        if (not isinstance(conditions, list) or not 1 <= len(conditions) <= 4
                or not all(_rationale(c) for c in conditions) or len(set(conditions)) != len(conditions)
                or not isinstance(resistances, list) or len(resistances) > 5):
            return []
        levels = [_decimal(item) for item in resistances]
        if levels != sorted(set(levels)):
            return []
        expected_potential = round(100*(float(_decimal(row["target_price"]))/float(ceiling)-1),4)
        if row["potential_pct_at_ceiling"] != expected_potential:
            return []
        for ref in (trigger, ceiling):
            if not _manual_geometry({"last_close":float(ref),
                                         "target_price":float(_decimal(row["target_price"])),
                                         "stop_loss":float(_decimal(row["stop_loss"]))})["accepted"]:
                return []
        result.append({k:row[k] for k in keys})
        seen.add(symbol)
    return result


def home_watch_projection(ledger, now, *, has_site_pro=False):
    """Sanitized pending display only; no active entry, AI score or private review ID."""
    if has_site_pro is not True:
        return []
    try:
        cairo_dt = _utc_stamp(now).astimezone(CAIRO)
        day = cairo_dt.date()
        if not is_egx_session(day):
            return []
        display, expiry = _display_window(day)
        if not display <= cairo_dt < expiry:
            return []
        payload = (ledger.read(PLAN_KEY_PREFIX+day.isoformat()) or {})["payload"]
        if cairo_dt < _utc_stamp(payload["display_from"]):
            return []
        return _project_watch_payload(payload, day)
    except Exception:
        return []


def approved_morning_watch_window(now):
    local = _utc_stamp(now).astimezone(CAIRO)
    day = local.date()
    slot = local.replace(hour=7,minute=0,second=0,microsecond=0)
    return slot if is_egx_session(day) and slot <= local < slot+timedelta(minutes=3) else None


def morning_watch_projection(ledger, now):
    """Exact persisted approval for the current morning dispatch; never for home."""
    slot = approved_morning_watch_window(now)
    if slot is None:
        return [], None
    try:
        state=ledger.read(PLAN_KEY_PREFIX+slot.date().isoformat())
        payload=(state or {}).get("payload") or {}
        if (not payload.get("vip_dispatch_at") or _utc_stamp(payload["vip_dispatch_at"])!=slot
                or _utc_stamp(payload["display_from"])>_utc_stamp(now)):
            return [], None
        rows=_project_watch_payload(payload,slot.date())
        return (rows,payload["approval_ref"]) if rows else ([],None)
    except (ValueError,TypeError,AttributeError,KeyError,OverflowError):
        return [], None


def read_approved_manual_plan(ledger, plan_id, now, *, has_site_pro=False, require_morning_dispatch=False):
    """An exact non-active row; delivery can additionally require the approved slot."""
    try:
        requested = str(UUID(str(plan_id)))
    except (TypeError, ValueError):
        return None
    if has_site_pro is not True:
        return None
    rows = (morning_watch_projection(ledger,now)[0] if require_morning_dispatch is True
            else home_watch_projection(ledger,now,has_site_pro=True))
    return next((row for row in rows if row["id"]==requested),None)


def confirm_watched_entry(ledger, adapter, intent, policy, *, presentation_ready=False):
    """A separate post-close approval can create a canonical reference, never a fill.

    Expires with the named session. It is not a monitor for intraday trigger
    touches. A quote outside the approved range cannot be cured by chasing.
    """
    if presentation_ready is not True:
        return _result("blocked", "manual_source_display_and_delivery_not_verified")
    try:
        if (not isinstance(intent, ReviewedManualDecision) or not isinstance(intent.watch_plan_id, UUID)):
            return _result("rejected", "exact_plan_review_required")
        now = adapter.now()
        clock = _check_clock(intent, now)
        if clock:
            return _result("pending" if clock == "awaiting_session_close" else "rejected", clock)
        day = date.fromisoformat(intent.session)
        if _utc_stamp(now) >= _display_window(day)[1]:
            return _result("rejected", "confirmed_entry_window_ended")
        saved = (ledger.read(PLAN_KEY_PREFIX+intent.session) or {})["payload"]
        plan = next((row for row in _project_watch_payload(saved,day)
                     if row["id"] == str(intent.watch_plan_id) and row["symbol"] == intent.symbol), None)
        if not plan:
            return _result("rejected", "approved_watch_unavailable")
        if not _decimal(plan["entry_trigger"]) <= _decimal(intent.entry_reference) <= _decimal(plan["entry_ceiling"]):
            return _result("rejected", "outside_approved_entry_range")
        if _decimal(plan["target_price"]) != _decimal(intent.target) or _decimal(plan["stop_loss"]) != _decimal(intent.stop):
            return _result("rejected", "approved_levels_changed")
        if intent.technical_conditions_confirmed is not True:
            return _result("rejected", "technical_conditions_not_reviewed")
    except Exception:
        return _result("rejected", "approved_watch_unavailable")
    return register_with_approved_adapter(adapter,intent,policy,presentation_ready=True)


class CheckpointLedger:
    """Typed narrow adapter; disallows lookup or modification of strategy keys."""
    def __init__(self, service_client):
        self._client = service_client

    @staticmethod
    def _allowed(key):
        if not key.startswith(PLAN_KEY_PREFIX):
            raise ValueError("wrong_checkpoint_namespace")
        day = key[len(PLAN_KEY_PREFIX):]
        if date.fromisoformat(day).isoformat() != day:
            raise ValueError("invalid_checkpoint_date")

    def read(self, key):
        self._allowed(key)
        from api.daily_recovery_state import read_checkpoint
        return read_checkpoint(self._client, key)

    def insert_if_absent(self, key, payload):
        self._allowed(key)
        if (payload.get("schema_version") != PLAN_SCHEMA
                or PLAN_KEY_PREFIX+payload.get("session","") != key
                or payload.get("status") != "approved_pending"):
            raise ValueError("invalid_checkpoint_payload")
        from api.daily_recovery_state import replace_checkpoint
        return replace_checkpoint(self._client, key, payload, expected=None)


CLAIM_PREFIX = "manual_medium_registration_claim_v1:"


class RegistrationAdapter:
    """Service-side integration primitive, never construct from request payload.

    Existing EGX RPC is the only scan_results write route. The separate unique
    checkpoint is used as a durable fail-closed one-shot latch. If process or
    transport fails after claiming, reconcile by readback, never auto-retry.
    """
    def __init__(self, service_client, trusted_load_evidence, *, clock=None):
        self._client = service_client
        self._load = trusted_load_evidence
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._claimed = None

    def now(self):
        return self._clock()

    def load_evidence(self, reviewed_intent):
        return self._load(reviewed_intent)

    def read_batch(self, batch):
        return (self._client.table("scan_results")
                .select("id,batch_id,symbol,exchange,is_public,model_name,precision,signal,status,rich_details")
                .eq("batch_id", str(UUID(batch))).eq("exchange", "EGX")
                .limit(2).execute().data)

    def claim_once(self, decision_id):
        if not isinstance(decision_id, UUID) or self._claimed is not None:
            return False
        from api.daily_recovery_state import replace_checkpoint
        state = replace_checkpoint(self._client, CLAIM_PREFIX+str(decision_id),
                    {"status":"attempt_claimed", "source": SOURCE_VERSION}, expected=None)
        if not state:
            return False
        self._claimed = decision_id
        return True

    def publish_egx_rpc(self, params):
        row = params.get("p_row") or {}
        decision_id = self._claimed
        self._claimed = None
        provenance = (row.get("rich_details") or {}).get("recommendation_source") or {}
        if (decision_id is None or row.get("batch_id") != str(uuid5(BATCH_NS,str(decision_id)))
                or provenance.get("decision_id") != str(decision_id) or provenance.get("version") != SOURCE_VERSION
                or row.get("model_name") != MANUAL_MODEL_MARKER or row.get("exchange") != "EGX"):
            raise RuntimeError("manual_egx_publication_not_claimed")
        return self._client.rpc("publish_public_recommendation", params).execute().data
