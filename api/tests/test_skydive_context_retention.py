from api.agentic_chat.task_planning import resolved_task_or_prior


def test_partial_followup_keeps_prior_constraints():
    prior = {"scope": "alternatives", "source_symbols": ["MICH", "EGCH"], "excluded_symbols": ["ORWE"], "sharia_only": False}
    current = resolved_task_or_prior({"latest_change": "date only"}, prior)
    assert {key: current.get(key) for key in prior} == prior
