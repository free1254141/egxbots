"""Offline contracts for the authenticated, idempotent portfolio ledger call."""

import base64
import io
import json
import urllib.error
from datetime import datetime, timezone

from api.agentic_chat import tools_execution as te


def _token(user_id: str) -> str:
    encoded = base64.urlsafe_b64encode(json.dumps({"sub": user_id}).encode()).decode().rstrip("=")
    return f"header.{encoded}.signature"


def _context(user_id: str = "u1") -> dict:
    past_ms = int(datetime(2026, 12, 17, 10, 0, tzinfo=timezone.utc).timestamp() * 1000)
    return {"user_id": user_id, "client_message_id": f"sess1:{past_ms}", "access_token": _token(user_id)}


class _Response:
    def __init__(self, payload):
        self.payload = payload
    def __enter__(self): return self
    def __exit__(self, *_): return None
    def read(self): return json.dumps(self.payload).encode()


def test_atomic_trade_reuses_stable_request_id_and_reports_duplicate(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-service-key")
    monkeypatch.setattr(te, "_fetch_compact_portfolio_summary", lambda *_: {"cash_balance": 900})
    requests = []
    outcomes = iter([{"ok": True}, {"ok": True, "duplicate": True}])

    def fake_open(request, timeout):
        assert timeout == 15
        assert request.get_header("Authorization") == f"Bearer {_token('u1')}"
        requests.append(json.loads(request.data))
        return _Response(next(outcomes))

    monkeypatch.setattr(te.urllib.request, "urlopen", fake_open)
    first = te._atomic_egx_portfolio_trade(None, "u1", "buy", "COMI", 2, 50,
                                           {"quantity": 3}, _context())
    retry = te._atomic_egx_portfolio_trade(None, "u1", "buy", "COMI", 2, 50,
                                           {"quantity": 5}, _context())
    assert first["status"] == "success" and first["atomic_ledger_recorded"] is True
    assert retry["duplicate"] is True and "لم أكررها" in retry["message"]
    assert requests[0]["p_request_id"] == requests[1]["p_request_id"]
    assert requests[0]["p_occurred_at"] == requests[1]["p_occurred_at"]


def test_atomic_trade_rejects_token_for_another_account(monkeypatch):
    monkeypatch.setattr(te.urllib.request, "urlopen", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("network")))
    context = _context()
    context["access_token"] = _token("other")
    result = te._atomic_egx_portfolio_trade(None, "u1", "sell", "COMI", 2, 50, None, context)
    assert result["status"] == "error"


def test_atomic_trade_timeout_does_not_claim_failure_or_success(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-service-key")
    monkeypatch.setattr(te.urllib.request, "urlopen", lambda *_a, **_kw: (_ for _ in ()).throw(TimeoutError()))
    result = te._atomic_egx_portfolio_trade(None, "u1", "buy", "COMI", 2, 50, None, _context())
    assert result["status"] == "uncertain"


def test_atomic_trade_maps_insufficient_cash_without_mutation_claim(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-service-key")

    def fake_open(*_args, **_kwargs):
        raise urllib.error.HTTPError(
            "https://example.supabase.co", 400, "Bad Request", {},
            io.BytesIO(b'{"message":"insufficient_cash"}'),
        )

    monkeypatch.setattr(te.urllib.request, "urlopen", fake_open)
    result = te._atomic_egx_portfolio_trade(None, "u1", "buy", "COMI", 2, 50, None, _context())
    assert result["status"] == "error"
    assert "الكاش" in result["message"]


def test_web_buy_and_sell_use_atomic_path_before_legacy_writes(monkeypatch):
    class Query:
        def select(self, *_): return self
        def eq(self, *_): return self
        def limit(self, *_): return self
        def execute(self):
            return type("R", (), {"data": [{"id": "p1", "symbol": "COMI", "quantity": 5,
                                             "entry_price": 40, "status": "open"}]})()
        def update(self, *_): raise AssertionError("legacy mutation")
    class DB:
        def from_(self, table):
            assert table == "positions"
            return Query()
    monkeypatch.setattr(te, "_get_sb", lambda: DB())
    calls = []
    def atomic(*args):
        calls.append(args[2:6])
        return {"status": "success", "atomic_ledger_recorded": True}
    monkeypatch.setattr(te, "_atomic_egx_portfolio_trade", atomic)
    token = te.set_portfolio_transaction_context("u1", _context()["client_message_id"], _token("u1"))
    try:
        buy = te._sync_manage_portfolio("u1", "buy", symbol="COMI", quantity=2, price=50, deduct_from_cash=True)
        sell = te._sync_manage_portfolio("u1", "sell", symbol="COMI", quantity=2, price=50)
    finally:
        te.reset_portfolio_transaction_context(token)
    assert buy["atomic_ledger_recorded"] and sell["atomic_ledger_recorded"]
    assert calls == [("buy", "COMI", 2.0, 50.0), ("sell", "COMI", 2.0, 50.0)]
