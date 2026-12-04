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
