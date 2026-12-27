"""Offline synthetic persistence-to-notification link contract."""
from unittest.mock import patch

import pytest

from api import artoro_native_push as push
from api import scheduled_automations_worker as worker

OWNER = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"
SESSION = "33333333-3333-4333-8333-333333333333"
MESSAGE = "44444444-4444-4444-8444-444444444444"
NOW = "2026-12-23T05:30:00+00:00"
REPLY = "Saved exact private response"


def _save():
    return worker._log_automation_to_chat_history(
        SESSION, OWNER, "Morning brief", "query", REPLY, NOW,
    )


def test_history_returns_actual_inserted_row_id_only():
    def fake(path, **kwargs):
        payload = kwargs["payload"]
        if path == "ai_chat_messages" and payload["role"] == "assistant":
            assert kwargs["extra_headers"]["Prefer"] == "return=representation"
            return [{**payload, "id": MESSAGE}]
        return {}
    with patch.object(worker, "_supabase_request", side_effect=fake):
        assert _save() == MESSAGE


@pytest.mark.parametrize("bad", [None, [], [{"id": MESSAGE}], [{"id": MESSAGE}, {"id": MESSAGE}]])
def test_no_confirmed_assistant_insert_does_not_return_target(bad):
    def fake(path, **kwargs):
        if path == "ai_chat_messages" and kwargs["payload"]["role"] == "assistant":
            return bad
        return {}
    with patch.object(worker, "_supabase_request", side_effect=fake):
        assert _save() is None


def test_mismatched_owner_never_returns_saved_target():
    def fake(path, **kwargs):
        payload = kwargs["payload"]
        if path == "ai_chat_messages" and payload["role"] == "assistant":
            return [{**payload, "id": MESSAGE, "user_id": OTHER}]
        return {}
    with patch.object(worker, "_supabase_request", side_effect=fake):
        assert _save() is None


@pytest.mark.parametrize("message", [MESSAGE, "837"])
def test_push_uses_exact_authenticated_report_path_without_report_content(message):
    with patch.object(push, "_database", return_value=object()), \
         patch.object(push, "dispatch_event", return_value={"accepted": 1}) as dispatch:
        assert push.automation_finished(
            OWNER, f"automation:{SESSION}:2026-12-23", session_id=SESSION, message_id=message
        )
        assert dispatch.call_args.kwargs["user_id"] == OWNER
        assert dispatch.call_args.kwargs["href"] == f"/chat/automation/{SESSION}/{message}"
        assert REPLY not in dispatch.call_args.kwargs["body"]


@pytest.mark.parametrize("session,message", [
    ("//bad.example", MESSAGE),
    (SESSION, "../admin"),
    (SESSION, ""),
])
def test_invalid_locators_never_dispatch(session, message):
    with patch.object(push, "_database") as db, patch.object(push, "dispatch_event") as dispatch:
        assert not push.automation_finished(OWNER, "automation:test", session_id=session, message_id=message)
        db.assert_not_called()
        dispatch.assert_not_called()


@pytest.mark.parametrize("saved_message, telegram_sent", [(MESSAGE, False), (None, True), (None, False)])
def test_worker_only_sends_native_push_after_confirmed_history(saved_message, telegram_sent):
    fake_auto = {
        "id": SESSION, "user_id": OWNER, "name": "Morning brief",
        "prompt": "query", "scheduled_time": "09:00", "telegram_chat_id": "123456",
    }
    calls = []
    def log(*args, **kwargs):
        calls.append("saved")
        return saved_message
    def notify(*args, **kwargs):
        assert calls == ["saved"]
        assert kwargs == {"session_id": SESSION, "message_id": MESSAGE, "automation_name": "Morning brief"}
        calls.append("native")
        return True
    with patch.object(worker, "_is_user_pro", return_value=True), \
         patch.object(worker, "_resolve_user_telegram", return_value="123456"), \
         patch.object(worker, "automation_device", return_value=True), \
         patch.object(worker, "_consume_user_quota", return_value=True), \
         patch.object(worker, "_generate_ai_consultation", return_value=REPLY), \
         patch.object(worker, "send_telegram_direct", return_value=telegram_sent), \
         patch.object(worker, "_supabase_request", return_value=[{"id": SESSION, "user_id": OWNER, "is_active": True}]), \
         patch.object(worker, "_log_automation_to_chat_history", side_effect=log), \
         patch.object(worker, "automation_finished", side_effect=notify) as notification, \
         patch("api.agentic_chat.goals.evaluate_user_goals", return_value=[]), \
         patch("api.agentic_chat.tools_execution._get_sb", return_value=object()):
        result = worker.execute_single_automation(fake_auto)
        assert result["ok"] == bool(saved_message or telegram_sent)
        if saved_message:
            notification.assert_called_once()
            assert calls == ["saved", "native"]
        else:
            notification.assert_not_called()
            assert calls == ["saved"]
