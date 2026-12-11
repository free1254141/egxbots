"""Regression tests for the 2026-12-10 scanner strategy fix.

Evidence from 169 delivered signals (2026-11-01..2026-12-03, net of 0.5% slippage):
momentum entries already >5% (volume_surge) / >8% (breakout) above EMA20 gave
the edge back. The old shared 12% cap let those extended entries through:
  - volume_surge PF 1.00 -> 1.65 (n 76 -> 35)
  - breakout     PF 0.75 -> 1.65 (n 55 -> 23)
The oversold strategy is untouched (it is the profitable one).
"""
from __future__ import annotations

from api.scanner_alerts_engine import (
    MAX_DIST_FROM_EMA20_PCT_BO,
    MAX_DIST_FROM_EMA20_PCT_VOL,
    evaluate_scanner_candidates,
)


def _fillers(n=5):
    rows = {}
    for i in range(n):
        sym = f"FIL{i}"
        rows[sym] = {
            "symbol": sym,
            "open": 10.0,
            "close": 10.0,
            "high": 10.1,
            "low": 9.9,
            "change_pct": 0.2,
            "volume": 1_000,
            "r_vol": 1.0,
            "rsi_14": 50.0,
            "ema_20": 10.0,
            "ema_50": 10.0,
            "bb_upper": 0.0,
        }
    return rows


def _volume_candidate(ema_20: float):
    return {
        "symbol": "TGT",
        "open": 100.0,
        "close": 100.5,
        "high": 100.6,
        "low": 100.0,
        "change_pct": 3.0,
        "volume": 100_000,
        "r_vol": 3.0,
        "rsi_14": 55.0,
        "ema_20": ema_20,
        "ema_50": 95.0,
        # bb_upper=0 forces the breakout branch off so only volume is tested.
        "bb_upper": 0.0,
    }


def _breakout_candidate(ema_20: float):
    return {
        "symbol": "TGT",
        "open": 100.0,
        "close": 100.5,
        "high": 100.6,
        "low": 100.0,
        "change_pct": 3.0,
        "volume": 100_000,
        "r_vol": 3.0,
        # rsi<35 makes the volume_surge branch fail; breakout still passes.
        "rsi_14": 30.0,
        "ema_20": ema_20,
        "ema_50": 95.0,
        "bb_upper": 100.4,
    }


def _picked_symbols(res):
    return {
        s["symbol"]
        for key in ("final_vol", "final_bo", "final_os")
        for s in (res.get(key) or [])
    }


class TestMomentumDistanceCaps:
    def test_caps_are_the_measured_values(self):
        assert MAX_DIST_FROM_EMA20_PCT_VOL == 5.0
        assert MAX_DIST_FROM_EMA20_PCT_BO == 8.0

    def test_volume_surge_rejects_candidate_above_5pct_ema20(self):
        rows = _fillers()
        rows["TGT"] = _volume_candidate(ema_20=95.0)  # 5.79% above -> rejected

        res = evaluate_scanner_candidates(rows, force=True, exchange="EGX")

        assert "TGT" not in _picked_symbols(res)

    def test_volume_surge_accepts_candidate_within_5pct_ema20(self):
        rows = _fillers()
        rows["TGT"] = _volume_candidate(ema_20=96.6)  # 4.04% above -> accepted

        res = evaluate_scanner_candidates(rows, force=True, exchange="EGX")

        assert [s["symbol"] for s in res["final_vol"]] == ["TGT"]

    def test_breakout_rejects_candidate_above_8pct_ema20(self):
        rows = _fillers()
        rows["TGT"] = _breakout_candidate(ema_20=92.0)  # 9.24% above -> rejected

        res = evaluate_scanner_candidates(rows, force=True, exchange="EGX")

        assert "TGT" not in _picked_symbols(res)

    def test_breakout_accepts_candidate_within_8pct_ema20(self):
        rows = _fillers()
        rows["TGT"] = _breakout_candidate(ema_20=93.9)  # 7.03% above -> accepted

        res = evaluate_scanner_candidates(rows, force=True, exchange="EGX")

        assert [s["symbol"] for s in res["final_bo"]] == ["TGT"]

    def test_rsi_oversold_is_unaffected_by_momentum_caps(self):
        rows = _fillers()
        rows["TGT"] = {
            "symbol": "TGT",
            "open": 89.0,
            "close": 90.0,
            "high": 90.5,
            "low": 88.5,
            "change_pct": 2.0,
            "volume": 100_000,
            "r_vol": 1.5,
            "rsi_14": 20.0,
            "ema_20": 100.0,  # price is below EMA20, far from the momentum caps
            "ema_50": 105.0,
            "bb_upper": 0.0,
        }

        res = evaluate_scanner_candidates(rows, force=True, exchange="EGX")

        assert [s["symbol"] for s in res["final_os"]] == ["TGT"]
