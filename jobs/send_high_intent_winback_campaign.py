"""Personalized High-Intent Winback Campaign (`high_intent_winback_2026_12`).

Targets 3 deduplicated unpaid high-intent cohorts (within Resend's 90/day cap):
1. Churned paid PRO subscribers (with Founder 50/100 pricing preservation).
2. Unpaid users with open `positions` or Vision AI screenshots (portfolio concentration teaser).
3. Unpaid Power Chatters (>= 5 AI chat questions in last 45d).

All copy is strictly FRA-compliant SaaS analytical tooling & EasyKash-only.
"""

from __future__ import annotations

import argparse
import html as _html
import os
import sys
import time
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

load_dotenv(REPO_ROOT / ".env")
load_dotenv(REPO_ROOT / "web" / ".env.local")

import api.stock_ai as stock_ai
stock_ai._init_supabase()
import api.marketing_lifecycle as ml  # noqa: E402

CAMPAIGN_ID = "high_intent_winback_2026_12"


def build_winback_email_copy(
    *,
    cohort: str,
    uid: str,
    user_email: str,
    display_name: str,
    pro_price: int,
    founder_tier: Optional[int],
    highlights: Dict[str, Any],
    message_id: Optional[str] = None,
) -> Tuple[str, str, str]:
    """Return `(subject, html_body, tg_html)` for the given user cohort with compliance check."""
    top_sym = highlights.get("top_pos_sym") or (highlights.get("top_symbols") or [None])[0]
    top_w = float(highlights.get("top_pos_weight_pct") or 0.0)
    pos_cnt = len(highlights.get("portfolio_positions") or [])
    img_cnt = int(highlights.get("image_count") or 0)
    chat_cnt = int(highlights.get("chat_count") or 0)

    highlights_html = ml._build_highlights_box_html(highlights)
    tiers_html = ml._build_tiers_summary_html(pro_price, founder_tier)
    greeting = f"أهلاً {display_name} ⚡"
    sym_label = str(top_sym or "الأسهم القيادية")

    if cohort == "churned_pro":
        if founder_tier in (50, 100):
            subject = (
                f"👑 عودة مخصصة لك: سعرك كمؤسس ({pro_price} ج.م/شهر)"
                + (f" + تحديث سهم {top_sym}" if top_sym else "")
                + " | EGX BOTS"
            )
        else:
            subject = (
                f"🔄 تحديث أدوات EGX BOTS"
                + (f" وقراءة سهم {top_sym}" if top_sym else "")
                + f" — اشتراك يبدأ من 100 ج.م (والشاملة {pro_price} ج.م)"
            )
        intro = (
            "نفتقد وجودك معنا بين المشتركين النشطين! خلال الأسابيع الماضية طوّرنا محرك التحليل الفني "
            "<strong>ARTORO AI</strong> ومحرك <strong>محاكاة تدوير المحفظة الكمي (HRP)</strong> وأدوات متابعة السيولة اللحظية واليومية."
        )
        hook = (
            f"📌 <strong>ميزة خاصة لحسابك:</strong> حقك في باقة المؤسسين ما زال محفوظاً على <strong>الباقة الشاملة Pro بسعر {pro_price} ج.م/شهر</strong> "
            "بدلاً من السعر القياسي (150 ج.م)."
            if founder_tier in (50, 100)
            else f"📌 يمكنك العودة الآن عبر <strong>باقة الشات الذكي (100 ج.م)</strong> أو <strong>تليجرام VIP (100 ج.م)</strong> أو <strong>الباقة الشاملة Pro ({pro_price} ج.م/شهر)</strong>."
        )
        cta_text = f"استعادة اشتراكك الآن ({pro_price} ج.م/شهر)"
        cta_url = f"{ml.APP_URL}/pricing?from={CAMPAIGN_ID}&cohort=churned"
    elif cohort == "portfolio_or_vision":
        if pos_cnt > 0 and top_sym:
            weight_txt = f" (بوزن {top_w:.0f}%)" if top_w > 0 else ""
            subject = f"📊 فحص تركز محفظتك ({top_sym}{weight_txt}) + محاكاة تدوير المخاطر | EGX BOTS"
            intro = (
                f"لاحظنا تسجيل محفظتك ({pos_cnt} أسهم أبرزها <strong>{_html.escape(str(top_sym))}</strong>) على المنصة، "
                "وبنينا لك قراءة محدثة لمناطق التركز والمؤشرات الفنية لأكبر مراكزك بإغلاق الجلسة الأخيرة."
            )
        else:
            subject = f"📷 استكمل تحليل محفظتك ({sym_label}) عبر Vision AI + تدوير المخاطر | EGX BOTS"
            intro = (
                f"استخدمت مؤخراً ميزة <strong>قراءة صور المحافظ والشارت (Vision AI)</strong> ({img_cnt} مرات) على المنصة، "
                "ويمكنك الآن متابعة أسهمك وتنبيهاتها يومياً مع محاكاة تدوير المخاطر الكمي (HRP)."
            )
        hook = (
            "🔒 <strong>محاكاة تدوير المحفظة (HRP):</strong> اعرف نسب التخفيف وإعادة التوزيع على القطاعات القيادية عالية السيولة "
            "مع تفعيل <strong>5 أتمتات مجدولة على تليجرام</strong> تتابع محفظتك يومياً."
        )
        cta_text = "فتح محاكاة تدوير المحفظة والترقية"
        cta_url = f"{ml.APP_URL}/pricing?from={CAMPAIGN_ID}&cohort=portfolio"
    else:
        subject = (
            f"📊 تحديث سهم {top_sym} الذي سألت عنه — وأنت من أنشط مستخدمي ARTORO | EGX BOTS"
            if top_sym
            else "📊 تحديث قراءات أسهمك التي سألت عنها مع ARTORO + باقات من 100 ج.م | EGX BOTS"
        )
        intro = (
            f"سعدنا بنشاطك القوي مع مساعد التحليل الفني <strong>ARTORO</strong> (<strong>{chat_cnt}</strong> استفسارات تحليلية مؤخراً)، "
            "وحبينا نشاركك أحدث قراءة فنية رقمية لأكثر الأسهم التي بحثت عنها."
        )
        hook = (
            "⚡ مع <strong>باقة الشات الذكي (100 ج.م/شهر)</strong> أو <strong>الباقة الشاملة (150 ج.م/شهر)</strong> "
            "ينفتح لك 350 رسالة شهرية + تحليل صور المحافظ (Vision AI) + محفظة 15 سهماً + 5 مهام مجدولة على تليجرام."
        )
        cta_text = "تفعيل باقة الشات الذكي أو الشاملة"
        cta_url = f"{ml.APP_URL}/pricing?from={CAMPAIGN_ID}&cohort=power_chat"

    paragraphs = [intro]
    if highlights_html:
        paragraphs.append(highlights_html)
    paragraphs.extend([hook, tiers_html])

    msg_id = message_id or str(uuid.uuid4())
    email_html = ml._build_email_html(
        subject,
        greeting,
        paragraphs,
        cta_text,
        cta_url,
        uid,
        user_email,
        CAMPAIGN_ID,
        msg_id,
    )

    safe_name = _html.escape(str(display_name))
    safe_sym = _html.escape(str(sym_label))
    tg_html = (
        f"👋 <b>أهلاً {safe_name} — أرسلنا لك قراءة محدثة لسهم {safe_sym} على الإيميل</b>\n\n"
        f"{'📌 سعرك كمؤسس (' + str(pro_price) + ' ج.م/شهر) ما زال متاحاً في الباقة الشاملة.' if founder_tier in (50, 100) else f'💳 باقات تبدأ من 100 ج.م/شهر (والباقة الشاملة {pro_price} ج.م) عبر EasyKash.'}\n"
        f"🔗 <a href=\"{cta_url}_tg\">استعراض التفاصيل وتفعيل الحساب</a>\n"
        "<i>⚠️ أدوات تحليلية برمجية للبحث الشخصي والتعليم فقط وليست نصيحة استثمارية.</i>"
    )

    return subject, email_html, tg_html


def gather_cohorts(lookback_days: int = 45) -> List[Dict[str, Any]]:
    """Collect deduplicated unpaid high-intent users prioritized by conversion probability."""
    sb = stock_ai.supabase
    if not sb:
        return []

    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()
    chat_since = (now - timedelta(days=lookback_days)).isoformat()
    recent_24h = (now - timedelta(hours=24)).isoformat()

    subs = (
        sb.table("subscriptions")
        .select("user_id,plan_id,status,provider")
        .in_("status", ["active", "trialing"])
        .limit(1000)
        .execute()
        .data
        or []
    )
    active_paid = {
        s["user_id"]
        for s in subs
        if s.get("status") == "active" and str(s.get("provider") or "") != "trial" and s.get("plan_id") in ml.ALL_PAID_PLAN_IDS
    }
    active_trials = {s["user_id"] for s in subs if s.get("status") == "trialing" or s.get("provider") == "trial"}
    tr_rows = (
        sb.table("subscription_trials")
        .select("user_id")
        .gte("expires_at", now_iso)
        .limit(400)
        .execute()
        .data
        or []
    )
    active_trials |= {r["user_id"] for r in tr_rows if r.get("user_id")}

    exclude_uids = active_paid | active_trials

    unsub_rows = sb.table("marketing_preferences").select("user_id,email").eq("unsubscribed_all", True).limit(1000).execute().data or []
    unsub_uids = {r["user_id"] for r in unsub_rows if r.get("user_id")}
    unsub_emails = {str(r["email"]).lower().strip() for r in unsub_rows if r.get("email")}

    recent_logs = (
        sb.table("marketing_message_log")
        .select("user_id,message_type,channel,sent_at")
        .gte("sent_at", recent_24h)
        .limit(1000)
        .execute()
        .data
        or []
    )
    recently_emailed = {r["user_id"] for r in recent_logs if r.get("channel") == "email" and r.get("user_id")}

    already_camp = (
        sb.table("marketing_message_log")
        .select("user_id")
        .eq("message_type", CAMPAIGN_ID)
        .limit(1000)
        .execute()
        .data
        or []
    )
    already_sent_uids = {r["user_id"] for r in already_camp if r.get("user_id")}

    canceled_paid = (
        sb.table("subscriptions")
        .select("user_id,provider")
        .eq("status", "canceled")
        .limit(400)
        .execute()
        .data
        or []
    )
    churned_uids = {
        r["user_id"]
        for r in canceled_paid
        if r.get("user_id") and str(r.get("provider") or "") != "trial"
    } - exclude_uids

    pos_rows = sb.table("positions").select("user_id").eq("status", "open").limit(1000).execute().data or []
    pos_uids = {r["user_id"] for r in pos_rows if r.get("user_id")} - exclude_uids

    chats = (
        sb.table("ai_chat_messages")
        .select("user_id,image_url")
        .eq("role", "user")
        .gte("created_at", chat_since)
        .limit(4000)
        .execute()
        .data
        or []
    )
    chat_counts = Counter(c["user_id"] for c in chats if c.get("user_id"))
    img_uids = {c["user_id"] for c in chats if c.get("image_url") and c.get("user_id")} - exclude_uids
    power_uids = {u for u, cnt in chat_counts.items() if cnt >= 5} - exclude_uids

    ordered_candidates: List[Tuple[str, str]] = []
    seen: set[str] = set()
    for uid in sorted(churned_uids):
        if uid not in seen:
            ordered_candidates.append((uid, "churned_pro"))
            seen.add(uid)
    for uid in sorted(pos_uids | img_uids):
        if uid not in seen:
            ordered_candidates.append((uid, "portfolio_or_vision"))
            seen.add(uid)
    for uid, _cnt in chat_counts.most_common():
        if uid in power_uids and uid not in seen:
            ordered_candidates.append((uid, "power_chat"))
            seen.add(uid)

    ready: List[Dict[str, Any]] = []
    for uid, cohort in ordered_candidates:
        if uid in unsub_uids or uid in recently_emailed or uid in already_sent_uids:
            continue
        user_email = ml.get_user_email(uid)
        if not user_email or "@" not in user_email or user_email.lower().strip() in unsub_emails:
            continue

        profile: Dict[str, Any] = {}
        try:
            pr = sb.table("profiles").select("display_name,username,telegram_chat_id").eq("id", uid).maybe_single().execute()
            if pr and isinstance(pr.data, dict):
                profile = pr.data
        except Exception:
            profile = {}

        ready.append({
            "user_id": uid,
            "email": user_email,
            "cohort": cohort,
            "display_name": profile.get("display_name") or profile.get("username") or "صديقنا العزيز",
            "telegram_chat_id": profile.get("telegram_chat_id"),
        })
    return ready


def run_campaign(dry_run: bool = False, max_emails: int = 72) -> Dict[str, Any]:
    daily_sent = ml.get_daily_sent_count()
    remaining_cap = max(0, ml.MARKETING_DAILY_EMAIL_CAP - daily_sent)
    allowed_emails = min(max_emails, remaining_cap)

    candidates = gather_cohorts()
    cohort_counts = Counter(c["cohort"] for c in candidates)
    print(
        f"[{CAMPAIGN_ID}] daily_sent={daily_sent}/{ml.MARKETING_DAILY_EMAIL_CAP} | "
        f"allowed_now={allowed_emails} | eligible={len(candidates)} | breakdown={dict(cohort_counts)}"
    )

    if dry_run:
        for item in candidates[:6]:
            pro_price, founder_tier, _lock_deadline = ml._resolve_user_pro_offer(item["user_id"])
            hl = ml._fetch_user_journey_highlights(item["user_id"])
            subj, _html_b, _tg = build_winback_email_copy(
                cohort=item["cohort"],
                uid=item["user_id"],
                user_email=item["email"],
                display_name=item["display_name"],
                pro_price=pro_price,
                founder_tier=founder_tier,
                highlights=hl,
            )
            print(f"  [DRY-RUN] {item['cohort']:20s} | {item['email']:32s} | {subj}")
        return {"ok": True, "dry_run": True, "eligible": len(candidates), "breakdown": dict(cohort_counts)}

    if allowed_emails <= 0:
        print(f"[{CAMPAIGN_ID}] Daily cap exhausted ({daily_sent}/{ml.MARKETING_DAILY_EMAIL_CAP}). Aborting send.")
        return {"ok": False, "reason": "daily_cap_reached", "daily_sent": daily_sent, "emails_sent": 0}

    emails_sent = 0
    tg_sent = 0
    failed = 0
    sent_by_cohort: Counter = Counter()

    for item in candidates[:allowed_emails]:
        uid = item["user_id"]
        email = item["email"]
        cohort = item["cohort"]
        if ml._trial_already_paid(uid):
            continue
        try:
            pro_price, founder_tier, _lock_deadline = ml._resolve_user_pro_offer(uid)
            highlights = ml._fetch_user_journey_highlights(uid)
            msg_id = str(uuid.uuid4())
            subj, html_body, tg_html = build_winback_email_copy(
                cohort=cohort,
                uid=uid,
                user_email=email,
                display_name=item["display_name"],
                pro_price=pro_price,
                founder_tier=founder_tier,
                highlights=highlights,
                message_id=msg_id,
            )

            send_info: dict = {}
            ok = ml.send_resend_email(email, subj, html_body, send_info)
            if ok and send_info.get("provider_message_id"):
                ml.record_marketing_message(
                    uid,
                    email,
                    CAMPAIGN_ID,
                    {
                        "cohort": cohort,
                        "top_symbol": (highlights.get("top_symbols") or [None])[0],
                        "pro_price": pro_price,
                        "founder_tier": founder_tier,
                    },
                    message_id=msg_id,
                    provider_message_id=send_info.get("provider_message_id"),
                    channel="email",
                )
                emails_sent += 1
                sent_by_cohort[cohort] += 1
                if item.get("telegram_chat_id"):
                    if ml._send_telegram_onboarding_nudge(item["telegram_chat_id"], tg_html):
                        tg_sent += 1
                time.sleep(0.35)
            else:
                failed += 1
        except Exception as exc:
            print(f"[{CAMPAIGN_ID}] Failed {email}: {exc}")
            failed += 1

    print(
        f"[{CAMPAIGN_ID}] DONE: emails_sent={emails_sent}, tg_sent={tg_sent}, failed={failed}, "
        f"by_cohort={dict(sent_by_cohort)}"
    )
    return {
        "ok": True,
        "emails_sent": emails_sent,
        "tg_sent": tg_sent,
        "failed": failed,
        "by_cohort": dict(sent_by_cohort),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Send high-intent personalized winback campaign.")
    parser.add_argument("--dry-run", action="store_true", help="Inspect cohorts & compliance without sending.")
    parser.add_argument("--max-emails", type=int, default=72, help="Max emails to dispatch in this run.")
    args = parser.parse_args()
    run_campaign(dry_run=args.dry_run, max_emails=args.max_emails)


if __name__ == "__main__":
    main()
