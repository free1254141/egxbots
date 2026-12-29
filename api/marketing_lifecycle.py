"""
marketing_lifecycle.py — Resend Email Lifecycle & Recovery Automation for EGX Bots.

Handles:
1. Abandoned checkout & pricing recovery (2h to 72h).
2. Dormant user win-back (users inactive for 21-30+ days).
3. Trial activation: day-0 welcome (ask the first question), day-1 nudge.
4. Trial expiring alerts (<24h remaining on 3-day Pro trial).

Features:
- Resend API integration (plain HTTPS requests; safe no-op if RESEND_API_KEY is not set).
- Strict daily cap guard (MARKETING_DAILY_EMAIL_CAP, default 90/day) to fit the free Resend tier.
- Cooldown and idempotency via `marketing_message_log`.
- One-click unsubscribe HMAC link + `marketing_preferences` compliance.
"""

import os
import re
import html as _html
import json
import time
import hmac
import hashlib
import urllib.request
import urllib.error
import urllib.parse
import uuid
import threading
from datetime import datetime, timedelta, timezone
from typing import Dict, Any, List, Optional

from api.stock_ai import _init_supabase, supabase
from api.web_origin import get_web_origin

try:
    from api.perf_utils import ALL_PAID_PLAN_IDS
except Exception:  # pragma: no cover - standalone fallback
    ALL_PAID_PLAN_IDS = frozenset({"pro", "pro_6m", "pro_1y", "lifetime", "pro_lifetime", "chat_only", "vip_only"})

# Strict capability isolation: Vision AI screenshot upload, 15-stock portfolio & 5 daily automations
# belong ONLY to AI Chat / Full Bundle plans (NEVER `vip_only`).
CHAT_PRO_ONBOARDING_PLAN_IDS = frozenset({"pro", "pro_6m", "pro_1y", "lifetime", "pro_lifetime", "chat_only"})

RESEND_API_KEY = os.getenv("RESEND_API_KEY", "").strip()
MARKETING_EMAIL_FROM = (
    os.getenv("MARKETING_EMAIL_FROM")
    or os.getenv("MARKETING_FROM_EMAIL")
    or "EGX BOTS <support@egxbots.com>"
).strip()
MARKETING_DAILY_EMAIL_CAP = int(os.getenv("MARKETING_DAILY_EMAIL_CAP", "90"))
APP_URL = get_web_origin()

# Cold outreach (winback, expired trials, risk teasers, abandoned carts) must not
# land at 03:00 Cairo time. Time-critical funnel steps - trial welcome, the
# 15-minute checkout nudge and the 30-minute signup nudge - deliberately bypass
# this window because delaying them destroys their purpose.
SEND_WINDOW_START_HOUR = 10  # Cairo, inclusive
SEND_WINDOW_END_HOUR = 20    # Cairo, exclusive

try:
    from zoneinfo import ZoneInfo

    _CAIRO_TZ = ZoneInfo("Africa/Cairo")
except Exception:  # pragma: no cover - tzdata missing on stripped runtimes
    _CAIRO_TZ = timezone(timedelta(hours=2))


def in_cairo_send_window(now: Optional[datetime] = None) -> bool:
    """Return True inside the 10:00-20:00 Cairo window for user-facing sends."""
    now_utc = now or datetime.now(timezone.utc)
    try:
        cairo_hour = now_utc.astimezone(_CAIRO_TZ).hour
    except Exception:
        cairo_hour = (now_utc.hour + 2) % 24
    return SEND_WINDOW_START_HOUR <= cairo_hour < SEND_WINDOW_END_HOUR


def trial_nudges_enabled() -> bool:
    """Mid-trial day-1/day-2 nudges are opt-in and default OFF.

    They ran for months with single-digit open rates and no measurable
    conversion lift: of the 33 accounts that paid in the last 90 days, 18
    (55%) never received any marketing email and only 7 ever opened one.
    Sending them by default just burns the Resend quota, so explicit enable
    is required: MARKETING_TRIAL_NUDGES_ENABLED=1.
    """
    flag = os.getenv("MARKETING_TRIAL_NUDGES_ENABLED", "").strip().lower()
    return flag in ("1", "true", "yes", "on")


def _recent_email_engagement(uid: str, days: int = 90) -> bool:
    """True when the user opened a marketing email in the last ``days`` days.

    Used to spend Resend quota only on recipients who actually open our mail;
    everyone else is reached on Telegram, which costs nothing.
    """
    if not supabase or not uid:
        return False
    try:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        res = (
            supabase.table("marketing_events")
            .select("id")
            .eq("user_id", uid)
            .eq("event_type", "opened")
            .gte("created_at", cutoff)
            .limit(1)
            .execute()
        )
        return bool(res.data)
    except Exception:
        return False


UNSUB_SECRET = (
    os.getenv("SUPABASE_JWT_SECRET")
    or os.getenv("RESEND_API_KEY")
    or "egxbots-marketing-secret-key-2026"
)


def generate_unsub_token(user_id: str, email: str) -> str:
    """Generates a secure HMAC-SHA256 unsubscribe token."""
    msg = f"unsub:{user_id}:{email.lower().strip()}".encode("utf-8")
    return hmac.new(UNSUB_SECRET.encode("utf-8"), msg, hashlib.sha256).hexdigest()[:32]


def verify_unsub_token(user_id: str, email: str, token: str) -> bool:
    """Verifies the HMAC unsubscribe token."""
    expected = generate_unsub_token(user_id, email)
    return hmac.compare_digest(expected, token)


def _click_sig(channel: str, campaign: str, message_id: str, target: str) -> str:
    msg = f"click:{channel}:{campaign}:{message_id}:{target}".encode("utf-8")
    return hmac.new(UNSUB_SECRET.encode("utf-8"), msg, hashlib.sha256).hexdigest()[:32]


def build_tracked_url(target: str, channel: str, campaign: str, message_id: str = "") -> str:
    """Wraps a destination in a signed /api/marketing/click redirect so clicks are recorded.

    `target` is either an internal path (/pricing) or a full URL; internal full URLs are
    reduced to their path. The signature prevents the endpoint from being used as an open redirect.
    """
    app = urllib.parse.urlsplit(APP_URL)
    parsed = urllib.parse.urlsplit(target)
    if (parsed.scheme, parsed.netloc) == (app.scheme, app.netloc):
        target = urllib.parse.urlunsplit(("", "", parsed.path or "/", parsed.query, parsed.fragment))
    qs = urllib.parse.urlencode({
        "ch": channel,
        "c": campaign,
        "m": message_id or "",
        "to": target,
        "sig": _click_sig(channel, campaign, message_id or "", target),
    })
    return f"{APP_URL}/api/marketing/click?{qs}"


def send_resend_email(to_email: str, subject: str, html_body: str, out: Optional[dict] = None) -> bool:
    """
    Sends an email using Resend API.
    If RESEND_API_KEY is missing or dummy, acts as a safe no-op and logs.
    """
    if not RESEND_API_KEY or RESEND_API_KEY.startswith("re_placeholder") or len(RESEND_API_KEY) < 10:
        print("[MARKETING-EMAIL-SKIPPED] Email provider is not configured")
        return False

    payload = {
        "from": MARKETING_EMAIL_FROM,
        "to": [to_email],
        "subject": subject,
        "html": html_body,
    }

    req = urllib.request.Request(
        "https://api.resend.com/emails",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {RESEND_API_KEY}",
            "Content-Type": "application/json",
            "User-Agent": "EGXBots-Marketing/1.0",
            **({"Idempotency-Key": str(out["idempotency_key"])[:256]} if out and out.get("idempotency_key") else {}),
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if out is not None:
                out["provider_message_id"] = data.get("id")
            print(f"[MARKETING-EMAIL-SENT] ID: {data.get('id')} to {to_email}")
            return True
    except urllib.error.HTTPError as e:
        err_msg = e.read().decode("utf-8", errors="ignore")
        print(f"[MARKETING-EMAIL-ERROR] HTTP {e.code} to {to_email}: {err_msg}")
        return False
    except Exception as e:
        print(f"[MARKETING-EMAIL-ERROR] Exception sending to {to_email}: {e}")
        return False


def get_daily_sent_count() -> int:
    """Returns number of emails sent today to guard against exceeding the daily Resend cap."""
    if not supabase:
        return 0
    try:
        today_start = datetime.now(timezone.utc).strftime("%Y-%m-%d 00:00:00+00")
        res = (
            supabase.table("marketing_message_log")
            .select("id", count="exact")
            .eq("channel", "email")
            .gte("sent_at", today_start)
            .limit(1)
            .execute()
        )
        return res.count or 0
    except Exception as e:
        print(f"[MARKETING] Error fetching daily count: {e}")
        return MARKETING_DAILY_EMAIL_CAP


def is_user_unsubscribed(user_id: str, email: Optional[str] = None, *, fail_closed: bool = False) -> bool:
    """Checks if the user has opted out of marketing notifications (safe even when email is None)."""
    if not supabase:
        return fail_closed
    try:
        by_user = (supabase.table("marketing_preferences").select("unsubscribed_all")
                   .eq("user_id", user_id).eq("unsubscribed_all", True).limit(1).execute())
        if by_user.data:
            return True
        clean_email = (email or "").strip().lower()
        if "@" not in clean_email:
            return False
        by_email = (supabase.table("marketing_preferences").select("unsubscribed_all")
                    .eq("email", clean_email).eq("unsubscribed_all", True).limit(1).execute())
        return bool(by_email.data)
    except Exception:
        return fail_closed


def has_recent_message(user_id: str, message_type: str, cooldown_days: int) -> bool:
    """Checks if a message of this type was sent within the cooldown window."""
    if not supabase:
        return False
    try:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=cooldown_days)).isoformat()
        res = (
            supabase.table("marketing_message_log")
            .select("id")
            .eq("user_id", user_id)
            .eq("message_type", message_type)
            .gte("sent_at", cutoff)
            .limit(1)
            .execute()
        )
        return bool(res.data and len(res.data) > 0)
    except Exception:
        return False


def get_user_email(uid: str) -> Optional[str]:
    """Retrieves user email using RPC get_user_email_for_marketing with admin API fallback."""
    if not supabase or not uid:
        return None

    # 1. Try secure RPC
    try:
        email_res = supabase.rpc("get_user_email_for_marketing", {"p_user_id": uid}).execute()
        if email_res and email_res.data and isinstance(email_res.data, str) and "@" in email_res.data:
            return email_res.data.strip()
    except Exception as rpc_err:
        print(f"[MARKETING] RPC get_user_email_for_marketing failed for {uid}: {rpc_err}")

    # 2. Fallback to auth.admin.get_user_by_id if available
    try:
        admin_auth = getattr(supabase, "auth", None)
        if admin_auth and hasattr(admin_auth, "admin"):
            user_obj = admin_auth.admin.get_user_by_id(uid)
            # Handle User object or dictionary
            user_data = getattr(user_obj, "user", user_obj)
            email = getattr(user_data, "email", None) or (user_data.get("email") if isinstance(user_data, dict) else None)
            if email and "@" in email:
                return email.strip()
    except Exception as admin_err:
        pass

    return None


def record_marketing_message(
    user_id: str,
    email: str,
    message_type: str,
    metadata: dict = None,
    message_id: str = None,
    provider_message_id: str = None,
    channel: str = "email",
):
    """Logs sent message for cooldown and tracking."""
    if not supabase:
        return
    try:
        row = {
            "user_id": user_id,
            "email": email,
            "message_type": message_type,
            "channel": channel or "email",
            "status": "sent",
            "metadata": metadata or {},
        }
        if message_id:
            row["id"] = message_id
        if provider_message_id:
            row["provider_message_id"] = provider_message_id
        supabase.table("marketing_message_log").insert(row).execute()
    except Exception as e:
        print(f"[MARKETING] Error recording message log: {e}")


def _build_email_html(headline: str, greeting: str, content_paragraphs: List[str], cta_text: str, cta_url: str, user_id: str, email: str, campaign: str = "", message_id: str = "", pricing_url: Optional[str] = None) -> str:
    """Builds a responsive, high-converting Arabic HTML email with styling and unsubscribe footer."""
    support_url = "https://t.me/egxbots_bot"
    if campaign:
        cta_url = build_tracked_url(cta_url, "email", campaign, message_id)
        support_url = build_tracked_url(support_url, "email", f"{campaign}:support", message_id)
    unsub_token = generate_unsub_token(user_id, email)
    unsub_query = urllib.parse.urlencode({"uid": user_id, "email": email, "token": unsub_token})
    unsub_url = f"{APP_URL}/api/marketing/unsubscribe?{unsub_query}"

    pricing_html = ""
    if pricing_url:
        pricing_link = _html.escape(build_tracked_url(pricing_url, "email", f"{campaign}:pricing", message_id))
        pricing_html = f'<p style="text-align:center"><a href="{pricing_link}">شوف باقات الاشتراك الشهري</a></p>'

    safe_headline = _html.escape(str(headline or ""))
    safe_greeting = _html.escape(str(greeting or ""))
    paragraphs_html = "".join([f"<p style='margin: 0 0 16px 0; font-size: 15px; line-height: 1.8; color: #374151;'>{p}</p>" for p in content_paragraphs])

    return f"""<!DOCTYPE html>
<html dir="rtl" lang="ar">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{safe_headline}</title>
</head>
<body style="margin: 0; padding: 0; background-color: #f3f4f6; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif; direction: rtl; text-align: right;">
  <table role="presentation" border="0" cellpadding="0" cellspacing="0" width="100%">
    <tr>
      <td align="center" style="padding: 24px 12px;">
        <table role="presentation" border="0" cellpadding="0" cellspacing="0" width="100%" style="max-width: 600px; background-color: #ffffff; border: 3px solid #000000; box-shadow: 6px 6px 0px #000000;">
          <!-- Header -->
          <tr>
            <td style="padding: 24px; background-color: #000000; color: #FFE600; text-align: center; border-bottom: 3px solid #000000;">
              <h1 style="margin: 0; font-size: 24px; font-weight: 900; letter-spacing: 1px;">EGX BOTS ⚡</h1>
              <span style="font-size: 11px; font-weight: bold; color: #ffffff; display: block; margin-top: 4px;">أدوات التحليل الفني بالذكاء الاصطناعي للبورصة المصرية والسعودية</span>
            </td>
          </tr>

          <!-- Body -->
          <tr>
            <td style="padding: 32px 24px;">
              <h2 style="margin: 0 0 16px 0; font-size: 20px; font-weight: 900; color: #111827;">{safe_greeting}</h2>
              {paragraphs_html}

              <!-- CTA Button -->
              <table role="presentation" border="0" cellpadding="0" cellspacing="0" width="100%" style="margin: 28px 0;">
                <tr>
                  <td align="center">
                    <a href="{_html.escape(cta_url)}" style="display: inline-block; padding: 14px 28px; background-color: #FFE600; color: #000000; text-decoration: none; font-size: 16px; font-weight: 900; border: 3px solid #000000; box-shadow: 4px 4px 0px #000000; text-align: center;">
                      {cta_text} ←
                    </a>
                  </td>
                </tr>
              </table>
              {pricing_html}

              <div style="border-top: 2px dashed #e5e7eb; padding-top: 20px; margin-top: 24px; font-size: 12px; color: #6b7280; text-align: center;">
                <p style="margin: 0 0 8px 0;">هل لديك أي استفسار؟ تواصل مباشرة مع فريق الدعم الفني على تليجرام: <a href="{_html.escape(support_url)}" style="color: #2563eb; font-weight: bold;">@egxbots_bot</a></p>
              </div>
            </td>
          </tr>

          <!-- FRA Regulatory Disclaimer -->
          <tr>
            <td style="padding: 14px 24px; background-color: #fefce8; border-top: 1px solid #fef08a; font-size: 11px; line-height: 1.6; color: #854d0e; text-align: justify; direction: rtl;">
              <strong>⚠️ تنبيه قانوني وإخلاء مسؤولية (FRA):</strong> مخرجات النماذج الكمية وشات بوت الذكاء الاصطناعي هي مؤشرات وأدوات فنية وإحصائية لأغراض البحث والتحليل الفني والتعليم الشخصي فقط، ولا تمثل توصية استثمارية أو دعوة لشراء أو بيع أي ورقة مالية أو إدارة محافظ. قرارات التداول مسؤوليتك المستقلة عبر شركة سمسرة مرخصة من الهيئة العامة للرقابة المالية (FRA).
            </td>
          </tr>

          <!-- Footer -->
          <tr>
            <td style="padding: 16px 24px; background-color: #f9fafb; border-top: 2px solid #e5e7eb; text-align: center; font-size: 11px; color: #9ca3af;">
              <p style="margin: 0 0 4px 0;">EGX BOTS — القاهرة، مصر</p>
              <p style="margin: 0;">إذا كنت لا ترغب في استلام هذه الإشعارات مستقبلاً، يمكنك <a href="{_html.escape(unsub_url)}" style="color: #6b7280; text-decoration: underline;">إلغاء الاشتراك بنقرة واحدة</a>.</p>
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""


def _founder_lock_deadline(user_id: Optional[str], founder_tier: Optional[int]) -> Optional[str]:
    """YYYY-MM-DD of the last day the grandfathered founder price holds, or None.

    Email mirror of the Telegram reminders' price-aware deadline line: an email
    must never promise a founder price without saying when it expires.
    """
    if not user_id or founder_tier not in (50, 100):
        return None
    try:
        from api.payment_common import founder_price_window_end

        _init_supabase()
        rows = (
            supabase.table("subscriptions")
            .select("current_period_end")
            .eq("user_id", user_id)
            .order("current_period_end", desc=True)
            .limit(1)
            .execute()
            .data
            or []
        )
        raw = (rows[0] or {}).get("current_period_end") if rows else None
        if not raw:
            return None
        end_dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if end_dt.tzinfo is None:
            end_dt = end_dt.replace(tzinfo=timezone.utc)
        window = founder_price_window_end(end_dt)
        return window.date().isoformat() if window else None
    except Exception:
        return None


def _resolve_user_pro_offer(user_id: Optional[str] = None) -> tuple[int, Optional[int], Optional[str]]:
    """Return ``(effective_pro_price_egp, founder_tier, lock_deadline)`` respecting 50/100 EGP Founders lock.

    ``lock_deadline`` is set only for founder-tier users; it is the date after
    which their locked price reverts to the regular price.
    """
    if user_id:
        try:
            from api.payment_common import (
                is_user_eligible_for_50_egp_renewal,
                is_user_eligible_for_100_egp_renewal,
            )

            if is_user_eligible_for_50_egp_renewal(user_id):
                return 50, 50, _founder_lock_deadline(user_id, 50)
            if is_user_eligible_for_100_egp_renewal(user_id):
                return 100, 100, _founder_lock_deadline(user_id, 100)
        except Exception:
            pass

    try:
        from api.payment_common import current_pro_offer_copy

        pro_price, _ = current_pro_offer_copy()
        return int(round(float(pro_price))), None, None
    except Exception:
        return 150, None, None


def _build_tiers_summary_html(pro_price: int, founder_tier: Optional[int] = None, lock_deadline: Optional[str] = None) -> str:
    """Build FRA-compliant HTML block summarizing the 3-tier split or Founder Full Bundle lock."""
    duration_line = (
        "⏱️ <strong>خصم المدة التصاعدي:</strong> اختر أي مدة من شهر حتى 12 شهراً لأي باقة "
        "(فردية أو شاملة) بخصم تصاعدي يصل إلى <strong>25%</strong>.<br>"
    )
    payment_line = (
        "💳 <em>الدفع فوري وآمن عبر بوابة EasyKash المعتمدة "
        "(بطاقات بنكية محلية ودولية مع 3D Secure، محافظ إلكترونية، أو فوري).</em>"
    )
    if founder_tier in (50, 100):
        six_m = 300 if founder_tier == 50 else 600
        one_y = 600 if founder_tier == 50 else 1200
        deadline_line = (
            f"• ⏳ السعر ده محفوظ ليك لحد <strong>{lock_deadline}</strong> — بعده يرجع السعر الرسمي 150 ج.م/شهر.<br>"
            if lock_deadline
            else ""
        )
        return (
            f"<strong>🔒 سعرك محفوظ كمؤسس في الباقة الشاملة ({founder_tier} ج.م/شهر بدلاً من 150 ج.م):</strong><br>"
            f"{deadline_line}"
            f"• <strong>الباقة الشاملة Pro:</strong> {founder_tier} ج.م/شهر — أو باقة 6 شهور بـ <strong>{six_m:,} ج.م</strong> / السنوية بـ <strong>{one_y:,} ج.م</strong> (سعر ثابت بدون خصم مدة إضافي).<br>"
            "• <strong>تشمل كل شيء معاً:</strong> 350 رسالة تحليلية شهرياً مع ARTORO + تحليل صور الشارت والمحفظة (Vision AI) + محفظة 15 سهماً + 5 مهام مجدولة يومياً + قنوات تليجرام VIP (EGX + TASI).<br>"
            "• كما يمكنك اختيار <strong>باقة الشات الذكي فقط (100 ج.م/شهر)</strong> أو <strong>باقة تليجرام VIP فقط (100 ج.م/شهر)</strong> مع خصم مدة تصاعدي حتى 25%.<br>"
            f"{payment_line}"
        )

    return (
        "<strong>اختر الباقة المناسبة لاستخدامك الآن:</strong><br>"
        "• 🤖 <strong>باقة الشات الذكي فقط: 100 ج.م/شهر</strong> — 350 رسالة تحليلية شهرياً مع ARTORO + تحليل صور الشارت والمحفظة (Vision AI) + محفظة 15 سهماً + 5 مهام مجدولة يومياً.<br>"
        "• 📡 <strong>باقة تليجرام VIP فقط: 100 ج.م/شهر</strong> — قنوات التنبيهات الفنية الفورية للبورصة المصرية (EGX) والسوق السعودي (TASI) + بيانات الموقع بدون تأخير.<br>"
        f"• 👑 <strong>الباقة الشاملة Pro (الأفضل قيمة): {pro_price} ج.م/شهر</strong> — تجمع الشات الذكي + قنوات تليجرام VIP معاً بتوفير 50 ج.م (ومتاح أيضاً باقة 6 شهور بـ <strong>750 ج.م</strong> والسنوية بـ <strong>1,350 ج.م</strong>).<br>"
        f"{duration_line}"
        f"{payment_line}"
    )


def process_abandoned_checkouts() -> int:
    """
    Finds users with pending/submitted orders between 2h and 72h old who haven't completed payment.
    Sends a plan-aware recovery email aligned with EasyKash-only & FRA compliance.
    """
    if not supabase:
        return 0

    sent_count = 0
    now = datetime.now(timezone.utc)
    two_hours_ago = (now - timedelta(hours=2)).isoformat()
    seventy_two_hours_ago = (now - timedelta(hours=72)).isoformat()

    try:
        # Fetch pending local payment orders in window
        res = (
            supabase.table("local_payment_orders")
            .select("id, user_id, plan_id, created_at, status")
            .in_("status", ["pending", "submitted"])
            .gte("created_at", seventy_two_hours_ago)
            .lte("created_at", two_hours_ago)
            .limit(20)
            .execute()
        )
        orders = res.data or []

        for order in orders:
            try:
                uid = order.get("user_id")
                if not uid:
                    continue

                # Check if user already has an active paid subscription across any paid tier
                sub_res = (
                    supabase.table("subscriptions")
                    .select("id")
                    .eq("user_id", uid)
                    .eq("status", "active")
                    .in_("plan_id", list(ALL_PAID_PLAN_IDS))
                    .limit(1)
                    .execute()
                )
                if sub_res.data and len(sub_res.data) > 0:
                    continue

                # Check cooldown (once ever per order)
                if has_recent_message(uid, "abandoned_checkout", cooldown_days=14):
                    continue

                # Get user profile
                user_res = (
                    supabase.table("profiles")
                    .select("display_name, username")
                    .eq("id", uid)
                    .maybe_single()
                    .execute()
                )
                profile = user_res.data or {}
                display_name = profile.get("display_name") or profile.get("username") or "صديقنا العزيز"

                # Get email using resilient RPC with admin API fallback
                user_email = get_user_email(uid)
                if not user_email or "@" not in user_email:
                    continue

                if is_user_unsubscribed(uid, user_email):
                    continue

                order_plan = str(order.get("plan_id") or "pro").strip().lower()
                pro_price, founder_tier, lock_deadline = _resolve_user_pro_offer(uid)

                if order_plan == "chat_only":
                    subject = "⏳ تذكير: استكمل اشتراكك في باقة الشات الذكي (100 ج.م/شهر) | EGX BOTS"
                    paragraphs = [
                        "لاحظنا أنك بدأت خطوات الاشتراك في <strong>باقة الشات الذكي (100 ج.م/شهر)</strong> ولم تستكمل عملية الدفع عبر EasyKash بعد.",
                        "<strong>ما تشمله باقة الشات الذكي (100 ج.م شهرياً):</strong><br>"
                        "• <strong>350 رسالة تحليلية شهرياً</strong> مع مساعد التحليل الفني ARTORO + تحليل صور الشارت والمحفظة (Vision AI).<br>"
                        "• <strong>متابعة محفظة حتى 15 سهماً</strong> + <strong>5 مهام مجدولة يومياً</strong> + إعادة توازن المحفظة + بيانات الموقع بدون تأخير.<br>"
                        f"• <em>ملاحظة:</em> يمكنك أيضاً اختيار <strong>الباقة الشاملة Pro ({pro_price} ج.م/شهر)</strong> لضم قنوات تليجرام VIP (EGX + TASI) مع الشات الذكي بتوفير 50 ج.م.",
                        "💳 لإتمام الاشتراك بأمان، ادخل على صفحة التسعير وأكمل الدفع عبر بوابة <strong>EasyKash</strong> (بطاقات بنكية محلية ودولية مع 3D Secure، محافظ إلكترونية، أو فوري).",
                    ]
                    cta_text = "استكمال اشتراك الشات الذكي (100 ج.م/شهر)"
                    cta_url = f"{APP_URL}/pricing?plan=chat_only"
                elif order_plan == "vip_only":
                    subject = "⏳ تذكير: استكمل اشتراكك في باقة تليجرام VIP (100 ج.م/شهر) | EGX BOTS"
                    paragraphs = [
                        "لاحظنا أنك بدأت خطوات الاشتراك في <strong>باقة تليجرام VIP (100 ج.م/شهر)</strong> ولم تستكمل عملية الدفع عبر EasyKash بعد.",
                        "<strong>ما تشمله باقة تليجرام VIP (100 ج.م شهرياً):</strong><br>"
                        "• <strong>رابط دخول خاص لقنوات تليجرام VIP</strong> للبورصة المصرية (EGX) والسوق السعودي (TASI) بمتابعة فورية للمؤشرات والاختراقات.<br>"
                        "• <strong>إلغاء تأخير بيانات الموقع</strong> لمتابعة شاشات الفحص الفني وكاشف المصائد والقيمة العادلة لحظياً.<br>"
                        f"• <em>ملاحظة:</em> يمكنك أيضاً الترقية إلى <strong>الباقة الشاملة Pro ({pro_price} ج.م/شهر)</strong> لضم الشات الذكي (350 رسالة تحليلية + Vision AI + محفظة 15 سهماً) مع قنوات VIP.",
                        "💳 لإتمام الاشتراك بأمان، ادخل على صفحة التسعير وأكمل الدفع عبر بوابة <strong>EasyKash</strong> (بطاقات بنكية محلية ودولية مع 3D Secure، محافظ إلكترونية، أو فوري).",
                    ]
                    cta_text = "استكمال اشتراك تليجرام VIP (100 ج.م/شهر)"
                    cta_url = f"{APP_URL}/pricing?plan=vip_only"
                else:
                    subject = f"⏳ تذكير: استكمل اشتراكك في الباقة الشاملة Pro ({pro_price} ج.م/شهر) | EGX BOTS"
                    paragraphs = [
                        "لاحظنا أنك بدأت خطوات الاشتراك في <strong>الباقة الشاملة EGX BOTS Pro</strong> ولم تستكمل عملية الدفع عبر EasyKash بعد.",
                        _build_tiers_summary_html(pro_price, founder_tier, lock_deadline),
                    ]
                    cta_text = f"استكمال الاشتراك الآن ({pro_price} ج.م/شهر)"
                    cta_url = f"{APP_URL}/pricing?plan=pro"

                greeting = f"أهلاً {display_name} 👋"
                message_id = str(uuid.uuid4())
                html = _build_email_html(subject, greeting, paragraphs, cta_text, cta_url, uid, user_email, "abandoned_checkout", message_id)
                send_info: dict = {}
                if send_resend_email(user_email, subject, html, send_info):
                    record_marketing_message(uid, user_email, "abandoned_checkout", {"order_id": order.get("id"), "plan_id": order_plan}, message_id, send_info.get("provider_message_id"))
                    sent_count += 1
            except Exception as user_err:
                print(f"[MARKETING] Error processing order {order.get('id')}: {user_err}")
                continue

    except Exception as e:
        print(f"[MARKETING] Error in process_abandoned_checkouts: {e}")

    return sent_count


_NON_TICKER_WORDS = frozenset({
    "EGX", "TASI", "USD", "EGP", "SAR", "AED", "QAR", "PRO", "VIP", "ARTORO",
    "RSI", "EMA", "SMA", "ATR", "MACD", "ADX", "CMF", "VWAP", "HRP", "PDF",
    "HTTP", "HTTPS", "COM", "HTML", "JSON", "NONE", "NULL", "TRUE", "FALSE",
    "BUY", "SELL", "HOLD", "FREE", "CHAT", "OPEN", "NEWS", "ONLY", "TEST",
})
_TICKER_TOKEN_RE = re.compile(r"\b([A-Z]{3,5}|\d{4})\b")


def _extract_candidate_tickers(text: str) -> List[str]:
    found: List[str] = []
    for tok in _TICKER_TOKEN_RE.findall(str(text or "").upper()):
        if tok in _NON_TICKER_WORDS or tok in found:
            continue
        if tok.isdigit() and (len(tok) != 4 or tok.startswith(("19", "20"))):
            continue
        found.append(tok)
    return found


def _fetch_user_journey_highlights(uid: str) -> Dict[str, Any]:
    """Fetch bounded personal portfolio, chat activity, and latest technical snapshots for lifecycle personalization."""
    out: Dict[str, Any] = {
        "chat_count": 0,
        "image_count": 0,
        "portfolio_positions": [],
        "total_value": 0.0,
        "top_pos_sym": None,
        "top_pos_weight_pct": 0.0,
        "top_symbols": [],
        "snapshots": [],
    }
    if not supabase or not uid:
        return out

    pos_rows: List[Dict[str, Any]] = []
    try:
        res = (
            supabase.table("positions")
            .select("symbol,quantity,entry_price,status_price")
            .eq("user_id", uid)
            .eq("status", "open")
            .limit(15)
            .execute()
        )
        pos_rows = list(res.data or [])
    except Exception:
        pos_rows = []

    weighted: List[tuple[float, str]] = []
    total_val = 0.0
    for r in pos_rows:
        sym = str(r.get("symbol") or "").upper().split(".")[0].strip()
        if not sym:
            continue
        try:
            qty = float(r.get("quantity") or 0.0)
            px = float(r.get("status_price") or r.get("entry_price") or 0.0)
        except Exception:
            qty, px = 0.0, 0.0
        val = max(0.0, qty * px)
        total_val += val
        weighted.append((val, sym))

    if weighted:
        weighted.sort(reverse=True)
        out["portfolio_positions"] = pos_rows
        out["total_value"] = round(total_val, 2)
        out["top_pos_sym"] = weighted[0][1]
        out["top_pos_weight_pct"] = round((weighted[0][0] / total_val) * 100.0, 1) if total_val > 0 else round(100.0 / len(weighted), 1)

    chat_rows: List[Dict[str, Any]] = []
    try:
        c_res = (
            supabase.table("ai_chat_messages")
            .select("content,image_url")
            .eq("user_id", uid)
            .eq("role", "user")
            .order("created_at", desc=True)
            .limit(25)
            .execute()
        )
        chat_rows = list(c_res.data or [])
    except Exception:
        chat_rows = []

    out["chat_count"] = len(chat_rows)
    out["image_count"] = sum(1 for c in chat_rows if c.get("image_url"))

    pos_syms: List[str] = []
    for _, sym in weighted:
        if sym not in pos_syms:
            pos_syms.append(sym)
    chat_syms: List[str] = []
    for c in chat_rows:
        for sym in _extract_candidate_tickers(c.get("content") or ""):
            if sym not in pos_syms and sym not in chat_syms:
                chat_syms.append(sym)
            if len(chat_syms) >= 8:
                break
        if len(chat_syms) >= 8:
            break

    query_syms = (pos_syms + chat_syms)[:10]
    seen_ind: set[str] = set()
    snaps_by_sym: Dict[str, Dict[str, Any]] = {}
    if query_syms:
        try:
            ind_res = (
                supabase.table("stock_technical_indicators")
                .select("symbol,close,change_pct,rsi_14,ema_50,date")
                .in_("symbol", query_syms)
                .order("date", desc=True)
                .limit(25)
                .execute()
            )
            for row in ind_res.data or []:
                s = str(row.get("symbol") or "").upper().split(".")[0].strip()
                if not s or s in seen_ind:
                    continue
                seen_ind.add(s)
                close_v = float(row.get("close") or 0.0)
                ema50_v = float(row.get("ema_50") or 0.0)
                snaps_by_sym[s] = {
                    "symbol": s,
                    "close": round(close_v, 2),
                    "change_pct": round(float(row.get("change_pct") or 0.0), 2),
                    "rsi_14": round(float(row.get("rsi_14") or 50.0), 1),
                    "above_ema50": bool(ema50_v > 0 and close_v >= ema50_v),
                }
        except Exception:
            seen_ind = set()
            snaps_by_sym = {}

    # Preserve verified portfolio holdings; only keep chat tokens confirmed in stock_technical_indicators
    verified_top: List[str] = list(pos_syms)
    for sym in chat_syms:
        if sym in seen_ind and sym not in verified_top:
            verified_top.append(sym)

    out["top_symbols"] = verified_top[:3]
    out["snapshots"] = [snaps_by_sym[s] for s in out["top_symbols"] if s in snaps_by_sym]

    return out


def _build_highlights_box_html(highlights: Dict[str, Any]) -> str:
    """Render a compact personalized activity & quantitative indicator box for emails."""
    snaps = highlights.get("snapshots") or []
    chat_cnt = int(highlights.get("chat_count") or 0)
    img_cnt = int(highlights.get("image_count") or 0)
    pos_cnt = len(highlights.get("portfolio_positions") or [])
    if not snaps and chat_cnt == 0 and pos_cnt == 0:
        return ""

    parts: List[str] = [
        "<div style='background:#f9fafb;border:2px solid #111827;padding:12px 14px;margin:10px 0;'>",
        "<div style='font-weight:900;font-size:14px;color:#111827;margin-bottom:6px;'>📊 ملخص نشاطك وآخر قراءات أسهمك:</div>",
    ]
    stat_bits: List[str] = []
    if chat_cnt > 0:
        stat_bits.append(f"💬 <strong>{chat_cnt}</strong> استفسارات تحليلية")
    if img_cnt > 0:
        stat_bits.append(f"📷 <strong>{img_cnt}</strong> تحليل صور (Vision AI)")
    if pos_cnt > 0:
        stat_bits.append(f"💼 <strong>{pos_cnt}</strong> أسهم مسجلة بالمحفظة")
    if stat_bits:
        parts.append(f"<div style='font-size:13px;color:#374151;margin-bottom:8px;'>{' &nbsp;|&nbsp; '.join(stat_bits)}</div>")

    if snaps:
        lines: List[str] = []
        for s in snaps[:3]:
            trend_txt = "فوق EMA50 🟢" if s.get("above_ema50") else "تحت EMA50 🟡"
            chg = float(s.get("change_pct") or 0.0)
            chg_str = f"{'+' if chg >= 0 else ''}{chg:.2f}%"
            lines.append(
                f"• <strong>{_html.escape(s['symbol'])}</strong>: إغلاق <strong>{s['close']:.2f}</strong> "
                f"({chg_str}) &nbsp;|&nbsp; RSI: <strong>{s['rsi_14']:.1f}</strong> &nbsp;|&nbsp; {trend_txt}"
            )
        parts.append(f"<div style='font-size:13px;line-height:1.75;color:#111827;'>{'<br>'.join(lines)}</div>")

    parts.append("</div>")
    return "".join(parts)


def _trial_time(value: Any) -> Optional[datetime]:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def _trial_profile(uid: str) -> Dict[str, Any]:
    result = (supabase.table("profiles").select("display_name,username,telegram_chat_id")
              .eq("id", uid).limit(1).execute())
    rows = result.data or []
    return rows[0] if rows else {}


def _trial_used_chat(trial: Dict[str, Any]) -> Optional[bool]:
    """Return None when we cannot determine whether the recipient used chat."""
    try:
        result = (supabase.table("ai_chat_messages").select("id")
                  .eq("user_id", trial["user_id"]).eq("role", "user")
                  .gte("created_at", trial["started_at"]).lt("created_at", trial["expires_at"])
                  .limit(1).execute())
        return bool(result.data)
    except Exception:
        return None


_TRIAL_STOCK_PROMPT = "حلّل سهم [اكتب اسم السهم أو رمزه] ووضح تاريخ البيانات وأقرب دعم ومقاومة ومخاطر القراءة."


def _trial_chat_url(campaign: str) -> str:
    return "/chat?" + urllib.parse.urlencode({"from": campaign, "prompt": _TRIAL_STOCK_PROMPT})


def _trial_monthly_url(campaign: str, plan: str = "pro") -> str:
    return "/pricing?" + urllib.parse.urlencode({"plan": plan, "months": 1, "from": campaign})


_TRIAL_DELIVERY_LOCK = threading.Lock()


def _dispatch_trial_email(trial: Dict[str, Any], campaign: str, email: str,
                          subject: str, greeting: str, paragraphs: List[str],
                          cta: str, target: str, pricing_url: Optional[str] = None) -> bool:
    uid = str(trial.get("user_id") or "")
    end = _trial_time(trial.get("expires_at"))
    now = datetime.now(timezone.utc)
    if not uid or not end or end <= now:
        return False
    if campaign != "trial_welcome" and not in_cairo_send_window(now):
        return False
    if campaign == "trial_expiring" and end - now > timedelta(hours=24):
        return False
    if campaign in {"trial_day1", "trial_day2"} and end - now <= timedelta(hours=24):
        return False
    return _dispatch_trial_journey_email(
        uid, campaign, end.isoformat(), email, subject, greeting, paragraphs, cta, target,
        {"trial_started_at": trial.get("started_at"), "expires_at": end.isoformat()}, pricing_url,
    )


def _trial_pre_send_block_reason(uid: str, campaign: str, email: str, metadata: dict) -> Optional[str]:
    """Revalidate after reserving the claim, as close as possible to provider dispatch."""
    try:
        if campaign == "signup_tg_trial_nudge":
            now = datetime.now(timezone.utc)
            # The account may have activated or linked Telegram while the claim
            # was being inserted. Reapply the eligibility criteria, fail closed.
            profile = (supabase.table("profiles").select("id")
                       .eq("id", uid).is_("telegram_chat_id", "null")
                       .gte("created_at", (now - timedelta(hours=24)).isoformat())
                       .lte("created_at", (now - timedelta(minutes=30)).isoformat())
                       .limit(1).execute())
            if not profile.data:
                return "signup_no_longer_eligible"
            for table, field in (("subscription_trials", "user_id"),
                                 ("subscriptions", "id"),
                                 ("local_payment_orders", "id"),
                                 ("founders_offer_members", "user_id")):
                query = supabase.table(table).select(field).eq("user_id", uid)
                if table == "local_payment_orders":
                    query = query.eq("status", "approved")
                if query.limit(1).execute().data:
                    return "signup_no_longer_eligible"
        elif campaign in {"trial_welcome", "trial_day1", "trial_day2"}:
            used = _trial_used_chat({
                "user_id": uid, "started_at": metadata.get("trial_started_at"),
                "expires_at": metadata.get("expires_at"),
            })
            if used is not (campaign == "trial_day2"):
                return "chat_usage_changed_or_unknown"

        # Leave the shared payment/opt-out reads and local clock as the last
        # checks before sending, not before potentially slower eligibility reads.
        if _trial_already_paid(uid):
            return "paid_or_unknown"
        if is_user_unsubscribed(uid, email, fail_closed=True):
            return "opted_out_or_unknown"
        now = datetime.now(timezone.utc)
        if campaign != "signup_tg_trial_nudge":
            end = _trial_time(metadata.get("expires_at"))
            if not end or end <= now:
                return "trial_expired"
            if campaign != "trial_welcome" and not in_cairo_send_window(now):
                return "outside_send_window"
            if campaign == "trial_expiring" and end - now > timedelta(hours=24):
                return "outside_trial_stage"
            if campaign in {"trial_day1", "trial_day2"} and end - now <= timedelta(hours=24):
                return "outside_trial_stage"
        return None
    except Exception:
        return "eligibility_unknown"


def _dispatch_trial_journey_email(uid: str, campaign: str, journey_key: str, email: str,
                                  subject: str, greeting: str, paragraphs: List[str], cta: str,
                                  target: str, metadata: dict, pricing_url: Optional[str] = None) -> bool:
    """Reserve a durable message before sending a trial journey email.

    The primary-key claim prevents duplicates across workers and across the
    provider's 24-hour idempotency window. Failed/uncertain/cancelled claims
    are retained; none are silently resent. Reservations conservatively
    consume the daily quota, but not the confirmed send count.
    """
    if not supabase or not RESEND_API_KEY or RESEND_API_KEY.startswith("re_placeholder") or len(RESEND_API_KEY) < 10:
        return False
    if not uid or not journey_key or not email or "@" not in email:
        return False
    message_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"egxbots:{uid}:{campaign}:{journey_key}"))
    with _TRIAL_DELIVERY_LOCK:
        try:
            if _trial_already_paid(uid) or get_daily_sent_count() >= MARKETING_DAILY_EMAIL_CAP:
                return False
            if is_user_unsubscribed(uid, email, fail_closed=True):
                return False
            now = datetime.now(timezone.utc)
            recent = (supabase.table("marketing_message_log").select("id")
                      .eq("user_id", uid).eq("message_type", campaign)
                      .gte("sent_at", (now - timedelta(days=30)).isoformat()).limit(1).execute())
            if recent.data:
                return False
            # No mail leaves when reserving its unique log entry fails.
            supabase.table("marketing_message_log").insert({
                "id": message_id, "user_id": uid, "email": email,
                "message_type": campaign, "channel": "email", "status": "pending",
                "metadata": metadata,
            }).execute()
        except Exception as exc:
            print(f"[TRIAL-LIFECYCLE] Delivery reservation skipped: {type(exc).__name__}")
            return False
        # Keep reservation + send in one process lock to enforce the local cap.
        html = _build_email_html(subject, greeting, paragraphs, cta, target, uid, email, campaign, message_id, pricing_url)
        info: dict = {"idempotency_key": f"trial/{message_id}"}
        # Payment/opt-out/eligibility can change while the durable claim is being
        # inserted. Keep the claim (no retry), but never call the provider when
        # a fresh eligibility check fails. Changes after the final read, or
        # during the provider request, still require shared transactional state
        # to eliminate fully; the provider call itself cannot be rolled back.
        reason = _trial_pre_send_block_reason(uid, campaign, email, metadata)
        if reason:
            try:
                supabase.table("marketing_message_log").update({
                    "status": "cancelled",
                    "metadata": {**metadata, "cancel_reason": reason},
                }).eq("id", message_id).execute()
            except Exception as exc:
                print(f"[TRIAL-LIFECYCLE] Cancelled claim needs reconciliation: {type(exc).__name__}")
            return False
        success = send_resend_email(email, subject, html, info)
        try:
            update = {"status": "sent" if success else "failed"}
            if info.get("provider_message_id"):
                update["provider_message_id"] = info["provider_message_id"]
            supabase.table("marketing_message_log").update(update).eq("id", message_id).execute()
        except Exception as exc:
            print(f"[TRIAL-LIFECYCLE] Delivery outcome needs reconciliation: {type(exc).__name__}")
        return success


def process_trial_expiring() -> int:
    """One daytime reminder in the final 24 hours; paid and opted-out users skip."""
    if not supabase or not in_cairo_send_window():
        return 0
    now = datetime.now(timezone.utc)
    try:
        result = (supabase.table("subscription_trials").select("user_id,started_at,expires_at")
                  .gt("expires_at", now.isoformat()).lte("expires_at", (now + timedelta(hours=24)).isoformat())
                  .order("expires_at").limit(100).execute())
    except Exception:
        return 0
    sent = 0
    for trial in result.data or []:
        try:
            uid = trial.get("user_id")
            if not uid or _trial_already_paid(uid):
                continue
            name, email = _trial_recipient(uid)
            end = _trial_time(trial.get("expires_at"))
            if end is None or not email:
                continue
            deadline = end.astimezone(_CAIRO_TZ).strftime("%d/%m/%Y %H:%M")
            campaign = "trial_expiring"
            used_chat = _trial_used_chat(trial)
            intro = f"تجربتك المجانية في Pro تنتهي في <strong>{deadline} بتوقيت القاهرة</strong>."
            renewal = "التجربة بتنتهي تلقائيًا، ومفيش خصم أو تجديد مدفوع من غير اختيارك."
            if used_chat is False:
                subject = "قبل نهاية تجربتك، جرّب تحليل سهم في ARTORO"
                paragraphs = [intro, "جهّزنا لك مسودة سؤال عن الدعم والمقاومة. اكتب اسم السهم أو رمزه وراجع السؤال قبل الإرسال.", renewal]
                cta, target = "افتح مسودة تحليل السهم", _trial_chat_url(campaign)
                pricing_url = _trial_monthly_url(campaign)
            else:
                subject = "تجربة EGX BOTS قربت تنتهي — شوف الباقات الشهرية"
                paragraphs = [intro, "لو عايز تكمّل استخدام ARTORO وتحليل الصور ومتابعة محفظتك، شوف باقة الشات الشهرية. الباقة الشاملة بتضيف تليجرام VIP. السعر ظاهر قبل الدفع عبر EasyKash.", renewal]
                cta, target = "شوف باقة الشات الشهرية", _trial_monthly_url(campaign, "chat_only")
                pricing_url = None
            if _dispatch_trial_email(trial, campaign, email, subject, f"أهلاً {name}",
                                     paragraphs, cta, target, pricing_url):
                sent += 1
        except Exception as exc:
            print(f"[TRIAL-LIFECYCLE] Expiring reminder skipped: {type(exc).__name__}")
    return sent


def process_trial_expired_winback() -> int:
    """Win back trials that ended 24-72 hours ago and were never paid.

    ``trial_expiring`` fires once, 24h *before* the end, and nothing followed it:
    a lapsed trial simply went silent even though it is the largest funnel leak.
    This campaign re-opens the conversation with the direct upgrade path
    (``/pricing?plan=pro``) and records ``trial_expired`` so a user is never
    contacted twice within 30 days.
    """
    if not supabase or not in_cairo_send_window():
        return 0

    sent_count = 0
    now = datetime.now(timezone.utc)
    window_start = (now - timedelta(hours=72)).isoformat()
    window_end = (now - timedelta(hours=24)).isoformat()

    try:
        res = (
            supabase.table("subscription_trials")
            .select("user_id, expires_at")
            .gte("expires_at", window_start)
            .lte("expires_at", window_end)
            .limit(20)
            .execute()
        )
        trials = res.data or []

        for trial in trials:
            try:
                uid = trial.get("user_id")
                if not uid:
                    continue
                if _trial_already_paid(uid):
                    continue
                if has_recent_message(uid, "trial_expired", cooldown_days=30):
                    continue

                profile_res = (
                    supabase.table("profiles")
                    .select("display_name, username, telegram_chat_id")
                    .eq("id", uid)
                    .maybe_single()
                    .execute()
                )
                profile = profile_res.data or {}
                display_name = profile.get("display_name") or profile.get("username") or "صديقنا العزيز"
                tg_chat_id = profile.get("telegram_chat_id")

                # Email costs Resend quota and 69% of all marketing emails are
                # never opened, so only write to users who opened recently.
                # Everyone else gets the free Telegram message, and we skip the
                # email lookup entirely for them.
                user_email = None
                email_ok = False
                if _recent_email_engagement(uid):
                    user_email = get_user_email(uid)
                    email_ok = bool(
                        user_email
                        and "@" in user_email
                        and not is_user_unsubscribed(uid, user_email)
                    )
                if not email_ok and not tg_chat_id:
                    continue

                pro_price, founder_tier, lock_deadline = _resolve_user_pro_offer(uid)
                highlights = _fetch_user_journey_highlights(uid)
                top_sym = (highlights.get("top_symbols") or [None])[0]
                cta_url = f"{APP_URL}/pricing?plan=pro&from=trial_expired"
                message_id = str(uuid.uuid4())
                email_sent = False
                telegram_sent = False

                if email_ok:
                    if founder_tier in (50, 100):
                        subject = f"⏰ تجربتك خلصت — سعرك كمؤسس لسه محفوظ ({pro_price} ج.م/شهر) | EGX BOTS"
                        cta_text = f"ارجع لباقة Pro بسعر المؤسسين ({pro_price} ج.م/شهر)"
                    else:
                        subject = f"⏰ تجربتك خلصت — كمّل تحليلاتك على EGX BOTS (الشاملة {pro_price} ج.م/شهر)"
                        cta_text = "ارجع لباقة Pro دلوقتي"

                    greeting = f"أهلاً {display_name} ⚡"
                    paragraphs = [
                        "فترتك التجريبية المجانية خلصت، لكن كل حاجة عملتها على حسابك لسه محفوظة: "
                        "المحفظة، قراءات الأسهم، وتنبيهاتك."
                        + (
                            f" متابعتك لسهم <strong>{_html.escape(top_sym)}</strong> مستنياك."
                            if top_sym
                            else ""
                        ),
                        "باقة Pro بترجّعلك الماسح الفني اللحظي ومساعد ARTORO وتنبيهات تليجرام — "
                        "تقدر تكمّل من نفس النقطة في أقل من دقيقة.",
                    ]
                    paragraphs.append(_build_tiers_summary_html(pro_price, founder_tier, lock_deadline))
                    html = _build_email_html(
                        subject,
                        greeting,
                        paragraphs,
                        cta_text,
                        cta_url,
                        uid,
                        user_email,
                        "trial_expired",
                        message_id,
                    )
                    send_info: dict = {}
                    if send_resend_email(user_email, subject, html, send_info):
                        email_sent = True
                        record_marketing_message(
                            uid,
                            user_email,
                            "trial_expired",
                            {
                                "expires_at": trial.get("expires_at"),
                                "top_symbol": top_sym,
                                "channel": "email",
                            },
                            message_id,
                            send_info.get("provider_message_id"),
                        )

                if tg_chat_id:
                    tg_text = (
                        "⏰ <b>تجربتك المجانية خلصت</b> — لكن حسابك وأدواتك لسه في مكانهم.\n"
                        "باقة Pro الشاملة بترجّعلك الماسح الفني ومساعد ARTORO وتنبيهات تليجرام "
                        f"(تبدأ من 100 ج.م والشاملة {pro_price} ج.م عبر EasyKash).\n"
                        f'🔗 <a href="{cta_url}">ارجع لباقة Pro دلوقتي</a>\n'
                        "<i>⚠️ أدوات تحليلية للبحث الشخصي وليست نصيحة استثمارية.</i>"
                    )
                    telegram_sent = _send_telegram_onboarding_nudge(tg_chat_id, tg_text)
                    if telegram_sent and not email_sent:
                        # Log the Telegram-only delivery so the 30-day cooldown
                        # still applies when the email attempt failed.
                        record_marketing_message(
                            uid,
                            user_email or f"tg:{tg_chat_id}",
                            "trial_expired",
                            {"expires_at": trial.get("expires_at"), "channel": "telegram"},
                            str(uuid.uuid4()),
                            None,
                            channel="telegram",
                        )

                if email_sent or telegram_sent:
                    sent_count += 1
            except Exception as trial_err:
                print(f"[MARKETING] Error in expired-trial winback for {trial.get('user_id')}: {trial_err}")
                continue
    except Exception as e:
        print(f"[MARKETING] Error in process_trial_expired_winback: {e}")

    return sent_count


def _trial_recipient(uid: str):
    profile = _trial_profile(uid)
    name = profile.get("display_name") or profile.get("username") or "صديقنا العزيز"
    return name, get_user_email(uid)


def _trial_already_paid(uid: str) -> bool:
    """Suppress trial promotions after a verified payment or current paid entitlement.

    On lookup errors, suppress promotional reminders until state is known.
    """
    if not supabase or not uid:
        return True
    try:
        payments = (supabase.table("payment_entitlement_events").select("payment_order_id")
                    .eq("user_id", uid).limit(1).execute())
        if payments.data:
            return True
        rows = (supabase.table("subscriptions").select("plan_id,status,provider,current_period_end")
                .eq("user_id", uid).eq("status", "active")
                .in_("plan_id", list(ALL_PAID_PLAN_IDS)).limit(10).execute()).data or []
        now = datetime.now(timezone.utc)
        return any(row.get("provider") != "trial" and
                   (not row.get("current_period_end") or (_trial_time(row.get("current_period_end")) or now) > now)
                   for row in rows)
    except Exception:
        return True


def process_trial_welcome() -> int:
    """One first-question nudge only while the trial is valid and still unused."""
    if not supabase:
        return 0
    now = datetime.now(timezone.utc)
    try:
        result = (supabase.table("subscription_trials").select("user_id,started_at,expires_at")
                  .gte("started_at", (now - timedelta(hours=24)).isoformat())
                  .lte("started_at", (now - timedelta(minutes=5)).isoformat())
                  .gt("expires_at", now.isoformat()).order("started_at").limit(100).execute())
    except Exception:
        return 0
    sent = 0
    for trial in result.data or []:
        try:
            uid = trial.get("user_id")
            if not uid or _trial_already_paid(uid) or _trial_used_chat(trial) is not False:
                continue
            name, email = _trial_recipient(uid)
            if _dispatch_trial_email(trial, "trial_welcome", email,
                "تجربة EGX BOTS بدأت — جرّب أول تحليل على سهم تختاره",
                f"أهلاً {name}", [
                    "تجربة Pro المجانية لمدة 3 أيام بدأت على حسابك. ابدأ بخطوة واحدة: افتح ARTORO واختار سهماً تحب تفهمه.",
                    "زر الرسالة بيفتح مسودة عن الدعم والمقاومة. بدّل اسم السهم، راجع السؤال واضغط إرسال لما تكون جاهز.",
                    "ربط تليجرام اختياري. تقدر تستخدم أدوات الموقع والتطبيق على نفس حسابك.",
                ], "افتح مسودة تحليل سهم", _trial_chat_url("trial_welcome")):
                sent += 1
        except Exception as exc:
            print(f"[TRIAL-LIFECYCLE] First-question reminder skipped: {type(exc).__name__}")
    return sent


# Scan past the first page without increasing the previous dispatch budget.
_TRIAL_NUDGE_PAGE_SIZE = 20
_TRIAL_NUDGE_MAX_PAGES = 5
_TRIAL_NUDGE_MAX_DISPATCHES = 20
_TRIAL_NUDGE_SCAN_LOCKS = {
    campaign: threading.Lock() for campaign in ("trial_day1", "trial_day2")
}
_TRIAL_NUDGE_CURSORS: dict[str, tuple[datetime, str]] = {}


def _recent_trial_nudge_claims(campaign: str, uids: List[str], now: datetime) -> set[str]:
    """Skip already claimed rows before costly eligibility/recipient reads.

    This is only an optimization. Dispatch still checks cooldowns, reserves
    the unique claim and revalidates eligibility immediately before sending.
    """
    try:
        result = (supabase.table("marketing_message_log").select("user_id")
                  .eq("message_type", campaign).in_("user_id", uids)
                  .gte("sent_at", (now - timedelta(days=30)).isoformat())
                  .limit(len(uids)).execute())
        return {str(row["user_id"]) for row in result.data or []}
    except Exception as exc:
        print(f"[TRIAL-LIFECYCLE] {campaign} batch cooldown lookup skipped: {type(exc).__name__}")
        return set()


def _process_mid_trial_email(campaign: str, min_age_hours: int, max_age_hours: int,
                             used_chat: bool, subject: str, paragraphs: List[str],
                             cta: str, target: str) -> int:
    now = datetime.now(timezone.utc)
    if not supabase or not in_cairo_send_window(now):
        return 0
    lock = _TRIAL_NUDGE_SCAN_LOCKS[campaign]
    if not lock.acquire(blocking=False):
        return 0
    try:
        return _drain_mid_trial_email(
            campaign, min_age_hours, max_age_hours, used_chat, subject, paragraphs, cta, target, now,
        )
    finally:
        lock.release()


def _drain_mid_trial_email(campaign: str, min_age_hours: int, max_age_hours: int,
                           used_chat: bool, subject: str, paragraphs: List[str],
                           cta: str, target: str, now: datetime) -> int:
    # Cursor is a per-worker scan hint, never a send ledger. The next sweep,
    # or a restart, revisits earlier rows; database claims prevent re-sends.
    cursor = _TRIAL_NUDGE_CURSORS.get(campaign)
    sent = attempts = 0
    for _ in range(_TRIAL_NUDGE_MAX_PAGES):
        try:
            query = (supabase.table("subscription_trials").select("user_id,started_at,expires_at")
                     .gt("started_at", (now - timedelta(hours=max_age_hours)).isoformat())
                     .lte("started_at", (now - timedelta(hours=min_age_hours)).isoformat())
                     .gt("expires_at", (now + timedelta(hours=24)).isoformat())
                     .order("started_at").order("user_id").limit(_TRIAL_NUDGE_PAGE_SIZE))
            if cursor is not None:
                dt, uid = cursor
                ts = dt.isoformat()
                # started_at can tie; user_id is the table primary key.
                query = query.or_(
                    f"started_at.gt.{ts},and(started_at.eq.{ts},user_id.gt.{uid})"
                )
            rows = query.execute().data or []
            keyed_rows = []
            previous = cursor
            for trial in rows:
                started = _trial_time(trial.get("started_at"))
                uid = str(uuid.UUID(str(trial.get("user_id"))))
                if started is None:
                    raise ValueError("Missing trial cursor timestamp")
                key = (started, uid)
                if previous is not None and key <= previous:
                    raise ValueError("Trial cursor did not advance")
                keyed_rows.append((key, trial))
                previous = key
        except Exception as exc:
            print(f"[TRIAL-LIFECYCLE] {campaign} lookup skipped: {type(exc).__name__}")
            return sent

        if not keyed_rows:
            _TRIAL_NUDGE_CURSORS.pop(campaign, None)
            return sent
        claimed = _recent_trial_nudge_claims(campaign, [key[1] for key, _ in keyed_rows], now)
        for cursor, trial in keyed_rows:
            uid = cursor[1]
            _TRIAL_NUDGE_CURSORS[campaign] = cursor
            try:
                if uid in claimed or _trial_already_paid(uid) or _trial_used_chat(trial) is not used_chat:
                    continue
                name, email = _trial_recipient(uid)
                if not email or "@" not in email:
                    continue
                attempts += 1
                if _dispatch_trial_email(trial, campaign, email, subject, f"أهلاً {name}", paragraphs, cta, target):
                    sent += 1
            except Exception as exc:
                print(f"[TRIAL-LIFECYCLE] {campaign} email skipped: {type(exc).__name__}")
            if attempts >= _TRIAL_NUDGE_MAX_DISPATCHES:
                return sent

        if len(rows) < _TRIAL_NUDGE_PAGE_SIZE:
            _TRIAL_NUDGE_CURSORS.pop(campaign, None)
            return sent
    return sent


def process_trial_day1() -> int:
    """Offer an editable first question while a trial still has time to run."""
    campaign = "trial_day1"
    return _process_mid_trial_email(
        campaign, 20, 36, False,
        "جرّب قراءة سهم من اختيارك قبل نهاية التجربة",
        ["اختار سهم بتتابعه واطلب من ARTORO يشرح أحدث قراءة فنية متاحة وأقرب دعم ومقاومة.",
         "في المسودة الجاهزة، بدّل اسم السهم وراجع السؤال قبل ما تبعته."],
        "افتح مسودة تحليل سهم", _trial_chat_url(campaign),
    )


def process_trial_day2() -> int:
    """Point trial users who have asked a question to the portfolio workspace."""
    campaign = "trial_day2"
    return _process_mid_trial_email(
        campaign, 36, 48, True,
        "جرّب متابعة محفظتك خلال تجربة EGX BOTS",
        ["من صفحة المحفظة تقدر تتابع توزيع الأوزان بين الأسهم اللي سجلتها.",
         "لو محفظتك لسه فاضية، ابدأ بإضافة عملية سابقة من حسابك وشوف أثرها على توزيع المحفظة."],
        "افتح صفحة محفظتك", f"/profile?from={campaign}#portfolio",
    )


def process_signup_telegram_nudge() -> int:
    """Invite recent unlinked signups without a past trial to the web trial."""
    if not supabase:
        return 0

    sent_count = 0
    now = datetime.now(timezone.utc)
    window_start = (now - timedelta(hours=24)).isoformat()
    window_end = (now - timedelta(minutes=30)).isoformat()

    try:
        res = (
            supabase.table("profiles")
            .select("id, display_name, username, created_at")
            .is_("telegram_chat_id", "null")
            .gte("created_at", window_start)
            .lte("created_at", window_end)
            .order("created_at", desc=False)
            .limit(25)
            .execute()
        )
        candidates = res.data or []
        if not candidates:
            return 0

        daily_sent = get_daily_sent_count()
        for profile in candidates:
            if daily_sent + sent_count >= MARKETING_DAILY_EMAIL_CAP:
                break
            try:
                uid = profile.get("id")
                if not uid:
                    continue

                # Never email if already sent this nudge or recent re-engagement
                if has_recent_message(uid, "signup_tg_trial_nudge", 30):
                    continue
                if has_recent_message(uid, "trial_reengagement_fix_nov25", 7):
                    continue

                # Strictly exclude users who already had a trial, subscription, approved order, or founders slot
                t_res = supabase.table("subscription_trials").select("user_id").eq("user_id", uid).limit(1).execute()
                if t_res.data:
                    continue
                s_res = supabase.table("subscriptions").select("id").eq("user_id", uid).limit(1).execute()
                if s_res.data:
                    continue
                o_res = (
                    supabase.table("local_payment_orders")
                    .select("id")
                    .eq("user_id", uid)
                    .eq("status", "approved")
                    .limit(1)
                    .execute()
                )
                if o_res.data:
                    continue
                f_res = supabase.table("founders_offer_members").select("user_id").eq("user_id", uid).limit(1).execute()
                if f_res.data:
                    continue

                user_email = get_user_email(uid)
                if not user_email or "@" not in user_email:
                    continue
                display_name = profile.get("display_name") or profile.get("username") or "صديقنا العزيز"
                campaign = "signup_tg_trial_nudge"
                subject = "حلّل سهمك مع ARTORO — تجربة Pro مجانًا 3 أيام"
                paragraphs = [
                    "لو عندك سهم بتتابعه، جرّب تسأل ARTORO عن أحدث قراءة فنية، وتاريخ البيانات، وأقرب دعم ومقاومة.",
                    "جرّب مثلًا: اكتب اسم سهم بتتابعه، واطلب شرح الدعم والمقاومة وتاريخ البيانات. مع Pro تقدر كمان تحلّل صور الشارت وتتابع محفظتك.",
                    "سجّل الدخول واختر <strong>جرّب Pro مجانًا 3 أيام</strong> لو حسابك مؤهل.",
                    "ربط تليجرام اختياري. التجربة من غير بطاقة ومن غير تجديد مدفوع تلقائي.",
                ]
                if _dispatch_trial_journey_email(
                    uid, campaign, "signup", user_email, subject, f"أهلاً {display_name}", paragraphs,
                    "ابدأ تجربة Pro المجانية لمدة 3 أيام", _trial_monthly_url(campaign),
                    {"created_at": profile.get("created_at")},
                ):
                    sent_count += 1
            except Exception as item_err:
                print(f"[MARKETING] Error sending signup_tg_trial_nudge for {profile.get('id')}: {item_err}")
                continue
    except Exception as e:
        print(f"[MARKETING] Error in process_signup_telegram_nudge: {e}")

    return sent_count


def _send_telegram_onboarding_nudge(chat_id: Any, html_text: str) -> bool:
    """Send a short non-blocking onboarding nudge via @egxbots_bot (`ARTORO_AI_BOT`). Safe no-op if unconfigured."""
    token = (os.getenv("ARTORO_AI_BOT") or "").strip()
    if not token or not chat_id:
        return False
    relay = (os.getenv("TELEGRAM_RELAY_URL") or "https://api.telegram.org").rstrip("/")
    bases = [relay, "https://api.telegram.org"] if relay != "https://api.telegram.org" else ["https://api.telegram.org"]
    payload = json.dumps({
        "chat_id": chat_id,
        "text": html_text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }).encode("utf-8")
    for base in bases:
        try:
            req = urllib.request.Request(
                f"{base}/bot{token}/sendMessage",
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if data.get("ok"):
                    return True
                error_code = data.get("error_code")
                description = str(data.get("description") or "unknown Telegram error")[:300]
                print(
                    "[MARKETING] Telegram onboarding send via "
                    f"{base} failed: HTTP {error_code or resp.status} {description}"
                )
                if error_code in (400, 403):
                    return False
        except urllib.error.HTTPError as exc:
            description = ""
            error_code = exc.code
            try:
                data = json.loads(exc.read().decode("utf-8", "replace"))
                if isinstance(data, dict):
                    error_code = data.get("error_code") or error_code
                    description = str(data.get("description") or "")[:300]
            except Exception:
                description = ""
            print(
                "[MARKETING] Telegram onboarding send via "
                f"{base} failed: HTTP {error_code} {description or exc.reason}"
            )
            # Telegram itself rejected the recipient (blocked bot, no prior
            # conversation, or unknown chat). Retrying through the direct API
            # cannot change that and only adds a long HF network timeout.
            if description and error_code in (400, 403):
                return False
        except Exception as exc:
            print(f"[MARKETING] Telegram onboarding send via {base} failed: {exc}")
    return False


def process_pro_48h_onboarding() -> int:
    """
    48-hour onboarding nudge for newly activated paid AI Chat / Pro subscribers
    (`pro`, `pro_6m`, `pro_1y`, `chat_only`, `lifetime`) whose portfolio is still empty
    (0 open positions) and who have 0 active scheduled automations.
    Guides them to upload a portfolio screenshot via Vision AI, run portfolio rotation,
    and schedule their first daily Telegram report (FRA-compliant analytical SaaS copy).
    """
    if not supabase:
        return 0

    sent_count = 0
    emails_sent = 0
    now = datetime.now(timezone.utc)
    window_start = (now - timedelta(days=14)).isoformat()
    window_end = (now - timedelta(hours=48)).isoformat()

    try:
        res = (
            supabase.table("subscriptions")
            .select("user_id, plan_id, status, created_at")
            .eq("status", "active")
            .in_("plan_id", sorted(CHAT_PRO_ONBOARDING_PLAN_IDS))
            .gte("created_at", window_start)
            .lte("created_at", window_end)
            .order("created_at", desc=True)
            .limit(25)
            .execute()
        )
        subs = res.data or []
        if not subs:
            return 0

        daily_sent = get_daily_sent_count()
        seen_uids: set = set()

        for sub in subs:
            try:
                uid = sub.get("user_id")
                if not uid or uid in seen_uids:
                    continue
                seen_uids.add(uid)

                plan_id = str(sub.get("plan_id") or "").strip().lower()
                if plan_id not in CHAT_PRO_ONBOARDING_PLAN_IDS:
                    continue

                # Idempotency: never repeat within 30 days, and skip users who already got personal concierge outreach
                if has_recent_message(uid, "pro_48h_onboarding", cooldown_days=30):
                    continue
                if has_recent_message(uid, "pro_portfolio_rotation_concierge", cooldown_days=30):
                    continue

                # Skip users who already added at least 1 open portfolio position
                pos_res = (
                    supabase.table("positions")
                    .select("id")
                    .eq("user_id", uid)
                    .eq("status", "open")
                    .limit(1)
                    .execute()
                )
                if pos_res.data:
                    continue

                # Skip users who already created at least 1 active daily automation
                auto_res = (
                    supabase.table("scheduled_chat_automations")
                    .select("id")
                    .eq("user_id", uid)
                    .eq("is_active", True)
                    .limit(1)
                    .execute()
                )
                if auto_res.data:
                    continue

                # Fetch profile (name + linked telegram_chat_id)
                profile: Dict[str, Any] = {}
                try:
                    prof_res = (
                        supabase.table("profiles")
                        .select("display_name, username, telegram_chat_id")
                        .eq("id", uid)
                        .maybe_single()
                        .execute()
                    )
                    if prof_res and isinstance(prof_res.data, dict):
                        profile = prof_res.data
                except Exception:
                    profile = {}

                display_name = profile.get("display_name") or profile.get("username") or "صديقنا العزيز"
                tg_chat_id = profile.get("telegram_chat_id")
                if not tg_chat_id:
                    try:
                        tg_res = (
                            supabase.table("telegram_vip_chat_state")
                            .select("telegram_user_id")
                            .eq("linked_user_id", uid)
                            .limit(1)
                            .execute()
                        )
                        if tg_res.data and tg_res.data[0].get("telegram_user_id"):
                            tg_chat_id = tg_res.data[0]["telegram_user_id"]
                    except Exception:
                        pass

                user_email = get_user_email(uid)
                has_email = bool(user_email and "@" in user_email)
                # Always enforce opt-out across BOTH email and Telegram (even when email is None)
                if is_user_unsubscribed(uid, user_email):
                    continue
                if not has_email and not tg_chat_id:
                    continue

                subject = "⚡ 10 ثوانٍ للاستفادة الكاملة من باقتك: سجّل محفظتك وفعّل أول تقرير يومي | EGX BOTS"
                greeting = f"أهلاً {display_name} 🚀"
                paragraphs = [
                    "مضى 48 ساعة على تفعيل باقتك في <strong>EGX BOTS</strong>، ولاحظنا أن <strong>محفظتك على المنصة لا تزال فارغة</strong> ولم تفعّل بعد أي تقرير أتمتة يومي — لذلك قد لا ترى حتى الآن إلا جزءاً بسيطاً من قوة الأدوات المتاحة في حسابك!",
                    "<strong>3 خطوات سريعة (أقل من دقيقة) تفتح لك أقصى استفادة عملية:</strong><br>"
                    "1️⃣ <strong>ارفع سكرين شوت لمحفظتك (Vision AI):</strong> افتح بوت <strong>@egxbots_bot</strong> على تليجرام (أو الشات بالموقع) وارفع صورة لمحفظتك (توضح الكميات ومتوسط التكلفة) واكتب <em>«سجّل محفظتي»</em> — سيقرأ المساعد الأسهم ويسجلها لك (حتى 15 سهماً).<br>"
                    "2️⃣ <strong>شغّل محرك تدوير المخاطر الرياضي:</strong> بعد التسجيل اكتب لـ ARTORO: <em>«راجع محفظتي واعملي خطة إدارة مخاطر وتدوير»</em> ليحسب لك تركز القطاعات ومستويات الدعم ووقف الخسارة بالأرقام.<br>"
                    "3️⃣ <strong>فعّل أول أتمتة يومية (لك حتى 5 مهام يومياً):</strong> اكتب للبوت: <em>«جدول لي كل يوم الساعة 10:30 مراجعة لأسهم محفظتي مع أقوى أسهم التجميع»</em> ليصلك التقرير تلقائياً على تليجرام دون الحاجة للجلوس أمام الشاشة.",
                ]

                message_id = str(uuid.uuid4())
                email_sent = False
                send_info: dict = {}
                can_send_email = has_email and (daily_sent + emails_sent < MARKETING_DAILY_EMAIL_CAP)
                if can_send_email:
                    html = _build_email_html(
                        subject,
                        greeting,
                        paragraphs,
                        "افتح @egxbots_bot وارفع سكرين شوت محفظتك 📷",
                        "https://t.me/egxbots_bot",
                        uid,
                        user_email,
                        "pro_48h_onboarding",
                        message_id,
                    )
                    email_sent = send_resend_email(user_email, subject, html, send_info)
                    if email_sent:
                        emails_sent += 1

                tg_sent = False
                if tg_chat_id and (email_sent or not has_email):
                    safe_tg_name = _html.escape(str(display_name))
                    tg_html = (
                        f"👋 <b>أهلاً {safe_tg_name} — نصيحة سريعة للاستفادة الكاملة من باقتك!</b>\n\n"
                        "لاحظنا إن <b>محفظتك لسه فاضية</b> وما فعّلتش أي تقرير أتمتة يومي حتى الآن. جرّب الخطوات دي في 10 ثوانٍ:\n\n"
                        "1️⃣ <b>ابعت سكرين شوت لمحفظتك هنا الآن</b> — ميزة <b>Vision AI</b> هتسجل أسهمك ومتوسطاتها تلقائياً.\n"
                        "2️⃣ بعدها اكتب: <code>راجع محفظتي واعملي خطة إدارة مخاطر وتدوير</code>.\n"
                        "3️⃣ وفعّل تقرير يومي أوتوماتيك (لك حتى 5 مهام يومياً): <code>جدول لي كل يوم 10:30 مراجعة محفظتي وأقوى أسهم التجميع</code>.\n\n"
                        f"🔗 <a href=\"{APP_URL}/portfolio\">افتح صفحة محفظتي</a> • <a href=\"{APP_URL}/scanner/technical\">رادار التجميع</a>\n"
                        "<i>⚠️ أدوات تحليلية برمجية لأغراض البحث والتعليم فقط وليست توصية استثمارية.</i>"
                    )
                    tg_sent = _send_telegram_onboarding_nudge(tg_chat_id, tg_html)

                if email_sent or tg_sent:
                    record_marketing_message(
                        uid,
                        user_email or f"tg:{tg_chat_id}",
                        "pro_48h_onboarding",
                        {
                            "plan_id": plan_id,
                            "sub_created_at": sub.get("created_at"),
                            "email_sent": email_sent,
                            "telegram_sent": tg_sent,
                        },
                        message_id,
                        send_info.get("provider_message_id"),
                        channel="email" if email_sent else "telegram",
                    )
                    sent_count += 1
            except Exception as item_err:
                print(f"[MARKETING] Error in process_pro_48h_onboarding for {sub.get('user_id')}: {item_err}")
                continue
    except Exception as e:
        print(f"[MARKETING] Error in process_pro_48h_onboarding: {e}")

    return sent_count


def process_fast_checkout_nudge_15m() -> int:
    """Fast 15m–115m recovery nudge for users who hit friction on EasyKash checkout."""
    if not supabase:
        return 0

    sent_count = 0
    emails_sent = 0
    now = datetime.now(timezone.utc)
    window_start = (now - timedelta(minutes=115)).isoformat()
    window_end = (now - timedelta(minutes=15)).isoformat()

    try:
        res = (
            supabase.table("local_payment_orders")
            .select("id, user_id, plan_id, amount_egp, created_at, status")
            .in_("status", ["pending", "submitted"])
            .gte("created_at", window_start)
            .lte("created_at", window_end)
            .order("created_at", desc=True)
            .limit(20)
            .execute()
        )
        orders = res.data or []
        if not orders:
            return 0

        daily_sent = get_daily_sent_count()
        seen_uids: set[str] = set()

        for order in orders:
            try:
                uid = order.get("user_id")
                if not uid or uid in seen_uids:
                    continue
                seen_uids.add(uid)

                sub_res = (
                    supabase.table("subscriptions")
                    .select("id")
                    .eq("user_id", uid)
                    .eq("status", "active")
                    .in_("plan_id", list(ALL_PAID_PLAN_IDS))
                    .limit(1)
                    .execute()
                )
                if sub_res.data:
                    continue

                if has_recent_message(uid, "fast_checkout_nudge_15m", cooldown_days=3):
                    continue
                if has_recent_message(uid, "abandoned_checkout", cooldown_days=3):
                    continue

                profile: Dict[str, Any] = {}
                try:
                    prof_res = (
                        supabase.table("profiles")
                        .select("display_name, username, telegram_chat_id")
                        .eq("id", uid)
                        .maybe_single()
                        .execute()
                    )
                    if prof_res and isinstance(prof_res.data, dict):
                        profile = prof_res.data
                except Exception:
                    profile = {}

                display_name = profile.get("display_name") or profile.get("username") or "صديقنا العزيز"
                tg_chat_id = profile.get("telegram_chat_id")
                user_email = get_user_email(uid)
                if is_user_unsubscribed(uid, user_email):
                    continue

                order_plan = str(order.get("plan_id") or "pro").strip().lower()
                if order_plan not in ("chat_only", "vip_only", "pro", "pro_6m", "pro_1y"):
                    order_plan = "pro"
                pro_price, founder_tier, lock_deadline = _resolve_user_pro_offer(uid)

                tg_sent = False
                if tg_chat_id:
                    safe_name = _html.escape(str(display_name))
                    tg_msg = (
                        f"💳 <b>أهلاً {safe_name} — لاحظنا عدم اكتمال محاولة الدفع عبر EasyKash منذ دقائق</b>\n\n"
                        "أحياناً يرفض البنك المحاولة الأولى إذا لم يكن <b>3D Secure</b> أو رمز الـ OTP مفعلاً. لإتمام التفعيل خلال دقيقة:\n"
                        "• اختر <b>المحفظة الإلكترونية</b> أو <b>كود فوري</b> داخل صفحة EasyKash (نفس رابط الدفع الآمن).\n"
                        "• أو أعد المحاولة بكارت مفعل عليه 3D Secure، وإذا احتجت أي مساعدة فنية راسلنا هنا مباشرة.\n\n"
                        f"🔗 <a href=\"{APP_URL}/pricing?plan={order_plan}&from=fast_nudge_tg\">استكمال الدفع الآن عبر EasyKash</a>"
                    )
                    tg_sent = _send_telegram_onboarding_nudge(tg_chat_id, tg_msg)

                email_sent = False
                send_info: dict = {}
                has_email = bool(user_email and "@" in user_email)
                if has_email and (daily_sent + emails_sent < MARKETING_DAILY_EMAIL_CAP):
                    subject = "💳 هل واجهت صعوبة في بوابة EasyKash؟ حل فوري في دقيقة | EGX BOTS"
                    greeting = f"أهلاً {display_name} 👋"
                    paragraphs = [
                        "لاحظنا أنك بدأت محاولة اشتراك عبر بوابة <strong>EasyKash</strong> منذ قليل ولم تكتمل عملية التأكيد بعد.",
                        "<strong>أسرع طرق إتمام الدفع عبر EasyKash بنجاح من أول مرة:</strong><br>"
                        "1️⃣ تأكد من تفعيل <strong>3D Secure</strong> (رسالة تأكيد البنك OTP) عند الدفع بالبطاقة.<br>"
                        "2️⃣ أو اختر من داخل نفس شاشة EasyKash الدفع عبر <strong>المحفظة الإلكترونية</strong> أو <strong>كود فوري (Fawry)</strong> — وبيتفعل حسابك فوراً بعد التأكيد.<br>"
                        "3️⃣ لو احتجت مساعدة تقنية فورية، تواصل معنا على بوت الدعم <strong>@egxbots_bot</strong>.",
                        _build_tiers_summary_html(pro_price, founder_tier, lock_deadline),
                    ]
                    message_id = str(uuid.uuid4())
                    html = _build_email_html(
                        subject,
                        greeting,
                        paragraphs,
                        "العودة لإتمام الدفع عبر EasyKash",
                        f"{APP_URL}/pricing?plan={order_plan}&from=fast_nudge",
                        uid,
                        user_email,
                        "fast_checkout_nudge_15m",
                        message_id,
                    )
                    email_sent = send_resend_email(user_email, subject, html, send_info)
                    if email_sent:
                        emails_sent += 1
                        record_marketing_message(
                            uid,
                            user_email,
                            "fast_checkout_nudge_15m",
                            {"order_id": order.get("id"), "plan_id": order_plan, "tg_sent": tg_sent},
                            message_id,
                            send_info.get("provider_message_id"),
                            channel="email",
                        )
                if not email_sent and tg_sent:
                    record_marketing_message(
                        uid,
                        user_email or f"tg:{tg_chat_id}",
                        "fast_checkout_nudge_15m",
                        {"order_id": order.get("id"), "plan_id": order_plan, "tg_sent": True},
                        str(uuid.uuid4()),
                        None,
                        channel="telegram",
                    )

                if email_sent or tg_sent:
                    sent_count += 1
            except Exception as item_err:
                print(f"[MARKETING] Error in process_fast_checkout_nudge_15m: {item_err}")
                continue
    except Exception as e:
        print(f"[MARKETING] Error in process_fast_checkout_nudge_15m query: {e}")

    return sent_count


def process_portfolio_risk_teaser(max_users: int = 8) -> int:
    """Send personalized portfolio concentration diagnostics + masked HRP diversification teaser to unpaid users with open positions."""
    if not supabase:
        return 0

    sent_count = 0
    emails_sent = 0
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()

    try:
        pos_res = (
            supabase.table("positions")
            .select("user_id,symbol,quantity,entry_price,status_price")
            .eq("status", "open")
            .limit(200)
            .execute()
        )
        rows = list(pos_res.data or [])
        if not rows:
            return 0

        by_uid: Dict[str, List[Dict[str, Any]]] = {}
        for r in rows:
            uid = r.get("user_id")
            if uid:
                by_uid.setdefault(uid, []).append(r)

        daily_sent = get_daily_sent_count()
        recent_7d_uids: set[str] = set()
        try:
            cutoff_7d = (now - timedelta(days=7)).isoformat()
            rec_res = (
                supabase.table("marketing_message_log")
                .select("user_id")
                .eq("channel", "email")
                .gte("sent_at", cutoff_7d)
                .limit(1000)
                .execute()
            )
            recent_7d_uids = {str(x["user_id"]) for x in (rec_res.data or []) if x.get("user_id")}
        except Exception:
            recent_7d_uids = set()

        for uid, u_rows in by_uid.items():
            if sent_count >= max_users or (daily_sent + emails_sent >= MARKETING_DAILY_EMAIL_CAP):
                break
            try:
                if uid in recent_7d_uids:
                    continue
                if _trial_already_paid(uid):
                    continue
                t_res = (
                    supabase.table("subscription_trials")
                    .select("user_id,expires_at")
                    .eq("user_id", uid)
                    .gte("expires_at", now_iso)
                    .limit(1)
                    .execute()
                )
                if t_res.data:
                    continue
                if has_recent_message(uid, "portfolio_risk_teaser", cooldown_days=14):
                    continue
                if has_recent_message(uid, "high_intent_winback_2026_12", cooldown_days=7):
                    continue

                display_name, user_email = _trial_recipient(uid)
                if not user_email or "@" not in user_email:
                    continue
                if is_user_unsubscribed(uid, user_email):
                    continue

                highlights = _fetch_user_journey_highlights(uid)
                top_sym = highlights.get("top_pos_sym") or (highlights.get("top_symbols") or ["محفظتك"])[0]
                top_w = float(highlights.get("top_pos_weight_pct") or 0.0)
                total_val = float(highlights.get("total_value") or 0.0)
                pos_cnt = len(u_rows)

                pro_price, founder_tier, lock_deadline = _resolve_user_pro_offer(uid)
                subject = f"📊 فحص تركز محفظتك ({pos_cnt} أسهم — الأعلى وزن {top_sym}) ومحاكاة HRP | EGX BOTS"
                greeting = f"أهلاً {display_name} 📊"

                conc_line = (
                    f"تركيز <strong>{_html.escape(str(top_sym))}</strong> يمثل حالياً <strong>{top_w:.1f}%</strong> من وزن محفظتك المسجلة"
                    if top_w > 0
                    else f"محفظتك المسجلة تضم حالياً <strong>{pos_cnt}</strong> مراكز مفتوحة (أبرزها <strong>{_html.escape(str(top_sym))}</strong>)"
                )
                val_line = f" (بقيمة مرصودة نحو <strong>{total_val:,.0f} ج.م</strong>)" if total_val > 0 else ""

                paragraphs = [
                    f"أجرينا فحصاً كمياً سريعاً لمحفظتك المسجلة على المنصة: {conc_line}{val_line}.",
                    _build_highlights_box_html(highlights)
                    or "<div style='background:#f9fafb;border:2px solid #111827;padding:12px;'>• تم رصد مستويات الدعم وEMA50 الحالية لأسهم محفظتك.</div>",
                    "🔒 <strong>تقرير محاكاة تدوير المحفظة الكمي الكامل (HRP — Weighted Distribution):</strong><br>"
                    "متاح لك فوراً مع جدول الأوزان والكميات المقترحة وتقليل التذبذب في <strong>باقة الشات الذكي (100 ج.م/شهر)</strong> "
                    f"أو <strong>الباقة الشاملة Pro ({pro_price} ج.م/شهر)</strong>.",
                    _build_tiers_summary_html(pro_price, founder_tier, lock_deadline),
                ]
                message_id = str(uuid.uuid4())
                html = _build_email_html(
                    subject,
                    greeting,
                    paragraphs,
                    "فتح محاكاة تدوير المحفظة الكاملة",
                    f"{APP_URL}/pricing?from=portfolio_risk_teaser",
                    uid,
                    user_email,
                    "portfolio_risk_teaser",
                    message_id,
                )
                send_info: dict = {}
                if send_resend_email(user_email, subject, html, send_info):
                    emails_sent += 1
                    sent_count += 1
                    record_marketing_message(
                        uid,
                        user_email,
                        "portfolio_risk_teaser",
                        {"top_symbol": top_sym, "top_weight_pct": top_w, "positions_count": pos_cnt},
                        message_id,
                        send_info.get("provider_message_id"),
                    )
            except Exception as item_err:
                print(f"[MARKETING] Error in process_portfolio_risk_teaser for {uid}: {item_err}")
                continue
    except Exception as e:
        print(f"[MARKETING] Error in process_portfolio_risk_teaser: {e}")

    return sent_count


def _run_marketing_lifecycle() -> Dict[str, Any]:
    """
    Main entry point for automated marketing lifecycle runs.
    Called on a scheduled background cadence from daily_job_scheduler.
    """
    daily_count = get_daily_sent_count()
    if daily_count >= MARKETING_DAILY_EMAIL_CAP:
        print(f"[MARKETING] Daily email cap reached ({daily_count}/{MARKETING_DAILY_EMAIL_CAP}). Skipping run.")
        return {"status": "capped", "sent_today": daily_count}

    print(f"[MARKETING] Starting marketing lifecycle run. (Sent today: {daily_count}/{MARKETING_DAILY_EMAIL_CAP})")
    send_window_open = in_cairo_send_window()
    signup_nudge = process_signup_telegram_nudge()
    pro_48h_onboarding = process_pro_48h_onboarding()
    fast_checkout = process_fast_checkout_nudge_15m()
    # Cold outreach only leaves inside the Cairo daytime window.
    abandoned = process_abandoned_checkouts() if send_window_open else 0
    welcome = process_trial_welcome()
    # Mid-trial nudges stay opt-in: measured email engagement is too low to
    # justify the Resend spend. Enable explicitly with MARKETING_TRIAL_NUDGES_ENABLED=1.
    nudges_enabled = trial_nudges_enabled()
    day1 = process_trial_day1() if nudges_enabled else 0
    day2 = process_trial_day2() if nudges_enabled else 0
    trials = process_trial_expiring()
    expired_winback = process_trial_expired_winback() if send_window_open else 0
    portfolio_teaser = process_portfolio_risk_teaser() if send_window_open else 0
    final_48h_sent = 0
    pro_micro_nps_sent = 0
    try:
        from api.user_satisfaction import process_pro_micro_nps
        pro_micro_nps_sent = process_pro_micro_nps()
    except Exception as nps_err:
        print(f"[MARKETING] Micro-NPS warning: {nps_err}")

    total_sent = (
        signup_nudge + pro_48h_onboarding + fast_checkout + abandoned + welcome + day1 + day2
        + trials + expired_winback + portfolio_teaser
    )
    print(f"[MARKETING] Lifecycle run finished. Sent: {total_sent} "
          f"(Signup TG nudge: {signup_nudge}, Pro 48h onboarding: {pro_48h_onboarding}, Fast 15m checkout: {fast_checkout}, "
          f"Abandoned: {abandoned}, Trial welcome: {welcome}, Trial day1: {day1}, Day2: {day2}, "
          f"Trials expiring: {trials}, Expired winback: {expired_winback}, Portfolio teaser: {portfolio_teaser}, "
          f"Micro-NPS: {pro_micro_nps_sent}, send_window_open: {send_window_open})")
    return {
        "status": "ok",
        "signup_tg_nudge_sent": signup_nudge,
        "pro_48h_onboarding_sent": pro_48h_onboarding,
        "fast_checkout_nudge_sent": fast_checkout,
        "abandoned_sent": abandoned,
        "trial_welcome_sent": welcome,
        "trial_day1_sent": day1,
        "trial_day2_sent": day2,
        "trials_sent": trials,
        "trial_expired_sent": expired_winback,
        "portfolio_teaser_sent": portfolio_teaser,
        "final_48h_sent": final_48h_sent,
        "pro_micro_nps_sent": pro_micro_nps_sent,
        "total_sent": total_sent,
        "sent_today": daily_count + total_sent,
    }


_LIFECYCLE_RUN_LOCK = threading.Lock()


def run_marketing_lifecycle() -> Dict[str, Any]:
    if not _LIFECYCLE_RUN_LOCK.acquire(blocking=False):
        return {"status": "already_running", "total_sent": 0}
    try:
        return _run_marketing_lifecycle()
    finally:
        _LIFECYCLE_RUN_LOCK.release()


class MarketingLifecycleEngine:
    """Class wrapper for Marketing Lifecycle operations."""
    run = staticmethod(run_marketing_lifecycle)
    send_email = staticmethod(send_resend_email)
    process_signup_telegram_nudge = staticmethod(process_signup_telegram_nudge)
    process_pro_48h_onboarding = staticmethod(process_pro_48h_onboarding)
    process_fast_checkout_nudge_15m = staticmethod(process_fast_checkout_nudge_15m)
    process_portfolio_risk_teaser = staticmethod(process_portfolio_risk_teaser)
    process_abandoned = staticmethod(process_abandoned_checkouts)
    process_trial_welcome = staticmethod(process_trial_welcome)
    process_trial_day1 = staticmethod(process_trial_day1)
    process_trial_day2 = staticmethod(process_trial_day2)
    process_trials = staticmethod(process_trial_expiring)
    process_trial_expired_winback = staticmethod(process_trial_expired_winback)

