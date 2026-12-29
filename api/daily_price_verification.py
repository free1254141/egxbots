"""Verify session bars after the TradingView refresh; fail closed on missing prices."""
from datetime import datetime, timezone
from math import isfinite, isclose

from api.recommendation_freshness import quote_health


def _read(client, symbols, session):
    rows = []
    # Every request is bounded below PostgREST's row cap.
    for offset in range(0, len(symbols), 100):
        batch = symbols[offset:offset + 100]
        response = (client.table('stock_prices')
                    .select('symbol,exchange,date,open,high,low,close,volume,updated_at')
                    .eq('exchange', 'EGX').eq('date', session)
                    .in_('symbol', batch).limit(len(batch)).execute())
        rows.extend(response.data or [])
    verified, conflicts = {}, set()
    for row in rows:
        symbol = row.get("symbol")
        if symbol not in symbols or row.get("exchange") != "EGX" or row.get("date") != session:
            continue
        if symbol in verified and verified[symbol] != row:
            conflicts.add(symbol)
        verified[symbol] = row
    return {symbol: row for symbol,row in verified.items() if symbol not in conflicts}


def _health(row, symbol, session, since, now):
    if row and (row.get("symbol") != symbol or row.get("exchange") != "EGX"):
        return 'mismatched_quote_identity'
    if row and (row.get("volume") is None or type(row.get("volume")) is bool):
        return 'invalid_volume'
    health = quote_health(row, session)
    if health != 'verified':
        return health
    # A cached midday bar cannot certify a failed close refresh.
    try:
        stamp = datetime.fromisoformat(str(row.get('updated_at') or '').replace('Z', '+00:00'))
        if stamp.tzinfo is None or stamp < since:
            return 'session_not_refreshed'
        if stamp > now:
            return 'future_refresh_timestamp'
    except (KeyError, TypeError, ValueError):
        return 'refresh_timestamp_missing'
    return 'verified'


def _egx_symbol(ticker):
    if not isinstance(ticker, str):
        return None
    symbol, sep, exchange = ticker.rpartition('.')
    return symbol if sep and exchange == 'EGX' and symbol and '.' not in symbol else None


def _observed_matches(quote, row, session, since, now):
    # Capture time is an actual receipt, not provider exchange event time.
    # Do not upgrade market_timestamp_verified or derive a source timestamp.
    if not isinstance(quote,dict) or not row or quote.get('date') != session or quote.get('verified') is not True:
        return False
    try:
        stamp = datetime.fromisoformat(str(quote.get('observed_at') or '').replace('Z','+00:00'))
        if type(quote['price']) is bool or type(quote['volume']) is bool:
            return False
        price,vol=float(quote['price']),float(quote['volume'])
        return (stamp.tzinfo is not None and since <= stamp <= now
                and isfinite(price) and price>0 and isfinite(vol) and vol>0
                and isclose(price,float(row['close']),rel_tol=0.0,abs_tol=.00005)
                and isclose(vol,float(row['volume']),rel_tol=0.0,abs_tol=.5))
    except (TypeError,ValueError,KeyError,OverflowError):
        return False


def verify_daily_prices(client, result, session, since, *, fallback=True, expected_tickers=None, now=None):
    supplied = result.get('results')
    supplied = supplied if isinstance(supplied,dict) else {}
    requested = list(dict.fromkeys(expected_tickers if expected_tickers is not None else supplied))
    outcomes = {ticker: supplied[ticker] if isinstance(supplied.get(ticker),dict)
                else {'success':False,'message':'Expected ticker result missing'} for ticker in requested}
    # Provider partial/malformed output never controls the exchange denominator.
    symbols = list(dict.fromkeys(symbol for ticker in requested if (symbol:=_egx_symbol(ticker))))
    rows = _read(client, symbols, session)
    now = now or datetime.now(timezone.utc)
    if since.utcoffset() is None or now.utcoffset() is None:
        raise ValueError('Expected timezone-aware verification clock')
    result['results'] = outcomes
    # Preserve the caller contract, but do not spend EODHD quota or repeat
    # the entire refresh here. Missing bars remain eligible for the existing
    # targeted recovery phase; they cannot certify a current-session price.
    alternate = {}
    verified = 0
    for ticker, original in outcomes.items():
        symbol = _egx_symbol(ticker)
        reason = _health(rows.get(symbol), symbol, session, since, now) if symbol else 'mismatched_quote_identity'
        if reason == 'verified' and original.get('success') is not True:
            reason = 'current_session_source_unconfirmed'
        ok = reason == 'verified'
        verified += int(ok)
        source_message = alternate.get(symbol)
        # A genuine no-bar answer is terminal for this phase, not a claim of
        # delisting. Revisit next scheduled phase; don't replay 0/N immediately.
        retryable = not ok
        outcomes[ticker] = {**original, 'success': ok,
                            'provider_success': original.get('success') is True,
                            'reason': reason, 'retryable': retryable,
                            'alternate': source_message,
                            'price_date': (rows.get(symbol) or {}).get('date'),
                            'refreshed_at': (rows.get(symbol) or {}).get('updated_at')}
    result['provider_success'] = sum(out.get('provider_success') is True for out in outcomes.values())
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
    observed = result.get('observed_quotes')
    observed = observed if isinstance(observed,dict) else {}
    result['observed_quotes'] = {symbol: quote for symbol, quote in observed.items()
                                 if symbol in result['verified_quotes']
                                 and _observed_matches(quote, rows.get(symbol), session, since, now)}
    return result
