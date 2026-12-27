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

    @pytest.mark.parametrize("cash,expected", [(5509.89, 99), (5509.90, 100), (5509.91, 100)])
    def test_chat_includes_egx_fees_at_exact_boundary(self, cash, expected):
        from api.agentic_chat.tools_execution import _sync_calculate_position

        row = _sync_calculate_position("COMI", cash=cash, price=55)
        assert row["quantity"] == expected
        assert row["gross_value"] == expected * 55
        assert row["estimated_fees"] == (9.90 if expected == 100 else 9.80)
        assert row["total_cost"] <= cash
        assert row["remaining_cash"] == round(cash - row["total_cost"], 2)

    @pytest.mark.parametrize("cash,price,pct,qty", [
        (1794, 17.94, 100, 100), (220, 1.1, 50, 100), (109.99, 1.1, 100, 99),
    ])
    def test_exact_decimal_sizing(self, cash, price, pct, qty):
        assert calculate_position_size(cash, price, pct).value == qty

    def test_rounded_commission_matches_the_quoted_cost(self):
        result = calculate_position_size(1797.23, 17.94, 100, fee_rate=0.0018)
        assert result.value == 100
        assert result.details["estimated_fees"] == 3.23
        assert result.details["remaining_cash"] == 0
        assert calculate_position_size(1797.22, 17.94, 100, fee_rate=0.0018).value == 99

    @pytest.mark.parametrize("invalid", ["bad", -1, float("nan"), float("inf")])
    def test_invalid_inputs_fail_closed(self, invalid):
        assert not calculate_position_size(100, invalid, 100).ok
        assert not calculate_position_size(100, 10, 100, fee_rate=invalid).ok
        assert not calculate_budget_reconciliation(100, 80, fees=invalid).ok
        assert not calculate_budget_reconciliation(100, 80, sell_value=invalid).ok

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

    def test_cash_after_fees_deducts_commission_once(self):
        result = calculate_budget_reconciliation(133927.32, 113594.16, fees=204.47)
        assert result.value == result.details["cash_after_fees"] == 20128.69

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
