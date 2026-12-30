/** @jest-environment jsdom */
import React from "react";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import ManualMediumFollowups from "../ManualMediumFollowups";
import { cairoFollowupSession } from "@/lib/manual-medium-followup";

jest.mock("@/contexts/ThemeContext",()=>({useTheme:()=>({theme:"dark"})}));
jest.mock("../StockLogo",()=>({__esModule:true,default:()=>null}));
jest.mock("../ManualMediumFollowupChart",()=>({__esModule:true,default:({plan}:{plan:{status:string}})=><div data-testid="fixture-chart">{plan.status}</div>}));
const originalFetch=global.fetch;
const day="2026-12-29", next=Date.parse("2026-12-30T00:05:00+02:00");
const id="33333333-aaaa-4222-8333-000000000001";
const expired={id,symbol:"MHOT",exchange:"EGX",kind:"manual_conditional_plan",status:"expired",session:day,reference_session:"2026-12-28",reference_close:100,entry_trigger:101,entry_ceiling:103,target_price:117,stop_loss:96,reason_ar:"متابعة مع سيولة مؤكدة",needs_confirmation:false,expires_at:day+"T20:00:00+02:00",conditions_ar:["تحقق من تحسن السيولة"],resistance_levels:[],potential_pct_at_ceiling:13.5922};
function fakeResponse(overrides:object={}){
  global.fetch=jest.fn().mockResolvedValue({ok:true,json:async()=>({
    session:cairoFollowupSession(Date.now()),plans:[],active:[],history:[],history_truncated:false,expired:[expired],expired_truncated:false,...overrides,
  })}) as jest.Mock;
}
afterEach(()=>{global.fetch=originalFetch;jest.restoreAllMocks();window.history.replaceState(null,"","/");});

test.each([360, 1348])("displays expired plan and exact details after midnight (viewport hint %s)",async(width)=>{
  Object.defineProperty(window,"innerWidth",{configurable:true,value:width});
  jest.spyOn(Date,"now").mockReturnValue(next);
  fakeResponse();
  render(<ManualMediumFollowups viewerId="qa-pro" isAr/>);
  const summary=await screen.findByText(/متابعات سابقة انتهت دون دخول/);
  expect(summary.closest("details")?.open).toBe(true);
  expect(screen.getByText(/جلسة بدء المتابعة/)).toBeTruthy();
  const button=screen.getByRole("button",{name:"تفاصيل متابعة MHOT"});
  fireEvent.click(button);
  const dialog=await screen.findByRole("dialog");
  expect(within(dialog).getByText(/دون دخول مؤكد، وهذه مستويات تاريخية فقط/)).toBeTruthy();
  expect(within(dialog).getByTestId("fixture-chart").textContent).toBe("expired");
  expect(within(dialog).getByText(/^انتهت المتابعة:/)).toBeTruthy();
  expect(within(dialog).queryByText("سعر مرصود")).toBeNull();
});

test("exact historical deep link uses private request, never another id",async()=>{
  jest.spyOn(Date,"now").mockReturnValue(next);fakeResponse();
  window.history.replaceState(null,"","/?market=egx&followup_id="+id);
  render(<ManualMediumFollowups viewerId="qa-pro" isAr/>);
  const dialog=await screen.findByRole("dialog");
  expect(within(dialog).getByText("MHOT")).toBeTruthy();
  expect(global.fetch).toHaveBeenCalledWith(expect.stringContaining("followup_id="+id),expect.objectContaining({credentials:"same-origin",cache:"no-store"}));
});

test("unentitled viewer does not receive expired cards",async()=>{
  global.fetch=jest.fn().mockResolvedValue({status:403,ok:false}) as jest.Mock;
  window.history.replaceState(null,"","/?followup_id="+id);
  render(<ManualMediumFollowups viewerId="qa-free" isAr/>);
  expect(await screen.findByText("هذه المتابعة متاحة لمشتركي PRO.")).toBeTruthy();
  expect(screen.queryByRole("button",{name:"تفاصيل متابعة MHOT"})).toBeNull();
});

test("a pending response crossing expiry never presents its prices as current",async()=>{
  jest.spyOn(Date,"now").mockReturnValue(next);
  fakeResponse({session:day,expired:[],plans:[{...expired,status:"pending",needs_confirmation:true}]});
  render(<ManualMediumFollowups viewerId="qa-pro" isAr/>);
  expect(await screen.findByText(/متابعات سابقة انتهت دون دخول/)).toBeTruthy();
  expect(screen.queryByText("في انتظار تحقق الدخول")).toBeNull();
});

test("keeps new current plans separate from expired history",async()=>{
  jest.spyOn(Date,"now").mockReturnValue(next);
  const pending={...expired,id:"33333333-aaaa-4222-8333-000000000002",symbol:"QNBE",status:"pending",
    session:"2026-12-30",reference_session:day,needs_confirmation:true,expires_at:"2026-12-30T20:00:00+02:00"};
  fakeResponse({plans:[pending]});
  render(<ManualMediumFollowups viewerId="qa-pro" isAr/>);
  expect(await screen.findByText("في انتظار تحقق الدخول")).toBeTruthy();
  const history=screen.getByText(/متابعات سابقة انتهت دون دخول/).closest("details");
  expect(history?.open).toBe(false);
  expect(screen.getByRole("button",{name:"تفاصيل متابعة QNBE"})).toBeTruthy();
});

test("empty paid response does not invent a historical card",async()=>{
  jest.spyOn(Date,"now").mockReturnValue(next);fakeResponse({expired:[]});
  render(<ManualMediumFollowups viewerId="qa-pro" isAr/>);
  expect(await screen.findByText("لا توجد متابعات معتمدة للجلسة.")).toBeTruthy();
  expect(screen.queryByText(/متابعات سابقة انتهت دون دخول/)).toBeNull();
});

test.each([360,1348])("approved continuing watch remains pending after midnight (viewport hint %s)", async(width)=>{
  Object.defineProperty(window,"innerWidth",{configurable:true,value:width});
  jest.spyOn(Date,"now").mockReturnValue(Date.parse("2027-01-03T11:30:00+02:00"));
  fakeResponse({expired:[],plans:[{...expired,status:"pending",needs_confirmation:true,monitoring:true}]});
  render(<ManualMediumFollowups viewerId="qa-pro" isAr/>);
  expect(await screen.findByText("في انتظار تحقق الدخول")).toBeTruthy();
  expect(screen.getByText(/متابعة مستمرة من/)).toBeTruthy();
  expect(screen.queryByText(/متابعات سابقة انتهت دون دخول/)).toBeNull();
  fireEvent.click(screen.getByRole("button",{name:"تفاصيل متابعة MHOT"}));
  const dialog=await screen.findByRole("dialog");
  expect(within(dialog).getByText(/دون موعد انتهاء/)).toBeTruthy();
  expect(within(dialog).getByTestId("fixture-chart").textContent).toBe("pending");
});
