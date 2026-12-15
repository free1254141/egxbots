import { createHash, randomBytes } from "node:crypto";
import { type NextRequest, NextResponse } from "next/server";
import { getSupabaseServiceClient } from "@/lib/supabase/route-data";
import { createSupabaseServerClient } from "@/lib/supabase/server";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
const opaque = /^[A-Za-z0-9_-]{43}$/;
const fcmToken = /^[A-Za-z0-9:_-]{32,1024}$/;
const enrollmentMode = () => {
  const flag = process.env.ARTORO_NATIVE_PUSH_ENROLLMENT;
  if (flag === "enabled" && process.env.ARTORO_ANDROID_PUSH_PACKAGE === "com.egxbots.artoro") return "enabled";
  if (flag === "true" || flag === "owner") return "owner";
  return "disabled";
};
const sha = (s: string) => createHash("sha256").update(s).digest("hex");
const valid = (s: unknown, pattern: RegExp): s is string =>
  typeof s === "string" && pattern.test(s) && s === s.trim();
const reply = (body: object, status = 200) => NextResponse.json(body, {
  status, headers: { "Cache-Control": "private, no-store, max-age=0" },
});

async function readBody(req: NextRequest): Promise<Record<string, unknown> | null> {
  const reader = req.body?.getReader();
  if (!reader) return null;
  const chunks: Uint8Array[] = [];
  let size = 0;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > 2048) { await reader.cancel(); return null; }
      chunks.push(value);
    }
    const item: unknown = JSON.parse(Buffer.concat(chunks).toString("utf8"));
    return item && typeof item === "object" && !Array.isArray(item)
      ? item as Record<string, unknown> : null;
  } catch { return null; }
}

export async function POST(req: NextRequest) {
  if (req.headers.get("content-type")?.split(";")[0] !== "application/json") {
    return reply({ error: "bad_request" }, 400);
  }
  const body = await readBody(req);
  if (!body) return reply({ error: "bad_request" }, 400);

  try {
    const db = getSupabaseServiceClient();

    if (body.action === "pair" || body.action === "disable_all") {
      if (req.headers.get("origin") !== req.nextUrl.origin) {
        return reply({ error: "bad_origin" }, 403);
      }
      const auth = await createSupabaseServerClient(req);
      const { data, error } = await auth.auth.getUser();
      if (error || !data.user || data.user.is_anonymous) return reply({ error: "sign_in" }, 401);
      if (body.action === "disable_all") {
        const pending = await db.from("artoro_push_pairings").delete().eq("user_id", data.user.id);
        if (pending.error) return reply({ error: "not_ready" }, 503);
        const update = await db.from("artoro_push_devices").delete().eq("user_id", data.user.id);
        if (update.error) return reply({ error: "not_ready" }, 503);
        return reply({ ok: true });
      }
      const pilotOwner = process.env.ARTORO_PUSH_PILOT_USER_ID;
      const pilotEmail = process.env.ARTORO_PUSH_PILOT_EMAIL?.trim().toLowerCase();
      const signedInEmail = data.user.email?.trim().toLowerCase();
      const isPilotOwner = Boolean(
        (pilotOwner && data.user.id === pilotOwner) ||
        (pilotEmail && signedInEmail === pilotEmail),
      );
      if (enrollmentMode() === "owner" && !isPilotOwner) return reply({ error: "not_ready" }, 503);
      if (enrollmentMode() === "disabled") return reply({ error: "not_ready" }, 503);
      const code = randomBytes(32).toString("base64url");
      const update = await db.from("artoro_push_pairings").upsert({
        user_id: data.user.id, code_hash: sha(code),
        expires_at: new Date(Date.now() + 5 * 60_000).toISOString(),
      }, { onConflict: "user_id" });
      return update.error ? reply({ error: "not_ready" }, 503) : reply({ code });
    }

    if (!valid(body.secret, opaque)) return reply({ error: "bad_request" }, 400);
    const secret = sha(body.secret);
    if (body.action === "disable") {
      const { error } = await db.from("artoro_push_devices").delete().eq("secret_hash", secret);
      return error ? reply({ error: "not_ready" }, 503) : reply({ ok: true });
    }
    if (enrollmentMode() === "disabled") return reply({ error: "not_ready" }, 503);
    if (!valid(body.token, fcmToken)) return reply({ error: "bad_request" }, 400);
    if (body.action === "redeem") {
      if (!valid(body.code, opaque)) return reply({ error: "bad_request" }, 400);
      const { error, data } = await db.rpc("artoro_push_redeem", {
        p_code: sha(body.code), p_token: body.token, p_secret: secret,
      });
      if (error) return reply({ error: "not_ready" }, 503);
      return data === true ? reply({ ok: true }) : reply({ error: "invalid_or_expired" }, 401);
    }
    if (body.action === "refresh") {
      const { data, error } = await db.from("artoro_push_devices")
        .update({ token: body.token, seen_at: new Date().toISOString() })
        .eq("secret_hash", secret).select("id").maybeSingle();
      if (error) return reply({ error: "not_ready" }, 503);
      return data ? reply({ ok: true }) : reply({ error: "pair_again" }, 401);
    }
    return reply({ error: "bad_request" }, 400);
  } catch {
    return reply({ error: "not_ready" }, 503);
  }
}
