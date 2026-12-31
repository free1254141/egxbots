"""One VIP and Android alert for an exactly confirmed medium watch entry.

Approval of a pending watch is not evidence of entry. This worker lane is
separate from the morning watch digest, generic recommendation mirroring and
model performance counts. A provider receipt is not a broker fill or proof
that a customer saw the alert.
"""
from datetime import datetime, timedelta, timezone
import os
import re
from uuid import UUID

from api.daily_recovery_state import read_checkpoint, replace_checkpoint
from api.egx_trading_calendar import is_egx_session
from api.manual_medium import CAIRO, SOURCE_VERSION, _decimal, _utc_stamp
from api.manual_medium_observed_lifecycle import validate_observed_entry
from api.manual_medium_intraday import RANGE_MODE
from api.manual_medium_vip import _vip_target
from api.manual_medium_watch_checks import ATTEMPT_KEY


# Cover the same-day midday worker after a morning interruption, not old sessions.
_MAX_ALERT_AGE = timedelta(hours=3)
_VIP_KEY = "manual_medium_entry_vip_v1:"
_ANDROID_KEY = "manual_medium_entry_android_v1:"
_ROW_COLUMNS = (
    "id,batch_id,created_at,symbol,exchange,status,signal,is_public,model_name,"
    "precision,risk_adjusted_return,rich_details"
)


def _fresh(public_at, now):
    return (public_at.astimezone(CAIRO).date() == now.astimezone(CAIRO).date()
            and is_egx_session(public_at.astimezone(CAIRO).date())
            and timedelta(0) <= now - public_at <= _MAX_ALERT_AGE)


def _confirmed_open_entry(client, pid, now):
    ledger = read_checkpoint(client, ATTEMPT_KEY + pid)
    claim = (ledger or {}).get("payload") or {}
    if claim.get("status") != "confirmed" or claim.get("plan_id") != pid:
        return None
    row_id = str(claim.get("row_id") or "")
    # Production scan_results.id is UUID; older deployments/fixtures can
    # still use a positive signed bigint. Preserve exact typed lookup and
    # the independent read-back against the durable claim for both schemas.
    if re.fullmatch(r"[1-9][0-9]{0,18}", row_id):
        lookup_id = int(row_id)
        if lookup_id > 2**63 - 1:
            return None
    else:
        try:
            if str(UUID(row_id)) != row_id:
                return None
        except (ValueError, TypeError, AttributeError):
            return None
        lookup_id = row_id
    batch = claim["batch_id"]
    if str(UUID(batch)) != batch or claim["proposed"]["batch_id"] != batch:
        return None
    rows = (client.table("scan_results").select(_ROW_COLUMNS)
            .eq("id", lookup_id).eq("batch_id", batch).eq("exchange", "EGX")
            .eq("status", "open").eq("signal", "BUY").eq("is_public", True)
            .limit(2).execute().data)
    if not isinstance(rows, list) or len(rows) != 1:
        return None
    row = rows[0]
    if str(row.get("id")) != row_id or claim["proposed"]["symbol"] != row["symbol"]:
        return None
    day, entry = validate_observed_entry(row, claim)
    source = row["rich_details"]["recommendation_source"]
    snap = row["rich_details"]["entry_snapshot"]
    public_at = _utc_stamp(row["created_at"])
    market_at = _utc_stamp(snap["quote_receipt"]["as_of"])
    target, stop = _decimal(snap["target_price"]), _decimal(snap["stop_loss"])
    if (source["version"] != SOURCE_VERSION
            or str(UUID(source["decision_id"])) != source["decision_id"]
            or _utc_stamp(source["approved_at"]) > market_at
            or not ((source["activation_mode"] == "approved_numeric_intraday_rules" and source["technical_conditions_confirmed"] is True)
                    or (source["activation_mode"] == RANGE_MODE and source["technical_conditions_confirmed"] is False
                        and source.get("range_confirmed") is True))
            or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,14}", row["symbol"])
            or not 0 < stop < entry < target
            or not _decimal(snap["entry_trigger"]) <= entry <= _decimal(snap["entry_ceiling"])
            or not _fresh(public_at, now)):
        return None
    return {
        "row_id": row_id, "plan_id": pid, "session": day, "public_at": public_at,
        "symbol": row["symbol"], "entry": entry, "target": target, "stop": stop,
        "href": f"/scanner/backtests?tab=bots&market=egx&followup_id={pid}#medium-followups",
    }


def _send_once(client, key, entry, clock, send):
    """No repeat send on a race, worker crash, unknown provider response or CAS failure."""
    try:
        old = read_checkpoint(client, key)
        if old is not None:
            if (old.get("payload") or {}).get("status") == "done":
                return {"status": "previous_attempt_recorded"}
            return {"status": "attempt_needs_reconciliation"}
        if not _fresh(entry["public_at"], clock()):
            return {"status": "outside_alert_window"}
        claim = replace_checkpoint(client, key, {
            "status": "attempt_claimed", "plan_id": entry["plan_id"],
            "row_id": entry["row_id"], "session": entry["session"],
        }, expected=None)
        if not claim:
            return {"status": "claim_unconfirmed"}
    except Exception:
        return {"status": "tracking_unavailable_no_send"}

    try:
        # Last read before dispatch: no alert after a concurrent close and no
        # substitution of a different record with the same symbol.
        confirmed = _confirmed_open_entry(client, entry["plan_id"], clock())
        if confirmed != entry or not _fresh(entry["public_at"], clock()):
            return {"status": "open_entry_not_reconfirmed_no_send"}
    except Exception:
        return {"status": "open_entry_not_reconfirmed_no_send"}
    try:
        result = send()
        if result is None:
            return {"status": "delivery_unconfirmed_no_retry"}
    except Exception:
        return {"status": "delivery_unconfirmed_no_retry"}

    try:
        done = replace_checkpoint(client, key, {
            **claim["payload"], "status": "done", "provider_receipt": result,
        }, expected=claim)
    except Exception:
        done = None
    return result if done else {"status": "receipt_checkpoint_unconfirmed_no_retry"}


def _mock_only():
    return bool(os.getenv("PYTEST_CURRENT_TEST") or os.getenv("TESTING", "").lower() == "true")


def _levels(entry):
    def value(name):
        return format(entry[name].normalize(), "f")
    return f"الدخول المرصود: {value('entry')} | الهدف: {value('target')} | الوقف: {value('stop')} ج.م"


def _vip_dispatch(client, entry, clock, sender, vip_target, free_target):
    from api.recommendation_events import telegram_recommendations_read_only
    if telegram_recommendations_read_only():
        return {"status": "delivery_disabled"}
    if sender is None and (_mock_only() or os.getenv("TELEGRAM_TEST_MODE", "").lower() == "true"):
        return {"status": "test_mock_blocked"}
    try:
        if vip_target is None or free_target is None:
            from api.plan_limits import telegram_free_channel_target, telegram_pro_channel_target
            vip_target = telegram_pro_channel_target() if vip_target is None else vip_target
            free_target = telegram_free_channel_target() if free_target is None else free_target
        dest = _vip_target(vip_target, free_target)
        if dest is None:
            return {"status": "vip_target_unavailable"}
        chat, topic = dest
        if sender is None:
            from api.telegram_bot import get_telegram_bot
            bot = get_telegram_bot()
            if not bot or not getattr(bot, "token", None):
                return {"status": "vip_bot_unavailable"}
            blocked = (*getattr(bot, "LEGACY_BAD_CHAT_IDS", ()), getattr(bot, "DEFAULT_CHANNEL_ID", None))
            if any(str(chat) == str(value).split("_")[0] for value in blocked):
                return {"status": "vip_target_unavailable"}
            sender = lambda body: bot._call_api("sendMessage", body)
    except Exception:
        return {"status": "vip_configuration_unavailable"}

    def send():
        message = (
            f"<b>فتح صفقة متابعة المدى المتوسط | {entry['symbol']}</b>\n"
            f"{_levels(entry)}\n"
            f'<a href="https://egxbots.com{entry["href"].replace("&", "&amp;")}">تفاصيل الصفقة</a>\n'
            "دخول تحليلي وفق السعر المرصود، مش تنفيذ أمر عند وسيط."
        )
        body = {
            "chat_id": chat, "text": message, "parse_mode": "HTML",
            "disable_web_page_preview": True,
            **({"message_thread_id": topic} if topic is not None else {}),
        }
        reply = sender(body)
        result = reply.get("result") or {}
        rid = result.get("message_id")
        if (reply.get("ok") is not True or type(rid) is not int or rid <= 0
                or (result.get("chat") or {}).get("id") != chat
                or (topic is not None and result.get("message_thread_id") != topic)):
            return None
        return {"status": "sent", "message_id": rid, "chat_id": chat, "message_thread_id": topic}

    return _send_once(client, _VIP_KEY + entry["plan_id"], entry, clock, send)


def _android_dispatch(client, entry, clock, sender):
    if sender is None:
        if _mock_only():
            return {"status": "test_mock_blocked"}
        from api.artoro_native_push import MANUAL_MEDIUM_SOURCE, dispatch_event
        sender = dispatch_event
    else:
        from api.artoro_native_push import MANUAL_MEDIUM_SOURCE

    def send():
        result = sender(
            client, "signal", f"medium-followup-entry:{entry['plan_id']}", audience="pro",
            subkind="medium_followup_entry",
            title=f"{entry['symbol']} — فتح صفقة متابعة",
            body="اتأكد فتح صفقة متابعة في المدى المتوسط. افتح ARTORO لمستوياتها وتفاصيلها.",
            href=entry["href"], source=MANUAL_MEDIUM_SOURCE,
        )
        status = result.get("status")
        counts = {k: result.get(k, 0) for k in ("accepted", "failed", "devices", "unconfirmed")}
        no_recipients = {"disabled", "wrong_followup_package", "owner_test_only", "followup_entitlement_unavailable"}
        allowed = {"completed", "partial_failure", "failed", "skipped", "unconfirmed"} | no_recipients
        if (status not in allowed or any(type(v) is not int or v < 0 for v in counts.values())
                or counts["accepted"] + counts["failed"] + counts["unconfirmed"] != counts["devices"]
                or (counts["accepted"] > 0) != (status in {"completed", "partial_failure"})
                or (status == "completed" and (counts["failed"] or counts["unconfirmed"]))
                or (status == "partial_failure" and not (counts["failed"] or counts["unconfirmed"]))
                or (status in no_recipients | {"skipped"} and counts["devices"])):
            return None
        return {"status": status, **counts}

    return _send_once(client, _ANDROID_KEY + entry["plan_id"], entry, clock, send)


def dispatch_confirmed_manual_medium_entry(client, plan_id, *, now=None,
                                           telegram_sender=None, android_sender=None,
                                           vip_target=None, free_target=None):
    """Notify both authorized channels for a fresh exact open row, at most once.

    Injected clocks and transports are for isolated replay. Internal callers
    should omit them to re-check wall time before any production send.
    """
    try:
        pid = str(UUID(str(plan_id)))
        if pid != plan_id:
            return {"status": "invalid_plan"}
        fixed = _utc_stamp(now) if now is not None else None
        entry = _confirmed_open_entry(client, pid, fixed or datetime.now(timezone.utc))
        if entry is None:
            return {"status": "fresh_open_entry_not_confirmed"}
    except Exception:
        return {"status": "fresh_open_entry_not_confirmed"}

    def clock(mock_sender):
        return lambda: fixed if mock_sender is not None and fixed is not None else datetime.now(timezone.utc)

    # Control failures independently; neither provider can block the other.
    results = {"status": "checked"}
    for channel, send in (
        ("telegram", lambda: _vip_dispatch(client, entry, clock(telegram_sender), telegram_sender,
                                           vip_target, free_target)),
        ("android", lambda: _android_dispatch(client, entry, clock(android_sender), android_sender)),
    ):
        try:
            results[channel] = send()
        except Exception:
            results[channel] = {"status": "dispatch_unavailable"}
    return results
