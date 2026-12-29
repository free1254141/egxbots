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

test("phone explore layout has search and top tabs, filters show top-10 results, no long stock list", () => {
    expect(source).toContain("استكشف السوق");
    expect(source).toContain("ابحث باسم السهم أو الرمز");
    for (const tab of ["الأسهم", "تحليلاتنا", "أدواتنا", "نبض السوق", "الأخبار"]) {
        expect(source).toContain(tab);
    }
    expect(source).toContain("الأكثر سيولة");
    // Prices refresh once a day, so no long price list on the phone: each
    // filter shows only its top 10. The default chip is the bear/bull
    // trap detector, not a ranked "smart picks" list.
    expect(source).toContain('useState<"traps" | "liquid" | "gainers" | "losers" | "watchlist">("traps")');
    expect(source).toContain("مصائد الدببة والثيران");
    expect(source).not.toContain("الأقوى تحليليًا");
    expect(source).not.toContain("smartScore");
    expect(source).toContain('mobileTab === "stocks" ? <TrapDetector /> : null');
    expect(source).toContain("topMobileStocks");
    expect(source).toContain(".slice(0, 10)");
    expect(source).toContain("نتيجة الفلتر");
    expect(source).toContain("filteredMobileStocks");
    expect(source).toContain('stocks={stockFilter === "traps" ? mobileStocks : filteredMobileStocks}');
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

test("phone tools tab leads with the web scanner pair: unusual activity and trap detector", () => {
    expect(source).toContain('import UnusualActivity from "@/components/UnusualActivity"');
    expect(source).toContain('import TrapDetector from "@/components/TrapDetector"');
    // Rendered only when the tools tab is open, phone-only, so other tabs
    // and desktop never fetch them.
    expect(source).toContain('{mobileTab === "tools" && (');
    expect(source).toContain('aria-label={isAr ? "أدوات السكانر" : "Scanner tools"}');
    expect(source).toContain("<UnusualActivity />");
    expect(source).toContain("<TrapDetector />");
});

test("phone explore header shows clickable EGX index cards from existing page data", () => {
    // Egypt market only, under the delayed-prices notice and above the tabs.
    expect(source).toContain('{market === "egx" && (');
    expect(source).toContain("مؤشرات البورصة");
    const noticeIdx = source.indexOf("الأسعار متأخرة");
    const cardsIdx = source.indexOf("مؤشرات البورصة");
    const tabsIdx = source.indexOf('aria-label={isAr ? "أقسام السوق"');
    expect(noticeIdx).toBeGreaterThan(-1);
    expect(cardsIdx).toBeGreaterThan(noticeIdx);
    expect(tabsIdx).toBeGreaterThan(cardsIdx);
    // Values reuse the page's market-status payload; no extra request.
    expect(source).toContain("points={data?.egx30}");
    expect(source).toContain("points={data?.egx100}");
    expect(source).toContain("stats={egx30Stats}");
    expect(source).toContain("stats={egx100Stats}");
    // Use the appropriate existing chart on the same page, not a stock
    // detail page or a generic directory. Unsupported EGX70 is not mounted.
    const frame = source.slice(cardsIdx, tabsIdx);
    expect(frame).toContain('grid-cols-2');
    expect(frame).toContain('onOpen={() => openMobileIndex("egx30")}');
    expect(frame).toContain('onOpen={() => openMobileIndex("egx100")}');
    expect(frame).not.toContain('symbol="EGX70"');
    expect(frame).not.toContain('href="/stocks');
    expect(source).toContain('setActiveTab(index)');
    expect(source).toContain('setMobileTab("analysis")');
    expect(source).toContain('aria-controls="market-chart"');
    expect(source).toContain('disabled={!available}');
    expect(source).toContain('chart?.scrollIntoView({ behavior: "smooth", block: "start" })');
    expect(source).toContain('tabVis("analysis")');
    expect(source).not.toContain("/blogs/egx30");
});
