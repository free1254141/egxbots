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
