"""Administrative staging via the existing same-origin Admin proxy."""
from datetime import datetime, timezone
import hmac
import os
from typing import Literal
from uuid import UUID

from fastapi import Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from api.manual_medium import ApprovedWatchList, ReviewedPlan
from api.manual_medium_service import admin_stage_reviewed_watch


class CloseRuleInput(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)
    metric: Literal["adx_14","cmf_20","r_vol","close_to_ema50"]
    minimum: float


class WatchPlanInput(BaseModel):
    model_config=ConfigDict(extra="forbid")
    symbol: str=Field(pattern=r"^[A-Z][A-Z0-9_]{0,14}$")
    entry_trigger: str=Field(min_length=1,max_length=18)
    entry_ceiling: str=Field(min_length=1,max_length=18)
    target: str=Field(min_length=1,max_length=18)
    stop: str=Field(min_length=1,max_length=18)
    reason_ar: str=Field(min_length=8,max_length=500)
    conditions_ar: list[str]=Field(min_length=1,max_length=4)
    resistance_levels: list[str]=Field(default_factory=list,max_length=5)
    close_rules: list[CloseRuleInput]=Field(default_factory=list,max_length=4)


class ApprovedWatchInput(BaseModel):
    model_config=ConfigDict(extra="forbid")
    confirm_scope: Literal["publish_pending_egx_followups"]
    decision_id: UUID
    session: str=Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    approved_at: datetime
    vip_dispatch_at: datetime | None=None
    items: list[WatchPlanInput]=Field(min_length=1,max_length=5)


def bind_manual_medium_admin(router):
    @router.post("/daily-jobs/manual-medium-watch")
    def stage_manual_medium_watch(payload: ApprovedWatchInput, x_admin_key: str | None=Header(default=None)):
        # Existing requireAdmin web proxy supplies this header. A cron bearer
        # accepted for other admin automation cannot approve user-facing watches.
        expected=os.getenv("ADMIN_SECRET_KEY","").strip()
        if not expected or not x_admin_key or not hmac.compare_digest(x_admin_key.strip(),expected):
            raise HTTPException(status_code=403,detail="Authenticated admin portal required")
        now=datetime.now(timezone.utc)
        if (payload.approved_at.tzinfo is None or (payload.vip_dispatch_at and payload.vip_dispatch_at.tzinfo is None)):
            raise HTTPException(status_code=422,detail="timezone_required")
        try:
            from api import stock_ai
            stock_ai._init_supabase()
            if not stock_ai.supabase:
                raise RuntimeError("approved project unavailable")
            request=ApprovedWatchList(payload.decision_id,payload.session,payload.approved_at,
                    tuple(ReviewedPlan(r.symbol,r.entry_trigger,r.target,r.stop,r.reason_ar,r.entry_ceiling,
                                        tuple(r.conditions_ar),tuple(r.resistance_levels),
                                        tuple((rule.metric,rule.minimum) for rule in r.close_rules))
                          for r in payload.items),payload.vip_dispatch_at)
            outcome=admin_stage_reviewed_watch(stock_ai.supabase,request,now=now)
            ok=outcome.get("status") in {"staged","already_staged"}
            return JSONResponse(outcome,status_code=200 if ok else 409,
                                headers={"Cache-Control":"private, no-store"})
        except Exception as exc:
            print(f"[MANUAL_MEDIUM] Pending stage unavailable ({type(exc).__name__})")
            return JSONResponse({"status":"unavailable","reason":"trusted_evidence_or_write_unavailable"},
                                status_code=503,headers={"Cache-Control":"private,no-store"})

    return stage_manual_medium_watch
