"""Integrated offline fixture: real short engine, durable DB CAS, daily dispatch, API cache."""
import datetime as dt, gzip, json, os, socket, sys, tempfile, types, unittest
from contextlib import ExitStack
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo
import pandas as pd
import api
from api import short_swings_engine as engine, short_swings_daily as daily
from api import daily_recovery_state as rs, short_swing_published as ledger
from api.tests.test_short_swings_historical_causality import rows_fixture
CAIRO=ZoneInfo("Africa/Cairo")

class FakeDB:
    def __init__(self):
        self.tables={"stock_prices":[],"short_swing_checkpoints":[],"market_cache":[],"daily_job_runs":[]}
        self.fail_insert=False
    def table(self,name):
        assert name in self.tables,name
        return Query(self,name)
class Query:
    def __init__(self,db,name):
        self.db=db;self.name=name;self.filters=[];self.sort=[];self.slice=None;self.single=False;self.data=None;self.op="select"
    def select(self,fields,count=None):self.fields=fields;self.count=count;return self
    def eq(self,k,v):self.filters.append((k,v,"eq"));return self
    def gte(self,k,v):self.filters.append((k,v,"gte"));return self
    def lte(self,k,v):self.filters.append((k,v,"lte"));return self
    def lt(self,k,v):self.filters.append((k,v,"lt"));return self
    def order(self,k,desc=False):self.sort.append((k,desc));return self
    def range(self,a,b):self.slice=slice(a,b+1);return self
    def limit(self,n):self.slice=slice(0,n);return self
    def maybe_single(self):self.single=True;return self
    def insert(self,d):self.op="insert";self.data=d;return self
    def update(self,d):self.op="update";self.data=d;return self
    @staticmethod
    def value(row,k):
        if "->>" in k:
            a,b=k.split("->>",1)
            return row.get(a,{}).get(b)
        return row.get(k)
    def matches(self,z):
        for k,v,op in self.filters:
            x=self.value(z,k)
            if op=="eq" and x!=v: return False
            if op=="gte" and not (x is not None and x>=v):return False
            if op=="lte" and not (x is not None and x<=v):return False
            if op=="lt" and not (x is not None and x<v):return False
        return True
    def execute(self):
        table=self.db.tables[self.name]
        if self.op=="insert":
            assert self.name=="short_swing_checkpoints"
            if self.db.fail_insert:
                self.db.fail_insert=False;raise RuntimeError("lost insert response")
            if any(r["checkpoint_key"]==self.data["checkpoint_key"] for r in table):raise RuntimeError("unique")
            table.append(deepcopy(self.data))
            return types.SimpleNamespace(data=[deepcopy(self.data)])
        match=[r for r in table if self.matches(r)]
        if self.op=="update":
            assert self.name=="short_swing_checkpoints"
            for r in match:r.update(deepcopy(self.data))
            return types.SimpleNamespace(data=deepcopy(match))
        for k,rev in reversed(self.sort):match.sort(key=lambda z:(self.value(z,k) or ""),reverse=rev)
        n=len(match)
        if self.slice:match=match[self.slice]
        if self.fields!="*":
            match=[{k:r.get(k) for k in self.fields.split(",")} for r in match]
        return types.SimpleNamespace(data=deepcopy((match[0] if match else None) if self.single else match),count=n)

class World:
    def __init__(self,frame=None):
        self.frame,self.dates=rows_fixture() if frame is None else (frame,sorted(frame.date.unique()))
        self.db=FakeDB();self.sends=[];self.invalidations=[];self.receipt=[{"message_id":1}];self.error={};self.archive_loads=0
        self.advance(self.dates[55] if frame is None else self.dates[-1],"close")
    def advance(self,day,phase):
        hh="16:00" if phase=="close" else "11:15"
        self.now=dt.datetime.combine(dt.date.fromisoformat(day),dt.time.fromisoformat(hh),CAIRO)
        self.phase=phase
        self.prices=self.frame[self.frame.date.le(day)].copy()
        self.prices["updated_at"]=self.prices.date.map(lambda d:
           dt.datetime.combine(dt.date.fromisoformat(d),dt.time(15),CAIRO).astimezone(dt.timezone.utc).isoformat())
        if phase!="close":
            self.prices.loc[self.prices.date.eq(day),"updated_at"]=self.now.astimezone(dt.timezone.utc).isoformat()
        self.db.tables["stock_prices"]=self.prices.to_dict("records")
        self.evidence={r.symbol:r.updated_at for r in self.prices[self.prices.date.eq(day)].itertuples()}
        self.observations={}
        if phase!="close":
            for r in self.prices[self.prices.date.eq(day)].itertuples():
                if r.volume>0:
                    self.observations[r.symbol]={"verified":True,"market_timestamp_verified":True,
                       "date":day,"price":r.close,"volume":r.volume,"observed_at":self.now.isoformat(),
                       "price_as_of":(self.now-dt.timedelta(minutes=15)).isoformat(),"data_delay_seconds":900}
    def clock(self):
        w=self
        class Fixed(dt.datetime):
            @classmethod
            def now(cls,tz=None):
                return w.now.astimezone(tz or dt.timezone.utc)
        return types.SimpleNamespace(datetime=Fixed,date=dt.date,timedelta=dt.timedelta,timezone=dt.timezone)
    def __enter__(self):
        self.stack=ExitStack()
        st=self.stack
        self.cache=Path(st.enter_context(tempfile.TemporaryDirectory()))/"short.json"
        def blocked(*a,**kw):raise AssertionError("External call not permitted")
        def fake_history(*a):
            self.archive_loads+=1
            return self.frame[self.frame.date.lt(self.now.date().isoformat())].copy()
        stock=types.ModuleType("api.stock_ai");stock.supabase=self.db;stock._init_supabase=lambda:None
        history=types.ModuleType("api.hf_history_cache");history.load_history_snapshot=fake_history
        ca=types.ModuleType("api.corporate_actions_engine");ca.load_price_adjusting_action_dates=lambda *_:{};ca.verify_symbol_corporate_action_live=blocked
        run=types.ModuleType("api.daily_bot_run");run._telegram_recommendation_writes_enabled=lambda:True
        def sender(channel):
            def send(message,service,managed_delivery=False):
                self.sends.append((channel,service))
                assert managed_delivery
                return types.SimpleNamespace(receipts=deepcopy(self.receipt),error=deepcopy(self.error))
            return send
        run._notify_vip_telegram=sender("vip");run._notify_free_telegram=sender("free")
        cache_module=types.ModuleType("api.cache_invalidation");cache_module.TAG_SHORT_SWINGS="short_swings"
        cache_module.invalidate_cache_tags=lambda tags:(self.invalidations.append(tags) or {"ok":True})
        s=types.ModuleType("api.scanner_alerts_engine")
        s._fetch_live_tv_market_snapshot=blocked;s._valid_egx_observation=blocked
        modules={m.__name__:m for m in (stock,history,ca,run,cache_module,s)}
        st.enter_context(patch.dict(sys.modules,modules))
        for m in modules.values():st.enter_context(patch.object(api,m.__name__.split(".")[-1],m,create=True))
        for name in ("connect","connect_ex"):st.enter_context(patch.object(socket.socket,name,blocked))
        st.enter_context(patch.object(socket,"getaddrinfo",blocked))
        st.enter_context(patch.dict(os.environ,{"EGX_HOLIDAY_DATES":"","ADMIN_SECRET_KEY":""}))
        st.enter_context(patch.object(engine,"dt",self.clock()))
        st.enter_context(patch.object(daily,"dt",self.clock()))
        st.enter_context(patch.object(rs,"utc_now",lambda:self.now.astimezone(dt.timezone.utc)))
        st.enter_context(patch.object(engine,"load_stock_metadata",lambda *_:{}))
        st.enter_context(patch.object(engine,"CACHE_PATHS",[self.cache]))
        st.enter_context(patch.object(engine,"_SNAPSHOT_BOOTSTRAPPED",False))
        st.enter_context(patch.object(daily,"_RECOVERY_DONE",set()))
        return self
    def __exit__(self,*args):return self.stack.__exit__(*args)
    def run(self,dry=False,force=False):
        return daily.run_daily_short_swings(dry_run=dry,phase=self.phase,force=force,
          observed_quotes=self.observations,verified_quotes=self.evidence if self.phase=="close" else None)
    def latest(self):
        r=rs.read_checkpoint(self.db,"short_swings_latest")
        return r["payload"]["swings"] if r else None
    def restart(self):
        if self.cache.exists():self.cache.unlink()
        engine._SNAPSHOT_BOOTSTRAPPED=False
        daily._RECOVERY_DONE.clear()

class Integrated(unittest.TestCase):
    def test_pending_publish_and_restart_idempotency(self):
        with World() as w:
            dry=w.run(dry=True)
            self.assertTrue(dry["success"],dry)
            self.assertEqual(dry["count"],1)
            self.assertEqual(w.sends,[]);self.assertIsNone(w.latest())
            a=w.run();self.assertTrue(a["success"],a)
            self.assertEqual(a["count"],1);self.assertEqual(len(w.sends),2)
            signals=ledger.load_published_signals(w.db)
            self.assertEqual(len(signals),1)
            self.assertEqual(signals[0]["reference_close"],11.75)
            current=w.latest()
            pending=[t for t in current["active_trades"] if t["symbol"]=="S0"]
            self.assertEqual(len(pending),1)
            self.assertTrue(pending[0]["is_pending_entry"])
            # The durable display must track the exact acknowledged publication
            # rather than continuing to show "not yet published" after success.
            self.assertTrue(pending[0]["published"])
            w.restart()
            cache=engine.get_cached_short_swings()
            self.assertEqual(cache["as_of"],w.now.date().isoformat())
            self.assertTrue(cache["active_trades"][0]["published"])
            self.assertEqual(w.run()["status"],"noop")
            self.assertEqual(len(w.sends),2);self.assertEqual(len(ledger.load_published_signals(w.db)),1)
            # Move to dated opening/close and actual simulated stop lifecycle,
            # retaining the one published reference (not a broker fill).
            w.advance(w.dates[56],"close");self.assertTrue(w.run()["success"])
            active=[t for t in w.latest()["active_trades"] if t["symbol"]=="S0" and not t.get("is_pending_entry")]
            self.assertTrue(active);self.assertTrue(active[0]["published"])
            self.assertFalse(active[0]["customer_execution_verified"])
            w.advance(w.dates[57],"close");self.assertTrue(w.run()["success"])
            closed=[t for t in w.latest()["closed_trades"] if t["symbol"]=="S0" and t["published"]]
            self.assertEqual(len(closed),1);self.assertEqual(closed[0]["reason"],"stop_loss")
            self.assertFalse(closed[0]["customer_execution_verified"])
            self.assertEqual(w.latest()["published_signal_kpis"]["total_trades"],1)
            self.assertEqual(w.run()["status"],"noop")

    def test_invalid_receipt_does_not_certify_or_resend(self):
        with World() as w:
            w.receipt=[{"message_id":0}]
            r=w.run()
            self.assertFalse(r["success"])
            self.assertEqual(len(w.sends),2)
            self.assertFalse(r["report"]["free_entries_sent"])
            self.assertEqual(ledger.load_published_signals(w.db),[])
            w.restart()
            w.receipt=[{"message_id":123}]
            again=w.run(force=True)
            self.assertFalse(again["success"])
            self.assertEqual(len(w.sends),2)
            self.assertEqual(ledger.load_published_signals(w.db),[])

    def test_phase_snapshot_never_rolls_back_completed_close(self):
        with World() as w:
            self.assertTrue(w.run()["success"])
            close=deepcopy(w.latest())
            # Exercise actual engine persistence with a later-completed
            # intraday calculation, reflecting a delayed replay worker.
            late=deepcopy(close);late["phase"]="midday";late["computed_at"]="2099-01-01T00:00:00+00:00"
            self.assertFalse(engine._persist_saved_snapshot(w.db,late))
            self.assertEqual(w.latest()["phase"],"close")
            # On restart a later write-time local intraday cache cannot outrank
            # a close snapshot of the same exchange session.
            w.cache.write_text(json.dumps(late));engine._SNAPSHOT_BOOTSTRAPPED=False
            cache=engine.get_cached_short_swings()
            self.assertEqual(cache["phase"],"close")

    def test_actual_price_loader_duplicate_malformed_and_unverified_close(self):
        with World() as w:
            # Actual public entry engine dry path consumes fake REST pages.
            # One stale row leaves partial state, and cannot authorize that symbol.
            day=w.now.date().isoformat()
            w.evidence["S0"]="2020-01-01T00:00:00Z"
            r=w.run(dry=True)
            self.assertFalse(r["success"])
            self.assertEqual(r["status"],"partial")
            self.assertIn("S0",r["report"]["close_unresolved_symbols"])
            self.assertEqual(r["count"],0)
            self.assertEqual(w.sends,[]);self.assertIsNone(w.latest())
            # Duplicate rows across same dated keys fail verified count.
            w.advance(day,"close")
            rows=w.db.tables["stock_prices"]
            rows.append(deepcopy(rows[-1]))
            r=w.run(dry=True);self.assertFalse(r["success"])
            self.assertIn("duplicate_or_unordered",r["message"])
            rows.pop();rows[-1]["open"]=-1
            r=w.run(dry=True);self.assertFalse(r["success"])
            self.assertIn("invalid_live_tail_quote",r["message"])

    def test_expired_intraday_retry_never_sends_stale_reference(self):
        with World() as w:
            day=w.dates[55]
            w.advance(day,"midday")
            w.receipt=[];w.error={"error_code":400}
            first=w.run()
            self.assertFalse(first["success"],first)
            self.assertEqual(len(w.sends),2);self.assertFalse(ledger.load_published_signals(w.db))
            # Late retry of exactly the already-computed midday checkpoint:
            # no new provider, no new delivery, no customer execution.
            w.advance(day,"close");w.phase="midday"
            w.receipt=[{"message_id":9}];w.error={}
            late=w.run(force=True)
            self.assertTrue(late["success"],late)
            self.assertEqual(len(w.sends),2)
            self.assertFalse(ledger.load_published_signals(w.db))
            # The same symbol independently qualifies on verified close. The
            # known-unsent rejected stale quote may not replace its EOD intent.
            w.phase="close";close=w.run()
            self.assertTrue(close["success"],close)
            self.assertEqual(len(w.sends),4)
            entries=ledger.load_published_signals(w.db)
            self.assertEqual(len(entries),1)
            self.assertNotIn("entry_kind",entries[0])
            self.assertEqual(entries[0]["reference_close"],11.75)

    def test_publication_reconciliation_only_exact_identity_and_receipt(self):
        with World() as w:
            self.assertTrue(w.run()["success"])
            saved=w.latest();record=ledger.load_published_signals(w.db)[0]
            pending=deepcopy(saved);trade=pending["active_trades"][0]
            trade["published"]=False
            for changed in ({**record,"reference_close":99.0},
                            {**record,"symbol":"OTHER"},
                            {**record,"publication_evidence":{"channel":"vip","receipts":[{"message_id":0}]}}):
                _,marked=daily._mark_acknowledged_entries(pending,[changed])
                self.assertFalse(marked)
            # Simulate durable annotation already committed, local file stale,
            # and process re-entering reconciliation with original calculation.
            w.cache.write_text(json.dumps(pending))
            annotated,updated=daily._reconcile_published_display(w.db,pending)
            self.assertFalse(updated)
            self.assertTrue(annotated["active_trades"][0]["published"])
            self.assertTrue(json.loads(w.cache.read_text())["active_trades"][0]["published"])
            self.assertEqual(len(w.sends),2)

    def test_real_cached_endpoint_entitlement_after_restart(self):
        import importlib.util
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        with World() as w:
            self.assertTrue(w.run()["success"]);w.restart()
            pm=types.ModuleType("api.perf_utils")
            pm.BoundedTTLCache=lambda **kw:object();pm.SingleFlight=lambda:object()
            pm.get_market_supabase=lambda *_:None
            pm.resolve_request_market=lambda _,market:market or "egx"
            pm.resolve_verified_viewer=lambda _:{"authenticated":False,"pro":False}
            spec=importlib.util.spec_from_file_location("integrated_short_route",Path(engine.__file__).parent/"routers/short_swings.py")
            route=importlib.util.module_from_spec(spec)
            with patch.dict(sys.modules,{"api.perf_utils":pm}):spec.loader.exec_module(route)
            app=FastAPI();app.include_router(route.router)
            # Actual route reads actual restored cache. Simulated same day.
            with patch.object(route,"dt",w.clock()):
                c=TestClient(app)
                free=c.get("/api/short-swings?is_pro=true")
                self.assertEqual(free.status_code,200)
                jf=free.json();self.assertFalse(jf["is_pro"])
                self.assertEqual(jf["active_trades"][0]["symbol"],"**")
                self.assertTrue(jf["active_trades"][0]["published"])
                self.assertIsNone(jf["active_trades"][0]["entry_price"])
                self.assertEqual(jf["display_freshness"],"current_verified")
                with patch.object(route,"resolve_verified_viewer",lambda _:{"authenticated":True,"pro":True}):
                    pro=c.get("/api/short-swings").json()
                self.assertTrue(pro["is_pro"])
                self.assertTrue(pro["active_trades"][0]["published"])
                self.assertFalse(pro["active_trades"][0]["customer_execution_verified"])
                self.assertEqual(pro["active_trades"][0]["reference_close"],11.75)
                self.assertNotIn("historical_simulation_unpriced_exit_records",pro)
                self.assertEqual(pro["historical_simulation_policy"],engine.EGX_HISTORICAL_SIMULATION_POLICY)

    def test_carried_pending_exposure_available_even_when_public_is_hidden(self):
        with World() as w:
            self.assertTrue(w.run()["success"]);w.restart()
            w.advance(w.dates[56],"midday")
            public=engine.get_cached_short_swings()
            self.assertEqual(public["display_freshness"],"previous_verified")
            self.assertEqual(public["active_trades"],[])
            self.assertIsNone(public["total_active"])
            self.assertEqual(engine.get_internal_carried_short_exposure(w.now),{"S0"})
            # Current verified snapshot takes over, still representing open risk.
            self.assertTrue(w.run()["success"])
            self.assertEqual(engine.get_internal_carried_short_exposure(w.now),{"S0"})
            w.advance(w.dates[57],"close");self.assertTrue(w.run()["success"])
            self.assertEqual(engine.get_internal_carried_short_exposure(w.now),set())

    def test_carried_exposure_unknown_not_false_zero(self):
        with World() as w:
            self.assertTrue(w.run()["success"]);good=w.latest()
            w.advance(w.dates[56],"midday")
            now=w.now
            # Missing/truncated, masked/corrupted, wrong phase/date, or partial
            # prior market close must not silently authorize another new entry.
            broken=[{**good,"total_active":0},
                    {**good,"active_trades":[{"symbol":"**","is_pending_entry":True}]},
                    {**good,"active_trades":None},
                    {**good,"phase":"morning"},
                    {**good,"as_of":w.dates[54]},
                    {**good,"session_complete":False},
                    {**good,"data_health":{**good["data_health"],"close_unresolved_symbols":{"S0":"unknown"}}},
                    {**good,"computed_at":"2099-01-01T00:00:00Z"}]
            for row in broken:
                with patch.object(engine,"_read_cached_short_swings_snapshot",return_value=row):
                    self.assertIsNone(engine.get_internal_carried_short_exposure(now),row)
            with patch.object(engine,"_read_cached_short_swings_snapshot",return_value={
                     **good,"active_trades":[],"total_active":0}):
                self.assertEqual(engine.get_internal_carried_short_exposure(now),set())

    def test_unknown_checkpoint_claim_cannot_send(self):
        with World() as w:
            w.db.fail_insert=True
            self.assertFalse(w.run()["success"])
            self.assertEqual(w.sends,[])
            self.assertIsNone(w.latest())

    def test_archived_daily_close_cache_read_only(self):
        path=os.environ.get("EGX_QA_ARCHIVE")
        if not path:self.skipTest("authorized historical archive path not supplied")
        with gzip.open(path,"rt") as f: data=json.load(f)
        df=pd.DataFrame(r for r in data if "2026-09-01" <= r["date"] <= "2026-12-24")
        with World(df) as w:
            dry=w.run(dry=True)
            self.assertTrue(dry["success"],dry)
            self.assertEqual(dry["count"],0)
            r=w.run()
            self.assertTrue(r["success"],r)
            self.assertEqual(r["count"],0)
            self.assertEqual(w.sends,[])
            cache=engine.get_cached_short_swings()
            self.assertEqual(cache["as_of"],"2026-12-24")
            self.assertEqual(cache["phase"],"close")
            self.assertEqual(cache["historical_simulation_policy"],engine.EGX_HISTORICAL_SIMULATION_POLICY)
            self.assertIsNone(cache["published_signal_kpis"])
            self.assertTrue(cache["session_complete"])
            print("ARCHIVE",len(df),df.symbol.nunique(),df.date.nunique(),cache.get("data_health",{}).get("current_live_symbols"),cache["kpis"]["total_trades"])
if __name__=="__main__":unittest.main()

