import { NextRequest, NextResponse } from "next/server";
import { resolveHfBackendUrl } from "@/lib/hf-public-read";

export const dynamic = "force-dynamic";
export const maxDuration = 60;

// Legacy cron route is a secure forwarding shim, never a second scanner writer.
export async function GET(req: NextRequest) { return handleCron(req); }
export async function POST(req: NextRequest) { return handleCron(req); }
async function handleCron(req: NextRequest) {
  const cronSecret = process.env.CRON_SECRET;
  const adminKey = process.env.ADMIN_SECRET_KEY;
  const isAuthorized = Boolean(cronSecret && req.headers.get("authorization") === `Bearer ${cronSecret}`)
    || Boolean(adminKey && req.headers.get("x-admin-key") === adminKey);
  if (!isAuthorized) return NextResponse.json({error:"Unauthorized"}, {status:401});
  let body: any = {};
  if (req.method === "POST") { try { body = await req.json(); } catch {} }
  const force = req.nextUrl.searchParams.get("force") === "true" || body.force === true;
  if (req.nextUrl.searchParams.has("chat_id") || body.chat_id)
    return NextResponse.json({error:"Legacy recipient-specific scanner sending disabled"}, {status:410});
  if (!force) return NextResponse.json({ok:true, skipped:true, runner:"python-huggingface"});
  if (req.method !== "POST" || !adminKey || req.headers.get("x-admin-key") !== adminKey)
    return NextResponse.json({error:"Manual execution requires internal POST"}, {status:403});
  try {
    const target = new URL("/admin/scanner/trigger-now", resolveHfBackendUrl());
    target.searchParams.set("force", "true");
    target.searchParams.set("force_dispatch", String(body.force_dispatch === true));
    const response = await fetch(target, {method:"POST", headers:{"x-admin-key":adminKey}, cache:"no-store",
      signal:AbortSignal.timeout(55000), redirect:"error"});
    return NextResponse.json(await response.json(), {status:response.status});
  } catch { return NextResponse.json({error:"Scanner backend unavailable"}, {status:503}); }
}
