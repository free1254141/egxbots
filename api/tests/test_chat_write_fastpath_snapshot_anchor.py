"""Regression tests: deterministic portfolio-write reply (no synthesis round)
and first-snapshot anchoring/comparison in long conversations.

Live evidence (2026-12-22): average-price edits took 12-32s because a full
synthesis LLM round restated the deterministic confirmation, and
«قارنها بأول مرة» showed only the current snapshot because the first
snapshot had left the last-6 history window.
"""
from api.agentic_chat.pipeline import (
    _deterministic_portfolio_write_reply,
    _earliest_snapshot_totals,
    _parse_portfolio_snapshot_totals,
    _portfolio_snapshot_comparison,
    _select_history_with_image_anchor,
    _strip_snapshot_denial,
)

SNAPSHOT_1 = (
    "### لقطة المحفظة • أسعار جلسة 2026-12-21\n"
    "قيمة **12** مراكز: **172,724.43**، الكاش **20,060.00**، "
    "والإجمالي **192,784.43** ج.م وصافي الربح/الخسارة غير المحققة **-54,502.53** ج.م.\n"
    "دي لقطة تقييم، مش خطة تدوير. لم تُحسب أوامر بيع أو شراء."
)
SNAPSHOT_PLAIN = (
    "لقطة المحفظة • أسعار جلسة 2026-12-21: قيمة 12 مراكز: 172,724.43، "
    "الكاش 20,000.00، والإجمالي 192,724.43 ج.م وصافي الربح/الخسارة "
    "غير المحققة -54,497.53 ج.م."
)


def _update_payload():
    return {
        "status": "success",
        "operation": "update",
        "symbol": "AALR",
        "confirmation_ar": "✅ تم تعديل متوسط AALR من 12.0 إلى 15.0 ج.م (الكمية 100.0 سهم) وحُفظ في محفظتك.",
        "trade_summary": {"action": "update", "symbol": "AALR",
                          "old_avg_price": 12.0, "new_avg_price": 15.0,
                          "old_quantity": 100.0, "new_quantity": 100.0},
        "updated_portfolio_totals": {"open_positions_count": 12,
                                     "total_cost_basis": 227721.99,
                                     "cash_balance": 20060.0},
    }


def test_write_reply_renders_update_without_synthesis():
    reply = _deterministic_portfolio_write_reply(
        [(0, "manage_portfolio", {"operation": "update", "symbol": "AALR", "price": 15})],
        [_update_payload()],
    )
    assert reply is not None
    assert "من 12.0 إلى 15.0" in reply
    assert "12 مركز مفتوح" in reply
    assert "20,060.00" in reply


def test_write_reply_allows_view_plus_write():
    reply = _deterministic_portfolio_write_reply(
        [(0, "manage_portfolio", {"operation": "view"}),
         (1, "manage_portfolio", {"operation": "update", "symbol": "AALR", "price": 15})],
        [{"status": "success", "operation": "view", "positions": []}, _update_payload()],
    )
    assert reply is not None and "15.0" in reply


def test_write_reply_rejects_compound_or_failed_turns():
    # Compound request with another tool keeps model synthesis.
    assert _deterministic_portfolio_write_reply(
        [(0, "manage_portfolio", {"operation": "update"}),
         (1, "get_stock", {"symbols": ["AALR"]})],
        [_update_payload(), {"status": "success"}],
    ) is None
    # Failed write keeps model synthesis for explanation.
    assert _deterministic_portfolio_write_reply(
        [(0, "manage_portfolio", {"operation": "update"})],
        [{"status": "error", "message": "تعذر"}],
    ) is None
    # View-only is not a write turn.
    assert _deterministic_portfolio_write_reply(
        [(0, "manage_portfolio", {"operation": "view"})],
        [{"status": "success", "operation": "view", "positions": []}],
    ) is None


def test_parse_snapshot_totals_bold_and_plain():
    bold = _parse_portfolio_snapshot_totals(SNAPSHOT_1)
    assert bold == {"positions_count": 12.0, "market_value": 172724.43,
                    "cash": 20060.0, "equity": 192784.43, "profit_value": -54502.53}
    plain = _parse_portfolio_snapshot_totals(SNAPSHOT_PLAIN)
    assert plain["cash"] == 20000.0 and plain["equity"] == 192724.43
    assert _parse_portfolio_snapshot_totals("رد عادي بلا لقطة") is None


def test_history_anchors_first_snapshot_outside_recent_window():
    history = [
        {"role": "user", "content": "اعرض محفظتي"},
        {"role": "assistant", "content": SNAPSHOT_1},
    ]
    for i in range(5):
        history.append({"role": "user", "content": f"سؤال {i}"})
        history.append({"role": "assistant", "content": f"رد {i}"})
    selected = _select_history_with_image_anchor(history)
    contents = [m["content"] for m in selected]
    assert SNAPSHOT_1 in contents
    assert contents[-1] == "رد 4"
    anchor = next(m for m in selected if m["content"] == SNAPSHOT_1)
    assert anchor.get("_snapshot_anchor") is True
    assert _earliest_snapshot_totals(history)["cash"] == 20060.0


def test_snapshot_comparison_appended_only_for_snapshot_replies():
    anchor = _parse_portfolio_snapshot_totals(SNAPSHOT_1)
    view = {"operation": "view", "cash_balance": 20120.0,
            "totals": {"market_value": 172724.43, "cash": 20120.0,
                       "equity": 192844.43, "profit_value": -54502.53}}
    line = _portfolio_snapshot_comparison(anchor, [view], "### لقطة المحفظة • أسعار جلسة 2026-12-21")
    assert "مقارنة بأول لقطة" in line
    assert "20,060.00 ← 20,120.00 (+60.00)" in line
    # Quantity-fact answer (no snapshot rendering) gets no comparison noise.
    assert _portfolio_snapshot_comparison(anchor, [view], "كمية AALR 100 سهم") == ""
    # Model already compared: no duplicate.
    assert _portfolio_snapshot_comparison(
        anchor, [view], "لقطة المحفظة\nمقارنة بأول لقطة في المحادثة: الكاش زاد"
    ) == ""
    # No change since first snapshot: nothing to append.
    same = {"operation": "view", "totals": {"market_value": 172724.43, "cash": 20060.0,
                                            "equity": 192784.43, "profit_value": -54502.53}}
    assert _portfolio_snapshot_comparison(anchor, [same], "لقطة المحفظة") == ""


# Live failure 2026-12-22 (msg 10): first snapshot was model prose (no
# deterministic rendering), and the comparison reply denied any earlier
# snapshot while reciting stale operation-log numbers. The denial phrase
# itself suppressed the deterministic comparison line.
PROSE_SNAPSHOT_1 = (
    "توزيع أوزان المحفظة والأرباح (EGX) — أسعار جلسة 2026-12-21\n"
    "1. لقطة محفظتك: 11 مركزاً، إجمالي حقوق الملكية 192,904.43 ج.م "
    "(مراكز 168,760.65 + كاش 24,143.78)، والخسارة غير المحققة -55,523.89 ج.م."
)
DENIAL_REPLY = (
    "توزيع أوزان المحفظة والأرباح (EGX)\n"
    "• محفظتك الآن: 11 مركزاً، الكاش 24,203.78 ج.م، قيمة المراكز 168,760.65 ج.م، "
    "إجمالي حقوق الملكية 192,964.43 ج.م.\n"
    "• مقارنة بأول لقطة في المحادثة: مفيش لقطة محفظة سابقة ظاهرة في السياق "
    "أقدر أقارن بيها، فمش هقدر أقول الفرق الرقمي الحقيقي.\n"
    "• اللي أقدر أأكده من سجل العمليات: الكاش تحرك من 20,120 لـ24,203.78 ج.م. "
    "لو عايز مقارنة دقيقة، ابعت أول لقطة محفظة (أو سكرين شوت) وأعملها فوراً."
)


def test_parse_model_prose_snapshot_totals():
    parsed = _parse_portfolio_snapshot_totals(PROSE_SNAPSHOT_1)
    assert parsed == {"market_value": 168760.65, "cash": 24143.78,
                      "equity": 192904.43, "profit_value": -55523.89}
    # Identity guard: unrelated numbers that do not reconcile are rejected.
    assert _parse_portfolio_snapshot_totals(
        "لقطة محفظتك: إجمالي حقوق الملكية 100,000.00 (مراكز 10,000.00 + كاش 5,000.00)"
    ) is None


# Live failure 2026-12-22, second round (msg 10 again): the first snapshot
# was rounded whole pounds with «منها أسهم» instead of «مراكز», so the
# prose parser returned None, nothing was anchored, and the denial stood.
LIVE_ROUNDED_SNAPSHOT_1 = (
    "توزيع أوزان المحفظة والأرباح (EGX) — تركز مرتفع في ABUK (67%) — أسعار جلسة 2026-12-21\n"
    "القيمة (ج.م) 192,964 — ABUK 67%، AALR 10%، AFMC 6%، CCAP 1%، ETRS 1%، أخرى 1%، كاش 13%\n"
    "1. محفظتك الآن (أسعار 21 ديسمبر 2026): إجمالي حقوق الملكية 192,964 ج.م، "
    "منها أسهم 167,714 ج.م وكاش 25,250 ج.م (13.1%)، بتكلفة إجمالية 224,236 ج.م "
    "وخسارة غير محققة -56,522 ج.م (-25.2%)."
)
LIVE_DENIAL_REPLY = (
    "توزيع أوزان المحفظة والأرباح (EGX) — أسعار جلسة 2026-12-21\n"
    "محفظتك الآن (لقطة إغلاق 2026-12-21):\n"
    "1. 11 مركزاً + كاش 25,310.17 ج.م — قيمة المراكز 167,714.25 ج.م، "
    "إجمالي حقوق الملكية 193,024.42 ج.م، وخسارة غير محققة -56,522.23 ج.م.\n"
    "2. لا توجد لقطة محفظة سابقة في هذه المحادثة لأقارن بها رقمياً؛ أقدم ما لديّ "
    "هو سجل العمليات (بيع ALCN كاملاً، تعديلات AALR، شراء MOED) وليس لقطة تقييم.\n"
    "3. لو عندك أرقام اللقطة الأولى (الكاش/القيمة/الإجمالي) ابعتها وأعمل مقارنة "
    "فروق دقيقة، أو اطلب مني حفظ لقطة اليوم كمرجع للمقارنة القادمة."
)


def test_parse_live_rounded_snapshot_with_shares_label():
    parsed = _parse_portfolio_snapshot_totals(LIVE_ROUNDED_SNAPSHOT_1)
    assert parsed == {"market_value": 167714.0, "cash": 25250.0,
                      "equity": 192964.0, "profit_value": -56522.0}
    # Same phrasing in Arabic-Indic digits parses identically.
    arabic_digits = LIVE_ROUNDED_SNAPSHOT_1.translate(
        str.maketrans("0123456789,", "٠١٢٣٤٥٦٧٨٩٬"))
    assert _parse_portfolio_snapshot_totals(arabic_digits) == parsed
    # Rounding drift within tolerance is accepted; unrelated triples are not.
    assert _parse_portfolio_snapshot_totals(
        "إجمالي حقوق الملكية 192,965 ج.م، منها أسهم 167,714 ج.م وكاش 25,250 ج.م"
    )["equity"] == 192965.0
    assert _parse_portfolio_snapshot_totals(
        "إجمالي حقوق الملكية 192,964 ج.م، منها أسهم 100,000 ج.م وكاش 25,250 ج.م"
    ) is None


def test_live_new_conversation_comparison_end_to_end():
    # New conversation: rounded first snapshot, several write turns, then
    # «قارنها بأول مرة» answered with a denial. Anchor + deterministic
    # comparison must fire and the denial must be stripped.
    history = [
        {"role": "user", "content": "اعرض محفظتي"},
        {"role": "assistant", "content": LIVE_ROUNDED_SNAPSHOT_1},
    ]
    for i in range(4):
        history.append({"role": "user", "content": f"عملية {i}"})
        history.append({"role": "assistant", "content": f"✅ تم تنفيذ عملية {i}"})
    anchor = _earliest_snapshot_totals(history)
    assert anchor["cash"] == 25250.0 and anchor["equity"] == 192964.0
    selected = _select_history_with_image_anchor(history)
    assert any(m.get("_snapshot_anchor") for m in selected)
    view = {"operation": "view", "cash_balance": 25310.17,
            "totals": {"market_value": 167714.25, "cash": 25310.17,
                       "equity": 193024.42, "profit_value": -56522.23}}
    line = _portfolio_snapshot_comparison(anchor, [view], LIVE_DENIAL_REPLY)
    assert "مقارنة بأول لقطة في المحادثة" in line
    assert "25,250.00 ← 25,310.17 (+60.17)" in line
    cleaned = _strip_snapshot_denial(LIVE_DENIAL_REPLY)
    assert "لا توجد لقطة" not in cleaned
    assert "سجل العمليات" not in cleaned
    assert "أرقام اللقطة الأولى" not in cleaned
    assert "إجمالي حقوق الملكية 193,024.42" in cleaned


def test_denial_does_not_suppress_deterministic_comparison():
    anchor = _parse_portfolio_snapshot_totals(PROSE_SNAPSHOT_1)
    view = {"operation": "view", "cash_balance": 24203.78,
            "totals": {"market_value": 168760.65, "cash": 24203.78,
                       "equity": 192964.43, "profit_value": -55523.89}}
    line = _portfolio_snapshot_comparison(anchor, [view], DENIAL_REPLY)
    assert "مقارنة بأول لقطة في المحادثة" in line
    assert "24,143.78 ← 24,203.78 (+60.00)" in line
    cleaned = _strip_snapshot_denial(DENIAL_REPLY)
    assert "مفيش لقطة" not in cleaned
    assert "سكرين شوت" not in cleaned
    assert "20,120" not in cleaned
    assert "إجمالي حقوق الملكية 192,964.43" in cleaned
