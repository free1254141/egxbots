"""Run production symbol metadata helpers from main and exact HF file, no server, no network."""
import ast, os, pathlib, socket, subprocess, sys, types, unittest
from typing import Any,Dict,Optional,List
from datetime import datetime
def blocked(*a,**k): raise AssertionError("network disabled")
socket.socket.connect = socket.socket.connect_ex = socket.create_connection = blocked
m=types.ModuleType("api.stock_ai");m._init_supabase=blocked;m.supabase=None;sys.modules[m.__name__]=m
from api.recommendation_freshness import close_quote_health
from api.agentic_chat.market_registry import currency_for_symbol
ROOT=pathlib.Path(__file__).resolve().parents[1]
HF_FILE=os.getenv("VERIFY_HF_OFFLOAD_FILE")
BASELINE_FILE=os.getenv("VERIFY_BASELINE_RECOMMENDATION_FILE")
class Routes(unittest.TestCase):
 def test_both_router_versions_exact_helper(self):
  paths=[ROOT/"api/routers/offload.py"]
  if HF_FILE:
   paths.append(pathlib.Path(HF_FILE))
  for path in paths:
   tree=ast.parse(path.read_text())
   node=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="_verified_symbol_search_item")
   ns={"Any":Any,"Dict":Dict,"Optional":Optional}
   exec(compile(ast.Module(body=[node],type_ignores=[]),str(path),"exec"),ns)
   f=ns[node.name]
   g={"symbol":"GTEX","exchange":"EGX","name_ar":"جيتكس للأثاث","currency":"EGP","close":.039,"isin":"EGS59U92C011"}
   row=f(g,"egx")
   self.assertEqual(row["currency"],"USD",path)
   self.assertEqual(row["name_ar"],"جيتكس للاستثمارات التجارية والصناعية",path)
   self.assertEqual(row["close"],.039,path)
   self.assertEqual(g["currency"],"EGP",path)
   self.assertIsNone(f({**g,"isin":"EGS000000000"},"egx"))
   q={**g,"exchange":"QSE","currency":"QAR"}
   self.assertEqual(f(q,"qatar"),q)
   old={"Symbol":"ELNA","Exchange":"EGX","NameAr":"النصر للملابس كابو","Currency":"EGP"}
   self.assertEqual(f(old,"egx")["NameAr"],"النصر لتصنيع الحاصلات الزراعية")
   self.assertEqual(f(old,"egx")["Currency"],"EGP")
   text=path.read_text()
   self.assertIn("if market == \"egx\"",text)
   self.assertIn('for cols in cols_options',text)  # keep existing schema-drift protection
 def test_close_evidence_helpers_without_strategy_mutation(self):
  row={"symbol":"GTEX","exchange":"EGX","date":"2026-12-24","open":.039,"high":.04,"low":.038,"close":.039,"volume":1000,"updated_at":"2026-12-24T12:36:00+00:00"}
  evidence={"GTEX":row["updated_at"]}
  self.assertEqual(close_quote_health(row,"GTEX","2026-12-24",evidence),"verified")
  self.assertEqual(close_quote_health(row,"GTEX","2026-12-24",{}),"awaiting_verified_session_price")
  early={**row,"updated_at":"2026-12-24T12:31:00+00:00"}
  self.assertEqual(close_quote_health(early,"GTEX","2026-12-24",{"GTEX":early["updated_at"]}),"awaiting_verified_session_price")
  self.assertEqual(close_quote_health({**row,"exchange":"QSE"},"GTEX","2026-12-24",evidence),"mismatched_quote_identity")
  def functions(p):
   return {n.name:ast.dump(n) for n in ast.parse(p.read_text()).body if isinstance(n,ast.FunctionDef)}
  if BASELINE_FILE:
   old=functions(pathlib.Path(BASELINE_FILE))
   new=functions(ROOT/"api/recommendation_freshness.py")
   self.assertTrue(all(new[k]==v for k,v in old.items()))
if __name__=="__main__": unittest.main(verbosity=2)
