"""
Deterministic offline regression tests for the 2026-12-13 ARTORO AI Chat audit P1-P3 fixes:
1. get_stock_levels pre-synthesis validation checks 'levels' alongside 'stocks' (fixes 100% crash).
2. _sync_get_fair_value returns all requested symbols up to 25 without truncating at default limit=10.
3. build_analysis_cache_key isolates speculative/number-scoped queries from vip_open_recommendations.
4. native_telegram_vip_chat serializes concurrent turns per tg_user_id and reloads committed history.
5. scheduled_automations_worker blocks random-stock injection for empty portfolios & coalesces public snapshots via SingleFlight.
6. output_guard._fix_fair_value_direction_inversion fixes inverted 'القيمة العادلة أعلى/أقل من السعر' clauses safely.
7. portfolio_or_optimizer exposes unchangedHeldValue vs total retained holdings in budgetReconciliationAr.
"""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pytest


def test_validate_tool_results_accepts_get_stock_levels_and_keeps_mismatch_guard():
    from api.agentic_chat.pipeline import _validate_tool_results_before_synthesis

    # 1. get_stock_levels returns {"status": "success", "levels": [...]} (not "stocks")
    prepared = [(0, "get_stock_levels", {"symbols": ["EFIC", "LCSW", "ORHD"], "market": "EGX"})]
    results = [{
        "status": "success",
        "levels": [
            {"symbol": "EFIC", "close": 152.10, "resistance_1": 173.0},
            {"symbol": "LCSW", "close": 37.60, "resistance_1": 44.38},
            {"symbol": "ORHD", "close": 10.65, "resistance_1": 11.41},
        ],
    }]
    assert _validate_tool_results_before_synthesis(prepared, results, {0: prepared[0][2]}) is None

    # 2. Arabic alias / .CA suffix on requested symbol normalizes cleanly against returned ticker
    prep_ar = [(0, "get_stock", {"symbol": "فوري", "market": "EGX"})]
    res_ar = [{"status": "success", "stocks": [{"symbol": "FWRY", "close": 18.50}]}]
    assert _validate_tool_results_before_synthesis(prep_ar, res_ar, {0: prep_ar[0][2]}) is None

    prep_suffix = [(0, "get_stock_levels", {"symbols": ["COMI.CA"], "market": "EGX"})]
    res_suffix = [{"status": "success", "levels": [{"symbol": "COMI", "close": 126.0}]}]
    assert _validate_tool_results_before_synthesis(prep_suffix, res_suffix, {0: prep_suffix[0][2]}) is None

    # 3. Real mismatch (CRST requested -> IRON returned) MUST still be blocked
    prep_bad = [(0, "get_stock", {"symbol": "CRST", "market": "EGX"})]
    res_bad = [{"status": "success", "stocks": [{"symbol": "IRON", "close": 24.25}]}]
    err_bad = _validate_tool_results_before_synthesis(prep_bad, res_bad, {0: prep_bad[0][2]})
    assert err_bad is not None and "CRST" in err_bad and "IRON" in err_bad

    # 4. Empty levels for requested ticker MUST still be blocked
    prep_empty = [(0, "get_stock_levels", {"symbols": ["ZZZZ"], "market": "EGX"})]
    res_empty = [{"status": "success", "levels": []}]
    assert _validate_tool_results_before_synthesis(prep_empty, res_empty, {0: prep_empty[0][2]}) is not None

    # 5. Short-circuited dedupe results MUST pass cleanly without triggering false missing error
    prep_dedupe = [
        (0, "get_stock", {"symbol": "IFAP", "market": "EGX"}),
        (1, "get_stock_levels", {"symbols": ["IFAP"], "market": "EGX"}),
    ]
    res_dedupe = [
        {"status": "success", "stocks": [{"symbol": "IFAP", "close": 16.71}]},
        {"status": "already_included_in_get_stock", "note": "already included"},
    ]
    assert _validate_tool_results_before_synthesis(prep_dedupe, res_dedupe, {0: prep_dedupe[0][2], 1: prep_dedupe[1][2]}) is None


def test_sync_get_fair_value_does_not_truncate_20_explicit_symbols(monkeypatch):
    import api.agentic_chat.tools_execution as te

    syms_20 = [
        "SVCE", "EGCH", "CNFN", "BTFH", "ELWA", "NARE", "GDWA", "UEGC", "LCSW", "MASR",
        "ASPI", "GBCO", "HRHO", "PRDC", "BONY", "ORWE", "SMFR", "MOED", "EMFD", "ELKA",
    ]
    ti_rows = [
        {
            "symbol": s,
            "close": 10.0 + idx,
            "change_pct": 0.5,
            "vwap_20": 10.0 + idx,
            "ema_50": 10.0 + idx,
            "ema_200": 10.0 + idx,
            "date": "2026-12-13",
        }
        for idx, s in enumerate(syms_20)
    ]
    fund_rows = [
        {
            "symbol": s,
            "data": {"eps": 2.0, "bookValue": 12.0, "roe": 0.16, "pe": 5.0 + idx * 0.2, "pb": 0.9},
        }
        for idx, s in enumerate(syms_20)
    ]

    class _FakeTable:
        def __init__(self, tbl: str):
            self.tbl = tbl

        def select(self, *_a):
            return self

        def eq(self, *_a):
            return self

        def in_(self, *_a):
            return self

        def order(self, *_a, **_kw):
            return self

        def limit(self, *_a):
            return self

        def execute(self):
            if self.tbl == "stock_technical_indicators":
                return SimpleNamespace(data=ti_rows)
            if self.tbl == "stock_fundamentals":
                return SimpleNamespace(data=fund_rows)
            if self.tbl == "stock_prices":
                return SimpleNamespace(data=[])
            return SimpleNamespace(data=[])

    class _FakeSb:
        def from_(self, tbl: str):
            return _FakeTable(tbl)

    monkeypatch.setattr(te, "_get_sb", lambda: _FakeSb())
    monkeypatch.setattr(te, "_resolve_symbol_display_names", lambda s, _m: (s, s))

    # Specific 20-stock request with default limit=10 -> must return ALL 20 symbols
    res_20 = te._sync_get_fair_value(symbols=syms_20, mode="specific_stocks", limit=10, market="EGX")
    assert res_20["status"] == "success"
    returned_syms = [item["symbol"] for item in res_20["fair_value_stocks"]]
    assert len(returned_syms) == 20
    assert set(returned_syms) == set(syms_20)

    # Screening mode (symbols=None) MUST still respect limit=10
    monkeypatch.setattr(te, "_get_latest_table_date", lambda *_a: "2026-12-13")
    res_screen = te._sync_get_fair_value(symbols=None, mode="screen_undervalued", limit=10, market="EGX")
    assert res_screen["status"] == "success"
    assert len(res_screen["fair_value_stocks"]) == 10


def test_analysis_cache_separates_speculative_requests_from_open_recs():
    from api.agentic_chat.analysis_cache import build_analysis_cache_key

    assert build_analysis_cache_key("رشح لى 3 اسهم للمضاربة") is None
    assert build_analysis_cache_key("رشحلي اسهم سريعة النهارده") is None
    assert build_analysis_cache_key("رشح لي سهم بـ 5000 جنيه") is None
    assert build_analysis_cache_key("هات كل التوصيات المفتوحة حالياً") == "vip_open_recommendations"
    assert build_analysis_cache_key("اى وضع السوق") == "vip_market_summary"
    assert build_analysis_cache_key("ايه وضع السوق") == "vip_market_summary"


def test_telegram_per_user_lock_serializes_concurrent_messages(monkeypatch):
    import api.native_telegram_vip_chat as ntvc
    import api.agentic_chat.auth_guard as auth_guard
    import api.agentic_chat.pipeline as pipe

    stored_history = []
    hist_lock = threading.Lock()
    seen_histories_on_turn2 = []

    monkeypatch.setattr(
        ntvc,
        "_resolve_telegram_user",
        lambda *_a, **_kw: {
            "linked": True,
            "linked_user_id": "u-race-1",
            "display_name": "Tester",
            "is_pro": True,
            "is_admin": False,
            "used": 1,
            "limit": 350,
            "remaining": 349,
            "period": "monthly",
            "has_user_rules": False,
            "quota_fetch_failed": False,
            "state_fetch_failed": False,
            "state_row": {"chat_history": list(stored_history)},
        },
    )
    monkeypatch.setattr(auth_guard, "check_and_consume_quota", lambda *_a, **_kw: (True, 348, 350, None))
    monkeypatch.setattr(ntvc, "_load_recent_session_history_from_db", lambda *_a, **_kw: list(stored_history))

    def _fake_supa(endpoint, method="GET", payload=None, **_kw):
        if method == "POST" and "telegram_vip_chat_state" in endpoint and isinstance(payload, dict):
            if "chat_history" in payload:
                with hist_lock:
                    stored_history[:] = list(payload["chat_history"])
            return [{}]
        if method == "GET" and "telegram_vip_chat_state" in endpoint:
            with hist_lock:
                return [{"chat_history": list(stored_history), "daily_count": len(stored_history)}]
        return []

    monkeypatch.setattr(ntvc, "_supabase_request", _fake_supa)

    async def _fake_stream(message="", history=None, **_kw):
        seen_histories_on_turn2.append((message, list(history or [])))
        if "20" in message:
            time.sleep(0.15)
            reply = "قائمة الـ 20 سهماً جاهزة"
        else:
            reply = "الجدول المطلوب للـ 20 سهماً"
        yield f'data: {{"type": "done", "reply": "{reply}", "tables": [], "cached": false}}\n\n'

    monkeypatch.setattr(pipe, "run_agentic_chat_stream", _fake_stream)

    def _worker(msg: str):
        return ntvc.handle_native_vip_chat({
            "action": "chat",
            "telegram_user_id": 999001,
            "telegram_username": "tester",
            "message": msg,
            "chat_source": "telegram_private",
        })

    t1 = threading.Thread(target=_worker, args=("حلل 20 سهم فيEGX",))
    t2 = threading.Thread(target=_worker, args=("ياريت فى جدول",))
    t1.start()
    time.sleep(0.03)  # Guarantee t2 enters while t1 is mid-flight
    t2.start()
    t1.join(timeout=5)
    t2.join(timeout=5)

    assert len(seen_histories_on_turn2) == 2
    msg2, hist2 = seen_histories_on_turn2[1]
    assert msg2 == "ياريت فى جدول"
    # Second overlapping turn MUST see the first turn's persisted prompt & reply instead of old stale history
    assert any("20" in str(item.get("content") or "") for item in hist2)


def test_personal_automation_marks_sold_static_symbol_as_watchlist(monkeypatch):
    import api.scheduled_automations_worker as saw

    def fake_request(endpoint, **_kwargs):
        if endpoint.startswith("positions?"):
            return [{"symbol": "EFIC", "quantity": 100, "entry_price": 120}]
        return []

    monkeypatch.setattr(saw, "_supabase_request", fake_request)
    monkeypatch.setattr(saw, "_extract_symbols_from_text", lambda *_a, **_kw: (["OIH"], {"OIH": "OIH"}))
    ctx = saw._build_automation_snapshot_context(
        ["OIH"], prompt="تابع مراكز محفظتي وخطة بيع OIH", task_name="خطة المحفظة",
        user_id="00000000-0000-0000-0000-000000000999", market="EGX",
    )
    assert "OIH" in ctx.brief_text
    assert "ليست مراكز مفتوحة مسجلة" in ctx.brief_text
    assert "لا تقل للمشترك أن يبيع" in ctx.brief_text


def test_empty_portfolio_automation_skips_random_stocks_and_singleflight_coalesces(monkeypatch):
    import api.scheduled_automations_worker as saw

    calls = []

    def _fake_supa(endpoint, method="GET", payload=None, **_kw):
        calls.append(endpoint)
        if endpoint.startswith("positions?"):
            return []  # Empty portfolio
        if "stock_technical_indicators" in endpoint:
            raise AssertionError("Empty portfolio check must NOT fetch random market stocks")
        return []

    monkeypatch.setattr(saw, "_supabase_request", _fake_supa)
    monkeypatch.setattr(saw, "_extract_symbols_from_text", lambda *_a, **_kw: ([], {}))
    ctx = saw._build_automation_snapshot_context(
        [],
        prompt="حلل أسهم محفظتي المسجلة وحدد مستويات الدعم والمقاومة",
        task_name="فحص أسهم المحفظة",
        user_id="00000000-0000-0000-0000-000000000999",
        in_trading_hours=False,
        market="EGX",
    )
    assert ctx.symbol_count == 0
    assert ctx.has_personal_data is True
    assert "فارغة تماماً (0 مراكز مفتوحة)" in ctx.brief_text

    # SingleFlight public snapshot coalescing: 2 concurrent public calls -> 1 DeepSeek POST
    if saw._AUTOMATION_SNAP_CACHE is not None:
        saw._AUTOMATION_SNAP_CACHE.clear()
    saw._FALLBACK_SNAP_STORE.clear()
    monkeypatch.setattr(saw, "_is_cacheable_automation_prompt", lambda *_a: True)
    monkeypatch.setattr(
        saw,
        "_build_automation_snapshot_context",
        lambda *_a, **_kw: saw.AutomationSnapshotContext(
            brief_text="EGX30: 50,213 | TMGH: 90.0",
            grounded_payloads=[],
            has_personal_data=False,
            market="EGX",
            symbol_count=1,
        ),
    )
    monkeypatch.setattr(saw, "_guard_automation_reply", lambda txt, **_kw: txt)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")

    post_count = {"n": 0}
    post_lock = threading.Lock()

    class _FakeResp:
        status_code = 200

        def json(self):
            return {
                "choices": [{"message": {"content": "تقرير عام للسوق المصرى محدث بتاريخ الجلسة.\n[[ARTORO_COVERAGE_COMPLETE]]"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1000, "completion_tokens": 100, "prompt_cache_hit_tokens": 800},
            }

    def _slow_post(*_a, **_kw):
        with post_lock:
            post_count["n"] += 1
        time.sleep(0.15)
        return _FakeResp()

    monkeypatch.setattr(saw, "_choose_scheduled_report_route", lambda *_: ("narrative", None))
    monkeypatch.setattr(saw, "requests", SimpleNamespace(post=_slow_post))
    results = []
    cached_flags = []

    def _run_pub(uid: str):
        out = saw._generate_ai_consultation(
            prompt="ملخص السوق",
            user_name=uid,
            user_id=uid,
        )
        results.append(out)
        cached_flags.append(bool(getattr(saw._AUTO_METRICS_TLS, "last_cached", False)))

    t1 = threading.Thread(target=_run_pub, args=("u1",))
    t2 = threading.Thread(target=_run_pub, args=("u2",))
    t1.start()
    time.sleep(0.02)
    t2.start()
    t1.join(timeout=5)
    t2.join(timeout=5)

    assert post_count["n"] == 1
    assert len(results) == 2
    assert results[0] == results[1]
    assert cached_flags.count(True) == 1


def test_fair_value_direction_guard_fixes_inversions_only():
    from api.agentic_chat.output_guard import verify_and_guard_reply

    payloads = [
        {"stocks": [{"symbol": "IFAP", "close": 16.71, "fair_value": 15.65}]},
        {"stocks": [{"symbol": "ETRS", "close": 11.61, "fair_value": 9.72}]},
    ]
    # Inverted wording: fv < close yet prose says "القيمة العادلة ... أعلى من السعر"
    bad_reply = (
        "• **#IFAP:** القيمة العادلة 15.65 ج.م (أعلى من السعر بـ6.3%).\n"
        "• **#ETRS:** القيمة العادلة 9.72 ج.م (−16.3%) أعلى من السعر الحالي.\n"
        "• **#ETRS الصحيح:** السعر الحالي 11.61 أعلى من القيمة العادلة 9.72 ج.م."
    )
    res = verify_and_guard_reply(bad_reply, payloads)
    assert "fair_value_direction_fixed:IFAP" in res["warnings"]
    assert "fair_value_direction_fixed:ETRS" in res["warnings"]
    assert res["block_cache"] is True
    assert "**#IFAP:** القيمة العادلة 15.65 ج.م (أقل من السعر بـ6.3%)" in res["reply"]
    assert "**#ETRS:** القيمة العادلة 9.72 ج.م (−16.3%) أقل من السعر الحالي" in res["reply"]
    # Valid "السعر الحالي ... أعلى من القيمة العادلة" MUST stay untouched
    assert "السعر الحالي 11.61 أعلى من القيمة العادلة 9.72 ج.م." in res["reply"]


def test_optimizer_exposes_unchanged_held_value_vs_total_retained():
    from api.portfolio_or_optimizer import AssetInput, optimize_portfolio_or

    # Construct 3 synthetic assets where 1 position is heavily overweight and gets trimmed
    rng = np.random.default_rng(7)
    r_a = rng.normal(0.001, 0.015, 60)
    r_b = rng.normal(0.001, 0.014, 60)
    r_c = rng.normal(0.001, 0.014, 60)

    def _ret_map(rets):
        return {f"2026-10-{(idx % 28) + 1:02d}_{idx}": float(r) for idx, r in enumerate(rets)}

    assets = [
        AssetInput(
            symbol="TRIM",
            name_ar="سهم مقلص",
            sector="كيماويات",
            price=10.0,
            current_shares=8000,  # 80,000 EGP = 80% weight -> trimmed & part retained
            expected_score=0.2,
            returns_by_date=_ret_map(r_a),
        ),
        AssetInput(
            symbol="KEEP",
            name_ar="سهم محتفظ",
            sector="بنوك",
            price=20.0,
            current_shares=500,  # 10,000 EGP = 10% weight
            expected_score=0.4,
            returns_by_date=_ret_map(r_b),
        ),
        AssetInput(
            symbol="ADD",
            name_ar="سهم مضاف",
            sector="عقارات",
            price=10.0,
            current_shares=0,
            expected_score=0.7,
            returns_by_date=_ret_map(r_c),
        ),
    ]
    res = optimize_portfolio_or(assets, total_capital=100_000.0, objective="balanced", exchange="EGX")
    ts = res["tradeSummary"]
    assert "unchangedHeldValue" in ts
    assert "retainedTotalValue" in ts
    assert ts["netCashAfterFees"] >= -0.01
