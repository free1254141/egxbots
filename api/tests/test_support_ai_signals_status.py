"""Offline deterministic tests for Support AI Agent live intraday signals status tool."""
from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import patch


class _FakeSupportQuery:
    def __init__(self, rows):
        self._rows = list(rows or [])

    def select(self, *_args, **_kwargs):
        return self

    def eq(self, *_args, **_kwargs):
        return self

    def or_(self, expression):
        assert expression == "model_name.is.null,model_name.neq.manual_reviewed"
        self._rows = [r for r in self._rows if r.get("model_name") != "manual_reviewed"]
        return self

    def order(self, *_args, **_kwargs):
        return self

    def limit(self, *_args, **_kwargs):
        return self

    def execute(self):
        return SimpleNamespace(data=self._rows)


class _FakeSupportSB:
    def __init__(self, handler):
        self._handler = handler
        self.calls = []

    def table(self, name: str):
        self.calls.append(name)
        return _FakeSupportQuery(self._handler(name))


class TestSupportAISignalsStatus:
    def test_bear_shield_active_reports_platform_wide_pause_and_last_signal(self):
        from api import support_ai_agent as sa

        def _handler(tbl: str):
            if tbl == "market_cache":
                return [
                    {
                        "computed_at": "2026-12-08T10:18:33+00:00",
                        "payload": {
                            "regime": "bear",
                            "reject_buys": True,
                            "market_context": {
                                "regime": "bear",
                                "reject_buys": True,
                                "market_stress": True,
                                "reasons": ["both_indices_below_sma50"],
                                "egx30": {"date": "2026-12-08", "close": 51229.4, "sma50": 51248.45, "above_sma50": False},
                                "egx100": {"date": "2026-12-08", "close": 23153.1, "sma50": 23651.80, "above_sma50": False},
                                "breadth": {"advancing": 144, "declining": 68},
                            },
                        },
                    }
                ]
            if tbl == "bot_states":
                return [
                    {
                        "updated_at": "2026-12-08T11:32:33+00:00",
                        "state": {
                            "sent_today": {"date": "2026-12-08", "sent_keys": []},
                            "last_scan": {
                                "timestamp": "2026-12-08T11:32:33+00:00",
                                "total_symbols_scanned": 225,
                                "alerts_dispatched": 0,
                            },
                            "active_signals": [],
                            "closed_signals": [
                                {
                                    "symbol": "ABUK",
                                    "entry_date": "2026-12-03",
                                    "exit_date": "2026-12-06",
                                    "exit_reason": "وقف خسارة",
                                    "return_pct": -2.8,
                                }
                            ],
                        },
                    }
                ]
            if tbl == "scan_results":
                return []
            return []

        fake_sb = _FakeSupportSB(_handler)
        sa._SIGNALS_STATUS_CACHE.clear()
        try:
            with patch.object(sa, "_init_supabase", return_value=None), \
                 patch.object(sa, "_supabase", fake_sb):
                out = sa.tool_get_platform_signals_status("EGX")
            assert out["shield_active"] is True
            assert out["scanner_healthy"] is True
            assert out["active_signals_count"] == 0
            assert out["total_symbols_scanned"] == 225
            assert out["latest_closed_signal"]["symbol"] == "ABUK"
            assert "جميع المشتركين" in out["status_summary_ar"]
            assert "225" in out["status_summary_ar"]
            assert "2026-12-03" in out["status_summary_ar"]
        finally:
            sa._SIGNALS_STATUS_CACHE.clear()

    def test_bull_market_with_active_signals_and_cache_hit(self):
        from api import support_ai_agent as sa

        def _handler(tbl: str):
            if tbl == "market_cache":
                return [
                    {
                        "computed_at": "2026-12-08T10:18:33+00:00",
                        "payload": {
                            "regime": "bull",
                            "reject_buys": False,
                            "market_context": {
                                "regime": "bull",
                                "reject_buys": False,
                                "egx30": {"above_sma50": True},
                                "egx100": {"above_sma50": True},
                            },
                        },
                    }
                ]
            if tbl == "bot_states":
                return [
                    {
                        "updated_at": "2026-12-08T11:32:33+00:00",
                        "state": {
                            "sent_today": {"date": "2026-12-08", "sent_keys": ["FWRY:breakout"]},
                            "last_scan": {"timestamp": "2026-12-08T11:32:33+00:00", "total_symbols_scanned": 225, "alerts_dispatched": 1},
                            "active_signals": [{"symbol": "FWRY", "entry_date": "2026-12-08", "scanner_type": "breakout"}],
                            "closed_signals": [],
                        },
                    }
                ]
            if tbl == "scan_results":
                return [
                    {"symbol": "TMGH", "created_at": "2026-12-08T09:00:00+00:00", "model_name": None},
                    {"symbol": "QA_MANUAL", "created_at": "2026-12-08T09:01:00+00:00", "model_name": "manual_reviewed"},
                ]
            return []

        fake_sb = _FakeSupportSB(_handler)
        sa._SIGNALS_STATUS_CACHE.clear()
        try:
            with patch.object(sa, "_init_supabase", return_value=None), \
                 patch.object(sa, "_supabase", fake_sb):
                out1 = sa.tool_get_platform_signals_status("EGX")
                calls_after_first = len(fake_sb.calls)
                out2 = sa.tool_get_platform_signals_status("EGX")
                assert len(fake_sb.calls) == calls_after_first
            assert out1["shield_active"] is False
            assert out1["active_signals_count"] == 1
            assert out1["system1_open_count"] == 1
            assert "1 إشارات مفتوحة" in out1["status_summary_ar"]
            assert out2 is out1
        finally:
            sa._SIGNALS_STATUS_CACHE.clear()

    def test_tool_schema_dispatcher_and_prompt_anti_speculation(self):
        from api import support_ai_agent as sa

        tool_names = {t["function"]["name"] for t in sa.SUPPORT_AI_TOOLS}
        assert "get_platform_signals_status" in tool_names
        assert "get_platform_signals_status" in sa.SUPPORT_SYSTEM_PROMPT
        assert "يُمنع منعاً باتاً أن تطلب من العميل سؤال بقية المشتركين" in sa.SUPPORT_SYSTEM_PROMPT

        with patch.object(sa, "tool_get_platform_signals_status", return_value={"ok": True, "shield_active": True}):
            raw = sa.execute_support_tool("get_platform_signals_status", {"exchange": "EGX"})
        parsed = json.loads(raw)
        assert parsed["shield_active"] is True
