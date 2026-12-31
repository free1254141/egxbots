from api.agentic_chat.output_guard import verify_and_guard_reply


def test_repair_preserves_decimal_evidence_and_removes_empty_list_labels():
    row = {"symbol": "ICFC", "long_scenarios": {"from_close": {
        "status": "success", "entry": 30.13, "target": 31, "stop": 25.38,
        "risk_pct": 15.77, "reward_pct": 2.89, "reward_to_risk": 0.18}}}
    draft = "1.\n2. دخول 30.13، هدف 31، R:R 8.00\n3. المقاومة 31.00"
    result = verify_and_guard_reply(draft, [{"stocks": [row]}])
    assert "trade_scenario_basis_verified" in result["warnings"]
    assert "8.00" not in result["reply"]
    assert "0.18" in result["reply"] and "31.00" in result["reply"]
    assert "1." not in result["reply"].splitlines()
    assert "3. المقاومة" not in result["reply"] and "المقاومة" in result["reply"]
