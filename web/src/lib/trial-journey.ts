export type TrialJourneyPlan = {
  is_trial?: boolean;
  trial_expires_at?: string | null;
  is_pro?: boolean;
  has_chat_pro?: boolean;
  has_vip_access?: boolean;
  has_paid_subscription?: boolean;
  has_paid_before?: boolean;
};
export type TrialJourneyStage = "active" | "expiring" | "expired";
export function trialJourney(plan: TrialJourneyPlan | null, now = Date.now()): { stage: TrialJourneyStage; expiresAt: number; remainingHours: number } | null {
  if (!plan?.trial_expires_at || (plan.has_paid_subscription === true || plan.has_paid_before === true)) return null;
  const expiresAt = Date.parse(plan.trial_expires_at);
  if (!Number.isFinite(expiresAt)) return null;
  // A paid entitlement must win over a historical trial row.
  if (!plan.is_trial && (plan.is_pro || plan.has_chat_pro || plan.has_vip_access)) return null;
  const remaining = expiresAt - now;
  return { stage: remaining <= 0 ? "expired" : remaining <= 86400000 ? "expiring" : "active", expiresAt, remainingHours: Math.max(0, Math.ceil(remaining / 3600000)) };
}
