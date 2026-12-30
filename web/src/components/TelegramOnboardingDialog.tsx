"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Copy, ExternalLink, X } from "lucide-react";
import { toast } from "sonner";
import { useAuth } from "@/contexts/AuthContext";
import { useChat } from "@/contexts/ChatContext";
import { useLanguage } from "@/contexts/LanguageContext";
import TrialWelcomePrompt from "@/components/TrialWelcomePrompt";
import { broadcastEntitlements } from "@/lib/entitlements";
import { getTrialDeviceFingerprint } from "@/lib/device-fingerprint";
import { useDialogFocus } from "@/lib/use-dialog-focus";
import { fetchUserQuotaCached, invalidateUserQuotaCache, replacementUserQuota } from "@/lib/user-quota-client";
import { activeTrialExpiry } from "@/lib/trial-visible-reply";
import { trackTrialOffer } from "@/lib/trial-journey";
import {
  OPEN_TRIAL_SETUP_EVENT,
  TRIAL_CHAT_OFFER_SLOT,
  TRIAL_CHAT_SLOT_CHANGED,
  TRIAL_SUCCESS_EVENT,
  pickTrialVariant,
  triggerTrialSuccessModal,
  type TrialSuccessEventDetail,
} from "@/lib/trial-onboarding";

export { OPEN_TRIAL_SETUP_EVENT } from "@/lib/trial-onboarding";
export const OPEN_TELEGRAM_SETUP_EVENT = "egxbots:open-telegram-setup";

const DISMISS_PREFIX = "egxbots_trial_offer_dismissed_v1:";
const SKIP_OFFER_ROUTE = /^\/(login|signup|forgot-password|update-password|auth|admin|pricing|chat\/automation)(\/|$)/;

type Availability = "checking" | "eligible" | "unavailable" | "error";
type Setup = "trial" | "telegram";

export default function TelegramOnboardingDialog() {
  const { user, loading } = useAuth();
  return user?.id && !loading ? <AccountOnboarding key={user.id} userId={user.id} /> : null;
}

function AccountOnboarding({ userId }: { userId: string }) {
  const pathname = usePathname();
  const { isOpen: chatOpen, showUpgradeModal } = useChat();
  const { language } = useLanguage();
  const isAr = language === "ar";
  const key = DISMISS_PREFIX + userId;
  const [dismissed, setDismissed] = useState(() => {
    try { return localStorage.getItem(key) === "1"; } catch { return false; }
  });
  const [availability, setAvailability] = useState<Availability>("checking");
  const [mode, setMode] = useState<Setup | null>(null);
  const [retry, setRetry] = useState(0);
  const [activating, setActivating] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [chatSlot, setChatSlot] = useState<HTMLElement | null>(null);
  const [telegramLinked, setTelegramLinked] = useState(false);
  const [telegramMessage, setTelegramMessage] = useState<string | null>(null);
  const [showTelegramCode, setShowTelegramCode] = useState(false);
  const [telegramWaiting, setTelegramWaiting] = useState(false);
  const [telegramChecking, setTelegramChecking] = useState(false);
  const dialog = useRef<HTMLDivElement>(null);
  const activation = useRef<AbortController | null>(null);
  const dismissedWhileActivating = useRef(false);
  const telegramReturnPending = useRef(false);
  const telegramCheckPending = useRef(false);
  const currentAccount = useRef(false);
  const lastCheckedRetry = useRef(0);
  const showOnRoute = Boolean(pathname && !SKIP_OFFER_ROUTE.test(pathname));
  const inChat = Boolean(pathname && (pathname === "/chat" || pathname.startsWith("/chat/"))) || chatOpen;
  const shouldCheck = (showOnRoute && (!dismissed || inChat)) || mode !== null;
  const placement = mode === "trial" ? "dialog" : inChat && chatSlot ? "chat" : "page";

  const dismissOffer = () => {
    setDismissed(true);
    try { localStorage.setItem(key, "1"); } catch {}
  };
  const dismiss = () => {
    if (activation.current && mode !== "telegram") dismissedWhileActivating.current = true;
    if (mode) setMode(null);
    if (mode === "telegram") telegramReturnPending.current = false;
    if (mode !== "telegram") {
      trackTrialOffer(userId, "offer_dismiss", placement);
      dismissOffer();
    }
  };
  useDialogFocus(dialog, mode !== null, dismiss);

  useEffect(() => {
    currentAccount.current = true;
    const showTrial = () => { setMessage(null); setMode("trial"); setRetry((count) => count + 1); };
    const showTelegram = () => setMode("telegram");
    const onEntitlements = () => {
      setMessage(null);
      setAvailability("checking");
      setRetry((count) => count + 1);
    };
    const onTrialSuccess = () => { setAvailability("unavailable"); setMode(null); };
    window.addEventListener(OPEN_TRIAL_SETUP_EVENT, showTrial);
    window.addEventListener(OPEN_TELEGRAM_SETUP_EVENT, showTelegram);
    window.addEventListener("egx:entitlements-updated", onEntitlements);
    window.addEventListener(TRIAL_SUCCESS_EVENT, onTrialSuccess);
    return () => {
      currentAccount.current = false;
      window.removeEventListener(OPEN_TRIAL_SETUP_EVENT, showTrial);
      window.removeEventListener(OPEN_TELEGRAM_SETUP_EVENT, showTelegram);
      window.removeEventListener("egx:entitlements-updated", onEntitlements);
      window.removeEventListener(TRIAL_SUCCESS_EVENT, onTrialSuccess);
      activation.current?.abort();
    };
  }, []);

  useEffect(() => {
    setChatSlot(inChat ? document.getElementById(TRIAL_CHAT_OFFER_SLOT) : null);
    if (!inChat) return;
    const onSlot = (event: Event) => setChatSlot((event as CustomEvent<HTMLElement | null>).detail);
    window.addEventListener(TRIAL_CHAT_SLOT_CHANGED, onSlot);
    return () => window.removeEventListener(TRIAL_CHAT_SLOT_CHANGED, onSlot);
  }, [inChat, pathname]);

  useEffect(() => {
    if (!shouldCheck) return;
    let current = true;
    setAvailability("checking");
    const force = retry !== lastCheckedRetry.current;
    lastCheckedRetry.current = retry;
    const quotaRequest = force ? fetchUserQuotaCached(userId, { force: true }) : fetchUserQuotaCached(userId);
    void quotaRequest.then(async (initial) => {
      if (!current) return;
      const quota = initial ?? await replacementUserQuota(userId);
      if (!current) return;
      if (quota?.ok === false || !quota?.plan) {
        setAvailability("error");
        return;
      }
      const plan = quota.plan;
      setTelegramLinked(plan.telegram_linked === true);
      setAvailability(
        plan.trial_eligible === true && !plan.is_pro && !plan.is_trial ? "eligible" : "unavailable",
      );
    }).catch(() => { if (current) setAvailability("error"); });
    return () => { current = false; };
  }, [userId, shouldCheck, retry]);

  const waitForTelegram = () => {
    telegramReturnPending.current = true;
    setShowTelegramCode(false);
    setTelegramWaiting(true);
    setTelegramMessage(null);
  };
  const recheckTelegram = useCallback(async (silent: boolean) => {
    if (telegramCheckPending.current) return;
    telegramCheckPending.current = true;
    telegramReturnPending.current = false;
    setTelegramChecking(true);
    try {
      const quota = await fetchUserQuotaCached(userId, { force: true });
      if (!currentAccount.current) return;
      if (quota?.ok && quota.plan?.telegram_linked === true) {
        setTelegramLinked(true);
        setTelegramWaiting(false);
        const active = activeTrialExpiry(quota.plan, Date.now()) !== null;
        if (active || quota.plan.is_pro === true || quota.plan.trial_eligible === false) {
          setAvailability("unavailable");
          setMessage(null);
        }
        if (active && availability === "eligible") {
          broadcastEntitlements(true, quota.plan.has_chat_pro ?? true);
        }
        setTelegramMessage(active
          ? isAr ? "تم ربط تليجرام وتجربة Pro نشطة." : "Telegram is linked and your Pro trial is active."
          : isAr ? "تم ربط تليجرام." : "Telegram is linked.");
      } else if (!silent) {
        setTelegramMessage(quota?.ok
          ? isAr ? "اضغط Start في البوت ثم تحقق مرة أخرى." : "Tap Start in the bot, then check again."
          : isAr ? "تعذر التحقق من الربط. حاول مرة أخرى." : "Couldn't check the link. Try again.");
      }
    } catch {
      if (!silent && currentAccount.current) setTelegramMessage(isAr
        ? "تعذر التحقق من الربط. حاول مرة أخرى."
        : "Couldn't check the link. Try again.");
    } finally {
      telegramCheckPending.current = false;
      if (currentAccount.current) setTelegramChecking(false);
    }
  }, [availability, isAr, userId]);

  useEffect(() => {
    if (mode !== "telegram") return;
    const onReturn = () => {
      if (document.visibilityState === "visible" && telegramReturnPending.current) void recheckTelegram(true);
    };
    document.addEventListener("visibilitychange", onReturn);
    return () => document.removeEventListener("visibilitychange", onReturn);
  }, [mode, recheckTelegram]);

  const openSuccess = (detail: TrialSuccessEventDetail) => {
    dismissOffer();
    setAvailability("unavailable");
    setMode(null);
    if (dismissedWhileActivating.current) toast.success(isAr ? "تجربة Pro نشطة." : "Your Pro trial is active.");
    else triggerTrialSuccessModal(detail);
    invalidateUserQuotaCache(userId);
    broadcastEntitlements(true);
  };

  const activate = async () => {
    if (availability !== "eligible" || activation.current) return;
    trackTrialOffer(userId, "offer_activate", placement);
    const controller = new AbortController();
    activation.current = controller;
    dismissedWhileActivating.current = false;
    setActivating(true);
    setMessage(null);
    try {
      const device_fp = await getTrialDeviceFingerprint();
      if (controller.signal.aborted) return;
      const response = await fetch("/api/subscription/trial", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ variant: pickTrialVariant(), device_fp }),
        signal: controller.signal,
      });
      const data = await response.json();
      if (controller.signal.aborted) return;
      if (response.ok && data?.success === true) {
        openSuccess({
          invite_link: data.invite_link,
          expires_at: data.expires_at,
          telegram_sent: data.telegram_sent,
        });
        return;
      }
      if (response.status === 503 || data?.error === "ALREADY_PRO" || data?.error === "TRIAL_ALREADY_USED" || data?.error === "RPC_UNAVAILABLE") {
        const quota = await fetchUserQuotaCached(userId, { force: true });
        if (controller.signal.aborted) return;
        const expiry = quota?.ok ? activeTrialExpiry(quota.plan, Date.now()) : null;
        if (expiry !== null) {
          openSuccess({ expires_at: new Date(expiry).toISOString() });
          return;
        }
        if (quota?.ok && quota.plan?.is_pro === true) {
          broadcastEntitlements(true, quota.plan.has_chat_pro === true);
          dismissOffer();
          setMode(null);
          toast.info(isAr ? "لديك اشتراك نشط بالفعل." : "Your subscription is already active.");
          return;
        }
      }
      if (["ALREADY_PRO", "TRIAL_ALREADY_USED", "PREVIOUS_SUBSCRIBER", "TRIAL_ABUSE_IP"].includes(data?.error)) {
        trackTrialOffer(userId, "offer_error", placement, "activation_rejected");
        setMessage(isAr
          ? "التجربة غير متاحة لهذا الحساب. تقدر تكمّل مجانًا."
          : "The trial is unavailable for this account. You can continue for free.");
        setAvailability("unavailable");
      } else {
        trackTrialOffer(userId, "offer_error", placement, "activation_unavailable");
        setMessage(isAr
          ? "تعذر تفعيل التجربة. حاول مرة أخرى أو كمّل مجانًا."
          : "We couldn't activate the trial. Try again or continue for free.");
      }
    } catch {
      if (!controller.signal.aborted) {
        // Recover a committed activation when the response was lost.
        const quota = await fetchUserQuotaCached(userId, { force: true }).catch(() => null);
        if (controller.signal.aborted) return;
        const expiry = quota?.ok ? activeTrialExpiry(quota.plan, Date.now()) : null;
        if (expiry !== null) { openSuccess({ expires_at: new Date(expiry).toISOString() }); return; }
        trackTrialOffer(userId, "offer_error", placement, "network");
        setMessage(isAr
        ? "تعذر الاتصال. حاول مرة أخرى أو كمّل مجانًا."
        : "We couldn't connect. Try again or continue for free.");
      }
    } finally {
      if (!controller.signal.aborted) {
        activation.current = null;
        setActivating(false);
      }
    }
  };

  const prompt = (placement: "page" | "chat" | "dialog") => (
    <TrialWelcomePrompt
      isAr={isAr} activating={activating} eligible={availability === "eligible"} message={message}
      onActivate={() => void activate()} onDismiss={dismiss} placement={placement}
      onPricing={() => trackTrialOffer(userId, "offer_pricing", placement)}
    />
  );
  const showOffer = showOnRoute && !dismissed && !mode && !showUpgradeModal &&
    (availability === "eligible" || availability === "error" || (availability === "unavailable" && Boolean(message)));
  const showReentry = showOnRoute && dismissed && inChat && !mode && !showUpgradeModal && availability === "eligible";
  const renderPlacement = inChat && chatSlot ? "chat" : "page";
  useEffect(() => {
    if ((showOffer || mode === "trial") && availability === "eligible") {
      trackTrialOffer(userId, "offer_rendered", mode === "trial" ? "dialog" : renderPlacement);
    }
    if ((showOffer || mode === "trial") && availability === "error") {
      trackTrialOffer(userId, "offer_error", mode === "trial" ? "dialog" : renderPlacement, "quota_unavailable");
    }
  }, [userId, showOffer, mode, availability, renderPlacement]);
  const inlineOffer = showOffer && (availability === "error" ? (
    <div className="neobrutal-layout onboarding-choice flex flex-wrap items-center gap-2 p-3 text-xs">
      <span role="status">{isAr ? "تعذر التحقق من التجربة المجانية." : "Couldn't check free trial availability."}</span>
      <button type="button" className="min-h-11 font-bold underline" onClick={() => setRetry(count => count + 1)}>{isAr ? "حاول مرة أخرى" : "Retry trial check"}</button>
      <button type="button" className="min-h-11 underline" onClick={dismiss}>{isAr ? "تابع مجانًا" : "Continue for free"}</button>
    </div>
  ) : prompt(renderPlacement));
  const reentry = showReentry && <div className="flex items-center gap-3 px-3 py-1 text-xs">
    <button type="button" className="min-h-11 font-bold underline" onClick={() => { trackTrialOffer(userId, "offer_reopen", "chat"); setMode("trial"); }}>{isAr ? "جرب مزايا Pro مجانًا" : "Explore the free Pro trial"}</button>
    <Link href="/pricing?from=chat_free_offer" prefetch={false} onClick={() => trackTrialOffer(userId, "offer_pricing", "chat")} className="inline-flex min-h-11 items-center underline">{isAr ? "قارن الباقات" : "Compare plans"}</Link>
  </div>;
  const content = inlineOffer || reentry;
  const offer = content && (inChat && chatSlot ? createPortal(content, chatSlot) : content);
  const availabilityMessage = {
    checking: isAr ? "جاري التحقق من إتاحة التجربة…" : "Checking trial availability…",
    error: isAr ? "تعذر التحقق من إتاحة التجربة. حاول مرة أخرى." : "We couldn't check trial availability. Try again.",
    unavailable: isAr ? "التجربة غير متاحة لهذا الحساب." : "The trial is unavailable for this account.",
  };

  if (!mode) return offer;
  return createPortal(
    <div role="dialog" aria-modal="true" aria-labelledby="account-setup-title"
      className="onboarding-overlay neobrutal-layout" dir={isAr ? "rtl" : "ltr"} onClick={dismiss}>
      <div ref={dialog} tabIndex={-1} onClick={(event) => event.stopPropagation()} className="onboarding-dialog space-y-4 p-5 sm:p-6">
        <div className="flex items-center justify-between gap-3">
          <h2 id="account-setup-title" className="text-xl font-black">
            {mode === "trial"
              ? isAr ? "جرّب Pro مجانًا لمدة 3 أيام" : "Try Pro free for 3 days"
              : isAr ? "ربط تليجرام اختياري" : "Telegram setup is optional"}
          </h2>
          <button type="button" onClick={dismiss} aria-label={isAr ? "إغلاق" : "Close"}
            className="onboarding-icon-button grid h-11 w-11 shrink-0 place-items-center">
            <X className="h-5 w-5" />
          </button>
        </div>
        {mode === "telegram" ? (
          <div className="space-y-3 text-sm">
            {telegramLinked ? (
              <Link prefetch={false} href="/profile#telegram" onClick={dismiss} className="auth-primary">
                {isAr ? "افتح إعدادات تليجرام" : "Open Telegram settings"}
              </Link>
            ) : (
              <>
                <a href={`https://t.me/egxbots_bot?start=${encodeURIComponent(userId)}`} target="_blank" rel="noopener noreferrer"
                  onClick={waitForTelegram} className="auth-primary gap-2">
                  {isAr ? "اربط حسابك في تليجرام" : "Link your Telegram account"}
                  <ExternalLink className="h-4 w-4" aria-hidden="true" />
                </a>
                <button type="button" className="auth-secondary gap-2" onClick={async () => {
                  try {
                    await navigator.clipboard.writeText(`/start ${userId}`);
                    if (!currentAccount.current) return;
                    waitForTelegram();
                    setTelegramMessage(isAr ? "تم النسخ. ابعت الكود لبوت @egxbots_bot." : "Copied. Send the code to @egxbots_bot.");
                  } catch {
                    if (!currentAccount.current) return;
                    waitForTelegram();
                    setShowTelegramCode(true);
                    setTelegramMessage(isAr ? "انسخ الكود يدويًا وابعته لبوت @egxbots_bot." : "Copy the code manually and send it to @egxbots_bot.");
                  }
                }}>
                  <Copy className="h-4 w-4" aria-hidden="true" />
                  {isAr ? "انسخ كود الربط" : "Copy the Telegram setup code"}
                </button>
                {showTelegramCode && <code dir="ltr" className="block break-all">/start {userId}</code>}
                {telegramWaiting && (
                  <button type="button" disabled={telegramChecking} onClick={() => void recheckTelegram(false)} className="min-h-11 font-bold underline">
                    {isAr ? "تحقق من الربط" : "Check link status"}
                  </button>
                )}
              </>
            )}
            {telegramMessage && <p role="status">{telegramMessage}</p>}
          </div>
        ) : availability === "eligible" ? prompt("dialog") : (
          <div className="space-y-3">
            <p role="status" className="text-sm leading-6">
              {message || availabilityMessage[availability]}
            </p>
            {availability === "error" && (
              <button type="button" className="auth-primary" onClick={() => setRetry((count) => count + 1)}>
                {isAr ? "حاول مرة أخرى" : "Try again"}
              </button>
            )}
            <button type="button" className="auth-secondary" onClick={dismiss}>
              {isAr ? "كمّل مجانًا" : "Continue for free"}
            </button>
          </div>
        )}
      </div>
    </div>,
    document.body,
  );
}
