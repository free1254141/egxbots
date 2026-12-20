"""Offline coverage with synthetic accounts, clocks, and a fake sender only."""
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Event, RLock
from unittest.mock import Mock
from zoneinfo import ZoneInfo

from api.paid_expiry_journey import (
    ApprovedPolicy,
    CustomerState,
    LocalLedger,
    SendResult,
    SubscriptionPeriod,
    process_paid_expiry,
)


_CAIRO = ZoneInfo("Africa/Cairo")
_NOW = datetime(2026, 12, 18, 11, tzinfo=_CAIRO)


class PaidExpiryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "fixture.sqlite"
        self.ledger = LocalLedger(self.path)
        self.now = _NOW
        self.expired = SubscriptionPeriod("pro", "canceled", _NOW - timedelta(hours=1), True)
        self.state = CustomerState((self.expired,), True, False)
        self.policy = ApprovedPolicy(
            "fixture-campaign", "fixture-copy-v1", "email", frozenset({"pro"}),
            timedelta(0), timedelta(days=2), timedelta(minutes=20), 2,
        )
        self.read = Mock(side_effect=lambda *_: self.state)
        self.render = Mock(return_value=object())  # opaque fixture; no real copy
        self.send = Mock(return_value=SendResult.ACCEPTED)
        self.account_lock = RLock()

    def clear_to(self, *subscriptions, allowed=True, pending=False):
        self.state = CustomerState(subscriptions, allowed, pending)

    def run_candidate(self, **changes):
        transport = changes.pop("send", self.send)
        provider = changes.pop("provider", None)
        def guarded_provider(customer, channel, message, key, accept_once):
            return accept_once(lambda: transport(customer, channel, message, key))
        args = dict(
            policy=self.policy, read_state=self.read, render_approved=self.render,
            send=provider or guarded_provider, ledger=self.ledger, clock=lambda: self.now,
            account_fence=lambda _: self.account_lock,
        )
        args.update(changes)
        return process_paid_expiry("synthetic-user", **args)

    def test_unconfigured_has_no_side_effects(self):
        self.assertEqual(self.run_candidate(policy=None), "not_configured")
        self.read.assert_not_called()
        self.render.assert_not_called()
        self.send.assert_not_called()

    def test_missing_approved_content_does_not_reserve_or_send(self):
        self.render.return_value = None
        self.assertEqual(self.run_candidate(), "template_unavailable")
        self.send.assert_not_called()
        self.render.return_value = object()
        self.assertEqual(self.run_candidate(), "sent")
        self.assertEqual(
            self.render.call_args.args,
            ("fixture-campaign", "fixture-copy-v1", "email", "synthetic-user", self.expired.current_period_end.astimezone(timezone.utc)),
        )

    def test_expiry_uses_absolute_time_and_cairo_window(self):
        end = _NOW.replace(hour=12)
        self.clear_to(SubscriptionPeriod("pro", "active", end, True))
        self.assertEqual(self.run_candidate(), "ineligible")  # same Cairo date, not expired
        self.now = end.replace(hour=20)
        self.assertEqual(self.run_candidate(), "ineligible")
        self.now = end
        self.assertEqual(self.run_candidate(), "sent")  # exactly expiry time

    def test_explicit_minimum_age_and_maximum_cutoffs(self):
        delayed = replace(self.policy, min_age=timedelta(hours=2))
        self.now = self.expired.current_period_end + delayed.min_age - timedelta(microseconds=1)
        self.assertEqual(self.run_candidate(policy=delayed), "ineligible")
        self.send.assert_not_called()
        self.now += timedelta(microseconds=1)
        self.assertEqual(self.run_candidate(policy=delayed), "sent")

        with tempfile.TemporaryDirectory() as folder:
            ledger = LocalLedger(Path(folder) / "ledger.sqlite")
            self.now = self.expired.current_period_end + delayed.max_age + timedelta(microseconds=1)
            self.assertEqual(self.run_candidate(policy=delayed, ledger=ledger), "ineligible")
            self.now -= timedelta(microseconds=1)
            self.assertEqual(self.run_candidate(policy=delayed, ledger=ledger), "sent")

        for bad in (-timedelta(seconds=1), self.policy.max_age):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                replace(self.policy, min_age=bad)

    def test_canceled_future_paid_period_prevents_older_expiry_send(self):
        future_end = _NOW + timedelta(hours=2)
        future = SubscriptionPeriod("pro", "canceled", future_end, True)
        self.clear_to(self.expired, future)
        self.assertEqual(self.run_candidate(), "ineligible")
        self.send.assert_not_called()

        # Cancellation is not an opt-out. The latest term qualifies only at its
        # own real expiry; any preference-based suppression is a separate input.
        self.now = future_end
        self.assertEqual(self.run_candidate(), "sent")
        self.assertEqual(self.render.call_args.args[-1], future_end.astimezone(timezone.utc))

    def test_pending_then_confirmed_renewal_remains_suppressed(self):
        self.clear_to(self.expired, pending=True)
        self.assertEqual(self.run_candidate(), "ineligible")
        self.clear_to(self.expired, SubscriptionPeriod("pro", "canceled", _NOW + timedelta(days=1), True))
        self.assertEqual(self.run_candidate(), "ineligible")
        self.send.assert_not_called()

    def test_before_and_after_cairo_hours(self):
        self.now = _NOW.replace(hour=9, minute=59)
        self.assertEqual(self.run_candidate(), "ineligible")
        self.now = _NOW.replace(hour=10)
        self.assertEqual(self.run_candidate(), "sent")

    def test_override_cannot_include_free_or_lifetime(self):
        for plan in ("lifetime", "free"):
            with self.subTest(plan=plan), self.assertRaises(ValueError):
                ApprovedPolicy("draft", "copy", "email", frozenset({plan}), timedelta(0), timedelta(days=2), timedelta(minutes=1), 2)

    def test_unpaid_excluded_out_of_audience_and_stale(self):
        for row in (
            SubscriptionPeriod("pro", "trialing", self.expired.current_period_end, True),
            SubscriptionPeriod("pro", "canceled", self.expired.current_period_end, False),
            SubscriptionPeriod("pro", "canceled", self.expired.current_period_end, True, provider="trial"),
            SubscriptionPeriod("pro", "canceled", self.expired.current_period_end, True, provider=" TRIAL "),
            SubscriptionPeriod("lifetime", "canceled", self.expired.current_period_end, True),
            SubscriptionPeriod("free", "canceled", self.expired.current_period_end, True),
            SubscriptionPeriod("vip_only", "canceled", self.expired.current_period_end, True),
            SubscriptionPeriod("pro", "canceled", _NOW - timedelta(days=3), True),
        ):
            with self.subTest(row=row):
                self.clear_to(row)
                self.assertEqual(self.run_candidate(), "ineligible")
        self.send.assert_not_called()

    def test_latest_unverified_period_blocks_old_verified_expiry(self):
        self.clear_to(self.expired, SubscriptionPeriod("pro", "canceled", _NOW, False))
        self.assertEqual(self.run_candidate(), "ineligible")
        self.send.assert_not_called()

    def test_renewal_and_unknown_current_period_are_suppressed(self):
        for renewed in (
            SubscriptionPeriod("pro", "active", _NOW + timedelta(days=30), True),
            SubscriptionPeriod("vip_only", "active", _NOW + timedelta(days=30), False),
            SubscriptionPeriod("pro_lifetime", "active", _NOW - timedelta(days=1), True),
            SubscriptionPeriod("pro", "active", None, True),
            SubscriptionPeriod("pro", "trialing", _NOW + timedelta(days=1), False),
        ):
            self.clear_to(self.expired, renewed)
            self.assertEqual(self.run_candidate(), "ineligible")
        self.send.assert_not_called()

    def test_preferences_and_payment_reconciliation_fail_closed(self):
        for allowed, pending in ((False, False), (None, False), (True, True), (True, None)):
            self.clear_to(self.expired, allowed=allowed, pending=pending)
            self.assertEqual(self.run_candidate(), "ineligible")
        self.read.side_effect = OSError
        self.assertEqual(self.run_candidate(), "state_unavailable")
        self.send.assert_not_called()

    def test_recheck_catches_renewal_or_opt_out_after_reservation(self):
        for late_state in (
            CustomerState((self.expired, SubscriptionPeriod("pro", "active", _NOW + timedelta(days=1), True)), True, False),
            CustomerState((self.expired,), False, False),
        ):
            with tempfile.TemporaryDirectory() as folder:
                ledger = LocalLedger(Path(folder) / "ledger.sqlite")
                self.read.side_effect = (self.state, late_state)
                self.assertEqual(self.run_candidate(ledger=ledger), "blocked")
        self.send.assert_not_called()

    def test_opt_out_on_fresh_check_remains_blocked_after_reopen(self):
        opted_out = CustomerState((self.expired,), False, False)
        self.read.side_effect = (self.state, opted_out)
        self.assertEqual(self.run_candidate(), "blocked")
        self.read.side_effect = None
        self.read.return_value = self.state
        self.assertEqual(self.run_candidate(ledger=LocalLedger(self.path)), "duplicate_or_deferred")
        self.send.assert_not_called()

    def test_transient_recheck_failure_is_retried_only_after_delay(self):
        self.read.side_effect = (self.state, OSError("temporary fixture failure"))
        self.assertEqual(self.run_candidate(), "state_retryable")
        self.send.assert_not_called()
        self.read.side_effect = None
        self.read.return_value = self.state
        self.assertEqual(self.run_candidate(), "duplicate_or_deferred")
        self.send.assert_not_called()
        self.now += timedelta(minutes=20)
        self.assertEqual(self.run_candidate(), "sent")
        self.send.assert_called_once()

    def test_dedup_across_reopen_and_copy_channel_change_then_new_term(self):
        self.assertEqual(self.run_candidate(), "sent")
        changed = ApprovedPolicy(
            "fixture-another", "fixture-copy-v2", "telegram", frozenset({"pro"}),
            timedelta(0), timedelta(days=2), timedelta(minutes=20), 2,
        )
        self.assertEqual(self.run_candidate(policy=changed, ledger=LocalLedger(self.path)), "duplicate_or_deferred")
        self.send.assert_called_once()
        new_end = _NOW + timedelta(days=30)
        self.now = new_end + timedelta(hours=1)
        self.clear_to(self.expired, SubscriptionPeriod("pro", "canceled", new_end, True))
        self.assertEqual(self.run_candidate(), "sent")
        self.assertEqual(self.send.call_count, 2)
        self.assertNotEqual(self.send.call_args_list[0].args[-1], self.send.call_args_list[1].args[-1])

    def test_explicit_rejection_retries_same_key_only_after_delay(self):
        self.send.side_effect = (SendResult.NOT_ACCEPTED_RETRYABLE, SendResult.ACCEPTED)
        self.assertEqual(self.run_candidate(), "retryable")
        self.assertEqual(self.run_candidate(), "duplicate_or_deferred")
        self.now += timedelta(minutes=20)
        self.assertEqual(self.run_candidate(), "sent")
        self.assertEqual(self.send.call_args_list[0].args[-1], self.send.call_args_list[1].args[-1])

    def test_retry_stops_at_attempt_limit(self):
        self.send.return_value = SendResult.NOT_ACCEPTED_RETRYABLE
        self.assertEqual(self.run_candidate(), "retryable")
        self.now += timedelta(minutes=20)
        self.assertEqual(self.run_candidate(), "rejected")
        self.now += timedelta(minutes=20)
        self.assertEqual(self.run_candidate(), "duplicate_or_deferred")
        self.assertEqual(self.send.call_count, 2)

    def test_retry_is_rechecked_for_renewal(self):
        self.send.return_value = SendResult.NOT_ACCEPTED_RETRYABLE
        self.assertEqual(self.run_candidate(), "retryable")
        self.now += timedelta(minutes=20)
        self.clear_to(self.expired, SubscriptionPeriod("pro", "active", _NOW + timedelta(days=1), True))
        self.assertEqual(self.run_candidate(), "ineligible")
        self.send.assert_called_once()

    def test_timeout_and_final_rejection_are_not_retried(self):
        for outcome, expected in ((TimeoutError, "unknown"), (SendResult.NOT_ACCEPTED_FINAL, "rejected")):
            with tempfile.TemporaryDirectory() as folder:
                ledger = LocalLedger(Path(folder) / "ledger.sqlite")
                sender = Mock(side_effect=outcome) if outcome is TimeoutError else Mock(return_value=outcome)
                self.assertEqual(self.run_candidate(ledger=ledger, send=sender), expected)
                self.now += timedelta(minutes=20)
                self.assertEqual(self.run_candidate(ledger=ledger, send=sender), "duplicate_or_deferred")
                sender.assert_called_once()

    def test_ambiguous_provider_result_is_not_retried_after_reopen(self):
        self.send.return_value = SendResult.UNKNOWN
        self.assertEqual(self.run_candidate(), "unknown")
        self.now += timedelta(hours=3)
        self.assertEqual(self.run_candidate(ledger=LocalLedger(self.path)), "duplicate_or_deferred")
        self.send.assert_called_once()

    def test_no_retry_if_result_could_not_be_persisted(self):
        self.ledger.finish = Mock(side_effect=OSError)
        self.assertEqual(self.run_candidate(), "needs_reconciliation")
        other_ledger = LocalLedger(self.path)
        self.assertEqual(self.run_candidate(ledger=other_ledger), "duplicate_or_deferred")
        self.send.assert_called_once()

    def test_claim_failure_never_reaches_provider(self):
        self.ledger.claim = Mock(side_effect=OSError)
        self.assertEqual(self.run_candidate(), "ledger_unavailable")
        self.send.assert_not_called()

    def test_two_workers_cannot_claim_twice(self):
        second = LocalLedger(self.path)
        with ThreadPoolExecutor(max_workers=2) as pool:
            values = list(pool.map(lambda l: l.claim("fixture-key", _NOW, 2), (self.ledger, second)))
        self.assertEqual(sorted(values), [0, 1])


    def test_missing_acceptance_fence_never_calls_sender(self):
        self.assertEqual(self.run_candidate(account_fence=None), "fence_unavailable")
        self.read.assert_not_called()
        self.send.assert_not_called()

    def test_renewal_during_provider_intake_prevents_final_acceptance(self):
        started, renewed = Event(), Event()

        def provider(*args):
            started.set()
            if not renewed.wait(3):
                raise RuntimeError("renewal fixture did not run")
            return args[-1](lambda: self.send(*args[:-1]))

        with ThreadPoolExecutor(max_workers=1) as pool:
            candidate = pool.submit(self.run_candidate, provider=provider)
            try:
                self.assertTrue(started.wait(3))
                # Same per-account fence used by the provider's accept gate.
                with self.account_lock:
                    self.clear_to(self.expired, SubscriptionPeriod("pro", "active", _NOW + timedelta(days=1), True))
            finally:
                renewed.set()
            self.assertEqual(candidate.result(timeout=4), "blocked")
        self.send.assert_not_called()

    def test_acceptance_first_is_not_recalled_by_later_renewal(self):
        at_accept, renewal_attempt, renewal_done = Event(), Event(), Event()
        sequence = []

        def accept():
            at_accept.set()
            if not renewal_attempt.wait(3):
                raise RuntimeError("renewal fixture did not run")
            if renewal_done.is_set():
                raise AssertionError("renewal bypassed the shared fence")
            sequence.append("accepted")
            return SendResult.ACCEPTED

        def renew():
            if not at_accept.wait(3):
                raise RuntimeError("provider did not enter acceptance")
            renewal_attempt.set()
            with self.account_lock:
                self.clear_to(self.expired, SubscriptionPeriod("pro", "active", _NOW + timedelta(days=1), True))
                sequence.append("renewed")
                renewal_done.set()

        with ThreadPoolExecutor(max_workers=2) as pool:
            pending = pool.submit(renew)
            candidate = pool.submit(self.run_candidate, provider=lambda *args: args[-1](accept))
            self.assertEqual(candidate.result(timeout=5), "sent")
            pending.result(timeout=5)
        self.assertEqual(sequence, ["accepted", "renewed"])
        self.assertEqual(self.run_candidate(), "ineligible")

    def test_provider_timeout_after_acceptance_keeps_claim_across_workers(self):
        def provider(*args):
            self.assertIs(args[-1](lambda: self.send(*args[:-1])), SendResult.ACCEPTED)
            raise TimeoutError("accepted but reply lost")

        self.assertEqual(self.run_candidate(provider=provider), "unknown")
        self.now += timedelta(minutes=20)
        self.assertEqual(self.run_candidate(ledger=LocalLedger(self.path)), "duplicate_or_deferred")
        self.send.assert_called_once()

    def test_unfenced_acceptance_or_deferred_callback_is_not_trusted(self):
        queued = []

        def unsupported(*args):
            queued.append(args[-1])
            return SendResult.ACCEPTED  # reported acceptance without the gate

        self.assertEqual(self.run_candidate(provider=unsupported), "unknown")
        self.assertIs(queued[0](self.send), SendResult.UNKNOWN)
        self.send.assert_not_called()
        self.assertEqual(self.run_candidate(ledger=LocalLedger(self.path)), "duplicate_or_deferred")

    def test_provider_cannot_enter_acceptance_twice(self):
        def provider(*args):
            gate = args[-1]
            acceptance = lambda: self.send(*args[:-1])
            first = gate(acceptance)
            self.assertIs(gate(acceptance), SendResult.UNKNOWN)
            return first
        self.assertEqual(self.run_candidate(provider=provider), "sent")
        self.send.assert_called_once()

    def test_fence_outage_before_boundary_is_retryable_without_sending(self):
        def unavailable(_):
            raise OSError("synthetic fence only")
        self.assertEqual(self.run_candidate(account_fence=unavailable), "state_retryable")
        self.send.assert_not_called()
        self.assertEqual(self.run_candidate(), "duplicate_or_deferred")
        self.now += timedelta(minutes=20)
        self.assertEqual(self.run_candidate(), "sent")
        self.send.assert_called_once()

if __name__ == "__main__":
    unittest.main()

