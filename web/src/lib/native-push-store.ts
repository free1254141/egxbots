import { randomUUID } from "node:crypto";

/**
 * Device storage for native Android push.
 *
 * Uses public.market_cache (country = 'ARTORO_PUSH_DEVICE') because the older
 * artoro_push_devices table has a broken regex CHECK constraint that rejects
 * every insert at runtime. This avoids requiring DDL access while keeping all
 * device tokens server-only.
 */
export const DEVICE_COUNTRY = "ARTORO_PUSH_DEVICE";
export const DEVICE_KEY_PREFIX = "artoro_push_device_";

export type StoredDevice = {
  id: string;
  user_id: string;
  token: string;
  secret_hash: string;
  seen_at: string;
  created_at?: string;
};

export async function listNativeDevices(db: any): Promise<StoredDevice[]> {
  const devices: StoredDevice[] = [];
  let cursor: string | null = null;
  for (let page = 0; page < 12; page += 1) {
    let query = db.from("market_cache").select("cache_key,payload")
      .eq("country", DEVICE_COUNTRY);
    if (cursor) query = query.gt("cache_key", cursor);
    const { data, error } = await query.order("cache_key", { ascending: true }).limit(200);
    if (error) throw new Error("devices_query_failed");
    const rows = data || [];
    for (const row of rows) {
      const payload = row?.payload;
      if (!payload || typeof payload !== "object") continue;
      const id = String(payload.id || String(row.cache_key || "").slice(DEVICE_KEY_PREFIX.length));
      const token = typeof payload.token === "string" ? payload.token : "";
      const userId = typeof payload.user_id === "string" ? payload.user_id : "";
      const secretHash = typeof payload.secret_hash === "string" ? payload.secret_hash : "";
      const seenAt = typeof payload.seen_at === "string" ? payload.seen_at : "";
      if (!id || !token || !userId || !secretHash) continue;
      devices.push({
        id, user_id: userId, token, secret_hash: secretHash, seen_at: seenAt,
        ...(typeof payload.created_at === "string" ? { created_at: payload.created_at } : {}),
      });
    }
    if (rows.length < 200) break;
    cursor = String(rows[rows.length - 1].cache_key);
  }
  return devices;
}

export async function devicesForUser(db: any, userId: string): Promise<StoredDevice[]> {
  const all = await listNativeDevices(db);
  return all.filter((device) => device.user_id === userId)
    .sort((a, b) => String(b.seen_at).localeCompare(String(a.seen_at)));
}

export async function upsertNativeDevice(db: any, input: {
  userId: string;
  token: string;
  secretHash: string;
}): Promise<StoredDevice> {
  const all = await listNativeDevices(db);
  const now = new Date().toISOString();
  const existingToken = all.find((device) => device.token === input.token);
  const existingSecret = all.find((device) => device.secret_hash === input.secretHash && !existingToken);
  const existing = existingToken || existingSecret;
  const id = existing?.id || randomUUID();
  const device: StoredDevice = {
    id,
    user_id: input.userId,
    token: input.token,
    secret_hash: input.secretHash,
    seen_at: now,
    created_at: existing?.created_at || now,
  };
  const { error } = await db.from("market_cache").upsert({
    cache_key: `${DEVICE_KEY_PREFIX}${id}`,
    country: DEVICE_COUNTRY,
    payload: device,
    computed_at: now,
  }, { onConflict: "cache_key,country" });
  if (error) throw new Error("device_save_failed");
  // Remove a previous row for this user's old secret if the same secret moved.
  if (existingSecret && existingSecret.id !== id) {
    await db.from("market_cache").delete().eq("cache_key", `${DEVICE_KEY_PREFIX}${existingSecret.id}`)
      .eq("country", DEVICE_COUNTRY);
  }
  return device;
}

export async function refreshNativeDevice(db: any, input: {
  secretHash: string;
  token: string;
}): Promise<boolean> {
  const all = await listNativeDevices(db);
  const device = all.find((item) => item.secret_hash === input.secretHash);
  if (!device) return false;
  const existingToken = all.find((item) => item.token === input.token && item.id !== device.id);
  if (existingToken) {
    await db.from("market_cache").delete().eq("cache_key", `${DEVICE_KEY_PREFIX}${existingToken.id}`)
      .eq("country", DEVICE_COUNTRY);
  }
  const now = new Date().toISOString();
  const updated: StoredDevice = { ...device, token: input.token, seen_at: now };
  const { error } = await db.from("market_cache").upsert({
    cache_key: `${DEVICE_KEY_PREFIX}${device.id}`,
    country: DEVICE_COUNTRY,
    payload: updated,
    computed_at: now,
  }, { onConflict: "cache_key,country" });
  if (error) throw new Error("device_refresh_failed");
  return true;
}

export async function deleteNativeDeviceBySecret(db: any, secretHash: string): Promise<boolean> {
  const all = await listNativeDevices(db);
  const device = all.find((item) => item.secret_hash === secretHash);
  if (!device) return true;
  const { error } = await db.from("market_cache").delete()
    .eq("cache_key", `${DEVICE_KEY_PREFIX}${device.id}`).eq("country", DEVICE_COUNTRY);
  if (error) throw new Error("device_delete_failed");
  return true;
}

export async function deleteAllDevicesForUser(db: any, userId: string): Promise<boolean> {
  const all = await listNativeDevices(db);
  const ids = all.filter((item) => item.user_id === userId).map((item) => `${DEVICE_KEY_PREFIX}${item.id}`);
  if (ids.length === 0) return true;
  const { error } = await db.from("market_cache").delete()
    .eq("country", DEVICE_COUNTRY).in("cache_key", ids);
  if (error) throw new Error("devices_delete_failed");
  return true;
}

export async function deleteDeviceById(db: any, id: string): Promise<boolean> {
  const { error } = await db.from("market_cache").delete()
    .eq("cache_key", `${DEVICE_KEY_PREFIX}${id}`).eq("country", DEVICE_COUNTRY);
  return !error;
}

const PUSH_PREFERENCE_COUNTRY = "ARTORO_PUSH_PREFERENCE";

export async function nativePushDisabledForUser(db: any, userId: string): Promise<boolean> {
  const { data, error } = await db.from("market_cache").select("payload")
    .eq("country", PUSH_PREFERENCE_COUNTRY).eq("cache_key", userId).maybeSingle();
  if (error) throw new Error("push_preference_query_failed");
  return data?.payload?.disabled === true;
}

export async function setNativePushDisabledForUser(db: any, userId: string, disabled: boolean): Promise<void> {
  const { error } = await db.from("market_cache").upsert({
    cache_key: userId,
    country: PUSH_PREFERENCE_COUNTRY,
    payload: { disabled },
    computed_at: new Date().toISOString(),
  }, { onConflict: "cache_key,country" });
  if (error) throw new Error("push_preference_save_failed");
}

// --- Native device-code registration (no web bridge) ---
// The APK generates an unguessable device code + device secret, starts a
// pending registration, and opens the approval URL in the TWA. The server
// approval route binds the signed-in account; the APK polls with its secret
// and registers its FCM token directly. Only hashes are stored.
export const PAIRING_COUNTRY = "ARTORO_PUSH_PAIRING";
export type PendingRegistration = { status: "pending" | "approved"; user_id?: string; secret_hash: string; expires_at: string; approve_outcome?: string; approve_at?: string };
export async function startPendingRegistration(db:any, input:{codeHash:string;secretHash:string;expiresAt:string}) {
  // The approval page can win the race against device_start (the TWA
  // launches immediately; device_start queues behind launch work), so an
  // approval may already exist for this code. Starting (or restarting on
  // resume / process death) must merge into it, never reset an approved
  // registration back to pending — that reset is what left 1.1.0/1.1.1
  // requests pending until expiry with no user bound.
  const existing = await getPendingRegistration(db, input.codeHash).catch(() => null);
  const payload = existing?.status === "approved"
    ? { ...existing, secret_hash: input.secretHash, expires_at: input.expiresAt }
    : { status: "pending", secret_hash: input.secretHash, expires_at: input.expiresAt,
        ...(existing?.approve_outcome ? { approve_outcome: existing.approve_outcome, approve_at: existing.approve_at } : {}) };
  const { error } = await db.from("market_cache").upsert({cache_key:`artoro_push_pairing_${input.codeHash}`,country:PAIRING_COUNTRY,payload,computed_at:new Date().toISOString()},{onConflict:"cache_key,country"});
  if (error) throw new Error("pairing_start_failed");
}
export async function getPendingRegistration(db:any, codeHash:string): Promise<PendingRegistration|null> {
  const { data, error } = await db.from("market_cache").select("payload").eq("country",PAIRING_COUNTRY).eq("cache_key",`artoro_push_pairing_${codeHash}`).maybeSingle();
  if (error) throw new Error("pairing_read_failed");
  const payload=data?.payload; if(!payload||typeof payload!=="object") return null;
  if (new Date(payload.expires_at).getTime() < Date.now()) return null;
  return payload as PendingRegistration;
}
export async function approvePendingRegistration(db:any, input:{codeHash:string;userId:string}) {
  const pending=await getPendingRegistration(db,input.codeHash);
  // Approval before device_start: record the approval now (secret hash
  // still empty); startPendingRegistration merges the device secret into
  // it. Returning false here silently discarded the only approval visit.
  if (pending?.status === "approved" && pending.user_id && pending.user_id !== input.userId) return false;
  const payload = pending
    ? { ...pending, status: "approved", user_id: input.userId }
    : { status: "approved", user_id: input.userId, secret_hash: "", expires_at: new Date(Date.now() + 10 * 60_000).toISOString() };
  const { error } = await db.from("market_cache").upsert({cache_key:`artoro_push_pairing_${input.codeHash}`,country:PAIRING_COUNTRY,payload,computed_at:new Date().toISOString()},{onConflict:"cache_key,country"});
  if (error) throw new Error("pairing_approve_failed"); return true;
}
/** Diagnostic marker for an approval visit that did not bind a user
 * (no readable session, account opt-out, or an error). Without it a
 * pending request is indistinguishable from "approval URL never
 * loaded", which is exactly how three releases stayed undiagnosed.
 * Carries no user id; merging in startPendingRegistration preserves it. */
export async function recordApproveOutcome(db:any, input:{codeHash:string;outcome:string}) {
  const pending=await getPendingRegistration(db,input.codeHash).catch(() => null);
  if (pending?.status === "approved") return;
  const payload = pending
    ? { ...pending, approve_outcome: input.outcome, approve_at: new Date().toISOString() }
    : { status: "pending", secret_hash: "", expires_at: new Date(Date.now() + 10 * 60_000).toISOString(),
        approve_outcome: input.outcome, approve_at: new Date().toISOString() };
  await db.from("market_cache").upsert({cache_key:`artoro_push_pairing_${input.codeHash}`,country:PAIRING_COUNTRY,payload,computed_at:new Date().toISOString()},{onConflict:"cache_key,country"});
}
export async function consumePendingRegistration(db:any, codeHash:string) {
  await db.from("market_cache").delete().eq("country",PAIRING_COUNTRY).eq("cache_key",`artoro_push_pairing_${codeHash}`);
}
