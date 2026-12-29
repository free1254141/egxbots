/**
 * Trial activation onboarding.
 *
 * Carries an optional draft suggestion. Only an explicit chat action consumes
 * it; the user reviews and sends the message themselves.
 */

export const TRIAL_AUTOSTART_EVENT = "trial-autostart";
export const TRIAL_SUCCESS_EVENT = "trial-success-modal";
export const OPEN_TRIAL_SETUP_EVENT = "egxbots:open-trial-setup";
export const ONBOARDING_CHAT_DRAFT_EVENT = "egxbots:onboarding-chat-draft";
export const TRIAL_CHAT_OFFER_SLOT = "trial-chat-offer";
export const TRIAL_CHAT_SLOT_CHANGED = "egxbots:trial-chat-slot-changed";

// React callback ref: the chat viewport may mount after the global offer.
export function notifyTrialChatSlot(node: HTMLDivElement | null): void {
  window.dispatchEvent(new CustomEvent(TRIAL_CHAT_SLOT_CHANGED, { detail: node }));
}

export type OnboardingChatDraft = { prompt: string; returnToPortfolio?: boolean };

export const ONBOARDING_STOCK_DRAFT = {
  ar: "ساعدني أقرأ تحليل سهم. اسألني عن رمز السهم، وبعدها اشرح الدعم والمقاومة واذكر تاريخ البيانات.",
  en: "Help me read a stock analysis. Ask me for the ticker, then explain support and resistance and give the data date.",
};

export const ONBOARDING_PORTFOLIO_DRAFT = {
  ar: "ساعدني أراجع محفظتي المسجلة: وضّح توزيع المراكز وتركّز المخاطر، واذكر تاريخ الأسعار.",
  en: "Review my saved portfolio. Explain position weights and concentration risk, and include the price date.",
};

export function openOnboardingChatDraft(detail: OnboardingChatDraft): void {
  window.dispatchEvent(new CustomEvent(ONBOARDING_CHAT_DRAFT_EVENT, { detail }));
}

export type TrialSuccessEventDetail = {
  invite_link?: string | null;
  expires_at?: string | null;
  telegram_sent?: boolean;
};

export function triggerTrialSuccessModal(detail: TrialSuccessEventDetail): void {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent(TRIAL_SUCCESS_EVENT, { detail }));
  }
}

const AUTOSTART_KEY = "egxbots_trial_autostart_v1";
const VARIANT_KEY = "egxbots_trial_variant_v1";

export type TrialPromptVariant = "A" | "B";

export const TRIAL_PROMPTS: Record<TrialPromptVariant, string> = {
  A: "اشرح لي إزاي أقرأ تحليل سهم، وإيه معنى الدعم والمقاومة وتاريخ البيانات",
  B: "اشرح لي مؤشرات تحليل الأسهم بلغة بسيطة، وحدود الاعتماد عليها",
};

export function isTrialPromptVariant(value: unknown): value is TrialPromptVariant {
  return value === "A" || value === "B";
}

/** Stable per-browser assignment so both prompts are measured on comparable users. */
export function pickTrialVariant(): TrialPromptVariant {
  try {
    const stored = localStorage.getItem(VARIANT_KEY);
    if (isTrialPromptVariant(stored)) return stored;
    const assigned: TrialPromptVariant = Math.random() < 0.5 ? "A" : "B";
    localStorage.setItem(VARIANT_KEY, assigned);
    return assigned;
  } catch {
    return "A";
  }
}

/** Record the pending autostart intent and return the assigned variant. */
export function prepareTrialAutostart(): TrialPromptVariant {
  const variant = pickTrialVariant();
  try {
    sessionStorage.setItem(AUTOSTART_KEY, JSON.stringify({
      variant,
      prompt: TRIAL_PROMPTS[variant],
      at: Date.now(),
    }));
  } catch {
    // Storage can be unavailable in private modes; the chat still opens normally.
  }
  return variant;
}

/** One-shot read: the intent is removed so a refresh cannot send it twice. */
export function consumeTrialAutostart(): { variant: TrialPromptVariant; prompt: string } | null {
  try {
    const raw = sessionStorage.getItem(AUTOSTART_KEY);
    if (!raw) return null;
    sessionStorage.removeItem(AUTOSTART_KEY);
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed.prompt !== "string" || !parsed.prompt.trim()) return null;
    return {
      variant: isTrialPromptVariant(parsed.variant) ? parsed.variant : "A",
      prompt: parsed.prompt,
    };
  } catch {
    return null;
  }
}

/** Drop a pending intent when activation did not succeed. */
export function clearTrialAutostart(): void {
  try {
    sessionStorage.removeItem(AUTOSTART_KEY);
  } catch {
    // ignore
  }
}

/** Replace the editable first question after a deliberate user choice. */
export function selectTrialGoal(prompt: string): void {
  try {
    sessionStorage.setItem(AUTOSTART_KEY, JSON.stringify({
      variant: pickTrialVariant(), prompt, at: Date.now(),
    }));
  } catch {
    // Storage may be unavailable in private browsing.
  }
}
