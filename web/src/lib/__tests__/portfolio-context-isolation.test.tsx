/** @jest-environment jsdom */
import React from 'react';
import {act,render,screen,waitFor} from '@testing-library/react';
import {PortfolioProvider,usePortfolio} from '../../contexts/PortfolioContext';
let mockUser:any={id:'A'};
let mockPath:any = null;
jest.mock('next/navigation',()=>({usePathname:()=>mockPath}));
jest.mock('../../contexts/AuthContext',()=>({useAuth:()=>({user:mockUser})}));
function Probe(){const {snapshot}=usePortfolio();return <span>{snapshot?.positions[0]?.symbol || 'empty'}</span>}
it('never shows another account snapshot or lets an older request overwrite the new account',async()=>{
 let resolveA!:(value:any)=>void,resolveB!:(value:any)=>void;
 const a=new Promise(resolve=>{resolveA=resolve}),b=new Promise(resolve=>{resolveB=resolve});
 global.fetch=jest.fn().mockImplementationOnce(()=>a).mockImplementationOnce(()=>b);
 const {rerender}=render(<PortfolioProvider><Probe/></PortfolioProvider>);
 await waitFor(()=>expect(global.fetch).toHaveBeenCalledTimes(1));
 mockUser={id:'B'};rerender(<PortfolioProvider><Probe/></PortfolioProvider>);
 await waitFor(()=>expect(global.fetch).toHaveBeenCalledTimes(2));
 await act(async()=>{resolveB({ok:true,json:async()=>({positions:[{symbol:'B-HOLDING'}]})})});
 expect(screen.getByText('B-HOLDING')).toBeTruthy();
 await act(async()=>{resolveA({ok:true,json:async()=>({positions:[{symbol:'A-PRIVATE'}]})})});
 expect(screen.queryByText('A-PRIVATE')).toBeNull();expect(screen.getByText('B-HOLDING')).toBeTruthy();
 mockUser=null;rerender(<PortfolioProvider><Probe/></PortfolioProvider>);expect(screen.getByText('empty')).toBeTruthy();
});


describe('homepage requests only the signed-in account portfolio',()=>{
 beforeEach(()=>{
  localStorage.clear(); sessionStorage.clear();
  mockUser={id:'A'}; mockPath='/';
  Object.defineProperty(window,'matchMedia',{configurable:true,value:jest.fn((query:string)=>({matches:query==='(max-width: 767px)',media:query,addListener:jest.fn(),removeListener:jest.fn(),addEventListener:jest.fn(),removeEventListener:jest.fn(),dispatchEvent:jest.fn()}))});
  global.fetch=jest.fn().mockResolvedValue({ok:true,json:async()=>({ok:true,positions:[],cash_balance:0,totals:{positions_count:0,equity:0}})});
 });
 it('fetches the signed-in portfolio once on the mobile homepage',async()=>{
  render(<PortfolioProvider><Probe/></PortfolioProvider>);
  await act(async()=>{}); expect(global.fetch).toHaveBeenCalledTimes(1);
 });
 it('fetches the signed-in portfolio once on desktop, never for a guest',async()=>{
  (window.matchMedia as jest.Mock).mockReturnValue({matches:false});
  const desktop=render(<PortfolioProvider><Probe/></PortfolioProvider>);
  await act(async()=>{}); expect(global.fetch).toHaveBeenCalledTimes(1); desktop.unmount();
  (global.fetch as jest.Mock).mockClear();
  (window.matchMedia as jest.Mock).mockReturnValue({matches:true}); mockUser=null;
  render(<PortfolioProvider><Probe/></PortfolioProvider>); await act(async()=>{});
  expect(global.fetch).not.toHaveBeenCalled();
 });
 it('reuses a valid private cached snapshot without a duplicate homepage fetch',async()=>{
  const snapshot={ok:true,positions:[{symbol:'CACHED'}],cash_balance:12,totals:{positions_count:1,equity:34}};
  const entry=JSON.stringify({ts:Date.now(),data:snapshot});
  localStorage.setItem('egxbots_portfolio_snapshot_v1:A',entry);
  render(<PortfolioProvider><Probe/></PortfolioProvider>);
  await waitFor(()=>expect(screen.getByText('CACHED')).toBeTruthy());
  expect(global.fetch).not.toHaveBeenCalled();
 });
});

describe('portfolio local cache lifetime',()=>{
 beforeEach(()=>{localStorage.clear();sessionStorage.clear();mockUser={id:'A'};mockPath='/profile';
  global.fetch=jest.fn().mockResolvedValue({ok:true,json:async()=>({ok:true,positions:[{symbol:'FRESH'}],cash_balance:1,totals:{positions_count:1,equity:2}})});
 });
 const cairoToday=()=>new Intl.DateTimeFormat('en-CA',{timeZone:'Africa/Cairo',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
 it('keeps a same-day cached portfolio indefinitely without fetching',async()=>{
  const old=Date.now()-30*24*3600*1000;
  localStorage.setItem('egxbots_portfolio_snapshot_v1:A',JSON.stringify({ts:old,day:cairoToday(),data:{ok:true,positions:[{symbol:'KEPT'}],cash_balance:5,totals:{positions_count:1,equity:9}}}));
  render(<PortfolioProvider><Probe/></PortfolioProvider>);
  await waitFor(()=>expect(screen.getByText('KEPT')).toBeTruthy());
  await act(async()=>{}); expect(global.fetch).not.toHaveBeenCalled();
 });
 it('refreshes prices once on a new Cairo day and overwrites the cache',async()=>{
  localStorage.setItem('egxbots_portfolio_snapshot_v1:A',JSON.stringify({ts:Date.now()-86400000,day:'2020-01-01',data:{ok:true,positions:[{symbol:'STALE'}],cash_balance:5,totals:{positions_count:1,equity:9}}}));
  render(<PortfolioProvider><Probe/></PortfolioProvider>);
  await waitFor(()=>expect(screen.getByText('FRESH')).toBeTruthy());
  expect(global.fetch).toHaveBeenCalledTimes(1);
  const saved=JSON.parse(localStorage.getItem('egxbots_portfolio_snapshot_v1:A')||'{}');
  expect(saved.day).toBe(cairoToday());
  expect(saved.data.positions[0].symbol).toBe('FRESH');
 });
});

it("a rejected portfolio request preserves a same-owner cached snapshot instead of causing an unhandled rejection", async () => {
 localStorage.clear();sessionStorage.clear();mockUser={id:"A"};mockPath="/profile";
 const existing={ok:true,positions:[{symbol:"BEFORE_FAILURE"}],cash_balance:1,totals:{positions_count:1,equity:2}};
 localStorage.setItem("egxbots_portfolio_snapshot_v1:A",JSON.stringify({ts:Date.now()-86400000,day:"2020-01-01",data:existing}));
 global.fetch=jest.fn().mockRejectedValue(new Error("network fixture failure"));
 render(<PortfolioProvider><Probe/></PortfolioProvider>);
 await waitFor(()=>expect(screen.getByText("BEFORE_FAILURE")).toBeTruthy());
 await act(async()=>{});
 expect(global.fetch).toHaveBeenCalledTimes(1);
 expect(screen.getByText("BEFORE_FAILURE")).toBeTruthy();
});
