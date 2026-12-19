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



PRIOR_URL = "https://www.egx.com.eg/downloads/Bulletins/347693_1.pdf"
REFERENCE = "This is full execution of the request in announcement 298276 dated 2026-12-14."
PRIOR = {
    "id": "prior-request", "symbol": "SWDY", "disclosure_type": "major_shareholders",
    "disclosure_date": "2026-12-14", "source_url": PRIOR_URL, "verified": True,
    "announcement_id": "egx:298276", "party": "Electra", "direction": "sell",
    "transaction_status": "requested", "quantity": 53483893, "unit": "shares",
}


def transition_fixture(*, quote=REFERENCE, source_text=REFERENCE):
    doc = deepcopy(DOC)
    doc["announcement_id"] = "egx:298500"
    doc["pages"][0]["text"] += "\\n" + source_text
    proposal = deepcopy(PROPOSAL)
    proposal.update(op="transition", previous_id=PRIOR["id"], revision=fact(None, quote))
    return doc, proposal


def test_related_tool_and_verifier_see_compact_prior_and_count_only_execution():
    doc, proposal = transition_fixture()
    old = {**PRIOR, "metadata": {"private_unused": "never forward"}, "raw_content": "unused document"}
    responses = iter([call("get_related", {"symbol": "SWDY"}), call("propose_record", proposal)])
    observations = []

    def complete(messages, tools=None):
        if tools is None:
            checked = json.loads(messages[-1]["content"])
            assert checked["op"] == "transition" and checked["previous"]["id"] == PRIOR["id"]
            assert checked["revision"]["quote"] == REFERENCE
            return {"content": json.dumps({"approved": True, "invalid_fields": [], "summary_supported": True})}
        if messages[-1].get("role") == "tool":
            observations.extend(json.loads(messages[-1]["content"]))
        return next(responses)

    result = analyze_document(doc, complete, related=[old, {**PRIOR, "symbol": "OTHER"}])
    assert len(observations) == 1 and observations[0]["quantity"] == 53483893
    assert observations[0]["transaction_status"] == "requested"
    assert "metadata" not in observations[0] and "raw_content" not in observations[0]
    executed = staged_row(doc, result)
    meta = executed["metadata"]["grounded_disclosure"]
    assert meta["event_link"] == {
        "kind": "transition", "previous_id": PRIOR["id"], "previous_status": "requested",
        "status": "executed", "previous_source_url": PRIOR_URL, "previous_disclosure_date": "2026-12-14",
    }
    executed_only = [value for value in (None, executed["shares_count"]) if value is not None]
    assert executed_only == [53483893]
    assert executed["source_url"] == URL


@pytest.mark.parametrize("patch", [
    {"verified": False}, {"symbol": "OTHER"}, {"party": "Another shareholder"},
    {"quantity": 3000}, {"direction": "buy"}, {"transaction_status": "executed"},
    {"disclosure_date": "2026-12-20"}, {"source_url": URL},
])
def test_transition_never_guesses_from_a_similar_filing(patch):
    doc, proposal = transition_fixture()
    result = analyze_document(doc, complete_for(proposal), related=[{**PRIOR, **patch}])
    assert result["status"] == "needs_review"
    assert staged_row(doc, result) is None


def test_matching_fields_without_prior_reference_are_not_enough():
    doc, proposal = transition_fixture(quote=LINE, source_text="")
    result = analyze_document(doc, complete_for(proposal), related=[PRIOR])
    assert result["reason"] == "transition_reference_not_in_document"


def test_later_duplicate_transition_does_not_count_twice():
    doc, proposal = transition_fixture()
    existing = {**PRIOR, "id": "already-executed", "previous_id": PRIOR["id"],
                "relation_kind": "transition", "transaction_status": "executed"}
    assert analyze_document(doc, complete_for(proposal), related=[PRIOR, existing])["reason"] == "trade_transition_already_recorded"


def test_context_reader_projects_evidence_without_requesting_private_source_pages():
    from types import SimpleNamespace
    from scripts.disclosures.grounded_sources import read_related_disclosures

    raw = {**PRIOR, "grounding_status": "verified", "grounding_source": "official",
           "grounding_url": PRIOR_URL, "title": "Prior request", "raw_content": "not selected"}
    legacy = {**raw, "id": "legacy", "grounding_status": "unverified", "quantity": 3}
    same = {**raw, "id": "self", "grounding_url": URL, "announcement_id": "egx:298500"}
    class Query:
        def select(self, selection):
            assert "metadata," not in selection and "raw_content" not in selection
            assert "transaction_status:metadata->grounded_disclosure->>transaction_status" in selection
            return self
        def in_(self, col, syms):
            assert (col, syms) == ("symbol", ["SWDY"])
            return self
        def lte(self, col, day):
            assert (col, day) == ("disclosure_date", "2026-12-16")
            return self
        def order(self, *_args, **_kwargs): return self
        def limit(self, n):
            assert n == 24
            return self
        def execute(self): return SimpleNamespace(data=[raw, legacy, same])
    doc, _ = transition_fixture()
    first, second = read_related_disclosures(SimpleNamespace(table=lambda _: Query()), doc)
    assert first["verified"] and first["quantity"] == 53483893
    assert not second["verified"] and "quantity" not in second and "transaction_status" not in second
    assert "raw_content" not in first


def test_live_batch_writes_first_verified_stage_before_reading_second_context():
    doc, final_proposal = transition_fixture()
    request_doc = deepcopy(DOC)
    request_doc.update(source_url=PRIOR_URL, announcement_id=PRIOR["announcement_id"],
                       published_date=PRIOR["disclosure_date"])
    request_line = LINE.replace("completed", "requested")
    request_doc["pages"][0]["text"] = request_line
    request_proposal = deepcopy(PROPOSAL)
    request_proposal["summary_ar"] = "Earlier request"
    request_proposal["facts"] = {key: {**value, "quote": request_line}
                                 for key, value in request_proposal["facts"].items() if not key.startswith("stake_")}
    request_proposal["facts"]["transaction_status"]["value"] = "requested"
    responses = iter([call("propose_record", request_proposal), call("propose_record", final_proposal)])
    written = []

    def complete(messages, tools=None):
        if tools is not None:
            return next(responses)
        return {"content": json.dumps({"approved": True, "invalid_fields": [], "summary_supported": True})}

    def publish(entry, outcome):
        written.append(outcome["record"])
        return outcome

    def context(entry):
        if entry["announcement_id"] == doc["announcement_id"]:
            assert len(written) == 1 and written[0]["shares_count"] is None
            return [PRIOR]
        return []

    results = preview_manifest([request_doc, doc], complete, read=lambda entry: entry,
                               related_reader=context, publish_verified=publish)
    assert [result["status"] for result in results] == ["verified", "verified"]
    assert [row["shares_count"] for row in written] == [None, 53483893]



def test_chat_exposes_both_verified_sources_but_not_an_unofficial_predecessor():
    from api.agentic_chat.tools_execution import _grounded_disclosure_for_chat

    doc, proposal = transition_fixture()
    record = staged_row(doc, analyze_document(doc, complete_for(proposal), related=[PRIOR]))
    exposed = _grounded_disclosure_for_chat(record)
    assert exposed["source_url"] == URL and exposed["event_link"]["previous_source_url"] == PRIOR_URL
    record["metadata"]["grounded_disclosure"]["event_link"]["previous_source_url"] = "https://example.invalid/other.pdf"
    assert "event_link" not in _grounded_disclosure_for_chat(record)



@pytest.mark.parametrize("existing_successor,prior_quantity", [(False, 53483893), (True, 53483893), (False, 12)])
def test_publish_rechecks_predecessor_and_refuses_second_terminal_row(existing_successor, prior_quantity):
    from types import SimpleNamespace
    from scripts.disclosures.grounded_sources import _publish_verified

    doc, proposal = transition_fixture()
    analysis = analyze_document(doc, complete_for(proposal), related=[PRIOR])
    outcome = {**analysis, "source_url": URL, "record": staged_row(doc, analysis), "pages": doc["pages"]}
    predecessor = {**PRIOR, "quantity": prior_quantity, "grounding_status": "verified",
                   "grounding_source": "official", "grounding_url": PRIOR_URL}
    writes = []

    class Query:
        def __init__(self):
            self.filters = {}
        def select(self, *_): return self
        def eq(self, key, value):
            self.filters[key] = value
            return self
        def limit(self, *_): return self
        def execute(self):
            if self.filters.get("id") == PRIOR["id"]:
                return SimpleNamespace(data=[predecessor])
            if "metadata->grounded_disclosure->>previous_id" in self.filters and existing_successor:
                return SimpleNamespace(data=[{"id": "another-terminal-row"}])
            return SimpleNamespace(data=[])

    def rpc(name, params):
        writes.append((name, params))
        return SimpleNamespace(execute=lambda: SimpleNamespace(data=1))
    client = SimpleNamespace(table=lambda _name: Query(), rpc=rpc)
    if prior_quantity != 53483893:
        with pytest.raises(ValueError, match="changed before publish"):
            _publish_verified(client, doc, outcome)
        assert not writes
    else:
        result = _publish_verified(client, doc, outcome)
        if existing_successor:
            assert result["reason"] == "trade_transition_already_recorded"
            assert not writes
        else:
            assert result["publish_status"] == "published"
            assert len(writes) == 1
