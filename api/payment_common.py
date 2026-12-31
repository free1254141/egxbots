"""Shared billing flags, prices and Pro entitlement activation."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal, ROUND_HALF_UP
import os
import re
import time
from datetime import datetime, timezone, timedelta

from api.stock_ai import _init_supabase, supabase

_CHECKOUT_ASCII_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_CHECKOUT_EG_DIAL = re.compile(r"\+?20(?:20)?0?(1[0125][0-9]{8})")
_CHECKOUT_EG_LOCAL = re.compile(r"01[0125][0-9]{8}")
_CHECKOUT_INTL = re.compile(r"\+?[1-9][0-9]{6,14}")
_CHECKOUT_GCC_REPEAT = re.compile(r"^\+(966|971|965|974|973|968|962|961)\1")


def normalize_checkout_mobile(raw_mobile: object) -> str:
    """Return checked ASCII payment phone or empty string. Never log its value."""
    if not isinstance(raw_mobile, str):
        return ""
    mobile = re.sub(r"[\s\-()]", "", raw_mobile.translate(_CHECKOUT_ASCII_DIGITS))
    if mobile.startswith("00"):
        mobile = "+" + mobile[2:]
    egypt = _CHECKOUT_EG_DIAL.fullmatch(mobile)
    if egypt:
        return "0" + egypt.group(1)
    if _CHECKOUT_EG_LOCAL.fullmatch(mobile):
        return mobile
    if mobile.startswith("+20") or re.fullmatch(r"20[0-9]{10,13}", mobile):
        return ""
    mobile = _CHECKOUT_GCC_REPEAT.sub(r"+\1", mobile)
    return mobile if _CHECKOUT_INTL.fullmatch(mobile) else ""


_SETTINGS_CACHE_SECONDS = 15
_settings_cache: dict = {"fetched_at": 0.0, "row": None}
_ELIGIBILITY_MEMO: ContextVar[dict | None] = ContextVar("billing_eligibility_memo", default=None)

# Founders keep their 50 / 100 EGP rate for 14 days after a lapse. A 3-day window
# meant a forgotten renewal silently tripled the price, while 45 days removed urgency;
# 14 days balances payday/forgotten-renewal flexibility with strong urgency.
GRANDFATHER_GRACE_DAYS = 14

# B2B Telegram group licensing — single source of truth for backend pricing.
# Web mirror: web/src/lib/b2b-plans.ts (keep amounts in sync; covered by tests).
B2B_PLAN_PRICES_EGP: dict[str, float] = {
    "b2b_starter": 1500.0,
    "b2b_pro": 3000.0,
    "b2b_enterprise": 6000.0,
}
B2B_ANNUAL_DISCOUNT_PCT = 20
B2B_DURATION_MONTHS = (1, 12)


def b2b_annual_amount_egp(plan_id: str) -> float:
    """Annual prepaid B2B price: 12 months with B2B_ANNUAL_DISCOUNT_PCT off."""
    monthly = B2B_PLAN_PRICES_EGP[(plan_id or "").strip().lower()]
    total = Decimal(str(monthly)) * 12 * (Decimal(100 - B2B_ANNUAL_DISCOUNT_PCT) / Decimal(100))
    return float(total.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


@contextmanager
def eligibility_scope():
    """Deduplicate repeated renewal-eligibility DB queries within one request."""
    prev = _ELIGIBILITY_MEMO.get()
    if prev is not None:
        yield prev
        return
    memo: dict = {}
    token = _ELIGIBILITY_MEMO.set(memo)
    try:
        yield memo
    finally:
        _ELIGIBILITY_MEMO.reset(token)


def founders_offer_ends_at() -> datetime | None:
    """Return the founders offer expiry datetime (UTC).

    Priority:
    1. local_billing_settings.founders_offer_ends_at (if configured in DB).
    2. FOUNDERS_OFFER_ENDS_AT env var (ISO 8601 string).
    3. Closed historical default ("2026-11-14T01:00:00Z") so DB/env outages fail closed.
    """
    settings = billing_settings()
    raw = (
        settings.get("founders_offer_ends_at")
        or os.getenv("FOUNDERS_OFFER_ENDS_AT", "")
        or "2026-11-14T01:00:00Z"
    ).strip()
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except (ValueError, TypeError):
        return datetime(2026, 11, 14, 1, 0, 0, tzinfo=timezone.utc)


def founders_offer_is_open() -> bool:
    """Return True if the founders offer is still within its active time window."""
    ends = founders_offer_ends_at()
    if ends is None:
        return True
    return datetime.now(timezone.utc) < ends


def is_payments_enabled() -> bool:
    return os.getenv("PAYMENTS_ENABLED", "false").strip().lower() not in {"", "0", "false", "no", "off"}


def billing_settings() -> dict:
    """Admin-managed billing row from local_billing_settings, cached briefly.

    Returns an empty dict when the table is missing or unreachable, so prices
    fall back to env defaults and checkout never breaks on a settings outage.
    """
    now = time.monotonic()
    if now - _settings_cache["fetched_at"] < _SETTINGS_CACHE_SECONDS:
        return _settings_cache["row"] or {}
    row: dict = {}
    try:
        _init_supabase()
        if supabase:
            result = supabase.table("local_billing_settings").select("*").eq("id", 1).maybe_single().execute()
            row = (result.data if result else None) or {}
    except Exception:
        row = {}
    _settings_cache["fetched_at"] = now
    _settings_cache["row"] = row or None
    return row


def _env_price(name: str, fallback: float) -> float:
    try:
        return float(os.getenv(name, str(fallback)))
    except ValueError:
        return fallback


def pro_discount() -> dict:
    """Return the currently-active limited-time Pro discount window, if any.

    Admin settings (local_billing_settings) take precedence; env variables
    PRO_DISCOUNT_PRICE_EGP + PRO_DISCOUNT_ENDS_AT are the fallback. Missing,
    invalid, or past end means no discount.
    """
    inactive = {"active": False, "price_egp": None, "ends_at": None}
    settings = billing_settings()
    if "discount_enabled" in settings:
        if not settings.get("discount_enabled"):
            return inactive
        price = settings.get("discount_price_egp")
        end_raw = settings.get("discount_ends_at")
    else:
        price = str(os.getenv("PRO_DISCOUNT_PRICE_EGP", "")).strip()
        end_raw = str(os.getenv("PRO_DISCOUNT_ENDS_AT", "")).strip()
    if price in (None, "") or not end_raw:
        return inactive
    try:
        price_value = float(price)
        ends_at = datetime.fromisoformat(str(end_raw).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return inactive
    if ends_at.tzinfo is None:
        ends_at = ends_at.replace(tzinfo=timezone.utc)
    if price_value <= 0 or datetime.now(timezone.utc) >= ends_at:
        return inactive
    return {"active": True, "price_egp": price_value, "ends_at": ends_at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")}


def pro_discount_active() -> bool:
    return pro_discount()["active"]


def _has_active_or_grace_subscription(user_id: str) -> bool:
    """Return True if the user's latest subscription is active or within the founder renewal window.

    The window is deliberately generous: a founder who lapses for a few weeks should
    still be able to come back at the price they originally signed up for. A short
    window silently tripled the price for lapsed 50 EGP founders and was the main
    reason they never returned.
    """
    sub_res = (
        supabase.table("subscriptions")
        .select("status, current_period_end")
        .eq("user_id", user_id)
        .order("current_period_end", desc=True)
        .limit(1)
        .execute()
    )
    sub = (sub_res.data or [None])[0]
    if not sub:
        return False

    end_str = sub.get("current_period_end")
    status = sub.get("status")
    now = datetime.now(timezone.utc)
    if end_str:
        try:
            end_dt = datetime.fromisoformat(str(end_str).replace("Z", "+00:00"))
            if end_dt.tzinfo is None:
                end_dt = end_dt.replace(tzinfo=timezone.utc)
            if now < end_dt:
                return True
            if now <= end_dt + timedelta(days=GRANDFATHER_GRACE_DAYS):
                return True
            return False
        except Exception:
            pass

    return status in ("active", "trialing")


def founder_price_window_end(subscription_end: datetime | None) -> datetime | None:
    """Last moment a lapsed founder keeps the grandfathered price."""
    if subscription_end is None:
        return None
    if subscription_end.tzinfo is None:
        subscription_end = subscription_end.replace(tzinfo=timezone.utc)
    return subscription_end + timedelta(days=GRANDFATHER_GRACE_DAYS)


def _has_non_coupon_order(rows: object) -> bool:
    """Return True if at least one approved order row was not discounted via an affiliate/promo coupon."""
    if not isinstance(rows, list):
        return False
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            if float(row.get("discount_amount_egp") or 0) <= 0:
                return True
        except (TypeError, ValueError):
            continue
    return False


def is_user_eligible_for_50_egp_renewal(user_id: str | None) -> bool:
    """Determine if a user qualifies for grandfathered 50 EGP monthly renewal.

    Rules:
    1. User must have previously joined under the 50 EGP founders era (tracked in founders_offer_members or non-coupon 50 EGP Pro orders).
    2. User is currently active, OR lapsed within the founder renewal window (14 days).
    3. If lapsed beyond that window, or new user, eligibility is forfeited (price becomes 100 EGP).
    """
    if not user_id or user_id == "ba9c27e8-f62d-452f-8a29-dc77fd092207":
        return False
    memo = _ELIGIBILITY_MEMO.get()
    memo_key = (50, user_id)
    if memo is not None and memo_key in memo:
        return memo[memo_key]

    result = False
    try:
        _init_supabase()
        if not supabase:
            return False

        # 1. Did the user join under the 50 EGP founders era (before Nov 1, 2026) or have an approved non-coupon 50 EGP Pro order?
        has_50_era = bool(
            supabase.table("founders_offer_members")
            .select("user_id")
            .eq("user_id", user_id)
            .lt("joined_at", "2026-11-01T00:00:00Z")
            .limit(1)
            .execute()
            .data
        )
        if not has_50_era:
            has_50_era = _has_non_coupon_order(
                supabase.table("local_payment_orders")
                .select("id,discount_amount_egp")
                .eq("user_id", user_id)
                .in_("plan_id", ["pro", "pro_renewal"])
                .eq("amount_egp", 50.0)
                .eq("status", "approved")
                .limit(5)
                .execute()
                .data
            )
        if has_50_era:
            result = _has_active_or_grace_subscription(user_id)
    except Exception as exc:
        print(f"[BILLING] Error checking 50 EGP eligibility for {user_id}: {exc}")
        result = False

    if memo is not None:
        memo[memo_key] = result
    return result


def is_user_eligible_for_100_egp_renewal(user_id: str | None) -> bool:
    """Determine if a user qualifies for grandfathered 100 EGP monthly renewal for life.

    Rules:
    1. User joined under founders offer (tracked in founders_offer_members or approved non-coupon 100 EGP Pro orders).
    2. User is currently active, OR lapsed within the founder renewal window (14 days).
    3. If lapsed beyond that window, eligibility is forfeited (reverts to regular 135 EGP once offer ends).
    """
    if not user_id or user_id == "ba9c27e8-f62d-452f-8a29-dc77fd092207":
        return False
    memo = _ELIGIBILITY_MEMO.get()
    memo_key = (100, user_id)
    if memo is not None and memo_key in memo:
        return memo[memo_key]

    result = False
    try:
        _init_supabase()
        if not supabase:
            return False

        # If they qualify for 50 EGP grandfathering, that takes precedence
        if is_user_eligible_for_50_egp_renewal(user_id):
            if memo is not None:
                memo[memo_key] = False
            return False

        # Did the user join under founders offer (non-coupon monthly <= 100, 6m <= 500, or 1y <= 1000)?
        has_founders_access = bool(
            supabase.table("founders_offer_members")
            .select("user_id")
            .eq("user_id", user_id)
            .limit(1)
            .execute()
            .data
        )
        if not has_founders_access:
            has_founders_access = bool(
                _has_non_coupon_order(
                    supabase.table("local_payment_orders")
                    .select("id,discount_amount_egp")
                    .eq("user_id", user_id)
                    .in_("plan_id", ["pro", "pro_renewal"])
                    .lte("amount_egp", 100.0)
                    .eq("status", "approved")
                    .limit(5)
                    .execute()
                    .data
                )
                or _has_non_coupon_order(
                    supabase.table("local_payment_orders")
                    .select("id,discount_amount_egp")
                    .eq("user_id", user_id)
                    .eq("plan_id", "pro_6m")
                    .lte("amount_egp", 600.0)
                    .eq("status", "approved")
                    .limit(5)
                    .execute()
                    .data
                )
                or _has_non_coupon_order(
                    supabase.table("local_payment_orders")
                    .select("id,discount_amount_egp")
                    .eq("user_id", user_id)
                    .eq("plan_id", "pro_1y")
                    .lte("amount_egp", 1200.0)
                    .eq("status", "approved")
                    .limit(5)
                    .execute()
                    .data
                )
            )
        if has_founders_access:
            result = _has_active_or_grace_subscription(user_id)
    except Exception as exc:
        print(f"[BILLING] Error checking 100 EGP eligibility for {user_id}: {exc}")
        result = False

    if memo is not None:
        memo[memo_key] = result
    return result


DURATION_SLIDER_PLANS = frozenset({"pro", "chat_only", "vip_only"})

# Canonical 1..12 month duration slider schedule: months -> (days, billed_months, discount_pct)
DURATION_SLIDER_SCHEDULE: dict[int, tuple[int, Decimal, int]] = {
    1: (30, Decimal("1.0"), 0),
    2: (60, Decimal("1.9"), 5),
    3: (90, Decimal("2.7"), 10),
    4: (120, Decimal("3.5"), 13),
    5: (150, Decimal("4.3"), 14),
    6: (180, Decimal("5.0"), 17),
    7: (210, Decimal("5.7"), 19),
    8: (240, Decimal("6.4"), 20),
    9: (270, Decimal("7.1"), 21),
    10: (300, Decimal("7.8"), 22),
    11: (330, Decimal("8.4"), 24),
    12: (365, Decimal("9.0"), 25),
}


def normalize_duration_months(plan_id: str, duration_months: int | None = None) -> int | None:
    """Validate and resolve duration months for slider-enabled retail plans."""
    plan = (plan_id or "").strip().lower()
    if plan == "pro_6m":
        return 6
    if plan == "pro_1y":
        return 12
    if plan in B2B_PLAN_PRICES_EGP:
        if duration_months is None:
            return 1
        if isinstance(duration_months, bool):
            raise ValueError("باقات B2B متاحة شهرياً أو سنوياً فقط")
        try:
            months_int = int(duration_months)
            if isinstance(duration_months, float) and duration_months != float(months_int):
                raise ValueError("non-integer")
        except (TypeError, ValueError):
            raise ValueError("باقات B2B متاحة شهرياً أو سنوياً فقط")
        if months_int not in B2B_DURATION_MONTHS:
            raise ValueError("باقات B2B متاحة شهرياً أو سنوياً فقط")
        return months_int
    if plan not in DURATION_SLIDER_PLANS:
        return None
    if duration_months is None:
        return 1
    if isinstance(duration_months, bool):
        raise ValueError("اختر مدة اشتراك صحيحة بين 1 و 12 شهراً")
    try:
        months_int = int(duration_months)
        if isinstance(duration_months, float) and duration_months != float(months_int):
            raise ValueError("non-integer")
    except (TypeError, ValueError):
        raise ValueError("اختر مدة اشتراك صحيحة بين 1 و 12 شهراً")
    if months_int not in DURATION_SLIDER_SCHEDULE:
        raise ValueError("اختر مدة اشتراك صحيحة بين 1 و 12 شهراً")
    return months_int


def duration_days_for_months(months: int) -> int:
    """Return subscription duration in days for a validated month count (1..12)."""
    if months not in DURATION_SLIDER_SCHEDULE:
        raise ValueError("اختر مدة اشتراك صحيحة بين 1 و 12 شهراً")
    return DURATION_SLIDER_SCHEDULE[months][0]


def duration_discount_pct(months: int) -> int:
    """Return display discount percentage for a validated month count (1..12)."""
    if months not in DURATION_SLIDER_SCHEDULE:
        raise ValueError("اختر مدة اشتراك صحيحة بين 1 و 12 شهراً")
    return DURATION_SLIDER_SCHEDULE[months][2]


def duration_pricing_schedule() -> list[dict[str, float | int]]:
    """Return JSON-serializable 1..12 month progressive discount schedule."""
    return [
        {
            "months": months,
            "days": days,
            "billed_months": float(billed_months),
            "discount_pct": discount_pct,
        }
        for months, (days, billed_months, discount_pct) in DURATION_SLIDER_SCHEDULE.items()
    ]


def _is_founders_pro_rate(user_id: str | None) -> bool:
    """Return True when the user receives a Founders 50 or 100 EGP Full Bundle rate."""
    if user_id and (
        is_user_eligible_for_50_egp_renewal(user_id)
        or is_user_eligible_for_100_egp_renewal(user_id)
    ):
        return True
    settings = billing_settings()
    return bool(settings.get("founders_offer_enabled") and founders_offer_is_open())


def plan_amount_egp(plan_id: str, user_id: str | None = None, duration_months: int | None = None) -> float:
    plan = (plan_id or "").strip().lower()
    if duration_months is not None:
        if isinstance(duration_months, bool):
            raise ValueError("اختر مدة اشتراك صحيحة بين 1 و 12 شهراً")
        try:
            months_int = int(duration_months)
            if isinstance(duration_months, float) and duration_months != float(months_int):
                raise ValueError("non-integer")
        except (TypeError, ValueError):
            raise ValueError("اختر مدة اشتراك صحيحة بين 1 و 12 شهراً")
        if months_int not in DURATION_SLIDER_SCHEDULE:
            raise ValueError("اختر مدة اشتراك صحيحة بين 1 و 12 شهراً")
        if plan in B2B_PLAN_PRICES_EGP:
            if months_int == 1:
                return B2B_PLAN_PRICES_EGP[plan]
            if months_int == 12:
                return b2b_annual_amount_egp(plan)
            raise ValueError("باقات B2B متاحة شهرياً أو سنوياً فقط")
        if plan not in {"pro", "pro_renewal", "chat_only", "vip_only"}:
            raise ValueError("Unsupported duration pricing for this plan")
        base_plan = "pro" if plan == "pro_renewal" else plan
        base_monthly = Decimal(str(plan_amount_egp(base_plan, user_id=user_id, duration_months=None)))
        if base_plan == "pro" and _is_founders_pro_rate(user_id):
            total = (base_monthly * Decimal(months_int)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        else:
            _, billed_months, _ = DURATION_SLIDER_SCHEDULE[months_int]
            total = (base_monthly * billed_months).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        return float(total)
    if plan in B2B_PLAN_PRICES_EGP:
        return B2B_PLAN_PRICES_EGP[plan]
    if plan == "chat_only":
        return _env_price("CHAT_ONLY_PRICE_EGP", 100.0)
    if plan == "vip_only":
        return _env_price("VIP_ONLY_PRICE_EGP", 100.0)
    if plan == "pro_renewal":
        return 50.0
    if plan == "pro":
        if user_id:
            if is_user_eligible_for_50_egp_renewal(user_id):
                return 50.0
            if is_user_eligible_for_100_egp_renewal(user_id):
                return 100.0
        discount = pro_discount()
        if discount["active"]:
            return float(discount["price_egp"])
        settings = billing_settings()
        if settings.get("founders_offer_enabled"):
            if founders_offer_is_open():
                return float(settings.get("founders_price_egp") or settings.get("pro_price_egp") or 100.0)
            return float(settings.get("founders_regular_price_egp") or 135.0)
        if settings.get("pro_price_egp") is not None:
            return float(settings["pro_price_egp"])
        return _env_price("PRO_PRICE_EGP", 135.0)
    if plan == "pro_6m":
        settings = billing_settings()
        base_6m = float(settings["pro_6m_price_egp"]) if settings.get("pro_6m_price_egp") is not None else _env_price("PRO_6M_PRICE_EGP", 675)
        is_founder_50 = bool(user_id and is_user_eligible_for_50_egp_renewal(user_id))
        is_founder_100 = bool(user_id and not is_founder_50 and is_user_eligible_for_100_egp_renewal(user_id))
        if is_founder_50 or is_founder_100 or (settings.get("founders_offer_enabled") and founders_offer_is_open()):
            return plan_amount_egp("pro", user_id=user_id, duration_months=6)
        return base_6m
    if plan == "pro_1y":
        settings = billing_settings()
        base_1y = float(settings["pro_1y_price_egp"]) if settings.get("pro_1y_price_egp") is not None else _env_price("PRO_1Y_PRICE_EGP", 1215)
        is_founder_50 = bool(user_id and is_user_eligible_for_50_egp_renewal(user_id))
        is_founder_100 = bool(user_id and not is_founder_50 and is_user_eligible_for_100_egp_renewal(user_id))
        if is_founder_50 or is_founder_100 or (settings.get("founders_offer_enabled") and founders_offer_is_open()):
            return plan_amount_egp("pro", user_id=user_id, duration_months=12)
        return base_1y
    if plan in ("lifetime", "pro_lifetime"):
        settings = billing_settings()
        if settings.get("lifetime_price_egp") is not None:
            return float(settings["lifetime_price_egp"])
        return _env_price("LIFETIME_PRICE_EGP", 2250)
    return _env_price("PRO_PRICE_EGP", 135.0)


def pro_regular_amount_egp() -> float:
    """Base (undiscounted) monthly Pro price, for discount strike-through."""
    settings = billing_settings()
    if settings.get("founders_regular_price_egp") is not None:
        return float(settings["founders_regular_price_egp"])
    if settings.get("pro_price_egp") is not None:
        return float(settings["pro_price_egp"])
    return _env_price("PRO_REGULAR_PRICE_EGP", _env_price("PRO_PRICE_EGP", 135.0))


def current_pro_offer_copy() -> tuple[int, bool]:
    """Return (current_pro_price_egp, founders_is_open), failing closed to (135, False)."""
    try:
        is_open = bool(founders_offer_is_open())
        price = int(round(plan_amount_egp("pro")))
        return price, is_open
    except Exception:
        return 135, False


def format_pro_cta_sentence(is_html: bool = True) -> str:
    """Return a concise Pro subscription CTA reflecting live offer status."""
    price, is_open = current_pro_offer_copy()
    if is_open:
        if is_html:
            return (
                f"🔥 لا تفوّت تنبيهات الجلسة القادمة — اشترك الآن في <b>عرض المؤسسين بـ {price} ج.م فقط شهرياً</b> "
                f"بدلاً من {int(round(pro_regular_amount_egp()))} ج.م (لفترة محدودة)!"
            )
        return (
            f"⚡ اشترك في باقة المؤسسين بـ {price} ج.م شهرياً (لفترة محدودة) "
            "واستقبل تنبيهات الرادار الفني أولاً بأول:"
        )
    if is_html:
        return f"🔥 لا تفوّت تنبيهات الجلسة القادمة — اشترك الآن في <b>الباقة الشاملة Pro بـ {price} ج.م شهرياً</b> واستقبل تنبيهات الرادار الفني لحظة بلحظة!"
    return f"⚡ اشترك الآن في الباقة الشاملة Pro بـ {price} ج.م شهرياً واستقبل تنبيهات الرادار الفني أولاً بأول:"


def subscription_days(plan_id: str) -> int:
    plan = (plan_id or "").strip().lower()
    return {
        "pro": 30,
        "pro_renewal": 30,
        "pro_6m": 180,
        "pro_1y": 365,
        "chat_only": 30,
        "vip_only": 30,
        "lifetime": 36500,
        "pro_lifetime": 36500,
        "b2b_starter": 30,
        "b2b_pro": 30,
        "b2b_enterprise": 30,
    }.get(plan, 30)


def activate_subscription(user_id: str, plan_id: str, provider: str = "easykash", payment_order_id: str | None = None, duration_days: int | None = None) -> None:
    """Activate the subscription (or B2B group license) only after a verified gateway callback."""
    _init_supabase()
    if not supabase:
        raise RuntimeError("Supabase is not initialized")
    requested_plan = (plan_id or "pro").strip().lower()
    if not payment_order_id:
        raise ValueError("Payment order id is required for idempotent activation")
    resolved_days = int(duration_days) if duration_days and int(duration_days) > 0 else subscription_days(requested_plan)

    if requested_plan in {"b2b_starter", "b2b_pro", "b2b_enterprise"}:
        supabase.rpc("activate_b2b_group_license", {
            "p_user_id": user_id,
            "p_tier": requested_plan,
            "p_duration_days": resolved_days,
            "p_payment_order_id": payment_order_id,
        }).execute()
        return

    stored_plan = "pro" if requested_plan in {"pro", "pro_renewal", "pro_6m", "pro_1y"} else ("lifetime" if requested_plan in {"lifetime", "pro_lifetime"} else requested_plan)
    catalog_monthly_egp = (
        pro_regular_amount_egp()
        if stored_plan == "pro"
        else plan_amount_egp(stored_plan)
    )
    supabase.rpc("activate_easykash_subscription", {
        "p_user_id": user_id,
        "p_plan_id": stored_plan,
        "p_duration_days": resolved_days,
        "p_provider": provider,
        "p_payment_order_id": payment_order_id,
        "p_price_monthly_cents": int(round(catalog_monthly_egp * 100)),
    }).execute()

    # Enroll user in founders_offer_members so they lock in founders rates for life
    if requested_plan in {"pro", "pro_renewal", "pro_6m", "pro_1y"} and founders_offer_is_open():
        try:
            supabase.table("founders_offer_members").upsert({"user_id": user_id}).execute()
        except Exception as _fe:
            pass
