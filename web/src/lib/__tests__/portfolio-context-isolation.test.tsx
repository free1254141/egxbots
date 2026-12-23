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


describe('mobile homepage portfolio overview fetch',()=>{
 beforeEach(()=>{
  localStorage.clear(); sessionStorage.clear();
  mockUser={id:'A'}; mockPath='/';
  Object.defineProperty(window,'matchMedia',{configurable:true,value:jest.fn((query:string)=>({matches:query==='(max-width: 767px)',media:query,addListener:jest.fn(),removeListener:jest.fn(),addEventListener:jest.fn(),removeEventListener:jest.fn(),dispatchEvent:jest.fn()}))});
  global.fetch=jest.fn().mockResolvedValue({ok:true,json:async()=>({ok:true,positions:[],cash_balance:0,totals:{positions_count:0,equity:0}})});
 });
 it('fetches once for an authenticated mobile homepage when no cached portfolio exists',async()=>{
  render(<PortfolioProvider><Probe/></PortfolioProvider>);
  await waitFor(()=>expect(global.fetch).toHaveBeenCalledTimes(1));
 });
 it('does not fetch the portfolio on desktop homepage or for a guest',async()=>{
  (window.matchMedia as jest.Mock).mockReturnValue({matches:false});
  const desktop=render(<PortfolioProvider><Probe/></PortfolioProvider>);
  await act(async()=>{}); expect(global.fetch).not.toHaveBeenCalled(); desktop.unmount();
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
