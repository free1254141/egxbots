"""Offline QA for the bounded pre-market roster history lane."""
from datetime import date, datetime, timedelta, timezone
import json
import socket
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pandas as pd
from api import daily_recovery_state
from api import egx_inventory as inv
from api.egx_trading_calendar import is_egx_session

NOW = datetime.fromisoformat("2026-12-30T02:10:00+00:00")
PRIOR = date(2026, 12, 29)
ELIGIBLE = ("AAA", "BBB", "CCC")


def price_frame(symbol, last=PRIOR, include_future=True):
    index = pd.DatetimeIndex([
        day for i in range(50, -1, -1)
        if is_egx_session(day := last - timedelta(days=i))
    ])
    if include_future:
        index = index.append(pd.DatetimeIndex([last + timedelta(days=1)]))
    return pd.DataFrame({"symbol": f"EGX:{symbol}", "open": 10.0, "high": 11.0,
                         "low": 9.0, "close": 10.0, "volume": 100}, index=index)


class Query:
    def __init__(self, db, table):
        self.db, self.table = db, table
        self.filters = {}
        self.maximum = self.order_on = None
        self.price_insert = None
        self.border = []

    def select(self, *_args, **_kwargs): return self
    def order(self, key, desc=False): self.order_on = (key, desc); return self
    def limit(self, maximum): self.maximum = maximum; return self
    def eq(self, key, val): self.filters[key] = {val}; return self
    def in_(self, key, vals): self.filters[key] = set(vals); return self
    def gte(self, key, val): self.border.append((key, val, 'gte')); return self
    def lt(self, key, val): self.border.append((key, val, 'lt')); return self
    def lte(self, key, val): self.border.append((key, val, 'lte')); return self

    def upsert(self, rows, **options):
        assert self.table == "stock_prices"
        assert options["on_conflict"] == "symbol,exchange,date" and options["ignore_duplicates"]
        self.price_insert = rows
        return self

    def execute(self):
        table = self.db.tables.setdefault(self.table, [])
        if self.price_insert:
            self.db.writes.append(self.price_insert)
            existing = {(r["symbol"], r["exchange"], r["date"]) for r in table}
            table.extend(r for r in self.price_insert if (r["symbol"], r["exchange"], r["date"]) not in existing)
        rows = [r for r in table if all(r.get(k) in v for k, v in self.filters.items()) and all(
            (r[k] >= v if direction == "gte" else r[k] < v if direction == "lt" else r[k] <= v)
            for k, v, direction in self.border)]
        if self.order_on:
            key, reverse = self.order_on
            rows.sort(key=lambda row: row[key], reverse=reverse)
        return SimpleNamespace(data=rows[:self.maximum], count=len(rows))


class BootstrapTests(unittest.TestCase):
    def setUp(self):
        known = [f"ST{i:03d}" for i in range(100)]
        registry = known + list(ELIGIBLE) + ["OLDX"]
        steps = [{"step": "sync_prices", "status": "failed",
                  "coverage": {"scope": "exchange", "session": PRIOR.isoformat(), "success": 99, "total": 100},
                  "verified_quotes": dict.fromkeys(known[:-1], "2026-12-29T15:10:00+00:00"),
                  "failed_symbols": [f"{known[-1]}.EGX"]}]
        self.tables = {
            "market_cache": [{"cache_key": inv.CACHE_KEY, "country": "Egypt", "payload": {
                "metadata": {"source": "EODHD", "count": len(registry), "week_start": "2026-12-27",
                             "fetched_at": "2026-12-27T02:10:00+02:00"},
                "rows": [{"Symbol": symbol, "Name": symbol} for symbol in registry]}}],
            "daily_job_runs": [{"job_type": "daily_bot", "status": "completed",
                                "started_at": "2026-12-29T15:00:00+00:00", "steps": json.dumps(steps)}],
            "stock_fundamentals": [{"symbol": s, "exchange": "EGX", "data": {
                "isListed": True, "listingStatus": "listed" if s in ELIGIBLE else "suspended"}}
                for s in list(ELIGIBLE) + ["OLDX"]],
            "stocks": [{"symbol": s, "exchange": "EGX", "is_active": True,
                        "created_at": "2026-11-29T15:00:00+00:00"} for s in list(ELIGIBLE) + ["OLDX"]],
        }
        self.writes, self.calls = [], []
        self.checkpoint = None
        self.now = NOW
        for change in (
            patch.object(socket.socket, 'connect', side_effect=AssertionError("no network")),
            patch.object(socket.socket, 'connect_ex', side_effect=AssertionError("no network")),
            patch.object(daily_recovery_state, 'read_checkpoint', side_effect=lambda *_: self.checkpoint),
            patch.object(daily_recovery_state, 'replace_checkpoint', side_effect=self.reserve),
            patch.object(daily_recovery_state, 'utc_now', side_effect=lambda: self.now),
            patch.object(inv, '_fetch_roster_history', side_effect=self.provider),
        ):
            change.start()
            self.addCleanup(change.stop)

    def table(self, name):
        return Query(self, name)

    def reserve(self, client, key, payload, previous):
        self.assertEqual(key, inv.ROSTER_HISTORY_CHECKPOINT)
        if previous is not self.checkpoint:
            return None
        self.checkpoint = {"payload": payload}
        return self.checkpoint

    def provider(self, symbol):
        self.calls.append(symbol)
        return price_frame(symbol)

    def test_verified_pre_market_history_then_no_duplicate_after_restart(self):
        result = inv.run_roster_history_bootstrap(self, now=NOW)
        self.assertEqual(result, {"status": "finished", "attempts": 2, "verified": 2})
        self.assertEqual(self.calls, ["AAA", "BBB"])
        self.assertTrue(all(r["date"] <= PRIOR.isoformat() and "adjusted_close" not in r
                            for batch in self.writes for r in batch))
        self.assertEqual(inv.run_roster_history_bootstrap(self, now=NOW)["status"], "already_reserved")
        self.assertEqual(len(self.writes), 2)

    def test_unconfirmed_cas_performs_no_provider_attempt(self):
        with patch.object(daily_recovery_state, 'replace_checkpoint', return_value=None):
            self.assertEqual(inv.run_roster_history_bootstrap(self, now=NOW)["status"], "reservation_unconfirmed")
        self.assertEqual(self.calls, [])
        self.assertEqual(self.writes, [])

    def test_incomplete_roster_withholds_all_attempts(self):
        job = self.tables["daily_job_runs"][0]
        decoded = json.loads(job["steps"])
        decoded[0]["verified_quotes"].pop("ST000")
        job["steps"] = json.dumps(decoded)
        self.assertEqual(inv.run_roster_history_bootstrap(self, now=NOW)["status"], "previous_roster_unverified")
        self.assertEqual(self.calls, [])

    def test_foreign_ticker_incomplete_history_and_no_trading_fail_closed(self):
        frame = price_frame("AAA")
        foreign = frame.copy()
        foreign.loc[foreign.index[0], "symbol"] = "TADAWUL:AAA"
        for rejected in (foreign, frame.tail(5), frame.assign(volume=0), frame[frame.index.date != PRIOR],
                         pd.concat([frame, frame.iloc[[0]]])):
            self.assertEqual(inv._validated_roster_history(rejected, "AAA", PRIOR, NOW.isoformat()), [])

    def test_known_price_is_not_backfilled_and_cooldown_rotates(self):
        self.tables["stock_prices"] = [{"symbol": "AAA", "exchange": "EGX", "date": "2024-12-30"}]
        self.checkpoint = {"payload": {"attempt_date": "2026-12-29", "attempted": {"BBB": "2026-12-29"}}}
        self.assertEqual(inv.run_roster_history_bootstrap(self, now=NOW)["verified"], 1)
        self.assertEqual(self.calls, ["CCC"])

    def test_rate_limit_stops_second_request(self):
        with patch.object(inv, "_fetch_roster_history", side_effect=RuntimeError("429")) as fetch:
            result = inv.run_roster_history_bootstrap(self, now=NOW)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(result['attempts'], 1)
        self.assertEqual(result['verified'], 0)
        self.assertEqual(self.writes, [])

    def test_not_a_live_or_weekend_job(self):
        for now in ("2026-12-30T08:15:00+00:00", "2027-01-01T02:10:00+00:00"):
            self.assertEqual(inv.run_roster_history_bootstrap(self, now=datetime.fromisoformat(now))["status"],
                             "outside_window")
        self.assertEqual(self.calls, [])

    def test_window_change_between_fetch_and_write_does_not_write(self):
        def provider(symbol):
            self.now += timedelta(hours=1)
            return self.provider(symbol)
        with patch.object(inv, "_fetch_roster_history", side_effect=provider):
            self.assertEqual(inv.run_roster_history_bootstrap(self, now=NOW)["verified"], 0)
        self.assertEqual(self.calls, ["AAA"])
        self.assertEqual(self.writes, [])

    def test_stale_authoritative_inventory_gates_provider(self):
        self.tables["market_cache"][0]["payload"]["metadata"]["week_start"] = "2026-12-20"
        self.assertEqual(inv.run_roster_history_bootstrap(self, now=NOW)["status"],
                         "current_inventory_unverified")
        self.assertEqual(self.calls, [])


if __name__ == '__main__':
    unittest.main()
