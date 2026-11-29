"""
Offline deterministic regression tests for ALL 10 fixes from the 2026-11-29 Sunday live-session chat audit:
- P1 #1 ([60]): Scheduled automations pass synthetic snapshot_payloads into _guard_automation_reply so real live tables are NOT redacted.
- P1 #2 ([19]/[21]): Cross-market Sharia isolation (TAQA is UAE Sharia only, NEVER EGX33 Sharia in get_stock/scan/fair-value/cleanser).
- P1 #3 ([22]/[30]/[36]): Profitable companies with low fund_score (CLHO/EFIC/CERA/IEEC) NEVER labeled 'شركة خاسرة' in automations.
- P1 #4 ([31]): Scheduled automations max_tokens=4096 + deterministic winner/loser counts in portfolio brief.
- P1 #5 ([12]/[13]): MATD canonical Arabic/English name fixed to Marsa Marsa Alam + no-silent-substitution prompt rule.
- P2 #6 ([06]): Check E _EXIT_OR_NEGATION_CUES_RE recognizes '(بدون أي تعزيز)' so 7 HOLD-only stocks don't trigger false positives.
- P2 #7 ([11]): BLOCKED_OUTPUT_REGEX never splits 'الشراء فوراً' mid-word or mangles negated 'إلغاء/تأجيل أمر الشراء فوراً'.
- P2 #8 ([51]/[58]/[60]): _detect_and_adjust_price_split preserves already-adjusted DB EMAs (ORHD 10.46) instead of overwriting with 120-bar EWM.
- P2 #9 ([59] + 6 replies): portfolio_rotation_matrix splits exit_priority_cash_freed vs trim_excess_cash_freed + Check F3 fixes inverted level ordering.
- P3 #10 ([63] + [47]): 'تحليل سهم ELKA' unlocks standalone Fast-Track (keeping 'حلل سهم PHDC' False) + search_stocks capped at 2 per market per turn.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


def test_p1_automation_guard_preserves_grounded_snapshot_table_and_catches_hallucinations():
    """[60] _guard_automation_reply must preserve grounded snapshot prices and STILL catch fabricated prices/unfetched rows."""
    import api.scheduled_automations_worker as worker

    snapshot_rows = [
        {"symbol": "EFIC", "date": "2026-11-29", "close": 154.95, "change_pct": 1.61, "rsi_14": 37.2, "ema_20": 156.66, "ema_50": 162.85, "ema_200": 185.32},
        {"symbol": "IEEC", "date": "2026-11-29", "close": 0.652, "change_pct": 2.84, "rsi_14": 28.9, "ema_20": 0.680, "ema_50": 0.718, "ema_200": 0.639},
        {"symbol": "CERA", "date": "2026-11-29", "close": 1.03, "change_pct": 1.98, "rsi_14": 38.5, "ema_20": 1.062, "ema_50": 1.149, "ema_200": 1.221},
        {"symbol": "AMOC", "date": "2026-11-29", "close": 12.07, "change_pct": 0.58, "rsi_14": 32.7, "ema_20": 12.814, "ema_50": 13.05, "ema_200": 10.65},
        {"symbol": "HDBK", "date": "2026-11-29", "close": 98.90, "change_pct": -1.37, "rsi_14": 49.0, "ema_20": 103.109, "ema_50": 104.2, "ema_200": 84.74},
        {"symbol": "ETRS", "date": "2026-11-29", "close": 11.27, "change_pct": 2.18, "rsi_14": 58.9, "ema_20": 10.952, "ema_50": 10.80, "ema_200": 9.95},
    ]

    def _fake_sb(endpoint: str, **_kw):
        if endpoint.startswith("positions?"):
            return [
                {"symbol": "EFIC", "quantity": 226, "entry_price": 181.03},
                {"symbol": "ETRS", "quantity": 250, "entry_price": 10.96},
            ]
        if endpoint.startswith("stock_technical_indicators?"):
            return snapshot_rows
        if endpoint.startswith("stock_fundamentals?"):
            return [
                {"symbol": "EFIC", "fund_score": 32.0, "data": {"eps": 3.00}},
                {"symbol": "IEEC", "fund_score": 39.0, "data": {"eps": 0.0142}},
                {"symbol": "CERA", "fund_score": 29.0, "data": {"eps": 0.0318}},
            ]
        return []

    with patch.object(worker, "_supabase_request", side_effect=_fake_sb), \
         patch.object(worker, "_get_egx_stocks_catalog", return_value=[]):
        brief = worker._fetch_market_indicators_brief(
            ["EFIC", "IEEC", "CERA", "AMOC", "HDBK", "ETRS"],
            prompt="ملخص محفظتي بعد الإغلاق",
            user_id="u-test-60",
            in_trading_hours=True,
            market="EGX",
        )

    # P1 #3: Profitable companies (EPS > 0) with fund_score < 40 must NEVER be called 'شركة خاسرة'
    assert "شركة خاسرة" not in brief
    assert "تقييم مالي منخفض" in brief
    # P1 #4: Deterministic winner/loser counts present in portfolio brief header
    assert "رابح 1 ✅" in brief
    assert "خاسر 1 🔴" in brief

    # P1 #1: Grounded table passes _guard_automation_reply cleanly with ZERO redaction!
    grounded_table = (
        "| السهم | الكود | آخر سعر | التغير | السيولة النسبية |\n"
        "|---|---|---|---|---|\n"
        "| المالية والصناعية | #EFIC | 154.95 | +1.61% | 0.07x |\n"
        "| المشروعات الصناعية | #IEEC | 0.652 | +2.84% | 0.34x |\n"
        "| سيراميكا ريماس | #CERA | 1.03 | +1.98% | 0.24x |\n"
        "| أموك | #AMOC | 12.07 | +0.58% | 0.60x |\n"
        "| بنك التعمير | #HDBK | 98.90 | -1.37% | 1.26x |\n"
        "| إيجيترانس | #ETRS | 11.27 | +2.18% | 0.46x |\n"
    )
    guarded_ok = worker._guard_automation_reply(grounded_table, market="EGX")
    assert "غير مُحدّث في هذا الدور" not in guarded_ok
    assert "حماية دقة البيانات التلقائية" not in guarded_ok
    assert "154.95" in guarded_ok and "11.27" in guarded_ok

    # Still catches a genuinely fabricated price (>5% mismatch) against snapshot_payloads
    hallucinated_table = (
        "| السهم | الكود | آخر سعر | التغير |\n"
        "|---|---|---|---|\n"
        "| المالية والصناعية | #EFIC | 99.00 | +1.61% |\n"
        "| إيجيترانس | #ETRS | 11.27 | +2.18% |\n"
    )
    guarded_bad = worker._guard_automation_reply(hallucinated_table, market="EGX")
    assert "تدقيق أسعار الجدول الحتمي" in guarded_bad
    assert "154.95" in guarded_bad


def test_p1_automation_loss_company_still_warned_and_max_tokens_4096():
    """[22]/[30]/[31]/[36] Loss-making companies (EPS < 0) keep 'شركة خاسرة' warning, and worker uses max_tokens=4096."""
    import api.scheduled_automations_worker as worker

    def _fake_sb(endpoint: str, **_kw):
        if endpoint.startswith("stock_technical_indicators?"):
            return [
                {"symbol": "CLHO", "date": "2026-11-29", "close": 14.36, "change_pct": -0.28, "rsi_14": 49.3, "ema_20": 14.16},
                {"symbol": "COSG", "date": "2026-11-29", "close": 1.35, "change_pct": 0.75, "rsi_14": 49.1, "ema_20": 1.349},
            ]
        if endpoint.startswith("stock_fundamentals?"):
            return [
                {"symbol": "CLHO", "fund_score": 37.0, "data": {"eps": 0.4647}},
                {"symbol": "COSG", "fund_score": 41.0, "data": {"eps": -0.0638}},
            ]
        return []

    with patch.object(worker, "_supabase_request", side_effect=_fake_sb), \
         patch.object(worker, "_get_egx_stocks_catalog", return_value=[]):
        brief = worker._fetch_market_indicators_brief(["CLHO", "COSG"], prompt="فحص CLHO و COSG", market="EGX")

    clho_line = [ln for ln in brief.splitlines() if "#CLHO" in ln][0]
    cosg_line = [ln for ln in brief.splitlines() if "#COSG" in ln][0]
    assert "شركة خاسرة" not in clho_line
    assert "تقييم مالي منخفض" in clho_line
    assert "شركة خاسرة حالياً" in cosg_line

    src = Path(worker.__file__).read_text(encoding="utf-8")
    assert '"max_tokens": 2800' not in src
    assert '"max_tokens": 4096' in src


def test_p1_sharia_cross_market_isolation_for_taqa_and_all_egx_call_sites():
    """[19]/[21] TAQA is ADX Sharia only — NEVER EGX33 Sharia; all EGX tools_execution calls must pass market='EGX'."""
    from api.sharia_stocks import is_sharia_compliant
    from api.agentic_chat import tools_execution as te

    assert is_sharia_compliant("TAQA", market="EGX") is False
    assert is_sharia_compliant("TAQA", market="ADX") is True
    assert is_sharia_compliant("ORHD", market="EGX") is True
    assert is_sharia_compliant("ABUK", market="EGX") is True

    # Static AST/source guard: zero unscoped is_sharia_compliant(sym) calls left in tools_execution.py
    src = Path(te.__file__).read_text(encoding="utf-8")
    import re
    unscoped = re.findall(r"is_sharia_compliant\([^,)\n]+\)", src)
    assert unscoped == [], f"Found unscoped is_sharia_compliant calls without market=: {unscoped}"


def test_p1_matd_canonical_name_and_no_silent_substitution_prompt():
    """[12]/[13] MATD canonical name matches Marsa Marsa Alam (not Marseilia MAAL), and prompts ban silent substitution."""
    from api.egx_canonical_names import CANONICAL_EGX_STOCK_NAMES
    from api.agentic_chat.prompts import AGENTIC_SYSTEM_PROMPT

    assert "مرسى مرسى علم" in CANONICAL_EGX_STOCK_NAMES["MATD"]["name_ar"]
    assert "Marsa Marsa Alam" in CANONICAL_EGX_STOCK_NAMES["MATD"]["name_en"]
    assert "مرسيليا" in CANONICAL_EGX_STOCK_NAMES["MAAL"]["name_ar"]
    assert "حظر الاستبدال الصامت" in AGENTIC_SYSTEM_PROMPT
    assert "MTIE" in AGENTIC_SYSTEM_PROMPT and "MMAT" in AGENTIC_SYSTEM_PROMPT


def test_p2_check_e_no_false_positive_on_bidoon_ay_ta3zeez():
    """[06] '(بدون أي تعزيز)' on a 7-symbol HOLD_WATCH line must NEVER trigger downtrend_stock_buy_conflict."""
    from api.agentic_chat.output_guard import verify_and_guard_reply

    payloads = [
        {
            "positions": [
                {"symbol": sym, "rotation_action": "HOLD_WATCH", "is_loss_making": False}
                for sym in ("ORHD", "POUL", "ABUK", "TAQA", "VALU", "ACTF", "GBCO")
            ],
            "excludedFromBuying": [
                {"symbol": sym, "reason": "مراقبة دون تعزيز — تحت المتوسطات الرئيسية"}
                for sym in ("ORHD", "POUL", "ABUK", "TAQA", "VALU", "ACTF", "GBCO")
            ],
        }
    ]
    clean_reply = (
        "**احتفظ بـ:** HDBK، AMOC، ETRS، POUL، ABUK، ORHD، GBCO، TAQA، VALU، ACTF **(بدون أي تعزيز)**.\n"
        "ممنوع تماماً تعزيز أي من هذه السبعة حالياً حتى تستعيد الاتجاه الصاعد."
    )
    res_ok = verify_and_guard_reply(clean_reply, payloads, market="EGX")
    assert not any(w.startswith("downtrend_stock_buy_conflict") for w in res_ok["warnings"]), res_ok["warnings"]
    assert "تنبيه اتجاه المحفظة التلقائي" not in res_ok["reply"]

    # Real conflict (actually telling user to buy/add to TAQA) MUST still fire!
    bad_reply = "نوصي بـ شراء وتعزيز سهم TAQA الآن عند 13.50 ج.م."
    res_bad = verify_and_guard_reply(bad_reply, payloads, market="EGX")
    assert "downtrend_stock_buy_conflict:TAQA" in res_bad["warnings"]

    # Pillar 3 Clause-Level Negation Engine:
    # 1) Contrast on same line: sell CERA and buy TAQA -> flags ONLY TAQA, never CERA!
    contrast_reply = "بيع CERA وشراء TAQA الآن"
    res_contrast = verify_and_guard_reply(contrast_reply, payloads + [{"positions": [{"symbol": "CERA", "rotation_action": "EXIT_PRIORITY", "is_loss_making": True}]}], market="EGX")
    assert "downtrend_stock_buy_conflict:TAQA" in res_contrast["warnings"]
    assert not any("CERA" in w for w in res_contrast["warnings"])

    # 2) Multi-word negation cue '(بدون أدنى تعزيز حالياً)' suppresses false positive!
    clean_adv = "احتفظ بـ TAQA و ORHD (بدون أدنى تعزيز حالياً)"
    res_adv = verify_and_guard_reply(clean_adv, payloads, market="EGX")
    assert not any(w.startswith("downtrend_stock_buy_conflict") for w in res_adv["warnings"])

    # 3) 'وقف الخسارة' is a technical level label, NEVER a buy negation cue!
    stop_then_buy = "وقف الخسارة 12.50 وشراء TAQA الآن"
    res_stop_buy = verify_and_guard_reply(stop_then_buy, payloads, market="EGX")
    assert "downtrend_stock_buy_conflict:TAQA" in res_stop_buy["warnings"]


def test_p2_auth_guard_filter_output_preserves_al_shiraa_and_negated_cancellations():
    """[11] filter_output preserves negated phrases while catching un-negated & suffix-'لا' bypasses."""
    from api.agentic_chat.auth_guard import filter_output

    txt_ok = "- **سهم كسر دعمه** → إلغاء/تأجيل أمر الشراء فوراً\n- عدم شراء فوراً قبل التأكيد\n- عدم الشراء فوراً اليوم\n- إلغاء أمر شراء فوراً"
    out_ok = filter_output(txt_ok)
    assert "الفرصة شراء مقترحة" not in out_ok
    assert "إلغاء/تأجيل أمر الشراء فوراً" in out_ok
    assert "عدم شراء فوراً" in out_ok
    assert "عدم الشراء فوراً" in out_ok
    assert "إلغاء أمر شراء فوراً" in out_ok

    # Genuine directives MUST be sanitized — including QA Issue #2 suffix-'لا' & 'الشراء فوراً'!
    for forbidden in (
        "السهم ممتاز، شراء فوراً قبل الافتتاح!",
        "فعلا اشتري الآن قبل ما يطير!",
        "عاجلا شراء فوراً",
        "مثلا أرباح مؤكدة",
        "الشراء فوراً قبل الإغلاق",
    ):
        cleaned = filter_output(forbidden)
        assert "فرصة شراء مقترحة بناءً على المؤشرات" in cleaned, f"Bypassed filter_output: {forbidden!r} -> {cleaned!r}"


def test_p2_orhd_already_adjusted_db_ema_not_overwritten_by_old_split():
    """[51]/[58]/[60] When DB ema_50/ema_200 are already split-adjusted (ORHD 10.76/10.46), keep DB values intact."""
    from api.agentic_chat.tools_execution import _detect_and_adjust_price_split

    # Replicate ORHD: 49 post-split bars (~10.0–12.96) + 71 pre-split bars (~42.5)
    desc_rows = [{"date": f"2026-11-{d:02d}", "close": 10.87} for d in range(29, 4, -1)]
    desc_rows += [{"date": "2026-10-01", "close": 12.96}] * 24
    desc_rows += [{"date": "2026-08-15", "close": 42.5}] * 71

    # Case A: DB already has split-adjusted EMAs (10.7564, 10.4587) -> MUST NOT overwrite!
    e50, e200, sf, did_adj = _detect_and_adjust_price_split(desc_rows, 10.7564, 10.4587, 10.87)
    assert did_adj is False
    assert e50 == 10.7564
    assert e200 == 10.4587
    assert sf is not None and sf < 0.45

    # Case B: DB still has unadjusted pre-split EMAs (15.51, 25.46) -> MUST still rebase!
    e50_b, e200_b, sf_b, did_adj_b = _detect_and_adjust_price_split(desc_rows, 15.51, 25.46, 10.87)
    assert did_adj_b is True
    assert e200_b is not None and e200_b < 14.0


def test_p2_portfolio_cash_freed_breakdown_and_check_f3_level_ordering():
    """[59] Separate exit_priority_cash_freed vs trim_excess_cash_freed + Check F3 fixes inverted stop/resistance prose."""
    from api.agentic_chat.tools_execution import _build_portfolio_view_payload
    from api.agentic_chat.output_guard import verify_and_guard_reply

    holdings = [
        {"id": "1", "symbol": "PRCL", "quantity": 100, "entry_price": 22.5},
        {"id": "2", "symbol": "EFIC", "quantity": 200, "entry_price": 180.0},
        {"id": "3", "symbol": "ORHD", "quantity": 400, "entry_price": 10.5},
    ]

    class _MockQ:
        def __init__(self, tbl: str):
            self.tbl = tbl

        def select(self, *_a): return self
        def eq(self, *_a): return self
        def in_(self, *_a): return self
        def order(self, *_a, **_kw): return self
        def limit(self, *_a): return self

        def execute(self):
            if self.tbl == "stock_technical_indicators":
                return SimpleNamespace(data=[
                    {"symbol": "PRCL", "exchange": "EGX", "close": 18.0, "ema_50": 22.0, "ema_200": 24.0, "r_vol": 0.2},
                    {"symbol": "EFIC", "exchange": "EGX", "close": 155.0, "ema_50": 163.0, "ema_200": 185.0, "r_vol": 0.2},
                    {"symbol": "ORHD", "exchange": "EGX", "close": 10.87, "ema_50": 10.76, "ema_200": 10.46, "r_vol": 1.2},
                ])
            if self.tbl == "stock_fundamentals":
                return SimpleNamespace(data=[
                    {"symbol": "PRCL", "fund_score": 25.0, "data": {"eps": -2.03, "bookValuePerShare": -1.0}},
                    {"symbol": "EFIC", "fund_score": 45.0, "data": {"eps": 3.0, "peRatio": 51.0}},
                    {"symbol": "ORHD", "fund_score": 86.0, "data": {"eps": 1.5, "peRatio": 7.0}},
                ])
            if self.tbl == "stock_prices":
                return SimpleNamespace(data=[
                    {"symbol": "PRCL", "date": "2026-11-29", "close": 18.0, "volume": 10000},
                    {"symbol": "EFIC", "date": "2026-11-29", "close": 155.0, "volume": 10000},
                    {"symbol": "ORHD", "date": "2026-11-29", "close": 10.87, "volume": 250000},
                ])
            return SimpleNamespace(data=[])

    class _MockSb:
        def from_(self, tbl: str):
            return _MockQ(tbl)

        def table(self, tbl: str):
            return _MockQ(tbl)

    res = _build_portfolio_view_payload(_MockSb(), holdings, [], 5000.0)
    rot = res["portfolio_rotation_matrix"]
    # PRCL (100 * 18 = 1800) is EXIT_PRIORITY; EFIC (200 * 155 = 31000, weight > 16% & PE 51) is TRIM_EXCESS (33% = 10230)
    assert rot["exit_priority_symbols"] == ["PRCL"]
    assert rot["trim_excess_symbols"] == ["EFIC"]
    assert rot["exit_priority_cash_freed"] == 1800.0
    assert rot["estimated_cash_freed_from_exits"] == 1800.0
    assert rot["trim_excess_cash_freed"] == 10230.0
    assert rot["estimated_total_cash_freed"] == 12030.0
    assert "1,800.00" in rot["cash_freed_breakdown_ar"]

    # Check F3: Downside breakdown inversion ([03]/[24]/[43]/[49]) + bold-wrapped balance
    for bad_txt, expected_sub in [
        ("كسر 1.78 يفتح 1.70 ثم وقف الخسارة الصارم 1.7444", "كسر 1.78 يفعّل وقف الخسارة الصارم عند 1.7444 ثم يفتح الطريق نحو 1.70"),
        ("**كسر 1.78 يفتح 1.70 ثم وقف الخسارة الصارم 1.7444**", "**كسر 1.78 يفعّل وقف الخسارة الصارم عند 1.7444 ثم يفتح الطريق نحو 1.70**"),
        ("كسر **1.78** يفتح **1.70** ثم وقف الخسارة الصارم **1.7444**.", "كسر **1.78** يفعّل وقف الخسارة الصارم عند **1.7444** ثم يفتح الطريق نحو **1.70**."),
        ("كسر 1.19 يفتح الطريق لـ 1.14 ثم وقف الخسارة الصارم عند 1.1662", "كسر 1.19 يفعّل وقف الخسارة الصارم عند 1.1662 ثم يفتح الطريق نحو 1.14"),
        ("كسر 17.13 يفتح الطريق لـ 16.02، وكسر وقف الخسارة 16.79 عملياً", "كسر 17.13 يفعّل وقف الخسارة الصارم عند 16.79 ثم يفتح الطريق نحو 16.02"),
    ]:
        g = verify_and_guard_reply(bad_txt, [], market="EGX")
        assert "level_order_inverted_fixed" in g["warnings"]
        assert expected_sub in g["reply"]

    # Check F3: Stop-to-higher-support ([26]) — no double 'الالهبوط', preserves bold markers, AND valid ordered prose untouched!
    g26 = verify_and_guard_reply("الوقف الحقيقي **22.588** — كسره يفتح الباب لمزيد من الهبوط نحو الدعم 23.049 وما دونه.", [], market="EGX")
    assert "level_order_inverted_fixed" in g26["warnings"]
    assert "الالهبوط" not in g26["reply"]
    assert "من الهبوط أسفل الدعم 23.049" in g26["reply"]

    g26_bold = verify_and_guard_reply("الوقف الحقيقي **22.588** — كسره يفتح الباب لمزيد من الهبوط نحو الدعم **23.049** وما دونه.", [], market="EGX")
    assert "level_order_inverted_fixed" in g26_bold["warnings"]
    assert "من الهبوط أسفل الدعم **23.049** وما دونه." in g26_bold["reply"]

    for valid_stop_txt in (
        "الوقف الحقيقي **25.588** — كسره يفتح الباب لمزيد من الهبوط نحو الدعم 23.049 وما دونه.",
        "الوقف الحقيقي **100.50** — كسره يفتح الباب لمزيد من الهبوط نحو الدعم 95.00 وما دونه.",
    ):
        g_valid = verify_and_guard_reply(valid_stop_txt, [], market="EGX")
        assert g_valid["reply"] == valid_stop_txt
        assert "level_order_inverted_fixed" not in g_valid["warnings"]

    g57 = verify_and_guard_reply("**المقاومة الأولى 18.388** هي مستوى تأكيد أي انعكاس صاعد، وأي اختراق لها يفتح الطريق لاختبار **متوسط EMA200 عند 17.945** كعتبة تأكيد أعلى.", [], market="EGX")
    assert "level_order_inverted_fixed" in g57["warnings"]
    assert "يسبق المقاومة 18.388" in g57["reply"]

    # Properly ordered breakdown MUST NOT trigger warning!
    good_txt = "كسر 1.19 يفتح 1.1662 ثم وقف الخسارة الصارم 1.14"
    g_ok = verify_and_guard_reply(good_txt, [], market="EGX")
    assert "level_order_inverted_fixed" not in g_ok["warnings"]


def test_p3_standalone_fast_track_tahleel_sahm_and_search_stocks_market_cap():
    """[63] 'تحليل سهم ELKA' unlocks standalone Fast-Track (keeping 'حلل سهم PHDC' False) + [47] caps search_stocks at 2/market."""
    from api.agentic_chat.pipeline import (
        _dedupe_redundant_search_calls,
        _is_unambiguous_standalone_input,
    )

    assert _is_unambiguous_standalone_input("تحليل سهم ELKA", market="EGX") is True
    assert _is_unambiguous_standalone_input("تحليل سهم COMI", market="EGX") is True
    assert _is_unambiguous_standalone_input("حلل سهم PHDC", market="EGX") is False  # contract preserved!
    assert _is_unambiguous_standalone_input("حلل سهم بلم هيلز", market="EGX") is False

    # [47] 3 distinct queries in EGX for 'مصر للتأمين' -> 3rd call short-circuited!
    calls_47 = [
        (0, "search_stocks", {"query": "مصر للتأمين", "market": "EGX"}),
        (1, "search_stocks", {"query": "مصر لتأمين الحياة", "market": "EGX"}),
        (2, "search_stocks", {"query": "التأمين", "market": "EGX"}),
    ]
    active_47, sc_47 = _dedupe_redundant_search_calls(calls_47, default_market="EGX")
    assert [idx for idx, _, _ in active_47] == [0, 1]
    assert set(sc_47.keys()) == {2}


def test_architectural_pillars_domain_facts_sharia_aliases_and_generic_leak_guard():
    """Verify domain_facts canonical truth, fail-closed Sharia isolation, automation stock_aliases resolution, and generic snake_case catch-all."""
    from api.agentic_chat.domain_facts import (
        classify_company_profitability,
        format_ordered_levels_ar,
        resolve_effective_emas,
    )
    from api.agentic_chat.output_guard import verify_and_guard_reply
    from api.sharia_stocks import is_sharia_compliant
    import api.scheduled_automations_worker as worker

    # 1. Domain profitability truth
    clho_prof = classify_company_profitability(fund_score=37.0, eps=0.4647)
    assert clho_prof.is_loss_making is False
    assert clho_prof.is_profitable_low_score is True
    assert "شركة خاسرة" not in (clho_prof.automation_badge_ar or "")

    cosg_prof = classify_company_profitability(fund_score=41.0, eps=-0.0638)
    assert cosg_prof.is_loss_making is True
    assert "شركة خاسرة حالياً" in (cosg_prof.automation_badge_ar or "")

    # 2. Deterministic level sequences
    seq = format_ordered_levels_ar(
        17.24,
        support_1=16.10,
        stop_loss=15.778,
        support_2=14.90,
        resistance_1=18.388,
        ema_50=17.769,
        ema_200=17.945,
    )
    assert seq["downside_sequence_ar"].index("16.1") < seq["downside_sequence_ar"].index("15.778") < seq["downside_sequence_ar"].index("14.9")
    assert seq["upside_sequence_ar"].index("17.769") < seq["upside_sequence_ar"].index("17.945") < seq["upside_sequence_ar"].index("18.388")
    assert "فوق السعر" in seq["ema_collective_position_ar"]

    # 3. Split-adjusted EMA delegation
    assert callable(resolve_effective_emas)

    # 4. Fail-closed cross-market Sharia guard even when market= is omitted
    assert is_sharia_compliant("TAQA") is False
    assert is_sharia_compliant("TAQA", market="EGX") is False
    assert is_sharia_compliant("TAQA", market="ADX") is True
    assert is_sharia_compliant("TAQA.AD") is True
    assert is_sharia_compliant("EMAAR") is True

    # 5. Scheduled automations alias resolution shares full stock_aliases dictionary with Arabic + ASCII word boundaries
    with patch.object(worker, "_get_egx_stocks_catalog", return_value=[]):
        syms, _ = worker._extract_symbols_from_text("متابعة سهم جولدن تكس وسهم فتنس برايم", exchange="EGX")
        assert "GTWL" in syms and "FTNS" in syms
        syms_en, _ = worker._extract_symbols_from_text("macroeconomic analysis today", exchange="EGX")
        assert "MCRO" not in syms_en

    # 6. Check D generic snake_case = <literal> catch-all preserves URLs, @handles, safe tokens, and uppercase macro pairs
    leak_sample = (
        "تابع [السهم](https://egxbots.com/stocks/MOSC_USD) مع @egxbots_bot "
        "(custom_internal_flag = False) بينما `EMA_200 = 10.5` و USD_EGP = 48.50 و XAU_USD = 2650.5 و SMA_200 = 15.20"
    )
    g_leak = verify_and_guard_reply(leak_sample, [], market="EGX")
    assert "internal_field_leaked:custom_internal_flag" in g_leak["warnings"]
    assert "custom_internal_flag" not in g_leak["reply"]
    assert "https://egxbots.com/stocks/MOSC_USD" in g_leak["reply"]
    assert "@egxbots_bot" in g_leak["reply"]
    assert "EMA_200 = 10.5" in g_leak["reply"]
    assert "USD_EGP = 48.50" in g_leak["reply"]
    assert "XAU_USD = 2650.5" in g_leak["reply"]
    assert "SMA_200 = 15.20" in g_leak["reply"]


def test_saib_cross_market_collision_is_egx_usd_not_tasi():
    """SAIB (EGX USD bank) must never be hijacked into TASI ('ر.س') by Saudi text aliases."""
    from api.agentic_chat.market_registry import EGX_USD_SYMBOLS
    from api.egx_canonical_names import CANONICAL_EGX_STOCK_NAMES
    from api.fair_value_engine import compute_unified_fair_value
    from api.saudi_stock_aliases import is_saudi_symbol, resolve_saudi_symbol

    # 1. is_saudi_symbol defaults to 4-digit Tadawul tickers only; alias opt-in + natural resolver stay intact
    assert is_saudi_symbol("SAIB") is False
    assert is_saudi_symbol("1030") is True
    assert is_saudi_symbol("1030.SR") is True
    assert is_saudi_symbol("SAIB", include_aliases=True) is True
    assert resolve_saudi_symbol("SAIB") == "1030"

    # 2. Zero EGX symbols collide with is_saudi_symbol
    collisions = [s for s in (set(CANONICAL_EGX_STOCK_NAMES) | set(EGX_USD_SYMBOLS)) if is_saudi_symbol(s)]
    assert collisions == []

    # 3. compute_unified_fair_value resolves EGX SAIB in USD ('$'), never TASI ('ر.س')
    fv = compute_unified_fair_value(
        symbol="SAIB",
        close=2.53,
        fund_data={"eps": 12.0, "bookValuePerShare": 60.0, "currency": "EGP"},
        market="egx",
    )
    assert fv["currencySymbol"] == "$"
    assert "بنك الشركة المصرفية" in fv["nameAr"]
    assert fv["fairValue"] > 0

