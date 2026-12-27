-- DRAFT ONLY, intentionally outside supabase/migrations. DO NOT RUN IN PRODUCTION.
-- Before registering as a migration, require ALL portfolio writes (web + chat + service role)
-- to acquire the same user profile lock as the ledger; enforce one canonical open row/symbol
-- after audited duplicate handling; verify RLS/role grants in staging; exercise the companion
-- disposable-db fixture. Activation is OFF by default even if this draft is run.
-- This imports a snapshot, not a purchase/sale: no cash, transaction history, or unseen positions
-- change. Only EGX positions with user-confirmed visible quantity and actual average are accepted.
-- A trusted backend must issue a stable evidence_id from its owned evidence record, render the
-- preview and receive explicit user confirmation/choice independently of the model before apply.
-- The model must have NO unconfirmed path to call apply. RPC authorization alone is not proof
-- that the user saw and agreed to a preview.
begin;

create schema portfolio_screenshot_internal;
revoke all on schema portfolio_screenshot_internal from public, anon, authenticated;
grant usage on schema portfolio_screenshot_internal to authenticated;

create table portfolio_screenshot_internal.activation (
    singleton boolean primary key default true check (singleton),
    enabled boolean not null default false
);
insert into portfolio_screenshot_internal.activation(singleton, enabled) values (true,false);

create table portfolio_screenshot_internal.confirmations (
    owner_id uuid not null references auth.users(id) on delete cascade,
    confirmation_id uuid not null default pg_catalog.gen_random_uuid(),
    evidence_id uuid not null,
    desired_hash text not null,
    desired_rows jsonb,
    before_hash text,
    preview jsonb,
    created_at timestamptz not null default now(),
    expires_at timestamptz not null default (now() + interval '15 minutes'),
    applied_at timestamptz,
    applied_mode text check (applied_mode in ('add_only','replace_visible')),
    result jsonb,
    primary key(owner_id, confirmation_id)
);
create unique index screenshot_one_apply_per_evidence
    on portfolio_screenshot_internal.confirmations(owner_id,evidence_id)
    where applied_at is not null;
create index screenshot_preview_evidence_idx
    on portfolio_screenshot_internal.confirmations(owner_id,evidence_id,created_at desc);
alter table portfolio_screenshot_internal.activation enable row level security;
alter table portfolio_screenshot_internal.confirmations enable row level security;
revoke all on all tables in schema portfolio_screenshot_internal from public, anon, authenticated;

create function portfolio_screenshot_internal.hash_json(v jsonb)
returns text language sql immutable security invoker set search_path = '' as $$
    select pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(v::text,'UTF8')),'hex')
$$;

create function portfolio_screenshot_internal.fingerprint(p_owner uuid)
returns text language sql stable security invoker set search_path = '' as $$
    select portfolio_screenshot_internal.hash_json(coalesce(
        jsonb_agg(jsonb_build_object(
            'id',p.id,'symbol',p.symbol,'status',p.status,
            'quantity',p.quantity,'entry_price',p.entry_price,'updated_at',p.updated_at
        ) order by p.id), '[]'::jsonb))
    from public.positions p
    where p.user_id=p_owner and lower(p.status::text)='open'
$$;

-- Derive current account limit in DB, not from any caller-supplied plan/limit.
-- Matches the latest ledger migration 20261119031500; count unknown open
-- positions conservatively, and allow correction of existing symbols if limit
-- was reduced, but never add more symbols over the current plan cap.
create function portfolio_screenshot_internal.plan_limit(p_owner uuid)
returns integer language sql stable security invoker set search_path = '' as $$
    select case when exists (
        select 1 from public.subscriptions
        where user_id=p_owner
          and lower(plan_id) in ('pro','pro_6m','pro_1y','lifetime','pro_lifetime','chat_only')
          and lower(status) in ('active','trialing')
          and (current_period_end is null or current_period_end>now())
    ) then 15 else 5 end
$$;

create function portfolio_screenshot_internal.canonical_rows(p_rows jsonb)
returns jsonb language plpgsql security invoker set search_path = '' as $$
declare
    row_data jsonb;
    sym text;
    qty numeric;
    avg_cost numeric;
    canonical jsonb := '[]'::jsonb;
begin
    if p_rows is null or jsonb_typeof(p_rows) <> 'array' then
        raise exception 'invalid_rows';
    end if;
    if jsonb_array_length(p_rows) not between 1 and 100 then
        raise exception 'invalid_rows_count';
    end if;
    for row_data in select value from jsonb_array_elements(p_rows) loop
        if jsonb_typeof(row_data) <> 'object' then raise exception 'invalid_row'; end if;
        if jsonb_typeof(row_data->'symbol') is distinct from 'string'
           or jsonb_typeof(row_data->'quantity') is distinct from 'number'
           or jsonb_typeof(row_data->'average_price') is distinct from 'number'
           or exists(select 1 from jsonb_object_keys(row_data) as k(key)
                     where k.key not in ('symbol','quantity','average_price')) then
            raise exception 'invalid_row_fields';
        end if;
        sym := upper(btrim(row_data->>'symbol'));
        qty := (row_data->>'quantity')::numeric;
        avg_cost := (row_data->>'average_price')::numeric;
        -- Match existing portfolio four-decimal bookkeeping; never silently round.
        if sym='' or length(sym)>32
           or qty<=0 or avg_cost<=0 or qty>1000000000000 or avg_cost>1000000000000
           or qty<>trunc(qty,4) or avg_cost<>trunc(avg_cost,4)
           or qty::double precision::numeric<>qty or avg_cost::double precision::numeric<>avg_cost
           or qty::text in ('NaN','Infinity','-Infinity')
           or avg_cost::text in ('NaN','Infinity','-Infinity') then
            raise exception 'invalid_visible_quantity_or_average';
        end if;
        if exists(select 1 from jsonb_array_elements(canonical) x where x->>'symbol'=sym) then
            raise exception 'duplicate_evidence_symbol';
        end if;
        if not exists(select 1 from public.stocks
                      where symbol=sym and exchange='EGX' and is_active is true) then
            raise exception 'unknown_or_inactive_egx_symbol';
        end if;
        canonical := canonical || jsonb_build_array(jsonb_build_object(
            'symbol',sym,'quantity',trim_scale(qty),'average_price',trim_scale(avg_cost)));
    end loop;
    return (select jsonb_agg(x order by x->>'symbol') from jsonb_array_elements(canonical) x);
end
$$;

-- A preview returns numerical differences for precisely the submitted symbols.
-- All other open rows are only read to enforce stale state and account cap.
create function portfolio_screenshot_internal.diff_visible(p_owner uuid, p_rows jsonb)
returns jsonb language plpgsql security invoker set search_path = '' as $$
declare
    requested jsonb;
    held public.positions%rowtype;
    sym text;
    qty numeric;
    avg_cost numeric;
    action text;
    current_count integer;
    added integer := 0;
    conflicts integer := 0;
    unchanged integer := 0;
    cap integer;
    changes jsonb := '[]'::jsonb;
begin
    cap := portfolio_screenshot_internal.plan_limit(p_owner);
    select count(distinct upper(btrim(symbol))) into current_count from public.positions
      where user_id=p_owner and lower(status::text)='open';
    for requested in select value from jsonb_array_elements(p_rows) loop
        sym := requested->>'symbol';
        qty := (requested->>'quantity')::numeric;
        avg_cost := (requested->>'average_price')::numeric;
        if (select count(*) from public.positions
            where user_id=p_owner and lower(status::text)='open' and upper(btrim(symbol))=sym)>1 then
            raise exception 'duplicate_existing_holdings';
        end if;
        select * into held from public.positions
          where user_id=p_owner and lower(status::text)='open' and upper(btrim(symbol))=sym;
        if not found then
            action := 'add';
            added := added+1;
        elsif held.quantity::numeric=qty and held.entry_price::numeric=avg_cost then
            action := 'unchanged';
            unchanged := unchanged+1;
        else
            action := 'conflict';
            conflicts := conflicts+1;
        end if;
        changes := changes || jsonb_build_array(requested || jsonb_build_object(
            'action',action,'existing_quantity',held.quantity,
            'existing_average_price',held.entry_price));
    end loop;
    if added>0 and current_count+added>cap then raise exception 'holding_limit'; end if;
    return jsonb_build_object('changes',changes,'added',added,'conflicts',conflicts,
        'unchanged',unchanged,'current_count',current_count,'limit',cap,
        'allowed_choices',case when conflicts=0 then jsonb_build_array('add_only')
                         else jsonb_build_array('replace_visible') end);
end
$$;

-- Private definer helpers intentionally own inaccessible confirmation records.
-- They are not exposed via PostgREST schema; public invoker wrappers forward
-- under the authenticated user's JWT. Every helper scopes all reads/writes to auth.uid().
create function portfolio_screenshot_internal.prepare(p_evidence_id uuid,p_rows jsonb)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
    own uuid := auth.uid();
    desired jsonb;
    desired_digest text;
    before_digest text;
    changes jsonb;
    previous portfolio_screenshot_internal.confirmations%rowtype;
begin
    if own is null then raise exception 'unauthorized'; end if;
    if not exists(select 1 from portfolio_screenshot_internal.activation where singleton and enabled) then
        raise exception 'screenshot_import_not_activated';
    end if;
    if p_evidence_id is null then raise exception 'evidence_required'; end if;
    desired := portfolio_screenshot_internal.canonical_rows(p_rows);
    desired_digest := portfolio_screenshot_internal.hash_json(desired);
    -- Same per-owner lock as record_portfolio_transaction.
    perform 1 from public.profiles where id=own for update;
    if not found then raise exception 'profile_unavailable'; end if;
    select * into previous from portfolio_screenshot_internal.confirmations
      where owner_id=own and evidence_id=p_evidence_id and applied_at is not null;
    if found then
        if previous.desired_hash<>desired_digest then raise exception 'evidence_conflict'; end if;
        return previous.result || jsonb_build_object('duplicate',true);
    end if;
    before_digest := portfolio_screenshot_internal.fingerprint(own);
    changes := portfolio_screenshot_internal.diff_visible(own, desired);
    select * into previous from portfolio_screenshot_internal.confirmations
      where owner_id=own and evidence_id=p_evidence_id and applied_at is null
        and desired_hash=desired_digest and before_hash=before_digest and preview=changes and expires_at>now()
      order by created_at desc limit 1;
    if found then
        return changes || jsonb_build_object('confirmation_id',previous.confirmation_id,
            'evidence_id',p_evidence_id,'expires_at',previous.expires_at,'preview_only',true);
    end if;
    insert into portfolio_screenshot_internal.confirmations(owner_id,evidence_id,
        desired_hash,desired_rows,before_hash,preview)
      values (own,p_evidence_id,desired_digest,desired,before_digest,changes)
      returning * into previous;
    return changes || jsonb_build_object('confirmation_id',previous.confirmation_id,
        'evidence_id',p_evidence_id,'expires_at',previous.expires_at,'preview_only',true);
end
$$;

create function portfolio_screenshot_internal.apply(p_confirmation_id uuid,p_evidence_id uuid,p_mode text)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
    own uuid := auth.uid();
    prepared portfolio_screenshot_internal.confirmations%rowtype;
    prior portfolio_screenshot_internal.confirmations%rowtype;
    changes jsonb;
    item jsonb;
    sym text;
    qty numeric;
    avg_cost numeric;
    stock_name text;
    changed integer := 0;
    affected integer;
    result_payload jsonb;
begin
    if own is null then raise exception 'unauthorized'; end if;
    if not exists(select 1 from portfolio_screenshot_internal.activation where singleton and enabled) then
        raise exception 'screenshot_import_not_activated';
    end if;
    if p_confirmation_id is null or p_evidence_id is null or p_mode is null
       or p_mode not in ('add_only','replace_visible') then raise exception 'explicit_choice_required'; end if;
    perform 1 from public.profiles where id=own for update;
    if not found then raise exception 'profile_unavailable'; end if;
    select * into prepared from portfolio_screenshot_internal.confirmations
      where owner_id=own and confirmation_id=p_confirmation_id and evidence_id=p_evidence_id for update;
    if not found then raise exception 'preview_not_found'; end if;
    if prepared.applied_at is not null then
        if prepared.applied_mode<>p_mode then raise exception 'confirmation_conflict'; end if;
        return prepared.result || jsonb_build_object('duplicate',true);
    end if;
    select * into prior from portfolio_screenshot_internal.confirmations
      where owner_id=own and evidence_id=p_evidence_id and applied_at is not null;
    if found then
        if prior.desired_hash<>prepared.desired_hash or prior.applied_mode<>p_mode then
            raise exception 'evidence_conflict';
        end if;
        return prior.result || jsonb_build_object('duplicate',true);
    end if;
    if prepared.expires_at<=now() then raise exception 'preview_expired'; end if;
    -- Profile lock serializes all cooperative writers. Lock current rows too; the
    -- activation prerequisite is essential because row locks alone cannot prevent
    -- new open rows inserted by legacy direct writers or lost updates after commit.
    perform 1 from public.positions where user_id=own and lower(status::text)='open'
      order by id for update;
    if portfolio_screenshot_internal.fingerprint(own) is distinct from prepared.before_hash then
        raise exception 'stale_preview';
    end if;
    if portfolio_screenshot_internal.canonical_rows(prepared.desired_rows) is distinct from prepared.desired_rows then
        raise exception 'invalid_preview_rows';
    end if;
    changes := portfolio_screenshot_internal.diff_visible(own,prepared.desired_rows);
    -- Re-evaluate plan and stock availability in apply; fail if action set differs.
    if changes is distinct from prepared.preview then raise exception 'stale_preview_or_plan'; end if;
    if (changes->>'conflicts')::int>0 and p_mode<>'replace_visible' then
        raise exception 'explicit_conflict_replacement_required';
    end if;
    if not (changes->'allowed_choices' ? p_mode) then raise exception 'choice_not_in_preview'; end if;
    for item in select value from jsonb_array_elements(changes->'changes') loop
        sym:=item->>'symbol';
        qty:=(item->>'quantity')::numeric;
        avg_cost:=(item->>'average_price')::numeric;
        if item->>'action'='add' then
            select name into strict stock_name from public.stocks
              where symbol=sym and exchange='EGX' and is_active is true;
            insert into public.positions(user_id,symbol,name,source,status,quantity,entry_price,entry_at)
              values(own,sym,stock_name,'chatbot_image','open',qty,avg_cost,now());
            changed:=changed+1;
        elsif item->>'action'='conflict' then
            update public.positions set quantity=qty,entry_price=avg_cost,updated_at=now()
              where user_id=own and lower(status::text)='open' and upper(btrim(symbol))=sym;
            get diagnostics affected = row_count;
            if affected<>1 then raise exception 'stale_or_duplicate_position'; end if;
            changed:=changed+1;
        end if;
    end loop;
    result_payload:=jsonb_build_object('ok',true,'confirmation_id',p_confirmation_id,
        'evidence_id',p_evidence_id,'changed',changed,'unchanged',(changes->>'unchanged')::int,
        'cash_changed',false,'unseen_positions_changed',false,'transaction_recorded',false,'duplicate',false);
    update portfolio_screenshot_internal.confirmations set applied_at=now(),applied_mode=p_mode,
        result=result_payload,desired_rows=null,before_hash=null,preview=null
      where owner_id=own and confirmation_id=p_confirmation_id;
    -- Scrub other unused previews of this already-applied evidence (result hashes retained for replay).
    update portfolio_screenshot_internal.confirmations set desired_rows=null,before_hash=null,preview=null
      where owner_id=own and evidence_id=p_evidence_id and applied_at is null;
    return result_payload;
end
$$;

revoke execute on all functions in schema portfolio_screenshot_internal from public,anon,authenticated;
grant execute on function portfolio_screenshot_internal.prepare(uuid,jsonb) to authenticated;
grant execute on function portfolio_screenshot_internal.apply(uuid,uuid,text) to authenticated;

create function public.preview_portfolio_screenshot(p_evidence_id uuid,p_rows jsonb)
returns jsonb language sql security invoker set search_path = '' as $$
    select portfolio_screenshot_internal.prepare(p_evidence_id,p_rows)
$$;
create function public.apply_portfolio_screenshot(p_confirmation_id uuid,p_evidence_id uuid,p_mode text)
returns jsonb language sql security invoker set search_path = '' as $$
    select portfolio_screenshot_internal.apply(p_confirmation_id,p_evidence_id,p_mode)
$$;
revoke all on function public.preview_portfolio_screenshot(uuid,jsonb) from public,anon;
revoke all on function public.apply_portfolio_screenshot(uuid,uuid,text) from public,anon;
grant execute on function public.preview_portfolio_screenshot(uuid,jsonb) to authenticated;
grant execute on function public.apply_portfolio_screenshot(uuid,uuid,text) to authenticated;

commit;

-- Activation is intentionally not included.
-- Expired unused confirmation rows must be periodically scrubbed/deleted by a
-- trusted maintenance worker after a separately reviewed retention policy.

