"""Offline unit tests for api.jobs.monthly_journey_admin_reminder."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import api.jobs.monthly_journey_admin_reminder as mod

CAIRO = timezone(timedelta(hours=2))


class _FakeQuery:
    def __init__(self, table_name: str, db: dict):
        self._table = table_name
        self._db = db
        self._filters = []
        self._limit = None
        self._insert_row = None

    def select(self, *args, **kwargs):
        return self

    def insert(self, row: dict):
        self._insert_row = dict(row)
        return self

    def eq(self, col: str, val):
        self._filters.append(("eq", col, val))
        return self

    def in_(self, col: str, vals):
        self._filters.append(("in", col, set(vals)))
        return self

    def gt(self, col: str, val):
        self._filters.append(("gt", col, val))
        return self

    def gte(self, col: str, val):
        self._filters.append(("gte", col, val))
        return self

    def lte(self, col: str, val):
        self._filters.append(("lte", col, val))
        return self

    def limit(self, n: int):
        self._limit = n
        return self

    def execute(self):
        if self._insert_row is not None:
            self._db.setdefault(self._table, []).append(self._insert_row)
            return SimpleNamespace(data=[self._insert_row], count=1)

        rows = list(self._db.get(self._table, []))
        for kind, col, val in self._filters:
            if kind == "eq":
                rows = [r for r in rows if r.get(col) == val]
            elif kind == "in":
                rows = [r for r in rows if r.get(col) in val]
            elif kind == "gt":
                rows = [r for r in rows if (r.get(col) or "") > val]
            elif kind == "gte":
                rows = [r for r in rows if (r.get(col) or "") >= val]
            elif kind == "lte":
                rows = [r for r in rows if (r.get(col) or "") <= val]

        total_count = len(rows)
        if self._limit is not None:
            rows = rows[: self._limit]
        return SimpleNamespace(data=rows, count=total_count)


class _FakeSupabase:
    def __init__(self, db: dict):
        self._db = db

    def table(self, name: str):
        return _FakeQuery(name, self._db)


def test_skips_mid_month_day():
    res = mod.run_monthly_journey_admin_reminder(
        now_cairo=datetime(2026, 12, 15, 17, 0, tzinfo=CAIRO)
    )
    assert res["status"] == "skipped"
    assert res["reason"] == "not_month_end"
    assert res["date"] == "2026-12-15"


def test_skips_month_end_before_close_hour():
    res = mod.run_monthly_journey_admin_reminder(
        now_cairo=datetime(2026, 12, 31, 11, 30, tzinfo=CAIRO)
    )
    assert res["status"] == "skipped"
    assert res["reason"] == "before_close_hour"
    assert res["hour"] == 11


def test_sends_reminder_on_month_ends_and_handles_leap_feb():
    for dt, expected_campaign in [
        (datetime(2026, 11, 30, 17, 5, tzinfo=CAIRO), "admin_monthly_journey_reminder_2026_11"),
        (datetime(2026, 12, 31, 17, 5, tzinfo=CAIRO), "admin_monthly_journey_reminder_2026_12"),
        (datetime(2027, 2, 28, 16, 0, tzinfo=CAIRO), "admin_monthly_journey_reminder_2027_02"),
        (datetime(2028, 2, 29, 16, 0, tzinfo=CAIRO), "admin_monthly_journey_reminder_2028_02"),
    ]:
        db = {
            "subscriptions": [
                {"user_id": "u1", "status": "active", "plan_id": "pro", "current_period_end": "2099-01-01T00:00:00+00:00"},
                {"user_id": "u2", "status": "expired", "plan_id": "trial", "current_period_end": dt.astimezone(timezone.utc).isoformat()},
            ],
            "marketing_message_log": [],
        }
        fake_sb = _FakeSupabase(db)
        sent_messages = []

        def _fake_send(chat_id: int, text: str, reply_markup=None) -> bool:
            sent_messages.append((chat_id, text))
            return True

        with patch.object(mod, "_get_supabase", return_value=fake_sb), \
             patch("api.support_chat.load_admin_chat_id", return_value=5149631436), \
             patch("api.support_chat.send_telegram_message", side_effect=_fake_send):
            res = mod.run_monthly_journey_admin_reminder(now_cairo=dt)

        assert res["status"] == "sent"
        assert res["campaign"] == expected_campaign
        assert res["active_pro_count"] == 1
        assert res["expired_trial_14d_count"] == 1
        assert len(sent_messages) == 1
        chat_id, body = sent_messages[0]
        assert chat_id == 5149631436
        assert "مراجعة" in body
        assert len(db["marketing_message_log"]) == 1
        logged = db["marketing_message_log"][0]
        assert logged["user_id"] is None
        assert logged["channel"] == "support_telegram"
        assert logged["message_type"] == expected_campaign

    # Non-leap Feb 28 vs leap Feb 28 check: 2028-02-28 is NOT month end
    leap_skip = mod.run_monthly_journey_admin_reminder(
        now_cairo=datetime(2028, 2, 28, 17, 0, tzinfo=CAIRO)
    )
    assert leap_skip["status"] == "skipped"
    assert leap_skip["reason"] == "not_month_end"


def test_idempotency_skips_when_already_logged():
    dt = datetime(2026, 12, 31, 17, 5, tzinfo=CAIRO)
    db = {
        "subscriptions": [],
        "marketing_message_log": [
            {
                "id": "existing-1",
                "user_id": None,
                "message_type": "admin_monthly_journey_reminder_2026_12",
                "channel": "support_telegram",
                "sent_at": "2026-12-31T15:05:00+00:00",
            }
        ],
    }
    fake_sb = _FakeSupabase(db)

    with patch.object(mod, "_get_supabase", return_value=fake_sb), \
         patch("api.support_chat.send_telegram_message") as mock_send:
        res = mod.run_monthly_journey_admin_reminder(now_cairo=dt)

    assert res["status"] == "skipped"
    assert res["reason"] == "already_sent"
    mock_send.assert_not_called()


def test_hf_sync_manifest_includes_monthly_reminder():
    manifest_text = Path("scripts/sync_to_hf_space.py").read_text(encoding="utf-8")
    assert '"api/jobs/monthly_journey_admin_reminder.py"' in manifest_text
