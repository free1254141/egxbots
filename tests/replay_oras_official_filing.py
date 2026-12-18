"""Offline evidence replay of official EGX notice 298276 using the issuer's release.

Download the exact issuer PDF separately. No DeepSeek, database or messages.
The test-only mapping does not allow issuer URLs in the automatic downloader.
"""
from argparse import ArgumentParser
import hashlib
import json
from pathlib import Path

from api.daily_report_dispatch import disclosure_report_lines, disclosure_report_view
from scripts.disclosures.grounded_sources import document_from_pdf, preview_manifest

EGX_NOTICE = "https://beta.egx.com.eg/ar/news/298276"
EGX_PDF = "https://www.egx.com.eg/downloads/Bulletins/347693_1.pdf"
ISSUER_PDF = "https://orascom.com/wp-content/uploads/Aqaba-Amman-Water-Desalination-Project.pdf"
SHA256 = "bf95ab83b25a0d264650526287f5c25d62149fbbE30e2327a12b92a059726884".lower()
MANIFEST = {"announcement_id": "egx:298276", "announcement_url": EGX_NOTICE,
            "source_url": EGX_PDF, "published_date": "2026-11-19",
            "allowed_symbols": ["ORAS"], "title": "Orascom: Aqaba-Amman water project groundbreaking"}


def replay(source_pdf):
    data = source_pdf.read_bytes()
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise ValueError("Issuer PDF bytes do not match the reviewed official release")

    def read(entry):
        doc = document_from_pdf(entry, data)
        return {**doc, "source_url": ISSUER_PDF}

    def fact(value, quote):
        return {"value": value, "page": 1, "quote": quote}

    def proposal(name, args):
        return {"tool_calls": [{"id": name, "type": "function",
                                "function": {"name": name, "arguments": json.dumps(args)}}]}

    responses = iter([
        proposal("read_page", {"page": 1}),
        proposal("propose_record", {
            "op": "new",
            "summary_ar": "أعلنت أوراسكوم للإنشاءات بدء أعمال مشروع تحلية ونقل المياه بين العقبة وعمّان، وهي طرف في التحالف المنفّذ. استثمار المشروع ككل يتجاوز 6.7 مليار دولار، وليس مبلغًا منسوبًا لأوراسكوم وحدها.",
            "facts": {
                "symbol": fact("ORAS", "Orascom Construction PLC (ADX: ORAS; EGX: ORAS) announces the groundbreaking"),
                "event_type": fact("material_event", "the groundbreaking of the Aqaba-Amman Water Desalination and Conveyance Project in Jordan"),
                "company_name": fact("Orascom Construction PLC", "Orascom Construction PLC (ADX: ORAS; EGX: ORAS)"),
            },
        }),
        {"content": '{"approved":true,"invalid_fields":[],"summary_supported":true}'},
    ])
    result, = preview_manifest([MANIFEST], lambda *_: next(responses), read=read)
    assert result["status"] == "verified", result.get("reason")
    row = result["record"]
    assert row["shares_count"] is None and row["sentiment"] == "neutral"
    assert row["source_url"] == ISSUER_PDF
    positive, _, _ = disclosure_report_view(row)
    assert positive is False
    return {"record": {"id": "replay-egx-298276", **row},
            "telegram_html": disclosure_report_lines([row]),
            "model": "offline_replay_from_reviewed_quotes", "source_sha256": SHA256}


def main():
    parser = ArgumentParser()
    parser.add_argument("source_pdf", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.write_text(json.dumps(replay(args.source_pdf), ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
