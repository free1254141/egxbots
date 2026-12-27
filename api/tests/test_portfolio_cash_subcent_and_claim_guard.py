"""Regression (live test 2026-12-22, second round):

1. Cash ops failed with "تغير رصيد الكاش أثناء الطلب" because the stored
   balance carried sub-cent fractions (23097.385 from a compound trade)
   while the optimistic-lock filter compared a cents-rounded value.
2. A tool-free draft claimed "تم تعديل متوسط AALR من 15.0 إلى 10.0 ...
   وحُفظ في محفظتك" without calling manage_portfolio; the output guard
   missed it because تعديل/المتوسط were not in its pattern. The next add
   then averaged from the real 15.0, producing 14.8095 instead of 10.0476.
"""
from unittest import mock

from api.agentic_chat.pipeline import _claims_completed_portfolio_write


def test_claim_guard_catches_average_edit_claims():
    assert _claims_completed_portfolio_write(
        "✅ تم تعديل متوسط AALR من 15.0 إلى 10.0 ج.م (الكمية 100.0 سهم) وحُفظ في محفظتك.")
    assert _claims_completed_portfolio_write("عدلت متوسط السهم وبقى 10")
    assert _claims_completed_portfolio_write("تم تحديث الكاش: 100 ← 200 ج.م")
    assert not _claims_completed_portfolio_write(
        "متوسط AALR الحالي 15.0 ج.م، ولو عايز تعدّله قولي الرقم الجديد.")
    assert not _claims_completed_portfolio_write(
        "تحليل EGXBots مبني على أحدث البيانات المتاحة — ليس نصيحة استثمارية.")


class _EqAwareQ:
    """PostgREST-like: update only matches rows satisfying every .eq()."""

    def __init__(self, store, tbl):
        self.store, self.tbl = store, tbl
        self._eqs, self._op, self._payload = [], "select", None

    def select(self, *_a, **_k):
        return self

    def eq(self, col, val):
        self._eqs.append((col, val))
        return self

    def in_(self, *_a, **_k):
        return self

    def gte(self, *_a, **_k):
        return self

    def order(self, *_a, **_k):
        return self

    def limit(self, _n):
        return self

    def update(self, p):
        self._op, self._payload = "update", dict(p)
        return self

    def insert(self, p):
        self._op, self._payload = "insert", dict(p)
        return self

    def execute(self):
        s = self.store
        R = lambda data: type("R", (), {"data": data})()
        if self.tbl == "profiles":
            if self._op == "update":
                for col, val in self._eqs:
                    if col == "cash_balance" and float(val) != s["cash"]:
                        return R([])
                s["cash"] = float(self._payload["cash_balance"])
            return R([{"cash_balance": s["cash"]}])
        if self.tbl == "positions":
            if self._op == "update":
                pid = next((v for k, v in self._eqs if k == "id"), None)
                for row in s["positions"]:
                    if row["id"] == pid:
                        row.update(self._payload)
                        return R([dict(row)])
                return R([])
            return R([dict(r) for r in s["positions"]
                      if all(r.get(k) == v for k, v in self._eqs if k in r)])
        return R([])


class _SB:
    def __init__(self, store):
        self.store = store

    def from_(self, tbl):
        return _EqAwareQ(self.store, tbl)

    table = from_


def _run(store, **kw):
    from api.agentic_chat import tools_execution as te
    with mock.patch.object(te, "_get_sb", return_value=_SB(store)), \
         mock.patch.object(te, "_fetch_compact_portfolio_summary",
                           return_value={"cash_balance": store["cash"]}):
        return te._sync_manage_portfolio("u1", portfolio_mutation_authorized=True, **kw)


def test_cash_ops_with_subcent_balance():
    store = {"cash": 23097.385, "positions": [
        {"id": "p1", "user_id": "u1", "symbol": "AALR", "name": "AALR",
         "quantity": 100.0, "entry_price": 10.0, "status": "open"}]}
    r = _run(store, operation="add_cash", cash_amount=1000.0)
    assert r["status"] == "success", r
    assert abs(store["cash"] - 24097.39) < 0.011
    r = _run(store, operation="deduct_cash", cash_amount=1000.0)
    assert r["status"] == "success", r
    assert abs(store["cash"] - 23097.39) < 0.011


def test_add_average_from_real_entry():
    # The arithmetic itself: 100 @ 10 + 5 @ 11 -> 105 @ 10.0476.
    store = {"cash": 23097.385, "positions": [
        {"id": "p1", "user_id": "u1", "symbol": "AALR", "name": "AALR",
         "quantity": 100.0, "entry_price": 10.0, "status": "open"}]}
    r = _run(store, operation="add", symbol="AALR", quantity=5.0, price=11.0)
    assert r["status"] == "success", r
    assert store["positions"][0]["quantity"] == 105.0
    assert store["positions"][0]["entry_price"] == 10.0476
