"""Admin-only custom Telegram message to one linked user via ARTORO bot.

Reached through the existing same-origin Admin proxy, which supplies
``x-admin-key`` server-side. The bot token stays in the HF environment.
Every send is claimed first in ``bot_states`` under a caller-supplied
idempotency key, so a repeated request can never deliver twice.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import urllib.request
from datetime import datetime, timezone
from typing import Any, Optional
from uuid import UUID

from fastapi import Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

STATE_PREFIX = "admin_telegram_message:"


class SendUserMessageInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: UUID
    text: str = Field(min_length=1, max_length=3900)
    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{7,127}$")


def _send_via_artoro_bot(chat_id: Any, text: str) -> Optional[int]:
    """Plain-text send; returns Telegram message_id or None on failure."""
    token = (os.getenv("ARTORO_AI_BOT") or "").strip()
    if not token or not chat_id:
        return None
    relay = (os.getenv("TELEGRAM_RELAY_URL") or "https://api.telegram.org").strip().rstrip("/")
    bases = [relay, "https://api.telegram.org"] if relay != "https://api.telegram.org" else [relay]
    body = json.dumps(
        {"chat_id": int(chat_id), "text": text, "disable_web_page_preview": True}
    ).encode("utf-8")
    for base in bases:
        try:
            req = urllib.request.Request(
                f"{base}/bot{token}/sendMessage",
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                parsed = json.loads(resp.read().decode("utf-8"))
            if parsed.get("ok"):
                return int((parsed.get("result") or {}).get("message_id") or 0) or None
            return None
        except Exception:
            continue
    return None


def send_admin_user_message(db: Any, payload: SendUserMessageInput, *, sender=_send_via_artoro_bot) -> dict:
    state_id = STATE_PREFIX + payload.idempotency_key
    text_hash = hashlib.sha256(payload.text.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc).isoformat()

    existing = db.table("bot_states").select("bot_id,state").eq("bot_id", state_id).limit(1).execute()
    if existing.data:
        state = existing.data[0].get("state") or {}
        return {
            "status": "already_recorded",
            "recorded_status": state.get("status"),
            "telegram_message_id": state.get("telegram_message_id"),
            "user_id": state.get("user_id"),
        }

    profile = (
        db.table("profiles")
        .select("id,telegram_chat_id")
        .eq("id", str(payload.user_id))
        .limit(1)
        .execute()
    )
    if not profile.data:
        return {"status": "user_not_found"}
    chat_id = profile.data[0].get("telegram_chat_id")
    if not chat_id:
        return {"status": "telegram_not_linked", "user_id": str(payload.user_id)}

    claim = {
        "bot_id": state_id,
        "state": {
            "status": "sending",
            "user_id": str(payload.user_id),
            "text_sha256": text_hash,
            "claimed_at": now,
        },
    }
    try:
        db.table("bot_states").insert(claim).execute()
    except Exception:
        # Primary-key conflict: another request claimed this key first.
        return {"status": "already_recorded", "recorded_status": "sending"}

    message_id = sender(chat_id, payload.text)
    final_state = {
        "status": "sent" if message_id else "failed",
        "user_id": str(payload.user_id),
        "text_sha256": text_hash,
        "claimed_at": now,
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "telegram_message_id": message_id,
    }
    db.table("bot_states").update({"state": final_state}).eq("bot_id", state_id).execute()
    return {
        "status": final_state["status"],
        "telegram_message_id": message_id,
        "user_id": str(payload.user_id),
        "idempotency_key": payload.idempotency_key,
    }


def bind_admin_telegram_message(router):
    @router.post("/telegram/send-user-message")
    def send_user_message(payload: SendUserMessageInput, x_admin_key: str | None = Header(default=None)):
        expected = os.getenv("ADMIN_SECRET_KEY", "").strip()
        if not expected or not x_admin_key or not hmac.compare_digest(x_admin_key.strip(), expected):
            raise HTTPException(status_code=403, detail="Authenticated admin portal required")
        try:
            from api import stock_ai

            stock_ai._init_supabase()
            if not stock_ai.supabase:
                raise RuntimeError("approved project unavailable")
            outcome = send_admin_user_message(stock_ai.supabase, payload)
        except HTTPException:
            raise
        except Exception as exc:
            print(f"[ADMIN_TG_MESSAGE] unavailable ({type(exc).__name__})")
            return JSONResponse(
                {"status": "unavailable"},
                status_code=503,
                headers={"Cache-Control": "private, no-store"},
            )
        code = 200 if outcome.get("status") in {"sent", "already_recorded"} else 409
        return JSONResponse(outcome, status_code=code, headers={"Cache-Control": "private, no-store"})

    return send_user_message
