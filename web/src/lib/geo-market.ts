/**
 * Geo-based default market for first-time visitors.
 *
 * Vercel sets `x-vercel-ip-country` on incoming requests. Middleware uses it
 * to drop a short-lived `egxbots_geo_market=tasi` cookie for visitors from
 * Saudi Arabia who have no saved market choice; the client then opens on
 * TASI by default. An explicit saved choice always wins, and no personal
 * data is stored — only the derived market, never the country or IP.
 */

export const GEO_MARKET_COOKIE_NAME = "egxbots_geo_market";
export const VERCEL_COUNTRY_HEADER = "x-vercel-ip-country";

/**
 * Decide the geo default market. Returns "tasi" only for a Saudi visitor
 * with no saved market choice; otherwise null (keep the EGX default or the
 * saved choice).
 */
export function resolveGeoDefaultMarket(
  country: string | null | undefined,
  savedMarket: string | null | undefined,
): "tasi" | null {
  if (savedMarket && savedMarket.trim() !== "") return null;
  if (!country) return null;
  return country.trim().toUpperCase() === "SA" ? "tasi" : null;
}

/** Read the geo-default market from a cookie header / document.cookie string. */
export function readGeoMarketCookie(
  cookieString: string | null | undefined,
): "tasi" | null {
  if (!cookieString) return null;
  for (const part of cookieString.split(";")) {
    const idx = part.indexOf("=");
    if (idx === -1) continue;
    if (part.slice(0, idx).trim() === GEO_MARKET_COOKIE_NAME) {
      const value = decodeURIComponent(part.slice(idx + 1).trim())
        .trim()
        .toLowerCase();
      return value === "tasi" ? "tasi" : null;
    }
  }
  return null;
}
