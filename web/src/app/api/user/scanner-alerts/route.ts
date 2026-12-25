import { NextRequest, NextResponse } from "next/server";
import { createSupabaseServerClient } from "@/lib/supabase/server";
import { getMarketSupabaseClient, getSupabaseServiceClient, resolveRequestMarket } from "@/lib/supabase/route-data";
import { hasActiveProSubscription } from "@/lib/ai/plan-gate";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const preferredRegion = "fra1"; // Prevent multi-region cold starts

interface ScannerPreferences {
  volume_surge: boolean;
  breakout: boolean;
  rsi_oversold: boolean;
  portfolio_watchlist: boolean;
  disclosures: boolean;
}

const DEFAULT_PREFERENCES: ScannerPreferences = {
  volume_surge: true,
  breakout: true,
  rsi_oversold: true,
  portfolio_watchlist: true,
  disclosures: true,
};

export async function GET(request: NextRequest) {
  // Auth, corrected evidence and paid masking live in one canonical backend.
  // This route is the local/offload-disabled fallback, not an alternate engine.
  try {
    const { resolveHfBackendUrl } = await import("@/lib/hf-public-read");
    const backend = new URL("/api/user/scanner-alerts", resolveHfBackendUrl());
    backend.searchParams.set("market", resolveRequestMarket(request));
    const headers: Record<string, string> = {};
    for (const name of ["authorization", "cookie", "x-egxbots-market"]) {
      const value = request.headers.get(name);
      if (value) headers[name] = value;
    }
    const response = await fetch(backend.toString(), {
      cache: "no-store", headers, signal: AbortSignal.timeout(15000),
      redirect: "error",
    });
    const data = await response.json();
    return NextResponse.json(data, { status: response.status,
      headers: { "Cache-Control": "private, no-store", "Vary": "Cookie, Authorization, X-Egxbots-Market" } });
  } catch {
    return NextResponse.json({ok: false, status: "unavailable", error: "Scanner state unavailable"}, {status: 503});
  }
}

export async function POST(req: NextRequest) {
  try {
    const supabase = await createSupabaseServerClient();
    const {
      data: { user },
      error: authError,
    } = await supabase.auth.getUser();

    if (authError || !user) {
      return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
    }

    const body = await req.json();
    const incoming = body.preferences || {};

    let serviceClient: any = null;
    try {
      serviceClient = getSupabaseServiceClient();
    } catch {
      serviceClient = supabase;
    }
    const client = serviceClient || supabase;

    // Check Pro status
    const { data: subData } = await client
      .from("subscriptions")
      .select("plan_id, status, current_period_end")
      .eq("user_id", user.id)
      .in("status", ["active", "trialing"])
      .limit(1);

    const isPro = hasActiveProSubscription(subData || []);
    if (!isPro) {
      return NextResponse.json(
        { error: "تنبيهات الإسكانر الفورية حصرية لمشتركي باقة Pro." },
        { status: 403 }
      );
    }

    // Read current user_settings
    const { data: settingsRow } = await client
      .from("user_settings")
      .select("app_state")
      .eq("user_id", user.id)
      .maybeSingle();

    const currentAppState = settingsRow?.app_state || {};
    const existingAlerts = currentAppState.scanner_alerts || {};
    const updatedScannerAlerts: ScannerPreferences = {
      volume_surge: Boolean(incoming.volume_surge ?? existingAlerts.volume_surge ?? DEFAULT_PREFERENCES.volume_surge),
      breakout: Boolean(incoming.breakout ?? existingAlerts.breakout ?? DEFAULT_PREFERENCES.breakout),
      rsi_oversold: Boolean(incoming.rsi_oversold ?? existingAlerts.rsi_oversold ?? DEFAULT_PREFERENCES.rsi_oversold),
      portfolio_watchlist: Boolean(incoming.portfolio_watchlist ?? existingAlerts.portfolio_watchlist ?? DEFAULT_PREFERENCES.portfolio_watchlist),
      disclosures: Boolean(incoming.disclosures ?? existingAlerts.disclosures ?? DEFAULT_PREFERENCES.disclosures),
    };

    const newAppState = {
      ...currentAppState,
      scanner_alerts: updatedScannerAlerts,
    };

    if (settingsRow) {
      await client
        .from("user_settings")
        .update({
          app_state: newAppState,
          updated_at: new Date().toISOString(),
        })
        .eq("user_id", user.id);
    } else {
      await client.from("user_settings").insert({
        user_id: user.id,
        app_state: newAppState,
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
      });
    }

    return NextResponse.json({
      ok: true,
      preferences: updatedScannerAlerts,
    });
  } catch (err: any) {
    console.error("Error in POST /api/user/scanner-alerts:", err);
    return NextResponse.json({ error: "Internal Server Error" }, { status: 500 });
  }
}
