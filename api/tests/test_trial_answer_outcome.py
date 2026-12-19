"""Offline streaming tests for positive-only trial answer eligibility."""
import json

import pytest

from api.agentic_chat import pipeline


class _Response:
    text = "test provider reply"

    def __init__(self, status_code=200, finish="stop"):
        self.status_code = status_code
        self.finish = finish

    def json(self):
        return {
            "choices": [{"finish_reason": self.finish, "message": {
                "content": "The exchange is the place where listed stocks are traded."
            }}],
            "usage": {},
        }


def _events(message="Explain what a stock exchange does", **kwargs):
    async def _read():
        result = []
        async for line in pipeline.run_agentic_chat_stream(
            message=message, market="EGX", user_id="00000000-0000-0000-0000-000000000000", **kwargs
        ):
            if line.startswith("data: ") and not line.startswith("data: [DONE]"):
                result.append(json.loads(line[6:]))
        return result
    # These fully mocked paths must not suspend on external work. Drive the
    # coroutine without allocating even an asyncio loopback socket on Windows.
    from contextlib import closing
    with closing(_read()) as stream:
        try:
            stream.send(None)
        except StopIteration as result:
            return result.value
        raise AssertionError("Offline stream unexpectedly suspended")


@pytest.fixture
def local(monkeypatch):
    state = {"response": _Response()}

    class _Client:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def post(self, *_args, **_kwargs):
            response = state["response"]
            if isinstance(response, Exception):
                raise response
            return response

    async def _review(*_args, **_kwargs):
        return {"requires_tools": False, "tool_names": [], "usage": None}

    async def _no_sleep(_seconds):
        return None

    monkeypatch.setenv("DEEPSEEK_API_KEY", "not-a-real-key")
    monkeypatch.setattr(pipeline.asyncio, "sleep", _no_sleep)
    monkeypatch.setattr(pipeline.httpx, "AsyncClient", _Client)
    monkeypatch.setattr(pipeline, "_review_tool_free_draft", _review)
    monkeypatch.setattr(pipeline, "get_vip_analysis_cache", lambda *_args, **_kw: None)
    monkeypatch.setattr(pipeline, "set_vip_analysis_cache", lambda **_kw: None)
    return state


def _assert_outcome(events, expected):
    assert events
    flagged = [e for e in events if "answer_outcome" in e or "answer_outcome_version" in e]
    if expected:
        assert len(flagged) == 1
        assert flagged[0]["type"] == "done"
        assert flagged[0]["answer_outcome"] == "answer"
        assert flagged[0]["answer_outcome_version"] == 1
    else:
        assert flagged == []


@pytest.mark.parametrize("finish,expected", [("stop", True), ("length", False), (None, False)])
def test_fresh_answers_only_when_provider_completed(local, finish, expected):
    local["response"] = _Response(finish=finish)
    events = _events()
    assert any(e["type"] == "done" for e in events), events
    _assert_outcome(events, expected)


@pytest.mark.parametrize("version,expected", [(1, True), (None, False), (True, False), (2, False)])
def test_cache_hits_require_exact_stored_contract(local, monkeypatch, version, expected):
    monkeypatch.setattr(pipeline, "build_analysis_cache_key", lambda *_args, **_kw: "vip_accumulation")
    monkeypatch.setattr(pipeline, "get_vip_analysis_cache", lambda *_args, **_kw: {
        "reply": "This is a complete cached market analysis.", "answer_outcome_version": version,
    })
    events = _events()
    assert any(e.get("type") == "done" and e.get("cached") is True for e in events), events
    _assert_outcome(events, expected)


def test_vision_decline_has_no_success(local, monkeypatch):
    monkeypatch.setattr(pipeline, "prepare_image_data_url", lambda _img: (None, "blank_image"))
    events = _events(images=["fixture"])
    assert any(e["type"] == "done" and e.get("vision_error") for e in events), events
    _assert_outcome(events, False)


def test_provider_http_error_has_no_success(local):
    local["response"] = _Response(status_code=400)
    events = _events()
    assert any(e["type"] == "error" for e in events), events
    _assert_outcome(events, False)


def test_graceful_fallback_done_has_no_success(local):
    local["response"] = RuntimeError("fixture")
    events = _events()
    assert any(e.get("guard_warnings") == ["graceful_fallback"] for e in events), events
    _assert_outcome(events, False)
