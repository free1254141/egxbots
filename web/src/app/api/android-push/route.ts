import { randomUUID } from "node:crypto";
import { type NextRequest, NextResponse } from "next/server";
import webPush from "web-push";
import { androidPushEndpoint, androidPushSubscription } from "@/lib/android-push";
import { getSupabaseServiceClient } from "@/lib/supabase/route-data";
import { createSupabaseServerClient } from "@/lib/supabase/server";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const TABLE = "android_push_pilot_devices";
const NO_STORE = { "Cache-Control": "private, no-store, max-age=0" };
const TEST_INTERVAL_MS = 60_000;

function reply(data: Record<string, unknown>, status = 200) {
  return NextResponse.json(data, { status, headers: NO_STORE });
}

async function pilot(req: NextRequest) {
  const { ARTORO_PUSH_PILOT_USER_ID: owner, ARTORO_PUSH_VAPID_SUBJECT: subject,
    ARTORO_PUSH_PUBLIC_KEY: publicKey, ARTORO_PUSH_PRIVATE_KEY: privateKey } = process.env;
  if (!owner || !subject || !publicKey || !privateKey) return null;
  const auth = await createSupabaseServerClient(req);
  const { data, error } = await auth.auth.getUser();
  if (error || data?.user?.id !== owner) return null;
  return { owner, vapidDetails: { subject, publicKey, privateKey } };
}

export async function GET(req: NextRequest) {
  try {
    const config = await pilot(req);
    if (!config) return reply({ error: "unavailable" }, 404);
    const { data, error } = await getSupabaseServiceClient().from(TABLE)
      .select("user_id").eq("user_id", config.owner).maybeSingle();
    if (error) return reply({ error: "not_ready" }, 503);
    return reply({ publicKey: config.vapidDetails.publicKey, enrolled: Boolean(data) });
  } catch {
    return reply({ error: "not_ready" }, 503);
  }
}

async function readBody(req: NextRequest): Promise<Record<string, unknown> | null> {
  const reader = req.body?.getReader();
  if (!reader) return null;
  const chunks: Uint8Array[] = [];
  let size = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > 4096) {
        await reader.cancel();
        return null;
      }
      chunks.push(value);
    }
    const body: unknown = JSON.parse(Buffer.concat(chunks, size).toString("utf8"));
    return body && typeof body === "object" && !Array.isArray(body) ? body as Record<string, unknown> : null;
  } catch {
    return null;
  }
}

export async function POST(req: NextRequest) {
  if (req.headers.get("origin") !== req.nextUrl.origin ||
      req.headers.get("content-type")?.split(";")[0] !== "application/json") {
    return reply({ error: "bad_origin" }, 403);
  }
  try {
    const config = await pilot(req);
    if (!config) return reply({ error: "unavailable" }, 404);
    const body = await readBody(req);
    if (!body) return reply({ error: "bad_request" }, 400);
    const { owner } = config;
    const db = getSupabaseServiceClient();
    if (body.action === "enroll") {
      const sub = androidPushSubscription(body.subscription);
      if (!sub) return reply({ error: "unsupported_subscription" }, 400);
      // Do not reset last_test_at when replacing a device.
      const { error } = await db.from(TABLE).upsert({
        user_id: owner,
        endpoint: sub.endpoint,
        p256dh: sub.keys.p256dh,
        auth_key: sub.keys.auth,
        registration_id: randomUUID(),
      }, { onConflict: "user_id" });
      return error ? reply({ error: "not_ready" }, 503) : reply({ enrolled: true });
    }
    if (body.action === "disable") {
      const endpoint = androidPushEndpoint(body.endpoint);
      if (!endpoint) return reply({ error: "bad_request" }, 400);
      const { error } = await db.from(TABLE).delete().eq("user_id", owner).eq("endpoint", endpoint);
      return error ? reply({ error: "not_ready" }, 503) : reply({ disabled: true });
    }
    if (body.action !== "test") return reply({ error: "bad_request" }, 400);
    const time = Date.now();
    const { data: device, error } = await db.from(TABLE)
      .update({ last_test_at: new Date(time).toISOString() })
      .eq("user_id", owner)
      .lte("last_test_at", new Date(time - TEST_INTERVAL_MS).toISOString())
      .select("endpoint,p256dh,auth_key,registration_id").maybeSingle();
    if (error) return reply({ error: "not_ready" }, 503);
    if (!device) return reply({ error: "no_device_or_cooldown" }, 409);
    const sub = androidPushSubscription({ endpoint: device.endpoint, keys: { p256dh: device.p256dh, auth: device.auth_key } });
    if (!sub) return reply({ error: "reenroll" }, 409);
    try {
      // A generic reversible test only; never accept custom content or destinations.
      await webPush.sendNotification(sub, JSON.stringify({ kind: "artoro_android_test" }), {
        vapidDetails: config.vapidDetails, TTL: 300, urgency: "high", timeout: 5000,
      });
      return reply({ accepted: true });
    } catch (cause) {
      const status = typeof cause === "object" && cause !== null && "statusCode" in cause ? cause.statusCode : null;
      if (status === 404 || status === 410) {
        const { error: deleteError } = await db.from(TABLE).delete()
          .eq("user_id", owner).eq("registration_id", device.registration_id);
        return deleteError ? reply({ error: "not_ready" }, 503) : reply({ error: "reenroll" }, 410);
      }
      // Do not return or log keys, provider response bodies, or endpoints.
      console.warn("[android-push] provider rejected test", typeof status === "number" ? status : "network");
      return reply({ error: "provider_rejected" }, 502);
    }
  } catch {
    return reply({ error: "not_ready" }, 503);
  }
}
