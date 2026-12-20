import { createHash, randomBytes } from "node:crypto";
import { type NextRequest, NextResponse } from "next/server";
import { firebasePushStatus } from "@/lib/firebase-push";
import { dispatchToDevices } from "@/lib/native-push-events";
import {
  deleteAllDevicesForUser,
  deleteNativeDeviceBySecret,
  devicesForUser,
  nativePushDisabledForUser,
  setNativePushDisabledForUser,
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

    if (body.action === "pair" || body.action === "enable" || body.action === "disconnect_all" || body.action === "disable_all" || body.action === "status" || body.action === "test") {
      if (req.headers.get("origin") !== req.nextUrl.origin) {
        return reply({ error: "bad_origin" }, 403);
      }
      const auth = await createSupabaseServerClient(req);
      const { data, error } = await auth.auth.getUser();
      if (error || !data.user || data.user.is_anonymous) return reply({ error: "sign_in" }, 401);
      const mode = enrollmentMode();
      const isPilot = isPilotAccount(data.user);
      const allowed = mode === "enabled" || (mode === "owner" && isPilot);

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
        const disabled = await nativePushDisabledForUser(db, data.user.id);
        const devices = disabled ? [] : await devicesForUser(db, data.user.id);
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

      if (body.action === "disconnect_all" || body.action === "disable_all") {
        // Both paths revoke existing grants and devices. Only an explicit opt-out
        // may change the preference. In particular sign-out must not clear an
        // existing opt-out or accidentally block pairing at the next sign-in.
        const pending = await db.from("artoro_push_pairings").delete().eq("user_id", data.user.id);
        if (pending.error) return reply({ error: "not_ready" }, 503);
        if (body.action === "disable_all") {
          await setNativePushDisabledForUser(db, data.user.id, true);
        }
        await deleteAllDevicesForUser(db, data.user.id);
        return reply({ ok: true });
      }

      if (body.action === "test") {
        if (!allowed) return reply({ error: "not_ready" }, 503);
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

      if (mode === "owner" && !isPilot) return reply({ error: "not_ready" }, 503);
      if (mode === "disabled") return reply({ error: "not_ready" }, 503);
      if (body.action === "pair" && await nativePushDisabledForUser(db, data.user.id)) {
        return reply({ error: "push_disabled" }, 409);
      }
      if (body.action === "enable") await setNativePushDisabledForUser(db, data.user.id, false);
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
      try {
        await deleteNativeDeviceBySecret(db, secret);
        return reply({ ok: true });
      } catch (error) {
        console.error("[android-push] disable failed", error instanceof Error ? error.message : "unknown");
        return reply({ error: "not_ready" }, 503);
      }
    }
    if (enrollmentMode() === "disabled") return reply({ error: "not_ready" }, 503);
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
          return reply({ error: "not_ready" }, 503);
        }
        const ownerId = Array.isArray(consumed) && consumed[0]?.user_id ? String(consumed[0].user_id) : "";
        if (!ownerId) return reply({ error: "invalid_or_expired" }, 401);
        if (await nativePushDisabledForUser(db, ownerId)) return reply({ error: "push_disabled" }, 409);
        await upsertNativeDevice(db, { userId: ownerId, token: body.token, secretHash: secret });
        return reply({ ok: true });
      } catch (error) {
        console.error("[android-push] redeem failed", error instanceof Error ? error.message : "unknown");
        return reply({ error: "not_ready" }, 503);
      }
    }
    if (body.action === "refresh") {
      try {
        const refreshed = await refreshNativeDevice(db, { secretHash: secret, token: body.token });
        return refreshed ? reply({ ok: true }) : reply({ error: "pair_again" }, 401);
      } catch (error) {
        console.error("[android-push] refresh failed", error instanceof Error ? error.message : "unknown");
        return reply({ error: "not_ready" }, 503);
      }
    }
    return reply({ error: "bad_request" }, 400);
  } catch {
    return reply({ error: "not_ready" }, 503);
  }
}
