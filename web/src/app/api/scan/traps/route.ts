import { NextRequest, NextResponse } from "next/server";
import { unstable_cache } from "next/cache";
import {
  resolveRequestMarket,
  getMarketExchange,
  getMarketExchanges,
  getMarketSupabaseServiceClient,
  type MarketMode,
} from "@/lib/supabase/route-data";
import { DAILY_CACHE_TAGS, dailyCacheHeaders } from "@/lib/cache/daily";
import { CANONICAL_STOCK_NAMES } from "@/lib/ai/stock-names";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const preferredRegion = "fra1";

export interface TrapSignalRow {
  symbol: string;
  nameAr: string;
  trapType: "BEAR_TRAP" | "BULL_TRAP";
  close: number;
  low: number;
  high: number;
  keyLevel: number;
  wickPct: number;
  relativeVolume: number;
  changePct: number | null;
  rsi: number | null;
  aiScore: number | null;
  conviction: number;
}

export interface TrapsSnapshot {
  asOf: string | null;
  exchange?: string;
  currency?: string;
  bearTraps: TrapSignalRow[];
  bullTraps: TrapSignalRow[];
  totalBearTraps: number;
  totalBullTraps: number;
  // Freshness guard: true when asOf is older than the last completed
  // session (expectedSession). Stale snapshots are marked, never presented
  // as the current session, and get short CDN headers.
  stale?: boolean;
  expectedSession?: string | null;
}

/**
 * Last completed EGX/TASI session (Sun-Thu; EGX close 14:35 Cairo incl.
 * settlement buffer, TASI 15:05 Riyadh). Mirrors api/trap_detector.py
 * traps_freshness on the HF endpoint, minus configured holidays: on an
 * unlisted holiday this fallback may mark the previous session stale and
 * recompute the same data live, which is safe. Traps are close-based, so
 * during a session the expected snapshot is the previous session's.
 */
function lastCompletedSession(market: MarketMode, now = new Date()): string | null {
  if (market !== "egx" && market !== "tasi") return null;
  const timeZone = market === "tasi" ? "Asia/Riyadh" : "Africa/Cairo";
  const closeMinutes = market === "tasi" ? 15 * 60 + 5 : 14 * 60 + 35;
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).formatToParts(now);
  const get = (type: string) => Number(parts.find((part) => part.type === type)?.value);
  const cursor = new Date(Date.UTC(get("year"), get("month") - 1, get("day")));
  const isSession = (d: Date) => ![5, 6].includes(d.getUTCDay()); // Fri/Sat weekend
  const minutes = get("hour") * 60 + get("minute");
  if (!(isSession(cursor) && minutes >= closeMinutes)) {
    do {
      cursor.setUTCDate(cursor.getUTCDate() - 1);
    } while (!isSession(cursor));
  }
  return cursor.toISOString().slice(0, 10);
}

function finite(value: unknown): number | null {
  if (value === null || value === undefined || value === "") return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

async function fetchTrapsIndicators(supabase: any, exchanges: string[], asOf: string) {
  const attempts = [
    "symbol,close,change_pct,rsi_14,r_vol,ema_20,sma_20,bb_upper,bb_lower,egx_ai_score",
    "symbol,close,change_pct,rsi_14,r_vol,ema_20,sma_20,bb_upper,bb_lower",
    "symbol,close,change_pct,rsi_14,r_vol,ema_20,sma_20",
    "symbol,close,change_pct,rsi_14,ema_20",
  ];
  let lastError: any = null;
  for (const selectFields of attempts) {
    const res = await supabase
      .from("stock_technical_indicators")
      .select(selectFields)
      .in("exchange", exchanges)
      .eq("date", asOf)
      .limit(500);
    if (!res.error) return res;
    lastError = res.error;
  }
  return { data: null, error: lastError };
}

async function loadTrapsSnapshot(market: MarketMode): Promise<TrapsSnapshot> {
  const supabase = getMarketSupabaseServiceClient(market, { cacheMarketData: true });
  const exchange = getMarketExchange(market);
  const exchanges = getMarketExchanges(market);
  const currency =
    market === "uae" ? "AED" : market === "qatar" ? "QAR" : market === "tasi" ? "SAR" : "EGP";

  // Freshness guard: a cache row older than the last completed session
  // (e.g. 2026-12-24 traps still shown on 2026-12-28) is never served as
  // current; it falls through to the live recompute below.
  const expectedSession = lastCompletedSession(market);

  // 1. Try precomputed daily traps cache first (EGX / TASI)
  if (market === "egx" || market === "tasi") {
    const cacheKeys =
      market === "tasi"
        ? ["scanner_traps_TADAWUL", "scanner_traps_TASI", "daily_traps_snapshot_tasi"]
        : ["scanner_traps_EGX", "daily_traps_snapshot"];
    try {
      const { data: cacheRows } = await supabase
        .from("market_cache")
        .select("payload, computed_at")
        .in("cache_key", cacheKeys)
        .order("computed_at", { ascending: false })
        .limit(1);

      const cacheRow = cacheRows?.[0];

      const cacheAsOf = cacheRow?.payload?.asOf
        ? String(cacheRow.payload.asOf).slice(0, 10)
        : null;
      const cacheStale = Boolean(
        expectedSession && (!cacheAsOf || cacheAsOf < expectedSession)
      );
      if (
        cacheRow?.payload &&
        !cacheStale &&
        Array.isArray(cacheRow.payload.bearTraps) &&
        (cacheRow.payload.bearTraps.length > 0 || (cacheRow.payload.bullTraps || []).length > 0)
      ) {
        return {
          asOf: cacheRow.payload.asOf || null,
          exchange,
          currency,
          bearTraps: cacheRow.payload.bearTraps.slice(0, 8),
          bullTraps: (cacheRow.payload.bullTraps || []).slice(0, 8),
          totalBearTraps: cacheRow.payload.totalBearTraps ?? cacheRow.payload.bearTraps.length,
          totalBullTraps: cacheRow.payload.totalBullTraps ?? (cacheRow.payload.bullTraps || []).length,
          stale: false,
          expectedSession,
        };
      }
      if (cacheStale) {
        console.warn(
          `[api/scan/traps:${market}] stale cache asOf=${cacheAsOf} expected>=${expectedSession}; recomputing live`
        );
      }
    } catch (e) {
      console.warn(`[api/scan/traps:${market}] market_cache read fallback:`, e);
    }
  }

  const { data: latestRows, error: latestError } = await supabase
    .from("stock_technical_indicators")
    .select("date")
    .in("exchange", exchanges)
    .order("date", { ascending: false })
    .limit(1);
  if (latestError) throw latestError;

  const asOf = latestRows?.[0]?.date ? String(latestRows[0].date).slice(0, 10) : null;
  if (!asOf) {
    return {
      asOf: null, exchange, currency, bearTraps: [], bullTraps: [],
      totalBearTraps: 0, totalBullTraps: 0,
      stale: Boolean(expectedSession), expectedSession,
    };
  }

  const [indRes, barsRes] = await Promise.all([
    fetchTrapsIndicators(supabase, exchanges, asOf),
    supabase
      .from("stock_prices")
      .select("symbol,open,high,low,close")
      .in("exchange", exchanges)
      .eq("date", asOf)
      .limit(500),
  ]);

  if (indRes.error) throw indRes.error;
  if (barsRes.error) throw barsRes.error;

  const barsBySym = new Map<string, any>();
  for (const b of barsRes.data || []) {
    if (b.symbol) barsBySym.set(String(b.symbol).trim().toUpperCase(), b);
  }

  const bearTraps: TrapSignalRow[] = [];
  const bullTraps: TrapSignalRow[] = [];

  for (const ind of indRes.data || []) {
    const sym = String(ind.symbol || "").trim().toUpperCase();
    if (!sym) continue;
    const bar = barsBySym.get(sym);
    if (!bar) continue;

    const high = finite(bar.high);
    const low = finite(bar.low);
    const close = finite(bar.close) ?? finite(ind.close);
    if (!high || !low || !close || close <= 0 || high <= low) continue;

    const rng = high - low;
    if ((rng / close) * 100 < 1.5) continue;

    const recoveryRatio = (close - low) / rng;
    const rejectionRatio = (high - close) / rng;
    const rVol = finite(ind.r_vol) ?? 1.0;
    const rsi = finite(ind.rsi_14);
    const changePct = finite(ind.change_pct);
    const sma20 = finite(ind.sma_20) ?? finite(ind.ema_20) ?? close;
    const bbLower = finite(ind.bb_lower) ?? sma20 * 0.95;
    const bbUpper = finite(ind.bb_upper) ?? sma20 * 1.05;
    const aiRaw = finite(ind.egx_ai_score);
    const aiScore = aiRaw !== null && aiRaw >= 0 && aiRaw <= 1 ? Math.round(aiRaw * 100) : aiRaw;
    const nameAr = CANONICAL_STOCK_NAMES[sym]?.name_ar || sym;

    // Bear Trap (Wyckoff Spring / Fake Breakdown & Reclaim)
    const supportRef = Math.abs(low - bbLower) < Math.abs(low - sma20) ? bbLower : sma20;
    if (low <= supportRef * 1.005 && close >= supportRef * 0.992 && recoveryRatio >= 0.62 && rVol >= 0.8) {
      const conviction = Math.min(99, Number((recoveryRatio * 65 + Math.min(rVol, 3.0) * 11).toFixed(1)));
      bearTraps.push({
        symbol: sym,
        nameAr,
        trapType: "BEAR_TRAP",
        close: Number(close.toFixed(2)),
        low: Number(low.toFixed(2)),
        high: Number(high.toFixed(2)),
        keyLevel: Number(supportRef.toFixed(2)),
        wickPct: Number((recoveryRatio * 100).toFixed(1)),
        relativeVolume: Number(rVol.toFixed(2)),
        changePct: changePct !== null ? Number(changePct.toFixed(2)) : null,
        rsi: rsi !== null ? Number(rsi.toFixed(1)) : null,
        aiScore,
        conviction,
      });
      continue;
    }

    // Bull Trap (Wyckoff Upthrust / Fake Breakout & Rejection)
    const resistanceRef = high >= bbUpper * 0.985 ? bbUpper : sma20 * 1.015;
    if (high >= resistanceRef && close < resistanceRef * 0.998 && rejectionRatio >= 0.62 && rVol >= 0.8) {
      const conviction = Math.min(99, Number((rejectionRatio * 65 + Math.min(rVol, 3.0) * 11).toFixed(1)));
      bullTraps.push({
        symbol: sym,
        nameAr,
        trapType: "BULL_TRAP",
        close: Number(close.toFixed(2)),
        low: Number(low.toFixed(2)),
        high: Number(high.toFixed(2)),
        keyLevel: Number(resistanceRef.toFixed(2)),
        wickPct: Number((rejectionRatio * 100).toFixed(1)),
        relativeVolume: Number(rVol.toFixed(2)),
        changePct: changePct !== null ? Number(changePct.toFixed(2)) : null,
        rsi: rsi !== null ? Number(rsi.toFixed(1)) : null,
        aiScore,
        conviction,
      });
    }
  }

  bearTraps.sort((a, b) => b.conviction - a.conviction);
  bullTraps.sort((a, b) => b.conviction - a.conviction);

  const topBear = bearTraps.slice(0, 8);
  const topBull = bullTraps.slice(0, 8);

  if (market !== "egx" && (topBear.length > 0 || topBull.length > 0)) {
    const matchedSyms = Array.from(new Set([...topBear, ...topBull].map((r) => r.symbol)));
    let { data: stockNames, error: namesErr } = await supabase
      .from("stocks")
      .select("symbol,name_ar,name")
      .in("exchange", exchanges)
      .in("symbol", matchedSyms)
      .limit(matchedSyms.length);
    if (namesErr) {
      ({ data: stockNames } = await supabase
        .from("stocks")
        .select("symbol,name")
        .in("exchange", exchanges)
        .in("symbol", matchedSyms)
        .limit(matchedSyms.length));
    }
    const nameMap = new Map<string, string>();
    for (const s of stockNames || []) {
      const symKey = String(s?.symbol || "").trim().toUpperCase();
      const label = s?.name_ar || s?.name;
      if (symKey && label) nameMap.set(symKey, String(label));
    }
    for (const row of [...topBear, ...topBull]) {
      row.nameAr = nameMap.get(row.symbol) || CANONICAL_STOCK_NAMES[row.symbol]?.name_ar || row.symbol;
    }
  }

  return {
    asOf,
    exchange,
    currency,
    bearTraps: topBear,
    bullTraps: topBull,
    totalBearTraps: bearTraps.length,
    totalBullTraps: bullTraps.length,
    // Live recompute can still lag the calendar (indicators not synced):
    // mark it stale explicitly instead of presenting it as current.
    stale: Boolean(expectedSession && asOf < expectedSession),
    expectedSession,
  };
}

const getCachedEgxTrapsSnapshot = unstable_cache(
  async (): Promise<TrapsSnapshot> => loadTrapsSnapshot("egx"),
  ["trap-detector-egx-daily"],
  { revalidate: 86400, tags: [DAILY_CACHE_TAGS.market] }
);

const getCachedTasiTrapsSnapshot = unstable_cache(
  async (): Promise<TrapsSnapshot> => loadTrapsSnapshot("tasi"),
  ["trap-detector-tasi-daily"],
  { revalidate: 86400, tags: [DAILY_CACHE_TAGS.market] }
);

const getCachedUaeTrapsSnapshot = unstable_cache(
  async (): Promise<TrapsSnapshot> => loadTrapsSnapshot("uae"),
  ["trap-detector-uae-daily"],
  { revalidate: 86400, tags: [DAILY_CACHE_TAGS.market] }
);

const getCachedQatarTrapsSnapshot = unstable_cache(
  async (): Promise<TrapsSnapshot> => loadTrapsSnapshot("qatar"),
  ["trap-detector-qatar-daily"],
  { revalidate: 86400, tags: [DAILY_CACHE_TAGS.market] }
);

export async function GET(req: NextRequest) {
  try {
    const url = new URL(req.url);
    const market = resolveRequestMarket(req);
    const explicitMarketParam =
      url.searchParams.has("market") ||
      url.searchParams.has("country") ||
      url.searchParams.has("exchange");
    const payload =
      market === "tasi"
        ? await getCachedTasiTrapsSnapshot()
        : market === "uae"
          ? await getCachedUaeTrapsSnapshot()
          : market === "qatar"
            ? await getCachedQatarTrapsSnapshot()
            : await getCachedEgxTrapsSnapshot();
    // A stale snapshot must never be pinned by the 7-day CDN cache.
    const headers =
      payload.stale && explicitMarketParam
        ? {
            "Cache-Control": "public, max-age=60, s-maxage=300, stale-while-revalidate=300",
            "Vercel-CDN-Cache-Control": "public, s-maxage=300, stale-while-revalidate=300",
            "Vercel-Cache-Tag": DAILY_CACHE_TAGS.market,
          }
        : explicitMarketParam
          ? dailyCacheHeaders(DAILY_CACHE_TAGS.market)
          : {
              "Cache-Control": "private, no-store, max-age=0",
              "Vercel-Cache-Tag": DAILY_CACHE_TAGS.market,
            };
    return NextResponse.json(payload, { headers });
  } catch (error) {
    console.error("[TRAP_DETECTOR] Failed to load latest trap signals", error);
    return NextResponse.json({ error: "Trap detector is temporarily unavailable." }, { status: 503 });
  }
}
