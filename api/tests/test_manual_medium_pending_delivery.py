"""Isolated real staging/dispatch/checkpoint and route tests; no outbound."""
import ast
import copy
import datetime as dt
import os
from pathlib import Path
import socket
import sys
from uuid import UUID
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from api import manual_medium as M, manual_medium_admin as A, manual_medium_vip as V

CANDIDATE = Path(__file__).resolve().parents[1]


def funcs(path, names, target):
    nodes = [node for node in ast.parse(path.read_bytes()).body
             if isinstance(node, ast.FunctionDef) and node.name in names]
    if {node.name for node in nodes} != set(names):
        raise AssertionError("missing expected scheduler hook")
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec"), target)
    return target


SESSION, NEXT = "2026-12-28", "2026-12-29"
TICKER = "QAABC"
UTC = dt.timezone.utc
STAMP = SESSION+"T13:05:00+00:00"
ID = UUID("7f79f5c9-10d7-4504-a70e-37afe5658804")


def bar(day, op=100, hi=101, lo=99, cl=100, vol=50_000):
    return dict(symbol=TICKER,exchange="EGX",date=day,open=op,high=hi,low=lo,close=cl,volume=vol,
                updated_at=day+"T13:05:00+00:00")


def standard_evidence():
    return dict(quote=bar(SESSION),verified_quotes={TICKER:STAMP},
                market_gate=dict(available=True,stale=False,blocked=False,market_context=dict(
                    date=SESSION,egx30=dict(date=SESSION,close=40000,sessions=80),
                    egx100=dict(date=SESSION,close=20000,sessions=80))),
                inventory=dict(source="EODHD",observed_at="2026-12-27T08:00:00+00:00",symbols=[TICKER]),
                eligible=dict(symbol=TICKER,exchange="EGX",date=SESSION,last_close=100,entry_liquidity=dict(eligible=True)),
                sectors=dict(date=SESSION,sectors={"research":{"block_new_buys":False}}),sector="Research")


class Query:
    def __init__(self,db,table):
        self.db=db; self.table=table; self.ops=[]; self.values=None; self.cap=None; self.operation="read"
    def select(self,_): return self
    def eq(self,k,v): self.ops.append((k,"eq",v)); return self
    def lte(self,k,v): self.ops.append((k,"lte",v)); return self
    def gte(self,k,v): self.ops.append((k,"gte",v)); return self
    def in_(self,k,v): self.ops.append((k,"in",v)); return self
    def order(self,k,desc=False): return self
    def limit(self,n): self.cap=n; return self
    def update(self,values): self.values=values; self.operation="update";return self
    def insert(self,values): self.values=values; self.operation="insert";return self
    def execute(self):
        pool=self.db.tables.setdefault(self.table,[])
        if self.operation=="insert":
            assert self.table=="short_swing_checkpoints"
            if any(r["checkpoint_key"]==self.values["checkpoint_key"] for r in pool):
                raise ValueError("duplicate primary key")
            pool.append(copy.deepcopy(self.values)); return SimpleNamespace(data=[])
        rows=pool
        for k, op, v in self.ops:
            def val(r):
                if "->>" in k:
                    obj, field = k.split("->>")
                    return (r.get(obj) or {}).get(field)
                return r.get(k, "")
            rows=[r for r in rows if
                (val(r)==v if op=="eq" else val(r) in v if op=="in" else
                 val(r)<=v if op=="lte" else val(r)>=v)]
        if self.cap is not None: rows=rows[:self.cap]
        if self.operation=="update":
            assert self.table in {"scan_results","short_swing_checkpoints"}
            for r in rows:r.update(copy.deepcopy(self.values))
            self.db.writes+=len(rows)
        return SimpleNamespace(data=copy.deepcopy(rows))


class DB:
    def __init__(self,rows=None,prices=None):
        self.writes=0
        self.tables={"scan_results":rows or [],"stock_prices":prices or [],"market_heatmap":[]}
    def table(self,t):return Query(self,t)


POLICY=M.Policy(2,20,10,20,{})
API=sys.modules["api"]


CHAT = -1001234567890
OTHER = -1009876543210


def ts(value):
    return dt.datetime.fromisoformat(f"{NEXT}T{value}+02:00")


def idea(symbol, trigger, cap, target, stop):
    return M.ReviewedPlan(symbol, trigger, target, stop, "سبب متابعة اصطناعي & واضح",
                          cap, ("تحقق من تحسن السيولة",))


def evidence(symbol, close):
    raw = standard_evidence()
    raw["quote"].update(symbol=symbol, open=close, high=close+0.1, low=close-0.1, close=close)
    raw["verified_quotes"] = {symbol: STAMP}
    raw["inventory"]["symbols"] = [symbol]
    raw["eligible"].update(symbol=symbol, last_close=close)
    return raw


class PendingDelivery(unittest.TestCase):
    def setUp(self):
        self.db = DB()
        guard = patch.multiple(socket.socket, connect=self.denied, connect_ex=self.denied)
        guard.start()
        self.addCleanup(guard.stop)
        self.approval = M.ApprovedWatchList(ID, NEXT, ts("04:40:00"), (
            idea("QAONE","16.03","16.17","18.24","14.79"),
            idea("QATWO","55.86","56.27","62.28","52.27"),
            idea("QATHREE","24.94","25.23","27.93","23.44"),
        ), ts("07:00:00"))
        self.ev = {name:evidence(name, price) for name, price in
                   (("QAONE",16.03),("QATWO",55.61),("QATHREE",24.94))}
        self.ledger=M.CheckpointLedger(self.db)

    @staticmethod
    def denied(*args, **kwargs):
        raise AssertionError("outbound network prohibited")

    def stage(self, approval=None, later="04:45:00"):
        return M.stage_watch_list(self.ledger, approval or self.approval, self.ev, ts(later),
                                  POLICY,home_support_verified=True)

    def send(self, when="07:00:00", sender=lambda b: {}, target=str(CHAT), allowed=True):
        return V.dispatch_approved_watch_to_vip(
            self.db, now=ts(when), sender=sender, target=target, free_target=str(OTHER),
            delivery_allowed=allowed,
        )["status"]

    def test_exact_boundary_three_pending_independent_volume_limit(self):
        self.assertEqual(self.stage()["status"],"staged")
        plans=M.home_watch_projection(self.ledger,ts("04:45:00"),has_site_pro=True)
        self.assertEqual([p["entry_ceiling"] for p in plans],[16.17,56.27,25.23])
        self.assertEqual(len(M.home_watch_projection(self.ledger,ts("14:40:00"),has_site_pro=True)),3)
        self.assertEqual(M.home_watch_projection(self.ledger,ts("19:59:59"),has_site_pro=False),[])
        self.assertEqual(M.home_watch_projection(self.ledger,ts("20:00:00"),has_site_pro=True),[])
        self.assertEqual(M.home_watch_projection(self.ledger,ts("04:39:59"),has_site_pro=True),[])
        self.assertEqual(self.stage(later="06:01:00")["status"],"already_staged")
        self.assertFalse(self.db.tables["scan_results"])

    def test_exact_boundary_over_by_one_tick_rejected(self):
        approval=M.ApprovedWatchList(ID,NEXT,ts("04:40:00"),(idea("QAONE","16.03","16.18","18.24","14.79"),))
        self.assertEqual(self.stage(approval)["status"],"rejected")
        self.assertFalse(self.db.tables.get("short_swing_checkpoints"))

    def test_dispatch_blocks_early_expired_disabled_and_free_alias(self):
        self.stage()
        hits=[]
        for when,target,allowed,reason in [
            ("06:59:59",str(CHAT),True,"outside_approved_slot"),
            ("07:03:00",str(CHAT),True,"outside_approved_slot"),
            ("07:00:00",str(CHAT),False,"delivery_disabled"),
            ("07:00:00",str(OTHER)+"_12",True,"vip_target_unavailable"),
            ("07:00:00","@public",True,"vip_target_unavailable"),
        ]:
            with self.subTest(when=when,target=target,allowed=allowed):
                self.assertEqual(self.send(when,hits.append,target,allowed),reason)
        self.assertEqual(hits,[])

    def test_exact_receipt_one_digest_and_no_repeat(self):
        self.stage()
        hits=[]
        def sender(body):
            hits.append(body)
            return {"ok":True,"result":{"message_id":123,"chat":{"id":CHAT},"message_thread_id":9}}
        target=str(CHAT)+"_9"
        self.assertEqual(self.send(sender=sender,target=target),"sent")
        self.assertEqual(self.send("07:01:00",sender=sender,target=target),"already_sent")
        self.assertEqual(len(hits),1)
        payload=hits[0]
        self.assertEqual((payload["chat_id"],payload["message_thread_id"]),(CHAT,9))
        self.assertIn("متابعة مشروطة",payload["text"])
        self.assertIn("16.03 إلى 16.17",payload["text"])
        self.assertIn("&amp;",payload["text"])
        self.assertIn("لم تُسجّل صفقة",payload["text"])
        receipt=next(r["payload"] for r in self.db.tables["short_swing_checkpoints"]
                     if r["checkpoint_key"].startswith(V.VIP_SEND_KEY))["receipt"]
        self.assertEqual(receipt,{"message_id":123,"chat_id":CHAT,"message_thread_id":9})

    def test_ambiguous_wrong_chat_bool_receipt_and_timeout_never_retries(self):
        for failure in ("chat","bool","topic","timeout"):
            with self.subTest(failure=failure):
                self.db=DB()
                self.ledger=M.CheckpointLedger(self.db)
                self.stage()
                hits=[]
                def sender(body):
                    hits.append(body)
                    if failure=="timeout":
                        raise TimeoutError
                    return {"ok":True,"result":{"message_id":True if failure=="bool" else 12,
                        "chat":{"id":OTHER if failure=="chat" else CHAT},
                        "message_thread_id":7 if failure=="topic" else 9}}
                target=str(CHAT)+"_9"
                self.assertEqual(self.send(sender=sender,target=target),"delivery_unconfirmed_no_retry")
                self.assertEqual(self.send("07:02:59",sender=sender,target=target),"attempt_needs_reconciliation")
                self.assertEqual(len(hits),1)

    def test_scheduler_reaches_exact_morning_helper_only_once(self):
        f=funcs(CANDIDATE/"daily_job_scheduler.py",{"_run_pending_medium_watch_notifications_if_due"},{}).get(
            "_run_pending_medium_watch_notifications_if_due")
        stock=SimpleNamespace(_init_supabase=lambda:None,supabase=self.db)
        hits=[]
        with patch.object(API,"stock_ai",stock,create=True), patch.object(V,"dispatch_approved_watch_notifications",
                lambda client,now: hits.append((client, now)) or {"status":"dispatch_checked","vip":{"status":"sent"}}):
            slot=f(ts("06:59:30"),True,None)
            self.assertIsNone(slot)
            self.assertIsNone(f(ts("07:00:30"),False,None))
            slot=f(ts("07:00:30"),True,None)
            self.assertEqual(slot,NEXT)
            self.assertEqual(f(ts("07:01:30"),True,slot),NEXT)
            self.assertEqual(hits,[(self.db,ts("07:00:30"))])

    def test_android_never_pushes_early_and_records_each_verified_receipt_once(self):
        self.assertEqual(self.stage()["status"],"staged")
        plans=M.home_watch_projection(self.ledger,ts("04:45:00"),has_site_pro=True)
        events=[]
        def sender(db,plan_id,now):
            self.assertIs(db,self.db)
            events.append((plan_id,now))
            return {"status":"completed","accepted":1,"failed":0,"unconfirmed":0,"devices":1}
        first=plans[0]["id"]
        self.assertIsNone(M.read_approved_manual_plan(self.ledger,first,ts("04:45:00"),has_site_pro=True,
                          require_morning_dispatch=True))
        self.assertEqual(V.dispatch_approved_watch_to_android(self.db,first,now=ts("06:59:59"),sender=sender)["status"],
                         "outside_approved_slot")
        for plan in plans:
            plan_id=plan["id"]
            self.assertIsNotNone(M.read_approved_manual_plan(self.ledger,plan_id,ts("07:00:00"),has_site_pro=True,
                                  require_morning_dispatch=True))
            result=V.dispatch_approved_watch_to_android(self.db,plan_id,now=ts("07:00:01"),sender=sender)
            self.assertEqual((result["status"],result["accepted"]),("completed",1))
            self.assertEqual(V.dispatch_approved_watch_to_android(self.db,plan_id,now=ts("07:00:02"),sender=sender)["status"],
                             "previous_attempt_recorded")
        self.assertEqual([e[0] for e in events],[p["id"] for p in plans])
        self.assertEqual(V.dispatch_approved_watch_to_android(self.db,str(ID),now=ts("07:00:10"),sender=sender)["status"],
                         "no_approved_slot_plan")

    def test_android_unconfirmed_result_not_retried(self):
        self.stage()
        plans,_=M.morning_watch_projection(self.ledger,ts("07:00:00"))
        events=[]
        def sender(db,plan_id,now):
            events.append(plan_id)
            raise TimeoutError
        first=plans[0]["id"]
        self.assertEqual(V.dispatch_approved_watch_to_android(self.db,first,now=ts("07:00:01"),sender=sender)["status"],
                         "delivery_unconfirmed_no_retry")
        self.assertEqual(V.dispatch_approved_watch_to_android(self.db,first,now=ts("07:00:02"),sender=sender)["status"],
                         "attempt_needs_reconciliation")
        self.assertEqual(events,[first])

    def test_scheduled_exact_three_android_and_one_vip_calls(self):
        self.stage()
        messages=[]
        def vip(db,now):
            messages.append(("vip",now))
            return {"status":"sent"}
        def android(db,plan_id,now):
            messages.append((plan_id,now))
            return {"status":"completed","accepted":1}
        clock=ts("07:00:02")
        self.assertEqual(V.dispatch_approved_watch_notifications(self.db,now=ts("06:58:00"),
            android_sender=android,vip_sender=vip)["status"],"outside_approved_slot")
        self.assertFalse(messages)
        result=V.dispatch_approved_watch_notifications(self.db,now=clock,
            android_sender=android,vip_sender=vip)
        self.assertEqual(result["status"],"dispatch_checked")
        self.assertEqual(len(result["android"]),3)
        self.assertEqual(set(messages),{("vip",clock),*((pid,clock) for pid in result["android"])})
        self.assertTrue(all(r["accepted"]==1 for r in result["android"].values()))

    def test_mock_telegram_mode_never_claims_real_delivery(self):
        self.stage()
        with patch.dict(os.environ,{"TELEGRAM_TEST_MODE":"true"}):
            self.assertEqual(V.dispatch_approved_watch_to_vip(self.db,now=ts("07:00:00"),
                delivery_allowed=True)["status"],"test_mock_blocked")
        self.assertEqual(len(self.db.tables["short_swing_checkpoints"]),1)

    def test_asgi_route_requires_admin_and_passes_only_strict_body(self):
        app=FastAPI()
        router=APIRouter(prefix="/admin")
        A.bind_manual_medium_admin(router)
        app.include_router(router)
        client=TestClient(app)
        path="/admin/daily-jobs/manual-medium-watch"
        payload={"confirm_scope":"publish_pending_egx_followups","decision_id":str(ID),
                 "session":NEXT,"approved_at":ts("04:40:00").isoformat(),
                 "vip_dispatch_at":ts("07:00:00").isoformat(),"items":[{
                    "symbol":"QAONE","entry_trigger":"16.03","entry_ceiling":"16.17",
                    "target":"18.24","stop":"14.79","reason_ar":"اختبار اصطناعي فقط",
                    "conditions_ar":["تحقق من تحسن السيولة"]}]}
        stock=SimpleNamespace(_init_supabase=lambda:None,supabase=self.db)
        reqs=[]
        with patch.dict(os.environ,{"ADMIN_SECRET_KEY":"test-local-no-real-key"}), patch.object(API,"stock_ai",stock,create=True), patch.object(
                A,"admin_stage_reviewed_watch",lambda cl,r,now: reqs.append(r) or {"status":"staged"}):
            self.assertEqual(client.post(path,json=payload).status_code,403)
            self.assertEqual(client.post(path,json=payload,headers={"x-admin-key":"bad"}).status_code,403)
            headers={"x-admin-key":"test-local-no-real-key"}
            self.assertEqual(client.post(path,json={**payload,"score":90},headers=headers).status_code,422)
            self.assertEqual(client.post(path,json={**payload,"approved_at":NEXT+"T04:40:00"},headers=headers).status_code,422)
            response=client.post(path,json=payload,headers=headers)
            self.assertEqual((response.status_code,response.headers["cache-control"]),(200,"private, no-store"))
            self.assertEqual(len(reqs),1)
            self.assertEqual((reqs[0].items[0].entry_ceiling,reqs[0].vip_dispatch_at),("16.17",ts("07:00:00")))


if __name__ == "__main__":
    unittest.main()
