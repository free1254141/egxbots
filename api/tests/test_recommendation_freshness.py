from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock
import threading

import pytest

from api import recommendation_freshness as freshness


SESSION = "2026-12-28"
PREVIOUS = "2026-12-27"
CACHED_INTRADAY = "2026-12-28T10:01:00+00:00"
STARTED = "2026-12-28T13:00:00+00:00"
REFRESHED = "2026-12-28T13:01:00+00:00"


def bar(symbol="A", day=SESSION, volume=10, updated_at=REFRESHED, exchange="EGX"):
    return dict(symbol=symbol, exchange=exchange, date=day, open=10, high=12, low=9,
                close=11, volume=volume, updated_at=updated_at)


def table(rows):
    q = Mock()
    q.select.return_value = q
    q.eq.return_value = q
    q.in_.return_value = q
    q.limit.return_value = q
    q.execute.return_value = SimpleNamespace(data=rows)
    return q


@pytest.fixture
def clock(monkeypatch):
    class StableClock(datetime):
        moment = datetime.fromisoformat(STARTED)
        @classmethod
        def now(cls, tz=None):
            return cls.moment.astimezone(tz) if tz else cls.moment.replace(tzinfo=None)
    monkeypatch.setattr(freshness, "datetime", StableClock)
    return StableClock


def test_current_valid_bar_and_no_trade_are_distinguished():
    assert freshness.quote_health(bar(), SESSION) == "verified"
    assert freshness.quote_health(bar(day=PREVIOUS), SESSION) == "missing_current_session"
    assert freshness.quote_health(bar(volume=0), SESSION, require_trading=True) == "no_trading_volume"
    assert freshness.quote_health(bar(volume=0), SESSION) == "verified"
    assert freshness.quote_health({**bar(), "close": 100}, SESSION) == "invalid_current_ohlc"


def test_new_candidates_require_current_egx_exact_close_receipt_and_indicator_price(monkeypatch, tmp_path, clock):
    clock.moment = datetime.fromisoformat(REFRESHED)
    symbols = ("A", "B", "MISSING", "STALE", "WRONG", "MISMATCH")
    listed = [dict(Code=s, Name=s) for s in symbols] + [
        dict(Code=f"TEST{i:03}", Name=f"Inventory-only test {i}") for i in range(100)
    ]
    inventory = dict(metadata={"source":"EODHD","count":len(listed),
                    "fetched_at":"2026-12-27T00:05:00+00:00","week_start":"2026-12-27"}, rows=listed)
    market_cache = table([{"payload": inventory}])
    market_quotes = table([
        bar("A"), bar("B", volume=0), bar("STALE", updated_at=CACHED_INTRADAY),
        bar("WRONG", exchange="TADAWUL"), bar("MISMATCH"),
    ])
    funds = table([])
    client=SimpleNamespace(table=lambda t:{"market_cache":market_cache,"stock_prices":market_quotes,
                                         "stock_fundamentals":funds}[t])
    # Exercise the real durable restore, normalized listing and exact row read.
    monkeypatch.setattr("api.symbols_local._default_symbols_dir", lambda: str(tmp_path))
    monkeypatch.setattr("api.trade_liquidity.candidate_liquidity", lambda *args: {
        s: {"eligible":True} for s in symbols
    })
    rows=[{"symbol":s,"date":SESSION,"last_close":11 if s!="MISMATCH" else 11.01} for s in symbols]
    receipts={s:REFRESHED for s in symbols if s!="MISSING"}
    accepted,rejected=freshness.eligible_candidates(client,rows,SESSION,verified_quotes=receipts)
    assert (tmp_path/"Egypt_all_symbols.json").exists()
    assert [r["symbol"] for r in accepted]==["A"]
    assert {r["symbol"]:r["reason"] for r in rejected}=={
        "B":"no_trading_volume","MISSING":"missing_current_session",
        "STALE":"awaiting_verified_session_price","WRONG":"mismatched_quote_identity",
        "MISMATCH":"candidate_price_not_verified",
    }
    without_receipt,_=freshness.eligible_candidates(client,rows,SESSION,verified_quotes={})
    assert without_receipt==[]


@pytest.fixture
def ledger(monkeypatch):
    states={}
    claims=[]
    lock=threading.Lock()
    def read(client,key):
        with lock:
            return states.get(key)
    def write(client,key,payload,expected):
        with lock:
            if states.get(key)!=expected:
                return None
            new={"payload":dict(payload)}
            states[key]=new
            if expected is None:
                claims.append(key)
            return new
    monkeypatch.setattr(freshness,"read_checkpoint",read)
    monkeypatch.setattr(freshness,"replace_checkpoint",write)
    return states,claims


def test_critical_lane_runs_parallel_and_one_provider_call_per_exact_session_version(monkeypatch, clock, ledger):
    states,claims=ledger
    client=SimpleNamespace(table=lambda _:table([{"symbol":"A"},{"symbol":"B"}]))
    repaired=set()
    calls=[]
    lock=threading.Lock()
    released=threading.Event()
    both_started=threading.Event()
    def quotes(_,syms,session):
        assert session==SESSION
        with lock:
            return {s:bar(s) for s in syms if s in repaired}
    monkeypatch.setattr(freshness,"_current_quotes",quotes)
    def fetch(symbol,**kwargs):
        assert kwargs==dict(max_days=150,refresh_latest=True)
        with lock:
            calls.append(symbol)
            if len(calls)==2:both_started.set()
        assert released.wait(5)
        with lock:
            repaired.add(symbol.split(".")[0])
        return True,"saved actual refreshed row"
    monkeypatch.setattr("api.tradingview_integration.fetch_tradingview_prices",fetch)
    lane=freshness.CriticalPriceLane(client,"job",SESSION)
    try:
        assert both_started.wait(3)
        assert len(repaired)==0
        clock.moment=datetime.fromisoformat(REFRESHED)
    finally:
        released.set()
    result=lane.finish()
    assert sorted(calls)==["A.EGX","B.EGX"]
    assert result["A"]["verified"] is True and result["B"]["verified"] is True
    assert lane.verified_quotes=={"A":REFRESHED,"B":REFRESHED}
    assert len(claims)==2 and len(states)==2
    again=freshness.CriticalPriceLane(client,"job",SESSION).finish()
    assert {s:row["verified"] for s,row in again.items()}=={"A":True,"B":True}
    assert not any(row["fetched"] for row in again.values())
    assert sorted(calls)==["A.EGX","B.EGX"]


def _single_lane(monkeypatch, clock, row, provider_result):
    client=SimpleNamespace(table=lambda _:table([{"symbol":"A"}]))
    calls=[]
    monkeypatch.setattr(freshness,"_current_quotes",lambda *args: {"A":row} if row else {})
    def fetch(symbol,**kw):
        calls.append(symbol)
        clock.moment=datetime.fromisoformat(REFRESHED)
        return provider_result
    monkeypatch.setattr("api.tradingview_integration.fetch_tradingview_prices",fetch)
    out=freshness.CriticalPriceLane(client,"job",SESSION,["A.EGX"])
    result=out.finish()["A"]
    assert calls==["A.EGX"]
    assert result["updated_at"] is None and out.verified_quotes=={} and out.unverified_symbols==["A"]
    return result


def test_provider_success_with_old_session_bar_never_confirms_freshness(monkeypatch, clock, ledger):
    result=_single_lane(monkeypatch,clock,bar(day=PREVIOUS),(True,"saved old bars"))
    assert result["verified"] is False and result["reason"]=="missing_current_session"


def test_eodhd_is_inventory_only_even_if_configured_and_price_refresh_fails(monkeypatch, clock, ledger):
    monkeypatch.setenv("EODHD_API_KEY","offline-fixture-not-a-real-key")
    eodhd_http=Mock(side_effect=AssertionError("Pricing must not try EODHD"))
    monkeypatch.setattr("requests.get",eodhd_http)
    result=_single_lane(monkeypatch,clock,None,(False,"trading provider unavailable"))
    assert result["verified"] is False
    assert "EODHD fallback disabled (inventory only)" in result["provider_message"]
    eodhd_http.assert_not_called()


def test_failed_close_refresh_cannot_reuse_cached_midday_quote(monkeypatch, clock, ledger):
    result=_single_lane(monkeypatch,clock,bar(updated_at=CACHED_INTRADAY),(False,"No current session bar"))
    assert result["verified"] is False and result["reason"]=="current_session_source_unconfirmed"


def test_provider_success_without_a_new_row_version_also_rejects_cached_midday(monkeypatch, clock, ledger):
    result=_single_lane(monkeypatch,clock,bar(updated_at=CACHED_INTRADAY),(True,"provider returned success"))
    assert result["verified"] is False and result["reason"]=="session_not_refreshed"


def test_future_or_wrong_exchange_version_never_creates_a_valid_close_receipt(monkeypatch, clock, ledger):
    for invalid,expected in (
        (bar(updated_at="2026-12-28T15:00:00+00:00"),"awaiting_verified_session_price"),
        (bar(exchange="TADAWUL"),"mismatched_quote_identity"),
    ):
        # Give each fixture a fresh checkpoint key/client.
        states,claims=ledger
        states.clear()
        claims.clear()
        clock.moment=datetime.fromisoformat(STARTED)
        result=_single_lane(monkeypatch,clock,invalid,(True,"provider returned success"))
        assert result["verified"] is False and result["reason"]==expected
