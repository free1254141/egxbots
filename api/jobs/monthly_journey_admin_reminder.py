"""Legacy entrypoint — the month-end admin reminder was replaced.

The original module sent a single reminder on the last day of each Cairo month.
Per owner request (2026-12-19), reminders now fire when a subscription ends, via
``api.jobs.expired_subscription_admin_alert``. This wrapper remains only so older
imports keep working; it no longer checks month-end or sends the old summary.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Optional

from api.jobs.expired_subscription_admin_alert import (
    ALERT_CAMPAIGN,
    run_expired_subscription_admin_alert,
)


def run_monthly_journey_admin_reminder(
    now: Optional[datetime] = None,
    force: bool = False,
    **_: Any,
) -> Dict[str, Any]:
    """Delegate to the per-expiry admin alert (month-end schedule retired)."""
    return run_expired_subscription_admin_alert(now=now)
