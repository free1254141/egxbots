"""Offline deterministic tests for the quant engine's regime/debate layers and the
dialog tool schema contract (2026-12-03 session).

Covers gaps not asserted by test_quant_intelligence_engine.py:
  - detect_stock_regime full 5-state matrix + branch priority + Kelly multipliers
  - _extract_sorted_bars sanitization/dedup
  - prob_touch_level edge cases + determinism
  - EWMA vol guards (split-gap filtering, bounds, drift clip)
  - run_monte_carlo_barrier_sim default barriers, percentile ordering, CVaR bound, exact prob sum
  - build_quant_intelligence_for_stock: score bounds, conviction formula self-consistency,
    Kelly scaling, loss-making fundamental cap, setup-regime classification matrix
  - AGENTIC_TOOLS_SCHEMA contract (dialog tools) incl. manage_portfolio/optimize_portfolio
"""

import math

import numpy as np
import pytest


def _make_bars(n=30, start=100.0, drift_pct=0.0):
    """Deterministic OHLCV bars with optional per-bar drift; high/low always present."""
    bars = []
    price = start
    for i in range(n):
        price = price * (1.0 + drift_pct)
        bars.append({
            "date": f"2026-11-{(i % 28) + 1:02d}-{i:03d}" if False else f"2026-11-{i + 1:02d}",
            "close": round(price, 3),
            "high": round(price * 1.01, 3),
            "low": round(price * 0.99, 3),
        })
    return bars


class TestDetectStockRegime:
    def _regime(self, bars, **kw):
        from api.agentic_chat.quant_engine import detect_stock_regime
        return detect_stock_regime(bars, close=kw.pop("close"), **kw)

    def test_panic_on_deep_drawdown_blocks_all_risk(self):
        bars = _make_bars(30, start=100.0)
        res = self._regime(bars, close=75.0)  # -25% vs 20d high
        assert res["state"] == "panic"
        assert res["kelly_multiplier"] == 0.0
        assert res["drawdown_20d_pct"] <= -20.0

    def test_panic_takes_priority_over_distribution_signal(self):
        bars = _make_bars(30, start=100.0)
        res = self._regime(bars, close=75.0, dist_score=90.0)
        assert res["state"] == "panic"

    def test_distribution_via_dist_score_even_with_bullish_trend(self):
        bars = _make_bars(30, start=100.0)
        close = bars[-1]["close"]
        res = self._regime(bars, close=close, ema_50=close * 0.9, ema_200=close * 0.9, dist_score=70.0)
        assert res["state"] == "distribution"
        assert res["kelly_multiplier"] == 0.5

    def test_momentum_requires_trend_and_balanced_rsi(self):
        bars = _make_bars(30, start=100.0)
        close = bars[-1]["close"]
        res = self._regime(
            bars, close=close, ema_50=close * 0.97, ema_200=close * 0.99,
            rsi_14=55.0, r_vol=1.2, acc_score=40.0, dist_score=10.0,
        )
        assert res["state"] == "momentum"
        assert res["kelly_multiplier"] == 1.0

    def test_corrective_below_ema50_without_accumulation(self):
        bars = _make_bars(30, start=100.0)
        close = bars[-1]["close"]
        res = self._regime(
            bars, close=close, ema_50=close * 1.05, rsi_14=40.0, r_vol=0.8, acc_score=30.0,
        )
        assert res["state"] == "corrective"
        assert res["kelly_multiplier"] == 0.5

    def test_accumulation_is_default_for_neutral_inputs(self):
        bars = _make_bars(30, start=100.0)
        close = bars[-1]["close"]
        res = self._regime(bars, close=close, ema_50=close, rsi_14=44.0, acc_score=30.0, r_vol=1.0)
        assert res["state"] == "accumulation"
        assert res["kelly_multiplier"] == 1.0


class TestExtractSortedBars:
    def test_sorts_chronologically_dedups_keeps_latest_and_drops_invalid(self):
        from api.agentic_chat.quant_engine import _extract_sorted_bars

        rows = [
            {"date": "2026-01-03", "close": 12.0},
            "not-a-dict",
            {"date": "2026-01-01", "close": 10.0, "high": 11.0, "low": 9.0},
            {"date": "2026-01-02", "close": 20.0},          # overwritten by later dup
            {"date": "2026-01-02", "close": 11.5},
            {"date": "2026-01-04", "close": 0},             # invalid close dropped
            {"date": "2026-01-05", "close": None},          # invalid close dropped
            {"date": "2026-01-06", "close": "abc"},         # invalid close dropped
            {"close": 13.0},                                # no date -> kept, appended last
        ]
        bars = _extract_sorted_bars(rows)
        # 2026-01-04/05/06 rows dropped (invalid closes); dated rows sorted ascending
        assert [b["date"] for b in bars[:3]] == ["2026-01-01", "2026-01-02", "2026-01-03"]
        dup = [b for b in bars if b["date"] == "2026-01-02"]
        assert len(dup) == 1 and dup[0]["close"] == 11.5  # later duplicate wins
        # dateless rows keep chronological tail position after dated rows
        assert bars[-1]["date"] == "" and bars[-1]["close"] == 13.0

    def test_missing_high_low_fall_back_to_close(self):
        from api.agentic_chat.quant_engine import _extract_sorted_bars

        bars = _extract_sorted_bars([{"date": "2026-01-01", "close": 7.5}])
        assert bars[0]["high"] == 7.5 and bars[0]["low"] == 7.5

    def test_empty_and_none_inputs(self):
        from api.agentic_chat.quant_engine import _extract_sorted_bars

        assert _extract_sorted_bars(None) == []
        assert _extract_sorted_bars([]) == []


class TestProbTouchLevel:
    def test_level_at_or_below_close_is_certain(self):
        from api.agentic_chat.quant_engine import prob_touch_level

        bars = _make_bars(30, start=100.0)
        assert prob_touch_level(bars, close=100.0, target_level=100.0) == 100.0
        assert prob_touch_level(bars, close=100.0, target_level=90.0) == 100.0

    def test_invalid_inputs_return_zero(self):
        from api.agentic_chat.quant_engine import prob_touch_level

        bars = _make_bars(10, start=100.0)
        assert prob_touch_level(bars, close=0, target_level=110.0) == 0.0
        assert prob_touch_level(bars, close=100.0, target_level=0) == 0.0
        assert prob_touch_level(bars, close=100.0, target_level=-5) == 0.0

    def test_deterministic_and_bounded_for_far_target(self):
        from api.agentic_chat.quant_engine import prob_touch_level

        bars = _make_bars(40, start=100.0, drift_pct=0.0)
        p1 = prob_touch_level(bars, close=100.0, target_level=130.0, n_paths=800)
        p2 = prob_touch_level(bars, close=100.0, target_level=130.0, n_paths=800)
        assert p1 == p2
        assert 0.0 <= p1 <= 100.0
        # +30% within 10 sessions with daily cap 20% is possible but rare on flat bars
        assert p1 < 60.0


class TestEwmaVolGuards:
    def test_too_few_bars_use_safe_defaults(self):
        from api.agentic_chat.quant_engine import _estimate_ewma_vol_and_drift

        log_rets, sigma, drift = _estimate_ewma_vol_and_drift(_make_bars(2), daily_limit=0.20)
        assert log_rets.size == 0 and sigma == 0.022 and drift == 0.0

    def test_flat_bars_decay_the_fallback_vol_and_zero_drift(self):
        from api.agentic_chat.quant_engine import _estimate_ewma_vol_and_drift

        _, sigma, drift = _estimate_ewma_vol_and_drift(_make_bars(12, start=100.0), daily_limit=0.20)
        # Flat bars hit the 0.022^2 fallback variance, then the EWMA decay (lambda=0.94)
        # applies once per return observation; sigma is the sqrt: 0.022 * 0.94^(n_rets/2)
        assert sigma == pytest.approx(0.022 * 0.94 ** (11 / 2))
        assert 0.004 <= sigma <= 0.022
        assert drift == 0.0

    def test_split_gap_beyond_1_5x_limit_is_filtered(self):
        from api.agentic_chat.quant_engine import _estimate_ewma_vol_and_drift

        bars = [
            {"date": f"2026-01-{i + 1:02d}", "close": round(100.0 * (1.0 + 0.01 * ((-1) ** i)), 3)}
            for i in range(12)
        ]
        clean = list(bars)
        gap_day = {"date": "2026-01-13", "close": 1000.0}  # absurd +900% gap (split/data error)
        dirty = clean + [gap_day]

        rets_clean, sigma_clean, drift_clean = _estimate_ewma_vol_and_drift(clean, daily_limit=0.20)
        rets_dirty, sigma_dirty, drift_dirty = _estimate_ewma_vol_and_drift(dirty, daily_limit=0.20)

        assert len(rets_dirty) == len(rets_clean)  # gap row dropped
        assert all(abs(r) <= max(0.20 * 1.5, 0.25) for r in rets_dirty)
        assert sigma_dirty == pytest.approx(sigma_clean)
        assert drift_dirty == pytest.approx(drift_clean)

    def test_vol_clipped_to_exchange_band(self):
        from api.agentic_chat.quant_engine import _estimate_ewma_vol_and_drift

        bars = [
            {"date": f"2026-01-{i + 1:02d}", "close": round(100.0 * ((1.16 if i % 2 == 0 else 0.88) ** (i + 1)), 3)}
            for i in range(20)
        ]
        _, sigma, _ = _estimate_ewma_vol_and_drift(bars, daily_limit=0.20)
        assert 0.004 <= sigma <= 0.20 * 0.75 + 1e-9


class TestBarrierSimInvariants:
    def test_non_positive_close_returns_empty(self):
        from api.agentic_chat.quant_engine import run_monte_carlo_barrier_sim

        assert run_monte_carlo_barrier_sim([], close=0, target_price=10, stop_price=9) == {}
        assert run_monte_carlo_barrier_sim([], close=-3.2, target_price=10, stop_price=9) == {}

    def test_too_close_barriers_replaced_by_6pct_4pct_defaults(self):
        from api.agentic_chat.quant_engine import run_monte_carlo_barrier_sim

        bars = _make_bars(40, start=100.0)
        res = run_monte_carlo_barrier_sim(
            bars, close=100.0, target_price=100.05, stop_price=99.99, exchange="EGX", symbol="TST", last_date="2026-11-20",
        )
        assert res["target_barrier"] == round(100.0 * 1.06, 3)
        assert res["stop_barrier"] == round(100.0 * 0.96, 3)

    def test_probability_triplet_sums_exactly_100_and_percentiles_ordered(self):
        from api.agentic_chat.quant_engine import run_monte_carlo_barrier_sim

        bars = _make_bars(50, start=100.0, drift_pct=0.002)
        res = run_monte_carlo_barrier_sim(
            bars, close=100.0, target_price=108.0, stop_price=94.0, exchange="EGX", symbol="TST", last_date="2026-11-20",
        )
        assert res["raw_target_prob_pct"] + res["prob_hit_stop_first_pct"] + res["prob_stay_in_range_pct"] == 100.0
        rng = res["expected_10d_range"]
        assert rng["p10"] <= rng["p50"] <= rng["p90"]
        # CVaR(10%) is the mean of the worst decile of returns -> bounded by the p10 return
        p10_ret = (rng["p10"] - 100.0) / 100.0 * 100.0
        assert res["cvar_10_pct"] <= p10_ret + 0.011

    def test_daily_limit_reflects_exchange(self):
        from api.agentic_chat.quant_engine import run_monte_carlo_barrier_sim

        bars = _make_bars(30, start=50.0)
        egx = run_monte_carlo_barrier_sim(bars, close=50.0, target_price=54.0, stop_price=47.0, exchange="EGX", symbol="TST", last_date="d")
        tasi = run_monte_carlo_barrier_sim(bars, close=50.0, target_price=54.0, stop_price=47.0, exchange="TASI", symbol="TST", last_date="d")
        odd = run_monte_carlo_barrier_sim(bars, close=50.0, target_price=54.0, stop_price=47.0, exchange="NOWHERE", symbol="TST", last_date="d")
        assert egx["daily_limit_pct"] == 20.0
        assert tasi["daily_limit_pct"] == 10.0
        assert odd["daily_limit_pct"] == 15.0  # safe default

    def test_deterministic_for_identical_seed_inputs(self):
        from api.agentic_chat.quant_engine import run_monte_carlo_barrier_sim

        bars = _make_bars(45, start=80.0)
        kwargs = dict(close=80.0, target_price=86.0, stop_price=76.0, exchange="EGX", symbol="SEED", last_date="2026-11-25")
        r1 = run_monte_carlo_barrier_sim(bars, **kwargs)
        r2 = run_monte_carlo_barrier_sim(bars, **kwargs)
        assert r1["raw_target_prob_pct"] == r2["raw_target_prob_pct"]
        assert r1["expected_10d_range"] == r2["expected_10d_range"]


class TestBuildQuantIntelligenceDebate:
    def test_invalid_close_returns_empty(self):
        from api.agentic_chat.quant_engine import build_quant_intelligence_for_stock as build

        assert build(symbol="X", close=None) == {}
        assert build(symbol="X", close=0) == {}
        assert build(symbol="X", close="abc") == {}

    def test_aligned_bullish_and_conviction_formula_self_consistency(self):
        from api.agentic_chat.quant_engine import build_quant_intelligence_for_stock as build

        bars = _make_bars(40, start=100.0)
        close = bars[-1]["close"]
        qi = build(
            symbol="ALGN", exchange="EGX", close=close,
            rsi_14=55.0, macd_histogram=0.5, ema_50=close * 0.95, ema_200=close * 0.98,
            vwap_20=close * 0.97, r_vol=1.2, acc_score=70.0, dist_score=5.0,
            support_1=close * 0.95, resistance_1=close * 1.08, stop_loss=close * 0.93,
            fund_score=60.0, ohlcv_rows=bars, last_date="2026-11-25", record_ledger=False,
        )
        assert qi["technical_score"] >= 62 and qi["fundamental_score"] >= 55
        assert qi["setup_regime"] == "aligned_bullish"
        assert 0 <= qi["technical_score"] <= 100 and 0 <= qi["fundamental_score"] <= 100

        cal_prob = float(qi["monte_carlo"].get("calibrated_target_prob_pct") or 50.0)
        expected = int(round(max(5.0, min(95.0, 0.40 * qi["technical_score"] + 0.35 * qi["fundamental_score"] + 0.25 * cal_prob))))
        assert qi["conviction_score"] == expected
        assert qi["bull_case"] and qi["bear_case"]
        assert len(qi["bull_case"]) <= 4 and len(qi["bear_case"]) <= 4

    def test_speculative_momentum_when_technical_strong_but_fundamentals_weak(self):
        from api.agentic_chat.quant_engine import build_quant_intelligence_for_stock as build

        bars = _make_bars(40, start=100.0)
        close = bars[-1]["close"]
        qi = build(
            symbol="SPEC", exchange="EGX", close=close,
            rsi_14=55.0, macd_histogram=0.5, ema_50=close * 0.95, ema_200=close * 0.98,
            r_vol=1.6, acc_score=70.0, fund_score=35.0,
            ohlcv_rows=bars, last_date="2026-11-25", record_ledger=False,
        )
        assert qi["setup_regime"] == "speculative_momentum"
        assert "مضاربي" in qi["setup_regime_label_ar"]

    def test_neutral_watch_defaults_with_fallback_debate_lines(self):
        from api.agentic_chat.quant_engine import build_quant_intelligence_for_stock as build

        qi = build(symbol="NEUT", exchange="EGX", close=100.0, record_ledger=False)
        assert qi["setup_regime"] == "neutral_watch"
        assert any("ثبات السعر" in line for line in qi["bull_case"])
        assert any("الالتزام التام" in line for line in qi["bear_case"])
        assert qi["technical_score"] == 50 and qi["fundamental_score"] == 50

    def test_panic_regime_zeroes_kelly_scaled_fraction(self):
        from api.agentic_chat.quant_engine import build_quant_intelligence_for_stock as build

        bars = _make_bars(30, start=100.0)
        qi = build(
            symbol="PNIC", exchange="EGX", close=75.0, ema_50=110.0, ema_200=120.0,
            ohlcv_rows=bars, last_date="2026-11-25", record_ledger=False,
        )
        assert qi["market_regime"]["state"] == "panic"
        assert qi["market_regime"]["kelly_multiplier"] == 0.0
        if qi["monte_carlo"].get("fractional_kelly_pct") is not None:
            assert qi["monte_carlo"]["fractional_kelly_pct"] == 0.0

    def test_loss_making_caps_fundamental_score_and_flags_bear_case(self):
        from api.agentic_chat.quant_engine import build_quant_intelligence_for_stock as build

        bars = _make_bars(30, start=100.0)
        close = bars[-1]["close"]
        qi = build(
            symbol="LOSS", exchange="EGX", close=close, fund_score=80.0, is_loss_making=True,
            ohlcv_rows=bars, last_date="2026-11-25", record_ledger=False,
        )
        assert qi["fundamental_score"] == 28
        assert any("خسائر" in line for line in qi["bear_case"])

    def test_sharia_flag_passthrough_and_determinism(self):
        from api.agentic_chat.quant_engine import build_quant_intelligence_for_stock as build

        bars = _make_bars(40, start=100.0)
        close = bars[-1]["close"]
        kwargs = dict(
            symbol="SHR", exchange="EGX", close=close, rsi_14=52.0,
            ema_50=close * 0.99, fund_score=58.0, is_sharia_compliant=False,
            ohlcv_rows=bars, last_date="2026-11-25", record_ledger=False,
        )
        q1 = build(**kwargs)
        q2 = build(**kwargs)
        assert q1["is_sharia_compliant"] is False
        assert q1["monte_carlo"]["raw_target_prob_pct"] == q2["monte_carlo"]["raw_target_prob_pct"]
        assert q1["conviction_score"] == q2["conviction_score"]


class TestDialogToolsSchemaContract:
    CORE_DIALOG_TOOLS = {
        "get_stock", "get_stock_levels", "get_market", "get_recommendations",
        "get_technical_scan", "get_accumulation_stocks", "get_news", "get_comparison",
        "manage_portfolio",
    }

    def _schema(self):
        from api.agentic_chat.tools_schema import AGENTIC_TOOLS_SCHEMA
        return AGENTIC_TOOLS_SCHEMA

    def _by_name(self):
        return {t["function"]["name"]: t["function"] for t in self._schema()}

    def test_schema_nonempty_unique_and_structurally_valid(self):
        schema = self._schema()
        assert len(schema) >= 9
        names = [t["function"]["name"] for t in schema]
        assert len(names) == len(set(names))
        for t in schema:
            assert t["type"] == "function"
            fn = t["function"]
            assert isinstance(fn["name"], str) and fn["name"]
            assert isinstance(fn["description"], str) and len(fn["description"]) > 10
            params = fn["parameters"]
            assert params["type"] == "object"
            assert isinstance(params.get("properties"), dict) and params["properties"]
            required = params.get("required") or []
            assert isinstance(required, list)
            assert set(required).issubset(set(params["properties"].keys()))

    def test_all_core_dialog_tools_declared(self):
        names = set(self._by_name().keys())
        missing = self.CORE_DIALOG_TOOLS - names
        assert not missing, f"Missing dialog tools in schema: {missing}"

    def test_manage_portfolio_operations_contract(self):
        fn = self._by_name()["manage_portfolio"]
        op = fn["parameters"]["properties"]["operation"]
        assert set(op.get("enum") or []) >= {"view", "add", "update", "remove", "sell", "set_cash", "add_cash"}
        assert "operation" in fn["parameters"]["required"]

    def test_optimize_portfolio_rotation_params_contract(self):
        fn = self._by_name()["optimize_portfolio"]
        props = fn["parameters"]["properties"]
        for key in ("use_my_portfolio", "sharia_only", "symbols", "capital"):
            assert key in props, f"optimize_portfolio missing param: {key}"
        assert props["use_my_portfolio"]["type"] == "boolean"
        assert props["sharia_only"]["type"] == "boolean"
        assert props["symbols"]["type"] == "array"

    def test_stock_levels_and_comparison_take_symbol_arrays(self):
        by_name = self._by_name()
        for name in ("get_stock", "get_stock_levels", "get_comparison"):
            props = by_name[name]["parameters"]["properties"]
            assert props.get("symbols", {}).get("type") == "array", f"{name}.symbols must be an array"

    def test_contextual_followup_flag_present_on_analysis_tools(self):
        by_name = self._by_name()
        for name in ("get_stock", "get_stock_levels", "get_recommendations", "get_technical_scan"):
            props = by_name[name]["parameters"]["properties"]
            assert "is_contextual_followup" in props, f"{name} missing is_contextual_followup flag"
            assert props["is_contextual_followup"]["type"] == "boolean"


class TestBenchmarkSharedCacheIsolation:
    def test_benchmark_user_does_not_poison_shared_vip_cache(self, monkeypatch):
        """Benchmark magic user (returns BENCHMARK_FIXTURES) must NEVER write to shared analysis cache."""
        import asyncio
        import json
        from unittest.mock import patch
        from api.agentic_chat import pipeline

        cache_writes = []

        class _FakeStreamResp:
            status_code = 200

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_a):
                return False

            async def aiter_lines(self):
                yield 'data: {"choices":[{"delta":{"content":"تحليل سهم COMI عند 129.50 ج.م بناءً على المؤشرات الفنية."}}]}'
                yield 'data: [DONE]'

        class _FakePostResp:
            status_code = 200

            def raise_for_status(self):
                return None

            def json(self):
                return {
                    "choices": [{"message": {"content": "تحليل سهم COMI عند 129.50 ج.م بناءً على المؤشرات الفنية."}}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 30},
                }

        class _FakeAsyncClient:
            def __init__(self, **_kw):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_a):
                return False

            def stream(self, *_a, **_kw):
                return _FakeStreamResp()

            async def post(self, *_a, **_kw):
                return _FakePostResp()

        async def _collect():
            events = []
            async for ev in pipeline.run_agentic_chat_stream(
                message="حلل سهم COMI",
                user_id="00000000-0000-0000-0000-000000000000",
                is_pro=True,
                market="EGX",
            ):
                events.append(ev)
            return events

        with (
            patch.object(pipeline, "_get_deepseek_key", return_value="sk-test-fake"),
            patch.object(pipeline, "get_vip_analysis_cache", return_value=None),
            patch.object(pipeline, "set_vip_analysis_cache", side_effect=lambda **kw: cache_writes.append(kw)),
            patch("api.agentic_chat.pipeline.httpx.AsyncClient", _FakeAsyncClient),
        ):
            events = asyncio.run(_collect())

        assert any('"type": "done"' in e for e in events)
        assert cache_writes == [], f"Benchmark run poisoned shared cache: {cache_writes}"
