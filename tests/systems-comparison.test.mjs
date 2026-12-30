import test from "node:test";
import assert from "node:assert/strict";
import { registerHooks } from "node:module";
// Next's bundler resolves extensionless TypeScript imports; Node's native test
// runner needs the extension explicitly. Keep this adapter scoped to the one
// production dependency so the tests still execute its actual implementation.
const hooks = registerHooks({
  resolve(specifier, context, next) {
    if (specifier === "./saudi-signal-provenance" && context.parentURL?.endsWith("/web/src/lib/systems-comparison.ts"))
      return next("./saudi-signal-provenance.ts", context);
    return next(specifier, context);
  },
});
const { calculateComparisonMetric: calculate, formatComparisonPercent, formatComparisonProfitFactor, readComparisonResponse, comparisonPeriodOptions, comparisonCloseDate } = await import("../web/src/lib/systems-comparison.ts");
hooks.deregister();

// All fixtures supply the actual evidence contract for their own source. An
// old generic {status:closed,return_pct} row is not an eligible outcome.
function row(source, value = 8, exit = "2026-08-12", extra = {}) {
  const common = { symbol: "ABC", exit_date: exit, holding_days: 4 };
  const data = source === "medium"
    ? { status: value < 0 ? "loss" : "win", is_public: true, profit_loss_pct: value }
    : source === "short"
      ? { status: "closed", published: true, reason: "model_exit", return_pct: value, performance_basis: "modeled_historical_and_published_reference_outcomes_not_customer_fills" }
      : { status: value < 0 ? "stopped_out" : value === 0 ? "breakeven" : "target_hit", delivered: true, entry_evidence: "post_publication_provider_quote_not_actual_fill", outcome_evidence: "provider_observed_model_exit_not_actual_fill", net_return_pct: value, performance_basis: "explicit_delivery_recorded_reference_returns_not_customer_fills" };
  return { ...common, ...data, ...extra };
}
for (const source of ["medium", "short", "fast"]) {
  test(`${source}: empty data and failed fetch are distinct`, async () => {
    const empty = calculate([], source, "full_year", "ready", false);
    assert.equal(empty.status, "empty"); assert.equal(empty.tradeCount, 0); assert.equal(empty.winRate, null); assert.equal(empty.totalReturn, null); assert.equal(empty.profitFactor, null);
    const failed = calculate([], source, "full_year", "error", false);
    assert.equal(failed.status, "error"); assert.equal(failed.tradeCount, null); assert.notEqual(failed.summary, empty.summary);
    await assert.rejects(readComparisonResponse({ ok: false, json: async () => [] }, null));
    await assert.rejects(readComparisonResponse({ ok: true, json: async () => ({}) }, "closed_trades"));
  });
  test(`${source}: selected period excludes other dates`, () => {
    const rows = [row(source, 8, "2026-09-12")]; const metric = calculate(rows, source, "august", "ready", false);
    assert.equal(metric.status, "empty"); assert.equal(metric.tradeCount, 0); assert.equal(metric.totalReturn, null);
    assert.equal(calculate(rows, source, "september", "ready", false).tradeCount, 1);
    assert.equal(calculate(rows, source, "month:2026-09", "ready", false).tradeCount, 1);
  });
  test(`${source}: real returns and undefined profit factor`, () => {
    const rows = [10, -5, 0].map((v, i) => row(source, v, "2026-08-12", { symbol: ["ABC", "DEF", "GHI"][i] }));
    const metric = calculate(rows, source, "full_year", "ready", false); assert.equal(metric.tradeCount, 3); assert.equal(metric.totalReturn, 5); assert.ok(Math.abs(metric.winRate - 100 / 3) < 1e-9); assert.equal(metric.profitFactor, 2); assert.equal(metric.bestTrade, "ABC +10.0%"); assert.equal(metric.avgHolding, "4.0 days");
    const noLosses = calculate(rows.slice(0, 1), source, "full_year", "ready", false); assert.equal(noLosses.profitFactor, null); assert.equal(formatComparisonProfitFactor(noLosses, false), "Undefined (no losses)"); assert.equal(formatComparisonPercent(metric.totalReturn, true), "+5.0%");
  });
  test(`${source}: missing returns are not treated as zero`, () => {
    const r = row(source); delete r.profit_loss_pct; delete r.return_pct; delete r.net_return_pct;
    const metric = calculate([r], source, "august", "ready", false); assert.equal(metric.status, "unavailable"); assert.equal(metric.tradeCount, null); assert.equal(metric.totalReturn, null); assert.equal(metric.winRate, null); assert.equal(formatComparisonProfitFactor(metric, false), "—");
  });
  test(`${source}: excludes prior year and undated trades even with recent update`, () => {
    const rows = [row(source, 3,"2025-12-20"), row(source, 3, null, {updated_at:"2026-08-12"}), row(source,4,"2026-09-10")];
    const metric = calculate(rows, source, "full_year", "ready", false); assert.equal(metric.tradeCount, 1); assert.equal(metric.totalReturn, 4);
  });
  test(`${source}: missing evidence and explicit non-closed statuses cannot enter metrics`, () => {
    const rows = ["active", "open", "pending", "pending_entry", "cancelled", "canceled"].map(status => ({ status, exit_date:"2026-08-12",profit_loss_pct:8,return_pct:8 }));
    assert.equal(calculate(rows,source,"august","ready",false).tradeCount,0);
    const unverified = row(source,8,"2026-08-12",{is_unverified:true}); assert.equal(calculate([unverified],source,"august","ready",false).status,"unavailable");
    if (source === "short") assert.equal(calculate([row(source,8,"2026-08-12",{published:false})],source,"august","ready",false).tradeCount,0);
  });
  test(`${source}: all losses and break-even do not invent profits or PF`, () => {
    const losses = calculate([-2,-4].map(v=>row(source,v)),source,"august","ready",false); assert.equal(losses.winRate,0); assert.equal(losses.totalReturn,-6); assert.equal(losses.profitFactor,0); assert.equal(losses.bestTrade,"—"); const flat=calculate([row(source,0)],source,"august","ready",false); assert.equal(flat.winRate,0);assert.equal(flat.totalReturn,0);assert.equal(flat.profitFactor,null);assert.equal(formatComparisonProfitFactor(flat,false),"Undefined (no losses)");
  });
  test(`${source}: explicit new-year data appears only in its year and month`, () => {
    const rows=[row(source,2,"2026-12-30"),row(source,7,"2027-01-03")]; assert.equal(calculate(rows,source,"year:2027","ready",false).totalReturn,7);assert.equal(calculate(rows,source,"month:2027-01","ready",false).totalReturn,7);assert.equal(calculate(rows,source,"year:2026","ready",false).totalReturn,2);assert.equal(calculate(rows,source,"month:2027-13","ready",false).status,"empty");
  });
  test(`${source}: finite input overflow never appears as Infinity`, () => {
    const m=calculate([row(source,1e308),row(source,1e308)],source,"august","ready",false);assert.equal(m.status,"unavailable");assert.equal(m.totalReturn,null);assert.equal(m.profitFactor,null);
  });
}
test("response propagates declared return basis, not a fabricated value", async()=>{const rows=[{symbol:"ABC"}];assert.deepEqual(await readComparisonResponse({ok:true,json:async()=>({closed_signals:rows,performance_basis:"published_net"})},"closed_signals"),[{symbol:"ABC",performance_basis:"published_net"}]);});
test("actual medium closed_on is authoritative; update timestamp is not event date",()=>{const rec=row("medium",-15,null,{rich_details:{evaluation:{closed_on:"2026-09-30",exit_reason:"stop_hit"}},updated_at:"2026-10-04"});assert.equal(comparisonCloseDate(rec,"medium"),"2026-09-30");assert.equal(calculate([rec],"medium","month:2026-09","ready",false).totalReturn,-15);assert.equal(calculate([rec],"medium","month:2026-10","ready",false).tradeCount,0);const undated=row("medium",-15,null,{updated_at:"2026-10-04"});assert.equal(comparisonCloseDate(undated,"medium"),null);assert.equal(calculate([undated],"medium","year:2026","ready",false).status,"unavailable");});
test("malformed authoritative dates never turn update time into closure",()=>{const rec=row("medium",8,"2026-09-12",{rich_details:{evaluation:{closed_on:"2026-02-30"}}});assert.equal(comparisonCloseDate(rec,"medium"),null);});
test("available year/month options roll forward without hiding archived year",()=>{const opts=comparisonPeriodOptions({medium:[row("medium",1,"2026-09-30"),row("medium",1,"2027-01-03")],short:[row("short",1,"2026-12-31")],fast:[row("fast",1,"2039-01-02")]},2027);assert.deepEqual(opts.years,[2027,2026]);assert.deepEqual(opts.monthsByYear[2026],["2026-12","2026-09"]);assert.deepEqual(opts.monthsByYear[2027],["2027-01"]);assert.deepEqual(comparisonPeriodOptions({medium:[],short:[],fast:[]},2027),{years:[2027],monthsByYear:{}});});


test("Saudi comparison refuses unverified fast publication provenance", async () => {
  const response = (body) => ({ ok: true, json: async () => body });
  await assert.rejects(readComparisonResponse(response({closed_signals: [{symbol:"1111"}]}), "closed_signals", "tasi"));
  const rows = await readComparisonResponse(response({closed_signals: [{symbol:"1111"}], live_publication_basis:"telegram_provider_acceptance_not_customer_fills"}), "closed_signals", "tasi");
  assert.equal(rows.length, 1);
});
test("Saudi medium comparison refuses simulation or missing publication kind", async () => {
  const response = (body) => ({ ok: true, json: async () => body });
  await assert.rejects(readComparisonResponse(response([{symbol:"1111",publication_kind:"simulation"}]), null, "tasi"));
  await assert.rejects(readComparisonResponse(response([{symbol:"1111"}]), null, "tasi"));
  assert.equal((await readComparisonResponse(response([{symbol:"1111",publication_kind:"saudi_live_published"}]), null, "tasi")).length, 1);
});
