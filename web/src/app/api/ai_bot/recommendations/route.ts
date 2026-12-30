import { NextRequest, NextResponse } from "next/server";
import { SAUDI_MEDIUM_PROVENANCE_COLUMN, SAUDI_MEDIUM_PUBLISHED_KIND } from "@/lib/saudi-signal-provenance";
import {
  resolveRequestMarket,
  getMarketExchange,
  getMarketSupabaseServiceClient,
  getSupabaseServiceClient,
  toNumber,
} from "@/lib/supabase/route-data";
import { DAILY_CACHE_TAGS, dailyCacheHeaders } from "@/lib/cache/daily";
import { getViewerContext } from "@/lib/supabase/viewer-context";
import { paymentsEnabled } from "@/lib/ai/plan-gate";
import { validClosedRecommendationId } from "@/lib/closed-recommendation-link";
import { isManualMediumRow, MANUAL_MEDIUM_MODEL } from "@/lib/manual-medium-active";
import { applyRecommendationQuotes } from "@/lib/recommendation-quotes";

const FREE_ENCRYPTED_OPEN_RETURN_PCT = 50;
const DAY_MS = 24 * 60 * 60 * 1000;

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const revalidate = 604800;
export const preferredRegion = "fra1"; // Prevent multi-region cold starts

export async function GET(req: NextRequest) {
  const url = new URL(req.url);
  const closeOnly = url.searchParams.has("closed_id");
  const updateId = url.searchParams.get("recommendation_id");
  const closedId = closeOnly ? url.searchParams.get("closed_id") : updateId;
  const exactStatuses = closeOnly ? ["win", "loss"] : ["open", "win", "loss"];
  if ((closeOnly && updateId !== null) || (closedId !== null && !validClosedRecommendationId(closedId))) {
    return NextResponse.json({ error: "Invalid closed recommendation id" }, { status: 400 });
  }
  const requestedLimit = Number(url.searchParams.get("limit") || 50);
  const limit = Number.isFinite(requestedLimit) && requestedLimit > 0
      ? Math.min(Math.floor(requestedLimit), 200)
      : 50;
  const recommendationFields =
    "id,batch_id,symbol,exchange,name,last_close,model_name,precision,signal,status,entry_price,target_price,stop_loss,is_public,created_at,updated_at,exit_price,profit_loss_pct,top_reasons,rich_details,adjustments";
  
  try {
    const market =
      typeof resolveRequestMarket === "function"
        ? resolveRequestMarket(req)
        : url.searchParams.get("market")?.toLowerCase() === "tasi"
          ? "tasi"
          : "egx";
    const exchange =
      typeof getMarketExchange === "function"
        ? getMarketExchange(market)
        : market === "tasi"
          ? "TADAWUL"
          : "EGX";
    const currency = market === "tasi" ? "SAR" : "EGP";
    const supabase =
      typeof getMarketSupabaseServiceClient === "function"
        ? getMarketSupabaseServiceClient(market, { cacheMarketData: closedId === null })
        : getSupabaseServiceClient({ cacheMarketData: closedId === null });
    const scope = url.searchParams.get("scope");
    const isPublicScope = scope === "public";
    const explicitMarketParam =
      url.searchParams.has("market") ||
      url.searchParams.has("country") ||
      url.searchParams.has("exchange");
    // Session + plan resolve through in-memory freshness windows (Primary Supabase);
    // skip completely when scope=public so landing/public callers share a single 7-day Edge CDN cache key per market.
    const { authenticated, pro } = isPublicScope
      ? { authenticated: false, pro: false }
      : await getViewerContext(req);
    const canUsePublicCdnCache =
      closedId === null && (!authenticated || isPublicScope) && (market === "egx" || explicitMarketParam);
    const payments = paymentsEnabled();
    const delayedVisibility = !authenticated || (payments && !pro);
    const delayDays = Number(process.env.FREE_SIGNAL_DELAY_DAYS || 15) || 15;
    const cutoffTime = Date.now() - delayDays * 24 * 60 * 60 * 1000;
    // Round down the display cutoff; actionable-signal gating uses cutoffTime.
    const cutoff = new Date(Math.floor(cutoffTime / 86400000) * 86400000).toISOString();
    // The calendar and closed archive need every public recommendation.
    // current_public_recommendations deduplicates by symbol and would erase
    // historical wins/losses whenever that view exists.
    const recommendationsQuery = supabase
      .from("scan_results")
      .select(recommendationFields)
      .eq("is_public", true)
      .eq("exchange", exchange)
      .or(`model_name.is.null,model_name.neq.${MANUAL_MEDIUM_MODEL}`);
    if (market === "tasi") {
      recommendationsQuery.eq(SAUDI_MEDIUM_PROVENANCE_COLUMN, SAUDI_MEDIUM_PUBLISHED_KIND);
    }
    const { data, error } = await (closedId !== null
      ? recommendationsQuery.eq("id", closedId).in("status", exactStatuses).limit(1)
      : market === "tasi"
        ? recommendationsQuery.order("created_at", { ascending: false }).order("precision", { ascending: false }).limit(limit + 10)
        : recommendationsQuery.order("created_at", { ascending: false }).limit(limit + 10));
    if (error) throw error;

    let visibleData: any[] = (data || [])
      .filter((row: any) => !isManualMediumRow(row))
      .filter((row: any) => closedId !== null
        ? String(row.id) === closedId && row.exchange === exchange && row.is_public === true && exactStatuses.includes(row.status)
        : String(row.status || "").toLowerCase() !== "cancelled")
      .slice(0, closedId !== null ? 1 : limit);
    // Quote refresh is independent of trade evaluation. Never replace closed
    // exit prices, and never infer a current quote from an old recommendation.
    const openSymbols = [...new Set(visibleData.filter(row => row.status === "open").map(row => row.symbol))];
    if (openSymbols.length) {
      const since = new Date(Date.now() - 30 * DAY_MS).toISOString().slice(0, 10);
      let { data: quotes, error: quoteError } = await supabase.from("stock_prices")
        .select("symbol,exchange,date,close,volume,updated_at")
        .eq("exchange", exchange)
        .in("symbol", openSymbols).gte("date", since)
        .order("date", { ascending: false }).limit(6000);
      if (quoteError && String(quoteError.message || "").toLowerCase().includes("updated_at")) {
        ({ data: quotes, error: quoteError } = await supabase.from("stock_prices")
          .select("symbol,exchange,date,close,volume")
          .eq("exchange", exchange)
          .in("symbol", openSymbols).gte("date", since)
          .order("date", { ascending: false }).limit(6000));
      }
      if (quoteError) throw quoteError;
      visibleData = applyRecommendationQuotes(visibleData, quotes || []);
    }
    const closed = (row: Record<string, unknown>) => ["win", "loss"].includes(String(row.status || "").toLowerCase());
    const recommendationReturnPct = (row: Record<string, unknown>) => {
      if (closed(row)) return row.profit_loss_pct == null ? null : toNumber(row.profit_loss_pct, 0);
      const entryPrice = toNumber(row.entry_price, 0);
      const lastClose = toNumber(row.last_close, 0);
      if (entryPrice > 0 && lastClose > 0) return ((lastClose - entryPrice) / entryPrice) * 100;
      return row.profit_loss_pct == null ? null : toNumber(row.profit_loss_pct, 0);
    };
    const isHighReturn = (row: Record<string, unknown>) =>
      (recommendationReturnPct(row) ?? Number.NEGATIVE_INFINITY) > FREE_ENCRYPTED_OPEN_RETURN_PCT;
    const recommendationAgeDays = (row: Record<string, unknown>) => {
      const createdMs = row.created_at ? new Date(String(row.created_at)).getTime() : Number.NaN;
      if (!Number.isFinite(createdMs)) return null;
      const endAt = closed(row) && row.updated_at ? new Date(String(row.updated_at)).getTime() : Date.now();
      if (!Number.isFinite(endAt)) return null;
      return Math.floor(Math.max(0, endAt - createdMs) / DAY_MS);
    };
    // Actionable picks for anonymous and Free users are safely locked and masked
    // by `if (locked)` below (withholding symbol, name, and trade prices).
    // Settled outcomes (wins/losses) remain public for auditing.

    const symbols = Array.from(new Set(visibleData.map((row: Record<string, unknown>) => String(row.symbol || "")).filter(Boolean)));
    const { data: fundamentals } = symbols.length
      ? await supabase
        .from("stock_fundamentals")
        .select("symbol,data")
        .in("symbol", symbols)
      : { data: [] as Array<{ symbol: string; data?: Record<string, unknown> }> };
    const sectorMap = new Map((fundamentals || []).map((row: any) => [
      String(row.symbol),
      row.data?.sector || row.data?.Sector || row.data?.industry || null,
    ]));

    const stockMetaMap = new Map<string, { name?: string | null; name_ar?: string | null; sector?: string | null }>();
    if (market === "tasi" && symbols.length) {
      try {
        let { data: stockMetaRows, error: stockMetaErr } = await supabase
          .from("stocks")
          .select("symbol,name,name_ar,sector")
          .eq("exchange", exchange)
          .in("symbol", symbols)
          .limit(symbols.length);
        if (stockMetaErr) {
          ({ data: stockMetaRows } = await supabase
            .from("stocks")
            .select("symbol,name,sector")
            .eq("exchange", exchange)
            .in("symbol", symbols)
            .limit(symbols.length));
        }
        for (const s of stockMetaRows || []) {
          if (s?.symbol) stockMetaMap.set(String(s.symbol), s);
        }
      } catch {
        // Non-fatal: fallback to scan_results.name and stock_fundamentals.sector
      }
    }

    const results = visibleData.map((row: Record<string, unknown>) => {
      // Closed outcomes remain encrypted for Free users only during the 15-day delay window.
      // Once the 15-day delay passes, their identity and trade levels are released.
      const createdMs = row.created_at ? new Date(String(row.created_at)).getTime() : Number.NaN;
      const closedAtMs = row.updated_at ? new Date(String(row.updated_at)).getTime() : createdMs;
      const isClosed = closed(row);
      const richDetails = row.rich_details && typeof row.rich_details === "object"
        ? row.rich_details as Record<string, any>
        : {};
      const evaluation = richDetails.evaluation && typeof richDetails.evaluation === "object"
        ? richDetails.evaluation as Record<string, unknown>
        : {};
      const exitReason = isClosed ? {
        exit_reason: evaluation.exit_reason || null,
        exit_reason_ar: evaluation.exit_reason_ar || null,
        exit_reason_en: evaluation.exit_reason_en || null,
      } : {};
      const fresh = !Number.isFinite(createdMs) || createdMs > cutoffTime;
      const isFreshClosed = !Number.isFinite(closedAtMs) || closedAtMs > cutoffTime;
      const highReturnPro = !isClosed && isHighReturn(row);
      const locked = delayedVisibility && !isClosed && ((!authenticated || fresh) || highReturnPro);
      if (locked) {
        const precision = toNumber(row.precision, 0);
        const score = (value: number) => Math.max(1, Math.min(10, Math.round(value)));
        const lastClose = toNumber(row.last_close, 0);
        const entryPrice = toNumber(row.entry_price, 0);
        const sinceRecommendationPct = entryPrice > 0 && lastClose > 0
          ? ((lastClose - entryPrice) / entryPrice) * 100
          : row.profit_loss_pct != null
            ? toNumber(row.profit_loss_pct, 0)
            : null;
        const stopLoss = toNumber(row.stop_loss, 0);
        const safetyRate = lastClose > 0 && stopLoss > 0
          ? score(10 - Math.abs((lastClose - stopLoss) / lastClose) * 20)
          : 5;
        return {
          id: row.id,
          locked: true,
          exchange: row.exchange || exchange,
          currency,
          signal: row.signal || "BUY",
          status: row.status || "open",
          precision,
          technical_score: score(precision * 10 - 0.5),
          fundamental_score: score(precision * 10 - 0.8),
          sentiment_score: score(precision * 10 - 1.2),
          safety_rate: safetyRate,
          profit_loss_pct: sinceRecommendationPct,
          high_return_pro: highReturnPro,
          recommendation_age_days: highReturnPro ? recommendationAgeDays(row) : null,
          created_at: row.created_at,
          delayed: true,
          snapshot_cutoff: cutoff,
        };
      }
      const closedLocked = delayedVisibility && isClosed && (fresh || isFreshClosed);
      if (closedLocked) {
        return {
          id: row.id,
          identity_locked: true,
          exchange: row.exchange || exchange,
          currency,
          status: row.status,
          precision: toNumber(row.precision, 0),
          profit_loss_pct: toNumber(row.profit_loss_pct, 0),
          high_return_pro: false,
          recommendation_age_days: null,
          created_at: row.created_at,
          updated_at: row.updated_at || row.created_at,
          delayed: false,
        };
      }
      const stockMeta = stockMetaMap.get(String(row.symbol));
      const resolvedName =
        market === "tasi"
          ? String(stockMeta?.name_ar || row.name || stockMeta?.name || row.symbol || "")
          : row.name;
      const tasiNameFields =
        market === "tasi"
          ? { name_ar: stockMeta?.name_ar || resolvedName || null }
          : {};
      return {
      ...(authenticated ? {
        ...row,
        exchange: row.exchange || exchange,
        name: resolvedName,
        ...tasiNameFields,
      } : {
        id: row.id,
        symbol: row.symbol,
        exchange: row.exchange || exchange,
        name: resolvedName,
        ...tasiNameFields,
        is_public: row.is_public,
        created_at: row.created_at,
        ...(isClosed ? {
          status: row.status,
          updated_at: row.updated_at,
          entry_price: row.entry_price,
          exit_price: row.exit_price,
          profit_loss_pct: row.profit_loss_pct,
        } : {}),
        delayed: !isClosed,
        anonymous: true,
      }),
      currency,
      sector: sectorMap.get(String(row.symbol)) || stockMeta?.sector || "General",
      year: row.created_at ? new Date(String(row.created_at)).getFullYear() : null,
      // Rows reaching this branch are visible now (Pro, or Free after the
      // 15-day delay); only rows returned by the locked branch are delayed.
      delayed: false,
      snapshot_cutoff: null,
      precision: authenticated ? toNumber(row.precision, 0) : null,
      // Locked rows returned above never carry quotes or analysis. Once the
      // delay expires, visible recommendations can safely include their data.
      last_close: toNumber(row.last_close, 0) > 0 ? toNumber(row.last_close, 0) : null,
      top_reasons: row.top_reasons,
      adjustments: Array.isArray(row.adjustments) ? row.adjustments : [],
      ...exitReason,
      };
    });

    const headers: Record<string, string> =
      canUsePublicCdnCache
        ? dailyCacheHeaders(DAILY_CACHE_TAGS.recommendations)
        : {
            // Personalized or cookie-scoped TASI views stay private; AIScannerContext handles the
            // 30m sessionStorage cache, so HTTP no-store prevents stale Free or cross-market CDN poisoning.
            "Cache-Control": "private, no-store, max-age=0",
            "Vercel-Cache-Tag": DAILY_CACHE_TAGS.recommendations,
          };

    return NextResponse.json(market === "tasi" ? results.map(row => ({ ...row, publication_kind: SAUDI_MEDIUM_PUBLISHED_KIND })) : results, { headers });
  } catch (error) {
    console.error("ai_bot recommendations error:", error);
    // Never disguise a data outage as "zero recommendations": that looks like a
    // valid empty result to the UI and hides the failure from the operator.
    return NextResponse.json({ error: "Recommendations temporarily unavailable" }, { status: 503 });
  }
}
