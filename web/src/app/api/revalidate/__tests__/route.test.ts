/** @jest-environment node */
import { NextRequest } from "next/server";
import { invalidateByTag } from "@vercel/functions";
import { POST } from "../route";

jest.mock("next/cache", () => ({
  revalidatePath: jest.fn(),
  revalidateTag: jest.fn(),
}));
jest.mock("@vercel/functions", () => ({
  invalidateByTag: jest.fn().mockResolvedValue(undefined),
}));
jest.mock("@/lib/cache/daily", () => ({
  DAILY_CACHE_TAG_VALUES: ["daily-market-data", "daily-news-data"],
}));
jest.mock("@/lib/cache/market-query-cache", () => ({
  refreshMarketQueries: jest.fn(),
}));
jest.mock("@/lib/indexnow", () => ({
  indexNowUrlsForTags: jest.fn(() => []),
  submitToIndexNow: jest.fn(),
}));

const SECRET = "test-revalidate-secret";

function request(headers: Record<string, string> = {}) {
  return new NextRequest("http://localhost/api/revalidate", {
    method: "POST",
    headers: { "content-type": "application/json", ...headers },
    body: JSON.stringify({ tags: ["daily-market-data"] }),
  });
}

describe("POST /api/revalidate authorization", () => {
  const original = process.env.REVALIDATE_SECRET;
  beforeAll(() => {
    process.env.REVALIDATE_SECRET = SECRET;
  });
  afterAll(() => {
    if (original === undefined) delete process.env.REVALIDATE_SECRET;
    else process.env.REVALIDATE_SECRET = original;
  });
  beforeEach(() => jest.clearAllMocks());

  test("401 without any credential", async () => {
    const res = await POST(request());
    expect(res.status).toBe(401);
    expect(invalidateByTag).not.toHaveBeenCalled();
  });

  test("401 with a wrong Bearer token", async () => {
    const res = await POST(request({ authorization: "Bearer wrong" }));
    expect(res.status).toBe(401);
    expect(invalidateByTag).not.toHaveBeenCalled();
  });

  test("200 with the correct Bearer token", async () => {
    const res = await POST(request({ authorization: `Bearer ${SECRET}` }));
    expect(res.status).toBe(200);
    expect(invalidateByTag).toHaveBeenCalledWith(["daily-market-data"]);
  });

  test("200 with x-admin-key carrying the same secret (firewall bypass header)", async () => {
    const res = await POST(request({ "x-admin-key": SECRET }));
    expect(res.status).toBe(200);
    expect(invalidateByTag).toHaveBeenCalledWith(["daily-market-data"]);
  });
});
