"""Offline goal math and account boundary tests."""
import unittest
import importlib.util
from pathlib import Path
from datetime import date, timedelta

spec = importlib.util.spec_from_file_location("isolated_goal_engine", Path(__file__).resolve().parents[1] / "agentic_chat" / "goals.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
_progress, manage_goal = module._progress, module.manage_goal


class GoalEngineTests(unittest.TestCase):
    def test_position_reduction(self):
        self.assertEqual(_progress("portfolio_position_count", 12, 5, 9), 42.86)
        self.assertEqual(_progress("portfolio_position_count", 12, 5, 5), 100)
        self.assertEqual(_progress("portfolio_position_count", 12, 5, 13), 0)

    def test_cash_growth(self):
        self.assertEqual(_progress("portfolio_cash_floor", 100, 200, 150), 50)
        self.assertEqual(_progress("portfolio_cash_floor", 100, 200, 200), 100)

    def test_anonymous_user_cannot_touch_goals(self):
        self.assertEqual(manage_goal(None, None, "list")["status"], "error")

    def test_owner_goal_creation_and_evaluation(self):
        positions = [{"symbol": str(i), "quantity": 1, "user_id": "user-a", "status": "open"} for i in range(12)]
        goals = []
        observations = []
        plans = []

        class Query:
            def __init__(self, table):
                self.table = table
                self.filters = []
                self.payload = None
                self.action = "select"

            def select(self, *args): return self
            def eq(self, key, value): self.filters.append((key, value)); return self
            def lte(self, key, value): return self
            def limit(self, limit): return self
            def order(self, *args, **kwargs): return self
            def insert(self, payload): self.payload = payload; self.action = "insert"; return self
            def update(self, payload): self.payload = payload; self.action = "update"; return self

            def execute(self):
                rows = {"positions": positions, "user_goals": goals,
                        "goal_observations": observations, "goal_plans": plans}.get(self.table, [])
                if self.action == "insert":
                    row = dict(self.payload)
                    if self.table == "user_goals":
                        row.update(id="00000000-0000-0000-0000-000000000001", status="active")
                    rows.append(row)
                    return type("Response", (), {"data": [row]})()
                matching = [row for row in rows if all(row.get(k) == v for k, v in self.filters)]
                if self.action == "update":
                    for row in matching: row.update(self.payload)
                return type("Response", (), {"data": matching})()

        class Database:
            def from_(self, table): return Query(table)

        db = Database()
        due = (date.today() + timedelta(days=30)).isoformat()
        created = manage_goal(db, "user-a", "create", kind="portfolio_position_count",
                              title="تقليل عدد الأسهم", target=5, deadline=due)
        self.assertEqual(created["status"], "success")
        self.assertEqual(created["goal"]["baseline"], 12)
        self.assertEqual(manage_goal(db, "user-b", "evaluate", goal_id=goals[0]["id"])["status"], "error")
        del positions[9:]
        result = manage_goal(db, "user-a", "evaluate", goal_id=goals[0]["id"])
        self.assertEqual(result["progress_pct"], 42.86)
        self.assertEqual(len(observations), 1)
        listed = manage_goal(db, "user-a", "list")
        self.assertEqual(listed["goals"][0]["progress_pct"], 42.86)
        self.assertEqual(len(observations), 1)
        changed = manage_goal(db, "user-a", "replan", goal_id=goals[0]["id"],
                              plan_summary="مراجعة التركّز أسبوعيًا دون تنفيذ تداول", reason="التقدم أبطأ من المتوقع")
        self.assertEqual(changed["status"], "success")
        self.assertEqual(len(manage_goal(db, "user-a", "history", goal_id=goals[0]["id"])["plans"]), 1)


if __name__ == "__main__":
    unittest.main()
