"""Lossless tool-catalog projection and content-free DeepSeek request measurements."""

from __future__ import annotations

import json
import time
from typing import Any

from httpx import AsyncClient as _HttpxAsyncClient, Headers

from api.agentic_chat.tools_schema import _FOLLOWUP_PARAM_SCHEMA, _MARKET_PARAM_SCHEMA


_SHARED_PARAMETERS = {
    "market": _MARKET_PARAM_SCHEMA,
    "is_contextual_followup": _FOLLOWUP_PARAM_SCHEMA,
}
_MAX_MEASURED_ATTEMPTS = 16
_ANSWER_ONLY = {
    "role": "system",
    "content": (
        "This is the final answer pass. Do not call or propose tools or emit tool-call markup. "
        "Use the supplied tool results, user request and applicable instructions. "
        "If required evidence is missing, state that limitation instead of inventing it."
    ),
}


def compact_tool_request(payload: dict[str, Any]) -> dict[str, Any]:
    """Move repeated *exact* parameter descriptions into one shared instruction.

    All callable functions, argument shapes, enums, requirements and bespoke
    descriptions remain intact. Only known duplicate prose is moved; the
    request's original system message, evidence and user text are untouched.
    """
    tools = payload.get("tools")
    if not tools:
        return payload

    counts = {
        name: sum(tool.get("function", {}).get("parameters", {}).get("properties", {}).get(name) == definition
                  for tool in tools)
        for name, definition in _SHARED_PARAMETERS.items()
    }
    shared: dict[str, str] = {}
    projected = []
    for tool in tools:
        fn = tool.get("function", {})
        params = fn.get("parameters", {})
        props = params.get("properties", {})
        overrides = {}
        for name, definition in _SHARED_PARAMETERS.items():
            if counts[name] >= 2 and props.get(name) == definition:
                shared[name] = definition["description"]
                overrides[name] = {
                    **definition, "description": f"See shared {name} rule.",
                }
        if overrides:
            tool = {**tool, "function": {
                **fn, "parameters": {**params, "properties": {**props, **overrides}},
            }}
        projected.append(tool)

    if not shared:
        return payload
    instructions = {
        "role": "system",
        "content": "Shared tool parameter rules (apply when the parameter is present):\n"
        + "\n".join(f"{name}: {rule}" for name, rule in shared.items()),
    }
    messages = payload["messages"]
    return {**payload, "tools": projected, "messages": [*messages[:1], instructions, *messages[1:]]}


def answer_only_request(
    payload: dict[str, Any], *, compatibility_tools: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Keep paired assistant/tool messages; don't advertise more executable tools."""
    request = {key: value for key, value in payload.items() if key not in {"tools", "tool_choice"}}
    request["messages"] = [*payload["messages"], _ANSWER_ONLY]
    if compatibility_tools:
        request["tools"] = compatibility_tools
        request["tool_choice"] = "none"
        return compact_tool_request(request)
    return request


def needs_tool_history_catalog(response: Any) -> bool:
    """A narrowly bounded fallback for provider validation of earlier tool messages."""
    if response.status_code not in (400, 422):
        return False
    try:
        body = response.json()
        message = str(body.get("error", {}).get("message") or "").casefold()[:1000]
    except (ValueError, TypeError, AttributeError):
        return False
    return (
        ("tools" in message or "tool catalog" in message)
        and any(term in message for term in ("must be provided", "tools is required", "tools are required", "missing tools"))
        and any(term in message for term in ("tool call", "tool_call", "tool message"))
    )


def _size(value: Any) -> tuple[int, int]:
    serialized = value if isinstance(value, str) else json.dumps(
        value, ensure_ascii=False, separators=(",", ":"))
    return len(serialized), len(serialized.encode("utf-8"))


def _components(payload: dict[str, Any], phase: str) -> dict[str, list[int]]:
    result: dict[str, list[int]] = {}

    def add(component: str, value: Any) -> None:
        chars, size = _size(value)
        totals = result.setdefault(component, [0, 0])
        totals[0] += chars
        totals[1] += size

    if payload.get("tools"):
        add("tool_schema", payload["tools"])
    messages = payload.get("messages", [])
    latest_user = next((idx for idx in range(len(messages) - 1, -1, -1)
                        if messages[idx].get("role") == "user"), -1)
    if phase == "task_resolution" and 0 <= latest_user:
        # These keys are fixed by our own resolver, not the client or model.
        context = json.loads(messages[latest_user]["content"])
        for key in ("history", "latest", "prior_task", "current_directory_matches"):
            if key in context:
                add("resolver_" + key, context[key])
    for idx, message in enumerate(messages):
        role = message.get("role")
        content = message.get("content")
        if role == "user":
            if phase == "task_resolution" and idx == latest_user:
                continue  # counted separately by component above
            component = "current_user" if idx == latest_user else "chat_history"
        elif role == "tool":
            component = "tool_results"
        elif role == "assistant":
            component = "assistant_tool_calls" if message.get("tool_calls") else "chat_history"
            if message.get("tool_calls"):
                add(component, message["tool_calls"])
        elif role == "system" and idx == 0:
            component = ("review_input" if phase == "completion_review" else
                         "resolver_rules" if phase == "task_resolution" else "static_system_prompt")
        elif role == "system" and isinstance(content, str) and content.startswith((
            "Owner-scoped session context", "Resolved user task.", "Session memory:",
        )):
            component = "saved_or_resolved_context"
        else:
            component = "other_system_context"
        if content is not None:
            add(component, content)
    return result


async def _post_json(client: Any, url: str, payload: dict[str, Any], **kwargs: Any) -> Any:
    """Serialize the same JSON values without the older HTTPX ASCII expansion.

    Older HTTPX encodes Arabic characters as six-byte escapes.  UTF-8 saves
    transport bytes only; provider-visible instructions and usage are unchanged.
    Lightweight provider doubles/adapters keep their usual json= contract.
    """
    if not isinstance(client, _HttpxAsyncClient):
        return await client.post(url, json=payload, **kwargs)
    try:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (UnicodeEncodeError, ValueError):
        # Keep the stock client's behavior for values it may reject or escape.
        return await client.post(url, json=payload, **kwargs)

    headers = Headers(kwargs.pop("headers", None))
    if "content-type" not in headers:
        headers["Content-Type"] = "application/json"
    return await client.post(url, content=body, headers=headers, **kwargs)


class PromptRequestMetrics:
    """Keep bounded, content-free attempt metadata without changing usage accounting."""

    def __init__(self) -> None:
        self.attempts: list[dict[str, Any]] = []
        self.omitted_attempts = 0

    def client(self, client: Any, phase: str) -> Any:
        metrics = self

        class MeasuredClient:
            async def post(self, url: str, *, json: dict[str, Any], **kwargs: Any) -> Any:
                if len(metrics.attempts) >= _MAX_MEASURED_ATTEMPTS:
                    metrics.omitted_attempts += 1
                    return await _post_json(client, url, json, **kwargs)
                started = time.monotonic()
                response = None
                try:
                    response = await _post_json(client, url, json, **kwargs)
                    return response
                finally:
                    elapsed_ms = round((time.monotonic() - started) * 1000)
                    try:
                        row: dict[str, Any] = {"phase": phase, "http_ms": elapsed_ms,
                                               "status": getattr(response, "status_code", None)}
                        if response is not None and response.status_code == 200:
                            usage = response.json().get("usage")
                            if isinstance(usage, dict):
                                for name in ("prompt_tokens", "completion_tokens", "prompt_cache_hit_tokens"):
                                    if type(usage.get(name)) is int and usage[name] >= 0:
                                        row[name] = usage[name]
                        request = getattr(response, "request", None)
                        wire = getattr(request, "content", None)
                        if isinstance(wire, bytes):
                            row["wire_bytes"] = len(wire)
                        row["components_chars_bytes"] = _components(json, phase)
                        metrics.attempts.append(row)
                    except (ValueError, TypeError, AttributeError, RuntimeError):
                        # Metrics must not fail or retry the customer turn.
                        metrics.attempts.append({"phase": phase, "http_ms": elapsed_ms,
                                                 "measurement_unavailable": True})

        return MeasuredClient()
