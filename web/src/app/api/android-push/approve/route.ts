import { createHash } from "node:crypto";
import { type NextRequest, NextResponse } from "next/server";
import { approvePendingRegistration, nativePushDisabledForUser, recordApproveOutcome } from "@/lib/native-push-store";
import { getSupabaseServiceClient } from "@/lib/supabase/route-data";
import { createSupabaseServerClient } from "@/lib/supabase/server";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
const opaque = /^[A-Za-z0-9_-]{43}$/;

// Server-side approval for native device-code registration. The APK opens
// this URL in the TWA; if the account session is readable, the pending
// device is bound automatically and the user lands back in the app.
//
// The server only reads the access token from cookies and never refreshes
// it (the browser owns refresh-token rotation), so an access token older
// than its lifetime reads as "no session" here even for a signed-in user.
// That used to bounce to /login, whose client-side return navigation to
// this API route silently dropped the approval: three releases left the
// request pending with no user and no trace. Now every branch records a
// diagnostic outcome on the pairing row, and the no-session branch lands
// on the notifications page, which refreshes the session in the browser
// and posts the approval with a Bearer token (device_approve).
export async function GET(req: NextRequest) {
  const code = req.nextUrl.searchParams.get("code") || "";
  const home = new URL("/?source=twa", req.nextUrl.origin);
  if (!opaque.test(code)) return NextResponse.redirect(home);
  const codeHash = createHash("sha256").update(code).digest("hex");
  try {
    const db = getSupabaseServiceClient();
    const auth = await createSupabaseServerClient(req);
    const { data, error } = await auth.auth.getUser();
    if (error || !data.user || data.user.is_anonymous) {
      await recordApproveOutcome(db, { codeHash, outcome: "no_session" }).catch(() => {});
      const page = new URL("/profile/android-push", req.nextUrl.origin);
      page.searchParams.set("approve_code", code);
      return NextResponse.redirect(page);
    }
    if (await nativePushDisabledForUser(db, data.user.id)) {
      await recordApproveOutcome(db, { codeHash, outcome: "account_opt_out" }).catch(() => {});
      const page = new URL("/profile/android-push", req.nextUrl.origin);
      page.searchParams.set("approve_code", code);
      return NextResponse.redirect(page);
    }
    await approvePendingRegistration(db, { codeHash, userId: data.user.id });
  } catch {
    try {
      await recordApproveOutcome(getSupabaseServiceClient(), { codeHash, outcome: "error" });
    } catch { /* native polling reports the state */ }
  }
  home.searchParams.set("push", "linked");
  return NextResponse.redirect(home);
}
