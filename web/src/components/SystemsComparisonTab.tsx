import React, { useState, useEffect, useMemo } from "react";
import Link from "next/link";
import {
  Layers,
  Zap,
  Target,
  Scale,
  ShieldCheck,
  BarChart3,
  RefreshCw,
} from "lucide-react";
import { useMarket } from "@/contexts/MarketContext";
import { isSaudiSymbol } from "@/lib/saudi-stocks";
import { hfAuthFetch } from "@/lib/hf-browser-client";
import { calculateComparisonMetric, formatComparisonPercent, formatComparisonProfitFactor, type ComparisonPeriod, type SourceStatus, readComparisonResponse, comparisonPeriodOptions } from "@/lib/systems-comparison";

interface SystemsComparisonTabProps {
  isAr?: boolean;
  isPro?: boolean;
  recommendations?: any[];
}

const EMPTY_RECOMMENDATIONS: any[] = [];

export default function SystemsComparisonTab({
  isAr = true,
  isPro = false,
  recommendations: initialRecs = EMPTY_RECOMMENDATIONS,
}: SystemsComparisonTabProps) {
  const { market, isSaudi, currencyLabel } = useMarket();

  const matchingInitialRecs = useMemo(
    () =>
      (initialRecs || []).filter((r) => {
        const symSaudi = r?.exchange === "TADAWUL" || isSaudiSymbol(String(r?.symbol || ""));
        return isSaudi ? symSaudi : !symSaudi;
      }),
    [initialRecs, isSaudi]
  );

  const [mediumRows, setMediumRows] = useState<any[]>(matchingInitialRecs);
  const [shortTrades, setShortTrades] = useState<any[]>([]);
  const [fastSignals, setFastSignals] = useState<any[]>([]);
  const [sourceStatus, setSourceStatus] = useState<Record<"medium" | "short" | "fast", SourceStatus>>({
    medium: "loading", short: "loading", fast: "loading",
  });
  const loading = Object.values(sourceStatus).some((status) => status === "loading");

  useEffect(() => {
    let cancelled = false;
    setMediumRows(matchingInitialRecs);
    setShortTrades([]);
    setFastSignals([]);
    setSourceStatus({ medium: matchingInitialRecs.length ? "ready" : "loading", short: "loading", fast: "loading" });

    async function loadSource(
      source: "medium" | "short" | "fast",
      request: Promise<Response>,
      field: "closed_trades" | "closed_signals" | null,
      setter: (rows: any[]) => void,
    ) {
      try {
        const response = await request;
        const rows = await readComparisonResponse(response, field, isSaudi ? "tasi" : undefined);
        if (cancelled) return;
        setter(rows);
        setSourceStatus((previous) => ({ ...previous, [source]: "ready" }));
      } catch {
        if (!cancelled) setSourceStatus((previous) => ({ ...previous, [source]: "error" }));
      }
    }

    void loadSource("short", fetch(`/api/short-swings?market=${market}`, { cache: "no-store" }), "closed_trades", setShortTrades);
    void loadSource("fast", fetch(`/api/user/scanner-alerts?market=${market}`, { cache: "no-store" }), "closed_signals", setFastSignals);
    if (!matchingInitialRecs.length) {
      void loadSource("medium", hfAuthFetch(`/api/ai_bot/recommendations?status=all&limit=200&market=${market}`,
        { cache: "no-store" }, { requireToken: false }), null, setMediumRows);
    }
    return () => { cancelled = true; };
  }, [matchingInitialRecs, market]);

  const currentYear = Number(new Intl.DateTimeFormat("en", { year: "numeric", timeZone: isSaudi ? "Asia/Riyadh" : "Africa/Cairo" }).format(new Date()));
  const periods = useMemo(() => comparisonPeriodOptions({ medium: mediumRows, short: shortTrades, fast: fastSignals }, currentYear), [mediumRows, shortTrades, fastSignals, currentYear]);
  const [selectedPeriod, setSelectedPeriod] = useState<ComparisonPeriod>(`year:${currentYear}`);
  const selectionYear = Number(selectedPeriod.split(":")[1]?.slice(0, 4));
  const selectedYear = periods.years.includes(selectionYear) ? selectionYear : currentYear;
  const months = periods.monthsByYear[selectedYear] || [];
  const activePeriod: ComparisonPeriod = selectedPeriod.startsWith(`month:${selectedYear}-`) && months.includes(selectedPeriod.slice(6)) ? selectedPeriod : `year:${selectedYear}`;
  const current = useMemo(() => ({
    medium: calculateComparisonMetric(mediumRows, "medium", activePeriod, sourceStatus.medium, isAr),
    short: calculateComparisonMetric(shortTrades, "short", activePeriod, sourceStatus.short, isAr),
    fast: calculateComparisonMetric(fastSignals, "fast", activePeriod, sourceStatus.fast, isAr),
  }), [mediumRows, shortTrades, fastSignals, activePeriod, sourceStatus, isAr]);

  return (
    <div className="space-y-6" dir={isAr ? "rtl" : "ltr"}>
      {/* ── 1. Header Banner (Neo-Brutalist) ── */}
      <div className="border-4 border-black dark:border-white bg-[#FFE600] text-black p-5 sm:p-6 shadow-[5px_5px_0px_#000] dark:shadow-[5px_5px_0px_#fff]">
        <div className="flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="w-12 h-12 border-3 border-black bg-white flex items-center justify-center font-black text-black shadow-[2px_2px_0px_#000]">
              <Scale className="w-6 h-6" />
            </div>
            <div>
              <div className="flex items-center gap-2 mb-1">
                <span className="text-[10px] font-black uppercase tracking-wider bg-black text-[#FFE600] px-2 py-0.5 border border-black inline-block">
                  {isAr ? "دليل المقارنة الفنية والكمية للأنظمة الثلاثة" : "3-Systems Quantitative & Technical Comparison"}
                </span>
                {loading && (
                  <span className="inline-flex items-center gap-1 text-[10px] font-black bg-white px-2 py-0.5 border border-black animate-pulse">
                    <RefreshCw className="w-3 h-3 animate-spin text-black" />
                    <span>{isAr ? "تحديث حي للأرقام..." : "Live Sync..."}</span>
                  </span>
                )}
              </div>
              <h2 className="text-xl sm:text-2xl font-black">
                {isAr
                  ? "مقارنة الأنظمة الثلاثة: المدى المتوسط 📈 vs المدى القصير ⚡ vs الرصد اللحظي 🎯"
                  : "3-Systems Comparison: Medium-Term 📈 vs Short-Term ⚡ vs Intraday Fast 🎯"}
              </h2>
            </div>
          </div>

          <div className="flex items-center gap-2">
            {!isPro && (
              <Link
                href="/pricing"
                className="inline-flex items-center gap-1.5 px-4 py-2 border-2 border-black bg-black text-[#FFE600] text-xs font-black shadow-[2px_2px_0px_#000] hover:bg-zinc-800 transition-all"
                prefetch={false}
              >
                <Zap className="w-3.5 h-3.5 text-amber-400" />
                <span>{isAr ? "فتح كافة الأنظمة فوراً (PRO)" : "Unlock All Systems (PRO)"}</span>
              </Link>
            )}
          </div>
        </div>

        <p className="mt-3 text-xs sm:text-sm font-bold text-zinc-900 leading-relaxed border-t-2 border-black/20 pt-3">
          {isAr
          ? `يعرض EGX BOTS ثلاثة أنظمة بفترات متابعة مختلفة (${market === "tasi" ? `تاسي · ${currencyLabel}` : market === "egx" ? `البورصة المصرية · ${currencyLabel}` : `${market.toUpperCase()} · ${currencyLabel}`}): متوسط (2–6 أسابيع)، قصير (3–10 جلسات)، ورصد سريع. لا تُعرض مقارنة الأداء إلا من نتائج مغلقة موثقة وبأساس عائد معلن؛ الأرشيف المحاكى منفصل عن الإشارات المنشورة.`
            : `EGX BOTS shows three systems with different horizons (${market === "tasi" ? `TASI · ${currencyLabel}` : market === "egx" ? `EGX · ${currencyLabel}` : `${market.toUpperCase()} · ${currencyLabel}`}): medium (2–6 weeks), short (3–10 sessions), and fast radar. Performance is shown only for verified closed outcomes with a declared return basis; historical simulation is kept separate from published signals.`}
        </p>
      </div>

      {isSaudi && (
        <div className="border-3 border-emerald-600 bg-emerald-50 dark:bg-emerald-950/30 p-3 sm:p-4 text-xs font-bold text-emerald-950 dark:text-emerald-200 flex items-center gap-2 flex-wrap">
          <span className="px-1.5 py-0.5 rounded bg-black text-[#FFE600] text-[10px] font-black uppercase tracking-wider">
            BETA
          </span>
          <span>
            {isAr
              ? `🇸🇦 وضع السوق السعودي (تاسي · ${currencyLabel}): تُفصل بيانات تاسي عن EGX، وتظهر النتائج فقط عند توافر سجلات مغلقة موثقة.`
              : `🇸🇦 Saudi Market Mode (TASI · ${currencyLabel}): TASI data is isolated from EGX; performance appears only when verified closed records are available.`}
          </span>
        </div>
      )}

      {/* Compare the actual available closed-session periods, not fixed months. */}
      <div className="flex flex-wrap items-center gap-2 border-4 border-black dark:border-white bg-zinc-100 dark:bg-zinc-900 p-1.5 shadow-[4px_4px_0px_#000] dark:shadow-[4px_4px_0px_#fff]">
        <label className="flex flex-1 sm:flex-none items-center gap-2 font-black text-xs sm:text-sm">
          {isAr ? "السنة" : "Year"}
          <select aria-label={isAr ? "سنة المقارنة" : "Comparison year"} className="min-w-0 flex-1 border-2 border-black dark:border-white bg-white dark:bg-zinc-950 text-black dark:text-white px-3 py-2 font-black" value={selectedYear} onChange={(event) => setSelectedPeriod(`year:${Number(event.target.value)}`)}>
            {periods.years.map(year => <option key={year} value={year}>{year}</option>)}
          </select>
        </label>
        <label className="flex flex-1 sm:flex-none items-center gap-2 font-black text-xs sm:text-sm">
          {isAr ? "الفترة" : "Period"}
          <select aria-label={isAr ? "شهر أو عام المقارنة" : "Comparison month or year"} className="min-w-0 flex-1 border-2 border-black dark:border-white bg-white dark:bg-zinc-950 text-black dark:text-white px-3 py-2 font-black" value={activePeriod} onChange={(event) => setSelectedPeriod(event.target.value as ComparisonPeriod)}>
            <option value={`year:${selectedYear}`}>{isAr ? "العام (العينة المتاحة)" : "Year (available sample)"}</option>
            {months.map(month => <option key={month} value={`month:${month}`}>{new Intl.DateTimeFormat(isAr ? "ar-EG" : "en", { month: "long", year: "numeric", timeZone: "UTC" }).format(new Date(`${month}-01T00:00:00Z`))}</option>)}
          </select>
        </label>
      </div>

      {/* ── 3. Head-to-Head 3-Systems Period Scorecard ── */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        {/* Card 1: إشارات المدى المتوسط */}
        <div className="border-4 border-black dark:border-white bg-white dark:bg-zinc-950 p-5 shadow-[4px_4px_0px_#000] dark:shadow-[4px_4px_0px_#fff] flex flex-col justify-between space-y-4">
          <div>
            <div className="flex items-center justify-between border-b-2 border-black pb-3">
              <div className="flex items-center gap-2">
                <span className="w-8 h-8 border-2 border-black bg-blue-400 text-black flex items-center justify-center font-black">
                  <Layers className="w-4 h-4" />
                </span>
                <div>
                  <h3 className="font-black text-base text-black dark:text-white">إشارات المدى المتوسط 📈</h3>
                  <span className="text-[11px] font-bold text-zinc-500">تحليل الاتجاه الفني (2 - 6 أسابيع)</span>
                </div>
              </div>
              <span className="text-xs font-black px-2 py-0.5 border border-black bg-zinc-100 dark:bg-zinc-800 text-black dark:text-white">
                {current.medium.tradeCount ?? "—"} {isAr ? "صفقة مغلقة" : "closed trades"}
              </span>
            </div>

            <div className="grid grid-cols-2 gap-2.5 my-4">
              <div className="p-3 border-2 border-black bg-zinc-50 dark:bg-zinc-900">
                <span className="text-[10px] font-bold text-zinc-500 block">{isAr ? "نسبة الصفقات الرابحة" : "Profitable trades"}</span>
                <span className="text-lg font-black font-mono text-black dark:text-white" dir="ltr">
                  {formatComparisonPercent(current.medium.winRate)}
                </span>
              </div>

              <div className="p-3 border-2 border-black bg-zinc-50 dark:bg-zinc-900">
                <span className="text-[10px] font-bold text-zinc-500 block">مجموع عوائد الإشارات</span>
                <span
                  className={`text-lg font-black font-mono ${
                    current.medium.totalReturn == null ? "text-zinc-500" : current.medium.totalReturn >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400"
                  }`}
                  dir="ltr"
                >
                  {formatComparisonPercent(current.medium.totalReturn, true)}
                </span>
              </div>

              <div className="p-3 border-2 border-black bg-zinc-50 dark:bg-zinc-900">
                <span className="text-[10px] font-bold text-zinc-500 block">عامل الربح (PF)</span>
                <span className="text-lg font-black font-mono text-black dark:text-white">
                  {formatComparisonProfitFactor(current.medium, isAr)}
                </span>
              </div>

              <div className="p-3 border-2 border-black bg-zinc-50 dark:bg-zinc-900">
                <span className="text-[10px] font-bold text-zinc-500 block">متوسط مدة المتابعة</span>
                <span className="text-sm font-black text-black dark:text-white">
                  {current.medium.avgHolding}
                </span>
              </div>

              <div className="p-3 border-2 border-black bg-zinc-50 dark:bg-zinc-900 col-span-2">
                <span className="text-[10px] font-bold text-zinc-500 block">أبرز إشارة رابحة</span>
                <span className="text-sm font-black text-emerald-600 dark:text-emerald-400 truncate block" dir="ltr">
                  {current.medium.bestTrade}
                </span>
              </div>
            </div>
          </div>

          <p className="text-xs font-bold text-zinc-700 dark:text-zinc-300 bg-blue-50 dark:bg-blue-950/30 p-3 border-2 border-blue-400">
            📈 <strong>تحليل الفترة:</strong> {current.medium.summary}
          </p>
        </div>

        {/* Card 2: إشارات المدى القصير */}
        <div className="border-4 border-black dark:border-white bg-white dark:bg-zinc-950 p-5 shadow-[4px_4px_0px_#000] dark:shadow-[4px_4px_0px_#fff] flex flex-col justify-between space-y-4">
          <div>
            <div className="flex items-center justify-between border-b-2 border-black pb-3">
              <div className="flex items-center gap-2">
                <span className="w-8 h-8 border-2 border-black bg-[#FFE600] text-black flex items-center justify-center font-black">
                  <Zap className="w-4 h-4" />
                </span>
                <div>
                  <h3 className="font-black text-base text-black dark:text-white">إشارات المدى القصير ⚡</h3>
                  <span className="text-[11px] font-bold text-amber-600 dark:text-amber-400">رصد الزخم الفني (3 - 10 جلسات)</span>
                </div>
              </div>
              <span className="text-xs font-black px-2 py-0.5 border-2 border-black bg-[#FFE600] text-black">
                {current.short.tradeCount ?? "—"} {isAr ? "صفقة مغلقة" : "closed trades"}
              </span>
            </div>

            <div className="grid grid-cols-2 gap-2.5 my-4">
              <div className="p-3 border-2 border-black bg-amber-500/10 border-amber-500/40">
                <span className="text-[10px] font-bold text-zinc-500 block">{isAr ? "نسبة الصفقات الرابحة" : "Profitable trades"}</span>
                <span className="text-lg font-black font-mono text-emerald-600 dark:text-emerald-400" dir="ltr">
                  {formatComparisonPercent(current.short.winRate)}
                </span>
              </div>

              <div className="p-3 border-2 border-black bg-amber-500/10 border-amber-500/40">
                <span className="text-[10px] font-bold text-zinc-500 block">مجموع عوائد الإشارات</span>
                <span
                  className={`text-lg font-black font-mono ${
                    current.short.totalReturn == null ? "text-zinc-500" : current.short.totalReturn >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400"
                  }`}
                  dir="ltr"
                >
                  {formatComparisonPercent(current.short.totalReturn, true)}
                </span>
              </div>

              <div className="p-3 border-2 border-black bg-amber-500/10 border-amber-500/40">
                <span className="text-[10px] font-bold text-zinc-500 block">عامل الربح (PF)</span>
                <span className="text-lg font-black font-mono text-black dark:text-white">
                  {formatComparisonProfitFactor(current.short, isAr)}
                </span>
              </div>

              <div className="p-3 border-2 border-black bg-amber-500/10 border-amber-500/40">
                <span className="text-[10px] font-bold text-zinc-500 block">متوسط مدة المتابعة</span>
                <span className="text-sm font-black text-black dark:text-white">
                  {current.short.avgHolding}
                </span>
              </div>

              <div className="p-3 border-2 border-black bg-amber-500/10 border-amber-500/40 col-span-2">
                <span className="text-[10px] font-bold text-zinc-500 block">أبرز إشارة رابحة</span>
                <span className="text-sm font-black text-emerald-600 dark:text-emerald-400 truncate block" dir="ltr">
                  {current.short.bestTrade}
                </span>
              </div>
            </div>
          </div>

          <p className="text-xs font-bold text-zinc-900 dark:text-zinc-100 bg-amber-200/60 dark:bg-amber-950/40 p-3 border-2 border-amber-500">
            ⚡ <strong>ميزة الزخم القصير:</strong> {current.short.summary}
          </p>
        </div>

        {/* Card 3: إشارات الرصد اللحظي */}
        <div className="border-4 border-black dark:border-white bg-white dark:bg-zinc-950 p-5 shadow-[4px_4px_0px_#000] dark:shadow-[4px_4px_0px_#fff] flex flex-col justify-between space-y-4">
          <div>
            <div className="flex items-center justify-between border-b-2 border-black pb-3">
              <div className="flex items-center gap-2">
                <span className="w-8 h-8 border-2 border-black bg-emerald-400 text-black flex items-center justify-center font-black">
                  <Target className="w-4 h-4" />
                </span>
                <div>
                  <h3 className="font-black text-base text-black dark:text-white">إشارات الرصد اللحظي 🎯</h3>
                  <span className="text-[11px] font-bold text-emerald-600 dark:text-emerald-400">رادار السيولة السريع (1 - 4 جلسات)</span>
                </div>
              </div>
              <span className="text-xs font-black px-2 py-0.5 border-2 border-black bg-emerald-400 text-black">
                {current.fast.tradeCount ?? "—"} {isAr ? "صفقة مغلقة" : "closed trades"}
              </span>
            </div>

            <div className="grid grid-cols-2 gap-2.5 my-4">
              <div className="p-3 border-2 border-black bg-emerald-500/10 border-emerald-500/40">
                <span className="text-[10px] font-bold text-zinc-500 block">{isAr ? "نسبة الصفقات الرابحة" : "Profitable trades"}</span>
                <span className="text-lg font-black font-mono text-emerald-600 dark:text-emerald-400" dir="ltr">
                  {formatComparisonPercent(current.fast.winRate)}
                </span>
              </div>

              <div className="p-3 border-2 border-black bg-emerald-500/10 border-emerald-500/40">
                <span className="text-[10px] font-bold text-zinc-500 block">مجموع عوائد الإشارات</span>
                <span
                  className={`text-lg font-black font-mono ${
                    current.fast.totalReturn == null ? "text-zinc-500" : current.fast.totalReturn >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400"
                  }`}
                  dir="ltr"
                >
                  {formatComparisonPercent(current.fast.totalReturn, true)}
                </span>
              </div>

              <div className="p-3 border-2 border-black bg-emerald-500/10 border-emerald-500/40">
                <span className="text-[10px] font-bold text-zinc-500 block">عامل الربح (PF)</span>
                <span className="text-lg font-black font-mono text-black dark:text-white">
                  {formatComparisonProfitFactor(current.fast, isAr)}
                </span>
              </div>

              <div className="p-3 border-2 border-black bg-emerald-500/10 border-emerald-500/40">
                <span className="text-[10px] font-bold text-zinc-500 block">متوسط مدة المتابعة</span>
                <span className="text-sm font-black text-black dark:text-white">
                  {current.fast.avgHolding}
                </span>
              </div>

              <div className="p-3 border-2 border-black bg-emerald-500/10 border-emerald-500/40 col-span-2">
                <span className="text-[10px] font-bold text-zinc-500 block">أبرز إشارة رابحة</span>
                <span className="text-sm font-black text-emerald-600 dark:text-emerald-400 truncate block" dir="ltr">
                  {current.fast.bestTrade}
                </span>
              </div>
            </div>
          </div>

          <p className="text-xs font-bold text-zinc-900 dark:text-zinc-100 bg-emerald-200/60 dark:bg-emerald-950/40 p-3 border-2 border-emerald-500">
            🎯 <strong>ميزة الرصد اللحظي:</strong> {current.fast.summary}
          </p>
        </div>
      </div>

      {/* ── 4. Deep Structural Comparison Table (All 3 Systems) ── */}
      <div className="border-4 border-black dark:border-white bg-white dark:bg-zinc-950 p-5 sm:p-6 shadow-[4px_4px_0px_#000] dark:shadow-[4px_4px_0px_#fff] space-y-4">
        <div className="flex items-center gap-2 border-b-2 border-black pb-3">
          <BarChart3 className="w-5 h-5 text-amber-500" />
          <h3 className="text-base sm:text-lg font-black text-black dark:text-white">
            جدول المقارنة الهيكلية وقواعد إدارة المخاطر للأنظمة الثلاثة
          </h3>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-xs text-start border-collapse border-2 border-black">
            <thead>
              <tr className="bg-zinc-900 text-white dark:bg-zinc-100 dark:text-black">
                <th className="p-3 border border-black font-black text-start">وجه المقارنة الفني</th>
                <th className="p-3 border border-black font-black text-start bg-blue-600/90 text-white">إشارات المدى المتوسط 📈</th>
                <th className="p-3 border border-black font-black text-start bg-[#FFE600] text-black">إشارات المدى القصير ⚡</th>
                <th className="p-3 border border-black font-black text-start bg-emerald-400 text-black">إشارات الرصد اللحظي 🎯</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-black font-bold text-zinc-800 dark:text-zinc-200">
              <tr className="hover:bg-zinc-50 dark:hover:bg-zinc-900/50">
                <td className="p-3 border border-black font-black bg-zinc-100 dark:bg-zinc-900 text-black dark:text-white">
                  ⏱️ أفق المتابعة الزمني
                </td>
                <td className="p-3 border border-black">{isAr ? "2–6 أسابيع كأفق إرشادي؛ لا نعرض متوسطًا ثابتًا هنا." : "Indicative 2–6-week horizon; no fixed average asserted."}</td>
                <td className="p-3 border border-black bg-amber-50 dark:bg-amber-950/20 text-black dark:text-white font-black">
                  {isAr ? "3–10 جلسات كأفق إرشادي؛ الحد التشغيلي 20 جلسة." : "Indicative 3–10-session horizon; 20-session operational cap."}
                </td>
                <td className="p-3 border border-black bg-emerald-50 dark:bg-emerald-950/20 text-black dark:text-white font-black">
                  {market === "tasi" ? (isAr ? "TASI: سيولة/اختراق 6 جلسات؛ RSI الجديد غير مفعّل (Runner مفتوح قد يصل 15)." : "TASI: volume/breakout 6 sessions; new RSI disabled (an open runner may last up to 15).") : market === "egx" ? (isAr ? "EGX: السيولة 4، الاختراق 5، RSI الأساسي 3 جلسات؛ Runner حتى 15." : "EGX: volume 4, breakout 5, RSI base 3 sessions; runner up to 15.") : (isAr ? "أفق الرصد وحدوده حسب السوق؛ راجع ملف الإشارة." : "Market-specific horizons and limits; check each signal profile.")}
                </td>
              </tr>

              <tr className="hover:bg-zinc-50 dark:hover:bg-zinc-900/50">
                <td className="p-3 border border-black font-black bg-zinc-100 dark:bg-zinc-900 text-black dark:text-white">
                  🛡️ مستوى إيقاف الخسارة وتأمين التعادل
                </td>
                <td className="p-3 border border-black">{isAr ? "وقف فني متغير؛ مرشحو EGX الجدد لهم سقف مسافة 10% وحد أدنى للعائد/المخاطرة 1.5. هذه الشروط لا تمنع الخسارة." : "Variable technical stop; new EGX candidates have a 10% distance cap and 1.5 minimum reward/risk. These do not prevent loss."}</td>
                <td className="p-3 border border-black bg-amber-50 dark:bg-amber-950/20 text-black dark:text-white font-black">
                  {isAr ? "وقف أولي −4%؛ إغلاق فوق الدخول مع +5% يجهّز قفل +0.8% للجلسة التالية، و+9% يجهّز +4%." : "Initial stop −4%; a close above entry with +5% arms +0.8% for next session; +9% arms +4%."}
                </td>
                <td className="p-3 border border-black bg-emerald-50 dark:bg-emerald-950/20 text-black dark:text-white font-black">
                  {market === "tasi"
                    ? (isAr ? "TASI: −3.5% للسيولة/الاختراق و−3% لـRSI؛ رصد +2.5% سابق قد يجهّز قفل +0.5%." : "TASI: −3.5% volume/breakout, −3% RSI; a prior +2.5% observation may arm +0.5%.")
                    : market === "egx" ? (isAr ? "EGX: −3% للسيولة، −3.5% للاختراق، −2.8% لـRSI؛ رصد +2.5% سابق قد يجهّز الوقف للدخول." : "EGX: −3% volume, −3.5% breakout, −2.8% RSI; a prior +2.5% observation may arm breakeven.")
                    : (isAr ? "الوقف والتأمين حسب ملف الماسح في هذا السوق؛ لا تفترض نسبة موحدة." : "Stop and protection depend on this market's scanner profile; no universal percentage is assumed.")}
                </td>
              </tr>

              <tr className="hover:bg-zinc-50 dark:hover:bg-zinc-900/50">
                <td className="p-3 border border-black font-black bg-zinc-100 dark:bg-zinc-900 text-black dark:text-white">
                  🎯 منهجية المستهدفات الفنية
                </td>
                <td className="p-3 border border-black">مستهدفات سعرية مرحلية (مستهدف أول وثانٍ)</td>
                <td className="p-3 border border-black bg-amber-50 dark:bg-amber-950/20 text-black dark:text-white font-black">
                  {market === "tasi" ? (isAr ? "TASI: تتبع EMA20؛ لا هدف ثابت +13%." : "TASI: EMA20 trailing; no fixed +13% target.") : market === "egx" ? (isAr ? "EGX: هدف +13% مع تتبع EMA10 بعد التأمين." : "EGX: +13% take-profit with EMA10 trailing after protection.") : (isAr ? "الهدف والوقف المتحرك حسب ملف السوق والإشارة." : "Target and trailing stop follow the selected market and signal profile.")}
                </td>
                <td className="p-3 border border-black bg-emerald-50 dark:bg-emerald-950/20 text-black dark:text-white font-black">
                  {isSaudi
                    ? (isAr ? "مستوى T1 حسب النوع +3.8%/+4.5%/+3.5%؛ T1 للـRSI يحمي الـRunner، لا يبيع تلقائيًا." : "T1 by type +3.8%/+4.5%/+3.5%; RSI T1 protects the runner, not an automatic sale.")
                    : (isAr ? "مستوى T1 حسب النوع +4.5%/+6%/+4%؛ T1 للـRSI يحمي الـRunner، لا يبيع تلقائيًا." : "T1 by type +4.5%/+6%/+4%; RSI T1 protects the runner, not an automatic sale.")}
                </td>
              </tr>

              <tr className="hover:bg-zinc-50 dark:hover:bg-zinc-900/50">
                <td className="p-3 border border-black font-black bg-zinc-100 dark:bg-zinc-900 text-black dark:text-white">
                  🔍 المعادلة الخوارزمية والفلاتر
                </td>
                <td className="p-3 border border-black">نماذج فنية كلاسيكية + تقييم الذكاء الاصطناعي الشامل</td>
                <td className="p-3 border border-black bg-amber-50 dark:bg-amber-950/20 text-black dark:text-white font-black">
                  {market === "egx" ? (isAr ? "إعداد دخول حسب شروط النظام؛ لا نفترض معيار حجم موحدًا." : "Entry setup follows the system profile; no universal volume threshold is asserted.") : (isAr ? "إعداد الدخول حسب ملف السوق؛ راجع تفاصيل الإشارة." : "Entry setup follows the market profile; check signal details.")}
                </td>
                <td className="p-3 border border-black bg-emerald-50 dark:bg-emerald-950/20 text-black dark:text-white font-black">
                  {market === "tasi" ? (isAr ? "TASI: سيولة واختراق؛ RSI الجديد غير مفعّل. العتبات حسب الاتساع/الكون." : "TASI: volume and breakout; new RSI disabled. Thresholds vary by breadth/universe.") : market === "egx" ? (isAr ? "EGX: سيولة واختراق (Bollinger عند توافره) وارتداد RSI؛ العتبات حسب الاتساع." : "EGX: volume, breakout (Bollinger when available), and RSI rebound; thresholds vary with breadth.") : (isAr ? "تختلف أنواع الماسح والعتبات حسب السوق المحدد." : "Scanner types and thresholds vary by selected market.")}
                </td>
              </tr>

              <tr className="hover:bg-zinc-50 dark:hover:bg-zinc-900/50">
                <td className="p-3 border border-black font-black bg-zinc-100 dark:bg-zinc-900 text-black dark:text-white">
                  📊 أدوات التحليل المتاحة بالمنصة
                </td>
                <td className="p-3 border border-black">شارت يومي + تقويم الأداء + تفسير الذكاء الاصطناعي + مشاركة</td>
                <td className="p-3 border border-black bg-amber-50 dark:bg-amber-950/20 text-black dark:text-white font-black">
                  {isAr ? (market === "tasi" ? "شارت مسار EMA20 + تقويم الأداء + فلتر الشريعة + مشاركة" : market === "egx" ? "شارت مسار EMA10 + تقويم الأداء + فلتر الشريعة + مشاركة" : "شارت مسار حسب السوق + تقويم الأداء + مشاركة") : (market === "tasi" ? "EMA20 path chart + performance calendar + Sharia filter + sharing" : market === "egx" ? "EMA10 path chart + performance calendar + Sharia filter + sharing" : "Market-specific path chart + performance calendar + sharing")}
                </td>
                <td className="p-3 border border-black bg-emerald-50 dark:bg-emerald-950/20 text-black dark:text-white font-black">
                  شارت 15 دقيقة تفاعلي + تقويم الجلسات + فلتر الشريعة + مشاركة
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      {/* ── 5. Integrated Portfolio Research Framework ── */}
      <div className="border-4 border-black dark:border-white bg-zinc-950 text-white p-5 sm:p-6 shadow-[5px_5px_0px_#000] dark:shadow-[5px_5px_0px_#fff] space-y-4">
        <div className="flex items-center gap-2 border-b border-zinc-800 pb-3">
          <ShieldCheck className="w-5 h-5 text-emerald-400" />
          <h3 className="text-base sm:text-lg font-black text-white">
            كيف تتكامل الأنظمة الثلاثة في تغطية كافة ظروف السوق؟
          </h3>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          <div className="border-2 border-zinc-700 bg-zinc-900 p-4 space-y-2">
            <span className="text-xs font-black text-blue-400 block uppercase">
              1. إشارات المدى المتوسط 📈 (الركيزة الاتجاهية)
            </span>
            <p className="text-xs text-zinc-300 font-bold leading-relaxed">
              تركز على الأسهم القيادية والواعدة ذات التقييم الأساسي والفني القوي لمتابعة الموجات السعرية الكبرى على مدى عدة أسابيع بهدوء.
            </p>
          </div>

          <div className="border-2 border-zinc-700 bg-zinc-900 p-4 space-y-2">
            <span className="text-xs font-black text-amber-400 block uppercase">
              2. إشارات المدى القصير ⚡ (محرك الزخم)
            </span>
            <p className="text-xs text-zinc-300 font-bold leading-relaxed">
              {market === "tasi" ? (isAr ? "في TASI يتتبع النظام EMA20 بلا هدف +13% ثابت؛ الأفق 3–10 جلسات إرشادي والحد التشغيلي 20." : "TASI uses EMA20 trailing with no fixed +13% target; 3–10 sessions indicative, 20-session cap.") : market === "egx" ? (isAr ? "في EGX يتتبع النظام EMA10 مع هدف +13%؛ الأفق 3–10 جلسات إرشادي والحد التشغيلي 20." : "EGX uses EMA10 trailing with a +13% target; 3–10 sessions indicative, 20-session cap.") : (isAr ? "المدة وقواعد الوقف والهدف حسب ملف السوق الحالي؛ راجع تفاصيل الإشارة." : "Horizon, stop, and target follow the selected market profile; check signal details.")}
            </p>
          </div>

          <div className="border-2 border-zinc-700 bg-zinc-900 p-4 space-y-2">
            <span className="text-xs font-black text-emerald-400 block uppercase">
              3. إشارات الرصد اللحظي 🎯 (رادار الـ 15 دقيقة)
            </span>
            <p className="text-xs text-zinc-300 font-bold leading-relaxed">
              {market === "tasi" ? (isAr ? "الفحص كل 5 دقائق ببيانات TradingView متأخرة نحو 15 دقيقة؛ عتبات السيولة/الوقف حسب الماسح، وRSI الجديد غير مفعّل. رصد +2.5% سابق قد يجهّز قفل +0.5%؛ التنفيذ غير مضمون." : "TASI checks every 5 minutes using TradingView data delayed about 15 minutes; scanner-specific filters, new RSI disabled. A prior +2.5% observation may arm a +0.5% lock; fills are not guaranteed.") : market === "egx" ? (isAr ? "الفحص كل 5 دقائق ببيانات TradingView متأخرة نحو 15 دقيقة؛ حد الدخول +0.5% فوق الرصد. شرط +2.5% من الافتتاح يخص السيولة والاختراق فقط؛ رصد +2.5% سابق قد يجهّز الوقف للدخول، والتنفيذ غير مضمون." : "EGX checks every 5 minutes using TradingView data delayed about 15 minutes; max entry is +0.5% above observation. The +2.5% open-distance gate applies only to volume/breakout; a prior +2.5% observation may arm breakeven. Fills are not guaranteed.") : (isAr ? "الفحص كل 5 دقائق ببيانات متأخرة نحو 15 دقيقة؛ راجع ملف السوق والإشارة لحدود الدخول والحماية." : "Checks every 5 minutes with about 15-minute delayed data; check the selected market/signal profile for entry and protection limits.")}
            </p>
          </div>
        </div>

        <p className="text-[11px] font-bold text-zinc-400 pt-2 border-t border-zinc-800">
          ⚠️ {isAr ? `إخلاء مسؤولية تنظيمي (${market === "tasi" ? "تداول" : market === "egx" ? "FRA" : market.toUpperCase()}):` : `Regulatory notice (${market === "tasi" ? "Tadawul" : market === "egx" ? "FRA" : market.toUpperCase()}):`} {isAr ? "الأرقام المعروضة سجلات/بيانات بحثية وليست نصيحة أو ضمان عائد." : "Displayed figures are research records/data, not investment advice or a return guarantee."}
        </p>
      </div>
    </div>
  );
}

