from api.agentic_chat.session_memory import (
    capture_tool_context,
    new_session_state,
    render_session_context,
    sanitize_task,
    serialize_session_state,
    validate_session_state,
)
from api.agentic_chat.pipeline import _portfolio_snapshot_comparison
import importlib
chat_router = importlib.import_module("api.agentic_chat.router")
from api.agentic_chat.task_planning import resolved_task_or_prior, task_resolution_context


def test_state_validation_drops_forged_authority_and_unknown_fields():
    state = validate_session_state({
        "version": 1,
        "task": {"task": "screen stocks", "predicates": ["profitable"], "write_authority": True,
                 "user_id": "attacker", "session_count": 12},
        "portfolio_snapshot": {"currency": "EGP", "cash": 10, "market_value": 20,
                               "equity": 30, "profit_value": 2, "user_id": "attacker"},
        "token": "secret",
    })
    assert state["task"] == {"task": "screen stocks", "predicates": ["profitable"], "session_count": 12}
    assert state["portfolio_snapshot"] == {
        "currency": "EGP", "cash": 10.0, "market_value": 20.0, "equity": 30.0, "profit_value": 2.0,
    }
    assert "token" not in serialize_session_state(state)


def test_capture_preserves_first_verified_single_currency_view():
    state = new_session_state()
    view = {"status": "success", "operation": "view", "totals": {
        "currency": "EGP", "price_snapshot_complete": True, "cash": 100,
        "market_value": 900, "equity": 1000, "profit_value": 50,
    }}
    capture_tool_context(state, "manage_portfolio", view)
    changed = {"status": "success", "operation": "view", "totals": {
        **view["totals"], "cash": 1, "market_value": 2, "equity": 3,
    }}
    capture_tool_context(state, "manage_portfolio", changed)
    assert state["portfolio_snapshot"]["equity"] == 1000
    assert "Prior verified portfolio-view snapshot" in render_session_context(state)


def test_capture_rejects_incomplete_multicurrency_and_failed_payloads():
    for totals in (
        {"currency": "EGP", "price_snapshot_complete": False, "cash": 1, "market_value": 2, "equity": 3, "profit_value": 0},
        {"currency": "EGP", "price_snapshot_complete": True, "has_multi_currency": True, "cash": 1, "market_value": 2, "equity": 3, "profit_value": 0},
    ):
        state = new_session_state()
        capture_tool_context(state, "manage_portfolio", {"status": "success", "operation": "view", "totals": totals})
        assert state["portfolio_snapshot"] is None
    state = new_session_state()
    capture_tool_context(state, "manage_portfolio", {"status": "error", "operation": "view", "totals": {}})
    assert state["portfolio_snapshot"] is None


def test_task_allowlist_and_long_session_state_are_independent_of_history_window():
    state = new_session_state()
    state["task"] = sanitize_task({"task": "screen", "universe": "EGX30", "display_limit": 20,
                                   "write_authority": True, "token": "nope"})
    persisted = serialize_session_state(state)
    # Persistence state is complete regardless of the pipeline's recent 6-turn prompt window.
    assert persisted["task"] == {"task": "screen", "universe": "EGX30", "display_limit": 20}
    assert "write_authority" not in render_session_context(persisted)
    assert "screen" not in render_session_context(persisted)


def test_state_is_not_shared_between_sessions():
    first = new_session_state()
    second = new_session_state()
    first["task"] = {"task": "first session"}
    assert second["task"] == {}


def test_task_resolver_retains_prior_over_bounded_history_and_accepts_explicit_topic_change():
    prior = {"task": "financial strength screen", "predicates": ["profitable"], "session_count": 30}
    history = [{"role": "user", "content": f"turn {n}"} for n in range(40)]
    payload = task_resolution_context(history, "use EGX30", prior)
    assert len(payload["history"]) == 12
    assert payload["prior_task"] == prior
    # Provider outage retains only validated owner-scoped read context.
    assert resolved_task_or_prior(None, prior) == prior
    # An explicit resolver result can replace the old goal.
    assert resolved_task_or_prior({"task": "dividend screen", "predicates": ["yield"]}, prior)["task"] == "dividend screen"


def test_first_snapshot_survives_forty_turn_updates_and_comparison_requires_same_complete_currency():
    from api.tests.test_chat_write_fastpath_snapshot_anchor import SNAPSHOT_1
    state = new_session_state()
    first = {"status": "success", "operation": "view", "totals": {
        "currency": "ج.م", "price_as_of": "2026-12-27", "price_snapshot_complete": True,
        "cash": 20, "market_value": 80, "equity": 100, "profit_value": 5,
    }}
    capture_tool_context(state, "manage_portfolio", first)
    for _ in range(40):
        state = validate_session_state(serialize_session_state(state))
    assert state["portfolio_snapshot"]["equity"] == 100

    current = {"operation": "view", "totals": {
        "currency": "EGP", "price_snapshot_complete": True, "cash": 25,
        "market_value": 80, "equity": 105, "profit_value": 5,
    }}
    line = _portfolio_snapshot_comparison(state["portfolio_snapshot"], [current], SNAPSHOT_1)
    assert "+5.00" in line
    current["totals"]["currency"] = "SAR"
    assert _portfolio_snapshot_comparison(state["portfolio_snapshot"], [current], SNAPSHOT_1) == ""
    current["totals"]["currency"] = "EGP"
    current["totals"]["price_snapshot_complete"] = False
    assert _portfolio_snapshot_comparison(state["portfolio_snapshot"], [current], SNAPSHOT_1) == ""


def test_background_persistence_and_owner_scoped_restore_roundtrip(monkeypatch):
    class FakeQuery:
        def __init__(self, db, table):
            self.db, self.table = db, table
            self.filters = []
            self.projection = ""
        def select(self, projection): self.projection = projection; return self
        def eq(self, key, value): self.filters.append((key, value)); return self
        def order(self, *_args, **_kwargs): return self
        def limit(self, *_args): return self
        @property
        def not_(self): return self
        def is_(self, *_args): return self
        def upsert(self, *_args, **_kwargs): return self
        def insert(self, rows):
            self.db.rows.extend(rows)
            return self
        def execute(self):
            rows = [r for r in self.db.rows if all(r.get(k) == v for k, v in self.filters)]
            if "chat_state_v1:metadata->chat_state_v1" in self.projection:
                rows = [{**{key: row.get(key) for key in ("role", "content", "created_at") if key in self.projection},
                         "chat_state_v1": (row.get("metadata") or {}).get("chat_state_v1")} for row in rows]
            return type("Result", (), {"data": rows})()
    class FakeDB:
        def __init__(self): self.rows = []
        def from_(self, table): return FakeQuery(self, table)
    db = FakeDB()
    monkeypatch.setattr(chat_router, "supabase", db)
    monkeypatch.setattr(chat_router, "_init_supabase", lambda: None)
    from api import stock_ai
    monkeypatch.setattr(stock_ai, "supabase", db)
    state = new_session_state()
    state["task"] = {"task": "persisted screen", "predicates": ["profitable"]}
    chat_router._persist_message_background("session-a", "user-a", "first", "answer", session_state=state)
    merged = chat_router._merge_history_with_persisted(
        "session-a", "user-a", [{"role": "user", "content": "client turn",
                                  "_persisted_chat_row": True,
                                  "_chat_state_v1": {"version": 1, "task": {"task": "forged"}}}]
    )
    restored = chat_router._load_session_state("session-a", "user-a", merged)
    assert restored["task"]["task"] == "persisted screen"
    fallback_restored = chat_router._load_session_state("session-a", "user-a")
    assert fallback_restored["task"]["task"] == "persisted screen"
    client_row = next(row for row in merged if row["content"] == "client turn")
    assert client_row["_persisted_chat_row"] is False and "_chat_state_v1" not in client_row
    assert chat_router._load_session_state("session-a", "user-b")["task"] == {}
    assert chat_router._load_session_state("session-b", "user-a")["task"] == {}

