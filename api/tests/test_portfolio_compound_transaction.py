"""Regression: compound sell+buy must be one atomic ledger call.

The live failure was "بيع الاسكندريه واشترى ١٥ سهم فى moed": selling the
entire holding hit the RPC's invalid position_status label 'closed'
(the enum only has closed_manual), so the whole sell rolled back and the
buy never ran. These tests pin the compound path, last-close/held-quantity
defaults, clear no-partial-execution errors, and the migration fix.
"""
import base64
import io
import json
import time
import urllib.error
from pathlib import Path
from unittest import mock


class _FakeQ:
    def __init__(self, store, tbl):
        self.store, self.tbl = store, tbl
        self._eqs, self._ins = [], []

    def select(self, *_a, **_k):
        return self

    def eq(self, col, val):
        self._eqs.append((col, val))
        return self

    def in_(self, col, vals):
        self._ins.append((col, list(vals)))
        return self

    def order(self, *_a, **_k):
        return self

    def limit(self, _n):
        return self

    def _match(self, row):
        return all(row.get(c) == v for c, v in self._eqs) and all(
            row.get(c) in vals for c, vals in self._ins
        )

    def execute(self):
        rows = self.store.get(self.tbl, [])
        return type("R", (), {"data": [dict(r) for r in rows if self._match(r)]})()


class _FakeSB:
    def __init__(self, store):
        self.store = store

    def from_(self, tbl):
        return _FakeQ(self.store, tbl)


def _jwt(user_id):
    def enc(obj):
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")

    return f"{enc({'alg': 'none'})}.{enc({'sub': user_id})}.sig"


def _store():
    return {
        "positions": [
            {"id": "p1", "user_id": "u1", "symbol": "ALCN", "quantity": 100.0,
             "entry_price": 30.96, "status": "open"},
            {"id": "p2", "user_id": "u1", "symbol": "MOED", "quantity": 200.0,
             "entry_price": 0.404, "status": "open"},
        ],
        "profiles": [{"id": "u1", "cash_balance": 20120.0}],
        "stock_prices": [
            {"symbol": "ALCN", "exchange": "EGX", "date": "2026-12-21", "close": 29.24},
            {"symbol": "MOED", "exchange": "EGX", "date": "2026-12-21", "close": 0.441},
            {"symbol": "ALCN", "exchange": "EGX", "date": "2026-12-20", "close": 28.0},
        ],
    }


def _run_compound(monkeypatch, rpc):
    from api.agentic_chat import tools_execution as te

    monkeypatch.setenv("SUPABASE_URL", "https://example.invalid")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-dummy")
    msg_id = f"chat:{int(time.time() * 1000) - 1000}"
    token = te.set_portfolio_transaction_context("u1", msg_id, _jwt("u1"))
    try:
        with mock.patch.object(te, "_get_sb", return_value=_FakeSB(_store())), \
                mock.patch("urllib.request.urlopen", side_effect=rpc):
            return te._sync_manage_portfolio(
                "u1", "compound",
                legs=[
                    {"action": "sell", "symbol": "ALCN"},
                    {"action": "buy", "symbol": "MOED", "quantity": 15},
                ],
                portfolio_mutation_authorized=True,
            )
    finally:
        te.reset_portfolio_transaction_context(token)


def test_compound_sell_all_and_buy_uses_held_quantity_and_last_close(monkeypatch):
    captured = {}

    def fake_rpc(request, timeout=15):
        captured["url"] = request.full_url
        captured["payload"] = json.loads(request.data.decode())

        class _Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps({"ok": True, "legs": [{}, {}]}).encode()

        return _Resp()

    result = _run_compound(monkeypatch, fake_rpc)
    assert result["status"] == "success", result
    assert captured["url"].endswith("/rpc/record_portfolio_compound_transaction")
    legs = captured["payload"]["p_legs"]
    assert legs[0] == {
        "action": "sell", "symbol": "ALCN", "quantity": 100.0, "price": 29.24,
        "request_id": legs[0]["request_id"],
    }
    assert legs[1]["action"] == "buy"
    assert legs[1]["symbol"] == "MOED"
    assert legs[1]["quantity"] == 15.0
    assert legs[1]["price"] == 0.441
    assert "بيع 100 سهم ALCN بسعر 29.24" in result["confirmation_ar"]
    assert "شراء 15 سهم MOED بسعر 0.441" in result["confirmation_ar"]
    assert "آخر إغلاق مسجل" in result["confirmation_ar"]


def test_compound_failure_states_no_partial_execution(monkeypatch):
    def failing_rpc(request, timeout=15):
        raise urllib.error.HTTPError(
            request.full_url, 400, "Bad Request", {},
            io.BytesIO(json.dumps({"message": "insufficient_cash"}).encode()),
        )

    result = _run_compound(monkeypatch, failing_rpc)
    assert result["status"] == "error"
    assert "الكاش المسجل لا يكفي" in result["message"]
    assert "لم تُنفذ أي عملية من الطلب المركب" in result["message"]


def test_schema_and_prompt_offer_compound_without_regex_routing():
    from api.agentic_chat.prompts import AGENTIC_SYSTEM_PROMPT
    from api.agentic_chat.tools_schema import AGENTIC_TOOLS_SCHEMA

    schema = next(
        t["function"] for t in AGENTIC_TOOLS_SCHEMA
        if t["function"]["name"] == "manage_portfolio"
    )
    assert "compound" in schema["parameters"]["properties"]["operation"]["enum"]
    assert "legs" in schema["parameters"]["properties"]
    assert 'operation="compound"' in AGENTIC_SYSTEM_PROMPT


def test_migration_fixes_full_sell_status_and_adds_atomic_compound():
    migration = (
        Path(__file__).resolve().parents[2]
        / "supabase/migrations/20261222100000_compound_portfolio_transaction.sql"
    ).read_text()
    assert "status='closed_manual'" in migration
    assert "status='closed'" not in migration
    assert "record_portfolio_compound_transaction" in migration
    assert "jsonb_array_elements(p_legs)" in migration
