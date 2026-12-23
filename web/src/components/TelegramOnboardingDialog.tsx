"use client";

/**
 * TelegramOnboardingDialog
 * ─────────────────────────
 * Simple centered welcome offer dialog shown to eligible logged-in users
 * only when they explicitly open optional setup. They can link Telegram
 * or deliberately activate a free 3-day Pro trial.
 */

import React, { useEffect, useState, useCallback, useRef } from "react";
import { useDialogFocus } from "@/lib/use-dialog-focus";
import { useRouter } from "next/navigation";
import {
  X,
  Send,
  Copy,
  CheckCircle2,
  ExternalLink,
  Sparkles,
  Loader2,
  RefreshCw,
  MessageSquare,
} from "lucide-react";
import { useAuth } from "@/contexts/AuthContext";
import { useLanguage } from "@/contexts/LanguageContext";
import { toast } from "sonner";
import {
  fetchUserQuotaCached,
  invalidateUserQuotaCache,
} from "@/lib/user-quota-client";
import { broadcastEntitlements } from "@/lib/entitlements";
import {
  prepareTrialAutostart,
  clearTrialAutostart,
  triggerTrialSuccessModal,
} from "@/lib/trial-onboarding";
import {
  getTrialDeviceFingerprint,
  notifyTrialActivationError,
} from "@/lib/device-fingerprint";

const DISMISS_KEY_PREFIX = "egxbots_tg_onboard_dismissed_v1:";
export const OPEN_TELEGRAM_SETUP_EVENT = "egxbots:open-telegram-setup";
export const OPEN_TRIAL_SETUP_EVENT = "egxbots:open-trial-setup";
const DISMISS_TTL_MS = 24 * 3600 * 1000;

export default function TelegramOnboardingDialog() {
  const router = useRouter();
  const { user } = useAuth();
  const { language } = useLanguage();
  const isAr = language === "ar";

  const [mounted, setMounted] = useState(false);
  const [open, setOpen] = useState(false);
  const [trialEntry, setTrialEntry] = useState(false);
  const [telegramLinked, setTelegramLinked] = useState(false);
  const [waitingForLink, setWaitingForLink] = useState(false);
  const [checkingStatus, setCheckingStatus] = useState(false);
  const [activatingTrial, setActivatingTrial] = useState(false);
  const [trialEligible, setTrialEligible] = useState(false);
  const [quotaChecked, setQuotaChecked] = useState(false);
  const [copied, setCopied] = useState(false);

  const waitingRef = useRef(false);
  waitingRef.current = waitingForLink;

  useEffect(() => {
    setMounted(true);
  }, []);

  const effectiveUserId = user?.id || "";
  const dismissKey = user?.id ? `${DISMISS_KEY_PREFIX}${user.id}` : null;

  const markDismissed = useCallback(
    (ttlMs: number = DISMISS_TTL_MS) => {
      setOpen(false);
      setWaitingForLink(false);
      if (!dismissKey) return;
      try {
        localStorage.setItem(dismissKey, String(Date.now() + ttlMs));
      } catch {
        // ignore storage errors
      }
    },
    [dismissKey]
  );

  // Open only after an explicit setup action; entering the app never spends a trial.
  useEffect(() => {
    const showTelegram = () => { if (user?.id) { setTrialEntry(false); setTrialEligible(false); setQuotaChecked(false); setOpen(true); } };
    const showTrial = () => { if (user?.id) { setTrialEntry(true); setTrialEligible(false); setQuotaChecked(false); setOpen(true); } };
    window.addEventListener(OPEN_TELEGRAM_SETUP_EVENT, showTelegram);
    window.addEventListener(OPEN_TRIAL_SETUP_EVENT, showTrial);
    return () => {
      window.removeEventListener(OPEN_TELEGRAM_SETUP_EVENT, showTelegram);
      window.removeEventListener(OPEN_TRIAL_SETUP_EVENT, showTrial);
    };
  }, [user?.id]);

  useEffect(() => {
    if (!open || !user?.id) return;
    let active = true;
    void fetchUserQuotaCached(user.id).then(quota => {
      if (active && quota?.ok) {
        setTelegramLinked(Boolean(quota.plan?.telegram_linked));
        setTrialEligible(Boolean(quota.plan?.trial_eligible === true && !quota.plan?.is_pro && !quota.plan?.is_trial));
      } else if (active) {
        setTrialEligible(false);
      }
      if (active) setQuotaChecked(true);
    }).catch(() => { if (active) { setTrialEligible(false); setQuotaChecked(true); } });
    return () => { active = false; };
  }, [open, user?.id]);

  const dialogRef = useRef<HTMLDivElement>(null);
  useDialogFocus(dialogRef, open && Boolean(user?.id), markDismissed);

  // Re-check quota when user returns from Telegram app
  const recheckLinkStatus = useCallback(
    async (silent = false) => {
      if (!user?.id) return;
      setCheckingStatus(true);
      try {
        try {
          sessionStorage.removeItem("egxbots_trial_status_v3");
        } catch {
          // ignore
        }
        invalidateUserQuotaCache(user.id);
        const quota = await fetchUserQuotaCached(user.id, { force: true });
        const plan = quota?.plan || {};

        if (plan.is_trial || plan.is_pro) {
          broadcastEntitlements(true);
          toast.success(
            isAr
              ? "🎉 تم ربط تليجرام وتفعيل التجربة المجانية 3 أيام بنجاح!"
              : "🎉 Telegram linked & 3-day free Pro trial activated!"
          );
          markDismissed(30 * 24 * 3600 * 1000);
          return;
        }

        if (plan.telegram_linked) {
          setTelegramLinked(true);
          setWaitingForLink(false);
          toast.success(
            isAr
              ? "✅ تم ربط تليجرام بنجاح! اضغط الآن لتفعيل التجربة المجانية."
              : "✅ Telegram linked! Click below to activate your free trial."
          );
        } else if (!silent) {
          toast.info(
            isAr
              ? "لم يصل الربط بعد — تأكد من الضغط على Start داخل بوت @egxbots_bot"
              : "Not linked yet — make sure you tapped Start in @egxbots_bot"
          );
        }
      } catch {
        if (!silent) {
          toast.error(isAr ? "تعذّر التحقق من الحالة" : "Could not check status");
        }
      } finally {
        setCheckingStatus(false);
      }
    },
    [user?.id, isAr, markDismissed]
  );

  useEffect(() => {
    if (!open || !user?.id) return;
    const onVisibility = () => {
      if (document.visibilityState === "visible" && waitingRef.current) {
        void recheckLinkStatus(true);
      }
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => document.removeEventListener("visibilitychange", onVisibility);
  }, [open, user?.id, recheckLinkStatus]);

  const handleOpenTelegram = useCallback(() => {
    setWaitingForLink(true);
    try {
      sessionStorage.removeItem("egxbots_trial_status_v3");
    } catch {
      // ignore
    }
    if (user?.id) invalidateUserQuotaCache(user.id);
  }, [user?.id]);

  const handleCopyCode = useCallback(async () => {
    const code = `/start ${effectiveUserId}`;
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      setWaitingForLink(true);
      toast.success(
        isAr
          ? "✅ تم نسخ الكود — افتح @egxbots_bot في تليجرام وأرسله!"
          : "✅ Code copied — open @egxbots_bot on Telegram and send it!"
      );
      setTimeout(() => setCopied(false), 3000);
    } catch {
      toast.error(isAr ? "تعذّر نسخ الكود" : "Failed to copy code");
    }
  }, [effectiveUserId, isAr]);

  const handleActivateTrial = useCallback(async () => {
    if (!user?.id || !quotaChecked || !trialEligible || activatingTrial) return;
    setActivatingTrial(true);
    try {
      const variant = prepareTrialAutostart();
      const device_fp = await getTrialDeviceFingerprint();
      const res = await fetch("/api/subscription/trial", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ variant, device_fp }),
      });
      const data = await res.json();
      if (res.ok && data?.success) {
        invalidateUserQuotaCache(user.id);
        broadcastEntitlements(true);
        toast.success(
          isAr
            ? "🎉 مبروك! تم تفعيل تجربة Pro المجانية لمدة 3 أيام بنجاح!"
            : "🎉 Congrats! 3-day free Pro trial activated!"
        );
        markDismissed(30 * 24 * 3600 * 1000);
        triggerTrialSuccessModal({
          invite_link: data.invite_link,
          expires_at: data.expires_at,
          telegram_sent: data.telegram_sent,
        });
      } else {
        clearTrialAutostart();
        notifyTrialActivationError(data, isAr, user.id);
        if (data?.error === "TELEGRAM_LINK_REQUIRED") {
          setTelegramLinked(false);
        }
      }
    } catch {
      clearTrialAutostart();
      toast.error(isAr ? "حدث خطأ في الاتصال" : "Network error");
    } finally {
      setActivatingTrial(false);
    }
  }, [user?.id, isAr, markDismissed, trialEligible, quotaChecked, activatingTrial]);

  const handleTryFreeChat = useCallback(() => {
    markDismissed();
    router.push("/chat");
  }, [markDismissed, router]);

  if (!mounted || !open || !user?.id) return null;

  const botLink = `https://t.me/egxbots_bot?start=${effectiveUserId}`;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="tg-onboard-title"
      dir={isAr ? "rtl" : "ltr"}
      className="neobrutal-layout fixed inset-0 z-[10020] flex items-center justify-center p-3 bg-black/65 backdrop-blur-sm animate-in fade-in duration-200 overflow-y-auto"
      onClick={() => markDismissed()}
    >
      <div
        ref={dialogRef}
        tabIndex={-1}
        onClick={(e) => e.stopPropagation()}
        className="onboarding-surface relative w-full max-w-md overflow-y-auto overscroll-contain max-h-[calc(100dvh-2rem)] my-auto"
      >
        {/* Top accent strip */}
        <div className="h-1.5 w-full bg-[#fde047]" />

        {/* Close button */}
        <button
          type="button"
          onClick={() => markDismissed()}
          className="absolute top-3.5 ltr:right-3.5 rtl:left-3.5 min-h-11 min-w-11 grid place-items-center text-zinc-500 hover:text-zinc-950 dark:text-zinc-400 dark:hover:text-white hover:bg-zinc-100 dark:hover:bg-zinc-800 transition-colors cursor-pointer"
          aria-label={isAr ? "إغلاق" : "Close"}
        >
          <X className="w-4 h-4" />
        </button>

        <div className="p-5 sm:p-6 space-y-4">
          {/* Badge + Heading */}
          <div className="flex flex-col items-center text-center gap-2 pt-1">
            <span className="inline-flex items-center gap-1.5 px-3 py-1 bg-[#FFE600] text-black text-xs font-black tracking-wide border border-black">
              <Sparkles className="w-3.5 h-3.5" />
              {isAr ? "إعداد اختياري" : "Optional setup"}
            </span>

            <h2
              id="tg-onboard-title"
              className="text-xl font-black tracking-tight leading-snug mt-1"
            >
              {isAr
                ? "خطوتك التالية على راحتك"
                : "Your next step, at your pace"}
            </h2>

            <p className="text-xs sm:text-sm text-zinc-600 dark:text-zinc-400 leading-relaxed">
              {!quotaChecked
                ? isAr ? "بنتحقق من إتاحة التجربة لحسابك…" : "Checking trial availability for your account…"
                : !trialEligible
                  ? isAr ? "التجربة المجانية غير متاحة حالياً لهذا الحساب. تقدر تستخدم الشات أو تربط تليجرام بشكل منفصل." : "A free trial is not currently available for this account. You can use chat or link Telegram separately."
                  : trialEntry
                ? isAr
                  ? "تجربة Pro اختيارية لمدة 3 أيام، بدون بطاقة أو خصم تلقائي. تقدر تكمّل مجاناً من غير تفعيلها."
                  : "Optional 3-day Pro trial, with no card or automatic charge. You can continue for free without activating it."
                : telegramLinked
                ? isAr
                  ? "حسابك مربوط بتليجرام وجاهز — وتقدر تفعّل تجربة Pro الاختيارية إذا رغبت."
                  : "Your Telegram is linked and ready — you can activate the optional Pro trial if you want."
                : isAr
                  ? "فترتك التجريبية جاهزة للتفعيل بضغطة زر بدون بطاقة بنكية — ويمكنك ربط تليجرام اختيارياً لاستقبال تنبيهات VIP والتقارير اليومية."
                  : "Your free trial is ready with 1 click and zero card — you can also link Telegram optionally for VIP alerts & daily reports."}
            </p>
          </div>

          {/* Feature highlights */}
          <div className="grid grid-cols-3 gap-2 text-center">
            <div className="bg-zinc-100 dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-800 p-2.5">
              <div className="text-base">🤖</div>
              <div className="text-[11px] font-bold mt-0.5">
                {isAr ? "شات ARTORO" : "ARTORO AI"}
              </div>
            </div>
            <div className="bg-zinc-100 dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-800 p-2.5">
              <div className="text-base">📡</div>
              <div className="text-[11px] font-bold mt-0.5">
                {isAr ? "رادار السيولة" : "Live Radar"}
              </div>
            </div>
            <div className="bg-zinc-100 dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-800 p-2.5">
              <div className="text-base">📲</div>
              <div className="text-[11px] font-bold mt-0.5">
                {isAr ? "تنبيهات VIP" : "VIP Alerts"}
              </div>
            </div>
          </div>

          {/* Trial activation is only entered by an explicit eligible-user action. */}
          <div className="space-y-2.5 pt-1">
            {quotaChecked && trialEligible && <button
              type="button"
              onClick={handleActivateTrial}
              disabled={activatingTrial}
              className="auth-primary gap-2"
            >
              {activatingTrial ? (
                <Loader2 className="w-4 h-4 animate-spin" />
              ) : (
                <Sparkles className="w-4 h-4" />
              )}
              <span>
                {isAr ? "تفعيل 3 أيام Pro مجاناً الآن ⚡" : "Activate 3-Day Pro Trial Now ⚡"}
              </span>
            </button>}
            {quotaChecked && !trialEligible && trialEntry && (
              <p role="status" className="text-center text-xs text-zinc-600 dark:text-zinc-400">
                {isAr ? "التجربة غير متاحة حالياً لهذا الحساب. تقدر تستخدم الشات المجاني أو تربط تليجرام بشكل منفصل." : "A trial is not currently available for this account. You can use free chat or link Telegram separately."}
              </p>
            )}

            {!telegramLinked && (
              <>
                <a
                  href={botLink}
                  target="_blank"
                  rel="noopener noreferrer"
                  onClick={handleOpenTelegram}
                  className="flex items-center justify-center gap-2 w-full onboarding-choice bg-white dark:bg-zinc-950 text-black dark:text-white font-bold text-xs py-2.5 border border-black/20 dark:border-sky-300/40 transition-all"
                >
                  <Send className="w-3.5 h-3.5" />
                  <span>
                    {isAr
                      ? "اربط تليجرام لقناة VIP والتقارير اليومية (اختياري)"
                      : "Link Telegram for VIP channel & daily alerts (optional)"}
                  </span>
                  <ExternalLink className="w-3 h-3 opacity-80" />
                </a>

                {waitingForLink && (
                  <button
                    type="button"
                    onClick={() => void recheckLinkStatus(false)}
                    disabled={checkingStatus}
                    className="flex items-center justify-center gap-2 w-full bg-yellow-100 hover:bg-yellow-200 dark:bg-yellow-950/30 border-2 border-black dark:border-white text-black dark:text-yellow-300 font-bold text-xs py-2 transition-colors cursor-pointer"
                  >
                    <RefreshCw className={`w-3.5 h-3.5 ${checkingStatus ? "animate-spin" : ""}`} />
                    <span>
                      {isAr
                        ? "ضغطت Start في تليجرام؟ اضغط للتحقق الآن"
                        : "Tapped Start on Telegram? Check status now"}
                    </span>
                  </button>
                )}

                {/* Compact copy fallback if t.me doesn't open */}
                <div className="flex items-center justify-between gap-2 bg-zinc-100 dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-800 px-3 py-2">
                  <div className="min-w-0">
                    <div className="text-[10px] font-bold text-zinc-500 dark:text-zinc-400">
                      {isAr
                        ? "الرابط لم يفتح؟ انسخ الكود وأرسله لبوت @egxbots_bot:"
                        : "Link didn't open? Copy & send to @egxbots_bot:"}
                    </div>
                    <code
                      dir="ltr"
                      className="block text-[11px] font-mono text-sky-700 dark:text-sky-300 truncate mt-0.5"
                    >
                      /start {effectiveUserId}
                    </code>
                  </div>
                  <button
                    type="button"
                    onClick={handleCopyCode}
                    className="flex-shrink-0 inline-flex items-center gap-1 px-2.5 py-1.5 bg-white dark:bg-zinc-800 border border-zinc-300 dark:border-zinc-700 text-xs font-bold hover:bg-zinc-50 dark:hover:bg-zinc-700 transition-colors cursor-pointer"
                  >
                    {copied ? (
                      <>
                        <CheckCircle2 className="w-3.5 h-3.5 text-black dark:text-yellow-300" />
                        <span>{isAr ? "تم" : "Copied"}</span>
                      </>
                    ) : (
                      <>
                        <Copy className="w-3.5 h-3.5" />
                        <span>{isAr ? "نسخ" : "Copy"}</span>
                      </>
                    )}
                  </button>
                </div>

                <button
                  type="button"
                  onClick={handleTryFreeChat}
                  className="flex items-center justify-center gap-1.5 w-full py-2 px-3 bg-zinc-100 hover:bg-zinc-200 dark:bg-zinc-900 dark:hover:bg-zinc-800 border border-zinc-300 dark:border-zinc-700 text-xs font-bold text-zinc-900 dark:text-zinc-100 transition-colors cursor-pointer"
                >
                  <MessageSquare className="w-3.5 h-3.5 text-black dark:text-yellow-300" />
                  <span>
                    {isAr
                      ? "أو ابدأ بـ 10 أسئلة مجانية في الشات الذكي أولاً"
                      : "Or start with 10 free AI Chat questions first"}
                  </span>
                </button>
              </>
            )}

            <button
              type="button"
              onClick={() => markDismissed()}
              className="w-full py-1.5 text-xs font-bold text-zinc-500 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-white transition-colors cursor-pointer"
            >
              {isAr ? "لاحقاً" : "Maybe later"}
            </button>
          </div>

          {/* FRA analytical tool disclaimer */}
          <p className="text-center text-[10px] text-zinc-500 dark:text-zinc-500 leading-relaxed">
            {isAr
              ? "EGX BOTS أداة تحليلية برمجية للأبحاث الشخصية والتعليمية فقط ولا تُعد نصيحة استثمارية."
              : "EGX BOTS is an analytical software tool for personal research & education only, not investment advice."}
          </p>
        </div>
      </div>
    </div>
  );
}
