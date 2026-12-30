-- Migration candidate; apply only on EGX primary after verifying deployed function signature.
-- Range-only owner-reviewed positions are independent of model-publication quotas.
CREATE OR REPLACE FUNCTION public.publish_public_range_watch(p_row jsonb)
RETURNS jsonb LANGUAGE plpgsql SECURITY INVOKER
SET search_path = public, pg_temp AS $function$
DECLARE
  v_row public.scan_results%rowtype;
  v_now timestamptz := now();
  v_cairo timestamp := now() AT TIME ZONE 'Africa/Cairo';
  v_entry numeric := (p_row->>'entry_price')::numeric;
  v_target numeric := (p_row->>'target_price')::numeric;
  v_stop numeric := (p_row->>'stop_loss')::numeric;
  v_source jsonb := p_row #> '{rich_details,recommendation_source}';
  v_snap jsonb := p_row #> '{rich_details,entry_snapshot}';
  v_receipt jsonb := v_snap->'quote_receipt';
  v_claim jsonb;
  v_approval jsonb;
  v_plan jsonb;
  v_as_of timestamptz;
  v_recorded timestamptz;
BEGIN
  IF v_cairo::time < time '10:15' OR v_cairo::time >= time '14:25' OR extract(isodow from v_cairo) IN (5,6)
     OR p_row->>'exchange' IS DISTINCT FROM 'EGX'
     OR p_row->>'symbol' IS NULL OR p_row->>'symbol' !~ '^[A-Z][A-Z0-9_]{0,14}$'
     OR p_row->>'model_name' IS DISTINCT FROM 'manual_reviewed'
     OR p_row->>'signal' IS DISTINCT FROM 'BUY' OR p_row->>'status' IS DISTINCT FROM 'open'
     OR p_row->'is_public' IS DISTINCT FROM 'true'::jsonb
     OR p_row->'precision' IS DISTINCT FROM 'null'::jsonb
     OR p_row->'risk_adjusted_return' IS DISTINCT FROM 'null'::jsonb
     OR v_source->>'kind' IS DISTINCT FROM 'manual'
     OR v_source->>'version' IS DISTINCT FROM 'manual_medium_v1'
     OR v_source->>'activation_mode' IS DISTINCT FROM 'approved_range_only_v1'
     OR v_source->'technical_conditions_confirmed' IS DISTINCT FROM 'false'::jsonb
     OR v_source->'range_confirmed' IS DISTINCT FROM 'true'::jsonb
     OR v_entry IS NULL OR v_stop IS NULL OR v_target IS NULL
     OR v_entry::text IN ('NaN','Infinity','-Infinity') OR v_target::text IN ('NaN','Infinity','-Infinity')
     OR v_stop::text IN ('NaN','Infinity','-Infinity')
     OR NOT (0<v_stop AND v_stop<v_entry AND v_entry<v_target)
     OR (v_target-v_entry)/(v_entry-v_stop)<1.5 THEN
    RETURN jsonb_build_object('status','rejected','reason','invalid_setup');
  END IF;
  PERFORM pg_advisory_xact_lock(hashtextextended('public_egx_recommendation_capacity', 0));
  v_now := clock_timestamp();
  v_cairo := v_now AT TIME ZONE 'Africa/Cairo';
  IF v_cairo::time < time '10:15' OR v_cairo::time >= time '14:25' OR extract(isodow from v_cairo) IN (5,6) THEN
    RETURN jsonb_build_object('status','rejected','reason','quote_window_closed');
  END IF;
  -- Same immutable attempt used by the server and terminal-watch worker.
  SELECT payload INTO v_claim FROM public.short_swing_checkpoints
    WHERE checkpoint_key='manual_medium_intraday_attempt_v1:'||(v_source->>'watch_plan_id');
  IF v_claim->>'status' IS DISTINCT FROM 'attempt_claimed'
     OR v_claim->'proposed' IS DISTINCT FROM p_row
     OR v_claim->'quote_receipt' IS DISTINCT FROM v_receipt
     OR v_claim->>'plan_id' IS DISTINCT FROM v_source->>'watch_plan_id'
     OR v_claim->>'batch_id' IS DISTINCT FROM p_row->>'batch_id' THEN
    RETURN jsonb_build_object('status','rejected','reason','range_claim_missing_or_mismatch');
  END IF;
  SELECT payload INTO v_approval FROM public.short_swing_checkpoints
    WHERE checkpoint_key='manual_medium_plan_day_v1:'||(v_source->>'original_watch_session');
  IF v_approval->>'schema_version' IS DISTINCT FROM 'manual_medium_plan_v1'
     OR v_approval->>'status' IS DISTINCT FROM 'approved_pending'
     OR v_approval->>'session' IS DISTINCT FROM v_source->>'original_watch_session'
     OR v_approval->>'approval_ref' IS DISTINCT FROM v_source->>'decision_id'
     OR (v_approval->>'display_from')::timestamptz IS DISTINCT FROM (v_source->>'approved_at')::timestamptz THEN
    RETURN jsonb_build_object('status','rejected','reason','range_approval_missing_or_mismatch');
  END IF;
  SELECT value INTO STRICT v_plan FROM jsonb_array_elements(v_approval->'plans')
    WHERE value->>'id'=v_source->>'watch_plan_id';
  IF v_plan->>'status' IS DISTINCT FROM 'pending'
     OR v_plan->>'source' IS DISTINCT FROM 'manual'
     OR v_plan->>'symbol' IS DISTINCT FROM p_row->>'symbol'
     OR v_plan->>'exchange' IS DISTINCT FROM 'EGX'
     OR v_plan->'entry_trigger' IS DISTINCT FROM v_snap->'entry_trigger'
     OR v_plan->'entry_ceiling' IS DISTINCT FROM v_snap->'entry_ceiling'
     OR (v_plan->>'target_price')::numeric IS DISTINCT FROM v_target
     OR (v_plan->>'stop_loss')::numeric IS DISTINCT FROM v_stop
     OR v_plan->'reference_close' IS DISTINCT FROM v_snap->'reference_close'
     OR v_plan->>'reference_session' IS DISTINCT FROM v_snap->>'reference_session'
     OR NOT (v_entry BETWEEN (v_plan->>'entry_trigger')::numeric AND (v_plan->>'entry_ceiling')::numeric)
     -- Existing unadjusted price-basis gap thresholds, independently of model filters.
     OR (v_plan->>'reference_close')::numeric IS NULL
     OR v_entry <= (v_plan->>'reference_close')::numeric * 0.75
     OR v_entry >= (v_plan->>'reference_close')::numeric * 1.35 THEN
    RETURN jsonb_build_object('status','rejected','reason','approved_range_mismatch');
  END IF;
  v_as_of := (v_receipt->>'as_of')::timestamptz;
  v_recorded := (v_receipt->>'recorded_at')::timestamptz;
  IF v_receipt->>'version' IS DISTINCT FROM 'manual_medium_delayed_observation_v1'
     OR v_receipt->>'source' IS DISTINCT FROM 'tradingview_quote_cache'
     OR v_receipt->>'update_mode' IS DISTINCT FROM 'delayed_streaming_900'
     OR v_receipt->>'execution' IS DISTINCT FROM 'observed_price_not_broker_fill'
     OR v_receipt->>'quote_delay_seconds' IS DISTINCT FROM '900'
     OR v_receipt->>'symbol' IS DISTINCT FROM p_row->>'symbol'
     OR v_receipt->>'exchange' IS DISTINCT FROM 'EGX'
     OR v_snap->>'price_date' IS DISTINCT FROM v_cairo::date::text
     OR (v_as_of AT TIME ZONE 'Africa/Cairo')::date IS DISTINCT FROM v_cairo::date
     OR (v_as_of AT TIME ZONE 'Africa/Cairo')::time < time '10:00'
     OR v_as_of IS NULL OR v_recorded IS NULL OR v_recorded>v_now
     OR v_as_of<(v_source->>'approved_at')::timestamptz
     OR v_recorded-v_as_of NOT BETWEEN interval '15 minutes' AND interval '25 minutes'
     OR v_now-v_as_of NOT BETWEEN interval '15 minutes' AND interval '25 minutes'
     OR (v_receipt->>'price')::numeric IS DISTINCT FROM v_entry
     OR (v_snap->>'entry_price')::numeric IS DISTINCT FROM v_entry
     OR (v_snap->>'target_price')::numeric IS DISTINCT FROM v_target
     OR (v_snap->>'stop_loss')::numeric IS DISTINCT FROM v_stop THEN
    RETURN jsonb_build_object('status','rejected','reason','quote_evidence_invalid');
  END IF;
  IF EXISTS (SELECT 1 FROM public.scan_results WHERE batch_id=(p_row->>'batch_id')::uuid
      OR (is_public AND exchange='EGX' AND upper(symbol)=upper(p_row->>'symbol')
      AND (status='open' OR updated_at>=v_now-interval '7 days'))) THEN
    RETURN jsonb_build_object('status','rejected','reason','duplicate_or_cooldown');
  END IF;
  INSERT INTO public.scan_results
    (batch_id,symbol,exchange,name,model_name,country,last_close,precision,signal,status,
    entry_price,target_price,stop_loss,risk_adjusted_return,is_public,top_reasons,features,
    rich_details,created_at,updated_at)
  VALUES ((p_row->>'batch_id')::uuid,p_row->>'symbol','EGX',p_row->>'name','manual_reviewed','Egypt',
    v_entry,NULL,'BUY','open',v_entry,v_target,v_stop,NULL,true,p_row->'top_reasons',
    p_row->'features',p_row->'rich_details',v_now,v_now) RETURNING * INTO v_row;
  RETURN jsonb_build_object('status','inserted','row',to_jsonb(v_row));
END;
$function$;
REVOKE ALL ON FUNCTION public.publish_public_range_watch(jsonb) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.publish_public_range_watch(jsonb) TO service_role;

-- Existing five-argument EGX RPC; identical except the three model count predicates.
-- Preserve the global one-per-day guard and symbol cooldown. Historical
-- recommendations created before the versioned policy must not permanently
-- consume the new policy's rolling and open publication capacity.
create or replace function public.publish_public_recommendation(
  p_row jsonb, p_daily_limit integer default 1,
  p_rolling_limit integer default 20, p_open_limit integer default 10,
  p_cooldown_days integer default 7
) returns jsonb
language plpgsql security invoker set search_path = public, pg_temp as $$
declare
  v_row public.scan_results%rowtype;
  v_now timestamptz := now();
  v_day timestamptz := date_trunc('day', now() at time zone 'Africa/Cairo') at time zone 'Africa/Cairo';
  v_entry numeric := (p_row->>'entry_price')::numeric;
  v_target numeric := (p_row->>'target_price')::numeric;
  v_stop numeric := (p_row->>'stop_loss')::numeric;
begin
  if p_daily_limit is null or p_rolling_limit is null or p_open_limit is null
     or p_cooldown_days is null or p_daily_limit < 1 or p_daily_limit > 5
     or p_rolling_limit < 1 or p_rolling_limit > 30
     or p_open_limit < 1 or p_open_limit > 20 or p_cooldown_days < 1 then
    raise exception 'Invalid recommendation capacity';
  end if;
  if nullif(trim(p_row->>'symbol'), '') is null or p_row->>'exchange' is distinct from 'EGX'
     or nullif(trim(p_row #>> '{rich_details,recommendation_policy,version}'), '') is null
     or v_entry is null or v_stop is null or v_target is null
     or v_entry::text in ('NaN','Infinity','-Infinity')
     or v_target::text in ('NaN','Infinity','-Infinity')
     or v_stop::text in ('NaN','Infinity','-Infinity')
     or not (0 < v_stop and v_stop < v_entry and v_entry < v_target) then
    return jsonb_build_object('status','rejected','reason','invalid_setup');
  end if;
  if (v_target-v_entry)/(v_entry-v_stop) < 1.5 then
    return jsonb_build_object('status','rejected','reason','invalid_setup');
  end if;
  perform pg_advisory_xact_lock(hashtextextended('public_egx_recommendation_capacity', 0));
  if exists (select 1 from public.scan_results where is_public and exchange='EGX'
       and upper(symbol)=upper(p_row->>'symbol') and
       (status='open' or updated_at >= v_now - make_interval(days=>p_cooldown_days))) then
    return jsonb_build_object('status','rejected','reason','duplicate_or_cooldown');
  end if;
  if (select count(*) from public.scan_results where is_public and exchange='EGX'
      and (rich_details #>> '{recommendation_source,activation_mode}') is distinct from 'approved_range_only_v1'
      and created_at >= v_day) >= p_daily_limit then
    return jsonb_build_object('status','rejected','reason','daily_capacity');
  end if;
  if (select count(*) from public.scan_results where is_public and exchange='EGX'
      and (rich_details #>> '{recommendation_source,activation_mode}') is distinct from 'approved_range_only_v1'
      and created_at >= v_now - interval '30 days'
      and rich_details #>> '{recommendation_policy,version}' is not null) >= p_rolling_limit then
    return jsonb_build_object('status','rejected','reason','rolling_capacity');
  end if;
  if (select count(*) from public.scan_results where is_public and exchange='EGX'
      and (rich_details #>> '{recommendation_source,activation_mode}') is distinct from 'approved_range_only_v1'
      and status='open'
      and rich_details #>> '{recommendation_policy,version}' is not null) >= p_open_limit then
    return jsonb_build_object('status','rejected','reason','open_capacity');
  end if;
  insert into public.scan_results
    (batch_id,symbol,exchange,name,model_name,country,last_close,precision,signal,
     status,entry_price,target_price,stop_loss,risk_adjusted_return,is_public,
     top_reasons,features,rich_details,created_at,updated_at)
  values ((p_row->>'batch_id')::uuid,upper(p_row->>'symbol'),'EGX',p_row->>'name',
    p_row->>'model_name','Egypt',v_entry,(p_row->>'precision')::numeric,'BUY',
    'open',v_entry,v_target,v_stop,(p_row->>'risk_adjusted_return')::numeric,true,
    p_row->'top_reasons',p_row->'features',p_row->'rich_details',v_now,v_now)
  returning * into v_row;
  return jsonb_build_object('status','inserted','row',to_jsonb(v_row));
end;
$$;

revoke all on function public.publish_public_recommendation(jsonb,integer,integer,integer,integer) from public, anon, authenticated;
grant execute on function public.publish_public_recommendation(jsonb,integer,integer,integer,integer) to service_role;

NOTIFY pgrst, 'reload schema';
