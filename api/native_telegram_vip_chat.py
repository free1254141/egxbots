"""
Native Python Telegram VIP Chat Engine for EGX BOTS.
Executes directly on Hugging Face Spaces / Python Backend without invoking Vercel Serverless Functions.
Handles quota verification, pending prompts, and AI chat analysis via direct DeepSeek integration.
"""
import os
import sys
import re
import json
import logging
import hashlib
import time
import asyncio
import threading
import concurrent.futures
import requests
from requests.adapters import HTTPAdapter
try:
    from dotenv import load_dotenv
    _repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    load_dotenv(os.path.join(_repo_root, "web", ".env.local"))
    load_dotenv(os.path.join(_repo_root, ".env"))
except ImportError:
    pass
import urllib.request
import urllib.error
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from typing import Dict, Any, List, Optional

logger = logging.getLogger("native_telegram_vip_chat")
logger.setLevel(logging.INFO)

CAIRO_TZ = ZoneInfo("Africa/Cairo")
ADMIN_TG_IDS = {"5149631436"}

# Persistent HTTP Session for Supabase REST calls (eliminates repeated TLS handshakes)
_SUPABASE_HTTP_SESSION = requests.Session()
_adapter = HTTPAdapter(pool_connections=16, pool_maxsize=32)
_SUPABASE_HTTP_SESSION.mount("https://", _adapter)
_SUPABASE_HTTP_SESSION.mount("http://", _adapter)

# Bounded ThreadPoolExecutor for async execution & background admin logging
_VIP_CHAT_EXECUTOR = concurrent.futures.ThreadPoolExecutor(max_workers=12, thread_name_prefix="vip_chat")

_GREETING_TOKENS = frozenset({
    "start", "help", "hi", "hello", "hey", "مرحبا", "مرحباً", "اهلا", "أهلا", "اهلاً", "أهلاً",
    "اهلين", "أهلين", "السلام عليكم", "سلام", "صباح الخير", "مساء الخير", "هاي", "هلو",
})


_ROTATION_DATA_BLOCK = (
    "فشل تنفيذ أداة optimize_portfolio: لم تُحسب خطة تدوير كاملة: "
    "توجد مراكز بلا سعر موثوق أو بلا تداول كافٍ."
)


def _rotation_data_block_reply(error: Optional[str]) -> Optional[str]:
    if not error or not error.startswith(_ROTATION_DATA_BLOCK):
        return None
    return (
        "🔄 **خطة تدوير المحفظة تحتاج بيانات تنفيذ أحدث**\n\n"
        "فيه مراكز سعرها غير موثوق أو تداولها غير كافٍ لحساب بيع قابل للتنفيذ. "
        "عشان كده ما حسبتش حصيلة بيع للمراكز دي، ولا مشتريات تعتمد عليها.\n\n"
        "بعد تحديث أسعار وسيولة المراكز، نقدر نعيد حساب الخطة. "
        "ولو تحب تراجع المراكز وأوزانها دلوقتي، اطلب «فحص محفظتي»."
    )


def _is_greeting_or_start_query(query: str) -> bool:
    """Return True only for empty, /start, or pure short greetings; real stock questions must not show welcome fallback."""
    clean = re.sub(r"[\s!؟?,،.\u064B-\u065F]+", " ", str(query or "").strip().lower()).strip()
    if not clean or clean in ("/start", "/help"):
        return True
    if clean in _GREETING_TOKENS:
        return True
    words = clean.split()
    return len(words) <= 3 and all(w in _GREETING_TOKENS or w in ("عليكم", "ورحمة", "الله", "يا", "بوت", "أرتورو", "ارتورو") for w in words)

# Short-lived in-memory cache for _resolve_telegram_user (reduces 5 Supabase calls per message to 0 on repeat turns)
_USER_RESOLVE_CACHE: Dict[int, Dict[str, Any]] = {}
_USER_RESOLVE_LOCK = threading.Lock()
_TG_STATE_WRITE_LOCK = threading.Lock()
_USER_CHAT_LOCKS: Dict[str, threading.Lock] = {}
_USER_CHAT_LOCKS_GUARD = threading.Lock()
_USER_CACHE_TTL_SECONDS = 10.0


def _get_user_chat_lock(tg_user_id: Any) -> threading.Lock:
    """Return a per-user lock to serialize overlapping Telegram messages from the same user."""
    key = str(tg_user_id or "anon")
    with _USER_CHAT_LOCKS_GUARD:
        lock = _USER_CHAT_LOCKS.get(key)
        if lock is None:
            if len(_USER_CHAT_LOCKS) >= 2000:
                oldest = next(iter(_USER_CHAT_LOCKS))
                _USER_CHAT_LOCKS.pop(oldest, None)
            lock = threading.Lock()
            _USER_CHAT_LOCKS[key] = lock
        return lock


def _is_pytest() -> bool:
    return bool("pytest" in sys.modules or os.getenv("PYTEST_CURRENT_TEST"))


def deterministic_session_uuid(seed: str) -> str:
    h = hashlib.sha256(seed.encode("utf-8")).hexdigest()
    return f"{h[:8]}-{h[8:12]}-4{h[13:16]}-a{h[17:20]}-{h[20:32]}"


def get_cairo_date_str() -> str:
    return datetime.now(CAIRO_TZ).strftime("%Y-%m-%d")


def _get_supabase_config():
    url = (os.getenv("SUPABASE_URL") or os.getenv("NEXT_PUBLIC_SUPABASE_URL") or "").rstrip("/")
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("NEXT_PUBLIC_SUPABASE_ANON_KEY") or ""
    return url, key


_TRANSIENT_HTTP_STATUSES = frozenset({408, 425, 429, 500, 502, 503, 504})


def _supabase_request(endpoint: str, method: str = "GET", payload: Optional[Dict[str, Any]] = None, timeout: int = 10) -> Optional[Any]:
    url, key = _get_supabase_config()
    if not url or not key:
        return None
    full_url = f"{url}/rest/v1/{endpoint}"
    base_headers = {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    if method == "POST":
        base_headers["Prefer"] = "resolution=merge-duplicates"

    max_attempts = 3
    backoffs = (0.0, 0.0) if _is_pytest() else (0.25, 0.6)
    for attempt in range(max_attempts):
        headers = dict(base_headers)
        if attempt > 0:
            # Force a fresh TCP/TLS connection if an idle keep-alive socket went stale.
            headers["Connection"] = "close"
        try:
            resp = _SUPABASE_HTTP_SESSION.request(
                method=method,
                url=full_url,
                json=payload if payload is not None else None,
                headers=headers,
                timeout=timeout,
            )
            if resp.status_code in _TRANSIENT_HTTP_STATUSES and attempt + 1 < max_attempts:
                logger.warning(
                    f"[NATIVE_VIP_CHAT] {method} {endpoint} transient HTTP {resp.status_code} (attempt {attempt + 1}/{max_attempts}), retrying"
                )
                delay = backoffs[attempt]
                if delay > 0:
                    time.sleep(delay)
                continue
            if resp.status_code >= 400:
                logger.warning(f"[NATIVE_VIP_CHAT] {method} {endpoint} HTTP {resp.status_code}: {resp.text[:200]}")
                return None
            return resp.json() if resp.text and resp.text.strip() else {}
        except requests.RequestException as e:
            if attempt + 1 < max_attempts:
                logger.warning(
                    f"[NATIVE_VIP_CHAT] {method} {endpoint} transient error (attempt {attempt + 1}/{max_attempts}): {e}"
                )
                delay = backoffs[attempt]
                if delay > 0:
                    time.sleep(delay)
                continue
            logger.warning(f"[NATIVE_VIP_CHAT] {method} {endpoint} failed after {max_attempts} attempts: {e}")
            return None
        except Exception as e:
            logger.warning(f"[NATIVE_VIP_CHAT] {method} {endpoint} failed: {e}")
            return None
    return None


def _resolve_telegram_user(telegram_user_id: int, telegram_username: str) -> Dict[str, Any]:
    now_ts = time.time()
    if not _is_pytest():
        with _USER_RESOLVE_LOCK:
            cached = _USER_RESOLVE_CACHE.get(int(telegram_user_id))
            if cached and (now_ts - cached.get("_cached_at", 0.0)) < _USER_CACHE_TTL_SECONDS:
                res_copy = dict(cached)
                res_copy.pop("_cached_at", None)
                return res_copy

    tg_id_str = str(telegram_user_id)
    is_admin = tg_id_str in ADMIN_TG_IDS
    today = get_cairo_date_str()

    raw_state_rows = _supabase_request(f"telegram_vip_chat_state?telegram_user_id=eq.{telegram_user_id}&select=*")
    state_fetch_failed = raw_state_rows is None
    state_rows = raw_state_rows or []
    state_row = state_rows[0] if state_rows else None

    profile_rows = _supabase_request(f"profiles?telegram_chat_id=eq.{tg_id_str}&select=id,display_name,username,custom_ai_rules&limit=10") or []
    invite_rows = _supabase_request(f"pro_telegram_invites?vip_telegram_user_id=eq.{telegram_user_id}&select=user_id&limit=10") or []

    candidate_ids = []
    for r in profile_rows:
        if r.get("id") and r["id"] not in candidate_ids:
            candidate_ids.append(r["id"])

    # Secondary candidates (invite links / cached state) must NOT hijack a website account
    # that is already explicitly bound to a different telegram_chat_id in `profiles`.
    secondary_ids = []
    for r in invite_rows:
        if r.get("user_id") and r["user_id"] not in candidate_ids and r["user_id"] not in secondary_ids:
            secondary_ids.append(r["user_id"])
    if state_row and state_row.get("linked_user_id"):
        sid = state_row["linked_user_id"]
        if sid not in candidate_ids and sid not in secondary_ids:
            secondary_ids.append(sid)

    if secondary_ids:
        sec_filter = ",".join(str(s) for s in secondary_ids)
        sec_profiles = _supabase_request(
            f"profiles?id=in.({sec_filter})&select=id,telegram_chat_id&limit={len(secondary_ids) + 5}"
        ) or []
        bound_other = {
            str(p.get("id"))
            for p in sec_profiles
            if p.get("id") and p.get("telegram_chat_id") and str(p.get("telegram_chat_id")).strip() != tg_id_str
        }
        for sid in secondary_ids:
            if str(sid) in bound_other:
                logger.warning(
                    f"[NATIVE_VIP_CHAT] Blocked cross-account link: tg_user_id={tg_id_str} "
                    f"attempted to bind to user_id={sid} which already belongs to another telegram_chat_id"
                )
                continue
            candidate_ids.append(sid)

    linked_user_id = candidate_ids[0] if candidate_ids else None
    display_name = telegram_username or "المستثمر"
    has_user_rules = False
    if profile_rows:
        display_name = profile_rows[0].get("display_name") or profile_rows[0].get("username") or display_name
        has_user_rules = bool(str(profile_rows[0].get("custom_ai_rules") or "").strip())
    is_pro = is_admin

    if candidate_ids:
        id_filter = ",".join(candidate_ids)
        sub_rows = _supabase_request(f"subscriptions?user_id=in.({id_filter})&status=in.(active,trialing)&select=user_id,plan_id,status,current_period_end&order=current_period_end.desc&limit=5") or []
        if sub_rows:
            from api.perf_utils import has_active_chat_pro
            now_utc = datetime.now(timezone.utc)
            active_pro_subs = [r for r in sub_rows if has_active_chat_pro([r], now_utc)]
            if active_pro_subs:
                active_sub = active_pro_subs[0]
                linked_user_id = active_sub.get("user_id") or linked_user_id
                is_pro = True

    limit = 350 if is_pro else 10
    period = "monthly" if is_pro else "lifetime"
    used = 0
    bonus_left = 0

    if linked_user_id:
        query_filter = (
            f"ai_chatbot_limits?user_id=eq.{linked_user_id}&date=gte.{today[:7]}-01&select=chat_count"
            if is_pro
            else f"ai_chatbot_limits?user_id=eq.{linked_user_id}&select=chat_count"
        )
        quota_rows = _supabase_request(query_filter) or []
        used = sum(int(r.get("chat_count") or 0) for r in quota_rows)
        if not is_pro:
            try:
                from api.agentic_chat.auth_guard import _fetch_bonus_balance
                bonus_left = _fetch_bonus_balance(linked_user_id)
            except Exception:
                bonus_left = 0
    else:
        limit = 350 if is_pro else 10
        period = "monthly" if is_pro else "lifetime"
        if state_row:
            if is_pro:
                if str(state_row.get("quota_date") or "")[:7] == today[:7]:
                    used = int(state_row.get("daily_count") or 0)
            else:
                # Cumulative lifetime limit (10 total) for unlinked Free Telegram users
                used = int(state_row.get("daily_count") or 0)

    remaining = max(0, limit - used) + bonus_left

    resolved = {
        "telegram_user_id": telegram_user_id,
        "telegram_username": telegram_username,
        "linked_user_id": linked_user_id,
        "display_name": display_name,
        "is_pro": is_pro,
        "is_admin": is_admin,
        "has_user_rules": has_user_rules,
        "used": used,
        "limit": limit,
        "remaining": remaining,
        "period": period,
        "state_row": state_row,
        "state_fetch_failed": bool(state_fetch_failed),
        "quota_fetch_failed": bool(state_fetch_failed and not linked_user_id),
    }

    if not _is_pytest() and not resolved.get("quota_fetch_failed") and not resolved.get("state_fetch_failed"):
        with _USER_RESOLVE_LOCK:
            if len(_USER_RESOLVE_CACHE) > 1000:
                _USER_RESOLVE_CACHE.clear()
            cache_entry = dict(resolved)
            cache_entry["_cached_at"] = now_ts
            _USER_RESOLVE_CACHE[int(telegram_user_id)] = cache_entry

    return resolved


def _load_recent_session_history_from_db(session_id: str, limit: int = 10) -> List[Dict[str, Any]]:
    """Hydrate recent chronological turns from ai_chat_messages if telegram_vip_chat_state lacks history."""
    clean_sid = str(session_id or "").strip()
    if not clean_sid:
        return []
    safe_limit = max(2, min(int(limit or 10), 20))
    rows = _supabase_request(
        f"ai_chat_messages?session_id=eq.{clean_sid}&select=role,content,created_at&order=created_at.desc&limit={safe_limit}"
    )
    if not isinstance(rows, list) or not rows:
        return []

    chron = [
        r for r in reversed(rows)
        if isinstance(r, dict)
        and r.get("role") in ("user", "assistant")
        and str(r.get("content") or "").strip()
    ]
    if not chron:
        return []

    try:
        from api.agentic_chat.pipeline import _compact_history_content
    except Exception:
        _compact_history_content = None

    last_idx = len(chron) - 1
    out: List[Dict[str, Any]] = []
    for idx, r in enumerate(chron):
        role = r["role"]
        txt = str(r.get("content") or "").strip()
        if role == "assistant":
            if _compact_history_content is not None:
                try:
                    txt = _compact_history_content(txt, is_recent=True, is_latest_turn=(idx == last_idx))
                except Exception:
                    txt = txt[:4600]
            else:
                txt = txt[:4600]
        entry: Dict[str, Any] = {"role": role, "content": txt}
        if r.get("created_at"):
            entry["created_at"] = r["created_at"]
        out.append(entry)
    return out


def _private_chat_state_from_history(
    history: Any, *, session_id: str, owner_id: str
) -> Optional[Dict[str, Any]]:
    """Return validated private state only from an exactly scoped assistant row."""
    from uuid import UUID
    from api.agentic_chat.session_memory import validate_session_state

    try:
        wanted_session, wanted_owner = str(UUID(str(session_id))), str(UUID(str(owner_id)))
        if UUID(wanted_owner).int == 0:
            return None
    except (TypeError, ValueError):
        return None
    if not isinstance(history, list):
        return None
    for row in reversed(history):
        if not isinstance(row, dict) or row.get("role") != "assistant":
            continue
        if row.get("chatStateSessionId") != wanted_session or row.get("chatStateOwnerId") != wanted_owner:
            continue
        state = row.get("chat_state_v1")
        if isinstance(state, dict):
            return validate_session_state(state)
    return None


_PRIVATE_STATE_READ_FAILED = object()


def _load_private_chat_state_from_db(*, session_id: str, owner_id: str) -> Any:
    """Fallback read for a missing bounded-history anchor; strictly private and owner scoped."""
    from uuid import UUID
    from api.agentic_chat.session_memory import validate_session_state

    try:
        scoped_session, scoped_owner = str(UUID(str(session_id))), str(UUID(str(owner_id)))
        if UUID(scoped_owner).int == 0:
            return None
    except (TypeError, ValueError):
        return None
    try:
        rows = _supabase_request(
            f"ai_chat_messages?session_id=eq.{scoped_session}&user_id=eq.{scoped_owner}"
            "&role=eq.assistant&metadata->>chat_source=eq.telegram_private"
            "&metadata->chat_state_v1=not.is.null&select=metadata&order=created_at.desc&limit=1"
        )
    except Exception:
        return _PRIVATE_STATE_READ_FAILED
    if rows is None:
        return _PRIVATE_STATE_READ_FAILED
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        return None
    metadata = rows[0].get("metadata")
    if not isinstance(metadata, dict) or metadata.get("chat_source") != "telegram_private":
        return None
    state = metadata.get("chat_state_v1")
    return validate_session_state(state) if isinstance(state, dict) else None


def _private_session_state_fields(
    state: Any, *, session_id: str, owner_id: str, successful: bool
) -> Dict[str, Any]:
    """Build scoped persistence fields only after a completed private turn."""
    if not successful or not isinstance(state, dict):
        return {}
    from uuid import UUID
    from api.agentic_chat.session_memory import serialize_session_state

    try:
        scoped_session, scoped_owner = str(UUID(str(session_id))), str(UUID(str(owner_id)))
        if UUID(scoped_owner).int == 0:
            return {}
    except (TypeError, ValueError):
        return {}
    return {
        "chat_state_v1": serialize_session_state(state),
        "chatStateSessionId": scoped_session,
        "chatStateOwnerId": scoped_owner,
    }


def _unconfirmed_chat_reply(error: Optional[str], error_code: Optional[str]) -> str:
    if error_code == "portfolio_authenticated_form_required":
        return (
            "العملية ما اتسجلتش من تليجرام. تسجيل الشراء أو البيع مع تحديث الرصيد "
            "محتاج تسجيل دخول للموقع. افتح [محفظتي](https://egxbots.com/profile#my-portfolio) "
            "وسجّل العملية من هناك لو مش ظاهرة بالفعل."
        )
    if error_code == "portfolio_write_not_confirmed":
        return "ما وصلنيش تأكيد إن الطلب اتسجل بالكامل. راجع المركز ورصيد الكاش من «محفظتي» قبل ما تكرر الطلب."
    known_rotation_error = _rotation_data_block_reply(error)
    if known_rotation_error:
        return known_rotation_error
    return (
        "تعذّر إكمال الطلب. لو كان فيه تسجيل شراء أو بيع أو تعديل للمحفظة، "
        "راجع «محفظتي» قبل ما تكرر الطلب، لأن حالة الحفظ غير مؤكدة."
    )


def handle_native_vip_chat(payload: Dict[str, Any]) -> Dict[str, Any]:
    action = payload.get("action", "chat")
    tg_user_id = payload.get("telegram_user_id")
    user_name = payload.get("telegram_username", "المستثمر")
    chat_source = payload.get("chat_source") or "telegram_topic"
    is_b2b = chat_source == "telegram_b2b"
    allow_recommendations = bool(payload.get("allow_recommendations", False if is_b2b else True))
    bypass_quota = bool(payload.get("bypass_quota")) or (is_b2b and action == "chat")

    if not tg_user_id:
        return {"ok": False, "error": "Missing telegram_user_id"}

    today = get_cairo_date_str()
    if bypass_quota and action == "chat":
        # B2B group requests have already verified and deducted group quota via RPC.
        # Skip the 5 sequential Supabase REST queries for personal user resolution!
        user_info = {
            "telegram_user_id": tg_user_id,
            "telegram_username": user_name,
            "linked_user_id": None,
            "display_name": user_name or "عضو المجموعة",
            "is_pro": True,
            "is_admin": False,
            "used": 0,
            "limit": 999,
            "remaining": 999,
            "period": "daily",
            "state_row": None,
        }
    else:
        if action in ("check_quota", "chat", "set_test_mode"):
            with _USER_RESOLVE_LOCK:
                _USER_RESOLVE_CACHE.pop(int(tg_user_id), None)
        user_info = _resolve_telegram_user(tg_user_id, user_name)

    # 1. Action: check_quota
    if action == "check_quota":
        return {
            "ok": True,
            "linked": bool(user_info["linked_user_id"]),
            "user_id": user_info["linked_user_id"],
            "display_name": user_info["display_name"],
            "is_pro": user_info["is_pro"],
            "used": user_info["used"],
            "limit": user_info["limit"],
            "remaining": user_info["remaining"],
            "period": user_info["period"],
            "pending_prompt": (user_info["state_row"] or {}).get("pending_prompt"),
        }

    # 2. Action: set_pending_prompt
    if action == "set_pending_prompt":
        prompt_mode = payload.get("prompt_mode")
        pending_payload = {"mode": prompt_mode, "expires_at": int(datetime.now().timestamp() * 1000) + 300000} if prompt_mode else None
        state_row = user_info.get("state_row")
        now_pending_iso = datetime.now(timezone.utc).isoformat()

        if not user_info.get("state_fetch_failed"):
            if state_row is not None:
                # Never overwrite daily_count or quota_date from a UI prompt button write.
                _supabase_request(
                    f"telegram_vip_chat_state?telegram_user_id=eq.{tg_user_id}",
                    method="PATCH",
                    payload={
                        "telegram_username": user_name,
                        "pending_prompt": pending_payload,
                        "updated_at": now_pending_iso,
                    },
                )
            else:
                _supabase_request(
                    "telegram_vip_chat_state?on_conflict=telegram_user_id",
                    method="POST",
                    payload={
                        "telegram_user_id": tg_user_id,
                        "telegram_username": user_name,
                        "linked_user_id": user_info["linked_user_id"],
                        "quota_date": today,
                        "daily_count": 0,
                        "pending_prompt": pending_payload,
                        "updated_at": now_pending_iso,
                    },
                )
        with _USER_RESOLVE_LOCK:
            _USER_RESOLVE_CACHE.pop(int(tg_user_id), None)
        return {
            "ok": True,
            "linked": bool(user_info["linked_user_id"]),
            "is_pro": user_info["is_pro"],
            "used": user_info["used"],
            "limit": user_info["limit"],
            "remaining": user_info["remaining"],
            "period": user_info["period"],
            "pending_prompt": pending_payload,
        }

    # 3. Action: chat
    query = (payload.get("message") or "").strip()
    raw_images = payload.get("images") or []
    if isinstance(raw_images, str):
        raw_images = [raw_images]
    images = [img for img in raw_images if img and isinstance(img, str) and img.strip()]
    image_storage_url = payload.get("image_storage_url") or (images[0] if images else None)

    if not query and not images:
        return {"ok": False, "error": "Empty message"}

    audit_user_id = user_info["linked_user_id"] or deterministic_session_uuid(f"tg-user-{tg_user_id}")
    b2b_chat_id = payload.get("telegram_chat_id")
    if chat_source == "telegram_b2b" and b2b_chat_id:
        session_id = deterministic_session_uuid(f"tg-b2b-group-{b2b_chat_id}")
    else:
        session_id = deterministic_session_uuid(f"tg-{chat_source}-{audit_user_id}")
    if chat_source == "telegram_private":
        room_prefix = "🔒 [بوت تليجرام الخاص]"
    elif chat_source == "telegram_b2b":
        room_prefix = "🏢 [مجموعة B2B]"
    else:
        room_prefix = "📢 [تليجرام التوبيك العام]"
    img_tag = "📸 [صورة] " if images else ""
    title_text = query[:24] if query else ("صورة مرفقة" if images else "محادثة جديدة")
    session_title = f"{room_prefix} {img_tag}{title_text}"

    new_limit = int(user_info["limit"])
    new_used = int(user_info["used"])
    new_remaining = int(user_info["remaining"])

    if not bypass_quota:
        if not user_info["is_admin"] and not user_info["is_pro"] and user_info.get("quota_fetch_failed"):
            if not _is_pytest():
                try:
                    from api.user_satisfaction import record_quota_failure_alert
                    _VIP_CHAT_EXECUTOR.submit(
                        record_quota_failure_alert,
                        user_info.get("linked_user_id"),
                        tg_user_id,
                        user_info.get("display_name") or user_name,
                        query,
                        chat_source,
                    )
                except Exception:
                    pass
            return {
                "ok": False,
                "error_code": "QUOTA_CHECK_FAILED",
                "linked": bool(user_info["linked_user_id"]),
                "display_name": user_info["display_name"],
                "is_pro": False,
                "used": new_used,
                "limit": new_limit,
                "remaining": 0,
                "period": user_info["period"],
                "detail": "تعذر التحقق من رصيد الرسائل حالياً، يرجى المحاولة مرة أخرى بعد لحظات.",
            }
        if not user_info["is_admin"] and user_info["remaining"] <= 0:
            return {
                "ok": False,
                "error_code": "LIMIT_REACHED",
                "linked": bool(user_info["linked_user_id"]),
                "display_name": user_info["display_name"],
                "is_pro": user_info["is_pro"],
                "used": new_used,
                "limit": new_limit,
                "remaining": 0,
                "period": user_info["period"],
                "detail": "لقد استهلكت رصيد أسئلتك المتاح. يرجى الترقية لباقة PRO للمتابعة والاستفسار اللامحدود.",
            }

        # Consume quota synchronously BEFORE LLM for BOTH linked and unlinked Telegram users (including admin usage tracking)
        if user_info["linked_user_id"]:
            try:
                from api.agentic_chat.auth_guard import check_and_consume_quota
                allowed, rem, lim, err = check_and_consume_quota(user_info["linked_user_id"], user_info["is_pro"])
                if not allowed and not user_info["is_admin"]:
                    return {
                        "ok": False,
                        "error_code": "LIMIT_REACHED",
                        "linked": True,
                        "display_name": user_info["display_name"],
                        "is_pro": user_info["is_pro"],
                        "used": lim,
                        "limit": lim,
                        "remaining": 0,
                        "period": user_info["period"],
                        "detail": err or "لقد استهلكت رصيدك المتاح.",
                    }
                new_limit = int(lim)
                new_remaining = int(rem)
                new_used = (
                    max(0, new_limit - new_remaining)
                    if user_info["is_pro"]
                    else min(new_limit, max(int(user_info["used"]) + 1, new_limit - new_remaining))
                )
            except Exception as e:
                logger.warning(f"[NATIVE_VIP_CHAT] Quota check warning: {e}")
                if not user_info["is_admin"] and not user_info["is_pro"]:
                    if not _is_pytest():
                        try:
                            from api.user_satisfaction import record_quota_failure_alert
                            _VIP_CHAT_EXECUTOR.submit(
                                record_quota_failure_alert,
                                user_info.get("linked_user_id"),
                                tg_user_id,
                                user_info.get("display_name") or user_name,
                                query,
                                chat_source,
                            )
                        except Exception:
                            pass
                    return {
                        "ok": False,
                        "error_code": "QUOTA_CHECK_FAILED",
                        "linked": True,
                        "display_name": user_info["display_name"],
                        "is_pro": False,
                        "used": new_used,
                        "limit": new_limit,
                        "remaining": 0,
                        "period": user_info["period"],
                        "detail": "تعذر التحقق من رصيد الرسائل حالياً، يرجى المحاولة مرة أخرى بعد لحظات.",
                    }
        else:
            # Unlinked Telegram user: deduct synchronously in telegram_vip_chat_state so rapid turns cannot double-spend
            fresh_used = int(user_info["used"])
            if not user_info["is_admin"] and fresh_used >= new_limit:
                return {
                    "ok": False,
                    "error_code": "LIMIT_REACHED",
                    "linked": False,
                    "display_name": user_info["display_name"],
                    "is_pro": user_info["is_pro"],
                    "used": fresh_used,
                    "limit": new_limit,
                    "remaining": 0,
                    "period": user_info["period"],
                    "detail": "لقد استهلكت رصيد أسئلتك المتاح. يرجى الترقية لباقة PRO للمتابعة والاستفسار اللامحدود.",
                }
            new_used = fresh_used + 1
            new_remaining = max(0, new_limit - new_used)
            now_sync_iso = datetime.now(timezone.utc).isoformat()
            write_res = _supabase_request(
                "telegram_vip_chat_state?on_conflict=telegram_user_id",
                method="POST",
                payload={
                    "telegram_user_id": tg_user_id,
                    "telegram_username": user_name,
                    "linked_user_id": None,
                    "quota_date": today,
                    "daily_count": new_used,
                    "updated_at": now_sync_iso,
                },
            )
            if write_res is None and not user_info["is_admin"] and not user_info["is_pro"]:
                if not _is_pytest():
                    try:
                        from api.user_satisfaction import record_quota_failure_alert
                        _VIP_CHAT_EXECUTOR.submit(
                            record_quota_failure_alert,
                            None,
                            tg_user_id,
                            user_info.get("display_name") or user_name,
                            query,
                            chat_source,
                        )
                    except Exception:
                        pass
                return {
                    "ok": False,
                    "error_code": "QUOTA_CHECK_FAILED",
                    "linked": False,
                    "display_name": user_info["display_name"],
                    "is_pro": False,
                    "used": fresh_used,
                    "limit": new_limit,
                    "remaining": 0,
                    "period": user_info["period"],
                    "detail": "تعذر التحقق من رصيد الرسائل حالياً، يرجى المحاولة مرة أخرى بعد لحظات.",
                }

        with _USER_RESOLVE_LOCK:
            _USER_RESOLVE_CACHE.pop(int(tg_user_id), None)

    user_created_dt = datetime.now(timezone.utc)
    start_time = time.time()
    deadline = time.monotonic() + 65
    reply_text = ""
    tables: List[Dict[str, Any]] = []
    was_cached: bool = False
    used_cache_key: Optional[str] = None
    unlinked_tg_pf_id: Optional[int] = (
        int(tg_user_id)
        if (chat_source == "telegram_private" and not user_info.get("linked_user_id"))
        else None
    )

    if is_b2b and not allow_recommendations and query:
        try:
            from api.telegram_vip_chat import is_topic_recommendation_query
            if is_topic_recommendation_query(query):
                reply_text = (
                    "🚫 **تم إيقاف عرض توصيات الشراء والبيع المفتوحة داخل هذه المجموعة بناءً على إعدادات إدارة المجموعة.**\n\n"
                    "يمكنك استخدام البوت داخل المجموعة في:\n"
                    "• 📊 التحليل الفني الشامل للأسهم المصرية والسعودية (`@egxbots_bot حلل سهم فوري`)\n"
                    "• 📐 مستويات الدعم والمقاومة والمؤشرات والقيمة العادلة\n"
                    "• ⚖️ مقارنة الأسهم واكتشاف المصائد السعرية\n"
                    "• 💼 تحليل محفظتك الشخصية بسرية بالخاص (بدون تسجيل دخول) عبر `@egxbots_bot`"
                )
        except Exception:
            pass

    # Fast-Path + Single-Flight Coalescing via Two-Tier Analysis Cache (Multi-Market)
    # Avoids spinning up an asyncio loop or firing duplicate DeepSeek requests when multiple users ask the same stock question
    early_cache_key: Optional[str] = None
    inflight_lock: Optional[threading.Lock] = None
    usage_stats: Optional[Dict[str, Any]] = None
    guard_warnings_list: List[str] = []
    stream_error = None
    stream_error_code = None
    tg_market: str = "EGX"
    tg_is_cross: bool = False
    try:
        from api.agentic_chat.pipeline import _resolve_query_market
        tg_market, tg_is_cross = _resolve_query_market(query, active_market="EGX")
    except Exception:
        tg_market, tg_is_cross = ("EGX", False)

    if not images and not reply_text and not user_info.get("has_user_rules") and not tg_is_cross:
        try:
            from api.agentic_chat.analysis_cache import (
                build_analysis_cache_key,
                get_vip_analysis_cache,
                get_inflight_cache_lock,
                is_recommendation_cache_key,
                resolve_scoped_cache_key,
            )
            early_cache_key = build_analysis_cache_key(query, market=tg_market)
            if not allow_recommendations and is_recommendation_cache_key(early_cache_key):
                early_cache_key = None
            used_cache_key = early_cache_key
            if early_cache_key:
                cached_hit = get_vip_analysis_cache(
                    early_cache_key,
                    user_id=user_info.get("linked_user_id"),
                    telegram_user_id=unlinked_tg_pf_id,
                    is_b2b=is_b2b,
                    allow_recommendations=allow_recommendations,
                    market=tg_market,
                )
                if cached_hit and cached_hit.get("reply"):
                    reply_text = cached_hit["reply"]
                    tables = cached_hit.get("tables") or []
                    was_cached = True
                    used_cache_key = cached_hit.get("key") or early_cache_key
                    logger.info(f"[NATIVE_VIP_CHAT] Instant Fast-Path Cache Hit for {early_cache_key} (0 DeepSeek tokens)")
                else:
                    scoped_lock_key = resolve_scoped_cache_key(
                        early_cache_key,
                        is_b2b=is_b2b,
                        allow_recommendations=allow_recommendations,
                        market=tg_market,
                    )
                    inflight_lock = get_inflight_cache_lock(scoped_lock_key)
        except Exception as cache_init_err:
            logger.warning(f"[NATIVE_VIP_CHAT] Fast-path cache check warning: {cache_init_err}")

    # Run the full Agentic Chat Pipeline with all tools (DeepSeek-V3) if not already served by fast-path cache.
    # Serialize uncached multi-turn processing per tg_user_id so two rapid messages cannot race and overwrite/miss history.
    stream_error: Optional[str] = None
    hydrated_chat_history: List[Dict[str, Any]] = []
    portfolio_image_evidence = None
    session_state: Optional[Dict[str, Any]] = None
    private_session_state_read_failed = False
    user_chat_lock: Optional[threading.Lock] = None
    acquired_user_lock: bool = False
    if not reply_text:
        acquired_inflight = False
        try:
            user_chat_lock = _get_user_chat_lock(tg_user_id)
            acquired_user_lock = user_chat_lock.acquire(blocking=False)
            contended_user_lock = False
            if not acquired_user_lock:
                contended_user_lock = True
                acquired_user_lock = user_chat_lock.acquire(timeout=8)
                if not acquired_user_lock:
                    raise TimeoutError("Previous turn still running")

            if inflight_lock is not None:
                acquired_inflight = inflight_lock.acquire(timeout=5)
                if not acquired_inflight:
                    raise TimeoutError("Analysis in progress")
                # Double-check cache after acquiring single-flight lock (another concurrent worker may have just populated it!)
                if early_cache_key:
                    from api.agentic_chat.analysis_cache import get_vip_analysis_cache
                    cached_after_wait = get_vip_analysis_cache(
                        early_cache_key,
                        user_id=user_info.get("linked_user_id"),
                        telegram_user_id=unlinked_tg_pf_id,
                        is_b2b=is_b2b,
                        allow_recommendations=allow_recommendations,
                        market=tg_market,
                    )
                    if cached_after_wait and cached_after_wait.get("reply"):
                        reply_text = cached_after_wait["reply"]
                        tables = cached_after_wait.get("tables") or []
                        was_cached = True
                        used_cache_key = cached_after_wait.get("key") or early_cache_key
                        logger.info(f"[NATIVE_VIP_CHAT] Coalesced Single-Flight Cache Hit for {early_cache_key}")

            if not reply_text:
                from api.agentic_chat.pipeline import run_agentic_chat_stream

                chat_history = list((user_info.get("state_row") or {}).get("chat_history") or [])
                if contended_user_lock and early_cache_key is None:
                    # Another turn for this same user just finished while we waited; reload fresh chat_history.
                    fresh_state = _supabase_request(
                        f"telegram_vip_chat_state?telegram_user_id=eq.{tg_user_id}&select=chat_history&limit=1"
                    )
                    if (
                        isinstance(fresh_state, list)
                        and fresh_state
                        and isinstance(fresh_state[0], dict)
                        and isinstance(fresh_state[0].get("chat_history"), list)
                    ):
                        chat_history = list(fresh_state[0]["chat_history"])
                        if isinstance(user_info.get("state_row"), dict):
                            user_info["state_row"]["chat_history"] = list(chat_history)
                if (
                    not chat_history
                    and early_cache_key is None
                    and session_id
                    and (user_info.get("state_fetch_failed") or user_info.get("linked_user_id"))
                ):
                    hydrated_chat_history = _load_recent_session_history_from_db(session_id, limit=24)
                    chat_history = list(hydrated_chat_history)
                if chat_source == "telegram_private":
                    from api.agentic_chat.session_memory import new_session_state, validate_session_state

                    session_state = _private_chat_state_from_history(
                        chat_history, session_id=session_id, owner_id=audit_user_id
                    )
                    if session_state is None:
                        persisted_state = _load_private_chat_state_from_db(
                            session_id=session_id, owner_id=audit_user_id
                        )
                        if persisted_state is _PRIVATE_STATE_READ_FAILED:
                            private_session_state_read_failed = True
                            session_state = new_session_state()
                        else:
                            session_state = validate_session_state(persisted_state) if persisted_state is not None else new_session_state()
                # Standalone canonical Telegram prompts/buttons don't carry old conversation history into Fast-Track
                formatted_history = (
                    []
                    if early_cache_key is not None
                    else [
                        {"role": h.get("role", "user"), "content": h.get("content", "")}
                        for h in chat_history[-24:]
                    ]
                )

                # Screenshot memory is private, scoped to this Telegram session and owner.
                # Never include the evidence in a group/topic turn. Recover from persisted
                # assistant metadata even when the bounded 24-turn state lost its anchor.
                if chat_source == "telegram_private" and early_cache_key is None and not images:
                    try:
                        from api.agentic_chat.image_portfolio_evidence import sanitize_portfolio_image_evidence
                        from uuid import UUID
                        scoped_session = str(UUID(str(session_id)))
                        scoped_owner = str(UUID(str(audit_user_id)))
                        if UUID(scoped_owner).int == 0:
                            raise ValueError("anonymous screenshot evidence scope")
                        restored = None
                        for row in reversed(chat_history):
                            if (row.get("role") == "assistant"
                                    and row.get("imageEvidenceSessionId") == scoped_session
                                    and row.get("imageEvidenceOwnerId") == scoped_owner):
                                restored = sanitize_portfolio_image_evidence(row.get("portfolioImageEvidence"))
                                if restored:
                                    break
                        if not restored:
                            scoped_rows = _supabase_request(
                                f"ai_chat_messages?session_id=eq.{scoped_session}&user_id=eq.{scoped_owner}"
                                "&role=eq.assistant&metadata->portfolio_image_evidence=not.is.null"
                                "&select=metadata&order=created_at.desc&limit=1"
                            )
                            if isinstance(scoped_rows, list) and scoped_rows:
                                meta = scoped_rows[0].get("metadata") or {}
                                if meta.get("chat_source") == "telegram_private":
                                    restored = sanitize_portfolio_image_evidence(meta.get("portfolio_image_evidence"))
                        if restored:
                            formatted_history.append({"role": "assistant", "content": "", "portfolioImageEvidence": restored})
                    except Exception as exc:
                        logger.warning("[NATIVE_VIP_CHAT] Screenshot memory restore failed: %s", type(exc).__name__)

                async def _run_agentic():
                    nonlocal portfolio_image_evidence
                    final_reply = ""
                    tbls = []
                    stream_cached = False
                    stream_cache_key = None
                    stream_usage = None
                    stream_guard_warnings: List[str] = []
                    stream_error = None
                    stream_error_code = None
                    async for sse_chunk in run_agentic_chat_stream(
                        message=query,
                        history=formatted_history,
                        images=images,
                        session_id=session_id,
                        user_id=user_info.get("linked_user_id"),
                        model="deepseek-chat",
                        is_pro=user_info["is_pro"],
                        remaining_quota=user_info["remaining"],
                        quota_limit=user_info["limit"],
                        allow_recommendations=allow_recommendations,
                        is_b2b=is_b2b,
                        telegram_user_id=unlinked_tg_pf_id,
                        block_group_portfolio=(chat_source != "telegram_private"),
                        market=tg_market,
                        **({"session_state": session_state} if session_state is not None else {}),
                    ):
                        line = sse_chunk.strip()
                        if line.startswith("data:"):
                            dp = line[5:].strip()
                            if dp != "[DONE]":
                                try:
                                    ev = json.loads(dp)
                                    if ev.get("type") in ("vision_result", "done"):
                                        from api.agentic_chat.image_portfolio_evidence import capture_stream_image_evidence
                                        portfolio_image_evidence = capture_stream_image_evidence(ev, portfolio_image_evidence, allowed=bool(chat_source == "telegram_private" and images and session_id and audit_user_id))
                                    if ev.get("type") == "error":
                                        stream_error = ev.get("detail") or ev.get("message") or "stream_error"
                                        stream_error_code = ev.get("error_code")
                                    elif ev.get("type") == "done":
                                        final_reply = str(ev.get("reply") or "")
                                        tbls = ev.get("tables", [])
                                        if ev.get("cached") is True:
                                            stream_cached = True
                                        if ev.get("cache_key"):
                                            stream_cache_key = ev.get("cache_key")
                                        if isinstance(ev.get("usage"), dict):
                                            stream_usage = ev.get("usage")
                                        if isinstance(ev.get("guard_warnings"), list):
                                            stream_guard_warnings = [str(w) for w in ev["guard_warnings"] if w]
                                except Exception:
                                    pass
                    if stream_error or not final_reply:
                        return "", [], False, None, stream_usage, stream_guard_warnings, stream_error, stream_error_code
                    return final_reply, tbls, stream_cached, stream_cache_key, stream_usage, stream_guard_warnings, None, None

                # Choose a loop before starting. A RuntimeError from the operation
                # itself is not permission to run a possibly committed turn again.
                try:
                    loop = asyncio.get_running_loop()
                except RuntimeError:
                    loop = None
                async def bounded_turn():
                    return await asyncio.wait_for(_run_agentic(), timeout=max(0.01, deadline - time.monotonic()))

                if loop is not None:
                    turn = _VIP_CHAT_EXECUTOR.submit(lambda: asyncio.run(bounded_turn())).result(
                        timeout=max(0.01, deadline - time.monotonic()))
                else:
                    turn = asyncio.run(bounded_turn())
                reply_text, tables, was_cached, used_cache_key, usage_stats, guard_warnings_list, stream_error, stream_error_code = turn
        except Exception as exc:
            logger.warning(f"[NATIVE_VIP_CHAT] Agentic pipeline error: {exc}")
            stream_error = str(exc)
        finally:
            if acquired_inflight and inflight_lock is not None:
                try:
                    inflight_lock.release()
                except Exception:
                    pass

    # A stock symbol alone is not evidence the user requested analysis.
    # Incomplete turns cannot publish partial confirmations or another answer.
    is_fallback_error = False
    if not reply_text:
        was_cached = False
        used_cache_key = None
        if not stream_error and _is_greeting_or_start_query(query):
            reply_text = f"مرحباً بك يا {user_info['display_name']}! 👋 أنا أرتورو. اكتب سؤالك هنا."
        else:
            is_fallback_error = True
            reply_text = _unconfirmed_chat_reply(stream_error, stream_error_code)

    latency_ms = max(1, int((time.time() - start_time) * 1000))
    assistant_created_dt = datetime.now(timezone.utc)
    if assistant_created_dt <= user_created_dt:
        assistant_created_dt = user_created_dt + timedelta(milliseconds=1)
    user_now_iso = user_created_dt.isoformat()
    assistant_now_iso = assistant_created_dt.isoformat()
    now_iso = assistant_now_iso
    feedback_ref = deterministic_session_uuid(f"{tg_user_id}:{assistant_now_iso}")[:10]
    common_meta: Dict[str, Any] = {
        "chat_source": chat_source,
        "telegram_user_id": tg_user_id,
        "telegram_username": user_name,
        "display_name": user_info["display_name"],
        "linked_user_id": user_info["linked_user_id"],
        "feedback_ref": feedback_ref,
        "tables": tables,
        "cached": bool(was_cached),
        "latency_ms": latency_ms,
    }
    if used_cache_key:
        common_meta["cache_key"] = used_cache_key
    if is_fallback_error:
        common_meta["fallback_error"] = True
        if stream_error_code in ("portfolio_authenticated_form_required", "portfolio_write_not_confirmed"):
            common_meta["error_code"] = stream_error_code
        if stream_error:
            common_meta["error_detail"] = str(stream_error)[:240]
    if was_cached and usage_stats is None:
        from api.agentic_chat.pipeline import _finalize_usage_cost, _new_usage_accumulator
        usage_stats = _finalize_usage_cost(_new_usage_accumulator(), cached=True)
    if isinstance(usage_stats, dict) and usage_stats:
        common_meta["usage"] = usage_stats
    if guard_warnings_list:
        common_meta["guard_warnings"] = guard_warnings_list

    assistant_meta = dict(common_meta)
    if portfolio_image_evidence and chat_source == "telegram_private":
        assistant_meta["portfolio_image_evidence"] = portfolio_image_evidence
    if chat_source == "telegram_private" and session_state is not None and not is_fallback_error and not private_session_state_read_failed:
        state_fields = _private_session_state_fields(
            session_state, session_id=session_id, owner_id=audit_user_id, successful=True
        )
        if state_fields:
            assistant_meta["chat_state_v1"] = state_fields["chat_state_v1"]

    logged_user_query = query if (query and query.strip()) else ("📷 صورة مرفقة للتحليل" if (images or image_storage_url) else "")

    def _is_test_double_supabase(client: Any) -> bool:
        if client is None:
            return False
        mod = str(getattr(type(client), "__module__", "") or "").lower()
        cls_name = str(type(client).__name__ or "").lower()
        return (
            mod.startswith("unittest")
            or any(tag in cls_name for tag in ("mock", "fake", "stub", "dummy"))
            or not hasattr(client, "supabase_url")
        )

    # Record session & messages in Supabase for Admin Control Panel visibility (Support & AI tab)
    def _persist_admin_audit():
        try:
            import api.stock_ai as _stock_ai
            if _is_pytest() and not _is_test_double_supabase(getattr(_stock_ai, "supabase", None)):
                return
            _stock_ai._init_supabase()
            sb_client = getattr(_stock_ai, "supabase", None)
            if not sb_client or (_is_pytest() and not _is_test_double_supabase(sb_client)):
                return
            sb_client.from_("ai_chat_sessions").upsert({
                "id": session_id,
                "user_id": audit_user_id,
                "title": session_title,
                "is_deleted_by_user": False,
                "updated_at": assistant_now_iso,
            }, on_conflict="id").execute()

            sb_client.from_("ai_chat_messages").insert([
                {
                    "session_id": session_id,
                    "user_id": audit_user_id,
                    "role": "user",
                    "content": logged_user_query,
                    "image_url": image_storage_url,
                    "metadata": common_meta,
                    "created_at": user_now_iso,
                },
                {
                    "session_id": session_id,
                    "user_id": audit_user_id,
                    "role": "assistant",
                    "content": reply_text,
                    "latency_ms": latency_ms,
                    "metadata": assistant_meta,
                    "created_at": assistant_now_iso,
                }
            ]).execute()
        except Exception as err:
            logger.warning(f"[NATIVE_VIP_CHAT] Admin message persistence error: {err}")

    if _is_pytest():
        _persist_admin_audit()
    else:
        _VIP_CHAT_EXECUTOR.submit(_persist_admin_audit)

    # Save Telegram chat history state (daily_count was already synchronously consumed above)
    if not bypass_quota:
        state_row = user_info["state_row"] or {}
        new_daily_count = new_used

        try:
            from api.agentic_chat.pipeline import _compact_history_content
            stored_assistant_hist = _compact_history_content(reply_text, is_recent=True, is_latest_turn=True)
        except Exception:
            stored_assistant_hist = reply_text[:4600]
        new_turn_entries = [
            {"role": "user", "content": logged_user_query, "created_at": user_now_iso},
            {"role": "assistant", "content": stored_assistant_hist, "created_at": now_iso},
        ]
        if portfolio_image_evidence and chat_source == "telegram_private":
            from uuid import UUID
            try:
                scoped_session, scoped_owner = str(UUID(str(session_id))), str(UUID(str(audit_user_id)))
                if UUID(scoped_owner).int:
                    new_turn_entries[-1].update({"portfolioImageEvidence": portfolio_image_evidence,
                                                  "imageEvidenceSessionId": scoped_session,
                                                  "imageEvidenceOwnerId": scoped_owner})
            except (ValueError, TypeError):
                pass
        if chat_source == "telegram_private" and session_state is not None and not is_fallback_error and not private_session_state_read_failed:
            new_turn_entries[-1].update(_private_session_state_fields(
                session_state, session_id=session_id, owner_id=audit_user_id, successful=True
            ))
        initial_history = list(state_row.get("chat_history") or []) or list(hydrated_chat_history)

        def _persist_tg_state():
            with _TG_STATE_WRITE_LOCK:
                fresh_rows = _supabase_request(
                    f"telegram_vip_chat_state?telegram_user_id=eq.{tg_user_id}&select=chat_history,daily_count&limit=1"
                )
                refetch_failed = fresh_rows is None
                fresh_hist: List[Dict[str, Any]] = []
                fresh_daily_count = 0
                if isinstance(fresh_rows, list) and fresh_rows and isinstance(fresh_rows[0], dict):
                    raw_fh = fresh_rows[0].get("chat_history")
                    if isinstance(raw_fh, list):
                        fresh_hist = list(raw_fh)
                    fresh_daily_count = int(fresh_rows[0].get("daily_count") or 0)

                eff_daily_count = new_daily_count
                if not user_info.get("linked_user_id") and not user_info.get("is_pro"):
                    # Lifetime free Telegram counter must be strictly monotonic even under concurrency.
                    eff_daily_count = max(fresh_daily_count, int(new_daily_count))

                upsert_payload: Dict[str, Any] = {
                    "telegram_user_id": tg_user_id,
                    "telegram_username": user_name,
                    "linked_user_id": user_info["linked_user_id"],
                    "quota_date": today,
                    "daily_count": eff_daily_count,
                    "pending_prompt": None,
                    "updated_at": now_iso,
                }
                if refetch_failed and user_info.get("state_fetch_failed") and not initial_history:
                    logger.warning(
                        f"[NATIVE_VIP_CHAT] Omitting chat_history upsert for tg_user={tg_user_id} due to transient state read failure"
                    )
                else:
                    base_history = fresh_hist if fresh_hist else initial_history
                    upsert_payload["chat_history"] = (list(base_history) + new_turn_entries)[-24:]

                _supabase_request(
                    "telegram_vip_chat_state?on_conflict=telegram_user_id",
                    method="POST",
                    payload=upsert_payload,
                )
            with _USER_RESOLVE_LOCK:
                _USER_RESOLVE_CACHE.pop(int(tg_user_id), None)

        if _is_pytest() or acquired_user_lock:
            try:
                _persist_tg_state()
            finally:
                if acquired_user_lock and user_chat_lock is not None:
                    try:
                        user_chat_lock.release()
                    except Exception:
                        pass
                    acquired_user_lock = False
        else:
            _VIP_CHAT_EXECUTOR.submit(_persist_tg_state)
    elif acquired_user_lock and user_chat_lock is not None:
        try:
            user_chat_lock.release()
        except Exception:
            pass
        acquired_user_lock = False

    try:
        from api.user_satisfaction import remember_reply_context, detect_and_alert_implicit_frustration
        remember_reply_context(
            feedback_ref,
            {
                "user_id": user_info.get("linked_user_id"),
                "telegram_user_id": tg_user_id,
                "user_name": user_info.get("display_name") or user_name,
                "session_id": session_id,
                "channel": chat_source,
                "user_message": logged_user_query,
                "assistant_snippet": reply_text[:600],
            },
        )
        if not _is_pytest():
            _hist_for_det = list(hydrated_chat_history or (user_info.get("state_row") or {}).get("chat_history") or [])
            _VIP_CHAT_EXECUTOR.submit(
                detect_and_alert_implicit_frustration,
                logged_user_query,
                reply_text,
                _hist_for_det,
                user_info.get("linked_user_id"),
                tg_user_id,
                user_info.get("display_name") or user_name,
                session_id,
                chat_source,
            )
    except Exception:
        pass

    return {
        "ok": True,
        "reply": reply_text,
        "tables": tables,
        "feedback_ref": feedback_ref,
        "display_name": user_info["display_name"],
        "is_pro": user_info["is_pro"],
        "used": new_used,
        "limit": new_limit,
        "remaining": new_remaining,
        "period": user_info["period"],
    }
