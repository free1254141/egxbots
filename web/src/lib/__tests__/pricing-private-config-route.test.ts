import { NextRequest } from "next/server";
import { GET } from "../../app/api/payment/easykash/config/route";
jest.mock("@/lib/founders-offer", () => ({withFoundersOffer: jest.fn(async x => x)}));
jest.mock("@/lib/supabase/server", () => ({createSupabaseServerClient: jest.fn(async () => ({auth: {getSession: async () => ({data:{session:null}})}}))}));

const originalFetch = global.fetch;
afterEach(() => {global.fetch = originalFetch;});
const req = (strict: boolean, headers: Record<string,string> = {}) => new NextRequest("https://example.invalid/api/payment/easykash/config" + (strict ? "?require_auth=1" : ""), {headers});

test("strict owned config requires bearer before making the backend request", async () => {
  global.fetch = jest.fn() as unknown as typeof fetch;
  const res = await GET(req(true));
  expect(res.status).toBe(401);
  expect(global.fetch).not.toHaveBeenCalled();
  expect(res.headers.get("cache-control")).toMatch(/private, no-store/);
});
test.each([200, 401, 403])("strict mode forwards bearer, owner and strict flag and preserves status %s", async status => {
  // Model both deployed handlers. The unprefixed legacy path returns 200
  // even when the strict query flag is supplied; a flag-only assertion
  // would miss that this silently bypasses authentication.
  global.fetch = jest.fn(async (input: RequestInfo | URL) => {
    const target = new URL(String(input));
    const protectedRoute = target.pathname === "/api/payment/easykash/config" &&
      target.search === "?require_auth=1";
    const actualStatus = protectedRoute ? status : 200;
    return {ok: actualStatus === 200, status: actualStatus,
      json: async () => protectedRoute ? {fixture: true, owner: "qa-account"} : {public: true}};
  }) as unknown as typeof fetch;
  const res = await GET(req(true, {"Authorization":"Bearer fixture","X-EGXBOTS-Config-Owner":"qa-account"}));
  const [url, init] = (global.fetch as jest.Mock).mock.calls[0];
  expect(new URL(String(url)).pathname).toBe("/api/payment/easykash/config");
  expect(new URL(String(url)).search).toBe("?require_auth=1");
  expect(init.headers).toEqual({"Authorization":"Bearer fixture","X-EGXBOTS-Config-Owner":"qa-account"});
  expect(init.cache).toBe("no-store");
  expect(res.status).toBe(status);
  expect(await res.json()).toEqual({fixture: true, owner: "qa-account"});
  expect(res.headers.get("cache-control")).toMatch(/private, no-store/);
});
test("legacy config still works without strict flag", async () => {
  global.fetch = jest.fn(async () => ({ok:true,status:200,json:async()=>({fixture:true})})) as unknown as typeof fetch;
  const res = await GET(req(false));
  expect(res.status).toBe(200);
  const legacy = new URL(String((global.fetch as jest.Mock).mock.calls[0][0]));
  expect(legacy.pathname).toBe("/payment/easykash/config");
  expect(legacy.search).toBe("");
});

 test("strict proxy transport failures remain private and never synthesize enabled pricing", async () => {
  global.fetch = jest.fn(async () => {throw new Error("fixture backend unreachable");}) as unknown as typeof fetch;
  const res = await GET(req(true, {"Authorization":"Bearer fixture","X-EGXBOTS-Config-Owner":"qa-account"}));
  expect(res.status).toBe(503);
  expect(await res.json()).toMatchObject({enabled:false});
  expect(res.headers.get("cache-control")).toMatch(/private, no-store/);
});
