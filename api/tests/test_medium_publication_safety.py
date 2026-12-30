"""Offline actual medium scan + daily generator, market archive and explicit fake DB/model.
Portable synthetic regression; no actual publication, RPC/Telegram/cache are in-memory fakes. No archive, model artifact, API or credentials used.
"""
from pathlib import Path
import ast,asyncio,contextlib,copy,datetime as dt,gzip,io,json,math,os,random,socket,sys,tempfile,time,types,uuid,warnings
from collections import defaultdict,Counter
from concurrent.futures import ThreadPoolExecutor,as_completed
from typing import Dict,Any,List,Optional,Tuple,Set
from unittest.mock import patch
import numpy as np
import pandas as pd
ROOT=Path(__file__).resolve().parents[2]
SESSION="2026-12-24"
STAMP=SESSION+"T13:30:00+00:00"

def functions(path,names,env):
    nodes=[x for x in ast.parse(path.read_text()).body if isinstance(x,(ast.FunctionDef,ast.AsyncFunctionDef)) and x.name in names]
    assert {x.name for x in nodes}==set(names),(path,names)
    for node in nodes:node.decorator_list=[]
    exec(compile(ast.Module(body=nodes,type_ignores=[]),str(path),"exec"),env)
    return env

def module(name,path=None,**fields):
    m=types.ModuleType(name)
    m.__dict__.update(fields)
    if path:
        m.__file__=str(path)
        exec(compile(path.read_text(),str(path),"exec"),m.__dict__)
    sys.modules[name]=m
    return m

class Clock(dt.datetime):
    @classmethod
    def now(cls,tz=None):
        value=dt.datetime.fromisoformat(SESSION+"T15:45:00+02:00")
        return value.astimezone(tz) if tz else value.replace(tzinfo=None)
    @classmethod
    def utcnow(cls):return cls.now(dt.timezone.utc).replace(tzinfo=None)

class Query:
    def __init__(self,db,table):
        self.db=db;self.name=table;self.filters=[];self.max=None;self.count=False;self.sort=None;self.single=False
    def select(self,columns,**kwargs):self.cols=columns;self.count=kwargs.get("count")=="exact";return self
    def eq(self,k,v):self.filters.append(("eq",k,v));return self
    def in_(self,k,v):self.filters.append(("in",k,v));return self
    def gte(self,k,v):self.filters.append(("gte",k,v));return self
    def lte(self,k,v):self.filters.append(("lte",k,v));return self
    def lt(self,k,v):self.filters.append(("lt",k,v));return self
    def filter(self,*args):return self # all fixture recommendations are governed v2
    def or_(self, predicate):
        assert predicate == ("rich_details->recommendation_source->>activation_mode.is.null,"
                             "rich_details->recommendation_source->>activation_mode.neq.approved_range_only_v1")
        self.filters.append(("model_capacity", "rich_details", "approved_range_only_v1"))
        return self
    def limit(self,n):self.max=n;return self
    def order(self,k,desc=False):self.sort=(k,desc);return self
    def maybe_single(self):self.single=True;return self
    def upsert(self,row):self.db.fake_cache.append(copy.deepcopy(row));return self
    def execute(self):
        self.db.counts["read:"+self.name]+=1
        if self.name=="scan_results":
            if any(k=="batch_id" for _,k,_ in self.filters):
                self.db.counts["readback"]+=1
                if self.db.readback_fail:raise TimeoutError("fixture readback timeout")
                if self.db.hide_rows:return types.SimpleNamespace(data=[])
            rows=self.db.persisted
            if self.db.mode=="readback_partial" and any(k=="batch_id" for _,k,_ in self.filters):rows=rows[:1]
        elif self.name=="stock_prices":
            rows=self.db.index if ("eq","exchange","INDX") in self.filters else self.db.quote_rows
        elif self.name=="market_heatmap":rows=self.db.heatmap
        elif self.name=="stock_fundamentals":rows=[{"symbol":s,"exchange":"EGX","data":{"isListed":True}} for s in self.db.bars]
        elif self.name=="stock_news_sentiment":rows=[]
        elif self.name=="market_cache":rows=[]
        else:raise AssertionError("unexpected table "+self.name)
        for op,k,v in self.filters:
            if op=="eq":rows=[r for r in rows if r.get(k)==v]
            elif op=="in":rows=[r for r in rows if r.get(k) in v]
            elif op=="gte":rows=[r for r in rows if r.get(k,"")>=v]
            elif op=="lte":rows=[r for r in rows if r.get(k,"")<=v]
            elif op=="lt":rows=[r for r in rows if r.get(k,"")<v]
            elif op=="model_capacity":
                rows=[r for r in rows if (r.get(k) or {}).get("recommendation_source",{}).get("activation_mode") != v]
        if self.sort:rows=sorted(rows,key=lambda r:r.get(self.sort[0],""),reverse=self.sort[1])
        n=len(rows)
        if self.max is not None:rows=rows[:self.max]
        return types.SimpleNamespace(data=(copy.deepcopy(rows[0]) if rows else None) if self.single else copy.deepcopy(rows),count=n if self.count else None)

class DB:
    def __init__(self,bars,index,mode="success"):
        self.bars=bars;self.index=index;self.mode=mode;self.counts=Counter()
        self.persisted=[];self.attempted=[];self.notified=[];self.audits=[];self.fake_cache=[]
        self.readback_fail=mode=="readback_fail";self.hide_rows=mode=="readback_empty"
        self.quote_rows=[]
        for symbol,f in bars.items():
            for day,r in f.tail(30).iterrows():
                self.quote_rows.append({"symbol":symbol,"exchange":"EGX","date":day.date().isoformat(),"updated_at":STAMP,
                                        **{k.lower():float(r[k]) for k in ("Open","High","Low","Close","Volume")}})
        self.heatmap=[{"symbol":s,"sector":"Research","change_pct":2.,"cmf_20":.15,"cap":2e6,
                      "exchange":"EGX","captured_at":STAMP} for s in bars]
    def table(self,name):return Query(self,name)
    def rpc(self,name,params):
        assert name=="publish_public_recommendation",name
        row=copy.deepcopy(params["p_row"]);self.attempted.append(row)
        assert row["user_id"] is None and row["is_public"] is True
        mode=self.mode
        def execute():
            self.counts["rpc"]+=1
            if mode=="timeout_no_commit":raise TimeoutError("no commit")
            if mode=="all_rejected":return types.SimpleNamespace(data={"status":"rejected","reason":"duplicate_or_cooldown"})
            if any(x["symbol"]==row["symbol"] for x in self.persisted):
                return types.SimpleNamespace(data={"status":"rejected","reason":"duplicate_or_cooldown"})
            if sum((x.get("rich_details") or {}).get("recommendation_source",{}).get("activation_mode") != "approved_range_only_v1" for x in self.persisted)>=params["p_daily_limit"]:
                return types.SimpleNamespace(data={"status":"rejected","reason":"daily_capacity"})
            self.persisted.append({**row,"id":f"fixture-{len(self.persisted)+1}"})
            if mode=="malformed_ack":return types.SimpleNamespace(data={})
            if mode=="commit_timeout" or (mode=="second_commit_timeout" and self.counts["rpc"]==2):
                raise TimeoutError("fixture committed then response lost")
            return types.SimpleNamespace(data={"status":"inserted"})
        return types.SimpleNamespace(execute=execute)

def synthetic():
    dates=pd.date_range(end=SESSION,periods=260)
    bars={}
    for i in range(5):
        x=100.+i*.1
        vals={"Open":x,"High":x+1.,"Low":x-1.,"Close":x,"Volume":50_000.,
          "EMA_50_Ratio":.05,"SMA_50_Ratio":.04,"RSI":55.,"ADX_14":25.,"feat_52w_position":.8,
          "CMF_20":.15,"MM_Distribution":.1,"R_VOL":1.3,"feat_rel_strength":.2,"ATR_14":2.}
        bars[f"QA{i}"]=pd.DataFrame([vals]*len(dates),index=dates)
    idx=[{"date":d.date().isoformat(),"close":1000.,"symbol":"EGX30","exchange":"INDX"} for d in dates]
    return bars,idx

def harness(where,bars,index,db_mode="success",prob=.75,real=False,blocked=False,invalid_n=0,stale_n=0,stale_feature_n=0):
    db=DB(bars,index,db_mode)
    universe=list(bars)
    if stale_n:
        bars={s:(f.iloc[:-1] if i<stale_n else f) for i,(s,f) in enumerate(bars.items())}
    gate={"blocked":blocked,"available":True,"stale":False,"reason":"fixture gate",
          "regime":"fixture_sideways","market_context":{"date":SESSION,"market_stress":False}}
    package=module("api");package.__path__=[]
    for n in ("api.routers",):module(n).__path__=[]
    helper=module("api.medium_shadow_audit",where/"api/medium_shadow_audit.py")
    package.medium_shadow_audit=helper
    module("api.egx_index_identity",index_series_duplicate=lambda *_:False)
    module("api.daily_recovery_state",read_checkpoint=lambda *_:None,replace_checkpoint=lambda *_:None)
    module("api.egx_trading_calendar",is_egx_session=lambda d:d.isoformat() in date_set,
           EGX_SESSION_CLOSE=dt.time(14,30))
    date_set={d.date().isoformat() for f in bars.values() for d in f.index}
    # Inventory is fixture membership of archive symbols known by date; not old EODHD membership.
    tmp=tempfile.TemporaryDirectory()
    inv=Path(tmp.name)/"inventory.json"
    inv.write_text(json.dumps([{"Symbol":s,"InventorySource":"EODHD"} for s in universe]))
    module("api.symbols_local",_find_latest_file=lambda *_:inv,_default_symbols_dir=lambda:tmp.name)
    module("api.egx_inventory",restore_inventory=lambda *_:None)
    module("api.trade_liquidity",ROOT/"api/trade_liquidity.py")
    rf=module("api.recommendation_freshness",ROOT/"api/recommendation_freshness.py")
    rf.expected_session=lambda:SESSION;rf.datetime=Clock
    module("api.recommendation_policy",ROOT/"api/recommendation_policy.py")
    module("api.market_strategy",ROOT/"api/market_strategy.py")
    module("api.routers.scan_tech",_fetch_company_fundamentals=lambda pairs:{f"{s}|{e}":{"Sector":"Research"} for s,e in pairs})
    module("api.market_status_gate",publication_market_gate_problem=lambda g,s:None if g["available"] and g["market_context"]["date"]==s else "market_gate_data_not_aligned")
    module("api.price_sync_policy",bounded_setting=lambda *_:.8)
    # Load the real shared label policy in the hermetic fixture package.
    # The application serving preparation now delegates to this policy.
    for name, relative in (("api.trading_config", "api/trading_config.py"), ("api.unified_labeling", "api/unified_labeling.py")):
        dependency = module(name)
        dependency.__file__ = str(ROOT / relative)
        exec(compile((ROOT / relative).read_text(), dependency.__file__, "exec"), dependency.__dict__)
    prep={"pd":pd,"np":np,"Optional":Optional,"Any":Any,"List":List,"Dict":Dict}
    functions(ROOT/"api/stock_ai.py",["prepare_for_ai","_resolve_barrier_mode","_ensure_feature_columns","get_distribution_gate"],prep)
    accel={}
    exec((ROOT/"api/acceleration_score.py").read_text(),accel)
    # Only synthetic cases are allowed by this discoverable regression suite.
    assert not real
    ta_real=False
    feat={}
    calls=Counter();invalid_set=set(universe[:invalid_n]); stale_feature_set=set(universe[:stale_feature_n])
    tech_cache={};massive_cache={}
    class Model:
        def predict_proba(self,x):
            calls["primary_inference"]+=1
            p=prob if prob!="malformed" else float("nan")
            return [[1-p,p]]
    class Council:
        def __init__(self,models_dict):self.models={}
        def evaluate(self,x,strict=False):
            calls["council_inference"]+=1
            return [.75],{"model_EGX.bin":[.75],"KING.bin":[.75]}
    class Stock:
        supabase=db
        def _init_supabase(self):pass
        def _get_latest_news_sentiment(self,symbol):
            calls["stock_news"]+=1
            return {"negative_flag":0,"news_count":0}
    def indicators(s,e,d,fn):
        # Cache, like production, but scoped exactly to this harness and historical as-of.
        if s not in tech_cache:
            assert d.index.max().date().isoformat() <= SESSION
            tech_cache[s]=feat["add_technical_indicators"](d) if real else d.copy()
        return tech_cache[s].copy()
    def massive(s,e,d):
        if s not in massive_cache:
            v=feat["add_massive_features"](d) if real else d.copy()
            if s in invalid_set and len(v):v["CMF_20"]=float("nan")
            if s in stale_feature_set and len(v):v=v.iloc[:-1]
            massive_cache[s]=v
        return massive_cache[s].copy()
    def actual_risk(**kw):
        return accel["calculate_dynamic_risk"](**kw) if real else {"target_price":kw["last_close"]*1.12,"stop_loss":kw["last_close"]*.94}
    scanfile=where/"api/routers/scan_ai_fast.py"
    env={"__file__":str(scanfile),"pd":pd,"np":np,"os":os,"random":random,"time":time,"datetime":dt,
         "Dict":Dict,"List":List,"Any":Any,"Optional":Optional,"Tuple":Tuple,"ThreadPoolExecutor":ThreadPoolExecutor,
         "as_completed":as_completed,"MAX_WORKERS":4,"FastScanResult":dict,"TheCouncil":Council,"CouncilValidator":object,
         "medium_shadow":helper,"stock_ai":Stock(),"_load_strict_egx_universe":lambda:([{"Code":s,"Exchange":"EGX","Name":s} for s in universe],{"count":len(universe)}),
         "_inventory_freshness_problem":lambda *_:(None,0),"_normalize_exchange":lambda x:x,
         "_load_model":lambda *a,**kw:(Model(),["Close"],True),"_get_exchange_bulk_data":lambda *a,**kw:bars,
         "_get_exchange_fundamentals_map":lambda *_:{},"_explicit_listing_inactive":lambda *_:False,
         "should_reject_new_buys":lambda:gate,"_get_data_with_indicators_cached":indicators,
         "_get_massive_features_cached":massive,"add_technical_indicators":None,
         "add_market_context":feat["add_market_context"] if real else lambda s,m:s,
         "prepare_for_ai":prep["prepare_for_ai"],"_ensure_feature_columns":prep["_ensure_feature_columns"],
         "get_distribution_gate":prep["get_distribution_gate"],"calculate_acceleration_score":accel["calculate_acceleration_score"],
         "calculate_dynamic_risk":actual_risk,"calculate_momentum_sentiment":accel["calculate_momentum_sentiment"],
         "_calculate_fundamental_score":lambda _:50,"_calculate_ai_score":lambda *_:50,"get_top_reasons":lambda *_:[],
         "safe_model_path":lambda name,root:Path(root)/name}
    functions(scanfile,["_is_stock_active","_diagnostic_number","_diagnostic_int","_stock_quality_failures",
                       "_news_sentiment_veto_detail","_top_model_scores","_process_symbol","fast_scan"],env)
    dfile=where/"api/daily_bot_run.py"
    policy=sys.modules["api.recommendation_policy"]
    de={"__file__":str(dfile),"Optional":Optional,"Dict":Dict,"Any":Any,"List":List,
        "os":os,"math":math,"pd":pd,"dt":types.SimpleNamespace(datetime=Clock,timedelta=dt.timedelta,timezone=dt.timezone),
        "uuid":uuid,"json":json,"supabase":db,"_init_supabase":lambda:None,"medium_shadow":helper,
        "should_reject_new_buys":lambda:gate,"fast_scan":env["fast_scan"],
        "_persist_recommendation_decision_audit":lambda audit:db.audits.append(copy.deepcopy(audit)),
        "TECHNICAL_NO_BUY_CODES":frozenset(x.value for node in ast.parse(dfile.read_text()).body if isinstance(node,ast.Assign) and any(isinstance(t,ast.Name) and t.id=="TECHNICAL_NO_BUY_CODES" for t in node.targets) for x in node.value.args[0].elts),
        "POLICY_VERSION":policy.POLICY_VERSION,"_model_card_matches_artifact":lambda *_:False,
        "generate_arabic_rationale":lambda _:{"fixture":True},"_profit_protection_policy":lambda:{},
        "_revalidate_recommendation_cache":lambda:db.counts.update(["fake_cache_revalidation"]),
        "get_web_origin":lambda:"https://fixture.invalid","_build_daily_recommendations_message":lambda rows,*_:copy.deepcopy(rows),
        "_telegram_recommendation_writes_enabled":lambda:True,
        "_notify_central_telegram":lambda rows,*_:db.notified.extend(rows) or False,
        "_telegram_receipts_with_ids":lambda _:[]}
    functions(dfile,["generate_daily_recommendations","is_technical_no_buy","apply_council_confirmation_boost","ignore_dormant_council_voters","_is_manual_medium_row"],de)
    quote_evidence={s:STAMP for s in universe}
    def run(repeat=1):
        results=[]
        for i in range(repeat):
            context={}
            with contextlib.redirect_stdout(io.StringIO()),warnings.catch_warnings():
                warnings.simplefilter("ignore")
                value=asyncio.run(de["generate_daily_recommendations"](run_context=context,verified_quotes=quote_evidence))
            results.append({"returned":value,"reason":context.get("no_buy_reason_code"),"audit":copy.deepcopy(db.audits[-1]),
                           "db_rows":len(db.persisted),"notified":len(db.notified)})
        return {"ta_real":ta_real,"universe":len(universe),"asof":SESSION,"runs":results,"calls":dict(calls),
                "db_calls":dict(db.counts),"attempted_symbols":[r["symbol"] for r in db.attempted],
                "persisted_symbols":[r["symbol"] for r in db.persisted],"notified_symbols":[r["symbol"] for r in db.notified]}
    run.score_scan = env["fast_scan"]
    run.score_calls = calls
    run.score_db = db
    return run,tmp

def summarize(result):
    out={k:v for k,v in result.items() if k!="runs"}
    out["runs"]=[]
    for r in result["runs"]:
        a=r["audit"];h=a.get("scan_health",{})
        out["runs"].append({"returned":r["returned"],"reason":r["reason"],"audit_reason":a.get("reason_code"),
            "technical":a.get("technical_block"),"published":a.get("published"),"db_rows":r["db_rows"],"notified":r["notified"],
            "health":{k:h.get(k) for k in ["complete","reason","inventory_count","scanned","model_evaluated","status_counts","rejection_counts","invalid_quality_data_count","stale_feature_data_count","current_active_coverage","decision_input_coverage"]},
            "top_scores":h.get("top_model_scores",[])[:5],"data_rejected":len(a.get("data_rejected",[])),
            "structure_rejected":sum(not x.get("accepted") for x in a.get("structure_checks",[])),
            "sector_rejected":a.get("sector_rejected"),"candidate_count":len(a.get("candidates",[])),"publication_confirmation":a.get("publication_confirmation")})
    return out


import pytest
@pytest.mark.parametrize("mode,prob,stale,count,reason,rows,notification",[
 ("success",.75,0,2,None,2,2),
 ("commit_timeout",.75,0,1,None,1,1),
 ("readback_empty",.75,0,0,"publication_confirmation_unavailable",2,0),
 ("readback_fail",.75,0,0,"publication_confirmation_unavailable",2,0),
 ("readback_partial",.75,0,1,"publication_confirmation_incomplete",2,1),
 ("timeout_no_commit",.75,0,0,"publication_confirmation_unavailable",0,0),
 ("success",.55,0,0,"no_ml_signals",0,0),
 ("success",.75,1,2,None,2,2),
 ("success",.75,2,0,"model_scan_unavailable",0,0),
 ("success","malformed",0,0,"model_scan_unavailable",0,0),
])
def test_medium_daily_publication_evidence(mode,prob,stale,count,reason,rows,notification):
    # All fixtures are scoped: no fake module leakage to the wider pytest suite.
    with patch.dict(sys.modules,{}),patch.dict(os.environ,{"EGX_MEDIUM_SHADOW_CAPTURE":"0","PUBLIC_RECOMMENDATION_DAILY_LIMIT":"2","PUBLIC_RECOMMENDATION_ROLLING_LIMIT":"20","PUBLIC_RECOMMENDATION_OPEN_LIMIT":"10"},clear=True),patch.object(socket.socket,"connect",side_effect=AssertionError("network blocked")),patch.object(socket.socket,"connect_ex",side_effect=AssertionError("network blocked")),patch.object(socket,"getaddrinfo",side_effect=AssertionError("DNS blocked")):
        bars,index=synthetic()
        run,tmp=harness(ROOT,bars,index,db_mode=mode,prob=prob,stale_feature_n=stale)
        try:
            result=summarize(run())
            row=result["runs"][0]
            assert (row["returned"],row["reason"],row["db_rows"],row["notified"])==(count,reason,rows,notification)
            if stale:assert row["health"]["decision_input_coverage"]==(5-stale)/5
            if reason=="publication_confirmation_unavailable":assert row["published"] is None and row["technical"]
            if mode=="commit_timeout":assert result["db_calls"]["rpc"]==1 and result["db_calls"]["readback"]==1
        finally:tmp.cleanup()

def test_unresolved_daily_outlook_never_invokes_composer_or_delivery():
    path=ROOT/"api/daily_bot_run.py"
    env={"Dict":Dict,"Any":Any}
    functions(path,["_send_daily_market_outlook"],env)
    for code in ("publication_confirmation_unavailable","publication_confirmation_incomplete"):
        assert env["_send_daily_market_outlook"]("2026-12-24",{"no_buy_reason_code":code},0) is False

@pytest.mark.parametrize("stale,stale_features,prob,complete,reason,count", [
    (1,0,.75,True,None,4),
    (2,0,.75,False,"price_coverage_incomplete",3),
    (0,1,.75,True,None,4),
    (0,2,.75,False,"decision_feature_coverage_incomplete",3),
    (0,0,"malformed",False,"model_or_history_error",0),
])
def test_audited_raw_score_scan_is_causal_and_independent_of_buy_gate(stale,stale_features,prob,complete,reason,count):
    with patch.dict(sys.modules,{}),patch.dict(os.environ,{"EGX_MEDIUM_SHADOW_CAPTURE":"0"},clear=True),patch.object(socket.socket,"connect",side_effect=AssertionError("network blocked")),patch.object(socket.socket,"connect_ex",side_effect=AssertionError("network blocked")),patch.object(socket,"getaddrinfo",side_effect=AssertionError("DNS blocked")):
        bars,index=synthetic()
        run,tmp=harness(ROOT,bars,index,prob=prob,blocked=True,stale_n=stale,stale_feature_n=stale_features)
        try:
            result=run.score_scan(country="Egypt",required_session=SESSION,return_raw_prob=True,buy_threshold=0.0,min_precision=0.0)
            health=result["scan_health"]
            assert (health["complete"],health["reason"],health["model_evaluated"])==(complete,reason,count)
            assert len(result["results"])==count
            assert all(r["date"]==SESSION and r["last_volume"]==50000.0 for r in result["results"])
            assert run.score_calls["primary_inference"]==5-stale-stale_features
            assert run.score_db.counts["rpc"]==0
            assert run.score_calls["stock_news"]==0
        finally:tmp.cleanup()
