"""Reproduce Jan 1 live audit regressions without DB, network or LLM calls."""
import pytest

from api.agentic_chat.domain_facts import (
    portfolio_ma_buckets, profitability_basis, sector_volume_snapshot, technical_scan_scope,
)
from api.agentic_chat.output_guard import (
    _fix_multi_stock_ratio_claims, _fix_scoped_market_claims,
    _fix_portfolio_ma_counts, verify_and_guard_reply,
)

DAY = "2026-12-31"
STAMP = DAY + "T13:01:22.123456+00:00"


def pos(symbol, price, e50, e200, **kw):
    return {"symbol": symbol, "last_price": price, "ema_50": e50, "ema_200": e200,
            "price_as_of": DAY, "ema_as_of": DAY, **kw}


def test_fourteen_positions_exclusive_buckets_and_real_reply():
    positions = [pos("A"+str(i), 30, 20, 10) for i in range(3)]
    positions += [pos("VALU", 15, 10, 20), pos("AMOC", 15, 20, 10)]
    positions += [pos("B"+str(i), 5, 10, 20) for i in range(9)]
    snapshot = portfolio_ma_buckets(positions)
    assert snapshot["positions_count"] == 14
    assert sum(g["count"] for g in snapshot["buckets"].values()) == 14
    assert snapshot["buckets"]["below_both"]["count"] == 9
    assert snapshot["buckets"]["above_both"]["count"] == 3
    reply = ("3 فوق EMA50 وEMA200 معاً؛ VALU فوق EMA50 وتحت EMA200؛ "
             "AMOC تحت EMA50 وفوق EMA200؛ الباقي (10 أسهم) تحت المتوسطين.\nتحليل المخاطر قائم.")
    fixed, warnings = _fix_portfolio_ma_counts(reply, [{"portfolio_ma_buckets": snapshot}])
    assert "الباقي (9 أسهم)" in fixed and "10 أسهم" not in fixed
    assert "تحليل المخاطر قائم." in fixed
    assert "portfolio_ma_count_corrected:below_both" in warnings
    actual = verify_and_guard_reply(reply, [{"portfolio_ma_buckets": snapshot}], market="EGX")
    assert "الباقي (9 أسهم)" in actual["reply"]


def test_missing_boundary_stale_and_rights_do_not_drop_holdings():
    positions = [pos("BOUND", 10, 10, 20), pos("MISS", None, 10, 20),
                 pos("STALE", 10, 5, 5), pos("RIGHT", 10, 5, 5, profit_comparable=False)]
    positions[2]["ema_as_of"] = "2026-12-30"
    b = portfolio_ma_buckets(positions)["buckets"]
    assert b["at_boundary"]["count"] == 1
    assert b["unknown"]["count"] == 3
    assert sum(row["count"] for row in b.values()) == 4


def test_valid_reply_unchanged_and_scheduled_same_guard():
    snapshot = portfolio_ma_buckets([pos("ABC", 2, 3, 4)])
    good = "1 سهم تحت EMA50 وEMA200؛ تابع الدعم."
    payload = [{"scheduled_portfolio": {"portfolio_ma_buckets": snapshot}}]
    assert _fix_portfolio_ma_counts(good, payload) == (good, [])
    changed, w = _fix_portfolio_ma_counts("٢ أسهم تحت EMA50 وEMA200", payload)
    assert "1 أسهم" in changed and w


def heat(symbol, sector, volume, stamp=STAMP):
    return {"symbol": symbol, "sector": sector, "volume": volume, "captured_at": stamp}


def test_sector_rank_uses_atomic_cohort_not_examples_older_or_unknown():
    rows = [heat("BANK1", "Finance", 100), heat("BANK2", "Finance", 50),
            heat("MIPH", "Health Tech", 20), heat("MISSING", "Speculative Sector", 1000),
            heat("ZERO", "Finance", 0), heat("OLD", "Health Tech", 9999, DAY+"T10:00:00Z")]
    out = sector_volume_snapshot(rows, DAY)
    assert out["leaders"] == ["Finance"] and out["leader_volume"] == 150
    assert out["observed_symbols"] == 5
    assert out["positive_volume_symbols"] == 4
    assert out["unclassified_positive_volume_symbols"] == 1
    assert not out["whole_market_verified"]
    p = {"sector_activity": out, "market_movers_scope_ar": "عينة",
         "breadth_scope_ar": "الاتساع يخص العينة فقط"}
    bad = "أنشط قطاع في آخر جلسة: الأدوية.\nMIPH الأعلى في السوق.\n95 سهم صاعد و129 هابط."
    fixed, warnings = _fix_scoped_market_claims(bad, [p])
    assert "Finance" in fixed and "الأدوية" not in fixed
    assert "الأعلى في السوق" not in fixed
    assert "95 سهم صاعد و129 هابط" in fixed
    assert "الاتساع يخص العينة فقط" in fixed
    assert warnings


def test_sector_duplicate_conflicting_timestamp_or_stale_fail_closed():
    assert sector_volume_snapshot([heat("A","Bank",1), heat("A","Health",4)], DAY) is None
    assert sector_volume_snapshot([heat("A","Bank",1,"2026-12-30T13:00:00Z")], DAY) is None
    assert sector_volume_snapshot([heat("A","Bank",0)], DAY) is None
    assert sector_volume_snapshot([heat(str(i),"Bank",10) for i in range(501)], DAY) is None


def test_scope_tracks_limited_filtered_result_and_no_unsupported_sector():
    rows = [{"symbol": "A", "date": DAY}, {"symbol": "B", "date": "2026-12-30"}]
    p = {"scan_scope": technical_scan_scope(30, rows, "momentum_and_volume", True)}
    assert p["scan_scope"]["returned_stocks"] == 2
    assert p["scan_scope"]["dates"] == ["2026-12-30", DAY]
    assert not p["scan_scope"]["whole_market_verified"]
    reply = "أنشط قطاع: الأدوية.\nMIPH الأعلى في السوق."
    corrected, w = _fix_scoped_market_claims(reply, [p])
    assert "لا تتوفر" in corrected and "30 صف مرشح" in corrected and w
    assert _fix_scoped_market_claims("MIPH من نتائج المسح.", [p]) == ("MIPH من نتائج المسح.", [])


def test_zero_or_equal_profitability_is_not_sign_conflict():
    assert not profitability_basis(0, None, -0.173, None)["conflicts"]
    assert not profitability_basis(2050271, None, 0.173, None)["conflicts"]


@pytest.mark.parametrize("payload", [
    {"stocks": [{"symbol":"MPCO","close":4.0,"fundamentals":{"eps":-.173,"net_income":2050271}}]},
    {"stocks": [{"symbol":"MPCO","close":4.0,"profitability_basis":profitability_basis(2050271,None,-.173,None)}]},
])
def test_negative_eps_positive_ni_conflict_never_overwritten(payload):
    correct = "MPCO: بيانات ربحية غير متسقة؛ EPS -0.173 وصافي الربح 2050271."
    assert _fix_multi_stock_ratio_claims(correct, [payload]) == (correct, [])
    bad = "MPCO: ربحية سلبية، شركة خاسرة حالياً؛ EPS -0.173."
    fixed, warnings = _fix_multi_stock_ratio_claims(bad, [payload])
    assert "متعارضة" in fixed and "شركة خاسرة" not in fixed
    assert "EPS -0.173" in fixed
    assert "profitability_direction_unverified:MPCO" in warnings
    actual = verify_and_guard_reply(bad, [payload], market="EGX")
    assert "متعارضة" in actual["reply"]


def test_no_conflict_synthesized_across_independent_records():
    payloads = [{"stocks": [{"symbol":"ABC","close":4.0,"eps":-.2}]},
                {"stocks": [{"symbol":"ABC","close":4.0,"net_income":42}]}]
    good = "ABC: ربحية السهم سالبة."
    assert _fix_multi_stock_ratio_claims(good, payloads) == (good, [])


def test_already_scoped_sector_and_non_directional_profit_claims_preserved():
    activity = sector_volume_snapshot([heat("B", "Finance", 90)], DAY)
    p = {"market_movers_scope_ar": "عينة", "sector_activity": activity}
    good = "أعلى قطاع بحجم الوحدات في اللقطة هو Finance."
    assert _fix_scoped_market_claims(good, [p]) == (good, [])
    good = "MIPH ليس الأعلى في السوق."
    assert _fix_scoped_market_claims(good, [p]) == (good, [])
    good = "MPCO: ربحية السهم سالبة (EPS -0.173)، لا يمكن الجزم بأن الشركة خاسرة."
    p = {"stocks": [{"symbol": "MPCO", "close": 4, "profitability_basis": profitability_basis(2050271, None, -.173, None)}]}
    assert _fix_multi_stock_ratio_claims(good, [p]) == (good, [])


def test_actual_market_tool_dedupes_symbols_raw_sign_and_labels_scope(monkeypatch):
    from api.agentic_chat import tools_execution as te
    from test_chat_audit_2026_12_09_fixes import _FilteringSB
    # Scope and raw signs, not an official complete-market count.
    rows = [
        {"symbol": "A", "exchange": "EGX", "date": DAY, "close": 3.0, "change_pct": .001},
        {"symbol": "A", "exchange": "EGX", "date": DAY, "close": 3.0, "change_pct": .001},
        {"symbol": "B", "exchange": "EGX", "date": DAY, "close": 4.0, "change_pct": -1},
        {"symbol": "C", "exchange": "EGX", "date": DAY, "close": 2.0, "change_pct": -1},
        {"symbol": "C", "exchange": "EGX", "date": DAY, "close": 2.0, "change_pct": 1},
        {"symbol": "OLD", "exchange": "EGX", "date": "2026-12-30", "close": 2.0, "change_pct": 2},
    ]
    fake = _FilteringSB({
        "market_cache": [{"cache_key": "market_status_Egypt", "payload": {}}],
        "stock_prices": [{"symbol": "EGX30", "exchange": "INDX", "date": DAY, "close": 50000}],
        "stock_technical_indicators": rows,
    })
    monkeypatch.setattr(te, "_get_sb", lambda: fake)
    monkeypatch.setattr(te, "_get_tool_cached", lambda *_: None)
    monkeypatch.setattr(te, "_set_tool_cached", lambda *_: None)
    result = te._sync_get_market("EGX")
    assert result["breadth"] == {"advancing": 1, "declining": 1, "unchanged": 0, "total_stocks": 2}
    assert "2 رمزاً" in result["breadth_scope_ar"]
    assert "ليس تعداداً كاملاً" in result["breadth_scope_ar"]
    assert result["sector_activity"] is None
