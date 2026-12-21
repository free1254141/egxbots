"""Owner-scoped, deterministic portfolio goals. No trades are performed here."""
from datetime import date, datetime, timedelta, timezone
from math import isfinite
from typing import Any, Dict, Optional
from uuid import UUID
from zoneinfo import ZoneInfo

CAIRO_TZ = ZoneInfo("Africa/Cairo")


def _progress(kind: str, baseline: float, target: float, current: float) -> float:
    if kind == "portfolio_position_count":
        if current <= target:
            return 100.0
        if baseline <= target:
            return 0.0
        return round(max(0.0, min(100.0, 100 * (baseline - current) / (baseline - target))), 2)
    if current >= target:
        return 100.0
    if baseline >= target:
        return 0.0
    return round(max(0.0, min(100.0, 100 * (current - baseline) / (target - baseline))), 2)


def _measure(sb: Any, user_id: str, kind: str) -> float:
    if kind == "portfolio_position_count":
        rows = (sb.from_("positions").select("symbol,quantity")
                .eq("user_id", user_id).eq("status", "open").limit(1000).execute()).data or []
        if len(rows) >= 1000:
            raise ValueError("too_many_positions_to_measure")
        return float(len({r["symbol"] for r in rows if float(r.get("quantity") or 0) > 0}))
    row = (sb.from_("profiles").select("cash_balance").eq("id", user_id).limit(1).execute()).data or []
    if not row:
        raise ValueError("profile_unavailable")
    return float(row[0].get("cash_balance") or 0)


def manage_goal(sb: Any, user_id: Optional[str], operation: str, *, goal_id: Optional[str] = None,
                kind: Optional[str] = None, title: Optional[str] = None, target: Optional[float] = None,
                deadline: Optional[str] = None, plan_summary: Optional[str] = None,
                reason: Optional[str] = None) -> Dict[str, Any]:
    if not user_id:
        return {"status": "error", "message": "يلزم تسجيل الدخول لإدارة الأهداف."}
    try:
        op = (operation or "list").strip().lower()
        if op == "list":
            rows = (sb.from_("user_goals").select("id,kind,title,target,baseline,deadline,status,created_at")
                    .eq("user_id", user_id).order("created_at", desc=True).limit(20).execute()).data or []
            measurements = {}
            for row in rows:
                if row["status"] in ("active", "paused") and row["kind"] not in measurements:
                    measurements[row["kind"]] = _measure(sb, user_id, row["kind"])
                if row["status"] in ("active", "paused"):
                    row["progress_pct"] = _progress(row["kind"], float(row["baseline"]),
                                                    float(row["target"]), measurements[row["kind"]])
                elif row["status"] == "completed":
                    row["progress_pct"] = 100.0
            return {"status": "success", "goals": rows}
        if op == "create":
            if kind not in ("portfolio_position_count", "portfolio_cash_floor"):
                raise ValueError("unsupported_goal_kind")
            if not title or not 3 <= len(title.strip()) <= 160 or target is None or not isfinite(float(target)) or float(target) < 0:
                raise ValueError("invalid_goal")
            due = date.fromisoformat(deadline or "")
            if due <= datetime.now(CAIRO_TZ).date():
                raise ValueError("deadline_must_be_future")
            baseline = _measure(sb, user_id, kind)
            if kind == "portfolio_position_count" and (int(target) != float(target) or float(target) >= baseline):
                raise ValueError("target_must_reduce_position_count")
            if kind == "portfolio_cash_floor" and float(target) <= baseline:
                raise ValueError("target_must_exceed_current_cash")
            row = (sb.from_("user_goals").insert({"user_id": user_id, "kind": kind,
                   "title": title.strip(), "target": float(target), "baseline": baseline,
                   "deadline": due.isoformat()}).execute()).data
            return {"status": "success", "goal": row[0] if row else None}
        UUID(goal_id or "")
        found = (sb.from_("user_goals").select("id,kind,title,target,baseline,deadline,status,created_at")
                 .eq("id", goal_id).eq("user_id", user_id).limit(1).execute()).data or []
        if not found:
            return {"status": "error", "message": "الهدف غير موجود."}
        goal = found[0]
        if op == "history":
            observations = (sb.from_("goal_observations")
                            .select("measured_at,value,progress_pct,explanation")
                            .eq("goal_id", goal_id).eq("user_id", user_id)
                            .order("measured_at", desc=True).limit(20).execute()).data or []
            plans = (sb.from_("goal_plans").select("created_at,plan_summary,reason")
                     .eq("goal_id", goal_id).eq("user_id", user_id)
                     .order("created_at", desc=True).limit(10).execute()).data or []
            return {"status": "success", "goal": goal, "observations": observations,
                    "plans": plans}
        if op == "replan":
            if goal["status"] != "active" or not plan_summary or not reason:
                raise ValueError("active_goal_and_reason_required")
            if not 10 <= len(plan_summary.strip()) <= 1000 or not 5 <= len(reason.strip()) <= 500:
                raise ValueError("invalid_plan")
            row = (sb.from_("goal_plans").insert({"goal_id": goal_id, "user_id": user_id,
                   "plan_summary": plan_summary.strip(), "reason": reason.strip()}).execute()).data
            return {"status": "success", "plan": row[0] if row else None,
                    "message": "حفظت خطة المتابعة الجديدة. لم أغير أي مركز في المحفظة."}
        if op in ("pause", "resume", "cancel"):
            allowed = {"pause": ("active", "paused"), "resume": ("paused", "active"),
                       "cancel": ("active", "cancelled")}
            before, after = allowed[op]
            if goal["status"] != before and not (op == "cancel" and goal["status"] == "paused"):
                raise ValueError("invalid_goal_transition")
            sb.from_("user_goals").update({"status": after, "updated_at": datetime.now(timezone.utc).isoformat()}).eq("id", goal_id).eq("user_id", user_id).execute()
            return {"status": "success", "goal_id": goal_id, "goal_status": after}
        if op == "evaluate":
            if goal["status"] != "active":
                return {"status": "success", "goal": goal, "message": "الهدف غير نشط."}
            value = _measure(sb, user_id, goal["kind"])
            pct = _progress(goal["kind"], float(goal["baseline"]), float(goal["target"]), value)
            state = "completed" if pct == 100 else ("expired" if date.fromisoformat(goal["deadline"]) < datetime.now(CAIRO_TZ).date() else "active")
            explanation = f"القيمة الحالية {value:g}، الهدف {float(goal['target']):g}، التقدم {pct:g}%."
            # Compare against the latest observation at least 7 days old, not
            # merely the previous one: with daily measurements the previous
            # row is ~1 day old, so a latest-row comparison could never
            # detect a week without improvement.
            now_utc = datetime.now(timezone.utc)
            cutoff = now_utc - timedelta(days=7)
            history = (sb.from_("goal_observations").select("measured_at,progress_pct")
                       .eq("goal_id", goal_id).eq("user_id", user_id)
                       .order("measured_at", desc=True).limit(60).execute()).data or []
            week_ago = None
            for obs in history:
                try:
                    measured = datetime.fromisoformat(
                        str(obs["measured_at"]).replace("Z", "+00:00"))
                except (TypeError, ValueError):
                    continue
                if measured.tzinfo is None:
                    measured = measured.replace(tzinfo=timezone.utc)
                if measured <= cutoff:
                    week_ago = obs
                    break
            progress_7d_ago = float(week_ago["progress_pct"]) if week_ago else None
            if progress_7d_ago is None:
                # No observation that old: fall back to goal creation when
                # the goal itself is at least a week old (progress was 0
                # at baseline by construction).
                try:
                    created = datetime.fromisoformat(
                        str(goal.get("created_at") or "").replace("Z", "+00:00"))
                    if created.tzinfo is None:
                        created = created.replace(tzinfo=timezone.utc)
                    if created <= cutoff:
                        progress_7d_ago = 0.0
                except (TypeError, ValueError):
                    pass
            progress_delta_7d = (
                round(pct - progress_7d_ago, 2) if progress_7d_ago is not None else None
            )
            review_needed = bool(
                state == "active"
                and progress_delta_7d is not None
                and progress_delta_7d <= 0
            )
            sb.from_("goal_observations").insert({"goal_id": goal_id, "user_id": user_id,
                 "value": value, "progress_pct": pct, "explanation": explanation}).execute()
            if state != "active":
                sb.from_("user_goals").update({"status": state}).eq("id", goal_id).eq("user_id", user_id).execute()
            return {"status": "success", "goal_id": goal_id, "goal_status": state,
                    "value": value, "progress_pct": pct, "explanation": explanation,
                    "review_needed": review_needed,
                    "progress_7d_ago_pct": progress_7d_ago,
                    "progress_delta_7d_pct": progress_delta_7d,
                    "suggested_next_step": ("راجع القيود والخطة مع المستخدم قبل اقتراح تعديلها."
                                            if review_needed else None)}
        raise ValueError("unsupported_operation")
    except (ValueError, TypeError) as exc:
        return {"status": "error", "message": str(exc)}
    except Exception:
        return {"status": "error", "message": "تعذر حفظ أو تقييم الهدف. لم أؤكد تنفيذ العملية."}


def evaluate_user_goals(sb: Any, user_id: str) -> list[Dict[str, Any]]:
    """Evaluate a bounded set of active goals after an account event."""
    rows = (sb.from_("user_goals").select("id").eq("user_id", user_id)
            .eq("status", "active").limit(10).execute()).data or []
    return [manage_goal(sb, user_id, "evaluate", goal_id=row["id"]) for row in rows]
