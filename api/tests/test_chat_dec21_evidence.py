"""December 21 regressions: synthetic prices, mocked provider, no external services."""
import asyncio
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from api.agentic_chat import intraday_volume, pipeline, tools_execution
from api.agentic_chat.market_events import build_market_events_context
from api.agentic_chat.output_guard import _fix_fair_value_direction_inversion


def test_late_night_egx_closed(monkeypatch):
    original = intraday_volume.get_exchange_session_state
    monkeypatch.setattr(intraday_volume, "get_exchange_session_state",
                        lambda market: original(market, datetime(2026, 12, 20, 22, 28, tzinfo=timezone.utc)))
    assert "CLOSED" in pipeline._exchange_clock_message("EGX")["content"]
    assert pipeline._guard_closed_egx_claim("السوق مفتوح الآن.", "EGX", False) == "جلسة البورصة المصرية مغلقة حاليًا."
    assert pipeline._guard_closed_egx_claim("الصفقة مفتوحة الآن.", "EGX", False) == "الصفقة مفتوحة الآن."
    assert pipeline._guard_closed_egx_claim("السوق مفتوح الآن.", "TADAWUL", False) == "السوق مفتوح الآن."
    assert pipeline._guard_closed_egx_claim("السوق مفتوح الآن.", "EGX", True) == "السوق مفتوح الآن."


def test_old_index_is_not_present_in_dec20_scheduled_context():
    ctx = build_market_events_context(datetime(2026, 12, 20, 18, 0, tzinfo=timezone.utc), market="EGX")
    assert "50,725.2" not in ctx and "51,325.3" not in ctx


def _bars(values):
    return {f"2026-12-{i:02d}": (high, low, None) for i, (high, low) in enumerate(values, 1)}


def test_ote_uses_verified_bullish_local_pivots_not_full_range():
    bars = _bars([(50, 14), (14, 10), (16, 12), (20, 16), (18, 15)])
    ote = tools_execution._daily_swing_ote(bars)
    assert ote["basis"] == "daily_local_pivots_one_bar_each_side"
    assert (ote["anchor_low_date"], ote["anchor_high_date"]) == ("2026-12-02", "2026-12-04")
    assert (ote["lower"], ote["mid_705"], ote["upper"]) == (12.1, 12.95, 13.8)


def test_ote_uses_bearish_order_and_rejects_absent_or_ambiguous_anchors():
    bars = _bars([(18, 15), (20, 16), (16, 12), (14, 10), (15, 12)])
    ote = tools_execution._daily_swing_ote(bars)
    assert ote["direction"] == "bearish"
    assert (ote["lower"], ote["mid_705"], ote["upper"]) == (16.2, 17.05, 17.9)
    assert tools_execution._daily_swing_ote(_bars([(12, 10), (18, 15)])) is None
    assert tools_execution._daily_swing_ote(_bars([(12, 10), (20, 2), (13, 8)])) is None


def test_fair_value_direction_uses_stock_section_and_leaves_other_comparisons():
    payload = [{"stocks": [
        {"symbol": "TEST", "close": 100, "fair_value": 84},
        {"symbol": "NEXT", "close": 100, "fair_value": 125},
    ]}]
    reply, warnings = _fix_fair_value_direction_inversion(
        "### TEST\nالقيمة العادلة 84 (-16%) أعلى من السعر.\n"
        "### NEXT\nالقيمة العادلة 125 أعلى من السعر.\n"
        "TEST وNEXT: القيمة العادلة أعلى من السعر.", payload,
    )
    assert warnings == ["fair_value_direction_fixed:TEST"]
    assert "84 (-16%) أقل من السعر" in reply
    assert "125 أعلى من السعر" in reply
    assert "TEST وNEXT: القيمة العادلة أعلى من السعر" in reply


def test_intraday_source_distinguishes_empty_missing_and_other_strategies(monkeypatch):
    class DB:
        def __init__(self):
            self.rows = []
            self.tables = []
        def from_(self, name):
            self.tables.append(name)
            return self
        def __getattr__(self, name):
            return lambda *_a, **_k: self
        def execute(self):
            return SimpleNamespace(data=self.rows)

    db = DB()
    monkeypatch.setattr(tools_execution, "_get_sb", lambda: db)
    monkeypatch.setattr(tools_execution, "_ALLOW_RECOMMENDATIONS_CTX", SimpleNamespace(get=lambda: True))
    fetch = lambda: tools_execution._sync_get_recommendations(strategy="intraday", market="EGX")
    assert fetch()["status"] == "unavailable"
    db.rows = [{"items": []}]
    assert fetch()["status"] == "success" and fetch()["open_count"] == 0
    db.rows[0]["items"] = [
        {"symbol": "COMI", "delivered": True, "status": "active", "entry_date": "2026-12-20"},
        {"symbol": "FWRY", "delivered": False, "status": "active"},
        {"symbol": "ABUK", "delivered": True, "status": "closed"},
    ]
    assert [r["symbol"] for r in fetch()["strategy_signals"]] == ["COMI"]
    assert set(db.tables) == {"bot_states"}


def _call(n, name, **kwargs):
    return {"id": f"call_{n}", "type": "function",
            "function": {"name": name, "arguments": json.dumps(kwargs)}}


def _reply(content="", calls=None):
    msg = {"content": content}
    if calls:
        msg["tool_calls"] = calls
    return {"choices": [{"finish_reason": "tool_calls" if calls else "stop", "message": msg}], "usage": {}}


def _stream(monkeypatch, message, replies, results, history=None):
    seen, tools, writes = [], [], []
    scripted = iter(replies)

    class Client:
        def __init__(self, **_kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *_args): return False
        async def post(self, _url, **kwargs):
            seen.append(kwargs["json"])
            data = next(scripted)
            code = data if isinstance(data, int) else 200
            request = pipeline.httpx.Request("POST", "https://example.invalid/chat")
            return SimpleNamespace(status_code=code, text="fixture", request=request, json=lambda: data)

    async def dispatch(name, args, *_p, **_kw):
        tools.append((name, args))
        return results(name, args)

    async def no_sleep(_sec):
        return None

    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-not-a-real-key")
    monkeypatch.setattr(pipeline, "_get_deepseek_key", lambda: "test-not-a-real-key")
    monkeypatch.setattr(pipeline, "dispatch_tool", dispatch)
    monkeypatch.setattr(pipeline.httpx, "AsyncClient", Client)
    monkeypatch.setattr(pipeline, "get_vip_analysis_cache", lambda *_a, **_kw: None)
    monkeypatch.setattr(pipeline, "set_vip_analysis_cache", lambda **kw: writes.append(kw))
    monkeypatch.setattr(pipeline.asyncio, "sleep", no_sleep)

    async def run():
        return [json.loads(line[6:]) async for line in pipeline.run_agentic_chat_stream(
            message=message, market="EGX", history=history, user_id=None
        ) if line.startswith("data: ") and "[DONE]" not in line]
    events = asyncio.run(run())
    assert [e for e in events if e["type"] == "done"], events
    assert not [e for e in events if e["type"] == "error"], events
    return events[-1], seen, tools, writes


@pytest.mark.parametrize("question,tool", [("حلل محفظتي", "get_stock"), ("هات دعوم أسهم المحفظة", "get_stock_levels")])
def test_portfolio_completion_follows_model_verdict(monkeypatch, question, tool):
    def results(name, args):
        if name == "manage_portfolio":
            return {"status": "success", "operation": "view", "positions": [{"symbol": "COMI"}]}
        assert name == tool and args.get("symbols") == ["COMI"]
        row = {"symbol": "COMI", "close": 100, "currency": "EGP", "support_1": 96, "resistance_1": 106}
        return {"status": "success", "stocks" if tool == "get_stock" else "levels": [row]}
    review = json.dumps({"requires_tools": True, "tool_names": [tool]})
    answer = "COMI: القوة النسبية تستحق متابعة، وقراءة المركز تحتاج مراجعة المخاطر."
    if tool == "get_stock_levels":
        answer = "مستويات COMI من البيانات المتاحة: الدعم 96 والمقاومة 106."
    done, seen, tools, _ = _stream(monkeypatch, question, [
        _reply(calls=[_call(1, "manage_portfolio", operation="view")]),
        _reply("المحفظة تحتوي مركزًا واحدًا فقط."),
        _reply(review),
        _reply(calls=[_call(2, tool, symbols=["COMI"])]),
        _reply(answer),
    ], results)
    assert [name for name, _ in tools] == ["manage_portfolio", tool]
    assert "COMI" in done["reply"]
    assert "فحص إتمام" not in done["reply"]


def test_intraday_followup_rejects_successful_but_wrong_scan(monkeypatch):
    history = [{"role": "user", "content": "كنت بسأل عن ABUK"},
               {"role": "assistant", "content": "وبعدين طلبت الإشارات اللحظية للمنصة كلها"}]
    def result(name, _args):
        if name == "get_technical_scan":
            return {"status": "success", "stocks": [{"symbol": "ABUK"}]}
        assert name == "get_recommendations"
        return {"status": "success", "strategy_filter": "intraday", "open_count": 0,
                "strategy_signals": [], "recommendations": []}
    done, seen, tools, _ = _stream(monkeypatch, "طاب هات السريعة المفتوحة دلوقتي", [
        _reply(calls=[_call(1, "get_technical_scan", is_contextual_followup=True)]),
        _reply("المسح الفني وضع ABUK في المتابعة."),
        _reply(json.dumps({"requires_tools": True, "tool_names": ["get_recommendations"]})),
        _reply(calls=[_call(2, "get_recommendations", strategy="intraday", status="open", is_contextual_followup=True)]),
        _reply("لا توجد إشارات لحظية منشورة ونشطة في البيانات المتاحة."),
    ], result, history=history)
    assert [name for name, _ in tools] == ["get_technical_scan", "get_recommendations"]
    assert tools[-1][1]["strategy"] == "intraday" and "symbols" not in tools[-1][1]
    review_prompt = next(r["messages"][0]["content"] for r in seen if r.get("response_format"))
    assert "ABUK" in review_prompt and "get_technical_scan" in review_prompt
    assert "لا توجد إشارات لحظية" in done["reply"] and "ABUK" not in done["reply"]


def test_multi_stock_outage_keeps_verified_results_and_names_missing(monkeypatch):
    def results(name, args):
        assert name == "get_stock"
        if args["symbols"] == ["FWRY"]:
            return {"status": "error", "message": "synthetic timeout"}
        sym = args["symbols"][0]
        return {"status": "success", "stocks": [{"symbol": sym, "close": 100, "currency": "EGP",
                                                 "price_session_date": "2026-12-20"}]}

    done, _, tools, writes = _stream(monkeypatch, "محتاج أشوف تحليل الثلاثة مع بعض النهارده", [
        _reply(calls=[_call(i, "get_stock", symbols=[sym]) for i, sym in enumerate(("COMI", "FWRY", "ABUK"), 1)]),
        503, 503,
    ], results)
    assert len(tools) == 3 and not writes
    assert {"COMI", "FWRY", "ABUK", "2026-12-20"} <= set(done["reply"].replace(":", " ").replace("(", " ").replace(")", " ").split())
    assert "graceful_fallback" in done["guard_warnings"] and "answer_outcome" not in done

def test_quote_provider_outage_uses_saved_label_instead_of_raising(monkeypatch):
    monkeypatch.setattr(tools_execution, "_EGX_QUOTE_CACHE", {})
    monkeypatch.setattr(tools_execution, "get_exchange_session_state", lambda market: {"is_live_session": True})
    def provider_unavailable(_symbols):
        raise OSError("synthetic provider outage")
    monkeypatch.setattr(tools_execution, "_fetch_egx_provider_quotes", provider_unavailable)
    assert tools_execution._egx_session_quotes(["COMI", "FWRY"]) == {}
    metadata = tools_execution._egx_quote_metadata(None, {"is_live_session": True})
    assert metadata["price_type"] == "saved_snapshot" and not metadata["live_quote_available"]
