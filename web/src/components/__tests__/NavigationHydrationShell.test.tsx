/** @jest-environment node */
import React from "react";
import { renderToString } from "react-dom/server";
import Header from "../Header";
import MobileBottomNav from "../MobileBottomNav";

// App Router's static-page query suspension must not remove visible nav HTML.
const mockSuspendedQuery = new Promise<void>(() => undefined);
jest.mock("next/navigation", () => ({
    usePathname: () => "/pricing",
    useSearchParams: () => { throw mockSuspendedQuery; },
    useRouter: () => ({ push: jest.fn(), replace: jest.fn() }),
}));
jest.mock("next/link", () => ({
    __esModule: true,
    useLinkStatus: () => ({ pending: false }),
    default: ({ prefetch, ...props }: React.ComponentProps<"a"> & { prefetch?: boolean }) => <a {...props} />,
}));
jest.mock("@/contexts/LanguageContext", () => ({
    useLanguage: () => ({ language: "ar", setLanguage: jest.fn(), t: (key: string) => key }),
}));
jest.mock("@/contexts/MarketContext", () => ({
    useMarket: () => ({ market: "egx", setMarket: jest.fn(), country: "EG", exchange: "EGX" }),
}));
jest.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ user: null }) }));
jest.mock("@/contexts/ThemeContext", () => ({ useTheme: () => ({ theme: "dark" }) }));
jest.mock("@/contexts/SupportChatContext", () => ({ useOptionalSupportChat: () => null }));
jest.mock("@/components/PortfolioHeaderChip", () => () => null);
jest.mock("@/components/NotificationBell", () => () => null);
jest.mock("@/components/QuickProfitGuideModal", () => () => null);
jest.mock("@/lib/api", () => ({ searchSymbols: jest.fn() }));

test("visible server navigation survives a suspended query observer", () => {
    const html = renderToString(<><MobileBottomNav /><Header /></>);
    expect(html).toContain('aria-label="التنقّل الرئيسي"');
    expect(html).toContain("header-stable");
    expect(html).toContain("الرئيسية");
});
