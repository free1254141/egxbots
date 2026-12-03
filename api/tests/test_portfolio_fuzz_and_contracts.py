"""Property-based fuzz & contract tests for portfolio optimization, DCA, Sharia rotation, currency isolation & guardrails."""

from __future__ import annotations

import asyncio
import math
import random
from typing import Dict, List
from unittest import mock

import pytest

from api.portfolio_or_optimizer import (
    AssetInput,
    build_smart_dca_plan,
    optimize_portfolio_or,
)

SECTORS = ["بنوك", "عقارات", "كيماويات", "اتصالات", "أغذية", "صناعة"]
OBJECTIVES = ["balanced", "min_risk", "risk_parity", "max_diversification", "hrp"]
EXCHANGES = ["EGX", "TADAWUL", "DFM", "ADX", "QSE"]


def _random_returns(rng: random.Random, symbols: List[str], n_days: int = 45) -> Dict[str, Dict[str, float]]:
    dates = [f"2026-09-{(d % 28) + 1:02d}-{d:03d}" for d in range(n_days)]
    mkt = [rng.gauss(0.0004, 0.011) for _ in range(n_days)]
    out: Dict[str, Dict[str, float]] = {}
    for sym in symbols:
        beta = rng.uniform(0.2, 1.4)
        idio = rng.uniform(0.004, 0.028)
        out[sym] = {
            dates[i]: max(-0.24, min(0.24, beta * mkt[i] + rng.gauss(0.0, idio)))
            for i in range(n_days)
        }
    return out


def test_monte_carlo_300_trials_optimize_portfolio_invariants() -> None:
    """Fuzz 300 randomized OR runs and assert strict cash, share, exclusion, fee & finiteness invariants."""
    rng = random.Random(20261203)
    for trial in range(300):
        n = rng.randint(1, 16)
        symbols = [f"S{trial}_{i}" for i in range(n)]
        rets = _random_returns(rng, symbols, n_days=rng.choice([0, 10, 35]))
        existing_mode = rng.random() < 0.65

        assets: List[AssetInput] = []
        holdings_val = 0.0
        capped_zero_syms = set()
        for i, sym in enumerate(symbols):
            px = round(rng.uniform(0.20, 480.0), 2)
            cur_sh = rng.randint(50, 8000) if (existing_mode and rng.random() < 0.75) else 0
            holdings_val += cur_sh * px
            ov = None
            excl = None
            if rng.random() < 0.20:
                ov = 0.0
                excl = "استبعاد كمي لاختبار الفز"
                capped_zero_syms.add(sym)
            elif existing_mode and cur_sh > 0 and rng.random() < 0.15:
                ov = 0.03
            assets.append(
                AssetInput(
                    symbol=sym,
                    price=px,
                    name_ar=f"شركة {i}",
                    sector=rng.choice(SECTORS),
                    current_shares=cur_sh,
                    expected_score=round(rng.uniform(-0.9, 0.9), 3),
                    fallback_daily_vol=round(rng.uniform(0.008, 0.06), 4),
                    returns_by_date=rets[sym] if len(rets[sym]) > 0 else {},
                    max_weight_override=ov,
                    exclusion_reason=excl,
                    avg_daily_volume=rng.choice([None, 5000.0, 250000.0]),
                )
            )

        existing_cash = round(rng.uniform(0.0, 60000.0), 2) if holdings_val > 0 else round(rng.uniform(250.0, 400000.0), 2)
        total_capital = round(holdings_val + existing_cash, 2) if holdings_val > 0 else existing_cash
        if total_capital < 100.0:
            total_capital = 1000.0

        res = optimize_portfolio_or(
            assets,
            total_capital=total_capital,
            objective=rng.choice(OBJECTIVES),
            max_weight_pct=rng.choice([20.0, 30.0, 35.0, 50.0]),
            max_sector_pct=rng.choice([30.0, 45.0, 70.0]),
            min_cash_pct=rng.choice([0.0, 5.0, 15.0]),
            exchange=rng.choice(EXCHANGES),
            turnover_penalty=0.015 if holdings_val > 0 else 0.0,
        )

        invested = res["investedAmount"]
        leftover = res["leftoverCash"]
        fees = res["estimatedFees"]
        ts = res["tradeSummary"]

        assert math.isfinite(invested) and math.isfinite(leftover) and math.isfinite(fees)
        assert invested <= total_capital + 1e-4
        assert leftover >= -1e-4
        assert abs((invested + leftover) - total_capital) <= 0.10
        assert ts["netCashAfterFees"] == pytest.approx(round(leftover - fees, 2), abs=0.02)
        if fees > leftover + 0.01:
            assert "feeBufferNoteAr" in ts

        for row in res["allocations"]:
            assert isinstance(row["targetShares"], int) and row["targetShares"] >= 0
            if row["action"] == "HOLD":
                assert row["targetShares"] == row["currentShares"]
                assert row["deltaShares"] == 0
            if row["symbol"] in capped_zero_syms:
                assert row["action"] != "BUY"
                assert row["deltaShares"] <= 0
                assert row["targetShares"] == 0

        if holdings_val > 0 and res["hasExistingHoldings"]:
            # Cash conservation: starting_cash + sells - buys == final leftoverCash
            assert existing_cash + ts["totalSellValue"] - ts["totalBuyValue"] == pytest.approx(leftover, abs=0.15)


def test_monte_carlo_100_trials_smart_dca_invariants() -> None:
    """Fuzz 100 Smart DCA plans verifying eligibility gates and exact budget conservation."""
    rng = random.Random(998877)
    for _ in range(100):
        px = round(rng.uniform(0.8, 180.0), 2)
        old_avg = round(px * rng.uniform(1.05, 1.8), 2)
        old_sh = rng.randint(50, 5000)
        budget = round(rng.uniform(1500.0, 80000.0), 2)
        loss_mk = rng.random() < 0.25
        f_score = rng.choice([None, 32.0, 41.9, 55.0, 78.0])
        d_score = rng.choice([None, 25.0, 68.0])
        regime = rng.choice(["value_in_downtrend", "watch_wait", "high_risk_avoid"])

        plan = build_smart_dca_plan(
            symbol="FUZZ",
            exchange=rng.choice(["EGX", "TADAWUL"]),
            currency="ج.م",
            current_price=px,
            old_shares=old_sh,
            old_avg_price=old_avg,
            dca_budget=budget,
            support_1=round(px * 0.96, 2),
            support_2=round(px * 0.88, 2),
            stop_loss=round(px * 0.82, 2),
            setup_regime=regime,
            dist_score=d_score,
            fund_score=f_score,
            is_loss_making=loss_mk,
        )

        should_block = bool(
            loss_mk
            or regime == "high_risk_avoid"
            or (d_score is not None and d_score >= 65.0)
            or (f_score is not None and f_score < 42.0)
        )
        assert plan["dca_allowed"] is (not should_block)
        if plan["dca_allowed"]:
            t1, t2 = plan["tranches"]
            spent = t1["cost"] + t1["fee"] + t2["cost"] + t2["fee"]
            assert spent + plan["leftover_cash"] == pytest.approx(budget, abs=0.05)
            assert plan["new_avg_price_full"] <= old_avg + 0.05


def test_saved_portfolio_sharia_rotation_preserves_wealth_and_emits_sells() -> None:
    """Bug 1 contract: held non-Sharia banks (HDBK, COMI) must be marked SELL and included in totalCapital."""
    from api.agentic_chat.tools_execution import _sync_optimize_portfolio

    dates = [f"2026-10-{d:02d}" for d in range(1, 25)]
    price_rows = []
    for sym, px in [("HDBK", 52.0), ("EFID", 30.0), ("TMGH", 80.0)]:
        for i, d in enumerate(dates):
            price_rows.append({"symbol": sym, "date": d, "close": round(px * (1.0 + (i % 3) * 0.004), 2), "volume": 500000})

    class _FakeSb:
        def from_(self, name):
            class _Q:
                def select(self, *_a, **_kw): return self
                def eq(self, *_a, **_kw): return self
                def in_(self, *_a, **_kw): return self
                def gte(self, *_a, **_kw): return self
                def order(self, *_a, **_kw): return self
                def limit(self, *_a, **_kw): return self
                def execute(self):
                    if name == "positions":
                        return type("R", (), {"data": [
                            {"symbol": "HDBK", "quantity": 1000, "entry_price": 50.0},
                            {"symbol": "EFID", "quantity": 500, "entry_price": 28.0},
                            {"symbol": "TMGH", "quantity": 500, "entry_price": 75.0},
                        ]})()
                    if name == "profiles":
                        return type("R", (), {"data": [{"cash_balance": 10000.0}]})()
                    if name == "stock_technical_indicators":
                        return type("R", (), {"data": [
                            {"symbol": "HDBK", "close": 52.0, "rsi_14": 55.0, "ema_50": 50.0, "ema_200": 45.0, "r_vol": 1.2, "atr_14": 1.0, "exchange": "EGX"},
                            {"symbol": "EFID", "close": 30.0, "rsi_14": 54.0, "ema_50": 29.0, "ema_200": 26.0, "r_vol": 1.2, "atr_14": 0.6, "exchange": "EGX"},
                            {"symbol": "TMGH", "close": 80.0, "rsi_14": 56.0, "ema_50": 76.0, "ema_200": 68.0, "r_vol": 1.3, "atr_14": 1.6, "exchange": "EGX"},
                        ]})()
                    if name == "stocks":
                        return type("R", (), {"data": [
                            {"symbol": "HDBK", "name_ar": "بنك التعمير والإسكان", "exchange": "EGX"},
                            {"symbol": "EFID", "name_ar": "إيديتا للصناعات الغذائية", "exchange": "EGX"},
                            {"symbol": "TMGH", "name_ar": "طلعت مصطفى", "exchange": "EGX"},
                        ]})()
                    if name == "stock_fundamentals":
                        return type("R", (), {"data": [
                            {"symbol": "HDBK", "fund_score": 78, "data": {"eps": 12.0, "peRatio": 4.3, "roe": 25.0}},
                            {"symbol": "EFID", "fund_score": 80, "data": {"eps": 3.0, "peRatio": 10.0, "roe": 24.0}},
                            {"symbol": "TMGH", "fund_score": 82, "data": {"eps": 6.0, "peRatio": 13.0, "roe": 20.0}},
                        ]})()
                    if name == "stock_prices":
                        return type("R", (), {"data": price_rows})()
                    return type("R", (), {"data": []})()
            return _Q()

    with mock.patch("api.agentic_chat.tools_execution._get_sb", return_value=_FakeSb()), mock.patch(
        "api.routers.offload_public._get_fair_value", return_value={"stocks": []}
    ):
        res = asyncio.run(
            asyncio.to_thread(_sync_optimize_portfolio, user_id="u-sharia", use_my_portfolio=True, sharia_only=True, market="EGX")
        )

    assert res["status"] == "success"
    opt = res["optimization"]
    # HDBK (52,000) + EFID (15,000) + TMGH (40,000) + cash (10,000) = 117,000 MUST NOT shrink by 52,000!
    assert opt["totalCapital"] == pytest.approx(117000.0, abs=10.0)
    by_sym = {r["symbol"]: r for r in opt["allocations"]}
    assert by_sym["HDBK"]["action"] == "SELL"
    assert by_sym["HDBK"]["targetShares"] == 0
    assert "HDBK" in opt["tradeSummary"]["sellSymbols"]


def test_currency_and_cross_market_isolation_and_missing_price_fail_closed() -> None:
    """Bugs 2, 3, 4: USD EGX isolation (FAITA/MOIL), cross-market separation, and missing-price fail-closed."""
    from api.agentic_chat.tools_execution import (
        _build_portfolio_view_payload,
        _sync_calculate_position,
        _sync_manage_portfolio,
        _sync_optimize_portfolio,
    )

    dates = [f"2026-10-{d:02d}" for d in range(1, 20)]
    p_rows = []
    for sym, px in [("COMI", 125.0), ("TMGH", 85.0), ("FAITA", 1.05)]:
        for i, d in enumerate(dates):
            p_rows.append({"symbol": sym, "date": d, "close": round(px * (1.0 + (i % 2) * 0.003), 3), "volume": 300000})

    updated_cash: List[float] = []

    class _MixedSb:
        def from_(self, name):
            class _Q:
                def __init__(self):
                    self._upd = None
                    self._syms: List[str] = []
                def select(self, *_a, **_kw): return self
                def eq(self, col, val):
                    if col == "symbol":
                        self._syms = [str(val)]
                    return self
                def in_(self, col, vals):
                    if col == "symbol":
                        self._syms = [str(v) for v in vals]
                    return self
                def gte(self, *_a, **_kw): return self
                def order(self, *_a, **_kw): return self
                def limit(self, *_a, **_kw): return self
                def update(self, data):
                    self._upd = data
                    if name == "profiles" and "cash_balance" in data:
                        updated_cash.append(float(data["cash_balance"]))
                    return self
                def execute(self):
                    if name == "stock_technical_indicators":
                        if self._syms == ["ZZZX"]:
                            return type("R", (), {"data": []})()
                        all_rows = [
                            {"symbol": "COMI", "close": 125.0, "rsi_14": 55.0, "ema_50": 120.0, "ema_200": 100.0, "r_vol": 1.2, "atr_14": 2.0, "exchange": "EGX"},
                            {"symbol": "TMGH", "close": 85.0, "rsi_14": 53.0, "ema_50": 80.0, "ema_200": 70.0, "r_vol": 1.1, "atr_14": 1.5, "exchange": "EGX"},
                            {"symbol": "FAITA", "close": 1.05, "rsi_14": 52.0, "ema_50": 1.02, "ema_200": 0.98, "r_vol": 1.0, "atr_14": 0.02, "exchange": "EGX"},
                        ]
                        return type("R", (), {"data": [r for r in all_rows if not self._syms or r["symbol"] in self._syms]})()
                    if name == "stocks":
                        return type("R", (), {"data": [
                            {"symbol": "COMI", "name_ar": "التجاري الدولي", "exchange": "EGX"},
                            {"symbol": "TMGH", "name_ar": "طلعت مصطفى", "exchange": "EGX"},
                            {"symbol": "FAITA", "name_ar": "بنك فيصل دولار", "exchange": "EGX"},
                        ]})()
                    if name == "stock_fundamentals":
                        return type("R", (), {"data": [
                            {"symbol": "COMI", "fund_score": 82, "data": {"eps": 18.0, "peRatio": 7.0}},
                            {"symbol": "TMGH", "fund_score": 80, "data": {"eps": 6.0, "peRatio": 14.0}},
                            {"symbol": "FAITA", "fund_score": 78, "data": {"eps": 0.2, "peRatio": 5.2}},
                        ]})()
                    if name == "stock_prices":
                        if self._syms == ["ZZZX"]:
                            return type("R", (), {"data": []})()
                        return type("R", (), {"data": [r for r in p_rows if not self._syms or r["symbol"] in self._syms]})()
                    if name == "positions":
                        return type("R", (), {"data": [{"id": "p-faita", "symbol": "FAITA", "quantity": 1000, "entry_price": 1.00, "status": "open"}]})()
                    if name == "profiles":
                        return type("R", (), {"data": [{"cash_balance": 20000.0}]})()
                    return type("R", (), {"data": []})()
            return _Q()

    with mock.patch("api.agentic_chat.tools_execution._get_sb", return_value=_MixedSb()), mock.patch(
        "api.routers.offload_public._get_fair_value", return_value={"stocks": []}
    ):
        # 1. Mixed EGP + USD EGX optimization separates FAITA cleanly
        opt_mix = _sync_optimize_portfolio(user_id=None, symbols=["COMI", "TMGH", "FAITA"], capital=100000, market="EGX")
        assert opt_mix["status"] == "success"
        assert opt_mix["currency"] == "ج.م"
        assert opt_mix.get("excludedDifferentCurrency") == ["FAITA"]
        assert {r["symbol"] for r in opt_mix["optimization"]["allocations"]} == {"COMI", "TMGH"}

        # 2. Pure USD EGX basket uses "$"
        opt_usd = _sync_optimize_portfolio(user_id=None, symbols=["FAITA"], capital=5000, market="EGX")
        assert opt_usd["status"] == "success"
        assert opt_usd["currency"] == "$"

        # 3. Cross-market EGX + TASI separates Saudi symbol cleanly
        opt_cross = _sync_optimize_portfolio(user_id=None, symbols=["COMI", "TMGH", "2222"], capital=100000)
        assert opt_cross["status"] == "success"
        assert [x["symbol"] for x in opt_cross.get("excludedCrossMarket", [])] == ["2222"]

        # 4. Multi-currency view never sums $1,050 into EGP totals
        view_res = _build_portfolio_view_payload(
            _MixedSb(),
            [
                {"symbol": "COMI", "quantity": 400, "entry_price": 120.0},
                {"symbol": "FAITA", "quantity": 1000, "entry_price": 1.00},
            ],
            [],
            cash=20000.0,
        )
        assert view_res["totals"]["market_value"] == pytest.approx(50000.0, abs=1.0)
        assert view_res["totals"]["has_multi_currency"] is True
        assert "EGX ($)" in view_res["totals_by_market"]
        assert view_res["totals_by_market"]["EGX ($)"]["market_value"] == pytest.approx(1050.0, abs=0.1)

        # 5. Selling USD stock does NOT dump USD into EGP cash_balance
        sell_usd = _sync_manage_portfolio(
            user_id="u-usd", operation="sell", symbol="FAITA", quantity=500, price=1.05, user_prompt="سجل بيع 500 FAITA على 1.05"
        )
        assert sell_usd["status"] == "success"
        assert sell_usd["currency"] == "$"
        assert sell_usd["trade_summary"]["cash_after"] == pytest.approx(20000.0, abs=0.01)
        assert sell_usd["trade_summary"]["cash_after_already_includes_proceeds"] is False
        assert updated_cash == []

        # 6. Missing price in calculate_position fails closed (never defaults to close=1.0)
        calc_err = _sync_calculate_position("ZZZX", quantity=500, entry_price=40.0)
        assert calc_err["status"] == "error"


def test_output_guard_generalized_sharia_banks_and_nested_optimization_disclaimer() -> None:
    """Bug 5 contract: catches HDBK/CIEB false Sharia claims, avoids false positives on replacements, and enforces FRA disclaimer."""
    from api.agentic_chat.output_guard import verify_and_guard_reply

    # Replacement phrasing mentioning COMI being replaced by ADIB must NOT trigger false alarm
    good = "استبدل COMI ببنك متوافق مع الشريعة مثل ADIB أو FAIT."
    res_good = verify_and_guard_reply(good, tool_payloads=[], market="EGX")
    assert not any(w.startswith("false_sharia_bank_claim") for w in res_good["warnings"])

    # Direct false claim on HDBK / CIEB and attached tatweel بـCOMI MUST trigger guardrail
    bad_hdbk = "نعم، بنك HDBK متوافق مع الشريعة وكذلك CIEB بديل شرعي ممتاز، واستبدل السهم بـCOMI المتوافق."
    res_bad = verify_and_guard_reply(bad_hdbk, tool_payloads=[], market="EGX")
    assert "false_sharia_bank_claim:HDBK" in res_bad["warnings"]
    assert "false_sharia_bank_claim:CIEB" in res_bad["warnings"]
    assert "false_sharia_bank_claim:COMI" in res_bad["warnings"]

    res_thin = verify_and_guard_reply("السهم بحالة is_thin_liquidity حالياً.", tool_payloads=[], market="EGX")
    assert "is_thin_liquidity" not in res_thin["reply"]
    assert "سيولة محدودة" in res_thin["reply"]

    # Standalone optimize_portfolio payload with nested `optimization` enforces FRA disclaimer
    res_opt = verify_and_guard_reply(
        "تم توزيع 100 ألف جنيه بالتساوي.",
        tool_payloads=[{"status": "success", "optimization": {"allocations": [{"symbol": "TMGH"}]}}],
        market="EGX",
    )
    assert "ليست توصية استثمارية" in res_opt["reply"]


def test_output_guard_check_e_ignores_hold_as_is_and_exclusion_explanations() -> None:
    """Valid Arabic explanations from T1/T3/T5 must not trigger false Check-E conflicts, while real buys still do."""
    from api.agentic_chat.output_guard import verify_and_guard_reply

    payload_with_excl_and_watch = [
        {
            "portfolio_rotation_matrix": {
                "exit_priority_symbols": ["FAITA"],
                "hold_watch_symbols": ["RACC", "ABUK", "COMI"],
            },
            "positions": [
                {"symbol": "RACC", "rotation_action": "HOLD_WATCH"},
                {"symbol": "ABUK", "rotation_action": "HOLD_WATCH"},
                {"symbol": "COMI", "rotation_action": "HOLD_WATCH"},
                {"symbol": "FAITA", "rotation_action": "EXIT_PRIORITY", "is_illiquid": True},
            ],
            "optimization": {
                "excludedFromBuying": [
                    {"symbol": "FAITA", "reason": "سيولة منعدمة — مستبعد من الشراء"},
                    {"symbol": "RACC", "reason": "مسار هابط تحت EMA50 وEMA200 — يُمنع التعزيز التلقائي"},
                    {"symbol": "ABUK", "reason": "مسار هابط تحت EMA50 وEMA200 — يُمنع التعزيز التلقائي"},
                    {"symbol": "COMI", "reason": "مسار هابط تحت EMA50 وEMA200 — يُمنع التعزيز التلقائي"},
                ],
            },
        }
    ]

    # Benign production phrasings from T1, T3, T5 must emit ZERO Check-E warnings
    benign_lines = [
        "- **احتفظ بـ:** `RACC` كما هو (أساسيات قوية 83/100) و`EFID` مع تعزيزه.",
        "**ببساطة من الآخر:** المحرك الرياضي استبعد **فيصل دولار (FAITA)** من الشراء لضعف السيولة الشديد.",
        "1. **السهمين الاتنين في مسار هابط** — محرك التحسين يستبعد التعزيز التلقائي في سهم تحت متوسطاته (قاعدة حماية من الشراء في القمم الهابطة). ABUK تحت 79.70 وCOMI تحت 127.24.",
        "**السيناريو الإيجابي:** لو ABUK استعاد EMA50 (79.70) بسيولة نسبية > 1.2x → يفتح الطريق لمقاومة 80.56 ثم 85+، وقتها نعيد تقييم زيادة الوزن. وCOMI لو اخترق 130.97 → هدف 135 ثم 140.",
    ]
    for line in benign_lines:
        res_ok = verify_and_guard_reply(
            line + "\n\n*لأغراض البحث والتعليم الشخصي وليست توصية استثمارية.*",
            tool_payloads=payload_with_excl_and_watch,
            market="EGX",
        )
        assert not any("conflict" in w for w in res_ok["warnings"]), f"False Check-E trigger on {line!r}: {res_ok['warnings']}"

    # Sharia comparison payload without disclaimer must enforce FRA disclaimer
    res_sharia_disc = verify_and_guard_reply(
        "الاثنان غير متوافقين مع الشريعة.",
        tool_payloads=[{"symbol": "HDBK", "is_sharia_compliant": False}],
        market="EGX",
    )
    assert "ليست توصية استثمارية" in res_sharia_disc["reply"]

    # Real violations MUST still trigger Check-E!
    res_viol_watch = verify_and_guard_reply("أنصحك بـ شراء وتعزيز RACC الآن", tool_payloads=payload_with_excl_and_watch)
    assert "downtrend_stock_buy_conflict:RACC" in res_viol_watch["warnings"]

    res_viol_excl = verify_and_guard_reply("احتفظ بـ EFID كما هو واشتري FAITA اليوم", tool_payloads=payload_with_excl_and_watch)
    assert "excluded_stock_buy_conflict:FAITA" in res_viol_excl["warnings"]
    assert "downtrend_stock_buy_conflict:RACC" not in res_viol_excl["warnings"]

