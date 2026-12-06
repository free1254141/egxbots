# /// script
# dependencies = ["requests"]
# ///
"""
EGX BOTS private Telegram subscription reminders.
Required environment:
  SUPABASE_URL
  SUPABASE_SERVICE_ROLE_KEY
  ARTORO_AI_BOT (main bot) or SUBSCRIPTION_REMINDER_BOT_TOKEN

Runs daily. Sends only to the user's private Telegram chat_id saved in
public.profiles.telegram_chat_id. It never sends to groups or channels.
Uses durable idempotency logging in public.telegram_subscription_reminder_log.
"""
from __future__ import annotations

import os
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import requests

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

CAIRO = ZoneInfo("Africa/Cairo")
SITE_URL = os.getenv("EGXBOTS_BILLING_URL", "https://egxbots.com/profile#subscription")
API_TIMEOUT = 20
LIFETIME_KEYWORDS = {"lifetime", "pro_lifetime", "lifetime_vip", "lifetime-vip", "lifetime-vip-pro"}

# One reminder run at a time. The close job, the 12-hour worker and the admin
# endpoint can fire concurrently; the durable log alone is not enough because
# the first request may still be in flight when the second one reads it.
_run_lock = threading.Lock()

# Telegram errors that will never succeed on retry. Retrying them used to
# resend the same web support message several times per day.
_PERMANENT_TELEGRAM_ERRORS = (
    "bot can't initiate conversation",
    "bot was blocked",
    "chat not found",
    "user is deactivated",
    "peer_id_invalid",
    "chat_id is empty",
)


def _is_permanent_telegram_error(message: str) -> bool:
    text = str(message or "").lower()
    return any(marker in text for marker in _PERMANENT_TELEGRAM_ERRORS)



def get_supabase_config() -> Tuple[str, str, Dict[str, str]]:
    url = (os.getenv("SUPABASE_URL") or "").rstrip("/")
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or ""
    if not url or not key:
        raise RuntimeError("Missing required SUPABASE_URL or SUPABASE_SERVICE_ROLE_KEY")
    headers = {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    return url, key, headers


def get_telegram_token() -> str:
    """Return the bot token used for subscription reminders, never the support bot."""
    token = (
        os.getenv("SUBSCRIPTION_REMINDER_BOT_TOKEN")
        or os.getenv("ARTORO_AI_BOT")
        or os.getenv("TELEGRAM_BOT_TOKEN")
        or ""
    ).strip()
    if not token:
        raise RuntimeError("Missing required secret: ARTORO_AI_BOT / TELEGRAM_BOT_TOKEN (or SUBSCRIPTION_REMINDER_BOT_TOKEN)")
    return token


def parse_chat_id(raw_chat_id: Any) -> Optional[int]:
    """Safely parse Telegram private chat ID (rejects non-positive / channels)."""
    if not raw_chat_id:
        return None
    s = str(raw_chat_id).strip()
    if "_" in s:
        s = s.split("_", 1)[0]
    try:
        cid = int(float(s))
        return cid if cid > 0 else None
    except (ValueError, TypeError):
        return None


def send_private_telegram(chat_id: int, text: str, token: str) -> dict:
    """Send private Telegram message with relay fallback for regional network reliability."""
    if chat_id <= 0:
        raise ValueError(f"Invalid private Telegram chat_id: {chat_id}")

    relay = (os.getenv("TELEGRAM_RELAY_URL") or "https://api.telegram.org").strip().rstrip("/")
    bases = [relay] if relay != "https://api.telegram.org" else []
    bases.append("https://api.telegram.org")

    last_exc = None
    for base in bases:
        try:
            response = requests.post(
                f"{base}/bot{token}/sendMessage",
                json={"chat_id": chat_id, "text": text, "disable_web_page_preview": True},
                timeout=API_TIMEOUT,
            )
            if response.status_code == 200:
                body = response.json()
                if body.get("ok"):
                    return body.get("result", {})
                last_exc = RuntimeError(f"Telegram API rejected message: {body}")
            else:
                last_exc = RuntimeError(f"Telegram API HTTP {response.status_code}: {response.text[:250]}")
        except Exception as exc:
            last_exc = exc
            continue

    raise last_exc or RuntimeError("Failed to send Telegram message to all endpoints")


def _send_with_retry(chat_id: int, text: str, token: str, attempts: int = 2, delay: float = 3.0) -> dict:
    """Retry transient network failures inside one run instead of across runs.

    Cross-run retries were the reason a single failed delivery produced several
    duplicate messages in the admin support chat.
    """
    last_error: Optional[Exception] = None
    for attempt in range(max(1, attempts)):
        try:
            return send_private_telegram(chat_id, text, token)
        except Exception as exc:  # noqa: BLE001 - provider errors are opaque
            last_error = exc
            if _is_permanent_telegram_error(str(exc)):
                raise
            if attempt < attempts - 1:
                time.sleep(delay)
    raise last_error or RuntimeError("Failed to send Telegram message")


def _support_copy_already_delivered(rest: str, headers: Dict[str, str], user_id: str, text: str) -> bool:
    """True when this exact reminder is already in the user's support thread."""
    try:
        res = requests.get(
            f"{rest}/support_messages",
            headers=headers,
            params={
                "select": "id,content",
                "user_id": f"eq.{user_id}",
                "sender": "eq.admin",
                "order": "created_at.desc",
                "limit": "50",
            },
            timeout=API_TIMEOUT,
        )
        if not res.ok:
            return False
        return any(str(row.get("content") or "").strip() == text.strip() for row in (res.json() or []))
    except Exception as exc:  # noqa: BLE001
        print(f"[SUBSCRIPTION_REMINDERS] [warning] support dedupe check failed user={user_id}: {exc}")
        return False


def _deliver_support_copy_once(rest: str, headers: Dict[str, str], user_id: str, text: str) -> bool:
    """Insert the reminder into the web support thread at most once."""
    if _support_copy_already_delivered(rest, headers, user_id, text):
        print(f"[SUBSCRIPTION_REMINDERS] [support_chat] already delivered user={user_id}")
        return False
    try:
        requests.post(
            f"{rest}/support_messages",
            headers=headers,
            json={
                "session_id": user_id,
                "user_id": user_id,
                "sender": "admin",
                "content": text,
                "user_name": "إدارة EGX BOTS",
            },
            timeout=API_TIMEOUT,
        )
        print(f"[SUBSCRIPTION_REMINDERS] [support_chat] delivered reminder to web chat user={user_id}")
        return True
    except Exception as support_chat_err:  # noqa: BLE001
        print(f"[SUBSCRIPTION_REMINDERS] [support_chat_warning] user={user_id}: {support_chat_err}")
        return False


def _days_ar(n: int) -> str:
    n = abs(int(n))
    if n == 1:
        return "يوم"
    if n == 2:
        return "يومين"
    if 3 <= n <= 10:
        return f"{n} أيام"
    return f"{n} يوم"


def message_for(
    stage: int,
    days_left: int,
    end_date: str,
    price_egp: int | None = None,
    window_end: str | None = None,
) -> str:
    """Compose clear, actionable Arabic renewal reminder.

    The message must state the price the user will actually pay and, for
    grandfathered founders, the last day their old rate is still protected.
    Silence about both is what let lapsed founders discover a 3x price hike
    on the pricing page instead of in the reminder.
    """
    if stage == 15:
        lead = f"🔔 تذكير من EGX BOTS PRO\n\nفاضل {_days_ar(days_left)} على انتهاء اشتراكك."
    elif stage == 7:
        lead = f"🔔 تذكير من EGX BOTS PRO\n\nفاضل {_days_ar(days_left)} على انتهاء اشتراكك."
    elif stage == 3:
        if days_left == 1:
            lead = "⏳ تذكير من EGX BOTS PRO\n\nفاضل يوم واحد على انتهاء اشتراكك."
        elif days_left == 2:
            lead = "⏳ تذكير من EGX BOTS PRO\n\nفاضل يومين على انتهاء اشتراكك."
        else:
            lead = f"⏳ تذكير من EGX BOTS PRO\n\nفاضل {_days_ar(days_left)} على انتهاء اشتراكك."
    elif stage == 0:
        if days_left < 0:
            lead = "⚠️ تنبيه من EGX BOTS PRO\n\nاشتراكك انتهى أمس."
        else:
            lead = "⚠️ تذكير من EGX BOTS PRO\n\nاشتراكك بينتهي النهارده."
    else:
        lead = f"⚠️ تنبيه من EGX BOTS PRO\n\nاشتراكك انتهى من {_days_ar(days_left)}."

    lines = [lead, f"تاريخ الانتهاء: {end_date}"]

    if price_egp and price_egp < 150 and window_end:
        lines.append(
            f"سعرك كمؤسس محفوظ: {price_egp} ج.م/شهر — لحد {window_end}.\n"
            "بعد التاريخ ده بيرجع للسعر الرسمي 150 ج.م/شهر."
        )
    elif price_egp:
        lines.append(f"سعر التجديد الحالي: {price_egp} ج.م/شهر.")

    lines.append(
        "للاستمرار في الإشارات الفورية وروبوتات التداول وأدوات Pro، جدّد من هنا:\n"
        f"{SITE_URL}"
    )
    if stage <= 0:
        lines.append(
            "مش عايز تكمل على Pro؟ عندك باقة الشات الذكي لوحدها بـ100 ج.م/شهر "
            f"أو باقة VIP لوحدها بـ100 ج.م/شهر من نفس اللينك."
        )
    lines.append("لو كنت جدّدت بالفعل، تجاهل الرسالة دي.")
    return "\n\n".join(lines)


def determine_reminder_stage(days_left: int) -> Optional[int]:
    """
    Map remaining days to target reminder stage with catch-up windows
    so skipped days (e.g. weekend/holidays) do not miss alerts:
      - Stage 15: 8 to 15 days remaining
      - Stage 7: 4 to 7 days remaining
      - Stage 3: 1 to 3 days remaining
      - Stage 0: -1 to 0 days remaining (expired today or yesterday)
      - Stage -3: -4 to -2 days after expiry
      - Stage -7: -8 to -5 days after expiry
      - Stage -12: -14 to -9 days after expiry (final nudge inside the 14-day founder lock)
    """
    if 8 <= days_left <= 15:
        return 15
    if 4 <= days_left <= 7:
        return 7
    if 1 <= days_left <= 3:
        return 3
    if -1 <= days_left <= 0:
        return 0
    if -4 <= days_left <= -2:
        return -3
    if -8 <= days_left <= -5:
        return -7
    if -14 <= days_left <= -9:
        return -12
    return None


def is_lifetime_plan(plan_id: str) -> bool:
    """Check if a plan should never receive expiration reminders."""
    p = str(plan_id or "").lower().strip()
    return "lifetime" in p or p in LIFETIME_KEYWORDS


def renewal_price_for(user_id: str) -> Tuple[Optional[int], Optional[str]]:
    """Return (monthly price, founder window end date) for the reminder copy.

    Uses the same billing rules as checkout so the message can never promise a
    price the pricing page will not honour. Failures degrade to no price line
    rather than blocking the reminder.
    """
    try:
        from api.payment_common import GRANDFATHER_GRACE_DAYS, plan_amount_egp

        price = int(round(float(plan_amount_egp("pro", user_id=user_id))))
        window_end = None
        if price < 150:
            sub = (
                _supabase_client()
                .table("subscriptions")
                .select("current_period_end")
                .eq("user_id", user_id)
                .order("current_period_end", desc=True)
                .limit(1)
                .execute()
            )
            row = (sub.data or [None])[0] or {}
            raw = row.get("current_period_end")
            if raw:
                end_dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
                if end_dt.tzinfo is None:
                    end_dt = end_dt.replace(tzinfo=timezone.utc)
                window_end = (end_dt + timedelta(days=GRANDFATHER_GRACE_DAYS)).date().isoformat()
        return price, window_end
    except Exception as exc:  # noqa: BLE001 - copy must never break the run
        print(f"[SUBSCRIPTION_REMINDERS] [warn] price lookup failed user={user_id}: {exc}")
        return None, None


def _supabase_client():
    from api.stock_ai import _init_supabase, supabase as _sb

    _init_supabase()
    return _sb


def run_subscription_reminders(
    now: Optional[datetime] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Run at most one reminder pass at a time.

    The durable log keeps each (subscription, period_end, stage) reminder
    unique. This lock only prevents two concurrent passes from racing before
    the first one has persisted its result.
    """
    if not _run_lock.acquire(blocking=False):
        print("[SUBSCRIPTION_REMINDERS] [skip] another reminder run is already in progress")
        return {"status": "skipped", "sent": 0, "failed": 0, "skipped": 0, "eligible": 0,
                "reason": "already_running"}
    try:
        return _execute_subscription_reminders(now=now, dry_run=dry_run)
    finally:
        _run_lock.release()


def _execute_subscription_reminders(
    now: Optional[datetime] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """
    Core executor for private Telegram renewal reminders.
    Can be invoked programmatically (from daily job scheduler or API)
    or as a standalone script.
    """
    now = now or datetime.now(timezone.utc)
    cairo_today = now.astimezone(CAIRO).date()
    print(f"[SUBSCRIPTION_REMINDERS] Starting run Cairo date={cairo_today.isoformat()} UTC={now.isoformat()}")

    supabase_url, _, headers = get_supabase_config()
    telegram_token = get_telegram_token()
    rest = f"{supabase_url}/rest/v1"

    # 1. Fetch active subscriptions plus recently lapsed ones (post-expiry stages)
    def _fetch(params: List[Tuple[str, str]]) -> List[Dict[str, Any]]:
        r = requests.get(f"{rest}/subscriptions", headers=headers, params=params, timeout=API_TIMEOUT)
        r.raise_for_status()
        return r.json()

    active_subs = _fetch([
        ("select", "id,user_id,plan_id,status,current_period_end"),
        ("status", "eq.active"),
        ("current_period_end", "not.is.null"),
        ("limit", "1000"),
    ])
    # Lapsed rows are usually flipped to 'canceled'; keep the lookback tight so
    # the sweep stays cheap. Covers the -3 / -7 / -12 stages inside the 14-day window.
    lapsed_from = (now - timedelta(days=15)).isoformat()
    lapsed_subs = _fetch([
        ("select", "id,user_id,plan_id,status,current_period_end"),
        ("status", "eq.canceled"),
        ("current_period_end", f"gte.{lapsed_from}"),
        ("current_period_end", f"lt.{now.isoformat()}"),
        ("limit", "1000"),
    ])
    subscriptions = active_subs + lapsed_subs

    eligible = []
    user_ids = set()
    for sub in subscriptions:
        if is_lifetime_plan(sub.get("plan_id")):
            continue
        try:
            raw_end = str(sub.get("current_period_end") or "")
            end_dt = datetime.fromisoformat(raw_end.replace("Z", "+00:00"))
        except Exception:
            print(f"[SUBSCRIPTION_REMINDERS] [skip] invalid end date for subscription={sub.get('id')}")
            continue

        days_left = (end_dt.astimezone(CAIRO).date() - cairo_today).days
        stage = determine_reminder_stage(days_left)
        if stage is not None:
            eligible.append((sub, end_dt, days_left, stage))
            user_ids.add(sub["user_id"])

    # A user can hold several historical rows. Keep the one that matters most:
    # an active subscription wins, otherwise the most recent period end.
    best: Dict[str, Tuple[Dict[str, Any], datetime, int, int]] = {}
    for item in eligible:
        sub, end_dt, days_left, stage = item
        prev = best.get(sub["user_id"])
        if prev is None:
            best[sub["user_id"]] = item
            continue
        prev_active = str(prev[0].get("status")) == "active"
        cur_active = str(sub.get("status")) == "active"
        if cur_active and not prev_active:
            best[sub["user_id"]] = item
        elif cur_active == prev_active and end_dt > prev[1]:
            best[sub["user_id"]] = item
    eligible = sorted(best.values(), key=lambda x: x[1])
    user_ids = {item[0]["user_id"] for item in eligible}

    if not eligible:
        print("[SUBSCRIPTION_REMINDERS] [done] No reminders due today")
        return {"status": "completed", "sent": 0, "failed": 0, "skipped": 0, "eligible": 0}

    # 2. Fetch profiles for eligible users
    prof_resp = requests.get(
        f"{rest}/profiles",
        headers=headers,
        params={
            "select": "id,telegram_chat_id,display_name,username",
            "id": "in.(" + ",".join(sorted(user_ids)) + ")",
            "limit": "1000",
        },
        timeout=API_TIMEOUT,
    )
    prof_resp.raise_for_status()
    profiles = prof_resp.json()
    profile_by_id = {p["id"]: p for p in profiles}

    # Users who already renewed must not get a "your subscription ended" nudge
    # from an older lapsed row.
    renewed_users = {
        s["user_id"]
        for s in active_subs
        if s.get("current_period_end")
        and datetime.fromisoformat(str(s["current_period_end"]).replace("Z", "+00:00")) > now
    }

    sent = 0
    failed = 0
    skipped = 0

    for sub, end_dt, days_left, stage in eligible:
        profile = profile_by_id.get(sub["user_id"], {})
        raw_chat_id = profile.get("telegram_chat_id")
        chat_id = parse_chat_id(raw_chat_id)

        if str(sub.get("status")) != "active" and sub["user_id"] in renewed_users:
            print(f"[SUBSCRIPTION_REMINDERS] [skip] user already renewed user={sub['user_id']}")
            continue

        if dry_run:
            print(f"[SUBSCRIPTION_REMINDERS] [dry-run] would send stage={stage} to user={sub['user_id']} chat_id={chat_id}")
            continue

        period_end = end_dt.astimezone(timezone.utc).isoformat()
        log_payload = {
            "subscription_id": sub["id"],
            "user_id": sub["user_id"],
            "period_end": period_end,
            "reminder_days": stage,
            "status": "pending",
        }

        # Idempotency check via durable log
        insert_res = requests.post(
            f"{rest}/telegram_subscription_reminder_log",
            headers={**headers, "Prefer": "resolution=ignore-duplicates,return=representation"},
            params={"on_conflict": "subscription_id,period_end,reminder_days"},
            json=log_payload,
            timeout=API_TIMEOUT,
        )

        log_id = None
        if insert_res.status_code == 409 or (insert_res.ok and insert_res.text.strip() in {"", "[]"}):
            # Row already exists; inspect state
            existing_res = requests.get(
                f"{rest}/telegram_subscription_reminder_log",
                headers=headers,
                params={
                    "select": "id,status,created_at",
                    "subscription_id": f"eq.{sub['id']}",
                    "period_end": f"eq.{period_end}",
                    "reminder_days": f"eq.{stage}",
                    "limit": "1",
                },
                timeout=API_TIMEOUT,
            )
            existing = existing_res.json() if existing_res.ok else []
            if not existing:
                failed += 1
                print(f"[SUBSCRIPTION_REMINDERS] [error] conflict but log row not found subscription={sub['id']}")
                continue
            row = existing[0]
            previous_status = str(row.get("status") or "").lower()
            if previous_status in {"sent", "blocked", "web_only"}:
                print(f"[SUBSCRIPTION_REMINDERS] [skip] already delivered subscription={sub['id']} stage={stage} status={previous_status}")
                continue
            if previous_status == "failed":
                # A failed attempt is terminal for this stage. Transient errors
                # are retried inside the run (see _send_with_retry); retrying
                # across runs is what duplicated the web support messages.
                print(f"[SUBSCRIPTION_REMINDERS] [skip] previous attempt failed; no cross-run retry subscription={sub['id']}")
                continue

            # Retry a still-pending row only when the previous attempt is at
            # least 20 minutes old (covers a crash before the result was saved).
            try:
                created_at = datetime.fromisoformat(row["created_at"].replace("Z", "+00:00"))
                if (now - created_at).total_seconds() < 1200:
                    print(f"[SUBSCRIPTION_REMINDERS] [skip] recent attempt pending subscription={sub['id']}")
                    continue
            except Exception:
                pass

            requests.patch(
                f"{rest}/telegram_subscription_reminder_log",
                headers=headers,
                params={"id": f"eq.{row['id']}"},
                json={"status": "pending", "error": None},
                timeout=API_TIMEOUT,
            )
            log_id = row["id"]
        elif insert_res.ok:
            returned = insert_res.json()
            if not returned:
                failed += 1
                print(f"[SUBSCRIPTION_REMINDERS] [error] log insert returned empty row subscription={sub['id']}")
                continue
            log_id = returned[0]["id"]
        else:
            failed += 1
            print(f"[SUBSCRIPTION_REMINDERS] [error] log insert failed status={insert_res.status_code} body={insert_res.text[:200]}")
            continue

        # Send Telegram notification (if user has linked Telegram)
        price_egp, window_end = renewal_price_for(sub["user_id"])
        msg_text = message_for(
            stage,
            days_left,
            end_dt.astimezone(CAIRO).date().isoformat(),
            price_egp=price_egp,
            window_end=window_end,
        )

        if not chat_id:
            skipped += 1
            print(f"[SUBSCRIPTION_REMINDERS] [skip_tg] no linked private Telegram chat for user={sub['user_id']}")
            # The web support thread is the only delivery channel available,
            # and it is inserted idempotently.
            _deliver_support_copy_once(rest, headers, sub["user_id"], msg_text)
            try:
                requests.patch(
                    f"{rest}/telegram_subscription_reminder_log",
                    headers=headers,
                    params={"id": f"eq.{log_id}"},
                    json={"status": "web_only", "error": "no linked private Telegram chat"},
                    timeout=API_TIMEOUT,
                )
            except Exception as patch_err:  # noqa: BLE001
                print(f"[SUBSCRIPTION_REMINDERS] [error] unable to mark web_only log: {patch_err}")
            time.sleep(0.15)
            continue

        try:
            tg_result = _send_with_retry(chat_id, msg_text, telegram_token)
            requests.patch(
                f"{rest}/telegram_subscription_reminder_log",
                headers=headers,
                params={"id": f"eq.{log_id}"},
                json={
                    "status": "sent",
                    "telegram_message_id": tg_result.get("message_id"),
                    "sent_at": datetime.now(timezone.utc).isoformat(),
                    "error": None,
                },
                timeout=API_TIMEOUT,
            )
            sent += 1
            print(f"[SUBSCRIPTION_REMINDERS] [sent] user={sub['user_id']} stage={stage} days_left={days_left}")
            _deliver_support_copy_once(rest, headers, sub["user_id"], msg_text)
        except Exception as send_err:  # noqa: BLE001
            permanent = _is_permanent_telegram_error(str(send_err))
            failed += 1
            try:
                requests.patch(
                    f"{rest}/telegram_subscription_reminder_log",
                    headers=headers,
                    params={"id": f"eq.{log_id}"},
                    json={"status": "blocked" if permanent else "failed", "error": str(send_err)[:1000]},
                    timeout=API_TIMEOUT,
                )
            except Exception as patch_err:  # noqa: BLE001
                print(f"[SUBSCRIPTION_REMINDERS] [error] unable to update failure log: {patch_err}")
            # Never write to the web support thread on a failed delivery;
            # that is what produced the duplicated reminders.
            print(f"[SUBSCRIPTION_REMINDERS] [error] send failed user={sub['user_id']} permanent={permanent}: {send_err}")

        time.sleep(0.15)

    summary = {
        "status": "completed" if failed == 0 else "partial_success",
        "sent": sent,
        "failed": failed,
        "skipped": skipped,
        "eligible": len(eligible),
    }
    print(f"[SUBSCRIPTION_REMINDERS] Summary: {summary}")
    return summary


def main() -> int:
    try:
        res = run_subscription_reminders()
        return 0 if res.get("failed", 0) == 0 else 1
    except Exception as exc:
        print(f"[SUBSCRIPTION_REMINDERS] [fatal] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
