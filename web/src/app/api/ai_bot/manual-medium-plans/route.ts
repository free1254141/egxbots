import { NextRequest, NextResponse } from "next/server";
import { getViewerContext } from "@/lib/supabase/viewer-context";
import { getMarketSupabaseServiceClient, resolveRequestMarket } from "@/lib/supabase/route-data";
import { paymentsEnabled } from "@/lib/ai/plan-gate";
import {
  cairoFollowupSession,
  canReadMediumFollowups,
  MANUAL_MEDIUM_PLAN_KEY,
  projectApprovedFollowups,
} from "@/lib/manual-medium-followup";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const preferredRegion = "fra1";

const NO_STORE = { "Cache-Control": "private, no-store, max-age=0", "Vary": "Cookie, Authorization" };

export async function GET(req: NextRequest) {
  const json = (body: object, status = 200) => NextResponse.json(body, { status, headers: NO_STORE });
  try {
    const viewer = await getViewerContext(req);
    if (!viewer.authenticated) return json({ error: "Sign in required" }, 401);
    if (!canReadMediumFollowups(viewer, paymentsEnabled())) return json({ error: "PRO access required" }, 403);
    if (resolveRequestMarket(req) !== "egx") return json({ plans: [] });
    const now = Date.now();
    const session = cairoFollowupSession(now);
    const db = getMarketSupabaseServiceClient("egx", { cacheMarketData: false });
    const result = await db.from("short_swing_checkpoints").select("payload")
      .eq("checkpoint_key", MANUAL_MEDIUM_PLAN_KEY + session).limit(2);
    if (result.error || !Array.isArray(result.data) || result.data.length > 1) {
      return json({ error: "Followups temporarily unavailable" }, 503);
    }
    const plans = result.data.length === 0
      ? []
      : projectApprovedFollowups(result.data[0]?.payload, session, now);
    if (!plans) return json({ error: "Followups temporarily unavailable" }, 503);
    return json({ session, plans });
  } catch {
    return json({ error: "Followups temporarily unavailable" }, 503);
  }
}
