import base64
import hashlib
import hmac
import json
import time
from contextlib import closing
from types import SimpleNamespace

from fastapi import FastAPI
import httpx
from sniffio import current_async_library_cvar

import api.marketing_lifecycle as ml
import api.routers.marketing as marketing_router


class _OfflineClient:
    def __init__(self, app):
        self.transport = httpx.ASGITransport(app=app)

    def request(self, method, url, *, follow_redirects=False, **kwargs):
        assert not follow_redirects, "Offline requests only test the first response"
        http_request = httpx.Request(method, httpx.URL("https://egxbots.com").join(url), **kwargs)

        async def send():
            response = await self.transport.handle_async_request(http_request)
            await response.aread()
            return response

        # The mocked ASGI handlers complete inline, including on Windows where
        # creating an asyncio loop would allocate a loopback socket.
        token = current_async_library_cvar.set("asyncio")
        try:
            with closing(send()) as request:
                try:
                    request.send(None)
                except StopIteration as finished:
                    return finished.value
        finally:
            current_async_library_cvar.reset(token)
        raise AssertionError("Offline request suspended")

    def get(self, url, **kwargs):
        return self.request("GET", url, **kwargs)

    def post(self, url, **kwargs):
        return self.request("POST", url, **kwargs)


def _build_client(monkeypatch, fake_supabase=None):
    app = FastAPI()
    app.include_router(marketing_router.router)
    monkeypatch.setattr(marketing_router, "_get_supabase", lambda: fake_supabase)
    return _OfflineClient(app)


def _sign_svix(body: str, svix_id: str, ts: str, secret: str) -> str:
    raw = base64.b64decode(secret[6:] if secret.startswith("whsec_") else secret)
    digest = hmac.new(raw, f"{svix_id}.{ts}.{body}".encode("utf-8"), hashlib.sha256).digest()
    return "v1," + base64.b64encode(digest).decode("ascii")


class _FakeQuery:
    def __init__(self, table_name, state):
        self.table_name = table_name
        self.state = state
        self.filters = {}

    def select(self, *_args, **_kwargs):
        return self

    def eq(self, column, value):
        self.filters[column] = value
        return self

    def order(self, *_args, **_kwargs):
        return self

    def limit(self, *_args, **_kwargs):
        return self

    def insert(self, payload):
        if payload.get("id") and any(row.get("id") == payload["id"] for _, row in self.state["inserted"]):
            raise RuntimeError("23505 duplicate key")
        self.state["inserted"].append((self.table_name, payload))
        return self

    def upsert(self, payload, on_conflict=None):
        self.state["upserted"].append((self.table_name, payload, on_conflict))
        return self

    def execute(self):
        if self.table_name == "marketing_message_log":
            return SimpleNamespace(data=[
                row for row in self.state.get("log_rows", [])
                if all(row.get(key) == value for key, value in self.filters.items())
            ])
        return SimpleNamespace(data=[])


class _FakeSupabase:
    def __init__(self, log_rows=None):
        self.state = {
            "log_rows": log_rows or [],
            "inserted": [],
            "upserted": [],
        }

    def table(self, name):
        return _FakeQuery(name, self.state)


def test_resend_webhook_status_reports_configuration(monkeypatch):
    secret = "whsec_dGVzdHNlY3JldDEyMzQ1Njc4OTA="
    monkeypatch.setenv("RESEND_WEBHOOK_SECRET", secret)
    client = _build_client(monkeypatch)

    res = client.get("/marketing/resend-webhook")
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert body["configured"] is True
    assert body["backend"] == "huggingface"


def test_resend_webhook_rejects_missing_signature(monkeypatch):
    monkeypatch.setenv("RESEND_WEBHOOK_SECRET", "whsec_dGVzdHNlY3JldDEyMzQ1Njc4OTA=")
    client = _build_client(monkeypatch, _FakeSupabase())

    res = client.post("/marketing/resend-webhook", content=json.dumps({"type": "email.opened"}))
    assert res.status_code == 401


def test_resend_webhook_tracks_signed_opened_event(monkeypatch):
    secret = "whsec_dGVzdHNlY3JldDEyMzQ1Njc4OTA="
    monkeypatch.setenv("RESEND_WEBHOOK_SECRET", secret)
    fake_db = _FakeSupabase(
        log_rows=[{"id": "log-uuid-1", "user_id": "user-uuid-1", "message_type": "founders_offer",
                   "provider_message_id": "resend-msg-123"}]
    )
    client = _build_client(monkeypatch, fake_db)

    payload = json.dumps({"type": "email.opened", "data": {"email_id": "resend-msg-123", "to": ["trader@example.com"]}})
    svix_id = "msg_test_123"
    svix_ts = str(int(time.time()))
    svix_sig = _sign_svix(payload, svix_id, svix_ts, secret)

    res = client.post(
        "/marketing/resend-webhook",
        content=payload,
        headers={"svix-id": svix_id, "svix-timestamp": svix_ts, "svix-signature": svix_sig},
    )
    assert res.status_code == 200
    assert res.json() == {"ok": True, "tracked": "opened"}
    assert len(fake_db.state["inserted"]) == 1
    table, row = fake_db.state["inserted"][0]
    assert table == "marketing_events"
    assert row["event_type"] == "opened"
    assert row["campaign"] == "founders_offer"
    assert row["provider_message_id"] == "resend-msg-123"
    assert row["user_id"] == "user-uuid-1"
    assert row["svix_id"] == svix_id


def test_webhook_does_not_attribute_unknown_provider_message_by_email(monkeypatch):
    secret = "whsec_dGVzdHNlY3JldDEyMzQ1Njc4OTA="
    monkeypatch.setenv("RESEND_WEBHOOK_SECRET", secret)
    fake_db = _FakeSupabase(log_rows=[{
        "id": "log-uuid-1", "user_id": "user-uuid-1", "message_type": "trial_welcome",
        "email": "trader@example.com", "provider_message_id": "other-email",
    }])
    client = _build_client(monkeypatch, fake_db)
    payload = json.dumps({"type": "email.clicked", "data": {"email_id": "unknown", "to": ["trader@example.com"]}})
    timestamp = str(int(time.time()))
    response = client.post("/marketing/resend-webhook", content=payload, headers={
        "svix-id": "unknown-id", "svix-timestamp": timestamp,
        "svix-signature": _sign_svix(payload, "unknown-id", timestamp, secret),
    })
    assert response.status_code == 200
    _, event = fake_db.state["inserted"][0]
    assert event["campaign"] == "email_campaign"
    assert event["message_id"] is None and event["user_id"] is None


def test_marketing_click_signed_redirect_records_unique_event(monkeypatch):
    msg_uuid = "11111111-1111-1111-1111-111111111111"
    fake_db = _FakeSupabase(log_rows=[{
        "id": msg_uuid, "channel": "email", "user_id": "user-uuid-2", "message_type": "trial_expiring",
    }])
    client = _build_client(monkeypatch, fake_db)
    target = "/pricing?plan=chat_only&months=1&from=trial_expiring"
    link = ml.build_tracked_url(target, "email", "trial_expiring", msg_uuid)
    for _ in range(2):
        res = client.get(link, follow_redirects=False)
        assert res.status_code == 302
        assert res.headers["location"].endswith(target)
        assert res.headers["cache-control"] == "private, no-store, max-age=0"
    assert len(fake_db.state["inserted"]) == 1
    _, event = fake_db.state["inserted"][0]
    assert event["event_type"] == "clicked"
    assert event["user_id"] == "user-uuid-2"
    assert event["message_id"] == msg_uuid

    mismatched_link = ml.build_tracked_url(target, "email", "trial_day1", msg_uuid)
    assert client.get(mismatched_link, follow_redirects=False).headers["location"].endswith(target)
    assert len(fake_db.state["inserted"]) == 1


def test_marketing_click_rejects_bad_signature(monkeypatch):
    fake_db = _FakeSupabase()
    client = _build_client(monkeypatch, fake_db)

    res = client.get(
        "/marketing/click",
        params={"ch": "email", "c": "promo", "to": "https://evil.example", "sig": "bad"},
        follow_redirects=False,
    )
    assert res.status_code == 302
    assert res.headers["location"] == "https://egxbots.com/"
    assert fake_db.state["inserted"] == []


def test_marketing_unsubscribe_upserts_and_renders_html(monkeypatch):
    fake_db = _FakeSupabase()
    client = _build_client(monkeypatch, fake_db)

    token = ml.generate_unsub_token("user-uuid-3", "user@example.com")
    res = client.get(
        "/marketing/unsubscribe",
        params={"uid": "user-uuid-3", "email": "user@example.com", "token": token},
    )
    assert res.status_code == 200
    assert "text/html" in res.headers["content-type"]
    assert "user@example.com" in res.text
    assert len(fake_db.state["upserted"]) == 1
    table, row, on_conflict = fake_db.state["upserted"][0]
    assert table == "marketing_preferences"
    assert row["user_id"] == "user-uuid-3"
    assert row["unsubscribed_all"] is True
    assert on_conflict == "user_id"


def test_resend_webhook_rejects_nan_timestamp(monkeypatch):
    secret = "whsec_dGVzdHNlY3JldDEyMzQ1Njc4OTA="
    monkeypatch.setenv("RESEND_WEBHOOK_SECRET", secret)
    client = _build_client(monkeypatch, _FakeSupabase())

    payload = json.dumps({"type": "email.opened", "data": {"email_id": "id-1"}})
    svix_id = "msg_nan"
    svix_sig = _sign_svix(payload, svix_id, "nan", secret)

    res = client.post(
        "/marketing/resend-webhook",
        content=payload,
        headers={"svix-id": svix_id, "svix-timestamp": "nan", "svix-signature": svix_sig},
    )
    assert res.status_code == 401


def test_get_supabase_returns_none_when_proxy_uninitialized(monkeypatch):
    app = FastAPI()
    app.include_router(marketing_router.router)

    class _EmptyProxy:
        def __bool__(self):
            return False

    monkeypatch.setattr(marketing_router.stock_ai, "supabase", _EmptyProxy())
    monkeypatch.setattr(marketing_router.stock_ai, "_init_supabase", lambda: None)

    assert marketing_router._get_supabase() is None

    secret = "whsec_dGVzdHNlY3JldDEyMzQ1Njc4OTA="
    monkeypatch.setenv("RESEND_WEBHOOK_SECRET", secret)
    payload = json.dumps({"type": "email.opened", "data": {"email_id": "id-1"}})
    svix_id = "msg_503"
    svix_ts = str(int(time.time()))
    svix_sig = _sign_svix(payload, svix_id, svix_ts, secret)

    client = _OfflineClient(app)
    res = client.post(
        "/marketing/resend-webhook",
        content=payload,
        headers={"svix-id": svix_id, "svix-timestamp": svix_ts, "svix-signature": svix_sig},
    )
    assert res.status_code == 503

