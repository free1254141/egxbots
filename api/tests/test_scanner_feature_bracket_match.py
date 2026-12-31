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
from types import SimpleNamespace
from unittest.mock import patch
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


def test_exact_post_rollover_uses_only_the_matched_row_features():
    quote = _quote()
    old_bar = _screener_row(open=9.20, low=9.10, volume=850_000, rsi_14=80., ema_10=8.00)
    fields = {key: quote[key] for key in ("open", "high", "low", "close", "volume", "change_pct")}
    current_bar = _screener_row(**fields, rsi_14=42., ema_10=9.85)
    out = eng._combine_egx_quote_and_features(
        {"COMI": old_bar}, {"COMI": quote}, NOW, screener_after={"COMI": current_bar})
    assert out["COMI"]["live_features_verified"] is True
    assert out["COMI"]["rsi_14"] == 42.
    assert out["COMI"]["ema_10"] == 9.85
    out = eng._combine_egx_quote_and_features(
        {"COMI": old_bar}, {"COMI": quote}, NOW,
        screener_after={"COMI": dict(current_bar, ema_10=0.)})
    assert out["COMI"]["live_features_verified"] is False


def test_inexact_post_quote_features_cannot_supply_causal_pre_quote_features():
    out = eng._combine_egx_quote_and_features(
        {"COMI": _screener_row(ema_10=0.)}, {"COMI": _quote()}, NOW,
        screener_after={"COMI": _after_row()})
    assert out["COMI"]["live_features_verified"] is False


def test_opening_recovery_crosses_unchanged_quorum_with_exact_session_rollover():
    now = datetime(2026, 12, 30, 10, 15, 30, tzinfo=CAIRO).astimezone(timezone.utc)
    symbols = [f"S{i:03d}" for i in range(178)]
    initial_quote = _quote(price_as_of=(now - timedelta(minutes=15)).isoformat())
    renewed_quote = dict(initial_quote, volume=145_000.,
                         price_as_of=(now - timedelta(minutes=15) + timedelta(seconds=5)).isoformat())
    old = {s: _screener_row(open=9.10, low=9.00, volume=800_000.) for s in symbols}
    current = {s: _screener_row(**{k: renewed_quote[k] for k in
                                  ("open", "high", "low", "close", "volume", "change_pct")},
                                rsi_14=41.) for s in symbols}
    steps = []
    diag = {}

    def quotes(targets, *args):
        steps.append(len(targets))
        selected = renewed_quote if args else initial_quote
        return {sym: selected for sym in targets}

    def screener(*args):
        steps.append("screener")
        return current if args else old

    out = eng._fetch_egx_bracketed_snapshot(
        old, symbols, diag, fetch_quotes=quotes, fetch_after=screener,
        now_fn=lambda: now, entry_symbols=symbols, required_entry_overlay=115,
        fetch_recovery_quotes=quotes, fetch_recovery_after=screener)
    assert steps == [178, "screener", 150, "screener"]
    assert diag["entry_overlay_initial"] == 0
    assert diag["entry_overlay_recovery"]["recovered"] == 150
    assert sum(row["live_features_verified"] is True for row in out.values()) == 150
    assert out["S000"]["rsi_14"] == 41.
    assert out["S000"]["price_as_of"] == renewed_quote["price_as_of"]
    assert out["S150"]["live_features_verified"] is False


def test_recovery_only_uses_fresh_unmatched_entry_universe_and_keeps_verified_rows():
    symbols = [f"S{i:03d}" for i in range(180)]
    generic = _quote()
    known = dict(generic, live_features_verified=True, rsi_14=43.)
    snapshot = {s: known if i < 109 else generic for i, s in enumerate(symbols)}
    snapshot["NOT_IN_INDICATORS"] = known
    before = {s: _screener_row() for s in symbols}
    after = {s: _after_row() for s in symbols}
    requested = []
    diag = {}

    def fetch(targets, _diag):
        requested.extend(targets)
        # Two failures remain risk-only: a stale quote and a backwards timestamp.
        return {s: (generic if s not in {"S109", "S110"} else
                    dict(generic, price_as_of=(OBSERVED - timedelta(
                        minutes=13 if s == "S109" else 1)).isoformat())) for s in targets}

    result = eng._recover_egx_entry_overlay(
        snapshot, before, symbols, 115, diag, fetch_quotes=fetch,
        fetch_after=lambda _: after, now_fn=lambda: NOW)
    assert len(requested) == 50
    assert set(requested).isdisjoint(symbols[:109])
    assert diag["entry_overlay_initial"] == 109
    assert diag["entry_overlay_recovery"]["recovered"] == 48
    assert result["S000"] is known
    assert result["S109"] is generic and result["S110"] is generic
    assert sum(result[s]["live_features_verified"] is True for s in symbols) == 157


def test_no_recovery_after_close_without_quorum_potential_or_on_provider_failure():
    symbols = [f"S{i:03d}" for i in range(125)]
    before = {s: _screener_row() for s in symbols}
    options = [
        (NOW, {s: _quote(live_features_verified=True) for s in symbols}, {}),
        (NOW, {s: _quote() for s in symbols[:110]}, {}),
        (NOW, {s: _quote() for s in symbols}, {"quote_error": "HTTP_429"}),
        (NOW, {s: _quote() for s in symbols}, {"screener_after_error": "HTTP_403"}),
        (datetime(2026, 12, 28, 14, 33, tzinfo=CAIRO), {s: _quote() for s in symbols}, {}),
    ]

    def blocked(*_):
        raise AssertionError("provider must not be queried")

    for now, quotes, diag in options:
        assert eng._recover_egx_entry_overlay(
            quotes, before, symbols, 115, diag, fetch_quotes=blocked,
            fetch_after=blocked, now_fn=lambda: now) is quotes


def test_recovery_does_not_treat_unresolved_provider_disagreement_as_entry():
    now = NOW - timedelta(minutes=5)
    symbols = [f"S{i:03d}" for i in range(130)]
    quotes = {s: _quote(price_as_of=(now - timedelta(minutes=15)).isoformat()) for s in symbols}
    before = {s: _screener_row(open=9.10, low=9.00, volume=800_000.) for s in symbols}
    diag = {}
    result = eng._recover_egx_entry_overlay(
        quotes, before, symbols, 115, diag, fetch_quotes=lambda *_: quotes,
        fetch_after=lambda _: before, now_fn=lambda: now)
    assert result == quotes
    assert diag["entry_overlay_recovery"]["recovered"] == 0


def test_rate_limit_retries_bounded_and_does_not_trigger_legacy_request():
    class FakeQuery:
        calls = 0
        column_counts = []

        def set_markets(self, _):
            return self

        def select(self, *columns):
            self.__class__.column_counts.append(len(columns))
            return self

        def limit(self, _):
            return self

        def get_scanner_data(self):
            self.__class__.calls += 1
            failure = RuntimeError("synthetic upstream rate limit")
            failure.response = SimpleNamespace(status_code=429, headers={})
            raise failure

    diag = {}
    with patch.dict("sys.modules", {"tradingview_screener": SimpleNamespace(Query=FakeQuery)}), \
            patch.object(eng.time, "sleep", lambda _s: None):
        rows, _ = eng._fetch_tv_screener_snapshot("egypt", 350, diag)
    # Bounded retry of the identical request, never the legacy column shape,
    # and still fail-closed (rows None) when every attempt is denied.
    assert rows is None and FakeQuery.calls == 3
    assert len(set(FakeQuery.column_counts)) == 1
    assert diag["screener_error"] == "HTTP_429"
    assert diag["screener_error_attempts"] == 3


def test_transient_403_then_success_recovers_snapshot():
    class FakeFrame:
        empty = False
        columns = []

        def iterrows(self):
            yield 0, {"name": "COMI", "close": 10.0, "open": 9.95,
                      "high": 10.10, "low": 9.90, "change": 1.0,
                      "volume": 100_000.0, "RSI": 55.0, "EMA10": 9.8,
                      "EMA20": 9.7, "EMA50": 9.5, "BB.upper": 10.4,
                      "relative_volume_10d_calc": 1.2}

    class FakeQuery:
        calls = 0

        def set_markets(self, _):
            return self

        def select(self, *_):
            return self

        def limit(self, _):
            return self

        def get_scanner_data(self):
            self.__class__.calls += 1
            if self.__class__.calls == 1:
                failure = RuntimeError("synthetic transient denial")
                failure.response = SimpleNamespace(status_code=403, headers={})
                raise failure
            return None, FakeFrame()

    diag = {}
    with patch.dict("sys.modules", {"tradingview_screener": SimpleNamespace(Query=FakeQuery)}), \
            patch.object(eng.time, "sleep", lambda _s: None):
        rows, info = eng._fetch_tv_screener_snapshot("egypt", 350, diag)
    assert FakeQuery.calls == 2
    assert rows is not None and rows["COMI"]["close"] == 10.0
    assert info["failure"] is None
    assert "screener_error" not in diag
    assert diag["screener_error_attempts"] == 2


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
