-- Dormant opt-out writer for a future account-locked delivery rollout.
-- The signed unsubscribe route must continue validating its token before any
-- service-role caller can use this RPC. This migration does not switch writers.
create function public.marketing_opt_out_under_account_lock(
    p_user_id uuid,
    p_email text
) returns boolean
language plpgsql
security definer
set search_path = pg_catalog, pg_temp
as $$
declare
    v_now timestamptz;
    v_email text;
begin
    v_email := pg_catalog.lower(pg_catalog.regexp_replace(p_email, '^[[:space:]]+|[[:space:]]+$', '', 'g'));
    if p_user_id is null or v_email is null or v_email = '' then
        raise exception 'Missing marketing opt-out identity' using errcode = '22023';
    end if;

    -- Keep the function, UUID-to-text input and seed identical to EasyKash.
    perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(p_user_id::text, 0));
    v_now := pg_catalog.clock_timestamp();

    insert into public.marketing_preferences
        (user_id, email, unsubscribed_all, unsubscribed_at, updated_at)
    values (
        p_user_id,
        v_email,
        true, v_now, v_now
    )
    on conflict (user_id) do update
       set email = excluded.email,
           unsubscribed_all = excluded.unsubscribed_all,
           unsubscribed_at = excluded.unsubscribed_at,
           updated_at = excluded.updated_at;

    return true;
end;
$$;

revoke all on function public.marketing_opt_out_under_account_lock(uuid, text) from public, anon, authenticated;
grant execute on function public.marketing_opt_out_under_account_lock(uuid, text) to service_role;

