"""Replay the Dec 31 delayed opening through actual watch and scheduler code."""
import ast
import asyncio
import json
from datetime import timedelta
from pathlib import Path
import socket
import sys
from types import SimpleNamespace
from unittest import TestCase, mock, main
from uuid import uuid4

import api
from api import daily_job_scheduler as scheduler
from api import manual_medium_activate as activation
from api import manual_medium_entry_delivery as delivery
from api.manual_medium_watch_checks import ATTEMPT_KEY
from tests.test_medium_range_automation_offline import POLICY, RangeDB, planid, points, stamp


DAILY_TREE = ast.parse((Path(__file__).resolve().parents[1]/"api/daily_bot_run.py").read_text())
DAILY = next(n for n in DAILY_TREE.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "run_daily_job")
WATCH = next(n for n in DAILY.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "_check_reviewed_pending_watches")
CACHE = next(n for n in DAILY_TREE.body if isinstance(n, ast.FunctionDef) and n.name == "_daily_medium_quote_cache")
MARKET_DAYS = (0, 1, 2, 3, 6)


def at(time, date="2026-12-31"):
    return stamp(f"{date}T{time}+02:00")


class RetryIntegration(TestCase):
    def setUp(self):
        self.db = RangeDB()
        self.now = at("10:15:16")
        self.logs = []
        self.telegram = mock.Mock(return_value={
            "ok": True, "result": {"message_id": 25, "chat": {"id": -1001234567890}, "message_thread_id": 3}})
        self.android = mock.Mock(return_value={"status": "completed", "accepted": 1, "devices": 1})
        self.provider = mock.Mock(return_value={})
        self.monotonic = 1000
        self._ctx(mock.patch.dict("os.environ", {
            "TESTING": "true", "TELEGRAM_RECOMMENDATIONS_READ_ONLY": "false",
            "MANUAL_MEDIUM_INTRADAY_ACTIVATION_ENABLED": "true",
            "MANUAL_MEDIUM_OBSERVED_LIFECYCLE_READY": "true",
            "MANUAL_MEDIUM_OBSERVED_PRESENTATION_READY": "true",
            "MANUAL_MEDIUM_OBSERVATION_AUDIT_ENABLED": "true",
            "EGX_HOLIDAY_DATES": ""}))
        for name in ("connect", "connect_ex"):
            self._ctx(mock.patch.object(socket.socket, name, side_effect=AssertionError("no network")))
        for module in (activation, delivery):
            self._ctx(mock.patch.object(module, "replace_checkpoint", self.db.write))
        for module in ("api.manual_medium_watch_checks", "api.manual_medium_continuation"):
            self._ctx(mock.patch(module+".replace_checkpoint", self.db.write))
        self._ctx(mock.patch("api.manual_medium_service._policy", return_value=POLICY))
        self._ctx(mock.patch.object(activation, "_QUOTE_CACHE", {}))
        self._ctx(mock.patch.object(activation, "_QUOTE_SESSION", None))
        self._ctx(mock.patch.object(activation, "_QUOTE_BACKOFF", None))
        self._ctx(mock.patch.object(activation, "time", SimpleNamespace(monotonic=lambda: self.monotonic)))
        self.stock = SimpleNamespace(supabase=self.db, _init_supabase=mock.Mock())
        self._ctx(mock.patch.object(api, "stock_ai", self.stock, create=True))
        self._ctx(mock.patch.dict(sys.modules, {
            "api.stock_ai": self.stock,
            "api.scanner_alerts_engine": SimpleNamespace(_fetch_egx_timestamped_quotes=self.provider)}))
        self.lifecycle = self._ctx(mock.patch("api.manual_medium_observed_exit.review_active_same_day_observed_watches",
                             return_value={"prior_reviews": {}}))

        real_run = activation.run_approved_intraday_activation
        self._ctx(mock.patch.object(activation, "run_approved_intraday_activation",
            side_effect=lambda *a, **kw: real_run(*a, **kw, clock=lambda: self.now)))
        real_dispatch = delivery.dispatch_confirmed_manual_medium_entry
        self._ctx(mock.patch.object(delivery, "dispatch_confirmed_manual_medium_entry",
            side_effect=lambda client, plan_id, **kw: real_dispatch(
                client, plan_id, **kw, telegram_sender=self.telegram, android_sender=self.android,
                vip_target="-1001234567890_3", free_target="-1009876543210")))
        original_rpc = self.db.rpc

        def rpc(*args):
            result = original_rpc(*args)
            if self.db.scans:
                self.db.scans[-1]["created_at"] = self.now.isoformat()
            return result

        self.db.rpc = rpc
        self.audit = self._ctx(mock.patch("api.manual_medium_watch_checks.audit_reviewed_watch_phase",
                                       return_value={"status":"checked_no_activation","count":3}))
        space = {"phase":"morning", "job_run_id":str(uuid4()), "stock_ai":self.stock, "asyncio":asyncio, "json":json,
                 "_append_step_log":lambda *a: self.logs.append(a)}
        exec(compile(ast.Module(body=[CACHE, WATCH], type_ignores=[]), "<actual daily watch check>", "exec"), space)
        self.daily_check = space["_check_reviewed_pending_watches"]

    def _ctx(self, p):
        value = p.start()
        self.addCleanup(p.stop)
        return value

    def retry(self, last=None, enabled=True, active_days=MARKET_DAYS):
        return scheduler._run_periodic_medium_watch_activation_if_due(
            self.now, enabled, active_days, "12:15", last)

    def move(self, now):
        self.monotonic += max(0, (now - self.now).total_seconds())
        self.now = now

    def test_initial_empty_bar_is_not_quote_then_periodic_verified_point_opens_once(self):
        asyncio.run(self.daily_check())
        self.assertIn("causal_quote_or_context_unavailable", str(self.logs))
        self.assertIn("Initial", str(self.logs))
        self.assertEqual(self.provider.call_count, 1)
        self.assertFalse(self.db.calls or self.db.scans)
        self.move(at("10:18:30"))
        # An in-range stock_prices bar is not a timestamped provider point.
        self.provider.return_value = {"EFIH": {"date": "2026-12-31", "close": 25.11, "volume": 16_000}}
        asyncio.run(self.daily_check(after_price_sync=True))
        self.audit.assert_called_once()
        self.lifecycle.assert_called_once()
        self.assertIn("After price sync", str(self.logs))
        self.assertFalse(self.db.calls or self.db.scans)
        self.telegram.assert_not_called()
        self.android.assert_not_called()

        self.move(at("10:20:05"))
        self.provider.return_value = points({"EFIH":25.11, "MHOT":16.4, "QNBE":56.95}, at("10:04:30"))
        slot = self.retry()
        self.assertIsNotNone(slot)
        self.assertEqual(self.provider.call_count, 3)
        self.assertEqual([(row["symbol"], row["entry_price"]) for row in self.db.scans], [("EFIH", 25.11)])
        claim = self.db.rows[ATTEMPT_KEY+planid("EFIH")]["payload"]
        self.assertEqual("confirmed", claim["status"])
        self.assertEqual("2026-12-31T08:04:30+00:00", claim["quote_receipt"]["as_of"])
        self.assertEqual("observed_price_not_broker_fill", claim["quote_receipt"]["execution"])
        self.assertIn("EFIH", self.telegram.call_args.args[0]["text"])
        self.assertEqual("pro", self.android.call_args.kwargs["audience"])
        self.telegram.assert_called_once()
        self.android.assert_called_once()

        self.move(at("10:20:20"))
        self.assertEqual(self.retry(slot), slot)
        self.assertEqual(self.provider.call_count, 3)

        self.move(at("10:25:05"))
        self.provider.return_value = points({"EFIH":25.12, "MHOT":16.40, "QNBE":56.95}, at("10:09:30"))
        self.assertNotEqual(self.retry(slot), slot)
        self.assertEqual(set(self.provider.call_args.args[0]), {"MHOT", "QNBE"})
        self.assertEqual(len(self.db.calls), 1)
        self.telegram.assert_called_once()
        self.android.assert_called_once()

    def test_after_sync_can_catch_first_quote_without_waiting_for_slot(self):
        asyncio.run(self.daily_check())
        self.move(at("10:18:30"))
        self.provider.return_value = points({"EFIH":25.11}, at("10:02:40"))
        asyncio.run(self.daily_check(after_price_sync=True))
        self.assertEqual(len(self.db.scans), 1)
        self.assertIn("After price sync", str(self.logs))
        self.telegram.assert_called_once()
        self.android.assert_called_once()

    def test_production_uuid_confirmed_midday_worker_recovers_missing_delivery(self):
        self.move(at("12:45:11"))
        self.provider.return_value = points({"EFIH":25.11}, at("12:29:30"))
        uuid_id = "5aeb75f1-0e9b-441f-af11-cae8a578d4ca"
        original_rpc = self.db.rpc

        def uuid_rpc(*args):
            result = original_rpc(*args)
            if self.db.scans:
                self.db.scans[-1]["id"] = uuid_id
            return result

        self.db.rpc = uuid_rpc
        dispatch = delivery.dispatch_confirmed_manual_medium_entry
        actual_dispatch = dispatch.side_effect
        # Simulate the earlier deployed delivery gate failing before either
        # channel claim. The immutable confirmed UUID row is already real.
        dispatch.side_effect = None
        dispatch.return_value = {"status": "fresh_open_entry_not_confirmed"}
        first = self.retry()
        self.assertEqual(len(self.db.calls), 1)
        self.assertEqual(self.db.scans[0]["id"], uuid_id)
        claim = self.db.rows[ATTEMPT_KEY+planid("EFIH")]["payload"]
        self.assertEqual(claim["row_id"], uuid_id)
        self.assertEqual(claim["status"], "confirmed")
        self.assertNotIn(delivery._VIP_KEY + planid("EFIH"), self.db.rows)
        self.assertNotIn(delivery._ANDROID_KEY + planid("EFIH"), self.db.rows)
        self.telegram.assert_not_called()
        self.android.assert_not_called()

        dispatch.side_effect = actual_dispatch
        self.provider.return_value = {}
        self.move(at("12:50:00"))
        second = self.retry(first)
        self.assertEqual(len(self.db.calls), 1)
        self.assertEqual(len(self.db.scans), 1)
        self.assertNotIn("EFIH", self.provider.call_args.args[0])
        self.telegram.assert_called_once()
        self.android.assert_called_once()

        self.move(at("12:55:00"))
        self.retry(second)
        self.telegram.assert_called_once()
        self.android.assert_called_once()
        self.assertEqual(self.db.rows[delivery._VIP_KEY + planid("EFIH")]["payload"]["status"], "done")
        self.assertEqual(self.db.rows[delivery._ANDROID_KEY + planid("EFIH")]["payload"]["status"], "done")

        # The same persisted row's UUID must also be accepted by the actual
        # management validator. The subsequent stop-only lifecycle must use
        # the UUID as its exact DB update and lifecycle event identity.
        from api.manual_medium_observed_lifecycle import load_observed_entry_claim
        from api.manual_medium_observed_exit import _persist_point
        from api.tests.test_egx_medium_live_trend import MemoryTable
        from copy import deepcopy
        rec = self.db.scans[0]
        day, entry = load_observed_entry_claim(self.db, rec)
        self.assertEqual((day, float(entry)), ("2026-12-31", 25.11))
        rec["updated_at"] = rec["created_at"]
        saved = deepcopy(rec)
        management = SimpleNamespace(table=lambda _name: MemoryTable(saved))
        # Same-session point after publication with a ratchet threshold passed.
        proof = {"price": "28.00", "as_of": "2026-12-31T11:00:00+00:00"}
        result = _persist_point(management, deepcopy(saved),
                                {"status": "holding", "observation": proof},
                                at("13:15:00"))
        self.assertEqual(result["reason"], "verified_trend_levels_raised")
        self.assertEqual(saved["status"], "open")
        self.assertGreater(saved["target_price"], rec["target_price"])
        self.assertGreater(saved["stop_loss"], rec["stop_loss"])
        self.assertEqual(saved["id"], uuid_id)
        stop_point = {"price": "24", "as_of": "2027-01-03T08:15:00+00:00"}
        with mock.patch("api.recommendation_events.record_event", return_value={"id": "fake-event"}) as event:
            closed = _persist_point(management, deepcopy(saved), {
                "status": "verified_exit_point", "reason": "observed_stop_hit",
                "observation": stop_point}, at("10:31:00", "2027-01-03"))
        self.assertEqual(closed["status"], "closed_observed")
        self.assertEqual(event.call_args.args[1], uuid_id)
        self.assertEqual(saved["status"], "loss")

    def test_http_429_blocks_all_watch_lanes_until_next_session(self):
        def refuse(symbols, now, diagnostics):
            diagnostics["quote_error"] = "HTTP_429"
            return {}
        self.provider.side_effect = refuse
        asyncio.run(self.daily_check())
        self.move(at("10:18:00"))
        asyncio.run(self.daily_check(after_price_sync=True))
        self.move(at("10:20:00"))
        self.assertIsNotNone(self.retry())
        self.provider.assert_called_once()
        self.assertFalse(self.db.calls)
        self.telegram.assert_not_called()
        self.android.assert_not_called()
        self.move(at("10:20:00", "2027-01-03"))
        self.provider.side_effect = None
        self.provider.return_value = {}
        self.assertIsNotNone(self.retry())
        self.assertEqual(self.provider.call_count, 2)

    def test_only_pending_and_real_session_cutoff_startup_and_operator_pause(self):
        self.move(at("10:19:59"))
        self.assertIsNone(self.retry())
        self.move(at("11:23:51"))
        self.assertIsNone(self.retry(enabled=False))
        self.assertIsNone(self.retry(active_days=(6,)))
        with mock.patch.dict("os.environ", {"EGX_HOLIDAY_DATES":"2026-12-31"}):
            self.assertIsNone(self.retry())
        with mock.patch.dict("os.environ", {"MANUAL_MEDIUM_INTRADAY_ACTIVATION_ENABLED":"false"}):
            self.assertIsNone(self.retry())
        self.provider.assert_not_called()
        self.stock._init_supabase.assert_not_called()
        slot = self.retry()
        self.assertIsNotNone(slot)
        self.provider.assert_called_once()
        self.move(at("14:25:00"))
        self.assertEqual(self.retry(slot), slot)
        self.provider.assert_called_once()

    def test_stale_outside_range_and_terminal_never_dispatch(self):
        self.move(at("10:25:00"))
        self.provider.return_value = {
            **points({"EFIH":25.11}, at("09:59:55")),  # Before the actual session.
            **points({"MHOT":14.78, "QNBE":56.95}, at("10:09:30")),
        }
        slot = self.retry()
        self.assertFalse(self.db.scans or self.db.calls)
        self.assertEqual(self.db.rows[ATTEMPT_KEY + planid("MHOT")]["payload"]["status"],
                         "watch_ended_without_entry")
        self.move(at("10:30:00"))
        self.provider.return_value = points({"MHOT":16.11}, at("10:14:30"))
        self.retry(slot)
        self.assertNotIn("MHOT", self.provider.call_args.args[0])
        self.telegram.assert_not_called()
        self.android.assert_not_called()

    def test_writer_concurrency_does_not_duplicate_provider_or_entry(self):
        self.move(at("10:20:00"))
        with activation._ACTIVATION_LOCK:
            slot = self.retry()
            self.assertIsNotNone(slot)
            self.provider.assert_not_called()
            self.assertFalse(self.db.calls)
        self.move(at("10:25:00"))
        self.provider.return_value = points({"EFIH":25.11}, at("10:09:30"))
        self.retry(slot)
        self.assertEqual(len(self.db.calls), 1)
        self.telegram.assert_called_once()
        self.android.assert_called_once()

    def test_phase_driver_keeps_initial_after_sync_and_close_dry_run_guarded(self):
        driver = next(n for n in DAILY.body if isinstance(n, ast.Try))
        # The AST of the real orchestration must not move activation before prices.
        phases = [n for n in driver.body if isinstance(n, ast.If)]
        hooks = [n for n in phases if any(isinstance(x, ast.Call) and isinstance(x.func, ast.Name)
                                          and x.func.id == WATCH.name for x in ast.walk(n))]
        price = next(n for n in phases if ast.unparse(n.test) == "not skip_sync")
        before, after, close = hooks
        self.assertLess(before.lineno, price.lineno)
        self.assertGreater(after.lineno, price.end_lineno)
        self.assertIn("after_price_sync=True", ast.unparse(after))
        for n in (before, after, close):
            self.assertIn("not dry_run", ast.unparse(n.test))


if __name__ == "__main__":
    main()
