"""
api/agentic_chat/router.py
FastAPI router for the parallel Python Agentic Chatbot backend.
Supports streaming SSE (text/event-stream), authenticated quota checks,
session persistence, and non-blocking async execution.
"""

import asyncio
from datetime import datetime, timezone, timedelta
import hashlib
import json
import logging
import os
import sys
import time
from typing import List, Dict, Any, Optional

from fastapi import APIRouter, Request, Header
from fastapi.responses import StreamingResponse, JSONResponse
from pydantic import BaseModel, Field

from api.agentic_chat.pipeline import run_agentic_chat_stream, _build_tools_stage_label
from api.agentic_chat.session_memory import new_session_state, validate_session_state, serialize_session_state
from api.agentic_chat.vision import prepare_image_data_url
from api.agentic_chat.tools_execution import _normalize_market_code, _ui_market_label
from api.agentic_chat.auth_guard import (
    extract_jwt_token,
    get_authenticated_user,
    check_and_consume_quota,
    get_user_chat_quota,
    sanitize_user_input,
)
from api.stock_ai import _init_supabase, supabase
from api.plan_limits import has_chat_pro_user, is_pro_user

logger = logging.getLogger("agentic_chat")
router = APIRouter(prefix="", tags=["agentic_chat"])


@router.get("/goals")
async def list_user_goals(request: Request):
    from api.agentic_chat.goals import manage_goal
    from api.agentic_chat.tools_execution import _get_sb
    account = get_authenticated_user(request)
    if not account or not account.get("id"):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    result = await asyncio.to_thread(manage_goal, _get_sb(), account["id"], "list")
    return JSONResponse(result, headers={"Cache-Control": "private, no-store"})


@router.post("/goals")
async def update_user_goal(request: Request):
    from api.agentic_chat.goals import manage_goal
    from api.agentic_chat.tools_execution import _get_sb
    account = get_authenticated_user(request)
    if not account or not account.get("id"):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)
    payload = await request.json()
    if not isinstance(payload, dict):
        return JSONResponse({"error": "Invalid request"}, status_code=400)
    result = await asyncio.to_thread(
        manage_goal, _get_sb(), account["id"], payload.get("operation", "list"),
        goal_id=payload.get("goal_id"), kind=payload.get("kind"),
        title=payload.get("title"), target=payload.get("target"),
        deadline=payload.get("deadline"),
        plan_summary=payload.get("plan_summary"), reason=payload.get("reason"),
    )
    return JSONResponse(result, status_code=200 if result.get("status") == "success" else 400,
                        headers={"Cache-Control": "private, no-store"})


class ChatMessage(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    message: Optional[str] = ""
    history: Optional[List[Dict[str, Any]]] = Field(default_factory=list)
    images: Optional[List[str]] = Field(default_factory=list)
    model: Optional[str] = "deepseek-chat"
    sessionId: Optional[str] = None
    session_id: Optional[str] = None
    userId: Optional[str] = None
    user_id: Optional[str] = None
    clientMessageId: Optional[str] = None
    client_message_id: Optional[str] = None
    autonomousRecommendations: Optional[bool] = False
    autonomous_recommendations: Optional[bool] = False
    action: Optional[str] = None
    title: Optional[str] = None
    stream: Optional[bool] = True
    market: Optional[str] = None


@router.get("/health")
async def health_check():
    """Health check endpoint for the agentic chat service."""
    return {
        "status": "healthy",
        "service": "agentic_chat",
        "engine": "deepseek-v3",
        "mode": "async-streaming",
        "markets": ["EGX", "TASI"],
    }


_VALID_STAGE_IDS = ("understand", "fetch_data", "quant_verify", "synthesize")
_RAW_STAGE_STATUS_CODES = frozenset({
    "thinking", "vision", "executing_tools", "quant_engine", "generating", "cached",
})


def _default_answer_stages(*, has_images: bool = False) -> List[Dict[str, str]]:
    return [
        {
            "id": "understand",
            "label": "قراءة الصورة وفهم سياق السؤال" if has_images else "فهم السؤال وتحديد السهم والسوق",
            "status": "in_progress",
        },
        {"id": "fetch_data", "label": "جلب البيانات الحية من أدوات السوق", "status": "pending"},
        {"id": "quant_verify", "label": "التحليل الكمي ومحاكاة مونت كارلو وحسم التعارض", "status": "pending"},
        {"id": "synthesize", "label": "صياغة التقرير النهائي ومراجعة الحارس الآلي", "status": "pending"},
    ]


def _resolve_stage_id_from_event(event: Dict[str, Any]) -> Optional[str]:
    sid = event.get("step_id")
    if sid in _VALID_STAGE_IDS:
        return sid
    st = str(event.get("status") or "").strip()
    if st in ("thinking", "vision"):
        return "understand"
    if st in ("executing_tools", "cached"):
        return "fetch_data"
    if st == "quant_engine":
        return "quant_verify"
    if st == "generating":
        return "synthesize"
    return None


def _build_persisted_answer_stages(
    status_events: List[Dict[str, Any]],
    *,
    has_images: bool = False,
    tools_used: Optional[List[str]] = None,
    cached: bool = False,
) -> List[Dict[str, str]]:
    """Replay SSE status events into finalized compact answerStages matching ChatContext.tsx."""
    stages = _default_answer_stages(has_images=has_images)
    for ev in status_events or []:
        if not isinstance(ev, dict):
            continue
        raw_msg = str(ev.get("message") or ev.get("content") or "").strip()
        human_label = raw_msg if (raw_msg and raw_msg not in _RAW_STAGE_STATUS_CODES) else ""
        if str(ev.get("status") or "").strip() == "cached":
            by_id = {s["id"]: s for s in stages}
            defaults = {s["id"]: s for s in _default_answer_stages(has_images=has_images)}
            u = dict(by_id.get("understand") or defaults["understand"])
            f = dict(by_id.get("fetch_data") or defaults["fetch_data"])
            sy = dict(by_id.get("synthesize") or defaults["synthesize"])
            u["status"] = "done"
            f["label"] = human_label or "تم استرجاع التحليل الموثق من الذاكرة"
            f["status"] = "done"
            sy["status"] = "in_progress"
            stages = [u, f, sy]
            continue

        target_id = _resolve_stage_id_from_event(ev)
        if not target_id:
            continue
        target_idx = next((i for i, s in enumerate(stages) if s["id"] == target_id), -1)
        if target_idx < 0:
            prev_map = {s["id"]: s for s in stages}
            stages = [dict(prev_map.get(s["id"], s)) for s in _default_answer_stages(has_images=has_images)]
            target_idx = next((i for i, s in enumerate(stages) if s["id"] == target_id), -1)
        if target_idx < 0:
            continue

        next_stages: List[Dict[str, str]] = []
        for idx, stage in enumerate(stages):
            item = dict(stage)
            if idx < target_idx:
                item["status"] = "done"
            elif idx == target_idx:
                if human_label:
                    item["label"] = human_label
                item["status"] = "in_progress"
            else:
                item["status"] = "pending"
            next_stages.append(item)
        stages = next_stages

    has_tools = isinstance(tools_used, list) and len(tools_used) > 0
    finalized: List[Dict[str, str]] = []
    for s in stages:
        sid = s.get("id")
        if (
            sid in ("understand", "synthesize")
            or s.get("status") in ("done", "in_progress")
            or (has_tools and not cached)
        ):
            label = str(s.get("label") or "").strip()[:180]
            if sid in _VALID_STAGE_IDS and label:
                finalized.append({"id": str(sid), "label": label, "status": "done"})
    return finalized


def _normalize_persisted_answer_stages(raw: Any) -> Optional[List[Dict[str, str]]]:
    if not isinstance(raw, list) or not raw:
        return None
    out: List[Dict[str, str]] = []
    seen = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        sid = str(item.get("id") or "").strip()
        label = str(item.get("label") or "").strip()[:180]
        if sid in _VALID_STAGE_IDS and label and sid not in seen:
            seen.add(sid)
            out.append({"id": sid, "label": label, "status": "done"})
    return out or None


def _extract_message_answer_stages(role: Optional[str], meta: Dict[str, Any]) -> Optional[List[Dict[str, str]]]:
    """Return stored answer_stages from metadata, or reconstruct accurately for historical assistant rows."""
    if role != "assistant" or not isinstance(meta, dict):
        return None
    stored = _normalize_persisted_answer_stages(meta.get("answer_stages") or meta.get("answerStages"))
    if stored:
        return stored
    if not (meta.get("engine") or meta.get("usage") or meta.get("cached") is True or meta.get("latency_ms")):
        return None
    if meta.get("cached") is True:
        return [
            {"id": "understand", "label": "فهم السؤال وتحديد السهم والسوق", "status": "done"},
            {"id": "fetch_data", "label": "تم استرجاع التحليل الموثق من الذاكرة", "status": "done"},
            {"id": "synthesize", "label": "صياغة التقرير النهائي ومراجعة الحارس الآلي", "status": "done"},
        ]
    usage = meta.get("usage") if isinstance(meta.get("usage"), dict) else {}
    tools_used = usage.get("tools_used") if isinstance(usage.get("tools_used"), list) else []
    has_tables = isinstance(meta.get("tables"), list) and len(meta.get("tables")) > 0
    if tools_used or has_tables:
        fetch_label = _build_tools_stage_label(tools_used) if tools_used else "جلب البيانات الحية من أدوات السوق"
        return [
            {"id": "understand", "label": "فهم السؤال وتحديد السهم والسوق", "status": "done"},
            {"id": "fetch_data", "label": fetch_label, "status": "done"},
            {"id": "quant_verify", "label": "تدقيق ومطابقة البيانات المالية والفنية المستخرجة", "status": "done"},
            {"id": "synthesize", "label": "صياغة التقرير النهائي ومراجعة الحارس الآلي", "status": "done"},
        ]
    return [
        {"id": "understand", "label": "فهم السؤال وتحديد السهم والسوق", "status": "done"},
        {"id": "synthesize", "label": "صياغة التقرير النهائي ومراجعة الحارس الآلي", "status": "done"},
    ]


def _merge_history_with_persisted(session_id, user_id, client_history):
    """Restore conversation context from ai_chat_messages and merge with the
    client-supplied history. The client cache can lose a turn (e.g. an
    unpersisted exchange erased by a history sync), which breaks short
    follow-ups like «خليه ١٠». Persisted turns are authoritative order;
    client-only turns (newest, not yet persisted) are appended."""
    client = []
    for item in (client_history or []):
        if isinstance(item, dict) and item.get("content"):
            clean = dict(item)
            clean.pop("_persisted_chat_row", None)
            clean.pop("_chat_state_v1", None)
            client.append(clean)
    if not session_id or not user_id or user_id == "00000000-0000-0000-0000-000000000000":
        return client
    try:
        _init_supabase()
        from api import stock_ai as _sa
        sb = _sa.supabase
        if sb is None:
            return client
        rows = (sb.from_("ai_chat_messages").select("role,content,created_at,chat_state_v1:metadata->chat_state_v1")
                .eq("session_id", session_id).eq("user_id", user_id)
                .order("created_at", desc=True).limit(24).execute()).data or []
        persisted = []
        for row in reversed(rows):
            if not row.get("content") or row.get("role") not in ("user", "assistant"):
                continue
            item = {"role": row.get("role"), "content": row.get("content"), "_persisted_chat_row": True}
            if row.get("role") == "assistant" and isinstance(row.get("chat_state_v1"), dict):
                item["_chat_state_v1"] = validate_session_state(row["chat_state_v1"])
            persisted.append(item)
    except Exception as e:
        logger.warning(f"[agentic_chat] history merge skipped: {e}")
        return client
    if not persisted:
        return client
    seen = {(m["role"], str(m["content"]).strip()) for m in persisted}
    merged = list(persisted)
    for m in client:
        key = (m.get("role"), str(m.get("content") or "").strip())
        if key not in seen:
            merged.append({"role": m.get("role"), "content": m.get("content"), "_persisted_chat_row": False})
            seen.add(key)
    return merged[-24:]


def _load_scoped_portfolio_image_history(session_id: str, user_id: str, history: Any) -> List[Dict[str, Any]]:
    """Use only server-persisted screenshot evidence for this authenticated session."""
    from api.agentic_chat.image_portfolio_evidence import sanitize_portfolio_image_evidence
    clean = []
    for item in history or []:
        if isinstance(item, dict):
            row = dict(item)
            row.pop("portfolioImageEvidence", None)
            row.pop("portfolio_image_evidence", None)
            if isinstance(row.get("metadata"), dict):
                row["metadata"] = {k: v for k, v in row["metadata"].items() if k != "portfolio_image_evidence"}
            clean.append(row)
    if not session_id or not user_id or user_id == "00000000-0000-0000-0000-000000000000":
        return clean
    try:
        _init_supabase()
        from api import stock_ai as _sa
        sb = supabase if supabase is not None else _sa.supabase
        if sb is None:
            return clean
        rows = (sb.from_("ai_chat_messages").select("metadata")
                .eq("session_id", session_id).eq("user_id", user_id).eq("role", "assistant")
                .not_.is_("metadata->portfolio_image_evidence", "null")
                .order("created_at", desc=True).limit(1).execute()).data or []
        for row in rows:
            metadata = row.get("metadata") or {}
            evidence = sanitize_portfolio_image_evidence(metadata.get("portfolio_image_evidence"))
            if evidence:
                clean.append({"role": "assistant", "content": "", "portfolioImageEvidence": evidence})
                break
    except Exception as exc:
        logger.warning("[agentic_chat] Could not restore scoped image evidence: %s", type(exc).__name__)
    return clean


def _load_session_state(session_id: str, user_id: str, recent_history: Any = None) -> Dict[str, Any]:
    """Read the latest versioned state for this owner and session only."""
    for item in reversed(recent_history or []):
        if isinstance(item, dict) and item.get("_persisted_chat_row") is True and isinstance(item.get("_chat_state_v1"), dict):
            return validate_session_state(item["_chat_state_v1"])
    if not session_id or not user_id or user_id == "00000000-0000-0000-0000-000000000000":
        return new_session_state()
    try:
        _init_supabase()
        from api import stock_ai as _sa
        sb = supabase if supabase is not None else _sa.supabase
        if sb is None:
            return new_session_state()
        rows = (sb.from_("ai_chat_messages").select("chat_state_v1:metadata->chat_state_v1")
                .eq("session_id", session_id).eq("user_id", user_id).eq("role", "assistant")
                .not_.is_("metadata->chat_state_v1", "null")
                .order("created_at", desc=True).limit(1).execute()).data or []
        return validate_session_state(rows[0].get("chat_state_v1") if rows and isinstance(rows[0], dict) else None)
    except Exception as exc:
        logger.warning("[agentic_chat] session state restore skipped: %s", type(exc).__name__)
        return new_session_state()


def _persist_message_background(
    session_id: str,
    user_id: Optional[str],
    user_msg: str,
    reply: str,
    latency_ms: int = 0,
    image_url: Optional[str] = None,
    market: str = "EGX",
    cached: bool = False,
    cache_key: Optional[str] = None,
    tables: Optional[List[Any]] = None,
    usage: Optional[Dict[str, Any]] = None,
    guard_warnings: Optional[List[str]] = None,
    answer_stages: Optional[List[Dict[str, Any]]] = None,
    portfolio_image_evidence: Optional[Dict[str, Any]] = None,
    session_state: Optional[Dict[str, Any]] = None,
):
    """Save user and assistant messages to ai_chat_messages in background."""
    if user_id == "00000000-0000-0000-0000-000000000000" or not session_id:
        return
    try:
        _init_supabase()
        now = datetime.now(timezone.utc)
        now_iso = now.isoformat()
        safe_latency = max(int(latency_ms or 0), 0)
        time_diff = safe_latency if safe_latency > 0 else 1000
        user_created_at_iso = (now - timedelta(milliseconds=time_diff)).isoformat()
        title = (user_msg or "محادثة جديدة")[:45].strip()

        # 1. MUST UPSERT SESSION FIRST TO SATISFY FOREIGN KEY CONSTRAINT
        # Revive a previously deleted session whenever a new message arrives, so a
        # chat can never stay hidden from the archive after the user keeps typing.
        session_payload = {
            "id": session_id,
            "title": title,
            "updated_at": now_iso,
            "is_deleted_by_user": False,
            "deleted_at": None,
        }
        if user_id:
            session_payload["user_id"] = user_id

        supabase.from_("ai_chat_sessions").upsert(session_payload, on_conflict="id").execute()

        # 2. NOW INSERT MESSAGES INTO ai_chat_messages
        fb_hash = hashlib.sha256(
            f"web:{session_id}:{(user_msg or '').strip()[:120]}:{(reply or '').strip()[:120]}".encode("utf-8")
        ).hexdigest()[:12]
        feedback_ref = f"web_{fb_hash}"
        meta: Dict[str, Any] = {
            "latency_ms": safe_latency,
            "engine": "deepseek-v3",
            "chat_source": "web_chat",
            "market": market,
            "cached": bool(cached),
            "feedback_ref": feedback_ref,
        }
        if cache_key:
            meta["cache_key"] = cache_key
        safe_state = serialize_session_state(session_state)
        if safe_state["task"] or safe_state["portfolio_snapshot"]:
            meta["chat_state_v1"] = safe_state
        if isinstance(tables, list) and tables:
            meta["tables"] = tables
        if isinstance(usage, dict) and usage:
            meta["usage"] = usage
        if isinstance(portfolio_image_evidence, dict):
            try:
                from api.agentic_chat.image_portfolio_evidence import sanitize_portfolio_image_evidence
                safe_evidence = sanitize_portfolio_image_evidence(portfolio_image_evidence)
                if safe_evidence:
                    meta["portfolio_image_evidence"] = safe_evidence
            except Exception as evidence_error:
                logger.warning("[agentic_chat] Skipped invalid portfolio image evidence: %s", evidence_error)
        if isinstance(guard_warnings, list) and guard_warnings:
            meta["guard_warnings"] = guard_warnings
        clean_stages = _normalize_persisted_answer_stages(answer_stages)
        if clean_stages:
            meta["answer_stages"] = clean_stages
        user_row = {
            "session_id": session_id,
            "user_id": user_id,
            "role": "user",
            "content": user_msg,
            "metadata": {"chat_source": "web_chat", "feedback_ref": feedback_ref},
            "created_at": user_created_at_iso,
        }
        if image_url:
            user_row["image_url"] = image_url

        rows = [
            user_row,
            {
                "session_id": session_id,
                "user_id": user_id,
                "role": "assistant",
                "content": reply,
                "latency_ms": safe_latency,
                "metadata": meta,
                "created_at": now_iso,
            },
        ]
        supabase.from_("ai_chat_messages").insert(rows).execute()
        if not ("pytest" in sys.modules or os.getenv("PYTEST_CURRENT_TEST")):
            try:
                from api.user_satisfaction import detect_and_alert_implicit_frustration
                detect_and_alert_implicit_frustration(
                    user_msg,
                    reply,
                    None,
                    user_id,
                    None,
                    None,
                    session_id,
                    "web_chat",
                )
            except Exception:
                pass
        logger.info(f"[agentic_chat] Successfully persisted session {session_id} and messages with latency_ms={safe_latency}.")
    except Exception as e:
        logger.warning(f"[agentic_chat] Message persistence warning: {e}")


@router.get("")
@router.get("/")
async def get_chat_root(
    request: Request,
    action: Optional[str] = None,
    session_id: Optional[str] = None,
    limit: Optional[int] = None,
    before: Optional[str] = None,
):
    """
    Handle GET /api/ai-chat requests:
    - ?action=sessions
    - ?action=settings
    - ?session_id=...&limit=...&before=...
    """
    try:
        _init_supabase()
    except Exception:
        pass

    auth_user = get_authenticated_user(request)
    user_id = auth_user.get("id") if auth_user else None
    user_is_pro = has_chat_pro_user(user_id, supabase) if user_id else False

    if action == "sessions":
        sessions_list = []
        if user_id:
            try:
                try:
                    sessions_limit = max(1, min(int(limit or 50), 100))
                except (TypeError, ValueError):
                    sessions_limit = 50
                res = (
                    supabase.from_("ai_chat_sessions")
                    .select("id, title, created_at, updated_at")
                    .eq("user_id", user_id)
                    .or_("is_deleted_by_user.is.null,is_deleted_by_user.eq.false")
                    .order("updated_at", desc=True)
                    .limit(sessions_limit)
                    .execute()
                )
                sessions_list = res.data or []
            except Exception as e:
                logger.warning(f"[agentic_chat] Error fetching sessions: {e}")
                sessions_list = []

        autonomous_recommendations = False
        if user_id and user_is_pro:
            try:
                setting = (
                    supabase.from_("user_settings")
                    .select("app_state")
                    .eq("user_id", user_id)
                    .limit(1)
                    .execute()
                )
                app_state = (setting.data or [{}])[0].get("app_state") or {}
                autonomous_recommendations = bool(
                    (app_state.get("chat") or {}).get("autonomous_recommendations", False)
                )
            except Exception as exc:
                logger.warning("[agentic_chat] Could not load autonomous setting: %s", exc)

        _used, remaining, limit = get_user_chat_quota(user_id, user_is_pro)
        return JSONResponse({
            "sessions": sessions_list,
            "remaining_quota": remaining,
            "quota_limit": limit,
            "is_pro": user_is_pro,
            "autonomous_recommendations": autonomous_recommendations,
        })

    if action == "settings":
        _used, remaining, limit = get_user_chat_quota(user_id, user_is_pro)
        custom_rules = None
        if user_id:
            try:
                p_res = supabase.table("profiles").select("custom_ai_rules").eq("id", user_id).limit(1).execute()
                if p_res and p_res.data:
                    custom_rules = p_res.data[0].get("custom_ai_rules")
            except Exception:
                pass
        return JSONResponse({
            "status": "ok",
            "remaining_quota": remaining,
            "quota_limit": limit,
            "is_pro": user_is_pro,
            "unlimited": user_is_pro,
            "custom_ai_rules": custom_rules,
        })

    target_sid = session_id or request.query_params.get("session_id") or request.query_params.get("sessionId")
    if target_sid:
        raw_limit = limit if limit is not None else request.query_params.get("limit")
        page_limit = 50
        if raw_limit is not None:
            try:
                page_limit = max(1, min(int(raw_limit), 50))
            except (TypeError, ValueError):
                page_limit = 50

        raw_before = before if before is not None else request.query_params.get("before")
        before_cursor: Optional[str] = None
        if isinstance(raw_before, str):
            stripped_before = raw_before.strip()
            if stripped_before:
                if stripped_before.isdigit():
                    try:
                        before_cursor = datetime.fromtimestamp(
                            int(stripped_before) / 1000.0, tz=timezone.utc
                        ).isoformat()
                    except Exception:
                        before_cursor = None
                elif "T" in stripped_before or "-" in stripped_before:
                    before_cursor = stripped_before

        messages = []
        has_more = False
        next_before: Optional[str] = None
        if user_id:
            try:
                query = (
                    supabase.from_("ai_chat_messages")
                    .select("id, role, content, image_url, created_at, latency_ms, metadata")
                    .eq("session_id", target_sid)
                    .eq("user_id", user_id)
                )
                if before_cursor:
                    query = query.lt("created_at", before_cursor)
                res = (
                    query
                    .order("created_at", desc=True)
                    .limit(page_limit + 1)
                    .execute()
                )
                raw_rows = res.data or []
                has_more = len(raw_rows) > page_limit
                page_rows = list(reversed(raw_rows[:page_limit]))
                if has_more and page_rows:
                    next_before = page_rows[0].get("created_at")

                for m in page_rows:
                    created_at_val = m.get("created_at")
                    ts = int(time.time() * 1000)
                    if created_at_val:
                        try:
                            ts = int(datetime.fromisoformat(created_at_val.replace("Z", "+00:00")).timestamp() * 1000)
                        except Exception:
                            pass
                    meta = m.get("metadata") if isinstance(m.get("metadata"), dict) else {}
                    msg_tables = meta.get("tables") if isinstance(meta.get("tables"), list) else None
                    msg_answer_stages = _extract_message_answer_stages(m.get("role"), meta)
                    msg_item: Dict[str, Any] = {
                        "id": m.get("id"),
                        "role": m.get("role"),
                        "content": m.get("content", ""),
                        "timestamp": ts,
                        "imageUrl": m.get("image_url"),
                        "latencyMs": m.get("latency_ms"),
                    }
                    if created_at_val:
                        msg_item["createdAt"] = created_at_val
                    if msg_tables:
                        msg_item["tables"] = msg_tables
                    image_evidence = meta.get("portfolio_image_evidence")
                    if isinstance(image_evidence, dict):
                        msg_item["portfolioImageEvidence"] = image_evidence
                    if msg_answer_stages:
                        msg_item["answerStages"] = msg_answer_stages
                    messages.append(msg_item)
            except Exception as e:
                logger.warning(f"[agentic_chat] Error fetching session messages: {e}")
                messages = []
                has_more = False
                next_before = None
        return JSONResponse({
            "history": messages,
            "messages": messages,
            "has_more": has_more,
            "next_before": next_before,
        })

    return JSONResponse({
        "status": "healthy",
        "service": "agentic_chat",
        "engine": "deepseek-v3",
        "mode": "async-streaming",
        "is_pro": user_is_pro,
    })


@router.put("")
@router.put("/")
async def update_session(request: Request):
    """Update session title or custom AI rules: PUT /api/ai-chat (authenticated user only)"""
    try:
        body = await request.json()
        _init_supabase()
        auth_user = get_authenticated_user(request)
        uid = auth_user.get("id") if auth_user else None
        if not uid:
            return JSONResponse({"status": "error", "message": "Unauthorized"}, status_code=401)

        if "custom_ai_rules" in body:
            new_rules = body.get("custom_ai_rules")
            supabase.from_("profiles").update({"custom_ai_rules": new_rules or None}).eq("id", uid).execute()
            return {"status": "ok", "custom_ai_rules": new_rules}

        sid = body.get("session_id") or body.get("sessionId")
        new_title = (body.get("title") or "").strip()
        if sid and new_title:
            supabase.from_("ai_chat_sessions").update({"title": new_title}).eq("id", sid).eq("user_id", uid).execute()
            return {"status": "ok", "updated": sid, "title": new_title}
    except Exception as e:
        logger.warning(f"[agentic_chat] Failed to update session or custom rules: {e}")
        return JSONResponse({"status": "error", "message": str(e)}, status_code=500)
    return {"status": "ok"}
    return {"status": "ok"}


@router.delete("")
@router.delete("/")
async def delete_session(request: Request, session_id: Optional[str] = None):
    """Hide a chat from the user's own archive (SOFT delete only).

    Policy: a user deleting a chat must NEVER remove rows from Supabase. The session
    is flagged ``is_deleted_by_user`` and all messages stay in ``ai_chat_messages`` so
    the team can review them. Permanent removal is an admin-only action performed
    directly from Supabase / the admin purge endpoint.
    """
    try:
        sid = session_id or request.query_params.get("session_id")
        if not sid:
            return JSONResponse({"status": "error", "message": "Missing session_id"}, status_code=400)

        _init_supabase()
        auth_user = get_authenticated_user(request)
        uid = auth_user.get("id") if auth_user else None
        if not uid:
            return JSONResponse({"status": "error", "message": "Unauthorized"}, status_code=401)

        now_iso = datetime.now(timezone.utc).isoformat()
        supabase.from_("ai_chat_sessions").update({
            "is_deleted_by_user": True,
            "deleted_at": now_iso
        }).eq("id", sid).eq("user_id", uid).execute()
        logger.info(f"[agentic_chat] Session {sid} hidden by user {uid}; messages retained for review.")
        return {"status": "ok", "deleted": sid, "success": True, "retained_for_review": True}
    except Exception as e:
        logger.warning(f"[agentic_chat] Session delete error: {e}")
        return JSONResponse({"status": "error", "message": str(e)}, status_code=500)


@router.post("")
@router.post("/")
@router.post("/stream")
async def chat_stream_endpoint(
    request: Request,
    body: Optional[ChatRequest] = None,
    accept: Optional[str] = Header(None),
):
    """
    Main Chatbot endpoint.
    Streams Server-Sent Events (SSE) directly to the client.
    Handles settings updates, input sanitization, JWT auth, and quota reservation.
    """
    # Parse request body safely
    if body is None:
        try:
            raw_body = await request.json()
            body = ChatRequest(**raw_body)
        except Exception:
            body = ChatRequest()

    # Handle settings action
    action = request.query_params.get("action") or body.action
    if action == "settings" or body.action == "update_settings":
        auto_enabled = bool(body.autonomous_recommendations or body.autonomousRecommendations)
        auth_user = get_authenticated_user(request)
        if not auth_user or not auth_user.get("id"):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        try:
            _init_supabase()
            user_id = auth_user["id"]
            if auto_enabled and not has_chat_pro_user(user_id, supabase):
                return JSONResponse({"error": "PRO_REQUIRED"}, status_code=403)
            existing = (
                supabase.from_("user_settings")
                .select("app_state")
                .eq("user_id", user_id)
                .limit(1)
                .execute()
            )
            app_state = dict((existing.data or [{}])[0].get("app_state") or {})
            chat_state = dict(app_state.get("chat") or {})
            chat_state["autonomous_recommendations"] = auto_enabled
            app_state["chat"] = chat_state
            supabase.from_("user_settings").upsert({
                "user_id": user_id,
                "app_state": app_state,
            }, on_conflict="user_id").execute()
        except Exception as exc:
            logger.warning("[agentic_chat] Could not save autonomous setting: %s", exc)
            return JSONResponse({"error": "SETTINGS_SAVE_FAILED"}, status_code=503)
        return JSONResponse({"ok": True, "autonomous_recommendations": auto_enabled})

    # Validate and sanitize input
    raw_user_msg = (body.message or "").strip()
    is_valid, sanitized_msg_or_err = sanitize_user_input(raw_user_msg)
    if not is_valid:
        return JSONResponse(
            status_code=400,
            content={"detail": sanitized_msg_or_err},
        )
    user_msg = sanitized_msg_or_err

    # Extract authenticated user (never blindly trust client body userId in production)
    auth_user = get_authenticated_user(request)
    verified_user_id = auth_user.get("id") if auth_user else None

    # Allow explicit local dev override only when opted in (never trust raw body.user_id in production containers)
    if not verified_user_id:
        dev_override = body.user_id or body.userId
        if dev_override and os.getenv("ALLOW_DEV_USER_ID_OVERRIDE", "").strip().lower() == "true":
            verified_user_id = dev_override

    # If still unauthenticated, return 401 Unauthorized (matching frontend login modal)
    if not verified_user_id:
        return JSONResponse(
            status_code=401,
            content={"detail": "تحتاج إلى تسجيل الدخول لاستخدام المساعد الذكي. سجّل دخولك من زر الحساب أعلى الصفحة ثم أعد إرسال سؤالك."},
        )

    # Check Pro status
    if verified_user_id == "00000000-0000-0000-0000-000000000000":
        user_is_pro = True
    else:
        _init_supabase()
        user_is_pro = has_chat_pro_user(verified_user_id, supabase) if verified_user_id else False

    has_attached_images = any(
        isinstance(img, str) and bool(img.strip())
        for img in (body.images or [])
    )
    if has_attached_images and not user_is_pro:
        return JSONResponse(
            status_code=403,
            content={
                "error": "PRO_REQUIRED",
                "detail": "تحليل صور المحفظة والشارت (Vision AI) متاح لمشتركي باقة الشات الذكي (100 ج.م) أو الباقة الشاملة Pro (150 ج.م).",
            },
        )

    # Check and consume quota
    allowed, remaining_quota, quota_limit, quota_err = check_and_consume_quota(
        verified_user_id,
        user_is_pro,
    )
    if not allowed:
        return JSONResponse(
            status_code=429,
            content={
                "error": "LIMIT_REACHED",
                "limit_type": "monthly",
                "daily_limit": quota_limit,
                "detail": quota_err,
            },
        )

    session_id = body.session_id or body.sessionId or f"sess_{int(time.time() * 1000)}"
    # Server-side evidence is not restricted to the paginated client history.
    scoped_history = await asyncio.to_thread(
        _load_scoped_portfolio_image_history, session_id, verified_user_id,
        await asyncio.to_thread(_merge_history_with_persisted, session_id, verified_user_id, body.history)
    )
    # Client payloads cannot supply state. Restore only from owner-scoped rows.
    session_state = await asyncio.to_thread(_load_session_state, session_id, verified_user_id, scoped_history)
    model = body.model or "deepseek-chat"
    auto_recs = (body.autonomous_recommendations or body.autonomousRecommendations or False) and user_is_pro
    raw_market = (
        body.market
        or request.headers.get("x-egxbots-market")
        or request.query_params.get("market")
    )
    active_market = _ui_market_label(_normalize_market_code(raw_market))

    accept_header = accept if isinstance(accept, str) else (request.headers.get("accept", "") or "")
    wants_streaming = body.stream is not False or "text/event-stream" in accept_header

    # The browser's canvas can silently produce a blank JPEG (or an upload can be
    # truncated in transit). Normalise once here with a real decoder, then use the
    # repaired image everywhere: for vision, for the stored history row (so the
    # bubble can never render white) and for the client echo.
    prepared_images: List[str] = []
    for _raw_img in (body.images or []):
        if not (isinstance(_raw_img, str) and _raw_img.strip()):
            continue
        _prepared, _reason = prepare_image_data_url(_raw_img)
        if _prepared:
            prepared_images.append(_prepared)
        elif _reason == "blank_image":
            logger.warning("[agentic_chat] dropping blank attachment for session %s", session_id)

    primary_image_url = prepared_images[0] if prepared_images else None
    # If every attachment was unusable, hand the raw payloads to the pipeline so it
    # can reply with the deterministic blank/corrupt-image message.
    pipeline_images = prepared_images or [
        img for img in (body.images or []) if isinstance(img, str) and img.strip()
    ]

    if wants_streaming:
        # Wrap generator to intercept final reply and persist messages in background
        async def streaming_wrapper():
            final_reply = ""
            final_tables: List[Any] = []
            portfolio_image_evidence: Optional[Dict[str, Any]] = None
            latency_ms = 0
            was_cached = False
            used_cache_key: Optional[str] = None
            usage_stats: Optional[Dict[str, Any]] = None
            guard_warnings: Optional[List[str]] = None
            status_events: List[Dict[str, Any]] = []
            t_req_start = time.time()
            if prepared_images:
                # Replace the bubble preview with the repaired image the model saw.
                yield f"data: {json.dumps({'type': 'image_urls', 'image_urls': prepared_images}, ensure_ascii=False)}\n\n"
            async for sse_chunk in run_agentic_chat_stream(
                message=user_msg,
                history=scoped_history,
                images=pipeline_images,
                session_id=session_id,
                user_id=verified_user_id,
                model=model,
                autonomous_recommendations=auto_recs,
                is_pro=user_is_pro,
                remaining_quota=remaining_quota,
                quota_limit=quota_limit,
                market=active_market,
                client_message_id=body.clientMessageId or body.client_message_id,
                portfolio_access_token=extract_jwt_token(request),
                session_state=session_state,
            ):
                line = sse_chunk.strip()
                if line.startswith("data:"):
                    data_part = line[5:].strip()
                    if data_part != "[DONE]":
                        try:
                            event = json.loads(data_part)
                            if event.get("type") in ("vision_result", "done"):
                                from api.agentic_chat.image_portfolio_evidence import capture_stream_image_evidence
                                portfolio_image_evidence = capture_stream_image_evidence(event, portfolio_image_evidence, allowed=bool(has_attached_images and session_id and verified_user_id and verified_user_id != "00000000-0000-0000-0000-000000000000"))
                            if event.get("type") == "status":
                                status_events.append(event)
                            elif event.get("type") == "done":
                                final_reply = event.get("reply", "")
                                if isinstance(event.get("tables"), list):
                                    final_tables = event.get("tables") or []
                                latency_ms = event.get("latency_ms") or int((time.time() - t_req_start) * 1000)
                                was_cached = bool(event.get("cached", False))
                                used_cache_key = event.get("cache_key")
                                if isinstance(event.get("usage"), dict):
                                    usage_stats = event.get("usage")
                                if isinstance(event.get("guard_warnings"), list):
                                    guard_warnings = event.get("guard_warnings")
                        except Exception:
                            pass
                yield sse_chunk

            if not latency_ms:
                latency_ms = int((time.time() - t_req_start) * 1000)

            usage_tools = (
                usage_stats.get("tools_used")
                if isinstance(usage_stats, dict) and isinstance(usage_stats.get("tools_used"), list)
                else None
            )
            final_answer_stages = _build_persisted_answer_stages(
                status_events,
                has_images=has_attached_images,
                tools_used=usage_tools,
                cached=was_cached,
            )

            # Persist after stream completes (skip for benchmark load tests)
            if session_id and verified_user_id != "00000000-0000-0000-0000-000000000000":
                if not final_reply:
                    final_reply = "تعذّر إكمال الرد السابق؛ أعد صياغة الطلب وسأنفّذه."
                asyncio.create_task(
                    asyncio.to_thread(
                        _persist_message_background,
                        session_id=session_id,
                        user_id=verified_user_id,
                        user_msg=user_msg,
                        reply=final_reply,
                        latency_ms=latency_ms,
                        image_url=primary_image_url,
                        market=active_market,
                        cached=was_cached,
                        cache_key=used_cache_key,
                        tables=final_tables or None,
                        usage=usage_stats,
                        guard_warnings=guard_warnings,
                        answer_stages=final_answer_stages or None,
                        portfolio_image_evidence=portfolio_image_evidence,
                        session_state=session_state,
                    )
                )

        return StreamingResponse(
            streaming_wrapper(),
            media_type="text/event-stream; charset=utf-8",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
                "Access-Control-Allow-Origin": "*",
            },
        )
    else:
        # Non-streaming JSON fallback
        full_reply = ""
        answer_outcome = {}
        received_error = False
        tables = []
        latency_ms = 0
        was_cached = False
        used_cache_key: Optional[str] = None
        usage_stats: Optional[Dict[str, Any]] = None
        guard_warnings: Optional[List[str]] = None
        portfolio_image_evidence: Optional[Dict[str, Any]] = None
        status_events: List[Dict[str, Any]] = []
        t_req_start = time.time()
        async for sse_chunk in run_agentic_chat_stream(
            message=user_msg,
            history=scoped_history,
            images=pipeline_images,
            session_id=session_id,
            user_id=verified_user_id,
            model=model,
            autonomous_recommendations=auto_recs,
            is_pro=user_is_pro,
            remaining_quota=remaining_quota,
            quota_limit=quota_limit,
            market=active_market,
            client_message_id=body.clientMessageId or body.client_message_id,
            portfolio_access_token=extract_jwt_token(request),
            session_state=session_state,
        ):
            line = sse_chunk.strip()
            if line.startswith("data:"):
                data_part = line[5:].strip()
                if data_part != "[DONE]":
                    try:
                        event = json.loads(data_part)
                        if event.get("type") in ("vision_result", "done"):
                            from api.agentic_chat.image_portfolio_evidence import capture_stream_image_evidence
                            portfolio_image_evidence = capture_stream_image_evidence(event, portfolio_image_evidence, allowed=bool(has_attached_images and session_id and verified_user_id and verified_user_id != "00000000-0000-0000-0000-000000000000"))
                        if event.get("type") == "status":
                            status_events.append(event)
                        elif event.get("type") == "error":
                            received_error = True
                        elif event.get("type") == "token":
                            full_reply += event.get("token", "")
                        elif event.get("type") == "done":
                            full_reply = event.get("reply", full_reply)
                            version = event.get("answer_outcome_version")
                            answer_outcome = (
                                {"answer_outcome": "answer", "answer_outcome_version": 1}
                                if event.get("answer_outcome") == "answer" and type(version) is int and version == 1
                                else {}
                            )
                            tables = event.get("tables", [])
                            latency_ms = event.get("latency_ms") or int((time.time() - t_req_start) * 1000)
                            was_cached = bool(event.get("cached", False))
                            used_cache_key = event.get("cache_key")
                            if isinstance(event.get("usage"), dict):
                                usage_stats = event.get("usage")
                            if isinstance(event.get("guard_warnings"), list):
                                guard_warnings = event.get("guard_warnings")
                    except Exception:
                        pass

        if not latency_ms:
            latency_ms = int((time.time() - t_req_start) * 1000)

        usage_tools = (
            usage_stats.get("tools_used")
            if isinstance(usage_stats, dict) and isinstance(usage_stats.get("tools_used"), list)
            else None
        )
        final_answer_stages = _build_persisted_answer_stages(
            status_events,
            has_images=has_attached_images,
            tools_used=usage_tools,
            cached=was_cached,
        )

        if full_reply and session_id and verified_user_id != "00000000-0000-0000-0000-000000000000":
            asyncio.create_task(
                asyncio.to_thread(
                    _persist_message_background,
                    session_id=session_id,
                    user_id=verified_user_id,
                    user_msg=user_msg,
                    reply=full_reply,
                    latency_ms=latency_ms,
                    image_url=primary_image_url,
                    market=active_market,
                    cached=was_cached,
                    cache_key=used_cache_key,
                    tables=tables or None,
                    usage=usage_stats,
                    guard_warnings=guard_warnings,
                    answer_stages=final_answer_stages or None,
                    portfolio_image_evidence=portfolio_image_evidence,
                    session_state=session_state,
                )
            )

        return JSONResponse({
            "reply": full_reply,
            **(answer_outcome if not received_error else {}),
            "session_id": session_id,
            "market": active_market,
            "tables": tables,
            "answer_stages": final_answer_stages,
            "latency_ms": latency_ms,
            "is_pro": user_is_pro,
            "remaining_quota": remaining_quota,
            "quota_limit": quota_limit,
            "cached": was_cached,
            "cache_key": used_cache_key,
            "usage": usage_stats,
            "image_urls": prepared_images,
        })


class ChatFeedbackBody(BaseModel):
    rating: int
    feedback_type: Optional[str] = "nps"
    reason: Optional[str] = Field(default=None, max_length=200)
    comment: Optional[str] = Field(default=None, max_length=1000)
    session_id: Optional[str] = Field(default=None, max_length=120)
    feedback_ref: Optional[str] = Field(default=None, max_length=120)
    user_message: Optional[str] = Field(default=None, max_length=500)
    assistant_snippet: Optional[str] = Field(default=None, max_length=700)


@router.post("/feedback")
async def post_web_chat_feedback(body: ChatFeedbackBody, request: Request):
    """Persist Web Chat rating (1-5 stars / csat thumbs) to public.chat_feedback."""
    try:
        _init_supabase()
    except Exception:
        pass

    auth_user = get_authenticated_user(request)
    verified_user_id = auth_user.get("id") if auth_user else None
    user_name = (
        (auth_user.get("user_metadata") or {}).get("full_name")
        or (auth_user.get("user_metadata") or {}).get("name")
        or auth_user.get("email")
        if auth_user
        else None
    )

    ftype = str(body.feedback_type or "nps").strip().lower()
    if ftype not in {"nps", "csat"}:
        ftype = "nps"
    rating = int(body.rating)
    if ftype == "nps" and not (1 <= rating <= 5):
        return JSONResponse(
            {"detail": "NPS rating must be between 1 and 5"},
            status_code=400,
            headers={"Cache-Control": "private, no-store, max-age=0"},
        )
    if ftype == "csat" and rating not in {-1, 1}:
        return JSONResponse(
            {"detail": "CSAT rating must be -1 or 1"},
            status_code=400,
            headers={"Cache-Control": "private, no-store, max-age=0"},
        )

    clean_sess = (body.session_id or "").strip() or None
    clean_ref = (body.feedback_ref or "").strip() or None
    if not clean_ref and clean_sess:
        h = hashlib.sha256(
            f"web:{clean_sess}:{(body.user_message or '').strip()[:120]}:{(body.assistant_snippet or '').strip()[:120]}".encode("utf-8")
        ).hexdigest()[:12]
        clean_ref = f"web_{h}"

    from api.user_satisfaction import record_chat_feedback
    row_id = record_chat_feedback(
        feedback_type=ftype,
        rating=rating,
        reason=(body.reason or "").strip() or None,
        comment=(body.comment or "").strip() or None,
        user_id=verified_user_id,
        user_name=user_name,
        session_id=clean_sess,
        feedback_ref=clean_ref,
        channel="web_chat",
        user_message=body.user_message,
        assistant_snippet=body.assistant_snippet,
    )
    return JSONResponse(
        {"ok": True, "id": row_id, "feedback_ref": clean_ref},
        headers={"Cache-Control": "private, no-store, max-age=0"},
    )
