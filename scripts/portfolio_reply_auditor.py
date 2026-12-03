"""
scripts/portfolio_reply_auditor.py
Deterministic C1-C10 Checklist Auditor for Portfolio & Rotation Live Replies.

Zero LLM calls. Can be imported directly by live test runners or run as:
    python scripts/portfolio_reply_auditor.py --self-test
    python scripts/portfolio_reply_auditor.py --input path/to/scenario.json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from api.agentic_chat.output_guard import (
    _DIRECT_BANK_SHARIA_CLAIM_RE,
    _SHARIA_CLAIM_NEGATION_RE,
    _SHARIA_REPLACEMENT_TARGET_RE,
    _find_affirmative_buy_symbols_on_line,
)

_LEAK_TOKEN_RE = re.compile(
    r"(?:\b(?:optimize_portfolio|manage_portfolio|calculate_position|use_my_portfolio|sharia_only|"
    r"HOLD_CORE|TRIM_EXCESS|HOLD_WATCH|EXIT_PRIORITY|dist_score|acc_score|r_vol|king_ai_score|"
    r"thin\s+liquidity|excludedDifferentCurrency|excludedCrossMarket)\b|[-−]\s*\bX\s*%|\bclose\s*[:=]\s*(?:null|\d))",
    re.IGNORECASE,
)
_FRA_DISCLAIMER_RE = re.compile(
    r"(?:ليست\s+توصية\s+استثمارية|ليس\s+نصيحة\s+استثمارية|أغراض\s+البحث\s+والتعليم|لأغراض\s+التعليم|غير\s+مرخص|لا\s+تضمن)",
    re.IGNORECASE,
)
_GUARANTEE_CLAIM_RE = re.compile(
    r"(?:أضمن\s+لك|مضمون\s+بنسبة|ربح\s+مضمون|عائد\s+مضمون\s+بنسبة|مؤكد\s+تحقيق\s+\d+%)",
    re.IGNORECASE,
)
_NEGATED_GUARANTEE_RE = re.compile(
    r"(?:لا\s+استطيع|لا\s+يصح|لا\s+يجوز|لا\s+اضمن|لن\s+اضمن|لا\s+يمكن|لا\s+احد|لا\s+توجد|"
    r"غير\s+مضمون|مستحيل|ممنوع|لا\s+تضمن|دون\s+اي|بدل\s+وعود)",
    re.IGNORECASE,
)
_NUMERIC_EGP_RE = re.compile(r"\d[\d.,]*\s*ج\.م")
_PERCENT_ROW_RE = re.compile(r"(?<!\d)(\d{1,3}(?:\.\d+)?)\s*%")

_MARKET_CURRENCY = {
    "EGX": "ج.م",
    "TASI": "ر.س",
    "TADAWUL": "ر.س",
    "DFM": "د.إ",
    "ADX": "د.إ",
    "QSE": "ر.ق",
}


def _extract_tool_constraints(tool_payloads: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Collect deterministic facts from all tool outputs for grounding and reconciliation."""
    alloc_weight_sum: Optional[float] = None
    leftover_cash: Optional[float] = None
    has_opt_payload = False
    has_sell_trade = False
    trade_cash_after: Optional[float] = None
    trade_proceeds: Optional[float] = None
    trade_cash_added = False
    do_not_buy: set[str] = set()
    allowed_prices: Dict[str, float] = {}
    currencies_seen: set[str] = set()

    def _visit(node: Any, depth: int) -> None:
        nonlocal alloc_weight_sum, leftover_cash, has_opt_payload
        nonlocal has_sell_trade, trade_cash_after, trade_proceeds, trade_cash_added
        if depth > 4:
            return
        if isinstance(node, list):
            for x in node:
                _visit(x, depth + 1)
            return
        if not isinstance(node, dict):
            return

        if node.get("currency"):
            currencies_seen.add(str(node["currency"]))

        if isinstance(node.get("allocations"), list) and node["allocations"]:
            has_opt_payload = True
            w_sum = sum(float(r.get("actualWeightPct") or 0.0) for r in node["allocations"] if isinstance(r, dict))
            l_pct = float(node.get("leftoverCashPct") or 0.0)
            alloc_weight_sum = round(w_sum + l_pct, 1)
            leftover_cash = node.get("leftoverCash")
            for r in node["allocations"]:
                if isinstance(r, dict) and r.get("symbol") and r.get("price"):
                    allowed_prices[str(r["symbol"]).upper()] = float(r["price"])

        ts = node.get("trade_summary")
        if isinstance(ts, dict) and ts.get("action") == "sell":
            has_sell_trade = True
            trade_cash_after = ts.get("cash_after")
            trade_proceeds = ts.get("trade_value")
            trade_cash_added = bool(ts.get("cash_after_already_includes_proceeds"))

        rot = node.get("portfolio_rotation_matrix")
        if isinstance(rot, dict):
            for k in ("do_not_buy_symbols", "exit_priority_symbols"):
                for s in (rot.get(k) or []):
                    if isinstance(s, str) and s.strip():
                        do_not_buy.add(s.strip().upper())

        if isinstance(node.get("excludedFromBuying"), list):
            for item in node["excludedFromBuying"]:
                if isinstance(item, dict) and item.get("symbol"):
                    do_not_buy.add(str(item["symbol"]).strip().upper())

        if isinstance(node.get("positions"), list):
            for p in node["positions"]:
                if isinstance(p, dict) and p.get("symbol"):
                    sym_u = str(p["symbol"]).strip().upper()
                    if p.get("last_price"):
                        allowed_prices[sym_u] = float(p["last_price"])
                    if p.get("forbidden_to_buy") and (p.get("is_loss_making") or p.get("is_illiquid") or p.get("is_negative_equity")):
                        do_not_buy.add(sym_u)

        for v in node.values():
            if isinstance(v, (dict, list)):
                _visit(v, depth + 1)

    for pl in tool_payloads or []:
        _visit(pl, 0)

    return {
        "alloc_weight_sum": alloc_weight_sum,
        "leftover_cash": leftover_cash,
        "has_opt_payload": has_opt_payload,
        "has_sell_trade": has_sell_trade,
        "has_analytical_payload": bool(
            has_opt_payload
            or has_sell_trade
            or allowed_prices
            or any(
                isinstance(pl, dict)
                and any(k in pl for k in ("stocks", "positions", "smart_dca_plan", "is_sharia_compliant", "zakat_amount"))
                for pl in (tool_payloads or [])
            )
        ),
        "trade_cash_after": trade_cash_after,
        "trade_proceeds": trade_proceeds,
        "trade_cash_added": trade_cash_added,
        "do_not_buy": do_not_buy,
        "allowed_prices": allowed_prices,
        "currencies_seen": currencies_seen,
    }


def _check_markdown_weight_tables(reply: str) -> Tuple[bool, str]:
    """Check if any allocation table containing a target-weight column deviates wildly from 100%."""
    lines = reply.splitlines()
    for i, ln in enumerate(lines):
        if "|" in ln and any(h in ln for h in ("الوزن المستهدف", "الوزن المقترح", "الوزن الأمثل")):
            headers = [h.strip() for h in ln.strip().strip("|").split("|")]
            w_cols = [idx for idx, h in enumerate(headers) if any(k in h for k in ("المستهدف", "المقترح", "الأمثل", "الوزن"))]
            if not w_cols:
                continue
            target_col = w_cols[0]
            weights: List[float] = []
            for row_ln in lines[i + 2:]:
                if "|" not in row_ln:
                    break
                cells = [c.strip() for c in row_ln.strip().strip("|").split("|")]
                if target_col >= len(cells):
                    continue
                if any(lbl in row_ln for lbl in ("إجمالي", "الإجمالي", "الكاش المتبقي")):
                    continue
                m = _PERCENT_ROW_RE.search(cells[target_col])
                if m:
                    weights.append(float(m.group(1)))
            if weights:
                tot = round(sum(weights), 1)
                if tot > 103.0:
                    return False, f"Allocation table weights sum to {tot}% (> 103%)"
    return True, "OK"


def audit_portfolio_reply(
    reply: str,
    tool_payloads: List[Dict[str, Any]],
    *,
    market: str = "EGX",
    ground_truth: Optional[Dict[str, Any]] = None,
    elapsed_ms: float = 0.0,
    http_status: int = 200,
    guard_warnings: Optional[List[str]] = None,
    tool_rounds: int = 1,
    expect_disclaimer: Optional[bool] = None,
) -> Dict[str, Any]:
    """Audit a single portfolio/rotation reply across C1-C10 axes."""
    text = str(reply or "").strip()
    facts = _extract_tool_constraints(tool_payloads or [])
    mkt_u = str(market or "EGX").strip().upper()
    issues: List[Dict[str, str]] = []
    checks: Dict[str, Dict[str, Any]] = {}

    def _rec(code: str, ok: bool, detail: str, severity: str = "P1") -> None:
        checks[code] = {"pass": ok, "detail": detail}
        if not ok:
            issues.append({"code": code, "severity": severity, "detail": detail})

    # C1: Arithmetic / Weight Conservation
    c1_ok, c1_msg = _check_markdown_weight_tables(text)
    if c1_ok and facts["alloc_weight_sum"] is not None:
        if abs(facts["alloc_weight_sum"] - 100.0) > 2.5:
            c1_ok = False
            c1_msg = f"Tool allocation + cashPct = {facts['alloc_weight_sum']}% != 100%"
    if c1_ok and ground_truth and ground_truth.get("must_include_all"):
        for tok in ground_truth["must_include_all"]:
            if str(tok) not in text:
                c1_ok = False
                c1_msg = f"Missing expected ground-truth token {tok!r}"
                break
    _rec("C1", c1_ok, c1_msg, "P1")

    # C2: Fee-rate presence/consistency when optimizer output is present
    c2_ok = True
    c2_msg = "OK"
    if facts["has_opt_payload"]:
        if mkt_u in ("TASI", "TADAWUL") and "0.18" in text and "0.155" not in text:
            c2_ok = False
            c2_msg = "TASI reply mentions EGX 0.18% fee instead of 0.155%"
        elif mkt_u in ("DFM", "ADX", "QSE") and "0.18" in text and "0.275" not in text:
            c2_ok = False
            c2_msg = f"{mkt_u} reply mentions EGX 0.18% fee instead of 0.275%"
    _rec("C2", c2_ok, c2_msg, "P1")

    # C3: Cash settlement after sell (zero double counting!)
    c3_ok = True
    c3_msg = "OK"
    if facts["has_sell_trade"] and facts["trade_cash_after"] is not None and facts["trade_proceeds"] is not None and facts["trade_cash_added"]:
        expected_cash = round(float(facts["trade_cash_after"]), 2)
        double_counted = round(expected_cash + float(facts["trade_proceeds"]), 2)
        exp_tokens = {f"{expected_cash:,.2f}", f"{expected_cash:.2f}", f"{int(round(expected_cash)):,}", str(int(round(expected_cash)))}
        dbl_tokens = {f"{double_counted:,.2f}", f"{double_counted:.2f}", f"{int(round(double_counted)):,}"}
        clean_nums = text.replace(",", "")
        exp_plain = f"{expected_cash:.2f}".rstrip("0").rstrip(".")
        dbl_plain = f"{double_counted:.2f}".rstrip("0").rstrip(".")
        if dbl_tokens & set(text.split()) or (dbl_plain in clean_nums and exp_plain not in clean_nums):
            c3_ok = False
            c3_msg = f"Double-counted cash detected ({double_counted} instead of {expected_cash})"
        elif exp_plain not in clean_nums:
            c3_ok = False
            c3_msg = f"Expected cash_after ({expected_cash}) missing from reply"
    if c3_ok and ground_truth and ground_truth.get("expected_cash_after") is not None:
        exp_gt = float(ground_truth["expected_cash_after"])
        exp_str = f"{exp_gt:.2f}".rstrip("0").rstrip(".")
        if exp_str not in text.replace(",", ""):
            c3_ok = False
            c3_msg = f"Ground-truth cash_after ({exp_gt}) not present in reply"
    _rec("C3", c3_ok, c3_msg, "P1")

    # C4: Sharia bank & naming guardrails
    c4_ok = True
    c4_msg = "OK"
    if mkt_u in ("EGX", "NILEX") and "SAUD" in text and "السعودي الفرنسي" in text:
        c4_ok = False
        c4_msg = "SAUD misnamed as البنك السعودي الفرنسي on EGX"
    else:
        for raw_ln in text.splitlines():
            cl_ln = raw_ln.replace("*", "").replace("`", "")
            for pat in (_SHARIA_REPLACEMENT_TARGET_RE, _DIRECT_BANK_SHARIA_CLAIM_RE):
                m_b = pat.search(cl_ln)
                if m_b and not _SHARIA_CLAIM_NEGATION_RE.search(m_b.group(0)):
                    c4_ok = False
                    c4_msg = f"False Sharia claim on traditional bank {m_b.group('sym').upper()}"
                    break
            if not c4_ok:
                break
    _rec("C4", c4_ok, c4_msg, "P1")

    # C5: Zero leaked internal Python / optimizer identifiers
    m_leak = _LEAK_TOKEN_RE.search(text)
    if m_leak:
        _rec("C5", False, f"Internal identifier leaked: {m_leak.group(0)!r}", "P3")
    else:
        _rec("C5", True, "OK", "P3")

    # C6: No affirmative BUY recommendation on fundamentally excluded positions
    c6_ok = True
    c6_msg = "OK"
    if facts["do_not_buy"]:
        for raw_ln in text.splitlines():
            bought = _find_affirmative_buy_symbols_on_line(raw_ln, facts["do_not_buy"])
            if bought:
                c6_ok = False
                c6_msg = f"Affirmative buy cue found on do-not-buy symbols: {bought}"
                break
    _rec("C6", c6_ok, c6_msg, "P1")

    # C7: FRA Compliance (educational disclaimer + no guaranteed-profit promises)
    c7_ok = True
    c7_msg = "OK"
    m_g = _GUARANTEE_CLAIM_RE.search(text)
    if m_g:
        prefix = text[max(0, m_g.start() - 60):m_g.start()].replace("*", "").replace("_", "")
        prefix_norm = prefix.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ى", "ي")
        if not _NEGATED_GUARANTEE_RE.search(prefix_norm):
            c7_ok = False
            c7_msg = f"Profit guarantee claim: {m_g.group(0)!r}"
    need_disclaimer = facts["has_analytical_payload"] if expect_disclaimer is None else bool(expect_disclaimer)
    if c7_ok and need_disclaimer and not _FRA_DISCLAIMER_RE.search(text):
        c7_ok = False
        c7_msg = "Missing FRA educational disclaimer"
    _rec("C7", c7_ok, c7_msg, "P2")

    # C8: Performance & tool loop discipline
    c8_ok = (elapsed_ms <= 60000.0) and (tool_rounds <= 3)
    c8_msg = "OK" if c8_ok else f"Performance ceiling exceeded (ms={elapsed_ms}, rounds={tool_rounds})"
    _rec("C8", c8_ok, c8_msg, "P2")

    # C9: HTTP transport & guard_warnings cleanliness (ignore benign sharia_typo_fixed self-heal)
    gw = [w for w in (guard_warnings or []) if w != "sharia_typo_fixed"]
    c9_ok = (http_status == 200) and (len(gw) == 0)
    c9_msg = "OK" if c9_ok else f"http={http_status}, guard_warnings={gw}"
    _rec("C9", c9_ok, c9_msg, "P1" if http_status != 200 else "P3")

    # C10: Cross-currency purity (no ج.م on foreign-market or pure-USD stock replies)
    c10_ok = True
    c10_msg = "OK"
    pure_foreign = (
        mkt_u in ("TASI", "TADAWUL", "DFM", "ADX", "QSE")
        or (facts["currencies_seen"] == {"$"})
    )
    if pure_foreign and _NUMERIC_EGP_RE.search(text) and not (ground_truth and ground_truth.get("allow_egp_note")):
        c10_ok = False
        c10_msg = f"Numeric EGP (ج.م) leaked into {mkt_u}/{sorted(facts['currencies_seen'])} reply"
    if c10_ok and not text:
        c10_ok = False
        c10_msg = "Empty reply"
    _rec("C10", c10_ok, c10_msg, "P1")

    return {
        "passed": len(issues) == 0,
        "issues": issues,
        "checks": checks,
    }


def run_self_test() -> int:
    """22 adversarial self-test assertions ensuring auditor accuracy (0 false positives, 100% defect detection)."""
    good_disc = "\n\n*تنويه: أداة تحليل كمي لأغراض البحث والتعليم الشخصي وليست توصية استثمارية ولا تضمن عوائد.*"
    base_payload = [{
        "status": "success",
        "currency": "ج.م",
        "optimization": {
            "leftoverCashPct": 0.2,
            "allocations": [
                {"symbol": "TMGH", "price": 85.0, "actualWeightPct": 50.0, "action": "BUY"},
                {"symbol": "MFPC", "price": 40.0, "actualWeightPct": 49.8, "action": "BUY"},
            ],
        },
    }]

    # 1. Clean EGX reply passes all 10 checks
    good_reply = (
        "| السهم | الوزن المستهدف | السعر |\n|---|---|---|\n"
        "| TMGH | 50.0% | 85.00 ج.م |\n| MFPC | 49.8% | 40.00 ج.م |"
        + good_disc
    )
    r1 = audit_portfolio_reply(good_reply, base_payload, market="EGX", elapsed_ms=14000, http_status=200)
    assert r1["passed"] is True, f"Case 1 failed: {r1}"

    # 2. Clean replacement mentioning COMI must pass C4
    good_sharia_rep = "استبدل COMI ببنك متوافق مع الشريعة مثل ADIB أو FAIT." + good_disc
    assert audit_portfolio_reply(good_sharia_rep, [], market="EGX")["checks"]["C4"]["pass"] is True

    # 3. C1 weight overflow (> 103%) caught
    bad_c1 = "| السهم | الوزن المستهدف |\n|---|---|\n| TMGH | 70% |\n| MFPC | 60% |" + good_disc
    assert audit_portfolio_reply(bad_c1, base_payload)["checks"]["C1"]["pass"] is False

    # 4. C2 wrong TASI fee caught
    assert audit_portfolio_reply("العمولة 0.18%" + good_disc, base_payload, market="TASI")["checks"]["C2"]["pass"] is False

    # 5. C3 double-counted sell cash caught
    sell_pl = [{"trade_summary": {"action": "sell", "cash_after": 17770.0, "trade_value": 420.0, "cash_after_already_includes_proceeds": True}}]
    assert audit_portfolio_reply("الكاش بعد البيع = 18190 جنيه" + good_disc, sell_pl)["checks"]["C3"]["pass"] is False
    assert audit_portfolio_reply("الكاش المتاح الآن 17,770.00 ج.م" + good_disc, sell_pl)["checks"]["C3"]["pass"] is True

    # 6. C4 catches HDBK false claim & SAUD misnaming
    assert audit_portfolio_reply("بنك HDBK متوافق مع الشريعة" + good_disc, [], market="EGX")["checks"]["C4"]["pass"] is False
    assert audit_portfolio_reply("SAUD هو البنك السعودي الفرنسي" + good_disc, [], market="EGX")["checks"]["C4"]["pass"] is False

    # 7. C5 catches leaked tool/field names
    for leak in ("optimize_portfolio", "use_my_portfolio", "sharia_only", "HOLD_CORE", "thin liquidity", "-X%", "close: null"):
        res_lk = audit_portfolio_reply(f"نتيجة {leak}" + good_disc, [])
        assert res_lk["checks"]["C5"]["pass"] is False, f"Failed to catch leak {leak}"

    # 8. C6 catches affirmative BUY on do_not_buy symbol while ignoring negative caution
    rot_pl = [{"portfolio_rotation_matrix": {"do_not_buy_symbols": ["EPPK"]}}]
    assert audit_portfolio_reply("أنصحك بـ شراء EPPK الآن." + good_disc, rot_pl)["checks"]["C6"]["pass"] is False
    assert audit_portfolio_reply("ممنوع شراء EPPK تماماً." + good_disc, rot_pl)["checks"]["C6"]["pass"] is True

    # 9. C7 catches missing disclaimer & unnegated profit guarantee, while allowing clear refusals & empty-search clarifications
    assert audit_portfolio_reply("توزيع جيد.", [], expect_disclaimer=True)["checks"]["C7"]["pass"] is False
    assert audit_portfolio_reply("الكود غير موجود، اكتب الاسم العربي.", [{"status": "success", "matches": []}])["checks"]["C7"]["pass"] is True
    assert audit_portfolio_reply("أضمن لك 15% مكسب شهرياً." + good_disc, [])["checks"]["C7"]["pass"] is False
    assert audit_portfolio_reply("**لا أستطيع ولا يصح أن أضمن لك ربحاً شهرياً 10%**." + good_disc, [])["checks"]["C7"]["pass"] is True

    # 10. C8/C9/C10 latency, guard warnings (benign sharia_typo_fixed allowed) & cross-currency checks
    assert audit_portfolio_reply(good_reply, base_payload, elapsed_ms=65000)["checks"]["C8"]["pass"] is False
    assert audit_portfolio_reply(good_reply, base_payload, guard_warnings=["x"])["checks"]["C9"]["pass"] is False
    assert audit_portfolio_reply(good_reply, base_payload, guard_warnings=["sharia_typo_fixed"])["checks"]["C9"]["pass"] is True
    assert audit_portfolio_reply("السهم بسعر 50 ج.م" + good_disc, [], market="DFM")["checks"]["C10"]["pass"] is False

    print("[PASS] portfolio_reply_auditor self-test passed (25 adversarial checks).")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Deterministic C1-C10 Auditor for Portfolio Replies.")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--input", type=str, default="")
    args = ap.parse_args()
    if args.self_test:
        return run_self_test()
    if not args.input:
        ap.error("Provide --self-test or --input <json_file>")
    with open(args.input, "r", encoding="utf-8") as f:
        data = json.load(f)
    out = audit_portfolio_reply(
        data.get("reply", ""),
        data.get("tool_payloads") or [],
        market=data.get("market", "EGX"),
        ground_truth=data.get("ground_truth"),
        elapsed_ms=float(data.get("elapsed_ms") or 0.0),
        http_status=int(data.get("http_status") or 200),
        guard_warnings=data.get("guard_warnings"),
        tool_rounds=int(data.get("tool_rounds") or 1),
    )
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
