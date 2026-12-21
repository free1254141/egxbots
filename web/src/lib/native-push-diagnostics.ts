import { createHash } from "node:crypto";

/**
 * Device-journey diagnostics for native Android push.
 *
 * One row per (install, stage, failure code) in public.market_cache
 * (country "ARTORO_PUSH_JOURNEY"), so the admin funnel counts distinct
 * installs that reached each stage instead of raw event volume. Rows never
 * contain FCM tokens, enrollment grants, device secrets or user ids: the
 * client sends a random install/visitor id and only its hash is stored.
 */

export const PUSH_FAILURE_CODES = [
  "PERMISSION_DENIED",
  "NOTIFICATIONS_DISABLED",
  "PLAY_SERVICES_MISSING",
  "TOKEN_TIMEOUT",
  "TOKEN_FETCH_FAILED",
  "BRIDGE_TIMEOUT",
  "AUTH_REQUIRED",
  "GRANT_EXPIRED",
  "DATABASE_WRITE_FAILED",
  "ACCOUNT_OPT_OUT",
  "TOKEN_UNREGISTERED",
  "NETWORK_ERROR",
  "ENROLLMENT_DISABLED",
  "SUPERSEDED",
] as const;
export type PushFailureCode = (typeof PUSH_FAILURE_CODES)[number];

export const JOURNEY_EVENTS = [
  "app_first_open",
  "native_ready",
  "signed_in",
  "permission_requested",
  "permission_granted",
  "permission_denied",
  "notifications_disabled",
  "token_requested",
  "token_received",
  "token_failed",
  "token_refreshed",
  "grant_issued",
  "grant_failed",
  "registration_started",
  "registration_succeeded",
  "registration_failed",
  "linked",
  "native_timeout",
  "network_error",
  "device_unregistered",
] as const;
export type JourneyEvent = (typeof JOURNEY_EVENTS)[number];

export const JOURNEY_COUNTRY = "ARTORO_PUSH_JOURNEY";
const JOURNEY_KEY_PREFIX = "artoro_push_journey_";
const VISITOR_ID = /^[A-Za-z0-9_-]{8,64}$/;

const failureCodes = new Set<string>(PUSH_FAILURE_CODES);
const journeyEvents = new Set<string>(JOURNEY_EVENTS);

export function isPushFailureCode(value: unknown): value is PushFailureCode {
  return typeof value === "string" && failureCodes.has(value);
}

export function isJourneyEvent(value: unknown): value is JourneyEvent {
  return typeof value === "string" && journeyEvents.has(value);
}

/** Failures worth an automatic retry once connectivity/login returns. */
export const TRANSIENT_FAILURE_CODES: ReadonlySet<string> = new Set([
  "NETWORK_ERROR",
  "TOKEN_TIMEOUT",
  "TOKEN_FETCH_FAILED",
  "BRIDGE_TIMEOUT",
  "DATABASE_WRITE_FAILED",
  "GRANT_EXPIRED",
]);

const sha = (value: string) => createHash("sha256").update(value).digest("hex");

export type JourneyRecord = {
  event: JourneyEvent;
  code?: PushFailureCode;
  visitor: string;
  at: string;
};

/**
 * Validate and store one journey stage. Returns false for anything outside
 * the allowlists so a diagnostic write can never smuggle free-form data
 * (tokens, grants, messages) into the log.
 */
export async function recordJourneyEvent(
  db: any,
  input: { visitorId: unknown; event: unknown; code?: unknown },
): Promise<boolean> {
  if (typeof input.visitorId !== "string" || !VISITOR_ID.test(input.visitorId)) return false;
  if (!isJourneyEvent(input.event)) return false;
  if (input.code !== undefined && input.code !== null && !isPushFailureCode(input.code)) return false;
  const visitor = sha(input.visitorId).slice(0, 24);
  const code = isPushFailureCode(input.code) ? input.code : undefined;
  const now = new Date().toISOString();
  const payload: JourneyRecord = {
    event: input.event,
    ...(code ? { code } : {}),
    visitor,
    at: now,
  };
  const { error } = await db.from("market_cache").upsert({
    cache_key: JOURNEY_KEY_PREFIX + sha(`${visitor}|${input.event}|${code || ""}`).slice(0, 40),
    country: JOURNEY_COUNTRY,
    payload,
    computed_at: now,
  }, { onConflict: "cache_key,country" });
  return !error;
}

export type JourneySummary = {
  stages: Record<string, number>;
  failures: Record<string, number>;
  installs: number;
};

/** Count distinct installs per stage from stored journey payloads. */
export function summarizeJourney(rows: Array<{ payload?: unknown }>): JourneySummary {
  const stages: Record<string, Set<string>> = {};
  const failures: Record<string, Set<string>> = {};
  const installs = new Set<string>();
  for (const row of rows || []) {
    const payload = row?.payload as Partial<JourneyRecord> | null;
    if (!payload || typeof payload !== "object") continue;
    if (!isJourneyEvent(payload.event) || typeof payload.visitor !== "string") continue;
    installs.add(payload.visitor);
    (stages[payload.event] ||= new Set()).add(payload.visitor);
    if (isPushFailureCode(payload.code)) {
      (failures[payload.code] ||= new Set()).add(payload.visitor);
    }
  }
  const counts = (map: Record<string, Set<string>>) =>
    Object.fromEntries(Object.entries(map).map(([key, set]) => [key, set.size]));
  return { stages: counts(stages), failures: counts(failures), installs: installs.size };
}
