"""Offline deterministic tests for 5 structural root-cause fixes (2026-12-07 Night Audit).

Covers:
  1. Unified Split-Aware S/R Sanitizer (_sanitize_support_resistance_levels & _compute_clean_ohlcv_levels):
     - GTWL scenario (close=49.70, corrupt/pre-split high=158.99 in recent 20 bars) -> R1 clamped <= close * 1.45
     - FWRY scenario (close=18.62, bb_upper=18.62) in get_technical_scan -> R1 strictly > close (no 18.62/18.62)
     - ORHD/POUL split jump -> S2/R2 stay post-split & clamped cleanly
  2. Zero-Mental-Math Context Metrics (_compute_stock_context_metrics):
     - FWRY (18.62 vs R1=18.80, R2=19.81) -> r1_gap_ar ('18 قرشاً') + breakout_plan_ar ('19.81')
     - ARAB (0.264 vs EMA50=0.2541, EMA200=0.2254) -> ema50_gap_ar '+3.90%', ema200_gap_ar '+17.13%',
       preserving backward-compatible ema200_position_ar and dist_to_ema50_pct
  3. Scheduled Automation Worker:
     - Deterministic multi-stock EMA summary line preventing false 'الوحيد فوق كل المتوسطات'
     - Sanitized R1 band when bb_upper <= close (FWRY 18.62)
  4. VIP Cache & Fast-Track Routing:
     - ChatWidget quick button 'ما هي أكثر الأسهم ارتفاعاً وتصدرت حركة السوق اليوم؟' -> vip_top_stocks
     - 'ماهى توصيات البرنامج المفتوحة' -> vip_open_recommendations
     - 'أهم أخبار وإفصاحات البورصة المصرية اليوم' -> vip_market_news & enters Fast-Track in pipeline.py
     - 'ما هو أنشط قطاع في البورصة المصرية حالياً ولماذا؟' stays None
  5. Output Guard Check F3b & Prompts Rules:
     - Fixes 'اختراق 89.00 → الهدف الأول 89 ثم 96' ([06] TMGH) & '[15] BLDN' & '[33] SNFC'
     - Prompts include get_market breadth grounding + r1_gap_ar / ema50_gap_ar / breakout_plan_ar rules
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch


class _FakeQuery:
    def __init__(self, rows):
        self._rows = list(rows or [])

    def select(self, *_args, **_kwargs):
        return self

    def eq(self, *_args, **_kwargs):
        return self

    def in_(self, *_args, **_kwargs):
        return self

    def gt(self, *_args, **_kwargs):
        return self

    def gte(self, *_args, **_kwargs):
        return self

    def lte(self, *_args, **_kwargs):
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


class TestUnifiedSplitAwareSRNormalizer:
    def test_gtwl_pre_split_high_clamped_in_clean_ohlcv_levels(self):
        from api.agentic_chat.tools_execution import _compute_clean_ohlcv_levels

        # GTWL closed at 49.70; 1 old corrupt bar inside 20-bar window had high=158.99
        rows = [
            {"date": f"2026-12-{max(1, 20-i):02d}", "high": 51.8, "low": 46.72, "close": 49.70}
            for i in range(19)
        ]
        rows.insert(5, {"date": "2026-12-01", "high": 158.99, "low": 46.72, "close": 48.0})

        lvl = _compute_clean_ohlcv_levels(rows, close_hint=49.70, bb_up=57.53, bb_low=46.72, atr=2.2)
        assert lvl["resistance_1"] is not None
        assert 49.70 < lvl["resistance_1"] <= 49.70 * 1.45
        assert lvl["resistance_1"] != 158.99
        assert lvl["support_1"] == 46.72
        assert lvl["resistance_2"] > lvl["resistance_1"]
        assert lvl["resistance_2"] <= 49.70 * 1.85

    def test_sanitize_all_bars_outlier_falls_back_to_bb_or_atr_never_close(self):
        from api.agentic_chat.tools_execution import _sanitize_support_resistance_levels

        s1, r1, s2, r2 = _sanitize_support_resistance_levels(
            49.70, support_1=46.72, resistance_1=158.99, resistance_2=210.0, bb_up=57.53, atr=2.0
        )
        assert r1 == 57.53
        assert r2 > r1
        assert r2 <= 49.70 * 1.85

        # FWRY scan scenario where bb_upper == close (18.62)
        s1_f, r1_f, s2_f, r2_f = _sanitize_support_resistance_levels(
            18.62, support_1=16.60, resistance_1=18.62, bb_up=18.62, bb_low=16.60, atr=0.45
        )
        assert r1_f > 18.62 * 1.005
        assert r2_f > r1_f
        assert s1_f == 16.60
        assert s2_f < s1_f

    def test_get_technical_scan_never_returns_resistance_equal_to_close(self):
        from api.agentic_chat import tools_execution as te

        fake_sb = _FakeSB(
            {
                "stock_technical_indicators": [
                    {
                        "symbol": "FWRY",
                        "exchange": "EGX",
                        "date": "2026-12-06",
                        "close": 18.62,
                        "change_pct": 4.02,
                        "rsi_14": 62.77,
                        "r_vol": 2.43,
                        "bb_lower": 16.60,
                        "bb_upper": 18.62,
                        "macd": 0.127,
                        "king_ai_score": 0.41,
                        "egx_ai_score": 41,
                    }
                ]
            }
        )
        te._TOOL_CACHE.clear()
        try:
            with patch.object(te, "_get_sb", return_value=fake_sb):
                res = te._sync_get_technical_scan(preset="momentum_and_volume", market="EGX")
        finally:
            te._TOOL_CACHE.clear()

        assert res["status"] == "success"
        fwry = res["stocks"][0]
        assert fwry["close"] == 18.62
        assert fwry["resistance_1"] > 18.62
        assert fwry["resistance_2"] > fwry["resistance_1"]


class TestZeroMentalMathContextMetrics:
    def test_r1_gap_piasters_breakout_plan_and_ema_gap(self):
        from api.agentic_chat.tools_execution import _compute_stock_context_metrics

        ctx_fwry = _compute_stock_context_metrics(
            close=18.62,
            ema_50=17.84,
            ema_200=17.97,
            vwap_20=17.82,
            support_1=16.65,
            resistance_1=18.80,
            stop_loss=16.32,
            resistance_2=19.81,
            currency="ج.م",
        )
        assert "18 قرشاً" in ctx_fwry["r1_gap_ar"]
        assert "+0.18 ج.م" in ctx_fwry["r1_gap_ar"]
        assert ctx_fwry["breakout_next_target"] == 19.81
        assert "19.81" in ctx_fwry["breakout_plan_ar"]

        ctx_arab = _compute_stock_context_metrics(
            close=0.264,
            ema_50=0.2541,
            ema_200=0.2254,
            vwap_20=0.267,
            support_1=0.24,
            resistance_1=0.289,
            stop_loss=0.2352,
            currency="ج.م",
        )
        assert "+3.90%" in ctx_arab["ema50_gap_ar"]
        assert "+17.13%" in ctx_arab["ema200_gap_ar"]
        # Backward compatibility preserved:
        assert ctx_arab["dist_to_ema50_pct"] == -3.75
        assert ctx_arab["ema50_position_ar"] == "فوق EMA50 (0.2541) ✅"


class TestAutomationDeterministicEmaSummaryAndR1:
    def test_emits_exact_above_all_emas_count_and_sanitizes_bb_upper(self):
        from api import scheduled_automations_worker as worker

        def _fake_req(path: str, method: str = "GET", payload=None, extra_headers=None):
            if path.startswith("stocks?"):
                return [
                    {"symbol": "TMGH", "name_ar": "مجموعة طلعت مصطفى"},
                    {"symbol": "FWRY", "name_ar": "فوري"},
                    {"symbol": "ASCM", "name_ar": "أسيك للتعدين"},
                ]
            if path.startswith("stock_technical_indicators?"):
                return [
                    {"symbol": "TMGH", "date": "2026-12-06", "close": 87.3, "change_pct": -0.23, "rsi_14": 58.7, "ema_20": 85.0, "ema_50": 85.2, "ema_200": 86.5, "bb_upper": 89.0, "bb_lower": 83.0, "atr_14": 1.5, "r_vol": 0.6},
                    {"symbol": "FWRY", "date": "2026-12-06", "close": 18.62, "change_pct": 4.02, "rsi_14": 62.8, "ema_20": 17.7, "ema_50": 17.84, "ema_200": 17.97, "bb_upper": 18.62, "bb_lower": 16.60, "atr_14": 0.45, "r_vol": 2.43},
                    {"symbol": "ASCM", "date": "2026-12-06", "close": 56.3, "change_pct": 4.65, "rsi_14": 63.7, "ema_20": 52.0, "ema_50": 50.0, "ema_200": 48.0, "bb_upper": 58.0, "bb_lower": 50.0, "atr_14": 1.2, "r_vol": 2.5},
                ]
            return []

        worker._cached_egx_stocks = None
        try:
            with patch.object(worker, "_supabase_request", side_effect=_fake_req):
                brief = worker._fetch_market_indicators_brief(
                    ["TMGH", "FWRY", "ASCM"],
                    prompt="حلل أسهم القائمة",
                    user_id="",
                    in_trading_hours=False,
                    market="EGX",
                )
        finally:
            worker._cached_egx_stocks = None

        assert "📌 ملخص المتوسطات الحتمي: 3 أسهم فوق EMA20/50/200 معاً (#TMGH، #FWRY، #ASCM) — يُمنع وصف أي منها بأنه «الوحيد»" in brief
        # FWRY resistance must NOT equal 18.62 (bb_upper == close), falls back to 18.62 + 2*0.45 = 19.520
        assert "مقاومة 19.520" in brief


class TestVipCacheAndMarketNewsFastTrack:
    def test_missed_buttons_and_open_recs_cache_keys_and_why_guard(self):
        from api.agentic_chat.analysis_cache import (
            build_analysis_cache_key,
            is_cache_write_intent_safe,
            resolve_tool_calls_to_cache_key,
        )

        # ChatWidget button #6 & [04] open recs & news
        assert build_analysis_cache_key("ما هي أكثر الأسهم ارتفاعاً وتصدرت حركة السوق اليوم؟") == "vip_top_stocks"
        assert is_cache_write_intent_safe("ما هي أكثر الأسهم ارتفاعاً وتصدرت حركة السوق اليوم؟", "vip_top_stocks") is True
        assert build_analysis_cache_key("ماهى توصيات البرنامج المفتوحة") == "vip_open_recommendations"
        assert build_analysis_cache_key("أهم أخبار وإفصاحات البورصة المصرية اليوم") == "vip_market_news"
        assert is_cache_write_intent_safe("أهم أخبار وإفصاحات البورصة المصرية اليوم", "vip_market_news") is True

        # Preserve analytical 'ولماذا' sector guard
        assert build_analysis_cache_key("ما هو أنشط قطاع في البورصة المصرية حالياً ولماذا؟", market="EGX") is None

        # Model-driven tool resolution
        k_news = resolve_tool_calls_to_cache_key(
            [
                {"function": {"name": "get_news", "arguments": "{}"}},
                {"function": {"name": "get_disclosures", "arguments": "{}"}},
            ]
        )
        assert k_news == "vip_market_news"

        k_gainers = resolve_tool_calls_to_cache_key(
            [
                {"function": {"name": "get_market", "arguments": "{}"}},
                {"function": {"name": "get_technical_scan", "arguments": '{"preset": "top_gainers"}'}},
            ]
        )
        assert k_gainers == "vip_top_stocks"

    def test_vip_market_news_in_fast_track_allowlist(self):
        import pathlib

        src = pathlib.Path("api/agentic_chat/pipeline.py").read_text(encoding="utf-8")
        assert '"vip_market_news"' in src
        assert 'elif candidate_cache_key == "vip_market_news":' in src


class TestOutputGuardCheckF3bAndPrompts:
    def test_check_f3b_fixes_breakout_equal_to_first_target(self):
        from api.agentic_chat.output_guard import verify_and_guard_reply

        raw = (
            "- **TMGH:** اختراق 89.00 بسيولة نسبية > 1.2x → الهدف الأول 89 ثم 96.\n"
            "- **BLDN:** اختراق 1.349 بسيولة نسبية > 1.2x — الأهداف 1.349 ثم 1.4164.\n"
            "- **SNFC:** الدخول فوق 11.482 بحجم — الهدف الأول 11.482 ثم امتداد."
        )
        res = verify_and_guard_reply(raw, tool_payloads=[], market="EGX")
        fixed = res["reply"]
        assert "level_order_inverted_fixed" in res["warnings"]
        assert "الهدف الأول 96" in fixed
        assert "الأهداف 1.4164" in fixed
        assert "الهدف الأول امتداد فوق 11.482" in fixed

    def test_prompts_require_get_market_before_breadth_and_precomputed_gaps(self):
        from api.agentic_chat.prompts import AGENTIC_SYSTEM_PROMPT

        assert "get_market" in AGENTIC_SYSTEM_PROMPT
        assert "r1_gap_ar" in AGENTIC_SYSTEM_PROMPT
        assert "ema50_gap_ar" in AGENTIC_SYSTEM_PROMPT
        assert "breakout_plan_ar" in AGENTIC_SYSTEM_PROMPT


class _FakeTableQuery:
    def __init__(self, handler, table_name: str):
        self._handler = handler
        self._table = table_name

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
        return SimpleNamespace(data=self._handler(self._table))


class _FakeMultiTableSupabase:
    def __init__(self, handler):
        self._handler = handler

    def from_(self, table_name: str):
        return _FakeTableQuery(self._handler, table_name)

    def table(self, table_name: str):
        return _FakeTableQuery(self._handler, table_name)


class TestGccFourMarketRootFixes:
    def test_gcc_analysis_cache_key_across_tadawul_qse_dfm_adx_and_cross_market_guards(self):
        from api.agentic_chat.analysis_cache import build_analysis_cache_key

        # TADAWUL Arabic & comparison
        assert build_analysis_cache_key("حلل سهم أرامكو", market="TADAWUL") == "vip_stock_2222"
        assert build_analysis_cache_key("حلل سهم الراجحي ماليا", market="TADAWUL") == "vip_stock_1120_financials"
        assert build_analysis_cache_key("قارن بين أرامكو و سابك", market="TADAWUL") == "vip_compare_2010_2222"
        assert build_analysis_cache_key("ملخص السوق السعودي اليوم", market="TADAWUL") == "vip_market_summary"

        # QSE
        assert build_analysis_cache_key("سهم بلدنا في السوق القطري", market="QSE") == "vip_stock_BLDN"
        assert build_analysis_cache_key("حلل سهم BLDN", market="QSE") == "vip_stock_BLDN"
        assert build_analysis_cache_key("ملخص سوق قطر اليوم", market="QSE") == "vip_market_summary"

        # DFM (preserve ambiguous bare "اعمار" -> None while supporting full company & long tickers)
        assert build_analysis_cache_key("حلل سهم EMAAR", market="DFM") == "vip_stock_EMAAR"
        assert build_analysis_cache_key("حلل سهم إعمار العقارية", market="DFM") == "vip_stock_EMAAR"
        assert build_analysis_cache_key("حلل سهم EMIRATESNBD", market="DFM") == "vip_stock_EMIRATESNBD"
        assert build_analysis_cache_key("ملخص سوق دبي اليوم", market="DFM") == "vip_market_summary"
        assert build_analysis_cache_key("حلل اعمار", market="DFM") is None
        assert build_analysis_cache_key("ملخص DFM اليوم", market="DFM") == "vip_market_summary"

        # ADX (including company names starting with letter ب like بنك أبوظبي الأول)
        assert build_analysis_cache_key("حلل سهم FAB", market="ADX") == "vip_stock_FAB"
        assert build_analysis_cache_key("حلل سهم بنك أبوظبي الأول", market="ADX") == "vip_stock_FAB"
        assert build_analysis_cache_key("ملخص سوق أبوظبي اليوم", market="ADX") == "vip_market_summary"

        # Cross-market leak prevention
        assert build_analysis_cache_key("ملخص سوق أبوظبي اليوم", market="EGX") is None
        assert build_analysis_cache_key("ملخص السوق المصري اليوم", market="TADAWUL") is None

    def test_gcc_automation_ema20_backfill_and_clean_omission(self):
        from api import scheduled_automations_worker as worker

        ti_rows = [
            {
                "symbol": "BLDN",
                "date": "2026-12-06",
                "close": 1.30,
                "change_pct": 1.5,
                "volume": 2_000_000,
                "volume_sma_20": 1_500_000,
                "rsi_14": 58.0,
                "ema_20": None,
                "ema_50": 1.15,
                "ema_200": 1.22,
                "bb_upper": 1.38,
                "bb_lower": 1.12,
                "atr_14": 0.03,
            },
            {
                "symbol": "QNBK",
                "date": "2026-12-06",
                "close": 16.50,
                "change_pct": 0.4,
                "volume": 1_000_000,
                "volume_sma_20": 1_000_000,
                "rsi_14": 54.0,
                "ema_20": None,
                "ema_50": 16.10,
                "ema_200": 15.80,
                "bb_upper": 17.00,
                "bb_lower": 15.90,
                "atr_14": 0.22,
            },
        ]
        px_rows = []
        for idx in range(25):
            day = f"2026-11-{25 - idx:02d}"
            px_rows.append({"symbol": "BLDN", "date": day, "high": 1.31, "low": 1.25, "close": round(1.18 + (24 - idx) * 0.005, 4)})
            px_rows.append({"symbol": "QNBK", "date": day, "high": 16.60, "low": 16.20, "close": round(16.00 + (24 - idx) * 0.02, 4)})

        def _fake_mkt_backfill(endpoint: str, exchange: str = "EGX", **_kw):
            assert exchange == "QSE"
            if endpoint.startswith("stocks?"):
                return [
                    {"symbol": "BLDN", "name": "Baladna", "name_ar": "بلدنا"},
                    {"symbol": "QNBK", "name": "Qatar National Bank", "name_ar": "بنك قطر الوطني"},
                ]
            if endpoint.startswith("stock_technical_indicators?"):
                return ti_rows
            if endpoint.startswith("stock_prices?"):
                return px_rows
            return []

        worker._cached_market_stocks.clear()
        try:
            with patch.object(worker, "_market_supabase_request", side_effect=_fake_mkt_backfill), \
                 patch.object(worker, "_supabase_request", side_effect=AssertionError("Must NOT hit primary EGX DB")):
                brief = worker._fetch_market_indicators_brief(
                    ["BLDN", "QNBK"],
                    prompt="حلل أسهم القائمة",
                    user_id="",
                    in_trading_hours=False,
                    market="QSE",
                )
            assert "غير متاح" not in brief
            assert "EMA20:" in brief
            assert "بلدنا" in brief
            assert "📌 ملخص المتوسطات الحتمي: 2 أسهم فوق EMA20/50/200 معاً (#BLDN، #QNBK)" in brief

            # When stock_prices is also empty, omit EMA20 cleanly instead of writing "EMA20: غير متاح"
            def _fake_mkt_empty_px(endpoint: str, exchange: str = "EGX", **_kw):
                if endpoint.startswith("stock_prices?"):
                    return []
                return _fake_mkt_backfill(endpoint, exchange=exchange, **_kw)

            with patch.object(worker, "_market_supabase_request", side_effect=_fake_mkt_empty_px), \
                 patch.object(worker, "_supabase_request", side_effect=AssertionError("Must NOT hit primary EGX DB")):
                brief_no_px = worker._fetch_market_indicators_brief(
                    ["BLDN", "QNBK"],
                    prompt="حلل أسهم القائمة",
                    user_id="",
                    in_trading_hours=False,
                    market="QSE",
                )
            assert "غير متاح" not in brief_no_px
            assert "EMA20:" not in brief_no_px
            assert "📌 ملخص المتوسطات الحتمي: 2 أسهم فوق EMA50/200 معاً (#BLDN، #QNBK)" in brief_no_px
        finally:
            worker._cached_market_stocks.clear()

    def test_non_egx_identity_retry_and_static_gcc_fallback(self):
        from api.agentic_chat import tools_execution as te

        st_attempts = {"count": 0}
        ohlcv_rows = [
            {"symbol": "FAB", "date": f"2026-12-{25 - i:02d}", "open": 13.8, "high": 14.1, "low": 13.7, "close": 13.9, "volume": 500_000}
            for i in range(25)
        ]

        # Attempt 1 raises on stocks, recovers on Attempt 2; second scenario returns empty meta completely
        for fail_always in (False, True):
            st_attempts["count"] = 0

            def _handler(tbl: str):
                if tbl == "stocks":
                    st_attempts["count"] += 1
                    if fail_always or st_attempts["count"] == 1:
                        raise RuntimeError("transient httpx read error")
                    return [{"symbol": "FAB", "name": "First Abu Dhabi Bank", "name_ar": "بنك أبوظبي الأول", "currency": "AED"}]
                if tbl == "stock_technical_indicators":
                    return [{"symbol": "FAB", "date": "2026-12-06", "close": 13.9, "change_pct": 0.5, "ema_50": 13.5, "ema_200": 13.0, "rsi_14": 55.0}]
                if tbl == "stock_prices":
                    return ohlcv_rows
                return []

            fake_sb = _FakeMultiTableSupabase(_handler)
            te._TOOL_CACHE.clear()
            try:
                with patch.object(te, "_get_sb_for_market", return_value=fake_sb), \
                     patch.object(te, "_get_market_stocks_catalog", return_value=[]):
                    res = te._sync_get_stock(["FAB"], market="ADX")
            finally:
                te._TOOL_CACHE.clear()

            item = res["stocks"][0]
            assert item["name_ar"] == "بنك أبوظبي الأول"
            assert item["name"] == "First Abu Dhabi Bank"
            assert st_attempts["count"] == 2

    def test_non_egx_split_adjustment_parity_and_ohlcv_truncation(self):
        from api.agentic_chat import tools_execution as te

        # 5 recent post-split bars (~28.0) + 60 pre-split bars (~280.0, 10->1 par split)
        desc_rows = [
            {
                "symbol": "1211",
                "date": f"2026-12-{10 - i:02d}",
                "open": 27.8,
                "high": 28.4,
                "low": 27.5,
                "close": 28.0,
                "volume": 3_000_000,
            }
            for i in range(5)
        ] + [
            {
                "symbol": "1211",
                "date": f"2026-10-{(60 - i) % 28 + 1:02d}",
                "open": 279.0,
                "high": 285.0,
                "low": 275.0,
                "close": 280.0,
                "volume": 300_000,
            }
            for i in range(60)
        ]

        # 1. Direct _compute_indicators_from_price_rows must truncate pre-split 280.0 bars!
        ind = te._compute_indicators_from_price_rows(desc_rows)
        assert ind["close"] == 28.0
        assert ind.get("ema_50") is None  # only 5 post-split bars remain
        assert ind["resistance_1"] > 28.0
        assert ind["resistance_1"] <= 28.0 * 1.45

        # 2. Full Non-EGX _sync_get_stock must adjust pre-split ema_50/ema_200 and fundamentals (eps, bvps)
        def _handler_split(tbl: str):
            if tbl == "stocks":
                return [{"symbol": "1211", "name": "Maaden", "name_ar": "معادن", "sector": "Basic Materials", "currency": "SAR"}]
            if tbl == "stock_technical_indicators":
                return [
                    {
                        "symbol": "1211",
                        "date": "2026-12-06",
                        "close": 28.0,
                        "change_pct": 1.0,
                        "ema_50": 275.0,
                        "ema_200": 260.0,
                        "bb_upper": 290.0,
                        "bb_lower": 270.0,
                        "rsi_14": 54.0,
                    }
                ]
            if tbl == "stock_fundamentals":
                return [
                    {
                        "symbol": "1211",
                        "fund_score": 78,
                        "data": {
                            "peRatio": 15.5,
                            "pbRatio": 2.9,
                            "eps": 18.0,
                            "bookValuePerShare": 95.0,
                            "roe": 18.5,
                            "sector": "Basic Materials",
                        },
                    }
                ]
            if tbl == "stock_prices":
                return desc_rows
            return []

        fake_sb = _FakeMultiTableSupabase(_handler_split)
        te._TOOL_CACHE.clear()
        try:
            with patch.object(te, "_get_sb_for_market", return_value=fake_sb), \
                 patch.object(te, "_get_market_stocks_catalog", return_value=[]):
                res = te._sync_get_stock(["1211"], market="TADAWUL")
        finally:
            te._TOOL_CACHE.clear()

        item = res["stocks"][0]
        assert item.get("price_split_adjusted") is True
        assert item["ema_50"] is not None and item["ema_50"] < 40.0
        assert item["ema_200"] is not None and item["ema_200"] < 40.0
        assert item["resistance_1"] > 28.0 and item["resistance_1"] <= 28.0 * 1.45
        assert item.get("fundamentals_split_adjusted") is True
        assert item["eps"] < 3.0
        assert item["book_value_per_share"] < 15.0


class _FakeAfternoonQuery(_FakeQuery):
    @property
    def not_(self):
        return self

    def neq(self, *_args, **_kwargs):
        return self

    def is_(self, *_args, **_kwargs):
        return self

    def ilike(self, *_args, **_kwargs):
        return self

    def single(self):
        return SimpleNamespace(data=self._rows[0] if self._rows else None)

    def maybe_single(self):
        return SimpleNamespace(data=self._rows[0] if self._rows else None)


class _FakeAfternoonSB:
    def __init__(self, handler):
        self._handler = handler

    def from_(self, name):
        return _FakeAfternoonQuery(self._handler(name))

    def table(self, name):
        return self.from_(name)


class TestDeepRootFixes20261207Afternoon:
    def test_accumulation_stocks_egx_and_non_egx_sanitizes_levels_rvol_and_temporal_note(self):
        from api.agentic_chat import tools_execution as te

        def _egx_handler(tbl: str):
            if tbl == "stock_scans_summary":
                return [
                    {
                        "symbol": "FWRY",
                        "scan_date": "2026-12-03",
                        "signal": "ACCUMULATION",
                        "wyckoff_phase": "C_SPRING",
                        "acc_score": 82,
                        "vol_ratio": 1.85,
                        "consecutive_acc_days": 5,
                    }
                ]
            if tbl == "stocks":
                return [{"symbol": "FWRY", "name": "Fawry", "name_ar": "فوري"}]
            if tbl == "stock_technical_indicators":
                return [
                    {
                        "symbol": "FWRY",
                        "close": 18.62,
                        "change_pct": 1.2,
                        "rsi_14": 56.0,
                        "r_vol": None,
                        "atr_14": 0.45,
                        "bb_lower": 17.90,
                        "bb_upper": 18.62,
                        "king_ai_score": 78,
                        "egx_ai_score": 80,
                        "date": "2026-12-07",
                    }
                ]
            return []

        def _tasi_handler(tbl: str):
            if tbl == "stock_scans_summary":
                return [
                    {
                        "symbol": "1120",
                        "scan_date": "2026-12-04",
                        "signal": "ACCUMULATION",
                        "wyckoff_phase": "D_SOS",
                        "acc_score": 79,
                        "vol_ratio": 2.10,
                        "consecutive_acc_days": 4,
                        "rsi_14": 58.0,
                        "change_pct": 0.9,
                    }
                ]
            if tbl == "stock_technical_indicators":
                return [
                    {
                        "symbol": "1120",
                        "close": 95.0,
                        "change_pct": 0.9,
                        "rsi_14": 58.0,
                        "r_vol": 2.10,
                        "atr_14": 1.50,
                        "bb_lower": 92.0,
                        "bb_upper": 95.0,
                        "king_ai_score": 81,
                        "date": "2026-12-07",
                    }
                ]
            return []

        te._TOOL_CACHE.clear()
        try:
            with patch.object(te, "_get_sb", return_value=_FakeAfternoonSB(_egx_handler)), \
                 patch.object(te, "is_sharia_compliant", return_value=True):
                egx_res = te._sync_get_accumulation_stocks(market="EGX")
            assert egx_res["status"] == "success"
            fwry = egx_res["accumulation_stocks"][0]
            assert fwry["resistance_1"] is not None and fwry["resistance_1"] > 18.62
            assert fwry["r_vol"] == 1.85
            assert fwry["wyckoff_scan_date"] == "2026-12-03"
            assert fwry["price_date"] == "2026-12-07"
            assert "تنبيه توقيت" in str(egx_res.get("scan_temporal_note_ar") or "")
            assert "wyckoff_scan_date" in str(egx_res.get("scan_temporal_note_ar") or "")

            with patch.object(te, "_get_sb_for_market", return_value=_FakeAfternoonSB(_tasi_handler)), \
                 patch.object(te, "_get_market_stocks_catalog", return_value=[{"symbol": "1120", "name": "Al Rajhi", "name_ar": "الراجحي", "is_sharia": True}]), \
                 patch.object(te, "is_sharia_compliant", return_value=True):
                tasi_res = te._sync_get_accumulation_stocks(market="TADAWUL")
            assert tasi_res["status"] == "success"
            rajhi = tasi_res["accumulation_stocks"][0]
            assert rajhi["resistance_1"] is not None and rajhi["resistance_1"] > 95.0
            assert rajhi["r_vol"] is not None
            assert rajhi["wyckoff_scan_date"] == "2026-12-04"
            assert rajhi["price_date"] == "2026-12-07"
            assert "تنبيه توقيت" in str(tasi_res.get("scan_temporal_note_ar") or "")
            assert "wyckoff_scan_date" in str(tasi_res.get("scan_temporal_note_ar") or "")
        finally:
            te._TOOL_CACHE.clear()

    def test_manage_portfolio_view_sanitizes_compressed_bb_resistance_est(self):
        from api.agentic_chat import tools_execution as te

        def _port_handler(tbl: str):
            if tbl in ("positions", "user_portfolios"):
                return [
                    {
                        "id": "p1",
                        "user_id": "u-test",
                        "symbol": "FWRY",
                        "quantity": 100,
                        "buy_price": 17.50,
                        "avg_buy_price": 17.50,
                        "market": "EGX",
                        "status": "open",
                        "created_at": "2026-11-01T10:00:00Z",
                    }
                ]
            if tbl in ("profiles", "user_portfolio_cash"):
                return [{"id": "u-test", "user_id": "u-test", "cash_balance": 5000.0}]
            if tbl == "stock_technical_indicators":
                return [
                    {
                        "symbol": "FWRY",
                        "close": 18.62,
                        "change_pct": 1.1,
                        "rsi_14": 57.0,
                        "ema_50": 18.00,
                        "ema_200": 17.20,
                        "bb_lower": 17.90,
                        "bb_upper": 18.62,
                        "atr_14": 0.45,
                        "egx_ai_score": 78,
                        "date": "2026-12-07",
                    }
                ]
            if tbl == "stocks":
                return [{"symbol": "FWRY", "name_ar": "فوري"}]
            return []

        te._TOOL_CACHE.clear()
        try:
            with patch.object(te, "_get_sb", return_value=_FakeAfternoonSB(_port_handler)), \
                 patch.object(te, "_sync_get_stock", return_value={"status": "success", "stocks": []}):
                res = te._sync_manage_portfolio(user_id="u-test", operation="view")
            assert res["status"] == "success"
            holdings = res.get("holdings") or res.get("positions") or res.get("portfolio") or []
            assert len(holdings) == 1
            h = holdings[0]
            assert h["resistance_est"] is not None and h["resistance_est"] > 18.62
        finally:
            te._TOOL_CACHE.clear()

    def test_scheduled_automations_large_portfolio_dynamic_tokens_clean_truncation_and_cache_skip(self):
        from api import scheduled_automations_worker as worker

        syms = [f"SYM{i:02d}" for i in range(1, 16)]
        port_rows = [
            {"symbol": s, "quantity": 100, "avg_buy_price": 10.0, "market": "EGX"}
            for s in syms
        ]
        ti_rows = [
            {
                "symbol": s,
                "date": "2026-12-07",
                "close": 12.0,
                "change_pct": 1.2,
                "rsi_14": 56.0,
                "ema_20": 11.5,
                "ema_50": 11.0,
                "ema_200": 10.5,
                "r_vol": 1.4,
                "bb_upper": 13.0,
                "bb_lower": 11.2,
                "atr_14": 0.4,
                "egx_ai_score": 76,
            }
            for s in syms
        ]

        def _fake_sb_req(endpoint: str, **_kw):
            if endpoint.startswith(("positions?", "user_portfolios?")):
                return port_rows
            if endpoint.startswith("stocks?"):
                return [{"symbol": s, "name": s, "name_ar": s} for s in syms]
            if endpoint.startswith("stock_technical_indicators?"):
                return ti_rows
            if endpoint.startswith("stock_scans_summary?"):
                if "select=scan_date" in endpoint:
                    return [{"scan_date": "2026-12-05"}]
                return [
                    {
                        "symbol": "SYM01",
                        "scan_date": "2026-12-05",
                        "signal": "ACCUMULATION",
                        "wyckoff_phase": "C_SPRING",
                        "acc_score": 80,
                        "vol_ratio": 1.5,
                        "consecutive_acc_days": 4,
                        "rsi_14": 56.0,
                        "change_pct": 1.2,
                    }
                ]
            return []

        captured_payload = {}

        class _FakeResp:
            status_code = 200

            def json(self):
                return {
                    "choices": [
                        {
                            "finish_reason": "length",
                            "message": {
                                "content": "• #SYM01: السهم فوق المتوسطات وإيجابي.\n1. **لا متوسطات هابطة جديدة** على الأس"
                            },
                        }
                    ],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 6144},
                }

        def _fake_post(_url, json=None, **_kw):
            captured_payload.update(json or {})
            return _FakeResp()

        worker._clear_automation_snapshot_cache()
        worker._cached_market_stocks.clear()
        try:
            with patch.dict("os.environ", {"DEEPSEEK_API_KEY": "sk-test-dummy"}), \
                 patch.object(worker, "_supabase_request", side_effect=_fake_sb_req), \
                 patch.object(worker.requests, "post", side_effect=_fake_post):
                brief = worker._fetch_market_indicators_brief(
                    syms,
                    prompt="حلل محفظتي كلها وفرص التجميع",
                    user_id="user-15",
                    market="EGX",
                )
                assert "[تاريخ مسح وايكوف: 2026-12-05]" in brief
                reply = worker._generate_ai_consultation(
                    "حلل محفظتي كلها",
                    "TestUser",
                    user_id="user-15",
                )
            assert captured_payload["max_tokens"] == 6144
            assert "تنسيق مختصر إلزامي للمحافظ الكبيرة" in captured_payload["messages"][1]["content"]
            assert "على الأس" not in reply
            assert "اختصار بقية التفاصيل" in reply
            assert getattr(worker._AUTO_METRICS_TLS, "last_cache_key", None) is None
            snaps = getattr(worker._AUTO_METRICS_TLS, "last_snapshot_payloads", None) or []
            assert snaps and snaps[0]["stocks"][0]["above_all_emas"] is True
        finally:
            worker._clear_automation_snapshot_cache()
            worker._cached_market_stocks.clear()

    def test_output_guard_check_f4_contradictory_only_stock_and_false_above_emas(self):
        from api.agentic_chat.output_guard import verify_and_guard_reply
        from api.agentic_chat.prompts import AGENTIC_SYSTEM_PROMPT

        multi_payloads = [
            {
                "stocks": [
                    {"symbol": "JUFO", "close": 31.0, "above_all_emas": True},
                    {"symbol": "FWRY", "close": 18.6, "above_all_emas": True},
                    {"symbol": "ASCM", "close": 52.0, "above_all_emas": True},
                ]
            }
        ]
        bad_text = (
            "يُعد JUFO السهم الوحيد الصاعد حالياً بجانب FWRY وASCM.\n"
            "كما أن JUFO هو السهم الوحيد فوق المتوسطات الآن."
        )
        res = verify_and_guard_reply(bad_text, multi_payloads, market="EGX")
        assert "contradictory_only_stock_fixed" in res["warnings"]
        assert "false_only_above_emas_fixed" in res["warnings"]
        assert "السهم الوحيد" not in res["reply"]
        assert "أحد الأسهم" in res["reply"]
        assert "من بين الأسهم" in res["reply"]
        assert "FWRY" in res["reply"] and "ASCM" in res["reply"]

        # Valid single stock above all EMAs must NOT be modified
        single_payloads = [
            {
                "stocks": [
                    {"symbol": "JUFO", "close": 31.0, "above_all_emas": True},
                    {"symbol": "ABUK", "close": 45.0, "above_all_emas": False},
                ]
            }
        ]
        valid_text = "JUFO هو السهم الوحيد فوق المتوسطات حالياً."
        res_ok = verify_and_guard_reply(valid_text, single_payloads, market="EGX")
        assert "contradictory_only_stock_fixed" not in res_ok["warnings"]
        assert "false_only_above_emas_fixed" not in res_ok["warnings"]
        assert res_ok["reply"] == valid_text

        # Prompts guard check
        assert "wyckoff_scan_date" in AGENTIC_SYSTEM_PROMPT and "price_date" in AGENTIC_SYSTEM_PROMPT
        assert "بجانب" in AGENTIC_SYSTEM_PROMPT

