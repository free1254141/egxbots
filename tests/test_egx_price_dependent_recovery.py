"""Offline recovery-path regression tests; no provider, Supabase or Telegram."""
from datetime import datetime, timezone
import json
import os
import socket
import sys
import unittest
from types import ModuleType, SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

import api
from api import daily_stage_recovery as recovery
from api import recommendation_freshness as freshness

DAY = "2026-12-30"
INITIAL_VERSION = f"{DAY}T08:16:00+00:00"
REPAIR_FROM = f"{DAY}T08:31:00+00:00"
REPAIRED_VERSION = f"{DAY}T08:31:10+00:00"
NOW = datetime.fromisoformat(f"{DAY}T08:35:00+00:00").astimezone(ZoneInfo("Africa/Cairo"))


def _forbid_network(*args, **kwargs):
    raise AssertionError("network is prohibited in this regression")


def _module(name, **attributes):
    module = ModuleType(name)
    module.__dict__.update(attributes)
    return module


def _fixtures(initial_count, recovered_count, paired_count, total_ml, *, ml_success):
    original = [f"E{i:03d}" for i in range(initial_count)]
    pending = [f"E{i:03d}" for i in range(initial_count, 253)]
    recovered = pending[:recovered_count]
    steps = [
        {"step": "sync_prices", "status": "failed", "sequence": 1,
         "coverage": {"scope": "exchange", "success": initial_count, "total": 253, "session": DAY},
         "failed_symbols": [f"{sym}.EGX" for sym in pending],
         "verified_quotes": {sym: INITIAL_VERSION for sym in original}},
        {"step": "calculate_indicators", "status": "success", "count": initial_count, "sequence": 2,
         "coverage": {"scope": "indicators", "session": DAY, "current_symbols": original}},
        {"step": "ml_scores_update", "status": "success" if ml_success else "failed", "sequence": 3,
         "coverage": {"scope": "ml_scores", "session": DAY, "success": paired_count, "total": total_ml}},
        {"step": "short_swings_daily", "status": "success", "sequence": 4},
        {"step": "generate_recommendations", "status": "success", "sequence": 5},
    ]
    retry = {"results": {f"{sym}.EGX": {"success": sym in recovered} for sym in pending},
             "verified_quotes": {sym: REPAIRED_VERSION for sym in recovered},
             "coverage": {"scope": "exchange", "session": DAY, "verified_after": REPAIR_FROM}}
    return original, pending, recovered, steps, retry


class FakeQuery:
    def __init__(self, records):
        self.records = records
        self.filters = {}
        self.payload = None
        self.maximum = None

    def select(self, *_): return self
    def gte(self, *_): return self
    def lt(self, *_): return self
    def order(self, *_a, **_kw): return self

    def eq(self, key, value):
        self.filters[key] = value
        return self

    def in_(self, key, values):
        self.filters[key] = set(values)
        return self

    def update(self, payload):
        self.payload = payload
        return self

    def limit(self, maximum):
        self.maximum = maximum
        return self

    def execute(self):
        rows = []
        for row in self.records.values():
            if any((row.get(k) not in v if isinstance(v, set) else row.get(k) != v)
                   for k, v in self.filters.items()):
                continue
            if self.payload:
                row.update(self.payload)
            rows.append(dict(row))
        return SimpleNamespace(data=rows[:self.maximum])


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        for operation in ("connect", "connect_ex"):
            context = patch.object(socket.socket, operation, _forbid_network)
            context.start()
            self.addCleanup(context.stop)
        for context in (
            patch.object(recovery, "_FINISHED", set()),
            patch.object(recovery, "utc_now", return_value=NOW.astimezone(timezone.utc)),
            patch.object(freshness, "expected_session", return_value=DAY),
            patch.dict(os.environ, {"PRICE_SYNC_MIN_COVERAGE": "0.8",
                                    "PRICE_SYNC_MORNING_MIN_COVERAGE": "0.65"}),
        ):
            context.start()
            self.addCleanup(context.stop)

    def test_morning_write_gap_closes_without_faking_80_percent(self):
        self.exercise_phase("morning", 184, 33, 182, 269, ml_success=False)

    def test_midday_successful_derivatives_catch_up_only_after_new_prices(self):
        self.exercise_phase("midday", 233, 5, 230, 269, ml_success=True)

    def test_close_successful_derivatives_catch_up_without_replaying_publication(self):
        self.exercise_phase("close", 251, 1, 241, 277, ml_success=True)

    def test_no_gain_does_not_replay_passing_derivatives(self):
        self.exercise_phase("midday", 233, 0, 230, 269, ml_success=True)

    def test_restart_after_price_audit_resumes_only_derivatives(self):
        self.exercise_phase("midday", 233, 5, 230, 269, ml_success=True, restart=True)

    def test_conflicting_or_unverified_price_versions_do_not_authorize_replay(self):
        _, pending, recovered, steps, retry = _fixtures(233, 5, 230, 269, ml_success=True)
        retry["coverage"]["session"] = "2026-12-29"
        saved = recovery.merge_exchange_price_recovery(steps[0], retry, [f"{s}.EGX" for s in pending], DAY)
        self.assertEqual(recovery._repaired_quote_versions(saved), {})
        retry["coverage"]["session"] = DAY
        for symbol in recovered:
            retry["verified_quotes"][symbol] = INITIAL_VERSION
        saved = recovery.merge_exchange_price_recovery(steps[0], retry, [f"{s}.EGX" for s in pending], DAY)
        self.assertEqual(recovery._repaired_quote_versions(saved), {})

    def test_changed_snapshot_is_not_written_as_verified_indicator(self):
        self.exercise_phase("midday", 233, 5, 230, 269, ml_success=True, conflict=True)

    def test_another_workers_price_retry_withholds_dependent_attempt(self):
        self.exercise_phase("morning", 184, 33, 182, 269, ml_success=False, in_flight=True)

    def exercise_phase(self, phase, initial_count, recovered_count, paired_count, expected_ml,
                       *, ml_success, restart=False, conflict=False, in_flight=False):
        original, pending, repaired, steps, retry = _fixtures(
            initial_count, recovered_count, paired_count, expected_ml, ml_success=ml_success)
        observed = {}
        indicators = {}
        attempted = []
        provider_calls = []
        indicator_calls = []
        model_calls = []

        for sym in original + repaired:
            price = {"symbol": sym, "exchange": "EGX", "date": DAY, "open": 10,
                     "high": 11, "low": 9, "close": 10, "volume": 100,
                     "updated_at": REPAIRED_VERSION if sym in repaired else INITIAL_VERSION}
            observed[sym] = price
            if sym in original:
                indicators[sym] = dict(price)
        # Override the readback after recovery price verification: a different
        # writer changed the row before derived calculations could persist.
        verification_times = 0
        def verified_readback(client, inputs, session):
            nonlocal verification_times
            verification_times += 1
            assert session == DAY
            returned = {sym: observed[sym].copy() for sym in inputs if sym in observed}
            if conflict and verification_times > 1:
                returned[repaired[0]]["updated_at"] = f"{DAY}T08:32:00+00:00"
            return returned

        def provider(exchange, selected, **kwargs):
            self.assertEqual(exchange, 'EGX')
            self.assertEqual(set(selected), {f"{s}.EGX" for s in pending})
            provider_calls.append(set(selected))
            return {"results": retry["results"]}

        def calculate(symbol, exchange, history):
            self.assertEqual(exchange, 'EGX')
            indicator_calls.append(symbol)
            return [dict(observed[symbol])]

        def fake_batch(rows, batch_size):
            self.assertEqual(batch_size, 200)
            for row in rows:
                indicators[row["symbol"]] = dict(row)

        def scan_scores(**kwargs):
            self.assertEqual(kwargs["required_session"], DAY)
            self.assertTrue(kwargs["return_raw_prob"])
            model_calls.append(kwargs["model_name"])
            rows = [{"symbol": sym, "exchange": "EGX", "date": DAY, "precision": 0.61,
                     "last_close": 10.0, "last_volume": 100} for sym in original[:paired_count] + repaired]
            return {"results": rows, "scanned_count": len(rows), "scan_health": {
                "complete": True, "expected_active": expected_ml,
                "model_evaluated": len(rows), "status_counts": {"model_evaluated": len(rows)}}}

        price_coverage = recovery.merge_exchange_price_recovery(
            steps[0], retry, [f"{s}.EGX" for s in pending], DAY)
        audit = list(steps)
        if restart:
            audit.append({"step": "sync_prices", "status": "failed", "sequence": 6, "recovery_attempt": 1,
                          **{k: v for k, v in price_coverage.items() if k != "success"}})
        if in_flight:
            audit.append({"step": "sync_prices", "status": "started", "sequence": 6, "recovery_attempt": 1,
                          "timestamp": f"{DAY}T08:34:00+00:00"})
        job = {"id": "unit-egx", "status": "completed", "job_type": recovery.EGX_JOB_TYPES[phase],
               "started_at": f"{DAY}T10:15:00+02:00", "steps": json.dumps(audit)}

        def table(name):
            return FakeQuery({"unit-egx": job} if name == 'daily_job_runs' else indicators)

        stock_ai = _module("api.stock_ai", supabase=SimpleNamespace(table=table), _init_supabase=lambda **_: None,
                           _get_thread_local_supabase=lambda: SimpleNamespace(table=table),
                           _get_exchange_bulk_data=lambda *_a, **_k: {k: SimpleNamespace(empty=False) for k in observed},
                           clear_exchange_bulk_cache=lambda _: None)
        bot = _module("api.daily_bot_run", stock_ai=stock_ai, _filter_active_symbols=lambda values: values,
                      _fetch_egx_symbols=lambda: original+pending, get_smart_sync=lambda: SimpleNamespace(
                          sync_exchange_prices=provider), calculate_indicators_for_symbol=calculate,
                      _batch_upsert_indicators=fake_batch)
        calc = _module("api.routers.scan_ai_fast", fast_scan=scan_scores)
        scheduler = _module("api.daily_job_scheduler", _due_phase=lambda _: phase)
        cache = _module("api.cache_invalidation", select_cache_tags=lambda *_a, **_k: [],
                        invalidate_cache_tags=lambda _: {})
        opened = {}

        def append(_client, selected_job, step):
            marker = {"timestamp": NOW.isoformat(), "sequence": len(audit)+1, "recovery_attempt": 1, **step}
            audit.append(marker)
            job["steps"] = selected_job["steps"] = json.dumps(audit)
            return audit

        def claim(_client, key, payload, prior):
            opened[key] = {"payload": payload}
            return opened[key]

        def execute(name, *args):
            attempted.append(name)
            return real_execute(name, *args)

        def verify(client, result, session, _since, **kwargs):
            # Use the real verifier with a frozen 30 Dec clock and isolated
            # storage, including fresh exact dated row checks.
            return real_verify(client, result, session, datetime.fromisoformat(REPAIR_FROM),
                               now=NOW, **kwargs)

        from api import daily_price_verification as prices
        real_verify, real_execute = prices.verify_daily_prices, recovery.execute_stage
        mods = {module.__name__: module for module in (stock_ai, bot, calc, scheduler, cache)}
        with patch.dict(sys.modules, mods), patch.object(api, 'stock_ai', stock_ai, create=True), \
                patch.object(api, 'daily_bot_run', bot, create=True), \
                patch.object(prices, '_read', verified_readback), patch.object(prices, 'verify_daily_prices', verify), \
                patch.object(recovery, 'append_step', append), patch.object(recovery, 'read_checkpoint',
                    side_effect=lambda _client, key: opened.get(key)), patch.object(recovery, 'replace_checkpoint', claim), \
                patch.object(recovery, 'execute_stage', execute):
            # Reload real score implementation against only mock dependencies.
            sys.modules.pop("api.update_ml_scores", None)
            result = recovery.retry_failed_daily_stages(NOW)
            self.assertTrue(result)
            if not in_flight:
                self.assertIsNone(recovery.retry_failed_daily_stages(NOW))
        if in_flight:
            self.assertEqual(result["waiting_for"], "sync_prices")
            self.assertEqual(indicator_calls, [])
            self.assertEqual(attempted, [])
            return

        expected_order = [] if restart else ["sync_prices"]
        if repaired:
            expected_order.append("calculate_indicators")
            if not conflict:
                expected_order.append("ml_scores_update")
        self.assertEqual(attempted, expected_order)
        self.assertEqual(len(provider_calls), 0 if restart else 1)
        self.assertEqual(sorted(indicator_calls), repaired)
        terminal = {r["step"]: r for r in audit if r["status"] != "started"}
        self.assertEqual(terminal["sync_prices"]["coverage"]["success"], initial_count+recovered_count)
        self.assertEqual(terminal["sync_prices"]["coverage"]["total"], 253)
        self.assertEqual(len(model_calls), 2 if repaired and not conflict else 0)
        if repaired and not conflict:
            self.assertEqual(terminal["calculate_indicators"]["count"], initial_count+recovered_count)
            self.assertEqual(terminal["ml_scores_update"]["coverage"]["success"], paired_count+recovered_count)
            self.assertEqual(terminal["ml_scores_update"]["coverage"]["total"], expected_ml)
            expected_status = "success" if (paired_count+recovered_count) / expected_ml >= .8 else "failed"
            self.assertEqual(terminal["ml_scores_update"]["status"], expected_status)
            self.assertEqual(indicators[repaired[0]]["king_ai_score"], .61)
            self.assertEqual(indicators[repaired[0]]["egx_ai_score"], .61)
        if conflict:
            self.assertNotIn(repaired[0], indicators)
            self.assertEqual(terminal["calculate_indicators"]["status"], "failed")
            self.assertFalse(terminal["ml_scores_update"]["execution_started"])


if __name__ == "__main__":
    unittest.main()
