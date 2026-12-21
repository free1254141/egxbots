"""Regression: «عدّل متوسط X لـ Y» edits the saved position (not DCA), and
every successful portfolio write gets a deterministic confirmation."""
from api.agentic_chat.pipeline import (
    _graceful_fallback_reply,
    _portfolio_write_confirmation,
    _prepend_portfolio_confirmation,
)
from api.agentic_chat import prompts


def test_prompt_splits_average_edit_from_dca():
    text = prompts.__dict__.get("SYSTEM_PROMPT") or ""
    if not text:
        import inspect
        text = inspect.getsource(prompts)
    assert 'manage_portfolio(operation="update"' in text
    assert "ليس تبريداً" in text


def test_update_confirmation_old_to_new():
    payload = {
        "status": "success", "operation": "update", "symbol": "AALR",
        "currency": "ج.م",
        "trade_summary": {"action": "update", "symbol": "AALR",
                          "old_quantity": 1000, "new_quantity": 1000,
                          "old_avg_price": 2.4, "new_avg_price": 1.8},
    }
    confirmation = _portfolio_write_confirmation([payload])
    assert "AALR" in confirmation and "2.4" in confirmation and "1.8" in confirmation
    # Prepended even when the model produced only a generic disclaimer.
    reply = _prepend_portfolio_confirmation("تنويه عام.", [payload])
    assert reply.startswith("✅") and "تنويه عام." in reply
    # Fallback (synthesis failure) returns the confirmation, not an apology.
    assert _graceful_fallback_reply([payload]) == confirmation


def test_all_write_ops_confirm_and_view_does_not():
    payloads = [
        {"status": "success", "operation": "view"},
        {"status": "success", "operation": "buy", "symbol": "COMI", "currency": "ج.م",
         "trade_summary": {"quantity": 5, "execution_price": 100,
                           "new_quantity": 15, "new_avg_price": 100}},
        {"status": "success", "operation": "sell", "symbol": "ABUK",
         "trade_summary": {"sold_quantity": 70, "remaining_quantity": 175}},
        {"status": "success", "operation": "remove", "symbol": "COMI"},
        {"status": "success", "operation": "add_cash",
         "cash_before": 1000, "cash_after": 1500},
        {"status": "error", "operation": "update", "symbol": "AALR"},
    ]
    confirmation = _portfolio_write_confirmation(payloads)
    assert confirmation.count("✅") == 4
    assert "175" in confirmation and "1500" in confirmation
