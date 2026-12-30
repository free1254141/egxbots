"""Offline integration fixtures for Saudi provenance (stdlib runner, no credentials).

Loads selected production definitions with service/model dependencies replaced.
This tests the orchestration and real ASGI handler, not provider responses,
actual model selection/prediction, or the bundled Next.js renderer.
"""
import ast
import copy
import datetime as dt
import math
from pathlib import Path
import socket
import time
from types import SimpleNamespace
from unittest import TestCase, mock

import pandas as pd
from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from api import saudi_signal_provenance as prov

ROOT = Path(__file__).resolve().parents[1]
REAL_TIME = "2026-12-30T09:00:00+00:00"
LIVE_BASIS = "telegram_provider_acceptance_not_customer_fills"


def actual(file, names, **deps):
    """Compile original bodies when optional project packages aren't installed."""
    tree = ast.parse((ROOT / file).read_text())
    body = ast.parse("from __future__ import annotations").body + [
        node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names
    ]
    assert len(body) == len(names) + 1
    namespace = {**vars(prov), **deps}
    exec(compile(ast.Module(body=body, type_ignores=[]), str(ROOT / file), "exec"), namespace)
    return namespace


def candidate(symbol, **values):
    return {"symbol": symbol, "id": symbol, "scanner_type": "volume_surge", "entry_date": "2026-12-30",
            "entry_price": 10, "target_1": 11, "target_2": 12, "stop_loss": 9,
            "status": "active", "price_source": "tradingview_delayed_900", **values}


def refused(*_args, **_kwargs):
    raise AssertionError("network / unapproved dependency call")


class SaudiProvenance(TestCase):
    def setUp(self):
        for name in ("connect", "connect_ex"):
            p = mock.patch.object(socket.socket, name, refused)
            p.start()
            self.addCleanup(p.stop)
        self.verified = candidate("1111", delivered=True, delivered_at=REAL_TIME, delivered_message_id=31)
        self.old_no_receipt = candidate("2222", delivered=True, delivered_at=REAL_TIME)
        self.sim = candidate("4444", delivered=True, delivered_at=REAL_TIME, delivered_message_id=32, price_source="simulation")

    def test_receipt_requires_provider_id_and_rejects_dry_run(self):
        for receipt in ({}, {"ok": True}, {"ok": True, "message_id": True}, {"ok": True, "message_id": 0},
                        {"ok": True, "message_id": 37, "dry_run": True}, {"ok": False, "message_id": 37}):
            self.assertIsNone(prov.telegram_message_id(receipt))
        self.assertEqual(37, prov.telegram_message_id({"ok": True, "message_id": 37}))

    def test_mixed_state_never_migrates_replay_or_claims_old_delivery(self):
        raw = {"active_signals": [self.verified, self.old_no_receipt, self.sim],
               "history": [{"triggered_by": "Saudi Native Simulation"}, {"triggered_by": "Saudi 5m Scheduler"}],
               "last_scan": {"runner": "python-saudi-engine"}}
        before = copy.deepcopy(raw)
        operational = prov.filter_fast_live_payload(raw, published_only=False)
        published = prov.filter_fast_live_payload(raw, published_only=True)
        self.assertEqual(["1111", "2222"], [r["symbol"] for r in operational["active_signals"]])
        self.assertEqual(["1111"], [r["symbol"] for r in published["active_signals"]])
        self.assertEqual(1, len(published["history"]))
        self.assertIsNone(published["last_scan"])
        self.assertEqual(before, raw)

    def test_simulation_kpi_uses_simulation_not_fake_delivery(self):
        engine = actual("api/scanner_alerts_engine.py", {"compute_scanner_signals_kpis"},
                        math=math, SLIPPAGE_PCT=0.5, _safe_finite_float=lambda val: float(val) if val is not None else None,
                        _parse_observation_time=prov.parsed_aware_timestamp, _message_id_of=lambda _: None,
                        _norm_scanner_symbol=str)
        compute = engine["compute_scanner_signals_kpis"]
        won = dict(self.sim, delivered=False, status="target_hit", exit_price=11, return_pct=10)
        lost = dict(won, id="5555", symbol="5555", status="stopped_out", exit_price=9, return_pct=-10)
        linked = dict(self.verified, status="target_hit", exit_price=12, return_pct=20)
        metrics = compute([won, lost, linked], [], historical_simulation=True)
        self.assertEqual((2, 0, -0.5),
                         (metrics["counted_closed"], metrics["avg_return_pct"], metrics["net_avg_return_pct"]))
        self.assertEqual(prov.SIMULATION_BASIS, metrics["performance_basis"])
        self.assertEqual(2, metrics["total_closed"])
        self.assertEqual(0, metrics["legacy_recorded_unverified_closed"])
        self.assertFalse(won["delivered"])
        self.assertEqual(1, compute([won, lost, linked], [])["counted_closed"])

    def test_eod_job_writes_research_and_never_touches_fast_live_or_legacy(self):
        writes = {}
        research = {"active_signals": [], "closed_signals": [self.sim], "historical_simulation_kpis": {}}
        env = actual("scripts/saudi_backtest_and_systems.py", {"main"}, dt=dt, time=time,
                     parse_args=lambda _: SimpleNamespace(only_systems=True, only_models=False),
                     _init_saudi_client=lambda: object(), _load_saudi_stocks_meta=lambda _: ([], {}, {}),
                     _load_saudi_history_for_systems=lambda *args: (None, {}, {}),
                     _build_saudi_short_swings_dataset=lambda *args: {"total_active": 0,"total_closed": 0,"kpis":{}},
                     _build_saudi_scanner_alerts_dataset=lambda *args: research,
                     _upsert_market_cache=lambda _sb, key, payload, _time: writes.setdefault(key, payload))
        self.assertIs(env["main"]()["scanner_alerts"], research)
        self.assertEqual({"saudi_short_swings_v1", prov.FAST_SIMULATION_KEY}, set(writes))

    def test_native_dry_run_no_writes_no_telegram_and_excludes_replay_from_lifecycle(self):
        self._test_native(dry=True, id=None)

    def test_native_real_acceptance_persists_receipt_for_exact_signal(self):
        self._test_native(dry=False, id=987)

    def test_native_missing_receipt_does_not_publish(self):
        self._test_native(dry=False, id=None)

    def _test_native(self, *, dry, id):
        writes, sends = {}, []
        new = candidate("5555", delivered=False)
        legacy = {"active_signals": [self.verified, self.sim], "last_scan": {"runner": "python-saudi-native", "timestamp": REAL_TIME}}
        def lifecycle(active, closed, *args, **kwargs):
            self.assertEqual(["1111"], [s["symbol"] for s in active])
            new_active = copy.deepcopy([self.verified, new])
            return new_active, closed, [], []
        def read(_sb, key, **_kwargs):
            return copy.deepcopy(legacy) if key == prov.FAST_LEGACY_STATE_KEY else {}
        q = mock.MagicMock()
        q.table.return_value.select.return_value.eq.return_value.order.return_value.limit.return_value.execute.return_value = SimpleNamespace(
            data=[{"date":"2026-12-30","symbol":"5555"}])
        env = actual("api/saudi_scanner_alerts_engine.py", {"execute_saudi_scanner_alerts_native"},
                     dt=dt,time=time, STATE_CACHE_KEY=prov.FAST_STATE_KEY, PUBLIC_CACHE_KEY=prov.FAST_PUBLIC_KEY,
                     SAUDI_COUNTRY=prov.COUNTRY, TV_DATA_DELAY_SECONDS=900, TV_PRICE_SOURCE="tradingview_delayed_900",
                     TV_PROVIDER="synthetic", SAUDI_SCANNER_PROFILES={"volume_surge":{"title_ar":"test"}},
                     get_riyadh_now=lambda: {"date_str":"2026-12-30","time_str":"12:00","is_trading_hours":True},
                     _build_riyadh_datetime=lambda _: None, _read_cache=read,
                     _load_saudi_price_map=lambda *args: {}, _build_latest_saudi_map=lambda *args: {"5555":{"r_vol": 2}},
                     _fetch_live_saudi_market_snapshot=lambda **kwargs: {}, _load_saudi_cross_system_open_symbols=lambda _: set(),
                     evaluate_scanner_candidates=lambda *args, **kwargs: dict(final_vol=[], final_bo=[], final_os=[]),
                     resolve_confirmed_action_dates_for_active=lambda *args, **kwargs: {}, step_scanner_lifecycle=lifecycle,
                     calculate_trade_plan=lambda *args, **kwargs: {"target_2":12,"max_entry_price":10.05}, get_web_origin=lambda: "http://test",
                     _send_saudi_vip_html=lambda *args, **kwargs: (sends.append(args[0]) or {"ok":True, "message_id":id}),
                     compute_scanner_signals_kpis=lambda closed, active: {"total_active":len(active)},
                     _write_cache=lambda _sb, key, payload: writes.setdefault(key, payload))
        out = env["execute_saudi_scanner_alerts_native"](sb=q, dry_run=dry, refresh_prices=False)
        self.assertTrue(out["ok"])
        self.assertEqual(1, out["new_signals"])
        if dry:
            self.assertFalse(writes or sends)
        else:
            self.assertEqual(1, len(sends))
            self.assertEqual({prov.FAST_STATE_KEY, prov.FAST_PUBLIC_KEY}, set(writes))
            self.assertEqual(["1111", "5555"] if id else ["1111"], [r["symbol"] for r in writes[prov.FAST_PUBLIC_KEY]["active_signals"]])
            self.assertEqual(int(id is not None), out["alerts_dispatched"])
            self.assertEqual(id, writes[prov.FAST_STATE_KEY]["active_signals"][-1].get("delivered_message_id"))

    def test_customer_fast_endpoint_distinguishes_live_and_simulated_and_masks_free(self):
        router = APIRouter()
        historical = {"total_closed": 430, "counted_closed": 430, "avg_return_pct": 0.2, "net_avg_return_pct": -0.3,
                      "performance_basis": prov.SIMULATION_BASIS, "secret": "does not serialize"}
        summary = prov.historical_kpi_summary({"as_of":"2026-12-30","performance_basis":prov.SIMULATION_BASIS,
                                               "historical_simulation_kpis":historical})
        raw = dict(prov.filter_fast_live_payload({"active_signals":[self.verified,self.sim,self.old_no_receipt]},published_only=True),
                   signals_kpis={"total_active":1}, historical_simulation_kpis=summary, live_publication_basis=LIVE_BASIS,
                   live_state_available=True)
        actual("api/routers/offload_user.py", {"get_user_scanner_alerts"}, router=router, Request=Request,
               JSONResponse=JSONResponse, resolve_request_market=lambda _:"tasi",
               resolve_verified_viewer=lambda req: {"authenticated": req.headers.get("x-test")=="pro", "pro": req.headers.get("x-test")=="pro"},
               get_primary_supabase=lambda:None, _DEFAULT_SCANNER_PREFS={}, _load_scanner_alerts_state=lambda _:raw,
               _PRIVATE_NO_STORE={"Cache-Control":"private, no-store"}, datetime=dt.datetime, timedelta=dt.timedelta)
        app=FastAPI(); app.include_router(router)
        with TestClient(app) as client:
            path="/api/user/scanner-alerts?market=tasi"
            public=client.get(path)
            private=client.get(path, headers={"x-test":"pro"})
        self.assertEqual(200,public.status_code)
        self.assertIn("no-store",public.headers["cache-control"])
        self.assertEqual(["**"], [r["symbol"] for r in public.json()["active_signals"]])
        body=private.json()
        self.assertEqual(["1111"], [r["symbol"] for r in body["active_signals"]])
        self.assertNotIn("delivered_message_id", body["active_signals"][0])
        self.assertEqual(430,body["historical_simulation_kpis"]["counted_closed"])
        self.assertNotIn("secret",body["historical_simulation_kpis"])

    def test_medium_replay_does_not_read_write_or_delete_any_scan_results(self):
        n=150
        dates=pd.date_range("2026-06-01", periods=n)
        day=dates[-1].date().isoformat()
        feats={"EMA_50_Ratio":0.03,"SMA_50_Ratio":0.03,"feat_52w_position":0.5,"ADX_14":25,"RSI":55,
               "CMF_20":.1,"MM_Distribution":.1,"feat_rel_strength":.01,"R_VOL":1.2}
        df=pd.DataFrame([{"symbol":"1111","date_str":day,**feats}])
        market=pd.DataFrame({"close":list(range(1000,1000+n))},index=dates)
        bars=pd.DataFrame({"Close":[10.0]*n,"Volume":[1_000_000.0]*n},index=dates)
        sb=mock.MagicMock()
        def table(name):
            self.assertEqual("market_cache",name)
            return payload
        payload=mock.MagicMock()
        sb.table.side_effect=table
        def score(art, frame, **opts):
            import numpy as np
            vals=np.full(len(frame),art["score"])
            return vals, vals, vals
        env=actual("scripts/saudi_pipeline_bootstrap.py",{"_build_scan_results_and_backtest","_saudi_arabic_rationale"},
                   pd=pd, VAL_START_DATE="2026-06-01", EXCHANGE="TADAWUL", COUNTRY=prov.COUNTRY,
                   FEATURE_EXPLANATIONS={}, SECTOR_AR_MAP={}, SAUDI_PROFIT_PROTECTION_POLICY={}, POLICY_VERSION="test",
                   _score_meta_system_df=score, StrategyEngine=SimpleNamespace(detect_market_regime=lambda _:"BULL",
                       check_technical_filters=lambda *a,**kw:(True,"fixture")),
                   _healthy_tasi_dates=lambda _:set(), _build_bars_dict=lambda *a,**k:({"1111":[{}]},{"1111":{day:0}}),
                   load_price_adjusting_action_dates=lambda *a:{}, _clean_num=lambda value, default: default if value is None else value,
                   add_technical_indicators=lambda x:x, get_distribution_gate=lambda _:{"blocked":False},
                   calculate_acceleration_score=lambda _:85,_saudi_swing_levels=lambda *a:(11.1,9.5),
                   valid_candidate=lambda *a,**kw:True,candidate_assessment=lambda *a,**kw:{"accepted":True,"risk_reward":2.2},
                   evaluate_bars=lambda **kw:{"status":"open","last_close":10}, CorporateActionDiscontinuity=RuntimeError)
        rows=env["_build_scan_results_and_backtest"](sb,df,market,{"1111":bars},{"1111":{"NameAr":"شركة","Sector":"Banks"}},{},
                   {"score":.61},{"score":.57},day,REAL_TIME)
        self.assertEqual(1,len(rows))
        self.assertEqual((False,False), (rows[0]["is_public"],rows[0]["published"]))
        self.assertEqual(0.592,rows[0]["model_score"])
        self.assertEqual({"passed":2,"total":2},rows[0]["model_votes"])
        self.assertNotIn("precision",rows[0])
        self.assertNotIn("created_at",rows[0])
        self.assertEqual(prov.MEDIUM_SIMULATION_KEY,payload.upsert.call_args.args[0]["cache_key"])
        self.assertNotIn("expected_win_pct",rows[0]["top_reasons"])

    def test_simulated_short_candidates_do_not_block_live_fast(self):
        q = mock.MagicMock()
        q.table.return_value=q; q.select.return_value=q; q.eq.return_value=q; q.limit.return_value=q
        q.execute.return_value=SimpleNamespace(data=[{"symbol": "1111"}])
        env=actual("api/saudi_scanner_alerts_engine.py",{"_load_saudi_cross_system_open_symbols"},
                   _read_cache=lambda *_: {"active_trades":[{"symbol":"2222","published":False},
                                                           {"symbol":"3333","published":True},
                                                           {"symbol":"4444"}]})
        self.assertEqual({"1111","3333"},env["_load_saudi_cross_system_open_symbols"](q))
        q.eq.assert_any_call(prov.MEDIUM_PROVENANCE_COLUMN,prov.MEDIUM_PUBLISHED_KIND)

    def test_medium_telegram_never_sends_empty_or_replay(self):
        q=mock.MagicMock()
        q.table.return_value=q; q.select.return_value=q; q.eq.return_value=q; q.order.return_value=q; q.limit.return_value=q
        q.execute.return_value=SimpleNamespace(data=[])
        env=actual("api/saudi_telegram_dispatch.py",{"dispatch_saudi_open_recommendations"},
                   _send_telegram_message=refused, _read_market_cache=lambda *args:{},
                   build_saudi_open_recommendations_message=refused, _write_market_cache=refused)
        out=env["dispatch_saudi_open_recommendations"](dedup_date="2026-12-30",sb=q)
        self.assertEqual((True,0),(out["skipped"],out["sent_count"]))
        q.eq.assert_any_call(prov.MEDIUM_PROVENANCE_COLUMN,prov.MEDIUM_PUBLISHED_KIND)
