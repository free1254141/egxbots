from types import SimpleNamespace
from unittest.mock import patch
import io
import shutil
import subprocess

import pytest
from pypdf import PdfReader

from scripts.disclosures.grounded_sources import DisclosureRunBudget, _ocr, document_from_pdf


def test_ocr_missing_arabic_does_not_silently_fall_back_to_english():
    with patch("scripts.disclosures.grounded_sources.shutil.which", return_value="available"):
        with patch("scripts.disclosures.grounded_sources.subprocess.run",
                   return_value=SimpleNamespace(stdout=b"List of available languages (2):\neng\nosd\n")) as run:
            assert _ocr(b"%PDF-mock", [1]) == {}
            assert run.call_count == 1
            assert run.call_args.args[0] == ["tesseract", "--list-langs"]


def test_real_ocr_reads_raster_only_pdf():
    """Run Poppler and Tesseract, not an injected OCR function or a PDF text layer."""
    if not shutil.which("pdftoppm") or not shutil.which("tesseract"):
        pytest.skip("requires Poppler and Tesseract")
    languages = subprocess.run(
        ["tesseract", "--list-langs"], capture_output=True, text=True, check=True, timeout=5,
    ).stdout.splitlines()
    if not {"ara", "eng"}.issubset(line.strip() for line in languages):
        pytest.skip("requires Tesseract ara and eng language packs")
    Image = pytest.importorskip("PIL.Image")
    ImageDraw = pytest.importorskip("PIL.ImageDraw")
    ImageFont = pytest.importorskip("PIL.ImageFont")

    # Synthetic document, not a published disclosure. The assertion covers
    # extraction/routing; the independent genuine Arabic scan is a separate check.
    image = Image.new("RGB", (1000, 600), "white")
    drawer = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=42)
    for i, line in enumerate(("DISCLOSURE TEST DOCUMENT", "Total shares: 7123456", "Test date: 18 December 2026")):
        drawer.text((85, 110 + 90 * i), line, fill="black", font=font)
    fixture = io.BytesIO()
    image.save(fixture, format="PDF", resolution=144)
    assert not (PdfReader(fixture).pages[0].extract_text() or "").strip()

    result = document_from_pdf(
        {"source_url": "https://www.egx.com.eg/test-disclosure.pdf",
         "published_date": "2026-12-18", "title": "Synthetic raster OCR fixture",
         "allowed_symbols": ["TEST"]},
        fixture.getvalue(), budget=DisclosureRunBudget(seconds=45),
    )
    page, = result["pages"]
    assert page["page"] == 1
    assert page["method"] == "ocr"
    assert "DISCLOSURE TEST DOCUMENT" in page["text"]
    assert "7123456" in page["text"]
