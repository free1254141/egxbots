"""Official EGX30 membership with a bounded process cache and source provenance."""
from datetime import datetime, timezone
from functools import lru_cache
import time
import httpx

SOURCE = 'https://beta.egx.com.eg/api/bff/egx/index-constituents?indexName=CASE30'
PAGE = 'https://beta.egx.com.eg/en/market/indices/constituents?index=CASE30'

@lru_cache(maxsize=2)
def _fetch(day_bucket):
    response = httpx.get(SOURCE, headers={'x-egx-bff-request': '1', 'Accept': 'application/json'}, timeout=20)
    response.raise_for_status()
    payload = response.json()
    rows = payload.get('data')
    if payload.get('success') is not True or not isinstance(rows, list):
        raise ValueError('Official constituent source unavailable')
    symbols = []
    for row in rows:
        ticker = str(row.get('reuters') or '')
        if not ticker.endswith('.CA'):
            raise ValueError('Unexpected official ticker')
        symbols.append(ticker[:-3])
    if len(set(symbols)) != len(symbols) or not 25 <= len(symbols) <= 35 or payload.get('totalCount') != len(rows):
        raise ValueError('Incomplete official constituent response')
    return {'index': 'EGX30', 'symbols': symbols, 'source_url': PAGE, 'api_source': SOURCE,
            'retrieved_at': datetime.now(timezone.utc).isoformat(), 'constituent_security_count': len(symbols),
            'effective_date': None, 'limitations': ['Current official membership only; historical membership is not established. Multiple securities may belong to one issuer.']}

def official_egx30():
    return _fetch(int(time.time() // 86400))

def restrict_screen(result):
    membership = official_egx30()
    result = dict(result)
    rows = result.get('matches') or []
    if result.get('truncated'):
        raise ValueError('Cannot intersect a truncated market screen')
    members = set(membership['symbols'])
    matches = [r for r in rows if r.get('symbol') in members]
    result.update(matches=matches, total_matches=len(matches), returned_matches=len(matches), index_membership=membership)
    result['limitations'] = [*(result.get('limitations') or []), *membership['limitations']]
    return result
