"""Regression tests for the 2026-12-13 Saudi intraday scanner upgrade.

Verifies:
- Saudi scheduler runs every 5 minutes (300s) with 240s cooldown parity with EGX;
- Bayesian intraday volume pacing on live TradingView KSA overlays (early warmup, mid-session pacing, late raw);
- Live TradingView KSA overlay unblocks morning entries when DB indicators are from prior session,
  skips redundant Yahoo price sync, drops unmatched stale rows, and marks delivered VIP signals accurately.
"""
from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from api import saudi_scanner_alerts_engine as ssae
from api import scanner_alerts_scheduler as sched
from api.tests.test_saudi_daily_pipeline import _FakeSaudiSupabase

SAUDI_TZ = ZoneInfo("Asia/Riyadh")


def test_saudi_scheduler_runs_every_five_minutes():
    assert sched.SAUDI_SCAN_INTERVAL_SECONDS == 300
    assert sched.SAUDI_SCAN_COOLDOWN_SECONDS == 240


def test_saudi_live_overlay_intraday_volume_pacing_early_and_late_session():
    base_universe = {
        "1120": {
            "symbol": "1120",
            "close": 90.0,
            "open": 90.0,
            "high": 90.0,
            "low": 90.0,
            "change_pct": 0.0,
            "volume": 100_000.0,
            "vol_sma20": 1_000_000.0,
            "r_vol": 0.1,
            "rsi_14": 55.0,
            "ema_20": 88.0,
            "ema_50": 85.0,
            "bb_upper": 94.0,
        },
        "THIN": {
            "symbol": "THIN",
            "close": 20.0,
            "open": 20.0,
            "high": 20.0,
            "low": 20.0,
            "change_pct": 0.0,
            "volume": 10_000.0,
            "vol_sma20": 200_000.0,
            "r_vol": 0.05,
            "rsi_14": 54.0,
            "ema_20": 19.5,
            "ema_50": 19.0,
            "bb_upper": 21.0,
        },
    }
    live_snap = {
        "1120": {
            "close": 93.0,
            "open": 90.2,
            "high": 93.2,
            "low": 90.0,
            "change_pct": 3.33,
            "volume": 500_000.0,
            "rsi_14": 60.0,
        },
        "THIN": {
            "close": 20.8,
            "open": 20.0,
            "high": 20.9,
            "low": 20.0,
            "change_pct": 4.0,
            "volume": 10_000.0,
            "rsi_14": 58.0,
        },
    }

    # 10:30 Riyadh (Tuesday 2026-12-08, 30m elapsed): liquid stock scales via Bayesian curve; thin stock stays raw
    merged_1030, matched = ssae._merge_live_saudi_snapshot_into_latest(
        base_universe,
        live_snap,
        riyadh_now=dt.datetime(2026, 12, 8, 10, 30, tzinfo=SAUDI_TZ),
        today_str="2026-12-08",
        is_trading_hours=True,
    )
    assert matched == 2
    assert merged_1030["1120"]["raw_r_vol"] == pytest.approx(0.5)
    assert merged_1030["1120"]["r_vol"] >= 2.0
    assert merged_1030["1120"]["r_vol_mode"] == "intraday_paced"
    assert merged_1030["1120"]["is_live_overlay"] is True

    assert merged_1030["THIN"]["raw_r_vol"] == pytest.approx(0.05)
    assert merged_1030["THIN"]["r_vol"] == pytest.approx(0.05)
    assert merged_1030["THIN"]["r_vol_mode"] == "eod"

    # 10:05 Riyadh (< 10m warmup): partial volume must NOT inflate
    merged_1005, _ = ssae._merge_live_saudi_snapshot_into_latest(
        base_universe,
        live_snap,
        riyadh_now=dt.datetime(2026, 12, 8, 10, 5, tzinfo=SAUDI_TZ),
        today_str="2026-12-08",
        is_trading_hours=True,
    )
    assert merged_1005["1120"]["r_vol"] == pytest.approx(0.5)
    assert merged_1005["1120"]["r_vol_mode"] == "eod"

    # 14:55 Riyadh (near close): uses exact raw r_vol
    late_snap = {"1120": {**live_snap["1120"], "volume": 1_500_000.0}}
    merged_1455, _ = ssae._merge_live_saudi_snapshot_into_latest(
        base_universe,
        late_snap,
        riyadh_now=dt.datetime(2026, 12, 8, 14, 55, tzinfo=SAUDI_TZ),
        today_str="2026-12-08",
        is_trading_hours=True,
    )
    assert merged_1455["1120"]["raw_r_vol"] == pytest.approx(1.5)
    assert merged_1455["1120"]["r_vol"] == pytest.approx(1.5)
    assert merged_1455["1120"]["r_vol_mode"] == "eod"


def test_saudi_execute_uses_live_overlay_to_unblock_morning_and_filter_stale_unmatched(monkeypatch):
    import api.saudi_price_sync as saudi_price_sync

    monkeypatch.setattr(
        ssae,
        "get_riyadh_now",
        lambda: {
            "now": dt.datetime(2026, 12, 8, 10, 30, tzinfo=SAUDI_TZ),
            "date_str": "2026-12-08",
            "time_str": "10:30",
            "is_trading_day": True,
            "is_trading_hours": True,
        },
    )
    sent_html = []
    monkeypatch.setattr(
        ssae,
        "_send_saudi_vip_html",
        lambda text, chat_id=None, dry_run=False: (sent_html.append(text) or {"ok": True, "message_id": 777}),
    )
    monkeypatch.setattr(
        saudi_price_sync,
        "sync_saudi_daily_prices",
        lambda **_kw: (_ for _ in ()).throw(AssertionError("should skip Yahoo fallback when live overlay covers market")),
    )
    monkeypatch.setattr(
        ssae,
        "_fetch_live_saudi_market_snapshot",
        lambda limit=450, meta=None: (
            meta.update(
                {
                    "provider": "tradingview_screener",
                    "update_mode": "delayed_streaming_900",
                    "data_delay_seconds": 900,
                    "price_as_of": "2026-12-08T07:15:00+00:00",
                }
            )
            or {
                "1120": {
                    "close": 93.0,
                    "open": 90.2,
                    "high": 93.2,
                    "low": 90.0,
                    "change_pct": 3.33,
                    "volume": 500_000.0,  # vol_sma20=1M => raw_r_vol=0.5 -> paced >=2.2x at 10:30 Riyadh; 46.5M SAR
                    "rsi_14": 60.0,
                    "ema_20": 88.0,
                    "ema_50": 85.0,
                    "bb_upper": 94.0,
                }
            }
        ),
    )

    fake_sb = _FakeSaudiSupabase(
        {
            "market_cache": [
                {
                    "cache_key": "market_status_Saudi Arabia",
                    "country": "Saudi Arabia",
                    "payload": {"regime": "neutral", "reject_buys": False},
                }
            ],
            "stock_technical_indicators": [
                {
                    "symbol": "1120",
                    "exchange": "TADAWUL",
                    "date": "2026-12-07",  # prior session DB row -> unblocked only by live TV overlay
                    "close": 90.0,
                    "change_pct": 0.4,
                    "volume": 900_000,
                    "vol_sma20": 1_000_000,
                    "r_vol": 0.9,
                    "rsi_14": 54.0,
                    "ema_20": 88.0,
                    "ema_50": 85.0,
                    "bb_upper": 94.0,
                },
                {
                    "symbol": "STALE",
                    "exchange": "TADAWUL",
                    "date": "2026-12-07",
                    "close": 50.0,
                    "change_pct": 4.0,
                    "volume": 400_000,
                    "vol_sma20": 100_000,
                    "r_vol": 4.0,
                    "rsi_14": 58.0,
                    "ema_20": 48.0,
                    "ema_50": 46.0,
                    "bb_upper": 52.0,
                },
            ],
            "stock_prices": [
                {"symbol": "1120", "exchange": "TADAWUL", "date": "2026-12-07", "open": 89.5, "high": 90.2, "low": 89.2, "close": 90.0, "volume": 900_000},
                {"symbol": "STALE", "exchange": "TADAWUL", "date": "2026-12-07", "open": 48.5, "high": 50.2, "low": 48.4, "close": 50.0, "volume": 400_000},
            ],
        }
    )

    out = ssae.execute_saudi_scanner_alerts_native(force=False, refresh_prices=True, dry_run=False, sb=fake_sb)
    assert out["ok"] is True
    assert out["data_source"] == "tradingview_delayed_900"
    assert out["effective_as_of_date"] == "2026-12-08"
    assert out["live_overlay_count"] == 1
    assert out["new_signals"] == 1
    assert out["alerts_dispatched"] == 1
    assert len(sent_html) == 1
    assert "1120" in sent_html[0]
    assert "STALE" not in sent_html[0]

    pub_rows = [r for r in fake_sb.tables["market_cache"] if r.get("cache_key") == "saudi_scanner_alerts_v1"]
    assert pub_rows
    pub = pub_rows[0]["payload"]
    assert pub["last_scan"]["data_source"] == "tradingview_delayed_900"
    assert pub["last_scan"]["effective_as_of_date"] == "2026-12-08"
    assert pub["active_signals"][0]["symbol"] == "1120"
    assert pub["active_signals"][0]["delivered"] is True
