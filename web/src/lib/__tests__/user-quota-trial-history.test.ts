jest.mock("../supabase/server", () => ({ createSupabaseServerClient: jest.fn() }));
jest.mock("../supabase/route-data", () => ({ getSupabaseServiceClient: jest.fn() }));

import type { NextRequest } from "next/server";
import { createSupabaseServerClient } from "../supabase/server";
import { getSupabaseServiceClient } from "../supabase/route-data";
import { trialJourney } from "../trial-journey";
import { GET } from "../../app/api/user/quota/route";

function query(data: unknown) {
  const result = { data, error: null };
  const chain: Record<string, unknown> = {};
  for (const method of ["select", "eq", "in", "order", "limit"]) chain[method] = () => chain;
  chain.maybeSingle = async () => result;
  chain.then = (resolve: (value: typeof result) => void) => Promise.resolve(result).then(resolve);
  return chain;
}

describe("Next.js user quota trial history", () => {
  it.each([
    { status: null, provider: null, order: true, hasPaidSubscription: false, hasPaidBefore: true },
    { status: "active", provider: "easykash", order: false, hasPaidSubscription: true, hasPaidBefore: false },
    { status: "trialing", provider: "trial", order: false, hasPaidSubscription: false, hasPaidBefore: false },
    { status: "active", provider: "trial", order: false, hasPaidSubscription: false, hasPaidBefore: false },
  ])("reports paid history for status $status, provider $provider and approved order $order", async ({ status, provider, order, hasPaidBefore, hasPaidSubscription }) => {
    const user = { id: "fixture-account" };
    const from = (table: string) => {
      if (table === "subscriptions") return query(status ? [{ plan_id: "pro", status, provider, current_period_end: future }] : []);
      if (table === "subscription_trials") return query({ expires_at: provider === "trial" ? future : past });
      if (table === "local_payment_orders") return query(order ? [{ id: "approved-order" }] : []);
      if (table === "profiles") return query(null);
      return query([]);
    };
    const future = new Date(Date.now() + 3600000).toISOString();
    const past = new Date(Date.now() - 3600000).toISOString();
    (createSupabaseServerClient as jest.Mock).mockResolvedValue({
      auth: { getUser: async () => ({ data: { user } }) }, from,
    });
    (getSupabaseServiceClient as jest.Mock).mockReturnValue({ from, rpc: async () => ({ data: 0 }) });

    const response = await GET(new Request("http://localhost/api/user/quota") as NextRequest);
    expect(response.status).toBe(200);
    expect(response.headers.get("cache-control")).toContain("private, no-store");
    const { plan } = await response.json();
    expect(plan).toMatchObject({ has_paid_before: hasPaidBefore, has_paid_subscription: hasPaidSubscription });
    expect(trialJourney(plan)?.stage ?? null).toBe(provider === "trial" ? "expiring" : null);
  });
});
