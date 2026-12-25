/** @jest-environment node */
import {
  ATTEMPTS_RPC,
  JOURNEY_COUNTRY,
  listRecentAttempts,
  recordJourneyEvent,
  sanitizeDeviceInfo,
  summarizeJourney,
} from "../native-push-diagnostics";

function mockDb(rpcResult: unknown = { error: null }) {
  const upsert = jest.fn().mockResolvedValue({ error: null });
  const rpc = jest.fn().mockResolvedValue(rpcResult);
  return { db: { from: jest.fn(() => ({ upsert })), rpc }, upsert, rpc };
}

const DEVICE = {
  app_version: "1.0.5",
  app_version_code: 5,
  android_version: "14",
  android_sdk: 34,
  manufacturer: "samsung",
  model: "SM-A145F",
};

test("stores one hashed row per install/stage/code without secrets", async () => {
  const { db, upsert } = mockDb();
  await expect(recordJourneyEvent(db, {
    visitorId: "install-12345678", event: "registration_failed", code: "TOKEN_TIMEOUT",
  })).resolves.toBe(true);
  const row = upsert.mock.calls[0][0];
  expect(row.country).toBe(JOURNEY_COUNTRY);
  expect(row.payload).toMatchObject({ event: "registration_failed", code: "TOKEN_TIMEOUT" });
  expect(row.payload).not.toHaveProperty("device");
  expect(JSON.stringify(row)).not.toContain("install-12345678");
  expect(row.payload).not.toHaveProperty("token");
  expect(row.payload).not.toHaveProperty("user_id");
});

test("stores sanitized device facts in the funnel row and the attempt history", async () => {
  const { db, upsert, rpc } = mockDb();
  await expect(recordJourneyEvent(db, {
    visitorId: "install-12345678",
    event: "registration_failed",
    code: "TOKEN_TIMEOUT",
    device: { ...DEVICE, token: "fcm-secret", user_id: "owner", serial: "R5CX123" },
  })).resolves.toBe(true);
  const row = upsert.mock.calls[0][0];
  expect(row.payload.device).toEqual(DEVICE);
  expect(JSON.stringify(row)).not.toContain("fcm-secret");
  expect(JSON.stringify(row)).not.toContain("R5CX123");
  expect(rpc).toHaveBeenCalledWith(ATTEMPTS_RPC, {
    p_visitor_hash: row.payload.visitor,
    p_event: "registration_failed",
    p_code: "TOKEN_TIMEOUT",
    p_app_version: "1.0.5",
    p_app_version_code: 5,
    p_android_version: "14",
    p_android_sdk: 34,
    p_manufacturer: "samsung",
    p_model: "SM-A145F",
  });
});

test("invalid device fields are dropped, never reject the stage (old/future clients)", async () => {
  const { db, upsert, rpc } = mockDb();
  await expect(recordJourneyEvent(db, {
    visitorId: "install-12345678",
    event: "native_ready",
    device: {
      app_version: "1.0.5; DROP TABLE",
      app_version_code: -1,
      android_version: "14",
      android_sdk: 9999,
      manufacturer: "x".repeat(80),
      model: "<script>alert(1)</script>",
    },
  })).resolves.toBe(true);
  expect(upsert.mock.calls[0][0].payload.device).toEqual({ android_version: "14" });
  expect(rpc.mock.calls[0][1]).toMatchObject({
    p_app_version: null, p_android_version: "14", p_model: null, p_code: "",
  });
});

test("attempt history is best-effort: missing table/RPC never fails the funnel write", async () => {
  // Migration not applied yet: PostgREST reports the RPC as missing.
  const missing = mockDb({ error: { code: "PGRST202", message: "function not found" } });
  await expect(recordJourneyEvent(missing.db, {
    visitorId: "install-12345678", event: "linked", device: DEVICE,
  })).resolves.toBe(true);
  expect(missing.upsert).toHaveBeenCalledTimes(1);

  const throwing = mockDb();
  throwing.rpc.mockRejectedValue(new Error("network"));
  await expect(recordJourneyEvent(throwing.db, {
    visitorId: "install-12345678", event: "linked",
  })).resolves.toBe(true);

  // A db client without rpc() at all (older stub) is equally safe.
  const upsert = jest.fn().mockResolvedValue({ error: null });
  await expect(recordJourneyEvent({ from: () => ({ upsert }) }, {
    visitorId: "install-12345678", event: "linked",
  })).resolves.toBe(true);
});

test("rejects free-form events, codes and visitor ids", async () => {
  const { db, upsert, rpc } = mockDb();
  await expect(recordJourneyEvent(db, { visitorId: "install-12345678", event: "anything" })).resolves.toBe(false);
  await expect(recordJourneyEvent(db, {
    visitorId: "install-12345678", event: "token_failed", code: "fcm-token-value",
  })).resolves.toBe(false);
  await expect(recordJourneyEvent(db, { visitorId: "x", event: "native_ready" })).resolves.toBe(false);
  expect(upsert).not.toHaveBeenCalled();
  expect(rpc).not.toHaveBeenCalled();
});

test("sanitizeDeviceInfo allowlists fields, caps lengths and collapses whitespace", () => {
  expect(sanitizeDeviceInfo(undefined)).toBeUndefined();
  expect(sanitizeDeviceInfo("samsung")).toBeUndefined();
  expect(sanitizeDeviceInfo({ token: "x", user_id: "y" })).toBeUndefined();
  expect(sanitizeDeviceInfo({
    app_version: " 1.0.5 ",
    manufacturer: "Xiaomi\nRedmi",
    model: "Redmi Note 13",
    android_sdk: 34.5,
  })).toEqual({ app_version: "1.0.5", manufacturer: "Xiaomi Redmi", model: "Redmi Note 13" });
  expect(sanitizeDeviceInfo({ model: "moto g(60)" })).toEqual({ model: "moto g(60)" });
  expect(sanitizeDeviceInfo({ model: "x".repeat(65) })).toBeUndefined();
});

test("summarizeJourney counts distinct installs per stage and failure", () => {
  const rows = [
    { payload: { event: "app_first_open", visitor: "a" } },
    { payload: { event: "app_first_open", visitor: "a" } },
    { payload: { event: "app_first_open", visitor: "b" } },
    { payload: { event: "registration_failed", code: "PERMISSION_DENIED", visitor: "b" } },
    { payload: { event: "linked", visitor: "a" } },
    { payload: { event: "bogus", visitor: "c" } },
    { payload: null },
  ];
  expect(summarizeJourney(rows)).toEqual({
    stages: { app_first_open: 2, registration_failed: 1, linked: 1 },
    failures: { PERMISSION_DENIED: 1 },
    installs: 2,
    devices: {
      installs_with_device: 0,
      app_versions: {},
      android_versions: {},
      manufacturers: {},
      models: {},
    },
  });
});

test("summarizeJourney groups installs by their most recent device facts", () => {
  const rows = [
    // Install a upgraded 1.0.4 -> 1.0.5; only the newest facts count.
    { payload: { event: "native_ready", visitor: "a", at: "2026-12-20T10:00:00Z", device: { ...DEVICE, app_version: "1.0.4" } } },
    { payload: { event: "linked", visitor: "a", at: "2026-12-21T10:00:00Z", device: DEVICE } },
    { payload: { event: "native_ready", visitor: "b", at: "2026-12-21T11:00:00Z", device: DEVICE } },
    // Install c is on an old APK: counted as install, absent from devices.
    { payload: { event: "native_ready", visitor: "c", at: "2026-12-21T12:00:00Z" } },
    // Unvalidated device data in a stored row is re-sanitized on read.
    { payload: { event: "native_ready", visitor: "d", at: "2026-12-21T12:00:00Z", device: { model: "<b>x</b>", token: "secret" } } },
  ];
  const summary = summarizeJourney(rows);
  expect(summary.installs).toBe(4);
  expect(summary.devices).toEqual({
    installs_with_device: 2,
    app_versions: { "1.0.5": 2 },
    android_versions: { "14": 2 },
    manufacturers: { samsung: 2 },
    models: { "samsung SM-A145F": 2 },
  });
});

test("listRecentAttempts maps history rows and reports a missing table safely", async () => {
  const limit = jest.fn().mockResolvedValue({
    data: [{
      visitor_hash: "a".repeat(24),
      event: "registration_failed",
      code: "TOKEN_TIMEOUT",
      ...DEVICE,
      attempt_count: 4,
      first_at: "2026-12-21T10:00:00Z",
      last_at: "2026-12-21T10:12:00Z",
    }, {
      visitor_hash: "b".repeat(24),
      event: "linked",
      code: "",
      app_version: null, app_version_code: null, android_version: null,
      android_sdk: null, manufacturer: null, model: null,
      attempt_count: 1,
      first_at: "2026-12-21T11:00:00Z",
      last_at: "2026-12-21T11:00:00Z",
    }],
    error: null,
  });
  const order = jest.fn().mockReturnValue({ limit });
  const select = jest.fn().mockReturnValue({ order });
  const db = { from: jest.fn(() => ({ select })) };
  await expect(listRecentAttempts(db)).resolves.toEqual({
    available: true,
    recent: [
      {
        visitor: "a".repeat(24),
        event: "registration_failed",
        code: "TOKEN_TIMEOUT",
        device: DEVICE,
        attempt_count: 4,
        first_at: "2026-12-21T10:00:00Z",
        last_at: "2026-12-21T10:12:00Z",
      },
      {
        visitor: "b".repeat(24),
        event: "linked",
        attempt_count: 1,
        first_at: "2026-12-21T11:00:00Z",
        last_at: "2026-12-21T11:00:00Z",
      },
    ],
  });
  expect(db.from).toHaveBeenCalledWith("artoro_push_diagnostic_attempts");

  const missingLimit = jest.fn().mockResolvedValue({
    data: null, error: { code: "42P01", message: "relation does not exist" },
  });
  const missingDb = {
    from: () => ({ select: () => ({ order: () => ({ limit: missingLimit }) }) }),
  };
  await expect(listRecentAttempts(missingDb)).resolves.toEqual({ available: false, recent: [] });
});

test("routine bridge events are throttled per install inside the window", async () => {
  const { db, upsert, rpc } = mockDb();
  const input = { visitorId: "install-throttle-1", event: "bridge_channel_ready" };
  await expect(recordJourneyEvent(db, input)).resolves.toBe(true);
  await expect(recordJourneyEvent(db, input)).resolves.toBe(true);
  await expect(recordJourneyEvent(db, {
    visitorId: "install-throttle-1", event: "bridge_validation_ok",
  })).resolves.toBe(true);
  await expect(recordJourneyEvent(db, {
    visitorId: "install-throttle-2", event: "bridge_channel_ready",
  })).resolves.toBe(true);
  // 3 stored (first per install/event), the repeat wrote nothing.
  expect(upsert).toHaveBeenCalledTimes(3);
  expect(rpc).toHaveBeenCalledTimes(3);
});

test("failure stages are never throttled", async () => {
  const { db, upsert, rpc } = mockDb();
  const input = {
    visitorId: "install-throttle-1", event: "bridge_channel_refused", code: "CHANNEL_REFUSED",
  };
  await expect(recordJourneyEvent(db, input)).resolves.toBe(true);
  await expect(recordJourneyEvent(db, input)).resolves.toBe(true);
  expect(upsert).toHaveBeenCalledTimes(2);
  expect(rpc).toHaveBeenCalledTimes(2);
});
