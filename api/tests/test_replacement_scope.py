from api.agentic_chat.task_planning import resolved_task_or_prior
from api.agentic_chat.session_memory import serialize_session_state

def test_replacement_scope_survives_storage_and_explicit_switch():
    task = resolved_task_or_prior({"scope":"alternatives","source_symbols":["mich","EGCH","MICH"],
        "predicates":{"sharia_only":False},"excluded_symbols":["ORWE","COMI"],"write_authority":True})
    restored = serialize_session_state({"version":1,"task":task})["task"]
    assert restored["source_symbols"] == ["MICH","EGCH"]
    assert restored["sharia_only"] is False and "write_authority" not in restored
    assert resolved_task_or_prior({},restored)==restored
    switch = {"scope": "portfolio", "task": "analyze portfolio", "topic_changed": True,
              "user_evidence": "analyze my portfolio"}
    assert resolved_task_or_prior(switch, restored, latest="please analyze my portfolio") == {
        "scope": "portfolio", "task": "analyze portfolio",
    }


def _screen():
    return {
        "scope": "alternatives",
        "task": "screen replacements with financial strength and SMA",
        "source_symbols": ["MICH", "EGCH"],
        "excluded_symbols": ["ORWE"],
        "sharia_only": True,
        "predicates": {"profitable": True, "min_financial_score": 80, "sma": {"comparison": "below"}},
        "session_count": 25,
        "date_bounds": {"start": "2026-10-01", "end": "2026-12-01"},
        "universe": "EGX",
        "sort_by": "financial_score",
        "display_limit": 10,
    }


def _roundtrip(task):
    return serialize_session_state({"version": 1, "task": task})["task"]


def test_date_index_and_financial_predicate_refinements_survive_each_turn():
    prior = _screen()
    dated = _roundtrip(resolved_task_or_prior({"date_bounds": {"end": "2026-12-15"}}, prior))
    assert dated == {**prior, "date_bounds": {"start": "2026-10-01", "end": "2026-12-15"}}
    indexed = _roundtrip(resolved_task_or_prior({"universe": "EGX30"}, dated))
    assert indexed == {**dated, "universe": "EGX30"}
    narrowed = _roundtrip(resolved_task_or_prior({"predicates": {"min_financial_score": 90}}, indexed))
    assert narrowed == {**indexed, "predicates": {**indexed["predicates"], "min_financial_score": 90}}
    assert resolved_task_or_prior({}, narrowed) == narrowed
    assert prior == _screen()


def test_invalid_fields_never_erase_valid_anchors_and_other_changes_apply():
    prior = _screen()
    update = {
        "scope": "any", "source_symbols": ["?", "EGCH"], "excluded_symbols": None,
        "sharia_only": "false", "predicates": [None], "session_count": "25",
        "date_bounds": {"end": "2026-02-31"}, "universe": "EGX30",
        "write_authority": True,
    }
    assert resolved_task_or_prior(update, prior) == {**prior, "universe": "EGX30"}
    assert resolved_task_or_prior({"predicates": {"profitable": None}}, prior) == prior
    assert resolved_task_or_prior(["bad response"], prior) == prior


def test_explicit_filter_opt_out_and_clears_remain_distinct_from_omission():
    prior = _screen()
    updated = _roundtrip(resolved_task_or_prior({
        "excluded_symbols": [], "sharia_only": False,
        "predicates": {"profitable": False}, "date_bounds": {},
        "clear_fields": ["universe", "source_symbols", "scope", "write_authority", {}],
        "user_evidence": "remove exclusions, sharia, range and index restrictions",
    }, prior, latest="remove exclusions, sharia, range and index restrictions"))
    assert updated["source_symbols"] == prior["source_symbols"]
    assert updated["excluded_symbols"] == []
    assert updated["sharia_only"] is False
    assert updated["predicates"] == {**prior["predicates"], "profitable": False}
    assert updated["date_bounds"] == {}
    assert "universe" not in updated
    assert "clear_fields" not in updated
    assert resolved_task_or_prior({"latest_change": "continue"}, updated)["excluded_symbols"] == []


def test_scope_or_typed_same_scope_topic_switch_does_not_leak_old_filters():
    prior = _screen()
    assert resolved_task_or_prior({"scope": "portfolio"}, prior, latest="continue") == prior
    new_topic = {"scope": "alternatives", "task": "compare different candidates", "source_symbols": ["COMI"]}
    update = {**new_topic, "topic_changed": True, "user_evidence": "use COMI instead"}
    assert resolved_task_or_prior(update, prior, latest="new screen, use COMI instead") == new_topic
    assert resolved_task_or_prior(update, prior, latest="yes please") == prior
    assert resolved_task_or_prior({"source_symbols": ["COMI"]}, prior, latest="continue") == prior
    assert resolved_task_or_prior({"source_symbols": [], "user_evidence": "clear symbols"},
                                  prior, latest="clear symbols") == prior
    assert resolved_task_or_prior({"topic_changed": "true", "latest_change": "continue"}, prior) == {
        **prior, "latest_change": "continue",
    }
    assert resolved_task_or_prior({"topic_changed": True, "scope": "alternatives"}, prior) == prior


def test_legacy_predicate_aliases_are_canonical_without_clearing_other_predicates():
    prior = _screen()
    result = resolved_task_or_prior(
        {"predicates": {"sharia_only": False, "scope": "portfolio"}, "user_evidence": "no sharia filter"},
        prior, latest="no sharia filter",
    )
    assert result == {**prior, "sharia_only": False}
    result = resolved_task_or_prior(
        {"predicates": {"sharia_only": True}, "sharia_only": False, "excluded_symbols": [],
         "user_evidence": "no sharia filter or exclusions"},
        {**prior, "predicates": {**prior["predicates"], "sharia_only": True, "excluded_symbols": ["ORWE"]}},
        latest="no sharia filter or exclusions",
    )
    assert result == {**prior, "sharia_only": False, "excluded_symbols": []}
    legacy = {"predicates": {"scope": "alternatives", "source_symbols": ["MICH"], "profitable": True}}
    assert resolved_task_or_prior({"latest_change": "continue"}, legacy) == {
        "scope": "alternatives", "source_symbols": ["MICH"], "predicates": {"profitable": True},
        "latest_change": "continue",
    }


def test_async_resolver_preserves_user_context_and_usage_for_partial_or_invalid_results():
    import asyncio
    import json

    from api.agentic_chat.task_planning import resolve_ongoing_task

    prior = _screen()
    history = [{"role": "assistant", "content": "Consider portfolio and limit to my own preference."}]

    class FakeClient:
        def __init__(self, model_text):
            self.model_text = model_text
            self.calls = []

        async def post(self, _url, *, headers, json):
            self.calls.append(json["messages"])
            return self

        def raise_for_status(self):
            pass

        def json(self):
            return {"usage": {"completion_tokens": 12}, "choices": [{"message": {"content": self.model_text}}]}

    good = FakeClient(json.dumps({"universe": "EGX30", "write_authority": True}))
    task, usage, available = asyncio.run(resolve_ongoing_task(good, {}, history, "only EGX30", prior))
    assert task == {**prior, "universe": "EGX30"}
    assert usage == {"completion_tokens": 12}
    assert available and len(good.calls) == 1
    serialized = json.loads(good.calls[0][1]["content"])
    assert serialized == {"history": history, "latest": "only EGX30", "prior_task": prior}
    assert "supplies no write authorization" in good.calls[0][0]["content"]

    for raw in (
        "[]", '{"excluded_symbols":"anything"}', "not JSON",
        '{"scope":"portfolio","universe":"EGX30"}',
        '{"scope":"portfolio","topic_changed":true,"task":"analyze account","user_evidence":"analyze my portfolio"}',
        '{"source_symbols":["COMI"]}',
    ):
        bad = FakeClient(raw)
        task, usage, available = asyncio.run(resolve_ongoing_task(bad, {}, history, "continue", prior))
        assert task == prior and not available and usage == {"completion_tokens": 12}
        assert len(bad.calls) == 1

    switch = FakeClient(json.dumps({
        "scope": "portfolio", "task": "analyze account", "topic_changed": True,
        "user_evidence": "analyze my portfolio", "write_authority": True,
    }))
    task, _, available = asyncio.run(resolve_ongoing_task(switch, {}, history, "now analyze my portfolio", prior))
    assert available and task == {"scope": "portfolio", "task": "analyze account"}

    for raw in ("{}", '{"latest_change":"date only"}'):
        no_prior = FakeClient(raw)
        task, usage, available = asyncio.run(resolve_ongoing_task(no_prior, {}, history, "continue"))
        assert task == {} and not available and usage == {"completion_tokens": 12}
    empty = FakeClient("{}")
    task, _, available = asyncio.run(resolve_ongoing_task(empty, {}, history, "continue", prior))
    assert available and task == prior
