"""Offline deterministic tests for ALL P1, P2, and P3 fixes from the 2026-12-06 afternoon Chat Audit.

Covers:
  - analysis_cache.resolve_cache_validity: Saturday -> Sunday morning & Friday -> Saturday invalidation ([01], [03])
    while preserving Wed 17:30 -> Thu 08:30 trading-night carryover
  - tools_execution._sync_get_recommendations: Arabic closed status labels ('win'/'loss'), open_count=0 & open_status_note ([36] vs [29])
  - scheduled_automations_worker: MBEG canonical Arabic name, 30-stock portfolio cap (>15), real daily pivot_point (H+L+C)/3,
    and exact HH:MM in user_content while keeping AUTOMATION_STATIC_SYSTEM_PROMPT static
  - output_guard Check F3: 'يفتح X ثم وقف Y' ([11] TANM/MBEG) & 'كسر X (EMA50) ثم Y (EMA200)' ([30] FWRY)
  - output_guard Check FV-Denom: fixes EFID 'أعلى من القيمة العادلة (10.8) بنحو 49%' -> '+96.7% (أي القيمة العادلة أقل من السعر بنحو 49.2%)'
    without altering replies that already include both denominators (FWRY [28]/[30])
  - prompts.py: 'الثلاثيني' -> EGX30 primary rule, single-stock count rule, and entry != target rule
"""
from __future__ import annotations

import datetime as dt
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo


CAIRO_TZ = ZoneInfo("Africa/Cairo")


class _FakeQuery:
    def __init__(self, rows):
        self._rows = list(rows or [])

    def select(self, *_args, **_kwargs):
        return self

    def eq(self, *_args, **_kwargs):
        return self

    def in_(self, *_args, **_kwargs):
        return self

    def order(self, *_args, **_kwargs):
        return self

    def limit(self, *_args, **_kwargs):
        return self

    def execute(self):
        return SimpleNamespace(data=self._rows)


class _FakeSB:
    def __init__(self, tables):
        self._tables = tables

    def from_(self, name):
        return _FakeQuery(self._tables.get(name, []))


class TestWeekendCalendarRolloverCacheGuard:
    def test_saturday_cache_invalid_on_sunday_morning_pre_open(self):
        from api.agentic_chat.analysis_cache import resolve_cache_validity

        # Saturday 2026-12-05 14:00 Cairo ("النهارده السبت عطلة...") -> Sunday 2026-12-06 08:02 Cairo
        sat_computed = dt.datetime(2026, 12, 5, 14, 0, tzinfo=CAIRO_TZ).timestamp()
        sun_morning = dt.datetime(2026, 12, 6, 8, 2, tzinfo=CAIRO_TZ).timestamp()
        assert resolve_cache_validity(sat_computed, now_ts=sun_morning, market="EGX", cache_key="vip_top_stocks") is False

    def test_friday_cache_invalid_on_saturday_morning(self):
        from api.agentic_chat.analysis_cache import resolve_cache_validity

        fri_computed = dt.datetime(2026, 12, 4, 20, 0, tzinfo=CAIRO_TZ).timestamp()
        sat_morning = dt.datetime(2026, 12, 5, 9, 0, tzinfo=CAIRO_TZ).timestamp()
        assert resolve_cache_validity(fri_computed, now_ts=sat_morning, market="EGX", cache_key="vip_top_stocks") is False

    def test_thursday_evening_cache_does_not_leak_to_sunday_morning(self):
        from api.agentic_chat.analysis_cache import resolve_cache_validity

        thu_evening = dt.datetime(2026, 12, 3, 18, 0, tzinfo=CAIRO_TZ).timestamp()
        sun_morning = dt.datetime(2026, 12, 6, 8, 2, tzinfo=CAIRO_TZ).timestamp()
        assert resolve_cache_validity(thu_evening, now_ts=sun_morning, market="EGX", cache_key="vip_top_stocks") is False

    def test_wednesday_evening_remains_valid_thursday_morning(self):
        from api.agentic_chat.analysis_cache import resolve_cache_validity

        wed_evening = dt.datetime(2026, 11, 11, 17, 30, tzinfo=CAIRO_TZ).timestamp()
        thu_morning = dt.datetime(2026, 11, 12, 8, 30, tzinfo=CAIRO_TZ).timestamp()
        assert resolve_cache_validity(wed_evening, now_ts=thu_morning, market="EGX", cache_key="vip_top_stocks") is True


class TestRecommendationsClosedStatusLocalization:
    def test_status_all_localizes_closed_rows_and_emits_open_count_zero(self):
        from api.agentic_chat import tools_execution as te

        fake_sb = _FakeSB(
            {
                "scan_results": [
                    {
                        "id": 1,
                        "symbol": "LCSW",
                        "name": "ليسيكو مصر",
                        "signal": "BUY",
                        "entry_price": 39.47,
                        "target_price": 43.0,
                        "stop_loss": 37.0,
                        "status": "win",
                        "created_at": "2026-11-08T15:22:37Z",
                        "model_name": "model_EGX.bin",
                    },
                    {
                        "id": 2,
                        "symbol": "ADIB",
                        "name": "مصرف أبوظبي الإسلامي",
                        "signal": "BUY",
                        "entry_price": 50.44,
                        "target_price": 55.0,
                        "stop_loss": 48.0,
                        "status": "loss",
                        "created_at": "2026-11-10T15:20:19Z",
                        "model_name": "model_EGX.bin",
                    },
                ],
                "stock_technical_indicators": [
                    {"symbol": "LCSW", "close": 39.99, "date": "2026-12-06"},
                    {"symbol": "ADIB", "close": 47.30, "date": "2026-12-06"},
                ],
            }
        )

        with patch.object(te, "_get_sb", return_value=fake_sb):
            res = te._sync_get_recommendations(status="all", market="EGX")

        assert res["status"] == "success"
        assert res["count"] == 2
        assert res["open_count"] == 0
        assert res["closed_count"] == 2
        assert "open_count = 0" in res["open_status_note"]
        assert "مغلقة — رابحة" in res["recommendations"][0]["status"]
        assert res["recommendations"][0]["is_open"] is False
        assert "مغلقة — خاسرة" in res["recommendations"][1]["status"]
        assert res["recommendations"][1]["is_open"] is False


class TestScheduledAutomationNamesCapPivotAndHHMM:
    def test_canonical_mbeg_name_18_stock_cap_and_real_pivot(self):
        from api import scheduled_automations_worker as worker

        syms_18 = [
            "ORHD", "ETRS", "SUGR", "RKAZ", "POUL", "ABUK",
            "OIH", "CERA", "HDBK", "AMOC", "TAQA", "EFIC",
            "VALU", "ACTF", "GBCO", "MPCO", "EPPK", "MBEG",
        ]
        fake_positions = [
            {"symbol": s, "quantity": 100, "entry_price": 10.0}
            for s in syms_18
        ]
        # Note: stocks table deliberately omits MBEG's Arabic name to test fallback to CANONICAL_EGX_STOCK_NAMES
        fake_stocks = [
            {"symbol": "MBEG", "name": "M.B Engineering", "name_ar": None},
            {"symbol": "INEG", "name": "Integrated Engineering", "name_ar": "المتكاملة للأعمال الهندسية"},
        ]

        seen_paths = []

        def _fake_req(path: str, method: str = "GET", payload=None, extra_headers=None):
            seen_paths.append(path)
            if path.startswith("stocks?"):
                return fake_stocks
            if path.startswith("positions?"):
                return fake_positions
            if path.startswith("stock_technical_indicators?"):
                return [
                    {
                        "symbol": s,
                        "date": "2026-12-03",
                        "close": 11.12 if s == "ETRS" else 10.5,
                        "change_pct": 1.2,
                        "volume": 100000,
                        "r_vol": 0.9,
                        "rsi_14": 55.0,
                        "ema_20": 10.8,
                        "ema_50": 10.6,
                        "ema_200": 10.2,
                        "bb_upper": 11.27,
                        "bb_lower": 10.77,
                        "atr_14": 0.25,
                    }
                    for s in syms_18
                ]
            if path.startswith("stock_prices?"):
                return [
                    {"symbol": "ETRS", "date": "2026-12-03", "high": 11.30, "low": 10.80, "close": 11.12},
                    {"symbol": "MBEG", "date": "2026-12-03", "high": 5.70, "low": 5.30, "close": 5.60},
                ]
            if path.startswith("stock_fundamentals?") or path.startswith("scan_results?"):
                return []
            return []

        worker._cached_egx_stocks = None
        try:
            with patch.object(worker, "_supabase_request", side_effect=_fake_req):
                brief = worker._fetch_market_indicators_brief(
                    [],
                    prompt="عمل جدول دعوم ومقاومات ونقطة ارتكاز لأسهم المحفظة",
                    task_name="جدول ارتكاز المحفظة",
                    user_id="u-18-stocks",
                    in_trading_hours=False,
                    market="EGX",
                )
        finally:
            worker._cached_egx_stocks = None

        # 1. All 18 positions included without 15-stock truncation
        assert "إجمالي 18 سهم" in brief
        for s in syms_18:
            assert f"#{s}" in brief
        assert any("limit=30" in p for p in seen_paths if p.startswith("positions?"))
        # 2. MBEG gets canonical Arabic name, never INEG's name
        assert "#MBEG (إم بي للهندسة والمقاولات)" in brief
        # 3. Real ETRS daily pivot = (11.30 + 10.80 + 11.12) / 3 = 11.073 (< 11.12 -> فوق الارتكاز)
        assert "ارتكاز 11.073 (فوق الارتكاز ✅)" in brief

    def test_exact_hhmm_in_user_content_and_static_system_prompt(self):
        from api import scheduled_automations_worker as worker

        assert ":00" not in worker.AUTOMATION_STATIC_SYSTEM_PROMPT
        assert "2026-" not in worker.AUTOMATION_STATIC_SYSTEM_PROMPT
        assert "ارتكاز" in worker.AUTOMATION_STATIC_SYSTEM_PROMPT

        captured = []
        fake_now = dt.datetime(2026, 12, 6, 12, 15, tzinfo=CAIRO_TZ)

        def _fake_post(url, headers=None, json=None, timeout=None):
            captured.append(json)
            return SimpleNamespace(
                status_code=200,
                json=lambda: {
                    "choices": [{"message": {"content": "تحليل فوري (#FWRY) عند 18.05 ج.م."}}],
                    "usage": {"prompt_tokens": 400, "completion_tokens": 80, "prompt_cache_hit_tokens": 300},
                },
            )

        worker._clear_automation_snapshot_cache()
        try:
            with patch.dict("os.environ", {"DEEPSEEK_API_KEY": "test-key"}), \
                 patch.object(worker.dt, "datetime", wraps=dt.datetime) as mock_dt, \
                 patch.object(worker, "_choose_scheduled_report_route", return_value=("narrative", None)), \
                 patch.object(worker, "_fetch_market_indicators_brief", return_value="• #FWRY (فوري): آخر سعر مسجل 18.05 ج.م"), \
                 patch.object(worker, "_guard_automation_reply", side_effect=lambda txt, **_kw: txt), \
                 patch.object(worker.requests, "post", side_effect=_fake_post):
                mock_dt.now.return_value = fake_now
                worker._generate_ai_consultation("حلل سهم FWRY", "متابعة فوري (12:15)", user_id="u-hhmm")
        finally:
            worker._clear_automation_snapshot_cache()

        assert len(captured) == 1
        assert captured[0]["messages"][0]["content"] == worker.AUTOMATION_STATIC_SYSTEM_PROMPT
        assert "2026-12-06 12:15 القاهرة" in captured[0]["messages"][1]["content"]
        assert "2026-12-06 12:00" not in captured[0]["messages"][1]["content"]


class TestOutputGuardAndPromptsFixes:
    def test_check_f3_fixes_open_before_stop_and_breakdown_ema_pair(self):
        from api.agentic_chat.output_guard import verify_and_guard_reply

        raw = (
            "- كسر **TANM** لـ 4.824 يلغي الإعداد ويفتح 4.631 ثم وقف 4.728 — التزم بالوقف.\n"
            "- كسر **MBEG** لـ 4.634 يفتح 4.449 ثم وقف 4.541.\n"
            "- كسر **17.82 (EMA50)** ثم **17.97 (EMA200)** يُضعف الإعداد."
        )
        res = verify_and_guard_reply(raw, tool_payloads=[], market="EGX")
        fixed = res["reply"]
        assert "level_order_inverted_fixed" in res["warnings"]
        assert "ويفعّل وقف الخسارة عند 4.728 ثم يفتح 4.631" in fixed
        assert "يفعّل وقف الخسارة عند 4.541 ثم يفتح 4.449" in fixed
        assert "كسر **17.97 (EMA200)** ثم **17.82 (EMA50)**" in fixed

    def test_fv_denominator_swap_fixed_and_dual_denominator_preserved(self):
        from api.agentic_chat.output_guard import verify_and_guard_reply

        efid_payload = [
            {
                "symbol": "EFID",
                "close": 21.24,
                "currency": "ج.م",
                "fair_value": 10.8,
            }
        ]
        bad_efid = "⚠️ السعر الحالي أعلى من القيمة العادلة المحسوبة (10.8 ج.م) بنحو 49%."
        res_efid = verify_and_guard_reply(bad_efid, efid_payload, market="EGX")
        assert "fv_denominator_swapped_fixed:EFID" in res_efid["warnings"]
        assert "+96.7%" in res_efid["reply"]
        assert "49.2%" in res_efid["reply"]

        fwry_payload = [
            {
                "symbol": "FWRY",
                "close": 18.05,
                "currency": "ج.م",
                "fair_value": 13.29,
            }
        ]
        good_fwry = "السعر أعلى من القيمة العادلة بنسبة **+35.8%** (أي القيمة العادلة أقل من السعر بنحو 26.4%)."
        res_fwry = verify_and_guard_reply(good_fwry, fwry_payload, market="EGX")
        assert "fv_denominator_swapped_fixed:FWRY" not in res_fwry["warnings"]
        assert res_fwry["reply"] == good_fwry

    def test_prompts_contain_egx30_thalatini_and_single_count_rules(self):
        from api.agentic_chat.prompts import AGENTIC_SYSTEM_PROMPT

        assert "الثلاثيني" in AGENTIC_SYSTEM_PROMPT
        assert "EGX30" in AGENTIC_SYSTEM_PROMPT
        assert "الوحيد فوق كل المتوسطات" in AGENTIC_SYSTEM_PROMPT
        assert "هدف الأول مساوياً لسعر الدخول" in AGENTIC_SYSTEM_PROMPT
