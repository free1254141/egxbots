"""Parity tests for the Python twin of the web composite score.

Source of truth: ``web/src/lib/ai/stock-scoring.ts::calculateStockCompositeScore``.
Each case below mirrors the TS branches (30 / 25 / 20 / 15 / 10 axes).
"""

from __future__ import annotations

import pytest

from api.stock_scoring import (
    calculate_stock_composite_score,
    normalize_king_ai_pct,
)


class TestKingNormalization:
    @pytest.mark.parametrize(
        "raw,expected",
        [
            (0.67, 0.67),
            (67.2, 0.672),
            (None, None),
            ("", None),
            (True, None),
            (4.5, 0.45),
        ],
    )
    def test_normalize(self, raw, expected):
        got = normalize_king_ai_pct(raw)
        if expected is None:
            assert got is None
        else:
            assert got == pytest.approx(expected, abs=1e-6)


class TestTechnicalAxis:
    def test_healthy_trend_full_technical_points(self):
        res = calculate_stock_composite_score(
            {
                "close": 10.0,
                "ema_50": 9.0,
                "ema_200": 8.0,
                "rsi_14": 55.0,
                "macd_histogram": 0.2,
            }
        )
        assert res.technical_momentum == 8 + 8 + 7 + 7

    def test_overbought_rsi_and_negative_macd_lose_points(self):
        res = calculate_stock_composite_score(
            {
                "close": 10.0,
                "ema_50": 9.0,
                "ema_200": 8.0,
                "rsi_14": 74.0,
                "macd_histogram": -0.2,
            }
        )
        assert res.technical_momentum == 8 + 8 + 2 + 1

    def test_missing_indicators_are_neutral(self):
        res = calculate_stock_composite_score({})
        # close missing => 8; rsi 4; macd 4
        assert res.technical_momentum == 16


class TestKingAxis:
    @pytest.mark.parametrize(
        "king,expected",
        [
            (0.70, 25),
            (0.60, 21),
            (0.52, 15),
            (0.45, 9),
            (0.30, 4),
            (None, 13),
        ],
    )
    def test_buckets(self, king, expected):
        assert calculate_stock_composite_score({"king_ai_score": king}).king_ai_confidence == expected

    def test_percentage_scale_is_accepted(self):
        assert calculate_stock_composite_score({"king_ai_score": 70.0}).king_ai_confidence == 25


class TestValuationAxis:
    def test_cheap_and_profitable(self):
        res = calculate_stock_composite_score({"pe_ratio": 7.0, "eps": 1.2})
        assert res.financial_valuation == 20

    def test_loss_making_expensive(self):
        res = calculate_stock_composite_score({"pe_ratio": 40.0, "eps": -0.5})
        assert res.financial_valuation == 1

    def test_missing_inputs_default_to_half(self):
        assert calculate_stock_composite_score({}).financial_valuation == 10


class TestWyckoffAxis:
    def test_strong_accumulation_with_volume_burst(self):
        res = calculate_stock_composite_score(
            {"acc_score": 85.0, "consecutive_acc_days": 3, "r_vol": 2.4}
        )
        assert res.wyckoff_accumulation == 8 + 2 + 5

    def test_quiet_volume_and_missing_acc(self):
        res = calculate_stock_composite_score({"r_vol": 0.5})
        assert res.wyckoff_accumulation == 4 + 1


class TestShariaAxis:
    def test_compliant(self):
        assert calculate_stock_composite_score({"is_sharia_compliant": True}).sharia_and_liquidity == 10

    def test_non_compliant(self):
        assert calculate_stock_composite_score({"is_sharia_compliant": False}).sharia_and_liquidity == 4

    def test_unknown(self):
        assert calculate_stock_composite_score({}).sharia_and_liquidity == 7


class TestGradeBoundaries:
    @pytest.mark.parametrize(
        "data,total,grade",
        [
            # tech 23 + king 25 + val 20 + wyck 15 + sharia 10 = 93
            (
                {
                    "close": 10.0,
                    "ema_50": 9.0,
                    "ema_200": 8.0,
                    "rsi_14": 74.0,
                    "macd_histogram": 0.2,
                    "king_ai_score": 0.70,
                    "pe_ratio": 7.0,
                    "eps": 1.2,
                    "acc_score": 85.0,
                    "consecutive_acc_days": 3,
                    "r_vol": 2.5,
                    "is_sharia_compliant": True,
                },
                95,
                "A+",
            ),
        ],
    )
    def test_high_score(self, data, total, grade):
        res = calculate_stock_composite_score(data)
        assert res.total_score == total
        assert res.grade == grade

    def test_weak_stock_is_d(self):
        res = calculate_stock_composite_score(
            {
                "close": 5.0,
                "ema_50": 6.0,
                "ema_200": 7.0,
                "rsi_14": 30.0,
                "macd_histogram": -0.5,
                "king_ai_score": 0.30,
                "pe_ratio": 40.0,
                "eps": -0.1,
                "acc_score": 10.0,
                "r_vol": 0.4,
                "is_sharia_compliant": False,
            }
        )
        # tech 0+0+5+1=6, king 4, val 1+0=1, wyck 2+0+1=3, sharia 4 => 18
        assert res.total_score == 18
        assert res.grade == "D"
        assert "مخاطرة مرتفعة" in res.verdict_label

    def test_summary_mentions_all_axes(self):
        res = calculate_stock_composite_score({"close": 10.0})
        text = res.summary_ar
        assert "/30" in text and "/25" in text and "/20" in text and "/15" in text and "/10" in text

    def test_as_dict_exposes_prompt_keys(self):
        payload = calculate_stock_composite_score({"close": 10.0}).as_dict()
        assert payload["composite_score"] == payload["composite_parts"]["technical"] + payload["composite_parts"]["king_ai"] + payload["composite_parts"]["valuation"] + payload["composite_parts"]["wyckoff"] + payload["composite_parts"]["sharia"]
        assert payload["composite_grade"] in {"A+", "A", "B", "C", "D"}
        assert "سكور تقييم السهم" in payload["composite_breakdown"]
