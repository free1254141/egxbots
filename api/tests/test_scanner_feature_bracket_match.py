"""Bracketed screener/quote feature matching for the EGX fast scanner.

Regression for 2026-12-28: entry eligibility (entry_overlay_count vs the
required 116) fell below the gate in 13 of 55 scans because retaining
screener RSI/EMA10 features demanded literal OHLCV equality between the
screener snapshot and the quote_cache snapshot, which are fetched
sequentially -- cumulative volume moves between the two requests, so
eligibility was a fetch-timing race. The quote fetch is now bracketed
between two screener snapshots and a quote matches when its fields lie
inside the bracket. The 116 gate, strategy thresholds and the lp_time
freshness gate are untouched.
"""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import api.scanner_alerts_engine as eng

CAIRO = ZoneInfo("Africa/Cairo")
# Monday 2026-12-28, 10:30 Cairo; delayed observation as of 10:15 Cairo.
NOW = datetime(2026, 12, 28, 10, 30, tzinfo=CAIRO).astimezone(timezone.utc)
OBSERVED = NOW - timedelta(seconds=900)


def _screener_row(**over):
    row = {
        "close": 10.00, "open": 9.95, "high": 10.10, "low": 9.90,
        "volume": 100_000.0, "change_pct": 1.0,
        "rsi_14": 55.0, "ema_10": 9.80, "ema_20": 9.70, "ema_50": 9.50,
        "bb_upper": 10.40, "tv_r_vol_10d": 1.2,
        "ohlc_verified": True, "data_delay_seconds": 900,
        # Screener lp_time unusable -> this is why the quote path exists.
        "price_as_of": None, "price_as_of_verified": False,
        "observation_provider": "tradingview_screener",
        "live_features_verified": False,
    }
    row.update(over)
    return row


def _quote(**over):
    row = {
        "close": 10.05, "open": 9.95, "high": 10.12, "low": 9.89,
        "volume": 130_000.0, "change_pct": 1.51,
        "price_as_of": OBSERVED.isoformat(), "price_as_of_verified": True,
        "ohlc_verified": True, "data_delay_seconds": 900,
        "update_mode": "delayed_streaming_900",
        "observation_provider": "tradingview_quote_cache",
        "live_features_verified": False,
    }
    row.update(over)
    return row


def _after_row(**over):
    base = {"close": 10.08, "high": 10.15, "low": 9.88,
            "volume": 160_000.0, "change_pct": 1.8}
    base.update(over)
    return _screener_row(**base)


def test_moving_volume_between_snapshots_matches_bracket():
    diag = {}
    out = eng._combine_egx_quote_and_features(
        {"COMI": _screener_row()}, {"COMI": _quote()}, NOW,
        screener_after={"COMI": _after_row()}, diagnostics=diag)
    row = out["COMI"]
    assert row["live_features_verified"] is True
    assert row["feature_match_mode"] == "bracket"
    # Quote OHLCV is the observation; features come from the screener.
    assert row["volume"] == 130_000.0 and row["close"] == 10.05
    assert row["rsi_14"] == 55.0 and row["ema_10"] == 9.80
    # Bracket-only match keeps the quote's own change_pct.
    assert row["change_pct"] == 1.51
    assert diag["mismatch_by_field"] == {}
    assert diag["feature_matched_bracket"] == 1
    assert diag["feature_matched_exact"] == 0
    assert diag["feature_match_attempted"] == 1


def test_single_snapshot_still_requires_exact_match():
    # Without the after snapshot the bracket degenerates to literal equality:
    # the pre-fix race, kept as the fallback when the second fetch fails.
    diag = {}
    out = eng._combine_egx_quote_and_features(
        {"COMI": _screener_row()}, {"COMI": _quote()}, NOW, diagnostics=diag)
    assert out["COMI"]["live_features_verified"] is False
    assert diag["mismatch_by_field"]["volume"] == 1

    exact_quote = _quote(close=10.00, high=10.10, low=9.90,
                         volume=100_000.0, change_pct=1.0)
    diag = {}
    out = eng._combine_egx_quote_and_features(
        {"COMI": _screener_row()}, {"COMI": exact_quote}, NOW, diagnostics=diag)
    assert out["COMI"]["live_features_verified"] is True
    assert out["COMI"]["feature_match_mode"] == "exact"
    # Exact match keeps the screener's full-precision change_pct.
    assert out["COMI"]["change_pct"] == 1.0
    assert diag["feature_matched_exact"] == 1


def test_volume_outside_bracket_counts_mismatch_by_field():
    diag = {}
    out = eng._combine_egx_quote_and_features(
        {"COMI": _screener_row(), "HRHO": _screener_row()},
        {"COMI": _quote(volume=200_000.0),          # above after-snapshot
         "HRHO": _quote(volume=90_000.0)},          # below before-snapshot
        NOW,
        screener_after={"COMI": _after_row(), "HRHO": _after_row()},
        diagnostics=diag)
    assert out["COMI"]["live_features_verified"] is False
    assert out["HRHO"]["live_features_verified"] is False
    assert diag["mismatch_by_field"] == {"volume": 2}
    assert diag["feature_match_attempted"] == 2


def test_each_failing_field_is_counted():
    diag = {}
    out = eng._combine_egx_quote_and_features(
        {"COMI": _screener_row()},
        {"COMI": _quote(close=10.50, high=10.60, open=9.50, low=9.40,
                        change_pct=6.0)},
        NOW, screener_after={"COMI": _after_row()}, diagnostics=diag)
    assert out["COMI"]["live_features_verified"] is False
    assert diag["mismatch_by_field"] == {
        "close": 1, "high": 1, "low": 1, "open": 1, "change_pct": 1}


def test_structural_mismatches_are_counted():
    diag = {}
    out = eng._combine_egx_quote_and_features(
        {"NOFEAT": _screener_row(rsi_14=None, ema_10=0.0)},
        {"GONE": _quote(), "NOFEAT": _quote()},
        NOW,
        screener_after={"NOFEAT": _after_row(rsi_14=None, ema_10=0.0)},
        diagnostics=diag)
    assert out["GONE"]["live_features_verified"] is False
    assert out["NOFEAT"]["live_features_verified"] is False
    assert diag["mismatch_by_field"] == {
        "missing_screener_row": 1, "features_incomplete": 1}


def test_non_monotonic_snapshots_fall_back_to_exact_either():
    # After-snapshot volume went backwards (data correction): a quote merely
    # between the two values must not validate through a wide bracket.
    diag = {}
    out = eng._combine_egx_quote_and_features(
        {"COMI": _screener_row(volume=160_000.0)},
        {"COMI": _quote(volume=130_000.0)},
        NOW, screener_after={"COMI": _after_row(volume=100_000.0)},
        diagnostics=diag)
    assert out["COMI"]["live_features_verified"] is False
    assert diag["mismatch_by_field"]["volume"] == 1

    # But an exact match with the pre-quote snapshot still validates.
    exact_quote = _quote(close=10.00, high=10.10, low=9.90,
                         volume=160_000.0, change_pct=1.0)
    out = eng._combine_egx_quote_and_features(
        {"COMI": _screener_row(volume=160_000.0)}, {"COMI": exact_quote},
        NOW, screener_after={"COMI": _after_row(volume=100_000.0)})
    assert out["COMI"]["live_features_verified"] is True


def test_bracket_restores_eligibility_count_at_scale():
    # 130 symbols, volume moving between snapshots for every one of them:
    # exact matching validates 0 (the 2026-12-28 failure), bracketed
    # matching validates all 130 -- above the untouched 116 gate.
    symbols = [f"S{i:03d}" for i in range(130)]
    before = {s: _screener_row() for s in symbols}
    after = {s: _after_row() for s in symbols}
    quotes = {s: _quote() for s in symbols}

    exact_out = eng._combine_egx_quote_and_features(before, quotes, NOW)
    assert sum(r["live_features_verified"] for r in exact_out.values()) == 0

    diag = {}
    out = eng._combine_egx_quote_and_features(
        before, quotes, NOW, screener_after=after, diagnostics=diag)
    assert sum(r["live_features_verified"] for r in out.values()) == 130
    assert diag["mismatch_by_field"] == {}


def test_fetch_order_is_screener_quotes_screener():
    calls = []

    def fetch_quotes(missing):
        calls.append(("quotes", list(missing)))
        return {"COMI": _quote()}

    def fetch_after():
        calls.append(("after", None))
        return {"COMI": _after_row()}

    diag = {}
    out = eng._fetch_egx_bracketed_snapshot(
        {"COMI": _screener_row()}, ["COMI"], diag,
        fetch_quotes=fetch_quotes, fetch_after=fetch_after, now_fn=lambda: NOW)
    assert [c[0] for c in calls] == ["quotes", "after"]
    assert out["COMI"]["live_features_verified"] is True
    assert diag["screener_after_rows"] == 1
    assert diag["mismatch_by_field"] == {}


def test_after_snapshot_recovers_row_with_own_timestamp():
    # Pre-quote row unusable; post-quote row carries a valid lp_time of its
    # own (the delayed feed ticked into the session between fetches).
    recovered = _after_row(
        price_as_of=OBSERVED.isoformat(), price_as_of_verified=True,
        live_features_verified=True)
    diag = {}
    out = eng._fetch_egx_bracketed_snapshot(
        {"COMI": _screener_row()}, ["COMI"], diag,
        fetch_quotes=lambda missing: {},
        fetch_after=lambda: {"COMI": recovered},
        now_fn=lambda: NOW)
    assert out["COMI"]["live_features_verified"] is True
    assert out["COMI"]["price_as_of_verified"] is True
    assert diag["screener_after_recovered"] == 1


def test_first_scan_delay_window_is_labelled_not_opened():
    # 10:15 Cairo, zero validated: the 900s-delayed feed cannot have an
    # in-session observation before 10:15, so this is labelled pending --
    # and nothing is marked verified.
    at_1015 = datetime(2026, 12, 28, 10, 15, tzinfo=CAIRO).astimezone(timezone.utc)
    diag = {}
    eng._egx_delay_window_diagnostics(at_1015, 0, diag)
    assert diag["delay_window_pending"] is True
    assert diag["delay_window_expected_from"].startswith("2026-12-28T10:15")
    assert diag["validated_rows"] == 0
    assert diag["mismatch_by_field"] == {}

    # Same zero later in the session is a real problem, not the delay window.
    diag = {}
    eng._egx_delay_window_diagnostics(NOW + timedelta(hours=1), 0, diag)
    assert diag["delay_window_pending"] is False

    # Data present at 10:15 -> not pending.
    diag = {}
    eng._egx_delay_window_diagnostics(at_1015, 140, diag)
    assert diag["delay_window_pending"] is False


def test_pre_open_quote_never_validates_at_first_scan():
    # A quote whose lp_time is still pre-open (delayed feed not yet in the
    # session) is rejected by the untouched freshness gate even if its
    # OHLCV sits inside the bracket.
    at_1015 = datetime(2026, 12, 28, 10, 15, tzinfo=CAIRO).astimezone(timezone.utc)
    pre_open = datetime(2026, 12, 28, 9, 59, tzinfo=CAIRO).astimezone(timezone.utc)
    diag = {}
    out = eng._combine_egx_quote_and_features(
        {"COMI": _screener_row()},
        {"COMI": _quote(price_as_of=pre_open.isoformat())},
        at_1015, screener_after={"COMI": _after_row()}, diagnostics=diag)
    assert out["COMI"]["live_features_verified"] is False
    assert diag["feature_match_attempted"] == 0
