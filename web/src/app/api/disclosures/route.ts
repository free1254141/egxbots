import { NextRequest, NextResponse } from "next/server";
import { EGX_SECTORS } from "@/lib/disclosures-analytics";
import { getMarketSupabaseServiceClient, resolveRequestMarket } from "@/lib/supabase/route-data";
import { DAILY_CACHE_TAGS, dailyCacheHeaders } from "@/lib/cache/daily";

export const dynamic = "force-dynamic";
export const revalidate = 604800; // 7-day weekend-proof cache; invalidated via /api/revalidate
export const preferredRegion = "fra1"; // Prevent multi-region cold starts

export async function GET(req: NextRequest) {
  const market = resolveRequestMarket(req);
  const { searchParams } = new URL(req.url);
  const limit = Math.min(Math.max(parseInt(searchParams.get("limit") || "12", 10) || 12, 1), 50);
  const offset = Math.max(parseInt(searchParams.get("offset") || "0", 10) || 0, 0);
  const search = (searchParams.get("search") || "").trim();
  const type = (searchParams.get("type") || "all").trim();
  const sentiment = (searchParams.get("sentiment") || "all").trim();
  const timeframe = (searchParams.get("timeframe") || "all").trim();
  const sector = (searchParams.get("sector") || "all").trim();

  let supabase: any;
  try {
    supabase = getMarketSupabaseServiceClient(market);
  } catch {
    return NextResponse.json({ data: [], total: 0, stats: { total: 0, buys: 0, sells: 0, shareholding: 0 } });
  }

  const applyMarketExchangeFilter = (q: any) => {
    if (market === "uae") return q.in("metadata->>exchange", ["DFM", "ADX"]);
    if (market === "qatar") return q.eq("metadata->>exchange", "QSE");
    if (market === "tasi") return q.eq("metadata->>exchange", "TADAWUL");
    return q;
  };

  let query = applyMarketExchangeFilter(
    supabase
      .from("egx_disclosures")
      .select(
        "id, symbol, company_name, disclosure_type, disclosure_date, title, raw_content, ai_summary, sentiment, action_type, shares_count, stake_before, stake_after, party_name, party_role, source_url, metadata",
        { count: "exact" }
      )
      .order("disclosure_date", { ascending: false })
      .order("created_at", { ascending: false })
  );

  if (type !== "all") {
    query = query.eq("disclosure_type", type);
  }

  if (sentiment !== "all") {
    const grounding = "metadata->grounded_disclosure";
    const state = `${grounding}->>transaction_status`;
    const verified = `${grounding}->>status`;
    if (sentiment === "bullish" || sentiment === "bearish") {
      const side = sentiment === "bullish" ? "buy" : "sell";
      query = query.or(`and(${grounding}.is.null,or(sentiment.eq.${sentiment},action_type.eq.${side})),and(${verified}.eq.verified,${state}.eq.executed,action_type.eq.${side})`);
    } else if (sentiment === "neutral") {
      query = query.or(`and(${grounding}.is.null,sentiment.eq.neutral),and(${grounding}.not.is.null,or(${verified}.is.null,${verified}.neq.verified,${state}.is.null,${state}.neq.executed,action_type.is.null,action_type.not.in.(buy,sell)))`);
    } else {
      query = query.eq("sentiment", sentiment);
    }
  }

  // Sector filtering
  if (sector !== "all" && market === "egx") {
    const secDef = EGX_SECTORS.find((s) => s.id === sector);
    if (secDef && secDef.symbols.length > 0) {
      query = query.in("symbol", secDef.symbols);
    }
  }

  // Timeframe filtering (based on latest trading session date in DB)
  if (timeframe !== "all") {
    const { data: latestRows } = await applyMarketExchangeFilter(
      supabase.from("egx_disclosures").select("disclosure_date")
    )
      .order("disclosure_date", { ascending: false })
      .limit(150);

    const uniqueDates: string[] = Array.from(
      new Set(
        ((latestRows || []) as Array<{ disclosure_date?: string | null }>)
          .map((r) => r.disclosure_date)
          .filter((d): d is string => Boolean(d))
      )
    );
    const refDateStr: string = uniqueDates[0] || new Date().toISOString().split("T")[0];
    const yesterdayDateStr: string | null = uniqueDates.length > 1 ? uniqueDates[1] : null;

    if (timeframe === "today") {
      query = query.eq("disclosure_date", refDateStr);
    } else if (timeframe === "yesterday") {
      if (yesterdayDateStr) {
        query = query.eq("disclosure_date", yesterdayDateStr);
      } else {
        query = query.eq("disclosure_date", refDateStr);
      }
    } else {
      let daysBack = 30;
      if (timeframe === "3d") daysBack = 3;
      else if (timeframe === "7d") daysBack = 7;
      else if (timeframe === "14d") daysBack = 14;
      else if (timeframe === "30d") daysBack = 30;
      else if (timeframe === "90d") daysBack = 90;

      const refDate = new Date(refDateStr);
      const threshold = new Date(refDate.getTime() - daysBack * 24 * 60 * 60 * 1000)
        .toISOString()
        .split("T")[0];
      query = query.gte("disclosure_date", threshold);
    }
  }

  if (search) {
    const clean = search.replace(/[%_]/g, "");
    query = query.or(
      `symbol.ilike.%${clean}%,company_name.ilike.%${clean}%,title.ilike.%${clean}%,party_name.ilike.%${clean}%`
    );
  }

  const { data, count, error } = await query.range(offset, offset + limit - 1);

  if (error) {
    return NextResponse.json({ data: [], total: 0, error: error.message }, { status: 500 });
  }

  return NextResponse.json(
    {
      data: data || [],
      total: count || 0,
      hasMore: offset + (data?.length || 0) < (count || 0),
    },
    {
      status: 200,
      headers: dailyCacheHeaders(DAILY_CACHE_TAGS.disclosures),
    }
  );
}
