"""Bounded, multi-session watch-only lifecycle; never renews publication authority."""
from datetime import date, timedelta
from api.manual_medium import CAIRO, PLAN_KEY_PREFIX, MAX_PENDING_WATCHES, _display_window, _project_watch_payload, _utc_stamp
from api.daily_recovery_state import read_checkpoint, replace_checkpoint

DISCOVERY_DAYS = 30  # One-time/recent approval discovery only; not a lifetime.
WATCH_INDEX_KEY = "manual_medium_watch_index_v1"
INDEX_SCHEMA = "manual_medium_watch_index_v1"
# Safety bound for a single checkpoint; reaching it reports an error, never
# silently removes or expires an approval.
MAX_INDEX_SESSIONS = 365
WATCH_STATE_KEY = "manual_medium_watch_lifecycle_v1:"
_ADMISSION_ATTEMPT_KEY = "manual_medium_intraday_attempt_v1:"
END_REASONS = {"stop_before_entry", "target_before_entry"}

def read_rows(client, keys):
    if not keys:
        return {}
    out = {}
    for start in range(0, len(keys), 60):
        group = keys[start:start+60]
        response = client.table("short_swing_checkpoints").select("checkpoint_key,payload").in_("checkpoint_key", group).limit(len(group)+1).execute()
        rows = response.data
        if not isinstance(rows, list) or len(rows)>len(group):
            raise ValueError("invalid_watch_ledger")
        for r in rows:
            key=r.get("checkpoint_key")
            if key not in group or key in out or not isinstance(r.get("payload"),dict):
                raise ValueError("invalid_watch_ledger")
            out[key]=r["payload"]
    return out

def monitoring_groups(client, now, *, persist_index=False):
    """Immutable prior approvals, newest per symbol, stable ID across sessions.
    Only a watch is carried; original activation permission is never carried.
    """
    instant=_utc_stamp(now)
    today=instant.astimezone(CAIRO).date()
    prior=read_checkpoint(client,WATCH_INDEX_KEY)
    indexed=[]
    if prior:
        payload=prior["payload"]
        raw=payload.get("sessions")
        if payload.get("schema_version")!=INDEX_SCHEMA or not isinstance(raw,list) or len(raw)>MAX_INDEX_SESSIONS or len(set(raw))!=len(raw):
            raise ValueError("invalid_monitor_index")
        for x in raw:
            parsed=date.fromisoformat(x)
            if parsed.isoformat()!=x or parsed>today:
                raise ValueError("invalid_monitor_index_session")
            indexed.append(parsed)
    days=sorted(set(indexed+[today-timedelta(days=i) for i in range(DISCOVERY_DAYS)]),reverse=True)
    keys=[PLAN_KEY_PREFIX+d.isoformat() for d in days]
    records=read_rows(client,keys)
    found=[]
    candidates=[]
    for day,key in zip(days,keys):
        payload=records.get(key)
        if not payload:
            continue
        try:
            if instant<_utc_stamp(payload["display_from"]):
                continue
            plans=_project_watch_payload(payload,day)
            if plans:
                found.append(day.isoformat())
            for p in plans:
                candidates.append((payload,{**p,"original_session":p["session"],
                    "session":today.isoformat(),"expires_at":_display_window(today)[1].isoformat()}))
        except (ValueError,TypeError,KeyError,AttributeError,OverflowError):
            continue
    # Durable index retains the original approval day indefinitely. A copied
    # session is NOT an admission or notification approval. Never drop a
    # prior session after a transient missing read.
    union=sorted(set(x.isoformat() for x in indexed)|set(found))
    if len(union)>MAX_INDEX_SESSIONS:
        raise ValueError("monitor_index_capacity_requires_expansion")
    if persist_index and union and (not prior or prior["payload"].get("sessions")!=union):
        if not replace_checkpoint(client,WATCH_INDEX_KEY,{"schema_version":INDEX_SCHEMA,"sessions":union},expected=prior):
            raise ValueError("monitor_index_write_unconfirmed")
    ids=list(dict.fromkeys(p["id"] for _,p in candidates))
    states=read_rows(client,[prefix+i for prefix in (WATCH_STATE_KEY,_ADMISSION_ATTEMPT_KEY) for i in ids])
    seen, groups=set(),{}
    for payload,p in candidates:
        if p["symbol"] in seen:
            continue
        seen.add(p["symbol"])
        state=states.get(WATCH_STATE_KEY+p["id"])
        if state:
            if (state.get("plan_id")!=p["id"] or state.get("symbol")!=p["symbol"] or state.get("status") not in {"watching","ended"}
                    or (state.get("status")=="ended" and state.get("reason") not in END_REASONS)):
                raise ValueError("invalid_watch_state")
            if state["status"]=="ended":
                continue
        attempt=states.get(_ADMISSION_ATTEMPT_KEY+p["id"]) or {}
        if attempt.get("status")=="confirmed":
            reference=((attempt.get("proposed") or {}).get("rich_details") or {}).get("entry_snapshot") or {}
            # Today remains eligible for missing receipt reconciliation; old
            # confirmed entries belong to the active lifecycle, not the watch cap.
            if reference.get("price_date")!=today.isoformat():
                continue
        if len([x for g in groups.values() for x in g["plans"]])>=MAX_PENDING_WATCHES:
            break
        group=groups.setdefault(payload["approval_ref"],{"payload":payload,"plans":[]})
        group["plans"].append(p)
    return groups

def terminal_reason(plan, quote):
    """No actual trade: only verified observed points can invalidate the idea."""
    from api.manual_medium import _decimal
    if not quote or quote.get("session")!=plan.get("session"):
        return None
    price=_decimal(quote["price"])
    if price<=_decimal(plan["stop_loss"]):
        return "stop_before_entry"
    if price>=_decimal(plan["target_price"]):
        return "target_before_entry"
    return None

def record_terminal(client, plan, quote, reason, now):
    """Immutable terminal state; no scan_results or notification side effects."""
    if reason not in END_REASONS or terminal_reason(plan,quote)!=reason:
        raise ValueError("terminal_evidence_mismatch")
    key=WATCH_STATE_KEY+plan["id"]
    old=read_checkpoint(client,key)
    if old and (old["payload"].get("plan_id")!=plan["id"] or old["payload"].get("symbol")!=plan["symbol"]):
        raise ValueError("invalid_existing_watch_state")
    if old and old["payload"].get("status")=="ended":
        return old["payload"].get("reason") in END_REASONS
    result=replace_checkpoint(client,key,{"status":"ended","plan_id":plan["id"],"symbol":plan["symbol"],
       "reason":reason,"session":plan["session"],"checked_at":_utc_stamp(now).isoformat(),"quote":quote},expected=old)
    return bool(result)


def watch_ended(client, plan):
    old=read_checkpoint(client,WATCH_STATE_KEY+plan["id"])
    if not old:
        return False
    p=old["payload"]
    if p.get("plan_id")!=plan["id"] or p.get("symbol")!=plan["symbol"] or p.get("status") not in {"watching","ended"}:
        raise ValueError("invalid_existing_watch_state")
    return p["status"]=="ended"

def record_review(client,plan,outcome,now):
    """Persist most recent check only; an ended watch can never be reopened."""
    key=WATCH_STATE_KEY+plan["id"]
    old=read_checkpoint(client,key)
    if old:
        p=old["payload"]
        if p.get("plan_id")!=plan["id"] or p.get("symbol")!=plan["symbol"] or p.get("status") not in {"watching","ended"}:
            raise ValueError("invalid_existing_watch_state")
        if p["status"]=="ended":
            return True
        if _utc_stamp(p["checked_at"])>=_utc_stamp(now):
            return True
    quote=outcome.get("quote")
    earlier=(old or {}).get("payload",{}).get("first_range_evidence")
    current=outcome.get("range_evidence")
    # The first certified point in range is an observation, never a fill.
    first=earlier or current
    return bool(replace_checkpoint(client,key,{"status":"watching","plan_id":plan["id"],"symbol":plan["symbol"],
        "reason":outcome["reason"],"session":plan["session"],"checked_at":_utc_stamp(now).isoformat(),
        "quote":quote,"first_range_evidence":first},expected=old))
