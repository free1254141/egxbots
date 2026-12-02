"""
api/user_satisfaction.py
User Satisfaction, CSAT/Micro-NPS, Zero-Token Implicit Frustration Detection,
and Behavioral Churn/Friction Analytics (Layers 1, 2, 3) for EGX BOTS / ARTORO.
"""
from __future__ import annotations

import html
import json
import os
import re
import sys
import threading
import time
import urllib.request
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

ADMIN_TG_CHAT_ID = 5149631436
_FEEDBACK_CONTEXT_MAX = 500
_ALERT_DEDUP_SECONDS = 60.0

_CONTEXT_LOCK = threading.Lock()
_REPLY_CONTEXT_CACHE: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()

_ALERT_LOCK = threading.Lock()
_RECENT_ADMIN_ALERTS: Dict[Tuple[str, str], float] = {}

_PRO_NPS_PLANS = frozenset({"pro", "pro_6m", "pro_1y", "chat_only", "lifetime"})
_ADMIN_EMAILS = frozenset(
    {"weeessd57@gmail.com", "weeeessd57@gmail.com", "weeasd57@gmail.com", "weeeenew@gmail.com", "user@gmail.com"}
)

_FRUSTRATION_PATTERNS = re.compile(
    r"(?:"
    r"هو\s*انت\s*بتفيدني"
    r"|انت\s*بتفيدني\s*بحاج[ةه]"
    r"|مش\s*عاجبني"
    r"|انت\s*غلط"
    r"|انتا\s*غلط"
    r"|كلام\s*فاضي"
    r"|هبد"
    r"|راجع\s*قواعد\s*البيانات"
    r"|قواعد\s*البيانات.*غلط"
    r"|الارقام\s*غلط|الأرقام\s*غلط"
    r"|السعر\s*غلط|اسعارك\s*غلط|أسعارك\s*غلط"
    r"|بوت\s*فاشل|مساعد\s*فاشل"
    r"|مش\s*فاهم\s*حاج[ةه]"
    r"|يعم.*مش\s*سهم|ده\s*مش\s*سهم|دا\s*مش\s*سهم|مش\s*سهم\s*اصلا|مش\s*سهم\s*أصلا"
    r"|انت\s*فاهم\s*غلط|انتا\s*فاهم\s*غلط|مش\s*فاهم\s*قصدي|فهمتني\s*غلط"
    r"|بتألف|بتالف|بتخترع|كلامك\s*غلط|الرد\s*غلط"
    r"|غبي|خربان|مش\s*شغال|بايظ|زفت|ملوش\s*لازم[ةه]|مالهوش\s*لازم[ةه]"
    r"|useless|terrible|garbage|wrong\s+prices|broken\s+bot"
    r")",
    re.IGNORECASE,
)

_EMPTY_PF_RE = re.compile(r"محفظتك\s*فاضي[ةه]|صفر\s*مراكز", re.IGNORECASE)
_PHOTO_OR_PF_HIST_RE = re.compile(r"صورة\s*مرفقة|تحليل\s*محفظت|مراكزك|جدول\s*المراكز|portfolio", re.IGNORECASE)


def _is_pytest() -> bool:
    return bool("pytest" in sys.modules or os.getenv("PYTEST_CURRENT_TEST"))


def _get_sb():
    try:
        from api.stock_ai import _init_supabase, supabase
        if supabase is None:
            _init_supabase()
            import api.stock_ai as _sa
            return getattr(_sa, "supabase", None)
        return supabase
    except Exception:
        return None


def remember_reply_context(feedback_ref: str, ctx: Dict[str, Any]) -> None:
    """Store bounded reply context in memory so inline feedback button clicks map to exact turn data."""
    ref = str(feedback_ref or "").strip()
    if not ref:
        return
    clean_ctx = {
        "feedback_ref": ref,
        "user_id": ctx.get("user_id"),
        "telegram_user_id": ctx.get("telegram_user_id"),
        "user_name": str(ctx.get("user_name") or "").strip(),
        "session_id": str(ctx.get("session_id") or "").strip(),
        "channel": str(ctx.get("channel") or "telegram_private").strip(),
        "user_message": str(ctx.get("user_message") or "")[:400],
        "assistant_snippet": str(ctx.get("assistant_snippet") or "")[:600],
    }
    with _CONTEXT_LOCK:
        if ref in _REPLY_CONTEXT_CACHE:
            _REPLY_CONTEXT_CACHE.move_to_end(ref)
        _REPLY_CONTEXT_CACHE[ref] = clean_ctx
        while len(_REPLY_CONTEXT_CACHE) > _FEEDBACK_CONTEXT_MAX:
            _REPLY_CONTEXT_CACHE.popitem(last=False)


def get_reply_context(feedback_ref: str) -> Dict[str, Any]:
    ref = str(feedback_ref or "").strip()
    if not ref:
        return {}
    with _CONTEXT_LOCK:
        ctx = _REPLY_CONTEXT_CACHE.get(ref)
        return dict(ctx) if ctx else {}


def _resolve_admin_tg_chat_id() -> int:
    """Resolve the owner's Support Telegram chat ID, falling back to ADMIN_TG_CHAT_ID."""
    try:
        from api.support_chat import load_admin_chat_id
        loaded = load_admin_chat_id()
        if loaded:
            return int(loaded)
    except Exception:
        pass
    return ADMIN_TG_CHAT_ID


def _send_admin_telegram_message(html_text: str, reply_markup: Optional[Dict[str, Any]] = None) -> bool:
    """Send Telegram HTML alert to Support Admin chat via SUPPORT_BOT_TOKEN (never ARTORO_AI_BOT)."""
    if _is_pytest():
        return False
    token = (os.getenv("SUPPORT_BOT_TOKEN") or "").strip()
    if not token:
        return False
    target_chat_id = _resolve_admin_tg_chat_id()
    relay = (os.getenv("TELEGRAM_RELAY_URL") or "https://api.telegram.org").strip().rstrip("/")
    bases = [relay, "https://api.telegram.org"] if relay != "https://api.telegram.org" else ["https://api.telegram.org"]
    body: Dict[str, Any] = {
        "chat_id": target_chat_id,
        "text": html_text[:3900],
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_markup:
        body["reply_markup"] = reply_markup
    data_bytes = json.dumps(body).encode("utf-8")
    for base in bases:
        try:
            req = urllib.request.Request(
                f"{base}/bot{token}/sendMessage",
                data=data_bytes,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                parsed = json.loads(resp.read().decode("utf-8"))
                if parsed.get("ok"):
                    return True
        except Exception:
            continue
    return False


def _send_telegram_bot_message(chat_id: Any, html_text: str, reply_markup: Optional[Dict[str, Any]] = None) -> bool:
    """Send Telegram HTML message (with optional inline keyboard) to a user via ARTORO_AI_BOT."""
    if not chat_id:
        return False
    if _is_pytest():
        return False
    token = (os.getenv("ARTORO_AI_BOT") or "").strip()
    if not token:
        return False
    relay = (os.getenv("TELEGRAM_RELAY_URL") or "https://api.telegram.org").strip().rstrip("/")
    bases = [relay, "https://api.telegram.org"] if relay != "https://api.telegram.org" else ["https://api.telegram.org"]
    body: Dict[str, Any] = {
        "chat_id": int(chat_id),
        "text": html_text[:3900],
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_markup:
        body["reply_markup"] = reply_markup
    data_bytes = json.dumps(body).encode("utf-8")
    for base in bases:
        try:
            req = urllib.request.Request(
                f"{base}/bot{token}/sendMessage",
                data=data_bytes,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                parsed = json.loads(resp.read().decode("utf-8"))
                if parsed.get("ok"):
                    return True
        except Exception:
            continue
    return False


def _acquire_admin_alert_slot(user_key: str, alert_kind: str) -> bool:
    now = time.time()
    key = (str(user_key or "anon"), str(alert_kind or "alert"))
    with _ALERT_LOCK:
        stale = [k for k, ts in _RECENT_ADMIN_ALERTS.items() if now - ts > 600]
        for k in stale:
            _RECENT_ADMIN_ALERTS.pop(k, None)
        last = _RECENT_ADMIN_ALERTS.get(key)
        if last is not None and (now - last) < _ALERT_DEDUP_SECONDS:
            return False
        _RECENT_ADMIN_ALERTS[key] = now
        return True


def _resolve_user_email_safe(sb, user_id: Optional[str]) -> str:
    if not sb or not user_id:
        return ""
    try:
        admin_auth = getattr(sb, "auth", None)
        if admin_auth and hasattr(admin_auth, "admin"):
            u = admin_auth.admin.get_user_by_id(user_id)
            u_obj = getattr(u, "user", u)
            em = getattr(u_obj, "email", None) or (u_obj.get("email") if isinstance(u_obj, dict) else None)
            return str(em or "").strip()
    except Exception:
        pass
    return ""


def send_admin_satisfaction_alert(
    alert_kind: str,
    user_id: Optional[str] = None,
    telegram_user_id: Optional[int] = None,
    user_name: Optional[str] = None,
    user_message: Optional[str] = None,
    assistant_snippet: Optional[str] = None,
    reason: Optional[str] = None,
    rating: Optional[int] = None,
) -> bool:
    """Format and send an instant satisfaction/frustration alert to admin Telegram DM (deduped 60s)."""
    ukey = str(user_id or telegram_user_id or "unknown")
    if not _acquire_admin_alert_slot(ukey, alert_kind):
        return False

    sb = _get_sb()
    email = _resolve_user_email_safe(sb, user_id)
    kind_labels = {
        "dislike": "👎 تقييم سلبي في الشات",
        "dislike_reason": "👎 سبب التقييم السلبي",
        "low_nps": "⭐ تقييم Micro-NPS منخفض",
        "nps_comment": "💬 تعليق عميل بعد تقييم NPS منخفض",
        "implicit_frustration": "🚨 رصد إحباط / شكوى تلقائياً",
        "quota_error": "⚠️ تعذّر تحقق الرصيد (QUOTA_CHECK_FAILED)",
    }
    title = kind_labels.get(alert_kind, f"🔔 تنبيه رضا العملاء ({alert_kind})")
    lines = [f"<b>{html.escape(title)}</b>"]
    who_parts = []
    if user_name:
        who_parts.append(html.escape(str(user_name)))
    if email:
        who_parts.append(html.escape(email))
    if user_id:
        who_parts.append(f"ID: <code>{html.escape(str(user_id))}</code>")
    if telegram_user_id:
        who_parts.append(f"TG: <code>{telegram_user_id}</code>")
    if who_parts:
        lines.append("• <b>المستخدم:</b> " + " | ".join(who_parts))
    if rating is not None:
        lines.append(f"• <b>التقييم:</b> <code>{rating}</code>")
    if reason:
        lines.append(f"• <b>السبب:</b> {html.escape(str(reason)[:240])}")
    if user_message:
        lines.append(f"• <b>رسالة العميل:</b> {html.escape(str(user_message)[:350])}")
    if assistant_snippet:
        lines.append(f"• <b>ملخص رد البوت:</b> {html.escape(str(assistant_snippet)[:350])}")

    return _send_admin_telegram_message("\n".join(lines))


def _resolve_user_id_from_telegram(sb, telegram_user_id: Optional[int]) -> Optional[str]:
    """Auto-resolve platform user_id from telegram_user_id via profiles or telegram_vip_chat_state."""
    if not sb or telegram_user_id is None:
        return None
    tg_str = str(telegram_user_id).strip()
    if not tg_str:
        return None
    try:
        p_res = sb.table("profiles").select("id").eq("telegram_chat_id", tg_str).limit(1).execute()
        if getattr(p_res, "data", None) and p_res.data[0].get("id"):
            return str(p_res.data[0]["id"])
    except Exception:
        pass
    try:
        st_res = sb.table("telegram_vip_chat_state").select("linked_user_id").eq("telegram_user_id", int(telegram_user_id)).limit(1).execute()
        if getattr(st_res, "data", None) and st_res.data[0].get("linked_user_id"):
            return str(st_res.data[0]["linked_user_id"])
    except Exception:
        pass
    return None


def _insert_feedback_row(row: Dict[str, Any]) -> Optional[str]:
    sb = _get_sb()
    if not sb:
        return None
    try:
        clean = {k: v for k, v in row.items() if v is not None}
        res = sb.table("chat_feedback").insert(clean).execute()
        if getattr(res, "data", None):
            return str(res.data[0].get("id") or "")
    except Exception:
        pass
    return None


def record_chat_feedback(
    feedback_type: str,
    rating: Optional[int] = None,
    reason: Optional[str] = None,
    comment: Optional[str] = None,
    user_id: Optional[str] = None,
    telegram_user_id: Optional[int] = None,
    user_name: Optional[str] = None,
    session_id: Optional[str] = None,
    feedback_ref: Optional[str] = None,
    channel: Optional[str] = None,
    user_message: Optional[str] = None,
    assistant_snippet: Optional[str] = None,
) -> Optional[str]:
    """Persist explicit/implicit feedback row to public.chat_feedback (deduped) and alert admin on negative signals."""
    ctx = get_reply_context(feedback_ref) if feedback_ref else {}
    eff_uid = user_id or ctx.get("user_id")
    eff_tg = telegram_user_id if telegram_user_id is not None else ctx.get("telegram_user_id")
    eff_name = user_name or ctx.get("user_name")
    eff_sess = session_id or ctx.get("session_id")
    eff_ch = channel or ctx.get("channel") or "telegram_private"
    eff_umsg = user_message or ctx.get("user_message")
    eff_asst = assistant_snippet or ctx.get("assistant_snippet")

    sb = _get_sb()
    if not eff_uid and eff_tg is not None and sb:
        eff_uid = _resolve_user_id_from_telegram(sb, eff_tg)

    row_id: Optional[str] = None
    # Deduplicate/upsert:
    # 1) Same feedback_ref for explicit rating ("csat" or "nps") updates existing row instead of duplicating.
    # 2) Standalone Telegram "nps" (no feedback_ref) dedupes per user/tg within 24h so double-taps update cleanly.
    if sb and feedback_type in {"csat", "nps"}:
        try:
            existing_id: Optional[str] = None
            if feedback_ref:
                q = (
                    sb.table("chat_feedback")
                    .select("id")
                    .eq("feedback_ref", feedback_ref)
                    .eq("feedback_type", feedback_type)
                    .order("created_at", desc=True)
                    .limit(1)
                    .execute()
                )
                if getattr(q, "data", None):
                    existing_id = str(q.data[0]["id"])
            elif feedback_type == "nps" and (eff_uid or eff_tg is not None):
                cutoff_24h = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
                q_nps = sb.table("chat_feedback").select("id").eq("feedback_type", "nps").gte("created_at", cutoff_24h)
                if eff_tg is not None:
                    q_nps = q_nps.eq("telegram_user_id", int(eff_tg))
                else:
                    q_nps = q_nps.eq("user_id", str(eff_uid))
                res_nps = q_nps.order("created_at", desc=True).limit(1).execute()
                if getattr(res_nps, "data", None):
                    existing_id = str(res_nps.data[0]["id"])

            if existing_id:
                patch: Dict[str, Any] = {}
                if rating is not None:
                    patch["rating"] = rating
                if reason:
                    patch["reason"] = reason[:200]
                if comment:
                    patch["comment"] = comment[:1000]
                if eff_uid:
                    patch["user_id"] = eff_uid
                if patch:
                    sb.table("chat_feedback").update(patch).eq("id", existing_id).execute()
                row_id = existing_id
        except Exception:
            row_id = None

    if not row_id:
        row_id = _insert_feedback_row({
            "feedback_type": feedback_type,
            "rating": rating,
            "reason": reason[:200] if reason else None,
            "comment": comment[:1000] if comment else None,
            "user_id": eff_uid,
            "telegram_user_id": eff_tg,
            "session_id": eff_sess,
            "feedback_ref": feedback_ref,
            "channel": eff_ch,
            "user_message": str(eff_umsg)[:500] if eff_umsg else None,
            "assistant_snippet": str(eff_asst)[:700] if eff_asst else None,
        })

    if feedback_type == "csat" and rating == -1:
        send_admin_satisfaction_alert(
            "dislike",
            user_id=eff_uid,
            telegram_user_id=eff_tg,
            user_name=eff_name,
            user_message=eff_umsg,
            assistant_snippet=eff_asst,
            rating=rating,
        )
    elif feedback_type == "nps" and rating is not None and int(rating) <= 3:
        alert_reason = reason or (f"ملاحظة: {comment[:180]}" if comment else f"Micro-NPS {rating}/5")
        send_admin_satisfaction_alert(
            "low_nps",
            user_id=eff_uid,
            telegram_user_id=eff_tg,
            user_name=eff_name,
            user_message=eff_umsg or comment,
            assistant_snippet=eff_asst,
            reason=alert_reason,
            rating=rating,
        )
    return row_id


def update_feedback_reason(
    feedback_ref: str,
    reason: str,
    user_id: Optional[str] = None,
    telegram_user_id: Optional[int] = None,
    user_name: Optional[str] = None,
) -> bool:
    """Attach selected negative reason to existing chat_feedback row (or insert fallback) & alert admin."""
    ctx = get_reply_context(feedback_ref)
    eff_uid = user_id or ctx.get("user_id")
    eff_tg = telegram_user_id if telegram_user_id is not None else ctx.get("telegram_user_id")
    eff_name = user_name or ctx.get("user_name")
    updated = False
    sb = _get_sb()
    if not eff_uid and eff_tg is not None and sb:
        eff_uid = _resolve_user_id_from_telegram(sb, eff_tg)
    if sb and feedback_ref:
        try:
            q = (
                sb.table("chat_feedback")
                .select("id")
                .eq("feedback_ref", feedback_ref)
                .eq("feedback_type", "csat")
                .order("created_at", desc=True)
                .limit(1)
                .execute()
            )
            if getattr(q, "data", None):
                target_id = q.data[0]["id"]
                sb.table("chat_feedback").update({"reason": str(reason)[:200]}).eq("id", target_id).execute()
                updated = True
        except Exception:
            pass
    if not updated:
        _insert_feedback_row({
            "feedback_type": "csat",
            "rating": -1,
            "reason": str(reason)[:200],
            "user_id": eff_uid,
            "telegram_user_id": eff_tg,
            "session_id": ctx.get("session_id"),
            "feedback_ref": feedback_ref,
            "channel": ctx.get("channel") or "telegram_private",
            "user_message": ctx.get("user_message"),
            "assistant_snippet": ctx.get("assistant_snippet"),
        })
        updated = True

    send_admin_satisfaction_alert(
        "dislike_reason",
        user_id=eff_uid,
        telegram_user_id=eff_tg,
        user_name=eff_name,
        user_message=ctx.get("user_message"),
        assistant_snippet=ctx.get("assistant_snippet"),
        reason=reason,
    )
    return updated


def record_nps_comment(
    comment_text: str,
    nps_score: Optional[int] = None,
    user_id: Optional[str] = None,
    telegram_user_id: Optional[int] = None,
    user_name: Optional[str] = None,
) -> bool:
    """Save follow-up text explanation for low Micro-NPS score and notify admin immediately."""
    clean_comment = str(comment_text or "").strip()[:1000]
    if not clean_comment:
        return False
    sb = _get_sb()
    if not user_id and telegram_user_id is not None and sb:
        user_id = _resolve_user_id_from_telegram(sb, telegram_user_id)
    updated = False
    if sb and telegram_user_id is not None:
        try:
            q = (
                sb.table("chat_feedback")
                .select("id,user_id,rating")
                .eq("telegram_user_id", int(telegram_user_id))
                .eq("feedback_type", "nps")
                .order("created_at", desc=True)
                .limit(1)
                .execute()
            )
            if getattr(q, "data", None):
                row = q.data[0]
                user_id = user_id or row.get("user_id")
                if nps_score is None:
                    nps_score = row.get("rating")
                sb.table("chat_feedback").update({"comment": clean_comment}).eq("id", row["id"]).execute()
                updated = True
        except Exception:
            pass
    if not updated:
        _insert_feedback_row({
            "feedback_type": "nps",
            "rating": nps_score,
            "comment": clean_comment,
            "user_id": user_id,
            "telegram_user_id": telegram_user_id,
            "channel": "telegram_private",
        })
    send_admin_satisfaction_alert(
        "nps_comment",
        user_id=user_id,
        telegram_user_id=telegram_user_id,
        user_name=user_name,
        rating=nps_score,
        user_message=clean_comment,
        reason="ملاحظة العميل بعد تقييم Micro-NPS",
    )
    return True


def detect_implicit_frustration(
    user_message: str,
    assistant_reply: str = "",
    history: Optional[List[Dict[str, Any]]] = None,
) -> Optional[str]:
    """Zero-token deterministic frustration / dead-end detector. Returns reason key or None."""
    u_txt = str(user_message or "").strip()
    a_txt = str(assistant_reply or "").strip()
    if u_txt and _FRUSTRATION_PATTERNS.search(u_txt):
        return "user_frustration_or_dispute"
    if a_txt and _EMPTY_PF_RE.search(a_txt) and history:
        for h in history[-8:]:
            c = str((h or {}).get("content") or "")
            if c and _PHOTO_OR_PF_HIST_RE.search(c):
                return "empty_portfolio_dead_end_after_screenshot"
    return None


def detect_and_alert_implicit_frustration(
    user_message: str,
    assistant_reply: str = "",
    history: Optional[List[Dict[str, Any]]] = None,
    user_id: Optional[str] = None,
    telegram_user_id: Optional[int] = None,
    user_name: Optional[str] = None,
    session_id: Optional[str] = None,
    channel: str = "telegram_private",
) -> Optional[str]:
    """Detect implicit frustration/dead-end, log to chat_feedback, and notify admin immediately."""
    reason = detect_implicit_frustration(user_message, assistant_reply, history)
    if not reason:
        return None
    record_chat_feedback(
        feedback_type="implicit_frustration",
        rating=-1,
        reason=reason,
        user_id=user_id,
        telegram_user_id=telegram_user_id,
        user_name=user_name,
        session_id=session_id,
        channel=channel,
        user_message=user_message,
        assistant_snippet=assistant_reply,
    )
    send_admin_satisfaction_alert(
        "implicit_frustration",
        user_id=user_id,
        telegram_user_id=telegram_user_id,
        user_name=user_name,
        user_message=user_message,
        assistant_snippet=assistant_reply,
        reason=reason,
    )
    return reason


def record_quota_failure_alert(
    user_id: Optional[str] = None,
    telegram_user_id: Optional[int] = None,
    user_name: Optional[str] = None,
    user_message: Optional[str] = None,
    channel: str = "telegram_private",
) -> None:
    """Log QUOTA_CHECK_FAILED friction and alert admin."""
    record_chat_feedback(
        feedback_type="quota_error",
        rating=-1,
        reason="QUOTA_CHECK_FAILED",
        user_id=user_id,
        telegram_user_id=telegram_user_id,
        user_name=user_name,
        channel=channel,
        user_message=user_message,
    )
    send_admin_satisfaction_alert(
        "quota_error",
        user_id=user_id,
        telegram_user_id=telegram_user_id,
        user_name=user_name,
        user_message=user_message,
        reason="QUOTA_CHECK_FAILED",
    )


def build_nps_keyboard() -> Dict[str, Any]:
    return {
        "inline_keyboard": [
            [
                {"text": "⭐ 1", "callback_data": "vip_nps:1"},
                {"text": "⭐ 2", "callback_data": "vip_nps:2"},
                {"text": "⭐ 3", "callback_data": "vip_nps:3"},
                {"text": "⭐ 4", "callback_data": "vip_nps:4"},
                {"text": "⭐ 5", "callback_data": "vip_nps:5"},
            ]
        ]
    }


def process_pro_micro_nps(max_per_run: int = 15) -> int:
    """
    Layer 2: Send 1-line Telegram Micro-NPS check-in to active PRO subscribers (>=7d tenure or <=5d to expiry)
    once per 30 days.
    """
    sb = _get_sb()
    if not sb:
        return 0
    try:
        from api.marketing_lifecycle import (
            get_user_email,
            has_recent_message,
            is_user_unsubscribed,
            record_marketing_message,
        )
    except Exception:
        return 0

    now = datetime.now(timezone.utc)
    cutoff_created = now - timedelta(days=7)
    cutoff_expiry = now + timedelta(days=5)
    sent_count = 0

    try:
        sub_res = (
            sb.table("subscriptions")
            .select("user_id,plan_id,status,created_at,current_period_end")
            .eq("status", "active")
            .in_("plan_id", sorted(_PRO_NPS_PLANS))
            .order("created_at", desc=False)
            .limit(150)
            .execute()
        )
        subs = sub_res.data or []
    except Exception:
        return 0

    admin_chat_id_str = str(_resolve_admin_tg_chat_id())
    cutoff_7d_iso = (now - timedelta(days=7)).isoformat()
    recent_neg_uids: set[str] = set()
    recent_neg_tgs: set[int] = set()
    recent_support_uids: set[str] = set()
    try:
        fb_neg = (
            sb.table("chat_feedback")
            .select("user_id,telegram_user_id,feedback_type,rating")
            .gte("created_at", cutoff_7d_iso)
            .limit(500)
            .execute()
            .data
            or []
        )
        for row in fb_neg:
            rt = row.get("rating")
            ft = str(row.get("feedback_type") or "")
            is_neg = ft == "implicit_frustration" or (rt is not None and int(rt) <= 3)
            if is_neg:
                if row.get("user_id"):
                    recent_neg_uids.add(str(row["user_id"]))
                if row.get("telegram_user_id") is not None:
                    recent_neg_tgs.add(int(row["telegram_user_id"]))
    except Exception:
        pass
    try:
        sup_rows = (
            sb.table("support_messages")
            .select("user_id")
            .gte("created_at", cutoff_7d_iso)
            .limit(500)
            .execute()
            .data
            or []
        )
        for row in sup_rows:
            if row.get("user_id"):
                recent_support_uids.add(str(row["user_id"]))
    except Exception:
        pass

    seen_uids = set()
    for sub in subs:
        if sent_count >= max_per_run:
            break
        uid = sub.get("user_id")
        if not uid or uid in seen_uids:
            continue
        seen_uids.add(uid)
        if str(uid) in recent_neg_uids or str(uid) in recent_support_uids:
            continue

        created_raw = str(sub.get("created_at") or "").replace("Z", "+00:00")
        end_raw = str(sub.get("current_period_end") or "").replace("Z", "+00:00")
        eligible = False
        try:
            if created_raw and datetime.fromisoformat(created_raw) <= cutoff_created:
                eligible = True
        except Exception:
            pass
        try:
            if end_raw and now < datetime.fromisoformat(end_raw) <= cutoff_expiry:
                eligible = True
        except Exception:
            pass
        if not eligible:
            continue

        if has_recent_message(uid, "pro_micro_nps", cooldown_days=30):
            continue
        email = get_user_email(uid)
        if (email or "").strip().lower() in _ADMIN_EMAILS:
            continue
        if is_user_unsubscribed(uid, email):
            continue

        tg_chat_id = None
        display_name = ""
        try:
            p_res = sb.table("profiles").select("telegram_chat_id,display_name,username").eq("id", uid).limit(1).execute()
            if p_res.data:
                tg_chat_id = p_res.data[0].get("telegram_chat_id")
                display_name = p_res.data[0].get("display_name") or p_res.data[0].get("username") or ""
        except Exception:
            pass
        if not tg_chat_id:
            try:
                st_res = sb.table("telegram_vip_chat_state").select("telegram_user_id").eq("linked_user_id", uid).limit(1).execute()
                if st_res.data:
                    tg_chat_id = st_res.data[0].get("telegram_user_id")
            except Exception:
                pass
        if not tg_chat_id or str(tg_chat_id).strip() == admin_chat_id_str:
            continue
        try:
            if int(tg_chat_id) in recent_neg_tgs:
                continue
        except Exception:
            pass

        name_part = f" يا {html.escape(display_name)}" if display_name else ""
        msg_html = (
            f"📊 <b>سؤال سريع{name_part}:</b>\n"
            "ما تقييمك لتجربتك مع <b>ARTORO</b> والمنصة حتى الآن؟ (اختر من 1 إلى 5)"
        )
        if _send_telegram_bot_message(tg_chat_id, msg_html, reply_markup=build_nps_keyboard()):
            record_marketing_message(
                user_id=uid,
                email=email or f"tg_{tg_chat_id}",
                message_type="pro_micro_nps",
                channel="telegram",
                metadata={"telegram_chat_id": str(tg_chat_id), "plan_id": sub.get("plan_id")},
            )
            sent_count += 1

    return sent_count


def _parse_iso_dt(raw: Any) -> Optional[datetime]:
    s = str(raw or "").strip().replace("Z", "+00:00")
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def generate_user_satisfaction_report(days: int = 7) -> Dict[str, Any]:
    """
    Layer 3: Compute behavioral retention, PRO feature activation, At-Risk PRO watchlist,
    explicit CSAT/NPS, implicit frustration, and repeat-friction metrics directly from DB tables.
    """
    sb = _get_sb()
    if not sb:
        raise RuntimeError("Supabase client unavailable")

    now = datetime.now(timezone.utc)
    since_dt = now - timedelta(days=max(1, int(days or 7)))
    since_iso = since_dt.isoformat()
    in_7d = now + timedelta(days=7)

    # 1. Subscriptions snapshot
    subs = sb.table("subscriptions").select("user_id,plan_id,status,created_at,current_period_end,provider").limit(500).execute().data or []
    active_pro_subs: Dict[str, Dict[str, Any]] = {}
    expired_pro_uids = set()
    expiring_7d_subs: Dict[str, Dict[str, Any]] = {}
    for s in subs:
        uid = s.get("user_id")
        plan = str(s.get("plan_id") or "").lower()
        if not uid or plan not in _PRO_NPS_PLANS:
            continue
        end_dt = _parse_iso_dt(s.get("current_period_end"))
        if s.get("status") == "active" and (end_dt is None or end_dt > now):
            active_pro_subs[uid] = s
            if end_dt is not None and end_dt <= in_7d:
                expiring_7d_subs[uid] = s
        else:
            expired_pro_uids.add(uid)

    # 2. Repeat/renewed paid orders
    orders = (
        sb.table("local_payment_orders")
        .select("user_id,plan_id,status,amount_egp,created_at")
        .eq("status", "approved")
        .order("created_at", desc=True)
        .limit(500)
        .execute()
        .data
        or []
    )
    paid_order_counts: Dict[str, int] = {}
    for o in orders:
        uid = o.get("user_id")
        if uid:
            paid_order_counts[uid] = paid_order_counts.get(uid, 0) + 1
    renewed_users = sum(1 for c in paid_order_counts.values() if c >= 2)
    ever_paid_or_pro = len(set(active_pro_subs.keys()) | expired_pro_uids | set(paid_order_counts.keys()))
    renewal_rate_pct = round(100.0 * renewed_users / ever_paid_or_pro, 1) if ever_paid_or_pro else 0.0

    # 3. Feature adoption for active PRO users
    active_uids = sorted(active_pro_subs.keys())
    pf_uids = set()
    auto_uids = set()
    tg_linked_uids = set()
    profiles_map: Dict[str, Dict[str, Any]] = {}
    if active_uids:
        pos_rows = sb.table("positions").select("user_id").eq("status", "open").in_("user_id", active_uids).limit(1000).execute().data or []
        pf_uids = {r["user_id"] for r in pos_rows if r.get("user_id")}
        auto_rows = sb.table("scheduled_chat_automations").select("user_id").eq("is_active", True).in_("user_id", active_uids).limit(500).execute().data or []
        auto_uids = {r["user_id"] for r in auto_rows if r.get("user_id")}
        prof_rows = sb.table("profiles").select("id,display_name,username,telegram_chat_id").in_("id", active_uids).limit(500).execute().data or []
        for p in prof_rows:
            profiles_map[p["id"]] = p
            if p.get("telegram_chat_id"):
                tg_linked_uids.add(p["id"])

    n_active = len(active_uids)
    # 4. Recent chat messages & friction analysis (bounded 1000 rows)
    chat_rows = (
        sb.table("ai_chat_messages")
        .select("user_id,session_id,role,content,created_at,metadata")
        .gte("created_at", since_iso)
        .order("created_at", desc=False)
        .limit(1000)
        .execute()
        .data
        or []
    )
    user_msgs = [r for r in chat_rows if r.get("role") == "user"]
    asst_msgs = [r for r in chat_rows if r.get("role") == "assistant"]
    distinct_chat_users = {r.get("user_id") for r in chat_rows if r.get("user_id")}

    guard_warning_replies = 0
    for m in asst_msgs:
        gw = (m.get("metadata") or {}).get("guard_warnings") or []
        if gw:
            guard_warning_replies += 1

    # Detect repeat-message friction (identical user text within 120s) + implicit frustration
    repeat_friction_count = 0
    last_msg_by_user: Dict[str, Tuple[str, datetime]] = {}
    implicit_hits: List[Dict[str, Any]] = []

    # Build quick prev-assistant lookup per session
    last_asst_by_sess: Dict[str, str] = {}
    hist_by_sess: Dict[str, List[Dict[str, Any]]] = {}
    for m in chat_rows:
        sid = str(m.get("session_id") or "")
        role = m.get("role")
        txt = str(m.get("content") or "")
        uid = m.get("user_id")
        ts_dt = _parse_iso_dt(m.get("created_at"))
        if role == "user":
            norm_u = " ".join(txt.lower().split())
            if uid and norm_u and not norm_u.startswith("[استشارة مجدولة") and ts_dt is not None:
                prev = last_msg_by_user.get(uid)
                if prev and prev[0] == norm_u and 0 <= (ts_dt - prev[1]).total_seconds() <= 120:
                    repeat_friction_count += 1
                last_msg_by_user[uid] = (norm_u, ts_dt)
            reason = detect_implicit_frustration(txt, "", hist_by_sess.get(sid))
            if reason:
                implicit_hits.append({
                    "user_id": uid,
                    "created_at": m.get("created_at"),
                    "reason": reason,
                    "snippet": txt[:140],
                })
        elif role == "assistant":
            last_asst_by_sess[sid] = txt
            if "محفظتك فاضية" in txt or "صفر مراكز" in txt:
                # check prior turns in session for screenshot analysis
                reason = detect_implicit_frustration("", txt, hist_by_sess.get(sid))
                if reason:
                    implicit_hits.append({
                        "user_id": uid,
                        "created_at": m.get("created_at"),
                        "reason": reason,
                        "snippet": txt[:140],
                    })
        hist_by_sess.setdefault(sid, []).append({"role": role, "content": txt[:300]})

    # 5. Explicit & implicit rows from chat_feedback
    fb_rows: List[Dict[str, Any]] = []
    try:
        fb_rows = (
            sb.table("chat_feedback")
            .select("feedback_type,rating,reason,comment,user_id,telegram_user_id,channel,user_message,created_at")
            .gte("created_at", since_iso)
            .order("created_at", desc=True)
            .limit(500)
            .execute()
            .data
            or []
        )
    except Exception:
        fb_rows = []

    csat_up = sum(1 for f in fb_rows if f.get("feedback_type") == "csat" and f.get("rating") == 1)
    csat_dn = sum(1 for f in fb_rows if f.get("feedback_type") == "csat" and f.get("rating") == -1)
    nps_scores = [int(f["rating"]) for f in fb_rows if f.get("feedback_type") == "nps" and f.get("rating") is not None]
    quota_err_count = sum(1 for f in fb_rows if f.get("feedback_type") == "quota_error")

    # Resolve emails for hits & at-risk users
    at_risk_uids = sorted(
        set(expiring_7d_subs.keys()) | {h["user_id"] for h in implicit_hits if h.get("user_id")}
    )
    email_cache: Dict[str, str] = {}
    for uid in at_risk_uids[:30]:
        email_cache[uid] = _resolve_user_email_safe(sb, uid)

    frustrated_uids = {h["user_id"] for h in implicit_hits if h.get("user_id")} | {
        f["user_id"] for f in fb_rows if f.get("user_id") and (f.get("rating") == -1 or (f.get("feedback_type") == "nps" and (f.get("rating") or 5) <= 3))
    }

    at_risk_pro: List[Dict[str, Any]] = []
    for uid in sorted(set(expiring_7d_subs.keys()) | (frustrated_uids & set(active_pro_subs.keys()))):
        s = active_pro_subs.get(uid) or {}
        has_pf = uid in pf_uids
        has_auto = uid in auto_uids
        is_expiring = uid in expiring_7d_subs
        is_frustrated = uid in frustrated_uids
        if not is_frustrated and not (is_expiring and (not has_pf or not has_auto)):
            continue
        reasons = []
        if is_expiring:
            reasons.append("expiring_<=7d")
        if not has_pf:
            reasons.append("empty_portfolio")
        if not has_auto:
            reasons.append("no_automation")
        if is_frustrated:
            reasons.append("recent_frustration_or_negative_feedback")
        p = profiles_map.get(uid) or {}
        at_risk_pro.append({
            "user_id": uid,
            "email": email_cache.get(uid) or _resolve_user_email_safe(sb, uid),
            "name": p.get("display_name") or p.get("username") or "",
            "expires_at": s.get("current_period_end"),
            "has_portfolio": has_pf,
            "has_automation": has_auto,
            "has_telegram": uid in tg_linked_uids,
            "reasons": reasons,
        })

    for h in implicit_hits:
        u = h.get("user_id")
        if u and not h.get("email"):
            h["email"] = email_cache.get(u, "")

    n_asst = len(asst_msgs)
    friction_total = csat_dn + len(implicit_hits) + repeat_friction_count + quota_err_count
    friction_rate_pct = round(100.0 * friction_total / n_asst, 2) if n_asst else 0.0

    return {
        "window_days": days,
        "generated_at": now.isoformat(),
        "subscriptions": {
            "active_pro_count": n_active,
            "expired_pro_count": len(expired_pro_uids),
            "expiring_within_7d_count": len(expiring_7d_subs),
            "repeat_renewed_users": renewed_users,
            "ever_paid_or_pro_users": ever_paid_or_pro,
            "renewal_rate_pct": renewal_rate_pct,
        },
        "feature_activation_pro": {
            "with_open_portfolio_count": len(pf_uids),
            "with_open_portfolio_pct": round(100.0 * len(pf_uids) / n_active, 1) if n_active else 0.0,
            "with_active_automation_count": len(auto_uids),
            "with_active_automation_pct": round(100.0 * len(auto_uids) / n_active, 1) if n_active else 0.0,
            "with_telegram_linked_count": len(tg_linked_uids),
            "with_telegram_linked_pct": round(100.0 * len(tg_linked_uids) / n_active, 1) if n_active else 0.0,
        },
        "chat_satisfaction": {
            "assistant_replies": n_asst,
            "user_messages": len(user_msgs),
            "distinct_chat_users": len(distinct_chat_users),
            "csat_up": csat_up,
            "csat_down": csat_dn,
            "csat_pct": round(100.0 * csat_up / (csat_up + csat_dn), 1) if (csat_up + csat_dn) else None,
            "nps_responses": len(nps_scores),
            "nps_avg": round(sum(nps_scores) / len(nps_scores), 2) if nps_scores else None,
            "implicit_frustration_count": len(implicit_hits),
            "implicit_frustration_hits": implicit_hits,
            "repeat_message_friction_count": repeat_friction_count,
            "quota_error_alerts_count": quota_err_count,
            "guard_warning_replies": guard_warning_replies,
            "friction_rate_pct": friction_rate_pct,
        },
        "at_risk_pro_users": at_risk_pro,
    }
