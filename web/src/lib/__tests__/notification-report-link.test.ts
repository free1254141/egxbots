jest.mock("server-only", () => ({}));
jest.mock("next/cache", () => ({ unstable_cache: (fn: any) => fn }));
jest.mock("@/lib/hf-public-read", () => ({ fetchHfPublicJson: jest.fn() }));
jest.mock("@/lib/supabase/route-data", () => ({ getSupabaseServiceClient: jest.fn() }));
import { getPublicReport } from "@/lib/social/public-reports";
import { fetchHfPublicJson } from "@/lib/hf-public-read";
test("a fresh pushed report reads the exact date and kind when archive is stale", async () => {
  const report = { session_date: "2026-12-24", kind: "market", content: "verified", evidence: [] };
  jest.mocked(fetchHfPublicJson).mockResolvedValueOnce({reports: []}).mockResolvedValueOnce({reports: [report]});
  expect(await getPublicReport("2026-12-24", "market")).toBe(report);
  expect(jest.mocked(fetchHfPublicJson).mock.calls[1][0]).toContain("session_date=2026-12-24&kind=market");
});
