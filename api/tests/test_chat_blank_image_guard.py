"""Vision upload guard: blank/truncated images must be normalised before vision."""

import base64
import io

from PIL import Image

from api.agentic_chat.vision import is_blank_data_image, prepare_image_data_url


def _to_data_url(img: Image.Image, fmt: str = "JPEG") -> str:
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def _decode(data_url: str) -> Image.Image:
    _header, b64 = data_url.split(",", 1)
    return Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB")


def _portfolio_like(width: int = 594, height: int = 1600) -> Image.Image:
    img = Image.new("RGB", (width, height), (10, 10, 12))
    for x in range(20, width - 20, 7):
        for y in range(20, height - 20, 5):
            img.putpixel((x, y), (245, 245, 245))
    return img


def test_pure_white_canvas_output_is_blank():
    blank = Image.new("RGB", (594, 1600), (255, 255, 255))
    assert is_blank_data_image(_to_data_url(blank)) is True


def test_real_screenshot_is_not_blank():
    assert is_blank_data_image(_to_data_url(_portfolio_like())) is False


def test_remote_urls_and_junk_are_ignored():
    assert is_blank_data_image("https://example.com/a.jpg") is False
    assert is_blank_data_image("") is False
    assert is_blank_data_image("data:image/jpeg;base64,not-base64!!") is False


def test_blank_image_is_rejected_by_prepare():
    blank = Image.new("RGB", (594, 1600), (255, 255, 255))
    prepared, reason = prepare_image_data_url(_to_data_url(blank))
    assert prepared is None
    assert reason == "blank_image"


def test_truncated_jpeg_is_repaired_not_rejected():
    """Phone screenshots often miss the JPEG EOI marker; Pillow recovers them."""
    buf = io.BytesIO()
    _portfolio_like(300, 800).save(buf, format="JPEG", quality=85)
    truncated = buf.getvalue()[:-200]
    data_url = "data:image/jpeg;base64," + base64.b64encode(truncated).decode()

    prepared, reason = prepare_image_data_url(data_url)
    assert reason is None, reason
    assert prepared and prepared.startswith("data:image/jpeg;base64,")
    repaired = _decode(prepared)
    assert repaired.size == (300, 800)


def test_large_image_is_downscaled_to_the_vision_cap():
    big = _portfolio_like(1260, 3392)
    prepared, reason = prepare_image_data_url(_to_data_url(big))
    assert reason is None
    out = _decode(prepared)
    assert max(out.size) <= 1600
    assert out.size[0] / out.size[1] == 1260 / 3392 or abs(out.size[0] / out.size[1] - 1260 / 3392) < 0.01


def test_http_urls_pass_through():
    url, reason = prepare_image_data_url("https://cdn.example.com/portfolio.jpg")
    assert (url, reason) == ("https://cdn.example.com/portfolio.jpg", None)


def test_corrupt_payload_is_reported():
    url, reason = prepare_image_data_url("data:image/jpeg;base64,bm90LWFuLWltYWdl")
    assert url is None
    assert reason == "undecodable_image"


def test_only_blank_attachment_gets_the_reupload_message():
    from api.agentic_chat.pipeline import vision_fallback_text

    text = vision_fallback_text(valid_count=0, blank_count=1, unreadable_count=0)
    assert "فاضية" in text
    assert "ارفع الصورة تاني" in text


def test_only_corrupt_attachment_gets_the_format_message():
    from api.agentic_chat.pipeline import vision_fallback_text

    text = vision_fallback_text(valid_count=0, blank_count=0, unreadable_count=1)
    assert "مش مقروء" in text


def test_mixed_attachments_mention_the_blank_one():
    from api.agentic_chat.pipeline import vision_fallback_text

    text = vision_fallback_text(valid_count=1, blank_count=1, unreadable_count=0)
    assert "بعض الصور" in text


def test_vision_service_failure_message_is_generic():
    from api.agentic_chat.pipeline import vision_fallback_text

    text = vision_fallback_text(valid_count=1, blank_count=0, unreadable_count=0)
    assert "تعذّر تحليلها" in text

