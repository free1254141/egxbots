"""Medium-scan rejection reasons must reach ``top_model_scores``.

Regression coverage for the audit gap where ``scan_health.top_model_scores``
kept only symbol/probability/model_buy, dropping why each top candidate was
rejected. These tests pin both halves of the fix: the reason is recorded,
and the selection itself is unchanged (rejected stays rejected, a passing
candidate is still selected).
"""

import json

import numpy as np
import pandas as pd

import api.routers.scan_ai_fast as scan_mod


class _DummyProbaModel:
    def __init__(self, prob):
        self._prob = prob

    def predict_proba(self, X):
        p1 = np.full(len(X), self._prob, dtype=float)
        return np.column_stack([1.0 - p1, p1])


# Quality-gate inputs that pass every condition; individual tests break one.
_PASSING_QUALITY = {
    "EMA_50_Ratio": 0.05,
    "SMA_50_Ratio": 0.04,
    "RSI": 55.0,
    "ADX_14": 25.0,
    "CMF_20": 0.10,
    "MM_Distribution": 0.10,
    "R_VOL": 1.20,
    "feat_rel_strength": 0.02,
    "feat_52w_position": 0.80,
}


def _candidate_frame(**quality_overrides):
    quality = {**_PASSING_QUALITY, **quality_overrides}
    dates = pd.date_range("2025-01-01", periods=70, freq="B")
    data = {
        "Open": np.full(70, 10.0),
        "High": np.full(70, 10.5),
        "Low": np.full(70, 9.8),
        "Close": np.full(70, 10.2),
        "Volume": np.full(70, 100_000.0),
        "f1": np.full(70, 1.0),
    }
    for column, value in quality.items():
        data[column] = np.full(70, value, dtype=float)
    return pd.DataFrame(data, index=dates)


def _run_candidate(monkeypatch, *, symbol, df, news_sentiment):
    monkeypatch.setattr(
        scan_mod, "_is_stock_active", lambda raw, current_date=None: (True, "Active")
    )
    monkeypatch.setattr(
        scan_mod, "_get_data_with_indicators_cached", lambda sym, ex, raw, fn: raw.copy()
    )
    monkeypatch.setattr(
        scan_mod, "_get_massive_features_cached", lambda sym, ex, feat: feat
    )
    monkeypatch.setattr(scan_mod, "prepare_for_ai", lambda feat, **kwargs: feat)
    monkeypatch.setattr(
        scan_mod,
        "get_distribution_gate",
        lambda row: {
            "blocked": False,
            "reason": None,
            "mm_distribution": 0.10,
            "cmf_20": 0.10,
            "cmf_threshold": -0.10,
        },
    )
    monkeypatch.setattr(
        scan_mod.stock_ai, "_get_latest_news_sentiment", lambda sym: news_sentiment
    )
    # Post-selection scoring stubs so a passing candidate can be selected.
    monkeypatch.setattr(scan_mod, "calculate_acceleration_score", lambda candidate: 80)
    monkeypatch.setattr(scan_mod, "calculate_momentum_sentiment", lambda candidate: 50)
    monkeypatch.setattr(
        scan_mod,
        "calculate_dynamic_risk",
        lambda **kwargs: {
            "target_price": 11.0,
            "stop_loss": 9.5,
            "risk_profile": "test",
            "risk_profile_ar": "test",
            "target_pct": 2.0,
            "stop_loss_pct": 1.0,
        },
    )
    monkeypatch.setattr(scan_mod, "get_top_reasons", lambda model, predictors: [])

    diagnostic = {"status": "pending"}
    result = scan_mod._process_symbol(
        sym=symbol,
        ex="EGX",
        name=symbol,
        df=df,
        model=_DummyProbaModel(0.90),
        predictors=["f1"],
        min_precision=0.0,
        buy_threshold=0.45,
        diagnostic=diagnostic,
    )
    return result, diagnostic


def test_stock_quality_rejection_records_failed_condition_value_and_threshold(monkeypatch):
    # ADX 12 < 18 and R_VOL 0.5 < 0.90: both must be recorded, in gate order.
    result, diagnostic = _run_candidate(
        monkeypatch,
        symbol="QUAL",
        df=_candidate_frame(ADX_14=12.0, R_VOL=0.5),
        news_sentiment={
            "negative_flag": 0,
            "sentiment_score": 0.0,
            "news_count": 0,
            "positive_flag": 0,
        },
    )

    # Selection unchanged: still rejected.
    assert result is None
    assert diagnostic["status"] == "evaluated"
    assert diagnostic["rejection"] == "stock_quality"
    assert diagnostic["reason_code"] == "stock_quality:adx_14"
    assert diagnostic["rejection_detail"] == {
        "failed_conditions": [
            {"condition": "adx_14", "value": 12.0, "threshold": 18.0},
            {"condition": "r_vol", "value": 0.5, "threshold": 0.90},
        ]
    }

    top = scan_mod._top_model_scores({"QUAL": diagnostic})
    assert top == [
        {
            "symbol": "QUAL",
            "probability": 0.90,
            "model_buy": True,
            "rejection": "stock_quality",
            "reason_code": "stock_quality:adx_14",
            "rejection_detail": diagnostic["rejection_detail"],
        }
    ]
    # scan_health is persisted as jsonb; the enriched row must serialize.
    json.dumps(top)


def test_news_veto_rejection_records_flag_score_and_news_count(monkeypatch):
    result, diagnostic = _run_candidate(
        monkeypatch,
        symbol="NEWS",
        df=_candidate_frame(),
        news_sentiment={
            "negative_flag": 1,
            "sentiment_score": -0.72,
            "news_count": 4,
            "positive_flag": 0,
        },
    )

    # Selection unchanged: still vetoed even though quality would pass.
    assert result is None
    assert diagnostic["status"] == "evaluated"
    assert diagnostic["rejection"] == "sentiment"
    assert diagnostic["reason_code"] == "sentiment:negative_flag"
    assert diagnostic["rejection_detail"] == {
        "negative_flag": 1,
        "sentiment_score": -0.72,
        "news_count": 4,
    }

    top = scan_mod._top_model_scores({"NEWS": diagnostic})
    assert len(top) == 1
    assert top[0]["rejection"] == "sentiment"
    assert top[0]["reason_code"] == "sentiment:negative_flag"
    assert top[0]["rejection_detail"] == diagnostic["rejection_detail"]
    json.dumps(top)


def test_passing_candidate_is_still_selected_with_no_rejection(monkeypatch):
    result, diagnostic = _run_candidate(
        monkeypatch,
        symbol="PASS",
        df=_candidate_frame(),
        news_sentiment={
            "negative_flag": 0,
            "sentiment_score": 0.30,
            "news_count": 2,
            "positive_flag": 1,
        },
    )

    # Selection unchanged: still selected.
    assert result is not None
    assert result["symbol"] == "PASS"
    assert result["signal"] == "BUY"
    assert diagnostic["rejection"] == "none"
    assert diagnostic["reason_code"] == "none"
    assert diagnostic["rejection_detail"] is None

    top = scan_mod._top_model_scores({"PASS": diagnostic})
    assert top[0]["rejection"] == "none"
    assert top[0]["reason_code"] == "none"
    assert top[0]["rejection_detail"] is None


def test_top_model_scores_keeps_reason_for_every_evaluated_candidate():
    diagnostics = {
        "LOW": {
            "status": "evaluated",
            "probability": 0.20,
            "model_buy": False,
            "rejection": "model_threshold",
            "reason_code": "model_threshold:probability_below_threshold",
            "rejection_detail": {
                "condition": "probability",
                "value": 0.20,
                "threshold": 0.45,
            },
        },
        "SKIP": {"status": "filtered", "rejection": "liquidity"},
    }

    top = scan_mod._top_model_scores(diagnostics)

    assert [row["symbol"] for row in top] == ["LOW"]
    assert top[0]["rejection"] == "model_threshold"
    assert top[0]["reason_code"] == "model_threshold:probability_below_threshold"
    assert top[0]["rejection_detail"]["threshold"] == 0.45
