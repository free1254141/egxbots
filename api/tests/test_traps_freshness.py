"""Freshness guard for price traps (2026-12-28 incident).

Traps dated 2026-12-24 were shown as current on 2026-12-28 because neither
traps reader checked the cache row against the last completed session and
the traps sync was not a registered daily-job step.
"""

from datetime import date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from api.daily_continuation import stage_decision
from api.trap_detector import (
    last_completed_session,
    sync_daily_traps_to_market_cache,
    traps_freshness,
)

CAIRO = ZoneInfo("Africa/Cairo")
RIYADH = ZoneInfo("Asia/Riyadh")


def test_last_completed_session_after_close_is_today():
    # Monday 2026-12-28 17:19 Cairo (incident time): session completed.
    now = datetime(2026, 12, 28, 17, 19, tzinfo=CAIRO)
    assert last_completed_session("egx", now=now) == "2026-12-28"


def test_last_completed_session_before_close_is_previous_session():
    # Monday before the close: Sunday 2026-12-27 is the last completed one.
    now = datetime(2026, 12, 28, 9, 0, tzinfo=CAIRO)
    assert last_completed_session("egx", now=now) == "2026-12-27"
    # During the session the close-based snapshot is still Sunday's.
    now = datetime(2026, 12, 28, 12, 0, tzinfo=CAIRO)
    assert last_completed_session("egx", now=now) == "2026-12-27"


def test_last_completed_session_skips_weekend_and_confirmed_closure():
    # Saturday 2026-12-26 -> Thursday 2026-12-24.
    now = datetime(2026, 12, 26, 18, 0, tzinfo=CAIRO)
    assert last_completed_session("egx", now=now) == "2026-12-24"
    # Sunday 2026-10-11 before open; Thu 2026-10-08 is a confirmed closure,
    # so the last completed session is Wednesday 2026-10-07.
    now = datetime(2026, 10, 11, 9, 0, tzinfo=CAIRO)
    assert last_completed_session("egx", now=now) == "2026-10-07"


def test_last_completed_session_tasi_and_unknown_market():
    now = datetime(2026, 12, 28, 16, 0, tzinfo=RIYADH)
    assert last_completed_session("tasi", now=now) == "2026-12-28"
    now = datetime(2026, 12, 28, 12, 0, tzinfo=RIYADH)
    assert last_completed_session("tasi", now=now) == "2026-12-27"
    assert last_completed_session("uae", now=now) is None


def test_traps_freshness_incident_row_is_stale():
    now = datetime(2026, 12, 28, 17, 42, tzinfo=CAIRO)
    verdict = traps_freshness("2026-12-24", "egx", now=now)
    assert verdict == {"stale": True, "expectedSession": "2026-12-28"}
    assert traps_freshness("2026-12-28", "egx", now=now)["stale"] is False
    assert traps_freshness(None, "egx", now=now)["stale"] is True
    assert traps_freshness("not-a-date", "egx", now=now)["stale"] is True
    # Unknown market: freshness unprovable, never blocks the reader.
    assert traps_freshness("2020-01-01", "uae", now=now)["stale"] is False


class _Query:
    def __init__(self, db, table):
        self.db, self.table = db, table
        self.filters = {}

    def select(self, *_a, **_k):
        return self

    def eq(self, col, val):
        self.filters[col] = val
        return self

    def order(self, *_a, **_k):
        return self

    def limit(self, *_a, **_k):
        return self

    def upsert(self, payload, **_k):
        self.db.upserts.append(payload)
        return self

    def execute(self):
        rows = self.db.tables.get(self.table, [])
        matched = [
            r for r in rows
            if all(str(r.get(k)) == str(v) for k, v in self.filters.items())
        ]
        return SimpleNamespace(data=matched)


class _FakeSupabase:
    def __init__(self, tables):
        self.tables = tables
        self.upserts = []

    def table(self, name):
        return _Query(self, name)


def _sync_db(as_of):
    indicator = {
        "symbol": "COMI", "exchange": "EGX", "date": as_of, "close": 100.0,
        "change_pct": 1.0, "rsi_14": 50.0, "r_vol": 1.2, "ema_20": 100.0,
        "sma_20": 100.0, "bb_upper": 105.0, "bb_lower": 99.0,
        "egx_ai_score": 0.5,
    }
    bar = {
        "symbol": "COMI", "exchange": "EGX", "date": as_of,
        "open": 98.0, "high": 101.0, "low": 95.0, "close": 100.0,
    }
    return _FakeSupabase({
        "stock_technical_indicators": [indicator],
        "stock_prices": [bar],
        "market_cache": [],
    })


def test_sync_reports_ok_when_indicators_cover_last_completed_session():
    expected = last_completed_session("egx")
    db = _sync_db(expected)
    result = sync_daily_traps_to_market_cache(db)
    assert result["ok"] is True
    assert result["stale"] is False
    assert result["asOf"] == expected
    assert result["bearTraps"] == 1
    assert {u["cache_key"] for u in db.upserts} == {
        "daily_traps_snapshot", "scanner_traps_EGX",
    }


def test_sync_reports_failure_when_indicators_lag():
    expected = date.fromisoformat(last_completed_session("egx"))
    lagging = (expected - timedelta(days=4)).isoformat()
    db = _sync_db(lagging)
    result = sync_daily_traps_to_market_cache(db)
    # Snapshot still persisted (latest available) but never reported ok:
    # the daily job records this as a failed traps_sync step.
    assert result["ok"] is False
    assert result["stale"] is True
    assert result["expectedSession"] == expected.isoformat()
    assert "older than last completed session" in result["message"]
    assert len(db.upserts) == 2


def test_traps_sync_stage_decision():
    ready = [
        {"step": "sync_prices", "status": "success",
         "details": "Synced 284/284 symbols"},
        {"step": "calculate_indicators", "status": "success"},
    ]
    assert stage_decision(ready, "traps_sync", "close")[0] == "execute"
    # Close-only: omitted from intraday continuations.
    assert stage_decision(ready, "traps_sync", "morning")[0] == "done"
    # Blocked until prices and indicators are usable, like its peers.
    assert stage_decision([], "traps_sync", "close")[0] == "blocked"
    indicators_failed = [
        ready[0], {"step": "calculate_indicators", "status": "failed"},
    ]
    assert stage_decision(indicators_failed, "traps_sync", "close")[0] == "blocked"
    # A confirmed success is never replayed on continuation.
    done = ready + [{"step": "traps_sync", "status": "success"}]
    assert stage_decision(done, "traps_sync", "close")[0] == "done"


def test_daily_job_registers_traps_sync_step():
    # The runner is too heavy to execute offline; pin the registration so the
    # sync cannot silently regress to print-only.
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[2]
    source = (root / "api" / "daily_bot_run.py").read_text(encoding="utf-8")
    assert "_stage_needed('traps_sync')" in source
    assert '_start_step("traps_sync"' in source
    assert '_record_step(\n                    "traps_sync",' in source
    assert '_record_step("traps_sync", False' in source
