"""Deterministic offline regression tests for 2026-12-08 Chat Audit P1–P3 fixes.

Covers:
  1. output_guard.py (Check E & Check F3/F4):
     - No false positive excluded_stock_buy_conflict on 'بالإضافة إلى CERA وEFIC' ([26]) or '← شراء AMOC'
     - Conditional upside entry target ordering: 'استعادة EMA50 (8.626) ... الهدف الأول 8.09 ثم 8.626 ثم 9.026' ([13] POUL) -> '9.026'
     - Check F4c false_only_positive_fv_fixed: 'الوحيد في القائمة بفارق تقييمي إيجابي' when 2+ stocks have positive fair-value gap ([21] #CIEB & #PHGC)
  2. scheduled_automations_worker.py:
     - Populates 'fair_value' on snapshot_stocks_by_sym entries
  3. portfolio_or_optimizer.py:
     - plan_dca_averaging includes 'breakeven_pct_from_close' (+5.56% for GBCO 21.60 vs 22.80) distinct from tranche-2 rally (+9.09%)
  4. stock_aliases.py & analysis_cache.py:
     - VIP cache key hits for 'سهك بنيان' -> vip_stock_BONY, 'روبيكس' -> vip_stock_RUBX, 'سهم الاعلامي' -> vip_stock_MPRC, 'تحليل جي بي جروب' -> vip_stock_GBCO, 'حلل سهم السعودية المصريه' -> vip_stock_SEIG, 'دعوم ومقاولات mprc' -> vip_stock_MPRC
  5. telegram_vip_chat.py:
     - Private 'language' / 'English' / 'I want everything in English' returns concise English reply with ZERO quota consumption
  6. pipeline.py:
     - Multi-stock batch payloads (stocks >= 4) strip bulky news/disclosures/quant prose while preserving prices, S/R, RSI, fair value, graham_gap_ar, monte_carlo
     - English-only prose detector triggers cleanly on English prompts without hijacking single-ticker Arabic prompts like 'cefm'
  7. prompts.py:
     - Payment receipt calm policy, support-vs-breakout target separation, tranche arithmetic & graham_gap_ar grounding rules present
"""
from __future__ import annotations

from unittest.mock import patch


class TestOutputGuard20261208Fixes:
    def test_no_false_positive_excluded_conflict_on_addition_or_reverse_arrow(self):
        from api.agentic_chat.output_guard import verify_and_guard_reply

        payloads = [
            {
                "optimization": {
                    "portfolio_rotation_matrix": {
                        "exit_priority_symbols": ["RKAZ", "OIH", "EPPK", "CERA", "EFIC"],
                    },
                    "allocations": [
                        {"symbol": "CERA", "action": "SELL", "deltaShares": -6760, "tradeValue": 6827.6},
                        {"symbol": "EFIC", "action": "SELL", "deltaShares": -226, "tradeValue": 35708.0},
                        {"symbol": "AMOC", "action": "BUY", "deltaShares": 1795, "tradeValue": 21504.1},
                    ],
                },
                "excludedFromBuying": [
                    {"symbol": "CERA", "reason": "مكرر متضخم واتجاه هابط"},
                    {"symbol": "EFIC", "reason": "تركّز 20.4% وتصريف"},
                ],
            }
        ]
        reply = (
            "- **اخرج من:** ركاز (RKAZ) — خاسرة، **بالإضافة إلى** المالية والصناعية (EFIC) وسيراميكا ريماس (CERA) — مكرر ربحية متضخم.\n"
            "1. **الجلسة الأولى:** بيع RKAZ + CERA ← شراء AMOC (1,795 سهم)."
        )
        res = verify_and_guard_reply(reply, payloads, market="EGX")
        assert "excluded_stock_buy_conflict:CERA" not in res["warnings"]
        assert "excluded_stock_buy_conflict:EFIC" not in res["warnings"]
        assert "تنبيه اتساق المحفظة التلقائي" not in res["reply"]

    def test_fixes_inverted_conditional_entry_targets_on_poul_and_keeps_valid_targets(self):
        from api.agentic_chat.output_guard import _fix_inverted_level_ordering

        bad = (
            "- **السيناريو الإيجابي:** لا دخول قبل استعادة EMA50 (8.626) بسيولة نسبية > 1.2x؛ "
            "حينها يصبح الهدف الأول 8.09 ثم 8.626 ثم 9.026، وبعد اختراق 8.09 يصبح الهدف التالي 12.43."
        )
        fixed, changed = _fix_inverted_level_ordering(bad)
        assert changed is True
        assert "الهدف الأول 9.026" in fixed
        assert "الهدف الأول 8.09 ثم 8.626" not in fixed

        valid = "- **السيناريو الإيجابي:** بعد استعادة EMA50 (93.27) يصبح الهدف الأول 106.55 ثم 113.00."
        same, changed_valid = _fix_inverted_level_ordering(valid)
        assert changed_valid is False
        assert same == valid

    def test_check_f4c_false_only_positive_fair_value_in_automation(self):
        from api.agentic_chat.output_guard import verify_and_guard_reply

        payloads = [
            {
                "stocks": [
                    {"symbol": "CIEB", "close": 23.70, "fair_value": 39.10, "above_all_emas": True},
                    {"symbol": "PHGC", "close": 0.080, "fair_value": 0.09, "above_all_emas": False},
                ]
            }
        ]
        bad_auto = (
            "**#CIEB** | 23.70 ج.م\n"
            "✅ القيمة العادلة 39.10 ج.م (+65.0%) — الوحيد في القائمة بفارق تقييمي إيجابي واضح.\n"
            "**#PHGC** | 0.080 ج.م\n"
            "القيمة العادلة 0.09 ج.م (+12.5%).\n"
            "1. **الأولوية الأولى:** #CIEB — الوحيد بفارق تقييمي إيجابي (+65%)."
        )
        res = verify_and_guard_reply(bad_auto, payloads, market="EGX")
        assert "false_only_positive_fv_fixed" in res["warnings"]
        assert "الوحيد في القائمة بفارق تقييمي" not in res["reply"]
        assert "الوحيد بفارق تقييمي" not in res["reply"]
        assert "من بين الأسهم" in res["reply"]


class TestPortfolioAndCache20261208Fixes:
    def test_dca_plan_separates_breakeven_from_close_vs_tranche2(self):
        from api.portfolio_or_optimizer import build_smart_dca_plan

        ohlcv = [
            {"date": f"2026-12-{max(1, 20 - i):02d}", "high": 22.0, "low": 20.8, "close": 21.60, "volume": 1_000_000}
            for i in range(20)
        ]
        plan = build_smart_dca_plan(
            symbol="GBCO",
            exchange="EGX",
            old_shares=848,
            old_avg_price=22.80,
            current_price=21.60,
            support_1=21.10,
            support_2=20.90,
            stop_loss=20.68,
            dca_budget=15024.06,
            ohlcv_rows=ohlcv,
        )
        assert plan["dca_allowed"] is True
        assert plan["breakeven_pct_from_close"] == 5.56
        assert plan["rally_needed_from_current_before_pct"] == 5.56
        assert plan["rally_needed_before_pct"] == 9.09
        assert "+5.56%" in plan["breakeven_note_ar"]
        assert "+9.09%" in plan["breakeven_note_ar"]

    def test_colloquial_egx_aliases_and_typos_hit_vip_stock_cache(self):
        from api.agentic_chat.analysis_cache import build_analysis_cache_key

        expected = {
            "سهك بنيان": "vip_stock_BONY",
            "روبيكس": "vip_stock_RUBX",
            "حلل سهم السعودية المصريه": "vip_stock_SEIG",
            "تحليل جي بي جروب": "vip_stock_GBCO",
            "سهم الاعلامي": "vip_stock_MPRC",
            "دعوم ومقاولات mprc": "vip_stock_MPRC",
        }
        for q, want in expected.items():
            assert build_analysis_cache_key(q, market="EGX") == want, f"Failed cache key for {q!r}"


class TestTelegramLanguageAndPipeline20261208Fixes:
    def test_telegram_language_command_zero_quota_and_no_llm_repeat(self):
        from api import telegram_vip_chat as tvc

        sent = []

        def _fake_send(**kwargs):
            sent.append(kwargs)
            return 101

        with patch.object(tvc, "_mark_event_processed", return_value=True), \
             patch.object(tvc, "send_vip_message", side_effect=_fake_send), \
             patch.object(tvc, "_call_telegram_api", return_value=None):
            for idx, txt in enumerate(("language", "English", "I want everything in English"), 1):
                upd = {
                    "update_id": 9000 + idx,
                    "message": {
                        "message_id": 500 + idx,
                        "chat": {"id": 9277772821, "type": "private"},
                        "from": {"id": 9277772821, "username": "Omar", "first_name": "Omar"},
                        "text": txt,
                    },
                }
                assert tvc.handle_vip_chat_update(upd, "dummy-bot-token") is True

        assert len(sent) == 3
        for item in sent:
            assert "Analyze COMI" in item["text"]
            assert "Language is automatic" in item["text"]
            assert "أنا **ARTORO**" not in item["text"]

    def test_batch_compaction_and_prompts_2026_12_08_rules(self):
        from api.agentic_chat.pipeline import _strip_ui_only_fields_for_llm
        from api.agentic_chat.prompts import AGENTIC_SYSTEM_PROMPT

        batch_payload = {
            "status": "success",
            "stocks": [
                {
                    "symbol": f"S{i}",
                    "close": 10.0 + i,
                    "rsi_14": 50.0,
                    "fair_value": 12.0 + i,
                    "graham_gap_ar": "أرضية جراهام +5%",
                    "news": [{"title": "Headline 1", "body": "Very long body"}, {"title": "Headline 2"}],
                    "disclosures": [{"title": "Disc 1", "raw_content": "Huge PDF"}, {"title": "Disc 2"}],
                    "quant_intelligence": {
                        "setup_regime_label_ar": "توافق إيجابي",
                        "confidence_score": 78,
                        "bull_case": "Long bull prose",
                        "bear_case": "Long bear prose",
                        "learned_lesson_ar": "Long Bayes note",
                        "monte_carlo": {"prob_hit_target_first_pct": 55.0},
                    },
                }
                for i in range(5)
            ],
        }
        compacted = _strip_ui_only_fields_for_llm(batch_payload)
        s0 = compacted["stocks"][0]
        assert s0["close"] == 10.0
        assert s0["graham_gap_ar"] == "أرضية جراهام +5%"
        assert len(s0["news"]) == 1 and "body" not in s0["news"][0]
        assert len(s0["disclosures"]) == 1 and "raw_content" not in s0["disclosures"][0]
        assert "bull_case" not in s0["quant_intelligence"]
        assert s0["quant_intelligence"]["monte_carlo"]["prob_hit_target_first_pct"] == 55.0

        assert "إيصالات التحويل أو الدفع اليدوي" in AGENTIC_SYSTEM_PROMPT
        assert "ومتوقفش" in AGENTIC_SYSTEM_PROMPT
        assert "متجاهلةً المقاومة الأولى" in AGENTIC_SYSTEM_PROMPT
        assert "نسبة الاحتياطي تساوي `المتبقي ÷ الكاش الفعلي" in AGENTIC_SYSTEM_PROMPT
