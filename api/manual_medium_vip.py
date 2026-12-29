"""Explicitly approved single-group pending watch notices; no generic fan-out."""
from datetime import datetime, timezone
import html
import os
import re

from api.manual_medium import (CheckpointLedger, approved_morning_watch_window,
                               morning_watch_projection, _utc_stamp)

VIP_SEND_KEY = "manual_medium_watch_vip_v1:"
ANDROID_SEND_KEY = "manual_medium_watch_android_v1:"


def _text(value):
    return html.escape(str(value), quote=False)


def _post_body(plans):
    lines=[
        "<b>متابعة مشروطة | EGX BOTS VIP</b>",
        "المستويات التالية للمتابعة فقط، لم يتفعل أي دخول ولم تُسجّل صفقة.",
    ]
    for p in plans:
        first=_text(f"{float(p['entry_trigger']):g}")
        cap=_text(f"{float(p['entry_ceiling']):g}")
        levels=first if first==cap else f"{first} إلى {cap}"
        goal,stop = (_text(f"{float(p[key]):g}") for key in ("target_price","stop_loss"))
        lines += [
            "",
            f"<b>{_text(p['symbol'])}</b> — شرط الدخول: {levels}",
            f"الهدف: {goal} | الوقف: {stop}",
            f"سبب المتابعة: {_text(p['reason_ar'])}",
            "التأكيد المطلوب: " + "؛ ".join(_text(c) for c in p["conditions_ar"]),
        ]
    lines += ["", 'التفاصيل: https://egxbots.com/?market=egx#medium-followups',
              "متابعة تحليلية لأغراض البحث، وليست أمر شراء أو وعدًا بعائد."]
    msg="\n".join(lines)
    if len(msg.encode("utf-16-le"))//2>3900:
        raise ValueError("watch_digest_exceeds_single_message")
    return msg


def _vip_target(raw, free_raw):
    """Numeric explicit VIP target; never use wrapper fallback or free mirror."""
    m=re.fullmatch(r"(-100[0-9]{6,14})(?:_([1-9][0-9]{0,9}))?",str(raw or "").strip())
    if not m:
        return None
    chat=int(m.group(1))
    if str(chat)==str(free_raw or "").strip().split("_")[0]:
        return None
    topic=int(m.group(2)) if m.group(2) else None
    return chat,topic


def dispatch_approved_watch_to_vip(client, *, now=None, sender=None, target=None, free_target=None, delivery_allowed=None):
    """One slot, one chat ID, one durable attempt; never retries an uncertain send."""
    from api.daily_recovery_state import read_checkpoint, replace_checkpoint
    now=_utc_stamp(now or datetime.now(timezone.utc))
    slot=approved_morning_watch_window(now)
    if slot is None:
        return {"status":"outside_approved_slot"}
    day=slot.date()
    use_live_transport=sender is None
    if use_live_transport and (os.getenv("PYTEST_CURRENT_TEST")
            or os.getenv("TESTING")=="true" or os.getenv("TELEGRAM_TEST_MODE")=="true"):
        return {"status":"test_mock_blocked"}
    if delivery_allowed is None:
        from api.daily_bot_run import _telegram_recommendation_writes_enabled
        delivery_allowed=_telegram_recommendation_writes_enabled()
    if delivery_allowed is not True:
        return {"status":"delivery_disabled"}
    ledger=CheckpointLedger(client)
    try:
        plans,approval=morning_watch_projection(ledger,now)
        if not plans or not approval:
            return {"status":"no_approved_slot_plan"}
        msg=_post_body(plans)
        if target is None or free_target is None:
            from api.plan_limits import telegram_free_channel_target, telegram_pro_channel_target
            target=telegram_pro_channel_target() if target is None else target
            free_target=telegram_free_channel_target() if free_target is None else free_target
        dest=_vip_target(target,free_target)
        if dest is None:
            return {"status":"vip_target_unavailable"}
        chat,topic=dest
        if sender is None:
            from api.telegram_bot import get_telegram_bot
            bot=get_telegram_bot()
            if not bot or not getattr(bot,"token",None):
                return {"status":"vip_bot_unavailable"}
            if any(str(chat)==str(value).split("_")[0] for value in
                   (*getattr(bot,"LEGACY_BAD_CHAT_IDS",()), getattr(bot,"DEFAULT_CHANNEL_ID",None))):
                return {"status":"vip_target_unavailable"}
            # _call_api performs one HTTP request, unlike generic formatting
            # retries, device mirrors or multiple-message queues.
            sender=lambda body:bot._call_api("sendMessage",body)
        key=VIP_SEND_KEY+day.isoformat()
        old=read_checkpoint(client,key)
        if old:
            return {"status":"already_sent" if (old.get("payload") or {}).get("status")=="sent" else "attempt_needs_reconciliation"}
        claim=replace_checkpoint(client,key,{
            "status":"attempt_claimed","approval_ref":approval,"session":day.isoformat(),
            "plan_ids":[p["id"] for p in plans],
        },expected=None)
        if not claim:
            return {"status":"claim_unconfirmed"}
    except Exception:
        return {"status":"preflight_unverified"}
    try:
        body={"chat_id":chat,"text":msg,"parse_mode":"HTML","disable_web_page_preview":True}
        if topic is not None:
            body["message_thread_id"]=topic
        # Recheck wall time after durable work for the real provider. Injection
        # lets replay verify the requested historical slot without network.
        if use_live_transport and approved_morning_watch_window(datetime.now(timezone.utc)) != slot:
            return {"status":"slot_closed_no_send"}
        reply=sender(body)
        result=reply.get("result") or {}
        rid=result.get("message_id")
        if (reply.get("ok") is not True or type(rid) is not int or rid<=0
                or (result.get("chat") or {}).get("id")!=chat
                or (topic is not None and result.get("message_thread_id")!=topic)):
            return {"status":"delivery_unconfirmed_no_retry"}
        done=replace_checkpoint(client,key,{
            **claim["payload"],"status":"sent","receipt":{"message_id":rid,"chat_id":chat,"message_thread_id":topic},
        },expected=claim)
        return {"status":"sent","count":len(plans)} if done else {"status":"receipt_checkpoint_unconfirmed_no_retry"}
    except Exception:
        return {"status":"delivery_unconfirmed_no_retry"}



def dispatch_approved_watch_to_android(client, plan_id, *, now=None, sender=None):
    """One durable attempt for this exact pending plan, apart from any VIP send."""
    from api.daily_recovery_state import read_checkpoint, replace_checkpoint
    use_live_transport=sender is None
    now=_utc_stamp(now or datetime.now(timezone.utc))
    slot=approved_morning_watch_window(now)
    if slot is None:
        return {"status":"outside_approved_slot"}
    if use_live_transport and (os.getenv("PYTEST_CURRENT_TEST") or os.getenv("TESTING")=="true"):
        return {"status":"test_mock_blocked"}
    try:
        plans,approval=morning_watch_projection(CheckpointLedger(client),now)
        if not approval or plan_id not in {p["id"] for p in plans}:
            return {"status":"no_approved_slot_plan"}
        if sender is None:
            from api.artoro_native_push import notify_approved_medium_followup
            sender=notify_approved_medium_followup
        key=f"{ANDROID_SEND_KEY}{slot.date().isoformat()}:{plan_id}"
        old=read_checkpoint(client,key)
        if old:
            status=(old.get("payload") or {}).get("status")
            return {"status":"previous_attempt_recorded" if status=="done" else "attempt_needs_reconciliation"}
        claim=replace_checkpoint(client,key,{
            "status":"attempt_claimed","approval_ref":approval,"session":slot.date().isoformat(),"plan_id":plan_id,
        },expected=None)
        if not claim:
            return {"status":"claim_unconfirmed"}
    except Exception:
        return {"status":"preflight_unverified"}
    try:
        send_at=datetime.now(timezone.utc) if use_live_transport else now
        if approved_morning_watch_window(send_at)!=slot:
            return {"status":"slot_closed_no_send"}
        result=sender(client,plan_id,now=send_at)
        status=result.get("status")
        counts={k:result.get(k,0) for k in ("accepted","failed","devices","unconfirmed")}
        if (status not in {"completed","partial_failure","skipped","failed","unconfirmed"}
                or any(type(v) is not int or v<0 for v in counts.values())
                or counts["accepted"]+counts["failed"]+counts["unconfirmed"]>counts["devices"]
                or (status=="completed" and not (counts["accepted"]>0 and counts["failed"]==counts["unconfirmed"]==0))
                or (counts["accepted"]>0 and status not in {"completed","partial_failure"})):
            return {"status":"delivery_unconfirmed_no_retry"}
        done=replace_checkpoint(client,key,{
            **claim["payload"],"status":"done","provider_status":status,"receipt_counts":counts,
        },expected=claim)
        return ({"status":status,**counts} if done
                else {"status":"receipt_checkpoint_unconfirmed_no_retry"})
    except Exception:
        return {"status":"delivery_unconfirmed_no_retry"}


def dispatch_approved_watch_notifications(client, *, now=None, android_sender=None, vip_sender=None):
    """Independently dispatch one VIP digest and each exact pending Android watch."""
    from concurrent.futures import ThreadPoolExecutor
    now=_utc_stamp(now or datetime.now(timezone.utc))
    if approved_morning_watch_window(now) is None:
        return {"status":"outside_approved_slot"}
    try:
        plans,approval=morning_watch_projection(CheckpointLedger(client),now)
    except Exception:
        return {"status":"preflight_unverified"}
    if not plans or not approval:
        return {"status":"no_approved_slot_plan"}
    with ThreadPoolExecutor(max_workers=1+len(plans),thread_name_prefix="manual-watch-notify") as executor:
        vip=executor.submit(vip_sender or dispatch_approved_watch_to_vip,client,now=now)
        pushes=[(p["id"],executor.submit(android_sender or dispatch_approved_watch_to_android,
                                        client,p["id"],now=now)) for p in plans]
        return {"status":"dispatch_checked","vip":vip.result(),
                "android":{plan_id:task.result() for plan_id,task in pushes}}
