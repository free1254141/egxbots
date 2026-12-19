/** Trial engagement measurement; never includes query or reply contents. */
export type VerifiedWebReply = {
  owner: string;
  sessionId: string;
  messageId: string;
  completedAt: number;
};

export function hasVerifiedAnswerOutcome(payload: unknown): boolean {
  if (typeof payload !== "object" || !payload) return false;
  const result = payload as Record<string, unknown>;
  return result.answer_outcome === "answer" && result.answer_outcome_version === 1 &&
    !result.error && !result.vision_error && !result.graceful_fallback;
}

export function activeTrialExpiry(plan: unknown, now: number): number | null {
  if (typeof plan !== "object" || !plan) return null;
  const record = plan as Record<string, unknown>;
  if (record.is_trial !== true || record.has_paid_subscription === true || record.has_paid_before === true ||
    typeof record.trial_expires_at !== "string") return null;
  const end = Date.parse(record.trial_expires_at);
  return Number.isFinite(end) && end > now ? end : null;
}

export function canObserveVerifiedReply(
  reply: VerifiedWebReply | null | undefined, owner: string | undefined, sessionId: string | null, now: number,
): reply is VerifiedWebReply {
  return Boolean(reply && owner && sessionId && reply.owner === owner && reply.sessionId === sessionId &&
    reply.messageId && now - reply.completedAt >= 0 && now - reply.completedAt < 10 * 60_000);
}

export const TRIAL_VISIBLE_REPLY_EVENT = {
  event_name: "feature_use",
  path: "/chat",
  metadata: { feature: "trial_journey", action: "first_reply_visible", version: 1 },
} as const;

/** Observe the live bubble itself; no fallback based on mount or document focus alone. */
export function observeReplyInViewport(
  target: Element, root: Element, onVisible: (stillVisible: () => boolean) => void,
  doc: Pick<Document, "visibilityState" | "addEventListener" | "removeEventListener"> = document,
  Observer: typeof IntersectionObserver = IntersectionObserver,
): () => void {
  let active = true;
  let intersects = false;
  const visible = () => active && intersects && doc.visibilityState === "visible";
  const observer = new Observer(entries => {
    const entry = entries.find(item => item.target === target);
    if (!entry) return;
    intersects = entry.isIntersecting && entry.intersectionRatio >= 0.01;
    if (visible()) onVisible(visible);
  }, { root, threshold: 0.01 });
  const onVisibility = () => {
    intersects = false;
    if (doc.visibilityState === "visible") {
      observer.unobserve(target);
      observer.observe(target);
    }
  };
  observer.observe(target);
  doc.addEventListener("visibilitychange", onVisibility);
  return () => {
    active = false;
    observer.disconnect();
    doc.removeEventListener("visibilitychange", onVisibility);
  };
}
