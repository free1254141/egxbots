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

  it("opens QSE for a Qatari visitor with no saved choice", () => {
    expect(resolveGeoDefaultMarket("QA", null)).toBe("qatar");
    expect(resolveGeoDefaultMarket("qa", undefined)).toBe("qatar");
    expect(resolveGeoDefaultMarket(" QA ", "")).toBe("qatar");
  });

  it("opens the UAE market for an Emirati visitor with no saved choice", () => {
    expect(resolveGeoDefaultMarket("AE", null)).toBe("uae");
    expect(resolveGeoDefaultMarket("ae", undefined)).toBe("uae");
    expect(resolveGeoDefaultMarket(" AE ", "")).toBe("uae");
  });

  it("never overrides a saved explicit choice", () => {
    expect(resolveGeoDefaultMarket("SA", "egx")).toBeNull();
    expect(resolveGeoDefaultMarket("SA", "tasi")).toBeNull();
    expect(resolveGeoDefaultMarket("QA", "egx")).toBeNull();
    expect(resolveGeoDefaultMarket("QA", "qatar")).toBeNull();
    expect(resolveGeoDefaultMarket("AE", "egx")).toBeNull();
    expect(resolveGeoDefaultMarket("AE", "uae")).toBeNull();
    expect(resolveGeoDefaultMarket("AE", "tasi")).toBeNull();
  });

  it("keeps the EGX default for other or unknown visitors", () => {
    expect(resolveGeoDefaultMarket("EG", null)).toBeNull();
    expect(resolveGeoDefaultMarket("KW", null)).toBeNull();
    expect(resolveGeoDefaultMarket("US", null)).toBeNull();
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
    expect(
      readGeoMarketCookie(`foo=bar; ${GEO_MARKET_COOKIE_NAME}=qatar; x=1`),
    ).toBe("qatar");
    expect(
      readGeoMarketCookie(`foo=bar; ${GEO_MARKET_COOKIE_NAME}=uae; x=1`),
    ).toBe("uae");
  });

  it("returns null when absent or not a geo market", () => {
    expect(readGeoMarketCookie("foo=bar")).toBeNull();
    expect(readGeoMarketCookie(`${GEO_MARKET_COOKIE_NAME}=egx`)).toBeNull();
    expect(readGeoMarketCookie(null)).toBeNull();
    expect(readGeoMarketCookie(undefined)).toBeNull();
    expect(readGeoMarketCookie("")).toBeNull();
  });
});
