from unittest.mock import MagicMock

from api.agentic_chat import tools_execution as tools
from api.agentic_chat.analysis_cache import resolve_tool_call_to_cache_key


def test_grounded_disclosure_chat_returns_primary_source_and_drops_press(monkeypatch):
    monkeypatch.setenv("EGX_GROUNDED_DISCLOSURES_CHAT", "verified")
    monkeypatch.setattr(tools, "_resolve_effective_market", lambda **_: "EGX")
    monkeypatch.setattr(tools, "_resolve_symbol_and_market", lambda _: ("SWDY", "EGX"))
    db = MagicMock()
    monkeypatch.setattr(tools, "_get_sb", lambda: db)
    query = db.from_.return_value.select.return_value.order.return_value.limit.return_value
    by_symbol = query.eq.return_value
    official = "https://apigateway.adx.ae/adx/cdn/1.0/content/download/6334704"
    by_symbol.eq.return_value.execute.return_value.data = [
        {"symbol": "SWDY", "source_url": "https://news.google.com/example",
         "metadata": {"grounded_disclosure": {"status": "verified", "source_url": official,
             "transaction_status": "executed", "quantity": 53483893, "unit": "shares",
             "facts": {"quantity": {"page": 1, "quote": "sale of 53,483,893 shares", "value": 53483893}}}}},
        {"symbol": "SWDY", "source_url": "https://example.test/news", "metadata": {}},
    ]
    result = tools._sync_get_disclosures("SWDY", "all")
    by_symbol.eq.assert_called_once_with("metadata->grounded_disclosure->>status", "verified")
    assert result["count"] == 1
    row = result["disclosures"][0]
    assert row["source_url"] == official and row["quantity"] == 53483893
    assert row["evidence"]["quantity"]["page"] == 1
    assert row["transaction_status"] == "executed" and "metadata" not in row
    assert resolve_tool_call_to_cache_key("get_disclosures", {"symbol": "SWDY"}) is None



def _filing(title, url=None, state="verified", with_provenance=True):
    metadata = {"grounded_disclosure": {
        "status": state,
        "transaction_status": "requested",
        "transaction_date": "2026-12-17",
        "quantity": 42,
        "unit": "shares",
    }} if with_provenance else {}
    if url:
        metadata["grounded_disclosure"]["source_url"] = url
    return {
        "title": title, "symbol": "SWDY", "disclosure_date": "2026-12-18",
        "ai_summary": "A request for 42 shares", "sentiment": "positive",
        "source_url": "https://www.egx.com.eg/downloads/history.pdf",
        "metadata": metadata,
    }


def _mock_news_db(monkeypatch, filings, press=None):
    db = MagicMock()
    disclosures = MagicMock()
    sentiment = MagicMock()
    db.from_.side_effect = {"egx_disclosures": disclosures, "stock_news_sentiment": sentiment}.__getitem__
    monkeypatch.setattr(tools, "_get_sb", lambda: db)
    monkeypatch.setattr(tools, "_resolve_effective_market", lambda **_: "EGX")
    monkeypatch.setattr(tools, "_split_symbols_by_market", lambda _: (["SWDY"], []))
    limited = disclosures.select.return_value.order.return_value.limit.return_value
    by_symbol = limited.in_.return_value
    by_symbol.eq.return_value.execute.return_value.data = filings
    by_symbol.execute.return_value.data = filings
    sentiment.select.return_value.eq.return_value.order.return_value.limit.return_value.in_.return_value.execute.return_value.data = press or []
    return db, by_symbol


def test_verified_news_only_merges_official_provenance(monkeypatch):
    monkeypatch.setenv("EGX_GROUNDED_DISCLOSURES_CHAT", "verified")
    official = "https://beta.egx.com.eg/api/news-attachments/299650.pdf"
    db, q = _mock_news_db(monkeypatch, [
        _filing("allowed filing", official),
        _filing("legacy headline", with_provenance=False),
        _filing("unapproved source", "https://press.example/filing.pdf"),
        _filing("missing verified URL"),  # The historical column cannot promote it.
        _filing("pending source", official, "needs_review"),
    ])
    result = tools._sync_get_news(["SWDY"])
    q.eq.assert_called_once_with("metadata->grounded_disclosure->>status", "verified")
    assert result["count"] == 1 and result["verified_disclosures_only"] is True
    [filing] = result["news"]
    assert (filing["title"], filing["source_url"], filing["source_kind"]) == ("allowed filing", official, "verified_disclosure")
    assert (filing["date"], filing["transaction_date"], filing["transaction_status"]) == ("2026-12-18", "2026-12-17", "requested")
    assert not {"metadata", "sentiment", "reality_check"} & filing.keys()
    db.from_.assert_called_once_with("egx_disclosures")


def test_verified_news_labels_press_as_non_filing_when_no_disclosure_passes(monkeypatch):
    monkeypatch.setenv("EGX_GROUNDED_DISCLOSURES_CHAT", "verified")
    _mock_news_db(monkeypatch, [_filing("unverified legacy", with_provenance=False)],
                  [{"symbol": "SWDY", "headlines": ["Press coverage"], "date": "2026-12-18"}])
    result = tools._sync_get_news(["SWDY"])
    assert result["count"] == 1
    assert result["news"][0]["source_kind"] == "press_news_undated"
    assert result["news"][0]["title"] == "Press coverage"


def test_verified_answer_cache_cannot_serve_old_compound_egx_reply(monkeypatch):
    from api.agentic_chat import analysis_cache as cache
    monkeypatch.setattr(cache, "is_market_live_session", lambda *_a, **_kw: False)

    key = "vip_stock_SWDY"  # Legacy stock replies can contain disclosure data.
    old_reply = "Legacy cached stock report and trading information. " * 4
    new_reply = "Verified official filing checked in an isolated report. " * 4
    cache.clear_analysis_cache()
    try:
        monkeypatch.delenv("EGX_GROUNDED_DISCLOSURES_CHAT", raising=False)
        assert cache.resolve_tool_call_to_cache_key("get_news", {"symbol": "SWDY"}) == "vip_news_SWDY"
        cache.set_vip_analysis_cache(key, old_reply)
        cache.set_vip_analysis_cache(key, old_reply, market="TASI")
        assert cache.get_vip_analysis_cache(key)
        monkeypatch.setenv("EGX_GROUNDED_DISCLOSURES_CHAT", "verified")
        assert cache.resolve_tool_call_to_cache_key("get_news", {"symbol": "SWDY"}) is None
        assert cache.resolve_tool_call_to_cache_key("get_news", {"market": "TASI"}) == "vip_market_news"
        assert cache.get_vip_analysis_cache(key) is None
        assert cache.get_vip_analysis_cache(key, market="TASI")
        assert cache.resolve_scoped_cache_key(key) == "grounded_egx_v1__" + key
        cache.set_vip_analysis_cache(key, new_reply)
        assert "Verified official filing" in cache.get_vip_analysis_cache(key)["reply"]
        monkeypatch.delenv("EGX_GROUNDED_DISCLOSURES_CHAT")
        assert "Legacy cached stock report" in cache.get_vip_analysis_cache(key)["reply"]
    finally:
        cache.clear_analysis_cache()

def test_abuk_undated_press_does_not_fake_publication_or_sentiment(monkeypatch):
    monkeypatch.setenv("EGX_GROUNDED_DISCLOSURES_CHAT", "verified")
    headline = "أبو قير للأسمدة تضاعف أرباحها بنهاية مارس 2023 - آراب فاينانس"
    _mock_news_db(monkeypatch, [], [
        {"symbol": "ABUK", "headlines": [headline], "date": "2026-12-22", "sentiment_score": 1, "news_count": 1},
        {"symbol": "ABUK", "headlines": [], "date": "2026-12-21", "sentiment_score": 0, "news_count": 0},
    ])
    result = tools._sync_get_news(["ABUK"])
    assert result["count"] == 1
    [item] = result["news"]
    assert item["title"] == headline and item["record_date"] == "2026-12-22"
    assert item["publication_date"] is None and item["sentiment_score"] is None
    assert "date" not in item and item["publication_date_verified"] is False


def test_news_timeline_excludes_undated_press_and_preserves_verified_filings():
    from api.agentic_chat.pipeline import _collect_structured_outputs
    visuals = {}
    undated = {"symbol": "ABUK", "title": "March 2023 article",
               "source_kind": "press_news_undated", "publication_date_verified": False,
               "record_date": "2026-12-22", "sentiment_score": None}
    _collect_structured_outputs({"news": [undated]}, [], [], visuals)
    assert "disclosures" not in visuals
    dated = {"symbol": "ABUK", "title": "Official filing", "date": "2026-12-23",
             "source_kind": "verified_disclosure", "sentiment": 0}
    _collect_structured_outputs({"news": [undated, dated]}, [], [], visuals)
    assert len(visuals["disclosures"]) == 1
    assert visuals["disclosures"][0]["disclosure_date"] == "2026-12-23"
    assert visuals["disclosures"][0]["sentiment"] == 0
