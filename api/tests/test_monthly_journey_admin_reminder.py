# -*- coding: utf-8 -*-
"""Legacy month-end module now delegates to the per-expiry admin alert."""

from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

import api.jobs.monthly_journey_admin_reminder as legacy

CAIRO = ZoneInfo("Africa/Cairo")


def test_legacy_entrypoint_delegates_regardless_of_calendar_day():
    marker = {"status": "delegated"}
    with patch.object(legacy, "run_expired_subscription_admin_alert", return_value=marker) as inner:
        # Mid-month date must not be skipped anymore.
        res = legacy.run_monthly_journey_admin_reminder(now=datetime(2026, 12, 15, 17, 0, tzinfo=CAIRO))
    assert res is marker
    inner.assert_called_once()


def test_legacy_entrypoint_is_in_hf_manifest():
    from pathlib import Path

    manifest_text = Path("scripts/sync_to_hf_space.py").read_text(encoding="utf-8")
    assert '"api/jobs/monthly_journey_admin_reminder.py"' in manifest_text
    assert '"api/jobs/expired_subscription_admin_alert.py"' in manifest_text
