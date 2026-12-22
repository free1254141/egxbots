import { createHash } from "node:crypto";
import { type NextRequest, NextResponse } from "next/server";
import { approvePendingRegistration, nativePushDisabledForUser } from "@/lib/native-push-store";
import { getSupabaseServiceClient } from "@/lib/supabase/route-data";
import { createSupabaseServerClient } from "@/lib/supabase/server";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
const opaque = /^[A-Za-z0-9_-]{43}$/;

// Server-side approval for native device-code registration. The APK opens
// this URL in the TWA; if the account is already signed in, the pending
// device is bound automatically and the user lands back in the app. No web
// bridge, no client JS, no cache dependency. The code is 256-bit random
// and only its hash is stored; approval requires the account session.
export async function GET(req: NextRequest) {
  const code = req.nextUrl.searchParams.get("code") || "";
  const home = new URL("/?source=twa", req.nextUrl.origin);
  if (!opaque.test(code)) return NextResponse.redirect(home);
  try {
    const auth = await createSupabaseServerClient(req);
    const { data, error } = await auth.auth.getUser();
    if (error || !data.user || data.user.is_anonymous) {
      const login = new URL("/login", req.nextUrl.origin);
      login.searchParams.set("redirect", `/api/android-push/approve?code=${code}`);
      return NextResponse.redirect(login);
    }
    const db = getSupabaseServiceClient();
    if (!(await nativePushDisabledForUser(db, data.user.id))) {
      await approvePendingRegistration(db, {
        codeHash: createHash("sha256").update(code).digest("hex"),
        userId: data.user.id,
      });
    }
  } catch { /* fall through to the app; native polling reports the state */ }
  home.searchParams.set("push", "linked");
  return NextResponse.redirect(home);
}
