"""Offline regression tests for the 2026-12-21 Artoro restore items."""
import datetime as dt
import uuid
from unittest.mock import patch

from api.agentic_chat import analysis_cache, goals, output_guard, tools_execution
from api import scheduled_automations_worker as worker


# ---------------------------------------------------------------- goals
class _Query:
    """Fake query honoring lte/order/limit so dense-history tests exercise
    the same row selection the database would perform."""

    def __init__(self, sb, table):
        self.sb, self.table = sb, table
        self._lte = []
        self._order = None
        self._limit = None

    def select(self, *a, **k):
        return self

    def eq(self, *a, **k):
        return self

    def lte(self, column, value):
        self._lte.append((column, value))
        return self

    def order(self, column, desc=False):
        self._order = (column, desc)
        return self

    def limit(self, count):
        self._limit = count
        return self

    def insert(self, row):
        self.sb.inserted.append((self.table, row))
        return self

    def update(self, row):
        self.sb.updated.append((self.table, row))
        return self

    def execute(self):
        class R:
            pass
        r = R()
        rows = list(self.sb.data.get(self.table, []))

        def _ts(value):
            parsed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt.timezone.utc)

        for column, value in self._lte:
            rows = [row for row in rows if _ts(row[column]) <= _ts(value)]
        if self._order:
            column, desc = self._order
            rows.sort(key=lambda row: _ts(row[column]), reverse=desc)
        if self._limit is not None:
            rows = rows[: self._limit]
        r.data = rows
        return r


class _FakeSB:
    def __init__(self, data):
        self.data, self.inserted, self.updated = data, [], []

    def from_(self, table):
        return _Query(self, table)


def _goal_sb(observations, cash=1000.0, created_days_ago=30):
    gid = str(uuid.uuid4())
    now = dt.datetime.now(dt.timezone.utc)
    goal = {
        "id": gid, "kind": "portfolio_cash_floor", "title": "كاش",
        "target": 2000.0, "baseline": 0.0,
        "deadline": (now.date() + dt.timedelta(days=30)).isoformat(),
        "status": "active",
        "created_at": (now - dt.timedelta(days=created_days_ago)).isoformat(),
    }
    sb = _FakeSB({
        "user_goals": [goal],
        "profiles": [{"cash_balance": cash}],
        "goal_observations": observations,
    })
    return sb, gid


def _obs(days_ago, pct):
    ts = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days_ago)
    return {"measured_at": ts.isoformat(), "progress_pct": pct}


def test_goal_stalled_detected_with_daily_measurements():
    # Daily measurements: latest is yesterday, but a week ago progress was
    # already 50% and it has not improved since.
    obs = [_obs(d, 50.0) for d in range(1, 10)]
    sb, gid = _goal_sb(obs, cash=1000.0)  # progress = 50%
    res = goals.manage_goal(sb, "u1", "evaluate", goal_id=gid)
    assert res["status"] == "success"
    assert res["progress_7d_ago_pct"] == 50.0
    assert res["progress_delta_7d_pct"] == 0.0
    assert res["review_needed"] is True


def test_goal_reference_found_beyond_60_recent_measurements():
    # More than 60 measurements inside the last week must not hide the
    # >=7-day-old reference row: the newest row at/before the cutoff is
    # the 8-day-old 50% one (not the 14-day-old 10%, and not the 0%
    # creation fallback), so a stalled goal is still flagged.
    obs = [_obs(hours / 24, 50.0) for hours in range(1, 71)]  # 70 rows, <3 days old
    obs += [_obs(8, 50.0), _obs(14, 10.0)]
    sb, gid = _goal_sb(obs, cash=1000.0)  # progress = 50%
    res = goals.manage_goal(sb, "u1", "evaluate", goal_id=gid)
    assert res["status"] == "success"
    assert res["progress_7d_ago_pct"] == 50.0
    assert res["progress_delta_7d_pct"] == 0.0
    assert res["review_needed"] is True


def test_goal_improving_over_7_days_needs_no_review():
    obs = [_obs(1, 45.0), _obs(7, 20.0), _obs(8, 10.0)]
    sb, gid = _goal_sb(obs, cash=1000.0)
    res = goals.manage_goal(sb, "u1", "evaluate", goal_id=gid)
    assert res["progress_7d_ago_pct"] == 20.0
    assert res["progress_delta_7d_pct"] == 30.0
    assert res["review_needed"] is False


def test_goal_no_progress_since_creation_over_a_week():
    sb, gid = _goal_sb([], cash=0.0, created_days_ago=10)
    res = goals.manage_goal(sb, "u1", "evaluate", goal_id=gid)
    assert res["progress_7d_ago_pct"] == 0.0
    assert res["review_needed"] is True


def test_goal_young_goal_not_flagged():
    sb, gid = _goal_sb([_obs(1, 0.0)], cash=0.0, created_days_ago=2)
    res = goals.manage_goal(sb, "u1", "evaluate", goal_id=gid)
    assert res["progress_delta_7d_pct"] is None
    assert res["review_needed"] is False


# ------------------------------------------------------- automation privacy
def test_automation_unverified_recipient_refused():
    def fake_req(path, **kwargs):
        if path.startswith("profiles?"):
            return [{"telegram_chat_id": "111"}]
        return []
    with patch.object(worker, "_supabase_request", side_effect=fake_req):
        assert worker._resolve_user_telegram("u1", "999") == "111"
        assert worker._resolve_user_telegram("u1", "111") == "111"
    with patch.object(worker, "_supabase_request", return_value=[]):
        assert worker._resolve_user_telegram("u1", "999") is None
        assert worker._resolve_user_telegram("", "999") is None


# ------------------------------------------------------------------- cache
def test_tool_cache_refuses_empty_and_incomplete():
    tools_execution._TOOL_CACHE.clear()
    for bad in (None, {}, [], {"status": "error"},
                {"status": "success", "stocks": []},
                {"status": "success", "stocks": [{"symbol": "COMI", "close": None}]},
                {"status": "success", "levels": []},
                {"status": "success", "levels": [{"symbol": "COMI", "status": "missing"}]}):
        tools_execution._set_tool_cached("k", bad)
        assert tools_execution._get_tool_cached("k") is None
    good = {"status": "success", "stocks": [{"symbol": "COMI", "close": 10.0}]}
    tools_execution._set_tool_cached("k", good)
    assert tools_execution._get_tool_cached("k") == good
    tools_execution._TOOL_CACHE.clear()


def test_analysis_cache_refuses_empty_and_error_replies():
    analysis_cache.clear_analysis_cache()
    analysis_cache.set_vip_analysis_cache("vip_stock_COMI", "", market="EGX")
    analysis_cache.set_vip_analysis_cache("vip_stock_COMI", "   ", market="EGX")
    assert analysis_cache.get_vip_analysis_cache("vip_stock_COMI", market="EGX") is None


def test_live_session_bypass_covers_non_egx_markets():
    with patch.object(analysis_cache, "is_market_live_session", return_value=True):
        assert analysis_cache._bypass_stock_answer_cache("vip_stock_2222", "TADAWUL") is True
        assert analysis_cache._bypass_stock_answer_cache("vip_fair_value_2222", "TADAWUL") is True
        assert analysis_cache._bypass_stock_answer_cache("vip_market_summary", "TADAWUL") is False
    with patch.object(analysis_cache, "is_market_live_session", return_value=False):
        assert analysis_cache._bypass_stock_answer_cache("vip_stock_COMI", "EGX") is False


# ------------------------------------------------- support/resistance guard
def test_portfolio_view_levels_without_evidence_not_snapshot():
    payloads = [
        {"operation": "view", "positions": [{"symbol": "COMI"}],
         "totals": {"equity": 1000}},
        {"status": "success", "note": "no levels here"},
    ]
    reply = "دعم COMI عند 50 ومقاومته عند 60."
    res = output_guard.verify_and_guard_reply(reply, payloads)
    assert "لم تُجلب" in res["reply"]
    assert "إجمالي" not in res["reply"]  # not replaced by a portfolio snapshot
    assert "portfolio_levels_without_stock_evidence" in res["warnings"]


def test_portfolio_analysis_with_level_evidence_kept():
    payloads = [
        {"operation": "view", "positions": [{"symbol": "COMI"}]},
        {"status": "success", "levels": [
            {"symbol": "COMI", "support_1": 50.0, "resistance_1": 60.0}]},
    ]
    reply = "تحليل COMI: الدعم 50 والمقاومة 60، والاتجاه صاعد فوق المتوسطات."
    res = output_guard.verify_and_guard_reply(reply, payloads)
    assert "الاتجاه صاعد" in res["reply"]


def test_level_table_cells_corrected_from_tool_data():
    payloads = [{"status": "success", "levels": [
        {"symbol": "COMI", "support_1": 50.0, "resistance_1": 60.0},
        {"symbol": "ETEL", "support_1": 20.0, "resistance_1": 25.0},
    ]}]
    reply = (
        "| السهم | السعر الحالي | الدعم | المقاومة |\n"
        "|---|---|---|---|\n"
        "| COMI | 55 | 40 | 60 |\n"
        "| ETEL | 22 | 20 | 99 |\n"
    )
    res = output_guard.verify_and_guard_reply(reply, payloads)
    assert "| COMI | 55 | 50 | 60 |" in res["reply"]
    assert "| ETEL | 22 | 20 | 25 |" in res["reply"]
    assert any(w.startswith("level_table_corrected:") for w in res["warnings"])
    assert res["block_cache"] is True


# ------------------------------------------------------------ fair value
def test_fair_value_contradiction_detection_and_instruction():
    warnings = ["fair_value_hallucination:COMI:stated=90_actual=50", "other"]
    assert output_guard.fair_value_contradiction_warnings(warnings) == warnings[:1]
    payloads = [{"status": "success", "stocks": [
        {"symbol": "COMI", "close": 60.0, "fair_value": 50.0}]}]
    instruction = output_guard.build_fair_value_rephrase_instruction(warnings, payloads)
    assert "COMI" in instruction and "50" in instruction and "أقل من السعر" in instruction


# ------------------------------------------------------------------ ratios
def test_ratio_provenance_and_basis_check():
    fd = {"peRatio": 10.0, "eps": 2.0, "pbRatio": 2.0,
          "bookValuePerShare": 50.0, "roe": 12.0, "debtToEquity": 0.4}
    clean = tools_execution._extract_rich_fundamentals(fd, close_price=100.0)
    assert clean["ratio_sources"]["pe_ratio"] == "peRatio"
    assert clean["ratio_sources"]["roe_pct"] == "roe"
    notes = " ".join(clean.get("ratio_basis_notes_ar") or [])
    assert "P/E" in notes  # 10 reported vs 100/2=50 implied
    assert "P/B" not in notes  # 2.0 vs 100/50=2 consistent


def test_ratio_basis_quiet_when_consistent():
    fd = {"pe_ratio": 10.0, "eps": 2.0, "pb_ratio": 2.0, "book_value_per_share": 10.0}
    clean = tools_execution._extract_rich_fundamentals(fd, close_price=20.0)
    assert clean["ratio_sources"]["pe_ratio"] == "pe_ratio"
    assert not clean.get("ratio_basis_notes_ar")
