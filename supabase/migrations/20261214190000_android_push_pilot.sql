-- One explicitly enrolled Android device per pilot account. No browser/anon
-- access to delivery endpoints or encryption keys.
create table public.android_push_pilot_devices (
  user_id uuid primary key references auth.users(id) on delete cascade,
  endpoint text not null check (char_length(endpoint) between 1 and 1024),
  p256dh text not null check (char_length(p256dh) = 87),
  auth_key text not null check (char_length(auth_key) = 22),
  registration_id uuid not null,
  last_test_at timestamptz not null default 'epoch'
);
alter table public.android_push_pilot_devices enable row level security;
revoke all on table public.android_push_pilot_devices from public, anon, authenticated;
grant select, insert, update, delete on table public.android_push_pilot_devices to service_role;
