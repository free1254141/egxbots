import {
  B2B_ANNUAL_DISCOUNT_PCT,
  B2B_MAX_MONTHLY_EGP,
  B2B_MIN_MONTHLY_EGP,
  B2B_TIERS,
  B2B_TIER_PRICE_EGP,
  b2bAnnualAmountEgp,
  toB2BDisplayAmount,
} from "@/lib/b2b-plans";

describe("B2B repricing (Dec 2026)", () => {
  it("monthly tiers are 1500/3000/6000 EGP", () => {
    expect(B2B_TIERS.map((t) => t.amount_egp)).toEqual([1500, 3000, 6000]);
    expect(B2B_TIER_PRICE_EGP).toEqual({
      b2b_starter: 1500,
      b2b_pro: 3000,
      b2b_enterprise: 6000,
    });
    expect(B2B_MIN_MONTHLY_EGP).toBe(1500);
    expect(B2B_MAX_MONTHLY_EGP).toBe(6000);
  });

  it("annual prepaid is 20% off 12 months", () => {
    expect(B2B_ANNUAL_DISCOUNT_PCT).toBe(20);
    expect(B2B_TIERS.map((t) => t.annual_amount_egp)).toEqual([14400, 28800, 57600]);
    for (const tier of B2B_TIERS) {
      expect(tier.annual_amount_egp).toBe(b2bAnnualAmountEgp(tier.amount_egp));
      expect(tier.annual_amount_egp).toBeLessThan(tier.amount_egp * 12);
    }
  });

  it("gulf display converts monthly and annual", () => {
    expect(B2B_TIERS.map((t) => toB2BDisplayAmount(t.amount_egp, true))).toEqual([150, 300, 600]);
    expect(B2B_TIERS.map((t) => toB2BDisplayAmount(t.annual_amount_egp, true))).toEqual([1440, 2880, 5760]);
    expect(toB2BDisplayAmount(3000, false)).toBe(3000);
  });
});
