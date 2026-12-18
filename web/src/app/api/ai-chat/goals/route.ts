import { NextRequest, NextResponse } from "next/server";
import { readAccessToken } from "@/lib/supabase/read-session";

export const dynamic = "force-dynamic";

async function proxy(request: NextRequest) {
  const supabaseUrl = process.env.NEXT_PUBLIC_SUPABASE_URL || process.env.SUPABASE_URL || "";
  const token = request.headers.get("authorization")?.replace(/^Bearer\s+/i, "")
    || (supabaseUrl ? readAccessToken(request.cookies, supabaseUrl) : null);
  if (!token) return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  const origin = (process.env.TRADING_SIGNALS_API_URL || process.env.PYTHON_BACKEND_URL
    || "https://weeasdwee-ai-bot.hf.space").replace(/\/$/, "");
  try {
    const response = await fetch(`${origin}/api/ai_chat/goals`, {
      method: request.method,
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: request.method === "POST" ? await request.text() : undefined,
      cache: "no-store",
    });
    return new NextResponse(response.body, {
      status: response.status,
      headers: { "Content-Type": "application/json", "Cache-Control": "private, no-store" },
    });
  } catch {
    return NextResponse.json({ error: "Goal service unavailable" }, { status: 502 });
  }
}

export const GET = proxy;
export const POST = proxy;
