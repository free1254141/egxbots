"""Founder price-lock winback — one-off scheduled campaign (email + optional Telegram).

Why
---
The founders' 45-day renewal window (api/payment_common.GRANDFATHER_GRACE_DAYS)
means a lapsed founder can still come back at 50 / 100 EGP instead of 150. The
Dec-1/2 winback waves targeted high-intent and trial users, not lapsed founders,
and never said the old price was still protected. This campaign closes that gap.

Targeting rules (all bounded):
  * founder-era members (founders_offer_members.joined_at < 2026-11-01);
  * latest subscription lapsed 21..45 days ago — older than the reminder job's
    post-expiry stages (0..-21 days) so the two never double-message, and still
    inside the grandfathered price window;
  * no active/trialing subscription and no approved order after the lapse;
  * verified eligible for 50 or 100 EGP via the same billing rules as checkout
    (is_user_eligible_for_50_egp_renewal / 100) — the message can never promise
    a price the pricing page will not honour;
  * unsubscribed users and users messaged for this campaign in the last 30 days
    are skipped; every send is logged via record_marketing_message.

Production scheduling lives on the HF Space (weeasdwee/AI_BOT):
api/daily_job_scheduler.py calls run_winback() every ~6h. The job itself only
sends inside the Cairo 10:00-20:00 window and at most once per Cairo day, so
tick timing and Space restarts can never message anyone twice or at night.

Local CLI (verification only):
    python jobs/send_founder_price_lock_winback.py --dry-run   # list targets only
    python jobs/send_founder_price_lock_winback.py             # real send
"""
from __future__ import annotations

import argparse
import html
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

sys.path.insert(0, os.getcwd())

from api.marketing_lifecycle import (  # noqa: E402
    APP_URL,
    _build_email_html,
    get_user_email,
    has_recent_message,
    is_user_unsubscribed,
    record_marketing_message,
    send_resend_email,
)
from api.payment_common import (  # noqa: E402
    GRANDFATHER_GRACE_DAYS,
    is_user_eligible_for_50_egp_renewal,
    is_user_eligible_for_100_egp_renewal,
)
from api.stock_ai import _init_supabase, supabase  # noqa: E402

CAMPAIGN = "founder_price_lock_winback"
MESSAGE_TYPE = CAMPAIGN
COOLDOWN_DAYS = 30
LAPSED_MIN_DAYS = 21
LAPSED_MAX_DAYS = GRANDFATHER_GRACE_DAYS  # 45
CANDIDATE_LIMIT = 200

TELEGRAM_SUPPORT_URL = "https://t.me/egxbots_bot"

# User-facing sends are windowed: no messages leave the platform at night.
SEND_WINDOW_START_HOUR = 10  # Cairo, inclusive
SEND_WINDOW_END_HOUR = 20    # Cairo, exclusive

try:
    from zoneinfo import ZoneInfo

    _CAIRO_TZ = ZoneInfo("Africa/Cairo")
except Exception:  # pragma: no cover - fallback for containers without tzdata
    _CAIRO_TZ = timezone(timedelta(hours=2))

_last_winback_cairo_date: Optional[str] = None


def _cairo_now() -> datetime:
    return datetime.now(_CAIRO_TZ)


def run_winback() -> Dict[str, Any]:
    """Scheduler entrypoint called by api/daily_job_scheduler.py.

    Sends happen only inside the Cairo daytime window and at most once per
    Cairo day; the per-user 30-day cooldown in marketing_message_log keeps
    even an accidental second pass from re-messaging anyone.
    """
    global _last_winback_cairo_date
    now = _cairo_now()
    if not (SEND_WINDOW_START_HOUR <= now.hour < SEND_WINDOW_END_HOUR):
        return {"skipped": "outside_send_window", "cairo_hour": now.hour}
    cairo_date = now.date().isoformat()
    if _last_winback_cairo_date == cairo_date:
        return {"skipped": "already_ran_today", "cairo_date": cairo_date}
    stats = run(dry_run=False)
    _last_winback_cairo_date = cairo_date
    return stats


def _display_name(row: Dict[str, Any]) -> str:
    return str((row.get("display_name") or row.get("username") or "المستثمر")).strip() or "المستثمر"


def build_email(name: str, price: int, window_end: str) -> tuple:
    subject = f"سعرك كمؤسس لسه محفوظ يا {name} — {price} ج.م/شهر لحد {window_end} 👑"
    paragraphs = [
        "أنت من أوائل المؤسسين اللي بنوا EGX BOTS من أول يوم، وباقي نحتفظ بوعودنا ليك.",
        f"<strong>سعرك المحفوظ {price} ج.م/شهر على الباقة الشاملة Pro</strong> متاح ليك دلوقتي، "
        f"وهيفضل محفوظ لحد <strong>{window_end}</strong>. بعد التاريخ ده يرجع السعر الرسمي 150 ج.م/شهر.",
        "كل حاجة بتاعتك زي ما هي: إشارات فورية، روبوتات التداول، أدوات Pro، والشات الذكي.",
    ]
    return subject, paragraphs


def build_telegram_text(name: str, price: int, window_end: str) -> str:
    clean = html.escape(name)
    return (
        f"أهلاً يا <b>{clean}</b> 👑\n\n"
        f"سعرك كمؤسس <b>{price} ج.م/شهر</b> على الباقة الشاملة Pro لسه محفوظ ليك "
        f"لحد <b>{window_end}</b>، وبعدها يرجع السعر الرسمي 150 ج.م/شهر.\n\n"
        f"جدّد من نفس الموقع: {APP_URL}/pricing\n"
        f"أي مساعدة: {TELEGRAM_SUPPORT_URL}\n"
        "⚠️ <i>المنصة أدوات تحليل فني وإحصائي (SaaS) لأغراض البحث الشخصي فقط.</i>"
    )


def _telegram_send(chat_id: str, text: str) -> bool:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token or not chat_id:
        return False
    import requests

    relay = (os.getenv("TELEGRAM_RELAY_URL", "https://api.telegram.org")).rstrip("/")
    try:
        resp = requests.post(
            f"{relay}/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True},
            timeout=15,
        )
        return resp.status_code == 200
    except Exception as exc:  # noqa: BLE001
        print(f"[WINBACK] [warn] telegram send failed: {exc}")
        return False


def get_targets(limit: int = CANDIDATE_LIMIT) -> List[Dict[str, Any]]:
    _init_supabase()
    now = datetime.now(timezone.utc)
    min_end = now - timedelta(days=LAPSED_MAX_DAYS)
    max_end = now - timedelta(days=LAPSED_MIN_DAYS)

    founders = (
        supabase.table("founders_offer_members")
        .select("user_id, joined_at")
        .lt("joined_at", "2026-11-01T00:00:00Z")
        .limit(limit)
        .execute()
        .data
        or []
    )

    targets: List[Dict[str, Any]] = []
    for f in founders:
        uid = str(f.get("user_id") or "")
        if not uid:
            continue

        sub_rows = (
            supabase.table("subscriptions")
            .select("status, current_period_end")
            .eq("user_id", uid)
            .order("current_period_end", desc=True)
            .limit(1)
            .execute()
            .data
            or []
        )
        sub = sub_rows[0] if sub_rows else None
        if not sub or str(sub.get("status")) in ("active", "trialing"):
            continue
        raw_end = sub.get("current_period_end")
        if not raw_end:
            continue
        try:
            end_dt = datetime.fromisoformat(str(raw_end).replace("Z", "+00:00"))
            if end_dt.tzinfo is None:
                end_dt = end_dt.replace(tzinfo=timezone.utc)
        except Exception:  # noqa: BLE001
            continue
        days_lapsed = (now - end_dt).days
        if not (LAPSED_MIN_DAYS <= days_lapsed <= LAPSED_MAX_DAYS):
            continue

        renewed = (
            supabase.table("local_payment_orders")
            .select("id")
            .eq("user_id", uid)
            .eq("status", "approved")
            .gte("created_at", end_dt.isoformat())
            .limit(1)
            .execute()
            .data
            or []
        )
        if renewed:
            continue

        if is_user_eligible_for_50_egp_renewal(uid):
            price = 50
        elif is_user_eligible_for_100_egp_renewal(uid):
            price = 100
        else:
            continue  # outside both grandfathered windows — never promise a price we will not honour

        if has_recent_message(uid, MESSAGE_TYPE, COOLDOWN_DAYS):
            continue

        window_end = (end_dt + timedelta(days=GRANDFATHER_GRACE_DAYS)).date().isoformat()
        targets.append({"user_id": uid, "price": price, "window_end": window_end, "days_lapsed": days_lapsed})

    return targets


def run(dry_run: bool = False, limit: int = CANDIDATE_LIMIT) -> Dict[str, Any]:
    targets = get_targets(limit)
    print(f"[WINBACK] candidates: {len(targets)}")
    stats = {"candidates": len(targets), "emailed": 0, "telegramed": 0, "skipped": 0, "failed": 0}

    for t in targets:
        uid = t["user_id"]
        profile = (
            supabase.table("profiles")
            .select("display_name, username, telegram_chat_id")
            .eq("id", uid)
            .limit(1)
            .execute()
            .data
            or [{}]
        )[0]
        name = _display_name(profile)
        email = get_user_email(uid)
        price, window_end = t["price"], t["window_end"]

        if dry_run:
            print(f"[WINBACK] [dry-run] user={uid} price={price} window_end={window_end} days_lapsed={t['days_lapsed']} email={'yes' if email else 'no'}")
            continue

        if is_user_unsubscribed(uid, email):
            stats["skipped"] += 1
            continue

        sent_any = False
        if email and "@" in email and "test" not in email.lower() and email != "egxbots@gmail.com":
            subject, paragraphs = build_email(name, price, window_end)
            message_id = str(uuid.uuid4())
            html_body = _build_email_html(
                headline=subject,
                greeting=f"أهلاً {name}،",
                content_paragraphs=paragraphs,
                cta_text=f"جدّد بـ{price} ج.م/شهر قبل {window_end}",
                cta_url=f"{APP_URL}/pricing",
                user_id=uid,
                email=email,
                campaign=CAMPAIGN,
                message_id=message_id,
            )
            if send_resend_email(email, subject, html_body):
                record_marketing_message(
                    user_id=uid, email=email, message_type=MESSAGE_TYPE,
                    metadata={"price": price, "window_end": window_end, "campaign": CAMPAIGN},
                    message_id=message_id, channel="email",
                )
                stats["emailed"] += 1
                sent_any = True
            else:
                stats["failed"] += 1

        chat_id = str(profile.get("telegram_chat_id") or "").strip()
        if chat_id:
            if _telegram_send(chat_id, build_telegram_text(name, price, window_end)):
                record_marketing_message(
                    user_id=uid, email=email or "", message_type=MESSAGE_TYPE,
                    metadata={"price": price, "window_end": window_end, "channel": "telegram"},
                    channel="telegram",
                )
                stats["telegramed"] += 1
                sent_any = True

        if not sent_any:
            stats["skipped"] += 1

    print(f"[WINBACK] summary: {stats}")
    return stats


def main() -> int:
    parser = argparse.ArgumentParser(description="Founder price-lock winback campaign")
    parser.add_argument("--dry-run", action="store_true", help="list targets without sending")
    parser.add_argument("--limit", type=int, default=CANDIDATE_LIMIT)
    args = parser.parse_args()
    try:
        run(dry_run=args.dry_run, limit=args.limit)
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"[WINBACK] [fatal] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
