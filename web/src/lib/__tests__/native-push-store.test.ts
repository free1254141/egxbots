/** @jest-environment node */
import {
  approvePendingRegistration,
  getPendingRegistration,
  recordApproveOutcome,
  startPendingRegistration,
} from "@/lib/native-push-store";

// Minimal in-memory market_cache fake matching the store's query shapes.
function fakeDb() {
  const rows = new Map<string, any>();
  const key = (country: string, cacheKey: string) => `${country}|${cacheKey}`;
  return {
    rows,
    from() {
      return {
        upsert: async (row: any) => {
          rows.set(key(row.country, row.cache_key), row);
          return { error: null };
        },
        select() {
          const filters: Record<string, string> = {};
          const chain: any = {
            eq(column: string, value: string) { filters[column] = value; return chain; },
            maybeSingle: async () => ({
              data: rows.get(key(filters.country, filters.cache_key)) || null,
              error: null,
            }),
          };
          return chain;
        },
        delete() {
          const filters: Record<string, string> = {};
          const chain: any = {
            eq(column: string, value: string) {
              filters[column] = value;
              if (filters.country && filters.cache_key) {
                rows.delete(key(filters.country, filters.cache_key));
              }
              return chain;
            },
          };
          return chain;
        },
      };
    },
  };
}

const future = () => new Date(Date.now() + 600_000).toISOString();

test("approval before device_start is kept and merged by start", async () => {
  const db = fakeDb();
  // The TWA approval visit wins the race against device_start.
  expect(await approvePendingRegistration(db, { codeHash: "code1", userId: "owner" })).toBe(true);
  await startPendingRegistration(db, { codeHash: "code1", secretHash: "secret1", expiresAt: future() });
  const pending = await getPendingRegistration(db, "code1");
  expect(pending).toMatchObject({ status: "approved", user_id: "owner", secret_hash: "secret1" });
});

test("restarting registration never resets an approved request to pending", async () => {
  const db = fakeDb();
  await startPendingRegistration(db, { codeHash: "code2", secretHash: "secret2", expiresAt: future() });
  await approvePendingRegistration(db, { codeHash: "code2", userId: "owner" });
  // Resume / process-death restart calls device_start again.
  await startPendingRegistration(db, { codeHash: "code2", secretHash: "secret2", expiresAt: future() });
  const pending = await getPendingRegistration(db, "code2");
  expect(pending).toMatchObject({ status: "approved", user_id: "owner", secret_hash: "secret2" });
});

test("approval after start binds the user and keeps the secret", async () => {
  const db = fakeDb();
  await startPendingRegistration(db, { codeHash: "code3", secretHash: "secret3", expiresAt: future() });
  expect(await approvePendingRegistration(db, { codeHash: "code3", userId: "owner" })).toBe(true);
  const pending = await getPendingRegistration(db, "code3");
  expect(pending).toMatchObject({ status: "approved", user_id: "owner", secret_hash: "secret3" });
  // A different account cannot steal an approved code.
  expect(await approvePendingRegistration(db, { codeHash: "code3", userId: "other" })).toBe(false);
  expect((await getPendingRegistration(db, "code3"))?.user_id).toBe("owner");
});

test("approve outcome marker survives device_start and never unapproves", async () => {
  const db = fakeDb();
  // Approval visit with no readable session, before device_start.
  await recordApproveOutcome(db, { codeHash: "code4", outcome: "no_session" });
  await startPendingRegistration(db, { codeHash: "code4", secretHash: "secret4", expiresAt: future() });
  let pending = await getPendingRegistration(db, "code4");
  expect(pending).toMatchObject({ status: "pending", secret_hash: "secret4", approve_outcome: "no_session" });
  expect(pending?.user_id).toBeUndefined();
  // A later successful approval binds; a stray marker cannot undo it.
  await approvePendingRegistration(db, { codeHash: "code4", userId: "owner" });
  await recordApproveOutcome(db, { codeHash: "code4", outcome: "error" });
  pending = await getPendingRegistration(db, "code4");
  expect(pending).toMatchObject({ status: "approved", user_id: "owner" });
});
