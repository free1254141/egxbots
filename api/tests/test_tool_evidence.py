from api.agentic_chat.tool_evidence import _validate_tool_results_before_synthesis


def _validate(args, result):
    prepared = [(0, "get_stock_levels", args)]
    return _validate_tool_results_before_synthesis(prepared, [result], {0: args})


def test_accepts_valid_partial_levels_with_rich_metadata():
    args = {"symbols": ["EFIC", "LCSW"], "market": "EGX"}
    result = {
        "status": "success",
        "levels": [{
            "symbol": "EFIC", "close": 152.1, "support_1": 140.0,
            "resistance_1": 173.0, "price_source": "official close",
            "price_as_of": "2026-12-13", "fair_value": {"status": "unavailable"},
            "is_loss_making": False,
        }],
    }
    assert _validate(args, result) is None


def test_accepts_support_resistance_evidence_without_quote_close():
    args = {"symbol": "HDBK", "market": "EGX"}
    result = {"status": "success", "levels": [{
        "symbol": "HDBK", "support_1": 45, "support_2": 42,
    }]}
    assert _validate(args, result) is None


def test_rejects_nonfinite_invalid_and_boolean_financial_numbers():
    args = {"symbol": "EFIC", "market": "EGX"}
    for bad in (float("nan"), float("inf"), "not-a-number", True, 0):
        result = {"status": "success", "levels": [{"symbol": "EFIC", "close": bad}]}
        assert _validate(args, result) is not None


def test_rejects_missing_result_malformed_financial_values_and_bad_comma_groups():
    args = {"symbol": "EFIC", "market": "EGX"}
    assert _validate(args, None) is not None
    assert _validate(args, []) is not None
    for bad in ({"value": 2}, [2], "1,2", "12,34.5", "1e9999", 10**1000):
        assert _validate(args, {"status": "success", "levels": [
            {"symbol": "EFIC", "close": bad}
        ]}) is not None


def test_keeps_fair_value_object_metadata_valid():
    args = {"symbol": "EFIC", "market": "EGX"}
    result = {"status": "success", "levels": [{
        "symbol": "EFIC", "close": 10.2,
        "fair_value": {"status": "unavailable", "source": "not numeric"},
    }]}
    assert _validate(args, result) is None


def test_rejects_missing_identity_incomplete_evidence_and_mixed_batch():
    args = {"symbols": ["EFIC", "LCSW"], "market": "EGX"}
    assert _validate(args, {"status": "success", "levels": [{"close": 12.0}]})
    assert _validate(args, {"status": "success", "levels": [{"symbol": "EFIC"}]})
    assert _validate(args, {"status": "success", "levels": [
        {"symbol": "EFIC", "close": 12.0}, {"symbol": "IRON", "close": 20.0},
    ]})


def test_preserves_requested_symbol_mismatch_guard_and_suffix_normalization():
    args = {"symbols": ["COMI.CA"], "market": "EGX"}
    assert _validate(args, {"status": "success", "levels": [{"symbol": "COMI", "close": 126.0}]}) is None
    assert _validate(args, {"status": "success", "levels": [{"symbol": "IRON", "close": 24.25}]}) is not None


def test_dsml_fallback_filters_writes_and_tools_outside_active_schema():
    from api.agentic_chat.pipeline import _filter_dsml_read_only_calls

    schema = [
        {"function": {"name": "get_stock"}},
        {"function": {"name": "manage_portfolio"}},
    ]
    calls = [
        {"function": {"name": "get_stock", "arguments": '{"symbol":"EFIC"}'}},
        {"function": {"name": "manage_portfolio", "arguments": '{"operation":"view"}'}},
        {"function": {"name": "manage_portfolio", "arguments": '{"operation":"sell"}'}},
        {"function": {"name": "get_news", "arguments": "{}"}},
    ]
    assert [item["function"]["arguments"] for item in _filter_dsml_read_only_calls(calls, schema)] == [
        '{"symbol":"EFIC"}', '{"operation":"view"}'
    ]
