/** @jest-environment node */
import { NextRequest } from "next/server";
import { POST } from "../route";
import { approvePendingRegistration, deleteAllDevicesForUser, devicesForUser, getPendingRegistration, nativePushDisabledForUser, recordApproveOutcome, setNativePushDisabledForUser, startPendingRegistration, upsertNativeDevice } from "@/lib/native-push-store";

const mockGetUser = jest.fn();
const mockDb = jest.fn();
jest.mock("@/lib/supabase/server", () => ({
  createSupabaseServerClient: async () => ({ auth: { getUser: mockGetUser } }),
}));
jest.mock("@/lib/supabase/route-data", () => ({ getSupabaseServiceClient: () => mockDb() }));
jest.mock("@/lib/native-push-store", () => ({
  approvePendingRegistration: jest.fn(),
  recordApproveOutcome: jest.fn(),
  startPendingRegistration: jest.fn(),
  getPendingRegistration: jest.fn(),
  consumePendingRegistration: jest.fn(),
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
  (recordApproveOutcome as jest.Mock).mockResolvedValue(undefined);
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
  expect(setNativePushDisabledForUser).not.toHaveBeenCalled();
  expect((await post({ action: "pair" })).status).toBe(409);
});

test.each([false, true])("legacy sign-out preserves other phones and opt-out (%p)", async (disabled) => {
  (nativePushDisabledForUser as jest.Mock).mockResolvedValue(disabled);
  const eq = jest.fn().mockResolvedValue({ error: null });
  const upsert = jest.fn().mockResolvedValue({ error: null });
  const db = { from: jest.fn(() => ({ delete: () => ({ eq }), upsert })) };
  mockDb.mockReturnValue(db);

  expect((await post({ action: "disconnect_all", user_id: "other" })).status).toBe(200);
  expect(eq).not.toHaveBeenCalled();
  expect(deleteAllDevicesForUser).not.toHaveBeenCalled();
  expect(setNativePushDisabledForUser).not.toHaveBeenCalled();

  expect((await post({ action: "pair" })).status).toBe(disabled ? 409 : 200);
  expect(upsert.mock.calls.length).toBe(disabled ? 0 : 1);
});

test("obsolete disable_all never touches another phone", async () => {
  const db = { from: () => ({ delete: () => ({ eq: async () => ({ error: null }) }) }) };
  mockDb.mockReturnValue(db);
  expect((await post({ action: "disable_all" })).status).toBe(410);
  expect(setNativePushDisabledForUser).not.toHaveBeenCalled();
  expect(deleteAllDevicesForUser).not.toHaveBeenCalled();
});

test("disconnect blocks cross-origin and anonymous calls", async () => {
  mockDb.mockReturnValue({ from: jest.fn() });
  expect((await post({ action: "disconnect_all" }, "https://unrelated.example")).status).toBe(403);
  mockGetUser.mockResolvedValue({ data: { user: { id: "anonymous", is_anonymous: true } } });
  expect((await post({ action: "disconnect_all" })).status).toBe(401);
  expect(deleteAllDevicesForUser).not.toHaveBeenCalled();
  expect(setNativePushDisabledForUser).not.toHaveBeenCalled();
});

test("diagnostic action stores allowlisted journey stages only", async () => {
  const upsert = jest.fn().mockResolvedValue({ error: null });
  mockDb.mockReturnValue({ from: () => ({ upsert }) });
  const ok = await post({ action: "diagnostic", visitor_id: "install-12345678", event: "registration_failed", code: "TOKEN_TIMEOUT" }, "");
  expect(ok.status).toBe(200);
  const row = upsert.mock.calls[0][0];
  expect(row.country).toBe("ARTORO_PUSH_JOURNEY");
  expect(JSON.stringify(row)).not.toContain("install-12345678");
  const bad = await post({ action: "diagnostic", visitor_id: "install-12345678", event: "token_failed", code: "secret-token" }, "");
  expect(bad.status).toBe(400);
  const foreign = await post({ action: "diagnostic", visitor_id: "install-12345678", event: "native_ready" }, "https://unrelated.example");
  expect(foreign.status).toBe(403);
});

test("diagnostic action stores sanitized device facts and appends attempt history", async () => {
  const upsert = jest.fn().mockResolvedValue({ error: null });
  const rpc = jest.fn().mockResolvedValue({ error: null });
  mockDb.mockReturnValue({ from: () => ({ upsert }), rpc });
  const device = {
    app_version: "1.0.5", app_version_code: 5, android_version: "14",
    android_sdk: 34, manufacturer: "samsung", model: "SM-A145F",
    token: "fcm-secret", user_id: "owner",
  };
  const ok = await post({
    action: "diagnostic", visitor_id: "install-12345678",
    event: "registration_failed", code: "TOKEN_TIMEOUT", device,
  }, "");
  expect(ok.status).toBe(200);
  const row = upsert.mock.calls[0][0];
  expect(row.payload.device).toEqual({
    app_version: "1.0.5", app_version_code: 5, android_version: "14",
    android_sdk: 34, manufacturer: "samsung", model: "SM-A145F",
  });
  expect(JSON.stringify(row)).not.toContain("fcm-secret");
  expect(rpc).toHaveBeenCalledWith("artoro_push_record_attempt", expect.objectContaining({
    p_event: "registration_failed", p_code: "TOKEN_TIMEOUT",
    p_app_version: "1.0.5", p_model: "SM-A145F",
  }));

  // History table not installed yet: diagnostic still succeeds on the
  // funnel counter alone.
  rpc.mockResolvedValue({ error: { code: "PGRST202", message: "function not found" } });
  const fallback = await post({
    action: "diagnostic", visitor_id: "install-12345678", event: "native_ready", device,
  }, "");
  expect(fallback.status).toBe(200);

  // Old APK without device facts keeps working unchanged.
  const legacy = await post({
    action: "diagnostic", visitor_id: "install-12345678", event: "native_ready",
  }, "");
  expect(legacy.status).toBe(200);
  expect(upsert.mock.calls.at(-1)[0].payload).not.toHaveProperty("device");
});

test("pair journey records the device facts the web bridge forwarded", async () => {
  const upsert = jest.fn().mockResolvedValue({ error: null });
  const rpc = jest.fn().mockResolvedValue({ error: null });
  mockDb.mockReturnValue({ from: () => ({ upsert }), rpc });
  const response = await post({
    action: "pair", visitor_id: "install-12345678",
    device: { app_version: "1.0.5", android_version: "13", manufacturer: "Xiaomi", model: "Redmi Note 13" },
  });
  expect(response.status).toBe(200);
  const journeyRow = upsert.mock.calls.map(([row]) => row)
    .find((row) => row.country === "ARTORO_PUSH_JOURNEY");
  expect(journeyRow.payload).toMatchObject({
    event: "grant_issued",
    device: { app_version: "1.0.5", android_version: "13", manufacturer: "Xiaomi", model: "Redmi Note 13" },
  });
  expect(rpc).toHaveBeenCalledWith("artoro_push_record_attempt", expect.objectContaining({
    p_event: "grant_issued", p_app_version: "1.0.5", p_model: "Redmi Note 13",
  }));
});

test("failures carry stable error_code alongside legacy error", async () => {
  const select = jest.fn().mockResolvedValue({ data: [], error: null });
  const gt = jest.fn().mockReturnValue({ select });
  const eq = jest.fn().mockReturnValue({ gt });
  const del = jest.fn().mockReturnValue({ eq });
  mockDb.mockReturnValue({ from: () => ({ delete: del }) });
  const expired = await post({ action: "redeem", code: "a".repeat(43), secret: "b".repeat(43), token: "c".repeat(64) });
  expect(expired.status).toBe(401);
  expect(await expired.json()).toEqual({ error: "invalid_or_expired", error_code: "GRANT_EXPIRED" });

  (nativePushDisabledForUser as jest.Mock).mockResolvedValue(true);
  mockDb.mockReturnValue({ from: jest.fn(() => ({ upsert: jest.fn().mockResolvedValue({ error: null }) })) });
  const optOut = await post({ action: "pair", visitor_id: "install-12345678" });
  expect(optOut.status).toBe(409);
  expect((await optOut.json()).error_code).toBe("ACCOUNT_OPT_OUT");

  mockGetUser.mockResolvedValue({ data: { user: null }, error: new Error("no") });
  const anon = await post({ action: "pair", visitor_id: "install-12345678" });
  expect(anon.status).toBe(401);
  expect((await anon.json()).error_code).toBe("AUTH_REQUIRED");
});

test("native device-code registration: start, pending poll, linked poll", async () => {
  mockDb.mockReturnValue({});
  const code = "a".repeat(43), secret = "b".repeat(43), token = "c".repeat(64);
  let response = await post({ action: "device_start", code, secret });
  expect(response.status).toBe(200);
  expect(startPendingRegistration).toHaveBeenCalled();
  const started = (startPendingRegistration as jest.Mock).mock.calls[0][1];
  expect(started.codeHash).toHaveLength(64); expect(started.codeHash).not.toBe(code);
  (getPendingRegistration as jest.Mock).mockResolvedValue({ status: "pending", secret_hash: started.secretHash, expires_at: new Date(Date.now()+60000).toISOString() });
  response = await post({ action: "device_poll", code, secret, token });
  expect(await response.json()).toEqual({ ok: true, status: "pending" });
  expect(upsertNativeDevice).not.toHaveBeenCalled();
  (getPendingRegistration as jest.Mock).mockResolvedValue({ status: "approved", user_id: "owner", secret_hash: started.secretHash, expires_at: new Date(Date.now()+60000).toISOString() });
  response = await post({ action: "device_poll", code, secret, token });
  expect(await response.json()).toEqual({ ok: true, status: "linked" });
  expect(upsertNativeDevice).toHaveBeenCalledWith(expect.anything(), expect.objectContaining({ userId: "owner", token }));
  // wrong secret never links
  response = await post({ action: "device_poll", code, secret: "d".repeat(43), token });
  expect(response.status).toBe(401);
});

test("approved poll without a token reports approved instead of linking", async () => {
  mockDb.mockReturnValue({});
  const code = "a".repeat(43), secret = "b".repeat(43);
  const { createHash } = await import("node:crypto");
  const secretHash = createHash("sha256").update(secret).digest("hex");
  (getPendingRegistration as jest.Mock).mockResolvedValue({ status: "approved", user_id: "owner", secret_hash: secretHash, expires_at: new Date(Date.now()+60000).toISOString() });
  const response = await post({ action: "device_poll", code, secret });
  expect(await response.json()).toEqual({ ok: true, status: "approved" });
  expect(upsertNativeDevice).not.toHaveBeenCalled();
});

test("device_approve binds the verified user to the pending code", async () => {
  mockDb.mockReturnValue({});
  (approvePendingRegistration as jest.Mock).mockResolvedValue(true);
  const code = "a".repeat(43);
  const response = await post({ action: "device_approve", code, user_id: "ignored" });
  expect(response.status).toBe(200);
  expect(await response.json()).toEqual({ ok: true, status: "approved" });
  const call = (approvePendingRegistration as jest.Mock).mock.calls[0][1];
  expect(call.userId).toBe("owner");
  expect(call.codeHash).toHaveLength(64);
  expect(call.codeHash).not.toBe(code);
});

test("device_approve records opt-out instead of silently dropping approval", async () => {
  mockDb.mockReturnValue({});
  (nativePushDisabledForUser as jest.Mock).mockResolvedValue(true);
  const response = await post({ action: "device_approve", code: "a".repeat(43) });
  expect(response.status).toBe(409);
  expect((await response.json()).error_code).toBe("ACCOUNT_OPT_OUT");
  expect(approvePendingRegistration).not.toHaveBeenCalled();
  expect(recordApproveOutcome).toHaveBeenCalledWith(expect.anything(),
    expect.objectContaining({ outcome: "account_opt_out" }));
});

test("device_approve without a session is rejected", async () => {
  mockDb.mockReturnValue({});
  mockGetUser.mockResolvedValue({ data: { user: null }, error: new Error("no session") });
  const response = await post({ action: "device_approve", code: "a".repeat(43) });
  expect(response.status).toBe(401);
  expect(approvePendingRegistration).not.toHaveBeenCalled();
});
