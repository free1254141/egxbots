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

test("phone explore layout has search, top tabs, and a price/change stock list", () => {
    expect(source).toContain("استكشف السوق");
    expect(source).toContain("ابحث باسم السهم أو الرمز");
    for (const tab of ["الأسهم", "تحليلاتنا", "أدواتنا", "نبض السوق", "الأخبار"]) {
        expect(source).toContain(tab);
    }
    expect(source).toContain("الأكثر سيولة");
    expect(source).toContain("visibleMobileStocks");
    // Desktop keeps every section visible regardless of the phone tab.
    expect(source).toContain('mobileTab === tab ? "" : "hidden md:block"');
});
