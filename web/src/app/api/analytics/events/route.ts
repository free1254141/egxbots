import { NextRequest, NextResponse } from "next/server";
import { createSupabaseServerClient } from "@/lib/supabase/server";
import { getSupabaseServiceClient } from "@/lib/supabase/route-data";

import { PARTNER_FUNNEL_EVENTS } from "@/lib/partner-funnel";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const preferredRegion = "fra1"; // Prevent multi-region cold starts

const ALLOWED_EVENTS = new Set([
  "page_view",
  "feature_use",
  "signup_attribution",
  "market_first_choice",
  ...PARTNER_FUNNEL_EVENTS,
]);

// Once-per-account attribution facts; deduped server-side (HF parity:
// api/routers/offload.py) so repeat logins cannot inflate signup counts.
const ONCE_PER_USER_EVENTS = new Set(["signup_attribution", "market_first_choice"]);

function cleanMetadata(value: unknown): Record<string, string | number | boolean> {
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  const result: Record<string, string | number | boolean> = {};
  for (const [key, item] of Object.entries(value as Record<string, unknown>).slice(0, 12)) {
    if (!/^[a-zA-Z0-9_:-]{1,50}$/.test(key)) continue;
    if (typeof item === "string") result[key] = item.slice(0, 240);
    else if (typeof item === "number" && Number.isFinite(item)) result[key] = item;
    else if (typeof item === "boolean") result[key] = item;
  }
  return result;
}

export async function POST(request: NextRequest) {
  try {
    const authClient = await createSupabaseServerClient(request as any);
    const { data: { user }, error: authError } = await authClient.auth.getUser();
    if (authError || !user) return NextResponse.json({ ok: false }, { status: 401 });
    const body = await request.json().catch(() => ({}));
    const eventName = String(body?.event_name || "");
    if (!ALLOWED_EVENTS.has(eventName)) return NextResponse.json({ ok: false }, { status: 400 });
    const path = String(body?.path || "").slice(0, 180);
    if (!path.startsWith("/")) return NextResponse.json({ ok: false }, { status: 400 });
    const rawMetadata = body?.metadata;
    let sessionId = String(body?.session_id || "").slice(0, 100) || null;
    let metadata = cleanMetadata(rawMetadata);
    if (rawMetadata?.feature === "checkout") {
      const { action, market, plan, duration_months: months, reason } = rawMetadata;
      if (
        eventName !== "feature_use" || path !== "/pricing" ||
        !["checkout_review", "easykash_continue", "checkout_blocked"].includes(action) ||
        !["egx", "tasi", "uae", "qatar"].includes(market) ||
        !["pro", "pro_6m", "pro_1y", "chat_only", "vip_only", "lifetime"].includes(plan) ||
        !Number.isInteger(months) || months < 1 || months > 12 ||
        (action === "checkout_blocked" &&
          !["missing_mobile", "invalid_mobile", "session", "rejected", "provider", "network", "redirect"].includes(reason))
      ) {
        return NextResponse.json({ ok: false }, { status: 400 });
      }
      sessionId = null;
      metadata = { feature: "checkout", action, market, plan, duration_months: months };
      if (action === "checkout_blocked") metadata.reason = reason;
    }
    if (rawMetadata?.action === "first_reply_visible") {
      if (process.env.TRIAL_VISIBLE_REPLY_TELEMETRY_ENABLED !== "1") {
        return NextResponse.json({ ok: false, disabled: true }, { status: 202 });
      }
      if (eventName !== "feature_use" || path !== "/chat" || rawMetadata.feature !== "trial_journey" || rawMetadata.version !== 1) {
        return NextResponse.json({ ok: false }, { status: 400 });
      }
      sessionId = null;
      metadata = { feature: "trial_journey", action: "first_reply_visible", version: 1 };
    }
    const service = getSupabaseServiceClient();
    if (ONCE_PER_USER_EVENTS.has(eventName)) {
      const { data: existing } = await service
        .from("user_activity_events")
        .select("id")
        .eq("user_id", user.id)
        .eq("event_name", eventName)
        .limit(1);
      if (existing && existing.length > 0) {
        return NextResponse.json({ ok: true, duplicate: true });
      }
    }
    // Confirm the write; an untracked task may stop after the response.
    const { error } = await service.from("user_activity_events").insert({
      user_id: user.id,
      session_id: sessionId,
      event_name: eventName,
      path,
      metadata,
    });
    if (error) {
      console.warn("[activity] event insert skipped:", error.code || error.message);
      return NextResponse.json({ ok: false, unavailable: true }, { status: 202 });
    }
    return NextResponse.json({ ok: true });
  } catch (error) {
    console.warn("[activity] event route failed:", error);
    return NextResponse.json({ ok: false }, { status: 202 });
  }
}
