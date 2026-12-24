"""Offline closure delivery -> exact record lookup, with no real sends or DB."""
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from api import artoro_native_push as push
from api.routers import offload


def test_same_symbol_different_ids_get_different_notification_targets():
    with patch.object(push, "dispatch_event", return_value={"status": "ok"}) as send:
        for rec_id, label in [(123, "VIP_NOTIFY"), (124, "VIP_NOTIFY"), (123, "TELEGRAM_FREE")]:
            push.notify_from_telegram_delivery(None, "إغلاق #ABUK 10%", "recommendation_exit", label,
                                               recommendation_id=rec_id, recommendation_exchange="EGX")
    first, second, free = [c for c in send.call_args_list]
    assert first.kwargs["href"] == "/scanner/backtests?tab=closed&market=egx&closed_id=123"
    assert second.kwargs["href"].endswith("closed_id=124")
    assert first.args[2] != second.args[2]
    assert free.kwargs["href"] == first.kwargs["href"]
    assert free.kwargs["audience"] == "free" and "ABUK" not in free.kwargs["title"] + free.kwargs["body"]
    payload = push._payload("dummy", "signal", first.args[2], "com.egxbots.artoro",
                            href=first.kwargs["href"], subkind="recommendation_exit")
    assert payload["message"]["data"]["href"] == first.kwargs["href"]


@pytest.mark.parametrize("bad_id", [None, 0, -1, "123&market=tasi", "9223372036854775808", "00", True])
def test_no_guessed_or_unsafe_id(bad_id):
    assert push.recommendation_exit_href(bad_id, "EGX") == "/scanner/backtests?tab=closed&market=egx"


def test_market_is_explicit_and_bad_market_not_guessed():
    assert push.recommendation_exit_href(999, "TADAWUL") == "/scanner/backtests?tab=closed&market=tasi&closed_id=999"
    assert push.recommendation_exit_href(999, None) == "/scanner/backtests?tab=closed"


def test_actual_telegram_sender_metadata_propagation(monkeypatch):
    from api import daily_bot_run as daily
    bot = MagicMock()
    bot.send_notification.return_value = True
    bot.get_last_delivery_receipts.return_value = []
    monkeypatch.setattr(daily, "_telegram_recommendation_writes_enabled", lambda: True)
    monkeypatch.setattr(daily, "_has_valid_telegram_event_claim", lambda *a: True)
    with patch("api.plan_limits.telegram_free_channel_target", return_value="free"), \
         patch("api.plan_limits.telegram_pro_channel_target", return_value="vip"), \
         patch("api.telegram_bot.get_telegram_bot", return_value=bot), \
         patch.object(push, "dispatch_event", return_value={"status": "ok"}) as send:
        assert daily._send_telegram_exit("ABUK", "EGX", 10, 9, -10, "loss", event_id="evt",
                                         claim_token="claim", event_client=object(), recommendation_id=123)
    assert [c.kwargs["audience"] for c in send.call_args_list] == ["pro", "free"]
    assert all(c.kwargs["href"].endswith("closed_id=123") for c in send.call_args_list)


class Query:
    def __init__(self, name, trace, rows):
        self.name, self.trace, self.rows = name, trace, rows if name == "scan_results" else []
    def select(self, *a): return self
    def eq(self, col, val):
        self.trace.append((self.name, "eq", col, val))
        self.rows = [row for row in self.rows if str(row.get(col)) == str(val)]
        return self
    def in_(self, col, vals):
        self.trace.append((self.name, "in", col, vals))
        self.rows = [row for row in self.rows if row.get(col) in vals]
        return self
    def gte(self, *args): return self
    def order(self, *args, **kwargs): return self
    def limit(self, size):
        self.trace.append((self.name, "limit", size))
        self.rows = self.rows[:size]
        return self
    def execute(self): return SimpleNamespace(data=self.rows)


def test_exact_endpoint_ignores_list_cache_and_masks_free(monkeypatch):
    base = dict(symbol="ABUK", exchange="EGX", name="Abu Qir", status="loss", is_public=True,
                created_at="2020-01-01T00:00:00Z", updated_at="2099-01-01T00:00:00Z",
                precision=.8, entry_price=10, last_close=9, exit_price=9, profit_loss_pct=-10)
    rows = [dict(base,id=122), dict(base,id=123), dict(base,id=124,status="open"),
            dict(base,id=125,is_public=False), dict(base,id=126,exchange="TADAWUL")]
    trace = []
    app = FastAPI()
    app.include_router(offload.router)
    monkeypatch.setattr(offload, "get_market_supabase", lambda market: SimpleNamespace(table=lambda name: Query(name, trace, rows)))
    monkeypatch.setattr(offload, "resolve_request_market", lambda req: "egx")
    monkeypatch.setattr(offload, "is_payments_enabled", lambda: True)
    monkeypatch.setattr(offload, "resolve_verified_viewer", lambda req: {"authenticated": True, "pro": req.headers.get("test-plan") == "pro"})
    client = TestClient(app)
    url = "/api/ai_bot/recommendations?market=egx&scope=user&closed_id=123"
    with patch.object(offload._RECS_CACHE, "get", side_effect=AssertionError("must not read list cache")):
        res = client.get(url, headers={"test-plan": "pro"})
        assert res.status_code == 200, res.text
        assert len(res.json()) == 1 and res.json()[0]["id"] == 123 and res.json()[0]["symbol"] == "ABUK"
        assert "no-store" in res.headers["cache-control"]
        res = client.get(url)
        assert res.status_code == 200
        assert res.json()[0]["identity_locked"] is True and "symbol" not in res.json()[0] and "entry_price" not in res.json()[0]
        for item in (124, 125, 126, 999):
            assert client.get(url.replace("123", str(item))).json() == []
        assert client.get(url.replace("123", "0")).status_code == 400
        live_url = url.replace("closed_id=123", "recommendation_id=124")
        assert client.get(live_url, headers={"test-plan": "pro"}).json()[0]["id"] == 124
        assert client.get(live_url).json()[0]["id"] == 124
        assert client.get(live_url + "&closed_id=123").status_code == 400
    assert ("scan_results", "eq", "id", 123) in trace
    assert ("scan_results", "limit", 1) in trace


@pytest.mark.parametrize("service,expected", [
    ("daily_recommendations", "/scanner/backtests?tab=bots"),
    ("recommendation_adjustment", "/scanner/backtests?tab=all"),
    ("short_swings_vip_entry", "/scanner/backtests?tab=short_swings&view=active&market=egx"),
    ("short_swings_free_teaser", "/scanner/backtests?tab=short_swings&view=active&market=egx"),
    ("short_swings_vip_exit", "/scanner/backtests?tab=short_swings&view=closed&market=egx"),
    ("short_swings_free_exit", "/scanner/backtests?tab=short_swings&view=closed&market=egx"),
    ("short_swings_vip_update", "/scanner/backtests?tab=short_swings&view=all&market=egx"),
    ("scanner_alert", "/scanner/backtests?tab=fast_scanner&view=active&market=egx"),
    ("scanner_alert_exit", "/scanner/backtests?tab=fast_scanner&view=closed&market=egx"),
])
def test_category_routes_follow_actual_dispatch_type(service, expected):
    with patch.object(push, "dispatch_event", return_value={"status": "ok"}) as send:
        push.notify_from_telegram_delivery(None, "dummy", service, "VIP_NOTIFY")
    assert send.call_args.kwargs["href"] == expected


def test_report_requires_actual_ready_record_and_matching_market_job():
    day = "2026-12-24"
    fallback = "/reports?market=egx"
    class ReportQuery:
        def __init__(self, rows): self.rows = rows
        def select(self, *a): return self
        def eq(self, *a): return self
        def limit(self, *a): return self
        def execute(self): return SimpleNamespace(data=self.rows)
    row = dict(session_date=day, kind="market", status="ready", validation={"ok": True}, content="report", job_run_id="j1")
    job = dict(id="j1", status="completed", job_type="daily_bot", started_at=day+"T14:00:00+00:00", steps=[
        {"step":"sync_prices","status":"success"},
        {"step":"calculate_indicators","status":"success"},
        {"step":"refresh_market_status","status":"success"},
    ])
    tables={"daily_social_reports":[row], "daily_job_runs":[job]}
    db=SimpleNamespace(table=lambda key: ReportQuery(tables[key]))
    assert push.report_notification_href(db, day, "market") == f"/reports/{day}/market?market=egx"
    job["status"] = "failed"
    assert push.report_notification_href(db, day, "market") == fallback
    job["status"] = "completed"
    row["kind"] = "outlook"
    row["job_run_id"] = None
    assert push.report_notification_href(db, day, "outlook") == f"/reports/{day}/outlook?market=egx"
    row["status"] = "failed"
    assert push.report_notification_href(db, day, "outlook") == fallback
    tables["daily_social_reports"] = []
    assert push.report_notification_href(db, day, "weekly") == fallback


def test_report_click_cache_miss_reads_only_matching_record(monkeypatch):
    from api.routers import offload_public
    day = "2026-12-24"
    trace = []
    row = dict(session_date=day, kind="outlook", status="ready", content="target report",
               created_at=day, updated_at=day, evidence=[], job_run_id=None)
    class ReportQuery:
        def __init__(self, table): self.table = table
        def select(self, *a): return self
        def in_(self, key, val): return self
        def gte(self, key, val): return self
        def eq(self, key, val):
            trace.append((self.table, "eq", key, val)); return self
        def limit(self, n):
            trace.append((self.table, "limit", n)); return self
        def execute(self): return SimpleNamespace(data=[row])
    monkeypatch.setattr(offload_public, "get_primary_supabase", lambda: SimpleNamespace(table=ReportQuery))
    app=FastAPI(); app.include_router(offload_public.router); client=TestClient(app)
    with patch.object(offload_public._REPORTS_ARCHIVE_CACHE, "get", side_effect=AssertionError("stale full archive")):
        r=client.get(f"/api/public/reports-archive?session_date={day}&kind=outlook")
        assert r.status_code == 200 and r.json()["reports"][0]["content"] == "target report"
        assert client.get("/api/public/reports-archive?session_date=2026-13-01&kind=outlook").status_code == 400
    assert ("daily_social_reports", "eq", "session_date", day) in trace
    assert ("daily_social_reports", "eq", "kind", "outlook") in trace
    assert ("daily_social_reports", "limit", 1) in trace

def test_update_uses_same_durable_record_after_adjustment():
    with patch.object(push, "dispatch_event", return_value={"status": "ok"}) as send:
        push.notify_from_telegram_delivery(None, "update #ABUK", "recommendation_adjustment",
                                          "VIP_NOTIFY", recommendation_id=123, recommendation_exchange="EGX")
    assert send.call_args.kwargs["href"] == "/scanner/backtests?tab=all&market=egx&recommendation_id=123"
