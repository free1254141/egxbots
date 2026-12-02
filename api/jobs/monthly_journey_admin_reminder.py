"""
monthly_journey_admin_reminder.py — End-of-month admin Telegram reminder.

Runs inside daily operations (daily_bot_run close phase & daily_job_scheduler)
and notifies the owner via Support Telegram (@SharksZone_support_bot) once at the
close of the last calendar day of each Cairo month (hour >= 15) so the owner can
review user chat recommendation win-rate tables before approving any monthly
journey recap dispatch. Nothing is ever sent to users automatically from this job.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

try:
    from zoneinfo import ZoneInfo

    CAIRO_TZ = ZoneInfo("Africa/Cairo")
except Exception:  # pragma: no cover - fallback when tzdata is unavailable
    CAIRO_TZ = timezone(timedelta(hours=2))

try:
    from api.perf_utils import ALL_PAID_PLAN_IDS
except Exception:  # pragma: no cover - standalone fallback
    ALL_PAID_PLAN_IDS = frozenset(
        {"pro", "pro_6m", "pro_1y", "lifetime", "pro_lifetime", "chat_only", "vip_only"}
    )


def _now_cairo() -> datetime:
    """Return the current localized datetime in Africa/Cairo."""
    return datetime.now(CAIRO_TZ)


def _localize_cairo(dt: datetime) -> datetime:
    """Ensure ``dt`` is timezone-aware in Africa/Cairo."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=CAIRO_TZ)
    return dt.astimezone(CAIRO_TZ)


def _is_last_day_of_month(dt: datetime) -> bool:
    """Return True when ``dt`` falls on the final calendar day of its month."""
    return (dt.date() + timedelta(days=1)).month != dt.date().month


def _get_supabase():
    """Initialize and return the shared Supabase client."""
    import api.stock_ai as sa

    if getattr(sa, "supabase", None) is None:
        sa._init_supabase()
    return getattr(sa, "supabase", None)


def _fetch_summary_counts(sb: Any, now_cairo: datetime) -> Dict[str, Optional[int]]:
    """Fetch bounded active paid Pro and 14-day expired trial counts."""
    counts: Dict[str, Optional[int]] = {
        "active_pro_count": None,
        "expired_trial_14d_count": None,
    }
    now_utc = now_cairo.astimezone(timezone.utc)
    now_utc_iso = now_utc.isoformat()
    minus_14d_iso = (now_utc - timedelta(days=14)).isoformat()

    try:
        pro_res = (
            sb.table("subscriptions")
            .select("user_id", count="exact")
            .eq("status", "active")
            .in_("plan_id", list(ALL_PAID_PLAN_IDS))
            .gt("current_period_end", now_utc_iso)
            .limit(1)
            .execute()
        )
        counts["active_pro_count"] = int(pro_res.count) if getattr(pro_res, "count", None) is not None else len(pro_res.data or [])
    except Exception as exc:
        print(f"[MONTHLY_JOURNEY_REMINDER] Active Pro count check failed: {exc}")

    try:
        trial_res = (
            sb.table("subscriptions")
            .select("user_id", count="exact")
            .eq("plan_id", "trial")
            .gte("current_period_end", minus_14d_iso)
            .lte("current_period_end", now_utc_iso)
            .limit(1)
            .execute()
        )
        counts["expired_trial_14d_count"] = (
            int(trial_res.count) if getattr(trial_res, "count", None) is not None else len(trial_res.data or [])
        )
    except Exception as exc:
        print(f"[MONTHLY_JOURNEY_REMINDER] Expired trial count check failed: {exc}")

    return counts


def _already_reminded(sb: Any, campaign_key: str) -> bool:
    """Return True if this month's admin reminder was already recorded."""
    res = (
        sb.table("marketing_message_log")
        .select("id, sent_at")
        .eq("message_type", campaign_key)
        .eq("channel", "support_telegram")
        .limit(1)
        .execute()
    )
    return bool(getattr(res, "data", None))


def _build_reminder_html(now_cairo: datetime, counts: Dict[str, Optional[int]]) -> str:
    """Compose the Arabic Support Telegram review prompt for the month close."""
    month_label = f"{now_cairo.year}-{now_cairo.month:02d}"
    pro_text = str(counts["active_pro_count"]) if counts.get("active_pro_count") is not None else "غير متاح"
    trial_text = (
        str(counts["expired_trial_14d_count"])
        if counts.get("expired_trial_14d_count") is not None
        else "غير متاح"
    )
    return (
        f"📅 <b>تذكير نهاية الشهر ({month_label}) — مراجعة رحلات أداء الشات</b>\n\n"
        f"النهارده آخر يوم في الشهر (<code>{now_cairo.date().isoformat()}</code>) وبعد إغلاق الجلسة.\n"
        f"• <b>مشتركو Pro النشطون حالياً:</b> {pro_text}\n"
        f"• <b>منتهيو التجربة المجانية (آخر 14 يوماً):</b> {trial_text}\n\n"
        "🔍 <b>الخطوة المقترحة الآن:</b> اطلب استخراج ومراجعة جدول نسب ربح توصيات الشات "
        "لكل مشترك ومستخدم تجريبي خلال الشهر لمراجعة النتائج والأرقام بنفسك أولاً قبل الموافقة على أي إرسال.\n"
        "<i>ملاحظة: لا يتم إرسال أي رسائل أو إيميلات للمستخدمين تلقائياً من هذا التذكير إلا بعد مراجعتك وموافقتك الصريحة.</i>"
    )


def run_monthly_journey_admin_reminder(
    now_cairo: Optional[datetime] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """Send an idempotent end-of-month reminder to Support Telegram for admin review."""
    localized_now = _localize_cairo(now_cairo) if now_cairo is not None else _now_cairo()

    if not force:
        if not _is_last_day_of_month(localized_now):
            return {
                "status": "skipped",
                "reason": "not_month_end",
                "date": localized_now.date().isoformat(),
            }
        if localized_now.hour < 15:
            return {
                "status": "skipped",
                "reason": "before_close_hour",
                "hour": localized_now.hour,
            }

    sb = _get_supabase()
    if sb is None:
        return {"status": "failed", "reason": "supabase_unavailable"}

    campaign_key = f"admin_monthly_journey_reminder_{localized_now.year}_{localized_now.month:02d}"
    if _already_reminded(sb, campaign_key):
        return {"status": "skipped", "reason": "already_sent", "campaign": campaign_key}

    from api.support_chat import load_admin_chat_id, send_telegram_message

    admin_chat_id = load_admin_chat_id()
    if not admin_chat_id:
        return {"status": "failed", "reason": "missing_admin_chat_id", "campaign": campaign_key}

    counts = _fetch_summary_counts(sb, localized_now)
    html_text = _build_reminder_html(localized_now, counts)
    sent = send_telegram_message(admin_chat_id, html_text)
    if not sent:
        return {
            "status": "failed",
            "reason": "telegram_send_failed",
            "campaign": campaign_key,
            "admin_chat_id": admin_chat_id,
        }

    sb.table("marketing_message_log").insert(
        {
            "user_id": None,
            "email": "admin@egxbots.com",
            "message_type": campaign_key,
            "channel": "support_telegram",
            "status": "sent",
            "metadata": {
                "month": f"{localized_now.year}-{localized_now.month:02d}",
                "admin_chat_id": admin_chat_id,
                "active_pro_count": counts.get("active_pro_count"),
                "expired_trial_14d_count": counts.get("expired_trial_14d_count"),
            },
        }
    ).execute()

    return {
        "status": "sent",
        "campaign": campaign_key,
        "admin_chat_id": admin_chat_id,
        "active_pro_count": counts.get("active_pro_count"),
        "expired_trial_14d_count": counts.get("expired_trial_14d_count"),
    }
