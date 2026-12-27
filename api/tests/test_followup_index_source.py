import pytest
from api.agentic_chat import index_constituents as module

def test_intersection_uses_verified_symbols(monkeypatch):
    monkeypatch.setattr(module,'official_egx30',lambda:{'symbols':['COMI','VLMR','VLMRA'],'limitations':[]})
    result=module.restrict_screen({'matches':[{'symbol':'COMI'},{'symbol':'CIEB'},{'symbol':'VLMRA'}]})
    assert [r['symbol'] for r in result['matches']]==['COMI','VLMRA']
    assert result['total_matches']==2

def test_truncated_screen_cannot_claim_complete_index(monkeypatch):
    monkeypatch.setattr(module,'official_egx30',lambda:{'symbols':['COMI'],'limitations':[]})
    with pytest.raises(ValueError): module.restrict_screen({'matches':[],'truncated':True})

def test_partial_official_page_rejected(monkeypatch):
    class Response:
        def raise_for_status(self): pass
        def json(self): return {'success':True,'totalCount':31,'data':[{'reuters':'COMI.CA'}]}
    module._fetch.cache_clear()
    monkeypatch.setattr(module.httpx,'get',lambda *a,**k:Response())
    with pytest.raises(ValueError):module._fetch(0)

def test_context_resolution_never_grants_portfolio_write_authority(monkeypatch):
    from api.agentic_chat import tools_execution
    monkeypatch.setattr(tools_execution, '_get_sb', lambda: pytest.fail('unauthorized write reached database'))
    result = tools_execution._sync_manage_portfolio('synthetic-user', 'buy', symbol='COMI', quantity=2, price=100)
    assert result['status'] == 'blocked'
    assert result['requires_confirmation'] is True

def test_screen_table_retains_sma_and_official_provenance():
    from api.agentic_chat.pipeline import _collect_structured_outputs
    payload = {'screen_kind':'moving_average_fundamental_screen','matches':[{'symbol':'COMI','sma':10,'currency':'EGP'}],
               'index_membership':{'source_url':module.PAGE}}
    tables, visuals = [], {}
    _collect_structured_outputs(payload,tables,[],visuals)
    assert visuals['market_sma_screen'] is payload
    assert tables[0]['sma']==10
    assert visuals['market_sma_screen']['index_membership']['source_url']==module.PAGE

def test_index_limit_applies_after_verified_intersection(monkeypatch):
    from api.agentic_chat import tools_execution as tools, session_screen
    monkeypatch.setattr(tools,'_get_sb',lambda:object())
    monkeypatch.setattr(module,'official_egx30',lambda:{'symbols':['ADIB','MFPC','HELI','ORHD'],'limitations':[]})
    seen={}
    def screen(*args,**kwargs):
        seen.update(kwargs)
        return {'status':'success','matches':[{'symbol':'MFPC','gap_pct':-3.42},{'symbol':'ADIB','gap_pct':-2.95},{'symbol':'HELI','gap_pct':-2.22},{'symbol':'ORHD','gap_pct':-2.0}], 'truncated':False}
    monkeypatch.setattr(session_screen,'screen_market_stocks',screen)
    result=tools._sync_market_sma_screen({'market':'EGX','index':'EGX30','moving_average_sessions':37,'financial_score_min':90,'sort_by':'gap_ascending','limit':3})
    assert seen['sort_by']=='gap_ascending' and seen['sessions']==37
    assert [r['symbol'] for r in result['matches']]==['MFPC','ADIB','HELI']
    assert result['total_matches']==4 and result['returned_matches']==3
