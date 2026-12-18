import { executeAgenticTool } from "../agentic-tools";
import { executeStructuredTools } from "../tools-v2";
import { isOfficialDisclosureChatSource } from "../grounded-disclosure-chat";
import { isToolResultCacheable } from "../tool-result-cache";
import {
    clearVipAnalysisMemoryCache, getVipAnalysisCache, resolveToolCallToCacheKey, setVipAnalysisCache,
} from "../analysis-cache";

const official = "https://beta.egx.com.eg/api/news-attachments/299650.pdf";
const id = "123e4567-e89b-12d3-a456-426614174000";
const legacyId = "123e4567-e89b-12d3-a456-426614174001";
const verified = {
    id, symbol: "SWDY", title: "Official filing", raw_content: "Legacy raw content",
    disclosure_date: "2026-12-18", ai_summary: "Requested purchase",
    source_url: "https://www.egx.com.eg/historical.pdf",
    action_type: "buy", sentiment: "bullish", shares_count: 42,
    metadata: {
        key_takeaway: "Legacy unsupported inference",
        grounded_disclosure: {
            status: "verified", source_url: official, transaction_status: "requested",
            transaction_date: "2026-12-17", quantity: 42, unit: "shares",
            facts: { quantity: { quote: "requested 42 shares", page: 2 } },
        },
    },
};
const unverified = { ...verified, id: legacyId, title: "Unverified filing", metadata: {} };

function mockDisclosures(data: unknown[]) {
    const chain = {
        select: jest.fn().mockReturnThis(),
        eq: jest.fn().mockReturnThis(),
        in: jest.fn().mockReturnThis(),
        order: jest.fn().mockReturnThis(),
        limit: jest.fn().mockResolvedValue({ data, error: null }),
    };
    const from = jest.fn().mockReturnValue(chain);
    return { db: { from }, chain };
}

const old = process.env.EGX_GROUNDED_DISCLOSURES_CHAT;
beforeEach(() => {
    process.env.EGX_GROUNDED_DISCLOSURES_CHAT = "verified";
    clearVipAnalysisMemoryCache();
});
afterEach(() => {
    if (old === undefined) delete process.env.EGX_GROUNDED_DISCLOSURES_CHAT;
    else process.env.EGX_GROUNDED_DISCLOSURES_CHAT = old;
    clearVipAnalysisMemoryCache();
});

test("accepts official EGX / ADX document URLs, not third-party or malformed lookalikes", () => {
    expect(isOfficialDisclosureChatSource(official)).toBe(true);
    expect(isOfficialDisclosureChatSource("https://apigateway.adx.ae/adx/cdn/1.0/content/download/6334704")).toBe(true);
    for (const value of [
        "https://egx.com.eg.other.test/example.pdf", "https://user@egx.com.eg/example.pdf",
        "https://egx.com.eg:443/example.pdf", "https://egx.com.eg/example.pdf#section",
        "https://egx.com.eg/not-a-pdf", "http://egx.com.eg/example.pdf",
        "https://apigateway.adx.ae/adx/cdn/1.0/content/download/٦",
    ]) expect(isOfficialDisclosureChatSource(value)).toBe(false);
});

test("verified symbol lookup filters legacy/bogus provenance and returns primary evidence", async () => {
    const bogus = { ...verified, metadata: {
        grounded_disclosure: { status: "verified", source_url: "https://press.example/test.pdf" },
    } };
    const missing = { ...verified, metadata: { grounded_disclosure: { status: "verified" } } };
    const { db, chain } = mockDisclosures([unverified, bogus, missing, verified]);
    const result = await executeAgenticTool("get_disclosures", { symbol: "SWDY", limit: 7 }, db, "offline");
    expect(chain.eq).toHaveBeenCalledWith("metadata->grounded_disclosure->>status", "verified");
    expect(chain.eq).toHaveBeenCalledWith("symbol", "SWDY");
    expect(chain.limit).toHaveBeenCalledWith(7);
    expect(chain.select.mock.calls[0][0]).not.toContain("raw_content");
    expect(result).toMatchObject({ verified_only: true, count: 1, disclosures: [{
        source_url: official, date: "2026-12-18", transaction_date: "2026-12-17",
        transaction_status: "requested", shares: null, evidence: { quantity: { page: 2 } },
    }] });
    expect(JSON.stringify(result)).not.toMatch(/Legacy |Unverified filing|\/api\/disclosures/);
});

test("specific legacy ID is missing rather than falling back to unrelated filings", async () => {
    const { db, chain } = mockDisclosures([unverified]);
    const result = await executeAgenticTool("get_disclosures", { disclosure_id: legacyId }, db, "offline");
    expect(chain.eq).toHaveBeenCalledWith("id", legacyId);
    expect(chain.eq).toHaveBeenCalledWith("metadata->grounded_disclosure->>status", "verified");
    expect(chain.limit).toHaveBeenCalledWith(1);
    expect(db.from).toHaveBeenCalledTimes(1);
    expect(result).toMatchObject({ availability: "missing", count: 0, disclosures: [] });
});

test("structured fallback also supplies official evidence without using legacy image summaries", async () => {
    const { db, chain } = mockDisclosures([verified, unverified]);
    const plan = {
        intent: "disclosures", entities: { symbols: ["SWDY"] },
        tools: ["get_disclosures"], needs_historical_data: true,
    };
    const result = await executeStructuredTools(db, plan as any, [], "offline", "offline-session");
    expect(chain.eq).toHaveBeenCalledWith("metadata->grounded_disclosure->>status", "verified");
    expect(result.results.find((r) => r.tool === "get_disclosures")?.data).toMatchObject([{ source_url: official }]);
    expect(result.formattedText).toContain(official);
    expect(result.formattedText).not.toMatch(/Unverified filing|\/api\/disclosures\/image/);
});

test("verified tool and answer caches refuse legacy news and compound results", async () => {
    delete process.env.EGX_GROUNDED_DISCLOSURES_CHAT;
    const key = "vip_stock_SWDY";
    const earlier = { reply: "A legacy aggregate report with unverified disclosure data. ".repeat(3), tables: [], tools: {} };
    const later = { ...earlier, reply: "A verified aggregate report from official filings only. ".repeat(3) };
    expect(resolveToolCallToCacheKey("get_news", { symbol: "SWDY" })).toBe("vip_news_SWDY");
    expect(isToolResultCacheable("get_disclosures")).toBe(true);
    await setVipAnalysisCache(key, earlier, null);
    process.env.EGX_GROUNDED_DISCLOSURES_CHAT = "verified";
    expect(isToolResultCacheable("get_news")).toBe(false);
    expect(isToolResultCacheable("get_disclosures")).toBe(false);
    expect(isToolResultCacheable("get_stock")).toBe(true);
    expect(resolveToolCallToCacheKey("get_news", { symbol: "SWDY" })).toBeNull();
    expect(await getVipAnalysisCache(key, null)).toBeNull();
    await setVipAnalysisCache(key, later, null);
    expect(await getVipAnalysisCache(key, null)).toMatchObject({ reply: later.reply });
    delete process.env.EGX_GROUNDED_DISCLOSURES_CHAT;
    expect(await getVipAnalysisCache(key, null)).toMatchObject({ reply: earlier.reply });
});



test("structured fallback classifies empty verified matches as empty", async () => {
    const { db } = mockDisclosures([unverified]);
    const plan = {
        intent: "disclosures", entities: { symbols: ["SWDY"] },
        tools: ["get_disclosures"], needs_historical_data: true,
    };
    const result = await executeStructuredTools(db, plan as any, [], "offline", "offline-session");
    expect(result.results.find((r) => r.tool === "get_disclosures"))
        .toMatchObject({ availability: "empty", data: [] });
});
