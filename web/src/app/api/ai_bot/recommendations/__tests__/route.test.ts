import { NextRequest } from "next/server";

// The route caches its public snapshot through the Next.js Data Cache, which
// only exists inside a Next runtime. In Jest, call through directly so the
// masking/locking behaviour below is still exercised per request.
jest.mock("next/cache", () => ({
  unstable_cache: (fn: (...args: any[]) => any) => (...args: any[]) => fn(...args),
}));

const calls: string[] = [];
const FETCH_ROWS: Array<Record<string, unknown>> = [];

jest.mock("../../../../../lib/supabase/route-data", () => ({
  toNumber: (value: unknown, fallback = 0) => {
    const parsed = typeof value === "number" ? value : Number(value);
    return Number.isFinite(parsed) ? parsed : fallback;
  },
  getSupabaseServiceClient: () => ({
    from: (table: string) => {
      let ensured: Promise<{ data: unknown; error: unknown } | null> | null = null;
      const ensure = () => {
        if (!ensured) {
          ensured = (async () => {
            calls.push(`from:${table}`);
            try {
              const res = await globalThis.fetch("https://example.supabase.co/rest/v1/x");
              const rows = await res.json();
              // The endpoint now refreshes open quotes from stock_prices. Keep
              // the fixture's recommendation and quote schemas independent.
              const data = table === "stock_prices" ? rows.map((row: any) => ({
                symbol: row.symbol, exchange: row.exchange, close: row.last_close,
                date: new Date().toISOString().slice(0, 10), volume: 100,
              })) : rows;
              return { data, error: null };
            } catch (err: any) {
              return { data: null, error: err };
            }
          })();
        }
        return ensured;
      };
      const builder: any = {
        select: () => builder,
        eq: () => builder,
        or: () => builder,
        lt: () => builder,
        gte: () => builder,
        in: () => builder,
        order: () => builder,
        limit: () => builder,
        then: (resolve: (value: unknown) => void, reject: (reason: unknown) => void) =>
          ensure().then(resolve, reject),
      };
      return builder;
    },
  }),
}));

jest.mock("../../../../../lib/supabase/viewer-context", () => ({
  getViewerContext: jest.fn(async (req: NextRequest) => {
    const userId = req.headers.get("x-user-id");
    const pro = req.headers.get("x-pro") === "true";
    calls.push(`viewer:${userId ?? "anon"}`);
    if (!userId) return { authenticated: false, pro: false, userId: null };
    return { authenticated: true, pro, userId };
  }),
}));

const DAY = 24 * 60 * 60 * 1000;

beforeEach(() => {
  calls.length = 0;
  process.env.PAYMENTS_ENABLED = "true";
  process.env.NEXT_PUBLIC_PAYMENTS_ENABLED = "true";
  process.env.FREE_SIGNAL_DELAY_DAYS = "15";
  FETCH_ROWS.length = 0;
  FETCH_ROWS.push(
    { id: "fresh", symbol: "FRESH", name: "Fresh Co", exchange: "EGX", signal: "BUY", status: "open", precision: 0.9, entry_price: 80, last_close: 100, created_at: new Date().toISOString(), updated_at: new Date().toISOString(), top_reasons: ["hot"], is_public: true },
    { id: "old-high-safety", symbol: "SAFE", name: "Safe Co", exchange: "EGX", signal: "BUY", status: "open", precision: 0.8, created_at: new Date(Date.now() - 40 * DAY).toISOString(), updated_at: new Date(Date.now() - 40 * DAY).toISOString(), last_close: 100, stop_loss: 99, is_public: true },
    { id: "old-safe", symbol: "OLD", name: "Old Co", exchange: "EGX", signal: "SELL", status: "open", precision: 0.6, entry_price: 80, created_at: new Date(Date.now() - 40 * DAY).toISOString(), updated_at: new Date(Date.now() - 40 * DAY).toISOString(), last_close: 100, stop_loss: 70, is_public: true },
    { id: "old-high-return", symbol: "HOT", name: "High Return Co", exchange: "EGX", signal: "BUY", status: "open", precision: 0.8, entry_price: 100, created_at: new Date(Date.now() - 40 * DAY).toISOString(), updated_at: new Date(Date.now() - 40 * DAY).toISOString(), last_close: 160, is_public: true },
    { id: "old-loss", symbol: "LOSS", name: "Loss Co", exchange: "EGX", signal: "BUY", status: "loss", precision: 0.8, created_at: new Date(Date.now() - 40 * DAY).toISOString(), updated_at: new Date(Date.now() - 20 * DAY).toISOString(), last_close: 90, stop_loss: 89, profit_loss_pct: -10, is_public: true },
    { id: "recent-loss", symbol: "RECENT", name: "Recent Loss", exchange: "EGX", signal: "BUY", status: "loss", precision: 0.8, created_at: new Date(Date.now() - 40 * DAY).toISOString(), updated_at: new Date(Date.now() - 2 * DAY).toISOString(), last_close: 90, stop_loss: 89, profit_loss_pct: -10, is_public: true },
    { id: "fresh-loss", symbol: "FLOSS", name: "Fresh Loss", exchange: "EGX", signal: "BUY", status: "loss", precision: 0.8, created_at: new Date(Date.now() - 2 * DAY).toISOString(), updated_at: new Date().toISOString(), last_close: 90, stop_loss: 89, profit_loss_pct: -10, is_public: true },
    { id: "large-win", symbol: "LARGE", name: "Large Win", exchange: "EGX", signal: "BUY", status: "win", precision: 0.9, created_at: new Date(Date.now() - 20 * DAY).toISOString(), updated_at: new Date().toISOString(), profit_loss_pct: 51, is_public: true },
    { id: "threshold-win", symbol: "FIFTY", name: "Fifty Win", exchange: "EGX", signal: "BUY", status: "win", precision: 0.7, created_at: new Date(Date.now() - 20 * DAY).toISOString(), updated_at: new Date().toISOString(), profit_loss_pct: 50, is_public: true },
  );
  globalThis.fetch = jest.fn(async () =>
    Response.json(FETCH_ROWS)) as unknown as typeof fetch;
});

afterEach(() => {
  delete (globalThis as any).fetch;
});

function request(userId: string | null = "u-free", extraQuery = "") {
  const headers = new Headers();
  if (userId) {
    headers.set("x-user-id", userId);
    if (userId.endsWith("pro")) headers.set("x-pro", "true");
  }
  return { url: `https://app.test/api/ai_bot/recommendations?limit=10${extraQuery}`, headers } as unknown as NextRequest;
}

async function getRows(res: Response) {
  return (await res.json()) as any[];
}

it("removes the safety gate and masks open >50% opportunities with a Pro badge and age", async () => {
  const { GET } = await import("@/app/api/ai_bot/recommendations/route");
  const response = await GET(request("u-free"));
  expect(response.headers.get("cache-control")).toContain("private");
  expect(response.headers.get("cache-control")).toContain("no-store");
  const rows = await getRows(response);
  const fresh = rows.find((r: any) => r.id === "fresh");
  const highSafety = rows.find((r: any) => r.id === "old-high-safety");
  const normal = rows.find((r: any) => r.id === "old-safe");
  const highReturn = rows.find((r: any) => r.id === "old-high-return");

  expect(fresh.locked).toBe(true);
  expect(highSafety.locked).toBeUndefined();
  expect(normal.locked).toBeUndefined();
  expect(highReturn).toMatchObject({ locked: true, high_return_pro: true, recommendation_age_days: 40, profit_loss_pct: 60 });
  expect(highReturn.symbol).toBeUndefined();
  expect(highReturn.name).toBeUndefined();
  expect(highReturn.entry_price).toBeUndefined();
  expect(highReturn.last_close).toBeUndefined();

  // Locked rows reveal their status and ratings, but never identity or prices.
  expect(fresh.symbol).toBeUndefined();
  expect(fresh.name).toBeUndefined();
  expect(fresh.top_reasons).toBeUndefined();
  expect(fresh.last_close).toBeUndefined();
  expect(fresh).toMatchObject({
    precision: 0.9,
    status: "open",
    signal: "BUY",
    technical_score: 9,
    fundamental_score: 8,
    sentiment_score: 8,
    safety_rate: 5,
    profit_loss_pct: 25,
  });
  expect(fresh.entry_price).toBeUndefined();
  expect(highSafety.symbol).toBe("SAFE");
  expect(normal.symbol).toBe("OLD");
  // An aged open recommendation is now released to Free, including its quote;
  // a still-locked signal above must continue to have no identity or price.
  expect(normal).toMatchObject({ last_close: 100, delayed: false, snapshot_cutoff: null });
  // A closed recommendation older than 15 days is released to Free users,
  // while fresh closed recommendations within 15 days remain identity-locked.
  expect(rows.find((r: any) => r.id === "old-loss")).toMatchObject({ status: "loss", precision: 0.8, profit_loss_pct: -10, exchange: "EGX", symbol: "LOSS" });
  expect(rows.find((r: any) => r.id === "recent-loss")).toMatchObject({ status: "loss", precision: 0.8, identity_locked: true, profit_loss_pct: -10, exchange: "EGX" });
  expect(rows.find((r: any) => r.id === "recent-loss").symbol).toBeUndefined();
  expect(rows.find((r: any) => r.id === "fresh-loss").profit_loss_pct).toBe(-10);
  expect(rows.find((r: any) => r.id === "large-win")).toMatchObject({ identity_locked: true, high_return_pro: false, recommendation_age_days: null, profit_loss_pct: 51 });
  expect(rows.find((r: any) => r.id === "large-win").symbol).toBeUndefined();
  expect(rows.find((r: any) => r.id === "large-win").name).toBeUndefined();
  expect(rows.find((r: any) => r.id === "threshold-win").identity_locked).toBe(true);
  expect(rows.find((r: any) => r.id === "threshold-win").high_return_pro).toBe(false);
});

it("encrypts anonymous open signals and marks >50% opportunities without exposing identity", async () => {
  const { GET } = await import("@/app/api/ai_bot/recommendations/route");
  const response = await GET(request(null));
  expect(response.headers.get("cache-control")).toContain("s-maxage=604800");
  const rows = await getRows(response);
  expect(rows.some((r: any) => r.id === "fresh")).toBe(true);
  expect(rows.map((r: any) => r.id)).toEqual(["fresh", "old-high-safety", "old-safe", "old-high-return", "old-loss", "recent-loss", "fresh-loss", "large-win", "threshold-win"]);
  expect(rows.find((r: any) => r.id === "fresh")).toMatchObject({ locked: true, exchange: "EGX", signal: "BUY", status: "open", precision: 0.9 });
  expect(rows.find((r: any) => r.id === "fresh").symbol).toBeUndefined();
  expect(rows.find((r: any) => r.id === "fresh").name).toBeUndefined();
  expect(rows.find((r: any) => r.id === "old-high-safety")).toMatchObject({ locked: true, exchange: "EGX", signal: "BUY", status: "open", precision: 0.8 });
  expect(rows.find((r: any) => r.id === "old-safe")).toMatchObject({ locked: true, exchange: "EGX", signal: "SELL", status: "open", profit_loss_pct: 25 });
  expect(rows.find((r: any) => r.id === "old-safe").symbol).toBeUndefined();
  expect(rows.find((r: any) => r.id === "old-safe").last_close).toBeUndefined();
  expect(rows.find((r: any) => r.id === "old-safe").target_price).toBeUndefined();
  expect(rows.filter((r: any) => r.status === "open").every((r: any) => r.locked && !r.symbol && !r.name)).toBe(true);
  expect(rows.find((r: any) => r.id === "old-high-return")).toMatchObject({ locked: true, high_return_pro: true, recommendation_age_days: 40, profit_loss_pct: 60 });
  expect(rows.find((r: any) => r.id === "fresh-loss")).toMatchObject({ status: "loss", profit_loss_pct: -10, delayed: false, identity_locked: true });
  expect(rows.find((r: any) => r.id === "fresh-loss").symbol).toBeUndefined();
  expect(rows.find((r: any) => r.id === "large-win")).toMatchObject({ identity_locked: true, high_return_pro: false, recommendation_age_days: null });
  expect(rows.find((r: any) => r.id === "large-win").symbol).toBeUndefined();
});

it("returns everything unlocked to a Pro subscriber", async () => {
  const { GET } = await import("@/app/api/ai_bot/recommendations/route");
  const rows = await getRows(await GET(request("u-pro")));
  expect(rows.every((r: any) => !r.locked)).toBe(true);
  expect(rows.find((r: any) => r.id === "fresh").name).toBe("Fresh Co");
  expect(rows.find((r: any) => r.id === "large-win").symbol).toBe("LARGE");
});

it("reads only public datasets and delegates auth to the cached viewer context", async () => {
  const { GET } = await import("@/app/api/ai_bot/recommendations/route");
  await GET(request("u-free"));
  await GET(request("u-free"));

  // Two per-request reads for recommendations + sectors, resolved through the
  // service client (whose market reads are cached upstream in the shared
  // market-query cache).
  expect(calls.filter(call => call === "from:scan_results")).toHaveLength(2);
  expect(calls.filter(call => call === "from:stock_fundamentals")).toHaveLength(2);
  expect(calls.filter(call => call === "viewer:u-free")).toHaveLength(2);
  expect(calls).not.toContain("from:subscriptions");
  expect(calls).not.toContain("from:positions");
});

it("bypasses viewer auth and serves 7-day CDN cache when scope=public even if authenticated", async () => {
  const { GET } = await import("@/app/api/ai_bot/recommendations/route");
  const beforeViewerCalls = calls.filter((call) => call.startsWith("viewer:")).length;
  const response = await GET(request("u-pro", "&scope=public"));
  expect(response.headers.get("cache-control")).toContain("s-maxage=604800");
  expect(calls.filter((call) => call.startsWith("viewer:"))).toHaveLength(beforeViewerCalls);
  const rows = await getRows(response);
  expect(rows.find((r: any) => r.id === "fresh").symbol).toBeUndefined();
});

it("loads exactly the closed notification record and preserves Free redaction", async () => {
  const { GET } = await import("@/app/api/ai_bot/recommendations/route");
  Object.assign(FETCH_ROWS.find(row => row.id === "recent-loss")!, { id: 123 });
  Object.assign(FETCH_ROWS.find(row => row.id === "fresh")!, { id: 124 });
  const pro = await GET(request("u-pro", "&market=egx&closed_id=123"));
  expect(pro.headers.get("cache-control")).toContain("no-store");
  const visible = await getRows(pro);
  expect(visible).toHaveLength(1);
  expect(visible[0]).toMatchObject({ id: 123, symbol: "RECENT", status: "loss" });
  const free = await getRows(await GET(request("u-free", "&market=egx&closed_id=123")));
  expect(free).toHaveLength(1);
  expect(free[0]).toMatchObject({ id: 123, identity_locked: true });
  expect(free[0].symbol).toBeUndefined();
  expect(free[0].entry_price).toBeUndefined();
  expect(await getRows(await GET(request("u-pro", "&market=egx&closed_id=124")))).toEqual([]);
  expect((await GET(request("u-pro", "&closed_id=0"))).status).toBe(400);
});

it("loads an exact update record without revealing fresh open details to Free", async () => {
  const {GET} = await import("@/app/api/ai_bot/recommendations/route");
  Object.assign(FETCH_ROWS.find(row => row.id === "fresh")!, {id: 124});
  const pro = await getRows(await GET(request("u-pro", "&recommendation_id=124")));
  expect(pro).toHaveLength(1);
  expect(pro[0]).toMatchObject({id:124, status:"open", symbol:"FRESH"});
  const free = await getRows(await GET(request("u-free", "&recommendation_id=124")));
  expect(free[0]).toMatchObject({id:124, locked:true});
  expect(free[0].symbol).toBeUndefined();
  expect(free[0].entry_price).toBeUndefined();
  expect((await GET(request("u-pro", "&closed_id=124&recommendation_id=123"))).status).toBe(400);
});

test("manual followups never become model-scored or locked placeholders", async () => {
  FETCH_ROWS.unshift(
    { ...FETCH_ROWS[0], id: "manual_open", symbol: "QAMANUAL", model_name: "manual_reviewed", precision: null },
    { ...FETCH_ROWS[0], id: "manual_closed", status: "win", symbol: "QAMANUAL2", model_name: "manual_reviewed", precision: null, profit_loss_pct: 20 },
  );
  const { GET } = await import("../route");
  for (const viewer of [null, "u-free", "u-pro"]) {
    const response = await GET(request(viewer));
    expect(response.status).toBe(200);
    expect((await getRows(response)).some(row => String(row.id).startsWith("manual_"))).toBe(false);
  }
});
