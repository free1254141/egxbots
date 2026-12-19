import { trackEvent } from "@/lib/gtm";

export const PARTNER_FUNNEL_EVENTS = [
  "b2b_trial_requested",
  "b2b_trial_issued",
  "b2b_trial_failed",
  "b2b_telegram_opened",
  "affiliate_link_copied",
  "affiliate_share_opened",
  "affiliate_discount_applied",
  "affiliate_checkout_started",
] as const;

type PartnerFunnelEvent = (typeof PARTNER_FUNNEL_EVENTS)[number];

export function trackPartnerStep(
  event: PartnerFunnelEvent,
  metadata: Record<string, string | number | boolean> = {},
  signedIn = true,
): void {
  trackEvent(event, metadata);
  if (!signedIn || typeof window === "undefined") return;

  void fetch("/api/analytics/events", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    keepalive: true,
    body: JSON.stringify({ event_name: event, path: window.location.pathname, metadata }),
  }).catch(() => {});
}
