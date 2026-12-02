"""
Test photo and screenshot handling for Telegram VIP / Artoro bot.
Verifies that photos are detected, downloaded, routed to Vision AI and stored.
"""
from unittest.mock import MagicMock, patch
import pytest

from api.telegram_vip_chat import handle_vip_chat_update, is_vip_chat_update


def test_is_vip_chat_update_allows_photo_message():
    """Verify that is_vip_chat_update accepts photo messages in private chat."""
    update = {
        "update_id": 12345,
        "message": {
            "message_id": 1,
            "chat": {"id": 8914747813, "type": "private"},
            "from": {"id": 8914747813, "is_bot": False, "first_name": "Hazem"},
            "photo": [
                {"file_id": "thumb_123", "width": 100, "height": 100},
                {"file_id": "highres_456", "width": 800, "height": 800},
            ],
            "caption": "حلل محفظتي",
        }
    }
    assert is_vip_chat_update(update) is True


def test_is_vip_chat_update_allows_photo_without_caption():
    """Verify that photo without caption in private chat is also accepted."""
    update = {
        "update_id": 12346,
        "message": {
            "message_id": 2,
            "chat": {"id": 8914747813, "type": "private"},
            "from": {"id": 8914747813, "is_bot": False, "first_name": "Hazem"},
            "photo": [
                {"file_id": "highres_456", "width": 800, "height": 800},
            ],
        }
    }
    assert is_vip_chat_update(update) is True


@patch("api.telegram_vip_chat._execute_and_reply_vip_chat")
def test_handle_vip_chat_update_routes_photo_to_worker(mock_worker):
    """Verify handle_vip_chat_update extracts the highest resolution photo and passes file_id."""
    update = {
        "update_id": 12347,
        "message": {
            "message_id": 3,
            "chat": {"id": 8914747813, "type": "private"},
            "from": {"id": 8914747813, "is_bot": False, "first_name": "Hazem"},
            "photo": [
                {"file_id": "low_123", "width": 100, "height": 100},
                {"file_id": "high_999", "width": 1080, "height": 1920},
            ],
        }
    }

    handled = handle_vip_chat_update(update, "fake_token")
    assert handled is True
    assert mock_worker.called
    call_kwargs = mock_worker.call_args[1]
    assert call_kwargs["file_id"] == "high_999"
    assert call_kwargs["query_text"] == ""


def test_handle_vip_chat_update_batches_media_group_album():
    """Verify consecutive Telegram album photos with the same media_group_id debounce into a single worker call."""
    import time
    import api.telegram_vip_chat as tvc

    calls = []

    def _fake_worker(**kwargs):
        calls.append(kwargs)

    with patch.object(tvc, "_MEDIA_GROUP_DEBOUNCE_SEC", 0.05), \
         patch.object(tvc, "_execute_and_reply_vip_chat", side_effect=_fake_worker):
        for i in range(3):
            upd = {
                "update_id": 99000 + i,
                "message": {
                    "message_id": 500 + i,
                    "media_group_id": "album_xyz_77",
                    "chat": {"id": 8914747813, "type": "private"},
                    "from": {"id": 8914747813, "is_bot": False, "first_name": "Hazem"},
                    "photo": [
                        {"file_id": f"small_{i}", "width": 100, "height": 100},
                        {"file_id": f"hd_{i}", "width": 1080, "height": 1920},
                    ],
                    **({"caption": "حلل محفظتي من الصور"} if i == 0 else {}),
                },
            }
            assert tvc.handle_vip_chat_update(upd, "fake_token") is True
        time.sleep(0.22)

    assert len(calls) == 1
    assert calls[0]["file_ids"] == ["hd_0", "hd_1", "hd_2"]
    assert calls[0]["query_text"] == "حلل محفظتي من الصور"
    assert calls[0]["reply_to_message_id"] == 500
