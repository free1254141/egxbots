"""EGX November model input regression: compute index return before alignment."""
import numpy as np
import pandas as pd
import pytest
from api.train_exchange_model import add_market_context


def test_market_return_matches_training_and_is_causal_on_sparse_stock_dates():
    idx = pd.date_range("2026-01-01", periods=5)
    close = pd.Series([100., 110., 121., 100., 90.], index=idx)
    market = pd.DataFrame({"close":close})
    stocks = pd.DataFrame({"close":[20., 22., 23.]}, index=idx[[0,2,3]])
    supplied = market.assign(egx30_return=close.pct_change(fill_method=None).fillna(0.0))
    a = add_market_context(stocks.copy(), market.copy())
    b = add_market_context(stocks.copy(), supplied.copy())
    np.testing.assert_allclose(a["egx30_return"], b["egx30_return"])
    np.testing.assert_allclose(a["egx30_return"], [0., .10, 100/121-1])
    # A stock that skipped an index session must not get a two-day return.
    assert not np.isclose(a["egx30_return"].iloc[1], .21)
    assert "egx30_return" not in market
    prefix = add_market_context(stocks.iloc[:2].copy(), market.iloc[:3].copy())
    np.testing.assert_allclose(a["egx30_return"].iloc[:2],prefix["egx30_return"])


def test_supplied_training_index_return_not_recomputed():
    idx=pd.date_range("2026-01-01",periods=3)
    market=pd.DataFrame({"close":[100.,101.,102.],"egx30_return":[0.,.01,.0099009901]},index=idx)
    result=add_market_context(pd.DataFrame({"close":[35.,32.,33.]},index=idx),market)
    np.testing.assert_allclose(result["egx30_return"],market["egx30_return"])


@pytest.mark.parametrize("invalid", [np.nan, 0.0, -1.0, np.inf])
def test_market_return_does_not_invent_data_across_missing_index_close(invalid):
    idx=pd.date_range("2026-01-01",periods=3)
    market=pd.DataFrame({"close":[100.,invalid,110.]},index=idx)
    result=add_market_context(pd.DataFrame({"close":[9.,10.,11.]},index=idx),market)
    assert pd.isna(result["egx30_return"].iloc[1]) and pd.isna(result["egx30_return"].iloc[2])
