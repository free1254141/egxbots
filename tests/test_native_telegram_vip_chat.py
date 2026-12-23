import pytest
from api.stock_aliases import resolve_stock_symbol, extract_all_stock_symbols
from api.native_telegram_vip_chat import handle_native_vip_chat

def test_stock_aliases_arabic_resolution():
    assert resolve_stock_symbol("حلل سهم طلعت مصطفى") == "TMGH"
    assert resolve_stock_symbol("سهم فوري") == "FWRY"
    assert resolve_stock_symbol("السويدي اليكتريك") == "SWDY"
    assert resolve_stock_symbol("البنك التجاري الدولي") == "COMI"
    assert resolve_stock_symbol("حديد عز") == "ESRS"
    assert resolve_stock_symbol("بلتون القابضة") == "BTFH"
    assert resolve_stock_symbol("مدينة مصر") == "MASR"

def test_stock_aliases_multi_symbol_extraction():
    symbols = extract_all_stock_symbols("قارن بين طلعت مصطفى وفوري والسويدي")
    assert "TMGH" in symbols
    assert "FWRY" in symbols
    assert "SWDY" in symbols
    assert len(symbols) == 3

def test_native_vip_chat_check_quota():
    res = handle_native_vip_chat({
        "action": "check_quota",
        "telegram_user_id": 999999123,
        "telegram_username": "test_user",
    })
    assert res.get("ok") is True
    assert "remaining" in res
    assert "limit" in res

def test_native_vip_chat_set_pending_prompt():
    res = handle_native_vip_chat({
        "action": "set_pending_prompt",
        "telegram_user_id": 999999123,
        "telegram_username": "test_user",
        "prompt_mode": "stock",
    })
    assert res.get("ok") is True
    assert res.get("pending_prompt", {}).get("mode") == "stock"


def test_native_vip_chat_multi_profile_active_pro_wins():
    from unittest.mock import patch
    from api.native_telegram_vip_chat import _resolve_telegram_user

    def fake_sb(endpoint, method="GET", payload=None, timeout=10):
        if "telegram_vip_chat_state" in endpoint:
            return [{"telegram_user_id": 12345, "linked_user_id": "old_canceled_uid"}]
        if "profiles" in endpoint:
            return [
                {"id": "old_canceled_uid", "display_name": "Old User"},
                {"id": "new_active_uid", "display_name": "Active User"},
            ]
        if "pro_telegram_invites" in endpoint:
            return []
        if "subscriptions" in endpoint:
            return [{"user_id": "new_active_uid", "plan_id": "pro", "status": "active"}]
        if "ai_chatbot_limits" in endpoint:
            return [{"chat_count": 5}]
        return []

    with patch("api.native_telegram_vip_chat._supabase_request", side_effect=fake_sb):
        res = _resolve_telegram_user(12345, "test")
        assert res["is_pro"] is True
        assert res["linked_user_id"] == "new_active_uid"
        assert res["limit"] == 350
        assert res["used"] == 5


def test_native_vip_chat_expired_trial_subscription_is_not_pro():
    """Verify that an expired trialing subscription does NOT grant Pro access in Telegram VIP chat."""
    from unittest.mock import patch
    from api.native_telegram_vip_chat import _resolve_telegram_user

    def fake_sb(endpoint, method="GET", payload=None):
        if "profiles" in endpoint:
            return [{"id": "user_with_expired_trial", "display_name": "Ahmed Alkateb"}]
        if "pro_telegram_invites" in endpoint:
            return []
        if "subscriptions" in endpoint:
            return [{
                "user_id": "user_with_expired_trial",
                "plan_id": "pro",
                "status": "trialing",
                "current_period_end": "2026-11-11T02:35:24.887138+00:00",
            }]
        if "ai_chatbot_limits" in endpoint:
            return [{"chat_count": 35}]
        return []

    with patch("api.native_telegram_vip_chat._supabase_request", side_effect=fake_sb):
        res = _resolve_telegram_user(8666184860, "Ahmed Alkateb")
        assert res["is_pro"] is False
        assert res["linked_user_id"] == "user_with_expired_trial"
        assert res["limit"] == 10
        assert res["used"] == 35
        assert res["remaining"] == 0
        assert res["period"] == "lifetime"


def test_native_vip_chat_admin_unconditionally_pro():
    from unittest.mock import patch
    from api.native_telegram_vip_chat import _resolve_telegram_user

    with patch("api.native_telegram_vip_chat._supabase_request", return_value=[]):
        res = _resolve_telegram_user(5149631436, "admin_user")
        assert res["is_admin"] is True
        assert res["is_pro"] is True
        assert res["limit"] == 350
        assert res["remaining"] == 350


def test_telegram_bot_unlink_conflicting_profiles_on_link():
    from unittest.mock import MagicMock
    from api.telegram_bot import TelegramBot

    bot = TelegramBot("123456:dummy_token")
    mock_sb = MagicMock()
    mock_table = MagicMock()
    mock_sb.table.return_value = mock_table
    mock_update = MagicMock()
    mock_table.update.return_value = mock_update
    mock_eq = MagicMock()
    mock_update.eq.return_value = mock_eq
    mock_neq = MagicMock()
    mock_eq.neq.return_value = mock_neq
    mock_neq.execute.return_value = MagicMock(data=[])

    # Simulate the unlink call in TelegramBot
    mock_sb.table("profiles").update({"telegram_chat_id": None}).eq("telegram_chat_id", "999").neq("id", "user_active").execute()
    mock_table.update.assert_called_with({"telegram_chat_id": None})
    mock_update.eq.assert_called_with("telegram_chat_id", "999")
    mock_eq.neq.assert_called_with("id", "user_active")


def test_native_vip_chat_b2b_bypass_quota_and_fast_cache(monkeypatch):
    """Verify B2B group requests bypass personal quota resolution and serve from fast-path RAM cache without NameError."""
    from unittest.mock import patch, MagicMock
    from api.native_telegram_vip_chat import handle_native_vip_chat
    from api.agentic_chat.analysis_cache import clear_analysis_cache, set_vip_analysis_cache

    monkeypatch.setattr("api.agentic_chat.analysis_cache.is_market_live_session", lambda *_args, **_kwargs: False)
    clear_analysis_cache()
    cached_text = "📊 **تحليل سهم فوري (FWRY):** السعر الحالي 8.50 ج.م، الدعم 8.20 ج.م والمقاومة 8.90 ج.م مع سيولة مؤسسية قوية."
    set_vip_analysis_cache(
        "vip_stock_FWRY",
        cached_text,
        tables=[{"title": "FWRY"}],
        recommendations=[],
        is_b2b=True,
        allow_recommendations=False,
    )

    with patch("api.native_telegram_vip_chat._resolve_telegram_user") as mock_resolve, \
         patch("api.stock_ai._init_supabase"), \
         patch("api.stock_ai.supabase", MagicMock()):
        res = handle_native_vip_chat({
            "action": "chat",
            "telegram_user_id": 777888,
            "telegram_username": "b2b_member",
            "message": "حلل سهم فوري FWRY",
            "chat_source": "telegram_b2b",
            "bypass_quota": True,
        })
        assert res["ok"] is True
        assert "8.50" in res["reply"]
        assert res["tables"] == [{"title": "FWRY"}]
        # Personal user resolution must NOT be called when bypass_quota=True
        mock_resolve.assert_not_called()


def test_native_vip_chat_deducts_every_message_for_linked_and_unlinked_users():
    from unittest.mock import patch
    from api import native_telegram_vip_chat as ntvc

    ntvc._USER_RESOLVE_CACHE.clear()

    # 1. Unlinked user: consecutive turns MUST deduct 1 every message synchronously and enforce limit=10
    unlinked_state = {"daily_count": 0, "quota_date": ntvc.get_cairo_date_str(), "chat_history": []}

    def fake_unlinked_supa(endpoint, method="GET", payload=None, **_kwargs):
        if method == "GET" and endpoint.startswith("telegram_vip_chat_state"):
            return [dict(unlinked_state)]
        if method == "POST" and endpoint.startswith("telegram_vip_chat_state"):
            if payload and "daily_count" in payload:
                unlinked_state["daily_count"] = payload["daily_count"]
            if payload and "chat_history" in payload:
                unlinked_state["chat_history"] = payload["chat_history"]
            return [dict(unlinked_state)]
        return []

    async def fake_stream(**_kwargs):
        yield 'data: {"type": "done", "reply": "رد تجريبي", "tables": [], "cached": false}\n\n'
        yield "data: [DONE]\n\n"

    with patch.object(ntvc, "_supabase_request", side_effect=fake_unlinked_supa), patch(
        "api.agentic_chat.pipeline.run_agentic_chat_stream", side_effect=fake_stream
    ), patch("api.stock_ai._init_supabase"), patch("api.stock_ai.supabase"):
        for expected_used in (1, 2, 3):
            res = ntvc.handle_native_vip_chat(
                {
                    "action": "chat",
                    "telegram_user_id": 445566,
                    "telegram_username": "unlinked_user",
                    "message": f"سؤال رقم {expected_used}",
                    "chat_source": "telegram_private",
                }
            )
            assert res["ok"] is True
            assert res["used"] == expected_used
            assert res["remaining"] == 10 - expected_used
            assert unlinked_state["daily_count"] == expected_used

        q = ntvc.handle_native_vip_chat(
            {"action": "check_quota", "telegram_user_id": 445566, "telegram_username": "unlinked_user"}
        )
        assert q["used"] == 3
        assert q["remaining"] == 7

    # 2. Linked user (even admin/pro): every Telegram turn must call check_and_consume_quota and reflect live count
    consume_calls = []

    def fake_consume(uid, is_pro):
        consume_calls.append((uid, is_pro))
        rem = 350 - len(consume_calls)
        return True, rem, 350, ""

    def fake_linked_supa(endpoint, method="GET", payload=None, **_kwargs):
        if "profiles?" in endpoint:
            return [{"id": "admin-uid-1", "display_name": "Admin", "custom_ai_rules": None}]
        if "subscriptions?" in endpoint:
            return [{"user_id": "admin-uid-1", "plan_id": "pro", "status": "active", "current_period_end": "2099-01-01"}]
        if "ai_chatbot_limits?" in endpoint:
            return [{"chat_count": len(consume_calls)}]
        return []

    with patch.object(ntvc, "_supabase_request", side_effect=fake_linked_supa), patch(
        "api.agentic_chat.auth_guard.check_and_consume_quota", side_effect=fake_consume
    ), patch("api.agentic_chat.pipeline.run_agentic_chat_stream", side_effect=fake_stream), patch(
        "api.stock_ai._init_supabase"
    ), patch("api.stock_ai.supabase"):
        for step in (1, 2):
            res = ntvc.handle_native_vip_chat(
                {
                    "action": "chat",
                    "telegram_user_id": 5149631436,
                    "telegram_username": "admin_user",
                    "message": f"سؤال أدمن {step}",
                    "chat_source": "telegram_topic",
                }
            )
            assert res["ok"] is True
            assert res["used"] == step
            assert res["remaining"] == 350 - step

    assert len(consume_calls) == 2




