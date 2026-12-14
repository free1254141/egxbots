import type { PushSubscription } from "web-push";

export function androidPushEndpoint(value: unknown): string | null {
  if (typeof value !== "string" || value.length > 1024) return null;
  // Android Chrome / TWA only. Do not let an untrusted subscription turn
  // the sender into a proxy to arbitrary hosts, ports or provider APIs.
  if (!/^https:\/\/fcm\.googleapis\.com\/(?:fcm\/send|wp)\/[A-Za-z0-9_:.~-]+(?![\s\S])/.test(value)) return null;
  return value;
}

export function androidPushSubscription(value: unknown): PushSubscription | null {
  if (typeof value !== "object" || value === null) return null;
  const { endpoint: rawEndpoint, keys } = value as { endpoint?: unknown; keys?: Record<string, unknown> };
  const endpoint = androidPushEndpoint(rawEndpoint);
  if (!endpoint || !keys || typeof keys.p256dh !== "string" || typeof keys.auth !== "string") return null;
  if (!/^[\w-]{87}(?![\s\S])/.test(keys.p256dh) || !/^[\w-]{22}(?![\s\S])/.test(keys.auth)) return null;
  if (Buffer.from(keys.p256dh, "base64url")[0] !== 4) return null;
  return { endpoint, keys: { p256dh: keys.p256dh, auth: keys.auth } };
}
