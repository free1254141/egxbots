import { createHash, randomUUID } from "node:crypto";
import { type NextRequest, NextResponse } from "next/server";
import { ANDROID_APK_URL } from "@/lib/android-download";
import { getSupabaseServiceClient } from "@/lib/supabase/route-data";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

function isPreviewBot(userAgent: string) {
  return /bot|crawler|spider|preview|facebookexternalhit|slackbot|discordbot|whatsapp|telegrambot/i.test(userAgent);
}

export async function GET(req: NextRequest) {
  const userAgent = req.headers.get("user-agent") || "";
  const campaign = (req.nextUrl.searchParams.get("s") || "telegram_ad")
    .replace(/[^A-Za-z0-9_-]/g, "").slice(0, 40) || "telegram_ad";

  if (!isPreviewBot(userAgent)) {
    try {
      const now = new Date();
      const day = new Intl.DateTimeFormat("en-CA", {
        timeZone: "Africa/Cairo", year: "numeric", month: "2-digit", day: "2-digit",
      }).format(now);
      const forwarded = (req.headers.get("x-forwarded-for") || "").split(",")[0].trim();
      const visitor = createHash("sha256")
        .update(`${forwarded}|${userAgent}|${day}|artoro-apk-redirect`)
        .digest("hex").slice(0, 24);
      const db = getSupabaseServiceClient();
      await db.from("market_cache").insert({
        cache_key: `artoro_apk_download_${now.getTime()}_${randomUUID().slice(0, 8)}`,
        country: "ARTORO_APK",
        payload: { source: campaign, visitor, day, at: now.toISOString() },
        computed_at: now.toISOString(),
      });
    } catch {
      // Tracking must never block the download.
    }
  }

  const response = NextResponse.redirect(ANDROID_APK_URL, 302);
  response.headers.set("Cache-Control", "private, no-store, max-age=0");
  return response;
}
