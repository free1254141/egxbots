# -*- coding: utf-8 -*-
"""Offline tests for api.jobs.expired_subscription_admin_alert (no network)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

import api.jobs.expired_subscription_admin_alert as mod

CAIRO = ZoneInfo("Africa/Cairo")
NOW = datetime(2026, 12, 19, 12, 0, tzinfo=CAIRO)
ADMIN_CHAT = 5149631436


class _FakeQuery:
    def __init__(self, table_name: str, db: dict):
        self._table = table_name
        self._db = db
        self._filters = []
        self._limit = None
        self._order = None
        self._insert_row = None
        self._update_row = None

    def select(self, *args, **kwargs):
        return self

    def insert(self, row: dict):
        self._insert_row = dict(row)
        return self

    def update(self, row: dict):
        self._update_row = dict(row)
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

    def lte(self, col: str, val):
        self._filters.append(("lte", col, val))
        return self

    def order(self, col: str, desc: bool = False):
        self._order = (col, desc)
        return self

    def limit(self, n: int):
        self._limit = n
        return self

    def _matches(self, row: dict) -> bool:
        for kind, col, val in self._filters:
            cur = row.get(col)
            if kind == "eq" and cur != val:
                return False
            if kind == "in" and cur not in val:
                return False
            if kind == "gt" and str(cur or "") <= str(val):
                return False
            if kind == "lte" and str(cur or "") > str(val):
                return False
        return True

    def execute(self):
        rows = self._db.setdefault(self._table, [])
        if self._insert_row is not None:
            rows.append(self._insert_row)
            return SimpleNamespace(data=[self._insert_row], count=1)
        if self._update_row is not None:
            matched = []
            for row in rows:
                if self._matches(row):
                    row.update(self._update_row)
                    matched.append(dict(row))
            return SimpleNamespace(data=matched, count=len(matched))
        matched = [r for r in rows if self._matches(r)]
        if self._order:
            col, desc = self._order
            matched.sort(key=lambda r: str(r.get(col) or ""), reverse=bool(desc))
        if self._limit is not None:
            matched = matched[: self._limit]
        return SimpleNamespace(data=[dict(r) for r in matched], count=len(matched))


class _FakeSupabase:
    def __init__(self, db: dict):
        self._db = db

    def table(self, name: str):
        return _FakeQuery(name, self._db)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def _sub(uid: str, *, plan="pro", status="canceled", provider="easykash", end=None,
         start=None, order_id=None, sub_id=None):
    end = end or (NOW - timedelta(hours=2))
    start = start or (end - timedelta(days=30))
    return {
        "id": sub_id or f"sub-{uid}",
        "user_id": uid,
        "plan_id": plan,
        "status": status,
        "provider": provider,
        "current_period_start": _iso(start),
        "current_period_end": _iso(end),
        "last_payment_order_id": order_id,
    }


def _order(oid: str, uid: str, *, amount=50.0, created=None, provider="easykash", plan="pro"):
    return {
        "id": oid,
        "user_id": uid,
        "plan_id": plan,
        "amount_egp": amount,
        "status": "approved",
        "provider": provider,
        "created_at": _iso(created or (NOW - timedelta(days=32))),
        "updated_at": _iso(created or (NOW - timedelta(days=32))),
    }


def _base_db() -> dict:
    uid = "11111111-1111-1111-1111-111111111111"
    end = NOW - timedelta(hours=2)
    return {
        "subscriptions": [_sub(uid, end=end, order_id="o1")],
        "local_payment_orders": [_order("o1", uid, created=end - timedelta(days=30))],
        "profiles": [{"id": uid, "display_name": "عميل تجريبي", "username": "u1"}],
        "marketing_message_log": [],
    }


def _run_with_fakes(db: dict, now: datetime = NOW, *, send_side_effect=None, admin_chat_id=ADMIN_CHAT):
    fake_sb = _FakeSupabase(db)
    sent = []

    def default_send(chat_id, text, reply_markup=None):
        sent.append((chat_id, text))
        return True

    sender = send_side_effect if send_side_effect is not None else default_send
    with (
        patch.object(mod, "_get_supabase", return_value=fake_sb),
        patch("api.support_chat.load_admin_chat_id", return_value=admin_chat_id),
        patch("api.support_chat.send_telegram_message", side_effect=sender) as mock_send,
    ):
        res = mod.run_expired_subscription_admin_alert(now=now)
    return res, sent, mock_send


def test_sends_one_alert_per_new_expiry_and_is_idempotent():
    db = _base_db()
    res, sent, _ = _run_with_fakes(db)

    assert res["status"] == "completed"
    assert res["alerts_sent"] == 1 and res["failed"] == 0 and res["skipped"] == 0
    assert len(sent) == 1
    chat_id, body = sent[0]
    assert chat_id == ADMIN_CHAT
    assert "اشتراك عميل انتهى" in body and "محتاج تقرير رحلة" in body
    assert "عميل تجريبي" in body and "11111111…" in body
    assert "الباقة الشاملة Pro" in body and "50 ج.م" in body and "EasyKash" in body
    assert "بتوقيت القاهرة" in body
    assert "لا يتم إرسال أي رسالة للعميل تلقائياً" in body
    assert "@" not in body  # no customer email in admin alert

    logs = db["marketing_message_log"]
    assert len(logs) == 1
    log = logs[0]
    assert log["message_type"] == mod.ALERT_CAMPAIGN
    assert log["channel"] == "support_telegram"
    assert log["status"] == "sent"
    assert log["user_id"] is None
    assert log["metadata"]["attempts"] == 1
    assert log["metadata"]["customer_user_id"].startswith("11111111")
    assert log["metadata"]["plan_id"] == "pro"

    second, sent2, _ = _run_with_fakes(db)
    assert second["alerts_sent"] == 0 and second["failed"] == 0
    assert second["skipped"] == 1
    assert second["reasons"].get("already_notified") == 1
    assert len(sent2) == 0
    assert len(db["marketing_message_log"]) == 1


def test_guards_exclude_trial_unpaid_future_renewed_and_old():
    db = {
        "subscriptions": [
            _sub("ok-user", end=NOW - timedelta(hours=2), order_id="ok-order"),
            _sub("trial-user", provider="trial", end=NOW - timedelta(hours=1)),
            _sub("unpaid-user", end=NOW - timedelta(hours=1), order_id="missing-order"),
            _sub("future-user", end=NOW - timedelta(hours=2), order_id="future-order", sub_id="sub-future-old"),
            _sub("future-user", status="active", start=NOW - timedelta(days=1),
                 end=NOW + timedelta(days=29), order_id="future-order", sub_id="sub-future-new"),
            _sub("renewed-user", end=NOW - timedelta(hours=2), order_id="renewed-order"),
            _sub("old-user", end=NOW - timedelta(hours=50), order_id="old-order"),
        ],
        "local_payment_orders": [
            _order("ok-order", "ok-user", created=NOW - timedelta(days=32)),
            _order("future-order", "future-user", created=NOW - timedelta(days=32)),
            _order("renewed-order", "renewed-user", created=NOW - timedelta(days=32)),
            _order("renewed-after", "renewed-user", amount=150.0, created=NOW - timedelta(hours=1)),
            _order("old-order", "old-user", created=NOW - timedelta(days=70)),
        ],
        "profiles": [
            {"id": "ok-user", "display_name": "OK <User>", "username": None},
            {"id": "trial-user", "display_name": "Trial", "username": None},
        ],
        "marketing_message_log": [],
    }
    res, sent, _ = _run_with_fakes(db)
    assert res["alerts_sent"] == 1
    assert len(sent) == 1
    # HTML-escaped display name
    assert "OK &lt;User&gt;" in sent[0][1]
    reasons = res["reasons"]
    assert reasons["trial_row"] == 1
    assert reasons["unverified_payment"] == 1
    assert reasons["future_access"] == 1
    assert reasons["renewed_after_expiry"] == 1
    # old-user expired 50h ago is outside the default 48h lookback (not a candidate)
    assert res["candidates"] == 5
    assert all("old-user" not in str(row.get("metadata", {}).get("customer_user_id")) for row in db["marketing_message_log"])


def test_trials_are_always_excluded_even_with_env(monkeypatch):
    monkeypatch.setenv("EXPIRED_SUBSCRIPTION_ALERT_INCLUDE_TRIALS", "1")
    db = {
        "subscriptions": [_sub("trial-user", plan="pro", provider="trial", end=NOW - timedelta(hours=1))],
        "local_payment_orders": [],
        "profiles": [{"id": "trial-user", "display_name": None, "username": "trialuser"}],
        "marketing_message_log": [],
    }
    res, sent, _ = _run_with_fakes(db)
    assert res["alerts_sent"] == 0 and sent == []
    assert res["reasons"].get("trial_row") == 1
    assert db["marketing_message_log"] == []


def test_failed_send_retries_three_times_then_stops():
    db = _base_db()
    calls = {"n": 0}

    def fail_send(chat_id, text, reply_markup=None):
        calls["n"] += 1
        return False

    for i in range(1, 4):
        res, sent, _ = _run_with_fakes(db, send_side_effect=fail_send)
        assert res["alerts_sent"] == 0 and res["failed"] == 1
        assert calls["n"] == i
        log = db["marketing_message_log"][0]
        assert log["status"] == "failed"
        assert log["metadata"]["attempts"] == i

    # Fourth run: attempts exhausted -> skipped, no more sends.
    res4, sent4, _ = _run_with_fakes(db, send_side_effect=fail_send)
    assert res4["alerts_sent"] == 0 and res4["failed"] == 0
    assert res4["reasons"].get("retry_exhausted") == 1
    assert calls["n"] == 3
    assert len(db["marketing_message_log"]) == 1


def test_failed_send_can_succeed_on_retry():
    db = _base_db()
    outcomes = iter([False, True])

    def flaky_send(chat_id, text, reply_markup=None):
        return next(outcomes)

    first, _, _ = _run_with_fakes(db, send_side_effect=flaky_send)
    assert first["failed"] == 1 and db["marketing_message_log"][0]["status"] == "failed"
    second, _, _ = _run_with_fakes(db, send_side_effect=flaky_send)
    assert second["alerts_sent"] == 1 and second["failed"] == 0
    log = db["marketing_message_log"][0]
    assert log["status"] == "sent"
    assert log["metadata"]["attempts"] == 2


def test_missing_admin_chat_id_returns_failed_and_does_not_log():
    db = _base_db()
    res, sent, _ = _run_with_fakes(db, admin_chat_id=None)
    assert res["status"] == "failed"
    assert res["reason"] == "missing_admin_chat_id"
    assert sent == []
    assert db["marketing_message_log"] == []


def test_legacy_monthly_wrapper_delegates_and_no_month_end_logic():
    import api.jobs.monthly_journey_admin_reminder as legacy

    marker = {"status": "delegated", "alerts_sent": 0}
    with patch.object(legacy, "run_expired_subscription_admin_alert", return_value=marker) as inner:
        res = legacy.run_monthly_journey_admin_reminder(now=NOW)
    assert res is marker
    inner.assert_called_once_with(now=NOW)
    source = Path("api/jobs/monthly_journey_admin_reminder.py").read_text(encoding="utf-8")
    assert "_is_last_day_of_month" not in source
    assert "before_close_hour" not in source
    assert "run_expired_subscription_admin_alert" in source


def test_scheduler_daily_gate_runs_once_after_run_time_including_friday_saturday(monkeypatch):
    from api import daily_job_scheduler as sched

    friday = datetime(2026, 12, 18, 17, 59, tzinfo=CAIRO)   # Friday
    friday_due = datetime(2026, 12, 18, 18, 0, tzinfo=CAIRO)
    saturday = datetime(2026, 12, 19, 18, 5, tzinfo=CAIRO)  # Saturday
    assert friday.weekday() == 4 and saturday.weekday() == 5
    run_minutes = sched._minutes("18:00")
    assert sched._expired_subscription_alert_due(friday, None, run_minutes) is False
    assert sched._expired_subscription_alert_due(friday_due, None, run_minutes) is True
    assert sched._expired_subscription_alert_due(friday_due, "2026-12-18", run_minutes) is False
    assert sched._expired_subscription_alert_due(saturday, "2026-12-18", run_minutes) is True
    assert sched._expired_subscription_alert_due(saturday, "2026-12-19", run_minutes) is False
    monkeypatch.setenv("EXPIRED_SUBSCRIPTION_ALERT_RUN_TIME", "18:30")
    assert sched._expired_subscription_alert_run_minutes() == sched._minutes("18:30")
    monkeypatch.setenv("EXPIRED_SUBSCRIPTION_ALERT_RUN_TIME", "bad")
    assert sched._expired_subscription_alert_run_minutes() == sched._minutes("18:00")


def test_scheduler_and_manifest_wiring():
    scheduler_text = Path("api/daily_job_scheduler.py").read_text(encoding="utf-8")
    assert "run_expired_subscription_admin_alert" in scheduler_text
    assert "EXPIRED_SUBSCRIPTION_ALERT_RUN_TIME" in scheduler_text
    assert "_expired_subscription_alert_due" in scheduler_text
    assert "_last_expired_subscription_alert_date" in scheduler_text
    assert "EXPIRED_SUBSCRIPTION_ALERT_INTERVAL_SECONDS" not in scheduler_text
    assert "run_expired_user_journey" not in scheduler_text

    # The once-daily scheduler owns the alert; daily close no longer triggers a second pass.
    bot_run_text = Path("api/daily_bot_run.py").read_text(encoding="utf-8")
    assert "run_expired_subscription_admin_alert" not in bot_run_text

    manifest_text = Path("scripts/sync_to_hf_space.py").read_text(encoding="utf-8")
    assert '"api/jobs/expired_subscription_admin_alert.py"' in manifest_text
    assert '"api/jobs/monthly_journey_admin_reminder.py"' in manifest_text
    assert '"api/jobs/expired_user_journey.py"' not in manifest_text
