"""Offline RPC adapter contract tests; never construct a Supabase client."""
from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import Mock

from api.paid_expiry_postgres_ledger import PostgresLedger


FIXTURE_KEY = "00000000-0000-0000-0000-000000000001"
FIXTURE_NOW = datetime(2026, 12, 19, 18, 0, tzinfo=timezone.utc)


class PostgresLedgerTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.rpc = self.client.rpc.return_value
        self.ledger = PostgresLedger(self.client)

    def test_claim_uses_scalar_result_and_never_forwards_worker_clock(self):
        self.rpc.execute.return_value.data = 2
        self.assertEqual(self.ledger.claim(FIXTURE_KEY, FIXTURE_NOW, 3), 2)
        self.client.rpc.assert_called_once_with(
            "claim_paid_expiry_delivery", {"p_delivery_key": FIXTURE_KEY, "p_max_attempts": 3}
        )

    def test_zero_stays_no_claim_and_invalid_response_fails_closed(self):
        self.rpc.execute.return_value.data = 0
        self.assertEqual(self.ledger.claim(FIXTURE_KEY, FIXTURE_NOW, 3), 0)
        for value in (True, -1, 4, None, {"attempt": 1}, "1"):
            with self.subTest(value=value):
                self.rpc.execute.return_value.data = value
                with self.assertRaises(RuntimeError):
                    self.ledger.claim(FIXTURE_KEY, FIXTURE_NOW, 3)

    def test_finish_passes_exact_attempt_result_and_canonical_retry_time(self):
        self.rpc.execute.return_value.data = True
        retry = datetime(2026, 12, 19, 20, 30, tzinfo=timezone(timedelta(hours=2)))
        self.ledger.finish(FIXTURE_KEY, 2, "retryable", retry)
        self.client.rpc.assert_called_once_with(
            "finish_paid_expiry_delivery",
            {
                "p_delivery_key": FIXTURE_KEY,
                "p_attempt": 2,
                "p_state": "retryable",
                "p_retry_after": "2026-12-19T18:30:00+00:00",
            },
        )

    def test_cas_failure_or_malformed_finish_is_not_reported_as_success(self):
        for result in (False, None, 1, {"result": True}):
            with self.subTest(result=result):
                self.rpc.execute.return_value.data = result
                with self.assertRaises(RuntimeError):
                    self.ledger.finish(FIXTURE_KEY, 1, "unknown")

    def test_naive_retry_time_does_not_call_rpc(self):
        with self.assertRaises(ValueError):
            self.ledger.finish(FIXTURE_KEY, 1, "retryable", datetime(2026, 12, 19, 18, 30))
        self.client.rpc.assert_not_called()

    def test_rpc_exception_propagates_without_eager_retry(self):
        self.rpc.execute.side_effect = TimeoutError("fixture timeout")
        with self.assertRaises(TimeoutError):
            self.ledger.claim(FIXTURE_KEY, FIXTURE_NOW, 3)
        self.rpc.execute.assert_called_once()


if __name__ == "__main__":
    unittest.main()

