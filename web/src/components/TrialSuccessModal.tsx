"use client";

import { useEffect, useRef, useState } from "react";
import { Bot, CheckCircle2, ExternalLink, Send, X } from "lucide-react";
import { useLanguage } from "@/contexts/LanguageContext";
import { useDialogFocus } from "@/lib/use-dialog-focus";
import {
  TRIAL_AUTOSTART_EVENT,
  TRIAL_SUCCESS_EVENT,
  clearTrialAutostart,
  selectTrialGoal,
  type TrialSuccessEventDetail,
} from "@/lib/trial-onboarding";

export default function TrialSuccessModal() {
  const { language } = useLanguage();
  const isAr = language === "ar";
  const [isOpen, setIsOpen] = useState(false);
  const [inviteLink, setInviteLink] = useState<string | null>(null);
  const [telegramSent, setTelegramSent] = useState(false);
  const dialogRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const success = (event: Event) => {
      const detail =
        (event as CustomEvent<TrialSuccessEventDetail>).detail || {};
      setInviteLink(detail.invite_link || null);
      setTelegramSent(Boolean(detail.telegram_sent));
      setIsOpen(true);
    };
    window.addEventListener(TRIAL_SUCCESS_EVENT, success);
    return () => window.removeEventListener(TRIAL_SUCCESS_EVENT, success);
  }, []);
  const close = (chat = false) => {
    setIsOpen(false);
    if (chat) window.dispatchEvent(new CustomEvent(TRIAL_AUTOSTART_EVENT));
    else clearTrialAutostart();
  };
  useDialogFocus(dialogRef, isOpen, () => close());
  if (!isOpen) return null;
  return (
    <div
      className="onboarding-overlay neobrutal-layout"
      dir={isAr ? "rtl" : "ltr"}
      role="dialog"
      aria-modal="true"
      aria-labelledby="trial-success-title"
      onClick={() => close()}
    >
      <div
        ref={dialogRef}
        tabIndex={-1}
        className="onboarding-dialog p-5 sm:p-7"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3">
          <span className="onboarding-badge inline-flex items-center gap-2 px-2 py-1 text-xs font-black">
            <CheckCircle2 className="h-4 w-4" />
            {isAr ? "تجربتك نشطة لمدة 3 أيام" : "Your 3-day trial is active"}
          </span>
          <button
            type="button"
            onClick={() => close()}
            aria-label={isAr ? "إغلاق" : "Close"}
            className="onboarding-icon-button grid h-11 w-11 shrink-0 place-items-center"
          >
            <X className="h-5 w-5" />
          </button>
        </div>
        <h2 id="trial-success-title" className="mt-4 text-2xl font-black">
          {isAr ? "أهلاً بك في باقة EGX BOTS Pro" : "Welcome to EGX BOTS Pro"}
        </h2>
        <p className="mt-3 text-sm leading-7 text-zinc-600 dark:text-zinc-300">
          {isAr
            ? "ابدأ بالأداة اللي تحتاجها. تقدر تجرب ARTORO أو تتصفح أدوات التحليل، وتربط تليجرام وقت ما تحب."
            : "Start with the tool you need. Try ARTORO or explore the research tools, and connect Telegram whenever you like."}
        </p>
        <fieldset className="mt-5 grid gap-2">
          <legend className="mb-2 text-sm font-bold">{isAr ? "إيه اللي عايز تجربه أولاً؟" : "What would you like to try first?"}</legend>
          {[
            ["تحليل محفظتي", "Review my portfolio", "ساعدني أراجع محفظتي، واسألني عن المراكز الناقصة قبل الحساب"],
            ["فرص السوق", "Market opportunities", "قارن 3 فرص في السوق مع المخاطر وحداثة الأسعار"],
            ["القيمة العادلة", "Fair value", "ساعدني أفهم القيمة العادلة لسهم، واسألني عن رمز السهم أولاً"],
          ].map(([ar, en, prompt]) => (
            <button key={en} type="button" className="onboarding-choice min-h-12 px-3 py-2 text-sm"
              onClick={() => { selectTrialGoal(isAr ? prompt : en + ". Ask me for the required details first."); close(true); }}>
              {isAr ? ar : en}
            </button>
          ))}
        </fieldset>
        <button
          type="button"
          onClick={() => close(true)}
          className="auth-primary mt-6 gap-2"
        >
          <Bot className="h-5 w-5" />
          {isAr
            ? "اختار سؤالك الأول في الشات"
            : "Choose your first chat question"}
        </button>
        <button
          type="button"
          onClick={() => close()}
          className="auth-secondary mt-3"
        >
          {isAr ? "تصفح المنصة" : "Browse platform"}
        </button>
        <div className="mt-6 border-t-2 border-black pt-4 dark:border-white">
          <p className="mb-3 flex items-center gap-2 text-sm font-black">
            <Send className="h-4 w-4" />
            {isAr ? "تليجرام اختياري" : "Telegram is optional"}
          </p>
          <a
            href={inviteLink || "/profile#telegram"}
            target={inviteLink ? "_blank" : undefined}
            rel={inviteLink ? "noopener noreferrer" : undefined}
            className="onboarding-choice flex min-h-12 items-center justify-center gap-2 px-3 py-2 text-sm font-bold"
          >
            {inviteLink
              ? isAr
                ? "انضم الآن لقناة إشارات VIP"
                : "Join the VIP signals channel"
              : isAr
                ? "عرض رابط قناة VIP في حسابك"
                : "View the VIP channel link in your profile"}
            <ExternalLink className="h-4 w-4 shrink-0" />
          </a>
          {telegramSent && (
            <p className="mt-3 text-xs leading-6 text-zinc-600 dark:text-zinc-300">
              {isAr
                ? "تم إرسال رابط القناة أيضاً إلى محادثتك على بوت تليجرام"
                : "The channel link was also sent to your Telegram bot chat"}
            </p>
          )}
        </div>
      </div>
    </div>
  );
}
