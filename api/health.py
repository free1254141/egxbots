import asyncio
import hmac
import os

from fastapi import APIRouter, Header, HTTPException, Query

router = APIRouter()


@router.get("/health")
@router.head("/health")
async def health():
    return {"status": "ok"}


@router.get("/api/artoro-push/health")
async def artoro_push_health(
    check_auth: bool = Query(default=False),
    x_admin_key: str = Header(default=""),
):
    expected = os.getenv("ADMIN_SECRET_KEY", "")
    if not expected or not hmac.compare_digest(x_admin_key, expected):
        raise HTTPException(status_code=404)
    from api.artoro_native_push import health as push_health
    return await asyncio.to_thread(push_health, check_auth)
