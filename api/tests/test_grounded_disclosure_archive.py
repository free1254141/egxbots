import json
from copy import deepcopy
from pathlib import Path
import subprocess
import sys

import pytest

from scripts.disclosures.audit_grounded_archive import audit_manifest
from scripts.disclosures.grounded_agent import source_hash


ROW_ID = "00000000-0000-4000-8000-000000000001"
OTHER_ID = "00000000-0000-4000-8000-000000000002"


def _record():
    quote = "Electra Investment Holding completed the sale of 53,483,893 shares in Elsewedy Electric (SWDY)."
    document = {
        "source_kind": "official",
        "source_url": "https://apigateway.adx.ae/adx/cdn/1.0/content/download/6334704",
        "published_date": "2026-12-16",
        "title": "Electra completed the sale of an Elsewedy stake",
        "allowed_symbols": ["SWDY"],
        "pages": [{"page": 1, "text": quote}],
    }
    facts = {
        field: {"value": value, "page": 1, "quote": quote}
        for field, value in {
            "symbol": "SWDY", "direction": "sell", "transaction_status": "executed",
            "quantity": 53_483_893, "unit": "shares", "party": "Electra Investment Holding",
            "event_type": "major_shareholders",
        }.items()
    }
    return {
        "id": ROW_ID,
        "document": document,
        "record": {
            "id": ROW_ID, "symbol": "SWDY", "company_name": "Elsewedy Electric",
            "source_url": "https://example.invalid/press",
            "raw_content": "Original press asset retained",
            "shares_count": None,
            "metadata": {"legacy": "preserve", "execution_price": 109, "transaction_currency": "EGP"},
        },
        "analysis": {
            "status": "verified",
            "source_hash": source_hash(document),
            "facts": facts,
            "summary_ar": "Electra completed a sale of its Elsewedy shares.",
        },
    }


def test_inventory_reconciles_and_proposes_sourced_changes_without_mutating():
    record = _record()
    old = deepcopy(record)
    report = audit_manifest({"expected_count": 2, "entries": [record, {"id": OTHER_ID, "record": {"id": OTHER_ID}}]})
    assert report["mode"] == "dry_run"
    assert report["reviewed_count"] == 2
    assert report["inventory_reconciled"]
    assert report["counts"] == {"proposed": 1, "needs_review": 1}
    diff = report["entries"][0]["diff"]
    assert diff["shares_count"] == {"before": None, "after": 53_483_893}
    assert diff["action_type"]["after"] == "sell"
    assert "source_url" not in diff and "raw_content" not in diff
    metadata = diff["metadata"]["after"]
    assert metadata["legacy"] == "preserve"
    assert "execution_price" not in metadata
    assert metadata["grounded_disclosure"]["source_url"] == record["document"]["source_url"]
    assert metadata["grounded_disclosure"]["facts"]["quantity"]["page"] == 1
    assert record == old


@pytest.mark.parametrize(
    ("edit", "reason"),
    [
        (lambda r: r["document"].update(source_kind="news"), "not_an_official_document"),
        (lambda r: r["analysis"]["facts"]["quantity"].update(quote="53 million without evidence"), "source_evidence_mismatch"),
        (lambda r: r["analysis"].update(source_hash="0" * 64), "source_hash_mismatch"),
        (lambda r: r["record"].update(symbol="COMI"), "symbol_mismatch"),
    ],
)
def test_unsafe_correction_never_yields_diff(edit, reason):
    record = _record()
    edit(record)
    result = audit_manifest({"entries": [record]})["entries"][0]
    assert result["status"] == "needs_review"
    assert result["reason"] == reason
    assert "diff" not in result


def test_requested_volume_is_context_not_executed_volume_and_reapplying_is_unchanged():
    record = _record()
    record["record"]["shares_count"] = 900
    record["analysis"]["facts"]["transaction_status"]["value"] = "requested"
    diff = audit_manifest({"entries": [record]})["entries"][0]["diff"]
    assert diff["shares_count"]["after"] is None
    assert diff["metadata"]["after"]["grounded_disclosure"]["quantity"] == 53_483_893
    for name, difference in diff.items():
        record["record"][name] = difference["after"]
    assert audit_manifest({"entries": [record]})["counts"] == {"unchanged": 1}


@pytest.mark.parametrize(("status", "currency", "visible"), [
    ("executed", "EGP", True),
    ("executed", "USD", False),
    ("requested", "EGP", False),
])
def test_archive_copies_only_verified_egp_execution_price_and_discards_stale_derivations(
    status, currency, visible,
):
    row = _record()
    record, document, analysis = row["record"], row["document"], row["analysis"]
    record["metadata"]["key_takeaway"] = "Old unsupported buy signal"
    record["metadata"]["grounded_disclosure"] = {
        "source_hash": "0" * 64, "announcement_id": "old",
        "old_derivation": "stale", "links": [{"evidence": {"page": 9, "quote": "old"}}],
    }
    quote = f"Execution price 107.71 {currency} per share."
    document["pages"][0]["text"] += " " + quote
    analysis["source_hash"] = source_hash(document)
    analysis["facts"]["transaction_status"]["value"] = status
    analysis["facts"].update({
        "currency": {"value": currency, "page": 1, "quote": quote},
        "execution_price": {"value": 107.71, "page": 1, "quote": quote},
    })
    result = audit_manifest({"entries": [row]})["entries"][0]
    assert result["status"] == "proposed"
    metadata = result["diff"]["metadata"]["after"]
    assert metadata.get("execution_price") == (107.71 if visible else None)
    assert metadata.get("transaction_currency") == ("EGP" if visible else None)
    assert "key_takeaway" not in metadata
    assert metadata["legacy"] == "preserve"
    current = metadata["grounded_disclosure"]
    assert current["facts"]["execution_price"]["value"] == 107.71
    assert all(key not in current for key in ("old_derivation", "announcement_id", "links"))


def test_duplicate_and_missing_ids_are_dispositions_not_dropped():
    record = _record()
    report = audit_manifest({"expected_count": 3, "entries": [record, record, {}]})
    assert report["reviewed_count"] == 3
    assert not report["inventory_reconciled"]
    assert report["counts"] == {"needs_review": 3}
    with pytest.raises(ValueError, match="expected_count"):
        audit_manifest({"expected_count": 4, "entries": [record]})


def test_local_cli_uses_precomputed_analysis_without_credentials(tmp_path):
    record = _record()
    record.pop("analysis")
    manifest = tmp_path / "snapshot.json"
    manifest.write_text(json.dumps({"expected_count": 1, "entries": [record]}), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-m", "scripts.disclosures.audit_grounded_archive", str(manifest)],
        cwd=Path(__file__).resolve().parents[2], text=True, capture_output=True, check=True, timeout=10,
    )
    report = json.loads(result.stdout)
    assert report["entries"][0]["reason"] == "no_analysis"


def test_event_links_preserve_distinct_records_and_cannot_cross_symbols():
    entry = _record()
    entry["link"] = {
        "kind": "same_event", "disclosure_id": OTHER_ID,
        "evidence": entry["analysis"]["facts"]["party"],
    }
    # This is a second archived article with no official document of its own.
    other = {"id": OTHER_ID, "record": {"id": OTHER_ID, "symbol": "SWDY"}}
    report = audit_manifest({"expected_count": 2, "entries": [entry, other]})
    link = report["entries"][0]["diff"]["metadata"]["after"]["grounded_disclosure"]["links"][0]
    assert link["kind"] == "same_event" and link["disclosure_id"] == OTHER_ID
    assert report["entries"][1]["reason"] == "missing_record_or_document"
    assert report["inventory_reconciled"]
    other["record"]["symbol"] = "COMI"
    result = audit_manifest({"expected_count": 2, "entries": [entry, other]})["entries"][0]
    assert result["reason"] == "invalid_or_ungrounded_event_link"
    assert "diff" not in result
