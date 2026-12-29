"""Regression tests for the 2026-12-09/10 chat review fixes.

Covers:
  1. next_egx_session: Wednesday -> Thursday (not Sunday), Thursday after close -> Sunday.
  2. RSI extreme-label guard: RSI 37.4 is not "تشبع بيعي"; <30 / >70 stay unchanged.
  3. Prompt rules for score, proximity, "highest today", RSI and commission.
  4. Scheduled worker passes the same sector multiples as the chat fair-value tool.
"""
from __future__ import annotations

import inspect
from datetime import date, datetime
from zoneinfo import ZoneInfo

from api.egx_trading_calendar import next_egx_session


CAIRO = ZoneInfo("Africa/Cairo")


class TestNextEgxSession:
    def test_wednesday_before_close_is_today(self):
        assert next_egx_session(datetime(2026, 12, 9, 9, 0, tzinfo=CAIRO)) == date(2026, 12, 9)

    def test_wednesday_after_close_is_thursday_not_sunday(self):
        assert next_egx_session(datetime(2026, 12, 9, 15, 0, tzinfo=CAIRO)) == date(2026, 12, 10)

    def test_thursday_after_close_is_sunday(self):
        assert next_egx_session(datetime(2026, 12, 10, 15, 0, tzinfo=CAIRO)) == date(2026, 12, 13)

    def test_friday_and_saturday_are_sunday(self):
        assert next_egx_session(datetime(2026, 12, 11, 9, 0, tzinfo=CAIRO)) == date(2026, 12, 13)
        assert next_egx_session(datetime(2026, 12, 12, 9, 0, tzinfo=CAIRO)) == date(2026, 12, 13)

    def test_sunday_before_open_is_sunday(self):
        assert next_egx_session(datetime(2026, 12, 13, 9, 0, tzinfo=CAIRO)) == date(2026, 12, 13)

    def test_close_boundary(self):
        assert next_egx_session(datetime(2026, 12, 9, 14, 34, tzinfo=CAIRO)) == date(2026, 12, 9)
        assert next_egx_session(datetime(2026, 12, 9, 14, 35, tzinfo=CAIRO)) == date(2026, 12, 10)


class TestRsiExtremeLabels:
    def test_rsi_37_is_not_oversold(self):
        from api.agentic_chat.output_guard import verify_and_guard_reply

        reply = "### تحليل\n- RSI 37.4 (تشبع بيعي) والسيولة 1.73x."
        res = verify_and_guard_reply(reply, [], market="EGX")
        assert "rsi_extreme_label_fixed" in res["warnings"]
        assert "تشبع بيعي" not in res["reply"]
        assert "ضعف نسبي" in res["reply"]
        assert "ضعف نسبي (" not in res["reply"]

    def test_rsi_24_is_still_oversold(self):
        from api.agentic_chat.output_guard import verify_and_guard_reply

        reply = "### تحليل\n- RSI 24.9 (تشبع بيعي حاد) مع دعم 6.288."
        res = verify_and_guard_reply(reply, [], market="EGX")
        assert "rsi_extreme_label_fixed" not in res["warnings"]
        assert "تشبع بيعي حاد" in res["reply"]

    def test_rsi_68_is_not_overbought(self):
        from api.agentic_chat.output_guard import verify_and_guard_reply

        reply = "### تحليل\n- RSI 68.3 (تشبع شرائي) قرب المقاومة."
        res = verify_and_guard_reply(reply, [], market="EGX")
        assert "rsi_extreme_label_fixed" in res["warnings"]
        assert "تشبع شرائي" not in res["reply"]
        assert "قوة نسبية" in res["reply"]
        assert "قوة نسبية (" not in res["reply"]

    def test_rsi_74_is_still_overbought(self):
        from api.agentic_chat.output_guard import verify_and_guard_reply

        reply = "### تحليل\n- RSI 74.4 (تشبع شرائي) لا تطارد السعر."
        res = verify_and_guard_reply(reply, [], market="EGX")
        assert "rsi_extreme_label_fixed" not in res["warnings"]
        assert "تشبع شرائي" in res["reply"]

    def test_threshold_phrasings_are_not_readings(self):
        """`RSI فوق 70` / `RSI>70` must not be parsed as the RSI value."""
        from api.agentic_chat.output_guard import verify_and_guard_reply

        for reply in (
            "### تحليل\n- RSI فوق 70 (تشبع شرائي) — زخم قوي.",
            "### تحليل\n- RSI>70 (تشبع شرائي) — زخم قوي.",
            "### تحليل\n- RSI < 30 (تشبع بيعي) — ضغط بيع.",
            "### تحليل\n- RSI (تشبع شرائي) بلا رقم صريح.",
        ):
            res = verify_and_guard_reply(reply, [], market="EGX")
            assert "rsi_extreme_label_fixed" not in res["warnings"], reply
            assert res["reply"] == reply

    def test_negated_labels_are_left_untouched(self):
        """`ليس/لا/دون تشبع ...` are correct statements and must not be rewritten."""
        from api.agentic_chat.output_guard import verify_and_guard_reply

        cases = (
            ("RSI 35.2 — ليس تشبع بيعي، مجرد هدوء.", "ليس تشبع بيعي"),
            ("RSI 41.0 — لا تشبع بيعي ولا شرائي.", "لا تشبع بيعي ولا شرائي"),
            ("RSI 67.0 (قوة نسبية دون تشبع شرائي).", "دون تشبع شرائي"),
            ("RSI 66.0 — قوة نسبية مرتفعة دون تشبع شرائي.", "دون تشبع شرائي"),
        )
        for reply, expected in cases:
            res = verify_and_guard_reply(reply, [], market="EGX")
            assert "rsi_extreme_label_fixed" not in res["warnings"], reply
            assert expected in res["reply"], reply
            assert "قوة نسبية (" not in res["reply"], reply
            assert "ضعف نسبي (" not in res["reply"], reply

    def test_threshold_line_keeps_valid_label_after_value(self):
        """A true `RSI 74` reading must keep `تشبع شرائي` even with a negation nearby."""
        from api.agentic_chat.output_guard import verify_and_guard_reply

        reply = "### تحليل\n- RSI 74.4 (تشبع شرائي) — لا تطارد السعر."
        res = verify_and_guard_reply(reply, [], market="EGX")
        assert "rsi_extreme_label_fixed" not in res["warnings"]
        assert "تشبع شرائي" in res["reply"]

    def test_rsi_above_70_must_not_be_called_strength(self):
        """Fields labelled `قوة نسبية` at RSI > 70 must become `تشبع شرائي`."""
        from api.agentic_chat.output_guard import verify_and_guard_reply

        reply = (
            "### تحليل\n"
            "- AMII | 9.34 | RSI 71.19 فوق 70 = قوة نسبية يستدعي انتظار تهدئة."
        )
        res = verify_and_guard_reply(reply, [], market="EGX")
        assert "rsi_extreme_label_fixed" in res["warnings"]
        assert "تشبع شرائي" in res["reply"]
        assert "قوة نسبية" not in res["reply"]

    def test_rsi_below_30_must_not_be_called_weakness(self):
        from api.agentic_chat.output_guard import verify_and_guard_reply

        reply = "### تحليل\n- RSI 24.9 | ضعف نسبي مع دعم 6.288."
        res = verify_and_guard_reply(reply, [], market="EGX")
        assert "rsi_extreme_label_fixed" in res["warnings"]
        assert "تشبع بيعي" in res["reply"]
        assert "ضعف نسبي" not in res["reply"]

    def test_mid_range_strength_label_is_untouched(self):
        from api.agentic_chat.output_guard import verify_and_guard_reply

        reply = "### تحليل\n- RSI 65.78 | قوة نسبية مع مساحة صعود متاحة."
        res = verify_and_guard_reply(reply, [], market="EGX")
        assert "rsi_extreme_label_fixed" not in res["warnings"]
        assert res["reply"] == reply

    def test_strength_label_near_word_tashbee_is_untouched(self):
        """When the sentence already mentions `تشبع`, the guard must not guess."""
        from api.agentic_chat.output_guard import verify_and_guard_reply

        reply = "### تحليل\n- RSI 72.0 | قوة نسبية دون تشبع شرائي مؤكد."
        res = verify_and_guard_reply(reply, [], market="EGX")
        assert "rsi_extreme_label_fixed" not in res["warnings"]
        assert res["reply"] == reply

    def test_two_symbol_comparison_is_not_rewritten(self):
        """A label in a two-stock comparison may belong to the other ticker."""
        from api.agentic_chat.output_guard import verify_and_guard_reply

        reply = "- AMII RSI 71.2 بينما EPCO RSI 65.8 قوة نسبية."
        res = verify_and_guard_reply(reply, [], market="EGX")
        assert "rsi_extreme_label_fixed" not in res["warnings"]
        assert res["reply"] == reply


class TestCrossImageRetraction:
    def test_non_financial_image_rule_blocks_retraction(self):
        from api.agentic_chat.vision import format_vision_context_for_prompt

        ctx = format_vision_context_for_prompt({
            "image_type": "unknown",
            "symbols": [],
            "technical_observations": [],
            "user_relevant_summary": "صورة تخطيطية بخطوط بسيطة",
            "uncertainties": [],
        })
        assert "لا تنسب محتوى هذه الصورة إلى صورة سابقة" in ctx
        assert "اترك الأرقام السابقة قائمة" in ctx

    def test_portfolio_image_rule_does_not_carry_retraction_text(self):
        from api.agentic_chat.vision import format_vision_context_for_prompt

        ctx = format_vision_context_for_prompt({
            "image_type": "portfolio",
            "symbols": [{"symbol": "CPME", "visible_values": {"quantity": 100, "average_price": 10.0}}],
            "technical_observations": [],
        })
        assert "لا تنسب محتوى هذه الصورة إلى صورة سابقة" not in ctx
        assert "CPME" in ctx


class TestStaleQuoteTransparency:
    def test_stale_quote_payload_adds_note(self):
        from api.agentic_chat.output_guard import verify_and_guard_reply

        payloads = [{
            "symbol": "SAIB",
            "close": 3.03,
            "change_pct": 19.76,
            "date": "2026-12-08",
            "quote_is_stale": True,
        }]
        reply = "### جلسة 2026-12-09\n| SAIB | 3.03 | +19.76% |"
        res = verify_and_guard_reply(reply, payloads, market="EGX")
        assert "stale_quote_note_injected" in res["warnings"]
        assert "تنبيه حداثة" in res["reply"]

    def test_fresh_payload_does_not_add_note(self):
        from api.agentic_chat.output_guard import verify_and_guard_reply

        payloads = [{"symbol": "SAIB", "close": 3.03, "change_pct": 0.0, "date": "2026-12-09"}]
        reply = "### جلسة 2026-12-09\n| SAIB | 3.03 | 0.00% |"
        res = verify_and_guard_reply(reply, payloads, market="EGX")
        assert "stale_quote_note_injected" not in res["warnings"]
        assert "تنبيه حداثة" not in res["reply"]


class TestPromptAndFairValueRules:
    def test_agentic_prompt_contains_review_rules(self):
        from api.agentic_chat import prompts

        text = prompts.AGENTIC_SYSTEM_PROMPT
        assert "سكور شامل" in text
        assert "أعلى في هذه القائمة" in text
        assert "netCashAfterFees" in text
        assert "≤ 3%" in text or "<= 3%" in text

    def test_automation_prompt_contains_next_session_rule(self):
        from api import scheduled_automations_worker as worker

        text = worker.AUTOMATION_STATIC_SYSTEM_PROMPT
        assert "الجلسة القادمة (حتمي)" in text
        assert "سكور شامل" in text
        assert "تشبع بيعي" in text and "30" in text

    def test_scheduled_worker_passes_sector_multiples_to_fair_value(self):
        from api import scheduled_automations_worker as worker

        src = inspect.getsource(worker)
        assert "sector_median_pe=sector_pe" in src
        assert "sector_median_pb=sector_pb" in src

    def test_round_two_prompt_rules_present(self):
        from api import scheduled_automations_worker as worker
        from api.agentic_chat import prompts

        agentic = prompts.AGENTIC_SYSTEM_PROMPT
        auto = worker.AUTOMATION_STATIC_SYSTEM_PROMPT
        for text in (agentic, auto):
            assert "البديل الشرعي الوحيد" in text
            assert "متوسط التكلفة − سعر الوقف" in text
        assert "remaining_cash_affordable_shares" in agentic
        assert "أسفلها" in agentic

    def test_round_three_prompt_rules_present(self):
        from api import scheduled_automations_worker as worker
        from api.agentic_chat import prompts

        agentic = prompts.AGENTIC_SYSTEM_PROMPT
        auto = worker.AUTOMATION_STATIC_SYSTEM_PROMPT
        for text in (agentic, auto):
            assert "بلا مراكز مسجلة" in text
            assert "توقيت اللقطة" in text
        assert "portfolio_is_empty" in agentic
        assert "budgetReconciliationAr" in agentic
        assert "avgBuyPrice" in agentic
        assert "composite_score" in agentic
        assert "سكور شامل" in auto


class TestEmptyPortfolioTruth:
    def test_empty_account_payload_adds_hard_note(self):
        from api.agentic_chat.tools_execution import _build_portfolio_view_payload

        res = _build_portfolio_view_payload(None, [], [], 113.59)
        assert res["positions_count"] == 0
        assert res["portfolio_is_empty"] is True
        note = res["portfolio_note_ar"]
        assert "لا يوجد أي مركز مفتوح" in note
        assert "يُمنع سرد أي أسهم كمراكز مملوكة" in note
        assert "113.59" in note

    def test_watchlist_only_account_is_not_ownership(self):
        from api.agentic_chat.tools_execution import _build_portfolio_view_payload

        res = _build_portfolio_view_payload(
            None, [], [{"symbol": "CPME", "quantity": None}], 0.0
        )
        assert res["positions_count"] == 0
        assert res["portfolio_is_empty"] is True
        assert "قائمة متابعة" in res["portfolio_note_ar"]


class TestLlmPayloadBudget:
    def test_long_price_series_is_capped_for_the_prompt(self):
        from api.agentic_chat.pipeline import _strip_ui_only_fields_for_llm

        rows = [
            {"date": f"2026-01-{i:02d}", "close": 10.0 + i, "volume": 1000 + i}
            for i in range(1, 29)
        ] * 4  # 112 dated bars
        payload = {"stocks": [{"symbol": "TEST", "history": rows}]}
        cleaned = _strip_ui_only_fields_for_llm(payload)
        history = cleaned["stocks"][0]["history"]
        assert len(history) == 40
        # Newest tail retained (the caller passes newest-first data).
        assert history[-1] == rows[-1]

    def test_short_series_and_non_series_lists_are_untouched(self):
        from api.agentic_chat.pipeline import _strip_ui_only_fields_for_llm

        short = [{"date": "2026-01-01", "close": 10.0}] * 5
        news = [{"title": f"n{i}", "body": "x"} for i in range(80)]
        cleaned = _strip_ui_only_fields_for_llm({"stocks": [{"symbol": "T", "series": short}], "news": news})
        assert len(cleaned["stocks"][0]["series"]) == 5
        assert len(cleaned["news"]) == 80


class TestLatencyAttribution:
    def test_usage_finalizer_exposes_llm_and_tool_timings(self):
        from api.agentic_chat.pipeline import _finalize_usage_cost, _new_usage_accumulator

        acc = _new_usage_accumulator()
        acc["llm_ms"] = 61000
        acc["tool_ms"] = 1200
        out = _finalize_usage_cost(acc, cached=False)
        assert out["llm_ms"] == 61000
        assert out["tool_ms"] == 1200
        assert out["llm_rounds"] == 0


class TestPositionSizingDeterministic:
    """The live chat computed 1000/10 by hand with a 0.3% fee instead of the system's 0.18%.

    ``calculate_position`` must size the position deterministically with the market fee.
    """

    def test_size_from_cash_and_price_uses_market_fee(self):
        from api.agentic_chat.tools_execution import _sync_calculate_position

        r = _sync_calculate_position("", cash=1000, price=10)
        assert r["status"] == "success"
        assert r["mode"] == "position_sizing"
        assert r["fee_rate_pct"] == 0.18
        assert r["quantity"] == 99
        assert r["gross_value"] == 990.0
        assert r["estimated_fees"] == 1.78
        assert r["total_cost"] == 991.78
        assert r["remaining_cash"] == 8.22
        assert r["total_cost"] <= 1000.0

    def test_size_with_symbol_uses_db_price(self, monkeypatch):
        from types import SimpleNamespace
        from unittest.mock import Mock

        from api import trap_detector
        from api.agentic_chat import tools_execution as te

        sb = Mock()
        table = sb.from_.return_value
        query = table.select.return_value.eq.return_value.eq.return_value.eq.return_value.order.return_value.limit.return_value
        query.execute.return_value = SimpleNamespace(data=[{"symbol": "CRST", "date": "2026-12-28", "close": 10.0}])
        monkeypatch.setattr(te, "_get_sb_for_market", lambda market: sb)
        monkeypatch.setattr(trap_detector, "last_completed_session", lambda market: "2026-12-28")

        r = te._sync_calculate_position("CRST", cash=1000)
        sb.from_.assert_called_once_with("stock_prices")
        table.select.return_value.eq.return_value.eq.assert_called_once_with("symbol", "CRST")
        table.select.return_value.eq.return_value.eq.return_value.eq.assert_called_once_with("date", "2026-12-28")
        assert r["status"] == "success"
        assert r["quantity"] == 99
        assert r["price"] == 10.0
        assert r["price_source"] == "stored_daily_price"
        assert r["price_as_of"] == "2026-12-28"
        assert r["remaining_cash"] == 8.22

    def test_missing_price_and_symbol_returns_clear_error(self):
        from api.agentic_chat.tools_execution import _sync_calculate_position

        r = _sync_calculate_position("", cash=1000)
        assert r["status"] == "error"
        assert "حدد السعر" in r["message"] or "السهم" in r["message"]


class TestPromptSymbolGuard:
    """The original CRST→IRON bug: the model requested a symbol the user never asked for."""

    def test_extracts_named_ticker_from_prompt(self):
        from api.agentic_chat.tools_execution import _symbols_mentioned_in_prompt

        assert "CRST" in _symbols_mentioned_in_prompt("حلل سهم CRST")
        assert "CRST" in _symbols_mentioned_in_prompt("حلل سهم كريست مارك")

    def test_rejects_tool_symbol_not_mentioned_by_user(self):
        from api.agentic_chat.tools_execution import _validate_requested_against_prompt

        err = _validate_requested_against_prompt(["IRON"], "حلل سهم CRST")
        assert err is not None
        assert "CRST" in err and "IRON" in err

    def test_allows_tool_symbol_matching_user(self):
        from api.agentic_chat.tools_execution import _validate_requested_against_prompt

        assert _validate_requested_against_prompt(["CRST"], "حلل سهم CRST") is None

    def test_allows_arabic_requested_name(self):
        from api.agentic_chat.tools_execution import _validate_requested_against_prompt

        assert _validate_requested_against_prompt(["كريست مارك"], "حلل سهم كريست مارك") is None

    def test_allows_when_user_named_no_symbol(self):
        from api.agentic_chat.tools_execution import _validate_requested_against_prompt

        assert _validate_requested_against_prompt(["CRST"], "ايه وضع السوق") is None

    def test_partial_overlap_is_allowed_for_comparisons(self):
        from api.agentic_chat.tools_execution import _validate_requested_against_prompt

        # User named two stocks; the tool asks for one of them → fine.
        assert _validate_requested_against_prompt(["CRST"], "قارن CRST و IRON") is None


class TestGracefulFallback:
    """Users must never see a bare 'حدث خطأ أثناء معالجة المحادثة' bubble."""

    def test_pipeline_assigns_active_args_before_pre_synthesis_validation(self):
        import inspect

        from api.agentic_chat import pipeline

        src = inspect.getsource(pipeline)
        assign_idx = src.index("active_args_by_idx = {c_idx: c_args")
        call_idx = src.index("prepared_calls, tool_results, active_args_by_idx")
        assert assign_idx < call_idx, "active_args_by_idx used before assignment (UnboundLocalError)"

    def test_fallback_summarises_portfolio_view(self):
        from api.agentic_chat.pipeline import _graceful_fallback_reply

        payload = [{
            "operation": "view",
            "positions_count": 15,
            "cash_balance": 4722870.0,
            "totals": {"market_value": 5277130.0, "equity": 10000000.0},
        }]
        reply = _graceful_fallback_reply(payload)
        assert "ملخص محفظتك" in reply
        assert "10,000,000" in reply
        assert "15" in reply

    def test_fallback_summarises_rotation(self):
        from api.agentic_chat.pipeline import _graceful_fallback_reply

        payload = [{
            "optimization": {
                "cashAfterFees": 485254.14,
                "tradeSummary": {"totalSellValue": 1092570.0, "totalBuyValue": 5318645.67},
            }
        }]
        reply = _graceful_fallback_reply(payload)
        assert "ملخص خطة التدوير" in reply
        assert "485,254" in reply

    def test_fallback_is_polite_without_tool_data(self):
        from api.agentic_chat.pipeline import _graceful_fallback_reply

        reply = _graceful_fallback_reply([])
        assert "عذراً" in reply
        assert "حدث خطأ أثناء معالجة المحادثة" not in reply
        assert "إيه وضع محفظتي" in reply


class TestAutomationPortfolioTruth:
    """The bot must not tell a user with 15 positions that the portfolio is empty."""

    def test_manage_automations_returns_portfolio_snapshot(self):
        import inspect

        from api.agentic_chat.tools_execution import _sync_manage_automations

        src = inspect.getsource(_sync_manage_automations)
        assert "portfolio_positions_count" in src
        assert "portfolio_is_empty" in src
        assert "portfolio_symbols" in src

    def test_prompts_forbid_guessing_portfolio_state(self):
        from api import scheduled_automations_worker as worker
        from api.agentic_chat import prompts

        assert "حالة المحفظة لا تُخمَّن" in prompts.AGENTIC_SYSTEM_PROMPT
        assert "portfolio_positions_count" in prompts.AGENTIC_SYSTEM_PROMPT
        assert "لا تقل إن المحفظة فاضية" in worker.AUTOMATION_STATIC_SYSTEM_PROMPT

    def test_prompt_requires_position_sizing_tool(self):
        from api.agentic_chat import prompts

        assert "calculate_position" in prompts.AGENTIC_SYSTEM_PROMPT
        assert "cash` و`price" in prompts.AGENTIC_SYSTEM_PROMPT

    def test_duplicate_relative_strength_phrase_is_collapsed(self):
        from api.agentic_chat.output_guard import verify_and_guard_reply

        reply = "### تحليل\n- RSI 66.9 (قوة نسبية، لم يصل قوة نسبية) مع سيولة ضعيفة."
        res = verify_and_guard_reply(reply, [], market="EGX")
        assert "قوة نسبية، لم يصل قوة نسبية" not in res["reply"]
        assert "rsi_phrase_duplicate_fixed" in res["warnings"]


class TestChatArchiveVisibility:
    """Chats must stay reachable: a new message revives a deleted session."""

    def _router_src(self) -> str:
        from pathlib import Path

        return (Path(__file__).resolve().parents[2] / "api/agentic_chat/router.py").read_text(encoding="utf-8")

    def test_save_payload_revives_deleted_session(self):
        src = self._router_src()
        assert '"is_deleted_by_user": False' in src
        assert '"deleted_at": None' in src

    def test_sessions_endpoint_supports_more_than_20(self):
        src = self._router_src()
        assert "sessions_limit" in src
        assert "limit(20)" not in src

    def test_user_delete_is_soft_and_keeps_messages(self):
        src = self._router_src()
        start = src.index("async def delete_session")
        fn = src[start:start + 3000]
        assert "retained_for_review" in fn
        assert ".delete()" not in fn, "user delete must never hard-delete rows"

    def test_admin_purge_is_the_only_hard_delete_and_requires_admin(self):
        from pathlib import Path

        src = (Path(__file__).resolve().parents[2] /
               "web/src/app/api/admin/ai-chatbot/delete-user-chats/route.ts").read_text(encoding="utf-8")
        assert "requireAdmin" in src
        assert 'from("ai_chat_messages").delete()' in src


def test_market_sma_screen_index_source_failure_is_safe():
    """An unavailable official index must not become an exception or an inferred list."""
    import httpx
    from unittest.mock import patch
    from api.agentic_chat import tools_execution as tools, session_screen, index_constituents
    for error in (ValueError("unverified official membership"), httpx.ConnectError("fixture disconnect")):
        with patch.object(tools, "_get_sb", return_value=object()), \
             patch.object(session_screen, "screen_market_stocks", return_value={
                 "status": "success", "matches": [], "total_matches": 0,
             }), \
             patch.object(index_constituents, "restrict_screen", side_effect=error):
            result = tools._sync_market_sma_screen({"market": "EGX", "direction": "above", "index": "EGX30", "limit": 20})
        assert result["status"] == "error" and result["matches"] == []
        assert "do not infer" in result["message"]
