-- Apply to the regional Saudi Supabase project (SAUDI_SUPABASE), not only the
-- primary EGX project. The Saudi scanner loads price-adjusting corporate
-- action dates from this table and currently receives PGRST205 there.
-- Safe to run multiple times.

create table if not exists public.corporate_actions (
  id bigserial primary key,
  symbol text not null,
  exchange text not null default 'TADAWUL',
  action_type text not null,
  title text not null,
  action_date date,
  published_at timestamptz,
  url text,
  source text,
  sentiment_score double precision,
  sentiment_label text,
  details jsonb,
  confidence double precision default 0.5,
  origin text default 'scheduler',
  dedupe_key text not null,
  created_at timestamptz default now(),
  updated_at timestamptz default now()
);

alter table public.corporate_actions
  add column if not exists symbol text,
  add column if not exists exchange text default 'TADAWUL',
  add column if not exists action_type text,
  add column if not exists title text,
  add column if not exists action_date date,
  add column if not exists published_at timestamptz,
  add column if not exists url text,
  add column if not exists source text,
  add column if not exists sentiment_score double precision,
  add column if not exists sentiment_label text,
  add column if not exists details jsonb,
  add column if not exists confidence double precision default 0.5,
  add column if not exists origin text default 'scheduler',
  add column if not exists dedupe_key text,
  add column if not exists created_at timestamptz default now(),
  add column if not exists updated_at timestamptz default now();

create unique index if not exists corporate_actions_dedupe_idx
  on public.corporate_actions (dedupe_key);

create index if not exists corporate_actions_symbol_published_idx
  on public.corporate_actions (symbol, exchange, published_at desc);

create index if not exists corporate_actions_type_published_idx
  on public.corporate_actions (action_type, published_at desc);

-- Service-role backend access only. RLS stays enabled with no public policy,
-- matching the primary project.
alter table public.corporate_actions enable row level security;

grant select, insert, update, delete
  on table public.corporate_actions
  to service_role;

grant usage, select
  on sequence public.corporate_actions_id_seq
  to service_role;

notify pgrst, 'reload schema';
