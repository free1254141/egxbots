from types import SimpleNamespace

import pytest

from scripts.disclosures import grounded_sources as sources


BETA = "https://beta.egx.com.eg/api/news-attachments/347693_1.pdf"
MIRROR = "https://www.egx.com.eg/downloads/Bulletins/347693_1.pdf"
MANIFEST = {"source_url": BETA, "source_mirrors": [MIRROR]}


class Response:
    def __init__(self, status, body):
        self.status_code, self.body = status, body

    def __enter__(self): return self
    def __exit__(self, *exc): return False
    def iter_content(self, _size): yield self.body


def test_same_filename_mirror_works_and_preserves_actual_source(monkeypatch):
    calls = []

    def get(url, **kwargs):
        assert kwargs["allow_redirects"] is False
        calls.append(url)
        return Response(500, b"unavailable") if url == BETA else Response(200, b"%PDF-proof")

    monkeypatch.setattr(sources, "document_from_pdf", lambda m, data, **kw: (m, data))
    selected, data = sources.read_official_document(MANIFEST, session=SimpleNamespace(get=get))
    assert calls == [BETA, MIRROR]
    assert selected["source_url"] == MIRROR and data == b"%PDF-proof"


@pytest.mark.parametrize("mirror", [
    "https://www.egx.com.eg/downloads/Bulletins/347693_2.pdf",
    "https://www.egx.com.eg.evil.invalid/downloads/Bulletins/347693_1.pdf",
    "https://www.egx.com.eg/downloads/Bulletins/347693_1.pdf?extra=anything",
])
def test_mirror_cannot_substitute_a_different_document_or_origin(mirror):
    assert list(sources._source_candidates({**MANIFEST, "source_mirrors": [mirror]})) == [BETA]

def test_one_malformed_pdf_never_crashes_batch_or_spends_tokens():
    from pypdf.errors import PdfReadError
    from scripts.disclosures.grounded_sources import preview_manifest

    attempted = []

    def read(entry):
        attempted.append(entry["source_url"])
        raise PdfReadError("bad trailer")

    results = preview_manifest([
        {"source_url": BETA}, {"source_url": MIRROR},
    ], lambda *_: pytest.fail("unreadable source called provider"), read=read)
    assert attempted == [BETA, MIRROR]
    assert [r["reason"] for r in results] == ["source_read_failed", "source_read_failed"]
