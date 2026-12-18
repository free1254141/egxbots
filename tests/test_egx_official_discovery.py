from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import sqlite3

import httpx
import pytest
from threading import Lock

from scripts.disclosures.egx_official_feed import discover, parse_public_disclosures, run_discovery_shadow


NOW = datetime(2026, 12, 18, 12, tzinfo=timezone.utc)
CIEB = [
    {"code": 299650, "headingArabic": "بيان من بنك كريدي اجريكول مصر (CIEB.CA) بخصوص مسئول علاقات المستثمرين",
     "dateStamp": "2026-12-17T16:52:20", "isin": "EGS60041C018",
     "contentArabic": '<a href="/downloads/Bulletins/348876_1.pdf">Arabic</a> <a href="/downloads/Bulletins/348876_2.pdf">English</a>'},
    {"code": 299649, "headingArabic": "بيان من بنك كريدي اجريكول مصر (CIEB.CA) بخصوص إطاره التنظيمي",
     "dateStamp": "2026-12-17T16:46:58", "isin": "EGS60041C018",
     "contentArabic": '<a href="/downloads/Bulletins/348872_1.pdf">Official document</a>'},
]

def payload(news):
    return "<script>self.__next_f.push(" + json.dumps([1, json.dumps({"disclosureNews": news})]) + ")</script>"

def records(news=CIEB):
    return parse_public_disclosures(payload(news), now=NOW)

def single_attachment_records():
    return records([{**CIEB[0], "contentArabic": '<a href="/downloads/Bulletins/348876_1.pdf">Arabic</a>'}, CIEB[1]])


def test_real_cieb_same_symbol_day_distinct_notices():
    rows = records([*CIEB, CIEB[0]])
    assert [r["announcement_id"] for r in rows] == ["egx:299650", "egx:299649"]
    assert [r["allowed_symbols"] for r in rows] == [["CIEB"], ["CIEB"]]
    assert len(rows[0]["attachments"]) == 2
    assert rows[0]["source_mirrors"] == ["https://www.egx.com.eg/downloads/Bulletins/348876_1.pdf"]
    assert rows[1]["source_url"].endswith("348872_1.pdf")
    assert rows[0]["published_date"] == rows[1]["published_date"] == "2026-12-17"

def test_official_feed_rejects_external_pdf_and_never_pays_for_missing_attachment(tmp_path):
    source = {**CIEB[0], "contentArabic": '<a href="https://attacker.test/downloads/Bulletins/348876_1.pdf">fake</a>'}
    def no_paid(_):
        raise AssertionError("no paid model work should run")
    result = run_discovery_shadow(tmp_path / "queue.sqlite3", no_paid,
                                  read_feed=lambda: records([source]), utc_now=NOW)
    assert result["status"] == "shadow_no_new_documents"

def test_concurrent_runs_share_one_cairo_day_reservation(tmp_path):
    path = tmp_path / "queue.sqlite3"
    paid = []
    lock = Lock()
    def preview(entries):
        with lock:
            paid.append(len(entries))
        return [{"status": "verified"} for _ in entries], {}
    def run():
        return run_discovery_shadow(path, preview, read_feed=single_attachment_records, utc_now=NOW)
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = {r["status"] for r in pool.map(lambda _: run(), range(2))}
    assert "shadow" in statuses
    assert statuses & {"shadow_no_new_documents", "shadow_daily_run_already_claimed"}
    assert paid == [2]
    assert run_discovery_shadow(path, preview, read_feed=single_attachment_records, utc_now=NOW + timedelta(days=1))["status"] == "shadow_no_new_documents"

def test_provider_unknown_not_retried_but_missing_pdf_can_be_rechecked_next_day(tmp_path):
    path = tmp_path / "queue.sqlite3"
    def preview(entries):
        assert len(entries) == 2
        return [{"status": "needs_review", "reason": "budget_deferred"},
                {"status": "needs_review", "reason": "source_read_failed"}], {}
    run_discovery_shadow(path, preview, read_feed=single_attachment_records, utc_now=NOW)
    with sqlite3.connect(path) as db:
        state = dict(db.execute("select announcement_id,state from disclosure_shadow_items"))
    assert sorted(state.values()) == ["needs_review", "source_unavailable"]
    def next_preview(entries):
        assert len(entries) == 1
        return [{"status": "verified"}], {}
    result = run_discovery_shadow(path, next_preview, read_feed=single_attachment_records, utc_now=NOW + timedelta(days=1))
    assert result["reviewed"] == 1 and result["verified"] == 1



def test_shadow_does_not_pay_for_partial_multi_attachment_notice(tmp_path):
    path = tmp_path / "queue.sqlite3"
    def preview(entries):
        assert [entry["announcement_id"] for entry in entries] == ["egx:299649"]
        return [{"status": "verified"}], {}
    assert run_discovery_shadow(path, preview, read_feed=records, utc_now=NOW)["verified"] == 1
    with sqlite3.connect(path) as db:
        assert dict(db.execute("select announcement_id,state from disclosure_shadow_items")) == {
            "egx:299650": "multiple_attachments", "egx:299649": "verified"
        }


def paginated_client(pages, identities):
    def handler(request):
        assert request.method == "POST"
        assert request.url == "https://beta.egx.com.eg/api/bff/egx/news-search"
        assert request.headers["x-egx-bff-request"] == "1"
        posted = json.loads(request.content)
        assert posted == {"marketSessionNews": False, "secIds": [3, 4, 5, 6, 7, 8, 16], "interval": 50,
                          "pageNumber": posted["pageNumber"], "pageSize": 50, "count": 50,
                          "dateFrom": "2026-12-11", "dateTo": "2026-12-18"}
        identities.append(posted["pageNumber"])
        return httpx.Response(200, json=pages[posted["pageNumber"] - 1])
    return httpx.Client(transport=httpx.MockTransport(handler))


def page(number, total, rows):
    return {"success": True, "data": rows, "totalCount": total, "pageSize": 50,
            "totalPages": (total + 49) // 50, "pageNumber": number}


def test_discover_follows_pages_and_does_not_truncate_to_homepage_limit():
    first = [{**CIEB[0], "code": 300000 + i} for i in range(50)]
    seen = []
    with paginated_client([page(1, 51, first), page(2, 51, [CIEB[1]])], seen) as client:
        rows = discover(now=NOW, client=client)
    assert len(rows) == 51 and seen == [1, 2]
    assert rows[-1]["announcement_id"] == "egx:299649"


@pytest.mark.parametrize("second,reason", [
    (lambda first: page(2, 51, [first[0]]), "official_search_invalid_or_overlapping_rows"),
    (lambda first: page(2, 52, [CIEB[0], CIEB[1]]), "official_search_changed_during_pagination"),
    (lambda first: page(2, 51, []), "official_search_invalid_pagination"),
])
def test_discover_rejects_incomplete_or_unstable_pagination(second, reason):
    first = [{**CIEB[0], "code": 300000 + i} for i in range(50)]
    with paginated_client([page(1, 51, first), second(first)], []) as client:
        with pytest.raises(ValueError, match=reason):
            discover(now=NOW, client=client)


def test_discover_refuses_to_report_a_truncated_window():
    first = [{**CIEB[0], "code": 300000 + i} for i in range(50)]
    seen = []
    with paginated_client([page(1, 801, first)], seen) as client:
        with pytest.raises(ValueError, match="official_search_window_exceeds_page_limit"):
            discover(now=NOW, client=client)
    assert seen == [1]


def test_structured_public_attachment_works_without_html_link():
    item = {"fileName": "348876_1.pdf", "webFlag": "Y"}
    hidden = {"fileName": "348876_9.pdf", "webFlag": "N"}
    not_a_filename = {"fileName": "other/348876_9.pdf", "webFlag": "Y"}
    rows = records([{**CIEB[0], "contentArabic": "", "attachments": [item, hidden, not_a_filename]}])
    assert rows[0]["attachments"] == ["https://beta.egx.com.eg/api/news-attachments/348876_1.pdf"]

def test_never_started_budget_item_requeues_without_retrying_unknown_calls(tmp_path):
    path = tmp_path / "deferred.sqlite"
    seen = []

    def first(entries):
        seen.extend(e["announcement_id"] for e in entries)
        return [{"status": "needs_review", "reason": "budget_deferred"},
                {"status": "needs_review", "reason": "budget_not_started"}], {}

    run_discovery_shadow(path, first, read_feed=single_attachment_records, utc_now=NOW)

    def second(entries):
        assert [e["announcement_id"] for e in entries] == [seen[1]]
        return [{"status": "verified"}], {}

    result = run_discovery_shadow(path, second, read_feed=single_attachment_records,
                                  utc_now=NOW + timedelta(days=1))
    assert result["verified"] == 1


@pytest.mark.parametrize(("stamp", "now", "expected"), [
    ("2026-12-17T22:52:20", datetime(2026, 12, 17, 21, tzinfo=timezone.utc), "2026-12-17"),
    ("2026-07-15T21:52:20", datetime(2026, 7, 15, 20, tzinfo=timezone.utc), "2026-07-15"),
    ("2026-12-17T22:52:20Z", NOW, "2026-12-18"),
    ("2026-12-17T22:52:20+03:00", NOW, "2026-12-17"),
    ("2026-12-18T00:30:00+03:00", NOW, "2026-12-17"),
])
def test_discovery_uses_egypt_wall_time_only_for_stamps_without_offset(stamp, now, expected):
    rows = parse_public_disclosures(payload([{**CIEB[0], "dateStamp": stamp}]), now=now)
    assert [r["published_date"] for r in rows] == [expected]
