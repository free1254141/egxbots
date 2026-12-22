import { createHash, randomBytes } from "node:crypto";
import { type NextRequest, NextResponse } from "next/server";
import { firebasePushStatus } from "@/lib/firebase-push";
import { dispatchToDevices } from "@/lib/native-push-events";
import { recordJourneyEvent, type PushFailureCode } from "@/lib/native-push-diagnostics";
import {
  approvePendingRegistration,
  consumePendingRegistration,
  deleteNativeDeviceBySecret,
  getPendingRegistration,
  startPendingRegistration,
  devicesForUser,
  nativePushDisabledForUser,
  recordApproveOutcome,
  refreshNativeDevice,
  upsertNativeDevice,
} from "@/lib/native-push-store";
import { getSupabaseServiceClient } from "@/lib/supabase/route-data";
import { createSupabaseServerClient } from "@/lib/supabase/server";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
const opaque = /^[A-Za-z0-9_-]{43}$/;
const fcmToken = /^[A-Za-z0-9:_-]{32,1024}$/;
const TEST_COOLDOWN_MS = 20_000;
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
/** Legacy `error` strings stay for old APKs; `error_code` is the stable,
 * machine-readable failure code new clients branch and retry on. */
const fail = (error: string, errorCode: PushFailureCode, status: number) =>
  reply({ error, error_code: errorCode }, status);

function isPilotAccount(user: { id?: string; email?: string | null }) {
  const pilotOwner = process.env.ARTORO_PUSH_PILOT_USER_ID;
  const pilotEmail = process.env.ARTORO_PUSH_PILOT_EMAIL?.trim().toLowerCase();
  const signedInEmail = user.email?.trim().toLowerCase();
  return Boolean(
    (pilotOwner && user.id === pilotOwner) ||
    (pilotEmail && signedInEmail === pilotEmail),
  );
}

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
    const journey = async (event: string, code?: PushFailureCode) => {
      // Best-effort funnel diagnostics; never fail enrollment for a log row.
      // `device` is the optional allowlisted app/Android/model facts the
      // native bridge handed the web layer (absent on old APKs); it is
      // sanitized in recordJourneyEvent and never carries ids or tokens.
      try {
        await recordJourneyEvent(db, { visitorId: body.visitor_id, event, code, device: body.device });
      } catch { /* ignore */ }
    };

    if (body.action === "diagnostic") {
      // Web clients send a same-origin Origin header; the APK sends none.
      // A present-but-foreign Origin is always rejected. Payloads are
      // allowlisted in recordJourneyEvent (no tokens/grants/user ids).
      const origin = req.headers.get("origin");
      if (origin && origin !== req.nextUrl.origin) return reply({ error: "bad_origin" }, 403);
      const recorded = await recordJourneyEvent(db, {
        visitorId: body.visitor_id, event: body.event, code: body.code, device: body.device,
      }).catch(() => false);
      return recorded ? reply({ ok: true }) : reply({ error: "bad_request" }, 400);
    }

    if (body.action === "pair" || body.action === "device_approve" || body.action === "enable" || body.action === "disconnect_all" || body.action === "disable_all" || body.action === "status" || body.action === "test") {
      if (req.headers.get("origin") !== req.nextUrl.origin) {
        return reply({ error: "bad_origin" }, 403);
      }
      const auth = await createSupabaseServerClient(req);
      const { data, error } = await auth.auth.getUser();
      if (error || !data.user || data.user.is_anonymous) { await journey("grant_failed", "AUTH_REQUIRED"); return fail("sign_in", "AUTH_REQUIRED", 401); }
      const mode = enrollmentMode();
      const isPilot = isPilotAccount(data.user);
      const allowed = mode === "enabled" || (mode === "owner" && isPilot);

      // Browser-side completion of native device-code approval: the
      // approval GET could not read a session (expired access token;
      // the browser owns refresh), so the notifications page posts the
      // code here after refreshing, with a Bearer token or fresh cookie.
      if (body.action === "device_approve") {
        if (!valid(body.code, opaque)) return reply({ error: "bad_request" }, 400);
        const codeHash = sha(body.code);
        if (!allowed) {
          await recordApproveOutcome(db, { codeHash, outcome: "enrollment_disabled" }).catch(() => {});
          return fail("not_ready", "ENROLLMENT_DISABLED", 503);
        }
        if (await nativePushDisabledForUser(db, data.user.id)) {
          await recordApproveOutcome(db, { codeHash, outcome: "account_opt_out" }).catch(() => {});
          return fail("push_disabled", "ACCOUNT_OPT_OUT", 409);
        }
        const approved = await approvePendingRegistration(db, { codeHash, userId: data.user.id });
        return approved ? reply({ ok: true, status: "approved" })
          : fail("invalid_or_expired", "GRANT_EXPIRED", 409);
      }

      if (body.action === "status") {
        if (!allowed) {
          return reply({
            enabled: false,
            mode,
            firebase: firebasePushStatus(),
            linked: false,
            devices: [],
            device_count: 0,
          });
        }
        const devices = await devicesForUser(db, data.user.id);
        const list = devices.slice(0, 10).map((item) => ({ seen_at: item.seen_at || null }));
        return reply({
          enabled: true,
          mode,
          firebase: firebasePushStatus(),
          linked: list.length > 0,
          devices: list,
          device_count: devices.length,
        });
      }

      // Cached web clients still send disconnect_all at logout. The APK
      // handles local revocation with its own device secret.
      if (body.action === "disconnect_all") return reply({ ok: true });
      // Old clients must not silently turn a phone action into an account opt-out.
      if (body.action === "disable_all") return reply({ error: "update_required" }, 410);

      if (body.action === "test") {
        if (!allowed) return fail("not_ready", "ENROLLMENT_DISABLED", 503);
        if (!firebasePushStatus().configured) return reply({ error: "firebase_not_configured" }, 503);
        const userDevices = await devicesForUser(db, data.user.id);
        const devices = userDevices.slice(0, 20).map((item) => ({ id: item.id, user_id: data.user.id, token: item.token }));
        if (devices.length === 0) return reply({ error: "no_device" }, 409);
        const cooldownKey = `artoro_push_cooldown_${data.user.id}`;
        const now = Date.now();
        try {
          const { data: cooldown } = await db.from("market_cache")
            .select("computed_at").eq("cache_key", cooldownKey).eq("country", "ARTORO_PUSH").maybeSingle();
          const last = cooldown?.computed_at ? new Date(cooldown.computed_at).getTime() : 0;
          if (last && now - last < TEST_COOLDOWN_MS) {
            return reply({ error: "cooldown", retry_after: Math.ceil((TEST_COOLDOWN_MS - (now - last)) / 1000) }, 429);
          }
          await db.from("market_cache").upsert({
            cache_key: cooldownKey,
            country: "ARTORO_PUSH",
            payload: { at: new Date(now).toISOString() },
            computed_at: new Date(now).toISOString(),
          }, { onConflict: "cache_key,country" });
        } catch {
          // Cooldown is best-effort; a diagnostic send still has explicit user intent.
        }
        const eventKey = `test:${data.user.id}:${now}`;
        const event = await dispatchToDevices(db, {
          devices,
          message: {
            kind: "artoro_native_test",
            subkind: "test",
            title: "إشعار تجريبي",
            body: "إشعار تجريبي من ARTORO — الإشعارات شغالة.",
            href: "/profile/android-push",
            eventKey,
          },
          audience: "user",
          source: "profile_test",
          removeUnregistered: true,
        });
        return reply({
          ok: event.accepted > 0,
          accepted: event.accepted,
          failed: event.failed,
          status: event.status,
          results: event.results.map((item) => ({
            status: item.status,
            error_code: item.error_code || null,
            attempts: item.attempts,
          })),
        });
      }

      if (mode === "owner" && !isPilot) { await journey("grant_failed", "ENROLLMENT_DISABLED"); return fail("not_ready", "ENROLLMENT_DISABLED", 503); }
      if (mode === "disabled") { await journey("grant_failed", "ENROLLMENT_DISABLED"); return fail("not_ready", "ENROLLMENT_DISABLED", 503); }
      if (body.action === "pair" && await nativePushDisabledForUser(db, data.user.id)) {
        await journey("grant_failed", "ACCOUNT_OPT_OUT");
        return fail("push_disabled", "ACCOUNT_OPT_OUT", 409);
      }
      // A manual grant authorizes this enrollment only. Keep legacy opt-outs intact.
      const code = randomBytes(32).toString("base64url");
      const update = await db.from("artoro_push_pairings").upsert({
        user_id: data.user.id, code_hash: sha(code),
        expires_at: new Date(Date.now() + 5 * 60_000).toISOString(),
      }, { onConflict: "user_id" });
      if (update.error) { await journey("grant_failed", "DATABASE_WRITE_FAILED"); return fail("not_ready", "DATABASE_WRITE_FAILED", 503); }
      await journey("grant_issued");
      return reply({ code });
    }

    if (body.action === "device_start" || body.action === "device_poll") {
      if (enrollmentMode() === "disabled") return fail("not_ready", "ENROLLMENT_DISABLED", 503);
      if (!valid(body.code, opaque) || !valid(body.secret, opaque)) return reply({ error: "bad_request" }, 400);
      try {
        if (body.action === "device_start") {
          await startPendingRegistration(db, { codeHash: sha(body.code), secretHash: sha(body.secret), expiresAt: new Date(Date.now() + 10 * 60_000).toISOString() });
          return reply({ ok: true, status: "pending" });
        }
        // Token is optional while polling: approval state must be visible
        // (and extendable) before the FCM token arrives, otherwise a slow
        // token hides an approved registration until it expires.
        if (body.token !== undefined && !valid(body.token, fcmToken)) return reply({ error: "bad_request" }, 400);
        const pending = await getPendingRegistration(db, sha(body.code));
        if (!pending || (pending.secret_hash && pending.secret_hash !== sha(body.secret))) return fail("invalid_or_expired", "GRANT_EXPIRED", 401);
        if (!pending.secret_hash) return reply({ ok: true, status: "pending" });
        if (pending.status !== "approved" || !pending.user_id) return reply({ ok: true, status: "pending" });
        if (!valid(body.token, fcmToken)) return reply({ ok: true, status: "approved" });
        if (await nativePushDisabledForUser(db, pending.user_id)) return fail("push_disabled", "ACCOUNT_OPT_OUT", 409);
        await upsertNativeDevice(db, { userId: pending.user_id, token: body.token, secretHash: sha(body.secret) });
        await consumePendingRegistration(db, sha(body.code));
        return reply({ ok: true, status: "linked" });
      } catch (error) {
        console.error("[android-push] device registration failed", error instanceof Error ? error.message : "unknown");
        return fail("not_ready", "DATABASE_WRITE_FAILED", 503);
      }
    }

    if (!valid(body.secret, opaque)) return reply({ error: "bad_request" }, 400);
    const secret = sha(body.secret);
    if (body.action === "disable") {
      try {
        await deleteNativeDeviceBySecret(db, secret);
        return reply({ ok: true });
      } catch (error) {
        console.error("[android-push] disable failed", error instanceof Error ? error.message : "unknown");
        return fail("not_ready", "DATABASE_WRITE_FAILED", 503);
      }
    }
    if (enrollmentMode() === "disabled") return fail("not_ready", "ENROLLMENT_DISABLED", 503);
    if (!valid(body.token, fcmToken)) return reply({ error: "bad_request" }, 400);
    if (body.action === "redeem") {
      if (!valid(body.code, opaque)) return reply({ error: "bad_request" }, 400);
      try {
        const { data: consumed, error: consumeError } = await db.from("artoro_push_pairings")
          .delete()
          .eq("code_hash", sha(body.code))
          .gt("expires_at", new Date().toISOString())
          .select("user_id");
        if (consumeError) {
          console.error("[android-push] pairing consume failed", consumeError.message || consumeError.code || "unknown");
          return fail("not_ready", "DATABASE_WRITE_FAILED", 503);
        }
        const ownerId = Array.isArray(consumed) && consumed[0]?.user_id ? String(consumed[0].user_id) : "";
        if (!ownerId) return fail("invalid_or_expired", "GRANT_EXPIRED", 401);
        // Consent is checked when issuing the single-use grant above.
        await upsertNativeDevice(db, { userId: ownerId, token: body.token, secretHash: secret });
        return reply({ ok: true });
      } catch (error) {
        console.error("[android-push] redeem failed", error instanceof Error ? error.message : "unknown");
        return fail("not_ready", "DATABASE_WRITE_FAILED", 503);
      }
    }
    if (body.action === "refresh") {
      try {
        const refreshed = await refreshNativeDevice(db, { secretHash: secret, token: body.token });
        return refreshed ? reply({ ok: true }) : fail("pair_again", "TOKEN_UNREGISTERED", 401);
      } catch (error) {
        console.error("[android-push] refresh failed", error instanceof Error ? error.message : "unknown");
        return fail("not_ready", "DATABASE_WRITE_FAILED", 503);
      }
    }
    return reply({ error: "bad_request" }, 400);
  } catch {
    return fail("not_ready", "DATABASE_WRITE_FAILED", 503);
  }
}
