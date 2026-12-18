/** @jest-environment jsdom */
import React from "react";
import { render, screen } from "@testing-library/react";
import GroupedDisclosureCard from "@/components/disclosures/GroupedDisclosureCard";
import {
  analyzeDisclosures, groupDisclosuresByStock, groundedDisclosureDisplay,
  countedDisclosureSide, disclosureExecutionValue, disclosureSourceUrl,
  type DisclosureItem, type GroundedDisclosure,
} from "@/lib/disclosures-analytics";

jest.mock("@/contexts/MarketContext", () => ({ useMarket: () => ({ isSaudi: false }) }));
jest.mock("@/components/StockLogo", () => () => null);

const officialUrl = "https://apigateway.adx.ae/adx/cdn/1.0/content/download/6334704";
const original: DisclosureItem = {
  id: "swdysale-1", symbol: "SWDY", company_name: "Elsewedy",
  title: "Official sale", disclosure_type: "major_shareholders",
  disclosure_date: "2026-12-17", ai_summary: "Official filing", action_type: "sell",
  shares_count: 53_483_893, party_name: "Electra", party_role: "Shareholder",
  source_url: "https://news.example.org/legacy", sentiment: "neutral",
};

function filing(fields: Partial<GroundedDisclosure> = {}, patch: Partial<DisclosureItem> = {}): DisclosureItem {
  return { ...original, ...patch, metadata: {
    ...patch.metadata,
    grounded_disclosure: {
      status: "verified", source_url: officialUrl, transaction_status: "executed",
      transaction_date: "2026-12-16", unit: "shares", quantity: 53_483_893,
      evidence: { quantity: { page: 2, quote: "53,483,893 shares", value: 53_483_893 } }, ...fields,
    },
  } };
}

test("keeps one card with both events, but counts no requested quantity or market-price proxy", () => {
  const executed = filing();
  const requested = filing({ transaction_status: "requested", quantity: 5000 }, { id: "swdysale-2", action_type: "buy", shares_count: 5000 });
  const groups = groupDisclosuresByStock([executed, requested], { SWDY: { close: 111 } });
  expect(groups).toHaveLength(1);
  expect(groups[0]).toMatchObject({ total_buy_shares: 0, total_sell_shares: 53_483_893,
    total_sell_value_egp: 0, net_shares: -53_483_893, overall_sentiment: "neutral" });
  expect(groups[0].items).toHaveLength(2);
  const { symbolMetrics } = analyzeDisclosures([executed, requested], { SWDY: { close: 111 } });
  expect(symbolMetrics.SWDY).toMatchObject({ total_buy_shares: 0, total_sell_shares: 53_483_893,
    total_sell_value_egp: 0, insider_vwap: 0, last_action_date: "2026-12-16" });
});

test.each(["planned", "requested", "cancelled"] as const)("rejects %s actions in counts, valuation and signals even if legacy fields remain", (transaction_status) => {
  const pending = filing({ transaction_status }, { action_type: "buy", sentiment: "bullish", metadata: { execution_price: 107 } });
  expect(countedDisclosureSide(pending, "buy")).toBe(false);
  expect(countedDisclosureSide(pending, "sell")).toBe(false);
  expect(disclosureExecutionValue(pending, 111)).toBeNull();
  expect(groupDisclosuresByStock([pending])[0].overall_sentiment).toBe("neutral");
});

test("only counts grounded execution in its actual direction and never uses a live price", () => {
  const executed = filing({}, { sentiment: "bullish" });
  expect(countedDisclosureSide(executed, "buy")).toBe(false);
  expect(countedDisclosureSide(executed, "sell")).toBe(true);
  expect(groupDisclosuresByStock([executed])[0].overall_sentiment).toBe("neutral");
  expect(disclosureExecutionValue(executed, 111)).toBeNull();
  expect(disclosureExecutionValue(filing({}, { metadata: { execution_price: 2 } }), 111)).toBe(106_967_786);
  expect(disclosureExecutionValue(original, 2)).toBe(106_967_786);
});

test("grounded evidence links cannot fall back to unapproved archives", () => {
  for (const source_url of ["https://example.org/filing.pdf", "https://www.egx.com.eg:443/filing.pdf", "https://www.egx.com.eg@evil.example/filing.pdf", "https://www.egx.com.eg/filing.pdf#foo", "https://www.egx.com.eg/index.html"]) {
    expect(disclosureSourceUrl(filing({ source_url }))).toBeNull();
  }
  const invalid = filing({ source_url: "https://evil.test/stale.pdf" }, { source_url: "https://www.egx.com.eg/filing.pdf", metadata: { execution_price: 107 } });
  expect(disclosureSourceUrl(invalid)).toBeNull();
  expect(groundedDisclosureDisplay(invalid, false)).toBeNull();
  expect(countedDisclosureSide(invalid, "sell")).toBe(false);
  expect(disclosureExecutionValue(invalid, 111)).toBeNull();
  expect(disclosureSourceUrl(filing({ source_url: undefined }, { source_url: "https://www.egx.com.eg/filing.pdf" }))).toBe("https://www.egx.com.eg/filing.pdf");
  expect(disclosureSourceUrl(original)).toBe(original.source_url);
});

test("supports manuscript quantity units and preserves legacy valuation", () => {
  expect(groundedDisclosureDisplay(filing({ unit: "egp", quantity: 9900 }), false)?.quantity).toBe("9,900 EGP");
  expect(groundedDisclosureDisplay(filing({ unit: "percent", quantity: 2.5 }), false)?.quantity).toBe("2.5 %");
  expect(groupDisclosuresByStock([original], { SWDY: { close: 111 } })[0].total_sell_value_egp).toBe(53_483_893 * 111);
  expect(groupDisclosuresByStock([filing({}, { metadata: { execution_price: 107.71 } })])[0].total_sell_value_egp).toBeCloseTo(53_483_893 * 107.71);
});

test.each(["grid", "list"] as const)("renders the selected verified filing details in %s", (layoutMode) => {
  const [group] = groupDisclosuresByStock([filing()]);
  render(<GroupedDisclosureCard group={group} layoutMode={layoutMode} isAr={false}
    onSelectSymbol={jest.fn()} onInspectShareholders={jest.fn()}
    onDiscussInFloatingChat={jest.fn()} onPreviewPdf={jest.fn()} />);
  expect(screen.getByText("Executed")).toBeTruthy();
  expect(screen.getByText("Published: 2026-12-17")).toBeTruthy();
  expect(screen.getByText("Transaction date: 2026-12-16")).toBeTruthy();
  expect(screen.getByText("Quantity evidence page: 2")).toBeTruthy();
  expect(screen.getByText(/53,483,893 shares/)).toBeTruthy();
  expect(screen.getByRole("link", { name: /^(original )?source$/i }).getAttribute("href")).toBe(officialUrl);
});
const orasReplayPath = process.env.EGX_ORAS_REPLAY_JSON;
(orasReplayPath ? test : test.skip)("renders the exact ORAS record used in the offline Telegram preview", () => {
  if (!orasReplayPath) throw new Error("EGX_ORAS_REPLAY_JSON not set");
  const fs = require("node:fs");
  const replay = JSON.parse(fs.readFileSync(orasReplayPath, "utf8"));
  expect(replay.model).toBe("offline_replay_from_reviewed_quotes");
  const [group] = groupDisclosuresByStock([replay.record]);
  expect(group).toMatchObject({ symbol: "ORAS", total_buy_shares: 0, total_sell_shares: 0 });
  render(<GroupedDisclosureCard group={group} layoutMode="list" isAr={false}
    onSelectSymbol={jest.fn()} onInspectShareholders={jest.fn()}
    onDiscussInFloatingChat={jest.fn()} onPreviewPdf={jest.fn()} />);
  expect(screen.getByText("Under review")).toBeTruthy();
  expect(screen.queryByRole("link", { name: /^(original )?source$/i })).toBeNull(); // Issuer-only fixture is not a trusted runtime URL.
  expect(disclosureSourceUrl(replay.record)).toBeNull();
  expect(replay.telegram_html).toContain("ORAS");
});
