"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import {
  ArrowLeft,
  ArrowRight,
  Bot,
  BriefcaseBusiness,
  BookOpen,
  Send,
  Sparkles,
  X,
} from "lucide-react";
import { useAuth } from "@/contexts/AuthContext";
import { useLanguage } from "@/contexts/LanguageContext";
import QuickProfitGuideModal from "@/components/QuickProfitGuideModal";
import { OPEN_TELEGRAM_SETUP_EVENT, OPEN_TRIAL_SETUP_EVENT } from "@/components/TelegramOnboardingDialog";

export default function GettingStartedCard({ trialEligible = false }: { trialEligible?: boolean }) {
  const { user } = useAuth();
  const { language } = useLanguage();
  const isAr = language === "ar";
  const [visible, setVisible] = useState(false);
  const [guideOpen, setGuideOpen] = useState(false);
  const Arrow = isAr ? ArrowLeft : ArrowRight;
  const key = user ? `egxbots_getting_started_v1:${user.id}` : null;
  useEffect(() => {
    if (!key) return;
    try {
      setVisible(localStorage.getItem(key) !== "done");
    } catch {
      setVisible(true);
    }
  }, [key]);
  const finish = () => {
    setVisible(false);
    if (key) {
      try {
        localStorage.setItem(key, "done");
      } catch {}
    }
  };
  if (!user) return null;
  if (!visible)
    return (
      <>
        <button
          type="button"
          onClick={() => setGuideOpen(true)}
          className="inline-flex min-h-11 items-center gap-2 text-sm font-bold onboarding-link"
        >
          <BookOpen className="h-4 w-4" />
          {isAr ? "دليل البداية" : "Getting started"}
        </button>
        <QuickProfitGuideModal
          isOpen={guideOpen}
          onClose={() => setGuideOpen(false)}
        />
      </>
    );
  return (
    <>
      <section
        dir={isAr ? "rtl" : "ltr"}
        aria-labelledby="getting-started-title"
        className="neobrutal-layout onboarding-surface relative p-4 sm:p-6"
      >
        <button
          type="button"
          onClick={finish}
          aria-label={isAr ? "تخطي البداية" : "Skip getting started"}
          className="absolute end-2 top-2 grid h-11 w-11 place-items-center text-zinc-500"
        >
          <X className="h-5 w-5" />
        </button>
        <p className="onboarding-badge inline-block px-2 py-1 text-xs font-black">
          {isAr ? "ابدأ من هنا · دقيقة واحدة" : "Start here · One minute"}
        </p>
        <h2
          id="getting-started-title"
          className="mt-2 pe-8 text-xl sm:text-2xl font-black"
        >
          {isAr ? "تحب تبدأ بإيه؟" : "What would you like to do first?"}
        </h2>
        <p className="mt-2 text-sm leading-6 text-zinc-600 dark:text-zinc-400">
          {isAr
            ? "اختار خطوة واحدة. تقدر ترجع للدليل في أي وقت."
            : "Choose one step. You can revisit the guide anytime."}
        </p>
        <div className="mt-4 grid gap-3 sm:grid-cols-2">
          <Link
            href="/chat"
            prefetch={false}
            onClick={finish}
            className="onboarding-choice flex min-h-24 items-center gap-3 p-4"
          >
            <Bot className="h-7 w-7 shrink-0 text-black dark:text-yellow-300" />
            <span className="flex-1">
              <strong className="block text-base">
                {isAr ? "أفهم تحليل سهم" : "Understand a stock"}
              </strong>
              <span className="mt-1 block text-xs text-zinc-500">
                {isAr
                  ? "اختار سهمك واسأل ARTORO"
                  : "Pick your stock and ask ARTORO"}
              </span>
            </span>
            <Arrow className="h-4 w-4 shrink-0" />
          </Link>
          <a
            href="#portfolio"
            onClick={finish}
            className="onboarding-choice flex min-h-24 items-center gap-3 p-4"
          >
            <BriefcaseBusiness className="h-7 w-7 shrink-0 text-black dark:text-yellow-300" />
            <span className="flex-1">
              <strong className="block text-base">
                {isAr ? "أتابع محفظتي" : "Track my portfolio"}
              </strong>
              <span className="mt-1 block text-xs text-zinc-500">
                {isAr
                  ? "ضيف مقتنياتك وتابع أداءها"
                  : "Add holdings and follow performance"}
              </span>
            </span>
            <Arrow className="h-4 w-4 shrink-0" />
          </a>
        </div>
        <div className="mt-3 flex flex-wrap gap-x-5 gap-y-1">
          {trialEligible && (
            <button
              type="button"
              onClick={() => window.dispatchEvent(new Event(OPEN_TRIAL_SETUP_EVENT))}
              className="inline-flex min-h-11 items-center gap-2 rounded-md bg-[#FFE600] px-3 text-xs font-black text-black"
            >
              <Sparkles className="h-4 w-4" />
              {isAr ? "جرّب Pro مجاناً 3 أيام (اختياري)" : "Try Pro free for 3 days (optional)"}
            </button>
          )}
          <button
            type="button"
            onClick={() => setGuideOpen(true)}
            className="inline-flex min-h-11 items-center gap-2 text-xs font-bold"
          >
            <BookOpen className="h-4 w-4" />
            {isAr ? "ورّيني مثال سريع" : "Show me a quick example"}
          </button>
          <button
            type="button"
            onClick={() =>
              window.dispatchEvent(new Event(OPEN_TELEGRAM_SETUP_EVENT))
            }
            className="inline-flex min-h-11 items-center gap-2 text-xs font-bold text-zinc-600 dark:text-zinc-400"
          >
            <Send className="h-4 w-4" />
            {isAr ? "ربط تليجرام للتنبيهات (اختياري)" : "Link Telegram for alerts (optional)"}
          </button>
        </div>
      </section>
      <QuickProfitGuideModal
        isOpen={guideOpen}
        onClose={() => setGuideOpen(false)}
      />
    </>
  );
}
