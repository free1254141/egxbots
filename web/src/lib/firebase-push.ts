import { createSign } from "node:crypto";

/**
 * Minimal Firebase Cloud Messaging HTTP v1 sender.
 * Only generic notification copy is accepted; callers must never pass
 * account data, tokens or provider responses to logs or clients.
 */
export const FIREBASE_PROJECT_ID = "saas-stocks";
export const ANDROID_PACKAGE = "com.egxbots.artoro";

type ServiceAccount = {
  project_id: string;
  client_email: string;
  private_key: string;
};

export type PushMessage = {
  kind: string;
  subkind?: string;
  title: string;
  body: string;
  href: string;
  eventKey: string;
  imageUrl?: string;
};

export type PushSendResult = {
  ok: boolean;
  status: "accepted" | "unregistered" | "rejected" | "retryable" | "auth_error" | "not_configured";
  statusCode?: number;
  errorCode?: string;
  messageId?: string;
  attempts: number;
};

class PushConfigError extends Error {
  constructor(public code: string) {
    super(code);
  }
}

function parseServiceAccount(): ServiceAccount | null {
  const raw = (process.env.FIREBASE_SERVICE_ACCOUNT_JSON || "").trim();
  if (!raw) return null;
  const parse = (text: string): unknown => {
    try {
      return JSON.parse(text);
    } catch {
      return null;
    }
  };
  let parsed = parse(raw);
  if (!parsed && /^[A-Za-z0-9+/=\r\n]+$/.test(raw)) {
    try {
      parsed = parse(Buffer.from(raw, "base64").toString("utf8"));
    } catch {
      parsed = null;
    }
  }
  if (!parsed || typeof parsed !== "object") return null;
  const item = parsed as Record<string, unknown>;
  if (item.type && item.type !== "service_account") return null;
  if (item.project_id !== FIREBASE_PROJECT_ID) return null;
  if (typeof item.client_email !== "string" || typeof item.private_key !== "string") return null;
  return {
    project_id: FIREBASE_PROJECT_ID,
    client_email: item.client_email,
    private_key: item.private_key.replace(/\\n/g, "\n"),
  };
}

export function firebasePushStatus() {
  const account = parseServiceAccount();
  return {
    configured: Boolean(account),
    projectId: account ? FIREBASE_PROJECT_ID : null,
  };
}

let cachedToken: { token: string; expiresAt: number; key: string } | null = null;

function base64url(value: Buffer | string) {
  const buffer = Buffer.isBuffer(value) ? value : Buffer.from(value, "utf8");
  return buffer.toString("base64").replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

async function getAccessToken(): Promise<string> {
  const account = parseServiceAccount();
  if (!account) throw new PushConfigError("firebase_not_configured");
  const cacheKey = `${account.client_email}:${account.private_key.length}`;
  if (cachedToken && cachedToken.key === cacheKey && cachedToken.expiresAt > Date.now() + 60_000) {
    return cachedToken.token;
  }
  const now = Math.floor(Date.now() / 1000);
  const header = base64url(JSON.stringify({ alg: "RS256", typ: "JWT" }));
  const claims = base64url(JSON.stringify({
    iss: account.client_email,
    scope: "https://www.googleapis.com/auth/firebase.messaging",
    aud: "https://oauth2.googleapis.com/token",
    iat: now,
    exp: now + 3600,
  }));
  let signature: string;
  try {
    const signer = createSign("RSA-SHA256");
    signer.update(`${header}.${claims}`);
    signer.end();
    signature = base64url(signer.sign(account.private_key));
  } catch {
    throw new PushConfigError("firebase_key_invalid");
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 8000);
  try {
    const response = await fetch("https://oauth2.googleapis.com/token", {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({
        grant_type: "urn:ietf:params:oauth:grant-type:jwt-bearer",
        assertion: `${header}.${claims}.${signature}`,
      }).toString(),
      signal: controller.signal,
    });
    const data = await response.json().catch(() => null) as { access_token?: string; expires_in?: number; error?: string } | null;
    if (!response.ok || !data?.access_token) {
      throw new PushConfigError(data?.error ? `firebase_auth_${data.error}` : "firebase_auth_failed");
    }
    const ttlSeconds = Math.max(120, Number(data.expires_in || 3600) - 60);
    cachedToken = { token: data.access_token, expiresAt: Date.now() + ttlSeconds * 1000, key: cacheKey };
    return data.access_token;
  } finally {
    clearTimeout(timer);
  }
}

export function buildPushPayload(token: string, message: PushMessage) {
  const title = `ARTORO | ${message.title}`.slice(0, 160);
  const body = message.body.slice(0, 500);
  const href = message.href.startsWith("/") && !message.href.startsWith("//") ? message.href.slice(0, 300) : "/";
  const data: Record<string, string> = {
    kind: message.kind,
    subkind: message.subkind || message.kind,
    event: message.eventKey,
    title: message.title.slice(0, 120),
    body,
    href,
    click_action: "com.egxbots.artoro.PUSH_OPEN",
  };
  return {
    message: {
      token,
      notification: { title, body, ...(message.imageUrl ? { image: message.imageUrl } : {}) },
      data,
      android: {
        priority: "HIGH",
        ttl: "3600s",
        restricted_package_name: ANDROID_PACKAGE,
        notification: {
          channel_id: "artoro_updates",
          visibility: "PRIVATE",
          tag: message.eventKey.slice(0, 160),
          click_action: "com.egxbots.artoro.PUSH_OPEN",
          ...(message.imageUrl ? { image: message.imageUrl } : {}),
        },
      },
    },
  };
}

function providerErrorCode(payload: unknown): string | undefined {
  if (!payload || typeof payload !== "object") return undefined;
  const error = (payload as Record<string, unknown>).error;
  if (!error || typeof error !== "object") return undefined;
  const details = (error as Record<string, unknown>).details;
  if (Array.isArray(details)) {
    for (const detail of details) {
      if (detail && typeof detail === "object" && typeof (detail as Record<string, unknown>).errorCode === "string") {
        return (detail as Record<string, unknown>).errorCode as string;
      }
    }
  }
  return typeof (error as Record<string, unknown>).status === "string"
    ? (error as Record<string, unknown>).status as string
    : undefined;
}

async function sendOnce(token: string, message: PushMessage, attempt: number): Promise<PushSendResult> {
  if (!parseServiceAccount()) {
    return { ok: false, status: "not_configured", errorCode: "firebase_not_configured", attempts: attempt };
  }
  let access: string;
  try {
    access = await getAccessToken();
  } catch (error) {
    const code = error instanceof PushConfigError ? error.code : "firebase_auth_failed";
    return { ok: false, status: "auth_error", errorCode: code, attempts: attempt };
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 8000);
  try {
    const response = await fetch(
      `https://fcm.googleapis.com/v1/projects/${FIREBASE_PROJECT_ID}/messages:send`,
      {
        method: "POST",
        headers: { Authorization: `Bearer ${access}`, "Content-Type": "application/json" },
        body: JSON.stringify(buildPushPayload(token, message)),
        signal: controller.signal,
      },
    );
    const data = await response.json().catch(() => null);
    if (response.ok) {
      return {
        ok: true,
        status: "accepted",
        statusCode: response.status,
        messageId: data && typeof data === "object" ? String((data as any).name || "") : undefined,
        attempts: attempt,
      };
    }
    const errorCode = providerErrorCode(data);
    if (response.status === 401) {
      cachedToken = null;
      return { ok: false, status: "auth_error", statusCode: response.status, errorCode: errorCode || "UNAUTHENTICATED", attempts: attempt };
    }
    if (response.status === 404 || errorCode === "UNREGISTERED" || errorCode === "SENDER_ID_MISMATCH") {
      return { ok: false, status: "unregistered", statusCode: response.status, errorCode: errorCode || "UNREGISTERED", attempts: attempt };
    }
    if (response.status === 429 || response.status >= 500) {
      return { ok: false, status: "retryable", statusCode: response.status, errorCode: errorCode || `HTTP_${response.status}`, attempts: attempt };
    }
    return { ok: false, status: "rejected", statusCode: response.status, errorCode: errorCode || `HTTP_${response.status}`, attempts: attempt };
  } catch {
    return { ok: false, status: "retryable", errorCode: "NETWORK", attempts: attempt };
  } finally {
    clearTimeout(timer);
  }
}

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

export async function sendFirebasePush(token: string, message: PushMessage, attempts = 3): Promise<PushSendResult> {
  let result: PushSendResult = { ok: false, status: "retryable", errorCode: "NO_ATTEMPT", attempts: 0 };
  const maxAttempts = Math.max(1, Math.min(attempts, 4));
  for (let attempt = 1; attempt <= maxAttempts; attempt += 1) {
    result = await sendOnce(token, message, attempt);
    if (result.status !== "retryable" || attempt === maxAttempts) break;
    await wait(300 * 2 ** (attempt - 1));
  }
  return result;
}
