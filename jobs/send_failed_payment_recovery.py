"""send_failed_payment_recovery.py — Empathetic Outreach for Failed/Abandoned Checkouts.

Reaches out to users who experienced failed or incomplete checkout attempts on EasyKash:
1. Via Telegram (if telegram_chat_id is available).
2. Via Resend Email.

Helps resolve bank declines / 3D Secure / card errors inside EasyKash-only payment flows,
reminds of the 3-tier pricing options (chat_only 100 EGP, vip_only 100 EGP, Pro Full Bundle 150 EGP,
with 50/100 EGP Founders protection), and adheres strictly to FRA SaaS compliance.
"""
from __future__ import annotations

import os
import sys
sys.stdout.reconfigure(encoding="utf-8")
import html
import requests
from datetime import datetime, timezone, timedelta
import time
from typing import Dict, Any, List, Optional

sys.path.insert(0, os.getcwd())

from api.stock_ai import _init_supabase, supabase
from api.marketing_lifecycle import (
    send_resend_email,
    _build_email_html,
    record_marketing_message,
    is_user_unsubscribed,
    has_recent_message,
    _resolve_user_pro_offer,
    APP_URL,
)

TELEGRAM_SUPPORT_URL = "https://t.me/egxbots_bot"
PRICING_CHECKOUT_URL = f"{APP_URL}/pricing"

# Only chase checkouts that are recent enough to still be actionable, and never
# repeat the same nudge within a week.
CHECKOUT_LOOKBACK_DAYS = 14
RECOVERY_COOLDOWN_DAYS = 7


def _founder_window_end(user_id: str) -> Optional[str]:
    """Last date the user's grandfathered price is still honoured."""
    try:
        from api.payment_common import GRANDFATHER_GRACE_DAYS

        sub = (
            supabase.table("subscriptions")
            .select("current_period_end")
            .eq("user_id", user_id)
            .order("current_period_end", desc=True)
            .limit(1)
            .execute()
        )
        raw = ((sub.data or [None])[0] or {}).get("current_period_end")
        if not raw:
            return None
        end_dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if end_dt.tzinfo is None:
            end_dt = end_dt.replace(tzinfo=timezone.utc)
        return (end_dt + timedelta(days=GRANDFATHER_GRACE_DAYS)).date().isoformat()
    except Exception:
        return None


def send_failed_payment_telegram(
    chat_id: str | int,
    display_name: str,
    founder_price: Optional[int] = None,
    window_end: Optional[str] = None,
) -> bool:
    """Sends a friendly EasyKash-only recovery message to the user's Telegram."""
    token = os.getenv("ARTORO_AI_BOT") or os.getenv("SUPPORT_BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        return False

    relay_url = (os.getenv("TELEGRAM_RELAY_URL", "https://api.telegram.org")).rstrip("/")
    clean_name = html.escape(display_name or "المستثمر")

    if founder_price in (50, 100) and window_end:
        founder_line = (
            f"• 👑 <b>الباقة الشاملة Pro:</b> {founder_price} ج.م/شهر بسعرك المحفوظ كمؤسس "
            f"لحد <b>{window_end}</b> (بدلاً من 150 ج.م/شهر)\n"
        )
    else:
        founder_line = "• 👑 <b>الباقة الشاملة Pro:</b> 150 ج.م/شهر\n"

    text = (
        f"أهلاً بك يا <b>{clean_name}</b> 👋\n\n"
        "لاحظنا أن محاولة الدفع الأخيرة عبر بوابة <b>EasyKash</b> على الموقع لم تكتمل 💳\n\n"
        "لو واجهتك رسالة رفض من البنك أو تأخر كود التفعيل، جرب هذه الخطوات السريعة:\n"
        "1️⃣ تأكد من تفعيل الشراء أونلاين و<b>3D Secure</b> على بطاقتك البنكية (خاصة البطاقات الدولية من السعودية والدول العربية).\n"
        "2️⃣ أو اختر وسيلة دفع أخرى <b>داخل بوابة EasyKash نفسها</b> (المحافظ الإلكترونية أو كود فوري).\n\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "📌 <b>الباقات المتاحة الآن عبر الموقع:</b>\n"
        "• 🤖 <b>الشات الذكي فقط:</b> 100 ج.م/شهر\n"
        "• 📡 <b>تليجرام VIP فقط:</b> 100 ج.م/شهر\n"
        f"{founder_line}\n"
        "لو محتاج مساعدة فنية في إتمام العملية، راسلنا مباشرة عبر البوت وسنساعدك فوراً.\n"
        "⚠️ <i>المنصة أدوات تحليل فني وإحصائي (SaaS) لأغراض البحث الشخصي فقط.</i>"
    )

    buttons = [
        [{"text": "💳 إعادة المحاولة عبر بوابة EasyKash", "url": PRICING_CHECKOUT_URL}],
        [{"text": "💬 تواصل مع الدعم الفني", "url": TELEGRAM_SUPPORT_URL}],
    ]

    try:
        url = f"{relay_url}/bot{token}/sendMessage"
        resp = requests.post(
            url,
            json={
                "chat_id": str(chat_id),
                "text": text,
                "parse_mode": "HTML",
                "reply_markup": {"inline_keyboard": buttons},
            },
            timeout=10,
        )
        return bool(resp.status_code == 200 and resp.json().get("ok"))
    except Exception as exc:
        print(f"[RECOVERY] Telegram dispatch error to {chat_id}: {exc}")
        return False


def send_failed_payment_email(user_id: str, email: str, display_name: str) -> bool:
    """Sends an empathetic EasyKash-only outreach email via Resend."""
    if is_user_unsubscribed(user_id, email):
        return False

    pro_price, founder_tier, lock_deadline = _resolve_user_pro_offer(user_id)
    window_end = lock_deadline or (_founder_window_end(user_id) if founder_tier in (50, 100) else None)
    if founder_tier in (50, 100) and window_end:
        founder_note = (
            f" (وسعرك المحفوظ كمؤسس هو <strong>{founder_tier} ج.م/شهر</strong> "
            f"لحد <strong>{window_end}</strong> على الباقة الشاملة)"
        )
    elif founder_tier in (50, 100):
        founder_note = f" (وسعرك المحفوظ كمؤسس هو <strong>{founder_tier} ج.م/شهر</strong> على الباقة الشاملة)"
    else:
        founder_note = ""

    clean_name = display_name or "المستثمر"
    subject = f"واجهت مشكلة في الدفع عبر EasyKash يا {clean_name}؟ إليك الحل السريع 💳"
    greeting = f"أهلاً {clean_name} 👋"

    paragraphs = [
        "لاحظنا أن محاولتك الأخيرة لإتمام الاشتراك عبر بوابة <strong>EasyKash</strong> على منصة EGX BOTS لم تكتمل بنجاح.",
        "لتفادي أي تعثر تقني عند إعادة المحاولة عبر <strong>EasyKash</strong>:<br/>"
        "• تأكد من تفعيل خدمة الشراء أونلاين و<strong>3D Secure</strong> على البطاقة البنكية (وخاصة البطاقات الدولية في السعودية والإمارات والدول العربية).<br/>"
        "• أو يمكنك اختيار وسيلة دفع أخرى <strong>داخل بوابة EasyKash نفسها</strong> مثل المحافظ الإلكترونية أو الدفع النقدي عبر فوري.",
        "<strong>الباقات المتاحة الآن لاختيارك:</strong><br/>"
        "• 🤖 <strong>باقة الشات الذكي فقط:</strong> 100 ج.م/شهر (350 رسالة تحليلية + Vision AI + محفظة 15 سهماً + 5 مهام مجدولة).<br/>"
        "• 📡 <strong>باقة تليجرام VIP فقط:</strong> 100 ج.م/شهر (قنوات التنبيهات الفنية للبورصة المصرية EGX والسعودية TASI + بيانات الموقع الفورية).<br/>"
        f"• 👑 <strong>الباقة الشاملة Pro:</strong> {pro_price} ج.م/شهر (تجمع الشات الذكي وقنوات VIP معاً{founder_note}؛ والأسعار العادية 150 ج.م شهرياً مع حفظ 50 / 100 ج.م للمؤسسين).",
        f"إذا استمرت أي مشكلة، راسلنا فوراً عبر الدعم الفني على تليجرام (<a href='{TELEGRAM_SUPPORT_URL}' style='color:#2563eb;font-weight:bold;'>@egxbots_bot</a>) لمتابعة طلبك حتى يتم التفعيل.",
    ]

    cta_text = "💳 إعادة المحاولة عبر بوابة EasyKash"
    cta_url = PRICING_CHECKOUT_URL

    html_content = _build_email_html(
        headline=subject,
        greeting=greeting,
        content_paragraphs=paragraphs,
        cta_text=cta_text,
        cta_url=cta_url,
        user_id=user_id,
        email=email,
        campaign="failed_payment_recovery",
    )

    send_meta: Dict[str, Any] = {}
    if send_resend_email(email, subject, html_content, out=send_meta):
        record_marketing_message(
            user_id=user_id,
            email=email,
            message_type="failed_payment_recovery",
            metadata={"channel": "email", "campaign": "failed_payment_support_easykash"},
            provider_message_id=send_meta.get("provider_message_id"),
        )
        return True
    return False


def get_failed_checkout_targets() -> List[Dict[str, Any]]:
    """Returns unique users with recent failed/abandoned EasyKash checkouts.

    Bounded on purpose: an order older than two weeks is no longer an abandoned
    checkout, it is history. Chasing it looks like spam and hurts deliverability.
    """
    _init_supabase()
    cutoff = (datetime.now(timezone.utc) - timedelta(days=CHECKOUT_LOOKBACK_DAYS)).isoformat()
    orders = (
        supabase.table("local_payment_orders")
        .select("id, user_id, amount_egp, status, created_at, provider")
        .eq("provider", "easykash")
        .in_("status", ["pending", "submitted", "failed", "expired"])
        .gte("created_at", cutoff)
        .order("created_at", desc=True)
        .limit(200)
        .execute()
    )

    rows = orders.data or []
    latest_order_by_uid: Dict[str, str] = {}
    for o in rows:
        u_id = o.get("user_id")
        if u_id and u_id not in latest_order_by_uid:
            latest_order_by_uid[u_id] = str(o.get("created_at") or "")
    user_ids = list(latest_order_by_uid.keys())
    targets = []

    for uid in user_ids:
        # Anyone who already has access does not need a payment-rescue message.
        sub_res = (
            supabase.table("subscriptions")
            .select("status,current_period_end")
            .eq("user_id", uid)
            .in_("status", ["active", "trialing"])
            .limit(1)
            .execute()
        )
        if sub_res.data:
            continue

        # Only skip if an approved order landed AFTER the failed/abandoned checkout
        # (never skip returning/lapsed founders because of last month's invoice).
        app_q = (
            supabase.table("local_payment_orders")
            .select("id")
            .eq("user_id", uid)
            .eq("status", "approved")
        )
        latest_failed_at = latest_order_by_uid.get(uid) or ""
        if latest_failed_at:
            app_q = app_q.gt("created_at", latest_failed_at)
        approved = app_q.limit(1).execute()
        if approved.data:
            continue

        email = ""
        name = "المستثمر"
        try:
            u = supabase.auth.admin.get_user_by_id(uid)
            if u and getattr(u, "user", None):
                email = u.user.email or ""
                name = (
                    (u.user.user_metadata or {}).get("full_name")
                    or (u.user.user_metadata or {}).get("name")
                    or name
                )
        except Exception:
            pass

        prof_res = (
            supabase.table("profiles")
            .select("id, display_name, username, telegram_chat_id, whatsapp_number")
            .eq("id", uid)
            .limit(1)
            .execute()
        )
        p = prof_res.data[0] if prof_res.data else {}
        if p.get("display_name") or p.get("username"):
            name = p.get("display_name") or p.get("username") or name

        if email and "test" not in email.lower() and email != "egxbots@gmail.com":
            targets.append({
                "user_id": uid,
                "email": email,
                "name": name,
                "telegram_chat_id": p.get("telegram_chat_id"),
                "whatsapp_number": p.get("whatsapp_number"),
            })

    return targets


def dispatch_failed_payment_recovery_for_user(user_id: str) -> Dict[str, Any]:
    """Triggers empathetic outreach for a specific user whose payment failed or was incomplete."""
    _init_supabase()
    # One nudge per week, and avoid double-emailing right after abandoned_checkout.
    if has_recent_message(user_id, "failed_payment_recovery", cooldown_days=RECOVERY_COOLDOWN_DAYS):
        return {"ok": True, "skipped": "cooldown"}
    if has_recent_message(user_id, "abandoned_checkout", cooldown_days=3):
        return {"ok": True, "skipped": "abandoned_checkout_cooldown"}

    # Check if user has already become active Pro
    sub_res = (
        supabase.table("subscriptions")
        .select("id")
        .eq("user_id", user_id)
        .in_("status", ["active", "trialing"])
        .limit(1)
        .execute()
    )
    if sub_res.data and len(sub_res.data) > 0:
        return {"ok": True, "skipped": "already_pro"}

    email = ""
    name = "المستثمر"
    try:
        u = supabase.auth.admin.get_user_by_id(user_id)
        if u and getattr(u, "user", None):
            email = u.user.email or ""
            name = (
                (u.user.user_metadata or {}).get("full_name")
                or (u.user.user_metadata or {}).get("name")
                or name
            )
    except Exception:
        pass

    prof_res = (
        supabase.table("profiles")
        .select("id, display_name, username, telegram_chat_id, whatsapp_number")
        .eq("id", user_id)
        .limit(1)
        .execute()
    )
    p = prof_res.data[0] if prof_res.data else {}
    if p.get("display_name") or p.get("username"):
        name = p.get("display_name") or p.get("username") or name

    tg_sent = False
    if p.get("telegram_chat_id"):
        _, founder_tier, lock_deadline = _resolve_user_pro_offer(user_id)
        window_end = lock_deadline or (_founder_window_end(user_id) if founder_tier in (50, 100) else None)
        tg_sent = send_failed_payment_telegram(
            p["telegram_chat_id"],
            name,
            founder_price=founder_tier if founder_tier in (50, 100) else None,
            window_end=window_end,
        )

    email_sent = False
    if email and "@" in email and "test" not in email.lower() and email != "egxbots@gmail.com":
        email_sent = send_failed_payment_email(user_id, email, name)

    return {
        "ok": True,
        "telegram_sent": tg_sent,
        "email_sent": email_sent,
        "email": email,
        "name": name,
    }


def dispatch_to_all_failed_targets() -> Dict[str, Any]:
    """Dispatches the empathetic recovery outreach to all eligible failed-checkout targets."""
    targets = get_failed_checkout_targets()
    print(f"Starting failed-checkout empathetic outreach to {len(targets)} users...")
    stats = {"total": len(targets), "emails_sent": 0, "telegrams_sent": 0, "skipped": 0, "failed": 0}

    for t in targets:
        uid = t["user_id"]
        res = dispatch_failed_payment_recovery_for_user(uid)
        if res.get("skipped"):
            stats["skipped"] += 1
            print(f"⏩ {t['email']}: Skipped ({res['skipped']})")
        else:
            e_ok = res.get("email_sent", False)
            tg_ok = res.get("telegram_sent", False)
            if e_ok:
                stats["emails_sent"] += 1
            if tg_ok:
                stats["telegrams_sent"] += 1
            print(f"✅ {t['email']}: Email={'SENT' if e_ok else 'NO'} | TG={'SENT' if tg_ok else 'NO'}")
            time.sleep(0.5)

    print(f"\nCompleted! Stats: {stats}")
    return stats


def run_recovery_outreach() -> Dict[str, Any]:
    """Scheduler entrypoint: bounded, cooldown-guarded abandoned-checkout outreach."""
    try:
        return dispatch_to_all_failed_targets()
    except Exception as exc:  # noqa: BLE001
        print(f"[RECOVERY] run_recovery_outreach failed: {exc}")
        return {"error": str(exc)[:300]}


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Failed Checkout Outreach Dispatcher")
    parser.add_argument("--send", action="store_true", help="Send outreach to all failed checkout targets")
    args = parser.parse_args()

    targets = get_failed_checkout_targets()
    print(f"Found {len(targets)} eligible failed-checkout targets:")
    for t in targets:
        print(f"- {t['email']} | Name: {t['name']} | TG: {t['telegram_chat_id']} | WA: {t['whatsapp_number']}")

    if args.send:
        print("\n🚀 Executing outreach dispatch...")
        dispatch_to_all_failed_targets()
    else:
        print("\nℹ️ Dry-run preview only. Pass --send to execute dispatch.")
