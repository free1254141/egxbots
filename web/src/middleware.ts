import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";
import {
  GEO_MARKET_COOKIE_NAME,
  VERCEL_COUNTRY_HEADER,
  resolveGeoDefaultMarket,
} from "@/lib/geo-market";

// Locale redirects (/ar/*, /en/*) are handled at zero CPU cost by
// next.config.js redirects, and the x-admin-key header is injected
// server-side by /api/admin/[...path]/route.ts. The only middleware job is
// the geo default market: a first-time visitor from Saudi Arabia, Qatar, or
// the UAE (Vercel's x-vercel-ip-country header) with no saved market choice
// gets a `egxbots_geo_market=<market>` cookie so the client opens on their
// home market (TASI / QSE / DFM-ADX). An explicit
// saved choice (egxbots_market cookie) is always respected, and only the
// derived market is stored — never the country or IP.
export function middleware(request: NextRequest) {
  const savedMarket = request.cookies.get("egxbots_market")?.value ?? null;
  const geoMarket = resolveGeoDefaultMarket(
    request.headers.get(VERCEL_COUNTRY_HEADER),
    savedMarket,
  );

  const response = NextResponse.next();
  if (
    geoMarket &&
    request.cookies.get(GEO_MARKET_COOKIE_NAME)?.value !== geoMarket
  ) {
    response.cookies.set(GEO_MARKET_COOKIE_NAME, geoMarket, {
      path: "/",
      maxAge: 60 * 60 * 24 * 30,
      sameSite: "lax",
    });
  }
  return response;
}

export const config = {
  // Page routes only: skip API, Next internals, and static files.
  matcher: ["/((?!api|_next/static|_next/image|favicon.ico|.*\\..*).*)"],
};
