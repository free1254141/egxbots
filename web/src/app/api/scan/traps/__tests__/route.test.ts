/** @jest-environment node */
import { NextRequest } from "next/server";
import { getMarketSupabaseServiceClient } from "@/lib/supabase/route-data";
import { GET } from "../route";

jest.mock("next/cache", () => ({
  // No memoization in tests: each GET recomputes from the fake DB.
  unstable_cache: jest.fn((callback: any) => async () => callback()),
}));
jest.mock("@/lib/supabase/route-data", () => ({
  resolveRequestMarket: jest.fn(() => "egx"),
  getMarketExchange: jest.fn(() => "EGX"),
  getMarketExchanges: jest.fn(() => ["EGX"]),
  getMarketSupabaseServiceClient: jest.fn(),
}));
jest.mock("@/lib/cache/daily", () => ({
  DAILY_CACHE_TAGS: { market: "daily-market-data" },
  dailyCacheHeaders: jest.fn(() => ({
    "Cache-Control": "public, s-maxage=604800",
    "Vercel-Cache-Tag": "daily-market-data",
  })),
}));
jest.mock("@/lib/ai/stock-names", () => ({ CANONICAL_STOCK_NAMES: {} }));

function fakeSupabase(cacheAsOf: string, indicatorDate: string) {
  const datasets: Record<string, any[]> = {
    market_cache: [
      {
        cache_key: "scanner_traps_EGX",
        computed_at: "2026-12-24T15:00:00Z",
        payload: {
          asOf: cacheAsOf,
          bearTraps: [{ symbol: "OLDS", trapType: "BEAR_TRAP" }],
          bullTraps: [],
          totalBearTraps: 1,
          totalBullTraps: 0,
        },
      },
    ],
    stock_prices: [
      { symbol: "COMI", exchange: "EGX", date: indicatorDate, open: 98, high: 101, low: 95, close: 100 },
    ],
  };
  const indicatorRow = {
    symbol: "COMI", exchange: "EGX", date: indicatorDate, close: 100,
    change_pct: 1, rsi_14: 50, r_vol: 1.2, ema_20: 100, sma_20: 100,
    bb_upper: 105, bb_lower: 99, egx_ai_score: 0.5,
  };
  return {
    from: jest.fn((table: string) => {
      const chain: any = { _select: "" };
      chain.select = jest.fn((cols: string) => {
        chain._select = cols;
        return chain;
      });
      for (const method of ["in", "eq", "order"]) {
        chain[method] = jest.fn(() => chain);
      }
      chain.limit = jest.fn(async () => {
        if (table === "stock_technical_indicators") {
          return {
            data: chain._select === "date" ? [{ date: indicatorDate }] : [indicatorRow],
            error: null,
          };
        }
        return { data: datasets[table] || [], error: null };
      });
      return chain;
    }),
  };
}

const request = () =>
  new NextRequest("http://localhost/api/scan/traps?market=egx");

describe("GET /api/scan/traps freshness guard", () => {
  beforeEach(() => {
    jest.clearAllMocks();
    // Incident moment: Monday 2026-12-28 17:42 Cairo (UTC+2).
    jest.useFakeTimers({ doNotFake: ["setTimeout", "clearTimeout"] });
    jest.setSystemTime(new Date("2026-12-28T15:42:00Z"));
  });
  afterEach(() => jest.useRealTimers());

  test("stale cache row is recomputed live, not served as current", async () => {
    (getMarketSupabaseServiceClient as jest.Mock).mockReturnValue(
      fakeSupabase("2026-12-24", "2026-12-28")
    );
    const res = await GET(request());
    expect(res.status).toBe(200);
    const body = await res.json();
    expect(body.asOf).toBe("2026-12-28");
    expect(body.stale).toBe(false);
    expect(body.bearTraps.map((t: any) => t.symbol)).toEqual(["COMI"]);
  });

  test("fresh cache row is served from market_cache", async () => {
    (getMarketSupabaseServiceClient as jest.Mock).mockReturnValue(
      fakeSupabase("2026-12-28", "2026-12-28")
    );
    const res = await GET(request());
    const body = await res.json();
    expect(body.asOf).toBe("2026-12-28");
    expect(body.stale).toBe(false);
    expect(body.bearTraps.map((t: any) => t.symbol)).toEqual(["OLDS"]);
  });

  test("lagging indicators are marked stale with short CDN headers", async () => {
    (getMarketSupabaseServiceClient as jest.Mock).mockReturnValue(
      fakeSupabase("2026-12-24", "2026-12-24")
    );
    const res = await GET(request());
    const body = await res.json();
    expect(body.asOf).toBe("2026-12-24");
    expect(body.stale).toBe(true);
    expect(body.expectedSession).toBe("2026-12-28");
    expect(res.headers.get("cache-control")).toContain("s-maxage=300");
    expect(res.headers.get("cache-control")).not.toContain("604800");
  });
});
