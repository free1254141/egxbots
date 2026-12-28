/**
 * First-touch signup attribution: which market the visitor was browsing and
 * which campaign (UTM / ref) brought them, captured before signup and
 * reported once after the first authenticated session.
 *
 * Storage: localStorage `egxbots_attribution_v1`. First touch wins, with one
 * exception: a record captured without any utm_source is upgraded when a
 * later pre-signup visit carries UTM parameters, so an organic first visit
 * does not erase the campaign that actually converted.
 *
 * The market stored at capture time is NOT final: `resolveSignupAttribution`
 * prefers the explicit market choice (`egxbots_market`) as it stands at
 * signup/first login, and marks `market_source: "default"` when the visitor
 * never chose a market (the EGX default must not be read as "Egyptian user"),
 * or `"geo"` when the geo default (see lib/geo-market) set the market.
 */

import { readGeoMarketCookie } from "@/lib/geo-market";

export type AttributionMarket = "egx" | "tasi" | "uae" | "qatar";
export type MarketSource = "url" | "stored" | "geo" | "default";

const REFERRAL_CHANNELS = [
  "google", "bing", "other_search", "telegram", "social", "external", "unknown",
] as const;
type ReferralChannel = (typeof REFERRAL_CHANNELS)[number];

// Persist only a coarse category. A missing referrer can also be an app,
// a privacy setting or a redirect, so it cannot prove a direct visit.
export function referralChannel(referrer: string, landing: URL): ReferralChannel {
  if (!referrer) return "unknown";
  try {
    const url = new URL(referrer);
    if (!["http:", "https:"].includes(url.protocol)) return "unknown";
    const host = url.hostname.toLowerCase().replace(/\.$/, "");
    const matches = (domain: string) => host === domain || host.endsWith(`.${domain}`);
    if (host === landing.hostname || matches("egxbots.com") || host === "accounts.google.com") return "unknown";
    if (/^(www\.)?google\.(com|com\.eg|com\.sa|ae|com\.qa|co\.uk)$/.test(host)) return "google";
    if (matches("bing.com")) return "bing";
    if (matches("duckduckgo.com") || matches("search.yahoo.com")) return "other_search";
    if (matches("t.me") || matches("telegram.org")) return "telegram";
    if (["facebook.com", "instagram.com", "youtube.com", "x.com", "t.co", "linkedin.com", "whatsapp.com"].some(matches)) return "social";
    return "external";
  } catch {
    return "unknown";
  }
}

function knownChannel(value: unknown): ReferralChannel | undefined {
  return REFERRAL_CHANNELS.find((channel) => channel === value);
}

export interface AttributionRecord {
  v: 1;
  referral_channel?: ReferralChannel;
  captured_at: string;
  landing_path: string;
  market: AttributionMarket;
  market_source: MarketSource;
  utm_source?: string;
  utm_medium?: string;
  utm_campaign?: string;
  utm_content?: string;
  utm_term?: string;
  ref?: string;
}

export const ATTRIBUTION_STORAGE_KEY = "egxbots_attribution_v1";
export const MARKET_STORAGE_KEY = "egxbots_market";

const MARKET_ALIASES: Record<string, AttributionMarket> = {
  egx: "egx",
  egypt: "egx",
  eg: "egx",
  tasi: "tasi",
  tadawul: "tasi",
  saudi: "tasi",
  "saudi arabia": "tasi",
  ksa: "tasi",
  sa: "tasi",
  uae: "uae",
  dfm: "uae",
  adx: "uae",
  dubai: "uae",
  ae: "uae",
  emirates: "uae",
  qatar: "qatar",
  qse: "qatar",
  qe: "qatar",
  qsi: "qatar",
  qa: "qatar",
  doha: "qatar",
};

export function normalizeAttributionMarket(
  value: string | null | undefined,
): AttributionMarket | null {
  if (!value) return null;
  return MARKET_ALIASES[value.trim().toLowerCase()] ?? null;
}

/** Campaign values are grouping keys: lowercase, safe charset, capped. */
export function sanitizeCampaignValue(
  value: string | null | undefined,
): string | undefined {
  if (!value) return undefined;
  const clean = value
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9._:-]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 64);
  return clean || undefined;
}

function sanitizePath(pathname: string): string {
  const clean = (pathname || "/").split(/[?#]/)[0].slice(0, 180);
  return clean.startsWith("/") ? clean : "/";
}

export interface AttributionStorage {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
}

function defaultStorage(): AttributionStorage | null {
  try {
    return typeof window !== "undefined" ? window.localStorage : null;
  } catch {
    return null;
  }
}

export function readAttribution(
  storage: AttributionStorage | null = defaultStorage(),
): AttributionRecord | null {
  if (!storage) return null;
  try {
    const raw = storage.getItem(ATTRIBUTION_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<AttributionRecord>;
    const market = normalizeAttributionMarket(parsed.market);
    if (parsed.v !== 1 || !market || typeof parsed.captured_at !== "string") {
      return null;
    }
    return {
      v: 1,
      captured_at: parsed.captured_at,
      referral_channel: knownChannel(parsed.referral_channel),
      landing_path: sanitizePath(String(parsed.landing_path || "/")),
      market,
      market_source:
        parsed.market_source === "url" ||
        parsed.market_source === "stored" ||
        parsed.market_source === "geo"
          ? parsed.market_source
          : "default",
      utm_source: sanitizeCampaignValue(parsed.utm_source),
      utm_medium: sanitizeCampaignValue(parsed.utm_medium),
      utm_campaign: sanitizeCampaignValue(parsed.utm_campaign),
      utm_content: sanitizeCampaignValue(parsed.utm_content),
      utm_term: sanitizeCampaignValue(parsed.utm_term),
      ref: sanitizeCampaignValue(parsed.ref),
    };
  } catch {
    return null;
  }
}

export function buildAttributionFromUrl(
  url: URL,
  storedMarket: string | null | undefined,
  now: Date = new Date(),
  geoMarket?: string | null,
): AttributionRecord {
  const params = url.searchParams;
  const urlMarket = normalizeAttributionMarket(params.get("market"));
  const savedMarket = normalizeAttributionMarket(storedMarket);
  const geoDefaultMarket = normalizeAttributionMarket(geoMarket);
  return {
    v: 1,
    captured_at: now.toISOString(),
    landing_path: sanitizePath(url.pathname),
    market: urlMarket ?? savedMarket ?? geoDefaultMarket ?? "egx",
    market_source: urlMarket
      ? "url"
      : savedMarket
        ? "stored"
        : geoDefaultMarket
          ? "geo"
          : "default",
    utm_source: sanitizeCampaignValue(params.get("utm_source")),
    utm_medium: sanitizeCampaignValue(params.get("utm_medium")),
    utm_campaign: sanitizeCampaignValue(params.get("utm_campaign")),
    utm_content: sanitizeCampaignValue(params.get("utm_content")),
    utm_term: sanitizeCampaignValue(params.get("utm_term")),
    ref: sanitizeCampaignValue(params.get("ref")),
  };
}

/**
 * Capture first-touch attribution for this visit. Returns the stored record.
 * An existing record is kept, except that a record with no utm_source is
 * replaced by a later visit that carries one (pre-signup campaign upgrade).
 */
export function captureAttribution(
  url: URL,
  storage: AttributionStorage | null = defaultStorage(),
  now: Date = new Date(),
  referrer: string = typeof document === "undefined" ? "" : document.referrer,
): AttributionRecord | null {
  if (!storage) return null;
  const existing = readAttribution(storage);
  const fresh = buildAttributionFromUrl(
    url,
    storage.getItem(MARKET_STORAGE_KEY),
    now,
    typeof document !== "undefined"
      ? readGeoMarketCookie(document.cookie)
      : null,
  );
  if (existing && (existing.utm_source || !fresh.utm_source)) {
    return existing;
  }
  fresh.referral_channel = referralChannel(referrer, url);
  try {
    storage.setItem(ATTRIBUTION_STORAGE_KEY, JSON.stringify(fresh));
  } catch {
    // Storage may be unavailable; attribution is best-effort.
  }
  return fresh;
}

export function captureAttributionFromLocation(): void {
  try {
    if (typeof window === "undefined") return;
    captureAttribution(new URL(window.location.href));
  } catch {
    // Best-effort telemetry; never block rendering.
  }
}

export interface ResolvedSignupAttribution {
  referral_channel?: ReferralChannel;
  market: AttributionMarket;
  market_source: MarketSource;
  landing_path: string;
  captured_at: string;
  utm_source?: string;
  utm_medium?: string;
  utm_campaign?: string;
  utm_content?: string;
  utm_term?: string;
  ref?: string;
}

/**
 * Resolve attribution at signup / first login. The market the user actually
 * settled on (explicit stored choice) beats the market seen at first touch;
 * with no explicit choice anywhere the market stays the EGX default and is
 * labelled as such.
 */
export function resolveSignupAttribution(
  record: AttributionRecord | null,
  currentStoredMarket: string | null | undefined,
  now: Date = new Date(),
): ResolvedSignupAttribution {
  const chosen = normalizeAttributionMarket(currentStoredMarket);
  if (!record) {
    return {
      market: chosen ?? "egx",
      market_source: chosen ? "stored" : "default",
      landing_path: "/",
      captured_at: now.toISOString(),
    };
  }
  if (chosen) {
    // A geo default persisted into storage is not an explicit choice: keep
    // the honest "geo" source while the settled market matches it.
    if (record.market_source === "geo" && chosen === record.market) {
      return { ...record };
    }
    return { ...record, market: chosen, market_source: "stored" };
  }
  return { ...record };
}

/** Flat string metadata for /api/analytics/events (server caps at 12 keys). */
export function attributionMetadata(
  resolved: ResolvedSignupAttribution,
  accountCreatedAt?: string | null,
): Record<string, string> {
  const metadata: Record<string, string> = {
    market: resolved.market,
    market_source: resolved.market_source,
    landing_path: resolved.landing_path,
    captured_at: resolved.captured_at,
  };
  if (resolved.utm_source) metadata.utm_source = resolved.utm_source;
  if (resolved.utm_medium) metadata.utm_medium = resolved.utm_medium;
  if (resolved.utm_campaign) metadata.utm_campaign = resolved.utm_campaign;
  if (resolved.utm_content) metadata.utm_content = resolved.utm_content;
  if (resolved.utm_term) metadata.utm_term = resolved.utm_term;
  if (resolved.ref) metadata.ref = resolved.ref;
  const channel = knownChannel(resolved.referral_channel);
  if (channel) metadata.referral_channel = channel;
  // Lets analysis separate true new signups from pre-existing accounts whose
  // first recorded attribution lands after this feature ships.
  if (accountCreatedAt) {
    metadata.account_created_at = accountCreatedAt.slice(0, 10);
  }
  return metadata;
}

/** user_metadata payload for supabase.auth.signUp (email flow). */
export function signupUserMetadata(
  resolved: ResolvedSignupAttribution,
): Record<string, string> {
  const data: Record<string, string> = {
    signup_market: resolved.market,
    signup_market_source: resolved.market_source,
  };
  if (resolved.utm_source) data.utm_source = resolved.utm_source;
  if (resolved.utm_medium) data.utm_medium = resolved.utm_medium;
  if (resolved.utm_campaign) data.utm_campaign = resolved.utm_campaign;
  if (resolved.ref) data.ref = resolved.ref;
  return data;
}

export function attributionSentKey(
  userId: string,
  kind: "signup_attribution" | "market_first_choice",
): string {
  return `egxbots_${kind}_sent_${userId}`;
}
