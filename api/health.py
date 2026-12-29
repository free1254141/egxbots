import asyncio
import hmac
import os
import time
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Query, Request

router = APIRouter()


@router.get("/health")
@router.head("/health")
async def health():
    return {"status": "ok"}


def _require_admin_key(x_admin_key: str) -> None:
    expected = os.getenv("ADMIN_SECRET_KEY", "")
    if not expected or not hmac.compare_digest(x_admin_key, expected):
        raise HTTPException(status_code=404)


@router.get("/api/artoro-push/health")
async def artoro_push_health(
    check_auth: bool = Query(default=False),
    x_admin_key: str = Header(default=""),
):
    _require_admin_key(x_admin_key)
    from api.artoro_native_push import health as push_health
    return await asyncio.to_thread(push_health, check_auth)


@router.post("/api/artoro-push/dispatch")
async def artoro_push_dispatch(request: Request, x_admin_key: str = Header(default="")):
    """Authorized internal trigger used for operator verification and broadcasts."""
    _require_admin_key(x_admin_key)
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=400)
    action = str(body.get("action") or "")
    from api.artoro_native_push import _database, dispatch_event

    if action == "employee_test":
        try:
            user_id = str(UUID(str(body.get("user_id"))))
        except ValueError:
            raise HTTPException(status_code=400)
        event_key = f"hf_test:{user_id}:{int(time.time())}"
        return await asyncio.to_thread(
            dispatch_event, _database(), "artoro_native_test", event_key,
            user_id=user_id, subkind="test", title="إشعار تجريبي",
            body="إشعار تجريبي من ARTORO — الإشعارات شغالة.",
            href="/profile/android-push", source="hf_admin_test",
        )

    if action == "approved_medium_followup":
        from api.artoro_native_push import notify_approved_medium_followup
        # Admin gate above; the helper rereads a single approved checkpoint.
        # Never accept caller-supplied ticker, title, price, audience or href.
        return await asyncio.to_thread(
            notify_approved_medium_followup, _database(), body.get("plan_id"),
        )

    if action == "confirmed_manual_medium":
        from api.artoro_native_push import notify_confirmed_manual_medium
        return await asyncio.to_thread(
            notify_confirmed_manual_medium, _database(),
            body.get("recommendation_id"), body.get("decision_id"),
        )

    if action == "broadcast_activation":
        event_key = str(body.get("event_key") or f"activation:{int(time.time())}")
        return await asyncio.to_thread(
            dispatch_event, _database(), "signal", event_key,
            audience="all", subkind="update",
            title="إشعارات ARTORO اتفعلت",
            body="إشعارات ARTORO بقت شغالة على حسابك — هتوصلك التقارير والتنبيهات المهمة.",
            href="/profile/android-push", source="hf_admin_activation",
        )

    raise HTTPException(status_code=400)
