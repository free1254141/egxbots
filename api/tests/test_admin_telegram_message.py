from uuid import UUID

from api.admin_telegram_message import SendUserMessageInput, send_admin_user_message

USER_ID = UUID("5c282ee7-0247-4639-b7a6-268153ff1bd4")


class _Result:
    def __init__(self, data):
        self.data = data


class _Query:
    def __init__(self, db, table):
        self.db = db
        self.table = table
        self.filters = {}
        self.op = "select"
        self.payload = None

    def select(self, *_a):
        return self

    def eq(self, key, value):
        self.filters[key] = value
        return self

    def limit(self, _n):
        return self

    def insert(self, payload):
        self.op = "insert"
        self.payload = payload
        return self

    def update(self, payload):
        self.op = "update"
        self.payload = payload
        return self

    def execute(self):
        if self.table == "profiles":
            return _Result([{"id": str(USER_ID), "telegram_chat_id": 12345}])
        if self.op == "insert":
            if self.payload["bot_id"] in self.db.states:
                raise Exception("duplicate key")
            self.db.states[self.payload["bot_id"]] = self.payload["state"]
            return _Result([self.payload])
        if self.op == "update":
            self.db.states[self.filters["bot_id"]] = self.payload["state"]
            return _Result([])
        bot_id = self.filters.get("bot_id")
        if bot_id in self.db.states:
            return _Result([{"bot_id": bot_id, "state": self.db.states[bot_id]}])
        return _Result([])


class _Db:
    def __init__(self):
        self.states = {}

    def table(self, name):
        return _Query(self, name)


def _payload():
    return SendUserMessageInput(
        user_id=USER_ID, text="مرحبًا", idempotency_key="hesham-nps-reply-2027-01-02"
    )


def test_sends_once_and_records():
    db = _Db()
    calls = []
    out = send_admin_user_message(db, _payload(), sender=lambda c, t: calls.append((c, t)) or 777)
    assert out["status"] == "sent"
    assert out["telegram_message_id"] == 777
    assert calls == [(12345, "مرحبًا")]
    assert list(db.states.values())[0]["status"] == "sent"


def test_repeat_never_resends():
    db = _Db()
    calls = []
    send_admin_user_message(db, _payload(), sender=lambda c, t: calls.append(1) or 777)
    out = send_admin_user_message(db, _payload(), sender=lambda c, t: calls.append(1) or 888)
    assert out["status"] == "already_recorded"
    assert out["telegram_message_id"] == 777
    assert len(calls) == 1
