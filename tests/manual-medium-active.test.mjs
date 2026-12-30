import {registerHooks} from "node:module";
import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
registerHooks({resolve(specifier,context,next){
  if (specifier.startsWith("./") && !specifier.includes(".ts")) {
    try {return next(specifier,context)} catch(err){if(err.code==="ERR_MODULE_NOT_FOUND")return next(specifier+".ts",context);throw err;}
  }
  return next(specifier,context);
}});
const {projectConfirmedMediumFollowup,parseObservedFollowup,isManualMediumRow,watchIdFromActiveRow}=await import("../web/src/lib/manual-medium-active.ts");
const {calculateComparisonMetric}=await import("../web/src/lib/systems-comparison.ts");
const {followupHref}=await import("../web/src/lib/manual-medium-followup.ts");
const plan="ddea772a-d6dc-46c8-985d-9181dcbf9572";
const approval="a2ce772a-d6dc-46c8-985d-9181dcbf9572";
const batch="ac2de454-86f2-4f13-a353-3c19c8c91c2c";
const now=Date.parse("2026-12-29T10:20:00+02:00");
function fixture(){
  const receipt={source:"tradingview_quote_cache",version:"manual_medium_delayed_observation_v1",update_mode:"delayed_streaming_900",quote_delay_seconds:900,symbol:"QAABC",exchange:"EGX",price:"102.00",as_of:"2026-12-29T10:04:00+02:00",recorded_at:"2026-12-29T10:19:00+02:00",volume:"42000",execution:"observed_price_not_broker_fill"};
  const row={id:172,batch_id:batch,model_name:"manual_reviewed",exchange:"EGX",symbol:"QAABC",signal:"BUY",is_public:true,precision:null,risk_adjusted_return:null,status:"open",entry_price:102,target_price:117,stop_loss:96,rich_details:{recommendation_source:{kind:"manual",version:"manual_medium_v1",decision_id:approval,watch_plan_id:plan,activation_mode:"approved_numeric_intraday_rules",technical_conditions_confirmed:true,approved_at:"2026-12-29T07:00:00+02:00"},entry_snapshot:{entry_price:102,target_price:117,stop_loss:96,price_date:"2026-12-29",quote_receipt:receipt,reason_ar:"متابعة مع سيولة مؤكدة",conditions_ar:["تحقق من تحسن السيولة"],entry_trigger:101,entry_ceiling:103,reference_close:100,reference_session:"2026-12-28",internal:"NO LEAK"}}};
  const cp={status:"confirmed",plan_id:plan,batch_id:batch,row_id:"172",quote_receipt:structuredClone(receipt),proposed:structuredClone(row),_version:approval};
  return {row,cp};
}
test("strict exact confirmation projects observed price and no source metadata or fill",()=>{
 const {row,cp}=fixture();
 const result=projectConfirmedMediumFollowup(row,cp,now);
 assert.equal(result.status,"confirmed");
 assert.equal(result.id,plan);
 assert.equal(watchIdFromActiveRow(row),plan);
 assert.equal(result.observed_price,102);
 assert.equal(result.quote_delay_seconds,900);
 assert.equal(result.execution,"observed_price_not_broker_fill");
 assert.equal(followupHref(result.id),"/?market=egx&followup_id="+plan+"#medium-followups");
 assert.equal(parseObservedFollowup(result,now)?.id,plan);
 const display=JSON.stringify(result);
 for(const secret of ["NO LEAK","precision","decision_id","rich_details","approval_id",approval,batch,"proposed"])assert.equal(display.includes(secret),false,secret);
});
test("later confirmed open rows remain visible; trailing stop changes without altering immutable snapshot",()=>{
 const {row,cp}=fixture();row.stop_loss=106;
 const record=projectConfirmedMediumFollowup(row,cp,Date.parse("2027-01-03T10:00:00+02:00"));
 assert.equal(record.stop_loss,106);assert.equal(record.observed_price,102);assert.equal(record.status,"confirmed");
 row.status="loss";
 assert.equal(projectConfirmedMediumFollowup(row,cp,now).status,"closed");
});
test("wrong/missing row and mismatched durable attempt reject",()=>{
 for(const change of [
  (r,c)=>c.status="attempt_claimed",(r,c)=>c.row_id="999",(r,c)=>c.batch_id=approval,
  (r,c)=>r.precision=0,(r,c)=>r.risk_adjusted_return=0,(r,c)=>r.exchange="TADAWUL",
  (r,c)=>r.signal="HOLD",(r,c)=>r.is_public=false,(r,c)=>r.model_name="KING",
  (r,c)=>r.rich_details.recommendation_source.watch_plan_id=approval,
  (r,c)=>r.rich_details.entry_snapshot.entry_price=101,
  (r,c)=>c.quote_receipt.price="100",(r,c)=>c.proposed.rich_details.entry_snapshot.reason_ar="غير مطابق",
  (r,c)=>r.entry_price=101,
 ]){const {row,cp}=fixture();change(row,cp);assert.equal(projectConfirmedMediumFollowup(row,cp,now),null,String(change));}
});
test("receipt timing and provenance fail closed even when checkpoint and row match",()=>{
 for(const override of [
  {quote_delay_seconds:0},{execution:"broker_fill"},{as_of:"2026-12-29T10:18:00+02:00"},
  {recorded_at:"2026-12-29T10:21:00+02:00"},{source:"guessed"},
  {as_of:"2026-12-28T10:04:00+02:00"},{volume:"0"},{price:"999"}
 ]) {
   const {row,cp}=fixture();
   const r=row.rich_details.entry_snapshot.quote_receipt;
   Object.assign(r,override);cp.quote_receipt=structuredClone(r);cp.proposed.rich_details.entry_snapshot=structuredClone(row.rich_details.entry_snapshot);
   assert.equal(projectConfirmedMediumFollowup(row,cp,now),null,JSON.stringify(override));
 }
});
test("manual active and closed records are never model KPI denominator",()=>{
 const auto={id:1,symbol:"AUTO",is_public:true,status:"win",profit_loss_pct:2,updated_at:"2026-12-29T10:00:00Z"};
 const manual={...fixture().row,status:"win",profit_loss_pct:80,updated_at:"2026-12-29T10:00:00Z"};
 assert(isManualMediumRow(manual)); assert(!isManualMediumRow(auto));
 const result=calculateComparisonMetric([auto,manual],"medium","full_year","ready",false);
 const baseline=calculateComparisonMetric([auto],"medium","full_year","ready",false);
 assert.deepEqual(result,baseline);
 const onlyManual=calculateComparisonMetric([manual],"medium","full_year","ready",false);
 assert.equal(onlyManual.tradeCount,0);
});
test("private API preserves PRO gate and excludes manual rows before scoring",()=>{
 const route=readFileSync(new URL("../web/src/app/api/ai_bot/manual-medium-plans/route.ts",import.meta.url),"utf8");
 const model=readFileSync(new URL("../web/src/app/api/ai_bot/recommendations/route.ts",import.meta.url),"utf8");
 const ui=readFileSync(new URL("../web/src/components/ManualMediumFollowups.tsx",import.meta.url),"utf8");
 assert(route.indexOf("if (!canReadMediumFollowups")<route.indexOf('.from("scan_results")'));
 assert(route.includes('knownRows.has(p.id)||seen.has(p.id)'));
 assert(route.includes('projectConfirmedMediumFollowup(row,checkpointByKey'));
 assert(model.indexOf(".filter((row: any) => !isManualMediumRow(row))")<model.indexOf("const locked ="));
 assert(ui.includes("بيانات متأخرة 15 دقيقة، ليست تنفيذًا فعليًا"));
 assert(ui.includes("plans.find(p => p.id === selectedId)"));
 assert(ui.includes("300_000"));
 assert(!ui.includes("}, 60_000)"));
 assert(ui.includes('p.status==="confirmed" || (p.status==="pending"'));
});

test("actual sibling backend staged and published synthetic contract is accepted by the Web projection",()=>{
 const f=JSON.parse(readFileSync(new URL("./fixtures/manual-medium-confirmed-synthetic.json",import.meta.url),"utf8"));
 const row=f.scan_rows[0], cp=f.attempt;
 const now=Date.parse(cp.quote_receipt.recorded_at)+20_000;
 const result=projectConfirmedMediumFollowup(row,cp,now);
 assert.equal(result.id,f.plan.id);
 assert.equal(result.observed_price,Number(cp.quote_receipt.price));
 assert.equal(result.status,"confirmed");
 assert.equal(parseObservedFollowup(result,now).observed_as_of,cp.quote_receipt.as_of);
 assert.equal(followupHref(result.id),"/?market=egx&followup_id="+f.plan.id+"#medium-followups");
 assert(isManualMediumRow(result));
 assert(isManualMediumRow(row));
});

function rebaseFixture() {
  const f=fixture(), {row}=f;
  row.entry_price=51;row.target_price=58.5;row.stop_loss=48;
  row.adjustments=[{type:"corporate_action_rebase",old_entry:102,new_entry:51,old_target:117,new_target:58.5,old_stop:96,new_stop:48,rebase_factor:.5,effective_after:"2026-12-30",confirmed:true}];
  row.rich_details.evaluation={rebased:true,rebase_factor:.5,last_evaluated_date:"2026-12-30",original_barriers:{entry_price:102,target_price:117,stop_loss:96}};
  return f;
}
const later=Date.parse("2026-12-31T15:00:00+02:00");
test("a confirmed split preserves original observation but displays adjusted current basis and barriers",()=>{
 const {row,cp}=rebaseFixture();
 const result=projectConfirmedMediumFollowup(row,cp,later);
 assert.equal(result.observed_price,102);assert.equal(result.current_entry_basis,51);
 assert.equal(result.basis_adjusted,true);assert.equal(result.target_price,58.5);assert.equal(result.stop_loss,48);
 assert.equal(parseObservedFollowup(result,later).basis_adjusted,true);
 assert.equal(result.execution,"observed_price_not_broker_fill");
});
test("multi-event split chain uses ordered exact transition and the evaluator's last run factor",()=>{
 const {row,cp}=rebaseFixture();
 row.adjustments.push({type:"corporate_action_rebase",old_entry:51,new_entry:102,old_target:58.5,new_target:117,old_stop:49,new_stop:98,rebase_factor:2,effective_after:"2026-12-31",confirmed:true});
 row.entry_price=102;row.target_price=117;row.stop_loss=98;
 row.rich_details.evaluation.last_evaluated_date="2026-12-31";
 row.rich_details.evaluation.rebase_factor=2;
 const result=projectConfirmedMediumFollowup(row,cp,later);
 assert.equal(result.basis_adjusted,true);
 assert.equal(result.current_entry_basis,102);
});
test("arbitrarily revised or unconfirmed split basis, duplicate and future dates fail closed",()=>{
 for(const change of [
   r=>r.entry_price=51.01, r=>r.adjustments[0].confirmed=false,r=>r.adjustments[0].old_entry=101,
   r=>r.adjustments[0].new_entry=51.1,r=>r.adjustments[0].new_target=60,
   r=>r.adjustments[0].effective_after="2027-01-01",r=>r.adjustments[0].effective_after="2026-12-29",
   r=>r.adjustments[0].action_date="2026-12-31",r=>r.adjustments.push(r.adjustments[0]),
   r=>r.rich_details.evaluation.original_barriers.entry_price=100,
   r=>r.rich_details.evaluation.rebase_factor=.4,
   r=>r.rich_details.evaluation.rebased=false,
   r=>r.rich_details.evaluation.verified_corporate_action={date:"2026-12-30",factor:.6,confirmed:true,executed:true,source:"fixture"},
 ]) {
   const {row,cp}=rebaseFixture();change(row);
   assert.equal(projectConfirmedMediumFollowup(row,cp,later),null,String(change));
 }
});

function nextDayClosed() {
  const f=fixture(), {row}=f;
  Object.assign(row,{status:"win",exit_price:117,profit_loss_pct:14.7059,updated_at:"2026-12-30T14:45:00+02:00",created_at:"2026-12-29T10:19:10+02:00"});
  row.rich_details.evaluation={closed_on:"2026-12-30",last_evaluated_date:"2026-12-30",exit_reason:"target_hit",signal_reference:{ok:true,reason:"confirmed_delayed_observed_price_not_fill",price_date:"2026-12-29",observed_price:102,close:null}};
  return f;
}
test("next-day closed followup remains accessible under exact retained watch ID, with modeled reference return",async()=>{
 const {row,cp}=nextDayClosed();
 const now=Date.parse("2027-01-03T10:00:00+02:00");
 const result=projectConfirmedMediumFollowup(row,cp,now);
 assert.equal(result.status,"closed");assert.equal(result.id,plan);
 assert.equal(result.closure.closed_on,"2026-12-30");
 assert.equal(result.closure.basis,"modeled_daily_reference");
 assert.equal(result.closure.exit_price,117);
 assert.equal(result.closure.return_pct,14.7059);
 assert.equal(result.closure.reason,"target_hit");
 assert.equal(parseObservedFollowup(result,now)?.id,plan);
 const {isRetainedClosedFollowup}=await import("../web/src/lib/manual-medium-active.ts");
 assert(isRetainedClosedFollowup(result,now));
 assert(isRetainedClosedFollowup(result,Date.parse("2027-01-28T23:59:59+02:00")));
 assert(!isRetainedClosedFollowup(result,Date.parse("2027-01-29T00:00:00+02:00")));
});
test("unknown exit evidence and technical cancellation never manufacture a numeric return or close price",()=>{
 for(const change of [
   r=>r.exit_price=null,r=>r.profit_loss_pct=80,r=>r.rich_details.evaluation.closed_on="2027-01-01",
   r=>r.rich_details.evaluation.exit_reason="invented",r=>r.rich_details.evaluation.signal_reference.observed_price=101,r=>r.rich_details.evaluation.last_evaluated_date="2026-12-29",
 ]) {
   const {row,cp}=nextDayClosed();change(row);
   const result=projectConfirmedMediumFollowup(row,cp,Date.parse("2027-01-03T10:00:00+02:00"));
   assert.equal(result.closure.basis,"unverified");assert.equal(result.closure.exit_price,null);assert.equal(result.closure.return_pct,null);
 }
 const {row,cp}=nextDayClosed();
 row.status="cancelled";row.exit_price=null;row.profit_loss_pct=0;
 row.rich_details.evaluation.exit_reason="corporate_action_adjustment";
 const result=projectConfirmedMediumFollowup(row,cp,Date.parse("2027-01-03T10:00:00+02:00"));
 assert.equal(result.closure.basis,"technical_cancellation");assert.equal(result.closure.exit_price,null);assert.equal(result.closure.return_pct,null);
});
test("confirmed rebase closes using adjusted basis (not the original observed quote) with no fill claim",()=>{
 const {row,cp}=rebaseFixture();
 row.status="win";row.exit_price=58.5;row.profit_loss_pct=14.7059;
 row.updated_at="2026-12-30T14:45:00+02:00";
 Object.assign(row.rich_details.evaluation,{closed_on:"2026-12-30",exit_reason:"target_hit",signal_reference:{ok:true,reason:"confirmed_delayed_observed_price_not_fill",price_date:"2026-12-29",observed_price:102,close:null}});
 const result=projectConfirmedMediumFollowup(row,cp,later);
 assert.equal(result.observed_price,102);assert.equal(result.current_entry_basis,51);
 assert.equal(result.closure.exit_price,58.5);assert.equal(result.closure.return_pct,14.7059);assert.equal(result.closure.basis,"modeled_daily_reference");
});
test("same-day closure must be subsequent verified delayed observation, not pre-publication high/low",()=>{
 const {row,cp}=fixture();
 Object.assign(row,{status:"loss",exit_price:95,profit_loss_pct:-6.8627,created_at:"2026-12-29T10:19:10+02:00",updated_at:"2026-12-29T11:00:00+02:00"});
 const proof={...row.rich_details.entry_snapshot.quote_receipt,price:"95",as_of:"2026-12-29T10:40:00+02:00",recorded_at:"2026-12-29T10:55:00+02:00"};
 row.rich_details.evaluation={closed_on:"2026-12-29",exit_reason:"observed_stop_hit",execution:"observed_exit_price_not_broker_fill",exit_evidence:proof};
 const now=Date.parse("2026-12-29T11:01:00+02:00");
 assert.equal(projectConfirmedMediumFollowup(row,cp,now).closure.basis,"provider_delayed_point");
 proof.as_of="2026-12-29T10:15:00+02:00";proof.recorded_at="2026-12-29T10:30:00+02:00";
 assert.equal(projectConfirmedMediumFollowup(row,cp,now).closure.basis,"unverified");
});
test("bounded separate terminal history and exact retained historical deep link remain behind same PRO gate",()=>{
 const route=readFileSync(new URL("../web/src/app/api/ai_bot/manual-medium-plans/route.ts",import.meta.url),"utf8");
 const ui=readFileSync(new URL("../web/src/components/ManualMediumFollowups.tsx",import.meta.url),"utf8");
 assert(route.includes('eligible().eq("status","open").limit(51)'));
 assert(route.includes('.in("status",["win","loss","cancelled"])'));
 assert(route.includes('.gte("updated_at"'));
 assert(route.includes('isRetainedClosedFollowup(plan,now)'));
 assert(route.includes('MANUAL_MEDIUM_ATTEMPT_KEY+requested'));
 assert(route.includes('eligible().eq("id",claim.row_id)'));
 assert(route.indexOf("if (!canReadMediumFollowups")<route.indexOf('MANUAL_MEDIUM_ATTEMPT_KEY+requested'));
 assert(ui.includes('سجل المتابعات المغلقة'));
 assert(ui.includes('نتيجة قيد التحقق'));
 assert(ui.includes('query.set("followup_id",linked)'));
});

test("actual private Next route contract: later closed records capped, exact older link available, free sees nothing",async()=>{
 const routeMocks={
   "next/server":'export class NextRequest{}; export class NextResponse {static json(v,o){return Response.json(v,o)}}',
   "@/lib/supabase/viewer-context":'export async function getViewerContext(req){return {authenticated:true,pro:req.headers.get("x-pro")==="1",userId:"synthetic"}}',
   "@/lib/supabase/route-data":'export function resolveRequestMarket(req){return new URL(req.url).searchParams.get("market")};export function getMarketSupabaseServiceClient(){return globalThis.followupHistoryDB}',
   "@/lib/ai/plan-gate":'export function paymentsEnabled(){return true}',
 };
 const historyHooks=registerHooks({resolve(specifier,context,next){
   if(routeMocks[specifier])return {url:"data:text/javascript,"+encodeURIComponent(routeMocks[specifier]),shortCircuit:true};
   if(specifier.startsWith("@/lib/"))return next(new URL("../web/src/lib/"+specifier.slice(6)+".ts",import.meta.url).href,context);
   return next(specifier,context);
 }});
 const {GET}=await import("../web/src/app/api/ai_bot/manual-medium-plans/route.ts?fixture");
 const oldDateNow=Date.now;
 Date.now=()=>Date.parse("2027-01-03T10:00:00+02:00");
 try {
   const dbRows=[], checkpoints=[];
   for(let i=1;i<=35;i++){
     const {row,cp}=nextDayClosed();
     const id="11111111-aaaa-4222-8333-"+String(i).padStart(12,"0");
     const bid="22222222-bbbb-4333-8444-"+String(i).padStart(12,"0");
     row.id=i;row.batch_id=bid;row.rich_details.recommendation_source.watch_plan_id=id;
     row.updated_at="2026-12-30T14:"+String(i).padStart(2,"0")+":00+02:00";
     cp.batch_id=bid;cp.row_id=String(i);cp.plan_id=id;
     cp.proposed.batch_id=bid;cp.proposed.rich_details.recommendation_source.watch_plan_id=id;cp.proposed.id=i;
     dbRows.push(row);checkpoints.push({checkpoint_key:"manual_medium_intraday_attempt_v1:"+id,payload:cp});
   }
   // Entry occurred much earlier than the close; the query is by updated_at,
   // never by creation time or entry session.
   const open=fixture();open.row.id=900;open.cp.row_id="900";
   dbRows.push(open.row);checkpoints.push({checkpoint_key:"manual_medium_intraday_attempt_v1:"+plan,payload:open.cp});
   // Seven previous approved sessions with five plans apiece. Preserve exact IDs
   // beyond the 30 item display limit, without turning plans into observations.
   const expiredIds=[];
   for(let d=0;d<7;d++){
     const day=new Date(Date.parse("2027-01-02")-d*86400000).toISOString().slice(0,10);
     const reference=new Date(Date.parse(day)-86400000).toISOString().slice(0,10);
     const plans=[];
     for(let i=0;i<5;i++){
       const eid="33333333-aaaa-4222-8333-"+String(d*5+i).padStart(12,"0");
       expiredIds.push(eid);
       plans.push({id:eid,symbol:"QA"+String(i),exchange:"EGX",kind:"manual_conditional_plan",status:"pending",session:day,reference_session:reference,reference_close:100,entry_trigger:101,entry_ceiling:103,target_price:117,stop_loss:96,reason_ar:"متابعة مع سيولة مؤكدة",needs_confirmation:true,source:"manual",expires_at:day+"T20:00:00+02:00",conditions_ar:["تحقق من تحسن السيولة"],resistance_levels:[],potential_pct_at_ceiling:13.5922});
     }
     checkpoints.push({checkpoint_key:"manual_medium_plan_day_v1:"+day,payload:{schema_version:"manual_medium_plan_v1",status:"approved_pending",session:day,approval_ref:approval,_version:batch,display_from:day+"T07:00:00+02:00",expires_at:day+"T20:00:00+02:00",plans}});
   }
   // A confirmed attempt with unavailable public observation must not show as
   // an expired no-confirmed-entry card.
   checkpoints.push({checkpoint_key:"manual_medium_intraday_attempt_v1:"+expiredIds[1],payload:{status:"confirmed",plan_id:expiredIds[1],row_id:"9999"}});
   let readCount=0;
   globalThis.followupHistoryDB={from(table){
     readCount++;
     let rows=[...(table==="scan_results"?dbRows:checkpoints)],cap=Infinity;
     const q={select(){return q;},eq(k,v){rows=rows.filter(r=>String(r[k])===String(v));return q;},
       in(k,v){rows=rows.filter(r=>v.includes(r[k]));return q;},
       gte(k,v){rows=rows.filter(r=>Date.parse(r[k])>=Date.parse(v));return q;},
       order(k,o){rows.sort((a,b)=>o.ascending?String(a[k]).localeCompare(String(b[k])):String(b[k]).localeCompare(String(a[k])));return q;},
       limit(n){cap=n;return q;},then(resolve){return Promise.resolve({data:structuredClone(rows.slice(0,cap)),error:null}).then(resolve);}};
     return q;
   }};
   const req=(paid,id)=>new Request("https://fixture.invalid/api/ai_bot/manual-medium-plans?market=egx"+(id?"&followup_id="+id:""),{headers:{"x-pro":paid?"1":"0"}});
   const denied=await GET(req(false));assert.equal(denied.status,403);assert.equal(readCount,0);
   const res=await GET(req(true));assert.equal(res.status,200);
   const body=await res.json();
   assert.equal(body.active.length,1);assert.equal(body.history.length,30);assert.equal(body.history_truncated,true);
   assert.equal(body.expired.length,30);assert.equal(body.expired_truncated,false);
   assert.equal(body.plans.length,4);
   assert(body.plans.every(p=>p.status==="pending"&&p.monitoring===true&&p.session==="2027-01-02"));
   assert(body.expired.every(p=>p.status==="expired"&&!p.needs_confirmation&&p.observed_price===undefined));
   assert(!body.expired.some(p=>p.id===expiredIds[1]));
   const oldestExpired=expiredIds.at(-1);
   const historical=await (await GET(req(true,oldestExpired))).json();
   assert.equal(historical.expired.length,30);
   assert.equal(historical.expired.find(p=>p.id===oldestExpired).session,"2026-12-27");
   // A durable review on an original session remains visible, while a
   // pre-entry terminal receipt moves just that plan to historical records.
   checkpoints.push({checkpoint_key:"manual_medium_watch_lifecycle_v1:"+expiredIds[0],
     payload:{status:"watching",plan_id:expiredIds[0],symbol:"QA0",session:"2027-01-03",checked_at:"2027-01-03T09:50:00+02:00",
       quote:{symbol:"QA0",exchange:"EGX",session:"2027-01-03",price:"102"}}});
   checkpoints.push({checkpoint_key:"manual_medium_watch_lifecycle_v1:"+expiredIds[2],
     payload:{status:"ended",plan_id:expiredIds[2],symbol:"QA2",session:"2027-01-03",reason:"stop_before_entry",checked_at:"2027-01-03T09:50:00+02:00",
       quote:{symbol:"QA2",exchange:"EGX",session:"2027-01-03",price:"95"}}});
   const transitioned=await (await GET(req(true))).json();
   assert.equal(transitioned.plans.length,3);
   assert.equal(transitioned.plans.find(p=>p.id===expiredIds[0]).monitoring_review.inside_range,true);
   assert.equal(transitioned.expired.find(p=>p.id===expiredIds[2]).watch_end_reason,"stop_before_entry");
   assert(!transitioned.plans.some(p=>p.id===expiredIds[2]));
   const n=readCount;
   const otherMarket=await GET(new Request("https://fixture.invalid/api/ai_bot/manual-medium-plans?market=tasi",{headers:{"x-pro":"1"}}));
   assert.equal(readCount,n);assert.deepEqual((await otherMarket.json()).expired,[]);

   const oldest=checkpoints[0].payload.plan_id;
   assert(!body.history.some(p=>p.id===oldest));
   const exact=await GET(req(true,oldest));assert.equal(exact.status,200);
   const selected=await exact.json();
   assert.equal(selected.history.length,31);
   assert.equal(selected.history.find(p=>p.id===oldest).closure.exit_price,117);
   assert.equal(selected.active.length,1);
   assert.equal(res.headers.get("cache-control"),"private, no-store, max-age=0");
   // Original watch approved over seven months ago survives because the
   // durable index references the immutable approval, not a recent-date scan.
   checkpoints.push({checkpoint_key:"manual_medium_watch_index_v1",payload:{
      schema_version:"manual_medium_watch_index_v1",sessions:["2027-01-02"]}});
   Date.now=()=>Date.parse("2027-08-05T10:00:00+03:00");
   const long=await (await GET(req(true))).json();
   assert.equal(long.plans.length,3);
   assert(long.plans.every(p=>p.monitoring===true&&p.session==="2027-01-02"));
   assert.equal(long.expired.length,0);

 } finally {Date.now=oldDateNow;delete globalThis.followupHistoryDB;historyHooks.deregister();}
});

test("actual sibling daily evaluator persisted later-day synthetic close is accepted with its exact original claim",async()=>{
 const f=JSON.parse(readFileSync(new URL("./fixtures/manual-medium-actual-later-closed-synthetic.json",import.meta.url),"utf8"));
 const now=Date.parse(f.nowCairo);
 const p=projectConfirmedMediumFollowup(f.row,f.attempt,now);
 assert.equal(p?.status,"closed");assert.equal(p.id,f.attempt.plan_id);
 assert.equal(p.closure.basis,"modeled_daily_reference");
 assert.equal(p.closure.closed_on,f.row.rich_details.evaluation.closed_on);
 assert.equal(p.closure.exit_price,f.row.exit_price);
 assert.equal(p.closure.return_pct,f.row.profit_loss_pct);
 assert.equal(p.closure.reason,"stop_hit");
 const {isRetainedClosedFollowup}=await import("../web/src/lib/manual-medium-active.ts");
 assert(isRetainedClosedFollowup(p,now));
 assert.equal(followupHref(p.id),"/?market=egx&followup_id="+p.id+"#medium-followups");
});

test("a later-session actual stop quote preserves exact reference, never a broker fill",()=>{
 const {row,cp}=fixture();
 row.created_at="2026-12-29T08:19:30";
 row.updated_at="2026-12-30T08:21:30";
 row.stop_loss=101; row.exit_price=100; row.status="loss";
 row.profit_loss_pct=-1.9608;
 const exitDay="2026-12-30";
 const laterNow=Date.parse("2026-12-30T10:23:00+02:00");
 row.rich_details.evaluation={
  closed_on:exitDay,exit_reason:"observed_stop_hit",execution:"observed_exit_price_not_broker_fill",
  live_management_policy:"egx_public_medium_stop_only_v1",last_evaluated_date:"2026-12-29",
  prior_stop_basis:{session:"2026-12-29",stop_loss:101,version_at:"2026-12-29T13:00:00+00:00"},
  exit_evidence:{...structuredClone(cp.quote_receipt),price:"100",as_of:"2026-12-30T10:06:00+02:00",
    recorded_at:"2026-12-30T10:21:00+02:00"},
 };
 const result=projectConfirmedMediumFollowup(row,cp,laterNow);
 assert.equal(result.closure.basis,"provider_delayed_point");
 assert.equal(result.closure.exit_price,100);
 assert.equal(result.closure.reason,"observed_stop_hit");
 assert.equal(parseObservedFollowup(result,laterNow).closure.exit_price,100);
 for(const bad of [
  ev=>{ev.prior_stop_basis.stop_loss=99},
  ev=>{ev.prior_stop_basis.version_at="2026-12-30T10:07:00+02:00"},
  ev=>{ev.exit_evidence.as_of="2026-12-29T10:06:00+02:00"},
  ev=>{ev.exit_evidence.symbol="NOTQA"},
  ev=>{ev.exit_evidence.price="101"},
 ]){
  const clone=structuredClone(row);
  bad(clone.rich_details.evaluation);
  assert.equal(projectConfirmedMediumFollowup(clone,cp,laterNow).closure.basis,"unverified");
 }
});

test("standing approved range has exact immutable receipt, not fabricated technical success",()=>{
  const {row,cp}=fixture();
  const range={activation_mode:"approved_range_only_v1",technical_conditions_confirmed:false,
                range_confirmed:true,original_watch_session:"2026-12-28"};
  Object.assign(row.rich_details.recommendation_source,range);
  Object.assign(cp.proposed.rich_details.recommendation_source,range);
  const verified=projectConfirmedMediumFollowup(row,cp,now);
  assert.equal(verified?.status,"confirmed");
  assert.equal(verified?.observed_price,102);
  assert.equal(verified?.execution,"observed_price_not_broker_fill");
  for(const bad of [{range_confirmed:false},{technical_conditions_confirmed:true},{original_watch_session:"wrong"}]){
    Object.assign(row.rich_details.recommendation_source,range,bad);
    Object.assign(cp.proposed.rich_details.recommendation_source,range,bad);
    assert.equal(projectConfirmedMediumFollowup(row,cp,now),null);
  }
});
