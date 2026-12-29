/** @jest-environment jsdom */
import React from "react";
import { act, render, screen, waitFor, fireEvent, within } from "@testing-library/react";
import RecommendationsTable from "@/components/RecommendationsTable";
import { hfAuthFetch } from "@/lib/hf-browser-client";

const mockUser = { id: "pro-fixture" };
const mockLoad = jest.fn(async () => {});
const mockRecs: any[] = [];
jest.mock("next/navigation", () => ({
    useRouter: () => ({ push: jest.fn() }),
    useSearchParams: () => new URLSearchParams(window.location.search),
}));
jest.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ user: mockUser, loading: false }) }));
jest.mock("@/contexts/LanguageContext", () => ({ useLanguage: () => ({ language: "ar" }) }));
jest.mock("@/contexts/ThemeContext", () => ({ useTheme: () => ({ theme: "dark" }) }));
jest.mock("@/contexts/MarketContext", () => ({ useMarket: () => ({ market: "egx", isSaudi: false }) }));
jest.mock("@/contexts/AIScannerContext", () => ({ useAIScanner: () => ({
    recommendations: mockRecs, recsLoading: false, recsError: null, loadRecommendations: mockLoad,
}) }));
jest.mock("@/lib/hf-browser-client", () => ({ hfAuthFetch: jest.fn(), hfPublicFetch: jest.fn() }));
jest.mock("@/lib/user-quota-client", () => ({ fetchUserQuotaCached: jest.fn(async () => ({ plan: { is_pro: true } })) }));
jest.mock("@/lib/short-swings-client", () => ({ requestShortSwings: jest.fn(async () => ({ total_active: 0 })) }));
jest.mock("@/lib/api", () => ({ getPublicMarketOverview: jest.fn(async () => ({})), predictStock: jest.fn() }));
jest.mock("@/components/StockLogo", () => () => null);
jest.mock("@/components/TradingViewChartDynamic", () => () => null);
jest.mock("@/components/RecommendationCalendar", () => () => null);
jest.mock("@/components/ShortSwingsTab", () => () => null);
jest.mock("@/components/FastScannerTab", () => () => null);
jest.mock("@/components/SystemsComparisonTab", () => () => null);

beforeEach(() => {
    window.history.replaceState(null, "", "/scanner/backtests?tab=closed&market=egx&closed_id=123");
    global.fetch = jest.fn(async () => ({ ok: true, json: async () => ({ total_active: 0 }) })) as any;
    // The requested trade is intentionally not in the cached list.
    mockRecs.length = 0;
    mockRecs.push({ id: 124, symbol: "ABUK", name: "OTHER", exchange: "EGX", status: "win", precision: .8, created_at: "2026-12-01", updated_at: "2026-12-23", profit_loss_pct: 4 });
});
const response = (rows: any[]) => ({ ok: true, json: async () => rows } as Response);
test("medium archive count stays unknown until the initial request settles", async () => {
    window.history.replaceState(null, "", "/scanner/backtests?tab=bots");
    mockRecs.length = 0;
    let resolve!: () => void;
    mockLoad.mockImplementationOnce(() => new Promise<void>(done => { resolve = done; }));
    render(<RecommendationsTable />);
    expect(screen.getByText(/جارٍ تحميل إشارات المدى المتوسط/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "أرشيف الإشارات (المغلقة) 0" })).toBeNull();
    await act(async () => resolve());
    await waitFor(() => expect(screen.getByRole("button", { name: "أرشيف الإشارات (المغلقة) 0" })).toBeTruthy());
});
test("medium request rejection displays unavailable instead of an empty archive", async () => {
    window.history.replaceState(null, "", "/scanner/backtests?tab=bots");
    mockRecs.length = 0;
    mockLoad.mockRejectedValueOnce(new Error("offline fixture"));
    render(<RecommendationsTable />);
    expect(await screen.findByText(/تعذر تأكيد إشارات المدى المتوسط/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "أرشيف الإشارات (المغلقة) 0" })).toBeNull();
    expect(screen.queryByText("لم يتم العثور على إشارات تطابق الاختيارات")).toBeNull();
});
test("notification URL opens the exact closed trade details, not another trade in the list", async () => {
    jest.mocked(hfAuthFetch).mockResolvedValue(response([{id: 123, symbol: "ABUK", name: "EXACT TRADE", exchange: "EGX", is_public: true,
        status:"loss", precision:.8, entry_price:10, last_close:9, exit_price:9, profit_loss_pct:-10,
        created_at:"2026-12-01", updated_at:"2026-12-24", stop_loss:9, target_price:14,
        exit_reason_ar:"وقف خسارة حقيقي", adjustments:[] }]));
    render(<RecommendationsTable />);
    const dialog = await screen.findByRole("dialog", { name: "تفاصيل التوصية: ABUK" });
    expect(dialog.textContent).toContain("EXACT TRADE");
    expect(dialog.textContent).toContain("وقف خسارة حقيقي");
    expect(dialog.textContent).not.toContain("OTHER");
    expect(jest.mocked(hfAuthFetch).mock.calls[0][0]).toContain("closed_id=123");
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "تفاصيل التوصية: ABUK" })).toBeNull());
    expect(window.location.search).not.toContain("closed_id");
});
test("locked record opens an outcome-only modal, without disclosing the symbol or price", async () => {
    jest.mocked(hfAuthFetch).mockResolvedValue(response([{id:123, exchange:"EGX", identity_locked:true, status:"loss", profit_loss_pct:-10, symbol:"SECRET"}]));
    render(<RecommendationsTable />);
    const dialog = await screen.findByRole("dialog", { name: "تفاصيل إغلاق التوصية" });
    await waitFor(() => expect(dialog.textContent).toContain("التفاصيل محجوبة"));
    expect(dialog.textContent).not.toContain("SECRET");
    expect(dialog.textContent).toContain("-10.00%");
});

test("update notification opens the exact still-open record; not the generic list", async () => {
    window.history.replaceState(null, "", "/scanner/backtests?tab=all&market=egx&recommendation_id=125");
    jest.mocked(hfAuthFetch).mockResolvedValue(response([{id:125, symbol:"ABUK", name:"UPDATED TRADE",exchange:"EGX",
    is_public:true,status:"open",precision:.8, entry_price:10,last_close:11,stop_loss:10, target_price:14, created_at:"2026-12-01",updated_at:"2026-12-24", adjustments:[]}]));
    render(<RecommendationsTable />);
    const dialog = await screen.findByRole("dialog", {name:"تفاصيل التوصية: ABUK"});
    expect(dialog.textContent).toContain("UPDATED TRADE");
    expect(dialog.textContent).not.toContain("OTHER");
});
