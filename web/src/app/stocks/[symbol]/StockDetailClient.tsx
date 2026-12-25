"use client";

import React, { useState, useMemo, useCallback, useEffect } from "react";
import { getRecommendationChartHistory, RecommendationChartMarker, RecommendationChartRecord } from "@/lib/api";
import { computeStockPlan } from "@/lib/market/stock-plan";
import { formatStockPrice } from "@/lib/market/format-price";
import { hfPublicFetch } from "@/lib/hf-browser-client";
import { useLanguage } from "@/contexts/LanguageContext";
import { useAuth } from "@/contexts/AuthContext";
import { useWatchlist } from "@/contexts/WatchlistContext";
import { useRouter } from "next/navigation";
import {
  TrendingUp,
  TrendingDown,
  Activity,
  Layers,
  Info,
  Calendar,
  AlertCircle,
  ArrowLeft,
  Sparkles,
  Gauge,
  Star,
  ExternalLink,
  Scale,
  Calculator,
  ShieldCheck,
  ChevronDown,
  ChevronUp
} from "lucide-react";
import Link from "next/link";
import { formatMarketUpdate } from "@/lib/market-update-time";
import { computeSingleStockFairValue } from "@/lib/market/fair-value";
import { getCanonicalStockName } from "@/lib/ai/stock-names";
import { SAUDI_STOCK_NAMES_AR, isSaudiSymbol } from "@/lib/saudi-stocks";
import { getStockHref } from "@/lib/stock-href";
import StockDividendCard from "@/components/dividends/StockDividendCard";

interface HistoricalPrice {
  date: string;
  open: number | null;
  high: number | null;
  low: number | null;
  close: number;
  volume: number | null;
}

interface StockDisclosureItem {
  id?: string;
  symbol?: string;
  disclosure_type?: string;
  disclosure_date?: string;
  title?: string;
  ai_summary?: string;
  sentiment?: string;
}

interface StockDetailClientProps {
  symbol: string;
  exchange: string;
  market?: "egx" | "tasi" | "uae" | "qatar";
  fundamentals: any;
  latestPrice: any;
  latestTech: any;
  historicalPrices: HistoricalPrice[];
  latestScan: any;
  recentDisclosures?: StockDisclosureItem[];
  relatedStocks?: Array<{ symbol: string; name: string }>;
  relatedBasis?: "sector" | "directory";
}

const localDict = {
  en: {
    backToScanner: "Back to Scanner",
    addWatchlist: "Add to Watchlist",
    removeWatchlist: "Remove from Watchlist",
    loginToWatch: "Login to add to Watchlist",
    watchlistAdded: "Added to Watchlist!",
    watchlistRemoved: "Removed from Watchlist",
    viewChart: "Full Chart",
    latestClose: "Last Close",
    open: "Open",
    high: "High",
    low: "Low",
    volume: "Volume",
    change: "Change",
    indicators: "Technical Indicators",
    rsi: "RSI (14)",
    macd: "MACD Momentum",
    trend: "Trend Strength (ADX)",
    movingAverages: "Moving Averages",
    supportResistance: "Support & Resistance",
    aiScore: "AI Analytics & Score",
    aiSignal: "AI Recommendation",
    aiSummary: "Automated AI Technical Analyst",
    notAvailable: "N/A",
    oversold: "Oversold",
    overbought: "Overbought",
    neutral: "Neutral",
    bullish: "Bullish",
    bearish: "Bearish",
    strong: "Strong",
    weak: "Weak",
    veryStrong: "Very Strong",
    pivotPoint: "Pivot Point (P)",
    noHistory: "No price history available",
    lastUpdated: "Last updated on",
    sector: "Sector",
    exchange: "Exchange",
    country: "Country",
    currency: "Currency",
    marketCap: "Market Cap",
    peRatio: "P/E Ratio",
    eps: "EPS",
    beta: "Beta",
    dividendYield: "Div Yield",
    high52: "52-Week High",
    low52: "52-Week Low",
    buy: "BUY",
    sell: "SELL",
    hold: "HOLD",
    chartTitle: "30-Day Price Trend",
    date: "Date",
    price: "Price",
    resistance: "Resistance",
    support: "Support",
    aboutCompany: "About Company",
    techAnalysis: "Technical Analysis Insights",
    noDataText: "No technical indicators are currently calculated for this symbol. Below is the price history."
  },
  ar: {
    backToScanner: "العودة للمسح الفني",
    addWatchlist: "أضف للقائمة المراقبة",
    removeWatchlist: "إزالة من القائمة المراقبة",
    loginToWatch: "سجل دخولك لإضافة السهم للمراقبة",
    watchlistAdded: "تمت الإضافة للقائمة!",
    watchlistRemoved: "تمت الإزالة من القائمة",
    viewChart: "الشارت الكامل",
    latestClose: "آخر سعر إغلاق",
    open: "سعر الفتح",
    high: "أعلى سعر",
    low: "أدنى سعر",
    volume: "حجم التداول",
    change: "التغير",
    indicators: "المؤشرات الفنية",
    rsi: "مؤشر القوة النسبية (RSI)",
    macd: "زخم الماكد (MACD)",
    trend: "قوة الاتجاه (ADX)",
    movingAverages: "المتوسطات المتحركة",
    supportResistance: "نقاط الدعم والمقاومة",
    aiScore: "تقييم وتحليل الذكاء الاصطناعي",
    aiSignal: "توصية الذكاء الاصطناعي",
    aiSummary: "تحليل المستشار الآلي الذكي",
    notAvailable: "غير متوفر",
    oversold: "ذروة البيع (شراء مفرط)",
    overbought: "ذروة الشراء (بيع مفرط)",
    neutral: "محايد",
    bullish: "صعودي (شراء)",
    bearish: "هبوطي (بيع)",
    strong: "اتجاه قوي",
    weak: "اتجاه ضعيف",
    veryStrong: "اتجاه قوي جداً",
    pivotPoint: "نقطة الارتكاز (P)",
    noHistory: "لا توجد بيانات أسعار سابقة متوفرة",
    lastUpdated: "آخر تحديث في",
    sector: "القطاع",
    exchange: "البورصة",
    country: "الدولة",
    currency: "العملة",
    marketCap: "القيمة السوقية",
    peRatio: "مكرر الربحية P/E",
    eps: "ربحية السهم EPS",
    beta: "معامل بيتا",
    dividendYield: "عائد التوزيعات",
    high52: "أعلى سعر 52 أسبوع",
    low52: "أدنى سعر 52 أسبوع",
    buy: "شراء",
    sell: "بيع",
    hold: "احتفاظ",
    chartTitle: "مخطط الأسعار لآخر 30 يوماً",
    date: "التاريخ",
    price: "السعر",
    resistance: "مقاومة",
    support: "دعم",
    aboutCompany: "نبذة عن الشركة",
    techAnalysis: "رؤى التحليل الفني",
    noDataText: "لم يتم حساب المؤشرات الفنية لهذا الرمز حالياً. يتم عرض تاريخ الأسعار فقط."
  }
};

export default function StockDetailClient({
  symbol,
  exchange,
  market,
  fundamentals: initialFundamentals,
  latestPrice: initialLatestPrice,
  latestTech: initialLatestTech,
  historicalPrices: initialHistoricalPrices,
  latestScan: initialLatestScan,
  recentDisclosures: initialRecentDisclosures = [],
  relatedStocks: initialRelatedStocks = [],
  relatedBasis: initialRelatedBasis = "directory"
}: StockDetailClientProps) {
  const { language } = useLanguage();
  const t = localDict[language] || localDict.en;
  const { user, loading: authLoading } = useAuth();
  const { isSaved, saveSymbol, removeSymbolBySymbol } = useWatchlist();
  const router = useRouter();

  const cleanSymbol = useMemo(
    () => symbol.toUpperCase().replace(/\.(SR|SA|TADAWUL)$/i, ""),
    [symbol]
  );
  const isSaudiStock = market === "tasi" || exchange === "TADAWUL" || isSaudiSymbol(cleanSymbol);
  const isGccStock = !isSaudiStock && ["DFM", "ADX", "QSE", "COMMODITIES"].includes(String(exchange || "").toUpperCase());
  const gccDirectoryHref = exchange === "QSE" ? "/markets/qatar" : exchange === "COMMODITIES" ? "/markets/gold-silver" : "/markets/uae";
  const gccMarketNameAr = exchange === "DFM" ? "سوق دبي المالي" : exchange === "ADX" ? "سوق أبوظبي" : exchange === "QSE" ? "بورصة قطر" : "الأسواق العالمية";
  const gccMarketNameEn = exchange === "DFM" ? "Dubai Financial Market (DFM)" : exchange === "ADX" ? "Abu Dhabi Securities Exchange (ADX)" : exchange === "QSE" ? "Qatar Stock Exchange (QSE)" : "Global Markets";
  const resolvedExchange = isSaudiStock ? "TADAWUL" : (exchange || "EGX");

  // Non-blocking browser hydration from HF backend (0ms Vercel CPU) so weekly-cached
  // ISR HTML shells automatically reflect today's latest close, indicators, and AI signal.
  const [livePageData, setLivePageData] = useState<{
    fundamentals: any;
    latestPrice: any;
    latestTech: any;
    historicalPrices: HistoricalPrice[];
    latestScan: any;
    recentDisclosures?: StockDisclosureItem[];
    relatedStocks?: Array<{ symbol: string; name: string }>;
    relatedBasis?: "sector" | "directory";
  } | null>(null);

  useEffect(() => {
    setLivePageData(null);
    const controller = new AbortController();
    const targetMarket =
      resolvedExchange === "QSE"
        ? "qatar"
        : resolvedExchange === "DFM" || resolvedExchange === "ADX" || resolvedExchange === "COMMODITIES"
        ? "uae"
        : isSaudiStock
        ? "tasi"
        : "egx";
    const exParam = isGccStock ? `&exchange=${encodeURIComponent(resolvedExchange)}` : "";
    hfPublicFetch(
      `/api/public/stock-page-data?symbol=${encodeURIComponent(cleanSymbol)}&market=${targetMarket}${exParam}`,
      { signal: controller.signal },
      { cacheTtlMs: 120_000 }
    )
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (!data?.snapshot || controller.signal.aborted) return;
        const s = data.snapshot;
        setLivePageData({
          fundamentals: s.fundamentals ?? initialFundamentals,
          latestPrice: s.latestPrice ?? initialLatestPrice,
          latestTech: s.latestTech ?? initialLatestTech,
          historicalPrices: Array.isArray(s.historicalPrices) && s.historicalPrices.length > 0
            ? s.historicalPrices
            : initialHistoricalPrices,
          latestScan: s.latestScan ?? initialLatestScan,
          recentDisclosures: Array.isArray(s.recentDisclosures) ? s.recentDisclosures : initialRecentDisclosures,
          relatedStocks: Array.isArray(data.related?.stocks) ? data.related.stocks : initialRelatedStocks,
          relatedBasis: data.related?.basis === "sector" ? "sector" : initialRelatedBasis,
        });
      })
      .catch(() => {});
    return () => controller.abort();
  }, [cleanSymbol, isSaudiStock, isGccStock]);

  const fundamentals = livePageData?.fundamentals ?? initialFundamentals;
  const latestPrice = livePageData?.latestPrice ?? initialLatestPrice;
  const verifiedClose = Number(latestPrice?.close);
  const hasVerifiedClose = Number.isFinite(verifiedClose) && verifiedClose > 0;
  const latestTech = livePageData?.latestTech ?? initialLatestTech;
  const historicalPrices = livePageData?.historicalPrices ?? initialHistoricalPrices;
  const latestScan = livePageData?.latestScan ?? initialLatestScan;
  const recentDisclosures = livePageData?.recentDisclosures ?? initialRecentDisclosures;
  const relatedStocks = livePageData?.relatedStocks ?? initialRelatedStocks;
  const relatedBasis = livePageData?.relatedBasis ?? initialRelatedBasis;

  // Watchlist toast state
  const [watchToast, setWatchToast] = useState<{ msg: string; type: "success" | "info" } | null>(null);

  // Fair value formula toggle
  const [showFairValueFormula, setShowFairValueFormula] = useState(false);

  // Active chart hover point state
  const [hoverIndex, setHoverIndex] = useState<number | null>(null);
  const [recommendationMarkers, setRecommendationMarkers] = useState<RecommendationChartMarker[]>([]);
  const [recommendationRecords, setRecommendationRecords] = useState<RecommendationChartRecord[]>([]);
  useEffect(() => {
    if (authLoading) return;
    const controller = new AbortController();
    getRecommendationChartHistory(cleanSymbol, resolvedExchange, controller.signal, user?.id ?? null)
      .then((data) => {
        if (controller.signal.aborted) return;
        setRecommendationMarkers(data.markers);
        setRecommendationRecords(data.recommendations);
      })
      .catch(() => { if (!controller.signal.aborted) { setRecommendationMarkers([]); setRecommendationRecords([]); } });
    return () => controller.abort();
  }, [authLoading, cleanSymbol, resolvedExchange, user?.id]);

  // Extract fundamentals
  const fundData = fundamentals?.data || {};

  // Fair Value computation
  const fairValueInfo = useMemo(() => {
    const close = Number(latestPrice?.close ?? latestTech?.close ?? 0);
    if (!close || close <= 0) return null;
    return computeSingleStockFairValue({
      symbol,
      close,
      fundData,
      latestTech,
    });
  }, [symbol, latestPrice, latestTech, fundData]);
  const canonicalInfo = useMemo(
    () => (isSaudiStock || isGccStock ? { name_ar: cleanSymbol, name_en: cleanSymbol, sector: "" } : getCanonicalStockName(symbol)),
    [isSaudiStock, isGccStock, cleanSymbol, symbol]
  );
  const nameAr = isSaudiStock || isGccStock
    ? (fundData.name_ar || SAUDI_STOCK_NAMES_AR[cleanSymbol] || fundData.name || fundData.Name || cleanSymbol)
    : (canonicalInfo.name_ar && canonicalInfo.name_ar !== symbol
      ? canonicalInfo.name_ar
      : (fundData.name || fundData.Name || symbol));
  const nameEn = isSaudiStock || isGccStock
    ? (fundData.name || fundData.Name || SAUDI_STOCK_NAMES_AR[cleanSymbol] || cleanSymbol)
    : (canonicalInfo.name_en && canonicalInfo.name_en !== symbol
      ? canonicalInfo.name_en
      : (fundData.name || fundData.Name || symbol));
  const companyName = language === "ar" ? nameAr : nameEn;
  const secondaryCompanyName = language === "ar" ? nameEn : nameAr;
  const sector = language === "ar"
    ? (canonicalInfo.sector || fundData.sector || fundData.Sector || null)
    : (fundData.sector || fundData.Sector || canonicalInfo.sector || null);
  const country = fundData.country || fundData.CountryName || (isSaudiStock ? "Saudi Arabia" : resolvedExchange === "EGX" ? "Egypt" : "US");
  const currency = fundData.currency || fundData.CurrencyCode || (isSaudiStock ? "SAR" : resolvedExchange === "EGX" ? "EGP" : "USD");
  const currencyLabel = language === "ar"
    ? (currency === "SAR" ? "ر.س" : currency === "EGP" ? "ج.م" : currency === "AED" ? "د.إ" : currency === "QAR" ? "ر.ق" : currency === "USD" ? "دولار" : currency)
    : currency;

  const formattedMarketCap = useMemo(() => {
    const val = fundData.marketCap || fundData.MarketCapitalization;
    if (!val) return t.notAvailable;
    const num = Number(val);
    if (num >= 1e9) {
      return language === "ar"
        ? `${(num / 1e9).toFixed(2)} مليار`
        : `${(num / 1e9).toFixed(2)}B`;
    }
    if (num >= 1e6) {
      return language === "ar"
        ? `${(num / 1e6).toFixed(2)} مليون`
        : `${(num / 1e6).toFixed(2)}M`;
    }
    return num.toLocaleString();
  }, [fundData, language, t.notAvailable]);

  // Saved market calculation time in Cairo timezone
  const marketUpdateTime = useMemo(() => {
    if (latestTech?.calculated_at && latestTech.date === latestPrice?.date) {
      return formatMarketUpdate(latestTech.calculated_at, language === "ar" ? "ar-EG" : "en-US");
    }
    return null;
  }, [latestTech, latestPrice, language]);

  // Support / Resistance (Classic Pivot Points)
  const pivotPoints = useMemo(() => {
    const H = Number(latestPrice?.high ?? latestTech?.close ?? 0);
    const L = Number(latestPrice?.low ?? latestTech?.close ?? 0);
    const C = Number(latestPrice?.close ?? latestTech?.close ?? 0);

    if (H === 0 && L === 0 && C === 0) return null;

    const P = (H + L + C) / 3;
    const R1 = 2 * P - L;
    const S1 = 2 * P - H;
    const R2 = P + (H - L);
    const S2 = P - (H - L);
    const R3 = H + 2 * (P - L);
    const S3 = L - 2 * (H - P);

    return { P, R1, R2, R3, S1, S2, S3 };
  }, [latestPrice, latestTech]);

  // Compute composite AI Score dynamically if DB has no AI Scanner result
  const computedAIScore = useMemo(() => {
    if (latestScan && latestScan.precision) {
      return Math.round(Number(latestScan.precision) * 100);
    }

    // Dynamic technical rule engine
    let score = 50; // base

    if (latestTech) {
      // 1. RSI Rules
      const rsi = Number(latestTech.rsi_14);
      if (!isNaN(rsi)) {
        if (rsi < 30) score += 15; // Oversold -> positive reversal chance
        else if (rsi > 70) score -= 15; // Overbought -> pullback risk
        else if (rsi > 50) score += 5; // Moderate bullish
      }

      // 2. MACD Rules
      const macd = Number(latestTech.macd);
      const signal = Number(latestTech.macd_signal);
      if (!isNaN(macd) && !isNaN(signal)) {
        if (macd > signal) score += 15;
        else score -= 15;
      }

      // 3. Moving Averages Rules (Close vs EMA 50 / 200)
      const close = Number(latestTech.close);
      const ema50 = Number(latestTech.ema_50);
      const ema200 = Number(latestTech.ema_200);
      if (!isNaN(close)) {
        if (!isNaN(ema50)) {
          if (close > ema50) score += 10;
          else score -= 10;
        }
        if (!isNaN(ema200)) {
          if (close > ema200) score += 10;
          else score -= 10;
        }
      }

      // 4. Change Pct
      const chg = Number(latestTech.change_pct);
      if (!isNaN(chg)) {
        if (chg > 0) score += 5;
        else score -= 5;
      }
    }

    // Clamp score between 10 and 95
    return Math.max(10, Math.min(95, score));
  }, [latestTech, latestScan]);

  const aiSignal = useMemo(() => {
    if (latestScan && latestScan.signal) {
      return latestScan.signal.toUpperCase();
    }
    if (computedAIScore >= 65) return "BUY";
    if (computedAIScore <= 40) return "SELL";
    return "HOLD";
  }, [computedAIScore, latestScan]);

  // Indicative technical plan card (every stock; active signal levels win)
  const stockPlan = useMemo(() => {
    const close = Number(latestPrice?.close ?? latestTech?.close ?? 0);
    const ranges = historicalPrices
      .filter((h) => h.high && h.low && h.close > 0)
      .map((h) => ((Number(h.high) - Number(h.low)) / h.close) * 100);
    const avgRangePct = ranges.length
      ? ranges.reduce((a, b) => a + b, 0) / ranges.length
      : null;
    const active = recommendationRecords.find(
      (r) => !r.exit_at && ["open", "active", "pending"].includes(String(r.status || "").toLowerCase())
    );
    return computeStockPlan({
      close,
      score: computedAIScore,
      pivot: pivotPoints,
      fairValue: fairValueInfo?.fairValue ?? null,
      avgRangePct,
      activeSignal: active
        ? { entryPrice: active.entry_price, targetPrice: active.target_price, stopLoss: active.stop_loss }
        : null,
    });
  }, [latestPrice, latestTech, historicalPrices, recommendationRecords, computedAIScore, pivotPoints, fairValueInfo]);

  // AI Recommendation summary text generator
  const aiSummaryText = useMemo(() => {
    if (latestScan && latestScan.top_reasons && latestScan.top_reasons.length > 0) {
      return Array.isArray(latestScan.top_reasons)
        ? latestScan.top_reasons.join(". ")
        : String(latestScan.top_reasons);
    }

    const rsi = Number(latestTech?.rsi_14);
    const macd = Number(latestTech?.macd);
    const signal = Number(latestTech?.macd_signal);
    const close = Number(latestPrice?.close ?? latestTech?.close);
    const ema50 = Number(latestTech?.ema_50);

    const reasons: string[] = [];

    if (language === "ar") {
      if (rsi < 30) reasons.push("مؤشر القوة النسبية RSI يقع في منطقة ذروة البيع مما يشير لارتداد صعودي محتمل");
      else if (rsi > 70) reasons.push("مؤشر القوة النسبية RSI يقع في منطقة ذروة الشراء مما قد يسبب ضغطاً بيعياً مؤقتاً");
      else reasons.push("مؤشر RSI مستقر في مستويات حيادية متوسطة عند " + Math.round(rsi || 50));

      if (macd > signal) reasons.push("تقاطع صعودي إيجابي في زخم الماكد MACD يدعم استمرار الاتجاه الصاعد");
      else reasons.push("تقاطع هبوطي سلبي في مؤشر الماكد MACD يرجح الحذر والانتظار");

      if (close > ema50) reasons.push("السعر يتداول أعلى المتوسط المتحرك EMA 50 مما يعزز الاستقرار الصعودي قصير الأجل");
      else reasons.push("السعر يواجه مقاومة تحت المتوسط المتحرك EMA 50 مما يضغط سلباً على حركة السهم");
    } else {
      if (rsi < 30) reasons.push("RSI is oversold, indicating an attractive buying/reversal candidate");
      else if (rsi > 70) reasons.push("RSI is overbought, flagging potential profit-taking and correction risk");
      else reasons.push(`RSI is neutral at ${Math.round(rsi || 50)}, showing balanced supply and demand`);

      if (macd > signal) reasons.push("MACD histogram crossed above signal line, validating bullish momentum");
      else reasons.push("MACD remains below the signal line, suggesting downward consolidation");

      if (close > ema50) reasons.push("Stock price resides above EMA 50, supporting a short-term upward trend");
      else reasons.push("Price trades below EMA 50, which serves as immediate overhead resistance");
    }

    return reasons.join(". ");
  }, [latestTech, latestPrice, latestScan, language]);

  // Mini Chart coordinates calculations
  const chartPoints = useMemo(() => {
    if (historicalPrices.length < 2) return [];

    const closes = historicalPrices.map((p) => p.close);
    const minVal = Math.min(...closes);
    const maxVal = Math.max(...closes);
    const range = maxVal - minVal;
    const pad = range * 0.08 || 0.1;

    const yMin = minVal - pad;
    const yMax = maxVal + pad;
    const yRange = yMax - yMin;

    const width = 600;
    const height = 240;

    return historicalPrices.map((p, idx) => {
      const x = (idx / (historicalPrices.length - 1)) * width;
      const y = height - ((p.close - yMin) / yRange) * height;
      return { x, y, price: p.close, date: p.date };
    });
  }, [historicalPrices]);

  const chartPath = useMemo(() => {
    if (chartPoints.length === 0) return "";
    return chartPoints.map((pt, idx) => `${idx === 0 ? "M" : "L"} ${pt.x.toFixed(1)} ${pt.y.toFixed(1)}`).join(" ");
  }, [chartPoints]);

  const visibleRecommendationMarkers = useMemo(() => recommendationMarkers.flatMap((marker) => {
    const day = new Date(marker.time * 1000).toISOString().slice(0, 10);
    const point = chartPoints.find((item) => item.date === day);
    return point ? [{ ...marker, x: point.x, y: point.y }] : [];
  }), [recommendationMarkers, chartPoints]);

  const chartAreaPath = useMemo(() => {
    if (chartPoints.length === 0) return "";
    const lastX = chartPoints[chartPoints.length - 1].x;
    return `${chartPath} L ${lastX.toFixed(1)} 240 L 0 240 Z`;
  }, [chartPoints, chartPath]);

  // Active hover data details
  const activeHoverPoint = hoverIndex !== null && chartPoints[hoverIndex] ? chartPoints[hoverIndex] : null;

  // Day price change
  const priceChange = Number(latestPrice?.close ?? latestTech?.close ?? 0) - Number(latestPrice?.open ?? latestTech?.close ?? 0);
  const priceChangePct = latestTech?.change_pct
    ? Number(latestTech.change_pct)
    : latestPrice?.open
    ? (priceChange / Number(latestPrice.open)) * 100
    : 0;

  const isPriceUp = priceChangePct >= 0;

  // Watchlist toggle handler
  const handleWatchlistToggle = useCallback(() => {
    if (!user) {
      const targetHref = getStockHref(cleanSymbol, {
        market: isGccStock ? (resolvedExchange === "QSE" ? "qatar" : "uae") : isSaudiStock ? "tasi" : "egx",
        exchange: resolvedExchange,
      });
      router.push(`/login?redirect=${encodeURIComponent(targetHref)}`);
      return;
    }
    const alreadySaved = isSaved(symbol);
    if (alreadySaved) {
      removeSymbolBySymbol(symbol);
      setWatchToast({ msg: t.watchlistRemoved, type: "info" });
    } else {
      saveSymbol({
        symbol: symbol.toUpperCase(),
        name: companyName,
        source: "tech_scanner",
        metadata: {
          price: Number(latestPrice?.close ?? latestTech?.close ?? 0),
          name: companyName,
          exchange: resolvedExchange,
        },
        entryPrice: Number(latestPrice?.close ?? latestTech?.close ?? null),
      });
      setWatchToast({ msg: t.watchlistAdded, type: "success" });
    }
    setTimeout(() => setWatchToast(null), 2800);
  }, [user, isSaved, symbol, cleanSymbol, isSaudiStock, removeSymbolBySymbol, saveSymbol, router, t, companyName, latestPrice, latestTech, resolvedExchange]);

  const isInWatchlist = isSaved(symbol);

  return (
    <div className="space-y-8 select-text">
      {/* Toast notification */}
      {watchToast && (
        <div
          className={`fixed bottom-6 right-6 z-50 flex items-center gap-3 px-5 py-3 font-bold text-sm border-2 border-black shadow-[4px_4px_0px_0px_#000] transition-all animate-in slide-in-from-bottom-4 ${
            watchToast.type === "success"
              ? "bg-green-400 text-black"
              : "bg-amber-400 text-black"
          }`}
        >
          <Star className={`w-4 h-4 ${watchToast.type === "success" ? "fill-black" : ""}`} />
          {watchToast.msg}
        </div>
      )}

      {/* Back button + Action buttons */}
      <div className="flex flex-wrap justify-between items-center gap-3">
        <Link
          href={isGccStock ? gccDirectoryHref : isSaudiStock ? "/scanner/technical?market=tasi" : "/scanner/technical"}
          className="neobrutal-btn inline-flex items-center gap-2 px-4 py-2 text-sm font-semibold transition-all"
          prefetch={false}
        >
          <ArrowLeft className="w-4 h-4" />
          {t.backToScanner}
        </Link>

        <div className="flex items-center gap-2">
          {/* Full Chart Link */}
          <Link
            href={`/chart?symbol=${encodeURIComponent(cleanSymbol)}&exchange=${encodeURIComponent(resolvedExchange)}`}
            className="neobrutal-btn inline-flex items-center gap-2 px-4 py-2 text-sm font-semibold transition-all neobrutal-bg-blue"
            prefetch={false}
          >
            <ExternalLink className="w-4 h-4" />
            {t.viewChart}
          </Link>

          {/* Watchlist Button */}
          <button
            onClick={handleWatchlistToggle}
            title={!user ? t.loginToWatch : isInWatchlist ? t.removeWatchlist : t.addWatchlist}
            className={`neobrutal-btn inline-flex items-center gap-2 px-4 py-2 text-sm font-black transition-all border-2 border-black shadow-[3px_3px_0px_0px_#000] active:translate-x-[2px] active:translate-y-[2px] active:shadow-[1px_1px_0px_0px_#000] ${
              isInWatchlist
                ? "bg-yellow-400 text-black hover:bg-yellow-300"
                : "bg-white text-black hover:bg-gray-100 dark:bg-zinc-900 dark:text-white dark:hover:bg-zinc-800 dark:border-white"
            }`}
          >
            <Star
              className={`w-4 h-4 transition-all ${
                isInWatchlist ? "fill-black text-black" : ""
              }`}
            />
            {isInWatchlist ? t.removeWatchlist : t.addWatchlist}
          </button>
        </div>
      </div>

      {/* Stock Hero Section */}
      <div className="app-panel p-6 sm:p-8 bg-[var(--app-surface)] relative overflow-hidden rounded-none">
        <div className="absolute top-0 right-0 w-32 h-32 bg-yellow-500/10 rounded-full blur-2xl pointer-events-none" />
        <div className="flex flex-col md:flex-row md:items-center justify-between gap-6">
          <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-2">
              <span className="neobrutal-btn neobrutal-bg-yellow px-2 py-0.5 text-xs font-black uppercase tracking-wider rounded-none select-none">
                {resolvedExchange}
              </span>
              <span className="neobrutal-btn neobrutal-bg-blue px-2 py-0.5 text-xs font-black uppercase rounded-none select-none">
                {country}
              </span>
              {sector && (
                <span className="neobrutal-btn neobrutal-bg-pink px-2 py-0.5 text-xs font-black rounded-none select-none">
                  {sector}
                </span>
              )}
            </div>
            <h1 className="text-2xl sm:text-4xl font-black tracking-tight text-[var(--app-text)]">
              {language === "ar" ? `سهم ${nameAr} (${symbol})` : `${nameEn} (${symbol})`}
            </h1>
            <p className="text-base sm:text-lg text-[var(--app-text-muted)] font-bold">
              {secondaryCompanyName}
            </p>
          </div>

          <div className="flex flex-col md:items-end justify-center">
            <span className="text-[var(--app-text-faint)] text-xs font-semibold uppercase tracking-wider">
              {t.latestClose}
            </span>
            <div className="flex items-baseline gap-2">
              <span className="text-4xl sm:text-5xl font-black font-mono tracking-tight text-[var(--app-text)]">
                {hasVerifiedClose ? formatStockPrice(verifiedClose) : t.notAvailable}
              </span>
              <span className="text-lg sm:text-xl font-bold font-mono text-[var(--app-text-muted)]">
                {hasVerifiedClose ? currency : null}
              </span>
            </div>

            {hasVerifiedClose && Number.isFinite(priceChangePct) && <div
              className={`inline-flex items-center gap-1 mt-2 px-3 py-1 font-bold text-xs font-mono neobrutal-btn rounded-none ${
                isPriceUp ? "neobrutal-bg-green text-black" : "neobrutal-bg-orange text-black"
              }`}
            >
              {isPriceUp ? <TrendingUp className="w-3.5 h-3.5" /> : <TrendingDown className="w-3.5 h-3.5" />}
              <span>
                {isPriceUp ? "+" : ""}
                {priceChangePct.toFixed(2)}%
              </span>
            </div>}
          </div>
        </div>

        {/* Sync dates */}
        <div className="mt-6 pt-6 border-t border-[var(--app-border)] flex flex-wrap items-center justify-between text-xs text-[var(--app-text-faint)] gap-4">
          <div className="flex items-center gap-2">
            <Calendar className="w-3.5 h-3.5" />
            <span>
              {t.lastUpdated}:{" "}
              {marketUpdateTime ? (
                <span>
                  {marketUpdateTime}{" "}
                  <span className="text-[10px] text-[var(--app-text-faint)]">
                    ({isSaudiStock
                      ? (language === "ar" ? "بتوقيت الرياض" : "Riyadh time")
                      : (language === "ar" ? "بتوقيت القاهرة" : "Cairo time")})
                  </span>
                </span>
              ) : latestPrice?.date ? (
                new Date(latestPrice.date).toLocaleDateString(language === "ar" ? (isSaudiStock ? "ar-SA" : "ar-EG") : "en-US", {
                  year: "numeric",
                  month: "long",
                  day: "numeric"
                })
              ) : (
                t.notAvailable
              )}
            </span>
          </div>
          <div className="flex items-center gap-1.5">
            <Activity className="w-3.5 h-3.5" />
            <span className="font-semibold uppercase tracking-wider">{t.exchange}: {resolvedExchange}</span>
          </div>
        </div>
      </div>

      {/* Indicative Technical Plan Card */}
      {stockPlan && (
        <div className="app-panel p-4 sm:p-6 bg-[var(--app-surface)] border-2 border-black dark:border-white shadow-[4px_4px_0px_0px_#000] rounded-none">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h2 className="text-lg sm:text-xl font-black text-[var(--app-text)]">
              {language === "ar" ? "خطة فنية استرشادية" : "Indicative Technical Plan"}
            </h2>
            <span className={`px-3 py-1 text-sm font-black border-2 border-black rounded-none ${
              stockPlan.strength.includes("buy") ? "neobrutal-bg-green text-black"
              : stockPlan.strength.includes("sell") ? "neobrutal-bg-orange text-black"
              : "neobrutal-bg-yellow text-black"}`}>
              {language === "ar"
                ? { strong_buy: "شراء قوي", buy: "شراء", hold: "احتفاظ / انتظار", sell: "بيع / حذر", strong_sell: "بيع قوي" }[stockPlan.strength]
                : { strong_buy: "Strong Buy", buy: "Buy", hold: "Hold / Wait", sell: "Sell / Caution", strong_sell: "Strong Sell" }[stockPlan.strength]}
              {" · "}{language === "ar" ? "ثقة" : "Confidence"} {stockPlan.confidencePct}%
            </span>
          </div>
          <div className="mt-3 h-3 w-full border-2 border-black bg-gradient-to-l from-green-400 via-yellow-300 to-orange-400 relative" dir="ltr">
            <div className="absolute top-[-3px] bottom-[-3px] w-2 bg-black" style={{ left: `calc(${computedAIScore}% - 4px)` }} />
          </div>
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 mt-4 font-mono">
            <div className="p-3 border-2 border-black neobrutal-bg-blue">
              <span className="text-xs font-black block">{language === "ar" ? "أفضل شراء" : "Best Buy"}</span>
              <span className="text-2xl font-black">{formatStockPrice(stockPlan.bestBuy)}</span>
              <span className="text-xs font-bold block">{formatStockPrice(stockPlan.entryLow)} – {formatStockPrice(stockPlan.entryHigh)}</span>
            </div>
            <div className="p-3 border-2 border-black neobrutal-bg-green">
              <span className="text-xs font-black block">{language === "ar" ? "الهدف ١" : "Target 1"}</span>
              <span className="text-2xl font-black">{formatStockPrice(stockPlan.target1)}</span>
              <span className="text-xs font-bold block" dir="ltr">{stockPlan.target1Pct >= 0 ? "+" : ""}{stockPlan.target1Pct.toFixed(1)}%</span>
            </div>
            <div className="p-3 border-2 border-black neobrutal-bg-yellow">
              <span className="text-xs font-black block">{language === "ar" ? "الهدف ٢" : "Target 2"}</span>
              <span className="text-2xl font-black">{formatStockPrice(stockPlan.target2)}</span>
              <span className="text-xs font-bold block" dir="ltr">{stockPlan.target2Pct >= 0 ? "+" : ""}{stockPlan.target2Pct.toFixed(1)}%</span>
            </div>
            <div className="p-3 border-2 border-black neobrutal-bg-pink">
              <span className="text-xs font-black block">{language === "ar" ? "وقف الخسارة" : "Stop Loss"}</span>
              <span className="text-2xl font-black">{formatStockPrice(stockPlan.stopLoss)}</span>
              <span className="text-xs font-bold block" dir="ltr">{stockPlan.stopPct.toFixed(1)}%</span>
            </div>
          </div>
          <p className="mt-3 text-xs font-bold text-[var(--app-text-muted)]">
            {stockPlan.fromActiveSignal
              ? (language === "ar" ? "المستويات من إشارة نشطة حاليًا على السهم." : "Levels from a currently active signal on this stock.")
              : (language === "ar" ? "مستويات محسوبة من الدعم والمقاومة والسعر العادل والتقلب." : "Levels computed from support/resistance, fair value and volatility.")}
            {fairValueInfo && <> {language === "ar" ? "السعر العادل" : "Fair value"}: <span className="font-mono">{formatStockPrice(fairValueInfo.fairValue)} {currencyLabel}</span>.</>}
            {" "}{language === "ar" ? "أداة تحليل استرشادية، ليست توصية استثمارية." : "Indicative analysis tool, not investment advice."}
          </p>
        </div>
      )}

      {/* Fair Value & Step-by-Step Calculation Formula Card */}
      {fairValueInfo && (
        <div className="app-panel p-6 bg-[var(--app-surface)] border-2 border-emerald-500/30 rounded-none shadow-[4px_4px_0px_0px_rgba(16,185,129,0.3)]">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 pb-4 border-b border-[var(--app-border)]">
            <div className="flex items-center gap-2.5">
              <div className="w-10 h-10 rounded-none bg-emerald-500/10 border border-emerald-500/40 flex items-center justify-center shrink-0">
                <Scale className="w-5 h-5 text-emerald-500" />
              </div>
              <div>
                <div className="flex items-center gap-2">
                  <h2 className="text-xl font-black text-[var(--app-text)] font-mono">
                    {language === "ar" ? "السعر العادل ومؤشر الرخص" : "Fair Value & Valuation"}
                  </h2>
                  <span
                    className={`px-2 py-0.5 text-xs font-black uppercase rounded-none border ${
                      fairValueInfo.status === "undervalued"
                        ? "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 border-emerald-500/30"
                        : fairValueInfo.status === "overvalued"
                        ? "bg-rose-500/15 text-rose-600 dark:text-rose-400 border-rose-500/30"
                        : "bg-amber-500/15 text-amber-600 dark:text-amber-400 border-amber-500/30"
                    }`}
                  >
                    {fairValueInfo.status === "undervalued"
                      ? language === "ar" ? "أقل من السعر العادل (رخيص) 🟢" : "Undervalued 🟢"
                      : fairValueInfo.status === "overvalued"
                      ? language === "ar" ? "أعلى من السعر العادل (متضخم) 🔴" : "Overvalued 🔴"
                      : language === "ar" ? "في النطاق العادل ⚖️" : "Fair Range ⚖️"}
                  </span>
                </div>
                <p className="text-xs text-[var(--app-text-muted)] mt-0.5">
                  {language === "ar"
                    ? `النموذج المعتمد: ${fairValueInfo.modelLabelAr} — تحديث يومي بعد إغلاق الجلسة`
                    : `Model: ${fairValueInfo.modelType}`}
                </p>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {fairValueInfo.isSharia && !isSaudiStock && (
                <Link
                  href="/sharia"
                  className="px-3 py-1.5 text-xs font-bold bg-amber-500/10 border border-amber-500/30 text-amber-500 hover:bg-amber-500/20 transition-colors flex items-center gap-1.5"
                  prefetch={false}
                >
                  <ShieldCheck className="w-3.5 h-3.5" />
                  <span>{language === "ar" ? "حاسبة التطهير الشرعي" : "Sharia Cleanser"}</span>
                </Link>
              )}
              <Link
                href="/fair-value"
                className="px-3 py-1.5 text-xs font-bold bg-emerald-500/10 border border-emerald-500/30 text-emerald-600 dark:text-emerald-400 hover:bg-emerald-500/20 transition-colors flex items-center gap-1.5"
                prefetch={false}
              >
                <span>{language === "ar" ? "شاشة السعر العادل للسوق" : "Market Fair Value"}</span>
                <ExternalLink className="w-3.5 h-3.5" />
              </Link>
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-3 gap-4 my-5">
            <div className="p-4 bg-slate-900/30 border border-[var(--app-border)]">
              <span className="text-xs text-[var(--app-text-faint)] block uppercase tracking-wider font-semibold">
                {language === "ar" ? "السعر الحالي" : "Current Price"}
              </span>
              <div className="flex items-baseline gap-1.5 mt-1">
                <span className="text-3xl font-black font-mono text-[var(--app-text)]">
                  {formatStockPrice(fairValueInfo.currentPrice)}
                </span>
                <span className="text-sm font-bold font-mono text-[var(--app-text-muted)]">
                  {currency}
                </span>
              </div>
            </div>

            <div className="p-4 bg-emerald-500/10 border border-emerald-500/30">
              <span className="text-xs text-emerald-600 dark:text-emerald-400 block uppercase tracking-wider font-bold">
                {language === "ar" ? "السعر العادل المستهدف" : "Fair Value Target"}
              </span>
              <div className="flex items-baseline gap-1.5 mt-1">
                <span className="text-3xl font-black font-mono text-emerald-600 dark:text-emerald-400">
                  {formatStockPrice(fairValueInfo.fairValue)}
                </span>
                <span className="text-sm font-bold font-mono text-emerald-600/70 dark:text-emerald-400/70">
                  {currency}
                </span>
              </div>
            </div>

            <div className="p-4 bg-slate-900/30 border border-[var(--app-border)]">
              <span className="text-xs text-[var(--app-text-faint)] block uppercase tracking-wider font-semibold">
                {language === "ar" ? "هامش الأمان / فرق التقييم" : "Valuation Discount / Upside"}
              </span>
              <div
                className={`text-3xl font-black font-mono mt-1 ${
                  fairValueInfo.upsidePct > 0
                    ? "text-emerald-500"
                    : fairValueInfo.upsidePct < 0
                    ? "text-rose-500"
                    : "text-amber-500"
                }`}
                dir="ltr"
              >
                {fairValueInfo.upsidePct > 0 ? "+" : ""}
                {fairValueInfo.upsidePct.toFixed(1)}%
              </div>
            </div>
          </div>

          {/* Visual Meter Bar */}
          <div className="space-y-1 mb-5">
            <div className="flex justify-between text-xs text-[var(--app-text-faint)]">
              <span>{language === "ar" ? "متضخم سعرياً" : "Overvalued"}</span>
              <span className="font-bold text-[var(--app-text)]">{fairValueInfo.modelLabelAr}</span>
              <span>{language === "ar" ? "رخيص (فرصة قيمة)" : "Undervalued"}</span>
            </div>
            <div className="h-2 w-full rounded-full bg-gradient-to-l from-emerald-500/40 via-amber-500/30 to-rose-500/40 relative overflow-hidden">
              <div
                className="absolute top-0 bottom-0 w-3 rounded-full bg-emerald-400 shadow-[0_0_8px_#10b981]"
                style={{
                  right: `calc(${Math.max(6, Math.min(94, Math.round(50 + fairValueInfo.upsidePct * 0.9)))}% - 6px)`,
                }}
              />
            </div>
          </div>

          {/* Collapsible Step-by-Step Formula Method */}
          <div className="border border-[var(--app-border)] bg-slate-900/40">
            <button
              type="button"
              onClick={() => setShowFairValueFormula(!showFairValueFormula)}
              className="w-full flex items-center justify-between p-3 text-xs font-bold text-emerald-600 dark:text-emerald-400 hover:bg-white/[0.03] transition-colors cursor-pointer"
            >
              <span className="flex items-center gap-2">
                <Calculator className="w-4 h-4 text-emerald-500" />
                <span>
                  {language === "ar"
                    ? `طريقة ومعادلة حساب السعر العادل لسهم ${symbol} بالتفصيل`
                    : `Step-by-step Fair Value Calculation Formula for ${symbol}`}
                </span>
              </span>
              {showFairValueFormula ? (
                <ChevronUp className="w-4 h-4" />
              ) : (
                <ChevronDown className="w-4 h-4" />
              )}
            </button>

            {showFairValueFormula && (
              <div className="p-4 pt-1 border-t border-[var(--app-border)] text-xs text-[var(--app-text-muted)] space-y-2 leading-relaxed">
                <div className="font-bold text-[var(--app-text)]">
                  {fairValueInfo.formulaEquationAr}
                </div>
                <div
                  className="font-mono text-emerald-500 bg-black/40 p-2 border border-[var(--app-border)] text-left"
                  dir="ltr"
                >
                  {fairValueInfo.formulaSubstitutionAr}
                </div>
                <ul className="space-y-1.5 pt-1 text-[var(--app-text-muted)]">
                  {fairValueInfo.formulaStepsAr.map((step, idx) => (
                    <li key={idx} className="flex items-start gap-1.5">
                      <span>{step}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Main Grid: Chart & AI Score */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-8">
        {/* SVG Price Chart Card */}
        <div className="app-panel p-6 bg-[var(--app-surface)] lg:col-span-2 flex flex-col justify-between rounded-none">
          <div className="flex justify-between items-center mb-6">
            <h2 className="text-xl font-extrabold flex items-center gap-2 tracking-tight">
              <Activity className="w-5 h-5 text-blue-500" />
              {t.chartTitle}
            </h2>
            {activeHoverPoint ? (
              <div className="text-right font-mono">
                <span className="text-xs text-[var(--app-text-faint)] block">{activeHoverPoint.date}</span>
                <span className="text-sm font-extrabold text-[var(--app-text)]">
                  {formatStockPrice(activeHoverPoint.price)} {currency}
                </span>
              </div>
            ) : latestPrice ? (
              <div className="text-right font-mono">
                <span className="text-xs text-[var(--app-text-faint)] block">{latestPrice.date}</span>
                <span className="text-sm font-extrabold text-[var(--app-text)]">
                  {formatStockPrice(Number(latestPrice.close))} {currency}
                </span>
              </div>
            ) : null}
          </div>

          {/* SVG Canvas */}
          {chartPoints.length > 0 ? (
            <div className="relative w-full h-[240px] bg-slate-950/20 border border-[var(--app-border)] select-none">
              <svg
                viewBox="0 0 600 240"
                className="w-full h-full overflow-visible"
                onMouseLeave={() => setHoverIndex(null)}
                onMouseMove={(e) => {
                  const rect = e.currentTarget.getBoundingClientRect();
                  const x = e.clientX - rect.left;
                  const pct = Math.max(0, Math.min(1, x / rect.width));
                  const index = Math.round(pct * (chartPoints.length - 1));
                  setHoverIndex(index);
                }}
              >
                {/* Grids */}
                <line x1="0" y1="60" x2="600" y2="60" stroke="rgba(255,255,255,0.05)" strokeDasharray="3,3" />
                <line x1="0" y1="120" x2="600" y2="120" stroke="rgba(255,255,255,0.05)" strokeDasharray="3,3" />
                <line x1="0" y1="180" x2="600" y2="180" stroke="rgba(255,255,255,0.05)" strokeDasharray="3,3" />

                {/* Area under line */}
                <defs>
                  <linearGradient id="chartGradient" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor={isPriceUp ? "#4ade80" : "#fb923c"} stopOpacity="0.25" />
                    <stop offset="100%" stopColor={isPriceUp ? "#4ade80" : "#fb923c"} stopOpacity="0.0" />
                  </linearGradient>
                </defs>
                <path d={chartAreaPath} fill="url(#chartGradient)" />

                {/* Main Trend Line */}
                <path
                  d={chartPath}
                  fill="none"
                  stroke={isPriceUp ? "#4ade80" : "#fb923c"}
                  strokeWidth="3.5"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
                {visibleRecommendationMarkers.map((marker) => (
                  <g key={`${marker.id}-${marker.kind}`}>
                    <circle cx={marker.x} cy={marker.y} r="7" fill={marker.kind === "entry" ? "#22c55e" : "#ef4444"} stroke="#0f172a" strokeWidth="2" />
                    <title>{`${marker.kind === "entry" ? (language === "ar" ? "دخول" : "Entry") : (language === "ar" ? "خروج" : "Exit")} ${formatStockPrice(marker.price)}`}</title>
                  </g>
                ))}

                {/* Hover indicator line */}
                {hoverIndex !== null && chartPoints[hoverIndex] && (
                  <>
                    <line
                      x1={chartPoints[hoverIndex].x}
                      y1="0"
                      x2={chartPoints[hoverIndex].x}
                      y2="240"
                      stroke="rgba(255,255,255,0.3)"
                      strokeWidth="1.5"
                      strokeDasharray="2,2"
                    />
                    <circle
                      cx={chartPoints[hoverIndex].x}
                      cy={chartPoints[hoverIndex].y}
                      r="6"
                      fill={isPriceUp ? "#4ade80" : "#fb923c"}
                      stroke="black"
                      strokeWidth="2.5"
                    />
                  </>
                )}
              </svg>
            </div>
          ) : (
            <div className="h-[240px] flex items-center justify-center border border-dashed border-[var(--app-border)]">
              <span className="text-[var(--app-text-faint)] text-sm">{t.noHistory}</span>
            </div>
          )}

          {/* Simple price stats table */}
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-4 mt-6 pt-6 border-t border-[var(--app-border)] font-mono text-center">
            <div>
              <span className="text-xs text-[var(--app-text-faint)] block uppercase tracking-wider">{t.open}</span>
              <span className="text-base font-extrabold text-[var(--app-text)]">
                {latestPrice?.open ? formatStockPrice(Number(latestPrice.open)) : t.notAvailable}
              </span>
            </div>
            <div>
              <span className="text-xs text-[var(--app-text-faint)] block uppercase tracking-wider">{t.high}</span>
              <span className="text-base font-extrabold text-green-500">
                {latestPrice?.high ? formatStockPrice(Number(latestPrice.high)) : t.notAvailable}
              </span>
            </div>
            <div>
              <span className="text-xs text-[var(--app-text-faint)] block uppercase tracking-wider">{t.low}</span>
              <span className="text-base font-extrabold text-orange-500">
                {latestPrice?.low ? formatStockPrice(Number(latestPrice.low)) : t.notAvailable}
              </span>
            </div>
            <div>
              <span className="text-xs text-[var(--app-text-faint)] block uppercase tracking-wider">{t.volume}</span>
              <span className="text-base font-extrabold text-[var(--app-text)]">
                {latestPrice?.volume ? Number(latestPrice.volume).toLocaleString() : t.notAvailable}
              </span>
            </div>
          </div>
        </div>

        {/* AI Score Card */}
        <div className="app-panel p-6 bg-[var(--app-surface-strong)] flex flex-col justify-between relative rounded-none">
          <div className="absolute top-0 right-0 w-24 h-24 bg-purple-500/10 rounded-full blur-xl pointer-events-none" />
          
          <div className="space-y-6">
            <h2 className="text-xl font-extrabold flex items-center gap-2 tracking-tight">
              <Sparkles className="w-5 h-5 text-purple-400 animate-pulse" />
              {t.aiScore}
            </h2>

            {/* Big circular dial */}
            <div className="flex flex-col items-center justify-center py-4">
              <div className="relative w-36 h-36 flex items-center justify-center">
                {/* SVG Progress Ring */}
                <svg className="w-full h-full transform -rotate-90">
                  <circle
                    cx="72"
                    cy="72"
                    r="62"
                    stroke="rgba(255,255,255,0.06)"
                    strokeWidth="10"
                    fill="transparent"
                  />
                  <circle
                    cx="72"
                    cy="72"
                    r="62"
                    stroke="url(#purpleGrad)"
                    strokeWidth="10"
                    strokeDasharray={390}
                    strokeDashoffset={390 - (390 * computedAIScore) / 100}
                    strokeLinecap="round"
                    fill="transparent"
                    className="transition-all duration-1000 ease-out"
                  />
                  <defs>
                    <linearGradient id="purpleGrad" x1="0" y1="0" x2="1" y2="1">
                      <stop offset="0%" stopColor="#a855f7" />
                      <stop offset="100%" stopColor="#3b82f6" />
                    </linearGradient>
                  </defs>
                </svg>
                <div className="absolute text-center font-mono">
                  <span className="text-4xl font-black text-[var(--app-text)]">{computedAIScore}</span>
                  <span className="text-xs text-[var(--app-text-faint)] block">/ 100</span>
                </div>
              </div>

              {/* Action Signal */}
              <div className="mt-6 text-center">
                <span className="text-xs text-[var(--app-text-faint)] block uppercase tracking-wider mb-2 font-semibold">
                  {t.aiSignal}
                </span>
                <span
                  className={`neobrutal-btn text-base font-black px-6 py-2 tracking-widest rounded-none select-none ${
                    aiSignal === "BUY"
                      ? "neobrutal-bg-green text-black"
                      : aiSignal === "SELL"
                      ? "neobrutal-bg-orange text-black"
                      : "neobrutal-bg-yellow text-black"
                  }`}
                >
                  {aiSignal === "BUY" ? t.buy : aiSignal === "SELL" ? t.sell : t.hold}
                </span>
              </div>
            </div>
          </div>

          {/* AI written insights summary */}
          <div className="mt-6 pt-6 border-t border-[var(--app-border)] space-y-2">
            <span className="text-xs font-bold text-purple-400 flex items-center gap-1 uppercase tracking-wider">
              <Info className="w-3.5 h-3.5" />
              {t.aiSummary}
            </span>
            <p className="text-xs leading-relaxed text-[var(--app-text-muted)] italic">
              &ldquo;{aiSummaryText}&rdquo;
            </p>
          </div>
        </div>
      </div>

      {/* Grid: Indicators and Support & Resistance */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-8">
        {/* Technical Indicators values */}
        <div className="app-panel p-6 bg-[var(--app-surface)] rounded-none">
          <h2 className="text-xl font-extrabold flex items-center gap-2 mb-6 tracking-tight">
            <Gauge className="w-5 h-5 text-teal-400" />
            {t.indicators}
          </h2>

          {latestTech ? (
            <div className="space-y-6">
              {/* RSI (14) Card */}
              <div className="p-4 bg-slate-900/40 border border-[var(--app-border)] rounded-none flex items-center justify-between">
                <div>
                  <span className="text-sm font-extrabold block text-[var(--app-text)]">{t.rsi}</span>
                  <span className="text-xs text-[var(--app-text-faint)]">
                    {Number(latestTech.rsi_14) > 70
                      ? t.overbought
                      : Number(latestTech.rsi_14) < 30
                      ? t.oversold
                      : t.neutral}
                  </span>
                </div>
                <div className="text-right font-mono">
                  <span className="text-2xl font-extrabold block text-[var(--app-text)]">
                    {Number(latestTech.rsi_14).toFixed(1)}
                  </span>
                  {/* Miniature visual bar */}
                  <div className="w-24 h-1.5 bg-slate-800 rounded-full mt-1.5 overflow-hidden">
                    <div
                      className={`h-full rounded-full ${
                        Number(latestTech.rsi_14) > 70
                          ? "bg-red-500"
                          : Number(latestTech.rsi_14) < 30
                          ? "bg-green-500"
                          : "bg-yellow-500"
                      }`}
                      style={{ width: `${Math.min(100, Math.max(0, Number(latestTech.rsi_14)))}%` }}
                    />
                  </div>
                </div>
              </div>

              {/* MACD Card */}
              <div className="p-4 bg-slate-900/40 border border-[var(--app-border)] rounded-none flex items-center justify-between">
                <div>
                  <span className="text-sm font-extrabold block text-[var(--app-text)]">{t.macd}</span>
                  <span className="text-xs text-[var(--app-text-faint)]">
                    {Number(latestTech.macd) > Number(latestTech.macd_signal) ? t.bullish : t.bearish}
                  </span>
                </div>
                <div className="text-right font-mono">
                  <span className="text-lg font-black block text-[var(--app-text)]">
                    {Number(latestTech.macd).toFixed(4)}
                  </span>
                  <span className="text-xs text-[var(--app-text-faint)]">
                    Sig: {Number(latestTech.macd_signal).toFixed(4)}
                  </span>
                </div>
              </div>

              {/* ADX Trend strength */}
              <div className="p-4 bg-slate-900/40 border border-[var(--app-border)] rounded-none flex items-center justify-between">
                <div>
                  <span className="text-sm font-extrabold block text-[var(--app-text)]">{t.trend}</span>
                  <span className="text-xs text-[var(--app-text-faint)]">
                    {Number(latestTech.adx_14) > 40
                      ? t.veryStrong
                      : Number(latestTech.adx_14) > 25
                      ? t.strong
                      : t.weak}
                  </span>
                </div>
                <div className="text-right font-mono">
                  <span className="text-xl font-bold text-[var(--app-text)]">
                    {Number(latestTech.adx_14).toFixed(1)}
                  </span>
                </div>
              </div>

              {/* Moving Averages Comparison */}
              <div className="p-4 bg-slate-900/40 border border-[var(--app-border)] rounded-none">
                <span className="text-sm font-extrabold block text-[var(--app-text)] mb-3">
                  {t.movingAverages}
                </span>
                <div className="grid grid-cols-2 gap-4 text-xs font-mono">
                  <div className="flex justify-between p-2 border-b border-[var(--app-border)]">
                    <span className="text-[var(--app-text-faint)]">EMA 50</span>
                    <span className="font-bold">
                      {latestTech.ema_50 ? formatStockPrice(Number(latestTech.ema_50)) : t.notAvailable}
                    </span>
                  </div>
                  <div className="flex justify-between p-2 border-b border-[var(--app-border)]">
                    <span className="text-[var(--app-text-faint)]">EMA 200</span>
                    <span className="font-bold">
                      {latestTech.ema_200 ? formatStockPrice(Number(latestTech.ema_200)) : t.notAvailable}
                    </span>
                  </div>
                  <div className="flex justify-between p-2 border-b border-[var(--app-border)]">
                    <span className="text-[var(--app-text-faint)]">SMA 50</span>
                    <span className="font-bold">
                      {latestTech.sma_50 ? formatStockPrice(Number(latestTech.sma_50)) : t.notAvailable}
                    </span>
                  </div>
                  <div className="flex justify-between p-2 border-b border-[var(--app-border)]">
                    <span className="text-[var(--app-text-faint)]">SMA 200</span>
                    <span className="font-bold">
                      {latestTech.sma_200 ? formatStockPrice(Number(latestTech.sma_200)) : t.notAvailable}
                    </span>
                  </div>
                </div>
              </div>
            </div>
          ) : (
            <div className="space-y-4">
              <div className="p-4 bg-orange-500/10 border border-orange-500/30 text-orange-400 flex gap-2 rounded-none text-sm">
                <AlertCircle className="w-5 h-5 shrink-0" />
                <p>{t.noDataText}</p>
              </div>
            </div>
          )}
        </div>

        {/* Pivot Points Support & Resistance visual scale */}
        <div className="app-panel p-6 bg-[var(--app-surface)] rounded-none">
          <h2 className="text-xl font-extrabold flex items-center gap-2 mb-6 tracking-tight">
            <Layers className="w-5 h-5 text-pink-400" />
            {t.supportResistance}
          </h2>

          {pivotPoints ? (
            <div className="space-y-4">
              <div className="space-y-2 font-mono text-sm">
                {/* R3 */}
                <div className="flex items-center justify-between p-2.5 bg-red-500/15 dark:bg-red-500/10 border-l-4 border-red-600 dark:border-red-500 text-red-800 dark:text-red-400">
                  <span className="font-extrabold">{t.resistance} 3 (R3)</span>
                  <span className="font-black">{formatStockPrice(pivotPoints.R3)}</span>
                </div>
                {/* R2 */}
                <div className="flex items-center justify-between p-2.5 bg-red-500/10 dark:bg-red-500/5 border-l-4 border-red-500 dark:border-red-400 text-red-700 dark:text-red-300">
                  <span className="font-extrabold">{t.resistance} 2 (R2)</span>
                  <span className="font-black">{formatStockPrice(pivotPoints.R2)}</span>
                </div>
                {/* R1 */}
                <div className="flex items-center justify-between p-2.5 bg-red-500/10 dark:bg-red-500/5 border-l-4 border-red-400 dark:border-red-300 text-red-700 dark:text-red-200">
                  <span className="font-extrabold">{t.resistance} 1 (R1)</span>
                  <span className="font-black">{formatStockPrice(pivotPoints.R1)}</span>
                </div>

                {/* Pivot (P) */}
                <div className="flex items-center justify-between p-3.5 bg-blue-50 dark:bg-slate-900 border-l-4 border-blue-600 dark:border-blue-500 text-blue-800 dark:text-blue-400 my-4 text-base font-black">
                  <span>{t.pivotPoint}</span>
                  <span>{formatStockPrice(pivotPoints.P)}</span>
                </div>

                {/* S1 */}
                <div className="flex items-center justify-between p-2.5 bg-emerald-500/10 dark:bg-green-500/5 border-l-4 border-emerald-500 dark:border-green-300 text-emerald-800 dark:text-green-200">
                  <span className="font-extrabold">{t.support} 1 (S1)</span>
                  <span className="font-black">{formatStockPrice(pivotPoints.S1)}</span>
                </div>
                {/* S2 */}
                <div className="flex items-center justify-between p-2.5 bg-emerald-500/10 dark:bg-green-500/5 border-l-4 border-emerald-600 dark:border-green-400 text-emerald-800 dark:text-green-300">
                  <span className="font-extrabold">{t.support} 2 (S2)</span>
                  <span className="font-black">{formatStockPrice(pivotPoints.S2)}</span>
                </div>
                {/* S3 */}
                <div className="flex items-center justify-between p-2.5 bg-emerald-500/15 dark:bg-green-500/10 border-l-4 border-emerald-700 dark:border-green-500 text-emerald-900 dark:text-green-400">
                  <span className="font-extrabold">{t.support} 3 (S3)</span>
                  <span className="font-black">{formatStockPrice(pivotPoints.S3)}</span>
                </div>
              </div>
            </div>
          ) : (
            <div className="h-[200px] flex items-center justify-center border border-dashed border-[var(--app-border)] text-sm text-[var(--app-text-faint)]">
              {t.notAvailable}
            </div>
          )}
        </div>
      </div>

      {/* About Company Card */}
      {fundData.description || fundData.Description ? (
        <div className="app-panel p-6 bg-[var(--app-surface)] rounded-none">
          <h2 className="text-xl font-extrabold mb-4 tracking-tight flex items-center gap-2">
            <Info className="w-5 h-5 text-blue-400" />
            {t.aboutCompany}
          </h2>
          <p className="text-sm leading-relaxed text-[var(--app-text-muted)] max-w-4xl">
            {fundData.description || fundData.Description}
          </p>
        </div>
      ) : null}

      {/* Similar Stocks Section (Internal Linking) */}
      <div className="app-panel p-6 bg-[var(--app-surface)] rounded-none border-2 border-black shadow-[4px_4px_0px_0px_#000]">
        <h2 className="text-xl font-extrabold mb-4 tracking-tight flex items-center gap-2">
          <TrendingUp className="w-5 h-5 text-green-400" />
          {relatedBasis === "sector" ? (language === "ar" ? "أسهم من نفس القطاع" : "Stocks in the same sector") : (language === "ar" ? "أسهم أخرى من الدليل" : "Explore the stock directory")}
        </h2>
        <Link href="/stocks" className="mb-4 inline-block text-sm underline underline-offset-4" prefetch={false}>{language === "ar" ? "تصفح دليل الأسهم بالكامل" : "Browse all published stocks"}</Link>
        <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 gap-3">
          {relatedStocks.map((stock) => {
            return (
              <Link
                prefetch={false}
                key={stock.symbol}
                href={getStockHref(stock.symbol, {
                  market: isGccStock ? (resolvedExchange === "QSE" ? "qatar" : "uae") : isSaudiStock ? "tasi" : "egx",
                })}
                className="p-3 border-2 border-black bg-[var(--app-surface-strong)] hover:bg-yellow-400 dark:hover:bg-yellow-500 hover:text-black font-mono transition-all text-center flex flex-col justify-center items-center gap-1 cursor-pointer active:translate-x-[2px] active:translate-y-[2px]"
              >
                <span className="font-extrabold text-base tracking-wide">{stock.symbol}</span>
                <span className="text-[10px] text-zinc-600 dark:text-zinc-400 font-sans font-bold truncate w-full">
                  {isGccStock
                    ? stock.name
                    : isSaudiStock
                    ? (language === "ar" ? (SAUDI_STOCK_NAMES_AR[stock.symbol.toUpperCase()] || stock.name) : stock.name)
                    : (language === "ar" ? getCanonicalStockName(stock.symbol).name_ar : (getCanonicalStockName(stock.symbol).name_en || stock.name))}
                </span>
              </Link>
            );
          })}
        </div>
      </div>

      {/* Recent Corporate Disclosures & News Section (Unique Per-Stock SEO Content) */}
      <section dir={language === "ar" ? "rtl" : "ltr"} className="app-panel p-6 bg-[var(--app-surface)] rounded-none border-2 border-black dark:border-white shadow-[4px_4px_0px_0px_#000] dark:shadow-[4px_4px_0px_0px_#fff]">
        <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
          <h2 className="text-xl font-extrabold tracking-tight flex items-center gap-2 text-[var(--app-text)]">
            <Info className="w-5 h-5 text-amber-500" />
            {language === "ar"
              ? `أحدث أخبار وإفصاحات سهم ${nameAr} (${symbol})`
              : `Latest News & Disclosures for ${nameEn} (${symbol})`}
          </h2>
          <div className="flex items-center gap-2 text-xs font-black">
            <Link href={isSaudiStock ? "/disclosures?market=tasi" : "/disclosures"} className="px-2.5 py-1 border border-black dark:border-white hover:bg-amber-300 hover:text-black transition-colors" prefetch={false}>
              {language === "ar" ? "رادار الإفصاحات" : "Disclosures Radar"}
            </Link>
            <Link href={isSaudiStock ? "/news?market=tasi" : "/news"} className="px-2.5 py-1 border border-black dark:border-white hover:bg-amber-300 hover:text-black transition-colors" prefetch={false}>
              {language === "ar" ? "أخبار السوق" : "Market News"}
            </Link>
          </div>
        </div>
        {recentDisclosures && recentDisclosures.length > 0 ? (
          <div className="space-y-3">
            {recentDisclosures.slice(0, 3).map((d, idx) => (
              <div key={d.id || `${symbol}-disc-${idx}`} className="p-3.5 border border-black/20 dark:border-white/20 bg-zinc-50 dark:bg-zinc-900/60">
                <div className="flex flex-wrap items-center justify-between gap-2 mb-1">
                  <span className="font-bold text-sm text-[var(--app-text)]">
                    {d.title || (language === "ar" ? `إفصاح رسمي لسهم ${symbol}` : `Official Disclosure for ${symbol}`)}
                  </span>
                  {d.disclosure_date && (
                    <time dateTime={String(d.disclosure_date).slice(0, 10)} className="text-xs font-mono text-zinc-500 dark:text-zinc-400">
                      {String(d.disclosure_date).slice(0, 10)}
                    </time>
                  )}
                </div>
                {d.ai_summary && (
                  <p className="text-xs sm:text-sm text-zinc-700 dark:text-zinc-300 leading-relaxed">
                    {d.ai_summary}
                  </p>
                )}
              </div>
            ))}
          </div>
        ) : (
          <p className="text-xs sm:text-sm text-[var(--app-text-muted)] leading-relaxed">
            {language === "ar"
              ? `تتم متابعة أحدث الإفصاحات الرسمية وتعاملات الداخليين وتوزيعات الأرباح والأخبار الجوهرية لسهم ${nameAr} (${symbol}) يومياً عبر رادار الإفصاحات وأخبار السوق.`
              : `Official corporate disclosures, insider transactions, dividend announcements, and material news for ${nameEn} (${symbol}) are tracked daily on the Disclosures Radar and Market News feed.`}
          </p>
        )}
      </section>

      {/* Cash Dividend Schedule & Calculator (All 4 Markets) */}
      <StockDividendCard
        symbol={symbol}
        market={market || (isSaudiStock ? "tasi" : "egx")}
      />

      {/* SEO & Quantitative FAQ Summary (Responds to Light/Dark Mode & AR/EN) */}
      <div dir={language === "ar" ? "rtl" : "ltr"} className="app-panel p-6 sm:p-8 bg-white dark:bg-zinc-900 rounded-none border-2 border-black dark:border-white shadow-[4px_4px_0px_0px_#000] dark:shadow-[4px_4px_0px_0px_#fff]">
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4 mb-6 pb-6 border-b border-zinc-300 dark:border-zinc-700">
          <div className="p-4 border border-black/20 dark:border-white/20 bg-zinc-50 dark:bg-zinc-800/60">
            <h2 className="text-base font-black text-zinc-950 dark:text-white mb-2">
              {language === "ar"
                ? `نقاط الدعم والمقاومة لسهم ${nameAr} (${symbol}) اليوم`
                : `Support & Resistance Levels for ${nameEn} (${symbol})`}
            </h2>
            <p className="text-xs text-zinc-700 dark:text-zinc-300 leading-relaxed">
              {pivotPoints
                ? language === "ar"
                  ? `الارتكاز ${formatStockPrice(pivotPoints.P)} ${currencyLabel} · الدعم S1: ${formatStockPrice(pivotPoints.S1)} و S2: ${formatStockPrice(pivotPoints.S2)} · المقاومة R1: ${formatStockPrice(pivotPoints.R1)} و R2: ${formatStockPrice(pivotPoints.R2)}.`
                  : `Pivot ${formatStockPrice(pivotPoints.P)} ${currency} · Support S1: ${formatStockPrice(pivotPoints.S1)}, S2: ${formatStockPrice(pivotPoints.S2)} · Resistance R1: ${formatStockPrice(pivotPoints.R1)}, R2: ${formatStockPrice(pivotPoints.R2)}.`
                : language === "ar"
                  ? `تُحدث مستويات الدعم والمقاومة لسهم ${nameAr} (${symbol}) بعد كل جلسة تداول.`
                  : `Support and resistance levels for ${symbol} update after every trading session.`}
            </p>
          </div>
          <div className="p-4 border border-black/20 dark:border-white/20 bg-zinc-50 dark:bg-zinc-800/60">
            <h2 className="text-base font-black text-zinc-950 dark:text-white mb-2">
              {language === "ar"
                ? `السعر العادل وتقييم الذكاء الاصطناعي لسهم ${nameAr} (${symbol})`
                : `Fair Value & AI Score for ${nameEn} (${symbol})`}
            </h2>
            <p className="text-xs text-zinc-700 dark:text-zinc-300 leading-relaxed">
              {language === "ar"
                ? `تقييم AI Score الحالي: ${computedAIScore}/100${fairValueInfo ? ` · السعر العادل التقديري: ${formatStockPrice(fairValueInfo.fairValue)} ${currencyLabel}` : ""}.`
                : `Current AI Score: ${computedAIScore}/100${fairValueInfo ? ` · Estimated Fair Value: ${formatStockPrice(fairValueInfo.fairValue)} ${currency}` : ""}.`}{" "}
              <Link href={isSaudiStock ? "/fair-value?market=tasi" : "/fair-value"} className="font-bold underline text-emerald-700 dark:text-emerald-400" prefetch={false}>
                {language === "ar" ? "حاسبة السعر العادل" : "Fair Value Calculator"}
              </Link>
            </p>
          </div>
          <div className="p-4 border border-black/20 dark:border-white/20 bg-zinc-50 dark:bg-zinc-800/60">
            <h2 className="text-base font-black text-zinc-950 dark:text-white mb-2">
              {language === "ar"
                ? `حكم التوافق الشرعي ونسبة تطهير سهم ${nameAr} (${symbol})`
                : `Shariah Compliance & Purification for ${nameEn} (${symbol})`}
            </h2>
            <p className="text-xs text-zinc-700 dark:text-zinc-300 leading-relaxed">
              {language === "ar"
                ? `افحص الضوابط المالية الشرعية ومعامل تطهير التوزيعات لسهم ${nameAr} (${symbol}) مباشرة عبر `
                : `Verify Shariah financial ratios and dividend purification for ${symbol} directly via `}
              <Link href={isSaudiStock ? "/sharia?market=tasi" : "/sharia"} className="font-bold underline text-emerald-700 dark:text-emerald-400" prefetch={false}>
                {language === "ar" ? "حاسبة الأسهم الشرعية والتطهير" : "Shariah & Purification Calculator"}
              </Link>.
            </p>
          </div>
        </div>

        <h2 className="text-xl sm:text-2xl font-black text-zinc-950 dark:text-white mb-6">
          {language === "ar"
            ? `أسئلة شائعة وتحليل سهم ${nameAr} (${symbol}) في ${isGccStock ? gccMarketNameAr : isSaudiStock ? "السوق السعودي (تاسي)" : "البورصة المصرية"}`
            : `Frequently Asked Questions: ${nameEn} (${symbol}) Stock Analysis`}
        </h2>

        <div className="space-y-4">
          <div className="p-4 border-2 border-black dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-800/80">
            <h3 className="font-black text-sm sm:text-base text-zinc-950 dark:text-white">
              {language === "ar"
                ? `ما هو سعر سهم ${nameAr} (${symbol}) اليوم في ${isGccStock ? gccMarketNameAr : isSaudiStock ? "السوق السعودي (تاسي)" : "البورصة المصرية"}؟`
                : `What is the latest closing price of ${nameEn} (${symbol}) on ${isGccStock ? gccMarketNameEn : isSaudiStock ? "TASI (Tadawul)" : "EGX"}?`}
            </h3>
            <p className="mt-2 text-xs sm:text-sm font-medium text-zinc-700 dark:text-zinc-300 leading-relaxed">
              {hasVerifiedClose
                ? language === "ar"
                  ? `آخر سعر إغلاق مسجّل لسهم ${nameAr} (${symbol}): ${formatStockPrice(verifiedClose)} ${currencyLabel}${latestPrice?.date ? ` بتاريخ ${String(latestPrice.date).slice(0, 10)}` : ""}.`
                  : `Latest recorded close for ${nameEn} (${symbol}): ${formatStockPrice(verifiedClose)} ${currency}${latestPrice?.date ? ` as of ${String(latestPrice.date).slice(0, 10)}` : ""}.`
                : language === "ar"
                  ? "لا يتوفر سعر إغلاق موثق لهذا السهم في البيانات المعروضة."
                  : "A verified closing price is not available in the data shown."}
            </p>
          </div>

          <div className="p-4 border-2 border-black dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-800/80">
            <h3 className="font-black text-sm sm:text-base text-zinc-950 dark:text-white">
              {language === "ar"
                ? `ما هي نقاط الدعم والمقاومة المحسوبة لسهم ${nameAr} (${symbol})؟`
                : `What are the calculated support and resistance levels for ${nameEn} (${symbol})?`}
            </h3>
            <p className="mt-2 text-xs sm:text-sm font-medium text-zinc-700 dark:text-zinc-300 leading-relaxed">
              {pivotPoints
                ? language === "ar"
                  ? `وفقاً لمعادلات نقاط الارتكاز الكلاسيكية (Pivot Points) لسهم ${nameAr} (${symbol})، تقع نقطة الارتكاز المحورية عند ${formatStockPrice(pivotPoints.P)} ${currencyLabel}، بينما تقع مستويات الدعم الفنية عند ${formatStockPrice(pivotPoints.S1)} ${currencyLabel} (دعم أول S1) و ${formatStockPrice(pivotPoints.S2)} ${currencyLabel} (دعم ثانٍ S2)، ومستويات المقاومة عند ${formatStockPrice(pivotPoints.R1)} ${currencyLabel} (مقاومة أولى R1) و ${formatStockPrice(pivotPoints.R2)} ${currencyLabel} (مقاومة ثانية R2).`
                  : `Based on classic Pivot Point calculations for ${nameEn} (${symbol}), the central pivot point stands at ${formatStockPrice(pivotPoints.P)} ${currency}, with primary support levels at ${formatStockPrice(pivotPoints.S1)} ${currency} (S1) and ${formatStockPrice(pivotPoints.S2)} ${currency} (S2), and overhead resistance levels at ${formatStockPrice(pivotPoints.R1)} ${currency} (R1) and ${formatStockPrice(pivotPoints.R2)} ${currency} (R2).`
                : language === "ar"
                  ? `يتم حساب مستويات الدعم والمقاومة لسهم ${nameAr} (${symbol}) آلياً بناءً على أعلى وأدنى سعر وسعر الإغلاق اليومي.`
                  : `Support and resistance levels for ${nameEn} (${symbol}) are automatically computed from daily high, low, and close prices.`}
            </p>
          </div>

          <div className="p-4 border-2 border-black dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-800/80">
            <h3 className="font-black text-sm sm:text-base text-zinc-950 dark:text-white">
              {language === "ar"
                ? `أدوات إضافية لتحليل سهم ${nameAr} (${symbol}) ومقارنته بالسوق`
                : `Additional Quantitative Tools for ${nameEn} (${symbol})`}
            </h3>
            <div className="mt-3 flex flex-wrap gap-2 text-xs font-black">
              <Link href={isGccStock ? "/chat" : isSaudiStock ? "/scanner/ai?market=tasi" : "/scanner/ai"} className="px-3 py-1.5 border-2 border-black bg-[#FFE600] text-black hover:underline" prefetch={false}>
                {language === "ar" ? (isGccStock ? "اسأل الشات الذكي عن السهم" : "محلل الأسهم بالذكاء الاصطناعي") : (isGccStock ? "Ask the AI Chat" : isSaudiStock ? "TASI AI Stock Analyzer" : "EGX AI Stock Analyzer")}
              </Link>
              {isGccStock ? (
                <Link href={gccDirectoryHref} className="px-3 py-1.5 border-2 border-black dark:border-white bg-white dark:bg-zinc-900 text-zinc-900 dark:text-white hover:underline" prefetch={false}>
                  {language === "ar" ? `دليل أسهم ${gccMarketNameAr}` : `${gccMarketNameEn} Directory`}
                </Link>
              ) : (
              <Link href={isSaudiStock ? "/fair-value?market=tasi" : "/fair-value"} className="px-3 py-1.5 border-2 border-black dark:border-white bg-white dark:bg-zinc-900 text-zinc-900 dark:text-white hover:underline" prefetch={false}>
                {language === "ar" ? "حاسبة السعر العادل ومؤشر الرخص" : (isSaudiStock ? "TASI Fair Value Screener" : "EGX Fair Value Screener")}
              </Link>
              )}
              {!isSaudiStock && !isGccStock && (
                <>
                  <Link href="/blogs/egx33-sharia-compliant-stocks-egypt-guide" className="px-3 py-1.5 border-2 border-black dark:border-white bg-white dark:bg-zinc-900 text-zinc-900 dark:text-white hover:underline" prefetch={false}>
                    {language === "ar" ? "دليل مؤشر EGX33 ومكوناته الرسمية" : "EGX33 Guide and Official Constituents"}
                  </Link>
                  <Link href="/sharia" className="px-3 py-1.5 border-2 border-black dark:border-white bg-white dark:bg-zinc-900 text-zinc-900 dark:text-white hover:underline" prefetch={false}>
                    {language === "ar" ? "فحص التوافق الشرعي EGX33" : "EGX33 Sharia Compliance"}
                  </Link>
                  <Link href="/blogs/best-egx-stock-analysis-software" className="px-3 py-1.5 border-2 border-black dark:border-white bg-white dark:bg-zinc-900 text-zinc-900 dark:text-white hover:underline" prefetch={false}>
                    {language === "ar" ? "دليل أفضل برامج تحليل البورصة المصرية" : "Best EGX Analysis Software Guide"}
                  </Link>
                </>
              )}
              {isSaudiStock && (
                <Link href="/stocks" className="px-3 py-1.5 border-2 border-black dark:border-white bg-white dark:bg-zinc-900 text-zinc-900 dark:text-white hover:underline" prefetch={false}>
                  {language === "ar" ? "دليل أسهم السوق السعودي (تاسي)" : "Saudi Exchange (TASI) Directory"}
                </Link>
              )}
            </div>
          </div>
        </div>

        <p className="mt-6 pt-4 border-t border-zinc-300 dark:border-zinc-700 text-[11px] font-semibold text-zinc-600 dark:text-zinc-400 text-center">
          {language === "ar"
            ? "⚠️ تنويه قانوني: البيانات والمؤشرات الفنية المعروضة لسهم " + nameAr + " (" + symbol + ") هي قراءات إحصائية آلية لأغراض الدراسة والبحث فقط، ولا تعد توصية استثمارية أو دعوة للشراء أو البيع."
            : "⚠️ Legal Notice: All technical indicators and data displayed for " + nameEn + " (" + symbol + ") are automated statistical readings for educational and research purposes only, and do not constitute investment advice or a solicitation to buy or sell."}
        </p>
      </div>

    </div>
  );
}
