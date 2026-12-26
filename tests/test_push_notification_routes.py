from unittest.mock import MagicMock
from types import SimpleNamespace

import pytest

from api import artoro_native_push as push

@pytest.mark.parametrize("service,label,href", [
    ("daily_recommendations", "VIP_NOTIFY", "/scanner/backtests?tab=bots"),
    ("daily_recommendations_manual", "VIP_NOTIFY", "/scanner/backtests?tab=bots"),
    ("recommendation_adjustment", "VIP_NOTIFY", "/scanner/backtests?tab=all"),
    ("recommendation_exit_vip", "VIP_NOTIFY", "/scanner/backtests?tab=closed"),
    ("recommendation_exit", "TELEGRAM_FREE", "/scanner/backtests?tab=closed"),
    ("short_swings_vip_entry", "VIP_NOTIFY", "/scanner/backtests?tab=short_swings&view=active&market=egx"),
    ("short_swings_vip_exit", "VIP_NOTIFY", "/scanner/backtests?tab=short_swings&view=closed&market=egx"),
    ("short_swings_free_exit", "TELEGRAM_FREE", "/scanner/backtests?tab=short_swings&view=closed&market=egx"),
    ("short_swings_vip_update", "VIP_NOTIFY", "/scanner/backtests?tab=short_swings&view=all&market=egx"),
    ("short_swings_free_teaser", "TELEGRAM_FREE", "/scanner/backtests?tab=short_swings&view=active&market=egx"),
    ("market_buy_hold", "TELEGRAM_FREE", "/reports?market=egx"),
    ("daily_market_outlook_vip", "VIP_NOTIFY", "/reports?market=egx"),
    ("daily_market_outlook_free", "TELEGRAM_FREE", "/reports?market=egx"),
    ("weekly_performance_report", "VIP_NOTIFY", "/reports?market=egx"),
    ("weekly_performance_report_free", "TELEGRAM_FREE", "/reports?market=egx"),
    ("daily_report", "VIP_NOTIFY", "/reports?market=egx"),
    ("scanner_alert", "VIP_NOTIFY", "/scanner/backtests?tab=fast_scanner&view=active&market=egx"),
])
def test_typed_notification_destination_and_no_paid_copy(monkeypatch, service, label, href):
    dispatch = MagicMock(return_value={"status": "completed"})
    monkeypatch.setattr(push, "dispatch_event", dispatch)
    assert push.notify_from_telegram_delivery(object(), "private stock target and price", service, label)["status"] == "completed"
    kwargs = dispatch.call_args.kwargs
    assert kwargs["href"] == href
    assert kwargs["audience"] == ("pro" if label == "VIP_NOTIFY" else "free")
    assert "private stock" not in kwargs["body"]
    assert len(href) < 300 and href.startswith("/") and not href.startswith("//")


DAY = "2026-12-22"
FALLBACK = "/reports?market=egx"
EXACT = f"/reports/{DAY}/market?market=egx"
REPORT = {"session_date": DAY, "kind": "market", "job_run_id": "job-1", "content": "verified market report", "status": "ready", "validation": {"ok": True}}
JOB = {"id": "job-1", "status": "completed", "job_type": "daily_bot", "started_at": DAY + "T10:00:00+00:00",
       "steps": [{"step": "sync_prices", "status": "success"},
                 {"step": "calculate_indicators", "status": "success"},
                 {"step": "refresh_market_status", "status": "success"}]}

def _report_db(report_rows, job_rows):
    db = MagicMock()
    def table(name):
        query = MagicMock()
        for method in ("select", "eq", "limit"):
            getattr(query, method).return_value = query
        query.execute.return_value = SimpleNamespace(data=report_rows if name == "daily_social_reports" else job_rows)
        return query
    db.table.side_effect = table
    return db

def test_ready_exact_report_path_and_fallback(monkeypatch):
    dispatch = MagicMock(return_value={"status": "completed"})
    monkeypatch.setattr(push, "dispatch_event", dispatch)
    push.notify_daily_report(_report_db([REPORT], [JOB]), DAY)
    assert dispatch.call_args.kwargs["href"] == EXACT
    push.notify_daily_report(_report_db([], []), DAY)
    assert dispatch.call_args.kwargs["href"] == FALLBACK

@pytest.mark.parametrize("report,job", [
    ({**REPORT, "content": ""}, JOB),
    (REPORT, {**JOB, "status": "running"}),
    (REPORT, {**JOB, "started_at": "2026-12-21T08:00:00+00:00"}),
    (REPORT, {**JOB, "steps": []}),
    (REPORT, {**JOB, "steps": [*JOB["steps"][:2], {"step": "refresh_market_status", "status": "failed"}]}),
])
def test_daily_report_only_routes_to_verified_current_ready_record(report, job):
    assert push.report_notification_href(_report_db([report], [job]), DAY, "market") == FALLBACK


def test_invalid_report_date_and_dry_run_never_read_db(monkeypatch):
    db = MagicMock()
    assert push.report_notification_href(db, "../admin", "market") == FALLBACK
    db.table.assert_not_called()
    dispatch = MagicMock()
    monkeypatch.setattr(push, "dispatch_event", dispatch)
    assert push.notify_daily_report(db, DAY, dry_run=True)["status"] == "skipped"
    dispatch.assert_not_called()
    db.table.assert_not_called()
