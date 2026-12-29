"""Offline tests for app-only, receipt-aware manual medium notifications."""
from __future__ import annotations

import copy
import sys
import importlib.util
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / "artoro_native_push.py"
spec = importlib.util.spec_from_file_location("verified_native_push", SOURCE)
push = importlib.util.module_from_spec(spec)
spec.loader.exec_module(push)

DECISION = "ddea772a-d6dc-46c8-985d-9181dcbf9572"
PRO = "1ac48d81-7f0e-48dc-9fd2-79594eec57dd"
FREE = "d383b51b-246a-437b-ab9b-0da80155b36e"
RECEIPT = "projects/saas-stocks/messages/0:12345%a0123"


def valid_row():
    return {
        "id": 172, "exchange": "EGX", "status": "open", "signal": "BUY",
        "is_public": True, "model_name": "manual_reviewed",
        "rich_details": {"recommendation_source": {
            "kind": "manual", "version": "manual_medium_v1", "decision_id": DECISION,
            "approved_at": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),
        }},
    }


class FakeResponse:
    def __init__(self, code=200, data=None):
        self.status_code = code
        self.data = data
    @property
    def ok(self):
        return self.status_code < 400
    def json(self):
        if isinstance(self.data, Exception):
            raise self.data
        return self.data


class FakeQuery:
    def __init__(self, owner, table):
        self.owner, self.table = owner, table
        self.operation, self.value, self.kwargs = "select", None, {}
        self.filters = []

    def select(self, *args):
        return self

    def eq(self, field, value):
        self.filters.append((field, value))
        return self

    def limit(self, n):
        return self

    def upsert(self, value, **kwargs):
        self.operation, self.value, self.kwargs = "upsert", value, kwargs
        return self

    def delete(self):
        self.operation = "delete"
        return self

    def execute(self):
        if self.table == "scan_results":
            self.owner.scans.append(self.filters)
            if isinstance(self.owner.rows, Exception):
                raise self.owner.rows
            return SimpleNamespace(data=copy.deepcopy(self.owner.rows))
        if self.table == "user_notifications" and self.operation == "upsert":
            for row in self.value:
                self.owner.inbox.setdefault((row["user_id"], row["event_key"]), copy.deepcopy(row))
            return SimpleNamespace(data=[])
        if self.table == "market_cache" and self.operation == "upsert":
            inserted = []
            for row in self.value if isinstance(self.value, list) else [self.value]:
                key = (row["country"], row["cache_key"])
                if key in self.owner.cache and self.kwargs.get("ignore_duplicates"):
                    continue
                self.owner.cache[key] = copy.deepcopy(row)
                inserted.append(row)
            return SimpleNamespace(data=inserted)
        if self.table == "market_cache" and self.operation == "delete":
            index = dict(self.filters)
            self.owner.cache.pop((index["country"], index["cache_key"]), None)
            return SimpleNamespace(data=[])
        raise AssertionError((self.table, self.operation))


class FakeDB:
    def __init__(self, rows):
        self.rows = rows
        self.cache = {}
        self.inbox = {}
        self.scans = []
    def table(self, name):
        return FakeQuery(self, name)


class ConfirmedManualMediumTest(unittest.TestCase):
    def setUp(self):
        self.db = FakeDB([valid_row()])
        self.devices = [
            {"id": "pro-device", "user_id": PRO, "token": "P" * 45},
            {"id": "free-device", "user_id": FREE, "token": "F" * 45},
        ]
        for patcher in (
            patch.object(push, "_settings", return_value=("com.egxbots.artoro", None)),
            patch.object(push, "_all_devices", return_value=self.devices),
            patch.object(push, "_site_followup_pro_user_ids", return_value={PRO}),
            patch.object(push, "_site_followup_billing_enabled", return_value=True),
            patch.object(push, "_access_token", return_value="offline-fixture"),
            patch.object(push.time, "sleep"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.post = patch.object(push.requests, "post").start()
        self.addCleanup(patch.stopall)
        self.post.return_value = FakeResponse(200, {"name": RECEIPT})

    def send(self, row_id=172, decision_id=DECISION):
        return push.notify_confirmed_manual_medium(self.db, row_id, decision_id)

    def evidence(self):
        return [row["payload"] for key, row in self.db.cache.items() if key[0] == "ARTORO_PUSH"]

    def test_exact_active_link_and_one_pro_token(self):
        self.assertEqual(self.send(), {"status": "completed", "accepted": 1, "failed": 0, "devices": 1, "unconfirmed": 0})
        self.post.assert_called_once()
        payload = self.post.call_args.kwargs["json"]["message"]
        self.assertEqual(payload["token"], "P" * 45)
        self.assertEqual(payload["data"]["href"], "/scanner/backtests?tab=all&market=egx&recommendation_id=172")
        self.assertEqual(payload["data"]["event"], "manual-medium:172")
        self.assertEqual(payload["android"]["restricted_package_name"], "com.egxbots.artoro")
        self.assertEqual(payload["android"]["notification"]["tag"], "manual-medium:172")
        self.assertEqual(len(self.db.inbox), 1)
        self.assertEqual(self.evidence()[0]["results"][0]["message_id"], RECEIPT)
        self.assertEqual(self.evidence()[0]["delivery_state"], "fcm_accepted_only")
        self.assertEqual(self.send()["status"], "skipped")
        self.assertEqual(self.post.call_count, 1)
        self.assertEqual(self.evidence()[0]["accepted"], 1)

    def test_verified_row_required_and_mismatches_fail_closed(self):
        for field, value in [
            ("id", 171), ("status", "win"), ("status", "pending"), ("signal", "HOLD"),
            ("exchange", "TADAWUL"), ("is_public", False), ("model_name", "KING"),
            ("rich_details", {}),
        ]:
            with self.subTest(field=field, value=value):
                row = valid_row()
                row[field] = value
                self.db.rows = [row]
                self.assertEqual(self.send()["status"], "not_confirmed")
        for rows in [[], [valid_row(), valid_row()]]:
            self.db.rows = rows
            self.assertEqual(self.send()["status"], "not_confirmed")
        self.db.rows = RuntimeError("disconnected")
        self.assertEqual(self.send()["status"], "confirmation_unavailable")
        self.post.assert_not_called()

    def test_invalid_identifier_or_missing_approval(self):
        for ref in [0, True, 1.2, "1?hack", 9223372036854775808]:
            self.assertEqual(self.send(row_id=ref)["status"], "invalid_reference")
        self.assertEqual(self.send(decision_id="bad")["status"], "invalid_reference")
        for field, value in [
            ("kind", "automatic"), ("version", "manual_legacy"), ("decision_id", FREE),
            ("approved_at", "malformed"), ("approved_at", "2099-01-01T00:00:00Z"),
        ]:
            with self.subTest(field=field):
                row = valid_row()
                row["rich_details"]["recommendation_source"][field] = value
                self.db.rows = [row]
                self.assertEqual(self.send()["status"], "not_confirmed")
        self.post.assert_not_called()

    def test_ambiguous_network_response_not_retried(self):
        self.post.side_effect = push.requests.Timeout("synthetic lost ack")
        value = self.send()
        self.assertEqual(value["status"], "unconfirmed")
        self.assertEqual(value["accepted"], 0)
        self.assertEqual(value["unconfirmed"], 1)
        self.assertEqual(self.evidence()[0]["status"], "unconfirmed")
        self.assertEqual(self.send()["status"], "skipped")
        self.assertEqual(self.post.call_count, 1)
        self.assertFalse(self.db.inbox)

    def test_malformed_success_and_ambiguous_5xx_never_counted(self):
        for case in [
            FakeResponse(200, {}), FakeResponse(200, ValueError("invalid JSON")),
            FakeResponse(200, {"name": 123}), FakeResponse(200, {"name": "id"}),
            FakeResponse(200, {"name": "projects/wrong/messages/abc"}),
            FakeResponse(204, {"name": RECEIPT}), FakeResponse(503, {"error": {"status": "UNAVAILABLE"}}),
        ]:
            with self.subTest(code=case.status_code, data=case.data):
                self.post.reset_mock()
                self.post.return_value = case
                self.db = FakeDB([valid_row()])
                self.assertEqual(self.send()["status"], "unconfirmed")
                self.assertEqual(self.send()["status"], "skipped")
                self.post.assert_called_once()
                self.assertFalse(self.db.inbox)

    def test_definitive_quota_rejection_can_retry_safely(self):
        self.post.side_effect = [FakeResponse(429, {"error": {"status": "QUOTA_EXCEEDED"}}),
                                 FakeResponse(200, {"name": RECEIPT})]
        self.assertEqual(self.send()["accepted"], 1)
        self.assertEqual(self.post.call_count, 2)
        self.assertEqual(self.evidence()[0]["results"][0]["attempts"], 2)

    def test_approved_pending_followup_has_separate_type_and_event_key(self):
        plan = {"id": DECISION, "kind": "manual_conditional_plan", "status": "pending",
                "exchange": "EGX", "needs_confirmation": True}
        class Ledger:
            def __init__(self, db):
                self.db = db
        def read(ledger, id, now, *, has_site_pro=False, require_morning_dispatch=False):
            self.assertIs(ledger.db, self.db)
            self.assertEqual(id, DECISION)
            self.assertTrue(has_site_pro)
            self.assertTrue(require_morning_dispatch)
            return plan
        fake = SimpleNamespace(CheckpointLedger=Ledger, read_approved_manual_plan=read)
        with patch.dict(sys.modules, {"api.manual_medium": fake}):
            self.assertEqual(push.notify_approved_medium_followup(self.db, DECISION, now=datetime.fromisoformat("2026-12-29T07:00:00+02:00"))["status"], "completed")
            self.assertEqual(push.notify_approved_medium_followup(self.db, DECISION, now=datetime.fromisoformat("2026-12-29T07:00:00+02:00"))["status"], "skipped")
            plan["status"] = "open"
            self.assertEqual(push.notify_approved_medium_followup(self.db, DECISION, now=datetime.fromisoformat("2026-12-29T07:00:00+02:00"))["status"], "not_confirmed")
        self.post.assert_called_once()
        payload = self.post.call_args.kwargs["json"]["message"]["data"]
        self.assertEqual(payload["subkind"], "medium_followup")
        self.assertEqual(payload["event"], f"medium-followup:{DECISION}")
        self.assertEqual(payload["href"], f"/?market=egx&followup_id={DECISION}#medium-followups")
        self.assertIn("الدخول مشروط", payload["body"])

    def test_morning_slot_all_three_separately_and_no_early_or_late_attempt(self):
        ids = [DECISION, FREE, PRO]
        class Ledger:
            def __init__(self, db):
                self.db = db
        verified = []
        def read(ledger, id, now, *, has_site_pro=False, require_morning_dispatch=False):
            self.assertTrue(has_site_pro and require_morning_dispatch)
            verified.append(id)
            return {"id": id, "kind": "manual_conditional_plan", "status": "pending",
                    "exchange": "EGX", "needs_confirmation": True}
        fake = SimpleNamespace(CheckpointLedger=Ledger, read_approved_manual_plan=read)
        with patch.dict(sys.modules, {"api.manual_medium": fake}):
            for instant in ["2026-12-29T04:12:00+02:00", "2026-12-29T06:59:59+02:00",
                            "2026-12-29T07:03:00+02:00", "2026-12-29T10:00:00+02:00"]:
                for id in ids:
                    self.assertEqual(push.notify_approved_medium_followup(
                        self.db, id, now=datetime.fromisoformat(instant))["status"], "outside_notification_window")
            self.assertEqual(push.notify_approved_medium_followup(
                self.db, ids[0], now=datetime(2026, 12, 29, 7))["status"], "invalid_clock")
            self.assertEqual(verified, [])
            self.post.assert_not_called()
            self.assertFalse(self.db.inbox)
            for index, id in enumerate(ids):
                self.assertEqual(push.notify_approved_medium_followup(
                    self.db, id, now=datetime.fromisoformat(f"2026-12-29T07:0{index}:00+02:00"))["status"], "completed")
            for id in ids:
                self.assertEqual(push.notify_approved_medium_followup(
                    self.db, id, now=datetime.fromisoformat("2026-12-29T05:02:59+00:00"))["status"], "skipped")
            self.assertEqual(self.post.call_count, 3)
            self.assertEqual({c.kwargs["json"]["message"]["data"]["event"] for c in self.post.call_args_list},
                             {f"medium-followup:{id}" for id in ids})
            self.assertEqual(len(self.db.inbox), 3)

    def test_pending_followups_refuse_pilot_even_when_mode_is_enabled(self):
        class Ledger:
            def __init__(self, db):
                self.db = db
        plan = {"id": DECISION, "kind": "manual_conditional_plan", "status": "pending",
                "exchange": "EGX", "needs_confirmation": True}
        def read(ledger, id, now, *, has_site_pro=False, require_morning_dispatch=False):
            self.assertTrue(has_site_pro and require_morning_dispatch)
            return plan
        fake = SimpleNamespace(CheckpointLedger=Ledger, read_approved_manual_plan=read)
        clock = datetime.fromisoformat("2026-12-29T07:00:00+02:00")
        with patch.dict(sys.modules, {"api.manual_medium": fake}):
            # Defensive guard is exercised even if the existing settings
            # function were ever to return an enabled pilot package.
            with patch.object(push, "_settings", return_value=("com.egxbots.artoro.pilot", None)):
                self.assertEqual(push.notify_approved_medium_followup(
                    self.db, DECISION, now=clock)["status"], "wrong_followup_package")
            # Exact existing settings also reject enabled pilot mode.
            exact = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(exact)
            with patch.dict(push.os.environ, {"ARTORO_ANDROID_PUSH_MODE":"enabled",
                                             "ARTORO_ANDROID_PUSH_PACKAGE":"com.egxbots.artoro.pilot"}):
                self.assertIsNone(exact._settings())
                with patch.object(push, "_settings", side_effect=exact._settings):
                    self.assertEqual(push.notify_approved_medium_followup(
                       self.db, DECISION, now=clock)["status"], "disabled")
        self.post.assert_not_called()
        self.assertFalse(self.db.inbox)
        self.assertFalse(self.db.cache)

    def test_owner_mode_not_claimed_as_subscriber_distribution(self):
        with patch.object(push, "_settings", return_value=("com.egxbots.artoro.pilot", PRO)):
            self.assertEqual(self.send()["status"], "owner_test_only")
        self.post.assert_not_called()

    def test_followup_recipient_entitlements_match_site_paid_rows(self):
        now = datetime.now(timezone.utc)
        cases = [
            ("vip_only", "active", now + timedelta(minutes=5), True),
            ("chat_only", "active", now + timedelta(minutes=5), True),
            ("pro_lifetime", "active", None, True),
            ("pro", "trialing", now + timedelta(minutes=5), True),
            ("pro", "trialing", now - timedelta(minutes=5), False),
            ("free", "active", None, False),
            ("pro", "expired", None, False),
            ("pro", "active", "invalid-date", False),
        ]
        rows = [{
            "user_id": f"case-{i}", "plan_id": plan, "status": status,
            "current_period_end": date.isoformat() if isinstance(date, datetime) else date,
        } for i, (plan, status, date, _) in enumerate(cases)]
        expected = {f"case-{i}" for i, (_, _, _, allowed) in enumerate(cases) if allowed}
        class SubscriptionOnlyDB:
            def table(self, table_name):
                assert table_name == "subscriptions"  # no standalone trial-only fanout
                return self
            def select(self, fields): return self
            def in_(self, key, values): return self
            def execute(self): return SimpleNamespace(data=rows)
        plans = SimpleNamespace(ALL_PAID_PLAN_IDS={
            "chat_only", "vip_only", "pro_lifetime", "lifetime", "pro_6m", "pro_1y", "pro",
        })
        # This suite patches the lookup for sender tests; run the exact method
        # by loading just the file into a fresh in-process namespace.
        exact = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(exact)
        with patch.dict(sys.modules, {"api.plan_limits": plans}):
            self.assertEqual(exact._site_followup_pro_user_ids(SubscriptionOnlyDB(), [r["user_id"] for r in rows]), expected)

    def test_activated_watch_plan_does_not_implicitly_authorize_active_push(self):
        row = valid_row()
        row["rich_details"]["recommendation_source"].update(
            watch_plan_id=FREE, activation_mode="approved_numeric_intraday_rules")
        self.db.rows = [row]
        self.assertEqual(self.send()["status"], "active_followup_notification_not_approved")
        self.post.assert_not_called()
        self.assertFalse(self.db.inbox)
        self.assertFalse(self.db.cache)

    def test_billing_disabled_never_sends_paid_followup(self):
        with patch.object(push, "_site_followup_billing_enabled", return_value=False):
            self.assertEqual(self.send()["status"], "followup_entitlement_unavailable")
        self.post.assert_not_called()

    def test_no_pro_device_no_actual_send(self):
        with patch.object(push, "_site_followup_pro_user_ids", return_value=set()):
            self.assertEqual(self.send()["status"], "skipped")
        self.post.assert_not_called()
        self.assertFalse(self.db.inbox)


if __name__ == "__main__":
    unittest.main()
