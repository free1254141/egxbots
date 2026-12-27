\set ON_ERROR_STOP on
-- DO NOT run this against the real database. Provision a fresh empty PostgreSQL
-- database yourself named scratch_portfolio_import_test and connect via psql.
-- This fixture creates local synthetic tables/auth roles solely to exercise the
-- draft transaction logic.  It is not a migration and is not a live-policy test.
select current_database()='scratch_portfolio_import_test' as is_disposable \gset
\if :is_disposable
\else
  \echo 'STOP: fixture accepts only a fresh scratch_portfolio_import_test database.'
  \quit 3
\endif

do $$
begin
  if to_regnamespace('auth') is not null or to_regclass('public.positions') is not null then
    raise exception 'fixture_database_is_not_fresh';
  end if;
  if not exists(select 1 from pg_roles where rolname='anon') then create role anon nologin; end if;
  if not exists(select 1 from pg_roles where rolname='authenticated') then create role authenticated nologin; end if;
end
$$;
create schema auth;
create table auth.users(id uuid primary key);
create function auth.uid() returns uuid language sql stable as $$
    select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid
$$;
grant usage on schema auth to authenticated,anon;
grant execute on function auth.uid() to authenticated,anon;

create type public.symbol_source as enum ('chatbot','chatbot_image','manual');
create table public.profiles(id uuid primary key, cash_balance double precision);
create table public.positions(
    id uuid primary key default gen_random_uuid(),user_id uuid not null,
    symbol text not null,name text,source public.symbol_source,
    status text not null,quantity double precision,entry_price double precision,
    entry_at timestamptz,updated_at timestamptz default now()
);
create table public.stocks(symbol text,exchange text,name text,is_active bool,unique(symbol,exchange));
create table public.subscriptions(user_id uuid,plan_id text,status text,current_period_end timestamptz);

-- Only synthetic users.  Grant no direct table privileges to authenticated:
-- the draft's wrappers access owner-scoped records through private routines.
insert into auth.users values
('00000000-0000-0000-0000-000000000001'),('00000000-0000-0000-0000-000000000002');
insert into public.profiles values
('00000000-0000-0000-0000-000000000001',1250),('00000000-0000-0000-0000-000000000002',250);
insert into public.stocks values
('COMI','EGX','Test COMI',true),('FWRY','EGX','Test FWRY',true),
('ETEL','EGX','Test ETEL',true),('SUGR','EGX','Test SUGR',true),
('EAST','EGX','Test EAST',true),('MICH','EGX','Test MICH',true);
insert into public.positions(user_id,symbol,source,status,quantity,entry_price,entry_at) values
('00000000-0000-0000-0000-000000000001','COMI','manual','open',100,10,now()),
('00000000-0000-0000-0000-000000000001','FWRY','manual','open',20,5,now()),
('00000000-0000-0000-0000-000000000002','COMI','manual','open',9,9,now()),
('00000000-0000-0000-0000-000000000002','FWRY','manual','open',9,9,now()),
('00000000-0000-0000-0000-000000000002','ETEL','manual','open',9,9,now()),
('00000000-0000-0000-0000-000000000002','SUGR','manual','open',9,9,now()),
('00000000-0000-0000-0000-000000000002','EAST','manual','open',9,9,now());

\ir portfolio_screenshot_atomic_import_proposal.sql

set role authenticated;
select set_config('request.jwt.claim.sub','00000000-0000-0000-0000-000000000001',false);
-- Default activation must reject even the authorized caller.
do $$ begin
  begin
    perform public.preview_portfolio_screenshot('10000000-0000-0000-0000-000000000001',
      '[{"symbol":"COMI","quantity":120,"average_price":11}]');
    raise exception 'expected_disabled_failure';
  exception when others then
    if sqlerrm<>'screenshot_import_not_activated' then raise; end if;
  end;
  begin
    perform * from portfolio_screenshot_internal.confirmations;
    raise exception 'expected_private_table_denial';
  exception when insufficient_privilege then null;
  end;
end $$;
reset role;

-- Only the disposable test DB owner simulates completed integration prerequisites.
update portfolio_screenshot_internal.activation set enabled=true where singleton;
set role authenticated;
do $$
declare
    p jsonb;
    same jsonb;
begin
    p := public.preview_portfolio_screenshot('10000000-0000-0000-0000-000000000001',
        '[{"symbol":"COMI","quantity":120,"average_price":11},{"symbol":"ETEL","quantity":50,"average_price":20}]');
    same := public.preview_portfolio_screenshot('10000000-0000-0000-0000-000000000001',
        '[{"symbol":"ETEL","quantity":50.00,"average_price":20.0},{"symbol":"comi","quantity":120.000,"average_price":11.00}]');
    if (p->>'added')::int<>1 or (p->>'conflicts')::int<>1
      or p->>'confirmation_id' is distinct from same->>'confirmation_id' then
        raise exception 'preview_canonicalization_failed';
    end if;
    perform set_config('test.confirmation',p->>'confirmation_id',false);
    begin
      perform public.apply_portfolio_screenshot((p->>'confirmation_id')::uuid,
        '10000000-0000-0000-0000-000000000001','add_only');
      raise exception 'expected_conflict_failure';
    exception when others then
      if sqlerrm<>'explicit_conflict_replacement_required' then raise; end if;
    end;
end $$;
reset role;
-- Preview and rejected apply must change no holdings or cash.
do $$ begin
    if (select quantity from public.positions where user_id='00000000-0000-0000-0000-000000000001' and symbol='COMI')<>100
       or exists(select 1 from public.positions where user_id='00000000-0000-0000-0000-000000000001' and symbol='ETEL')
       or (select cash_balance from public.profiles where id='00000000-0000-0000-0000-000000000001')<>1250 then
        raise exception 'preview_or_failed_apply_wrote_portfolio';
    end if;
end $$;

-- Existing row changed between preview and apply: no partial import.
update public.positions set quantity=101,updated_at=clock_timestamp()
 where user_id='00000000-0000-0000-0000-000000000001' and symbol='COMI';
set role authenticated;
do $$ declare p jsonb; begin
    begin
      perform public.apply_portfolio_screenshot(current_setting('test.confirmation')::uuid,
        '10000000-0000-0000-0000-000000000001','replace_visible');
      raise exception 'expected_stale_failure';
    exception when others then
      if sqlerrm<>'stale_preview' then raise; end if;
    end;
    p:=public.preview_portfolio_screenshot('10000000-0000-0000-0000-000000000001',
        '[{"symbol":"COMI","quantity":120,"average_price":11},{"symbol":"ETEL","quantity":50,"average_price":20}]');
    if p->>'confirmation_id'=current_setting('test.confirmation') then raise exception 'stale_preview_reused'; end if;
    perform set_config('test.confirmation',p->>'confirmation_id',false);
end $$;

-- Wrong user cannot apply someone else's token, even with known evidence ID.
select set_config('request.jwt.claim.sub','00000000-0000-0000-0000-000000000002',false);
do $$ begin
    begin
      perform public.apply_portfolio_screenshot(current_setting('test.confirmation')::uuid,
        '10000000-0000-0000-0000-000000000001','replace_visible');
      raise exception 'expected_wrong_user_failure';
    exception when others then
      if sqlerrm<>'preview_not_found' then raise; end if;
    end;
    begin
      perform public.preview_portfolio_screenshot('10000000-0000-0000-0000-000000000003',
        '[{"symbol":"MICH","quantity":1,"average_price":5}]');
      raise exception 'expected_limit_failure';
    exception when others then
      if sqlerrm<>'holding_limit' then raise; end if;
    end;
end $$;
select set_config('request.jwt.claim.sub','00000000-0000-0000-0000-000000000001',false);

-- Explicit confirmation applies absolute quantities; repeat token is idempotent.
do $$ declare first_result jsonb; repeated jsonb; begin
    first_result:=public.apply_portfolio_screenshot(current_setting('test.confirmation')::uuid,
       '10000000-0000-0000-0000-000000000001','replace_visible');
    repeated:=public.apply_portfolio_screenshot(current_setting('test.confirmation')::uuid,
       '10000000-0000-0000-0000-000000000001','replace_visible');
    if (first_result->>'changed')::int<>2 or (repeated->>'duplicate')::boolean is not true then
        raise exception 'apply_or_replay_failed';
    end if;
    begin
      perform public.preview_portfolio_screenshot('10000000-0000-0000-0000-000000000001',
        '[{"symbol":"COMI","quantity":999,"average_price":11}]');
      raise exception 'expected_evidence_conflict';
    exception when others then
      if sqlerrm<>'evidence_conflict' then raise; end if;
    end;
    begin
      perform public.preview_portfolio_screenshot('10000000-0000-0000-0000-000000000004',
        '[{"symbol":"COMI","quantity":1}]');
      raise exception 'expected_missing_average_failure';
    exception when others then
      if sqlerrm<>'invalid_row_fields' then raise; end if;
    end;
    begin
      perform public.preview_portfolio_screenshot('10000000-0000-0000-0000-000000000005',
        '[{"symbol":"COMI","quantity":1,"average_price":10},{"symbol":"comi","quantity":2,"average_price":10}]');
      raise exception 'expected_duplicate_symbol_failure';
    exception when others then
      if sqlerrm<>'duplicate_evidence_symbol' then raise; end if;
    end;
end $$;
reset role;

-- User's unseen FWRY holding, recorded cash, and other owner's positions remain unchanged.
do $$ begin
    if (select quantity from public.positions where user_id='00000000-0000-0000-0000-000000000001' and symbol='COMI')<>120
       or (select entry_price from public.positions where user_id='00000000-0000-0000-0000-000000000001' and symbol='COMI')<>11
       or (select quantity from public.positions where user_id='00000000-0000-0000-0000-000000000001' and symbol='ETEL')<>50
       or (select count(*) from public.positions where user_id='00000000-0000-0000-0000-000000000001')<>3
       or (select quantity from public.positions where user_id='00000000-0000-0000-0000-000000000001' and symbol='FWRY')<>20
       or (select cash_balance from public.profiles where id='00000000-0000-0000-0000-000000000001')<>1250
       or (select count(*) from public.positions where user_id='00000000-0000-0000-0000-000000000002' and quantity=9)<>5 then
        raise exception 'absolute_merge_or_isolation_failed';
    end if;
end $$;

\echo 'Fixture passed (single-threaded local transactions only). Integration requires concurrent writer and real staging RLS tests.'

