-- 20261204120001_start_pro_trial_identity_gate.sql
--
-- ⚠️ MUST BE PASTED INTO THE SUPABASE DASHBOARD SQL EDITOR (main project
--    gfcmaxbtscmizsakarvc). The Management API connects as supabase_read_only_user,
--    so agents cannot execute DDL on this project.
--
-- WHY: the version of 20261204120000_trial_without_telegram_gate.sql that was
-- applied to the database predates the identity-gate fix. The live
-- start_pro_trial is SECURITY DEFINER, granted to `authenticated`, and trusts
-- the caller-supplied p_user_id — any authenticated user could activate (or
-- clobber) ANOTHER user's subscription row. This patch adds the identity gate:
-- an authenticated JWT may only act on itself; service_role (the HF backend
-- acting for a specific user) and no-JWT postgres sessions are exempt.
--
-- Everything else from the earlier application is correct and stays as-is:
-- trial_abuse_guards table + backfill (132 rows), unique user_id index, RLS
-- policies, and the removal of the Telegram gate and the legacy 1-arg overload.

create or replace function public.start_pro_trial(
    p_user_id uuid,
    p_canonical_email text default null,
    p_ip_hash text default null,
    p_device_hash text default null,
    p_telegram_chat_id text default null
)
returns jsonb
language plpgsql
security definer
set search_path = public
as $$
declare
    v_existing_trial record;
    v_existing_sub record;
    v_expires_at timestamptz;
    v_email text := nullif(lower(trim(coalesce(p_canonical_email, ''))), '');
    v_ip text := nullif(trim(coalesce(p_ip_hash, '')), '');
    v_device text := nullif(trim(coalesce(p_device_hash, '')), '');
    v_tg text;
    v_ip_count integer := 0;
    v_claims text;
    v_jwt jsonb;
begin
    -- 0. Identity gate: an authenticated JWT may only start a trial for itself.
    --    service_role (HF backend) and no-JWT sessions (postgres/SQL editor) are exempt.
    v_claims := nullif(current_setting('request.jwt.claims', true), '');
    if v_claims is not null then
        v_jwt := v_claims::jsonb;
        if coalesce(v_jwt ->> 'role', '') <> 'service_role'
           and coalesce(v_jwt ->> 'sub', '') <> p_user_id::text then
            return jsonb_build_object('success', false, 'error', 'FORBIDDEN', 'message', 'لا يمكن تفعيل التجربة لحساب مستخدم آخر');
        end if;
    end if;

    -- 1. Check if user already used a trial
    select * into v_existing_trial from public.subscription_trials where user_id::text = p_user_id::text;
    if found then
        return jsonb_build_object('success', false, 'error', 'TRIAL_ALREADY_USED', 'message', 'لقد استخدمت الفترة التجريبية من قبل');
    end if;

    -- 2. Check if user currently has an active paid subscription
    select * into v_existing_sub from public.subscriptions
    where user_id::text = p_user_id::text
      and status = 'active'
      and plan_id in ('pro', 'lifetime', 'pro_lifetime')
      and (current_period_end is null or current_period_end > now());
    if found then
        return jsonb_build_object('success', false, 'error', 'ALREADY_PRO', 'message', 'لديك بالفعل اشتراك Pro نشط');
    end if;

    -- 3. Check if user previously had an approved paid subscription or is a founders offer member
    if exists (
        select 1 from public.local_payment_orders
        where user_id::text = p_user_id::text and status = 'approved'
    ) or exists (
        select 1 from public.founders_offer_members
        where user_id::text = p_user_id::text
    ) then
        return jsonb_build_object('success', false, 'error', 'PREVIOUS_SUBSCRIBER', 'message', 'التجربة المجانية متاحة فقط للمشتركين الجدد الذين لم يسبق لهم الاشتراك');
    end if;

    -- 4. Resolve Telegram strictly from profiles (never trust the caller argument).
    --    A missing value is allowed; a present value participates in anti-abuse.
    select nullif(trim(telegram_chat_id), '') into v_tg
    from public.profiles
    where id::text = p_user_id::text;

    -- 5. Anti-abuse: canonical email alias check
    if v_email is not null and exists (
        select 1 from public.trial_abuse_guards
        where canonical_email = v_email and user_id::text <> p_user_id::text
    ) then
        return jsonb_build_object('success', false, 'error', 'TRIAL_ABUSE_EMAIL', 'message', 'تم استخدام الفترة التجريبية مسبقاً لهذا البريد الإلكتروني');
    end if;

    -- 5. Anti-abuse: linked Telegram ID check
    if v_tg is not null and exists (
        select 1 from public.trial_abuse_guards
        where telegram_chat_id = v_tg and user_id::text <> p_user_id::text
    ) then
        return jsonb_build_object('success', false, 'error', 'TRIAL_ABUSE_TELEGRAM', 'message', 'حساب تليجرام المرتبط استخدم الفترة التجريبية مسبقاً');
    end if;

    -- 6. Anti-abuse: device fingerprint check (30 days)
    if v_device is not null and exists (
        select 1 from public.trial_abuse_guards
        where device_hash = v_device
          and created_at > now() - interval '30 days'
          and user_id::text <> p_user_id::text
    ) then
        return jsonb_build_object('success', false, 'error', 'TRIAL_ABUSE_DEVICE', 'message', 'تم تفعيل فترة تجريبية على هذا الجهاز مسبقاً خلال آخر 30 يوماً');
    end if;

    -- 7. Anti-abuse: IP rate window (allows up to 2 distinct accounts per 14 days for CGNAT/shared Wi-Fi)
    if v_ip is not null then
        select count(distinct user_id) into v_ip_count
        from public.trial_abuse_guards
        where ip_hash = v_ip
          and created_at > now() - interval '14 days'
          and user_id::text <> p_user_id::text;
        if v_ip_count >= 2 then
            return jsonb_build_object('success', false, 'error', 'TRIAL_ABUSE_IP', 'message', 'تم تجاوز الحد المسموح للفترات التجريبية من هذه الشبكة');
        end if;
    end if;

    v_expires_at := now() + interval '3 days';

    -- 8. Record trial & anti-abuse guard
    insert into public.subscription_trials (user_id, started_at, expires_at)
    values (p_user_id, now(), v_expires_at);

    insert into public.trial_abuse_guards (user_id, canonical_email, ip_hash, device_hash, telegram_chat_id, created_at)
    values (
        p_user_id,
        coalesce(v_email, 'uid:' || p_user_id::text),
        v_ip,
        v_device,
        v_tg,
        now()
    )
    on conflict (user_id) do nothing;

    -- 9. Upsert subscription with status 'trialing'
    insert into public.subscriptions (
        user_id,
        plan_id,
        status,
        provider,
        current_period_start,
        current_period_end,
        updated_at
    ) values (
        p_user_id,
        'pro',
        'trialing',
        'trial',
        now(),
        v_expires_at,
        now()
    )
    on conflict (user_id) do update set
        plan_id = 'pro',
        status = 'trialing',
        provider = 'trial',
        current_period_start = now(),
        current_period_end = v_expires_at,
        updated_at = now();

    return jsonb_build_object(
        'success', true,
        'message', 'تم تفعيل تجربة Pro المجانية لمدة 3 أيام بنجاح!',
        'expires_at', v_expires_at
    );
end;
$$;

revoke all on function public.start_pro_trial(uuid, text, text, text, text) from public, anon;
grant execute on function public.start_pro_trial(uuid, text, text, text, text) to service_role, authenticated;
