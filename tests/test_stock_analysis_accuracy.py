from types import SimpleNamespace

import pytest

from api.agentic_chat import tools_execution as te
from api.agentic_chat.output_guard import verify_and_guard_reply


class Query:
    def __init__(self, rows):
        self.rows = list(rows)

    def select(self, *_):
        return self

    def eq(self, field, value):
        self.rows = [r for r in self.rows if r.get(field) == value]
        return self

    def in_(self, field, values):
        self.rows = [r for r in self.rows if r.get(field) in values]
        return self

    def gte(self, field, value):
        self.rows = [r for r in self.rows if r.get(field, "") >= value]
        return self

    def lte(self, field, value):
        self.rows = [r for r in self.rows if r.get(field, "") <= value]
        return self

    def order(self, field, desc=False):
        self.rows.sort(key=lambda r: r.get(field, ""), reverse=desc)
        return self

    def limit(self, n):
        self.rows = self.rows[:n]
        return self

    def execute(self):
        return SimpleNamespace(data=self.rows)


def bar(day, close, high, low):
    return dict(symbol="ABUK", exchange="EGX", date=day, close=close, high=high, low=low, volume=1000)


def install_db(monkeypatch, prices, indicators=()):
    tables = {"stock_prices": prices, "stock_technical_indicators": indicators}
    db = SimpleNamespace(from_=lambda name: Query(tables.get(name, [])))
    monkeypatch.setattr(te, "get_exchange_session_state", lambda *_: {"is_live_session": False, "today_str": "2026-12-17"})
    monkeypatch.setattr(te, "_get_sb", lambda: db)
    monkeypatch.setattr(te, "_get_tool_cached", lambda *_: None)
    monkeypatch.setattr(te, "_set_tool_cached", lambda *_: None)
    monkeypatch.setattr(te, "_lookup_upcoming_dividend", lambda *_: None)
    monkeypatch.setattr(te, "_resolve_cached_sector_multiples", lambda *_: (None, None))


@pytest.mark.parametrize("with_indicators", [True, False])
def test_stock_levels_and_valuation_use_same_session(monkeypatch, with_indicators):
    older = dict(symbol="ABUK", exchange="EGX", date="2026-12-16",
                 close=68.01, change_pct=-3.21, rsi_14=85)
    install_db(monkeypatch, [
        bar("2026-12-17", 68.90, 69.93, 67.87),
        bar("2026-12-16", 68.01, 69.03, 66.99),
    ], [older] if with_indicators else [])
    stock = te._sync_get_stock(["ABUK"])["stocks"][0]
    level = te._sync_get_stock_levels(["ABUK"])["levels"][0]
    assert stock["close"] == level["close"] == 68.90
    assert stock["date"] == level["date"] == "2026-12-17"
    assert stock["change_pct"] == 1.31
    assert stock["rsi_14"] is None
    assert stock["support_1"] == level["support_1"]
    assert stock["resistance_1"] == level["resistance_1"]
    valued = te._sync_get_fair_value(["ABUK"], mode="specific_stocks")["fair_value_stocks"][0]
    assert valued["current_price"] == stock["close"]
    assert valued["date"] == stock["date"]


@pytest.mark.parametrize("closes,dates,status", [
    ([68.90, 17.90], ["2026-12-17", "2026-12-17"], "success"),
    ([68.90, 17.90], ["2026-12-17", "2026-12-16"], "partial"),
    ([68.90, 17.90], ["2026-12-17", None], "partial"),
    ([68.90, None], ["2026-12-17", None], "partial"),
    ([None, None], [None, None], "no_data"),
])
def test_comparison_truthfully_handles_market_coverage(monkeypatch, closes, dates, status):
    monkeypatch.setattr(te, "get_exchange_session_state", lambda *_: {"is_live_session": False, "today_str": "2026-12-17"})
    stocks = [dict(symbol=symbol, exchange="EGX", market="EGX", currency="EGP", close=close, date=day)
              for symbol, close, day in zip(("ABUK", "FWRY"), closes, dates)]
    monkeypatch.setattr(te, "_sync_get_stock", lambda *_: {"stocks": stocks})
    monkeypatch.setattr(te, "_sync_get_fair_value", lambda **_: {"fair_value_stocks": [
        {"symbol": "ABUK", "market": "EGX", "fair_value": 75, "current_price": 68.90,
         "date": "2026-12-17", "upside_pct": 8.85}
    ]})
    result = te._sync_get_comparison(["ABUK", "FWRY"])
    assert result["status"] == status
    assert result["comparison_ready"] is (status == "success")
    assert "fair_value" not in stocks[0]
    if status == "success":
        assert result["stocks"][0]["upside_pct"] == 8.85
    else:
        assert result["price_as_of"] is None
        assert result["warnings"]
        draft = "أبو قير وفوري من نفس الجلسة والأسعار مكتملة"
        guarded = verify_and_guard_reply(draft, [result])
        assert draft not in guarded["reply"]
        assert guarded["block_cache"]
        assert "المقارنة المباشرة غير مكتملة" in guarded["reply"]


def test_price_history_ignores_invalid_bars_and_measures_ordered_drawdown(monkeypatch):
    install_db(monkeypatch, [
        bar("2026-12-01", 102, 105, 100), bar("2026-12-02", 150, 150, 140),
        bar("2026-12-03", 135, 139, 132), bar("2026-12-04", 1, float("inf"), 0),
        bar("2026-12-05", 1, 5, 6),
    ])
    result = te._sync_get_price_history({
        "symbols": ["ABUK", "FWRY"], "start_date": "2026-12-01", "end_date": "2026-12-05",
    })
    assert result["status"] == "partial"
    abuk, fwry = result["history"]
    assert abuk["sessions"] == 3
    assert abuk["high_low_range_pct"] == 33.33
    assert abuk["max_close_drawdown_pct"] == 10.00
    assert fwry["status"] == "missing"


def test_stock_quote_does_not_report_split_as_daily_loss():
    rows = [bar("2026-12-17", 10, 11, 9), bar("2026-12-16", 100, 102, 95)]
    assert te._stock_session_quote({}, rows) == (10.0, None, "2026-12-17")



def test_open_session_uses_provider_once_for_stock_levels_valuation_and_comparison(monkeypatch):
    older = dict(symbol="ABUK", exchange="EGX", date="2026-12-16",
                 close=68.01, change_pct=-3.21, rsi_14=58)
    fwry = dict(symbol="FWRY", exchange="EGX", date="2026-12-16", close=16.50)
    install_db(monkeypatch, [
        bar("2026-12-16", 68.01, 69.03, 66.99),
        dict(bar("2026-12-16", 16.50, 17, 16), symbol="FWRY"),
    ], [older, fwry])
    session = {"is_live_session": True, "today_str": "2026-12-17"}
    monkeypatch.setattr(te, "get_exchange_session_state", lambda *_: session)
    monkeypatch.setattr(te, "_EGX_QUOTE_CACHE", {})
    calls = []

    def provider(symbols):
        calls.append(symbols)
        return {sym: {"close": 71.0 if sym == "ABUK" else 18,
                      "change_pct": 4.4, "quote_fetched_at": "2026-12-17T11:30:00+02:00"}
                for sym in symbols}

    monkeypatch.setattr(te, "_fetch_egx_provider_quotes", provider)
    result = te._sync_get_stock(["ABUK", "FWRY"])
    stock = next(row for row in result["stocks"] if row["symbol"] == "ABUK")
    level = te._sync_get_stock_levels(["ABUK"])["levels"][0]
    valued = te._sync_get_fair_value(["ABUK"], mode="specific_stocks")["fair_value_stocks"][0]
    comp = te._sync_get_comparison(["ABUK", "FWRY"])
    assert stock["close"] == level["close"] == valued["current_price"] == 71
    assert stock["date"] is None and stock["quote_time"] is None
    assert stock["technical_date"] == level["levels_date"] == "2026-12-16"
    assert stock["quote_fetched_at"] == level["quote_fetched_at"] == valued["quote_fetched_at"]
    assert stock["quote_source"] == "tradingview" and stock["final_close_confirmed"] is False
    assert comp["comparison_ready"] and comp["price_as_of"] == "2026-12-17"
    assert calls == [["ABUK", "FWRY"]]
    session["is_live_session"] = False
    stock_after_close = te._sync_get_stock(["ABUK"])["stocks"][0]
    assert stock_after_close["close"] == 68.01 and stock_after_close["date"] == "2026-12-16"
    assert calls == [["ABUK", "FWRY"]]


def test_open_session_no_provider_cannot_present_saved_quote_as_live(monkeypatch):
    install_db(monkeypatch, [bar("2026-12-16", 68, 69, 67),
                           dict(bar("2026-12-16", 17, 18, 16), symbol="FWRY")])
    monkeypatch.setattr(te, "get_exchange_session_state",
                        lambda *_: {"is_live_session": True, "today_str": "2026-12-17"})
    monkeypatch.setattr(te, "_EGX_QUOTE_CACHE", {})
    monkeypatch.setattr(te, "_fetch_egx_provider_quotes", lambda *_: {})
    comp = te._sync_get_comparison(["ABUK", "FWRY"])
    assert comp["status"] == "partial" and comp["comparison_ready"] is False
    assert all(row["date"] == "2026-12-16" and row["live_quote_available"] is False for row in comp["stocks"])
    assert all("ليس سعراً لحظياً" in row["price_note_ar"] for row in comp["stocks"])


def test_stock_answer_cache_is_bypassed_only_during_egx_session(monkeypatch):
    from api.agentic_chat import analysis_cache as cache
    monkeypatch.setattr(cache, "is_egx_live_session", lambda: True)
    assert cache._bypass_stock_answer_cache("vip_stock_ABUK", "EGX")
    assert cache._bypass_stock_answer_cache("vip_compare_ABUK_FWRY", "EGX")
    assert not cache._bypass_stock_answer_cache("vip_stock_2222", "TADAWUL")
    assert not cache._bypass_stock_answer_cache("vip_market", "EGX")

def test_stock_table_date_uses_session_or_explicit_unknown_not_answer_day():
    from api.agentic_chat.pipeline import _stock_quote_display

    base = {"symbol": "ABUK", "close": 68.90, "date": "2026-12-17", "quote_source": "supabase_saved"}
    saved = _stock_quote_display(base)
    assert saved["session_date"] == "2026-12-17" and saved["price_type"] == "saved_snapshot"
    assert saved["close"] == 68.90
    live = _stock_quote_display({**base, "quote_source": "tradingview", "price_type": "provider_snapshot",
                                "live_quote_available": True, "quote_fetched_at": "2026-12-19T11:00:00+02:00"})
    assert live["session_date"] is None and live["price_type"] == "provider_snapshot"
    assert live["observed_at"] == "2026-12-19T11:00:00+02:00"
    assert _stock_quote_display({**base, "date": "2026-02-30"})["session_date"] is None
    assert _stock_quote_display({**base, "close": None})["price_type"] == "unknown"
