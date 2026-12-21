"""EasyKash hosted-checkout integration for Pro subscriptions."""

from __future__ import annotations



import hashlib

import hmac

import json

import os

import threading

import time

from datetime import datetime, timezone

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from typing import Any, Dict

from urllib.parse import urlsplit, urlunsplit

from uuid import UUID, uuid4



import requests



from api.stock_ai import _get_thread_local_supabase, _init_supabase, supabase

from api.payment_common import (

    activate_subscription,

    billing_settings,

    duration_days_for_months,

    duration_pricing_schedule,

    is_payments_enabled,

    normalize_duration_months,
    B2B_ANNUAL_DISCOUNT_PCT,
    B2B_PLAN_PRICES_EGP,
    b2b_annual_amount_egp,

    plan_amount_egp,

    pro_discount,

    pro_regular_amount_egp,

    is_user_eligible_for_50_egp_renewal,

    is_user_eligible_for_100_egp_renewal,

    founders_offer_is_open,

    eligibility_scope,

)

from api.telegram_pro_invites import ensure_pro_invite





_EASYKASH_PAY_URL = "https://back.easykash.net/api/directpayv1/pay"

# EasyKash Hosted Checkout payment-option IDs for installments and BNPL.

# Keep method selection on EasyKash while preventing credit/installment offers.

_EASYKASH_INSTALLMENT_OPTIONS = [

    3,  # Qassatly

    8, 9, 10,  # NBE installments

    17,  # ValU

    18, 19, 20,  # Banque Misr installments

    21,  # Aman installments

    22,  # Souhoula

    23,  # Contact

    24,  # Mogo / MidTakseet

    25,  # Blnk

    26, 27, 28,  # Multiple-bank installments

    29,  # Halan

    32,  # TRU

    33,  # Klivvr (shown under EasyKash Installments)

    34,  # Forsa

]

_PLANS = {"pro": 30, "pro_renewal": 30, "pro_6m": 180, "pro_1y": 365, "chat_only": 30, "vip_only": 30, "lifetime": 36500, "b2b_starter": 30, "b2b_pro": 30, "b2b_enterprise": 30}

_ACTIVE_PRO_PLAN_IDS = list(_PLANS)
_VIP_ELIGIBLE_PLAN_IDS = frozenset({"pro", "pro_renewal", "pro_6m", "pro_1y", "lifetime", "pro_lifetime", "vip_only"})

_EGP_PER_SAR = Decimal("12.75")
_GULF_MARKET_CONFIG: Dict[str, Dict[str, Any]] = {
    "tasi": {"currency": "SAR", "egp_rate": _EGP_PER_SAR, "label": "TASI"},
    "uae": {"currency": "AED", "egp_rate": Decimal("13.00"), "label": "UAE"},
    "qatar": {"currency": "QAR", "egp_rate": Decimal("13.15"), "label": "QATAR"},
}


def _normalize_checkout_market(raw_market: str | None) -> str:
    clean = str(raw_market or "").strip().lower()
    if clean in {"tasi", "sa", "sar", "saudi", "saudi arabia", "tadawul", "ksa"}:
        return "tasi"
    if clean in {"uae", "ae", "aed", "dfm", "adx", "dubai", "abudhabi", "abu dhabi", "emirates"}:
        return "uae"
    if clean in {"qatar", "qa", "qar", "qse", "qe", "qsi", "doha"}:
        return "qatar"
    return "egx"
_SAUDI_SAR_EXCHANGE_MAP = {
    50: 5,
    100: 10,
    150: 15,
    200: 20,
    500: 50,
    750: 75,
    1000: 100,
    1350: 135,
    1500: 150,
    1800: 180,
    1850: 185,
    2250: 225,
    2500: 250,
    3000: 300,
    6000: 600,
    14400: 1440,
    28800: 2880,
    57600: 5760,
}


def _saudi_sar_amount(amount_egp: Decimal | float) -> int:
    rounded = int(Decimal(str(amount_egp)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if rounded in _SAUDI_SAR_EXCHANGE_MAP:
        return _SAUDI_SAR_EXCHANGE_MAP[rounded]
    return max(1, int((Decimal(str(rounded)) / Decimal("10")).quantize(Decimal("1"), rounding=ROUND_HALF_UP)))





def _hosted_checkout_url(value: Any) -> str:

    """Accept only EasyKash hosted payment links and avoid its www redirect hop."""

    if not isinstance(value, str):

        raise RuntimeError("EasyKash returned an invalid checkout URL")

    parsed = urlsplit(value)

    path_parts = [part for part in parsed.path.split("/") if part]

    if (

        parsed.scheme != "https"

        or parsed.hostname not in {"easykash.net", "www.easykash.net"}

        or parsed.port is not None

        or parsed.username is not None

        or parsed.password is not None

        or parsed.query

        or parsed.fragment

        or len(path_parts) != 2

        or path_parts[0] != "DirectPayV1"

        or not path_parts[1].isalnum()

    ):

        raise RuntimeError("EasyKash returned an invalid checkout URL")

    return urlunsplit(("https", "www.easykash.net", f"/DirectPayV1/{path_parts[1]}", "", ""))





def _required_env(name: str) -> str:

    value = os.getenv(name, "").strip()

    if not value:

        raise RuntimeError(f"{name} is not configured")

    return value





def is_easykash_ready() -> bool:

    return bool(os.getenv("EASYKASH_API_KEY", "").strip() and os.getenv("EASYKASH_CALLBACK_SECRET", "").strip())





_LIFETIME_COUNT_LOCK = threading.Lock()

_LIFETIME_COUNT_CACHE: Dict[str, Any] = {"ts": 0.0, "client_ref": None, "count": 0}

_LIFETIME_COUNT_TTL_SECONDS = 60


def payment_config(user_id: str | None = None) -> Dict[str, Any]:

    from api.plan_limits import chat_only_limits, free_limits, pro_limits, vip_only_limits

    with eligibility_scope():

        return _build_payment_config(
            user_id=user_id,
            free_limits=free_limits,
            pro_limits=pro_limits,
            chat_only_limits=chat_only_limits,
            vip_only_limits=vip_only_limits,
        )


def _build_payment_config(*, user_id: str | None, free_limits, pro_limits, chat_only_limits=None, vip_only_limits=None) -> Dict[str, Any]:

    enabled = is_payments_enabled() and is_easykash_ready()

    discount = pro_discount()

    settings = billing_settings()



    from api.payment_common import is_user_eligible_for_50_egp_renewal, is_user_eligible_for_100_egp_renewal, founders_offer_is_open

    is_eligible_50 = is_user_eligible_for_50_egp_renewal(user_id) if user_id else False

    is_eligible_100 = False if is_eligible_50 else (is_user_eligible_for_100_egp_renewal(user_id) if user_id else False)

    monthly_amount = float(plan_amount_egp("pro", user_id=user_id))

    

    monthly = {

        "id": "pro",

        "name_ar": "شهري",

        "name_en": "Monthly",

        "amount_egp": int(monthly_amount),

        "days": 30,

        "is_grandfathered_renewal": is_eligible_50,

        "is_grandfathered_100": is_eligible_100,

        "founders_lock_rate": 50 if is_eligible_50 else (100 if (is_eligible_100 or founders_offer_is_open()) else None),

    }

    if discount["active"]:

        monthly["discount"] = {

            "active": True,

            "label_ar": str(settings.get("discount_label_ar") or "عرض محدود"),

            "label_en": str(settings.get("discount_label_en") or "Limited offer"),

            "original_amount_egp": int(pro_regular_amount_egp()),

            "ends_at": discount["ends_at"],

        }

    # Founders offer - time-limited (15 days): strictly time-limited

    from api.payment_common import founders_offer_ends_at, founders_offer_is_open

    _founders_ends_at = founders_offer_ends_at()

    _founders_is_open = founders_offer_is_open()

    _founders_ends_at_str = _founders_ends_at.isoformat().replace("+00:00", "Z") if _founders_ends_at else "2026-11-14T01:00:00Z"



    _founders_lock_rate = 50 if is_eligible_50 else (100 if (_founders_is_open or is_eligible_100) else None)

    plan_6m: Dict[str, Any] = {"id": "pro_6m", "name_ar": "6 شهور", "name_en": "6 Months", "amount_egp": int(plan_amount_egp("pro_6m", user_id=user_id)), "days": 180, "founders_lock_rate": _founders_lock_rate}

    plan_1y: Dict[str, Any] = {"id": "pro_1y", "name_ar": "سنة", "name_en": "1 Year", "amount_egp": int(plan_amount_egp("pro_1y", user_id=user_id)), "days": 365, "founders_lock_rate": _founders_lock_rate}

    if _founders_is_open or is_eligible_50 or is_eligible_100:

        base_6m_orig = int(round(float(settings["pro_6m_price_egp"]) if settings.get("pro_6m_price_egp") is not None else float(os.getenv("PRO_6M_PRICE_EGP", "750"))))

        plan_6m_amt = int(plan_6m["amount_egp"])

        plan_6m["discount"] = {

            "active": True,

            "kind": "founders",

            "label_ar": f"عرض المؤسسين ({plan_6m_amt:,} بدل {base_6m_orig:,} ج.م) 🔥",

            "label_en": f"Founders Offer ({plan_6m_amt:,} instead of {base_6m_orig:,} EGP) 🔥",

            "original_amount_egp": base_6m_orig,

            "ends_at": _founders_ends_at_str,

        }

        base_1y_orig = int(round(float(settings["pro_1y_price_egp"]) if settings.get("pro_1y_price_egp") is not None else float(os.getenv("PRO_1Y_PRICE_EGP", "1350"))))

        plan_1y_amt = int(plan_1y["amount_egp"])

        plan_1y["discount"] = {

            "active": True,

            "kind": "founders",

            "label_ar": f"عرض المؤسسين ({plan_1y_amt:,} بدل {base_1y_orig:,} ج.م) 🔥",

            "label_en": f"Founders Offer ({plan_1y_amt:,} instead of {base_1y_orig:,} EGP) 🔥",

            "original_amount_egp": base_1y_orig,

            "ends_at": _founders_ends_at_str,

        }



    plans = [

        monthly,

        plan_6m,

        plan_1y,

        {

            "id": "lifetime",

            "name_ar": "مدى الحياة (Lifetime)",

            "name_en": "Lifetime Deal",

            "amount_egp": int(plan_amount_egp("lifetime")),

            "days": 36500,

            "badge": "حصري لـ 20 مقعداً 🔥",

        },

        {

            "id": "chat_only",

            "name_ar": "الشات الذكي فقط",

            "name_en": "AI Chat Only",

            "amount_egp": int(plan_amount_egp("chat_only")),

            "days": 30,

        },

        {

            "id": "vip_only",

            "name_ar": "رادار تليجرام VIP فقط",

            "name_en": "VIP Telegram Radar Only",

            "amount_egp": int(plan_amount_egp("vip_only")),

            "days": 30,

        },

    ]



    # Lifetime spots counter: strictly limited to 20 users only (briefly cached in RAM)

    lifetime_limit = int(settings.get("lifetime_limit") or os.getenv("LIFETIME_LIMIT", "20"))

    lifetime_count = 0

    try:

        if supabase:

            now_mono = time.monotonic()

            client_ref = _get_thread_local_supabase() or supabase

            with _LIFETIME_COUNT_LOCK:

                if (

                    client_ref is _LIFETIME_COUNT_CACHE["client_ref"]

                    and (now_mono - _LIFETIME_COUNT_CACHE["ts"]) < _LIFETIME_COUNT_TTL_SECONDS

                ):

                    lifetime_count = _LIFETIME_COUNT_CACHE["count"]

                    cached_hit = True

                else:

                    cached_hit = False

            if not cached_hit:

                res_life = supabase.table("subscriptions").select("user_id", count="exact").eq("status", "active").eq("plan_id", "lifetime").execute()

                if res_life and res_life.data:

                    lifetime_count = len(set(r.get("user_id") for r in res_life.data if r.get("user_id")))

                else:

                    lifetime_count = res_life.count or 0

                with _LIFETIME_COUNT_LOCK:

                    _LIFETIME_COUNT_CACHE["client_ref"] = client_ref

                    _LIFETIME_COUNT_CACHE["ts"] = time.monotonic()

                    _LIFETIME_COUNT_CACHE["count"] = lifetime_count

    except Exception:

        lifetime_count = 0

    lifetime_remaining = max(0, lifetime_limit - lifetime_count)



    return {

        "enabled": enabled,

        "mode": "easykash" if enabled else "disabled",

        "provider": "easykash",

        "currency": "EGP",

        "plans": plans,

        "duration_discounts": duration_pricing_schedule(),
        "b2b_plans": [
            {
                "id": "b2b_starter",
                "name_ar": "باقة القنوات الناشئة (Starter B2B)",
                "name_en": "Channel Starter",
                "amount_egp": int(B2B_PLAN_PRICES_EGP["b2b_starter"]),
                "annual_amount_egp": int(b2b_annual_amount_egp("b2b_starter")),
                "annual_discount_pct": B2B_ANNUAL_DISCOUNT_PCT,
                "days": 30,
                "daily_limit": 50,
                "max_members": 150,
                "badge_ar": "للقنوات حتى 150 عضو",
                "features_ar": [
                    "ترخيص وربط جروب تليجرام واحد",
                    "كوتة 50 استفسار يومياً (~1,100 شهرياً)",
                    "توقيع مخصص باسم قناتك أسفل كل تحليل",
                    "تحليل شامل لجميع أسهم الأسواق العربية (مصر، السعودية، الإمارات، قطر) والذهب والفضة",
                    "حماية مانع السبام والتكرار التلقائي (90 ثانية كولد داون)",
                    "لوحة تحكم لمتابعة الاستهلاك وتعديل التوقيع",
                ],
            },
            {
                "id": "b2b_pro",
                "name_ar": "باقة المحللين المحترفين (Pro VIP B2B)",
                "name_en": "Channel Pro VIP",
                "amount_egp": int(B2B_PLAN_PRICES_EGP["b2b_pro"]),
                "annual_amount_egp": int(b2b_annual_amount_egp("b2b_pro")),
                "annual_discount_pct": B2B_ANNUAL_DISCOUNT_PCT,
                "days": 30,
                "daily_limit": 120,
                "max_members": 500,
                "badge_ar": "الأكثر طلباً 🔥 (حتى 500 عضو)",
                "features_ar": [
                    "كافة ميزات باقة Starter",
                    "كوتة يومية مضاعفة 120 استفسار يومياً (~2,640 شهرياً)",
                    "سرعة استجابة فائقة وأولوية معالجة في ساعات التداول",
                    "تخصيص وتعديل نص التوقيع في أي وقت من لوحة التحكم",
                    "دعم فني وتفعيل مخصص ومباشر عبر واتساب",
                ],
            },
            {
                "id": "b2b_enterprise",
                "name_ar": "باقة كبار المحللين والجروبات الكبرى (Enterprise B2B)",
                "name_en": "Enterprise & Multi-Group",
                "amount_egp": int(B2B_PLAN_PRICES_EGP["b2b_enterprise"]),
                "annual_amount_egp": int(b2b_annual_amount_egp("b2b_enterprise")),
                "annual_discount_pct": B2B_ANNUAL_DISCOUNT_PCT,
                "days": 30,
                "daily_limit": 250,
                "max_members": 1500,
                "badge_ar": "للمجموعات الكبرى 💎",
                "features_ar": [
                    "كوتة استفسارات ضخمة 250 استفسار يومياً (~5,500 شهرياً)",
                    "إمكانية ترخيص جروبين تليجرام منفصلين بنفس الاشتراك",
                    "توقيع مخصص لكل جروب على حدة",
                    "إحصائيات تفصيلية لأكثر الأسهم طلباً داخل الجروب",
                    "خط تواصل ودعم مباشر مخصص لكبار المحللين",
                ],
            },
        ],

        "limits": {
            "free": free_limits(),
            "pro": pro_limits(),
            **({"chat_only": chat_only_limits()} if chat_only_limits else {}),
            **({"vip_only": vip_only_limits()} if vip_only_limits else {}),
        },

        "founders": {

            "limit": None,

            "count": None,

            "remaining": None,

            "is_open": _founders_is_open,

            "price_egp": 50 if is_eligible_50 else 100,

            "regular_price_egp": int(pro_regular_amount_egp()),

            "ends_at": _founders_ends_at_str,

            "is_grandfathered": is_eligible_50,

        },

        "lifetime": {

            "limit": lifetime_limit,

            "count": lifetime_count,

            "remaining": lifetime_remaining,

            "is_open": lifetime_remaining > 0,

            "price_egp": int(plan_amount_egp("lifetime")),

        },

    }





def _customer_reference(value: str) -> str:

    try:

        return str(UUID(value))

    except (TypeError, ValueError, AttributeError) as exc:

        raise ValueError("Invalid payment order reference") from exc





def _direct_pay_payload(

    amount: Decimal,

    name: str,

    email: str,

    mobile: str,

    redirect_url: str,

    customer_reference: str,

) -> Dict[str, Any]:

    """Let EasyKash present enabled methods, excluding installments and BNPL."""

    return {

        "amount": float(amount),

        "currency": "EGP",

        "paymentOptionsExcluded": list(_EASYKASH_INSTALLMENT_OPTIONS),

        "cashExpiry": int(os.getenv("EASYKASH_CASH_EXPIRY_HOURS", os.getenv("EASYKASH_CASH_EXPIRY_DAYS", "3"))),

        "name": (name or "EGX Bots user")[:100],

        "email": (email or "")[:254],

        "mobile": mobile,

        "redirectUrl": redirect_url,

        "customerReference": customer_reference,

    }





def validate_affiliate_code(code: str, track_click: bool = False) -> Dict[str, Any]:

    clean_code = (code or "").strip().upper()

    if not clean_code or len(clean_code) > 32:

        return {"valid": False, "error": "كود الخصم غير صالح"}

    _init_supabase()

    if not supabase:

        return {"valid": False, "error": "تعذر التحقق من الكود حالياً"}

    try:

        res = (

            supabase.table("affiliates")

            .select("id,user_id,code,name,discount_percent,commission_percent,is_active,clicks_count,notes")

            .eq("code", clean_code)

            .eq("is_active", True)

            .limit(1)

            .execute()

        )

        aff = (res.data or [None])[0]

        if not aff:

            return {"valid": False, "error": "كود الخصم غير صحيح أو منتهي الصلاحية"}



        # Check expiration date in notes if configured

        notes_val = aff.get("notes") or ""

        is_expired = False

        if notes_val:

            try:

                notes_obj = json.loads(notes_val) if isinstance(notes_val, str) else notes_val

                if isinstance(notes_obj, dict):

                    exp_str = notes_obj.get("expires_at")

                    if exp_str:

                        exp_dt = datetime.fromisoformat(str(exp_str).replace("Z", "+00:00"))

                        if datetime.now(timezone.utc) > exp_dt:

                            is_expired = True

            except Exception:

                pass



        if is_expired:

            try:

                supabase.table("affiliates").update({

                    "is_active": False,

                    "updated_at": datetime.now(timezone.utc).isoformat(),

                }).eq("id", aff["id"]).execute()

            except Exception:

                pass

            return {"valid": False, "error": "عذراً، هذا الكود الترويجي انتهت صلاحيته"}



        if track_click:

            try:

                supabase.table("affiliates").update({

                    "clicks_count": int(aff.get("clicks_count") or 0) + 1,

                    "updated_at": datetime.now(timezone.utc).isoformat(),

                }).eq("id", aff["id"]).execute()

            except Exception:

                pass

        return {

            "valid": True,

            "id": aff["id"],

            "user_id": aff.get("user_id"),

            "code": aff["code"],

            "name": aff["name"],

            "discount_percent": float(aff.get("discount_percent") or 0),

            "commission_percent": float(aff.get("commission_percent") or 0) if aff.get("user_id") else 0.0,

        }

    except Exception:

        return {"valid": False, "error": "تعذر التحقق من الكود حالياً"}





def _first_row(res: Any) -> Dict[str, Any] | None:
    """Safely extract the first dict row from a .limit(1).execute() response (postgrest 0.16.11 safe)."""
    data = getattr(res, "data", None) if res is not None else None
    if isinstance(data, list):
        return data[0] if data and isinstance(data[0], dict) else None
    return data if isinstance(data, dict) else None


def _is_submitted_lease_expired(updated_at: Any, ttl_seconds: float = 300.0) -> bool:
    """Return True if a 'submitted' processing lease is missing, malformed, or older than ttl_seconds."""
    if not updated_at:
        return True
    try:
        dt = datetime.fromisoformat(str(updated_at).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - dt).total_seconds() > ttl_seconds
    except (ValueError, TypeError):
        return True


def _merge_customer_note(existing: Any, addition: str) -> str:
    """Append pipe-delimited metadata (e.g. EasyKash ref / tg_welcomed) without losing Market tag."""
    existing_clean = str(existing or "").strip()
    add_clean = str(addition or "").strip()
    if not existing_clean:
        return add_clean
    if not add_clean:
        return existing_clean
    parts = [p.strip() for p in existing_clean.split("|") if p.strip()]
    for seg in (s.strip() for s in add_clean.split("|") if s.strip()):
        if seg not in parts:
            parts.append(seg)
    return " | ".join(parts)


def _guard_active_subscription_transition(user_id: str, requested_plan: str) -> None:
    """Prevent accidental downgrade or wipeout of an active retail subscription."""
    if not user_id or not supabase or requested_plan.startswith("b2b_"):
        return
    try:
        sub_res = (
            supabase.table("subscriptions")
            .select("plan_id,status,current_period_end")
            .eq("user_id", user_id)
            .eq("status", "active")
            .order("current_period_end", desc=True)
            .limit(1)
            .execute()
        )
        rows = getattr(sub_res, "data", None) or []
        sub = rows[0] if isinstance(rows, list) and rows else None
    except Exception:
        return
    if not isinstance(sub, dict):
        return

    current_plan = str(sub.get("plan_id") or "").strip().lower()
    if not current_plan:
        return
    if current_plan in {"lifetime", "pro_lifetime"}:
        raise ValueError("اشتراكك الدائم (مدى الحياة) مفعّل بالفعل مدى الحياة ولا تحتاج لتجديد أو شراء باقة أخرى.")

    end_raw = sub.get("current_period_end")
    is_unexpired = False
    if end_raw:
        try:
            end_dt = datetime.fromisoformat(str(end_raw).replace("Z", "+00:00"))
            if end_dt.tzinfo is None:
                end_dt = end_dt.replace(tzinfo=timezone.utc)
            is_unexpired = end_dt > datetime.now(timezone.utc)
        except Exception:
            is_unexpired = False
    if not is_unexpired:
        return

    if current_plan in {"pro", "pro_renewal", "pro_6m", "pro_1y"} and requested_plan in {"chat_only", "vip_only"}:
        raise ValueError("أنت مشترك بالفعل في الباقة الشاملة (Pro) التي تضم الشات وتليجرام VIP معاً؛ يمكنك تجديد الباقة الشاملة للحفاظ على كل صلاحياتك.")
    if current_plan == "chat_only" and requested_plan == "vip_only":
        raise ValueError("لديك اشتراك نشط في باقة الشات الذكي. بدلاً من شراء باقة منفصلة، اختر الباقة الشاملة (Pro) للجمع بين الشات وتليجرام VIP معاً دون فقدان أيامك المتبقية.")
    if current_plan == "vip_only" and requested_plan == "chat_only":
        raise ValueError("لديك اشتراك نشط في باقة تليجرام VIP. بدلاً من شراء باقة منفصلة، اختر الباقة الشاملة (Pro) للجمع بين الشات وتليجرام VIP معاً دون فقدان أيامك المتبقية.")


def create_checkout(user_id: str, plan_id: str, email: str, name: str, mobile: str, promo_code: str = "", market: str = "egx", duration_months: int | None = None) -> Dict[str, Any]:

    if not is_payments_enabled():

        raise RuntimeError("Payments are currently disabled")

    if not is_easykash_ready():

        raise RuntimeError("EasyKash credentials are not fully configured")

    plan_id = (plan_id or "").strip().lower()

    if plan_id not in _PLANS:

        raise ValueError("Unsupported Pro plan")

    resolved_months = normalize_duration_months(plan_id, duration_months)
    resolved_days = duration_days_for_months(resolved_months) if resolved_months is not None else _PLANS[plan_id]

    clean_market = _normalize_checkout_market(market)

    mobile = "".join(ch for ch in str(mobile or "") if ch.isdigit() or ch == "+")

    # قبول أرقام مصرية (01XXXXXXXXX) أو دولية (+CCXXXXXXXXX)
    _mobile_clean = mobile.lstrip("+")
    _is_egyptian = mobile.startswith("01") and len(mobile) == 11 and mobile.isdigit()
    _is_international = (
        (mobile.startswith("+") and 8 <= len(mobile) <= 16 and _mobile_clean.isdigit())
        or (not mobile.startswith("0") and 7 <= len(mobile) <= 15 and mobile.isdigit())
    )
    if not _is_egyptian and not _is_international:
        raise ValueError(
            "Enter a valid mobile number (Egyptian: 01XXXXXXXXX or international: +CC...)"
        )

    _init_supabase()

    if not supabase:

        raise RuntimeError("Supabase is not initialized")

    _guard_active_subscription_transition(user_id, plan_id)



    if plan_id == "lifetime":

        life_limit = int(billing_settings().get("lifetime_limit") or os.getenv("LIFETIME_LIMIT", "20"))

        try:

            res_check = supabase.table("subscriptions").select("user_id", count="exact").eq("status", "active").eq("plan_id", "lifetime").execute()

            current_life = len(set(r.get("user_id") for r in res_check.data if r.get("user_id"))) if (res_check and res_check.data) else (res_check.count or 0)

            if current_life >= life_limit:

                raise ValueError("عذراً، اكتملت جميع مقاعد باقة مدى الحياة (20/20)")

        except ValueError:

            raise

        except Exception:

            pass



    order_id = str(uuid4())

    actual_plan_id = plan_id

    if plan_id in ("pro", "pro_renewal"):

        if resolved_months is not None and resolved_months > 1:

            actual_plan_id = "pro"

            amount = Decimal(str(plan_amount_egp("pro", user_id=user_id, duration_months=resolved_months))).quantize(Decimal("0.01"))

        elif is_user_eligible_for_50_egp_renewal(user_id):

            actual_plan_id = "pro_renewal"

            amount = Decimal("50.00")

        elif is_user_eligible_for_100_egp_renewal(user_id) or founders_offer_is_open():

            actual_plan_id = "pro"

            amount = Decimal("100.00")

        else:

            actual_plan_id = "pro"

            amount = Decimal(str(plan_amount_egp("pro", user_id=user_id))).quantize(Decimal("0.01"))

    elif plan_id in ("chat_only", "vip_only") or plan_id in B2B_PLAN_PRICES_EGP:

        amount = Decimal(str(plan_amount_egp(plan_id, user_id=user_id, duration_months=resolved_months))).quantize(Decimal("0.01"))

    else:

        amount = Decimal(str(plan_amount_egp(plan_id, user_id=user_id))).quantize(Decimal("0.01"))

    display_gulf: int | None = None
    gulf_cfg = _GULF_MARKET_CONFIG.get(clean_market)
    if gulf_cfg:
        display_gulf = _saudi_sar_amount(amount)
        amount = (
            (Decimal(str(display_gulf)) * gulf_cfg["egp_rate"])
            .quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            .quantize(Decimal("0.01"))
        )



    clean_promo = (promo_code or "").strip().upper()

    affiliate_info = None

    discount_amount = Decimal("0.00")

    commission_amount = Decimal("0.00")

    if clean_promo:

        aff_check = validate_affiliate_code(clean_promo, track_click=False)

        if not aff_check.get("valid"):

            raise ValueError(aff_check.get("error") or "كود الخصم غير صالح أو منتهي الصلاحية")

        if (

            str(aff_check.get("user_id") or "") == str(user_id)

            and float(aff_check.get("commission_percent") or 0) > 0

        ):

            raise ValueError("لا يمكنك استخدام كود الإحالة الخاص بك على حسابك الشخصي")

        affiliate_info = aff_check

        disc_pct = Decimal(str(aff_check.get("discount_percent") or 0))

        comm_pct = Decimal(str(aff_check.get("commission_percent") or 0))

        if disc_pct > 0:

            discount_amount = (amount * disc_pct / Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP)

            if amount - discount_amount < Decimal("20.00"):

                discount_amount = max(Decimal("0.00"), amount - Decimal("20.00"))

            amount = (amount - discount_amount).quantize(Decimal("0.01"))

        commission_amount = (amount * comm_pct / Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)



    row = {

        "id": order_id,

        "user_id": user_id,

        "plan_id": actual_plan_id,

        "amount_egp": float(amount),

        "duration_days": resolved_days,

        "provider": "easykash",

        "status": "pending",

        "payment_review_status": "pending_review",

    }

    if gulf_cfg:

        row["customer_note"] = f"Market: {clean_market} (~{display_gulf} {gulf_cfg['currency']})"

    if affiliate_info:

        row["affiliate_id"] = affiliate_info["id"]

        row["affiliate_code"] = affiliate_info["code"]

        row["discount_amount_egp"] = float(discount_amount)

        row["commission_amount_egp"] = float(commission_amount)

        row["commission_status"] = "pending" 

    inserted = supabase.table("local_payment_orders").insert(row).execute()

    if not inserted.data:

        raise RuntimeError("Could not create payment order")

    try:

        supabase.table("profiles").update({"whatsapp_number": mobile, "updated_at": datetime.now(timezone.utc).isoformat()}).eq("id", user_id).execute()

    except Exception as exc:

        print(f"[EASYKASH] Warning: could not update profile whatsapp_number: {exc}")



    origin = os.getenv("WEB_ORIGIN", "https://egxbots.com").strip().rstrip("/")

    return_url = f"{origin}/profile?payment=easykash&customerReference={order_id}"

    try:

        payload = _direct_pay_payload(amount, name, email, mobile, return_url, order_id)

        response = requests.post(

            os.getenv("EASYKASH_PAY_API_URL", _EASYKASH_PAY_URL),

            json=payload,

            headers={"authorization": _required_env("EASYKASH_API_KEY"), "Content-Type": "application/json"},

            timeout=(5, 25),

        )

        if response.status_code >= 300:

            raise RuntimeError(f"EasyKash checkout failed ({response.status_code})")

        data = response.json()

        redirect_url = _hosted_checkout_url(data.get("redirectUrl"))

        if os.getenv("NOTIFY_TELEGRAM_ON_PAYMENT", "false").lower() in ("true", "1"):

            try:

                from api.support_chat import send_telegram_message, load_admin_chat_id

                admin_chat = load_admin_chat_id()

                if admin_chat:

                    plan_days = resolved_days

                    market_label = f"{gulf_cfg['label']} (~{display_gulf} {gulf_cfg['currency']})" if gulf_cfg else "EGX"

                    plan_label = (
                        f"{plan_id.upper()} ({plan_days} يوم)"
                        if plan_id.startswith("b2b_")
                        else (
                            f"AI Chat Only ({plan_days} يوم)"
                            if plan_id == "chat_only"
                            else (
                                f"VIP Telegram Only ({plan_days} يوم)"
                                if plan_id == "vip_only"
                                else f"Pro ({plan_days} يوم)"
                            )
                        )
                    )

                    msg = (

                        f"🛒 <b>طلب اشتراك جديد (قيد الدفع)</b>\n\n"

                        f"<b>السوق:</b> {market_label}\n"

                        f"<b>الخطة:</b> {plan_label}\n"

                        f"<b>المبلغ:</b> {float(amount):,.0f} ج.م\n"

                        "<b>وسيلة الدفع:</b> يحددها العميل داخل بوابة EasyKash\n"

                        f"<b>الموبايل:</b> <code>{mobile}</code>\n"

                        f"<b>البريد:</b> <code>{email or '—'}</code>\n"

                        f"<b>الاسم:</b> {name or 'عميل'}\n"

                        f"<b>Order ID:</b> <code>{order_id}</code>\n\n"

                        f"⏳ العميل انتقل لصفحة EasyKash لإتمام العملية."

                    )

                    send_telegram_message(admin_chat, msg)

            except Exception as notify_err:

                print(f"[EASYKASH] Telegram admin checkout notification error: {notify_err}")

        return {

            "order_id": order_id,

            "plan_id": plan_id,

            "amount_egp": float(amount),

            "duration_days": resolved_days,

            **({"duration_months": resolved_months} if resolved_months is not None else {}),

            "market": clean_market,

            **({"display_amount_sar": display_gulf} if clean_market == "tasi" and display_gulf is not None else {}),
            **({"display_amount": display_gulf, "display_currency": gulf_cfg["currency"]} if gulf_cfg and display_gulf is not None else {}),

            "url": redirect_url,

            "status": "pending",

        }

    except Exception:

        supabase.table("local_payment_orders").update({"status": "expired", "updated_at": datetime.now(timezone.utc).isoformat()}).eq("id", order_id).eq("status", "pending").execute()

        raise





def _verify_callback(payload: Dict[str, Any]) -> bool:

    signature = str(payload.get("signatureHash") or "").strip().lower()

    if len(signature) != 128:

        return False

    # EasyKash callback docs define the signature input in this exact field order.

    signed_fields = ("ProductCode", "Amount", "ProductType", "PaymentMethod", "status", "easykashRef", "customerReference")

    if any(payload.get(key) is None for key in signed_fields):

        return False

    message = "".join(str(payload[key]) for key in signed_fields).encode("utf-8")

    expected = hmac.new(_required_env("EASYKASH_CALLBACK_SECRET").encode("utf-8"), message, hashlib.sha512).hexdigest()

    if not hmac.compare_digest(expected, signature):

        return False

    expected_product = os.getenv("EASYKASH_PRODUCT_CODE", "").strip()

    return not expected_product or str(payload.get("ProductCode") or "") == expected_product





def _credit_affiliate_commission(order: Dict[str, Any], paid_amount_egp: float, now_iso: str) -> None:
    """Atomically mark an order's affiliate commission earned and increment affiliate totals."""
    aff_id = order.get("affiliate_id")
    order_id = str(order.get("id") or "")
    comm_val = float(order.get("commission_amount_egp") or 0)
    if not aff_id or not order_id or comm_val <= 0 or order.get("commission_status") in ("earned", "paid"):
        return

    _init_supabase()
    if not supabase:
        return

    try:
        claimed = (
            supabase.table("local_payment_orders")
            .update({"commission_status": "earned", "updated_at": now_iso})
            .eq("id", order_id)
            .or_("commission_status.is.null,commission_status.eq.pending")
            .execute()
        )
        if not claimed.data:
            return

        order["commission_status"] = "earned"
        aff_res = (
            supabase.table("affiliates")
            .select("total_sales_count,total_revenue_egp,total_commission_egp")
            .eq("id", aff_id)
            .maybe_single()
            .execute()
        )
        aff_row = (aff_res.data if aff_res else None) or {}
        if aff_row:
            supabase.table("affiliates").update({
                "total_sales_count": int(aff_row.get("total_sales_count") or 0) + 1,
                "total_revenue_egp": float(aff_row.get("total_revenue_egp") or 0) + float(paid_amount_egp),
                "total_commission_egp": float(aff_row.get("total_commission_egp") or 0) + comm_val,
                "updated_at": now_iso,
            }).eq("id", aff_id).execute()
    except Exception as aff_err:
        print(f"[EASYKASH] Affiliate commission update warning: {aff_err}")


def process_callback(payload: Dict[str, Any]) -> Dict[str, Any]:

    if not _verify_callback(payload):

        return {"ok": False, "status_code": 401, "code": "invalid_signature"}

    try:

        order_id = _customer_reference(str(payload.get("customerReference") or ""))

    except ValueError:

        return {"ok": False, "status_code": 400, "code": "invalid_reference"}



    _init_supabase()

    if not supabase:

        return {"ok": False, "status_code": 503, "code": "database_unavailable"}

    result = supabase.table("local_payment_orders").select("id,user_id,plan_id,amount_egp,duration_days,status,provider,updated_at,customer_note,affiliate_id,affiliate_code,commission_amount_egp,commission_status,discount_amount_egp").eq("id", order_id).maybe_single().execute()

    order = result.data if result else None

    if not order or order.get("provider") != "easykash":

        return {"ok": False, "status_code": 404, "code": "order_not_found"}

    try:

        received = Decimal(str(payload.get("Amount"))).quantize(Decimal("0.01"))

        expected_amount = Decimal(str(order.get("amount_egp"))).quantize(Decimal("0.01"))

    except (InvalidOperation, TypeError):

        return {"ok": False, "status_code": 400, "code": "invalid_amount"}

    if received != expected_amount or str(payload.get("status", "")).upper() != "PAID":

        if os.getenv("NOTIFY_TELEGRAM_ON_PAYMENT", "false").lower() in ("true", "1"):

            try:

                from api.support_chat import send_telegram_message, load_admin_chat_id

                admin_chat = load_admin_chat_id()

                if admin_chat:

                    easykash_ref = str(payload.get("easykashRef") or "—")

                    failed_status = str(payload.get("status", "FAILED"))

                    msg = (

                        f"⚠️ <b>إشعار عدم اكتمال الدفع من EasyKash</b>\n\n"

                        f"<b>Order ID:</b> <code>{order_id}</code>\n"

                        f"<b>حالة الدفع:</b> {failed_status}\n"

                        f"<b>المبلغ المستلم:</b> {float(received):,.0f} ج.م (المتوقع: {float(expected_amount):,.0f} ج.م)\n"

                        f"<b>رقم المرجع:</b> <code>{easykash_ref}</code>"

                    )

                    send_telegram_message(admin_chat, msg)

            except Exception:

                pass

        return {"ok": True, "code": "payment_not_paid_or_amount_mismatch"}



    now = datetime.now(timezone.utc).isoformat()

    if order.get("status") == "approved":

        return {"ok": True, "code": "already_processed"}

    if order.get("status") not in {"pending", "submitted"}:

        return {"ok": True, "code": "order_not_pending"}



    # Reuse the table's established `submitted` state as a short processing

    # lease, so we do not introduce an unsupported status value into old schemas.

    if order.get("status") == "submitted":

        updated_at = order.get("updated_at")

        if not _is_submitted_lease_expired(updated_at):

            return {"ok": False, "status_code": 503, "code": "callback_processing"}

        claim_query = supabase.table("local_payment_orders").update({"updated_at": now}).eq("id", order_id).eq("status", "submitted").eq("updated_at", updated_at)

    else:

        claim_query = supabase.table("local_payment_orders").update({"status": "submitted", "updated_at": now}).eq("id", order_id).eq("status", "pending")

    claimed = claim_query.execute()

    if not claimed.data:

        latest = supabase.table("local_payment_orders").select("status").eq("id", order_id).maybe_single().execute()

        if (latest.data or {}).get("status") == "approved":

            return {"ok": True, "code": "already_processed"}

        return {"ok": False, "status_code": 503, "code": "callback_processing"}

    try:

        activate_subscription(
            order["user_id"],
            order.get("plan_id") or "pro",
            provider="easykash",
            payment_order_id=order_id,
            duration_days=order.get("duration_days"),
        )

        merged_note = _merge_customer_note(
            order.get("customer_note"),
            f"EasyKash reference: {str(payload.get('easykashRef') or '')[:100]}",
        )

        update_payload = {

            "status": "approved",

            "payment_review_status": "reviewed",

            "payment_reviewed_at": now,

            "customer_note": merged_note,

            "updated_at": now,

        }

        supabase.table("local_payment_orders").update(update_payload).eq("id", order_id).eq("status", "submitted").execute()

        order["customer_note"] = merged_note

        _credit_affiliate_commission(order, float(expected_amount), now)

    except Exception as exc:

        supabase.table("local_payment_orders").update({"status": "pending", "updated_at": datetime.now(timezone.utc).isoformat()}).eq("id", order_id).eq("status", "submitted").execute()

        print(f"[EASYKASH] callback processing failed for order {order_id}: {type(exc).__name__}")

        return {"ok": False, "status_code": 503, "code": "processing_failed"}

    # Telegram is downstream of payment approval. Invite failures must not

    # roll the paid order back to pending or re-activate the same payment.

    is_b2b_order = str(order.get("plan_id") or "").strip().lower().startswith("b2b_")

    subscription_end = None

    if is_b2b_order:

        try:

            lic = supabase.table("b2b_group_licenses").select("expires_at").eq("owner_user_id", order["user_id"]).eq("status", "active").order("expires_at", desc=True).limit(1).maybe_single().execute()

            subscription_end = (lic.data or {}).get("expires_at") if lic and lic.data else None

        except Exception:

            subscription_end = None

    else:

        try:

            order_plan = str(order.get("plan_id") or "pro").strip().lower()
            include_vip = order_plan in _VIP_ELIGIBLE_PLAN_IDS
            plan_display_name = (
                "الشات الذكي (AI Chat)"
                if order_plan == "chat_only"
                else ("رادار تليجرام VIP" if order_plan == "vip_only" else "Pro")
            )

            sub = supabase.table("subscriptions").select("current_period_end").eq("user_id", order["user_id"]).in_("plan_id", _ACTIVE_PRO_PLAN_IDS).eq("status", "active").order("current_period_end", desc=True).limit(1).maybe_single().execute()

            subscription_end = (sub.data or {}).get("current_period_end") if sub and sub.data else None

            if subscription_end:

                invite_link = ""
                if include_vip:
                    invite = ensure_pro_invite(order["user_id"], str(subscription_end))
                    invite_link = str((invite or {}).get("invite_link") or "").strip()

                try:

                    from api.telegram_pro_invites import send_pro_welcome_to_user_telegram

                    sent = send_pro_welcome_to_user_telegram(

                        order["user_id"],

                        invite_link=invite_link,

                        plan_name=plan_display_name,

                        subscription_end=str(subscription_end),

                        include_vip_invite=include_vip,

                    )

                    if sent:

                        merged_welcome_note = _merge_customer_note(order.get("customer_note"), "tg_welcomed")

                        supabase.table("local_payment_orders").update({

                            "customer_note": merged_welcome_note

                        }).eq("id", order_id).execute()

                        order["customer_note"] = merged_welcome_note

                except Exception as tg_err:

                    print(f"[EASYKASH] Welcome telegram dispatch warning: {tg_err}")

        except Exception as exc:

            print(f"[EASYKASH] VIP invite deferred for order {order_id}: {type(exc).__name__}")



    # Notify admin on Telegram about confirmed payment and Pro activation (silenced by default)

    if os.getenv("NOTIFY_TELEGRAM_ON_PAYMENT", "false").lower() in ("true", "1"):

        try:

            from api.support_chat import send_telegram_message, load_admin_chat_id

            admin_chat = load_admin_chat_id()

            if admin_chat:

                plan_id = order.get("plan_id", "pro")

                plan_days = int(order.get("duration_days") or _PLANS.get(plan_id, 30))

                easykash_ref = str(payload.get("easykashRef") or "—")

                activation_title = f"تم تأكيد الدفع وتفعيل رخصة {str(plan_id).upper()} بنجاح!" if is_b2b_order else f"تم تأكيد الدفع وتفعيل {str(plan_id).upper()} بنجاح!"

                activation_footer = "✅ تم تفعيل رخصة القنوات (B2B) تلقائياً." if is_b2b_order else ("✅ تم تفعيل باقة الشات الذكي تلقائياً." if str(plan_id).lower() == "chat_only" else "✅ تم تفعيل الاشتراك تلقائياً ورابط VIP متاح للمشترك.")

                msg = (

                    f"🎉 <b>{activation_title}</b>\n\n"

                    f"<b>الخطة:</b> {str(plan_id).upper()} ({plan_days} يوم)\n"

                    f"<b>المبلغ المدفوع:</b> {float(expected_amount):,.0f} ج.م\n"

                    f"<b>رقم المرجع (EasyKash):</b> <code>{easykash_ref}</code>\n"

                    f"<b>Order ID:</b> <code>{order_id}</code>\n"

                    f"<b>User ID:</b> <code>{order['user_id']}</code>\n"

                    f"<b>نهاية الاشتراك:</b> {subscription_end or 'مفعل'}\n\n"

                    f"{activation_footer}"

                )

                send_telegram_message(admin_chat, msg)

        except Exception as notify_err:

            print(f"[EASYKASH] Telegram admin activation notification error: {notify_err}")



    return {"ok": True, "code": "payment_activated"}





def sync_easykash_order_status(order: Dict[str, Any]) -> Dict[str, Any]:
    """Inquire EasyKash gateway if an order is still pending/submitted and reconcile state."""
    order_id = str(order.get("id") or "")
    current_status = str(order.get("status") or "")
    if current_status not in ("pending", "submitted"):
        return order

    api_key = os.getenv("EASYKASH_API_KEY", "").strip()
    if not api_key:
        return order

    try:
        resp = requests.post(
            os.getenv("EASYKASH_INQUIRE_API_URL", "https://back.easykash.net/api/cash-api/inquire"),
            json={"customerReference": order_id},
            headers={"authorization": api_key, "Content-Type": "application/json"},
            timeout=(3, 8),
        )
        if resp.status_code == 200:
            data = resp.json()
            ek_status = str(data.get("status") or "").upper()
            easykash_ref = str(data.get("easykashRef") or "")
            method = str(data.get("PaymentMethod") or "")
            now = datetime.now(timezone.utc).isoformat()

            if ek_status == "PAID":
                inq_raw_amount = data.get("Amount") if data.get("Amount") is not None else data.get("amount")
                if inq_raw_amount is not None and str(inq_raw_amount).strip() != "":
                    try:
                        inq_amt = Decimal(str(inq_raw_amount)).quantize(Decimal("0.01"))
                        exp_amt = Decimal(str(order.get("amount_egp"))).quantize(Decimal("0.01"))
                        if inq_amt != exp_amt:
                            print(f"[EASYKASH] sync amount mismatch for {order_id}: received={inq_amt} expected={exp_amt}")
                            return order
                    except (InvalidOperation, TypeError):
                        print(f"[EASYKASH] sync invalid amount for {order_id}")
                        return order

                claimed_here = False
                if current_status == "submitted":
                    updated_at = order.get("updated_at")
                    if not _is_submitted_lease_expired(updated_at):
                        return order
                    claim_q = (
                        supabase.table("local_payment_orders")
                        .update({"updated_at": now})
                        .eq("id", order_id)
                        .eq("status", "submitted")
                    )
                    if updated_at is not None:
                        claim_q = claim_q.eq("updated_at", updated_at)
                    claimed = claim_q.execute()
                    if not (claimed and getattr(claimed, "data", None)):
                        return order
                    claimed_here = True
                elif current_status == "pending":
                    claimed = (
                        supabase.table("local_payment_orders")
                        .update({"status": "submitted", "updated_at": now})
                        .eq("id", order_id)
                        .eq("status", "pending")
                        .execute()
                    )
                    if not (claimed and getattr(claimed, "data", None)):
                        refreshed = (
                            supabase.table("local_payment_orders")
                            .select("id,user_id,plan_id,amount_egp,duration_days,status,provider,updated_at,telegram_invite_link,telegram_invite_expires_at,customer_note,affiliate_id,affiliate_code,commission_amount_egp,commission_status")
                            .eq("id", order_id)
                            .limit(1)
                            .execute()
                        )
                        refreshed_row = _first_row(refreshed)
                        if refreshed_row:
                            order.update(refreshed_row)
                        return order
                    claimed_here = True

                try:
                    activate_subscription(
                        order["user_id"],
                        order.get("plan_id") or "pro",
                        provider="easykash",
                        payment_order_id=order_id,
                        duration_days=order.get("duration_days"),
                    )
                    merged_note = _merge_customer_note(
                        order.get("customer_note"),
                        f"EasyKash reference: {easykash_ref[:100]} | {method}".strip(" |"),
                    )
                    update_data = {
                        "status": "approved",
                        "payment_review_status": "reviewed",
                        "payment_reviewed_at": now,
                        "customer_note": merged_note,
                        "updated_at": now,
                    }
                    supabase.table("local_payment_orders").update(update_data).eq("id", order_id).eq("status", "submitted").execute()
                    order.update(update_data)
                    _credit_affiliate_commission(order, float(order.get("amount_egp") or 0), now)
                except Exception as act_err:
                    if claimed_here:
                        supabase.table("local_payment_orders").update({"status": "pending", "updated_at": datetime.now(timezone.utc).isoformat()}).eq("id", order_id).eq("status", "submitted").execute()
                    print(f"[EASYKASH] sync activation error for {order_id}: {act_err}")
            elif ek_status in ("FAILED", "FAIL", "REJECTED"):
                if current_status == "submitted" and not _is_submitted_lease_expired(order.get("updated_at")):
                    return order
                note = _merge_customer_note(
                    order.get("customer_note"),
                    f"EasyKash: {ek_status} ({method}) | ref: {easykash_ref}".strip(),
                )
                upd_q = supabase.table("local_payment_orders").update({
                    "status": "failed",
                    "payment_review_status": "rejected",
                    "customer_note": note,
                    "updated_at": now,
                }).eq("id", order_id)
                if current_status == "submitted":
                    upd_q = upd_q.eq("status", "submitted")
                    if order.get("updated_at") is not None:
                        upd_q = upd_q.eq("updated_at", order.get("updated_at"))
                else:
                    upd_q = upd_q.eq("status", "pending")
                upd = upd_q.execute()
                if upd is not None and getattr(upd, "data", None):
                    order["status"] = "failed"
                    order["customer_note"] = note
            elif ek_status in ("EXPIRED", "CANCELLED", "CANCELED"):
                if current_status == "submitted" and not _is_submitted_lease_expired(order.get("updated_at")):
                    return order
                note = _merge_customer_note(
                    order.get("customer_note"),
                    f"EasyKash: {ek_status} ({method}) | ref: {easykash_ref}".strip(),
                )
                upd_q = supabase.table("local_payment_orders").update({
                    "status": "expired",
                    "customer_note": note,
                    "updated_at": now,
                }).eq("id", order_id)
                if current_status == "submitted":
                    upd_q = upd_q.eq("status", "submitted")
                    if order.get("updated_at") is not None:
                        upd_q = upd_q.eq("updated_at", order.get("updated_at"))
                else:
                    upd_q = upd_q.eq("status", "pending")
                upd = upd_q.execute()
                if upd is not None and getattr(upd, "data", None):
                    order["status"] = "expired"
                    order["customer_note"] = note
    except Exception as exc:
        print(f"[EASYKASH] sync inquiry failed for {order_id}: {exc}")

    return order


def order_status(order_id: str, user_id: str) -> Dict[str, Any]:

    order_id = _customer_reference(order_id)

    _init_supabase()

    result = supabase.table("local_payment_orders").select("id,user_id,plan_id,amount_egp,duration_days,status,provider,updated_at,telegram_invite_link,telegram_invite_expires_at,customer_note,affiliate_id,affiliate_code,commission_amount_egp,commission_status").eq("id", order_id).eq("user_id", user_id).eq("provider", "easykash").limit(1).execute()

    order = _first_row(result)

    if not order:

        raise ValueError("Payment order not found")

    if order.get("status") in ("pending", "submitted"):
        order = sync_easykash_order_status(order)

    end = None

    invite_link = ""

    b2b_dashboard_url = ""

    is_b2b_order = str(order.get("plan_id") or "").strip().lower().startswith("b2b_")

    if order.get("status") == "approved":

        if is_b2b_order:

            lic = supabase.table("b2b_group_licenses").select("expires_at").eq("owner_user_id", user_id).eq("status", "active").order("expires_at", desc=True).limit(1).execute()

            lic_row = _first_row(lic)
            end = lic_row.get("expires_at") if lic_row else None

            b2b_dashboard_url = "/b2b/dashboard"

        else:

            order_plan = str(order.get("plan_id") or "pro").strip().lower()
            include_vip = order_plan in _VIP_ELIGIBLE_PLAN_IDS
            plan_display_name = (
                "الشات الذكي (AI Chat)"
                if order_plan == "chat_only"
                else ("رادار تليجرام VIP" if order_plan == "vip_only" else "Pro")
            )

            sub = supabase.table("subscriptions").select("current_period_end").eq("user_id", user_id).in_("plan_id", _ACTIVE_PRO_PLAN_IDS).eq("status", "active").order("current_period_end", desc=True).limit(1).execute()

            sub_row = _first_row(sub)
            end = sub_row.get("current_period_end") if sub_row else None

            if end:

                if include_vip:
                    try:
                        invite = ensure_pro_invite(user_id, str(end))
                        invite_link = str((invite or {}).get("invite_link") or "")
                    except Exception as inv_err:
                        print(f"[EASYKASH] Status VIP invite fallback for order {order_id}: {type(inv_err).__name__}")
                        invite_link = str(order.get("telegram_invite_link") or "")

                note = str(order.get("customer_note") or "")

                if "tg_welcomed" not in note:

                    try:

                        from api.telegram_pro_invites import send_pro_welcome_to_user_telegram

                        sent = send_pro_welcome_to_user_telegram(
                            user_id,
                            invite_link=invite_link,
                            plan_name=plan_display_name,
                            subscription_end=str(end),
                            include_vip_invite=include_vip,
                        )

                        if sent:

                            merged_welcome_note = _merge_customer_note(note, "tg_welcomed")

                            supabase.table("local_payment_orders").update({

                                "customer_note": merged_welcome_note

                            }).eq("id", order_id).execute()

                            order["customer_note"] = merged_welcome_note

                    except Exception as tg_status_err:

                        print(f"[EASYKASH] Status welcome telegram dispatch warning: {tg_status_err}")

    return {**order, "subscription": {"current_period_end": end} if end else None, "telegram_pro_url": invite_link, "b2b_dashboard_url": b2b_dashboard_url}

