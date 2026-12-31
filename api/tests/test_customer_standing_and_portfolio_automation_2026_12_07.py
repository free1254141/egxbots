"""Offline tests for universal ARTORO customer standing and scheduled portfolio automation upgrades."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from api.agentic_chat.customer_standing import (
    format_customer_standing_system_prompt,
    get_customer_standing,
    invalidate_customer_standing_cache,
    reply_has_personal_standing_leak,
)


@contextmanager
def _noop_scope():
    yield {}


class _FakeQuery:
    def __init__(self, table_name: str, tables: dict):
        self._table = table_name
        self._tables = tables

    def select(self, *_a, **_kw):
        return self

    def eq(self, *_a, **_kw):
        return self

    def in_(self, *_a, **_kw):
        return self

    def order(self, *_a, **_kw):
        return self

    def limit(self, *_a, **_kw):
        return self

    def execute(self):
        return SimpleNamespace(data=self._tables.get(self._table, []))


class _FakeSB:
    def __init__(self, tables: dict):
        self._tables = tables

    def table(self, name: str):
        return _FakeQuery(name, self._tables)


def test_customer_standing_100_founder_annual_and_portfolio():
    now = datetime.now(timezone.utc)
    end_dt = (now + timedelta(days=372)).isoformat()
    sb = _FakeSB({
        "profiles": [{
            "display_name": "أستاذ حازم",
            "telegram_chat_id": "8914747813",
            "custom_ai_rules": "تركيز على وقف الخسارة",
            "cash_balance": 25000.0,
        }],
        "subscriptions": [{
            "plan_id": "pro",
            "status": "active",
            "provider": "vodafone_cash",
            "current_period_start": now.isoformat(),
            "current_period_end": end_dt,
        }],
        "subscription_trials": [],
        "local_payment_orders": [{
            "plan_id": "pro_1y",
            "amount_egp": 1000,
            "duration_days": 365,
            "status": "approved",
            "provider": "vodafone_cash",
            "created_at": now.isoformat(),
        }],
        "positions": [{"symbol": f"SYM{i:02d}"} for i in range(1, 16)],
        "scheduled_chat_automations": [
            {"name": "10:30", "scheduled_time": "10:30", "is_active": True},
            {"name": "10:35", "scheduled_time": "10:35", "is_active": True},
            {"name": "12:15", "scheduled_time": "12:15", "is_active": True},
            {"name": "14:00", "scheduled_time": "14:00", "is_active": True},
        ],
    })

    def _mock_price(plan_id: str, user_id: str | None = None, duration_months: int | None = None) -> float:
        if duration_months is None:
            return 100.0
        return float(100 * duration_months)

    with (
        patch("api.payment_common.eligibility_scope", _noop_scope),
        patch("api.payment_common.is_user_eligible_for_50_egp_renewal", return_value=False),
        patch("api.payment_common.is_user_eligible_for_100_egp_renewal", side_effect=lambda uid: uid in ('user-hazem',)),
        patch("api.payment_common.plan_amount_egp", side_effect=_mock_price),
        patch("api.payment_common.GRANDFATHER_GRACE_DAYS", 14),
    ):
        snap = get_customer_standing("user-hazem", sb=sb)

    assert snap is not None
    assert snap.display_name == "أستاذ حازم"
    assert snap.has_chat_pro is True
    assert snap.has_vip_channel is True
    assert snap.founder_monthly_egp == 100
    assert snap.founder_6m_egp == 600
    assert snap.founder_1y_egp == 1200
    assert snap.portfolio_count == 15
    assert snap.automation_count == 4

    prompt = format_customer_standing_system_prompt(
        snapshot=snap,
        is_pro=True,
        remaining_quota=324,
        quota_limit=350,
        user_id="user-hazem",
    )
    assert "أستاذ حازم" in prompt
    assert "الباقة الشاملة Pro" in prompt
    assert "Pro 100 ج.م/شهر" in prompt
    assert "6 شهور 600 ج.م" in prompt
    assert "سنة كاملة 1,200 ج.م" in prompt
    assert "1,000 ج.م/365 يوم" in prompt
    assert "المتبقي حالياً=324 رسالة" in prompt
    assert "15 من 15 أسهم" in prompt
    assert "4 من 5" in prompt


def test_customer_standing_50_founder_chat_only_vip_only_and_lapsed_free_pending():
    now = datetime.now(timezone.utc)

    # 1. 50 EGP Founder
    sb_50 = _FakeSB({
        "profiles": [{"display_name": "عضو مبكر"}],
        "subscriptions": [{"plan_id": "pro", "status": "active", "provider": "easykash", "current_period_end": (now + timedelta(days=20)).isoformat()}],
        "local_payment_orders": [{"plan_id": "pro", "amount_egp": 50, "duration_days": 30, "status": "approved", "provider": "easykash", "created_at": now.isoformat()}],
    })
    with (
        patch("api.payment_common.eligibility_scope", _noop_scope),
        patch("api.payment_common.is_user_eligible_for_50_egp_renewal", side_effect=lambda uid: uid in ('user-50',)),
        patch("api.payment_common.is_user_eligible_for_100_egp_renewal", side_effect=lambda uid: uid in ('user-lapsed',)),
        patch("api.payment_common.plan_amount_egp", side_effect=lambda _p, user_id=None, duration_months=None: 50.0 if duration_months is None else float(50 * duration_months)),
        patch("api.payment_common.GRANDFATHER_GRACE_DAYS", 14),
    ):
        snap50 = get_customer_standing("user-50", sb=sb_50)
    assert snap50 and snap50.founder_monthly_egp == 50 and snap50.founder_6m_egp == 300 and snap50.founder_1y_egp == 600

    # 2. chat_only subscriber
    sb_chat = _FakeSB({
        "subscriptions": [{"plan_id": "chat_only", "status": "active", "provider": "easykash", "current_period_end": (now + timedelta(days=20)).isoformat()}],
    })
    with (
        patch("api.payment_common.eligibility_scope", _noop_scope),
        patch("api.payment_common.is_user_eligible_for_50_egp_renewal", side_effect=lambda uid: uid in ('user-50',)),
        patch("api.payment_common.is_user_eligible_for_100_egp_renewal", side_effect=lambda uid: uid in ('user-lapsed',)),
        patch("api.payment_common.plan_amount_egp", return_value=135.0),
    ):
        snap_chat = get_customer_standing("user-chat", sb=sb_chat)
    assert snap_chat and snap_chat.has_chat_pro is True and snap_chat.has_vip_channel is False
    prompt_chat = format_customer_standing_system_prompt(snapshot=snap_chat, is_pro=True, remaining_quota=340, quota_limit=350, user_id="user-chat")
    assert "بدون قناة تليجرام VIP" in prompt_chat

    # 3. vip_only subscriber
    sb_vip = _FakeSB({
        "subscriptions": [{"plan_id": "vip_only", "status": "active", "provider": "easykash", "current_period_end": (now + timedelta(days=20)).isoformat()}],
    })
    with (
        patch("api.payment_common.eligibility_scope", _noop_scope),
        patch("api.payment_common.is_user_eligible_for_50_egp_renewal", side_effect=lambda uid: uid in ('user-50',)),
        patch("api.payment_common.is_user_eligible_for_100_egp_renewal", side_effect=lambda uid: uid in ('user-lapsed',)),
        patch("api.payment_common.plan_amount_egp", return_value=135.0),
    ):
        snap_vip = get_customer_standing("user-vip", sb=sb_vip)
    assert snap_vip and snap_vip.has_chat_pro is False and snap_vip.has_vip_channel is True

    # 4. Lapsed Founder within 14-day grace + pending order
    sb_lapsed = _FakeSB({
        "subscriptions": [{"plan_id": "pro", "status": "canceled", "provider": "easykash", "current_period_end": (now - timedelta(days=5)).isoformat()}],
        "local_payment_orders": [{"plan_id": "pro", "amount_egp": 100, "duration_days": 30, "status": "pending", "provider": "easykash", "created_at": (now - timedelta(days=1)).isoformat()}],
    })
    with (
        patch("api.payment_common.eligibility_scope", _noop_scope),
        patch("api.payment_common.is_user_eligible_for_50_egp_renewal", side_effect=lambda uid: uid in ('user-50',)),
        patch("api.payment_common.is_user_eligible_for_100_egp_renewal", side_effect=lambda uid: uid in ('user-lapsed',)),
        patch("api.payment_common.plan_amount_egp", side_effect=lambda _p, user_id=None, duration_months=None: 100.0 if duration_months is None else float(100 * duration_months)),
        patch("api.payment_common.GRANDFATHER_GRACE_DAYS", 14),
    ):
        snap_lapsed = get_customer_standing("user-lapsed", sb=sb_lapsed)
    assert snap_lapsed and snap_lapsed.in_founder_grace is True and snap_lapsed.pending_order is not None
    prompt_lapsed = format_customer_standing_system_prompt(snapshot=snap_lapsed, is_pro=False, remaining_quota=5, quota_limit=10, user_id="user-lapsed")
    assert "منتهي منذ" in prompt_lapsed
    assert "طلب دفع قيد المراجعة" in prompt_lapsed

    # 5. Free never-subscribed user with unused trial
    sb_free = _FakeSB({})
    with (
        patch("api.payment_common.eligibility_scope", _noop_scope),
        patch("api.payment_common.is_user_eligible_for_50_egp_renewal", side_effect=lambda uid: uid in ('user-50',)),
        patch("api.payment_common.is_user_eligible_for_100_egp_renewal", side_effect=lambda uid: uid in ('user-lapsed',)),
        patch("api.payment_common.plan_amount_egp", return_value=135.0),
    ):
        snap_free = get_customer_standing("user-free", sb=sb_free)
    assert snap_free and snap_free.trial_available is True and snap_free.founder_monthly_egp is None
    prompt_free = format_customer_standing_system_prompt(snapshot=snap_free, is_pro=False, remaining_quota=7, quota_limit=10, user_id="user-free")
    assert "التجربة المجانية 3 أيام متاحة له" in prompt_free
    assert "Pro 135 ج.م/شهر (6 شهور 675 ج.م | سنة 1,215 ج.م)" in prompt_free


def test_standing_privacy_group_unlinked_magicmock_and_leak_guard():
    # Unlinked private Telegram user
    tg_prompt = format_customer_standing_system_prompt(
        snapshot=None,
        is_pro=False,
        remaining_quota=4,
        quota_limit=10,
        user_id=None,
        telegram_user_id=8914747813,
    )
    assert "غير مربوط بالموقع" in tg_prompt

    # B2B / Group contexts must ALWAYS return ""
    assert format_customer_standing_system_prompt(snapshot=None, is_pro=True, remaining_quota=300, quota_limit=350, user_id="u1", is_b2b=True) == ""
    assert format_customer_standing_system_prompt(snapshot=None, is_pro=True, remaining_quota=300, quota_limit=350, user_id="u1", is_group_context=True) == ""

    # Leak guard blocks personal responses from shared VIP cache, allows generic analysis
    from api.agentic_chat.customer_standing import CustomerStandingSnapshot
    snap = CustomerStandingSnapshot(user_id="u1", display_name="أستاذ حازم")
    assert reply_has_personal_standing_leak("سعرك كمؤسس هو 100 ج.م وتاريخ انتهاء اشتراكك 2027-12-14", snap) is True
    assert reply_has_personal_standing_leak("أهلاً يا أستاذ حازم، سهم فوري فوق المتوسطات", snap) is True
    assert reply_has_personal_standing_leak("#FWRY فوري فوق EMA200 عند 18.76 ج.م بمقاومة 19.79 ج.م.", snap) is False

    # MagicMock resilience (must never raise)
    invalidate_customer_standing_cache("u-magic")
    mock_sb = MagicMock()
    snap_mock = get_customer_standing("u-magic", sb=mock_sb)
    assert snap_mock is not None
    assert snap_mock.portfolio_count == 0


def test_scheduled_automation_values_weights_fair_value_wyckoff_disclosures_and_stop_floor():
    from api import scheduled_automations_worker as worker

    def _fake_sb_req(endpoint: str, **_kw):
        if endpoint.startswith("positions?"):
            return [
                {"symbol": "FWRY", "quantity": 20000, "entry_price": 18.85},
                {"symbol": "ASCM", "quantity": 1000, "entry_price": 57.00},
                {"symbol": "OIH", "quantity": 20000, "entry_price": 2.00},
            ]
        if endpoint.startswith("stocks?"):
            return [
                {"symbol": "FWRY", "name_ar": "فوري"},
                {"symbol": "ASCM", "name_ar": "أسيك للتعدين"},
                {"symbol": "OIH", "name_ar": "أوراسكوم للاستثمار"},
            ]
        if endpoint.startswith("stock_technical_indicators?"):
            return [
                {
                    "symbol": "FWRY", "date": "2026-12-07", "close": 18.76, "change_pct": 0.75,
                    "rsi_14": 71.2, "ema_20": 17.8, "ema_50": 17.87, "ema_200": 17.97,
                    "bb_upper": 19.79, "bb_lower": 16.55, "atr_14": 0.5, "vwap_20": 18.2, "egx_ai_score": 58,
                },
                {
                    "symbol": "ASCM", "date": "2026-12-07", "close": 54.85, "change_pct": -1.5,
                    "rsi_14": 64.3, "ema_20": 52.0, "ema_50": 50.0, "ema_200": 48.0,
                    "bb_upper": 57.44, "bb_lower": 39.52, "atr_14": 2.0, "vwap_20": 54.0, "egx_ai_score": 54,
                },
                {
                    "symbol": "OIH", "date": "2026-12-07", "close": 1.57, "change_pct": -1.2,
                    "rsi_14": 42.3, "ema_20": 1.62, "ema_50": 1.65, "ema_200": 1.60,
                    "bb_upper": 1.78, "bb_lower": 1.46, "atr_14": 0.06, "vwap_20": 1.59, "egx_ai_score": 32,
                },
            ]
        if endpoint.startswith("stock_fundamentals?"):
            return [
                {"symbol": "FWRY", "fund_score": 78, "data": {"eps": 0.95, "bvps": 3.5, "pe": 19.7, "netIncome": 1200}},
                {"symbol": "OIH", "fund_score": 14, "data": {"eps": -0.04, "bvps": 0.9}},
            ]
        if endpoint.startswith("scan_results?"):
            return []
        if endpoint.startswith("stock_prices?"):
            return [
                {"symbol": "FWRY", "high": 19.0, "low": 18.5, "close": 18.76},
                {"symbol": "ASCM", "high": 56.0, "low": 54.0, "close": 54.85},
                {"symbol": "OIH", "high": 1.60, "low": 1.55, "close": 1.57},
            ]
        if endpoint.startswith("egx_disclosures?"):
            # Return 4 disclosures for FWRY + 1 for ASCM; FWRY must be capped at 2!
            return [
                {"symbol": "FWRY", "disclosure_date": "2026-12-07", "title": "إفصاح فوري 1"},
                {"symbol": "FWRY", "disclosure_date": "2026-12-06", "title": "إفصاح فوري 2"},
                {"symbol": "FWRY", "disclosure_date": "2026-12-05", "title": "إفصاح فوري 3 لا يظهر"},
                {"symbol": "FWRY", "disclosure_date": "2026-12-04", "title": "إفصاح فوري 4 لا يظهر"},
                {"symbol": "ASCM", "disclosure_date": "2026-12-07", "title": "إفصاح أسيك المهم"},
            ]
        if endpoint.startswith("stock_scans_summary?"):
            if "select=scan_date" in endpoint:
                return [{"scan_date": "2026-12-07"}]
            return [
                {
                    "symbol": "FWRY", "scan_date": "2026-12-07", "signal": "C_SPRING",
                    "wyckoff_phase": "C_SPRING", "acc_score": 72, "dist_score": 10,
                    "vol_ratio": 2.43, "consecutive_acc_days": 2, "rsi_14": 71.2, "change_pct": 0.75,
                },
                {
                    "symbol": "OIH", "scan_date": "2026-12-07", "signal": "DISTRIBUTION",
                    "wyckoff_phase": "distribution", "acc_score": 15, "dist_score": 68,
                    "vol_ratio": 1.85, "consecutive_dist_days": 3, "rsi_14": 42.3, "change_pct": -1.2,
                },
            ]
        return []

    worker._cached_egx_stocks = []
    try:
        with patch.object(worker, "_supabase_request", side_effect=_fake_sb_req):
            ctx = worker._build_automation_snapshot_context(
                [],
                prompt="حلل أسهم محفظتي بكل الأدوات (فني + مستويات + إفصاحات + تجميع + مصائد + سعر عادل)",
                task_name="تحليل المحفظة",
                user_id="user-hazem",
                in_trading_hours=False,
                market="EGX",
            )
    finally:
        worker._cached_egx_stocks = []

    brief = ctx.brief_text
    # Portfolio totals, per-stock values, weights & >=25% concentration alert
    assert "📌 ملخص القيمة والأوزان:" in brief
    assert "⚠️ تنبيه تركّز رأسمالي: #FWRY يستحوذ على" in brief
    assert "(وزن " in brief
    # Fair value computed & attached from fund_brief_map
    assert "القيمة العادلة:" in brief
    # Portfolio-scoped Wyckoff distribution + Spring alerts
    assert "⚠️ تحذير تصريف مؤسسي / مصيدة ثيران محتملة" in brief
    assert "🟢 مصيدة دببة (Spring)" in brief
    # Disclosure per-symbol cap (<= 2 per symbol so ASCM is included)
    assert "إفصاح فوري 1" in brief
    assert "إفصاح فوري 2" in brief
    assert "إفصاح فوري 3 لا يظهر" not in brief
    assert "إفصاح أسيك المهم" in brief
    # Deep bb_lower (39.52 < 0.85 * 54.85 = 46.62) must NOT be used; falls back to ATR support (51.850) & stop (~50.813)
    assert "دعم 39.520" not in brief
    assert "دعم 51.850" in brief
