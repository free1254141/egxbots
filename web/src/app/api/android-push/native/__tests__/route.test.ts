/** @jest-environment node */
import { NextRequest } from "next/server";
import { POST } from "../route";

const mockGetUser = jest.fn();
const mockDb = jest.fn();
jest.mock("@/lib/supabase/server", () => ({
  createSupabaseServerClient: async () => ({ auth: { getUser: mockGetUser } }),
}));
jest.mock("@/lib/supabase/route-data", () => ({ getSupabaseServiceClient: () => mockDb() }));
const origin = "https://egxbots.com";
const post = (body: Record<string, unknown>, requestOrigin = origin) => POST(new NextRequest(
  origin + "/api/android-push/native", {
    method: "POST",
    headers: { "content-type": "application/json", origin: requestOrigin },
    body: JSON.stringify(body),
  },
));
const oldEnv = process.env;
beforeEach(() => {
  jest.resetAllMocks();
  process.env = { ...oldEnv, ARTORO_NATIVE_PUSH_ENROLLMENT: "true", ARTORO_PUSH_PILOT_USER_ID: "owner" };
  mockGetUser.mockResolvedValue({ data: { user: { id: "owner" } } });
});
afterEach(() => { process.env = oldEnv; });

test("rejects cross-origin requests and non-owner sign-ins", async () => {
  mockDb.mockReturnValue({ from: jest.fn() });
  expect((await post({ action: "pair" }, "https://unrelated.example")).status).toBe(403);
  mockGetUser.mockResolvedValue({ data: { user: { id: "other" } } });
  expect((await post({ action: "pair", user_id: "owner" })).status).toBe(503);
  expect(mockDb().from).not.toHaveBeenCalled();
});

test("binds pairing to the verified user and stores only the code hash", async () => {
  const upsert = jest.fn().mockResolvedValue({ error: null });
  mockDb.mockReturnValue({ from: () => ({ upsert }) });
  const response = await post({ action: "pair", user_id: "ignored" });
  const { code } = await response.json();
  expect(code).toHaveLength(43);
  const row = upsert.mock.calls[0][0];
  expect(row.user_id).toBe("owner");
  expect(row.code_hash).toHaveLength(64);
  expect(row.code_hash).not.toBe(code);
  expect(response.headers.get("cache-control")).toContain("no-store");
});

test("redeems a fresh challenge through the atomic service RPC", async () => {
  const rpc = jest.fn().mockResolvedValue({ data: true, error: null });
  mockDb.mockReturnValue({ rpc });
  const code = "a".repeat(43), secret = "b".repeat(43), token = "c".repeat(64);
  const response = await post({ action: "redeem", code, secret, token, user_id: "ignored" });
  expect(await response.json()).toEqual({ ok: true });
  const [name, args] = rpc.mock.calls[0];
  expect(name).toBe("artoro_push_redeem");
  expect(Object.keys(args).sort()).toEqual(["p_code", "p_secret", "p_token"]);
  expect(args.p_token).toBe(token);
  expect(args.p_secret).not.toBe(secret);
});

test("rejects invalid and oversized inputs before using the database", async () => {
  expect((await post({ action: "redeem", code: "x".repeat(4096) })).status).toBe(400);
  expect(mockDb).not.toHaveBeenCalled();
});
