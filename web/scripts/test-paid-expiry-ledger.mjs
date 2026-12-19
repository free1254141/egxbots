// PostgreSQL-in-WASM checks. In-memory fixtures; no network/database services.
// PGlite serializes requests in one session, so this is not a multi-connection race test.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { PGlite } from '@electric-sql/pglite';

const migration = new URL(
  '../../supabase/migrations/20261219190000_paid_expiry_delivery_outbox.sql',
  import.meta.url,
);
const db = new PGlite();
const main = '00000000-0000-0000-0000-000000000001';
const pending = '00000000-0000-0000-0000-000000000002';
const unknown = '00000000-0000-0000-0000-000000000003';
const ok = '00000000-0000-0000-0000-000000000004';
const shrink = '00000000-0000-0000-0000-000000000005';

const one = async (sql, params = []) => (await db.query(sql, params)).rows[0]?.value;
const claim = (key, max = 3) => one('select public.claim_paid_expiry_delivery($1, $2) value', [key, max]);
const finish = (key, attempt, state, retry = null) => one(
  'select public.finish_paid_expiry_delivery($1, $2, $3, $4) value',
  [key, attempt, state, retry],
);
const later = async () => one("select clock_timestamp() + interval '1 day' value");
const markDue = async (key) => db.query(
  "update public.paid_expiry_delivery_outbox set retry_after=clock_timestamp() - interval '1 day' where delivery_key=$1",
  [key],
);

try {
  await db.exec('create role anon; create role authenticated; create role fixture_public; create role service_role bypassrls;');
  await db.exec(await readFile(migration, 'utf8'));
  assert.equal(await one("select relrowsecurity value from pg_class where oid='public.paid_expiry_delivery_outbox'::regclass"), true);
  for (const role of ['anon', 'authenticated', 'fixture_public']) {
    for (const signature of [
      'public.claim_paid_expiry_delivery(uuid,integer)',
      'public.finish_paid_expiry_delivery(uuid,integer,text,timestamptz)',
    ]) {
      assert.equal(await one("select has_function_privilege($1,$2,'EXECUTE') value", [role, signature]), false);
    }
    assert.equal(await one("select has_table_privilege($1,'public.paid_expiry_delivery_outbox','SELECT') value", [role]), false);
  }
  for (const permission of ['INSERT', 'UPDATE', 'DELETE', 'TRUNCATE']) {
    assert.equal(await one("select has_table_privilege('service_role','public.paid_expiry_delivery_outbox',$1) value", [permission]), false);
  }
  await db.exec('set role service_role');
  assert.deepEqual((await Promise.all([claim(main), claim(main)])).sort(), [0, 1]);
  assert.equal(await finish(main, 2, 'sent'), false, 'wrong attempt cannot finish');
  await assert.rejects(() => finish(main, 1, 'retryable'), /Invalid paid-expiry/);
  await assert.rejects(() => finish(main, 1, 'retryable', '2000-01-01T00:00:00Z'), /Invalid paid-expiry/);
  await assert.rejects(() => finish(main, 1, 'retryable', 'infinity'), /Invalid paid-expiry/);
  assert.equal(await finish(main, 1, 'retryable', await later()), true);
  assert.equal(await claim(main), 0, 'retry waits for the database time');
  await db.exec('reset role');
  await markDue(main); // fixture time travel only
  await db.exec('set role service_role');
  assert.deepEqual((await Promise.all([claim(main), claim(main)])).sort(), [0, 2]);
  assert.equal(await finish(main, 1, 'sent'), false, 'stale attempt cannot overwrite current attempt');
  assert.equal(await finish(main, 2, 'sent'), true);
  assert.equal(await finish(main, 2, 'unknown'), false, 'terminal state cannot change');
  assert.equal(await claim(main), 0);

  assert.equal(await claim(pending), 1);
  assert.equal(await claim(unknown), 1);
  assert.equal(await finish(unknown, 1, 'unknown'), true);
  await db.exec('reset role');
  await db.query("update public.paid_expiry_delivery_outbox set updated_at=clock_timestamp() - interval '60 days' where delivery_key in ($1,$2)", [pending, unknown]);
  await db.exec('set role service_role');
  assert.equal(await claim(pending), 0, 'even stale pending cannot be reclaimed');
  assert.equal(await claim(unknown), 0, 'even stale unknown cannot be reclaimed');
  assert.equal(await one('select count(*)::int value from public.paid_expiry_delivery_outbox'), 3);

  assert.equal(await claim(ok, 1), 1);
  assert.equal(await finish(ok, 1, 'retryable', await later()), false, 'last attempt cannot transition to retryable');
  assert.equal(await finish(ok, 1, 'rejected'), true);
  assert.equal(await claim(ok, 5), 0, 'higher worker maximum does not reopen terminal state');

  assert.equal(await claim(shrink, 2), 1);
  assert.equal(await finish(shrink, 1, 'retryable', await later()), true);
  await db.exec('reset role');
  await markDue(shrink);
  await db.exec('set role service_role');
  assert.equal(await claim(shrink, 5), 2, 'first claim caps future retries');
  assert.equal(await finish(shrink, 2, 'retryable', await later()), false);
  assert.equal(await finish(shrink, 2, 'blocked'), true);

  await assert.rejects(() => claim(main, 6), /Invalid paid-expiry/);
  console.log('PASS: privileges, DB clock, duplicate claims, exact pending CAS, caps, stale pending and unknown');
} finally {
  await db.close();
}

