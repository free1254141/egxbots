import fs from "node:fs";
import path from "node:path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import MarketDirectoryPage from "@/components/seo/MarketDirectoryPage";
const read = (file: string) => fs.readFileSync(path.join(process.cwd(), file), "utf8");
test("Saudi market has its own static canonical without visitor queries", () => {
  const page = read("src/app/markets/saudi/page.tsx");
  expect(page).toContain("https://egxbots.com/markets/saudi");
  expect(page).toContain("revalidate = 604800");
  expect(page).toContain('preferredRegion = "fra1"');
  expect(page).not.toMatch(/cookies\(|headers\(|searchParams/);
  expect(read("src/app/sitemap.ts")).toContain("/markets/saudi");
  expect(read("src/app/sitemap.ts")).not.toContain("`${baseUrl}/stocks?market=tasi`");
});
test("legacy Saudi URL redirects at the edge without altering other market routes", async () => {
  const config = require("../../../next.config.js");
  const redirects = await config.redirects();
  expect(redirects).toContainEqual(expect.objectContaining({ source: "/stocks", destination: "/markets/saudi", permanent: true,
    has: [{ type: "query", key: "market", value: "tasi" }] }));
});
test("GEO discovery links the canonical Saudi hub", () => {
  for (const file of ["public/llms.txt", "public/llms-full.txt"]) {
    expect(read(file)).toContain("https://egxbots.com/markets/saudi");
    expect(read(file)).not.toContain("https://egxbots.com/stocks?market=tasi");
  }
});
test("market HTML exposes honest dates, research context and exchange-qualified links", () => {
  const html = renderToStaticMarkup(React.createElement(MarketDirectoryPage, {
    canonicalUrl: "https://egxbots.com/markets/uae", badge: "UAE", title: "UAE research", subtitle: "Recorded prices",
    currencyLabel: "AED", faqs: [], otherMarketLinks: [], items: [
      { symbol: "ADIB", exchange: "ADX", name: "ADX company", sector: "Banks", marketCap: null, priceDate: "2026-12-16" },
      { symbol: "EMAAR", exchange: "DFM", name: "Emaar", sector: "Property", marketCap: null, priceDate: "2026-12-15" },
    ],
  }));
  expect(html).toContain("/stocks/adib.adx");
  expect(html).toContain('dateTime="2026-12-16"');
  expect(html).toContain("https://www.dfm.ae/");
  expect(html).toContain("https://www.adx.ae/");
  expect(html).toContain("ليست ادعاءً");
  expect(html).toContain("CollectionPage");
});
