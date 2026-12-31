"""Real disclosure producer, job wrapper, and scheduler stage in a bounded offline replay.

The full market daily job is intentionally not executed; the exact AST disclosure stage
is extracted so its actual asyncio.to_thread + reporting/error handling run verbatim.
MASR quantities and dates are transcribed source fixtures, not live downloads.
"""
import ast
import asyncio
import json
import os
import sqlite3
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from jobs import daily_disclosures_sync as job
from scripts.disclosures import egx_official_feed as feed
from scripts.disclosures import grounded_sources as s
import test_disclosure_dec29_incident as incident

ROOT = Path(__file__).resolve().parents[1]
NOW = incident.NOW
DAY = NOW.astimezone(feed.CAIRO).date().isoformat()
REAL_POST = s._post_deepseek

class ContractQuery(incident.Query):
    def __init__(self, db, name):
        super().__init__(db,name)
        self.memberships={}
    def in_(self,k,v):
        self.memberships[k]=v
        return self
    def execute(self):
        if self.name == "egx_disclosures":
            rows=list(self.db.rows.values())
            for k,v in self.filters.items():
                rows=[x for x in rows if x.get(k)==v]
            for k,v in self.memberships.items():
                rows=[x for x in rows if x.get(k) in v]
            return SimpleNamespace(data=rows)
        return super().execute()

class ContractDB(incident.Db):
    def __init__(self):
        super().__init__()
        self.rows={}
        self.revision_return=7
        self.persist_revision=True
    def table(self,n): return ContractQuery(self,n)
    def rpc(self,name,payload):
        assert name=="apply_egx_disclosure_revision"
        assert payload["p_expected"] is None
        assert payload["p_source"]["source_hash"]==payload["p_changes"]["metadata"]["grounded_disclosure"]["source_hash"]
        self.ops.append(payload)
        if self.fail_publish: raise RuntimeError("simulated RPC outage")
        if self.persist_revision:
            self.rows[payload["p_disclosure_id"]]={"id":payload["p_disclosure_id"],**payload["p_changes"]}
        return SimpleNamespace(execute=lambda: SimpleNamespace(data=self.revision_return))

def actual_stage():
    tree=ast.parse((ROOT/"api/daily_bot_run.py").read_text(encoding="utf-8-sig"))
    matches=[n for n in ast.walk(tree) if isinstance(n,ast.If) and
             ast.unparse(n.test)=="_stage_needed('egx_disclosures')"]
    assert len(matches)==1
    wrapper=ast.AsyncFunctionDef(name="run",args=ast.arguments(posonlyargs=[],args=[],kwonlyargs=[],kw_defaults=[],defaults=[]),
                              body=matches,decorator_list=[])
    module=ast.fix_missing_locations(ast.Module(body=[wrapper],type_ignores=[]))
    reports=[]
    namespace={"asyncio":asyncio,"_stage_needed":lambda *a:True,"_start_step":lambda *a:None,
               "_record_step":lambda *a,**kw:reports.append((a,kw))}
    exec(compile(module,"<exact daily_bot_run.py disclosure stage>","exec"),namespace)
    asyncio.run(namespace["run"]())
    assert len(reports)==1
    return reports[0]

class SchedulerFaults(incident.Incident):
    def setUp(self):
        super().setUp()
        self.db=ContractDB()
        self.clock=NOW
        self.ids=list(incident.FILINGS)
        self.status=200
        self.no_attachment=False
        self.heading="MASR.CA treasury shares"
        self.feed_calls=[]
        self.route_fault=None
        self.enterContext(patch.object(job,"SUPABASE_URL","https://synthetic.invalid"))
        self.enterContext(patch.object(job,"SUPABASE_KEY","synthetic"))
        self.enterContext(patch.dict(os.environ,{"EGX_GROUNDED_DISCLOSURES_MODE":"live"}))
        self.enterContext(patch.object(job,"create_client",side_effect=self.client))
        # Clock matches the historical publication date and scheduler's freshness check.
        owner=self
        class Fixed(datetime):
            @classmethod
            def now(cls,tz=None):
                return owner.clock.astimezone(tz) if tz else owner.clock.replace(tzinfo=None)
        for module in (job,s,feed): self.enterContext(patch.object(module,"datetime",Fixed))
        real_client=httpx.Client
        self.enterContext(patch.object(feed.httpx,"Client",side_effect=lambda **kw:real_client(transport=httpx.MockTransport(self.feed_http),**kw)))
    def client(self,url,key,options):
        self.assertEqual((url,key),("https://synthetic.invalid","synthetic"))
        self.assertEqual(options.postgrest_client_timeout,25)
        self.assertFalse(options.auto_refresh_token or options.persist_session)
        return self.db
    def feed_http(self,request):
        self.assertEqual(str(request.url),feed.EGX_NEWS_SEARCH)
        payload=json.loads(request.content)
        self.feed_calls.append(payload)
        if self.status!=200: return httpx.Response(self.status)
        rows=[]
        for code in self.ids:
            date,_,_,_, bulletin=incident.FILINGS[code]
            rows.append({"code":code,"isin":"EGS65571C019","dateStamp":date+"T16:04:00","headingArabic":self.heading,
                         "attachments":[] if self.no_attachment else [{"webFlag":"Y","fileName":bulletin+"_1.pdf"}]})
        return httpx.Response(200,json={"success":True,"totalCount":len(rows),"totalPages":1 if rows else 0,
                                       "pageSize":50,"pageNumber":1,"data":rows})
    def http(self,request):
        if request.url.host=="api.deepseek.com":
            self.http_calls.append(str(request.url))
            if self.route_fault=="provider429": return httpx.Response(429)
            if self.route_fault=="provider_timeout": raise httpx.ReadTimeout("fixture timeout",request=request)
            raise AssertionError("unexpected model HTTP")
        if self.route_fault=="429" and str(request.url)==incident.EN:
            self.http_calls.append(str(request.url)); return httpx.Response(429)
        if self.route_fault=="timeout" and request.url.host in {"beta.egx.com.eg","www.egx.com.eg","foudalens.com"}:
            self.http_calls.append(str(request.url)); raise httpx.ReadTimeout("fixture timeout",request=request)
        return super().http(request)
    def wrapper(self,dbfile="job.sqlite"):
        with patch.dict(os.environ,{"EGX_GROUNDED_DISCLOSURE_STATE_DB":str(self.folder/dbfile)}):
            args,kwargs=actual_stage()
        self.assertEqual(args[0],"egx_disclosures")
        return args[1],args[3],kwargs.get("failure_details",{}),args[2]
    def test_scheduler_real_manifest_all_three_and_repeat(self):
        ok,count,evidence,_=self.wrapper()
        self.assertTrue(ok); self.assertEqual(count,3)
        self.assertEqual(evidence["usage"]["calls"],9)
        self.assertEqual(len(self.db.rows),3)
        self.assertEqual(evidence["processed_published_today_count"],1)
        again=self.wrapper()
        self.assertTrue(again[0]); self.assertEqual(again[1],0)
        self.assertEqual(len(self.model_calls),9)
    def test_restart_verified_automatic_rows_must_not_pay_again(self):
        self.assertTrue(self.wrapper()[0])
        self.clock+=timedelta(days=1)
        self.model_calls.clear()
        result=self.wrapper("restarted.sqlite")
        self.assertTrue(result[0]); self.assertEqual(result[1],0)
        self.assertEqual(result[2].get("already_published"),3)
        self.assertEqual(result[2]["usage"]["calls"],0)
        self.assertEqual(self.model_calls,[])
        self.assertEqual(self.db.claim_writes,1)
    def test_rpc_unknown_response_without_confirmed_row_not_success(self):
        self.ids=[300013]
        self.db.revision_return=None
        self.db.persist_revision=False
        result=self.wrapper()
        self.assertFalse(result[0]); self.assertEqual(result[1],0)
        self.assertEqual(result[2]["queue_states"],{"publish_retry":1})
        self.assertEqual(result[2]["publish_failed"],1)
    def test_unknown_rpc_response_confirmed_later_is_idempotent(self):
        self.ids=[300013]
        self.db.revision_return=None
        self.db.persist_revision=True
        first=self.wrapper()
        self.assertFalse(first[0]); self.assertEqual(first[2]["queue_states"],{"publish_retry":1})
        self.clock+=timedelta(days=1)
        self.db.revision_return=7
        final=self.wrapper()
        self.assertTrue(final[0]); self.assertEqual(final[1],0)
        self.assertEqual(final[2]["already_published"],1)
        self.assertEqual(len(self.model_calls),3); self.assertEqual(len(self.db.ops),1)
    def test_official_feed_429_is_failed_without_provider(self):
        self.status=429
        result=self.wrapper()
        self.assertFalse(result[0]); self.assertEqual(result[2]["sync_status"],"live_official_feed_unavailable")
        self.assertEqual(self.model_calls,[])
    def test_missing_pdf_from_index_is_failed(self):
        self.ids=[300013]; self.source_off=True
        result=self.wrapper()
        self.assertFalse(result[0]); self.assertEqual(result[2]["source_unavailable"],1)
        self.assertEqual(result[2]["usage"]["calls"],0)
        self.assertTrue(all(k.startswith("egx_disclosures_source_pass_v2_") for k in self.db.checkpoints))
    def test_timeout_and_429_attachment_fail_closed(self):
        for mode in ("429","timeout"):
            self.ids=[300013]; self.route_fault=mode
            result=self.wrapper(mode+".sqlite")
            self.assertFalse(result[0]); self.assertEqual(result[2]["usage"]["calls"],0)
            self.assertEqual(result[2]["source_unavailable"],1)
            self.clock += timedelta(hours=2)
    def test_remote_day_budget_after_restart(self):
        self.ids=[300013]; self.assertTrue(self.wrapper()[0])
        self.clock += timedelta(hours=2)
        self.ids=[299960]
        r=self.wrapper("restart.sqlite")
        self.assertTrue(r[0]); self.assertEqual(r[1],1)
        self.assertEqual(r[2]["usage"]["calls"],3); self.assertEqual(len(self.model_calls),6)
        self.assertEqual(r[2]["daily_usage"]["calls"],6)
        self.assertEqual(self.db.claim_writes,1)
    def test_reserved_lock_cannot_reopen_or_pay_after_crash(self):
        self.ids=[300013]
        with patch.object(s,"preview_manifest",side_effect=RuntimeError("fixture crash")):
            failed=self.wrapper()
        self.assertFalse(failed[0]); self.assertIn("fixture crash",failed[3])
        second=self.wrapper()
        self.assertFalse(second[0]); self.assertEqual(second[2]["queue_states"],{"reserved":1})
        self.assertEqual(second[2]["sync_status"],"live_no_new_documents")
        self.assertEqual(self.model_calls,[])
    def test_no_attachment_explicitly_unverified(self):
        self.ids=[300013]; self.no_attachment=True
        r=self.wrapper()
        self.assertFalse(r[0]); self.assertEqual(r[2]["queue_states"],{"no_attachment":1})
        self.assertEqual(r[2]["discovered_without_attachment"],1)
        self.assertTrue(r[2]["queue_incomplete"])
        self.assertEqual(self.model_calls,[])
    def test_publish_outage_and_retry_through_scheduler(self):
        self.ids=[300013]; self.db.fail_publish=True
        r=self.wrapper()
        self.assertFalse(r[0]); self.assertEqual(r[2]["queue_states"],{"publish_retry":1})
        self.clock+=timedelta(days=1); self.db.fail_publish=False
        r=self.wrapper()
        self.assertTrue(r[0]); self.assertEqual(r[1],1)
        self.assertEqual(r[2]["usage"]["calls"],0)
        self.assertEqual(self.db.ops[0]["p_operation_id"],self.db.ops[1]["p_operation_id"])

    def test_changed_source_after_restart_never_skips_existing_conflict(self):
        self.ids=[300013]; self.assertTrue(self.wrapper()[0])
        self.clock+=timedelta(days=1)
        self.current_qty[300013]=505_000
        result=self.wrapper("changed.sqlite")
        self.assertFalse(result[0]); self.assertEqual(result[1],0)
        self.assertEqual(result[2]["usage"]["calls"],3)
        self.assertEqual(result[2]["queue_states"],{"needs_review":1})
        self.assertEqual(len(self.db.ops),1)
        self.assertEqual(next(iter(self.db.rows.values()))["shares_count"],500_000)
    def test_authoritative_changed_manifest_reopens_published_local_queue(self):
        self.ids=[300013]
        self.assertTrue(self.wrapper()[0])
        self.clock+=timedelta(hours=2)
        self.heading="MASR.CA treasury shares revised"
        self.current_qty[300013]=505_000
        result=self.wrapper()
        self.assertFalse(result[0]); self.assertEqual(result[1],0)
        self.assertEqual(result[2]["usage"]["calls"],3)
        self.assertEqual(result[2]["queue_states"],{"needs_review":1})
        self.assertEqual(len(self.db.ops),1)
        self.assertEqual(next(iter(self.db.rows.values()))["shares_count"],500_000)

    def test_missing_attachment_resolves_when_feed_adds_pdf(self):
        self.ids=[300013]; self.no_attachment=True
        first=self.wrapper()
        self.assertEqual(first[2].get("queue_states"),{"no_attachment":1})
        self.no_attachment=False
        second=self.wrapper()
        self.assertTrue(second[0]); self.assertEqual(second[1],1)
    def test_historical_missing_attachment_not_permanent_failure(self):
        self.ids=[300013]; self.no_attachment=True
        self.wrapper()
        self.clock+=timedelta(days=8)
        self.ids=[]
        result=self.wrapper()
        self.assertTrue(result[0]); self.assertEqual(result[1],0)
        self.assertEqual(result[2]["queue_states"],{"no_attachment":1})
    def test_provider_429_retry_only_next_day_unknown_timeout_held(self):
        self.ids=[300013]
        self.route_fault="provider429"
        with patch.object(s,"_post_deepseek",REAL_POST):
            first=self.wrapper("rate.sqlite")
        self.assertFalse(first[0]); self.assertEqual(first[2]["usage"]["calls"],1)
        self.assertEqual(first[2]["usage"]["unmetered_calls"],1)
        self.assertEqual(first[2]["outcome_reasons"],{"source_retry_waiting_day":1})
        self.clock+=timedelta(hours=2)
        second=self.wrapper("same-day.sqlite")
        self.assertFalse(second[0]); self.assertEqual(second[2]["usage"]["calls"],0)
        self.assertEqual(second[2]["outcome_reasons"],{"source_retry_waiting_day":1})
        self.clock+=timedelta(days=1)
        self.route_fault=None
        next_day=self.wrapper("new-day.sqlite")
        self.assertTrue(next_day[0]); self.assertEqual(next_day[2]["usage"]["calls"],3)
        self.clock+=timedelta(hours=2)
        self.ids=[299960]; self.route_fault="provider_timeout"
        with patch.object(s,"_post_deepseek",REAL_POST):
            unknown=self.wrapper("timeout.sqlite")
        self.assertFalse(unknown[0]); self.assertEqual(unknown[2]["usage"]["unmetered_calls"],1)
        self.assertEqual(unknown[2]["diagnostic_codes"],{"provider_response_unknown":1})
        self.clock+=timedelta(days=1)
        self.route_fault=None
        held=self.wrapper("timeout-restart.sqlite")
        self.assertFalse(held[0]); self.assertEqual(held[2]["usage"]["calls"],0)
        self.assertEqual(held[2]["diagnostic_codes"],{"provider_response_unknown":1})

    def test_unavailable_existing_disclosures_defer_without_payment(self):
        real = ContractQuery.execute
        def unavailable(query):
            if query.name == "egx_disclosures":
                raise RuntimeError("fixture lookup failure")
            return real(query)
        with patch.object(ContractQuery, "execute", unavailable):
            ok, count, evidence, _ = self.wrapper()
        self.assertFalse(ok)
        self.assertEqual((count, self.model_calls, evidence["queue_states"]), (0, [], {"queued": 3}))
        self.assertEqual(evidence["diagnostic_codes"], {"existing_disclosures_unavailable": 3})
        self.clock += timedelta(hours=2)
        self.assertEqual(self.wrapper()[1], 3)

    def test_restart_prioritizes_unseen_work_over_twenty_known_rows(self):
        rows = [dict(incident.entry(300013), announcement_id=f"egx:{n}") for n in range(310000,310040)]
        def process(batch, retries):
            seen.extend(row["announcement_id"] for row in batch)
            return [{"status":"verified","_ledger_state":"published"} for _ in batch], {"calls":0}
        seen = []
        for i in range(2):
            prior = set(seen)
            r = feed.run_discovery_shadow(self.folder/f"reset-{i}.sqlite", process, read_feed=lambda:rows,
                utc_now=NOW+timedelta(hours=2*i), prioritize_recent=True, reuse_publish_retry=True,
                live_multi_pass=True, claim_live_phase=lambda:i+1, published_ids=lambda keys:prior)
            self.assertEqual(r["live_source_passes_today"],i+1)
        self.assertEqual(len(set(seen)),40)

    def test_concurrent_scheduler_stage_never_spends_twice(self):
        self.ids=[300013]
        entered=threading.Event(); release=threading.Event()
        async def hold(payload,key,remaining):
            entered.set()
            if not await asyncio.to_thread(release.wait,3):
                raise AssertionError("fixture synchronization deadline")
            return await self.provider(payload,key,remaining)
        with patch.object(s,"_post_deepseek",hold), patch.dict(os.environ,{
                "EGX_GROUNDED_DISCLOSURE_STATE_DB":str(self.folder/"race.sqlite")}):
            with ThreadPoolExecutor(max_workers=2) as executor:
                first=executor.submit(actual_stage)
                try:
                    self.assertTrue(entered.wait(3))
                    second=executor.submit(actual_stage).result(timeout=3)
                    self.assertFalse(second[0][1])
                    self.assertEqual(second[1]["failure_details"]["queue_states"],{"reserved":1})
                finally:
                    release.set()
                confirmed=first.result(timeout=4)
        self.assertTrue(confirmed[0][1]); self.assertEqual(confirmed[0][3],1)
        self.assertEqual(self.db.claim_writes,1); self.assertEqual(len(self.model_calls),3)

# This is an independent suite, not a duplicate invocation of inherited older tests.
for name in vars(incident.Incident):
    if name.startswith("test_"): setattr(SchedulerFaults,name,None)
