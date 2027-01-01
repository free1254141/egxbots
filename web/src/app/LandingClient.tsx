"use client";

import { ANDROID_APK_URL } from "@/lib/android-download";
import { trackApkDownload } from "@/lib/apk-download-track";
import Link from "next/link";
import Image from "next/image";
import { useAuth } from "@/contexts/AuthContext";
import { useLanguage } from "@/contexts/LanguageContext";
import { useMarket } from "@/contexts/MarketContext";
import { useChat } from "@/contexts/ChatContext";
import { hfPublicFetch } from "@/lib/hf-browser-client";
import { landingScannerCopy } from "@/lib/landing-scanner-copy";
import {
    Brain,
    Zap,
    ArrowRight,
    Smartphone,
    Activity,
    Shield,
    Sparkles,
    Gem,
    Scale,
    GitGraph,
    Search,
    Loader2,
    ArrowUpRight,
    ArrowDownRight,
    DollarSign,
    Landmark,
    Layers,
    AlertTriangle,
    MessageSquare,
    Camera,
    CheckCircle2,
} from "lucide-react";
import { useState, useEffect } from "react";
import { similarityHighlights } from "@/lib/historical-similarity";
import { trackEvent } from "@/lib/gtm";
import { toDisplayAmount } from "@/lib/saudi-pricing";
import RecommendationsTable from "@/components/RecommendationsTable";
import ManualMediumFollowups from "@/components/ManualMediumFollowups";
import LandingMarketLinks from "@/components/seo/LandingMarketLinks";

const STATS = [
    { value: "279+", labelEn: "EGX Symbols", labelAr: "سهم مصري", colorClass: "neobrutal-bg-yellow" },
    { value: "AI", labelEn: "ML Models", labelAr: "نماذج ذكاء", colorClass: "neobrutal-bg-green" },
    { value: "24/7", labelEn: "Bot Monitoring", labelAr: "مراقبة البوت", colorClass: "neobrutal-bg-pink" },
    { value: "Daily", labelEn: "Market Scans", labelAr: "مسح يومي", colorClass: "neobrutal-bg-cyan" },
];

const AI_SCORE_STEPS = [
    { score: 1, labelEn: "Strong Sell", labelAr: "بيع قوي", bg: "bg-red-500", height: "h-20" },
    { score: 2, labelEn: "Sell", labelAr: "بيع", bg: "bg-red-400", height: "h-24" },
    { score: 3, labelEn: "Sell", labelAr: "بيع", bg: "bg-orange-500", height: "h-28" },
    { score: 4, labelEn: "Hold", labelAr: "احتفاظ", bg: "bg-orange-400", height: "h-32" },
    { score: 5, labelEn: "Hold", labelAr: "احتفاظ", bg: "bg-amber-400", height: "h-36" },
    { score: 6, labelEn: "Hold", labelAr: "احتفاظ", bg: "bg-yellow-400", height: "h-40" },
    { score: 7, labelEn: "Buy", labelAr: "شراء", bg: "bg-lime-400", height: "h-44" },
    { score: 8, labelEn: "Buy", labelAr: "شراء", bg: "bg-green-400", height: "h-48" },
    { score: 9, labelEn: "Buy", labelAr: "شراء", bg: "bg-emerald-400", height: "h-52" },
    { score: 10, labelEn: "Strong Buy", labelAr: "شراء قوي", bg: "bg-emerald-500", height: "h-56" },
];

// Published similarity symbols already carry the .EGX suffix (e.g. GGRN.EGX);
// normalize so the landing never renders a doubled GGRN.EGX.EGX.
const egxSymbolLabel = (symbol: string) => `${symbol.replace(/(\.EGX)+$/i, "")}.EGX`;

// Profit factor is undefined/infinite with wins and no losses; the API
// reports 0 there, which must not render as a real 0.00.
const profitFactorLabel = (stock: any) =>
    stock.losses === 0 && stock.wins > 0
        ? "∞"
        : stock.profitFactor > 0
            ? stock.profitFactor.toFixed(2)
            : "—";

const BARS_ALPHA = [
    { label: "AI 1", val: -33.28, color: "bg-rose-500", isPos: false, heightPct: 94 },
    { label: "AI 2-3", val: -13.79, color: "bg-rose-400", isPos: false, heightPct: 39 },
    { label: "Benchmark", val: 0.0, color: "bg-zinc-400", isPos: true, heightPct: 2 },
    { label: "AI 7-9", val: 5.54, color: "bg-emerald-400", isPos: true, heightPct: 16 },
    { label: "AI 10", val: 21.05, color: "bg-emerald-600", isPos: true, heightPct: 60 },
];

export default function LandingClient() {
    const { user, signInWithGoogle } = useAuth();
    const { language } = useLanguage();
    const { market, isSaudi, isQatar, isUae, isGccChatOnly, currencyLabel } = useMarket();
    const brandName = isSaudi ? "TASI BOTS" : isQatar ? "QSE BOTS" : isUae ? "UAE BOTS" : "EGX BOTS";
    const gccMarketAr = isQatar ? "بورصة قطر (QSE)" : "أسواق الإمارات (دبي DFM وأبوظبي ADX)";
    const gccMarketEn = isQatar ? "Qatar Stock Exchange (QSE)" : "UAE markets (Dubai DFM & Abu Dhabi ADX)";
    const { setIsOpen } = useChat();
    const isAr = language === "ar";
    const stats = isSaudi
        ? [
            { value: "260+", labelEn: "TASI Symbols", labelAr: "سهم سعودي", colorClass: "neobrutal-bg-yellow" },
            ...STATS.slice(1),
        ]
        : isQatar
            ? [
                { value: "QSE", labelEn: "Qatar Exchange", labelAr: "بورصة قطر", colorClass: "neobrutal-bg-yellow" },
                STATS[1], STATS[2],
                { value: "Daily", labelEn: "Disclosure Summaries", labelAr: "إفصاحات يومية", colorClass: "neobrutal-bg-cyan" },
            ]
            : isUae
                ? [
                    { value: "DFM", labelEn: "Dubai & Abu Dhabi", labelAr: "دبي وأبوظبي", colorClass: "neobrutal-bg-yellow" },
                    STATS[1], STATS[2],
                    { value: "Daily", labelEn: "Disclosure Summaries", labelAr: "إفصاحات يومية", colorClass: "neobrutal-bg-cyan" },
                ]
                : STATS;

    const [similarityScans, setSimilarityScans] = useState<any[]>([]);
    const [similarityLoading, setSimilarityLoading] = useState(true);
    const [similarityUpdatedAt, setSimilarityUpdatedAt] = useState<string | null>(null);
    const [selectedSimStock, setSelectedSimStock] = useState<any>(null);
    const [simChartData, setSimChartData] = useState<any[]>([]);
    const simSpan = Math.max(1, simChartData.length - 1);
    const simOrigin = 900 / simSpan;
    const simExtent = Math.max(5, ...simChartData.flatMap(row =>
        Object.keys(row).filter(key => /^(M[0-9]+|Target|Avg)$/.test(key)).map(key => Math.abs(row[key]))));
    const simY = (value: number) => 128 - value * 120 / simExtent;
    const [recentNews, setRecentNews] = useState<any[]>([]);
    const [gccDisclosures, setGccDisclosures] = useState<any[]>([]);
    const [gccDisclosuresLoading, setGccDisclosuresLoading] = useState(true);
    const [newsLoading, setNewsLoading] = useState(true);
    const [marketData, setMarketData] = useState<any>(null);
    const [marketLoading, setMarketLoading] = useState(true);
    const [proof, setProof] = useState<{ recommendations: number | null; closed: number | null; win_rate: number | null }>({
        recommendations: null,
        closed: null,
        win_rate: null,
    });
    const [showStickyCta, setShowStickyCta] = useState(false);
    const [googleLoading, setGoogleLoading] = useState(false);
    const [googleError, setGoogleError] = useState<string | null>(null);
    const [planConfig, setPlanConfig] = useState<any>(null);
    const scannerCopy = landingScannerCopy(isAr, planConfig?.limits?.free?.signal_delay_days);

    const handleGoogleSignup = async () => {
        if (googleLoading) return;
        setGoogleError(null);
        setGoogleLoading(true);
        trackEvent("hero_cta_click", { variant: "google", signed_in: false });
        try {
            const res = await signInWithGoogle();
            // A successful call redirects to Google; only failures come back.
            if (res?.error) {
                setGoogleError(isAr ? "تعذّر بدء التسجيل بجوجل. جرّب تاني." : "Could not start Google sign-up. Please retry.");
                setGoogleLoading(false);
            }
        } catch {
            setGoogleError(isAr ? "تعذّر بدء التسجيل بجوجل. جرّب تاني." : "Could not start Google sign-up. Please retry.");
            setGoogleLoading(false);
        }
    };

    const fetchLandingCachedJson = async (key: string, url: string, ttlMs = 60 * 60 * 1000) => {
        const storageKey = `egxbots_landing_widgets_v2:${market}:${key}`;
        if (typeof window !== "undefined") {
            try {
                const raw = window.sessionStorage.getItem(storageKey);
                if (raw) {
                    const parsed = JSON.parse(raw) as { ts: number; data: any };
                    if (parsed?.ts && Date.now() - parsed.ts < ttlMs && parsed.data) {
                        return parsed.data;
                    }
                }
            } catch {
                // ignore storage errors
            }
        }
        const res = await hfPublicFetch(url, undefined, { cacheTtlMs: 300_000 });
        const data = await res.json();
        if (typeof window !== "undefined" && res.ok && data) {
            try {
                window.sessionStorage.setItem(storageKey, JSON.stringify({ ts: Date.now(), data }));
            } catch {
                // ignore quota errors
            }
        }
        return data;
    };

    useEffect(() => {
        setNewsLoading(true);
        fetchLandingCachedJson(`news_3_${market}`, `/api/scan/news?limit=3&market=${market}`)
            .then(data => {
                if (data?.data) {
                    setRecentNews(data.data);
                }
            })
            .catch(err => console.error("Error fetching homepage news:", err))
            .finally(() => setNewsLoading(false));
    }, [market]);

    // Qatar/UAE are chat + disclosures markets (no scanner/signals): the
    // ranking section shows their latest real disclosures instead.
    useEffect(() => {
        if (!isGccChatOnly) return;
        let cancelled = false;
        setGccDisclosuresLoading(true);
        fetchLandingCachedJson(`disclosures_3_${market}`, `/api/disclosures?limit=3&market=${market}`, 30 * 60 * 1000)
            .then(data => {
                if (!cancelled && Array.isArray(data?.data)) setGccDisclosures(data.data.slice(0, 3));
            })
            .catch(err => console.error("Error fetching homepage disclosures:", err))
            .finally(() => { if (!cancelled) setGccDisclosuresLoading(false); });
        return () => { cancelled = true; };
    }, [isGccChatOnly, market]);

    useEffect(() => {
        if (isSaudi || isGccChatOnly) return;
        let cancelled = false;
        setSimilarityLoading(true);
        setSimilarityScans([]);
        setSelectedSimStock(null);
        setSimChartData([]);
        setSimilarityUpdatedAt(null);
        fetchLandingCachedJson("similarity_v3_6", "/api/scan/similarity/published?limit=6&method=3", 5 * 60 * 1000)
            .then(data => {
                if (cancelled || !Array.isArray(data?.scans)) return;
                const published = similarityHighlights(data.scans, 6).filter((scan: any) =>
                    typeof scan?.symbol === "string" && scan.symbol.trim() && scan.stats,
                );
                if (published.length > 0) {
                    const mapped = published.map((s: any) => ({
                        symbol: s.symbol,
                        name: s.symbol,
                        similarity: s.stats?.win_rate ? Math.round(s.stats.win_rate * 100) : 0,
                        winRate: s.stats?.win_rate || 0,
                        avgReturn: s.stats?.average_return || 0,
                        totalMatches: s.stats?.total_matches || 0,
                        wins: s.stats?.wins || 0,
                        losses: s.stats?.losses || 0,
                        profitFactor: s.stats?.profit_factor || 0,
                        net: s.stats.net_average_return,
                        forwardDays: data.forward_days || 20,
                        scan: s,
                    }));
                    setSimilarityScans(mapped);
                    setSelectedSimStock(mapped[0]);
                    setSimilarityUpdatedAt(data.updated_at);
                    if (mapped[0]?.scan) {
                        const chartData = transformSimChart(mapped[0].scan, mapped[0].forwardDays);
                        setSimChartData(chartData);
                    }
                }
            })
            .catch(() => {})
            .finally(() => { if (!cancelled) setSimilarityLoading(false); });
        return () => { cancelled = true; };
    }, [isSaudi, isGccChatOnly]);

    const getMarketStats = (points: any[]) => {
        if (!points || points.length < 2) return { last: 0, change: 0, changePct: 0 };
        const sorted = [...points].sort((a, b) => a.date.localeCompare(b.date));
        const last = sorted[sorted.length - 1].close;
        const prev = sorted[sorted.length - 2].close;
        const change = last - prev;
        const changePct = (change / prev) * 100;
        return { last, change, changePct };
    };

    useEffect(() => {
        if (isGccChatOnly) { setMarketLoading(false); return; }
        let cancelled = false;
        setMarketLoading(true);
        setMarketData(null);
        fetchLandingCachedJson(`market_status_${market}`, `/api/market/status?market=${market}`)
            .then(data => {
                if (!cancelled) {
                    setMarketData(data);
                    setMarketLoading(false);
                }
            })
            .catch(err => {
                console.error("Error fetching homepage market data:", err);
                if (!cancelled) setMarketLoading(false);
            });
        return () => { cancelled = true; };
    }, [market, isGccChatOnly]);

    // Aggregate proof numbers (picks / closed / win rate / users). Served from
    // the Edge CDN and cached for 1h in sessionStorage.
    useEffect(() => {
        if (isGccChatOnly) return;
        let cancelled = false;
        fetchLandingCachedJson(`market_proof_${market}`, `/api/market/proof?market=${market}`)
            .then(data => {
                if (!cancelled && data && typeof data === "object") setProof(data);
            })
            .catch(() => {});
        return () => { cancelled = true; };
    }, [market, isGccChatOnly]);

    // Pricing teaser data. Served by the CDN-cached public config and cached in sessionStorage.
    useEffect(() => {
        fetchLandingCachedJson("payment_public_config", "/api/payment/public-config")
            .then(data => {
                if (data && Array.isArray(data.plans)) setPlanConfig(data);
            })
            .catch(() => {});
    }, []);

    // Mobile sticky CTA: appears once the hero is scrolled past.
    useEffect(() => {
        const onScroll = () => setShowStickyCta(window.scrollY > 700);
        onScroll();
        window.addEventListener("scroll", onScroll, { passive: true });
        return () => window.removeEventListener("scroll", onScroll);
    }, []);

    const transformSimChart = (scan: any, forwardDays: number) => {
        if (!scan?.matches) return [];
        const daysMap: Record<number, any> = {};
        for (let d = -9; d <= forwardDays; d++) {
            daysMap[d] = { day: d, dayLabel: d <= 0 ? `T${d}` : `T+${d}` };
        }
        if (scan.target_path) {
            scan.target_path.forEach((p: any, idx: number) => {
                const day = idx - 9;
                if (daysMap[day]) daysMap[day]["Target"] = p.rel_change * 100;
            });
        }
        scan.matches.forEach((m: any, mi: number) => {
            const key = `M${mi + 1}`;
            if (m.before_path) {
                m.before_path.forEach((p: any, idx: number) => {
                    const day = idx - 9;
                    if (daysMap[day]) daysMap[day][key] = p.rel_change * 100;
                });
            }
            if (m.forward_path) {
                m.forward_path.forEach((p: any) => {
                    if (daysMap[p.day]) daysMap[p.day][key] = p.return * 100;
                });
            }
        });
        for (let d = -9; d <= forwardDays; d++) {
            let sum = 0; let cnt = 0;
            scan.matches.forEach((_m: any, mi: number) => {
                const key = `M${mi + 1}`;
                if (daysMap[d][key] !== undefined) { sum += daysMap[d][key]; cnt++; }
            });
            if (cnt > 0) daysMap[d]["Avg"] = sum / cnt;
        }
        return Object.values(daysMap).sort((a: any, b: any) => a.day - b.day);
    };

    // Three Pro durations only — the lifetime option stays on the pricing page
    // so this section stays short. Prices come from the public config.
    const PRO_PLAN_META: Record<string, { labelAr: string; labelEn: string; periodAr: string; periodEn: string }> = {
        pro: { labelAr: "شهري", labelEn: "Monthly", periodAr: "كل شهر", periodEn: "per month" },
        pro_6m: { labelAr: "6 أشهر", labelEn: "6 months", periodAr: "كل 6 أشهر", periodEn: "every 6 months" },
        pro_1y: { labelAr: "سنوي", labelEn: "Yearly", periodAr: "كل سنة", periodEn: "per year" },
    };
    const pricingPlans = planConfig?.enabled
        ? ["pro", "pro_6m", "pro_1y"]
            .map((id) => {
                const plan = (planConfig.plans || []).find((p: any) => p?.id === id);
                if (!plan) return null;
                const meta = PRO_PLAN_META[id];
                const rawEgp = Number(plan.amount_egp || 0);
                const displayAmt = toDisplayAmount(rawEgp, market);
                return {
                    id,
                    label: isAr ? meta.labelAr : meta.labelEn,
                    period: isAr ? meta.periodAr : meta.periodEn,
                    price: displayAmt.toLocaleString("en-US"),
                    badge: plan.discount?.active ? (isAr ? "عرض المؤسسين" : "Founders offer") : null,
                };
            })
            .filter(Boolean) as Array<{ id: string; label: string; period: string; price: string; badge: string | null }>
        : [];

    const steps = [
        {
            n: 1,
            title: isAr ? "نحدّث بيانات السوق بعد الإغلاق" : "Data Refresh After the Close",
            desc: isGccChatOnly
                ? (isAr
                    ? `نجمع إفصاحات شركات ${gccMarketAr} وأخبارها ونلخصها بالذكاء الاصطناعي مع تحديث المؤشرات الفنية اليومية.`
                    : `We collect ${gccMarketEn} company disclosures and news, summarize them with AI, and refresh daily technical indicators.`)
                : isSaudi
                ? (isAr
                    ? "بعد إغلاق جلسة السوق السعودي (تداول تاسي) نسحب أسعار الإغلاق والأحجام ونعيد حساب المؤشرات الفنية لكل الأسهم."
                    : "After the Saudi TASI session closes we pull closing prices and volumes, then recalculate technical indicators for every stock.")
                : (isAr
                    ? "بعد إغلاق جلسة البورصة المصرية نسحب أسعار الإغلاق والأحجام ونعيد حساب المؤشرات الفنية لكل الأسهم."
                    : "After the EGX session closes we pull closing prices and volumes, then recalculate technical indicators for every stock."),
            colorClass: "neobrutal-bg-yellow",
        },
        {
            n: 2,
            title: isGccChatOnly ? (isAr ? "اسأل الشات عن أي سهم" : "Ask the Chat About Any Stock") : (isAr ? "النماذج ترتّب الفرص" : "Models Rank the Opportunities"),
            desc: isGccChatOnly
                ? (isAr
                    ? `شات تحليلي يرد على أسئلتك عن أسهم ${gccMarketAr}: الدعم والمقاومة، المؤشرات الفنية، وملخص آخر الإفصاحات.`
                    : `An analytical chat answers your ${gccMarketEn} stock questions: support and resistance, technical indicators, and the latest disclosure summaries.`)
                : isSaudi
                ? (isAr
                    ? "نماذج تعلّم آلي مدرَّبة على بيانات السوق السعودي (KING_TASI و TADAWUL) تمنح كل سهم تقييماً من 1 إلى 10، وتحدد مستويات الدخول والهدف ووقف الخسارة."
                    : "Machine-learning models trained on Saudi TASI data score every stock from 1 to 10 and set entry, target and stop levels.")
                : (isAr
                    ? "نماذج تعلّم آلي مدرَّبة على بيانات السوق المصري تمنح كل سهم تقييماً من 1 إلى 10، وتحدد مستويات الدخول والهدف ووقف الخسارة."
                    : "Machine-learning models trained on Egyptian market data score every stock from 1 to 10 and set entry, target and stop levels."),
            colorClass: "neobrutal-bg-pink",
        },
        {
            n: 3,
            title: isGccChatOnly ? (isAr ? "الإفصاحات ملخصة أول بأول" : "Disclosures, Summarized") : (isAr ? "شوف التوصية حسب باقتك" : "See It on Your Plan"),
            desc: isGccChatOnly
                ? (isAr
                    ? `أحدث إفصاحات ${gccMarketAr} ملخصة بالذكاء الاصطناعي مع اتجاه الخبر، بدل قراءة الإعلانات الطويلة بنفسك.`
                    : `The latest ${gccMarketEn} disclosures summarized by AI with sentiment, instead of reading long announcements yourself.`)
                : isAr
                ? "توصيات اليوم تظهر لمشتركي Pro فوراً، وللباقة المجانية بعد 15 يوماً — مع فحص السعر العادل والتوافق الشرعي لكل سهم."
                : "Today's picks appear for Pro immediately and for free accounts after 15 days, with fair-value and Sharia checks beside each one.",
            colorClass: "neobrutal-bg-green",
        },
        {
            n: 4,
            title: isGccChatOnly ? (isAr ? "تابع سوقك من مكان واحد" : "Follow Your Market in One Place") : (isAr ? "تابع النتيجة لحد الإغلاق" : "Track the Outcome"),
            desc: isGccChatOnly
                ? (isAr
                    ? `أخبار وإفصاحات ${gccMarketAr} والذهب والفضة في مكان واحد، واسأل الشات عن أي تحديث.`
                    : `${gccMarketEn} news and disclosures plus gold and silver in one place — ask the chat about any update.`)
                : isAr
                ? "كل توصية تُقيَّم تلقائياً عند الوصول للهدف أو وقف الخسارة وتُسجَّل في سجل النتائج، والتنبيهات توصلك على تليجرام."
                : "Each pick is evaluated automatically when it reaches its target or stop, logged in the results record, and pushed to Telegram.",
            colorClass: "neobrutal-bg-cyan",
        },
    ];

    const features = isGccChatOnly ? [
        {
            icon: Landmark,
            title: isAr ? "إفصاحات ملخصة بالذكاء الاصطناعي" : "AI-Summarized Disclosures",
            desc: isAr ? `أحدث إفصاحات شركات ${gccMarketAr} ملخصة مع اتجاه الخبر وتاريخه.` : `The latest ${gccMarketEn} company disclosures, summarized with sentiment and date.`,
            colorClass: "neobrutal-bg-yellow",
        },
        {
            icon: MessageSquare,
            title: isAr ? "شات تحليلي 24/7" : "24/7 Analytical Chat",
            desc: isAr ? `اسأل عن أي سهم في ${gccMarketAr}: الدعم والمقاومة والمؤشرات الفنية وآخر الإفصاحات.` : `Ask about any ${gccMarketEn} stock: support, resistance, technical indicators and latest disclosures.`,
            colorClass: "neobrutal-bg-green",
        },
        {
            icon: Activity,
            title: isAr ? "مؤشرات فنية محدثة يومياً" : "Daily Technical Indicators",
            desc: isAr ? `مستويات فنية محدثة يومياً لأسهم ${gccMarketAr} والذهب والفضة.` : `Daily updated technical levels for ${gccMarketEn} stocks plus gold and silver.`,
            colorClass: "neobrutal-bg-pink",
        },
        {
            icon: Gem,
            title: isAr ? "الذهب والفضة" : "Gold & Silver",
            desc: isAr ? "متابعة وتحليل الذهب والفضة جنب أسهم سوقك في نفس الشات." : "Gold and silver tracking and analysis beside your market stocks in the same chat.",
            colorClass: "neobrutal-bg-cyan",
        },
    ] : [
        {
            icon: Gem,
            title: isAr ? "محدد السعر العادل ومؤشر الرخص" : "Fair Value & Cheapness",
            desc: isAr
                ? "قيمة تقديرية عادلة لكل سهم مع مؤشر يوضح هل يتداول أرخص أو أغلى من قيمته، مدعوم بمضاعفات السوق ونمو الأرباح."
                : "An estimated fair value per stock plus a cheapness indicator based on market multiples and earnings growth.",
            colorClass: "neobrutal-bg-yellow",
        },
        {
            icon: Scale,
            title: isAr ? "حاسبة التوافق الشرعي وتطهير الكوبونات" : "Sharia Compliance & Purification",
            desc: isAr
                ? "فحص توافق السهم مع المعايير الشرعية، وحساب نسبة التطهير المطلوبة من التوزيعات النقدية قبل إعادة استثمارها."
                : "Screens each stock against Sharia criteria and computes the dividend purification ratio before reinvesting.",
            colorClass: "neobrutal-bg-green",
        },
        {
            icon: Brain,
            title: isAr ? "نماذج AI متقدمة" : "Advanced AI Models",
            desc: isSaudi
                ? (isAr
                    ? "نماذج تعلّم آلي مدرَّبة على بيانات السوق السعودي (تاسي) ترتّب الفرص بتقييم من 1 إلى 10."
                    : "A 1-to-10 AI score trained on Saudi TASI data to rank stock opportunities.")
                : (isAr
                    ? "نماذج تعلّم آلي مدرَّبة على بيانات البورصة المصرية ترتّب الفرص بتقييم من 1 إلى 10."
                    : "A 1-to-10 AI score used to rank stock opportunities."),
            colorClass: "neobrutal-bg-yellow",
        },
        {
            icon: Smartphone,
            title: isAr ? "تنبيهات تليجرام فورية" : "Instant Telegram Alerts",
            desc: isAr
                ? "توصلك التوصيات اليومية وقوائم المراقبة على تليجرام فور صدورها بعد إغلاق الجلسة."
                : "Buy/sell signals delivered automatically and instantly to your phone.",
            colorClass: "neobrutal-bg-green",
        },
        {
            icon: Shield,
            title: isAr ? "تحليل فني متكامل" : "Pro-Grade Analysis",
            desc: isAr
                ? "أدوات مخصصة تشمل الماسح الفني، عرض النتائج التاريخية، والتحليل الفني المتقدم في مكان واحد."
                : "Custom tools including technical scanner, historical backtest results view, and advanced data analysis.",
            colorClass: "neobrutal-bg-pink",
        },
    ];

    // Lightweight scroll reveal + number count-up. No animation library, and
    // both respect "prefers-reduced-motion".
    useEffect(() => {
        const nodes = Array.from(document.querySelectorAll<HTMLElement>("[data-reveal]"));
        if (!nodes.length) return;
        const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        if (reduce || typeof IntersectionObserver === "undefined") {
            nodes.forEach((node) => node.classList.add("is-visible"));
            return;
        }
        const observer = new IntersectionObserver(
            (entries) => {
                for (const entry of entries) {
                    if (!entry.isIntersecting) continue;
                    entry.target.classList.add("is-visible");
                    observer.unobserve(entry.target);
                }
            },
            { rootMargin: "0px 0px -8% 0px", threshold: 0.12 }
        );
        nodes.forEach((node) => observer.observe(node));
        return () => observer.disconnect();
    }, [pricingPlans.length]);

    const [animatedProof, setAnimatedProof] = useState({ recommendations: 0, closed: 0, win_rate: 0 });
    useEffect(() => {
        if (proof.recommendations == null || proof.closed == null || proof.win_rate == null) return;
        const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        if (reduce) {
            setAnimatedProof({ recommendations: proof.recommendations, closed: proof.closed, win_rate: proof.win_rate });
            return;
        }
        const started = performance.now();
        const duration = 750;
        let frame = 0;
        const tick = (now: number) => {
            const t = Math.min(1, (now - started) / duration);
            const eased = 1 - Math.pow(1 - t, 3);
            setAnimatedProof({
                recommendations: Math.round((proof.recommendations as number) * eased),
                closed: Math.round((proof.closed as number) * eased),
                win_rate: Math.round((proof.win_rate as number) * eased),
            });
            if (t < 1) frame = requestAnimationFrame(tick);
        };
        frame = requestAnimationFrame(tick);
        return () => cancelAnimationFrame(frame);
    }, [proof.recommendations, proof.closed, proof.win_rate]);

    return (
        <div className="neobrutal-layout min-h-screen -mx-3 sm:-mx-6 md:-mx-8 overflow-hidden pb-16">
            {/* Hero Section */}
            <section className="relative px-4 sm:px-6 lg:px-8 pt-12 sm:pt-20 pb-16 sm:pb-24 neobrutal-grid-bg overflow-hidden">
                {/* Animated dots background (light mode only) */}
                <div className="absolute inset-0 opacity-20 dark:hidden">
                    <div className="absolute inset-0 animate-[pulse_4s_ease-in-out_infinite]" style={{
                        backgroundImage: 'radial-gradient(circle, rgba(59, 130, 246, 0.3) 1px, transparent 1px)',
                        backgroundSize: '50px 50px'
                    }} />
                </div>

                <div className="max-w-6xl mx-auto text-center relative z-10">
                    {/* Header Sticker Badge */}
                    <div className="landing-fade-up inline-block border-4 border-black dark:border-white px-4 py-2.5 neobrutal-bg-yellow font-black text-xs sm:text-sm uppercase tracking-widest mb-8 rotate-[-1.5deg] shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_rgba(255,255,255,1)] hover:rotate-[0deg] hover:scale-105 transition-all duration-200 cursor-pointer">
                        <span className="flex items-center gap-2 text-black dark:text-black">
                            <Sparkles className="w-4 h-4 text-black dark:text-black animate-spin" style={{ animationDuration: '3s' }} />
                            {isAr
                                ? isSaudi
                                    ? "منصة تحليل السوق السعودي والمصري بالذكاء الاصطناعي"
                                    : isQatar
                                        ? "منصة تحليل بورصة قطر بالذكاء الاصطناعي"
                                        : isUae
                                            ? "منصة تحليل أسواق الإمارات بالذكاء الاصطناعي"
                                            : "منصة تحليل البورصة المصرية بالذكاء الاصطناعي"
                                : isSaudi
                                    ? "Saudi Tadawul (TASI) Analysis Powered by AI"
                                    : isQatar
                                        ? "Qatar Stock Exchange (QSE) Analysis Powered by AI"
                                        : isUae
                                            ? "UAE Markets (DFM & ADX) Analysis Powered by AI"
                                            : "EGX Stock Analysis Powered by AI"}
                        </span>
                    </div>

                    {/* Logo & Platform Name */}
                    <div className="landing-fade-up landing-delay-1 flex items-center justify-center gap-4 mb-6">
                                                    <div className="border-4 border-black dark:border-white bg-white p-3 rotate-[2deg] shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_rgba(255,255,255,1)] hover:rotate-0 hover:scale-110 transition-transform duration-300">
                            <Image
                                src="/favicon_io/apple-touch-icon.png"
                                alt="EGX Bots Logo"
                                width={48}
                                height={48}
                                className="w-10 h-10 sm:w-12 sm:h-12 object-contain"
                                priority
                                unoptimized
                            />
                        </div>
                        <h1 className="text-4xl sm:text-6xl md:text-8xl font-black tracking-tighter text-black dark:text-white uppercase drop-shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:drop-shadow-[4px_4px_0px_rgba(255,255,255,0.15)]">
                            {isSaudi ? "TASI BOTS" : isQatar ? "QSE BOTS" : isUae ? "UAE BOTS" : "EGX BOTS"}
                        </h1>
                    </div>

                    {/* Large Slogan */}
                    <h2 className="landing-fade-up landing-delay-2 text-3xl sm:text-5xl md:text-7xl font-black mb-8 leading-tight tracking-tight text-black dark:text-white">
                        {isAr ? (
                            <>
                                الاستثمار الذكي أصبح سهلاً <br />
                                <span className="inline-block border-4 border-black dark:border-white px-6 py-2 mt-2 neobrutal-bg-green rotate-[-1deg] shadow-[5px_5px_0px_rgba(0,0,0,1)] dark:shadow-[5px_5px_0px_rgba(255,255,255,1)] text-black dark:text-black">
                                    للجميع بالذكاء الاصطناعي
                                </span>
                            </>
                        ) : (
                            <>
                                Smart Investing Made Easy <br />
                                <span className="inline-block border-4 border-black dark:border-white px-6 py-2 mt-2 neobrutal-bg-green rotate-[-1deg] shadow-[5px_5px_0px_rgba(0,0,0,1)] dark:shadow-[5px_5px_0px_rgba(255,255,255,1)] text-black dark:text-black">
                                    For Everyone With AI
                                </span>
                            </>
                        )}
                    </h2>

                    {/* Intro Description */}
                    <p className="landing-fade-up landing-delay-3 text-base sm:text-lg md:text-xl text-zinc-800 dark:text-zinc-200 max-w-3xl mx-auto mb-7 leading-relaxed px-4 font-bold">
                        {isSaudi
                            ? (isAr
                                ? "منصة واحدة لفهم السوق السعودي (تداول تاسي): تقييم يومي للفرص، ماسح فني قابل للتخصيص، ونتائج تاريخية تساعدك على اتخاذ قرار واعٍ."
                                : "One place to understand the Saudi market (Tadawul TASI): daily opportunity rankings, a configurable technical scanner, and historical results for more informed decisions.")
                            : isQatar
                                ? (isAr
                                    ? "منصة واحدة لمتابعة بورصة قطر (QSE): إفصاحات الشركات ملخصة بالذكاء الاصطناعي، وشات تحليلي يرد على أسئلتك عن الأسهم القطرية."
                                    : "One place to follow the Qatar Stock Exchange (QSE): AI-summarized company disclosures and an analytical chat for your Qatari stock questions.")
                                : isUae
                                    ? (isAr
                                        ? "منصة واحدة لمتابعة أسواق الإمارات (دبي DFM وأبوظبي ADX): إفصاحات الشركات ملخصة بالذكاء الاصطناعي، وشات تحليلي يرد على أسئلتك عن الأسهم الإماراتية."
                                        : "One place to follow UAE markets (Dubai DFM & Abu Dhabi ADX): AI-summarized company disclosures and an analytical chat for your UAE stock questions.")
                                    : (isAr
                                        ? "اسعار الاسهم اليوم في البورصة المصرية مع تحليل فني بالذكاء الاصطناعي: تقييم يومي للفرص، ماسح فني قابل للتخصيص، ونتائج تاريخية تساعدك على اتخاذ قرار واعٍ."
                                        : "One place to understand the Egyptian market: daily opportunity rankings, a configurable technical scanner, and historical results for more informed decisions.")}
                    </p>

                    <div className="landing-fade-up landing-delay-4 mb-12 flex flex-wrap items-center justify-center gap-2.5 px-4 text-xs sm:text-sm font-black text-black">
                        <span className="landing-trust-chip"><span className="landing-status-dot" />{isAr ? "تحديث بيانات يومي" : "Daily data refresh"}</span>
                        <span className="landing-trust-chip">{isGccChatOnly ? (isAr ? "إفصاحات ملخصة بالذكاء الاصطناعي" : "AI-summarized disclosures") : (isAr ? "نتائج واختبارات تاريخية" : "Historical tests & results")}</span>
                        <span className="landing-trust-chip">{isAr ? "أداة تعليمية وليست توصية شخصية" : "Educational tool, not personal advice"}</span>
                    </div>

                    <LandingMarketLinks isAr={isAr} />

                    {/* Primary action — kept right under the value proposition so a
                        first-time visitor can act without scrolling five screens. */}
                    <div className="landing-fade-up landing-delay-4 mb-6 flex flex-col sm:flex-row items-stretch sm:items-center justify-center gap-4 px-4 max-w-2xl mx-auto">
                        {!user && (
                            <button
                                type="button"
                                onClick={handleGoogleSignup}
                                disabled={googleLoading}
                                className="h-16 px-7 border-4 border-black dark:border-white bg-white dark:bg-zinc-900 text-black dark:text-white font-black uppercase tracking-wider shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_rgba(255,255,255,1)] hover:translate-x-[-2px] hover:translate-y-[-2px] hover:shadow-[6px_6px_0px_rgba(0,0,0,1)] active:translate-x-[2px] active:translate-y-[2px] active:shadow-none transition-all duration-100 flex items-center justify-center gap-3 text-base sm:text-lg disabled:opacity-60"
                            >
                                {googleLoading ? (
                                    <Loader2 className="w-5 h-5 animate-spin" />
                                ) : (
                                    <svg className="w-5 h-5 shrink-0" viewBox="0 0 24 24" aria-hidden="true">
                                        <path d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92c-.26 1.37-1.04 2.53-2.21 3.31v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.09z" fill="#4285F4" />
                                        <path d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z" fill="#34A853" />
                                        <path d="M5.84 14.09c-.22-.66-.35-1.36-.35-2.09s.13-1.43.35-2.09V7.06H2.18C1.43 8.55 1 10.22 1 12s.43 3.45 1.18 4.94l2.85-2.22.81-.63z" fill="#FBBC05" />
                                        <path d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.06l3.66 2.84c.87-2.6 3.3-4.52 6.16-4.52z" fill="#EA4335" />
                                    </svg>
                                )}
                                {isAr ? "ابدأ بجوجل" : "Continue with Google"}
                            </button>
                        )}
                        <Link
                            href={user ? (isGccChatOnly ? `/disclosures?market=${market}` : "/scanner/backtests") : "/signup"}
                            onClick={() => trackEvent("hero_cta_click", { variant: "primary", signed_in: Boolean(user?.id) })}
                            className="h-16 px-8 border-4 border-black dark:border-white neobrutal-bg-yellow text-black font-black uppercase tracking-wider shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_rgba(255,255,255,1)] hover:translate-x-[-2px] hover:translate-y-[-2px] hover:shadow-[6px_6px_0px_rgba(0,0,0,1)] active:translate-x-[2px] active:translate-y-[2px] active:shadow-none transition-all duration-100 flex items-center justify-center gap-3 text-base sm:text-lg"
                            prefetch={false}
                        >
                            {user ? (isGccChatOnly ? (isAr ? "افتح أحدث الإفصاحات" : "Open Latest Disclosures") : (isAr ? "افتح أفضل الأسهم" : "Open Top Stocks")) : (isAr ? "ابدأ مجاناً — بدون كارت" : "Start Free — No Card")}
                            <ArrowRight className={`w-5 h-5 ${isAr ? "rotate-180" : ""}`} />
                        </Link>
                        <Link
                            href={isGccChatOnly ? `/disclosures?market=${market}` : "/scanner/backtests"}
                            onClick={() => trackEvent("hero_cta_click", { variant: "secondary" })}
                            aria-describedby="landing-scanner-access-note"
                            className="h-16 px-6 border-4 border-black dark:border-white bg-white dark:bg-zinc-900 text-black dark:text-white font-black uppercase tracking-wider text-sm shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_rgba(255,255,255,1)] hover:translate-x-[-2px] hover:translate-y-[-2px] transition-all duration-100 flex items-center justify-center gap-2"
                            prefetch={false}
                        >
                            {isGccChatOnly ? (isAr ? "شوف أحدث الإفصاحات" : "See Latest Disclosures") : scannerCopy.label}
                        </Link>
                    </div>
                    {!isGccChatOnly && (
                    <p id="landing-scanner-access-note" className="mb-6 px-4 text-sm font-bold text-zinc-800 dark:text-zinc-200">
                        {scannerCopy.accessNote}
                    </p>
                    )}

                    {googleError && (
                        <p className="mb-4 text-xs sm:text-sm font-black text-rose-600 dark:text-rose-400">{googleError}</p>
                    )}

                    <p className="landing-fade-up landing-delay-4 mb-10 text-xs sm:text-sm font-black text-black dark:text-white">
                        {!isGccChatOnly && proof.win_rate != null && proof.closed != null
                            ? (isAr
                                ? `معدل نجاح ${proof.win_rate}% على ${proof.closed.toLocaleString("en-US")} توصية مغلقة — بيانات حقيقية محدثة يومياً`
                                : `${proof.win_rate}% win rate across ${proof.closed.toLocaleString("en-US")} closed picks — real, refreshed daily`)
                            : isSaudi
                                ? (isAr ? "بيانات حقيقية محدثة يومياً من السوق السعودي (تاسي)" : "Real Saudi market data (TASI), refreshed daily")
                                : isQatar
                                    ? (isAr ? "إفصاحات بورصة قطر ملخصة ومحدثة يومياً" : "Qatar Stock Exchange disclosures, summarized and refreshed daily")
                                    : isUae
                                        ? (isAr ? "إفصاحات أسواق الإمارات ملخصة ومحدثة يومياً" : "UAE market disclosures, summarized and refreshed daily")
                                        : (isAr ? "بيانات حقيقية محدثة يومياً من السوق المصري" : "Real Egyptian market data, refreshed daily")}
                    </p>

                    {/* Interactive AI Chatbot Spotlight Feature Banner */}
                    <div className="max-w-4xl mx-auto mb-14 p-6 sm:p-8 border-4 border-black dark:border-white neobrutal-bg-cyan text-black shadow-[8px_8px_0px_rgba(0,0,0,1)] dark:shadow-[8px_8px_0px_rgba(255,255,255,1)] rotate-[-0.5deg] hover:rotate-0 transition-transform duration-300 relative overflow-hidden text-right">
                        <div className="flex flex-col md:flex-row items-center justify-between gap-6 relative z-10 font-sans">
                            <div className="flex-1 space-y-3">
                                <div className="inline-flex items-center gap-2 border-2 border-black bg-yellow-300 px-3 py-1 text-xs font-black uppercase tracking-wider shadow-[2px_2px_0px_rgba(0,0,0,1)]">
                                    <Sparkles className="w-4 h-4 text-black animate-bounce" style={{ animationDuration: '2s' }} />
                                    {isAr ? "الميزة الاستثنائية: شات بوت محادثة 24/7" : "Exclusive Feature: 24/7 Interactive AI Chatbot"}
                                </div>
                                <h3 className="text-2xl sm:text-4xl font-black text-black tracking-tight leading-tight">
                                    {isSaudi
                                        ? (isAr ? "🤖 شات بوت تفاعلي حقيقي للسوق السعودي (وليس إشارات جافة فقط)" : "🤖 Real Interactive AI Chatbot for Saudi TASI (Not Just Static Signals)")
                                        : isQatar
                                            ? (isAr ? "🤖 شات بوت تفاعلي حقيقي لبورصة قطر (وليس إشارات جافة فقط)" : "🤖 Real Interactive AI Chatbot for Qatar QSE (Not Just Static Signals)")
                                            : isUae
                                                ? (isAr ? "🤖 شات بوت تفاعلي حقيقي لأسواق الإمارات (وليس إشارات جافة فقط)" : "🤖 Real Interactive AI Chatbot for UAE Markets (Not Just Static Signals)")
                                                : (isAr ? "🤖 شات بوت تفاعلي حقيقي للبورصة المصرية (وليس إشارات جافة فقط)" : "🤖 Real Interactive AI Chatbot (Not Just Static Signals)")}
                                </h3>
                                <p className="text-sm sm:text-base font-bold text-zinc-900 leading-relaxed">
                                    {isGccChatOnly
                                        ? (isAr
                                            ? `شات بوت محادثة ذكي مخصص لـ${gccMarketAr}: تحدث معه بالعربية والإنجليزي، اسأله عن نقاط الدعم والمقاومة والمؤشرات الفنية، واطلب ملخص آخر إفصاحات أي شركة.`
                                            : `A smart conversational chatbot dedicated to ${gccMarketEn}: chat in Arabic or English, ask about support, resistance and technical indicators, and get summaries of any company's latest disclosures.`)
                                        : isSaudi
                                        ? (isAr
                                            ? "على عكس المنصات التي تكتفي بإرسال إشارات أوتوماتيكية جافة، يتيح لك TASI Bots شات بوت محادثة ذكي مخصص للسوق السعودي يمكنك التحدث معه بالعربية والإنجليزي، رفع صورة/سكرين شوت لمحفظتك لتحليلها بالرؤية الحسابية، وسؤاله عن نقاط الدعم والمقاومة والتوافق الشرعي لأسهم تداول."
                                            : "Unlike basic signal-only platforms, TASI Bots features a full interactive AI Chatbot dedicated to the Saudi market where you can chat naturally, upload portfolio screenshots for instant Vision AI analysis, and discuss key technical levels in real time.")
                                        : (isAr
                                            ? "على عكس المنصات التي تكتفي بإرسال إشارات أوتوماتيكية جافة، يتيح لك EGX Bots شات بوت محادثة ذكي يمكنك التحدث معه بالعربية والإنجليزي، رفع صورة/سكرين شوت لمحفظتك لتحليلها بالرؤية الحسابية، وسؤاله عن نقاط الدعم والمقاومة وتوزيع السيولة."
                                            : "Unlike basic signal-only platforms, EGX Bots features a full interactive AI Chatbot where you can chat naturally, upload portfolio screenshots for instant Vision AI analysis, and discuss key technical levels in real time.")}
                                </p>
                                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5 pt-2">
                                    <div className="flex items-center gap-2 text-xs font-black bg-white/90 border-2 border-black p-2 shadow-[2px_2px_0px_rgba(0,0,0,1)] text-black">
                                        <MessageSquare className="w-4 h-4 text-indigo-600 shrink-0" />
                                        <span>{isAr ? "محادثة طبيعية 24/7" : "24/7 Natural Chat"}</span>
                                    </div>
                                    <div className="flex items-center gap-2 text-xs font-black bg-white/90 border-2 border-black p-2 shadow-[2px_2px_0px_rgba(0,0,0,1)] text-black">
                                        <Camera className="w-4 h-4 text-emerald-600 shrink-0" />
                                        <span>{isAr ? "تحليل سكرين شوت المحفظة" : "Portfolio Vision AI"}</span>
                                    </div>
                                    <div className="flex items-center gap-2 text-xs font-black bg-white/90 border-2 border-black p-2 shadow-[2px_2px_0px_rgba(0,0,0,1)] text-black">
                                        <Zap className="w-4 h-4 text-amber-600 shrink-0" />
                                        <span>{isAr ? "تحليل النوايا والسيولة" : "Smart Intent & Capital Allocation"}</span>
                                    </div>
                                </div>
                            </div>
                            <div className="shrink-0 w-full md:w-auto">
                                <button
                                    onClick={() => setIsOpen(true)}
                                    className="w-full md:w-auto h-14 px-8 border-4 border-black bg-yellow-400 hover:bg-yellow-300 text-black font-black uppercase tracking-wider shadow-[4px_4px_0px_rgba(0,0,0,1)] hover:translate-x-[-2px] hover:translate-y-[-2px] hover:shadow-[6px_6px_0px_rgba(0,0,0,1)] active:translate-x-[2px] active:translate-y-[2px] active:shadow-none transition-all duration-100 flex items-center justify-center gap-3 text-base sm:text-lg cursor-pointer"
                                >
                                    <MessageSquare className="w-5 h-5 text-black" />
                                    <span>{isAr ? "تحدث مع البوت الذكي الآن" : "Chat With AI Assistant"}</span>
                                    <ArrowRight className={`w-5 h-5 ${isAr ? "rotate-180" : ""}`} />
                                </button>
                            </div>
                        </div>
                    </div>

                    {/* AI Score Staircase — scanner markets only (EGX/TASI) */}
                    {!isGccChatOnly && (
                    <div className="max-w-4xl mx-auto mb-16 px-4">
                        <div className="w-full overflow-x-auto py-6 -mx-4 px-4 scrollbar-thin scrollbar-thumb-zinc-700 flex justify-start md:justify-center">
                            <div className="flex items-end gap-1.5 min-w-[700px] md:min-w-0 md:w-full h-64 select-none">
                                {AI_SCORE_STEPS.map((item) => (
                                    <div key={item.score} className="flex flex-col items-center flex-1 h-full justify-end">
                                        <div className={`w-full ${item.height} border-4 border-black dark:border-white ${item.bg} flex flex-col justify-between p-2 shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:shadow-[2px_2px_0px_rgba(255,255,255,1)] hover:-translate-y-2 transition-transform duration-200`}>
                                            <span className="text-[10px] font-black text-black dark:text-black select-none leading-none">AI</span>
                                            <div className="flex flex-col items-center">
                                                <span className="text-lg sm:text-2xl font-black text-black dark:text-black leading-none">{item.score}</span>
                                                <span className="text-[8px] font-black text-black dark:text-black uppercase tracking-tighter mt-1 truncate max-w-full">
                                                    {isAr ? item.labelAr : item.labelEn}
                                                </span>
                                            </div>
                                        </div>
                                    </div>
                                ))}
                            </div>
                        </div>

                        {/* Staircase Axis Labels */}
                        <div className="flex justify-between items-center text-xs font-black uppercase text-zinc-500 dark:text-zinc-400 mt-2 px-1 border-t-2 border-black/10 dark:border-white/10 pt-2 font-mono">
                            <span>{isAr ? "منخفض الاحتمالية" : "Low Probability"}</span>
                            <span>{isAr ? "متوسط" : "Average"}</span>
                            <span>{isAr ? "مرتفع الاحتمالية (شراء)" : "High Probability (Buy)"}</span>
                        </div>

                        {/* Staircase Caption */}
                        <div className="text-center mt-6 text-sm font-black text-zinc-800 dark:text-zinc-200">
                            💡 {isAr ? "AI Score يساعد على ترتيب الفرص رقميًا من 1 إلى 10" : "AI Score helps rank opportunities numerically from 1 to 10."}
                        </div>
                    </div>
                    )}

                    {/* Actions */}
                    <div className="flex flex-col sm:flex-row gap-6 justify-center items-stretch sm:items-center px-4 max-w-3xl mx-auto">
                        <button
                            onClick={() => setIsOpen(true)}
                            className="h-16 px-8 border-4 border-black dark:border-white bg-amber-300 dark:bg-amber-400 text-black font-black uppercase tracking-wider shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_rgba(255,255,255,1)] hover:translate-x-[-2px] hover:translate-y-[-2px] hover:shadow-[6px_6px_0px_rgba(0,0,0,1)] dark:hover:shadow-[6px_6px_0px_rgba(255,255,255,1)] active:translate-x-[4px] active:translate-y-[4px] active:shadow-none transition-all duration-100 cursor-pointer flex items-center justify-center gap-3 text-base sm:text-xl"
                        >
                            <MessageSquare className="w-6 h-6 text-black" />
                            {isAr ? "تحدث مع الشات بوت الذكي 🤖" : "Interactive AI Chatbot 🤖"}
                        </button>
                        <Link
                            href={user ? (isGccChatOnly ? `/disclosures?market=${market}` : "/scanner/backtests") : "/signup"}
                            className="h-16 px-8 border-4 border-black dark:border-white bg-white dark:bg-zinc-900 text-black dark:text-white font-black uppercase tracking-wider shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_rgba(255,255,255,1)] hover:translate-x-[-2px] hover:translate-y-[-2px] hover:shadow-[6px_6px_0px_rgba(0,0,0,1)] dark:hover:shadow-[6px_6px_0px_rgba(255,255,255,1)] active:translate-x-[4px] active:translate-y-[4px] active:shadow-none transition-all duration-100 cursor-pointer flex items-center justify-center gap-3 text-base sm:text-xl"
                            prefetch={false}
                        >
                            {user ? (isGccChatOnly ? (isAr ? "أحدث الإفصاحات" : "Latest Disclosures") : (isAr ? "أفضل الأسهم" : "View Top Stocks")) : (isAr ? "أنشئ حساباً مجانياً" : "Create Free Account")}
                            <ArrowRight className={`w-6 h-6 transition-transform ${isAr ? "rotate-180" : ""}`} />
                        </Link>
                    </div>

                    {/* Android App Download Banner in Hero */}
                    <div className="landing-fade-up landing-delay-4 mt-8 flex flex-col sm:flex-row items-center justify-center gap-4">
                        <a
                            href={ANDROID_APK_URL}
                            download="artoro.apk"
                            onClick={() => trackApkDownload("landing_hero")}
                            className="inline-flex items-center gap-3 px-6 py-3.5 border-4 border-black dark:border-white bg-emerald-400 hover:bg-emerald-300 text-black font-black uppercase tracking-wider text-sm sm:text-base shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_rgba(255,255,255,1)] hover:translate-x-[-2px] hover:translate-y-[-2px] hover:shadow-[6px_6px_0px_rgba(0,0,0,1)] dark:hover:shadow-[6px_6px_0px_rgba(255,255,255,1)] active:translate-x-[2px] active:translate-y-[2px] active:shadow-none transition-all duration-100 cursor-pointer"
                            title="تحميل تطبيق أندرويد APK"
                        >
                            <Smartphone className="w-5 h-5 text-black shrink-0" />
                            <span>{isAr ? "📱 تحميل تطبيق ARTORO للأندرويد (APK مباشر)" : "📱 Download ARTORO Android App (Direct APK)"}</span>
                        </a>
                    </div>
                </div>

            </section>

            {market === "egx" && user?.id && <ManualMediumFollowups viewerId={user.id} isAr={isAr} />}

            {/* Recommendations Preview Section (Exactly 3 Rows with MORE redirecting) */}
            <section className="px-4 sm:px-6 lg:px-8 py-20 border-t-4 border-black dark:border-white bg-zinc-50 dark:bg-zinc-950">
                <div className="max-w-6xl mx-auto">
                    <div className="text-center mb-10">
                        <div className="inline-block border-4 border-black dark:border-white px-3 py-1.5 neobrutal-bg-yellow text-black dark:text-black font-black text-xs uppercase tracking-widest rotate-[-1deg] mb-4">
                            {isGccChatOnly ? (isAr ? "إفصاحات الشركات" : "COMPANY DISCLOSURES") : (isAr ? "ترتيب السوق اليوم" : "TODAY'S MARKET RANKING")}
                        </div>
                        <h2 className="text-3xl sm:text-5xl font-black text-black dark:text-white tracking-tight">
                            {isGccChatOnly
                                ? (isAr ? `أحدث إفصاحات ${gccMarketAr}` : `Latest ${gccMarketEn} Disclosures`)
                                : isAr
                                ? isSaudi
                                    ? "أفضل الأسهم السعودية"
                                    : "أفضل الأسهم المصرية"
                                : isSaudi
                                    ? "Top Ranked Saudi Stocks"
                                    : "Top Ranked Popular Stocks"}
                        </h2>
                    </div>

                    {/* Transparent System Stats — moved under heading */}
                    <div className="max-w-5xl mx-auto mb-12 grid grid-cols-2 md:grid-cols-4 gap-6">
                        {stats.map((stat, idx) => (
                            <div
                                key={stat.value}
                                className={`border-4 border-black dark:border-white ${stat.colorClass} p-6 text-center flex flex-col justify-center items-center shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_rgba(255,255,255,1)] hover:translate-x-[-2px] hover:translate-y-[-2px] hover:shadow-[6px_6px_0px_rgba(0,0,0,1)] dark:hover:shadow-[6px_6px_0px_rgba(255,255,255,1)] hover:scale-105 transition-all duration-200 cursor-pointer animate-[fadeInUp_0.6s_ease-out_both]`}
                                style={{ animationDelay: `${idx * 100}ms` }}
                            >
                                <div className="text-3xl sm:text-5xl font-black text-black dark:text-white font-mono tracking-tighter leading-none animate-[countUp_1s_ease-out]">{stat.value}</div>
                                <div className="text-xs sm:text-sm font-black text-black dark:text-white uppercase tracking-wider mt-3">
                                    {isAr ? stat.labelAr : stat.labelEn}
                                </div>
                            </div>
                        ))}
                    </div>

                    {isGccChatOnly ? (
                        <>
                        {gccDisclosuresLoading ? (
                            <div className="flex flex-col items-center justify-center p-16 border-4 border-black dark:border-white bg-zinc-50 dark:bg-zinc-950 gap-4 shadow-[6px_6px_0px_rgba(0,0,0,1)]">
                                <Loader2 className="w-8 h-8 text-indigo-500 animate-spin" />
                                <p className="text-xs font-black uppercase tracking-[0.2em] text-zinc-500">{isAr ? "جاري تحميل الإفصاحات..." : "Loading disclosures..."}</p>
                            </div>
                        ) : gccDisclosures.length > 0 ? (
                            <div className="grid grid-cols-1 md:grid-cols-3 gap-8 mb-10">
                                {gccDisclosures.map((item: any, i: number) => (
                                    <div key={item.id || i} className="border-4 border-black dark:border-white p-6 bg-white dark:bg-zinc-950 flex flex-col justify-between shadow-[6px_6px_0px_rgba(0,0,0,1)] dark:shadow-[6px_6px_0px_rgba(255,255,255,1)]">
                                        <div>
                                            <div className="flex items-center justify-between gap-3 mb-4">
                                                <span className="border-2 border-black dark:border-white px-2 py-0.5 neobrutal-bg-yellow text-[10px] font-black uppercase tracking-wider">{item.symbol || (isQatar ? "QSE" : "UAE")}</span>
                                                <span className="text-[11px] font-bold text-zinc-500">{item.disclosure_date ? new Date(item.disclosure_date).toLocaleDateString(isAr ? "ar-EG" : "en-US", { month: "short", day: "numeric", year: "numeric" }) : ""}</span>
                                            </div>
                                            <h3 className="text-base sm:text-lg font-black text-black dark:text-white mb-2 leading-snug">{item.company_name || item.title}</h3>
                                            <p className="text-sm font-bold text-zinc-600 dark:text-zinc-400 leading-relaxed line-clamp-4">{item.ai_summary || item.title}</p>
                                        </div>
                                    </div>
                                ))}
                            </div>
                        ) : (
                            <div className="text-center p-12 border-4 border-black dark:border-white bg-zinc-50 dark:bg-zinc-950 font-bold text-zinc-500 mb-10">
                                {isAr ? "لا توجد إفصاحات متاحة حالياً." : "No disclosures available right now."}
                            </div>
                        )}
                        <div className="flex justify-center">
                            <Link href={`/disclosures?market=${market}`} className="inline-flex items-center gap-3 px-8 py-5 border-4 border-black dark:border-white bg-amber-300 dark:bg-amber-400 text-black font-black text-lg uppercase shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_rgba(255,255,255,1)] hover:translate-x-[-2px] hover:translate-y-[-2px] transition-all duration-100 cursor-pointer" prefetch={false}>
                                {isAr ? "عرض جميع الإفصاحات ←" : "View all disclosures →"}
                            </Link>
                        </div>
                        </>
                    ) : (
                    <>
                    {!user && (
                        <div className="max-w-5xl mx-auto mb-10 flex flex-col sm:flex-row items-stretch sm:items-center justify-between gap-4 border-4 border-black dark:border-white bg-amber-300 p-4 text-black font-bold text-xs shadow-[4px_4px_0px_rgba(0,0,0,1)]" dir={isAr ? "rtl" : "ltr"}>
                            <div className="flex items-center gap-2">
                                <span className="text-lg" aria-hidden="true">⏱</span>
                                <span>
                                    {isAr
                                        ? "هذه نسخة مؤجلة لمدة 15 يوماً. بعض التوصيات الحديثة غير ظاهرة. اشترك في Pro للوصول إلى جميع التوصيات والبيانات الفورية."
                                        : "This is a 15-day delayed view. Some recent recommendations are hidden. Subscribe to Pro for all recommendations and live data."}
                                </span>
                            </div>
                            <Link href={`/pricing?market=${market}`} className="inline-flex shrink-0 items-center justify-center border-2 border-black bg-black px-4 py-2 text-white font-black uppercase tracking-wide hover:bg-zinc-800" prefetch={false}>
                                {isAr ? "اشترك في Pro" : "Subscribe to Pro"}
                            </Link>
                        </div>
                    )}

                    {/* Embedding RecommendationsTable limited to 3 rows */}
                    <div className="mb-10">
                        <RecommendationsTable isLandingPage={true} limit={3} />
                    </div>

                    {/* Prominent MORE Button Linking to TOP STOCKS */}
                    <div className="flex justify-center">
                        <Link
                            href="/scanner/backtests"
                            className="inline-flex items-center gap-3 px-8 py-5 border-4 border-black dark:border-white bg-amber-300 dark:bg-amber-400 text-black font-black text-lg uppercase shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_rgba(255,255,255,1)] hover:translate-x-[-2px] hover:translate-y-[-2px] hover:shadow-[6px_6px_0px_rgba(0,0,0,1)] dark:hover:shadow-[6px_6px_0px_rgba(255,255,255,1)] active:translate-x-[4px] active:translate-y-[4px] active:shadow-none transition-all duration-100 cursor-pointer"
                            prefetch={false}
                        >
                            {isAr ? "عرض الترتيب الكامل للأسهم ←" : (isSaudi ? "See the full Saudi TASI Stocks ranking →" : "See the full EGX Stocks ranking →")}
                        </Link>
                    </div>
                    </>
                    )}
                </div>
            </section>

            {/* ====== HISTORICAL SIMILARITY SECTION (EGX Only) ====== */}
            {!isSaudi && !isGccChatOnly && (
            <section id="similarity" className="px-4 sm:px-6 lg:px-8 py-20 border-t-4 border-black dark:border-white bg-white dark:bg-zinc-950 dark:text-white">
                <div className="max-w-6xl mx-auto">

                    {/* Header */}
                    <div className="text-center mb-12">
                        <div className="inline-block border-4 border-black dark:border-white px-3 py-1.5 neobrutal-bg-cyan text-black dark:text-black font-black text-xs uppercase tracking-widest rotate-[-1deg] mb-4 shadow-[3px_3px_0px_rgba(0,0,0,1)] dark:shadow-[3px_3px_0px_rgba(255,255,255,1)]">
                            {isAr ? "إحصائيات النظام" : "TRANSPARENT SYSTEM STATISTICS"}
                        </div>
                        <h2 className="text-3xl sm:text-5xl font-black text-black dark:text-white tracking-tight mb-4">
                            {isAr ? "التشابه التاريخي" : "Historical Similarity"}
                        </h2>
                        <p className="text-sm sm:text-base text-zinc-700 dark:text-zinc-300 max-w-2xl mx-auto font-bold leading-relaxed">
                            {isAr
                                ? "بنقارن شكل السهم ومؤشراته بحالات سابقة. بنعرض هنا الأسهم اللي ليها 5 حالات مكتملة على الأقل ووسيط قيمة تداول 250 ألف جنيه أو أكثر في آخر 20 جلسة. نسبة الربح بتوصف الماضي ومش توقع للصفقة الجاية."
                                : "Highlights require at least 5 completed historical cases and EGP 250,000 median turnover over 20 sessions. Historical win rates describe past outcomes and do not predict the next trade."
                            }
                        </p>
                    </div>

                    {/* Never show sample numbers as published results. */}
                    {similarityLoading || !selectedSimStock ? (
                        <p role="status" className="border-2 border-zinc-300 dark:border-zinc-700 p-5 text-center text-sm font-bold text-zinc-700 dark:text-zinc-300">
                            {similarityLoading ? scannerCopy.similarityLoading : scannerCopy.similarityUnavailable}
                        </p>
                    ) : (
                    <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">

                        {/* LEFT — Published Setups Panel */}
                        <div className="lg:col-span-4 border-4 border-black dark:border-white bg-white dark:bg-zinc-950 dark:text-white shadow-[6px_6px_0px_rgba(0,0,0,1)] dark:shadow-[6px_6px_0px_rgba(255,255,255,1)] flex flex-col">
                            <div className="border-b-4 border-black dark:border-white px-5 py-3 flex items-center justify-between bg-zinc-100 dark:bg-zinc-900">
                                <span className="font-black text-sm uppercase tracking-widest text-black dark:text-white flex items-center gap-2">
                                    <Search className="w-4 h-4" />
                                    {isAr ? "الإعدادات المنشورة" : "PUBLISHED SETUPS"}
                                </span>
                                <span className="font-mono text-[10px] border-2 border-black dark:border-white bg-amber-300 dark:bg-amber-400 text-black dark:text-black px-2 py-0.5 font-black">
                                    {similarityScans.length} {isAr ? "سهم" : "STOCKS"}
                                </span>
                            </div>

                             <div className="flex-1 p-3 space-y-2 max-h-[500px] overflow-y-auto" style={{scrollbarWidth:'thin'}}>
                                {similarityScans.map((stock: any, idx: number) => {
                                    const isActive = selectedSimStock.symbol === stock.symbol;
                                    return (
                                        <button
                                            key={stock.symbol}
                                             onClick={() => {
                                                 setSelectedSimStock(stock);
                                                 if (stock.scan) setSimChartData(transformSimChart(stock.scan, stock.forwardDays));
                                             }}
                                            className={`w-full text-left p-3.5 border-2 font-mono text-xs cursor-pointer transition-all duration-100 ${
                                                isActive
                                                    ? "border-black dark:border-white bg-amber-300 dark:bg-amber-400 text-black dark:text-black shadow-[3px_3px_0px_rgba(0,0,0,1)] dark:shadow-[3px_3px_0px_rgba(255,255,255,1)] translate-x-[-1px] translate-y-[-1px]"
                                                    : "border-zinc-300 dark:border-zinc-700 bg-white dark:bg-zinc-900 text-black dark:text-white hover:border-black dark:hover:border-white"
                                            }`}
                                        >
                                            <div className="flex items-center justify-between mb-1.5">
                                                <span className="font-black text-sm uppercase">{egxSymbolLabel(stock.symbol)}</span>
                                                <span className={`text-[10px] font-black px-2 py-0.5 border-2 border-black dark:border-white ${
                                                    isActive ? "bg-black text-emerald-400" : "bg-emerald-100 dark:bg-emerald-900 text-emerald-700 dark:text-emerald-400"
                                                }`}>
                                                    {(stock.winRate * 100).toFixed(0)}% {isAr ? "ربح تاريخي" : "historical wins"}
                                                </span>
                                            </div>
                                            <div className="flex items-center justify-between">
                                                <span className={`text-[10px] ${isActive ? "text-black/70" : "text-zinc-500 dark:text-zinc-400"}`}>
                                                    Avg Return: <span className="font-black text-emerald-600 dark:text-emerald-400">+{(stock.avgReturn * 100).toFixed(1)}%</span>
                                                </span>
                                                <span className={`text-[9px] ${isActive ? "text-black/60" : "text-zinc-400 dark:text-zinc-500"}`}>
                                                    <bdi>{stock.wins} / {stock.totalMatches}</bdi> {isAr ? "رابحة" : "wins"}
                                                </span>
                                            </div>
                                        </button>
                                    );
                                })}
                            </div>

                            <div className="border-t-2 border-zinc-200 dark:border-zinc-800 px-5 py-2 flex justify-between font-mono text-[9px] text-zinc-400">
                                <span>Updated: {similarityUpdatedAt ? new Date(similarityUpdatedAt).toLocaleDateString("en-EG") : "N/A"}</span>
                                <span>{similarityScans.length} stocks</span>
                            </div>
                        </div>

                        {/* RIGHT — Stats + Chart */}
                        <div className="lg:col-span-8 space-y-5">

                            {/* 4 stat cards */}
                            <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
                                {[
                                    { label: isAr ? "نسبة الربح" : "WIN RATE",       value: `${(selectedSimStock.winRate * 100).toFixed(1)}%`,          sub: isAr ? `${selectedSimStock.wins} رابحة من ${selectedSimStock.totalMatches}` : `${selectedSimStock.wins} of ${selectedSimStock.totalMatches} wins`, color: "text-emerald-600 dark:text-emerald-400", border: "border-emerald-500" },
                                    { label: isAr ? "متوسط العائد الإجمالي" : "GROSS AVERAGE",  value: `${(selectedSimStock.avgReturn * 100).toFixed(2)}%`,          sub: `Across ${selectedSimStock.totalMatches} matches`,    color: "text-emerald-600 dark:text-emerald-400", border: "border-emerald-500" },
                                    { label: isAr ? "عامل الربح" : "PROFIT FACTOR", value: profitFactorLabel(selectedSimStock),                   sub: "Gross profit/loss ratio",                            color: "text-amber-600 dark:text-amber-400",   border: "border-amber-400" },
                                    { label: isAr ? "متوسط صافي المحاكاة" : "NET AVERAGE", value: selectedSimStock.net == null ? "—" : `${(selectedSimStock.net * 100).toFixed(2)}%`, sub: isAr ? "عمولة 0.18% لكل طرف وانزلاق إجمالي 0.5%" : "0.18% per side + 0.5% total slippage", color: selectedSimStock.net >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-red-600 dark:text-red-400" },
                                ].map((stat) => (
                                    <div key={stat.label} className={`border-4 border-black dark:border-white p-4 bg-white dark:bg-zinc-950 dark:text-white shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_rgba(255,255,255,1)]`}>
                                        <span className="font-mono text-[9px] uppercase tracking-widest block text-zinc-500 dark:text-zinc-400">{stat.label}</span>
                                        <span className={`text-2xl md:text-3xl font-black font-mono block mt-1 ${stat.color}`}>{stat.value}</span>
                                        <span className="font-mono text-[9px] block text-zinc-400 dark:text-zinc-500 mt-1">{stat.sub}</span>
                                    </div>
                                ))}
                            </div>

                            {/* Spaghetti Chart */}
                            <div className="border-4 border-black dark:border-white bg-white dark:bg-zinc-950 dark:text-white shadow-[6px_6px_0px_rgba(0,0,0,1)] dark:shadow-[6px_6px_0px_rgba(255,255,255,1)]">
                                {/* Chart header */}
                                <div className="border-b-4 border-black dark:border-white px-5 py-3 flex items-center gap-3 bg-zinc-100 dark:bg-zinc-900">
                                    <GitGraph className="w-4 h-4 text-amber-600 dark:text-amber-400" />
                                    <span className="font-black text-sm uppercase tracking-wider text-black dark:text-white">
                                        {egxSymbolLabel(selectedSimStock.symbol)} {isAr ? "مسارات الإغلاق التاريخية" : "HISTORICAL CLOSES"}
                                    </span>
                                    <span className="ml-auto font-mono text-[9px] text-zinc-400 dark:text-zinc-500 uppercase">T = {isAr ? "إغلاق المقارنة" : "Reference close"}</span>
                                </div>

                                <div className="p-5">
                                    {/* SVG Chart area */}
                                    <div dir="ltr" className="relative h-64 w-full border-2 border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-900">
                                        {/* Horizontal gridlines */}
                                        {[0,25,50,75,100].map(pct => (
                                            <div key={pct} className="absolute left-0 right-0 border-t border-dashed border-zinc-200 dark:border-zinc-800" style={{ top: `${pct}%` }} />
                                        ))}
                                        {/* Zero / baseline */}
                                        <div className="absolute left-0 right-0 border-t-2 border-dashed border-amber-400/50" style={{ top: '50%' }} />
                                        <span className="absolute right-1 font-mono text-[8px] text-amber-500" style={{ top: '48%' }}>0%</span>
                                        {/* T vertical marker */}
                                        <div className="absolute top-0 bottom-0 border-l-2 border-dashed border-zinc-400/40" style={{ left: `${simOrigin}%` }}>
                                            <span className="absolute -top-0 -left-2.5 font-mono text-[8px] font-black text-zinc-500">T</span>
                                        </div>
                                        {/* Future tint */}
                                        <div className="absolute top-0 bottom-0 bg-emerald-50/60 dark:bg-emerald-900/10" style={{ left: `${simOrigin}%`, right: 0 }} />

                                        {/* SVG lines */}
                                        <svg className="absolute inset-0 w-full h-full" viewBox="0 0 600 256" preserveAspectRatio="none">
                                            {simChartData.length > 0 && (<>
                                                {selectedSimStock.scan.matches.map((_: any, ki: number) => {
                                                    const key = `M${ki + 1}`;
                                                    const colors = ["#3b82f6","#a855f7","#f97316","#06b6d4","#ec4899"];
                                                    const validPoints = simChartData.filter((d: any) => d[key] !== undefined && d[key] !== null);
                                                    if (validPoints.length < 2) return null;
                                                    const pts = validPoints.map((d: any, i: number) => {
                                                        const x = ((d.day + 9) / simSpan) * 600;
                                                        const y = simY(d[key] ?? 0);
                                                        return `${x.toFixed(1)},${Math.max(4, Math.min(252, y)).toFixed(1)}`;
                                                    }).join(" ");
                                                    return <polyline key={key} points={pts} fill="none" stroke={colors[ki % colors.length]} strokeWidth="1.2" opacity="0.4" strokeLinejoin="round" strokeLinecap="round" />;
                                                })}
                                                {/* Average green line */}
                                                {simChartData.filter((d: any) => d.Avg != null).length >= 2 && (
                                                    <polyline
                                                        points={simChartData.filter((d: any) => d.Avg != null).map((d: any, i: number, arr: any[]) => {
                                                            const x = ((d.day + 9) / simSpan) * 600;
                                                            const y = simY(d.Avg ?? 0);
                                                            return `${x.toFixed(1)},${Math.max(4, Math.min(252, y)).toFixed(1)}`;
                                                        }).join(" ")}
                                                        fill="none" stroke="#10b981" strokeWidth="3" strokeLinejoin="round" strokeLinecap="round"
                                                    />
                                                )}
                                                {/* Target yellow dashed */}
                                                {simChartData.filter((d: any) => d.Target != null).length >= 2 && (
                                                    <polyline
                                                        points={simChartData.filter((d: any) => d.Target != null).map((d: any, i: number, arr: any[]) => {
                                                            const x = ((d.day + 9) / simSpan) * 600;
                                                            const y = simY(d.Target ?? 0);
                                                            return `${x.toFixed(1)},${Math.max(4, Math.min(252, y)).toFixed(1)}`;
                                                        }).join(" ")}
                                                        fill="none" stroke="#f59e0b" strokeWidth="2.5" strokeLinejoin="round" strokeLinecap="round" strokeDasharray="8 4"
                                                    />
                                                )}
                                            </>)}
                                        </svg>

                                        {/* Y labels */}
                                        {[1,.5,-.5,-1].map(factor => (
                                            <span key={factor} className="absolute left-1 font-mono text-[7px] text-zinc-400 -translate-y-1/2" style={{ top: `${simY(factor * simExtent) / 2.56}%` }}>{(factor * simExtent).toFixed(1)}%</span>
                                        ))}
                                    </div>

                                    <div dir="ltr" className="relative mt-1 h-4 mx-3">
                                        {simChartData.filter(d => d.day === -9 || d.day % 5 === 0 || d.day === selectedSimStock.forwardDays).map(d => (
                                            <span key={d.day} className="absolute -translate-x-1/2 font-mono text-[9px]" style={{ left: `${100 * (d.day + 9) / simSpan}%` }}>{d.day === 0 ? "T" : d.dayLabel}</span>
                                        ))}
                                    </div>

                                    {/* Legend */}
                                    <div className="flex flex-wrap gap-4 mt-3 font-mono text-[9px] uppercase text-zinc-500 dark:text-zinc-400">
                                        <span className="flex items-center gap-1.5"><span className="inline-block w-5 h-0.5 border-t-2 border-dashed border-amber-500"></span>{isAr ? "النمط الحالي" : "Current Pattern"}</span>
                                        <span className="flex items-center gap-1.5"><span className="inline-block w-5 h-0.5 bg-emerald-500"></span>{isAr ? "متوسط الحالات المتاحة" : "Mean of available cases"}</span>
                                        <span className="flex items-center gap-1.5"><span className="inline-block w-5 h-0.5 bg-blue-500 opacity-50"></span>{isAr ? "التطابقات التاريخية" : "Historical matches"}</span>
                                    </div>
                                </div>
                            </div>

                            {/* CTA link */}
                            <div className="flex justify-end">
                                <Link
                                    href="/scanner/backtests?tab=similarity"
                                    className="inline-flex items-center gap-2 px-6 py-3 border-4 border-black dark:border-white bg-amber-300 dark:bg-amber-400 text-black font-black text-sm uppercase shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_rgba(255,255,255,1)] hover:translate-x-[-2px] hover:translate-y-[-2px] hover:shadow-[6px_6px_0px_rgba(0,0,0,1)] dark:hover:shadow-[6px_6px_0px_rgba(255,255,255,1)] active:translate-x-[4px] active:translate-y-[4px] active:shadow-none transition-all duration-100 cursor-pointer"
                                    prefetch={false}
                                >
                                    {isAr ? "عرض التشابه التاريخي" : "Explore historical similarity"}
                                    <ArrowRight className={`w-4 h-4 ${isAr ? "rotate-180" : ""}`} />
                                </Link>
                            </div>

                        </div>
                    </div>
                    )}

                    <p className="font-mono text-[9px] uppercase tracking-widest text-center mt-8 text-zinc-400 dark:text-zinc-500">
                        // {isAr ? "النتائج مبنية على اختبارات تاريخية. الأداء السابق لا يضمن النتائج المستقبلية." : "Results based on historical backtests. Past performance does not guarantee future results."}
                    </p>
                </div>
            </section>
            )}

            {/* Use Cases & Performance Proof — AI-score markets only (EGX/TASI) */}
            {!isGccChatOnly && (
            <section className="px-4 sm:px-6 lg:px-8 py-20 border-t-4 border-black dark:border-white bg-white dark:bg-zinc-900">
                <div className="max-w-6xl mx-auto">
                    <div className="text-center mb-16">
                        <div className="inline-block border-4 border-black dark:border-white px-3 py-1.5 neobrutal-bg-orange text-black dark:text-black font-black text-xs uppercase tracking-widest rotate-[1.5deg] mb-4">
                            {isAr ? "إحصائيات الأداء" : "PERFORMANCE EVIDENCE"}
                        </div>
                        <h2 className="text-3xl sm:text-5xl font-black text-black dark:text-white tracking-tight">
                            {isAr ? "حالات استخدام إشارات الذكاء الاصطناعي" : "How AI Score Improves Investment Results"}
                        </h2>
                    </div>

                    <div className="grid grid-cols-1 lg:grid-cols-2 gap-10">
                        {/* Case 1: Pick the Winners. Avoid the Losers. */}
                        <div className="border-4 border-black dark:border-white bg-white dark:bg-zinc-950 p-6 sm:p-8 flex flex-col justify-between shadow-[6px_6px_0px_rgba(0,0,0,1)] dark:shadow-[6px_6px_0px_rgba(255,255,255,1)]">
                            <div>
                                <h3 className="text-xl sm:text-2xl font-black text-black dark:text-white mb-3 tracking-tight">
                                    {isAr ? "1. اختر الرابحين وتجنب الخاسرين" : "1. Pick the Winners. Avoid the Losers."}
                                </h3>
                                <p className="text-sm text-zinc-700 dark:text-zinc-300 leading-relaxed mb-6 font-bold">
                                    {isAr 
                                        ? "الأسهم التي حصلت على تقييم مرتفع (10/10) تتفوق تاريخياً على مؤشر السوق بشكل ملحوظ، بينما الأسهم التي حصلت على تقييم منخفض (1/10) تحقق عوائد سلبية وتؤدي لخسائر." 
                                        : "Stocks with the highest AI Score (10/10) outperform the market index significantly, while stocks with the lowest AI Score (1/10) underperform the benchmark."}
                                </p>
                            </div>

                            {/* Neobrutalist Bar Chart */}
                            <div className="my-6">
                                <div className="text-[10px] font-black uppercase text-zinc-400 mb-2 font-mono">
                                    📈 {isAr ? "متوسط الأداء التاريخي حسب التقييم" : "Average Alpha Return per AI Score Group"}
                                </div>
                                <div className="relative w-full h-44 bg-zinc-50 dark:bg-zinc-900 border-4 border-black dark:border-white p-4 flex justify-around items-center shadow-[4px_4px_0px_rgba(0,0,0,1)]">
                                    {/* Baseline zero */}
                                    <div className="absolute left-0 right-0 top-[50%] h-[2px] bg-black dark:bg-white z-0" />
                                    
                                    {BARS_ALPHA.map((bar, idx) => (
                                        <div key={idx} className="relative h-full flex flex-col justify-between items-center w-12 z-10">
                                            {/* Value text */}
                                            <span className={`text-[10px] font-black font-mono absolute ${bar.isPos ? 'bottom-[78%]' : 'top-[78%]'}`}>
                                                {bar.val > 0 ? "+" : ""}{bar.val}%
                                            </span>
                                            
                                            {/* Bar filled */}
                                            <div 
                                                className={`absolute w-8 border-2 border-black ${bar.color} ${
                                                    bar.isPos 
                                                        ? 'bottom-[50%] origin-bottom' 
                                                        : 'top-[50%] origin-top'
                                                }`}
                                                style={{ height: `${bar.heightPct * 0.45}%` }}
                                            />
                                            
                                            {/* Axis Label */}
                                            <span className="text-[9px] font-black uppercase text-zinc-500 dark:text-zinc-400 mt-auto">
                                                {isAr && bar.label === "Benchmark" ? "المؤشر" : bar.label}
                                            </span>
                                        </div>
                                    ))}
                                </div>
                            </div>

                            <Link 
                                href="/scanner/backtests" 
                                className="text-sm font-black uppercase tracking-wider text-indigo-600 dark:text-indigo-400 hover:underline flex items-center gap-1.5 mt-4"
                                prefetch={false}
                            >
                                {scannerCopy.label}
                                <ArrowRight className={`w-4 h-4 ${isAr ? 'rotate-180' : ''}`} />
                            </Link>
                        </div>

                        {/* Case 2: Generate Superior Returns */}
                        <div className="border-4 border-black dark:border-white bg-white dark:bg-zinc-950 p-6 sm:p-8 flex flex-col justify-between shadow-[6px_6px_0px_rgba(0,0,0,1)] dark:shadow-[6px_6px_0px_rgba(255,255,255,1)]">
                            <div>
                                <h3 className="text-xl sm:text-2xl font-black text-black dark:text-white mb-3 tracking-tight">
                                    {isAr ? "2. تحقيق عوائد استراتيجية فائقة" : "2. Generate Superior Returns"}
                                </h3>
                                <p className="text-sm text-zinc-700 dark:text-zinc-300 leading-relaxed mb-6 font-bold">
                                    {isAr
                                        ? "قمنا بمحاكاة واختبار استراتيجية الأسهم المختارة بالذكاء الاصطناعي (تقييم 8 أو أعلى) ضد مؤشر السوق التاريخي لإظهار الفارق الحقيقي في الأداء."
                                        : (isSaudi
                                            ? "We backtested our AI-powered Best Stocks strategy (stocks with AI score >= 8) against the benchmark TASI index to demonstrate predictive capabilities."
                                            : "We backtested our AI-powered Best Stocks strategy (stocks with AI score >= 8) against the benchmark EGX 30 index to demonstrate predictive capabilities.")}
                                </p>
                            </div>

                            {/* SVG Line Chart */}
                            <div className="my-6">
                                <div className="text-[10px] font-black uppercase text-zinc-400 mb-2 font-mono">
                                    📊 {isAr ? "العائد التراكمي الاستراتيجي" : "Cumulative Performance Simulation"}
                                </div>
                                <svg className="w-full h-44 bg-zinc-50 dark:bg-zinc-900 border-4 border-black dark:border-white p-2 shadow-[4px_4px_0px_rgba(0,0,0,1)]" viewBox="0 0 300 150">
                                    {/* Grid Lines */}
                                    <line x1="20" y1="25" x2="280" y2="25" stroke="currentColor" strokeDasharray="3,3" opacity="0.2" />
                                    <line x1="20" y1="65" x2="280" y2="65" stroke="currentColor" strokeDasharray="3,3" opacity="0.2" />
                                    <line x1="20" y1="105" x2="280" y2="105" stroke="currentColor" strokeDasharray="3,3" opacity="0.2" />
                                    
                                    {/* Benchmark Index Path */}
                                    <path 
                                        d="M 20,120 L 70,115 L 120,122 L 170,105 L 220,102 L 270,95" 
                                        fill="none" 
                                        stroke="#9ca3af" 
                                        strokeWidth="4" 
                                        strokeLinecap="round"
                                    />
                                    <circle cx="270" cy="95" r="5" fill="#9ca3af" stroke="#000" strokeWidth="2" />
                                    
                                    {/* AI Strategy Path */}
                                    <path 
                                        d="M 20,120 L 70,105 L 120,80 L 170,55 L 220,38 L 270,15" 
                                        fill="none" 
                                        stroke="#10b981" 
                                        strokeWidth="5" 
                                        strokeLinecap="round"
                                    />
                                    <circle cx="270" cy="15" r="6" fill="#10b981" stroke="#000" strokeWidth="2" />
                                    
                                    {/* Text Legend overlay */}
                                    <text x="25" y="20" className="text-[10px] font-black fill-emerald-600 dark:fill-emerald-400 font-mono">
                                        {isAr ? "استراتيجية الذكاء الاصطناعي (+284%)" : "AI Strategy (+284%)"}
                                    </text>
                                    <text x="25" y="140" className="text-[10px] font-black fill-zinc-500 font-mono">
                                        {isSaudi
                                            ? (isAr ? "مؤشر السوق TASI (+38%)" : "TASI Benchmark (+38%)")
                                            : (isAr ? "مؤشر السوق EGX 30 (+112%)" : "EGX 30 Benchmark (+112%)")}
                                    </text>
                                </svg>
                            </div>

                            <Link 
                                href="/scanner/backtests" 
                                className="text-sm font-black uppercase tracking-wider text-indigo-600 dark:text-indigo-400 hover:underline flex items-center gap-1.5 mt-4"
                                prefetch={false}
                            >
                                {scannerCopy.label}
                                <ArrowRight className={`w-4 h-4 ${isAr ? 'rotate-180' : ''}`} />
                            </Link>
                        </div>
                    </div>
                </div>
            </section>
            )}

            {/* AI News Section */}
            <section className="px-4 sm:px-6 lg:px-8 py-20 border-t-4 border-black dark:border-white bg-white dark:bg-zinc-900">
                <div className="max-w-6xl mx-auto">
                    <div className="text-center mb-16">
                        <div className="inline-block border-4 border-black dark:border-white px-3 py-1.5 neobrutal-bg-cyan text-black dark:text-black font-black text-xs uppercase tracking-widest rotate-[1deg] mb-4">
                            {isAr ? "ذكاء اصطناعي وأخبار" : "AI NEWS & INTELLIGENCE"}
                        </div>
                        <h2 className="text-3xl sm:text-5xl font-black text-black dark:text-white tracking-tight mb-4">
                            {isAr ? "آخر أخبار وتحليلات الأسهم بالذكاء الاصطناعي" : "Latest AI Market Intelligence"}
                        </h2>
                        <p className="text-sm sm:text-base text-zinc-500 max-w-xl mx-auto font-bold">
                            {isGccChatOnly
                                ? (isAr
                                    ? `تابع أهم الأخبار المالية وتحليلات الذكاء الاصطناعي لأسهم ${gccMarketAr}.`
                                    : `Stay updated with AI-driven sentiment analytics and corporate news for ${gccMarketEn}.`)
                                : isSaudi
                                ? (isAr
                                    ? "تابع أهم الأخبار المالية وتحليلات معالجة اللغة الطبيعية والذكاء الاصطناعي لأسهم السوق السعودي (تداول)."
                                    : "Stay updated with NLP-driven sentiment analytics, corporate news, and AI-generated intelligence for Saudi Tadawul (TASI).")
                                : (isAr 
                                    ? "تابع أهم الأخبار المالية وتحليلات معالجة اللغة الطبيعية والذكاء الاصطناعي لأسهم البورصة المصرية."
                                    : "Stay updated with NLP-driven sentiment analytics, corporate news, and AI-generated trading intelligence.")}
                        </p>
                    </div>

                    {newsLoading ? (
                        <div className="flex flex-col items-center justify-center p-20 border-4 border-black dark:border-white bg-zinc-50 dark:bg-zinc-950 gap-4 shadow-[6px_6px_0px_rgba(0,0,0,1)] dark:shadow-[6px_6px_0px_rgba(255,255,255,1)]">
                            <Loader2 className="w-8 h-8 text-indigo-500 animate-spin" />
                            <p className="text-xs font-black uppercase tracking-[0.2em] text-zinc-500">{isAr ? "جاري تحميل الأخبار..." : "Loading Latest Intelligence..."}</p>
                        </div>
                    ) : recentNews.length > 0 ? (
                        <div className="grid grid-cols-1 md:grid-cols-3 gap-8">
                            {recentNews.map((item: any, i: number) => {
                                const headlines = item.headlines || [];
                                const mainHeadline = headlines[0] || (isAr ? `تحديث فني لسهم ${item.symbol}` : `Technical update for ${item.symbol}`);
                                const sources = item.sources || [];
                                const mainSource = sources[0] || "EGX Bots AI";
                                const isPositive = item.sentiment_score > 0.15;
                                const isNegative = item.sentiment_score < -0.15;
                                
                                return (
                                    <div 
                                        key={item.id || i}
                                        className="border-4 border-black dark:border-white p-6 bg-white dark:bg-zinc-950 flex flex-col justify-between shadow-[6px_6px_0px_rgba(0,0,0,1)] dark:shadow-[6px_6px_0px_rgba(255,255,255,1)] hover:translate-x-[-2px] hover:translate-y-[-2px] hover:shadow-[8px_8px_0px_rgba(0,0,0,1)] dark:hover:shadow-[8px_8px_0px_rgba(255,255,255,1)] transition-all duration-200"
                                    >
                                        <div>
                                            <div className="flex items-center justify-between gap-3 mb-4">
                                                <span className="border-2 border-black dark:border-white px-2 py-0.5 neobrutal-bg-yellow text-[10px] font-black uppercase tracking-wider">
                                                    {item.symbol}
                                                </span>
                                                <span className={`border-2 border-black dark:border-white px-2 py-0.5 text-[10px] font-black uppercase ${
                                                    isPositive ? 'neobrutal-bg-green' : isNegative ? 'neobrutal-bg-pink' : 'bg-zinc-200'
                                                }`}>
                                                    {isPositive ? (isAr ? "إيجابي" : "Positive") : isNegative ? (isAr ? "سلبي" : "Negative") : (isAr ? "neutral" : "Neutral")}
                                                </span>
                                            </div>

                                            <h3 className="text-base sm:text-lg font-black text-black dark:text-white mb-3 line-clamp-2 leading-snug">
                                                {mainHeadline}
                                            </h3>
                                        </div>

                                        <div className="mt-6 pt-4 border-t-2 border-black dark:border-white flex items-center justify-between text-[11px] font-bold text-zinc-500">
                                            <span>
                                                📅 {new Date(item.date).toLocaleDateString(isAr ? "ar-EG" : "en-US", { month: "short", day: "numeric" })}
                                            </span>
                                            <span>
                                                📰 {mainSource}
                                            </span>
                                        </div>
                                    </div>
                                );
                            })}
                        </div>
                    ) : (
                        <div className="text-center p-12 border-4 border-black dark:border-white bg-zinc-50 dark:bg-zinc-950 font-bold text-zinc-500">
                            {isAr ? "لا توجد أخبار متاحة حالياً." : "No intelligence reports available."}
                        </div>
                    )}

                    <div className="text-center mt-12">
                        <Link
                            href={`/news?market=${market}`}
                            className="h-12 px-6 border-4 border-black dark:border-white bg-black dark:bg-white text-white dark:text-black font-black text-sm uppercase tracking-wider shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_rgba(255,255,255,1)] hover:translate-x-[-2px] hover:translate-y-[-2px] hover:shadow-[6px_6px_0px_rgba(0,0,0,1)] dark:hover:shadow-[6px_6px_0px_rgba(255,255,255,1)] active:translate-x-[2px] active:translate-y-[2px] active:shadow-none transition-all duration-100 cursor-pointer inline-flex items-center justify-center gap-2"
                            prefetch={false}
                        >
                            {isAr ? "عرض جميع الأخبار" : "View All News"}
                            <ArrowRight className={`w-4 h-4 ${isAr ? 'rotate-180' : ''}`} />
                        </Link>
                    </div>
                </div>
            </section>

            {/* Market Analysis Section */}
            <section className="px-4 sm:px-6 lg:px-8 py-20 border-t-4 border-black dark:border-white bg-white dark:bg-zinc-900">
                <div className="max-w-6xl mx-auto">
                    <div className="text-center mb-12">
                        <div className="inline-block border-4 border-black dark:border-white px-3 py-1.5 neobrutal-bg-yellow text-black dark:text-black font-black text-xs uppercase tracking-widest rotate-[1deg] mb-4">
                            {isAr ? "اتجاه السوق والعملة" : "MARKET TREND & CURRENCY"}
                        </div>
                        <h2 className="text-3xl sm:text-5xl font-black text-black dark:text-white tracking-tight">
                            {isGccChatOnly
                                ? (isAr ? `متابعة ${gccMarketAr}` : `Follow ${gccMarketEn}`)
                                : isSaudi
                                ? (isAr ? "متابعة لحظية للسوق السعودي (تاسي)" : "Live Saudi Market Pulse (TASI)")
                                : (isAr ? "متابعة لحظية للسوق المصرية" : "Live Egyptian Market Pulse")}
                        </h2>
                        <p className="text-sm sm:text-base text-zinc-500 max-w-xl mx-auto font-bold mt-4">
                            {isGccChatOnly
                                ? (isAr
                                    ? `إفصاحات وأخبار ${gccMarketAr} ملخصة بالذكاء الاصطناعي، وشات تحليلي لأي سهم.`
                                    : `${gccMarketEn} disclosures and news summarized by AI, plus an analytical chat for any stock.`)
                                : isSaudi
                                ? (isAr
                                    ? "تتبع مباشر لأداء مؤشر السوق السعودي العام (TASI - تداول) والاتجاه العام لحظة بلحظة."
                                    : "Live Saudi Tadawul (TASI) index tracking, SAR market data, and real-time regime analysis.")
                                : (isAr
                                    ? "تتبع مباشر لمؤشرات البورصة المصرية (EGX 30 / EGX 100) وسعر الدولار لحظة بلحظة."
                                    : "Live EGX index tracking, USD/EGP rate, and real-time market regime analysis.")}
                        </p>
                    </div>

                    {isGccChatOnly ? (
                        <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
                            <div className="border-4 border-black dark:border-white bg-[#FFE600] text-black p-6 shadow-[4px_4px_0px_0px_rgba(0,0,0,1)] flex flex-col justify-center">
                                <p className="text-sm font-black uppercase tracking-wider mb-2">{isAr ? `إفصاحات ${gccMarketAr}` : `${gccMarketEn} Disclosures`}</p>
                                <p className="text-xs font-bold opacity-80 leading-relaxed mb-4">{isAr ? "أحدث إعلانات الشركات ملخصة بالذكاء الاصطناعي مع اتجاه الخبر وتاريخه." : "The latest company announcements summarized by AI with sentiment and date."}</p>
                                <Link href={`/disclosures?market=${market}`} className="inline-flex items-center gap-2 px-6 py-3 bg-black text-white font-black text-[11px] uppercase tracking-widest border-2 border-black shadow-[3px_3px_0px_rgba(0,0,0,0.4)] hover:bg-zinc-800 transition-colors self-start" prefetch={false}>
                                    {isAr ? "عرض الإفصاحات" : "Open Disclosures"}
                                    <ArrowRight className={`w-4 h-4 ${isAr ? 'rotate-180' : ''}`} />
                                </Link>
                            </div>
                            <div className="border-4 border-black dark:border-white bg-white dark:bg-zinc-950 p-6 shadow-[4px_4px_0px_0px_rgba(0,0,0,1)] flex flex-col justify-center">
                                <p className="text-sm font-black uppercase tracking-wider mb-2 text-black dark:text-white">{isAr ? "العملة والسوق" : "Market & Currency"}</p>
                                <div className="flex items-baseline gap-2 mb-4">
                                    <span className="text-3xl font-black text-zinc-950 dark:text-white font-mono leading-none">{isQatar ? "QAR" : "AED"}</span>
                                    <span className="text-xs text-zinc-600 dark:text-zinc-500 font-bold">{currencyLabel}</span>
                                </div>
                                <Link href={`/news?market=${market}`} className="inline-flex items-center gap-2 px-6 py-3 bg-black dark:bg-white text-white dark:text-black font-black text-[11px] uppercase tracking-widest border-2 border-black dark:border-white shadow-[3px_3px_0px_rgba(0,0,0,0.4)] hover:bg-zinc-800 dark:hover:bg-zinc-200 transition-colors self-start" prefetch={false}>
                                    {isAr ? "عرض الأخبار" : "Open News"}
                                    <ArrowRight className={`w-4 h-4 ${isAr ? 'rotate-180' : ''}`} />
                                </Link>
                            </div>
                        </div>
                    ) : marketLoading ? (
                        <div className="flex flex-col items-center justify-center p-12 border-4 border-black dark:border-white bg-zinc-50 dark:bg-zinc-950 gap-4 shadow-[6px_6px_0px_rgba(0,0,0,1)]">
                            <Loader2 className="w-8 h-8 text-indigo-500 animate-spin" />
                            <p className="text-xs font-black uppercase tracking-[0.2em] text-zinc-500">{isAr ? "جاري تحميل بيانات السوق..." : "Loading Market Intelligence..."}</p>
                        </div>
                    ) : marketData ? (
                        <>
                            {isSaudi ? (
                                <div className="grid grid-cols-1 md:grid-cols-2 gap-6 mb-10">
                                    {(() => {
                                        const tasi = getMarketStats(marketData.tasi);
                                        const up = tasi.changePct >= 0;
                                        return (
                                            <>
                                                <div className="border-4 border-black dark:border-white bg-white dark:bg-zinc-950 p-6 shadow-[4px_4px_0px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_0px_rgba(255,255,255,0.15)] flex flex-col justify-between hover:translate-x-[-2px] hover:translate-y-[-2px] hover:shadow-[6px_6px_0px_0px_rgba(0,0,0,1)] transition-all duration-200">
                                                    <div className="flex items-center justify-between mb-3">
                                                        <span className="text-xs font-bold text-zinc-600 dark:text-zinc-400 uppercase tracking-wider">TASI</span>
                                                        <Landmark className="w-5 h-5 text-emerald-500" />
                                                    </div>
                                                    <div className="flex items-baseline gap-2">
                                                        <span className="text-3xl font-black text-zinc-950 dark:text-white font-mono leading-none">
                                                            {typeof tasi.last === "number" && tasi.last > 0 ? tasi.last.toLocaleString(undefined, { maximumFractionDigits: 2 }) : "—"}
                                                        </span>
                                                        <span className="text-xs text-zinc-600 dark:text-zinc-500 font-bold">{isAr ? "نقطة" : "pts"}</span>
                                                    </div>
                                                    <div className="flex items-center gap-1.5 mt-4">
                                                        <span className={`text-sm font-black flex items-center ${up ? "text-emerald-500" : "text-rose-500"}`}>
                                                            {up ? "+" : ""}{typeof tasi.changePct === "number" && Number.isFinite(tasi.changePct) ? tasi.changePct.toFixed(2) : "0.00"}%
                                                        </span>
                                                        {up
                                                            ? <ArrowUpRight className="w-4 h-4 text-emerald-500" />
                                                            : <ArrowDownRight className="w-4 h-4 text-rose-500" />
                                                        }
                                                    </div>
                                                </div>

                                                <div className="border-4 border-black dark:border-white bg-white dark:bg-zinc-950 p-6 shadow-[4px_4px_0px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_0px_rgba(255,255,255,0.15)] flex flex-col justify-between hover:translate-x-[-2px] hover:translate-y-[-2px] hover:shadow-[6px_6px_0px_0px_rgba(0,0,0,1)] transition-all duration-200">
                                                    <div className="flex items-center justify-between mb-3">
                                                        <span className="text-xs font-bold text-zinc-600 dark:text-zinc-400 uppercase tracking-wider">
                                                            {isAr ? "العملة والسوق" : "Market & Currency"}
                                                        </span>
                                                        <DollarSign className="w-5 h-5 text-emerald-500" />
                                                    </div>
                                                    <div className="flex items-baseline gap-2">
                                                        <span className="text-3xl font-black text-zinc-950 dark:text-white font-mono leading-none">
                                                            SAR
                                                        </span>
                                                        <span className="text-xs text-zinc-600 dark:text-zinc-500 font-bold">{currencyLabel}</span>
                                                    </div>
                                                    <div className="flex items-center gap-1.5 mt-4 text-xs font-bold text-zinc-500 dark:text-zinc-400">
                                                        {isAr ? "تداول السعودية · TADAWUL" : "Saudi Exchange · TADAWUL"}
                                                    </div>
                                                </div>
                                            </>
                                        );
                                    })()}
                                </div>
                            ) : (
                                <div className="grid grid-cols-1 md:grid-cols-3 gap-6 mb-10">
                                    {(() => {
                                        const egx30 = getMarketStats(marketData.egx30);
                                        const egx100 = getMarketStats(marketData.egx100);
                                        const usdegp = getMarketStats(marketData.usdegp);
                                        const cards = [
                                            { labelKey: "EGX 30", labelAr: "EGX 30", value: egx30.last, changePct: egx30.changePct, unit: isAr ? "نقطة" : "pts", icon: Landmark, up: egx30.changePct >= 0 },
                                            { labelKey: "EGX 100", labelAr: "EGX 100", value: egx100.last, changePct: egx100.changePct, unit: isAr ? "نقطة" : "pts", icon: Layers, up: egx100.changePct >= 0 },
                                            { labelKey: "USD/EGP", labelAr: "USD/EGP", value: usdegp.last, changePct: usdegp.changePct, unit: isAr ? "جنيه" : "EGP", icon: DollarSign, up: usdegp.changePct >= 0 },
                                        ];
                                        return cards.map((card, idx) => (
                                            <div key={idx} className="border-4 border-black dark:border-white bg-white dark:bg-zinc-950 p-6 shadow-[4px_4px_0px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_0px_rgba(255,255,255,0.15)] flex flex-col justify-between hover:translate-x-[-2px] hover:translate-y-[-2px] hover:shadow-[6px_6px_0px_0px_rgba(0,0,0,1)] transition-all duration-200">
                                                <div className="flex items-center justify-between mb-3">
                                                    <span className="text-xs font-bold text-zinc-600 dark:text-zinc-400 uppercase tracking-wider">{card.labelAr}</span>
                                                    <card.icon className="w-5 h-5 text-indigo-500" />
                                                </div>
                                                <div className="flex items-baseline gap-2">
                                                    <span className="text-3xl font-black text-zinc-950 dark:text-white font-mono leading-none">
                                                        {typeof card.value === "number" ? card.value.toLocaleString(undefined, { maximumFractionDigits: 2 }) : "—"}
                                                    </span>
                                                    <span className="text-xs text-zinc-600 dark:text-zinc-500 font-bold">{card.unit}</span>
                                                </div>
                                                <div className="flex items-center gap-1.5 mt-4">
                                                    <span className={`text-sm font-black flex items-center ${card.up ? "text-emerald-500" : "text-rose-500"}`}>
                                                        {card.up ? "+" : ""}{typeof card.changePct === "number" ? card.changePct.toFixed(2) : "0.00"}%
                                                    </span>
                                                    {card.up
                                                        ? <ArrowUpRight className="w-4 h-4 text-emerald-500" />
                                                        : <ArrowDownRight className="w-4 h-4 text-rose-500" />
                                                    }
                                                </div>
                                            </div>
                                        ));
                                    })()}
                                </div>
                            )}

                            <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
                                <div className="border-4 border-black dark:border-white bg-white dark:bg-zinc-950 p-6 shadow-[4px_4px_0px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_0px_rgba(255,255,255,0.15)] flex flex-col justify-between">
                                    <div className="flex items-center justify-between mb-4">
                                        <span className="text-xs font-bold text-zinc-600 dark:text-zinc-400 uppercase tracking-wider">{isAr ? "وضع السوق" : "Market Regime"}</span>
                                        <Activity className="w-5 h-5 text-indigo-500" />
                                    </div>
                                    <div>
                                        <span className="text-2xl font-black text-zinc-950 dark:text-white font-mono uppercase">
                                            {marketData.reject_buys
                                                ? isAr
                                                    ? "🛑 إيقاف الشراء"
                                                    : "🛑 Buy Paused"
                                                : marketData.regime === "trending_up"
                                                    ? isAr
                                                        ? "📈 صاعد"
                                                        : "📈 Trending Up"
                                                    : marketData.regime === "trending_down"
                                                        ? isAr
                                                            ? "📉 هابط"
                                                            : "📉 Trending Down"
                                                        : isAr
                                                            ? "↔️ عرضي"
                                                            : "↔️ Sideways"}
                                        </span>
                                        <p className="text-xs text-zinc-600 dark:text-zinc-500 font-bold mt-2">
                                            {isSaudi
                                                ? (isAr
                                                    ? "بناءً على تحليل مؤشر تاسي (TASI) وأداء السوق السعودي اليومي."
                                                    : "Based on TASI index momentum and daily Saudi market performance.")
                                                : (isAr
                                                    ? "بناءً على تحليل مؤشر EGX 30 وأداء السوق اليومي."
                                                    : "Based on EGX 30 index momentum and daily market performance.")}
                                        </p>
                                    </div>
                                </div>
                                <div className="border-4 border-black dark:border-white bg-[#FFE600] dark:bg-[#FFE600] text-black dark:text-black p-6 shadow-[4px_4px_0px_0px_rgba(0,0,0,1)] flex flex-col justify-center">
                                    <p className="text-sm font-black uppercase tracking-wider mb-2">
                                        {isSaudi
                                            ? (isAr ? "مؤشر السوق السعودي (تاسي)" : "Saudi Market (TASI) Overview")
                                            : (isAr ? "مؤشر البورصة المصرية" : "EGX Market Overview")}
                                    </p>
                                    <p className="text-xs font-bold opacity-80 leading-relaxed mb-4">
                                        {isSaudi
                                            ? (isAr
                                                ? "احصل على تحليل كامل لأسهم تداول السعودية، خرائط حرارية للقطاعات، وتوصيات يومية مدعومة بالذكاء الاصطناعي."
                                                : "Get full Saudi Tadawul market analysis, sector heatmaps, and AI-backed daily recommendations.")
                                            : (isAr
                                                ? "احصل على تحليل كامل للأسهم المصرية، خرائط حرارية للقطاعات، وتوصيات يومية مدعومة بالذكاء الاصطناعي."
                                                : "Get full EGX market analysis, sector heatmaps, and AI-backed daily recommendations.")}
                                    </p>
                                    <Link
                                        href="/scanner/market"
                                        className="inline-flex items-center gap-2 px-6 py-3 bg-black dark:bg-white text-white dark:text-black font-black text-[11px] uppercase tracking-widest border-2 border-black dark:border-white shadow-[3px_3px_0px_rgba(0,0,0,0.4)] hover:bg-zinc-800 dark:hover:bg-zinc-200 transition-colors"
                                        prefetch={false}
                                    >
                                        {isAr ? "عرض التحليل" : "Open Analysis"}
                                        <ArrowRight className={`w-4 h-4 ${isAr ? 'rotate-180' : ''}`} />
                                    </Link>
                                </div>
                            </div>
                        </>
                    ) : (
                        <div className="text-center p-12 border-4 border-black dark:border-white bg-zinc-50 dark:bg-zinc-950 font-bold text-zinc-500">
                            {isAr ? "لا توجد بيانات سوق متاحة حالياً." : "No market intelligence available right now."}
                        </div>
                    )}
                </div>
            </section>

            {/* Verified track record — picks markets only (EGX/TASI) */}
            {!isGccChatOnly && (
            <section className="px-4 sm:px-6 lg:px-8 py-20 border-t-4 border-black dark:border-white bg-white dark:bg-zinc-900">
                <div className="max-w-5xl mx-auto">
                    <div className="text-center mb-14">
                        <div className="inline-block border-4 border-black dark:border-white px-3 py-1.5 neobrutal-bg-green text-black font-black text-xs uppercase tracking-widest rotate-[-1deg] mb-4">
                            {isAr ? "نتائج موثقة" : "VERIFIED TRACK RECORD"}
                        </div>
                        <h2 className="text-3xl sm:text-5xl font-black text-black dark:text-white tracking-tight">
                            {isAr ? "أرقام حقيقية من المنصة — مش وعود" : "Real numbers from the platform — not promises"}
                        </h2>
                    </div>
                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 sm:gap-6">
                        {[
                            { label: isAr ? "توصية منشورة" : "Published picks", value: proof.recommendations != null ? animatedProof.recommendations.toLocaleString("en-US") : "—", tone: "text-indigo-600 dark:text-indigo-400" },
                            { label: isAr ? "نتائج مغلقة" : "Closed outcomes", value: proof.closed != null ? animatedProof.closed.toLocaleString("en-US") : "—", tone: "text-black dark:text-white" },
                            { label: isAr ? "معدل النجاح" : "Win rate", value: proof.win_rate != null ? `${animatedProof.win_rate}%` : "—", tone: "text-emerald-600 dark:text-emerald-400" },
                        ].map((card) => (
                            <div key={card.label} data-reveal className="landing-reveal border-4 border-black dark:border-white bg-zinc-50 dark:bg-zinc-950 p-5 sm:p-6 shadow-[5px_5px_0px_rgba(0,0,0,1)] dark:shadow-[5px_5px_0px_rgba(255,255,255,1)]">
                                <div className={`text-3xl sm:text-4xl font-black font-mono ${card.tone}`}>{card.value}</div>
                                <div className="mt-2 text-[11px] font-black uppercase tracking-wider text-zinc-600 dark:text-zinc-400 leading-tight">{card.label}</div>
                            </div>
                        ))}
                    </div>
                    <p className="mt-8 text-center text-[11px] sm:text-xs font-bold text-zinc-500 leading-relaxed max-w-3xl mx-auto">
                        {isAr
                            ? "الأرقام محسوبة من التوصيات المنشورة على المنصة، وتُحدَّث تلقائياً. الأداء السابق لا يضمن النتائج المستقبلية."
                            : "Numbers are computed from recommendations published on the platform and refreshed automatically. Past performance does not guarantee future results."}
                    </p>
                </div>
            </section>
            )}

            {/* How It Works Section */}
            <section className="px-4 sm:px-6 lg:px-8 py-20 border-t-4 border-black dark:border-white bg-zinc-50 dark:bg-zinc-950">
                <div className="max-w-6xl mx-auto">
                    <div className="text-center mb-20">
                        <div className="inline-block border-4 border-black dark:border-white px-3 py-1.5 neobrutal-bg-pink text-black dark:text-black font-black text-xs uppercase tracking-widest rotate-[-1deg] mb-4">
                            {isAr ? "آلية العمل" : "SIMPLE WORKFLOW"}
                        </div>
                        <h2 className="text-3xl sm:text-5xl font-black text-black dark:text-white tracking-tight">
                            {isAr ? "كيف تعمل المنصة؟" : "How It Works"}
                        </h2>
                    </div>

                    <div className="grid grid-cols-1 md:grid-cols-2 gap-12 md:gap-8 pt-6 max-w-4xl mx-auto">
                        {steps.map((step) => (
                            <div
                                key={step.n}
                                data-reveal className="landing-reveal border-4 border-black dark:border-white p-8 flex flex-col bg-white dark:bg-zinc-950 relative mt-6 md:mt-0 shadow-[6px_6px_0px_rgba(0,0,0,1)] dark:shadow-[6px_6px_0px_rgba(255,255,255,1)] hover:translate-x-[-2px] hover:translate-y-[-2px] hover:shadow-[8px_8px_0px_rgba(0,0,0,1)] dark:hover:shadow-[8px_8px_0px_rgba(255,255,255,1)] transition-all duration-200 cursor-pointer"
                            >
                                <div className={`absolute -top-7 -start-6 w-14 h-14 border-4 border-black dark:border-white ${step.colorClass} flex items-center justify-center font-black text-2xl text-black shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_rgba(255,255,255,1)]`}>
                                    {step.n}
                                </div>
                                <h3 className="text-xl sm:text-2xl font-black text-black dark:text-white mt-4 mb-3 tracking-tight">
                                    {step.title}
                                </h3>
                                <p className="text-sm sm:text-base text-zinc-700 dark:text-zinc-300 leading-relaxed font-bold">
                                    {step.desc}
                                </p>
                            </div>
                        ))}
                    </div>
                </div>
            </section>

            {/* Core Features Grid */}
            <section className="px-4 sm:px-6 lg:px-8 py-20 border-t-4 border-black dark:border-white bg-white dark:bg-zinc-900">
                <div className="max-w-6xl mx-auto">
                    <div className="text-center mb-16">
                        <div className="inline-block border-4 border-black dark:border-white px-3 py-1.5 neobrutal-bg-green text-black dark:text-black font-black text-xs uppercase tracking-widest rotate-[1.5deg] mb-4">
                            {isAr ? "الميزات والخصائص" : "FEATURES SUMMARY"}
                        </div>
                        <h2 className="text-3xl sm:text-5xl font-black text-black dark:text-white tracking-tight">
                            {isAr ? "المميزات الرئيسية المتاحة" : "Core Trading Features"}
                        </h2>
                    </div>

                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-8 sm:gap-10">
                        {features.map((feat) => (
                            <div
                                key={feat.title}
                                data-reveal className="landing-reveal border-4 border-black dark:border-white p-6 sm:p-8 bg-white dark:bg-zinc-950 flex gap-6 shadow-[6px_6px_0px_rgba(0,0,0,1)] dark:shadow-[6px_6px_0px_rgba(255,255,255,1)] hover:translate-x-[-2px] hover:translate-y-[-2px] hover:shadow-[8px_8px_0px_rgba(0,0,0,1)] dark:hover:shadow-[8px_8px_0px_rgba(255,255,255,1)] transition-all duration-200 cursor-pointer"
                            >
                                <div className={`w-14 h-14 border-4 border-black dark:border-white ${feat.colorClass} flex items-center justify-center text-black dark:text-black shrink-0 shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_rgba(255,255,255,1)]`}>
                                    <feat.icon className="w-7 h-7 text-black dark:text-black" />
                                </div>
                                <div className="min-w-0 flex-1">
                                    <h3 className="text-lg sm:text-xl font-black text-black dark:text-white mb-2 tracking-tight">
                                        {feat.title}
                                    </h3>
                                    <p className="text-sm sm:text-base text-zinc-600 dark:text-zinc-400 leading-relaxed font-bold">
                                        {feat.desc}
                                    </p>
                                </div>
                            </div>
                        ))}
                    </div>
                </div>
            </section>

            {/* Compact pricing teaser. Three Pro durations straight from the
                cached public config; the full comparison stays on /pricing. */}
            {pricingPlans.length > 0 && (
                <section id="pricing" className="px-4 sm:px-6 lg:px-8 py-20 border-t-4 border-black dark:border-white bg-zinc-50 dark:bg-zinc-950">
                    <div className="max-w-5xl mx-auto">
                        <div className="text-center mb-12">
                            <div className="inline-block border-4 border-black dark:border-white px-3 py-1.5 neobrutal-bg-orange text-black font-black text-xs uppercase tracking-widest rotate-[1deg] mb-4">
                                {isAr ? "الاشتراك" : "PRICING"}
                            </div>
                            <h2 className="text-3xl sm:text-5xl font-black text-black dark:text-white tracking-tight">
                                {isAr ? "اختار مدة الاشتراك اللي تناسبك" : "Pick the Pro duration that suits you"}
                            </h2>
                            <p className="mt-3 text-sm sm:text-base font-bold text-zinc-600 dark:text-zinc-400">
                                {isAr
                                    ? "كل باقات Pro بتفتح نفس المميزات — الفرق في المدة والسعر."
                                    : "Every Pro plan unlocks the same features — only the duration and price differ."}
                            </p>
                        </div>

                        <div className="grid grid-cols-1 sm:grid-cols-3 gap-5">
                            {pricingPlans.map((plan) => (
                                <div key={plan.id} data-reveal className="landing-reveal border-4 border-black dark:border-white bg-white dark:bg-zinc-900 p-6 flex flex-col shadow-[5px_5px_0px_rgba(0,0,0,1)] dark:shadow-[5px_5px_0px_rgba(255,255,255,1)]">
                                    <div className="text-xs font-black uppercase tracking-widest text-zinc-500">{plan.label}</div>
                                    <div className="mt-3 flex items-baseline gap-1.5">
                                        <span className="text-4xl font-black font-mono text-black dark:text-white">{plan.price}</span>
                                        <span className="text-sm font-black text-zinc-500">{currencyLabel}</span>
                                    </div>
                                    <div className="mt-1 text-xs font-bold text-zinc-500">{plan.period}</div>
                                    {plan.badge && (
                                        <div className="mt-3 self-start border-2 border-black dark:border-white bg-amber-300 px-2 py-0.5 text-[10px] font-black uppercase text-black">
                                            {plan.badge}
                                        </div>
                                    )}
                                    <Link
                                        href={`/pricing?plan=${plan.id}&market=${market}`}
                                        onClick={() => trackEvent("landing_pricing_click", { plan: plan.id })}
                                        className="mt-6 h-12 border-4 border-black dark:border-white neobrutal-bg-yellow text-black font-black uppercase tracking-wider text-xs sm:text-sm flex items-center justify-center gap-2 hover:translate-x-[-2px] hover:translate-y-[-2px] transition-transform duration-100"
                                        prefetch={false}
                                    >
                                        {isAr ? "اختار الباقة" : "Choose plan"}
                                        <ArrowRight className={`w-4 h-4 ${isAr ? "rotate-180" : ""}`} />
                                    </Link>
                                </div>
                            ))}
                        </div>

                        <div className="mt-8 text-center space-y-3">
                            <Link
                                href={`/pricing?market=${market}`}
                                onClick={() => trackEvent("landing_pricing_click", { plan: "all" })}
                                className="inline-block text-sm font-black uppercase tracking-wider text-indigo-600 dark:text-indigo-400 hover:underline"
                                prefetch={false}
                            >
                                {isAr ? "شوف المقارنة الكاملة والتفاصيل ←" : "See the full comparison →"}
                            </Link>
                            <p className="text-[11px] sm:text-xs font-bold text-zinc-500">
                                {isAr
                                    ? "فيه باقة مجانية تبدأ بيها من غير كارت. الدفع عبر EasyKash."
                                    : "A free plan is available with no card. Payments via EasyKash."}
                            </p>
                        </div>
                    </div>
                </section>
            )}

            {/* Final CTA Banner */}
            <section className="px-4 sm:px-6 lg:px-8 py-20 border-t-4 border-black dark:border-white bg-zinc-50 dark:bg-zinc-950">
                <div className="max-w-4xl mx-auto">
                    <div className="border-4 border-black dark:border-white bg-[#fb923c] dark:bg-amber-500 p-8 sm:p-16 text-center relative overflow-hidden shadow-[8px_8px_0px_rgba(0,0,0,1)] dark:shadow-[8px_8px_0px_rgba(255,255,255,1)] hover:translate-x-[-2px] hover:translate-y-[-2px] hover:shadow-[10px_10px_0px_rgba(0,0,0,1)] dark:hover:shadow-[10px_10px_0px_rgba(255,255,255,1)] transition-all duration-200 cursor-pointer">
                        {/* Interactive decorative badges */}
                        <div className="absolute top-6 right-6 border-4 border-black px-4 py-1.5 neobrutal-bg-yellow font-black text-[11px] uppercase tracking-widest rotate-6 hidden sm:block shadow-[3px_3px_0px_rgba(0,0,0,1)]">
                            100% FREE
                        </div>
                        <div className="absolute bottom-6 left-6 border-4 border-black px-4 py-1.5 neobrutal-bg-cyan font-black text-[11px] uppercase tracking-widest -rotate-6 hidden sm:block shadow-[3px_3px_0px_rgba(0,0,0,1)]">
                            {isSaudi ? "TASI SIGNALS" : isQatar ? "QSE DISCLOSURES" : isUae ? "UAE DISCLOSURES" : "EGX SIGNALS"}
                        </div>

                        <div className="w-16 h-16 border-4 border-black neobrutal-bg-yellow flex items-center justify-center mx-auto mb-6 shadow-[4px_4px_0px_rgba(0,0,0,1)]">
                            <Zap className="w-8 h-8 text-black" />
                        </div>

                        <h2 className="text-3xl sm:text-5xl font-black text-black mb-4 tracking-tighter">
                            {isAr ? "جاهز لبدء رحلة الاستثمار الذكي؟" : "Ready to Start Trading Smarter?"}
                        </h2>
                        
                        <p className="text-sm sm:text-lg text-black font-extrabold mb-10 max-w-xl mx-auto leading-relaxed">
                            {isGccChatOnly
                                ? (isAr
                                    ? `انضم الآن إلى منصة ${brandName} وتابع إفصاحات ${gccMarketAr} ملخصة بالذكاء الاصطناعي مع شات تحليلي مجاناً.`
                                    : `Join ${brandName} now and follow ${gccMarketEn} disclosures summarized by AI with a free analytical chat.`)
                                : isAr
                                ? `انضم الآن إلى منصة ${brandName} واستفد من التقييمات الفنية وإشارات الذكاء الاصطناعي مجاناً.`
                                : `Join ${brandName} platform now and leverage technical scanners and AI-powered signals for free today.`}
                        </p>

                        <div className="flex flex-col sm:flex-row gap-4 justify-center items-center">
                            <Link
                                href={user ? (isGccChatOnly ? `/disclosures?market=${market}` : "/scanner/backtests") : "/signup"}
                                className="h-16 px-10 border-4 border-black bg-black text-white font-black text-base sm:text-lg shadow-[4px_4px_0px_rgba(0,0,0,1)] hover:translate-x-[-2px] hover:translate-y-[-2px] hover:shadow-[6px_6px_0px_rgba(0,0,0,1)] active:translate-x-[4px] active:translate-y-[4px] active:shadow-none transition-all duration-100 cursor-pointer inline-flex items-center justify-center gap-3"
                                prefetch={false}
                            >
                                {isAr ? "ابدأ الآن مجاناً" : "Start Now For Free"}
                                <ArrowRight className={`w-5 h-5 transition-transform ${isAr ? "rotate-180" : ""}`} />
                            </Link>

                            <a
                                href={ANDROID_APK_URL}
                                download="artoro.apk"
                                onClick={() => trackApkDownload("landing_cta")}
                                className="h-16 px-8 border-4 border-black bg-emerald-400 hover:bg-emerald-300 text-black font-black text-base sm:text-lg shadow-[4px_4px_0px_rgba(0,0,0,1)] hover:translate-x-[-2px] hover:translate-y-[-2px] hover:shadow-[6px_6px_0px_rgba(0,0,0,1)] active:translate-x-[4px] active:translate-y-[4px] active:shadow-none transition-all duration-100 cursor-pointer inline-flex items-center justify-center gap-3"
                                title="تحميل تطبيق أندرويد APK"
                            >
                                <Smartphone className="w-5 h-5 text-black" />
                                <span>{isAr ? "تحميل تطبيق الأندرويد (APK)" : "Download Android App (APK)"}</span>
                            </a>
                        </div>
                    </div>
                </div>
            </section>

            {/* Mobile-only sticky action: keeps the primary CTA reachable. */}
            {showStickyCta && (
                <div className="mobile-signup-bar lg:hidden fixed inset-x-0 bottom-0 z-40 border-t-4 border-black dark:border-white bg-white dark:bg-zinc-950 px-3 py-2.5 pr-20">
                    <div className="flex items-center gap-2 max-w-xl mx-auto">
                        {!user && (
                            <button
                                type="button"
                                onClick={handleGoogleSignup}
                                disabled={googleLoading}
                                aria-label={isAr ? "ابدأ بجوجل" : "Continue with Google"}
                                className="w-12 h-12 shrink-0 border-4 border-black dark:border-white bg-white dark:bg-zinc-900 flex items-center justify-center disabled:opacity-60"
                            >
                                {googleLoading ? (
                                    <Loader2 className="w-5 h-5 animate-spin" />
                                ) : (
                                    <svg className="w-5 h-5" viewBox="0 0 24 24" aria-hidden="true">
                                        <path d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92c-.26 1.37-1.04 2.53-2.21 3.31v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.09z" fill="#4285F4" />
                                        <path d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z" fill="#34A853" />
                                        <path d="M5.84 14.09c-.22-.66-.35-1.36-.35-2.09s.13-1.43.35-2.09V7.06H2.18C1.43 8.55 1 10.22 1 12s.43 3.45 1.18 4.94l2.85-2.22.81-.63z" fill="#FBBC05" />
                                        <path d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.06l3.66 2.84c.87-2.6 3.3-4.52 6.16-4.52z" fill="#EA4335" />
                                    </svg>
                                )}
                            </button>
                        )}
                        <Link
                            href={user ? (isGccChatOnly ? `/disclosures?market=${market}` : "/scanner/backtests") : "/signup"}
                            onClick={() => trackEvent("sticky_cta_click", { signed_in: Boolean(user?.id) })}
                            className="flex-1 h-12 border-4 border-black dark:border-white neobrutal-bg-yellow text-black font-black uppercase tracking-wider text-xs sm:text-sm flex items-center justify-center gap-2"
                            prefetch={false}
                        >
                            {user ? (isGccChatOnly ? (isAr ? "افتح أحدث الإفصاحات" : "Open Latest Disclosures") : (isAr ? "افتح أفضل الأسهم" : "Open Top Stocks")) : (isAr ? "ابدأ مجاناً — بدون كارت" : "Start Free — No Card")}
                            <ArrowRight className={`w-4 h-4 ${isAr ? "rotate-180" : ""}`} />
                        </Link>
                    </div>
                </div>
            )}

            {/* Custom Animations - moved inline for simplicity */}
        </div>
    );
}
