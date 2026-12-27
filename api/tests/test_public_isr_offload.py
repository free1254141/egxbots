from __future__ import annotations

import os
from types import SimpleNamespace
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import cache_invalidation as ci
from api import daily_bot_run
from api.routers import offload_public


class _FakeQuery:
    def __init__(self, table_name: str, rows_by_table: dict, recorded_selects: list):
        self._table = table_name
        self._rows_by_table = rows_by_table
        self._recorded_selects = recorded_selects
        self._limit = None
        self._want_count = False

    def select(self, cols: str, count: str | None = None):
        self._recorded_selects.append((self._table, cols))
        self._want_count = count == "exact"
        return self

    def order(self, *args, **kwargs):
        return self

    def in_(self, *args, **kwargs):
        return self

    def eq(self, *args, **kwargs):
        return self

    def limit(self, n: int):
        self._limit = n
        return self

    def execute(self):
        rows = list(self._rows_by_table.get(self._table, []))
        total = len(rows)
        if self._limit is not None:
            rows = rows[: self._limit]
        return SimpleNamespace(data=rows, count=total if self._want_count else None)


class _FakeSupabase:
    def __init__(self, rows_by_table: dict):
        self.rows_by_table = rows_by_table
        self.recorded_selects = []

    def table(self, name: str):
        return _FakeQuery(name, self.rows_by_table, self.recorded_selects)


def _make_client() -> TestClient:
    app = FastAPI()
    app.include_router(offload_public.router)
    return TestClient(app)


def test_disclosures_page_data_excludes_raw_content_and_caches():
    offload_public._DISCLOSURES_PAGE_CACHE.clear()
    fake_sb = _FakeSupabase(
        {
            "egx_disclosures": [
                {
                    "id": "d1",
                    "symbol": "COMI",
                    "company_name": "CIB",
                    "disclosure_type": "insiders",
                    "disclosure_date": "2026-11-22",
                    "title": "Insider buy",
                    "ai_summary": "Bought shares",
                    "sentiment": "bullish",
                    "action_type": "buy",
                    "shares_count": 1000,
                    "stake_before": None,
                    "stake_after": 5.2,
                    "party_name": "Board",
                    "party_role": "Director",
                    "source_url": "https://example.com/d1.pdf",
                    "metadata": {},
                }
            ],
            "stock_technical_indicators": [{"symbol": "comi", "close": 100.0, "change_pct": 1.5}],
            "stock_fundamentals": [{"symbol": "COMI", "data": {"marketCap": 1000000}}],
        }
    )
    client = _make_client()

    with mock.patch("api.routers.offload_public.get_primary_supabase", return_value=fake_sb):
        r1 = client.get("/api/public/disclosures-page-data")
        r2 = client.get("/api/public/disclosures-page-data")

    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r1.headers.get("vercel-cache-tag") == "daily-disclosures"
    body = r1.json()
    assert body["stats"] == {"total": 1, "buys": 1, "sells": 0, "shareholding": 1}
    assert body["priceMap"]["COMI"] == {
        "r_vol": None,
        "close": 100.0,
        "change_pct": 1.5,
        "market_cap": 1000000,
        "total_shares": 10000,
    }
    # Verify raw_content is never selected and cache served second call
    for table, cols in fake_sb.recorded_selects:
        if table == "egx_disclosures":
            assert "raw_content" not in cols
    assert len(fake_sb.recorded_selects) == 4

    cleared = ci.invalidate_local_hf_caches(["daily-disclosures"])
    assert "disclosures_page" in cleared


def test_gcc_metals_directory_merges_indicators_and_caches():
    offload_public._GCC_METALS_DIR_CACHE.clear()
    fake_sb = _FakeSupabase(
        {
            "stocks": [
                {
                    "symbol": "EMAAR",
                    "exchange": "DFM",
                    "name": "Emaar Properties",
                    "name_ar": "إعمار العقارية",
                    "sector": "Real Estate",
                    "currency": "AED",
                    "updated_at": "2026-11-22T00:00:00Z",
                }
            ],
            "stock_technical_indicators": [
                {
                    "symbol": "EMAAR",
                    "exchange": "DFM",
                    "close": 9.5,
                    "change_pct": 2.1,
                    "rsi_14": 58.4,
                    "date": "2026-11-22T00:00:00Z",
                }
            ],
        }
    )
    client = _make_client()

    with mock.patch("api.routers.offload_public.get_market_supabase", return_value=fake_sb):
        r1 = client.get("/api/public/gcc-metals-directory")
        r2 = client.get("/api/public/gcc-metals-directory")

    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r1.headers.get("vercel-cache-tag") == "daily-symbols"
    stocks = r1.json()["stocks"]
    assert len(stocks) == 1
    assert stocks[0]["symbol"] == "EMAAR"
    assert stocks[0]["close"] == 9.5
    assert stocks[0]["rsi14"] == 58.4
    assert stocks[0]["priceDate"] == "2026-11-22"
    assert len(fake_sb.recorded_selects) == 2

    cleared = ci.invalidate_local_hf_caches(["daily-symbols"])
    assert "gcc_metals_dir" in cleared


def test_gcc_directory_keeps_latest_indicator_and_cross_listed_exchange():
    fake_sb = _FakeSupabase({
        "stocks": [
            {"symbol": "ADIB", "exchange": "ADX", "currency": "AED"},
            {"symbol": "ADIB", "exchange": "QSE", "currency": "QAR"},
        ],
        "stock_technical_indicators": [
            {"symbol": "ADIB", "exchange": "ADX", "close": 15, "date": "2026-12-16"},
            {"symbol": "ADIB", "exchange": "ADX", "close": 10, "date": "2026-11-16"},
            {"symbol": "ADIB", "exchange": "QSE", "close": 7, "date": "2026-12-15"},
        ],
    })
    with mock.patch("api.routers.offload_public.get_market_supabase", return_value=fake_sb):
        rows = offload_public._load_gcc_metals_directory_with_prices()
    by_exchange = {row["exchange"]: row for row in rows}
    assert len(rows) == 2
    assert by_exchange["ADX"]["close"] == 15
    assert by_exchange["ADX"]["priceDate"] == "2026-12-16"
    assert by_exchange["QSE"]["close"] == 7
    assert len(fake_sb.recorded_selects) == 2


def test_default_cooldown_is_900_and_recommendation_reval_uses_cache_invalidation():
    ci.reset_revalidation_cooldown()
    with mock.patch.dict(os.environ, {"REVALIDATE_COOLDOWN_SECONDS": ""}, clear=False):
        assert ci._cooldown_seconds() == 900.0

    with mock.patch("api.cache_invalidation.invalidate_cache_tags", return_value={"invalidated": ["daily-recommendations"], "status": 200}) as inv:
        ok = daily_bot_run._revalidate_recommendation_cache()
    assert ok is True
    inv.assert_called_once_with([ci.TAG_RECOMMENDATIONS], timeout=45.0)


def _grounded_disclosure_fixture(state="requested", *, action="buy", source=None):
    official = "https://apigateway.adx.ae/adx/cdn/1.0/content/download/6334704"
    return {
        "id": "grounded-swdy",
        "symbol": "SWDY",
        "title": "إفصاح السويدي إليكتريك",
        "disclosure_date": "2026-12-16",
        "disclosure_type": "insider_trading",
        "action_type": action,
        "sentiment": "bullish",
        "shares_count": 53_483_893,
        "source_url": "https://news.example/story",
        "raw_content": "stale raw material",
        "metadata": {
            "key_takeaway": "stale legacy takeaway",
            "execution_price": 107.71,
            "grounded_disclosure": {
                "status": "verified",
                "transaction_status": state,
                "source_url": source or official,
                "unit": "shares",
                "facts": {"quantity": {"page": 1, "quote": "53,483,893 shares"}},
            },
        },
    }


def test_public_disclosure_stats_count_only_executed_grounded_trades():
    original = _grounded_disclosure_fixture()
    sell = {**_grounded_disclosure_fixture("executed", action="sell"), "id": "sell"}
    spoofed = {**_grounded_disclosure_fixture("executed", source="https://untrusted.example/filing.pdf"), "id": "spoofed"}
    legacy = {"id": "legacy", "symbol": "COMI", "action_type": "buy", "metadata": {}}
    fake = _FakeSupabase({"egx_disclosures": [original, sell, spoofed, legacy]})
    offload_public._DISCLOSURES_PAGE_CACHE.clear()
    try:
        with mock.patch.object(offload_public, "get_primary_supabase", return_value=fake):
            response = _make_client().get("/api/public/disclosures-page-data")
        assert response.status_code == 200
        payload = response.json()
        assert payload["stats"] == {"total": 4, "buys": 1, "sells": 1, "shareholding": 0}
        rows = {row["id"]: row for row in payload["items"]}
        assert rows["grounded-swdy"]["shares_count"] is None
        assert rows["grounded-swdy"]["sentiment"] == "neutral"
        assert rows["sell"]["shares_count"] == 53_483_893
        assert "apigateway.adx.ae" in rows["sell"]["source_url"]
        assert "key_takeaway" not in rows["sell"]["metadata"]
        assert rows["spoofed"]["source_url"] is None
        assert rows["spoofed"]["metadata"]["grounded_disclosure"]["status"] == "needs_review"
        assert original["metadata"]["key_takeaway"] == "stale legacy takeaway"
    finally:
        offload_public._DISCLOSURES_PAGE_CACHE.clear()


def test_disclosure_svg_does_not_present_a_pending_buy_as_executed_or_bullish():
    pending = _grounded_disclosure_fixture()
    offload_public._SVG_CACHE.clear()
    try:
        with mock.patch.object(offload_public, "get_primary_supabase", return_value=_FakeSupabase({"egx_disclosures": [pending]})):
            response = _make_client().get("/api/disclosures/image/grounded-swdy")
        assert response.status_code == 200
        assert "شراء • طلب" in response.text
        assert "لا توجد كمية منفّذة مؤكدة" in response.text
        assert "إشارة إيجابية" not in response.text
        assert "stale legacy takeaway" not in response.text and "stale raw material" not in response.text
        assert 'href="https://apigateway.adx.ae/adx/cdn/1.0/content/download/6334704"' in response.text
    finally:
        offload_public._SVG_CACHE.clear()


def test_disclosure_svg_shows_verified_executed_quantity_and_unit_without_buy_signal():
    executed = _grounded_disclosure_fixture("executed", action="sell")
    executed["shares_count"] = None
    grounded = executed["metadata"]["grounded_disclosure"]
    grounded.update(quantity=5_760_000_000, unit="egp")
    offload_public._SVG_CACHE.clear()
    try:
        with mock.patch.object(offload_public, "get_primary_supabase", return_value=_FakeSupabase({"egx_disclosures": [executed]})):
            response = _make_client().get("/api/disclosures/image/grounded-executed-swdy")
        assert response.status_code == 200
        assert "بيع منفّذ • للسياق" in response.text
        assert "5,760,000,000 ج.م" in response.text
        assert "إشارة إيجابية" not in response.text
    finally:
        offload_public._SVG_CACHE.clear()
