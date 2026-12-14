/** @jest-environment jsdom */
import React from "react";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { usePathname } from "next/navigation";
import MobileBottomNav from "../MobileBottomNav";
import TradeStrategyTabs, { strategyFromTab } from "../TradeStrategyTabs";

jest.mock("next/navigation", () => ({ usePathname: jest.fn(), useSearchParams: () => new URLSearchParams(location.search) }));
jest.mock("@/contexts/LanguageContext", () => ({ useLanguage: () => ({ language: "ar" }) }));

test("marks scanner paths as Trades and does not show member navigation in admin", () => {
    const pathname = jest.mocked(usePathname);
    pathname.mockReturnValue("/scanner/backtests");
    const view = render(<MobileBottomNav />);
    const nav = screen.getByRole("navigation", { name: "التنقّل الرئيسي" });
    expect(nav.getAttribute("dir")).toBe("rtl");
    expect(within(nav).getAllByRole("link")).toHaveLength(5);
    expect(within(nav).getByRole("link", { name: "الصفقات" }).getAttribute("aria-current")).toBe("page");
    pathname.mockReturnValue("/admin/chat-verification");
    view.rerender(<MobileBottomNav />);
    expect(screen.queryByRole("navigation")).toBeNull();
});

test("technical scanner is not a trade and More opens the site menu", () => {
    jest.mocked(usePathname).mockReturnValue("/scanner/technical");
    const open = jest.fn();
    window.addEventListener("open-site-menu", open, { once: true });
    render(<MobileBottomNav />);
    expect(screen.getByRole("link", { name: "الصفقات" }).hasAttribute("aria-current")).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "المزيد" }));
    expect(open).toHaveBeenCalledTimes(1);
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
