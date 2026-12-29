/** @jest-environment jsdom */
import "@testing-library/jest-dom";
import React from "react";
import "@testing-library/jest-dom";
import { act, render, screen } from "@testing-library/react";
import FastScannerTab from "../FastScannerTab";

let mockMarket = "egx";
jest.mock("@/contexts/MarketContext", () => ({
  useMarket: () => ({ market: mockMarket, currencyLabel: "ج.م", isSaudi: mockMarket === "tasi" }),
}));
jest.mock("../StockLogo", () => () => null);
jest.mock("@/app/profile/components/ScannerDefinitionsGuide", () => () => null);
jest.mock("@/app/profile/components/ScannerIntradayChartModal", () => ({
  __esModule: true, default: () => null, prefetchIntradaySession: jest.fn(),
}));

const validEmpty = { ok: true, active_signals: [], closed_signals: [] };
const emptyMessage = /لا توجد إشارات مطابقة لمعايير البحث الحالية/;
const loadingMessage = /جارٍ تحميل إشارات الرصد اللحظي/;
const unavailableMessage = /تعذر تأكيد إشارات الرصد اللحظي/;

function deferredResponse() {
  let resolve!: (response: Response) => void;
  const promise = new Promise<Response>(done => { resolve = done; });
  return { promise, resolve: (body: unknown) => resolve({ ok: true, json: async () => body } as Response) };
}

const originalFetch = global.fetch;
beforeEach(() => { mockMarket = "egx"; });
afterEach(() => { global.fetch = originalFetch; });

test("loading never implies a verified zero; an actual empty response does", async () => {
  const request = deferredResponse();
  global.fetch = jest.fn(() => request.promise) as jest.Mock;
  render(<FastScannerTab />);
  expect(screen.getByText(loadingMessage)).toBeInTheDocument();
  expect(screen.queryByText(emptyMessage)).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "أرشيف الإشارات (المغلقة)" })).toBeInTheDocument();
  await act(async () => request.resolve(validEmpty));
  expect(screen.getByText(emptyMessage)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "أرشيف الإشارات (المغلقة) 0" })).toBeInTheDocument();
});

test.each([{ ok: true, status: "unavailable", active_signals: [], closed_signals: [] }, { ok: true }])(
  "an unavailable or incomplete payload never appears as an empty archive", async body => {
    const request = deferredResponse();
    global.fetch = jest.fn(() => request.promise) as jest.Mock;
    render(<FastScannerTab />);
    await act(async () => request.resolve(body));
    expect(screen.getByText(unavailableMessage)).toBeInTheDocument();
    expect(screen.queryByText(emptyMessage)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "أرشيف الإشارات (المغلقة)" })).toBeInTheDocument();
  }
);

test("a late response from the previous market cannot overwrite the current market", async () => {
  const first = deferredResponse(), second = deferredResponse();
  global.fetch = jest.fn().mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
  const view = render(<FastScannerTab />);
  mockMarket = "tasi";
  view.rerender(<FastScannerTab />);
  await act(async () => second.resolve({ ...validEmpty, status: "unavailable" }));
  expect(screen.getByText(unavailableMessage)).toBeInTheDocument();
  await act(async () => first.resolve(validEmpty));
  expect(screen.getByText(unavailableMessage)).toBeInTheDocument();
  expect(screen.queryByText(emptyMessage)).not.toBeInTheDocument();
  expect(global.fetch).toHaveBeenCalledTimes(2);
});
