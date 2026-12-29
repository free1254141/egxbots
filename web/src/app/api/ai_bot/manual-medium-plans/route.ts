import { NextRequest, NextResponse } from "next/server";
import { getViewerContext } from "@/lib/supabase/viewer-context";
import { getMarketSupabaseServiceClient, resolveRequestMarket } from "@/lib/supabase/route-data";
import { paymentsEnabled } from "@/lib/ai/plan-gate";
import {
  cairoFollowupSession,
  canReadMediumFollowups,
  MANUAL_MEDIUM_PLAN_KEY,
  projectApprovedFollowups,
  validFollowupId,
} from "@/lib/manual-medium-followup";

import { FOLLOWUP_HISTORY_DAYS, FOLLOWUP_HISTORY_LIMIT, isRetainedClosedFollowup, MANUAL_MEDIUM_ATTEMPT_KEY, MANUAL_MEDIUM_MODEL, projectConfirmedMediumFollowup, watchIdFromActiveRow, type ActiveMediumFollowup } from "@/lib/manual-medium-active";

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
    if (resolveRequestMarket(req) !== "egx") return json({ plans: [], active: [], history: [], history_truncated: false });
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
    // An active observation remains visible across trading sessions. Its
    // immutable entry evidence is never replaced by a fresh daily close.
    const fields = "id,batch_id,symbol,exchange,model_name,signal,status,is_public,precision,risk_adjusted_return,entry_price,target_price,stop_loss,exit_price,profit_loss_pct,updated_at,created_at,rich_details,adjustments";
    const eligible = () => db.from("scan_results").select(fields)
      .eq("exchange","EGX").eq("is_public",true).eq("signal","BUY").eq("model_name",MANUAL_MEDIUM_MODEL);
    const [activeRows, closedRows] = await Promise.all([
      eligible().eq("status","open").limit(51),
      eligible().in("status",["win","loss","cancelled"])
        .gte("updated_at", new Date(now-(FOLLOWUP_HISTORY_DAYS+1)*86400000).toISOString())
        .order("updated_at",{ascending:false}).limit(FOLLOWUP_HISTORY_LIMIT+1),
    ]);
    if (activeRows.error || !Array.isArray(activeRows.data) || activeRows.data.length>50 ||
        closedRows.error || !Array.isArray(closedRows.data) || closedRows.data.length>FOLLOWUP_HISTORY_LIMIT+1) {
      return json({ error: "Followups temporarily unavailable" }, 503);
    }
    const rows = [...activeRows.data,...closedRows.data];
    const requested = new URL(req.url).searchParams.get("followup_id");
    // A historical notification still opens the exact retained row even if it
    // lies outside the bounded list. Never select another candidate or bypass
    // the same paid-viewer gate and 30-day retention.
    if (validFollowupId(requested) && !rows.some(row=>watchIdFromActiveRow(row)===requested)) {
      const exact = await db.from("short_swing_checkpoints").select("payload")
        .eq("checkpoint_key",MANUAL_MEDIUM_ATTEMPT_KEY+requested).limit(2);
      if (exact.error || !Array.isArray(exact.data) || exact.data.length>1) return json({error:"Followups temporarily unavailable"},503);
      const claim=exact.data[0]?.payload;
      if (claim?.status==="confirmed" && claim.plan_id===requested && typeof claim.row_id==="string" && /^[1-9][0-9]{0,18}$/.test(claim.row_id)) {
        const single=await eligible().eq("id",claim.row_id).in("status",["win","loss","cancelled"]).limit(2);
        if (single.error || !Array.isArray(single.data) || single.data.length>1) return json({error:"Followups temporarily unavailable"},503);
        if (single.data.length===1 && watchIdFromActiveRow(single.data[0])===requested) rows.push(single.data[0]);
      }
    }
    const keys = [...new Set((rows as unknown[]).map(watchIdFromActiveRow).filter((id): id is string=>Boolean(id))
      .map(id=>MANUAL_MEDIUM_ATTEMPT_KEY+id))];
    const attempts = keys.length ? await db.from("short_swing_checkpoints")
      .select("checkpoint_key,payload").in("checkpoint_key",keys).limit(82) : {data:[],error:null};
    if (attempts.error || !Array.isArray(attempts.data) || attempts.data.length > keys.length) {
      return json({ error: "Followups temporarily unavailable" }, 503);
    }
    const checkpointByKey = new Map<string,unknown>();
    for (const row of attempts.data) {
      if (!keys.includes(row.checkpoint_key) || checkpointByKey.has(row.checkpoint_key)) {
        return json({ error: "Followups temporarily unavailable" }, 503);
      }
      checkpointByKey.set(row.checkpoint_key,row.payload);
    }
    const active: ActiveMediumFollowup[] = [], history: ActiveMediumFollowup[] = [];
    const seen = new Set<string>();
    for (const row of rows) {
      const id=watchIdFromActiveRow(row);
      if (!id) continue;
      const plan=projectConfirmedMediumFollowup(row,checkpointByKey.get(MANUAL_MEDIUM_ATTEMPT_KEY+id),now);
      if (!plan) continue; // incomplete durable proof does not promote it
      if (seen.has(plan.id)) return json({ error: "Followups temporarily unavailable" }, 503);
      seen.add(plan.id);
      if (plan.status==="confirmed") active.push(plan);
      else if (isRetainedClosedFollowup(plan,now)) history.push(plan);
    }
    const sortedHistory=history.sort((a,b)=>String(b.closure?.closed_on ?? b.closure?.recorded_at ?? "").localeCompare(String(a.closure?.closed_on ?? a.closure?.recorded_at ?? "")));
    const selected=validFollowupId(requested) ? sortedHistory.find(p=>p.id===requested) : undefined;
    const capped=sortedHistory.slice(0,FOLLOWUP_HISTORY_LIMIT);
    if (selected && !capped.some(p=>p.id===selected.id)) capped.push(selected);
    return json({ session, plans: plans.filter(p=>!seen.has(p.id)), active, history:capped,
      history_truncated:closedRows.data.length>FOLLOWUP_HISTORY_LIMIT || sortedHistory.length>FOLLOWUP_HISTORY_LIMIT });
  } catch {
    return json({ error: "Followups temporarily unavailable" }, 503);
  }
}
