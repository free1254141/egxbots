from datetime import datetime, timedelta, timezone

import pytest

from scripts.disclosures import grounded_sources as sources
from scripts.disclosures.grounded_sources import _publish_verified, grounded_identifiers, run_grounded_live

NOW = datetime(2026, 12, 18, 12, tzinfo=timezone.utc)
SOURCE_HASH = "a" * 64
SRC = "https://www.egx.com.eg/downloads/Bulletins/347693_1.pdf"


def feed_records():
    return [{
        "announcement_id": "egx:298276",
        "announcement_url": "https://beta.egx.com.eg/ar/news/298276",
        "source_url": SRC,
        "attachments": [SRC],
        "title": "Official test filing",
        "published_date": "2026-11-19",
        "allowed_symbols": ["ORAS"],
    }]


def verified_outcome():
    record = {
        "symbol": "ORAS", "company_name": "Orascom Construction PLC", "disclosure_type": "material_event",
        "disclosure_date": "2026-11-19", "title": "Official test filing",
        "ai_summary": "summary", "sentiment": "neutral", "action_type": "none", "shares_count": None,
        "stake_before": None, "stake_after": None, "party_name": "SUEZ", "party_role": "EPC partner",
        "source_url": SRC,
        "metadata": {"grounded_disclosure": {
            "status": "verified", "source_kind": "official", "source_hash": SOURCE_HASH,
            "source_url": SRC, "facts": {"symbol": {"value": "ORAS", "page": 1, "quote": "ORAS"}},
            "transaction_status": "not_applicable", "quantity": None, "unit": None,
        }},
    }
    return {
        "source_url": SRC, "status": "verified", "facts": record["metadata"]["grounded_disclosure"]["facts"],
        "evidence": record["metadata"]["grounded_disclosure"]["facts"], "source_hash": SOURCE_HASH,
        "summary_ar": "summary", "op": "new", "previous_id": None, "revision": None,
        "pages": [{"page": 1, "text": "ORAS official text", "method": "text"}],
        "record": record,
    }


class _Result:
    def __init__(self, data):
        self.data = data


class _Query:
    def __init__(self, client):
        self.client = client
        self._rows = []
        self._is_insert = False

    def select(self, *args, **kwargs):
        return self

    def eq(self, *args, **kwargs):
        return self

    def limit(self, *args, **kwargs):
        return self

    def insert(self, row):
        self.client.inserted.append(row)
        self._is_insert = True
        if self.client.insert_error:
            raise RuntimeError(self.client.insert_error)
        return self

    def execute(self):
        if getattr(self, "_is_insert", False):
            self._is_insert = False
            return _Result(self.client.inserted[-1:])
        return _Result(self.client.existing)


class _Rpc:
    def __init__(self, client, name, params):
        self.client = client
        self.name = name
        self.params = params

    def execute(self):
        self.client.calls.append((self.name, self.params))
        if self.client.rpc_error:
            raise RuntimeError(self.client.rpc_error)
        if self.client.fail_rpc:
            raise RuntimeError("rpc failed")
        return _Result(7)


class FakeClient:
    def __init__(self, existing=None, fail_rpc=False, rpc_error=None, insert_error=None):
        self.existing = existing or []
        self.fail_rpc = fail_rpc
        self.rpc_error = rpc_error
        self.insert_error = insert_error
        self.calls = []
        self.inserted = []

    def table(self, name):
        assert name == "egx_disclosures"
        q = _Query(self)
        q._is_insert = False
        return q

    def rpc(self, name, params):
        return _Rpc(self, name, params)


def test_publish_verified_uses_idempotent_rpc_and_official_source():
    client = FakeClient()
    entry = feed_records()[0]
    outcome = verified_outcome()
    published = _publish_verified(client, entry, outcome)
    assert published["publish_status"] == "published"
    assert published["revision_id"] == 7
    row_id, op_id = grounded_identifiers("egx:298276", SOURCE_HASH)
    assert published["row_id"] == row_id
    rpc_name, params = client.calls[0]
    assert rpc_name == "apply_egx_disclosure_revision"
    assert params["p_operation_id"] == op_id
    assert params["p_disclosure_id"] == row_id
    assert params["p_expected"] is None
    assert params["p_changes"]["source_url"] == SRC
    assert params["p_changes"]["metadata"]["grounded_disclosure"]["status"] == "verified"
    assert params["p_source"]["source_kind"] == "official"
    assert params["p_source"]["source_hash"] == SOURCE_HASH
    assert params["p_source"]["pages"] == outcome["pages"]


def test_publish_falls_back_to_direct_insert_only_when_rpc_is_missing():
    entry = feed_records()[0]
    missing = FakeClient(rpc_error="Could not find the function public.apply_egx_disclosure_revision(p_operation_id, p_disclosure_id, p_expected, p_changes, p_source) in the schema cache (PGRST202)")
    result = _publish_verified(missing, entry, verified_outcome())
    assert result["publish_status"] == "published" and result["publish_channel"] == "direct_insert"
    assert len(missing.inserted) == 1
    row = missing.inserted[0]
    row_id, _ = grounded_identifiers("egx:298276", SOURCE_HASH)
    assert row["id"] == row_id and row["source_url"] == SRC
    assert row["metadata"]["grounded_disclosure"]["source_hash"] == SOURCE_HASH
    rejected = FakeClient(rpc_error="Verified source provenance is required")
    with pytest.raises(RuntimeError):
        _publish_verified(rejected, entry, verified_outcome())
    assert rejected.inserted == []



def test_publish_verified_detects_existing_rows_and_rejects_unsafe_sources():
    entry = feed_records()[0]
    outcome = verified_outcome()
    row_id, _ = grounded_identifiers("egx:298276", SOURCE_HASH)
    same = FakeClient(existing=[{"id": row_id, "source_url": SRC, "metadata": outcome["record"]["metadata"]}])
    assert _publish_verified(same, entry, outcome)["publish_status"] == "already_published"
    assert same.calls == []
    different = FakeClient(existing=[{"id": row_id, "metadata": {"grounded_disclosure": {"status": "verified", "source_hash": "b" * 64}}}])
    result = _publish_verified(different, entry, outcome)
    assert result["publish_status"] == "exists_skipped" and different.calls == []
    bad = verified_outcome()
    bad["source_url"] = "https://example.com/fake.pdf"
    bad["record"]["source_url"] = bad["source_url"]
    with pytest.raises(ValueError):
        _publish_verified(FakeClient(), entry, bad)


def test_live_daily_publishes_once_and_keeps_daily_claim(tmp_path, monkeypatch):
    client = FakeClient()
    monkeypatch.setattr(sources, "preview_manifest", lambda entries, **kw: [
        kw["publish_verified"](entry, verified_outcome()) for entry in entries
    ])
    ledger = tmp_path / "state.sqlite"
    first = run_grounded_live(client, ledger_path=str(ledger), read_feed=feed_records, utc_now=NOW)
    assert first["status"] == "live"
    assert first["added"] == 1 and first["published"] == 1 and first["verified"] == 1
    assert len(client.calls) == 1
    second = run_grounded_live(client, ledger_path=str(ledger), read_feed=feed_records, utc_now=NOW)
    assert second["status"] in ("live_no_new_documents", "live_daily_run_already_claimed")
    assert len(client.calls) == 1
    next_day = run_grounded_live(client, ledger_path=str(ledger), read_feed=feed_records,
                                 utc_now=NOW + timedelta(days=1))
    assert "no_new_documents" in next_day["status"]
    assert next_day["added"] == 0 and len(client.calls) == 1


def test_live_publish_failure_requeues_for_next_day(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "preview_manifest", lambda entries, **kw: [
        kw["publish_verified"](entry, verified_outcome()) for entry in entries
    ])
    failing = FakeClient(fail_rpc=True)
    ledger = tmp_path / "state.sqlite"
    first = run_grounded_live(failing, ledger_path=str(ledger), read_feed=feed_records, utc_now=NOW)
    assert first["status"] == "live" and first["added"] == 0 and first["published"] == 0
    assert len(failing.calls) == 1
    good = FakeClient()
    retry = run_grounded_live(good, ledger_path=str(ledger), read_feed=feed_records,
                              utc_now=NOW + timedelta(days=1))
    assert retry["published"] == 1 and len(good.calls) == 1


def test_live_download_failure_stays_unavailable_without_publish(tmp_path, monkeypatch):
    client = FakeClient()
    monkeypatch.setattr(sources, "preview_manifest", lambda entries, **kw: [
        {"source_url": SRC, "status": "needs_review", "reason": "source_read_failed"} for _ in entries
    ])
    ledger = tmp_path / "state.sqlite"
    result = run_grounded_live(client, ledger_path=str(ledger), read_feed=feed_records, utc_now=NOW)
    assert result["status"] == "live" and result["added"] == 0
    assert result["source_unavailable"] == 1 and client.calls == []


def test_daily_job_is_grounded_only(monkeypatch):
    from jobs import daily_disclosures_sync as job
    called = {}
    monkeypatch.setenv("EGX_GROUNDED_DISCLOSURES_MODE", "live")
    monkeypatch.setattr(sources, "run_grounded_live", lambda client: (called.setdefault("live", True), {"added": 3})[1])
    monkeypatch.setattr(job, "_stored_context_client", lambda timeout=25: object())
    assert job.run_daily_sync() == {"added": 3}
    assert called["live"] is True
    monkeypatch.setenv("EGX_GROUNDED_DISCLOSURES_MODE", "off")
    with pytest.raises(ValueError):
        job.run_daily_sync()



class _RacingQuery(_Query):
    def execute(self):
        self.client.reads += 1
        if self.client.reads == 1:
            return _Result([])
        if self.client.read_error:
            raise RuntimeError("read unavailable")
        return _Result(self.client.winner)


class _RacingClient(FakeClient):
    def __init__(self, winner, read_error=False):
        super().__init__(
            rpc_error="Could not find the function public.apply_egx_disclosure_revision (PGRST202)",
            insert_error='duplicate key value violates unique constraint "egx_disclosures_pkey" (23505)',
        )
        self.winner = winner
        self.read_error = read_error
        self.reads = 0

    def table(self, name):
        assert name == "egx_disclosures"
        return _RacingQuery(self)


def _winning_row():
    row_id, _ = grounded_identifiers("egx:298276", SOURCE_HASH)
    return {"id": row_id, "source_url": SRC, "metadata": verified_outcome()["record"]["metadata"]}


def test_direct_insert_race_acknowledges_only_matching_verified_winner():
    client = _RacingClient([_winning_row()])
    result = _publish_verified(client, feed_records()[0], verified_outcome())
    assert client.reads == 2
    assert result["publish_status"] == "already_published"
    assert result["_ledger_state"] == "published"


@pytest.mark.parametrize("change", ["hash", "status", "source_url", "grounded_url"])
def test_direct_insert_race_conflicting_winner_needs_review(change):
    row = _winning_row()
    grounding = row["metadata"]["grounded_disclosure"]
    if change == "hash":
        grounding["source_hash"] = "b" * 64
    elif change == "status":
        grounding["status"] = "unverified"
    elif change == "source_url":
        row["source_url"] = "https://www.egx.com.eg/downloads/Bulletins/other.pdf"
    else:
        grounding["source_url"] = "https://www.egx.com.eg/downloads/Bulletins/other.pdf"
    client = _RacingClient([row])
    result = _publish_verified(client, feed_records()[0], verified_outcome())
    assert result["publish_status"] == "exists_skipped"
    assert result["_ledger_state"] == "needs_review"
    assert client.reads == 2


@pytest.mark.parametrize("winner", [[], None, {}, [{"id": "wrong"}], [None]])
def test_direct_insert_race_missing_or_malformed_winner_never_succeeds(winner):
    client = _RacingClient(winner)
    with pytest.raises(RuntimeError, match="Cannot verify concurrent disclosure insert"):
        _publish_verified(client, feed_records()[0], verified_outcome())
    assert client.reads == 2


def test_direct_insert_race_read_failure_never_succeeds():
    client = _RacingClient([], read_error=True)
    with pytest.raises(RuntimeError, match="read unavailable"):
        _publish_verified(client, feed_records()[0], verified_outcome())
    assert client.reads == 2


@pytest.mark.parametrize("winner,expected_state", [
    ("matching", "published"), ("conflict", "needs_review"),
    ("missing", "publish_retry"), ("read_error", "publish_retry"),
])
def test_live_race_persists_verified_winner_or_review_or_retry(tmp_path, monkeypatch, winner, expected_state):
    import json
    import sqlite3

    row = _winning_row()
    if winner == "conflict":
        row["metadata"]["grounded_disclosure"]["source_hash"] = "b" * 64
    client = _RacingClient([row] if winner in {"matching", "conflict"} else [],
                           read_error=winner == "read_error")
    monkeypatch.setattr(sources, "preview_manifest", lambda entries, **kw: [
        kw["publish_verified"](entry, verified_outcome()) for entry in entries
    ])
    ledger = tmp_path / "state.sqlite"
    result = run_grounded_live(client, ledger_path=str(ledger), read_feed=feed_records, utc_now=NOW)
    # A matching concurrent insert is already published, so this run adds no new row.
    assert result["published"] == 0 and result["added"] == 0
    with sqlite3.connect(ledger) as db:
        state, payload, outcome = db.execute(
            "select state, payload, outcome from disclosure_shadow_items"
        ).fetchone()
    assert state == expected_state
    assert json.loads(payload)["source_url"] == SRC
    saved = json.loads(outcome)
    assert saved["source_url"] == SRC
    assert saved["source_hash"] == SOURCE_HASH
    assert saved["record"]["metadata"]["grounded_disclosure"]["facts"] == verified_outcome()["facts"]
    assert saved["pages"] == verified_outcome()["pages"]
    if winner in {"missing", "read_error"}:
        assert result["publish_failed"] == 1
        assert saved["reason"] == "publish_failed"
        assert result["queue_states"] == {"publish_retry": 1}
        good = FakeClient()
        retry = run_grounded_live(good, ledger_path=str(ledger), read_feed=feed_records,
                                  utc_now=NOW + timedelta(days=1))
        assert retry["published"] == 1 and len(good.calls) == 1
        assert good.calls[0][1]["p_operation_id"] == grounded_identifiers("egx:298276", SOURCE_HASH)[1]
        with sqlite3.connect(ledger) as db:
            assert db.execute("select state from disclosure_shadow_items").fetchone()[0] == "published"
    else:
        retry = run_grounded_live(FakeClient(), ledger_path=str(ledger), read_feed=feed_records,
                                  utc_now=NOW + timedelta(days=1))
        assert retry["published"] == 0
