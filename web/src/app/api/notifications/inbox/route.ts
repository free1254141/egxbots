import { NextRequest, NextResponse } from "next/server";
import { createSupabaseServerClient } from "@/lib/supabase/server";
import { getSupabaseServiceClient } from "@/lib/supabase/route-data";
import { getPublicReports, reportNames, reportUrl } from "@/lib/social/public-reports";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const response = (body: object, status = 200) => NextResponse.json(body, {
  status, headers: { "Cache-Control": "private, no-store" },
});

async function identity(req: NextRequest) {
  const auth = await createSupabaseServerClient(req);
  const { data, error } = await auth.auth.getUser();
  return !error && data.user && !data.user.is_anonymous ? data.user.id : null;
}

export async function GET(req: NextRequest) {
  const userId = await identity(req);
  if (!userId) return response({ error: "sign_in" }, 401);
  try {
    const db = getSupabaseServiceClient();
    if (req.nextUrl.searchParams.get("count") === "1") {
      const { count, error } = await db.from("user_notifications")
        .select("id", { count: "exact", head: true }).eq("user_id", userId)
        .is("read_at", null).is("deleted_at", null);
      if (error) throw error;
      return response({ unread: count || 0 });
    }
    // Archive entries are read by default; an old report does not create a new alert.
    // A soft-deleted entry still occupies its unique key, so it cannot reappear.
    const reports = (await getPublicReports()).slice(0, 300);
    if (reports.length) {
      const { error } = await db.from("user_notifications").upsert(reports.map((report) => ({
        user_id: userId,
        event_key: `archive:${report.session_date}:${report.kind}`,
        kind: "report_archive",
        title: reportNames[report.kind] || "تقرير",
        body: `تقرير جلسة ${report.session_date}`,
        href: reportUrl(report),
        created_at: report.created_at,
        read_at: report.created_at,
      })), { onConflict: "user_id,event_key", ignoreDuplicates: true });
      if (error) throw error;
    }
    // Import earlier accepted pushes, including the admin report preview.
    const { data: events, error: eventError } = await db.from("market_cache")
      .select("payload").eq("country", "ARTORO_PUSH")
      .like("cache_key", "artoro_push_event_%")
      .order("computed_at", { ascending: false }).limit(200);
    if (!eventError && events?.length) {
      const accepted = events.map((row: { payload: any }) => row.payload).filter((event: any) =>
        event && typeof event.event_key === "string" &&
        typeof event.href === "string" && event.href.startsWith("/") && !event.href.startsWith("//") &&
        ((event.results || []).some((result: any) => result.user_id === userId && result.status === "accepted") ||
         (event.audience === `user:${userId}` && Number(event.accepted) > 0)));
      if (accepted.length) {
        const { error } = await db.from("user_notifications").upsert(accepted.map((event: any) => ({
          user_id: userId, event_key: event.event_key, kind: event.kind || "push",
          title: event.title || "إشعار", body: event.body || "", href: event.href,
          created_at: event.finished_at || event.started_at,
        })), { onConflict: "user_id,event_key", ignoreDuplicates: true });
        if (error) throw error;
      }
    }
    const { data, error } = await db.from("user_notifications")
      .select("id,kind,title,body,href,created_at,read_at")
      .eq("user_id", userId).is("deleted_at", null)
      .order("created_at", { ascending: false }).limit(350);
    if (error) throw error;
    return response({ items: data || [], unread: (data || []).filter((item: any) => !item.read_at).length });
  } catch (error) {
    console.error("[notifications] inbox failed", error);
    return response({ error: "not_ready" }, 503);
  }
}

export async function PATCH(req: NextRequest) {
  const userId = await identity(req);
  if (!userId) return response({ error: "sign_in" }, 401);
  if (req.headers.get("origin") !== req.nextUrl.origin) return response({ error: "bad_origin" }, 403);
  const body = await req.json().catch(() => null);
  if (!body || typeof body.id !== "string" || !/^[0-9a-f-]{36}$/i.test(body.id) ||
      !["read", "delete"].includes(body.action)) return response({ error: "bad_request" }, 400);
  const db = getSupabaseServiceClient();
  const changes = body.action === "read" ? { read_at: new Date().toISOString() } :
    { deleted_at: new Date().toISOString() };
  const { data, error } = await db.from("user_notifications").update(changes)
    .eq("user_id", userId).eq("id", body.id).is("deleted_at", null)
    .select("id").maybeSingle();
  if (error) return response({ error: "not_ready" }, 503);
  return data ? response({ ok: true }) : response({ error: "not_found" }, 404);
}
