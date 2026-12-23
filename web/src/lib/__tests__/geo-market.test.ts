import {
  GEO_MARKET_COOKIE_NAME,
  readGeoMarketCookie,
  resolveGeoDefaultMarket,
} from "@/lib/geo-market";

describe("resolveGeoDefaultMarket", () => {
  it("opens TASI for a Saudi visitor with no saved choice", () => {
    expect(resolveGeoDefaultMarket("SA", null)).toBe("tasi");
    expect(resolveGeoDefaultMarket("sa", undefined)).toBe("tasi");
    expect(resolveGeoDefaultMarket(" SA ", "")).toBe("tasi");
  });

  it("never overrides a saved explicit choice", () => {
    expect(resolveGeoDefaultMarket("SA", "egx")).toBeNull();
    expect(resolveGeoDefaultMarket("SA", "tasi")).toBeNull();
    expect(resolveGeoDefaultMarket("SA", "uae")).toBeNull();
  });

  it("keeps the EGX default for non-Saudi or unknown visitors", () => {
    expect(resolveGeoDefaultMarket("EG", null)).toBeNull();
    expect(resolveGeoDefaultMarket("AE", null)).toBeNull();
    expect(resolveGeoDefaultMarket(null, null)).toBeNull();
    expect(resolveGeoDefaultMarket(undefined, null)).toBeNull();
    expect(resolveGeoDefaultMarket("", null)).toBeNull();
  });
});

describe("readGeoMarketCookie", () => {
  it("reads the geo market cookie among others", () => {
    expect(
      readGeoMarketCookie(`foo=bar; ${GEO_MARKET_COOKIE_NAME}=tasi; x=1`),
    ).toBe("tasi");
  });

  it("returns null when absent or not tasi", () => {
    expect(readGeoMarketCookie("foo=bar")).toBeNull();
    expect(readGeoMarketCookie(`${GEO_MARKET_COOKIE_NAME}=egx`)).toBeNull();
    expect(readGeoMarketCookie(null)).toBeNull();
    expect(readGeoMarketCookie(undefined)).toBeNull();
    expect(readGeoMarketCookie("")).toBeNull();
  });
});
