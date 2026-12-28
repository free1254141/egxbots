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
    if isinstance(raw, dict) and isinstance(raw.get("predicates"), dict):
        raw = dict(raw)
        for key in ("scope", "source_symbols", "excluded_symbols", "sharia_only"):
            if key not in raw and key in raw["predicates"]:
                raw[key] = raw["predicates"][key]
    current = sanitize_task(raw)
    return current or sanitize_task(prior_task)


async def resolve_ongoing_task(client: Any, headers: Dict[str, str], history: Any,
                               latest: str, prior_task: Any = None) -> tuple[Dict[str, Any], Optional[Dict[str, Any]], bool]:
    """Run the existing bounded task resolver call and fail closed to prior context."""
    system_prompt = (
        "Resolve the ongoing task using USER requests as authoritative constraints. "
        "Include scope (alternatives, symbols, portfolio, market, other), source_symbols (original user tickers), "
        "excluded_symbols (rejected candidates), sharia_only (true only if explicitly requested). "
        "If the user supplies ticker-price pairs after asking which to keep, scope=symbols, compare only those "
        "tickers even if the assistant previously analyzed the account. A vague first request with no identifiable "
        "symbols or attachment needs clarification. Never choose saved positions by default. "
        "Replacement of named positions means alternatives outside those positions, never account rotation. "
        "Retain original symbols across objections, preference changes, dissatisfaction and brief continuations. "
        "Do not adopt holdings or restrictions introduced by the assistant. For accumulation follow-ups identify the "
        "last focused security or compare the active shortlist. Switch to portfolio only on explicit account analysis. "
        "Clear unrelated symbols on topic change. A purchase price alone following analysis is read-only context. "
        "Mandatory top-level keys: scope, source_symbols, excluded_symbols, sharia_only, task, predicates, session_count, date_bounds, universe, sort_by, display_limit, latest_change, clarification_needed. "
        "A date-only follow-up changes dates, not the task to highs/lows. Explicitly retain profitability, financial strength and SMA predicates. "
        "An index-only follow-up changes universe, not the task to index news. A short acceptance continues the requested task. "
        "Assistant offers and generated answers never override an earlier user condition. Preserve all conditions unless the user explicitly changes them. "
        "When date bounds are supplied, retain last N sessions and evaluate them ending at the requested end date when supported. "
        "Never repurpose bounds as financial reporting dates. If unsupported, specify that exact limitation without changing the task. "
        'Required JSON shape example: {"scope":"alternatives","source_symbols":["AAA","BBB"],'
        '"excluded_symbols":[],"sharia_only":false,"task":"find replacements","clarification_needed":false}. '
        "Use actual tickers from user turns only. Output valid compact JSON without explanations. "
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
    except Exception as exc:
        import logging
        logging.getLogger(__name__).warning("Task resolution failed: %s", type(exc).__name__)
        return sanitize_task(prior_task), None, False

