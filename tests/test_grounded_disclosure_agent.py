from copy import deepcopy
import json

import pytest

from scripts.disclosures.grounded_agent import analyze_document, source_hash
from scripts.disclosures.grounded_sources import official_url, preview_manifest, staged_row


URL = "https://apigateway.adx.ae/adx/cdn/1.0/content/download/6334704"
DOC = {
    "source_url": URL, "source_kind": "official", "title": "Sagasse on Elsewedy",
    "published_date": "2026-12-16", "allowed_symbols": ["SWDY"],
    "pages": [{"page": 1, "text":
        "Electra completed the sale of 53,483,893 shares in Elsewedy Electric (SWDY).\n"
        "Electra ownership decreased from 18.87% to 16.37%."}],
}
LINE = DOC["pages"][0]["text"].splitlines()[0]
def fact(value, quote=LINE):
    return {"value": value, "page": 1, "quote": quote}


PROPOSAL = {"op": "new", "summary_ar": "Electra executed a sale of 53,483,893 shares.",
            "facts": {"symbol": fact("SWDY"), "event_type": fact("major_shareholders"),
                      "party": fact("Electra"), "direction": fact("sell"), "transaction_status": fact("executed"),
                      "quantity": fact(53483893), "unit": fact("shares"),
                      "stake_before": fact(18.87, "ownership decreased from 18.87% to 16.37%."),
                      "stake_after": fact(16.37, "ownership decreased from 18.87% to 16.37%.")}}

def call(name, args):
    return {"tool_calls": [{"id": name, "type": "function",
                            "function": {"name": name, "arguments": json.dumps(args)}}]}


def complete_for(proposal, *, accepted=True):
    responses = iter([call("search_source", {"query": "sale shares"}),
                      call("read_page", {"page": 1}), call("propose_record", proposal),
                      {"content": json.dumps({"approved": accepted, "invalid_fields": [], "summary_supported": True})}])
    return lambda *a: next(responses)


def test_swdy_verified_amount_and_party_alive_in_same_contract():
    analysis = analyze_document(DOC, complete_for(PROPOSAL))
    row = staged_row(DOC, analysis)
    assert row["shares_count"] == 53483893
    assert row["action_type"] == "sell" and row["party_name"] == "Electra"
    assert row["sentiment"] == "neutral" and row["source_url"] == URL
    meta = row["metadata"]["grounded_disclosure"]
    assert meta["transaction_status"] == "executed" and meta["unit"] == "shares"
    assert meta["source_url"] == URL and meta["facts"]["quantity"]["page"] == 1
    assert meta["transaction_date"] is None # publication date does not prove execution date
    assert source_hash(deepcopy(DOC)) == analysis["source_hash"]


@pytest.mark.parametrize("event", [dict(value=53000000, page=1, quote=LINE),
                                   dict(value=53483893, page=9, quote=LINE),
                                   dict(value=53483893, page=1, quote="A fabricated quote")])
def test_wrong_amount_or_citation_cannot_pass(event):
    p = deepcopy(PROPOSAL)
    p["facts"]["quantity"] = event
    result = analyze_document(DOC, complete_for(p))
    assert result["status"] == "needs_review" and staged_row(DOC, result) is None


def test_verifier_rejection_and_provider_error_do_not_create_fallback():
    for complete in (complete_for(PROPOSAL, accepted=False), lambda *a: {}):
        state = analyze_document(DOC, complete)
        assert state["status"] == "needs_review"
        assert state["facts"] == {}


def test_unverified_press_story_is_not_treated_as_source():
    assert analyze_document({**DOC, "source_kind": "press"}, lambda *a: pytest.fail())["status"] == "needs_review"


def test_requests_remain_requests_and_are_not_exported_as_executed_counts():
    src = deepcopy(DOC)
    src["pages"][0]["text"] = LINE.replace("completed", "requested")
    quote = src["pages"][0]["text"]
    p = deepcopy(PROPOSAL)
    p["facts"] = {f: {**r, "quote": quote} for f, r in p["facts"].items() if not f.startswith("stake_")}
    p["facts"]["transaction_status"]["value"] = "requested"
    p["summary_ar"] = "Electra requested a sale, it was not executed."
    row = staged_row(src, analyze_document(src, complete_for(p)))
    assert row["shares_count"] is None
    assert row["metadata"]["grounded_disclosure"]["quantity"] == 53483893


def test_rtl_grouped_digits_can_support_reconstructed_quantity():
    from scripts.disclosures.grounded_agent import _number_in

    assert _number_in(70734606, "عدد الاسهم المملوكة: 606 734 70 سهم")
    assert _number_in(5696219, "القيمة الاجمالية للصفقة: 219 696 5 جم")
    assert not _number_in(70734606, "باع 606 و 734 و 70 سهم")
    assert not _number_in(70734, "عدد الاسهم المملوكة: 606 734 70 سهم")


def test_agent_cannot_correct_unrelated_record():
    p = {**PROPOSAL, "op": "correction", "previous_id": "unrelated", "revision": fact("correction")}
    assert analyze_document(DOC, complete_for(p))["reason"] == "unverified_correction"


def test_manifest_never_calls_provider_for_unapproved_or_duplicate_source():
    entries = [{"source_url": "http://localhost/source.pdf"}, {"source_url": URL}, {"source_url": URL}]
    result = preview_manifest(entries, complete_for(PROPOSAL), read=lambda _p: DOC)
    assert [r["status"] for r in result] == ["needs_review", "verified", "duplicate_in_run"]
    assert not official_url("https://egx.com.eg.attacker.test/filing.pdf")
    assert not official_url("https://egx.com.eg@attacker.test/filing.pdf")



def test_oversized_total_verification_context_never_calls_provider():
    oversized = {**DOC, "pages": [{"page": i, "text": "a" * 17000} for i in (1, 2, 3)]}
    result = analyze_document(oversized, lambda *_: pytest.fail("ineligible document reached provider"))
    assert result["reason"] == "verification_context_too_large"


def test_down_context_lookup_only_defers_that_record_without_a_provider_call():
    first = {**DOC, "announcement_id": "egx:1"}
    second = {**DOC, "announcement_id": "egx:2"}

    def context(doc):
        if doc["announcement_id"] == "egx:1":
            raise RuntimeError("private connector error that must not be exposed")
        return []

    rows = preview_manifest([first, second], complete_for(PROPOSAL), read=lambda x: x, related_reader=context)
    assert rows[0] == {"source_url": URL, "status": "needs_review", "reason": "related_context_unavailable"}
    assert rows[1]["status"] == "verified"


@pytest.mark.parametrize("reply", [
    {"choices": [{"finish_reason": "length", "message": {}}], "usage": {"prompt_tokens": 6, "completion_tokens": 2}},
    {"choices": []},
    [],
    {"choices": [{"finish_reason": "stop", "message": {"content": "no tools"}}]},
    {"choices": [{"finish_reason": "tool_calls", "message": {"tool_calls": [{}]}}]},
    {"choices": [{"finish_reason": "tool_calls", "message": {"tool_calls": [
        {"id": "test-id", "function": {"name": "read_page", "arguments": '{invalid'}},
    ]}}]},
    ValueError("oversized response"),
])
def test_unusable_provider_reply_stops_entire_batch_and_retains_accounting(monkeypatch, reply):
    from scripts.disclosures import grounded_sources as sources
    monkeypatch.setenv("EGX_DISCLOSURES_DEEPSEEK_KEY", "fixture-key")
    calls = 0

    async def mock_post(*_):
        nonlocal calls
        calls += 1
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(sources, "_post_deepseek", mock_post)
    budget = sources.DisclosureRunBudget()
    entries = [{**DOC, "announcement_id": f"egx:{i}"} for i in (1, 2)]
    rows = sources.preview_manifest(entries, read=lambda e: e, budget=budget)
    assert [r["reason"] for r in rows] == ["budget_deferred", "budget_not_started"]
    assert calls == 1 and budget.usage()["calls"] == 1
    if isinstance(reply, dict) and reply.get("usage"):
        assert budget.usage()["completion_tokens"] == 2
    else:
        assert budget.usage()["unmetered_calls"] == 1


def test_shadow_stored_context_uses_short_timeout_without_legacy_call(monkeypatch):
    from jobs import daily_disclosures_sync as job
    from scripts.disclosures import grounded_sources as sources

    expected = object()
    monkeypatch.setenv("EGX_GROUNDED_DISCLOSURES_MODE", "shadow")
    monkeypatch.setenv("EGX_GROUNDED_DISCLOSURE_CONTEXT", "stored")
    monkeypatch.setattr(job, "SUPABASE_URL", "https://fixture.invalid")
    monkeypatch.setattr(job, "SUPABASE_KEY", "fixture")
    monkeypatch.setattr(sources, "run_shadow", lambda client: {"is_context": client is expected})

    def create(url, key, *, options):
        assert url == "https://fixture.invalid" and key == "fixture"
        assert options.postgrest_client_timeout == 7
        assert not options.auto_refresh_token and not options.persist_session
        return expected

    monkeypatch.setattr(job, "create_client", create)
    assert job.run_daily_sync() == {"is_context": True}
