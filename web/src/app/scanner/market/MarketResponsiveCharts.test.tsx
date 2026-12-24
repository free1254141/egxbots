import { readFileSync } from "node:fs";
import { join } from "node:path";

const source = readFileSync(join(__dirname, "MarketClient.tsx"), "utf8");

test("index and correlation charts use mobile-first height and bounded axis labels", () => {
    expect(source).toContain('p-3 sm:p-6 shadow-sm sm:shadow-[4px_4px_0px_0px_rgba(0,0,0,1)]');
    expect(source).toContain('h-[200px] sm:h-[380px] min-w-0 w-full touch-pan-y');
    expect(source).toContain('h-[240px] sm:h-[280px] min-w-0 w-full touch-pan-y');
    expect(source).toContain("minTickGap={48}");
    expect(source).toContain("tickCount={4}");
    expect(source).toContain("width={42}");
    expect(source).toContain('notation: "compact"');
});

test("sector wheel is square on phones while keeping its desktop minimum, and timeline labels stay contained", () => {
    expect(source).toContain("aspect-square min-h-0");
    expect(source).toContain("sm:aspect-auto sm:min-h-[460px]");
    expect(source).toContain("min-w-0 flex-1 overflow-hidden text-ellipsis whitespace-nowrap");
    expect(source).toContain("flex flex-wrap items-center justify-between gap-2 px-3 sm:px-4");
});

test("liquidity treemap fits a phone viewport without horizontal overflow", () => {
    expect(source).toContain('h-[300px] sm:h-[400px] w-full min-w-0 overflow-hidden');
    expect(source).toContain("touch-manipulation");
});

test("phone explore layout has search and top tabs, filters scope search, no long stock list", () => {
    expect(source).toContain("استكشف السوق");
    expect(source).toContain("ابحث باسم السهم أو الرمز");
    for (const tab of ["الأسهم", "تحليلاتنا", "أدواتنا", "نبض السوق", "الأخبار"]) {
        expect(source).toContain(tab);
    }
    expect(source).toContain("الأكثر سيولة");
    // Prices refresh once a day, so no long price list on the phone: the
    // filter chips scope the search dropdown instead.
    expect(source).toContain("filteredMobileStocks");
    expect(source).toContain("stocks={filteredMobileStocks}");
    expect(source).toContain("بتتحدث مرة يوميًا");
    // Clear delayed-prices notice under the phone search.
    expect(source).toContain("الأسعار متأخرة");
    expect(source).toContain("مش أسعار لحظية");
    expect(source).toContain('role="note"');
    expect(source).not.toContain("visibleMobileStocks");
    expect(source).not.toContain("showAllStocks");
    expect(source).not.toContain("عرض كل الأسهم");
    // Search owns its state and shows a live dropdown, so typing never
    // re-renders the whole market page; Arabic variants still match.
    expect(source).toContain("MobileStockSearch");
    expect(source).toContain('role="listbox"');
    expect(source).toContain("normalizeSearchText");
    expect(source).not.toContain("stockQuery");
    // Index cards are desktop-only on the phone; filters take their place.
    expect(source).not.toContain('mobileTab === "stocks" ? "grid"');
    expect(source).toContain("متابعتي");
    // Desktop keeps every section visible regardless of the phone tab.
    expect(source).toContain('mobileTab === tab ? "" : "hidden md:block"');
});
