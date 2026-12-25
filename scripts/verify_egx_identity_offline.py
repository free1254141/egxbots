import socket,sys,types,unittest
from unittest.mock import patch
from types import SimpleNamespace
def blocked(*a,**k): raise AssertionError("network disabled")
socket.create_connection = socket.socket.connect = socket.socket.connect_ex = blocked
m=types.ModuleType("api.stock_ai");m._init_supabase=blocked;m.supabase=None;sys.modules[m.__name__]=m
from api.agentic_chat import tools_execution as t
from api.egx_canonical_names import verified_egx_identity
from api.agentic_chat.market_registry import currency_for_symbol
from api.stock_aliases import resolve_stock_symbol
from api.fair_value_engine import normalize_fundamentals_for_valuation,compute_unified_fair_value,is_egx_usd_symbol

OLD=[{"symbol":"ELNA","name_ar":"النصر للملابس كابو","name":"El Nasr for Manufacturing Agricultural Crops"},
     {"symbol":"GTEX","name_ar":"جيتكس للأثاث","name":"G-TEX for Commercial and Industrial Investments S.A.E"},
     {"symbol":"KABO","name_ar":"النصر للملابس والمنسوجات - كابو","name":"El Nasr Clothing & Textiles Co."}]
RAW={"symbol":"GTEX","isin":"EGS59U92C011","currency":"EGP","eps":-.01,"peRatio":-2.02,
     "marketCap":1040000000,"sharesOutstanding":470250000,"sector":"Finance","industry":"Financial Conglomerates"}
class Fake:
 def table(self,*a):return self
 def select(self,*a):return self
 def in_(self,*a):return self
 def eq(self,*a):return self
 def limit(self,*a):return self
 def execute(self):return SimpleNamespace(data=OLD)

class Identity(unittest.TestCase):
 def test_official_identity_not_cross_market(self):
  self.assertEqual(verified_egx_identity("ELNA","EGX")["verified_isin"],"EGS300L1C011")
  self.assertEqual(verified_egx_identity("GTEX","EGX")["verified_isin"],"EGS59U92C011")
  self.assertEqual(verified_egx_identity("GTEX","QSE"),{})
  self.assertEqual(verified_egx_identity("GTEX.SR","EGX"),{})
  self.assertEqual(currency_for_symbol("GTEX","EGX"),"$")
  self.assertNotEqual(currency_for_symbol("GTEX","QSE"),"$")
  self.assertFalse(is_egx_usd_symbol("GTEX","qatar"))
  self.assertEqual(currency_for_symbol("ELNA","EGX"),"ج.م")
  self.assertEqual(currency_for_symbol("KABO","EGX"),"ج.م")

 def test_stale_catalog_and_answer_payload(self):
  with patch.object(t,"_get_sb",return_value=Fake()),patch.object(t,"_CATALOG_CACHE",{}):
   catalog=t._get_market_stocks_catalog("EGX")
   self.assertNotIn("كابو",catalog[0]["name_ar"])
   self.assertNotIn("الأثاث",catalog[1]["name_ar"])
   result=t._enrich_tool_result_identities({"top_losers":[
    {"symbol":"ELNA","exchange":"EGX","name_ar":OLD[0]["name_ar"],"close":39.22},
    {"symbol":"GTEX","exchange":"EGX","name_ar":OLD[1]["name_ar"],"currency":"ج.م","close":.039},
    {"symbol":"GTEX","exchange":"QSE","name_ar":"سهم قطر","name":"Qatar Instrument","currency":"ر.ق","close":5.0}
   ]},"EGX")["top_losers"]
   self.assertEqual(result[0]["name_ar"],"النصر لتصنيع الحاصلات الزراعية")
   self.assertEqual(result[0]["currency"],"ج.م")
   self.assertEqual(result[1]["name_ar"],"جيتكس للاستثمارات التجارية والصناعية")
   self.assertEqual(result[1]["currency"],"$")
   self.assertEqual(result[1]["close"],.039)
   self.assertEqual(result[2]["name_ar"],"سهم قطر")
   self.assertEqual(result[2]["currency"],"ر.ق")

 def test_real_aliases_and_search_no_kabo_confusion(self):
  self.assertEqual(resolve_stock_symbol("النصر لتصنيع الحاصلات الزراعية"),"ELNA")
  self.assertEqual(resolve_stock_symbol("جيتكس للاستثمارات التجارية والصناعية"),"GTEX")
  self.assertEqual(resolve_stock_symbol("كابو"),"KABO")
  with patch.object(t,"_get_sb",return_value=Fake()),patch.object(t,"_CATALOG_CACHE",{}):
   ans=t._sync_search_stocks(["النصر لتصنيع الحاصلات الزراعية","جيتكس","كابو"],"EGX")
   self.assertEqual([r["matches"][0]["symbol"] for r in ans["results"]],["ELNA","GTEX","KABO"])

 def test_fundamental_mixed_units_not_converted(self):
  normalized,adjusted=normalize_fundamentals_for_valuation(RAW,.039,symbol="GTEX",market="egx")
  self.assertTrue(normalized["valuation_basis_unverified"])
  self.assertNotIn("eps",normalized)
  self.assertNotIn("marketCap",normalized)
  self.assertFalse(adjusted)
  self.assertEqual(RAW["eps"],-.01)
  result=compute_unified_fair_value(symbol="GTEX",close=.039,fund_data=RAW,ind={"ema_200":.045,"vwap_20":.038})
  self.assertEqual(result["currentPrice"],.039)
  self.assertEqual(result["currencySymbol"],"$")
  self.assertEqual(result["status"],"unrated")
  self.assertEqual(result["valuation_quality"],"unavailable")
  self.assertIsNone(result["eps"])
  self.assertIsNone(result["marketCap"])
  self.assertTrue(result["valuation_basis_unverified"])

 def test_chat_fundamentals_follow_same_unit_guard(self):
  fd=t._extract_rich_fundamentals(RAW, symbol="GTEX",market="EGX",close_price=.039,trade_currency="$")
  self.assertEqual(fd["valuation_quality"],"unavailable")
  self.assertNotIn("eps",fd)
  self.assertNotIn("valuation_snapshot",fd)
  other={"symbol":"GTEX","currency":"QAR","eps":1.5,"peRatio":10}
  o,_=normalize_fundamentals_for_valuation(other,15,symbol="GTEX",market="qatar")
  self.assertEqual(o["eps"],1.5)

 def test_usd_cannot_enter_egp_cash_compound(self):
  res=t._atomic_egx_portfolio_compound(None,"fixture",[{"symbol":"GTEX","action":"buy","quantity":1000,"price":.039}],{})
  self.assertEqual(res["status"],"needs_clarification")
  self.assertIn("لم تتغير",res["message"])

 def test_egx_old_cached_reply_version_only(self):
  from api.agentic_chat.analysis_cache import _versioned_analysis_storage_key
  for name in ("vip_stock_GTEX","vip_market_summary","vip_top_stocks","vip_fair_value_GTEX"):
   self.assertIn("egx_verified_security_v1__",_versioned_analysis_storage_key(name,market="EGX"))
   self.assertNotIn("egx_verified_security_v1__",_versioned_analysis_storage_key(name,market="QSE"))

 def test_portfolio_scope_and_precision(self):
  self.assertEqual(t._currency_for_symbol("GTEX","EGX"),"$")
  self.assertEqual(t._safe_price(.039),.039)
  self.assertNotEqual(t._currency_for_symbol("GTEX","DFM"),"$")
  pred=1000*.039
  self.assertEqual(pred,39)
  class Book(Fake):
   def from_(self, table):
    self.current=table
    return self
   def order(self,*a,**k): return self
   def execute(self):
    if self.current=="stock_technical_indicators":
     return SimpleNamespace(data=[{"symbol":"GTEX","exchange":"EGX","close":.039,"date":"2026-12-24"},
                                  {"symbol":"ELNA","exchange":"EGX","close":39.22,"date":"2026-12-24"}])
    if self.current=="stock_fundamentals":
     return SimpleNamespace(data=[{"symbol":"GTEX","exchange":"EGX","data":RAW}])
    return SimpleNamespace(data=[])
  book=Book()
  holdings=[{"symbol":"GTEX","name":"GTEX","entry_price":.04,"quantity":1000},
            {"symbol":"ELNA","name":"ELNA","entry_price":40,"quantity":10}]
  with patch.object(t,"_get_sb",return_value=book),patch.object(t,"_lookup_upcoming_dividend",return_value=None):
   out=t._build_portfolio_view_payload(book,holdings,[],100.0)
  by={p["symbol"]:p for p in out["positions"]}
  self.assertEqual(by["GTEX"]["currency"],"$")
  self.assertEqual(by["GTEX"]["last_price"],.039)
  self.assertEqual(by["GTEX"]["market_value"],39)
  self.assertIsNone(by["GTEX"]["eps"])
  self.assertEqual(out["totals"]["market_value"],392.2)

if __name__=="__main__": unittest.main(verbosity=2)
