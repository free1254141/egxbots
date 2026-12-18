-- Execute only in a disposable PostgreSQL database with the EGX schema
-- and the revision migration applied. The fixture never commits data.
begin;
do $permissions$
begin
    if has_function_privilege('anon', 'public.apply_egx_disclosure_revision(uuid,uuid,jsonb,jsonb,jsonb)', 'execute')
       or has_function_privilege('authenticated', 'public.rollback_egx_disclosure_revision(uuid,bigint)', 'execute')
       or has_table_privilege('authenticated', 'public.egx_disclosure_revisions', 'select')
       or has_table_privilege('anon', 'public.egx_disclosure_source_documents', 'select')
       or not has_function_privilege('service_role', 'public.apply_egx_disclosure_revision(uuid,uuid,jsonb,jsonb,jsonb)', 'execute')
       or has_table_privilege('service_role', 'public.egx_disclosure_revisions', 'delete') then
        raise exception 'Incorrect revision permissions';
    end if;
end;
$permissions$;

set local role service_role;

do $test$
declare
    v_id constant uuid := '00000000-0000-4000-8000-000000000111';
    v_sibling constant uuid := '00000000-0000-4000-8000-000000000222';
    v_new constant uuid := '00000000-0000-4000-8000-000000000333';
    v_apply_op constant uuid := '00000000-0000-4000-8000-000000000444';
    v_rollback_op constant uuid := '00000000-0000-4000-8000-000000000555';
    v_source constant text := 'https://apigateway.adx.ae/adx/cdn/1.0/content/download/6334704';
    v_grounded jsonb;
    v_document jsonb;
    v_patch jsonb;
    v_before jsonb;
    v_after jsonb;
    v_revision bigint;
    v_new_revision bigint;
    v_undo bigint;
begin
    insert into public.egx_disclosures
        (id, symbol, company_name, disclosure_type, disclosure_date, title, raw_content, ai_summary, source_url)
    values
        (v_id, 'SWDY', 'Elsewedy', 'news_report', '2026-12-17', 'Old headline', 'old text', 'Old summary', 'https://example.invalid/press'),
        (v_sibling, 'SWDY', 'Elsewedy', 'material_event', '2026-12-17', 'Different event', null, 'Separate event', 'https://example.invalid/other');
    select to_jsonb(d) into v_before from public.egx_disclosures d where id = v_id;

    v_grounded := jsonb_build_object('grounded_disclosure', jsonb_build_object(
        'status', 'verified', 'transaction_status', 'executed',
        'source_hash', repeat('a', 64), 'source_url', v_source,
        'facts', jsonb_build_object('quantity', jsonb_build_object(
           'value', 53483893, 'page', 1, 'quote', 'sale of 53,483,893 shares'
        ))
    ));
    v_document := jsonb_build_object(
        'source_kind','official','source_hash',repeat('a',64),'source_url',v_source,
        'published_date','2026-12-16','pages',jsonb_build_array(jsonb_build_object(
            'page',1,'text','Private page text: sale of' || chr(160) || '53,483,893' || chr(10) || 'shares','method','text'
        ))
    );
    v_patch := jsonb_build_object('action_type', 'sell', 'shares_count', 53483893,
        'disclosure_date', '2026-12-16', 'metadata', v_grounded);
    begin
        perform public.apply_egx_disclosure_revision(gen_random_uuid(), v_id, v_before, v_patch);
        raise exception 'Unstored official pages were not required';
    exception when invalid_parameter_value then null;
    end;
    begin
        perform public.apply_egx_disclosure_revision(gen_random_uuid(), v_id, v_before,
            jsonb_set(v_patch, '{metadata,grounded_disclosure,facts,quantity,quote}', '"invented quantity"'), v_document);
        raise exception 'Unquoted evidence was accepted';
    exception when invalid_parameter_value then null;
    end;
    begin
        perform public.apply_egx_disclosure_revision(gen_random_uuid(), v_id, v_before,
            jsonb_set(v_patch, '{metadata,grounded_disclosure,facts,quantity,page}', '2'), v_document);
        raise exception 'Citation to the wrong page was accepted';
    exception when invalid_parameter_value then null;
    end;
    begin
        perform public.apply_egx_disclosure_revision(gen_random_uuid(), v_id, v_before,
            jsonb_set(v_patch, '{metadata,grounded_disclosure,links}',
                '[{"evidence":{"page":1,"quote":"invented linked event"}}]'), v_document);
        raise exception 'Ungrounded link was accepted';
    exception when invalid_parameter_value then null;
    end;
    v_revision := public.apply_egx_disclosure_revision(v_apply_op, v_id, v_before, v_patch, v_document);
    if public.apply_egx_disclosure_revision(v_apply_op, v_id, v_before, v_patch, v_document) <> v_revision then
        raise exception 'A duplicate operation did not return the existing revision';
    end if;
    select to_jsonb(d) into v_after from public.egx_disclosures d where id = v_id;
    if v_after ->> 'shares_count' <> '53483893' or v_after ->> 'action_type' <> 'sell'
       or v_after ->> 'raw_content' <> 'old text' or v_after::text like '%Private page text%' then
        raise exception 'Incorrect publication';
    end if;
    begin
        perform public.apply_egx_disclosure_revision(gen_random_uuid(), v_id, v_before, v_patch);
        raise exception 'Stale write was not rejected';
    exception when serialization_failure then null;
    end;
    begin
        perform public.apply_egx_disclosure_revision(v_apply_op, v_id, v_after, v_patch);
        raise exception 'Operation ID reuse with different request was not rejected';
    exception when invalid_parameter_value then null;
    end;
    begin
        perform public.apply_egx_disclosure_revision(gen_random_uuid(), v_id, v_after, '{"shares_count":5}'::jsonb);
        raise exception 'Ungrounded patch was not rejected';
    exception when invalid_parameter_value then null;
    end;

    -- Out-of-band changes must not be clobbered by rollback.
    update public.egx_disclosures set raw_content='changed independently' where id = v_id;
    begin
        perform public.rollback_egx_disclosure_revision(gen_random_uuid(), v_revision);
        raise exception 'Conflicting rollback was not rejected';
    exception when serialization_failure then null;
    end;
    update public.egx_disclosures set raw_content='old text' where id = v_id;
    v_undo := public.rollback_egx_disclosure_revision(v_rollback_op, v_revision);
    if public.rollback_egx_disclosure_revision(v_rollback_op, v_revision) <> v_undo then
        raise exception 'A repeated rollback did not return the existing revision';
    end if;
    if (select to_jsonb(d) from public.egx_disclosures d where id = v_id) is distinct from v_before then
        raise exception 'Rollback did not restore the prior row exactly';
    end if;

    v_new_revision := public.apply_egx_disclosure_revision(gen_random_uuid(), v_new, null,
        v_patch || jsonb_build_object(
            'symbol','SWDY','company_name','Elsewedy','disclosure_type','major_shareholders',
            'disclosure_date','2026-12-16','title','Official filing','ai_summary','Executed sale',
            'source_url',v_source
        )
    );
    if not exists (select 1 from public.egx_disclosures where id = v_new) then
        raise exception 'New record was not persisted';
    end if;
    perform public.rollback_egx_disclosure_revision(gen_random_uuid(), v_new_revision);
    if exists (select 1 from public.egx_disclosures where id = v_new)
       or not exists (select 1 from public.egx_disclosures where id = v_sibling)
       or not exists (select 1 from public.egx_disclosure_revisions where disclosure_id = v_new)
       or not exists (select 1 from public.egx_disclosure_source_documents
         where source_url = v_source and pages #>> '{0,text}' like 'Private page text:%') then
        raise exception 'Insert rollback touched a sibling or lost its revision history';
    end if;
end;
$test$;
rollback;
