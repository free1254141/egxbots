"""Regression tests for the dated EGX market-events context (short selling + CBE)."""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from api.agentic_chat.market_events import (
    EGX_EVENTS,
    build_market_events_context,
    days_until,
    event_by_id,
)

CAIRO = ZoneInfo("Africa/Cairo")


def _cairo(y: int, m: int, d: int, h: int = 12) -> dt.datetime:
    return dt.datetime(y, m, d, h, 0, tzinfo=CAIRO)


class TestEventFacts:
    def test_short_selling_event_is_dated_17_december(self):
        ev = event_by_id("egx_short_selling_launch")
        assert ev is not None
        assert ev["date"] == "2026-12-17"
        assert "شورت" in str(ev["title_ar"])

    def test_short_selling_facts_cover_regulatory_limits(self):
        ev = event_by_id("egx_short_selling_launch")
        facts = " ".join(ev["facts_ar"])
        for token in ("40%", "2%", "50%", "140%", "130%", "155"):
            assert token in facts

    def test_cbe_event_carries_current_rates_and_last_decision(self):
        ev = event_by_id("cbe_mpc_2026_12_17")
        facts = " ".join(ev["facts_ar"])
        assert ev["date"] == "2026-12-17"
        assert "29 أكتوبر" in facts
        assert "20%" in facts and "21%" in facts and "20.5%" in facts

    def test_every_event_has_a_real_iso_date(self):
        for ev in EGX_EVENTS:
            assert dt.date.fromisoformat(ev.date)


class TestWindowAndStatus:
    def test_days_until_uses_cairo_calendar(self):
        assert days_until("2026-12-17", _cairo(2026, 12, 11)) == 6
        assert days_until("2026-12-17", _cairo(2026, 12, 17)) == 0
        assert days_until("2026-12-17", _cairo(2026, 12, 18)) == -1

    def test_before_launch_context_forbids_live_claims(self):
        ctx = build_market_events_context(_cairo(2026, 12, 11))
        assert "لم تبدأ بعد" in ctx
        assert "لا تقل إن الشورت سيلينج متاح قبل 17 ديسمبر 2026" in ctx

    def test_launch_day_context_marks_it_live(self):
        ctx = build_market_events_context(_cairo(2026, 12, 17))
        assert "مفعلة رسمياً" in ctx
        assert "ينعقد اليوم" in ctx

    def test_old_events_drop_out_after_the_window(self):
        ctx = build_market_events_context(_cairo(2026, 12, 25))
        # Event details are gone; only the generic "don't invent" rule remains.
        assert "10 شركات سمسرة" not in ctx
        assert "لم تبدأ" not in ctx and "مفعلة رسمياً" not in ctx
        assert "لجنة السياسة النقدية" not in ctx
        assert "51,325.3" not in ctx

    def test_stale_index_does_not_mix_with_dec20_stock_snapshot(self):
        ctx = build_market_events_context(_cairo(2026, 12, 20))
        assert "51,325.3" not in ctx and "50,725.2" not in ctx
        assert "لجنة السياسة النقدية" in ctx

    def test_far_future_events_are_not_described(self):
        ctx = build_market_events_context(_cairo(2026, 11, 1))
        assert "لم تبدأ بعد" not in ctx


class TestMarketScopingAndSize:
    def test_non_egx_markets_get_no_events_block(self):
        for market in ("TASI", "DFM", "QSE", ""):
            assert build_market_events_context(_cairo(2026, 12, 11), market=market) == ""

    def test_block_stays_small_enough_for_latency(self):
        ctx = build_market_events_context(_cairo(2026, 12, 11))
        assert 0 < len(ctx) < 2600

    def test_macro_context_is_dated_and_explains_the_move(self):
        ctx = build_market_events_context(_cairo(2026, 12, 11))
        assert "50,725.2" in ctx and "51,325.3" in ctx
        assert "−1.17%" in ctx or "-1.17%" in ctx


class TestWiring:
    def test_agentic_prompt_has_short_selling_and_rate_rules(self):
        from api.agentic_chat import prompts

        text = prompts.AGENTIC_SYSTEM_PROMPT
        assert "17 ديسمبر 2026" in text
        assert "140%" in text and "130%" in text
        assert "20.5%" in text
        assert "توصية شورت" in text
        assert "50,725.2" not in text and "51,325.3" not in text

    def test_automation_prompt_has_dated_event_rule(self):
        from api import scheduled_automations_worker as worker

        text = worker.AUTOMATION_STATIC_SYSTEM_PROMPT
        assert "17 ديسمبر 2026" in text
        assert "29 أكتوبر 2026" in text

    def test_pipeline_injects_events_after_date_context(self):
        import inspect

        from api.agentic_chat import pipeline

        src = inspect.getsource(pipeline)
        assert "build_market_events_context" in src
        assert 'formatted_messages.append({"role": "system", "content": events_ctx})' in src

    def test_automation_cache_fingerprint_includes_events(self):
        import inspect

        from api import scheduled_automations_worker as worker

        src = inspect.getsource(worker)
        assert "build_market_events_context" in src
        assert "|{events_ctx}|" in src
