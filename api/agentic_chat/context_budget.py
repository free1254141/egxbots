"""Lossless tool-catalog projection and content-free DeepSeek request measurements."""

from __future__ import annotations

import json
import math
import time
from uuid import uuid4
from typing import Any

from httpx import AsyncClient as _HttpxAsyncClient, Headers

from api.agentic_chat.tools_schema import _FOLLOWUP_PARAM_SCHEMA, _MARKET_PARAM_SCHEMA


_SHARED_PARAMETERS = {
    "market": _MARKET_PARAM_SCHEMA,
    "is_contextual_followup": _FOLLOWUP_PARAM_SCHEMA,
}
_MAX_MEASURED_ATTEMPTS = 16

# Hard ceiling on planner/tool rounds in one customer turn. The base budget
# is 3 rounds (plan+tools, draft, repair); completion/review/history
# extensions may complete one repair path (tool round + synthesis) but
# never chain into a second extension cycle.
HARD_MAX_ROUNDS = 5
# Per-tool-result character budget for the model context. Results above it
# are compacted (long prose trimmed, long lists capped with an explicit
# marker) instead of being resent whole on every later round.
TOOL_RESULT_CHAR_BUDGET = 30_000


def extend_round_budget(current: int, round_count: int, extra: int) -> int:
    """Extend the round budget without ever exceeding the hard ceiling."""
    return min(HARD_MAX_ROUNDS, max(current, round_count + extra))


def _trim_for_budget(value: Any, *, depth: int = 0) -> Any:
    if isinstance(value, str):
        return value if len(value) <= 1500 else value[:1500] + "…[trimmed for context budget]"
    if isinstance(value, list):
        cap = 25 if depth <= 1 else 10
        trimmed = [_trim_for_budget(item, depth=depth + 1) for item in value[:cap]]
        if len(value) > cap:
            trimmed.append({"_context_budget_note": f"{len(value) - cap} more items omitted from model context"})
        return trimmed
    if isinstance(value, dict):
        return {key: _trim_for_budget(item, depth=depth + 1) for key, item in value.items()}
    return value


def budget_tool_result_content(content: str, *, limit: int = TOOL_RESULT_CHAR_BUDGET) -> str:
    """Compact an oversized serialized tool result; small results pass through.

    Numeric/symbol evidence fields are preserved; only long prose and long
    lists shrink, and every omission is marked so the model never treats a
    capped list as complete.
    """
    if len(content) <= limit:
        return content
    try:
        parsed = json.loads(content)
    except (ValueError, TypeError):
        return content[:limit] + "…[trimmed for context budget]"
    trimmed = _trim_for_budget(parsed)
    out = json.dumps(trimmed, ensure_ascii=False, separators=(",", ":"))
    if len(out) > limit:
        out = json.dumps(_trim_for_budget(parsed, depth=2), ensure_ascii=False, separators=(",", ":"))
    return out if len(out) <= limit else out[:limit] + "…[trimmed for context budget]"


def dedupe_exact_read_calls(
    prepared_calls: list[tuple[int, str, dict[str, Any]]],
) -> tuple[list[tuple[int, str, dict[str, Any]]], dict[int, dict[str, Any]]]:
    """Collapse exact duplicate read-only calls within one round.

    The first call executes; later identical reads (same tool, same
    arguments) get a short-circuit note pointing at it, so the evidence is
    fetched and resent once. Mutations are never deduplicated.
    """
    seen: dict[tuple[str, str], int] = {}
    active: list[tuple[int, str, dict[str, Any]]] = []
    short_circuits: dict[int, dict[str, Any]] = {}
    for idx, name, args in prepared_calls:
        if not name.startswith(("get_", "search_", "calculate_")):
            active.append((idx, name, args))
            continue
        key = (name, json.dumps(args, sort_keys=True, ensure_ascii=False, separators=(",", ":")))
        if key in seen:
            short_circuits[idx] = {
                "status": "duplicate_read_in_round",
                "note": "Identical read already executed in this round; use that result.",
            }
        else:
            seen[key] = idx
            active.append((idx, name, args))
    return active, short_circuits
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


# Scope direct review proposals to public, side-effect-free directory/quote reads.
# A missing or unsupported plan is never a reason to suppress regular planning.
_REVIEW_READ_NAMES = frozenset({"get_stock", "get_stock_levels", "search_stocks"})
_MEMO_READ_NAMES = frozenset({"get_stock", "get_stock_levels"})
_MEMO_NUMERIC_FIELDS = frozenset({
    "close", "support_1", "support_2", "resistance_1", "resistance_2",
    "stop_loss", "target_1", "target_2", "entry_zone_low", "entry_zone_high",
    "rsi_14", "r_vol", "ema_50", "ema_200",
    "change_pct", "fair_value", "valuation_upside_pct", "fund_score",
})
_REVIEW_READ_TTL = 30.0
# Shortcut only established codes; an explicitly different/new exchange is left
# to the full planner and the normal runtime registry, never coerced to EGX.
_REVIEW_MARKETS = frozenset({"EGX", "TASI", "TADAWUL", "QSE", "DFM", "ADX", "KSE", "MSX", "BHB"})


def rejects_direct_review_history(response: Any) -> bool:
    """A bounded compatibility fallback, not a retry on generic 4xx/payments."""
    if response.status_code not in (400, 422):
        return False
    try:
        error = str(response.json().get("error", {}).get("message") or "").casefold()[:1000]
    except (ValueError, TypeError, AttributeError):
        return False
    return needs_tool_history_catalog(response) or (
        any(term in error for term in ("tool_call_id", "tool call id", "tool-call id", "tool call history"))
        and any(term in error for term in ("invalid", "unsupported", "unknown", "rejected", "mismatch"))
    )


def review_read_catalog(active_schema: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Give the reviewer the actual small allowed argument contracts."""
    return [tool["function"] for tool in active_schema
            if tool.get("type") == "function"
            and tool.get("function", {}).get("name") in _REVIEW_READ_NAMES]


def _matches_read_schema(value: Any, schema: dict[str, Any]) -> bool:
    """Strict subset of JSON Schema for the three live read contracts.

    Unknown schema keywords or types fail back to the normal planner rather
    than guessing what an expanded tool contract means.
    """
    if not set(schema) <= {"type", "description", "enum", "properties", "required", "items"}:
        return False
    kind = schema.get("type")
    if kind == "object":
        props = schema.get("properties", {})
        return (type(value) is dict and set(schema.get("required", [])) <= set(value)
                and set(value) <= set(props)
                and all(_matches_read_schema(v, props[k]) for k, v in value.items()))
    if kind == "array":
        return (type(value) is list and 1 <= len(value) <= 25
                and all(_matches_read_schema(v, schema.get("items", {})) for v in value))
    if kind == "string":
        ok = type(value) is str and 0 < len(value) <= 160 and bool(value.strip())
    elif kind == "boolean":
        ok = type(value) is bool
    else:
        return False
    return ok and ("enum" not in schema or value in schema["enum"])


def validated_review_read_plan(verdict: Any, active_schema: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Translate an explicit complete *model* read plan, never infer intent.

    All suggested calls must be supported, in the currently entitled schema,
    and fully validated. Mixed, incomplete, unknown or malformed proposals
    go back to the existing primary planner. No write or portfolio operation
    is accepted here, even if the reviewer returns it.
    """
    if not isinstance(verdict, dict) or verdict.get("requires_tools") is not True:
        return []
    proposed, requested = verdict.get("read_calls"), verdict.get("tool_names")
    if (type(proposed) is not list or not 1 <= len(proposed) <= 4
            or type(requested) is not list or not requested
            or not all(type(name) is str for name in requested)):
        return []
    catalog = {fn["name"]: fn for fn in review_read_catalog(active_schema)}
    output, seen = [], set()
    for call in proposed:
        if (type(call) is not dict or not {"name", "arguments"} <= set(call)
                or not set(call) <= {"name", "arguments", "required_fields", "fresh_read"}):
            return []
        name, args = call["name"], call["arguments"]
        if type(name) is not str or name not in catalog or not _matches_read_schema(args, catalog[name]["parameters"]):
            return []
        if "market" in args and args["market"] not in _REVIEW_MARKETS:
            return []
        fields, fresh = call.get("required_fields", []), call.get("fresh_read", True)
        if (type(fields) is not list or len(fields) > 16
                or any(type(field) is not str or not field or len(field) > 64 for field in fields)
                or type(fresh) is not bool):
            return []
        packed = json.dumps(args, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        sig = (name, packed)
        if len(packed) > 4000 or sig in seen:
            return []
        seen.add(sig)
        output.append({
            "id": "call_review_" + uuid4().hex,
            "type": "function",
            "function": {"name": name, "arguments": packed},
            "required_fields": fields,
            "fresh_read": fresh,
        })
    if set(requested) != {item["function"]["name"] for item in output}:
        return []
    return output


class TurnReadReceipts:
    """Bounded same-turn metadata; the original validated tool evidence stays in context.

    A reviewer may reuse exact prior arguments only when it explicitly asks
    for existing numeric fields, not a fresh observation. Failed, incomplete,
    expired or different-market reads can always execute again. Never caches
    account or mutation tools and never survives the current customer turn.
    """
    def __init__(self) -> None:
        self.receipts: list[dict[str, Any]] = []
        self._memo: dict[tuple[str, str, str], tuple[float, str, frozenset[str]]] = {}

    @staticmethod
    def _key(name: str, args: dict[str, Any], market: str) -> tuple[str, str, str]:
        return name, market, json.dumps(args, sort_keys=True, ensure_ascii=False, separators=(",", ":"))

    def record(self, name: str, args: dict[str, Any], market: str, result: Any, call_id: Any) -> None:
        if name not in _REVIEW_READ_NAMES or type(args) is not dict:
            return
        if len(self.receipts) >= 16:
            return
        if not isinstance(result, dict):
            return
        packed = json.dumps(args, ensure_ascii=False, separators=(",", ":"))
        if len(packed) > 1200:
            return
        status = str(result.get("status") or "unknown")[:80]
        rows = result.get("stocks" if name == "get_stock" else "levels" if name == "get_stock_levels" else "matches")
        rows = rows if isinstance(rows, list) else []
        row_symbols = [str(row.get("symbol"))[:40] for row in rows[:25]
                       if isinstance(row, dict) and row.get("symbol")]
        self.receipts.append({"tool": name, "args": args.copy(), "default_market": market,
                              "status": status, "returned_symbols": row_symbols,
                              "rows": len(rows), "warnings_present": bool(result.get("warnings")),
                              "suggested_matches_present": bool(result.get("suggested_matches"))})
        if (name not in _MEMO_READ_NAMES or status != "success" or not rows
                or result.get("warnings") or result.get("suggested_matches")
                or type(call_id) is not str or not call_id):
            return
        requested = args.get("symbols")
        if (not isinstance(requested, list) or not 1 <= len(requested) == len(rows) <= 25
                or any(type(sym) is not str for sym in requested)
                or len(set(requested)) != len(rows)
                or set(requested) != set(row_symbols)):
            # Ambiguous aliases, merged or partial results remain re-readable.
            return
        available = set(_MEMO_NUMERIC_FIELDS)
        for row in rows:
            if (not isinstance(row, dict) or row.get("status") not in (None, "success", "ok")
                    or not any(row.get(field) for field in ("date", "price_date", "price_as_of", "levels_date"))
                    or row.get("suggested_matches")
                    or type(row.get("close")) not in (int, float) or row["close"] <= 0):
                return
            available.intersection_update(
                key for key in _MEMO_NUMERIC_FIELDS
                if type(row.get(key)) in (int, float) and math.isfinite(row[key])
            )
        if "close" not in available:
            return
        self._memo[self._key(name, args, market)] = (time.monotonic() + _REVIEW_READ_TTL, call_id, frozenset(available))

    def render(self) -> str:
        selected = []
        for receipt in self.receipts:
            trial = json.dumps([*selected, receipt], ensure_ascii=False, separators=(",", ":"))
            if len(trial) > 2000:
                break
            selected.append(receipt)
        return json.dumps({"effective_validated_read_calls": selected,
                           "omitted": len(self.receipts) - len(selected)}, ensure_ascii=False, separators=(",", ":"))

    def reuse(self, name: str, args: dict[str, Any], market: str, plan: dict[str, Any],
              messages: list[dict[str, Any]]) -> dict[str, Any] | None:
        required = plan.get("required_fields")
        if (name not in _MEMO_READ_NAMES or plan.get("fresh_read") is not False
                or not isinstance(required, list) or not required
                or not all(type(field) is str for field in required)):
            return None
        previous = self._memo.get(self._key(name, args, market))
        if not previous:
            return None
        expires, call_id, available = previous
        if (time.monotonic() >= expires or not set(required) <= available
                or not any(m.get("role") == "tool" and m.get("tool_call_id") == call_id for m in messages)):
            return None
        return {
            "status": "already_included_in_verified_read",
            "source_tool_call_id": call_id,
            "note": "The exact same validated same-turn read and required numeric fields are already in that tool result. Use that original dated evidence; this is not a later observation.",
        }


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
                                for name in ("prompt_tokens", "completion_tokens", "prompt_cache_hit_tokens", "prompt_cache_miss_tokens"):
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
