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
AS_OF = "2026-12-27"
NOW = datetime(2026, 12, 28, 9, 30, tzinfo=ZoneInfo("Africa/Cairo"))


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


def _data(extra=()):
    days = session_days("EGX", 25, now=NOW)
    assert days[-1] == AS_OF
    # Constructed 24 earlier closes reproduce the documented BONY/ORAS regression conclusion.
    precise = {"BONY": (4.15, 3.9696), "ORAS": (738, 740.9768), "COMI": (50, 50), "ETEL": (20, 20),
               "FAKE": (5, 6), "DIFF": (5, 6), "COST": (5, 6), **dict(extra)}
    stocks, prices = [], []
    for symbol, (last, average) in precise.items():
        stocks.append(dict(symbol=symbol, exchange="EGX", is_active=True))
        for day in days:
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
    monkeypatch.setattr(tools, "_get_sb", _data)
    monkeypatch.setattr(report, "_get_fair_value", lambda m: _report([
        _fv("BONY", 4.15, 6.85), _fv("ORAS", 738, 902.33),
        _fv("FAKE", 5, 8, valuation_quality="technical_only"),
        _fv("DIFF", 5, 8, currencySymbol="$"),
        _fv("COST", 5, 4),
    ]))

    requests, sent, updates, histories = [], [], [], []

    def _post(_url, **kwargs):
        requests.append(kwargs["json"])
        assert "(SMA)" not in kwargs["json"]["messages"][1]["content"]
        assert PROMPT in kwargs["json"]["messages"][1]["content"]
        assert kwargs["json"]["tools"] == [sus.SCREEN_TOOL]
        return SimpleNamespace(status_code=200, json=lambda: {"choices": [
            {"message": {"content": "FORGED_MODEL_REPORT BONY", "tool_calls": _plan()}, "finish_reason": "tool_calls"}
        ]})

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
    assert all(word not in msg for word in ("BONY", "FAKE", "DIFF", "COST", "FORGED", "RAW_PRIVATE"))
    assert "2026-12-27" in msg and "2026-12-05" in msg and "تغطية جزئية" in msg
    assert result["delivery_status"] == "accepted" and result["content_status"] == "partial"
    assert updates[-1][1]["payload"]["last_status"] == "report_partial"
    assert "last_run_date" not in updates[-1][1]["payload"]
    assert histories[0][1]["content_status"] == "partial"
    assert histories[0][1]["engine"] == "scheduled_market_screen"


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
        assert "tools" not in kwargs["json"]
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
    (AS_OF, _fv("ORAS", 738, 902.33, fundamentals_updated_at="2026-12-28T01:00:00Z")),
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
