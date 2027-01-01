import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from api.historical_similarity import run_historical_similarity


class HistoricalSimilarityHorizonTests(unittest.TestCase):
    def test_historical_target_never_reads_later_bars_or_matches(self):
        dates = pd.date_range("2026-01-01", periods=130, freq="D")
        close = 100 + np.arange(130) * 0.03 + np.sin(np.arange(130) / 5)
        prices = pd.DataFrame(
            {"close": close, "high": close + 0.5, "low": close - 0.5, "volume": np.full(130, 1000)},
            index=dates,
        )

        def indicators(frame):
            result = frame.copy()
            result["Close"] = result["close"]
            result["Volume"] = result["volume"]
            result["RSI"] = 50.0
            result["SMA_50"] = result["close"]
            result["SMA_200"] = result["close"]
            return result

        def features(frame, _selected):
            values = np.arange(len(frame), dtype=float)
            return pd.DataFrame({"shape": np.sin(values / 7), "trend": values / 100}, index=frame.index), ["shape", "trend"]

        as_of = dates[95]
        with patch("api.historical_similarity.load_symbol_prices_direct", return_value=prices), patch(
            "api.historical_similarity.add_technical_indicators", side_effect=indicators
        ), patch("api.historical_similarity.compute_similarity_features", side_effect=features):
            result = run_historical_similarity("TEST.EGX", target_date=as_of.strftime("%Y-%m-%d"), k=4, forward_days=20)
            with patch("api.historical_similarity.np.dot", side_effect=lambda matrix, vector: -np.linalg.norm(matrix, axis=1) * np.linalg.norm(vector)):
                unrelated = run_historical_similarity("TEST.EGX", target_date=as_of.strftime("%Y-%m-%d"), k=4, forward_days=20)

        self.assertEqual(unrelated["matches"], [])
        self.assertEqual(unrelated["stats"]["total_matches"], 0)

        self.assertEqual(result["target_date"], as_of.strftime("%Y-%m-%d"))
        self.assertTrue(result["matches"])
        self.assertEqual(set(result["stats"]["horizon_stats"]), {"5", "10", "20"})
        for match in result["matches"]:
            self.assertGreaterEqual(match["similarity"], .8)
            self.assertIn(match["exit_reason"], {"target", "stop", "horizon_positive", "horizon_negative", "horizon_flat", "incomplete"})
            self.assertLess(match["date"], result["target_date"])
            self.assertTrue(all(point["date"] <= result["target_date"] for point in match["forward_path"]))
        self.assertEqual(result["stats"]["wins"] + result["stats"]["losses"], result["stats"]["total_matches"])
        for horizon in (5, 10, 20):
            expected = sum(len(match["forward_path"]) >= horizon for match in result["matches"])
            self.assertEqual(result["stats"]["horizon_stats"][str(horizon)]["sample_size"], expected)


class SimilarityIntegrityTests(unittest.TestCase):
    @staticmethod
    def bars(n=80):
        idx = pd.date_range("2025-02-01", periods=n)
        return pd.DataFrame(dict(open=100., high=101., low=99., close=100., volume=5000.), index=idx)

    def test_exact_levels_from_fait_arab_and_afdi(self):
        from api.historical_similarity import _exit_bar
        for entry, high in [(13.33332, 13.999986), (.2141, .224805), (28, 29.4)]:
            bar = dict(open=entry, high=high, low=entry)
            self.assertEqual(_exit_bar(entry, bar, -.03, .05), ("target", .05, False))

    def test_gap_and_ambiguous_hit_order(self):
        from api.historical_similarity import _exit_bar
        for opening, expected in [(93, ("stop", -.07, False)), (100, ("stop", -.03, True)), (107, ("target", .05, False))]:
            self.assertEqual(_exit_bar(100, dict(open=opening, high=110, low=90), -.03, .05), expected)

    def test_session_calendar_and_invalid_bars_split_segments(self):
        from api.historical_similarity import _clean_prices
        frame = self.bars()
        frame.iloc[13, 4] = 0
        frame.iloc[36, 1] = 95
        frame.iloc[55, 0] = np.nan
        clean = _clean_prices(frame.drop(frame.index[65]), None, frame.index)
        self.assertEqual(len(clean), 76)
        self.assertEqual(clean._segment.nunique(), 5)

    def test_multiyear_and_discontinuous_prices_do_not_cross(self):
        from api.historical_similarity import _clean_prices
        frame = self.bars()
        frame.iloc[50:, :4] *= 2
        frame.index = frame.index[:25].append(frame.index[25:] + pd.Timedelta(days=4348))
        self.assertEqual(_clean_prices(frame, None)._segment.nunique(), 3)

    def test_missing_date_uses_previous_bar_and_flat_is_not_a_win(self):
        frame = self.bars(120)
        frame.volume = 8000 + 2000 * np.sin(np.arange(120))
        with patch("api.historical_similarity.load_symbol_prices_direct", return_value=frame):
            result = run_historical_similarity("TEST.EGX", target_date=str(frame.index[-2].date()) + " 22:00",
                                               features_to_use=["R_VOL"], forward_days=20)
        self.assertEqual(result["target_date"], str(frame.index[-2].date()))
        self.assertGreater(result["stats"]["flat"], 0)
        self.assertEqual(result["stats"]["wins"], 0)
        self.assertLess(result["stats"]["net_average_return"], 0)
        self.assertTrue(all(len(m['forward_path']) == 20 for m in result["matches"]))

    def test_empty_sample_is_not_a_highlight(self):
        from api.historical_similarity import _rank
        with patch("api.historical_similarity.load_symbol_prices_direct", return_value=self.bars(32)):
            row = run_historical_similarity("TEST.EGX", forward_days=20)
        self.assertEqual(row["matches"], [])
        self.assertFalse(row["highlight_eligible"])
        self.assertTrue(_rank(row)[0])

    def test_followup_uses_next_open_and_separates_exit_from_hold(self):
        from api.historical_similarity import evaluate_published_pick
        bars = self.bars(21)
        bars.iloc[0, :4] = 96
        bars.iloc[3, 2] = 90
        bars.iloc[4:, :4] = 112
        value = evaluate_published_pick(bars, bars.index, bars.index[0])
        self.assertEqual(value["exit"]["reason"], "stop")
        self.assertEqual(value["exit"]["day"], 3)
        self.assertEqual(value["entry_price"], 100)
        self.assertEqual(set(value["hold"]), {"5", "10", "20"})
        self.assertAlmostEqual(value["hold"]["5"]["gross"], .12)
        self.assertLess(value["exit"]["net"], -.03)

    def test_followup_cannot_skip_suspension(self):
        from api.historical_similarity import evaluate_published_pick
        bars = self.bars(22)
        val = evaluate_published_pick(bars.drop(bars.index[2]), bars.index, bars.index[0])
        self.assertEqual(val["status"], "interrupted")
        self.assertEqual(val["hold"], {})

    def test_public_view_never_counts_a_gap_or_later_prices(self):
        from api.routers.offload_public import _prepare_similarity_report
        cases = [dict(date="2025-01-01", similarity=.94, forward_path=[dict(day=1, date=d)])
                 for d in ("2025-01-25", "2027-03-02")]
        scan = dict(symbol="TEST.EGX", target_date="2026-12-31", matches=cases)
        self.assertEqual(_prepare_similarity_report({"scans": [scan]})["scans"][0]["matches"], [])


if __name__ == "__main__":
    unittest.main()
