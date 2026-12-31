"""Offline acceptance: portfolio data -> real optimizer -> published rotation text/visuals."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from api.agentic_chat import pipeline, tools_execution as te
from api.agentic_chat.output_guard import verify_and_guard_reply


class MemoryRows:
    def __init__(self, rows):
        self.rows = list(rows)

    def select(self, *_):
        return self

    def eq(self, key, value):
        self.rows = [r for r in self.rows if r.get(key) == value]
        return self

    def in_(self, key, values):
        self.rows = [r for r in self.rows if r.get(key) in values]
        return self

    def gte(self, *_):
        return self

    def order(self, key, desc=False):
        self.rows.sort(key=lambda r: r.get(key) or "", reverse=desc)
        return self

    def limit(self, count):
        self.rows = self.rows[:count]
        return self

    def execute(self):
        return SimpleNamespace(data=self.rows)


class MemoryPortfolio:
    def __init__(self, count=3, scale=1):
        names = ["AALR", "CCAP", "ABUK"] + [f"FIX{i:02}" for i in range(3, count)]
        prices = [206.51, 5.53, 68.01] + [25 + i for i in range(3, count)]
        self.holdings = [
            {"symbol": sym, "quantity": scale * (90 if i == 2 else 3 + i),
             "entry_price": price * (0.9 if i != 1 else 1.2), "user_id": "portfolio-test",
             "status": "open", "exchange": "EGX"}
            for i, (sym, price) in enumerate(zip(names[:count], prices))
        ]
        self.data = {
            "positions": self.holdings,
            "profiles": [{"id": "portfolio-test", "cash_balance": 320 * scale}],
            "stock_prices": [
                {"symbol": sym, "exchange": "EGX", "date": day, "close": px, "volume": 1_500_000}
                for sym, price in zip(names[:count], prices)
                for day, px in [("2026-12-16", price), ("2026-12-15", price / 0.9908), ("2026-12-14", price * 1.01)]
            ],
            "stock_technical_indicators": [
                {"symbol": sym, "exchange": "EGX", "date": "2026-12-15", "close": price * 0.97,
                 "change_pct": -2.41, "ema_50": price * 0.8, "ema_200": price * 0.7}
                for sym, price in zip(names[:count], prices)
            ],
            "stock_fundamentals": [
                {"symbol": sym, "exchange": "EGX", "fund_score": 75, "data": {
                    "netIncome": 26_346_703, "roe": -0.2, "eps": 1.0,
                    "bookValuePerShare": -1 if sym == "CCAP" else 20,
                }}
                for sym in names[:count]
            ],
            "stocks": [{"symbol": sym, "exchange": "EGX", "name": sym} for sym in names[:count]],
        }

    def from_(self, table):
        return MemoryRows(self.data.get(table, []))


@pytest.fixture
def run_tools():
    def run(db, min_cash_pct=None):
        with (
            patch.object(te, "_get_sb", return_value=db),
            patch.object(te, "_get_sb_for_market", return_value=db),
            patch.object(te, "_resolve_symbol_and_market", side_effect=lambda sym, **kwargs: (sym, "EGX")),
            patch.object(te, "_lookup_upcoming_dividend", return_value=None),
            patch("api.routers.offload_public._get_fair_value", return_value={}),
        ):
            saved = te._build_portfolio_view_payload(db, db.holdings, [], db.data["profiles"][0]["cash_balance"])
            plan = asyncio.run(te.execute_optimize_portfolio("portfolio-test", use_my_portfolio=True, market="EGX", min_cash_pct=min_cash_pct))
        return saved, plan
    return run


@pytest.mark.parametrize("count,scale", [(1, 1), (3, 1), (12, 20), (20, 1000)])
def test_real_tools_reconcile_small_and_large_rotation(count, scale, run_tools):
    db = MemoryPortfolio(count, scale)
    view, plan = run_tools(db)
    assert view["totals"]["price_as_of"] == "2026-12-16"
    assert view["positions"][0]["last_price"] == 206.51
    assert view["positions"][0]["change_pct"] == -0.92
    assert view["positions"][0]["profit_pct"] > 0
    assert view["positions"][0]["is_loss_making"] is False
    assert plan["status"] == "success", plan
    timings = plan["stage_timings_ms"]
    assert set(timings) == {"resolve_holdings_ms", "market_data_ms",
                            "assemble_assets_ms", "optimize_ms", "enrich_ms", "total_ms"}
    assert all(isinstance(v, float) and v >= 0 for v in timings.values())
    assert timings["total_ms"] >= timings["resolve_holdings_ms"]
    assert plan["priceAsOf"] == "2026-12-16"
    assert plan["beforeHoldingsValue"] == pytest.approx(view["totals"]["market_value"], abs=0.03)
    math = plan["optimization"]
    trades = math["tradeSummary"]
    assert len(math["allocations"]) == count
    assert plan["startingCash"] + trades["totalSellValue"] - trades["totalBuyValue"] - math["estimatedFees"] == pytest.approx(math["cashAfterFees"], abs=0.02)
    rendered = verify_and_guard_reply("WRONG 22,976", [view, plan])["reply"]
    assert rendered.count("|") >= 7 * count
    assert "WRONG" not in rendered
    assert "2026-12-16" in rendered
    assert "لم تُنفّذ" in rendered
    for allocation in math["allocations"]:
        if allocation["action"] in ("BUY", "SELL"):
            assert f"| {allocation['symbol']} |" in rendered


def test_missing_price_does_not_erase_one_held_position(run_tools):
    db = MemoryPortfolio(3)
    for table in ("stock_prices", "stock_technical_indicators"):
        db.data[table] = [r for r in db.data[table] if r["symbol"] != "CCAP"]
    view, plan = run_tools(db)
    assert view["totals"]["equity"] is None
    assert plan["missingHeldSymbols"] == ["CCAP"]
    assert "22,976" not in verify_and_guard_reply("22,976", [view, plan])["reply"]


def test_mixed_sessions_and_zero_trades_are_not_a_funded_sale(run_tools):
    db = MemoryPortfolio(3)
    db.data["stock_prices"] = [r for r in db.data["stock_prices"] if not (r["symbol"] == "CCAP" and r["date"] == "2026-12-16")]
    view, plan = run_tools(db)
    assert view["totals"]["price_as_of"] is None
    assert plan["priceDates"] == ["2026-12-15", "2026-12-16"]
    assert "جلسات مختلفة" in verify_and_guard_reply("بيع مؤكد", [view, plan])["reply"]

    db = MemoryPortfolio(3)
    for row in db.data["stock_prices"]:
        if row["symbol"] == "CCAP":
            row["volume"] = 0
    view, plan = run_tools(db)
    assert plan["status"] == "success", plan
    assert plan["partialRotation"] and [r["symbol"] for r in plan["frozenHoldings"]] == ["CCAP"]
    assert plan["frozenHoldings"][0]["shares"] == 4
    assert plan["frozenHoldingsValue"] == pytest.approx(22.12)
    assert not any(r["symbol"] == "CCAP" for r in plan["optimization"]["allocations"])
    opt = plan["optimization"]
    assert opt["constraints"]["minCashPct"] == pytest.approx(5)
    assert opt["cashAfterFees"] >= 0.05 * (opt["postFeeEquity"] + plan["frozenHoldingsValue"])
    assert plan["fullPortfolioBeforeHoldingsValue"] == pytest.approx(
        plan["beforeHoldingsValue"] + plan["frozenHoldingsValue"], abs=0.02
    )
    reply = verify_and_guard_reply("حصة CCAP اتباعت", [view, plan])["reply"]
    assert "تدوير جزئي" in reply and "CCAP (4 سهم)" in reply and "حصة CCAP اتباعت" not in reply
    # No cash proceeds or allocation from the frozen stock.
    assert "CCAP" not in opt["tradeSummary"]["sellSymbols"]
    assert "CCAP" in view["portfolio_rotation_matrix"]["unfunded_exit_symbols"]
    assert view["portfolio_rotation_matrix"]["exit_priority_cash_freed"] == 0


def test_all_frozen_withholds_plan_and_never_sells(run_tools):
    db = MemoryPortfolio(1)
    for row in db.data["stock_prices"]:
        row["volume"] = 0
    _, plan = run_tools(db)
    assert plan["status"] == "error" and plan["rotationBlocked"]
    assert plan["zeroLiquidityHeldSymbols"] == ["AALR"]
    assert "optimization" not in plan


def test_explicit_zero_reserve_is_not_overwritten(run_tools):
    _, plan = run_tools(MemoryPortfolio(3), min_cash_pct=0)
    assert plan["status"] == "success"
    assert plan["optimization"]["constraints"]["minCashPct"] == 0


def test_visual_payload_includes_all_60_rows_without_cutting_denominator():
    view = {"operation": "view", "positions": [{"symbol": f"FIX{i}", "market_value": 1000} for i in range(60)]}
    visuals = {}
    pipeline._collect_structured_outputs(view, [], [], visuals)
    assert len(visuals["portfolio"]["positions"]) == 60


def test_limit_and_fractional_positions_do_not_create_incomplete_trades(run_tools):
    _, big = run_tools(MemoryPortfolio(21, 1000))
    assert big["portfolioRotation"] and big["status"] == "error"
    assert "20" in verify_and_guard_reply("بيع مؤكد", [big])["reply"]

    db = MemoryPortfolio(3)
    db.holdings[0]["quantity"] = 3.6
    _, plan = run_tools(db)
    assert plan["fractionalHeldSymbols"] == ["AALR"]
    assert "لم نقرّبها" in verify_and_guard_reply("بيع 4", [plan])["reply"]


def test_snapshot_only_cannot_publish_a_fake_rotation(run_tools):
    view, _ = run_tools(MemoryPortfolio(3))
    result = verify_and_guard_reply("أولوية خروج: 22,976", [view])
    assert result["block_cache"]
    assert "لم تُحسب أوامر بيع أو شراء" in result["reply"]
    assert "22,976" not in result["reply"]


def test_portfolio_view_blocks_unsupported_levels_instead_of_snapshot(run_tools):
    view, _ = run_tools(MemoryPortfolio(3))
    analysis = "| السهم | الدعم | المقاومة |\n|---|---:|---:|\n| ABUK | 65 | 75 |"
    result = verify_and_guard_reply(analysis, [view])
    assert "65" not in result["reply"]
    assert "portfolio_levels_without_stock_evidence" in result["warnings"]
    assert "لقطة المحفظة" not in result["reply"]


def test_portfolio_view_preserves_detailed_commentary(run_tools):
    view, _ = run_tools(MemoryPortfolio(3))
    analysis = "المحفظة فيها تركّز مرتفع في ABUK، ويحتاج المستخدم مراجعة المخاطر."
    result = verify_and_guard_reply(analysis, [view])["reply"]
    assert result.startswith(analysis)
    assert "لقطة المحفظة" not in result


def test_model_reviews_missing_portfolio_levels_without_keyword_router():
    import json

    class Client:
        async def post(self, _url, **kwargs):
            prompt = kwargs["json"]["messages"][0]["content"]
            assert "دعوم أسهمي كلها" in prompt
            assert "ABUK" in prompt and "CCAP" in prompt
            return SimpleNamespace(status_code=200, json=lambda: {
                "choices": [{"message": {"content": json.dumps({
                    "requires_tools": True, "tool_names": ["get_stock_levels"],
                    "reason": "view lacks technical levels",
                })}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20},
            })

    verdict = asyncio.run(pipeline._review_tool_free_draft(
        Client(), {}, "دعوم أسهمي كلها", "قيمة المحفظة 100 جنيه",
        ["manage_portfolio", "get_stock_levels"],
        evidence_summary="manage_portfolio(view): ABUK, CCAP",
    ))
    assert verdict["requires_tools"] is True
    assert verdict["tool_names"] == ["get_stock_levels"]


def test_incident_prices_and_quantities_replay(run_tools):
    db = MemoryPortfolio(12, 1)
    # Replay the three visible quantities and session closes; the other nine are synthetic.
    for row, shares in zip(db.holdings, [100, 500, 1888]):
        row["quantity"] = shares
    db.data["profiles"][0]["cash_balance"] = 20_000
    view, plan = run_tools(db)
    positions = {p["symbol"]: p for p in view["positions"]}
    assert positions["ABUK"]["market_value"] == 128_402.88
    assert positions["CCAP"]["market_value"] + positions["AALR"]["market_value"] == 23_416
    assert positions["AALR"]["change_pct"] == -0.92
    assert positions["AALR"]["profit_value"] > 0 and not positions["AALR"]["is_loss_making"]
    assert plan["beforeHoldingsValue"] == pytest.approx(view["totals"]["market_value"], abs=0.01)
    rendered = verify_and_guard_reply("صفِّ المركزين لتحرير 22,976 جنيهًا", [view, plan])["reply"]
    assert "22,976" not in rendered
    assert "| AALR |" in rendered
    assert "| ABUK |" in rendered


def test_large_order_never_speeds_past_ten_percent_daily_volume():
    from api.portfolio_or_optimizer import AssetInput, optimize_portfolio_or
    assets = [
        AssetInput(symbol="LARGE", price=10, current_shares=1_000_000, max_weight_override=0,
                   avg_daily_volume=10_000, name_ar="Large", sector="Other"),
        AssetInput(symbol="LOW", price=10, current_shares=2, max_weight_override=0,
                   avg_daily_volume=3, name_ar="Thin", sector="Other"),
    ]
    plan = optimize_portfolio_or(assets, total_capital=10_000_020)
    rows = {r["symbol"]: r for r in plan["allocations"]}
    block = rows["LARGE"]["executionPlan"]
    assert block["sessions"] == 1_000
    assert block["sharesPerSession"] <= 1_000
    assert block["participationPct"] <= 10
    assert rows["LOW"]["executionPlan"]["sessions"] is None

@pytest.mark.parametrize("min_cash_pct", [10.0, 10.05, 43.0])
def test_cash_floor_uses_actual_integer_orders_and_final_fees(run_tools, min_cash_pct):
    _, plan = run_tools(MemoryPortfolio(12, 20), min_cash_pct)
    assert plan["status"] == "success", plan
    opt = plan["optimization"]
    assert opt["cashAfterFees"] >= opt["postFeeEquity"] * min_cash_pct / 100
    assert opt["cashAfterFees"] >= opt["requiredCashAfterFees"]
    rendered = verify_and_guard_reply("generated", [plan])["reply"]
    assert " | سعر السهم " in rendered
    assert "لم تُنفّذ أي عملية" in rendered
    # A reconciled but noncompliant plan must never publish its execution rows.
    opt["constraints"]["minCashPct"] = min(80, opt["cashAfterFeesPct"] + 0.5)
    rejected = verify_and_guard_reply("generated", [plan])["reply"]
    assert "الحد الأدنى المطلوب للكاش" in rejected
    assert "| السهم |" not in rejected


@pytest.mark.parametrize("question", [
    "حلل فورى بعد اغلاق اليوم مع دراسة السيولة والتجميع المؤسسى وقل لى الخلاصة والاهداف حتى نهاية ديسمبر ٢٠٢٦ وحتى نهاية مارس ٢٠٢٧",
    "حلل ELEC وحدد اهدافة حتى نهاية يناير ٢٠٢٧ مع دراسة هل كون نماذج فنية ودراسة السيولة والتجميع المؤسسى",
    "السيولة الذكية على سهم غبور فقط",
])
def test_custom_stock_questions_skip_market_presets(question):
    from api.agentic_chat.analysis_cache import build_analysis_cache_key, is_cache_write_intent_safe
    assert build_analysis_cache_key(question) is None
    assert not is_cache_write_intent_safe(question, "vip_accumulation")


def test_frozen_position_and_cash_share_one_equity_basis(run_tools):
    db = MemoryPortfolio(3, 250)
    for row in db.data["stock_prices"]:
        if row["symbol"] == "CCAP":
            row["volume"] = 0
    view, plan = run_tools(db, 10)
    opt = plan["optimization"]
    reply = verify_and_guard_reply("BAD", [view, plan])["reply"]
    before = view["totals"]["equity"]
    after = before - opt["estimatedFees"]
    assert opt["cashAfterFeesPct"] == pytest.approx(100 * opt["cashAfterFees"] / after, abs=0.0001)
    assert "اختبار انزلاق" in reply
    for row in opt["allocations"]:
        current = row["price"] * row["currentShares"] * 100 / before
        target = row["price"] * row["targetShares"] * 100 / after
        assert f"| {row['symbol']} | {current:.2f}% | {target:.2f}% |" in reply
    assert f"{plan['frozenHoldingsValue'] * 100 / after:.2f}%" in reply


@pytest.mark.parametrize("damage", ["duplicate", "fraction", "balance", "commission"])
def test_corrupt_ledger_never_displays_trades(run_tools, damage):
    view, plan = run_tools(MemoryPortfolio())
    opt = plan["optimization"]
    rows = opt["allocations"]
    if damage == "duplicate":
        rows[1]["symbol"] = rows[0]["symbol"].lower()
    elif damage == "fraction":
        rows[0]["targetShares"] += 0.25
    elif damage == "balance":
        rows[0]["targetShares"] += 1
        rows[0]["currentShares"] += 1
    else:
        opt["feeRatePct"] += 0.5
    reply = verify_and_guard_reply("BAD", [view, plan])["reply"]
    assert "لم تجتز" in reply and "| السهم |" not in reply


def test_stress_buffer_trims_only_buys_and_covers_frozen_equity():
    from api.portfolio_or_optimizer import _enforce_net_cash_floor
    shares = [0, 938]
    _enforce_net_cash_floor(shares, [1000, 0], shares.copy(), [10, 10], [0, .94],
                            10000, .0018, .05, 0, True, 1000, protect_slippage=True)
    assert shares[0] == 0 and 0 < shares[1] < 938
    sales = 10000 * .995
    purchases = shares[1] * 10 * 1.005
    cash = sales - purchases - round((sales + purchases) * .0018, 2)
    assert cash >= .05 * (cash + shares[1] * 10 + 1000)


@pytest.mark.parametrize("count", [8, 9, 14, 20, 100])
def test_history_survives_postgrest_cap_and_keeps_query_budget(count, monkeypatch):
    db = MemoryPortfolio(count)
    symbols = [r["symbol"] for r in db.holdings]
    db.data["stock_prices"] = [
        dict(symbol=symbol, exchange="EGX", date=str(day), close=10, volume=50)
        for symbol in symbols for day in range(120)
    ]
    calls = []
    old_limit = MemoryRows.limit

    def capped(self, n):
        calls.append(n)
        return old_limit(self, min(1000, n))

    monkeypatch.setattr(MemoryRows, "limit", capped)
    rows = te._portfolio_price_history(db, "EGX", symbols)
    assert max(calls) <= 1000 and sum(calls) <= 2400
    assert all(sum(row["symbol"] == s for row in rows) == min(120, 2400 // count) for s in symbols)


def test_partial_history_failure_cannot_fund_saved_rotation(monkeypatch, run_tools):
    db = MemoryPortfolio(14)
    old_execute = MemoryRows.execute

    def fail_second(self):
        if self.rows and "volume" in self.rows[0] and self.rows[0]["symbol"] == "FIX08":
            raise TimeoutError()
        return old_execute(self)

    monkeypatch.setattr(MemoryRows, "execute", fail_second)
    view, plan = run_tools(db)
    assert plan.get("priceHistoryUnavailable") and "optimization" not in plan
    assert "سجل الأسعار" in verify_and_guard_reply("BAD", [view, plan])["reply"]
