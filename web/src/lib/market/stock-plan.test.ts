import { computeStockPlan } from "./stock-plan";

describe("computeStockPlan", () => {
  it("builds ordered indicative levels for any stock", () => {
    const plan = computeStockPlan({
      close: 0.289,
      score: 72,
      pivot: { P: 0.29, R1: 0.305, R2: 0.32, S1: 0.275, S2: 0.26 },
      fairValue: 0.348,
      avgRangePct: 3,
    });
    expect(plan).not.toBeNull();
    expect(plan!.strength).toBe("buy");
    expect(plan!.confidencePct).toBe(72);
    expect(plan!.stopLoss).toBeLessThan(plan!.entryLow);
    expect(plan!.entryLow).toBeLessThanOrEqual(plan!.bestBuy);
    expect(plan!.bestBuy).toBeLessThan(plan!.target1);
    expect(plan!.target1).toBeLessThan(plan!.target2);
    expect(plan!.fromActiveSignal).toBe(false);
  });

  it("works without pivot or fair value", () => {
    const plan = computeStockPlan({ close: 100, score: 82 });
    expect(plan!.strength).toBe("strong_buy");
    expect(plan!.target1).toBeGreaterThan(100);
    expect(plan!.stopLoss).toBeLessThan(plan!.bestBuy);
  });

  it("active signal levels win over indicative ones", () => {
    const plan = computeStockPlan({
      close: 100,
      score: 70,
      activeSignal: { entryPrice: 98, targetPrice: 115, stopLoss: 92 },
    });
    expect(plan!.fromActiveSignal).toBe(true);
    expect(plan!.bestBuy).toBe(98);
    expect(plan!.target1).toBe(115);
    expect(plan!.stopLoss).toBe(92);
    expect(plan!.target2).toBeGreaterThan(115);
  });

  it("returns null without a valid close", () => {
    expect(computeStockPlan({ close: 0, score: 50 })).toBeNull();
  });
});
