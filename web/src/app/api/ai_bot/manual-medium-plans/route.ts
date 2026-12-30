import { NextRequest, NextResponse } from "next/server";
import { getViewerContext } from "@/lib/supabase/viewer-context";
import { getMarketSupabaseServiceClient, resolveRequestMarket } from "@/lib/supabase/route-data";
import { paymentsEnabled } from "@/lib/ai/plan-gate";
import {
  cairoFollowupSession,
  canReadMediumFollowups,
  MANUAL_MEDIUM_PLAN_KEY,
  projectApprovedFollowups,
  projectExpiredFollowups,
  retainedFollowupSessions,
  EXPIRED_FOLLOWUP_HISTORY_LIMIT,
  type ExpiredMediumFollowup,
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
    if (resolveRequestMarket(req) !== "egx") return json({ plans: [], active: [], history: [], history_truncated: false, expired: [], expired_truncated:false });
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
    // The plan approval stays in its original daily checkpoint even when the
    // activation window expires. Retain the approved reference for 30 Cairo days.
    const expired: ExpiredMediumFollowup[] | null = result.data.length
      ? projectExpiredFollowups(result.data[0]?.payload,session,now) : [];
    if (!expired) return json({error:"Followups temporarily unavailable"},503);
    const priorKeys = retainedFollowupSessions(now).slice(1).map(day=>MANUAL_MEDIUM_PLAN_KEY+day);
    const prior = await db.from("short_swing_checkpoints").select("checkpoint_key,payload")
      .in("checkpoint_key",priorKeys).limit(priorKeys.length+1);
    if (prior.error || !Array.isArray(prior.data) || prior.data.length>priorKeys.length) {
      return json({ error: "Followups temporarily unavailable" }, 503);
    }
    const seenDays = new Set<string>();
    for (const checkpoint of prior.data) {
      const key=checkpoint.checkpoint_key;
      if (!priorKeys.includes(key) || seenDays.has(key)) {
        return json({ error: "Followups temporarily unavailable" }, 503);
      }
      seenDays.add(key);
      const retained=projectExpiredFollowups(checkpoint.payload,key.slice(MANUAL_MEDIUM_PLAN_KEY.length),now);
      // A malformed historical approval is never surfaced as a valid plan.
      if (retained) expired.push(...retained);
    }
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
    const rowIds = (rows as unknown[]).map(watchIdFromActiveRow).filter((id): id is string=>Boolean(id));
    const keys = [...new Set([...rowIds,...expired.map(p=>p.id)].map(id=>MANUAL_MEDIUM_ATTEMPT_KEY+id))];
    // Partition exact attempt keys to keep the REST filter bounded even with 30 historical sessions.
    const groups = Array.from({length:Math.ceil(keys.length/60)},(_,i)=>keys.slice(i*60,(i+1)*60));
    const attempts = await Promise.all(groups.map(group=>db.from("short_swing_checkpoints")
      .select("checkpoint_key,payload").in("checkpoint_key",group).limit(group.length+1)));
    const checkpointByKey = new Map<string,unknown>();
    for (const [i, batch] of attempts.entries()) {
      if (batch.error || !Array.isArray(batch.data) || batch.data.length>groups[i].length) {
        return json({ error: "Followups temporarily unavailable" }, 503);
      }
      for (const row of batch.data) {
        if (!groups[i].includes(row.checkpoint_key) || checkpointByKey.has(row.checkpoint_key)) {
          return json({ error: "Followups temporarily unavailable" }, 503);
        }
        checkpointByKey.set(row.checkpoint_key,row.payload);
      }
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
    // A durable confirmation or any corresponding scan row wins over an
    // expired pending approval, even if its public observation projection failed.
    const knownRows = new Set(rowIds);
    const expiredIds = new Set<string>();
    const currentIds = new Set(plans.map(p=>p.id));
    const sortedExpired = expired.filter(p=>{
      if (expiredIds.has(p.id)) return false;
      expiredIds.add(p.id);
      const attempt=checkpointByKey.get(MANUAL_MEDIUM_ATTEMPT_KEY+p.id) as {status?:unknown}|undefined;
      return !currentIds.has(p.id) && !knownRows.has(p.id) && !seen.has(p.id) && attempt?.status!=="confirmed";
    }).sort((a,b)=>b.session.localeCompare(a.session)||a.symbol.localeCompare(b.symbol));
    const cappedExpired = sortedExpired.slice(0,EXPIRED_FOLLOWUP_HISTORY_LIMIT);
    const exactExpired = validFollowupId(requested) ? sortedExpired.find(p=>p.id===requested) : undefined;
    if (exactExpired && !cappedExpired.some(p=>p.id===exactExpired.id)) cappedExpired.push(exactExpired);
    return json({ session, plans: plans.filter(p=>!seen.has(p.id)), active, history:capped, expired:cappedExpired,
      history_truncated:closedRows.data.length>FOLLOWUP_HISTORY_LIMIT || sortedHistory.length>FOLLOWUP_HISTORY_LIMIT,
      expired_truncated:sortedExpired.length>EXPIRED_FOLLOWUP_HISTORY_LIMIT });
  } catch {
    return json({ error: "Followups temporarily unavailable" }, 503);
  }
}
