from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from api.tradingview_integration import _emit_observed_quote
from api.smart_sync import SmartSync


def test_quote_observation_requires_actual_current_positive_bar():
    today = datetime.now(ZoneInfo('Africa/Cairo')).date().isoformat()
    collected = []
    frame = pd.DataFrame([{'ts': today, 'close': 12.5, 'volume': 400}])
    _emit_observed_quote(frame, today, collected.append, 'fixture')
    assert len(collected) == 1
    assert collected[0]['price'] == 12.5
    assert collected[0]['verified'] is True
    assert datetime.fromisoformat(collected[0]['observed_at']).tzinfo is not None
    for value in (0, -10, float('nan')):
        _emit_observed_quote(frame.assign(volume=value), today, collected.append, 'fixture')
    yesterday = (datetime.now(ZoneInfo('Africa/Cairo')).date() - timedelta(days=1)).isoformat()
    _emit_observed_quote(frame, yesterday, collected.append, 'fixture')
    _emit_observed_quote(frame.assign(ts=yesterday), today, collected.append, 'fixture')
    _emit_observed_quote(frame.assign(close=float('inf')), today, collected.append, 'fixture')
    assert len(collected) == 1


def test_failed_sync_cannot_publish_collected_quote(monkeypatch):
    syncer = SmartSync(throttle_delay=0)
    def sync(symbol, **kwargs):
        kwargs['on_observed_quote']({'price': 15, 'verified': True})
        return symbol != 'BAD.EGX', 'fixture'
    monkeypatch.setattr(syncer, 'sync_symbol_prices', sync)
    result = syncer.sync_exchange_prices('EGX', ['GOOD.EGX', 'BAD.EGX'], refresh_latest=True)
    assert result['observed_quotes'] == {'GOOD': {'price': 15, 'verified': True}}


def test_retained_history_does_not_become_new_observation(monkeypatch):
    syncer = SmartSync(throttle_delay=0)
    def sync(symbol, **kwargs):
        assert 'on_observed_quote' not in kwargs
        return True, 'history already present'
    monkeypatch.setattr(syncer, 'sync_symbol_prices', sync)
    assert syncer.sync_exchange_prices('EGX', ['A.EGX'])['observed_quotes'] == {}


def test_observation_reports_data_delay_only_for_intraday_bars():
    today = datetime.now(ZoneInfo('Africa/Cairo')).date().isoformat()
    intraday = []

    def _emit(ts):
        frame = pd.DataFrame([{'ts': ts, 'close': 12.5, 'volume': 400}])
        _emit_observed_quote(frame, today, intraday.append, 'fixture')

    # Daily bar (stamped at midnight) has no real trade time -> delay stays unknown.
    _emit(today)
    assert intraday[-1]['data_delay_seconds'] is None
    assert intraday[-1]['price_as_of'] is None

    # Intraday bar keeps its own timestamp so the delay is measurable and disclosed.
    _emit(f"{today} 00:05:00")
    assert isinstance(intraday[-1]['data_delay_seconds'], int)
    assert intraday[-1]['data_delay_seconds'] >= 0
    assert intraday[-1]['price_as_of'].endswith("+00:00")


def test_verified_intraday_quote_publishes_max_entry_and_delay():
    from api.short_swings_engine import _verified_intraday_quote

    now = datetime(2026, 12, 9, 11, 30, tzinfo=ZoneInfo('Africa/Cairo'))
    quote = {
        'verified': True,
        'price': 20.0,
        'volume': 10_000,
        'date': now.date().isoformat(),
        'observed_at': (now.replace(minute=29)).isoformat(),
        'data_delay_seconds': 870,
        'price_as_of': '2026-12-09T09:15:00+00:00',
    }
    result = _verified_intraday_quote(quote, now)
    assert result['entry_price'] == 20.0
    assert result['data_delay_seconds'] == 870
    assert result['price_as_of'] == '2026-12-09T09:15:00+00:00'
    assert result['max_entry_price'] == pytest.approx(20.1)

    # Missing provider metadata falls back to the documented 15-minute delay.
    fallback = _verified_intraday_quote({**quote, 'data_delay_seconds': None, 'price_as_of': None}, now)
    assert fallback['data_delay_seconds'] == 900
    assert fallback['price_as_of'] is None

