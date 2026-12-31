"""
Daily Job Scheduler — runs separate midday market refresh and full after-close jobs.
Starts as a daemon thread on server startup (like tech_alerts_scheduler).
"""
import os
import json
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, Any, List, Optional
from api.daily_job_outcome import scheduler_result_status


_scheduler_state: Dict[str, Any] = {
    "enabled": True,
    "morning_run_time": "10:15",
    "midday_run_time": "12:15",
    "run_time": "17:00",  # Cairo time — after market close
    "timezone": "Africa/Cairo",
    # Python weekday numbering: Monday=0 .. Sunday=6.
    # Sunday-Thursday is therefore [0, 1, 2, 3, 6].
    "active_days": [0, 1, 2, 3, 6],
    "model_filter": "adaptive",
    "status": "idle",
    "next_run_at": None,
    "last_run_at": None,
    "last_run_status": None,
    "last_run_job_id": None,
    "total_runs": 0,
    "total_failed": 0,
    # Independent Saudi (Tadawul / TASI) schedule in Asia/Riyadh
    "saudi_enabled": True,
    "saudi_morning_run_time": "10:20",
    "saudi_midday_run_time": "12:45",
    "saudi_close_run_time": "15:25",
    "saudi_timezone": "Asia/Riyadh",
    "saudi_active_days": [0, 1, 2, 3, 6],
    "saudi_status": "idle",
    "saudi_next_run_at": None,
    "saudi_last_run_at": None,
    "saudi_last_run_status": None,
    "saudi_last_run_job_id": None,
    # Independent UAE Friday (DFM/ADX) & Global Metals (COMMODITIES) schedule
    "gcc_enabled": True,
    "uae_friday_close_time": "15:30",  # Asia/Dubai (Fri after DFM/ADX close)
    "metals_close_time_utc": "22:15",  # UTC (Mon-Fri after COMEX settlement)
    "gcc_status": "idle",
    "gcc_current_mode": None,
    "gcc_last_run_at": None,
    "gcc_last_run_status": None,
    "gcc_last_run_job_id": None,
}
_run_history: List[Dict[str, Any]] = []
_scheduler_lock = threading.RLock()
_saudi_scheduler_lock = threading.RLock()
_gcc_scheduler_lock = threading.RLock()
_scheduler_thread = None
_manual_watch_notification_thread = None
_stop_event = threading.Event()
_last_recommendation_retry_at = time.monotonic()
_last_vip_revocation_at = time.monotonic()
# Start each periodic worker on its interval, not at startup. A Space restart
# used to trigger an immediate reminder/marketing pass every time.
_last_subscription_reminders_at = time.monotonic()
_last_marketing_lifecycle_at = time.monotonic()
_last_short_swings_retry_at = time.monotonic()
# Payment health: reconcile gateway state and rescue abandoned checkouts.
_last_easykash_reconcile_at = time.monotonic()
_last_abandoned_recovery_at = time.monotonic()
# Founder price-lock winback: the job guards the Cairo send window and a
# once-per-Cairo-day dedupe itself, so 0.0 just means "evaluate on first tick".
_last_founder_winback_at = 0.0
# Per-expiry admin alert: runs once per Cairo day after the second (close)
# daily run, including Friday and Saturday; paid subscribers only.
_last_expired_subscription_alert_date: Optional[str] = None
_last_phase_attempts = {}
_saudi_last_phase_attempts = {}
_gcc_last_phase_attempts = {}
_completed_phases = set()
_DEFAULT_STALE_RUN_MINUTES = 90


def _positive_interval_seconds(name: str, default: int, minimum: int = 60) -> int:
    """Read a polling interval without allowing an accidental tight loop."""
    try:
        return max(minimum, int(os.getenv(name, str(default))))
    except (TypeError, ValueError):
        return default

CONFIG_PATH = os.path.join(os.path.dirname(__file__), "..", "daily_job_config.json")


def _load_config():
    try:
        if os.path.exists(CONFIG_PATH):
            with open(CONFIG_PATH, "r") as f:
                loaded = json.load(f)
                _scheduler_state.update(loaded)
    except Exception:
        pass


def _save_config():
    try:
        with open(CONFIG_PATH, "w") as f:
            json.dump({
                "enabled": _scheduler_state["enabled"],
                "run_time": _scheduler_state["run_time"],
                "midday_run_time": _scheduler_state["midday_run_time"],
                "active_days": _scheduler_state["active_days"],
                "model_filter": _scheduler_state.get("model_filter", "adaptive"),
                "auto_dispatch_daily_reports": bool(_scheduler_state.get("auto_dispatch_daily_reports", True)),
            }, f, indent=2)
    except Exception:
        pass


def _load_env_files_once():
    try:
        from dotenv import load_dotenv
        repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        load_dotenv(os.path.join(repo_root, "web", ".env.local"), override=False)
        load_dotenv(os.path.join(repo_root, ".env"), override=False)
    except Exception:
        pass


_load_env_files_once()
_load_config()


def _now_cairo() -> datetime:
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Africa/Cairo"))
    except Exception:
        return datetime.utcnow() + timedelta(hours=3)


# Renewal reminders and cart rescue are not time-critical; a 03:00 Cairo send
# only burns trust and deliverability. Time-critical funnels (checkout nudge,
# trial welcome) are handled inside marketing_lifecycle and are not gated here.
SEND_WINDOW_START_HOUR = 10  # Cairo, inclusive
SEND_WINDOW_END_HOUR = 20    # Cairo, exclusive


def _cairo_send_window_open(now: Optional[datetime] = None) -> bool:
    """True inside the 10:00-20:00 Cairo window used for user-facing sends."""
    cairo_now = now or _now_cairo()
    return SEND_WINDOW_START_HOUR <= cairo_now.hour < SEND_WINDOW_END_HOUR


def _now_riyadh() -> datetime:
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Asia/Riyadh"))
    except Exception:
        return datetime.now(timezone(timedelta(hours=3)))


def _now_dubai() -> datetime:
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Asia/Dubai"))
    except Exception:
        return datetime.now(timezone(timedelta(hours=4)))


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _parse_run_timestamp(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _run_last_activity_at(row: Dict[str, Any]) -> Optional[datetime]:
    """Use the newest persisted step heartbeat, with ``started_at`` as fallback."""
    timestamps = [_parse_run_timestamp(row.get("started_at"))]
    steps = row.get("steps") or []
    if isinstance(steps, str):
        try:
            steps = json.loads(steps)
        except (TypeError, ValueError):
            steps = []
    if isinstance(steps, list):
        timestamps.extend(
            _parse_run_timestamp(step.get("timestamp"))
            for step in steps
            if isinstance(step, dict)
        )
    valid = [timestamp for timestamp in timestamps if timestamp is not None]
    return max(valid) if valid else None


def _stale_run_after_minutes() -> int:
    try:
        return max(30, int(os.getenv("DAILY_JOB_STALE_RUN_MINUTES", str(_DEFAULT_STALE_RUN_MINUTES))))
    except (TypeError, ValueError):
        return _DEFAULT_STALE_RUN_MINUTES


def _has_executable_steps(row: Dict[str, Any]) -> bool:
    steps = row.get("steps") or []
    if isinstance(steps, str):
        try:
            steps = json.loads(steps)
        except (TypeError, ValueError):
            steps = []
    if isinstance(steps, list):
        return any(isinstance(step, dict) and bool(step.get("step")) for step in steps)
    return False


def _job_ran_today(today: str, job_type: str, local_tz, cache_key: str) -> bool:
    """Check the durable ledger for any market/phase and recover stale runs."""
    if cache_key in _completed_phases:
        return True
    try:
        from api.stock_ai import _init_supabase, supabase
        _init_supabase()
        if not supabase:
            return True  # Unavailable durable ledger must not grant a new run.
        local_start = datetime.fromisoformat(today).replace(tzinfo=local_tz)
        utc_start = local_start.astimezone(timezone.utc)
        utc_end = (local_start + timedelta(days=1)).astimezone(timezone.utc)
        result = (
            supabase.table("daily_job_runs")
            .select("id,status,started_at,steps")
            .eq("job_type", job_type)
            .gte("started_at", utc_start.isoformat())
            .lt("started_at", utc_end.isoformat())
            .in_("status", ["running", "completed", "failed"])
            .order("started_at", desc=True)
            .limit(10)
            .execute()
        )
        now_utc = datetime.now(timezone.utc)
        stale_after = timedelta(minutes=_stale_run_after_minutes())
        has_completed_run = False
        has_active_run = False
        for row in result.data or []:
            if row.get("status") == "completed":
                has_completed_run = True
                continue
            if row.get("status") == "failed":
                if _has_executable_steps(row):
                    has_completed_run = True
                continue
            if row.get("status") != "running":
                continue
            last_activity = _run_last_activity_at(row)
            if last_activity and now_utc - last_activity < stale_after:
                has_active_run = True
                continue

            run_id = row.get("id")
            if run_id:
                stale_minutes = int((now_utc - (last_activity or now_utc)).total_seconds() // 60)
                stale_reason = f"Scheduler recovery: no job heartbeat for {stale_minutes} minutes."
                try:
                    supabase.table("daily_job_runs").update({
                        "status": "failed",
                        "completed_at": now_utc.isoformat(),
                        "error": stale_reason,
                    }).eq("id", run_id).eq("status", "running").execute()
                    if _has_executable_steps(row):
                        has_completed_run = True  # Resume its failed stages; do not replay the whole job.
                    print(f"[DAILY-JOB-SCHEDULER] Marked stale run {run_id} as failed.")
                except Exception as cleanup_error:
                    print(f"[DAILY-JOB-SCHEDULER] Could not mark stale run {run_id} failed: {cleanup_error}")
        if has_completed_run:
            _completed_phases.add(cache_key)
        return has_completed_run or has_active_run
    except Exception as exc:
        print(f"[DAILY-JOB-SCHEDULER] Durable run check failed: {exc}")
        return True


def _daily_job_ran_today(today: str, phase: str = "close") -> bool:
    job_type = "daily_morning" if phase == "morning" else ("daily_midday" if phase == "midday" else "daily_bot")
    return _job_ran_today(today, job_type, _now_cairo().tzinfo, f"{today}:{phase}")


def _saudi_job_ran_today(today: str, phase: str = "close") -> bool:
    job_type = "saudi_morning" if phase == "morning" else ("saudi_midday" if phase == "midday" else "saudi_close")
    return _job_ran_today(today, job_type, _now_riyadh().tzinfo, f"saudi:{today}:{phase}")


def _minutes(value):
    hour, minute = map(int, str(value).split(":"))
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        raise ValueError("Invalid schedule time")
    return hour * 60 + minute


def _expired_subscription_alert_run_minutes() -> int:
    """Cairo clock time for the once-daily expiry alert, after the close run."""
    raw = os.getenv("EXPIRED_SUBSCRIPTION_ALERT_RUN_TIME", "18:00")
    try:
        return _minutes(raw)
    except Exception:
        return _minutes("18:00")


def _expired_subscription_alert_due(
    now_cairo: datetime,
    last_run_date: Optional[str],
    run_minutes: int,
) -> bool:
    """True after the daily run time once per Cairo date (Fri/Sat included)."""
    return (
        last_run_date != now_cairo.date().isoformat()
        and (now_cairo.hour * 60 + now_cairo.minute) >= run_minutes
    )


def _due_phase(now):
    from api.egx_trading_calendar import is_egx_session
    if not is_egx_session(now):
        return None
    if not _scheduler_state.get("enabled") or now.weekday() not in _scheduler_state["active_days"]:
        return None
    current = now.hour * 60 + now.minute
    if current >= _minutes(_scheduler_state["run_time"]):
        return "close"
    # A missed midday run is not replayed after the session has closed.
    if _minutes(_scheduler_state["midday_run_time"]) <= current < 14 * 60 + 30:
        return "midday"
    if _minutes(_scheduler_state.get("morning_run_time", "10:15")) <= current < _minutes(_scheduler_state["midday_run_time"]):
        return "morning"
    return None


def _saudi_configured() -> bool:
    return bool(os.getenv("SAUDI_SUPABASE_URL") and os.getenv("SAUDI_SUPABASE_SERVICE_ROLE_KEY"))


def _due_saudi_phase(now: Optional[datetime] = None) -> Optional[str]:
    from api.saudi_trading_calendar import is_saudi_session
    now = now or _now_riyadh()
    if not _saudi_configured() or not is_saudi_session(now):
        return None
    if not _scheduler_state.get("saudi_enabled", True) or now.weekday() not in _scheduler_state.get("saudi_active_days", [0, 1, 2, 3, 6]):
        return None
    current = now.hour * 60 + now.minute
    close_min = _minutes(_scheduler_state.get("saudi_close_run_time", "15:25"))
    midday_min = _minutes(_scheduler_state.get("saudi_midday_run_time", "12:45"))
    morning_min = _minutes(_scheduler_state.get("saudi_morning_run_time", "10:20"))
    if current >= close_min:
        return "close"
    if midday_min <= current < 15 * 60:
        return "midday"
    if morning_min <= current < midday_min:
        return "morning"
    return None


def _run_saudi_daily_refresh(phase: str = "close", source: str = "manual"):
    """Execute independent Saudi Tadawul multi-phase job (no EGX dependency)."""
    from api.saudi_daily_runner import run_saudi_daily_job
    return run_saudi_daily_job(phase=phase, trigger=source)


def _execute_saudi_phase(phase: str, source: str):
    try:
        result = _run_saudi_daily_refresh(phase=phase, source=source)
        with _saudi_scheduler_lock:
            _scheduler_state["saudi_last_run_at"] = datetime.utcnow().isoformat()
            _scheduler_state["saudi_last_run_status"] = result.get("status", "completed")
            _scheduler_state["saudi_last_run_job_id"] = result.get("job_run_id", source)
    except Exception as exc:
        print(f"[DAILY-JOB-SCHEDULER] Saudi {phase} run failed: {exc}")
        with _saudi_scheduler_lock:
            _scheduler_state["saudi_last_run_at"] = datetime.utcnow().isoformat()
            _scheduler_state["saudi_last_run_status"] = "failed"
    finally:
        with _saudi_scheduler_lock:
            _scheduler_state["saudi_status"] = "idle"


def _claim_saudi_phase_in_process(now: datetime, phase: str) -> bool:
    key = f"saudi:{now.date().isoformat()}:{phase}"
    with _saudi_scheduler_lock:
        last = _saudi_last_phase_attempts.get(key, {})
        if (
            _scheduler_state.get("saudi_status") == "running"
            or last.get("attempts", 0) >= 3
            or time.monotonic() - last.get("at", -100000) < 900
        ):
            return False
        if _saudi_job_ran_today(now.date().isoformat(), phase):
            _saudi_last_phase_attempts[key] = {"at": time.monotonic(), "attempts": last.get("attempts", 0)}
            return False
        if len(_saudi_last_phase_attempts) > 10:
            _saudi_last_phase_attempts.clear()
        _saudi_last_phase_attempts[key] = {"at": time.monotonic(), "attempts": last.get("attempts", 0) + 1}
        _scheduler_state["saudi_status"] = "running"
        _scheduler_state["saudi_current_phase"] = phase
        return True


def _gcc_job_ran_today(today: str, mode: str) -> bool:
    tz = _now_dubai().tzinfo if mode == "uae_close" else timezone.utc
    return _job_ran_today(today, mode, tz, f"gcc:{today}:{mode}")


def _due_gcc_modes(
    now_dubai: Optional[datetime] = None,
    now_utc: Optional[datetime] = None,
) -> List[str]:
    if not _saudi_configured() or not _scheduler_state.get("gcc_enabled", True):
        return []
    now_dubai = now_dubai or _now_dubai()
    now_utc = now_utc or _now_utc()
    modes: List[str] = []
    # Friday UAE (DFM/ADX) close: UAE trades Mon-Fri; Mon-Thu are covered by saudi_close, Friday needs its own run.
    if now_dubai.weekday() == 4:
        dubai_min = now_dubai.hour * 60 + now_dubai.minute
        if dubai_min >= _minutes(_scheduler_state.get("uae_friday_close_time", "15:30")):
            modes.append("uae_close")
    # Global Gold & Silver (COMMODITIES): settle Mon-Fri ~21:00-22:00 UTC (after Saudi close).
    if now_utc.weekday() in {0, 1, 2, 3, 4}:
        utc_min = now_utc.hour * 60 + now_utc.minute
        if utc_min >= _minutes(_scheduler_state.get("metals_close_time_utc", "22:15")):
            modes.append("metals_close")
    return modes


def _run_gcc_daily_refresh(mode: str = "uae_close", source: str = "scheduled"):
    from api.saudi_daily_runner import run_gcc_metals_daily_job
    return run_gcc_metals_daily_job(mode=mode, trigger=source)


def _execute_gcc_mode(mode: str, source: str):
    try:
        result = _run_gcc_daily_refresh(mode=mode, source=source)
        with _gcc_scheduler_lock:
            _scheduler_state["gcc_last_run_at"] = datetime.utcnow().isoformat()
            _scheduler_state["gcc_last_run_status"] = result.get("status", "completed")
            _scheduler_state["gcc_last_run_job_id"] = result.get("job_run_id", source)
    except Exception as exc:
        print(f"[DAILY-JOB-SCHEDULER] GCC/Metals {mode} run failed: {exc}")
        with _gcc_scheduler_lock:
            _scheduler_state["gcc_last_run_at"] = datetime.utcnow().isoformat()
            _scheduler_state["gcc_last_run_status"] = "failed"
    finally:
        with _gcc_scheduler_lock:
            _scheduler_state["gcc_status"] = "idle"


def _claim_gcc_mode_in_process(now_dubai: datetime, now_utc: datetime, mode: str) -> bool:
    today = now_dubai.date().isoformat() if mode == "uae_close" else now_utc.date().isoformat()
    key = f"gcc:{today}:{mode}"
    with _gcc_scheduler_lock:
        last = _gcc_last_phase_attempts.get(key, {})
        if (
            _scheduler_state.get("gcc_status") == "running"
            or last.get("attempts", 0) >= 3
            or time.monotonic() - last.get("at", -100000) < 900
        ):
            return False
        if _gcc_job_ran_today(today, mode):
            _gcc_last_phase_attempts[key] = {"at": time.monotonic(), "attempts": last.get("attempts", 0)}
            return False
        if len(_gcc_last_phase_attempts) > 10:
            _gcc_last_phase_attempts.clear()
        _gcc_last_phase_attempts[key] = {"at": time.monotonic(), "attempts": last.get("attempts", 0) + 1}
        _scheduler_state["gcc_status"] = "running"
        _scheduler_state["gcc_current_mode"] = mode
        return True


def _execute_phase(phase, source):
    import asyncio
    try:
        from api.daily_bot_run import run_daily_job
        result = asyncio.run(run_daily_job(trigger="scheduled", phase=phase,
                           model_filter=_scheduler_state.get("model_filter", "adaptive")))
        _record_run(result.get("job_run_id", source), scheduler_result_status(result))
    except Exception as exc:
        print(f"[DAILY-JOB-SCHEDULER] {phase} run failed: {exc}")
        _record_run(source, "failed")
    finally:
        with _scheduler_lock:
            _scheduler_state["status"] = "idle"


def _claim_phase_in_process(now, phase):
    key = f"{now.date().isoformat()}:{phase}"
    with _scheduler_lock:
        last = _last_phase_attempts.get(key, {})
        if (_scheduler_state.get("status") == "running" or last.get("attempts", 0) >= 3
                or time.monotonic() - last.get("at", -100000) < 900):
            return False
        if _daily_job_ran_today(now.date().isoformat(), phase):
            _last_phase_attempts[key] = {"at": time.monotonic(), "attempts": last.get("attempts", 0)}
            return False
        if len(_last_phase_attempts) > 10:
            _last_phase_attempts.clear()
        _last_phase_attempts[key] = {"at": time.monotonic(), "attempts": last.get("attempts", 0) + 1}
        _scheduler_state["status"] = "running"
        _scheduler_state["current_phase"] = phase
        return True


def run_startup_catchup() -> bool:
    """Recover missing EGX and/or Saudi phase independently after a server restart."""
    started = False
    now = _now_cairo()
    phase = _due_phase(now)
    if phase and _claim_phase_in_process(now, phase):
        threading.Thread(target=_execute_phase, args=(phase, "startup_catchup"),
                         daemon=True, name="daily-job-startup-catchup").start()
        started = True

    now_saudi = _now_riyadh()
    saudi_phase = _due_saudi_phase(now_saudi)
    if saudi_phase:
        if _claim_saudi_phase_in_process(now_saudi, saudi_phase):
            threading.Thread(target=_execute_saudi_phase, args=(saudi_phase, "startup_catchup"),
                             daemon=True, name="saudi-daily-job-startup-catchup").start()
            started = True
        else:
            threading.Thread(target=_retry_saudi_stages, args=(now_saudi,),
                             daemon=True, name="saudi-daily-job-startup-recovery").start()

    now_dubai = _now_dubai()
    now_utc = _now_utc()
    for gcc_mode in _due_gcc_modes(now_dubai, now_utc):
        if _claim_gcc_mode_in_process(now_dubai, now_utc, gcc_mode):
            threading.Thread(
                target=_execute_gcc_mode,
                args=(gcc_mode, "startup_catchup"),
                daemon=True,
                name=f"gcc-daily-job-{gcc_mode}-catchup",
            ).start()
            started = True
            break
    return started


def _js_days_to_python(days: Any) -> List[int]:
    """Admin UI uses Sun=0 while Python's datetime uses Mon=0."""
    if not isinstance(days, list):
        return list(_scheduler_state.get("active_days", [0, 1, 2, 3, 6]))
    return sorted({(int(day) - 1) % 7 for day in days if isinstance(day, (int, float)) and 0 <= int(day) <= 6})


def _python_days_to_js(days: Any) -> List[int]:
    if not isinstance(days, list):
        return []
    return sorted({(int(day) + 1) % 7 for day in days if isinstance(day, (int, float)) and 0 <= int(day) <= 6})


def _schedule_payload() -> Dict[str, Any]:
    return {
        "enabled": bool(_scheduler_state["enabled"]),
        "run_time": _scheduler_state["run_time"],
        "midday_run_time": _scheduler_state["midday_run_time"],
        "active_days": _python_days_to_js(_scheduler_state["active_days"]),
        "model_filter": _scheduler_state.get("model_filter", "adaptive"),
    }


def _apply_persisted_schedule(payload: Dict[str, Any]) -> None:
    if not isinstance(payload, dict):
        return
    with _scheduler_lock:
        if isinstance(payload.get("enabled"), bool):
            _scheduler_state["enabled"] = payload["enabled"]
        if isinstance(payload.get("run_time"), str):
            _scheduler_state["run_time"] = payload["run_time"]
        if isinstance(payload.get("midday_run_time"), str):
            _minutes(payload["midday_run_time"])
            _scheduler_state["midday_run_time"] = payload["midday_run_time"]
        if isinstance(payload.get("active_days"), list):
            _scheduler_state["active_days"] = _js_days_to_python(payload["active_days"])
        if isinstance(payload.get("model_filter"), str):
            _scheduler_state["model_filter"] = payload["model_filter"]


def _hydrate_config_from_supabase() -> None:
    """Read schedule once at process start; the worker never polls settings."""
    try:
        from api.stock_ai import _init_supabase, supabase
        _init_supabase()
        if not supabase:
            return
        res = (
            supabase.table("market_cache")
            .select("payload")
            .eq("cache_key", "daily_job_schedule")
            .eq("country", "Egypt")
            .maybe_single()
            .execute()
        )
        payload = (res.data or {}).get("payload")
        if isinstance(payload, dict):
            _apply_persisted_schedule(payload)
            _save_config()
            print("[DAILY-JOB-SCHEDULER] Loaded schedule once from Supabase.")
    except Exception as exc:
        print(f"[DAILY-JOB-SCHEDULER] Startup config load failed: {exc}")


def get_scheduler_state() -> Dict[str, Any]:
    with _scheduler_lock:
        state = dict(_scheduler_state, run_history=list(_run_history[-20:]))
        state["active_days"] = _python_days_to_js(state.get("active_days"))
        return state


def update_scheduler_config(patch: Dict[str, Any]) -> Dict[str, Any]:
    safe_patch = {key: value for key, value in (patch or {}).items() if key in {"enabled", "run_time", "midday_run_time", "active_days", "model_filter"}}
    midday = _minutes(safe_patch.get("midday_run_time", _scheduler_state["midday_run_time"]))
    close = _minutes(safe_patch.get("run_time", _scheduler_state["run_time"]))
    if not 10 * 60 <= midday < 14 * 60 + 30 or close < 14 * 60 + 30:
        raise ValueError("Midday must be during the session and close run after 14:30 Cairo")
    with _scheduler_lock:
        if "active_days" in safe_patch:
            _scheduler_state["active_days"] = _js_days_to_python(safe_patch.pop("active_days"))
        _scheduler_state.update(safe_patch)
        _save_config()
        payload = _schedule_payload()

    # Persist on the settings write path. This replaces the old query every
    # 30 seconds while still surviving a Docker Space restart.
    try:
        from api.stock_ai import _init_supabase, supabase
        _init_supabase()
        if supabase:
            supabase.table("market_cache").upsert(
                {"cache_key": "daily_job_schedule", "country": "Egypt", "payload": payload},
                on_conflict="cache_key,country",
                returning="minimal",
            ).execute()
    except Exception as exc:
        print(f"[DAILY-JOB-SCHEDULER] Failed to persist schedule: {exc}")
    return get_scheduler_state()


def _record_run(job_id: str, status: str):
    with _scheduler_lock:
        _scheduler_state["last_run_at"] = datetime.utcnow().isoformat()
        _scheduler_state["last_run_status"] = status
        _scheduler_state["last_run_job_id"] = job_id
        _scheduler_state["total_runs"] += 1
        if status in ("failed", "partial"):
            _scheduler_state["total_failed"] += 1
        _run_history.append({
            "run_at": datetime.utcnow().isoformat(),
            "status": status,
            "job_id": job_id,
        })
        if len(_run_history) > 50:
            _run_history[:] = _run_history[-50:]


def _compute_next_run() -> str:
    from api.egx_trading_calendar import is_egx_session
    now = _now_cairo()
    candidates = []
    for offset in range(8):
        day = now + timedelta(days=offset)
        if day.weekday() not in _scheduler_state["active_days"] or not is_egx_session(day):
            continue
        for value in (
            _scheduler_state.get("morning_run_time", "10:15"),
            _scheduler_state["midday_run_time"],
            _scheduler_state["run_time"],
        ):
            minutes = _minutes(value)
            candidate = day.replace(hour=minutes // 60, minute=minutes % 60, second=0, microsecond=0)
            if candidate > now:
                candidates.append(candidate)
    return min(candidates).isoformat() if candidates else None


def _compute_saudi_next_run() -> Optional[str]:
    if not _saudi_configured() or not _scheduler_state.get("saudi_enabled", True):
        return None
    from api.saudi_trading_calendar import is_saudi_session
    now = _now_riyadh()
    candidates = []
    active_days = _scheduler_state.get("saudi_active_days", [0, 1, 2, 3, 6])
    for offset in range(8):
        day = now + timedelta(days=offset)
        if day.weekday() not in active_days or not is_saudi_session(day):
            continue
        for value in (
            _scheduler_state.get("saudi_morning_run_time", "10:20"),
            _scheduler_state.get("saudi_midday_run_time", "12:45"),
            _scheduler_state.get("saudi_close_run_time", "15:25"),
        ):
            minutes = _minutes(value)
            candidate = day.replace(hour=minutes // 60, minute=minutes % 60, second=0, microsecond=0)
            if candidate > now:
                candidates.append(candidate)
    return min(candidates).isoformat() if candidates else None


def _retry_short_swings(now):
    if not _scheduler_state.get("enabled") or now.weekday() not in _scheduler_state["active_days"]:
        return
    with _scheduler_lock:
        if _scheduler_state.get("status") == "running":
            return
        _scheduler_state["status"] = "running"
    try:
        from api.daily_stage_recovery import retry_failed_daily_stages
        result = retry_failed_daily_stages(now)
        if result:
            print(f"[DAILY-JOB-SCHEDULER] Independent phase recovery: {result}")
    finally:
        with _scheduler_lock:
            _scheduler_state["status"] = "idle"


def _retry_saudi_stages(now_riyadh):
    if not _saudi_configured() or not _scheduler_state.get("saudi_enabled", True):
        return
    if now_riyadh.weekday() not in _scheduler_state.get("saudi_active_days", [0, 1, 2, 3, 6]):
        return
    with _saudi_scheduler_lock:
        if _scheduler_state.get("saudi_status") == "running":
            return
        _scheduler_state["saudi_status"] = "running"
    try:
        from api.daily_stage_recovery import retry_failed_saudi_stages
        result = retry_failed_saudi_stages(now_riyadh)
        if result:
            print(f"[DAILY-JOB-SCHEDULER] Saudi independent phase recovery: {result}")
    except Exception as exc:
        print(f"[DAILY-JOB-SCHEDULER] Saudi stage recovery error: {exc}")
    finally:
        with _saudi_scheduler_lock:
            _scheduler_state["saudi_status"] = "idle"


def _run_early_inventory_if_due(now_utc, enabled, active_days, last_slot):
    """One in-process call per eligible date; durable worker owns cross-process dedupe."""
    if not enabled:
        return last_slot
    from api.egx_inventory import early_inventory_slot
    slot = early_inventory_slot(now_utc, active_days)
    if slot is None or slot == last_slot:
        return last_slot
    try:
        from api import stock_ai
        from api.daily_bot_run import _mark_non_listed_egx_symbols
        from api.egx_inventory import run_early_inventory_refresh
        stock_ai._init_supabase()
        directory = os.path.join(os.path.dirname(__file__), "..", "symbols_data")
        result = run_early_inventory_refresh(directory, stock_ai.supabase,
                                              _mark_non_listed_egx_symbols, now=now_utc,
                                              active_days=active_days)
        # Only the sanitized, bounded audit outcome is logged.
        print(f"[INVENTORY] Early weekly attempt: {result}")
    except Exception as exc:
        print(f"[INVENTORY] Early weekly attempt failed: {type(exc).__name__}")
    return slot


def _run_roster_history_bootstrap_if_due(now_utc, enabled, active_days, last_slot):
    if not enabled or os.getenv("EGX_ROSTER_HISTORY_BOOTSTRAP_ENABLED", "0").strip() != "1":
        return last_slot
    from api.egx_inventory import roster_history_slot, run_roster_history_bootstrap
    slot = roster_history_slot(now_utc, active_days)
    if slot is None or slot == last_slot:
        return last_slot
    try:
        from api import stock_ai
        stock_ai._init_supabase()
        if stock_ai.supabase:
            result = run_roster_history_bootstrap(stock_ai.supabase, now=now_utc, active_days=active_days)
            print(f"[INVENTORY] Pre-market missing-history bootstrap: {result}")
    except Exception as exc:
        print(f"[INVENTORY] Pre-market missing-history bootstrap failed: {type(exc).__name__}")
    return slot


def _run_pending_medium_watch_notifications_if_due(now_utc, enabled, last_slot):
    """Quiet poll before the approved slot; durable channel claims inside."""
    if not enabled:
        return last_slot
    from api.manual_medium import approved_morning_watch_window
    slot = approved_morning_watch_window(now_utc)
    if slot is None or last_slot == slot.date().isoformat():
        return last_slot
    try:
        from api import stock_ai
        from api.manual_medium_vip import dispatch_approved_watch_notifications
        stock_ai._init_supabase()
        if not stock_ai.supabase:
            return last_slot
        result = dispatch_approved_watch_notifications(stock_ai.supabase, now=now_utc)
        status = result.get("status")
        if status in {"preflight_unverified","no_approved_slot_plan"}:
            return last_slot
        print(f"[MANUAL_MEDIUM] Morning delivery check: {status}; "
              f"VIP {(result.get('vip') or {}).get('status')}; "
              f"Android {[(key, value.get('status'), value.get('accepted',0)) for key,value in (result.get('android') or {}).items()]}")
    except Exception as exc:
        print(f"[MANUAL_MEDIUM] Morning delivery unavailable ({type(exc).__name__})")
        return last_slot
    return slot.date().isoformat()


def _run_periodic_medium_watch_activation_if_due(now_utc, enabled, active_days, midday_at, last_slot):
    """One retry per five-minute observation slot, never a full market job."""
    if not enabled:
        return last_slot
    slot = last_slot
    try:
        from api.manual_medium import CAIRO
        from api.manual_medium_activate import intraday_activation_open, run_approved_intraday_activation, runtime_ready
        local = now_utc.astimezone(CAIRO)
        minute = local.hour * 60 + local.minute
        # The initial daily phase owns 10:15. Start retries at 10:20.
        if local.weekday() not in active_days or minute < 620 or not intraday_activation_open(now_utc):
            return last_slot
        slot = (local.date(), minute // 5)
        if (last_slot is not None and slot <= last_slot) or not runtime_ready():
            return last_slot
        from api import stock_ai
        stock_ai._init_supabase()
        if not stock_ai.supabase:
            return slot
        phase = "midday" if minute >= _minutes(midday_at) else "morning"
        result = run_approved_intraday_activation(
            stock_ai.supabase, phase, record_terminal_observations=True,
        )
        summary = {}
        for verdict in (result.get("plans") or {}).values():
            label = verdict.get("reason") or verdict.get("status") or "unknown"
            summary[label] = summary.get(label, 0) + 1
        if summary or result.get("status") == "activation_preflight_unavailable":
            print(f"[MANUAL_MEDIUM] Retry {local:%H:%M} Cairo: {result.get('status')} "
                  f"{summary}; provider={result.get('quote_error') or '-'}")
        return slot
    except Exception as exc:
        print(f"[MANUAL_MEDIUM] Periodic activation unavailable ({type(exc).__name__})")
        # Even failures consume their slot; never turn the 15s wake into I/O polling.
        return slot


def _manual_watch_notification_worker():
    """Independent of long daily/marketing jobs, bound to the scheduler lifecycle."""
    last_slot = None
    last_activation_slot = None
    while not _stop_event.is_set():
        with _scheduler_lock:
            enabled = _scheduler_state["enabled"]
            active_days = tuple(_scheduler_state["active_days"])
            midday_at = _scheduler_state["midday_run_time"]
        now = _now_utc()
        last_slot = _run_pending_medium_watch_notifications_if_due(now,enabled,last_slot)
        last_activation_slot = _run_periodic_medium_watch_activation_if_due(
            now, enabled, active_days, midday_at, last_activation_slot,
        )
        _stop_event.wait(15)


def _scheduler_worker():
    global _scheduler_state, _last_recommendation_retry_at, _last_vip_revocation_at, _last_subscription_reminders_at, _last_marketing_lifecycle_at, _last_short_swings_retry_at, _last_easykash_reconcile_at, _last_abandoned_recovery_at, _last_founder_winback_at, _last_expired_subscription_alert_date
    print("[DAILY-JOB-SCHEDULER] Worker started.")

    # Pending Telegram events are exceptional retries, not a realtime queue.
    # VIP expiry is even less urgent and must not scan subscriptions every minute.
    retry_interval = _positive_interval_seconds("TELEGRAM_RETRY_INTERVAL_SECONDS", 900)
    vip_revocation_interval = _positive_interval_seconds("VIP_REVOCATION_INTERVAL_SECONDS", 21600, 300)
    subscription_reminders_interval = _positive_interval_seconds("SUBSCRIPTION_REMINDERS_INTERVAL_SECONDS", 43200, 3600)
    marketing_lifecycle_interval = _positive_interval_seconds("MARKETING_LIFECYCLE_INTERVAL_SECONDS", 1800, 600)
    # Gateway reconciliation closes zombie pending orders whose browser poll never
    # returned. Cheap and idempotent, so it can run hourly.
    easykash_reconcile_interval = _positive_interval_seconds("EASYKASH_RECONCILE_INTERVAL_SECONDS", 3600, 900)
    # Abandoned-checkout outreach is user-facing. 0 disables it; the job itself
    # enforces a per-user cooldown so a restart cannot re-message anyone.
    abandoned_recovery_interval = _positive_interval_seconds("ABANDONED_RECOVERY_INTERVAL_SECONDS", 86400, 3600)
    # Founder price-lock winback joins the daily messaging family; the job
    # enforces the Cairo 10:00-20:00 window and a once-per-day guard itself,
    # so a 6h tick can never message anyone twice or at night.
    founder_winback_interval = _positive_interval_seconds("FOUNDER_WINBACK_INTERVAL_SECONDS", 21600, 3600)
    # Once-daily admin alert after the second (close) run, including Fri/Sat.
    expired_alert_run_minutes = _expired_subscription_alert_run_minutes()
    last_inventory_slot = None
    last_roster_history_slot = None

    while not _stop_event.is_set():
        try:
            with _scheduler_lock:
                enabled = _scheduler_state["enabled"]
                active_days = _scheduler_state.get("active_days", [0, 1, 2, 3, 6])

            # Run before other periodic jobs, after the EODHD UTC quota reset.
            last_inventory_slot = _run_early_inventory_if_due(
                _now_utc(), enabled, active_days, last_inventory_slot,
            )
            last_roster_history_slot = _run_roster_history_bootstrap_if_due(
                _now_utc(), enabled, active_days, last_roster_history_slot,
            )

            # Retry delivery is a separate operational concern from the daily
            # evaluator. Keep it alive even when the daily job is paused.
            now_monotonic = time.monotonic()
            if now_monotonic - _last_recommendation_retry_at >= retry_interval:
                try:
                    from api.daily_bot_run import retry_pending_recommendation_telegram_events
                    retry_pending_recommendation_telegram_events(limit=10)
                except Exception as retry_err:
                    print(f"[DAILY-JOB-SCHEDULER] Recommendation retry failed: {retry_err}")
                _last_recommendation_retry_at = now_monotonic

            if now_monotonic - _last_vip_revocation_at >= vip_revocation_interval:
                try:
                    from api.telegram_pro_invites import revoke_expired_pro_members
                    revoke_expired_pro_members()
                except Exception as revoke_err:
                    print(f"[DAILY-JOB-SCHEDULER] VIP revocation check failed: {revoke_err}")
                _last_vip_revocation_at = now_monotonic

            if now_monotonic - _last_subscription_reminders_at >= subscription_reminders_interval and _cairo_send_window_open():
                try:
                    try:
                        from api.jobs.telegram_subscription_reminders import run_subscription_reminders
                    except ImportError:
                        try:
                            from jobs.telegram_subscription_reminders import run_subscription_reminders
                        except ImportError:
                            import sys, os
                            sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
                            from jobs.telegram_subscription_reminders import run_subscription_reminders
                    run_subscription_reminders()
                except Exception as reminder_err:
                    print(f"[DAILY-JOB-SCHEDULER] Subscription reminders check failed: {reminder_err}")
                _last_subscription_reminders_at = now_monotonic

            if now_monotonic - _last_marketing_lifecycle_at >= marketing_lifecycle_interval:
                try:
                    from api.marketing_lifecycle import run_marketing_lifecycle
                    run_marketing_lifecycle()
                except Exception as mkt_err:
                    print(f"[DAILY-JOB-SCHEDULER] Marketing lifecycle check failed: {mkt_err}")
                _last_marketing_lifecycle_at = now_monotonic

            if now_monotonic - _last_easykash_reconcile_at >= easykash_reconcile_interval:
                try:
                    from api.jobs.easykash_reconcile import run_easykash_reconcile
                    result = run_easykash_reconcile()
                    if result.get("changed"):
                        print(f"[DAILY-JOB-SCHEDULER] EasyKash reconcile: {result}")
                except Exception as reconcile_err:
                    print(f"[DAILY-JOB-SCHEDULER] EasyKash reconcile failed: {reconcile_err}")
                _last_easykash_reconcile_at = now_monotonic

            if abandoned_recovery_interval > 0 and now_monotonic - _last_abandoned_recovery_at >= abandoned_recovery_interval and _cairo_send_window_open():
                try:
                    from jobs.send_failed_payment_recovery import run_recovery_outreach
                    result = run_recovery_outreach()
                    if result:
                        print(f"[DAILY-JOB-SCHEDULER] Abandoned checkout outreach: {result}")
                except Exception as recovery_err:
                    print(f"[DAILY-JOB-SCHEDULER] Abandoned checkout outreach failed: {recovery_err}")
                _last_abandoned_recovery_at = now_monotonic

            if founder_winback_interval > 0 and now_monotonic - _last_founder_winback_at >= founder_winback_interval:
                try:
                    from jobs.send_founder_price_lock_winback import run_winback
                    result = run_winback()
                    if result:
                        print(f"[DAILY-JOB-SCHEDULER] Founder price-lock winback: {result}")
                except Exception as winback_err:
                    print(f"[DAILY-JOB-SCHEDULER] Founder winback failed: {winback_err}")
                _last_founder_winback_at = now_monotonic

            cairo_now = _now_cairo()
            if _expired_subscription_alert_due(
                cairo_now, _last_expired_subscription_alert_date, expired_alert_run_minutes,
            ):
                try:
                    from api.jobs.expired_subscription_admin_alert import run_expired_subscription_admin_alert
                    alert_result = run_expired_subscription_admin_alert(now=cairo_now.astimezone(timezone.utc))
                    if alert_result.get("alerts_sent") or alert_result.get("failed") or alert_result.get("status") == "failed":
                        print(f"[DAILY-JOB-SCHEDULER] Expired subscription admin alert: {alert_result}")
                except Exception as alert_err:
                    print(f"[DAILY-JOB-SCHEDULER] Expired subscription admin alert failed: {alert_err}")
                _last_expired_subscription_alert_date = cairo_now.date().isoformat()

            # Independent Saudi (Tadawul / TASI) schedule runs in its own daemon thread so it never delays EGX.
            now_riyadh = _now_riyadh()
            with _saudi_scheduler_lock:
                _scheduler_state["saudi_next_run_at"] = _compute_saudi_next_run()
            saudi_phase = _due_saudi_phase(now_riyadh)
            if saudi_phase and _claim_saudi_phase_in_process(now_riyadh, saudi_phase):
                print(f"[DAILY-JOB-SCHEDULER] Triggering Saudi {saudi_phase} job at {now_riyadh}")
                threading.Thread(
                    target=_execute_saudi_phase,
                    args=(saudi_phase, "scheduled"),
                    daemon=True,
                    name=f"saudi-daily-job-{saudi_phase}",
                ).start()

            # Independent UAE Friday close (DFM/ADX) & Mon-Fri Metals close (COMMODITIES)
            now_dubai = _now_dubai()
            now_utc = _now_utc()
            for gcc_mode in _due_gcc_modes(now_dubai, now_utc):
                if _claim_gcc_mode_in_process(now_dubai, now_utc, gcc_mode):
                    print(f"[DAILY-JOB-SCHEDULER] Triggering GCC/Metals {gcc_mode} job")
                    threading.Thread(
                        target=_execute_gcc_mode,
                        args=(gcc_mode, "scheduled"),
                        daemon=True,
                        name=f"gcc-daily-job-{gcc_mode}",
                    ).start()
                    break

            if not enabled:
                with _scheduler_lock:
                    _scheduler_state["status"] = "disabled"
                    _scheduler_state["next_run_at"] = None
                time.sleep(30)
                continue

            now_cairo = _now_cairo()
            with _scheduler_lock:
                _scheduler_state["next_run_at"] = _compute_next_run()
            phase = _due_phase(now_cairo)
            if phase and _claim_phase_in_process(now_cairo, phase):
                print(f"[DAILY-JOB-SCHEDULER] Triggering {phase} job at {now_cairo}")
                _execute_phase(phase, "scheduled")
                continue
            if now_monotonic - _last_short_swings_retry_at >= retry_interval:
                try:
                    _retry_short_swings(now_cairo)
                except Exception as error:
                    print(f"[DAILY-JOB-SCHEDULER] Short-swings recovery failed: {error}")
                try:
                    _retry_saudi_stages(now_riyadh)
                except Exception as sa_error:
                    print(f"[DAILY-JOB-SCHEDULER] Saudi recovery failed: {sa_error}")
                _last_short_swings_retry_at = now_monotonic
            _stop_event.wait(30)

        except Exception as e:
            print(f"[DAILY-JOB-SCHEDULER] Worker error: {e}")
            time.sleep(60)


def start_daily_job_scheduler():
    global _scheduler_thread, _manual_watch_notification_thread, _stop_event
    if _scheduler_thread and _scheduler_thread.is_alive():
        return
    _hydrate_config_from_supabase()
    run_startup_catchup()
    _stop_event.clear()
    _scheduler_thread = threading.Thread(target=_scheduler_worker, daemon=True, name="daily-job-scheduler")
    _scheduler_thread.start()
    if not _manual_watch_notification_thread or not _manual_watch_notification_thread.is_alive():
        _manual_watch_notification_thread = threading.Thread(
            target=_manual_watch_notification_worker, daemon=True, name="manual-watch-notifications",
        )
        _manual_watch_notification_thread.start()
    print("[DAILY-JOB-SCHEDULER] Scheduler thread started.")


def stop_daily_job_scheduler():
    global _stop_event
    _stop_event.set()
    print("[DAILY-JOB-SCHEDULER] Scheduler stopped.")
