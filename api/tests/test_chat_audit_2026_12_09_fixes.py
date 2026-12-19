"""Deterministic offline regression tests for the 2026-12-08 production reply audit.

Covers the still-open defects found while reviewing 2026-12-08 replies:

  1. output_guard.py:
     - Internal review/repair narration leaking into the customer answer
       ("لكن لا وصف لأي منها بـ«الوحيد»" / "نُقلت الصفة ... دون حصرها في سهم واحد").
     - Broken blockquote markdown rendered literally (`> **** - ...`).
  2. tools_execution.py:
     - get_stock and get_stock_levels now share the exact same S1/R1/S2/R2/stop
       computation for the same OHLCV snapshot (no more IFAP/ICFC level drift).
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest


class _FakeQuery:
    def __init__(self, rows):
        self._rows = rows

    def select(self, *_args, **_kwargs):
        return self

    def eq(self, *_args, **_kwargs):
        return self

    def in_(self, *_args, **_kwargs):
        return self

    def not_(self, *_args, **_kwargs):
        return self

    def is_(self, *_args, **_kwargs):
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


class TestInternalNarrationAndMarkdownGuards:
    def test_strips_internal_review_narration_from_automation_reply(self):
        from api.agentic_chat.output_guard import verify_and_guard_reply

        reply = (
            "3. **احتفظ بالمراكز القوية:** #TMGH و#ASCM و#FWRY فوق كل المتوسطات — "
            "لكن لا وصف لأي منها بـ«الوحيد»، وجني جزئي عند المقاومات (90.946 / 58.940 / 18.773).\n"
            "## 🟢 الأسهم فوق المتوسطات الثلاثة\n"
            "*(فوق EMA20 وEMA50 وEMA200 — نُقلت الصفة لكل سهم على حدة دون حصرها في سهم واحد)*"
        )

        res = verify_and_guard_reply(reply, [], market="EGX")

        assert "internal_review_narration_stripped" in res["warnings"]
        assert res["block_cache"] is True
        # The leaked meta text is gone.
        assert "لا وصف لأي" not in res["reply"]
        assert "نُقلت الصفة" not in res["reply"]
        assert "دون حصرها" not in res["reply"]
        # The customer-facing content survives.
        assert "وجني جزئي عند المقاومات" in res["reply"]
        assert "*(فوق EMA20 وEMA50 وEMA200)*" in res["reply"]

    def test_keeps_clean_reply_untouched(self):
        from api.agentic_chat.output_guard import verify_and_guard_reply

        reply = "3. **احتفظ بالمراكز القوية:** #TMGH و#ASCM فوق المتوسطات، وجني جزئي عند 90.946."
        res = verify_and_guard_reply(reply, [], market="EGX")
        assert "internal_review_narration_stripped" not in res["warnings"]
        assert "broken_quote_markdown_fixed" not in res["warnings"]
        assert res["reply"] == reply

    def test_fixes_broken_blockquote_asterisks(self):
        from api.agentic_chat.output_guard import verify_and_guard_reply

        reply = (
            "> **** - شركة بالم هيلز (PHDC) **مدرج ضمن مؤشر EGX33 الشرعي**، "
            "والسبب: «قرار لجنة الرقابة الشرعية»."
        )

        res = verify_and_guard_reply(reply, [], market="EGX")

        assert "broken_quote_markdown_fixed" in res["warnings"]
        assert res["block_cache"] is True
        assert "****" not in res["reply"]
        assert res["reply"].startswith("> - شركة بالم هيلز")


class _FilteringQuery:
    """Tiny fake PostgREST query that honours eq/in_/order/limit filters."""

    def __init__(self, rows):
        self._rows = list(rows)

    def select(self, *_args, **_kwargs):
        return self

    def eq(self, column, value):
        self._rows = [r for r in self._rows if str(r.get(column)) == str(value)]
        return self

    def in_(self, column, values):
        wanted = {str(v) for v in values}
        self._rows = [r for r in self._rows if str(r.get(column)) in wanted]
        return self

    def not_(self, *_args, **_kwargs):
        return self

    def is_(self, *_args, **_kwargs):
        return self

    def order(self, column, desc=False):
        self._rows.sort(key=lambda r: (r.get(column) is None, r.get(column)), reverse=bool(desc))
        return self

    def limit(self, n):
        self._rows = self._rows[:n]
        return self

    @property
    def not_(self):
        return self

    def is_(self, *_args, **_kwargs):
        return self

    def execute(self):
        return SimpleNamespace(data=self._rows)


class _FilteringSB:
    def __init__(self, tables):
        self._tables = tables

    def from_(self, name):
        return _FilteringQuery(self._tables.get(name, []))


def _ohlcv_rows(symbol: str, close: float, low: float, high: float, n: int = 25):
    from datetime import date, timedelta

    return [
        {
            "symbol": symbol,
            "date": (date(2026, 12, 8) - timedelta(days=i)).isoformat(),
            "high": high,
            "low": low,
            "close": close,
            "volume": 1_000_000,
        }
        for i in range(n)
    ]


class TestUnifiedStockLevels:
    def test_get_stock_and_get_stock_levels_return_identical_levels(self, monkeypatch):
        from api.agentic_chat import tools_execution as te

        symbol = "ZZTST"
        # close=15.00, all 20-day lows=9.00 (below close*0.65) so the raw S1 is
        # out of band. bb_low=14.00 is the valid fallback. Previously get_stock
        # sanitized twice (first without BB -> close*0.95=14.25, then kept it),
        # while get_stock_levels used bb_low=14.00 -> different S1 for same stock.
        rows = _ohlcv_rows(symbol, close=15.0, low=9.0, high=15.5)
        fake_sb = _FakeSB(
            {
                "stock_prices": rows,
                "stock_technical_indicators": [
                    {
                        "symbol": symbol,
                        "exchange": "EGX",
                        "date": "2026-12-08",
                        "close": 15.0,
                        "change_pct": 1.0,
                        "volume": 1_000_000,
                        "r_vol": 1.2,
                        "rsi_14": 55.0,
                        "bb_upper": 16.0,
                        "bb_lower": 14.0,
                        "atr_14": 0.5,
                        "ema_50": 14.5,
                        "ema_200": 14.0,
                        "vwap_20": 15.0,
                    }
                ],
                "stock_fundamentals": [],
                "stock_scans_summary": [],
                "scan_results": [],
                "stocks": [{"symbol": symbol, "name": "Test", "name_ar": "اختبار"}],
            }
        )
        monkeypatch.setattr(te, "_get_sb", lambda: fake_sb)
        monkeypatch.setattr(te, "_get_tool_cached", lambda _key: None)
        monkeypatch.setattr(te, "_set_tool_cached", lambda _key, _val: None)

        stock_res = te._sync_get_stock([symbol], market="EGX")
        assert stock_res["status"] == "success"
        stock = stock_res["stocks"][0]

        levels = te._sync_get_stock_levels_for_market(
            fake_sb, [symbol], "EGX", allow_recommendations=False
        )
        assert levels and levels[0].get("symbol") == symbol
        lvl = levels[0]

        # Identical snapshot must yield identical levels from both tools.
        for field in ("support_1", "support_2", "resistance_1", "resistance_2", "stop_loss"):
            assert stock[field] == lvl[field], f"{field} drift: {stock[field]} != {lvl[field]}"

        # Regression guard for the double-sanitize bug.
        assert stock["support_1"] == pytest.approx(14.0)
        assert stock["stop_loss"] == pytest.approx(round(14.0 * 0.98, 4))


class TestMarketSnapshotConsistency:
    def test_get_market_movers_and_breadth_only_use_snapshot_date(self, monkeypatch):
        from api.agentic_chat import tools_execution as te

        fake_sb = _FilteringSB(
            {
                "market_cache": [{"cache_key": "market_status_Egypt", "payload": {}}],
                "stock_prices": [
                    {"symbol": "EGX30", "exchange": "INDX", "date": "2026-12-08", "close": 51230.10},
                    {"symbol": "EGX30", "exchange": "INDX", "date": "2026-12-07", "close": 51327.55},
                ],
                "stock_technical_indicators": [
                    # Latest snapshot (must be the only source).
                    {"symbol": "SAIB", "exchange": "EGX", "date": "2026-12-08", "close": 3.03, "change_pct": 19.76},
                    {"symbol": "CCRS", "exchange": "EGX", "date": "2026-12-08", "close": 2.36, "change_pct": 7.27},
                    {"symbol": "DCRC", "exchange": "EGX", "date": "2026-12-08", "close": 10.0, "change_pct": -16.34},
                    {"symbol": "ALEX", "exchange": "EGX", "date": "2026-12-08", "close": 20.0, "change_pct": -6.40},
                    # Older snapshots that must never leak into a "today" reply.
                    {"symbol": "OLDUP", "exchange": "EGX", "date": "2026-10-12", "close": 5.0, "change_pct": 55.0},
                    {"symbol": "OLDDN", "exchange": "EGX", "date": "2026-10-12", "close": 5.0, "change_pct": -60.0},
                    {"symbol": "MKIT", "exchange": "EGX", "date": "2026-12-07", "close": 8.0, "change_pct": 7.89},
                ],
            }
        )
        monkeypatch.setattr(te, "_get_sb", lambda: fake_sb)
        monkeypatch.setattr(te, "_get_tool_cached", lambda _key: None)
        monkeypatch.setattr(te, "_set_tool_cached", lambda _key, _val: None)

        res = te._sync_get_market("EGX")

        assert res["date"] == "2026-12-08"
        assert res["breadth_date"] == "2026-12-08"
        gainer_syms = [r["symbol"] for r in res["top_gainers"]]
        loser_syms = [r["symbol"] for r in res["top_losers"]]
        assert "SAIB" in gainer_syms
        assert "OLDUP" not in gainer_syms
        assert "MKIT" not in gainer_syms
        assert "DCRC" in loser_syms
        assert "OLDDN" not in loser_syms
        # 2 up, 2 down on 2026-12-08 only (older rows excluded).
        assert res["breadth"] == {
            "advancing": 2,
            "declining": 2,
            "unchanged": 0,
            "total_stocks": 4,
        }

    def test_get_market_falls_back_to_cached_payload_when_no_ti_snapshot(self, monkeypatch):
        from api.agentic_chat import tools_execution as te

        cached_breadth = {"advancing": 10, "declining": 5, "unchanged": 1, "total_stocks": 16}
        fake_sb = _FilteringSB(
            {
                "market_cache": [{"cache_key": "market_status_Egypt", "payload": {"date": "2026-12-08", "breadth": cached_breadth, "top_gainers": [{"symbol": "CACHED", "change_pct": 4.0}]}}],
                "stock_prices": [{"symbol": "EGX30", "exchange": "INDX", "date": "2026-12-08", "close": 51230.10}],
                "stock_technical_indicators": [],
            }
        )
        monkeypatch.setattr(te, "_get_sb", lambda: fake_sb)
        monkeypatch.setattr(te, "_get_tool_cached", lambda _key: None)
        monkeypatch.setattr(te, "_set_tool_cached", lambda _key, _val: None)

        res = te._sync_get_market("EGX")

        assert res["breadth"] == cached_breadth
        assert [r["symbol"] for r in res["top_gainers"]] == ["CACHED"]
