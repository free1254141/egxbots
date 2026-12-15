-- Private, server-side cohort aggregates. No client-submitted payment flags are used.
create or replace function public.trial_growth_funnel(p_days integer default 90)
returns jsonb
language sql
stable
security invoker
set search_path = public
as $$
with bounds as (
  select now() as as_of, greatest(1, least(coalesce(p_days, 90), 180)) as days,
         now() - make_interval(days => greatest(1, least(coalesce(p_days, 90), 180))) as since
), people as materialized (
  select p.id, p.created_at, p.display_name, p.username
  from public.profiles p, bounds b where p.created_at >= b.since and p.created_at <= b.as_of
), trials as materialized (
  select t.user_id, t.started_at, t.expires_at
  from public.subscription_trials t join people p on p.id = t.user_id, bounds b
  where t.started_at >= p.created_at and t.started_at <= b.as_of and t.expires_at > t.started_at
), orders as materialized (
  select o.id, o.user_id, o.status,
         coalesce(e.activated_at, o.payment_reviewed_at, o.reviewed_at) as paid_at,
         o.created_at
  from public.local_payment_orders o
  join people p on p.id::text = o.user_id
  left join public.payment_entitlement_events e on e.payment_order_id = o.id
  cross join bounds b
  where o.provider = 'easykash' and o.amount_egp > 0
    and o.plan_id in ('pro','pro_6m','pro_1y','lifetime','pro_lifetime','chat_only','vip_only')
    and o.created_at >= p.created_at and o.created_at <= b.as_of
), paid as materialized (
  select o.* from orders o, bounds b
  where o.status = 'approved' and o.paid_at is not null and o.paid_at <= b.as_of
), trial_steps as materialized (
  select t.*,
    t.expires_at <= b.as_of as finished,
    t.expires_at + interval '7 days' <= b.as_of as matured,
    exists(select 1 from public.ai_chat_messages m where m.user_id = t.user_id
      and m.role = 'user' and m.created_at >= t.started_at
      and m.created_at < least(t.expires_at, b.as_of + interval '1 microsecond')) as activated,
    exists(select 1 from orders o where o.user_id = t.user_id::text
      and o.created_at >= t.started_at and o.created_at <= least(t.expires_at + interval '7 days', b.as_of)) as checkout,
    exists(select 1 from paid o where o.user_id = t.user_id::text
      and o.paid_at >= t.started_at and o.paid_at <= t.expires_at + interval '7 days') as converted,
    (select case when a.metadata->>'variant' in ('A','B') then a.metadata->>'variant' end
      from public.user_activity_events a where a.user_id = t.user_id and a.event_name = 'trial_started'
        and a.created_at >= t.started_at and a.created_at <= b.as_of
      order by a.created_at limit 1) as variant
  from trials t cross join bounds b
), trial_counts as (
  select count(*)::integer as total,
    count(*) filter(where not finished)::integer as active,
    count(*) filter(where finished)::integer as finished,
    count(*) filter(where matured)::integer as matured,
    count(*) filter(where activated)::integer as activated,
    count(*) filter(where activated and finished)::integer as activated_finished,
    count(*) filter(where checkout)::integer as checkout,
    count(*) filter(where converted)::integer as converted,
    count(*) filter(where converted and finished)::integer as converted_finished,
    count(*) filter(where converted and matured)::integer as converted_matured
  from trial_steps
), user_messages as (
  select m.user_id, count(*)::integer as count from public.ai_chat_messages m
  join people p on p.id = m.user_id cross join bounds b
  where m.role = 'user' and m.created_at >= p.created_at and m.created_at <= b.as_of group by m.user_id
), totals as (
  select (select count(*)::integer from people) as signups,
    (select count(*)::integer from people p, bounds b where p.created_at >= b.as_of - interval '7 days') as recent_signups,
    (select count(distinct user_id)::integer from orders) as checkout_users,
    (select count(*)::integer from orders) as orders,
    (select count(*)::integer from paid) as approved_orders,
    (select count(distinct user_id)::integer from paid) as paid_users,
    (select count(*)::integer from public.founders_offer_members f join people p on p.id = f.user_id) as founders,
    (select count(distinct a.user_id)::integer from public.user_activity_events a
      join trials t on t.user_id = a.user_id cross join bounds b
      where a.event_name = 'feature_use' and a.metadata->>'feature' = 'trial_journey'
        and a.metadata->>'action' = 'upgrade' and a.created_at >= t.started_at and a.created_at <= b.as_of) as upgrade_click_users
), campaigns as (
  select l.message_type as type, count(*)::integer as sent_count,
    count(distinct l.user_id)::integer as unique_users, max(l.sent_at) as last_sent_at
  from public.marketing_message_log l cross join bounds b
  where l.status = 'sent' and l.sent_at >= b.since and l.sent_at <= b.as_of
  group by l.message_type order by count(*) desc limit 50
), recent_people as (
  select p.id, coalesce(p.display_name, p.username, 'User') as name, p.created_at,
    t.user_id is not null as "hasTrial", coalesce(t.activated,false) as "trialActivated",
    exists(select 1 from orders o where o.user_id = p.id::text) as "hasCheckout",
    exists(select 1 from paid o where o.user_id = p.id::text) as "isPaid",
    coalesce(m.count,0) as "messagesCount",
    case when exists(select 1 from paid o where o.user_id = p.id::text) then 'Paid Subscriber'
         when exists(select 1 from orders o where o.user_id = p.id::text) then 'Checkout Initiated'
         when t.activated then 'Trial Activated (Asked Chat)'
         when t.user_id is not null then 'Trial Started' else 'Registered' end as stage,
    case when exists(select 1 from paid o where o.user_id = p.id::text) then 'emerald'
         when exists(select 1 from orders o where o.user_id = p.id::text) then 'amber'
         when t.activated then 'sky' when t.user_id is not null then 'purple' else 'zinc' end as "stageColor"
  from people p left join trial_steps t on t.user_id = p.id left join user_messages m on m.user_id = p.id
  order by p.created_at desc limit 25
), variant_counts as (
  select v.name, jsonb_build_object('started',count(t.user_id),
      'activated',count(t.user_id) filter(where t.activated),
      'converted',count(t.user_id) filter(where t.converted)) as metrics
  from (values('A'),('B')) v(name) left join trial_steps t on t.variant = v.name group by v.name
)
select jsonb_build_object(
 'ok',true,'timestamp',b.as_of,
 'scope',jsonb_build_object('days',b.days,'since',b.since,'cohort','registered_users','conversionWindowDays',7),
 'funnel',jsonb_build_object(
   'totalSignups',s.signups,'recentSignups7d',s.recent_signups,'totalTrials',t.total,
   'activeTrials',t.active,'finishedTrials',t.finished,'maturedTrials',t.matured,
   'activatedTrials',t.activated,'convertedTrials',t.converted,'trialCheckoutUsers',t.checkout,
   'trialUpgradeClickUsers',s.upgrade_click_users,'checkoutUsers',s.checkout_users,
   'totalOrdersCount',s.orders,'approvedOrdersCount',s.approved_orders,'paidCount',s.paid_users,'foundersCount',s.founders,
   'rates',jsonb_build_object(
      'trialStartRate',coalesce(round(t.total*100.0/nullif(s.signups,0),1),0),
      'trialActivationRate',coalesce(round(t.activated*100.0/nullif(t.total,0),1),0),
      'checkoutRate',coalesce(round(s.checkout_users*100.0/nullif(s.signups,0),1),0),
      'paidConversionRate',coalesce(round(s.paid_users*100.0/nullif(s.signups,0),1),0),
      'trialToPaidRate',coalesce(round(t.converted*100.0/nullif(t.total,0),1),0),
      'maturedTrialToPaidRate',coalesce(round(t.converted_matured*100.0/nullif(t.matured,0),1),0))),
 'trialFunnel',jsonb_build_object('total',t.total,'active',t.active,'finished',t.finished,
   'activated',t.activated,'activatedFinished',t.activated_finished,'converted',t.converted,
   'convertedFinished',t.converted_finished,'checkout',t.checkout,'matured',t.matured,
   'conversionRateFinished',coalesce(round(t.converted_finished*100.0/nullif(t.finished,0),1),0),
   'activationRateFinished',coalesce(round(t.activated_finished*100.0/nullif(t.finished,0),1),0),
   'conversionRateMatured',coalesce(round(t.converted_matured*100.0/nullif(t.matured,0),1),0),
   'variants',(select jsonb_object_agg(name,metrics) from variant_counts)),
 'campaigns',coalesce((select jsonb_agg(to_jsonb(c)) from campaigns c),'[]'::jsonb),
 'recentUsers',coalesce((select jsonb_agg(to_jsonb(p)) from recent_people p),'[]'::jsonb)
) from trial_counts t cross join totals s cross join bounds b;
$$;
revoke all on function public.trial_growth_funnel(integer) from public, anon, authenticated;
grant execute on function public.trial_growth_funnel(integer) to service_role;
