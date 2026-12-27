"""Verify session bars after the TradingView refresh; fail closed on missing prices."""
from datetime import datetime, timezone

from api.recommendation_freshness import quote_health


def _read(client, symbols, session):
    rows = []
    # Every request is bounded below PostgREST's row cap.
    for offset in range(0, len(symbols), 100):
        batch = symbols[offset:offset + 100]
        response = (client.table('stock_prices')
                    .select('symbol,date,open,high,low,close,volume,updated_at')
                    .eq('exchange', 'EGX').eq('date', session)
                    .in_('symbol', batch).limit(len(batch)).execute())
        rows.extend(response.data or [])
    return {row['symbol']: row for row in rows}


def _health(row, session, since):
    health = quote_health(row, session)
    if health != 'verified':
        return health
    # A cached midday bar cannot certify a failed close refresh.
    try:
        stamp = datetime.fromisoformat(str(row.get('updated_at') or '').replace('Z', '+00:00'))
        if stamp.tzinfo is None or stamp < since:
            return 'session_not_refreshed'
    except (KeyError, TypeError, ValueError):
        return 'refresh_timestamp_missing'
    return 'verified'


def verify_daily_prices(client, result, session, since, *, fallback=True):
    outcomes = result['results']
    symbols = list(dict.fromkeys(key.rsplit('.', 1)[0] for key in outcomes))
    rows = _read(client, symbols, session)
    # Preserve the caller contract, but do not spend EODHD quota or repeat
    # the entire refresh here. Missing bars remain eligible for the existing
    # targeted recovery phase; they cannot certify a current-session price.
    alternate = {}
    verified = 0
    for ticker, original in outcomes.items():
        symbol = ticker.rsplit('.', 1)[0]
        reason = _health(rows.get(symbol), session, since)
        if reason == 'verified' and original.get('success') is not True:
            reason = 'current_session_source_unconfirmed'
        ok = reason == 'verified'
        verified += int(ok)
        source_message = alternate.get(symbol)
        # A genuine no-bar answer is terminal for this phase, not a claim of
        # delisting. Revisit next scheduled phase; don't replay 0/N immediately.
        retryable = not ok
        outcomes[ticker] = {**original, 'success': ok,
                            'provider_success': original['success'],
                            'reason': reason, 'retryable': retryable,
                            'alternate': source_message,
                            'price_date': (rows.get(symbol) or {}).get('date'),
                            'refreshed_at': (rows.get(symbol) or {}).get('updated_at')}
    result['provider_success'] = result['success']
    result['success'] = verified
    result['coverage'] = {'scope': 'exchange', 'success': verified, 'total': len(outcomes),
                          'session': session, 'verified_after': since.isoformat(),
                          'alternate_attempted': len(alternate),
                          'alternate_recovered': []}
    result['verified_quotes'] = {ticker.rsplit('.', 1)[0]: outcome['refreshed_at']
                                 for ticker, outcome in outcomes.items() if outcome['success']}
    result['failure_details'] = {ticker: outcome for ticker, outcome in outcomes.items()
                                 if not outcome['success']}
    # Failed verification must not leave a quote eligible for an intraday entry.
    result['observed_quotes'] = {symbol: quote for symbol, quote in result.get('observed_quotes', {}).items()
                                 if any(key.rsplit('.', 1)[0] == symbol and value['success']
                                        for key, value in outcomes.items())}
    return result
