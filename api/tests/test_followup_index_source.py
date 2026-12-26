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
