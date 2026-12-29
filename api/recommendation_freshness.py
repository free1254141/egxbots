"""Current-session eligibility and a bounded parallel lane for open recommendations."""
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date, datetime, timedelta, timezone
from math import isfinite, isclose
import json
from pathlib import Path
from zoneinfo import ZoneInfo
from api.daily_recovery_state import read_checkpoint, replace_checkpoint


def expected_session():
    from api.egx_trading_calendar import is_egx_session
    day = datetime.now(ZoneInfo('Africa/Cairo')).date()
    while not is_egx_session(day):
        day -= timedelta(days=1)
    return day.isoformat()


def quote_health(row, session, *, require_trading=False):
    if not row or str(row.get('date') or '')[:10] != session:
        return 'missing_current_session'
    try:
        opening, high, low, close = [float(row[k]) for k in ('open', 'high', 'low', 'close')]
        volume = float(row.get('volume') or 0)
        if not all(isfinite(v) and v > 0 for v in (opening, high, low, close)) or not low <= min(opening, close) <= max(opening, close) <= high:
            return 'invalid_current_ohlc'
        if not isfinite(volume) or volume < 0:
            return 'invalid_volume'
        if require_trading and volume == 0:
            return 'no_trading_volume'
    except (TypeError, ValueError, KeyError):
        return 'invalid_current_ohlc'
    return 'verified'


def current_indicator_symbols(records, expected_symbols, session, verified_quotes=None):
    expected=set(expected_symbols)
    if verified_quotes is not None:
        expected &= set(verified_quotes)
    return {row['symbol'] for row in records if isinstance(row,dict)
            and row.get('symbol') in expected and row.get('exchange')=='EGX'
            and row.get('date')==session}


def is_nontrading_quote(row):
    """Recognize a provider's flat, valid quote; never invent a session bar."""
    try:
        prices = [float(row[k]) for k in ('open', 'high', 'low', 'close')]
        return float(row.get('volume')) == 0 and all(isfinite(p) and p > 0 for p in prices) and len(set(prices)) == 1
    except (TypeError, ValueError, KeyError):
        return False


def _stamp(value):
    try:
        stamp = datetime.fromisoformat(str(value or '').replace('Z', '+00:00'))
        return stamp.astimezone(timezone.utc) if stamp.tzinfo is not None else None
    except (TypeError, ValueError):
        return None


def _session_close(session):
    from api.egx_trading_calendar import EGX_SESSION_CLOSE
    return datetime.combine(date.fromisoformat(session), EGX_SESSION_CLOSE, ZoneInfo('Africa/Cairo'))


def close_quote_health(row, symbol, session, verified_quotes, *, require_trading=False):
    # Evidence binds an exact readback (symbol, exchange, session, row version).
    # A missing or failed sync must never become success by omission.
    health = quote_health(row, session, require_trading=require_trading)
    if health != 'verified':
        return health
    if row.get('symbol') != symbol or row.get('exchange') != 'EGX':
        return 'mismatched_quote_identity'
    saved = _stamp((verified_quotes or {}).get(symbol))
    stamp = _stamp(row.get('updated_at'))
    if not saved or stamp != saved or not _session_close(session) <= stamp <= datetime.now(timezone.utc):
        return 'awaiting_verified_session_price'
    return 'verified'


def evidence_from_steps(steps):
    from api.daily_job_outcome import effective_daily_steps
    evidence = {}
    stages = [step for step in effective_daily_steps(steps)
              if step.get('step') in {'sync_prices', 'critical_recommendation_prices'}]
    for step in sorted(stages, key=lambda step: step.get('sequence') or 0):
        for symbol in step.get('failed_symbols') or ():
            evidence.pop(symbol.split('.')[0], None)
        evidence.update(step.get('verified_quotes') or {})
    return evidence



def load_current_close_quote_evidence(client, session=None):
    """Read only the persisted latest close job for the requested EGX session.

    Missing, malformed, pre-close or future evidence never authorizes a quote.
    Each downstream consumer still verifies exact identity and row timestamp.
    """
    if client is None:
        return {}
    session = session or expected_session()
    try:
        close = _session_close(session)
        if datetime.now(timezone.utc) < close:
            return {}
        start = close.replace(hour=0, minute=0, second=0, microsecond=0)
        result = (client.table('daily_job_runs').select('steps')
                  .eq('job_type', 'daily_bot')
                  .gte('started_at', start.astimezone(timezone.utc).isoformat())
                  .lt('started_at', (start + timedelta(days=1)).astimezone(timezone.utc).isoformat())
                  .order('started_at', desc=True).limit(1).execute())
        rows = result.data or []
        steps = (rows[0].get('steps') or []) if rows else []
        steps = json.loads(steps) if isinstance(steps, str) else steps
        evidence = evidence_from_steps(steps)
        now = datetime.now(timezone.utc)
        return {symbol: value for symbol, value in evidence.items()
                if _stamp(value) and close <= _stamp(value) <= now}
    except Exception:
        return {}

def _current_quotes(client, symbols, session):
    if not symbols:
        return {}
    rows = (client.table('stock_prices').select('symbol,exchange,date,open,high,low,close,volume,updated_at')
            .eq('exchange', 'EGX').eq('date', session).in_('symbol', list(symbols)).limit(500).execute()).data or []
    return {r['symbol']: r for r in rows}


def candidate_close_health(row, quote, session, verified_quotes):
    symbol = str(row.get('symbol') or '').split('.')[0].upper()
    raw_symbol = str(row.get('symbol') or '')
    exchange = str(row.get('exchange') or 'EGX').upper()
    if exchange != 'EGX' or ('.' in raw_symbol and raw_symbol.rsplit('.', 1)[-1].upper() != 'EGX'):
        return 'mismatched_quote_identity'
    reason = close_quote_health(quote, symbol, session, verified_quotes, require_trading=True)
    if reason != 'verified':
        return reason
    if str(row.get('date') or '')[:10] != session:
        return 'stale_indicator_snapshot'
    try:
        if not isclose(float(row['last_close']), float(quote['close']), rel_tol=0.0, abs_tol=0.00005):
            return 'candidate_price_not_verified'
    except (KeyError, TypeError, ValueError):
        return 'candidate_price_not_verified'
    return 'verified'


def eligible_candidates(client, candidates, session, *, verified_quotes=None):
    from api.symbols_local import _find_latest_file, _default_symbols_dir
    from api.egx_inventory import restore_inventory
    restore_inventory(_default_symbols_dir(), client)
    path=_find_latest_file('Egypt_all_symbols')
    inventory=json.loads(Path(path).read_text(encoding='utf-8')) if path else []
    listed={r['Symbol'] for r in inventory if r.get('InventorySource')=='EODHD'}
    if not listed:
        raise RuntimeError('Validated EODHD inventory unavailable')
    symbols = list(dict.fromkeys(str(r.get('symbol') or '').split('.')[0].upper() for r in candidates))
    quotes = _current_quotes(client, symbols, session)
    funds = (client.table('stock_fundamentals').select('symbol,data').eq('exchange', 'EGX')
             .in_('symbol', symbols).limit(500).execute()).data or [] if symbols else []
    funds = {r['symbol']: r.get('data') or {} for r in funds}
    from api.trade_liquidity import candidate_liquidity
    liquidity = candidate_liquidity(client, symbols, session) if symbols else {}
    accepted, rejected = [], []
    for row in candidates:
        symbol = str(row.get('symbol') or '').split('.')[0].upper()
        reason = candidate_close_health(row, quotes.get(symbol), session, verified_quotes)
        fund = funds.get(symbol, {})
        if fund.get('isListed') is False or str(fund.get('listingStatus', '')).lower() in {'delisted', 'suspended'}:
            reason = 'listing_not_eligible'
        if symbol not in listed:
            reason = 'not_in_current_eodhd_inventory'
        if reason == 'verified' and not liquidity[symbol]['eligible']:
            reason = 'liquidity_' + liquidity[symbol]['reason']
        if reason == 'verified':
            row = {**row, 'entry_liquidity': liquidity[symbol]}
        (accepted if reason == 'verified' else rejected).append(row if reason == 'verified' else {
            'symbol': symbol, 'reason': reason, 'entry_liquidity': liquidity.get(symbol)})
    return accepted, rejected


class CriticalPriceLane:
    def __init__(self, client, job_id, session, failed_symbols=None, *, verified_quotes=None, require_close=True):
        self.client, self.session, self.require_close = client, session, require_close
        rows = (client.table('scan_results').select('symbol,exchange').eq('status', 'open')
                .eq('is_public', True).eq('exchange', 'EGX').limit(100).execute()).data or []
        symbols = sorted({r['symbol'] for r in rows})
        quotes = _current_quotes(client, symbols, session)
        self.results, self.futures = {}, {}
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='critical-quotes')
        failed = {s.split('.')[0] for s in (failed_symbols or [])}
        for symbol in symbols:
            row = quotes.get(symbol)
            accepted = (close_quote_health(row, symbol, session, verified_quotes) if require_close
                        else quote_health(row, session))
            if accepted == 'verified' and symbol not in failed:
                self.results[symbol] = {'verified': True, 'fetched': False, 'updated_at': row.get('updated_at')}
            else:
                self.futures[symbol] = self.pool.submit(self._repair, symbol, job_id)

    def _repair(self, symbol, job_id):
        key = f'daily_critical_quote_{job_id}_{symbol}'
        try:
            existing = read_checkpoint(self.client, key)
            if existing:
                completed = existing.get('payload') or {}
                stamp = completed.get('updated_at')
                if self.require_close and completed.get('status') == 'verified' and stamp:
                    row = _current_quotes(self.client, [symbol], self.session).get(symbol)
                    if close_quote_health(row, symbol, self.session, {symbol: stamp}) == 'verified':
                        return {'verified': True, 'fetched': False, 'updated_at': stamp}
                return {'verified': False, 'fetched': False, 'reason': 'attempt_already_claimed'}
            claim = replace_checkpoint(self.client, key, {'status': 'running', 'attempts': 1}, None)
            if not claim:
                return {'verified': False, 'fetched': False, 'reason': 'claim_unavailable'}
            from api.tradingview_integration import fetch_tradingview_prices
            # Exactly one provider attempt, including its bounded Yahoo fallback.
            started = datetime.now(timezone.utc)
            ok, message = fetch_tradingview_prices(f'{symbol}.EGX', max_days=150, refresh_latest=True)
            row = _current_quotes(self.client, [symbol], self.session).get(symbol)
            stamp = _stamp((row or {}).get('updated_at'))
            reason = quote_health(row, self.session)
            if reason == 'verified':
                if not ok:
                    reason = 'current_session_source_unconfirmed'
                elif not stamp or stamp < started:
                    reason = 'session_not_refreshed'
                elif self.require_close:
                    reason = close_quote_health(row, symbol, self.session, {symbol: row.get('updated_at')})
            if reason != 'verified':
                message = f'{message}; EGX EODHD fallback disabled (inventory only)'
            result = {'verified': reason == 'verified', 'fetched': bool(ok), 'reason': reason,
                      'provider_message': str(message)[:500],
                      'updated_at': row.get('updated_at') if reason == 'verified' else None}
            replace_checkpoint(self.client, key, {'status': 'verified' if result['verified'] else 'unverified',
                                                  'attempts': 1, **result}, claim)
            print(f'[CRITICAL-QUOTES] {symbol}: {reason}; provider_success={ok}')
            return result
        except Exception as error:
            return {'verified': False, 'fetched': False, 'reason': type(error).__name__}

    def finish(self):
        # Runs in parallel with indicators/news/scans; it never blocks their start.
        wait(self.futures.values())
        for symbol, future in self.futures.items():
            self.results[symbol] = future.result()
        self.pool.shutdown(wait=False)
        return self.results

    @property
    def verified_quotes(self):
        results = dict(self.results)
        results.update((symbol, future.result()) for symbol, future in self.futures.items() if future.done())
        return {symbol: result['updated_at'] for symbol, result in results.items()
                if result['verified'] and result.get('updated_at')}

    @property
    def unverified_symbols(self):
        return [symbol for symbol,future in self.futures.items()
                if not future.done() or not future.result()['verified']]
