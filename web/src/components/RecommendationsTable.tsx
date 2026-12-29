"use client";

import React, { useState, useEffect, useMemo, useCallback, useRef, Suspense } from "react";
import { createPortal } from "react-dom";
import { useRouter, useSearchParams } from "next/navigation";
import Link from "next/link";
import { validClosedRecommendationId, selectExactClosedRecommendation } from "@/lib/closed-recommendation-link";
import { hfAuthFetch, hfPublicFetch } from "@/lib/hf-browser-client";
import { useAuth } from "@/contexts/AuthContext";
import { useLanguage } from "@/contexts/LanguageContext";
import { useMarket } from "@/contexts/MarketContext";
import { useAIScanner } from "@/contexts/AIScannerContext";
import { isSaudiSymbol } from "@/lib/saudi-stocks";
import { percentageChangeSinceEntry } from "@/lib/recommendationMetrics";
import StockLogo from "./StockLogo";
import SignalExplanation from "./SignalExplanation";
import { explainSignal, finiteNumber } from "@/lib/signal-explanation";
import { useTheme } from "@/contexts/ThemeContext";
import TradingViewChart from "./TradingViewChartDynamic";
import type { CustomMarker } from "./TradingViewChart";
import type { Candle } from "@/lib/indicators";
import RecommendationCalendar from "./RecommendationCalendar";
import ShortSwingsTab from "./ShortSwingsTab";
import { requestShortSwings } from "@/lib/short-swings-client";
import FastScannerTab from "./FastScannerTab";
import TradeStrategyTabs, { strategyFromTab, tradeViewFromQuery, type TradeStrategy } from "./TradeStrategyTabs";
import SystemsComparisonTab from "./SystemsComparisonTab";
import {
    Search, Filter, AlertTriangle, RefreshCw, ChevronLeft, ChevronRight, ChevronDown, ChevronUp, Clock,
    TrendingUp, TrendingDown, Layers, Info, CheckCircle2, X, BarChart2,
    Target, ShieldAlert, Cpu, BookOpen, TrendingUp as Bullish, Calendar,
    Award, ArrowUpRight, ArrowDownRight, Minus, ExternalLink, ShieldCheck,
    Share2, Loader2, Download, Check, Copy, Send, MessageCircle, Lock, Crown,
    LineChart, PieChart, BarChart3, Activity, History, Trophy, Zap, Scale
} from "lucide-react";
import { isShariaCompliant } from "@/lib/shariaStocks";
import { toPng } from "html-to-image";
import { getPublicMarketOverview, predictStock } from "@/lib/api";
import { fetchUserQuotaCached } from "@/lib/user-quota-client";

function translateRationaleText(text: string, type: "brief" | "tech" | "fund", symbol: string = "", currencyCode: string = "EGP"): string {
    if (!text) return "";
    
    // Helper to translate sector
    const translateSector = (sectorAr: string) => {
        if (!sectorAr) return "Speculative Sector";
        const sectorArClean = sectorAr.replace("قطاع ", "").trim();
        if (sectorArClean.includes("العقارات")) return "Real Estate";
        if (sectorArClean.includes("الخدمات المالية")) return "Financial Services";
        if (sectorArClean.includes("البناء") || sectorArClean.includes("التشيد") || sectorArClean.includes("التشييد")) return "Construction";
        if (sectorArClean.includes("المواد الخام") || sectorArClean.includes("التعدين")) return "Materials";
        if (sectorArClean.includes("المرافق") || sectorArClean.includes("الطاقة")) return "Utilities";
        if (sectorArClean.includes("الرعاية الصحية") || sectorArClean.includes("الأدوية")) return "Health Care";
        if (sectorArClean.includes("الأغذية") || sectorArClean.includes("المشروبات")) return "Food & Beverage";
        if (sectorArClean.includes("الاتصالات") || sectorArClean.includes("المعلومات")) return "Telecom";
        if (sectorArClean.includes("الكيماويات") || sectorArClean.includes("الأسمدة")) return "Chemicals";
        if (sectorArClean.includes("الصناعات التحويلية") || sectorArClean.includes("السلع")) return "Industrial Goods";
        return "Speculative Sector";
    };

    if (type === "brief") {
        const rsiMatch = text.match(/RSI\s*\(?(\d+)\)?|\(?(\d+)\)?\s*RSI/i);
        const adxMatch = text.match(/ADX\s*\(?(\d+)\)?|\(?(\d+)\)?\s*ADX/i);
        const rsi = rsiMatch ? (rsiMatch[1] || rsiMatch[2]) : "N/A";
        const adx = adxMatch ? (adxMatch[1] || adxMatch[2]) : "N/A";

        const entryMatch = text.match(/(?:سعر دخول مقترح حول|دخول حول)\s*(\d+(?:\.\d+)?)/);
        const t1Match = text.match(/(?:هدفاً أولاً عند|مستهدفين هدفاً أولاً عند)\s*(\d+(?:\.\d+)?)/);
        const t2Match = text.match(/(?:هدفاً ثانياً عند|وهدفاً ثانياً عند)\s*(\d+(?:\.\d+)?)/);
        const slMatch = text.match(/(?:وقف خسارة عند|وضع وقف خسارة عند)\s*(\d+(?:\.\d+)?)/);

        const entry = entryMatch ? entryMatch[1] : "N/A";
        const t1 = t1Match ? t1Match[1] : "N/A";
        const t2 = t2Match ? t2Match[1] : "N/A";
        const sl = slMatch ? slMatch[1] : "N/A";

        if (!rsiMatch && !adxMatch && !entryMatch && !t1Match && !t2Match && !slMatch) {
            return text;
        }

        return `Stock "${symbol}" shows an excellent speculative opportunity supported by RSI (${rsi}) and ADX (${adx}) trend indicator. A suggested entry price has been set around ${entry} ${currencyCode}, targeting a first target at ${t1} ${currencyCode} and a second target at ${t2} ${currencyCode}, with a stop loss placed at ${sl} ${currencyCode} to protect the portfolio.`;
    }

    if (type === "tech") {
        let translatedSentences: string[] = [];

        // 1. RSI sentence
        const rsiValMatch = text.match(/RSI.*?(\d+)/i) || text.match(/القوة النسبية.*?(\d+)/);
        if (rsiValMatch) {
            const rsi = rsiValMatch[1];
            if (text.includes("مرتفع") || text.includes("تشبع شراء")) {
                translatedSentences.push(`The Relative Strength Index (RSI) is high at ~${rsi}, indicating strong buying momentum and placing the stock in overbought territory.`);
            } else if (text.includes("منخفض") || text.includes("تشبع بيعي")) {
                translatedSentences.push(`The Relative Strength Index (RSI) is low at ~${rsi}, indicating that the stock has reached oversold territory, signaling the start of a technical bullish rebound.`);
            } else {
                translatedSentences.push(`The Relative Strength Index (RSI) is stable at ~${rsi}, opening the way for further steady technical upside without reaching overbought levels.`);
            }
        }

        // 2. ADX sentence
        const adxValMatch = text.match(/ADX.*?(\d+)/i) || text.match(/الاتجاه.*?(\d+)/);
        if (adxValMatch) {
            const adx = adxValMatch[1];
            if (text.includes("اتجاه صاعد واضح") || text.includes("استمرار الزخم")) {
                translatedSentences.push(`The Average Directional Index (ADX) at ~${adx} confirms a clear, strong uptrend that supports continued momentum.`);
            } else {
                translatedSentences.push(`The Average Directional Index (ADX) at ~${adx} points to an accumulation phase and the beginning of a new technical trend.`);
            }
        }

        // 3. EMA/MA sentence
        const emaMatch = text.match(/المتوسط.*?50.*?(\d+(?:\.\d+)?)/) || text.match(/50.*?المتوسط.*?(\d+(?:\.\d+)?)/);
        if (emaMatch) {
            const ema = emaMatch[1];
            if (text.includes("فوق المتوسط")) {
                translatedSentences.push(`The stock price remains above the 50-day moving average (${ema} ${currencyCode}), providing a positive signal in the short term.`);
            } else {
                translatedSentences.push(`The stock is trading near a key technical support level, with expectations of a bullish rebound above the 50-day moving average (${ema} ${currencyCode}).`);
            }
        } else if (text.includes("المتوسط 50 يوم") || text.includes("المتوسط المتحرك")) {
            translatedSentences.push(`The stock is trading near a key technical support level, with expectations of a bullish rebound above the 50-day moving average.`);
        }

        if (translatedSentences.length === 0) return text;
        return translatedSentences.join(" ");
    }

    if (type === "fund") {
        let translatedSentences: string[] = [];

        // 1. Sector sentence
        const sectorMatch = text.match(/ينتمي السهم لقطاع\s+(.*?)\s+وهو/) || text.match(/ينتمي السهم لقطاع\s+(.*?)\s+وقوي/);
        if (sectorMatch) {
            const sectorEng = translateSector(sectorMatch[1]);
            translatedSentences.push(`The stock belongs to the ${sectorEng} sector, which is a strong and supportive sector.`);
        } else if (text.includes("ينتمي السهم لقطاع")) {
            translatedSentences.push(`The stock belongs to a strong and supportive sector.`);
        }

        // 2. P/E sentence
        const peMatch = text.match(/P\/E.*?(\d+(?:\.\d+)?)/i) || text.match(/مكرر ربحية.*?(\d+(?:\.\d+)?)/);
        if (peMatch) {
            const pe = peMatch[1];
            translatedSentences.push(`The stock trades at a reasonable Price-to-Earnings (P/E) ratio of approximately ${pe}x, making it an attractive option.`);
        }

        // 3. EPS sentence
        const epsMatch = text.match(/EPS.*?(\d+(?:\.\d+)?)/i) || text.match(/ربحية سهم.*?(\d+(?:\.\d+)?)/);
        if (epsMatch) {
            const eps = epsMatch[1];
            translatedSentences.push(`The company recorded Earnings Per Share (EPS) of ${eps} ${currencyCode}, supporting future operational growth.`);
        }

        if (translatedSentences.length === 0) return text;
        return translatedSentences.join(" ");
    }

    return text;
}

interface RecommendationsTableProps {
    isLandingPage?: boolean;
    limit?: number;
    hideTelegramToggle?: boolean;
    analyticsOnly?: boolean;
}

const fmtStockPrice = (val: number | null | undefined, referencePrice?: number | null): string => {
    if (val === null || val === undefined || isNaN(Number(val))) return "—";
    const num = Number(val);
    const ref = (referencePrice != null && !isNaN(Number(referencePrice))) ? Number(referencePrice) : num;
    const decimals = (ref > 0 && ref < 2.0) || (num > 0 && num < 2.0) ? 3 : 2;
    return num.toFixed(decimals);
};

type SpotlightCardProps = {
    children: React.ReactNode;
    className?: string;
    glowColor?: string;
    radius?: number;
};

function SpotlightCard({ children, className = "", glowColor, radius = 250 }: SpotlightCardProps) {
    const [coords, setCoords] = useState({ x: 0, y: 0 });
    const [isHovered, setIsHovered] = useState(false);
    const cardRef = useRef<HTMLDivElement>(null);
    const { theme } = useTheme();

    const handleMouseMove = (e: React.MouseEvent<HTMLDivElement>) => {
        if (!cardRef.current) return;
        const rect = cardRef.current.getBoundingClientRect();
        setCoords({
            x: e.clientX - rect.left,
            y: e.clientY - rect.top,
        });
    };

    // Gold/amber glow that matches the site's branding
    const defaultGlow = theme === "dark" ? "rgba(245, 158, 11, 0.16)" : "rgba(245, 158, 11, 0.08)";
    const finalGlow = glowColor || defaultGlow;

    return (
        <div
            ref={cardRef}
            onMouseMove={handleMouseMove}
            onMouseEnter={() => setIsHovered(true)}
            onMouseLeave={() => setIsHovered(false)}
            className={`relative overflow-hidden ${className}`}
        >
            <div
                className="absolute inset-0 pointer-events-none transition-opacity duration-300 z-0"
                style={{
                    opacity: isHovered ? 1 : 0,
                    background: `radial-gradient(${radius}px circle at ${coords.x}px ${coords.y}px, ${finalGlow}, rgba(245, 158, 11, 0.02) 40%, transparent 80%)`,
                }}
            />
            {children}
        </div>
    );
}

function MarketOverviewSummary({ isAr, onOpen }: { isAr: boolean; onOpen: () => void }) {
    const { market, isSaudi } = useMarket();
    const [overview, setOverview] = useState<{ status: any; breadth: any } | null>(null);
    useEffect(() => {
        const controller = new AbortController();
        setOverview(null);
        getPublicMarketOverview(controller.signal)
            .then(setOverview)
            .catch(() => { if (!controller.signal.aborted) setOverview(null); });
        return () => controller.abort();
    }, [market]);

    const changePct = (rows: any[] | undefined) => {
        if (!rows || rows.length < 2) return null;
        const sorted = [...rows].sort((a, b) => String(a.date).localeCompare(String(b.date)));
        const previous = Number(sorted[sorted.length - 2]?.close);
        const latest = Number(sorted[sorted.length - 1]?.close);
        return previous > 0 && latest > 0 ? (latest / previous - 1) * 100 : null;
    };
    const egx30Change = changePct(overview?.status?.egx30);
    const egx100Change = changePct(overview?.status?.egx100);
    const tasiChange = changePct(overview?.status?.tasi);
    const breadth = overview?.breadth;
    const regime = String(overview?.status?.regime || "").toLowerCase();
    const regimeLabel = isAr
        ? ({ panic: "ذعر", bear: "هابط", trending_down: "هابط", sideways: "عرضي", bull: "صاعد", trending_up: "صاعد" } as Record<string, string>)[regime] || "غير متاح"
        : regime.replaceAll("_", " ") || "Unavailable";
    const fmtPct = (value: number | null) => value == null ? "—" : `${value > 0 ? "+" : ""}${value.toFixed(2)}%`;
    const pctClass = (value: number | null) => value == null ? "text-zinc-400" : value >= 0 ? "text-emerald-500" : "text-rose-500";

    const indexCards = isSaudi
        ? [
            { label: "TASI", value: fmtPct(tasiChange), cls: pctClass(tasiChange) },
            { label: isAr ? "السوق" : "Exchange", value: "TADAWUL", cls: "text-emerald-500" },
        ]
        : [
            { label: "EGX30", value: fmtPct(egx30Change), cls: pctClass(egx30Change) },
            { label: "EGX100", value: fmtPct(egx100Change), cls: pctClass(egx100Change) },
        ];

    return (
        <section className="border-4 border-black dark:border-white bg-white dark:bg-zinc-950 p-3 sm:p-4 shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_rgba(255,255,255,0.15)] space-y-3" dir={isAr ? "rtl" : "ltr"}>
            <div className="flex items-center justify-between gap-3">
                <div>
                    <h3 className="text-sm sm:text-base font-black text-zinc-950 dark:text-white">{isAr ? "ملخص السوق العام" : "Market overview"}</h3>
                    <p className="text-[10px] text-zinc-500 mt-1">{isAr ? "أداء المؤشرات واتساع حركة الأسهم" : "Index performance and market breadth"}</p>
                </div>
                <button onClick={onOpen} className="shrink-0 inline-flex items-center gap-1.5 bg-amber-400 px-3 py-2 text-[10px] sm:text-xs font-black text-zinc-950 hover:bg-amber-300 transition-colors">
                    {isAr ? "اتجاه السوق والتفاصيل" : "Market trend & details"}<ArrowUpRight className="h-3.5 w-3.5" />
                </button>
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-5 gap-2">
                {[
                    { label: isAr ? "حالة السوق" : "Market regime", value: regimeLabel, cls: regime === "panic" || regime.includes("down") || regime === "bear" ? "text-rose-500" : "text-sky-500" },
                    ...indexCards,
                    { label: isAr ? "أسهم صاعدة / هابطة" : "Advancing / declining", value: breadth ? `${breadth.advancing ?? "—"} / ${breadth.declining ?? "—"}` : "—", cls: "text-zinc-900 dark:text-white" },
                    { label: isAr ? "متوسط نسبة السيولة" : "Avg. volume ratio", value: breadth?.volume_ratio == null ? "—" : `${Number(breadth.volume_ratio).toFixed(2)}×`, cls: "text-zinc-900 dark:text-white" },
                ].map((item) => <div key={item.label} className="min-w-0 border border-zinc-200 dark:border-white/10 bg-zinc-50 dark:bg-zinc-900/50 p-2.5">
                    <div className="truncate text-[9px] font-bold text-zinc-500">{item.label}</div>
                    <div className={`mt-1 truncate font-mono text-sm font-black ${item.cls}`} dir="ltr">{item.value}</div>
                </div>)}
            </div>
        </section>
    );
}

function RecommendationsTableContent({ isLandingPage = false, limit = Infinity, hideTelegramToggle = false, analyticsOnly = false }: RecommendationsTableProps) {
    const { user, loading: authLoading } = useAuth();
    const { language } = useLanguage();
    const { market, isSaudi } = useMarket();
    const { theme } = useTheme();
    const router = useRouter();
    const searchParams = useSearchParams();
    const tabParam = searchParams.get("tab");
    const closeOnly = searchParams.has("closed_id");
    const closedLinkId = closeOnly ? searchParams.get("closed_id") : searchParams.get("recommendation_id");
    const linkedTab = closeOnly ? "closed" : "all";
    const closedLinkMarket = searchParams.get("market");
    const isAr = language === "ar";

    const isRowSaudi = useCallback((row: any): boolean => {
        if (row?.currency === "SAR" || row?.exchange === "TADAWUL" || isSaudiSymbol(String(row?.symbol || ""))) return true;
        if (row?.currency === "EGP" || row?.exchange === "EGX") return false;
        return isSaudi;
    }, [isSaudi]);
    const getRowCurrencyCode = useCallback((row: any): "SAR" | "EGP" => (isRowSaudi(row) ? "SAR" : "EGP"), [isRowSaudi]);
    const getRowCurrencyLabel = useCallback(
        (row: any): string => (isRowSaudi(row) ? (isAr ? "ر.س" : "SAR") : (isAr ? "ج.م" : "EGP")),
        [isAr, isRowSaudi]
    );

    // Use AIScannerContext for caching data and strictly isolate rows to the active market
    const { recommendations: contextRecommendations, recsLoading, recsError, loadRecommendations } = useAIScanner();
    const recommendations = useMemo(
        () => contextRecommendations.filter((row: any) => row?.locked === true || (isSaudi ? isRowSaudi(row) : !isRowSaudi(row))),
        [contextRecommendations, isSaudi, isRowSaudi],
    );

    // Outdated warning retry state
    const [isOutdated, setIsOutdated] = useState(false);
    const [hasProAccess, setHasProAccess] = useState(false);
    const proRefreshViewerRef = useRef<string | null>(null);

    // Detail dialog state
    const [selectedRow, setSelectedRow] = useState<any>(null);
    const [closureNotice, setClosureNotice] = useState<{ kind: "loading" | "locked" | "missing" | "error"; row?: any } | null>(null);
    const closeRecommendation = useCallback(() => {
        setSelectedRow(null);
        setClosureNotice(null);
        if (closedLinkId !== null) {
            const url = new URL(window.location.href);
            url.searchParams.delete("closed_id");
            url.searchParams.delete("recommendation_id");
            window.history.replaceState(window.history.state, "", url);
        }
    }, [closedLinkId]);
    useEffect(() => {
        if (isLandingPage || tabParam !== linkedTab || closedLinkId === null) {
            setClosureNotice(null);
            setSelectedRow((current: any) => current?._closedLinkViewer !== undefined ? null : current);
            return;
        }
        setSelectedRow(null);
        setClosureNotice({ kind: "loading" });
        if (authLoading) return;
        if (!validClosedRecommendationId(closedLinkId) || (closedLinkMarket !== "egx" && closedLinkMarket !== "tasi")) {
            setClosureNotice({ kind: "missing" });
            return;
        }
        if (market !== closedLinkMarket) return; // wait for MarketContext to apply the URL
        const controller = new AbortController();
        const viewer = user?.id ?? "anonymous";
        const query = new URLSearchParams({ [closeOnly ? "closed_id" : "recommendation_id"]: closedLinkId, market: closedLinkMarket, scope: user ? "user" : "public", limit: "1" });
        void (async () => {
            try {
                const response = await hfAuthFetch(`/api/ai_bot/recommendations?${query}`, {
                    cache: "no-store", signal: controller.signal,
                }, { requireToken: Boolean(user) });
                if (!response.ok) throw new Error("Closure unavailable");
                const row = selectExactClosedRecommendation(await response.json(), closedLinkId, closedLinkMarket, closeOnly);
                if (controller.signal.aborted) return;
                if (!row) setClosureNotice({ kind: "missing" });
                else if (row.identity_locked === true) setClosureNotice({ kind: "locked", row });
                else {
                    setClosureNotice(null);
                    setSelectedRow({ ...row, _closedLinkViewer: viewer, _closedLinkMarket: closedLinkMarket });
                }
            } catch {
                if (!controller.signal.aborted) setClosureNotice({ kind: "error" });
            }
        })();
        return () => controller.abort();
    }, [isLandingPage, authLoading, user?.id, market, closedLinkId, closedLinkMarket, tabParam, closeOnly, linkedTab]);
    const [modalCandles, setModalCandles] = useState<Candle[]>([]);
    const [mounted, setMounted] = useState(false);

    useEffect(() => {
        setModalCandles([]);
    }, [selectedRow?.id, selectedRow?.symbol]);

    useEffect(() => {
        setMounted(true);
    }, []);

    useEffect(() => {
        let active = true;
        if (!user) {
            setHasProAccess(false);
            return () => { active = false; };
        }
        let checking = false;
        const checkPlan = async (forceRefresh = false) => {
            if (checking) return;
            checking = true;
            try {
                const payload = await fetchUserQuotaCached(user.id, { force: forceRefresh });
                const pro = payload?.plan?.is_pro === true;
                if (active) setHasProAccess(pro);
            } catch {
                if (active) setHasProAccess(false);
            } finally {
                checking = false;
            }
        };
        const handleEntitlementsUpdated = (event?: Event) => {
            const custom = event as CustomEvent<{ is_pro?: boolean }> | undefined;
            if (custom?.detail?.is_pro === true && active) {
                setHasProAccess(true);
            }
            void checkPlan(true);
        };
        const handleStorageEvent = (e: StorageEvent) => {
            if (e.key === "egx_entitlements_timestamp" || e.key === "egx_pro_active") {
                if (e.key === "egx_pro_active" && e.newValue === "true" && active) {
                    setHasProAccess(true);
                }
                void checkPlan(true);
            }
        };

        void checkPlan(false);

        // Refresh only on explicit upgrade/entitlement events instead of tab-focus polling.
        window.addEventListener("egx:entitlements-updated", handleEntitlementsUpdated);
        window.addEventListener("storage", handleStorageEvent);
        return () => {
            active = false;
            window.removeEventListener("egx:entitlements-updated", handleEntitlementsUpdated);
            window.removeEventListener("storage", handleStorageEvent);
        };
    }, [user?.id]);

    // The market snapshot is cached for a day, but its redaction level is not.
    // If quota confirms Pro while the cached rows are still encrypted, reload
    // once immediately for the authenticated session.
    const hasEncryptedRecommendations = useMemo(
        () => recommendations.some(row => row.locked === true || row.identity_locked === true),
        [recommendations],
    );
    const previousPlanRef = useRef<boolean | null>(null);
    useEffect(() => {
        if (!user) {
            previousPlanRef.current = null;
            return;
        }
        const changed = previousPlanRef.current !== null && previousPlanRef.current !== hasProAccess;
        previousPlanRef.current = hasProAccess;
        if (changed) {
            void loadRecommendations(isLandingPage, true, limit !== Infinity ? limit : undefined, isSaudi ? "tasi" : "egx");
            setCalendarRefreshToken(value => value + 1);
        }
    }, [user?.id, hasProAccess, isLandingPage, limit, loadRecommendations, market]);
    useEffect(() => {
        if (!user || !hasProAccess || !hasEncryptedRecommendations) {
            proRefreshViewerRef.current = null;
            return;
        }
        if (proRefreshViewerRef.current !== user.id) {
            proRefreshViewerRef.current = user.id;
            void loadRecommendations(isLandingPage, true, limit !== Infinity ? limit : undefined, isSaudi ? "tasi" : "egx");
        }
    }, [user?.id, hasProAccess, hasEncryptedRecommendations, isLandingPage, limit, loadRecommendations, market]);

    // Interactive Filters (Scanner or Authenticated Landing Page)
    const [searchTerm, setSearchTerm] = useState("");
    const [selectedSector, setSelectedSector] = useState("");
    const [selectedSignal, setSelectedSignal] = useState("");
    const [mainTab, setMainTab] = useState<TradeStrategy>(() => strategyFromTab(tabParam));
    const [activeTab, setActiveTab] = useState<"active" | "closed" | "all" | "analytics">(
        analyticsOnly || tabParam === "analytics" ? "analytics" : tabParam === "closed" ? "closed" : tabParam === "all" ? "all" : "active"
    );
    useEffect(() => {
        setMainTab(strategyFromTab(tabParam));
        if (analyticsOnly || tabParam === "analytics") setActiveTab("analytics");
        else if (tabParam === "closed") setActiveTab("closed");
        else if (tabParam === "all") setActiveTab("all");
        else if (tabParam === "active" || tabParam === "bots") setActiveTab("active");
    }, [tabParam, analyticsOnly]);
    const [timeRange, setTimeRange] = useState<"all" | "7d" | "30d">("all");
    const [sortBy, setSortBy] = useState("precision");
    const [sortOrder, setSortOrder] = useState<"asc" | "desc">("desc");
    const [shariaOnly, setShariaOnly] = useState(false);
    const [currentPage, setCurrentPage] = useState(1);
    const [calendarRefreshToken, setCalendarRefreshToken] = useState(0);
    const [isMediumGuideOpen, setIsMediumGuideOpen] = useState(false);
    const itemsPerPage = 20;

    // Share card state
    const [shareRow, setShareRow] = useState<any>(null);
    // Half-screen Pro upsell shown when a Free user opens a locked row
    const [lockedModalOpen, setLockedModalOpen] = useState(false);
    const shareCardRef = useRef<HTMLDivElement>(null);
    const [isDownloading, setIsDownloading] = useState(false);
    const [isCopied, setIsCopied] = useState(false);
    const [shareCandles, setShareCandles] = useState<any[]>([]);
    const [loadingCandles, setLoadingCandles] = useState(false);

    // Translations
    const tDict = {
        title: { en: "Top Stocks Ranked by ML AI", ar: "أفضل الأسهم مرتبة بالذكاء الاصطناعي" },
        subtitle: {
            en: isSaudi
                ? "Universe: Saudi Tadawul (TASI) stocks evaluated by quantitative AI models. Stocks are ranked according to their AI Score, which rates the probability of beating the market in the next 30 days."
                : "Universe: EGX stocks evaluated by quantitative AI models. Stocks are ranked according to their AI Score, which rates the probability of beating the market in the next 30 days.",
            ar: isSaudi
                ? "النطاق: أسهم السوق السعودي (تداول / تاسي) مقيمة بنماذج كمية للذكاء الاصطناعي. يتم ترتيب الأسهم بناءً على تقييم الذكاء الاصطناعي الذي يحدد احتمالية التفوق على السوق خلال الـ 30 يوماً القادمة."
                : "النطاق: أسهم البورصة المصرية مقيمة بنماذج كمية للذكاء الاصطناعي. يتم ترتيب الأسهم بناءً على تقييم الذكاء الاصطناعي الذي يحدد احتمالية التفوق على السوق خلال الـ 30 يوماً القادمة.",
        },
        rank: { en: "Rank", ar: "الترتيب" },
        stockName: { en: "Company / Symbol", ar: "الشركة / الرمز" },
        country: { en: "Country", ar: "البلد" },
        aiScore: { en: "AI Score", ar: "تقييم الذكاء" },
        sector: { en: "Sector", ar: "القطاع" },
        signal: { en: "Signal", ar: "الإشارة" },
        techScore: { en: "Technical", ar: "الفني" },
        fundScore: { en: "Fundamental", ar: "الأساسي" },
        sentScore: { en: "Sentiment", ar: "المشاعر" },
        lowRisk: { en: "Low Risk", ar: "نسبة الأمان" },
        volume: { en: "Volume", ar: "الحجم" },
        noResults: { en: "No signals found matching criteria", ar: "لم يتم العثور على إشارات تطابق الاختيارات" },
        outdated: { en: "Data may be outdated. Retrying in 1 minute...", ar: "قد تكون البيانات قديمة. جاري إعادة المحاولة خلال دقيقة..." },
        retryBtn: { en: "Retry Now", ar: "أعد المحاولة الآن" },
        allSectors: { en: "All Sectors", ar: "جميع القطاعات" },
        allSignals: { en: "All Signals", ar: "جميع الإشارات" },
        buy: { en: "BUY", ar: "شراء" },
        sell: { en: "SELL", ar: "بيع" },
        exit: { en: "EXIT", ar: "خروج" },
        searchPlaceholder: { en: "Search by stock symbol or name...", ar: "ابحث برمز السهم أو الاسم..." },
        prev: { en: "Previous", ar: "السابق" },
        next: { en: "Next", ar: "التالي" },
        pageInfo: { en: "Page {page} of {pages}", ar: "صفحة {page} من {pages}" },
        totalRows: { en: "Total Stocks: {count}", ar: "إجمالي الأسهم: {count}" },
        status: { en: "Status", ar: "الحالة" },
        return: { en: "Return", ar: "العائد" },
        shariaOnly: { en: "Sharia-Compliant Only", ar: "المتوافقة شرعياً فقط" },
        shariaHint: {
            en: isSaudi
                ? "Show only Saudi Tadawul stocks screened for Sharia compliance (excludes conventional banks, insurance, alcohol, tobacco & pork)."
                : "Show only EGX stocks screened for Sharia compliance (excludes banks, insurance, alcohol, tobacco & pork).",
            ar: isSaudi
                ? "عرض أسهم السوق السعودي المتوافقة شرعياً فقط (يستثني البنوك التقليدية والتأمين والكحول والتبغ ولحم الخنزير)."
                : "عرض أسهم البورصة المصرية المتوافقة شرعياً فقط (يستثني البنوك والتأمين والكحول والتبغ ولحم الخنزير).",
        },
        halal: { en: "Halal", ar: "حلال" },
        shareTrade: { en: "Share Trade", ar: "مشاركة الصفقة" },
        shareCardTitle: { en: "Trade Signal Card", ar: "بطاقة الإشارة الفنية" },
        shareDownload: { en: "Download Image", ar: "تحميل الصورة" },
        shareX: { en: "Share on X", ar: "شارك على X" },
        shareTelegram: { en: "Share on Telegram", ar: "شارك على تيليجرام" },
        shareWhatsapp: { en: "Share on WhatsApp", ar: "شارك على واتساب" },
        shareFacebook: { en: "Share on Facebook", ar: "شارك على فيسبوك" },
        shareCopy: { en: "Copy", ar: "نسخ" },
        shareCopied: { en: "Copied!", ar: "تم النسخ!" },
        shareDownloading: { en: "Generating image...", ar: "جاري إنشاء الصورة..." },
        shareEntry: { en: "Entry", ar: "سعر الدخول" },
        shareTarget: { en: "Target", ar: "الهدف" },
        shareStop: { en: "Stop Loss", ar: "وقف الخسارة" },
        shareExit: { en: "Exit Price", ar: "سعر الخروج" },
        shareExitReason: { en: "Exit Reason", ar: "سبب الخروج" },
        shareClosedSignal: { en: "EXIT", ar: "خروج" },
        shareWinRate: { en: "Win Rate", ar: "نسبة النجاح" },
        shareScanDate: { en: "Scan Date", ar: "تاريخ الإشارة" },
        shareDisclaimer: { en: "Not financial advice. General technical indicators for research.", ar: "مؤشرات فنية عامة لأغراض البحث والدراسة وليست نصيحة مالية." },
        shareScore: { en: "AI Score", ar: "تقييم الذكاء" },
        shareSector: { en: "Sector", ar: "القطاع" },
        shareCurrent: { en: "Current", ar: "الحالي" },
    };

    const translate = (key: keyof typeof tDict) => {
        return tDict[key]?.[isAr ? "ar" : "en"] || key;
    };

    // Load recommendations from context. Freshness is handled by the shared
    // 5-minute window plus visibility refresh, so opening a tab does not fire a
    // request on every switch.
    useEffect(() => {
        loadRecommendations(isLandingPage, false, limit !== Infinity ? limit : undefined, isSaudi ? "tasi" : "egx");
    }, [loadRecommendations, isLandingPage, limit, market]);

    const refreshRecommendationData = useCallback(async () => {
        await loadRecommendations(isLandingPage, true, limit !== Infinity ? limit : undefined, isSaudi ? "tasi" : "egx");
        setCalendarRefreshToken(value => value + 1);
    }, [loadRecommendations, isLandingPage, limit, market]);

    // Outdated warning state on error
    useEffect(() => {
        if (recsError) {
            setIsOutdated(true);
        }
    }, [recsError]);

    // Close dialog on ESC key
    useEffect(() => {
        const handleEsc = (e: KeyboardEvent) => {
            if (e.key === "Escape") closeRecommendation();
        };
        window.addEventListener("keydown", handleEsc);
        return () => window.removeEventListener("keydown", handleEsc);
    }, [closeRecommendation]);

    // Fetch candles for sharing
    useEffect(() => {
        if (!shareRow) {
            setShareCandles([]);
            return;
        }
        const fetchShareCandles = async () => {
            setLoadingCandles(true);
            try {
                const symbolBase = shareRow.symbol.split('.')[0];
                const rowIsSaudi = isRowSaudi(shareRow);
                const exchange = shareRow.exchange || (rowIsSaudi ? "TADAWUL" : "EGX");
                const res = await hfPublicFetch(`/api/ai_bot/candles?symbol=${encodeURIComponent(symbolBase)}&exchange=${encodeURIComponent(exchange)}&market=${rowIsSaudi ? "tasi" : "egx"}&limit=120`, undefined, { cacheTtlMs: 60_000 });
                if (!res.ok) throw new Error(`Candles fetch failed: ${res.status}`);
                const data = await res.json();
                const candles = (data?.candles || []).map((c: any) => ({
                    date: c.date,
                    open: c.open ?? c.close,
                    high: c.high ?? c.close,
                    low: c.low ?? c.close,
                    close: c.close
                }));
                const sorted = candles.sort((a: any, b: any) => new Date(a.date).getTime() - new Date(b.date).getTime());
                const isClosed = shareRow.status?.toLowerCase() === "win" || shareRow.status?.toLowerCase() === "loss";
                let sliceStart = Math.max(0, sorted.length - 60);
                if (isClosed && shareRow.updated_at) {
                    const exitDateStr = new Date(shareRow.updated_at).toISOString().split('T')[0];
                    const exitIdx = sorted.findIndex((c: any) => c.date >= exitDateStr);
                    if (exitIdx !== -1) {
                        sliceStart = Math.max(0, exitIdx - 15);
                    }
                } else if (shareRow.created_at) {
                    const signalDateStr = new Date(shareRow.created_at).toISOString().split('T')[0];
                    const signalIdx = sorted.findIndex((c: any) => c.date >= signalDateStr);
                    if (signalIdx !== -1) {
                        sliceStart = Math.max(0, signalIdx - 10);
                    }
                }
                setShareCandles(sorted.slice(sliceStart));
            } catch (err) {
                console.error("Error loading share candles", err);
            } finally {
                setLoadingCandles(false);
            }
        };
        fetchShareCandles();
    }, [shareRow, isRowSaudi]);

    // Handle Landing Page Clicks Redirection for unauthenticated users
    const handleLandingClick = (e: React.MouseEvent) => {
        if (isLandingPage && !user) {
            e.preventDefault();
            e.stopPropagation();
            router.push("/scanner/backtests");
        }
    };

    const handleStockClick = (row: any) => {
        if (isLandingPage && !user) {
            router.push("/scanner/backtests");
        } else {
            const base = row?.id != null
                ? recommendations.find(r => r?.id != null && String(r.id) === String(row.id))
                : undefined;
            setSelectedRow(base ? {
                ...base,
                ...row,
                created_at: base.created_at || row.created_at,
                top_reasons: row.top_reasons ?? base.top_reasons ?? null,
                rich_details: row.rich_details ?? base.rich_details ?? null,
                adjustments: (Array.isArray(row.adjustments) && row.adjustments.length > 0)
                    ? row.adjustments
                    : (Array.isArray(base.adjustments) ? base.adjustments : []),
                exit_reason: row.exit_reason || base.exit_reason || null,
                exit_reason_ar: row.exit_reason_ar || base.exit_reason_ar || null,
                exit_reason_en: row.exit_reason_en || base.exit_reason_en || null,
                updated_at: row.updated_at || row._calendarEventAt || base.updated_at || row.created_at,
            } : row);
        }
    };

    // Opens sign-in for anonymous visitors and Pro upsell for Free members.
    const handleLockedClick = (e: React.MouseEvent) => {
        e.stopPropagation();
        setLockedModalOpen(true);
    };

    const renderLockedUpsellModal = () => {
        if (!lockedModalOpen) return null;
        return createPortal(
            <div
                className="fixed inset-0 z-[2147483647] flex flex-col bg-black/70 backdrop-blur-sm"
                onClick={() => setLockedModalOpen(false)}
                dir={isAr ? "rtl" : "ltr"}
            >
                {/* Half-screen sheet sliding from the bottom */}
                <div
                    className="mt-auto w-full h-1/2 max-h-[50vh] bg-white dark:bg-zinc-950 border-t-4 border-black dark:border-white shadow-[0_-8px_0_rgba(0,0,0,0.35)] flex flex-col items-center justify-center gap-5 p-8 text-center animate-in slide-in-from-bottom-6 duration-200"
                    onClick={(e) => e.stopPropagation()}
                >
                    <button
                        onClick={() => setLockedModalOpen(false)}
                        className="absolute top-4 end-4 w-9 h-9 flex items-center justify-center border-2 border-black dark:border-white bg-white dark:bg-zinc-900 text-black dark:text-white hover:bg-rose-600 hover:text-white hover:border-rose-600 transition-colors font-black"
                        aria-label="Close"
                    >
                        <X className="w-4 h-4" />
                    </button>
                    <div className="w-16 h-16 rounded-full bg-amber-400 border-4 border-black flex items-center justify-center shadow-[3px_3px_0px_rgba(0,0,0,1)]">
                        <Lock className="w-8 h-8 text-black" />
                    </div>
                    <div className="text-2xl font-black uppercase tracking-wide text-black dark:text-white">
                        {!user ? (isAr ? "سجّل الدخول لفتح الصفقة" : "Sign in to unlock") : (isAr ? "صفقة لبرو فقط" : "Pro-only trade")}
                    </div>
                    <div className="text-sm font-bold text-zinc-600 dark:text-zinc-400 max-w-md leading-relaxed">
                        {!user
                            ? (isAr ? "بيانات السهم مشفرة. سجّل الدخول لعرض الصفقات المجانية المتاحة بعد تأخير 15 يوماً." : "Stock details are encrypted. Sign in to see Free trades after the 15-day delay.")
                            : (isAr ? "بيانات السهم ده متاحة فوراً لمشتركي Pro." : "This stock's details are available instantly to Pro subscribers.")}
                    </div>
                    <button
                        onClick={() => { setLockedModalOpen(false); router.push(!user ? "/login?redirect=%2Fscanner%2Fbacktests%3Ftab%3Dbots" : "/pricing"); }}
                        className="w-full max-w-sm h-14 inline-flex items-center justify-center gap-2 border-4 border-black bg-amber-300 hover:bg-amber-400 text-black text-base font-black uppercase tracking-wider shadow-[4px_4px_0px_rgba(0,0,0,1)] active:translate-x-[2px] active:translate-y-[2px] active:shadow-none transition-all"
                    >
                        {!user ? <Lock className="w-5 h-5" /> : <Crown className="w-5 h-5" />}
                        {!user ? (isAr ? "تسجيل الدخول" : "Sign in") : (isAr ? "اشترك الآن في Pro" : "Subscribe to Pro")}
                    </button>
                    <button
                        onClick={() => setLockedModalOpen(false)}
                        className="text-xs font-black uppercase tracking-widest text-zinc-400 hover:text-zinc-600 dark:hover:text-zinc-200 transition-colors"
                    >
                        {isAr ? "لأ، شكراً" : "No thanks"}
                    </button>
                </div>
            </div>,
            document.body
        );
    };

    const renderLockedCell = () => (
        <span className="select-none rounded-md border-2 border-amber-500/50 bg-amber-500/10 px-2.5 py-1 text-[11px] font-black tracking-[0.25em] text-amber-600 dark:text-amber-400 inline-flex items-center gap-1.5" title={isAr ? "الاسم مشفر — متاح للبرو" : "Name encrypted — Pro only"}>
            <Lock className="w-3.5 h-3.5 shrink-0" />
            {isAr ? "اسم مشفر" : "ENCRYPTED"}
        </span>
    );

    const tabCounts = useMemo(() => {
        const seenKeys = new Set<string>();
        const deduped = recommendations.filter(r => {
            if (r.locked === true) return true;
            const key = r.id || `${r.symbol}_${r.created_at}_${r.status}`;
            if (seenKeys.has(key)) return false;
            seenKeys.add(key);
            return true;
        });
        let items = deduped;
        if (shariaOnly) {
            items = items.filter(r => r.locked === true || isShariaCompliant(r.symbol));
        }

        const active = items.filter(r => {
            const s = (r.status || "").toLowerCase();
            return s !== "win" && s !== "loss" && s !== "cancelled";
        });
        const closed = items.filter(r => {
            const s = (r.status || "").toLowerCase();
            return s === "win" || s === "loss";
        });
        return {
            activeCount: active.length,
            closedCount: closed.length,
            totalCount: items.length
        };
    }, [recommendations, shariaOnly]);

    // Active counts for the other strategies, so the tab that actually has
    // a recommendation is visible (and opened first when medium is empty).
    const [strategyCounts, setStrategyCounts] = useState<{ short_swings: number | null; fast_scanner: number | null }>({ short_swings: null, fast_scanner: null });
    const autoPickedStrategyRef = useRef(false);
    useEffect(() => {
        if (limit !== Infinity || (isLandingPage && !user) || authLoading) return;
        let active = true;
        const marketParam = isSaudi ? "tasi" : "egx";
        requestShortSwings(user?.id || "anonymous", false, marketParam)
            .then((data) => { if (active) setStrategyCounts((prev) => ({ ...prev, short_swings: data.active_trades?.length ?? data.total_active ?? 0 })); })
            .catch(() => {});
        fetch(`/api/user/scanner-alerts?market=${marketParam}`, { cache: "no-store" })
            .then((res) => (res.ok ? res.json() : null))
            .then((data) => { if (active && data?.ok) setStrategyCounts((prev) => ({ ...prev, fast_scanner: Array.isArray(data.active_signals) ? data.active_signals.length : 0 })); })
            .catch(() => {});
        return () => { active = false; };
    }, [limit, isLandingPage, user?.id, authLoading, isSaudi]);
    useEffect(() => {
        if (autoPickedStrategyRef.current || tabParam || recsLoading) return;
        if (tabCounts.activeCount > 0) { autoPickedStrategyRef.current = true; return; }
        if (strategyCounts.short_swings === null || strategyCounts.fast_scanner === null) return;
        autoPickedStrategyRef.current = true;
        if (strategyCounts.short_swings > 0) setMainTab("short_swings");
        else if (strategyCounts.fast_scanner > 0) setMainTab("fast_scanner");
    }, [tabParam, recsLoading, tabCounts.activeCount, strategyCounts]);

    const isProView = Boolean(user && hasProAccess);
    const isAnonymousView = !user;
    const isDelayedView = useMemo(
        // Free authenticated users are delayed too. The banner must not rely
        // on anonymous status because the free plan also needs this notice.
        () => !isProView && (!user || isLandingPage || recommendations.length > 0),
        [isLandingPage, recommendations.length, isProView, user],
    );

    // Locked placeholders (fresh recommendations hidden from Free plan) never
    // match text/sector/signal filters and are exempt from symbol dedupe.
    const isLockedRow = (r: any) => r.locked === true;

    // Client-side filtering and sorting
    const processedRows = useMemo(() => {
        const seenKeys = new Set<string>();
        const deduped = recommendations.filter(r => {
            if (isLockedRow(r)) return true;
            const key = r.id || `${r.symbol}_${r.created_at}_${r.status}`;
            if (seenKeys.has(key)) return false;
            seenKeys.add(key);
            return true;
        });
        let items = [...deduped];

        if (searchTerm.trim()) {
            const q = searchTerm.toLowerCase();
            items = items.filter(r =>
                !isLockedRow(r) && r.identity_locked !== true && (
                    String(r.name || "").toLowerCase().includes(q) ||
                    String(r.symbol || "").toLowerCase().includes(q)
                )
            );
        }
        if (selectedSector) {
            items = items.filter(r => isLockedRow(r) || r.sector === selectedSector);
        }
        if (selectedSignal) {
            items = items.filter(r => isLockedRow(r) || String(r.signal || "").toUpperCase() === selectedSignal.toUpperCase());
        }
        
        // Filter by Tab (Active vs Closed)
        if (activeTab === "active") {
            items = items.filter(r => {
                if (isLockedRow(r)) return true; // fresh signals are active-but-hidden
                const s = (r.status || "").toLowerCase();
                return s !== "win" && s !== "loss" && s !== "cancelled";
            });
            // Deduplicate active recommendations by symbol (keep the latest one)
            const seen = new Set<string>();
            items = items.filter(r => {
                if (isLockedRow(r)) return true;
                const sym = (r.symbol || "").toUpperCase();
                if (seen.has(sym)) return false;
                seen.add(sym);
                return true;
            });
        } else if (activeTab === "closed") {
            items = items.filter(r => {
                if (isLockedRow(r)) return false;
                const s = (r.status || "").toLowerCase();
                return s === "win" || s === "loss";
            });
        }

        // Filter by Time Range
        if (timeRange !== "all") {
            const limitDate = new Date();
            limitDate.setDate(limitDate.getDate() - (timeRange === "7d" ? 7 : 30));
            items = items.filter(r => new Date(r.created_at || r.updated_at) >= limitDate);
        }

        if (shariaOnly) {
            items = items.filter(r => isLockedRow(r) || isShariaCompliant(r.symbol));
        }

        if (sortBy) {
            items.sort((a, b) => {
                let valA = a[sortBy];
                let valB = b[sortBy];
                
                if (valA == null) return 1;
                if (valB == null) return -1;
                
                if (sortBy === "symbol" || sortBy === "sector") {
                    return sortOrder === "asc" 
                        ? String(valA).localeCompare(String(valB))
                        : String(valB).localeCompare(String(valA));
                } else if (sortBy === "created_at") {
                    return sortOrder === "asc"
                        ? new Date(valA).getTime() - new Date(valB).getTime()
                        : new Date(valB).getTime() - new Date(valA).getTime();
                } else {
                    return sortOrder === "asc" 
                        ? Number(valA) - Number(valB)
                        : Number(valB) - Number(valA);
                }
            });
        } else {
            items.sort((a, b) => {
                const pa = a.locked === true ? null : a.precision;
                const pb = b.locked === true ? null : b.precision;
                if (pa == null && pb == null) return (b.created_at || "").localeCompare(a.created_at || "");
                if (pa == null) return 1;
                if (pb == null) return -1;
                return Number(pb) - Number(pa);
            });
        }
        return items;
    }, [recommendations, searchTerm, selectedSector, selectedSignal, activeTab, timeRange, shariaOnly, sortBy, sortOrder]);

    const handleHeaderClick = (field: string) => {
        if (sortBy === field) {
            setSortOrder(prev => prev === "asc" ? "desc" : "asc");
        } else {
            setSortBy(field);
            setSortOrder(field === "symbol" ? "asc" : "desc");
        }
        setCurrentPage(1);
    };

    const renderSortIcon = (field: string) => {
        if (sortBy !== field) return <span className="opacity-30 text-[10px] ml-1">⇅</span>;
        return <span className="ml-1 text-indigo-500 font-black text-xs">{sortOrder === "asc" ? "▲" : "▼"}</span>;
    };

    const limitedRows = useMemo(() => processedRows.slice(0, limit), [processedRows, limit]);

    const sectors = useMemo(() => {
        const list = Array.from(new Set(recommendations.map(m => m.sector || "General")));
        return list.filter(s => s && s !== "General").sort();
    }, [recommendations]);

    const displayRows = useMemo(() => {
        if (limit !== Infinity) return limitedRows;
        const start = (currentPage - 1) * itemsPerPage;
        return processedRows.slice(start, start + itemsPerPage);
    }, [processedRows, limitedRows, limit, currentPage]);

    // Compute the visible summary from the currently active tab/filter set.
    const stats = useMemo(() => {
        const active = processedRows.filter(r => {
            const s = (r.status || "").toLowerCase();
            return s !== "win" && s !== "loss" && s !== "cancelled";
        });
        const closed = processedRows.filter(r => {
            const s = (r.status || "").toLowerCase();
            return s === "win" || s === "loss";
        });
        const wins = closed.filter(r => (r.status || "").toLowerCase() === "win");
        const winRate = closed.length > 0 ? (wins.length / closed.length) * 100 : 0;
        const rowsWithReturn = processedRows.filter(r => r.profit_loss_pct != null);
        const avgReturn = rowsWithReturn.length > 0
            ? rowsWithReturn.reduce((sum, r) => sum + (r.profit_loss_pct || 0), 0) / rowsWithReturn.length
            : 0;

        return {
            activeCount: active.length,
            closedCount: closed.length,
            winRate,
            avgReturn: isAnonymousView ? null : avgReturn,
            totalCount: processedRows.length
        };
    }, [processedRows, isDelayedView]);

    // Stable system-wide KPIs unaffected by activeTab/filter selection (matching Short Swings & Fast Scanner)
    const systemKpis = useMemo(() => {
        // Only a terminal outcome with a real, finite realized return belongs in
        // performance KPIs. Open/current P&L is not a closed recommendation.
        const closed = recommendations.filter(r => {
            const status = String(r.status || "").trim().toLowerCase();
            const outcome = status === "win" || status === "loss" || status === "closed" || status === "completed";
            const ret = Number(r.profit_loss_pct);
            return outcome && r.profit_loss_pct !== null && r.profit_loss_pct !== undefined && Number.isFinite(ret);
        });
        const returns = closed.map(r => Number(r.profit_loss_pct));
        const wins = returns.filter(value => value > 0);
        const losses = returns.filter(value => value < 0);
        const grossWin = wins.reduce((sum, value) => sum + value, 0);
        const grossLoss = Math.abs(losses.reduce((sum, value) => sum + value, 0));
        const profitFactor = losses.length > 0 ? grossWin / grossLoss : null;
        const winRate = closed.length > 0 ? (wins.length / closed.length) * 100 : null;
        const topIndex = returns.length ? returns.indexOf(Math.max(...returns)) : -1;
        const topWin = topIndex >= 0 && returns[topIndex] > 0 ? returns[topIndex] : null;
        const topSymbol = topIndex >= 0 ? (closed[topIndex].symbol || null) : null;
        const holdingDays = closed.map(r => {
            const explicit = Number(r.holding_days);
            if (r.holding_days != null && Number.isFinite(explicit) && explicit >= 0) return explicit;
            const start = Date.parse(String(r.entry_date || r.created_at || ""));
            const end = Date.parse(String(r.exit_date || r.closed_at || ""));
            return Number.isFinite(start) && Number.isFinite(end) && end >= start
                ? (end - start) / 86400000 : null;
        }).filter((value): value is number => value !== null);

        return {
            profitFactor,
            winRate,
            totalTrades: closed.length,
            avgHoldingDays: holdingDays.length ? holdingDays.reduce((sum, value) => sum + value, 0) / holdingDays.length : null,
            topWin,
            topSymbol
        };
    }, [recommendations]);

    const totalPages = Math.max(1, Math.ceil(processedRows.length / itemsPerPage));

    // Circular Score Badge Renderer (danelfin style)
    const renderCircularScore = (val: number, label: string) => {
        const rounded = Math.round(val);
        let colorClass = "border-red-500 text-red-500 bg-red-500/5";
        if (rounded >= 8) {
            colorClass = "border-emerald-500 text-emerald-500 bg-emerald-500/5";
        } else if (rounded >= 5) {
            colorClass = "border-amber-500 text-amber-500 bg-amber-500/5";
        }
        return (
            <div className="flex flex-col items-center justify-center gap-1">
                <div className={`w-10 h-10 rounded-full border-2 flex items-center justify-center font-black font-mono text-sm ${colorClass}`}>
                    {rounded}
                </div>
                <span className="text-[9px] font-bold text-zinc-400 uppercase tracking-widest block lg:hidden">{label}</span>
            </div>
        );
    };

    const getCountryFlag = (country: string | undefined | null, ex: string | undefined | null) => {
        const normEx = (ex || "").toLowerCase();
        if (normEx === "tadawul" || normEx === "tasi" || normEx === "sa" || normEx === "saudi") {
            return { flag: "🇸🇦", name: isAr ? "السعودية" : "Saudi Arabia" };
        }
        if (normEx === "egx" || normEx === "eg" || normEx === "ca") {
            return { flag: "🇪🇬", name: isAr ? "مصر" : "Egypt" };
        }
        if (normEx === "us" || normEx === "nasdaq" || normEx === "nyse") {
            return { flag: "🇺🇸", name: isAr ? "أمريكا" : "USA" };
        }
        return { flag: "", name: isAr ? "غير محدد" : "Unknown" };
    };

    const formatVolume = (row: any) => {
        let rawVol = 0;
        if (row.features && Array.isArray(row.features) && row.features.length > 1) {
            rawVol = Number(row.features[1]);
        }
        if (!rawVol || isNaN(rawVol)) return "-";
        if (rawVol >= 1e9) return (rawVol / 1e9).toFixed(2) + "B";
        if (rawVol >= 1e6) return (rawVol / 1e6).toFixed(2) + "M";
        if (rawVol >= 1e3) return (rawVol / 1e3).toFixed(1) + "K";
        return rawVol.toLocaleString();
    };

    const getLowRiskScore = (row: any) => {
        if (row.locked === true && row.safety_rate != null) return row.safety_rate;
        if (!row.stop_loss || !row.last_close) return 5;
        const distPct = Math.abs((row.last_close - row.stop_loss) / row.last_close);
        const score = Math.round(10 - distPct * 20);
        return Math.max(1, Math.min(10, score));
    };

    const getVisibleReturnPct = (row: any): number | null => {
        const value = row.profit_loss_pct;
        if (value != null && Number.isFinite(Number(value))) return Number(value);
        return percentageChangeSinceEntry(Number(row.entry_price) || 0, Number(row.last_close) || 0);
    };

    const renderHighReturnProBadge = (row: any) => {
        if (row.high_return_pro !== true) return null;
        const ageDays = Number(row.recommendation_age_days);
        const hasAge = Number.isFinite(ageDays) && ageDays >= 0;
        const ageLabel = ageDays === 0
            ? (isAr ? "أقل من يوم" : "less than a day")
            : (isAr ? `بقالها ${ageDays} يوم` : `${ageDays} days old`);
        return (
            <span className="inline-flex flex-wrap items-center justify-center gap-1 px-2 py-1 rounded border border-amber-400/40 bg-amber-400/10 text-amber-500 text-[10px] font-black leading-tight">
                <span>PRO</span>
                <span>{isAr ? "عائد الإشارة تعدّى 50%" : "Signal return exceeded 50%"}</span>
                {hasAge && <span className="font-bold">· {ageLabel}</span>}
            </span>
        );
    };

    const getStatusBadge = (status: string, plPct: number | null) => {
        if (isAnonymousView) {
            return (
                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-black bg-amber-500/10 text-amber-500 border border-amber-500/30">
                    <Clock className="w-3 h-3" />
                    {isAr ? "مؤجل" : "DELAYED"}
                </span>
            );
        }
        const s = (status || "").toLowerCase();
        if (s === "win") {
            return (
                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-black bg-emerald-500/10 text-emerald-400 border border-emerald-500/20">
                    <ArrowUpRight className="w-3 h-3" />
                    {isAr ? "ربح" : "WIN"}
                    {plPct != null && ` +${plPct.toFixed(1)}%`}
                </span>
            );
        }
        if (s === "loss") {
            return (
                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-black bg-rose-500/10 text-rose-400 border border-rose-500/20">
                    <ArrowDownRight className="w-3 h-3" />
                    {isAr ? "خسارة" : "LOSS"}
                    {plPct != null && ` ${plPct.toFixed(1)}%`}
                </span>
            );
        }
        return (
            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[10px] font-black bg-sky-500/10 text-sky-400 border border-sky-500/20">
                <Minus className="w-3 h-3" />
                {isAr ? "مفتوح" : "OPEN"}
                {plPct != null && ` ${plPct >= 0 ? "+" : ""}${plPct.toFixed(1)}%`}
            </span>
        );
    };

    const renderSignalBadge = (row: any) => {
        if (row.anonymous && row.locked !== true) {
            return (
                <span className="inline-flex items-center gap-1.5 px-3 py-1 border-2 border-black font-black text-xs bg-zinc-200 text-zinc-700 shadow-[2px_2px_0px_rgba(0,0,0,1)]">
                    <Clock className="w-3.5 h-3.5 shrink-0" />
                    {isAr ? "متاح بعد تسجيل الدخول" : "SIGN IN TO VIEW"}
                </span>
            );
        }
        const status = row.status?.toLowerCase();
        if (status === "win" || status === "loss") {
            return (
                <span className="inline-flex items-center gap-1.5 px-3 py-1 border-2 border-black dark:border-white font-black text-xs bg-zinc-100 dark:bg-zinc-800 text-zinc-800 dark:text-zinc-200 shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:shadow-[2px_2px_0px_rgba(255,255,255,1)]">
                    <Minus className="w-3.5 h-3.5 shrink-0" />
                    {translate("exit")}
                </span>
            );
        }
        if (row.signal.toUpperCase() === "BUY") {
            return (
                <span className="inline-flex items-center gap-1.5 px-3 py-1 border-2 border-black font-black text-xs bg-emerald-100 text-emerald-800 shadow-[2px_2px_0px_rgba(0,0,0,1)]">
                    <TrendingUp className="w-3.5 h-3.5 shrink-0" />
                    {translate("buy")}
                </span>
            );
        }
        return (
            <span className="inline-flex items-center gap-1.5 px-3 py-1 border-2 border-black font-black text-xs bg-rose-100 text-rose-800 shadow-[2px_2px_0px_rgba(0,0,0,1)]">
                <TrendingDown className="w-3.5 h-3.5 shrink-0" />
                {translate("sell")}
            </span>
        );
    };

    const renderLandingCards = () => {
        const headerClass = "px-4 py-3 text-xs font-black uppercase tracking-wider text-black dark:text-white";
        return (
            <div className="divide-y-4 divide-black dark:divide-white">
                {/* Desktop header */}
                <div className="hidden md:grid md:grid-cols-[56px_1fr_80px_100px_110px_110px_1fr] items-center bg-zinc-100 dark:bg-zinc-900 text-black dark:text-white border-b-4 border-black dark:border-white">
                    <div className={`${headerClass} text-center`}>{translate("rank")}</div>
                    <div className={`${headerClass}`}>{translate("stockName")}</div>
                    <div className={`${headerClass} text-center`}>{translate("aiScore")}</div>
                    <div className={`${headerClass} text-center`}>{translate("signal")}</div>
                    <div className={`${headerClass} text-center`}>{isAr ? "الحالة" : "Status"}</div>
                    <div className={`${headerClass} text-center`}>
                        <span
                            className="inline-flex items-center gap-0.5 cursor-pointer"
                            onClick={(e) => { e.stopPropagation(); handleHeaderClick("created_at"); }}
                        >
                            {isAr ? "تاريخ الإصدار" : "Issued"}
                            {renderSortIcon("created_at")}
                        </span>
                    </div>
                    <div className={`${headerClass}`}>{translate("sector")}</div>
                </div>

                <div className="flex flex-col">
                    {displayRows.map((row, index) => {
                        const rankNum = limit !== Infinity ? index + 1 : (currentPage - 1) * itemsPerPage + index + 1;
                        const landingLocked = row.locked === true || row.identity_locked === true;
                        const cInfo = getCountryFlag(row.country, row.exchange);
                        const aiScoreNum = Number(((landingLocked ? row.precision ?? 0 : row.precision) * 10).toFixed(0));
                        const dateStr = row.created_at ? new Date(row.created_at).toLocaleDateString(isAr ? "ar-EG" : "en-GB", { day: "2-digit", month: "short", year: "numeric" }) : "—";
                        const statusLower = row.status?.toLowerCase() || "open";
                        const rowBgClass = landingLocked
                            ? "bg-amber-500/5"
                            : statusLower === "win"
                            ? "bg-emerald-500/5 dark:bg-emerald-500/10"
                            : statusLower === "loss"
                            ? "bg-rose-500/5 dark:bg-rose-500/10"
                            : "";

                        return (
                            <div
                                key={row.id}
                                onClick={(e) => {
                                    e.stopPropagation();
                                    if (landingLocked) {
                                        handleLockedClick(e);
                                        return;
                                    }
                                    handleStockClick(row);
                                }}
                                className={`group cursor-pointer transition-all duration-150 hover:bg-zinc-50 dark:hover:bg-zinc-900 ${rowBgClass} border-b-4 border-black dark:border-white last:border-b-0`}
                            >
                                {/* Mobile card */}
                                <div className="md:hidden p-4 space-y-4">
                                    <div className="flex items-center justify-between">
                                        <div className="flex items-center gap-3">
                                            <div className="w-8 h-8 border-2 border-black dark:border-white neobrutal-bg-yellow flex items-center justify-center font-black font-mono text-sm text-black">
                                                {rankNum}
                                            </div>
                                            {landingLocked ? (
                                                <div className="w-8 h-8 border-2 border-dashed border-amber-500/60 flex items-center justify-center bg-amber-500/10">
                                                    <Lock className="w-4 h-4 text-amber-600 dark:text-amber-400" />
                                                </div>
                                            ) : (
                                                <StockLogo symbol={row.symbol} logoUrl={row.logo_url} size="md" />
                                            )}
                                            <div className="flex flex-col">
                                                <div className="flex items-center gap-1.5">
                                                    {landingLocked ? (
                                                        <span className="text-base font-black text-amber-600 dark:text-amber-400 select-none tracking-widest">{isAr ? "اسم مشفر" : "ENCRYPTED"}</span>
                                                    ) : (
                                                        <span className="text-base font-black text-indigo-600 dark:text-indigo-400">{row.symbol}</span>
                                                    )}
                                                    {!landingLocked && isShariaCompliant(row.symbol) && (
                                                        <span className="inline-flex items-center gap-0.5 px-1.5 py-0.5 border border-black dark:border-white bg-emerald-400 text-black text-[8px] font-black uppercase tracking-wider shadow-[1px_1px_0px_rgba(0,0,0,1)] dark:shadow-[1px_1px_0px_rgba(255,255,255,1)]">
                                                            <ShieldCheck className="w-2.5 h-2.5" />
                                                            {translate("halal")}
                                                        </span>
                                                    )}
                                                </div>
                                                <span className="text-[10px] text-zinc-500 dark:text-zinc-400 font-medium truncate max-w-[140px]">
                                                    {landingLocked ? (!user ? (isAr ? "اضغط لتسجيل الدخول" : "Tap to sign in") : (isAr ? "متاح للبرو فوراً · اضغط للاشتراك" : "Instant with Pro · tap to subscribe")) : row.name}
                                                </span>
                                            </div>
                                        </div>
                                         {landingLocked ? renderCircularScore(aiScoreNum, "AI") : (row.anonymous ? <span className="text-xs font-black text-zinc-500">—</span> : renderCircularScore(aiScoreNum, "AI"))}
                                    </div>
                                    <div className="flex items-center justify-between flex-wrap gap-3">
                                        <div className="flex items-center gap-2">
                                            {renderSignalBadge(row)}
                                            {row.identity_locked ? <span className="font-black">{row.status === "loss" ? (isAr ? "خسارة" : "LOSS") : (isAr ? "ربح" : "WIN")}</span> : landingLocked ? getStatusBadge(row.status || "open", null) : getStatusBadge(row.status || "open", isAnonymousView ? null : row.profit_loss_pct)}
                                            {renderHighReturnProBadge(row)}
                                            {landingLocked && getVisibleReturnPct(row) != null && (
                                                <span className={`inline-flex px-2 py-0.5 rounded text-[10px] font-black ${getVisibleReturnPct(row)! >= 0 ? "text-emerald-400 bg-emerald-500/10" : "text-rose-400 bg-rose-500/10"}`}>
                                                    {getVisibleReturnPct(row)! >= 0 ? "+" : ""}{getVisibleReturnPct(row)!.toFixed(1)}%
                                                </span>
                                            )}
                                        </div>
                                        <div className="flex items-center gap-1.5 text-xs font-black text-zinc-500 uppercase">
                                            <span className="text-lg leading-none">{cInfo.flag}</span>
                                            <span className="truncate max-w-[110px]">{row.sector || "N/A"}</span>
                                            <span className="text-[10px] font-bold font-mono normal-case ms-1">{dateStr}</span>
                                        </div>
                                    </div>
                                </div>

                                {/* Desktop row */}
                                <div className="hidden md:grid md:grid-cols-[56px_1fr_80px_100px_110px_110px_1fr] items-center px-4 py-3">
                                    <div className="text-center font-black font-mono text-zinc-500 text-sm">{rankNum}</div>
                                    <div className="flex items-center gap-3">
                                        {landingLocked ? (
                                            <div className="w-8 h-8 border-2 border-dashed border-amber-500/60 flex items-center justify-center bg-amber-500/10">
                                                <Lock className="w-4 h-4 text-amber-600 dark:text-amber-400" />
                                            </div>
                                        ) : (
                                            <StockLogo symbol={row.symbol} logoUrl={row.logo_url} size="md" />
                                        )}
                                        <div className="flex flex-col">
                                            <div className="flex items-center gap-1.5">
                                                {landingLocked ? (
                                                    <span className="text-base font-black text-amber-600 dark:text-amber-400 select-none tracking-widest">••••••</span>
                                                ) : (
                                                    <span className="text-base font-black text-indigo-600 dark:text-indigo-400 hover:underline">{row.symbol}</span>
                                                )}
                                                {!landingLocked && isShariaCompliant(row.symbol) && (
                                                    <span className="inline-flex items-center gap-0.5 px-1.5 py-0.5 border border-black dark:border-white bg-emerald-400 text-black text-[8px] font-black uppercase tracking-wider shadow-[1px_1px_0px_rgba(0,0,0,1)] dark:shadow-[1px_1px_0px_rgba(255,255,255,1)]">
                                                        <ShieldCheck className="w-2.5 h-2.5" />
                                                        {translate("halal")}
                                                    </span>
                                                )}
                                            </div>
                                            <span className="text-[10px] text-zinc-500 dark:text-zinc-400 font-medium truncate max-w-[200px]">
                                                {landingLocked ? (!user ? (isAr ? "اضغط لتسجيل الدخول" : "Tap to sign in") : (isAr ? "متاح للبرو فوراً · اضغط للاشتراك" : "Instant with Pro · tap to subscribe")) : row.name}
                                            </span>
                                        </div>
                                    </div>
                                    <div className="flex justify-center">{landingLocked ? renderCircularScore(aiScoreNum, "AI") : (row.anonymous ? <span className="text-xs font-black text-zinc-500">—</span> : renderCircularScore(aiScoreNum, "AI"))}</div>
                                    <div className="flex justify-center">{renderSignalBadge(row)}</div>
                                    <div className="flex flex-col items-center gap-1">{row.identity_locked ? <span className={`inline-flex px-2 py-0.5 rounded text-[10px] font-black ${row.status === "loss" ? "text-rose-400 bg-rose-500/10" : "text-emerald-400 bg-emerald-500/10"}`}>{row.status === "loss" ? (isAr ? "خسارة" : "LOSS") : (isAr ? "ربح" : "WIN")}{row.profit_loss_pct != null && ` ${Number(row.profit_loss_pct) >= 0 ? "+" : ""}${Number(row.profit_loss_pct).toFixed(1)}%`}</span> : landingLocked ? getStatusBadge(row.status || "open", null) : getStatusBadge(row.status || "open", isAnonymousView ? null : row.profit_loss_pct)}{renderHighReturnProBadge(row)}{landingLocked && getVisibleReturnPct(row) != null && <span className={`text-[10px] font-black ${getVisibleReturnPct(row)! >= 0 ? "text-emerald-400" : "text-rose-400"}`}>{getVisibleReturnPct(row)! >= 0 ? "+" : ""}{getVisibleReturnPct(row)!.toFixed(1)}%</span>}</div>
                                    <div className="flex justify-center text-[11px] font-bold font-mono text-zinc-500 dark:text-zinc-400 whitespace-nowrap">{dateStr}</div>
                                    <div className="text-xs font-black uppercase text-zinc-500 flex items-center gap-1.5">
                                        <span className="text-lg leading-none">{cInfo.flag}</span>
                                        <span className="truncate">{row.sector || "N/A"}</span>
                                    </div>
                                </div>
                            </div>
                        );
                    })}
                </div>
            </div>
        );
    };

    // ─── Details Dialog ───────────────────────────────────────────────────────
    const renderDialog = () => {
        if (!selectedRow) return null;
        if (selectedRow._closedLinkViewer !== undefined &&
            (authLoading || selectedRow._closedLinkViewer !== (user?.id ?? "anonymous") ||
             selectedRow._closedLinkMarket !== market || String(selectedRow.id) !== closedLinkId ||
             tabParam !== linkedTab)) return null;
        const row = selectedRow;
        const isDark = theme === "dark";
        const d = (dk: string, lt: string) => isDark ? dk : lt;
        const richDetails = row.top_reasons && typeof row.top_reasons === "object" && !Array.isArray(row.top_reasons) ? row.top_reasons : null;
        const legacyReasons = Array.isArray(row.top_reasons) ? row.top_reasons : [];
        const aiScoreNum = Math.round((row.precision || 0) * 10);
        const cInfo = getCountryFlag(null, row.exchange);
        const rowCurrencyCode = getRowCurrencyCode(row);
        const rowCurrencyLabel = getRowCurrencyLabel(row);

        // ── Computed values ──
        const plPct = isAnonymousView ? null : (row.profit_loss_pct ?? null);
        const currentPrice = row.last_close || 0;
        const entryPrice = row.entry_price || (plPct && plPct !== -100 ? (currentPrice / (1 + plPct / 100)) : currentPrice) || 0;

        const adjustments: any[] = row.adjustments || [];
        const lastAdj = adjustments.length > 0 ? adjustments[adjustments.length - 1] : null;
        const targetPrice = lastAdj?.new_target ? Number(lastAdj.new_target) : (row.target_price || 0);
        const stopLoss = lastAdj?.new_stop ? Number(lastAdj.new_stop) : (row.stop_loss || 0);

        const hasTarget2 = !!richDetails?.target_2;
        const rawTarget2 = hasTarget2 ? Number(richDetails.target_2) : 0;
        // SYNC GUARD: target 1 may have been raised by smart adjustments while the
        // stored target_2 stayed stale — always keep the second target above the first.
        const target2 = rawTarget2 > 0 ? Math.max(rawTarget2, Math.round(targetPrice * 1.1 * 100) / 100) : 0;

        // Stop distance is not ATR: use only a saved measured value, never infer volatility.
        const atrValue = finiteNumber(row.atr_14) || 0;
        const hasAtr = atrValue > 0;

        const normalizedStatus = (row.status || "").toLowerCase();
        const isWin = normalizedStatus === "win";
        const isLoss = normalizedStatus === "loss";
        const isClosed = isWin || isLoss;

        // Prefer the lifecycle reason saved by the daily strategy. Legacy rows
        // fall back to a price-based explanation when no reason was persisted.
        let exitReason = isClosed
            ? String((isAr ? row.exit_reason_ar : row.exit_reason_en) || row.exit_reason || "")
            : "";
        if (!exitReason && isClosed && row.exit_price) {
            const diffTarget = Math.abs(row.exit_price - targetPrice);
            const diffStop = Math.abs(row.exit_price - stopLoss);
            if (diffTarget < diffStop && diffTarget < 0.05 * targetPrice) {
                exitReason = isAr ? "تحقيق الهدف الأول" : "Target 1 Reached";
            } else if (diffStop < diffTarget && diffStop < 0.05 * stopLoss) {
                if (isWin) {
                    exitReason = isAr ? "وقف خسارة متحرك (حجز أرباح)" : "Trailing Stop Loss (Profit Locked)";
                } else {
                    exitReason = isAr ? "تفعيل وقف الخسارة" : "Hit Stop Loss";
                }
            } else {
                exitReason = isWin ? (isAr ? "إغلاق يدوي/أوتوماتيكي بربح" : "Manual/Auto Close (Win)") : (isAr ? "إغلاق يدوي/أوتوماتيكي بخسارة" : "Manual/Auto Close (Loss)");
            }
        }

        const levelExplanation = explainSignal({ signal: row.signal, entry_price: row.entry_price, target_price: targetPrice, stop_loss: stopLoss, current_price: currentPrice });
        const isTrailingStop = levelExplanation.protectedStop;
        const rrRatio = levelExplanation.rewardRisk;
        const potReturn = levelExplanation.remainingPct || 0;
        const changePct = row.change_pct ?? null;
        const lastUpdated = isAnonymousView ? row.created_at || null : (row.updated_at || row.created_at || null);
        const pctChangeSinceRec = isAnonymousView ? null : (isClosed
            ? (row.exit_price && entryPrice > 0 ? ((row.exit_price - entryPrice) / entryPrice) * 100 : plPct)
            : percentageChangeSinceEntry(entryPrice, currentPrice));

        const formatDate = (ts: string) => new Date(ts).toLocaleDateString(isAr ? "ar-EG" : "en-US", { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });

        const scoreColor = (v: number, max: number) => {
            const pct = v / max;
            return pct >= 0.7 ? "text-emerald-400" : pct >= 0.5 ? "text-amber-400" : "text-rose-400";
        };

        const scoreBarColor = (v: number, max: number) => {
            const pct = v / max;
            return pct >= 0.7 ? "bg-emerald-500" : pct >= 0.5 ? "bg-amber-500" : "bg-rose-500";
        };

        if (!mounted) return null;

        return createPortal(
            <div role="dialog" aria-modal="true" aria-label={isAr ? "تفاصيل التوصية" : "Recommendation details"} className={`fixed inset-0 z-[2147483647] flex flex-col ${d("bg-zinc-950/95", "bg-zinc-100/90")} backdrop-blur-md animate-in fade-in duration-200`} dir={isAr ? "rtl" : "ltr"} onClick={closeRecommendation}>
                {/* Top floating control bar */}
                <div className={`flex items-center justify-between gap-4 px-4 sm:px-8 py-4 border-b-2 ${d("border-white/10", "border-zinc-300")} ${d("bg-zinc-950/90", "bg-white/90")} backdrop-blur-md flex-shrink-0`} onClick={e => e.stopPropagation()}>
                    <div className="flex items-center gap-3 min-w-0">
                        <StockLogo symbol={row.symbol} logoUrl={row.logo_url} size="md" />
                        <div className="min-w-0">
                            <div className="flex items-center gap-2 flex-wrap">
                                <h2 className={`text-xl sm:text-2xl font-black ${d("text-white", "text-zinc-900")} uppercase tracking-tight`}>{row.symbol}</h2>
                                <span className={`text-[10px] font-bold ${d("text-zinc-400", "text-zinc-500")} ${d("bg-zinc-800", "bg-zinc-100")} px-2 py-0.5 border ${d("border-white/5", "border-zinc-200")}`}>{row.exchange}</span>
                                <span className="text-base">{cInfo.flag}</span>
                                {row.status?.toLowerCase() === "win" || row.status?.toLowerCase() === "loss" ? (
                                    <span className={`inline-flex items-center gap-1 px-2.5 py-0.5 ${d("bg-zinc-700 text-white", "bg-zinc-200 text-zinc-900")} font-black text-[10px]`}>
                                        <Minus className="w-3 h-3" /> {translate("exit")}
                                    </span>
                                ) : row.signal?.toUpperCase() === "BUY" ? (
                                    <span className="inline-flex items-center gap-1 px-2.5 py-0.5 bg-emerald-500 text-zinc-950 font-black text-[10px]">
                                        <TrendingUp className="w-3 h-3" /> {translate("buy")}
                                    </span>
                                ) : (
                                    <span className="inline-flex items-center gap-1 px-2.5 py-0.5 bg-rose-500 text-zinc-950 font-black text-[10px]">
                                        <TrendingDown className="w-3 h-3" /> {translate("sell")}
                                    </span>
                                )}
                                {getStatusBadge(row.status, isAnonymousView ? null : row.profit_loss_pct)}
                            </div>
                            <p className={`text-xs sm:text-sm ${d("text-zinc-400", "text-zinc-600")} font-medium truncate mt-0.5`}>{row.name}</p>
                        </div>
                    </div>
                    <div className="flex items-center gap-2 flex-shrink-0">
                        <button
                            onClick={() => setShareRow(row)}
                            className="h-9 px-2 sm:px-3 bg-indigo-600 text-white hover:bg-indigo-500 dark:bg-indigo-500 dark:hover:bg-indigo-400 text-xs font-black flex items-center gap-1.5 transition-colors active:scale-95 border-2 border-black"
                            title={translate("shareTrade")}
                        >
                            <Share2 className="w-3.5 h-3.5" />
                            <span className="hidden sm:inline">{translate("shareTrade")}</span>
                        </button>
                        <button
                            onClick={() => {
                                const baseSym = row.symbol.split('.')[0].toLowerCase();
                                router.push(`/stocks/${baseSym}`);
                            }}
                            className="h-9 px-2 sm:px-3 bg-teal-400 text-zinc-950 hover:bg-teal-300 text-xs font-black flex items-center gap-1.5 transition-colors active:scale-95 border-2 border-black"
                        >
                            <BarChart2 className="w-3.5 h-3.5" />
                            <span className="hidden sm:inline">{isAr ? "التحليل" : "Analysis"}</span>
                        </button>
                        <button
                            onClick={() => router.push(`/chart?symbol=${encodeURIComponent(row.symbol.toUpperCase())}&exchange=${encodeURIComponent(row.exchange || "EGX")}`)}
                            className="h-9 px-2 sm:px-3 bg-white text-zinc-950 hover:bg-zinc-200 text-xs font-black flex items-center gap-1.5 transition-colors active:scale-95 border-2 border-black"
                        >
                            <ExternalLink className="w-3.5 h-3.5" />
                            <span className="hidden sm:inline">{isAr ? "الشارت" : "Chart"}</span>
                        </button>
                        <button
                            onClick={closeRecommendation}
                            className="h-9 px-2 sm:px-3 flex items-center gap-1.5 bg-rose-600 hover:bg-rose-500 text-white text-xs font-black transition-colors active:scale-95 border-2 border-black"
                            aria-label={isAr ? "إغلاق" : "Close"}
                        >
                            <X className="w-3.5 h-3.5" />
                            <span className="hidden sm:inline">{isAr ? "إغلاق" : "Close"}</span>
                        </button>
                    </div>
                </div>

                {/* Scrollable content */}
                <div className="relative z-10 flex-1 overflow-y-auto" style={{ scrollbarWidth: "thin" }}>
                    <div className="max-w-6xl mx-auto p-4 sm:p-8 space-y-8" onClick={e => e.stopPropagation()}>

                         {/* Stock Symbol, Logo, and Full Name Header Card */}
                         <div className={`flex items-center gap-4 ${d("bg-zinc-900", "bg-white")} border-2 ${d("border-white/5", "border-zinc-300")} p-5`}>
                            <StockLogo symbol={row.symbol} logoUrl={row.logo_url} size="lg" />
                            <div className="min-w-0 flex-1">
                                <div className="flex items-center gap-2 flex-wrap">
                                <h1 className={`text-2xl sm:text-3xl font-black ${d("text-white", "text-zinc-900")} uppercase tracking-tight`}>{row.symbol}</h1>
                                <span className={`text-[10px] font-bold ${d("text-zinc-400", "text-zinc-600")} ${d("bg-zinc-800", "bg-zinc-100")} px-2 py-0.5 border ${d("border-white/5", "border-zinc-200")}`}>{row.exchange}</span>
                                    <span className="text-xl">{cInfo.flag}</span>
                                {row.status?.toLowerCase() === "win" || row.status?.toLowerCase() === "loss" ? (
                                    <span className={`inline-flex items-center gap-1 px-2.5 py-0.5 ${d("bg-zinc-700 text-white", "bg-zinc-200 text-zinc-900")} font-black text-[10px]`}>
                                        <Minus className="w-3 h-3" /> {translate("exit")}
                                    </span>
                                    ) : row.signal?.toUpperCase() === "BUY" ? (
                                        <span className={`inline-flex items-center gap-1 px-2.5 py-0.5 bg-emerald-500 text-zinc-950 font-black text-[10px] uppercase`}>
                                            <TrendingUp className="w-3 h-3" /> {translate("buy")}
                                        </span>
                                    ) : (
                                        <span className={`inline-flex items-center gap-1 px-2.5 py-0.5 bg-rose-500 text-zinc-950 font-black text-[10px] uppercase`}>
                                            <TrendingDown className="w-3 h-3" /> {translate("sell")}
                                        </span>
                                    )}
                                    {getStatusBadge(row.status, isAnonymousView ? null : row.profit_loss_pct)}
                                </div>
                                <p className={`text-sm sm:text-base ${d("text-zinc-300", "text-zinc-700")} font-bold mt-1`}>{row.name}</p>
                            </div>
                        </div>

                             {/* ── Hero Price Card ── */}
                             <div className={`grid grid-cols-1 lg:grid-cols-3 gap-4`}>
                                 <div className={`lg:col-span-2 bg-gradient-to-br ${d("from-indigo-600/20", "from-indigo-50")} ${d("to-violet-600/10", "to-violet-50")} border-2 ${d("border-indigo-500/20", "border-indigo-200")} p-6 sm:p-8 flex flex-col sm:flex-row items-start sm:items-center justify-between gap-6`}>
                                <div>
                                    <p className={`text-xs font-bold uppercase tracking-widest ${d("text-indigo-300", "text-indigo-600")} mb-1`}>
                                        {isClosed 
                                            ? (isAr ? "سعر الخروج" : "Exit Price") 
                                            : (isAr ? "السعر الحالي" : "Current Price")}
                                    </p>
                                        <div className="flex items-baseline gap-3">
                                            <span className={`text-4xl sm:text-5xl font-black ${d("text-white", "text-zinc-900")}`}>
                                            {isClosed && row.exit_price 
                                                ? `${fmtStockPrice(row.exit_price, entryPrice)}` 
                                                : (currentPrice ? `${fmtStockPrice(currentPrice, entryPrice)}` : "—")}
                                        </span>
                                        <span className={`text-sm font-bold ${d("text-zinc-400", "text-zinc-500")}`}>{rowCurrencyLabel}</span>
                                    </div>
                                    <div className="flex items-center gap-2 mt-2 flex-wrap">
                                        {plPct != null && (
                                            <div className={`inline-flex items-center gap-1.5 px-3 py-1 text-sm font-black ${plPct >= 0 ? "bg-emerald-500/10 text-emerald-400 border border-emerald-500/20" : "bg-rose-500/10 text-rose-400 border border-rose-500/20"}`}>
                                                {plPct >= 0 ? <ArrowUpRight className="w-4 h-4" /> : <ArrowDownRight className="w-4 h-4" />}
                                                {plPct >= 0 ? "+" : ""}{plPct.toFixed(2)}%
                                            </div>
                                        )}
                                        {pctChangeSinceRec != null && (
                                            <div 
                                                className={`inline-flex items-center gap-1 px-2.5 py-1 text-xs font-bold cursor-help ${pctChangeSinceRec >= 0 ? "bg-emerald-500/10 text-emerald-400 border border-emerald-500/20" : "bg-rose-500/10 text-rose-400 border border-rose-500/20"}`}
                                                title={isAr ? "نسبة التغير الإجمالية منذ تاريخ إشارة البوت" : "Total change percentage since the bot's signal"}
                                            >
                                                {pctChangeSinceRec >= 0 ? "▲" : "▼"} {pctChangeSinceRec >= 0 ? "+" : ""}{pctChangeSinceRec.toFixed(2)}%
                                                 <span className={`${d("text-zinc-500", "text-zinc-600")} font-medium`}>{isAr ? "منذ الإشارة" : "since signal"}</span>
                                                 <Info className={`w-3.5 h-3.5 ${d("text-zinc-400", "text-zinc-500")} inline-block shrink-0`} />
                                            </div>
                                        )}
                                    </div>
                                    {lastUpdated && (
                                        <p className={`text-[10px] ${d("text-zinc-500", "text-zinc-400")} mt-1.5 flex items-center gap-1`}>
                                            <span className={`w-1.5 h-1.5 rounded-full ${d("bg-zinc-500", "bg-zinc-400")} inline-block`} />
                                            {isAr ? "آخر تحديث" : "Last updated"}: {formatDate(lastUpdated)}
                                        </p>
                                    )}
                                    {isClosed && exitReason && (
                                        <p className={`text-xs font-bold text-indigo-300 dark:text-indigo-400 mt-2 flex items-center gap-1.5`}>
                                            <span className="w-2 h-2 rounded-full bg-indigo-500 inline-block animate-pulse" />
                                            {isAr ? `سبب الخروج: ${exitReason}` : `Exit Reason: ${exitReason}`}
                                        </p>
                                    )}
                                </div>
                                <div className={`flex flex-col gap-2 text-sm min-w-[140px]`}>
                                    <div className={`flex justify-between gap-4`}>
                                        <span className={`${d("text-zinc-400", "text-zinc-600")}`}>{isAr ? "الهدف" : "Target"}</span>
                                        <span className={`font-black text-emerald-400`}>{targetPrice ? fmtStockPrice(targetPrice, entryPrice) : "—"}</span>
                                    </div>
                                    <div className={`flex justify-between gap-4`}>
                                        <span className={`${d("text-zinc-400", "text-zinc-600")}`}>{isTrailingStop ? (isAr ? "وقف الأرباح" : "Trailing Stop") : (isAr ? "وقف الخسارة" : "Stop Loss")}</span>
                                        <span className={`font-black ${isTrailingStop ? "text-emerald-400" : "text-rose-400"}`}>{stopLoss ? fmtStockPrice(stopLoss, entryPrice) : "—"}</span>
                                    </div>
                                    {hasTarget2 && (
                                        <div className="flex justify-between gap-4">
                                            <span className={`${d("text-zinc-400", "text-zinc-600")}`}>{isAr ? "الهدف 2" : "Target 2"}</span>
                                            <span className={`font-black text-amber-400`}>{fmtStockPrice(target2, entryPrice)}</span>
                                        </div>
                                    )}
                                </div>
                            </div>

                             {/* AI Score Big Card */}
                             <div className={`${d("bg-zinc-900", "bg-white")} border-2 ${d("border-white/10", "border-zinc-300")} p-6 flex flex-col items-center justify-center gap-3`}>
                                <div className="relative w-28 h-28">
                                     <svg className="w-full h-full -rotate-90" viewBox="0 0 100 100">
                                         <circle cx="50" cy="50" r="42" fill="none" stroke={isDark ? "rgb(255 255 255 / 0.06)" : "rgb(0 0 0 / 0.06)"} strokeWidth="8" />
                                        <circle
                                            cx="50" cy="50" r="42" fill="none"
                                            stroke={aiScoreNum >= 7 ? "#22c55e" : aiScoreNum >= 5 ? "#f59e0b" : "#f43f5e"}
                                            strokeWidth="8" strokeLinecap="round"
                                            strokeDasharray={2 * Math.PI * 42}
                                            strokeDashoffset={2 * Math.PI * 42 - (aiScoreNum / 10) * (2 * Math.PI * 42)}
                                            className="transition-all duration-1000 ease-out"
                                        />
                                    </svg>
                                    <div className="absolute inset-0 flex flex-col items-center justify-center">
                                        <span className={`text-3xl font-black ${scoreColor(aiScoreNum, 10)}`}>{aiScoreNum}</span>
                                        <span className={`text-[10px] font-bold ${d("text-zinc-500", "text-zinc-500")} uppercase`}>/10</span>
                                    </div>
                                </div>
                                <span className={`text-xs font-black uppercase tracking-widest ${d("text-zinc-400", "text-zinc-500")}`}>{isAr ? "تقييم الذكاء" : "AI Score"}</span>
                            </div>
                        </div>

                        {/* ── Sub Scores ── */}
                        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                            {[
                                { label: isAr ? "الفني" : "Technical", val: row.technical_score || 5, color: "sky" },
                                { label: isAr ? "الأساسي" : "Fundamental", val: row.fundamental_score || 5, color: "violet" },
                                { label: isAr ? "تقييم النموذج المسجل" : "Recorded Model Metric", val: Math.round(row.precision * 100), max: 100, suffix: "%", color: "emerald" },
                            ].map((item, idx) => {
                                const max = item.max || 10;
                                const pct = Math.min(100, (item.val / max) * 100);
                                return (
                                    <div key={idx} className={`${d("bg-zinc-900/50", "bg-zinc-50")} border ${d("border-white/5", "border-zinc-200")} p-4 space-y-3`}>
                                    <div className={`flex items-center justify-between`}>
                                        <span className={`text-xs font-bold uppercase tracking-widest ${d("text-zinc-400", "text-zinc-600")}`}>{item.label}</span>
                                        <span className={`text-xl font-black ${scoreColor(item.val, max)}`}>{item.val}{item.suffix || ""}</span>
                                    </div>
                                    <div className={`w-full h-2 ${d("bg-white/5", "bg-zinc-200")} overflow-hidden`}>
                                            <div className={`h-full ${scoreBarColor(item.val, max)} transition-all duration-700`} style={{ width: `${pct}%` }} />
                                        </div>
                                    </div>
                                );
                            })}
                        </div>

                        <SignalExplanation isAr={isAr} showReasons={false} signal={{
                            signal: row.signal, entry_price: row.entry_price, target_price: targetPrice,
                            stop_loss: stopLoss, current_price: isAnonymousView ? null : row.last_close,
                            precision: row.precision, created_at: row.created_at,
                        }} />

                        {/* ── Rationale ── */}
                        {richDetails && (
                            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                                {richDetails.brief_rationale && (
                                    <div className={`lg:col-span-2 ${d("bg-indigo-500/[0.05]", "bg-indigo-50")} border-l-4 border-indigo-500 p-5`}>
                                        <h3 className={`text-xs font-black uppercase tracking-widest text-indigo-400 mb-3 flex items-center gap-2`}>
                                            <Info className="w-3.5 h-3.5" />
                                            {isAr ? "تفسير النموذج وقت إصدار الإشارة" : "Model rationale at signal issuance"}
                                        </h3>
                                        <p className="text-sm sm:text-base text-zinc-800 dark:text-zinc-200 leading-relaxed font-medium" dir={isAr ? "rtl" : "ltr"}>
                                            {isAr ? richDetails.brief_rationale : translateRationaleText(richDetails.brief_rationale, "brief", row.symbol, rowCurrencyCode)}
                                        </p>
                                    </div>
                                )}
                                {richDetails.technical_rationale && (
                                    <div className={`${d("bg-zinc-900/50", "bg-zinc-50")} border ${d("border-white/5", "border-zinc-200")} p-5`}>
                                        <h4 className={`text-xs font-black uppercase tracking-widest text-sky-400 mb-3 flex items-center gap-2`}>
                                            <BarChart2 className="w-3.5 h-3.5" />
                                            {isAr ? "التحليل الفني" : "Technical Analysis"}
                                        </h4>
                                        <p className={`text-sm ${d("text-zinc-300", "text-zinc-700")} leading-relaxed`} dir={isAr ? "rtl" : "ltr"}>
                                            {isAr ? richDetails.technical_rationale : translateRationaleText(richDetails.technical_rationale, "tech", row.symbol, rowCurrencyCode)}
                                        </p>
                                    </div>
                                )}
                                {richDetails.fundamental_rationale && (
                                    <div className={`${d("bg-zinc-900/50", "bg-zinc-50")} border ${d("border-white/5", "border-zinc-200")} p-5`}>
                                        <h4 className={`text-xs font-black uppercase tracking-widest text-amber-400 mb-3 flex items-center gap-2`}>
                                            <BookOpen className="w-3.5 h-3.5" />
                                            {isAr ? "التحليل الأساسي" : "Fundamental Analysis"}
                                        </h4>
                                        <p className={`text-sm ${d("text-zinc-300", "text-zinc-700")} leading-relaxed`} dir={isAr ? "rtl" : "ltr"}>
                                            {isAr ? richDetails.fundamental_rationale : translateRationaleText(richDetails.fundamental_rationale, "fund", row.symbol, rowCurrencyCode)}
                                        </p>
                                    </div>
                                )}
                            </div>
                        )}

                        {/* ── Legacy Reasons ── */}
                        {legacyReasons.length > 0 && (
                            <div className={`${d("bg-zinc-900/50", "bg-zinc-50")} border ${d("border-white/5", "border-zinc-200")} p-5`}>
                                <h3 className={`text-xs font-black uppercase tracking-widest ${d("text-zinc-300", "text-zinc-700")} mb-4 flex items-center gap-2`}>
                                    <Layers className="w-3.5 h-3.5" />
                                    {isAr ? "أسباب الاختيار" : "Selection Reasons"}
                                </h3>
                                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                                    {legacyReasons.map((reason: string, i: number) => (
                                        <div key={i} className={`flex items-start gap-3 p-3 ${d("bg-zinc-950/50 border border-white/5", "bg-zinc-100 border border-zinc-200")}`}>
                                            <span className="w-6 h-6 flex items-center justify-center bg-indigo-600/20 text-indigo-400 text-xs font-black flex-shrink-0">{i + 1}</span>
                                            <span className={`text-sm ${d("text-zinc-300", "text-zinc-700")}`}>{reason}</span>
                                        </div>
                                    ))}
                                </div>
                            </div>
                        )}

                        {/* ── No details fallback ── */}
                        {!richDetails && legacyReasons.length === 0 && (
                            <div className={`border-2 border-dashed ${d("border-zinc-700", "border-zinc-300")} ${d("bg-zinc-900/30", "bg-zinc-100")} p-8 text-center`}>
                                <Info className={`w-10 h-10 ${d("text-zinc-600", "text-zinc-400")} mx-auto mb-4`} />
                                <p className={`text-sm ${d("text-zinc-400", "text-zinc-500")} font-medium`}>
                                    {isAr ? "لا توجد تفاصيل إضافية متاحة." : "No additional details available."}
                                </p>
                            </div>
                        )}

                        {/* ── Adjustments Timeline ── */}
                        {adjustments.length > 0 && (
                            <div className={`${d("bg-amber-500/[0.05]", "bg-amber-50")} border ${d("border-amber-500/20", "border-amber-200")} p-5`}>
                                <h3 className={`text-xs font-black uppercase tracking-widest text-amber-400 mb-5 flex items-center gap-2`}>
                                    <RefreshCw className="w-3.5 h-3.5" />
                                    {isAr ? "سجل التعديلات الذكية" : "Smart Adjustments"}
                                </h3>
                                <div className="space-y-3">
                                    {adjustments.map((adj: any, i: number) => {
                                        const isTargetRaise = adj.type === "target_raised";
                                        const isStopRaise = adj.type === "stop_raised";
                                        const adjColor = isTargetRaise ? "emerald" : isStopRaise ? "rose" : "amber";
                                        const AdjIcon = isTargetRaise ? TrendingUp : isStopRaise ? ShieldAlert : RefreshCw;
                                        return (
                                            <div key={i} className={`flex items-start gap-4 p-4 ${d("bg-zinc-950/60", "bg-white")} border ${d("border-white/5", "border-zinc-200")}`}>
                                                <div className={`w-10 h-10 flex items-center justify-center flex-shrink-0 bg-${adjColor}-500/10 border border-${adjColor}-500/20`}>
                                                    <AdjIcon className={`w-4 h-4 text-${adjColor}-400`} />
                                                </div>
                                                <div className="flex-1 min-w-0">
                                                    <div className="flex items-center justify-between gap-2 flex-wrap mb-1">
                                                        <span className={`text-xs font-black uppercase text-${adjColor}-400`}>
                                                            {isTargetRaise ? (isAr ? "رفع الهدف" : "Target Raised") : isStopRaise ? (isAr ? "تضييق وقف الخسارة" : "Stop Tightened") : (adj.reason_en || adj.type)}
                                                        </span>
                                                        {adj.timestamp && <span className={`text-[10px] ${d("text-zinc-500", "text-zinc-400")}`}>{formatDate(adj.timestamp)}</span>}
                                                    </div>
                                                    <p className={`text-xs ${d("text-zinc-400", "text-zinc-500")} mb-2`} dir="rtl">{adj.reason_ar || adj.reason_en || ""}</p>
                                                    <div className="flex flex-wrap gap-3 text-[10px]">
                                                        {adj.old_target && adj.new_target && (
                                                            <span className={`${d("bg-zinc-900", "bg-zinc-200")} px-2 py-1 ${d("text-zinc-300", "text-zinc-700")}`}>
                                                                🎯 {isAr ? "الهدف" : "Target"}: <span className={`line-through ${d("text-zinc-500", "text-zinc-500")}`}>{Number(adj.old_target).toFixed(2)}</span> → <span className="text-emerald-400 font-bold">{Number(adj.new_target).toFixed(2)}</span>
                                                            </span>
                                                        )}
                                                        {adj.old_stop && adj.new_stop && (
                                                            <span className={`${d("bg-zinc-900", "bg-zinc-200")} px-2 py-1 ${d("text-zinc-300", "text-zinc-700")}`}>
                                                                🛡️ SL: <span className={`line-through ${d("text-zinc-500", "text-zinc-500")}`}>{Number(adj.old_stop).toFixed(2)}</span> → <span className="text-rose-400 font-bold">{Number(adj.new_stop).toFixed(2)}</span>
                                                            </span>
                                                        )}
                                                        {adj.pl_pct != null && (
                                                            <span className={`px-2 py-1 font-bold ${adj.pl_pct >= 0 ? "bg-emerald-500/10 text-emerald-400" : "bg-rose-500/10 text-rose-400"}`}>
                                                                {adj.pl_pct >= 0 ? "+" : ""}{Number(adj.pl_pct).toFixed(1)}%
                                                            </span>
                                                        )}
                                                    </div>
                                                </div>
                                            </div>
                                        );
                                    })}
                                </div>
                            </div>
                        )}

                        {/* ── Trade Details & Chart ── */}
                        <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
                            <div className={`lg:col-span-1 ${d("bg-zinc-900/50", "bg-zinc-50")} border ${d("border-white/5", "border-zinc-200")} p-5 space-y-4 h-fit`}>
                                <h4 className={`text-xs font-black uppercase tracking-widest ${d("text-zinc-400", "text-zinc-600")} mb-2 flex items-center gap-2`}>
                                    <Calendar className="w-3.5 h-3.5" />
                                    {isAr ? "تفاصيل الصفقة" : "Trade Details"}
                                </h4>
                                {[
                                    { label: isAr ? "سعر الدخول" : "Entry Price", value: entryPrice ? `${fmtStockPrice(entryPrice)} ${rowCurrencyLabel}` : "—", color: d("text-white", "text-zinc-900") },
                                    { 
                                        label: isAr ? "الهدف الأول" : "Target 1", 
                                        subLabel: hasAtr ? (isAr ? "دخول + 2.0x ATR" : "Entry + 2.0x ATR") : undefined,
                                        value: targetPrice ? `${fmtStockPrice(targetPrice, entryPrice)} ${rowCurrencyLabel}` : "—", 
                                        color: "text-emerald-400" 
                                    },
                                    ...(hasTarget2 ? [{
                                        label: isAr ? "الهدف الثاني" : "Target 2",
                                        subLabel: isAr ? "هدف معزز (+10% للهدف 1)" : "Extended Target (+10% of T1)",
                                        value: `${fmtStockPrice(target2, entryPrice)} ${rowCurrencyLabel}`,
                                        color: "text-amber-400"
                                    }] : []),
                                    { 
                                        label: isTrailingStop ? (isAr ? "وقف حماية الأرباح" : "Trailing Stop") : (isAr ? "وقف الخسارة" : "Stop Loss"), 
                                        subLabel: isTrailingStop ? (isAr ? "مستوى لحماية الربح، التنفيذ غير مضمون" : "Profit protection level; fills are not guaranteed") : undefined,
                                        value: stopLoss ? `${fmtStockPrice(stopLoss, entryPrice)} ${rowCurrencyLabel}` : "—", 
                                        color: isTrailingStop ? "text-emerald-400" : "text-rose-400" 
                                    },
                                    ...(hasAtr ? [{
                                         label: isAr ? "متوسط المدى الحقيقي (ATR)" : "Average True Range (ATR)",
                                         subLabel: isAr ? "نطاق حركة السعر اليومية (14 يوم)" : "Daily volatility range (14d)",
                                         value: `${fmtStockPrice(atrValue, entryPrice)} ${rowCurrencyLabel}`,
                                         color: `${d("text-zinc-300", "text-zinc-600")} font-mono`
                                     }] : []),
                                    { label: isAr ? "نسبة المخاطرة/العائد" : "Risk/Reward", value: rrRatio !== null ? `1:${rrRatio.toFixed(2)}` : "—", color: "text-indigo-400" },
                                    {
                                        label: isAr ? "نسبة التغيّر منذ الإشارة" : "Chg. Since Signal",
                                        value: pctChangeSinceRec !== null ? `${pctChangeSinceRec >= 0 ? "+" : ""}${pctChangeSinceRec.toFixed(2)}%` : "—",
                                        color: pctChangeSinceRec !== null && pctChangeSinceRec >= 0 ? "text-emerald-400" : "text-rose-400"
                                    },
                                    { label: isAr ? "تاريخ الإشارة" : "Signal Date", value: row.created_at ? formatDate(row.created_at) : "—", color: "text-zinc-300" },
                                    {
                                        label: isAr ? "آخر مراجعة للروبوت" : "Last Bot Review",
                                        value: row.updated_at ? formatDate(row.updated_at) : (row.created_at ? formatDate(row.created_at) : "—"),
                                        color: "text-amber-400"
                                    },
                                    ...(isClosed && row.exit_price ? [{ label: isAr ? "سعر الخروج" : "Exit Price", value: `${fmtStockPrice(row.exit_price, entryPrice)} ${rowCurrencyLabel}`, color: isWin ? "text-emerald-400" : "text-rose-400" }] : []),
                                    ...(isClosed && exitReason ? [{ label: isAr ? "سبب الخروج" : "Exit Reason", value: exitReason, color: isWin ? "text-emerald-400" : "text-rose-400" }] : []),
                                ].map((item, idx) => (
                                    <div key={idx} className={`flex items-center justify-between py-2 border-b ${d("border-white/5", "border-zinc-200")} last:border-0`}>
                                        <div className="flex flex-col">
                                            <span className={`text-xs ${d("text-zinc-500", "text-zinc-500")}`}>{item.label}</span>
                                            {item.subLabel && (
                                                <span className={`text-[9px] ${d("text-zinc-600", "text-zinc-400")} font-mono mt-0.5`}>{item.subLabel}</span>
                                            )}
                                        </div>
                                        <span className={`text-sm font-black ${item.color}`}>{item.value}</span>
                                    </div>
                                ))}
                            </div>

                            <div className={`lg:col-span-2 border-2 ${d("border-white/5", "border-zinc-300")} overflow-hidden ${d("bg-zinc-950", "bg-white")}`}>
                                <div className={`${d("bg-zinc-900", "bg-zinc-100")} px-4 py-3 border-b ${d("border-white/5", "border-zinc-200")} flex items-center justify-between`}>
                                    <span className={`text-xs font-black uppercase tracking-widest ${d("text-zinc-300", "text-zinc-600")} flex items-center gap-2`}>
                                        <BarChart2 className="w-3.5 h-3.5" />
                                        {isAr ? "الشارت التفاعلي" : "Interactive Chart"}
                                    </span>
                                    <span className={`text-xs font-bold ${d("text-zinc-500", "text-zinc-500")}`}>{row.symbol}</span>
                                </div>
                                <div style={{ height: 520 }}>
                                    {(() => {
                                        const toDayTs = (iso?: string | null) => {
                                            if (!iso) return undefined;
                                            const dPart = String(iso).slice(0, 10);
                                            if (!/^\d{4}-\d{2}-\d{2}$/.test(dPart)) return undefined;
                                            const ms = Date.parse(`${dPart}T00:00:00Z`);
                                            return Number.isFinite(ms) ? Math.floor(ms / 1000) : undefined;
                                        };
                                        const rawEntryTs = toDayTs(row.created_at);
                                        const rawExitTs = isClosed ? toDayTs(row.updated_at) : undefined;
                                        const firstCandleTs = modalCandles.length > 0 ? modalCandles[0].time : undefined;
                                        const lastCandleTs = modalCandles.length > 0 ? modalCandles[modalCandles.length - 1].time : undefined;
                                        const entryTime = rawEntryTs ?? firstCandleTs;
                                        const endTime = rawExitTs ?? lastCandleTs ?? rawEntryTs;

                                        const chartMarkers: CustomMarker[] = [];
                                        if (entryTime !== undefined) {
                                            chartMarkers.push({
                                                time: entryTime,
                                                position: "belowBar",
                                                color: "#10b981",
                                                shape: "arrowUp",
                                                text: isAr ? "دخول" : "Entry",
                                            });
                                        }
                                        if (isClosed && rawExitTs !== undefined) {
                                            chartMarkers.push({
                                                time: rawExitTs,
                                                position: "aboveBar",
                                                color: isWin ? "#22c55e" : "#f43f5e",
                                                shape: "arrowDown",
                                                text: isAr ? "خروج" : "Exit",
                                            });
                                        }

                                        const chartOverlays: { id: string; label: string; kind: "line"; points: { time: number; value: number }[]; color: string }[] = [];
                                        if (entryTime !== undefined && endTime !== undefined) {
                                            const tEnd = Math.max(entryTime, endTime);
                                            const addLine = (id: string, label: string, val: number, color: string) => {
                                                if (typeof val === "number" && Number.isFinite(val) && val > 0) {
                                                    chartOverlays.push({
                                                        id,
                                                        label,
                                                        kind: "line",
                                                        color,
                                                        points: [
                                                            { time: entryTime, value: val },
                                                            { time: tEnd, value: val },
                                                        ],
                                                    });
                                                }
                                            };
                                            addLine("rec-entry", isAr ? "سعر الدخول" : "Entry", entryPrice, "#3b82f6");
                                            addLine("rec-target1", isAr ? "الهدف الأول" : "Target 1", targetPrice, "#10b981");
                                            if (hasTarget2 && target2 > 0) {
                                                addLine("rec-target2", isAr ? "الهدف الثاني" : "Target 2", target2, "#f59e0b");
                                            }
                                            addLine("rec-stop", isTrailingStop ? (isAr ? "وقف الأرباح" : "Trailing Stop") : (isAr ? "وقف الخسارة" : "Stop Loss"), stopLoss, "#f43f5e");
                                            if (isClosed && row.exit_price) {
                                                addLine("rec-exit", isAr ? "سعر الخروج" : "Exit", Number(row.exit_price), isWin ? "#22c55e" : "#e11d48");
                                            }
                                        }

                                        return (
                                            <TradingViewChart
                                                symbol={row.symbol}
                                                exchange={row.exchange}
                                                theme={isDark ? "dark" : "light"}
                                                showApiMarkers={true}
                                                customMarkers={chartMarkers}
                                                strategyOverlays={chartOverlays}
                                                focusTimestamp={entryTime}
                                                onCandlesLoaded={setModalCandles}
                                            />
                                        );
                                    })()}
                                </div>
                            </div>
                        </div>

                        {richDetails?.news_source && (
                            <p className={`text-xs ${d("text-zinc-500", "text-zinc-500")} text-right`} dir="rtl">
                                📑 {richDetails.news_source}
                            </p>
                        )}

                        {/* ── Bottom close button ── */}
                        <div className="flex justify-center pt-4 pb-8">
                            <button
                                onClick={closeRecommendation}
                                className="h-12 px-8 bg-rose-600 hover:bg-rose-500 text-white text-sm font-black flex items-center gap-2 transition-colors active:scale-95"
                            >
                                <X className="w-5 h-5" />
                                {isAr ? "إغلاق التفاصيل" : "Close Details"}
                            </button>
                        </div>

                    </div>
                </div>
            </div>,
            document.body
        );
    };

    const renderShareDialog = () => {
        if (!shareRow) return null;
        const row = shareRow;
        const aiScoreNum = Math.round((row.precision || 0) * 10);
        const plPct = isAnonymousView ? null : (row.profit_loss_pct ?? null);
        const currentPrice = row.last_close || 0;
        const entryPrice = row.entry_price || (plPct && plPct !== -100 ? (currentPrice / (1 + plPct / 100)) : currentPrice) || 0;
        const adjustments: any[] = row.adjustments || [];
        const lastAdj = adjustments.length > 0 ? adjustments[adjustments.length - 1] : null;
        const targetPrice = lastAdj?.new_target ? Number(lastAdj.new_target) : (row.target_price || 0);
        const stopLoss = lastAdj?.new_stop ? Number(lastAdj.new_stop) : (row.stop_loss || 0);
        const isBuy = (row.signal || "").toUpperCase() === "BUY";
        
        const formatDateLocal = (ts: string) => new Date(ts).toLocaleDateString(isAr ? "ar-EG" : "en-US", { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
        const scanDate = formatDateLocal(row.created_at || new Date().toISOString());

        const scoreBgColor = (v: number) => {
            return v >= 7 ? "bg-emerald-500/10 text-emerald-400 border-emerald-500/30" : v >= 5 ? "bg-amber-500/10 text-amber-400 border-amber-500/30" : "bg-rose-500/10 text-rose-400 border-rose-500/30";
        };

        const signalUpper = (row.signal || "").toUpperCase();
        const signalEmoji = signalUpper === "BUY" ? "🟢" : signalUpper === "SELL" ? "🔴" : "exit";
        const baseSym = row.symbol.split('.')[0].toLowerCase();
        
        const isClosed = row.status?.toLowerCase() === "win" || row.status?.toLowerCase() === "loss";
        const pctChangeSinceRec = isAnonymousView ? null : (isClosed
            ? (row.exit_price && entryPrice > 0 ? ((row.exit_price - entryPrice) / entryPrice) * 100 : plPct)
            : percentageChangeSinceEntry(entryPrice, currentPrice));
        const tradeReturnText = pctChangeSinceRec == null
            ? (isAr ? "غير متاح" : "N/A")
            : `${pctChangeSinceRec >= 0 ? "+" : ""}${pctChangeSinceRec.toFixed(2)}%`;
        const rowCurrencyLabel = getRowCurrencyLabel(row);

        const shareText = isAr 
            ? `🚨 توصية صفقة بالذكاء الاصطناعي - EGX BOTS 🚨\n\n` +
              `السهم: ${row.symbol} (${row.exchange})\n` +
              `الإشارة: ${signalUpper === "BUY" ? "شراء" : signalUpper === "SELL" ? "بيع" : "خروج"} ${signalEmoji}\n` +
              `سعر الدخول المقترح: ${fmtStockPrice(entryPrice)} ${rowCurrencyLabel}\n` +
              `الهدف: ${fmtStockPrice(targetPrice, entryPrice)} ${rowCurrencyLabel}\n` +
              `وقف الخسارة: ${fmtStockPrice(stopLoss, entryPrice)} ${rowCurrencyLabel}\n` +
              `تقييم الذكاء الاصطناعي: ${aiScoreNum}/10\n` +
              `القطاع: ${row.sector || "N/A"}\n` +
              `أداء الصفقة: ${tradeReturnText}\n` +
              `التاريخ: ${scanDate}\n\n` +
              `👉 التفاصيل والتحليل: https://egxbots.com/scanner/backtests?tab=bots`
            : `🚨 EGX BOTS AI Trade Signal 🚨\n\n` +
              `Stock: ${row.symbol} (${row.exchange})\n` +
              `Signal: ${signalUpper} ${signalEmoji}\n` +
              `Entry Price: ${fmtStockPrice(entryPrice)} ${rowCurrencyLabel}\n` +
              `Target Price: ${fmtStockPrice(targetPrice, entryPrice)} ${rowCurrencyLabel}\n` +
              `Stop Loss: ${fmtStockPrice(stopLoss, entryPrice)} ${rowCurrencyLabel}\n` +
              `AI Score: ${aiScoreNum}/10\n` +
              `Sector: ${row.sector || "N/A"}\n` +
              `Trade Return: ${tradeReturnText}\n` +
              `Date: ${scanDate}\n\n` +
              `👉 Analyze here: https://egxbots.com/scanner/backtests?tab=bots`;

        const handleShare = (platform: "x" | "telegram" | "whatsapp" | "facebook") => {
            let url = "";
            const pageUrl = `https://egxbots.com/scanner/backtests?tab=bots`;
            switch (platform) {
                case "x":
                    url = `https://twitter.com/intent/tweet?text=${encodeURIComponent(shareText)}`;
                    break;
                case "telegram":
                    url = `https://t.me/share/url?url=${encodeURIComponent(pageUrl)}&text=${encodeURIComponent(shareText)}`;
                    break;
                case "whatsapp":
                    url = `https://api.whatsapp.com/send?text=${encodeURIComponent(shareText)}`;
                    break;
                case "facebook":
                    url = `https://www.facebook.com/sharer/sharer.php?u=${encodeURIComponent(pageUrl)}`;
                    break;
            }
            window.open(url, "_blank", "width=600,height=400");
        };

        const handleDownloadImage = async () => {
            if (!shareCardRef.current || isDownloading) return;
            setIsDownloading(true);
            try {
                const dataUrl = await toPng(shareCardRef.current, {
                    cacheBust: true,
                    backgroundColor: theme === "dark" ? "#09090b" : "#ffffff",
                    style: {
                        transform: "scale(1)",
                    },
                });
                const link = document.createElement("a");
                link.download = `${shareRow.symbol}_egxbots_signal.png`;
                link.href = dataUrl;
                link.click();
            } catch (err) {
                console.error("Error generating image:", err);
            } finally {
                setIsDownloading(false);
            }
        };

        const handleCopyText = () => {
            navigator.clipboard.writeText(shareText);
            setIsCopied(true);
            setTimeout(() => setIsCopied(false), 2000);
        };

        return createPortal(
            <div 
                className="fixed inset-0 z-[2147483647] flex items-center justify-center p-4 bg-zinc-950/70 dark:bg-zinc-950/90 bg-zinc-200/60 backdrop-blur-md overflow-y-auto text-zinc-900 dark:text-white"
                onClick={() => setShareRow(null)}
                dir={isAr ? "rtl" : "ltr"}
            >
                <div 
                    className="relative w-full max-w-md bg-white dark:bg-zinc-900 border-4 border-black dark:border-white p-6 shadow-[8px_8px_0px_rgba(0,0,0,1)] dark:shadow-[8px_8px_0px_rgba(255,255,255,1)] flex flex-col gap-6 animate-in zoom-in-95 duration-150 text-zinc-900 dark:text-white"
                    onClick={(e) => e.stopPropagation()}
                >
                    {/* Header */}
                    <div className="flex items-center justify-between border-b-2 border-black dark:border-zinc-800 pb-4">
                        <h3 className="text-lg font-black uppercase text-zinc-900 dark:text-white">
                            {translate("shareTrade")}
                        </h3>
                        <button
                            onClick={() => setShareRow(null)}
                            className="w-8 h-8 flex items-center justify-center border-2 border-black bg-rose-600 hover:bg-rose-500 text-white font-black transition-colors"
                            aria-label="Close"
                        >
                            <X className="w-4 h-4" />
                        </button>
                    </div>

                    {/* Captured Card Wrapper */}
                    <div className="overflow-hidden border-2 border-black dark:border-zinc-800 bg-zinc-100 dark:bg-zinc-950 p-1 flex justify-center">
                        <div 
                            ref={shareCardRef}
                            className="w-[380px] bg-white dark:bg-zinc-950 p-6 flex flex-col gap-5 border border-zinc-200 dark:border-zinc-800/80 relative select-none"
                        >
                            {/* Card Background Branding/Watermark */}
                            <div className="absolute top-2 right-4 flex items-center gap-1.5">
                                <img src="/favicon_io/apple-touch-icon.png" alt="EGX Bots Logo" className="w-4 h-4 object-contain" />
                                <span className="text-[9px] font-bold tracking-widest text-zinc-400 dark:text-zinc-500 uppercase">
                                    EGX BOTS AI
                                </span>
                            </div>

                            {/* Header Stock Info */}
                            <div className="flex items-center gap-3 border-b border-zinc-200 dark:border-zinc-800/80 pb-4 text-left">
                                <StockLogo symbol={row.symbol} logoUrl={row.logo_url} size="lg" className="rounded-sm" />
                                <div className="min-w-0 flex-1 text-left">
                                    <div className="flex items-center gap-2">
                                        <span className="text-xl font-black uppercase text-zinc-900 dark:text-white tracking-wide truncate">
                                            {row.symbol}
                                        </span>
                                        <span className="text-[9px] font-bold text-zinc-500 dark:text-zinc-400 bg-zinc-100 dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-800 px-1.5 py-0.5 uppercase">
                                            {row.exchange}
                                        </span>
                                    </div>
                                    <p className="text-[10px] text-zinc-400 font-medium truncate mt-0.5">
                                        {row.name}
                                    </p>
                                </div>
                                <div className="shrink-0 flex flex-col items-end gap-1">
                                    {isBuy ? (
                                        <span className="inline-flex items-center gap-1 px-2.5 py-1 bg-emerald-500 text-zinc-950 font-black text-xs rounded-sm">
                                            <TrendingUp className="w-3.5 h-3.5" /> {translate("buy")}
                                        </span>
                                    ) : (
                                        <span className="inline-flex items-center gap-1 px-2.5 py-1 bg-rose-500 text-zinc-950 font-black text-xs rounded-sm">
                                            <TrendingDown className="w-3.5 h-3.5" /> {translate("sell")}
                                        </span>
                                    )}
                                </div>
                            </div>

                            {/* Main Details Grid */}
                            <div className="grid grid-cols-2 gap-4 text-left">
                                {/* Left stats list */}
                                <div className="space-y-3">
                                    <div>
                                        <span className="text-[10px] text-zinc-500 font-bold uppercase tracking-wider block">
                                            {translate("shareEntry")}
                                        </span>
                                        <span className="text-base font-black text-zinc-900 dark:text-white">
                                            {fmtStockPrice(entryPrice)} <span className="text-[10px] font-bold text-zinc-400">{rowCurrencyLabel}</span>
                                        </span>
                                    </div>
                                    <div>
                                        <span className="text-[10px] text-zinc-500 font-bold uppercase tracking-wider block">
                                            {translate("shareTarget")}
                                        </span>
                                        <span className="text-base font-black text-emerald-500 dark:text-emerald-400">
                                            {fmtStockPrice(targetPrice, entryPrice)} <span className="text-[10px] font-bold text-zinc-400">{rowCurrencyLabel}</span>
                                        </span>
                                    </div>
                                    <div>
                                        <span className="text-[10px] text-zinc-500 font-bold uppercase tracking-wider block">
                                            {translate("shareStop")}
                                        </span>
                                        <span className="text-base font-black text-rose-500 dark:text-rose-400">
                                            {fmtStockPrice(stopLoss, entryPrice)} <span className="text-[10px] font-bold text-zinc-400">{rowCurrencyLabel}</span>
                                        </span>
                                    </div>
                                    {isClosed && row.exit_price != null && (
                                        <div>
                                            <span className="text-[10px] text-zinc-500 font-bold uppercase tracking-wider block">
                                                {translate("shareExit")}
                                            </span>
                                            <span className={`text-base font-black ${(row.status || '').toLowerCase() === 'win' ? 'text-emerald-500 dark:text-emerald-400' : 'text-rose-500 dark:text-rose-400'}`}>
                                                {fmtStockPrice(row.exit_price, entryPrice)} <span className="text-[10px] font-bold text-zinc-400">{rowCurrencyLabel}</span>
                                            </span>
                                        </div>
                                    )}
                                </div>

                                {/* Right stats list & AI Score */}
                                <div className="space-y-3 flex flex-col justify-between items-end text-right">
                                    <div className="w-full flex flex-col items-end">
                                        <span className="text-[10px] text-zinc-500 font-bold uppercase tracking-wider block">
                                            {translate("shareScore")}
                                        </span>
                                        <div className={`mt-1 px-3 py-1 border text-xs font-black rounded-sm inline-flex items-center gap-1.5 ${scoreBgColor(aiScoreNum)}`}>
                                            <Cpu className="w-3.5 h-3.5" />
                                            <span>{aiScoreNum}/10</span>
                                        </div>
                                    </div>

                                    <div className="w-full flex flex-col items-end">
                                        <span className="text-[10px] text-zinc-500 font-bold uppercase tracking-wider block">
                                            {isAr ? "أداء الصفقة" : "Trade Return"}
                                        </span>
                                        <span className={`text-base font-black ${pctChangeSinceRec == null ? "text-zinc-500" : pctChangeSinceRec >= 0 ? "text-emerald-500 dark:text-emerald-400" : "text-rose-500 dark:text-rose-400"}`}>
                                            {tradeReturnText}
                                        </span>
                                    </div>

                                    {isClosed && row.exit_price != null && (
                                        <div className="w-full flex flex-col items-end">
                                            <span className="text-[10px] text-zinc-500 font-bold uppercase tracking-wider block">
                                                {translate("shareExit")}
                                            </span>
                                            <span className={`text-base font-black ${(row.status || '').toLowerCase() === 'win' ? 'text-emerald-500 dark:text-emerald-400' : 'text-rose-500 dark:text-rose-400'}`}>
                                                {Number(row.exit_price).toFixed(2)} <span className="text-[10px] font-bold text-zinc-400">{rowCurrencyLabel}</span>
                                            </span>
                                        </div>
                                    )}

                                    <div className="w-full flex flex-col items-end">
                                        <span className="text-[10px] text-zinc-500 font-bold uppercase tracking-wider block">
                                            {translate("shareScanDate")}
                                        </span>
                                        <span className="text-[10px] font-medium text-zinc-500 dark:text-zinc-400 mt-0.5">
                                            {scanDate}
                                        </span>
                                    </div>
                                </div>
                            </div>

                            {/* Mini Candlestick SVG Chart */}
                            {loadingCandles ? (
                                <div className="h-[120px] w-full bg-zinc-100 dark:bg-zinc-900/50 border border-zinc-200 dark:border-zinc-800 flex items-center justify-center text-zinc-500 text-xs font-bold gap-2 mt-2">
                                    <Loader2 className="w-4 h-4 animate-spin text-teal-500 dark:text-teal-400" />
                                    <span>{isAr ? "جاري تحميل الشارت..." : "Loading chart..."}</span>
                                </div>
                            ) : shareCandles.length > 0 ? (() => {
                                const chartWidth = 332;
                                const chartHeight = 120;
                                const paddingX = 20;
                                const paddingY = 25;

                                const N = shareCandles.length;
                                const closes = shareCandles.map(c => c.close);
                                
                                let minPrice = Math.min(...closes) * 0.95;
                                let maxPrice = Math.max(...closes) * 1.05;
                                if (minPrice === maxPrice) {
                                    minPrice -= 1;
                                    maxPrice += 1;
                                }
                                
                                const getX = (i: number) => paddingX + i * ((chartWidth - 2 * paddingX) / (N - 1 || 1));
                                const getY = (price: number) => (chartHeight - paddingY) - ((price - minPrice) / (maxPrice - minPrice)) * (chartHeight - 2 * paddingY);
                                
                                const isClosed = row.status?.toLowerCase() === "win" || row.status?.toLowerCase() === "loss";
                                const lineColor = pctChangeSinceRec == null ? "#71717a" : pctChangeSinceRec >= 0 ? "#10b981" : "#f43f5e";
                                const exitColor = (row.status || '').toLowerCase() === 'win' ? '#10b981' : '#f43f5e';
                                
                                const signalDateStr = new Date(row.created_at).toISOString().split('T')[0];
                                const exitDateStr = new Date(row.updated_at).toISOString().split('T')[0];
                                
                                const entryIdx = shareCandles.findIndex(c => c.date >= signalDateStr);
                                const exitIdx = isClosed ? shareCandles.findIndex(c => c.date >= exitDateStr) : -1;

                                // Build polyline points
                                const points = shareCandles.map((c, i) => `${getX(i)},${getY(c.close)}`).join(" ");
                                
                                // Build gradient area points
                                const areaPoints = [
                                    `${getX(0)},${chartHeight}`,
                                    ...shareCandles.map((c, i) => `${getX(i)},${getY(c.close)}`),
                                    `${getX(N - 1)},${chartHeight}`
                                ].join(" ");

                                return (
                                    <div className="flex flex-col gap-1.5 mt-2">
                                        <span className="text-[9px] text-zinc-500 font-bold uppercase tracking-wider block text-left">
                                            {isAr ? "أداء السعر" : "Price Action"}
                                        </span>
                                        <div className="relative h-[120px] w-full bg-zinc-50 dark:bg-zinc-950 border border-zinc-200 dark:border-zinc-800/80 rounded-sm overflow-hidden p-1">
                                            <svg width={chartWidth} height={chartHeight} className="overflow-visible">
                                                <defs>
                                                    <linearGradient id="chartGradient" x1="0" y1="0" x2="0" y2="1">
                                                        <stop offset="0%" stopColor={lineColor} stopOpacity="0.25" />
                                                        <stop offset="100%" stopColor={lineColor} stopOpacity="0.0" />
                                                    </linearGradient>
                                                </defs>

                                                {/* Grid Lines */}
                                                <line x1={0} y1={chartHeight * 0.25} x2={chartWidth} y2={chartHeight * 0.25} stroke={theme === "dark" ? "#18181b" : "#e4e4e7"} strokeWidth={0.5} strokeDasharray="2 2" opacity={theme === "dark" ? 0.3 : 0.6} />
                                                <line x1={0} y1={chartHeight * 0.5} x2={chartWidth} y2={chartHeight * 0.5} stroke={theme === "dark" ? "#18181b" : "#e4e4e7"} strokeWidth={0.5} strokeDasharray="2 2" opacity={theme === "dark" ? 0.3 : 0.6} />
                                                <line x1={0} y1={chartHeight * 0.75} x2={chartWidth} y2={chartHeight * 0.75} stroke={theme === "dark" ? "#18181b" : "#e4e4e7"} strokeWidth={0.5} strokeDasharray="2 2" opacity={theme === "dark" ? 0.3 : 0.6} />
                                                
                                                {/* Area under the line */}
                                                <polygon
                                                    points={areaPoints}
                                                    fill="url(#chartGradient)"
                                                />

                                                {/* Line Chart */}
                                                <polyline
                                                    fill="none"
                                                    stroke={lineColor}
                                                    strokeWidth="2.5"
                                                    strokeLinecap="round"
                                                    strokeLinejoin="round"
                                                    points={points}
                                                />

                                                {/* Markers & Dots */}
                                                {shareCandles.map((c, i) => {
                                                    const x = getX(i);
                                                    const y = getY(c.close);
                                                    const isEntry = i === entryIdx;
                                                    const isExit = i === exitIdx;

                                                    return (
                                                        <g key={i}>
                                                            {/* Small dot on every point for cleaner look */}
                                                            <circle cx={x} cy={y} r="2" fill={lineColor} opacity="0.5" />

                                                            {/* Entry Point */}
                                                            {isEntry && (
                                                                <g>
                                                                    <circle cx={x} cy={y} r="5" fill="#10b981" stroke="#ffffff" strokeWidth="1.5" />
                                                                    <polygon 
                                                                        points={`${x},${y + 8} ${x - 3},${y + 13} ${x + 3},${y + 13}`} 
                                                                        fill="#10b981" 
                                                                    />
                                                                    <text 
                                                                        x={x} 
                                                                        y={y + 21} 
                                                                        fill="#10b981" 
                                                                        fontSize="7" 
                                                                        fontWeight="black" 
                                                                        textAnchor="middle"
                                                                    >
                                                                        {isAr ? "دخول" : "Buy"}
                                                                    </text>
                                                                </g>
                                                            )}

                                                            {/* Exit Point */}
                                                            {isExit && (
                                                                <g>
                                                                    <circle cx={x} cy={y} r="5" fill={exitColor} stroke="#ffffff" strokeWidth="1.5" />
                                                                    <polygon 
                                                                        points={`${x},${y - 8} ${x - 3},${y - 13} ${x + 3},${y - 13}`} 
                                                                        fill={exitColor} 
                                                                    />
                                                                    <text 
                                                                        x={x} 
                                                                        y={y - 17} 
                                                                        fill={exitColor} 
                                                                        fontSize="7" 
                                                                        fontWeight="black" 
                                                                        textAnchor="middle"
                                                                    >
                                                                        {isAr ? "خروج" : "Exit"}
                                                                    </text>
                                                                </g>
                                                            )}
                                                        </g>
                                                    );
                                                })}
                                            </svg>
                                        </div>
                                    </div>
                                );
                            })() : null}

                            {/* Bottom Disclaimer and Website Link */}
                            <div className="mt-2 pt-3 border-t border-zinc-800/80 flex items-center justify-between gap-4">
                                <p className="text-[8px] text-zinc-500 font-bold leading-normal max-w-[200px] text-left">
                                    {translate("shareDisclaimer")}
                                </p>
                                <span className="text-[10px] font-black text-indigo-600 dark:text-teal-400 tracking-wider">
                                    egxbots.com
                                </span>
                            </div>
                        </div>
                    </div>

                    {/* Sharing / Actions Bar */}
                    <div className="flex flex-col gap-4">
                        {/* Primary Image & Copy Buttons */}
                        <div className="grid grid-cols-2 gap-3">
                            <button
                                onClick={handleDownloadImage}
                                disabled={isDownloading}
                                className="h-10 px-4 border-2 border-black bg-teal-400 hover:bg-teal-300 text-zinc-950 text-xs font-black flex items-center justify-center gap-2 shadow-[2px_2px_0px_rgba(0,0,0,1)] hover:-translate-x-[1px] hover:-translate-y-[1px] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none transition-all disabled:opacity-50"
                            >
                                {isDownloading ? (
                                    <>
                                        <Loader2 className="w-4 h-4 animate-spin" />
                                        <span>{translate("shareDownloading")}</span>
                                    </>
                                ) : (
                                    <>
                                        <Download className="w-4 h-4" />
                                        <span>{translate("shareDownload")}</span>
                                    </>
                                )}
                            </button>

                            <button
                                onClick={handleCopyText}
                                className="h-10 px-4 border-2 border-black bg-zinc-100 hover:bg-zinc-200 text-zinc-900 dark:bg-zinc-800 dark:hover:bg-zinc-700 dark:text-white text-xs font-black flex items-center justify-center gap-2 shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:shadow-[2px_2px_0px_rgba(255,255,255,1)] hover:-translate-x-[1px] hover:-translate-y-[1px] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none transition-all"
                            >
                                {isCopied ? (
                                    <>
                                        <Check className="w-4 h-4 text-emerald-500" />
                                        <span>{translate("shareCopied")}</span>
                                    </>
                                ) : (
                                    <>
                                        <Copy className="w-4 h-4" />
                                        <span>{translate("shareCopy")}</span>
                                    </>
                                )}
                            </button>
                        </div>

                        {/* Social Media Share Buttons */}
                        <div className="grid grid-cols-4 gap-2">
                            <button
                                onClick={() => handleShare("x")}
                                className="h-9 border-2 border-black bg-zinc-100 hover:bg-zinc-200 text-zinc-900 dark:bg-zinc-800 dark:hover:bg-zinc-700 dark:text-white text-xs font-black flex items-center justify-center gap-1.5 shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:shadow-[2px_2px_0px_rgba(255,255,255,1)] hover:-translate-x-[1px] hover:-translate-y-[1px] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none transition-all duration-150"
                            >
                                <svg className="w-3.5 h-3.5 fill-current" viewBox="0 0 24 24">
                                    <path d="M18.244 2.25h3.308l-7.227 8.26 8.502 11.24H16.17l-5.214-6.817L4.99 21.75H1.68l7.73-8.835L1.254 2.25H8.08l4.713 6.231zm-1.161 17.52h1.833L7.084 4.126H5.117z" />
                                </svg>
                                <span className="hidden sm:inline">X</span>
                            </button>

                            <button
                                onClick={() => handleShare("telegram")}
                                className="h-9 border-2 border-black bg-zinc-100 hover:bg-zinc-200 text-zinc-900 dark:bg-zinc-800 dark:hover:bg-zinc-700 dark:text-white text-xs font-black flex items-center justify-center gap-1.5 shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:shadow-[2px_2px_0px_rgba(255,255,255,1)] hover:-translate-x-[1px] hover:-translate-y-[1px] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none transition-all duration-150"
                            >
                                <Send className="w-3.5 h-3.5 text-sky-500" />
                                <span className="hidden sm:inline">Telegram</span>
                            </button>

                            <button
                                onClick={() => handleShare("whatsapp")}
                                className="h-9 border-2 border-black bg-zinc-100 hover:bg-zinc-200 text-zinc-900 dark:bg-zinc-800 dark:hover:bg-zinc-700 dark:text-white text-xs font-black flex items-center justify-center gap-1.5 shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:shadow-[2px_2px_0px_rgba(255,255,255,1)] hover:-translate-x-[1px] hover:-translate-y-[1px] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none transition-all duration-150"
                            >
                                <MessageCircle className="w-3.5 h-3.5 text-emerald-500" />
                                <span className="hidden sm:inline">WhatsApp</span>
                            </button>

                            <button
                                onClick={() => handleShare("facebook")}
                                className="h-9 border-2 border-black bg-zinc-100 hover:bg-zinc-200 text-zinc-900 dark:bg-zinc-800 dark:hover:bg-zinc-700 dark:text-white text-xs font-black flex items-center justify-center gap-1.5 shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:shadow-[2px_2px_0px_rgba(255,255,255,1)] hover:-translate-x-[1px] hover:-translate-y-[1px] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none transition-all duration-150"
                            >
                                <svg className="w-3.5 h-3.5 fill-current text-blue-600" viewBox="0 0 24 24">
                                    <path d="M22 12c0-5.52-4.48-10-10-10S2 6.48 2 12c0 4.84 3.44 8.87 8 9.8V15H8v-3h2V9.5C10 7.57 11.57 6 13.5 6H16v3h-2c-.55 0-1 .45-1 1v2h3v3h-3v6.95c4.56-.93 8-4.96 8-9.75z" />
                                </svg>
                                <span className="hidden sm:inline">Facebook</span>
                            </button>
                        </div>
                    </div>
                </div>
            </div>,
            document.body
        );
    };

    function selectStrategy(strategy: TradeStrategy) {
        if (strategy === mainTab) return;
        setMainTab(strategy);
        setCurrentPage(1);
        const url = new URL(window.location.href);
        url.searchParams.set("tab", strategy !== "medium_swings" ? strategy :
            activeTab === "active" ? "bots" : activeTab);
        if (document.querySelector(".mobile-bottom-nav")?.getClientRects().length) {
            window.history.pushState(null, "", url);
        } else {
            window.history.replaceState(null, "", url);
        }
    }

    // ─── Main Table ────────────────────────────────────────────────────────────
    return (
        <div
            onClick={handleLandingClick}
            className={`w-full min-w-0 max-w-none mx-auto flex flex-col space-y-4 md:space-y-6 ${isLandingPage && !user ? "cursor-pointer" : ""}`}
        >
            {/* Dialog */}
            {renderDialog()}
            {mounted && tabParam === linkedTab && closedLinkId !== null && closureNotice && createPortal(
                <div role="dialog" aria-modal="true" aria-label={isAr ? (closeOnly ? "تفاصيل إغلاق التوصية" : "تفاصيل تحديث التوصية") : (closeOnly ? "Closed recommendation details" : "Recommendation update")} dir={isAr ? "rtl" : "ltr"} className="fixed inset-0 z-[2147483647] grid place-items-center bg-black/80 p-4">
                    <div className="w-full max-w-md rounded-2xl bg-white p-6 text-zinc-950 dark:bg-zinc-900 dark:text-white">
                        <div className="flex items-center justify-between gap-3 mb-4">
                            <h2 className="font-black">{isAr ? (closeOnly ? "تفاصيل التوصية المغلقة" : "تفاصيل تحديث التوصية") : (closeOnly ? "Closed recommendation details" : "Recommendation update")}</h2>
                            <button type="button" aria-label={isAr ? "إغلاق" : "Close"} onClick={closeRecommendation} className="p-2"><X size={20} /></button>
                        </div>
                        {closureNotice.kind === "loading" ? (
                            <p role="status">{isAr ? "جار تحميل التوصية المحددة..." : "Loading the selected recommendation..."}</p>
                        ) : closureNotice.kind === "locked" ? (
                            <>
                                <p className="font-bold">{closureNotice.row?.status === "open" ? (isAr ? "تحديث توصية قائمة" : "Open recommendation update") : closureNotice.row?.status === "win" ? (isAr ? "إغلاق بربح" : "Closed with profit") : (isAr ? "إغلاق بخسارة" : "Closed with loss")}{closureNotice.row?.profit_loss_pct != null ? ` · ${closureNotice.row.profit_loss_pct.toFixed(2)}%` : ""}</p>
                                <p className="my-3">{isAr ? "التفاصيل محجوبة طبقًا لباقتك الحالية." : "Full details are restricted by your current plan."}</p>
                                <Link prefetch={false} href={user ? "/pricing" : `/login?redirect=${encodeURIComponent("/scanner/backtests?tab=" + linkedTab + "&market=" + closedLinkMarket + (closeOnly ? "&closed_id=" : "&recommendation_id=") + closedLinkId)}`} className="font-bold text-amber-600">{user ? (isAr ? "عرض الباقات" : "View plans") : (isAr ? "تسجيل الدخول" : "Sign in")}</Link>
                            </>
                        ) : (
                            <p role="alert">{closureNotice.kind === "missing" ? (isAr ? "هذه التوصية المحددة غير متاحة." : "This specific recommendation is no longer available.") : (isAr ? "تعذر تحميل التوصية. جرّب مرة أخرى لاحقًا." : "Could not load this recommendation. Try again later.")}</p>
                        )}
                    </div>
                </div>, document.body
            )}

            {renderLockedUpsellModal()}

            {/* Share Dialog */}
            {renderShareDialog()}

            {limit === Infinity && (!isLandingPage || user) && (
                <div className="mobile-strategy-bar sticky top-[var(--header-offset,68px)] z-40 min-w-0 md:hidden">
                    <TradeStrategyTabs selected={mainTab} isAr={isAr} onSelect={selectStrategy} counts={{ medium_swings: recsLoading ? null : tabCounts.activeCount, short_swings: strategyCounts.short_swings, fast_scanner: strategyCounts.fast_scanner }} />
                </div>
            )}

            {limit === Infinity && (!isLandingPage || user) && (
                <div className="hidden md:block">
                    <MarketOverviewSummary isAr={isAr} onOpen={() => router.push("/scanner/market")} />
                </div>
            )}

            {/* ── Top-Level Systems Navigation Bar (4 Unified Systems Tabs) ────────────────────────── */}
            {limit === Infinity && (!isLandingPage || user) && (
                <div className="hidden md:block sticky top-[var(--header-offset,68px)] z-40 mb-4 sm:mb-6 px-1 sm:px-2 md:px-4 lg:px-6">
                    <div className="grid grid-cols-2 lg:grid-cols-4 border-2 sm:border-4 border-black dark:border-white bg-zinc-100/95 dark:bg-zinc-900/95 backdrop-blur-md shadow-[3px_3px_0px_rgba(0,0,0,1)] sm:shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[3px_3px_0px_rgba(255,255,255,1)] dark:sm:shadow-[4px_4px_0px_rgba(255,255,255,1)] p-1.5 sm:p-2 md:p-2.5 gap-1.5 sm:gap-2 select-none">
                        {[
                            {
                                id: "medium_swings",
                                shortLabel: isAr ? "إشارات المدى المتوسط 📈" : "Medium Signals 📈",
                                label: isAr ? "إشارات المدى المتوسط 📈" : "Medium-Term Signals 📈",
                                subtitle: isAr ? "تحليل الاتجاه الفني (2 إلى 6 أسابيع)" : "Trend Technical Analysis (2–6 Weeks)",
                                icon: Layers,
                            },
                            {
                                id: "short_swings",
                                shortLabel: isAr ? "إشارات المدى القصير ⚡" : "Short Signals ⚡",
                                label: isAr ? "إشارات المدى القصير ⚡" : "Short-Term Signals ⚡",
                                subtitle: isAr ? "رصد الزخم الفني (3 إلى 10 جلسات)" : "Momentum Technical Scan (3–10 Sessions)",
                                icon: Zap,
                                isSpecial: true,
                                isShortSwings: true,
                            },
                            {
                                id: "fast_scanner",
                                shortLabel: isAr ? "إشارات الرصد اللحظي 🎯 (BETA)" : "Intraday Signals 🎯 (BETA)",
                                label: isAr ? "إشارات الرصد اللحظي 🎯 (BETA)" : "Intraday Fast Signals 🎯 (BETA)",
                                subtitle: isAr ? "رادار السيولة السريع (1 إلى 4 جلسات)" : "15m Liquidity Radar (1–4 Sessions)",
                                icon: Target,
                                isSpecial: true,
                                isFastScanner: true,
                                badge: "BETA",
                            },
                            {
                                id: "comparison",
                                shortLabel: isAr ? "مقارنة الأنظمة ⚖️" : "3-Systems Compare ⚖️",
                                label: isAr ? "مقارنة الأنظمة الثلاثة ⚖️" : "3-Systems Comparison ⚖️",
                                subtitle: isAr ? "مقارنة الأداء والإحصائيات التاريخية" : "Head-to-head empirical metrics",
                                icon: Scale,
                            },
                        ].map(tab => {
                            const isSelected = mainTab === tab.id;
                            const Icon = tab.icon;
                            return (
                                <button
                                    key={tab.id}
                                    type="button"
                                    aria-pressed={isSelected}
                                    onClick={() => selectStrategy(tab.id as TradeStrategy)}
                                    className={`py-2 px-2 sm:py-3 sm:px-3.5 md:px-4 font-black text-xs sm:text-sm flex items-center justify-between gap-1 sm:gap-2 transition-all duration-100 active:scale-98 border-2 cursor-pointer ${
                                        isSelected
                                            ? ((tab as any).isShortSwings
                                                ? "bg-gradient-to-r from-amber-500 to-orange-500 text-black border-black shadow-[2px_2px_0px_#000]"
                                                : (tab as any).isFastScanner
                                                ? "bg-gradient-to-r from-emerald-400 to-teal-400 text-black border-black shadow-[2px_2px_0px_#000]"
                                                : tab.id === "comparison"
                                                ? "bg-[#FFE600] text-black border-black shadow-[2px_2px_0px_#000]"
                                                : "bg-black dark:bg-white border-black dark:border-white text-white dark:text-black shadow-[2px_2px_0px_rgba(0,0,0,0.2)]")
                                            : ((tab as any).isShortSwings
                                                ? "bg-amber-500/10 text-amber-600 dark:text-amber-400 border-amber-500/40 hover:bg-amber-500/20"
                                                : (tab as any).isFastScanner
                                                ? "bg-emerald-500/10 text-emerald-700 dark:text-emerald-400 border-emerald-500/40 hover:bg-emerald-500/20"
                                                : "bg-white dark:bg-zinc-950 text-black dark:text-white border-transparent hover:bg-zinc-50 dark:hover:bg-zinc-800")
                                    }`}
                                >
                                    <div className="flex items-center gap-1.5 sm:gap-2 truncate">
                                        <Icon className={`w-3.5 h-3.5 sm:w-4 sm:h-4 shrink-0 ${isSelected ? ((tab as any).isShortSwings || (tab as any).isFastScanner || tab.id === "comparison" ? "text-black" : "text-amber-400 dark:text-zinc-900") : (tab as any).isShortSwings ? "text-amber-500" : (tab as any).isFastScanner ? "text-emerald-500" : "text-zinc-500"}`} />
                                        <div className="truncate text-start">
                                            <span className="font-black truncate block sm:hidden text-[10px] leading-tight">{tab.shortLabel}</span>
                                            <span className="font-black truncate hidden sm:block text-xs sm:text-sm">{tab.label}</span>
                                            <span className={`text-[10px] font-bold hidden md:block truncate opacity-80 ${isSelected ? ((tab as any).isShortSwings || (tab as any).isFastScanner || tab.id === "comparison" ? "text-zinc-900" : "text-zinc-300 dark:text-zinc-700") : "text-zinc-500"}`}>
                                                {tab.subtitle}
                                            </span>
                                        </div>
                                    </div>
                                    {(tab as any).isSpecial && (
                                        <span className={`px-1 py-0.2 sm:px-1.5 sm:py-0.5 text-[8px] sm:text-[10px] font-black uppercase tracking-wider shrink-0 border border-black ${
                                            (tab as any).badge === "BETA"
                                                ? isSelected
                                                    ? "bg-black text-cyan-300"
                                                    : "bg-cyan-400 text-black"
                                                : isSelected
                                                ? "bg-black text-[#FFE600]"
                                                : "bg-gradient-to-r from-amber-500 to-orange-500 text-slate-950"
                                        }`}>
                                            {(tab as any).badge || "PRO"}
                                        </span>
                                    )}
                                </button>
                            );
                        })}
                    </div>
                </div>
            )}

            {/* ── Main View Switching ─────────────────────────────────────── */}
            {mainTab === "short_swings" ? (
                <ShortSwingsTab key={user?.id || "anonymous"} viewerKey={user?.id || "anonymous"} viewerReady={!authLoading} isPro={isProView} onSelectStock={handleStockClick} initialView={tradeViewFromQuery(searchParams.get("view"))} />
            ) : mainTab === "fast_scanner" ? (
                <FastScannerTab isAr={isAr} isPro={isProView} initialView={tradeViewFromQuery(searchParams.get("view"))} />
            ) : mainTab === "comparison" ? (
                <SystemsComparisonTab isAr={isAr} isPro={isProView} recommendations={recommendations} />
            ) : (
                <div className="space-y-4 md:space-y-6">
                    {/* Compact system summary first on phones: recommendation
                        count (incl. the empty state) + the averages, without
                        scrolling past banners and big KPI cards. */}
                    {limit === Infinity && (!isLandingPage || user) && (
                        <section aria-label={isAr ? "خلاصة النظام المتوسط" : "Medium system summary"} className="rounded-2xl border border-zinc-200 bg-white p-3 dark:border-zinc-800 dark:bg-zinc-950 md:hidden">
                            {tabCounts.activeCount === 0 ? (
                                <p className="text-sm font-black text-black dark:text-white">
                                    {isAr ? "لا توجد توصية نشطة حاليًا في النظام المتوسط" : "No active recommendation in the medium system right now"}
                                </p>
                            ) : (
                                <p className="text-sm font-black text-black dark:text-white">
                                    {isAr ? `${tabCounts.activeCount} توصية نشطة في النظام المتوسط` : `${tabCounts.activeCount} active medium-system recommendations`}
                                </p>
                            )}
                            <div className="mt-2 grid grid-cols-4 gap-2 text-center">
                                {[
                                    { label: isAr ? "نشطة" : "Active", value: String(tabCounts.activeCount) },
                                    { label: isAr ? "متوسط المدة" : "Avg holding", value: systemKpis.avgHoldingDays == null ? "—" : `${systemKpis.avgHoldingDays.toFixed(1)}${isAr ? " يوم" : "d"}` },
                                    { label: isAr ? "النجاح" : "Win rate", value: systemKpis.winRate == null ? "—" : `${systemKpis.winRate.toFixed(1)}%` },
                                    { label: isAr ? "عامل الربح" : "Profit factor", value: systemKpis.profitFactor == null ? "—" : systemKpis.profitFactor.toFixed(2) },
                                ].map((item) => (
                                    <div key={item.label} className="rounded-xl bg-zinc-100 px-1 py-2 dark:bg-zinc-900">
                                        <div className="font-mono text-sm font-black text-black dark:text-white">{item.value}</div>
                                        <div className="mt-0.5 text-[10px] font-bold text-zinc-500">{item.label}</div>
                                    </div>
                                ))}
                            </div>
                        </section>
                    )}
                    {/* ── 1. COLLAPSIBLE DEFINITION & METHODOLOGY BANNER (Matching Short & Fast Swings) ── */}
                    {limit === Infinity && (!isLandingPage || user) && (
                        <div className="strategy-banner border-4 border-black dark:border-white bg-[#FFE600] text-black shadow-[6px_6px_0px_#000] dark:shadow-[6px_6px_0px_#fff] overflow-hidden">
                            <div className="p-4 sm:p-5 flex flex-col lg:flex-row lg:items-center justify-between gap-4">
                                <div className="space-y-2">
                                    <div className="flex flex-wrap items-center gap-2">
                                        <span className="inline-flex items-center gap-1.5 px-3 py-1 border-2 border-black bg-black text-[#FFE600] text-xs font-black uppercase tracking-wider shadow-[2px_2px_0px_#000]">
                                            <Layers className="w-4 h-4 text-[#FFE600]" />
                                            <span>{isAr ? "إشارات المدى المتوسط 📈" : "Medium-Term Signals 📈"}</span>
                                        </span>
                                        <span className="hidden sm:inline-flex items-center gap-1 px-2.5 py-1 border-2 border-black bg-white text-black text-xs font-black shadow-[2px_2px_0px_#000]">
                                            <LineChart className="w-3.5 h-3.5 text-blue-600" />
                                            <span>{isAr ? "تحليل الاتجاه الفني والاستثماري (2 إلى 6 أسابيع)" : "Trend & Technical Analysis (2–6 Weeks)"}</span>
                                        </span>
                                        <span className="hidden sm:inline-flex items-center gap-1 px-2.5 py-1 border-2 border-black bg-emerald-400 text-black text-xs font-black shadow-[2px_2px_0px_#000]">
                                            <ShieldCheck className="w-3.5 h-3.5" />
                                            <span>{isAr ? "نماذج فنية كلاسيكية • تقييم كمي شامل" : "Classic Chart Patterns • Multi-Factor Scoring"}</span>
                                        </span>
                                    </div>

                                    <h1 className="text-base sm:text-2xl lg:text-3xl font-black text-black tracking-tight leading-tight">
                                        {isAr ? "نظام إشارات المدى المتوسط ورصد الاتجاه الفني والأساسي" : "Medium-Term Signals & Technical Trend Scanning System"}
                                    </h1>

                                    <p className="hidden md:block text-xs sm:text-sm font-bold text-zinc-900 leading-relaxed max-w-3xl">
                                        {isAr
                                            ? isSaudi
                                                ? "استراتيجية فنية واستثمارية تراكمية تفحص أسهم السوق السعودي (تاسي) لرصد نماذج القيعان والتجميع وموجات الصعود على مدى 2 إلى 6 أسابيع مع تقييم كمي شامل."
                                                : "استراتيجية فنية واستثمارية تراكمية تفحص أسهم البورصة المصرية لرصد نماذج القيعان والتجميع وموجات الصعود على مدى 2 إلى 6 أسابيع مع تقييم كمي شامل."
                                            : isSaudi
                                                ? "Algorithmic technical and investment strategy scanning Saudi Tadawul (TASI) stocks to spot accumulation bases, bottoming patterns, and trend breakouts over 2–6 weeks."
                                                : "Algorithmic technical and investment strategy scanning EGX stocks to spot accumulation bases, bottoming patterns, and trend breakouts over 2–6 weeks."}
                                    </p>
                                </div>

                                <div className="strategy-header-actions flex flex-wrap items-center gap-2.5 shrink-0">
                                    <button
                                        onClick={() => refreshRecommendationData()}
                                        disabled={recsLoading}
                                        className="h-10 px-4 border-2 border-black bg-white hover:bg-zinc-100 text-black font-black text-xs uppercase flex items-center justify-center gap-2 shadow-[2px_2px_0px_#000] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none transition-all cursor-pointer"
                                    >
                                        <RefreshCw className={`w-3.5 h-3.5 ${recsLoading ? "animate-spin" : ""}`} />
                                        <span>{recsLoading ? (isAr ? "جار التحديث..." : "Refreshing...") : (isAr ? "تحديث الإشارات" : "Refresh")}</span>
                                    </button>

                                    {!isProView && (
                                        <Link
                                            href="/pricing"
                                            className="h-10 px-4 border-2 border-black bg-black hover:bg-zinc-900 text-[#FFE600] font-black text-xs uppercase flex items-center justify-center gap-2 shadow-[2px_2px_0px_#000] transition-all"
                                            prefetch={false}
                                        >
                                            <Crown className="w-3.5 h-3.5 text-[#FFE600]" />
                                            <span>{isAr ? "ترقية إلى PRO" : "Upgrade to PRO"}</span>
                                        </Link>
                                    )}

                                    <button
                                        onClick={() => setIsMediumGuideOpen(prev => !prev)}
                                        aria-expanded={isMediumGuideOpen}
                                        aria-controls={isMediumGuideOpen ? "medium-strategy-definition" : undefined}
                                        className="h-10 px-4 border-2 border-black bg-black text-[#FFE600] hover:bg-zinc-900 font-black text-xs uppercase flex items-center justify-center gap-1.5 shadow-[2px_2px_0px_#000] active:translate-x-[1px] active:translate-y-[1px] transition-all cursor-pointer"
                                    >
                                        <span>{isMediumGuideOpen ? (isAr ? "إغلاق التعريف ▴" : "Close details ▴") : (isAr ? "عرض تعريف الاستراتيجية ▾" : "Show strategy details ▾")}</span>
                                        {isMediumGuideOpen ? <ChevronUp className="w-4 h-4 text-[#FFE600]" /> : <ChevronDown className="w-4 h-4 text-[#FFE600]" />}
                                    </button>
                                </div>
                            </div>

                            {/* Collapsible Content */}
                            {isMediumGuideOpen && (
                                <div id="medium-strategy-definition" className="border-t-4 border-black dark:border-white bg-white dark:bg-zinc-950 p-4 sm:p-6 space-y-6" dir={isAr ? "rtl" : "ltr"}>
                                    <div className="border-2 border-black dark:border-zinc-700 bg-blue-50 dark:bg-blue-950/20 p-4 sm:p-5 space-y-2">
                                        <div className="flex items-center gap-2 text-blue-800 dark:text-blue-400 font-black text-sm uppercase">
                                            <Layers className="w-4 h-4" />
                                            <span>{isAr ? "منهجية وقواعد إشارات المدى المتوسط" : "Medium-Term Strategy Methodology"}</span>
                                        </div>
                                        <p className="text-xs sm:text-sm font-bold text-zinc-900 dark:text-zinc-100 leading-relaxed max-w-4xl">
                                            {isAr
                                                ? "تعتمد الاستراتيجية على رصد موجات الصعود الهادئة ونماذج الانعكاس الإيجابي وتجاوز القمم السعرية مع تدفق سيولة تدريجي، وتهدف إلى تحقيق عوائد متوازنة عبر الصبر على الصفقة مع حماية رأس المال عبر وقف خسارة مرن يتناسب مع تقلبات السوق الأسبوعية."
                                                : "Focuses on steady trend waves, reversal confirmations, and structural breakouts with sustained institutional volume over multi-week holding periods."}
                                        </p>
                                    </div>

                                    <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                                        <div className="border-2 border-black dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-900/70 p-4 space-y-2.5">
                                            <div className="flex items-center gap-2">
                                                <div className="w-6 h-6 border-2 border-black bg-[#FFE600] flex items-center justify-center font-black text-xs text-black">1</div>
                                                <h3 className="font-black text-xs sm:text-sm text-black dark:text-white">
                                                    {isAr ? "الأفق الزمني وإدارة الصبر" : "Time Horizon"}
                                                </h3>
                                            </div>
                                            <p className="text-xs font-bold text-zinc-600 dark:text-zinc-400 leading-relaxed">
                                                {isAr
                                                    ? "من 2 إلى 6 أسابيع (متوسط 25 - 45 يوم عمل). الصفقات مصممة للمتداول والمستثمر الذي لا يرغب في المتابعة اللحظية أمام الشاشة ويفضل إعطاء السهم الوقت الكافي لاكتمال النموذج."
                                                    : "2 to 6 weeks holding horizon. Designed for non-screen watchers seeking structured multi-week swing moves."}
                                            </p>
                                        </div>

                                        <div className="border-2 border-black dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-900/70 p-4 space-y-2.5">
                                            <div className="flex items-center gap-2">
                                                <div className="w-6 h-6 border-2 border-black bg-blue-400 flex items-center justify-center font-black text-xs text-black">2</div>
                                                <h3 className="font-black text-xs sm:text-sm text-black dark:text-white">
                                                    {isAr ? "قواعد الفحص والرصد الفني" : "Technical Selection"}
                                                </h3>
                                            </div>
                                            <p className="text-xs font-bold text-zinc-600 dark:text-zinc-400 leading-relaxed">
                                                {isAr
                                                    ? "فحص كمي يدمج نماذج القيعان المزدوجة، كسر قنوات التجميع، مؤشرات الزخم والسيولة (RSI, ADX, MACD)، وتقييم مالي وقطاعي لحصر الأسهم ذات الجدارة الفنية العالية."
                                                    : "Combines classic bottom patterns, accumulation breakouts, trend momentum indicators, and multi-factor quantitative scores."}
                                            </p>
                                        </div>

                                        <div className="border-2 border-black dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-900/70 p-4 space-y-2.5">
                                            <div className="flex items-center gap-2">
                                                <div className="w-6 h-6 border-2 border-black bg-emerald-400 flex items-center justify-center font-black text-xs text-black">3</div>
                                                <h3 className="font-black text-xs sm:text-sm text-black dark:text-white">
                                                    {isAr ? "الأهداف وإدارة المخاطر" : "Targets & Risk Plan"}
                                                </h3>
                                            </div>
                                            <p className="text-xs font-bold text-zinc-600 dark:text-zinc-400 leading-relaxed">
                                                {isAr
                                                    ? "تحديد مستهدفين استرشاديين (هدف أول T1 وهدف ثانٍ T2) مع وقف خسارة استرشادي واسع (-7% إلى -12%) لتجنب خروج التذبذب العادي مع تحديث حالة الإشارة رقمياً."
                                                    : "Preset dual target levels (T1 & T2) with wide protective stops (-7% to -12%) to absorb routine volatility without premature exits."}
                                            </p>
                                        </div>
                                    </div>
                                </div>
                            )}
                        </div>
                    )}

                    {/* Outdated / Delayed Warning Panel */}
                    {isDelayedView && (
                        <div className="space-y-3" dir={isAr ? "rtl" : "ltr"}>
                            {!user && (
                                <div className="p-4 border-4 border-black dark:border-white bg-sky-300 text-black font-bold flex flex-col sm:flex-row items-stretch sm:items-center justify-between gap-3 text-xs shadow-[4px_4px_0px_rgba(0,0,0,1)]">
                                    <div className="flex items-center gap-2 text-black">
                                        <Clock className="w-4 h-4 shrink-0 text-black" />
                                        <span className="text-black font-bold">{isAr ? "نتائج الإشارات المغلقة ظاهرة فوراً، وتُخفى هويتها خلال فترة التأخير. سجّل الدخول للاطلاع على الإشارات المفتوحة المتاحة بعد التأخير." : "Closed results appear immediately; identities are hidden during the delay. Sign in to see eligible delayed open signals."}</span>
                                    </div>
                                    <a
                                        href="/login?redirect=%2Fscanner%2Fbacktests%3Ftab%3Dbots"
                                        className="btn-banner-action inline-flex shrink-0 items-center justify-center border-2 border-black bg-black px-4 py-2 font-black uppercase tracking-wide hover:bg-zinc-800 shadow-[2px_2px_0px_rgba(0,0,0,1)] transition-all"
                                        style={{ color: "#ffffff", backgroundColor: "#000000" }}
                                    >
                                        <span className="font-black" style={{ color: "#ffffff" }}>
                                            {isAr ? "تسجيل الدخول" : "Sign in"}
                                        </span>
                                    </a>
                                </div>
                            )}
                            <div className="p-4 border-4 border-black dark:border-white bg-amber-300 text-black font-bold flex flex-col sm:flex-row items-stretch sm:items-center justify-between gap-3 text-xs shadow-[4px_4px_0px_rgba(0,0,0,1)]">
                                <div className="flex items-center gap-2 text-black">
                                    <Clock className="w-4 h-4 shrink-0 text-black" />
                                    <span className="text-black font-bold">{isAr ? "Free: الإشارات المفتوحة المتاحة بعد 15 يوماً للمسجلين؛ الفرص المفتوحة بعائد فوق 50% تظل هويتها محجوبة. نتائج الإشارات المغلقة تظهر فوراً، وتُتاح الهوية بعد فترة التأخير. إحصاءات العرض المجاني قد لا تشمل السجل الكامل." : "Free: eligible open signals are delayed 15 days for signed-in users; open opportunities above 50% remain identity-locked. Closed outcomes appear immediately and their identities are released after the delay. Free statistics may be incomplete."}</span>
                                </div>
                                <a
                                    href="/pricing"
                                    className="btn-banner-action inline-flex shrink-0 items-center justify-center border-2 border-black bg-black px-4 py-2 font-black uppercase tracking-wide hover:bg-zinc-800 shadow-[2px_2px_0px_rgba(0,0,0,1)] transition-all"
                                    style={{ color: "#ffffff", backgroundColor: "#000000" }}
                                >
                                    <span className="font-black" style={{ color: "#ffffff" }}>
                                        {isAr ? "اشترك في Pro" : "Subscribe to Pro"}
                                    </span>
                                </a>
                            </div>
                        </div>
                    )}
                    {isOutdated && (
                        <div className="p-4 border-4 border-black dark:border-white neobrutal-bg-pink text-black dark:text-black font-bold flex items-center justify-between text-xs shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_rgba(255,255,255,1)]">
                            <div className="flex items-center gap-2">
                                <AlertTriangle className="w-4 h-4 shrink-0" />
                                <span>{translate("outdated")}</span>
                            </div>
                            {limit === Infinity && (
                                <button
                                    onClick={refreshRecommendationData}
                                    className="underline font-black uppercase tracking-wider text-black"
                                    style={{ color: "#000000" }}
                                >
                                    {translate("retryBtn")}
                                </button>
                            )}
                        </div>
                    )}

                    {/* Medium Swings Sub-Tabs Navigation Bar (At Top) */}
                    {limit === Infinity && (!isLandingPage || user) && (
                        <div className="strategy-subtabs no-scrollbar flex overflow-x-auto sm:grid sm:grid-cols-4 border-4 border-black dark:border-white bg-zinc-100 dark:bg-zinc-900 shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_rgba(255,255,255,1)] p-1.5 gap-2 select-none">
                            {[
                                { id: "active", label: isAr ? "الإشارات النشطة (المفتوحة)" : "Active Signals", count: tabCounts.activeCount, icon: Activity },
                                { id: "closed", label: isAr ? "أرشيف الإشارات (المغلقة)" : "Closed Signals", count: tabCounts.closedCount, icon: History },
                                { id: "all", label: isAr ? "جميع الإشارات" : "All Signals", count: tabCounts.totalCount, icon: Layers },
                                { id: "analytics", label: isAr ? "تقويم الأداء والإحصائيات" : "Performance Calendar", count: null, icon: Calendar, isSpecial: true },
                            ].map(tab => {
                                const isSelected = activeTab === tab.id;
                                const Icon = tab.icon;
                                return (
                                    <button
                                        key={tab.id}
                                        onClick={() => {
                                            setActiveTab(tab.id as any);
                                            setCurrentPage(1);
                                            if (typeof window !== "undefined" && window.history?.replaceState) {
                                                const url = new URL(window.location.href);
                                                if (tab.id === "analytics") {
                                                    url.searchParams.set("tab", "analytics");
                                                } else {
                                                    url.searchParams.delete("tab");
                                                }
                                                window.history.replaceState({}, "", url.toString());
                                            }
                                        }}
                                        className={`shrink-0 sm:shrink py-2.5 sm:py-3 px-3 sm:px-4 font-black text-xs sm:text-sm flex items-center justify-between gap-2 transition-all duration-100 active:scale-98 border-2 ${
                                            isSelected
                                                ? tab.isSpecial
                                                    ? "bg-[#FFE600] text-black border-black shadow-[2px_2px_0px_#000]"
                                                    : "bg-black dark:bg-white border-black dark:border-white text-white dark:text-black shadow-[2px_2px_0px_rgba(0,0,0,0.2)]"
                                                : "bg-white dark:bg-zinc-950 text-black dark:text-white border-transparent hover:bg-zinc-50 dark:hover:bg-zinc-800"
                                        }`}
                                    >
                                        <div className="flex items-center gap-2 truncate">
                                            <Icon className={`w-4 h-4 shrink-0 ${isSelected ? (tab.isSpecial ? "text-black" : "text-amber-400 dark:text-zinc-900") : "text-zinc-500"}`} />
                                            <span className="font-black truncate">{tab.label}</span>
                                        </div>
                                        {tab.count != null && (
                                            <span className={`px-2 py-0.5 text-xs font-bold font-mono shrink-0 ${
                                                isSelected
                                                    ? "bg-zinc-800 dark:bg-zinc-200 text-zinc-100 dark:text-zinc-900"
                                                    : "bg-zinc-100 dark:bg-zinc-900 text-zinc-600 dark:text-zinc-400 border border-zinc-200 dark:border-zinc-800"
                                            }`}>
                                                {tab.count}
                                            </span>
                                        )}
                                        {tab.isSpecial && (
                                            <span className={`px-1.5 py-0.5 text-[10px] font-black uppercase tracking-wider shrink-0 ${
                                                isSelected
                                                    ? "bg-black text-[#FFE600] border border-black"
                                                    : "bg-amber-400 text-black border border-black"
                                            }`}>
                                                PRO
                                            </span>
                                        )}
                                    </button>
                                );
                            })}
                        </div>
                    )}

                    {/* Performance Summary Cards (Neo-Brutalist 4 KPI Cards - Consistent across Medium, Short & Fast) */}
                    {limit === Infinity && (!isLandingPage || user) && activeTab !== "analytics" && (
                        <details className="mobile-collapse stats-collapse">
                            <summary className="flex min-h-12 cursor-pointer list-none items-center justify-between rounded-2xl border border-zinc-200 bg-white px-4 text-sm font-black text-black dark:border-zinc-800 dark:bg-zinc-900 dark:text-white md:hidden">
                                {isAr ? "الإحصائيات" : "Statistics"}
                                <span aria-hidden="true">▾</span>
                            </summary>
                        <div className="strategy-kpis mt-3 grid grid-cols-2 lg:grid-cols-4 gap-3 sm:gap-4 md:mt-0">
                            {/* KPI 1: Profit Factor */}
                            <div className="p-4 border-4 border-black dark:border-white bg-white dark:bg-zinc-950 shadow-[4px_4px_0px_#000] dark:shadow-[4px_4px_0px_#fff]">
                                <div className="flex items-center justify-between mb-2">
                                    <span className="text-xs font-black uppercase text-zinc-500">
                                        {isAr ? "عامل الربح (Profit Factor)" : "Profit Factor"}
                                    </span>
                                    <div className="w-7 h-7 border-2 border-black bg-amber-400 flex items-center justify-center font-black text-black">
                                        <TrendingUp className="w-4 h-4" />
                                    </div>
                                </div>
                                <div className="text-2xl sm:text-3xl font-black font-mono text-black dark:text-white">
                                    {systemKpis.profitFactor == null ? "—" : systemKpis.profitFactor.toFixed(2)}
                                </div>
                                <p className="text-[10px] font-bold text-zinc-500 mt-1">
                                    {isAr ? "إجمالي أرباح الصفقات ÷ إجمالي الخسائر" : "Gross Profits ÷ Gross Losses"}
                                </p>
                            </div>

                            {/* KPI 2: Win Rate */}
                            <div className="p-4 border-4 border-black dark:border-white bg-white dark:bg-zinc-950 shadow-[4px_4px_0px_#000] dark:shadow-[4px_4px_0px_#fff]">
                                <div className="flex items-center justify-between mb-2">
                                    <span className="text-xs font-black uppercase text-zinc-500">
                                        {isAr ? "نسبة النجاح (Win Rate)" : "Win Rate"}
                                    </span>
                                    <div className="w-7 h-7 border-2 border-black bg-emerald-400 flex items-center justify-center font-black text-black">
                                        <Target className="w-4 h-4" />
                                    </div>
                                </div>
                                <div className="text-2xl sm:text-3xl font-black font-mono text-emerald-600 dark:text-emerald-400">
                                    {systemKpis.winRate == null ? "—" : `${systemKpis.winRate.toFixed(1)}%`}
                                </div>
                                <p className="text-[10px] font-bold text-zinc-500 mt-1">
                                    {systemKpis.totalTrades === 0
                                        ? (isAr ? "لا توجد نتائج مغلقة موثقة في البيانات المتاحة" : "No verified closed outcomes in the available data")
                                        : (isAr ? `مبني على ${systemKpis.totalTrades.toLocaleString("en-US")} نتيجة مغلقة موثقة` : `Based on ${systemKpis.totalTrades} verified closed outcomes`)}
                                </p>
                            </div>

                            {/* KPI 3: Avg Holding Duration */}
                            <div className="p-4 border-4 border-black dark:border-white bg-white dark:bg-zinc-950 shadow-[4px_4px_0px_#000] dark:shadow-[4px_4px_0px_#fff]">
                                <div className="flex items-center justify-between mb-2">
                                    <span className="text-xs font-black uppercase text-zinc-500">
                                        {isAr ? "متوسط مدة الصفقة" : "Avg Holding Time"}
                                    </span>
                                    <div className="w-7 h-7 border-2 border-black bg-sky-400 flex items-center justify-center font-black text-black">
                                        <Clock className="w-4 h-4" />
                                    </div>
                                </div>
                                <div className="text-2xl sm:text-3xl font-black font-mono text-black dark:text-white">
                                    {systemKpis.avgHoldingDays == null ? "—" : <>{systemKpis.avgHoldingDays.toFixed(1)} <span className="text-sm">{isAr ? "يوماً" : "days"}</span></>}
                                </div>
                                <p className="text-[10px] font-bold text-zinc-500 mt-1">
                                    {isAr ? "أفق زمني استثماري (2 - 6 أسابيع)" : "Position horizon (2 - 6 weeks)"}
                                </p>
                            </div>

                            {/* KPI 4: Top Win */}
                            <div className="p-4 border-4 border-black dark:border-white bg-white dark:bg-zinc-950 shadow-[4px_4px_0px_#000] dark:shadow-[4px_4px_0px_#fff]">
                                <div className="flex items-center justify-between mb-2">
                                    <span className="text-xs font-black uppercase text-zinc-500">
                                        {isAr ? "أعلى صفقة رابحة" : "Top Win"}
                                    </span>
                                    <div className="w-7 h-7 border-2 border-black bg-rose-400 flex items-center justify-center font-black text-black">
                                        <Award className="w-4 h-4" />
                                    </div>
                                </div>
                                <div className="text-2xl sm:text-3xl font-black font-mono text-emerald-600 dark:text-emerald-400">
                                    {systemKpis.topWin == null ? "—" : `+${systemKpis.topWin.toFixed(1)}%`}
                                </div>
                                <p className="text-[10px] font-bold text-zinc-500 mt-1">
                                    {systemKpis.topSymbol
                                        ? (isAr ? `أعلى نتيجة موثقة لسهم ${systemKpis.topSymbol}` : `Highest verified outcome on ${systemKpis.topSymbol}`)
                                        : (isAr ? "لا توجد نتيجة رابحة موثقة" : "No verified profitable outcome")}
                                </p>
                            </div>
                        </div>
                        </details>
                    )}

                    {activeTab === "analytics" ? (
                <div className="space-y-6">
                    {/* Profit Calendar (Direct view, no sub-tabs) */}
                    {user ? (
                        <RecommendationCalendar
                            recommendations={recommendations}
                            loading={recsLoading}
                            refreshToken={calendarRefreshToken}
                            onSelectStock={handleStockClick}
                            isPro={isProView}
                        />
                    ) : (
                        <div className="border-4 border-black dark:border-white bg-[#FFE600] text-black p-8 text-center shadow-[4px_4px_0_0_#000]">
                            <ShieldCheck className="mx-auto mb-3 h-10 w-10 text-black" />
                            <h3 className="text-xl font-black">{isAr ? "تقويم الأرباح متاح للمشتركين فقط" : "Profit Calendar requires an account"}</h3>
                            <p className="mt-2 font-bold text-sm">{isAr ? "سجّل الدخول أو اشترك في Pro للوصول إلى تقويم الأرباح وسجل الصفقات والنتائج اليومية." : "Sign in or subscribe to Pro to access profit calendar and daily trade log."}</p>
                            <a href="/login" className="mt-5 inline-flex border-2 border-black bg-black px-6 py-2.5 font-black text-white hover:bg-zinc-800 transition">{isAr ? "تسجيل الدخول" : "Sign In"}</a>
                        </div>
                    )}
                </div>
            ) : (
                <>
            {/* Interactive Filters */}
            {limit === Infinity && (!isLandingPage || user) && (
                <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-2 sm:gap-4 p-3 sm:p-4 border-4 border-black dark:border-white bg-white dark:bg-zinc-950 text-black dark:text-white shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_rgba(255,255,255,1)]">
                    <div className="relative col-span-2 flex items-center md:col-span-1">
                        <Search className="absolute left-3 w-4 h-4 text-zinc-500" />
                        <input
                            type="text"
                            placeholder={translate("searchPlaceholder")}
                            value={searchTerm}
                            onChange={(e) => { setSearchTerm(e.target.value); setCurrentPage(1); }}
                            className="w-full h-11 pl-10 pr-4 border-2 border-black dark:border-white bg-zinc-50 dark:bg-zinc-900 text-black dark:text-white font-bold text-sm focus:outline-none focus:ring-0"
                        />
                    </div>
                    <div className="relative flex items-center">
                        <Filter className="absolute left-3 w-4 h-4 text-zinc-500" />
                        <select
                            value={selectedSector}
                            onChange={(e) => { setSelectedSector(e.target.value); setCurrentPage(1); }}
                            className="w-full h-11 pl-10 pr-8 border-2 border-black dark:border-white bg-zinc-50 dark:bg-zinc-900 text-black dark:text-white font-bold text-sm appearance-none focus:outline-none focus:ring-0"
                        >
                            <option value="">{translate("allSectors")}</option>
                            {sectors.map(sec => (
                                <option key={sec} value={sec}>{sec}</option>
                            ))}
                        </select>
                    </div>
                    <div className="relative flex items-center">
                        <Filter className="absolute left-3 w-4 h-4 text-zinc-500" />
                        <select
                            value={selectedSignal}
                            onChange={(e) => { setSelectedSignal(e.target.value); setCurrentPage(1); }}
                            className="w-full h-11 pl-10 pr-8 border-2 border-black dark:border-white bg-zinc-50 dark:bg-zinc-900 text-black dark:text-white font-bold text-sm appearance-none focus:outline-none focus:ring-0"
                        >
                            <option value="">{translate("allSignals")}</option>
                            <option value="BUY">{translate("buy")}</option>
                            <option value="SELL">{translate("sell")}</option>
                        </select>
                    </div>
                    <div className="relative flex items-center">
                        <Calendar className="absolute left-3 w-4 h-4 text-zinc-500" />
                        <select
                            value={timeRange}
                            onChange={(e) => { setTimeRange(e.target.value as any); setCurrentPage(1); }}
                            className="w-full h-11 pl-10 pr-8 border-2 border-black dark:border-white bg-zinc-50 dark:bg-zinc-900 text-black dark:text-white font-bold text-sm appearance-none focus:outline-none focus:ring-0"
                        >
                            <option value="all">{isAr ? "كل الأوقات" : "All Time"}</option>
                            <option value="7d">{isAr ? "آخر 7 أيام" : "Last 7 Days"}</option>
                            <option value="30d">{isAr ? "آخر 30 يوم" : "Last 30 Days"}</option>
                        </select>
                    </div>
                    <div className="relative flex items-center">
                        <Filter className="absolute left-3 w-4 h-4 text-zinc-500" />
                        <select
                            value={`${sortBy}:${sortOrder}`}
                            onChange={(e) => {
                                const [by, order] = e.target.value.split(":");
                                setSortBy(by);
                                setSortOrder(order as "asc" | "desc");
                                setCurrentPage(1);
                            }}
                            className="w-full h-11 pl-10 pr-8 border-2 border-black dark:border-white bg-zinc-50 dark:bg-zinc-900 text-black dark:text-white font-bold text-sm appearance-none focus:outline-none focus:ring-0"
                        >
                            <option value="precision:desc">{isAr ? "ترتيب: تقييم الذكاء (الأعلى)" : "Sort: AI Score (Highest)"}</option>
                            <option value="profit_loss_pct:desc">{isAr ? "ترتيب: العائد (الأعلى)" : "Sort: Return (Highest)"}</option>
                            <option value="profit_loss_pct:asc">{isAr ? "ترتيب: العائد (الأقل)" : "Sort: Return (Lowest)"}</option>
                            <option value="created_at:desc">{isAr ? "ترتيب: التاريخ (الأحدث)" : "Sort: Date (Newest)"}</option>
                            <option value="symbol:asc">{isAr ? "ترتيب: اسم السهم (أبجدي)" : "Sort: Symbol (A-Z)"}</option>
                        </select>
                    </div>
                    <button
                        onClick={() => { setShariaOnly(prev => !prev); setCurrentPage(1); }}
                        title={translate("shariaHint")}
                        className={`h-11 px-4 border-2 border-black dark:border-white font-black text-sm flex items-center justify-center gap-2 transition-all duration-100 shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:shadow-[2px_2px_0px_rgba(255,255,255,1)] active:translate-x-[2px] active:translate-y-[2px] active:shadow-none cursor-pointer ${
                            shariaOnly
                                ? "neobrutal-bg-green text-black"
                                : "bg-zinc-50 dark:bg-zinc-900 text-black dark:text-white hover:bg-zinc-100 dark:hover:bg-zinc-800"
                        }`}
                        aria-pressed={shariaOnly}
                    >
                        <ShieldCheck className="w-4 h-4 shrink-0" />
                        <span className="truncate">{translate("shariaOnly")}</span>
                    </button>
                </div>
            )}

            {/* Table wrapper */}
            <div className="border-4 border-black dark:border-white bg-white dark:bg-zinc-950 text-black dark:text-white shadow-[6px_6px_0px_rgba(0,0,0,1)] dark:shadow-[6px_6px_0px_rgba(255,255,255,1)] overflow-hidden">
                {recsLoading ? (
                    <div className="p-6 space-y-3">
                        {Array.from({ length: 8 }).map((_, i) => (
                            <div key={i} className="flex items-center gap-4 p-3 animate-pulse">
                                <div className="w-8 h-8 rounded-full bg-zinc-200 dark:bg-zinc-800" />
                                <div className="flex-1 space-y-2">
                                    <div className="h-4 w-24 bg-zinc-200 dark:bg-zinc-800 rounded" />
                                    <div className="h-3 w-40 bg-zinc-100 dark:bg-zinc-800/50 rounded" />
                                </div>
                                <div className="w-10 h-10 rounded-full bg-zinc-200 dark:bg-zinc-800" />
                                <div className="h-6 w-16 bg-zinc-200 dark:bg-zinc-800 rounded" />
                                <div className="w-10 h-10 rounded-full bg-zinc-200 dark:bg-zinc-800" />
                                <div className="w-10 h-10 rounded-full bg-zinc-200 dark:bg-zinc-800" />
                                <div className="w-10 h-10 rounded-full bg-zinc-200 dark:bg-zinc-800" />
                                <div className="w-10 h-10 rounded-full bg-zinc-200 dark:bg-zinc-800" />
                                <div className="h-6 w-20 bg-zinc-200 dark:bg-zinc-800 rounded" />
                                <div className="h-4 w-24 bg-zinc-200 dark:bg-zinc-800 rounded" />
                            </div>
                        ))}
                    </div>
                ) : displayRows.length === 0 ? (
                    <div className="flex flex-col items-center justify-center py-16 gap-4 text-zinc-400">
                        <div className="w-16 h-16 rounded-full bg-zinc-100 dark:bg-zinc-800 flex items-center justify-center">
                            <Search className="w-8 h-8 text-zinc-400" />
                        </div>
                        <p className="text-sm font-black uppercase tracking-widest">{translate("noResults")}</p>
                        {(searchTerm || selectedSector || selectedSignal || activeTab !== "active" || timeRange !== "all" || shariaOnly || sortBy !== "precision" || sortOrder !== "desc") && (
                            <button
                                onClick={() => {
                                    setSearchTerm("");
                                    setSelectedSector("");
                                    setSelectedSignal("");
                                    setActiveTab("active");
                                    setTimeRange("all");
                                    setShariaOnly(false);
                                    setSortBy("precision");
                                    setSortOrder("desc");
                                }}
                                className="text-xs font-bold text-indigo-400 hover:text-indigo-300 underline underline-offset-2"
                            >
                                {isAr ? "مسح الفلاتر" : "Clear Filters"}
                            </button>
                        )}
                    </div>
                ) : isLandingPage ? (
                    renderLandingCards()
                ) : (
                    <>
                        {/* Mobile Cards View (Dashboard) */}
                        <div className="md:hidden flex flex-col gap-3 px-2">
                            {displayRows.map((row, index) => {
                                const rankNum = limit !== Infinity ? index + 1 : (currentPage - 1) * itemsPerPage + index + 1;
                                const identityLocked = row.identity_locked === true;
                                const locked = row.locked === true || identityLocked;
                                const aiScoreNum = Number(((locked ? row.precision ?? 0 : row.precision) * 10).toFixed(0));
                                const cInfo = getCountryFlag(row.country, row.exchange);
                                const statusLower = row.status?.toLowerCase() || "open";
                                let rowBgClass = "";
                                if (locked) {
                                    rowBgClass = "bg-amber-500/5";
                                } else if (statusLower === "win") {
                                    rowBgClass = "bg-emerald-500/5 dark:bg-emerald-500/10 hover:bg-emerald-500/10 dark:hover:bg-emerald-500/20";
                                } else if (statusLower === "loss") {
                                    rowBgClass = "bg-rose-500/5 dark:bg-rose-500/10 hover:bg-rose-500/10 dark:hover:bg-rose-500/20";
                                } else {
                                    rowBgClass = "hover:bg-zinc-50 dark:hover:bg-zinc-900";
                                }
                                
                                return (
                                    <div
                                        key={row.id}
                                        onClick={(e) => {
                                            e.stopPropagation();
                                            if (locked) { handleLockedClick(e); return; }
                                            handleStockClick(row);
                                        }}
                                        className={`group cursor-pointer rounded-2xl border border-zinc-300 dark:border-zinc-700 transition-all duration-150 ${rowBgClass} p-3 space-y-2.5 sm:p-4 sm:space-y-3`}
                                    >
                                        <div className="flex items-center justify-between gap-2">
                                            <div className="flex min-w-0 items-center gap-2 sm:gap-3">
                                                <div className="w-8 h-8 border-2 border-black dark:border-white neobrutal-bg-yellow flex items-center justify-center font-black font-mono text-sm text-black">
                                                    {rankNum}
                                                </div>
                                                {locked ? (
                                                    <div className="w-8 h-8 border-2 border-dashed border-amber-500/60 flex items-center justify-center bg-amber-500/10">
                                                        <Lock className="w-4 h-4 text-amber-600 dark:text-amber-400" />
                                                    </div>
                                                ) : (
                                                    <StockLogo symbol={row.symbol} logoUrl={row.logo_url} size="md" />
                                                )}
                                                <div className="flex flex-col">
                                                    <div className="flex items-center gap-1.5">
                                                        {locked ? (
                                                    <span className="text-base font-black text-amber-600 dark:text-amber-400 select-none tracking-widest">••••••</span>
                                                        ) : (
                                                            <span className="text-base font-black text-indigo-600 dark:text-indigo-400">{row.symbol}</span>
                                                        )}
                                                        {!locked && isShariaCompliant(row.symbol) && (
                                                            <span className="inline-flex items-center gap-0.5 px-1.5 py-0.5 border border-black dark:border-white bg-emerald-400 text-black text-[8px] font-black uppercase tracking-wider shadow-[1px_1px_0px_rgba(0,0,0,1)] dark:shadow-[1px_1px_0px_rgba(255,255,255,1)]">
                                                                <ShieldCheck className="w-2.5 h-2.5" />
                                                                {translate("halal")}
                                                            </span>
                                                        )}
                                                    </div>
                                                    {locked ? (
                                                        <span className="text-[10px] text-zinc-500 dark:text-zinc-400 font-medium select-none">
                                                            {!user ? (isAr ? "اضغط وسجّل الدخول" : "Tap to sign in") : (isAr ? "متاح للبرو فوراً · اضغط للاشتراك" : "Instant with Pro · tap to subscribe")}
                                                        </span>
                                                    ) : (
                                                        <span className="text-[10px] text-zinc-500 dark:text-zinc-400 font-medium truncate max-w-[140px]" title={row.name}>
                                                            {row.name}
                                                        </span>
                                                    )}
                                                </div>
                                            </div>
                                            {renderCircularScore(aiScoreNum, "AI")}
                                        </div>
                                        <div className="flex items-center justify-between flex-wrap gap-3">
                                            <div className="flex min-w-0 flex-wrap items-center gap-2">
                                                {renderSignalBadge(row)}
                                        {locked ? (
                                                    identityLocked ? (
                                                        <span className={`inline-flex px-2 py-0.5 rounded text-[10px] font-black ${row.status === "loss" ? "text-rose-400 bg-rose-500/10" : "text-emerald-400 bg-emerald-500/10"}`}>
                                                            {row.status === "loss" ? (isAr ? "خسارة" : "LOSS") : (isAr ? "ربح" : "WIN")}
                                                        </span>
                                                    ) : getStatusBadge(row.status || "open", null)
                                                ) : (
                                                    getStatusBadge(row.status || "open", row.profit_loss_pct)
                                                )}
                                                {getVisibleReturnPct(row) != null && (
                                                    <span className={`inline-flex px-2 py-0.5 rounded text-[10px] font-black ${getVisibleReturnPct(row)! >= 0 ? "text-emerald-400 bg-emerald-500/10" : "text-rose-400 bg-rose-500/10"}`}>
                                                        {getVisibleReturnPct(row)! >= 0 ? "+" : ""}{getVisibleReturnPct(row)!.toFixed(1)}%
                                                        <span className="ms-1 font-medium">{isAr ? "منذ الإشارة" : "since signal"}</span>
                                                    </span>
                                                )}
                                                {renderHighReturnProBadge(row)}
                                            </div>
                                            <div className="flex items-center gap-1.5 text-xs font-black text-zinc-500 uppercase">
                                                <span className="text-lg leading-none">{cInfo.flag}</span>
                                                <span className="truncate max-w-[110px]">{row.sector || "N/A"}</span>
                                                {row.created_at && (
                                                    <span className="text-[10px] font-bold font-mono text-zinc-500 dark:text-zinc-400 normal-case ms-1" title={isAr ? "تاريخ الإصدار" : "Issue date"}>
                                                        {new Date(row.created_at).toLocaleDateString(isAr ? "ar-EG" : "en-GB", { day: "2-digit", month: "short", year: "numeric" })}
                                                    </span>
                                                )}
                                            </div>
                                        </div>

                                        {/* Financial Metric Grid on Mobile */}
                                        {!locked && (() => {
                                            const mobCurrency = getRowCurrencyLabel(row);
                                            return (
                                            <div className="grid grid-cols-2 gap-x-3 gap-y-2 rounded-xl border border-zinc-300 dark:border-zinc-700 bg-zinc-50 p-2.5 text-xs font-bold dark:bg-zinc-900/60">
                                                <div>
                                                    <span className="text-[10px] text-zinc-500 block">{isAr ? "سعر الدخول:" : "Entry Price:"}</span>
                                                    <span className="font-mono font-black text-black dark:text-white">
                                                        {row.entry_price != null ? `${fmtStockPrice(row.entry_price)} ${mobCurrency}` : (row.last_close != null ? `${fmtStockPrice(row.last_close)} ${mobCurrency}` : "—")}
                                                    </span>
                                                </div>
                                                <div>
                                                    <span className="text-[10px] text-zinc-500 block">{isAr ? "السعر الحالي:" : "Current Price:"}</span>
                                                    <span className="font-mono font-black text-black dark:text-white">
                                                        {row.current_price != null ? `${fmtStockPrice(row.current_price, row.entry_price)} ${mobCurrency}` : (row.last_close != null ? `${fmtStockPrice(row.last_close, row.entry_price)} ${mobCurrency}` : "—")}
                                                    </span>
                                                </div>
                                                <div>
                                                    <span className="text-[10px] text-emerald-600 dark:text-emerald-400 block">{isAr ? "المستهدف الفني:" : "Target 1:"}</span>
                                                    <span className="font-mono font-black text-emerald-600 dark:text-emerald-400">
                                                        {row.target_price != null ? `${fmtStockPrice(row.target_price, row.entry_price)} ${mobCurrency}` : "—"}
                                                    </span>
                                                </div>
                                                <div>
                                                    <span className="text-[10px] text-rose-500 block">{isAr ? "وقف الخسارة:" : "Stop Loss:"}</span>
                                                    <span className="font-mono font-black text-rose-500">
                                                        {row.stop_loss != null ? `${fmtStockPrice(row.stop_loss, row.entry_price)} ${mobCurrency}` : "—"}
                                                    </span>
                                                </div>
                                            </div>
                                            );
                                        })()}

                                        {(user || locked) && (
                                            <div className="flex items-center justify-between pt-3 border-t border-zinc-200 dark:border-zinc-800">
                                                {row.technical_score > 0 ? renderCircularScore(row.technical_score, "Tech") : <span className="text-xs text-zinc-500">—</span>}
                                                {row.fundamental_score > 0 ? renderCircularScore(row.fundamental_score, "Fund") : <span className="text-xs text-zinc-500">—</span>}
                                                {row.sentiment_score > 0 ? renderCircularScore(row.sentiment_score, "Sent") : <span className="text-xs text-zinc-500">—</span>}
                                                {row.safety_rate != null || (row.stop_loss && row.last_close) ? renderCircularScore(getLowRiskScore(row), "Risk") : <span className="text-xs text-zinc-500">—</span>}
                                            </div>
                                        )}
                                        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-zinc-200 pt-2 dark:border-zinc-800">
                                            <button type="button" onClick={(e) => {
                                                e.stopPropagation();
                                                if (locked) handleLockedClick(e);
                                                else handleStockClick(row);
                                            }} className="inline-flex min-h-[44px] items-center rounded-lg bg-zinc-900 px-3 text-xs font-bold text-white dark:bg-zinc-100 dark:text-zinc-900">
                                                {locked ? (isAr ? "فتح الصفقة" : "Unlock trade") : (isAr ? "تفاصيل الصفقة" : "Trade details")}
                                            </button>
                                            {!locked && <button type="button"
                                                onClick={(e) => {
                                                    e.stopPropagation();
                                                    setShareRow(row);
                                                }}
                                                className="inline-flex items-center justify-center min-h-[44px] px-3 gap-2 border-2 border-black dark:border-white bg-zinc-100 dark:bg-zinc-800 text-zinc-700 dark:text-zinc-300 hover:bg-teal-400 hover:text-black dark:hover:text-black transition-all cursor-pointer shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:shadow-[2px_2px_0px_rgba(255,255,255,1)] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none text-[10px] font-black uppercase tracking-wider"
                                            >
                                                <Share2 className="w-3.5 h-3.5" />
                                                {translate("shareTrade")}
                                            </button>}
                                        </div>
                                    </div>
                                );
                            })}
                        </div>

                        {/* Desktop Table View */}
                        <div className="hidden md:block overflow-x-auto w-full">
                            <table className="w-full min-w-[1250px] text-left border-collapse whitespace-nowrap lg:whitespace-normal">
                            <thead>
                                <tr className="text-xs font-black uppercase tracking-wider text-black dark:text-white select-none">
                                    <th 
                                        onClick={() => handleHeaderClick("precision")}
                                        className="bg-zinc-100 dark:bg-zinc-900 border-b-4 border-black dark:border-white px-4 py-4 w-12 text-center cursor-pointer hover:bg-zinc-200 dark:hover:bg-zinc-800 transition-colors select-none"
                                    >
                                        <div className="flex items-center justify-center gap-1">
                                            {translate("rank")}
                                            {renderSortIcon("precision")}
                                        </div>
                                    </th>
                                    <th 
                                        onClick={() => handleHeaderClick("symbol")}
                                        className="bg-zinc-100 dark:bg-zinc-900 border-b-4 border-black dark:border-white px-6 py-4 cursor-pointer hover:bg-zinc-200 dark:hover:bg-zinc-800 transition-colors select-none text-left"
                                    >
                                        <div className="flex items-center gap-1 justify-start">
                                            {translate("stockName")}
                                            {renderSortIcon("symbol")}
                                        </div>
                                    </th>
                                    <th className="hidden md:table-cell bg-zinc-100 dark:bg-zinc-900 border-b-4 border-black dark:border-white px-6 py-4 w-24 text-center">
                                        {translate("country")}
                                    </th>
                                    <th 
                                        onClick={() => handleHeaderClick("precision")}
                                        className="bg-zinc-100 dark:bg-zinc-900 border-b-4 border-black dark:border-white px-4 py-4 w-24 text-center cursor-pointer hover:bg-zinc-200 dark:hover:bg-zinc-800 transition-colors select-none"
                                    >
                                        <div className="flex items-center justify-center gap-1">
                                            {translate("aiScore")}
                                            {renderSortIcon("precision")}
                                        </div>
                                    </th>
                                    <th className="bg-zinc-100 dark:bg-zinc-900 border-b-4 border-black dark:border-white px-4 py-4 w-24 text-center">
                                        {translate("signal")}
                                    </th>

                                            <th 
                                                onClick={() => handleHeaderClick("technical_score")}
                                                className="hidden md:table-cell bg-zinc-100 dark:bg-zinc-900 border-b-4 border-black dark:border-white px-4 py-4 w-24 text-center cursor-pointer hover:bg-zinc-200 dark:hover:bg-zinc-800 transition-colors select-none"
                                            >
                                                <div className="flex items-center justify-center gap-1">
                                                    {translate("techScore")}
                                                    {renderSortIcon("technical_score")}
                                                </div>
                                            </th>
                                            <th 
                                                onClick={() => handleHeaderClick("fundamental_score")}
                                                className="hidden md:table-cell bg-zinc-100 dark:bg-zinc-900 border-b-4 border-black dark:border-white px-4 py-4 w-24 text-center cursor-pointer hover:bg-zinc-200 dark:hover:bg-zinc-800 transition-colors select-none"
                                            >
                                                <div className="flex items-center justify-center gap-1">
                                                    {translate("fundScore")}
                                                    {renderSortIcon("fundamental_score")}
                                                </div>
                                            </th>
                                            <th 
                                                onClick={() => handleHeaderClick("sentiment_score")}
                                                className="hidden md:table-cell bg-zinc-100 dark:bg-zinc-900 border-b-4 border-black dark:border-white px-4 py-4 w-24 text-center cursor-pointer hover:bg-zinc-200 dark:hover:bg-zinc-800 transition-colors select-none"
                                            >
                                                <div className="flex items-center justify-center gap-1">
                                                    {translate("sentScore")}
                                                    {renderSortIcon("sentiment_score")}
                                                </div>
                                            </th>

                                    <th className="hidden md:table-cell bg-zinc-100 dark:bg-zinc-900 border-b-4 border-black dark:border-white px-4 py-4 w-24 text-center">
                                        {translate("lowRisk")}
                                    </th>
                                    <th 
                                        onClick={() => handleHeaderClick("profit_loss_pct")}
                                        className="bg-zinc-100 dark:bg-zinc-900 border-b-4 border-black dark:border-white px-4 py-4 w-36 text-center cursor-pointer hover:bg-zinc-200 dark:hover:bg-zinc-800 transition-colors select-none"
                                    >
                                        <div className="flex items-center justify-center gap-1">
                                            <span>{isAr ? "التغير منذ التوصية" : "Since Rec."}</span>
                                            {renderSortIcon("profit_loss_pct")}
                                        </div>
                                    </th>
                                    <th 
                                        onClick={() => handleHeaderClick("profit_loss_pct")}
                                        className="bg-zinc-100 dark:bg-zinc-900 border-b-4 border-black dark:border-white px-4 py-4 w-28 text-center cursor-pointer hover:bg-zinc-200 dark:hover:bg-zinc-800 transition-colors select-none"
                                    >
                                        <div className="flex items-center justify-center gap-1">
                                            {isAr ? "الحالة" : "Status"}
                                            {renderSortIcon("profit_loss_pct")}
                                        </div>
                                    </th>
                                    <th 
                                        onClick={() => handleHeaderClick("created_at")}
                                        className="bg-zinc-100 dark:bg-zinc-900 border-b-4 border-black dark:border-white px-6 py-4 w-28 text-center cursor-pointer hover:bg-zinc-200 dark:hover:bg-zinc-800 transition-colors select-none"
                                    >
                                        <div className="flex items-center justify-center gap-1">
                                            {isAr ? "تاريخ الإصدار" : "Issued"}
                                            {renderSortIcon("created_at")}
                                        </div>
                                    </th>
                                    <th className="bg-zinc-100 dark:bg-zinc-900 border-b-4 border-black dark:border-white px-4 py-4 w-20 text-center select-none">
                                        {isAr ? "مشاركة" : "Share"}
                                    </th>
                                    <th 
                                        onClick={() => handleHeaderClick("sector")}
                                        className="hidden lg:table-cell bg-zinc-100 dark:bg-zinc-900 border-b-4 border-black dark:border-white px-6 py-4 text-left cursor-pointer hover:bg-zinc-200 dark:hover:bg-zinc-800 transition-colors select-none"
                                    >
                                        <div className="flex items-center justify-between gap-1">
                                            <span>{translate("sector")}</span>
                                            {renderSortIcon("sector")}
                                        </div>
                                    </th>
                                </tr>
                            </thead>
                            <tbody className="divide-y-2 divide-black dark:divide-white">
                                {displayRows.map((row, index) => {
                                    const cInfo = getCountryFlag(row.country, row.exchange);
                                    const rankNum = limit !== Infinity ? index + 1 : (currentPage - 1) * itemsPerPage + index + 1;
                                    if (row.locked === true || row.identity_locked === true) {
                                        const settledMasked = row.identity_locked === true;
                                        return (
                                            <tr
                                                key={row.id}
                                                onClick={handleLockedClick}
                                                className="group transition-all duration-150 text-sm cursor-pointer bg-amber-500/5 hover:bg-amber-500/10"
                                            >
                                                <td className="px-4 py-4 text-center font-black font-mono text-zinc-500">{rankNum}</td>
                                                <td className="px-6 py-4 font-black">
                                                    <div className="flex items-center gap-3">
                                                        <div className="w-8 h-8 border-2 border-dashed border-amber-500/60 flex items-center justify-center bg-amber-500/10">
                                                            <Lock className="w-3.5 h-3.5 text-amber-600 dark:text-amber-400" />
                                                        </div>
                                                        <div className="flex flex-col">
                                                            <div className="flex items-center gap-1.5">
                                                                <span className="text-base text-amber-600 dark:text-amber-400 select-none tracking-widest" title={isAr ? "اسم السهم مشفر — متاح للبرو" : "Stock name encrypted — unlock with Pro"}>
                                                                    {isAr ? "••••••" : "••••••"}
                                                                </span>
                                                                <span className="inline-flex items-center gap-0.5 px-1.5 py-0.5 border border-black dark:border-white bg-amber-300 text-black text-[8px] font-black uppercase tracking-wider shadow-[1px_1px_0px_rgba(0,0,0,1)] dark:shadow-[1px_1px_0px_rgba(255,255,255,1)]">
                                                                    <Lock className="w-2.5 h-2.5" />
                                                                    {isAr ? "برو" : "PRO"}
                                                                </span>
                                                            </div>
                                                            <span className="text-[10px] text-zinc-500 dark:text-zinc-400 font-medium select-none">
                                                                {!user ? (isAr ? "اسم السهم مشفر — اضغط لتسجيل الدخول" : "Stock encrypted — tap to sign in") : (isAr ? "اسم السهم مشفر — اضغط للاشتراك" : "Name encrypted — tap to subscribe")}
                                                            </span>
                                                        </div>
                                                    </div>
                                                </td>
                                                <td className="hidden md:table-cell px-6 py-4 text-center">
                                                    <span className="text-[10px] text-zinc-500 font-bold uppercase tracking-wider">{row.exchange === "EGX" ? "EG" : row.exchange}</span>
                                                </td>
                                                <td className="px-4 py-4 text-center">
                                                    {(() => {
                                                        const lockedScore = Number(((row.precision ?? 0) * 10).toFixed(0));
                                                        return lockedScore > 0 ? renderCircularScore(lockedScore, "AI") : <span className="text-xs font-black text-zinc-500">—</span>;
                                                    })()}
                                                </td>
                                                <td className="px-4 py-4 text-center">
                                                    {renderSignalBadge(row)}
                                                </td>
                                                <td className="hidden md:table-cell px-4 py-4 text-center">
                                                    {row.technical_score > 0 ? renderCircularScore(row.technical_score, "Tech") : <span className="text-zinc-500">—</span>}
                                                </td>
                                                <td className="hidden md:table-cell px-4 py-4 text-center">
                                                    {row.fundamental_score > 0 ? renderCircularScore(row.fundamental_score, "Fund") : <span className="text-zinc-500">—</span>}
                                                </td>
                                                <td className="hidden md:table-cell px-4 py-4 text-center">
                                                    {row.sentiment_score > 0 ? renderCircularScore(row.sentiment_score, "Sent") : <span className="text-zinc-500">—</span>}
                                                </td>
                                                <td className="hidden md:table-cell px-4 py-4 text-center">
                                                    {row.safety_rate != null ? renderCircularScore(getLowRiskScore(row), "Risk") : <span className="text-zinc-500">—</span>}
                                                </td>
                                                <td className="px-4 py-4 text-center">
                                                    <div className="flex flex-col items-center gap-1">
                                                        {getVisibleReturnPct(row) == null ? <span className="text-xs font-black text-zinc-500">—</span> : (
                                                            <span className={`inline-flex px-2 py-1 rounded text-xs font-black ${getVisibleReturnPct(row)! >= 0 ? "text-emerald-400 bg-emerald-500/10" : "text-rose-400 bg-rose-500/10"}`}>
                                                                {getVisibleReturnPct(row)! >= 0 ? "+" : ""}{getVisibleReturnPct(row)!.toFixed(2)}%
                                                            </span>
                                                        )}
                                                        {renderHighReturnProBadge(row)}
                                                    </div>
                                                </td>
                                                <td className="px-4 py-4 text-center">
                                                    {settledMasked ? <span className={`inline-flex px-2 py-0.5 rounded text-[10px] font-black ${row.status === "loss" ? "text-rose-400 bg-rose-500/10" : "text-emerald-400 bg-emerald-500/10"}`}>{row.status === "loss" ? (isAr ? "خسارة" : "LOSS") : (isAr ? "ربح" : "WIN")}</span> : getStatusBadge(row.status || "open", null)}
                                                </td>
                                                 <td className="px-4 py-4 text-center text-[11px] font-bold font-mono text-zinc-500 dark:text-zinc-400 whitespace-nowrap">
                                                     {row.created_at ? new Date(row.created_at).toLocaleDateString(isAr ? "ar-EG" : "en-GB", { day: "2-digit", month: "short", year: "numeric" }) : "—"}
                                                 </td>
                                                 <td className="px-4 py-4"></td>
                                                 <td className="hidden lg:table-cell px-6 py-4 text-xs font-black uppercase text-zinc-500">
                                                    {row.sector || "N/A"}
                                                </td>
                                            </tr>
                                        );
                                    }
                                    const aiScoreNum = Number((row.precision * 10).toFixed(0));

                                    const statusLower = row.status?.toLowerCase() || "open";
                                    let rowBgClass = "";
                                    if (statusLower === "win") {
                                        rowBgClass = "bg-emerald-500/5 dark:bg-emerald-500/10 hover:bg-emerald-500/10 dark:hover:bg-emerald-500/20";
                                    } else if (statusLower === "loss") {
                                        rowBgClass = "bg-rose-500/5 dark:bg-rose-500/10 hover:bg-rose-500/10 dark:hover:bg-rose-500/20";
                                    } else {
                                        rowBgClass = "hover:bg-zinc-50 dark:hover:bg-zinc-900";
                                    }

                                    return (
                                        <tr
                                            key={row.id}
                                            className={`group hover:scale-[1.005] transition-all duration-150 text-sm cursor-pointer ${rowBgClass}`}
                                            onClick={(e) => {
                                                if (!isLandingPage || user) {
                                                    e.stopPropagation();
                                                    handleStockClick(row);
                                                }
                                            }}
                                        >
                                            {/* Rank */}
                                            <td className="px-4 py-4 text-center font-black font-mono text-zinc-500">
                                                {rankNum}
                                            </td>

                                            {/* Company / Symbol */}
                                            <td className="px-6 py-4 font-black">
                                                <div className="flex items-center gap-3">
                                                    <StockLogo symbol={row.symbol} logoUrl={row.logo_url} size="md" />
                                                    <div className="flex flex-col">
                                                        <div className="flex items-center gap-1.5">
                                                            <span className="text-base text-indigo-600 dark:text-indigo-400 hover:underline">{row.symbol}</span>
                                                            {isShariaCompliant(row.symbol) && (
                                                                <span
                                                                    className="inline-flex items-center gap-0.5 px-1.5 py-0.5 border border-black dark:border-white bg-emerald-400 text-black text-[8px] font-black uppercase tracking-wider shadow-[1px_1px_0px_rgba(0,0,0,1)] dark:shadow-[1px_1px_0px_rgba(255,255,255,1)]"
                                                                    title={translate("shariaHint")}
                                                                >
                                                                    <ShieldCheck className="w-2.5 h-2.5" />
                                                                    {translate("halal")}
                                                                </span>
                                                            )}
                                                        </div>
                                                        <span className="text-[10px] text-zinc-500 dark:text-zinc-400 font-medium truncate max-w-[120px] md:max-w-[220px]" title={row.name}>
                                                            {row.name}
                                                        </span>
                                                    </div>
                                                </div>
                                            </td>

                                            {/* Country */}
                                            <td className="hidden md:table-cell px-6 py-4 text-center">
                                                <div className="flex items-center justify-center gap-1.5" title={cInfo.name}>
                                                    <span className="text-lg leading-none">{cInfo.flag}</span>
                                                    <span className="text-[10px] text-zinc-500 font-bold uppercase tracking-wider">{row.exchange}</span>
                                                </div>
                                            </td>

                                            {/* AI Score */}
                                            <td className="px-4 py-4 text-center">
                                                {renderCircularScore(aiScoreNum, "AI")}
                                            </td>

                                            {/* Signal Type */}
                                            <td className="px-4 py-4 text-center">
                                                {row.status?.toLowerCase() === "win" || row.status?.toLowerCase() === "loss" ? (
                                                    <span className="inline-flex items-center gap-1.5 px-3 py-1 border-2 border-black dark:border-white font-black text-xs bg-zinc-100 dark:bg-zinc-800 text-zinc-800 dark:text-zinc-200 shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:shadow-[2px_2px_0px_rgba(255,255,255,1)]">
                                                        <Minus className="w-3.5 h-3.5 shrink-0" />
                                                        {translate("exit")}
                                                    </span>
                                                ) : row.signal.toUpperCase() === "BUY" ? (
                                                    <span className="inline-flex items-center gap-1.5 px-3 py-1 border-2 border-black font-black text-xs bg-emerald-100 text-emerald-800 shadow-[2px_2px_0px_rgba(0,0,0,1)]">
                                                        <TrendingUp className="w-3.5 h-3.5 shrink-0" />
                                                        {translate("buy")}
                                                    </span>
                                                ) : (
                                                    <span className="inline-flex items-center gap-1.5 px-3 py-1 border-2 border-black font-black text-xs bg-rose-100 text-rose-800 shadow-[2px_2px_0px_rgba(0,0,0,1)]">
                                                        <TrendingDown className="w-3.5 h-3.5 shrink-0" />
                                                        {translate("sell")}
                                                    </span>
                                                )}
                                            </td>

                                            {/* Technical, Fundamental, Sentiment (Registered only) */}
                                            {user && (
                                                <>
                                                    <td className="hidden md:table-cell px-4 py-4 text-center">
                                                        {renderCircularScore(row.technical_score || 5, "Tech")}
                                                    </td>
                                                    <td className="hidden md:table-cell px-4 py-4 text-center">
                                                        {renderCircularScore(row.fundamental_score || 5, "Fund")}
                                                    </td>
                                                    <td className="hidden md:table-cell px-4 py-4 text-center">
                                                        {renderCircularScore(row.sentiment_score || 5, "Sent")}
                                                    </td>
                                                </>
                                            )}

                                            {/* Low Risk */}
                                            <td className="hidden md:table-cell px-4 py-4 text-center">
                                                {renderCircularScore(getLowRiskScore(row), "Risk")}
                                            </td>

                                            {/* Return since recommendation; the percentage reveals no ticker or raw price. */}
                                            <td className="px-4 py-4 text-center">
                                                {getVisibleReturnPct(row) == null ? <span className="text-xs font-black text-zinc-500">—</span> : (
                                                    <span className={`inline-flex px-2 py-1 rounded text-xs font-black ${getVisibleReturnPct(row)! >= 0 ? "text-emerald-400 bg-emerald-500/10" : "text-rose-400 bg-rose-500/10"}`}>
                                                        {getVisibleReturnPct(row)! >= 0 ? "+" : ""}{getVisibleReturnPct(row)!.toFixed(2)}%
                                                    </span>
                                                )}
                                            </td>

                                            {/* Status */}
                                            <td className="px-4 py-4 text-center">
                                                {getStatusBadge(row.status || "open", row.profit_loss_pct)}
                                            </td>

                                            {/* Issue date */}
                                            <td className="px-4 py-4 text-center text-[11px] font-bold font-mono text-zinc-500 dark:text-zinc-400 whitespace-nowrap">
                                                {row.created_at ? new Date(row.created_at).toLocaleDateString(isAr ? "ar-EG" : "en-GB", { day: "2-digit", month: "short", year: "numeric" }) : "—"}
                                            </td>

                                            {/* Share Action */}
                                            <td className="px-4 py-4 text-center">
                                                <button
                                                    onClick={(e) => {
                                                        e.stopPropagation();
                                                        setShareRow(row);
                                                    }}
                                                    className="inline-flex items-center justify-center w-8 h-8 border-2 border-black dark:border-white bg-white dark:bg-zinc-900 text-zinc-700 dark:text-zinc-300 hover:bg-teal-400 hover:text-black dark:hover:text-black transition-all cursor-pointer shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:shadow-[2px_2px_0px_rgba(255,255,255,1)] hover:-translate-x-[1px] hover:-translate-y-[1px] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none duration-150"
                                                    title={translate("shareTrade")}
                                                 >
                                                     <Share2 className="w-4 h-4" />
                                                 </button>
                                             </td>

                                            {/* Sector */}
                                            <td className="hidden lg:table-cell px-6 py-4 text-xs font-black uppercase text-zinc-500">
                                                {row.sector || "N/A"}
                                            </td>
                                        </tr>
                                    );
                                })}
                            </tbody>
                        </table>
                    </div>
                    </>
                )}
            </div>

            {/* Pagination */}
            {limit === Infinity && (!isLandingPage || user) && processedRows.length > itemsPerPage && (
                <div className="flex items-center justify-between p-4 border-4 border-black dark:border-white bg-white dark:bg-zinc-950 shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_rgba(255,255,255,1)] text-black dark:text-white font-bold text-xs">
                    <span>
                        {translate("pageInfo")
                            .replace("{page}", currentPage.toString())
                            .replace("{pages}", totalPages.toString())}
                    </span>
                    <div className="flex items-center gap-2">
                        <button
                            onClick={() => setCurrentPage(prev => Math.max(prev - 1, 1))}
                            disabled={currentPage === 1}
                            className="w-10 h-10 border-2 border-black dark:border-white flex items-center justify-center bg-white dark:bg-zinc-900 text-black dark:text-white hover:bg-zinc-100 dark:hover:bg-zinc-800 disabled:opacity-50 shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:shadow-[2px_2px_0px_rgba(255,255,255,1)] active:translate-x-[2px] active:translate-y-[2px] active:shadow-none transition-all duration-100"
                        >
                            {isAr ? <ChevronRight className="w-4 h-4" /> : <ChevronLeft className="w-4 h-4" />}
                        </button>
                        <button
                            onClick={() => setCurrentPage(prev => Math.min(prev + 1, totalPages))}
                            disabled={currentPage === totalPages}
                            className="w-10 h-10 border-2 border-black dark:border-white flex items-center justify-center bg-white dark:bg-zinc-900 text-black dark:text-white hover:bg-zinc-100 dark:hover:bg-zinc-800 disabled:opacity-50 shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:shadow-[2px_2px_0px_rgba(255,255,255,1)] active:translate-x-[2px] active:translate-y-[2px] active:shadow-none transition-all duration-100"
                        >
                            {isAr ? <ChevronLeft className="w-4 h-4" /> : <ChevronRight className="w-4 h-4" />}
                        </button>
                    </div>
                </div>
            )}
            </>
            )}
                </div>
            )}
        </div>
    );
}

export default function RecommendationsTable(props: RecommendationsTableProps) {
    return <Suspense fallback={null}><RecommendationsTableContent {...props} /></Suspense>;
}
