import { NextRequest, NextResponse } from "next/server";
import { getSupabaseClient } from "@/lib/supabase/route-data";
import { officialDisclosureSource, type DisclosureItem } from "@/lib/disclosures-analytics";

export const revalidate = 604800;

const MAX_PDF_BYTES = 15 * 1024 * 1024;
const PDF_CACHE_HEADERS = {
  "Cache-Control": "public, max-age=604800, s-maxage=2592000, stale-while-revalidate=2592000, immutable",
  "Vercel-CDN-Cache-Control": "public, s-maxage=2592000, stale-while-revalidate=2592000, immutable",
  "X-Content-Type-Options": "nosniff",
  "Referrer-Policy": "no-referrer",
};

function publicPdfUrl(value: string | null | undefined): URL | null {
  if (!value || !/^https:\/\/[a-z0-9.-]+\/[!-~]+$/i.test(value) || value.length > 1500) return null;
  if (/\\|[?#]|%(?:2f|5c|0[0-9a-f]|1[0-9a-f])/i.test(value)) return null;
  try {
    const rawPath = decodeURIComponent(value.slice(value.indexOf("/", 8)));
    if (rawPath.split("/").some(p => p === "." || p === "..")) return null;
    return new URL(value);
  } catch {
    return null;
  }
}

function officialCandidates(url: URL) {
  const paths = [
    ["beta.egx.com.eg", "/api/news-attachments/"],
    ["www.egx.com.eg", "/downloads/Bulletins/"],
    ["egx.com.eg", "/downloads/Bulletins/"],
  ];
  const original = url.href;
  const name = /\/(\d+_\d+\.pdf)$/.exec(url.pathname)?.[1];
  if (!name || !paths.some(([host, prefix]) => url.hostname === host && url.pathname === prefix + name)) return [original];
  const [target, prefix] = url.hostname === "beta.egx.com.eg" ? paths[1] : paths[0];
  return [original, "https://" + target + prefix + name];
}

async function fetchPdfBytes(url: string): Promise<ArrayBuffer | null> {
  try {
    const response = await fetch(url, {
      headers: { Accept: "application/pdf,*/*" },
      redirect: "error",
      signal: AbortSignal.timeout(8_000),
    });
    if (!response.ok || !response.body || Number(response.headers.get("content-length")) > MAX_PDF_BYTES) return null;
    const reader = response.body.getReader();
    const chunks: Uint8Array[] = [];
    let length = 0;
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      length += value.byteLength;
      if (length > MAX_PDF_BYTES) {
        await reader.cancel();
        return null;
      }
      chunks.push(value);
    }
    const bytes = new Uint8Array(length);
    let offset = 0;
    for (const chunk of chunks) {
      bytes.set(chunk, offset);
      offset += chunk.byteLength;
    }
    return Buffer.from(bytes.subarray(0, 5)).toString("ascii") === "%PDF-" ? bytes.buffer : null;
  } catch {
    return null;
  }
}

function allowedCandidates(item: Pick<DisclosureItem, "source_url" | "metadata">): string[] {
  const grounding = item.metadata?.grounded_disclosure;
  const source = publicPdfUrl(grounding?.source_url ?? item.source_url);
  if (!source) return [];
  if (grounding) {
    if (grounding.status !== "verified" || !officialDisclosureSource(source.href)) return [];
    const [primary, ...fallback] = officialCandidates(source);
    const mirror = publicPdfUrl(grounding.mirror_url);
    const id = mirror?.hostname === "foudalens.com"
      ? /^\/disclosures\/[A-Z0-9_-]+\.CA\/[a-z0-9_-]+\/\d{4}-\d{2}-\d{2}_(\d{1,12})_\d+\.pdf$/.exec(mirror.pathname)?.[1]
      : null;
    return [primary, ...(mirror && id && (!grounding.announcement_id || grounding.announcement_id === "egx:" + id) ? [mirror.href] : []), ...fallback];
  }
  if (
    (source.hostname === "static.mubasher.info" && /^\/File\.(Mix_Announcement_File|Story_File)\//.test(source.pathname))
    || (source.hostname === "beta.egx.com.eg" && source.pathname.startsWith("/api/news-attachments/"))
    || (["egx.com.eg", "www.egx.com.eg"].includes(source.hostname) && source.pathname.startsWith("/downloads/Bulletins/"))
  ) {
    if (source.pathname.toLowerCase().endsWith(".pdf")) return officialCandidates(source);
  }
  return [];
}

export async function GET(_req: NextRequest, context: { params: Promise<{ id: string }> }) {
  const { id } = await context.params;
  if (!/^[a-zA-Z0-9_-]{1,80}$/.test(id)) {
    return NextResponse.json({ error: "Invalid disclosure ID" }, { status: 400, headers: { "Cache-Control": "no-store" } });
  }

  try {
    const { data } = await getSupabaseClient().from("egx_disclosures")
      .select("symbol, source_url, metadata").eq("id", id).maybeSingle();
    if (data) {
      for (const url of allowedCandidates(data)) {
        const pdf = await fetchPdfBytes(url);
        if (pdf) {
          const symbol = String(data.symbol ?? "").replace(/[^A-Za-z0-9_-]/g, "") || "official";
          return new NextResponse(pdf, {
            headers: {
              ...PDF_CACHE_HEADERS,
              "Content-Type": "application/pdf",
              "Content-Disposition": 'inline; filename="egx_disclosure_' + symbol + '.pdf"',
            },
          });
        }
      }
    }
  } catch {
    console.warn("Disclosure PDF lookup failed");
  }
  return NextResponse.json({ error: "PDF document unavailable" }, { status: 404, headers: { "Cache-Control": "no-store" } });
}
