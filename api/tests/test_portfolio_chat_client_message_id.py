"""Regression: web sends client_message_id (snake_case); backend must accept it.

Before the fix ChatRequest only defined clientMessageId, so the id arrived as
None and every priced EGX sell / cash-deducted buy via chat was rejected with
"تعذر تأكيد هوية العملية". Also exercises every manage_portfolio operation
against an in-memory fake (no network, no production data).
"""
import base64
import json
import time
from unittest import mock

import pytest


def test_chat_request_accepts_snake_and_camel_case():
    from api.agentic_chat.router import ChatRequest

    snake = ChatRequest(message="بيع", client_message_id="m:123")
    assert snake.client_message_id == "m:123"
    camel = ChatRequest(message="بيع", clientMessageId="m:456")
    assert camel.clientMessageId == "m:456"


class _FakeQ:
    def __init__(self, store, tbl):
        self.store, self.tbl = store, tbl
        self._eqs, self._ins = [], []
        self._op, self._payload = "select", None

    def select(self, *_a, **_k):
        return self

    def eq(self, col, val):
        self._eqs.append((col, val))
        return self

    def in_(self, col, vals):
        self._ins.append((col, list(vals)))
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

    def _match(self, row):
        for col, val in self._eqs:
            if col in row and row[col] != val:
                return False
        for col, vals in self._ins:
            if col in row and row[col] not in vals:
                return False
        return True

    def execute(self):
        s = self.store
        if self.tbl == "profiles":
            if self._op == "update":
                s["cash"] = float(self._payload["cash_balance"])
                return type("R", (), {"data": [{"cash_balance": s["cash"]}]})()
            return type("R", (), {"data": [{"cash_balance": s["cash"]}]})()
        if self.tbl == "positions":
            if self._op == "update":
                pid = next((v for k, v in self._eqs if k == "id"), None)
                for row in s["positions"]:
                    if row["id"] == pid:
                        row.update(self._payload)
                        return type("R", (), {"data": [dict(row)]})()
                return type("R", (), {"data": []})()
            if self._op == "insert":
                row = dict(self._payload, id=f"pos-{len(s['positions']) + 1}")
                s["positions"].append(row)
                return type("R", (), {"data": [dict(row)]})()
            return type("R", (), {"data": [dict(r) for r in s["positions"] if self._match(r)]})()
        if self.tbl == "position_events":
            return type("R", (), {"data": [dict(e) for e in s["events"] if self._match(e)]})()
        return type("R", (), {"data": []})()


class _FakeSB:
    def __init__(self, store):
        self.store = store

    def from_(self, tbl):
        return _FakeQ(self.store, tbl)


def _jwt(user_id):
    def enc(obj):
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")

    return f"{enc({'alg': 'none'})}.{enc({'sub': user_id})}.sig"


def test_all_portfolio_operations(monkeypatch):
    from api.agentic_chat import tools_execution as te

    monkeypatch.setenv("SUPABASE_URL", "https://example.invalid")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-dummy")

    store = {
        "cash": 10000.0,
        "positions": [
            {"id": "p1", "user_id": "u1", "symbol": "ABUK", "name": "أبو قير",
             "quantity": 245.0, "entry_price": 60.0, "status": "open"},
        ],
        "events": [],
    }

    def fake_rpc(request, timeout=15):
        payload = json.loads(request.data.decode())
        sym, qty, price = payload["p_symbol"], payload["p_quantity"], payload["p_price"]
        prev_cash = store["cash"]
        row = next((r for r in store["positions"] if r["symbol"] == sym and r["status"] == "open"), None)
        if payload["p_action"] == "sell":
            assert row and row["quantity"] >= qty
            row["quantity"] -= qty
            store["cash"] += qty * price
        else:
            assert store["cash"] >= qty * price
            store["cash"] -= qty * price
            if row:
                row["quantity"] += qty
            else:
                store["positions"].append(
                    {"id": f"p{len(store['positions']) + 1}", "user_id": "u1", "symbol": sym,
                     "name": sym, "quantity": qty, "entry_price": price, "status": "open"})
        store["events"].append({"user_id": "u1", "payload": {
            "request_id": payload["p_request_id"],
            "previous_cash": prev_cash, "updated_cash": store["cash"]}})

        class _Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps({"ok": True, "duplicate": False}).encode()

        return _Resp()

    msg_id = f"chat:{int(time.time() * 1000) - 1000}"
    token = te.set_portfolio_transaction_context("u1", msg_id, _jwt("u1"))
    try:
        with mock.patch.object(te, "_get_sb", return_value=_FakeSB(store)), \
                mock.patch("urllib.request.urlopen", side_effect=fake_rpc):
            # view
            view = te._sync_manage_portfolio("u1", "view")
            assert view.get("status") in (None, "success") or view.get("positions") is not None
            assert store["positions"][0]["quantity"] == 245.0

            # add without cash deduction
            add = te._sync_manage_portfolio("u1", "add", symbol="COMI", quantity=10, price=100,
                                            portfolio_mutation_authorized=True)
            assert add["status"] == "success", add
            assert store["cash"] == 10000.0

            # buy deducted from cash (atomic path — the broken one)
            buy = te._sync_manage_portfolio(
                "u1", "buy", symbol="COMI", quantity=5, price=100, deduct_from_cash=True,
                portfolio_mutation_authorized=True)
            assert buy["status"] == "success", buy
            assert store["cash"] == pytest.approx(9500.0)

            # priced sell (atomic path — the client's failing case)
            sell = te._sync_manage_portfolio("u1", "sell", symbol="ABUK", quantity=70, price=70,
                                             portfolio_mutation_authorized=True)
            assert sell["status"] == "success", sell
            assert store["positions"][0]["quantity"] == 175.0
            assert store["cash"] == pytest.approx(9500.0 + 4900.0)

            # update
            upd = te._sync_manage_portfolio("u1", "update", symbol="COMI", quantity=20, price=90,
                                            portfolio_mutation_authorized=True)
            assert upd["status"] == "success", upd

            # cash operations
            assert te._sync_manage_portfolio("u1", "set_cash", cash_amount=20000,
                                             portfolio_mutation_authorized=True)["status"] == "success"
            assert store["cash"] == 20000.0
            assert te._sync_manage_portfolio("u1", "add_cash", cash_amount=500,
                                             portfolio_mutation_authorized=True)["status"] == "success"
            assert store["cash"] == 20500.0
            assert te._sync_manage_portfolio("u1", "deduct_cash", cash_amount=500,
                                             portfolio_mutation_authorized=True)["status"] == "success"
            assert store["cash"] == 20000.0

            # remove
            rem = te._sync_manage_portfolio("u1", "remove", symbol="COMI",
                                            portfolio_mutation_authorized=True)
            assert rem["status"] == "success", rem
            comi = next(r for r in store["positions"] if r["symbol"] == "COMI")
            assert comi["status"] == "closed_manual"
    finally:
        te.reset_portfolio_transaction_context(token)
