import { createHash } from "node:crypto";
import { sanitizeDeviceInfo, type PushDeviceInfo } from "./native-push-device";

export { sanitizeDeviceInfo, type PushDeviceInfo };

/**
 * Device-journey diagnostics for native Android push.
 *
 * Two stores, written together:
 *
 * 1. Funnel counter (always available): one row per (install, stage,
 *    failure code) in public.market_cache (country "ARTORO_PUSH_JOURNEY"),
 *    so the admin funnel counts distinct installs that reached each stage
 *    instead of raw event volume. A repeat of the same stage overwrites
 *    `at` (and refreshes the device facts) but never double-counts.
 * 2. Attempt history (append): public.artoro_push_diagnostic_attempts,
 *    created by supabase/migrations/20261221120000_*.sql. Repeats of the
 *    same (install, stage, code) inside one 15-minute dedupe window fold
 *    into a single row with an incremented counter (see the
 *    artoro_push_record_attempt RPC, which also caps rows per install and
 *    prunes rows older than 90 days), so history survives without the
 *    table growing per retry.
 *
 * Until that migration is applied the RPC simply errors and is ignored:
 * the funnel counter keeps working exactly as before and no diagnostic
 * write fails because the history table is missing.
 *
 * Rows never contain FCM tokens, enrollment grants, device secrets or user
 * ids: the client sends a random install/visitor id and only its hash is
 * stored. Device facts are the allowlisted app/Android version and phone
 * make/model from native-push-device.ts; old APKs and web clients that
 * send none keep working (the fields are optional everywhere).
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
  // Bridge transport failures (native side): relationship validation or
  // the postMessage channel itself never came up, so no ready message
  // could reach the web layer.
  "VALIDATION_FAILED",
  "CHANNEL_REFUSED",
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
  // Silent-exit reasons from the web bridge sync: every path that used to
  // return without requesting enrollment now leaves a recorded reason, so
  // an unlinked device is diagnosable from the attempt history alone.
  "local_opt_out",
  "bridge_not_ready",
  "signing_out",
  "signout_stuck_recovered",
  "sync_paused",
  "already_linked",
  "signed_out",
  // Bridge transport stages, reported by the APK (validation/channel/ack)
  // and by the web layer when it captures the MessagePort. Without these
  // a ready message that never reaches React is invisible server-side:
  // native_ready fires from onLaunch regardless of the channel.
  "bridge_validation_ok",
  "bridge_validation_failed",
  "bridge_channel_ready",
  "bridge_channel_refused",
  "bridge_port_captured",
  "bridge_ready_acked",
  "bridge_announce_exhausted",
] as const;
export type JourneyEvent = (typeof JOURNEY_EVENTS)[number];

export const JOURNEY_COUNTRY = "ARTORO_PUSH_JOURNEY";
/** Append-only attempt history; may not exist until the migration runs. */
export const ATTEMPTS_TABLE = "artoro_push_diagnostic_attempts";
export const ATTEMPTS_RPC = "artoro_push_record_attempt";
/** Repeats inside this window fold into one attempt row + counter. The SQL
 * RPC owns the bucketing; this constant documents the contract. */
export const ATTEMPT_DEDUPE_WINDOW_MINUTES = 15;
const JOURNEY_KEY_PREFIX = "artoro_push_journey_";
const VISITOR_ID = /^[A-Za-z0-9_-]{8,64}$/;

/**
 * Routine success stages the APK/web bridge re-report on every page load.
 * They flooded the DB (~7.9k RPC calls/day from 5 installs, each event =
 * market_cache upsert + attempt RPC), so repeats from the same install
 * inside the dedupe window are throttled server-side: the first report is
 * stored, repeats write nothing. Failure stages are never throttled --
 * their attempt counts are the diagnostic signal. In-memory per server
 * instance; across instances the RPC dedupe window still folds repeats.
 */
export const ROUTINE_JOURNEY_EVENTS: ReadonlySet<JourneyEvent> = new Set([
  "bridge_validation_ok",
  "bridge_channel_ready",
  "bridge_port_captured",
  "bridge_ready_acked",
  "already_linked",
]);
const routineLastRecorded = new Map<string, number>();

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
  device?: PushDeviceInfo;
};

/**
 * Best-effort append to the attempt history. Any failure — table/RPC not
 * installed yet, transient DB error, a db stub without rpc() — is swallowed
 * so enrollment and the funnel counter never depend on the history store.
 */
async function recordAttempt(
  db: any,
  visitor: string,
  event: JourneyEvent,
  code: PushFailureCode | undefined,
  device: PushDeviceInfo | undefined,
): Promise<void> {
  try {
    if (typeof db?.rpc !== "function") return;
    await db.rpc(ATTEMPTS_RPC, {
      p_visitor_hash: visitor,
      p_event: event,
      p_code: code || "",
      p_app_version: device?.app_version ?? null,
      p_app_version_code: device?.app_version_code ?? null,
      p_android_version: device?.android_version ?? null,
      p_android_sdk: device?.android_sdk ?? null,
      p_manufacturer: device?.manufacturer ?? null,
      p_model: device?.model ?? null,
    });
  } catch {
    // History is diagnostics only; the funnel counter above is the record
    // that must not be lost, and it has already been written.
  }
}

/**
 * Validate and store one journey stage. Returns false for anything outside
 * the allowlists so a diagnostic write can never smuggle free-form data
 * (tokens, grants, messages) into the log. Invalid device facts are dropped
 * field-by-field instead of rejecting the stage, so a future APK sending a
 * new model string can never break diagnostics for that install.
 */
export async function recordJourneyEvent(
  db: any,
  input: { visitorId: unknown; event: unknown; code?: unknown; device?: unknown },
): Promise<boolean> {
  if (typeof input.visitorId !== "string" || !VISITOR_ID.test(input.visitorId)) return false;
  if (!isJourneyEvent(input.event)) return false;
  if (input.code !== undefined && input.code !== null && !isPushFailureCode(input.code)) return false;
  const visitor = sha(input.visitorId).slice(0, 24);
  const code = isPushFailureCode(input.code) ? input.code : undefined;
  let throttleKey: string | null = null;
  if (!code && ROUTINE_JOURNEY_EVENTS.has(input.event)) {
    throttleKey = `${visitor}|${input.event}`;
    const last = routineLastRecorded.get(throttleKey) || 0;
    const nowMs = Date.now();
    if (nowMs - last < ATTEMPT_DEDUPE_WINDOW_MINUTES * 60_000) return true;
    routineLastRecorded.set(throttleKey, nowMs);
    if (routineLastRecorded.size > 5000) {
      for (const [key, at] of routineLastRecorded) {
        if (nowMs - at >= ATTEMPT_DEDUPE_WINDOW_MINUTES * 60_000) {
          routineLastRecorded.delete(key);
        }
      }
    }
  }
  const device = sanitizeDeviceInfo(input.device);
  const now = new Date().toISOString();
  const payload: JourneyRecord = {
    event: input.event,
    ...(code ? { code } : {}),
    visitor,
    at: now,
    ...(device ? { device } : {}),
  };
  const { error } = await db.from("market_cache").upsert({
    cache_key: JOURNEY_KEY_PREFIX + sha(`${visitor}|${input.event}|${code || ""}`).slice(0, 40),
    country: JOURNEY_COUNTRY,
    payload,
    computed_at: now,
  }, { onConflict: "cache_key,country" });
  if (error) {
    // A failed write must not throttle the next retry.
    if (throttleKey) routineLastRecorded.delete(throttleKey);
    return false;
  }
  await recordAttempt(db, visitor, input.event, code, device);
  return true;
}

export type PushAttempt = {
  visitor: string;
  event: JourneyEvent;
  code?: PushFailureCode;
  device?: PushDeviceInfo;
  attempt_count: number;
  first_at: string;
  last_at: string;
};

/**
 * Recent attempt history for the admin panel, newest first. Returns
 * `available: false` (never throws) when the attempts table has not been
 * installed yet, so the panel can say so instead of failing to load.
 */
export async function listRecentAttempts(
  db: any,
  limit = 100,
): Promise<{ available: boolean; recent: PushAttempt[] }> {
  try {
    const { data, error } = await db.from(ATTEMPTS_TABLE)
      .select("visitor_hash,event,code,app_version,app_version_code,android_version,android_sdk,manufacturer,model,attempt_count,first_at,last_at")
      .order("last_at", { ascending: false })
      .limit(Math.max(1, Math.min(limit, 200)));
    if (error || !Array.isArray(data)) return { available: false, recent: [] };
    const recent: PushAttempt[] = [];
    for (const row of data) {
      if (!row || typeof row !== "object" || !isJourneyEvent(row.event)
          || typeof row.visitor_hash !== "string") continue;
      const device = sanitizeDeviceInfo(row);
      recent.push({
        visitor: row.visitor_hash,
        event: row.event,
        ...(isPushFailureCode(row.code) ? { code: row.code } : {}),
        ...(device ? { device } : {}),
        attempt_count: Number.isInteger(row.attempt_count) && row.attempt_count > 0
          ? row.attempt_count : 1,
        first_at: typeof row.first_at === "string" ? row.first_at : "",
        last_at: typeof row.last_at === "string" ? row.last_at : "",
      });
    }
    return { available: true, recent };
  } catch {
    return { available: false, recent: [] };
  }
}

export type JourneySummary = {
  stages: Record<string, number>;
  failures: Record<string, number>;
  installs: number;
  /** Distinct installs per device fact, from each install's most recent
   * device-bearing record. Installs on old APKs/web-only report nothing
   * and appear in `installs` but not here. */
  devices: {
    installs_with_device: number;
    app_versions: Record<string, number>;
    android_versions: Record<string, number>;
    manufacturers: Record<string, number>;
    models: Record<string, number>;
  };
};

/** Count distinct installs per stage from stored journey payloads. */
export function summarizeJourney(rows: Array<{ payload?: unknown }>): JourneySummary {
  const stages: Record<string, Set<string>> = {};
  const failures: Record<string, Set<string>> = {};
  const installs = new Set<string>();
  const latestDevice = new Map<string, { at: string; device: PushDeviceInfo }>();
  for (const row of rows || []) {
    const payload = row?.payload as Partial<JourneyRecord> | null;
    if (!payload || typeof payload !== "object") continue;
    if (!isJourneyEvent(payload.event) || typeof payload.visitor !== "string") continue;
    installs.add(payload.visitor);
    (stages[payload.event] ||= new Set()).add(payload.visitor);
    if (isPushFailureCode(payload.code)) {
      (failures[payload.code] ||= new Set()).add(payload.visitor);
    }
    // Re-sanitize on read: rows written before device facts existed have
    // none, and nothing unvalidated should reach the admin panel.
    const device = sanitizeDeviceInfo(payload.device);
    if (device) {
      const at = typeof payload.at === "string" ? payload.at : "";
      const previous = latestDevice.get(payload.visitor);
      if (!previous || at >= previous.at) latestDevice.set(payload.visitor, { at, device });
    }
  }
  const counts = (map: Record<string, Set<string>>) =>
    Object.fromEntries(Object.entries(map).map(([key, set]) => [key, set.size]));
  const byFact = (pick: (device: PushDeviceInfo) => string | undefined) => {
    const map: Record<string, number> = {};
    for (const { device } of latestDevice.values()) {
      const value = pick(device);
      if (value) map[value] = (map[value] || 0) + 1;
    }
    return map;
  };
  return {
    stages: counts(stages),
    failures: counts(failures),
    installs: installs.size,
    devices: {
      installs_with_device: latestDevice.size,
      app_versions: byFact((device) => device.app_version),
      android_versions: byFact((device) => device.android_version),
      manufacturers: byFact((device) => device.manufacturer),
      models: byFact((device) =>
        device.model
          ? (device.manufacturer ? `${device.manufacturer} ${device.model}` : device.model)
          : undefined),
    },
  };
}
