import { NextRequest, NextResponse } from "next/server";
import { getViewerContext } from "@/lib/supabase/viewer-context";
import { DAILY_CACHE_TAGS } from "@/lib/cache/daily";
import { getMarketSupabaseClient, resolveRequestMarket } from "@/lib/supabase/route-data";

export const dynamic = "force-dynamic";

function maskTradesForFreeUser(trades: any[], cutoffDate: string) {
  return (trades || []).map((t: any) => {
    const entryDate = t.entry_date || "";
    const isPending = Boolean(t.is_pending_entry);
    const validDate = /^\d{4}-\d{2}-\d{2}$/.test(entryDate) && !Number.isNaN(Date.parse(entryDate))
      && new Date(entryDate).toISOString().slice(0, 10) === entryDate;
    const isRecent = isPending || !validDate || entryDate >= cutoffDate;
    if (isRecent) {
      const sym = String(t.symbol || "");
      return {
        // The backend signal id contains the real ticker/date; do not expose
        // it to free users alongside the masked symbol.
        signal_id: null,
        symbol: "**",
        name_ar: "سهم مشفر (متاح لـ PRO)",
        name_en: "PRO Signal",
        sector: t.sector || "عام",
        entry_date: t.entry_date,
        signal_date: t.signal_date,
        entry_price: null,
        current_price: null,
        reference_close: null,
        trailing_stop: null,
        stop_loss: null,
        ema10_trend: null,
        return_pct: null,
        is_breakeven_protected: Boolean(t.is_breakeven_protected),
        max_gain_pct: null,
        trigger_type: "إشارة زخم مشفرة",
        published: t.published === true,
        status: t.status,
        is_pending_entry: isPending,
        is_locked: true,
      };
    }
    return { ...t, is_locked: false };
  });
}

export async function GET(req: NextRequest) {
  try {
    const backendUrl = process.env.PYTHON_BACKEND_URL || "http://localhost:8000";

    // 1. Check viewer context / Pro subscription strictly from authenticated session
    let isPro = false;
    try {
      const viewer = await getViewerContext(req);
      if (viewer?.pro === true) {
        isPro = true;
      }
    } catch {
      isPro = false;
    }

    const market = resolveRequestMarket(req);

    // 2. Refresh parameter: only allowed for verified admins to prevent abuse/DoS
    const url = new URL(req.url);
    const wantsRefresh = url.searchParams.get("refresh") === "true";
    let isAdmin = false;
    if (wantsRefresh) {
      const adminHeader = req.headers.get("x-admin-key");
      const configuredKey = process.env.ADMIN_SECRET_KEY;
      if (adminHeader && configuredKey && adminHeader === configuredKey) {
        isAdmin = true;
      } else {
        try {
          const { requireAdmin } = await import("@/lib/admin-auth");
          const adminCheck = await requireAdmin(req);
          if (!(adminCheck instanceof Response) && (adminCheck as any)?.user) {
            isAdmin = true;
          }
        } catch {
          isAdmin = false;
        }
      }
    }
    const passRefresh = wantsRefresh && isAdmin;

    let data: any = {};

    if (market === "tasi") {
      const saudiClient = getMarketSupabaseClient("tasi");
      const { data: cacheRow, error: cacheError } = await saudiClient
        .from("market_cache")
        .select("payload")
        .eq("cache_key", "saudi_short_swings_v1")
        .maybeSingle();

      if (cacheError) {
        console.error("Error fetching saudi_short_swings_v1:", cacheError);
        return NextResponse.json(
          { error: "Failed to fetch Saudi short swings", is_pro: isPro, active_trades: [], closed_trades: [] },
          { status: 500 }
        );
      }

      const rawPayload = cacheRow?.payload;
      data = typeof rawPayload === "string" ? JSON.parse(rawPayload) : (rawPayload || {});
    } else {
      // 3. Fetch shared daily dataset from backend with internal secret
      const adminKey = process.env.ADMIN_SECRET_KEY || "";
      const fetchHeaders: Record<string, string> = {};
      if (adminKey) {
        fetchHeaders["x-admin-key"] = adminKey;
      }

      const fetchUrl = `${backendUrl}/api/short-swings?is_pro=true${passRefresh ? "&refresh=true" : ""}`;
      
      // Cache the upstream dataset with Next.js daily tag unless refreshing
      const fetchOptions: RequestInit = passRefresh
        ? { cache: "no-store", headers: fetchHeaders }
        : {
            headers: fetchHeaders,
            next: {
              tags: [DAILY_CACHE_TAGS.shortSwings],
              revalidate: 86400,
            },
          };

      const response = await fetch(fetchUrl, fetchOptions);

      if (!response.ok) {
        return NextResponse.json(
          { error: "Failed to fetch short swings from backend", is_pro: isPro, active_trades: [], closed_trades: [] },
          { status: response.status }
        );
      }

      data = await response.json();
    }

    // 4. Calculate 15-day freshness window for masking
    const cairoParts = new Intl.DateTimeFormat("en-CA", { timeZone: "Africa/Cairo", year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(new Date());
    const part = (name: string) => cairoParts.find(p => p.type === name)?.value;
    const cutoff = new Date(`${part("year")}-${part("month")}-${part("day")}T00:00:00Z`);
    cutoff.setUTCDate(cutoff.getUTCDate() - 15);
    const cutoffDate = cutoff.toISOString().slice(0, 10);

    // 5. Apply entitlement-based masking dynamically for this user
    let activeTrades = data.active_trades || [];
    let closedTrades = (data.closed_trades || []).map((t: any) => ({ ...t, is_locked: false }));

    if (!isPro) {
      activeTrades = maskTradesForFreeUser(activeTrades, cutoffDate);
    } else {
      activeTrades = activeTrades.map((t: any) => ({ ...t, is_locked: false }));
    }

    const responsePayload = {
      status: data.status || "unavailable",
      is_pro: isPro,
      kpis: data.kpis ?? null,
      display_freshness: data.display_freshness || "legacy_unverified",
      expected_session: data.expected_session,
      performance_basis: data.performance_basis,
      historical_simulation_kpis: data.historical_simulation_kpis ?? null,
      published_signal_kpis: data.published_signal_kpis ?? null,
      data_health: data.data_health && {
        policy: data.data_health.policy, status: data.data_health.status,
        reason: data.data_health.reason, tail_end: data.data_health.tail_end,
        calendar_sessions: data.data_health.calendar_sessions,
      },
      active_trades: activeTrades,
      closed_trades: closedTrades,
      total_active: data.display_freshness === "current_verified" ? activeTrades.length : null,
      total_closed: closedTrades.length,
      as_of: data.as_of,
      phase: data.phase,
      computed_at: data.computed_at,
      session_complete: data.session_complete,
      cutoff_date_15d: cutoffDate,
      ...(!isPro
        ? {
            upgrade_cta:
              "اشترك في باقة PRO للوصول اللحظي لإشارات الصفقات القصيرة فور ظهورها ومستويات الوقف المتحرك اليومية.",
          }
        : {}),
    };

    // Personalized response: must not be cached by shared CDN proxies
    return NextResponse.json(responsePayload, {
      headers: {
        "Cache-Control": "private, no-cache, no-store, must-revalidate",
        "Vercel-CDN-Cache-Control": "private, no-store",
        "Pragma": "no-cache",
        "Expires": "0",
      },
    });
  } catch (error) {
    console.error("Error in /api/short-swings:", error);
    return NextResponse.json(
      { error: "Internal server error fetching short swings", active_trades: [], closed_trades: [] },
      { status: 500 }
    );
  }
}
