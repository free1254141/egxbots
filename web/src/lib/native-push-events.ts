import { createHash } from "node:crypto";
import { type PushMessage, sendFirebasePush, type PushSendResult } from "./firebase-push";
import { deleteDeviceById } from "./native-push-store";

export type PushDevice = {
  id: string;
  user_id?: string;
  token: string;
};

export type DevicePushOutcome = {
  device_id: string;
  user_id?: string;
  status: PushSendResult["status"];
  error_code?: string;
  /** Stable cross-platform failure code (see native-push-diagnostics). */
  failure_code?: string;
  attempts: number;
  /** FCM message name: provider acceptance only, not device delivery. */
  message_id?: string;
};

export function pushFailureCode(result: PushSendResult): string | undefined {
  if (result.status === "unregistered") return "TOKEN_UNREGISTERED";
  if (result.status === "retryable") return "NETWORK_ERROR";
  if (result.status === "auth_error") return "AUTH_REQUIRED";
  return undefined;
}

export type PushEventLog = {
  event_key: string;
  kind: string;
  subkind?: string;
  title: string;
  body: string;
  href: string;
  audience: string;
  source: string;
  /** completed = FCM accepted for every device; NOT delivered/displayed. */
  status: "completed" | "partial_failure" | "failed";
  delivery_state: "fcm_accepted_only";
  devices: number;
  accepted: number;
  failed: number;
  started_at: string;
  finished_at: string;
  results: DevicePushOutcome[];
};

export function pushEventLogKey(eventKey: string) {
  const digest = createHash("sha256").update(eventKey).digest("hex").slice(0, 32);
  return `artoro_push_event_${digest}`;
}

/** Diagnostic event log lives in the existing public.market_cache table
 * (country "ARTORO_PUSH") so the delivery pipeline does not require DDL. */
export async function logPushEvent(db: any, event: PushEventLog) {
  try {
    await db.from("market_cache").upsert({
      cache_key: pushEventLogKey(event.event_key),
      country: "ARTORO_PUSH",
      payload: event,
      computed_at: event.finished_at,
    }, { onConflict: "cache_key,country" });
  } catch {
    // Diagnostics must never fail notification delivery.
  }
}

export async function pushEventExists(db: any, eventKey: string): Promise<PushEventLog | null> {
  try {
    const { data } = await db.from("market_cache")
      .select("payload")
      .eq("cache_key", pushEventLogKey(eventKey))
      .eq("country", "ARTORO_PUSH")
      .maybeSingle();
    if (data?.payload && typeof data.payload === "object") return data.payload as PushEventLog;
  } catch {
    // Ignore lookup failures; sending remains explicit and user-triggered.
  }
  return null;
}

export async function dispatchToDevices(db: any, options: {
  devices: PushDevice[];
  message: PushMessage;
  audience: string;
  source: string;
  concurrency?: number;
  removeUnregistered?: boolean;
}): Promise<PushEventLog> {
  const startedAt = new Date().toISOString();
  const outcomes: DevicePushOutcome[] = [];
  const devices = options.devices.filter((device) => typeof device.token === "string" && device.token.length >= 32);
  const concurrency = Math.max(1, Math.min(options.concurrency || 8, 16));
  let cursor = 0;
  const worker = async () => {
    while (cursor < devices.length) {
      const index = cursor++;
      const device = devices[index];
      const result = await sendFirebasePush(device.token, options.message);
      outcomes.push({
        device_id: device.id,
        ...(device.user_id ? { user_id: device.user_id } : {}),
        status: result.status,
        ...(result.errorCode ? { error_code: result.errorCode } : {}),
        ...(pushFailureCode(result) ? { failure_code: pushFailureCode(result) } : {}),
        attempts: result.attempts,
        ...(result.messageId ? { message_id: result.messageId } : {}),
      });
      if (result.status === "unregistered" && options.removeUnregistered) {
        try {
          await deleteDeviceById(db, device.id);
        } catch {
          // A failed cleanup leaves the stale token for the next rejection.
        }
      }
    }
  };
  await Promise.all(Array.from({ length: Math.min(concurrency, Math.max(devices.length, 1)) }, worker));
  const accepted = outcomes.filter((item) => item.status === "accepted").length;
  const completedAt = new Date().toISOString();
  const event: PushEventLog = {
    event_key: options.message.eventKey,
    kind: options.message.kind,
    ...(options.message.subkind ? { subkind: options.message.subkind } : {}),
    title: options.message.title,
    body: options.message.body,
    href: options.message.href,
    audience: options.audience,
    source: options.source,
    status: devices.length === 0 ? "failed" : accepted === devices.length ? "completed" : accepted > 0 ? "partial_failure" : "failed",
    delivery_state: "fcm_accepted_only",
    devices: devices.length,
    accepted,
    failed: devices.length - accepted,
    started_at: startedAt,
    finished_at: completedAt,
    results: outcomes,
  };
  await logPushEvent(db, event);
  // One inbox entry per user, even when two devices accept the same push.
  const audienceUser = /^user:([0-9a-f-]{36})$/i.exec(options.audience)?.[1];
  const users = [...new Set(outcomes.filter((item) => item.status === "accepted")
    .map((item) => item.user_id || audienceUser).filter((id): id is string => Boolean(id)))];
  if (users.length && event.href.startsWith("/") && !event.href.startsWith("//")) {
    const { error } = await db.from("user_notifications").upsert(users.map((userId) => ({
      user_id: userId, event_key: event.event_key, kind: event.kind,
      title: event.title, body: event.body, href: event.href, created_at: event.finished_at,
    })), { onConflict: "user_id,event_key", ignoreDuplicates: true });
    if (error) console.error("[android-push] inbox persistence failed", error.message);
  }
  return event;
}
