/**
 * Geo-based default market for first-time visitors.
 *
 * Vercel sets `x-vercel-ip-country` on incoming requests. Middleware uses it
 * to drop a short-lived `egxbots_geo_market=<market>` cookie for visitors
 * from Saudi Arabia, Qatar, or the UAE who have no saved market choice; the
 * client then opens on their home market (TASI / QSE / DFM-ADX) by default.
 * An explicit saved choice always wins, and no personal data is stored —
 * only the derived market, never the country or IP.
 */

export const GEO_MARKET_COOKIE_NAME = "egxbots_geo_market";
export const VERCEL_COUNTRY_HEADER = "x-vercel-ip-country";

export type GeoDefaultMarket = "tasi" | "qatar" | "uae";

const COUNTRY_TO_MARKET: Record<string, GeoDefaultMarket> = {
  SA: "tasi",
  QA: "qatar",
  AE: "uae",
};

/**
 * Decide the geo default market. Returns the home market only for a Saudi,
 * Qatari, or Emirati visitor with no saved market choice; otherwise null
 * (keep the EGX default or the saved choice).
 */
export function resolveGeoDefaultMarket(
  country: string | null | undefined,
  savedMarket: string | null | undefined,
): GeoDefaultMarket | null {
  if (savedMarket && savedMarket.trim() !== "") return null;
  if (!country) return null;
  return COUNTRY_TO_MARKET[country.trim().toUpperCase()] ?? null;
}

/** Read the geo-default market from a cookie header / document.cookie string. */
export function readGeoMarketCookie(
  cookieString: string | null | undefined,
): GeoDefaultMarket | null {
  if (!cookieString) return null;
  for (const part of cookieString.split(";")) {
    const idx = part.indexOf("=");
    if (idx === -1) continue;
    if (part.slice(0, idx).trim() === GEO_MARKET_COOKIE_NAME) {
      const value = decodeURIComponent(part.slice(idx + 1).trim())
        .trim()
        .toLowerCase();
      return value === "tasi" || value === "qatar" || value === "uae"
        ? value
        : null;
    }
  }
  return null;
}
