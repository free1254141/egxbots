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
            {"symbol": "HDBK", "date": "2026-12-01", "high": 90, "low": 86},
            {"symbol": "HDBK", "date": "2026-12-09", "high": 98, "low": 91},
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
