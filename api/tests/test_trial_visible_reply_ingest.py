"""Isolated execution of the analytics handler with a fake DB/auth boundary."""
import ast
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock


ROUTE = Path(__file__).resolve().parents[1] / "routers" / "offload.py"


class TrialVisibleReplyIngestTests(unittest.TestCase):
    def setUp(self):
        nodes = ast.parse(ROUTE.read_text(encoding="utf-8"), filename=str(ROUTE)).body
        node = next(n for n in nodes if isinstance(n, ast.AsyncFunctionDef) and n.name == "api_analytics_events")
        node.decorator_list = []
        once_per_user = next(
            n for n in nodes if isinstance(n, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "_ONCE_PER_USER_EVENTS" for t in n.targets)
        )
        self.db = Mock()
        self.viewer = {"authenticated": True, "user_id": "fixture-owner"}
        self.env = {}
        ns = {
            "Request": object,
            "JSONResponse": lambda data, status_code: (status_code, data),
            "resolve_verified_viewer": lambda _: self.viewer,
            "_ALLOWED_EVENTS": {"feature_use", "page_view"},
            "_clean_metadata": lambda value: value if isinstance(value, dict) else {},
            "get_primary_supabase": lambda: self.db,
            "os": SimpleNamespace(getenv=self.env.get),
        }
        exec(compile(ast.Module(body=[once_per_user, node], type_ignores=[]), str(ROUTE), "exec"), ns)
        self.handler = ns[node.name]

    def run_event(self, **extra):
        body = {
            "event_name": "feature_use", "path": "/chat", "session_id": "discard-this",
            "metadata": {"feature": "trial_journey", "action": "first_reply_visible", "version": 1, "extra": "discard-this"},
            **extra,
        }
        async def json():
            return body
        # The fake JSON future completes immediately: no socket-backed event loop needed.
        task = self.handler(SimpleNamespace(json=json))
        try:
            task.send(None)
        except StopIteration as done:
            return done.value
        finally:
            task.close()
        self.fail("The isolated handler unexpectedly suspended")


    def test_off_by_default_never_touches_db(self):
        self.assertEqual(self.run_event(), (202, {"ok": False, "disabled": True}))
        self.db.table.assert_not_called()

    def test_enabled_event_canonicalizes_metadata_and_drops_session(self):
        self.env["TRIAL_VISIBLE_REPLY_TELEMETRY_ENABLED"] = "1"
        self.assertEqual(self.run_event(), {"ok": True})
        self.db.table.assert_called_once_with("user_activity_events")
        self.db.table.return_value.insert.assert_called_once_with({
            "user_id": "fixture-owner", "event_name": "feature_use", "path": "/chat", "session_id": None,
            "metadata": {"feature": "trial_journey", "action": "first_reply_visible", "version": 1},
        })

    def test_rejects_wrong_path_or_bool_version(self):
        self.env["TRIAL_VISIBLE_REPLY_TELEMETRY_ENABLED"] = "1"
        for overrides in (
            {"path": "/chat?private=1"},
            {"event_name": "page_view"},
            {"metadata": {"feature": "trial_journey", "action": "first_reply_visible", "version": True}},
        ):
            self.assertEqual(self.run_event(**overrides), (400, {"ok": False}))
        self.db.table.assert_not_called()

    def test_user_authentication_is_still_required(self):
        self.env["TRIAL_VISIBLE_REPLY_TELEMETRY_ENABLED"] = "1"
        self.viewer["authenticated"] = False
        self.assertEqual(self.run_event(), (401, {"ok": False}))
        self.db.table.assert_not_called()

    def test_existing_events_do_not_require_new_flag(self):
        self.assertEqual(self.run_event(metadata={"action": "try_chat", "feature": "trial_journey"}), {"ok": True})
        self.db.table.assert_called_once_with("user_activity_events")


if __name__ == "__main__":
    unittest.main()

