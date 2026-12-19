-- Shared, dormant ledger for a paid-expiry delivery. This does not select
-- recipients, schedule work, or send anything. Unresolved claims never expire.
create table public.paid_expiry_delivery_outbox (
    delivery_key uuid primary key,
    attempts integer not null check (attempts between 1 and 5),
    max_attempts integer not null check (max_attempts between 1 and 5),
    state text not null check (state in ('pending', 'sent', 'retryable', 'rejected', 'blocked', 'unknown')),
    retry_after timestamptz,
    created_at timestamptz not null default clock_timestamp(),
    updated_at timestamptz not null default clock_timestamp(),
    check (attempts <= max_attempts),
    check ((state = 'retryable') = (retry_after is not null))
);

alter table public.paid_expiry_delivery_outbox enable row level security;
revoke all on table public.paid_expiry_delivery_outbox from public, anon, authenticated, service_role;
-- Inspection is allowed for reconciliation; all state changes remain behind the RPCs.
grant select on table public.paid_expiry_delivery_outbox to service_role;

create function public.claim_paid_expiry_delivery(
    p_delivery_key uuid,
    p_max_attempts integer
) returns integer
language plpgsql
security definer
set search_path = pg_catalog, pg_temp
as $$
declare
    v_attempt integer;
    v_now timestamptz := clock_timestamp();
begin
    if p_delivery_key is null or p_max_attempts is null or p_max_attempts not between 1 and 5 then
        raise exception 'Invalid paid-expiry delivery claim' using errcode = '22023';
    end if;

    -- The unique arbiter also serializes competing workers when the row does
    -- not exist yet. After a conflict, PostgreSQL evaluates the predicate
    -- against the current locked row, not a stale read from the caller.
    insert into public.paid_expiry_delivery_outbox as ledger
        (delivery_key, attempts, max_attempts, state, created_at, updated_at)
    values (p_delivery_key, 1, p_max_attempts, 'pending', v_now, v_now)
    on conflict (delivery_key) do update
       set attempts = ledger.attempts + 1,
           max_attempts = least(ledger.max_attempts, excluded.max_attempts),
           state = 'pending',
           retry_after = null,
           updated_at = v_now
     where ledger.state = 'retryable'
       and ledger.retry_after <= v_now
       and ledger.attempts < least(ledger.max_attempts, excluded.max_attempts)
    returning attempts into v_attempt;

    return coalesce(v_attempt, 0);
end;
$$;

create function public.finish_paid_expiry_delivery(
    p_delivery_key uuid,
    p_attempt integer,
    p_state text,
    p_retry_after timestamptz default null
) returns boolean
language plpgsql
security definer
set search_path = pg_catalog, pg_temp
as $$
declare
    v_now timestamptz := clock_timestamp();
begin
    if p_delivery_key is null or p_attempt is null or p_attempt not between 1 and 5
       or p_state is null or p_state not in ('sent', 'retryable', 'rejected', 'blocked', 'unknown')
       or ((p_state = 'retryable') <> (p_retry_after is not null))
       or (p_retry_after is not null and (not isfinite(p_retry_after) or p_retry_after <= v_now))
    then
        raise exception 'Invalid paid-expiry delivery outcome' using errcode = '22023';
    end if;

    -- Compare and set: only the caller's exact pending attempt can finish.
    -- Pending is retained after a crash; unknown is terminal for auto-retry.
    update public.paid_expiry_delivery_outbox
       set state = p_state,
           retry_after = p_retry_after,
           updated_at = v_now
     where delivery_key = p_delivery_key
       and attempts = p_attempt
       and state = 'pending'
       and (p_state <> 'retryable' or attempts < max_attempts);

    return found;
end;
$$;

revoke all on function public.claim_paid_expiry_delivery(uuid, integer) from public, anon, authenticated;
revoke all on function public.finish_paid_expiry_delivery(uuid, integer, text, timestamptz) from public, anon, authenticated;
grant execute on function public.claim_paid_expiry_delivery(uuid, integer) to service_role;
grant execute on function public.finish_paid_expiry_delivery(uuid, integer, text, timestamptz) to service_role;

