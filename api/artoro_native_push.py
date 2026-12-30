"""Event-driven Firebase Cloud Messaging delivery for ARTORO Android.

Sends generic, non-sensitive notifications that mirror Telegram event delivery.
All state lives in the existing Supabase tables:
  * artoro_push_devices  - linked FCM tokens (service-role only)
  * artoro_push_delivery - per-event/per-device dedupe reservations
  * market_cache         - diagnostics/event log rows (country='ARTORO_PUSH')
No tokens, secrets, endpoints or paid content are ever placed in logs or
notification copy.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from threading import Lock
from typing import Any, Dict, Iterable, List, Optional, Tuple
from uuid import UUID
from zoneinfo import ZoneInfo

import requests

logger = logging.getLogger(__name__)
PROJECT = "saas-stocks"
PACKAGES = {"com.egxbots.artoro", "com.egxbots.artoro.pilot"}
TOKEN_RE = re.compile(r"[A-Za-z0-9:_-]{32,1024}")
EVENT_KEY_RE = re.compile(r"[A-Za-z0-9:_-]{1,160}")
FCM_RECEIPT_RE = re.compile(rf"projects/{re.escape(PROJECT)}/messages/[A-Za-z0-9:_.%~-]{{1,140}}")
MANUAL_MEDIUM_SOURCE = "manual_medium"
MANUAL_MEDIUM_VERSION = "manual_medium_v1"
_auth_lock = Lock()
_auth_force_generation = 0

# Generic copy only; details stay behind the authenticated website.
MESSAGES: Dict[str, Tuple[str, str]] = {
    "daily_report": ("التقرير اليومي", "تقرير إغلاق السوق اليومي جاهز — افتح ARTORO لقراءته."),
    "signal": ("تحديث تحليلي", "فيه تحديث جديد في ARTORO — افتح التطبيق للمتابعة."),
    "automation": ("الأتمتة", "الأتمتة الشخصية خلصت — افتح ARTORO لمراجعة النتيجة."),
    "dividend": ("كوبون", "فيه تحديث كوبون في محفظتك — افتح ARTORO للتفاصيل."),
    "artoro_native_test": ("إشعار تجريبي", "إشعار تجريبي من ARTORO — الإشعارات شغالة."),
}

# service_type prefix -> (kind, subkind, title, body, href)
TELEGRAM_RULES: List[Tuple[str, Tuple[str, str, str, str, str]]] = [
    ("daily_recommendations", ("signal", "recommendation_new", "توصيات جديدة",
        "صدرت توصيات جديدة — افتح سجل الصفقات لمتابعة التفاصيل المتاحة لحسابك.",
        "/scanner/backtests?tab=bots")),
    ("recommendation_adjustment", ("signal", "recommendation_update", "تحديث توصية",
        "فيه تحديث جديد على توصية قائمة — راجع التفاصيل في ARTORO.",
        "/scanner/backtests?tab=bots")),
    ("recommendation_exit", ("signal", "recommendation_exit", "إغلاق صفقة",
        "تم إغلاق صفقة في سجل التداول — راجع التفاصيل في ARTORO.",
        "/scanner/backtests?tab=bots")),
    ("short_swings_", ("signal", "short_swing", "صفقات قصيرة",
        "فيه تحديث جديد في الصفقات القصيرة — افتح ARTORO للمتابعة.",
        "/scanner/backtests?tab=short_swings")),
    ("market_buy_hold", ("signal", "no_buy", "امتناع عن الشراء",
        "لا توجد توصيات شراء جديدة اليوم — اعرف السبب في ARTORO.", "/scanner/backtests?tab=bots")),
    ("daily_market_outlook", ("signal", "market_outlook", "نظرة السوق",
        "نظرة السوق اليومية جاهزة — افتح ARTORO لقراءتها.", "/reports")),
    ("weekly_performance_report", ("signal", "weekly_report", "التقرير الأسبوعي",
        "التقرير الأسبوعي للأداء جاهز — راجع النتائج في ARTORO.",
        "/scanner/backtests?tab=bots")),
    ("daily_report", ("daily_report", "daily_report", "التقرير اليومي",
        "تقرير إغلاق السوق اليومي جاهز — افتح ARTORO لقراءته.", "/reports")),
    ("scanner_alert", ("signal", "scanner_alert", "تنبيه سكانر",
        "فيه تنبيه جديد من السكانر — افتح ARTORO للمتابعة.",
        "/scanner/backtests?tab=fast_scanner")),
]
SKIPPED_SERVICE_TYPES = {"central", "system_log", "vip", "free_summary"}


@lru_cache(maxsize=1)
def _google_credentials():
    from google.oauth2 import service_account
    raw = os.getenv("FIREBASE_SERVICE_ACCOUNT_JSON", "").strip()
    if raw:
        try:
            info = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RuntimeError("FIREBASE_SERVICE_ACCOUNT_JSON is invalid JSON") from exc
        if info.get("project_id") != PROJECT or not info.get("client_email") or not info.get("private_key"):
            raise RuntimeError("FIREBASE_SERVICE_ACCOUNT_JSON is not a valid saas-stocks service account")
        return service_account.Credentials.from_service_account_info(
            info, scopes=["https://www.googleapis.com/auth/firebase.messaging"]
        )
    import google.auth
    return google.auth.default(scopes=["https://www.googleapis.com/auth/firebase.messaging"])[0]


def _clear_credentials_cache() -> None:
    _google_credentials.cache_clear()


def _access_token(force: bool = False) -> str:
    global _auth_force_generation
    from google.auth.transport.requests import Request
    with _auth_lock:
        creds = _google_credentials()
        generation = _auth_force_generation
        if force and creds.valid:
            creds.token = None
            creds.expiry = None
        if not creds.valid:
            creds.refresh(Request())
        token = creds.token
        if not token:
            raise RuntimeError("Firebase access token unavailable")
        _auth_force_generation = generation
        return token


def _settings() -> Optional[Tuple[str, Optional[str]]]:
    """Returns (package, owner_user_id_or_none) or None when disabled."""
    mode = os.getenv("ARTORO_ANDROID_PUSH_MODE", "").strip()
    package = os.getenv("ARTORO_ANDROID_PUSH_PACKAGE", "").strip()
    if mode not in {"owner", "enabled"} or package not in PACKAGES:
        return None
    # A debug/test package is never a subscriber distribution channel.
    if mode == "enabled" and package != "com.egxbots.artoro":
        return None
    if mode == "owner":
        try:
            owner = str(UUID(os.getenv("ARTORO_PUSH_PILOT_USER_ID", "")))
        except ValueError:
            return None
        return (package, owner)
    return (package, None)


def _cairo_date() -> str:
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Africa/Cairo")).strftime("%Y%m%d")
    except Exception:
        return datetime.now(timezone.utc).strftime("%Y%m%d")


def _copy_for(kind: str, subkind: Optional[str] = None,
              title: Optional[str] = None, body: Optional[str] = None,
              href: Optional[str] = None) -> Tuple[str, str, str, str]:
    base_title, base_body = MESSAGES.get(kind, MESSAGES["signal"])
    final_href = href or "/"
    if not final_href.startswith("/") or final_href.startswith("//"):
        final_href = "/"
    return (
        (title or base_title)[:120],
        (body or base_body)[:500],
        final_href[:300],
        (subkind or kind)[:60],
    )


def _payload(device_token: str, kind: str, event_key: str, package: str,
             *, subkind: Optional[str] = None, title: Optional[str] = None,
             body: Optional[str] = None, href: Optional[str] = None) -> Dict[str, Any]:
    copy_title, copy_body, copy_href, copy_subkind = _copy_for(kind, subkind, title, body, href)
    return {"message": {
        "token": device_token,
        "notification": {"title": f"ARTORO | {copy_title}", "body": copy_body},
        "data": {
            "kind": kind,
            "subkind": copy_subkind,
            "event": event_key,
            "title": copy_title,
            "body": copy_body,
            "href": copy_href,
            "click_action": "com.egxbots.artoro.PUSH_OPEN",
        },
        "android": {
            "restricted_package_name": package,
            "priority": "HIGH",
            "ttl": "3600s" if kind != "signal" else "900s",
            "notification": {
                "channel_id": "artoro_updates", "visibility": "PRIVATE",
                "tag": event_key, "click_action": "com.egxbots.artoro.PUSH_OPEN",
            },
        },
    }}


def _error_code(response: requests.Response) -> str:
    try:
        data = response.json()
        error = data.get("error") if isinstance(data, dict) else None
        details = error.get("details") if isinstance(error, dict) else None
        if isinstance(details, list):
            for item in details:
                if isinstance(item, dict) and item.get("errorCode"):
                    return str(item["errorCode"])[:60]
        if isinstance(error, dict) and error.get("status"):
            return str(error["status"])[:60]
    except ValueError:
        pass
    return f"HTTP_{response.status_code}"


def _send_once(row: Dict[str, Any], kind: str, event_key: str, package: str,
               access: Optional[str], copy: Dict[str, Any], *,
               strict_receipt: bool = False) -> Tuple[str, str, Optional[str], Optional[str]]:
    """Returns (status, error_code, access_token_if_refreshed, message_id)."""
    if access is None:
        try:
            access = _access_token()
        except Exception:
            return "auth_error", "firebase_auth_failed", None, None
    try:
        response = requests.post(
            f"https://fcm.googleapis.com/v1/projects/{PROJECT}/messages:send",
            json=_payload(row["token"], kind, event_key, package, **copy),
            headers={"Authorization": f"Bearer {access}"},
            timeout=(3, 7), allow_redirects=False,
        )
    except requests.RequestException:
        # The provider may have accepted a request whose response was lost.
        return ("unconfirmed" if strict_receipt else "retryable"), "NETWORK", access, None
    if response.ok:
        try:
            raw = response.json()
            name = raw.get("name") if isinstance(raw, dict) else None
            message_id = name[:200] if isinstance(name, str) and name else None
        except ValueError:
            message_id = None
        if strict_receipt and (response.status_code != 200 or not message_id or not FCM_RECEIPT_RE.fullmatch(message_id)):
            return "unconfirmed", "INVALID_PROVIDER_RECEIPT", access, None
        return "accepted", "", access, message_id
    code = _error_code(response)
    if strict_receipt and (response.status_code == 408 or response.status_code >= 500):
        return "unconfirmed", code, access, None
    if response.status_code == 401 or code in {"UNAUTHENTICATED", "ACCESS_TOKEN_EXPIRED"}:
        try:
            refreshed = _access_token(force=True)
            return "retryable", "AUTH_REFRESH", refreshed, None
        except Exception:
            return "auth_error", "firebase_auth_failed", None, None
    if response.status_code == 404 or code in {"UNREGISTERED", "SENDER_ID_MISMATCH"}:
        return "unregistered", code, access, None
    if response.status_code == 429 or response.status_code >= 500 or code in {"UNAVAILABLE", "INTERNAL", "QUOTA_EXCEEDED"}:
        return "retryable", code, access, None
    return "rejected", code, access, None


def _deliver_with_retry(row: Dict[str, Any], kind: str, event_key: str, package: str,
                        copy: Dict[str, Any], max_attempts: int = 3, *,
                        strict_receipt: bool = False) -> Dict[str, Any]:
    access: Optional[str] = None
    status, code, message_id = "retryable", "NO_ATTEMPT", None
    attempts = 0
    for attempt in range(1, max(1, min(max_attempts, 4)) + 1):
        attempts = attempt
        if strict_receipt:
            status, code, new_access, message_id = _send_once(
                row, kind, event_key, package, access, copy, strict_receipt=True,
            )
        else:
            status, code, new_access, message_id = _send_once(row, kind, event_key, package, access, copy)
        if new_access:
            access = new_access
        if status == "accepted":
            break
        if status not in {"retryable"}:
            break
        if code == "AUTH_REFRESH" and attempt == 1:
            continue
        if attempt < max_attempts:
            time.sleep(0.35 * (2 ** (attempt - 1)))
    return {"status": status, "error_code": code or None, "attempts": attempts, "message_id": message_id}


def _all_devices(db: Any) -> List[Dict[str, Any]]:
    """Read linked devices from market_cache (country ARTORO_PUSH_DEVICE).

    The legacy artoro_push_devices table rejects inserts because of an invalid
    PostgreSQL repetition count in its token CHECK regex, so devices are stored
    in the existing market_cache key/value table instead.
    """
    devices: List[Dict[str, Any]] = []
    cursor = None
    for _ in range(30):
        query = db.table("market_cache").select("cache_key,payload").eq("country", "ARTORO_PUSH_DEVICE")
        if cursor:
            query = query.gt("cache_key", cursor)
        rows = query.order("cache_key").limit(200).execute().data or []
        if not rows:
            break
        for row in rows:
            payload = row.get("payload") if isinstance(row, dict) else None
            if not isinstance(payload, dict):
                continue
            device_id = str(payload.get("id") or str(row.get("cache_key") or "")[19:])
            user_id = str(payload.get("user_id") or "")
            token = str(payload.get("token") or "")
            seen_at = str(payload.get("seen_at") or "")
            if not device_id or not user_id or not token:
                continue
            try:
                seen_dt = datetime.fromisoformat(seen_at.replace("Z", "+00:00"))
            except ValueError:
                seen_dt = datetime.now(timezone.utc)
            if seen_dt < datetime.now(timezone.utc) - timedelta(days=60):
                continue
            devices.append({"id": device_id, "user_id": user_id, "token": token, "seen_at": seen_at})
        if len(rows) < 200:
            break
        cursor = rows[-1].get("cache_key")
    return devices


def _device_rows_user(db: Any, user_id: str) -> Iterable[Dict[str, Any]]:
    for row in _all_devices(db):
        if str(row.get("user_id")) == str(user_id):
            yield row


def _pro_user_ids(db: Any, user_ids: Iterable[str]) -> set:
    users = sorted({str(uid) for uid in user_ids if uid})
    result: set = set()
    if not users:
        return result
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()
    for start in range(0, len(users), 100):
        chunk = users[start:start + 100]
        try:
            subs = (db.table("subscriptions")
                    .select("user_id,plan_id,status,current_period_end")
                    .in_("user_id", chunk).in_("status", ["active", "trialing"])
                    .execute().data or [])
        except Exception:
            subs = []
        for sub in subs:
            if not isinstance(sub, dict):
                continue
            plan = str(sub.get("plan_id") or "")
            if plan not in {"pro", "pro_6m", "pro_1y", "lifetime", "vip_only"}:
                continue
            end = sub.get("current_period_end")
            if plan == "lifetime" or (end and str(end) > now_iso):
                result.add(str(sub.get("user_id")))
        try:
            trials = (db.table("subscription_trials")
                      .select("user_id,expires_at")
                      .in_("user_id", chunk).gt("expires_at", now_iso)
                      .execute().data or [])
        except Exception:
            trials = []
        for trial in trials:
            if isinstance(trial, dict) and trial.get("user_id"):
                result.add(str(trial.get("user_id")))
    return result


def _site_followup_billing_enabled() -> bool:
    # Same configured policy as web plan-gate; absent/mismatched rollout
    # configuration does not justify subscriber fanout.
    raw = os.getenv("NEXT_PUBLIC_PAYMENTS_ENABLED") or os.getenv("PAYMENTS_ENABLED") or "false"
    return raw.strip().lower() not in {"", "0", "false", "no", "off"}


def _site_followup_pro_user_ids(db: Any, user_ids: Iterable[str]) -> set:
    """Match the followup site's verified paid subscription gate, not VIP-only lanes."""
    from api.plan_limits import ALL_PAID_PLAN_IDS

    users = sorted({str(uid) for uid in user_ids if uid})
    granted: set = set()
    now = datetime.now(timezone.utc)
    for start in range(0, len(users), 100):
        chunk = users[start:start + 100]
        try:
            rows = (db.table("subscriptions")
                    .select("user_id,plan_id,status,current_period_end")
                    .in_("user_id", chunk).in_("status", ["active", "trialing"])
                    .execute().data or [])
        except Exception:
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            uid = str(row.get("user_id") or "")
            if (uid not in chunk or str(row.get("plan_id") or "").lower() not in ALL_PAID_PLAN_IDS
                    or str(row.get("status") or "").lower() not in {"active", "trialing"}):
                continue
            end = row.get("current_period_end")
            if end:
                try:
                    expiry = datetime.fromisoformat(str(end).replace("Z", "+00:00"))
                    if expiry.tzinfo is None or expiry <= now:
                        continue
                except (TypeError, ValueError):
                    continue
            granted.add(uid)
    return granted


def _candidate_rows(db: Any, audience: str, user_id: Optional[str]) -> Iterable[Dict[str, Any]]:
    devices = _all_devices(db)
    if user_id is not None:
        for row in devices:
            if str(row.get("user_id")) == str(user_id):
                yield row
        return
    if audience == "all":
        for row in devices:
            yield row
        return
    user_ids = {str(row.get("user_id")) for row in devices}
    pro_users = (_site_followup_pro_user_ids(db, user_ids) if audience == "followup_site_pro"
                 else _pro_user_ids(db, user_ids))
    for row in devices:
        is_pro = str(row.get("user_id")) in pro_users
        if (audience in {"pro", "followup_site_pro"} and is_pro) or (audience == "free" and not is_pro):
            yield row


def _log_event(db: Any, event_key: str, kind: str, subkind: str, copy: Dict[str, str],
               audience: str, source: str, outcomes: List[Dict[str, Any]],
               started_at: str, finished_at: str, sent: int, failed: int, devices: int,
               *, unconfirmed: int = 0) -> None:
    try:
        payload = {
            "event_key": event_key, "kind": kind, "subkind": subkind,
            "title": copy.get("title"), "body": copy.get("body"), "href": copy.get("href"),
            "audience": audience, "source": source,
            # "completed" = every device was accepted by FCM (HTTP 200).
            # It does NOT mean delivered/displayed on the device.
            "status": ("completed" if sent and not failed and not unconfirmed else
                       "partial_failure" if sent else "unconfirmed" if unconfirmed else "failed"),
            "delivery_state": "fcm_accepted_only",
            "devices": devices, "accepted": sent, "failed": failed,
            **({"unconfirmed": unconfirmed} if unconfirmed else {}),
            "started_at": started_at, "finished_at": finished_at,
            "results": outcomes[:200],
        }
        db.table("market_cache").upsert({
            "cache_key": "artoro_push_event_" + hashlib.sha256(event_key.encode("utf-8")).hexdigest()[:32],
            "country": "ARTORO_PUSH",
            "payload": payload,
            "computed_at": finished_at,
        }, on_conflict="cache_key,country").execute()
    except Exception as exc:
        logger.warning("ARTORO push event log failed (%s)", type(exc).__name__)


def dispatch_event(db: Any, kind: str, event_key: str, *,
                   audience: str = "all", user_id: Optional[str] = None,
                   subkind: Optional[str] = None, title: Optional[str] = None,
                   body: Optional[str] = None, href: Optional[str] = None,
                   source: str = "event") -> Dict[str, Any]:
    """Send one event to eligible linked devices, deduped per event/device."""
    try:
        settings = _settings()
        if not settings:
            return {"status": "disabled"}
        package, owner = settings
        strict_receipt = source == MANUAL_MEDIUM_SOURCE
        if subkind == "medium_followup_entry" and not strict_receipt:
            return {"status": "followup_entitlement_unavailable"}
        if strict_receipt:
            if subkind in {"medium_followup", "medium_followup_entry"} and package != "com.egxbots.artoro":
                # Customer followups may only go to the original app.
                # This also fails closed if _settings changes or misreports later.
                return {"status": "wrong_followup_package"}
            if owner is not None:
                # Pilot-only receipt is not proof of subscriber distribution.
                return {"status": "owner_test_only"}
            if audience != "pro" or user_id is not None or not _site_followup_billing_enabled():
                return {"status": "followup_entitlement_unavailable"}
        if not EVENT_KEY_RE.fullmatch(event_key or ""):
            return {"status": "bad_event"}
        kind = kind if kind in MESSAGES else "signal"
        audience = (audience or "all").strip().lower()
        if user_id is not None:
            try:
                user_id = str(UUID(str(user_id)))
            except ValueError:
                return {"status": "bad_user"}
            if owner and owner != user_id:
                return {"status": "outside_owner_test"}
            audience = "user"
        elif owner:
            # Owner-mode safety: never fan out to other accounts.
            user_id = owner
            audience = "user"
        elif audience not in {"all", "pro", "free"}:
            return {"status": "bad_audience"}

        copy_title, copy_body, copy_href, copy_subkind = _copy_for(kind, subkind, title, body, href)
        copy = {"subkind": copy_subkind, "title": copy_title, "body": copy_body, "href": copy_href}
        started_at = datetime.now(timezone.utc).isoformat()
        sent = failed = devices = unconfirmed = 0
        outcomes: List[Dict[str, Any]] = []
        access = None
        with ThreadPoolExecutor(max_workers=8) as pool:
            recipients_audience = "followup_site_pro" if strict_receipt else audience
            for rows_batch in _iter_candidate_batches(db, recipients_audience, user_id, owner):
                candidates = {str(r["id"]): r for r in rows_batch if TOKEN_RE.fullmatch(str(r.get("token") or ""))}
                if not candidates:
                    continue
                reserve_time = datetime.now(timezone.utc).isoformat()
                reserve_rows = []
                key_by_cache = {}
                for key in candidates:
                    cache_key = "artoro_push_delivered_" + hashlib.sha256(
                        f"{event_key}:{key}".encode("utf-8")
                    ).hexdigest()[:32]
                    key_by_cache[cache_key] = key
                    reserve_rows.append({
                        "cache_key": cache_key, "country": "ARTORO_PUSH_DELIVERY",
                        "payload": {"event_key": event_key, "device_id": key},
                        "computed_at": reserve_time,
                    })
                inserted = db.table("market_cache").upsert(
                    reserve_rows, on_conflict="cache_key,country", ignore_duplicates=True,
                ).execute().data or []
                reserved_keys = []
                for row in inserted:
                    if not isinstance(row, dict):
                        continue
                    cache_key = row.get("cache_key") or (row.get("payload") or {}).get("cache_key")
                    if cache_key in key_by_cache:
                        reserved_keys.append(key_by_cache[cache_key])
                    elif isinstance(row.get("payload"), dict) and row["payload"].get("device_id"):
                        reserved_keys.append(str(row["payload"]["device_id"]))
                reserved = [candidates[key] for key in reserved_keys if key in candidates]
                if not reserved:
                    continue
                if access is None:
                    try:
                        access = _access_token()
                    except Exception:
                        access = None
                devices += len(reserved)
                def deliver(item):
                    if strict_receipt:
                        return _deliver_with_retry(item, kind, event_key, package, copy, strict_receipt=True)
                    return _deliver_with_retry(item, kind, event_key, package, copy)
                for device, result in zip(reserved, pool.map(deliver, reserved)):
                    status = result["status"]
                    device_id = str(device["id"])
                    outcome = {
                        "device_id": device_id,
                        "status": status,
                        "attempts": result["attempts"],
                        # FCM message name: proof of provider acceptance only,
                        # never proof the device displayed the notification.
                        **({"message_id": result["message_id"]} if result.get("message_id") else {}),
                        **({"error_code": result["error_code"]} if result["error_code"] else {}),
                    }
                    if device.get("user_id"):
                        outcome["user_id"] = str(device["user_id"])
                    outcomes.append(outcome)
                    if status == "accepted":
                        sent += 1
                        continue
                    if strict_receipt and status == "unconfirmed":
                        # Keep the reservation: do not retry a possibly accepted
                        # push, including on the next worker invocation.
                        unconfirmed += 1
                        continue
                    failed += 1
                    if status == "unregistered":
                        outcome["failure_code"] = "TOKEN_UNREGISTERED"
                        try:
                            db.table("market_cache").delete().eq(
                                "cache_key", f"artoro_push_device_{device['id']}"
                            ).eq("country", "ARTORO_PUSH_DEVICE").execute()
                        except Exception:
                            pass
                    else:
                        # Release the reservation after a final failure so a later
                        # event/job retry can attempt delivery again.
                        try:
                            cache_key = "artoro_push_delivered_" + hashlib.sha256(
                                f"{event_key}:{device['id']}".encode("utf-8")
                            ).hexdigest()[:32]
                            db.table("market_cache").delete().eq(
                                "cache_key", cache_key
                            ).eq("country", "ARTORO_PUSH_DELIVERY").execute()
                        except Exception:
                            pass
        finished_at = datetime.now(timezone.utc).isoformat()
        if not strict_receipt or devices:
            if strict_receipt:
                _log_event(db, event_key, kind, copy_subkind, copy, audience, source, outcomes,
                           started_at, finished_at, sent, failed, devices, unconfirmed=unconfirmed)
            else:
                _log_event(db, event_key, kind, copy_subkind, copy, audience, source, outcomes,
                           started_at, finished_at, sent, failed, devices)
        # Persist one inbox item per account even when several devices accepted it.
        accepted_users = {row.get("user_id") for row in outcomes
                          if row.get("status") == "accepted" and row.get("user_id")}
        if accepted_users:
            try:
                db.table("user_notifications").upsert([{
                    "user_id": uid, "event_key": event_key, "kind": kind,
                    "title": copy_title, "body": copy_body, "href": copy_href,
                    "created_at": finished_at,
                } for uid in accepted_users], on_conflict="user_id,event_key",
                    ignore_duplicates=True).execute()
            except Exception as exc:
                logger.warning("ARTORO notification inbox failed (%s)", type(exc).__name__)
        status = ("completed" if sent and not failed and not unconfirmed else
                  "skipped" if devices == 0 else "partial_failure" if sent else
                  "unconfirmed" if unconfirmed else "failed")
        return {"status": status, "accepted": sent, "failed": failed, "devices": devices,
                **({"unconfirmed": unconfirmed} if strict_receipt else {})}
    except Exception as exc:
        logger.warning("ARTORO native push event failed (%s)", type(exc).__name__)
        return {"status": "failed"}


def _iter_candidate_batches(db: Any, audience: str, user_id: Optional[str], owner: Optional[str]):
    """Yield batches of devices, keeping each fetch bounded."""
    if user_id is not None:
        rows = list(_device_rows_user(db, user_id))
        yield rows
        return
    # Gather in bounded pages of 100; dispatch uses reservations for dedupe.
    batch: List[Dict[str, Any]] = []
    for row in _candidate_rows(db, audience, None):
        batch.append(row)
        if len(batch) >= 100:
            yield batch
            batch = []
    if batch:
        yield batch


# Only the producer knows the lifecycle event. A planned stop or target in
# an entry message is NOT evidence that the stop or target was reached.
_SCANNER_EVENT_COPY = {
    "scanner_alert": ("فتح صفقة لحظية جديدة", "active"),
    "scanner_alert_entry": ("فتح صفقة لحظية جديدة", "active"),
    "scanner_alert_cancelled": ("إلغاء أهلية الدخول", "closed"),
    "scanner_alert_protection_exit": ("إغلاق وقائي", "closed"),
    "scanner_alert_target_exit": ("إغلاق إشارة لحظية", "closed"),
    "scanner_alert_target_promotion": ("تحقيق هدف فني", "closed"),
    "scanner_alert_stop_exit": ("تفعيل وقف الخسارة", "closed"),
    "scanner_alert_exit": ("إغلاق إشارة لحظية", "closed"),
}


def _scanner_alert_copy(message: str, service: str) -> Tuple[str, str, str]:
    """Use typed lifecycle events, never infer outcomes from alert prose."""
    event, view = _SCANNER_EVENT_COPY.get(service, ("تحديث الرصد اللحظي", "all"))
    symbols = _symbols_from(message)
    joined = "، ".join(symbols)
    title = f"{joined} — {event}" if joined else event
    if service in {"scanner_alert", "scanner_alert_entry"}:
        body = "تم فتح إشارة لحظية جديدة" + (f" ({joined})" if joined else "")
        body += " — راجع سعر الرصد والهدف والوقف في الفرص. الإشارة ليست تنفيذًا فعليًا."
    else:
        body = event + (f" ({joined})" if joined else "") + " — افتح الفرص لمتابعة التفاصيل."
    return title, body, view


def _symbols_from(message: str) -> List[str]:
    text = re.sub(r"<[^>]+>", " ", message or "")
    found = re.findall(r"#([A-Z][A-Z0-9]{1,9})\b", text) + re.findall(r"\b([A-Z][A-Z0-9]{1,9})\.(?:EGX|SR|SA)\b", text)
    seen: List[str] = []
    for sym in found:
        if sym not in seen:
            seen.append(sym)
    return seen[:6]


def _signal_copy(subkind: str, title: str, body: str, message: str) -> Tuple[str, str]:
    symbols = _symbols_from(message)
    if subkind == "weekly_report":
        text = re.sub(r"[*`]", "", message or "")
        closed = re.search(r"الصفقات المغلقة:\s*(\d+)", text)
        win = re.search(r"نسبة النجاح[^:]*:\s*([\d.]+%)", text)
        avg = re.search(r"متوسط العائد[^:]*:\s*([+-]?[\d.]+%)", text)
        total = re.search(r"العائد التراكمي[^:]*:\s*([+-]?[\d.]+%)", text)
        parts = []
        if closed: parts.append(f"{closed.group(1)} صفقة مغلقة")
        if win: parts.append(f"نسبة نجاح {win.group(1)}")
        if avg: parts.append(f"متوسط عائد {avg.group(1)}")
        if total: parts.append(f"عائد تراكمي {total.group(1)}")
        if parts:
            return (title, "التقرير الأسبوعي: " + "، ".join(parts) + " — افتح ARTORO للتفاصيل.")
        return (title, body)
    if not symbols:
        return (title, body)
    joined = "، ".join(symbols)
    if subkind == "recommendation_new":
        return (f"توصيات جديدة: {joined}", f"صدرت {len(symbols)} توصية جديدة ({joined}) — افتح سجل الصفقات للتفاصيل.")
    if subkind == "recommendation_update":
        return (f"تحديث توصية: {joined}", f"فيه تحديث على توصية {joined} — راجع التفاصيل في ARTORO.")
    if subkind == "recommendation_exit":
        return (f"إغلاق صفقة: {joined}", f"تم إغلاق صفقة {joined} في سجل التداول — راجع التفاصيل في ARTORO.")
    if subkind == "short_swing":
        return (f"صفقات قصيرة: {joined}", f"تحديث الصفقات القصيرة: {joined} — افتح ARTORO للمتابعة.")
    return (title, body)


def recommendation_exit_href(recommendation_id: Any, exchange: Any, *, closed: bool = True) -> str:
    """Only a typed, persisted scan_results id may select a specific closure."""
    value = str(recommendation_id or "")
    market = {"EGX": "egx", "TADAWUL": "tasi", "TASI": "tasi", "SA": "tasi", "SR": "tasi"}.get(str(exchange or "").upper())
    fallback = "/scanner/backtests?tab=closed" if closed else "/scanner/backtests?tab=all"
    if market is None:
        return fallback
    fallback += f"&market={market}"
    if not re.fullmatch(r"[1-9][0-9]{0,18}", value) or int(value) > 9223372036854775807:
        return fallback
    return f"{fallback}&{'closed_id' if closed else 'recommendation_id'}={value}"


def notify_confirmed_manual_medium(db: Any, recommendation_id: Any, decision_id: Any) -> Dict[str, Any]:
    """Dispatch a PRO app notification for the verified, persisted manual entry.

    Server-side only; call after the approved publication path has confirmed
    the active row. Never use for a premarket idea / assumed fill.
    """
    href = recommendation_exit_href(recommendation_id, "EGX", closed=False)
    if "&recommendation_id=" not in href:
        return {"status": "invalid_reference"}
    numeric_id = int(recommendation_id)
    try:
        decision = str(UUID(str(decision_id)))
    except (ValueError, TypeError, AttributeError):
        return {"status": "invalid_reference"}
    try:
        rows = (db.table("scan_results")
                .select("id,exchange,status,signal,is_public,model_name,rich_details")
                .eq("id", numeric_id).eq("exchange", "EGX")
                .eq("status", "open").eq("signal", "BUY").eq("is_public", True)
                .limit(2).execute().data)
        row = rows[0] if isinstance(rows, list) and len(rows) == 1 else None
        if (not isinstance(row, dict) or str(row.get("id")) != str(numeric_id)
                or row.get("exchange") != "EGX" or row.get("status") != "open"
                or row.get("signal") != "BUY" or row.get("is_public") is not True
                or row.get("model_name") != "manual_reviewed"):
            return {"status": "not_confirmed"}
        details = row.get("rich_details")
        source = details.get("recommendation_source") if isinstance(details, dict) else None
        if (not isinstance(source, dict) or source.get("kind") != "manual"
                or source.get("version") != MANUAL_MEDIUM_VERSION
                or source.get("decision_id") != decision):
            return {"status": "not_confirmed"}
        # Watched-plan activation has independent admission authorization.
        # That authorization is NOT consent to send a new BUY notification.
        if source.get("watch_plan_id") is not None or source.get("activation_mode") is not None:
            return {"status": "active_followup_notification_not_approved"}
        try:
            approved_at = datetime.fromisoformat(str(source.get("approved_at") or "").replace("Z", "+00:00"))
        except ValueError:
            return {"status": "not_confirmed"}
        if approved_at.tzinfo is None or approved_at > datetime.now(timezone.utc):
            return {"status": "not_confirmed"}
    except Exception as exc:
        logger.warning("ARTORO manual medium publication not verified (%s)", type(exc).__name__)
        return {"status": "confirmation_unavailable"}
    return dispatch_event(
        db, "signal", f"manual-medium:{numeric_id}", audience="pro",
        subkind="recommendation_new", title="متابعة المدى المتوسط",
        body="اتأكد دخول متابعة المدى المتوسط — افتح ARTORO للتفاصيل.",
        href=href, source=MANUAL_MEDIUM_SOURCE,
    )


def notify_approved_medium_followup(db: Any, plan_id: Any, *, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Send a pending followup in the dedicated 07:00 Cairo morning slot only."""
    try:
        exact_id = str(UUID(str(plan_id)))
    except (ValueError, TypeError, AttributeError):
        return {"status": "invalid_reference"}
    instant = now if now is not None else datetime.now(timezone.utc)
    if not isinstance(instant, datetime) or instant.tzinfo is None or instant.utcoffset() is None:
        return {"status": "invalid_clock"}
    cairo = instant.astimezone(ZoneInfo("Africa/Cairo"))
    # Approval/home visibility is independent of the customer's requested
    # morning push slot. A delayed operator run must not notify at opening.
    if cairo.hour != 7 or cairo.minute >= 3:
        return {"status": "outside_notification_window"}
    try:
        from api.manual_medium import CheckpointLedger, read_approved_manual_plan
        plan = read_approved_manual_plan(
            CheckpointLedger(db), exact_id, instant, has_site_pro=True, require_morning_dispatch=True,
        )
    except Exception as exc:
        logger.warning("ARTORO pending followup not verified (%s)", type(exc).__name__)
        return {"status": "confirmation_unavailable"}
    if (not isinstance(plan, dict) or plan.get("id") != exact_id
            or plan.get("kind") != "manual_conditional_plan" or plan.get("status") != "pending"
            or plan.get("exchange") != "EGX" or plan.get("needs_confirmation") is not True):
        return {"status": "not_confirmed"}
    return dispatch_event(
        db, "signal", f"medium-followup:{exact_id}", audience="pro",
        subkind="medium_followup", title="متابعة جديدة",
        body="متابعة للمدى المتوسط، الدخول مشروط — افتح ARTORO للتفاصيل.",
        href=f"/?market=egx&followup_id={exact_id}#medium-followups",
        source=MANUAL_MEDIUM_SOURCE,
    )


def report_notification_href(db: Any, day: str, kind: str) -> str:
    """Match the archive publication contract without querying the full archive."""
    fallback = "/reports?market=egx"
    if kind not in {"market", "outlook", "no_buy", "weekly"}:
        return fallback
    try:
        from datetime import date
        from zoneinfo import ZoneInfo
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) or date.fromisoformat(day) < date(2026, 10, 4):
            return fallback
        records = (db.table("daily_social_reports")
                   .select("session_date,kind,content,status,validation,job_run_id")
                   .eq("session_date", day).eq("kind", kind).eq("status", "ready")
                   .eq("validation->>ok", "true").limit(1).execute().data or [])
        row = records[0] if len(records) == 1 else None
        if (not row or row.get("session_date") != day or row.get("kind") != kind
                or row.get("status") != "ready" or not str(row.get("content") or "").strip()
                or not isinstance(row.get("validation"), dict) or row["validation"].get("ok") is not True):
            return fallback
        if kind == "market":
            from api.daily_job_outcome import effective_daily_steps
            if not row.get("job_run_id"):
                return fallback
            jobs = (db.table("daily_job_runs").select("id,status,job_type,started_at,steps")
                    .eq("id", row["job_run_id"]).limit(1).execute().data or [])
            job = jobs[0] if len(jobs) == 1 else None
            if (not job or job.get("id") != row["job_run_id"]
                    or job.get("status") != "completed" or job.get("job_type") != "daily_bot"):
                return fallback
            job_day = datetime.fromisoformat(str(job.get("started_at") or "").replace("Z", "+00:00")).astimezone(ZoneInfo("Africa/Cairo")).date().isoformat()
            raw_steps = job.get("steps")
            if isinstance(raw_steps, str):
                raw_steps = json.loads(raw_steps)
            if not isinstance(raw_steps, list):
                return fallback
            steps = effective_daily_steps(raw_steps)
            statuses = {step.get("step"): step.get("status") for step in steps}
            sync = next((step for step in steps if step.get("step") == "sync_prices"), {})
            prices_ok = sync.get("status") == "success"
            if not prices_ok and sync.get("status") in {"failed", "partial"}:
                coverage = re.search(r"(?:Synced|Recovered)\s+(\d+)\s*/\s*(\d+)", str(sync.get("details") or ""))
                prices_ok = bool(coverage and int(coverage.group(2)) > 0
                                 and int(coverage.group(1)) / int(coverage.group(2)) >= 0.8)
            if (job_day != day or not prices_ok
                    or statuses.get("calculate_indicators") != "success"
                    or statuses.get("refresh_market_status") != "success"):
                return fallback
        return f"/reports/{day}/{kind}?market=egx"
    except Exception:
        return fallback


def notify_from_telegram_delivery(db: Any, message: str, service_type: str,
                                  channel_label: str, *, recommendation_id: Any = None,
                                  recommendation_exchange: Any = None) -> Dict[str, Any]:
    """Mirror a successful Telegram channel delivery to the matching app audience."""
    try:
        service = (service_type or "").strip()
        if not service or service in SKIPPED_SERVICE_TYPES or service.endswith(("_digest", "_job_report", "_run_report", "similarity_report")):
            return {"status": "skipped"}
        if service.startswith("step_failure"):
            return {"status": "skipped"}
        rule = next((mapping for prefix, mapping in TELEGRAM_RULES if service.startswith(prefix)), None)
        if not rule:
            return {"status": "skipped"}
        label = (channel_label or "").upper()
        if "VIP" in label:
            audience = "pro"
        elif "FREE" in label:
            audience = "free"
        else:
            return {"status": "skipped"}
        kind, subkind, title, body, href = rule
        if subkind == "recommendation_exit":
            href = recommendation_exit_href(recommendation_id, recommendation_exchange)
        elif subkind == "recommendation_update":
            href = recommendation_exit_href(recommendation_id, recommendation_exchange, closed=False)
        elif subkind == "short_swing":
            view = "closed" if service.endswith("_exit") else "all" if service.endswith("_update") else "active"
            href = f"/scanner/backtests?tab=short_swings&view={view}&market=egx"
        elif subkind == "scanner_alert":
            title, body, view = _scanner_alert_copy(message, service)
            href = f"/scanner/backtests?tab=fast_scanner&view={view}&market=egx"
        if subkind != "scanner_alert" and not (subkind in {"recommendation_exit", "recommendation_update"} and audience == "free"):
            title, body = _signal_copy(subkind, title, body, message)
        report_kind = {"market_outlook": "outlook", "daily_report": "market",
                       "no_buy": "no_buy", "weekly_report": "weekly"}.get(subkind)
        if report_kind:
            day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            try:
                from zoneinfo import ZoneInfo
                day = datetime.now(ZoneInfo("Africa/Cairo")).strftime("%Y-%m-%d")
            except Exception:
                pass
            # Prefer the date written in our own Telegram text (weekly period
            # end, buy-hold session) over the send day.
            dates = re.findall(r"\b(\d{4}-\d{2}-\d{2})\b", message or "")
            if dates and subkind in {"no_buy", "weekly_report"}:
                day = dates[-1]
            href = report_notification_href(db, day, report_kind)
            if href == "/reports?market=egx":
                body = "افتح أرشيف تقارير السوق في ARTORO لمراجعة التقارير المتاحة."
            elif subkind == "daily_report":
                title = f"التقرير اليومي — {day}"
                body = f"تقرير إغلاق السوق لجلسة {day} جاهز — افتح ARTORO لقراءته."
        # Two recommendations on the same stock can have identical text.
        # Distinguish exact close records without exposing their ids in the event key.
        digest_input = (message or "") + (f"\n{href}" if subkind in {"recommendation_exit", "recommendation_update"} and ("&closed_id=" in href or "&recommendation_id=" in href) else "")
        digest = hashlib.sha256(digest_input.encode("utf-8")).hexdigest()[:16]
        key_service = service
        # Keep reservation keys stable when the producer adds precise event types.
        if service in {"scanner_alert_entry", "scanner_alert_cancelled"}:
            key_service = "scanner_alert"
        elif service in {"scanner_alert_protection_exit", "scanner_alert_target_exit",
                         "scanner_alert_target_promotion", "scanner_alert_stop_exit"}:
            key_service = "scanner_alert_exit"
        event_key = f"tg:{key_service}:{_cairo_date()}:{digest}"[:160]
        return dispatch_event(db, kind, event_key, audience=audience, subkind=subkind,
                              title=title, body=body, href=href, source="telegram")
    except Exception as exc:
        logger.warning("ARTORO telegram->push mapping failed (%s)", type(exc).__name__)
        return {"status": "failed"}


def notify_daily_report(db: Any, day: str, dry_run: bool = False) -> Dict[str, Any]:
    if dry_run:
        return {"status": "skipped"}
    href = report_notification_href(db, str(day), "market")
    return dispatch_event(
        db, "daily_report", f"daily_report:{day}", audience="all",
        subkind="daily_report", title=f"التقرير اليومي — {day}",
        body=(f"تقرير إغلاق السوق لجلسة {day} جاهز — افتح ARTORO لقراءته."
              if href != "/reports?market=egx" else "افتح أرشيف تقارير السوق في ARTORO لمراجعة التقارير المتاحة."),
        href=href,
        source="daily_report",
    )


@lru_cache(maxsize=1)
def _database():
    from supabase import create_client
    url = os.getenv("SUPABASE_URL") or os.getenv("NEXT_PUBLIC_SUPABASE_URL")
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("SUPABASE_SERVICE_KEY")
    if not url or not key:
        raise RuntimeError("ARTORO push database is not configured")
    return create_client(url, key)


def automation_device(user_id: Any) -> bool:
    try:
        settings = _settings()
        if not settings:
            return False
        target = str(UUID(str(user_id)))
        if settings[1] and settings[1] != target:
            return False
        return any(str(row.get("user_id")) == target for row in _all_devices(_database()))
    except Exception as exc:
        logger.warning("ARTORO native push device lookup failed (%s)", type(exc).__name__)
        return False


def automation_finished(user_id: Any, event_key: str, *, session_id: Any = None,
                        message_id: Any = None, automation_name: Any = None) -> bool:
    try:
        href = "/chat"
        if session_id is not None or message_id is not None:
            session = str(session_id or "")
            message = str(message_id or "")
            try:
                session = str(UUID(session))
            except ValueError:
                return False
            if not (message.isdigit() or _is_uuid(message)):
                return False
            href = f"/chat/automation/{session}/{message}"
        name = str(automation_name or "").strip()[:80]
        title = f"الأتمتة: {name}" if name else "الأتمتة المجدولة"
        body = (f"أتمتة «{name}» خلصت — افتح ARTORO لمراجعة النتيجة." if name
                else "الأتمتة الشخصية خلصت — افتح ARTORO لمراجعة النتيجة.")
        result = dispatch_event(
            _database(), "automation", event_key, user_id=user_id,
            subkind="automation", title=title, body=body,
            href=href, source="automation",
        )
        return bool(result.get("accepted"))
    except Exception as exc:
        logger.warning("ARTORO native push automation failed (%s)", type(exc).__name__)
        return False


def _is_uuid(value: str) -> bool:
    try:
        UUID(value)
        return True
    except ValueError:
        return False


def health(check_auth: bool = False) -> Dict[str, Any]:
    settings = _settings()
    configured = bool(os.getenv("FIREBASE_SERVICE_ACCOUNT_JSON")) or os.getenv("GOOGLE_APPLICATION_CREDENTIALS") is not None
    result: Dict[str, Any] = {
        "enabled": settings is not None,
        "mode": os.getenv("ARTORO_ANDROID_PUSH_MODE", ""),
        "package": os.getenv("ARTORO_ANDROID_PUSH_PACKAGE", ""),
        "firebase_configured": configured,
    }
    if check_auth:
        try:
            _access_token()
            result["firebase_auth"] = True
        except Exception as exc:
            result["firebase_auth"] = False
            result["firebase_error"] = type(exc).__name__
    return result
