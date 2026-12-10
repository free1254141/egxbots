"""Regression tests for the trial-funnel messaging fixes.

Covers two bugs found while diagnosing the flat trial-to-paid conversion:
* day-1/day-2 trial nudges were opt-in, so an unset HF variable silently
  disabled every mid-trial reminder after 2026-11-17;
* cold outreach (expired trials, abandoned carts, winback) could be delivered
  in the middle of the Cairo night.
"""

from datetime import datetime, timezone

import api.marketing_lifecycle as ml


def _utc(hour: int, minute: int = 0) -> datetime:
    # December: Africa/Cairo is UTC+2, so UTC 08:00 == Cairo 10:00.
    return datetime(2026, 12, 10, hour, minute, tzinfo=timezone.utc)


def test_send_window_starts_at_ten_cairo():
    assert ml.in_cairo_send_window(_utc(7, 59)) is False
    assert ml.in_cairo_send_window(_utc(8, 0)) is True


def test_send_window_ends_at_twenty_cairo():
    assert ml.in_cairo_send_window(_utc(17, 59)) is True
    assert ml.in_cairo_send_window(_utc(18, 0)) is False


def test_send_window_is_closed_overnight():
    assert ml.in_cairo_send_window(_utc(0, 0)) is False
    assert ml.in_cairo_send_window(_utc(22, 0)) is False


def test_trial_nudges_default_to_enabled(monkeypatch):
    monkeypatch.delenv("MARKETING_TRIAL_NUDGES_ENABLED", raising=False)
    assert ml.trial_nudges_enabled() is True

    monkeypatch.setenv("MARKETING_TRIAL_NUDGES_ENABLED", "true")
    assert ml.trial_nudges_enabled() is True


def test_trial_nudges_can_be_disabled_explicitly(monkeypatch):
    for value in ("0", "false", "NO", " off "):
        monkeypatch.setenv("MARKETING_TRIAL_NUDGES_ENABLED", value)
        assert ml.trial_nudges_enabled() is False


def test_expired_winback_skips_outside_window(monkeypatch):
    monkeypatch.setattr(ml, "supabase", object())
    monkeypatch.setattr(ml, "in_cairo_send_window", lambda now=None: False)
    assert ml.process_trial_expired_winback() == 0
