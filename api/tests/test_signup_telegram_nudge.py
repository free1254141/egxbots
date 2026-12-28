"""Offline unit tests for process_signup_telegram_nudge in api.marketing_lifecycle."""

from datetime import datetime, timezone
from html import unescape
import re
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import api.marketing_lifecycle as ml


class _FakeQuery:
    def __init__(self, table_name: str, db: dict):
        self._table = table_name
        self._db = db
        self._filters = []
        self._limit = None
        self._write = None

    def select(self, *args, **kwargs):
        return self

    def eq(self, col: str, val):
        self._filters.append(("eq", col, val))
        return self

    def is_(self, col: str, val):
        self._filters.append(("is", col, val))
        return self

    def gte(self, col: str, val):
        self._filters.append(("gte", col, val))
        return self

    def lte(self, col: str, val):
        self._filters.append(("lte", col, val))
        return self

    def order(self, *args, **kwargs):
        return self

    def in_(self, col, values):
        self._filters.append(("in", col, values))
        return self

    def insert(self, row):
        self._write = ("insert", row)
        return self

    def update(self, fields):
        self._write = ("update", fields)
        return self

    def limit(self, n: int):
        self._limit = n
        return self

    def execute(self):
        if self._write and self._write[0] == "insert":
            row = self._write[1].copy()
            row["sent_at"] = "2026-11-25T11:30:00+00:00"
            rows = self._db.setdefault(self._table, [])
            if any(existing["id"] == row["id"] for existing in rows):
                raise RuntimeError("duplicate key")
            rows.append(row)
            return SimpleNamespace(data=[row])
        rows = list(self._db.get(self._table, []))
        for kind, col, val in self._filters:
            if kind == "eq":
                rows = [r for r in rows if r.get(col) == val]
            elif kind == "is" and val == "null":
                rows = [r for r in rows if r.get(col) is None]
            elif kind == "gte":
                rows = [r for r in rows if (r.get(col) or "") >= val]
            elif kind == "lte":
                rows = [r for r in rows if (r.get(col) or "") <= val]
            elif kind == "in":
                rows = [r for r in rows if r.get(col) in val]
        if self._limit is not None:
            rows = rows[: self._limit]
        if self._write and self._write[0] == "update":
            for row in rows:
                row.update(self._write[1])
        return SimpleNamespace(data=rows)


class _FakeSupabase:
    def __init__(self, db: dict):
        self._db = db

    def table(self, name: str):
        return _FakeQuery(name, self._db)


def _base_db():
    return {
        "profiles": [
            {
                "id": "11111111-1111-1111-1111-111111111111",
                "display_name": "Ahmed",
                "username": "ahmed",
                "telegram_chat_id": None,
                "created_at": "2026-11-25T10:00:00+00:00",
            },
            {
                "id": "22222222-2222-2222-2222-222222222222",
                "display_name": "HasTrial",
                "username": "hastrial",
                "telegram_chat_id": None,
                "created_at": "2026-11-25T10:05:00+00:00",
            },
            {
                "id": "33333333-3333-3333-3333-333333333333",
                "display_name": "HasSub",
                "username": "hassub",
                "telegram_chat_id": None,
                "created_at": "2026-11-25T10:10:00+00:00",
            },
            {
                "id": "44444444-4444-4444-4444-444444444444",
                "display_name": "HasOrder",
                "username": "hasorder",
                "telegram_chat_id": None,
                "created_at": "2026-11-25T10:15:00+00:00",
            },
            {
                "id": "55555555-5555-5555-5555-555555555555",
                "display_name": "Founder",
                "username": "founder",
                "telegram_chat_id": None,
                "created_at": "2026-11-25T10:20:00+00:00",
            },
        ],
        "subscription_trials": [{"user_id": "22222222-2222-2222-2222-222222222222"}],
        "subscriptions": [{"id": "s1", "user_id": "33333333-3333-3333-3333-333333333333"}],
        "local_payment_orders": [
            {"id": "o1", "user_id": "44444444-4444-4444-4444-444444444444", "status": "approved"},
        ],
        "founders_offer_members": [{"user_id": "55555555-5555-5555-5555-555555555555"}],
    }


def test_signup_nudge_sends_only_to_eligible_unlinked_user_and_reserves_once():
    db = _base_db()
    sent_calls = []

    def fake_send(to_email, subject, html_body, out=None):
        row = db["marketing_message_log"][0]
        assert row["status"] == "pending"
        assert out["idempotency_key"] == f"trial/{row['id']}"
        out["provider_message_id"] = "prov-1"
        sent_calls.append((to_email, subject, html_body))
        return True

    with (
        patch.object(ml, "supabase", _FakeSupabase(db)),
        patch.object(ml, "RESEND_API_KEY", "test-only-resend-key"),
        patch.object(ml, "MARKETING_DAILY_EMAIL_CAP", 90),
        patch.object(ml, "get_daily_sent_count", return_value=0),
        patch.object(ml, "has_recent_message", return_value=False),
        patch.object(ml, "get_user_email", side_effect=lambda uid: f"{uid[:8]}@example.com"),
        patch.object(ml, "is_user_unsubscribed", return_value=False),
        patch.object(ml, "send_resend_email", side_effect=fake_send),
    ):
        fixed_now = datetime(2026, 11, 25, 11, 30, tzinfo=timezone.utc)
        with patch.object(ml, "datetime") as mock_dt:
            mock_dt.now.return_value = fixed_now
            count = ml.process_signup_telegram_nudge()
            assert ml.process_signup_telegram_nudge() == 0

    assert count == 1
    assert len(sent_calls) == 1
    to_email, _subj, html = sent_calls[0]
    assert to_email == "11111111@example.com"
    assert "/start " not in html
    assert "ربط تليجرام اختياري" in html
    assert len(db["marketing_message_log"]) == 1
    row = db["marketing_message_log"][0]
    assert row["status"] == "sent" and row["provider_message_id"] == "prov-1"
    cta = unescape(re.findall(r'href="([^"]+)"', html)[0])
    signed = parse_qs(urlsplit(cta).query)
    assert signed["c"] == ["signup_tg_trial_nudge"]
    assert signed["m"] == [row["id"]]
    assert signed["to"] == ["/pricing?plan=pro&months=1&from=signup_tg_trial_nudge"]


def test_signup_nudge_excludes_recent_nudge_reengagement_and_unsubscribed():
    db = {
        "profiles": [
            {"id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa", "display_name": "SentNudge", "telegram_chat_id": None, "created_at": "2026-11-25T10:00:00+00:00"},
            {"id": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb", "display_name": "Reengaged", "telegram_chat_id": None, "created_at": "2026-11-25T10:01:00+00:00"},
            {"id": "cccccccc-cccc-cccc-cccc-cccccccccccc", "display_name": "Unsubbed", "telegram_chat_id": None, "created_at": "2026-11-25T10:02:00+00:00"},
        ],
        "subscription_trials": [],
        "subscriptions": [],
        "local_payment_orders": [],
        "founders_offer_members": [],
    }
    sent_calls = []

    def fake_recent(uid, msg_type, _days):
        if uid == "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa" and msg_type == "signup_tg_trial_nudge":
            return True
        if uid == "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb" and msg_type == "trial_reengagement_fix_nov25":
            return True
        return False

    def fake_unsub(uid, _email, *, fail_closed):
        assert fail_closed
        return uid == "cccccccc-cccc-cccc-cccc-cccccccccccc"

    with (
        patch.object(ml, "supabase", _FakeSupabase(db)),
        patch.object(ml, "RESEND_API_KEY", "test-only-resend-key"),
        patch.object(ml, "MARKETING_DAILY_EMAIL_CAP", 90),
        patch.object(ml, "get_daily_sent_count", return_value=0),
        patch.object(ml, "has_recent_message", side_effect=fake_recent),
        patch.object(ml, "get_user_email", side_effect=lambda uid: f"{uid[:8]}@example.com"),
        patch.object(ml, "is_user_unsubscribed", side_effect=fake_unsub),
        patch.object(ml, "send_resend_email", side_effect=lambda *a, **kw: sent_calls.append(a) or True),
        patch.object(ml, "record_marketing_message"),
    ):
        fixed_now = datetime(2026, 11, 25, 11, 30, tzinfo=timezone.utc)
        with patch.object(ml, "datetime") as mock_dt:
            mock_dt.now.return_value = fixed_now
            count = ml.process_signup_telegram_nudge()

    assert count == 0
    assert sent_calls == []


def test_signup_nudge_respects_daily_cap():
    db = {
        "profiles": [
            {"id": "11111111-1111-1111-1111-111111111111", "display_name": "U1", "telegram_chat_id": None, "created_at": "2026-11-25T10:00:00+00:00"},
            {"id": "22222222-2222-2222-2222-222222222222", "display_name": "U2", "telegram_chat_id": None, "created_at": "2026-11-25T10:01:00+00:00"},
        ],
        "subscription_trials": [],
        "subscriptions": [],
        "local_payment_orders": [],
        "founders_offer_members": [],
    }
    sent_calls = []

    with (
        patch.object(ml, "supabase", _FakeSupabase(db)),
        patch.object(ml, "RESEND_API_KEY", "test-only-resend-key"),
        patch.object(ml, "MARKETING_DAILY_EMAIL_CAP", 10),
        patch.object(ml, "get_daily_sent_count", return_value=9),
        patch.object(ml, "has_recent_message", return_value=False),
        patch.object(ml, "get_user_email", side_effect=lambda uid: f"{uid[:8]}@example.com"),
        patch.object(ml, "is_user_unsubscribed", return_value=False),
        patch.object(ml, "send_resend_email", side_effect=lambda *a, **kw: sent_calls.append(a[0]) or True),
        patch.object(ml, "record_marketing_message"),
    ):
        fixed_now = datetime(2026, 11, 25, 11, 30, tzinfo=timezone.utc)
        with patch.object(ml, "datetime") as mock_dt:
            mock_dt.now.return_value = fixed_now
            count = ml.process_signup_telegram_nudge()

    assert count == 1
    assert sent_calls == ["11111111@example.com"]
