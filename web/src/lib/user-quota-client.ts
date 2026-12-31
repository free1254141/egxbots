"use client";

import { TRIAL_AUTOSTART_EVENT } from "@/lib/trial-onboarding";
import { hfAuthFetch } from "@/lib/hf-browser-client";

const QUOTA_CACHE_PREFIX = "egxbots_user_quota_v2:";
const QUOTA_TTL_MS = 60 * 1000; // 60 seconds: deduplicates mount bursts while staying fresh after Telegram usage

type CachedQuotaEntry = {
  ts: number;
  data: any;
};

const memoryCache = new Map<string, CachedQuotaEntry>();
const inFlightRequests = new Map<string, Promise<any | null>>();
let listenersBound = false;

/** Join a replacement request after invalidation without issuing another GET. */
export async function replacementUserQuota(userId: string): Promise<any | null> {
  const pending = inFlightRequests.get(userId);
  if (pending) return pending;
  const entry = memoryCache.get(userId);
  return entry && Date.now() - entry.ts < QUOTA_TTL_MS ? entry.data : null;
}

const isValidQuotaPayload = (data: any): boolean =>
  Boolean(data && data.ok !== false && (data.ok === true || data.plan));

function clearUserQuotaStorage(storage: Storage, userId?: string | null): void {
  if (userId) {
    storage.removeItem(`${QUOTA_CACHE_PREFIX}${userId}`);
    storage.removeItem(`egxbots_support_pro_v1:${userId}`);
    for (let i = storage.length - 1; i >= 0; i--) {
      const key = storage.key(i);
      if (key && key.startsWith(`egxbots_ai_recs_v2:${userId}:`)) {
        storage.removeItem(key);
      }
    }
  } else {
    for (let i = storage.length - 1; i >= 0; i--) {
      const key = storage.key(i);
      if (
        key &&
        (key.startsWith(QUOTA_CACHE_PREFIX) ||
          key.startsWith("egxbots_support_pro_v1:") ||
          key.startsWith("egxbots_ai_recs_v2:") ||
          key === "egxbots_trial_status_v2")
      ) {
        storage.removeItem(key);
      }
    }
  }
}

export function invalidateUserQuotaCache(userId?: string | null): void {
  if (userId) {
    memoryCache.delete(userId);
    inFlightRequests.delete(userId);
  } else {
    memoryCache.clear();
    inFlightRequests.clear();
  }

  if (typeof window === "undefined") return;
  try {
    clearUserQuotaStorage(window.sessionStorage, userId);
  } catch {
    // sessionStorage unavailable
  }
  try {
    clearUserQuotaStorage(window.localStorage, userId);
  } catch {
    // localStorage unavailable
  }
}

function bindInvalidationListeners(): void {
  if (listenersBound || typeof window === "undefined") return;
  listenersBound = true;

  const clearAll = () => invalidateUserQuotaCache();
  window.addEventListener("egx:entitlements-updated", clearAll);
  window.addEventListener("artoro-local-signout", clearAll);
  window.addEventListener(TRIAL_AUTOSTART_EVENT, clearAll);
  window.addEventListener("storage", (e: StorageEvent) => {
    if (e.key === "egx_entitlements_timestamp" || e.key === "egx_pro_active" || e.key === "egx_chat_pro_active") {
      clearAll();
    }
  });
}

function readCachedQuotaEntry(userId: string, now: number): CachedQuotaEntry | null {
  if (typeof window === "undefined") return null;
  const key = `${QUOTA_CACHE_PREFIX}${userId}`;
  for (const storage of [window.sessionStorage, window.localStorage]) {
    try {
      const raw = storage.getItem(key);
      if (raw) {
        const parsed = JSON.parse(raw) as CachedQuotaEntry;
        if (parsed?.ts && now - parsed.ts < QUOTA_TTL_MS && isValidQuotaPayload(parsed.data)) {
          return parsed;
        }
      }
    } catch {
      // ignore storage/JSON errors
    }
  }
  return null;
}

/**
 * Shared, deduplicated `/api/user/quota` client fetcher.
 * Combines in-flight Promise deduplication across simultaneously mounted
 * components with a short `sessionStorage` + `localStorage` cache so repeated mounts do not
 * make redundant round trips.
 */
export async function fetchUserQuotaCached(
  userId?: string | null,
  opts?: { force?: boolean; accessToken?: string; signal?: AbortSignal }
): Promise<any | null> {
  if (!userId) return null;
  bindInvalidationListeners();

  const force = opts?.force === true;
  const now = Date.now();

  if (!force) {
    const mem = memoryCache.get(userId);
    if (mem && now - mem.ts < QUOTA_TTL_MS) {
      return mem.data;
    }

    const stored = readCachedQuotaEntry(userId, now);
    if (stored) {
      memoryCache.set(userId, stored);
      return stored.data;
    }

    const existingPromise = inFlightRequests.get(userId);
    if (existingPromise) {
      return existingPromise;
    }
  } else {
    invalidateUserQuotaCache(userId);
  }

  // Register this flight before invoking the fetcher. Invalidation can retire it
  // even while the HTTP response or its JSON body is pending. Obsolete flights
  // must not return stale data, repopulate caches, or untrack a newer flight.
  const requestPromise: Promise<any | null> = Promise.resolve().then(async () => {
    const stillCurrent = () => inFlightRequests.get(userId) === requestPromise && !opts?.signal?.aborted;
    try {
      if (!stillCurrent()) return null;
      // Bypass browser HTTP cache; use the scoped short-lived cache above.
      const res = await hfAuthFetch("/api/user/quota", {
        cache: "no-store",
        ...(opts?.accessToken ? { headers: { Authorization: `Bearer ${opts.accessToken}` } } : {}),
        ...(opts?.signal ? { signal: opts.signal } : {}),
      }, { requireToken: true });
      if (!res.ok || !stillCurrent()) return null;
      const data = await res.json();
      if (!stillCurrent()) return null;
      if (isValidQuotaPayload(data)) {
        const entry: CachedQuotaEntry = { ts: Date.now(), data };
        memoryCache.set(userId, entry);
        if (typeof window !== "undefined") {
          const serialized = JSON.stringify(entry);
          try {
            window.sessionStorage.setItem(`${QUOTA_CACHE_PREFIX}${userId}`, serialized);
          } catch {
            // ignore sessionStorage quota errors
          }
          try {
            window.localStorage.setItem(`${QUOTA_CACHE_PREFIX}${userId}`, serialized);
            window.localStorage.setItem("egx_pro_active", data?.plan?.is_pro === true ? "true" : "false");
            window.localStorage.setItem("egx_chat_pro_active", (data?.plan?.has_chat_pro ?? data?.plan?.is_pro) === true ? "true" : "false");
          } catch {
            // ignore localStorage quota errors
          }
        }
      }
      return data;
    } catch {
      return null;
    } finally {
      if (inFlightRequests.get(userId) === requestPromise) inFlightRequests.delete(userId);
    }
  });

  inFlightRequests.set(userId, requestPromise);
  return requestPromise;
}
