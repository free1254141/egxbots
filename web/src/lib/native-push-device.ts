/**
 * Non-sensitive device facts reported by the ARTORO Android bridge for push
 * diagnostics: app version, Android version and phone make/model only.
 *
 * Deliberately excluded: FCM tokens, enrollment grants, device secrets,
 * user ids, Android ID / serial / IMEI and anything else that identifies a
 * person or a specific handset beyond its model. Client-safe (no Node
 * imports) so the web bridge can validate native messages with the exact
 * same rules the server stores by.
 */
export type PushDeviceInfo = {
  app_version?: string;
  app_version_code?: number;
  android_version?: string;
  android_sdk?: number;
  manufacturer?: string;
  model?: string;
  gms_status?: number;
  gms_version_code?: number;
};

const APP_VERSION = /^[0-9A-Za-z][0-9A-Za-z._+-]{0,31}$/;
const ANDROID_VERSION = /^[0-9A-Za-z][0-9A-Za-z._-]{0,15}$/;
/** Phone make/model text: letters (any script), digits and the punctuation
 * real model names use ("SM-A145F", "Redmi Note 13", "moto g(60)"). */
const DEVICE_TEXT = /^[\p{L}\p{N}][\p{L}\p{N} ._\-+()/]{0,63}$/u;

function cleanText(value: unknown, pattern: RegExp, maxLength: number): string | undefined {
  if (typeof value !== "string") return undefined;
  // Collapse whitespace (including newlines/tabs a hostile client could use
  // for log forging) before validating; overlong values are dropped, never
  // truncated into a plausible-looking different model.
  const cleaned = value.replace(/\s+/g, " ").trim();
  if (!cleaned || cleaned.length > maxLength || !pattern.test(cleaned)) return undefined;
  return cleaned;
}

function cleanInt(value: unknown, min: number, max: number): number | undefined {
  return typeof value === "number" && Number.isInteger(value) && value >= min && value <= max
    ? value
    : undefined;
}

/**
 * Allowlist-sanitize an untrusted device object. Unknown keys (token,
 * user_id, serial, ...) are dropped, invalid fields are dropped
 * individually, and `undefined` means "no usable device facts" so old
 * APKs/web clients that send nothing keep working unchanged.
 */
export function sanitizeDeviceInfo(input: unknown): PushDeviceInfo | undefined {
  if (!input || typeof input !== "object" || Array.isArray(input)) return undefined;
  const raw = input as Record<string, unknown>;
  const device: PushDeviceInfo = {};
  const appVersion = cleanText(raw.app_version, APP_VERSION, 32);
  if (appVersion) device.app_version = appVersion;
  const appVersionCode = cleanInt(raw.app_version_code, 1, 2_147_483_647);
  if (appVersionCode !== undefined) device.app_version_code = appVersionCode;
  const androidVersion = cleanText(raw.android_version, ANDROID_VERSION, 16);
  if (androidVersion) device.android_version = androidVersion;
  const androidSdk = cleanInt(raw.android_sdk, 1, 200);
  if (androidSdk !== undefined) device.android_sdk = androidSdk;
  const manufacturer = cleanText(raw.manufacturer, DEVICE_TEXT, 48);
  if (manufacturer) device.manufacturer = manufacturer;
  const model = cleanText(raw.model, DEVICE_TEXT, 64);
  if (model) device.model = model;
  const gmsStatus = cleanInt(raw.gms_status, 0, 100);
  if (gmsStatus !== undefined) device.gms_status = gmsStatus;
  const gmsVersionCode = cleanInt(raw.gms_version_code, 1, 9_999_999_999);
  if (gmsVersionCode !== undefined) device.gms_version_code = gmsVersionCode;
  return Object.keys(device).length ? device : undefined;
}
