"""Regression (live test 2026-12-22): average edit + cash ops failed with
"'SyncFilterRequestBuilder' object has no attribute 'select'" because
postgrest-py update() returns a filter builder without .select(). The raw
English exception then got stripped by the web sanitizer, leaving only the
disclaimer. Also: atomic sell confirmation printed None quantities.
"""
from unittest import mock

from api.agentic_chat.pipeline import _portfolio_write_confirmation
from api.agentic_chat import prompts
import inspect


class _StrictQ:
    """Mimics postgrest-py: .select() exists only before update/insert."""

    def __init__(self, store, tbl):
        self.store, self.tbl = store, tbl
        self._eqs, self._op, self._payload = [], "select", None

    def select(self, *_a, **_k):
        if self._op in ("update", "insert"):
            raise AttributeError(
                "'SyncFilterRequestBuilder' object has no attribute 'select'")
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
            if self._op == "insert":
                row = dict(self._payload, id=f"pos-{len(s['positions']) + 1}")
                s["positions"].append(row)
                return R([dict(row)])
            return R([dict(r) for r in s["positions"]
                      if all(r.get(k) == v for k, v in self._eqs if k in r)])
        return R([])


class _StrictSB:
    def __init__(self, store):
        self.store = store

    def from_(self, tbl):
        return _StrictQ(self.store, tbl)

    table = from_


def _store():
    return {"cash": 20000.0, "positions": [
        {"id": "p1", "user_id": "u1", "symbol": "AALR", "name": "AALR",
         "quantity": 100.0, "entry_price": 10.0, "status": "open"}]}


def _run(store, **kw):
    from api.agentic_chat import tools_execution as te
    with mock.patch.object(te, "_get_sb", return_value=_StrictSB(store)), \
         mock.patch.object(te, "_fetch_compact_portfolio_summary",
                           return_value={"cash_balance": store["cash"]}):
        return te._sync_manage_portfolio("u1", portfolio_mutation_authorized=True, **kw)


def test_average_update_and_cash_ops_with_strict_builder():
    store = _store()
    r = _run(store, operation="update", symbol="AALR", price=12.0)
    assert r["status"] == "success", r
    assert store["positions"][0]["entry_price"] == 12.0
    assert "12" in _portfolio_write_confirmation([r])

    r = _run(store, operation="add_cash", cash_amount=1000.0)
    assert r["status"] == "success", r
    assert store["cash"] == 21000.0
    assert r["cash_after"] == 21000.0
    assert "21000" in _portfolio_write_confirmation([r])

    r = _run(store, operation="deduct_cash", cash_amount=1000.0)
    assert r["status"] == "success", r
    assert store["cash"] == 20000.0

    r = _run(store, operation="remove", symbol="AALR")
    assert r["status"] == "success", r


def test_sell_confirmation_never_prints_none():
    # Atomic-path payload shape before the fix (quantity only).
    payload = {"status": "success", "operation": "sell", "symbol": "AALR",
               "trade_summary": {"action": "sell", "symbol": "AALR",
                                 "quantity": 5.0, "execution_price": 12.0}}
    conf = _portfolio_write_confirmation([payload])
    assert "None" not in conf and "5" in conf


def test_prompt_direct_quantity_answer():
    text = inspect.getsource(prompts)
    assert "حقيقة مركز واحد محدد" in text
    assert "ولا تعيد لقطة المحفظة العامة" in text
