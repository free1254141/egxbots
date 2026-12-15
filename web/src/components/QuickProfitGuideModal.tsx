"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { ArrowLeft, ArrowRight, BookOpen, X } from "lucide-react";
import { useLanguage } from "@/contexts/LanguageContext";
import { useMarket } from "@/contexts/MarketContext";
import { useDialogFocus } from "@/lib/use-dialog-focus";

interface Props {
  isOpen: boolean;
  onClose: () => void;
  onStartTrial?: () => void;
  trialEligible?: boolean;
}

export default function QuickProfitGuideModal({ isOpen, onClose }: Props) {
  const { language } = useLanguage();
  const { market } = useMarket();
  const isAr = language === "ar";
  const [step, setStep] = useState(0);
  const dialogRef = useRef<HTMLDivElement>(null);
  useDialogFocus(dialogRef, isOpen, onClose);
  useEffect(() => {
    if (isOpen) setStep(0);
  }, [isOpen]);
  if (!isOpen) return null;
  const symbol =
    market === "tasi"
      ? "2222"
      : market === "uae"
        ? "إعمار"
        : market === "qatar"
          ? "QNBK"
          : "COMI";
  const prompt = isAr
    ? `اشرح لي تحليل سهم ${symbol} بلغة بسيطة، ووضّح تاريخ البيانات ومعنى الدعم والمقاومة والمخاطر`
    : `Explain ${symbol} in simple terms, including the data date, support, resistance and risks`;
  const steps = [
    {
      label: isAr ? "اختار سهم" : "Pick a stock",
      title: isAr ? "ابدأ بسهم تعرفه" : "Start with a stock you know",
      body: isAr
        ? "اكتب اسم الشركة أو رمز السهم في البحث. افتح صفحة السهم وشوف السعر وتاريخ آخر تحديث قبل قراءة التحليل."
        : "Search by company name or ticker. Open the stock page and check the price and last update before reading the analysis.",
      example: isAr
        ? `مثال: ابحث عن ${symbol}`
        : `Example: search for ${symbol}`,
    },
    {
      label: isAr ? "افهم التحليل" : "Understand",
      title: isAr ? "اسأل ARTORO بطريقتك" : "Ask ARTORO in your own words",
      body: isAr
        ? "الدعم منطقة قد يظهر عندها طلب، والمقاومة منطقة قد يظهر عندها بيع. دي تقديرات تحليلية وليست ضماناً لاتجاه السعر."
        : "Support is an area where demand may appear; resistance is an area where selling may appear. These are analytical estimates, not price guarantees.",
      example: prompt,
    },
    {
      label: isAr ? "تابع براحتك" : "Follow up",
      title: isAr
        ? "احفظ السهم، والتنبيهات اختيارية"
        : "Save your stock. Alerts are optional",
      body: isAr
        ? "أضف السهم لقائمة المراقبة، أو سجل مقتنياتك في المحفظة. تقدر تربط تليجرام لاحقاً للتنبيهات. المنصة لا تنفذ شراء أو بيع ولا أوامر وقف خسارة في حساب الوساطة."
        : "Add the stock to your watchlist or record your holdings. You can link Telegram later for alerts. The platform does not execute trades or stop orders in your brokerage account.",
      example: isAr
        ? "ابدأ بأداة واحدة، وكمل الباقي وقت ما تحتاجه."
        : "Start with one tool and explore the rest when you need it.",
    },
  ];
  const current = steps[step];
  const Arrow = isAr ? ArrowLeft : ArrowRight;
  return (
    <div
      className="onboarding-overlay"
      dir={isAr ? "rtl" : "ltr"}
      onClick={onClose}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="start-guide-title"
        tabIndex={-1}
        onClick={(e) => e.stopPropagation()}
        className="onboarding-dialog"
      >
        <header className="flex items-start justify-between gap-3 border-b border-zinc-200 dark:border-zinc-800 p-5">
          <div>
            <p className="mb-2 flex items-center gap-2 text-xs font-bold text-emerald-700 dark:text-emerald-400">
              <BookOpen className="h-4 w-4" />
              {isAr
                ? "دليل البداية · 60 ثانية"
                : "Getting started · 60 seconds"}
            </p>
            <h2
              id="start-guide-title"
              className="text-xl sm:text-2xl font-black"
            >
              {isAr
                ? "أول تحليل، خطوة بخطوة"
                : "Your first analysis, step by step"}
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label={isAr ? "إغلاق الدليل" : "Close guide"}
            className="grid h-11 w-11 shrink-0 place-items-center rounded-full bg-zinc-100 dark:bg-zinc-900"
          >
            <X className="h-5 w-5" />
          </button>
        </header>
        <div className="p-5 sm:p-6">
          <nav
            aria-label={isAr ? "خطوات الدليل" : "Guide steps"}
            className="mb-6 grid grid-cols-3 gap-2"
          >
            {steps.map((item, index) => (
              <button
                key={index}
                type="button"
                aria-current={step === index ? "step" : undefined}
                onClick={() => setStep(index)}
                className={`min-h-14 rounded-xl border px-1 py-2 text-xs font-bold leading-5 ${step === index ? "border-emerald-500 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300" : "border-zinc-200 dark:border-zinc-800 text-zinc-500"}`}
              >
                <span className="block text-xs">{index + 1} / 3</span>
                {item.label}
              </button>
            ))}
          </nav>
          <div aria-live="polite">
            <h3 className="text-xl font-black">{current.title}</h3>
            <p className="mt-3 text-sm leading-7 text-zinc-600 dark:text-zinc-300">
              {current.body}
            </p>
            <div className="mt-4 rounded-2xl border border-emerald-500/20 bg-emerald-50 dark:bg-emerald-950/25 p-4 text-sm font-bold leading-7">
              {current.example}
            </div>
          </div>
          <details className="mt-4 text-xs text-zinc-500">
            <summary className="min-h-11 cursor-pointer py-3">
              {isAr ? "مصطلحات إضافية (اختياري)" : "More terms (optional)"}
            </summary>
            <p className="leading-6">
              {isAr
                ? "وقف الخسارة: مستوى تحدده لإدارة المخاطر، والتنبيه ليس أمر بيع. متوسط السعر المرجح بحجم التداول (VWAP): متوسط سعر التداول مع مراعاة الأحجام، ولا يمثل تكلفة كل المستثمرين."
                : "Stop-loss: a risk-management level; an alert is not a sell order. VWAP: a volume-weighted average trading price, not every investor's cost."}
            </p>
          </details>
        </div>
        <footer className="space-y-3 border-t border-zinc-200 dark:border-zinc-800 p-5">
          {step < 2 ? (
            <button
              type="button"
              onClick={() => setStep((s) => s + 1)}
              className="auth-primary gap-2"
            >
              {isAr ? "التالي" : "Next"}
              <Arrow className="h-4 w-4" />
            </button>
          ) : (
            <Link
              href={`/chat?prompt=${encodeURIComponent(prompt)}`}
              prefetch={false}
              onClick={onClose}
              className="auth-primary"
            >
              {isAr ? "جرّب المثال في الشات" : "Try the example in chat"}
            </Link>
          )}
          <div className="flex items-center justify-between gap-3">
            <button
              type="button"
              disabled={step === 0}
              onClick={() => setStep((s) => s - 1)}
              className="min-h-11 px-2 text-sm font-bold disabled:opacity-30"
            >
              {isAr ? "السابق" : "Back"}
            </button>
            <button
              type="button"
              onClick={onClose}
              className="min-h-11 px-2 text-sm text-zinc-500"
            >
              {isAr ? "تخطي، واستكشف بنفسي" : "Skip and explore"}
            </button>
          </div>
          <p className="text-center text-[11px] leading-5 text-zinc-500">
            {isAr
              ? "السؤال هيفتح كمسودة؛ راجعه واضغط إرسال بنفسك."
              : "The question opens as a draft. Review it and send it yourself."}
          </p>
        </footer>
      </div>
    </div>
  );
}
