"""Transaction bridge tests. Fake DB-API connections, no SQL execution."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock
import unittest
from zoneinfo import ZoneInfo

from api.paid_expiry_account_fence import PostgresAccountFence
from api.paid_expiry_journey import (
    ApprovedPolicy, CustomerState, LocalLedger, SendResult, SubscriptionPeriod,
)


USER = "00000000-abcd-4000-8000-000000000001"
OTHER = "00000000-abcd-4000-8000-000000000002"
NOW = datetime(2026, 12, 19, 12, tzinfo=ZoneInfo("Africa/Cairo"))
_LOCK_SQL = "SELECT pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended((%s::uuid)::text, 0))"
_OPTOUT_SQL = "SELECT public.marketing_opt_out_under_account_lock(%s::uuid, %s)"


class FakePrimary:
    def __init__(self):
        self.locks = {USER: Lock(), OTHER: Lock()}
        self.states = {USER: "expired"}
        self.accepted = []

    def connect(self, *, before_lock=None, uncertain_commit=False):
        return FakeConnection(self, before_lock, uncertain_commit)


class FakeConnection:
    autocommit = False

    def __init__(self, primary, before_lock, uncertain_commit):
        self.primary = primary
        self.before_lock = before_lock
        self.uncertain_commit = uncertain_commit
        self.account = None
        self.statements = []
        self.new_state = None
        self.accepted = None
        self.closed = False

    def cursor(self):
        return FakeCursor(self)

    def release(self):
        if self.account is not None:
            self.primary.locks[self.account].release()
            self.account = None

    def commit(self):
        if self.new_state is not None:
            self.primary.states[self.account] = self.new_state
        if self.accepted is not None:
            self.primary.accepted.append(self.accepted)
        self.release()
        if self.uncertain_commit:
            raise TimeoutError("synthetic commit response lost")

    def rollback(self):
        self.release()

    def close(self):
        self.closed = True


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self.row = None

    def execute(self, statement, params=()):
        conn = self.conn
        conn.statements.append((statement, params))
        if statement == _LOCK_SQL:
            account = params[0]
            if conn.before_lock is not None:
                conn.before_lock()
            if not conn.primary.locks[account].acquire(timeout=3):
                raise TimeoutError("mock lock timed out")
            conn.account = account
        elif statement == _OPTOUT_SQL:
            if conn.account != params[0]:
                raise AssertionError("opt-out escaped its lock")
            self.conn.new_state = "opted_out"
            self.row = (True,)
        elif statement not in {
            "SET TRANSACTION ISOLATION LEVEL READ COMMITTED",
            "SELECT pg_catalog.set_config('lock_timeout', %s, true)",
        }:
            raise AssertionError(statement)

    def fetchone(self):
        return self.row

    def close(self):
        pass


class AccountFenceTests(unittest.TestCase):
    def setUp(self):
        self.primary = FakePrimary()
        self.fence = PostgresAccountFence(self.primary.connect, lock_timeout_ms=1500)
        self.expiry = SubscriptionPeriod("pro", "canceled", NOW - timedelta(hours=1), True)
        self.policy = ApprovedPolicy(
            "fixture-only", "copy-v1", "email", frozenset({"pro"}),
            timedelta(0), timedelta(days=1), timedelta(minutes=20), 2,
        )
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ledger = LocalLedger(Path(self.tmp.name) / "claims.sqlite")
        self.locked_reads = []

    def read_value(self, key):
        mode = self.primary.states[key]
        if mode == "renewed":
            term = SubscriptionPeriod("pro", "active", NOW + timedelta(days=30), True)
            return CustomerState((self.expiry, term), True, False)
        return CustomerState((self.expiry,), mode != "opted_out", False)

    def read_locked(self, conn, key, channel):
        self.assertEqual(conn.account, key)
        self.locked_reads.append(conn)
        return self.read_value(key)

    def accept(self, conn, key, channel, payload, delivery_key):
        self.assertIs(conn, self.locked_reads[-1])
        self.assertEqual(key, conn.account)
        conn.accepted = delivery_key
        return SendResult.ACCEPTED

    def run_fixture(self, fence=None, user=USER, **changes):
        from api.paid_expiry_account_fence import process_transactional_expiry
        opts = dict(
            fence=fence or self.fence,
            read_unlocked=lambda uid, _: self.read_value(uid),
            read_locked=self.read_locked,
            accept_transactionally=self.accept,
            policy=self.policy,
            render_approved=lambda *_: "synthetic copy",
            ledger=self.ledger,
            clock=lambda: NOW,
        )
        opts.update(changes)
        return process_transactional_expiry(user, **opts)

    def test_reader_and_acceptance_share_exact_transaction(self):
        self.assertEqual(self.run_fixture(user=USER.upper()), "sent")
        self.assertEqual(len(self.primary.accepted), 1)
        conn, = self.locked_reads
        self.assertEqual(conn.statements, [
            ("SET TRANSACTION ISOLATION LEVEL READ COMMITTED", ()),
            ("SELECT pg_catalog.set_config('lock_timeout', %s, true)", ("1500ms",)),
            (_LOCK_SQL, (USER,)),
        ])
        self.assertTrue(conn.closed)
        self.assertEqual(self.run_fixture(), "duplicate_or_deferred")

    def test_post_lock_state_reads_cannot_escape_account(self):
        with self.fence(USER):
            self.assertIsNotNone(self.fence.connection_for(USER))
            with self.assertRaises(RuntimeError):
                self.fence.connection_for(OTHER)
            with self.assertRaises(RuntimeError), self.fence(USER):
                self.fail("nested transaction was not blocked")
        with self.assertRaises(RuntimeError):
            self.fence.connection_for(USER)

    def test_unconfigured_policy_never_connects(self):
        def forbidden():
            self.fail("disabled delivery opened a connection")
        fence = PostgresAccountFence(forbidden, lock_timeout_ms=100)
        self.assertEqual(self.run_fixture(fence, policy=None), "not_configured")

    def test_autocommit_connection_is_not_a_fence(self):
        conn = self.primary.connect()
        conn.autocommit = True
        fence = PostgresAccountFence(lambda: conn, lock_timeout_ms=10)
        self.assertEqual(self.run_fixture(fence), "state_retryable")
        self.assertEqual(conn.statements, [])
        self.assertTrue(conn.closed)
        self.assertEqual(self.primary.accepted, [])

    def test_explicit_optout_binding_normalizes_and_writes_under_lock(self):
        conn = self.primary.connect()
        fence = PostgresAccountFence(lambda: conn, lock_timeout_ms=10)
        fence.opt_out_preverified(USER.upper(), "   FIXTURE@EXAMPLE.INVALID   ")
        self.assertEqual(conn.statements[-1], (_OPTOUT_SQL, (USER, "fixture@example.invalid")))
        self.assertEqual(self.primary.states[USER], "opted_out")

    def run_writer_first(self, writer):
        at_lock, allow_lock = Event(), Event()
        def pause():
            at_lock.set()
            if not allow_lock.wait(3):
                raise TimeoutError("test writer did not finish")
        dispatch = PostgresAccountFence(
            lambda: self.primary.connect(before_lock=pause), lock_timeout_ms=100,
        )
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(self.run_fixture, dispatch)
            try:
                self.assertTrue(at_lock.wait(3))
                writer()
            finally:
                allow_lock.set()
            self.assertEqual(pending.result(timeout=5), "blocked")
        self.assertEqual(self.primary.accepted, [])
        self.assertEqual(len(self.locked_reads), 1)

    def test_renewal_commits_after_precheck_and_blocks_acceptance(self):
        def emulate_existing_renewal():
            # The test double takes the same account lock as the existing SQL
            # renewal RPC. We do not execute migrations or call a database.
            with self.fence(USER):
                self.fence.connection_for(USER).new_state = "renewed"
        self.run_writer_first(emulate_existing_renewal)

    def test_optout_commits_after_precheck_and_blocks_acceptance(self):
        self.run_writer_first(
            lambda: self.fence.opt_out_preverified(USER, "fixture@example.invalid"),
        )

    def test_acceptance_commits_first_and_optout_is_not_retroactive(self):
        entered, attempted, completed = Event(), Event(), Event()
        optout_fence = PostgresAccountFence(
            lambda: self.primary.connect(before_lock=attempted.set), lock_timeout_ms=100,
        )
        def accept(*args):
            entered.set()
            self.assertTrue(attempted.wait(3))
            self.assertFalse(completed.is_set())
            return self.accept(*args)
        def optout():
            if not entered.wait(3):
                raise TimeoutError("acceptance fixture did not run")
            optout_fence.opt_out_preverified(USER, "fixture@example.invalid")
            completed.set()
        with ThreadPoolExecutor(max_workers=2) as pool:
            writer = pool.submit(optout)
            dispatch = pool.submit(self.run_fixture, accept_transactionally=accept)
            self.assertEqual(dispatch.result(timeout=5), "sent")
            writer.result(timeout=5)
        self.assertEqual(len(self.primary.accepted), 1)
        self.assertEqual(self.primary.states[USER], "opted_out")
        self.assertEqual(self.run_fixture(), "ineligible")

    def test_uncertain_transaction_commit_cannot_reopen_claim(self):
        uncertain = PostgresAccountFence(
            lambda: self.primary.connect(uncertain_commit=True), lock_timeout_ms=100,
        )
        self.assertEqual(self.run_fixture(uncertain), "unknown")
        self.assertEqual(len(self.primary.accepted), 1)
        self.assertEqual(self.run_fixture(), "duplicate_or_deferred")
        self.assertEqual(len(self.primary.accepted), 1)


if __name__ == "__main__":
    unittest.main()

