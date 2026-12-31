from unittest import TestCase

from api.fair_value_engine import compute_unified_fair_value


class TestFairValueBoundExplanations(TestCase):
    def test_reported_bounds_match_the_numeric_adjustment(self):
        # Synthetic inputs reproduce the SIPC and AMES floor examples, then
        # exercise all branches through the same engine used by the API/chat.
        cases = [
            ("sipc-distressed-floor", {"symbol": "SIPC", "close": 4.29, "fund_data": {"eps":-1,"bookValuePerShare":0.43}},
             "pb_distressed", 0.51, 0.34, "الحد الأدنى للنموذج (12% من السعر المرجعي)"),
            ("ames-graham-floor", {"symbol": "AMES", "close": 32.67, "fund_data": {"eps":0.445,"bookValuePerShare":1.065}, "sector_median_pb": 2.25},
             "graham_fundamental", 3.92, 3.26, "الحد الأدنى للنموذج (12% من السعر المرجعي)"),
            ("graham-cap", {"symbol": "TESTCAP", "close": 10, "fund_data": {"eps":3,"bookValuePerShare":8}},
             "graham_fundamental", 16.5, 22.34, "السقف التحفظي (65% فوق السعر المرجعي)"),
            ("financial-floor", {"symbol": "TESTFIN", "close": 100, "fund_data": {"eps":0.2,"bookValuePerShare":1,"sector":"بنوك"}},
             "graham_fundamental", 12, 2, "الحد الأدنى للنموذج (12% من السعر المرجعي)"),
            ("tech-floor", {"symbol": "TESTTECH", "close": 100, "fund_data": {"eps":0.2,"bookValuePerShare":1,"sector":"تكنولوجيا"}},
             "graham_fundamental", 12, 2, "الحد الأدنى للنموذج (12% من السعر المرجعي)"),
            ("pe-one-cent-floor", {"symbol": "TESTPE", "close": 10, "fund_data": {"eps":0.119}},
             "pe_multiple", 1.2, 1.19, "الحد الأدنى للنموذج (12% من السعر المرجعي)"),
            ("pe-equal-rounded", {"symbol": "TESTPE", "close": 10, "fund_data": {"eps":0.1197}},
             "pe_multiple", 1.2, 1.2, None),
            ("pb-floor", {"symbol": "TESTPB", "close": 10, "fund_data": {"bookValuePerShare":0.4}},
             "pb_multiple", 1.2, 0.8, "الحد الأدنى للنموذج (12% من السعر المرجعي)"),
            ("distressed-90-cap", {"symbol": "TESTPB", "close": 10, "fund_data": {"eps":-1,"bookValuePerShare":20,"roe":-6}},
             "pb_distressed", 9, 15, "سقف خصم الخسائر (90% من السعر المرجعي)"),
            ("distressed-95-cap", {"symbol": "TESTPB", "close": 10, "fund_data": {"eps":-1,"bookValuePerShare":20}},
             "pb_distressed", 9.5, 16, "سقف خصم الخسائر (95% من السعر المرجعي)"),
            ("distressed-in-band", {"symbol": "TESTPB", "close": 10, "fund_data": {"eps":-1,"bookValuePerShare":6}},
             "pb_distressed", 4.8, 4.8, None),
            ("distressed-quant-floor", {"symbol": "TESTQ", "close": 10, "fund_data": {"eps":-1}, "ind": {"ema_200":2,"vwap_20":2}},
             "pb_distressed", 4.5, 2, "الحد الأدنى للنموذج (45% من السعر المرجعي)"),
            ("distressed-quant-cap", {"symbol": "TESTQ", "close": 10, "fund_data": {"eps":-1}, "ind": {"ema_200":11,"vwap_20":11}},
             "pb_distressed", 8.5, 11, "سقف خصم الخسائر (85% من السعر المرجعي)"),
            ("quant-floor", {"symbol": "TESTQ", "close": 10, "fund_data": {}, "ind": {"ema_200":2,"vwap_20":2}},
             "quant_vwap", 6, 2, "الحد الأدنى للنموذج (60% من السعر المرجعي)"),
            ("quant-cap", {"symbol": "TESTQ", "close": 10, "fund_data": {}, "ind": {"ema_200":20,"vwap_20":20}},
             "quant_vwap", 15, 20, "السقف الكمي (150% من السعر المرجعي)"),
            ("quant-in-band", {"symbol": "TESTQ", "close": 10, "fund_data": {}, "ind": {"ema_200":11,"vwap_20":6}},
             "quant_vwap", 9, 9, None),
        ]
        for case, args, model, expected, raw, bound in cases:
            with self.subTest(case=case):
                args.setdefault("sector_median_pb", 2)
                result = compute_unified_fair_value(**args, sector_median_pe=10)
                self.assertEqual(result["modelType"], model)
                self.assertEqual(result["fairValue"], expected)
                equation = result["formulaSubstitutionAr"]
                final_step = result["formulaStepsAr"][-1]
                if bound is None:
                    self.assertNotIn("->", equation)
                    self.assertNotIn("->", final_step)
                else:
                    self.assertIn(f"= {float(raw)} -> {bound}", equation)
                    self.assertIn(bound, final_step)
                self.assertIn(f"= {float(expected)} ج.م", equation)
                self.assertIn(f"= {float(expected)} ج.م", final_step)
