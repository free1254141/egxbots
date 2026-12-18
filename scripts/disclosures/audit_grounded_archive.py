"""Read-only, resumable EGX disclosure archive review from a local JSON manifest.

CLI never calls Supabase or an LLM and emits an unapproved comparison only.
The caller may inject a completion transport into audit_manifest explicitly.
"""
from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Mapping
import hashlib
import json
from pathlib import Path
from typing import Any
from uuid import UUID

_LINK_KINDS = frozenset({"corrects", "updates", "same_event"})
_MAX_INPUT_BYTES = 30_000_000
_MAX_ROWS = 5_000


def _normalized(text: str) -> str:
    return " ".join(text.split())


def _hash(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _check_citation(citation: Mapping, pages: list[Mapping]) -> bool:
    page, quote = citation.get("page"), citation.get("quote")
    if type(page) is not int or not isinstance(quote, str) or not _normalized(quote):
        return False
    return any(
        p.get("page") == page
        and isinstance(p.get("text"), str)
        and _normalized(quote) in _normalized(p["text"])
        for p in pages
    )


def _uuid(value: Any) -> str | None:
    try:
        return str(UUID(str(value)))
    except (ValueError, TypeError):
        return None


def _proposal(
    entry: Mapping,
    result: Mapping,
    records_by_id: Mapping,
) -> tuple[str, str | None, dict | None]:
    row, doc = entry.get("record"), entry.get("document")
    if not isinstance(row, Mapping) or not isinstance(doc, Mapping):
        return "needs_review", "missing_record_or_document", None
    pages = doc.get("pages")
    if not isinstance(pages, list) or not pages or not all(isinstance(p, Mapping) for p in pages):
        return "needs_review", "missing_document_pages", None
    from scripts.disclosures.grounded_agent import source_hash as document_hash
    from scripts.disclosures.grounded_sources import official_url, staged_row

    try:
        official = doc.get("source_kind") == "official" and official_url(doc.get("source_url"))
    except ValueError:
        official = False
    if not official:
        return "needs_review", "not_an_official_document", None
    facts = result.get("facts")
    if result.get("status") != "verified" or not isinstance(facts, Mapping) or not facts:
        return "needs_review", "analysis_not_verified", None
    if any(
        not isinstance(fact, Mapping) or "value" not in fact or not _check_citation(fact, pages)
        for fact in facts.values()
    ):
        return "needs_review", "source_evidence_mismatch", None
    try:
        if result.get("source_hash") != document_hash(doc):
            return "needs_review", "source_hash_mismatch", None
        changes = staged_row(doc, result)
    except (TypeError, ValueError, KeyError):
        return "needs_review", "invalid_document_or_analysis", None
    if not changes:
        return "needs_review", "analysis_not_verified", None
    if not changes.get("symbol") or changes["symbol"] != row.get("symbol"):
        return "needs_review", "symbol_mismatch", None

    prior_metadata = row.get("metadata")
    if prior_metadata is not None and not isinstance(prior_metadata, Mapping):
        return "needs_review", "unexpected_prior_metadata", None
    metadata = dict(prior_metadata or {})
    # The legacy sync substituted a market close when the filing did not
    # provide an execution price; don't carry this field into verified output.
    for key in ("execution_price", "transaction_currency", "key_takeaway"):
        metadata.pop(key, None)
    staged_metadata = changes["metadata"]
    if "execution_price" in staged_metadata:
        metadata["execution_price"] = staged_metadata["execution_price"]
        metadata["transaction_currency"] = "EGP"
    current_grounding = metadata.get("grounded_disclosure")
    if current_grounding is not None and not isinstance(current_grounding, Mapping):
        return "needs_review", "unexpected_prior_grounding", None

    # Keep legacy document identity and company display label. Store the
    # official source separately inside the verified provenance.
    changes.pop("source_url", None)
    changes.pop("company_name", None)
    # Rebuild derived metadata; fields absent from the new verified source
    # cannot be inherited from the prior analysis.
    grounding = dict(staged_metadata["grounded_disclosure"])
    prior_links = (current_grounding or {}).get("links") or []
    if not isinstance(prior_links, list):
        return "needs_review", "unexpected_prior_links", None
    if (current_grounding or {}).get("source_hash") == result["source_hash"]:
        validated_links = [
            link for link in prior_links if isinstance(link, Mapping)
            and isinstance(link.get("evidence"), Mapping)
            and _check_citation(link["evidence"], pages)
        ]
        if validated_links:
            grounding["links"] = validated_links
    grounding.update({"source_url": doc["source_url"], "facts": dict(facts)})
    if grounding.get("transaction_status") != "executed":
        changes["shares_count"] = None
    link = entry.get("link")
    if link is not None:
        if not isinstance(link, Mapping):
            return "needs_review", "invalid_event_link", None
        target_id = _uuid(link.get("disclosure_id"))
        citation = link.get("evidence")
        if (
            link.get("kind") not in _LINK_KINDS
            or records_by_id.get(target_id, {}).get("symbol") != row.get("symbol")
            or target_id == _uuid(entry.get("id"))
            or not isinstance(citation, Mapping)
            or not _check_citation(citation, pages)
        ):
            return "needs_review", "invalid_or_ungrounded_event_link", None
        links = grounding.get("links") or []
        if not isinstance(links, list):
            return "needs_review", "unexpected_prior_links", None
        value = {"kind": link["kind"], "disclosure_id": target_id, "evidence": dict(citation)}
        if value not in links:
            grounding["links"] = [*links, value]

    # Never break the legacy row's stable source URL or replace original raw text.
    # Instead preserve the official source as provenance and the old link in place.
    metadata["grounded_disclosure"] = grounding
    changes["metadata"] = metadata
    diffs = {
        name: {"before": row.get(name), "after": val}
        for name, val in changes.items()
        if val != row.get(name)
    }
    if not diffs:
        return "unchanged", None, {}
    return "proposed", None, diffs


def audit_manifest(manifest: Mapping, complete=None) -> dict:
    """Produce a disposition for every snapshot entry, including failures."""
    entries = manifest.get("entries")
    if not isinstance(entries, list) or len(entries) > _MAX_ROWS:
        raise ValueError("manifest entries must be a list of at most 5,000 items")
    expected = manifest.get("expected_count")
    if expected is not None and (type(expected) is not int or expected != len(entries)):
        raise ValueError("expected_count does not match manifest entry count")
    id_counts = Counter(
        _uuid(e.get("id")) for e in entries if isinstance(e, Mapping) and _uuid(e.get("id"))
    )
    known_ids = {k for k, count in id_counts.items() if count == 1}
    records_by_id = {
        _uuid(e["id"]): e["record"]
        for e in entries
        if isinstance(e, Mapping) and _uuid(e.get("id")) in known_ids
        and isinstance(e.get("record"), Mapping)
        and _uuid(e["record"].get("id")) == _uuid(e["id"])
    }
    analysis_cache: dict[str, Mapping] = {}
    output = []
    for index, entry in enumerate(entries, start=1):
        item = {"index": index, "id": None, "status": "needs_review", "reason": "invalid_entry"}
        output.append(item)
        if not isinstance(entry, Mapping):
            continue
        disclosure_id = _uuid(entry.get("id"))
        item["id"] = disclosure_id
        if not disclosure_id or disclosure_id not in known_ids:
            item["reason"] = "missing_or_duplicate_id"
            continue
        record, doc = entry.get("record"), entry.get("document")
        if not isinstance(record, Mapping) or _uuid(record.get("id")) != disclosure_id:
            item["reason"] = "record_id_mismatch"
            continue
        if not isinstance(doc, Mapping) or not doc.get("pages"):
            item["reason"] = "missing_record_or_document"
            continue
        item["source_fingerprint"] = _hash(doc)
        result = entry.get("analysis")
        if result is None and complete is not None:
            related = entry.get("related", ())
            digest = _hash({"document": doc, "related": related})
            if digest not in analysis_cache:
                try:
                    from scripts.disclosures.grounded_agent import analyze_document
                    analysis_cache[digest] = analyze_document(doc, complete, related=related)
                except Exception:
                    # Report a review outcome without exposing provider data or credentials.
                    analysis_cache[digest] = {"status": "needs_review"}
            result = analysis_cache[digest]
        if not isinstance(result, Mapping):
            item["reason"] = "no_analysis"
            continue
        status, reason, diffs = _proposal(entry, result, records_by_id)
        item.update(status=status, reason=reason)
        if diffs:
            item["diff"] = diffs
            item["snapshot_fingerprint"] = _hash(record)
    counts = dict(Counter(item["status"] for item in output))
    return {
        "mode": "dry_run",
        "expected_count": expected,
        "reviewed_count": len(output),
        "inventory_reconciled": expected == len(output)
        and len(records_by_id) == len(entries),
        "counts": counts,
        "entries": output,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, help="local JSON file; no credentials are used")
    args = parser.parse_args(argv)
    try:
        with args.manifest.open("rb") as source:
            data = source.read(_MAX_INPUT_BYTES + 1)
        if len(data) > _MAX_INPUT_BYTES:
            raise ValueError("manifest exceeds 30 MB")
        manifest = json.loads(data)
        if not isinstance(manifest, Mapping):
            raise ValueError("manifest must be a JSON object")
        report = audit_manifest(manifest)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
