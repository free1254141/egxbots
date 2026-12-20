import { NextRequest } from "next/server";
import { POST } from "../route";
const mockUpsert = jest.fn().mockResolvedValue({ error: null });
jest.mock("@/lib/supabase/route-data", () => ({
  getSupabaseServiceClient: () => ({ from: () => ({ upsert: mockUpsert }) }),
}));
const open = (visitor_id: string) => POST(new NextRequest("https://egxbots.com/api/android-apk-download", {
  method: "POST", headers: { origin: "https://egxbots.com", "content-type": "application/json" },
  body: JSON.stringify({ event: "native_open", visitor_id }),
}));
test("first open uses one idempotent anonymous key per browser, separate from clicks", async () => {
  expect((await open("")).status).toBe(400);
  expect(mockUpsert).not.toHaveBeenCalled();
  for (const visitor of ["browser-1","browser-1","browser-2"]) expect((await open(visitor)).status).toBe(200);
  const keys = mockUpsert.mock.calls.map(([row, options]) => {
    expect(options).toEqual({onConflict:"cache_key,country",ignoreDuplicates:true});
    expect(row.country).toBe("ARTORO_OPEN");
    expect(JSON.stringify(row)).not.toContain("browser-");
    return row.cache_key;
  });
  expect(keys[0]).toBe(keys[1]);
  expect(keys[1]).not.toBe(keys[2]);
});

test("bounded diagnostics reject arbitrary stages and store no raw device or account data", async () => {
  mockUpsert.mockClear();
  const request = (stage: string, origin = "https://egxbots.com") => POST(new NextRequest("https://egxbots.com/api/android-apk-download", {
    method: "POST", headers: { origin, "content-type": "application/json" },
    body: JSON.stringify({ event: "push_stage", stage, visitor_id: "browser-123" }),
  }));
  expect((await request("arbitrary-secret")).status).toBe(400);
  expect((await request("linked", "https://evil.example")).status).toBe(403);
  expect(mockUpsert).not.toHaveBeenCalled();
  expect((await request("native_failed_unknown")).status).toBe(200);
  const row = mockUpsert.mock.calls[0][0];
  expect(row.country).toBe("ARTORO_PUSH_STAGE");
  expect(row.payload.stage).toBe("native_failed_unknown");
  expect(JSON.stringify(row)).not.toContain("browser-123");
  mockUpsert.mockResolvedValueOnce({ error: { message: "offline" } });
  expect((await request("linked")).status).toBe(503);
});
