"""اختبارات لمحرك الحسابات المحدد (deterministic_calc.py).

هذه الاختبارات تضمن أن كل عملية حسابية تُجرى بواسطة بايثون (وليس بواسطة LLM)
تُعطي نتائج دقيقة ومتكررة deterministically.
"""

import pytest

from api.agentic_chat.deterministic_calc import (
    CalcResult,
    calculate_budget_reconciliation,
    calculate_pnl,
    calculate_position_size,
    calculate_stop_loss,
    determine_rsi_label,
    format_currency,
    validate_symbol_returned,
)


class TestStopLoss:
    """اختبارات حساب وقف الخسارة."""

    def test_stop_loss_basic(self):
        res = calculate_stop_loss(10.0, 5.0, "ج.م")
        assert res.ok is True
        assert res.value == 9.5  # 10 * (1 - 0.05) = 9.5
        assert res.details["loss_per_share"] == 0.5

    def test_stop_loss_zero_entry(self):
        res = calculate_stop_loss(0.0, 5.0, "ج.م")
        assert res.ok is False
        assert "سعر الدخول" in res.error

    def test_stop_loss_invalid_pct(self):
        res = calculate_stop_loss(10.0, 150.0, "ج.م")
        assert res.ok is False

    def test_stop_loss_negative_pct(self):
        res = calculate_stop_loss(10.0, -5.0, "ج.م")
        assert res.ok is False


class TestPositionSize:
    """اختبارات حساب حجم المركز."""

    def test_position_size_basic(self):
        res = calculate_position_size(1000.0, 10.0, 50.0, "ج.م")
        assert res.ok is True
        assert res.value == 50  # 1000 * 0.50 / 10 = 50 shares
        assert res.details["total_value"] == 500.0

    def test_position_size_insufficient_cash(self):
        res = calculate_position_size(5.0, 10.0, 100.0, "ج.م")
        assert res.ok is True
        assert res.value == 0  # 5 / 10 = 0 shares


class TestBudgetReconciliation:
    """اختبارات مطابقة الميزانية."""

    def test_budget_basic(self):
        res = calculate_budget_reconciliation(1000.0, 800.0, 0.0, 10.0, "ج.م")
        assert res.ok is True
        assert res.value == 190.0  # 1000 - 800 - 10 = 190
        assert res.details["budget_match"] is True

    def test_budget_with_sales(self):
        res = calculate_budget_reconciliation(500.0, 300.0, 200.0, 5.0, "ج.م")
        assert res.ok is True
        assert res.value == 395.0  # 500 + 200 - 300 - 5 = 395


class TestPnL:
    """اختبارات حساب الربح/الخسارة."""

    def test_pnl_profit(self):
        res = calculate_pnl(10.0, 12.0, 100, "ج.م")
        assert res.ok is True
        assert res.value == 200.0  # (12 - 10) * 100 = 200
        assert res.details["pnl_pct"] == 20.0
        assert res.details["is_profit"] is True

    def test_pnl_loss(self):
        res = calculate_pnl(10.0, 8.0, 100, "ج.م")
        assert res.ok is True
        assert res.value == -200.0  # (8 - 10) * 100 = -200
        assert res.details["pnl_pct"] == -20.0
        assert res.details["is_profit"] is False


class TestRsiLabel:
    """اختبارات تحديد تسمية RSI."""

    def test_rsi_oversold(self):
        res = determine_rsi_label(25.0)
        assert res.ok is True
        assert res.value == "تشبع بيعي"

    def test_rsi_overbought(self):
        res = determine_rsi_label(75.0)
        assert res.ok is True
        assert res.value == "تشبع شرائي"

    def test_rsi_neutral(self):
        res = determine_rsi_label(50.0)
        assert res.ok is True
        assert res.value == "قوة/ضعف نسبي"

    def test_rsi_boundary_30(self):
        res = determine_rsi_label(30.0)
        assert res.ok is True
        assert res.value == "قوة/ضعف نسبي"  # 30 is not < 30

    def test_rsi_boundary_70(self):
        res = determine_rsi_label(70.0)
        assert res.ok is True
        assert res.value == "قوة/ضعف نسبي"  # 70 is not > 70

    def test_rsi_invalid(self):
        res = determine_rsi_label(150.0)
        assert res.ok is False


class TestSymbolValidation:
    """اختبارات التحقق من تطابق الرموز."""

    def test_valid_match(self):
        ok, err = validate_symbol_returned(["CRST"], ["CRST"])
        assert ok is True
        assert err is None

    def test_valid_subset(self):
        ok, err = validate_symbol_returned(["CRST", "GBCO"], ["CRST"])
        assert ok is True
        assert err is None

    def test_mismatch(self):
        ok, err = validate_symbol_returned(["CRST"], ["IRON"])
        assert ok is False
        assert "تضارب" in err
        assert "CRST" in err
        assert "IRON" in err

    def test_empty_requested(self):
        ok, err = validate_symbol_returned([], ["IRON"])
        assert ok is True
        assert err is None

    def test_empty_returned(self):
        ok, err = validate_symbol_returned(["CRST"], [])
        assert ok is False


class TestFormatCurrency:
    """اختبارات تنسيق العملة."""

    def test_format_positive(self):
        assert format_currency(1234.56, "ج.م") == "1,234.56 ج.م"

    def test_format_negative(self):
        assert format_currency(-1234.56, "ج.م") == "−1,234.56 ج.م"

    def test_format_none(self):
        assert format_currency(None, "ج.م") == "غير متاح"
