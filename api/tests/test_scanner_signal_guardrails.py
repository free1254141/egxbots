"""Guardrails that make live scanner signals actionable and honestly measured.

Covers:
- the published max entry preserves the advertised reward/risk;
- net KPIs subtract realistic slippage and ignore signals that never reached users;
- a boolean Telegram result can never be stored as message_id=1;
- late / extended signals are labelled instead of presented as fresh entries;
- the provider delay is derived from TradingView's own update_mode.
"""
from datetime import datetime, timezone

import pytest

import api.scanner_alerts_engine as eng
from api.scanner_alerts_engine import (
    MAX_ENTRY_PCT,
    SLIPPAGE_PCT,
    calculate_trade_plan,
    compute_scanner_signals_kpis,
    step_scanner_lifecycle,
)


def _cand(sym="COMI", close=100.0):
    return {"symbol": sym, "close": close, "change_pct": 3.5, "r_vol": 2.4, "rsi_14": 58.0}


@pytest.mark.parametrize("scanner_type", ["volume_surge", "breakout", "rsi_oversold"])
def test_max_entry_price_preserves_reward_risk(scanner_type):
    plan = calculate_trade_plan(50.0, scanner_type)
    assert plan["max_entry_pct"] == MAX_ENTRY_PCT == 0.5
    assert plan["max_entry_price"] == pytest.approx(50.0 * 1.005, rel=1e-6)
    # Paying the max entry keeps the same reward/risk because the published stop and
    # target are re-anchored to the actual fill with the same percentages.
    assert plan["risk_reward_at_max_entry"] == plan["risk_reward_ratio"]
    assert plan["max_entry_stop_loss"] == pytest.approx(plan["max_entry_price"] * (1 - plan["stop_loss_pct"] / 100), rel=1e-3)
    assert plan["max_entry_target_1"] == pytest.approx(plan["max_entry_price"] * (1 + plan["target_1_pct"] / 100), rel=1e-3)
    assert plan["target_1"] > plan["max_entry_price"] > 50.0 > plan["stop_loss"]


def test_kpis_publish_net_numbers_and_skip_undelivered_signals():
    closed = [
        {"symbol": "A", "return_pct": 5.0, "delivered": True},
        {"symbol": "B", "return_pct": -3.0, "delivered": True},
        {"symbol": "C", "return_pct": 4.5, "delivered": False},  # never reached the channel
        {"symbol": "D", "return_pct": 1.0, "delivered": True},
    ]
    kpis = compute_scanner_signals_kpis(closed, [])

    assert kpis["counted_closed"] == 3
    assert kpis["excluded_undelivered"] == 1
    assert kpis["total_closed"] == 4
    # Gross stays for audit, net subtracts the published slippage.
    assert kpis["avg_return_pct"] == pytest.approx(round((5.0 - 3.0 + 1.0) / 3, 2))
    assert kpis["net_avg_return_pct"] == pytest.approx(round((5.0 - 3.0 + 1.0) / 3 - SLIPPAGE_PCT, 2))
    assert kpis["win_rate_pct"] == pytest.approx(66.7)
    assert kpis["net_profit_factor"] < kpis["profit_factor"]


def test_legacy_rows_without_delivery_flag_are_excluded_as_unknown_delivery():
    kpis = compute_scanner_signals_kpis(
        [{"symbol": "OLD", "return_pct": 2.0}, {"symbol": "NEW", "return_pct": 1.0, "delivered": True}],
        [],
    )
    assert kpis["counted_closed"] == 1
    assert kpis["total_closed"] == 2
    assert kpis["legacy_unknown_delivery"] == 1


def test_confirm_dispatch_slot_never_stores_boolean_message_id(monkeypatch):
    calls = []
    monkeypatch.setattr(eng, "supabase_rpc", lambda fn, payload: calls.append((fn, payload)))

    eng.confirm_dispatch_slot("dispatch-1", True)
    eng.confirm_dispatch_slot("dispatch-2", 4321)

    assert calls[0][1] == {"p_dispatch_id": "dispatch-1"}
    assert calls[1][1] == {"p_dispatch_id": "dispatch-2", "p_message_id": 4321}


def test_late_and_extended_signal_is_labelled_not_presented_as_fresh():
    active, _, _, _ = step_scanner_lifecycle(
        [],
        [],
        {"COMI": {"symbol": "COMI", "close": 104.0, "open": 100.0}},
        final_vol=[_cand("COMI", 104.0)],
        final_bo=[],
        final_os=[],
        as_of_date="2026-12-09",
        action_date="2026-12-09",
        action_time="13:45",
        now_iso="2026-12-09T11:45:00Z",
        intraday_live=True,
        data_delay_seconds=900,
        price_as_of="2026-12-09T11:30:00+00:00",
        price_source="tradingview_delayed_900",
    )

    sig = active[0]
    assert sig["is_late_session"] is True
    assert sig["session_note"] == "للمتابعة في الجلسة القادمة"
    assert sig["distance_from_open_pct"] == pytest.approx(4.0)
    assert sig["is_extended_from_open"] is True
    assert sig["max_entry_price"] == pytest.approx(round(104.0 * 1.005, 2))
    assert sig["signal_price"] == sig["entry_price"] == 104.0
    assert sig["data_delay_seconds"] == 900
    assert sig["price_source"] == "tradingview_delayed_900"
    assert sig["delivered"] is False


def test_morning_signal_is_not_labelled_late():
    active, _, _, _ = step_scanner_lifecycle(
        [],
        [],
        {"COMI": {"symbol": "COMI", "close": 101.0, "open": 100.0}},
        final_vol=[_cand("COMI", 101.0)],
        final_bo=[],
        final_os=[],
        as_of_date="2026-12-09",
        action_date="2026-12-09",
        action_time="10:30",
        now_iso="2026-12-09T08:30:00Z",
        intraday_live=True,
    )
    sig = active[0]
    assert sig["is_late_session"] is False
    assert sig["session_note"] is None
    assert sig["is_extended_from_open"] is False


def test_late_cutoff_is_market_specific():
    """EGX closes 14:35 (cutoff 13:30); Tadawul closes 15:00, so 13:45 is still tradable."""
    def _signal(cutoff):
        active, _, _, _ = step_scanner_lifecycle(
            [],
            [],
            {"COMI": {"symbol": "COMI", "close": 101.0, "open": 100.0}},
            final_vol=[_cand("COMI", 101.0)],
            final_bo=[],
            final_os=[],
            as_of_date="2026-12-09",
            action_date="2026-12-09",
            action_time="13:45",
            now_iso="2026-12-09T11:45:00Z",
            intraday_live=True,
            late_signal_cutoff=cutoff,
        )
        return active[0]

    assert _signal("13:30")["is_late_session"] is True
    assert _signal("14:00")["is_late_session"] is False


def test_momentum_entries_are_blocked_above_max_distance_from_open():
    """MAX_DISTANCE_FROM_OPEN_PCT=2.5 admits flat-open 2.0%-2.4% momentum moves while blocking >=3.0% extended chases."""
    def row(open_px, close_px, **over):
        base = {
            "open": open_px,
            "high": close_px * 1.005,
            "low": open_px * 0.99,
            "close": close_px,
            "change_pct": 3.0,
            "volume": 200_000.0,
            "r_vol": 2.6,
            "rsi_14": 58.0,
            "ema_20": close_px * 0.97,
            "ema_50": close_px * 0.95,
            "bb_upper": close_px * 1.05,
        }
        base.update(over)
        return base

    assert eng.MAX_DISTANCE_FROM_OPEN_PCT == 2.5
    rows = {
        "FLAT_VOL": row(100.0, 102.0, change_pct=2.0),  # +2.0% from open -> volume_surge allowed
        "FLAT_BO": row(100.0, 102.4, change_pct=2.4, bb_upper=102.0, rsi_14=30.0),  # rsi<35 isolates breakout branch (+2.4% from open -> allowed)
        "EXT": row(100.0, 103.0, change_pct=3.0),  # +3.0% from open -> blocked
        "OS": row(100.0, 103.5, rsi_14=24.0, change_pct=2.0, ema_20=103.5 * 0.9),  # mean reversion stays allowed
    }
    res = eng.evaluate_scanner_candidates(rows, force=True, limit_per_category=2, exchange="EGX")
    vol_syms = [c["symbol"] for c in res["final_vol"]]
    bo_syms = [c["symbol"] for c in res["final_bo"]]
    assert "FLAT_VOL" in vol_syms
    assert "FLAT_BO" in bo_syms
    assert "EXT" not in vol_syms and "EXT" not in bo_syms
    assert [c["symbol"] for c in res["final_os"]] == ["OS"]


def test_rsi_runner_rides_the_trend_instead_of_closing_at_t1():
    cand = {"symbol": "OS1", "close": 100.0, "change_pct": 2.0, "r_vol": 1.6, "rsi_14": 24.0}
    active, closed, _, _ = step_scanner_lifecycle(
        [], [], {"OS1": {"open": 99.0, "high": 100.0, "low": 99.0, "close": 100.0}},
        final_vol=[], final_bo=[], final_os=[cand],
        as_of_date="2026-12-09", action_date="2026-12-09", action_time="10:30",
        now_iso="2026-12-09T08:30:00Z", intraday_live=True,
    )
    sig = active[0]
    assert sig["exit_mode"] == "runner"
    assert sig["max_sessions"] == eng.TREND_MAX_SESSIONS
    assert sig["t1_reached"] is False

    # T1 prints: the position must stay open and protect capital at entry.
    active2, closed2, hits2, _ = step_scanner_lifecycle(
        active, closed, {"OS1": {"open": 102.0, "high": 106.0, "low": 101.0, "close": 105.0, "ema_10": 95.0}},
        final_vol=[], final_bo=[], final_os=[],
        as_of_date="2026-12-10", action_date="2026-12-10", action_time="14:20",
        now_iso="2026-12-10T12:20:00Z", intraday_live=True,
    )
    assert closed2 == [] and hits2 == []
    assert active2[0]["t1_reached"] is True
    # +0.5% profit lock (be_lock_pct) is the floor once the trade is in profit.
    assert active2[0]["stop_loss"] == pytest.approx(100.5)
    assert active2[0]["return_pct"] == pytest.approx(5.0)

    # Close below EMA10 but above the protected stop -> trend exit.
    active3, closed3, _, _ = step_scanner_lifecycle(
        active2, closed2, {"OS1": {"open": 104.0, "high": 104.0, "low": 100.55, "close": 100.6, "ema_10": 101.0}},
        final_vol=[], final_bo=[], final_os=[],
        as_of_date="2026-12-11", action_date="2026-12-11", action_time="14:20",
        now_iso="2026-12-11T12:20:00Z", intraday_live=True,
    )
    assert active3 == []
    assert len(closed3) == 1
    assert closed3[0]["exit_reason"].startswith("إنهاء مطاردة الترند")
    assert closed3[0]["return_pct"] == pytest.approx(0.6)


def test_runner_waits_for_ema_reclaim_before_trailing():
    cand = {"symbol": "OS3", "close": 100.0, "change_pct": 2.0, "r_vol": 1.7, "rsi_14": 25.0}
    active, closed, _, _ = step_scanner_lifecycle(
        [], [], {"OS3": {"open": 99.0, "high": 100.0, "low": 99.0, "close": 100.0}},
        final_vol=[], final_bo=[], final_os=[cand],
        as_of_date="2026-12-09", action_date="2026-12-09", action_time="10:30",
        now_iso="2026-12-09T08:30:00Z", intraday_live=True,
    )
    # Price is still below EMA10: this is not a trend break, the trade must stay open.
    active2, closed2, _, _ = step_scanner_lifecycle(
        active, closed, {"OS3": {"open": 100.2, "high": 101.0, "low": 100.6, "close": 100.8, "ema_10": 102.0}},
        final_vol=[], final_bo=[], final_os=[],
        as_of_date="2026-12-10", action_date="2026-12-10", action_time="14:20",
        now_iso="2026-12-10T12:20:00Z", intraday_live=True,
    )
    assert closed2 == []
    assert active2[0].get("ema_trail_active") is not True

    # Reclaim EMA10 -> trailing arms.
    active3, closed3, _, _ = step_scanner_lifecycle(
        active2, closed2, {"OS3": {"open": 101.0, "high": 103.0, "low": 100.9, "close": 102.5, "ema_10": 102.0}},
        final_vol=[], final_bo=[], final_os=[],
        as_of_date="2026-12-11", action_date="2026-12-11", action_time="14:20",
        now_iso="2026-12-11T12:20:00Z", intraday_live=True,
    )
    assert active3 and active3[0]["ema_trail_active"] is True

    # Then lose EMA10 -> trend exit.
    active4, closed4, _, _ = step_scanner_lifecycle(
        active3, closed3, {"OS3": {"open": 102.0, "high": 102.2, "low": 101.2, "close": 101.5, "ema_10": 102.0}},
        final_vol=[], final_bo=[], final_os=[],
        as_of_date="2026-12-14", action_date="2026-12-14", action_time="14:20",
        now_iso="2026-12-14T12:20:00Z", intraday_live=True,
    )
    assert active4 == []
    assert closed4[0]["exit_reason"].startswith("إنهاء مطاردة الترند")


def test_runner_falls_back_to_ema20_and_respects_its_15_session_horizon():
    cand = {"symbol": "OS2", "close": 50.0, "change_pct": 2.0, "r_vol": 1.8, "rsi_14": 25.0}
    active, closed, _, _ = step_scanner_lifecycle(
        [], [], {"OS2": {"open": 49.5, "high": 50.0, "low": 49.5, "close": 50.0}},
        final_vol=[], final_bo=[], final_os=[cand],
        as_of_date="2026-11-01", action_date="2026-11-01", action_time="11:00",
        now_iso="2026-11-01T09:00:00Z", intraday_live=True,
    )
    active[0]["sessions_count"] = 15
    active2, closed2, _, _ = step_scanner_lifecycle(
        active, closed, {"OS2": {"open": 60.0, "high": 62.0, "low": 59.0, "close": 61.0, "ema_10": 0.0, "ema_20": 55.0}},
        final_vol=[], final_bo=[], final_os=[],
        as_of_date="2026-11-19", action_date="2026-11-19", action_time="14:20",
        now_iso="2026-11-19T12:20:00Z", intraday_live=True,
    )
    assert active2 == []
    assert closed2[0]["exit_reason"].startswith("انتهاء أفق مطاردة الترند")


def test_momentum_signals_keep_the_fixed_target_exit():
    cand = {"symbol": "VS1", "close": 100.0, "change_pct": 3.0, "r_vol": 2.6, "rsi_14": 58.0}
    active, _, _, _ = step_scanner_lifecycle(
        [], [], {"VS1": {"open": 99.5, "high": 100.0, "low": 99.5, "close": 100.0}},
        final_vol=[cand], final_bo=[], final_os=[],
        as_of_date="2026-12-09", action_date="2026-12-09", action_time="11:00",
        now_iso="2026-12-09T09:00:00Z", intraday_live=True,
    )
    assert active[0]["exit_mode"] == "target"
    assert active[0]["max_sessions"] == 4


def test_provider_delay_comes_from_update_mode():
    assert eng._tv_delay_seconds_from_update_mode("delayed_streaming_900") == 900
    assert eng._tv_delay_seconds_from_update_mode("delayed_streaming_15") == 15
    assert eng._tv_delay_seconds_from_update_mode("streaming") == eng.TV_DATA_DELAY_SECONDS
    assert eng._tv_delay_seconds_from_update_mode(None) == eng.TV_DATA_DELAY_SECONDS


def test_price_as_of_never_fabricates_provider_time_from_delay():
    now = datetime(2026, 12, 9, 11, 45, tzinfo=timezone.utc)
    future = now.replace(hour=13).timestamp()
    past = now.replace(hour=11, minute=30).timestamp()

    assert eng._tv_price_as_of(past, now, 900) == datetime(2026, 12, 9, 11, 30, tzinfo=timezone.utc)
    assert eng._tv_price_as_of(future, now, 900) is None  # delayed-feed metadata is not a fabricated observation time
    assert eng._tv_price_as_of(None, now, 900) is None  # delay is metadata; absent provider time stays unknown
