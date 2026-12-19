import pytest

from api.agentic_chat.output_guard import verify_and_guard_reply
from api.agentic_chat.tools_execution import _publish_fair_value_fields
from api.fair_value_engine import compute_unified_fair_value


def test_ratio_only_does_not_create_fundamentals_from_current_share_price():
    for price in (20, 200):
        inputs = dict(symbol="NIPH", close=price, fund_data={"peRatio": 8, "pbRatio": 2})
        unavailable = compute_unified_fair_value(**inputs)
        technical = compute_unified_fair_value(**inputs, ind={"ema_200": price * .8, "vwap_20": price * .9})
        assert unavailable["valuation_quality"] == "unavailable"
        assert technical["valuation_quality"] == "technical_only"
        for row in (technical, unavailable):
            assert row["status"] == "unrated"
            assert row["eps"] is row["bvps"] is None
        assert _publish_fair_value_fields(technical["fairValue"], technical, {})["fair_value"] is None
        assert _publish_fair_value_fields(unavailable["fairValue"], unavailable, {})["technical_benchmark"] is None


def test_explicit_source_price_is_independent_from_current_quote():
    def value(quote):
        return compute_unified_fair_value(
            symbol="NIPH", close=quote,
            fund_data={"valuationReferencePrice": 95, "peRatio": 10, "pbRatio": 5},
            sector_median_pe=10, sector_median_pb=2.0,
        )
    first, second = value(120), value(150)
    assert first["eps"] == second["eps"] == 9.5
    assert first["bvps"] == second["bvps"] == 19
    assert first["fairValue"] == second["fairValue"]
    assert first["upsidePct"] != second["upsidePct"]


def test_positive_earnings_are_not_losses_just_because_roe_is_negative():
    row = compute_unified_fair_value(
        symbol="NIPH", close=120, fund_data={"eps": 7, "netIncome": 100, "roe": -30, "bookValuePerShare": -15},
    )
    assert not row["isLossMaking"]
    assert row["modelType"] == "pe_multiple"


def test_rated_case_passes_weighted_replay_with_separate_dates():
    row = compute_unified_fair_value(
        symbol="NIPH", close=212.61,
        fund_row={"updated_at": "2026-11-20T12:00:00+02:00",
                  "data": {"eps": 6.2253, "bookValuePerShare": 22.0712}},
        ind={"date": "2026-12-17"}, sector_median_pe=13.05, sector_median_pb=2.6,
    )
    assert row["fairValue"] == pytest.approx(61.54)
    assert row["price_session_date"] == "2026-12-17"
    assert row["fundamentals_updated_at"].startswith("2026-11-20")
    result = {
        "valuation_mode": "specific_stocks",
        "fair_value_stocks": [{**row, "fair_value": row["fairValue"], "current_price": row["currentPrice"],
                               "formula_substitution_ar": row["formulaSubstitutionAr"]}],
    }
    answer = verify_and_guard_reply("unsupported 700", [result])["reply"]
    for required in ("61.54", "212.61", "2026-12-17", "2026-11-20", "0.40", "0.35", "0.25", "مش سعر تنفيذ"):
        assert required in answer
    assert "unsupported" not in answer


def test_ungrounded_benchmark_is_not_presented_as_intrinsic_value():
    evt = {"valuation_mode": "specific_stocks", "fair_value_stocks": [
        {"symbol": "NIPH", "valuation_quality": "technical_only", "current_price": 200, "technical_benchmark": 190}]}
    result = verify_and_guard_reply("السعر العادل 190 جنيه مضمون", [evt])
    assert "مرجع فني فقط" in result["reply"]
    assert "لم يُصنّف" in result["reply"]
    assert "مضمون" not in result["reply"]
