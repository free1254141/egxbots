import { NextResponse } from "next/server";
import { createSupabaseServerClient } from "@/lib/supabase/server";
import { getSupabaseServiceClient } from "@/lib/supabase/route-data";
import { trialActivationPath } from "@/lib/trial-funnel";
import { isTrialRpcResult } from "@/lib/trial-rpc-contract";
import { invalidateViewerPlanCache } from "@/lib/supabase/viewer-context";
import {
  extractClientIp,
  hashTrialSignal,
  normalizeCanonicalEmail,
} from "@/lib/trial-anti-abuse";
import {
  createProTelegramInvite,
  sendProWelcomeDirectMessage,
} from "@/lib/telegramProInvite";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

// Trial eligibility is account-specific and must reflect the verified viewer.
// A shared device must never render another account's cached eligibility.
const TRIAL_CACHE_HEADERS = {
  "Cache-Control": "private, no-store, max-age=0",
  "Vary": "Cookie, Authorization",
};

type AbuseCheckInput = {
  userId: string;
  email: string | null | undefined;
  telegramChatId: string | null;
  ipHash: string | null;
  deviceHash: string | null;
};

type AbuseCheckResult =
  | { blocked: false; canonicalEmail: string }
  | { blocked: true; error: string; message: string };

async function checkTrialAbuse(client: any, input: AbuseCheckInput): Promise<AbuseCheckResult> {
  // Policy (2026-12-11): only a repeated IP blocks a trial. Email aliases,
  // shared Telegram accounts and family devices are recorded in
  // trial_abuse_guards for auditing but must never reject a legitimate user.
  const canonicalEmail = normalizeCanonicalEmail(input.email);
  if (!input.ipHash) return { blocked: false, canonicalEmail };

  const cutoff = new Date(Date.now() - 14 * 24 * 60 * 60 * 1000).toISOString();
  const { data, error } = await client
      .from("trial_abuse_guards")
      .select("user_id")
      .eq("ip_hash", input.ipHash)
      .neq("user_id", input.userId)
      .gt("created_at", cutoff)
      .limit(1);
  if (error) throw new Error("Trial eligibility temporarily unavailable");
  if (data && data.length > 0) {
    return {
      blocked: true,
      error: "TRIAL_ABUSE_IP",
      message: "تم استخدام الفترة التجريبية مسبقاً من نفس الشبكة",
    };
  }
  return { blocked: false, canonicalEmail };
}

async function logTrialEvent(
  request: Request,
  client: any,
  userId: string,
  eventName: string,
  metadata: Record<string, unknown>
): Promise<void> {
  try {
    await client.from("user_activity_events").insert({
      user_id: userId,
      event_name: eventName,
      path: trialActivationPath(request.headers.get("referer"), request.url),
      metadata,
    });
  } catch (err) {
    console.warn(`[api/subscription/trial] ${eventName} log skipped:`, err);
  }
}

export async function GET(request: Request) {
  try {
    const supabase = await createSupabaseServerClient();
    const {
      data: { user },
      error: authError,
    } = await supabase.auth.getUser();

    if (authError || !user) {
      return NextResponse.json({ error: "Unauthorized" }, { status: 401, headers: TRIAL_CACHE_HEADERS });
    }

    let serviceClient: any = null;
    try {
      serviceClient = getSupabaseServiceClient();
    } catch {
      serviceClient = supabase;
    }
    const client = serviceClient || supabase;

    // Check existing trial
    const { data: trialRow, error: trialError } = await client
      .from("subscription_trials")
      .select("started_at, expires_at")
      .eq("user_id", user.id)
      .maybeSingle();

    if (trialError) throw new Error("Trial eligibility temporarily unavailable");
    if (trialRow) {
      const isStillActive = trialRow.expires_at && new Date(trialRow.expires_at).getTime() > Date.now();
      return NextResponse.json(
        {
          ok: true,
          eligible: false,
          has_used_trial: true,
          is_active: isStillActive,
          expires_at: trialRow.expires_at,
          reason: isStillActive ? "فترتك التجريبية نشطة حالياً" : "لقد استخدمت الفترة التجريبية من قبل",
        },
        { headers: TRIAL_CACHE_HEADERS }
      );
    }

    // Check active paid Pro subscription
    const { data: subRows, error: subscriptionError } = await client
      .from("subscriptions")
      .select("id, plan_id, status, current_period_end")
      .eq("user_id", user.id)
      .eq("status", "active")
      .in("plan_id", ["pro", "lifetime", "pro_lifetime"])
      .limit(1);

    if (subscriptionError) throw new Error("Trial eligibility temporarily unavailable");
    const hasActivePro = (subRows || []).some((r: any) => {
      if (!r.current_period_end) return true;
      return new Date(r.current_period_end).getTime() > Date.now();
    });

    if (hasActivePro) {
      return NextResponse.json(
        {
          ok: true,
          eligible: false,
          has_used_trial: false,
          reason: "لديك بالفعل اشتراك Pro نشط",
        },
        { headers: TRIAL_CACHE_HEADERS }
      );
    }

    // Check previous subscriber / founder / profile Telegram status
    const [
      { data: approvedOrders, error: ordersError },
      { data: founderMember, error: foundersError },
      { data: profileRow, error: profileError },
    ] = await Promise.all([
      client
        .from("local_payment_orders")
        .select("id")
        .eq("user_id", user.id)
        .eq("status", "approved")
        .limit(1),
      client
        .from("founders_offer_members")
        .select("user_id")
        .eq("user_id", user.id)
        .limit(1),
      client
        .from("profiles")
        .select("telegram_chat_id")
        .eq("id", user.id)
        .maybeSingle(),
    ]);

    if (ordersError || foundersError || profileError) {
      throw new Error("Trial eligibility temporarily unavailable");
    }

    if ((approvedOrders && approvedOrders.length > 0) || (founderMember && founderMember.length > 0)) {
      return NextResponse.json(
        {
          ok: true,
          eligible: false,
          has_used_trial: false,
          reason: "التجربة المجانية متاحة فقط للمشتركين الجدد الذين لم يسبق لهم الاشتراك",
        },
        { headers: TRIAL_CACHE_HEADERS }
      );
    }

    const ipHash = hashTrialSignal(extractClientIp(request));
    const rawDeviceFp = request.headers.get("x-device-fp")?.trim() || null;
    const deviceHash = hashTrialSignal(rawDeviceFp);
    const telegramChatId = profileRow?.telegram_chat_id ? String(profileRow.telegram_chat_id).trim() : null;

    const abuse = await checkTrialAbuse(client, {
      userId: user.id,
      email: user.email,
      telegramChatId,
      ipHash,
      deviceHash,
    });

    if (abuse.blocked) {
      await logTrialEvent(request, client, user.id, "trial_activation_failed", {
        reason: abuse.error,
        message: abuse.message,
        stage: "eligibility",
        telegram_linked: Boolean(telegramChatId),
        ip_hash: ipHash,
        device_hash: deviceHash,
      });
      return NextResponse.json(
        {
          ok: true,
          eligible: false,
          has_used_trial: true,
          reason: abuse.message,
        },
        { headers: TRIAL_CACHE_HEADERS }
      );
    }

    return NextResponse.json(
      {
        ok: true,
        eligible: true,
        has_used_trial: false,
        telegram_linked: Boolean(telegramChatId),
        requires_telegram_link: false,
      },
      { headers: TRIAL_CACHE_HEADERS }
    );
  } catch (err: any) {
    console.error("[api/subscription/trial] GET error:", err);
    return NextResponse.json(
      { ok: false, error: "Trial eligibility temporarily unavailable" },
      { status: 503, headers: TRIAL_CACHE_HEADERS }
    );
  }
}

export async function POST(request: Request) {
  try {
    const supabase = await createSupabaseServerClient();
    const {
      data: { user },
      error: authError,
    } = await supabase.auth.getUser();

    if (authError || !user) {
      return NextResponse.json({ error: "Unauthorized" }, { status: 401, headers: TRIAL_CACHE_HEADERS });
    }

    let serviceClient: any = null;
    try {
      serviceClient = getSupabaseServiceClient();
    } catch {
      return NextResponse.json(
        { ok: false, error: "Trial activation temporarily unavailable" },
        { status: 503, headers: TRIAL_CACHE_HEADERS }
      );
    }
    const client = serviceClient;

    let body: any = {};
    if (request.headers.get("content-type")?.startsWith("application/json")) {
      try {
        body = await request.json();
      } catch {
        return NextResponse.json(
          { ok: false, error: "Invalid JSON" },
          { status: 400, headers: TRIAL_CACHE_HEADERS },
        );
      }
    }
    const variant = body?.variant === "B" ? "B" : "A";
    const rawDeviceFp =
      (typeof body?.device_fp === "string" && body.device_fp.trim()) ||
      request.headers.get("x-device-fp")?.trim() ||
      null;

    const ipHash = hashTrialSignal(extractClientIp(request));
    const deviceHash = hashTrialSignal(rawDeviceFp);

    // Reject previous paid subscribers / founders and read optional Telegram link.
    const [
      { data: approvedOrders, error: ordersError },
      { data: founderMember, error: foundersError },
      { data: profileRow, error: profileError },
    ] = await Promise.all([
      client
        .from("local_payment_orders")
        .select("id")
        .eq("user_id", user.id)
        .eq("status", "approved")
        .limit(1),
      client
        .from("founders_offer_members")
        .select("user_id")
        .eq("user_id", user.id)
        .limit(1),
      client
        .from("profiles")
        .select("telegram_chat_id")
        .eq("id", user.id)
        .maybeSingle(),
    ]);

    const telegramChatId = profileRow?.telegram_chat_id ? String(profileRow.telegram_chat_id).trim() : null;

    if (ordersError || foundersError || profileError) {
      throw new Error("Trial eligibility temporarily unavailable");
    }

    if ((approvedOrders && approvedOrders.length > 0) || (founderMember && founderMember.length > 0)) {
      await logTrialEvent(request, client, user.id, "trial_activation_failed", {
        reason: "PREVIOUS_SUBSCRIBER",
        telegram_linked: Boolean(telegramChatId),
        ip_hash: ipHash,
        device_hash: deviceHash,
      });
      return NextResponse.json(
        { ok: false, error: "PREVIOUS_SUBSCRIBER", message: "التجربة المجانية متاحة فقط للمشتركين الجدد الذين لم يسبق لهم الاشتراك" },
        { status: 400, headers: TRIAL_CACHE_HEADERS }
      );
    }

    const abuse = await checkTrialAbuse(client, {
      userId: user.id,
      email: user.email,
      telegramChatId,
      ipHash,
      deviceHash,
    });

    if (abuse.blocked) {
      await logTrialEvent(request, client, user.id, "trial_activation_failed", {
        reason: abuse.error,
        message: abuse.message,
        telegram_linked: Boolean(telegramChatId),
        ip_hash: ipHash,
        device_hash: deviceHash,
      });
      return NextResponse.json(
        { ok: false, error: abuse.error, message: abuse.message },
        { status: 403, headers: TRIAL_CACHE_HEADERS }
      );
    }

    // Telegram linking is optional: only a repeated IP blocks activation.
    // Requiring Telegram before the trial was measured as the single biggest
    // drop-off in the activation funnel.

    // Activation must stay inside the guarded database transaction. Do not fall
    // back to the legacy overload or independent table writes.
    const { data: rpcData, error } = await client.rpc("start_pro_trial", {
      p_user_id: user.id,
      p_canonical_email: abuse.canonicalEmail || null,
      p_ip_hash: ipHash,
      p_device_hash: deviceHash,
      p_telegram_chat_id: telegramChatId,
    });

    if (error) {
      console.error("[api/subscription/trial] RPC error:", error);
      await logTrialEvent(request, client, user.id, "trial_activation_failed", {
        reason: "RPC_UNAVAILABLE",
        error: String(error.message || error).slice(0, 300),
        telegram_linked: Boolean(telegramChatId),
        ip_hash: ipHash,
        device_hash: deviceHash,
      });
      return NextResponse.json(
        { ok: false, error: "Trial activation temporarily unavailable" },
        { status: 503, headers: TRIAL_CACHE_HEADERS }
      );
    }

    if (!isTrialRpcResult(rpcData)) {
      await logTrialEvent(request, client, user.id, "trial_activation_failed", {
        reason: "RPC_INVALID_RESULT",
        telegram_linked: Boolean(telegramChatId),
        ip_hash: ipHash,
        device_hash: deviceHash,
      });
      return NextResponse.json(
        { ok: false, error: "Trial activation temporarily unavailable" },
        { status: 503, headers: TRIAL_CACHE_HEADERS },
      );
    }

    if (!rpcData.success) {
      await logTrialEvent(request, client, user.id, "trial_activation_failed", {
        reason: rpcData?.error || "RPC_REJECTED",
        message: rpcData?.message,
        telegram_linked: Boolean(telegramChatId),
        ip_hash: ipHash,
        device_hash: deviceHash,
      });
      return NextResponse.json(
        { ok: false, error: rpcData?.error, message: rpcData?.message },
        { status: 400, headers: TRIAL_CACHE_HEADERS }
      );
    }

    try {
      invalidateViewerPlanCache(user.id);
    } catch {
      // ignore
    }

    // Revoke telegram_link +10 bonus credits so the paywall enforces immediately when the 3-day trial expires
    try {
      await client
        .from("chat_bonus_credits")
        .delete()
        .eq("user_id", user.id)
        .eq("source", "telegram_link");
    } catch {
      // ignore
    }

    // Activation telemetry powers the trial funnel and the IP-only guard.
    await logTrialEvent(request, client, user.id, "trial_started", {
      variant,
      source: "trial_activation",
      canonical_email: abuse.canonicalEmail,
      ip_hash: ipHash,
      device_hash: deviceHash,
      telegram_chat_id: telegramChatId,
    });

    // Provision or reuse Telegram VIP invite link and dispatch instant welcome message
    let inviteLink: string | null = null;
    let telegramSent = false;
    try {
      const trialExpiresAt = rpcData.expires_at;
      const { data: existingInvite } = await client
        .from("pro_telegram_invites")
        .select("invite_link, invite_expires_at")
        .eq("user_id", user.id)
        .maybeSingle();

      const existingEnd = existingInvite?.invite_expires_at ? new Date(existingInvite.invite_expires_at).getTime() : 0;
      if (existingInvite?.invite_link && existingEnd > Date.now()) {
        inviteLink = existingInvite.invite_link;
      } else {
        inviteLink = await createProTelegramInvite(user.id, trialExpiresAt);
        if (inviteLink) {
          await client.from("pro_telegram_invites").upsert(
            {
              user_id: user.id,
              invite_link: inviteLink,
              invite_expires_at: trialExpiresAt,
              updated_at: new Date().toISOString(),
            },
            { onConflict: "user_id" }
          );
        }
      }

      if (telegramChatId && inviteLink) {
        const displayName = (profileRow as any)?.display_name || user.email?.split("@")[0] || "";
        telegramSent = await sendProWelcomeDirectMessage({
          chatId: telegramChatId,
          inviteLink,
          planTitle: "تجربة Pro المجانية (3 أيام)",
          displayName,
        }).catch((tgErr) => {
          console.warn("[api/subscription/trial] Telegram welcome dispatch skipped:", tgErr);
          return false;
        });
      }
    } catch (inviteError) {
      console.warn("[api/subscription/trial] Invite generation skipped:", inviteError);
    }

    return NextResponse.json({
      ok: true,
      success: true,
      message: rpcData.message || "تم تفعيل تجربة Pro بنجاح!",
      expires_at: rpcData.expires_at,
      invite_link: inviteLink,
      telegram_sent: telegramSent,
    }, { headers: TRIAL_CACHE_HEADERS });
  } catch (err: any) {
    console.error("[api/subscription/trial] POST error:", err);
    return NextResponse.json(
      { ok: false, error: "Trial eligibility temporarily unavailable" },
      { status: 503, headers: TRIAL_CACHE_HEADERS }
    );
  }
}
