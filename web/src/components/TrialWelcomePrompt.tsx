"use client";

import { Loader2, Sparkles } from "lucide-react";
import Link from "next/link";

type Props = {
  isAr: boolean;
  activating: boolean;
  eligible: boolean;
  message: string | null;
  onActivate: () => void;
  onDismiss: () => void;
  onPricing?: () => void;
  placement?: "page" | "chat" | "dialog";
};

export default function TrialWelcomePrompt({
  isAr, activating, eligible, message, onActivate, onDismiss, onPricing, placement = "page",
}: Props) {
  const inDialog = placement === "dialog";
  return (
    <section
      dir={isAr ? "rtl" : "ltr"}
      aria-label={isAr ? "تجربة Pro المجانية" : "Free Pro trial"}
      className={inDialog ? "" : placement === "chat" ? "neobrutal-layout px-3 py-2" : "neobrutal-layout mb-4 pt-2"}
    >
      <div className={inDialog ? "space-y-3" : "onboarding-choice flex flex-wrap items-center justify-between gap-x-4 gap-y-2 px-3 py-2 text-black dark:text-white"}>
        <div className="min-w-0">
          {!inDialog && (
            <h2 className="flex items-center gap-2 text-sm font-black">
              <Sparkles className="h-4 w-4 shrink-0" aria-hidden="true" />
              {isAr ? "جرّب Pro مجانًا لمدة 3 أيام" : "Try Pro free for 3 days"}
            </h2>
          )}
          <p className="mt-0.5 text-xs leading-5 text-zinc-600 dark:text-zinc-300">
            {isAr
              ? "جرّب مزايا ARTORO Pro: تحليل صور الشارت وأدوات المحفظة المتقدمة. بدون بطاقة أو رسوم تلقائية، وربط تليجرام اختياري."
              : "Try ARTORO Pro: chart image analysis and expanded portfolio tools. No card or automatic charge. Telegram is optional."}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          {eligible && <button
            type="button"
            disabled={activating}
            aria-busy={activating}
            onClick={onActivate}
            className="onboarding-badge inline-flex min-h-11 items-center justify-center gap-2 px-3 text-xs font-black disabled:opacity-60"
          >
            {activating && <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />}
            {activating
              ? isAr ? "جاري التفعيل…" : "Activating…"
              : isAr ? "فعّل تجربة الـ3 أيام" : "Activate 3-day trial"}
          </button>}
          {eligible && onPricing && !activating && <Link href="/pricing?from=trial_offer" prefetch={false} onClick={onPricing} className="inline-flex min-h-11 items-center text-xs font-bold underline underline-offset-4">{isAr ? "قارن الباقات" : "Compare plans"}</Link>}
          <button
            type="button"
            onClick={onDismiss}
            className="min-h-11 px-1 text-xs font-bold underline underline-offset-4"
          >
            {activating ? isAr ? "إخفاء" : "Dismiss" : isAr ? "كمّل مجانًا" : "Continue for free"}
          </button>
        </div>
        {message && <p role="status" className="w-full text-xs font-semibold">{message}</p>}
      </div>
    </section>
  );
}
