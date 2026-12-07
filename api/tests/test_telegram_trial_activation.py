"""Offline tests for Telegram 3-day Pro trial activation & Vision AI / Automation onboarding."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import api.perf_utils as perf_utils
import api.stock_ai as stock_ai
import api.telegram_pro_invites as tg_invites
import api.telegram_vip_chat as vip_chat


class _FakeQuery:
    def __init__(self, table_name, state):
        self.table_name = table_name
        self.state = state
        self._payload = None

    def select(self, *_args, **_kwargs):
        return self

    def eq(self, *_args, **_kwargs):
        return self

    def in_(self, *_args, **_kwargs):
        return self

    def gte(self, *_args, **_kwargs):
        return self

    def limit(self, *_args, **_kwargs):
        return self

    def maybe_single(self):
        return self

    def insert(self, payload):
        self._payload = payload
        return self

    def execute(self):
        if self._payload is not None:
            self.state["inserted"].append((self.table_name, self._payload))
            return SimpleNamespace(data=self._payload)
        if self.table_name == "profiles":
            return SimpleNamespace(data=[{"id": "u-trial-1", "telegram_chat_id": "999888"}])
        if self.table_name == "subscriptions":
            return SimpleNamespace(data=self.state.get("subscriptions", []))
        if self.table_name == "subscription_trials":
            return SimpleNamespace(data=self.state.get("trials", []))
        if self.table_name == "scheduled_chat_automations":
            return SimpleNamespace(data=self.state.get("existing_automations", []))
        return SimpleNamespace(data=[])


class _FakeDB:
    def __init__(self, state):
        self.state = state

    def table(self, name: str):
        return _FakeQuery(name, self.state)


def test_activate_starter_automations_pack_allows_active_trial():
    future_iso = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
    state = {
        "subscriptions": [],
        "trials": [{"expires_at": future_iso}],
        "existing_automations": [],
        "inserted": [],
    }
    fake_db = _FakeDB(state)

    with (
        patch.object(perf_utils, "get_primary_supabase", return_value=fake_db),
        patch.object(vip_chat, "_trigger_automations_sync"),
    ):
        res = vip_chat.activate_starter_automations_pack(999888)

    assert res["ok"] is True
    assert res["created"] == 3
    assert len(state["inserted"]) == 1
    tbl, rows = state["inserted"][0]
    assert tbl == "scheduled_chat_automations"
    assert len(rows) == 3


def test_activate_starter_automations_pack_blocks_expired_or_free_user():
    state = {
        "subscriptions": [],
        "trials": [],
        "existing_automations": [],
        "inserted": [],
    }
    fake_db = _FakeDB(state)

    with patch.object(perf_utils, "get_primary_supabase", return_value=fake_db):
        res = vip_chat.activate_starter_automations_pack(999888)

    assert res == {"ok": False, "reason": "chat_pro_required"}
    assert state["inserted"] == []


def test_send_pro_welcome_to_user_telegram_uses_trial_copy_and_vision_onboarding():
    class _SingleProfileDB:
        def table(self, name: str):
            assert name == "profiles"
            q = SimpleNamespace()
            q.select = lambda *_a, **_kw: q
            q.eq = lambda *_a, **_kw: q
            q.maybe_single = lambda: q
            q.execute = lambda: SimpleNamespace(
                data={"telegram_chat_id": "999888", "display_name": "أحمد", "username": "ahmed"}
            )
            return q

    captured = {}

    def _fake_post(_url, json=None, timeout=10):
        captured["payload"] = json
        return SimpleNamespace(status_code=200, json=lambda: {"ok": True})

    with (
        patch.object(stock_ai, "supabase", _SingleProfileDB()),
        patch.object(stock_ai, "_init_supabase", return_value=None),
        patch.object(tg_invites, "ensure_pro_invite", return_value={"invite_link": "https://t.me/+testvip"}),
        patch.object(tg_invites, "_telegram_bases", return_value=["https://api.telegram.org"]),
        patch.object(tg_invites.requests, "post", side_effect=_fake_post),
        patch.dict("os.environ", {"ARTORO_AI_BOT": "test-bot-token"}),
    ):
        ok = tg_invites.send_pro_welcome_to_user_telegram(
            user_id="u-trial-1",
            plan_name="تجربة Pro المجانية (3 أيام)",
            subscription_end="2026-12-10T00:00:00Z",
            include_vip_invite=True,
        )

    assert ok is True
    text = captured["payload"]["text"]
    assert "تم تأكيد دفع اشتراكك" not in text
    assert "Vision AI" in text or "سكرين شوت" in text
    assert "3 تقارير" in text
    buttons = captured["payload"]["reply_markup"]["inline_keyboard"]
    callbacks = [b.get("callback_data") for row in buttons for b in row if b.get("callback_data")]
    urls = [b.get("url") for row in buttons for b in row if b.get("url")]
    assert "vip_auto_pack" in callbacks
    assert any("https://egxbots.com/chat" in u for u in urls)
