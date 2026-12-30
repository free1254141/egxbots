from unittest.mock import MagicMock

import pytest

from api import artoro_native_push as push


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for k in (
        "ARTORO_ANDROID_PUSH_MODE",
        "ARTORO_ANDROID_PUSH_PACKAGE",
        "ARTORO_PUSH_PILOT_USER_ID",
        "FIREBASE_SERVICE_ACCOUNT_JSON",
    ):
        monkeypatch.delenv(k, raising=False)


OWNER = "e7beb714-5d43-4fea-a710-e116fcb8273f"
OTHER = "f6b42a43-45f1-4219-ba18-b1a3cc70a565"
DEVICE = "a39e26fa-ec9c-47de-bda8-6eac8708580f"
DEVICE_2 = "b49e26fa-ec9c-47de-bda8-6eac8708580g"
TOKEN = "A" * 128
TOKEN_2 = "B" * 128


def owner_mode(monkeypatch):
    monkeypatch.setenv("ARTORO_ANDROID_PUSH_MODE", "owner")
    monkeypatch.setenv("ARTORO_ANDROID_PUSH_PACKAGE", "com.egxbots.artoro.pilot")
    monkeypatch.setenv("ARTORO_PUSH_PILOT_USER_ID", OWNER)


def enabled_mode(monkeypatch):
    monkeypatch.setenv("ARTORO_ANDROID_PUSH_MODE", "enabled")
    monkeypatch.setenv("ARTORO_ANDROID_PUSH_PACKAGE", "com.egxbots.artoro")


def make_db(devices=None, upserted=None):
    devices = devices if devices is not None else [{"id": DEVICE, "user_id": OWNER, "token": TOKEN}]
    upserted = upserted if upserted is not None else [{"device_id": row["id"]} for row in devices]
    db = MagicMock()
    queries = {}
    cached_rows = [
        {"cache_key": f"artoro_push_device_{row['id']}", "payload": {**row, "seen_at": "2026-12-16T15:00:00+00:00"}}
        for row in devices
    ]

    reserved_cache_keys = set()

    def table(name):
        if name in queries:
            return queries[name]
        query = MagicMock(name=name)
        queries[name] = query
        if name == "market_cache":
            def upsert_side_effect(items, **kwargs):
                result = MagicMock()
                result.execute.return_value.data = []
                rows = items if isinstance(items, list) else [items]
                if rows and isinstance(rows[0], dict) and rows[0].get("country") == "ARTORO_PUSH_DELIVERY" and upserted:
                    inserted = []
                    for item in rows:
                        cache_key = item.get("cache_key")
                        if cache_key not in reserved_cache_keys:
                            reserved_cache_keys.add(cache_key)
                            inserted.append({"cache_key": cache_key, "country": item["country"], "payload": item.get("payload")})
                    result.execute.return_value.data = inserted
                return result
            query.upsert.side_effect = upsert_side_effect
            query.delete.return_value.eq.return_value.eq.return_value.execute.return_value = MagicMock()
            listing = query.select.return_value.eq.return_value
            listing.order.return_value.limit.return_value.execute.return_value.data = cached_rows
            listing.gt.return_value.order.return_value.limit.return_value.execute.return_value.data = []
            return query
        if name in {"subscriptions", "subscription_trials"}:
            query.select.return_value.in_.return_value.in_.return_value.execute.return_value.data = []
            query.select.return_value.in_.return_value.gt.return_value.execute.return_value.data = []
            return query
        return query

    db.table.side_effect = table
    return db


def test_off_by_default():
    db = MagicMock()
    assert push.dispatch_event(db, "daily_report", "daily_report:2026-12-14") == {"status": "disabled"}
    assert not db.method_calls


def test_pilot_package_cannot_enable_subscribers(monkeypatch):
    owner_mode(monkeypatch)
    monkeypatch.setenv("ARTORO_ANDROID_PUSH_MODE", "enabled")
    assert push._settings() is None


def test_pilot_automation_never_crosses_accounts(monkeypatch):
    owner_mode(monkeypatch)
    db = MagicMock()
    assert push.dispatch_event(db, "automation", "automation:1", user_id=OTHER) == {"status": "outside_owner_test"}
    assert not db.method_calls


def test_owner_report_targets_owner_and_reserves_once(monkeypatch):
    owner_mode(monkeypatch)
    db = make_db()
    deliver = MagicMock(return_value={"status": "accepted", "error_code": "", "attempts": 1, "message_id": "m1"})
    monkeypatch.setattr(push, "_deliver_with_retry", deliver)
    monkeypatch.setattr(push, "_access_token", lambda *a, **k: "mock")
    result = push.dispatch_event(db, "daily_report", "daily_report:1")
    assert result["accepted"] == 1
    assert result["status"] == "completed"
    cache_query = db.table("market_cache")
    assert cache_query.upsert.called
    assert any(call.kwargs.get("ignore_duplicates") is True for call in cache_query.upsert.call_args_list)
    assert deliver.call_args.args[3] == "com.egxbots.artoro.pilot"

    # Duplicate event was already reserved: no second provider call.
    db2 = make_db(upserted=[])
    monkeypatch.setattr(push, "_settings", lambda: ("com.egxbots.artoro.pilot", OWNER))
    result2 = push.dispatch_event(db2, "daily_report", "daily_report:1")
    assert result2["accepted"] == 0
    assert deliver.call_count == 1


def test_enabled_mode_sends_to_all_linked_devices_and_logs(monkeypatch):
    enabled_mode(monkeypatch)
    devices = [
        {"id": DEVICE, "user_id": OWNER, "token": TOKEN},
        {"id": DEVICE_2, "user_id": OTHER, "token": TOKEN_2},
    ]
    db = make_db(devices)
    deliver = MagicMock(return_value={"status": "accepted", "error_code": "", "attempts": 1, "message_id": "m1"})
    monkeypatch.setattr(push, "_deliver_with_retry", deliver)
    monkeypatch.setattr(push, "_access_token", lambda *a, **k: "mock")
    result = push.dispatch_event(db, "signal", "tg:test:1", audience="all", title="توصيات جديدة", body="نص", href="/scanner/backtests?tab=bots")
    assert result["accepted"] == 2
    cache_query = db.table("market_cache")
    cache_upsert = cache_query.upsert
    assert cache_upsert.called
    payload = cache_upsert.call_args.args[0]["payload"]
    assert payload["status"] == "completed"
    assert payload["accepted"] == 2
    assert payload["devices"] == 2
    assert "token" not in str(payload).lower()


def test_unregistered_device_is_removed_on_rejection(monkeypatch):
    enabled_mode(monkeypatch)
    db = make_db()
    monkeypatch.setattr(push, "_deliver_with_retry", MagicMock(return_value={"status": "unregistered", "error_code": "UNREGISTERED", "attempts": 1, "message_id": None}))
    monkeypatch.setattr(push, "_access_token", lambda *a, **k: "mock")
    result = push.dispatch_event(db, "signal", "tg:test:2", audience="all")
    assert result["failed"] == 1
    payload = db.table("market_cache").upsert.call_args.args[0]["payload"]
    assert payload["results"][0]["failure_code"] == "TOKEN_UNREGISTERED"
    cache_query = db.table("market_cache")
    assert cache_query.delete.called


def test_payload_contains_only_generic_notification_content():
    event = "automation:abc"
    payload = push._payload(TOKEN, "automation", event, "com.egxbots.artoro.pilot")["message"]
    assert payload["notification"]["title"].startswith("ARTORO")
    assert payload["data"]["kind"] == "automation"
    assert payload["data"]["event"] == event
    assert payload["data"]["href"] == "/"
    assert payload["data"]["title"]
    assert payload["data"]["body"]
    assert payload["android"]["notification"]["visibility"] == "PRIVATE"
    assert payload["android"]["notification"]["click_action"] == "com.egxbots.artoro.PUSH_OPEN"
    assert payload["android"]["restricted_package_name"] == "com.egxbots.artoro.pilot"
    assert TOKEN not in str(payload["notification"])


def test_telegram_delivery_maps_to_app_audience_and_generic_copy(monkeypatch):
    enabled_mode(monkeypatch)
    captured = []
    monkeypatch.setattr(push, "dispatch_event", lambda *a, **k: captured.append((a, k)) or {"status": "completed"})
    db = MagicMock()
    assert push.notify_from_telegram_delivery(db, "secret paid body", "daily_recommendations", "VIP_NOTIFY")["status"] == "completed"
    args, kwargs = captured[-1]
    assert kwargs["audience"] == "pro"
    assert args[1] == "signal"
    assert kwargs["subkind"] == "recommendation_new"
    assert "secret paid body" not in kwargs["body"]
    assert kwargs["href"] == "/scanner/backtests?tab=bots"
    push.notify_from_telegram_delivery(db, "free", "recommendation_exit", "TELEGRAM_FREE")
    assert captured[-1][1]["audience"] == "free"
    # Internal ops messages never become user notifications.
    before = len(captured)
    assert push.notify_from_telegram_delivery(db, "ops", "daily_job_report", "VIP_NOTIFY")["status"] == "skipped"
    assert len(captured) == before


def test_free_and_pro_audiences_filter_devices(monkeypatch):
    enabled_mode(monkeypatch)
    db = make_db(devices=[
        {"id": DEVICE, "user_id": OWNER, "token": TOKEN},
        {"id": DEVICE_2, "user_id": OTHER, "token": TOKEN_2},
    ])
    monkeypatch.setattr(push, "_pro_user_ids", lambda _db, _users: {OWNER})
    pro = list(push._candidate_rows(db, "pro", None))
    free = list(push._candidate_rows(db, "free", None))
    assert [row["id"] for row in pro] == [DEVICE]
    assert [row["id"] for row in free] == [DEVICE_2]


def test_automation_device_respects_owner_and_enabled_modes(monkeypatch):
    db = make_db(devices=[
        {"id": DEVICE, "user_id": OWNER, "token": TOKEN},
        {"id": DEVICE_2, "user_id": OTHER, "token": TOKEN_2},
    ])
    monkeypatch.setattr(push, "_database", lambda: db)
    enabled_mode(monkeypatch)
    assert push.automation_device(OTHER) is True
    owner_mode(monkeypatch)
    assert push.automation_device(OTHER) is False
    assert push.automation_device(OWNER) is True


@pytest.mark.parametrize("service,event,view", [
    ("scanner_alert", "فتح صفقة لحظية جديدة", "active"),
    ("scanner_alert_entry", "فتح صفقة لحظية جديدة", "active"),
    ("scanner_alert_cancelled", "إلغاء أهلية الدخول", "closed"),
    ("scanner_alert_protection_exit", "إغلاق وقائي", "closed"),
    ("scanner_alert_target_exit", "إغلاق إشارة لحظية", "closed"),
    ("scanner_alert_target_promotion", "تحقيق هدف فني", "closed"),
    ("scanner_alert_stop_exit", "تفعيل وقف الخسارة", "closed"),
    ("scanner_alert_exit", "إغلاق إشارة لحظية", "closed"),
    ("scanner_alert_unrecognized", "تحديث الرصد اللحظي", "all"),
])
def test_scanner_lifecycle_type_not_message_keywords(monkeypatch, service, event, view):
    enabled_mode(monkeypatch)
    db = make_db()
    monkeypatch.setattr(push, "_pro_user_ids", lambda _db, _users: {OWNER})
    monkeypatch.setattr(push, "_access_token", lambda *a, **kw: "mock")
    deliver = MagicMock(return_value={"status":"accepted","error_code":"","attempts":1,"message_id":"m1"})
    monkeypatch.setattr(push, "_deliver_with_retry", deliver)
    # Both an entry and a closure may include every one of these terms.
    msg = "<b>#CIRA</b> الهدف الأول: 40.09 وقف الخسارة: 37.21؛ #TALM خروج آمن وتحقيق المستهدف"
    result = push.notify_from_telegram_delivery(db, msg, service, "VIP_NOTIFY")
    assert result["status"] == "completed"
    args = deliver.call_args.args
    payload = push._payload(TOKEN, args[1], args[2], args[3], **args[4])["message"]
    inbox = db.table("user_notifications").upsert.call_args.args[0][0]
    assert payload["data"]["title"] == inbox["title"] == f"CIRA، TALM — {event}"
    assert payload["data"]["body"] == inbox["body"]
    assert payload["notification"]["title"] == "ARTORO | " + inbox["title"]
    assert payload["data"]["href"] == inbox["href"] == f"/scanner/backtests?tab=fast_scanner&view={view}&market=egx"
    assert "40.09" not in inbox["body"] and "37.21" not in inbox["body"]
    if view == "active":
        assert "ليست تنفيذًا فعليًا" in inbox["body"]
    # Replayed identical event cannot send twice.
    push.notify_from_telegram_delivery(db, msg, service, "VIP_NOTIFY")
    assert deliver.call_count == 1


@pytest.mark.parametrize("legacy,new", [
    ("scanner_alert", "scanner_alert_entry"),
    ("scanner_alert", "scanner_alert_cancelled"),
    ("scanner_alert_exit", "scanner_alert_protection_exit"),
    ("scanner_alert_exit", "scanner_alert_target_exit"),
    ("scanner_alert_exit", "scanner_alert_target_promotion"),
    ("scanner_alert_exit", "scanner_alert_stop_exit"),
])
def test_typed_scanner_copy_preserves_existing_reservation_key(monkeypatch, legacy, new):
    dispatch = MagicMock(return_value={"status": "completed"})
    monkeypatch.setattr(push, "dispatch_event", dispatch)
    for service in (legacy, new):
        push.notify_from_telegram_delivery(object(), "#TALM وقف الخسارة", service, "VIP_NOTIFY")
    assert dispatch.call_args_list[0].args[2] == dispatch.call_args_list[1].args[2]
