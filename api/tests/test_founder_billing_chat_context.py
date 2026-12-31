"""Offline unit tests for personalized Founders billing context in ARTORO chat pipeline."""
from __future__ import annotations

from contextlib import contextmanager
from unittest.mock import patch

from api.agentic_chat.pipeline import (
    _BILLING_QUOTA_QUERY_RE,
    _build_user_billing_context_line,
)


@contextmanager
def _noop_scope():
    yield {}


def test_billing_context_includes_100_egp_founder_pricing():
    def _mock_price(plan_id: str, user_id: str | None = None, duration_months: int | None = None) -> float:
        assert user_id == "founder-100"
        if duration_months is None:
            return 100.0
        return float(100 * duration_months)

    with (
        patch("api.payment_common.eligibility_scope", _noop_scope),
        patch("api.payment_common.is_user_eligible_for_50_egp_renewal", return_value=False),
        patch("api.payment_common.is_user_eligible_for_100_egp_renewal", side_effect=lambda uid: uid in ('founder-100',)),
        patch("api.payment_common.plan_amount_egp", side_effect=_mock_price),
        patch("api.payment_common.GRANDFATHER_GRACE_DAYS", 14),
    ):
        line = _build_user_billing_context_line("founder-100", True, 324, 350)

    assert "100 ج.م/شهر" in line
    assert "600 ج.م" in line
    assert "1,200 ج.م" in line
    assert "14 يوماً" in line
    assert "[صفحة الأسعار والاشتراك](/pricing)" in line
    assert "المتبقي حالياً=324 رسالة" in line


def test_billing_context_includes_50_egp_founder_pricing():
    def _mock_price(plan_id: str, user_id: str | None = None, duration_months: int | None = None) -> float:
        assert user_id == "founder-50"
        if duration_months is None:
            return 50.0
        return float(50 * duration_months)

    with (
        patch("api.payment_common.eligibility_scope", _noop_scope),
        patch("api.payment_common.is_user_eligible_for_50_egp_renewal", side_effect=lambda uid: uid in ('founder-50',)),
        patch("api.payment_common.is_user_eligible_for_100_egp_renewal", return_value=False),
        patch("api.payment_common.plan_amount_egp", side_effect=_mock_price),
        patch("api.payment_common.GRANDFATHER_GRACE_DAYS", 14),
    ):
        line = _build_user_billing_context_line("founder-50", True, 340, 350)

    assert "50 ج.م/شهر" in line
    assert "300 ج.م" in line
    assert "600 ج.م" in line


def test_billing_context_omits_founder_pricing_for_regular_user():
    def _mock_price(plan_id: str, user_id: str | None = None, duration_months: int | None = None) -> float:
        return 135.0

    with (
        patch("api.payment_common.eligibility_scope", _noop_scope),
        patch("api.payment_common.is_user_eligible_for_50_egp_renewal", return_value=False),
        patch("api.payment_common.is_user_eligible_for_100_egp_renewal", return_value=False),
        patch("api.payment_common.plan_amount_egp", side_effect=_mock_price),
    ):
        line = _build_user_billing_context_line("regular-user", False, 8, 10)

    assert "عضو مؤسس مؤهّل" not in line
    assert "باقة مجانية (Free)" in line
    assert "135 ج.م/شهر" not in line  # Regular pricing must not appear as a founder tier.
    assert "المتبقي حالياً=8 رسالة" in line


def test_billing_context_fails_open_when_user_id_missing_or_billing_raises():
    line_no_user = _build_user_billing_context_line(None, True, 300, 350)
    assert "عضو مؤسس مؤهّل" not in line_no_user
    assert "المتبقي حالياً=300 رسالة" in line_no_user

    with (
        patch("api.payment_common.eligibility_scope", _noop_scope),
        patch("api.payment_common.is_user_eligible_for_50_egp_renewal", return_value=False),
        patch("api.payment_common.is_user_eligible_for_100_egp_renewal", return_value=False),
        patch("api.payment_common.plan_amount_egp", side_effect=RuntimeError("db down")),
    ):
        line_err = _build_user_billing_context_line("user-err", True, 300, 350)

    assert "عضو مؤسس مؤهّل" not in line_err
    assert "المتبقي حالياً=300 رسالة" in line_err


def test_billing_quota_query_regex_matches_billing_and_skips_stock_prices():
    assert _BILLING_QUOTA_QUERY_RE.search("طيب ممكن رقم احول عليه انستا والاشتراك السنوى لسه العرض قائم؟")
    assert _BILLING_QUOTA_QUERY_RE.search("سعر التجديد كام؟")
    assert _BILLING_QUOTA_QUERY_RE.search("عرض المؤسسين شغال؟")
    assert not _BILLING_QUOTA_QUERY_RE.search("سعر سهم فوري كام؟")
    assert not _BILLING_QUOTA_QUERY_RE.search("حلل سهم TMGH")
