/** @jest-environment jsdom */
import React from "react";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { usePathname } from "next/navigation";
import MobileBottomNav from "../MobileBottomNav";
import Header from "../Header";
import PwaInstallPrompt from "../PwaInstallPrompt";
import { ANDROID_APK_URL } from "@/lib/android-download";
import TradeStrategyTabs, { strategyFromTab } from "../TradeStrategyTabs";

const mockRouter = { push: jest.fn(), replace: jest.fn() };
let mockUser: { id: string } | null = null;
jest.mock("next/navigation", () => ({
    usePathname: jest.fn(),
    useSearchParams: () => new URLSearchParams(location.search),
    useRouter: () => mockRouter,
}));
jest.mock("next/link", () => ({
    __esModule: true,
    useLinkStatus: () => ({ pending: false }),
    default: ({ prefetch, onClick, ...props }: React.ComponentProps<"a"> & { prefetch?: boolean }) => (
        <a {...props} onClick={(event) => { onClick?.(event); event.preventDefault(); }} />
    ),
}));
jest.mock("@/contexts/LanguageContext", () => ({
    useLanguage: () => ({ language: "ar", setLanguage: jest.fn(), t: (key: string) => key }),
}));
jest.mock("@/contexts/MarketContext", () => ({
    useMarket: () => ({ market: "egx", setMarket: jest.fn(), country: "EG", exchange: "EGX" }),
}));
jest.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ user: mockUser }) }));
jest.mock("@/contexts/ThemeContext", () => ({ useTheme: () => ({ theme: "dark" }) }));
jest.mock("@/components/PortfolioHeaderChip", () => () => null);
jest.mock("@/components/NotificationBell", () => () => null);
jest.mock("@/components/QuickProfitGuideModal", () => () => null);
jest.mock("@/lib/api", () => ({ searchSymbols: jest.fn() }));

test("marks scanner paths as Opportunities and does not show member navigation in admin", () => {
    const pathname = jest.mocked(usePathname);
    pathname.mockReturnValue("/scanner/backtests");
    const view = render(<MobileBottomNav />);
    const nav = screen.getByRole("navigation", { name: "التنقّل الرئيسي" });
    expect(nav.getAttribute("dir")).toBe("rtl");
    expect(within(nav).getAllByRole("link")).toHaveLength(4);
    expect(within(nav).getAllByRole("link")[0].getAttribute("href")).toBe("/profile#account");
    expect(within(nav).queryByRole("link", { name: "الرئيسية" })).toBeNull();
    expect(within(nav).queryByRole("link", { name: "محفظتي" })).toBeNull();
    expect(within(nav).getAllByRole("link", { name: "حسابي" })).toHaveLength(1);
    expect(within(nav).getByRole("link", { name: "الفرص" }).getAttribute("aria-current")).toBe("page");
    pathname.mockReturnValue("/admin/chat-verification");
    view.rerender(<MobileBottomNav />);
    expect(screen.queryByRole("navigation")).toBeNull();
});

test("technical scanner is not a trade and More opens the site menu", () => {
    jest.mocked(usePathname).mockReturnValue("/scanner/technical");
    const open = jest.fn();
    window.addEventListener("open-site-menu", open, { once: true });
    render(<MobileBottomNav />);
    expect(screen.getByRole("link", { name: "الفرص" }).hasAttribute("aria-current")).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "المزيد" }));
    expect(open).toHaveBeenCalledTimes(1);
});

test("More stays non-modal and closes from a navigation link, toggle or Escape", () => {
    // On /chat, the header mounts only while its menu/search is open.
    jest.mocked(usePathname).mockReturnValue("/chat");
    render(<><MobileBottomNav /><Header /></>);
    const nav = screen.getByRole("navigation");
    const more = within(nav).getByRole("button", { name: "المزيد" });
    const openMenu = () => {
        fireEvent.click(more);
        return screen.getByRole("dialog", { name: "المزيد" });
    };

    const menu = openMenu();
    expect(menu.hasAttribute("aria-modal")).toBe(false);
    expect(document.activeElement).toBe(within(menu).getByRole("button", { name: "إغلاق القائمة" }));
    fireEvent.click(within(nav).getByRole("link", { name: "حسابي" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByRole("navigation")).toBe(nav);

    openMenu();
    fireEvent.click(more);
    expect(screen.queryByRole("dialog")).toBeNull();

    openMenu();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(more);

    const search = within(openMenu()).getByRole("button", { name: "بحث عن سهم" });
    fireEvent.click(search);
    expect(screen.getByRole("textbox")).not.toBeNull();
    fireEvent.click(within(nav).getByRole("link", { name: "حسابي" }));
    expect(screen.queryByRole("textbox")).toBeNull();
});

test("Trades' upper navigation is desktop-only in the markup itself", () => {
    const originalResizeObserver = globalThis.ResizeObserver;
    globalThis.ResizeObserver = class {
        observe() {}
        unobserve() {}
        disconnect() {}
    };
    const pathname = jest.mocked(usePathname);
    pathname.mockReturnValue("/scanner/backtests");
    const view = render(<><MobileBottomNav /><Header /></>);
    expect(screen.getByRole("navigation", { name: "التنقّل الرئيسي" })).not.toBeNull();
    expect(view.container.querySelector("header > div")?.classList.contains("hidden")).toBe(true);
    expect(view.container.querySelector("header > div")?.classList.contains("md:flex")).toBe(true);
    pathname.mockReturnValue("/admin");
    view.rerender(<><MobileBottomNav /><Header /></>);
    expect(screen.queryByRole("navigation", { name: "التنقّل الرئيسي" })).toBeNull();
    expect(view.container.querySelector("header > div")?.classList.contains("hidden")).toBe(false);
    view.unmount();
    globalThis.ResizeObserver = originalResizeObserver;
});

test("shows exactly three strategy controls with comparison separate", () => {
    const onSelect = jest.fn();
    render(<TradeStrategyTabs selected="short_swings" isAr onSelect={onSelect} />);
    const group = screen.getByRole("group", { name: "استراتيجيات الصفقات" });
    expect(within(group).getAllByRole("button")).toHaveLength(3);
    expect(within(group).getByRole("button", { name: /قصيرة/ }).getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(within(group).getByRole("button", { name: /لحظية/ }));
    fireEvent.click(screen.getByRole("button", { name: "قارن أداء الاستراتيجيات" }));
    expect(onSelect.mock.calls).toEqual([["fast_scanner"], ["comparison"]]);
});

test.each([
    ["scanner_signals", "fast_scanner"], ["scanner", "fast_scanner"],
    ["fast_scanner", "fast_scanner"], ["short_swings", "short_swings"],
    ["comparison", "comparison"], ["bots", "medium_swings"], [null, "medium_swings"],
])("maps existing tab URL %s to %s", (input, expected) => {
    expect(strategyFromTab(input)).toBe(expected);
});

test("More shows the Android pilot link directly, even before sign-in", () => {
    const flag = process.env.NEXT_PUBLIC_ARTORO_PUSH_PILOT;
    process.env.NEXT_PUBLIC_ARTORO_PUSH_PILOT = "1";
    try {
        jest.mocked(usePathname).mockReturnValue("/chat");
        render(<><MobileBottomNav /><Header /></>);
        fireEvent.click(screen.getByRole("button", { name: "المزيد" }));
        const dialog = screen.getByRole("dialog", { name: "المزيد" });
        const pilot = within(dialog).getByRole("link", { name: "إشعارات التطبيق" });
        expect(pilot.getAttribute("href")).toBe("/profile/android-push");
        fireEvent.click(pilot);
        expect(screen.queryByRole("dialog")).toBeNull();
    } finally {
        if (flag === undefined) delete process.env.NEXT_PUBLIC_ARTORO_PUSH_PILOT;
        else process.env.NEXT_PUBLIC_ARTORO_PUSH_PILOT = flag;
    }
});


test("More and the Android install dialog point to the same bundled APK", () => {
    jest.mocked(usePathname).mockReturnValue("/");
    const android = jest.spyOn(navigator, "userAgent", "get").mockReturnValue("Android Chrome");
    const originalMatchMedia = window.matchMedia;
    const originalResizeObserver = globalThis.ResizeObserver;
    globalThis.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };
    window.matchMedia = jest.fn().mockReturnValue({ matches: false });
    try {
        render(<><MobileBottomNav /><Header /><PwaInstallPrompt /></>);
        fireEvent.click(screen.getByRole("button", { name: "المزيد" }));
        const more = screen.getByRole("dialog", { name: "المزيد" });
        const apk = within(more).getByRole("link", { name: /تحميل ARTORO/ });
        expect(apk.getAttribute("href")).toBe(ANDROID_APK_URL);
        expect(apk.getAttribute("download")).toBe("artoro.apk");

        fireEvent.click(within(more).getByRole("button", { name: "إغلاق القائمة" }));
        fireEvent.click(screen.getByRole("button", { name: "تثبيت ARTORO" }));
        const install = screen.getByRole("dialog", { name: "تثبيت ARTORO على أندرويد" });
        const download = within(install).getByRole("link", { name: "تحميل APK" });
        expect(download.getAttribute("href")).toBe(ANDROID_APK_URL);
        expect(download.getAttribute("download")).toBe("artoro.apk");
        fireEvent.keyDown(document, { key: "Escape" });
        expect(screen.queryByRole("dialog")).toBeNull();
    } finally {
        android.mockRestore();
        window.matchMedia = originalMatchMedia;
        globalThis.ResizeObserver = originalResizeObserver;
    }
});

test("Account stays selected inside the portfolio tab without a duplicate portfolio shortcut", () => {
    jest.mocked(usePathname).mockReturnValue("/profile");
    history.replaceState({}, "", "/profile#portfolio");
    try {
        render(<MobileBottomNav />);
        const nav = screen.getByRole("navigation");
        expect(within(nav).getByRole("link", { name: "حسابي" }).getAttribute("aria-current")).toBe("page");
        expect(within(nav).queryByRole("link", { name: "محفظتي" })).toBeNull();
    } finally {
        history.replaceState({}, "", "/");
    }
});

test("Notifications has a dedicated selected tab and its unread badge never appears on More", async () => {
    jest.mocked(usePathname).mockReturnValue("/profile/android-push");
    mockUser = { id: "A" };
    const originalFetch = global.fetch;
    global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => ({ unread: 12 }) });
    try {
        const view = render(<MobileBottomNav />);
        const nav = screen.getByRole("navigation");
        await act(async () => {
            window.dispatchEvent(new CustomEvent("artoro-inbox-count", { detail: 12 }));
        });
        const notifications = within(nav).getByRole("link", { name: "الإشعارات، 12 غير مقروءة" });
        expect(notifications.getAttribute("href")).toBe("/profile/android-push");
        expect(notifications.getAttribute("aria-current")).toBe("page");
        expect(within(notifications).getByText("9+")).toBeTruthy();
        expect(within(within(nav).getByRole("button", { name: "المزيد" })).queryByText("9+")).toBeNull();
        act(() => window.dispatchEvent(new CustomEvent("artoro-inbox-count", { detail: 0 })));
        expect(within(nav).getByRole("link", { name: "الإشعارات" })).toBeTruthy();
        act(() => window.dispatchEvent(new CustomEvent("artoro-inbox-count", { detail: 4 })));
        mockUser = null;
        view.rerender(<MobileBottomNav />);
        expect(within(nav).queryByText("4")).toBeNull();
        view.unmount();
    } finally {
        mockUser = null;
        global.fetch = originalFetch;
    }
});
