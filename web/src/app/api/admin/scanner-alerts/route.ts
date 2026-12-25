import { NextRequest, NextResponse } from "next/server";
import { requireAdmin } from "@/lib/admin-auth";
import { resolveHfBackendUrl } from "@/lib/hf-public-read";
import { getSupabaseServiceClient } from "@/lib/supabase/route-data";
import {
  getAdminConfig,
  AdminScannerConfig,
} from "@/lib/scannerAlertsEngine";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const preferredRegion = "fra1"; // Prevent multi-region cold starts

// ── GET Handler: Fetch current admin scanner config & stats ──
export async function GET(req: NextRequest) {
  try {
    const auth = await requireAdmin(req);
    if (auth instanceof Response) return auth;

    const serviceClient = getSupabaseServiceClient();
    const config = await getAdminConfig(serviceClient);

    // Count linked pro subscribers ready to receive
    const [subRes, profileRes] = await Promise.all([
      serviceClient.from("subscriptions").select("user_id, current_period_end").eq("status", "active"),
      serviceClient.from("profiles").select("id, telegram_chat_id").not("telegram_chat_id", "is", null),
    ]);

    const nowMs = Date.now();
    const activeProUids = new Set(
      (subRes.data || [])
        .filter((s: any) => !s.current_period_end || new Date(s.current_period_end).getTime() > nowMs)
        .map((s: any) => s.user_id)
    );
    const linkedProCount = (profileRes.data || []).filter((p: any) => activeProUids.has(p.id)).length;

    return NextResponse.json({
      ok: true,
      config,
      stats: {
        active_pro_subscribers: activeProUids.size,
        linked_telegram_subscribers: linkedProCount,
        readiness_pct: activeProUids.size > 0 ? Math.round((linkedProCount / activeProUids.size) * 100) : 0,
      },
    });
  } catch (err: any) {
    console.error("GET /api/admin/scanner-alerts error:", err);
    return NextResponse.json({ error: "Internal Server Error" }, { status: 500 });
  }
}

// ── POST Handler: Save settings or trigger live scan now ──
export async function POST(req: NextRequest) {
  try {
    const auth = await requireAdmin(req);
    if (auth instanceof Response) return auth;
    const adminKey = process.env.ADMIN_SECRET_KEY;
    if (!adminKey) return NextResponse.json({error: "Scanner backend credentials unavailable"}, {status: 503});

    const body = await req.json();
    const { action } = body;
    const serviceClient = getSupabaseServiceClient();
    const config = await getAdminConfig(serviceClient);

    if (action === "save_settings") {
      const updatedConfig: AdminScannerConfig = {
        ...config,
        is_active: Boolean(body.is_active ?? config.is_active),
        interval_minutes: Number(body.interval_minutes ?? config.interval_minutes),
        market_hours_only: Boolean(body.market_hours_only ?? config.market_hours_only),
        scanners_enabled: {
          ...config.scanners_enabled,
          ...(body.scanners_enabled || {}),
        },
      };

      const response = await fetch(new URL("/admin/scanner/settings", resolveHfBackendUrl()), {
        method: "POST", headers: {"Content-Type": "application/json", "x-admin-key": adminKey},
        body: JSON.stringify({ is_active: updatedConfig.is_active, interval_minutes: updatedConfig.interval_minutes,
          market_hours_only: updatedConfig.market_hours_only, scanners_enabled: updatedConfig.scanners_enabled }),
        cache: "no-store", signal: AbortSignal.timeout(18000), redirect: "error",
      });
      if (!response.ok) return NextResponse.json({error:"Scanner settings not saved"}, {status:response.status});
      return NextResponse.json({ok:true, config: await getAdminConfig(serviceClient)});
    }

    if (action === "run_scan_now") {
      const target = new URL("/admin/scanner/trigger-now", resolveHfBackendUrl());
      target.searchParams.set("force", "true");
      target.searchParams.set("force_dispatch", String(body.force_dispatch === true));
      const response = await fetch(target, {method:"POST", headers:{"x-admin-key":adminKey},
        cache:"no-store", signal:AbortSignal.timeout(55000), redirect:"error"});
      const result = await response.json();
      if (!response.ok || !result.ok || result.skipped) {
        return NextResponse.json({error:result.reason || result.error || "Scan did not run"}, {status:409});
      }
      const engineResult = result.data || result;
      const updated = await getAdminConfig(serviceClient);
      return NextResponse.json({ok:true, scan_result:updated.last_scan, duration_ms:engineResult.duration_ms,
        alerts_dispatched:engineResult.alerts_dispatched, fresh_matches:engineResult.matches});
    }

    return NextResponse.json({ error: "Invalid action" }, { status: 400 });
  } catch (err: any) {
    console.error("POST /api/admin/scanner-alerts error:", err);
    return NextResponse.json({ error: "Internal Server Error" }, { status: 500 });
  }
}
