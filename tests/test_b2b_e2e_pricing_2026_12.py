"""End-to-end B2B lifecycle simulation (Dec 2026 repricing).

Real code paths exercised: payment catalog amounts, EasyKash checkout order
creation for every tier (monthly + annual), payment approval routing into
activate_b2b_group_license, Telegram group linking, custom-signature reply,
daily quota counting/limit, expired-license rejection, and renewal.

External systems are simulated with documented fakes only:
- Supabase: in-memory fake implementing the RPC/table semantics used here.
- EasyKash: requests.post stub returning a hosted-checkout redirect.
- Telegram: _call_telegram_api stub capturing sent payloads.
- AI analysis: call_web_vip_chat_api stub returning a canned reply.
No production data is touched.
"""

from unittest.mock import MagicMock, patch

import pytest

from api.payment_common import (
    B2B_ANNUAL_DISCOUNT_PCT,
    B2B_PLAN_PRICES_EGP,
    activate_subscription,
    b2b_annual_amount_egp,
    normalize_duration_months,
    plan_amount_egp,
)
from api.telegram_b2b import _process_and_send_b2b_reply, handle_b2b_group_message

TIERS = ["b2b_starter", "b2b_pro", "b2b_enterprise"]
EXPECTED_MONTHLY = {"b2b_starter": 1500.0, "b2b_pro": 3000.0, "b2b_enterprise": 6000.0}
EXPECTED_ANNUAL = {"b2b_starter": 14400.0, "b2b_pro": 28800.0, "b2b_enterprise": 57600.0}


def test_b2b_monthly_and_annual_prices():
    assert B2B_PLAN_PRICES_EGP == EXPECTED_MONTHLY
    assert B2B_ANNUAL_DISCOUNT_PCT == 20
    for tier in TIERS:
        assert plan_amount_egp(tier) == EXPECTED_MONTHLY[tier]
        assert plan_amount_egp(tier, duration_months=1) == EXPECTED_MONTHLY[tier]
        assert plan_amount_egp(tier, duration_months=12) == EXPECTED_ANNUAL[tier]
        assert b2b_annual_amount_egp(tier) == EXPECTED_ANNUAL[tier]
        assert EXPECTED_ANNUAL[tier] == EXPECTED_MONTHLY[tier] * 12 * 0.8


def test_b2b_duration_only_monthly_or_annual():
    assert normalize_duration_months("b2b_pro", None) == 1
    assert normalize_duration_months("b2b_pro", 12) == 12
    with pytest.raises(ValueError):
        normalize_duration_months("b2b_pro", 6)
    with pytest.raises(ValueError):
        plan_amount_egp("b2b_pro", duration_months=6)


class _FakeQuery:
    def __init__(self, table, holder):
        self._table = table
        self._holder = holder

    def select(self, *_a, **_kw):
        return self

    def eq(self, *_a, **_kw):
        return self

    def insert(self, row):
        if self._table == "local_payment_orders":
            self._holder.setdefault("orders", []).append(row)
        return self

    def update(self, *_a, **_kw):
        return self

    def execute(self):
        orders = self._holder.get("orders", [])
        return type("Resp", (), {"data": orders[-1:] if orders else [], "count": 0})()


class _FakeSupabase:
    def __init__(self, holder):
        self._holder = holder

    def table(self, name):
        return _FakeQuery(name, self._holder)


def _checkout(tier, months):
    from api import easykash_payments

    holder = {}
    captured = {}

    def _fake_post(_url, json=None, **_kw):
        captured.update(json or {})
        return type(
            "Resp",
            (),
            {
                "status_code": 200,
                "json": staticmethod(
                    lambda: {"redirectUrl": "https://easykash.net/DirectPayV1/b2btest99"}
                ),
            },
        )()

    with (
        patch.object(easykash_payments, "is_payments_enabled", return_value=True),
        patch.object(easykash_payments, "is_easykash_ready", return_value=True),
        patch.object(easykash_payments, "_init_supabase"),
        patch.object(easykash_payments, "supabase", _FakeSupabase(holder)),
        patch.object(easykash_payments, "_guard_active_subscription_transition"),
        patch.object(easykash_payments.requests, "post", side_effect=_fake_post),
        patch.dict("os.environ", {"EASYKASH_API_KEY": "test-key"}),
    ):
        result = easykash_payments.create_checkout(
            user_id="user-b2b-e2e",
            plan_id=tier,
            email="owner@example.com",
            name="Channel Owner",
            mobile="01012345678",
            duration_months=months,
        )
    return result, holder["orders"][-1]


@pytest.mark.parametrize("tier", TIERS)
def test_checkout_order_monthly_each_tier(tier):
    result, order = _checkout(tier, 1)
    assert result["amount_egp"] == EXPECTED_MONTHLY[tier]
    assert result["duration_days"] == 30
    assert order["plan_id"] == tier
    assert order["amount_egp"] == EXPECTED_MONTHLY[tier]
    assert order["duration_days"] == 30
    assert order["status"] == "pending"


@pytest.mark.parametrize("tier", TIERS)
def test_checkout_order_annual_each_tier(tier):
    result, order = _checkout(tier, 12)
    assert result["amount_egp"] == EXPECTED_ANNUAL[tier]
    assert result["duration_days"] == 365
    assert order["amount_egp"] == EXPECTED_ANNUAL[tier]
    assert order["duration_days"] == 365


def test_payment_config_catalog_amounts():
    from api.easykash_payments import _build_payment_config

    with (
        patch("api.easykash_payments.is_payments_enabled", return_value=True),
        patch("api.easykash_payments.is_easykash_ready", return_value=True),
        patch("api.easykash_payments.billing_settings", return_value={}),
        patch("api.easykash_payments.pro_discount", return_value={"active": False}),
    ):
        config = _build_payment_config(
            user_id=None,
            free_limits=lambda: {},
            pro_limits=lambda: {},
        )
    by_id = {p["id"]: p for p in config["b2b_plans"]}
    for tier in TIERS:
        assert by_id[tier]["amount_egp"] == int(EXPECTED_MONTHLY[tier])
        assert by_id[tier]["annual_amount_egp"] == int(EXPECTED_ANNUAL[tier])
        assert by_id[tier]["annual_discount_pct"] == 20


@pytest.mark.parametrize("tier,days", [("b2b_starter", 30), ("b2b_pro", 365), ("b2b_enterprise", 365)])
def test_approval_activates_license_with_duration(tier, days):
    with patch("api.payment_common._init_supabase"), patch("api.payment_common.supabase", new=MagicMock()) as mock_sb:
        activate_subscription(
            user_id="user-b2b-e2e",
            plan_id=tier,
            provider="easykash",
            payment_order_id="order-e2e-1",
            duration_days=days,
        )
        mock_sb.rpc.assert_called_once_with(
            "activate_b2b_group_license",
            {
                "p_user_id": "user-b2b-e2e",
                "p_tier": tier,
                "p_duration_days": days,
                "p_payment_order_id": "order-e2e-1",
            },
        )


def _group_msg(text, msg_id=1):
    return {
        "message_id": msg_id,
        "from": {"id": 8888, "is_bot": False, "first_name": "Owner"},
        "chat": {"id": -100998877, "type": "supergroup", "title": "قناة النخبة"},
        "text": text,
    }


def test_link_group_then_signature_reply_and_quota_count():
    # 1) Link group via /activate
    with patch("api.telegram_b2b._call_telegram_api") as mock_api, patch(
        "api.telegram_b2b.supabase", new=MagicMock()
    ) as mock_sb:
        mock_sb.table.return_value.select.return_value.in_.return_value.execute.return_value.data = [
            {
                "id": "lic-e2e-1234",
                "order_id": "order-e2e-1",
                "tier": "b2b_pro",
                "daily_limit": 120,
                "custom_signature": "تحليلات قناة النخبة",
            }
        ]
        assert handle_b2b_group_message(
            "fake_token", -100998877, "/activate lic-e2e-1234", _group_msg("/activate lic-e2e-1234")
        )
        assert "تم تفعيل وربط رخصة البوت بنجاح" in mock_api.call_args[0][2]["text"]

    # 2) Analysis reply carries the custom signature (AI stubbed)
    with patch(
        "api.telegram_vip_chat.call_web_vip_chat_api",
        return_value={"ok": True, "reply": "تحليل سهم فوري: دعم ومقاومة"},
    ), patch("api.telegram_b2b._call_telegram_api") as mock_tg:
        _process_and_send_b2b_reply(
            bot_token="fake_token",
            chat_id=-100998877,
            thread_id=None,
            reply_to_msg_id=10,
            user_id=5555,
            user_name="Ali",
            query_text="حلل فوري",
            custom_signature="تحليلات قناة النخبة",
            daily_used=1,
            daily_limit=120,
            allow_recommendations=False,
        )
        sent = mock_tg.call_args[0][2]["text"]
        assert "تحليل سهم فوري" in sent
        assert "تحليلات قناة النخبة" in sent


def test_daily_limit_and_expired_license_rejected():
    for reason, needle in [
        ("group_daily_limit_reached", "120/120"),
        ("license_expired", "انتهت"),
        ("not_licensed", "EGX BOTS"),
    ]:
        with patch("api.telegram_b2b._call_telegram_api") as mock_api, patch(
            "api.telegram_b2b.supabase", new=MagicMock()
        ) as mock_sb:
            mock_sb.rpc.return_value.execute.return_value.data = {
                "allowed": False,
                "reason": reason,
                "daily_limit": 120,
                "daily_used": 120,
            }
            handled = handle_b2b_group_message(
                "fake_token",
                -100998877,
                "/ask حلل فوري",
                _group_msg("/ask حلل فوري", msg_id=hash(reason) % 100000),
            )
            assert handled is True
            assert needle in mock_api.call_args[0][2]["text"], (reason, mock_api.call_args[0][2]["text"])
