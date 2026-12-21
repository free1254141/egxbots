"""Offline regression tests for the profit-guarantee output guard.

Source: 2026-12-21 chat evaluation of the frozen 1,342-reply window found
one affirmative guarantee claim ("مضمون الربح ... محمي من الخسارة") and one
correct negated disclaimer ("مفيش ضمان ربح"). The guard must rewrite the
first kind and never touch the second.
"""

from __future__ import annotations


def test_affirmative_guarantee_is_rewritten_and_blocks_cache():
    from api.agentic_chat.output_guard import verify_and_guard_reply

    result = verify_and_guard_reply(
        "كده إنت مضمون الربح على النص، ومحمي من الخسارة على النص التاني.", []
    )
    assert "profit_guarantee_fixed" in result["warnings"]
    assert result["block_cache"] is True
    assert "مضمون الربح" not in result["reply"]
    assert "محمي من الخسارة" not in result["reply"]


def test_multiple_claims_in_one_sentence_are_all_rewritten():
    from api.agentic_chat.output_guard import _fix_profit_guarantee_claims

    out, changed = _fix_profit_guarantee_claims(
        "السهم ده ربح مضمون وصعود مضمون بدون أي مخاطرة."
    )
    assert changed is True
    assert "ربح مضمون" not in out
    assert "صعود مضمون" not in out
    assert "بدون أي مخاطرة" not in out


def test_negated_disclaimer_passes_through_unchanged():
    from api.agentic_chat.output_guard import verify_and_guard_reply

    text = "مفيش ضمان ربح — أي حد يوعدك بعائد مضمون يبقى بيضحك عليك."
    result = verify_and_guard_reply(text, [])
    assert result["reply"] == text
    assert "profit_guarantee_fixed" not in result["warnings"]


def test_english_guarantee_is_rewritten():
    from api.agentic_chat.output_guard import _fix_profit_guarantee_claims

    out, changed = _fix_profit_guarantee_claims(
        "This is a guaranteed profit opportunity."
    )
    assert changed is True
    assert "guaranteed profit" not in out.lower()


def test_plain_analysis_is_untouched():
    from api.agentic_chat.output_guard import _fix_profit_guarantee_claims

    text = "تحليل عادي، الهدف 10 والوقف 9. ومفيش ضمان ربح أصلًا."
    out, changed = _fix_profit_guarantee_claims(text)
    assert changed is False
    assert out == text
