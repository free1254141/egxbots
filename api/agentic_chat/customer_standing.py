"""
api/agentic_chat/customer_standing.py — Real-time per-customer standing context for ARTORO AI Chat.

Aggregates compact, verified account standing (plan tier, expiry & grace window,
chat quota, personalized Founders renewal rates, latest approved/pending orders,
Telegram link status, portfolio footprint, and active scheduled automations) with
BoundedTTLCache + SingleFlight coalescing and zero group/public-cache leakage.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import logging
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from api.perf_utils import BoundedTTLCache, SingleFlight

logger = logging.getLogger("agentic_chat.customer_standing")

_STANDING_CACHE = BoundedTTLCache(max_entries=1024, default_ttl=120.0)
_STANDING_FLIGHT = SingleFlight()

_TEST_ZERO_UUID = "00000000-0000-0000-0000-000000000000"
_CHAT_PRO_PLANS = frozenset({"pro", "pro_6m", "pro_1y", "pro_renewal", "lifetime", "pro_lifetime", "chat_only"})
_VIP_PLANS = frozenset({"pro", "pro_6m", "pro_1y", "pro_renewal", "lifetime", "pro_lifetime", "vip_only"})
_FULL_PRO_PLANS = frozenset({"pro", "pro_6m", "pro_1y", "pro_renewal"})

_GENERIC_NAME_TOKENS = frozenset({"user", "investor", "trader", "guest", "client", "admin", "مستثمر", "مستخدم", "عميل", "ضيف"})

_PERSONAL_LEAK_MARKERS = (
    "تاريخ انتهاء اشتراكك",
    "سعرك كمؤسس",
    "عضو مؤسس",
    "المتبقي لديك",
    "طلب دفع",
    "آخر دفعة معتمدة",
    "باقتك الحالية",
    "رصيدك المتبقي",
)


@dataclass(frozen=True)
class CustomerStandingSnapshot:
    """Verified, bounded customer standing snapshot safe for prompt grounding."""

    user_id: str
    display_name: str = ""
    custom_ai_rules: Optional[str] = None
    telegram_linked: bool = False
    cash_balance: Optional[float] = None
    plan_id: str = "free"
    plan_label_ar: str = "الباقة المجانية (Free)"
    status_label_ar: str = "مجاني"
    has_chat_pro: bool = False
    has_vip_channel: bool = False
    is_active: bool = False
    is_trial: bool = False
    is_lifetime: bool = False
    trial_available: bool = True
    period_end_date: Optional[str] = None
    days_remaining: Optional[int] = None
    days_since_expiry: Optional[int] = None
    in_founder_grace: bool = False
    grace_days: int = 14
    grace_end_date: Optional[str] = None
    founder_monthly_egp: Optional[int] = None
    founder_6m_egp: Optional[int] = None
    founder_1y_egp: Optional[int] = None
    last_approved_order: Optional[Dict[str, Any]] = None
    pending_order: Optional[Dict[str, Any]] = None
    portfolio_count: int = 0
    portfolio_symbols: Tuple[str, ...] = field(default_factory=tuple)
    automation_count: int = 0
    automation_times: Tuple[str, ...] = field(default_factory=tuple)


def invalidate_customer_standing_cache(user_id: Optional[str]) -> None:
    """Evict cached standing for `user_id` after portfolio/automation/preference/billing mutations."""
    uid = str(user_id or "").strip()
    if uid:
        _STANDING_CACHE.delete(uid)


def _safe_rows(res: Any) -> List[Dict[str, Any]]:
    """Extract real list of dict rows safely (resilient to MagicMock in offline tests)."""
    data = getattr(res, "data", None)
    if not isinstance(data, list):
        return []
    return [row for row in data if isinstance(row, dict)]


def _parse_iso_utc(raw: Any) -> Optional[datetime]:
    if not raw:
        return None
    try:
        dt_val = datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
        if dt_val.tzinfo is None:
            dt_val = dt_val.replace(tzinfo=timezone.utc)
        return dt_val.astimezone(timezone.utc)
    except Exception:
        return None


def _get_supabase_client(explicit_sb: Any = None) -> Any:
    if explicit_sb is not None:
        return explicit_sb
    try:
        import api.stock_ai as stock_ai

        if getattr(stock_ai, "supabase", None) is not None:
            return stock_ai.supabase
        if os.getenv("SUPABASE_URL") and (
            os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_SECRET_KEY") or os.getenv("SUPABASE_KEY")
        ):
            stock_ai._init_supabase()
            return getattr(stock_ai, "supabase", None)
    except Exception as exc:
        logger.debug("[CUSTOMER_STANDING] Supabase client resolution skipped: %s", exc)
    return None


def _fetch_profile_block(sb: Any, user_id: str) -> Dict[str, Any]:
    try:
        res = (
            sb.table("profiles")
            .select("display_name,username,custom_ai_rules,telegram_chat_id,cash_balance")
            .eq("id", user_id)
            .limit(1)
            .execute()
        )
        rows = _safe_rows(res)
        return rows[0] if rows else {}
    except Exception:
        return {}


def _fetch_subscription_and_trial(sb: Any, user_id: str) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]:
    subs: List[Dict[str, Any]] = []
    trial_row: Optional[Dict[str, Any]] = None
    try:
        sub_res = (
            sb.table("subscriptions")
            .select("plan_id,status,provider,current_period_start,current_period_end")
            .eq("user_id", user_id)
            .order("current_period_end", desc=True)
            .limit(3)
            .execute()
        )
        subs = _safe_rows(sub_res)
    except Exception:
        subs = []
    try:
        tr_res = (
            sb.table("subscription_trials")
            .select("expires_at")
            .eq("user_id", user_id)
            .order("expires_at", desc=True)
            .limit(1)
            .execute()
        )
        tr_rows = _safe_rows(tr_res)
        trial_row = tr_rows[0] if tr_rows else None
    except Exception:
        trial_row = None
    return subs, trial_row


def _fetch_orders_and_pricing(sb: Any, user_id: str) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    orders: List[Dict[str, Any]] = []
    pricing: Dict[str, Any] = {"grace_days": 14, "monthly": None, "p6m": None, "p1y": None}
    try:
        ord_res = (
            sb.table("local_payment_orders")
            .select("plan_id,amount_egp,duration_days,status,provider,created_at")
            .eq("user_id", str(user_id))
            .order("created_at", desc=True)
            .limit(3)
            .execute()
        )
        orders = _safe_rows(ord_res)
    except Exception:
        orders = []

    try:
        from api.payment_common import (
            GRANDFATHER_GRACE_DAYS, eligibility_scope, plan_amount_egp,
            is_user_eligible_for_50_egp_renewal, is_user_eligible_for_100_egp_renewal,
        )

        pricing["grace_days"] = int(GRANDFATHER_GRACE_DAYS)
        with eligibility_scope():
            monthly = int(round(float(plan_amount_egp("pro", user_id=user_id))))
            if (is_user_eligible_for_50_egp_renewal(user_id)
                    or is_user_eligible_for_100_egp_renewal(user_id)):
                pricing["monthly"] = monthly
                pricing["p6m"] = int(round(float(plan_amount_egp("pro", user_id=user_id, duration_months=6))))
                pricing["p1y"] = int(round(float(plan_amount_egp("pro", user_id=user_id, duration_months=12))))
    except Exception as exc:
        logger.debug("[CUSTOMER_STANDING] Personalized pricing lookup skipped for %s: %s", user_id, exc)
    return orders, pricing


def _fetch_portfolio_and_automations(sb: Any, user_id: str) -> Tuple[List[str], List[str]]:
    symbols: List[str] = []
    auto_times: List[str] = []
    try:
        pos_res = (
            sb.table("positions")
            .select("symbol")
            .eq("user_id", user_id)
            .in_("status", ["open"])
            .limit(20)
            .execute()
        )
        seen: set[str] = set()
        for row in _safe_rows(pos_res):
            sym = str(row.get("symbol") or "").strip().upper()
            if sym and sym not in seen:
                seen.add(sym)
                symbols.append(sym)
    except Exception:
        symbols = []

    try:
        aut_res = (
            sb.table("scheduled_chat_automations")
            .select("name,scheduled_time,is_active")
            .eq("user_id", user_id)
            .eq("is_active", True)
            .order("scheduled_time", desc=False)
            .limit(6)
            .execute()
        )
        for row in _safe_rows(aut_res):
            t_str = str(row.get("scheduled_time") or "").strip()
            if t_str:
                auto_times.append(t_str)
    except Exception:
        auto_times = []
    return symbols, auto_times


def _pick_best_subscription(subs: List[Dict[str, Any]], now_utc: datetime) -> Optional[Dict[str, Any]]:
    if not subs:
        return None
    active_candidates: List[Dict[str, Any]] = []
    for row in subs:
        status = str(row.get("status") or "").strip().lower()
        plan_id = str(row.get("plan_id") or "").strip().lower()
        end_dt = _parse_iso_utc(row.get("current_period_end"))
        if status in ("active", "trialing") and (
            "lifetime" in plan_id or end_dt is None or end_dt > now_utc
        ):
            active_candidates.append(row)
    if active_candidates:
        return active_candidates[0]
    return subs[0]


def _classify_subscription(
    subs: List[Dict[str, Any]],
    trial_row: Optional[Dict[str, Any]],
    pricing: Dict[str, Any],
    now_utc: datetime,
) -> Dict[str, Any]:
    grace_days = int(pricing.get("grace_days") or 14)
    trial_end_dt = _parse_iso_utc((trial_row or {}).get("expires_at"))
    best_sub = _pick_best_subscription(subs, now_utc)

    trial_available = trial_row is None and not subs
    best_end_dt = _parse_iso_utc((best_sub or {}).get("current_period_end"))
    best_status = str((best_sub or {}).get("status") or "").strip().lower()
    best_plan = str((best_sub or {}).get("plan_id") or "").strip().lower()
    best_provider = str((best_sub or {}).get("provider") or "").strip().lower()

    # Check active lifetime first
    if best_sub and best_status in ("active", "trialing") and ("lifetime" in best_plan or (best_end_dt and best_end_dt.year >= 2100)):
        return {
            "plan_id": "lifetime",
            "plan_label_ar": "باقة مدى الحياة VIP (Lifetime)",
            "status_label_ar": "نشط مدى الحياة",
            "has_chat_pro": True,
            "has_vip_channel": True,
            "is_active": True,
            "is_trial": False,
            "is_lifetime": True,
            "trial_available": False,
            "period_end_date": None,
            "days_remaining": None,
            "days_since_expiry": None,
            "in_founder_grace": False,
            "grace_end_date": None,
        }

    # Active paid or active trial subscription row
    if best_sub and best_status in ("active", "trialing") and (best_end_dt is None or best_end_dt > now_utc):
        days_left = max(0, (best_end_dt.date() - now_utc.date()).days) if best_end_dt else None
        end_str = best_end_dt.date().isoformat() if best_end_dt else None
        is_tr = best_provider == "trial" or best_status == "trialing"
        if is_tr:
            return {
                "plan_id": "pro_trial",
                "plan_label_ar": "فترة تجريبية مجانية Pro (3 أيام)",
                "status_label_ar": "تجربة مجانية نشطة",
                "has_chat_pro": True,
                "has_vip_channel": True,
                "is_active": True,
                "is_trial": True,
                "is_lifetime": False,
                "trial_available": False,
                "period_end_date": end_str,
                "days_remaining": days_left,
                "days_since_expiry": None,
                "in_founder_grace": False,
                "grace_end_date": None,
            }
        if best_plan == "chat_only":
            lbl = "باقة الشات الذكي فقط (chat_only — بدون قناة تليجرام VIP)"
            has_chat, has_vip = True, False
        elif best_plan == "vip_only":
            lbl = "باقة رادار وقناة تليجرام VIP فقط (vip_only — كوتة الشات مجانية)"
            has_chat, has_vip = False, True
        else:
            lbl = "الباقة الشاملة Pro (الشات الذكي + قناة تليجرام VIP)"
            has_chat, has_vip = True, True
        return {
            "plan_id": best_plan or "pro",
            "plan_label_ar": lbl,
            "status_label_ar": "نشط",
            "has_chat_pro": has_chat,
            "has_vip_channel": has_vip,
            "is_active": True,
            "is_trial": False,
            "is_lifetime": False,
            "trial_available": False,
            "period_end_date": end_str,
            "days_remaining": days_left,
            "days_since_expiry": None,
            "in_founder_grace": False,
            "grace_end_date": None,
        }

    # Standalone active row in subscription_trials
    if trial_end_dt and trial_end_dt > now_utc:
        days_left = max(0, (trial_end_dt.date() - now_utc.date()).days)
        return {
            "plan_id": "pro_trial",
            "plan_label_ar": "فترة تجريبية مجانية Pro (3 أيام)",
            "status_label_ar": "تجربة مجانية نشطة",
            "has_chat_pro": True,
            "has_vip_channel": True,
            "is_active": True,
            "is_trial": True,
            "is_lifetime": False,
            "trial_available": False,
            "period_end_date": trial_end_dt.date().isoformat(),
            "days_remaining": days_left,
            "days_since_expiry": None,
            "in_founder_grace": False,
            "grace_end_date": None,
        }

    # Expired prior subscription
    if best_sub and best_end_dt and best_end_dt <= now_utc:
        days_elapsed = max(0, (now_utc.date() - best_end_dt.date()).days)
        grace_end_dt = best_end_dt + timedelta(days=grace_days)
        has_founder_rate = pricing.get("monthly") is not None
        in_grace = bool(has_founder_rate and now_utc <= grace_end_dt)
        return {
            "plan_id": "free",
            "plan_label_ar": "الباقة المجانية حالياً (اشتراك سابق منتهي)",
            "status_label_ar": f"منتهي منذ {days_elapsed} يوم",
            "has_chat_pro": False,
            "has_vip_channel": False,
            "is_active": False,
            "is_trial": best_provider == "trial",
            "is_lifetime": False,
            "trial_available": False,
            "period_end_date": best_end_dt.date().isoformat(),
            "days_remaining": None,
            "days_since_expiry": days_elapsed,
            "in_founder_grace": in_grace,
            "grace_end_date": grace_end_dt.date().isoformat() if has_founder_rate else None,
        }

    # Free / never subscribed
    return {
        "plan_id": "free",
        "plan_label_ar": "الباقة المجانية (Free)",
        "status_label_ar": "مجاني",
        "has_chat_pro": False,
        "has_vip_channel": False,
        "is_active": False,
        "is_trial": False,
        "is_lifetime": False,
        "trial_available": trial_available,
        "period_end_date": trial_end_dt.date().isoformat() if trial_end_dt else None,
        "days_remaining": None,
        "days_since_expiry": None,
        "in_founder_grace": False,
        "grace_end_date": None,
    }


def _compute_customer_standing(user_id: str, sb: Any) -> CustomerStandingSnapshot:
    with ThreadPoolExecutor(max_workers=4) as pool:
        f_prof = pool.submit(_fetch_profile_block, sb, user_id)
        f_subs = pool.submit(_fetch_subscription_and_trial, sb, user_id)
        f_ord = pool.submit(_fetch_orders_and_pricing, sb, user_id)
        f_pf = pool.submit(_fetch_portfolio_and_automations, sb, user_id)

        prof = f_prof.result()
        subs, trial_row = f_subs.result()
        orders, pricing = f_ord.result()
        symbols, auto_times = f_pf.result()

    now_utc = datetime.now(timezone.utc)
    sub_info = _classify_subscription(subs, trial_row, pricing, now_utc)

    display_name = str(prof.get("display_name") or prof.get("username") or "").strip()[:60]
    raw_rules = prof.get("custom_ai_rules")
    custom_ai_rules = str(raw_rules).strip() if raw_rules and str(raw_rules).strip() else None
    tg_linked = bool(str(prof.get("telegram_chat_id") or "").strip())
    cash_val: Optional[float] = None
    if prof.get("cash_balance") is not None:
        try:
            cash_f = float(prof["cash_balance"])
            if cash_f >= 0:
                cash_val = round(cash_f, 2)
        except (TypeError, ValueError):
            pass

    last_approved: Optional[Dict[str, Any]] = None
    pending_ord: Optional[Dict[str, Any]] = None
    pending_cutoff = now_utc - timedelta(days=14)
    for o in orders:
        st = str(o.get("status") or "").strip().lower()
        if st == "approved" and last_approved is None:
            last_approved = {
                "plan_id": str(o.get("plan_id") or "pro"),
                "amount_egp": o.get("amount_egp"),
                "duration_days": o.get("duration_days"),
                "provider": str(o.get("provider") or ""),
                "date": str(o.get("created_at") or "")[:10],
            }
        elif st in ("pending", "submitted", "pending_review") and pending_ord is None:
            ord_dt = _parse_iso_utc(o.get("created_at"))
            if ord_dt is None or ord_dt >= pending_cutoff:
                pending_ord = {
                    "plan_id": str(o.get("plan_id") or "pro"),
                    "amount_egp": o.get("amount_egp"),
                    "status": st,
                    "provider": str(o.get("provider") or ""),
                    "date": str(o.get("created_at") or "")[:10],
                }

    return CustomerStandingSnapshot(
        user_id=user_id,
        display_name=display_name,
        custom_ai_rules=custom_ai_rules,
        telegram_linked=tg_linked,
        cash_balance=cash_val,
        plan_id=sub_info["plan_id"],
        plan_label_ar=sub_info["plan_label_ar"],
        status_label_ar=sub_info["status_label_ar"],
        has_chat_pro=sub_info["has_chat_pro"],
        has_vip_channel=sub_info["has_vip_channel"],
        is_active=sub_info["is_active"],
        is_trial=sub_info["is_trial"],
        is_lifetime=sub_info["is_lifetime"],
        trial_available=sub_info["trial_available"],
        period_end_date=sub_info["period_end_date"],
        days_remaining=sub_info["days_remaining"],
        days_since_expiry=sub_info["days_since_expiry"],
        in_founder_grace=sub_info["in_founder_grace"],
        grace_days=int(pricing.get("grace_days") or 14),
        grace_end_date=sub_info["grace_end_date"],
        founder_monthly_egp=pricing.get("monthly"),
        founder_6m_egp=pricing.get("p6m"),
        founder_1y_egp=pricing.get("p1y"),
        last_approved_order=last_approved,
        pending_order=pending_ord,
        portfolio_count=len(symbols),
        portfolio_symbols=tuple(symbols[:15]),
        automation_count=len(auto_times),
        automation_times=tuple(auto_times[:5]),
    )


def get_customer_standing(user_id: Optional[str], *, sb: Any = None) -> Optional[CustomerStandingSnapshot]:
    """Return cached CustomerStandingSnapshot for an authenticated user (never raises, None when guest/unavailable)."""
    uid = str(user_id or "").strip()
    if not uid or uid == _TEST_ZERO_UUID:
        return None

    if sb is None:
        hit, cached = _STANDING_CACHE.get(uid)
        if hit:
            return cached

    client = _get_supabase_client(sb)
    if client is None:
        return None

    def _loader() -> Optional[CustomerStandingSnapshot]:
        try:
            snap = _compute_customer_standing(uid, client)
            if sb is None:
                _STANDING_CACHE.set(uid, snap, ttl=120.0)
            return snap
        except Exception as exc:
            logger.warning("[CUSTOMER_STANDING] Failed building snapshot for %s: %s", uid, exc)
            return None

    if sb is not None:
        return _loader()
    return _STANDING_FLIGHT.do(f"standing:{uid}", _loader)


def format_customer_standing_system_prompt(
    *,
    snapshot: Optional[CustomerStandingSnapshot],
    is_pro: bool,
    remaining_quota: int,
    quota_limit: int,
    user_id: Optional[str] = None,
    telegram_user_id: Optional[int] = None,
    is_b2b: bool = False,
    is_group_context: bool = False,
) -> str:
    """Format compact Arabic standing system message for Web & Private Telegram (strictly empty in B2B/groups)."""
    if is_b2b or is_group_context:
        return ""

    has_valid_quota = isinstance(quota_limit, int) and 0 < quota_limit < 900 and isinstance(remaining_quota, int)
    if has_valid_quota:
        rem_safe = max(remaining_quota, 0)
        used_safe = max(quota_limit - rem_safe, 0)
        quota_str = f"الحد الأقصى={quota_limit} رسالة | المتبقي حالياً={rem_safe} رسالة (المستهلك={used_safe} رسالة)"
    else:
        quota_str = f"الحد الشهري={350 if is_pro else 10} رسالة"

    if snapshot is None:
        if telegram_user_id and not user_id:
            return (
                "👤 موقف وملف العميل الحالي في المنصة (مستخدم تليجرام خاص غير مربوط بموقع egxbots.com):\n"
                f"• الحالة: حساب غير مربوط بالموقع بعد | رصيد تليجرام المبدئي: {quota_str}.\n"
                "• لربط محفظته ومتابعة باقاته وأتمتته اليومية، وجّهه لفتح حسابه على [صفحة الربط بالموقع](/profile#telegram) أو الاشتراك عبر [صفحة الأسعار والاشتراك](/pricing).\n"
                "• قاعدة: لا تقحم هذه التفاصيل في تحليل الأسهم العادي ما لم يسأل عن حسابه أو اشتراكه."
            )
        if not user_id or str(user_id).strip() == _TEST_ZERO_UUID:
            return (
                "👤 موقف العميل الحالي: زائر أو مستخدم غير مسجّل دخول أو باقة مجانية مبدئية | "
                f"{quota_str} | لإنشاء حساب أو تفعيل التجربة المجانية 3 أيام: [صفحة الأسعار والاشتراك](/pricing)."
            )
        return (
            f"👤 بيانات كوتة واشتراك المستخدم الفعلية من النظام: حالة الحساب={'مشترك باقة مدفوعة نشطة (Pro / Chat Pro)' if is_pro else 'باقة مجانية (Free)'} | {quota_str}. "
            "حقيقة إلزامية: الكوتة موحدة على الحساب وتُخصم منها رسائل شات الموقع، وبوت التليجرام الخاص، والمهام المؤتمتة المجدولة (كل تنفيذ يستهلك رسالة 1)."
        )

    lines: List[str] = ["👤 موقف وملف العميل الحالي في المنصة (بيانات حية مُحقّقة من قاعدة البيانات):"]

    name_part = f"الاسم: {snapshot.display_name} | " if snapshot.display_name else ""
    tg_part = "تليجرام: مربوط ✅" if snapshot.telegram_linked else "تليجرام: غير مربوط"
    exp_part = ""
    if snapshot.is_lifetime:
        exp_part = " | صلاحية: مدى الحياة"
    elif snapshot.period_end_date:
        if snapshot.is_active and snapshot.days_remaining is not None:
            exp_part = f" | ينتهي في: {snapshot.period_end_date} (متبقي {snapshot.days_remaining} يوم)"
        elif snapshot.days_since_expiry is not None:
            exp_part = f" | انتهى في: {snapshot.period_end_date} (منذ {snapshot.days_since_expiry} يوم)"
    lines.append(f"• الحساب والباقة: {name_part}{snapshot.plan_label_ar} [{snapshot.status_label_ar}]{exp_part} | {tg_part}")

    caps: List[str] = []
    caps.append("شات Pro + Vision AI + أتمتة + 15 سهماً" if snapshot.has_chat_pro else "شات مجاني (حتى 5 أسهم)")
    caps.append("قناة تليجرام VIP ✅" if snapshot.has_vip_channel else "بدون قناة تليجرام VIP")
    lines.append(
        f"• الرصيد والصلاحيات: {' | '.join(caps)} | رصيد الشات الفعلي: {quota_str} "
        "(الكوتة موحدة بين الموقع وتليجرام وكل تنفيذ أتمتة مجدول يستهلك رسالة واحدة 1)."
    )

    if snapshot.founder_monthly_egp is not None and snapshot.founder_6m_egp is not None and snapshot.founder_1y_egp is not None:
        grace_note = (
            f"سارية حتى {snapshot.grace_end_date} (مهلة {snapshot.grace_days} يوماً بعد الانتهاء)"
            if snapshot.grace_end_date
            else f"مهلة تجديد {snapshot.grace_days} يوماً بعد الانتهاء"
        )
        price_line = (
            f"• تسعير التجديد الفعلي (عضو مؤسس مؤهّل): Pro {snapshot.founder_monthly_egp:,} ج.م/شهر | "
            f"6 شهور {snapshot.founder_6m_egp:,} ج.م | سنة كاملة {snapshot.founder_1y_egp:,} ج.م "
            f"(معدل مؤسسين ثابت بدلاً من السعر الرسمي 135 ج.م/شهر و1,215 ج.م/سنة — {grace_note})"
        )
    else:
        trial_hint = " | التجربة المجانية 3 أيام متاحة له" if snapshot.trial_available else ""
        price_line = (
            "• تسعير التجديد المتاح لحسابه: الباقة الشاملة Pro 135 ج.م/شهر (6 شهور 675 ج.م | سنة 1,215 ج.م) "
            f"أو باقة الشات فقط 100 ج.م/شهر أو VIP فقط 100 ج.م/شهر عبر [صفحة الأسعار والاشتراك](/pricing){trial_hint}"
        )

    order_bits: List[str] = []
    if snapshot.last_approved_order:
        lo = snapshot.last_approved_order
        amt_s = f"{int(round(float(lo['amount_egp']))):,} ج.م" if lo.get("amount_egp") is not None else ""
        dur_s = f"/{lo['duration_days']} يوم" if lo.get("duration_days") else ""
        order_bits.append(f"آخر دفعة معتمدة: {lo['plan_id']} {amt_s}{dur_s} ({lo['provider']} بتاريخ {lo['date']})")
    if snapshot.pending_order:
        po = snapshot.pending_order
        amt_p = f"{int(round(float(po['amount_egp']))):,} ج.م" if po.get("amount_egp") is not None else ""
        order_bits.append(f"⚠️ طلب دفع قيد المراجعة: {po['plan_id']} {amt_p} ({po['provider']} بتاريخ {po['date']})")
    if order_bits:
        price_line += " | " + " | ".join(order_bits)
    lines.append(price_line)

    max_pf = 15 if snapshot.has_chat_pro else 5
    syms_str = f" [{', '.join(snapshot.portfolio_symbols)}]" if snapshot.portfolio_symbols else ""
    cash_str = f" | سيولة متاحة: {snapshot.cash_balance:,.0f} ج.م" if snapshot.cash_balance is not None else ""
    auto_str = f" | الأتمتة اليومية النشطة: {snapshot.automation_count} من 5" + (
        f" [{', '.join(snapshot.automation_times)}]" if snapshot.automation_times else ""
    )
    lines.append(f"• المحفظة والأتمتة: {snapshot.portfolio_count} من {max_pf} أسهم{syms_str}{cash_str}{auto_str}")
    lines.append(
        "• قاعدة الخصوصية والأدوات: استخدم هذه البيانات للإجابة بدقة عن أي استفسار يخص حساب العميل أو باقته أو دفعه أو رصيده مع رابط [صفحة الأسعار والاشتراك](/pricing)؛ "
        "وعند طلب تحليل المحفظة أو أسعار أسهمها استدعِ `manage_portfolio` / `get_stock` دائماً؛ "
        "ولا تقحم اسم العميل أو تفاصيل باقته ومحفظته داخل تحليل عام لسهم أو للسوق لم يسأل فيه عن حسابه."
    )
    return "\n".join(lines)


def reply_has_personal_standing_leak(
    reply_text: str,
    snapshot: Optional[CustomerStandingSnapshot] = None,
) -> bool:
    """Return True if reply leaks customer-specific account info and must stay out of shared VIP cache."""
    text = str(reply_text or "")
    if not text:
        return False
    if any(marker in text for marker in _PERSONAL_LEAK_MARKERS):
        return True
    if snapshot and snapshot.display_name:
        clean_name = snapshot.display_name.strip()
        if len(clean_name) >= 4 and clean_name.lower() not in _GENERIC_NAME_TOKENS and clean_name in text:
            return True
    return False
