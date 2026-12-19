import { computeSingleStockFairValue, computeFairValueReport } from "./fair-value";

it("does not manufacture EPS and book value from today's price and stale ratios", () => {
  const priced = computeSingleStockFairValue({
    symbol: "NIPH", close: 212.61, fundData: { peRatio: 10, pbRatio: 3 },
    latestTech: { date: "2026-12-17", ema_200: 200, vwap_20: 195 },
  });
  expect(priced).toMatchObject({
    eps: null, bvps: null, status: "unrated", valuation_quality: "technical_only",
    price_session_date: "2026-12-17",
  });
  const report = computeFairValueReport([], [{ symbol: "NIPH", close: 212.61, date: "2026-12-17" }], "egx");
  expect(report.summary.fairCount).toBe(0);
  expect(report.summary.fundamentalCoverageCount).toBe(0);
  expect(report.stocks[0].valuation_quality).toBe("unavailable");
});

it("replays the NIPH weighted estimate and keeps the two dates separate", () => {
  const value = computeSingleStockFairValue({
    symbol: "NIPH", close: 212.61, fundRow: { updated_at: "2026-11-20T12:00:00+02:00",
      data: { eps: 6.2253, bookValuePerShare: 22.0712 } },
    latestTech: { date: "2026-12-17" }, sectorMedianPe: 13.05, sectorMedianPb: 2.6,
  });
  expect(value).toMatchObject({
    fairValue: 61.54, price_session_date: "2026-12-17",
    fundamentals_updated_at: "2026-11-20T12:00:00+02:00", valuation_quality: "fundamental",
  });
  expect(value.formulaSubstitutionAr).toContain("0.35");
});
