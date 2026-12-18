import { analyzeDisclosures, type DisclosureItem, type SymbolPriceInfo } from "@/lib/disclosures-analytics";

const OFFICIAL_PHGC_PDF = "https://beta.egx.com.eg/api/news-attachments/348630_1.pdf";

function legacyBuy(overrides: Partial<DisclosureItem> = {}): DisclosureItem {
  return {
    id: "legacy-amii-buy",
    symbol: "AMII",
    company_name: "العربية للصناعات المعدنية",
    disclosure_type: "insider_trading",
    disclosure_date: "2026-11-05",
    title: "شراء داخلي",
    ai_summary: "شراء داخلي قديم",
    sentiment: "neutral",
    action_type: "buy",
    shares_count: 1_000_000,
    party_name: "داخلي",
    party_role: "داخلي",
    source_url: "https://example.org/legacy",
    ...overrides,
  };
}

function groundedPhgc(): DisclosureItem {
  return {
    id: "grounded-phgc-buy",
    symbol: "PHGC",
    company_name: "بريميم هيلثكير جروب",
    disclosure_type: "major_shareholders",
    disclosure_date: "2026-12-13",
    title: "بريميم هيلثكير جروب (PHGC.CA) - بيان بخصوص نموذج إفصاح بعد التنفيذ",
    ai_summary: "شراء منفذ",
    sentiment: "neutral",
    action_type: "buy",
    shares_count: 70_734_606,
    stake_before: 9.97,
    stake_after: 10.26,
    party_name: "إيهاب شكري رياض داود",
    party_role: "مساهم",
    source_url: OFFICIAL_PHGC_PDF,
    metadata: {
      execution_price: 0.0805,
      grounded_disclosure: {
        status: "verified",
        transaction_status: "executed",
        transaction_date: "2026-12-10",
        quantity: 70_734_606,
        unit: "shares",
        source_url: OFFICIAL_PHGC_PDF,
        evidence: { quantity: { page: 1, quote: "70,734,606", value: 70_734_606 } },
      },
    },
  };
}

const prices: Record<string, SymbolPriceInfo> = {
  AMII: { close: 8.22 },
  PHGC: { close: 0.078 },
};

test("legacy rows without a recorded execution price never enter the insider-cost section or flow totals", () => {
  const result = analyzeDisclosures([legacyBuy(), groundedPhgc()], prices);

  expect(result.costDiscountTop).toHaveLength(1);
  expect(result.costDiscountTop[0]).toMatchObject({
    symbol: "PHGC",
    insider_vwap: 0.0805,
    current_price: 0.078,
    price_diff_pct: -3.1,
    is_below_cost: true,
    shares_accumulated: 70_734_606,
    buy_value_egp: Math.round(70_734_606 * 0.0805),
  });
  expect(result.costDiscountTop.some((item) => item.symbol === "AMII")).toBe(false);
  expect(result.executiveStats.symbols_below_cost_count).toBe(1);
  expect(result.symbolMetrics.AMII).toMatchObject({ insider_vwap: 0, discount_pct: 0 });
  expect(result.symbolMetrics.PHGC).toMatchObject({ insider_vwap: 0.0805, discount_pct: -3.1 });
  expect(result.heatmapItems.find((item) => item.symbol === "AMII")?.insider_vwap).toBe(0);
  expect(result.heatmapItems.find((item) => item.symbol === "PHGC")).toMatchObject({
    insider_vwap: 0.0805,
    discount_pct: -3.1,
  });

  expect(result.flowDistribution.total_buy_value_egp).toBeCloseTo(70_734_606 * 0.0805, 2);
  expect(result.flowDistribution.total_sell_value_egp).toBe(0);
  expect(result.flowDistribution.total_companies_tracked).toBe(1);
  expect(result.flowDistribution.buy_ratio_pct).toBe(100);
  expect(result.flowDistribution.sell_ratio_pct).toBe(0);
});

test("legacy rows are excluded from pricing even when a grounded executed trade is missing its execution price", () => {
  const noPrice = groundedPhgc();
  noPrice.metadata = {
    grounded_disclosure: { ...noPrice.metadata!.grounded_disclosure!, status: "verified" },
  };
  const result = analyzeDisclosures([legacyBuy(), noPrice], prices);
  expect(result.costDiscountTop).toEqual([]);
  expect(result.executiveStats.symbols_below_cost_count).toBe(0);
  expect(result.flowDistribution.total_buy_value_egp).toBe(0);
  expect(result.flowDistribution.total_sell_value_egp).toBe(0);
  expect(result.flowDistribution.net_value_egp).toBe(0);
  expect(result.flowDistribution.total_companies_tracked).toBe(0);
});

test("a legacy row with an explicit filing execution price is still priced from the filing", () => {
  const pricedLegacy = legacyBuy({
    symbol: "OLD",
    shares_count: 1_000,
    metadata: { execution_price: 5 },
  });
  const result = analyzeDisclosures([pricedLegacy], { OLD: { close: 4 } });
  expect(result.costDiscountTop).toHaveLength(1);
  expect(result.costDiscountTop[0]).toMatchObject({
    symbol: "OLD",
    insider_vwap: 5,
    current_price: 4,
    price_diff_pct: -20,
    is_below_cost: true,
  });
  expect(result.flowDistribution.total_buy_value_egp).toBe(5_000);
  expect(result.flowDistribution.total_companies_tracked).toBe(1);
});

test("a verified stock exactly at insider cost is not labelled below cost", () => {
  const atCost = groundedPhgc();
  const result = analyzeDisclosures([atCost], { PHGC: { close: 0.0805 } });
  expect(result.costDiscountTop).toHaveLength(1);
  expect(result.costDiscountTop[0]).toMatchObject({
    symbol: "PHGC",
    price_diff_pct: 0,
    is_below_cost: false,
  });
  expect(result.executiveStats.symbols_below_cost_count).toBe(0);
});
