"""Mock-only checks for the future true-PostgreSQL contention harness."""
from unittest import TestCase, main
from unittest.mock import Mock, patch


from scripts import verify_paid_expiry_pg_contention as harness


NONCE = "0123456789abcdef0123456789abcdef"


class PgContentionHarnessTests(TestCase):
    def test_rejects_connection_option_and_sql_injection_via_fixture_nonce(self):
        for bad in ("", "localhost", "'; SELECT 1;--", "0" * 31, "A" * 32, "0" * 33):
            with self.subTest(nonce=bad), self.assertRaises(ValueError):
                harness.fixture_identity(bad)
        db, marker = harness.fixture_identity(NONCE)
        self.assertEqual(db, f"egx_paid_expiry_fixture_{NONCE}")
        self.assertEqual(marker, f"paid-expiry disposable fixture {NONCE}")

    def test_rejects_tcp_and_multihost_candidates(self):
        for bad in ("localhost", "/tmp/only,localhost", "postgresql://localhost", "/tmp/foo bar", "/tmp/foo%2c"):
            with self.subTest(host=bad), self.assertRaises(ValueError):
                harness.validate_socket_host(bad)
        self.assertEqual(harness.validate_socket_host("/private/fixture-1"), "/private/fixture-1")

    def test_psql_options_disable_password_inheritance_and_nonlocal_host_fallback(self):
        database, _ = harness.fixture_identity(NONCE)
        args, env = harness.connection_args("psql", "/private/fixture-1", 5432, database, "fixture")
        self.assertIn("-w", args)
        self.assertIn("-X", args)
        self.assertEqual(args[args.index("--host") + 1], "/private/fixture-1")
        self.assertEqual(args[args.index("--username") + 1], "service_role")
        self.assertEqual(env["PGPASSFILE"], "/dev/null")
        self.assertEqual(set(env), {"PGCONNECT_TIMEOUT", "PGAPPNAME", "PGPASSFILE", "PGSERVICEFILE", "PGOPTIONS", "LC_ALL"})

    def test_fixture_proof_stops_before_requesting_backend_pid_on_mismatch(self):
        session = Mock()
        session.query.return_value = "f"
        with self.assertRaises(RuntimeError):
            harness.prove_fixture(session, NONCE)
        session.query.assert_called_once()
        query = session.query.call_args.args[0]
        for piece in ("inet_client_addr() is null", "inet_server_addr() is null", NONCE, "current_user = 'service_role'"):
            self.assertIn(piece, query)
        self.assertTrue(query.startswith("select "))

    def test_gate_requires_explicit_fixture_execution_before_socket_access(self):
        with patch.object(harness, "require_local_socket") as probe, patch("sys.stderr"):
            with self.assertRaises(SystemExit) as exc:
                harness.main(["--socket-dir", "/tmp/example", "--fixture-nonce", NONCE])
        self.assertEqual(exc.exception.code, 2)
        probe.assert_not_called()

    def test_first_transaction_does_not_commit_until_second_backend_waits(self):
        events = []
        holder, contender = Mock(), Mock()
        holder.send.side_effect = lambda sql: events.append(("holder", sql))
        holder.query.side_effect = lambda sql: events.append(("left", sql)) or "1"
        contender.send.side_effect = lambda sql: events.append(("right", sql))
        contender.result.side_effect = lambda: events.append(("second_done",)) or "0"

        def observe(first, pid):
            self.assertIs(first, holder)
            self.assertEqual(pid, 7)
            events.append(("observed_waiting",))

        with patch.object(harness, "wait_for_lock", side_effect=observe):
            harness.race(holder, contender, 7, "left case", "right case", "1", "0")

        self.assertEqual(events, [
            ("holder", "begin;"), ("left", "left case"), ("right", "right case"),
            ("observed_waiting",), ("holder", "commit;"), ("second_done",),
        ])

    def test_wait_probe_checks_specific_blocking_backend_not_any_lock(self):
        holder = Mock()
        holder.query.side_effect = ("", "t")
        harness.wait_for_lock(holder, 29)
        holder.query.assert_any_call("select pg_stat_clear_snapshot();")
        sql = holder.query.call_args.args[0]
        self.assertIn("pid = 29 and wait_event_type = 'Lock'", sql)
        self.assertIn("pg_backend_pid() = any(pg_blocking_pids(pid))", sql)

    def test_lock_probe_refuses_to_commit_when_waiting_not_confirmed(self):
        holder, contender = Mock(), Mock()
        holder.query.return_value = "1"
        with patch.object(harness, "wait_for_lock", side_effect=RuntimeError("not waiting")):
            with self.assertRaisesRegex(RuntimeError, "not waiting"):
                harness.race(holder, contender, 7, "left", "right", "1", "0")
        holder.send.assert_called_once_with("begin;")
        contender.result.assert_not_called()


if __name__ == "__main__":
    main()

