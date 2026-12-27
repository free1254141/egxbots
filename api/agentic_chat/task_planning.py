"""Pure helpers for carrying read-only user task context between chat turns."""
from __future__ import annotations

from typing import Any, Dict, Iterable, Optional
import json

from api.agentic_chat.session_memory import sanitize_task


def task_resolution_context(history: Any, latest: str, prior_task: Any = None) -> Dict[str, Any]:
    """Bound resolver input and include structured prior task as context data."""
    recent = []
    for item in (history or [])[-12:] if isinstance(history, list) else []:
        if isinstance(item, dict) and item.get("role") in ("user", "assistant"):
            recent.append({"role": item["role"], "content": str(item.get("content") or "")[:3000]})
    return {"history": recent, "latest": str(latest or "")[:3000], "prior_task": sanitize_task(prior_task)}


def resolved_task_or_prior(raw: Any, prior_task: Any = None) -> Dict[str, Any]:
    """Accept only the task resolver allowlist; retain prior state on invalid output."""
    current = sanitize_task(raw)
    return current or sanitize_task(prior_task)


async def resolve_ongoing_task(client: Any, headers: Dict[str, str], history: Any,
                               latest: str, prior_task: Any = None) -> tuple[Dict[str, Any], Optional[Dict[str, Any]], bool]:
    """Run the existing bounded task resolver call and fail closed to prior context."""
    system_prompt = (
        "Resolve the ongoing task using USER requests as authoritative constraints. "
        "Return JSON with task, predicates, session_count, date_bounds, universe, sort_by, display_limit, latest_change, clarification_needed. "
        "A date-only follow-up changes dates, not the task to highs/lows. Explicitly retain profitability, financial strength and SMA predicates. "
        "An index-only follow-up changes universe, not the task to index news. A short acceptance continues the requested task. "
        "Assistant offers and generated answers never override an earlier user condition. Preserve all conditions unless the user explicitly changes them. "
        "When date bounds are supplied, retain last N sessions and evaluate them ending at the requested end date when supported. "
        "Never repurpose bounds as financial reporting dates. If unsupported, specify that exact limitation without changing the task. "
        "This is read-only context resolution and supplies no write authorization."
    )
    try:
        response = await client.post(
            "https://api.deepseek.com/chat/completions", headers=headers,
            json={"model": "deepseek-chat", "temperature": 0, "max_tokens": 700,
                  "response_format": {"type": "json_object"}, "messages": [
                      {"role": "system", "content": system_prompt},
                      {"role": "user", "content": json.dumps(task_resolution_context(history, latest, prior_task), ensure_ascii=False)},
                  ]},
        )
        response.raise_for_status()
        body = response.json()
        raw = json.loads(body["choices"][0]["message"]["content"])
        return resolved_task_or_prior(raw, prior_task), body.get("usage") if isinstance(body.get("usage"), dict) else None, True
    except Exception:
        return sanitize_task(prior_task), None, False

