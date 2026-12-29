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


def _provider_timestamped_quote():
    now = datetime(2026, 12, 9, 11, 30, tzinfo=ZoneInfo("Africa/Cairo"))
    return now, {
        "verified": True,
        "market_timestamp_verified": True,
        "price": 20.0,
        "volume": 10000,
        "date": now.date().isoformat(),
        "observed_at": now.replace(minute=29, second=30).isoformat(),
        "data_delay_seconds": 870,
        "price_as_of": "2026-12-09T09:15:00+00:00",
    }


def test_verified_intraday_quote_publishes_max_entry_and_delay():
    from api.short_swings_engine import _verified_intraday_quote
    now,quote=_provider_timestamped_quote()
    result=_verified_intraday_quote(quote,now)
    assert result["entry_price"]==20.0
    assert result["data_delay_seconds"]==870
    assert result["price_as_of"]=="2026-12-09T09:15:00+00:00"
    assert result["max_entry_price"]==pytest.approx(20.1)

    # A presentation delay fallback is not a market timestamp fallback.
    declared=_verified_intraday_quote({**quote,"data_delay_seconds":None},now)
    assert declared["data_delay_seconds"]==900
    assert declared["price_as_of"]==quote["price_as_of"]
    assert _verified_intraday_quote({**quote,"price_as_of":None},now) is None
    assert _verified_intraday_quote({**quote,"market_timestamp_verified":False},now) is None


@pytest.mark.parametrize("overrides",[
    {"verified":False},
    {"market_timestamp_verified":None},
    {"price_as_of":"2026-12-09T09:10:00"},
    {"price_as_of":"2026-12-08T09:15:00+00:00"},
    {"price_as_of":"2026-12-09T09:00:00+00:00"},
    {"price_as_of":"2026-12-09T09:29:45+00:00"},
    {"observed_at":"2026-12-09T09:14:59+00:00"},
    {"observed_at":"2026-12-09T09:31:00+00:00"},
    {"data_delay_seconds":-1},
    {"data_delay_seconds":1201},
    {"date":"2026-12-08"},
    {"volume":0},
])
def test_intraday_quote_rejects_unverified_or_inconsistent_evidence(overrides):
    from api.short_swings_engine import _verified_intraday_quote
    now,quote=_provider_timestamped_quote()
    assert _verified_intraday_quote({**quote,**overrides},now) is None


def test_current_session_or_eod_receipt_is_not_tradingview_last_trade():
    from api.short_swings_engine import _verified_intraday_quote
    from unittest.mock import patch
    now,quote=_provider_timestamped_quote()
    class FixedClock(datetime):
        @classmethod
        def now(cls,tz=None):
            return now.astimezone(tz) if tz else now.replace(tzinfo=None)
    session=now.date().isoformat()
    collected=[]
    bar=pd.DataFrame([{"ts":f"{session} 09:15:00","close":20.0,"volume":10000}])
    with patch("datetime.datetime",FixedClock):
        _emit_observed_quote(bar,session,collected.append,"tradingview")
    # The SmartSync bar path cannot certify a provider last-trade timestamp.
    assert len(collected)==1
    assert collected[0]["market_timestamp_verified"] is False
    assert collected[0]["price_as_of"]==quote["price_as_of"]
    assert _verified_intraday_quote(collected[0],now) is None
    assert _verified_intraday_quote(quote,now.replace(hour=14,minute=30)) is None
