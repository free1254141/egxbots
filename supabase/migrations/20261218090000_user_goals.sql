-- Persistent, owner-scoped goals and immutable progress observations.
create table if not exists public.user_goals (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  kind text not null check (kind in ('portfolio_position_count', 'portfolio_cash_floor')),
  title text not null check (length(title) between 3 and 160),
  target numeric not null check (target >= 0),
  baseline numeric not null check (baseline >= 0),
  deadline date not null,
  status text not null default 'active' check (status in ('active','paused','completed','expired','cancelled')),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (id, user_id)
);
create index if not exists user_goals_owner_active_idx on public.user_goals(user_id, status);
create table if not exists public.goal_observations (
  id bigint generated always as identity primary key,
  goal_id uuid not null,
  user_id uuid not null,
  measured_at timestamptz not null default now(),
  value numeric not null check (value >= 0),
  progress_pct numeric not null check (progress_pct between 0 and 100),
  explanation text not null,
  foreign key (goal_id,user_id) references public.user_goals(id,user_id) on delete cascade
);
create index if not exists goal_observations_recent_idx on public.goal_observations(goal_id,measured_at desc);
create table if not exists public.goal_plans (
  id bigint generated always as identity primary key,
  goal_id uuid not null,
  user_id uuid not null,
  created_at timestamptz not null default now(),
  plan_summary text not null check (length(plan_summary) between 10 and 1000),
  reason text not null check (length(reason) between 5 and 500),
  foreign key (goal_id,user_id) references public.user_goals(id,user_id) on delete cascade
);
create index if not exists goal_plans_recent_idx on public.goal_plans(goal_id,created_at desc);
alter table public.user_goals enable row level security;
alter table public.goal_observations enable row level security;
alter table public.goal_plans enable row level security;
create policy user_goals_owner on public.user_goals for all to authenticated using (user_id = (select auth.uid())) with check (user_id = (select auth.uid()));
create policy goal_observations_owner on public.goal_observations for select to authenticated using (user_id = (select auth.uid()));
create policy goal_plans_owner on public.goal_plans for select to authenticated using (user_id = (select auth.uid()));
revoke all on public.user_goals, public.goal_observations, public.goal_plans from anon;
grant select,insert,update,delete on public.user_goals to authenticated;
grant select on public.goal_observations, public.goal_plans to authenticated;
