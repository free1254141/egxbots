"""Bounded score export must remain bounded when EGX30 uses DB fallback."""
from types import SimpleNamespace
from unittest.mock import Mock
import pandas as pd
import pytest
from api.routers import scan_ai_fast as scan
from api import stock_ai


@pytest.mark.parametrize("requested", [1, 2, 4])
def test_index_fallback_does_not_expand_symbol_limit(monkeypatch,requested):
    symbols = [f"QA{i}" for i in range(5)]
    dates = pd.date_range("2026-11-20",periods=40)
    bars = {s:pd.DataFrame({"Close":[10.0]*40,"Volume":[10000.0]*40},index=dates) for s in symbols}
    rows = [{"date":d.date().isoformat(),"close":30000.+i} for i,d in enumerate(dates)]
    observed_pages=[]
    class Index:
        def select(self,*_):return self
        def eq(self,*_):return self
        def order(self,*_,**__):return self
        def range(self,a,b):observed_pages.append((a,b));return self
        def execute(self):return SimpleNamespace(data=rows)
    monkeypatch.setattr(stock_ai,"_init_supabase",lambda **_:None)
    monkeypatch.setattr(stock_ai,"supabase",SimpleNamespace(table=lambda _:Index()))
    monkeypatch.setattr(scan,"load_symbols_for_country",lambda *_:[{"Code":s,"Exchange":"EGX","Name":s} for s in symbols])
    monkeypatch.setattr(scan,"_get_exchange_bulk_data",lambda *_,**__:bars)
    monkeypatch.setattr(scan,"_get_exchange_fundamentals_map",lambda *_:{})
    monkeypatch.setattr(scan,"_load_model",lambda *_,**__:(object(),["Close"],True))
    monkeypatch.setattr(scan,"should_reject_new_buys",lambda:{"blocked":False})
    exists=scan.os.path.exists
    monkeypatch.setattr(scan.os.path,"exists",lambda p:False if str(p).endswith("EGX30-INDEX.json") else exists(p))
    worker=Mock(side_effect=lambda sym,*args,**kwargs:{"symbol":sym,"precision":.5})
    monkeypatch.setattr(scan,"_process_symbol",worker)
    result=scan.fast_scan(country="Egypt",limit=requested,min_precision=0,buy_threshold=0,return_raw_prob=True,to_date=dates[-1].date().isoformat())
    assert observed_pages==[(0,999)]
    assert result["limit"]==requested
    assert result["scanned_count"]==requested
    assert worker.call_count==requested and len(result["results"])==requested


@pytest.mark.parametrize("session,previous", [("2026-12-29","2026-12-28"),("2026-12-27","2026-12-24")])
@pytest.mark.parametrize("omit_previous",[False,True])
def test_strict_score_scan_requires_immediately_prior_index_session(monkeypatch,session,previous,omit_previous):
    from api.egx_trading_calendar import is_egx_session
    days=pd.date_range(end=session,periods=400)
    days=[d for d in days if is_egx_session(d) and not (omit_previous and d.date().isoformat()==previous)]
    index_rows=[{"date":d.date().isoformat(),"close":1000.+i} for i,d in enumerate(days)]
    stock_days=pd.date_range(end=session,periods=260)
    stock=pd.DataFrame({"Open":10.,"High":10.5,"Low":9.5,"Close":10.,"Volume":100000},index=stock_days)
    class Index:
        def select(self,*_):return self
        def eq(self,*_):return self
        def lte(self,*_):return self
        def order(self,*_,**__):return self
        def limit(self,*_):return self
        def execute(self):return SimpleNamespace(data=index_rows)
    monkeypatch.setattr(stock_ai,"_init_supabase",lambda **_:None)
    monkeypatch.setattr(stock_ai,"supabase",SimpleNamespace(table=lambda _:Index()))
    monkeypatch.setattr(scan,"_load_strict_egx_universe",lambda:([{"Code":"QA","Exchange":"EGX","Name":"QA"}],{"observed_at":session+"T08:00:00+00:00","source":"EODHD","count":1}))
    monkeypatch.setattr(scan,"_get_exchange_bulk_data",lambda *_,**__:{"QA":stock})
    monkeypatch.setattr(scan,"_get_exchange_fundamentals_map",lambda *_:{})
    monkeypatch.setattr(scan,"_load_model",lambda *_,**__:(object(),["Close"],True))
    def evaluate(*args):
        args[-1].update(status="evaluated",probability=.5,model_buy=True)
        return {"symbol":"QA","precision":.5,"date":session,"last_close":10.0,"last_volume":100000.0}
    worker=Mock(side_effect=evaluate)
    monkeypatch.setattr(scan,"_process_symbol",worker)
    result=scan.fast_scan(country="Egypt",limit=500,min_precision=0,buy_threshold=0,return_raw_prob=True,required_session=session)
    if omit_previous:
        assert result["scan_health"]=={"complete":False,"reason":"model_index_unavailable"}
        worker.assert_not_called()
    else:
        assert result["scan_health"]["complete"] is True and result["scan_health"]["model_evaluated"]==1
        worker.assert_called_once()
