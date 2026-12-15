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
  X,
} from "lucide-react";
import { useAuth } from "@/contexts/AuthContext";
import { useLanguage } from "@/contexts/LanguageContext";
import QuickProfitGuideModal from "@/components/QuickProfitGuideModal";
import { OPEN_TELEGRAM_SETUP_EVENT } from "@/components/TelegramOnboardingDialog";

export default function GettingStartedCard() {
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
          className="inline-flex min-h-11 items-center gap-2 text-sm font-bold text-emerald-700 dark:text-emerald-400"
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
        className="relative rounded-2xl border-2 border-emerald-500/40 bg-emerald-50 dark:bg-emerald-950/20 p-4 sm:p-6"
      >
        <button
          type="button"
          onClick={finish}
          aria-label={isAr ? "تخطي البداية" : "Skip getting started"}
          className="absolute end-2 top-2 grid h-11 w-11 place-items-center text-zinc-500"
        >
          <X className="h-5 w-5" />
        </button>
        <p className="text-xs font-black text-emerald-700 dark:text-emerald-400">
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
            className="flex min-h-24 items-center gap-3 rounded-xl border border-emerald-500/30 bg-white dark:bg-zinc-950 p-4 hover:border-emerald-500"
          >
            <Bot className="h-7 w-7 shrink-0 text-emerald-600" />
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
            className="flex min-h-24 items-center gap-3 rounded-xl border border-zinc-200 dark:border-zinc-700 bg-white dark:bg-zinc-950 p-4 hover:border-emerald-500"
          >
            <BriefcaseBusiness className="h-7 w-7 shrink-0 text-sky-600" />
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
            {isAr
              ? "تليجرام وتجربة Pro (اختياري)"
              : "Telegram & Pro trial (optional)"}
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
