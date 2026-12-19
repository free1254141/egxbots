/** @jest-environment jsdom */
import React from "react";
import { render, screen } from "@testing-library/react";
import FairValueClient from "./FairValueClient";
import type { FairValueReport, FairValueStockItem } from "@/lib/market/fair-value";

jest.mock("@/contexts/LanguageContext", () => ({
  useLanguage: () => ({ language: "en" }),
}));
jest.mock("@/contexts/MarketContext", () => ({
  useMarket: () => ({ market: "egx", isSaudi: false, currencyLabel: "ج.م", currencyCode: "EGP" }),
}));
jest.mock("@/lib/api", () => ({
  fetchFairValueReportCached: () => new Promise(() => undefined),
}));

const makeStock = (
  symbol: string,
  valuation_quality: FairValueStockItem["valuation_quality"],
  status: FairValueStockItem["status"],
  fairValue: number,
): FairValueStockItem => ({
  symbol, valuation_quality, status, fairValue, currentPrice: 25,
  upsidePct: ((fairValue - 25) / 25) * 100,
  nameAr: symbol, nameEn: symbol, sectorAr: "Sector",
  logoUrl: null, changePct: null, grahamValue: null, modelType: "quant_vwap",
  modelLabelAr: "", formulaEquationAr: "", formulaSubstitutionAr: "", formulaStepsAr: [],
  eps: null, bvps: null, peRatio: null, pbRatio: null, sectorMedianPe: 0, sectorMedianPb: 0,
  dividendYield: null, roe: null, marketCap: null, rsi14: null, ema200: null, vwap20: null,
  isSharia: false, date: "2026-12-17",
});

function report(stocks: FairValueStockItem[]): FairValueReport {
  return {
    market: "egx", stocks, updatedAt: "2026-12-17T12:00:00Z",
    latestSessionDate: "2026-12-17", sectors: ["Sector"],
    summary: { totalEvaluated: stocks.length, undervaluedCount: 0, fairCount: 0, overvaluedCount: 0, fundamentalCoverageCount: 1 },
  };
}

test("technical and old unverified estimates never become ranked or selected as valuation examples", () => {
  render(<FairValueClient initialReport={report([
    makeStock("TECH", "technical_only", "unrated", 500),
    makeStock("LEGACY", undefined, "undervalued", 800),
    makeStock("SOURCE", "fundamental", "undervalued", 30),
  ])} />);

  expect(screen.getByText("Model Estimate (Not a Price Target)")).toBeTruthy();
  expect(screen.getByRole("link", { name: "View Stock" }).getAttribute("href")).toBe("/stocks/source");
  expect(screen.queryByText("+1900.0%")).toBeNull();
  expect(screen.queryByText("+3100.0%")).toBeNull();
  expect(screen.getByText("Technical Benchmark")).toBeTruthy();
  expect(screen.getAllByText("Unrated")).toHaveLength(2);
});

test("a technical-only report has an explicit empty valuation comparison", () => {
  render(<FairValueClient initialReport={report([makeStock("TECH", "technical_only", "unrated", 500)])} />);

  expect(screen.getByRole("status").textContent).toBe("No supported fundamental estimates to compare.");
  expect(screen.queryByText("Model Estimate (Not a Price Target)")).toBeNull();
});
