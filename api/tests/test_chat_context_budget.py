"""Offline request-shape and real pipeline replay for ARTORO context budgeting."""
import asyncio
from copy import deepcopy
import json

import httpx

from api.agentic_chat import customer_standing, pipeline, task_planning
from api.agentic_chat.context_budget import (
    PromptRequestMetrics, answer_only_request, compact_tool_request, needs_tool_history_catalog,
)
from api.agentic_chat.tools_schema import AGENTIC_TOOLS_SCHEMA, _FOLLOWUP_PARAM_SCHEMA, _MARKET_PARAM_SCHEMA


def _utf8(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())


def test_model_can_still_call_every_tool_with_same_schema_and_instructions():
    source = {"messages": [{"role": "system", "content": "Original exact prompt"},
                           {"role": "user", "content": "سؤال كامل"}],
              "tools": deepcopy(AGENTIC_TOOLS_SCHEMA), "tool_choice": "auto"}
    compact = compact_tool_request(source)
    shared = compact["messages"][1]["content"]
    assert compact["messages"][0] == source["messages"][0]
    assert compact["messages"][2:] == source["messages"][1:]
    assert compact["tool_choice"] == "auto"
    assert shared.count(_MARKET_PARAM_SCHEMA["description"]) == 1
    assert shared.count(_FOLLOWUP_PARAM_SCHEMA["description"]) == 1
    projected = deepcopy(compact["tools"])
    for tool in projected:
        props = tool["function"].get("parameters", {}).get("properties", {})
        for key, exact in (("market", _MARKET_PARAM_SCHEMA), ("is_contextual_followup", _FOLLOWUP_PARAM_SCHEMA)):
            if props.get(key, {}).get("description") == f"See shared {key} rule.":
                props[key]["description"] = exact["description"]
    assert projected == source["tools"] == AGENTIC_TOOLS_SCHEMA
    assert _utf8(source) - _utf8(compact) >= 10_000
    one = {**source, "tools": [source["tools"][1]], "tool_choice": "required"}
    assert compact_tool_request(one) == one


def test_answer_only_preserves_tool_call_result_pairs_and_original_user_image():
    messages = [
        {"role": "system", "content": "Ground every fact"},
        {"role": "user", "content": [
            {"type": "text", "text": "الطلب الكامل"},
            {"type": "image_url", "image_url": {"url": "https://fixture.invalid/chart.png"}},
        ]},
        {"role": "assistant", "content": None, "tool_calls": [_tool_call("id-x", "get_news", {"symbols": ["COMI"]})]},
        {"role": "tool", "content": '{"symbol":"COMI","observation":97.34}', "tool_call_id": "id-x"},
    ]
    payload = {"messages": messages, "tools": AGENTIC_TOOLS_SCHEMA, "tool_choice": "none", "max_tokens": 4096}
    result = answer_only_request(payload)
    assert result["messages"][:-1] == messages
    assert result["messages"][-1]["role"] == "system"
    assert "tools" not in result and "tool_choice" not in result
    assert _utf8(payload) - _utf8(result) >= 50_000
    compatible = answer_only_request(payload, compatibility_tools=AGENTIC_TOOLS_SCHEMA)
    assert compatible["tool_choice"] == "none"
    assert compatible["messages"][2:5] == messages[1:]
    assert compatible["max_tokens"] == 4096


def test_catalog_fallback_is_limited_to_explicit_provider_tool_history_rejection():
    typ = lambda code, message: httpx.Response(code, json={"error": {"message": message}})
    assert needs_tool_history_catalog(typ(400, "tools must be provided with tool_call history"))
    for status, message in ((500, "tools must be provided with tool_call history"),
                            (400, "Context length exceeded"),
                            (400, "tools is required"),
                            (422, "bad tool call ID"),
                            (429, "Rate limited")):
        assert not needs_tool_history_catalog(typ(status, message))


def test_long_history_resolver_compacts_only_earlier_assistant_prose():
    history = []
    for i in range(6):
        history.extend([
            {"role": "user", "content": f"القيد رقم {i} من المستخدم. " * 55},
            {"role": "assistant", "content": f"start-{i} " + "ص" * 2500 + f" end-{i}"},
        ])
    original = deepcopy(history)
    prior = {"scope": "market", "predicates": {"profitable": True}, "session_count": 25}
    latest = "طبق نفس الشروط على EGX30، وابحث قبل تاريخ 2026-12-19"
    wire = task_planning.task_resolution_context(history, latest, prior)
    assert wire["latest"] == latest and wire["prior_task"] == prior and history == original
    assert wire["history"][::2] == original[::2]
    assert wire["history"][-4:] == original[-4:]
    for item in wire["history"][1:-4:2]:
        assert item["content"].startswith("start-")
        assert item["content"][-5:].startswith("end-")
        assert len(item["content"]) <= 850
    assert _utf8(original) - _utf8(wire["history"]) > 10_000


def test_per_attempt_metrics_use_actual_wire_and_provider_counts_without_content():
    private = "SECRET-opaque private context"
    payload = {"model": "deepseek-chat", "messages": [
        {"role": "system", "content": "static input"},
        {"role": "user", "content": private},
        {"role": "tool", "content": '{"symbol":"COMI","close":42.50}', "tool_call_id": "id-x"},
    ]}
    wire = []

    def mocked(request):
        wire.append(len(request.content))
        return httpx.Response(200, json={"usage": {
            "prompt_tokens": 91, "completion_tokens": 7, "prompt_cache_hit_tokens": 25,
        }})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(mocked)) as client:
            meter = PromptRequestMetrics()
            for _ in range(18):
                await meter.client(client, "synthesis").post("https://fixture.invalid", json=payload)
            return meter

    meter = asyncio.run(run())
    assert len(meter.attempts) == 16 and meter.omitted_attempts == 2 and len(wire) == 18
    row = meter.attempts[0]
    assert row["wire_bytes"] == wire[0]
    assert (row["prompt_tokens"], row["completion_tokens"], row["prompt_cache_hit_tokens"]) == (91, 7, 25)
    assert row["components_chars_bytes"]["current_user"] == [len(private), len(private.encode())]
    assert private not in json.dumps(meter.attempts) and "COMI" not in json.dumps(meter.attempts)


def _tool_call(call_id, name, arguments):
    return {"id": call_id, "type": "function",
            "function": {"name": name, "arguments": json.dumps(arguments)}}


def replay_conversation(monkeypatch, *, compatibility_rejection=False, evidence_retry=False):
    """Drive the real stream with a fake provider, explicit exact evidence and no writes."""
    message = "راجع الأدلة التاريخية بالشروط السابقة، مع بيان ما يزال ناقصًا"
    state = {"version": 1, "task": {
        "scope": "market", "task": "مسح السوق", "predicates": {"profitable": True}, "session_count": 25,
    }}
    history = [{"role": role, "content": f"{role} {i} " + ("س" * 990 if role == "user" else "ص" * 2500)}
               for i in range(6) for role in ("user", "assistant")]
    requests = []
    tool_dispatches = []
    stage = 0
    client_cls = httpx.AsyncClient

    def mocked(request):
        nonlocal stage
        data = json.loads(request.content)
        requests.append((data, len(request.content)))
        step = stage
        stage += 1
        if step == 0:
            content = "{}"
            result = {"content": content}
        elif step in (1, 2, 3):
            name = "get_news"
            result = {"role": "assistant", "content": None, "tool_calls": [
                _tool_call(f"news-{step}", name, {"symbols": [f"TEST{step}"], "is_contextual_followup": True})]}
        elif step == 4 and compatibility_rejection:
            return httpx.Response(400, json={"error": {"message": "tools must be provided with tool_call history"}})
        elif step == 4 and evidence_retry:
            result = {"role": "assistant", "content": """<｜DSML｜function_calls>
<｜DSML｜invoke name="get_news">
<｜DSML｜parameter name="symbols" string="false">["FRESH"]</｜DSML｜parameter>
</｜DSML｜invoke>
</｜DSML｜function_calls>"""}
        else:
            result = {"role": "assistant", "content": "تمت مراجعة الدليل المتاح؛ لا أضيف أرقامًا غير موثقة."}
        return httpx.Response(200, json={"choices": [{"message": result, "finish_reason": "stop"}],
                                        "usage": {"prompt_tokens": 91, "completion_tokens": 7, "total_tokens": 98}})

    async def dispatch(name, args, **kwargs):
        assert name == "get_news", name
        tool_dispatches.append((name, args))
        return {"status": "success", "news": [{"symbol": args["symbols"][0], "source": "FIXTURE",
                                                "date": "2026-12-28", "title": "دليل مؤرخ"}]}

    monkeypatch.setattr(pipeline.httpx, "AsyncClient", lambda **kwargs: client_cls(
        transport=httpx.MockTransport(mocked), **kwargs))
    monkeypatch.setattr(pipeline, "_get_deepseek_key", lambda: "fixture-only")
    monkeypatch.setattr(pipeline, "dispatch_tool", dispatch)
    monkeypatch.setattr(pipeline, "known_symbol_hints", lambda *args, **kwargs: [])
    monkeypatch.setattr(pipeline, "build_analysis_cache_key", lambda *args, **kwargs: None)
    monkeypatch.setattr(customer_standing, "get_customer_standing", lambda *args, **kwargs: None)
    monkeypatch.setattr(customer_standing, "format_customer_standing_system_prompt", lambda *args, **kwargs: "")
    if evidence_retry:
        original_parse = pipeline.parse_dsml_tool_calls

        def parse(content):
            # Emulates the provider's valid structured parsing result (parser tested separately).
            if "FRESH" in str(content):
                return [_tool_call("extra-fresh", "get_news", {"symbols": ["FRESH"]})]
            return original_parse(content)

        monkeypatch.setattr(pipeline, "parse_dsml_tool_calls", parse)

    async def run():
        return [json.loads(ln[6:]) async for ln in pipeline.run_agentic_chat_stream(
            message, history=history, session_state=state, market="EGX",
        ) if ln.startswith("data: {")]

    return asyncio.run(run()), requests, tool_dispatches, state, message


def test_exact_pipeline_history_real_payloads_preserved(monkeypatch):
    events, calls, dispatches, state, message = replay_conversation(monkeypatch)
    done = [e for e in events if e.get("type") == "done"][-1]
    assert len(calls) == 5 and len(dispatches) == 3
    assert done["usage"]["llm_rounds"] == 5 and done["usage"]["prompt_tokens"] == 455
    assert "دليل" in done["reply"] and state["task"]["session_count"] == 25
    assert state["task"]["predicates"] == {"profitable": True}
    assert next(m for m in reversed(calls[1][0]["messages"]) if m["role"] == "user")["content"] == message
    for call, _ in calls[1:4]:
        assert call["tool_choice"] == "auto" and len(call["tools"]) == len(AGENTIC_TOOLS_SCHEMA)
    synthesis = calls[-1][0]
    assert "tools" not in synthesis
    sent_results = [m["tool_call_id"] for m in synthesis["messages"] if m["role"] == "tool"]
    assert sent_results == ["news-1", "news-2", "news-3"]
    assert all(f"TEST{i}" in json.dumps(synthesis, ensure_ascii=False) for i in (1, 2, 3))
    measures = done["usage"]["context_budget_v1"]["attempts"]
    assert [r["phase"] for r in measures] == ["task_resolution", "plan_primary", "plan_primary", "plan_primary", "synthesis"]
    assert [r["wire_bytes"] for r in measures] == [size for _, size in calls]
    assert "resolver_prior_task" in measures[0]["components_chars_bytes"]


def test_synthesis_catalog_compatibility_is_one_noncalling_retry(monkeypatch):
    events, calls, dispatches, _, _ = replay_conversation(monkeypatch, compatibility_rejection=True)
    assert len(calls) == 6 and len(dispatches) == 3
    assert "tools" not in calls[4][0]
    assert calls[5][0]["tool_choice"] == "none"
    assert [m for m in calls[4][0]["messages"] if m["role"] == "tool"] == [
        m for m in calls[5][0]["messages"] if m["role"] == "tool"]
    done = next(e for e in events if e.get("type") == "done")
    assert done["usage"]["llm_rounds"] == 5
    assert [r["status"] for r in done["usage"]["context_budget_v1"]["attempts"]][-2:] == [400, 200]


def test_dsml_evidence_retry_uses_newly_executed_result(monkeypatch):
    events, calls, dispatches, _, _ = replay_conversation(monkeypatch, evidence_retry=True)
    assert len(calls) == 6 and len(dispatches) == 4
    assert "tools" not in calls[5][0]
    assert not any(m.get("tool_call_id") == "extra-fresh" for m in calls[4][0]["messages"])
    extra = next(m for m in calls[5][0]["messages"] if m.get("tool_call_id") == "extra-fresh")
    assert "FRESH" in extra["content"]
    done = next(e for e in events if e.get("type") == "done")
    assert done["usage"]["context_budget_v1"]["attempts"][-1]["phase"] == "synthesis_evidence_retry"



def test_utf8_transport_preserves_the_actual_prompt_headers_and_binary_free_evidence():
    payload = {
        "model": "deepseek-chat",
        "messages": [
            {"role": "system", "content": "دليل مؤرخ 📈، السعر ١٧٫٨"},
            {"role": "user", "content": "حلل محفظتي \"بالتفصيل\"\nوقارن الأسعار"},
            {"role": "assistant", "content": None, "tool_calls": [_tool_call("x1", "get_stock", {"symbols": ["FWRY"]})]},
            {"role": "tool", "content": '{"date":"2026-12-29","price":17.8,"source":"البورصة"}', "tool_call_id": "x1"},
        ],
        "tool_choice": "auto", "max_tokens": 4096, "temperature": 0.2,
    }
    original = deepcopy(payload)
    raw = []

    def record(request):
        raw.append(request)
        return httpx.Response(200, json={"usage": {"prompt_tokens": 161}})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(record)) as client:
            meter = PromptRequestMetrics()
            headers = {"Authorization": "Bearer fixture", "Accept": "application/json"}
            await client.post("https://fixture.invalid", headers=headers, json=payload)
            await meter.client(client, "plan_primary").post("https://fixture.invalid", headers=headers, json=payload)
            return meter

    meter = asyncio.run(run())
    assert json.loads(raw[0].content) == json.loads(raw[1].content) == payload == original
    assert raw[1].headers["authorization"] == raw[0].headers["authorization"] == "Bearer fixture"
    assert raw[1].headers["content-type"] == raw[0].headers["content-type"] == "application/json"
    assert raw[1].headers["accept"] == raw[0].headers["accept"] == "application/json"
    assert len(raw[1].content) <= len(raw[0].content)  # newer HTTPX already uses this encoding
    assert "دليل مؤرخ 📈".encode() in raw[1].content
    assert meter.attempts[0]["wire_bytes"] == len(raw[1].content)
    assert meter.attempts[0]["prompt_tokens"] == 161


def test_history_keeps_latest_followup_and_bounds_real_omissions():
    end = "المطلوب التالي: متوسط 25 جلسة بعد تصحيح الرمز"
    near_cap = "تفاصيل المحفظة: " + ("ص" * 3900) + end
    assert pipeline._compact_history_content(near_cap, is_recent=True, is_latest_turn=True) == near_cap
    too_long = "FWRY: أصل التقرير\n" + ("ص" * 20000) + end
    compact = pipeline._compact_history_content(too_long, is_recent=True, is_latest_turn=True)
    assert compact.startswith("FWRY:") and compact.endswith(end)
    assert len(compact) < 4600
    assert "ملخص سياق داخلي" in compact
    older = pipeline._compact_history_content(too_long, is_recent=False)
    assert older.startswith("FWRY:") and older.endswith(end)
    assert len(older) <= 400
