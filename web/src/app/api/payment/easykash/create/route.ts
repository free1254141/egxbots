import { NextRequest, NextResponse } from "next/server";
import { normalizeCheckoutMobile } from "@/lib/checkout-phone";
import { createSupabaseServerClient } from "@/lib/supabase/server";

export const runtime = "nodejs";
const BACKEND_URL = (process.env.PYTHON_BACKEND_URL || process.env.TRADING_SIGNALS_API_URL || "http://127.0.0.1:8000").replace(/\/$/, "");

export async function POST(req: NextRequest) {
  const auth = await createSupabaseServerClient(req);
  const { data: { user } } = await auth.auth.getUser();
  if (!user) return NextResponse.json({ detail: "Unauthorized" }, { status: 401 });
  const expectedOwner = req.headers.get("x-egxbots-checkout-owner");
  if (expectedOwner && expectedOwner !== user.id) {
    return NextResponse.json({ detail: "Account changed" }, {
      status: 403, headers: { "Cache-Control": "private, no-store, max-age=0" },
    });
  }
  const { data: { session } } = await auth.auth.getSession();
  if (!session?.access_token) return NextResponse.json({ detail: "Unauthorized" }, { status: 401 });
  const body = await req.json().catch(() => ({}));
  const mobile = normalizeCheckoutMobile(body?.mobile);
  if (!mobile) {
    return NextResponse.json(
      { detail: "أدخل رقم موبايل صحيح (مصري 01XXXXXXXXX أو دولي بمفتاح الدولة مثل +9665XXXXXXXX)" },
      { status: 400, headers: { "Cache-Control": "private, no-store, max-age=0" } }
    );
  }
  const promoCode = typeof body?.promo_code === "string" ? body.promo_code.trim().toUpperCase().slice(0, 32) : "";
  const rawMarket = String(body?.market || "").trim().toLowerCase();
  const market = rawMarket === "tasi" || rawMarket === "uae" || rawMarket === "qatar" ? rawMarket : "egx";
  const rawDurationMonths = body?.duration_months;
  let durationMonths: number | undefined;
  if (rawDurationMonths !== undefined && rawDurationMonths !== null && rawDurationMonths !== "") {
    const parsed = Number(rawDurationMonths);
    if (!Number.isInteger(parsed) || parsed < 1 || parsed > 12) {
      return NextResponse.json(
        { detail: "اختر مدة اشتراك صحيحة بين 1 و 12 شهراً" },
        { status: 400 }
      );
    }
    durationMonths = parsed;
  }

  try {
    const response = await fetch(`${BACKEND_URL}/payment/easykash/create`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${session.access_token}` },
      body: JSON.stringify({
        user_id: user.id,
        plan_id: typeof body?.plan_id === "string" ? body.plan_id : "pro",
        email: user.email || "",
        name: String(user.user_metadata?.full_name || user.user_metadata?.name || "EGX Bots user").slice(0, 100),
        mobile,
        promo_code: promoCode,
        market,
        ...(durationMonths !== undefined ? { duration_months: durationMonths } : {}),
      }),
      cache: "no-store",
    });
    return NextResponse.json(await response.json().catch(() => ({})), { status: response.status });
  } catch {
    return NextResponse.json({ detail: "تعذر الاتصال بخدمة الدفع" }, { status: 503 });
  }
}
