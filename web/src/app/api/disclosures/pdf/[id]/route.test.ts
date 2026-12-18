/** @jest-environment node */

import type { NextRequest } from "next/server";
import { GET } from "./route";
import { getSupabaseClient } from "@/lib/supabase/route-data";

jest.mock("@/lib/supabase/route-data", () => ({ getSupabaseClient: jest.fn() }));

const official = "https://beta.egx.com.eg/api/news-attachments/348636_1.pdf";
const mirror = "https://foudalens.com/disclosures/EGTS.CA/board_agm/2026-12-13_299376_1.pdf";
const id = "3588456c-683f-52cd-b0ee-e9c51d328c69";
const req = {} as NextRequest;
const params = { params: Promise.resolve({ id }) };
const upstream = jest.fn();
const originalFetch = global.fetch;

function setRow(metadata: unknown) {
  const result = {
    from: () => ({
      select: () => ({
        eq: () => ({
          maybeSingle: async () => ({ data: { id, symbol: "EGTS", source_url: official, metadata } }),
        }),
      }),
    }),
  };
  (getSupabaseClient as jest.Mock).mockReturnValue(result);
}

beforeEach(() => {
  upstream.mockReset();
  global.fetch = upstream;
});
afterEach(() => {
  global.fetch = originalFetch;
});

test("returns the registered PDF mirror when EGX responds with a server error", async () => {
  setRow({ grounded_disclosure: { status: "verified", source_url: official, mirror_url: mirror } });
  upstream.mockResolvedValueOnce(new Response('{"error":"configuration"}', { status: 500 }))
    .mockResolvedValueOnce(new Response("%PDF-test", { headers: { "Content-Type": "application/pdf" } }));
  const response = await GET(req, params);
  expect(response.status).toBe(200);
  expect(response.headers.get("content-type")).toBe("application/pdf");
  expect(await response.text()).toBe("%PDF-test");
  expect(upstream.mock.calls.map(([url]) => url)).toEqual([official, mirror]);
});

test("legacy records do not return upstream JSON as a PDF or use another filing", async () => {
  setRow(null);
  upstream.mockResolvedValueOnce(new Response('{"error":"configuration"}'));
  const response = await GET(req, params);
  expect(response.status).toBe(404);
  expect(response.headers.get("cache-control")).toBe("no-store");
  expect(upstream.mock.calls.map(([url]) => url)).toEqual([official, "https://www.egx.com.eg/downloads/Bulletins/348636_1.pdf"]);
});



test("ignores the mirror of a different announcement", async () => {
  setRow({ grounded_disclosure: { status: "verified", source_url: official, mirror_url: mirror, announcement_id: "egx:299366" } });
  upstream.mockResolvedValue(new Response(null, { status: 404 }));
  const response = await GET(req, params);
  expect(response.status).toBe(404);
  expect(upstream.mock.calls.map(([url]) => url)).toEqual([official, "https://www.egx.com.eg/downloads/Bulletins/348636_1.pdf"]);
});
