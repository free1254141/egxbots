-- ARTORO subscription notifications; no client-side reads of device keys.
create table public.artoro_push_pairings (
  code_hash text primary key check (code_hash ~ '^[0-9a-f]{64}$'),
  user_id uuid not null unique references auth.users(id) on delete cascade,
  expires_at timestamptz not null default (now() + interval '5 minutes')
);
create table public.artoro_push_devices (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users(id) on delete cascade,
  token text not null unique check (token ~ '^[A-Za-z0-9:_-]{32,1024}$'),
  secret_hash text not null unique check (secret_hash ~ '^[0-9a-f]{64}$'),
  seen_at timestamptz not null default now()
);
create index artoro_push_devices_user_idx on public.artoro_push_devices(user_id);
create table public.artoro_push_delivery (
  event_key text not null check (char_length(event_key) between 1 and 160),
  device_id uuid not null references public.artoro_push_devices(id) on delete cascade,
  reserved_at timestamptz not null default now(),
  primary key (event_key, device_id)
);
create index artoro_push_delivery_reserved_idx on public.artoro_push_delivery(reserved_at);
alter table public.artoro_push_pairings enable row level security;
alter table public.artoro_push_devices enable row level security;
alter table public.artoro_push_delivery enable row level security;
revoke all on table public.artoro_push_pairings, public.artoro_push_devices, public.artoro_push_delivery
  from public, anon, authenticated;
grant select, insert, update, delete on table public.artoro_push_pairings, public.artoro_push_devices,
  public.artoro_push_delivery to service_role;

-- Consuming the short-lived challenge and taking ownership are one transaction.
create function public.artoro_push_redeem(p_code text, p_token text, p_secret text)
returns boolean language plpgsql security invoker set search_path = '' as $$
declare owner_id uuid;
begin
  delete from public.artoro_push_pairings
    where code_hash = p_code and expires_at > now() returning user_id into owner_id;
  if owner_id is null then return false; end if;
  insert into public.artoro_push_devices (user_id, token, secret_hash)
    values (owner_id, p_token, p_secret)
    on conflict(token) do update set user_id = excluded.user_id,
      secret_hash = excluded.secret_hash, seen_at = now();
  return true;
end;
$$;
revoke execute on function public.artoro_push_redeem(text,text,text) from public, anon, authenticated;
grant execute on function public.artoro_push_redeem(text,text,text) to service_role;

-- Daily reports and signal updates go only to opted-in devices with active VIP access.
-- This matches the existing Telegram VIP plan set, including valid Pro trials.
create function public.artoro_push_vip_devices(p_after uuid, p_limit integer)
returns table (id uuid, token text) language sql stable security invoker set search_path = '' as $$
  select d.id, d.token from public.artoro_push_devices d
  where (p_after is null or d.id > p_after) and d.seen_at > now() - interval '60 days'
    and (
      exists (select 1 from public.subscriptions s where s.user_id = d.user_id
        and s.status in ('active', 'trialing')
        and s.plan_id in ('pro', 'pro_6m', 'pro_1y', 'lifetime', 'vip_only')
        and (s.plan_id = 'lifetime' or s.current_period_end > now()))
      or exists (select 1 from public.subscription_trials t where t.user_id = d.user_id
        and t.expires_at > now())
    )
  order by d.id limit least(greatest(p_limit, 1), 200);
$$;
revoke execute on function public.artoro_push_vip_devices(uuid,integer) from public, anon, authenticated;
grant execute on function public.artoro_push_vip_devices(uuid,integer) to service_role;
