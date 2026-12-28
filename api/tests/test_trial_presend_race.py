"""Regression cases: changing eligibility while a durable claim is reserved."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import api.marketing_lifecycle as ml


class RaceDB:
    def __init__(self, after_reserve):
        self.after_reserve = after_reserve
        self.claim = None
        self.paid = self.opted_out = self.linked = self.started_trial = False
        self.lookup_error = self.update_error = False
        self.now = datetime(2026, 11, 25, 12, tzinfo=timezone.utc)

    def table(self, table):
        db = self

        class Query:
            op = "read"
            value = None

            def select(self, *a, **k): return self
            def eq(self, *a): return self
            def is_(self, *a): return self
            def gte(self, *a): return self
            def lte(self, *a): return self
            def limit(self, *a): return self

            def insert(self, value):
                self.op, self.value = "insert", value
                return self

            def update(self, value):
                self.op, self.value = "update", value
                return self

            def execute(self):
                if self.op == "insert":
                    assert table == "marketing_message_log"
                    assert db.claim is None, "duplicate"
                    db.claim = self.value.copy()
                    db.after_reserve(db)
                    return SimpleNamespace(data=[db.claim])
                if self.op == "update":
                    if db.update_error:
                        raise RuntimeError("DB temporarily unavailable")
                    db.claim.update(self.value)
                    return SimpleNamespace(data=[db.claim])
                if table == "marketing_message_log":
                    return SimpleNamespace(data=[db.claim] if db.claim else [])
                if table == "profiles":
                    if db.lookup_error:
                        raise RuntimeError("eligibility unavailable")
                    return SimpleNamespace(data=[] if db.linked else [{"id": "qa-user"}])
                if table == "subscription_trials" and db.started_trial:
                    return SimpleNamespace(data=[{"user_id": "qa-user"}])
                return SimpleNamespace(data=[])

        return Query()


def _exercise(campaign, after_reserve, expected_reason, *, initial=None, ttl=48, pending=False):
    db = RaceDB(after_reserve)
    if initial:
        db.now = initial
    initial_now = db.now
    trial = {"user_id": "qa-user", "started_at": (initial_now - timedelta(hours=2)).isoformat(),
             "expires_at": (initial_now + timedelta(hours=ttl)).isoformat()}
    with (
        patch.object(ml, "supabase", db),
        patch.object(ml, "RESEND_API_KEY", "synthetic-test-key"),
        patch.object(ml, "datetime", wraps=datetime) as clock,
        patch.object(ml, "_trial_already_paid", side_effect=lambda uid: db.paid),
        patch.object(ml, "is_user_unsubscribed", side_effect=lambda uid, email, *, fail_closed: db.opted_out),
        patch.object(ml, "_trial_used_chat", return_value=False),
        patch.object(ml, "get_daily_sent_count", return_value=0),
        patch.object(ml, "_build_email_html", return_value="fixture"),
        patch.object(ml, "send_resend_email") as provider,
    ):
        clock.now.side_effect = lambda tz: db.now

        def deliver():
            args = ("qa@example.invalid", "fixture", "hello", [], "open", "/pricing")
            if campaign == "signup_tg_trial_nudge":
                return ml._dispatch_trial_journey_email("qa-user", campaign, "signup", *args, {})
            return ml._dispatch_trial_email(trial, campaign, *args)

        assert deliver() is False
        provider.assert_not_called()
        assert db.claim is not None
        if pending:
            assert db.claim["status"] == "pending"
        else:
            assert db.claim["status"] == "cancelled"
            assert db.claim["metadata"]["cancel_reason"] == expected_reason
        assert deliver() is False
        provider.assert_not_called()


def test_payment_after_reservation_cancels():
    _exercise("trial_welcome", lambda db: setattr(db, "paid", True), "paid_or_unknown")


def test_unsubscribe_after_reservation_cancels():
    _exercise("trial_welcome", lambda db: setattr(db, "opted_out", True), "opted_out_or_unknown")


def test_expiry_after_reservation_cancels():
    _exercise("trial_welcome", lambda db: setattr(db, "now", db.now + timedelta(hours=49)), "trial_expired")


def test_window_closes_after_reservation_cancels():
    initial = datetime(2026, 11, 25, 17, 59, tzinfo=timezone.utc)
    _exercise("trial_expiring", lambda db: setattr(db, "now", db.now + timedelta(minutes=2)),
              "outside_send_window", initial=initial, ttl=2)


def test_signup_activates_trial_after_reservation_cancels():
    _exercise("signup_tg_trial_nudge", lambda db: setattr(db, "started_trial", True), "signup_no_longer_eligible")


def test_signup_links_telegram_after_reservation_cancels():
    _exercise("signup_tg_trial_nudge", lambda db: setattr(db, "linked", True), "signup_no_longer_eligible")


def test_unknown_eligibility_cancels():
    _exercise("signup_tg_trial_nudge", lambda db: setattr(db, "lookup_error", True), "eligibility_unknown")


def test_failed_cancellation_update_keeps_durable_pending_claim():
    def flip(db):
        db.paid = True
        db.update_error = True
    _exercise("trial_welcome", flip, "paid_or_unknown", pending=True)
