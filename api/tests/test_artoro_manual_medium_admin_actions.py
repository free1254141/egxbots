"""Check the existing privileged push ingress remains narrow in offline fixtures."""
import importlib.util
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

SOURCE = Path(__file__).resolve().parents[1] / "health.py"
spec = importlib.util.spec_from_file_location("isolated_push_health", SOURCE)
health = importlib.util.module_from_spec(spec)
spec.loader.exec_module(health)


class Request:
    def __init__(self, body):
        self.body = body
    async def json(self):
        return self.body


class ManualPushOperatorActions(unittest.IsolatedAsyncioTestCase):
    async def test_admin_only_and_no_arbitrary_copy_or_audience(self):
        database = Mock(return_value=object())
        pending = Mock(return_value={"status": "mocked"})
        confirmed = Mock(return_value={"status": "mocked"})
        generic = Mock(side_effect=AssertionError("unexpected generic dispatch"))
        api = ModuleType("api")
        api.__path__ = []
        push = SimpleNamespace(_database=database, dispatch_event=generic,
                               notify_approved_medium_followup=pending,
                               notify_confirmed_manual_medium=confirmed)
        fake = Request({
            "action": "approved_medium_followup", "plan_id": "synthetic-id",
            "href": "https://outside.invalid", "audience": "all", "title": "untrusted copy",
        })
        with patch.dict(sys.modules, {"api": api, "api.artoro_native_push": push}), \
                patch.dict(health.os.environ, {"ADMIN_SECRET_KEY": "isolated-test-key"}):
            with self.assertRaises(health.HTTPException) as caught:
                await health.artoro_push_dispatch(fake, x_admin_key="invalid")
            self.assertEqual(caught.exception.status_code, 404)
            database.assert_not_called()
            pending.assert_not_called()
            self.assertEqual(await health.artoro_push_dispatch(fake, x_admin_key="isolated-test-key"), {"status": "mocked"})
            pending.assert_called_once_with(database.return_value, "synthetic-id")
            result = await health.artoro_push_dispatch(Request({
                "action": "confirmed_manual_medium", "recommendation_id": 172, "decision_id": "decision",
                "audience": "all", "user_id": "ignored",
            }), x_admin_key="isolated-test-key")
            self.assertEqual(result, {"status": "mocked"})
            confirmed.assert_called_once_with(database.return_value, 172, "decision")
        generic.assert_not_called()


if __name__ == "__main__":
    unittest.main()
