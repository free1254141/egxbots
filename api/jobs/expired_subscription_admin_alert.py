"""Immediate admin Telegram alert when a user's subscription ends.

This replaces the old month-end admin review reminder. When a verified-paid
subscription (or a trial when explicitly enabled) reaches ``current_period_end``,
the daily automation sends ONE private alert to the admin/support Telegram chat
so the owner can prepare and review the user's journey report manually.

No customer-facing message is sent by this module.
"""
from __future__ import annotations

import html as _html
import os
import threading
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

CAIRO_TZ = ZoneInfo("Africa/Cairo")
ALERT_CAMPAIGN = "expired_subscription_admin_alert"
PAID_TERM_PLANS = frozenset({"pro", "pro_6m", "pro_1y", "chat_only", "vip_only"})
PLAN_LABELS = {
    "pro": "الباقة الشاملة Pro",
    "pro_6m": "الباقة الشاملة Pro (6 شهور)",
    "pro_1y": "الباقة الشاملة Pro (سنة)",
    "chat_only": "باقة الشات الذكي",
    "vip_only": "باقة تليجرام VIP",
    "trial": "تجربة مجانية",
}
DEFAULT_LOOKBACK_HOURS = 48
DEFAULT_MAX_PER_RUN = 20
MAX_ATTEMPTS = 3
_RUN_LOCK = threading.Lock()


def _env_number(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = os.getenv(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        value = int(float(str(raw).strip()))
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, value))


def _parse_dt(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _format_amount(value: Any) -> str:
    try:
        amount = float(value)
    except (TypeError, ValueError):
        return ""
    if abs(amount - round(amount)) < 0.005:
        return f"{int(round(amount)):,}"
    return f"{amount:,.2f}"


def _provider_label(value: Any) -> str:
    raw = str(value or "").strip()
    return "EasyKash" if raw.lower() == "easykash" else (raw or "بوابة الدفع")


def _get_supabase():
    import api.stock_ai as stock_ai

    if getattr(stock_ai, "supabase", None) is None:
        stock_ai._init_supabase()
    return getattr(stock_ai, "supabase", None)


def _fetch_candidates(sb: Any, now: datetime, lookback_hours: int) -> List[Dict[str, Any]]:
    start_iso = (now - timedelta(hours=lookback_hours)).isoformat()
    end_iso = now.isoformat()
    res = (
        sb.table("subscriptions")
        .select(
            "id,user_id,plan_id,status,provider,current_period_start,"
            "current_period_end,last_payment_order_id"
        )
        .in_("status", ["active", "canceled", "trialing"])
        .gt("current_period_end", start_iso)
        .lte("current_period_end", end_iso)
        .order("current_period_end", desc=False)
        .limit(500)
        .execute()
    )
    return list(res.data or [])


def _fetch_user_subscriptions(sb: Any, user_ids: List[str]) -> List[Dict[str, Any]]:
    if not user_ids:
        return []
    res = (
        sb.table("subscriptions")
        .select(
            "id,user_id,plan_id,status,provider,current_period_start,"
            "current_period_end,last_payment_order_id"
        )
        .in_("user_id", user_ids)
        .limit(1000)
        .execute()
    )
    return list(res.data or [])


def _fetch_approved_orders(sb: Any, user_ids: List[str]) -> List[Dict[str, Any]]:
    if not user_ids:
        return []
    res = (
        sb.table("local_payment_orders")
        .select("id,user_id,plan_id,amount_egp,status,provider,created_at,updated_at")
        .eq("status", "approved")
        .in_("user_id", user_ids)
        .limit(1000)
        .execute()
    )
    return list(res.data or [])


def _fetch_profiles(sb: Any, user_ids: List[str]) -> Dict[str, Dict[str, Any]]:
    if not user_ids:
        return {}
    res = (
        sb.table("profiles")
        .select("id,display_name,username")
        .in_("id", user_ids)
        .limit(1000)
        .execute()
    )
    return {str(row.get("id")): row for row in (res.data or []) if row.get("id")}


def _fetch_existing_alerts(sb: Any) -> Dict[str, Dict[str, Any]]:
    res = (
        sb.table("marketing_message_log")
        .select("id,status,metadata")
        .eq("message_type", ALERT_CAMPAIGN)
        .limit(1000)
        .execute()
    )
    return {str(row.get("id")): row for row in (res.data or []) if row.get("id")}


def _is_trial_row(row: Dict[str, Any]) -> bool:
    return (
        str(row.get("provider") or "").strip().lower() == "trial"
        or str(row.get("plan_id") or "").strip().lower() == "trial"
    )


def _eligibility_reason(
    cand: Dict[str, Any],
    user_subs: List[Dict[str, Any]],
    approved_orders: List[Dict[str, Any]],
    approved_by_id: Dict[str, Dict[str, Any]],
    now: datetime,
    lookback_hours: int,
) -> Tuple[bool, str]:
    uid = str(cand.get("user_id") or "")
    end = _parse_dt(cand.get("current_period_end"))
    if not uid or not end:
        return False, "invalid_subscription"
    if end > now:
        return False, "not_expired"
    if now - end > timedelta(hours=lookback_hours):
        return False, "outside_lookback"
    status = str(cand.get("status") or "")
    if status not in ("active", "canceled"):
        return False, "trial_or_excluded_status"
    if _is_trial_row(cand):
        return False, "trial_row"
    if cand.get("plan_id") not in PAID_TERM_PLANS:
        return False, "plan_excluded"
    order = approved_by_id.get(str(cand.get("last_payment_order_id") or "")) or {}
    if not order or str(order.get("user_id") or "") != uid:
        return False, "unverified_payment"

    # Already renewed / still has access? Do not alert for a stale expired row.
    for row in user_subs:
        row_end = _parse_dt(row.get("current_period_end"))
        row_status = str(row.get("status") or "")
        if row_end is not None and row_end > now:
            return False, "future_access"
        if row_status == "trialing" and (row_end is None or row_end > now):
            return False, "active_trial"
        if row_status == "active" and (row_end is None or row_end > now):
            return False, "active_subscription"
        if row.get("plan_id") in ("lifetime", "pro_lifetime") and row_end is None:
            return False, "lifetime_access"

    # Never alert for an old period when a newer paid period already ended.
    ended_ends: List[datetime] = []
    for row in user_subs:
        row_end = _parse_dt(row.get("current_period_end"))
        if row_end is None or row_end > now:
            continue
        if _is_trial_row(row):
            continue
        if row.get("plan_id") not in PAID_TERM_PLANS:
            continue
        if str(row.get("status") or "") not in ("active", "canceled"):
            continue
        ended_ends.append(row_end)
    if ended_ends and end < max(ended_ends):
        return False, "older_period"

    for row in approved_orders:
        created = _parse_dt(row.get("created_at"))
        if created is not None and created >= end:
            return False, "renewed_after_expiry"
    return True, "eligible"


def alert_message_id(sub: Dict[str, Any]) -> str:
    uid = str(sub.get("user_id") or "")
    end = _parse_dt(sub.get("current_period_end"))
    end_iso = end.isoformat() if end else str(sub.get("current_period_end") or "")
    return str(uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"egxbots/expired-subscription-admin-alert/{uid}/{end_iso}",
    ))


def _build_alert_html(
    cand: Dict[str, Any],
    order: Optional[Dict[str, Any]],
    profile: Optional[Dict[str, Any]],
) -> str:
    uid = str(cand.get("user_id") or "")
    display_name = str(
        (profile or {}).get("display_name") or (profile or {}).get("username") or "عميل EGX BOTS"
    ).strip() or "عميل EGX BOTS"
    end = _parse_dt(cand.get("current_period_end"))
    end_txt = end.astimezone(CAIRO_TZ).strftime("%Y-%m-%d %H:%M") if end else "غير معروف"
    plan_raw = str(cand.get("plan_id") or "")
    plan_label = PLAN_LABELS.get(plan_raw, plan_raw or "باقة EGX BOTS")
    if _is_trial_row(cand):
        plan_label = "تجربة مجانية (Pro)"
    lines = [
        "📅 <b>اشتراك عميل انتهى — محتاج تقرير رحلة</b>",
        "",
        f"👤 <b>العميل:</b> {_html.escape(display_name)} (<code>{uid[:8]}…</code>)",
        f"📦 <b>الباقة:</b> {_html.escape(plan_label)}",
        f"⏰ <b>انتهى في:</b> {end_txt} بتوقيت القاهرة",
    ]
    if order and order.get("amount_egp") is not None:
        amount_txt = _format_amount(order.get("amount_egp"))
        if amount_txt:
            provider = _html.escape(_provider_label(order.get("provider") or cand.get("provider")))
            paid_at = _parse_dt(order.get("created_at")) or _parse_dt(order.get("updated_at"))
            when = f" بتاريخ {paid_at.astimezone(CAIRO_TZ).strftime('%Y-%m-%d')}" if paid_at else ""
            lines.append(f"💳 <b>الدفعة المعتمدة:</b> {amount_txt} ج.م عبر {provider}{when}")
    lines.extend([
        "",
        "📝 <b>المطلوب:</b> تجهيز تقرير رحلة العميل ومراجعته قبل الإرسال.",
        "<i>تنبيه آلي للأدمن عند انتهاء الاشتراك — لا يتم إرسال أي رسالة للعميل تلقائياً.</i>",
    ])
    return "\n".join(lines)


def _reserve_or_retry(
    sb: Any,
    message_id: str,
    cand: Dict[str, Any],
    existing: Optional[Dict[str, Any]],
    admin_chat_id: int,
) -> Tuple[bool, int, bool]:
    """Reserve a pending alert row or reopen a clearly failed one (bounded)."""
    metadata = {
        "campaign": ALERT_CAMPAIGN,
        "subscription_id": cand.get("id"),
        "customer_user_id": cand.get("user_id"),
        "plan_id": cand.get("plan_id"),
        "period_end": cand.get("current_period_end"),
        "admin_chat_id": admin_chat_id,
    }
    if existing is None:
        metadata["attempts"] = 1
        try:
            sb.table("marketing_message_log").insert({
                "id": message_id,
                "user_id": None,
                "email": "admin@egxbots.com",
                "message_type": ALERT_CAMPAIGN,
                "channel": "support_telegram",
                "status": "pending",
                "metadata": metadata,
            }).execute()
            return True, 1, False
        except Exception as exc:
            print(f"[EXPIRED_SUBSCRIPTION_ALERT] reservation failed: {type(exc).__name__}")
            return False, 0, False

    status = str(existing.get("status") or "")
    old_meta = existing.get("metadata") if isinstance(existing.get("metadata"), dict) else {}
    try:
        attempts = int(old_meta.get("attempts") or 1)
    except (TypeError, ValueError):
        attempts = 1
    if status in ("sent", "pending") or attempts >= MAX_ATTEMPTS:
        return False, attempts, True
    metadata["attempts"] = attempts + 1
    try:
        sb.table("marketing_message_log").update({
            "status": "pending",
            "metadata": metadata,
        }).eq("id", message_id).execute()
        return True, attempts + 1, False
    except Exception as exc:
        print(f"[EXPIRED_SUBSCRIPTION_ALERT] retry reservation failed: {type(exc).__name__}")
        return False, attempts, False


def _finish_alert(sb: Any, message_id: str, sent: bool) -> None:
    try:
        sb.table("marketing_message_log").update({
            "status": "sent" if sent else "failed",
        }).eq("id", message_id).execute()
    except Exception as exc:
        print(f"[EXPIRED_SUBSCRIPTION_ALERT] outcome needs reconciliation: {type(exc).__name__}")


def run_expired_subscription_admin_alert(
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Scan recently expired subscriptions and notify admin once per expiry."""
    now_utc = now or datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    now_utc = now_utc.astimezone(timezone.utc)

    if not _RUN_LOCK.acquire(blocking=False):
        return {"status": "skipped", "reason": "already_running"}
    try:
        sb = _get_supabase()
        if sb is None:
            return {"status": "failed", "reason": "supabase_unavailable"}

        lookback_hours = _env_number(
            "EXPIRED_SUBSCRIPTION_ALERT_LOOKBACK_HOURS", DEFAULT_LOOKBACK_HOURS, 1, 24 * 30,
        )
        max_per_run = _env_number(
            "EXPIRED_SUBSCRIPTION_ALERT_MAX_PER_RUN", DEFAULT_MAX_PER_RUN, 1, 100,
        )

        candidates = _fetch_candidates(sb, now_utc, lookback_hours)
        if not candidates:
            return {
                "status": "skipped", "reason": "no_new_expiries",
                "campaign": ALERT_CAMPAIGN, "candidates": 0,
                "alerts_sent": 0, "failed": 0, "skipped": 0,
            }

        user_ids = sorted({str(c.get("user_id")) for c in candidates if c.get("user_id")})
        all_subs = _fetch_user_subscriptions(sb, user_ids)
        subs_by_user: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for row in all_subs:
            if row.get("user_id"):
                subs_by_user[str(row["user_id"])].append(row)
        approved_orders = _fetch_approved_orders(sb, user_ids)
        approved_by_user: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        approved_by_id: Dict[str, Dict[str, Any]] = {}
        for row in approved_orders:
            approved_by_id[str(row.get("id"))] = row
            if row.get("user_id"):
                approved_by_user[str(row["user_id"])].append(row)

        reasons: Counter = Counter()
        eligible: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
        for cand in candidates:
            uid = str(cand.get("user_id") or "")
            ok, reason = _eligibility_reason(
                cand, subs_by_user.get(uid, []), approved_by_user.get(uid, []),
                approved_by_id, now_utc, lookback_hours,
            )
            if not ok:
                reasons[reason] += 1
                continue
            order = approved_by_id.get(str(cand.get("last_payment_order_id") or "")) or {}
            eligible.append((cand, order))

        eligible_total = len(eligible)
        batch = eligible[:max_per_run]
        eligible_ids = sorted({str(c.get("user_id")) for c, _ in batch if c.get("user_id")})
        profiles = _fetch_profiles(sb, eligible_ids)
        existing_alerts = _fetch_existing_alerts(sb)

        from api.support_chat import load_admin_chat_id, send_telegram_message

        admin_chat_id = load_admin_chat_id()
        if not admin_chat_id:
            return {
                "status": "failed", "reason": "missing_admin_chat_id",
                "campaign": ALERT_CAMPAIGN, "eligible": eligible_total,
                "alerts_sent": 0, "failed": 0, "skipped": 0,
            }

        alerts_sent = failed = skipped = 0
        for cand, order in batch:
            uid = str(cand.get("user_id") or "")
            message_id = alert_message_id(cand)
            existing = existing_alerts.get(message_id)
            existing_status = str((existing or {}).get("status") or "")

            if existing_status == "sent":
                reasons["already_notified"] += 1
                skipped += 1
                continue
            if existing_status == "pending":
                reasons["already_pending"] += 1
                skipped += 1
                continue
            if existing_status == "failed":
                old_attempts = (existing or {}).get("metadata", {}).get("attempts", 1) if isinstance((existing or {}).get("metadata"), dict) else 1
                try:
                    old_attempts = int(old_attempts)
                except (TypeError, ValueError):
                    old_attempts = 1
                if old_attempts >= MAX_ATTEMPTS:
                    reasons["retry_exhausted"] += 1
                    skipped += 1
                    continue

            reserved, attempts, _ = _reserve_or_retry(
                sb, message_id, cand, existing, admin_chat_id,
            )
            if not reserved:
                reasons["reservation_failed"] += 1
                failed += 1
                continue

            text = _build_alert_html(cand, order, profiles.get(uid, {}))
            try:
                ok = bool(send_telegram_message(admin_chat_id, text))
            except Exception as exc:
                print(f"[EXPIRED_SUBSCRIPTION_ALERT] telegram send failed user={uid[:8]}…: {type(exc).__name__}")
                ok = False
            _finish_alert(sb, message_id, ok)
            if ok:
                alerts_sent += 1
                existing_alerts[message_id] = {"id": message_id, "status": "sent", "metadata": {"attempts": attempts}}
            else:
                failed += 1
                existing_alerts[message_id] = {"id": message_id, "status": "failed", "metadata": {"attempts": attempts}}

        return {
            "status": "completed",
            "campaign": ALERT_CAMPAIGN,
            "candidates": len(candidates),
            "eligible": eligible_total,
            "alerts_sent": alerts_sent,
            "failed": failed,
            "skipped": skipped,
            "reasons": dict(reasons),
        }
    finally:
        _RUN_LOCK.release()
