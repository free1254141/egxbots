import test from "node:test";
import assert from "node:assert/strict";
import {
  calculateComparisonMetric as calculate, formatComparisonPercent, formatComparisonProfitFactor,
  readComparisonResponse,
} from "../web/src/lib/systems-comparison.ts";

for (const source of ["medium", "short", "fast"]) {
  test(`${source}: empty data and failed fetch are distinct`, async () => {
    const empty = calculate([], source, "full_year", "ready", false);
    assert.equal(empty.status, "empty");
    assert.equal(empty.tradeCount, 0);
    assert.equal(empty.winRate, null);
    assert.equal(empty.totalReturn, null);
    assert.equal(empty.profitFactor, null);
    const failed = calculate([], source, "full_year", "error", false);
    assert.equal(failed.status, "error");
    assert.equal(failed.tradeCount, null);
    assert.notEqual(failed.summary, empty.summary);
    await assert.rejects(readComparisonResponse({ ok: false, json: async () => [] }, null));
    await assert.rejects(readComparisonResponse({ ok: true, json: async () => ({}) }, "closed_trades"));
  });

  test(`${source}: selected period excludes other dates`, () => {
    const rows = [{ symbol: "ABC", status: "win", exit_date: "2026-09-12", profit_loss_pct: 8, return_pct: 8 }];
    const metric = calculate(rows, source, "august", "ready", false);
    assert.equal(metric.status, "empty");
    assert.equal(metric.tradeCount, 0);
    assert.equal(metric.totalReturn, null);
    assert.equal(calculate(rows, source, "september", "ready", false).tradeCount, 1);
  });

  test(`${source}: real returns and undefined profit factor`, () => {
    const rows = [10, -5, 0].map((value, index) => ({
      symbol: ["ABC", "DEF", "GHI"][index], status: "closed", exit_date: "2026-08-12",
      profit_loss_pct: value, return_pct: value, holding_days: 4,
    }));
    const metric = calculate(rows, source, "full_year", "ready", false);
    assert.equal(metric.tradeCount, 3);
    assert.equal(metric.totalReturn, 5);
    assert.ok(Math.abs(metric.winRate - 100 / 3) < 1e-9);
    assert.equal(metric.profitFactor, 2);
    assert.equal(metric.bestTrade, "ABC +10.0%");
    assert.equal(metric.avgHolding, "4.0 days");
    const noLosses = calculate(rows.slice(0, 1), source, "full_year", "ready", false);
    assert.equal(noLosses.profitFactor, null);
    assert.equal(formatComparisonProfitFactor(noLosses, false), "Undefined (no losses)");
    assert.equal(formatComparisonPercent(metric.totalReturn, true), "+5.0%");
  });

  test(`${source}: missing returns are not treated as zero`, () => {
    const metric = calculate([{ symbol: "ABC", status: "win", exit_date: "2026-08-12" }], source, "august", "ready", false);
    assert.equal(metric.tradeCount, 1);
    assert.equal(metric.totalReturn, null);
    assert.equal(metric.winRate, null);
    assert.equal(formatComparisonProfitFactor(metric, false), "—");
  });
}

test("response extracts actual closed rows", async () => {
  const rows = [{ symbol: "ABC" }];
  assert.deepEqual(await readComparisonResponse({ ok: true, json: async () => ({ closed_signals: rows }) }, "closed_signals"), rows);
});


for (const source of ["medium", "short", "fast"]) {
  test(`${source}: excludes prior year and undated trades even with recent update`, () => {
    const rows = [
      { status: "win", exit_date: "2025-12-20", profit_loss_pct: 3, return_pct: 3 },
      { status: "win", updated_at: "2026-08-12", profit_loss_pct: 3, return_pct: 3 },
      { status: "win", exit_date: "2026-09-10", profit_loss_pct: 4, return_pct: 4 },
    ];
    const metric = calculate(rows, source, "full_year", "ready", false);
    assert.equal(metric.tradeCount, 1);
    assert.equal(metric.totalReturn, 4);
  });

  test(`${source}: excludes explicit non-closed statuses`, () => {
    const rows = ["active", "open", "pending", "pending_entry", "cancelled", "canceled"].map(status => ({
      status, exit_date: "2026-08-12", profit_loss_pct: 8, return_pct: 8,
    }));
    assert.equal(calculate(rows, source, "august", "ready", false).status, "empty");
  });

  test(`${source}: all losses and break-even do not invent profits or PF`, () => {
    const rows = [-2, -4].map(returnValue => ({
      symbol: "ABC", status: "loss", exit_date: "2026-08-12",
      profit_loss_pct: returnValue, return_pct: returnValue,
    }));
    const losses = calculate(rows, source, "august", "ready", false);
    assert.equal(losses.winRate, 0);
    assert.equal(losses.totalReturn, -6);
    assert.equal(losses.profitFactor, 0);
    assert.equal(losses.bestTrade, "—");
    const flat = calculate([{ ...rows[0], status: "closed", profit_loss_pct: 0, return_pct: 0 }],
      source, "august", "ready", false);
    assert.equal(flat.winRate, 0);
    assert.equal(flat.totalReturn, 0);
    assert.equal(flat.profitFactor, null);
    assert.equal(formatComparisonProfitFactor(flat, false), "Undefined (no losses)");
  });
}
