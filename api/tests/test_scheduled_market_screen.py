"""Offline scheduler acceptance: actual 25-session screen, mocked model and Telegram."""
from datetime import datetime
import json
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from api import scheduled_automations_worker as worker
from api.agentic_chat import automation_screen as sus
from api.agentic_chat.session_screen import session_days

PROMPT = "بيان بالاسهم التى تباع بأقل من القيمة العادلة وايضا أقل من متوسط بسيط 25جلسة"
AS_OF = "2026-12-29"
NOW = datetime(2026, 12, 30, 9, 30, tzinfo=ZoneInfo("Africa/Cairo"))


class Query:
    def __init__(self, rows):
        self.rows = list(rows)

    def select(self, _columns):
        return self

    def eq(self, k, v):
        self.rows = [r for r in self.rows if r[k] == v]
        return self

    def in_(self, k, v):
        self.rows = [r for r in self.rows if r[k] in v]
        return self

    def gte(self, k, v):
        self.rows = [r for r in self.rows if r[k] >= v]
        return self

    def lte(self, k, v):
        self.rows = [r for r in self.rows if r[k] <= v]
        return self

    def order(self, _k):
        return self

    def range(self, start, end):
        self.rows = self.rows[start:end + 1]
        return self

    def execute(self):
        return SimpleNamespace(data=self.rows)


def _data(extra=(), missing=()):
    days = session_days("EGX", 25, now=NOW)
    assert days[-1] == AS_OF
    # Constructed 24 earlier closes reproduce the documented BONY/ORAS regression conclusion.
    precise = {"BONY": (4.15, 3.9696), "ORAS": (738, 740.9768), "COMI": (50, 50), "ETEL": (20, 20),
               "FAKE": (5, 6), "DIFF": (5, 6), "COST": (5, 6), **dict(extra)}
    stocks, prices = [], []
    for symbol, (last, average) in precise.items():
        stocks.append(dict(symbol=symbol, exchange="EGX", is_active=True))
        for day in days:
            if symbol in missing and day == days[0]:
                continue
            close = last if day == AS_OF else (average * 25 - last) / 24
            prices.append(dict(symbol=symbol, exchange="EGX", date=day, close=close,
                               updated_at=day + "T17:00:00+00:00", volume=10))
    tables = {"stocks": stocks, "stock_prices": prices}
    return SimpleNamespace(from_=lambda name: Query(tables[name]))


def _fv(sym, close, value, **overrides):
    return {
        "symbol": sym, "currencySymbol": "ج.م", "price_session_date": AS_OF, "currentPrice": close,
        "fairValue": value, "valuation_quality": "fundamental", "valuation_basis_unverified": False,
        "fundamentals_updated_at": "2026-12-05T17:00:00Z", **overrides,
    }


def _report(rows, date=AS_OF):
    return {"market": "egx", "latestSessionDate": date, "stocks": rows}


def _plan(**kwargs):
    args = {"sessions": 25, "direction": "below", "fair_value": "below", "complete_request": True, **kwargs}
    return [{"type": "function", "function": {
        "name": "screen_scheduled_market", "arguments": json.dumps(args),
    }}]


def _route_choice(kind="market_screen", **screen):
    arguments = {"kind": kind}
    if kind == "market_screen":
        arguments["screen"] = json.loads(_plan(**screen)[0]["function"]["arguments"])
    return {"finish_reason": "tool_calls", "message": {
        "content": "FORGED_MODEL_REPORT BONY", "tool_calls": [{"type": "function", "function": {
            "name": sus.ROUTE_TOOL["function"]["name"], "arguments": json.dumps(arguments),
        }}],
    }}


def _response(choice):
    return SimpleNamespace(status_code=200, json=lambda: {
        "choices": [choice], "usage": {"prompt_tokens": 550, "completion_tokens": 35}
    })


@pytest.fixture(autouse=True)
def _clean_snapshot():
    worker._clear_automation_snapshot_cache()
    yield
    worker._clear_automation_snapshot_cache()


@pytest.fixture()
def _baseline_stubs(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "synthetic-test-key")
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    monkeypatch.delenv("NVIDIA_SECONDARY_API_KEY", raising=False)
    monkeypatch.setattr(worker, "_detect_automation_market", lambda *_: "EGX")
    monkeypatch.setattr(worker, "_is_user_pro", lambda _: True)
    monkeypatch.setattr(worker, "_resolve_user_telegram", lambda *_: "qa-chat")
    monkeypatch.setattr(worker, "_consume_user_quota", lambda *_: True)
    monkeypatch.setattr(worker, "_supabase_request", lambda *_a, **_k: None)
    monkeypatch.setattr(worker, "_guard_automation_reply", lambda text, **_: text)
    monkeypatch.setattr(worker, "_fetch_market_indicators_brief", lambda *_a, **_k: "RAW_PRIVATE_TEST_MARKER")
    fake = SimpleNamespace(id="auto-qa", user_id="owner-qa", name="قيم عادلة", scheduled_time="09:30", prompt=PROMPT)
    return vars(fake)


def test_dual_condition_worker_entrypoint_and_fake_delivery(monkeypatch, _baseline_stubs):
    import api.agentic_chat.tools_execution as tools
    import api.routers.offload_public as report

    real_run = sus.run_scheduled_screen
    monkeypatch.setattr(worker, "run_scheduled_screen", lambda calls, market, now, personal:
                        real_run(calls, market=market, now=NOW, personal=personal))
    monkeypatch.setattr(tools, "_get_sb", lambda: _data(extra=(
        ("PRMH", (2.07, 2.014)), ("COMI", (128, 125.9772)),
        ("KORA", (1.75, 1.756)), ("MISS", (5, 8)),
    ), missing={"MISS"}))
    monkeypatch.setattr(report, "_get_fair_value", lambda m: _report([
        _fv("BONY", 4.15, 6.85), _fv("ORAS", 738, 902.33),
        _fv("PRMH", 2.07, 3.04), _fv("COMI", 128, 133.31),
        _fv("KORA", 1.75, 2.32), _fv("MISS", 5, 8),
        _fv("FAKE", 5, 8, valuation_quality="technical_only"),
        _fv("DIFF", 5, 8, currencySymbol="$"),
        _fv("COST", 5, 4),
    ]))

    requests, sent, updates, histories = [], [], [], []
    monkeypatch.setattr(worker, "_fetch_market_indicators_brief",
                        lambda *_a, **_k: pytest.fail("typed screen must run before the narrative snapshot"))

    def _post(_url, **kwargs):
        requests.append(kwargs["json"])
        payload = kwargs["json"]
        assert json.loads(payload["messages"][1]["content"]) == {"request": PROMPT, "market": "EGX"}
        assert payload["tools"] == [sus.ROUTE_TOOL]
        assert payload["tool_choice"] == {"type": "function", "function": {"name": "plan_scheduled_report"}}
        assert payload["max_tokens"] <= 180 and kwargs["timeout"] <= 6
        assert "owner-qa" not in str(payload) and "قيم عادلة" not in str(payload)
        return _response(_route_choice())


    def _db(path, **kwargs):
        updates.append((path, kwargs))
        return None

    def _log(*args, **kwargs):
        histories.append((args, kwargs))

    monkeypatch.setattr(worker.requests, "post", _post)
    monkeypatch.setattr(worker, "_supabase_request", _db)
    monkeypatch.setattr(worker, "send_telegram_direct", lambda *args, **_: sent.append(args) or True)
    monkeypatch.setattr(worker, "_log_automation_to_chat_history", _log)

    result = worker.execute_single_automation(_baseline_stubs, is_test=True)
    assert len(requests) == len(sent) == len(histories) == 1
    msg = sent[0][1]
    assert "**ORAS**" in msg and "740.9768" in msg and "902.33" in msg
    assert "**KORA**" in msg and "1.756" in msg and "2.32" in msg
    assert "المطابقات المثبتة: 2" in msg and "1 غير قابلة للحسم" in msg
    assert all(word not in msg for word in (
        "PRMH", "COMI", "BONY", "FAKE", "DIFF", "COST", "MISS", "FORGED", "RAW_PRIVATE",
    ))
    assert AS_OF in msg and "2026-12-05" in msg and "تغطية جزئية" in msg
    assert result["delivery_status"] == "accepted" and result["content_status"] == "partial"
    assert updates[-1][1]["payload"]["last_status"] == "report_partial"
    assert "last_run_date" not in updates[-1][1]["payload"]
    assert histories[0][1]["content_status"] == "partial"
    assert histories[0][1]["engine"] == "scheduled_market_screen"
    assert histories[0][1]["usage"]["tools_used"] == ["screen_scheduled_market"]
    assert histories[0][1]["usage"]["total_tokens"] == 585


@pytest.mark.parametrize("bad", [
    _plan(sessions=True), _plan(sessions=1), _plan(extra="unapproved"), _plan(fair_value="made_up"),
    _plan(complete_request=False), _plan(direction="both"), _plan(limit=0), _plan() * 2,
    [{"type": "function", "function": {"name": "manage_portfolio", "arguments": "{}"}}],
    [{"type": "function", "function": {"name": "screen_scheduled_market",
                                      "arguments": '{"sessions":25,"sessions":20}'}}],
])
def test_malformed_plan_never_queries(monkeypatch, bad):
    import api.agentic_chat.tools_execution as tools
    monkeypatch.setattr(tools, "_get_sb", lambda: pytest.fail("no source call for bad args"))
    outcome = sus.run_scheduled_screen(bad, market="EGX", now=NOW, personal=False)
    assert outcome[1] == "unavailable"


def test_no_portfolio_scope_tool(monkeypatch, _baseline_stubs):
    sent = []
    def _post(_url, **kwargs):
        assert "tools" not in kwargs["json"] and "tool_choice" not in kwargs["json"]
        return SimpleNamespace(status_code=200, json=lambda: {"choices": [
            {"message": {"content": "نتيجة تحليل خاصة\n" + worker._AUTOMATION_COVERAGE_COMPLETE},
             "finish_reason": "stop"}
        ]})

    monkeypatch.setattr(worker.requests, "post", _post)
    monkeypatch.setattr(worker, "send_telegram_direct", lambda *args, **_: sent.append(args) or True)
    _baseline_stubs["prompt"] = "حلل محفظتي وأضف السيولة"
    result = worker.execute_single_automation(_baseline_stubs, is_test=True)
    assert len(sent) == 1 and "نتيجة تحليل خاصة" in sent[0][1]
    assert result["status"] == "success" and result["content_status"] == "complete"


def test_context_fallback_never_delivered_as_answer(monkeypatch, _baseline_stubs):
    sent, updates = [], []
    monkeypatch.setattr(worker.requests, "post", lambda *_a, **_k: SimpleNamespace(status_code=503, text="QA"))
    monkeypatch.setattr(worker, "send_telegram_direct", lambda *args, **_: sent.append(args) or True)
    monkeypatch.setattr(worker, "_supabase_request", lambda *args, **kwargs: updates.append((args, kwargs)))
    result = worker.execute_single_automation(_baseline_stubs, is_test=True)
    assert len(sent) == 1 and "RAW_PRIVATE" not in sent[0][1] and "تعذر إكمال" in sent[0][1]
    assert result["delivery_status"] == "accepted" and result["content_status"] == "unavailable"
    assert updates[0][1]["payload"]["last_status"] == "report_unavailable"


@pytest.mark.parametrize("date,valuation", [
    ("2026-12-28", _fv("ORAS", 738, 902.33)),
    (AS_OF, _fv("ORAS", 738, 902.33, price_session_date="2026-12-28")),
    (AS_OF, _fv("ORAS", 737, 902.33)),
    (AS_OF, _fv("ORAS", 738, 902.33, fundamentals_updated_at=None)),
    (AS_OF, _fv("ORAS", 738, 902.33, fundamentals_updated_at="2026-12-30T01:00:00Z")),
    (AS_OF, _fv("ORAS", 738, 902.33, fundamentals_updated_at="2026-07-28T01:00:00Z")),
])
def test_stale_missing_or_misaligned_valuation_is_unknown(monkeypatch, date, valuation):
    import api.agentic_chat.tools_execution as tools
    import api.routers.offload_public as report
    monkeypatch.setattr(tools, "_get_sb", _data)
    monkeypatch.setattr(report, "_get_fair_value", lambda m: _report([valuation], date))
    reply, status = sus.run_scheduled_screen(_plan(), market="EGX", now=NOW, personal=False)
    assert status == "partial" and "**ORAS**" not in reply and "لا يمكن الجزم" in reply


def test_limit_only_applies_at_display(monkeypatch):
    import api.agentic_chat.tools_execution as tools
    monkeypatch.setattr(tools, "_get_sb", _data)
    reply, status = sus.run_scheduled_screen(_plan(fair_value="none", limit=1), market="EGX", now=NOW, personal=False)
    assert status == "complete" and "المعروض 1 من 4" in reply
    assert "القيمة العادلة الأساسي" not in reply


def test_catalog_and_precise_index_source(monkeypatch):
    calls = []
    def read(path, **_):
        calls.append(path)
        if path.startswith("stocks?"):
            if "offset=0" in path:
                return [{"symbol": f"X{i}"} for i in range(200)]
            return [{"symbol": "FWRY", "name_ar": "فوري"}]
        if path.startswith("stock_prices?"):
            return [{"date": AS_OF, "close": 50000, "updated_at": AS_OF + "T08:19:49Z"}]
        return []
    monkeypatch.setattr(worker, "_cached_egx_stocks", [])
    monkeypatch.setattr(worker, "_supabase_request", read)
    assert worker._extract_symbols_from_text("FWRY VOL RECORD DATE EX")[0] == ["FWRY"]
    assert "exchange=eq.EGX" in calls[0] and "offset=200" in calls[1]
    text, _ = worker._fetch_egx_public_market_brief(None)
    assert "10:19 القاهرة" in text and "قبل إغلاق" in text and "لا تقدمها كسعر لحظي أو إغلاق مؤكد" in text


@pytest.mark.parametrize("close,valuation", [(0.081, 0.08), (0.08, 0.08), (5.004, 5.00)])
def test_near_rounded_fair_value_is_not_classified(monkeypatch, close, valuation):
    import api.agentic_chat.tools_execution as tools
    import api.routers.offload_public as report
    monkeypatch.setattr(tools, "_get_sb", lambda: _data([("PENNY", (close, close * 1.50))]))
    monkeypatch.setattr(report, "_get_fair_value", lambda m: _report([
        _fv("PENNY", round(close, 2), valuation),
    ]))
    reply, status = sus.run_scheduled_screen(_plan(), market="EGX", now=NOW, personal=False)
    assert status == "partial" and "**PENNY**" not in reply and "ضمن دقة تقريب" in reply


def test_no_limit_truncation_is_not_full_content(monkeypatch):
    import api.agentic_chat.tools_execution as tools
    extras = [(f"SYM{i}", (5, 10)) for i in range(101)]
    monkeypatch.setattr(tools, "_get_sb", lambda: _data(extras))
    reply, status = sus.run_scheduled_screen(_plan(fair_value="none"), market="EGX", now=NOW, personal=False)
    assert status == "partial" and "المعروض 100 من 105" in reply


def test_coverage_marker_cannot_certify_unverified_sma_claim(monkeypatch, _baseline_stubs):
    monkeypatch.setattr(worker, "_choose_scheduled_report_route", lambda *_: ("narrative", None))
    sent = []
    text = "BONY تحت SMA25 وORAS أقل من المتوسط البسيط 25 جلسة.\n" + worker._AUTOMATION_COVERAGE_COMPLETE
    monkeypatch.setattr(worker.requests, "post", lambda *_a, **_k: SimpleNamespace(
        status_code=200, json=lambda: {"choices": [{"message": {"content": text}, "finish_reason": "stop"}]}
    ))
    monkeypatch.setattr(worker, "send_telegram_direct", lambda *args, **_: sent.append(args) or True)
    result = worker.execute_single_automation(_baseline_stubs, is_test=True)
    assert result["content_status"] == "unavailable" and result["status"] == "report_unavailable"
    assert len(sent) == 1 and "BONY" not in sent[0][1] and "بأداة المسح" in sent[0][1]


def test_guard_failure_cannot_certify_or_cache(monkeypatch, _baseline_stubs):
    monkeypatch.setattr(worker, "_choose_scheduled_report_route", lambda *_: ("narrative", None))
    def broken_guard(*_a, **_k):
        raise ValueError("unavailable")
    sent = []
    text = "بيانات سوق غير مُراجعة\n" + worker._AUTOMATION_COVERAGE_COMPLETE
    monkeypatch.setattr(worker, "_guard_automation_reply", broken_guard)
    monkeypatch.setattr(worker.requests, "post", lambda *_a, **_k: SimpleNamespace(
        status_code=200, json=lambda: {"choices": [{"message": {"content": text}, "finish_reason": "stop"}]}
    ))
    monkeypatch.setattr(worker, "send_telegram_direct", lambda *a, **_: sent.append(a) or True)
    result = worker.execute_single_automation(_baseline_stubs, is_test=True)
    assert result["content_status"] == "unavailable" and result["status"] == "report_unavailable"
    assert len(sent) == 1 and "غير مُراجعة" not in sent[0][1]
    assert worker._AUTO_METRICS_TLS.last_cache_key is None


def test_legacy_partial_adapter_labels_user_delivery_not_helper(monkeypatch, _baseline_stubs):
    monkeypatch.setattr(worker, "_choose_scheduled_report_route", lambda *_: ("narrative", None))
    sent = []
    text = "بيانات إغلاق الجلسة السابقة فقط\n" + worker._AUTOMATION_COVERAGE_PARTIAL
    monkeypatch.setattr(worker.requests, "post", lambda *_a, **_k: SimpleNamespace(
        status_code=200, json=lambda: {"choices": [{"message": {"content": text}, "finish_reason": "stop"}]}
    ))
    monkeypatch.setattr(worker, "send_telegram_direct", lambda *a, **_: sent.append(a) or True)
    result = worker.execute_single_automation(_baseline_stubs, is_test=True)
    assert result["content_status"] == "partial" and result["status"] == "report_partial"
    assert len(sent) == 1 and "[تغطية جزئية للطلب]" in sent[0][1]
    assert "بيانات إغلاق الجلسة السابقة فقط" in sent[0][1]
    assert worker._generate_ai_consultation("اختبار", "QA") == "بيانات إغلاق الجلسة السابقة فقط"



@pytest.mark.parametrize("answer", [
    {"finish_reason": "stop", "message": {"content": "PRMH، KORA، COMI"}},
    {"finish_reason": "length", "message": _route_choice()["message"]},
    _route_choice("unsupported_screen"),
    _route_choice(sessions=True),
    _route_choice(sessions=0),
    _route_choice(complete_request=False),
    _route_choice(fair_value="different"),
    _route_choice(direction="unknown"),
    _route_choice(unrequested="drop condition"),
])
def test_invalid_or_unsupported_route_never_runs_snapshot_or_screen(monkeypatch, _baseline_stubs, answer):
    monkeypatch.setattr(worker.requests, "post", lambda *_a, **_k: _response(answer))
    monkeypatch.setattr(worker, "_fetch_market_indicators_brief", lambda *_a, **_k: pytest.fail("snapshot"))
    monkeypatch.setattr(worker, "run_scheduled_screen", lambda *_a, **_k: pytest.fail("screen"))
    body = worker._generate_ai_consultation(PROMPT, "QA", user_id="route-qa")
    assert "تعذر إكمال" in body and not any(sym in body for sym in ("PRMH", "KORA", "COMI"))
    assert worker._AUTO_METRICS_TLS.last_content_status == "unavailable"


@pytest.mark.parametrize("question,screen", [
    ("هات الأسهم اللي قفلت فوق متوسط إغلاق آخر 9 جلسات", dict(sessions=9, direction="above", fair_value="none")),
    ("Find stocks below their SMA40 and below fair value", dict(sessions=40, direction="below", fair_value="below")),
    ("هات أول 3 أسهم فوق متوسط بسيط ١٠ جلسات وأعلى من القيمة العادلة",
     dict(sessions=10, direction="above", fair_value="above", limit=3)),
])
def test_model_selected_parameters_and_exact_route_cache(monkeypatch, _baseline_stubs, question, screen):
    posts, executions = [], []

    def post(_url, **kwargs):
        posts.append(kwargs["json"])
        assert json.loads(kwargs["json"]["messages"][1]["content"])["request"] == question
        return _response(_route_choice(**screen))

    def render(calls, *, market, now, personal):
        assert market == "EGX" and not personal
        parsed = json.loads(calls[0]["function"]["arguments"])
        assert parsed == {"complete_request": True, **screen}
        executions.append(parsed)
        return "typed result", "complete"

    monkeypatch.setattr(worker.requests, "post", post)
    monkeypatch.setattr(worker, "run_scheduled_screen", render)
    monkeypatch.setattr(worker, "_fetch_market_indicators_brief", lambda *_a, **_k: pytest.fail("snapshot"))
    for uid in ("route-QA-A", "route-QA-A", "route-QA-B"):
        assert worker._generate_ai_consultation(question, "QA", user_id=uid) == "typed result"
    assert len(posts) == 2             # Only the same account+market+request shares the bounded routing entry.
    assert len(executions) == 3        # Never reuse old market screening results from the planning cache.


def test_narrative_route_preserves_grounding_and_combined_response_usage(monkeypatch, _baseline_stubs):
    requests = []

    def post(_url, **kwargs):
        payload = kwargs["json"]
        requests.append(payload)
        if "tool_choice" in payload:
            assert "RAW_PRIVATE_TEST_MARKER" not in str(payload)
            return _response(_route_choice("narrative"))
        assert "RAW_PRIVATE_TEST_MARKER" in payload["messages"][1]["content"]
        return _response({"finish_reason": "stop", "message": {
            "content": "ملخص السوق\n" + worker._AUTOMATION_COVERAGE_COMPLETE}})

    monkeypatch.setattr(worker.requests, "post", post)
    question = "لخص وضع السوق وأهم الأخبار"
    assert worker._generate_ai_consultation(question, "QA", user_id="route-qa") == "ملخص السوق"
    assert len(requests) == 2
    assert worker._AUTO_METRICS_TLS.last_usage["llm_rounds"] == 2
    assert worker._AUTO_METRICS_TLS.last_usage["total_tokens"] == 1170
    assert worker._generate_ai_consultation(question, "QA", user_id="route-qa") == "ملخص السوق"
    # Narrative plans are not cached: a one-off misroute must not stick and
    # downgrade a later screen request, so the planner runs again while the
    # vetted snapshot reply itself is still served from cache.
    assert len(requests) == 3
    # Only the planner call is billed on the cached second run.
    assert worker._AUTO_METRICS_TLS.last_usage["total_tokens"] == 585



@pytest.mark.parametrize("failed_choice", [
    _route_choice("unsupported_screen"),
    {"finish_reason": "stop", "message": {"content": "unverified"}},
])
def test_transient_unsupported_or_invalid_plan_is_not_cached(monkeypatch, _baseline_stubs, failed_choice):
    attempts = iter([failed_choice, _route_choice()])
    monkeypatch.setattr(worker.requests, "post", lambda *_a, **_k: _response(next(attempts)))
    monkeypatch.setattr(worker, "run_scheduled_screen", lambda *_a, **_k: ("verified typed result", "complete"))
    first = worker._generate_ai_consultation(PROMPT, "QA", user_id="route-retry")
    assert "تعذر إكمال" in first
    assert worker._generate_ai_consultation(PROMPT, "QA", user_id="route-retry") == "verified typed result"


def test_catalog_symbols_without_any_prices_leave_coverage_denominator():
    from api.agentic_chat.session_screen import screen_market_stocks
    sb = _data()
    # Rebuild with one stale catalog row that has no price observation at all.
    days = session_days("EGX", 25, now=NOW)
    tables = {"stocks": [], "stock_prices": []}
    for symbol in ("COMI", "ETEL", "TMGH", "EAST", "BONY"):
        tables["stocks"].append(dict(symbol=symbol, exchange="EGX", is_active=True))
        for day in days:
            tables["stock_prices"].append(dict(
                symbol=symbol, exchange="EGX", date=day,
                close=4.0 if symbol == "BONY" else 10.0,
                updated_at=day + "T17:00:00+00:00", volume=10))
    tables["stocks"].append(dict(symbol="STALE", exchange="EGX", is_active=True))
    sb = SimpleNamespace(from_=lambda name: Query(tables[name]))
    result = screen_market_stocks(sb, "EGX", sessions=25, direction="below",
                                  limit=100, now=NOW, export_all=True)
    assert result["catalog_symbols"] == 6
    assert result["eligible_priced_symbols"] == 5
    assert result["no_price_data_symbols"] == 1
    assert result["eligible_missing_history"] == 0
    assert result["coverage_complete"] is True
