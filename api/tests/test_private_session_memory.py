from uuid import uuid4

import api.native_telegram_vip_chat as native
from api.agentic_chat.session_memory import new_session_state


def test_private_history_state_is_owner_and_session_scoped_beyond_24_turns():
    owner, other_owner = str(uuid4()), str(uuid4())
    session, other_session = str(uuid4()), str(uuid4())
    history = []
    for index in range(35):
        history.extend([
            {"role": "user", "content": f"q{index}"},
            {"role": "assistant", "content": f"a{index}",
             "chat_state_v1": {"version": 1, "task": {"task": f"task-{index}"}},
             "chatStateSessionId": other_session if index == 34 else session,
             "chatStateOwnerId": owner},
        ])
    history.append({"role": "assistant", "content": "wrong owner",
                    "chat_state_v1": {"version": 1, "task": {"task": "wrong"}},
                    "chatStateSessionId": session, "chatStateOwnerId": other_owner})

    state = native._private_chat_state_from_history(history, session_id=session, owner_id=owner)
    assert state and state["task"]["task"] == "task-33"


def test_private_metadata_fallback_is_owner_session_and_source_filtered(monkeypatch):
    owner, session = str(uuid4()), str(uuid4())
    calls = []
    expected_state = {"version": 1, "task": {"task": "retained filter"}}

    def fake_request(endpoint, **_kwargs):
        calls.append(endpoint)
        return [{"metadata": {"chat_source": "telegram_private", "chat_state_v1": expected_state}}]

    monkeypatch.setattr(native, "_supabase_request", fake_request)
    assert native._load_private_chat_state_from_db(session_id=session, owner_id=owner)["task"]["task"] == "retained filter"
    assert len(calls) == 1
    assert f"session_id=eq.{session}" in calls[0]
    assert f"user_id=eq.{owner}" in calls[0]
    assert "metadata->>chat_source=eq.telegram_private" in calls[0]
    assert "metadata->chat_state_v1=not.is.null" in calls[0]


def test_private_state_persists_only_after_success_and_is_tagged():
    state = new_session_state()
    state["task"] = {"task": "keep the profitability condition"}
    session, owner = str(uuid4()), str(uuid4())

    assert native._private_session_state_fields(
        state, session_id=session, owner_id=owner, successful=False
    ) == {}
    fields = native._private_session_state_fields(
        state, session_id=session, owner_id=owner, successful=True
    )
    assert fields["chat_state_v1"]["task"]["task"] == "keep the profitability condition"
    assert fields["chatStateSessionId"] == session
    assert fields["chatStateOwnerId"] == owner


def test_failed_metadata_read_is_distinct_from_absent_state_and_blocks_overwrite(monkeypatch):
    owner, session = str(uuid4()), str(uuid4())
    monkeypatch.setattr(native, "_supabase_request", lambda *_a, **_k: None)
    assert native._load_private_chat_state_from_db(session_id=session, owner_id=owner) is native._PRIVATE_STATE_READ_FAILED
    assert native._private_session_state_fields(
        new_session_state(), session_id=session, owner_id=owner, successful=False
    ) == {}


def test_private_state_rejects_invalid_identity_scope():
    assert native._private_chat_state_from_history(
        [{"role": "assistant", "chat_state_v1": {"version": 1}}],
        session_id="bad", owner_id="bad",
    ) is None
