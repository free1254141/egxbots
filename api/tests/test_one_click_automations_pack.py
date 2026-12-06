"""Offline unit tests for 1-click 3-report starter automations pack (vip_auto_pack)."""

from types import SimpleNamespace
from unittest.mock import patch


class _FakeQuery:
    def __init__(self, table_name: str, db: dict):
        self._table = table_name
        self._db = db
        self._filters = []
        self._limit = None
        self._insert_rows = None

    def select(self, *args, **kwargs):
        return self

    def insert(self, payload):
        self._insert_rows = payload if isinstance(payload, list) else [payload]
        return self

    def eq(self, col: str, val):
        self._filters.append(("eq", col, val))
        return self

    def in_(self, col: str, vals):
        self._filters.append(("in", col, set(vals)))
        return self

    def limit(self, n: int):
        self._limit = n
        return self

    def execute(self):
        if self._insert_rows is not None:
            for r in self._insert_rows:
                row = dict(r)
                row.setdefault("id", f"auto-{len(self._db.setdefault(self._table, [])) + 1}")
                self._db[self._table].append(row)
            return SimpleNamespace(data=self._insert_rows)

        rows = list(self._db.get(self._table, []))
        for kind, col, val in self._filters:
            if kind == "eq":
                rows = [r for r in rows if r.get(col) == val]
            elif kind == "in":
                rows = [r for r in rows if r.get(col) in val]
        if self._limit is not None:
            rows = rows[: self._limit]
        return SimpleNamespace(data=rows)


class _FakeSupabase:
    def __init__(self, db: dict):
        self._db = db

    def table(self, name: str):
        return _FakeQuery(name, self._db)


def test_starter_pack_inserts_3_reports_and_is_idempotent():
    import api.telegram_vip_chat as tvc

    db = {
        "profiles": [{"id": "u-pro", "telegram_chat_id": "123456"}],
        "subscriptions": [{"user_id": "u-pro", "plan_id": "pro", "status": "active", "current_period_end": "2099-01-01T00:00:00Z"}],
        "scheduled_chat_automations": [],
    }
    fake_sb = _FakeSupabase(db)

    with patch("api.perf_utils.get_primary_supabase", return_value=fake_sb), \
         patch.object(tvc, "_trigger_automations_sync") as mock_sync:
        res1 = tvc.activate_starter_automations_pack(123456)
        assert res1 == {"ok": True, "created": 3, "already_configured": False, "total": 3}
        assert len(db["scheduled_chat_automations"]) == 3
        assert [r["scheduled_time"] for r in db["scheduled_chat_automations"]] == ["08:30", "09:00", "10:15"]
        assert all(r["days_of_week"] == "trading_days" for r in db["scheduled_chat_automations"])
        assert mock_sync.call_count == 1

        # Second call -> idempotent (0 new inserts)
        res2 = tvc.activate_starter_automations_pack(123456)
        assert res2 == {"ok": True, "created": 0, "already_configured": True, "total": 3}
        assert len(db["scheduled_chat_automations"]) == 3


def test_starter_pack_respects_5_automation_cap():
    import api.telegram_vip_chat as tvc

    db = {
        "profiles": [{"id": "u-chat", "telegram_chat_id": "222333"}],
        "subscriptions": [{"user_id": "u-chat", "plan_id": "chat_only", "status": "active", "current_period_end": "2099-01-01T00:00:00Z"}],
        "scheduled_chat_automations": [
            {"id": f"ex-{i}", "user_id": "u-chat", "scheduled_time": f"1{i}:00", "name": f"custom {i}"}
            for i in range(4)
        ],
    }
    fake_sb = _FakeSupabase(db)

    with patch("api.perf_utils.get_primary_supabase", return_value=fake_sb), \
         patch.object(tvc, "_trigger_automations_sync"):
        res = tvc.activate_starter_automations_pack(222333)

    assert res == {"ok": True, "created": 1, "already_configured": False, "total": 5}
    assert len(db["scheduled_chat_automations"]) == 5


def test_starter_pack_rejects_vip_only_and_free_users():
    import api.telegram_vip_chat as tvc

    for plan_rows in [
        [{"user_id": "u-vip", "plan_id": "vip_only", "status": "active", "current_period_end": "2099-01-01T00:00:00Z"}],
        [],
    ]:
        uid = plan_rows[0]["user_id"] if plan_rows else "u-free"
        db = {
            "profiles": [{"id": uid, "telegram_chat_id": "444555"}],
            "subscriptions": plan_rows,
            "scheduled_chat_automations": [],
        }
        fake_sb = _FakeSupabase(db)
        with patch("api.perf_utils.get_primary_supabase", return_value=fake_sb):
            res = tvc.activate_starter_automations_pack(444555)
        assert res == {"ok": False, "reason": "chat_pro_required"}
        assert len(db["scheduled_chat_automations"]) == 0


def test_callback_vip_auto_pack_replies_and_pro_welcome_includes_button():
    import api.telegram_vip_chat as tvc

    answers = []
    sent = []

    with patch.object(tvc, "activate_starter_automations_pack", return_value={"ok": True, "created": 3, "already_configured": False, "total": 3}), \
         patch.object(tvc, "answer_vip_callback", lambda _t, cid, txt="", show_alert=False: answers.append((cid, txt, show_alert)) or True), \
         patch.object(tvc, "send_vip_message", lambda **kw: sent.append(kw) or 101):
        handled = tvc.handle_vip_chat_update(
            {
                "callback_query": {
                    "id": "cb-auto-1",
                    "data": "vip_auto_pack",
                    "from": {"id": 987654, "first_name": "Kamal"},
                    "message": {"chat": {"id": 987654, "type": "private"}},
                }
            },
            "tok",
        )

    assert handled is True
    assert len(answers) == 1
    assert "3" in answers[0][1]
    assert len(sent) == 1
    assert "08:30" in sent[0]["text"]
    assert "10:15" in sent[0]["text"]
