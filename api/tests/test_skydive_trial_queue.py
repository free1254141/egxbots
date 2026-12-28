"""Run the real trial worker against synthetic PostgREST rows and a fake provider."""
from datetime import datetime, timedelta, timezone
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
import re
import sys
import uuid


NOW = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)


def load_lifecycle():
    """Isolate the external-client initialization, not the worker itself."""
    spec = spec_from_file_location("_trial_queue_test", Path(__file__).parents[1] / "marketing_lifecycle.py")
    lifecycle = module_from_spec(spec)
    stock_stub = ModuleType("api.stock_ai")
    stock_stub._init_supabase = lambda: None
    stock_stub.supabase = None
    with patch.dict(sys.modules, {"api.stock_ai": stock_stub}):
        spec.loader.exec_module(lifecycle)
    return lifecycle


def trial_id(i):
    return str(uuid.UUID(int=i + 1))


def email_for(uid):
    return f"{uid}@example.invalid"


class TrialDB:
    def __init__(self, count, *, day=1):
        self.age_hours = 22 if day == 1 else 40
        self.rows = {name: [] for name in (
            "subscription_trials", "payment_entitlement_events", "subscriptions", "ai_chat_messages",
            "marketing_preferences", "profiles", "marketing_message_log",
        )}
        for i in range(count):
            self.add_trial(i, day=day)
        self.scan_queries = []
        self.missing_email = set()
        self.after_reserve = lambda row: None
        self.scan_error = False
        self.batch_claim_error = False

    def add_trial(self, i, *, day):
        uid = trial_id(i)
        start = NOW - timedelta(hours=self.age_hours)
        self.rows["subscription_trials"].append({
            "user_id": uid, "started_at": start.isoformat(),
            "expires_at": (start + timedelta(days=3)).isoformat(),
        })
        self.rows["profiles"].append({"id": uid, "display_name": "QA synthetic"})
        if day == 2:
            self.add_chat(i)

    def add_chat(self, i):
        self.rows["ai_chat_messages"].append({
            "id": trial_id(i), "user_id": trial_id(i), "role": "user",
            "created_at": (NOW - timedelta(hours=2)).isoformat(),
        })

    def paid(self, i):
        self.rows["payment_entitlement_events"].append({"user_id": trial_id(i), "payment_order_id": trial_id(i)})

    def table(self, table):
        return Query(self, table)

    def rpc(self, name, args):
        assert name == "get_user_email_for_marketing"
        uid = args["p_user_id"]
        return SimpleNamespace(execute=lambda: SimpleNamespace(
            data=None if uid in self.missing_email else email_for(uid),
        ))


class Query:
    def __init__(self, db, table):
        self.db = db
        self.table = table
        self.predicates = []
        self.sort = []
        self.n = None
        self.count = None
        self.op = "select"
        self.cursor = None
        self.multi_user_lookup = False

    def select(self, *args, count=None):
        self.count = count
        return self

    def eq(self, key, value):
        self.predicates.append(lambda row: row.get(key) == value)
        return self

    def gt(self, key, value):
        self.predicates.append(lambda row: row[key] > value)
        return self

    def lt(self, key, value):
        self.predicates.append(lambda row: row[key] < value)
        return self

    def gte(self, key, value):
        self.predicates.append(lambda row: row[key] >= value)
        return self

    def lte(self, key, value):
        self.predicates.append(lambda row: row[key] <= value)
        return self

    def in_(self, key, values):
        self.multi_user_lookup = self.table == "marketing_message_log" and key == "user_id"
        self.predicates.append(lambda row: row[key] in values)
        return self

    def order(self, key):
        self.sort.append(key)
        return self

    def or_(self, expression):
        result = re.fullmatch(r"started_at\.gt\.([^,]+),and\(started_at\.eq\.([^,]+),user_id\.gt\.([0-9a-f-]+)\)", expression)
        assert result and result[1] == result[2], expression
        self.cursor = (result[1], result[3])
        self.predicates.append(lambda row: (row["started_at"], row["user_id"]) > self.cursor)
        return self

    def limit(self, n):
        self.n = n
        return self

    def insert(self, row):
        self.op, self.patch = "insert", row.copy()
        return self

    def update(self, patch_):
        self.op, self.patch = "update", patch_
        return self

    def execute(self):
        data = self.db.rows[self.table]
        if self.op == "insert":
            assert self.table == "marketing_message_log"
            if any(row["id"] == self.patch["id"] for row in data):
                raise ValueError("duplicate primary key")
            # Equivalent to the DB default; query cooldown reads use this.
            self.patch["sent_at"] = NOW.isoformat()
            data.append(self.patch)
            self.db.after_reserve(self.patch)
            return SimpleNamespace(data=[self.patch])
        result = [row for row in data if all(predicate(row) for predicate in self.predicates)]
        if self.op == "update":
            for row in result:
                row.update(self.patch)
        if self.sort:
            result.sort(key=lambda row: tuple(row[key] for key in self.sort))
        if self.table == "subscription_trials":
            assert self.n == 20
            self.db.scan_queries.append((tuple(self.sort), self.cursor))
            if self.db.scan_error:
                raise RuntimeError("synthetic database unavailable")
        if self.multi_user_lookup and self.db.batch_claim_error:
            raise RuntimeError("synthetic batch lookup unavailable")
        return SimpleNamespace(data=result[:self.n], count=len(result) if self.count else None)


class TrialQueueTests(TestCase):
    def setUp(self):
        self.lifecycle = load_lifecycle()
        self.provider_calls = []
        self.provider_result = True
        self.db = None

    def run_for(self, db, *, day=1, now=NOW):
        self.db = db

        def send(email, subject, html, info):
            successful_claim = db.rows["marketing_message_log"][-1]
            self.assertEqual(successful_claim["status"], "pending")
            self.assertEqual(info["idempotency_key"], "trial/" + successful_claim["id"])
            self.provider_calls.append(email)
            return self.provider_result

        with (
            patch.object(self.lifecycle, "supabase", db),
            patch.object(self.lifecycle, "RESEND_API_KEY", "qa-synthetic-key"),
            patch.object(self.lifecycle, "datetime", wraps=datetime) as clock,
            patch.object(self.lifecycle, "send_resend_email", side_effect=send),
        ):
            clock.now.return_value = now
            if day == 2:
                return self.lifecycle.process_trial_day2()
            return self.lifecycle.process_trial_day1()

    def test_day1_twenty_first_is_not_starved(self):
        db = TrialDB(21)
        self.assertEqual(self.run_for(db), 20)
        self.assertEqual(self.run_for(db), 1)
        self.assertEqual(self.run_for(db), 0)
        self.assertEqual(self.provider_calls, [email_for(trial_id(i)) for i in range(21)])

    def test_day2_twenty_first_is_not_starved_with_tied_timestamps(self):
        db = TrialDB(21, day=2)
        # Deliberately reverse insertion order to require tie-break ordering.
        db.rows["subscription_trials"].reverse()
        self.assertEqual(self.run_for(db, day=2), 20)
        self.assertEqual(self.run_for(db, day=2), 1)
        self.assertEqual(self.run_for(db, day=2), 0)
        self.assertEqual(self.provider_calls, [email_for(trial_id(i)) for i in range(21)])
        self.assertIn((("started_at", "user_id"), (
            (NOW - timedelta(hours=40)).isoformat(), trial_id(19),
        )), db.scan_queries)

    def test_paid_used_chat_and_already_claimed_page_does_not_hide_next(self):
        db = TrialDB(21)
        for i in range(20):
            if i % 3 == 0:
                db.paid(i)
            elif i % 3 == 1:
                db.add_chat(i)
            else:
                db.rows["marketing_message_log"].append({
                    "id": trial_id(i), "user_id": trial_id(i), "email": email_for(trial_id(i)),
                    "message_type": "trial_day1", "channel": "email", "status": "cancelled",
                    "sent_at": NOW.isoformat(),
                })
        self.assertEqual(self.run_for(db), 1)
        self.assertEqual(self.provider_calls, [email_for(trial_id(20))])
        self.assertEqual(len(db.scan_queries), 2)

    def test_bounded_scan_resumes_across_ticks(self):
        db = TrialDB(101)
        for i in range(100):
            db.paid(i)
        self.assertEqual(self.run_for(db), 0)
        self.assertEqual(len(db.scan_queries), 5)
        self.assertEqual(self.run_for(db), 1)
        self.assertEqual(len(db.scan_queries), 6)
        self.assertEqual(self.provider_calls, [email_for(trial_id(100))])

    def test_dispatch_budget_covers_failed_provider_attempts(self):
        db = TrialDB(21)
        self.provider_result = False
        self.assertEqual(self.run_for(db), 0)
        self.assertEqual(len(self.provider_calls), 20)
        self.assertTrue(all(row["status"] == "failed" for row in db.rows["marketing_message_log"]))
        self.provider_result = True
        self.assertEqual(self.run_for(db), 1)
        self.assertEqual(len(self.provider_calls), 21)
        self.assertEqual(self.run_for(db), 0)

    def test_moving_data_does_not_shift_next_page(self):
        db = TrialDB(21)
        self.assertEqual(self.run_for(db), 20)
        # A row in the previous page can disappear without causing an offset skip.
        del db.rows["subscription_trials"][0]
        self.assertEqual(self.run_for(db), 1)
        self.assertEqual(self.provider_calls[-1], email_for(trial_id(20)))

    def test_resume_kept_after_database_failure(self):
        db = TrialDB(21)
        self.assertEqual(self.run_for(db), 20)
        db.scan_error = True
        self.assertEqual(self.run_for(db), 0)
        db.scan_error = False
        self.assertEqual(self.run_for(db), 1)
        self.assertEqual(len(self.provider_calls), 21)

    def test_payment_after_reservation_never_calls_provider(self):
        db = TrialDB(21)
        for i in range(20):
            db.paid(i)
        db.after_reserve = lambda row: db.paid(20)
        self.assertEqual(self.run_for(db), 0)
        self.assertEqual(self.provider_calls, [])
        self.assertEqual(len(db.rows["marketing_message_log"]), 1)
        claim = db.rows["marketing_message_log"][0]
        self.assertEqual(claim["status"], "cancelled")
        self.assertEqual(claim["metadata"]["cancel_reason"], "paid_or_unknown")
        self.assertEqual(self.run_for(db), 0)

    def test_chat_usage_changes_after_day2_reservation(self):
        db = TrialDB(21, day=2)
        for i in range(20):
            db.paid(i)
        db.after_reserve = lambda row: db.rows["ai_chat_messages"].pop()
        self.assertEqual(self.run_for(db, day=2), 0)
        self.assertEqual(self.provider_calls, [])
        self.assertEqual(len(db.rows["marketing_message_log"]), 1)
        self.assertEqual(db.rows["marketing_message_log"][0]["metadata"]["cancel_reason"],
                         "chat_usage_changed_or_unknown")

    def test_batch_lookup_failure_and_process_restart_still_dedup(self):
        db = TrialDB(21)
        self.assertEqual(self.run_for(db), 20)
        self.lifecycle = load_lifecycle()
        db.batch_claim_error = True
        # A failed optimization must not resend old claims. It uses up the bounded
        # dispatch attempt budget this tick, then reaches the next row.
        self.assertEqual(self.run_for(db), 0)
        self.assertEqual(self.run_for(db), 1)
        self.assertEqual(len(self.provider_calls), 21)

    def test_resume_still_applies_fresh_window_and_wraps(self):
        db = TrialDB(22)
        for row in db.rows["subscription_trials"][:-1]:
            start = NOW - timedelta(hours=34)
            row["started_at"] = start.isoformat()
            row["expires_at"] = (start + timedelta(days=3)).isoformat()
        self.assertEqual(self.run_for(db), 20)
        # The old cohort has aged out. Only the later row remains eligible,
        # even though it sorts after the saved cursor.
        later = NOW + timedelta(hours=3)
        self.assertEqual(self.run_for(db, now=later), 1)
        self.assertEqual(self.provider_calls[-1], email_for(trial_id(21)))
        self.assertNotIn(email_for(trial_id(20)), self.provider_calls)
        self.assertEqual(self.run_for(db, now=later), 0)

    def test_final_24h_and_wrong_window_are_not_eligible(self):
        db = TrialDB(3)
        db.rows["subscription_trials"][0]["expires_at"] = (NOW + timedelta(hours=24)).isoformat()
        db.rows["subscription_trials"][1]["started_at"] = (NOW - timedelta(hours=19)).isoformat()
        db.rows["subscription_trials"][2]["started_at"] = (NOW - timedelta(hours=36)).isoformat()
        self.assertEqual(self.run_for(db), 0)
        self.assertEqual(self.provider_calls, [])
