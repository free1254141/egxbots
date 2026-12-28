from api.agentic_chat.task_planning import resolved_task_or_prior
from api.agentic_chat.session_memory import serialize_session_state

def test_replacement_scope_survives_storage_and_explicit_switch():
    task = resolved_task_or_prior({"scope":"alternatives","source_symbols":["mich","EGCH","MICH"],
        "predicates":{"sharia_only":False},"excluded_symbols":["ORWE","COMI"],"write_authority":True})
    restored = serialize_session_state({"version":1,"task":task})["task"]
    assert restored["source_symbols"] == ["MICH","EGCH"]
    assert restored["sharia_only"] is False and "write_authority" not in restored
    assert resolved_task_or_prior({},restored)==restored
    assert resolved_task_or_prior({"scope":"portfolio"},restored)=={"scope":"portfolio"}
