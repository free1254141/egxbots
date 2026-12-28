from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch


class _Query:
    def __init__(self, calls, table):
        self.calls = calls
        self.table = table

    def select(self, value):
        self.calls.append((self.table, "select", value))
        return self

    def eq(self, column, value):
        self.calls.append((self.table, "eq", column, value))
        return self

    def in_(self, column, values):
        self.calls.append((self.table, "in", column, tuple(values)))
        return self

    def gte(self, column, value):
        self.calls.append((self.table, "gte", column, value))
        return self

    def order(self, column, desc=False):
        self.calls.append((self.table, "order", column, desc))
        return self

    def limit(self, value):
        self.calls.append((self.table, "limit", value))
        return self

    def execute(self):
        return SimpleNamespace(data=[])


class _Supabase:
    def __init__(self):
        self.calls = []

    def table(self, table):
        return _Query(self.calls, table)


def test_reconcile_only_queries_bounded_easykash_orders():
    from api.jobs import easykash_reconcile

    db = _Supabase()
    easykash = SimpleNamespace(supabase=db)

    with patch.object(easykash_reconcile, "_client", return_value=(easykash, db)), patch.dict(
        "os.environ", {"EASYKASH_API_KEY": "test-key"}
    ):
        result = easykash_reconcile.run_easykash_reconcile(dry_run=True)

    assert result["status"] == "completed"
    assert ("local_payment_orders", "eq", "provider", "easykash") in db.calls
    assert any(call[:3] == ("local_payment_orders", "select", "id,user_id,plan_id,amount_egp,duration_days,status,provider,updated_at,customer_note,affiliate_id,affiliate_code,commission_amount_egp,commission_status") for call in db.calls)


def test_recovery_targets_only_query_easykash_orders():
    from jobs import send_failed_payment_recovery as recovery

    db = _Supabase()
    with patch.object(recovery, "_init_supabase"), patch.object(recovery, "supabase", db):
        assert recovery.get_failed_checkout_targets() == []

    assert ("local_payment_orders", "eq", "provider", "easykash") in db.calls


def test_recovery_does_not_skip_lapsed_founder_with_older_approved_order():
    from jobs import send_failed_payment_recovery as recovery

    class _QueryWithData:
        def __init__(self, log, tbl, state):
            self.log = log
            self.tbl = tbl
            self.state = state
            self._eq = {}
            self._gt = []
            self._in = {}

        def select(self, *_a): return self
        def eq(self, col, val): self._eq[col] = val; return self
        def in_(self, col, vals): self._in[col] = tuple(vals); return self
        def gte(self, *_a): return self
        def gt(self, col, val): self._gt.append((col, val)); self.log.append((self.tbl, "gt", col, val)); return self
        def order(self, *_a, **_kw): return self
        def limit(self, *_a): return self

        def execute(self):
            if self.tbl == "local_payment_orders":
                if self._eq.get("status") == "approved":
                    uid = self._eq.get("user_id")
                    after_ts = next((v for c, v in self._gt if c == "created_at"), "")
                    rows = [
                        r for r in self.state["approved"]
                        if r["user_id"] == uid and (not after_ts or r["created_at"] > after_ts)
                    ]
                    return SimpleNamespace(data=rows)
                return SimpleNamespace(data=self.state["failed"])
            if self.tbl == "profiles":
                return SimpleNamespace(data=[{"id": self._eq.get("user_id"), "display_name": "Founder", "telegram_chat_id": "111"}])
            return SimpleNamespace(data=[])

    class _StatefulSB:
        def __init__(self):
            self.log = []
            self.state = {
                "failed": [
                    {"id": "ord-old-ok", "user_id": "u-founder", "amount_egp": 50, "status": "failed", "created_at": "2026-12-05T10:00:00Z", "provider": "easykash"},
                    {"id": "ord-later-ok", "user_id": "u-resolved", "amount_egp": 150, "status": "failed", "created_at": "2026-12-04T10:00:00Z", "provider": "easykash"},
                ],
                "approved": [
                    # Prior month's renewal invoice BEFORE failed Dec-05 attempt -> must NOT suppress u-founder!
                    {"id": "app-prev", "user_id": "u-founder", "created_at": "2026-11-01T10:00:00Z"},
                    # Newer approved order AFTER failed Dec-04 attempt -> MUST suppress u-resolved!
                    {"id": "app-new", "user_id": "u-resolved", "created_at": "2026-12-04T12:00:00Z"},
                ],
            }
            self.auth = SimpleNamespace(
                admin=SimpleNamespace(
                    get_user_by_id=lambda uid: SimpleNamespace(user=SimpleNamespace(email=f"{uid}@example.com", user_metadata={}))
                )
            )

        def table(self, tbl):
            return _QueryWithData(self.log, tbl, self.state)

    db = _StatefulSB()
    with patch.object(recovery, "_init_supabase"), patch.object(recovery, "supabase", db):
        targets = recovery.get_failed_checkout_targets()

    target_ids = [t["user_id"] for t in targets]
    assert target_ids == ["u-founder"]
    assert ("local_payment_orders", "gt", "created_at", "2026-12-05T10:00:00Z") in db.log


def test_recovery_dispatch_unpacks_3_tuple_and_respects_abandoned_checkout_cooldown():
    from jobs import send_failed_payment_recovery as recovery

    # 1. Recent abandoned_checkout message suppresses failed_payment_recovery duplicate
    with (
        patch.object(recovery, "_init_supabase"),
        patch.object(recovery, "has_recent_message", side_effect=lambda uid, mtype, cooldown_days=7: mtype == "abandoned_checkout"),
    ):
        skipped = recovery.dispatch_failed_payment_recovery_for_user("u-dup")
    assert skipped == {"ok": True, "skipped": "abandoned_checkout_cooldown"}

    # 2. Dispatch passes 3-tuple (price, tier, lock_deadline) cleanly to both Telegram & Email
    class _DispSB:
        def __init__(self):
            self.auth = SimpleNamespace(
                admin=SimpleNamespace(
                    get_user_by_id=lambda uid: SimpleNamespace(user=SimpleNamespace(email="f50@example.com", user_metadata={}))
                )
            )
        def table(self, tbl):
            if tbl == "profiles":
                return SimpleNamespace(
                    select=lambda *_a: SimpleNamespace(
                        eq=lambda *_a: SimpleNamespace(
                            limit=lambda *_a: SimpleNamespace(
                                execute=lambda: SimpleNamespace(data=[{"id": "u-f50", "display_name": "مؤسس", "telegram_chat_id": "999"}])
                            )
                        )
                    )
                )
            return SimpleNamespace(
                select=lambda *_a: SimpleNamespace(
                    eq=lambda *_a: SimpleNamespace(
                        in_=lambda *_a: SimpleNamespace(
                            limit=lambda *_a: SimpleNamespace(execute=lambda: SimpleNamespace(data=[]))
                        )
                    )
                )
            )

    with (
        patch.object(recovery, "_init_supabase"),
        patch.object(recovery, "supabase", _DispSB()),
        patch.object(recovery, "has_recent_message", return_value=False),
        patch.object(recovery, "is_user_unsubscribed", return_value=False),
        patch.object(recovery, "_resolve_user_pro_offer", return_value=(50, 50, "2027-01-10")),
        patch.object(recovery, "send_failed_payment_telegram", return_value=True) as mock_tg,
        patch.object(recovery, "send_resend_email", return_value=True) as mock_em,
        patch.object(recovery, "record_marketing_message"),
    ):
        res = recovery.dispatch_failed_payment_recovery_for_user("u-f50")

    assert res["ok"] is True and res["telegram_sent"] is True and res["email_sent"] is True
    assert mock_tg.call_args.kwargs["founder_price"] == 50
    assert mock_tg.call_args.kwargs["window_end"] == "2027-01-10"
    assert "2027-01-10" in mock_em.call_args.args[2]


def test_founder_winback_does_not_filter_out_november_100_egp_cohort():
    from jobs import send_founder_price_lock_winback as winback

    calls = []

    class _WBQ:
        def __init__(self, tbl): self.tbl = tbl
        def select(self, *_a): return self
        def lt(self, col, val): calls.append((self.tbl, "lt", col, val)); return self
        def limit(self, *_a): return self
        def execute(self): return SimpleNamespace(data=[])

    fake_sb = SimpleNamespace(table=lambda tbl: _WBQ(tbl))
    with patch.object(winback, "_init_supabase"), patch.object(winback, "supabase", fake_sb):
        assert winback.get_targets() == []

    assert ("founders_offer_members", "lt", "joined_at", "2026-11-01T00:00:00Z") not in calls


def test_founders_grace_window_is_14_days_across_billing_and_winback():
    from datetime import datetime, timedelta, timezone
    from jobs import send_founder_price_lock_winback as winback
    import api.payment_common as pc

    assert pc.GRANDFATHER_GRACE_DAYS == 14
    assert winback.LAPSED_MIN_DAYS == 9
    assert winback.LAPSED_MAX_DAYS == 14

    now = datetime(2026, 12, 6, 0, 0, tzinfo=timezone.utc)
    base_end = now - timedelta(days=13)
    assert pc.founder_price_window_end(base_end) == base_end + timedelta(days=14)

    class _SubQ:
        def __init__(self, end_dt): self._end = end_dt
        def select(self, *_a): return self
        def eq(self, *_a): return self
        def order(self, *_a, **_k): return self
        def limit(self, *_a): return self
        def execute(self):
            return SimpleNamespace(data=[{"status": "canceled", "current_period_end": self._end.isoformat()}])

    with patch.object(pc, "datetime", wraps=datetime) as clock:
        clock.now.return_value = now
        with patch.object(pc, "_init_supabase"), patch.object(pc, "supabase", SimpleNamespace(table=lambda _n: _SubQ(now - timedelta(days=13)))):
            assert pc._has_active_or_grace_subscription("u-13d") is True

        with patch.object(pc, "_init_supabase"), patch.object(pc, "supabase", SimpleNamespace(table=lambda _n: _SubQ(now - timedelta(days=15)))):
            assert pc._has_active_or_grace_subscription("u-15d") is False


