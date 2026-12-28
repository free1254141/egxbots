"""Strict owned pricing regression: no provider or payment calls."""
from starlette.requests import Request
from unittest.mock import Mock
import json
import pytest
import api.routers.offload_user as routes
import api.easykash_payments as payments


def request(strict=True, owner=None):
    headers = [(b"x-egxbots-config-owner", owner.encode())] if owner else []
    return Request({"type":"http", "method":"GET", "path":"/api/payment/easykash/config",
                    "query_string":b"require_auth=1" if strict else b"", "headers":headers})


@pytest.fixture
def fake(monkeypatch):
    config = Mock(side_effect=lambda user_id: {"enabled":True,"fixture_user":user_id})
    monkeypatch.setattr(payments,"payment_config",config)
    monkeypatch.setattr(routes,"_get_founders_offer_status",lambda: {})
    monkeypatch.setattr(routes,"_apply_founders_offer",lambda payload, status: payload)
    return config


@pytest.mark.parametrize("viewer",[{}, {"authenticated":False}, {"authenticated":True,"user_id":None}])
def test_strict_missing_or_invalid_verified_viewer_rejected(monkeypatch, fake, viewer):
    monkeypatch.setattr(routes,"resolve_verified_viewer",lambda req: viewer)
    res=routes.get_payment_config_auth(request())
    assert res.status_code==401
    assert "private" in res.headers["cache-control"]
    fake.assert_not_called()


def test_strict_matching_verified_owner(monkeypatch,fake):
    monkeypatch.setattr(routes,"resolve_verified_viewer",lambda req: {"authenticated":True,"user_id":"user-a"})
    res=routes.get_payment_config_auth(request(owner="user-a"))
    assert res.status_code==200
    assert json.loads(res.body)["fixture_user"]=="user-a"
    fake.assert_called_once_with(user_id="user-a")


def test_strict_mismatch_never_returns_other_account_price(monkeypatch,fake):
    monkeypatch.setattr(routes,"resolve_verified_viewer",lambda req: {"authenticated":True,"user_id":"user-b"})
    res=routes.get_payment_config_auth(request(owner="user-a"))
    assert res.status_code==403
    fake.assert_not_called()


def test_legacy_config_retains_anonymous_behaviour(monkeypatch,fake):
    monkeypatch.setattr(routes,"resolve_verified_viewer",lambda req: {"authenticated":False})
    res=routes.get_payment_config_auth(request(strict=False))
    assert res.status_code==200
    fake.assert_called_once_with(user_id=None)
