"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Clock3, ArrowLeft, ArrowRight, X } from "lucide-react";
import { useAuth } from "@/contexts/AuthContext";
import { useLanguage } from "@/contexts/LanguageContext";
import { fetchUserQuotaCached, invalidateUserQuotaCache } from "@/lib/user-quota-client";
import { hfAuthFetch } from "@/lib/hf-browser-client";
import { trialJourney, type TrialJourneyPlan } from "@/lib/trial-journey";

export default function TrialJourneyCard({ placement = "page" }: { placement?: "page" | "chat" }) {
  const { user } = useAuth();
  const { language } = useLanguage();
  const pathname = usePathname();
  const [snapshot, setSnapshot] = useState<{ owner: string; plan: TrialJourneyPlan } | null>(null);
  const [now, setNow] = useState(Date.now);
  const [dismissedKey, setDismissedKey] = useState<string | null>(null);
  const lastRefresh = useRef(0);
  const isAr = language === "ar";
  const hidden = !pathname || /^\/(login|signup|forgot-password|update-password|admin|pricing)(\/|$)/.test(pathname) || (placement === "page" && pathname.startsWith("/chat"));
  useEffect(() => {
    if (!user?.id || hidden) return;
    const owner = user.id;
    lastRefresh.current = 0;
    let current = true;
    const refresh = () => {
      if (document.visibilityState === "hidden" || Date.now() - lastRefresh.current < 1000) return;
      lastRefresh.current = Date.now();
      void fetchUserQuotaCached(owner).then(result => {
        if (current && result?.ok) setSnapshot({ owner, plan: result.plan });
      }).catch(() => {});
    };
    refresh();
    const onFocus = () => { setNow(Date.now()); refresh(); };
    const onEntitlements = () => { invalidateUserQuotaCache(owner); lastRefresh.current = 0; onFocus(); };
    window.addEventListener("egx:entitlements-updated", onEntitlements);
    document.addEventListener("visibilitychange", onFocus);
    return () => { current = false; window.removeEventListener("egx:entitlements-updated", onEntitlements); document.removeEventListener("visibilitychange", onFocus); };
  }, [user?.id, hidden]);
  const journey = trialJourney(snapshot?.owner === user?.id ? snapshot?.plan || null : null, now);
  useEffect(() => {
    if (!journey || journey.stage === "expired" || hidden) return;
    const timer = window.setTimeout(() => {
      if (document.visibilityState !== "hidden") setNow(Date.now());
    }, Math.min(60000, Math.max(1, journey.expiresAt - Date.now())));
    return () => window.clearTimeout(timer);
  }, [now, journey?.expiresAt, journey?.stage, hidden]);
  const dismissKey = user && journey ? `egxbots_trial_journey:${user.id}:${journey.expiresAt}:${journey.stage}` : null;
  useEffect(() => {
    if (!dismissKey) return;
    try { setDismissedKey(sessionStorage.getItem(dismissKey) === "1" ? dismissKey : null); } catch {}
  }, [dismissKey]);
  if (hidden || !user || !journey || dismissedKey === dismissKey) return null;
  const expired = journey.stage === "expired";
  const ending = journey.stage === "expiring";
  const title = expired ? isAr ? "تجربتك خلصت، وبياناتك محفوظة" : "Your trial ended. Your data is saved" : ending ? isAr ? "تجربتك قربت تخلص" : "Your trial is ending soon" : isAr ? "استفيد من تجربة Pro" : "Make the most of your Pro trial";
  const deadline = new Intl.DateTimeFormat(isAr ? "ar-EG" : "en-GB", { timeZone: "Africa/Cairo", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }).format(journey.expiresAt);
  const track = (action: string) => {
    void hfAuthFetch("/api/analytics/events", {
      method: "POST", headers: { "content-type": "application/json" }, keepalive: true,
      body: JSON.stringify({ event_name: "feature_use", path: pathname, metadata: { feature: "trial_journey", action, stage: journey.stage } }),
    }, { requireToken: true }).catch(() => {});
  };
  const Arrow = isAr ? ArrowLeft : ArrowRight;
  return <aside dir={isAr ? "rtl" : "ltr"} aria-label={isAr ? "حالة التجربة المجانية" : "Free trial status"} className={`neobrutal-layout shrink-0 ${placement === "chat" ? "px-3 py-2" : "mb-5 pt-3"}`}>
    <div className="onboarding-choice relative px-3 py-3 pe-12 text-black dark:text-white">
      <button type="button" aria-label={isAr ? "إخفاء تذكير التجربة" : "Dismiss trial reminder"} onClick={() => { setDismissedKey(dismissKey); if(dismissKey) { try { sessionStorage.setItem(dismissKey,"1"); } catch {} } }} className="absolute end-0 top-0 grid h-11 w-11 place-items-center"><X className="h-4 w-4" /></button>
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <div className="min-w-0"><h2 className="flex items-center gap-2 text-sm font-black"><Clock3 className="h-4 w-4 shrink-0" />{title}</h2><p className="mt-1 text-xs leading-5 text-zinc-600 dark:text-zinc-300">{expired ? isAr ? "اختار الباقة المناسبة عشان تكمل أدوات Pro. الأدوات المجانية تفضل متاحة." : "Choose a plan to continue with Pro tools. Free tools remain available." : isAr ? `متبقي حتى ${deadline} بتوقيت القاهرة. ${ending ? "تقدر تختار باقتك من دلوقتي." : "جرّب سؤالًا تقدر تعدّله وترسله بنفسك."}` : `Available until ${deadline}, Cairo time. ${ending ? "You can choose your plan now." : "Try a question you can edit and send yourself."}`}</p></div>
        <div className="flex flex-wrap items-center gap-3 shrink-0">
          {!expired && !ending && placement !== "chat" && <Link href="/chat" prefetch={false} onClick={()=>track("try_chat")} className="inline-flex min-h-11 items-center text-xs font-black underline underline-offset-4">{isAr ? "افتح ARTORO" : "Open ARTORO"}</Link>}
          <Link href={`/pricing?plan=pro&from=trial_${journey.stage}_inline`} prefetch={false} onClick={()=>track("upgrade")} className="onboarding-badge inline-flex min-h-11 items-center justify-center gap-2 px-3 text-xs font-black">{isAr ? "اختار باقتك" : "Choose your plan"}<Arrow className="h-4 w-4" /></Link>
        </div>
      </div>
      {!expired && !ending && <p className="mt-2 text-xs leading-5 text-zinc-700 dark:text-zinc-200">
        {isAr ? "مثال: اشرح لي الدعم والمقاومة لسهم أختاره، واذكر تاريخ البيانات." : "Example: Explain support and resistance for a stock I choose, and tell me the data date."}
      </p>}
    </div>
  </aside>;
}
