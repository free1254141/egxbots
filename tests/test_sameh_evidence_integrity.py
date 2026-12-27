"""Offline regression: no DB/network/LLM imports or writes."""
import importlib.util
from pathlib import Path
import socket
import unittest
from unittest.mock import patch
ROOT = Path(__file__).resolve().parents[1] / "api" / "agentic_chat"
def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

class SamehEvidence(unittest.TestCase):
    def setUp(self):
        self.network = patch.object(socket.socket, "connect", side_effect=AssertionError("network denied"))
        self.network.start()
        self.addCleanup(self.network.stop)
        self.guard = _load("output_guard")
        self.prefs = _load("user_preferences")
        self.image = _load("image_portfolio_evidence")

    def test_negated_and_explicit_preference(self):
        for rule in ("مش لازم أسهم الشريعة", "أسهم شرعية فقط", "أنا مش رابط نفسي بأسهم الشريعه"):
            self.assertEqual(self.prefs.apply_user_rules_to_tool_args("get_technical_scan", {"sharia_only": False}, rule), {"sharia_only": False})
            self.assertEqual(self.prefs.apply_user_rules_to_tool_args("get_technical_scan", {}, rule), {})
            self.assertEqual(self.prefs.apply_user_rules_to_tool_args("get_technical_scan", {"sharia_only": True}, rule), {"sharia_only": True})

    def draft_plan(self):
        rows = []
        for sym, qty, px in (("BONY",11469,4.10),("TAQA",3505,13.24),("MASR",6520,6.14)):
            value = round(qty * px, 2)
            rows.append(dict(symbol=sym, currentShares=0,targetShares=qty,deltaShares=qty,
                         currentWeightPct=0,actualWeightPct=value/133927*100,price=px,tradeValue=value,action="BUY"))
        return dict(portfolioRotation=False,capitalMode="independent",status="success",currency="ج.م",exchange="EGX",
                    priceSnapshotComplete=True,priceAsOf="2026-12-27",startingCash=133927,beforeHoldingsValue=0,
                    optimization=dict(tradeSummary=dict(totalSellValue=0,totalBuyValue=133461.90),
                        allocations=rows,investedAmount=133461.90,leftoverCash=465.10,estimatedFees=240.63,cashAfterFees=224.47,
                        constraints=dict(minCashPct=0)))

    def test_mixed_price_synthesis_replaced(self):
        event = self.draft_plan()
        response = self.guard.verify_and_guard_reply("توزيع الكاش 3.10 وشراء 11,469 سهم بقيمة 46,794", [event])
        self.assertIn("47,022.90",response["reply"])
        self.assertIn("46,406.20",response["reply"])
        self.assertIn("40,032.80",response["reply"])
        self.assertIn("224.47",response["reply"])
        self.assertNotIn("46,794",response["reply"])
        self.assertNotIn("3.10",response["reply"])
        self.assertIn("2026-12-27",response["reply"])
        self.assertIn("لم تُنفّذ",response["reply"])
        self.assertTrue(response["block_cache"])

    def test_market_and_session_provenance(self):
        event = self.draft_plan()
        stock = {"symbol":"BONY","exchange":"EGX","close":4.10,"date":"2026-12-27",
                  "technical_date":"2026-12-27","live_quote_available":False,"change_pct":4.33,
                  "rsi_14":47.9,"r_vol":2.54,"ema_50":3.9,"ema_200":4.5}
        valid = self.guard.verify_and_guard_reply("plan",[{"stocks":[stock]},event])["reply"]
        self.assertIn("+4.33%",valid)
        self.assertIn("RSI 47.9",valid)
        self.assertIn("فوق EMA50",valid)
        for overrides in ({"exchange":"DFM"},{"date":"2026-12-24"},
                          {"live_quote_available":True},{"provider_change_mismatch":True},
                          {"change_pct_rankable":False}):
            bad = self.guard.verify_and_guard_reply("plan",[{"stocks":[dict(stock,**overrides)]},event])["reply"]
            self.assertNotIn("+4.33%",bad)

    def test_qualitative_context_preserved_without_competing_numbers(self):
        event = self.draft_plan()
        draft = "[[ALLOCATION_CONTEXT]]تنويع القطاعات يقلل الاعتماد على الكيماويات، لكن لا يضمن تعويض الخسارة.[[/ALLOCATION_CONTEXT]]"
        out = self.guard.verify_and_guard_reply(draft,[event])["reply"]
        self.assertIn("تنويع القطاعات يقلل الاعتماد على الكيماويات",out)
        self.assertIn("224.47",out)
        unsafe = "[[ALLOCATION_CONTEXT]]الكاش 3.10.[[/ALLOCATION_CONTEXT]]"
        out = self.guard.verify_and_guard_reply(unsafe,[event])["reply"]
        self.assertNotIn("3.10",out)

    def test_exact_capital_variant(self):
        event = self.draft_plan()
        event["startingCash"] = 133927.32
        event["optimization"]["leftoverCash"] = 465.42
        event["optimization"]["cashAfterFees"] = 224.79
        out = self.guard.verify_and_guard_reply("3.10", [event])["reply"]
        self.assertIn("224.79",out)

    def test_bad_ledger_fails_closed(self):
        event = self.draft_plan()
        event["optimization"]["allocations"][0]["tradeValue"] = 46794
        out = self.guard.verify_and_guard_reply("buy now", [event])["reply"]
        self.assertIn("لم تجتز", out)
        self.assertNotIn("buy now",out)

    def test_missing_snapshot_date_fails_closed(self):
        event = self.draft_plan()
        event["priceAsOf"] = None
        out = self.guard.verify_and_guard_reply("buy now", [event])["reply"]
        self.assertIn("تاريخ جلسة",out)

    def test_loss_concentration(self):
        evidence = self.image.build_portfolio_image_evidence({"image_type":"portfolio","symbols":[
            {"symbol":"EGCH","currency":"EGP","visible_values":{"profit_loss":-37598.34}},
            {"symbol":"MICH","currency":"EGP","visible_values":{"profit_loss":-10650.38}}]},"EGX")
        shares = evidence["calculations"]["loss_share_pct_by_symbol"]
        self.assertEqual(shares,{"EGCH":"77.93","MICH":"22.07"})
        self.assertIn("EGCH: 77.93%",self.image.format_portfolio_image_evidence(evidence))
        self.assertIn("EGCH: 77.93%",self.image.ground_portfolio_image_reply("تحليل",evidence,current_image=True))

    def test_mixed_currency_does_not_aggregate(self):
        evidence = self.image.build_portfolio_image_evidence({"image_type":"portfolio","symbols":[
            {"symbol":"A","currency":"EGP","visible_values":{"profit_loss":-10}},
            {"symbol":"B","currency":"USD","visible_values":{"profit_loss":-2}}]},"EGX")
        self.assertIsNone(evidence["calculations"]["loss_share_pct_by_symbol"])

    def test_reviewer_receives_daily_returns(self):
        source=(ROOT/"pipeline.py").read_text()
        self.assertIn('"quote_observed_session", "change_pct", "ema_50"',source)
        self.assertIn("A positive dated reference return does not establish a longer upward trend",source)

if __name__ == "__main__":
    unittest.main()

def test_verified_cash_equation_and_direct_nonnumeric_correction():
    from api.agentic_chat import output_guard
    event = SamehEvidence().draft_plan()
    out = output_guard.verify_and_guard_reply(
        "[[ALLOCATION_CONTEXT]]الرقم المذكور غير صحيح؛ راجعت مجاميع الصفوف وخصمت العمولة. إليك المطابقة الحسابية.[[/ALLOCATION_CONTEXT]]",
        [event],
    )["reply"]
    assert "الرقم المذكور غير صحيح" in out
    assert "133,927.00 + 0.00 − 133,461.90 − 240.63 = 224.47" in out
    assert "لم تُنفّذ" in out
