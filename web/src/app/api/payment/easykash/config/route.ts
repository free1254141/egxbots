import { NextRequest, NextResponse } from "next/server";
import { withFoundersOffer } from "@/lib/founders-offer";
import { createSupabaseServerClient } from "@/lib/supabase/server";

export const runtime = "nodejs";
// Payment config includes Founders Offer pricing from Supabase RPC — changes
// are infrequent, so we allow the Edge CDN to cache for 5 minutes and serve
// stale while revalidating for up to 1 hour. This eliminates repeated cold
// serverless wakeups on every page-load from different users.
export const preferredRegion = "fra1"; // Prevent multi-region cold starts
const BACKEND_URL = (process.env.PYTHON_BACKEND_URL || process.env.TRADING_SIGNALS_API_URL || "http://127.0.0.1:8000").replace(/\/$/, "");

// Signed-in responses include user-specific grandfathered/eligibility pricing,
// so keep this authenticated endpoint strictly private and uncached.
// Anonymous visitors use /api/payment/public-config which is Edge CDN cached.
const PAYMENT_CONFIG_HEADERS = {
  "Cache-Control": "private, no-store, max-age=0",
};

export async function GET(req: NextRequest) {
  const requireAuth = req.nextUrl.searchParams.get("require_auth") === "1";
  try {
    let authHeader = req.headers.get("Authorization") || "";
    if (requireAuth && !authHeader) {
      return NextResponse.json({ detail: "Unauthorized" }, { status: 401, headers: PAYMENT_CONFIG_HEADERS });
    }

    if (!authHeader) {
      try {
        const auth = await createSupabaseServerClient(req);
        const { data: { session } } = await auth.auth.getSession();
        if (session?.access_token) {
          authHeader = `Bearer ${session.access_token}`;
        }
      } catch {}
    }

    // HF exposes the strict authenticated handler under /api. The legacy
    // unprefixed payment handler does not enforce require_auth; keep it only
    // for callers that have not opted in to the strict contract.
    const backendUrl = requireAuth
      ? new URL("/api/payment/easykash/config?require_auth=1", BACKEND_URL).toString()
      : `${BACKEND_URL}/payment/easykash/config`;

    const headers: Record<string, string> = {};
    if (authHeader) headers["Authorization"] = authHeader;
    const expectedOwner = req.headers.get("X-EGXBOTS-Config-Owner");
    if (requireAuth && expectedOwner) headers["X-EGXBOTS-Config-Owner"] = expectedOwner;

    const response = await fetch(backendUrl, {
      headers,
      cache: "no-store",
    });
    const config = await response.json().catch(() => ({ enabled: false }));
    const finalConfig = response.ok ? await withFoundersOffer(config) : config;

    return NextResponse.json(finalConfig, {
      status: response.status,
      headers: PAYMENT_CONFIG_HEADERS,
    });
  } catch {
    return NextResponse.json({ enabled: false, mode: "disabled", provider: "easykash" }, { status: 503, ...(requireAuth ? { headers: PAYMENT_CONFIG_HEADERS } : {}) });
  }
}
