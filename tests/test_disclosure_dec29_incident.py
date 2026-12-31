"""Offline incident regressions; in-memory HTTP, project model and DB doubles."""
import asyncio
import io
import json
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from scripts.disclosures import grounded_sources as s
from scripts.disclosures.egx_official_feed import _parse_rows

NOW = datetime(2026, 12, 28, 15, tzinfo=timezone.utc)
MIRROR = "https://foudalens.com"
EN = MIRROR + "/en/disclosures/MASR.CA"
AR = MIRROR + "/ar/disclosures/MASR.CA"
DAY_KEY = "egx_disclosures_paid_day_2026-12-28"

# Quantities/dates transcribed as test data after independently reading the
# three public PDFs. The latter two official filenames below are synthetic
# entry-point fixture values, not claims about the real Bulletin filenames.
FILINGS = {
    300013: ("2026-12-28", "2026-12-28", 500_000, 14_150_000, "349228"),
    299960: ("2026-12-27", "2026-12-27", 450_000, 13_650_000, "499960"),
    299910: ("2026-12-27", "2026-12-24", 1_050_000, 13_200_000, "499910"),
}


def entry(code):
    date, _, _, _, bulletin = FILINGS[code]
    row = {"code": code, "isin": "EGS65571C019", "dateStamp": date + "T16:04:00",
           "headingArabic": "MASR.CA treasury shares", "attachments": [
               {"webFlag": "Y", "fileName": bulletin + "_1.pdf"},
           ]}
    return _parse_rows([row], now=NOW)[0]


def mirror_path(code):
    return f"/disclosures/MASR.CA/other/{FILINGS[code][0]}_{code}_1.pdf"


def source_text(code, qty_override=None):
    _, session, qty, cumulative, _ = FILINGS[code]
    if qty_override is not None:
        qty = qty_override
    return f"MASR.CA executed treasury share buy of {qty:,} on {session}. Total bought to date {cumulative:,} shares."


def pdf(text):
    output, writer = io.BytesIO(), PdfWriter()
    page = writer.add_blank_page(width=1000, height=200)
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({
        NameObject("/F1"): DictionaryObject({NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"), NameObject("/BaseFont"): NameObject("/Helvetica")}),
    })})
    layer = DecodedStreamObject()
    layer.set_data(f"BT /F1 10 Tf 25 150 Td ({text}) Tj ET".encode("ascii"))
    page[NameObject("/Contents")] = layer
    writer.write(output)
    return output.getvalue()


class Query:
    def __init__(self, db, name):
        self.db, self.name, self.filters, self.inserts = db, name, {}, None
        self.updates = None

    def eq(self, key, val):
        self.filters[key] = val
        return self

    def in_(self, *args):
        return self

    def select(self, *args):
        return self

    def lte(self, *args):
        return self

    def order(self, *args, **kwargs):
        return self

    def limit(self, *args):
        return self

    def insert(self, row):
        self.inserts = row
        return self

    def update(self, row):
        self.updates = row
        return self

    def execute(self):
        with self.db.lock:
            return self._execute_locked()

    def _execute_locked(self):
        if self.name == "egx_disclosures":
            return SimpleNamespace(data=[])
        if self.name != "short_swing_checkpoints":
            raise AssertionError(self.name)
        key = (self.inserts or self.updates or self.filters).get("checkpoint_key", "")
        if self.db.fail_checkpoint or (self.db.fail_checkpoint_prefix and key.startswith(self.db.fail_checkpoint_prefix)):
            raise RuntimeError("Fake DB outage")
        if self.inserts is not None:
            key = self.inserts["checkpoint_key"]
            if key in self.db.checkpoints:
                raise RuntimeError("Duplicate key on durable checkpoint")
            self.db.checkpoints[key] = self.inserts
            if key.startswith("egx_disclosures_paid_day_"):
                self.db.claim_writes += 1
            elif key.startswith("egx_disclosure_source_v2_"):
                self.db.source_claim_writes += 1
            if self.db.lost_claim_response and (not self.db.lost_claim_prefix or key.startswith(self.db.lost_claim_prefix)):
                raise RuntimeError("Fake response lost after insert")
            return SimpleNamespace(data=[self.inserts])
        row = self.db.checkpoints.get(self.filters["checkpoint_key"])
        if self.updates is not None:
            if not row:
                return SimpleNamespace(data=[])
            for key, val in self.filters.items():
                current = row.get("payload", {}).get("_version") if key == "payload->>_version" else row.get(key)
                if current != val:
                    return SimpleNamespace(data=[])
            self.db.checkpoints[self.filters["checkpoint_key"]] = self.updates
            return SimpleNamespace(data=[self.updates])
        return SimpleNamespace(data=[row] if row is not None else [])


class Db:
    def __init__(self):
        self.checkpoints, self.ops = {}, []
        self.claim_writes = 0
        self.source_claim_writes = 0
        self.lock = threading.RLock()
        self.fail_checkpoint = self.fail_publish = self.lost_claim_response = False
        self.fail_checkpoint_prefix = self.lost_claim_prefix = None

    def table(self, name):
        return Query(self, name)

    def rpc(self, name, payload):
        assert name == "apply_egx_disclosure_revision"
        self.ops.append(payload)
        if self.fail_publish:
            raise RuntimeError("Fake revision outage")
        return SimpleNamespace(execute=lambda: SimpleNamespace(data=7))


class Incident(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory(prefix="disclosure-fixtures-"))
        self.folder = Path(folder)
        self.db = Db()
        self.http_calls = []
        self.model_calls = []
        self.mirror_block = self.pdf_broken = self.source_off = False
        self.current_qty = {}
        real_client = httpx.AsyncClient
        transport = httpx.MockTransport(self.http)
        self.enterContext(patch.object(s.httpx, "AsyncClient",
                                      side_effect=lambda **kw: real_client(transport=transport, **kw)))
        self.enterContext(patch.object(s, "_post_deepseek", self.provider))
        self.enterContext(patch.dict("os.environ", {"EGX_DISCLOSURES_DEEPSEEK_KEY": "synthetic", "EGX_GROUNDED_DISCLOSURE_PREVIEW": ""}))

    def http(self, request):
        url = str(request.url)
        self.http_calls.append(url)
        if request.url.host in {"beta.egx.com.eg", "www.egx.com.eg"}:
            return httpx.Response(503)
        if url == EN:
            if self.mirror_block:
                return httpx.Response(403)
            return httpx.Response(200, text='<a href="/disclosures/MASR.CA/other/2026-12-23_299821_1.pdf">Stale</a>',
                                  headers={"content-type": "text/html"})
        if url == AR:
            html = "".join(f'<a href="{mirror_path(code)}">PDF</a>' for code in FILINGS)
            return httpx.Response(200, text=html if not self.source_off else "", headers={"content-type": "text/html"})
        for code in FILINGS:
            if url == MIRROR + mirror_path(code):
                content = b"not a PDF" if self.pdf_broken else pdf(source_text(code, self.current_qty.get(code)))
                return httpx.Response(200, content=content, headers={"content-type": "application/pdf"})
        if url.startswith(MIRROR + "/ar/news/"):
            return httpx.Response(200, text="<p>No exact PDF</p>", headers={"content-type": "text/html"})
        raise AssertionError("Unexpected outbound request: " + url)

    async def provider(self, payload, key, remaining):
        self.assertEqual(key, "synthetic")
        self.assertIn(DAY_KEY, self.db.checkpoints)
        self.model_calls.append(payload)
        usage = {"prompt_tokens": 100, "completion_tokens": 10}
        if payload.get("tools"):
            entry_meta = json.loads(payload["messages"][1]["content"])
            # No page text has been fetched by the model on the first turn.
            if len(payload["messages"]) == 2:
                fn, args = "read_page", {"page": 1}
            else:
                text = json.loads(payload["messages"][-1]["content"])["text"]
                for code in FILINGS:
                    if source_text(code, self.current_qty.get(code)) in text:
                        break
                else:
                    self.fail("Fake reader got the wrong document")
                _, transaction, qty, _, _ = FILINGS[code]
                self.assertEqual(entry_meta["published_date"], FILINGS[code][0])
                qty = self.current_qty.get(code, qty)
                fn, args = "propose_record", {"op": "new", "summary_ar": f"تم شراء {qty} سهم خزينة.",
                        "facts": {name: {"value": val, "page": 1, "quote": quote} for name, (val, quote) in {
                            "symbol": ("MASR", "MASR.CA"),
                            "event_type": ("insider_trading", "executed treasury share buy"),
                            "direction": ("buy", "treasury share buy"),
                            "quantity": (qty, f"buy of {qty:,}"),
                            "unit": ("shares", "treasury share buy"),
                            "transaction_status": ("executed", "executed treasury share buy"),
                            "transaction_date": (transaction, "on " + transaction),
                        }.items()}}
            message = {"content": None, "tool_calls": [{"id": "fixture", "type": "function",
                       "function": {"name": fn, "arguments": json.dumps(args)}}]}
        else:
            message = {"content": json.dumps({"approved": True, "invalid_fields": [], "summary_supported": True})}
        return {"choices": [{"message": message, "finish_reason": "stop"}], "usage": usage}

    def run_job(self, *codes, dbfile="state.sqlite", when=NOW):
        return s.run_grounded_live(self.db, ledger_path=self.folder / dbfile,
                                   read_feed=lambda: [entry(i) for i in codes], utc_now=when)

    def test_all_three_exact_masr_fixtures_save_transaction_not_cumulative(self):
        r = self.run_job(*FILINGS)
        self.assertEqual((r["published"], r["usage"]["calls"], self.db.claim_writes), (3, 9, 1))
        self.assertEqual(r["processed_published_today_count"], 1)
        self.assertEqual(r["processed_published_latest_date"], "2026-12-28")
        self.assertEqual(self.http_calls[2:4], [EN, AR])
        saved = {int(x["p_changes"]["metadata"]["grounded_disclosure"]["announcement_id"].split(":")[1]): x
                 for x in self.db.ops}
        for code, (published, txn, qty, total, _) in FILINGS.items():
            changes = saved[code]["p_changes"]
            source = saved[code]["p_source"]
            self.assertEqual(changes["shares_count"], qty)
            self.assertNotEqual(changes["shares_count"], total)
            self.assertEqual(changes["disclosure_date"], published)
            self.assertEqual(changes["metadata"]["grounded_disclosure"]["transaction_date"], txn)
            self.assertEqual(changes["source_url"], entry(code)["source_url"])
            self.assertEqual(source["mirror_url"], MIRROR + mirror_path(code))
            self.assertEqual(source["pages"][0]["method"], "text")

    def test_mirror_403_stops_without_further_mirror_gets_or_model_or_claim(self):
        self.mirror_block = True
        r = self.run_job(300013)
        self.assertEqual(r["source_failures"], {"mirror_access_blocked": 1})
        self.assertEqual(r["usage"]["calls"], 0)
        self.assertEqual(self.http_calls[-1], EN)
        self.assertNotIn(AR, self.http_calls)
        self.assertEqual((self.db.ops, self.model_calls), ([], []))
        self.assertTrue(all(k.startswith("egx_disclosures_source_pass_v2_") for k in self.db.checkpoints))

    def test_invalid_pdf_never_claims_or_spends(self):
        self.pdf_broken = True
        r = self.run_job(300013)
        self.assertEqual(r["source_failures"], {"mirror_pdf_unavailable": 1})
        self.assertEqual(r["usage"]["calls"], 0)
        self.assertEqual((self.db.ops, self.model_calls), ([], []))
        self.assertTrue(all(k.startswith("egx_disclosures_source_pass_v2_") for k in self.db.checkpoints))

    def test_cairo_budget_survives_lost_sqlite_and_new_entry(self):
        first = self.run_job(300013)
        self.assertEqual((first["published"], first["usage"]["calls"]), (1, 3))
        r = self.run_job(299960, dbfile="after-restart.sqlite", when=NOW + timedelta(hours=2))
        self.assertEqual((r["published"], r["usage"]["calls"], len(self.model_calls)), (1, 3, 6))
        self.assertEqual(r["daily_usage"]["calls"], 6)
        self.assertEqual(r["daily_usage"]["reserved_tokens"], 660)
        self.assertEqual(self.db.claim_writes, 1)
        duplicate = self.run_job(299960, dbfile="again.sqlite", when=NOW + timedelta(hours=3))
        self.assertEqual((duplicate["published"], duplicate["usage"]["calls"]), (1, 0))
        self.assertEqual(len(self.model_calls), 6)
        tomorrow = self.run_job(299910, dbfile="tomorrow.sqlite", when=NOW + timedelta(days=1))
        self.assertEqual((tomorrow["published"], tomorrow["usage"]["calls"], self.db.claim_writes), (1, 3, 2))

    def test_legacy_daily_claim_does_not_guess_a_remaining_balance(self):
        self.db.checkpoints[DAY_KEY] = {"checkpoint_key": DAY_KEY,
            "payload": {"cairo_day": "2026-12-28", "state": "claimed"}, "computed_at": NOW.isoformat()}
        r = self.run_job(299960)
        self.assertEqual(r["claim_reason"], "paid_day_already_claimed")
        self.assertEqual(r["usage"]["calls"], 0)
        tomorrow = self.run_job(299960, when=NOW + timedelta(days=1))
        self.assertEqual((tomorrow["published"], tomorrow["usage"]["calls"]), (1, 3))

    def test_claim_outage_fails_closed_before_provider(self):
        self.db.fail_checkpoint_prefix = "egx_disclosures_paid_day_"
        r = self.run_job(300013)
        self.assertEqual(r["claim_reason"], "paid_day_claim_unavailable")
        self.assertEqual(r["usage"]["calls"], 0)
        self.assertFalse(self.model_calls or self.db.ops)

    def test_lost_insert_response_never_allows_either_worker_to_pay(self):
        self.db.lost_claim_response = True
        self.db.lost_claim_prefix = "egx_disclosure_source_v2_"
        r = self.run_job(300013)
        self.assertEqual(r["claim_reason"], "source_claim_not_confirmed")
        self.assertEqual(self.db.source_claim_writes, 1)
        self.assertEqual(r["usage"]["calls"], 0)
        self.db.lost_claim_response = False
        r2 = self.run_job(300013, dbfile="restart.sqlite", when=NOW + timedelta(hours=2))
        self.assertEqual(r2["outcome_reasons"], {"source_claim_uncertain": 1})
        self.assertFalse(self.model_calls or self.db.ops)

    def test_publish_retry_keeps_proposal_through_source_outage_then_reuses(self):
        self.db.fail_publish = True
        r = self.run_job(300013)
        self.assertEqual((r["publish_failed"], r["usage"]["calls"]), (1, 3))
        self.db.fail_publish = False
        self.source_off = True
        outage = self.run_job(300013, when=NOW + timedelta(days=1))
        self.assertEqual(outage["queue_states"], {"publish_retry": 1})
        self.assertEqual(outage["usage"]["calls"], 0)
        self.source_off = False
        r2 = self.run_job(300013, when=NOW + timedelta(days=2))
        self.assertEqual((r2["published"], r2["usage"]["calls"]), (1, 0))
        self.assertEqual(self.db.claim_writes, 1)
        self.assertEqual(len(self.model_calls), 3)
        self.assertEqual(self.db.ops[0]["p_operation_id"], self.db.ops[1]["p_operation_id"])

    def test_publish_retry_does_not_reuse_changed_evidence(self):
        self.db.fail_publish = True
        r = self.run_job(300013)
        self.assertEqual(r["publish_failed"], 1)
        self.db.fail_publish = False
        self.current_qty[300013] = 505_000
        r2 = self.run_job(300013, when=NOW + timedelta(days=1))
        self.assertEqual((r2["published"], r2["usage"]["calls"]), (1, 3))
        self.assertNotEqual(self.db.ops[0]["p_operation_id"], self.db.ops[1]["p_operation_id"])
        self.assertEqual(self.db.ops[1]["p_changes"]["shares_count"], 505_000)

    def test_same_day_delayed_mirror_retries_and_never_pays_twice(self):
        self.source_off=True
        first=self.run_job(300013)
        self.assertEqual(first["source_failures"], {"mirror_not_indexed":1})
        self.assertEqual(first["usage"]["calls"],0)
        self.source_off=False
        too_soon=self.run_job(300013,dbfile="restart.sqlite",when=NOW+timedelta(minutes=5))
        self.assertEqual(too_soon["claim_reason"],"source_pass_cooldown")
        ready=self.run_job(300013,when=NOW+timedelta(hours=2))
        self.assertEqual((ready["published"],ready["usage"]["calls"]),(1,3))
        replay=self.run_job(300013,dbfile="after.sqlite",when=NOW+timedelta(hours=4))
        self.assertEqual((replay["published"],replay["usage"]["calls"]),(1,0))
        bounded=self.run_job(299960,dbfile="fourth.sqlite",when=NOW+timedelta(hours=6))
        self.assertEqual(bounded["claim_reason"],"bounded_source_attempts_exhausted")
        self.assertEqual(len(self.model_calls),3)

    def test_mirror_provider_block_is_honored_for_entire_pass(self):
        self.mirror_block=True
        run=self.run_job(300013,299960,299910)
        self.assertEqual(run["source_failures"],{"mirror_access_blocked":3})
        self.assertEqual(self.http_calls.count(EN),1)
        self.assertNotIn(AR,self.http_calls)
        self.assertFalse(self.model_calls)

    def test_daily_call_cap_preserved_after_restart_and_config_raise(self):
        def run(code, file, at, maximum):
            return s.run_grounded_live(self.db,ledger_path=self.folder/file,
                read_feed=lambda:[entry(code)],utc_now=at,
                budget=s.DisclosureRunBudget(calls=maximum,tokens=360000))
        first=run(300013,"one.sqlite",NOW,3)
        self.assertEqual((first["published"],first["daily_usage"]["calls"]),(1,3))
        second=run(299960,"two.sqlite",NOW+timedelta(hours=2),80)
        self.assertEqual(second["claim_reason"],"paid_day_budget_exhausted")
        self.assertEqual(second["usage"]["calls"],0)
        self.assertEqual(second["daily_usage"]["max_calls"],3)
        tomorrow=run(299960,"two.sqlite",NOW+timedelta(days=1),80)
        self.assertEqual((tomorrow["published"],tomorrow["usage"]["calls"]),(1,3))

    def test_unmetered_reservation_and_concurrency_hold_daily_quota(self):
        from scripts.disclosures.egx_official_feed import CAIRO
        from concurrent.futures import ThreadPoolExecutor
        first=s.DisclosureRunBudget(calls=3,tokens=180)
        a=s.DisclosureDailyBudget(self.db,"2026-12-28",first,NOW,CAIRO)
        b=s.DisclosureDailyBudget(self.db,"2026-12-28",s.DisclosureRunBudget(calls=100,tokens=5000),NOW,CAIRO)
        token=a.reserve(100)
        with self.assertRaisesRegex(s.BudgetExhausted,"paid_day_budget_exhausted"):
            b.reserve(100)
        self.assertEqual(a.usage()["unmetered_calls"],1)
        a.reconcile(token,20,10,0,20)
        # An identical reconcile cannot credit the balance twice.
        a.reconcile(token,20,10,0,20)
        token2=b.reserve(100)
        self.assertEqual(b.usage()["reserved_tokens"],130)
        def attempt():
            q=s.DisclosureDailyBudget(self.db,"2026-12-28",s.DisclosureRunBudget(calls=3,tokens=180),NOW,CAIRO)
            try: return q.reserve(50)
            except s.BudgetExhausted: return None
        with ThreadPoolExecutor(max_workers=2) as workers:
            results=list(workers.map(lambda _:attempt(),range(2)))
        self.assertLessEqual(sum(x is not None for x in results),1)
        row=self.db.checkpoints[DAY_KEY]["payload"]
        self.assertLessEqual(row["reserved_tokens"],180)
        self.assertLessEqual(row["calls"],3)
        self.assertEqual(row["unmetered_calls"],len(row["outstanding"]))
        self.assertIn(token2,row["outstanding"])

    def test_do_not_spend_last_two_calls_on_incomplete_source(self):
        r=s.run_grounded_live(self.db,ledger_path=self.folder/"state.sqlite",
            read_feed=lambda:[entry(300013),entry(299960)],utc_now=NOW,budget=s.DisclosureRunBudget(calls=5))
        self.assertEqual((r["published"],r["usage"]["calls"],r["queue_states"]), (1,3,{"queued":1,"published":1}))
        retry=self.run_job(300013,299960,dbfile="fresh.sqlite",when=NOW+timedelta(hours=2))
        self.assertEqual((retry["usage"]["calls"],retry["live_source_passes_today"]),(0,2))
        later=self.run_job(300013,299960,when=NOW+timedelta(days=1))
        self.assertEqual((later["published"],later["usage"]["calls"]),(1,3))

    def test_admission_checks_token_headroom_before_provider(self):
        r=s.run_grounded_live(self.db,ledger_path=self.folder/"state.sqlite",
            read_feed=lambda:[entry(300013)],utc_now=NOW,budget=s.DisclosureRunBudget(tokens=15000))
        self.assertEqual((r["published"],r["usage"]["calls"],r["queue_states"]),(0,0,{"queued":1}))

    def test_interrupted_batch_reclaims_only_after_cooldown(self):
        with patch.object(s,"preview_manifest",side_effect=RuntimeError("before first read")):
            with self.assertRaises(RuntimeError):
                self.run_job(300013)
        self.assertEqual(self.run_job(300013,when=NOW+timedelta(minutes=29))["queue_states"],{"reserved":1})
        done=self.run_job(300013,when=NOW+timedelta(minutes=31))
        self.assertEqual((done["published"],done["usage"]["calls"]),(1,3))

    def test_partial_paid_analysis_is_not_repeated_on_later_day(self):
        # Simulate a real interruption AFTER admission, not an impossible
        # one-call configuration that should now defer before payment.
        budget=s.DisclosureRunBudget(calls=3)
        async def interrupted(*args):
            reply=await self.provider(*args)
            budget.deadline=budget.clock()
            return reply
        with patch.object(s,"_post_deepseek",interrupted):
            first=s.run_grounded_live(self.db,ledger_path=self.folder/"partial.sqlite",
                read_feed=lambda:[entry(300013)],utc_now=NOW,budget=budget)
        self.assertEqual(first["usage"]["calls"],1)
        self.assertEqual(first["outcome_reasons"],{"budget_deferred":1})
        self.assertEqual(first["diagnostic_codes"],{"partial_paid_review_required":1})
        tomorrow=self.run_job(300013,dbfile="new.sqlite",when=NOW+timedelta(days=1))
        self.assertEqual(tomorrow["usage"]["calls"],0)
        self.assertEqual(tomorrow["outcome_reasons"],{"budget_deferred":1})
        self.assertEqual(len(self.model_calls),1)

    def test_published_verified_candidate_survives_lost_local_ledger(self):
        self.db.fail_publish=True
        first=self.run_job(300013)
        self.assertEqual(first["publish_failed"],1)
        self.db.fail_publish=False
        replay=self.run_job(300013,dbfile="fresh-restart.sqlite",when=NOW+timedelta(hours=2))
        self.assertEqual((replay["published"],replay["usage"]["calls"]),(1,0))
        self.assertEqual(len(self.model_calls),3)
        self.assertEqual(self.db.ops[0]["p_operation_id"],self.db.ops[1]["p_operation_id"])

    def test_concurrent_independent_ledgers_cannot_claim_same_phase(self):
        from concurrent.futures import ThreadPoolExecutor
        entered, release = threading.Event(), threading.Event()
        original=self.provider
        async def hold(payload,key,remaining):
            entered.set()
            if not await asyncio.to_thread(release.wait,3):
                raise AssertionError("fixture synchronization deadline")
            return await original(payload,key,remaining)
        with patch.object(s,"_post_deepseek",hold), ThreadPoolExecutor(max_workers=2) as pool:
            first=pool.submit(self.run_job,300013,dbfile="worker-one.sqlite")
            try:
                self.assertTrue(entered.wait(3))
                other=pool.submit(self.run_job,300013,dbfile="worker-two.sqlite").result(timeout=3)
                self.assertEqual(other["claim_reason"],"source_pass_cooldown")
                self.assertEqual(other["usage"]["calls"],0)
            finally:
                release.set()
            confirmed=first.result(timeout=5)
        self.assertEqual((confirmed["published"],confirmed["usage"]["calls"]),(1,3))
        self.assertEqual(len(self.model_calls),3)

    def test_empty_feed_never_reads_checkpoint_or_provider(self):
        class NoDb:
            def table(self, *args):
                raise AssertionError("No DB traffic allowed on empty feed")
        db=NoDb()
        with patch.object(db,"table",side_effect=AssertionError("No DB traffic")) as table:
            r=s.run_grounded_live(db,ledger_path=self.folder/"empty.sqlite",read_feed=lambda:[],utc_now=NOW)
        self.assertEqual(r["status"],"live_no_new_documents")
        self.assertEqual(r["queue_states"],{})
        self.assertEqual(r["usage"]["calls"],0)
        table.assert_not_called()

    def test_legacy_shadow_claim_is_not_reopened_by_live_candidate(self):
        from scripts.disclosures.egx_official_feed import run_discovery_shadow
        rows=[{**entry(300013),"announcement_id":f"egx:{i}"} for i in range(25)]
        path=self.folder/"legacy.sqlite"
        first=run_discovery_shadow(path,lambda e:([{"status":"verified"} for _ in e],{"calls":1}),
                                   read_feed=lambda:rows,utc_now=NOW,prioritize_recent=True)
        self.assertEqual(first["reviewed"],20)
        old=run_discovery_shadow(path,lambda _:self.fail("Legacy shadow paid claim reopened"),
                                 read_feed=lambda:rows,utc_now=NOW,prioritize_recent=True)
        self.assertEqual(old["status"],"shadow_daily_run_already_claimed")
        migrated=s.run_grounded_live(self.db,ledger_path=path,read_feed=lambda:rows,utc_now=NOW)
        self.assertEqual(migrated["claim_reason"],"legacy_single_pass_claimed")
        self.assertEqual(migrated["queue_states"],{"verified":20,"queued":5})
        self.assertEqual(migrated["usage"]["calls"],0)
        self.assertFalse(self.db.checkpoints or self.model_calls)


class Resolver(unittest.TestCase):
    def test_exact_links_accept_normalized_anchors_only_and_reject_ambiguity(self):
        path = mirror_path(300013)
        matcher = lambda html: s._mirror_links(html, "MASR", "2026-12-28", "300013", "1")
        self.assertEqual(matcher(f"<a href='{MIRROR}{path}'>PDF</a>"), path)
        self.assertIsNone(matcher(f"<a href='https://example.com{path}'>PDF</a>"))
        self.assertIsNone(matcher(f"<a href='{path}?ref=foo'>PDF</a>"))
        self.assertIsNone(matcher(f"<a href='{path}#page=1'>PDF</a>"))
        self.assertIsNone(matcher(f"<a href='{path.replace('_1.pdf', '_2.pdf')}'>PDF</a>"))
        self.assertIsNone(matcher(f"<a href='{path.replace('12-28', '12-27')}'>PDF</a>"))
        self.assertIsNone(matcher(f"<script>const x = '<a href={json.dumps(path)}>PDF</a>'</script>"))
        self.assertIsNone(matcher(f"<a href='{path}'>x</a><a href='{path.replace('/other/', '/board_agm/')}'>y</a>"))
        self.assertFalse(s._mirror_eligible({**entry(300013), "attachments": ["same", "another"]}))

    def test_stalled_english_index_cannot_starve_arabic(self):
        hits = []
        async def handler(req):
            hits.append(str(req.url))
            if str(req.url) == EN:
                await asyncio.sleep(10)
            return httpx.Response(200, text=f'<a href="{mirror_path(300013)}">PDF</a>',
                                  headers={"content-type": "text/html"})
        real_client = httpx.AsyncClient
        with patch.object(s.httpx, "AsyncClient", side_effect=lambda **kw: real_client(
                transport=httpx.MockTransport(handler), **kw)):
            actual = s._find_mirror_pdf(entry(300013), timeout=0.3)
        self.assertEqual(actual, MIRROR + mirror_path(300013))
        self.assertEqual(hits, [EN, AR])


if __name__ == "__main__":
    unittest.main()
