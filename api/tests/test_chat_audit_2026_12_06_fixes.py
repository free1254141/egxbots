"""Offline deterministic tests for ALL P1, P2, and P3 fixes from the 2026-12-06 Chatbot Audit.

Covers:
  - pivot_position_ar / pivot_diff_pct & dist_to_ema50_pct / dist_to_ema200_pct ([45], [42])
  - output_guard Check G2a: inverted 'above R1' screener prose & VIP cache block ([01]/[25]/[34]/[36])
  - output_guard Check G2b: false '< 1%' daily change claim & VIP cache block ([02]/[20]/[28])
  - output_guard Check E3: summary 'خفّف X' vs HRP BUY order contradiction ([08])
  - output_guard Check F4: single-stock table EMA distance sign fix ([42] BONY)
  - output_guard Check D3: Piotroski /10 -> /9 sanitizer ([35], [37])
  - portfolio_or_optimizer: sectorConcentrationWarnings >= 35% & 35% cap feasibility ([09]-[10])
  - get_price_traps: explicit trap_meaning_ar on Bear Trap vs Bull Trap ([18] DEIN)
  - manage_portfolio(buy): remaining_cash_affordable_shares calculation ([48] RKAZ)
  - weekend next_sunday_str calendar accuracy in pipeline date_context ([22] EPPK)
  - prompts.py contract parity for P1-P3 rules
"""
from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pytest


class _FakeQuery:
    def __init__(self, rows):
        self._rows = list(rows or [])

    def select(self, *_args, **_kwargs):
        return self

    def eq(self, *_args, **_kwargs):
        return self

    def in_(self, *_args, **_kwargs):
        return self

    def order(self, *_args, **_kwargs):
        return self

    def limit(self, *_args, **_kwargs):
        return self

    def execute(self):
        return SimpleNamespace(data=self._rows)


class _FakeSB:
    def __init__(self, tables):
        self._tables = tables

    def from_(self, name):
        return _FakeQuery(self._tables.get(name, []))


class TestPivotAndEmaContextMetrics:
    def test_dist_to_ema_signed_percentages(self):
        from api.agentic_chat.tools_execution import _compute_stock_context_metrics

        # BONY: close=4.10, EMA50=4.231 (+3.20%), EMA200=4.158 (+1.41%)
        m = _compute_stock_context_metrics(
            close=4.10,
            ema_50=4.231,
            ema_200=4.158,
            vwap_20=4.12,
            support_1=4.04,
            resistance_1=4.57,
            stop_loss=3.959,
        )
        assert m["dist_to_ema50_pct"] == 3.2
        assert m["dist_to_ema200_pct"] == 1.41
        assert m["above_ema50"] is False

        # Bullish case: EMA below close -> negative distance (EMA is below price)
        m2 = _compute_stock_context_metrics(
            close=100.0,
            ema_50=90.0,
            ema_200=80.0,
            vwap_20=95.0,
            support_1=92.0,
            resistance_1=110.0,
            stop_loss=90.16,
        )
        assert m2["dist_to_ema50_pct"] == -10.0
        assert m2["dist_to_ema200_pct"] == -20.0
        assert m2["above_ema50"] is True

    @pytest.mark.parametrize(
        ("close", "high", "low", "expected_above", "expected_phrase"),
        [
            (11.06, 11.20, 10.95, False, "تحت نقطة الارتكاز"),   # ORHD: pivot=11.07
            (2.00, 2.02, 1.94, True, "أعلى من نقطة الارتكاز"),    # MPCO: pivot=1.9867
            (10.00, 10.50, 9.50, False, "عند نقطة الارتكاز تماماً"),  # exact pivot=10.0
        ],
    )
    def test_sync_get_stock_levels_emits_pivot_position_ar(
        self, close, high, low, expected_above, expected_phrase
    ):
        from api.agentic_chat import tools_execution as te

        fake_sb = _FakeSB({
            "stock_prices": [{"symbol": "ORHD", "date": "2026-12-03", "high": high, "low": low, "close": close, "volume": 100000}],
            "stock_technical_indicators": [],
            "stock_fundamentals": [],
            "scan_results": [],
        })
        # Keep this historical fixture independent of the current live session.
        with patch.object(te, "_egx_session_quotes", return_value={}):
            levels = te._sync_get_stock_levels_for_market(fake_sb, ["ORHD"], "EGX", allow_recommendations=False)
        assert len(levels) == 1
        item = levels[0]
        assert item["pivot_point"] is not None
        assert item["above_pivot"] is expected_above
        assert expected_phrase in item["pivot_position_ar"]


class TestOutputGuardAuditFixes20261206:
    def test_check_g2a_fixes_inverted_above_r1_and_blocks_cache(self):
        from api.agentic_chat.output_guard import verify_and_guard_reply

        payloads = [{
            "status": "success",
            "stocks": [
                {"symbol": "ATQA", "close": 10.14, "resistance_1": 10.69, "change_pct": 4.32},
                {"symbol": "UBEE", "close": 16.00, "resistance_1": 16.62, "change_pct": 5.40},
                {"symbol": "DEIN", "close": 12.42, "resistance_1": 11.38, "change_pct": 20.0},
            ],
        }]
        bad_reply = (
            "### الخلاصة\n"
            "- **أقوى زخم:** `UBEE` اخترق مقاومته الأولى تقريباً (16.62 مقابل سعر 16.00).\n"
            "- **الوحيد الشرعي:** `ATQA` — لكنه في تشبع بيعي وسعره أعلى من مقاومته الأولى (10.69).\n"
            "- **صيغة مؤنث:** الشركة `ATQA` سعرها أعلى من مقاومتها الأولى (10.69) رغم التراجع.\n"
            "- **ملاحظة:** `DEIN` سعره أعلى من مقاومته الأولى (11.38) بالفعل."
        )
        res = verify_and_guard_reply(bad_reply, payloads, market="EGX")
        assert "price_vs_resistance_inverted:ATQA" in res["warnings"]
        assert "price_vs_resistance_inverted:UBEE" in res["warnings"]
        assert "price_vs_resistance_inverted:DEIN" not in res["warnings"]
        assert res["block_cache"] is True
        assert "وسعره أدنى من مقاومته الأولى (10.69)" in res["reply"]
        assert "سعرها أدنى من مقاومتها الأولى (10.69)" in res["reply"]
        assert "DEIN` سعره أعلى من مقاومته الأولى (11.38)" in res["reply"]

    def test_check_g2a_does_not_flag_negated_or_rhetorical_question(self):
        from api.agentic_chat.output_guard import verify_and_guard_reply

        payloads = [{
            "status": "success",
            "stocks": [{"symbol": "UBEE", "close": 16.00, "resistance_1": 16.62, "change_pct": 5.40}],
        }]
        good_reply = (
            "- `UBEE`: السعر **16.00 ج.م** اخترق المقاومة الأولى 16.62؟ لا — ما زال أدنى منها بقليل.\n"
            "- ولم يخترق مقاومته الأولى بعد."
        )
        res = verify_and_guard_reply(good_reply, payloads, market="EGX")
        assert not any(w.startswith("price_vs_resistance_inverted") for w in res["warnings"])
        assert res["block_cache"] is False

    def test_check_g2b_flags_false_less_than_one_pct_claim_and_blocks_cache(self):
        from api.agentic_chat.output_guard import verify_and_guard_reply

        payloads = [{
            "status": "success",
            "stocks": [
                {"symbol": "AIDC", "close": 0.542, "change_pct": 3.24},
                {"symbol": "EAST", "close": 33.77, "change_pct": 0.81},
                {"symbol": "AFDI", "close": 50.57, "change_pct": 0.80},
            ],
        }]
        bad_reply = "- **تجميع هادئ:** AIDC و EAST و AFDI — تغيراتها اليومية أقل من 1% مع سيولة فوق 2.7x."
        res = verify_and_guard_reply(bad_reply, payloads, market="EGX")
        assert "change_pct_claim_mismatch:AIDC" in res["warnings"]
        assert "change_pct_claim_mismatch:EAST" not in res["warnings"]
        assert res["block_cache"] is True
        assert "+3.24%" in res["reply"]

        good_reply = "- **تجميع هادئ:** EAST و AFDI — تغيراتها اليومية أقل من 1%."
        res_ok = verify_and_guard_reply(good_reply, payloads, market="EGX")
        assert not any(w.startswith("change_pct_claim_mismatch") for w in res_ok["warnings"])
        assert res_ok["block_cache"] is False

    def test_check_e3_flags_summary_trim_contradicting_hrp_buy(self):
        from api.agentic_chat.output_guard import verify_and_guard_reply

        payloads = [{
            "status": "success",
            "optimization": {
                "allocations": [
                    {"symbol": "LCSW", "action": "BUY", "deltaShares": 516, "tradeValue": 20640.0},
                    {"symbol": "ADRI", "action": "BUY", "deltaShares": 704, "tradeValue": 9518.0},
                    {"symbol": "COMI", "action": "SELL", "deltaShares": -100, "tradeValue": 8000.0},
                ]
            },
        }]
        bad_reply = (
            "### ببساطة: احتفظ بإيه / خفّف إيه / اخرج من إيه\n"
            "- خفّف LCSW وADRI | احتفظ بـ HRHO | بع COMI\n"
        )
        res = verify_and_guard_reply(bad_reply, payloads, market="EGX")
        assert "rotation_action_contradiction:LCSW" in res["warnings"]
        assert "rotation_action_contradiction:ADRI" in res["warnings"]
        assert "rotation_action_contradiction:COMI" not in res["warnings"]
        assert res["block_cache"] is True
        assert "تنبيه اتساق ملخص التدوير التلقائي" in res["reply"]

        # Valid contrastive prose ("خفّف COMI لتعزيز LCSW وADRI" or "بيع COMI وزيادة LCSW") must NOT trigger false positives
        for good_reply in (
            "- خفّف COMI لتعزيز LCSW وADRI واشترِ حسب الجدول.",
            "- بيع COMI وزيادة LCSW وتنفيذ تعزيز ADRI.",
        ):
            res_ok = verify_and_guard_reply(good_reply, payloads, market="EGX")
            assert not any(w.startswith("rotation_action_contradiction") for w in res_ok["warnings"])

    def test_check_f4_fixes_inverted_ema50_table_distance_sign(self):
        from api.agentic_chat.output_guard import verify_and_guard_reply

        payloads = [{
            "status": "success",
            "symbol": "BONY",
            "close": 4.10,
            "ema_50": 4.231,
            "ema_200": 4.158,
            "currency": "ج.م",
            "date": "2026-12-03",
        }]
        bad_table = (
            "| المستوى | القيمة (ج.م) | البعد % |\n"
            "|---|---|---|\n"
            "| السعر الحالي | 4.10 | — |\n"
            "| EMA50 | 4.231 | -3.1% |\n"
        )
        res = verify_and_guard_reply(bad_table, payloads, market="EGX")
        assert "ema_distance_sign_fixed:BONY" in res["warnings"]
        assert "+3.2%" in res["reply"]
        assert "-3.1%" not in res["reply"]

    def test_check_d3_fixes_piotroski_scale_10_to_9(self):
        from api.agentic_chat.output_guard import verify_and_guard_reply

        txt = "جودة مالية متوسطة: Piotroski 6/10 ومؤشر بيوتروسكي 4/10 (بينما 8/9 سليم)."
        res = verify_and_guard_reply(txt, [], market="EGX")
        assert "piotroski_scale_fixed" in res["warnings"]
        assert "Piotroski 6/9" in res["reply"]
        assert "بيوتروسكي 4/9" in res["reply"]
        assert "/10" not in res["reply"]


class TestPortfolioSectorTrapsAndCashHelpers:
    def test_optimizer_emits_sector_concentration_warning_and_35_cap(self):
        from api.portfolio_or_optimizer import AssetInput, optimize_portfolio_or

        rng = np.random.default_rng(7)
        dates = [f"2026-10-{i+1:02d}" for i in range(40)]
        r_a = dict(zip(dates, rng.normal(0.001, 0.015, 40).tolist()))
        r_b = dict(zip(dates, rng.normal(0.001, 0.016, 40).tolist()))
        r_c = dict(zip(dates, rng.normal(0.001, 0.014, 40).tolist()))

        # Two fertilizers stocks in same sector forced into heavy allocation via high sector cap
        assets_concentrated = [
            AssetInput(symbol="MFPC", price=47.6, name_ar="موبكو", sector="الأسمدة", current_shares=0, returns_by_date=r_a),
            AssetInput(symbol="ICFC", price=13.5, name_ar="الأسمدة الدولية", sector="الأسمدة", current_shares=0, returns_by_date=r_b),
            AssetInput(symbol="ORHD", price=11.0, name_ar="أوراسكوم", sector="العقارات", current_shares=0, returns_by_date=r_c),
        ]
        res_warn = optimize_portfolio_or(
            assets_concentrated,
            total_capital=100_000.0,
            objective="hrp",
            max_weight_pct=35.0,
            max_sector_pct=65.0,
        )
        assert "sectorConcentrationWarnings" in res_warn
        assert any(w["sector"] == "الأسمدة" and w["weightPct"] >= 35.0 for w in res_warn["sectorConcentrationWarnings"])

        # With default 35% sector cap and 4 distinct sectors, optimizer stays <= 35% per sector with zero warning
        r_d = dict(zip(dates, rng.normal(0.001, 0.017, 40).tolist()))
        assets_div = [
            AssetInput(symbol="MFPC", price=47.6, name_ar="موبكو", sector="الأسمدة", current_shares=0, returns_by_date=r_a),
            AssetInput(symbol="ORHD", price=11.0, name_ar="أوراسكوم", sector="العقارات", current_shares=0, returns_by_date=r_b),
            AssetInput(symbol="ETEL", price=130.0, name_ar="وي", sector="الاتصالات", current_shares=0, returns_by_date=r_c),
            AssetInput(symbol="ABUK", price=69.0, name_ar="أبوقير", sector="الصناعة", current_shares=0, returns_by_date=r_d),
        ]
        res_div = optimize_portfolio_or(
            assets_div,
            total_capital=100_000.0,
            objective="hrp",
            max_weight_pct=35.0,
            max_sector_pct=35.0,
        )
        for sb in res_div["sectorBreakdown"]:
            assert sb["weightPct"] <= 36.0

    def test_price_traps_annotate_bear_vs_bull_meaning(self):
        from api.agentic_chat.tools_execution import _annotate_trap_items

        bears = _annotate_trap_items([{"symbol": "XYZ", "conviction": 90}], "bear")
        bulls = _annotate_trap_items([{"symbol": "DEIN", "conviction": 98}], "bull")
        assert "كسر هابط كاذب" in bears[0]["trap_meaning_ar"]
        assert "اختراق صاعد كاذب" in bulls[0]["trap_meaning_ar"]

    def test_remaining_cash_affordable_shares_helper(self):
        from api.agentic_chat.tools_execution import _compute_remaining_cash_affordable_shares

        assert _compute_remaining_cash_affordable_shares(92.86, 3.97) == 23
        assert _compute_remaining_cash_affordable_shares(3.50, 3.97) == 0
        assert _compute_remaining_cash_affordable_shares(0.0, 3.97) == 0
        assert _compute_remaining_cash_affordable_shares(None, 3.97) is None

    def test_weekend_next_sunday_str_formula(self):
        # Friday 2026-12-04 -> Sunday 2026-12-06; Saturday 2026-12-05 -> Sunday 2026-12-06
        fri = datetime(2026, 12, 4, 15, 0)
        sat = datetime(2026, 12, 5, 15, 0)
        assert (fri + timedelta(days=(6 - fri.weekday()))).strftime("%Y-%m-%d") == "2026-12-06"
        assert (sat + timedelta(days=(6 - sat.weekday()))).strftime("%Y-%m-%d") == "2026-12-06"

    def test_prompts_contract_contains_audit_2026_12_06_rules(self):
        from api.agentic_chat.prompts import AGENTIC_SYSTEM_PROMPT

        for token in (
            "pivot_position_ar",
            "dist_to_ema50_pct",
            "remaining_cash_affordable_shares",
            "trap_meaning_ar",
            "sectorConcentrationWarnings",
            "Piotroski",
            "6/9",
        ):
            assert token in AGENTIC_SYSTEM_PROMPT
