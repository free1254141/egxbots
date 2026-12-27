import json

import httpx
import pytest
from types import SimpleNamespace
from unittest.mock import patch

from api.agentic_chat import pipeline
from api.agentic_chat.pipeline import _claims_completed_portfolio_write, _review_tool_free_draft
from api.agentic_chat.output_guard import _fix_quantity_price_table_subtotals
from api.agentic_chat import tools_execution


@pytest.mark.anyio
async def test_tool_batch_preserves_context_order_and_isolates_single_failure():
    from contextvars import ContextVar
    import anyio

    owner = ContextVar("test_owner")
    owner.set("private")
    ready = anyio.Event()
    calls = []

    async def first():
        await ready.wait()
        return await tools_execution._run_sync_tool(lambda *, flag: (owner.get(), flag), flag=7)

    async def last():
        ready.set()
        return "last"

    def failed():
        calls.append(1)
        raise RuntimeError("tool failure")

    with anyio.fail_after(5):
        results = await pipeline._gather_tool_results(
            first(), tools_execution._run_sync_tool(failed), last()
        )
    assert results[0] == ("private", 7)
    assert isinstance(results[1], RuntimeError)
    assert results[2] == "last"
    assert calls == [1]


@pytest.mark.anyio
async def test_model_review_requests_levels_for_tool_free_placeholder():
    calls = []

    class Client:
        async def post(self, url, **kwargs):
            calls.append(kwargs["json"])
            return httpx.Response(200, json={
                "choices": [{"message": {"content": json.dumps({
                    "requires_tools": True,
                    "tool_names": ["get_stock_levels", "made_up_tool"],
                    "reason": "The requested supports require market data",
                })}}],
                "usage": {"prompt_tokens": 20, "completion_tokens": 10},
            })

    result = await _review_tool_free_draft(
        Client(), {}, "كم الدعم الأول والثاني لـ HDBK؟",
        "قل لي لو تحب أجيب الأرقام", ["get_stock_levels", "get_stock"],
        [{"role": "user", "content": "حلل HDBK"}],
    )
    assert result["requires_tools"] is True
    assert result["tool_names"] == ["get_stock_levels"]
    assert "HDBK" in calls[0]["messages"][0]["content"]


@pytest.mark.anyio
async def test_model_review_failure_is_bounded():
    class Client:
        async def post(self, *_args, **_kwargs):
            raise httpx.TimeoutException("timeout")

    result = await _review_tool_free_draft(Client(), {}, "اشرح RSI", "مؤشر زخم", ["get_stock"])
    assert result["requires_tools"] is False
    assert result["reason"] == "review_unavailable"


def test_portfolio_receipt_claim_is_detected_from_output():
    assert _claims_completed_portfolio_write("تم تسجيل بيع 100 سهم طاقة عربية")
    assert not _claims_completed_portfolio_write("ممكن أشرح لك طريقة بيع السهم")


def test_rotation_subtotal_is_recalculated_from_displayed_rows():
    reply = """### تخفيف التركّز (بيع كامل — 13,808.15 ج.م)
| السهم | الكمية | السعر | السبب |
|---|---|---|---|
| EFIC | 226 | 146.00 | تركّز |
| CERA | 9,523 | 0.929 | تركّز |
### التالي
"""
    fixed, changed = _fix_quantity_price_table_subtotals(reply)
    assert changed is True
    assert "41,842.87 ج.م" in fixed


def test_price_history_returns_peak_date_for_requested_range(monkeypatch):
    class Query:
        def select(self, *_): return self
        def eq(self, *_): return self
        def gte(self, *_): return self
        def lte(self, *_): return self
        def order(self, *_ , **__): return self
        def limit(self, *_): return self
        def execute(self): return SimpleNamespace(data=[
            {"symbol": "HDBK", "date": "2026-12-01", "high": 90, "low": 86, "close": 88},
            {"symbol": "HDBK", "date": "2026-12-09", "high": 98, "low": 91, "close": 97},
        ])
    class DB:
        def from_(self, table):
            assert table == "stock_prices"
            return Query()
    monkeypatch.setattr(tools_execution, "_get_sb", lambda: DB())
    result = tools_execution._sync_get_price_history({
        "symbols": ["HDBK"], "start_date": "2026-12-01", "end_date": "2026-12-15"})
    assert result["history"][0]["highest_price"] == 98
    assert result["history"][0]["highest_date"] == "2026-12-09"
    assert result["history"][0]["high_low_range_pct"] == 12.24
    assert result["history"][0]["max_close_drawdown_pct"] == 0
    assert "range_drop_from_peak_pct" not in result["history"][0]
    assert result["history"][0]["lowest_date"] == "2026-12-01"


def test_egx_dividend_entitlement_uses_previous_trading_session():
    rule = tools_execution._dividend_entitlement_rule_ar("2026-12-21", "2026-12-22", "EGX")
    assert "2026-12-20" in rule
    assert "2026-12-17" not in rule


def test_egx_dividend_entitlement_skips_exceptional_closed_session(monkeypatch):
    from api import egx_trading_calendar
    monkeypatch.setattr(
        egx_trading_calendar, "is_egx_session",
        lambda day: day.isoformat() == "2026-12-17",
    )
    rule = tools_execution._dividend_entitlement_rule_ar("2026-12-21", None, "EGX")
    assert "2026-12-17" in rule


def test_egx_market_quote_requires_completed_close_job(monkeypatch):
    class Query:
        def __init__(self, table, completed, payload):
            self.table, self.completed, self.payload = table, completed, payload
        def select(self, *_): return self
        def eq(self, *_): return self
        def gte(self, *_): return self
        def lt(self, *_): return self
        def order(self, *_ , **__): return self
        def limit(self, *_): return self
        @property
        def not_(self): return self
        def is_(self, *_): return self
        def execute(self):
            data = {
                "market_cache": [{"payload": self.payload}],
                "stock_prices": [{"close": 49005.8, "date": "2026-12-16"},
                                 {"close": 49371.5, "date": "2026-12-15"}],
                "daily_job_runs": ([{"status": "completed"}] if self.completed else []),
                "stock_technical_indicators": [],
            }
            return SimpleNamespace(data=data[self.table])
    class DB:
        def __init__(self, completed, payload=None):
            self.completed, self.payload = completed, payload or {}
        def from_(self, table): return Query(table, self.completed, self.payload)
    monkeypatch.setattr(tools_execution, "_get_latest_table_date", lambda *_: None)
    monkeypatch.setattr(tools_execution, "_get_sb", lambda: DB(False, {
        "date": "2026-12-15", "top_gainers": [{"symbol": "STALE"}],
        "breadth": {"advancing": 99},
    }))
    provisional = tools_execution._sync_get_market("EGX")
    assert provisional["index_close_verified"] is False
    assert "لقطة" in provisional["index_quote_label_ar"]
    assert provisional["top_gainers"] == []
    assert provisional["breadth"] is None
    monkeypatch.setattr(tools_execution, "_get_sb", lambda: DB(True))
    final = tools_execution._sync_get_market("EGX")
    assert final["index_close_verified"] is True
    assert final["egx30_close"] == 49005.8


def test_stop_all_automations_verifies_remaining_and_is_user_scoped(monkeypatch):
    from api import scheduled_automations_worker
    monkeypatch.setattr(scheduled_automations_worker, "sync_automations_cache", lambda: None)
    class Query:
        def __init__(self, db):
            self.db, self.filters, self.filters_in, self.action = db, {}, {}, None
        def update(self, data): self.action = data; return self
        def select(self, *_): return self
        def eq(self, key, value): self.filters[key] = value; return self
        def in_(self, key, values): self.filters_in[key] = set(values); return self
        def limit(self, *_): return self
        def execute(self):
            matched = [r for r in self.db.rows
                       if all(r.get(k) == v for k, v in self.filters.items())
                       and all(r.get(k) in values for k, values in self.filters_in.items())]
            if self.action is not None and not self.db.fail_update:
                for row in matched:
                    row.update(self.action)
            return SimpleNamespace(data=[dict(r) for r in matched])
    class DB:
        def __init__(self):
            self.fail_update = False
            self.rows = [
            {"id": "a", "user_id": "owner", "is_active": True},
            {"id": "b", "user_id": "owner", "is_active": True},
            {"id": "c", "user_id": "other", "is_active": True},
            ]
        def from_(self, table):
            assert table == "scheduled_chat_automations"
            return Query(self)
    db = DB()
    monkeypatch.setattr(tools_execution, "_get_sb", lambda: db)
    first = tools_execution._sync_manage_automations("owner", operation="disable_all")
    assert first["status"] == "success" and first["disabled_count"] == 2
    assert db.rows[-1]["is_active"] is True
    second = tools_execution._sync_manage_automations("owner", operation="disable_all")
    assert second["status"] == "success" and second["disabled_count"] == 0
    failing_db = DB()
    failing_db.fail_update = True
    monkeypatch.setattr(tools_execution, "_get_sb", lambda: failing_db)
    failed = tools_execution._sync_manage_automations("owner", operation="disable_all")
    assert failed["status"] == "error" and failed["remaining_active_count"] == 2


@pytest.mark.anyio
async def test_missing_levels_answer_forces_tool_before_publishing(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test_key")
    calls = []

    async def fake_post(self, _url, **kwargs):
        payload = kwargs["json"]
        calls.append(payload)
        if len(calls) == 1:
            message = {"role": "assistant", "content": "قول لي لو عايز أجيب أرقام الدعم."}
        elif len(calls) == 2:
            message = {"role": "assistant", "content": None, "tool_calls": [{
                "id": "levels_1", "type": "function",
                "function": {"name": "get_stock_levels", "arguments": '{"symbol":"HDBK"}'},
            }]}
        else:
            message = {"role": "assistant", "content": "الدعم الأول 45 والثاني 42 جنيه."}
        return httpx.Response(200, json={"choices": [{"message": message}]})

    async def fake_review(*_args, **_kwargs):
        return {"requires_tools": True, "tool_names": ["get_stock_levels"], "reason": "missing data"}

    async def fake_dispatch(*_args, **_kwargs):
        return {"status": "success", "levels": [{"symbol": "HDBK", "support_1": 45, "support_2": 42}]}

    with patch.object(httpx.AsyncClient, "post", new=fake_post), \
         patch.object(pipeline, "_review_tool_free_draft", new=fake_review), \
         patch.object(pipeline, "dispatch_tool", new=fake_dispatch), \
         patch.object(pipeline, "_init_supabase"), \
         patch.object(pipeline, "supabase", SimpleNamespace()):
        events = []
        async for chunk in pipeline.run_agentic_chat_stream(
            message="كم الدعم الأول والثاني لـ HDBK؟", history=[], images=[],
            session_id="completion_contract_test", user_id="11111111-1111-1111-1111-111111111111",
        ):
            if chunk.startswith("data: ") and "[DONE]" not in chunk:
                events.append(json.loads(chunk[6:]))

    assert calls[1]["tool_choice"] == "required"
    assert any(e.get("type") == "done" and "45" in e.get("reply", "") for e in events), events
    assert all("قول لي لو عايز" not in e.get("reply", "") for e in events)
