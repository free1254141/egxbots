import {
  getPublicGccMetalsDirectory,
  getPublicGccMetalsDirectoryWeekly,
  getPublicGccMetalsDirectoryWithPrices,
  getPublicStockDirectory,
  getPublicStockDirectoryWeekly,
  getPublicTasiStockDirectory,
  getPublicTasiStockDirectoryWeekly,
} from "../stock-directory";
import { DAILY_CACHE_TAGS } from "@/lib/cache/daily";
import { fetchHfPublicJson } from "@/lib/hf-public-read";
import { getMarketSupabaseClient } from "@/lib/supabase/route-data";
const nextConfig: {
  headers: () => Promise<Array<any>>;
} = require("../../../../next.config.js");
const {
  getPathMatch,
} = require("next/dist/shared/lib/router/utils/path-match");

jest.mock("server-only", () => ({}));
jest.mock("@/lib/hf-public-read", () => ({
  fetchHfPublicJson: jest.fn(async (path: string) => ({
    stocks: path.includes("gcc-metals")
      ? [{ symbol: "COMI", exchange: "QSE" }]
      : [{ symbol: "COMI", exchange: "EGX" }],
  })),
}));
jest.mock("@/lib/supabase/route-data", () => ({
  getPublicMarketClient: jest.fn(),
  getMarketSupabaseClient: jest.fn(),
}));
jest.mock("next/cache", () => ({
  unstable_cache: (
    fn: (...args: any[]) => any,
    _keys: string[],
    options?: any,
  ) => Object.assign(fn, { cacheOptions: options }),
}));

function options(fn: unknown) {
  return (fn as { cacheOptions?: Record<string, unknown> }).cacheOptions;
}

test("daily directory caches are tagged and expire within a day; related-link caches remain weekly and untagged", () => {
  for (const daily of [
    getPublicStockDirectory,
    getPublicTasiStockDirectory,
    getPublicGccMetalsDirectory,
  ]) {
    expect(options(daily)).toMatchObject({
      revalidate: 86400,
      tags: [DAILY_CACHE_TAGS.symbols],
    });
  }
  for (const weekly of [
    getPublicStockDirectoryWeekly,
    getPublicTasiStockDirectoryWeekly,
    getPublicGccMetalsDirectoryWeekly,
  ]) {
    expect(options(weekly)).toEqual({ revalidate: 604800 });
  }
});

test("GCC quote pages invalidate on both the symbol-list and daily-price pipeline", () => {
  expect(options(getPublicGccMetalsDirectoryWithPrices)).toMatchObject({
    revalidate: 86400,
    tags: [DAILY_CACHE_TAGS.symbols, DAILY_CACHE_TAGS.market],
  });
});

test("daily and weekly HF fetches have distinct cache keys, with daily market/symbol tags on the priced payload", async () => {
  jest.clearAllMocks();
  await getPublicStockDirectory();
  await getPublicStockDirectoryWeekly();
  await getPublicGccMetalsDirectoryWithPrices();
  expect(fetchHfPublicJson).toHaveBeenNthCalledWith(
    1,
    "/api/public/stock-directory?market=egx&cache_scope=daily-symbols-v1",
    86400,
    5000,
    [DAILY_CACHE_TAGS.symbols],
  );
  expect(fetchHfPublicJson).toHaveBeenNthCalledWith(
    2,
    "/api/public/stock-directory?market=egx&cache_scope=weekly-related-v1",
    604800,
    5000,
    undefined,
  );
  expect(fetchHfPublicJson).toHaveBeenNthCalledWith(
    3,
    "/api/public/gcc-metals-directory?cache_scope=daily-market-symbols-v1",
    86400,
    5000,
    [DAILY_CACHE_TAGS.symbols, DAILY_CACHE_TAGS.market],
  );
});

test("weekly empty source fallback stays available, while daily tagged directories fail closed", async () => {
  const query: any = {};
  for (const method of ["select", "eq", "order", "limit", "in"])
    query[method] = () => query;
  query.then = (resolve: (value: any) => unknown) =>
    Promise.resolve({ data: [], error: null }).then(resolve);
  (getMarketSupabaseClient as jest.Mock).mockReturnValue({ from: () => query });
  (fetchHfPublicJson as jest.Mock)
    .mockResolvedValueOnce({ stocks: [] })
    .mockResolvedValueOnce({ stocks: [] });

  const weeklyTasi = await getPublicTasiStockDirectoryWeekly();
  expect(weeklyTasi.length).toBeGreaterThan(0);
  await expect(getPublicTasiStockDirectory()).rejects.toThrow(
    "Unable to load a complete public TASI stock directory",
  );

  (fetchHfPublicJson as jest.Mock)
    .mockResolvedValueOnce({ stocks: [] })
    .mockResolvedValueOnce({ stocks: [] });
  expect(await getPublicGccMetalsDirectoryWeekly()).toEqual([]);
  await expect(getPublicGccMetalsDirectory()).rejects.toThrow(
    "Unable to load a complete public GCC and metals directory",
  );
});

test("weekly GCC preserves graceful fallback for thrown and rejected database calls; daily stays strict", async () => {
  const fetchHf = fetchHfPublicJson as jest.Mock;
  const client = getMarketSupabaseClient as jest.Mock;
  fetchHf
    .mockResolvedValueOnce({ stocks: [] })
    .mockResolvedValueOnce({ stocks: [] })
    .mockResolvedValueOnce({ stocks: [] })
    .mockResolvedValueOnce({ stocks: [] });
  client.mockImplementationOnce(() => { throw new Error("client unavailable"); });
  client.mockImplementationOnce(() => { throw new Error("client unavailable"); });
  const query: any = {};
  for (const method of ["select", "eq", "order", "limit", "in"])
    query[method] = () => query;
  query.then = (resolve: (value: any) => unknown, reject: (reason: any) => unknown) =>
    Promise.reject(new Error("database unavailable")).then(resolve, reject);
  client.mockReturnValueOnce({ from: () => query });
  client.mockReturnValueOnce({ from: () => query });
  await expect(getPublicGccMetalsDirectoryWeekly()).resolves.toEqual([]);
  await expect(getPublicGccMetalsDirectory()).rejects.toThrow("client unavailable");
  await expect(getPublicGccMetalsDirectoryWeekly()).resolves.toEqual([]);
  await expect(getPublicGccMetalsDirectory()).rejects.toThrow("database unavailable");
});

test("priced GCC fallback uses one HF attempt and a direct database snapshot", async () => {
  const queryFor = (data: any[]) => {
    const query: any = {};
    for (const method of ["select", "in", "eq", "order", "limit"])
      query[method] = () => query;
    query.then = (resolve: (value: any) => unknown) =>
      Promise.resolve({ data, error: null }).then(resolve);
    return query;
  };
  (fetchHfPublicJson as jest.Mock)
    .mockClear()
    .mockResolvedValueOnce({ stocks: [] });
  (getMarketSupabaseClient as jest.Mock).mockReturnValue({
    from: (table: string) =>
      table === "stocks"
        ? queryFor([{ symbol: "QNBK", exchange: "QSE", name: "QNB" }])
        : queryFor([]),
  });

  const rows = await getPublicGccMetalsDirectoryWithPrices();
  expect(rows).toMatchObject([
    { symbol: "QNBK", exchange: "QSE", close: null },
  ]);
  expect(fetchHfPublicJson).toHaveBeenCalledTimes(1);
  expect(fetchHfPublicJson).toHaveBeenCalledWith(
    "/api/public/gcc-metals-directory?cache_scope=daily-market-symbols-v1",
    86400,
    5000,
    [DAILY_CACHE_TAGS.symbols, DAILY_CACHE_TAGS.market],
  );
});

test("CDN policy keeps stock detail/weekly overview routes separate from daily public directories", async () => {
  const headers = await nextConfig.headers();
  const dailySymbols = headers.find(
    (rule: any) => rule.source === "/(stocks|markets/saudi)",
  );
  const dailyMarket = headers.find(
    (rule: any) =>
      rule.source === "/(markets/uae|markets/qatar|markets/gold-silver)",
  );
  const weeklyMarketIndex = headers.find(
    (rule: any) => rule.source === "/markets",
  );
  const sitemapHeader = headers.find(
    (rule: any) => rule.source === "/sitemap.xml",
  );
  const oldWeeklyRoot = headers.find(
    (rule: any) =>
      rule.source === "/(chart|scanner/ai|scanner/market|blogs|dividends)",
  );
  const oldWeeklyChildren = headers.find(
    (rule: any) => rule.source === "/(blogs|dividends)/:path*",
  );
  expect(dailySymbols?.headers).toContainEqual({
    key: "Vercel-Cache-Tag",
    value: "daily-symbols",
  });
  expect(dailyMarket?.headers).toContainEqual({
    key: "Vercel-Cache-Tag",
    value: "daily-symbols,daily-market-data",
  });
  expect(dailyMarket?.headers).toContainEqual({
    key: "Vercel-CDN-Cache-Control",
    value:
      "public, s-maxage=86400, stale-while-revalidate=3600, stale-if-error=604800",
  });
  expect(weeklyMarketIndex?.headers).toContainEqual({
    key: "Vercel-CDN-Cache-Control",
    value:
      "public, s-maxage=604800, stale-while-revalidate=2592000, stale-if-error=2592000",
  });
  expect(oldWeeklyRoot?.headers).toContainEqual({
    key: "Vercel-CDN-Cache-Control",
    value:
      "public, s-maxage=604800, stale-while-revalidate=2592000, stale-if-error=2592000",
  });
  expect(oldWeeklyChildren?.headers).toEqual(oldWeeklyRoot?.headers);
  expect(sitemapHeader?.headers).toContainEqual({
    key: "Vercel-Cache-Tag",
    value: "daily-symbols,daily-public-reports",
  });
  expect(
    headers.some(
      (rule: any) =>
        rule.source.includes("markets/:path*") && rule !== weeklyMarketIndex,
    ),
  ).toBe(false);
  expect(getPathMatch("/(stocks|markets/saudi)")("/stocks")).toBeTruthy();
  expect(getPathMatch("/(stocks|markets/saudi)")("/stocks/COMI")).toBeFalsy();
  expect(getPathMatch("/stocks/:symbol*")("/stocks/COMI")).toBeTruthy();
  expect(
    getPathMatch("/(markets/uae|markets/qatar|markets/gold-silver)")(
      "/markets/uae",
    ),
  ).toBeTruthy();
  expect(getPathMatch("/markets")("/markets")).toBeTruthy();
  expect(
    getPathMatch("/(blogs|dividends)/:path*")("/blogs/egx33-guide"),
  ).toBeTruthy();
  expect(
    getPathMatch("/(blogs|dividends)/:path*")("/dividends/tasi"),
  ).toBeTruthy();
});
