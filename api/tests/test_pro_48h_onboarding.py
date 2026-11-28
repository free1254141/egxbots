"""Offline unit tests for 48-hour Pro/Chat onboarding reminder (`process_pro_48h_onboarding`)."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

import api.marketing_lifecycle as ml


class _FakeQuery:
    def __init__(self, table_name: str, db: dict):
        self._table = table_name
        self._db = db
        self._filters = []
        self._limit = None
        self._single = False

    def select(self, *args, **kwargs):
        return self

    def eq(self, col: str, val):
        self._filters.append(("eq", col, val))
        return self

    def or_(self, expr: str):
        self._filters.append(("or", "", expr))
        return self

    def in_(self, col: str, vals):
        self._filters.append(("in", col, set(vals)))
        return self

    def gte(self, col: str, val):
        self._filters.append(("gte", col, val))
        return self

    def lte(self, col: str, val):
        self._filters.append(("lte", col, val))
        return self

    def order(self, *args, **kwargs):
        return self

    def limit(self, n: int):
        self._limit = n
        return self

    def maybe_single(self):
        self._single = True
        return self

    def execute(self):
        rows = list(self._db.get(self._table, []))
        for kind, col, val in self._filters:
            if kind == "eq":
                rows = [r for r in rows if r.get(col) == val]
            elif kind == "or":
                clauses = [p.split(".eq.", 1) for p in val.split(",") if ".eq." in p]
                rows = [r for r in rows if any(str(r.get(c)) == v for c, v in clauses)]
            elif kind == "in":
                rows = [r for r in rows if r.get(col) in val]
            elif kind == "gte":
                rows = [r for r in rows if (r.get(col) or "") >= val]
            elif kind == "lte":
                rows = [r for r in rows if (r.get(col) or "") <= val]
        if self._limit is not None:
            rows = rows[: self._limit]
        if self._single:
            return SimpleNamespace(data=rows[0] if rows else None)
        return SimpleNamespace(data=rows)


class _FakeSupabase:
    def __init__(self, db: dict):
        self._db = db

    def table(self, name: str):
        return _FakeQuery(name, self._db)


def test_pro_48h_onboarding_sends_only_to_eligible_empty_portfolio_chat_pro_users():
    """
    Verify strict eligibility:
    - Active `pro` / `chat_only` user >= 48h old with 0 open positions & 0 automations -> SENT (email + Telegram)
    - `vip_only` user (no Vision AI / 15-stock portfolio / 5 automations) -> SKIPPED (capability isolation)
    - `pro` user < 48h old -> SKIPPED
    - `pro` user who already has an open position -> SKIPPED
    - `pro` user who already has an active scheduled automation -> SKIPPED
    - `pro` user who already got concierge or onboarding within 30d -> SKIPPED
    - Unsubscribed `pro` user -> SKIPPED (both email and Telegram)
    """
    db = {
        "subscriptions": [
            {"user_id": "u-eligible-pro", "plan_id": "pro", "status": "active", "created_at": "2026-11-25T10:00:00+00:00"},
            {"user_id": "u-eligible-chat", "plan_id": "chat_only", "status": "active", "created_at": "2026-11-26T08:00:00+00:00"},
            {"user_id": "u-vip-only", "plan_id": "vip_only", "status": "active", "created_at": "2026-11-25T10:00:00+00:00"},
            {"user_id": "u-too-new", "plan_id": "pro", "status": "active", "created_at": "2026-11-28T10:00:00+00:00"},
            {"user_id": "u-has-pos", "plan_id": "pro", "status": "active", "created_at": "2026-11-25T10:00:00+00:00"},
            {"user_id": "u-has-auto", "plan_id": "pro", "status": "active", "created_at": "2026-11-25T10:00:00+00:00"},
            {"user_id": "u-already-concierge", "plan_id": "pro", "status": "active", "created_at": "2026-11-25T10:00:00+00:00"},
            {"user_id": "u-unsub", "plan_id": "pro", "status": "active", "created_at": "2026-11-25T10:00:00+00:00"},
        ],
        "positions": [
            {"id": "p1", "user_id": "u-has-pos", "status": "open"},
        ],
        "scheduled_chat_automations": [
            {"id": "a1", "user_id": "u-has-auto", "is_active": True},
        ],
        "profiles": [
            {"id": "u-eligible-pro", "display_name": "Kareem", "telegram_chat_id": 1001},
            {"id": "u-eligible-chat", "display_name": "Mona", "telegram_chat_id": None},
            {"id": "u-unsub", "display_name": "OptOut", "telegram_chat_id": 1002},
        ],
        "telegram_vip_chat_state": [
            {"linked_user_id": "u-eligible-chat", "telegram_user_id": 2002},
        ],
    }

    sent_emails = []
    sent_tgs = []
    recorded = []

    def fake_send_email(to_email, subject, html_body, out=None):
        if out is not None:
            out["provider_message_id"] = f"resend-{to_email}"
        sent_emails.append((to_email, subject, html_body))
        return True

    def fake_send_tg(chat_id, html_text):
        sent_tgs.append((chat_id, html_text))
        return True

    def fake_record(uid, email, msg_type, metadata=None, message_id=None, provider_message_id=None, channel="email"):
        recorded.append((uid, email, msg_type, metadata, provider_message_id, channel))

    def fake_recent(uid, msg_type, cooldown_days=30):
        return uid == "u-already-concierge" and msg_type == "pro_portfolio_rotation_concierge"

    fixed_now = datetime(2026, 11, 28, 22, 0, tzinfo=timezone.utc)

    with (
        patch.object(ml, "supabase", _FakeSupabase(db)),
        patch.object(ml, "MARKETING_DAILY_EMAIL_CAP", 90),
        patch.object(ml, "get_daily_sent_count", return_value=0),
        patch.object(ml, "has_recent_message", side_effect=fake_recent),
        patch.object(ml, "get_user_email", side_effect=lambda uid: f"{uid}@example.com"),
        patch.object(ml, "is_user_unsubscribed", side_effect=lambda uid, _e: uid == "u-unsub"),
        patch.object(ml, "send_resend_email", side_effect=fake_send_email),
        patch.object(ml, "_send_telegram_onboarding_nudge", side_effect=fake_send_tg),
        patch.object(ml, "record_marketing_message", side_effect=fake_record),
        patch.object(ml, "datetime") as mock_dt,
    ):
        mock_dt.now.return_value = fixed_now
        count = ml.process_pro_48h_onboarding()

    assert count == 2
    assert [e[0] for e in sent_emails] == ["u-eligible-pro@example.com", "u-eligible-chat@example.com"]
    assert "Vision AI" in sent_emails[0][2]
    assert "FRA" in sent_emails[0][2]
    assert [t[0] for t in sent_tgs] == [1001, 2002]
    assert [r[0] for r in recorded] == ["u-eligible-pro", "u-eligible-chat"]
    assert all(r[2] == "pro_48h_onboarding" for r in recorded)


def test_pro_48h_onboarding_respects_daily_cap():
    db = {
        "subscriptions": [
            {"user_id": "u-cap-1", "plan_id": "pro", "status": "active", "created_at": "2026-11-25T10:00:00+00:00"},
        ],
        "positions": [],
        "scheduled_chat_automations": [],
        "profiles": [],
        "telegram_vip_chat_state": [],
    }
    fixed_now = datetime(2026, 11, 28, 22, 0, tzinfo=timezone.utc)
    with (
        patch.object(ml, "supabase", _FakeSupabase(db)),
        patch.object(ml, "MARKETING_DAILY_EMAIL_CAP", 90),
        patch.object(ml, "get_daily_sent_count", return_value=90),
        patch.object(ml, "has_recent_message", return_value=False),
        patch.object(ml, "get_user_email", return_value="cap1@example.com"),
        patch.object(ml, "is_user_unsubscribed", return_value=False),
        patch.object(ml, "datetime") as mock_dt,
    ):
        mock_dt.now.return_value = fixed_now
        assert ml.process_pro_48h_onboarding() == 0


def test_pro_48h_onboarding_escapes_html_and_isolates_telegram_channel_and_optout():
    """
    QA regression coverage:
    1. Special chars `<script>`, `<a href=...>`, `&` in `display_name` are HTML-escaped in BOTH
       email HTML and Telegram HTML (with zero double-escaping).
    2. Telegram-only subscriber (`email=None`) logs `channel="telegram"` and STILL sends even
       when Resend daily email cap is reached (does not burn email cap).
    3. Opted-out Telegram-only subscriber (`email=None`, `unsubscribed_all=True`) is skipped.
    """
    raw_evil_name = '<script>alert(1)</script> & <a href="evil">Ali</a>'
    db = {
        "subscriptions": [
            {"user_id": "u-xss", "plan_id": "pro", "status": "active", "created_at": "2026-11-26T10:00:00+00:00"},
            {"user_id": "u-tg-only", "plan_id": "pro", "status": "active", "created_at": "2026-11-26T09:00:00+00:00"},
            {"user_id": "u-tg-unsub", "plan_id": "pro", "status": "active", "created_at": "2026-11-26T08:00:00+00:00"},
        ],
        "positions": [],
        "scheduled_chat_automations": [],
        "profiles": [
            {"id": "u-xss", "display_name": raw_evil_name, "telegram_chat_id": 5001},
            {"id": "u-tg-only", "display_name": "Tarek & Co", "telegram_chat_id": 5002},
            {"id": "u-tg-unsub", "display_name": "OptOutTG", "telegram_chat_id": 5003},
        ],
        "telegram_vip_chat_state": [],
        "marketing_preferences": [
            {"user_id": "u-tg-unsub", "unsubscribed_all": True},
        ],
    }

    sent_emails = []
    sent_tgs = []
    recorded = []

    def fake_email(to_email, subject, html_body, out=None):
        sent_emails.append((to_email, html_body))
        return True

    def fake_tg(chat_id, html_text):
        sent_tgs.append((chat_id, html_text))
        return True

    def fake_record(uid, email, msg_type, metadata=None, message_id=None, provider_message_id=None, channel="email"):
        recorded.append((uid, email, msg_type, channel, metadata))

    fixed_now = datetime(2026, 11, 28, 22, 0, tzinfo=timezone.utc)
    # Cap allows only 1 Resend email (`89` already sent out of `90`):
    # - `u-xss` uses the last email slot + Telegram (both escaped!)
    # - `u-tg-only` has no email, still delivers via Telegram & logs `channel="telegram"`
    # - `u-tg-unsub` is opted out in `marketing_preferences` (no email) and MUST NOT receive Telegram
    with (
        patch.object(ml, "supabase", _FakeSupabase(db)),
        patch.object(ml, "MARKETING_DAILY_EMAIL_CAP", 90),
        patch.object(ml, "get_daily_sent_count", return_value=89),
        patch.object(ml, "has_recent_message", return_value=False),
        patch.object(ml, "get_user_email", side_effect=lambda uid: "xss@example.com" if uid == "u-xss" else None),
        patch.object(ml, "send_resend_email", side_effect=fake_email),
        patch.object(ml, "_send_telegram_onboarding_nudge", side_effect=fake_tg),
        patch.object(ml, "record_marketing_message", side_effect=fake_record),
        patch.object(ml, "datetime") as mock_dt,
    ):
        mock_dt.now.return_value = fixed_now
        count = ml.process_pro_48h_onboarding()

    assert count == 2
    assert len(sent_emails) == 1
    assert "<script>" not in sent_emails[0][1]
    assert '&lt;script&gt;alert(1)&lt;/script&gt; &amp; &lt;a href=&quot;evil&quot;&gt;Ali&lt;/a&gt;' in sent_emails[0][1]
    assert "&amp;lt;" not in sent_emails[0][1]  # zero double-escaping

    assert [t[0] for t in sent_tgs] == [5001, 5002]  # 5003 (opted out) excluded!
    assert "<script>" not in sent_tgs[0][1]
    assert "&lt;script&gt;" in sent_tgs[0][1]
    assert "Tarek &amp; Co" in sent_tgs[1][1]

    by_uid = {r[0]: r for r in recorded}
    assert by_uid["u-xss"][3] == "email"
    assert by_uid["u-tg-only"][3] == "telegram"
    assert "u-tg-unsub" not in by_uid

