import { computeSingleStockFairValue } from "./fair-value";

type Input = Parameters<typeof computeSingleStockFairValue>[0];
type Case = {
  name: string;
  input: Input;
  model: string;
  approved: number;
  raw: number;
  bound: string | null;
};

// Replay the same branches and numerical expectations as test_fair_value_bounds.py.
const cases: Case[] = [
  { name: "sipc-distressed-floor", input: { symbol: "SIPC", close: 4.29, fundData: {"eps":-1,"bookValuePerShare":0.43} },
    model: "pb_distressed", approved: 0.51, raw: 0.34, bound: "الحد الأدنى للنموذج (12% من السعر المرجعي)" },
  { name: "ames-graham-floor", input: { symbol: "AMES", close: 32.67, fundData: {"eps":0.445,"bookValuePerShare":1.065}, sectorMedianPb: 2.25 },
    model: "graham_fundamental", approved: 3.92, raw: 3.26, bound: "الحد الأدنى للنموذج (12% من السعر المرجعي)" },
  { name: "graham-cap", input: { symbol: "TESTCAP", close: 10, fundData: {"eps":3,"bookValuePerShare":8} },
    model: "graham_fundamental", approved: 16.5, raw: 22.34, bound: "السقف التحفظي (65% فوق السعر المرجعي)" },
  { name: "financial-floor", input: { symbol: "TESTFIN", close: 100, fundData: {"eps":0.2,"bookValuePerShare":1,"sector":"بنوك"} },
    model: "graham_fundamental", approved: 12, raw: 2, bound: "الحد الأدنى للنموذج (12% من السعر المرجعي)" },
  { name: "tech-floor", input: { symbol: "TESTTECH", close: 100, fundData: {"eps":0.2,"bookValuePerShare":1,"sector":"تكنولوجيا"} },
    model: "graham_fundamental", approved: 12, raw: 2, bound: "الحد الأدنى للنموذج (12% من السعر المرجعي)" },
  { name: "pe-one-cent-floor", input: { symbol: "TESTPE", close: 10, fundData: {"eps":0.119} },
    model: "pe_multiple", approved: 1.2, raw: 1.19, bound: "الحد الأدنى للنموذج (12% من السعر المرجعي)" },
  { name: "pe-equal-rounded", input: { symbol: "TESTPE", close: 10, fundData: {"eps":0.1197} },
    model: "pe_multiple", approved: 1.2, raw: 1.2, bound: null },
  { name: "pb-floor", input: { symbol: "TESTPB", close: 10, fundData: {"bookValuePerShare":0.4} },
    model: "pb_multiple", approved: 1.2, raw: 0.8, bound: "الحد الأدنى للنموذج (12% من السعر المرجعي)" },
  { name: "distressed-90-cap", input: { symbol: "TESTPB", close: 10, fundData: {"eps":-1,"bookValuePerShare":20,"roe":-6} },
    model: "pb_distressed", approved: 9, raw: 15, bound: "سقف خصم الخسائر (90% من السعر المرجعي)" },
  { name: "distressed-95-cap", input: { symbol: "TESTPB", close: 10, fundData: {"eps":-1,"bookValuePerShare":20} },
    model: "pb_distressed", approved: 9.5, raw: 16, bound: "سقف خصم الخسائر (95% من السعر المرجعي)" },
  { name: "distressed-in-band", input: { symbol: "TESTPB", close: 10, fundData: {"eps":-1,"bookValuePerShare":6} },
    model: "pb_distressed", approved: 4.8, raw: 4.8, bound: null },
  { name: "distressed-quant-floor", input: { symbol: "TESTQ", close: 10, fundData: {"eps":-1}, latestTech: {"ema_200":2,"vwap_20":2} },
    model: "pb_distressed", approved: 4.5, raw: 2, bound: "الحد الأدنى للنموذج (45% من السعر المرجعي)" },
  { name: "distressed-quant-cap", input: { symbol: "TESTQ", close: 10, fundData: {"eps":-1}, latestTech: {"ema_200":11,"vwap_20":11} },
    model: "pb_distressed", approved: 8.5, raw: 11, bound: "سقف خصم الخسائر (85% من السعر المرجعي)" },
  { name: "quant-floor", input: { symbol: "TESTQ", close: 10, fundData: {}, latestTech: {"ema_200":2,"vwap_20":2} },
    model: "quant_vwap", approved: 6, raw: 2, bound: "الحد الأدنى للنموذج (60% من السعر المرجعي)" },
  { name: "quant-cap", input: { symbol: "TESTQ", close: 10, fundData: {}, latestTech: {"ema_200":20,"vwap_20":20} },
    model: "quant_vwap", approved: 15, raw: 20, bound: "السقف الكمي (150% من السعر المرجعي)" },
  { name: "quant-in-band", input: { symbol: "TESTQ", close: 10, fundData: {}, latestTech: {"ema_200":11,"vwap_20":6} },
    model: "quant_vwap", approved: 9, raw: 9, bound: null },
];

it.each(cases)("explains the valuation bound ($name)", ({ input, model, approved, raw, bound }) => {
  const result = computeSingleStockFairValue({ sectorMedianPe: 10, sectorMedianPb: 2, ...input });
  expect(result).toMatchObject({ modelType: model, fairValue: approved });
  const substitution = result.formulaSubstitutionAr;
  const finalStep = result.formulaStepsAr[result.formulaStepsAr.length - 1];
  expect(substitution).toContain(`= ${approved} ج.م`);
  expect(finalStep).toContain(`= ${approved} ج.م`);
  if (bound === null) {
    expect(substitution).not.toContain("->");
    expect(finalStep).not.toContain("->");
  } else {
    expect(substitution).toContain(`= ${raw} -> ${bound}`);
    expect(finalStep).toContain(bound);
  }
});
