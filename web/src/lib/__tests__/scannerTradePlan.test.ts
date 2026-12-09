import {
  calculateScannerTradePlan,
  SCANNER_PROFILES,
  formatTelegramTradePlanSnippet,
  deriveTrackedSignalsFromHistory
} from "../scannerTradePlan";

describe("scannerTradePlan utility", () => {
  it("matches the Python engine targets and stops for Volume Surge", () => {
    const entry = 100.0;
    const plan = calculateScannerTradePlan(entry, "volume_surge");

    expect(plan.entryPrice).toBe(100.0);
    expect(plan.target1).toBe(104.5); // +4.5%
    expect(plan.target1Pct).toBe(4.5);
    expect(plan.target2).toBe(107.5); // +7.5%
    expect(plan.target2Pct).toBe(7.5);
    expect(plan.stopLoss).toBe(97.0); // -3.0%
    expect(plan.stopLossPct).toBe(3.0);
    expect(plan.riskRewardRatio).toBeCloseTo(1.5, 2);
    expect(plan.maxHoldingSessions).toBe(4);
    expect(plan.maxEntryPrice).toBe(100.5); // +0.5% keeps the R:R intact
    expect(plan.maxEntryPct).toBe(0.5);
    expect(plan.recommendationTextAr).toContain("دخول عند 100.00 ج.م");
    expect(plan.recommendationTextAr).toContain("أقصى 100.50");
  });

  it("matches the Python engine for Technical Breakouts", () => {
    const entry = 13.15;
    const plan = calculateScannerTradePlan(entry, "breakout");

    expect(plan.target1).toBe(Number((13.15 * 1.06).toFixed(2))); // +6.0%
    expect(plan.stopLoss).toBe(Number((13.15 * 0.965).toFixed(2))); // -3.5%
    expect(plan.riskRewardRatio).toBeCloseTo(1.71, 1);
  });

  it("matches the Python engine for RSI Oversold", () => {
    const entry = 5.25;
    const plan = calculateScannerTradePlan(entry, "rsi_oversold");

    expect(plan.target1).toBe(Number((5.25 * 1.04).toFixed(2))); // +4.0%
    expect(plan.stopLoss).toBe(Number((5.25 * 0.972).toFixed(2))); // -2.8%
    expect(plan.maxHoldingSessions).toBe(3);
  });

  it("keeps the three profiles aligned with api/scanner_alerts_engine.py", () => {
    expect(SCANNER_PROFILES.volume_surge).toMatchObject({ t1Pct: 4.5, t2Pct: 7.5, slPct: 3.0, maxSessions: 4 });
    expect(SCANNER_PROFILES.breakout).toMatchObject({ t1Pct: 6.0, t2Pct: 9.5, slPct: 3.5, maxSessions: 5 });
    expect(SCANNER_PROFILES.rsi_oversold).toMatchObject({ t1Pct: 4.0, t2Pct: 6.5, slPct: 2.8, maxSessions: 3 });
  });

  it("formats clean telegram snippet", () => {
    const snippet = formatTelegramTradePlanSnippet(20.0, "volume_surge");
    expect(snippet).toContain("🎯 <b>الهدف 1:</b> 20.90 ج.م (+4.5%)");
    expect(snippet).toContain("🛑 <b>الوقف:</b> 19.40 ج.م (-3.0%)");
  });

  it("keeps today's signals active and never invents exits for older scans", () => {
    const todayScan = {
      timestamp: "2026-10-19T13:45:00.000Z",
      stage_results: {
        volume_surge: [{ symbol: "MOIL", close: 0.67, change_pct: 1.51 }],
        breakout: [{ symbol: "NIPH", close: 296.0, change_pct: 17.58 }],
        rsi_oversold: [{ symbol: "TYCN", close: 10.84, change_pct: 2.65 }],
      },
    };
    const olderScan = {
      timestamp: "2026-10-15T10:15:00.000Z",
      stage_results: {
        volume_surge: [{ symbol: "POUL", close: 10.3, change_pct: 5.1 }],
        breakout: [],
        rsi_oversold: [],
      },
    };

    const derived = deriveTrackedSignalsFromHistory([olderScan], todayScan);

    // Today: everything is still in progress, nothing is a win yet.
    expect(derived.activeSignals.map((s) => s.symbol).sort()).toEqual(["MOIL", "NIPH", "TYCN"]);
    expect(derived.kpis.total_active).toBe(3);
    expect(derived.kpis.win_rate_pct).toBe(0);
    expect(derived.kpis.profit_factor).toBe(0);

    // Older scan: archived without a fabricated target hit or return.
    const archived = derived.closedSignals.find((s) => s.symbol === "POUL");
    expect(archived).toBeDefined();
    expect(archived?.status).toBe("expired");
    expect(archived?.is_unverified).toBe(true);
    expect(archived?.return_pct).toBe(0);
    expect(archived?.exit_price).toBeUndefined();
    expect(derived.kpis.total_closed).toBe(0);
    expect(derived.kpis.unverified_excluded).toBe(1);
  });

  it("returns zeroed KPIs when there is no scan history at all", () => {
    const derived = deriveTrackedSignalsFromHistory([], undefined);
    expect(derived.activeSignals).toHaveLength(0);
    expect(derived.closedSignals).toHaveLength(0);
    expect(derived.kpis.win_rate_pct).toBe(0);
    expect(derived.kpis.profit_factor).toBe(0);
  });
});
