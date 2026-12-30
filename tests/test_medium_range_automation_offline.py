"""Real automatic admission worker tests, no provider, no messages, no DB writes."""
from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace
from unittest import TestCase, mock
from uuid import uuid5
import socket

from tests.test_medium_continuation_offline import DB, APPROVAL, approval, quote, stamp
from api.manual_medium import PLAN_KEY_PREFIX, PLAN_NS, Policy
from api.manual_medium_intraday import RANGE_MODE
from api.manual_medium_activate import run_approved_intraday_activation
from api.manual_medium_watch_checks import ATTEMPT_KEY

NOW = stamp("2026-12-30T11:00:00+02:00")
LEVELS = {"MHOT": (16.03,16.17,18.24,14.79), "QNBE": (55.86,56.27,62.28,52.27),
          "EFIH": (24.94,25.23,27.93,23.44)}
POLICY = Policy(2,20,10,20,{})
def planid(symbol): return str(uuid5(PLAN_NS,f"{APPROVAL}:{symbol}"))


class RangeDB(DB):
    def __init__(self):
        super().__init__()
        orig=approval()
        standard=orig["plans"][0]
        orig["plans"]=[]
        for sym,(lower,upper,target,stop) in LEVELS.items():
            orig["plans"].append({**standard,"id":planid(sym),"symbol":sym,"reference_close":lower,
              "entry_trigger":lower,"entry_ceiling":upper,"target_price":target,"stop_loss":stop,
              "potential_pct_at_ceiling":round(100*(target/upper-1),4)})
        self.rows[PLAN_KEY_PREFIX+"2026-12-29"]["payload"]=orig
        self.scans=[]
        self.calls=[]
        self.rejection=None
    def table(self,name):
        if name!="scan_results":
            return super().table(name)
        db=self
        class Query:
            filters={}
            def select(self,*a): self.filters={};return self
            def eq(self,key,value): self.filters[key]=value;return self
            def limit(self,n): return self
            def execute(self): return SimpleNamespace(data=deepcopy([r for r in db.scans if all(r.get(k)==v for k,v in self.filters.items())]))
        return Query()
    def rpc(self,name,args):
        self.calls.append((name,deepcopy(args)))
        assert name=="publish_public_range_watch"
        assert set(args)=={"p_row"} # no ML budget from Policy(2).
        row=args["p_row"]
        source=row["rich_details"]["recommendation_source"]
        cp=self.rows[ATTEMPT_KEY+source["watch_plan_id"]]["payload"]
        assert cp["status"]=="attempt_claimed" and cp["proposed"]==row
        if self.rejection:
            if isinstance(self.rejection,Exception):
                raise self.rejection
            return SimpleNamespace(execute=lambda:SimpleNamespace(data={"status":"rejected","reason":self.rejection}))
        saved={**deepcopy(row),"id":len(self.scans)+1,"created_at":NOW.isoformat()}
        self.scans.append(saved)
        return SimpleNamespace(execute=lambda:SimpleNamespace(data={"status":"inserted","row":saved}))

def points(prices, at):
    local=at.isoformat()
    return {sym:{**quote(price,local),"symbol":sym,"open":price,"high":price,"low":price,"volume":1}
        for sym,price in prices.items()}

class RangeAutomationTest(TestCase):
    def setUp(self):
        self.db=RangeDB()
        for name in ("connect","connect_ex"):
            p=mock.patch.object(socket.socket,name,side_effect=AssertionError("network forbidden"));p.start();self.addCleanup(p.stop)
        for name in ("api.manual_medium_activate.replace_checkpoint","api.manual_medium_continuation.replace_checkpoint"):
            p=mock.patch(name,self.db.write);p.start();self.addCleanup(p.stop)
        p=mock.patch("api.manual_medium_activate.runtime_ready",return_value=True);p.start();self.addCleanup(p.stop)
        p=mock.patch("api.manual_medium_entry_delivery.dispatch_confirmed_manual_medium_entry",return_value={"status":"checked"});self.send=p.start();self.addCleanup(p.stop)
    def run_at(self,prices,phase="morning",now=NOW):
        from datetime import timedelta
        fetch=mock.Mock(return_value=points(prices,now-timedelta(minutes=15)))
        # If the old gate/context builder were ever called, this test must fail.
        proof=mock.Mock(side_effect=AssertionError("model gates forbidden"))
        result=run_approved_intraday_activation(self.db,phase,clock=lambda:now,
            quote_fetch=fetch,context_load=proof,policy=POLICY)
        proof.assert_not_called()
        return result,fetch
    def test_all_three_admit_even_model_daily_limit_two(self):
        out,fetch=self.run_at({"MHOT":16.10,"QNBE":56.03,"EFIH":25.11})
        self.assertEqual("checked",out["status"])
        self.assertEqual(3,len(out["plans"]))
        self.assertEqual({"confirmed"},{r["status"] for r in out["plans"].values()})
        self.assertEqual(3,len(self.db.calls))
        self.assertEqual(3,len(self.db.scans))
        self.assertEqual(3,self.send.call_count)
        fetch.assert_called_once()
        for row in self.db.scans:
            src=row["rich_details"]["recommendation_source"]
            self.assertEqual(RANGE_MODE,src["activation_mode"])
            self.assertIs(src["technical_conditions_confirmed"],False)
            self.assertIs(src["range_confirmed"],True)
            self.assertEqual(APPROVAL,src["decision_id"])
            self.assertEqual("2026-12-29",src["original_watch_session"])
            self.assertIsNone(row["precision"])
            self.assertIsNone(row["rich_details"]["entry_snapshot"]["technical_confirmation"])
    def test_midday_checks_remaining_symbol_no_duplicate_row(self):
        out,_=self.run_at({"MHOT":16.37,"QNBE":56.85,"EFIH":25.11})
        self.assertEqual(1,len(self.db.scans))
        self.assertEqual("confirmed",out["plans"][planid("EFIH")]["status"])
        self.assertEqual("pending",out["plans"][planid("MHOT")]["status"])
        self.assertEqual("pending",out["plans"][planid("QNBE")]["status"])
        out,fetch=self.run_at({"MHOT":16.17,"QNBE":56.27},"midday",stamp("2026-12-30T12:30:00+02:00"))
        self.assertEqual({"MHOT","QNBE","EFIH"},{r["symbol"] for r in self.db.scans})
        self.assertEqual(3,len(self.db.calls))
        self.assertEqual("already_confirmed",out["plans"][planid("EFIH")]["status"])
        self.assertEqual({"MHOT","QNBE"},set(fetch.call_args.args[0]))
    def test_price_basis_discontinuity_and_wrong_symbol_not_admitted(self):
        original=self.db.rows[PLAN_KEY_PREFIX+"2026-12-29"]["payload"]
        mhot=next(p for p in original["plans"] if p["symbol"]=="MHOT")
        mhot["reference_close"]=50.0
        out,_=self.run_at({"MHOT":16.10})
        self.assertEqual("price_basis_review_required",out["plans"][planid("MHOT")]["reason"])
        self.assertFalse(self.db.calls or self.db.scans)
        raw=points({"EFIH":25.11},stamp("2026-12-30T10:45:00+02:00"))
        raw["EFIH"]["symbol"]="WRONG"
        out=run_approved_intraday_activation(self.db,"morning",clock=lambda:NOW,quote_fetch=lambda *_:raw,policy=POLICY)
        self.assertEqual("pending",out["plans"][planid("EFIH")]["status"])
        self.assertFalse(self.db.calls or self.db.scans)
        self.send.assert_not_called()
    def test_no_late_close_or_stale_quote_inference(self):
        out,fetch=self.run_at({"EFIH":25.11},"close",stamp("2026-12-30T17:00:00+02:00"))
        self.assertEqual("certified_close_is_separate",out["status"])
        fetch.assert_not_called()
        raw=points({"MHOT":16.10,"QNBE":56.03,"EFIH":25.11},stamp("2026-12-29T10:45:00+02:00"))
        out=run_approved_intraday_activation(self.db,"morning",clock=lambda:NOW,
             quote_fetch=lambda *_:raw,policy=POLICY)
        self.assertEqual({"pending"},{x["status"] for x in out["plans"].values()})
        self.assertFalse(self.db.calls or self.db.scans)
        self.send.assert_not_called()
    def test_missing_rpc_retries_only_definitive_no_write(self):
        err=RuntimeError("RPC absent");err.code="PGRST202";self.db.rejection=err
        first,_=self.run_at({"EFIH":25.11})
        self.assertEqual("range_rpc_not_installed",first["plans"][planid("EFIH")]["reason"])
        self.assertFalse(self.db.scans)
        self.db.rejection=None
        second,_=self.run_at({"EFIH":25.13},"midday",stamp("2026-12-30T12:30:00+02:00"))
        self.assertEqual("confirmed",second["plans"][planid("EFIH")]["status"])
        self.assertEqual(1,len(self.db.scans))
    def test_unknown_rpc_response_never_retried_or_notified(self):
        self.db.rejection=TimeoutError("unknown")
        first,_=self.run_at({"EFIH":25.11})
        self.assertEqual("unknown",first["plans"][planid("EFIH")]["status"])
        self.db.rejection=None
        second,_=self.run_at({"EFIH":25.13},"midday",stamp("2026-12-30T12:30:00+02:00"))
        self.assertEqual("unknown",second["plans"][planid("EFIH")]["status"])
        self.assertEqual(1,len(self.db.calls))
        self.send.assert_not_called()
