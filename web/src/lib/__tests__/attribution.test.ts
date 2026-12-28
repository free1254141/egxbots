import {
  ATTRIBUTION_STORAGE_KEY,
  attributionMetadata,
  attributionSentKey,
  buildAttributionFromUrl,
  captureAttribution,
  normalizeAttributionMarket,
  readAttribution,
  referralChannel,
  resolveSignupAttribution,
  sanitizeCampaignValue,
  signupUserMetadata,
  type AttributionStorage,
} from "../attribution";

function memoryStorage(initial: Record<string, string> = {}): AttributionStorage & {
  data: Record<string, string>;
} {
  const data = { ...initial };
  return {
    data,
    getItem: (key) => data[key] ?? null,
    setItem: (key, value) => {
      data[key] = value;
    },
  };
}

const NOW = new Date("2026-12-23T10:00:00.000Z");

describe("attribution market normalization", () => {
  test.each([
    ["tasi", "tasi"],
    ["TADAWUL", "tasi"],
    ["sa", "tasi"],
    ["egx", "egx"],
    ["uae", "uae"],
    ["qatar", "qatar"],
    ["nasdaq", null],
    ["", null],
    [null, null],
  ])("%s -> %s", (input, expected) => {
    expect(normalizeAttributionMarket(input)).toBe(expected);
  });
});

describe("campaign value sanitization", () => {
  test("lowercases and strips unsafe characters", () => {
    expect(sanitizeCampaignValue(" TG_SA Free! ")).toBe("tg_sa-free");
    expect(sanitizeCampaignValue("<script>")).toBe("script");
    expect(sanitizeCampaignValue("")).toBeUndefined();
    expect(sanitizeCampaignValue(null)).toBeUndefined();
    expect(sanitizeCampaignValue("x".repeat(100))).toHaveLength(64);
  });
});

describe("buildAttributionFromUrl", () => {
  test("captures UTM, ref and explicit market", () => {
    const record = buildAttributionFromUrl(
      new URL(
        "https://egxbots.com/pricing?market=tasi&utm_source=Telegram&utm_medium=channel&utm_campaign=tg_sa_free_daily&ref=sa_free",
      ),
      null,
      NOW,
    );
    expect(record).toMatchObject({
      market: "tasi",
      market_source: "url",
      landing_path: "/pricing",
      utm_source: "telegram",
      utm_medium: "channel",
      utm_campaign: "tg_sa_free_daily",
      ref: "sa_free",
    });
  });

  test("falls back to stored choice, then labelled EGX default", () => {
    const stored = buildAttributionFromUrl(
      new URL("https://egxbots.com/"),
      "tasi",
      NOW,
    );
    expect(stored.market).toBe("tasi");
    expect(stored.market_source).toBe("stored");

    const fallback = buildAttributionFromUrl(
      new URL("https://egxbots.com/"),
      null,
      NOW,
    );
    expect(fallback.market).toBe("egx");
    expect(fallback.market_source).toBe("default");
  });
});

describe("captureAttribution first-touch semantics", () => {
  test("keeps the first campaign and ignores later ones", () => {
    const storage = memoryStorage();
    captureAttribution(
      new URL("https://egxbots.com/?utm_source=tiktok&utm_campaign=eg_dec"),
      storage,
      NOW,
    );
    const second = captureAttribution(
      new URL("https://egxbots.com/?utm_source=telegram&utm_campaign=sa_free"),
      storage,
      NOW,
    );
    expect(second?.utm_source).toBe("tiktok");
    expect(readAttribution(storage)?.utm_campaign).toBe("eg_dec");
  });

  test("upgrades a campaign-less record when UTM arrives pre-signup", () => {
    const storage = memoryStorage();
    captureAttribution(new URL("https://egxbots.com/"), storage, NOW);
    const upgraded = captureAttribution(
      new URL(
        "https://egxbots.com/pricing?market=tasi&utm_source=telegram&utm_campaign=tg_sa_free_daily",
      ),
      storage,
      NOW,
    );
    expect(upgraded?.utm_source).toBe("telegram");
    expect(upgraded?.market).toBe("tasi");
    expect(storage.data[ATTRIBUTION_STORAGE_KEY]).toContain("tg_sa_free_daily");
  });

  test("survives corrupt stored JSON", () => {
    const storage = memoryStorage({ [ATTRIBUTION_STORAGE_KEY]: "{bad" });
    expect(readAttribution(storage)).toBeNull();
    const record = captureAttribution(
      new URL("https://egxbots.com/?market=tasi"),
      storage,
      NOW,
    );
    expect(record?.market).toBe("tasi");
  });
});

describe("registration referral channel", () => {
  const landing = new URL("https://egxbots.com/stocks/FWRY");
  test.each([
    ["https://www.google.com.eg/search?q=private", "google"],
    ["https://www.bing.com/search", "bing"],
    ["https://web.telegram.org/a/", "telegram"],
    ["https://l.facebook.com/redirect", "social"],
    ["https://google.com.example.org/", "external"],
    ["https://accounts.google.com/", "unknown"],
    ["https://www.egxbots.com/login", "unknown"],
    ["not a url", "unknown"],
    ["", "unknown"],
  ])("classifies %s", (referrer, expected) => {
    expect(referralChannel(referrer, landing)).toBe(expected);
  });

  test("retains the first source through login without storing the referrer", () => {
    const storage = memoryStorage();
    captureAttribution(landing, storage, NOW, "https://www.google.com/search?q=private");
    captureAttribution(new URL("https://egxbots.com/profile"), storage, NOW, "https://accounts.google.com/");
    const saved = readAttribution(storage);
    expect(attributionMetadata(resolveSignupAttribution(saved, null)).referral_channel).toBe("google");
    expect(storage.data[ATTRIBUTION_STORAGE_KEY]).not.toMatch(/private|google\.com/);
    storage.data[ATTRIBUTION_STORAGE_KEY] = JSON.stringify({ ...saved, referral_channel: "private" });
    expect(readAttribution(storage)?.referral_channel).toBeUndefined();
  });
});

describe("resolveSignupAttribution", () => {
  test("explicit choice at signup beats first-touch market", () => {
    const record = buildAttributionFromUrl(
      new URL("https://egxbots.com/?utm_source=telegram"),
      null,
      NOW,
    );
    const resolved = resolveSignupAttribution(record, "tasi", NOW);
    expect(resolved.market).toBe("tasi");
    expect(resolved.market_source).toBe("stored");
    expect(resolved.utm_source).toBe("telegram");
  });

  test("geo default is labelled geo and survives its own persistence", () => {
    const record = buildAttributionFromUrl(
      new URL("https://egxbots.com/"),
      null,
      NOW,
      "tasi",
    );
    expect(record.market).toBe("tasi");
    expect(record.market_source).toBe("geo");
    // MarketProvider persists the geo default into egxbots_market; that must
    // not relabel it as an explicit stored choice at signup.
    const resolved = resolveSignupAttribution(record, "tasi", NOW);
    expect(resolved.market).toBe("tasi");
    expect(resolved.market_source).toBe("geo");
  });

  test("explicit choice beats the geo default", () => {
    const record = buildAttributionFromUrl(
      new URL("https://egxbots.com/"),
      "egx",
      NOW,
      "tasi",
    );
    expect(record.market).toBe("egx");
    expect(record.market_source).toBe("stored");
    const geoRecord = buildAttributionFromUrl(
      new URL("https://egxbots.com/"),
      null,
      NOW,
      "tasi",
    );
    const resolved = resolveSignupAttribution(geoRecord, "egx", NOW);
    expect(resolved.market).toBe("egx");
    expect(resolved.market_source).toBe("stored");
  });

  test("no record and no choice stays labelled default", () => {
    const resolved = resolveSignupAttribution(null, null, NOW);
    expect(resolved.market).toBe("egx");
    expect(resolved.market_source).toBe("default");
  });
});

describe("metadata payloads", () => {
  test("analytics metadata stays within the 12-key server cap", () => {
    const record = buildAttributionFromUrl(
      new URL(
        "https://egxbots.com/pricing?market=tasi&utm_source=telegram&utm_medium=channel&utm_campaign=c&utm_content=x&utm_term=y&ref=r",
      ),
      null,
      NOW,
    );
    const metadata = attributionMetadata(
      resolveSignupAttribution({ ...record, referral_channel: "social" }, "tasi", NOW),
      "2026-12-23T09:00:00.000Z",
    );
    expect(Object.keys(metadata).length).toBeLessThanOrEqual(12);
    expect(metadata).toMatchObject({
      market: "tasi",
      utm_campaign: "c",
      account_created_at: "2026-12-23",
    });
  });

  test("signup user_metadata carries market and campaign", () => {
    const record = buildAttributionFromUrl(
      new URL(
        "https://egxbots.com/?market=tasi&utm_source=telegram&utm_campaign=tg_sa_free_daily",
      ),
      null,
      NOW,
    );
    expect(signupUserMetadata(resolveSignupAttribution(record, null, NOW))).toEqual({
      signup_market: "tasi",
      signup_market_source: "url",
      utm_source: "telegram",
      utm_campaign: "tg_sa_free_daily",
    });
  });

  test("sent keys are per user and per event kind", () => {
    expect(attributionSentKey("u1", "signup_attribution")).toBe(
      "egxbots_signup_attribution_sent_u1",
    );
    expect(attributionSentKey("u1", "market_first_choice")).not.toBe(
      attributionSentKey("u2", "market_first_choice"),
    );
  });
});
