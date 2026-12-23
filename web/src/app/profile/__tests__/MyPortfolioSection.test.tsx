/** @jest-environment jsdom */

import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import MyPortfolioSection from "../components/MyPortfolioSection";

let mockAuthLoading = true;
let mockPortfolioLoading = false;

jest.mock("@/contexts/AuthContext", () => ({
  useAuth: () => ({ user: { id: "user-123" }, loading: mockAuthLoading }),
}));

jest.mock("@/contexts/LanguageContext", () => ({
  useLanguage: () => ({ language: "ar" }),
}));

const makePos = (sym: string, val: number, pct: number) => ({
  id: sym,
  symbol: sym,
  name: `${sym} Corp`,
  quantity: 100,
  entry_price: 10,
  last_price: val / 100,
  market_value: val,
  cost_basis: 1000,
  profit_value: val - 1000,
  profit_pct: pct,
  price_updated_at: "2026-11-25",
});

let mockSnapshot = {
  ok: true,
  cash_balance: 5000,
  positions: [
    makePos("COMI", 5000, 10),
    makePos("FWRY", 2000, 5),
    makePos("TMGH", 9000, 25),
    makePos("SWDY", 3000, -4),
    makePos("ABUK", 7000, 15),
    makePos("HRHO", 1500, -12),
  ],
  totals: {
    positions_count: 6,
    cost_basis: 6000,
    market_value: 27500,
    profit_value: 21500,
    profit_pct: 8.5,
    equity: 32500,
  },
};

jest.mock("@/contexts/PortfolioContext", () => ({
  usePortfolio: () => ({ snapshot: mockSnapshot, loading: mockPortfolioLoading, refresh: jest.fn(async () => {}) }),
}));

jest.mock("../components/usePortfolioReport", () => ({
  usePortfolioReport: () => ({ report: null, loading: false, error: false, refresh: jest.fn() }),
}));

jest.mock("../components/PortfolioOverview", () => ({
  __esModule: true,
  default: () => <div data-testid="overview-stub" />,
}));

jest.mock("../components/PortfolioPerformanceDashboard", () => ({
  __esModule: true,
  default: () => <div data-testid="perf-stub" />,
}));

jest.mock("../components/PortfolioTransactions", () => ({
  __esModule: true,
  default: () => <div data-testid="tx-stub" />,
}));

jest.mock("../components/PortfolioRebalancerModal", () => ({
  __esModule: true,
  default: () => null,
}));

jest.mock("@/components/dividends/PortfolioDividendsCard", () => ({
  __esModule: true,
  default: () => null,
}));

jest.mock("sonner", () => ({
  toast: { success: jest.fn(), error: jest.fn() },
}));

describe("MyPortfolioSection Hook Safety & Bento Filtering", () => {
  beforeEach(() => {
    mockAuthLoading = true;
    mockPortfolioLoading = false;
    mockSnapshot = {
      ok: true,
      cash_balance: 5000,
      positions: [
        makePos("COMI", 5000, 10), makePos("FWRY", 2000, 5), makePos("TMGH", 9000, 25),
        makePos("SWDY", 3000, -4), makePos("ABUK", 7000, 15), makePos("HRHO", 1500, -12),
      ],
      totals: { positions_count: 6, cost_basis: 6000, market_value: 27500, profit_value: 21500, profit_pct: 8.5, equity: 32500 },
    };
  });

  it("keeps a confirmed empty portfolio compact, preserves cash/add actions and opens advanced metrics only on demand", () => {
    mockAuthLoading = false;
    mockSnapshot = { ok: true, cash_balance: 1200, positions: [], totals: { positions_count: 0, cost_basis: 0, market_value: 0, profit_value: 0, profit_pct: 0, equity: 1200 } };
    render(<MyPortfolioSection hideCollapseToggle />);
    expect(screen.getByText("ابدأ بإضافة أسهمك لمتابعة محفظتك")).toBeTruthy();
    expect(screen.getByText("السيولة")).toBeTruthy();
    expect(screen.getByRole("link", { name: /اسأل ARTORO عن محفظتي/ }).getAttribute("href")).toBe("/chat");
    expect(screen.getByRole("button", { name: /إضافة حيازة/ })).toBeTruthy();
    expect(screen.queryByText("إجمالي قيمة المحفظة")).toBeNull();
    expect(screen.queryByTestId("perf-stub")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /عرض تفاصيل المحفظة المتقدمة/ }));
    expect(screen.getByTestId("perf-stub")).toBeTruthy();
  });

  it("does not show the confirmed-empty prompt while snapshot loading or failed", () => {
    mockAuthLoading = false;
    mockPortfolioLoading = true;
    mockSnapshot = { ok: true, cash_balance: 0, positions: [], totals: { positions_count: 0, cost_basis: 0, market_value: 0, profit_value: 0, profit_pct: 0, equity: 0 } };
    const loadingView = render(<MyPortfolioSection hideCollapseToggle />);
    expect(screen.queryByText("ابدأ بإضافة أسهمك لمتابعة محفظتك")).toBeNull();
    loadingView.unmount();
    mockPortfolioLoading = false;
    mockSnapshot = { ok: false, cash_balance: 0, positions: [], totals: { positions_count: 0, cost_basis: 0, market_value: 0, profit_value: 0, profit_pct: 0, equity: 0 } };
    render(<MyPortfolioSection hideCollapseToggle />);
    expect(screen.queryByText("ابدأ بإضافة أسهمك لمتابعة محفظتك")).toBeNull();
    expect(screen.queryByRole("button", { name: /عرض تفاصيل المحفظة المتقدمة/ })).toBeNull();
  });

  it("shows mobile equity and performance from the real snapshot while keeping portfolio actions", () => {
    mockAuthLoading = false;
    render(<MyPortfolioSection hideCollapseToggle />);
    expect(screen.getByText("إجمالي قيمة المحفظة")).toBeTruthy();
    expect(screen.getAllByText("32,500.00", { exact: false }).length).toBeGreaterThan(0);
    expect(screen.getByText("الحيازات الحالية")).toBeTruthy();
    expect(screen.getAllByTitle("تعديل").length).toBeGreaterThan(0);
    expect(screen.getAllByTitle("تسجيل بيع").length).toBeGreaterThan(0);
  });

  it("opens mobile portfolio navigation at the overview, not an unsolicited add form", () => {
    mockAuthLoading = false;
    const oldMatchMedia = window.matchMedia;
    const oldUrl = window.location.href;
    Object.defineProperty(window, "matchMedia", { configurable: true, writable: true, value: jest.fn(() => ({ matches: true })) });
    window.history.replaceState(null, "", "#portfolio");
    jest.useFakeTimers();
    try {
      render(<MyPortfolioSection hideCollapseToggle />);
      expect(screen.getByText("إجمالي قيمة المحفظة")).toBeTruthy();
      expect(screen.queryByText("إضافة حيازاتك الحالية")).toBeNull();
      fireEvent.click(screen.getByRole("button", { name: "إضافة حيازة" }));
      expect(screen.getByText("إضافة حيازاتك الحالية")).toBeTruthy();
    } finally {
      jest.clearAllTimers();
      jest.useRealTimers();
      window.history.replaceState(null, "", oldUrl);
      Object.defineProperty(window, "matchMedia", { configurable: true, writable: true, value: oldMatchMedia });
    }
  });

  it("transitions cleanly from authLoading=true to authLoading=false without Rules of Hooks errors and filters holdings", () => {
    const { rerender, container } = render(<MyPortfolioSection hideCollapseToggle />);
    expect(container.firstChild).toBeNull();

    mockAuthLoading = false;
    rerender(<MyPortfolioSection hideCollapseToggle />);

    expect(screen.getByText("الحيازات الحالية")).toBeTruthy();
    expect(screen.getByText("COMI")).toBeTruthy();
    expect(screen.getByText("HRHO")).toBeTruthy();

    const search = screen.getByPlaceholderText("بحث بالرمز...");
    fireEvent.change(search, { target: { value: "HRH" } });
    expect(screen.getByText("HRHO")).toBeTruthy();
    expect(screen.queryByText("COMI")).toBeNull();
  });
});
