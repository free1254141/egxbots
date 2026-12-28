/** @jest-environment jsdom */
import React from "react";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { usePathname } from "next/navigation";
import MobileBottomNav from "../MobileBottomNav";
import Header from "../Header";
import PwaInstallPrompt from "../PwaInstallPrompt";
import { ANDROID_APK_URL } from "@/lib/android-download";
import TradeStrategyTabs, { strategyFromTab, tradeViewFromQuery } from "../TradeStrategyTabs";

const mockRouter = { push: jest.fn(), replace: jest.fn() };
let mockUser: { id: string } | null = null;
let mockMarket: "egx" | "tasi" | "adx" = "egx";
let mockDelayedQuery: Promise<void> | null = null;
jest.mock("next/navigation", () => ({
    usePathname: jest.fn(),
    useSearchParams: () => {
        if (mockDelayedQuery) throw mockDelayedQuery;
        return new URLSearchParams(location.search);
    },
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
    useMarket: () => ({
        market: mockMarket,
        setMarket: jest.fn(),
        country: mockMarket === "tasi" ? "SA" : "EG",
        exchange: mockMarket.toUpperCase(),
        isSaudi: mockMarket === "tasi",
        isUae: mockMarket === "adx",
        isGccChatOnly: mockMarket === "adx",
    }),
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
    expect(within(nav).getAllByRole("link").map((a) => a.getAttribute("href"))).toEqual([
        "/", "/profile#account", "/scanner/backtests?tab=bots", "/scanner/market",
    ]);
    expect(within(nav).getByRole("button", { name: "المزيد" })).not.toBeNull();
    expect(within(nav).getAllByRole("link", { name: "حسابي" })).toHaveLength(1);
    expect(within(nav).getByRole("link", { name: "الفرص" }).getAttribute("aria-current")).toBe("page");
    pathname.mockReturnValue("/admin/chat-verification");
    view.rerender(<MobileBottomNav />);
    expect(screen.queryByRole("navigation")).toBeNull();
});

test("technical scanner is not a trade", () => {
    jest.mocked(usePathname).mockReturnValue("/scanner/technical");
    render(<MobileBottomNav />);
    expect(screen.getByRole("link", { name: "الفرص" }).hasAttribute("aria-current")).toBe(false);
});

test("More stays non-modal and closes from a navigation link, toggle or Escape", () => {
    // On /chat, the header mounts only while its menu/search is open.
    jest.mocked(usePathname).mockReturnValue("/chat");
    render(<><MobileBottomNav /><Header /></>);
    const nav = screen.getByRole("navigation");
    const more = screen.getByRole("button", { name: "المزيد" });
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
        const install = screen.getByRole("dialog", { name: "ثبّت ARTORO وخلي السوق يوصلك" });
        expect(within(install).getByText(/إشعارات الأسهم والإفصاحات/)).not.toBeNull();
        expect(within(install).getByText(/ربط الإشعارات بيتم تلقائيًا/)).not.toBeNull();
        expect(within(install).getByRole("button", { name: "لاحقًا" })).not.toBeNull();
        const download = within(install).getByRole("link", { name: "تحميل تطبيق ARTORO الآن" });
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

test("account tab selects حسابي on profile hashes", () => {
    jest.mocked(usePathname).mockReturnValue("/profile");
    history.replaceState({}, "", "/profile#portfolio");
    try {
        render(<MobileBottomNav />);
        const nav = screen.getByRole("navigation");
        expect(within(nav).queryByRole("link", { name: "المحفظة" })).toBeNull();
        expect(within(nav).getByRole("link", { name: "حسابي" }).getAttribute("aria-current")).toBe("page");
    } finally {
        history.replaceState({}, "", "/");
    }
});

test("bottom nav: home first, More far left, no portfolio tab", () => {
    jest.mocked(usePathname).mockReturnValue("/");
    render(<MobileBottomNav />);
    const nav = screen.getByRole("navigation");
    expect(within(nav).getAllByRole("link").map((a) => a.textContent)).toEqual([
        "الرئيسية", "حسابي", "الفرص", "السوق",
    ]);
    expect(within(nav).getByRole("link", { name: "الرئيسية" }).getAttribute("aria-current")).toBe("page");
    expect(within(nav).queryByRole("link", { name: "المحفظة" })).toBeNull();
    const slots = Array.from(nav.querySelectorAll("a,button")).map((el) => el.textContent);
    expect(slots).toEqual(["الرئيسية", "حسابي", "الفرص", "السوق", "المزيد"]);
});

test.each([
    ["closed", "closed"], ["all", "all"], ["calendar", "calendar"],
    ["active", "active"], ["unknown", "active"], [null, "active"],
])("notification strategy view %s selects %s", (view, expected) => {
    expect(tradeViewFromQuery(view)).toBe(expected);
});

test("pricing puts the Android install launcher in document flow and keeps the same download dialog", () => {
    jest.mocked(usePathname).mockReturnValue("/pricing");
    const ua = jest.spyOn(navigator, "userAgent", "get").mockReturnValue("Android Chrome");
    const originalMatchMedia = window.matchMedia;
    window.matchMedia = jest.fn().mockReturnValue({ matches: false });
    localStorage.removeItem("artoro_pwa_dismissed");
    try {
        const view = render(<><div id="pricing-utility-slot" /><PwaInstallPrompt /></>);
        const slot = view.container.querySelector("#pricing-utility-slot") as HTMLElement;
        const button = within(slot).getByRole("button", { name: "تثبيت ARTORO" });
        expect(view.container.querySelector(".artoro-install-launcher")).toBeNull();
        expect(slot.querySelector(".pricing-inline-install")).not.toBeNull();
        expect(button.classList.contains("pricing-utility-action")).toBe(true);
        fireEvent.click(button);
        const dialog = screen.getByRole("dialog", { name: "ثبّت ARTORO وخلي السوق يوصلك" });
        expect(within(dialog).getByRole("link", {name: "تحميل تطبيق ARTORO الآن"}).getAttribute("href")).toBe(ANDROID_APK_URL);
        fireEvent.keyDown(document, {key: "Escape"});
        expect(screen.queryByRole("dialog")).toBeNull();
    } finally {
        ua.mockRestore();
        window.matchMedia = originalMatchMedia;
    }
});


test("pricing keeps the installer out of loading and checkout, then mounts it when plans return", async () => {
    jest.mocked(usePathname).mockReturnValue("/pricing");
    const ua = jest.spyOn(navigator, "userAgent", "get").mockReturnValue("Android Chrome");
    const originalMatchMedia = window.matchMedia;
    window.matchMedia = jest.fn().mockReturnValue({ matches: false });
    localStorage.removeItem("artoro_pwa_dismissed");
    try {
        const view = render(<><PwaInstallPrompt key="pwa" /></>);
        expect(screen.queryByRole("button", { name: "تثبيت ARTORO" })).toBeNull();
        view.rerender(<><PwaInstallPrompt key="pwa" /><div id="pricing-utility-slot" key="slot" /></>);
        expect(await screen.findByRole("button", { name: "تثبيت ARTORO" })).not.toBeNull();
        view.rerender(<><PwaInstallPrompt key="pwa" /></>);
        expect(screen.queryByRole("button", { name: "تثبيت ARTORO" })).toBeNull();
        view.rerender(<><PwaInstallPrompt key="pwa" /><div id="pricing-utility-slot" key="returned-slot" /></>);
        expect(await screen.findByRole("button", { name: "تثبيت ARTORO" })).not.toBeNull();
        expect(view.container.querySelector(".artoro-install-launcher")).toBeNull();
    } finally {
        ua.mockRestore();
        window.matchMedia = originalMatchMedia;
    }
});


test("deferred query hydration does not suspend persistent nav and updates tab on resolution", async () => {
    const pathname = jest.mocked(usePathname);
    pathname.mockReturnValue("/scanner/backtests");
    history.replaceState({}, "", "/scanner/backtests?tab=similarity");
    const originalResizeObserver = globalThis.ResizeObserver;
    globalThis.ResizeObserver = class {
        observe() {}
        unobserve() {}
        disconnect() {}
    };
    let resolveQuery!: () => void;
    mockDelayedQuery = new Promise<void>((resolve) => { resolveQuery = resolve; });
    let view: ReturnType<typeof render> | undefined;
    try {
        view = render(<><MobileBottomNav /><Header /></>);
        const nav = screen.getByRole("navigation", { name: "التنقّل الرئيسي" });
        const desktop = view.container.querySelector("header");
        expect(desktop).not.toBeNull();
        // Both visible shells are present while the query-only observers suspend.
        // Don't flash an incorrect selection for a direct Similarity URL.
        expect(within(nav).getByRole("link", { name: "الفرص" }).hasAttribute("aria-current")).toBe(false);
        await act(async () => {
            mockDelayedQuery = null;
            resolveQuery();
        });
        expect(within(nav).getByRole("link", { name: "الفرص" }).hasAttribute("aria-current")).toBe(false);

        // Next's query subscription changes without a path change.
        history.replaceState({}, "", "/scanner/backtests?tab=bots");
        view.rerender(<><MobileBottomNav /><Header /></>);
        expect(within(nav).getByRole("link", { name: "الفرص" }).getAttribute("aria-current")).toBe("page");
        history.replaceState({}, "", "/scanner/backtests?tab=backtests");
        view.rerender(<><MobileBottomNav /><Header /></>);
        expect(within(nav).getByRole("link", { name: "الفرص" }).hasAttribute("aria-current")).toBe(false);
        expect(view.container.querySelector("header")).toBe(desktop);

        // Cross-route state must not carry a stale query observation.
        pathname.mockReturnValue("/");
        history.replaceState({}, "", "/");
        view.rerender(<><MobileBottomNav /><Header /></>);
        expect(within(nav).getByRole("link", { name: "الرئيسية" }).getAttribute("aria-current")).toBe("page");
    } finally {
        mockDelayedQuery = null;
        resolveQuery();
        view?.unmount();
        history.replaceState({}, "", "/");
        globalThis.ResizeObserver = originalResizeObserver;
    }
});



test("Saudi similarity redirect waits for query observation and reacts to query-only navigation", async () => {
    jest.mocked(usePathname).mockReturnValue("/scanner/backtests");
    mockMarket = "tasi";
    const originalResizeObserver = globalThis.ResizeObserver;
    globalThis.ResizeObserver = class {
        observe() {}
        unobserve() {}
        disconnect() {}
    };
    mockRouter.replace.mockClear();
    history.replaceState({}, "", "/scanner/backtests?tab=similarity");
    let resolveQuery!: () => void;
    mockDelayedQuery = new Promise<void>((resolve) => { resolveQuery = resolve; });
    let view: ReturnType<typeof render> | undefined;
    try {
        view = render(<Header />);
        expect(mockRouter.replace).not.toHaveBeenCalled();
        await act(async () => {
            mockDelayedQuery = null;
            resolveQuery();
        });
        expect(mockRouter.replace).toHaveBeenCalledWith("/scanner/backtests?tab=bots");
        mockRouter.replace.mockClear();

        history.replaceState({}, "", "/scanner/backtests?tab=bots");
        view.rerender(<Header />);
        expect(mockRouter.replace).not.toHaveBeenCalled();

        history.replaceState({}, "", "/scanner/backtests?tab=similarity");
        view.rerender(<Header />);
        expect(mockRouter.replace).toHaveBeenCalledWith("/scanner/backtests?tab=bots");
    } finally {
        mockDelayedQuery = null;
        resolveQuery();
        view?.unmount();
        mockMarket = "egx";
        mockRouter.replace.mockClear();
        history.replaceState({}, "", "/");
        globalThis.ResizeObserver = originalResizeObserver;
    }
});

test("Gulf restricted route redirects independently of a suspended query observer", () => {
    jest.mocked(usePathname).mockReturnValue("/scanner/backtests");
    mockMarket = "adx";
    const originalResizeObserver = globalThis.ResizeObserver;
    globalThis.ResizeObserver = class {
        observe() {}
        unobserve() {}
        disconnect() {}
    };
    mockRouter.replace.mockClear();
    mockDelayedQuery = new Promise<void>(() => undefined);
    try {
        const view = render(<Header />);
        expect(mockRouter.replace).toHaveBeenCalledWith("/disclosures");
        view.unmount();
    } finally {
        mockMarket = "egx";
        mockDelayedQuery = null;
        mockRouter.replace.mockClear();
        globalThis.ResizeObserver = originalResizeObserver;
    }
});
