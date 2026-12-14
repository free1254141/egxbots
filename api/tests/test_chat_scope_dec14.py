from unittest.mock import patch

from api.agentic_chat.pipeline import _image_valuation
from api.agentic_chat.output_guard import verify_and_guard_reply


def test_valuation_scope_and_missing_currency():
    image = {"image_type": "portfolio", "symbols": [
        {"symbol": s, "visible_values": {"quantity": n, "average_price": p}}
        for s,n,p in [("COMI",100,120), ("TMGH",200,85), ("ORHD",500,10)]
    ]}
    stocks = [dict(symbol=s, close=c, currency="EGP") for s,c in
              [("EAST",33), ("ORHD",10), ("TMGH",84.01), ("COMI",124.98)]]
    def valuation():
        return _image_valuation(image, [{"stocks":stocks}])["total"]
    assert float(valuation()["pnl"]) == 300
    stocks[1]["currency"] = "USD"
    assert valuation() is None
    stocks.pop(1)
    assert valuation() is None


def test_customer_wording():
    result = verify_and_guard_reply("منطقة دخول آمنة 5.17، إذا ظهرت شاشة تداول أحدث فلا تجادلها", [])
    assert "34,300 ج.م" in verify_and_guard_reply("| **34,300 ج.00** |", [])["reply"]
    assert "5.17" in result["reply"]
    assert "آمنة" not in result["reply"] and "تجادلها" not in result["reply"]


def test_private_id():
    from api import telegram_vip_chat as tg
    data = {"message": {"message_id": 987, "chat": {"id": 123456, "type": "private"},
                        "from": {"id": 123456}, "text": "/myid"}}
    with patch.object(tg, "_mark_event_processed", return_value=True), patch.object(tg, "send_vip_message") as send:
        assert tg.handle_vip_chat_update(data, "fake")
        assert "123456" in send.call_args.kwargs["text"]
