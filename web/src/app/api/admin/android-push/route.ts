import { NextRequest, NextResponse } from "next/server";
import { requireAdmin } from "@/lib/admin-auth";
import { firebasePushStatus } from "@/lib/firebase-push";
import { dispatchToDevices, pushEventExists, type PushDevice, type PushEventLog } from "@/lib/native-push-events";
import { getSupabaseServiceClient } from "@/lib/supabase/route-data";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const ACTIVE_DAYS = 60;
const uuidRe = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function reply(body: object, status = 200) {
  return NextResponse.json(body, {
    status,
    headers: { "Cache-Control": "private, no-store, max-age=0" },
  });
}

async function fetchAllDevices(db: any, activeOnly: boolean): Promise<PushDevice[]> {
  const cutoff = new Date(Date.now() - ACTIVE_DAYS * 86_400_000).toISOString();
  const devices: PushDevice[] = [];
  let cursor: string | null = null;
  for (let page = 0; page < 25; page += 1) {
    let query = db.from("artoro_push_devices").select("id,user_id,token");
    if (activeOnly) query = query.gte("seen_at", cutoff);
    if (cursor) query = query.gt("id", cursor);
    const { data, error } = await query.order("id", { ascending: true }).limit(200);
    if (error) throw new Error("devices_query_failed");
    const rows = data || [];
    for (const row of rows) {
      devices.push({ id: String(row.id), user_id: row.user_id ? String(row.user_id) : undefined, token: String(row.token || "") });
    }
    if (rows.length < 200) break;
    cursor = String(rows[rows.length - 1].id);
  }
  return devices;
}

export async function GET(req: NextRequest) {
  try {
    const auth = await requireAdmin(req);
    if (auth instanceof Response) return auth;
    const db = getSupabaseServiceClient();
    const cutoff = new Date(Date.now() - ACTIVE_DAYS * 86_400_000).toISOString();
    const [devicesRes, eventsRes, apkRes] = await Promise.all([
      db.from("artoro_push_devices").select("id,user_id,seen_at").order("seen_at", { ascending: false }).limit(200),
      db.from("market_cache").select("payload,computed_at").eq("country", "ARTORO_PUSH")
        .like("cache_key", "artoro_push_event_%").order("computed_at", { ascending: false }).limit(100),
      db.from("market_cache").select("payload,computed_at", { count: "exact" }).eq("country", "ARTORO_APK")
        .like("cache_key", "artoro_apk_download_%").order("computed_at", { ascending: false }).limit(2000),
    ]);
    if (devicesRes.error) return reply({ error: "not_ready" }, 503);
    const devices = (devicesRes.data || []).map((row: any) => ({
      id: row.id,
      user_id: row.user_id,
      seen_at: row.seen_at,
      active: Boolean(row.seen_at && new Date(row.seen_at).toISOString() >= cutoff),
    }));
    const events: PushEventLog[] = (eventsRes.error ? [] : (eventsRes.data || []))
      .map((row: any) => row.payload)
      .filter((payload: any) => payload && typeof payload === "object") as PushEventLog[];
    const errorCounts: Record<string, number> = {};
    let accepted = 0;
    let failed = 0;
    for (const event of events) {
      accepted += Number(event.accepted || 0);
      failed += Number(event.failed || 0);
      for (const result of event.results || []) {
        if (result.error_code) errorCounts[result.error_code] = (errorCounts[result.error_code] || 0) + 1;
      }
    }
    const mode = process.env.ARTORO_NATIVE_PUSH_ENROLLMENT || "disabled";
    const pkg = process.env.ARTORO_ANDROID_PUSH_PACKAGE || "";
    const apkRows = (apkRes.error ? [] : (apkRes.data || [])) as Array<{ payload?: any; computed_at?: string }>;
    const apkDownloads = apkRows
      .map((row) => row.payload)
      .filter((item: any) => item && typeof item === "object");
    const todayCairo = new Intl.DateTimeFormat("en-CA", {
      timeZone: "Africa/Cairo", year: "numeric", month: "2-digit", day: "2-digit",
    }).format(new Date());
    const weekCutoff = Date.now() - 7 * 86_400_000;
    const uniqueVisitors = new Set(apkDownloads.map((item: any) => item.visitor).filter((value: any) => value && value !== "anonymous"));
    const bySource: Record<string, number> = {};
    for (const item of apkDownloads) {
      const source = String((item as any).source || "unknown");
      bySource[source] = (bySource[source] || 0) + 1;
    }
    const recentDownloads = apkRows.slice(0, 30).map((row) => ({
      at: row.computed_at || null,
      source: String((row.payload as any)?.source || "unknown"),
      day: String((row.payload as any)?.day || ""),
    }));
    return reply({
      ok: true,
      config: {
        enrollmentMode: mode,
        enrollmentEnabled: mode === "enabled" && pkg === "com.egxbots.artoro",
        packageName: pkg,
        firebase: firebasePushStatus(),
      },
      summary: {
        devices_total: devices.length,
        devices_active: devices.filter((item: any) => item.active).length,
        events: events.length,
        accepted,
        failed,
        errors: errorCounts,
      },
      apk_downloads: {
        total: typeof apkRes.count === "number" ? apkRes.count : apkDownloads.length,
        unique_visitors: uniqueVisitors.size,
        today: apkDownloads.filter((item: any) => item.day === todayCairo).length,
        last7: apkRows.filter((row) => row.computed_at && new Date(row.computed_at).getTime() >= weekCutoff).length,
        by_source: bySource,
        recent: recentDownloads,
      },
      devices,
      events: events.slice(0, 60),
    });
  } catch {
    return reply({ error: "internal_error" }, 500);
  }
}

export async function POST(req: NextRequest) {
  try {
    const auth = await requireAdmin(req);
    if (auth instanceof Response) return auth;
    if (req.headers.get("origin") !== req.nextUrl.origin) return reply({ error: "bad_origin" }, 403);
    const body = await req.json().catch(() => null) as Record<string, unknown> | null;
    if (!body || typeof body !== "object") return reply({ error: "bad_request" }, 400);
    const db = getSupabaseServiceClient();
    if (!firebasePushStatus().configured) return reply({ error: "firebase_not_configured" }, 503);

    if (body.action === "test_user") {
      const userId = typeof body.user_id === "string" ? body.user_id.trim() : "";
      if (!uuidRe.test(userId)) return reply({ error: "bad_user" }, 400);
      const { data, error } = await db.from("artoro_push_devices")
        .select("id,user_id,token").eq("user_id", userId).limit(20);
      if (error) return reply({ error: "not_ready" }, 503);
      const devices = (data || []) as PushDevice[];
      if (devices.length === 0) return reply({ error: "no_device" }, 404);
      const event = await dispatchToDevices(db, {
        devices,
        message: {
          kind: "artoro_native_test",
          subkind: "test",
          title: "إشعار تجريبي",
          body: "إشعار تجريبي من ARTORO — الإشعارات شغالة.",
          href: "/profile/android-push",
          eventKey: `admin_test:${userId}:${Date.now()}`,
        },
        audience: `user:${userId}`,
        source: "admin_test",
        removeUnregistered: true,
      });
      return reply({ ok: event.accepted > 0, event: { status: event.status, accepted: event.accepted, failed: event.failed, devices: event.devices } });
    }

    if (body.action === "broadcast_update") {
      const version = typeof body.version === "string" && /^[A-Za-z0-9._-]{1,20}$/.test(body.version.trim())
        ? body.version.trim() : "1.0.2";
      const day = new Date().toISOString().slice(0, 10);
      const baseKey = `update:${version}:${day}`;
      const force = Boolean(body.force);
      if (!force) {
        const existing = await pushEventExists(db, baseKey);
        if (existing) return reply({ error: "already_sent", event: { status: existing.status, accepted: existing.accepted, failed: existing.failed } }, 409);
      }
      const eventKey = force ? `${baseKey}:${Date.now()}` : baseKey;
      const devices = await fetchAllDevices(db, true);
      if (devices.length === 0) return reply({ error: "no_devices" }, 409);
      const event = await dispatchToDevices(db, {
        devices,
        message: {
          kind: "signal",
          subkind: "update",
          title: "تحديث جديد لتطبيق ARTORO",
          body: `نزّل أحدث نسخة من تطبيق ARTORO (${version}) عشان تحصل على تحسينات الإشعارات.`,
          href: "/profile/android-push",
          eventKey,
        },
        audience: "all",
        source: "admin_update",
        removeUnregistered: true,
      });
      return reply({ ok: event.accepted > 0, event: { status: event.status, accepted: event.accepted, failed: event.failed, devices: event.devices } });
    }

    return reply({ error: "bad_request" }, 400);
  } catch {
    return reply({ error: "internal_error" }, 500);
  }
}
