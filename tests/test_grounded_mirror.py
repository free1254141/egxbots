import pytest

from scripts.disclosures import grounded_sources as sources
from scripts.disclosures.grounded_sources import (
    BudgetExhausted, _mirror_eligible, _mirror_links, read_official_or_mirror, staged_row,
)


def _entry(**kw):
    base = {
        "announcement_id": "egx:299525", "published_date": "2026-12-16", "allowed_symbols": ["TAQA"],
        "attachments": ["https://beta.egx.com.eg/api/news-attachments/348787_1.pdf"],
        "source_url": "https://beta.egx.com.eg/api/news-attachments/348787_1.pdf",
    }
    base.update(kw)
    return base


def test_mirror_links_requires_same_date_and_announcement_code():
    html = (
        '<a href="/disclosures/TAQA.CA/other/2026-12-16_299525_1.pdf">x</a>'
        '<a href="/disclosures/TAQA.CA/other/2026-12-15_299525_1.pdf">old date</a>'
        '<a href="/disclosures/TAQA.CA/other/2026-12-16_299526_1.pdf">other filing</a>'
        '<a href="/disclosures/TAQA.CA/board_agm/2026-12-16_299525_2.pdf">second attachment</a>'
    )
    assert _mirror_links(html, "TAQA", "2026-12-16", "299525", "1") == "/disclosures/TAQA.CA/other/2026-12-16_299525_1.pdf"
    assert _mirror_links(html, "TAQA", "2026-12-16", "299525", "2") == "/disclosures/TAQA.CA/board_agm/2026-12-16_299525_2.pdf"
    assert _mirror_links(html, "TAQA", "2026-12-16", "299525", None) is None  # ambiguous without index
    assert _mirror_links(html.replace("_2.pdf", "_3.pdf"), "TAQA", "2026-12-16", "299525", "1").endswith("_1.pdf")
    assert _mirror_links(html, "OTHER", "2026-12-16", "299525", "1") is None
    assert _mirror_links(html, "TAQA", "2026-12-14", "299525", "1") is None
    assert _mirror_links(None, "TAQA", "2026-12-16", "299525", "1") is None


def test_mirror_eligibility_is_limited_to_single_egx_announcements():
    assert _mirror_eligible(_entry()) is True
    assert _mirror_eligible(_entry(attachments=[])) is True
    assert _mirror_eligible(_entry(attachments=["a.pdf", "b.pdf"])) is False
    assert _mirror_eligible(_entry(allowed_symbols=["TAQA", "ORAS"])) is False
    assert _mirror_eligible(_entry(announcement_id="oracle:1")) is False
    assert _mirror_eligible(_entry(published_date="16-12-2026")) is False
    assert _mirror_eligible(None) is False


def test_official_or_mirror_falls_back_only_after_official_failure(monkeypatch):
    mirrored = {"source_url": "https://beta.egx.com.eg/api/news-attachments/348787_1.pdf",
                "mirror_url": "https://foudalens.com/disclosures/TAQA.CA/other/2026-12-16_299525_1.pdf",
                "mirror_source": "foudalens.com", "fetched_via": "mirror", "pages": []}
    monkeypatch.setattr(sources, "read_official_document", lambda manifest, budget=None: (_ for _ in ()).throw(ValueError("official down")))
    monkeypatch.setattr(sources, "read_mirror_document", lambda manifest, budget=None: mirrored)
    assert read_official_or_mirror(_entry()) == mirrored

    monkeypatch.setattr(sources, "read_official_document", lambda manifest, budget=None: (_ for _ in ()).throw(BudgetExhausted("deadline")))
    with pytest.raises(BudgetExhausted):
        read_official_or_mirror(_entry())
    monkeypatch.setattr(sources, "read_official_document", lambda manifest, budget=None: {"official": True, "pages": []})
    assert read_official_or_mirror(_entry())["official"] is True
    monkeypatch.setattr(sources, "read_official_document", lambda manifest, budget=None: (_ for _ in ()).throw(ValueError("official down")))
    monkeypatch.setattr(sources, "read_mirror_document", lambda manifest, budget=None: (_ for _ in ()).throw(ValueError("mirror down")))
    with pytest.raises(ValueError):
        read_official_or_mirror(_entry())


def test_staged_row_keeps_official_source_and_records_mirror_provenance():
    doc = {
        "source_url": "https://beta.egx.com.eg/api/news-attachments/348787_1.pdf",
        "published_date": "2026-12-16", "title": "t", "allowed_symbols": ["TAQA"],
        "source_kind": "official", "pages": [{"page": 1, "text": "x"}],
        "mirror_url": "https://foudalens.com/disclosures/TAQA.CA/other/2026-12-16_299525_1.pdf",
        "mirror_source": "foudalens.com", "fetched_via": "mirror",
    }
    analysis = {
        "status": "verified", "summary_ar": "s", "source_hash": "a" * 64,
        "facts": {"symbol": {"value": "TAQA", "page": 1, "quote": "x"}, "event_type": {"value": "material_event", "page": 1, "quote": "x"}},
    }
    row = staged_row(doc, analysis)
    g = row["metadata"]["grounded_disclosure"]
    assert row["source_url"] == doc["source_url"]
    assert g["source_url"] == doc["source_url"]
    assert g["mirror_url"] == doc["mirror_url"]
    assert g["mirror_source"] == "foudalens.com" and g["fetched_via"] == "mirror"
