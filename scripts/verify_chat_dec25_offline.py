"""No credentials or sockets: real chat dispatcher/verifier; fixture DB and provider."""
import asyncio
import json
import os
import socket
import sys
import types
import unittest
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import patch

def blocked(*a, **k):
    raise AssertionError("External I/O disabled in regression replay")

# Only the provider boundary is substituted, not any chat/reply function.
market_data = types.ModuleType("api.stock_ai")
market_data._init_supabase = blocked
market_data.supabase = None
sys.modules["api.stock_ai"] = market_data
socket.create_connection = socket.socket.connect = socket.socket.connect_ex = blocked
from api.agentic_chat import tools_execution as tools
from api.agentic_chat import pipeline as pipe
from api.agentic_chat.output_guard import _verified_multi_stock_rr, _verify_model_score_cells
from api.agentic_chat.tools_schema import AGENTIC_TOOLS_SCHEMA
from api import recommendation_freshness

D = "2026-12-25"
# Read-only saved daily market data for 21 DAPH sessions, so requesting 20 must drop 26 Nov.
ROWS = [{**r, "symbol":"DAPH", "exchange":"EGX"} for r in json.loads(r'''[{"date":"2026-12-24","open":"76.840000","high":"78.000000","low":"76.670000","close":"77.950000","volume":83800},{"date":"2026-12-23","open":"78.050000","high":"78.870000","low":"76.200000","close":"76.840000","volume":66026},{"date":"2026-12-22","open":"78.110000","high":"79.920000","low":"77.780000","close":"78.050000","volume":164229},{"date":"2026-12-21","open":"76.650000","high":"83.790000","low":"76.650000","close":"78.110000","volume":501294},{"date":"2026-12-20","open":"73.680000","high":"77.950000","low":"73.680000","close":"76.650000","volume":120182},{"date":"2026-12-17","open":"74.770000","high":"75.530000","low":"72.500000","close":"73.680000","volume":81868},{"date":"2026-12-16","open":"77.440000","high":"78.400000","low":"74.050000","close":"74.770000","volume":122643},{"date":"2026-12-15","open":"77.920000","high":"79.990000","low":"75.050000","close":"77.440000","volume":197492},{"date":"2026-12-14","open":"81.610000","high":"82.500000","low":"76.030000","close":"77.920000","volume":121011},{"date":"2026-12-13","open":"83.960000","high":"84.000000","low":"81.430000","close":"81.610000","volume":64949},{"date":"2026-12-10","open":"84.410000","high":"85.900000","low":"83.200000","close":"83.960000","volume":49275},{"date":"2026-12-09","open":"85.140000","high":"86.330000","low":"83.230000","close":"84.410000","volume":30598},{"date":"2026-12-08","open":"86.510000","high":"87.890000","low":"84.010000","close":"85.140000","volume":77824},{"date":"2026-12-07","open":"88.070000","high":"89.000000","low":"86.500000","close":"86.510000","volume":87830},{"date":"2026-12-06","open":"89.800000","high":"89.800000","low":"87.820000","close":"88.070000","volume":38844},{"date":"2026-12-03","open":"90.440000","high":"90.960000","low":"89.510000","close":"89.800000","volume":56991},{"date":"2026-12-02","open":"91.450000","high":"92.250000","low":"89.610000","close":"90.440000","volume":142988},{"date":"2026-12-01","open":"92.460000","high":"94.500000","low":"89.510000","close":"91.450000","volume":150697},{"date":"2026-11-30","open":"85.450000","high":"92.840000","low":"85.450000","close":"92.460000","volume":539225},{"date":"2026-11-29","open":"81.100000","high":"86.040000","low":"81.100000","close":"85.450000","volume":221953},{"date":"2026-11-26","open":"82.000000","high":"82.690000","low":"80.300000","close":"81.100000","volume":87867}]''')]

class Query:
    def __init__(self, records):
        self.rows = list(records)
    def select(self, projection):
        return self
    def eq(self, field, value):
        self.rows = [r for r in self.rows if r.get(field) == value]
        return self
    def gte(self, field, value):
        self.rows = [r for r in self.rows if r.get(field, "") >= value]
        return self
    def lte(self, field, value):
        self.rows = [r for r in self.rows if r.get(field, "") <= value]
        return self
    def order(self, field, desc=False):
        self.rows.sort(key=lambda r:r[field], reverse=desc)
        return self
    def limit(self, n):
        self.rows = self.rows[:n]
        return self
    def execute(self):
        return SimpleNamespace(data=self.rows)

class FixtureDB:
    def __init__(self, rows=None):
        self.rows = ROWS if rows is None else rows
    def from_(self, table):
        assert table == "stock_prices", table
        return Query(self.rows)

def sstate(*a, **k):
    return {"today_str": D, "is_trading_day": False, "is_live_session": False, "progress_u": 0.0}

class Regressions(unittest.TestCase):
    def average(self, rows=None, **args):
        with patch.object(tools, "_get_sb", return_value=FixtureDB(rows)), patch.object(tools, "get_exchange_session_state", side_effect=sstate):
            return tools._sync_get_price_history({"symbols":["DAPH"],"market":"EGX","last_sessions":20, **args})

    def test_exact_n_not_calendar_approximation_or_duplicate(self):
        recent = [*ROWS, dict(ROWS[0]), {**ROWS[0], "date": D}, {**ROWS[0], "date": "2026-12-26"}]
        res = self.average(recent, end_date="2026-12-31")
        self.assertEqual(res["status"], "success")
        row = res["history"][0]
        self.assertEqual((row["requested_sessions"],row["sessions"],row["close_sessions"]), (20,20,20))
        self.assertEqual(row["last_date"], "2026-12-24")
        self.assertAlmostEqual(row["average_close"],82.5355)
        self.assertTrue(row["currency"])

    def test_conflict_never_replaced_by_earlier_bar(self):
        res = self.average([*ROWS, {**ROWS[0],"close":77.6}])
        self.assertEqual(res["status"], "partial")
        self.assertIsNone(res["history"][0]["average_close"])
        self.assertEqual(res["history"][0]["close_sessions"], 19)

    def test_market_isolated_and_incomplete(self):
        self.assertEqual(self.average([*ROWS[:19],{**ROWS[19],"exchange":"QSE"}])["status"], "partial")
        self.assertEqual(self.average([*ROWS[:19],{**ROWS[19],"exchange":"QSE"}])["history"][0]["sessions"], 19)

    def test_reject_bad_count_and_conflicting_modes(self):
        for count in [True, 0, 251, "20"]:
            self.assertEqual(self.average(last_sessions=count)["status"], "error")
        self.assertEqual(self.average(start_date="2026-12-01")["status"], "error")

    def test_explicit_range_contract_unchanged(self):
        with patch.object(tools,"_get_sb",return_value=FixtureDB()), patch.object(tools,"get_exchange_session_state",side_effect=sstate):
            res = tools._sync_get_price_history({"symbols":["DAPH"],"start_date":"2026-12-19","end_date":"2026-12-24"})
        book = res["history"][0]
        self.assertEqual(book["sessions"],5)
        self.assertAlmostEqual(book["highest_price"],83.79)
        self.assertNotIn("average_close",book)
        self.assertFalse(book["zero_volume_only"])

    def test_flat_zero_volume_not_traded_prices(self):
        rows = [{**r, "volume": 0, "low": 9.78, "high": 9.78, "close": 9.78} for r in ROWS[:5]]
        with patch.object(tools,"_get_sb",return_value=FixtureDB(rows)), patch.object(tools,"get_exchange_session_state",side_effect=sstate):
            book=tools._sync_get_price_history({"symbols":["DAPH"],"start_date":"2026-12-19","end_date":"2026-12-24"})["history"][0]
        self.assertTrue(book["zero_volume_only"])
        self.assertEqual(book["volume_coverage_sessions"],5)

    def test_exact_current_row_observation_required(self):
        row={**ROWS[0], "date":D, "updated_at":"2026-12-25T13:00:00+00:00", "close":77.40}
        state = lambda *a, **k:{**sstate(), "is_trading_day":True, "progress_u":1.0}
        with patch.object(tools,"_get_sb",return_value=FixtureDB([*ROWS,row])), patch.object(tools,"get_exchange_session_state",side_effect=state), patch.object(recommendation_freshness,"load_current_close_quote_evidence",return_value={"DAPH":row["updated_at"]}):
            for evidence, day in [("verified", D), ("awaiting_verified_session_price", "2026-12-24")]:
                with patch.object(recommendation_freshness,"close_quote_health",return_value=evidence) as verify:
                    self.assertEqual(tools._sync_get_price_history({"symbols":["DAPH"],"last_sessions":20})["history"][0]["last_date"],day)
                    self.assertEqual(verify.call_args.args[1:3], ("DAPH", D))

    def test_scanner_evidence_separate_from_publication(self):
        gbco={"symbol":"GBCO","delivered":True,"status":"active","entry_price":18.30,
              "t1_reached":True,"outcome_evidence":"unconfirmed"}
        comi={"symbol":"COMI","delivered":True,"status":"active","entry_price":129.97,
              "price_as_of":"2026-12-24T07:55:24+00:00"}
        observed={"symbol":"SUGR","delivered":True,"status":"active","entry_state":"reference_eligible",
                  "entry_evidence":"post_publication_provider_quote_not_actual_fill",
                  "entry_observation_price":59.0,"delivered_at":"2026-12-24T08:12:00+00:00",
                  "entry_observed_at":"2026-12-24T08:14:00+00:00", "t1_reached":True}
        pending={**observed,"symbol":"AMER","entry_state":"pending_observation"}
        impossible={**observed,"symbol":"KABO","entry_observed_at":"2026-12-24T08:00:00+00:00"}
        outcome=tools._egx_strategy_context(None,only_timeframe="لحظية",read_rows=lambda *a:[{"items":[gbco,comi,observed,pending,impossible]}])
        by_ticker={r["symbol"]:r for r in outcome["strategy_signals"]}
        self.assertEqual(by_ticker["GBCO"]["t1_observation_status"],"legacy_flag_unconfirmed")
        self.assertNotIn("t1_reached",by_ticker["GBCO"])
        self.assertEqual(by_ticker["COMI"]["entry_evidence_status"],"legacy_entry_unverified")
        self.assertEqual(by_ticker["AMER"]["entry_evidence_status"],"pending_post_publication_observation")
        self.assertEqual(by_ticker["KABO"]["entry_evidence_status"],"legacy_entry_unverified")
        self.assertEqual(by_ticker["SUGR"]["entry_evidence_status"],"provider_quote_after_publication_not_broker_fill")
        self.assertTrue(all(not r["broker_fill_verified"] for r in by_ticker.values()))

    def test_model_score_not_composite_and_no_cross_market_override(self):
        response="| السهم | سكور EGX | KING | وقف |\n|---|---|---|---|\n| العربية (ACGC) | 68 (A) | 46.5 | 12.55 |"
        pl=[{"stocks":[{"symbol":"ACGC","exchange":"EGX","egx_ai_score":.5448,"king_ai_score":46.5,"composite_score":68},
                        {"symbol":"ACGC","exchange":"TADAWUL","egx_ai_score":.99}]}]
        guarded, warnings = _verify_model_score_cells(response,pl,"EGX")
        self.assertIn("54.48%",guarded)
        self.assertIn("46.5 | 12.55",guarded)
        self.assertEqual(len(warnings),1)

    def test_rr_math_does_not_delete_direct_conclusion(self):
        def stock(symbol, entry, target, stop):
            return {"symbol":symbol,"market":"EGX","long_scenarios":{"from_close":{
                "status":"success","entry":entry,"target":target,"stop":stop}}}
        reply="### الحكم النهائي\nلا يوجد مرشح مستوفٍ لشروط النظام؛ العائد/المخاطرة 4R.\nالعائد/المخاطرة من أساس مختلف لا يثبت الأهلية."
        checked, changed=_verified_multi_stock_rr(reply,[{"stocks":[stock("ACGC",13.67,14.08,12.55),stock("SPIN",15.09,16.10,13.52)]}])
        self.assertTrue(changed)
        self.assertIn("لا يوجد مرشح مستوفٍ",checked)
        self.assertIn("من أساس مختلف لا يثبت الأهلية",checked)
        self.assertNotIn("4R",checked)

    def test_transposed_comparison_keeps_each_non_rr_row_label(self):
        rows=[{"symbol":s,"exchange":"EGX","long_scenarios":{"from_close":{
            "status":"success","entry":3.77,"target":4.26,"stop":3.312}}} for s in ("AMER","KORA")]
        draft="| المعيار | AMER | KORA |\n|---|---|---|\n| R:R | 1.07 | 1.07 |\n| السيولة | 2.31x | 0.41x |\n| الحكم | مراقبة | حذر |"
        reply, changed = _verified_multi_stock_rr(draft,[{"stocks":rows}])
        self.assertTrue(changed)
        self.assertIn("| السيولة | 2.31x | 0.41x |",reply)
        self.assertIn("| الحكم | مراقبة | حذر |",reply)
        self.assertNotIn("| R:R | 1.07 | 1.07 |",reply)

    def test_prompt_has_explicit_order_provenance_and_typed_history(self):
        s=pipe.AGENTIC_SYSTEM_PROMPT
        self.assertIn("آليتا تداول وتسوية",s)
        self.assertIn("مدة صلاحية الأمر",s)
        self.assertIn("638525",s)
        toolschema=next(t["function"] for t in AGENTIC_TOOLS_SCHEMA if t["function"]["name"]=="get_price_history")
        self.assertEqual(toolschema["parameters"]["properties"]["last_sessions"]["type"],"integer")

    def test_real_agentic_stream_dispatch_typed_request(self):
        requests=[]
        class FakeClient:
            def __init__(self,*a,**k): pass
            async def __aenter__(self): return self
            async def __aexit__(self,*a): pass
            async def post(self,url,headers,json):
                requests.append(json)
                if "Review the actual requested deliverable" in str(json.get("messages",[{}])[0]):
                    data={"content":'{"requires_tools":false,"requires_rephrase":false,"reason":"قيمة مثبتة"}'}
                elif len(requests)==1:
                    data={"tool_calls":[{"id":"one","type":"function","function":{"name":"get_price_history",
                        "arguments":'{"symbols":["DAPH"],"last_sessions":20,"is_contextual_followup":true}'}}]}
                else:
                    self_config=next((m.get("content","") for m in json["messages"] if m.get("role")=="tool"),"")
                    if "82.5355" not in self_config:
                        raise AssertionError("No validated history average in tool result: "+str(self_config)[:250])
                    data={"content":"متوسط إغلاق آخر 20 جلسة مسجلة لسهم DAPH هو 82.5355 ج.م، آخر جلسة 24 ديسمبر."}
                return SimpleNamespace(status_code=200,text="",json=lambda:{"choices":[{"message":data,"finish_reason":"stop"}]})
        async def collect(question):
            ev=[x async for x in pipe.run_agentic_chat_stream(question,
                history=[{"role":"user","content":"حلل سهم DAPH"}],market="EGX")]
            return [json.loads(x[6:].strip()) for x in ev if x.startswith("data: {")]
        for question in ("متوسط سعر أخر 20 جلسه", "احسبلي متوسط الإغلاق بتاع عشرين جلسة فاتوا لنفس السهم"):
            requests.clear()
            with self.subTest(question=question), patch.object(pipe,"_get_deepseek_key",return_value="fixture-key"),patch.object(pipe.httpx,"AsyncClient",FakeClient), patch.object(tools,"_get_sb",return_value=FixtureDB()),patch.object(tools,"get_exchange_session_state",side_effect=sstate):
                events=asyncio.run(collect(question))
                done=[e for e in events if e.get("type")=="done"]
                self.assertEqual(len(done),1,events)
                self.assertIn("82.5355",done[0]["reply"])
                self.assertGreaterEqual(len(requests),2)

if __name__ == "__main__":
    unittest.main(verbosity=2)
