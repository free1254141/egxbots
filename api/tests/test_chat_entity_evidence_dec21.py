import asyncio
from api.agentic_chat import tools_execution as tools

def test_multi_stock_arabic_request_uses_model_symbols(monkeypatch):
    async def stock(symbols, market=None):
        return {'status':'success','stocks':[{'symbol':s,'close':1} for s in symbols]}
    monkeypatch.setattr(tools,'execute_get_stock',stock)
    result=asyncio.run(tools.dispatch_tool('get_stock',{'symbols':['GDWA','ASPI','ATLC'],'market':'EGX'},user_prompt='حلل سهم جدوى واسباير كابيتال والتوفيق التأجير التمويل'))
    assert result.get('status')=='success'
    assert [row['symbol'] for row in result['stocks']] == ['GDWA', 'ASPI', 'ATLC']

def test_mixed_wrong_entity_data_rejected():
    result=tools._validate_get_stock_symbols({'stocks':[{'symbol':'IEEC'},{'symbol':'ELSH'}]},['IEEC'])
    assert result['symbol_mismatch'] is True
