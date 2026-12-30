"""Offline tests of the HF operator commands; fake credentials and fake Hub only."""

import contextlib
import io
import os
import sys
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from scripts import deploy_hf, hf_deploy_window as window, sync_to_hf_space


def instant(value):
    return datetime.fromisoformat(value)


class DeployWindowTest(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"EGX_HOLIDAY_DATES": "", "SAUDI_HOLIDAY_DATES": ""})
        env.start()
        self.addCleanup(env.stop)

    def test_actual_cairo_incident_hour_is_blocked(self):
        now = instant("2026-12-30T12:14:19+00:00")
        with self.assertRaisesRegex(SystemExit, "EGX") as error:
            window.require_deploy_window(now=now)
        self.assertNotIn("Tadawul", str(error.exception))

    def test_riyadh_overlap_and_only_saudi_windows(self):
        self.assertEqual(len(window.protected_markets(instant("2026-12-30T08:00:00+00:00"))), 2)
        active = window.protected_markets(instant("2026-12-30T07:00:00+00:00"))
        self.assertEqual(len(active), 1)
        self.assertIn("Tadawul", active[0])

    def test_dst_and_closing_minute_are_protected(self):
        # Summer Cairo and Riyadh share UTC+3; Saudi closes later in this case.
        self.assertEqual(len(window.protected_markets(instant("2026-07-01T07:00:00+00:00"))), 2)
        self.assertEqual(len(window.protected_markets(instant("2026-12-30T12:50:59+00:00"))), 1)
        self.assertEqual(window.protected_markets(instant("2026-12-30T12:51:00+00:00")), ())
        for value, count in [("11:50:59", 2), ("11:51:00", 1), ("12:00:59", 1), ("12:01:00", 0)]:
            with self.subTest(value=value):
                self.assertEqual(len(window.protected_markets(instant(f"2026-07-01T{value}+00:00"))), count)

    def test_weekends_and_confirmed_configured_holidays(self):
        for day in ["2027-01-01", "2027-01-02"]:
            self.assertEqual(window.protected_markets(instant(f"{day}T09:00:00+00:00")), ())
        # Confirmed EGX day; Saudi remains protected even if Egypt is closed.
        active = window.protected_markets(instant("2026-10-08T09:00:00+00:00"))
        self.assertEqual(len(active), 1)
        self.assertIn("Tadawul", active[0])
        with patch.dict(os.environ, {"EGX_HOLIDAY_DATES": "2026-12-30", "SAUDI_HOLIDAY_DATES": "2026-12-30"}):
            self.assertEqual(window.protected_markets(instant("2026-12-30T09:00:00+00:00")), ())

    def test_bad_calendar_naive_clock_and_explicit_emergency(self):
        now = instant("2026-12-30T09:00:00+00:00")
        for env in ("EGX_HOLIDAY_DATES", "SAUDI_HOLIDAY_DATES"):
            with self.subTest(env=env), patch.dict(os.environ, {env: "not-a-date"}):
                with self.assertRaisesRegex(SystemExit, "Cannot verify"):
                    window.require_deploy_window("approved incident OPS-10", now=now)
        with self.assertRaisesRegex(SystemExit, "Cannot verify"):
            window.require_deploy_window(now=now.replace(tzinfo=None))
        with self.assertRaisesRegex(SystemExit, "restart"):
            window.require_deploy_window("   ", now=now)
        output = io.StringIO()
        with contextlib.redirect_stderr(output):
            window.require_deploy_window("approved incident OPS-10", now=now)
        self.assertIn("Explicit emergency", output.getvalue())


class WriterEntryPointTest(unittest.TestCase):
    def setUp(self):
        self.hf = SimpleNamespace(HfApi=Mock(), CommitOperationAdd=Mock(), CommitOperationDelete=Mock())
        self.dotenv = SimpleNamespace(load_dotenv=Mock())
        self.hf.HfApi.return_value.create_commit.return_value = SimpleNamespace(oid="fake", commit_url="test")
        modules = patch.dict(sys.modules, {"dotenv": self.dotenv, "huggingface_hub": self.hf})
        env = patch.dict(os.environ, {"HF_TOKEN": "fake", "EGX_HOLIDAY_DATES": "", "SAUDI_HOLIDAY_DATES": ""})
        for item in (modules, env):
            item.start()
            self.addCleanup(item.stop)

    def invoke(self, script, args=()):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            script.main(list(args))

    def test_both_commands_block_before_hub_initialization(self):
        incident = instant("2026-12-30T12:14:19+00:00")
        for script in (deploy_hf, sync_to_hf_space):
            with self.subTest(script=script.__name__), patch.object(window, "datetime") as clock:
                clock.now.return_value = incident
                with self.assertRaisesRegex(SystemExit, "EGX"):
                    self.invoke(script)
        self.hf.HfApi.assert_not_called()
        self.hf.CommitOperationAdd.assert_not_called()

    def test_both_commands_block_if_session_opens_during_preparation(self):
        before = instant("2026-12-30T06:59:59+00:00")
        opening = instant("2026-12-30T07:00:00+00:00")
        for script in (deploy_hf, sync_to_hf_space):
            with (
                self.subTest(script=script.__name__),
                patch.object(window, "datetime") as clock,
                patch.object(deploy_hf.subprocess, "check_output", return_value="M\tapi/__init__.py"),
                patch.object(sync_to_hf_space, "FILES_TO_SYNC", ["api/__init__.py"]),
            ):
                clock.now.side_effect = [before, opening]
                with self.assertRaisesRegex(SystemExit, "Tadawul"):
                    self.invoke(script)
        self.hf.HfApi.return_value.create_commit.assert_not_called()

    def test_delta_arguments_and_manifest_work_outside_hours_or_with_explicit_approval(self):
        for script, args in (
            (deploy_hf, ["base", "target", "msg"]),
            (sync_to_hf_space, ["--emergency-market-hours-reason", "approved incident OPS-10"]),
        ):
            checkout_diff = Mock(return_value="M\tapi/__init__.py")
            guard = Mock()
            with (
                self.subTest(script=script.__name__),
                patch.object(script, "require_deploy_window", guard),
                patch.object(deploy_hf.subprocess, "check_output", checkout_diff),
                patch.object(sync_to_hf_space, "FILES_TO_SYNC", ["api/__init__.py"]),
            ):
                self.invoke(script, args)
                reason = args[-1] if script is sync_to_hf_space else None
                self.assertEqual(guard.call_args_list, [call(reason, announce=False), call(reason)])
                if script is deploy_hf:
                    self.assertEqual(checkout_diff.call_args.args[0][-1], "base..target")
                    self.assertEqual(self.hf.HfApi.return_value.create_commit.call_args.kwargs["commit_message"], "msg")
        self.assertEqual(self.hf.HfApi.return_value.create_commit.call_count, 2)

    def test_both_commands_reject_blank_emergency_and_implicit_flag_before_hub(self):
        for script in (deploy_hf, sync_to_hf_space):
            for args in (["--emergency-market-hours-reason", " "], ["--emergency-market-hours-reason"]):
                with self.subTest(script=script.__name__, args=args), self.assertRaisesRegex(SystemExit, "2"):
                    self.invoke(script, args)
        self.hf.HfApi.assert_not_called()
