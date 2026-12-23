"""
Offline deterministic regression tests for the 2026-11-28 ARTORO AI Chat structural fixes:
1. Check G (Multi-Stock Price Cross-Verification + Ungrounded History Table Circuit-Breaker — [22]/[26]).
2. Split-EMA bear-market guard (KORA 2.13 vs 2.57) + Dual Fair-Value parity ([11]/[12]).
3. Small-portfolio optimizer accounting invariant (totalSellValue == leftoverCash delta) + currentSectorBreakdown ([28]).
4. Unified fuzzy Arabic alias rescue ('بلم هيلز' -> PHDC) across hints, cache key, and standalone detection ([29]).
5. Bare Arabic company names ('القاهرة للدواجن', 'جلاكسو') unlocking 0-token Early Cache ([14]/[21]).
6. Canonical Preset Fast-Track for `vip_top_stocks` ([25]/[33]), 4096 max_tokens ([23]), weekend Sunday note,
   vision prompt dedupe, Telegram 4600-char compaction + guard_warnings logging, and zero hardcoded quantity:100 in StockCard.tsx.
"""

from __future__ import annotations

from pathlib import Path
import numpy as np

from api.agentic_chat.output_guard import verify_and_guard_reply
from api.agentic_chat.tools_execution import (
    _detect_and_adjust_price_split,
    _sync_get_fair_value,
    _sync_get_disclosures,
)
from api.agentic_chat.pipeline import (
    known_symbol_hints,
    _is_unambiguous_standalone_input,
    _resolve_query_market,
    _dedupe_redundant_disclosure_calls,
)
from api.agentic_chat.analysis_cache import build_analysis_cache_key, resolve_scoped_cache_key
from api.agentic_chat.market_registry import EGX_USD_SYMBOLS, currency_for_symbol
from api.fair_value_engine import normalize_fundamentals_for_valuation
from api.stock_aliases import fuzzy_resolve_arabic_alias_match, resolve_stock_symbol
from api.portfolio_or_optimizer import AssetInput, optimize_portfolio_or

ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# 1. Check G: Ungrounded History Table Circuit-Breaker & Multi-Stock Price Check
# ---------------------------------------------------------------------------

def test_check_g2_quarantines_ungrounded_history_table_hallucination():
    """Reproduces [26]: manage_portfolio returned 0 positions, yet LLM fabricated an 11-stock table with GSSC=8.42."""
    hallucinated_reply = (
        "# 📭 محفظتك المسجلة فاضية\n\n"
        "| # | السهم | الكود | السعر (ج.م) | التغير | RSI | القيمة العادلة | الشرعية |\n"
        "|---|---|---|---|---|---|---|---|\n"
        "| 1 | أبو ظبي الإسلامي | ADIB | 45.98 | +0.11% | 35.28 | 67.56 | ✅ |\n"
        "| 8 | إي إف جي هيرميس | EFIH | 24.50 | -0.81% | 44.90 | 19.80 | ✅ |\n"
        "| 9 | جي إس سي | GSSC | 8.42 | -0.47% | 38.20 | 7.10 | ✅ |\n"
        "| 11 | زهرة للزيوت | ZEOT | 12.85 | -0.39% | 42.10 | 10.90 | ✅ |\n"
    )
    tool_payloads = [
        {"status": "success", "operation": "view", "positions": [], "cash_balance": 0.0}
    ]
    res = verify_and_guard_reply(hallucinated_reply, tool_payloads, market="EGX")
    assert any(w.startswith("ungrounded_stock_table:") for w in res["warnings"])
    assert res["block_cache"] is True
    assert "حماية دقة البيانات التلقائية" in res["reply"]
    # Every fabricated figure MUST be scrubbed so the user NEVER sees GSSC = 8.42 or fake RSI/FV
    assert "8.42" not in res["reply"]
    assert "38.20" not in res["reply"]
    assert "24.50" not in res["reply"]
    assert "12.85" not in res["reply"]
    assert "⚠️ غير مُحدّث في هذا الدور" in res["reply"]


def test_check_g1_verifies_multi_stock_prices_and_passes_grounded_table():
    """Grounded table passes with 0 warnings; >5% price error in a grounded table gets caught."""
    tool_payloads = [
        {
            "status": "success",
            "stocks": [
                {"symbol": "GSSC", "close": 225.25, "currency": "ج.م"},
                {"symbol": "EFIH", "close": 24.61, "currency": "ج.م"},
            ],
        }
    ]
    good_reply = (
        "| # | السهم | الكود | السعر (ج.م) | RSI | الشرعية |\n"
        "|---|---|---|---|---|---|\n"
        "| 1 | الصوامع والتخزين | GSSC | 225.25 | 26.24 | ❌ |\n"
        "| 2 | إي فاينانس | EFIH | 24.61 | 59.49 | ✅ |\n"
    )
    good_res = verify_and_guard_reply(good_reply, tool_payloads, market="EGX")
    assert good_res["warnings"] == []
    assert good_res["block_cache"] is False

    bad_reply = (
        "| # | السهم | الكود | السعر (ج.م) | RSI | الشرعية |\n"
        "|---|---|---|---|---|---|\n"
        "| 1 | الصوامع والتخزين | GSSC | 8.42 | 26.24 | ❌ |\n"
        "| 2 | إي فاينانس | EFIH | 24.61 | 59.49 | ✅ |\n"
    )
    bad_res = verify_and_guard_reply(bad_reply, tool_payloads, market="EGX")
    assert any(w.startswith("multi_stock_price_mismatch:GSSC:") for w in bad_res["warnings"])
    assert bad_res["block_cache"] is True
    assert "225.25 ج.م" in bad_res["reply"]


# ---------------------------------------------------------------------------
# 2. Split-EMA False Positive Fix (KORA) & Dual Fair-Value Tolerance
# ---------------------------------------------------------------------------

def test_bear_drawdown_does_not_trigger_false_split_ema_while_real_split_still_triggers():
    """KORA's gradual -44% bear decline (3.39 -> 1.88) keeps DB EMA200=2.9495; POUL's 3.7:1 split still adjusts."""
    # Gradual decline (no overnight <0.45x jump), max_25 ~ 2.05, DB EMA200 = 2.9495 (1.44x max_25 < 1.85x)
    kora_desc = [{"close": round(1.88 + i * 0.025, 4)} for i in range(60)]
    ema50, ema200, sf, adj = _detect_and_adjust_price_split(kora_desc, 2.3211, 2.9495, 1.88)
    assert adj is False
    assert sf is None
    assert ema200 == 2.9495

    # Real corporate split (POUL overnight drop 39.89 -> 10.79, ratio 0.27 < 0.45)
    poul_desc = [{"close": 6.83 + (i * 0.05)} for i in range(25)] + [{"close": 39.89} for _ in range(20)]
    p_ema50, p_ema200, p_sf, p_adj = _detect_and_adjust_price_split(poul_desc, 9.16, 9.16, 6.83)
    assert p_adj is True
    assert p_sf is not None and p_sf < 0.45
    assert p_ema50 is not None and p_ema200 is not None


def test_output_guard_accepts_any_tool_returned_fair_value_and_flags_real_fabrication():
    """If get_stock and get_fair_value return valid values, Check F never cries wolf — yet catches fabricated 9.99."""
    payloads = [
        {"status": "success", "stocks": [{"symbol": "KORA", "close": 1.88, "fair_value": 2.13, "currency": "ج.م"}]},
        {
            "status": "success",
            "fair_value_stocks": [
                {
                    "symbol": "KORA",
                    "current_price": 1.88,
                    "fair_value": 2.57,
                    "currency": "ج.م",
                    "status_ar": "أقل من السعر العادل 🟢",
                    "formula_substitution_ar": "(0.60 × 2.95) + (0.40 × 1.99) = 2.57 ج.م",
                }
            ],
        },
    ]
    ok_reply = "**السعر الأخير:** 1.88 ج.م | **القيمة العادلة:** 2.57 ج.م"
    ok_res = verify_and_guard_reply(ok_reply, payloads, market="EGX")
    assert not any(w.startswith("fair_value_hallucination") for w in ok_res["warnings"])

    fake_reply = "**السعر الأخير:** 1.88 ج.م | **القيمة العادلة:** 9.99 ج.م"
    fake_res = verify_and_guard_reply(fake_reply, payloads, market="EGX")
    assert any(w.startswith("fair_value_hallucination:KORA:") for w in fake_res["warnings"])


# ---------------------------------------------------------------------------
# 3. Small-Portfolio Optimizer Accounting Invariant & Current Sector Breakdown
# ---------------------------------------------------------------------------

def test_small_portfolio_optimizer_reconciles_sales_and_preserves_current_sectors():
    """Reproduces [28]: 254.70 EGP portfolio (KORA 100 @ 1.88 + LUTS 100 @ 0.667 excluded)."""
    dates = [f"2026-10-{d:02d}" for d in range(1, 31)]
    rng = np.random.default_rng(42)
    kora_rets = {dt: float(r) for dt, r in zip(dates, rng.normal(0.0, 0.015, len(dates)))}
    luts_rets = {dt: float(r) for dt, r in zip(dates, rng.normal(0.0, 0.02, len(dates)))}

    assets = [
        AssetInput(
            symbol="KORA",
            name_ar="قرة للطاقة",
            sector="طاقة ومرافق",
            price=1.88,
            returns_by_date=kora_rets,
            current_shares=100,
        ),
        AssetInput(
            symbol="LUTS",
            name_ar="لوتس للاستثمار",
            sector="خدمات مالية غير مصرفية",
            price=0.667,
            returns_by_date=luts_rets,
            current_shares=100,
            max_weight_override=0.0,
            exclusion_reason="شركة خاسرة (EPS سلبي)",
        ),
    ]
    res = optimize_portfolio_or(
        assets,
        total_capital=254.70,
        objective="hrp",
        max_weight_pct=35.0,
        max_sector_pct=45.0,
    )
    by_sym = {r["symbol"]: r for r in res["allocations"]}
    assert by_sym["LUTS"]["action"] == "SELL"
    assert by_sym["KORA"]["action"] == "SELL"
    assert by_sym["KORA"]["deltaShares"] < 0

    ts = res["tradeSummary"]
    assert ts["sellCount"] == 2
    assert abs(ts["totalSellValue"] - res["leftoverCash"]) < 0.05
    # Current sectors MUST reflect both holdings before LUTS exclusion
    curr_sectors = {s["sector"] for s in res["currentSectorBreakdown"]}
    assert "طاقة ومرافق" in curr_sectors
    assert "خدمات مالية غير مصرفية" in curr_sectors


# ---------------------------------------------------------------------------
# 4. Unified Fuzzy Arabic Alias Rescue + Bare Arabic Standalone Early Cache
# ---------------------------------------------------------------------------

def test_fuzzy_arabic_typo_unified_across_hints_cache_and_standalone():
    """'بلم هيلز' (1-letter typo for 'بالم هيلز') resolves to PHDC across ALL 3 subsystems."""
    assert resolve_stock_symbol("بلم هيلز") == "PHDC"
    assert fuzzy_resolve_arabic_alias_match("بلم هيلز") == ("بلم هيلز", "PHDC")

    hints = known_symbol_hints("بلم هيلز")
    assert hints and hints[0]["symbols"] == ["PHDC"]

    assert build_analysis_cache_key("بلم هيلز", market="EGX") == "vip_stock_PHDC"
    assert build_analysis_cache_key("حلل سهم بلم هيلز", market="EGX") == "vip_stock_PHDC"
    assert build_analysis_cache_key("بلم هيلز ليه نزل النهارده", market="EGX") is None

    assert _is_unambiguous_standalone_input("بلم هيلز", market="EGX") is True
    assert _is_unambiguous_standalone_input("حلل سهم بلم هيلز", market="EGX") is False


def test_bare_arabic_company_names_are_unambiguous_standalone_for_early_cache():
    """'القاهرة للدواجن' ([14]) & 'جلاكسو' ([21]) unlock 0-token Early Cache even with conversation history."""
    assert _is_unambiguous_standalone_input("القاهرة للدواجن", market="EGX") is True
    assert _is_unambiguous_standalone_input("جلاكسو", market="EGX") is True
    assert _is_unambiguous_standalone_input("لوتس", market="EGX") is True
    # Multi-word prompts MUST remain False to protect contextual-followup semantics
    assert _is_unambiguous_standalone_input("حلل سهم PHDC", market="EGX") is False
    assert _is_unambiguous_standalone_input("ما رأيك في جلاكسو", market="EGX") is False


# ---------------------------------------------------------------------------
# 5. Architectural Contract Checks (Fast-Track, 4096 max_tokens, Telegram, StockCard)
# ---------------------------------------------------------------------------

def test_pipeline_telegram_and_stockcard_structural_contracts():
    pipeline_src = (ROOT / "api" / "agentic_chat" / "pipeline.py").read_text(encoding="utf-8")
    assert '"vip_top_stocks"' in pipeline_src
    assert '"max_tokens": 3000' not in pipeline_src
    from api.agentic_chat.pipeline import _response_output_token_limit
    assert _response_output_token_limit(None) == 4096
    assert _response_output_token_limit({"symbols": list(range(20))}) == 4096
    assert _response_output_token_limit({"symbols": list(range(21))}) == 6144
    assert _response_output_token_limit({"symbols": list(range(200))}) == 6144
    assert pipeline_src.count('"max_tokens": output_token_limit') >= 3
    assert "response_truncated" in pipeline_src
    assert "يوم الأحد القادم" in pipeline_src
    assert "أداة get_stock فقط (ولا تستدعِ get_stock_levels المكررة)" in pipeline_src

    tg_src = (ROOT / "api" / "native_telegram_vip_chat.py").read_text(encoding="utf-8")
    assert "reply_text[:1600]" not in tg_src
    assert "_compact_history_content(reply_text" in tg_src
    assert 'common_meta["guard_warnings"]' in tg_src
    assert "📷 صورة مرفقة للتحليل" in tg_src

    stock_card_src = (ROOT / "web" / "src" / "components" / "chat" / "StockCard.tsx").read_text(encoding="utf-8")
    assert "quantity: 100" not in stock_card_src
    assert "/api/portfolio" not in stock_card_src


# ---------------------------------------------------------------------------
# 6. QA Adversarial Regression Tests (5 Legitimate Table Shapes, 50-Row Split FV,
#    40-Seed Zero-Cash Budget Ceiling, and Saudi Exact Alias Priority)
# ---------------------------------------------------------------------------

def test_check_g_zero_false_positives_on_all_five_legitimate_table_shapes():
    """All 5 legitimate Markdown table formats must produce 0 warnings and block_cache=False."""
    comi_payload = [{"status": "success", "stocks": [{"symbol": "COMI", "close": 85.0, "currency": "ج.م"}]}]

    # 1. DCA plan table (no stock column, 2500 EGP tranche amount)
    dca_table = (
        "| الدفعة | المبلغ | السعر | الدعم |\n"
        "|---|---|---|---|\n"
        "| الدفعة الأولى | 2500 | 82.00 | 80.00 |\n"
        "| الدفعة الثانية | 2500 | 79.00 | 78.00 |\n"
    )
    r1 = verify_and_guard_reply(dca_table, comi_payload, market="EGX")
    assert r1["warnings"] == [] and r1["block_cache"] is False

    # 2. Portfolio table with Arabic names + 4-digit share quantities (1500, 2500)
    pf_payload = [
        {
            "status": "success",
            "operation": "view",
            "positions": [
                {"symbol": "COMI", "current_price": 85.0, "currency": "ج.م"},
                {"symbol": "FWRY", "current_price": 17.2, "currency": "ج.م"},
            ],
        }
    ]
    pf_table = (
        "| السهم | الكمية | السعر الحالي | التغير |\n"
        "|---|---|---|---|\n"
        "| البنك التجاري الدولي | 1500 | 85.00 | +1.2% |\n"
        "| فوري | 2500 | 17.20 | -0.3% |\n"
    )
    r2 = verify_and_guard_reply(pf_table, pf_payload, market="EGX")
    assert r2["warnings"] == [] and r2["block_cache"] is False

    # 3. Arabic stock table with English rating/signal words (STRONG, HIGH)
    sig_table = (
        "| السهم | السعر (ج.م) | الإشارة | التقييم |\n"
        "|---|---|---|---|\n"
        "| البنك التجاري الدولي (COMI) | 85.00 | STRONG | HIGH |\n"
    )
    r3 = verify_and_guard_reply(sig_table, comi_payload, market="EGX")
    assert r3["warnings"] == [] and r3["block_cache"] is False

    # 4. Open recommendations table with 'السعر عند الدخول' before 'السعر الحالي'
    recs_table = (
        "| السهم | السعر عند الدخول | السعر الحالي | التغير | التقييم |\n"
        "|---|---|---|---|---|\n"
        "| التجاري الدولي (COMI) | 75.00 | 85.00 | +13.3% | إيجابي |\n"
    )
    r4 = verify_and_guard_reply(recs_table, comi_payload, market="EGX")
    assert r4["warnings"] == [] and r4["block_cache"] is False

    # 5. English headers with 'Entry Price' before 'Current Price'
    en_table = (
        "| Stock | Entry Price | Current Price | RSI |\n"
        "|---|---|---|---|\n"
        "| COMI | 75.00 | 85.00 | 58.2 |\n"
    )
    r5 = verify_and_guard_reply(en_table, comi_payload, market="EGX")
    assert r5["warnings"] == [] and r5["block_cache"] is False


def test_sync_get_fair_value_deduplicates_50_rows_and_queries_split_history(monkeypatch):
    """When stock_technical_indicators returns 50 multi-date rows for 1 symbol (POUL), split history MUST be queried."""
    queried_tables: list[tuple[str, int | None]] = []

    class _FakeResp:
        def __init__(self, data):
            self.data = data

    class _FakeQuery:
        def __init__(self, table_name: str):
            self.table_name = table_name
            self._limit: int | None = None

        def select(self, *_a, **_kw):
            return self

        def eq(self, *_a, **_kw):
            return self

        def in_(self, *_a, **_kw):
            return self

        def order(self, *_a, **_kw):
            return self

        def limit(self, n):
            self._limit = n
            return self

        def execute(self):
            queried_tables.append((self.table_name, self._limit))
            if self.table_name == "stock_technical_indicators":
                return _FakeResp([
                    {
                        "symbol": "POUL",
                        "close": 6.83,
                        "change_pct": 1.49,
                        "vwap_20": 7.45,
                        "ema_50": 9.17,
                        "ema_200": 9.16,
                        "date": f"2026-11-{max(1, 26 - (i % 25)):02d}",
                    }
                    for i in range(50)
                ])
            if self.table_name == "stock_fundamentals":
                return _FakeResp([])
            if self.table_name == "stock_prices":
                # Overnight split 39.89 -> 10.79 (ratio 0.27 < 0.45)
                rows = [{"symbol": "POUL", "date": f"2026-11-{26 - i:02d}", "close": 6.83 + i * 0.05} for i in range(25)]
                rows += [{"symbol": "POUL", "date": f"2026-09-{25 - i:02d}", "close": 39.89} for i in range(20)]
                return _FakeResp(rows)
            return _FakeResp([])

    class _FakeSB:
        def from_(self, name: str):
            return _FakeQuery(name)

    monkeypatch.setattr("api.agentic_chat.tools_execution._get_sb", lambda: _FakeSB())
    res = _sync_get_fair_value(symbols=["POUL"], mode="specific_stocks", market="EGX")
    assert res["status"] == "success"
    price_calls = [lim for tbl, lim in queried_tables if tbl == "stock_prices"]
    assert len(price_calls) == 1
    assert price_calls[0] == 120


def test_optimizer_zero_cash_40_seeds_never_overshoots_capital():
    """Zero-cash 6-stock 20,000 EGP portfolios across 40 seeds must NEVER exceed capital or emit unfunded BUYs."""
    dates = [f"2026-10-{d:02d}" for d in range(1, 31)]
    sectors = ["بنوك", "عقارات", "أغذية", "كيماويات", "اتصالات", "صناعة"]
    prices = [100.0, 50.0, 40.0, 25.0, 20.0, 10.0]
    shares = [40, 60, 75, 160, 200, 200]  # sum = 4000+3000+3000+4000+4000+2000 = 20,000 EGP (0 cash)

    for seed in range(40):
        rng = np.random.default_rng(seed)
        assets = [
            AssetInput(
                symbol=f"SYM{k}",
                name_ar=f"سهم {k}",
                sector=sectors[k],
                price=prices[k],
                returns_by_date={dt: float(r) for dt, r in zip(dates, rng.normal(0.0, 0.015 + k * 0.003, len(dates)))},
                current_shares=shares[k],
            )
            for k in range(6)
        ]
        res = optimize_portfolio_or(
            assets,
            total_capital=20000.0,
            objective="hrp",
            max_weight_pct=35.0,
            max_sector_pct=45.0,
        )
        assert res["investedAmount"] <= res["totalCapital"] + 1e-6, f"seed {seed} overshot capital"
        assert abs((res["totalCapital"] - res["investedAmount"]) - res["leftoverCash"]) < 0.02, f"seed {seed} cash mismatch"
        ts = res["tradeSummary"]
        assert ts["totalBuyValue"] <= ts["totalSellValue"] + 1e-6, f"seed {seed} unfunded buy"
        assert abs(ts["netCashDelta"] - res["leftoverCash"]) < 0.02, f"seed {seed} netCashDelta mismatch"


def test_saudi_exact_alias_never_polluted_by_egx_fuzzy_fallback():
    """Exact Saudi company names (e.g. 'جي آي جي') must resolve ONLY to TASI 8250, never polluted by EGX fuzzy BIGP."""
    hints = known_symbol_hints("جي آي جي")
    assert len(hints) == 1
    assert hints[0]["symbols"] == ["8250"]
    assert hints[0]["market"] == "TASI"
    mkt, is_cross = _resolve_query_market("جي آي جي", active_market="EGX", hints=hints)
    assert mkt == "TADAWUL"
    assert is_cross is False


# ---------------------------------------------------------------------------
# 7. 2026-11-28 Evening Audit Fixes: EGX USD Symbols, Intraday Fast-Track,
#    2-Word Ticker Standalone, Disclosure Dedupe, and Once-Per-Day Web Guard
# ---------------------------------------------------------------------------

def test_egx_usd_symbols_parity_and_cfgh_usd_conversion():
    """All 5 newly discovered USD-traded EGX tickers must report '$' and normalize EGP fundamentals to USD."""
    for sym in ("CFGH", "EGSA", "SEIGA", "SPHT", "VLMR", "FAITA", "EGBE", "MOIL", "SAIB"):
        assert sym in EGX_USD_SYMBOLS
        assert currency_for_symbol(sym, "EGX") == "$"
    # Misclassified EGP stocks must NOT be in EGX_USD_SYMBOLS
    for egp_sym in ("MENA", "CERA", "VERT", "PHTV", "GMCI", "ADPC", "SCTS", "COMI"):
        assert egp_sym not in EGX_USD_SYMBOLS
        assert currency_for_symbol(egp_sym, "EGX") == "ج.م"

    # CFGH EGP fundamentals (eps=1.4008, peRatio=4.22, close=$0.107 -> implied FX ~55.2x) must convert to USD
    norm_fd, changed = normalize_fundamentals_for_valuation(
        {"currency": "EGP", "eps": 1.4008, "peRatio": 4.22, "bookValuePerShare": 4.57, "pbRatio": 1.14},
        0.107,
        symbol="CFGH",
        market="EGX",
    )
    assert changed is True
    assert norm_fd["eps"] < 0.05
    assert norm_fd["bookValuePerShare"] < 0.15

    # Frontend fair-value.ts must have EXACT 16-symbol parity with EGX_USD_SYMBOLS
    import re as _re
    ts_src = (ROOT / "web" / "src" / "lib" / "market" / "fair-value.ts").read_text(encoding="utf-8")
    m_set = _re.search(r"const\s+EGX_USD_SYMBOLS\s*=\s*new\s+Set\(\[(.*?)\]\)", ts_src, _re.DOTALL)
    assert m_set is not None
    ts_syms = set(_re.findall(r'"([A-Z0-9_]+)"', m_set.group(1)))
    assert ts_syms == set(EGX_USD_SYMBOLS)


def test_intraday_signals_fast_track_and_two_word_ticker_standalone():
    """'⚡ إشارات المضاربة اللحظية' maps to vip_intraday_signals + standalone=True; constrained variants stay None."""
    assert build_analysis_cache_key("⚡ إشارات المضاربة اللحظية", market="EGX") == "vip_intraday_signals"
    assert _is_unambiguous_standalone_input("⚡ إشارات المضاربة اللحظية", market="EGX") is True
    assert _is_unambiguous_standalone_input("إشارات المضاربة اللحظية", market="EGX") is True

    # Negative assertions: Sharia, sector, price-filtered, stock-specific, and foreign-market intraday prompts MUST return None
    for constrained_q in (
        "إشارات المضاربة اللحظية للأسهم الشرعية",
        "إشارات المضاربة اللحظية للأسهم المتوافقة مع الشريعة",
        "إشارات المضاربة اللحظية لقطاع البنوك",
        "إشارات المضاربة اللحظية تحت 2 جنيه",
        "إشارات المضاربة اللحظية لأقل من 5 جنيه",
        "إشارات المضاربة اللحظية لسهم COMI",
        "إشارات المضاربة اللحظية للتجاري الدولي",
        "إشارات المضاربة اللحظية لفوري",
        "إشارات المضاربة اللحظية في قطر",
    ):
        assert build_analysis_cache_key(constrained_q, market="EGX") is None, f"Failed constraint guard: {constrained_q}"

    # B2B and cross-market scoped keys stay cleanly isolated
    assert resolve_scoped_cache_key("vip_intraday_signals", is_b2b=True, allow_recommendations=False, market="EGX") == "b2b_norecs:vip_intraday_signals"
    assert resolve_scoped_cache_key("vip_intraday_signals", is_b2b=False, allow_recommendations=True, market="TADAWUL") == "mkt_TADAWUL__vip_intraday_signals"

    # 2-word explicit ticker commands unlock Fast-Track while 3-word phrases stay False
    assert _is_unambiguous_standalone_input("ELKA تحليل", market="EGX") is True
    assert _is_unambiguous_standalone_input("تحليل ELKA", market="EGX") is True
    assert _is_unambiguous_standalone_input("حلل COMI", market="EGX") is True
    assert _is_unambiguous_standalone_input("حلل سهم PHDC", market="EGX") is False

    pipeline_src = (ROOT / "api" / "agentic_chat" / "pipeline.py").read_text(encoding="utf-8")
    assert '"vip_intraday_signals"' in pipeline_src


def test_dedupe_redundant_disclosure_calls_collapses_same_and_cross_round():
    """Reproduces [05] DGTZ calling get_disclosures 3x in one round -> collapsed into 1 unified 'all' call with safe limit."""
    calls = [
        (0, "get_stock", {"symbols": ["DGTZ"], "market": "EGX"}),
        (1, "get_disclosures", {"symbol": "DGTZ", "disclosure_type": "insider_trading", "limit": 3, "market": "EGX"}),
        (2, "get_disclosures", {"symbol": "DGTZ", "disclosure_type": "major_shareholders", "limit": 5, "market": "EGX"}),
        (3, "get_disclosures", {"symbol": "DGTZ", "disclosure_type": "all", "market": "EGX"}),
    ]
    active, sc = _dedupe_redundant_disclosure_calls(calls, default_market="EGX")
    assert len(active) == 2  # get_stock + 1 unified get_disclosures
    disc_active = [c for c in active if c[1] == "get_disclosures"]
    assert len(disc_active) == 1
    assert disc_active[0][0] == 1
    assert disc_active[0][2]["disclosure_type"] == "all"
    assert disc_active[0][2]["limit"] >= 10
    assert set(sc.keys()) == {2, 3}

    # Cross-round dedupe when ('EGX', 'DGTZ') was already fetched as 'all' in Round 1
    r2_calls = [(0, "get_disclosures", {"symbol": "DGTZ", "disclosure_type": "insider_trading", "market": "EGX"})]
    active2, sc2 = _dedupe_redundant_disclosure_calls(
        r2_calls, already_covered_disc_syms={("EGX", "DGTZ")}, default_market="EGX"
    )
    assert active2 == []
    assert 0 in sc2


def test_sync_get_disclosures_all_does_not_filter_by_literal_all(monkeypatch):
    """P0 regression: passing disclosure_type='all' MUST NOT emit .eq('disclosure_type', 'all') to Supabase."""
    eq_calls: list[tuple[str, str]] = []

    class _FakeResp:
        def __init__(self, data):
            self.data = data

    class _FakeQ:
        def __init__(self, tbl: str):
            self.tbl = tbl

        def select(self, *_a, **_kw):
            return self

        def order(self, *_a, **_kw):
            return self

        def limit(self, *_a, **_kw):
            return self

        def in_(self, *_a, **_kw):
            return self

        def eq(self, col: str, val):
            eq_calls.append((col, str(val)))
            return self

        def execute(self):
            if self.tbl == "egx_disclosures":
                return _FakeResp([
                    {
                        "symbol": "DGTZ",
                        "company_name": "ديجيتايز",
                        "disclosure_type": "major_shareholders",
                        "disclosure_date": "2026-11-09",
                        "title": "هيكل المساهمين",
                        "ai_summary": "تقرير دوري",
                        "sentiment": "neutral",
                    }
                ])
            return _FakeResp([])

    class _FakeSB:
        def from_(self, name: str):
            return _FakeQ(name)

    monkeypatch.setattr("api.agentic_chat.tools_execution._get_sb", lambda: _FakeSB())
    res = _sync_get_disclosures(symbol="DGTZ", disclosure_type="all", market="EGX")
    assert res["status"] == "success"
    assert res["count"] == 1
    assert ("disclosure_type", "all") not in eq_calls
    assert ("symbol", "DGTZ") in eq_calls

    # Specific filter still passes through accurately
    eq_calls.clear()
    _sync_get_disclosures(symbol="DGTZ", disclosure_type="insider_trading", market="EGX")
    assert ("disclosure_type", "insider_trading") in eq_calls


def test_once_per_day_vercel_web_deploy_rule_persisted():
    """Confirm the once-per-day Web/Vercel deploy rule is persisted across all repo AGENTS.md files."""
    for rel in ("AGENTS.md", ".agents/AGENTS.md"):
        content = (ROOT / rel).read_text(encoding="utf-8")
        assert "Once-Per-Day Web / Vercel Deploy Rule" in content


# ═══════════════════════════════════════════════════════════════════════════
# 10. Night Audit 2026-11-28 Fixes (TASI Equal-Weight Honesty, Index Unit &
#     EMA Direction Guards, known_symbol_hints Masking, Sharia Pre-Limit
#     Filter, Official Market Button Cache, GBCO Aliases & Search Dedupe)
# ═══════════════════════════════════════════════════════════════════════════


def test_tasi_equal_weight_index_honesty_and_index_unit_guard(monkeypatch):
    """
    [14] Equal-weight Saudi index (3,728.98) must NEVER be mislabeled as official TASI in SAR,
    and output_guard must fix currency units attached to stock indices (EGX30/TASI -> نقطة).
    """
    from api.agentic_chat.tools_execution import _sync_get_market

    monkeypatch.setattr("api.agentic_chat.tools_execution._get_tool_cached", lambda _k: None)
    monkeypatch.setattr("api.agentic_chat.tools_execution._set_tool_cached", lambda _k, _v: None)

    class _FakeResp:
        def __init__(self, data):
            self.data = data

    class _FakeQ:
        def __init__(self, tbl: str):
            self.tbl = tbl

        def select(self, *_a, **_kw):
            return self

        def eq(self, *_a, **_kw):
            return self

        def not_(self, *_a, **_kw):
            return self

        @property
        def is_(self):
            return lambda *_a, **_kw: self

        def order(self, *_a, **_kw):
            return self

        def limit(self, *_a, **_kw):
            return self

        def execute(self):
            if self.tbl == "market_index":
                return _FakeResp([
                    {"date": "2026-11-26", "close": 3728.98, "ret": 0.0021, "source": "equal_weight"},
                ])
            if self.tbl == "market_cache":
                return _FakeResp([{"payload": {"top_gainers": [{"symbol": "8260", "close": 3.94, "change_pct": 9.75}], "top_losers": []}}])
            return _FakeResp([])

    class _FakeSB:
        def from_(self, name: str):
            return _FakeQ(name)

    monkeypatch.setattr("api.agentic_chat.tools_execution._get_sb_for_market", lambda _m: _FakeSB())
    monkeypatch.setattr("api.agentic_chat.tools_execution._is_real_saudi_sb", lambda _sb: False)
    res = _sync_get_market(market="TASI")
    assert res["status"] == "success"
    assert res["is_official_benchmark"] is False
    assert res["index_type"] == "equal_weight_composite"
    assert res["index_unit"] == "نقطة"
    assert res["composite_index_close"] == 3728.98
    assert "tasi_close" not in res
    assert "متساوي الأوزان" in res["index_name"]

    # Output guard fixes index currency units while leaving ALL equity prices untouched (even next to EGX30/TASI!)
    bad_reply = (
        "| المؤشر | الإغلاق | التغير |\n"
        "|---|---|---|\n"
        "| **EGX30** | **50,311.80 ج.م** | -0.45% |\n"
        "| TASI | 3,728.98 ر.س | +0.21% |\n"
        "| COMI | EGX30 | 120.50 ج.م |\n"
        "| 7203 | TASI | 1,050.00 ر.س |\n"
        "| الراجحي | تاسي | 88.50 ر.س |\n"
        "سهم الراجحي في تاسي عند 88.50 ر.س، وأقوى سهم في EGX30 بسعر 45.20 ج.م، وضمن مؤشر EGX33 وسعره 15.40 ج.م."
    )
    out = verify_and_guard_reply(bad_reply, [res], market="EGX")
    assert "50,311.80 نقطة" in out["reply"]
    assert "3,728.98 نقطة" in out["reply"]
    assert "| COMI | EGX30 | 120.50 ج.م |" in out["reply"]
    assert "| 7203 | TASI | 1,050.00 ر.س |" in out["reply"]
    assert "| الراجحي | تاسي | 88.50 ر.س |" in out["reply"]
    assert "في تاسي عند 88.50 ر.س" in out["reply"]
    assert "بسعر 45.20 ج.م" in out["reply"]
    assert "وسعره 15.40 ج.م" in out["reply"]
    assert "index_currency_unit_fixed" in out["warnings"]
    assert "equal_weight_index_disclosed:TASI" in out["warnings"]
    assert out["block_cache"] is True

    # QA Issue 2: 'الأساسي' / 'الأساسية' MUST NOT bypass Check D2 equal-weight disclosure!
    sneaky_reply = (
        "### ملخص السوق السعودي (تاسي TASI)\n"
        "- إغلاق مؤشر TASI اليوم: **3,728.98 نقطة** (+0.21%).\n"
        "- الاتجاه الأساسي للسوق يميل للتجميع الانتقائي في القطاعات الأساسية."
    )
    out_sneaky = verify_and_guard_reply(sneaky_reply, [res], market="TASI")
    assert "equal_weight_index_disclosed:TASI" in out_sneaky["warnings"]
    assert out_sneaky["block_cache"] is True

    # Already-disclosed equal-weight composite reply does NOT trigger redundant disclosure banner
    good_reply = (
        "| المؤشر | الإغلاق | التغير |\n"
        "|---|---|---|\n"
        "| مؤشر تداول المركب متساوي الأوزان (سنة الأساس = 1000) | 3,728.98 نقطة | +0.21% |"
    )
    out_good = verify_and_guard_reply(good_reply, [res], market="TASI")
    assert not any(w.startswith("equal_weight_index_disclosed") for w in out_good["warnings"])
    assert "index_currency_unit_fixed" not in out_good["warnings"]


def test_dividend_per_share_leak_and_inverted_ema_direction_guard():
    """[02] ADIB leaked `dividend_per_share = 0` and [18] EASB inverted EMA vs price direction."""
    adib_reply = "لا توزيعات نقدية حالياً (dividend_per_share = 0)، وقيمة dividend_per_share = 1.25 ج.م للسهم."
    out_adib = verify_and_guard_reply(adib_reply, [], market="EGX")
    assert "dividend_per_share" not in out_adib["reply"]
    assert "قيمة التوزيع النقدي للسهم = 1.25 ج.م للسهم." in out_adib["reply"]

    # QA Issue 6: non-zero dividend_yield_pct & payout_ratio_pct preserve numeric values
    inline_div = "العائد (`dividend_yield_pct: 5.4`) والنسبة (`payout_ratio_pct = 42.5`)."
    out_inline = verify_and_guard_reply(inline_div, [], market="EGX")
    assert "5.4" in out_inline["reply"]
    assert "42.5" in out_inline["reply"]
    assert "dividend_yield_pct" not in out_inline["reply"]
    assert "payout_ratio_pct" not in out_inline["reply"]

    easb_payload = [{
        "status": "success",
        "stocks": [{
            "symbol": "EASB",
            "close": 5.47,
            "ema_50": 6.494,
            "ema_200": 5.997,
            "vwap_20": 6.433,
            "currency": "ج.م",
        }],
    }]
    bad_easb = "كسر EMA50 (6.494) وEMA200 (5.997) وVWAP (6.433) كلها تحت السعر مما يؤكد المسار الهابط."
    out_easb = verify_and_guard_reply(bad_easb, easb_payload, market="EGX")
    assert "فوق السعر (أي السعر أسفلها)" in out_easb["reply"]
    assert "ema_direction_prose_fixed:EASB" in out_easb["warnings"]

    # Valid phrasing + QA Issue 5 ('السعر العادل' / 'السعر المستهدف') must NOT be mutated
    safe_easb = (
        "السعر (5.47) يتداول تحت EMA50 (6.494) وEMA200 (5.997)؛ والدعم الأول (5.34) تحت السعر.\n"
        "السهم يقع تحت EMA50 (6.49) وEMA200 (5.99) تحت السعر العادل، وEMA50 (6.49) تحت السعر المستهدف 7.00."
    )
    out_safe = verify_and_guard_reply(safe_easb, easb_payload, market="EGX")
    assert out_safe["reply"] == safe_easb
    assert not any(w.startswith("ema_direction_prose_fixed") for w in out_safe["warnings"])


def test_known_symbol_hints_masks_egx_before_saudi_emaar_misr():
    """[21] Unified longest-first scan resolves EGX 'اعمار مصر' AND all multi-word Saudi names accurately."""
    from api.agentic_chat.pipeline import _resolve_query_market

    h_egx = known_symbol_hints("حلل سهم اعمار مصر")
    assert [h["symbols"][0] for h in h_egx] == ["EMFD"]
    assert h_egx[0]["market"] == "EGX"
    eff_mkt, is_cm = _resolve_query_market("حلل سهم اعمار مصر", active_market="EGX", hints=h_egx)
    assert eff_mkt == "EGX"
    assert is_cm is False

    # Explicit Saudi Emaar + QA Issue 3 multi-word Saudi companies must NEVER be hijacked by short EGX aliases
    saudi_cases = [
        ("حلل سهم إعمار السعودية", "4220"),
        ("حلل سهم اعمار المدينة الاقتصادية", "4220"),
        ("حلل سهم المطاحن الأولى", "2283"),
        ("حلل سهم المطاحن الحديثة", "2284"),
        ("حلل سهم المطاحن العربية", "2285"),
        ("حلل سهم بنيان ريت", "4347"),
        ("حلل سهم تعليم ريت", "4333"),
        ("حلل سهم جدوى ريت الحرمين", "4332"),
        ("حلل سهم مجموعة سيرا القابضة", "1810"),
        ("حلل سهم القصيم القابضة للاستثمار", "6020"),
        ("حلل سهم BUPA ARABIA", "8210"),
    ]
    for prompt_sa, expected_code in saudi_cases:
        h_sa = known_symbol_hints(prompt_sa)
        assert [h["symbols"][0] for h in h_sa] == [expected_code], f"Failed on {prompt_sa}: {h_sa}"
        assert h_sa[0]["market"] == "TASI", f"Wrong market on {prompt_sa}: {h_sa}"
        eff_sa, is_cm_sa = _resolve_query_market(prompt_sa, active_market="TADAWUL", hints=h_sa)
        assert eff_sa == "TADAWUL"
        assert is_cm_sa is False

    # Genuine cross-market comparisons keep BOTH symbols
    for cmp_q in (
        "قارن اعمار مصر واعمار السعودية",
        "قارن بين إعمار مصر وإعمار المدينة الاقتصادية",
    ):
        h_both = known_symbol_hints(cmp_q)
        syms_both = {(h["market"], h["symbols"][0]) for h in h_both}
        assert ("EGX", "EMFD") in syms_both, f"Missing EMFD in {cmp_q}: {h_both}"
        assert ("TASI", "4220") in syms_both, f"Missing 4220 in {cmp_q}: {h_both}"
        _, is_cm_both = _resolve_query_market(cmp_q, active_market="EGX", hints=h_both)
        assert is_cm_both is True


def test_sharia_technical_and_accumulation_scans_push_in_filter_before_limit(monkeypatch):
    """[09]/[10] sharia_only=True must push .in_('symbol', SHARIA_SET) to Supabase BEFORE .limit(30) including intraday fallback."""
    from api.agentic_chat.tools_execution import (
        _sync_get_technical_scan,
        _sync_get_accumulation_stocks,
        _momentum_scan_intraday_fallback,
    )
    from api.sharia_stocks import SHARIA_SET

    in_calls: list[tuple[str, str, list[str]]] = []

    class _FakeResp:
        def __init__(self, data):
            self.data = data

    class _FakeQ:
        def __init__(self, tbl: str):
            self.tbl = tbl
            self._filtered_syms = None
            self._lt_date = False

        def select(self, *_a, **_kw):
            return self

        def eq(self, *_a, **_kw):
            return self

        def neq(self, *_a, **_kw):
            return self

        def gte(self, *_a, **_kw):
            return self

        def lte(self, *_a, **_kw):
            return self

        def lt(self, col: str, *_a, **_kw):
            if col == "date":
                self._lt_date = True
            return self

        def in_(self, col: str, vals):
            in_calls.append((self.tbl, col, list(vals)))
            self._filtered_syms = set(vals)
            return self

        def order(self, *_a, **_kw):
            return self

        def limit(self, *_a, **_kw):
            return self

        def execute(self):
            syms = sorted(SHARIA_SET)[:12]
            if self.tbl == "stock_technical_indicators":
                if self._lt_date:
                    return _FakeResp([{"date": "2026-11-25"}])
                return _FakeResp([
                    {"symbol": s, "date": "2026-11-26", "close": 10.0, "change_pct": 2.5, "volume": 100000, "r_vol": 1.8, "rsi_14": 55.0, "macd": 0.1, "macd_signal": 0.05, "macd_histogram": 0.05, "bb_upper": 11.0, "bb_lower": 9.0, "ema_50": 9.5, "ema_200": 8.5, "king_ai_score": 60.0}
                    for s in syms
                ])
            if self.tbl == "stock_scans_summary":
                return _FakeResp([
                    {"symbol": s, "scan_date": "2026-11-26", "acc_score": 70.0, "dist_score": 10.0, "wyckoff_phase": "accumulation", "vol_ratio": 1.5, "signal": "buy", "consecutive_acc_days": 3}
                    for s in syms
                ])
            return _FakeResp([])

    class _FakeSB:
        def from_(self, name: str):
            return _FakeQ(name)

    monkeypatch.setattr("api.agentic_chat.tools_execution._get_sb", lambda: _FakeSB())
    monkeypatch.setattr("api.agentic_chat.tools_execution._get_latest_table_date", lambda *_a, **_kw: "2026-11-26")

    res_tech = _sync_get_technical_scan(preset="momentum_and_volume", sharia_only=True, market="EGX")
    assert res_tech["status"] == "success"
    assert len(res_tech["stocks"]) == 10
    assert any(tbl == "stock_technical_indicators" and col == "symbol" and "ORAS" in vals for tbl, col, vals in in_calls)

    # QA Issue 4: intraday fallback also pushes allowed_symbols into Supabase query
    in_calls.clear()
    fb_rows, _ = _momentum_scan_intraday_fallback(
        _FakeSB(),
        exchange="EGX",
        select_cols="symbol,date,close,change_pct,r_vol",
        latest_date="2026-11-26",
        primary_rows=[],
        min_primary=5,
        allowed_symbols=sorted(SHARIA_SET),
    )
    assert len(fb_rows) >= 10
    assert any(tbl == "stock_technical_indicators" and col == "symbol" and "ORAS" in vals for tbl, col, vals in in_calls)

    in_calls.clear()
    res_acc = _sync_get_accumulation_stocks(sharia_only=True, market="EGX")
    assert res_acc["status"] == "success"
    assert len(res_acc["stocks"]) == 10
    assert any(tbl == "stock_scans_summary" and col == "symbol" and "ORAS" in vals for tbl, col, vals in in_calls)


def test_night_audit_cache_alias_and_search_dedupe_fixes():
    """Verify [07] official MarketClient prompts (exchange-bound), [15] GBCO aliases, [11] 'حلل <ARABIC>', and [16] search_stocks dedupe."""
    from api.agentic_chat.analysis_cache import is_cache_write_intent_safe
    from api.agentic_chat.pipeline import _dedupe_redundant_search_calls

    egx_btn = "اشرح لي وضع السوق المصري ككل اليوم بالتفصيل: حالة المؤشر العام EGX30 واتجاه السوق، قوة واتساع السوق، السيولة الإجمالية وأهم القطاعات، وإيه الخلاصة للمستثمر حالياً؟"
    tasi_btn = "اشرح لي وضع السوق السعودي (تاسي TASI) ككل اليوم بالتفصيل: حالة المؤشر العام واتجاه السوق، قوة واتساع السوق، السيولة الإجمالية وأهم القطاعات، وإيه الخلاصة للمستثمر حالياً؟"
    assert build_analysis_cache_key(egx_btn, market="EGX") == "vip_market_summary"
    assert build_analysis_cache_key(egx_btn, market="TADAWUL") is None  # QA Issue 7: bound to EGX only!
    assert is_cache_write_intent_safe(egx_btn, "vip_market_summary", market="EGX") is True
    assert _is_unambiguous_standalone_input(egx_btn, market="EGX") is True
    assert _is_unambiguous_standalone_input(egx_btn, market="TADAWUL") is False
    assert build_analysis_cache_key(tasi_btn, market="TADAWUL") == "vip_market_summary"
    assert build_analysis_cache_key(tasi_btn, market="EGX") is None  # QA Issue 7: bound to TADAWUL only!
    assert _is_unambiguous_standalone_input(tasi_btn, market="TADAWUL") is True
    assert _is_unambiguous_standalone_input(tasi_btn, market="EGX") is False

    # [15] GBCO Arabic aliases
    for q in ("جي بي كوربريشن", "جي بي كوربوريشن", "حلل جي بي كوربريشن"):
        assert build_analysis_cache_key(q, market="EGX") == "vip_stock_GBCO"
        assert _is_unambiguous_standalone_input(q, market="EGX") is True

    # [11] 1-verb Arabic alias without 'سهم' hits Early Cache & Fast-Track while preserving 'حلل سهم ...' False guard
    assert build_analysis_cache_key("حلل المصرية للاتصالات", market="EGX") == "vip_stock_ETEL"
    assert _is_unambiguous_standalone_input("حلل المصرية للاتصالات", market="EGX") is True
    assert _is_unambiguous_standalone_input("المصرية للاتصالات تحليل", market="EGX") is True
    assert _is_unambiguous_standalone_input("حلل سهم PHDC", market="EGX") is False
    assert _is_unambiguous_standalone_input("حلل سهم بلم هيلز", market="EGX") is False

    # [16] search_stocks dedupe stops 3-call spiral on same unlisted term
    calls = [
        (0, "search_stocks", {"query": "ثمار", "market": "EGX"}),
        (1, "search_stocks", {"query": "ثمار"}),  # duplicate (EGX, 'ثمار')
        (2, "search_stocks", {"query": "ثمار", "market": "TASI"}),  # 2nd distinct market allowed
        (3, "search_stocks", {"query": "ثمار", "market": "QSE"}),  # 3rd call for same term capped!
        (4, "search_stocks", {"query": "فوري", "market": "EGX"}),  # distinct term allowed
    ]
    active, sc = _dedupe_redundant_search_calls(calls, default_market="EGX")
    assert [idx for idx, _, _ in active] == [0, 2, 4]
    assert set(sc.keys()) == {1, 3}


def test_platform_context_four_markets_and_telegram_relative_links():
    """Verify ARTORO_PLATFORM_CONTEXT lists all 4 regional markets + metals and scheduled Telegram absolutizes /path links."""
    from api.agentic_chat.prompts import ARTORO_PLATFORM_CONTEXT
    from api.scheduled_automations_worker import _absolutize_telegram_md_links

    for expected in ("EGX", "TASI", "QSE", "DFM", "ADX", "XAUUSD", "XAGUSD"):
        assert expected in ARTORO_PLATFORM_CONTEXT

    sample = "سجّل في [محفظتي](/portfolio) أو [الرئيسية](/) أو [رادار التجميع](/scanner/technical) أو [الموقع](https://egxbots.com/pricing) أو [ext](//example.com/foo)."
    converted = _absolutize_telegram_md_links(sample)
    assert "[محفظتي](https://egxbots.com/portfolio)" in converted
    assert "[الرئيسية](https://egxbots.com/)" in converted
    assert "[رادار التجميع](https://egxbots.com/scanner/technical)" in converted
    assert "[الموقع](https://egxbots.com/pricing)" in converted
    assert "[ext](//example.com/foo)" in converted




