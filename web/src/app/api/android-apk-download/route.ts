import { createHash, randomUUID } from "node:crypto";
import { type NextRequest, NextResponse } from "next/server";
import { getSupabaseServiceClient } from "@/lib/supabase/route-data";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const NO_STORE = { "Cache-Control": "private, no-store, max-age=0" };

export async function POST(req: NextRequest) {
  try {
    const origin = req.headers.get("origin");
    if (origin && origin !== req.nextUrl.origin) {
      return NextResponse.json({ ok: false }, { status: 403, headers: NO_STORE });
    }
    const body = await req.json().catch(() => null) as Record<string, unknown> | null;
    if (!body || typeof body !== "object") {
      return NextResponse.json({ ok: false }, { status: 400, headers: NO_STORE });
    }
    const source = typeof body.source === "string"
      ? body.source.replace(/[^A-Za-z0-9_-]/g, "").slice(0, 40) || "unknown"
      : "unknown";
    const visitor = typeof body.visitor_id === "string" && /^[A-Za-z0-9_-]{8,64}$/.test(body.visitor_id)
      ? createHash("sha256").update(body.visitor_id).digest("hex").slice(0, 24)
      : "anonymous";
    const now = new Date();
    const day = new Intl.DateTimeFormat("en-CA", {
      timeZone: "Africa/Cairo", year: "numeric", month: "2-digit", day: "2-digit",
    }).format(now);
    const db = getSupabaseServiceClient();
    if (body.event === "push_stage") {
      const stages = ["native_ready", "signed_in", "local_opt_out", "account_opt_out",
        "auth_required", "grant_failed", "grant_issued", "native_timeout", "network_error",
        "linked", "native_failed_unknown"];
      if (!origin || visitor === "anonymous" || !stages.includes(String(body.stage))) {
        return NextResponse.json({ ok: false }, { status: 400, headers: NO_STORE });
      }
      const { error } = await db.from("market_cache").upsert({
        cache_key: `artoro_stage_${day}_${visitor}_${body.stage}`,
        country: "ARTORO_PUSH_STAGE", payload: { stage: body.stage, day },
        computed_at: now.toISOString(),
      }, { onConflict: "cache_key,country", ignoreDuplicates: true });
      return NextResponse.json({ ok: !error }, { status: error ? 503 : 200, headers: NO_STORE });
    }
    if (body.event && body.event !== "native_open") {
      return NextResponse.json({ ok: false }, { status: 400, headers: NO_STORE });
    }
    if (body.event === "native_open") {
      if (!origin || visitor === "anonymous") return NextResponse.json({ ok: false }, { status: 400, headers: NO_STORE });
      const { error } = await db.from("market_cache").upsert({
        cache_key: "artoro_open_" + visitor, country: "ARTORO_OPEN",
        payload: { day }, computed_at: now.toISOString(),
      }, { onConflict: "cache_key,country", ignoreDuplicates: true });
      return NextResponse.json({ ok: !error }, { status: error ? 503 : 200, headers: NO_STORE });
    }
    const { error } = await db.from("market_cache").insert({
      cache_key: `artoro_apk_download_${now.getTime()}_${randomUUID().slice(0, 8)}`,
      country: "ARTORO_APK",
      payload: { source, visitor, day, at: now.toISOString() },
      computed_at: now.toISOString(),
    });
    if (error) return NextResponse.json({ ok: false }, { status: 503, headers: NO_STORE });
    return NextResponse.json({ ok: true }, { headers: NO_STORE });
  } catch {
    return NextResponse.json({ ok: false }, { status: 503, headers: NO_STORE });
  }
}
