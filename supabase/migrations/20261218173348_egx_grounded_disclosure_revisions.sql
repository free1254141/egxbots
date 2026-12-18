-- Optional archive workflow. Installing this migration does not change any
-- disclosure. Only service_role RPC calls can record an approved correction.
begin;

create table if not exists public.egx_disclosure_source_documents (
    source_hash text not null check (source_hash ~ '^[0-9a-f]{64}$'),
    source_url text not null check (length(source_url) <= 1000 and source_url ~ '^https://[^[:space:]]+$'),
    published_date date not null,
    pages jsonb not null check (jsonb_typeof(pages) = 'array'),
    recorded_at timestamptz not null default now(),
    primary key (source_hash, source_url)
);
alter table public.egx_disclosure_source_documents enable row level security;
revoke all on table public.egx_disclosure_source_documents from public, anon, authenticated, service_role;
grant select, insert on table public.egx_disclosure_source_documents to service_role;

create table if not exists public.egx_disclosure_revisions (
    revision_id bigint generated always as identity primary key,
    operation_id uuid not null unique,
    disclosure_id uuid not null,
    kind text not null check (kind in ('apply', 'rollback')),
    request_hash bytea not null,
    before_row jsonb,
    after_row jsonb,
    rollback_of bigint unique references public.egx_disclosure_revisions(revision_id),
    source_hash text,
    source_url text,
    foreign key (source_hash, source_url)
        references public.egx_disclosure_source_documents(source_hash, source_url),
    recorded_at timestamptz not null default now(),
    check ((kind = 'apply' and rollback_of is null and after_row is not null
            and source_hash is not null and source_url is not null)
        or (kind = 'rollback' and rollback_of is not null and before_row is not null))
);
create index if not exists idx_egx_disclosure_revisions_disclosure
    on public.egx_disclosure_revisions (disclosure_id, revision_id desc);

alter table public.egx_disclosure_revisions enable row level security;
revoke all on table public.egx_disclosure_revisions from public, anon, authenticated, service_role;
grant select, insert on table public.egx_disclosure_revisions to service_role;
revoke all on sequence public.egx_disclosure_revisions_revision_id_seq from public, anon, authenticated, service_role;
grant usage on sequence public.egx_disclosure_revisions_revision_id_seq to service_role;

create or replace function public.apply_egx_disclosure_revision(
    p_operation_id uuid, p_disclosure_id uuid, p_expected jsonb, p_changes jsonb,
    p_source jsonb default null
) returns bigint
language plpgsql
security invoker
set search_path = ''
as $$
declare
    v_replay public.egx_disclosure_revisions%rowtype;
    v_current public.egx_disclosures%rowtype;
    v_result public.egx_disclosures%rowtype;
    v_proposal public.egx_disclosures%rowtype;
    v_before jsonb;
    v_grounding jsonb;
    v_source_doc public.egx_disclosure_source_documents%rowtype;
    v_source_hash text;
    v_source_url text;
    v_source_pages jsonb;
    -- Python str.split() whitespace set: locale-independent, including NBSP.
    v_whitespace constant text := chr(9) || chr(10) || chr(11) || chr(12) || chr(13)
        || chr(28) || chr(29) || chr(30) || chr(31) || chr(32) || chr(133) || chr(160)
        || chr(5760) || chr(8192) || chr(8193) || chr(8194) || chr(8195) || chr(8196)
        || chr(8197) || chr(8198) || chr(8199) || chr(8200) || chr(8201) || chr(8202)
        || chr(8232) || chr(8233) || chr(8239) || chr(8287) || chr(12288);
    v_publication_date date;
    v_expect jsonb := nullif(p_expected, 'null'::jsonb);
    v_request bytea;
    v_revision bigint;
begin
    if p_operation_id is null or p_disclosure_id is null
       or jsonb_typeof(p_changes) is distinct from 'object'
       or p_changes = '{}'::jsonb
       or exists (
            select 1 from jsonb_object_keys(p_changes) as k(key)
            where not (k.key = any (array[
                'symbol','company_name','disclosure_type','disclosure_date','title',
                'ai_summary','sentiment','action_type','shares_count',
                'stake_before','stake_after','party_name','party_role','source_url','metadata'
            ]))
       ) then
        raise exception 'Invalid disclosure correction payload' using errcode = '22023';
    end if;
    if p_source is not null and (
        jsonb_typeof(p_source) is distinct from 'object' or octet_length(p_source::text) > 1900000
    ) then
        raise exception 'Invalid or oversized source payload' using errcode = '22023';
    end if;
    v_request := sha256(convert_to(jsonb_build_array(p_disclosure_id, v_expect, p_changes, p_source)::text, 'UTF8'));
    perform pg_advisory_xact_lock(72481, hashtext(p_operation_id::text));
    select * into v_replay
        from public.egx_disclosure_revisions where operation_id = p_operation_id;
    if found then
        if v_replay.kind <> 'apply' or v_replay.request_hash is distinct from v_request then
            raise exception 'Operation ID was already used for a different request' using errcode = '22023';
        end if;
        return v_replay.revision_id;
    end if;

    perform pg_advisory_xact_lock(72482, hashtext(p_disclosure_id::text));
    select * into v_current from public.egx_disclosures where id = p_disclosure_id for update;
    if found then
        v_before := to_jsonb(v_current);
    end if;
    if v_before is distinct from v_expect then
        raise exception 'Disclosure snapshot is stale; refresh and review again' using errcode = '40001';
    end if;

    -- Require explicit provenance in the approved change itself, rather than
    -- letting a prior verified revision silently authorize a new correction.
    v_grounding := p_changes #> '{metadata,grounded_disclosure}';
    if v_grounding ->> 'status' is distinct from 'verified'
       or coalesce(v_grounding ->> 'source_hash', '') !~ '^[0-9a-f]{64}$'
       or coalesce(v_grounding ->> 'source_url', '') !~ '^https://[^[:space:]]+$'
       or jsonb_typeof(v_grounding -> 'facts') is distinct from 'object'
       or (v_grounding -> 'facts') = '{}'::jsonb
       or v_grounding ? 'pages' then
        raise exception 'Verified source provenance is required' using errcode = '22023';
    end if;
    v_proposal := jsonb_populate_record(v_current, p_changes);
    if nullif(btrim(v_proposal.symbol), '') is null
       or nullif(btrim(v_proposal.company_name), '') is null
       or nullif(btrim(v_proposal.disclosure_type), '') is null
       or nullif(btrim(v_proposal.title), '') is null
       or nullif(btrim(v_proposal.ai_summary), '') is null
       or v_proposal.disclosure_date is null
       or (v_proposal.shares_count is not null and v_proposal.shares_count <= 0)
       or (v_proposal.stake_before is not null and v_proposal.stake_before not between 0 and 100)
       or (v_proposal.stake_after is not null and v_proposal.stake_after not between 0 and 100)
       or (v_before is null and coalesce(v_proposal.source_url, '') !~ '^https://[^[:space:]]+$')
       or (v_before is not null and v_proposal.source_url is distinct from v_current.source_url) then
        raise exception 'Invalid disclosure fields or changing a historical source URL' using errcode = '22023';
    end if;

    v_source_hash := v_grounding ->> 'source_hash';
    v_source_url := v_grounding ->> 'source_url';
    if p_source is not null then
        if p_source ->> 'source_kind' is distinct from 'official'
           or p_source ->> 'source_hash' is distinct from v_source_hash
           or p_source ->> 'source_url' is distinct from v_source_url
           or coalesce(p_source ->> 'published_date', '') !~ '^\d{4}-\d{2}-\d{2}$'
           or jsonb_typeof(p_source -> 'pages') is distinct from 'array' then
            raise exception 'Official source pages and matching provenance are required' using errcode = '22023';
        end if;
        if jsonb_array_length(p_source -> 'pages') not between 1 and 32
           or exists (
                select 1 from jsonb_array_elements(p_source -> 'pages') p(item)
                where jsonb_typeof(p.item -> 'page') is distinct from 'number'
                   or coalesce(p.item ->> 'page', '') !~ '^([1-9]|[12][0-9]|3[0-2])$'
                   or jsonb_typeof(p.item -> 'text') is distinct from 'string'
                   or not (length(btrim(p.item ->> 'text')) between 1 and 20000)
                   or (p.item ->> 'method' is not null and p.item ->> 'method' not in ('text', 'ocr'))
           )
           or (select count(distinct p.item ->> 'page')
               from jsonb_array_elements(p_source -> 'pages') p(item)) <> jsonb_array_length(p_source -> 'pages') then
            raise exception 'Invalid or duplicate source page data' using errcode = '22023';
        end if;
        v_publication_date := (p_source ->> 'published_date')::date;
        select jsonb_agg(
            jsonb_strip_nulls(jsonb_build_object('page', (p.item ->> 'page')::int,
                'text', p.item ->> 'text', 'method', p.item ->> 'method'))
            order by (p.item ->> 'page')::int
        ) into v_source_pages from jsonb_array_elements(p_source -> 'pages') p(item);
        insert into public.egx_disclosure_source_documents(source_hash, source_url, published_date, pages)
        values (v_source_hash, v_source_url, v_publication_date, v_source_pages)
        on conflict (source_hash, source_url) do nothing;
    end if;
    select * into v_source_doc from public.egx_disclosure_source_documents
      where source_hash = v_source_hash and source_url = v_source_url;
    if not found or v_source_doc.published_date is distinct from v_proposal.disclosure_date
       or (p_source is not null and v_source_doc.pages is distinct from v_source_pages) then
        raise exception 'Verified revision must refer to matching stored source pages and publication date'
            using errcode = '22023';
    end if;

    if v_grounding ? 'links'
       and jsonb_typeof(v_grounding -> 'links') is distinct from 'array' then
        raise exception 'Invalid evidence link list' using errcode = '22023';
    end if;
    if exists (
        with citations as (
            select value as citation from jsonb_each(v_grounding -> 'facts')
            union all
            select value -> 'evidence'
            from jsonb_array_elements(coalesce(v_grounding -> 'links', '[]'::jsonb))
        ), normalized as (
            select citation,
                btrim(regexp_replace(translate(citation ->> 'quote', v_whitespace,
                    repeat(' ', length(v_whitespace))), ' +', ' ', 'g')) as quote
            from citations
        )
        select 1 from normalized n
        where jsonb_typeof(n.citation) is distinct from 'object'
           or jsonb_typeof(n.citation -> 'page') is distinct from 'number'
           or jsonb_typeof(n.citation -> 'quote') is distinct from 'string'
           or coalesce(n.quote, '') = ''
           or not exists (
               select 1 from jsonb_array_elements(v_source_doc.pages) p(item)
               where p.item ->> 'page' = n.citation ->> 'page'
                 and strpos(btrim(regexp_replace(translate(p.item ->> 'text', v_whitespace,
                     repeat(' ', length(v_whitespace))), ' +', ' ', 'g')), n.quote) > 0
           )
    ) or exists (
        select 1 from jsonb_each(v_grounding -> 'facts') f
        where not (f.value ? 'value')
    ) then
        raise exception 'Each verified fact or link must quote its stored source page'
            using errcode = '22023';
    end if;

    if v_before is null then
        insert into public.egx_disclosures (
            id, symbol, company_name, disclosure_type, disclosure_date, title, raw_content,
            ai_summary, sentiment, action_type, shares_count, stake_before, stake_after,
            party_name, party_role, source_url, metadata
        ) values (
            p_disclosure_id, v_proposal.symbol, v_proposal.company_name,
            v_proposal.disclosure_type, v_proposal.disclosure_date, v_proposal.title,
            v_proposal.raw_content, v_proposal.ai_summary, coalesce(v_proposal.sentiment, 'neutral'),
            v_proposal.action_type, v_proposal.shares_count, v_proposal.stake_before,
            v_proposal.stake_after, v_proposal.party_name, v_proposal.party_role,
            v_proposal.source_url, v_proposal.metadata
        ) returning * into v_result;
    elsif v_before = to_jsonb(v_proposal) then
        -- Reanalysing the same document with identical fields need not alter
        -- the public record or bump its update timestamp.
        v_result := v_current;
    else
        update public.egx_disclosures set
            symbol = v_proposal.symbol, company_name = v_proposal.company_name,
            disclosure_type = v_proposal.disclosure_type, disclosure_date = v_proposal.disclosure_date,
            title = v_proposal.title, raw_content = v_proposal.raw_content,
            ai_summary = v_proposal.ai_summary, sentiment = v_proposal.sentiment,
            action_type = v_proposal.action_type, shares_count = v_proposal.shares_count,
            stake_before = v_proposal.stake_before, stake_after = v_proposal.stake_after,
            party_name = v_proposal.party_name, party_role = v_proposal.party_role,
            metadata = v_proposal.metadata, updated_at = clock_timestamp()
        where id = p_disclosure_id returning * into strict v_result;
    end if;

    insert into public.egx_disclosure_revisions (
        operation_id, disclosure_id, kind, request_hash, before_row, after_row, source_hash, source_url
    ) values (p_operation_id, p_disclosure_id, 'apply', v_request, v_before,
              to_jsonb(v_result), v_source_hash, v_source_url)
    returning revision_id into v_revision;
    return v_revision;
end;
$$;

create or replace function public.rollback_egx_disclosure_revision(
    p_operation_id uuid, p_revision_id bigint
) returns bigint
language plpgsql
security invoker
set search_path = ''
as $$
declare
    v_replay public.egx_disclosure_revisions%rowtype;
    v_revision_to_undo public.egx_disclosure_revisions%rowtype;
    v_current public.egx_disclosures%rowtype;
    v_restore public.egx_disclosures%rowtype;
    v_result public.egx_disclosures%rowtype;
    v_before jsonb;
    v_after jsonb;
    v_request bytea;
    v_revision bigint;
begin
    if p_operation_id is null or p_revision_id is null then
        raise exception 'Operation ID and revision ID are required' using errcode = '22023';
    end if;
    v_request := sha256(convert_to(p_revision_id::text, 'UTF8'));
    perform pg_advisory_xact_lock(72481, hashtext(p_operation_id::text));
    select * into v_replay from public.egx_disclosure_revisions where operation_id = p_operation_id;
    if found then
        if v_replay.kind <> 'rollback' or v_replay.request_hash is distinct from v_request then
            raise exception 'Operation ID was already used for a different request' using errcode = '22023';
        end if;
        return v_replay.revision_id;
    end if;
    select * into strict v_revision_to_undo
        from public.egx_disclosure_revisions where revision_id = p_revision_id and kind = 'apply';
    perform pg_advisory_xact_lock(72482, hashtext(v_revision_to_undo.disclosure_id::text));

    if exists (select 1 from public.egx_disclosure_revisions
               where rollback_of = p_revision_id)
       or exists (
           select 1 from public.egx_disclosure_revisions newer
           where newer.disclosure_id = v_revision_to_undo.disclosure_id
             and newer.kind = 'apply' and newer.revision_id > p_revision_id
             and not exists (select 1 from public.egx_disclosure_revisions r
                             where r.rollback_of = newer.revision_id)
       ) then
        raise exception 'Only the latest active revision can be rolled back' using errcode = '40001';
    end if;
    select * into v_current from public.egx_disclosures
        where id = v_revision_to_undo.disclosure_id for update;
    if not found then
        raise exception 'Disclosure is missing; refusing rollback' using errcode = '40001';
    end if;
    v_before := to_jsonb(v_current);
    if v_before is distinct from v_revision_to_undo.after_row then
        raise exception 'Disclosure changed outside this revision; refusing rollback' using errcode = '40001';
    end if;

    if v_revision_to_undo.before_row is null then
        delete from public.egx_disclosures where id = v_revision_to_undo.disclosure_id;
    elsif v_revision_to_undo.before_row = v_before then
        v_after := v_before;
    else
        v_restore := jsonb_populate_record(null::public.egx_disclosures, v_revision_to_undo.before_row);
        update public.egx_disclosures set
            symbol = v_restore.symbol, company_name = v_restore.company_name,
            disclosure_type = v_restore.disclosure_type, disclosure_date = v_restore.disclosure_date,
            title = v_restore.title, raw_content = v_restore.raw_content, ai_summary = v_restore.ai_summary,
            sentiment = v_restore.sentiment, action_type = v_restore.action_type,
            shares_count = v_restore.shares_count, stake_before = v_restore.stake_before,
            stake_after = v_restore.stake_after, party_name = v_restore.party_name,
            party_role = v_restore.party_role, source_url = v_restore.source_url,
            metadata = v_restore.metadata, created_at = v_restore.created_at, updated_at = v_restore.updated_at
        where id = v_revision_to_undo.disclosure_id returning * into strict v_result;
        v_after := to_jsonb(v_result);
        if v_after is distinct from v_revision_to_undo.before_row then
            raise exception 'A trigger prevented exact restoration; refusing rollback' using errcode = '40001';
        end if;
    end if;

    insert into public.egx_disclosure_revisions (
        operation_id, disclosure_id, kind, request_hash, before_row, after_row, rollback_of
    ) values (
        p_operation_id, v_revision_to_undo.disclosure_id, 'rollback', v_request,
        v_before, v_after, p_revision_id
    ) returning revision_id into v_revision;
    return v_revision;
end;
$$;

revoke all on function public.apply_egx_disclosure_revision(uuid, uuid, jsonb, jsonb, jsonb)
    from public, anon, authenticated, service_role;
revoke all on function public.rollback_egx_disclosure_revision(uuid, bigint)
    from public, anon, authenticated, service_role;
grant execute on function public.apply_egx_disclosure_revision(uuid, uuid, jsonb, jsonb, jsonb) to service_role;
grant execute on function public.rollback_egx_disclosure_revision(uuid, bigint) to service_role;

notify pgrst, 'reload schema';
commit;
