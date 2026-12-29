"""Offline regressions for the sizing quote and generated subtotal contracts."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from api import trap_detector
from api.agentic_chat import tools_execution as tools
from api.agentic_chat.output_guard import _fix_quantity_price_table_subtotals


class QuoteDB:
    def __init__(self, row):
        self.row = row
        self.calls = []

    def from_(self, table):
        self.calls.append(("from", table))
        return self

    def __getattr__(self, name):
        def call(*args, **_):
            self.calls.append((name, *args))
            return self
        return call

    def execute(self):
        return SimpleNamespace(data=[self.row] if self.row else [])


class PositionSizingPriceProvenance(TestCase):
    def setUp(self):
        self.primary = self.enterContext(patch.object(tools, "_get_sb", return_value=QuoteDB({"close": 10})))
        self.by_market = self.enterContext(patch.object(tools, "_get_sb_for_market"))
        self.completed = self.enterContext(patch.object(trap_detector, "last_completed_session", return_value="2026-12-28"))

    def size(self, row, market="EGX", symbol="COMI"):
        db = QuoteDB(row)
        self.by_market.return_value = db
        with patch.object(tools, "_resolve_symbol_and_market", return_value=(symbol, market)):
            return tools._sync_calculate_position(symbol, cash=1000), db

    def test_dated_market_quote_is_not_a_live_price(self):
        out, db = self.size({"symbol": "2222", "date": "2026-12-28", "close": 10}, "TADAWUL", "2222")
        self.by_market.assert_called_once_with("TADAWUL")
        self.primary.assert_not_called()
        self.assertIn(("from", "stock_prices"), db.calls)
        self.assertIn(("eq", "exchange", "TADAWUL"), db.calls)
        self.assertIn(("eq", "date", "2026-12-28"), db.calls)
        self.assertEqual(out["mode"], "position_sizing")
        self.assertEqual(out["price_as_of"], "2026-12-28")
        self.assertEqual(out["price_source"], "stored_daily_price")
        self.assertEqual(out["quantity"], 99)
        self.assertEqual(out["fee_rate_pct"], 0.155)
        self.assertEqual(out["total_cost"], 991.53)
        self.assertEqual(out["remaining_cash"], 8.47)
        self.assertIn("ليس سعرًا لحظيًا", out["message"])

    def test_stale_undated_wrong_symbol_and_invalid_close_do_not_size(self):
        for row in (
            {"symbol": "COMI", "date": "2026-12-27", "close": 10},
            {"symbol": "COMI", "close": 10},
            {"symbol": "OTHER", "date": "2026-12-28", "close": 10},
            {"symbol": "COMI", "date": "2026-12-29", "close": 10},
            {"symbol": "COMI", "date": "2026-12-28", "close": True},
            {"symbol": "COMI", "date": "2026-12-28", "close": float("nan")},
            None,
        ):
            with self.subTest(row=row):
                self.assertEqual(self.size(row)[0]["status"], "error")

    def test_other_market_reference_excludes_current_incomplete_day(self):
        self.completed.return_value = None
        with patch.object(tools, "get_exchange_session_state", return_value={
            "today_str": "2026-12-28", "progress_u": 0.25,
        }):
            rejected, db = self.size({"symbol": "ADIB", "date": "2026-12-28", "close": 10}, "ADX", "ADIB")
            self.assertEqual(rejected["status"], "error")
            self.assertIn(("lt", "date", "2026-12-28"), db.calls)
            accepted, _ = self.size({"symbol": "ADIB", "date": "2026-12-25", "close": 10}, "ADX", "ADIB")
        self.assertEqual((accepted["price_as_of"], accepted["price_source"]), ("2026-12-25", "stored_daily_price"))
        self.assertIn("ليس سعرًا لحظيًا", accepted["message"])

    def test_explicit_input_is_not_silently_replaced_with_db_quote(self):
        with patch.object(tools, "_resolve_symbol_and_market", return_value=("COMI", "EGX")):
            for price in (False, True, "", 0, -1, float("inf"), float("nan")):
                with self.subTest(price=price):
                    self.assertEqual(tools._sync_calculate_position("COMI", cash=1000, price=price)["status"], "error")
            quote = tools._sync_calculate_position("COMI", cash=5509.9, price=55)
        self.by_market.assert_not_called()
        self.primary.assert_not_called()
        self.assertEqual((quote["price_source"], quote["price_as_of"]), ("provided_input", None))
        self.assertEqual((quote["quantity"], quote["total_cost"], quote["remaining_cash"]), (100, 5509.9, 0.0))


class PortfolioSubtotalGuard(TestCase):
    def test_only_complete_finite_numeric_table_can_update_amount(self):
        heading = "### تخفيف التركّز (بيع كامل — 13,808.15 ج.م)"
        table = "| السهم | الكمية | السعر |\n|---|---|---|\n| EFIC | 226 | 146.00 |\n"
        for row in ("| CERA | 9,523 | غير متاح |", "| CERA | 9523 | NaN |",
                    "| CERA | 9523 | Infinity |", "| CERA | 9,523 |", "| CERA | -1 | 4 |"):
            with self.subTest(row=row):
                reply = heading + "\n" + table + row
                self.assertEqual(_fix_quantity_price_table_subtotals(reply), (reply, False))
        out, changed = _fix_quantity_price_table_subtotals(heading + "\n" + table + "| CERA | 9,523 | 0.929 |")
        self.assertTrue(changed)
        self.assertIn("41,842.87 ج.م", out)
