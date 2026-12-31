"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { Bot, BriefcaseBusiness, ExternalLink, Send, X } from "lucide-react";
import { useAuth } from "@/contexts/AuthContext";
import { useLanguage } from "@/contexts/LanguageContext";
import { useDialogFocus } from "@/lib/use-dialog-focus";
import {
  ONBOARDING_PORTFOLIO_DRAFT,
  ONBOARDING_STOCK_DRAFT,
  TRIAL_SUCCESS_EVENT,
  clearTrialAutostart,
  openOnboardingChatDraft,
  type TrialSuccessEventDetail,
} from "@/lib/trial-onboarding";

export default function TrialSuccessModal() {
  const { user } = useAuth();
  const { language } = useLanguage();
  const isAr = language === "ar";
  const [success, setSuccess] = useState<{ owner: string; trial: TrialSuccessEventDetail } | null>(null);
  const [stock, setStock] = useState("");
  const dialogRef = useRef<HTMLDivElement>(null);
  const owner = user?.id;
  useEffect(() => {
    setSuccess(null);
    if (!owner) return;
    const show = (event: Event) => {
      const trial = (event as CustomEvent<TrialSuccessEventDetail>).detail || {};
      setStock("");
      setSuccess({ owner, trial });
    };
    window.addEventListener(TRIAL_SUCCESS_EVENT, show);
    return () => window.removeEventListener(TRIAL_SUCCESS_EVENT, show);
  }, [owner]);

  const close = () => {
    setSuccess(null);
    clearTrialAutostart();
  };
  const current = success?.owner === owner ? success?.trial : null;
  useDialogFocus(dialogRef, Boolean(current), close);
  if (!current) return null;

  const expiry = Date.parse(current.expires_at || "");
  const deadline = Number.isFinite(expiry) && expiry > Date.now()
    ? new Intl.DateTimeFormat(isAr ? "ar-EG" : "en-GB", {
        timeZone: "Africa/Cairo", day: "numeric", month: "short", hour: "numeric", minute: "2-digit",
      }).format(expiry)
    : null;
  const startDraft = (portfolio: boolean) => {
    const prompts = portfolio ? ONBOARDING_PORTFOLIO_DRAFT : ONBOARDING_STOCK_DRAFT;
    const symbol = stock.trim();
    const prompt = !portfolio && symbol
      ? (isAr
        ? `حلل سهم ${symbol} واشرح الدعم والمقاومة واذكر تاريخ البيانات.`
        : `Analyze ${symbol}, explain support and resistance and include the data date.`)
      : isAr ? prompts.ar : prompts.en;
    close();
    openOnboardingChatDraft({ prompt, returnToPortfolio: portfolio });
  };

  return (
    <div
      className="onboarding-overlay neobrutal-layout"
      dir={isAr ? "rtl" : "ltr"}
      role="dialog"
      aria-modal="true"
      aria-labelledby="trial-success-title"
      onClick={close}
    >
      <div ref={dialogRef} tabIndex={-1} className="onboarding-dialog p-5 sm:p-7"
        onClick={(event) => event.stopPropagation()}>
        <div className="flex items-start justify-between gap-3">
          <h2 id="trial-success-title" className="text-2xl font-black">
            {isAr ? "تجربة Pro نشطة" : "Your Pro trial is active"}
          </h2>
          <button type="button" onClick={close} aria-label={isAr ? "إغلاق" : "Close"}
            className="onboarding-icon-button grid h-11 w-11 shrink-0 place-items-center">
            <X className="h-5 w-5" />
          </button>
        </div>
        {deadline && <p className="mt-2 text-sm font-semibold">
          {isAr ? `التجربة متاحة لحد ${deadline} بتوقيت القاهرة.` : `Your trial is available until ${deadline}, Cairo time.`}
        </p>}
        <p className="mt-3 text-sm leading-6 text-zinc-600 dark:text-zinc-300">
          {isAr ? "اختار سهم أو راجع محفظتك. هنجهّز سؤالك في الشات، راجعه واضغط إرسال." : "Choose a stock or your portfolio. Review the draft in ARTORO and tap Send."}
        </p>
        <div className="mt-4 grid gap-2">
          <label className="grid gap-1 text-sm font-bold">
            {isAr ? "اسم السهم أو رمزه (اختياري)" : "Stock name or ticker (optional)"}
            <input type="text" maxLength={48} value={stock} onChange={e => setStock(e.target.value)}
              placeholder={isAr ? "مثلاً فوري أو FWRY" : "e.g. FWRY"} dir="auto" autoComplete="off"
              className="min-h-11 rounded-lg border-2 border-zinc-500 bg-transparent px-3 text-base" />
          </label>
          <button type="button" onClick={() => startDraft(false)} className="auth-primary gap-2">
            <Bot className="h-5 w-5" aria-hidden="true" />
            {stock.trim() ? (isAr ? "جهّز سؤال التحليل في الشات" : "Draft a stock question") : (isAr ? "افهم تحليل سهم" : "Understand a stock")}
          </button>
          <button type="button" onClick={() => startDraft(true)} className="auth-secondary gap-2">
            <BriefcaseBusiness className="h-5 w-5" aria-hidden="true" />
            {isAr ? "راجع محفظتي مع ARTORO" : "Review my portfolio with ARTORO"}
          </button>
          <Link href="/profile#portfolio" prefetch={false} className="min-h-11 px-2 text-center text-sm font-bold underline leading-[2.75rem]" onClick={close}>
            {isAr ? "افتح محفظتي" : "Open my portfolio"}
          </Link>
        </div>
        <div className="mt-4 border-t-2 border-black pt-4 dark:border-white">
          <p className="mb-2 flex items-center gap-2 text-sm font-black">
            <Send className="h-4 w-4" aria-hidden="true" />
            {isAr ? "تليجرام اختياري" : "Telegram is optional"}
          </p>
          {current.invite_link ? (
            <a href={current.invite_link} target="_blank" rel="noopener noreferrer"
              className="onboarding-choice flex min-h-11 items-center justify-center gap-2 px-3 py-2 text-sm font-bold">
              {isAr ? "انضم لقناة VIP" : "Join the VIP channel"}
              <ExternalLink className="h-4 w-4 shrink-0" aria-hidden="true" />
            </a>
          ) : (
            <Link href="/profile#telegram" prefetch={false} onClick={close}
              className="onboarding-choice flex min-h-11 items-center justify-center gap-2 px-3 py-2 text-sm font-bold">
              {isAr ? "افتح إعدادات تليجرام" : "Open Telegram settings"}
            </Link>
          )}
          {current.telegram_sent && <p className="mt-2 text-xs leading-5 text-zinc-600 dark:text-zinc-300">
            {isAr ? "رابط القناة موجود كمان في محادثتك مع بوت تليجرام." : "The channel link is also in your Telegram bot chat."}
          </p>}
        </div>
        <button type="button" onClick={close} className="mt-3 min-h-11 w-full text-sm font-bold underline">
          {isAr ? "تصفح المنصة" : "Browse platform"}
        </button>
      </div>
    </div>
  );
}