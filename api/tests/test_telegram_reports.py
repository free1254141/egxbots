from unittest.mock import MagicMock, patch

from api.telegram_reports import save_telegram_report
from api.artoro_native_push import notify_from_telegram_delivery


def test_save_upserts_ready_report():
    db = MagicMock()
    with patch("api.cache_invalidation.invalidate_cache_tags"):
        assert save_telegram_report(db, "outlook", "2026-12-23", "نظرة السوق") is True
    payload = db.table.return_value.upsert.call_args.args[0]
    assert payload["kind"] == "outlook" and payload["status"] == "ready"
    assert payload["validation"]["ok"] is True and payload["job_run_id"] is None


def test_save_rejects_unknown_kind_and_bad_date():
    db = MagicMock()
    assert save_telegram_report(db, "market", "2026-12-23", "x") is False
    assert save_telegram_report(db, "weekly", "23-12-2026", "x") is False
    db.table.assert_not_called()


def _href(service, message):
    with patch("api.artoro_native_push.dispatch_event", return_value={"status": "ok"}) as dispatch, \
         patch("api.artoro_native_push.report_notification_href", side_effect=lambda db, day, kind: f"/reports/{day}/{kind}?market=egx"):
        notify_from_telegram_delivery(MagicMock(), message, service, "VIP_NOTIFY")
    return dispatch.call_args.kwargs["href"]


def test_notification_hrefs_open_report_pages():
    assert _href("daily_market_outlook_vip", "نظرة السوق").endswith("/outlook?market=egx")
    assert _href("market_buy_hold", "امتناع — 2026-12-23") == "/reports/2026-12-23/no_buy?market=egx"
    weekly = "الفترة: من 2026-12-16 إلى 2026-12-23 الصفقات المغلقة: 3"
    assert _href("weekly_performance_report", weekly) == "/reports/2026-12-23/weekly?market=egx"
