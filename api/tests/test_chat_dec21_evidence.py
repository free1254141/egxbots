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
    assert warnings == ["fair_value_direction_fixed:TEST", "fair_value_direction_fixed:TEST,NEXT"]
    assert "84 (-16%) أقل من السعر" in reply
    assert "125 أعلى من السعر" in reply
    assert "TEST: أقل من السعر، NEXT: أعلى من السعر" in reply

    evidence = [{"stocks": [
        {"symbol": "ETEL", "close": 50, "fair_value": 60},
        {"symbol": "ETRS", "close": 100, "fair_value": 84},
    ]}]
    grouped = "- **ETEL/ETRS:** القيمة العادلة أعلى من السعر الحالي."
    output, flags = _fix_fair_value_direction_inversion(grouped, evidence)
    assert "ETEL: أعلى من السعر، ETRS: أقل من السعر" in output and flags
    separate = "ETEL/ETRS: القيمة العادلة 60 و84؛ فرق السعر يحتاج شرحًا."
    assert _fix_fair_value_direction_inversion(separate, evidence) == (separate, [])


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


def _stream(monkeypatch, message, replies, results, history=None, telegram_user_id=None, expect_error=False, stream_kwargs=None, event_sink=None):
    seen, tools, writes = [], [], []
    scripted = iter(replies)

    class Client:
        def __init__(self, **_kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *_args): return False
        async def post(self, _url, **kwargs):
            request_payload = kwargs["json"]
            if request_payload.get("messages", [{}])[0].get("content", "").startswith("Resolve the ongoing task"):
                return SimpleNamespace(raise_for_status=lambda: None, json=lambda: _reply(json.dumps({"task": message})))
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
    monkeypatch.setattr(pipeline.anyio, "sleep", no_sleep)

    async def run():
        return [json.loads(line[6:]) async for line in pipeline.run_agentic_chat_stream(
            message=message, market="EGX", history=history,
            telegram_user_id=telegram_user_id, **(stream_kwargs or {}),
        ) if line.startswith("data: ") and "[DONE]" not in line]
    events = asyncio.run(run())
    if event_sink is not None:
        event_sink.extend(events)
    if expect_error:
        errors = [e for e in events if e["type"] == "error"]
        assert errors and not [e for e in events if e["type"] == "done"], events
        return errors[-1], seen, tools, writes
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


@pytest.mark.parametrize("news_tool", ["get_news", "get_disclosures"])
def test_news_followup_never_publishes_unproven_price_from_history(monkeypatch, news_tool):
    evidence_key = "news" if news_tool == "get_news" else "disclosures"
    history = [{"role": "assistant", "content": "IEEC: سعر السهم 10.48 جنيه."}]
    source_facts = "سعر الاكتتاب 0.50 جنيه ورأس المال 20 مليون جنيه."
    done, seen, used, writes = _stream(
        monkeypatch, "طب وزيادة راس مال IEEC؟",
        [_reply(calls=[_call(1, news_tool, symbol="IEEC")]),
         _reply(source_facts + " **سعر السهم الحالي:** 10.48 جنيه.")],
        lambda *_: {"status": "success", evidence_key: [{"symbol": "IEEC", "title": source_facts}]},
        history=history,
    )
    assert [name for name, _ in used] == [news_tool]
    assert "10.48" not in done["reply"] and source_facts in done["reply"]
    assert "news_only_unsupported_quote_removed" in done["guard_warnings"]
    assert not writes and "answer_outcome" not in done


def test_news_followup_preserves_quote_with_verified_price_evidence():
    from api.agentic_chat.output_guard import verify_and_guard_reply
    draft = "IEEC: آخر إغلاق 0.614 جنيه (2026-12-21)."
    result = verify_and_guard_reply(draft, [
        {"status": "success", "news": []},
        {"status": "success", "stocks": [
            {"symbol": "IEEC", "close": 0.614, "price_session_date": "2026-12-21"},
        ]},
    ])
    assert "0.614" in result["reply"]
    assert "news_only_unsupported_quote_removed" not in result["warnings"]


@pytest.mark.parametrize("key", [
    "vip_open_recommendations", "vip_open_recommendations_sharia", "vip_accumulation",
])
def test_egx_signal_snapshot_bypasses_shared_answer_reads_and_writes(monkeypatch, key):
    from api.agentic_chat import analysis_cache as cache
    storage_key = cache._versioned_analysis_storage_key(
        key, is_b2b=False, allow_recommendations=True, market="EGX",
    )
    old = {"reply": "Synthetic old recommendation. " * 20, "computed_at": cache.time.time()}
    ram = {storage_key: old.copy()}
    monkeypatch.setattr(cache, "_memory_cache", ram)
    monkeypatch.setattr(cache, "is_test_environment", lambda: False)
    assert cache.get_vip_analysis_cache(key) is None
    ram.clear()
    queries = []
    from api import stock_ai
    monkeypatch.setattr(stock_ai, "_init_supabase", lambda: queries.append("db_init"))
    assert cache.get_vip_analysis_cache(key) is None
    cache.set_vip_analysis_cache(key, "Synthetic new recommendation. " * 20)
    assert not ram and not queries
    assert not cache._bypass_stock_answer_cache(key, "TADAWUL")


def test_detailed_telegram_portfolio_with_one_position_is_not_a_snapshot(monkeypatch):
    def results(name, args):
        if name == "manage_portfolio":
            assert args["operation"] == "view"
            return {"status": "success", "operation": "view", "positions": [{"symbol": "EFID"}]}
        assert name == "get_stock" and args["symbols"] == ["EFID"]
        return {"status": "success", "stocks": [
            {"symbol": "EFID", "close": 20.50, "price_session_date": "2026-12-21",
             "currency": "EGP", "ema_50": 19.8, "ema_200": 22.0, "net_margin": 12.0},
        ]}
    shallow = "لقطة المحفظة: مركز واحد ووزنه 100%."
    detailed = (
        "EFID هو المركز الوحيد: أي هبوط فيه يؤثر على معظم قيمة المحفظة. "
        "فنيًا: إغلاق 20.50 بتاريخ 2026-12-21 فوق متوسط 50 لكنه دون متوسط 200. "
        "ماليًا: هامش صافي الربح 12% في البيانات المتاحة؛ رقم واحد لا يكفي للحكم على اتجاه الربحية."
    )
    done, seen, used, writes = _stream(
        monkeypatch, "حلل محفظتي الاستثمارية بالتفصيل",
        [_reply(calls=[_call(1, "manage_portfolio", operation="view")]),
         _reply(shallow),
         _reply(json.dumps({"requires_tools": True, "tool_names": ["get_stock"]})),
         _reply(calls=[_call(2, "get_stock", symbols=["EFID"])]),
         _reply(detailed)],
        results,
        history=[{"role": "assistant", "content": "نتكلم قبل كده عن COMI."}],
        telegram_user_id=1000000001,
    )
    assert [name for name, _ in used] == ["manage_portfolio", "get_stock"]
    review = next(r["messages"][0]["content"] for r in seen if r.get("response_format"))
    assert "even for one holding" in review and "EFID" in review
    assert {"EFID", "2026-12-21", "12%"} <= set(done["reply"].replace(". ", " ").split())
    assert "COMI" not in done["reply"] and not writes


def test_chart_payload_is_stored_daily_series_not_provider_close():
    stored = tools_execution._build_ui_chart_payload(
        [{"date": "2026-12-21", "close": 11.60}, {"date": "2026-12-20", "close": 11.55},
         {"date": "2026-12-17", "close": 11.45}], currency="EGP",
    )
    provider = pipeline._stock_quote_display({
        "symbol": "ETRS", "close": 11.48, "price_type": "provider_snapshot",
        "live_quote_available": True, "quote_source": "tradingview",
        "quote_fetched_at": "2026-12-21T10:28:00+02:00", "date": "2026-12-21",
    })
    assert stored["basis"] == "stored_daily_series"
    assert stored["series"][-1]["c"] == 11.60
    assert provider["close"] == 11.48 and provider["session_date"] is None
    assert provider["observed_at"] == "2026-12-21T10:28:00+02:00"


def test_scheduled_events_context_omits_static_index_even_during_its_ttl():
    at = datetime(2026, 12, 11, 18, tzinfo=timezone.utc)
    assert "50,725.2" in build_market_events_context(at, market="EGX")
    scheduled = build_market_events_context(at, market="EGX", include_historical_index_snapshot=False)
    assert "50,725.2" not in scheduled and "51,325.3" not in scheduled
    assert "الشورت سيلينج" in scheduled


def test_fwry_analysis_recovers_from_unrelated_accumulation_scan(monkeypatch):
    def results(name, args):
        if name == "get_accumulation_stocks":
            return {"status": "success", "accumulation_stocks": [{"symbol": "ETRS", "close": 11.55}]}
        assert name == "get_stock" and args["symbols"] == ["FWRY"]
        return {"status": "success", "stocks": [
            {"symbol": "FWRY", "close": 18.07, "currency": "EGP", "price_session_date": "2026-12-20"},
        ]}
    done, seen, used, writes = _stream(
        monkeypatch, "حلل فوري FWRY مع السيولة والتجميع وأهداف مارس",
        [_reply(calls=[_call(1, "get_accumulation_stocks")]),
         _reply("فوري FWRY آخر سعر 11.55 جنيه."),
         _reply(json.dumps({"requires_tools": True, "tool_names": ["get_stock"]})),
         _reply(calls=[_call(2, "get_stock", symbols=["FWRY"])]),
         _reply("FWRY: آخر سعر متاح 18.07 بتاريخ 2026-12-20. لا يوجد هدف زمني مثبت في البيانات المعروضة.")],
        results,
    )
    assert [name for name, _ in used] == ["get_accumulation_stocks", "get_stock"]
    review = next(r["messages"][0]["content"] for r in seen if r.get("response_format"))
    assert "FWRY" in review and "get_accumulation_stocks" in review
    assert "18.07" in done["reply"] and "11.55" not in done["reply"]
    assert not writes


@pytest.mark.parametrize("case", ["auth_required", "partial", "runtime", "success"])
def test_telegram_sale_does_not_substitute_analysis_or_replay(monkeypatch, case):
    import api.native_telegram_vip_chat as native
    from api.agentic_chat import auth_guard
    from api.agentic_chat import analysis_cache

    test_user = {
        "linked": True, "linked_user_id": "test-linked-user", "display_name": "Test",
        "is_pro": True, "is_admin": False, "used": 1, "limit": 350, "remaining": 349,
        "period": "monthly", "has_user_rules": False, "quota_fetch_failed": False,
        "state_fetch_failed": False, "state_row": {"chat_history": []},
    }
    looked_up = []
    calls = []
    sale = "تم بيع ٧٥ سهم LCSW بسعر ٣٢٫٢٠"
    monkeypatch.setattr(native, "_resolve_telegram_user", lambda *_a, **_k: test_user.copy())
    monkeypatch.setattr(auth_guard, "check_and_consume_quota", lambda *_a, **_k: (True, 348, 350, None))
    monkeypatch.setattr(native, "_load_recent_session_history_from_db", lambda *_a, **_k: [])
    monkeypatch.setattr(native, "_supabase_request", lambda endpoint, *_a, **_k: looked_up.append(endpoint) or [])
    monkeypatch.setattr(analysis_cache, "build_analysis_cache_key", lambda *_a, **_k: None)

    async def stream(**kwargs):
        calls.append(kwargs["message"])
        if case == "runtime":
            raise RuntimeError("fixture transport error after unknown result")
        if case == "auth_required":
            # Real atomic write entry point: linked chat alone lacks the web credential.
            result = tools_execution._atomic_egx_portfolio_trade(
                None, "test-linked-user", "sell", "LCSW", 75, 32.20, None,
                {"user_id": "test-linked-user", "client_message_id": "", "access_token": ""},
            )
            assert result["status"] == "error"
            payload = {"type": "error", "detail": result["message"], "error_code": result["error_code"]}
        elif case == "partial":
            payload = {"type": "token", "token": "تم تسجيل البيع"}  # No final receipt.
        else:
            payload = {"type": "done", "reply": "تم تسجيل البيع التجريبي؛ المتبقي 25 سهم.", "tables": []}
        yield "data: " + json.dumps(payload, ensure_ascii=False) + "\n\n"
        yield "data: [DONE]\n\n"

    monkeypatch.setattr(pipeline, "run_agentic_chat_stream", stream)
    result = native.handle_native_vip_chat({
        "action": "chat", "telegram_user_id": 877000211, "telegram_username": "fixture",
        "chat_source": "telegram_private", "message": sale,
    })
    assert calls == [sale]
    assert not any("stock_technical_indicators?" in endpoint for endpoint in looked_up)
    assert result["ok"] and not result["tables"]
    if case == "auth_required":
        assert "ما اتسجلتش" in result["reply"] and "/profile#my-portfolio" in result["reply"]
    elif case == "success":
        assert "المتبقي 25" in result["reply"]
    else:
        assert "قبل ما تكرر" in result["reply"] and "تم تسجيل البيع" not in result["reply"]


def test_telegram_http_fallback_does_not_replay_chat_after_native_started(monkeypatch):
    import api.native_telegram_vip_chat as native
    import api.telegram_vip_chat as bot
    received = []

    def failed_after_entry(payload):
        received.append(payload["message"])
        raise RuntimeError("fixture outcome unknown")

    def never_post(*_a, **_k):
        pytest.fail("Do not replay a chat that entered the native handler")

    monkeypatch.setattr(native, "handle_native_vip_chat", failed_after_entry)
    monkeypatch.setattr(bot._WEB_SESSION, "post", never_post)
    result = bot.call_web_vip_chat_api({"action": "chat", "telegram_user_id": 877000212, "message": "fixture sale"})
    assert received == ["fixture sale"] and result["error_code"] == "CHAT_STATE_UNCONFIRMED"


@pytest.mark.parametrize("status,tool_code,expected", [
    ("error", "portfolio_authenticated_form_required", "portfolio_authenticated_form_required"),
    ("uncertain", None, "portfolio_write_not_confirmed"),
])
def test_pipeline_reports_sale_failure_without_resynthesis(monkeypatch, status, tool_code, expected):
    # This regression exercises a post-confirmation tool failure.
    monkeypatch.setattr(pipeline, "_verify_portfolio_confirmation", lambda _m, args, *_: (args, "synthetic-confirmed-request"))
    def mocked_write(name, args):
        assert name == "manage_portfolio" and args["operation"] == "sell"
        assert args["symbol"] == "LCSW" and args["quantity"] == 75 and args["price"] == 32.20
        return {"status": status, "error_code": tool_code, "message": "Synthetic ledger response."}
    error, requests, used, writes = _stream(
        monkeypatch, "تم بيع ٧٥ سهم LCSW بسعر ٣٢٫٢٠",
        [_reply(calls=[_call(1, "manage_portfolio", operation="sell", symbol="LCSW", quantity=75, price=32.20)])],
        mocked_write, expect_error=True,
    )
    assert error["error_code"] == expected
    assert len(requests) == 1 and len(used) == 1 and not writes


def test_cash_only_allocation_completion_after_portfolio_and_scan(monkeypatch):
    def result(name, args):
        if name == "manage_portfolio":
            assert args["operation"] == "view"
            return {"status": "success", "operation": "view",
                    "positions": [{"symbol": "EPPK"}], "cash_balance": 30373.55}
        if name == "get_technical_scan":
            return {"status": "success", "stocks": [{"symbol": "COMI"}]}
        assert name == "optimize_portfolio"
        assert args["use_my_portfolio"] is False
        assert args["capital"] == 30373.55 and args["symbols"] == ["COMI"]
        return {"status": "success", "optimization": {"allocations": []}}
    done, _, tools, writes = _stream(monkeypatch, "توزيع الكاش على افضل الفرص", [
        _reply(calls=[_call(1, "manage_portfolio", operation="view"),
                      _call(2, "get_technical_scan")]),
        _reply("راقب أفضل الفرص واترك كاش."),
        _reply(json.dumps({"requires_tools": True, "tool_names": ["optimize_portfolio"]})),
        _reply(calls=[_call(3, "optimize_portfolio", capital=30373.55,
                            symbols=["COMI"], use_my_portfolio=False)]),
        _reply("أجريت محاكاة مستقلة للكاش فقط."),
    ], result)
    assert [name for name, _ in tools] == ["manage_portfolio", "get_technical_scan", "optimize_portfolio"]
    assert "COMI" not in str(writes)
    assert "محاكاة" in done["reply"]


def test_scan_and_portfolio_read_does_not_force_unrequested_optimizer(monkeypatch):
    def result(name, args):
        if name == "manage_portfolio":
            return {"status": "success", "operation": "view", "positions": [{"symbol": "COMI"}]}
        assert name == "get_technical_scan"
        return {"status": "success", "stocks": [{"symbol": "COMI"}]}
    done, _, tools, _ = _stream(monkeypatch, "اعرض مراكزي ونتيجة المسح فقط", [
        _reply(calls=[_call(1, "manage_portfolio", operation="view"),
                      _call(2, "get_technical_scan")]),
        _reply("COMI موجود في القائمة."),
        _reply(json.dumps({"requires_tools": False, "tool_names": []})),
    ], result)
    assert [name for name, _ in tools] == ["manage_portfolio", "get_technical_scan"]
    assert "COMI" in done["reply"]


@pytest.mark.parametrize("explicit", [False, True])
def test_cold_saved_optimizer_requires_resolved_request(monkeypatch, explicit):
    question = "دور محفظتي" if explicit else "حلل محفظتي"
    resolutions = []

    async def resolve(*args, **kwargs):
        resolutions.append(args[3])
        task = {"scope": "portfolio", "task": question}
        if explicit:
            task["portfolio_action"] = "allocate"
        return task, None, True

    monkeypatch.setattr("api.agentic_chat.task_planning.resolve_ongoing_task", resolve)

    def result(name, args):
        if name == "manage_portfolio":
            return {"status": "success", "operation": "view", "positions": [{"symbol": "COMI"}],
                    "portfolio_rotation_matrix": {"exit_priority_cash_freed": 500}}
        return {"status": "error", "portfolioRotation": True, "rotationBlocked": True,
                "missingHeldSymbols": ["COMI"]}

    done, seen, tools, _ = _stream(monkeypatch, question, [
        _reply(calls=[_call(1, "manage_portfolio", operation="view"),
                      _call(2, "optimize_portfolio", use_my_portfolio=True)]),
        _reply("COMI موجود في المحفظة."),
        _reply(json.dumps({"requires_tools": False, "tool_names": []})),
    ], result, expect_error=explicit)
    assert resolutions == [question]
    assert ("optimize_portfolio" in [name for name, _ in tools]) is explicit
    if explicit:
        assert "بلا سعر: COMI" in done["detail"] and "optimize_portfolio" not in done["detail"]
    else:
        evidence = [m for s in seen for m in s["messages"] if m.get("role") == "tool"]
        assert evidence and "exit_priority_cash_freed" not in str(evidence)
        assert "محاكاة تدوير" not in done["reply"]
