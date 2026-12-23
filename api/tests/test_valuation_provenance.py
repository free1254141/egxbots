from types import SimpleNamespace

import pytest

from api.agentic_chat import tools_execution as te
from api.agentic_chat.valuation_provenance import valuation_snapshot

POUL = {
    "financialCurrency": "EGP", "peRatio": 1.65, "eps": 4.58,
    "dividendYield": 4.35, "dividendPerShare": 0.33, "roe": 19.0,
    "netIncome": 1000, "totalDebt": 100, "_source_updated_at": "2026-11-20",
}


def test_poul_snapshot_and_diagnosis():
    result = te._extract_rich_fundamentals(POUL, close_price=6.10, trade_currency="ج.م",
                                           symbol="POUL", quote_date="2026-12-20")
    snapshot = result["valuation_snapshot"]
    assert snapshot["status"] == "mismatch"
    assert snapshot["quote_date"] == "2026-12-20"
    assert snapshot["source_updated_at"] == "2026-11-20"
    assert snapshot["raw_values"]["eps"] == 4.58
    assert snapshot["implied_prices"]["pe_times_eps"] == pytest.approx(7.557)
    assert snapshot["implied_prices"]["dps_over_yield"] == pytest.approx(7.5862, abs=0.001)
    assert result["pe_ratio"] == 1.65 and result["net_income"] == 1000
    assert result["fundamental_diagnosis"]["valuation"] == "أساس التقييم غير متحقق"
    assert result["fundamental_diagnosis"]["profitability"]


def test_consistent_and_currency_mismatch():
    data = {"financialCurrency": "EGP", "peRatio": 2, "eps": 3.05}
    assert valuation_snapshot(data, data, 6.1, "EGP")["status"] == "consistent"
    mismatch = valuation_snapshot(data, data, 6.1, "USD")
    assert mismatch["status"] == "currency_mismatch" and mismatch["implied_prices"] == {}


@pytest.mark.parametrize("value", [None, float("nan"), float("inf"), 0, -1])
def test_invalid_price_pairs(value):
    data = {"financialCurrency": "EGP", "peRatio": value, "eps": 4.58}
    assert valuation_snapshot(data, data, 6.1, "EGP")["status"] == "unverified"


def test_empty_financials_and_existing_normalization():
    assert te._extract_rich_fundamentals({}) == {}
    data = {"financialCurrency": "EGP", "peRatio": 2, "eps": 3.05,
            "fundamentals_split_adjusted": True}
    snapshot = valuation_snapshot(data, data, 6.1, "EGP", adjusted=False)
    assert snapshot["normalized_values"]["eps"] == 3.05
    assert snapshot["status"] == "consistent"


def test_ema_denominators():
    m = te._compute_stock_context_metrics(6.1, 7.918871, 8.793643, None, None, None, None)
    assert m["dist_to_ema50_pct"] == 29.82
    assert m["dist_to_ema200_pct"] == 44.16
    assert m["price_vs_ema50_pct"] == -22.97
    assert m["price_vs_ema200_pct"] == -30.63
    assert "ema_distance_basis_ar" in m


class Query:
    def __init__(self, db, table):
        self.db, self.table, self.symbol = db, table, None
    def select(self, projection):
        if self.table == "stock_fundamentals":
            self.db.projections.append(projection)
            if set(projection.split(",")) - {"symbol", "exchange", "name", "country", "data", "updated_at", "fund_score", "name_ar"}:
                raise ValueError("unknown stock_fundamentals column")
        return self
    def eq(self, key, value): return self
    def in_(self, key, value):
        if key == "symbol": self.symbol = value[0]
        return self
    def order(self, *args, **kwargs): return self
    def limit(self, *args): return self
    def execute(self):
        rows = []
        if self.symbol == "POUL":
            if self.table == "stock_fundamentals":
                rows = [{"symbol": "POUL", "data": POUL, "fund_score": 75, "updated_at": "2026-11-20"}]
            elif self.table == "stock_prices":
                rows = [{"symbol": "POUL", "date": "2026-12-20", "close": 6.1}]
            elif self.table == "stocks":
                rows = [{"symbol": "POUL", "name": "Poultry", "name_ar": "الدواجن"}]
        return SimpleNamespace(data=rows)


class Database:
    def __init__(self): self.projections = []
    def from_(self, table): return Query(self, table)


@pytest.mark.parametrize("symbol", ["POUL", "UNKNOWN_TEST_SYMBOL"])
def test_stock_query_schema_and_unlisted(monkeypatch, symbol):
    db = Database()
    monkeypatch.setattr(te, "_group_symbols_by_exchange", lambda symbols, market=None: {"EGX": symbols})
    monkeypatch.setattr(te, "_get_sb", lambda: db)
    monkeypatch.setattr(te, "get_exchange_session_state", lambda _: {"is_live_session": False, "today_str": "2026-12-21"})
    monkeypatch.setattr(te, "_get_tool_cached", lambda _: None)
    monkeypatch.setattr(te, "_set_tool_cached", lambda *args: None)
    monkeypatch.setattr(te, "_search_catalog_candidates", lambda *args, **kwargs: [])
    monkeypatch.setattr(te, "_lookup_upcoming_dividend", lambda *args: None)
    result = te._sync_get_stock([symbol], market="EGX")["stocks"][0]
    assert db.projections == ["symbol,data,fund_score,updated_at"]
    if symbol == "POUL":
        assert result["valuation_snapshot"]["source_updated_at"] == "2026-11-20"
        assert result["valuation_snapshot"]["status"] == "mismatch"
        assert result["pe_ratio"] == 1.65
    else:
        assert "unlisted_note_ar" in result and "valuation_snapshot" not in result


def test_existing_currency_and_split_normalization_are_preserved():
    usd_source = {"financialCurrency": "EGP", "eps": 50, "peRatio": 1}
    normalized, adjusted = te._normalize_split_adjusted_fundamentals(usd_source, 1, symbol="SAIB")
    result = te._extract_rich_fundamentals(usd_source, close_price=1, trade_currency="$", symbol="SAIB")
    assert adjusted and normalized["eps"] == pytest.approx(1)
    assert result["eps"] == normalized["eps"]
    assert result["valuation_snapshot"]["raw_values"]["eps"] == 50
    assert result["valuation_snapshot"]["normalized_values"]["eps"] == normalized["eps"]
    split_source = {"financialCurrency": "EGP", "eps": 10, "peRatio": 2}
    normalized, adjusted = te._normalize_split_adjusted_fundamentals(split_source, 2, symbol="POUL")
    result = te._extract_rich_fundamentals(split_source, close_price=2, trade_currency="EGP", symbol="POUL")
    assert adjusted and normalized["eps"] == pytest.approx(1)
    assert result["eps"] == normalized["eps"]
    assert result["valuation_snapshot"]["normalization_applied"]


@pytest.mark.parametrize("key", ["vip_stock_POUL", "vip_compare_POUL_COMI", "vip_fair_value_POUL"])
def test_versioned_cache_read_write_excludes_v4_v5(monkeypatch, key):
    from api.agentic_chat import analysis_cache as cache
    cache.clear_analysis_cache()
    monkeypatch.setattr(cache, "is_egx_live_session", lambda: False)
    monkeypatch.setattr(cache, "is_market_live_session", lambda *_a, **_kw: False)
    monkeypatch.setattr(cache, "is_test_environment", lambda: True)
    monkeypatch.setattr(cache, "get_minimum_required_length", lambda _: 1)
    monkeypatch.setattr(cache, "personalize_cached_analysis", lambda reply, *args, **kwargs: reply)
    scoped = cache.resolve_scoped_cache_key(key, is_b2b=False, allow_recommendations=True, market="EGX")
    old_key = "session_quote_valuation_v4__" + scoped
    cache._memory_cache[old_key] = {"reply": "Old POUL analysis", "computed_at": __import__("time").time()}
    cache._memory_cache["session_quote_valuation_v5__" + scoped] = {"reply": "Old POUL analysis V5", "computed_at": __import__("time").time()}
    assert cache.get_vip_analysis_cache(key, market="EGX") is None
    cache.set_vip_analysis_cache(key, "New POUL analysis", market="EGX")
    new_key = cache._versioned_analysis_storage_key(key, is_b2b=False, allow_recommendations=True, market="EGX")
    expected_scope = ("news_date_grounding_v1__" + scoped
                      if key.startswith(("vip_stock_", "vip_compare_")) else scoped)
    assert new_key == "session_quote_valuation_v6__" + expected_scope
    assert cache.get_vip_analysis_cache(key, market="EGX")["reply"] == "New POUL analysis"
    assert cache._memory_cache[old_key]["reply"] == "Old POUL analysis"
    cache.clear_analysis_cache()


def test_verified_disclosure_validates_source_before_proxy():
    row_id = "c095eef0-57c9-4ded-82af-539b32e63348"
    official = "https://www.egx.com.eg/downloads/Bulletins/347693_1.pdf"
    row = {"id": row_id, "metadata": {"grounded_disclosure": {
        "status": "verified", "source_url": official, "facts": {"symbol": {"page": 1, "quote": "POUL"}},
    }}}
    filing = te._grounded_disclosure_for_chat(row)
    assert filing["source_url"] == f"https://egxbots.com/api/disclosures/pdf/{row_id}"
    assert filing["official_source_url"] == official
    row["id"] = "not-a-uuid"
    assert te._grounded_disclosure_for_chat(row)["source_url"] == official
    row["id"] = row_id
    row["metadata"]["grounded_disclosure"]["source_url"] = "https://example.invalid/fake.pdf"
    assert te._grounded_disclosure_for_chat(row) is None


def test_strategy_context_is_opt_in_and_scoped_per_symbol():
    class StrategyQuery:
        def __init__(self, table): self.table = table
        def select(self, *_): return self
        def eq(self, *_): return self
        def limit(self, *_): return self
        def execute(self):
            items = [{"symbol": "POUL", "delivered": True, "status": "active"},
                     {"symbol": "COMI", "delivered": False, "status": "active"}]
            return SimpleNamespace(data=[{"items": items if self.table == "bot_states" else []}])
    db = SimpleNamespace(from_=lambda table: StrategyQuery(table))
    token = te.set_allow_recommendations_context(False)
    try:
        assert te._egx_strategy_context(db, ["POUL"]) == {}
    finally:
        te.reset_allow_recommendations_context(token)
    token = te.set_allow_recommendations_context(True)
    try:
        context = te._egx_strategy_context(db, ["POUL", "COMI"])
        assert [row["symbol"] for row in te._signals_for_stock(context, "POUL")["strategy_signals"]] == ["POUL"]
        assert te._signals_for_stock(context, "COMI")["strategy_signals"] == []
    finally:
        te.reset_allow_recommendations_context(token)


def test_latest_planner_and_portfolio_guidance_retained():
    from api.agentic_chat import prompts
    assert "optimize_portfolio" in prompts.AGENTIC_SYSTEM_PROMPT
    assert "get_stock_levels" in prompts.AGENTIC_SYSTEM_PROMPT
    assert "valuation_snapshot" in prompts.AGENTIC_SYSTEM_PROMPT


def test_news_query_uses_real_disclosure_id_for_proxy(monkeypatch):
    row_id = "c095eef0-57c9-4ded-82af-539b32e63348"
    official = "https://www.egx.com.eg/downloads/Bulletins/347693_1.pdf"
    projections = []

    class NewsQuery:
        def __init__(self, table): self.table = table
        def select(self, columns):
            if self.table == "egx_disclosures": projections.append(columns)
            return self
        def order(self, *args, **kwargs): return self
        def limit(self, *args): return self
        def in_(self, *args): return self
        def eq(self, *args): return self
        def execute(self):
            data = [{"id": row_id, "symbol": "POUL", "source_url": official,
                     "metadata": {"grounded_disclosure": {
                         "status": "verified", "source_url": official, "facts": {}}}}]
            return SimpleNamespace(data=data if self.table == "egx_disclosures" else [])

    monkeypatch.setenv("EGX_GROUNDED_DISCLOSURES_CHAT", "verified")
    monkeypatch.setattr(te, "_get_sb", lambda: SimpleNamespace(from_=NewsQuery))
    result = te._sync_get_news(["POUL"], market="EGX")
    assert projections and "id" in projections[0].split(",")
    assert result["news"][0]["source_url"] == f"https://egxbots.com/api/disclosures/pdf/{row_id}"
    assert result["news"][0]["official_source_url"] == official
