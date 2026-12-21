"""completed means FCM accepted, never that the device displayed it."""
from api import artoro_native_push as push


class _Table:
    def __init__(self, sink):
        self.sink = sink

    def upsert(self, row, **_kwargs):
        self.sink.append(row)
        return self

    def execute(self):
        return type("R", (), {"data": []})()


class _Db:
    def __init__(self):
        self.rows = []

    def table(self, _name):
        return _Table(self.rows)


def test_event_log_marks_fcm_accepted_only_and_keeps_message_id():
    db = _Db()
    outcomes = [{"device_id": "d1", "status": "accepted", "attempts": 1,
                 "message_id": "projects/saas-stocks/messages/123"}]
    push._log_event(db, "evt:1", "signal", "signal",
                    {"title": "t", "body": "b", "href": "/"},
                    "pro", "test", outcomes,
                    "2026-12-21T15:14:28+00:00", "2026-12-21T15:14:29+00:00",
                    sent=1, failed=0, devices=1)
    payload = db.rows[0]["payload"]
    assert payload["status"] == "completed"
    assert payload["delivery_state"] == "fcm_accepted_only"
    assert payload["results"][0]["message_id"].endswith("/123")
