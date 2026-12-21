import { NextRequest, NextResponse } from "next/server";
import { requireAdmin } from "@/lib/admin-auth";
import { firebasePushStatus } from "@/lib/firebase-push";
import { dispatchToDevices, pushEventExists, type PushDevice, type PushEventLog } from "@/lib/native-push-events";
import { listNativeDevices } from "@/lib/native-push-store";
import { JOURNEY_COUNTRY, listRecentAttempts, summarizeJourney } from "@/lib/native-push-diagnostics";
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
  const all = await listNativeDevices(db);
  return all
    .filter((device) => !activeOnly || (device.seen_at && new Date(device.seen_at).toISOString() >= cutoff))
    .map((device) => ({ id: device.id, user_id: device.user_id, token: device.token }));
}

export async function GET(req: NextRequest) {
  try {
    const auth = await requireAdmin(req);
    if (auth instanceof Response) return auth;
    const db = getSupabaseServiceClient();
    const cutoff = new Date(Date.now() - ACTIVE_DAYS * 86_400_000).toISOString();
    const [allDevices, eventsRes, apkRes, opens, stages, journeyRes, attempts] = await Promise.all([
      listNativeDevices(db),
      db.from("market_cache").select("payload,computed_at").eq("country", "ARTORO_PUSH")
        .like("cache_key", "artoro_push_event_%").order("computed_at", { ascending: false }).limit(100),
      db.from("market_cache").select("payload,computed_at", { count: "exact" }).eq("country", "ARTORO_APK")
        .like("cache_key", "artoro_apk_download_%").order("computed_at", { ascending: false }).limit(2000),
      db.from("market_cache").select("cache_key", { count: "exact", head: true }).eq("country", "ARTORO_OPEN"),
      db.from("market_cache").select("payload,computed_at").eq("country", "ARTORO_PUSH_STAGE")
        .gte("computed_at", new Date(Date.now() - 7 * 86400000).toISOString())
        .order("computed_at", { ascending: false }).limit(2000),
      db.from("market_cache").select("payload").eq("country", JOURNEY_COUNTRY)
        .order("computed_at", { ascending: false }).limit(2000),
      // Attempt history; `available: false` until its migration is applied.
      listRecentAttempts(db, 100),
    ]);
    const devices = allDevices
      .sort((a, b) => String(b.seen_at).localeCompare(String(a.seen_at)))
      .slice(0, 200)
      .map((device) => ({
        id: device.id,
        user_id: device.user_id,
        seen_at: device.seen_at,
        active: Boolean(device.seen_at && new Date(device.seen_at).toISOString() >= cutoff),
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
        native_opens: opens.error ? null : opens.count,
        total: typeof apkRes.count === "number" ? apkRes.count : apkDownloads.length,
        unique_visitors: uniqueVisitors.size,
        today: apkDownloads.filter((item: any) => item.day === todayCairo).length,
        last7: apkRows.filter((row) => row.computed_at && new Date(row.computed_at).getTime() >= weekCutoff).length,
        by_source: bySource,
        recent: recentDownloads,
      },
      enrollment_diagnostics: {
        available: !stages.error,
        // Client-reported observations, not Firebase delivery or unique hardware counts.
        recent: (stages.data || []).map((row: any) => ({
          stage: row.payload?.stage, day: row.payload?.day, at: row.computed_at,
        })),
        limited: (stages.data || []).length === 2000,
      },
      journey: journeyRes.error ? null : summarizeJourney(journeyRes.data || []),
      attempts,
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
      const all = await listNativeDevices(db);
      const devices: PushDevice[] = all.filter((device) => device.user_id === userId)
        .slice(0, 20).map((device) => ({ id: device.id, user_id: device.user_id, token: device.token }));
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

    if (body.action === "test_report") {
      const userId = typeof body.user_id === "string" ? body.user_id.trim() : "";
      const day = typeof body.date === "string" ? body.date.trim() : "";
      if (!uuidRe.test(userId) || !/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(day)
          || Number.isNaN(Date.parse(`${day}T00:00:00Z`))) return reply({ error: "bad_request" }, 400);
      const { data: report, error: reportError } = await db.from("daily_social_reports")
        .select("session_date,kind,job_run_id,image_url,image_status")
        .eq("session_date", day).eq("kind", "market").eq("status", "ready")
        .eq("validation->>ok", "true").maybeSingle();
      if (reportError || !report) return reply({ error: "report_not_ready" }, 404);
      const { data: job } = await db.from("daily_job_runs")
        .select("status,job_type").eq("id", report.job_run_id).maybeSingle();
      if (job?.status !== "completed" || job?.job_type !== "daily_bot")
        return reply({ error: "report_not_ready" }, 404);
      const all = await listNativeDevices(db);
      const devices: PushDevice[] = all.filter((device) => device.user_id === userId)
        .slice(0, 20).map((device) => ({ id: device.id, user_id: device.user_id, token: device.token }));
      if (devices.length === 0) return reply({ error: "no_device" }, 404);
      const brandedImage = report.image_status === "ready" && typeof report.image_url === "string"
        && report.image_url.startsWith(`https://gfcmaxbtscmizsakarvc.supabase.co/storage/v1/object/public/social-reports/${day}/`)
        ? report.image_url : undefined;
      const event = await dispatchToDevices(db, {
        devices,
        message: {
          kind: "daily_report",
          subkind: "daily_report",
          title: `تقرير وضع السوق — ${day}`,
          body: `تقرير جلسة ${day} جاهز للقراءة. افتح ARTORO للاطلاع على التحليل الكامل.`,
          href: `/reports/${day}/market`,
          imageUrl: brandedImage,
          eventKey: `admin_report_preview:${userId}:${day}:${Date.now()}`,
        },
        audience: `user:${userId}`,
        source: "admin_report_preview",
        removeUnregistered: true,
      });
      return reply({ ok: event.accepted > 0, event: { status: event.status, accepted: event.accepted, failed: event.failed, devices: event.devices } });
    }

    if (body.action === "broadcast_update") {
      const version = typeof body.version === "string" && /^[A-Za-z0-9._-]{1,20}$/.test(body.version.trim())
        ? body.version.trim() : "1.0.3";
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
