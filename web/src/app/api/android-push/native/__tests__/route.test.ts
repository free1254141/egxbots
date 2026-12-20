/** @jest-environment node */
import { NextRequest } from "next/server";
import { POST } from "../route";
import { deleteAllDevicesForUser, devicesForUser, nativePushDisabledForUser, setNativePushDisabledForUser, upsertNativeDevice } from "@/lib/native-push-store";

const mockGetUser = jest.fn();
const mockDb = jest.fn();
jest.mock("@/lib/supabase/server", () => ({
  createSupabaseServerClient: async () => ({ auth: { getUser: mockGetUser } }),
}));
jest.mock("@/lib/supabase/route-data", () => ({ getSupabaseServiceClient: () => mockDb() }));
jest.mock("@/lib/native-push-store", () => ({
  devicesForUser: jest.fn(),
  nativePushDisabledForUser: jest.fn(),
  setNativePushDisabledForUser: jest.fn(),
  deleteAllDevicesForUser: jest.fn(),
  deleteNativeDeviceBySecret: jest.fn(),
  refreshNativeDevice: jest.fn(),
  upsertNativeDevice: jest.fn(),
}));
jest.mock("@/lib/firebase-push", () => ({
  firebasePushStatus: () => ({ configured: true, projectId: "saas-stocks" }),
}));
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
  (nativePushDisabledForUser as jest.Mock).mockResolvedValue(false);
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

test("redeems a fresh challenge once and stores device in market cache", async () => {
  const select = jest.fn().mockResolvedValue({ data: [{ user_id: "owner" }], error: null });
  const gt = jest.fn().mockReturnValue({ select });
  const eq = jest.fn().mockReturnValue({ gt });
  const del = jest.fn().mockReturnValue({ eq });
  mockDb.mockReturnValue({ from: () => ({ delete: del }) });
  const code = "a".repeat(43), secret = "b".repeat(43), token = "c".repeat(64);
  const response = await post({ action: "redeem", code, secret, token, user_id: "ignored" });
  expect(await response.json()).toEqual({ ok: true });
  expect(upsertNativeDevice).toHaveBeenCalledWith(mockDb(), expect.objectContaining({
    userId: "owner",
    token,
  }));
  const saved = (upsertNativeDevice as jest.Mock).mock.calls[0][1];
  expect(saved.secretHash).not.toBe(secret);
  expect(saved.secretHash).toHaveLength(64);
});

test("rejects expired or already-consumed pairing codes", async () => {
  const select = jest.fn().mockResolvedValue({ data: [], error: null });
  const gt = jest.fn().mockReturnValue({ select });
  const eq = jest.fn().mockReturnValue({ gt });
  const del = jest.fn().mockReturnValue({ eq });
  mockDb.mockReturnValue({ from: () => ({ delete: del }) });
  const response = await post({ action: "redeem", code: "a".repeat(43), secret: "b".repeat(43), token: "c".repeat(64) });
  expect(response.status).toBe(401);
  expect(upsertNativeDevice).not.toHaveBeenCalled();
});

test("status reports linked devices from the device store", async () => {
  (devicesForUser as jest.Mock).mockResolvedValue([{ id: "d1", user_id: "owner", token: "x", secret_hash: "y", seen_at: "2026-12-16T15:00:00Z" }]);
  mockDb.mockReturnValue({});
  jest.resetModules();
  const response = await post({ action: "status" });
  expect(response.status).toBe(200);
});

test("rejects invalid and oversized inputs before using the database", async () => {
  expect((await post({ action: "redeem", code: "x".repeat(4096) })).status).toBe(400);
  expect(mockDb).not.toHaveBeenCalled();
});


test("automatic pairing stays disabled after opting out until explicit enable", async () => {
  const upsert = jest.fn().mockResolvedValue({ error: null });
  mockDb.mockReturnValue({ from: () => ({ upsert }) });
  (nativePushDisabledForUser as jest.Mock).mockResolvedValue(true);
  expect((await post({ action: "pair" })).status).toBe(409);
  expect(upsert).not.toHaveBeenCalled();
  const response = await post({ action: "enable" });
  expect(response.status).toBe(200);
  expect(setNativePushDisabledForUser).toHaveBeenCalledWith(mockDb(), "owner", false);
});

test.each([false, true])("sign-out revokes grants and devices without changing the opt-out (%p)", async (disabled) => {
  (nativePushDisabledForUser as jest.Mock).mockResolvedValue(disabled);
  const eq = jest.fn().mockResolvedValue({ error: null });
  const upsert = jest.fn().mockResolvedValue({ error: null });
  const db = { from: jest.fn(() => ({ delete: () => ({ eq }), upsert })) };
  mockDb.mockReturnValue(db);

  expect((await post({ action: "disconnect_all", user_id: "other" })).status).toBe(200);
  expect(eq).toHaveBeenCalledWith("user_id", "owner");
  expect(deleteAllDevicesForUser).toHaveBeenCalledWith(db, "owner");
  expect(setNativePushDisabledForUser).not.toHaveBeenCalled();

  expect((await post({ action: "pair" })).status).toBe(disabled ? 409 : 200);
  expect(upsert.mock.calls.length).toBe(disabled ? 0 : 1);
});

test("explicit disable still persists opt-out and revokes devices", async () => {
  const db = { from: () => ({ delete: () => ({ eq: async () => ({ error: null }) }) }) };
  mockDb.mockReturnValue(db);
  expect((await post({ action: "disable_all" })).status).toBe(200);
  expect(setNativePushDisabledForUser).toHaveBeenCalledWith(db, "owner", true);
  expect(deleteAllDevicesForUser).toHaveBeenCalledWith(db, "owner");
});

test("disconnect blocks cross-origin and anonymous calls", async () => {
  mockDb.mockReturnValue({ from: jest.fn() });
  expect((await post({ action: "disconnect_all" }, "https://unrelated.example")).status).toBe(403);
  mockGetUser.mockResolvedValue({ data: { user: { id: "anonymous", is_anonymous: true } } });
  expect((await post({ action: "disconnect_all" })).status).toBe(401);
  expect(deleteAllDevicesForUser).not.toHaveBeenCalled();
  expect(setNativePushDisabledForUser).not.toHaveBeenCalled();
});
