/** @jest-environment jsdom */
import "@testing-library/jest-dom";
import React from "react";
import { act, render, screen } from "@testing-library/react";
import MobileHome from "../MobileHome";

let mockUser: {id: string} | null = {id: "first"};
let mockMarket: "egx" | "tasi" | "uae" | "qatar" = "egx";
const mockPublic = jest.fn();
const mockShort = jest.fn();
jest.mock("@/contexts/AuthContext", () => ({useAuth: () => ({ user: mockUser })}));
jest.mock("@/contexts/LanguageContext", () => ({useLanguage: () => ({ language: "en" })}));
jest.mock("@/contexts/MarketContext", () => ({useMarket: () => ({ market: mockMarket, currencyLabel: "EGP" })}));
jest.mock("@/contexts/PortfolioContext", () => ({usePortfolio: () => ({ snapshot: null, loading: true })}));
jest.mock("@/lib/hf-browser-client", () => ({hfPublicFetch: (...args: any[]) => mockPublic(...args)}));
jest.mock("@/lib/short-swings-client", () => ({requestShortSwings: (...args: any[]) => mockShort(...args)}));
jest.mock("next/link", () => ({__esModule: true, default: ({prefetch, ...props}: React.ComponentProps<"a"> & {prefetch?: boolean}) => <a {...props} />}));

function deferred<T>() {
    let resolve!: (value: T) => void;
    let reject!: (error: Error) => void;
    const promise = new Promise<T>((yes, no) => {resolve = yes; reject = no;});
    return {promise, resolve, reject};
}
const response = (data: object) => ({ok: true, json: async () => data}) as Response;
const originalFetch = global.fetch;
beforeEach(() => { mockUser = {id: "first"}; mockMarket = "egx"; mockPublic.mockReset(); mockShort.mockReset(); });
afterEach(() => { global.fetch = originalFetch; });
function setup() {
    const medium = deferred<Response>(), short = deferred<object>(), fast = deferred<Response>();
    mockPublic.mockImplementation((path: string) => path.includes("ai-signals") ? medium.promise : Promise.resolve(response({})));
    mockShort.mockReturnValue(short.promise);
    global.fetch = jest.fn(() => fast.promise) as unknown as typeof fetch;
    return {medium, short, fast};
}

test("renders a strategy without waiting for the slower two and doesn't invent an empty result on an error", async () => {
    const {medium, short, fast} = setup();
    render(<MobileHome />);
    await act(async () => {medium.resolve(response({signals: [{symbol: "FAST_FIRST"}], total_open: 1, is_pro: true}));});
    expect(screen.getByText("FAST_FIRST")).toBeVisible();
    expect(screen.getByRole("status", {name: "Loading remaining strategies"})).toBeVisible();
    await act(async () => {short.reject(new Error("fixture outage")); fast.resolve(response({active_signals: []}));});
    expect(screen.getByText(/Some strategies could not be loaded/)).toBeVisible();
    expect(screen.queryByText(/No active recommendation/)).not.toBeInTheDocument();
});

test("does not expose the previous account while requests settle, or read private endpoints from a sign-in hint", async () => {
    const first = setup();
    mockUser = null;
    const view = render(<MobileHome />);
    await act(async () => {});
    expect(mockShort).not.toHaveBeenCalled();
    expect(global.fetch).not.toHaveBeenCalled();
    expect(screen.getByText("Loading portfolio…")).toBeVisible();
    expect(screen.queryByText("No positions yet")).not.toBeInTheDocument();
    mockUser = {id: "first"};
    view.rerender(<MobileHome />);
    await act(async () => {first.medium.resolve(response({signals: [{symbol: "OLD_ACCOUNT"}], total_open: 1}));});
    expect(screen.getByText("OLD_ACCOUNT")).toBeVisible();

    const second = setup();
    mockUser = {id: "second"};
    mockMarket = "tasi";
    view.rerender(<MobileHome />);
    expect(screen.queryByText("OLD_ACCOUNT")).not.toBeInTheDocument();
    expect(mockShort).toHaveBeenCalledWith("second", false, "tasi");
    await act(async () => {first.fast.resolve(response({active_signals: [{symbol: "LATE_OLD"}]}));});
    expect(screen.queryByText("LATE_OLD")).not.toBeInTheDocument();
    await act(async () => {second.medium.resolve(response({signals: [{symbol: "NEW_MARKET"}], total_open: 1}));});
    expect(screen.getByText("NEW_MARKET")).toBeVisible();
    const previousCalls = mockShort.mock.calls.length;
    expect(previousCalls).toBe(2);
    mockMarket = "uae";
    view.rerender(<MobileHome />);
    await act(async () => {});
    expect(screen.queryByText("NEW_MARKET")).not.toBeInTheDocument();
    expect(screen.getByText("Trade strategies are not available for this market.")).toBeVisible();
    expect(mockShort).toHaveBeenCalledTimes(previousCalls);
});
