/** @jest-environment jsdom */
import { trialJourney, trialPlanSuggestion, trialUsageNote, trackTrialOffer } from '../trial-journey';
const mockHfAuthFetch = jest.fn().mockResolvedValue({ ok: true });
jest.mock('../hf-browser-client', () => ({ hfAuthFetch: (...args: unknown[]) => mockHfAuthFetch(...args) }));
const now=Date.parse('2026-12-15T10:00:00Z');
describe('trial journey',()=>{
 it.each([[72,'active'],[24,'expiring'],[1,'expiring'],[0,'expired'],[-1,'expired']])('classifies %s hours', (hours,stage)=>{expect(trialJourney({is_trial:true,trial_expires_at:new Date(now+Number(hours)*3600000).toISOString()},now)?.stage).toBe(stage);});
 it('ignores invalid dates',()=>{expect(trialJourney(null,now)).toBeNull();expect(trialJourney({trial_expires_at:'bad'},now)).toBeNull();});
 it.each([{has_paid_subscription:true},{has_paid_before:true},{is_pro:true,is_trial:false}])('excludes paid users %o',flags=>{expect(trialJourney({trial_expires_at:new Date(now+3600000).toISOString(),...flags},now)).toBeNull();});
});

describe("trial guidance from existing quota data", () => {
  it("recommends Chat based on account usage without claiming the activity occurred during the trial", () => {
    const snapshot = { owner: "account", plan: {}, quota: { chat_messages: { used: 4 } } };
    expect(trialPlanSuggestion(snapshot, "egx")).toBe("chat_only");
    expect(trialUsageNote(snapshot, false)).toBe("You’ve used ARTORO Chat on this account.");
  });

  it("uses the currently tracked portfolio count", () => {
    const snapshot = { owner: "account", plan: {}, quota: { portfolio_stocks: { used: 1 } } };
    expect(trialPlanSuggestion(snapshot, "tasi")).toBe("chat_only");
    expect(trialUsageNote(snapshot, false)).toBe("Your portfolio tracks 1 stock.");
  });

  it("does not infer VIP access or usage from a linked Telegram account", () => {
    const snapshot = { owner: "account", plan: { telegram_linked: true } };
    expect(trialPlanSuggestion(snapshot, "egx")).toBe("pro");
    expect(trialPlanSuggestion(snapshot, "uae")).toBe("chat_only");
    expect(trialPlanSuggestion(snapshot, "qatar")).toBe("chat_only");
    expect(trialUsageNote(snapshot, false)).toBe("Your Telegram account is linked.");
    expect(trialUsageNote({ ...snapshot, plan: {} }, false)).toBeNull();
  });
});

it("deduplicates offer telemetry within a tab and never sends owner identifiers in the event body", () => {
  sessionStorage.clear();
  mockHfAuthFetch.mockClear();
  trackTrialOffer("account-a", "offer_rendered", "chat");
  trackTrialOffer("account-a", "offer_rendered", "chat");
  trackTrialOffer("account-a", "offer_activate", "chat");
  trackTrialOffer("account-b", "offer_rendered", "chat");
  expect(mockHfAuthFetch).toHaveBeenCalledTimes(3);
  const [endpoint, init, options] = mockHfAuthFetch.mock.calls[0];
  expect(endpoint).toBe("/api/analytics/events");
  expect(JSON.parse(init.body)).toEqual({ event_name: "feature_use", path: "/chat", metadata: { feature: "trial_journey", action: "offer_rendered", placement: "chat" } });
  expect(options).toEqual({ requireToken: true });
});

it("allows a later interaction when analytics was unavailable and distinguishes error causes", async () => {
  sessionStorage.clear();
  mockHfAuthFetch.mockClear().mockResolvedValueOnce({ ok: true, status: 202 });
  const report = () => trackTrialOffer("account-a", "offer_error", "pricing", "network");
  report();
  report();
  await Promise.resolve();
  report();
  trackTrialOffer("account-a", "offer_error", "pricing", "activation_rejected");
  expect(mockHfAuthFetch).toHaveBeenCalledTimes(3);
  expect(JSON.parse(mockHfAuthFetch.mock.calls[2][1].body).metadata.reason).toBe("activation_rejected");
});
