"""Fail closed before deploying the shared production Space during scanner hours."""

import argparse
import sys
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo


def _emergency_reason(value: str) -> str:
    if not value.strip():
        raise argparse.ArgumentTypeError("must name the emergency or incident")
    return value.strip()


def add_emergency_option(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--emergency-market-hours-reason",
        type=_emergency_reason,
        metavar="REASON",
        help="allow an already approved emergency deployment during protected market hours",
    )


def protected_markets(now: datetime) -> tuple[str, ...]:
    """Use exchange-local dates, configured closures and scanner drain windows."""
    import os

    from api.egx_trading_calendar import is_egx_session
    from api.saudi_trading_calendar import SAUDI_TZ, is_saudi_session

    if now.utcoffset() is None:
        raise ValueError("deployment check requires a time with timezone")
    # The Saudi calendar's CSV parser does not otherwise validate its values.
    for value in os.getenv("SAUDI_HOLIDAY_DATES", "").split(","):
        if value.strip():
            date.fromisoformat(value.strip())

    cairo = now.astimezone(ZoneInfo("Africa/Cairo"))
    riyadh = now.astimezone(SAUDI_TZ)
    cairo_minute = cairo.hour * 60 + cairo.minute
    riyadh_minute = riyadh.hour * 60 + riyadh.minute
    active = []
    if is_egx_session(cairo.date()) and 600 <= cairo_minute <= 890:
        active.append("EGX (10:00–14:50 Cairo)")
    if is_saudi_session(riyadh.date()) and 600 <= riyadh_minute <= 900:
        active.append("Tadawul (10:00–15:00 Riyadh)")
    return tuple(active)


def require_deploy_window(
    reason: str | None = None, *, now: datetime | None = None, announce: bool = True
) -> None:
    now = now if now is not None else datetime.now(timezone.utc)
    try:
        active = protected_markets(now)
    except (ImportError, ValueError, KeyError) as exc:
        raise SystemExit("[BLOCKED] Cannot verify the HF deployment calendar.") from exc
    if not active:
        return

    markets = ", ".join(active)
    if not reason or not reason.strip():
        raise SystemExit(
            f"[BLOCKED] HF production deployment would restart the service during {markets}. "
            "Wait for a maintenance window; an already approved emergency requires "
            "--emergency-market-hours-reason REASON."
        )
    if announce:
        print(f"[WARN] Explicit emergency HF deployment during {markets}.", file=sys.stderr)
