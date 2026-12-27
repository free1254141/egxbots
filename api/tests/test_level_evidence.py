from api.agentic_chat.level_evidence import guard_unsupported_level_claims


def test_portfolio_count_and_unavailable_sentence_survive_one_or_two_lines():
    sentence = "المحفظة فيها 3 مراكز. مستويات الدعم والمقاومة غير متاحة."
    for reply in (sentence, "المحفظة فيها 3 مراكز.\nمستويات الدعم والمقاومة غير متاحة."):
        guarded, warnings = guard_unsupported_level_claims(reply, {})
        assert guarded == reply
        assert warnings == []


def test_per_symbol_prose_keeps_verified_levels_and_other_analysis():
    levels = {"AALR": {"support_1": 10.0, "resistance_1": 12.0}}
    reply = "تحليل المحفظة مستقر. AALR support 10 and resistance 12; XYZ support 44."

    guarded, warnings = guard_unsupported_level_claims(reply, levels)

    assert "تحليل المحفظة مستقر." in guarded
    assert "AALR support 10 and resistance 12" in guarded
    assert "XYZ support غير متاح" in guarded
    assert warnings == ["portfolio_levels_without_stock_evidence"]


def test_arabic_digits_and_markdown_rows_are_checked_by_symbol_and_level_kind():
    levels = {"AALR": {"support_1": 10.0}}
    reply = "| Symbol | Support | Resistance |\n| --- | --- | --- |\n| AALR | ١٠ | ١٢ |\n| XYZ | ٢٠ | ٣٠ |"

    guarded, warnings = guard_unsupported_level_claims(reply, levels)

    assert "| AALR | ١٠ | غير متاح |" in guarded
    assert "| XYZ | غير متاح | غير متاح |" in guarded
    assert warnings == ["portfolio_levels_without_stock_evidence"]


def test_unavailable_level_with_count_and_quote_keeps_both_numbers():
    reply = "محفظتك فيها 3 مراكز، والدعم غير متاح؛ السعر الحالي ١٢ جنيه."
    guarded, warnings = guard_unsupported_level_claims(reply, {})
    assert guarded == reply
    assert warnings == []


def test_unverified_multiple_values_for_one_level_are_all_removed():
    guarded, warnings = guard_unsupported_level_claims("الدعم 10 و 11", {})
    assert guarded == "الدعم غير متاح و غير متاح"
    assert warnings == ["portfolio_levels_without_stock_evidence"]


def test_arabic_markdown_level_columns_keep_unrelated_count():
    reply = "| الرمز | دعم 1 | مقاومة 1 | المراكز |\n| --- | --- | --- | --- |\n| AALR | 10 | 12 | 3 |"
    guarded, warnings = guard_unsupported_level_claims(reply, {})
    assert "| AALR | غير متاح | غير متاح | 3 |" in guarded
    assert warnings == ["portfolio_levels_without_stock_evidence"]


def test_output_guard_end_to_end_keeps_portfolio_count_and_unavailable_levels():
    from api.agentic_chat.output_guard import verify_and_guard_reply

    reply = "المحفظة فيها 3 مراكز. مستويات الدعم والمقاومة غير متاحة."
    result = verify_and_guard_reply(reply, [{"operation": "view", "positions": []}])
    assert result["reply"] == reply
    assert result["block_cache"] is False
    assert result["warnings"] == []


def test_output_guard_end_to_end_redacts_only_unverified_level_values():
    from api.agentic_chat.output_guard import verify_and_guard_reply

    result = verify_and_guard_reply(
        "المحفظة فيها 3 مراكز. سهم AALR: الدعم 10 و 11.",
        [{"operation": "view", "positions": [{"symbol": "AALR"}]}],
    )
    assert "المحفظة فيها 3 مراكز." in result["reply"]
    assert "الدعم غير متاح و غير متاح" in result["reply"]
    assert result["block_cache"] is True
    assert result["warnings"] == ["portfolio_levels_without_stock_evidence"]


def test_claim_parser_keeps_counts_and_decimal_level_values():
    reply = "الدعم غير متاح لـ 3 مراكز. السعر 1,205.50 ج.م."
    guarded, warnings = guard_unsupported_level_claims(reply, {})
    assert guarded == reply
    assert warnings == []

    guarded, warnings = guard_unsupported_level_claims("الدعم 12.35 ومقاومة 1,205", {})
    assert guarded == "الدعم غير متاح ومقاومة غير متاح"
    assert warnings == ["portfolio_levels_without_stock_evidence"]


def test_reverse_level_claim_is_checked_and_table_state_does_not_leak():
    guarded, warnings = guard_unsupported_level_claims("95 هو الدعم", {})
    assert guarded == "غير متاح هو الدعم"
    assert warnings == ["portfolio_levels_without_stock_evidence"]

    reply = "| Symbol | Support |\n| --- | --- |\n| AALR | 10 |\n\nالسعر الحالي 1,205.50."
    guarded, warnings = guard_unsupported_level_claims(reply, {})
    assert "| AALR | غير متاح |" in guarded
    assert "السعر الحالي 1,205.50." in guarded


def test_verified_level_claim_does_not_consume_following_price_quote():
    reply = "COMI الدعم 95 والمقاومة 105. السعر 100 جنيه."
    guarded, warnings = guard_unsupported_level_claims(
        reply, {"COMI": {"support_1": 95.0, "resistance_1": 105.0}}
    )
    assert guarded == reply
    assert warnings == []


def test_prose_mixed_symbols_use_each_symbols_own_levels():
    reply = "AALR support 10, XYZ support 20."
    guarded, warnings = guard_unsupported_level_claims(
        reply, {"AALR": {"support_1": 10.0}, "XYZ": {"support_1": 21.0}}
    )
    assert guarded == "AALR support 10, XYZ support غير متاح."
    assert warnings == ["portfolio_levels_without_stock_evidence"]
