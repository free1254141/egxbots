import { requireAdmin } from "@/lib/admin-auth";
import { NextRequest, NextResponse } from "next/server";
import { getSupabaseServiceClient } from "@/lib/supabase/route-data";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
export const preferredRegion = "fra1";
export async function GET(req: NextRequest) {
  const auth = await requireAdmin(req);
  if (auth instanceof Response) return auth;
  try {
    const { data, error } = await getSupabaseServiceClient().rpc("trial_growth_funnel", { p_days: 90 });
    if (error || !data?.trialFunnel) throw error || new Error("Missing trial funnel");
    return NextResponse.json({ funnel: data.trialFunnel, scope: data.scope }, { headers: { "Cache-Control": "private, no-store" } });
  } catch {
    return NextResponse.json({ error: "Trial funnel unavailable" }, { status: 503, headers: { "Cache-Control": "private, no-store" } });
  }
}
