from datetime import datetime, timezone
import sqlite3

import pytest

from jobs.daily_disclosures_sync import disclosure_step_result
from scripts.disclosures.egx_official_feed import run_discovery_shadow
from scripts.disclosures import grounded_sources as sources

NOW = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)
SRC = "https://beta.egx.com.eg/api/news-attachments/123_1.pdf"


def test_live_status_reports_zero_due_to_source_failure_as_failed():
    ok, detail, count, evidence = disclosure_step_result({"status": "live", "added": 0,
        "reviewed": 10, "source_unavailable": 10, "needs_review": 10})
    assert not ok and count == 0 and "source_unavailable=10" in detail
    assert evidence["source_unavailable"] == 10


def test_shadow_is_skipped():
    assert disclosure_step_result({"status": "shadow"})[:2] == (True, "Skipped: shadow; added=0; ")


@pytest.mark.parametrize("status", ["live_daily_run_already_claimed", "live_no_new_documents"])
def test_no_new_or_claimed_is_skipped(status):
    # A skipped paid run or empty batch is not evidence of a completed queue.
    result = lambda payload: disclosure_step_result(payload, utc_now=NOW)
    assert not result({"status": status})[0]
    fresh = {"status": status, "feed_checked_at": NOW.isoformat(), "feed_cairo_day": "2026-12-22",
             "queue_states": {"published": 2}}
    assert result(fresh)[:2] == (True, f"Skipped: {status}; added=0; ")
    for key in ("queued", "reserved", "source_unavailable", "publish_retry", "needs_review", "multiple_attachments"):
        assert not result({**fresh, "queue_states": {"published": 2, key: 1}})[0]
    assert not result({**fresh, "feed_cairo_day": "2026-12-21"})[0]
    assert not result({**fresh, "feed_checked_at": "not an ISO timestamp"})[0]
    assert not result({**fresh, "feed_checked_at": "2026-12-22T12:00:00"})[0]
    assert not result({**fresh, "feed_checked_at": "2026-12-22T13:00:00+00:00"})[0]
    for invalid_queue in (None, {"published": -1}, {"published": True}, {"queued": "1"}, {"unknown": 1}):
        assert not result({**fresh, "queue_states": invalid_queue})[0]
    # 22:30 UTC is already the next Cairo date.
    assert result({**fresh, "feed_checked_at": "2026-12-21T22:30:00+00:00"})[0]
    assert not result({**fresh, "feed_checked_at": "2026-12-22T22:30:00+00:00"})[0]
    # A previous date's internally consistent evidence is still not fresh today.
    assert not result({**fresh, "feed_checked_at": "2026-12-21T12:00:00+00:00",
                       "feed_cairo_day": "2026-12-21"})[0]


def test_actual_feed_result_to_default_scheduler_status(tmp_path):
    # Empty feed completes the actual grounded live producer without touching a provider or DB.
    current = datetime.now(timezone.utc)
    payload = sources.run_grounded_live(object(), ledger_path=str(tmp_path / "current.sqlite"),
                                        read_feed=lambda: [], utc_now=current)
    assert payload["status"] == "live_no_new_documents" and payload["queue_states"] == {}
    assert disclosure_step_result(payload)[0]
    # The same status on a current, checked feed cannot be called successful with an unresolved paid queue.
    queued = [{"announcement_id": f"egx:{i}", "published_date": "2026-12-22",
               "source_url": SRC, "attachments": [SRC]} for i in range(25)]
    path = tmp_path / "claimed.sqlite"
    run_discovery_shadow(path, lambda entries: ([{"status": "verified"} for _ in entries], {"calls": 1}),
                         read_feed=lambda: queued, utc_now=NOW, prioritize_recent=True)
    claimed = sources.run_grounded_live(object(), ledger_path=str(path), read_feed=lambda: queued, utc_now=NOW)
    assert claimed["status"] == "live_daily_run_already_claimed"
    assert claimed["queue_states"] == {"verified": 20, "queued": 5}
    ok, _, _, details = disclosure_step_result(claimed, utc_now=NOW)
    assert not ok and details["queue_incomplete"] is True


def test_only_complete_published_or_already_published_succeeds():
    assert disclosure_step_result({"status": "live", "reviewed": 2, "added": 1, "already_published": 1})[0]
    assert not disclosure_step_result({"status": "live", "reviewed": 2, "added": 1, "publish_failed": 1})[0]
    assert not disclosure_step_result({"status": "live_official_feed_unavailable", "added": 0})[0]
    assert not disclosure_step_result({"added": 0})[0]


def test_live_batch_interleaves_current_previous_and_oldest(tmp_path):
    records = [{"announcement_id": f"egx:{i}", "published_date": day,
                "source_url": SRC, "attachments": [SRC]} for day, start in
               [("2026-12-15", 100), ("2026-12-21", 200), ("2026-12-22", 300)]
               for i in range(start, start + 25)]
    selected = []
    def process(entries):
        selected.extend(entries)
        return [{"status": "verified"} for _ in entries], {}
    result = run_discovery_shadow(tmp_path / "q.sqlite", process, read_feed=lambda: records,
                                  utc_now=NOW, prioritize_recent=True)
    assert len(selected) == 20 and len({x["announcement_id"] for x in selected}) == 20
    assert {x["published_date"] for x in selected[:4]} == {"2026-12-15", "2026-12-21", "2026-12-22"}
    assert result["queue_states"] == {"queued": 55, "verified": 20}
    assert [sum(x["published_date"] == d for x in selected) for d in
            ("2026-12-22", "2026-12-21", "2026-12-15")] == [5, 5, 10]


@pytest.mark.parametrize("today_n,prior_n,older_n,expected", [
    (25, 25, 30, (5, 5, 10)),     # every bucket has abundant work
    (25, 2, 30, (8, 2, 10)),     # borrow spare prior slots for today
    (2, 25, 30, (2, 8, 10)),     # borrow spare today slots for recent prior
    (0, 25, 30, (0, 10, 10)),
    (25, 0, 30, (10, 0, 10)),    # seven-day-old backlog does not occupy recent prior slots
    (0, 0, 30, (0, 0, 20)),      # no recent work: oldest may take all twenty
    (2, 3, 0, (2, 3, 0)),        # no oldest work and fewer than twenty in all
    (25, 25, 0, (5, 15, 0)),     # oldest half borrows from distinct prior rows
    (25, 0, 0, (20, 0, 0)),
    (0, 25, 0, (0, 20, 0)),
])
def test_recent_slots_borrow_and_oldest_is_bounded(tmp_path, today_n, prior_n, older_n, expected):
    today, prior, old = "2026-12-22", "2026-12-19", "2026-12-15"
    # The recent prior date is separated by a weekend-sized three-day gap.
    rows = [{"announcement_id": f"egx:{i}", "published_date": d, "source_url": SRC, "attachments": [SRC]}
            for d, first, count in ((old, 100, older_n), (prior, 200, prior_n), (today, 300, today_n))
            for i in range(first, first + count)]
    selected = []
    def process(entries):
        selected.extend(entries)
        return [{"status": "verified"} for _ in entries], {}
    run_discovery_shadow(tmp_path / "q.sqlite", process, read_feed=lambda: rows,
                         utc_now=NOW, prioritize_recent=True)
    assert len(selected) == min(20, len(rows))
    assert len({x["announcement_id"] for x in selected}) == len(selected)
    assert tuple(sum(x["published_date"] == d for x in selected) for d in (today, prior, old)) == expected


def test_recent_prior_window_includes_six_days_and_excludes_seven():
    # Directly exercise durable queue allocation across the boundary, not just the date arithmetic.
    import tempfile
    from pathlib import Path
    rows = [{"announcement_id": f"egx:{i}", "published_date": d, "source_url": SRC, "attachments": [SRC]}
            for d, first in (("2026-12-15", 100), ("2026-12-16", 200), ("2026-12-22", 300))
            for i in range(first, first + 25)]
    chosen = []
    def process(entries):
        chosen.extend(entries)
        return [{"status": "verified"} for _ in entries], {}
    with tempfile.TemporaryDirectory() as tmp:
        run_discovery_shadow(Path(tmp) / "boundary.sqlite", process, read_feed=lambda: rows,
                             utc_now=NOW, prioritize_recent=True)
    assert [x["published_date"] for x in chosen[:4]] == ["2026-12-22", "2026-12-15", "2026-12-16", "2026-12-15"]
    assert [sum(x["published_date"] == d for x in chosen) for d in
            ("2026-12-22", "2026-12-16", "2026-12-15")] == [5, 5, 10]


def test_pre_model_budget_exhaustion_stays_retryable():
    def read(_): raise sources.BudgetExhausted("source deadline")
    result = sources.preview_manifest([{"source_url": SRC}], lambda *_: pytest.fail("no paid call"), read=read)
    assert result[0]["reason"] == "budget_not_started"


def test_related_context_failure_does_not_pay_and_remains_retryable(tmp_path):
    def related(_): raise RuntimeError("context unavailable")
    result = sources.preview_manifest([{"source_url": SRC}], lambda *_: pytest.fail("no paid call"),
                                      read=lambda _: {"source_url": SRC}, related_reader=related)
    assert result[0]["reason"] == "related_context_unavailable"
    def process(entries): return result, {}
    from contextlib import closing
    path = tmp_path / "ledger.sqlite"
    run_discovery_shadow(path, process, read_feed=lambda: [{"announcement_id": "egx:1", "source_url": SRC,
                        "published_date": "2026-12-22"}], utc_now=NOW)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("select state from disclosure_shadow_items").fetchone()[0] == "queued"


def test_source_diagnostics_classifies_ocr_without_leaking_provider_text():
    def read(_):
        try: raise ValueError("unreadable page or OCR unavailable")
        except ValueError as exc: raise ValueError("official and mirror PDF unavailable") from exc
    result = sources.preview_manifest([{"source_url": SRC}], lambda *_: pytest.fail("no call"), read=read)
    assert result[0]["source_failure"] == "ocr_or_unreadable"



def test_unpaid_source_pass_can_retry_different_filings_but_paid_pass_locks_day(tmp_path):
    records = [{"announcement_id": f"egx:{i}", "published_date": "2026-12-22", "source_url": SRC}
               for i in range(45)]
    path = tmp_path / "daily.sqlite"
    seen = set()
    def failed(entries):
        seen.update(x["announcement_id"] for x in entries)
        return [{"reason": "source_read_failed", "status": "needs_review"} for _ in entries], {"calls": 0}
    first = run_discovery_shadow(path, failed, read_feed=lambda: records, utc_now=NOW, prioritize_recent=True)
    assert first["paid_claim_released"] and len(seen) == 20
    def paid(entries):
        assert not seen.intersection(x["announcement_id"] for x in entries)
        return [{"status": "verified"} for _ in entries], {"calls": 1}
    second = run_discovery_shadow(path, paid, read_feed=lambda: records, utc_now=NOW, prioritize_recent=True)
    assert not second["paid_claim_released"] and second["verified"] == 20
    third = run_discovery_shadow(path, lambda _: pytest.fail("daily model limit"), read_feed=lambda: records,
                                 utc_now=NOW, prioritize_recent=True)
    assert third["status"] == "shadow_daily_run_already_claimed"


def test_zero_call_pass_limited_to_three_attempts(tmp_path):
    records = [{"announcement_id": f"egx:{i}", "published_date": "2026-12-22", "source_url": SRC}
               for i in range(80)]
    path = tmp_path / "daily.sqlite"
    def failed(entries):
        return [{"reason": "source_read_failed", "status": "needs_review"} for _ in entries], {"calls": 0}
    for _ in range(3):
        assert run_discovery_shadow(path, failed, read_feed=lambda: records, utc_now=NOW,
                                    prioritize_recent=True)["paid_claim_released"]
    fourth = run_discovery_shadow(path, lambda _: pytest.fail("bounded retries"), read_feed=lambda: records,
                                  utc_now=NOW, prioritize_recent=True)
    assert fourth["claim_reason"] == "bounded_source_attempts_exhausted"
