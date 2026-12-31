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


@pytest.mark.parametrize(
    "price_session_date,metadata,expected",
    [
        ("2026-12-31", {}, "سعر محفوظ بتاريخ 2026-12-31، والإغلاق النهائي غير مؤكد"),
        ("2026-12-31", {"final_close_confirmed": "true"}, "الإغلاق النهائي غير مؤكد"),
        ("2026-12-31", {"final_close_confirmed": True}, "إغلاق جلسة 2026-12-31"),
        ("2026-12-31", {"live_quote_available": True, "final_close_confirmed": True}, "لقطة مزوّد"),
        ("2026-12-31", {"price_type": "provider_snapshot", "final_close_confirmed": True}, "لقطة مزوّد"),
        ("2026-12-99", {"final_close_confirmed": True}, "تاريخ السعر غير موثّق"),
        (None, {}, "تاريخ السعر غير موثّق"),
    ],
)
def test_renderer_requires_explicit_close_proof_and_prioritizes_provider_snapshot(
    price_session_date, metadata, expected,
):
    event = {"valuation_mode": "specific_stocks", "fair_value_stocks": [{
        "symbol": "POUL", "valuation_quality": "fundamental", "current_price": 6.34,
        "price_session_date": price_session_date, "fair_value": 10.46, **metadata,
    }]}
    answer = verify_and_guard_reply("ادعاء غير مدعوم لإغلاق نهائي", [event])["reply"]
    assert expected in answer
    assert ("إغلاق جلسة" in answer) == expected.startswith("إغلاق جلسة")
    assert "6.3400" in answer and "10.46" in answer
    assert "ادعاء" not in answer


@pytest.mark.parametrize(
    "price,updated_at,certificate,quote,expected_close,job_reads",
    [
        (6.34, "2026-12-31T09:00:00+00:00", None, None, False, 0),
        (6.34, "2026-12-31T13:00:00+00:00", None, None, False, 1),
        (6.34, None, None, None, False, 0),
        (6.40, "2026-12-31T15:01:56.450963+00:00", "2026-12-31T15:01:55+00:00", None, False, 1),
        (6.40, "2026-12-31T15:01:56.450963+00:00", "2026-12-31T17:01:56.450963+02:00", None, True, 1),
        (6.40, "2026-12-31T15:01:56.450963+00:00", "2026-12-31T17:01:56.450963+02:00",
         {"close": 6.35, "quote_fetched_at": "2026-12-31T14:05:00+02:00"}, False, 0),
    ],
    ids=["incident-intraday", "after-bell-without-certificate", "no-row-timestamp",
         "row-version-mismatch", "exact-post-close-readback", "provider-snapshot"],
)
def test_fair_value_tool_to_chat_close_provenance(
    monkeypatch, price, updated_at, certificate, quote, expected_close, job_reads,
):
    from datetime import datetime
    from types import SimpleNamespace

    from api import recommendation_freshness
    from api.agentic_chat import tools_execution as tools

    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromisoformat("2026-12-31T16:00:00+00:00").astimezone(tz)

    monkeypatch.setattr(recommendation_freshness, "datetime", FixedDatetime)
    day = "2026-12-31"
    tech = {"symbol": "POUL", "date": day, "close": price, "change_pct": 0.5}
    bars = [{**tech, "exchange": "EGX", "open": 6.20, "high": 6.45, "low": 6.16,
             "volume": 92100, "updated_at": updated_at}]
    steps = [{"step": "sync_prices", "status": "success",
              "verified_quotes": {"POUL": certificate}}] if certificate else []
    data = {"stock_technical_indicators": [tech], "stock_prices": bars,
            "stock_fundamentals": [], "daily_job_runs": [{"steps": steps}]}
    executed = []

    class Query:
        def __init__(self, table):
            self.table = table

        def __getattr__(self, name):
            if name in {"select", "eq", "in_", "gte", "lt", "order", "limit"}:
                return lambda *args, **kwargs: self
            raise AttributeError(name)

        def execute(self):
            executed.append(self.table)
            return SimpleNamespace(data=data[self.table])

    fake_db = SimpleNamespace(from_=Query, table=Query)
    monkeypatch.setattr(tools, "_get_sb", lambda: fake_db)
    monkeypatch.setattr(tools, "get_exchange_session_state",
                        lambda _: {"today_str": day, "is_live_session": quote is not None})
    monkeypatch.setattr(tools, "_egx_session_quotes", lambda _: {"POUL": quote} if quote else {})
    monkeypatch.setattr(tools, "_compute_fundamental_fair_value",
                        lambda *a, **kw: (10.46, "fixture", {"valuation_quality": "fundamental"}))
    event = tools._sync_get_fair_value(symbols=["POUL"], market="EGX")
    assert len(event["fair_value_stocks"]) == 1
    row = event["fair_value_stocks"][0]
    assert row["current_price"] == (quote["close"] if quote else price)
    assert row["fair_value"] == 10.46 and row["final_close_confirmed"] is expected_close
    assert executed.count("stock_prices") == 1
    assert executed.count("daily_job_runs") == job_reads

    reply = verify_and_guard_reply("إغلاق جلسة غير مدعوم", [event])["reply"]
    assert ("إغلاق جلسة" in reply) is expected_close
    if quote:
        assert "لقطة مزوّد" in reply
    elif not expected_close:
        assert "سعر محفوظ بتاريخ 2026-12-31" in reply
