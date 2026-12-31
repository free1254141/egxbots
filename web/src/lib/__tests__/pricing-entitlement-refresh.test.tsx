/** @jest-environment jsdom */

import React from "react";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import PricingClient from "../../app/pricing/PricingClient";
import { TRIAL_SUCCESS_EVENT } from "../trial-onboarding";
import { invalidateUserQuotaCache } from "../user-quota-client";
import { resetHfBrowserClientForTests } from "../hf-browser-client";

let mockUser: { id: string } | null = { id: "test-user" };
let mockSession: { user: { id: string }; access_token: string } | null | undefined;
let mockAuthLoading = false;
const mockPush = jest.fn();
const mockReadPhone = jest.fn();

jest.mock("../../contexts/AuthContext", () => ({
  useAuth: () => ({
    user: mockUser, loading: mockAuthLoading,
    session: mockSession === undefined
      ? (mockUser ? {user: mockUser, access_token: "synthetic-" + mockUser.id} : null)
      : mockSession,
  }),
}));
jest.mock("../../contexts/LanguageContext", () => ({
  useLanguage: () => ({ language: "en" }),
}));
jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: mockPush }),
}));
jest.mock("@/lib/supabase/browser", () => ({
  createSupabaseBrowserClient: () => ({
    auth: { getSession: async () => ({ data: { session: null } }) },
    from: () => ({ select: () => ({ eq: () => ({ maybeSingle: () => mockReadPhone() }) }) }),
  }),
}));

describe("pricing entitlement refresh", () => {
  const originalFetch = global.fetch;

  beforeEach(() => {
    mockReadPhone.mockReset().mockResolvedValue({ data: null });
    resetHfBrowserClientForTests();
    jest.spyOn(window, "scrollTo").mockImplementation(() => {});
  });

  afterEach(() => {
    global.fetch = originalFetch;
    mockUser = { id: "test-user" };
    mockSession = undefined;
    mockAuthLoading = false;
    window.history.replaceState(null, "", "/");
    localStorage.clear();
    sessionStorage.clear();
    invalidateUserQuotaCache();
    mockPush.mockClear();
    jest.restoreAllMocks();
  });

  it("updates Free to Pro when the window regains focus", async () => {
    let active = false;
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/payment/easykash/config")) {
        return { ok: true, json: async () => ({ enabled: true, plans: [] }) } as Response;
      }
      if (url.includes("/api/user/quota")) {
        return {
          ok: true,
          json: async () => ({ plan: { is_pro: active, current_period_end: active ? "2026-11-06T15:58:20Z" : null } }),
        } as Response;
      }
      throw new Error(`Unexpected request: ${url}`);
    }) as typeof fetch;

    render(<PricingClient />);
    await waitFor(() => expect(screen.getByText("Current Plan")).not.toBeNull());

    active = true;
    act(() => window.dispatchEvent(new Event("focus")));
    await waitFor(() => expect(screen.getByText(/Your Pro subscription is active/)).not.toBeNull());
    expect(screen.getByText("Free plan available")).not.toBeNull();
    // The current pricing layout shows active entitlement in the status banner.
    // Verify the focus refresh rather than an obsolete button label.
    expect((global.fetch as jest.Mock).mock.calls.filter(([url]) => String(url).includes("/api/user/quota"))).toHaveLength(2);
  });
  it("revalidates a referral after sign-in and records the signed-in discount", async () => {
    mockUser = null;
    window.history.replaceState(null, "", "/pricing?ref=PARTNER10");
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("validate-promo")) {
        return {
          ok: true,
          json: async () => ({ valid: true, code: "PARTNER10", name: "Partner", discount_percent: 10 }),
        } as Response;
      }
      return { ok: true, json: async () => ({ enabled: true, plans: [] }) } as Response;
    }) as typeof fetch;

    const { rerender } = render(<PricingClient />);
    await waitFor(() => expect(localStorage.getItem("egx_affiliate_ref")).toBe("PARTNER10"));
    mockUser = { id: "test-user" };
    rerender(<PricingClient />);
    await waitFor(() => {
      const calls = (global.fetch as jest.Mock).mock.calls;
      const validations = calls.filter(([url]) => String(url).includes("validate-promo"));
      expect(validations).toHaveLength(2);
      expect(String(validations[0][0])).toContain("&track=1");
      expect(String(validations[1][0])).not.toContain("&track=1");
      expect(calls.some(([url, init]) => url === "/api/analytics/events" &&
        JSON.parse(init.body).event_name === "affiliate_discount_applied")).toBe(true);
    });
  });

  it("reuses restored session credentials without a second private config download on token rotation", async () => {
    mockUser = null;
    mockSession = null;
    mockAuthLoading = true;
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/payment/")) return { ok: true, json: async () => ({ enabled: true, plans: [
        {id: "pro", amount_egp: 135, days: 30}, {id: "chat_only", amount_egp: 100, days: 30},
        {id: "vip_only", amount_egp: 100, days: 30},
      ] }) } as Response;
      if (url.includes("/api/user/quota")) return { ok: true, json: async () => ({ok: true, plan: {is_pro: false}}) } as Response;
      throw new Error("unexpected fixture request");
    }) as typeof fetch;
    const view = render(<PricingClient />);
    const calls = () => (global.fetch as jest.Mock).mock.calls.filter(([url]) => String(url).includes("/api/payment/"));
    await waitFor(() => expect(calls()).toHaveLength(1));
    expect(String(calls()[0][0])).toContain("public-config");
    expect(screen.queryByRole("region", {name: "Compare plans at a glance"})).toBeNull();
    mockAuthLoading = false;
    view.rerender(<PricingClient />);
    await screen.findByRole("region", {name: "Compare plans at a glance"});
    expect(calls()).toHaveLength(1);

    mockUser = {id: "new-account"};
    mockSession = null;
    view.rerender(<PricingClient />);
    await act(async () => {});
    expect(calls()).toHaveLength(1);
    expect(screen.queryByRole("region", {name: "Compare plans at a glance"})).toBeNull();
    mockSession = {user: {id: "other-account"}, access_token: "fixture-mismatched-token"};
    view.rerender(<PricingClient />);
    await act(async () => {});
    expect(calls()).toHaveLength(1);
    mockSession = {user: mockUser, access_token: "fixture-session-token"};
    view.rerender(<PricingClient />);
    await waitFor(() => expect(calls()).toHaveLength(2));
    expect(String(calls()[1][0])).toContain("require_auth=1");
    expect(calls()[1][1].headers.Authorization).toBe("Bearer fixture-session-token");
    expect(calls()[1][1].headers["X-EGXBOTS-Config-Owner"]).toBe("new-account");
    await screen.findByRole("region", {name: "Compare plans at a glance"});
    mockUser = {id: "new-account"};
    mockSession = {user: mockUser, access_token: "fixture-rotated-token"};
    view.rerender(<PricingClient />);
    await act(async () => {});
    expect(calls()).toHaveLength(2);
  });

  it.each([401, 403])("does not expose a price or checkout when an owned config is rejected with %s", async (status) => {
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/payment/easykash/config")) return {ok: false, status, json: async () => ({detail: "fixture rejection"})} as Response;
      if (url.includes("/api/user/quota")) return {ok: true, json: async () => ({ok: true, plan: {is_pro: false}})} as Response;
      throw new Error("unexpected fixture request");
    }) as typeof fetch;
    render(<PricingClient />);
    expect(await screen.findByText(/Plans are temporarily unavailable/)).toBeTruthy();
    expect(screen.queryByRole("region", {name: "Compare plans at a glance"})).toBeNull();
    expect((global.fetch as jest.Mock).mock.calls.some(([url]) => String(url).includes("easykash/create"))).toBe(false);
  });

  it("puts the configured plan totals in a quick comparison without starting payment", async () => {
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/payment/easykash/config") || url.includes("/api/payment/public-config")) {
        return { ok: true, json: async () => ({
          enabled: true,
          plans: [
            { id: "pro", amount_egp: 135, days: 30 },
            { id: "chat_only", amount_egp: 100, days: 30 },
            { id: "vip_only", amount_egp: 100, days: 30 },
          ],
        }) } as Response;
      }
      if (url.includes("/api/user/quota")) {
        return { ok: true, json: async () => ({ plan: { is_pro: false } }) } as Response;
      }
      throw new Error(`Unexpected request: ${url}`);
    }) as typeof fetch;

    render(<PricingClient />);
    const region = await screen.findByRole("region", { name: "Compare plans at a glance" });
    expect(within(region).getByText("ARTORO Chat")).not.toBeNull();
    expect(within(region).getByText("VIP Telegram")).not.toBeNull();
    expect(within(region).getAllByText(/^100\b/)).toHaveLength(2);
    expect(within(region).getByText(/^135\b/)).not.toBeNull();
    expect(within(region).getByRole("link").getAttribute("href")).toBe("#pricing-duration-navbar");
    expect((global.fetch as jest.Mock).mock.calls.some(([url]) => String(url).includes("/easykash/create"))).toBe(false);
  });

  const pricingPlans = [
    { id: "pro", amount_egp: 135, days: 30 },
    { id: "chat_only", amount_egp: 100, days: 30 },
    { id: "vip_only", amount_egp: 100, days: 30 },
  ];

  function mockTrialPricing(config: object, initial: { plan: object; quota?: object }, rpcUnavailable = false) {
    let quotaData = initial;
    const request = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/api/payment/easykash/config") || url.includes("/api/payment/public-config")) {
        return { ok: true, json: async () => ({ enabled: true, plans: pricingPlans, ...config }) } as Response;
      }
      if (url.includes("/api/user/quota")) {
        return { ok: true, json: async () => ({ ok: true, ...quotaData }) } as Response;
      }
      if (url === "/api/analytics/events") {
        return { ok: true } as Response;
      }
      if (url.includes("/validate-promo")) {
        return { ok: true, json: async () => ({ valid: true, code: "PARTNER10", name: "Partner", discount_percent: 10 }) } as Response;
      }
      if (url.includes("/easykash/create")) {
        return { ok: false, status: 400, json: async () => ({ detail: "Offline fixture" }) } as Response;
      }
      if (url === "/api/subscription/trial") {
        const expiresAt = new Date(Date.now() + 3 * 86_400_000).toISOString();
        quotaData = { plan: { is_trial: true, is_pro: true, trial_expires_at: expiresAt } };
        if (rpcUnavailable) return { ok: false, status: 503, json: async () => ({ error: "Trial activation temporarily unavailable" }) } as Response;
        return { ok: true, json: async () => ({ success: true, expires_at: expiresAt }) } as Response;
      }
      throw new Error(`Unexpected request: ${url}`);
    });
    global.fetch = request as typeof fetch;
    return request as jest.Mock;
  }

  it("offers an expired account its monthly Chat plan and sends an order only after confirmation", async () => {
    window.history.replaceState(null, "", "/pricing?plan=chat_only&months=1&market=egx&from=trial_expired_inline");
    const request = mockTrialPricing({}, {
      plan: { trial_expires_at: new Date(Date.now() - 3600000).toISOString(), is_trial: false },
      quota: { chat_messages: { used: 3 } },
    });
    const { unmount } = render(<PricingClient />);
    const guide = await screen.findByRole("region", { name: "Your Pro trial ended" });
    expect(within(guide).getByText(/You’ve used ARTORO Chat on this account/)).toBeTruthy();
    const tracking = () => request.mock.calls.filter(([url]) => url === "/api/analytics/events")
      .map(([, init]) => JSON.parse(init.body).metadata);
    const orderRequests = () => request.mock.calls.filter(([url]) => url === "/api/payment/easykash/create");
    await waitFor(() => expect(tracking()).toEqual([{ feature: "trial_journey", action: "pricing_view", stage: "expired", market: "egx" }]));
    expect(orderRequests()).toHaveLength(0);
    fireEvent.click(within(guide).getByRole("button", { name: "Review ARTORO Chat for 1 Month, 100 EGP" }));
    await screen.findByText("ARTORO Chat · 1 Month · 100 EGP");
    expect(orderRequests()).toHaveLength(0);
    fireEvent.change(screen.getByLabelText("Mobile Number"), { target: { value: "٠١٠١٢٣٤٥٦٧٨" } });
    fireEvent.click(screen.getByRole("button", { name: /Proceed to Secure Checkout/ }));
    await waitFor(() => expect(orderRequests()).toHaveLength(1));
    expect(orderRequests()[0][1].headers).toMatchObject({
      Authorization: "Bearer synthetic-test-user", "x-egxbots-checkout-owner": "test-user",
    });
    expect(JSON.parse(orderRequests()[0][1].body)).toEqual({
      plan_id: "chat_only", duration_months: 1, market: "egx", mobile: "01012345678", promo_code: "",
    });
    expect(tracking().slice(1)).toEqual([
      ...["checkout_review", "easykash_continue"].map(action => ({
        feature: "trial_journey", action, stage: "expired", market: "egx", plan: "chat_only", duration_months: 1,
      })),
      { feature: "checkout", action: "checkout_blocked", reason: "rejected", market: "egx", plan: "chat_only", duration_months: 1 },
    ]);
    unmount();
    render(<PricingClient />);
    await screen.findByRole("region", { name: "Your Pro trial ended" });
    expect(tracking().filter(event => event.action === "pricing_view")).toHaveLength(1);
  });

  it("keeps manual edits over a late saved phone and clears private inputs on account changes", async () => {
    let finish!: (response: unknown) => void;
    mockReadPhone.mockReturnValueOnce(new Promise(resolve => { finish = resolve; }));
    window.history.replaceState(null, "", "/pricing?plan=chat_only&months=1&from=trial_expired_inline");
    const request = mockTrialPricing({}, {
      plan: { trial_expires_at: new Date(Date.now() - 3600000).toISOString(), is_trial: false },
    });
    const { rerender } = render(<PricingClient />);
    const guide = await screen.findByRole("region", { name: "Your Pro trial ended" });
    fireEvent.click(within(guide).getByRole("button", { name: /Review ARTORO Chat/ }));
    const field = await screen.findByLabelText("Mobile Number") as HTMLInputElement;
    fireEvent.change(field, { target: { value: "۰۱۰۱۲۳۴۵۶۷۸" } });
    await act(async () => { finish({ data: { whatsapp_number: "+201112345678" } }); });
    expect(field.value).toBe("01012345678");
    mockUser = { id: "another-customer" };
    rerender(<PricingClient />);
    const next = await screen.findByLabelText("Mobile Number") as HTMLInputElement;
    expect(next.value).toBe("");
    fireEvent.click(screen.getByRole("button", { name: /Proceed to Secure Checkout/ }));
    expect(next.getAttribute("aria-invalid")).toBe("true");
    expect(document.activeElement).toBe(next);
    const events = request.mock.calls.filter(([url]) => url === "/api/analytics/events")
      .map(([, init]) => JSON.parse(init.body).metadata);
    expect(events.some(e => e.reason === "missing_mobile")).toBe(true);
    expect(JSON.stringify(events)).not.toContain("12345678");
    expect(request.mock.calls.some(([url]) => String(url).includes("/easykash/create"))).toBe(false);
  });

  it("respects a requested duration and the configured Full Bundle founder and referral pricing", async () => {
    window.history.replaceState(null, "", "/pricing?plan=pro&months=6&ref=PARTNER10&from=trial_expired");
    mockTrialPricing({
      plans: [{ id: "pro", amount_egp: 50, days: 30 }, ...pricingPlans.slice(1)],
      founders: { is_grandfathered: true },
    }, {
      plan: { trial_expires_at: new Date(Date.now() - 3600000).toISOString(), is_trial: false },
      quota: { chat_messages: { used: 3 } },
    });
    render(<PricingClient />);
    const guide = await screen.findByRole("region", { name: "Your Pro trial ended" });
    const full = await within(guide).findByRole("button", { name: "Review Full Bundle for 6 Months, 270 EGP" });
    expect(within(guide).getAllByRole("button")[0]).toBe(full);
    expect(within(guide).getByRole("button", { name: "Review ARTORO Chat for 6 Months, 450 EGP" })).toBeTruthy();
    fireEvent.click(full);
    await screen.findByText("Full Bundle · 6 Months · 270 EGP");
  });

  it.each(["signup_tg_trial_nudge", "trial_offer", "chat_free_offer"])("offers explicit trial activation before pricing comparison from %s", async (source) => {
    window.history.replaceState(null, "", `/pricing?plan=pro&months=1&from=${source}`);
    const request = mockTrialPricing({}, { plan: { trial_eligible: true, is_pro: false } });
    render(<PricingClient />);
    const start = await screen.findByRole("button", { name: "Start 3-Day Free Trial" });
    const comparison = screen.getByRole("region", { name: "Compare plans at a glance" });
    expect(start.compareDocumentPosition(comparison) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    const trialRequests = () => request.mock.calls.filter(([url]) => url === "/api/subscription/trial");
    expect(trialRequests()).toHaveLength(0);
    fireEvent.click(start);
    await screen.findByText("Your Pro trial is active");
    expect(trialRequests()).toHaveLength(1);
    expect(request.mock.calls.some(([url]) => url === "/api/payment/easykash/create")).toBe(false);
  });

  it("recovers activation from verified quota even when the trial RPC returned an error", async () => {
    sessionStorage.clear();
    window.history.replaceState(null, "", "/pricing?from=trial_offer");
    const request = mockTrialPricing({}, { plan: { trial_eligible: true, is_pro: false } }, true);
    render(<PricingClient />);
    fireEvent.click(await screen.findByRole("button", { name: "Start 3-Day Free Trial" }));
    await screen.findByText("Your Pro trial is active");
    expect(request.mock.calls.some(([url, init]) => url === "/api/analytics/events" &&
      JSON.parse(init.body).metadata.action === "offer_activate" && JSON.parse(init.body).path === "/pricing")).toBe(true);
    expect(request.mock.calls.filter(([url]) => url === "/api/subscription/trial")).toHaveLength(1);
    expect(request.mock.calls.some(([url]) => url === "/api/payment/easykash/create")).toBe(false);
  });

  it("discards a former account’s delayed quota and private price after account switch", async () => {
    window.history.replaceState(null, "", "/pricing?plan=pro&months=1&from=trial_expired");
    const past = new Date(Date.now() - 3600000).toISOString();
    let finishFirstQuota: (response: Response) => void = () => {};
    const firstQuota = new Promise<Response>(resolve => { finishFirstQuota = resolve; });
    let firstQuotaRequested = false;
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/easykash/config")) {
        const firstAccount = mockUser?.id === "test-user";
        const plans = firstAccount ? [{ id: "pro", amount_egp: 50 }, ...pricingPlans.slice(1)] : pricingPlans;
        return { ok: true, json: async () => ({ enabled: true, plans }) } as Response;
      }
      if (url.includes("/user/quota")) {
        if (mockUser?.id === "test-user") {
          firstQuotaRequested = true;
          return firstQuota;
        }
        return { ok: true, json: async () => ({ plan: { is_pro: false, has_paid_before: true, trial_expires_at: past } }) } as Response;
      }
      throw new Error(`Unexpected request: ${url}`);
    }) as typeof fetch;

    const { rerender } = render(<PricingClient />);
    await waitFor(() => expect(firstQuotaRequested).toBe(true));
    mockUser = { id: "paid-before" };
    rerender(<PricingClient />);
    await act(async () => {
      finishFirstQuota({ ok: true, json: async () => ({ plan: { is_trial: false, trial_expires_at: past } }) } as Response);
    });
    const comparison = await screen.findByRole("region", { name: "Compare plans at a glance" });
    expect(within(comparison).getByText(/^135\b/)).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Your Pro trial ended" })).toBeNull();
    expect((global.fetch as jest.Mock).mock.calls.some(([url]) => url === "/api/analytics/events")).toBe(false);
  });

  it("aborts an in-flight activation on account switch and keeps the previous account’s invitation private", async () => {
    window.history.replaceState(null, "", "/pricing?plan=pro&months=1&from=signup_tg_trial_nudge");
    const request = mockTrialPricing({}, { plan: { trial_eligible: true, is_pro: false } });
    const baseRequest = request.getMockImplementation()!;
    let resolveActivation: (response: Response) => void = () => {};
    const pendingActivation = new Promise<Response>(resolve => { resolveActivation = resolve; });
    request.mockImplementation((input, init) => input === "/api/subscription/trial" ? pendingActivation : baseRequest(input, init));
    const success = jest.fn();
    window.addEventListener(TRIAL_SUCCESS_EVENT, success);
    try {
      const { rerender } = render(<PricingClient />);
      const activate = await screen.findByRole("button", { name: "Start 3-Day Free Trial" });
      fireEvent.click(activate);
      fireEvent.click(activate);
      const trialRequests = () => request.mock.calls.filter(([url]) => url === "/api/subscription/trial");
      await waitFor(() => expect(trialRequests()).toHaveLength(1));
      const { signal } = trialRequests()[0][1];
      expect(signal.aborted).toBe(false);

      mockUser = { id: "different-account" };
      rerender(<PricingClient />);
      expect(signal.aborted).toBe(true);
      await act(async () => {
        resolveActivation({
          ok: true,
          json: async () => ({ success: true, invite_link: "https://t.me/+fixture-invite" }),
        } as Response);
      });
      const nextActivate = await screen.findByRole("button", { name: "Start 3-Day Free Trial" });
      expect(nextActivate).toHaveProperty("disabled", false);
      expect(screen.queryByText("Your Pro trial is active")).toBeNull();
      expect(sessionStorage.getItem("egxbots_trial_autostart_v1")).toBeNull();
      expect(success).not.toHaveBeenCalled();
      expect(trialRequests()).toHaveLength(1);
    } finally {
      window.removeEventListener(TRIAL_SUCCESS_EVENT, success);
    }
  });

  it("preserves safe trial intent through login without starting a trial after sign-in", async () => {
    mockUser = null;
    window.history.replaceState(null, "", "/pricing?plan=pro&months=1&from=signup_tg_trial_nudge&start_trial=1");
    const request = mockTrialPricing({}, { plan: { trial_eligible: true, is_pro: false } });
    const { rerender } = render(<PricingClient />);
    fireEvent.click(await screen.findByRole("button", { name: "Start 3-Day Free Trial" }));
    const login = new URL(mockPush.mock.calls[0][0], window.location.origin);
    expect(login.pathname).toBe("/login");
    expect(login.searchParams.get("redirect")).toBe("/pricing?plan=pro&months=1&from=signup_tg_trial_nudge");
    mockUser = { id: "signed-in-account" };
    rerender(<PricingClient />);
    await screen.findByRole("button", { name: "Start 3-Day Free Trial" });
    expect(request.mock.calls.some(([url]) => url === "/api/subscription/trial")).toBe(false);
  });
});
