/** @jest-environment jsdom */
import "@testing-library/jest-dom";
import React from 'react';
import {render,screen,waitFor,fireEvent} from '@testing-library/react';
import TrialJourneyCard from '../TrialJourneyCard';
let mockOwner='one',mockLanguage='en',mockPath='/profile';
const mockQuota=jest.fn(),mockInvalidate=jest.fn(),mockTrack=jest.fn().mockResolvedValue({});
jest.mock('@/contexts/AuthContext',()=>({useAuth:()=>({user:{id:mockOwner}})}));
jest.mock('@/contexts/LanguageContext',()=>({useLanguage:()=>({language:mockLanguage})}));
jest.mock('next/navigation',()=>({usePathname:()=>mockPath}));
jest.mock('next/link',()=>({__esModule:true,default:({children,prefetch,...props}:any)=><a {...props}>{children}</a>}));
jest.mock('@/lib/user-quota-client',()=>({fetchUserQuotaCached:(...a:any[])=>mockQuota(...a),invalidateUserQuotaCache:(...a:any[])=>mockInvalidate(...a)}));
jest.mock('@/lib/hf-browser-client',()=>({hfAuthFetch:(...a:any[])=>mockTrack(...a)}));
beforeEach(()=>{sessionStorage.clear();mockOwner='one';mockLanguage='en';mockPath='/profile';mockQuota.mockReset();mockTrack.mockClear();mockQuota.mockResolvedValue({ok:true,plan:{is_trial:true,trial_expires_at:new Date(Date.now()+3600000).toISOString()}});});
it('offers a monthly plan without sending anything automatically',async()=>{render(<TrialJourneyCard/>);await screen.findByText('Your trial is ending soon');expect(screen.getByRole('link',{name:/See monthly plans/})).toHaveAttribute('href','/pricing?plan=pro&months=1&market=egx&from=trial_expiring_inline');expect(mockTrack).not.toHaveBeenCalled();});
it('dismisses for this account and stage',async()=>{render(<TrialJourneyCard/>);await screen.findByText('Your trial is ending soon');fireEvent.click(screen.getByRole('button',{name:'Dismiss trial reminder'}));expect(screen.queryByRole('complementary')).not.toBeInTheDocument();});
it('hides on auth screens without fetching',()=>{mockPath='/login';render(<TrialJourneyCard/>);expect(mockQuota).not.toHaveBeenCalled();});
it('refreshes immediately on payment event',async()=>{render(<TrialJourneyCard/>);await screen.findByText('Your trial is ending soon');mockQuota.mockResolvedValue({ok:true,plan:{has_paid_subscription:true,trial_expires_at:new Date().toISOString()}});fireEvent(window,new Event('egx:entitlements-updated'));await waitFor(()=>expect(screen.queryByRole('complementary')).not.toBeInTheDocument());expect(mockInvalidate).toHaveBeenCalledWith('one');});
it('supports Arabic and isolates account changes',async()=>{mockLanguage='ar';const {rerender}=render(<TrialJourneyCard/>);await screen.findByText('تجربتك قربت تخلص');mockOwner='paid';mockQuota.mockResolvedValue({ok:true,plan:{has_paid_before:true,trial_expires_at:new Date().toISOString()}});rerender(<TrialJourneyCard/>);expect(screen.queryByRole('complementary')).not.toBeInTheDocument();await waitFor(()=>expect(mockQuota).toHaveBeenCalledWith('paid'));});

it('shows an example during active trial without submitting or tracking it', async () => {
  mockQuota.mockResolvedValue({ok:true,plan:{is_trial:true,trial_expires_at:new Date(Date.now()+2*86400000).toISOString()}});
  render(<TrialJourneyCard />);
  expect(await screen.findByText(/Example: Explain support and resistance/)).toBeVisible();
  expect(screen.getByRole('link',{name:'Open ARTORO'})).toHaveAttribute('href','/chat');
  expect(mockTrack).not.toHaveBeenCalled();
});

it('uses existing account activity to guide an expired user to the monthly chat tier', async () => {
  mockQuota.mockResolvedValue({
    ok: true,
    plan: { is_trial: false, trial_expires_at: new Date(Date.now() - 3600000).toISOString() },
    quota: { chat_messages: { used: 3 } },
  });
  render(<TrialJourneyCard />);
  expect(await screen.findByText('Your trial ended. Your data is saved')).toBeVisible();
  expect(screen.getByText(/Cairo time.*free limits.*You’ve used ARTORO Chat on this account/)).toBeVisible();
  const cta = screen.getByRole('link', { name: 'See monthly plans' });
  expect(cta).toHaveAttribute('href', '/pricing?plan=chat_only&months=1&market=egx&from=trial_expired_inline');
  fireEvent.click(cta);
  expect(JSON.parse(mockTrack.mock.calls[0][1].body)).toEqual({
    event_name: 'feature_use', path: '/profile',
    metadata: { feature: 'trial_journey', action: 'upgrade', stage: 'expired', market: 'egx', plan: 'chat_only', duration_months: 1 },
  });
});
