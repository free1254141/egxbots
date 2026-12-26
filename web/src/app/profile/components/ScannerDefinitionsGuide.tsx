"use client";

import React, { useState } from "react";
import { useMarket } from "@/contexts/MarketContext";
import {
  Zap,
  ArrowUpRight,
  Target,
  Newspaper,
  BookOpen,
  ChevronDown,
  ChevronUp,
  ShieldAlert,
  Clock,
  Sparkles,
  HelpCircle,
  ExternalLink,
  Sliders,
  CheckCircle2,
  ShieldCheck,
  Lock,
  Layers,
} from "lucide-react";

interface ScannerDefinitionsGuideProps {
  isAr?: boolean;
}

export default function ScannerDefinitionsGuide({ isAr = true }: ScannerDefinitionsGuideProps) {
  const { isSaudi, market } = useMarket();
  const [isOpen, setIsOpen] = useState(false);
  const [activeTab, setActiveTab] = useState<string>("volume_surge");

  const definitions = [
    {
      id: "volume_surge",
      titleAr: "رادار نشاط السيولة والتداول",
      titleEn: "Volume Activity & Surge",
      subtitleAr: "رصد ارتفاع نشاط التداول وفق شروط تتبدل حسب السوق واتساعه",
      subtitleEn: "Detects elevated trading activity using market- and breadth-dependent filters",
      icon: Zap,
      colorBg: "bg-amber-400 text-black",
      badgeClass: "bg-amber-100 text-amber-900 border-amber-500 dark:bg-amber-950 dark:text-amber-200",
      borderAccent: "border-amber-400",
      formula: "Market-specific volume profile; filters vary with breadth and eligible universe",
      formulaAr: "ملف سيولة خاص بالسوق؛ الحدود تتغير مع اتساع السوق والكون المؤهل.",
      explanationAr:
        "هذا ماسح فني وليس إثباتًا لتدفق مؤسسي أو ضمانًا لصعود السعر. شروطه الفعلية تتأثر بالسوق واتساعه، والأسعار المعروضة ليست إثبات تنفيذ.",
      explanationEn:
        "This is a technical scanner, not proof of institutional flows or a guarantee of price appreciation. Actual filters depend on market and breadth; displayed prices do not prove execution.",
      tradingTipsAr: [
        "مستويات T1 والوقف تختلف حسب السوق والماسح؛ لا تضمن سعر خروج أو ربحًا.",
        "تعديل الوقف لا يضمن التنفيذ عند ذلك السعر؛ قد تحدث فجوات أو انزلاق سعري.",
        "تحقق من حد الدخول والبيانات قبل أي قرار."
      ],
      tradingTipsEn: [
        "T1 and stop levels vary by market and scanner; neither guarantees an exit price or profit.",
        "A stop adjustment does not guarantee a fill at that level; gaps or slippage may occur.",
        "Check the entry limit and data before making a decision."
      ],
      scanIntervalAr: "فحص لحظي كل 5 دقائق طوال ساعات جلسة البورصة المصرية.",
    },
    {
      id: "breakout",
      titleAr: "ماسح الاختراقات الفنية وكسر القمم",
      titleEn: "Technical Breakouts & Highs",
      subtitleAr: "رصد إعدادات الاختراق وفق شروط السوق والبيانات المتاحة",
      subtitleEn: "Breakout setups are evaluated using current market-specific filters",
      icon: ArrowUpRight,
      colorBg: "bg-emerald-400 text-black",
      badgeClass: "bg-emerald-100 text-emerald-900 border-emerald-500 dark:bg-emerald-950 dark:text-emerald-200",
      borderAccent: "border-emerald-500",
      formula: "Market-specific breakout profile; thresholds can vary with market state",
      formulaAr: "ملف اختراق خاص بالسوق؛ الحدود قد تتغير حسب حالة السوق.",
      explanationAr:
        "يرصد إعدادات اختراق فنية، لكنها لا تثبت استمرار الاتجاه ولا تستبعد كل الاختراقات الفاشلة. تحقق من حد الدخول والوقف والبيانات قبل أي قرار.",
      explanationEn:
        "Detects technical breakout setups, but cannot prove continuation or eliminate failed breakouts. Check entry limits, stops and data before making a decision.",
      tradingTipsAr: [
        "مستويات T1 والوقف تختلف حسب السوق والماسح؛ لا تضمن سعر خروج أو ربحًا.",
        "تعديل الوقف لا يضمن التنفيذ عند ذلك السعر؛ قد تحدث فجوات أو انزلاق سعري.",
        "تحقق من حد الدخول والبيانات قبل أي قرار."
      ],
      tradingTipsEn: [
        "T1 and stop levels vary by market and scanner; neither guarantees an exit price or profit.",
        "A stop adjustment does not guarantee a fill at that level; gaps or slippage may occur.",
        "Check the entry limit and data before making a decision."
      ],
      scanIntervalAr: "فحص لحظي كل 5 دقائق طوال ساعات الجلسة.",
    },
    {
      id: "rsi_oversold",
      titleAr: "ماسح التشبع البيعي وصيد القيعان",
      titleEn: "RSI Oversold & Bottom Fishing",
      subtitleAr: "ماسح RSI منفصل؛ لا يفتح إشارات جديدة على TASI حاليًا",
      subtitleEn: "Separate RSI scanner; new TASI RSI entries are currently disabled",
      icon: Target,
      colorBg: "bg-sky-400 text-black",
      badgeClass: "bg-sky-100 text-sky-900 border-sky-500 dark:bg-sky-950 dark:text-sky-200",
      borderAccent: "border-sky-500",
      formula: "RSI scanner; fresh TASI entries are disabled",
      formulaAr: "ماسح RSI منفصل؛ إشارات RSI الجديدة معطلة على TASI، وقد تظهر سجلات متابعة قديمة.",
      explanationAr:
        "لا يعني التشبع البيعي وحده أن السهم ارتد أو أن الدخول مناسب. على TASI لا تُفتح إشارات RSI جديدة؛ قد تبقى سجلات سابقة للمتابعة فقط.",
      explanationEn:
        "Oversold readings alone do not prove a bounce or suitable entry. New TASI RSI entries are disabled; older records may remain for follow-up only.",
      tradingTipsAr: [
        "قراءة RSI وحدها لا تثبت ارتدادًا أو ملاءمة الدخول.",
        "مستويات T1 والوقف مرجعية وليست تنفيذًا مضمونًا.",
        "على TASI لا تُفتح إشارات RSI جديدة؛ قد تبقى سجلات قديمة للمتابعة."
      ],
      tradingTipsEn: [
        "An RSI reading alone does not confirm a bounce or suitable entry.",
        "T1 and stop levels are references, not guaranteed fills.",
        "New TASI RSI entries are disabled; older records may remain for follow-up."
      ],
      scanIntervalAr: "فحص دوري كل 5 دقائق لحساب مستويات RSI بدقة.",
    },
    {
      id: "risk_rules",
      titleAr: "منظومة حماية رأس المال والتعادل الذكي",
      titleEn: "Capital Protection & Breakeven Guard",
      subtitleAr: "تأمين الأرباح التلقائي، سقف الصفقات المفتوحة، وفلاتر حماية المحفظة",
      subtitleEn: "Automated breakeven trails, portfolio exposure capping, and low-float traps exclusion",
      icon: ShieldCheck,
      colorBg: "bg-rose-500 text-white",
      badgeClass: "bg-rose-100 text-rose-900 border-rose-500 dark:bg-rose-950 dark:text-rose-200",
      borderAccent: "border-rose-500",
      formula: "Market and position guards are scanner- and account-specific; no guaranteed fill or loss prevention",
      formulaAr: "فلاتر السوق وإدارة المراكز خاصة بالماسح والحساب؛ لا تضمن التنفيذ أو منع الخسارة.",
      explanationAr:
        "توجد فلاتر سوق وإدارة مراكز خاصة بكل ماسح، لكنها لا تمنع الخسائر ولا تضمن سعر تنفيذ. حدود المحفظة قد تختلف حسب الحساب والإعدادات.",
      explanationEn:
        "Market and position-management filters differ by scanner and account. They cannot prevent losses or guarantee execution at a displayed price.",
      tradingTipsAr: [
        "شروط الدخول تختلف حسب السوق وحالة الاتساع؛ راجع تفاصيل الإشارة الحالية.",
        "أوامر الوقف قد تتأثر بالفجوات والانزلاق ولا تضمن سعر الخروج.",
        "الحدود المعروضة ليست دليلًا على تنفيذ العميل أو نتيجة مستقبلية."
      ],
      tradingTipsEn: [
        "Entry filters vary by market and breadth; check the current signal details.",
        "Stops can be affected by gaps and slippage and do not guarantee an exit price.",
        "Displayed limits do not prove a customer fill or future result."
      ],
      scanIntervalAr: "فحص المرشحين دوري؛ بيانات المزود متأخرة عن السوق.",
    },
    {
      id: "disclosures",
      titleAr: "رادار الإفصاحات الرسمية وأخبار الشركات",
      titleEn: "Corporate & Official Disclosures",
      subtitleAr: "المراقبة اللحظية لبيانات البورصة، قرارات مجالس الإدارة، والأرباح",
      subtitleEn: "Real-time feed of official EGX corporate disclosures, dividends, and earnings",
      icon: Newspaper,
      colorBg: "bg-purple-400 text-black",
      badgeClass: "bg-purple-100 text-purple-900 border-purple-500 dark:bg-purple-950 dark:text-purple-200",
      borderAccent: "border-purple-500",
      formula: "Direct Live Sync with EGX Disclosure Engine",
      formulaAr: "ربط آلي مباشر مع محرك إفصاحات البورصة المصرية وتصفية البيانات الجوهرية.",
      explanationAr:
        "الأخبار الجوهرية هي المحرك الأساسي للقفزات السعرية في البورصة. يرصد هذا الرادار تلقائياً كافة إعلانات الشركات: توزيع الكوبونات النقدية، أسهم مجانية، عروض الشراء والاستحواذ، القوائم المالية، وقرارات الجمعيات العمومية لحظة نشرها رسمياً.",
      explanationEn:
        "Direct algorithmic tracking of all market-moving disclosures: dividends, M&A, earnings reports, and board decisions.",
      tradingTipsAr: [
        "اربط الإفصاح دائماً بالرسم البياني؛ إذا كان السهم متجمعاً مسبقاً فالخبر سيعطي انطلاقة قوية.",
        "احذر من 'البيع على الخبر' (Buy the rumor, sell the news) إذا كان السهم قد صعد صعوداً صاروخياً قبل صدور الإفصاح.",
        "إفصاحات شراء أسهم الخزينة أو دخول مستثمر استراتيجي غالباً ما تشكل قيعان دعم قوية للسهم."
      ],
      tradingTipsEn: [
        "Cross-reference the disclosure with chart patterns to spot pre-accumulated movers.",
        "Beware of 'sell the news' reactions if the stock already rallied heavily into the release.",
        "Treasury share buybacks and strategic acquisitions typically form firm support floors."
      ],
      scanIntervalAr: "مزامنة لحظية مباشرة مع منصة إفصاحات البورصة.",
    },
  ];

  const currentDef = definitions.find((d) => d.id === activeTab) || definitions[0];
  const Icon = currentDef.icon;
  const displayedFormulaAr = currentDef.id === "disclosures"
    ? currentDef.formulaAr
    : currentDef.id === "volume_surge"
    ? (market === "tasi" ? "TASI سيولة: T1 +3.8%، وقف −3.5%، حد 6 جلسات؛ الفلاتر متغيرة." : market === "egx" ? "EGX سيولة: T1 +4.5%، وقف −3%، حد 4 جلسات؛ الفلاتر متغيرة." : "ملف السوق يحدد T1 والوقف والمدة؛ راجع تفاصيل الإشارة.")
    : currentDef.id === "breakout"
      ? (market === "tasi" ? "TASI اختراق: T1 +4.5%، وقف −3.5%، حد 6 جلسات؛ الفلاتر متغيرة." : market === "egx" ? "EGX اختراق: T1 +6%، وقف −3.5%، حد 5 جلسات؛ الفلاتر متغيرة." : "ملف السوق يحدد T1 والوقف والمدة؛ راجع تفاصيل الإشارة.")
      : currentDef.id === "rsi_oversold"
        ? (market === "tasi" ? "TASI: لا إشارات RSI جديدة؛ ملف المتابعة القديم T1 +3.5%، وقف −3%، حد أساسي 5 جلسات." : market === "egx" ? "EGX RSI: T1 +4%، وقف −2.8%، حد أساسي 3 جلسات؛ قد يمتد Runner حتى 15." : "ملف RSI حسب السوق؛ تحقق من أهلية الدخول وتفاصيل الإشارة.")
        : "فلاتر السوق وإدارة المراكز خاصة بالماسح والحساب؛ لا ضمان للتنفيذ أو منع الخسارة.";
  const displayedFormulaEn = currentDef.id === "disclosures"
    ? currentDef.formula
    : currentDef.id === "volume_surge"
    ? (market === "tasi" ? "TASI volume: T1 +3.8%, stop −3.5%, max 6 sessions; filters vary." : market === "egx" ? "EGX volume: T1 +4.5%, stop −3%, max 4 sessions; filters vary." : "See the selected market's signal profile for T1, stop, and duration.")
    : currentDef.id === "breakout"
      ? (market === "tasi" ? "TASI breakout: T1 +4.5%, stop −3.5%, max 6 sessions; filters vary." : market === "egx" ? "EGX breakout: T1 +6%, stop −3.5%, max 5 sessions; filters vary." : "See the selected market's signal profile for T1, stop, and duration.")
      : currentDef.id === "rsi_oversold"
        ? (market === "tasi" ? "TASI: no new RSI entries; legacy follow-up profile T1 +3.5%, stop −3%, base max 5 sessions." : market === "egx" ? "EGX RSI: T1 +4%, stop −2.8%, base max 3 sessions; a runner may extend to 15." : "Check the selected market's RSI eligibility and signal profile.")
        : "Market and position guards vary by scanner and account; no guaranteed fill or loss prevention.";
  const displayedExplanation = currentDef.id === "risk_rules"
    ? (isAr ? "فلاتر السوق وإدارة المراكز تختلف حسب الماسح والسوق والحساب. لا تمنع الخسارة ولا تضمن التنفيذ عند سعر الوقف." : "Market and position filters vary by scanner, market, and account. They cannot prevent losses or guarantee a fill at the stop.")
    : (isAr ? currentDef.explanationAr : currentDef.explanationEn);
  const displayedTips = currentDef.id === "disclosures"
    ? (isAr ? currentDef.tradingTipsAr : currentDef.tradingTipsEn)
    : currentDef.id === "risk_rules"
      ? (isAr
      ? ["شروط الدخول تختلف حسب السوق وحالة الاتساع؛ راجع تفاصيل الإشارة الحالية.", "أوامر الوقف قد تتأثر بالفجوات والانزلاق ولا تضمن سعر الخروج.", "الحدود المعروضة ليست دليلًا على تنفيذ العميل أو نتيجة مستقبلية."]
      : ["Entry filters vary by market and breadth; check the current signal details.", "Stops can be affected by gaps and slippage and do not guarantee an exit price.", "Displayed limits do not prove a customer fill or future result."])
    : (isSaudi && currentDef.id === "rsi_oversold"
      ? (isAr ? ["إشارات RSI الجديدة معطلة على TASI؛ قد تبقى سجلات سابقة للمتابعة.", "لا تعتبر قراءة RSI وحدها إشارة دخول أو ارتداد.", "مستويات T1 والوقف مرجعية ولا تضمن التنفيذ."] : ["New TASI RSI entries are disabled; older records may remain for follow-up.", "An RSI reading alone is not an entry or confirmed bounce.", "T1 and stop levels are references, not guaranteed fills."])
      : (isAr
        ? ["ملف الماسح وحدوده يختلفان حسب السوق وحالة الاتساع؛ راجع تفاصيل الإشارة.", "مستويات T1 والوقف لا تضمن ربحًا أو تنفيذًا عند السعر المحدد.", "الأسعار المعروضة مرجعية وليست إثباتًا لتنفيذ العميل."]
        : ["Scanner thresholds vary by market and breadth; check the signal details.", "T1 and stop levels do not guarantee profit or a fill at the displayed price.", "Displayed prices are references, not proof of a customer fill."]));

  return (
    <div className="border-4 border-black dark:border-white bg-white dark:bg-zinc-900 shadow-[6px_6px_0px_rgba(0,0,0,1)] dark:shadow-[6px_6px_0px_rgba(255,255,255,1)]" dir={isAr ? "rtl" : "ltr"}>
      {/* ── Toggle Header ── */}
      <button
        type="button"
        onClick={() => setIsOpen(!isOpen)}
        className="w-full p-5 sm:p-6 bg-zinc-50 dark:bg-zinc-800/80 hover:bg-zinc-100 dark:hover:bg-zinc-800 flex items-center justify-between text-right transition-all group"
      >
        <div className="flex items-center gap-3">
          <div className="h-10 w-10 border-2 border-black dark:border-white bg-[#FFE600] text-black flex items-center justify-center shadow-[2px_2px_0px_rgba(0,0,0,1)] shrink-0">
            <BookOpen className="w-5 h-5" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <h4 className="text-lg sm:text-xl font-black text-black dark:text-white uppercase tracking-tight">
                {isAr ? "دليل ومعايير عمل رادار الإسكانرات" : "Scanner Technical Guide & Formulas"}
              </h4>
              <span className="border border-black dark:border-white bg-black dark:bg-white text-white dark:text-black text-[10px] font-mono font-black px-2 py-0.5 uppercase tracking-widest hidden sm:inline-block">
                DOCS
              </span>
            </div>
            <p className="text-xs font-bold text-zinc-600 dark:text-zinc-400 mt-1">
              {isAr
                ? "تعرف على شروط الاقتناص الفني، المعادلات الرياضية، وكيفية الاستفادة من إشارات كل نوع إسكانر."
                : "Learn trigger parameters, mathematical formulas, and optimal execution strategies for every scanner."}
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          <span className="text-xs font-mono font-black text-black dark:text-white hidden sm:inline">
            {isOpen ? (isAr ? "إخفاء الدليل" : "Hide Guide") : (isAr ? "فتح الدليل والتفاصيل" : "View Formulas")}
          </span>
          <div className="h-8 w-8 border-2 border-black dark:border-white bg-white dark:bg-zinc-900 flex items-center justify-center shadow-[2px_2px_0px_rgba(0,0,0,1)]">
            {isOpen ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
          </div>
        </div>
      </button>

      {/* ── Expandable Body ── */}
      {isOpen && (
        <div className="border-t-4 border-black dark:border-white p-5 sm:p-7 space-y-6 bg-zinc-50 dark:bg-zinc-950 animate-in fade-in slide-in-from-top-2 duration-200">
          {/* Scanner Tabs */}
          <div className="flex flex-wrap gap-2.5 border-b-2 border-black dark:border-white pb-4">
            {definitions.map((def) => {
              const isActive = activeTab === def.id;
              const DefIcon = def.icon;
              return (
                <button
                  key={def.id}
                  type="button"
                  onClick={() => setActiveTab(def.id)}
                  className={`h-10 px-4 border-2 sm:border-4 border-black dark:border-white font-black text-xs uppercase tracking-wide flex items-center gap-2 shadow-[2px_2px_0px_rgba(0,0,0,1)] transition-all ${
                    isActive
                      ? def.colorBg
                      : "bg-white dark:bg-zinc-900 text-zinc-700 dark:text-zinc-300 hover:bg-zinc-100 dark:hover:bg-zinc-800"
                  }`}
                >
                  <DefIcon className="w-4 h-4" />
                  <span>{isAr ? def.titleAr : def.titleEn}</span>
                </button>
              );
            })}
          </div>

          {/* Institutional Guard Pillars Banner */}
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <div className="border-2 border-black dark:border-white bg-emerald-500/10 dark:bg-emerald-950/40 p-3 flex items-center gap-3">
              <div className="h-8 w-8 bg-emerald-500 text-white font-black flex items-center justify-center shrink-0 border border-black shadow-[2px_2px_0px_rgba(0,0,0,1)]">
                <ShieldCheck className="w-5 h-5" />
              </div>
              <div>
                <div className="text-[11px] font-black uppercase text-emerald-800 dark:text-emerald-300">
                  {isAr ? "تأمين التعادل الذكي" : "Breakeven Stop Trail"}
                </div>
                <div className="text-[10px] font-bold text-zinc-600 dark:text-zinc-400">
                  {isAr ? "مستوى الحماية يختلف حسب الماسح؛ التنفيذ غير مضمون" : "Protection varies by scanner; fills are not guaranteed"}
                </div>
              </div>
            </div>

            <div className="border-2 border-black dark:border-white bg-amber-500/10 dark:bg-amber-950/40 p-3 flex items-center gap-3">
              <div className="h-8 w-8 bg-amber-500 text-black font-black flex items-center justify-center shrink-0 border border-black shadow-[2px_2px_0px_rgba(0,0,0,1)]">
                <Layers className="w-5 h-5" />
              </div>
              <div>
                <div className="text-[11px] font-black uppercase text-amber-800 dark:text-amber-300">
                  {isAr ? "سقف صفقات المحفظة" : "Portfolio Exposure Cap"}
                </div>
                <div className="text-[10px] font-bold text-zinc-600 dark:text-zinc-400">
                  {isAr ? "السقف يتغير حسب السوق والحساب" : "Exposure cap depends on market and account"}
                </div>
              </div>
            </div>

            <div className="border-2 border-black dark:border-white bg-blue-500/10 dark:bg-blue-950/40 p-3 flex items-center gap-3">
              <div className="h-8 w-8 bg-blue-500 text-white font-black flex items-center justify-center shrink-0 border border-black shadow-[2px_2px_0px_rgba(0,0,0,1)]">
                <Lock className="w-5 h-5" />
              </div>
              <div>
                <div className="text-[11px] font-black uppercase text-blue-800 dark:text-blue-300">
                  {isAr ? "حماية الاتجاه والسيولة" : "Trend & Liquidity Gate"}
                </div>
                <div className="text-[10px] font-bold text-zinc-600 dark:text-zinc-400">
                  {isAr ? "فلاتر السعر والسيولة تختلف حسب السوق" : "Price and liquidity filters vary by market"}
                </div>
              </div>
            </div>
          </div>

          {/* Active Scanner Detailed Card */}
          <div className={`border-4 border-black dark:border-white bg-white dark:bg-zinc-900 p-5 sm:p-7 shadow-[5px_5px_0px_rgba(0,0,0,1)] space-y-6`}>
            {/* Top Info Banner */}
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 border-b-2 border-black dark:border-white pb-5">
              <div className="flex items-center gap-3">
                <div className={`h-12 w-12 border-2 border-black ${currentDef.colorBg} flex items-center justify-center shadow-[2px_2px_0px_rgba(0,0,0,1)] shrink-0`}>
                  <Icon className="w-6 h-6" />
                </div>
                <div>
                  <h3 className="text-xl font-black text-black dark:text-white uppercase tracking-tight">
                    {isAr ? currentDef.titleAr : currentDef.titleEn}
                  </h3>
                  <p className="text-xs font-bold text-zinc-500 mt-0.5">
                    {isAr ? currentDef.subtitleAr : currentDef.subtitleEn}
                  </p>
                </div>
              </div>

              <div className="flex items-center gap-2 text-xs font-mono font-black">
                <span className="flex items-center gap-1.5 bg-zinc-100 dark:bg-zinc-800 border-2 border-black dark:border-white px-3 py-1 text-zinc-800 dark:text-zinc-200">
                  <Clock className="w-3.5 h-3.5 text-amber-500" />
                  {isAr ? "فحص دوري كل 5 دقائق" : "Scans every 5 mins"}
                </span>
              </div>
            </div>

            {/* Grid Breakdown: Formula & Explanation */}
            <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
              {/* Formula & Criteria Card */}
              <div className="border-2 border-black dark:border-white bg-zinc-50 dark:bg-zinc-800/60 p-4 space-y-3">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-black uppercase text-zinc-500 flex items-center gap-1.5">
                    <Sliders className="w-3.5 h-3.5 text-indigo-500" />
                    {isAr ? "معادلة وشروط الرصد الفني" : "Trigger Criteria & Formula"}
                  </span>
                  <span className="text-[10px] font-mono font-black bg-black text-[#FFE600] px-2 py-0.5">
                    ALGO CRITERIA
                  </span>
                </div>
                <div className="font-mono font-black text-xs sm:text-sm bg-black text-emerald-400 p-3 border-2 border-black tracking-wide leading-relaxed">
                  {isAr ? displayedFormulaAr : displayedFormulaEn}
                </div>
                <p className="text-xs font-bold text-zinc-700 dark:text-zinc-300 leading-relaxed">
                  {displayedExplanation}
                </p>
              </div>

              {/* Technical Overview & Rationale */}
              <div className="border-2 border-black dark:border-white bg-zinc-50 dark:bg-zinc-800/60 p-4 space-y-3">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-black uppercase text-zinc-500 flex items-center gap-1.5">
                    <Sparkles className="w-3.5 h-3.5 text-amber-500" />
                    {isAr ? "الهدف والدلالة السوقية" : "Market Mechanics & Rationale"}
                  </span>
                  <span className="text-[10px] font-mono font-black bg-indigo-100 text-indigo-900 border border-indigo-500 px-2 py-0.5">
                    ANALYSIS
                  </span>
                </div>
                <p className="text-xs sm:text-sm font-bold text-zinc-800 dark:text-zinc-200 leading-relaxed">
                  {displayedExplanation}
                </p>
              </div>
            </div>

            {/* Actionable Strategy & Trading Tips */}
            <div className="border-2 border-black dark:border-white bg-[#FFE600]/10 dark:bg-zinc-800 p-5 space-y-3">
              <span className="text-xs font-black uppercase text-black dark:text-white flex items-center gap-2">
                <CheckCircle2 className="w-4 h-4 text-emerald-600" />
                {isAr ? "إرشادات واستراتيجية التداول على هذه الإشارة:" : "Actionable Trading Playbook:"}
              </span>
              <ul className="space-y-2 text-xs font-bold text-zinc-800 dark:text-zinc-200">
                {displayedTips.map((tip, idx) => (
                  <li key={idx} className="flex items-start gap-2">
                    <span className="h-5 w-5 bg-black text-white dark:bg-white dark:text-black font-mono font-black text-[10px] flex items-center justify-center shrink-0 border border-black mt-0.5">
                      {idx + 1}
                    </span>
                    <span className="leading-relaxed">{tip}</span>
                  </li>
                ))}
              </ul>
            </div>

            {/* Risk Disclaimer */}
            <div className="border-2 border-black bg-rose-50 dark:bg-rose-950/40 p-3 flex items-center gap-2 text-xs font-bold text-rose-800 dark:text-rose-300">
              <ShieldAlert className="w-4 h-4 shrink-0 text-rose-600" />
              <span>
                {isAr
                  ? "تنبيه المخاطر: إشارات الإسكانر تمثل أدوات كشف وتنبيه آلي لمساعدتك في اتخاذ القرار، وليست توصيات شراء أو بيع مباشرة. التزم دائماً بإدارة رأس المال وتحديد أمر وقف الخسارة قبل الدخول."
                  : "Risk Disclaimer: Scanner signals are automated intelligence tools designed to assist decision-making, not financial advice. Always adhere to strict risk management."}
              </span>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
