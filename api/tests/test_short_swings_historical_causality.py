import datetime as dt
import importlib.util
import os
import hashlib
from pathlib import Path
import socket
import sys
import types
import unittest
from contextlib import ExitStack
from unittest.mock import patch
import pandas as pd
import api
from api import short_swings_engine as candidate
from api.egx_trading_calendar import is_egx_session

# Optional immutable predecessor, for before/after evidence only.
BASE_PATH=os.environ.get("EGX_SHORT_BASELINE_ENGINE")
base=None
if BASE_PATH:
    BASE_PATH=Path(BASE_PATH)
    data=BASE_PATH.read_bytes()
    assert hashlib.sha1(b"blob "+str(len(data)).encode()+b"\0"+data).hexdigest()=="38ed1c01e745008b4480306d070e3f7c66e7f79b"
    spec=importlib.util.spec_from_file_location("short_base", BASE_PATH)
    base=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(base)

def rows_fixture(exchange="EGX"):
    d=dt.date(2026,8,3); days=[]
    while len(days)<69:
        if is_egx_session(d):
            days.append(d.isoformat())
        d += dt.timedelta(days=1)
    r=[]
    for i,day in enumerate(days):
        for j in range(7):
            c=10+i*.025+(.11 if i%2==0 else -.11)
            o,hi,lo=c-.01,c+.02,c-.10
            v=500_000
            if j==0 and i==55:
                c,o,hi,lo,v=11.75,11.62,11.80,11.57,1_500_000
            if j==0 and i==56:
                c,o,hi,lo,v=11.58,11.70,11.76,11.45,500_000
            if j==0 and i==57:
                c,o,hi,lo,v=11.10,11.20,11.30,11.00,400_000
            if exchange=="TADAWUL":
                c,o,hi,lo=[8*x for x in (c,o,hi,lo)]
            r.append(dict(symbol=f"S{j}",exchange=exchange,date=day,open=o,high=hi,low=lo,close=c,volume=v))
    assert days[55]>candidate.EFFECTIVE_DATE
    return pd.DataFrame(r),days

def offline():
    def blocked(*_a,**_k):raise AssertionError("no network/cache/write")
    st=ExitStack()
    for module in (candidate,base):
        if module is None: continue
        for name in ("_write_snapshot_files","_persist_saved_snapshot","_persist_saudi_snapshot","load_stock_metadata"):
            st.enter_context(patch.object(module,name,blocked))
    for name in ("connect","connect_ex"):
        st.enter_context(patch.object(socket.socket,name,blocked))
    st.enter_context(patch.object(socket,"getaddrinfo",blocked))
    return st

def target(res,entry):
    return [t for t in res["closed_trades"]+res["active_trades"]
            if t["symbol"]=="S0" and t.get("entry_date")==entry and not t.get("is_pending_entry")]

def run(engine,f,exchange="EGX",factors=None):
    with offline():
        return engine.compute_short_swings(phase="close",exchange=exchange,persist=False,
                 preloaded_df=f,preloaded_meta={},confirmed_action_dates=factors or {})

def live_run(engine,f,published,now,extra_index=False,observed_quotes=None,phase="close"):
    from zoneinfo import ZoneInfo
    # All production read sources are deterministic fixture adapters; capture
    # real close evidence/fingerprint. If actual provider access attempted the
    # test raises (not a permissive mock client).
    instant=dt.datetime.fromisoformat(now+"T16:00:00+02:00")
    if phase!="close": instant=dt.datetime.fromisoformat(now+"T11:15:00+02:00")
    class FixedClock(dt.datetime):
        @classmethod
        def now(cls,tz=None):
            return instant.astimezone(tz or dt.timezone.utc)
    clock=types.SimpleNamespace(datetime=FixedClock,date=dt.date,timezone=dt.timezone,timedelta=dt.timedelta)
    f=f[f.date.le(now)].copy()
    if extra_index:
        derived=f[f.symbol.eq("S1")].copy();derived["symbol"]="EGX30.CA"
        f=pd.concat([f,derived],ignore_index=True)
    f["updated_at"]=instant.replace(hour=15,minute=0).astimezone(dt.timezone.utc).isoformat()
    quote={r.symbol:r.updated_at for r in f[f.date.eq(now)].itertuples()}
    fake_stock=types.ModuleType("api.stock_ai")
    fake_stock._init_supabase=lambda:None
    fake_stock.supabase=object()
    fake_history=types.ModuleType("api.hf_history_cache")
    fake_history.load_history_snapshot=lambda *_:f.copy()
    with offline(), ExitStack() as st:
        st.enter_context(patch.dict(sys.modules,{"api.stock_ai":fake_stock,"api.hf_history_cache":fake_history}))
        st.enter_context(patch.object(api,"stock_ai",fake_stock,create=True))
        st.enter_context(patch.object(engine,"dt",clock))
        st.enter_context(patch.object(engine,"load_stock_metadata",lambda *_:{}))
        st.enter_context(patch.object(engine,"_load_verified_egx_tail",lambda *_:(f.copy(),
             {"policy":engine.EGX_HISTORY_POLICY,"status":"verified","unique_rows":len(f),"expected_rows":len(f)})))
        st.enter_context(patch.object(engine,"_load_published_signals",lambda *_:published))
        return engine.compute_short_swings(phase=phase,persist=False,confirmed_action_dates={},
                  verified_quotes=quote,observed_quotes=observed_quotes)

class Tests(unittest.TestCase):
    def setUp(self):
        self.f,self.days=rows_fixture();self.entry=self.days[56];self.signal=self.days[55]
    def alter(self,**fields):
        f=self.f.copy()
        q=f.symbol.eq("S0") & f.date.eq(self.entry)
        for k,v in fields.items():f.loc[q,k]=v
        return f
    def test_after_close_volume_cannot_choose_prior_order(self):
        f=self.alter(volume=1)
        new=run(candidate,f)
        if base is not None:
            old=run(base,f)
            self.assertEqual(target(old,self.entry),[])
            self.assertEqual(len(target(run(base,self.f),self.entry)),1)
        new_normal=target(run(candidate,self.f),self.entry)
        low=target(new,self.entry)
        self.assertEqual(len(low),1)
        self.assertEqual(low[0]["entry_price"],new_normal[0]["entry_price"])
        self.assertEqual(low[0]["entry_price_basis"],"historical_daily_open_proxy")
        self.assertIs(low[0]["customer_execution_verified"],False)
    def test_close_after_open_not_a_retroactive_action_veto(self):
        f=self.alter(close=7.1,low=7.0)
        if base is not None: self.assertEqual(target(run(base,f),self.entry),[])
        result=target(run(candidate,f),self.entry)
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]["reason"],"stop_loss")
    def test_gapped_limit_requires_cross_not_touch_and_no_day0_target(self):
        touch=self.alter(open=12.1,low=11.75,high=13.5,close=12.0)
        crossed=self.alter(open=12.1,low=11.74,high=13.5,close=12.0)
        if base is not None: self.assertEqual(len(target(run(base,touch),self.entry)),1)
        self.assertEqual(target(run(candidate,touch),self.entry),[])
        trade=target(run(candidate,crossed),self.entry)
        self.assertEqual(len(trade),1)
        self.assertEqual(trade[0]["entry_price_basis"],"historical_daily_limit_cross_proxy")
        self.assertNotEqual(trade[0].get("exit_date"),self.entry)
    def test_unobserved_expected_next_session_never_skipped_to_later_open(self):
        gap=self.f[~self.f.date.eq(self.entry)].copy()
        nxt=self.days[57]
        if base is not None: self.assertTrue(target(run(base,gap),nxt))
        self.assertEqual(target(run(candidate,gap),nxt),[])
        self.assertTrue(candidate._historical_next_session("2026-10-07","2026-10-11"))
        self.assertFalse(candidate._historical_next_session("2026-10-07","2026-10-12"))
    def test_no_trade_when_no_trading_bar(self):
        for f in [self.alter(volume=0),self.alter(open=11.70,high=11.70,low=11.70,close=11.70),
                  self.f[~(self.f.symbol.eq("S0") & self.f.date.eq(self.entry))].copy()]:
            self.assertEqual(target(run(candidate,f),self.entry),[])
    def test_open_action_discontinuity_requires_documented_factor(self):
        split=self.alter(open=7,high=11.5,low=6.99,close=11.4)
        new=run(candidate,split)
        if base is not None: self.assertTrue(target(run(base,split),self.entry))
        self.assertEqual(target(new,self.entry),[])
        self.assertTrue(new["unconfirmed_discontinuities"])
        confirmed=self.alter(open=7,high=7.1,low=6.99,close=7.02)
        # Continue subsequent candles on the documented split-adjusted basis.
        after=confirmed.symbol.eq("S0") & confirmed.date.gt(self.entry)
        confirmed.loc[after,["open","high","low","close"]] *= 7/11.75
        res=run(candidate,confirmed,factors={"S0":[{"date":self.entry,"factor":7/11.75,"confirmed":True,
        "provenance":"fixture:documented-action"}]})
        self.assertTrue(target(res,self.entry))
        self.assertTrue(res["rebased_corporate_actions"])
    def test_missing_exit_quarantine_no_kpi_inflation(self):
        f=self.f[~(self.f.symbol.eq("S0")&self.f.date.gt(self.entry))].copy()
        new=run(candidate,f)
        if base is not None: self.assertEqual(len(target(run(base,f),self.entry)),1)
        self.assertEqual(target(new,self.entry),[])
        self.assertEqual(new["historical_simulation_unpriced_exit_count"],1)
        self.assertEqual(new["historical_simulation_unpriced_exit_records"][0]["symbol"],"S0")
        self.assertFalse(new["historical_simulation_unpriced_exit_records"][0]["historical_kpi_eligible"])
        self.assertIsNone(new["historical_simulation_kpis"])
        self.assertEqual(new["kpis"]["total_trades"],0)
    def test_index_identity_excluded_and_no_broad_prefix(self):
        u=self.f[self.f.symbol.eq("S0")].copy();u["symbol"]="egx30.CA"
        mixed=pd.concat([self.f,u],ignore_index=True)
        new=run(candidate,mixed)
        if base is not None: self.assertTrue(any(t["symbol"]=="egx30.CA" for t in run(base,mixed)["closed_trades"]))
        self.assertFalse(any(t["symbol"]=="egx30.CA" for t in new["closed_trades"]+new["active_trades"]))
        f=pd.DataFrame({"symbol":["EGX30.CA","egx70","EGX100","EGX30CAP","EGX30X","TASI","ABC"]})
        self.assertEqual(candidate._egx_equity_rows(f).symbol.tolist(),["EGX30X","TASI","ABC"])
    def test_published_reference_path_preserved_and_close_fingerprint(self):
        p=[{"symbol":"S0","signal_date":self.signal,"signal_id":"fixture","reference_close":11.75,
            "trigger_type":"fixture published","publication_evidence":{"channel":"vip","receipts":[{"message_id":123}]}}]
        now=self.days[-1]
        new=live_run(candidate,self.f,p,now,extra_index=True)
        self.assertEqual(new["status"],"ok")
        if base is not None:
            old=live_run(base,self.f,p,now)
            self.assertEqual(old["status"],"ok")
            self.assertEqual(old["published_signal_kpis"],new["published_signal_kpis"])
        self.assertEqual(new["data_health"]["close_verified_symbols"],8)
        self.assertEqual(new["data_health"]["current_live_symbols"],7)
        self.assertEqual(new["data_health"]["close_input_evidence_fingerprint"],new["data_health"]["close_certified_fingerprint"])
        self.assertEqual(target(new,self.entry)[0]["entry_price_basis"],"published_signal_reference")
        self.assertFalse(target(new,self.entry)[0]["customer_execution_verified"])
        n=live_run(candidate,self.f,[],now,extra_index=True)
        self.assertFalse(n["today_published_entry_symbols"])
        self.assertFalse(any(t.get("published") for t in n["active_trades"]+n["closed_trades"]))
    def test_published_no_fill_on_nontrading_date_waits(self):
        p=[{"symbol":"S0","signal_date":self.signal,"signal_id":"fixture","reference_close":11.75,
            "publication_evidence":{"channel":"vip","receipts":[{"message_id":123}]}}]
        f=self.alter(volume=0)
        new=live_run(candidate,f,p,self.days[-1])
        self.assertEqual(target(new,self.entry),[])
        if base is not None:
            old=live_run(base,f,p,self.days[-1])
            self.assertEqual(old["published_signal_kpis"],new["published_signal_kpis"])
            self.assertEqual(target(old,self.entry),target(new,self.entry))
    def test_fresh_intraday_reference_still_candidate_not_published(self):
        quote={"S0":{"verified":True,"market_timestamp_verified":True,"date":self.signal,
          "observed_at":self.signal+"T11:14:00+02:00","price_as_of":self.signal+"T10:59:00+02:00",
          "price":11.75,"volume":1_500_000,"data_delay_seconds":900}}
        new=live_run(candidate,self.f,[],self.signal,observed_quotes=quote,phase="midday")
        t=target(new,self.signal)
        # November date has UTC+2 Cairo.
        self.assertEqual(len(t),1)
        self.assertTrue(t[0]["is_new_entry"])
        self.assertFalse(t[0]["published"])
        self.assertEqual(t[0]["entry_price"],11.75)
        self.assertFalse(t[0]["customer_execution_verified"])
        self.assertEqual(t[0]["entry_price_basis"],"intraday_observation_reference")
        if base is not None:
            old=target(live_run(base,self.f,[],self.signal,observed_quotes=quote,phase="midday"),self.signal)
            self.assertEqual(len(old),1)
            self.assertEqual({k:v for k,v in t[0].items() if k in old[0]},old[0])
    def test_saudi_exact_output_unchanged_except_timestamp(self):
        f,_=rows_fixture("TADAWUL")
        b=run(candidate,f,"TADAWUL")
        self.assertEqual(b["status"],"ok")
        self.assertNotIn("historical_simulation_policy",b)
        if base is not None:
            a=run(base,f,"TADAWUL")
            a.pop("computed_at");b.pop("computed_at")
            self.assertEqual(a,b)
    def test_historical_target_and_tier_two_lock_preserve_prices(self):
        e=self.entry;nxt=self.days[57]
        for case,expected in (("target","take_profit"),("lock","stop_be")):
            f=self.alter(open=11.75,high=12.88,low=11.70,close=12.75)
            mask=f.symbol.eq("S0") & f.date.eq(nxt)
            if case=="target":
                f.loc[mask,["open","high","low","close"]]=[12.9,13.5,12.8,13.4]
            else:
                f.loc[mask,["open","high","low","close"]]=[12.6,12.7,12.0,12.1]
            t=target(run(candidate,f),e)
            self.assertEqual(len(t),1)
            self.assertEqual(t[0]["reason"],expected)
            if case=="target":self.assertAlmostEqual(t[0]["return_pct"],12.83,places=2)
            else:self.assertGreater(t[0]["return_pct"],3.7)
            if base is not None:
                baseline=target(run(base,f),e)
                self.assertEqual(len(baseline),1)
                self.assertEqual({k:v for k,v in t[0].items() if k in baseline[0]},baseline[0])

    def test_api_metadata_without_unpriced_records_or_entitlement_leaks(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        pm=types.ModuleType("api.perf_utils")
        pm.BoundedTTLCache=lambda **kw:object()
        pm.SingleFlight=lambda:object()
        pm.get_market_supabase=lambda *_:None
        pm.resolve_request_market=lambda _,market:market or "egx"
        pm.resolve_verified_viewer=lambda _:{"authenticated":False,"pro":False}
        name="short_causality_route_fixture"
        path=Path(candidate.__file__).parent/"routers/short_swings.py"
        spec=importlib.util.spec_from_file_location(name,path)
        route=importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules,{"api.perf_utils":pm}):
            spec.loader.exec_module(route)
        app=FastAPI();app.include_router(route.router)
        payload={"status":"ok","as_of":"2026-12-28","kpis":{"total_trades":1},
          "historical_simulation_policy":candidate.EGX_HISTORICAL_SIMULATION_POLICY,
          "historical_simulation_basis":"daily_bar_price_proxies_not_verified_fills",
          "published_performance_basis":"published_signal_reference_outcomes_not_customer_fills",
          "historical_simulation_unpriced_exit_count":1,
          "historical_simulation_unpriced_exit_records":[{"symbol":"QUARANTINED_SECRET"}],
          "active_trades":[{"symbol":"RECENT_SECRET","entry_date":"2099-01-01","signal_id":"RECENT_SECRET"}],
          "closed_trades":[]}
        with patch.object(route,"get_cached_short_swings",lambda:payload), patch.dict(os.environ,{"ADMIN_SECRET_KEY":""}):
            c=TestClient(app)
            response=c.get("/api/short-swings?is_pro=true")
            self.assertEqual(response.status_code,200)
            j=response.json()
            self.assertFalse(j["is_pro"])
            self.assertEqual(j["historical_simulation_policy"],candidate.EGX_HISTORICAL_SIMULATION_POLICY)
            self.assertEqual(j["historical_simulation_unpriced_exit_count"],1)
            self.assertNotIn("QUARANTINED_SECRET",response.text)
            self.assertNotIn("RECENT_SECRET",response.text)
            for k in ["historical_simulation_policy","historical_simulation_basis","historical_simulation_unpriced_exit_count"]:
                payload.pop(k)
            j=c.get("/api/short-swings").json()
            self.assertEqual(j["historical_simulation_policy"],"legacy_or_unknown")
            self.assertIsNone(j["historical_simulation_unpriced_exit_count"])
            with patch.object(route,"_get_saudi_short_swings",lambda **_:payload):
                j=c.get("/api/short-swings?market=tasi").json()
                self.assertNotIn("historical_simulation_policy",j)
    def test_no_changed_exit_body_or_live_entry_thresholds(self):
        self.assertEqual((candidate.INITIAL_SL_PCT,candidate.BE_TRIGGER_PCT,candidate.BE_LOCK_PCT,
            candidate.TIER2_TRIGGER_PCT,candidate.TIER2_LOCK_PCT,candidate.TP_TARGET_PCT,
            candidate.MIN_BREADTH_DELTA5),(0.04,0.05,0.008,0.09,0.04,0.13,-0.02))
        if base is None:return
        a=BASE_PATH.read_text();b=Path(candidate.__file__).read_text()
        start,end="# 4. Intraday defensive stop checks","# 5. New Actionable Pending Signals"
        self.assertEqual(a[a.index(start):a.index(end)],b[b.index(start):b.index(end)])
        start,end="# 1. Update breakeven","# 3. Enter new positions"
        self.assertEqual(a[a.index(start):a.index(end)],b[b.index(start):b.index(end)])
        start,end="    mkt_ok = (","    next_date_map ="
        self.assertEqual(a[a.index(start):a.index(end)],b[b.index(start):b.index(end)])
if __name__=="__main__":unittest.main()

