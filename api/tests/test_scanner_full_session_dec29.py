"""EGX scanner session/fault integration against actual native entrypoint.

All market observations, RPC receipts, and clocks are synthetic. No network,
real Telegram/push send, production persistence, or brokerage fill.
"""
import json
import unittest
from contextlib import ExitStack
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from types import SimpleNamespace
import sys
import uuid
from urllib.parse import parse_qs

import api.scanner_alerts_engine as eng


class SyntheticSession:
    DAY="2026-12-29"
    def __init__(self):
        self.wall=datetime(2026,12,29,8,0,tzinfo=timezone.utc)
        self.state={"is_active":True,"market_hours_only":True,"active_signals":[],"closed_signals":[]}
        self.revision=0
        self.ledger={}
        self.sent=[]
        self.fetches=0
        self.regime="sideways"
        self.available=True
        self.reply=321
        self.fail_final=False
        self.fail_claim_save=False
        self.quotes={}
        self.stack=ExitStack()
        self.coverage=50
        self.symbols=["UP","DOWN","GAP","LATE","UNKNOWN"]+[f"FX{i:02}" for i in range(75)]

    def __enter__(self):
        parent=self
        class Clock(datetime):
            @classmethod
            def now(cls,tz=None):
                return parent.wall.astimezone(tz) if tz else parent.wall.replace(tzinfo=None)
        for k,v in {
            "datetime":Clock,
            "supabase_get":self.get,"supabase_rpc":self.rpc,"_cas_scanner_state":self.cas,
            "_fetch_live_egx_market_snapshot":self.fetch,"send_telegram_alert":self.send,
            "supabase_upsert":lambda *a,**k: (_ for _ in ()).throw(AssertionError("unexpected upsert")),
            "_mirror_scanner_alert_push":lambda *a,**k: (_ for _ in ()).throw(AssertionError("unexpected push")),
            "_load_egx_cross_system_open_symbols":lambda **_kw:set(),
            "resolve_confirmed_action_dates_for_active":lambda *a,**k:{},
            "_egx_market_benchmark_gate":lambda d:{"date":d,"available":self.available,
               "downtrend":self.regime in {"panic","bear","stressed"},"regime":self.regime},
        }.items():
            self.stack.enter_context(patch.object(eng,k,v))
        self.stack.enter_context(patch.dict(sys.modules,{"api.stock_ai":SimpleNamespace(supabase=object(),_init_supabase=lambda:None)}))
        self.stack.enter_context(patch.dict(eng.os.environ,{},clear=True))
        return self
    def __exit__(self,*args):
        self.stack.close()

    def baseline(self, date):
        ind=[{"symbol":sym,"exchange":"EGX","date":date,"close":10.0,"volume":900000,
              "vol_sma20":1000000,"r_vol":.9,"rsi_14":54,"ema_20":10.0,"ema_50":9.4,"bb_upper":10.8}
             for sym in self.symbols]
        prices=[{"symbol":sym,"exchange":"EGX","date":date,"close":10.0,"volume":900000,
                 "open":9.95,"high":10.05,"low":9.9} for sym in self.symbols]
        return {"version":1,"session":date,"expected_symbols":80,"indicators":ind,"prices":prices,
                "reason":"verified_prior_close"}
    def get(self, endpoint, timeout=15):
        if endpoint.startswith("market_cache?cache_key=eq.scanner_egx_completed_baseline_v1"):
            date=eng._previous_egx_session(self.wall.astimezone(eng.CAIRO_TZ).date())
            return [{"payload":self.baseline(date)}]
        if endpoint.startswith("bot_states?"):
            return [{"state":deepcopy(self.state),"updated_at":str(self.revision)}]
        if endpoint.startswith("scanner_dispatch_log?"):
            q=parse_qs(endpoint.split("?",1)[1])
            keys={"id":"id","batch_hash":"batch_hash","chat_id":"chat_id","dispatch_date":"dispatch_date"}
            return [deepcopy(v) for v in self.ledger.values()
                    if all(str(v[db])==q[k][0].removeprefix("eq.") for k,db in keys.items() if k in q)]
        raise AssertionError("unplanned get "+endpoint)
    def cas(self, expected, state):
        assert expected["updated_at"]==str(self.revision)
        if self.fail_final and any(x.get("dispatch_state")=="delivery_accepted" for x in state.get("active_signals",[])):
            self.fail_final=False
            return None
        if self.fail_claim_save and any(x.get("dispatch_state")=="claimed" for x in state.get("active_signals",[])):
            self.fail_claim_save=False
            return None
        self.revision+=1
        self.state=deepcopy(state)
        return {"state":deepcopy(self.state),"updated_at":str(self.revision)}
    def rpc(self,name,p):
        if name=="acquire_scanner_dispatch_lock":
            k=(p["p_chat_id"],p["p_date"],p["p_batch_hash"])
            if k in self.ledger: return {"allowed":False,"reason":"duplicate"}
            self.ledger[k]={"id":str(uuid.uuid4()),"status":"pending","message_id":None,
                            "chat_id":k[0],"dispatch_date":k[1],"batch_hash":k[2],
                            "category":p["p_category"]}
            return {"allowed":True,"dispatch_id":self.ledger[k]["id"]}
        if name=="confirm_scanner_dispatch":
            for v in self.ledger.values():
                if v["id"]==p["p_dispatch_id"]:
                    v.update(status="delivered",message_id=p.get("p_message_id"))
                    return {}
            raise AssertionError("unknown claim")
        if name=="delete_pending_dispatch":
            raise AssertionError("no automatic release permitted")
        raise AssertionError(name)
    def send(self,cid,text,**kwargs):
        self.sent.append((str(cid),text,deepcopy(kwargs)))
        assert kwargs.get("single_attempt") is True
        return self.reply
    def fetch(self, limit=350, meta=None, *, fallback_symbols=None, entry_symbols=(),
              required_entry_overlay=0):
        self.fetches+=1
        meta.update(price_as_of=(self.wall-timedelta(minutes=15)).isoformat(),
                    fetched_at=self.wall.isoformat(),update_mode="delayed_streaming_900",data_delay_seconds=900)
        return deepcopy(self.quotes)
    def quote(self, *, close=10.0, opening=10.0, high=None, low=None, volume=1000,
              change=.2, rsi=55, age=15, verified=True, delay=900):
        return {"close":close,"open":opening,"high":high if high is not None else max(close,opening)+.01,
            "low":low if low is not None else min(close,opening)-.01,"volume":volume,
            "change_pct":change,"rsi_14":rsi,"ema_10":10.0,
            "price_as_of":(self.wall-timedelta(minutes=age)).isoformat(),"price_as_of_verified":verified,
            "ohlc_verified":True,"data_delay_seconds":delay,"live_features_verified":True,
            "observation_provider":"tradingview_screener"}
    def run(self, hhmm, candidates=None, *, coverage=50, date=DAY, age=15, no_quotes=False):
        self.wall=datetime.fromisoformat(f"{date}T{hhmm}:00+02:00").astimezone(timezone.utc)
        if no_quotes:
            self.quotes={}
        else:
            # exactly requested number including candidates
            c={name:self.quote(**{**facts,"age":facts.get("age",age)}) for name,facts in (candidates or {}).items()}
            self.quotes={sym:self.quote(age=age) for sym in self.symbols[5:5+max(0,coverage-len(c))]}
            self.quotes.update(c)
        return eng.execute_scanner_alerts_native(force=False,force_dispatch=False)
    def active(self,sym):
        return next((x for x in self.state["active_signals"] if x["symbol"]==sym),None)
    def closed(self,sym):
        return next((x for x in self.state["closed_signals"] if x["symbol"]==sym),None)
    def count(self,key, status=None):
        return sum(v["category"]==key and (status is None or v["status"]==status) for v in self.ledger.values())

VOL={"close":10.35,"opening":10.3,"high":10.4,"low":10.,"volume":500000,"change":3.5,"rsi":60}

class ScannerSessionContracts(unittest.TestCase):
    def test_full_session_with_delayed_entry_target_stop_and_fault_tape(self):
        with SyntheticSession() as s:
            # Full session synthetic 5-minute clocks + delayed drain. Only specified
            # candidate observations; other ticks are positive-volume non-candidates.
            for minute in range(600,891,5):
                t=f"{minute//60:02}:{minute%60:02}"
                qs={}
                if 630<=minute<=640: qs={"UP":VOL,"DOWN":VOL}
                if minute==645:
                    qs={"UP":VOL,"DOWN":VOL} # event == delivery, not eligible yet
                if minute==650:
                    qs={"UP":VOL,"DOWN":VOL}
                if minute==655:
                    qs={"UP":{**VOL,"age":23},"DOWN":{**VOL,"age":23}} # backwards event
                if minute==660:
                    qs={"UP":{**VOL,"close":11.0,"high":11.02},
                        "DOWN":{**VOL,"close":9.9,"low":9.88}}
                out=s.run(t,qs,coverage=49 if minute==625 else 50,no_quotes=minute==635)
                self.assertTrue(out["ok"],(t,out))
                if minute<630: self.assertFalse(s.state["active_signals"])
                if minute==630:
                    self.assertEqual(s.count("intraday_scan","delivered"),2)
                    self.assertEqual(s.active("UP")["entry_state"],"pending_observation")
                    self.assertIsNone(s.active("UP")["return_pct"])
                if minute==645: self.assertEqual(s.active("UP")["entry_state"],"pending_observation")
                if minute in (650,655):
                    self.assertEqual(s.active("UP")["entry_state"],"reference_eligible")
                    self.assertEqual(s.active("UP")["entry_observed_at"],"2026-12-29T08:35:00+00:00")
                if minute==660:
                    self.assertEqual(s.closed("UP")["status"],"target_hit")
                    self.assertEqual(s.closed("DOWN")["status"],"stopped_out")
            self.assertEqual(s.count("intraday_scan","delivered"),2)
            sent_types = [kw.get("push_service_type") for _, _, kw in s.sent]
            self.assertIn("scanner_alert_entry", sent_types)
            self.assertIn("scanner_alert_target_exit", sent_types)
            self.assertIn("scanner_alert_stop_exit", sent_types)
            self.assertIn("scanner_alert_target_promotion", sent_types)
            self.assertEqual(len(s.state["closed_signals"]),2)
            self.assertEqual(s.state["signals_kpis"]["verified_observed_model_closed"],2)
            self.assertEqual(s.fetches,59)
            self.assertEqual(s.state["last_scan"]["new_entries_allowed"],False)
            self.assertFalse(s.run("14:55")["ok"])
            self.assertEqual(s.fetches,59)

    def test_bad_receipt_unknown_never_confirms_or_retries(self):
        for receipt in (None, True, 1.5, "1", -1):
            with self.subTest(receipt=receipt),SyntheticSession() as s:
                s.reply=receipt
                out=s.run("10:30",{"UNKNOWN":VOL})
                self.assertEqual(out["alerts_dispatched"],0)
                self.assertEqual(s.count("intraday_scan","pending"),1)
                self.assertEqual(s.closed("UNKNOWN")["status"],"delivery_unconfirmed")
                s.reply=321
                s.run("10:35",{"UNKNOWN":VOL})
                self.assertEqual(len(s.sent),1)
                self.assertEqual(s.state["signals_kpis"]["counted_closed"],0)

    def test_final_persist_failure_recovers_actual_ledger_without_resend(self):
        with SyntheticSession() as s:
            s.fail_final=True
            out=s.run("10:30",{"UP":VOL})
            self.assertFalse(out["ok"])
            self.assertEqual(len(s.sent),1)
            self.assertEqual(s.count("intraday_scan","delivered"),1)
            s.run("10:40",{"UP":VOL}) # expired lease recovered, entry eligible only later
            sig=s.active("UP")
            self.assertEqual(sig["dispatch_state"],"delivery_accepted_recovered")
            self.assertEqual(sig["entry_state"],"pending_observation")
            self.assertEqual(len(s.sent),1)

    def test_claim_persist_failure_prevents_send_and_no_retry(self):
        with SyntheticSession() as s:
            s.fail_claim_save=True
            self.assertFalse(s.run("10:30",{"UP":VOL})["ok"])
            self.assertFalse(s.sent)
            self.assertEqual(s.count("intraday_scan","pending"),1)
            s.run("10:40",{"UP":VOL})
            self.assertFalse(s.sent)
            self.assertEqual(s.closed("UP")["status"],"delivery_unconfirmed")

    def test_gap_after_receipt_cancels_without_loss_and_late_needs_next_session(self):
        with SyntheticSession() as s:
            s.run("13:20",{"GAP":{**VOL,"volume":3000000}})
            self.assertEqual(s.active("GAP")["entry_state"],"pending_observation")
            s.run("13:40",{"GAP":{**VOL,"volume":3000000,"close":10.6,"high":10.8},
                           "LATE":{**VOL,"volume":3000000}})
            self.assertEqual(s.closed("GAP")["status"],"cancelled")
            self.assertIn("scanner_alert_cancelled", [kw.get("push_service_type") for _, _, kw in s.sent])
            self.assertIsNone(s.closed("GAP")["return_pct"])
            self.assertTrue(s.active("LATE")["is_late_session"])
            s.run("14:15",{"LATE":VOL})
            self.assertEqual(s.active("LATE")["entry_state"],"pending_observation")
            s.run("10:30",{"LATE":VOL},date="2026-12-30")
            self.assertEqual(s.active("LATE")["entry_state"],"reference_eligible")

    def test_malformed_delay_not_accepted_as_valid_freshness(self):
        with SyntheticSession() as s:
            s.run("11:30",{"UP":{**VOL,"volume":3000000,"age":45,"delay":999999}})
            self.assertFalse(s.state["active_signals"])
            self.assertFalse(s.sent)

    def test_kpi_conflicting_identity_and_repeated_rows_quarantined_without_mutation(self):
        one={"id":"a","delivered":True,"return_pct":5.0}
        two={"id":"b","delivered":True,"return_pct":-2}
        rows=[one,deepcopy(one),two,{**two,"return_pct":9}]
        copy=deepcopy(rows)
        out=eng.compute_scanner_signals_kpis(rows,[])
        self.assertEqual(out["counted_closed"],1)
        self.assertEqual(out["avg_return_pct"],5.)
        self.assertEqual(out["excluded_duplicate_or_conflict"],3)
        self.assertEqual(rows,copy)

    def test_kpi_impossible_return_provenance_and_extreme_finite_math(self):
        rows=[{"id":"a","delivered":True,"return_pct":1e308},
              {"id":"b","delivered":True,"return_pct":1e308},
              {"id":"c","delivered":True,"return_pct":-2},
              {"id":"bad","delivered":True,"return_pct":1e308,"entry_price":10,"exit_price":11},
              {"id":"below_zero","delivered":True,"return_pct":-101},
              {"id":"claim","delivered":True,"return_pct":3,"entry_evidence":"post_publication_provider_quote_not_actual_fill",
                "outcome_evidence":"provider_observed_model_exit_not_actual_fill"}]
        out=eng.compute_scanner_signals_kpis(rows,[])
        self.assertEqual(out["counted_closed"],4)
        self.assertEqual(out["verified_observed_model_closed"],0)
        self.assertEqual(out["invalid_return_evidence"],2)
        self.assertEqual(out["avg_return_pct"],5e307)
        json.dumps(out,allow_nan=False)


    def test_horizon_waits_for_terminal_observation_and_never_uses_stale_close(self):
        with SyntheticSession() as s:
            s.run("10:30",{"UP":VOL})
            hold={**VOL,"low":10.2}
            s.run("10:50",{"UP":hold})
            self.assertEqual(s.active("UP")["entry_state"],"reference_eligible")
            for date in ("2026-12-30","2026-12-31"):
                s.run("14:45",{"UP":hold},date=date)
                self.assertIsNotNone(s.active("UP"))
            date="2027-01-03"
            s.run("14:35",{"UP":hold},date=date)
            self.assertIsNotNone(s.active("UP"))
            self.assertEqual(s.active("UP")["expiry_evidence"],"pending_valid_terminal_observation")
            s.run("14:40",{},date=date,no_quotes=True)
            self.assertIsNotNone(s.active("UP"))
            s.run("14:45",{"UP":hold},date=date)
            self.assertIsNone(s.active("UP"))
            self.assertEqual(s.closed("UP")["expiry_evidence"],"observed_session_close_quote")
            self.assertEqual(s.closed("UP")["return_pct"],0.0)
            self.assertEqual(s.closed("UP")["exit_observed_at"],"2027-01-03T12:30:00+00:00")

    def test_actual_single_attempt_receipts_and_explicit_parse_error_retry(self):
        class Resp:
            def __init__(self,status,b):self.status_code=status;self.b=b
            def json(self):return self.b
        class FakeResponses:
            def __init__(self,seq):self.seq=list(seq);self.requests=[]
            def post(self,url,**kw):
                self.requests.append(kw.get("json").copy())
                r=self.seq.pop(0)
                if isinstance(r,Exception):raise r
                return r
        for code,msg,push_expected in ((200,42,1),(200,1.5,0),(200,"1",0),(200,True,0),(429,42,0)):
            fake=FakeResponses([Resp(code,{"ok":True,"result":{"message_id":msg}})])
            with patch.dict(eng.os.environ,{"TELEGRAM_BOT_TOKEN":"fixture-not-real"},clear=True), \
                 patch.object(eng.requests,"post",fake.post),patch.object(eng,"_mirror_scanner_alert_push") as push:
                got=eng.send_telegram_alert("-1000","<b>fixture</b>",single_attempt=True)
                self.assertEqual(len(fake.requests),1)
                self.assertEqual(push.call_count,push_expected)
                self.assertEqual(got,msg if push_expected else False)
        fake=FakeResponses([Resp(400,{"ok":False,"description":"can't parse entities"}),
                            Resp(200,{"ok":True,"result":{"message_id":42}})])
        with patch.dict(eng.os.environ,{"TELEGRAM_BOT_TOKEN":"fixture-not-real"},clear=True), \
             patch.object(eng.requests,"post",fake.post),patch.object(eng,"_mirror_scanner_alert_push") as push:
            self.assertEqual(eng.send_telegram_alert("-1000","<b>fixture</b>",single_attempt=True),42)
            self.assertEqual(len(fake.requests),2)
            self.assertNotIn("parse_mode",fake.requests[1]);self.assertEqual(push.call_count,1)
        fake=FakeResponses([TimeoutError("fixture")])
        with patch.dict(eng.os.environ,{"TELEGRAM_BOT_TOKEN":"fixture-not-real"},clear=True), \
             patch.object(eng.requests,"post",fake.post),patch.object(eng,"_mirror_scanner_alert_push") as push:
            self.assertFalse(eng.send_telegram_alert("-1000","fixture",single_attempt=True))
            self.assertEqual(len(fake.requests),1);self.assertFalse(push.called)
        with patch.object(eng,"supabase_rpc") as rpc:
            for bad in (None,True,1.5,"1",-1):
                eng.confirm_dispatch_slot("fixture",bad)
            self.assertFalse(rpc.called)
            eng.confirm_dispatch_slot("fixture",42)
            rpc.assert_called_once_with("confirm_scanner_dispatch",{"p_dispatch_id":"fixture","p_message_id":42})


    def test_fixed_cost_and_claimed_observation_price_provenance(self):
        proper={"id":"ok","delivered":True,"return_pct":5.0,"net_return_pct":4.5,"entry_state":"reference_eligible",
            "entry_price":10,"exit_price":10.5,"entry_observation_price":10.03,"max_entry_price":10.05,
            "target_1":10.5,"status":"target_hit","exit_mode":"target",
            "exit_observation_quote":10.4,"exit_observation_high":10.6,"exit_observation_low":10.3,
            "delivered_message_id":456,"entry_evidence":"post_publication_provider_quote_not_actual_fill",
            "outcome_evidence":"provider_observed_model_exit_not_actual_fill",
            "delivered_at":"2026-12-29T08:30:00Z","entry_observed_at":"2026-12-29T08:35:00Z",
            "exit_observed_at":"2026-12-29T08:40:00Z","exit_recorded_at":"2026-12-29T08:55:00Z"}
        corrupt=[{**proper,"id":"late","entry_observation_price":20.0,"net_return_pct":-1e300},
                 {**proper,"id":"range","exit_observation_high":10.45},
                 {**proper,"id":"time","entry_observed_at":"2026-12-29T08:15:00Z"},
                 {**proper,"id":"bad_range","exit_observation_quote":10.5,"exit_observation_high":-1}]
        out=eng.compute_scanner_signals_kpis([proper,*corrupt],[])
        self.assertEqual(out["counted_closed"],5)
        self.assertEqual(out["verified_observed_model_closed"],1)
        self.assertEqual(out["incomplete_observation_provenance"],4)
        self.assertEqual(out["net_fallback_missing_or_invalid"],1)
        self.assertEqual(out["net_avg_return_pct"],4.5)
        json.dumps(out,allow_nan=False)


    def test_known_cross_system_exposure_blocks_new_not_pending_or_exits(self):
        with SyntheticSession() as s:
            with patch.object(eng,"_load_egx_cross_system_open_symbols",return_value={"UP"}):
                s.run("10:30",{"UP":VOL,"DOWN":VOL})
            self.assertIsNone(s.active("UP"))
            self.assertIsNotNone(s.active("DOWN"))
            with patch.object(eng,"_load_egx_cross_system_open_symbols",return_value={"DOWN"}):
                s.run("10:50",{"DOWN":VOL})
                self.assertEqual(s.active("DOWN")["entry_state"],"reference_eligible")
                s.run("11:00",{"DOWN":{**VOL,"close":11.0,"high":11.02}})
                self.assertEqual(s.closed("DOWN")["status"],"target_hit")
            self.assertEqual(s.count("intraday_scan","delivered"),1)


    def test_cross_exposure_contract_carry_empty_unknown_truncated(self):
        clock=datetime(2026,12,29,8,10,tzinfo=timezone.utc)
        ss=SimpleNamespace(get_internal_carried_short_exposure=lambda now:{"PRIOR"} if now==clock else None)
        with patch.dict(sys.modules,{"api.short_swings_engine":ss}), \
             patch.object(eng,"supabase_get",return_value=[{"symbol":"MED.EGX"}]):
            self.assertEqual(eng._load_egx_cross_system_open_symbols(now=clock),{"MED","PRIOR"})
        for medium,short,expect in (([],set(),set()),([],None,None),
              (None,set(),None),([{"symbol":"X"}]*50,set(),None),([{}],set(),None)):
            ss=SimpleNamespace(get_internal_carried_short_exposure=lambda now:short)
            with patch.dict(sys.modules,{"api.short_swings_engine":ss}),patch.object(eng,"supabase_get",return_value=medium):
                self.assertEqual(eng._load_egx_cross_system_open_symbols(now=clock),expect)

    def test_unknown_exposure_closes_existing_but_does_not_open_new(self):
        with SyntheticSession() as s:
            s.run("10:30",{"DOWN":VOL})
            with patch.object(eng,"_load_egx_cross_system_open_symbols",return_value=None):
                out=s.run("10:50",{"DOWN":VOL,"UP":VOL})
                self.assertFalse(out["new_entries_allowed"])
                self.assertFalse(out["cross_system_exposure_verified"])
                self.assertEqual(s.active("DOWN")["entry_state"],"reference_eligible")
                self.assertIsNone(s.active("UP"))
                s.run("11:00",{"DOWN":{**VOL,"close":11.0,"high":11.02},"UP":VOL})
                self.assertEqual(s.closed("DOWN")["status"],"target_hit")
            self.assertEqual(s.count("intraday_scan","delivered"),1)


    def test_linked_actual_short_carried_cache_and_native_fast_entry_gate(self):
        from api import short_swings_engine as short
        from tempfile import TemporaryDirectory
        from pathlib import Path
        read_exposure = eng._load_egx_cross_system_open_symbols
        # Exact prior verified close is known even though public display hides
        # its active trades before a new current Short refresh.
        carried={"status":"ok","market":"EGX","as_of":"2026-12-28","phase":"close",
                 "computed_at":"2026-12-28T14:46:00+02:00","session_complete":True,
                 "data_health":{"policy":short.EGX_HISTORY_POLICY,"status":"verified",
                                "close_evidence":"exact_verified_row_versions","close_unresolved_symbols":{}},
                 "active_trades":[{"symbol":"UP","is_pending_entry":True}],
                 "total_active":1,"kpis":{}}
        with TemporaryDirectory() as tmp,SyntheticSession() as s:
            path=Path(tmp)/"short.json"
            path.write_text(json.dumps(carried))
            current_read=s.get
            def with_medium(endpoint,timeout=15):
                if endpoint.startswith("scan_results?"): return []
                return current_read(endpoint,timeout)
            with patch.object(short,"CACHE_PATHS",[path]), \
                 patch.object(short,"_SNAPSHOT_BOOTSTRAPPED",True), \
                 patch.object(eng,"supabase_get",with_medium), \
                 patch.object(eng,"_load_egx_cross_system_open_symbols",read_exposure):
                hidden=short.classify_egx_display_snapshot(carried,datetime.fromisoformat("2026-12-29T10:30:00+02:00"))
                self.assertEqual(hidden["active_trades"],[]);self.assertIsNone(hidden["total_active"])
                out=s.run("10:30",{"UP":VOL,"DOWN":VOL})
                self.assertTrue(out["cross_system_exposure_verified"])
                self.assertIsNone(s.active("UP"));self.assertIsNotNone(s.active("DOWN"))
                fresh={**carried,"as_of":"2026-12-29","phase":"morning","computed_at":"2026-12-29T10:32:00+02:00",
                       "session_complete":False,"active_trades":[],"total_active":0}
                path.write_text(json.dumps(fresh))
                out=s.run("10:35",{"UP":VOL,"DOWN":VOL})
                self.assertTrue(out["cross_system_exposure_verified"])
                self.assertIsNotNone(s.active("UP"))
                path.write_text(json.dumps({**fresh,"total_active":1}))
                out=s.run("10:55",{"UP":VOL,"DOWN":VOL,"GAP":VOL})
                self.assertFalse(out["cross_system_exposure_verified"])
                self.assertIsNone(s.active("GAP"))
                self.assertEqual(s.active("DOWN")["entry_state"],"reference_eligible")
                s.run("11:00",{"DOWN":{**VOL,"close":11.0,"high":11.02}})
                self.assertEqual(s.closed("DOWN")["status"],"target_hit")

