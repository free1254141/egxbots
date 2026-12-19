import { PGlite } from '@electric-sql/pglite';
import { readFileSync } from 'node:fs';
import assert from 'node:assert/strict';

const db = new PGlite();
try {
  await db.exec(`
    CREATE TABLE public.profiles (id uuid PRIMARY KEY, created_at timestamptz);
    CREATE TABLE public.subscription_trials (user_id uuid PRIMARY KEY, started_at timestamptz, expires_at timestamptz);
    CREATE TABLE public.ai_chat_messages (user_id uuid, session_id uuid, role text, metadata jsonb, created_at timestamptz);
    CREATE TABLE public.user_activity_events (user_id uuid, event_name text, path text, metadata jsonb, created_at timestamptz);
  `);
  const query = readFileSync(new URL('./trial-first-value-report.sql', import.meta.url), 'utf8');
  const asOf = '2026-12-19T16:31:35Z';
  const run = async (days = 90) => (await db.query(query, [asOf, days])).rows;
  const total = async (days = 90) => (await run(days)).find(row => row.signup_month === 'TOTAL');
  const id = (n) => '00000000-0000-4000-8000-' + String(n).padStart(12, '0');
  const add = async (user, session, role, ref, ts, source = 'web_chat') => {
    await db.query('INSERT INTO ai_chat_messages VALUES ($1,$2,$3,$4,$5)', [
      id(user), id(session), role, { chat_source: source, feedback_ref: ref }, ts,
    ]);
  };
  assert.equal((await total()).trials, 0);
  for (let n = 1; n <= 9; n++) {
    // UTC this is still November; the signup falls in December in Cairo.
    await db.query("INSERT INTO profiles VALUES ($1,'2026-11-30T22:01:00Z')", [id(n)]);
    await db.query("INSERT INTO subscription_trials VALUES ($1,'2026-12-01T08:00:00Z','2026-12-04T08:00:00Z')", [id(n)]);
  }

  const start = '2026-12-01T08:00:00Z';
  const reply = '2026-12-01T08:01:00Z';
  await add(1, 101, 'user', 'same-turn', start);
  await add(1, 101, 'assistant', 'same-turn', reply);
  await add(1, 101, 'assistant', 'same-turn', reply); // retry/dedup by person
  await add(2, 102, 'user', 'wrong-session', start);
  await add(2, 202, 'assistant', 'wrong-session', reply);
  await add(3, 103, 'user', 'wrong-owner', start);
  await add(7, 103, 'assistant', 'wrong-owner', reply);
  await add(4, 104, 'user', 'too-late', start);
  await add(4, 104, 'assistant', 'too-late', '2026-12-04T08:00:00Z');
  await add(5, 105, 'user', 'wrong-source', start);
  await add(5, 105, 'assistant', 'wrong-source', reply, 'telegram');
  await add(6, 106, 'user', 'different-reply', start);
  await add(6, 106, 'assistant', 'unrelated', reply);
  await add(8, 108, 'user', 'too-early', '2026-12-01T07:59:59Z');
  await add(8, 108, 'assistant', 'too-early', reply);
  await add(9, 109, 'user', '', start);
  await add(9, 109, 'assistant', '', reply);

  const visible = (user, ts, metadata, path = '/chat', name = 'feature_use') => db.query(
    'INSERT INTO public.user_activity_events VALUES ($1,$2,$3,$4,$5)',
    [id(user), name, path, { feature: 'trial_journey', action: 'first_reply_visible', version: 1, ...metadata }, ts],
  );
  await visible(1, reply);
  await visible(1, reply); // deduplicated per trial
  await visible(2, reply); // browser-reported even without a paired persisted reply
  await visible(3, reply, { version: '1' }); // typed schema version
  await visible(4, '2026-12-04T08:00:00Z'); // expired
  await visible(5, reply, {}, '/profile');
  await visible(6, reply, { action: 'upgrade' });
  await visible(7, reply, {}, '/chat', 'page_view');
  await visible(8, '2026-12-01T07:59:59Z'); // before trial
  await visible(9, '2026-12-20T00:00:00Z'); // after snapshot

  const rows = await run(300);
  assert.equal(rows[0].signup_month, '2026-12');
  assert.deepEqual(rows[1], {
    signup_month: 'TOTAL', trials: 9, expired_trials: 9, trials_with_recorded_question: 7,
    trials_with_paired_persisted_web_reply: 1,
    trials_with_reported_visible_web_reply: 2, questions_without_confirmed_web_reply: 6,
  });
  assert.equal((await total(1)).trials, 0);
  console.log('PASS: empty/dated cohort, Cairo month, owner/session/turn matching, dedup, cutoff, source and start/expiry matching');
} finally {
  await db.close();
}
