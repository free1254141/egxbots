"""Regression tests for the production log errors fixed on 2026-12-20."""

import io
import json
import urllib.error
from pathlib import Path
from unittest.mock import patch

import api.corporate_actions_engine as corporate_actions
import api.marketing_lifecycle as marketing
from api import scheduled_automations_worker as worker


def test_market_cache_upsert_uses_full_primary_key():
    source = Path(worker.__file__).read_text(encoding="utf-8")
    assert "market_cache?on_conflict=cache_key,country" in source
    assert "market_cache?on_conflict=cache_key\"" not in source


def test_supabase_http_error_logs_body_without_query_values(caplog):
    body = json.dumps(
        {"code": "42P10", "message": "no unique constraint matching on_conflict"}
    ).encode("utf-8")
    error = urllib.error.HTTPError(
        "https://example.supabase.co/rest/v1/market_cache",
        400,
        "Bad Request",
        hdrs=None,
        fp=io.BytesIO(body),
    )

    with patch.object(worker.urllib.request, "urlopen", side_effect=error):
        result = worker._execute_supabase_rest_request(
            "https://example.supabase.co",
            "test-key",
            "market_cache?on_conflict=cache_key&user_id=private-value",
            method="POST",
            payload={"cache_key": "x", "country": "Egypt"},
        )

    assert result is None
    assert "HTTP 400" in caplog.text
    assert "no unique constraint matching on_conflict" in caplog.text
    assert "private-value" not in caplog.text


def test_telegram_403_is_terminal_and_does_not_log_chat_id(monkeypatch, capsys):
    body = json.dumps(
        {
            "ok": False,
            "error_code": 403,
            "description": "Forbidden: bot was blocked by the user",
        }
    ).encode("utf-8")
    error = urllib.error.HTTPError(
        "https://relay.example.test/botredacted/sendMessage",
        403,
        "Forbidden",
        hdrs=None,
        fp=io.BytesIO(body),
    )
    monkeypatch.setenv("ARTORO_AI_BOT", "test-token")
    monkeypatch.setenv("TELEGRAM_RELAY_URL", "https://relay.example.test")

    with patch.object(marketing.urllib.request, "urlopen", side_effect=error) as urlopen:
        sent = marketing._send_telegram_onboarding_nudge(123456789, "hello")

    assert sent is False
    assert urlopen.call_count == 1
    output = capsys.readouterr().out
    assert "bot was blocked by the user" in output
    assert "123456789" not in output


def test_saudi_corporate_actions_repair_uses_env_token_without_logging_it(monkeypatch, capsys):
    class Response:
        status = 201

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setenv("SAUDI_SUPABASE_ACCESS_TOKEN", "sbp_test_secret")
    monkeypatch.setenv(
        "SAUDI_SUPABASE_URL", "https://ughyugwlqbdxibklcddv.supabase.co"
    )
    monkeypatch.setattr(
        corporate_actions, "_SAUDI_CORPORATE_ACTIONS_REPAIR_ATTEMPTED", False
    )

    with patch.object(
        corporate_actions.urllib.request, "urlopen", return_value=Response()
    ) as urlopen:
        repaired = corporate_actions._repair_saudi_corporate_actions_table()

    assert repaired is True
    request = urlopen.call_args.args[0]
    assert request.full_url.endswith(
        "/v1/projects/ughyugwlqbdxibklcddv/database/migrations"
    )
    assert request.headers["Authorization"] == "Bearer sbp_test_secret"
    assert "sbp_test_secret" not in capsys.readouterr().out
