-- ARTORO Android push: append-only link-attempt history + device facts.
--
-- The journey funnel counter stays in public.market_cache (one row per
-- install/stage/code, counting distinct installs). This table adds the
-- history that counter overwrites: every reported stage appends here, but
-- repeats of the same (install, stage, code) inside one 15-minute dedupe
-- window fold into a single row whose attempt_count increments, so a retry
-- loop cannot grow the table per attempt. The record RPC additionally caps
-- history at the newest 200 rows per install and prunes rows older than
-- 90 days in bounded batches, keeping the table small without a cron job.
--
-- Rows hold only a hashed random install id, the stage/failure code and
-- non-sensitive device facts (app version, Android version, phone
-- make/model). No FCM tokens, enrollment grants, device secrets, user ids
-- or hardware identifiers are ever stored here.
--
-- Safe to deploy the web code before applying this migration: the writer
-- treats a missing table/RPC as "history unavailable" and keeps the funnel
-- counter working; history simply starts once this file is applied.

create table public.artoro_push_diagnostic_attempts (
  id bigint generated always as identity primary key,
  visitor_hash text not null check (visitor_hash ~ '^[0-9a-f]{24}$'),
  event text not null check (event in (
    'app_first_open', 'native_ready', 'signed_in', 'permission_requested',
    'permission_granted', 'permission_denied', 'notifications_disabled',
    'token_requested', 'token_received', 'token_failed', 'token_refreshed',
    'grant_issued', 'grant_failed', 'registration_started',
    'registration_succeeded', 'registration_failed', 'linked',
    'native_timeout', 'network_error', 'device_unregistered'
  )),
  -- '' means "no failure code" so the dedupe unique key needs no expression.
  code text not null default '' check (code in (
    '', 'PERMISSION_DENIED', 'NOTIFICATIONS_DISABLED', 'PLAY_SERVICES_MISSING',
    'TOKEN_TIMEOUT', 'TOKEN_FETCH_FAILED', 'BRIDGE_TIMEOUT', 'AUTH_REQUIRED',
    'GRANT_EXPIRED', 'DATABASE_WRITE_FAILED', 'ACCOUNT_OPT_OUT',
    'TOKEN_UNREGISTERED', 'NETWORK_ERROR', 'ENROLLMENT_DISABLED', 'SUPERSEDED'
  )),
  app_version text check (char_length(app_version) <= 32),
  app_version_code integer check (app_version_code > 0),
  android_version text check (char_length(android_version) <= 16),
  android_sdk integer check (android_sdk between 1 and 200),
  manufacturer text check (char_length(manufacturer) <= 48),
  model text check (char_length(model) <= 64),
  window_start timestamptz not null,
  first_at timestamptz not null default now(),
  last_at timestamptz not null default now(),
  attempt_count integer not null default 1 check (attempt_count between 1 and 999999),
  check (last_at >= first_at),
  unique (visitor_hash, event, code, window_start)
);
create index artoro_push_diagnostic_attempts_last_idx
  on public.artoro_push_diagnostic_attempts (last_at desc);
create index artoro_push_diagnostic_attempts_visitor_idx
  on public.artoro_push_diagnostic_attempts (visitor_hash, last_at desc);

alter table public.artoro_push_diagnostic_attempts enable row level security;
revoke all on table public.artoro_push_diagnostic_attempts
  from public, anon, authenticated;
grant select, insert, update, delete on table public.artoro_push_diagnostic_attempts
  to service_role;

-- One call per reported stage. Folding, the per-install cap and retention
-- pruning happen in the same transaction as the insert, so concurrent
-- reports from one install cannot race past the dedupe window or the cap.
create function public.artoro_push_record_attempt(
  p_visitor_hash text,
  p_event text,
  p_code text,
  p_app_version text,
  p_app_version_code integer,
  p_android_version text,
  p_android_sdk integer,
  p_manufacturer text,
  p_model text
) returns void language plpgsql security invoker set search_path = '' as $$
declare
  v_now timestamptz := now();
  -- 15-minute dedupe bucket (epoch-aligned, timezone-independent).
  v_window timestamptz := to_timestamp(floor(extract(epoch from now()) / 900) * 900);
begin
  insert into public.artoro_push_diagnostic_attempts (
    visitor_hash, event, code,
    app_version, app_version_code, android_version, android_sdk,
    manufacturer, model, window_start, first_at, last_at, attempt_count
  ) values (
    p_visitor_hash, p_event, coalesce(p_code, ''),
    p_app_version, p_app_version_code, p_android_version, p_android_sdk,
    p_manufacturer, p_model, v_window, v_now, v_now, 1
  )
  on conflict (visitor_hash, event, code, window_start) do update set
    attempt_count = least(
      public.artoro_push_diagnostic_attempts.attempt_count + 1, 999999),
    last_at = v_now,
    -- Keep the freshest device facts, but never erase known facts with a
    -- report from an old client that sent none.
    app_version = coalesce(excluded.app_version,
      public.artoro_push_diagnostic_attempts.app_version),
    app_version_code = coalesce(excluded.app_version_code,
      public.artoro_push_diagnostic_attempts.app_version_code),
    android_version = coalesce(excluded.android_version,
      public.artoro_push_diagnostic_attempts.android_version),
    android_sdk = coalesce(excluded.android_sdk,
      public.artoro_push_diagnostic_attempts.android_sdk),
    manufacturer = coalesce(excluded.manufacturer,
      public.artoro_push_diagnostic_attempts.manufacturer),
    model = coalesce(excluded.model,
      public.artoro_push_diagnostic_attempts.model);

  -- Per-install cap: newest 200 attempt rows, older history drops off.
  delete from public.artoro_push_diagnostic_attempts
  where visitor_hash = p_visitor_hash
    and id in (
      select id from public.artoro_push_diagnostic_attempts
      where visitor_hash = p_visitor_hash
      order by last_at desc, id desc
      offset 200
    );

  -- Retention: 90 days, pruned in a bounded batch per call so no single
  -- diagnostic write ever scans or deletes an unbounded backlog.
  delete from public.artoro_push_diagnostic_attempts
  where id in (
    select id from public.artoro_push_diagnostic_attempts
    where last_at < v_now - interval '90 days'
    order by last_at asc
    limit 500
  );
end;
$$;
revoke execute on function public.artoro_push_record_attempt(
  text, text, text, text, integer, text, integer, text, text)
  from public, anon, authenticated;
grant execute on function public.artoro_push_record_attempt(
  text, text, text, text, integer, text, integer, text, text)
  to service_role;

comment on table public.artoro_push_diagnostic_attempts is
  'ARTORO push link-attempt history: hashed install id + stage/code + app/Android/model facts only. 15-minute dedupe window with counter, 200 rows/install cap, 90-day retention (enforced in artoro_push_record_attempt).';
