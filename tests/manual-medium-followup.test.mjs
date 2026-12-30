import assert from "node:assert/strict";
import test from "node:test";
import {
  cairoFollowupSession,
  canReadMediumFollowups,
  parseCurrentFollowup,
  projectApprovedFollowups,
  followupHref,
} from "../web/src/lib/manual-medium-followup.ts";
import { readFileSync } from "node:fs";

const id = "ddea772a-d6dc-46c8-985d-9181dcbf9572";
const other = "a2ce772a-d6dc-46c8-985d-9181dcbf9572";
const approval = "ac2de454-86f2-4f13-a353-3c19c8c91c2c";
const session = "2026-12-29";
const before = Date.parse("2026-12-29T02:11:59.999Z");
const now = Date.parse("2026-12-29T02:12:00Z"); // Approved show timestamp, Cairo 04:12
const after = Date.parse("2026-12-29T18:00:00Z");
const end = "2026-12-29T20:00:00+02:00";

function plan(overrides = {}) {
  return {
    id, symbol: "MOCK", exchange: "EGX", kind: "manual_conditional_plan", status: "pending",
    session, reference_session: "2026-12-28", reference_close: 101, entry_trigger: 102,
    entry_ceiling: 102.4, target_price: 110, stop_loss: 98, reason_ar: "سبب متحقق في بيانات الاختبار",
    needs_confirmation: true, source: "manual", expires_at: end, internal_memo: "never returned",
    conditions_ar: ["سيولة مؤكدة وقت الاختبار"], resistance_levels: [], potential_pct_at_ceiling: 7.4219,
    ...overrides,
  };
}
function checkpoint(overrides = {}) {
  return {
    schema_version: "manual_medium_plan_v1", status: "approved_pending", session, approval_ref: approval,
    _version: other, display_from: "2026-12-29T04:12:00+02:00", expires_at: end, plans: [plan()],
    ...overrides,
  };
}

test("Cairo trading day changes before UTC at midnight", () => {
  assert.equal(cairoFollowupSession(Date.parse("2026-12-28T21:59:59Z")), "2026-12-28");
  assert.equal(cairoFollowupSession(Date.parse("2026-12-28T22:00:00Z")), session);
});

test("requires exact approved private checkpoint and inclusive approved show time", () => {
  assert.deepEqual(projectApprovedFollowups(checkpoint(), session, before), []);
  const rows = projectApprovedFollowups(checkpoint(), session, now);
  assert.equal(rows.length, 1);
  assert.equal(rows[0].id, id);
  assert.equal(rows[0].entry_ceiling, 102.4);
  assert.equal(rows[0].needs_confirmation, true);
  assert.equal(projectApprovedFollowups(checkpoint(),session,Date.parse("2026-12-29T12:35:00Z")).length,1);
  assert.equal(projectApprovedFollowups(checkpoint(),session,after-1).length,1);
  assert.deepEqual(projectApprovedFollowups(checkpoint(), session, after), []);
});

test("the public projection never exposes operator approval or internal values", () => {
  const output = JSON.stringify(projectApprovedFollowups(checkpoint(), session, now));
  for (const bad of [approval, other, "approval_ref", "_version", "internal_memo", "source", "entry_price", "precision"]) {
    assert.equal(output.includes(bad), false, bad);
  }
});

test("all masked, wrong-source and invalid pending rows fail closed", () => {
  for (const override of [
    {status:"open"}, {exchange:"TADAWUL"}, {needs_confirmation:false}, {stop_loss:115},
    {entry_trigger:"102"}, {entry_ceiling:111}, {entry_ceiling:100}, {target_price:101},
    {reason_ar:" "}, {reason_ar:"x".repeat(601)}, {reference_close:0},
    {reference_session:session}, {reference_session:"2026-02-30"}, {source:"automated"},
    {expires_at:"2026-12-29T20:00:00"}, {id:"javascript:alert(1)"}, {session:"2026-12-30"},
  ]) assert.equal(projectApprovedFollowups(checkpoint({ plans:[plan(override)] }), session, now), null, JSON.stringify(override));
});

test("wrong schema, unapproved or Sunday audit key cannot surface", () => {
  for (const override of [
    {schema_version:"manual_medium_draft_v1"}, {status:"draft"}, {approval_ref:null}, {_version:null},
    {session:"2026-12-28"}, {display_from:"2026-12-28T07:00:00+02:00"}, {expires_at:"2026-12-30T00:00:00+02:00"},
  ]) assert.equal(projectApprovedFollowups(checkpoint(override), session, now), null, JSON.stringify(override));
});

test("duplicate exact ids or symbols and unbounded results fail closed", () => {
  assert.equal(projectApprovedFollowups(checkpoint({plans:[plan(),plan({symbol:"ABCD"})]}),session,now),null);
  assert.equal(projectApprovedFollowups(checkpoint({plans:[plan(),plan({id:other})]}),session,now),null);
  assert.equal(projectApprovedFollowups(checkpoint({plans:Array.from({length:6},()=>plan())}),session,now),null);
});

test("a vetoed, expired, or cross-session plan cannot be picked client side", () => {
  const visible = projectApprovedFollowups(checkpoint(), session, now)[0];
  assert.equal(parseCurrentFollowup(visible, session, now)?.id, id);
  assert.equal(parseCurrentFollowup(visible, session, after), null);
  assert.equal(parseCurrentFollowup(visible, "2026-12-30", now), null);
});

test("exact PRO entitlement gate denies anonymous, free and site-wide billing fallback", () => {
  const pro = {authenticated:true,pro:true,userId:other};
  assert.equal(canReadMediumFollowups(pro,true),true);
  assert.equal(canReadMediumFollowups(pro,false),false);
  assert.equal(canReadMediumFollowups({...pro,pro:false},true),false);
  assert.equal(canReadMediumFollowups({...pro,authenticated:false},true),false);
  assert.equal(canReadMediumFollowups({...pro,userId:null},true),false);
});

test("deep link names an exact EGX id but rejects unsafe or malformed input", () => {
  assert.equal(followupHref(id),`/?market=egx&followup_id=${id}#medium-followups`);
  assert.equal(followupHref("https://example.invalid"),null);
  assert.equal(followupHref(id+"#new"),null);
});

test("Home and small-screen contract: conditional copy, non-AI, exact ID, private fetch", () => {
  const component = readFileSync(new URL("../web/src/components/ManualMediumFollowups.tsx", import.meta.url),"utf8");
  const route = readFileSync(new URL("../web/src/app/api/ai_bot/manual-medium-plans/route.ts", import.meta.url),"utf8");
  const landing = readFileSync(new URL("../web/src/app/LandingClient.tsx", import.meta.url),"utf8");
  assert.match(landing,/market === "egx" && user\?\.id && <ManualMediumFollowups/);
  for (const term of ["متابعة المدى المتوسط", "في انتظار تحقق الدخول", "شرط الدخول", "الهدف", "وقف الخسارة", "سبب المتابعة", "min-h-11", "detailStyles.overlay", "detailStyles.panel", "detailStyles.scroller", "Dialog.Title"]) {
    assert.ok(component.includes(term), term);
  }
  const sharedStyles = readFileSync(new URL("../web/src/components/RecommendationDetail.module.css", import.meta.url),"utf8");
  assert.match(sharedStyles,/height: 100dvh/);
  assert.match(sharedStyles,/\.panel\s*\{[^}]*max-height: 100%[^}]*overscroll-behavior: contain/s);
  assert.match(sharedStyles,/\.scroller\s*\{[^}]*overflow-y: auto[^}]*overscroll-behavior-y: contain/s);
  assert.match(sharedStyles,/\.action\s*\{[^}]*min-width: 44px[^}]*min-height: 44px/s);
  assert.match(component,/plans\.find\(p => p\.id === selectedId\)/);
  assert.match(component,/credentials: "same-origin", cache: "no-store"/);
  assert.doesNotMatch(component,/توصية يدوية|تقييم الذكاء|localStorage|sessionStorage/);
  assert.match(route,/private, no-store, max-age=0/);
  assert.ok(route.indexOf("if (!canReadMediumFollowups") < route.indexOf('.from("short_swing_checkpoints")'));
  assert.match(route,/\.eq\("checkpoint_key", MANUAL_MEDIUM_PLAN_KEY \+ session\)\.limit\(2\)/);
});

test("structured conditions, resistance and theoretical target distance are explicit, not model scores", () => {
  const rich = plan({conditions_ar:["سيولة مؤكدة وقت الاختبار"], resistance_levels:[104,109], potential_pct_at_ceiling:7.4219});
  const out = projectApprovedFollowups(checkpoint({plans:[rich]}),session,now);
  assert.deepEqual(out[0].conditions_ar, ["سيولة مؤكدة وقت الاختبار"]);
  assert.deepEqual(out[0].resistance_levels,[104,109]);
  assert.equal(out[0].potential_pct_at_ceiling,7.4219);
  for (const overrides of [
    {conditions_ar:["https://fixture.invalid"]}, {resistance_levels:[0]}, {potential_pct_at_ceiling:50},
    {conditions_ar:[]}, {reason_ar:"<a>ضار في السياق</a>"}, {resistance_levels:[109,104]},
  ]) assert.equal(projectApprovedFollowups(checkpoint({plans:[plan(overrides)]}),session,now),null);
});

test("immediate approved display does not wait for VIP posting time", () => {
  assert.equal(projectApprovedFollowups(checkpoint(),session,now).length,1);
  assert.deepEqual(projectApprovedFollowups(checkpoint(),session,before),[]);
  assert.equal(projectApprovedFollowups(checkpoint({expires_at:"2026-12-29T14:31:00+02:00"}),session,now),null);
});

test("expires without changing the pending approval and remains for exactly 30 Cairo days", async()=>{
  const {projectExpiredFollowups,parseExpiredFollowup,retainedFollowupSessions,expireFollowup}=await import("../web/src/lib/manual-medium-followup.ts");
  const original=checkpoint();
  assert.deepEqual(projectExpiredFollowups(original,session,after-1),[]);
  for(const at of [after,Date.parse("2026-12-30T00:01:00+02:00"),Date.parse("2027-01-27T23:59:59+02:00")]){
    const rows=projectExpiredFollowups(original,session,at);
    assert.equal(rows.length,1);assert.equal(rows[0].status,"expired");assert.equal(rows[0].needs_confirmation,false);
    assert.equal(rows[0].session,session);assert.equal(rows[0].entry_trigger,102);
    assert.equal(rows[0].id,id);assert.deepEqual(parseExpiredFollowup(rows[0],at),rows[0]);
    assert.equal(parseCurrentFollowup(rows[0],session,at),null);
    assert.equal(rows[0].observed_price,undefined);assert.equal(rows[0].profit_loss_pct,undefined);
    assert.equal(rows[0].approval_ref,undefined);assert.equal(rows[0].internal_memo,undefined);
  }
  assert.equal(original.plans[0].status,"pending");
  assert.deepEqual(projectExpiredFollowups(original,session,Date.parse("2027-01-28T00:00:00+02:00")),[]);
  assert.equal(retainedFollowupSessions(after).length,30);
  const current=projectApprovedFollowups(original,session,now)[0];
  assert.equal(expireFollowup(current,after-1),null);
  assert.equal(expireFollowup(current,after).status,"expired");
  assert.equal(projectExpiredFollowups(checkpoint({plans:[plan({exchange:"TADAWUL"})]}),session,after),null);
});

test("ongoing monitoring survives the original admission expiry, weekend and next sessions", async () => {
  const {projectMonitoringFollowups,parseMonitoringFollowup,followupDisplayEnd}=await import("../web/src/lib/manual-medium-followup.ts");
  const next=Date.parse("2026-12-30T18:30:00+02:00");
  const watched=projectMonitoringFollowups(checkpoint(),session,next);
  assert.equal(watched.length,1);
  assert.equal(watched[0].id,id);
  assert.equal(watched[0].expires_at,end); // do not renew approval
  assert.equal(watched[0].monitoring,true);
  assert.equal(parseMonitoringFollowup(watched[0],next).status,"pending");
  assert.equal(projectMonitoringFollowups(checkpoint(),session,Date.parse("2027-01-02T12:00:00+02:00")).length,1);
  assert.equal(followupDisplayEnd(watched[0]),Infinity);
  assert.equal(projectMonitoringFollowups(checkpoint(),session,Date.parse("2027-08-01T12:00:00+02:00")).length,1);
  assert.equal(parseMonitoringFollowup({...watched[0],monitoring:false},next),null);
  assert.equal(projectApprovedFollowups(checkpoint(),session,next).length,0);
});
test("verified pre-entry end has no observed trade or P&L",async()=>{
  const {projectMonitoringFollowups,endedMonitoringFollowup,parseExpiredFollowup}=await import("../web/src/lib/manual-medium-followup.ts");
  const next=Date.parse("2026-12-30T18:30:00+02:00");
  const [p]=projectMonitoringFollowups(checkpoint(),session,next);
  const state={status:"ended",plan_id:id,symbol:p.symbol,reason:"stop_before_entry",session:"2026-12-30",checked_at:"2026-12-30T17:00:00+02:00",quote:{symbol:p.symbol,exchange:"EGX",session:"2026-12-30",price:"97"}};
  const ended=endedMonitoringFollowup(p,state,next);
  assert.equal(ended.status,"expired");assert.equal(ended.watch_end_reason,"stop_before_entry");
  assert.equal(ended.observed_price,undefined);assert.equal(ended.return_pct,undefined);
  assert.equal(parseExpiredFollowup(ended,next).watch_end_reason,"stop_before_entry");
  assert.equal(endedMonitoringFollowup(p,{...state,quote:{...state.quote,price:"110"}},next),null);
});
