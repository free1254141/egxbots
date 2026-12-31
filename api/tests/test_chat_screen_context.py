import asyncio
import json
from datetime import datetime
from types import SimpleNamespace

import pytest

from api.agentic_chat import session_screen as screen
from api.agentic_chat.task_planning import reconcile_completed_screen, resolve_ongoing_task
from api.agentic_chat.session_memory import sanitize_task


class Query:
    def __init__(self, rows):
        self.rows = rows

    def __getattr__(self, name):
        if name == "execute":
            return lambda: SimpleNamespace(data=self.rows)
        return lambda *args: self

    def range(self, start, end):
        return Query(self.rows[start:end+1])


def test_observed_sessions_skip_empty_dates_not_suspensions():
    rows = [dict(date=day, symbol=s, volume=1, close=1)
            for day in ("2026-12-23", "2026-12-27", "2026-12-28") for s in ("COMI", "ETEL")]
    sb = SimpleNamespace(from_=lambda _: Query(rows))
    expected = ["2026-12-24", "2026-12-27", "2026-12-28"]
    assert screen.observed_sessions(sb, "EGX", expected)[0] == "2026-12-23"
    rows.pop()
    assert not screen.observed_sessions(sb, "EGX", expected)


@pytest.mark.parametrize("direction,expected", [("above", "COMI"), ("below", "ETEL")])
def test_price_only_screen(direction, expected):
    data = {"stocks": [], "stock_prices": []}
    for symbol, last in [("COMI", 12), ("ETEL", 8), ("TMGH", 10), ("EAST", None)]:
        data["stocks"].append(dict(symbol=symbol, exchange="EGX"))
        for day, close in [("2026-12-27", 10), ("2026-12-28", last)]:
            data["stock_prices"].append(dict(symbol=symbol, exchange="EGX", date=day,
                close=close, volume=100, updated_at=day+"T17:00:00Z"))
    sb = SimpleNamespace(from_=lambda name: Query(data[name]))
    result = screen.screen_market_stocks(sb, "EGX", sessions=2, direction=direction,
                                         now=datetime(2026, 12, 28, 20))
    assert [row["symbol"] for row in result["matches"]] == [expected]
    assert result["eligible_missing_history"] == 1
    assert result["incomplete_closes"] == {"EAST": 1}
    assert result["financial_score_min"] is None and result["profitability"] is None
    assert not result["coverage_complete"]
    with pytest.raises(screen.ScreenArgumentError):
        screen.screen_market_stocks(sb, "EGX", direction="sideways")


def test_completed_market_screen_does_not_restore_stale_account():
    prior = {"scope": "portfolio", "portfolio_action": "assess"}
    assert sanitize_task(prior) == prior
    assert reconcile_completed_screen(prior, "best stocks", ["get_technical_scan"]) == {
        "task": "best stocks", "scope": "market"}
    assert reconcile_completed_screen(prior, "own", ["manage_portfolio", "get_technical_scan"]) == prior
    pair = {"scope": "alternatives", "source_symbols": ["COMI", "ETEL"]}
    assert reconcile_completed_screen(pair, "best", ["get_technical_scan"]) == pair


def test_new_company_identity_is_grounded_in_directory():
    hints = [{"name": "قرة", "symbols": ["KORA"]}]

    class Model:
        async def post(self, url, **kwargs):
            assert json.loads(kwargs["json"]["messages"][1]["content"])["current_directory_matches"] == hints
            return self

        def raise_for_status(self):
            pass

        def json(self):
            raw = {"scope": "symbols", "source_symbols": ["CIRA"], "task": "analysis",
                   "topic_changed": True, "user_evidence": "قرة"}
            return {"choices": [{"message": {"content": json.dumps(raw)}}]}

    result, _, ok = asyncio.run(resolve_ongoing_task(Model(), {}, [], "حلل سهم قرة",
                                                     {"scope": "market"}, symbol_hints=hints))
    assert ok and result["source_symbols"] == ["KORA"]


def test_assessment_keeps_risk_facts_without_rotation_plan():
    from api.agentic_chat.pipeline import _assessment_evidence
    view = {"operation": "view", "totals": {"market_value": 100}, "portfolio_rotation_matrix": {"current_cash_pct": 12, "exit_priority_symbols": ["A"]},
            "positions": [{"symbol": "A", "rotation_action": "EXIT_PRIORITY", "weight_pct": 88, "market_value": 95}]}
    filtered = _assessment_evidence(view)
    assert filtered["risk_summary"] == {"current_cash_pct": 12}
    assert filtered["positions"][0]["pct_of_equity_including_cash"] == 88
    assert filtered["positions"][0]["pct_of_stocks_excluding_cash"] == 95
    assert "rotation_action" not in filtered["positions"][0]
    assert "portfolio_rotation_matrix" not in filtered
    assert view["positions"][0]["rotation_action"] == "EXIT_PRIORITY"


def test_export_includes_all_matches_without_expanding_prompt(monkeypatch):
    from api.agentic_chat import pipeline, tools_execution as tools
    rows = [{"symbol": str(i)} for i in range(62)]
    monkeypatch.setattr(tools, "_get_sb", lambda: object())
    monkeypatch.setattr(screen, "screen_market_stocks", lambda *a, **kw: {
        "status": "success", "screen_kind": "moving_average_fundamental_screen",
        "matches": rows, "total_matches": len(rows)})
    result = tools._sync_market_sma_screen({"market": "EGX", "direction": "above", "limit": 20})
    visuals = {}
    pipeline._collect_structured_outputs(result, [], [], visuals)
    assert len(visuals["market_sma_screen"]["matches"]) == 62
    compact = pipeline._strip_ui_only_fields_for_llm(result)
    assert "_ui_matches" not in compact and len(compact["matches"]) == 20


def test_stock_evidence_distinguishes_ema_from_sma():
    from api.agentic_chat.pipeline import _strip_ui_only_fields_for_llm
    payload = {"stocks": [{"symbol": "KORA", "ema_200": 2.711}]}
    evidence = _strip_ui_only_fields_for_llm(payload)
    assert "exponential" in evidence["average_basis"]
    assert "average_basis" not in payload


@pytest.mark.parametrize("raw", [None, {}, {"scope": "portfolio"}, {"portfolio_action": "assess"},
                                 {"portfolio_action": "allocate", "user_evidence": "دور محفظتي"}])
def test_rotation_does_not_carry_over_to_analysis(raw):
    from api.agentic_chat.task_planning import _resolve_task_update
    from api.agentic_chat.pipeline import _allows_rotation
    prior = {"scope": "portfolio", "task": "دور محفظتي", "portfolio_action": "allocate"}
    task, accepted = _resolve_task_update(raw, prior, "حلل محفظتي")
    assert not _allows_rotation(task, accepted)
    assert prior["portfolio_action"] == "allocate"


def test_explicit_cold_rotation_and_confirmed_change():
    from api.agentic_chat.task_planning import _resolve_task_update
    from api.agentic_chat.pipeline import _allows_rotation, _saved_rotation_call
    raw = {"scope": "portfolio", "task": "تدوير", "topic_changed": True,
           "portfolio_action": "allocate", "user_evidence": "دور محفظتي"}
    task, accepted = _resolve_task_update(raw, None, "دور محفظتي")
    assert _allows_rotation(task, accepted)
    assert not _allows_rotation(task, False)
    assert not _allows_rotation(dict(task, clarification_needed=True), True)
    update = {"portfolio_action": "allocate", "user_evidence": "سيب كاش 20%"}
    assert _allows_rotation(*_resolve_task_update(update, task, "سيب كاش 20%"))
    assert _saved_rotation_call("optimize_portfolio", {})
    assert _saved_rotation_call("optimize_portfolio", {"symbols": [" "]})
    assert _saved_rotation_call("optimize_portfolio", {"symbols": ["ABUK"], "use_my_portfolio": True})
    assert not _saved_rotation_call("optimize_portfolio", {"symbols": ["ABUK"], "capital": 5000})
