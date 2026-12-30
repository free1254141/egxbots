import type { CheckoutMarket } from "@/lib/saudi-pricing";
import { hfAuthFetch } from "@/lib/hf-browser-client";

export type TrialJourneyPlan = {
  is_trial?: boolean;
  trial_eligible?: boolean;
  trial_expires_at?: string | null;
  is_pro?: boolean;
  has_chat_pro?: boolean;
  has_vip_access?: boolean;
  has_paid_subscription?: boolean;
  has_paid_before?: boolean;
  telegram_linked?: boolean;
};

export type TrialJourneyUsage = {
  chat_messages?: { used?: number };
  portfolio_stocks?: { used?: number };
};

export type TrialJourneySnapshot = {
  owner: string;
  plan: TrialJourneyPlan;
  quota?: TrialJourneyUsage;
};

export type TrialJourneyStage = "active" | "expiring" | "expired";
export type TrialRetailPlan = "chat_only" | "vip_only" | "pro";

export function isTrialRetailPlan(plan: string | null): plan is TrialRetailPlan {
  return plan === "pro" || plan === "chat_only" || plan === "vip_only";
}

export function trialJourney(plan: TrialJourneyPlan | null, now = Date.now()): { stage: TrialJourneyStage; expiresAt: number; remainingHours: number } | null {
  if (!plan?.trial_expires_at || (plan.has_paid_subscription === true || plan.has_paid_before === true)) return null;
  const expiresAt = Date.parse(plan.trial_expires_at);
  if (!Number.isFinite(expiresAt)) return null;
  // A paid entitlement must win over a historical trial row.
  if (!plan.is_trial && (plan.is_pro || plan.has_chat_pro || plan.has_vip_access)) return null;
  const remaining = expiresAt - now;
  return { stage: remaining <= 0 ? "expired" : remaining <= 86400000 ? "expiring" : "active", expiresAt, remainingHours: Math.max(0, Math.ceil(remaining / 3600000)) };
}

export function trialPlanSuggestion(snapshot: TrialJourneySnapshot, market: CheckoutMarket): TrialRetailPlan {
  const usedChat = (snapshot.quota?.chat_messages?.used ?? 0) > 0;
  const hasPortfolio = (snapshot.quota?.portfolio_stocks?.used ?? 0) > 0;
  return usedChat || hasPortfolio || market === "uae" || market === "qatar" ? "chat_only" : "pro";
}

export function trialUsageNote(snapshot: TrialJourneySnapshot, isAr: boolean): string | null {
  const portfolioSize = snapshot.quota?.portfolio_stocks?.used;
  if (typeof portfolioSize === "number" && Number.isSafeInteger(portfolioSize) && portfolioSize > 0) {
    const count = portfolioSize.toLocaleString(isAr ? "ar-EG" : "en-GB");
    return isAr ? `في محفظة المتابعة عندك ${count} من الأسهم المحفوظة.` : `Your portfolio tracks ${count} ${portfolioSize === 1 ? "stock" : "stocks"}.`;
  }
  if ((snapshot.quota?.chat_messages?.used ?? 0) > 0) {
    return isAr ? "سبق واستخدمت شات ARTORO على الحساب ده." : "You’ve used ARTORO Chat on this account.";
  }
  if (snapshot.plan.telegram_linked === true) {
    return isAr ? "حسابك مربوط بتليجرام." : "Your Telegram account is linked.";
  }
  return null;
}

export function formatTrialDeadline(expiresAt: number, isAr: boolean): string {
  return new Intl.DateTimeFormat(isAr ? "ar-EG" : "en-GB", {
    timeZone: "Africa/Cairo", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit",
  }).format(expiresAt);
}

export function trackTrialJourney(
  action: "try_chat" | "upgrade" | "pricing_view" | "checkout_review" | "easykash_continue",
  path: string,
  details: { stage: TrialJourneyStage; market: CheckoutMarket; plan?: TrialRetailPlan; duration_months?: number },
): void {
  void hfAuthFetch("/api/analytics/events", {
    method: "POST", headers: { "content-type": "application/json" }, keepalive: true,
    body: JSON.stringify({ event_name: "feature_use", path, metadata: { feature: "trial_journey", action, ...details } }),
  }, { requireToken: true }).catch(() => {});
}

/** Client-reported offer interactions, at most once per action/placement per tab/account. */
export function trackTrialOffer(
  owner: string,
  action: "offer_rendered" | "offer_activate" | "offer_dismiss" | "offer_error" | "offer_pricing" | "offer_reopen",
  placement: "page" | "chat" | "dialog" | "pricing",
  reason?: "quota_unavailable" | "activation_rejected" | "activation_unavailable" | "network",
): void {
  const key = `egxbots_trial_offer_event:${owner}:${action}:${placement}` + (reason ? ":" + reason : "");
  try {
    if (sessionStorage.getItem(key)) return;
    sessionStorage.setItem(key, "1");
  } catch { /* Private browsing: interaction still works. */ }
  const release = () => {
    try { sessionStorage.removeItem(key); } catch { /* Storage unavailable. */ }
  };
  const path = placement === "pricing" ? "/pricing" : placement === "chat" ? "/chat" : "/";
  void hfAuthFetch("/api/analytics/events", {
    method: "POST", headers: { "content-type": "application/json" }, keepalive: true,
    body: JSON.stringify({ event_name: "feature_use", path, metadata: { feature: "trial_journey", action, placement, reason } }),
  }, { requireToken: true }).then(response => {
    if (!response.ok || response.status === 202) release();
  }).catch(release);
}
