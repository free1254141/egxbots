-- Telegram report texts (daily outlook, weekly performance, buy-hold) are
-- stored as website reports so app notifications deep-link to their pages.
alter table public.daily_social_reports
  drop constraint if exists daily_social_reports_kind_check;
alter table public.daily_social_reports
  add constraint daily_social_reports_kind_check
  check (kind in ('stock','accumulation','market','follow_up','outlook','weekly','no_buy'));
alter table public.daily_social_reports
  alter column job_run_id drop not null;
