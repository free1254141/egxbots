import { computeDurationPlanPricing } from "../duration-pricing";
import { computeCheckoutPricing, type CheckoutMarket } from "../saudi-pricing";

type OfferScenario = {
  market: CheckoutMarket;
  plan: "pro" | "chat_only" | "vip_only";
  months: number;
  previouslyPaid?: boolean;
  founderAmount?: 50 | 100;
  promoPercent?: number;
  hasAffiliateReferral?: boolean;
};

// Review fixture only. Production pricing and checkout do not import this estimate.
function quoteScenario(scenario: OfferScenario) {
  const { market, plan, months, previouslyPaid, founderAmount, promoPercent = 0, hasAffiliateReferral } = scenario;
  const founderRate = plan === "pro" && founderAmount != null;
  const regularMonthly = plan === "pro" ? (founderAmount ?? 150) : 100;
  const eligible = market === "egx" && plan === "pro" && months === 1 &&
    !previouslyPaid && !founderRate && !promoPercent && !hasAffiliateReferral;
  const firstPayment = computeDurationPlanPricing(eligible ? 100 : regularMonthly, months, founderRate);
  return {
    offerApplied: eligible,
    days: firstPayment.days,
    chargeEgp: computeCheckoutPricing(firstPayment.totalEgp, promoPercent, market).chargeEgp,
    nextManualMonthlyChargeEgp: computeCheckoutPricing(regularMonthly, 0, market).chargeEgp,
  };
}

describe("proposed first-month Full Pro offer – offline review", () => {
  const newSubscriber = { market: "egx", plan: "pro", months: 1 } as const;

  it("models 100 EGP for 30 days and 150 EGP at the next manual monthly renewal", () => {
    expect(quoteScenario(newSubscriber)).toEqual({
      offerApplied: true, days: 30, chargeEgp: 100, nextManualMonthlyChargeEgp: 150,
    });
    expect(quoteScenario({ ...newSubscriber, previouslyPaid: true })).toEqual({
      offerApplied: false, days: 30, chargeEgp: 150, nextManualMonthlyChargeEgp: 150,
    });
  });

  it.each([
    [{ founderAmount: 50 }, 50],
    [{ founderAmount: 100 }, 100],
    [{ promoPercent: 10 }, 135],
    [{ hasAffiliateReferral: true }, 150],
    [{ market: "tasi" }, 191],
    [{ market: "uae" }, 195],
    [{ market: "qatar" }, 197],
    [{ plan: "chat_only" }, 100],
    [{ plan: "vip_only" }, 100],
    [{ months: 6 }, 750],
    [{ months: 12 }, 1350],
  ] as const)("keeps normal checkout pricing for %j", (scenario, chargeEgp) => {
    expect(quoteScenario({ ...newSubscriber, ...scenario })).toMatchObject({ offerApplied: false, chargeEgp });
  });
});
