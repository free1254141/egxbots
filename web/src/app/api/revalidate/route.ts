import { NextRequest, NextResponse } from "next/server";
import { revalidatePath, revalidateTag } from "next/cache";
import { invalidateByTag } from "@vercel/functions";
import { DAILY_CACHE_TAG_VALUES } from "@/lib/cache/daily";
import { refreshMarketQueries } from "@/lib/cache/market-query-cache";
import { indexNowUrlsForTags, submitToIndexNow } from "@/lib/indexnow";

export const runtime = "nodejs";
export const maxDuration = 300;

export async function POST(req: NextRequest) {
  return handleRevalidate(req);
}

export async function GET(req: NextRequest) {
  return handleRevalidate(req);
}

async function handleRevalidate(req: NextRequest) {
  const { searchParams } = new URL(req.url);
  const secret = searchParams.get("secret");
  const authHeader = req.headers.get("authorization");
  const adminKeyHeader = req.headers.get("x-admin-key");

  const validSecret =
    process.env.REVALIDATE_SECRET ||
    process.env.ADMIN_SECRET_KEY ||
    process.env.CRON_SECRET;

  // Bearer is the canonical credential (HF cache_invalidation sends it);
  // x-admin-key carries the same secret so the Vercel Firewall bypass rule
  // for Bot Protection can match path + header. No credential => 401.
  const isAuthorized =
    Boolean(validSecret) &&
    (secret === validSecret ||
      authHeader === `Bearer ${validSecret}` ||
      adminKeyHeader === validSecret);

  if (!isAuthorized) {
    return NextResponse.json(
      { error: "Unauthorized: Invalid or missing secret token" },
      { status: 401 }
    );
  }

  const body = req.method === "POST"
    ? await req.json().catch(() => ({} as Record<string, unknown>))
    : {};
  const path = searchParams.get("path") || (typeof body.path === "string" ? body.path : null);
  const requestedTags = [
    ...searchParams.getAll("tag"),
    ...(Array.isArray(body.tags) ? body.tags.filter((tag: unknown): tag is string => typeof tag === "string") : []),
    ...(typeof body.tag === "string" ? [body.tag] : []),
  ];
  const tags = [...new Set(requestedTags.map((tag) => tag.trim()).filter(Boolean))];
  const revalidated: string[] = [];
  const cdnInvalidated: string[] = [];

  try {
    if (tags.some(tag => !DAILY_CACHE_TAG_VALUES.includes(tag as any))) {
      return NextResponse.json({ error: "Unknown daily cache tag" }, { status: 400 });
    }
    // HF owns the canonical market caches; only invoke the expensive Vercel KV
    // mass-refill if explicitly requested (?refresh_kv=true or body.refresh_kv=true).
    const refreshTags = tags.length ? tags : DAILY_CACHE_TAG_VALUES;
    const eventId = typeof body.event_id === "string" ? body.event_id : new Date().toISOString();
    if (eventId.length > 100 || !Number.isFinite(Date.parse(eventId))) {
      return NextResponse.json({ error: "Invalid event_id" }, { status: 400 });
    }
    const forceKvRefresh =
      searchParams.get("refresh_kv") === "true" || body.refresh_kv === true;
    const marketCache = forceKvRefresh
      ? await refreshMarketQueries(refreshTags, eventId)
      : { skipped: true, reason: "Offloaded to HF backend" };
    if (tags.length > 0) {
      for (const tag of tags) {
        revalidateTag(tag);
        revalidated.push(`tag:${tag}`);
        if (tag === "daily-disclosures") {
          revalidatePath("/disclosures");
          revalidated.push("/disclosures");
        }
        if (tag === "daily-public-reports") {
          // A report page first requested before its report was stored caches
          // the 404 under ISR; tag invalidation alone does not clear that
          // page entry, so purge the report routes explicitly (2026-12-31
          // /reports/2026-12-31/market stayed 404 after the report was ready).
          revalidatePath("/reports");
          revalidatePath("/reports/[date]/[kind]", "page");
          revalidated.push("/reports", "/reports/[date]/[kind]");
        }
      }
      await invalidateByTag(tags);
      cdnInvalidated.push(...tags);

      // Tell IndexNow (Bing and friends) that these pages just changed, so they
      // are recrawled instead of sitting in "discovered - not indexed".
      const indexNowUrls = indexNowUrlsForTags(tags);
      if (indexNowUrls.length) {
        await submitToIndexNow(indexNowUrls);
      }
    }

    if (path) {
      if (path === "all" || path === "*") {
        revalidatePath("/", "layout");
        revalidated.push("all-layout");
      } else {
        revalidatePath(path);
        revalidated.push(path);
      }
    } else if (tags.length === 0) {
      // Targeted purge: refresh dynamic disclosures without touching pure-static pages
      revalidatePath("/disclosures");
      revalidated.push("disclosures");
      await invalidateByTag(DAILY_CACHE_TAG_VALUES);
      cdnInvalidated.push(...DAILY_CACHE_TAG_VALUES);
    }

    return NextResponse.json({
      ok: true,
      message: "Cache successfully revalidated",
      revalidated,
      cdn_invalidated: cdnInvalidated,
      market_cache: marketCache,
      timestamp: new Date().toISOString(),
    });
  } catch (err: any) {
    console.error("[REVALIDATE] Error occurred during cache revalidation:", err);
    return NextResponse.json(
      { error: "Revalidation failed", details: err?.message || String(err) },
      { status: 500 }
    );
  }
}
