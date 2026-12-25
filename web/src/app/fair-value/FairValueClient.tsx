"use client";

import React, { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  Scale,
  TrendingUp,
  TrendingDown,
  Search,
  Filter,
  Sparkles,
  ShieldCheck,
  Info,
  ArrowUpRight,
  BarChart3,
  Layers,
  CheckCircle2,
  AlertTriangle,
  Calculator,
  ChevronDown,
  ChevronUp,
  BookOpen,
  Flame,
  X,
} from "lucide-react";
import { useLanguage } from "@/contexts/LanguageContext";
import { useMarket } from "@/contexts/MarketContext";
import { fetchFairValueReportCached } from "@/lib/api";
import {
  shouldPreferFreshFairValueReport,
  type FairValueReport,
  type FairValueStockItem,
  type FairValueStatus,
} from "@/lib/market/fair-value";

function formatTradingPrice(price: number | undefined): string {
  if (price === undefined || !Number.isFinite(price)) return "—";
  return price.toFixed(Math.abs(price) < 2 ? 4 : Math.abs(price) < 10 ? 3 : 2);
}

function hasSupportedValuation(stock: FairValueStockItem) {
  return stock.valuation_quality === "fundamental" && stock.status !== "unrated"
    && Number.isFinite(stock.fairValue) && stock.fairValue > 0 && Number.isFinite(stock.upsidePct);
}

type QuickPreset =
  | "all"
  | "deep_discount"
  | "graham_only"
  | "low_rsi_undervalued";

const EGX_POPULAR_SEARCH_SYMBOLS = ["COMI", "TMGH", "SWDY", "FWRY", "ABUK", "FAIT", "EKHO", "ORHD"];
const TASI_POPULAR_SEARCH_SYMBOLS = ["2222", "1120", "2010", "7010", "1180", "1211", "4013", "2082"];
const UAE_POPULAR_SEARCH_SYMBOLS = ["EMAAR", "ALDAR", "ADNOCGAS", "FAB", "IHC", "DEWA", "SALIK", "DIB"];
const QATAR_POPULAR_SEARCH_SYMBOLS = ["QNBK", "QIBK", "IQCD", "QGTS", "ORDS", "MARK", "BRES", "MPHC"];

export default function FairValueClient({
  initialReport = null,
}: {
  initialReport?: FairValueReport | null;
}) {
  const { language } = useLanguage();
  const isAr = language === "ar";
  const { market, isSaudi, currencyLabel, currencyCode } = useMarket();
  const curr = isAr ? currencyLabel : currencyCode;
  const popularSearchSymbols =
    market === "uae"
      ? UAE_POPULAR_SEARCH_SYMBOLS
      : market === "qatar"
      ? QATAR_POPULAR_SEARCH_SYMBOLS
      : isSaudi
      ? TASI_POPULAR_SEARCH_SYMBOLS
      : EGX_POPULAR_SEARCH_SYMBOLS;

  const [report, setReport] = useState<FairValueReport | null>(initialReport);
  const [loading, setLoading] = useState(!initialReport);
  const [error, setError] = useState<string | null>(null);

  // Filters
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<"all" | FairValueStatus>("all");
  const [sectorFilter, setSectorFilter] = useState<string>("all");
  const [shariaOnly, setShariaOnly] = useState(false);
  const [quickPreset, setQuickPreset] = useState<QuickPreset>("all");
  const [sortBy, setSortBy] = useState<
    "upside_desc" | "upside_asc" | "pe_asc" | "pb_asc" | "yield_desc"
  >("upside_desc");
  const [chartTab, setChartTab] = useState<"bars" | "zones">("bars");
  const [selectedChartSymbol, setSelectedChartSymbol] = useState<string | null>(null);
  const [showAllRows, setShowAllRows] = useState(false);

  useEffect(() => {
    const hasMatchingInitial = Boolean(
      initialReport && (initialReport.market ?? "egx") === market
    );
    if (hasMatchingInitial && initialReport) {
      setReport(initialReport);
      setError(null);
      setLoading(false);
      setSectorFilter("all");
      setSelectedChartSymbol(null);
    } else {
      setSectorFilter("all");
    }
    let active = true;
    const controller = new AbortController();
    async function load() {
      try {
        if (!hasMatchingInitial) {
          setLoading(true);
        }
        setError(null);
        const data: FairValueReport = await fetchFairValueReportCached<FairValueReport>(
          market,
          controller.signal,
          hasMatchingInitial ? { forceRefresh: true } : undefined,
        );
        if (!active) return;
        if (hasMatchingInitial) {
          const hasMoreStocks = (data.stocks?.length ?? 0) > (initialReport?.stocks?.length ?? 0);
          if (hasMoreStocks || shouldPreferFreshFairValueReport(data, initialReport)) {
            setReport(data);
            setSectorFilter((prev) =>
              prev !== "all" && !data.sectors?.includes(prev) ? "all" : prev
            );
          }
        } else {
          setReport(data);
          setSectorFilter("all");
          setSelectedChartSymbol(null);
        }
      } catch (err: any) {
        if (controller.signal.aborted || err?.name === "AbortError") return;
        if (active && !hasMatchingInitial) {
          setError(err?.message || (isAr ? "حدث خطأ غير متوقع" : "Unexpected error occurred"));
        }
      } finally {
        if (active) setLoading(false);
      }
    }
    load();
    return () => {
      active = false;
      controller.abort();
    };
  }, [initialReport, market, isAr]);

  const ratedStocks = useMemo(() => (report?.stocks || []).filter(hasSupportedValuation), [report]);

  const selectedChartStock = ratedStocks.find((stock) => stock.symbol === selectedChartSymbol) ?? ratedStocks[0];

  const valuationZones = useMemo(() => {
    const stocks = ratedStocks;
    const total = Math.max(1, stocks.length);
    const deepDiscount = stocks.filter((s) => s.upsidePct >= 30).length;
    const undervalued = stocks.filter(
      (s) => s.upsidePct >= 15 && s.upsidePct < 30
    ).length;
    const fair = stocks.filter(
      (s) => s.upsidePct > -12 && s.upsidePct < 15
    ).length;
    const overvalued = stocks.filter(
      (s) => s.upsidePct <= -12 && s.upsidePct > -25
    ).length;
    const extremeOvervalued = stocks.filter((s) => s.upsidePct <= -25).length;

    return [
      {
        id: "deep",
        label: isAr ? "خصم سعري عميق (+30% فأكثر)" : "Deep Discount (>+30%)",
        shortLabel: isAr ? "خصم عميق >+30%" : "Deep >+30%",
        count: deepDiscount,
        pct: Math.round((deepDiscount / total) * 100),
        color: "bg-emerald-500",
        textColor: "text-emerald-600 dark:text-emerald-400",
        borderColor: "border-emerald-500/40",
        onClick: () => {
          setStatusFilter("undervalued");
          setQuickPreset("deep_discount");
        },
      },
      {
        id: "undervalued",
        label: isAr ? "أقل من السعر العادل (+15% إلى +30%)" : "Undervalued (+15% to +30%)",
        shortLabel: isAr ? "فرص صعود +15%..30%" : "Upside +15%..30%",
        count: undervalued,
        pct: Math.round((undervalued / total) * 100),
        color: "bg-teal-500",
        textColor: "text-teal-600 dark:text-teal-400",
        borderColor: "border-teal-500/40",
        onClick: () => {
          setStatusFilter("undervalued");
          setQuickPreset("all");
        },
      },
      {
        id: "fair",
        label: isAr ? "في النطاق العادل (-12% إلى +15%)" : "Fair Valuation (-12% to +15%)",
        shortLabel: isAr ? "نطاق عادل -12%..+15%" : "Fair Range -12%..+15%",
        count: fair,
        pct: Math.round((fair / total) * 100),
        color: "bg-amber-500",
        textColor: "text-amber-600 dark:text-amber-400",
        borderColor: "border-amber-500/40",
        onClick: () => {
          setStatusFilter("fair");
          setQuickPreset("all");
        },
      },
      {
        id: "overvalued",
        label: isAr ? "أعلى من السعر العادل (-12% إلى -25%)" : "Overvalued (-12% to -25%)",
        shortLabel: isAr ? "متضخم -12%..-25%" : "Overvalued -12%..-25%",
        count: overvalued,
        pct: Math.round((overvalued / total) * 100),
        color: "bg-orange-500",
        textColor: "text-orange-600 dark:text-orange-400",
        borderColor: "border-orange-500/40",
        onClick: () => {
          setStatusFilter("overvalued");
          setQuickPreset("all");
        },
      },
      {
        id: "extreme_overvalued",
        label: isAr ? "تضخم سعري مفرط (أقل من -25%)" : "Extreme Overvalued (<-25%)",
        shortLabel: isAr ? "تضخم مفرط <-25%" : "Extreme <-25%",
        count: extremeOvervalued,
        pct: Math.round((extremeOvervalued / total) * 100),
        color: "bg-rose-500",
        textColor: "text-rose-600 dark:text-rose-400",
        borderColor: "border-rose-500/40",
        onClick: () => {
          setStatusFilter("overvalued");
          setQuickPreset("all");
        },
      },
    ];
  }, [ratedStocks, isAr]);

  const topUndervaluedStocks = useMemo(() => {
    return ratedStocks
      .filter((s) => s.upsidePct > 5)
      .sort((a, b) => b.upsidePct - a.upsidePct)
      .slice(0, 8);
  }, [ratedStocks]);

  const topOvervaluedStocks = useMemo(() => {
    return ratedStocks
      .filter((s) => s.upsidePct < -10)
      .sort((a, b) => a.upsidePct - b.upsidePct)
      .slice(0, 8);
  }, [ratedStocks]);

  const sectors = useMemo(() => {
    const set = new Set<string>();
    for (const s of report?.stocks || []) {
      if (s.sectorAr) set.add(s.sectorAr);
    }
    return Array.from(set).sort();
  }, [report]);

  const filteredStocks = useMemo(() => {
    let list = report?.stocks || [];

    // Search filter
    if (search.trim()) {
      const q = search.trim().toLowerCase();
      list = list.filter(
        (s) =>
          s.symbol.toLowerCase().includes(q) ||
          s.nameAr.toLowerCase().includes(q) ||
          s.nameEn.toLowerCase().includes(q) ||
          (s.sectorAr && s.sectorAr.toLowerCase().includes(q))
      );
    }

    // Status filter
    if (statusFilter !== "all") {
      list = list.filter((s) => (hasSupportedValuation(s) ? s.status : "unrated") === statusFilter);
    }

    // Sector filter
    if (sectorFilter !== "all") {
      list = list.filter((s) => s.sectorAr === sectorFilter);
    }

    // Sharia only
    if (shariaOnly) {
      list = list.filter((s) => s.isSharia);
    }

    // Quick presets
    if (quickPreset === "deep_discount") {
      list = list.filter((s) => hasSupportedValuation(s) && s.upsidePct >= 25);
    } else if (quickPreset === "graham_only") {
      list = list.filter((s) => hasSupportedValuation(s) && s.modelType === "graham_fundamental");
    } else if (quickPreset === "low_rsi_undervalued") {
      list = list.filter((s) => hasSupportedValuation(s) && s.upsidePct >= 15 && s.rsi14 !== null && s.rsi14 < 45);
    }

    // Sorting
    list = [...list].sort((a, b) => {
      if (sortBy === "upside_desc" || sortBy === "upside_asc") {
        const aRated = hasSupportedValuation(a);
        const bRated = hasSupportedValuation(b);
        if (!aRated || !bRated) return Number(bRated) - Number(aRated);
        return sortBy === "upside_desc" ? b.upsidePct - a.upsidePct : a.upsidePct - b.upsidePct;
      }
      if (sortBy === "pe_asc") {
        if (!a.peRatio) return 1;
        if (!b.peRatio) return -1;
        return a.peRatio - b.peRatio;
      }
      if (sortBy === "pb_asc") {
        if (!a.pbRatio) return 1;
        if (!b.pbRatio) return -1;
        return a.pbRatio - b.pbRatio;
      }
      if (sortBy === "yield_desc") {
        return (b.dividendYield || 0) - (a.dividendYield || 0);
      }
      return 0;
    });

    return list;
  }, [
    report,
    search,
    statusFilter,
    sectorFilter,
    shariaOnly,
    quickPreset,
    sortBy,
  ]);

  const displayedStocks = showAllRows
    ? filteredStocks
    : filteredStocks.slice(0, 60);

  return (
    <div
      className="min-h-screen bg-zinc-50 dark:bg-[#07090e] text-zinc-900 dark:text-zinc-100 pb-20 transition-colors duration-200"
      dir={isAr ? "rtl" : "ltr"}
    >
      {/* Hero Banner */}
      <section className="relative overflow-hidden border-b-2 border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900/60 pt-8 pb-8 px-4 sm:px-6 lg:px-8">
        <div className="max-w-7xl mx-auto space-y-6">
          <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-6">
            <div className="space-y-3 max-w-3xl">
              <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-emerald-500/10 dark:bg-emerald-500/20 border border-emerald-500/30 text-emerald-700 dark:text-emerald-400 text-xs font-black">
                <Scale className="w-3.5 h-3.5" />
                <span>
                  {isAr
                    ? `محرك التقييم المالي والكمي (${
                        market === "uae"
                          ? "الإمارات DFM/ADX"
                          : market === "qatar"
                          ? "قطر QSE"
                          : isSaudi
                          ? "تاسي TASI"
                          : "EGX"
                      }) — تحديث يومي بعد إغلاق الجلسة`
                    : `3-Tier Valuation Engine (${
                        market === "uae"
                          ? "UAE DFM/ADX"
                          : market === "qatar"
                          ? "Qatar QSE"
                          : isSaudi
                          ? "TASI"
                          : "EGX"
                      }) — Updated Daily Post-Close`}
                </span>
              </div>
              <h1 className="text-2xl sm:text-4xl font-black tracking-tight text-zinc-950 dark:text-white">
                {isAr
                  ? `محدد السعر العادل ومؤشر الرخص ${
                      market === "uae"
                        ? "للأسواق الإماراتية"
                        : market === "qatar"
                        ? "لبورصة قطر"
                        : isSaudi
                        ? "للسوق السعودي"
                        : ""
                    }`
                  : `Fair Value Screener & Margin of Safety ${
                      market === "uae"
                        ? "(UAE)"
                        : market === "qatar"
                        ? "(QSE)"
                        : isSaudi
                        ? "(TASI)"
                        : ""
                    }`}{" "}
                <span className="text-emerald-600 dark:text-emerald-400 font-mono text-xl sm:text-3xl">
                  (Fair Value Screener)
                </span>
              </h1>
              <p className="text-sm sm:text-base text-zinc-600 dark:text-zinc-300 leading-relaxed">
                {isAr ? (
                  <>
                    تقييم شامل لجميع أسهم{" "}
                    {market === "uae"
                      ? "الأسواق الإماراتية (دبي وأبوظبي)"
                      : market === "qatar"
                      ? "بورصة قطر (QSE)"
                      : isSaudi
                      ? "السوق السعودي (تاسي TASI)"
                      : "البورصة المصرية"}{" "}
                    النشطة يدمج{" "}
                    <strong className="text-zinc-950 dark:text-white">معادلة بنجامين جراهام</strong>{" "}
                    مع{" "}
                    <strong className="text-zinc-950 dark:text-white">
                      مضاعفات الربحية والقيمة الدفترية للقطاع
                    </strong>{" "}
                    والتوازن الكمي، مع كشف طريقة الحساب التفصيلية لكل سهم.
                  </>
                ) : (
                  <>
                    Comprehensive valuation of all active{" "}
                    {market === "uae"
                      ? "UAE (DFM & ADX)"
                      : market === "qatar"
                      ? "Qatar (QSE)"
                      : isSaudi
                      ? "Saudi TASI"
                      : "EGX"}{" "}
                    stocks blending{" "}
                    <strong className="text-zinc-950 dark:text-white">Benjamin Graham Formula</strong>{" "}
                    with{" "}
                    <strong className="text-zinc-950 dark:text-white">Sector P/E & P/B Multiples</strong>{" "}
                    and Quantitative Equilibrium (VWAP20 & EMA200).
                  </>
                )}
              </p>
            </div>

            {report && (
              <div className="flex flex-col items-start md:items-end gap-2 shrink-0">
                <div className="px-4 py-2.5 rounded-xl bg-zinc-100 dark:bg-zinc-800/80 border border-zinc-200 dark:border-zinc-700 text-xs text-zinc-700 dark:text-zinc-300 space-y-1">
                  <div className="flex items-center gap-2">
                    <span className="w-2 h-2 rounded-full bg-emerald-500 animate-pulse" />
                    <span>
                      {isAr ? "تاريخ إغلاق الجلسة:" : "Session Close Date:"}{" "}
                      <strong className="text-zinc-950 dark:text-white font-mono">
                        {report.latestSessionDate || "2026-11-01"}
                      </strong>
                    </span>
                  </div>
                  <div className="text-[11px] text-zinc-500 dark:text-zinc-400">
                    {isAr
                      ? `تغطية القوائم المالية المباشرة: ${report.summary.fundamentalCoverageCount} من ${report.summary.totalEvaluated} سهم نشط`
                      : `Fundamental coverage: ${report.summary.fundamentalCoverageCount} of ${report.summary.totalEvaluated} active stocks`}
                  </div>
                </div>

                <Link
                  href="/sharia"
                  className="inline-flex items-center gap-1.5 text-xs font-bold text-emerald-600 dark:text-emerald-400 hover:underline"
                  prefetch={false}
                >
                  <Sparkles className="w-3.5 h-3.5" />
                  <span>{isAr ? "انتقل إلى حاسبة التطهير الشرعي وزكاة الأسهم ↗" : "Go to Sharia & Dividend Cleanser ↗"}</span>
                </Link>
              </div>
            )}
          </div>

          {/* 🔍 Prominent Search Bar (محرك بحث بارز وسريع) */}
          <div className="relative pt-2">
            <div className="relative flex items-center">
              <Search className={`absolute ${isAr ? "right-4" : "left-4"} w-5 h-5 text-zinc-400 pointer-events-none`} />
              <input
                type="text"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder={
                  isAr
                    ? market === "uae"
                      ? "ابحث باسم الشركة أو الرمز... (مثال: إعمار، EMAAR، بنك دبي، DIB، الدار، أدنوك)"
                      : market === "qatar"
                      ? "ابحث باسم الشركة أو الرمز... (مثال: بنك قطر الوطني، QNBK، المصرف، QIBK، صناعات قطر، IQCD)"
                      : isSaudi
                      ? "ابحث باسم الشركة أو الرمز... (مثال: أرامكو، 2222، الراجحي، 1120، سابك، 2010، stc)"
                      : "ابحث باسم الشركة أو الرمز... (مثال: طلعت مصطفى، TMGH، السويدي، SWDY، فوري، أبو قير)"
                    : market === "uae"
                    ? "Search by company name or ticker... (e.g. EMAAR, DIB, ALDAR, FAB, IAND)"
                    : market === "qatar"
                    ? "Search by company name or ticker... (e.g. QNBK, QIBK, IQCD, QGTS, ORDS)"
                    : isSaudi
                    ? "Search by company name or ticker... (e.g. 2222, 1120, 2010, 7010, Aramco, Al Rajhi)"
                    : "Search by company name or ticker... (e.g. TMGH, SWDY, FWRY, COMI, ABUK)"
                }
                className={`w-full h-13 ${isAr ? "pr-12 pl-12" : "pl-12 pr-12"} rounded-2xl bg-white dark:bg-zinc-800 border-2 border-zinc-300 dark:border-zinc-700 text-zinc-900 dark:text-white placeholder:text-zinc-400 font-bold text-sm sm:text-base focus:outline-none focus:border-emerald-500 dark:focus:border-emerald-400 shadow-sm transition-all`}
              />
              {search && (
                <button
                  type="button"
                  onClick={() => setSearch("")}
                  className={`absolute ${isAr ? "left-4" : "right-4"} p-1.5 rounded-full hover:bg-zinc-200 dark:hover:bg-zinc-700 text-zinc-400 hover:text-zinc-700 dark:hover:text-white transition-colors cursor-pointer`}
                  title={isAr ? "مسح البحث" : "Clear search"}
                >
                  <X className="w-4 h-4" />
                </button>
              )}
            </div>

            {/* Quick Chips */}
            <div className="flex items-center gap-2 mt-2.5 overflow-x-auto pb-1 text-xs">
              <span className="text-zinc-500 dark:text-zinc-400 font-bold shrink-0">
                {isAr ? "⚡ بحث سريع:" : "⚡ Popular:"}
              </span>
              {popularSearchSymbols.map((sym) => (
                <button
                  key={sym}
                  type="button"
                  onClick={() => setSearch(sym)}
                  className={`px-2.5 py-1 rounded-lg border font-mono font-bold transition-colors cursor-pointer ${
                    search.toUpperCase() === sym
                      ? "bg-emerald-500 text-white border-emerald-600"
                      : "bg-zinc-100 dark:bg-zinc-800 text-zinc-700 dark:text-zinc-300 border-zinc-200 dark:border-zinc-700 hover:border-emerald-500"
                  }`}
                >
                  {sym}
                </button>
              ))}
              {search && (
                <span className="text-emerald-600 dark:text-emerald-400 font-bold shrink-0 ms-2">
                  {isAr ? `(عثرنا على ${filteredStocks.length} سهم مطابقة)` : `(${filteredStocks.length} matches)`}
                </span>
              )}
            </div>
          </div>
        </div>
      </section>

      {/* Main Content Container */}
      <main className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 pt-8 space-y-8">
        {/* KPI Stats Grid */}
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 sm:gap-4">
          <div className="p-4 sm:p-5 rounded-2xl bg-white dark:bg-zinc-900 border-2 border-zinc-200 dark:border-zinc-800 shadow-sm space-y-1">
            <div className="flex items-center justify-between text-xs font-bold text-zinc-500 dark:text-zinc-400">
              <span>{isAr ? "إجمالي الأسهم المقيمة" : "Total Stocks Evaluated"}</span>
              <Layers className="w-4 h-4 text-zinc-400" />
            </div>
            <div className="text-2xl sm:text-3xl font-black font-mono text-zinc-900 dark:text-white">
              {report?.stocks.length ?? 0}
            </div>
            <div className="text-[11px] text-zinc-500 dark:text-zinc-400 font-medium">
              {isAr ? "مكيشة يومياً بعد التشغيل الثاني" : "Cached daily after 2nd run"}
            </div>
          </div>

          <div
            onClick={() => {
              setStatusFilter("undervalued");
              setQuickPreset("all");
            }}
            className="p-4 sm:p-5 rounded-2xl bg-emerald-50 dark:bg-emerald-950/20 border-2 border-emerald-300 dark:border-emerald-800/60 shadow-sm space-y-1 cursor-pointer hover:border-emerald-500 transition-colors"
          >
            <div className="flex items-center justify-between text-xs font-bold text-emerald-700 dark:text-emerald-400">
              <span>{isAr ? "أقل من السعر العادل (فرص رخص)" : "Undervalued (Bargains)"}</span>
              <TrendingUp className="w-4 h-4" />
            </div>
            <div className="text-2xl sm:text-3xl font-black font-mono text-emerald-600 dark:text-emerald-400">
              {ratedStocks.filter((stock) => stock.status === "undervalued").length}
            </div>
            <div className="text-[11px] text-emerald-700 dark:text-emerald-400 font-medium">
              {isAr ? "تتداول بخصم +15% أو أكثر عن قيمتها" : "Trading at >15% discount to fair value"}
            </div>
          </div>

          <div
            onClick={() => {
              setStatusFilter("fair");
              setQuickPreset("all");
            }}
            className="p-4 sm:p-5 rounded-2xl bg-amber-50 dark:bg-amber-950/20 border-2 border-amber-300 dark:border-amber-800/60 shadow-sm space-y-1 cursor-pointer hover:border-amber-500 transition-colors"
          >
            <div className="flex items-center justify-between text-xs font-bold text-amber-700 dark:text-amber-400">
              <span>{isAr ? "في النطاق العادل" : "In Fair Range"}</span>
              <CheckCircle2 className="w-4 h-4" />
            </div>
            <div className="text-2xl sm:text-3xl font-black font-mono text-amber-600 dark:text-amber-400">
              {ratedStocks.filter((stock) => stock.status === "fair").length}
            </div>
            <div className="text-[11px] text-amber-700 dark:text-amber-400 font-medium">
              {isAr ? "قريبة من قيمتها العادلة (-12% إلى +15%)" : "Close to fair value (-12% to +15%)"}
            </div>
          </div>

          <div
            onClick={() => {
              setStatusFilter("overvalued");
              setQuickPreset("all");
            }}
            className="p-4 sm:p-5 rounded-2xl bg-rose-50 dark:bg-rose-950/20 border-2 border-rose-300 dark:border-rose-800/60 shadow-sm space-y-1 cursor-pointer hover:border-rose-500 transition-colors"
          >
            <div className="flex items-center justify-between text-xs font-bold text-rose-700 dark:text-rose-400">
              <span>{isAr ? "أعلى من السعر العادل (متضخم)" : "Overvalued (Premium)"}</span>
              <AlertTriangle className="w-4 h-4" />
            </div>
            <div className="text-2xl sm:text-3xl font-black font-mono text-rose-600 dark:text-rose-400">
              {ratedStocks.filter((stock) => stock.status === "overvalued").length}
            </div>
            <div className="text-[11px] text-rose-700 dark:text-rose-400 font-medium">
              {isAr ? "تتداول بعلاوة سعرية تتجاوز قيمتها العادلة" : "Trading at significant premium"}
            </div>
          </div>
        </div>

        {/* 📌 Institutional Methodology & Broker Research Comparison Disclosure */}
        <div className="p-5 sm:p-6 rounded-3xl bg-gradient-to-r from-emerald-500/10 via-teal-500/5 to-indigo-500/10 border-2 border-emerald-500/30 dark:border-emerald-500/20 space-y-3">
          <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
            <div className="flex items-center gap-2.5">
              <div className="p-2 rounded-xl bg-emerald-500 text-white shrink-0">
                <BookOpen className="w-5 h-5" />
              </div>
              <div>
                <h3 className="text-sm sm:text-base font-black text-zinc-950 dark:text-white">
                  {isAr
                    ? "📌 الفارق بين السعر العادل الكمي المحافظ وأهداف بحوث بنوك الاستثمار (DCF Targets)"
                    : "📌 Difference Between Quantitative Fair Value and Broker DCF Targets"}
                </h3>
                <p className="text-xs text-zinc-500 dark:text-zinc-400">
                  {isAr
                    ? market === "uae"
                      ? "دليل توضيحي يفسر سبب اختلاف الأرقام المحافظة عن تقارير بيوت الخبرة (أبوظبي الأول للأوراق المالية، الإمارات دبي الوطني كابيتال، أرقام كابيتال)"
                      : market === "qatar"
                      ? "دليل توضيحي يفسر سبب اختلاف الأرقام المحافظة عن تقارير بيوت الخبرة (QNB للخدمات المالية، المجموعة للأوراق المالية)"
                      : isSaudi
                      ? "دليل توضيحي يفسر سبب اختلاف الأرقام المحافظة عن تقارير بيوت الخبرة (الراجحي المالية، الأهلي المالية، الجزيرة كابيتال)"
                      : "دليل توضيحي يفسر سبب اختلاف الأرقام المحافظة عن تقارير بلتون، هيرميس، وسي آي كابيتال"
                    : market === "uae"
                    ? "Why our valuation numbers differ from broker reports (FAB Securities, Emirates NBD Capital, Arqaam Capital)"
                    : market === "qatar"
                    ? "Why our valuation numbers differ from broker reports (QNB Financial Services, The Group Securities)"
                    : isSaudi
                    ? "Why our valuation numbers differ from broker reports (Al Rajhi Capital, SNB Capital, AlJazira Capital)"
                    : "Why our valuation numbers differ from broker reports (Beltone, Hermes, CI Capital)"}
                </p>
              </div>
            </div>
            <div className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-white dark:bg-zinc-800 border border-zinc-200 dark:border-zinc-700 text-zinc-700 dark:text-zinc-300 text-xs font-mono font-bold shrink-0">
              <ShieldCheck className="w-3.5 h-3.5 text-emerald-500" />
              <span>{isAr ? "استثمار القيمة المحافظ (Value Investing)" : "Conservative Value Model"}</span>
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-3 pt-2 text-xs leading-relaxed text-zinc-600 dark:text-zinc-300">
            <div className="p-3.5 rounded-2xl bg-white/80 dark:bg-zinc-900/80 border border-emerald-500/20 space-y-1.5">
              <div className="font-bold text-emerald-700 dark:text-emerald-400 flex items-center gap-1.5">
                <CheckCircle2 className="w-4 h-4 shrink-0" />
                <span>{isAr ? "السعر العادل في منصتنا (Quantitative Fair Value):" : "Platform Model (Quantitative):"}</span>
              </div>
              <p>
                {isAr
                  ? "يعتمد على أرقام القوائم المالية التاريخية المدققة (ربحية السهم المحققة EPS والقيمة الدفترية BVPS) ومضاعفات القطاع ونموذج بنجامين جراهام. هدفه هو 'حماية رأس المال' وتوفير هامش أمان حقيقي يمنع الشراء عند قمم الأسعار المتضخمة."
                  : "Based on audited trailing financial results (EPS, BVPS, Sector Median Multiples, and Benjamin Graham formula). Built for capital preservation and true margin of safety against inflated peaks."}
              </p>
            </div>

            <div className="p-3.5 rounded-2xl bg-white/80 dark:bg-zinc-900/80 border border-indigo-500/20 space-y-1.5">
              <div className="font-bold text-indigo-700 dark:text-indigo-400 flex items-center gap-1.5">
                <Info className="w-4 h-4 shrink-0" />
                <span>{isAr ? "مستهدفات بنوك الاستثمار والإنترنت (Broker Targets):" : "Broker Target Prices (Internet):"}</span>
              </div>
              <p>
                {isAr
                  ? market === "uae"
                    ? "تعتمد على نماذج التدفقات النقدية المستقبلية (DCF) لـ 5 إلى 10 سنوات قادمة وتفترض إدراج عقود وتوسعات عقارية ومشاريع بنية تحتية ضخمة لم تتحقق بعد (مثل مشاريع إعمار والدار وأدنوك)، وتختلف بيوت البحوث نفسها اختلافاً شاسعاً فيما بينها."
                    : market === "qatar"
                    ? "تعتمد على نماذج التدفقات النقدية المستقبلية (DCF) لـ 5 إلى 10 سنوات قادمة وتفترض إدراج توسعات الطاقة ومشاريع الغاز المسال والبنية التحتية طويلة الأجل، وتختلف بيوت البحوث نفسها اختلافاً شاسعاً فيما بينها."
                    : isSaudi
                    ? "تعتمد على نماذج التدفقات النقدية المستقبلية (DCF) لـ 5 إلى 10 سنوات قادمة وتفترض إدراج عقود ومشاريع كبرى لم تتحقق بعد (مثل توسعات رؤية 2030 ومشاريع الطاقة العملاقة)، وتختلف بيوت البحوث نفسها اختلافاً شاسعاً فيما بينها."
                    : "تعتمد على نماذج التدفقات النقدية المستقبلية (DCF) لـ 5 إلى 10 سنوات قادمة وتفترض إدراج صفقات وتوسعات كبرى لم تتحقق بعد (مثل مشروع رأس الحكمة لطلعت مصطفى، وتوسعات مراكز البيانات للسويدي)، وتختلف بيوت البحوث نفسها اختلافا شاسعاً فيما بينها."
                  : market === "uae"
                  ? "Broker targets (FAB Securities, Arqaam Capital) use forward DCF models for 5-10 years projecting future expansion cash flows. Broker houses also frequently diverge significantly among themselves."
                  : market === "qatar"
                  ? "Broker targets (QNB Financial Services, The Group Securities) use forward DCF models for 5-10 years projecting future LNG and energy expansion cash flows. Broker houses also frequently diverge significantly among themselves."
                  : isSaudi
                  ? "Broker targets (Al Rajhi Capital, SNB Capital) use forward DCF models for 5-10 years projecting future expansion cash flows. Broker houses also frequently diverge significantly among themselves."
                  : "Broker targets (Beltone, Hermes, CI Capital) use forward DCF models for 5-10 years projecting future expansion cash flows (e.g. Ras El Hekma for TMGH). Broker houses also frequently diverge significantly among themselves."}
              </p>
            </div>
          </div>
        </div>

        {/* 📊 Interactive Valuation Chart (الشارت التفاعلي للخريطة السعرية) */}
        <section className="bg-white dark:bg-zinc-900 border-2 border-zinc-200 dark:border-zinc-800 rounded-3xl p-5 sm:p-7 shadow-sm space-y-6">
          <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 border-b-2 border-zinc-100 dark:border-zinc-800 pb-5">
            <div>
              <div className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full bg-emerald-500/10 border border-emerald-500/30 text-emerald-700 dark:text-emerald-400 text-xs font-bold mb-1.5">
                <BarChart3 className="w-3.5 h-3.5" />
                <span>{isAr ? "تحليل مرئي تفاعلي" : "Interactive Visualizer"}</span>
              </div>
              <h2 className="text-lg sm:text-2xl font-black text-zinc-950 dark:text-white">
                {isAr
                  ? `الشارت التفاعلي لخريطة السعر العادل في ${
                      market === "uae"
                        ? "الأسواق الإماراتية (DFM/ADX)"
                        : market === "qatar"
                        ? "بورصة قطر (QSE)"
                        : isSaudi
                        ? "السوق السعودي (تاسي)"
                        : "البورصة المصرية"
                    }`
                  : `Interactive ${
                      market === "uae"
                        ? "UAE (DFM/ADX)"
                        : market === "qatar"
                        ? "Qatar (QSE)"
                        : isSaudi
                        ? "TASI"
                        : "EGX"
                    } Fair Value Map & Valuation Inspector`}
              </h2>
              <p className="text-xs sm:text-sm text-zinc-500 dark:text-zinc-400 mt-1">
                {isAr
                  ? "اضغط على أي سهم أو شريحة تقييم في الشارت لعرض معادلاته الحسابية أو فلترة القائمة مباشرة"
                  : "Click any stock or spectrum zone in the chart to inspect its mathematical formula and filter"}
              </p>
            </div>

            {/* Chart Mode Tabs */}
            <div className="inline-flex p-1 rounded-xl bg-zinc-100 dark:bg-zinc-800 border border-zinc-300 dark:border-zinc-700 shrink-0">
              <button
                type="button"
                onClick={() => setChartTab("bars")}
                className={`px-3 py-1.5 rounded-lg text-xs font-bold transition-all cursor-pointer ${
                  chartTab === "bars"
                    ? "bg-white dark:bg-zinc-900 text-emerald-600 dark:text-emerald-400 shadow-sm border border-zinc-200 dark:border-zinc-700"
                    : "text-zinc-600 dark:text-zinc-400 hover:text-zinc-900 dark:hover:text-white"
                }`}
              >
                {isAr ? "⚖️ مقارنة الأسهم (تحت العادل vs فوق العادل)" : "⚖️ Undervalued vs Overvalued"}
              </button>
              <button
                type="button"
                onClick={() => setChartTab("zones")}
                className={`px-3 py-1.5 rounded-lg text-xs font-bold transition-all cursor-pointer ${
                  chartTab === "zones"
                    ? "bg-white dark:bg-zinc-900 text-emerald-600 dark:text-emerald-400 shadow-sm border border-zinc-200 dark:border-zinc-700"
                    : "text-zinc-600 dark:text-zinc-400 hover:text-zinc-900 dark:hover:text-white"
                }`}
              >
                {isAr
                  ? `📊 توزيع شرائح السوق (${report?.summary?.totalEvaluated ?? 0} سهم)`
                  : `📊 Market Spectrum (${report?.summary?.totalEvaluated ?? 0} Stocks)`}
              </button>
            </div>
          </div>

          {ratedStocks.length === 0 ? (
            <p role="status" className="text-sm text-zinc-600 dark:text-zinc-300">
              {isAr ? "لا توجد تقديرات أساسية موثّقة للمقارنة." : "No supported fundamental estimates to compare."}
            </p>
          ) : chartTab === "bars" ? (
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
              {/* Selected Stock Live Inspector Box */}
              <div className="lg:col-span-5 bg-zinc-50 dark:bg-zinc-800/60 border-2 border-zinc-200 dark:border-zinc-700 rounded-2xl p-5 space-y-4">
                <div className="flex items-center justify-between border-b border-zinc-200 dark:border-zinc-700 pb-3">
                  <div className="flex items-center gap-2">
                    <span className="px-2 py-0.5 rounded-md bg-zinc-200 dark:bg-zinc-700 font-mono text-xs font-black text-zinc-900 dark:text-white">
                      {selectedChartStock?.symbol ||
                        (market === "uae"
                          ? "EMAAR"
                          : market === "qatar"
                          ? "QNBK"
                          : isSaudi
                          ? "2222"
                          : "COMI")}
                    </span>
                    <span className="text-xs text-zinc-500 dark:text-zinc-400">
                      {selectedChartStock?.sectorAr}
                    </span>
                  </div>
                  <Link
                    prefetch={false}
                    href={`/stocks/${(
                      selectedChartStock?.symbol ||
                      (market === "uae"
                        ? "EMAAR"
                        : market === "qatar"
                        ? "QNBK"
                        : isSaudi
                        ? "2222"
                        : "COMI")
                    ).toLowerCase()}`}
                    className="inline-flex items-center gap-1 text-xs font-bold text-emerald-600 dark:text-emerald-400 hover:underline"
                  >
                    <span>{isAr ? "صفحة السهم" : "View Stock"}</span>
                    <ArrowUpRight className="w-3.5 h-3.5" />
                  </Link>
                </div>

                <div>
                  <div className="text-lg font-black text-zinc-950 dark:text-white">
                    {isAr ? selectedChartStock?.nameAr : selectedChartStock?.nameEn || selectedChartStock?.nameAr}
                  </div>
                  <div className="text-xs text-zinc-500 dark:text-zinc-400 font-mono">
                    {selectedChartStock?.nameEn}
                  </div>
                </div>

                <div className="grid grid-cols-2 gap-3 pt-1">
                  <div className="p-3 rounded-xl bg-white dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-700">
                    <div className="text-[11px] text-zinc-500 dark:text-zinc-400 font-medium">
                      {isAr ? "سعر الإغلاق الحالي" : "Current Price"}
                    </div>
                    <div className="text-xl font-black font-mono text-zinc-950 dark:text-white mt-0.5">
                      {formatTradingPrice(selectedChartStock?.currentPrice)} {selectedChartStock?.currencySymbol || curr}
                    </div>
                  </div>

                  <div className="p-3 rounded-xl bg-white dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-700">
                    <div className="text-[11px] text-zinc-500 dark:text-zinc-400 font-medium">
                      {isAr ? "تقدير النموذج (مش هدف سعري)" : "Model Estimate (Not a Price Target)"}
                    </div>
                    <div className="text-xl font-black font-mono text-emerald-600 dark:text-emerald-400 mt-0.5">
                      {selectedChartStock && hasSupportedValuation(selectedChartStock) ? `${formatTradingPrice(selectedChartStock.fairValue)} ${selectedChartStock.currencySymbol || curr}` : "—"}
                    </div>
                  </div>
                </div>

                {/* Upside Badge */}
                <div
                  className={`p-3 rounded-xl border flex items-center justify-between text-xs font-bold ${
                    (selectedChartStock?.upsidePct || 0) >= 0
                      ? "bg-emerald-50 dark:bg-emerald-950/30 border-emerald-300 dark:border-emerald-800 text-emerald-700 dark:text-emerald-300"
                      : "bg-rose-50 dark:bg-rose-950/30 border-rose-300 dark:border-rose-800 text-rose-700 dark:text-rose-300"
                  }`}
                >
                  <span>{isAr ? "نسبة التقييم للسعر العادل:" : "Valuation to Fair Value:"}</span>
                  <span className="font-mono text-sm font-black">
                    {selectedChartStock && hasSupportedValuation(selectedChartStock) ? `${selectedChartStock.upsidePct >= 0 ? "+" : ""}${selectedChartStock.upsidePct.toFixed(2)}%` : "—"}
                  </span>
                </div>

                {/* Calculation Details */}
                <div className="space-y-2 pt-2 border-t border-zinc-200 dark:border-zinc-700 text-xs">
                  <div className="flex items-center gap-1.5 text-zinc-700 dark:text-zinc-300 font-bold">
                    <Calculator className="w-3.5 h-3.5 text-emerald-500" />
                    <span>
                      {isAr ? "طريقة الحسبة" : "Calculation Method"}:{" "}
                      <span className="text-emerald-600 dark:text-emerald-400">
                        ({selectedChartStock?.modelLabelAr})
                      </span>
                    </span>
                  </div>
                  <div className="p-2.5 rounded-lg bg-zinc-100 dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-700/60 font-mono text-[11px] text-zinc-600 dark:text-zinc-300 break-words leading-relaxed">
                    {selectedChartStock?.formulaSubstitutionAr ||
                      selectedChartStock?.formulaEquationAr ||
                      (selectedChartStock && hasSupportedValuation(selectedChartStock)
                        ? "حساب مرجح للبيانات المالية" : "لا توجد قيمة عادلة موثقة")}
                  </div>

                  {selectedChartStock?.formulaStepsAr?.map((step, idx) => (
                    <div
                      key={idx}
                      className="text-[11px] text-zinc-600 dark:text-zinc-400 leading-relaxed ps-2 border-s-2 border-emerald-500/40"
                    >
                      {step}
                    </div>
                  ))}
                </div>
              </div>

              {/* Side by Side Bar Charts */}
              <div className="lg:col-span-7 grid grid-cols-1 md:grid-cols-2 gap-4">
                {/* Undervalued column */}
                <div className="space-y-3">
                  <div className="flex items-center justify-between text-xs font-bold text-emerald-600 dark:text-emerald-400 border-b border-zinc-200 dark:border-zinc-800 pb-2">
                    <span className="flex items-center gap-1">
                      <TrendingUp className="w-3.5 h-3.5" />
                      <span>{isAr ? "أكبر الأسهم خصماً (تحت السعر العادل)" : "Top Undervalued (Discount)"}</span>
                    </span>
                    <span className="text-[11px] text-zinc-400">
                      {isAr ? "السعر الحالي / العادل" : "Current / Target"}
                    </span>
                  </div>

                  <div className="space-y-2">
                    {topUndervaluedStocks.map((s) => {
                      const isSelected = selectedChartStock?.symbol === s.symbol;
                      const barWidth = Math.min(100, Math.max(15, s.upsidePct));
                      return (
                        <div
                          key={s.symbol}
                          onClick={() => setSelectedChartSymbol(s.symbol)}
                          className={`p-2.5 rounded-xl border transition-all cursor-pointer ${
                            isSelected
                              ? "bg-emerald-50 dark:bg-emerald-950/40 border-emerald-500 shadow-sm"
                              : "bg-zinc-50 dark:bg-zinc-800/40 border-zinc-200 dark:border-zinc-800 hover:border-emerald-400 dark:hover:border-emerald-600"
                          }`}
                        >
                          <div className="flex items-center justify-between text-xs mb-1.5">
                            <div className="flex items-center gap-1.5">
                              <span className="font-mono font-bold text-zinc-950 dark:text-white">
                                {s.symbol}
                              </span>
                              <span className="text-zinc-500 dark:text-zinc-400 text-[11px] truncate max-w-[120px]">
                                {isAr ? s.nameAr : s.nameEn || s.nameAr}
                              </span>
                            </div>
                            <span className="font-mono font-black text-emerald-600 dark:text-emerald-400 text-xs">
                              +{s.upsidePct.toFixed(1)}%
                            </span>
                          </div>

                          {/* Bar */}
                          <div className="w-full bg-zinc-200 dark:bg-zinc-700/60 h-2 rounded-full overflow-hidden">
                            <div
                              className="bg-emerald-500 h-full rounded-full transition-all duration-500"
                              style={{ width: `${barWidth}%` }}
                            />
                          </div>

                          <div className="flex items-center justify-between text-[10px] text-zinc-500 dark:text-zinc-400 mt-1.5 font-mono">
                            <span>{isAr ? "الحالي:" : "Cur:"} {formatTradingPrice(s.currentPrice)} {s.currencySymbol || curr}</span>
                            <span className="text-emerald-600 dark:text-emerald-400 font-bold">
                              {isAr ? "العادل:" : "Fair:"} {formatTradingPrice(s.fairValue)} {s.currencySymbol || curr}
                            </span>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>

                {/* Overvalued column */}
                <div className="space-y-3">
                  <div className="flex items-center justify-between text-xs font-bold text-rose-600 dark:text-rose-400 border-b border-zinc-200 dark:border-zinc-800 pb-2">
                    <span className="flex items-center gap-1">
                      <TrendingDown className="w-3.5 h-3.5" />
                      <span>{isAr ? "أكثر الأسهم علاوة (فوق السعر العادل)" : "Top Overvalued (Premium)"}</span>
                    </span>
                    <span className="text-[11px] text-zinc-400">
                      {isAr ? "السعر الحالي / العادل" : "Current / Target"}
                    </span>
                  </div>

                  <div className="space-y-2">
                    {topOvervaluedStocks.map((s) => {
                      const isSelected = selectedChartStock?.symbol === s.symbol;
                      const barWidth = Math.min(100, Math.max(15, Math.abs(s.upsidePct)));
                      return (
                        <div
                          key={s.symbol}
                          onClick={() => setSelectedChartSymbol(s.symbol)}
                          className={`p-2.5 rounded-xl border transition-all cursor-pointer ${
                            isSelected
                              ? "bg-rose-50 dark:bg-rose-950/40 border-rose-500 shadow-sm"
                              : "bg-zinc-50 dark:bg-zinc-800/40 border-zinc-200 dark:border-zinc-800 hover:border-rose-400 dark:hover:border-rose-600"
                          }`}
                        >
                          <div className="flex items-center justify-between text-xs mb-1.5">
                            <div className="flex items-center gap-1.5">
                              <span className="font-mono font-bold text-zinc-950 dark:text-white">
                                {s.symbol}
                              </span>
                              <span className="text-zinc-500 dark:text-zinc-400 text-[11px] truncate max-w-[120px]">
                                {isAr ? s.nameAr : s.nameEn || s.nameAr}
                              </span>
                            </div>
                            <span className="font-mono font-black text-rose-600 dark:text-rose-400 text-xs">
                              {s.upsidePct.toFixed(1)}%
                            </span>
                          </div>

                          {/* Bar */}
                          <div className="w-full bg-zinc-200 dark:bg-zinc-700/60 h-2 rounded-full overflow-hidden">
                            <div
                              className="bg-rose-500 h-full rounded-full transition-all duration-500"
                              style={{ width: `${barWidth}%` }}
                            />
                          </div>

                          <div className="flex items-center justify-between text-[10px] text-zinc-500 dark:text-zinc-400 mt-1.5 font-mono">
                            <span>{isAr ? "الحالي:" : "Cur:"} {formatTradingPrice(s.currentPrice)} {s.currencySymbol || curr}</span>
                            <span className="text-rose-600 dark:text-rose-400 font-bold">
                              {isAr ? "العادل:" : "Fair:"} {formatTradingPrice(s.fairValue)} {s.currencySymbol || curr}
                            </span>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              </div>
            </div>
          ) : (
            /* Valuation Spectrum Zones View */
            <div className="space-y-6">
              {/* Stacked Spectrum Bar */}
              <div className="space-y-2">
                <div className="flex items-center justify-between text-xs font-bold text-zinc-500 dark:text-zinc-400">
                  <span>
                    {isAr
                      ? `طيف توزيع أسهم ${
                          market === "uae"
                            ? "الأسواق الإماراتية (DFM/ADX)"
                            : market === "qatar"
                            ? "بورصة قطر (QSE)"
                            : isSaudi
                            ? "السوق السعودي (تاسي)"
                            : "البورصة المصرية"
                        } الكامل (${report?.summary?.totalEvaluated ?? 0} سهماً):`
                      : `Full ${
                          market === "uae"
                            ? "UAE"
                            : market === "qatar"
                            ? "QSE"
                            : isSaudi
                            ? "TASI"
                            : "EGX"
                        } Valuation Distribution Spectrum (${report?.summary?.totalEvaluated ?? 0} Stocks):`}
                  </span>
                  <span>{isAr ? "اضغط على أي شريحة لتطبيق الفلتر فوراً" : "Click any segment to filter list"}</span>
                </div>
                <div className="h-6 rounded-xl overflow-hidden flex bg-zinc-200 dark:bg-zinc-800 p-0.5 border border-zinc-300 dark:border-zinc-700 gap-0.5">
                  {valuationZones.map((z) => (
                    <div
                      key={z.id}
                      onClick={z.onClick}
                      title={`${z.label}: ${z.count} (${z.pct}%)`}
                      className={`${z.color} h-full transition-all hover:opacity-80 cursor-pointer first:rounded-s-lg last:rounded-e-lg relative group`}
                      style={{ width: `${z.pct}%` }}
                    />
                  ))}
                </div>
              </div>

              {/* Cards Grid for 5 Zones */}
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
                {valuationZones.map((z) => (
                  <div
                    key={z.id}
                    onClick={z.onClick}
                    className="p-4 rounded-2xl bg-zinc-50 dark:bg-zinc-800/50 border-2 border-zinc-200 dark:border-zinc-700/70 hover:border-emerald-500 transition-all cursor-pointer space-y-1.5"
                  >
                    <div className="flex items-center gap-2">
                      <span className={`w-2.5 h-2.5 rounded-full ${z.color}`} />
                      <span className="text-xs font-bold text-zinc-900 dark:text-white truncate">
                        {z.shortLabel}
                      </span>
                    </div>
                    <div className={`text-2xl font-black font-mono ${z.textColor}`}>
                      {z.count}
                    </div>
                    <div className="text-[11px] text-zinc-500 dark:text-zinc-400">
                      {isAr ? `يمثل ${z.pct}% من البورصة` : `${z.pct}% of market`}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </section>

        {/* 🎛️ Filters & Control Bar */}
        <section className="bg-white dark:bg-zinc-900 border-2 border-zinc-200 dark:border-zinc-800 rounded-3xl p-5 shadow-sm space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-4">
            {/* Quick Filter Pills */}
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs font-bold text-zinc-500 dark:text-zinc-400 me-1">
                <Filter className="w-3.5 h-3.5 inline me-1" />
                {isAr ? "فلاتر سريعة:" : "Quick Filters:"}
              </span>

              <button
                type="button"
                onClick={() => {
                  setQuickPreset("all");
                  setStatusFilter("all");
                }}
                className={`px-3 py-1.5 rounded-xl text-xs font-bold border transition-colors cursor-pointer ${
                  quickPreset === "all" && statusFilter === "all"
                    ? "bg-zinc-950 dark:bg-white text-white dark:text-zinc-950 border-zinc-950 dark:border-white shadow-sm"
                    : "bg-zinc-100 dark:bg-zinc-800 text-zinc-700 dark:text-zinc-300 border-zinc-200 dark:border-zinc-700 hover:border-zinc-400"
                }`}
              >
                {isAr
                  ? `الكل (${report?.summary?.totalEvaluated ?? 0} سهم)`
                  : `All (${report?.summary?.totalEvaluated ?? 0} Stocks)`}
              </button>

              <button
                type="button"
                onClick={() => {
                  setQuickPreset("deep_discount");
                  setStatusFilter("undervalued");
                }}
                className={`px-3 py-1.5 rounded-xl text-xs font-bold border transition-colors cursor-pointer flex items-center gap-1 ${
                  quickPreset === "deep_discount"
                    ? "bg-emerald-600 text-white border-emerald-700 shadow-sm"
                    : "bg-emerald-50 dark:bg-emerald-950/30 text-emerald-700 dark:text-emerald-400 border-emerald-200 dark:border-emerald-800 hover:border-emerald-400"
                }`}
              >
                <Flame className="w-3.5 h-3.5" />
                <span>{isAr ? "خصم عميق (>25%)" : "Deep Discount (>25%)"}</span>
              </button>

              <button
                type="button"
                onClick={() => {
                  setQuickPreset("graham_only");
                  setStatusFilter("all");
                }}
                className={`px-3 py-1.5 rounded-xl text-xs font-bold border transition-colors cursor-pointer flex items-center gap-1 ${
                  quickPreset === "graham_only"
                    ? "bg-indigo-600 text-white border-indigo-700 shadow-sm"
                    : "bg-indigo-50 dark:bg-indigo-950/30 text-indigo-700 dark:text-indigo-400 border-indigo-200 dark:border-indigo-800 hover:border-indigo-400"
                }`}
              >
                <BookOpen className="w-3.5 h-3.5" />
                <span>{isAr ? "معادلة جراهام فقط" : "Graham Model Only"}</span>
              </button>

              <button
                type="button"
                onClick={() => {
                  setQuickPreset("low_rsi_undervalued");
                  setStatusFilter("undervalued");
                }}
                className={`px-3 py-1.5 rounded-xl text-xs font-bold border transition-colors cursor-pointer flex items-center gap-1 ${
                  quickPreset === "low_rsi_undervalued"
                    ? "bg-teal-600 text-white border-teal-700 shadow-sm"
                    : "bg-teal-50 dark:bg-teal-950/30 text-teal-700 dark:text-teal-400 border-teal-200 dark:border-teal-800 hover:border-teal-400"
                }`}
              >
                <TrendingUp className="w-3.5 h-3.5" />
                <span>{isAr ? "رخيص + تشبع بيعي (RSI<45)" : "Oversold & Cheap (RSI<45)"}</span>
              </button>

              <button
                type="button"
                onClick={() => setShariaOnly((prev) => !prev)}
                className={`px-3 py-1.5 rounded-xl text-xs font-bold border transition-colors cursor-pointer flex items-center gap-1 ${
                  shariaOnly
                    ? "bg-emerald-600 text-white border-emerald-700 shadow-sm"
                    : "bg-zinc-100 dark:bg-zinc-800 text-zinc-700 dark:text-zinc-300 border-zinc-200 dark:border-zinc-700 hover:border-emerald-400"
                }`}
              >
                <ShieldCheck className="w-3.5 h-3.5" />
                <span>
                  {market === "uae"
                    ? isAr
                      ? "أسهم الشريعة (الإمارات)"
                      : "UAE Sharia Only"
                    : market === "qatar"
                    ? isAr
                      ? "أسهم الشريعة (قطر)"
                      : "Qatar Sharia Only"
                    : isSaudi
                    ? isAr
                      ? "أسهم الشريعة (تاسي)"
                      : "TASI Sharia Only"
                    : isAr
                    ? "أسهم الشريعة (EGX33)"
                    : "EGX33 Sharia Only"}
                </span>
              </button>
            </div>

            {/* Dropdowns (Sector & Sorting) */}
            <div className="flex items-center gap-3 w-full sm:w-auto">
              {/* Sector */}
              <select
                value={sectorFilter}
                onChange={(e) => setSectorFilter(e.target.value)}
                className="h-10 px-3 rounded-xl bg-zinc-100 dark:bg-zinc-800 border-2 border-zinc-300 dark:border-zinc-700 text-xs font-bold text-zinc-900 dark:text-white focus:outline-none focus:border-emerald-500"
              >
                <option value="all">{isAr ? "جميع القطاعات" : "All Sectors"}</option>
                {sectors.map((sec) => (
                  <option key={sec} value={sec}>
                    {sec}
                  </option>
                ))}
              </select>

              {/* Sorting */}
              <select
                value={sortBy}
                onChange={(e: any) => setSortBy(e.target.value)}
                className="h-10 px-3 rounded-xl bg-zinc-100 dark:bg-zinc-800 border-2 border-zinc-300 dark:border-zinc-700 text-xs font-bold text-zinc-900 dark:text-white focus:outline-none focus:border-emerald-500"
              >
                <option value="upside_desc">{isAr ? "الأعلى خصماً (أرخص الأسهم)" : "Highest Upside (Cheapest)"}</option>
                <option value="upside_asc">{isAr ? "الأكثر تضخماً (أعلى علاوة)" : "Most Overvalued"}</option>
                <option value="pe_asc">{isAr ? "أقل مكرر ربحية P/E" : "Lowest P/E"}</option>
                <option value="pb_asc">{isAr ? "أقل مضاعف دفتري P/B" : "Lowest P/B"}</option>
                <option value="yield_desc">{isAr ? "أعلى عائد توزيع كوبون" : "Highest Dividend Yield"}</option>
              </select>
            </div>
          </div>
        </section>

        {/* 📋 Stock Cards Grid */}
        <section className="space-y-4">
          <div className="flex items-center justify-between text-xs font-bold text-zinc-500 dark:text-zinc-400">
            <span>
              {isAr
                ? `عرض ${displayedStocks.length} من إجمالي ${filteredStocks.length} سهم مطابق للفلاتر`
                : `Showing ${displayedStocks.length} of ${filteredStocks.length} matched stocks`}
            </span>
            {filteredStocks.length > 60 && !showAllRows && (
              <button
                type="button"
                onClick={() => setShowAllRows(true)}
                className="text-emerald-600 dark:text-emerald-400 font-bold hover:underline cursor-pointer"
              >
                {isAr ? "عرض باقي الأسهم كاملة (+200 سهم) ↓" : "Show all stocks (+200 stocks) ↓"}
              </button>
            )}
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
            {displayedStocks.map((stock) => (
              <StockValuationCard
                key={stock.symbol}
                stock={stock}
                isAr={isAr}
                isNonEgx={market !== "egx"}
                curr={curr}
              />
            ))}
          </div>

          {filteredStocks.length === 0 && (
            <div className="py-16 text-center rounded-3xl border-2 border-dashed border-zinc-300 dark:border-zinc-700 p-8 space-y-3">
              <Scale className="w-10 h-10 text-zinc-400 mx-auto" />
              <div className="text-base font-bold text-zinc-700 dark:text-zinc-300">
                {isAr ? "لا توجد أسهم مطابقة لشروط البحث والفلاتر المحددة" : "No stocks matched the search criteria"}
              </div>
              <button
                type="button"
                onClick={() => {
                  setSearch("");
                  setStatusFilter("all");
                  setSectorFilter("all");
                  setQuickPreset("all");
                  setShariaOnly(false);
                }}
                className="px-4 py-2 rounded-xl bg-emerald-500 text-white font-bold text-xs hover:bg-emerald-600 transition-colors cursor-pointer"
              >
                {isAr ? "إعادة ضبط جميع الفلاتر" : "Reset all filters"}
              </button>
            </div>
          )}
        </section>

        {/* 📖 Comprehensive Methodology Guide Section (دليل المنهجية) */}
        <section className="bg-white dark:bg-zinc-900 border-2 border-zinc-200 dark:border-zinc-800 rounded-3xl p-6 sm:p-8 shadow-sm space-y-6">
          <div className="border-b-2 border-zinc-100 dark:border-zinc-800 pb-4">
            <div className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full bg-indigo-500/10 border border-indigo-500/30 text-indigo-600 dark:text-indigo-400 text-xs font-bold mb-1.5">
              <BookOpen className="w-3.5 h-3.5" />
              <span>{isAr ? "شفافية الحساب والمنهجية العلمية" : "Scientific Valuation Methodology"}</span>
            </div>
            <h2 className="text-xl sm:text-2xl font-black text-zinc-950 dark:text-white">
              {isAr
                ? "دليل محرك التقييم المالي والكمي الثلاثي (3-Tier Engine)"
                : "The 3-Tier Fair Value Methodology Explained"}
            </h2>
            <p className="text-xs sm:text-sm text-zinc-500 dark:text-zinc-400 mt-1">
              {isAr
                ? "كيف يتم استخراج السعر العادل لكل سهم من بيانات القوائم المالية والتداول اليومية؟"
                : `How is the fair value calculated for each ${
                    market === "uae"
                      ? "UAE (DFM/ADX)"
                      : market === "qatar"
                      ? "Qatar (QSE)"
                      : isSaudi
                      ? "Saudi TASI"
                      : "Egyptian"
                  } stock from financial statements?`}
            </p>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
            <div className="p-5 rounded-2xl bg-zinc-50 dark:bg-zinc-800/50 border border-zinc-200 dark:border-zinc-700/80 space-y-3">
              <div className="inline-flex p-2.5 rounded-xl bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 font-bold text-sm">
                1️⃣ {isAr ? "المستوى الأول: نموذج جراهام" : "Tier 1: Graham Model"}
              </div>
              <h3 className="text-base font-black text-zinc-900 dark:text-white">
                {isAr ? "معادلة القيمة الجوهرية لبنجامين جراهام" : "Benjamin Graham Intrinsic Value"}
              </h3>
              <p className="text-xs text-zinc-600 dark:text-zinc-300 leading-relaxed font-mono">
                Fair Value = √(22.5 × EPS × BVPS)
              </p>
              <p className="text-xs text-zinc-500 dark:text-zinc-400 leading-relaxed">
                {isAr
                  ? "يطبق على الشركات ذات الأرباح التشغيلية وحقوق الملكية الموجبة، مدمجاً بوزن 50% مع مكررات القطاع لضمان صمام أمان سعري للمستثمر."
                  : "Applied to profitable companies with positive book value, blended 50% with sector median P/E & P/B."}
              </p>
            </div>

            <div className="p-5 rounded-2xl bg-zinc-50 dark:bg-zinc-800/50 border border-zinc-200 dark:border-zinc-700/80 space-y-3">
              <div className="inline-flex p-2.5 rounded-xl bg-indigo-500/10 text-indigo-600 dark:text-indigo-400 font-bold text-sm">
                2️⃣ {isAr ? "المستوى الثاني: مضاعفات القطاع" : "Tier 2: Sector Multiples"}
              </div>
              <h3 className="text-base font-black text-zinc-900 dark:text-white">
                {isAr ? "مكررات الربحية والقيمة الدفترية" : "P/E & P/B Sector Medians"}
              </h3>
              <p className="text-xs text-zinc-600 dark:text-zinc-300 leading-relaxed font-mono">
                Fair Value = EPS × Median_Sector_PE
              </p>
              <p className="text-xs text-zinc-500 dark:text-zinc-400 leading-relaxed">
                {isAr
                  ? `للشركات في مرحلة نمو أو إعادة هيكلة، نقارن ربحية السهم أو قيمته الدفترية بوسيط القطاع الفعلي في ${
                      market === "uae"
                        ? "الأسواق الإماراتية (دبي وأبوظبي)"
                        : market === "qatar"
                        ? "بورصة قطر"
                        : isSaudi
                        ? "السوق السعودي (تاسي)"
                        : "البورصة المصرية"
                    } (بنوك، عقارات، صناعة، خدمات).`
                  : `Benchmark against actual ${
                      market === "uae"
                        ? "UAE"
                        : market === "qatar"
                        ? "QSE"
                        : isSaudi
                        ? "TASI"
                        : "EGX"
                    } sector medians for companies with single positive metrics.`}
              </p>
            </div>

            <div className="p-5 rounded-2xl bg-zinc-50 dark:bg-zinc-800/50 border border-zinc-200 dark:border-zinc-700/80 space-y-3">
              <div className="inline-flex p-2.5 rounded-xl bg-teal-500/10 text-teal-600 dark:text-teal-400 font-bold text-sm">
                3️⃣ {isAr ? "المستوى الثالث: التوازن الكمي" : "Tier 3: Quant Equilibrium"}
              </div>
              <h3 className="text-base font-black text-zinc-900 dark:text-white">
                {isAr ? "توازن التكلفة والسيولة (VWAP + EMA)" : "Volume-Weighted Cost Balance"}
              </h3>
              <p className="text-xs text-zinc-600 dark:text-zinc-300 leading-relaxed font-mono">
                Fair Value = 0.6 × EMA200 + 0.4 × VWAP20
              </p>
              <p className="text-xs text-zinc-500 dark:text-zinc-400 leading-relaxed">
                {isAr
                  ? "للشركات حديثة القيد أو التي لم تنشر قوائمها المالية بعد، يعتمد المحرك على متوسط التكلفة المرجح بالسيولة لآخر 20 جلسة والمتوسط طويل الأجل."
                  : "For newly listed stocks without published fundamentals, blending VWAP20 and long-term EMA200."}
              </p>
            </div>
          </div>
        </section>
      </main>
    </div>
  );
}

function StockValuationCard({
  stock,
  isAr,
  isNonEgx,
  curr,
}: {
  stock: FairValueStockItem;
  isAr: boolean;
  isNonEgx: boolean;
  curr: string;
}) {
  const [openFormula, setOpenFormula] = useState(false);

  const rated = hasSupportedValuation(stock);
  const technical = stock.valuation_quality === "technical_only";
  const isPositive = stock.upsidePct >= 0;
  const isDeep = stock.upsidePct >= 25;
  const isOver = stock.upsidePct <= -12;

  return (
    <div className="rounded-2xl bg-white dark:bg-zinc-900 border-2 border-zinc-200 dark:border-zinc-800 p-5 space-y-4 hover:border-zinc-400 dark:hover:border-zinc-600 transition-all shadow-sm">
      {/* Header */}
      <div className="flex items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <span className="font-mono font-black text-sm text-zinc-950 dark:text-white">
              {stock.symbol}
            </span>
            {stock.isSharia && (
              <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-md bg-emerald-500/10 text-emerald-700 dark:text-emerald-400 text-[10px] font-bold">
                <ShieldCheck className="w-3 h-3" />
                <span>{isNonEgx ? (isAr ? "شرعي" : "Sharia") : "EGX33"}</span>
              </span>
            )}
            <span className="text-[11px] text-zinc-500 dark:text-zinc-400">
              {stock.sectorAr}
            </span>
          </div>
          <div className="text-sm font-bold text-zinc-900 dark:text-zinc-100 mt-1">
            {isAr ? stock.nameAr : stock.nameEn || stock.nameAr}
          </div>
        </div>

        {/* Status Badge */}
        <div
          className={`px-2.5 py-1 rounded-xl text-xs font-black shrink-0 ${
            !rated ? "bg-zinc-100 text-zinc-700 dark:bg-zinc-800 dark:text-zinc-200"
              : isDeep
              ? "bg-emerald-500 text-white"
              : isPositive
              ? "bg-emerald-100 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-300 border border-emerald-300 dark:border-emerald-800"
              : isOver
              ? "bg-rose-100 dark:bg-rose-950/60 text-rose-700 dark:text-rose-300 border border-rose-300 dark:border-rose-800"
              : "bg-amber-100 dark:bg-amber-950/60 text-amber-700 dark:text-amber-300 border border-amber-300 dark:border-amber-800"
          }`}
        >
          {rated ? `${isPositive ? "+" : ""}${stock.upsidePct.toFixed(1)}%` : isAr ? "غير مقيّم" : "Unrated"}
        </div>
      </div>

      {/* Prices Grid */}
      <div className="grid grid-cols-2 gap-3 p-3 rounded-xl bg-zinc-50 dark:bg-zinc-800/50 border border-zinc-200 dark:border-zinc-700/60">
        <div>
          <div className="text-[11px] text-zinc-500 dark:text-zinc-400 font-medium">
            {isAr ? "السعر الحالي" : "Current Price"}
          </div>
          <div className="text-lg font-black font-mono text-zinc-900 dark:text-white mt-0.5">
            {formatTradingPrice(stock.currentPrice)} {stock.currencySymbol || curr}
          </div>
        </div>

        <div>
          <div className="text-[11px] text-zinc-500 dark:text-zinc-400 font-medium">
            {rated ? (isAr ? "تقدير النموذج" : "Model Estimate") : technical ? (isAr ? "مرجع فني" : "Technical Benchmark") : (isAr ? "التقييم" : "Valuation")}
          </div>
          <div className="text-lg font-black font-mono text-emerald-600 dark:text-emerald-400 mt-0.5">
            {(rated || (technical && Number.isFinite(stock.fairValue) && stock.fairValue > 0)) ? `${formatTradingPrice(stock.fairValue)} ${stock.currencySymbol || curr}` : "—"}
          </div>
        </div>
      </div>

      <p className="text-[11px] text-zinc-600 dark:text-zinc-300">
        {rated ? (isAr ? "تقدير بالنموذج، وليس سعرًا مستهدفًا." : "Model estimate, not a price target.")
          : technical ? (isAr ? "مرجع فني فقط، وليس تقييمًا للشركة." : "Technical benchmark only, not a company valuation.")
          : (isAr ? "البيانات لا تدعم تقديرًا أساسيًا موثّقًا." : "The data does not support a verified fundamental estimate.")}
      </p>
      {stock.price_session_date && <p className="text-[11px] text-zinc-500">{isAr ? "جلسة السعر: " : "Price session: "}<bdi>{stock.price_session_date}</bdi></p>}
      {rated && stock.fundamentals_updated_at && <p className="text-[11px] text-zinc-500">{isAr ? "آخر تحديث للبيانات المالية: " : "Fundamentals last updated: "}<bdi>{stock.fundamentals_updated_at}</bdi></p>}
      {/* Visual Meter Bar */}
      {rated && <div className="space-y-1">
        <div className="flex items-center justify-between text-[11px] text-zinc-500 dark:text-zinc-400 font-mono">
          <span>{isAr ? "تقييم السعر:" : "Valuation Meter:"}</span>
          <span className="font-bold">
            {stock.modelType === "pb_distressed" || stock.isLossMaking
              ? isAr ? "شركة خاسرة (دفتري مخفّض) ⚠️" : "Loss-Making (Discounted BV) ⚠️"
              : stock.status === "undervalued"
              ? isAr ? "أقل من العادل (رخيص) 🟢" : "Undervalued 🟢"
              : stock.status === "overvalued"
              ? isAr ? "متضخم سعرياً 🔴" : "Overvalued 🔴"
              : isAr ? "نطاق عادل ⚖️" : "Fair Range ⚖️"}
          </span>
        </div>
        <div className="w-full bg-zinc-200 dark:bg-zinc-700 h-2 rounded-full overflow-hidden">
          <div
            className={`h-full rounded-full transition-all duration-500 ${
              isPositive ? "bg-emerald-500" : "bg-rose-500"
            }`}
            style={{ width: `${Math.min(100, Math.max(10, Math.abs(stock.upsidePct)))}%` }}
          />
        </div>
      </div>}

      {/* Collapsible Formula Calculation */}
      {(rated || technical) && <div className="pt-2 border-t border-zinc-200 dark:border-zinc-800">
        <button
          type="button"
          onClick={() => setOpenFormula((prev) => !prev)}
          className="w-full flex items-center justify-between text-xs font-bold text-zinc-600 dark:text-zinc-400 hover:text-zinc-950 dark:hover:text-white cursor-pointer py-1"
        >
          <span className="flex items-center gap-1.5">
            <Calculator className="w-3.5 h-3.5 text-emerald-500" />
            <span>{isAr ? "طريقة الحسبة بالأرقام" : "Step-by-Step Formula"}</span>
          </span>
          {openFormula ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
        </button>

        {openFormula && (
          <div className="mt-2.5 p-3 rounded-xl bg-zinc-100 dark:bg-zinc-800/80 border border-zinc-200 dark:border-zinc-700 text-xs space-y-2">
            <div className="text-[11px] font-bold text-emerald-600 dark:text-emerald-400">
              {stock.modelLabelAr}
            </div>
            <div className="font-mono text-[11px] text-zinc-700 dark:text-zinc-300 break-words bg-white dark:bg-zinc-900 p-2 rounded-lg border border-zinc-200 dark:border-zinc-700/60">
              {stock.formulaSubstitutionAr || stock.formulaEquationAr}
            </div>
            {stock.formulaStepsAr?.map((step, idx) => (
              <div key={idx} className="text-[10px] text-zinc-600 dark:text-zinc-400 leading-relaxed ps-1.5 border-s-2 border-emerald-500/50">
                {step}
              </div>
            ))}
          </div>
        )}
      </div>}

      {/* Action link */}
      <Link
        prefetch={false}
        href={`/stocks/${stock.symbol.toLowerCase()}`}
        className="block text-center py-2 px-3 rounded-xl bg-zinc-100 dark:bg-zinc-800 hover:bg-emerald-500 hover:text-white dark:hover:bg-emerald-500 dark:hover:text-white text-xs font-bold text-zinc-700 dark:text-zinc-300 transition-colors"
      >
        {isAr ? "التحليل الفني والمالي الكامل للسهم ←" : "Full Technical & Financial Analysis →"}
      </Link>
    </div>
  );
}
