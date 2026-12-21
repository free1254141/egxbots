/** @jest-environment node */
import {
  JOURNEY_COUNTRY,
  recordJourneyEvent,
  summarizeJourney,
} from "../native-push-diagnostics";

function mockDb() {
  const upsert = jest.fn().mockResolvedValue({ error: null });
  return { db: { from: jest.fn(() => ({ upsert })) }, upsert };
}

test("stores one hashed row per install/stage/code without secrets", async () => {
  const { db, upsert } = mockDb();
  await expect(recordJourneyEvent(db, {
    visitorId: "install-12345678", event: "registration_failed", code: "TOKEN_TIMEOUT",
  })).resolves.toBe(true);
  const row = upsert.mock.calls[0][0];
  expect(row.country).toBe(JOURNEY_COUNTRY);
  expect(row.payload).toMatchObject({ event: "registration_failed", code: "TOKEN_TIMEOUT" });
  expect(JSON.stringify(row)).not.toContain("install-12345678");
  expect(row.payload).not.toHaveProperty("token");
  expect(row.payload).not.toHaveProperty("user_id");
});

test("rejects free-form events, codes and visitor ids", async () => {
  const { db, upsert } = mockDb();
  await expect(recordJourneyEvent(db, { visitorId: "install-12345678", event: "anything" })).resolves.toBe(false);
  await expect(recordJourneyEvent(db, {
    visitorId: "install-12345678", event: "token_failed", code: "fcm-token-value",
  })).resolves.toBe(false);
  await expect(recordJourneyEvent(db, { visitorId: "x", event: "native_ready" })).resolves.toBe(false);
  expect(upsert).not.toHaveBeenCalled();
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
  });
});
