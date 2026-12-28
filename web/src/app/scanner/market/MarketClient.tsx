"use client";

import React, { useState, useEffect, useRef, useMemo } from "react";
import { createPortal } from "react-dom";
import Link from "next/link";
import { useLanguage } from "@/contexts/LanguageContext";
import { useMarket } from "@/contexts/MarketContext";
import { buildHeatmapSnapshotFromRows } from "@/lib/heatmapSnapshot";
import { getStockHref } from "@/lib/stock-href";
import { hfPublicFetch } from "@/lib/hf-browser-client";
import {
    Loader2, RefreshCw, Landmark,
    ArrowUpRight, ArrowDownRight, AlertTriangle, AlertCircle,
    DollarSign, Activity, Layers, Search, ChevronDown, Check, X,
    Cpu, Sparkles, Newspaper, BellRing, FileText
} from "lucide-react";
import {
    ResponsiveContainer, AreaChart, Area, XAxis, YAxis, Tooltip, CartesianGrid, Bar, ComposedChart
} from "recharts";
import { MarketHealthScore, MarketBreadthStrip, DailyLiquidityUpdateCard, TopMovers } from "@/components/MarketBreadth";
import { ActiveAISignals, DailyAnalysisSummary } from "@/components/ActiveAISignals";
import BrandedPageHeader from "@/components/BrandedPageHeader";
import GlobalMetalsCharts from "@/components/GlobalMetalsCharts";
import UnusualActivity from "@/components/UnusualActivity";
import TrapDetector from "@/components/TrapDetector";
import StockLogo from "@/components/StockLogo";
import { useWatchlist } from "@/contexts/WatchlistContext";
import { getCanonicalStockName } from "@/lib/ai/stock-names";

interface MarketDataPoint {
    date: string;
    open: number;
    high: number;
    low: number;
    close: number;
    volume?: number;
}

interface MarketStatusResponse {
    egx30: MarketDataPoint[];
    egx100: MarketDataPoint[];
    usdegp: MarketDataPoint[];
    tasi?: MarketDataPoint[];
    dfm?: MarketDataPoint[];
    adx?: MarketDataPoint[];
    qse?: MarketDataPoint[];
    gold?: MarketDataPoint[];
    silver?: MarketDataPoint[];
    regime: string;
    egx30_return: number;
    reject_buys: boolean;
    updated_at: string;
}

interface TreemapBox {
    item: any;
    x: number;
    y: number;
    w: number;
    h: number;
}

const SECTOR_AR: Record<string, string> = {
    "finance": "الخدمات المالية",
    "financial services": "الخدمات المالية غير المصرفية",
    "real estate": "العقارات والتطوير العقاري",
    "construction": "البناء والتشييد",
    "materials": "المواد الخام والتعدين",
    "utilities": "المرافق والطاقة",
    "health care": "الرعاية الصحية والأدوية",
    "food & beverage": "الأغذية والمشروبات",
    "telecom": "الاتصالات وتكنولوجيا المعلومات",
    "communications": "الاتصالات وتكنولوجيا المعلومات",
    "chemicals": "الكيماويات والأسمدة",
    "industrial goods": "الصناعات التحويلية والسلع الصناعية",
    "speculative sector": "القطاع العام والمضاربة",
    "other": "أخرى",
};

const normalizeSector = (sector: string | null | undefined) => {
    const raw = String(sector || "Other").trim();
    if (!raw) return "Other";
    const s = raw.toLowerCase();
    if (s.includes("real estate") || s.includes("عقارات")) return "Real Estate";
    if (s.includes("financial") || s.includes("bank") || s.includes("investment") || s.includes("مالية") || s.includes("بنوك")) return "Financial Services";
    if (s.includes("construction") || s.includes("cement") || s.includes("building") || s.includes("بناء") || s.includes("تشييد")) return "Construction";
    if (s.includes("material") || s.includes("mining") || s.includes("steel") || s.includes("حديد") || s.includes("تعدين")) return "Materials";
    if (s.includes("utility") || s.includes("energy") || s.includes("طاقة") || s.includes("مرافق")) return "Utilities";
    if (s.includes("health") || s.includes("pharma") || s.includes("medical") || s.includes("أدوية")) return "Health Care";
    if (s.includes("food") || s.includes("beverage") || s.includes("dairy") || s.includes("أغذية") || s.includes("مشروبات")) return "Food & Beverage";
    if (s.includes("telecom") || s.includes("communication") || s.includes("technology") || s.includes("اتصالات")) return "Telecom";
    if (s.includes("chemical") || s.includes("fertilizer") || s.includes("كيماويات") || s.includes("أسمدة")) return "Chemicals";
    if (s.includes("industrial") || s.includes("manufacturing") || s.includes("paper") || s.includes("صناعات")) return "Industrial Goods";
    return raw;
};

const getHeatmapSentiment = (changePct: number, flowBias: number) => {
    if (changePct >= 1.0 && flowBias > 0.05) return "strong_accumulation";
    if (changePct > 0.0) return "accumulation";
    if (changePct <= -1.0 && flowBias < -0.05) return "strong_distribution";
    if (changePct < 0.0) return "distribution";
    return "neutral";
};

const buildHeatmapFromRows = (rows: any[] = []) => {
    const sectorGroups = new Map<string, any>();
    let totalMarketFlow = 0;
    let latestDate: string | null = null;

    for (const row of rows) {
        const close = Number(row.close || 0);
        const volume = Number(row.volume || 0);
        if (!close || !volume) continue;

        const moneyFlow = close * volume;
        const changePct = Number(row.change_pct || 0);
        const sector = normalizeSector(row.sector);
        const sectorAr = SECTOR_AR[sector.toLowerCase()] || sector;
        totalMarketFlow += moneyFlow;
        if (row.date && (!latestDate || row.date > latestDate)) latestDate = row.date;

        if (!sectorGroups.has(sector)) {
            sectorGroups.set(sector, {
                sector,
                sector_ar: sectorAr,
                money_flow: 0,
                change_pct: 0,
                market_share: 0,
                stocks_count: 0,
                stocks: [],
            });
        }

        const group = sectorGroups.get(sector);
        group.money_flow += moneyFlow;
        group.stocks_count += 1;
        group.stocks.push({
            symbol: row.symbol,
            name: row.name || row.symbol,
            close,
            volume,
            change_pct: changePct,
            money_flow: moneyFlow,
        });
    }

    const sectors = Array.from(sectorGroups.values()).map((sector) => {
        sector.stocks.sort((a: any, b: any) => b.money_flow - a.money_flow);
        const weightedChange = sector.money_flow > 0
            ? sector.stocks.reduce((sum: number, stock: any) => sum + stock.change_pct * stock.money_flow, 0) / sector.money_flow
            : 0;
        sector.change_pct = Number(weightedChange.toFixed(2));
        sector.market_share = totalMarketFlow > 0 ? Number(((sector.money_flow / totalMarketFlow) * 100).toFixed(2)) : 0;
        sector.sentiment = getHeatmapSentiment(sector.change_pct, sector.change_pct / 100);
        sector.stocks = sector.stocks.map((stock: any) => ({
            ...stock,
            weight_in_sector: sector.money_flow > 0 ? (stock.money_flow / sector.money_flow) * 100 : 0,
        }));
        return sector;
    }).sort((a, b) => b.money_flow - a.money_flow);

    return { sectors, total_market_flow: totalMarketFlow, updated_at: latestDate };
};

const getBoxColor = (val: number): { bg: string; fg: string } => {
    if (val >= 2.0) return { bg: "#047857", fg: "#ffffff" };
    if (val >= 0.5) return { bg: "#10B981", fg: "#ffffff" };
    if (val > 0.1) return { bg: "#6ee7b7", fg: "#06281b" };
    if (val < -2.0) return { bg: "#b91c1c", fg: "#ffffff" };
    if (val < -0.5) return { bg: "#EF4444", fg: "#ffffff" };
    if (val < -0.1) return { bg: "#fca5a5", fg: "#3b0808" };
    return { bg: "#a1a1aa", fg: "#18181b" };
};

const squarify = (items: any[], x: number, y: number, w: number, h: number): TreemapBox[] => {
    const total = items.reduce((s, i) => s + (i.value || 0), 0);
    if (total <= 0 || w <= 0 || h <= 0) return [];
    const area = w * h;
    const scaled = items
        .map((i) => ({ ...i, area: ((i.value || 0) / total) * area }))
        .sort((a, b) => b.area - a.area);

    const worst = (row: any[], side: number) => {
        const s = row.reduce((sum, r) => sum + r.area, 0);
        if (s <= 0 || side <= 0) return Infinity;
        const rmax = Math.max(...row.map((r) => r.area));
        const rmin = Math.min(...row.map((r) => r.area));
        return Math.max((side * side * rmax) / (s * s), (s * s) / (side * side * rmin));
    };

    const layoutRow = (row: any[], rect: { x: number; y: number; w: number; h: number }) => {
        const s = row.reduce((sum, r) => sum + r.area, 0);
        const rects: TreemapBox[] = [];
        if (rect.w >= rect.h) {
            const stripW = s / rect.h;
            let yy = rect.y;
            for (const r of row) {
                const hh = r.area / stripW;
                rects.push({ item: r, x: rect.x, y: yy, w: stripW, h: hh });
                yy += hh;
            }
            return { rects, remaining: { x: rect.x + stripW, y: rect.y, w: rect.w - stripW, h: rect.h } };
        }
        const stripH = s / rect.w;
        let xx = rect.x;
        for (const r of row) {
            const ww = r.area / stripH;
            rects.push({ item: r, x: xx, y: rect.y, w: ww, h: stripH });
            xx += ww;
        }
        return { rects, remaining: { x: rect.x, y: rect.y + stripH, w: rect.w, h: rect.h - stripH } };
    };

    const result: TreemapBox[] = [];
    let remaining = [...scaled];
    let cur = { x, y, w, h };
    let row: any[] = [];

    while (remaining.length > 0) {
        const side = Math.min(cur.w, cur.h);
        if (row.length === 0) {
            row.push(remaining[0]);
            remaining = remaining.slice(1);
            continue;
        }
        const withNew = [...row, remaining[0]];
        if (worst(withNew, side) <= worst(row, side)) {
            row = withNew;
            remaining = remaining.slice(1);
        } else {
            const { rects, remaining: rem } = layoutRow(row, cur);
            result.push(...rects);
            cur = rem;
            row = [];
        }
    }
    if (row.length > 0) {
        const { rects } = layoutRow(row, cur);
        result.push(...rects);
    }
    return result;
};

const SmartMoneyTreemap = ({ sectors, isAr, selectedSector, onSelect, currencyCode = "EGP" }: {
    sectors: any[];
    isAr: boolean;
    selectedSector: any;
    onSelect: (sec: any) => void;
    currencyCode?: string;
}) => {
    const containerRef = useRef<HTMLDivElement>(null);
    const [size, setSize] = useState({ w: 1000, h: 400 });

    useEffect(() => {
        const el = containerRef.current;
        if (!el || typeof ResizeObserver === "undefined") return;
        const ro = new ResizeObserver((entries) => {
            const cr = entries[0].contentRect;
            setSize({ w: Math.max(1, cr.width), h: Math.max(1, cr.height) });
        });
        ro.observe(el);
        return () => ro.disconnect();
    }, []);

    const boxes = useMemo(() => {
        const items = sectors
            .map((s: any) => ({
                name: s.sector,
                sector_ar: s.sector_ar,
                value: s.money_flow,
                change_pct: s.change_pct,
                market_share: s.market_share,
                sentiment: s.sentiment,
                stocks: s.stocks,
                stocks_count: s.stocks_count,
            }))
            .filter((s) => (s.value || 0) > 0);
        return squarify(items, 0, 0, size.w, size.h);
    }, [sectors, size.w, size.h]);

    if (boxes.length === 0) {
        return (
            <div className="flex flex-col items-center justify-center h-full w-full gap-3">
                <AlertTriangle className="w-8 h-8 text-zinc-600" />
                <p className="text-xs font-mono text-zinc-600 dark:text-zinc-500">{isAr ? "لا توجد سيولة لعرضها حالياً" : "No liquidity data to display"}</p>
            </div>
        );
    }

    return (
        <div ref={containerRef} className="relative w-full h-full overflow-hidden" dir="ltr">
            {boxes.map((b, i) => {
                const pct = b.item.change_pct ?? 0;
                const color = getBoxColor(pct);
                const label = isAr ? b.item.sector_ar : b.item.name;
                const isSelected = selectedSector && selectedSector.name === b.item.name;
                const showLabel = b.w > 64 && b.h > 30;
                const showDetail = b.w > 110 && b.h > 58;
                const showShare = b.w > 130 && b.h > 80;
                const moneyFlow = (b.item.value ?? 0) / 1_000_000;
                const up = pct >= 0;
                return (
                    <div
                        key={`${b.item.name}-${i}`}
                        onClick={() => onSelect({
                            name: b.item.name,
                            sector_ar: b.item.sector_ar,
                            value: b.item.value,
                            change_pct: b.item.change_pct,
                            market_share: b.item.market_share,
                            sentiment: b.item.sentiment,
                            stocks: b.item.stocks,
                        })}
                        className="absolute flex flex-col items-center justify-center text-center cursor-pointer touch-manipulation transition-all duration-500 ease-in-out hover:z-20 group"
                        style={{
                            left: b.x,
                            top: b.y,
                            width: b.w,
                            height: b.h,
                            backgroundColor: color.bg,
                            border: `${isSelected ? 4 : 2}px solid ${isSelected ? "#FFDC58" : "#18181b"}`,
                            padding: 4,
                        }}
                    >
                        {showLabel && (
                            <span
                                className="font-sans font-black uppercase select-none leading-tight truncate w-full px-1"
                                style={{ color: color.fg, fontSize: Math.min(13, b.w / 12) }}
                            >
                                {label}
                            </span>
                        )}
                        {showDetail && (
                            <span
                                className="font-mono font-black select-none leading-none mt-1"
                                style={{ color: color.fg, fontSize: Math.min(14, b.w / 11), opacity: 0.95 }}
                            >
                                {up ? "+" : ""}{Number(pct).toFixed(2)}%
                            </span>
                        )}
                        {showShare && (
                            <span
                                className="font-mono font-bold select-none leading-none mt-1.5 px-1.5 py-0.5"
                                style={{
                                    color: color.fg,
                                    fontSize: 9,
                                    backgroundColor: "rgba(0,0,0,0.15)",
                                    border: `1px solid ${color.fg}40`,
                                }}
                            >
                                {b.item.market_share ?? 0}% · {moneyFlow.toFixed(0)}M
                            </span>
                        )}
                    </div>
                );
            })}
        </div>
    );
};

const SectorRotationWheel = ({ sectors, isAr, selectedSector, onSelect }: {
    sectors: any[];
    isAr: boolean;
    selectedSector: any;
    onSelect: (sec: any) => void;
}) => {
    const { currencyCode } = useMarket();
    const size = 620;
    const cx = size / 2;
    const cy = size / 2;
    const ringRadius = 210;
    const maxFlow = Math.max(...(sectors || []).map((sector: any) => Number(sector.money_flow || 0)), 1);
    const ordered = [...(sectors || [])].sort((a: any, b: any) => String(a.sector).localeCompare(String(b.sector)));

    if (!ordered.length) {
        return (
            <div className="flex h-full min-h-[420px] flex-col items-center justify-center gap-3 border-2 border-dashed border-zinc-300 dark:border-zinc-800 text-center">
                <AlertTriangle className="h-8 w-8 text-zinc-600" />
                <p className="text-xs font-mono text-zinc-600 dark:text-zinc-500">{isAr ? "لا توجد قطاعات لعرضها حالياً" : "No sectors to display"}</p>
            </div>
        );
    }

    return (
        <div className="grid grid-cols-1 gap-5 xl:grid-cols-[1.25fr_0.75fr]">
            <div className="relative aspect-square min-h-0 overflow-hidden border-2 border-black bg-zinc-50 dark:border-zinc-800 dark:bg-zinc-950 sm:aspect-auto sm:min-h-[460px]" dir="ltr">
                <svg viewBox={`0 0 ${size} ${size}`} className="block h-full min-h-0 w-full sm:min-h-[460px]">
                    <defs>
                        <radialGradient id="wheelCore" cx="50%" cy="50%" r="50%">
                            <stop offset="0%" stopColor="#111827" stopOpacity="0.95" />
                            <stop offset="100%" stopColor="#111827" stopOpacity="0.15" />
                        </radialGradient>
                        <filter id="wheelShadow" x="-30%" y="-30%" width="160%" height="160%">
                            <feDropShadow dx="4" dy="4" stdDeviation="0" floodColor="rgba(0,0,0,0.45)" />
                        </filter>
                        <filter id="wheelTextOutline" x="-20%" y="-20%" width="140%" height="140%">
                            <feDropShadow dx="0" dy="1" stdDeviation="0.6" floodColor="rgba(0,0,0,0.85)" />
                        </filter>
                    </defs>
                    <circle cx={cx} cy={cy} r={ringRadius + 58} fill="none" stroke="currentColor" strokeOpacity="0.08" strokeWidth="2" />
                    <circle cx={cx} cy={cy} r={ringRadius} fill="none" stroke="currentColor" strokeOpacity="0.12" strokeWidth="2" strokeDasharray="8 8" />
                    <circle cx={cx} cy={cy} r="76" fill="url(#wheelCore)" stroke="#18181b" strokeWidth="4" />
                    <text x={cx} y={cy - 6} textAnchor="middle" className="fill-white text-[18px] font-black" filter="url(#wheelTextOutline)">SECTOR</text>
                    <text x={cx} y={cy + 16} textAnchor="middle" className="fill-yellow-200 text-[12px] font-black" filter="url(#wheelTextOutline)">ROTATION</text>
                    {ordered.map((sector: any, index: number) => {
                        const angle = (Math.PI * 2 * index) / ordered.length - Math.PI / 2;
                        const x = cx + Math.cos(angle) * ringRadius;
                        const y = cy + Math.sin(angle) * ringRadius;
                        const flow = Number(sector.money_flow || 0);
                        const radius = 24 + Math.sqrt(flow / maxFlow) * 42;
                        const change = Number(sector.change_pct || 0);
                        const isUp = change >= 0;
                        const isSelected = selectedSector && selectedSector.name === sector.sector;
                        const label = isAr ? sector.sector_ar : sector.sector;
                        // Adaptive font sizes based on bubble radius
                        const labelSize = Math.max(8, Math.min(13, radius / 4.2));
                        const changeSize = Math.max(7, Math.min(11, radius / 5));
                        const showChange = radius >= 30;
                        const maxLabelChars = radius < 30 ? 7 : radius < 40 ? 9 : 12;
                        const trimmedLabel = label.length > maxLabelChars ? `${label.slice(0, maxLabelChars - 1)}…` : label;
                        const labelOffset = showChange ? -4 : 4;
                        return (
                            <g key={sector.sector} onClick={() => onSelect({
                                name: sector.sector,
                                sector_ar: sector.sector_ar,
                                value: sector.money_flow,
                                change_pct: sector.change_pct,
                                market_share: sector.market_share,
                                sentiment: sector.sentiment,
                                stocks: sector.stocks,
                            })} className="cursor-pointer">
                                <line x1={cx} y1={cy} x2={x} y2={y} stroke={isUp ? "#10b981" : "#ef4444"} strokeOpacity="0.35" strokeWidth="2" className="transition-all duration-500 ease-in-out" />
                                <circle cx={x} cy={y} r={radius} fill={isUp ? "#10b981" : "#ef4444"} stroke={isSelected ? "#FFDC58" : "#18181b"} strokeWidth={isSelected ? 5 : 3} filter="url(#wheelShadow)" className="transition-all duration-500 ease-in-out" />
                                <text
                                    x={x}
                                    y={y + labelOffset}
                                    textAnchor="middle"
                                    className="fill-white font-black transition-all duration-500 ease-in-out"
                                    style={{ fontSize: labelSize, paintOrder: "stroke fill", stroke: "rgba(0,0,0,0.55)", strokeWidth: 2.4, strokeLinejoin: "round" }}
                                    filter="url(#wheelTextOutline)"
                                >
                                    {trimmedLabel}
                                </text>
                                {showChange && (
                                    <text
                                        x={x}
                                        y={y + labelOffset + labelSize + 2}
                                        textAnchor="middle"
                                        className="fill-white font-mono font-black transition-all duration-500 ease-in-out"
                                        style={{ fontSize: changeSize, paintOrder: "stroke fill", stroke: "rgba(0,0,0,0.55)", strokeWidth: 2.2, strokeLinejoin: "round" }}
                                        filter="url(#wheelTextOutline)"
                                    >
                                        {isUp ? "+" : ""}{change.toFixed(2)}%
                                    </text>
                                )}
                            </g>
                        );
                    })}
                </svg>
            </div>
            <div className="border-2 border-black bg-white dark:border-zinc-800 dark:bg-zinc-900">
                <div className={`border-b-2 border-black bg-zinc-100 px-4 py-3 dark:border-zinc-800 dark:bg-zinc-950 ${isAr ? "text-right" : "text-left"}`}>
                    <p className="text-xs font-black uppercase text-zinc-950 dark:text-white">{isAr ? "ترتيب القطاعات" : "Sector Ranking"}</p>
                    <p className="text-[10px] font-mono text-zinc-500">{isAr ? "الحجم = السيولة، اللون = الاتجاه" : "Size = liquidity, color = direction"}</p>
                </div>
                <div className="max-h-[420px] overflow-y-auto divide-y divide-zinc-200 dark:divide-zinc-800">
                    {[...ordered].sort((a: any, b: any) => Number(b.money_flow || 0) - Number(a.money_flow || 0)).map((sector: any) => {
                        const up = Number(sector.change_pct || 0) >= 0;
                        return (
                            <button
                                type="button"
                                key={sector.sector}
                                onClick={() => onSelect({ name: sector.sector, sector_ar: sector.sector_ar, value: sector.money_flow, change_pct: sector.change_pct, market_share: sector.market_share, sentiment: sector.sentiment, stocks: sector.stocks })}
                                className={`flex w-full items-center justify-between gap-3 px-4 py-3 transition-colors hover:bg-[#FFDC58]/20 ${isAr ? "flex-row-reverse text-right" : "text-left"}`}
                            >
                                <div className="min-w-0">
                                    <p className="truncate text-sm font-black text-zinc-950 dark:text-white">{isAr ? sector.sector_ar : sector.sector}</p>
                                    <p className="text-[10px] font-mono font-bold text-zinc-500">{(Number(sector.money_flow || 0) / 1_000_000).toFixed(0)}M {currencyCode}</p>
                                </div>
                                <div className={`text-sm font-mono font-black ${up ? "text-emerald-500" : "text-rose-500"}`}>
                                    {up ? "+" : ""}{Number(sector.change_pct || 0).toFixed(2)}%
                                </div>
                            </button>
                        );
                    })}
                </div>
            </div>
        </div>
    );
};

const SearchableSymbolSelect = ({ symbols, value, onChange, isAr, t }: {
    symbols: string[];
    value: string;
    onChange: (sym: string) => void;
    isAr: boolean;
    t: (k: string) => string;
}) => {
    const [open, setOpen] = useState(false);
    const [query, setQuery] = useState("");
    const ref = useRef<HTMLDivElement>(null);

    useEffect(() => {
        const handler = (e: MouseEvent) => {
            if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
        };
        document.addEventListener("mousedown", handler);
        return () => document.removeEventListener("mousedown", handler);
    }, []);

    const filtered = useMemo(() => {
        const q = query.trim().toLowerCase();
        const list = q ? symbols.filter((s) => s.toLowerCase().includes(q)) : symbols;
        return list.slice(0, 250);
    }, [symbols, query]);

    return (
        <div ref={ref} className="relative w-full sm:w-72">
            <button
                type="button"
                onClick={() => setOpen((o) => !o)}
                className={`w-full flex items-center justify-between gap-2 px-3 py-2 border-2 border-black dark:border-white bg-white dark:bg-zinc-900 text-zinc-950 dark:text-white font-mono font-bold text-xs uppercase focus:outline-none transition-all cursor-pointer ${open ? "shadow-none" : "shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:shadow-[2px_2px_0px_rgba(255,255,255,0.15)]"} ${isAr ? "flex-row-reverse" : "flex-row"}`}
            >
                <span className="flex items-center gap-2 truncate">
                    <Layers className="w-3.5 h-3.5 text-indigo-500 shrink-0" />
                    <span className="truncate">{value || t("market.select_stock")}</span>
                </span>
                <ChevronDown className={`w-4 h-4 text-zinc-500 shrink-0 transition-transform ${open ? "rotate-180" : ""}`} />
            </button>

            {open && (
                <div className="absolute z-50 mt-1 w-full border-2 border-black dark:border-white bg-white dark:bg-zinc-950 shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_rgba(255,255,255,0.15)]">
                    <div className={`relative border-b-2 border-black dark:border-zinc-800 ${isAr ? "flex-row-reverse" : "flex-row"}`}>
                        <Search className={`absolute top-1/2 -translate-y-1/2 ${isAr ? "right-2.5" : "left-2.5"} w-3.5 h-3.5 text-zinc-400 pointer-events-none`} />
                        <input
                            autoFocus
                            value={query}
                            onChange={(e) => setQuery(e.target.value)}
                            placeholder={t("market.search_symbol")}
                            className={`w-full bg-zinc-50 dark:bg-zinc-900 text-zinc-950 dark:text-white font-mono text-xs py-2.5 pr-9 pl-3 border-0 focus:outline-none placeholder:text-zinc-400 ${isAr ? "text-right" : "text-left"}`}
                        />
                        {query && (
                            <button
                                type="button"
                                onClick={() => setQuery("")}
                                className={`absolute top-1/2 -translate-y-1/2 ${isAr ? "left-2" : "right-2"} text-zinc-400 hover:text-zinc-700 dark:hover:text-zinc-200`}
                            >
                                <X className="w-3.5 h-3.5" />
                            </button>
                        )}
                    </div>

                    <div className="max-h-64 overflow-y-auto">
                        {filtered.length === 0 ? (
                            <p className="px-3 py-4 text-xs font-mono text-zinc-500 text-center">{t("market.no_results")}</p>
                        ) : (
                            filtered.map((sym) => (
                                <button
                                    key={sym}
                                    type="button"
                                    onClick={() => {
                                        onChange(sym);
                                        setOpen(false);
                                        setQuery("");
                                    }}
                                    className={`w-full flex items-center justify-between gap-2 px-3 py-2 font-mono text-xs font-bold uppercase border-b border-black/5 dark:border-white/5 transition-colors ${isAr ? "flex-row-reverse text-right" : "flex-row text-left"} ${sym === value ? "bg-indigo-500/10 text-indigo-600 dark:text-indigo-400" : "text-zinc-700 dark:text-zinc-300 hover:bg-zinc-100 dark:hover:bg-zinc-900"}`}
                                >
                                    <span className="truncate">{sym}</span>
                                    {sym === value && <Check className="w-3.5 h-3.5 shrink-0" />}
                                </button>
                            ))
                        )}
                    </div>

                    <div className={`flex items-center justify-between px-3 py-1.5 bg-zinc-50 dark:bg-zinc-900 border-t-2 border-black dark:border-zinc-800 ${isAr ? "flex-row-reverse" : "flex-row"}`}>
                        <span className="text-[9px] font-mono font-bold text-zinc-400 uppercase">
                            {filtered.length} / {symbols.length} {t("market.symbols_count")}
                        </span>
                        <button
                            type="button"
                            onClick={() => setOpen(false)}
                            className="text-[9px] font-mono font-bold text-zinc-500 hover:text-zinc-800 dark:hover:text-zinc-200 uppercase"
                        >
                            {isAr ? "إغلاق" : "Close"}
                        </button>
                    </div>
                </div>
            )}
        </div>
    );
};

const SectorDrillModal = ({ sector, isAr, t, onClose, currencyCode = "EGP", isSaudi = false, market = "egx" }: {
    sector: any;
    isAr: boolean;
    t: (k: string) => string;
    onClose: () => void;
    currencyCode?: string;
    isSaudi?: boolean;
    market?: string;
}) => {
    const [mounted, setMounted] = useState(false);
    useEffect(() => setMounted(true), []);

    useEffect(() => {
        const onKey = (e: KeyboardEvent) => {
            if (e.key === "Escape") onClose();
        };
        document.addEventListener("keydown", onKey);
        const prev = document.body.style.overflow;
        document.body.style.overflow = "hidden";
        return () => {
            document.removeEventListener("keydown", onKey);
            document.body.style.overflow = prev;
        };
    }, [onClose]);

    const pct = sector.change_pct ?? 0;
    const flow = sector.value ?? sector.money_flow ?? 0;
    const stocks = sector.stocks ?? [];
    const totalWeight = stocks.reduce((s: number, st: any) => s + (st.money_flow ?? 0), 0) || flow || 1;

    const modal = (
        <div
            className="fixed inset-0 z-[100] flex items-center justify-center p-3 sm:p-6"
            dir={isAr ? "rtl" : "ltr"}
            role="dialog"
            aria-modal="true"
        >
            <div
                className="absolute inset-0 bg-black/60 dark:bg-black/80 backdrop-blur-sm"
                onClick={onClose}
            />
            <div className="relative z-10 w-full max-w-5xl max-h-[90vh] flex flex-col border-4 border-black dark:border-white bg-white dark:bg-zinc-950 shadow-[8px_8px_0px_0px_rgba(0,0,0,1)] dark:shadow-[8px_8px_0px_0px_rgba(255,255,255,0.2)]">
                {/* Header */}
                <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 p-5 sm:p-6 border-b-4 border-black dark:border-zinc-800 bg-[#FFE600] dark:bg-[#FFE600]">
                    <div className={isAr ? "text-right" : "text-left"}>
                        <h3 className="text-lg sm:text-xl font-black text-black dark:text-black uppercase tracking-tight flex items-center gap-2">
                            <Layers className="w-5 h-5" />
                            {t("market.heatmap.drilldown_title")}{" "}
                            <span className="underline decoration-2 underline-offset-2">
                                {isAr ? sector.sector_ar : sector.name}
                            </span>
                        </h3>
                        <p className="text-[11px] font-mono font-bold text-black/70 mt-1">
                            {t("market.heatmap.drilldown_subtitle")}
                        </p>
                    </div>
                    <button
                        onClick={onClose}
                        className="self-start sm:self-auto shrink-0 w-10 h-10 border-2 border-black bg-black text-[#FFE600] flex items-center justify-center cursor-pointer active:translate-x-[1px] active:translate-y-[1px] transition-all shadow-[2px_2px_0px_rgba(0,0,0,0.4)] hover:bg-zinc-800"
                        title={t("market.heatmap.modal_close")}
                        aria-label={t("market.heatmap.modal_close")}
                    >
                        <X className="w-4 h-4" />
                    </button>
                </div>

                {/* Stats strip */}
                <div className={`flex flex-wrap items-center gap-2 sm:gap-3 px-5 sm:px-6 py-3 border-b-2 border-black dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-900 ${isAr ? "flex-row-reverse" : "flex-row"}`}>
                    <span className="text-[10px] font-black font-mono uppercase tracking-wider text-zinc-500 bg-white dark:bg-zinc-950 border-2 border-black dark:border-zinc-800 px-2.5 py-1">
                        {t("market.heatmap.share")}: <span className="text-zinc-950 dark:text-white">{sector.market_share}%</span>
                    </span>
                    <span className="text-[10px] font-black font-mono uppercase tracking-wider text-zinc-500 bg-white dark:bg-zinc-950 border-2 border-black dark:border-zinc-800 px-2.5 py-1">
                        {t("market.heatmap.flow")}: <span className="text-zinc-950 dark:text-white">{flow.toLocaleString(undefined, { maximumFractionDigits: 0 })} {currencyCode}</span>
                    </span>
                    <span className={`text-[10px] font-black font-mono uppercase tracking-wider border-2 border-black dark:border-zinc-800 px-2.5 py-1 ${pct >= 0 ? "text-emerald-700 dark:text-emerald-400 bg-emerald-500/10" : "text-rose-700 dark:text-rose-400 bg-rose-500/10"}`}>
                        {pct >= 0 ? "+" : ""}{Number(pct).toFixed(2)}%
                    </span>
                    <span className="text-[10px] font-black font-mono uppercase tracking-wider text-zinc-500 bg-white dark:bg-zinc-950 border-2 border-black dark:border-zinc-800 px-2.5 py-1">
                        {stocks.length} {t("market.heatmap.active_stocks_count")}
                    </span>
                </div>

                {/* Table */}
                <div className="overflow-auto flex-1">
                    <table className="w-full text-xs whitespace-nowrap table-auto border-collapse bg-white dark:bg-zinc-950">
                        <thead className="sticky top-0 z-10 bg-zinc-100 dark:bg-zinc-900 text-zinc-700 dark:text-zinc-300 border-b-2 border-black dark:border-zinc-800">
                            <tr>
                                <th className={`px-4 py-3 font-black text-[10px] uppercase tracking-wider ${isAr ? "text-right" : "text-left"}`}>{isAr ? "السهم" : "Symbol"}</th>
                                <th className={`px-4 py-3 font-black text-[10px] uppercase tracking-wider ${isAr ? "text-right" : "text-left"}`}>{isAr ? "الشركة" : "Company Name"}</th>
                                <th className={`px-4 py-3 font-black text-[10px] uppercase tracking-wider ${isAr ? "text-right" : "text-left"}`}>{isAr ? "السعر" : "Close Price"}</th>
                                <th className={`px-4 py-3 font-black text-[10px] uppercase tracking-wider ${isAr ? "text-right" : "text-left"}`}>{isAr ? "التغير" : "Change %"}</th>
                                <th className={`px-4 py-3 font-black text-[10px] uppercase tracking-wider ${isAr ? "text-right" : "text-left"}`}>{isAr ? "السيولة المتداولة" : "Money Flow"}</th>
                                <th className={`px-4 py-3 font-black text-[10px] uppercase tracking-wider ${isAr ? "text-right" : "text-left"}`}>{isAr ? "الوزن بالقطاع" : "Sector Weight"}</th>
                            </tr>
                        </thead>
                        <tbody className="divide-y divide-zinc-200 dark:divide-zinc-800 font-medium text-zinc-900 dark:text-zinc-100">
                            {stocks.map((st: any) => {
                                const wPct = totalWeight > 0 ? ((st.money_flow ?? 0) / totalWeight * 100) : (st.weight_in_sector ?? 0);
                                return (
                                    <tr
                                        key={st.symbol}
                                        className={`hover:bg-zinc-50 dark:hover:bg-zinc-900 transition-colors ${isAr ? "text-right" : "text-left"}`}
                                    >
                                        <td className={`px-4 py-3 font-black text-indigo-500 hover:underline ${isAr ? "text-right" : "text-left"}`}>
                                            <Link prefetch={false} href={getStockHref(st.symbol, { market, exchange: st.exchange })}>{st.symbol}</Link>
                                        </td>
                                        <td className={`px-4 py-3 text-zinc-500 dark:text-zinc-400 font-semibold truncate max-w-xs ${isAr ? "text-right" : "text-left"}`}>{st.name}</td>
                                        <td className="px-4 py-3 font-mono font-bold">{(st.close ?? 0).toFixed(2)} <span className="text-[9px] text-zinc-500">{currencyCode}</span></td>
                                        <td className={`px-4 py-3 font-mono font-bold ${(st.change_pct ?? 0) >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                                            {(st.change_pct ?? 0) >= 0 ? "+" : ""}{(st.change_pct ?? 0).toFixed(2)}%
                                        </td>
                                        <td className="px-4 py-3 font-mono text-zinc-600 dark:text-zinc-400">
                                            {(st.money_flow ?? 0).toLocaleString(undefined, { maximumFractionDigits: 0 })} <span className="text-[9px]">{currencyCode}</span>
                                        </td>
                                        <td className="px-4 py-3 font-mono text-zinc-500">
                                            <div className="flex items-center gap-2">
                                                <div className="w-16 h-1.5 bg-zinc-200 dark:bg-zinc-800">
                                                    <div className="h-full bg-indigo-500" style={{ width: `${Math.min(100, Math.max(0, wPct))}%` }} />
                                                </div>
                                                <span>{wPct.toFixed(1)}%</span>
                                            </div>
                                        </td>
                                    </tr>
                                );
                            })}
                        </tbody>
                    </table>
                    {stocks.length === 0 && (
                        <div className="flex flex-col items-center justify-center py-12 gap-2">
                            <AlertTriangle className="w-7 h-7 text-zinc-500" />
                            <p className="text-xs font-mono text-zinc-500">{isAr ? "لا توجد أسهم متاحة في هذا القطاع" : "No stocks available in this sector"}</p>
                        </div>
                    )}
                </div>

                {/* Footer */}
                <div className={`flex items-center justify-between gap-3 px-5 sm:px-6 py-3 border-t-2 border-black dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-900 ${isAr ? "flex-row-reverse" : "flex-row"}`}>
                    <span className="text-[10px] font-mono font-bold text-zinc-400 uppercase">
                        {t("market.heatmap.active_stocks_count")}: {stocks.length}
                    </span>
                    <button
                        onClick={onClose}
                        className="px-4 py-2 bg-black dark:bg-white text-[#FFE600] dark:text-black font-black text-[10px] uppercase tracking-widest border-2 border-black dark:border-white shadow-[2px_2px_0px_rgba(0,0,0,0.4)] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none transition-all cursor-pointer"
                    >
                        {t("market.heatmap.modal_close")}
                    </button>
                </div>
            </div>
        </div>
    );

    if (!mounted || typeof document === "undefined") return null;
    return createPortal(modal, document.body);
};

const HEDGE_RATING_META: Record<string, { key: string; cls: string; dot: string }> = {
    "High Protection": { key: "market.hedge_filter_high", cls: "bg-emerald-500/10 border-emerald-500 text-emerald-600 dark:text-emerald-400", dot: "bg-emerald-500" },
    "Moderate Protection": { key: "market.hedge_filter_moderate", cls: "bg-amber-500/10 border-amber-500 text-amber-600 dark:text-amber-400", dot: "bg-amber-500" },
    "Low Protection": { key: "market.hedge_filter_low", cls: "bg-zinc-500/10 border-zinc-500 text-zinc-600 dark:text-zinc-400", dot: "bg-zinc-500" },
};

const HedgeFiltersSection = ({ scan, loading, error, filter, query, isAr, t, onFilter, onQuery, onScan, onRescan, onPickSymbol }: {
    scan: any;
    loading: boolean;
    error: string | null;
    filter: "all" | "high" | "moderate" | "low";
    query: string;
    isAr: boolean;
    t: (k: string) => string;
    onFilter: (f: "all" | "high" | "moderate" | "low") => void;
    onQuery: (q: string) => void;
    onScan: () => void;
    onRescan: () => void;
    onPickSymbol: (sym: string) => void;
}) => {
    const all: any[] = scan?.symbols ?? [];

    const filtered = useMemo(() => {
        let list = all;
        if (filter === "high") list = list.filter((s) => s.rating === "High Protection");
        else if (filter === "moderate") list = list.filter((s) => s.rating === "Moderate Protection");
        else if (filter === "low") list = list.filter((s) => s.rating === "Low Protection");
        const q = query.trim().toLowerCase();
        if (q) list = list.filter((s) => String(s.symbol).toLowerCase().includes(q));
        return list;
    }, [all, filter, query]);

    const counts = useMemo(() => ({
        all: all.length,
        high: all.filter((s) => s.rating === "High Protection").length,
        moderate: all.filter((s) => s.rating === "Moderate Protection").length,
        low: all.filter((s) => s.rating === "Low Protection").length,
    }), [all]);

    const chips: { id: typeof filter; label: string; count: number }[] = [
        { id: "all", label: t("market.hedge_filter_all"), count: counts.all },
        { id: "high", label: t("market.hedge_filter_high"), count: counts.high },
        { id: "moderate", label: t("market.hedge_filter_moderate"), count: counts.moderate },
        { id: "low", label: t("market.hedge_filter_low"), count: counts.low },
    ];

    return (
        <div className="border-4 border-black dark:border-white bg-white dark:bg-zinc-950 p-6 sm:p-8 shadow-[6px_6px_0px_0px_rgba(0,0,0,1)] dark:shadow-[6px_6px_0px_0px_rgba(255,255,255,0.15)] mb-10 rounded-none font-sans">
            <div className={`flex flex-col md:flex-row md:items-center justify-between gap-4 mb-5 border-b-4 border-black dark:border-zinc-800 pb-4 ${isAr ? "flex-row-reverse" : "flex-row"}`}>
                <div className={isAr ? "text-right" : "text-left"}>
                    <h3 className="text-xl sm:text-2xl font-black text-zinc-950 dark:text-white uppercase tracking-tight flex items-center gap-2">
                        <DollarSign className="w-5 h-5 text-indigo-500" />
                        {t("market.hedge_filters_title")}
                    </h3>
                    <p className="text-xs font-semibold text-zinc-500 dark:text-zinc-400 mt-1 max-w-xl">
                        {t("market.hedge_filters_desc")}
                    </p>
                </div>
                <button
                    onClick={() => (all.length > 0 ? onRescan() : onScan())}
                    disabled={loading}
                    className={`self-start md:self-auto shrink-0 px-4 py-2.5 bg-black dark:bg-white text-[#FFE600] dark:text-black font-black text-[10px] uppercase tracking-widest border-2 border-black dark:border-white shadow-[3px_3px_0px_rgba(0,0,0,0.4)] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none transition-all cursor-pointer flex items-center gap-2 ${loading ? "opacity-60 cursor-wait" : "hover:bg-zinc-800 dark:hover:bg-zinc-200"}`}
                >
                    {loading ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <RefreshCw className="w-3.5 h-3.5" />}
                    {all.length > 0 ? t("market.hedge_rescan") : t("market.hedge_scan")}
                </button>
            </div>

            {/* Filter chips + search */}
            <div className={`flex flex-col lg:flex-row gap-3 mb-5 ${isAr ? "lg:flex-row-reverse" : "lg:flex-row"}`}>
                <div className={`flex flex-wrap gap-2 ${isAr ? "flex-row-reverse" : "flex-row"}`}>
                    {chips.map((c) => (
                        <button
                            key={c.id}
                            onClick={() => onFilter(c.id)}
                            disabled={all.length === 0 && c.id !== "all"}
                            className={`px-3 py-2 text-[11px] font-black uppercase tracking-wider border-2 transition-all cursor-pointer flex items-center gap-2 ${
                                filter === c.id
                                    ? "bg-indigo-600 border-indigo-600 text-white shadow-[2px_2px_0px_rgba(99,102,241,0.4)]"
                                    : "bg-white dark:bg-zinc-900 border-black dark:border-zinc-700 text-zinc-700 dark:text-zinc-300 hover:bg-zinc-100 dark:hover:bg-zinc-800"
                            } ${all.length === 0 && c.id !== "all" ? "opacity-40 cursor-not-allowed" : ""}`}
                        >
                            {c.label}
                            <span className={`px-1.5 py-0.5 text-[9px] font-mono ${filter === c.id ? "bg-white/20" : "bg-zinc-100 dark:bg-zinc-800"}`}>{c.count}</span>
                        </button>
                    ))}
                </div>
                <div className={`relative lg:w-64 ${isAr ? "lg:mr-auto" : "lg:ml-auto"}`}>
                    <Search className={`absolute top-1/2 -translate-y-1/2 ${isAr ? "right-2.5" : "left-2.5"} w-3.5 h-3.5 text-zinc-400 pointer-events-none`} />
                    <input
                        value={query}
                        onChange={(e) => onQuery(e.target.value)}
                        placeholder={t("market.search_symbol")}
                        disabled={all.length === 0}
                        className={`w-full bg-zinc-50 dark:bg-zinc-900 text-zinc-950 dark:text-white font-mono text-xs py-2.5 ${isAr ? "pr-9 pl-3 text-right" : "pl-9 pr-3 text-left"} border-2 border-black dark:border-zinc-700 focus:outline-none focus:border-indigo-500 placeholder:text-zinc-400 disabled:opacity-40`}
                    />
                </div>
            </div>

            {/* Body */}
            {loading ? (
                <div className="flex flex-col items-center justify-center py-16 gap-3 border-2 border-dashed border-zinc-300 dark:border-zinc-800">
                    <Loader2 className="w-8 h-8 animate-spin text-indigo-500" />
                    <p className="text-xs font-mono text-zinc-500">{t("market.hedge_scan_loading")}</p>
                </div>
            ) : error ? (
                <div className="flex flex-col items-center justify-center py-12 gap-3 text-center border-2 border-dashed border-rose-300 dark:border-rose-900">
                    <AlertTriangle className="w-8 h-8 text-rose-500" />
                    <p className="text-xs font-mono text-zinc-500">{error}</p>
                    <button onClick={onScan} className="px-4 py-2 bg-indigo-600 text-white font-bold text-xs uppercase hover:bg-indigo-700 transition-colors">
                        {t("market.hedge_scan")}
                    </button>
                </div>
            ) : all.length === 0 ? (
                <div className="flex flex-col items-center justify-center py-14 gap-4 text-center border-2 border-dashed border-zinc-300 dark:border-zinc-800">
                    <Layers className="w-10 h-10 text-zinc-400" />
                    <p className="text-xs font-mono text-zinc-500 max-w-md">{isAr ? "اضغط \"افحص السوق\" لحساب تصنيفات التحوط لكل أسهم البورصة المصرية دفعة واحدة." : "Click \"Scan Market\" to compute hedge ratings for every EGX stock at once."}</p>
                    <button onClick={onScan} className="px-5 py-2.5 bg-indigo-600 text-white font-black text-xs uppercase tracking-widest hover:bg-indigo-700 transition-colors flex items-center gap-2">
                        <DollarSign className="w-4 h-4" />
                        {t("market.hedge_scan")}
                    </button>
                </div>
            ) : filtered.length === 0 ? (
                <div className="flex flex-col items-center justify-center py-12 gap-2 border-2 border-dashed border-zinc-300 dark:border-zinc-800">
                    <AlertTriangle className="w-7 h-7 text-zinc-500" />
                    <p className="text-xs font-mono text-zinc-500">{t("market.hedge_empty")}</p>
                </div>
            ) : (
                <div className="overflow-x-auto border-2 border-black dark:border-zinc-800 shadow-[3px_3px_0px_rgba(0,0,0,1)] dark:shadow-[3px_3px_0px_rgba(255,255,255,0.15)] max-h-[420px] overflow-y-auto">
                    <table className="w-full text-xs whitespace-nowrap table-auto border-collapse bg-white dark:bg-zinc-950">
                        <thead className="sticky top-0 z-10 bg-zinc-100 dark:bg-zinc-900 text-zinc-700 dark:text-zinc-300 border-b-2 border-black dark:border-zinc-800">
                            <tr>
                                <th className={`px-4 py-3 font-black text-[10px] uppercase tracking-wider ${isAr ? "text-right" : "text-left"}`}>{t("market.hedge_col_symbol")}</th>
                                <th className={`px-4 py-3 font-black text-[10px] uppercase tracking-wider ${isAr ? "text-right" : "text-left"}`}>{t("market.hedge_col_usd")}</th>
                                <th className={`px-4 py-3 font-black text-[10px] uppercase tracking-wider ${isAr ? "text-right" : "text-left"}`}>{t("market.hedge_col_gold")}</th>
                                <th className={`px-4 py-3 font-black text-[10px] uppercase tracking-wider ${isAr ? "text-right" : "text-left"}`}>{t("market.hedge_col_rating")}</th>
                                <th className={`px-4 py-3 font-black text-[10px] uppercase tracking-wider ${isAr ? "text-right" : "text-left"}`}>{isAr ? "إجراء" : "Action"}</th>
                            </tr>
                        </thead>
                        <tbody className="divide-y divide-zinc-200 dark:divide-zinc-800 font-medium text-zinc-900 dark:text-zinc-100">
                            {filtered.map((s) => {
                                const meta = HEDGE_RATING_META[s.rating] ?? HEDGE_RATING_META["Low Protection"];
                                return (
                                    <tr key={s.symbol} className={`hover:bg-zinc-50 dark:hover:bg-zinc-900 transition-colors ${isAr ? "text-right" : "text-left"}`}>
                                        <td className={`px-4 py-3 font-black text-indigo-500 ${isAr ? "text-right" : "text-left"}`}>{s.symbol}</td>
                                        <td className="px-4 py-3 font-mono font-bold">
                                            <span className={(s.corr_usd_parallel ?? 0) >= 0.3 ? "text-emerald-500" : (s.corr_usd_parallel ?? 0) >= 0 ? "text-amber-500" : "text-rose-500"}>
                                                {(s.corr_usd_parallel ?? 0) >= 0 ? "+" : ""}{Number(s.corr_usd_parallel ?? 0).toFixed(2)}
                                            </span>
                                        </td>
                                        <td className="px-4 py-3 font-mono font-bold">
                                            <span className={(s.corr_gold ?? 0) >= 0.3 ? "text-emerald-500" : (s.corr_gold ?? 0) >= 0 ? "text-amber-500" : "text-rose-500"}>
                                                {(s.corr_gold ?? 0) >= 0 ? "+" : ""}{Number(s.corr_gold ?? 0).toFixed(2)}
                                            </span>
                                        </td>
                                        <td className="px-4 py-3">
                                            <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 text-[10px] font-black uppercase tracking-wider border-2 ${meta.cls}`}>
                                                <span className={`w-2 h-2 ${meta.dot}`} />
                                                {t(meta.key)}
                                            </span>
                                        </td>
                                        <td className="px-4 py-3">
                                            <button
                                                onClick={() => onPickSymbol(s.symbol)}
                                                className="px-2.5 py-1 text-[10px] font-black uppercase tracking-wider border-2 border-black dark:border-zinc-700 bg-white dark:bg-zinc-900 hover:bg-indigo-600 hover:text-white hover:border-indigo-600 transition-colors cursor-pointer"
                                            >
                                                {isAr ? "حلّل" : "Analyze"}
                                            </button>
                                        </td>
                                    </tr>
                                );
                            })}
                        </tbody>
                    </table>
                </div>
            )}
            {scan?.updated_at && all.length > 0 && !loading && (
                <p className={`mt-3 text-[10px] font-mono text-zinc-400 ${isAr ? "text-right" : "text-left"}`}>
                    {t("market.last_updated")} {new Date(scan.updated_at).toLocaleString(isAr ? "ar-EG" : "en-US")}
                </p>
            )}
        </div>
    );
};

const formatMonth = (m: string, isAr: boolean) => {
    try {
        const [y, mo] = m.split("-");
        const date = new Date(Number(y), Number(mo) - 1, 1);
        return date.toLocaleDateString(isAr ? "ar-EG" : "en-US", { month: "short", year: "2-digit" });
    } catch {
        return m;
    }
};

const flowM = (v: number) => (Math.abs(v) / 1_000_000).toFixed(0);

const MoneyFlowTimeline = ({ data, loading, error, isAr, t, onRefresh, dailyFrames, onSelectDay, currencyCode = "EGP" }: {
    data: any;
    loading: boolean;
    error: string | null;
    isAr: boolean;
    t: (k: string) => string;
    onRefresh: () => void;
    dailyFrames: any[];
    onSelectDay: (frame: any) => void;
    currencyCode?: string;
}) => {
    const [selMonth, setSelMonth] = useState<string | null>(null);

    if (loading) {
        return (
            <div className="flex flex-col items-center justify-center py-12 gap-3 border-2 border-dashed border-zinc-300 dark:border-zinc-800">
                <Loader2 className="w-7 h-7 animate-spin text-[#FFDC58]" />
                <p className="text-xs font-mono text-zinc-500">{isAr ? "جاري تحميل خط سير السيولة..." : "Loading liquidity timeline..."}</p>
            </div>
        );
    }
    if (error) {
        return (
            <div className="flex flex-col items-center justify-center py-10 gap-2 border-2 border-dashed border-rose-300 dark:border-rose-900 text-center">
                <AlertTriangle className="w-7 h-7 text-rose-500" />
                <p className="text-xs font-mono text-zinc-500">{error}</p>
            </div>
        );
    }
    if (!data || !data.monthly || data.monthly.length === 0) {
        return (
            <div className="flex flex-col items-center justify-center py-10 gap-2 border-2 border-dashed border-zinc-300 dark:border-zinc-800 text-center">
                <AlertTriangle className="w-7 h-7 text-zinc-500" />
                <p className="text-xs font-mono text-zinc-500">{isAr ? "لا توجد بيانات متاحة" : "No timeline data available"}</p>
            </div>
        );
    }

    const monthly: any[] = data.monthly;
    const sectors: any[] = data.sectors ?? [];
    const maxFlow = Math.max(...monthly.map((m) => m.total_flow || 0), 1);
    const activeMonth = selMonth ?? monthly[monthly.length - 1].month;
    const activeData = monthly.find((m) => m.month === activeMonth) ?? monthly[monthly.length - 1];

    // Build per-sector net for the active month (sorted)
    const sectorNets = sectors
        .map((sec) => {
            const s = (sec.series ?? []).find((x: any) => x.month === activeMonth);
            return {
                sector: sec.sector,
                sector_ar: sec.sector_ar,
                total_flow: sec.total_flow,
                flow: s?.flow ?? 0,
                net: s?.net ?? 0,
            };
        })
        .sort((a, b) => b.net - a.net);
    const inflowSectors = sectorNets.filter((s) => s.net > 0);
    const outflowSectors = sectorNets.filter((s) => s.net < 0).reverse();

    return (
        <div className="border-4 border-black dark:border-white bg-white dark:bg-zinc-950 shadow-[3px_3px_0px_rgba(0,0,0,1)] dark:shadow-[3px_3px_0px_rgba(255,255,255,0.15)]">
            {/* Header */}
            <div className={`flex flex-wrap items-center justify-between gap-2 px-3 sm:px-4 py-3 bg-[#FFDC58] ${isAr ? "flex-row-reverse" : "flex-row"}`}>
                <h4 className="text-xs font-black text-black uppercase tracking-wider flex items-center gap-2">
                    <Activity className="w-4 h-4" />
                    {t("market.heatmap.timeline_title")}
                </h4>
                <button
                    onClick={onRefresh}
                    disabled={loading}
                    className={`shrink-0 inline-flex items-center gap-1 px-2 py-1 text-[9px] font-black uppercase border-2 border-black bg-black text-[#FFDC58] active:translate-x-[1px] active:translate-y-[1px] transition-all cursor-pointer ${loading ? "opacity-60 cursor-wait" : "hover:bg-zinc-800"}`}
                >
                    {loading ? <Loader2 className="w-3 h-3 animate-spin" /> : <RefreshCw className="w-3 h-3" />}
                    {isAr ? "تحديث" : "Refresh"}
                </button>
            </div>

            <div className="min-w-0 p-3 sm:p-5 space-y-5">
                <div>
                    <div className={`flex flex-wrap items-baseline justify-between gap-x-2 gap-y-1 mb-3 ${isAr ? "flex-row-reverse" : "flex-row"}`}>
                        <span className="text-xs font-black text-zinc-950 dark:text-white uppercase tracking-wider">{isAr ? "سيولة السوق اليومية — اضغط لعرض خريطة اليوم" : "Daily Market Liquidity — click a day to open its heatmap"}</span>
                        <span className="text-[10px] font-mono text-zinc-400">{dailyFrames.length} {isAr ? "جلسة" : "sessions"}</span>
                    </div>
                    {dailyFrames.length ? <div className={`flex items-end gap-1 h-36 overflow-x-auto border-b-2 border-black dark:border-zinc-800 pb-1 ${isAr ? "flex-row-reverse" : "flex-row"}`}>
                        {dailyFrames.map((frame) => {
                            const total = Number(frame.total_market_flow || 0);
                            const max = Math.max(...dailyFrames.map((x) => Number(x.total_market_flow || 0)), 1);
                            return <button key={frame.date} title={`${frame.date} · ${flowM(total)}M ${currencyCode}`} onClick={() => onSelectDay(frame)} className="group min-w-5 flex-1 h-full flex flex-col items-center justify-end gap-1 cursor-pointer">
                                <span className="hidden group-hover:block text-[8px] font-mono text-zinc-500">{flowM(total)}M</span>
                                <div className="w-full bg-[#FFDC58] border-x border-t border-black/50 hover:bg-rose-500 transition-colors" style={{height:`${Math.max(3,total/max*100)}%`}} />
                                <span className="text-[8px] whitespace-nowrap text-zinc-500">{String(frame.date).slice(5)}</span>
                            </button>;
                        })}
                    </div> : <p className="text-xs text-zinc-500 py-4">{isAr ? "لا تتوفر لقطات سيولة يومية لهذه الفترة" : "No daily liquidity snapshots are available for this period"}</p>}
                </div>
                {/* 1. Simple Bar Chart — total market liquidity per month */}
                <div>
                    <div className={`flex flex-wrap items-baseline justify-between gap-x-2 gap-y-1 mb-3 ${isAr ? "flex-row-reverse" : "flex-row"}`}>
                        <span className="text-xs font-black text-zinc-950 dark:text-white uppercase tracking-wider">{t("market.heatmap.timeline_total_market")}</span>
                        <span className="text-[10px] font-mono text-zinc-400">{monthly.length} {isAr ? "شهر" : "months"}</span>
                    </div>
                    <div className={`flex items-end justify-between gap-1.5 sm:gap-3 h-32 border-b-2 border-black dark:border-zinc-800 pb-1 ${isAr ? "flex-row-reverse" : "flex-row"}`}>
                        {monthly.map((m) => {
                            const pct = m.total_flow > 0 ? (m.total_flow / maxFlow) * 100 : 0;
                            const isActive = m.month === activeMonth;
                            return (
                                <button
                                    key={m.month}
                                    onClick={() => setSelMonth(m.month)}
                                    className="flex-1 h-full flex flex-col items-center justify-end gap-1.5 cursor-pointer group min-w-0"
                                >
                                    {/* value label */}
                                    <span className={`text-[8px] sm:text-[9px] font-mono font-black transition-opacity ${isActive ? "text-zinc-950 dark:text-white opacity-100" : "text-zinc-400 opacity-0 group-hover:opacity-100"}`}>
                                        {flowM(m.total_flow)}M
                                    </span>
                                    {/* bar */}
                                    <div
                                        className={`w-full rounded-t-none border-2 border-b-0 transition-all duration-200 ${isActive ? "border-black dark:border-white" : "border-black/30 dark:border-white/20 group-hover:border-black dark:group-hover:border-white"}`}
                                        style={{
                                            height: `${Math.max(2, pct)}%`,
                                            backgroundColor: isActive ? "#FFDC58" : "#d4d4d8",
                                        }}
                                    />
                                </button>
                            );
                        })}
                    </div>
                    {/* month labels */}
                    <div className={`flex justify-between gap-1.5 sm:gap-3 mt-1.5 ${isAr ? "flex-row-reverse" : "flex-row"}`}>
                        {monthly.map((m) => {
                            const isActive = m.month === activeMonth;
                            return (
                                <button
                                    key={m.month}
                                    onClick={() => setSelMonth(m.month)}
                                    className={`min-w-0 flex-1 overflow-hidden text-ellipsis whitespace-nowrap text-center text-[8px] sm:text-[9px] font-mono font-black uppercase transition-colors cursor-pointer ${isActive ? "text-[#FFDC58]" : "text-zinc-400 hover:text-zinc-600 dark:hover:text-zinc-300"}`}
                                >
                                    {formatMonth(m.month, isAr)}
                                </button>
                            );
                        })}
                    </div>
                </div>

                {/* 2. Money movement for selected month */}
                <div>
                    <p className={`text-xs font-bold text-zinc-500 mb-3 ${isAr ? "text-right" : "text-left"}`}>
                        {t("market.heatmap.timeline_month_select")}
                        {" — "}
                        <span className="font-black text-zinc-950 dark:text-white">{formatMonth(activeMonth, isAr)}</span>
                    </p>

                    {inflowSectors.length === 0 && outflowSectors.length === 0 ? (
                        <div className="flex items-center justify-center py-6 border-2 border-dashed border-zinc-200 dark:border-zinc-800">
                            <p className="text-xs font-mono text-zinc-400">{t("market.heatmap.timeline_no_movement")}</p>
                        </div>
                    ) : (
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                            {/* Money entered */}
                            <div className="border-2 border-emerald-600 dark:border-emerald-600 bg-emerald-50 dark:bg-emerald-950/30">
                                <div className={`flex items-center gap-2 px-3 py-2 border-b-2 border-emerald-600 bg-emerald-600 ${isAr ? "flex-row-reverse" : "flex-row"}`}>
                                    <ArrowUpRight className="w-4 h-4 text-white shrink-0" />
                                    <span className="text-[10px] font-black uppercase text-white tracking-wider">{t("market.heatmap.timeline_inflow")}</span>
                                </div>
                                <div className="divide-y divide-emerald-200 dark:divide-emerald-900/50">
                                    {inflowSectors.length === 0 ? (
                                        <p className="px-3 py-4 text-[10px] font-mono text-zinc-400 text-center">{t("market.heatmap.timeline_neutral")}</p>
                                    ) : inflowSectors.slice(0, 4).map((s) => (
                                        <div key={s.sector} className={`flex items-center justify-between gap-2 px-3 py-2 ${isAr ? "flex-row-reverse text-right" : "flex-row text-left"}`}>
                                            <span className="text-xs font-black text-zinc-950 dark:text-white truncate">{isAr ? s.sector_ar : s.sector}</span>
                                            <span className="text-xs font-mono font-black text-emerald-600 dark:text-emerald-400 shrink-0">+{flowM(s.net)}M</span>
                                        </div>
                                    ))}
                                </div>
                            </div>

                            {/* Money exited */}
                            <div className="border-2 border-rose-600 dark:border-rose-600 bg-rose-50 dark:bg-rose-950/30">
                                <div className={`flex items-center gap-2 px-3 py-2 border-b-2 border-rose-600 bg-rose-600 ${isAr ? "flex-row-reverse" : "flex-row"}`}>
                                    <ArrowDownRight className="w-4 h-4 text-white shrink-0" />
                                    <span className="text-[10px] font-black uppercase text-white tracking-wider">{t("market.heatmap.timeline_outflow")}</span>
                                </div>
                                <div className="divide-y divide-rose-200 dark:divide-rose-900/50">
                                    {outflowSectors.length === 0 ? (
                                        <p className="px-3 py-4 text-[10px] font-mono text-zinc-400 text-center">{t("market.heatmap.timeline_neutral")}</p>
                                    ) : outflowSectors.slice(0, 4).map((s) => (
                                        <div key={s.sector} className={`flex items-center justify-between gap-2 px-3 py-2 ${isAr ? "flex-row-reverse text-right" : "flex-row text-left"}`}>
                                            <span className="text-xs font-black text-zinc-950 dark:text-white truncate">{isAr ? s.sector_ar : s.sector}</span>
                                            <span className="text-xs font-mono font-black text-rose-600 dark:text-rose-400 shrink-0">{flowM(s.net)}M</span>
                                        </div>
                                    ))}
                                </div>
                            </div>
                        </div>
                    )}
                </div>

                {/* 3. Simple sector list with trend indicators */}
                <div>
                    <div className={`flex flex-wrap items-baseline justify-between gap-x-2 gap-y-1 mb-2 ${isAr ? "flex-row-reverse" : "flex-row"}`}>
                        <span className="text-xs font-black text-zinc-950 dark:text-white uppercase tracking-wider">{isAr ? "حركة القطاعات" : "Sector Movement"}</span>
                        <span className="text-[10px] font-mono text-zinc-400">{t("market.heatmap.timeline_trend")}</span>
                    </div>
                    <div className="space-y-1">
                        {sectors.slice(0, 8).map((sec) => {
                            const series: any[] = sec.series ?? [];
                            const lastNet = series.length > 1 ? series[series.length - 1].net : 0;
                            const prevNet = series.length > 2 ? series[series.length - 2].net : 0;
                            const growing = lastNet > prevNet;
                            const declining = lastNet < prevNet;
                            const trendIcon = growing ? <ArrowUpRight className="w-3.5 h-3.5 text-emerald-500" />
                                : declining ? <ArrowDownRight className="w-3.5 h-3.5 text-rose-500" />
                                : <Activity className="w-3.5 h-3.5 text-zinc-400" />;
                            const trendLabel = growing ? t("market.heatmap.timeline_growing")
                                : declining ? t("market.heatmap.timeline_declining")
                                : t("market.heatmap.timeline_neutral");
                            const trendColor = growing ? "text-emerald-500" : declining ? "text-rose-500" : "text-zinc-400";
                            const flowPct = sec.total_flow > 0 ? (sec.total_flow / Math.max(...sectors.map((x) => x.total_flow), 1)) * 100 : 0;
                            return (
                                <div key={sec.sector} className={`flex items-center gap-3 px-3 py-2 border border-black/10 dark:border-white/10 ${isAr ? "flex-row-reverse text-right" : "flex-row text-left"}`}>
                                    <span className="text-xs font-black text-zinc-950 dark:text-white truncate min-w-0 flex-1">{isAr ? sec.sector_ar : sec.sector}</span>
                                    {/* mini flow bar */}
                                    <div className="hidden sm:block w-20 h-2.5 bg-zinc-100 dark:bg-zinc-900 shrink-0">
                                        <div className="h-full bg-[#FFDC58]" style={{ width: `${Math.max(3, flowPct)}%` }} />
                                    </div>
                                    <span className="text-[10px] font-mono font-black text-zinc-700 dark:text-zinc-300 shrink-0 w-16 text-center">{flowM(sec.total_flow)}M</span>
                                    <span className={`flex items-center gap-1 shrink-0 w-20 justify-end ${trendColor}`}>
                                        {trendIcon}
                                        <span className="text-[9px] font-black uppercase">{trendLabel}</span>
                                    </span>
                                </div>
                            );
                        })}
                    </div>
                </div>
            </div>
        </div>
    );
};

type MobileStock = { symbol: string; name: string; close: number; changePct: number; moneyFlow: number; cmf: number };

// Arabic-insensitive matching: hamza/taa-marbuta/alef-maqsura variants and
// diacritics should not hide a stock ("الاسكندريه" must find "الإسكندرية").
const normalizeSearchText = (value: string) =>
    value
        .toLowerCase()
        .replace(/[ً-ٰٟ]/g, "")
        .replace(/[إأآ]/g, "ا")
        .replace(/ة/g, "ه")
        .replace(/ى/g, "ي")
        .replace(/ؤ/g, "و")
        .replace(/ئ/g, "ي")
        .replace(/\s+/g, " ")
        .trim();

/**
 * Phone stock search with a live dropdown. Owns its query state so each
 * keystroke re-renders only this small component, never the whole market
 * page (charts, heatmap, lists) underneath it.
 */
const MobileStockSearch = React.memo(function MobileStockSearch({
    stocks,
    loading,
    isAr,
    market,
}: {
    stocks: MobileStock[];
    loading: boolean;
    isAr: boolean;
    market: string;
}) {
    const [query, setQuery] = useState("");
    const [open, setOpen] = useState(false);
    const q = normalizeSearchText(query);

    const { results, total } = useMemo(() => {
        if (!q) return { results: [] as MobileStock[], total: 0 };
        const ranked: { stock: MobileStock; rank: number }[] = [];
        for (const stock of stocks) {
            const symbol = stock.symbol.toLowerCase();
            const name = normalizeSearchText(stock.name);
            let rank = -1;
            if (symbol === q) rank = 0;
            else if (symbol.startsWith(q)) rank = 1;
            else if (name.startsWith(q)) rank = 2;
            else if (name.split(" ").some((word) => word.startsWith(q))) rank = 3;
            else if (symbol.includes(q) || name.includes(q)) rank = 4;
            if (rank >= 0) ranked.push({ stock, rank });
        }
        ranked.sort((a, b) => a.rank - b.rank || b.stock.moneyFlow - a.stock.moneyFlow);
        return { results: ranked.slice(0, 8).map((entry) => entry.stock), total: ranked.length };
    }, [stocks, q]);

    const showDropdown = open && q.length > 0;

    return (
        <div
            className="relative mb-3"
            onBlur={(event) => {
                if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setOpen(false);
            }}
        >
            <Search className="pointer-events-none absolute start-3.5 top-1/2 h-5 w-5 -translate-y-1/2 text-zinc-500" />
            <input
                type="text"
                inputMode="search"
                autoComplete="off"
                enterKeyHint="search"
                value={query}
                onChange={(event) => { setQuery(event.target.value); setOpen(true); }}
                onFocus={() => setOpen(true)}
                onKeyDown={(event) => { if (event.key === "Escape") setOpen(false); }}
                placeholder={isAr ? "ابحث باسم السهم أو الرمز" : "Search by stock name or symbol"}
                aria-label={isAr ? "ابحث باسم السهم أو الرمز" : "Search by stock name or symbol"}
                role="combobox"
                aria-expanded={showDropdown}
                aria-controls="market-stock-search-results"
                className="h-12 w-full rounded-2xl border-2 border-black bg-white ps-11 pe-11 text-sm font-bold text-black outline-none placeholder:text-zinc-500 focus:shadow-[3px_3px_0px_rgba(0,0,0,1)] dark:border-white dark:bg-zinc-900 dark:text-white dark:focus:shadow-[3px_3px_0px_rgba(255,255,255,0.35)]"
            />
            {query && (
                <button
                    type="button"
                    aria-label={isAr ? "مسح البحث" : "Clear search"}
                    onClick={() => setQuery("")}
                    className="absolute end-2 top-1/2 flex h-8 w-8 -translate-y-1/2 items-center justify-center rounded-full text-zinc-500"
                >
                    <X className="h-4 w-4" />
                </button>
            )}
            {showDropdown && (
                <div
                    id="market-stock-search-results"
                    role="listbox"
                    aria-label={isAr ? "نتائج البحث" : "Search results"}
                    className="absolute inset-x-0 top-full z-40 mt-2 overflow-hidden rounded-2xl border-2 border-black bg-white shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:border-white dark:bg-zinc-950 dark:shadow-[4px_4px_0px_rgba(255,255,255,0.25)]"
                >
                    {results.length === 0 ? (
                        <p className="px-4 py-4 text-center text-sm font-black text-zinc-500">
                            {loading
                                ? (isAr ? "جاري تحميل الأسهم..." : "Loading stocks...")
                                : (isAr ? "لا يوجد سهم مطابق لبحثك" : "No stock matches your search")}
                        </p>
                    ) : (
                        <>
                            <ul className="max-h-[46vh] divide-y divide-zinc-100 overflow-y-auto overscroll-contain dark:divide-zinc-800">
                                {results.map((stock) => (
                                    <li key={stock.symbol} role="option" aria-selected={false}>
                                        <Link
                                            prefetch={false}
                                            href={getStockHref(stock.symbol, { market })}
                                            onClick={() => setOpen(false)}
                                            className="flex items-center gap-3 px-3 py-2.5 active:bg-[#FFE600]/40"
                                        >
                                            <StockLogo symbol={stock.symbol} size="sm" className="shrink-0 rounded-xl border-2 border-black dark:border-white" />
                                            <span className="min-w-0 flex-1">
                                                <span className="block truncate text-sm font-black text-zinc-950 dark:text-white">{stock.name}</span>
                                                <span className="block font-mono text-[11px] font-bold text-zinc-500" dir="ltr">{stock.symbol}</span>
                                            </span>
                                            <span className="shrink-0 text-end" dir="ltr">
                                                <span className="block font-mono text-sm font-black text-zinc-950 dark:text-white">
                                                    {stock.close.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                                                </span>
                                                <span className={`block font-mono text-[11px] font-black ${stock.changePct >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                                                    {stock.changePct >= 0 ? "+" : ""}{stock.changePct.toFixed(2)}%
                                                </span>
                                            </span>
                                        </Link>
                                    </li>
                                ))}
                            </ul>
                            {total > results.length && (
                                <p className="border-t-2 border-black bg-[#FFE600] px-4 py-1.5 text-center text-[11px] font-black text-black dark:border-white">
                                    {isAr ? `${total} نتيجة — اكتب أكثر لتضييق البحث` : `${total} results — type more to narrow down`}
                                </p>
                            )}
                        </>
                    )}
                </div>
            )}
        </div>
    );
});

/* Mobile EGX index cards (EGX30 / EGX70 / EGX100) for the explore-market
   header. Values come from the page's existing /api/market/status payload
   (data.egx30 / data.egx100) — no extra network request. EGX70 has no
   verified data source in the system yet, so its card is a non-clickable
   "unavailable" placeholder; never substitute another index's numbers.
   Destinations: EGX30 -> /stocks/egx30 (real index page; fundamentals row
   exists with exchange=EGX). EGX100 -> /stocks directory because
   /stocks/egx100 would 404: its price/fundamentals rows are exchange=INDX
   while the stock-page snapshot only reads exchange=EGX. prefetch is off
   on both links to save Vercel quota. */
function indexSparklinePoints(points: MarketDataPoint[] | undefined): string | null {
    if (!points || points.length < 2) return null;
    const closes = [...points]
        .sort((a, b) => a.date.localeCompare(b.date))
        .slice(-14)
        .map((p) => p.close)
        .filter((v) => Number.isFinite(v) && v > 0);
    if (closes.length < 2) return null;
    const min = Math.min(...closes);
    const max = Math.max(...closes);
    const span = max - min || 1;
    return closes
        .map((v, i) => `${((i / (closes.length - 1)) * 100).toFixed(1)},${(26 - ((v - min) / span) * 22).toFixed(1)}`)
        .join(" ");
}

function MobileIndexCard({
    symbol,
    subAr,
    subEn,
    href,
    points,
    stats,
    loading,
    isAr,
    pointsLabel,
}: {
    symbol: string;
    subAr: string;
    subEn: string;
    href: string | null;
    points?: MarketDataPoint[];
    stats?: { last: number; changePct: number };
    loading: boolean;
    isAr: boolean;
    pointsLabel: string;
}) {
    const available = Boolean(stats && stats.last > 0 && points && points.length >= 2);
    const up = (stats?.changePct ?? 0) >= 0;
    const spark = available ? indexSparklinePoints(points) : null;
    const cardClass = href
        ? "block min-w-0 rounded-2xl border-2 border-black bg-white p-2.5 shadow-[3px_3px_0px_rgba(0,0,0,1)] transition-transform active:translate-x-[2px] active:translate-y-[2px] active:shadow-[1px_1px_0px_rgba(0,0,0,1)] dark:border-white dark:bg-zinc-950 dark:shadow-[3px_3px_0px_rgba(255,255,255,0.25)]"
        : "min-w-0 rounded-2xl border-2 border-dashed border-black/60 bg-zinc-100 p-2.5 shadow-[3px_3px_0px_rgba(0,0,0,0.35)] dark:border-white/50 dark:bg-zinc-900 dark:shadow-[3px_3px_0px_rgba(255,255,255,0.15)]";
    const body = (
        <>
            <p className="flex items-center gap-1.5 text-xs font-black text-zinc-950 dark:text-white">
                <span aria-hidden="true" className="h-2 w-2 shrink-0 rounded-[2px] border-[1.5px] border-black bg-[#FFE600] dark:border-white" />
                <span dir="ltr">{symbol}</span>
            </p>
            <p className="mb-1.5 mt-0.5 truncate text-[10px] font-bold text-zinc-500 dark:text-zinc-400">{isAr ? subAr : subEn}</p>
            {loading && !available ? (
                <div aria-hidden="true" className="animate-pulse space-y-1.5">
                    <div className="h-5 w-4/5 rounded bg-zinc-200 dark:bg-zinc-800" />
                    <div className="h-3.5 w-3/5 rounded bg-zinc-200 dark:bg-zinc-800" />
                    <div className="h-7 w-full rounded bg-zinc-200 dark:bg-zinc-800" />
                </div>
            ) : available && stats ? (
                <>
                    <p dir="ltr" className="text-right font-mono text-base font-black leading-tight text-zinc-950 dark:text-white">
                        {stats.last.toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 })}
                    </p>
                    <p className="text-[10px] font-extrabold text-zinc-500 dark:text-zinc-400">{pointsLabel}</p>
                    <p dir="ltr" className={`mt-0.5 text-right font-mono text-xs font-black ${up ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400"}`}>
                        {up ? "▲ +" : "▼ "}{stats.changePct.toFixed(2)}%
                    </p>
                    {spark && (
                        <svg viewBox="0 0 100 30" preserveAspectRatio="none" aria-hidden="true" className="mt-1.5 block h-7 w-full">
                            <polyline fill="none" stroke={up ? "#059669" : "#e11d48"} strokeWidth="2.5" points={spark} />
                        </svg>
                    )}
                </>
            ) : (
                <>
                    <p className="text-[13px] font-black text-zinc-500 dark:text-zinc-400">{isAr ? "غير متاح" : "Unavailable"}</p>
                    <p className="mt-0.5 text-[10px] font-bold leading-relaxed text-zinc-400 dark:text-zinc-500">
                        {isAr ? "لسه مفيش مصدر بيانات موثّق للمؤشر ده عندنا" : "No verified data source for this index yet"}
                    </p>
                </>
            )}
        </>
    );
    if (!href) {
        return (
            <article aria-disabled="true" className={cardClass}>
                {body}
            </article>
        );
    }
    return (
        <Link
            href={href}
            prefetch={false}
            aria-label={isAr ? `مؤشر ${symbol} — افتح الصفحة` : `${symbol} index — open page`}
            className={cardClass}
        >
            {body}
        </Link>
    );
}

export default function MarketClient() {
    const { t, language } = useLanguage();
    const { market, isSaudi, isUae, isQatar, isGccChatOnly, country, currencyCode, currencyLabel } = useMarket();
    const activeMarketRef = useRef(market);
    activeMarketRef.current = market;
    const isAr = language === "ar";
    const marketPageTitle = isSaudi
        ? (isAr ? "تحليل السوق السعودي (تاسي TASI)" : "Saudi Tadawul (TASI) Market Analysis")
        : isUae
        ? (isAr ? "تحليل أسواق الإمارات (دبي DFM وأبوظبي ADX)" : "UAE (DFM & ADX) Market Analysis")
        : isQatar
        ? (isAr ? "تحليل بورصة قطر (QSE)" : "Qatar Stock Exchange (QSE) Market Analysis")
        : t("market.title");
    const marketPageSubtitle = isSaudi
        ? (isAr
            ? "تحليل حركة المؤشر العام تاسي (TASI)، اتساع السوق، والسيولة المؤسسية بالريال السعودي."
            : "Analyzing TASI index trend, market breadth, and institutional liquidity in SAR.")
        : isUae
        ? (isAr
            ? "تحليل حركة مؤشري دبي وأبوظبي (DFM & ADX)، السيولة القطاعية بالدرهم الإماراتي، وحركة الذهب والفضة."
            : "Analyzing Dubai & Abu Dhabi (DFM & ADX) trends, sector liquidity in AED, and global precious metals.")
        : isQatar
        ? (isAr
            ? "تحليل حركة مؤشر بورصة قطر (QSE)، السيولة القطاعية بالريال القطري، وحركة الذهب والفضة."
            : "Analyzing Qatar Stock Exchange (QSE) trend, sector liquidity in QAR, and global precious metals.")
        : t("market.subtitle");

    useEffect(() => {
        const titleAr = isSaudi
            ? "تحليل السوق السعودي (تاسي TASI)"
            : isUae
            ? "تحليل أسواق الإمارات (DFM & ADX)"
            : isQatar
            ? "تحليل بورصة قطر (QSE)"
            : "تحليل البورصة المصرية (EGX30 & EGX100)";
        const titleEn = isSaudi
            ? "Saudi Tadawul (TASI) Market Analysis"
            : isUae
            ? "UAE (DFM & ADX) Market Analysis"
            : isQatar
            ? "Qatar (QSE) Market Analysis"
            : "EGX Market Analysis";
        document.title = `${isAr ? titleAr : titleEn} | EGX BOTS`;
    }, [isAr, isSaudi, isUae, isQatar]);

    const defaultTabForMarket = (m: string): "egx30" | "egx100" | "usdegp" | "tasi" | "dfm" | "adx" | "qse" =>
        m === "tasi" ? "tasi" : m === "uae" ? "dfm" : m === "qatar" ? "qse" : "egx30";

    const [loading, setLoading] = useState<boolean>(true);
    const [error, setError] = useState<string | null>(null);
    const [data, setData] = useState<MarketStatusResponse | null>(null);
    const [activeTab, setActiveTab] = useState<"egx30" | "egx100" | "usdegp" | "tasi" | "dfm" | "adx" | "qse">(defaultTabForMarket(market));

    const [heatmapData, setHeatmapData] = useState<any>(null);
    const [heatmapDate, setHeatmapDate] = useState<string>("");
    const [availableHeatmapDates, setAvailableHeatmapDates] = useState<string[]>([]);
    const [heatmapLoading, setHeatmapLoading] = useState<boolean>(true);
    const [heatmapError, setHeatmapError] = useState<string | null>(null);
    const [selectedSector, setSelectedSector] = useState<any>(null);
    const [drillOpen, setDrillOpen] = useState<boolean>(false);
    const [timelineData, setTimelineData] = useState<any>(null);
    const [timelineLoading, setTimelineLoading] = useState<boolean>(false);
    const [timelineError, setTimelineError] = useState<string | null>(null);
    const [timelineOpen, setTimelineOpen] = useState<boolean>(true);
    const [dailyHeatmapFrames, setDailyHeatmapFrames] = useState<any[]>([]);
    const heatmapSectionRef = useRef<HTMLDivElement>(null);

    const openDrill = (sec: any) => {
        setSelectedSector(sec);
        setDrillOpen(true);
    };

    // Macro correlation states
    const [corrSymbols, setCorrSymbols] = useState<string[]>([]);
    const [selectedCorrSymbol, setSelectedCorrSymbol] = useState<string>("FWRY");
    const [corrData, setCorrData] = useState<any>(null);
    const [corrLoading, setCorrLoading] = useState<boolean>(false);
    const [corrError, setCorrError] = useState<string | null>(null);

    // Hedge scan states
    const [hedgeScan, setHedgeScan] = useState<any>(null);
    const [hedgeLoading, setHedgeLoading] = useState<boolean>(false);
    const [hedgeError, setHedgeError] = useState<string | null>(null);
    const [hedgeFilter, setHedgeFilter] = useState<"all" | "high" | "moderate" | "low">("all");
    const [hedgeQuery, setHedgeQuery] = useState<string>("");

    // Market Breadth & AI Signals states
    const [breadthData, setBreadthData] = useState<any>(null);
    const [breadthLoading, setBreadthLoading] = useState<boolean>(true);
    const [aiSignals, setAiSignals] = useState<any[]>([]);
    const [aiSignalsLoading, setAiSignalsLoading] = useState<boolean>(true);
    const [aiSignalsGated, setAiSignalsGated] = useState<boolean>(false);
    const [aiSignalsTotal, setAiSignalsTotal] = useState<number>(0);
    const [recommendationsByDate, setRecommendationsByDate] = useState<Record<string, number>>({});
    // Phone layout: explore-style tabs on top (stocks / our analysis / our tools / pulse / news).
    const [mobileTab, setMobileTab] = useState<"stocks" | "analysis" | "tools" | "pulse" | "news">("stocks");
    const [stockFilter, setStockFilter] = useState<"traps" | "liquid" | "gainers" | "losers" | "watchlist">("traps");
    const { isSaved } = useWatchlist();

    // Phone stock search: flatten the sector heatmap payload already loaded above.
    // Memoized so the search dropdown keeps a stable array between renders.
    const mobileStocks = useMemo<MobileStock[]>(() => {
        const bySymbol = new Map<string, MobileStock>();
        for (const sector of heatmapData?.sectors || []) {
            for (const stock of sector?.stocks || []) {
                const symbol = String(stock?.symbol || "").trim().toUpperCase();
                const close = Number(stock?.close || 0);
                if (!symbol || !close) continue;
                const moneyFlow = Number(stock?.money_flow || 0);
                const existing = bySymbol.get(symbol);
                if (existing && existing.moneyFlow >= moneyFlow) continue;
                const canonical = getCanonicalStockName(symbol);
                const name = isAr
                    ? (canonical.name_ar && canonical.name_ar !== symbol ? canonical.name_ar : String(stock?.name || symbol))
                    : (canonical.name_en && canonical.name_en !== symbol ? canonical.name_en : String(stock?.name || symbol));
                bySymbol.set(symbol, { symbol, name, close, changePct: Number(stock?.change_pct || 0), moneyFlow, cmf: Number(stock?.cmf ?? stock?.cmf_20 ?? 0) });
            }
        }
        return Array.from(bySymbol.values());
    }, [heatmapData, isAr]);

    const fetchMarketStatus = async (reqMarket = market) => {
        setLoading(true);
        setError(null);
        try {
            const res = await hfPublicFetch(`/api/market/status?market=${reqMarket}`, undefined, { cacheTtlMs: 60_000 });
            if (!res.ok) {
                throw new Error(`Failed to load market data (Status ${res.status})`);
            }
            const payload: MarketStatusResponse = await res.json();
            if (activeMarketRef.current === reqMarket) setData(payload);
        } catch (err: any) {
            console.error("Error fetching market status:", err);
            if (activeMarketRef.current === reqMarket) setError(err.message || "Failed to load market data");
        } finally {
            if (activeMarketRef.current === reqMarket) setLoading(false);
        }
    };

    const fetchBreadthData = async (reqMarket = market) => {
        setBreadthLoading(true);
        try {
            const res = await hfPublicFetch(`/api/market/breadth?market=${reqMarket}`, undefined, { cacheTtlMs: 60_000, persistTtlMs: 24 * 60 * 60_000 });
            if (res.ok) {
                const data = await res.json();
                if (activeMarketRef.current === reqMarket) setBreadthData(data);
            }
        } catch (err) {
            console.error("Failed to fetch market breadth data:", err);
        } finally {
            if (activeMarketRef.current === reqMarket) setBreadthLoading(false);
        }
    };

    const fetchAISignals = async (reqMarket = market) => {
        setAiSignalsLoading(true);
        try {
            const res = await hfPublicFetch(`/api/market/ai-signals?market=${reqMarket}`, undefined, { cacheTtlMs: 60_000 });
            if (res.ok) {
                const data = await res.json();
                if (activeMarketRef.current === reqMarket) {
                    setAiSignals(data.signals || []);
                    setAiSignalsGated(Boolean(data.gated || data.is_pro === false));
                    setAiSignalsTotal(Number(data.total_open || 0));
                }
            }
        } catch (err) {
            console.error("Failed to fetch AI signals:", err);
        } finally {
            if (activeMarketRef.current === reqMarket) setAiSignalsLoading(false);
        }
    };

    const fetchRecommendationCounts = async (reqMarket = market) => {
        try {
            const res = await fetch(`/api/market/recommendation-counts?market=${reqMarket}`);
            if (!res.ok) return;
            const payload = await res.json();
            if (activeMarketRef.current === reqMarket) {
                setRecommendationsByDate(payload.daily_counts && typeof payload.daily_counts === "object" ? payload.daily_counts : {});
            }
        } catch (err) {
            console.error("Failed to fetch recommendation counts for market chart:", err);
        }
    };

    const fetchHeatmapData = async (date?: string, reqMarket = market, reqCountry = country) => {
        setHeatmapLoading(true);
        setHeatmapError(null);
        try {
            const params = new URLSearchParams({ country: reqCountry, market: reqMarket });
            if (date) {
                params.set("single_date", date);
                params.set("date", date);
            }
            const res = await hfPublicFetch(`/api/scan/sectors/heatmap?${params.toString()}`, undefined, { cacheTtlMs: 120_000, persistTtlMs: 24 * 60 * 60_000 });
            if (!res.ok) {
                throw new Error(`Failed to load heatmap data (Status ${res.status})`);
            }
            const payload = await res.json();
            
            const availableDates = Array.isArray(payload?.available_dates)
                ? payload.available_dates.map((value: unknown) => String(value)).sort()
                : Object.keys(payload?.frames_by_date || {}).sort();
            const frameDate = String(
                date || payload?.selected_date || payload?.requested_date || availableDates[availableDates.length - 1] || "",
            ).slice(0, 10);
            const rowsSnapshot = payload?.rows ? buildHeatmapSnapshotFromRows(payload.rows, frameDate) : null;
            const nextData = rowsSnapshot
                ? { ...rowsSnapshot, selected_date: frameDate, requested_date: payload?.requested_date || frameDate }
                : payload?.sectors
                    ? { ...payload, selected_date: frameDate, requested_date: payload?.requested_date || frameDate }
                    : payload?.frames_by_date?.[frameDate]
                        ? { ...payload.frames_by_date[frameDate], selected_date: frameDate, requested_date: frameDate }
                        : null;

            if (activeMarketRef.current !== reqMarket) return;
            setHeatmapData(nextData);
            setHeatmapDate(frameDate);
            setAvailableHeatmapDates(availableDates);

            if (nextData?.sectors && nextData.sectors.length > 0) {
                const first = nextData.sectors[0];
                setSelectedSector({
                    name: first.sector,
                    sector_ar: first.sector_ar,
                    value: first.money_flow,
                    change_pct: first.change_pct,
                    market_share: first.market_share,
                    sentiment: first.sentiment,
                    stocks: first.stocks,
                });
            } else {
                setSelectedSector(null);
            }
        } catch (err: any) {
            console.error("Error fetching sector heatmap:", err);
            if (activeMarketRef.current === reqMarket) setHeatmapError(err.message || "Failed to load heatmap data");
        } finally {
            if (activeMarketRef.current === reqMarket) setHeatmapLoading(false);
        }
    };

    const handleHeatmapDateChange = (nextDate: string) => {
        setHeatmapDate(nextDate);
        void fetchHeatmapData(nextDate);
    };

    const fetchTimelineData = async (forceRefresh = false, reqMarket = market, reqCountry = country) => {
        setTimelineLoading(true);
        setTimelineError(null);
        try {
            const res = await hfPublicFetch(`/api/scan/sectors/timeline?country=${encodeURIComponent(reqCountry)}&market=${reqMarket}&months=6${forceRefresh ? "&force_refresh=true" : ""}`, undefined, { cacheTtlMs: 120_000 });
            if (!res.ok) {
                throw new Error(`Failed to load timeline data (Status ${res.status})`);
            }
            const payload = await res.json();
            if (activeMarketRef.current === reqMarket) setTimelineData(payload);
        } catch (err: any) {
            console.error("Error fetching sector timeline:", err);
            if (activeMarketRef.current === reqMarket) setTimelineError(err.message || "Failed to load timeline data");
        } finally {
            if (activeMarketRef.current === reqMarket) setTimelineLoading(false);
        }
    };

    const fetchDailyHeatmapFrames = async (reqMarket = market, reqCountry = country) => {
        try {
            const dates = [...availableHeatmapDates].sort().slice(-30);
            if (dates.length < 2) return;
            const params = new URLSearchParams({ country: reqCountry, market: reqMarket, start_date: dates[0], end_date: dates[dates.length - 1] });
            const res = await hfPublicFetch(`/api/scan/sectors/heatmap?${params}`, undefined, { cacheTtlMs: 120_000, persistTtlMs: 24 * 60 * 60_000 });
            if (!res.ok) return;
            const payload = await res.json();
            if (activeMarketRef.current !== reqMarket) return;
            const frames = payload.frames_by_date || {};
            const dailyRows = Array.isArray(payload.rows) ? payload.rows : [];
            const built = dates.map((date) => {
                const snapshot = buildHeatmapSnapshotFromRows(dailyRows, date);
                return snapshot ? { ...snapshot, date } : null;
            }).filter(Boolean);
            setDailyHeatmapFrames(built.length ? built : Object.keys(frames).sort().map((date) => ({ ...frames[date], date })));
        } catch (err) {
            console.error("Failed to load daily liquidity chart data:", err);
        }
    };

    const selectLiquidityDay = (frame: any) => {
        setHeatmapDate(frame.date);
        setHeatmapData({ ...frame, selected_date: frame.date });
        const topSector = frame.sectors?.[0];
        setSelectedSector(topSector ? {
            name: topSector.sector,
            sector_ar: topSector.sector_ar,
            value: topSector.money_flow,
            change_pct: topSector.change_pct,
            market_share: topSector.market_share,
            sentiment: topSector.sentiment,
            stocks: topSector.stocks,
        } : null);
        setDrillOpen(Boolean(topSector));
        heatmapSectionRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    };

    const toggleTimeline = () => {
        const next = !timelineOpen;
        setTimelineOpen(next);
        if (next && !timelineData && !timelineLoading) {
            void fetchTimelineData();
        }
        if (next && dailyHeatmapFrames.length === 0) void fetchDailyHeatmapFrames();
    };

    const fetchCorrSymbols = async () => {
        try {
            const res = await fetch("/api/market/macro-correlation/symbols");
            if (res.ok) {
                const payload = await res.json();
                if (payload.symbols && payload.symbols.length > 0) {
                    setCorrSymbols(payload.symbols);
                    const defaultSym = payload.symbols.includes("FWRY") ? "FWRY" : payload.symbols[0];
                    setSelectedCorrSymbol(defaultSym);
                }
            }
        } catch (err) {
            console.error("Error fetching correlation symbols:", err);
        }
    };

    const fetchCorrData = async (sym: string) => {
        if (!sym) return;
        setCorrLoading(true);
        setCorrError(null);
        try {
            const res = await fetch(`/api/market/macro-correlation/data?symbol=${sym}`);
            if (!res.ok) {
                throw new Error(`Failed to fetch correlation data (Status ${res.status})`);
            }
            const payload = await res.json();
            setCorrData(payload);
        } catch (err: any) {
            console.error("Error fetching correlation data:", err);
            setCorrError(err.message || "Failed to load correlation data");
        } finally {
            setCorrLoading(false);
        }
    };

    const fetchHedgeScan = async (forceRefresh = false) => {
        setHedgeLoading(true);
        setHedgeError(null);
        try {
            const res = await fetch(`/api/market/macro-correlation/scan${forceRefresh ? "?force_refresh=true" : ""}`);
            if (!res.ok) {
                throw new Error(`Failed to run hedge scan (Status ${res.status})`);
            }
            const payload = await res.json();
            setHedgeScan(payload);
        } catch (err: any) {
            console.error("Error fetching hedge scan:", err);
            setHedgeError(err.message || "Failed to run hedge scan");
        } finally {
            setHedgeLoading(false);
        }
    };

    useEffect(() => {
        setData(null);
        setError(null);
        setBreadthData(null);
        setAiSignals([]);
        setRecommendationsByDate({});
        setHeatmapData(null);
        setAvailableHeatmapDates([]);
        setHeatmapDate("");
        setDailyHeatmapFrames([]);
        setTimelineData(null);
        setSelectedSector(null);
        setDrillOpen(false);
        setActiveTab(defaultTabForMarket(market));
        void fetchMarketStatus(market);
        void fetchHeatmapData(undefined, market, country);
        void fetchBreadthData(market);
        if (isGccChatOnly) {
            setAiSignalsLoading(false);
        } else {
            void fetchAISignals(market);
            void fetchRecommendationCounts(market);
        }
        void fetchTimelineData(false, market, country);
        if (market !== "egx") {
            setCorrSymbols([]);
            setCorrData(null);
            setCorrError(null);
            setHedgeScan(null);
            setHedgeError(null);
        } else {
            void fetchCorrSymbols();
        }
    }, [market, isSaudi, isUae, isQatar, isGccChatOnly, country]);

    useEffect(() => {
        if (timelineOpen && availableHeatmapDates.length >= 2 && dailyHeatmapFrames.length === 0) {
            void fetchDailyHeatmapFrames(market, country);
        }
    }, [availableHeatmapDates, timelineOpen, market, country]);

    useEffect(() => {
        if (market === "egx" && selectedCorrSymbol) {
            void fetchCorrData(selectedCorrSymbol);
        }
    }, [selectedCorrSymbol, market]);

    const formatDate = (dateStr: string) => {
        if (!dateStr) return "";
        try {
            const options: Intl.DateTimeFormatOptions = { month: "short", day: "numeric" };
            return new Date(dateStr).toLocaleDateString(isAr ? "ar-EG" : "en-US", options);
        } catch {
            return dateStr;
        }
    };

    const getStats = (points: MarketDataPoint[]) => {
        if (!points || points.length < 2) return { last: 0, change: 0, changePct: 0 };
        const sorted = [...points].sort((a, b) => a.date.localeCompare(b.date));
        const last = sorted[sorted.length - 1].close;
        const prev = sorted[sorted.length - 2].close;
        const change = last - prev;
        const changePct = (change / prev) * 100;
        return { last, change, changePct };
    };

    const egx30Stats = data?.egx30 && Array.isArray(data.egx30) && data.egx30.length > 0 ? getStats(data.egx30) : { last: 0, change: 0, changePct: 0 };
    const egx100Stats = data?.egx100 && Array.isArray(data.egx100) && data.egx100.length > 0 ? getStats(data.egx100) : { last: 0, change: 0, changePct: 0 };
    const usdegpStats = data?.usdegp && Array.isArray(data.usdegp) && data.usdegp.length > 0 ? getStats(data.usdegp) : { last: 0, change: 0, changePct: 0 };
    const tasiStats = data?.tasi && Array.isArray(data.tasi) && data.tasi.length > 0 ? getStats(data.tasi) : { last: 0, change: 0, changePct: 0 };
    const dfmStats = data?.dfm && Array.isArray(data.dfm) && data.dfm.length > 0 ? getStats(data.dfm) : { last: 0, change: 0, changePct: 0 };
    const adxStats = data?.adx && Array.isArray(data.adx) && data.adx.length > 0 ? getStats(data.adx) : { last: 0, change: 0, changePct: 0 };
    const qseStats = data?.qse && Array.isArray(data.qse) && data.qse.length > 0 ? getStats(data.qse) : { last: 0, change: 0, changePct: 0 };
    const effectiveTab: "egx30" | "egx100" | "usdegp" | "tasi" | "dfm" | "adx" | "qse" = isSaudi
        ? "tasi"
        : isQatar
        ? "qse"
        : isUae
        ? (activeTab === "adx" || (!(data?.dfm && data.dfm.length > 0) && Boolean(data?.adx && data.adx.length > 0)) ? "adx" : "dfm")
        : (activeTab === "egx100" || activeTab === "usdegp" ? activeTab : "egx30");
    const showRecOverlay = !isGccChatOnly && effectiveTab !== "usdegp";

    const CustomTooltip = ({ active, payload, label }: any) => {
        if (active && payload && payload.length) {
            const pricePayload = payload.find((item: any) => item.dataKey === "close");
            const recommendationPayload = payload.find((item: any) => item.dataKey === "recommendation_count");
            const val = typeof pricePayload?.value === "number" ? pricePayload.value : null;
            if (val === null) return null;
            const currentIndex = activeChartData.findIndex((point) => point.date === label);
            const prevVal = currentIndex > 0 ? activeChartData[currentIndex - 1].close : val;
            const dayChange = val - prevVal;
            const up = dayChange >= 0;
            return (
                <div className="border-2 border-black dark:border-white bg-white dark:bg-zinc-950 p-3.5 shadow-[3px_3px_0px_rgba(0,0,0,1)] dark:shadow-[3px_3px_0px_rgba(255,255,255,0.2)] font-sans text-xs space-y-1.5 min-w-[160px]" dir={isAr ? "rtl" : "ltr"}>
                    <p className="text-zinc-500 font-black font-mono border-b border-black/10 dark:border-white/10 pb-1.5">{label}</p>
                    <p className="flex items-baseline justify-between gap-3">
                        <span className="text-[10px] font-bold text-zinc-400 uppercase">{isAr ? "السعر" : "Price"}</span>
                        <span className="text-zinc-950 dark:text-white font-mono font-black text-sm">
                            {val.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                            <span className="text-[9px] text-zinc-500 dark:text-zinc-400 ml-1">{currencyCode}</span>
                        </span>
                    </p>
                    {showRecOverlay && (
                        <p className="flex items-center justify-between gap-3 border-t border-black/10 dark:border-white/10 pt-1.5">
                            <span className="text-[10px] font-bold text-zinc-400">{isAr ? "التوصيات الصادرة" : "Recommendations issued"}</span>
                            <span className="font-mono font-black text-amber-500">{Number(recommendationPayload?.value || 0)}</span>
                        </p>
                    )}
                    <p className="flex items-center justify-between gap-3">
                        <span className="text-[10px] font-bold text-zinc-400 uppercase">{isAr ? "التغير" : "Change"}</span>
                        <span className={`font-mono font-black flex items-center gap-1 ${up ? "text-emerald-500" : "text-rose-500"}`}>
                            {up ? <ArrowUpRight className="w-3 h-3" /> : <ArrowDownRight className="w-3 h-3" />}
                            {up ? "+" : ""}{dayChange.toFixed(2)}
                        </span>
                    </p>
                </div>
            );
        }
        return null;
    };

    if (loading) {
        return (
            <div className="market-shell app-page-shell mx-auto max-w-[1600px] w-full px-4 py-8 md:px-6 md:py-12 mt-2" dir={isAr ? "rtl" : "ltr"}>
                <BrandedPageHeader
                    eyebrow={isAr ? "تحليل السوق" : "MARKET ANALYSIS"}
                    title={marketPageTitle}
                    description={marketPageSubtitle}
                    compact
                />
                <div className="flex flex-col items-center justify-center min-h-[40vh] gap-4" role="status">
                <Loader2 className="w-10 h-10 animate-spin text-indigo-500" />
                <p className="text-sm font-mono text-zinc-600 dark:text-zinc-500">
                    {isSaudi
                        ? (isAr ? "جاري تحميل بيانات وتحليلات السوق السعودي (تاسي)..." : "Loading Saudi Tadawul (TASI) market data...")
                        : isUae
                        ? (isAr ? "جاري تحميل بيانات أسواق الإمارات (دبي وأبوظبي) والذهب والفضة..." : "Loading UAE (DFM & ADX) and Metals market data...")
                        : isQatar
                        ? (isAr ? "جاري تحميل بيانات بورصة قطر (QSE) والذهب والفضة..." : "Loading Qatar (QSE) and Metals market data...")
                        : (isAr ? "جاري تحميل بيانات وتحليلات البورصة المصرية..." : "Loading EGX market data and analysis...")}
                </p>
                </div>
            </div>
        );
    }

    if (error || !data) {
        return (
            <div className="market-error mx-auto max-w-[1600px] w-full px-4 py-8 md:px-6 mt-2">
                <BrandedPageHeader
                    dir={isAr ? "rtl" : "ltr"}
                    eyebrow={isAr ? "تحليل السوق" : "MARKET ANALYSIS"}
                    title={marketPageTitle}
                    description={marketPageSubtitle}
                    compact
                />
                <div className="border-4 border-black dark:border-white bg-white dark:bg-zinc-950 p-16 shadow-[4px_4px_0px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_0px_rgba(255,255,255,0.15)] flex flex-col items-center justify-center gap-6 text-center">
                    <AlertTriangle className="w-12 h-12 text-red-500" />
                    <div className="space-y-2">
                        <h3 className="text-base font-black text-zinc-950 dark:text-zinc-300 uppercase tracking-widest">
                            {isAr ? "فشل تحميل البيانات" : "Data Load Failed"}
                        </h3>
                        <p className="text-xs text-zinc-600 dark:text-zinc-500 font-semibold max-w-md">{error}</p>
                    </div>
                    <button
                        onClick={() => void fetchMarketStatus()}
                        className="px-6 py-3 bg-indigo-600 hover:bg-indigo-700 text-white font-bold text-xs uppercase tracking-widest flex items-center gap-2 border-2 border-indigo-500 shadow-[3px_3px_0px_rgba(99,102,241,0.3)] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none transition-all"
                    >
                        <RefreshCw className="w-3.5 h-3.5" />
                        {isAr ? "إعادة المحاولة" : "Retry"}
                    </button>
                </div>
            </div>
        );
    }

    const activeChartData =
        (effectiveTab === "tasi" ? (data.tasi || []) :
        effectiveTab === "dfm" ? (data.dfm || []) :
        effectiveTab === "adx" ? (data.adx || []) :
        effectiveTab === "qse" ? (data.qse || []) :
        effectiveTab === "egx30" ? data.egx30 :
        effectiveTab === "egx100" ? data.egx100 :
        data.usdegp) || [];
    const chartWithRecommendationCounts = activeChartData.map((point) => ({
        ...point,
        recommendation_count: !showRecOverlay ? 0 : (recommendationsByDate[point.date.slice(0, 10)] || 0),
    }));

    const chartColor =
        effectiveTab === "tasi" ? "#10B981" :
        effectiveTab === "dfm" ? "#0EA5E9" :
        effectiveTab === "adx" ? "#14B8A6" :
        effectiveTab === "qse" ? "#A855F7" :
        effectiveTab === "usdegp" ? "#8B5CF6" :
        effectiveTab === "egx30" ? "#FFDC58" :
        "#10B981";
    const chartLabel =
        effectiveTab === "tasi" ? "TASI" :
        effectiveTab === "dfm" ? "DFM" :
        effectiveTab === "adx" ? "ADX" :
        effectiveTab === "qse" ? "QSE" :
        effectiveTab === "usdegp" ? "USD/EGP" :
        effectiveTab === "egx30" ? "EGX 30" :
        "EGX 100";

    const regime = data.regime || "sideways";

    const getRegimeDetails = (reg: string) => {
        switch (reg) {
            case "panic":
                return {
                    title: t("market.regime.panic.title"),
                    desc: t("market.regime.panic.desc"),
                    border: "border-red-500/30",
                    bg: "bg-red-500/5",
                    text: "text-red-400",
                    icon: "text-red-400"
                };
            case "trending_up":
                return {
                    title: t("market.regime.trending_up.title"),
                    desc: t("market.regime.trending_up.desc"),
                    border: "border-emerald-500/30",
                    bg: "bg-emerald-500/5",
                    text: "text-emerald-400",
                    icon: "text-emerald-400"
                };
            case "trending_down":
                return {
                    title: t("market.regime.trending_down.title"),
                    desc: t("market.regime.trending_down.desc"),
                    border: "border-amber-500/30",
                    bg: "bg-amber-500/5",
                    text: "text-amber-400",
                    icon: "text-amber-400"
                };
            case "sideways":
            default:
                return {
                    title: t("market.regime.sideways.title"),
                    desc: t("market.regime.sideways.desc"),
                    border: "border-blue-500/30",
                    bg: "bg-blue-500/5",
                    text: "text-blue-400",
                    icon: "text-blue-400"
                };
        }
    };

    const activeRegime = getRegimeDetails(regime);

    // Phone filters show a short ranked result (top 10), never the long
    // list: prices refresh once a day. The default chip is the bear/bull
    // trap detector instead of a ranked list; search above stays the
    // precise way to any stock.
    const filteredMobileStocks = mobileStocks.filter((stock) =>
        stockFilter === "gainers" ? stock.changePct > 0
        : stockFilter === "losers" ? stock.changePct < 0
        : stockFilter === "watchlist" ? isSaved(stock.symbol)
        : true);
    const topMobileStocks = [...filteredMobileStocks]
        .sort((a, b) =>
            stockFilter === "gainers" ? b.changePct - a.changePct || b.moneyFlow - a.moneyFlow
            : stockFilter === "losers" ? a.changePct - b.changePct || b.moneyFlow - a.moneyFlow
            : b.moneyFlow - a.moneyFlow)
        .slice(0, 10);
    const mobileFilterSummary = stockFilter === "gainers"
        ? (isAr ? `أعلى الأسهم الصاعدة في آخر جلسة (${filteredMobileStocks.length} صاعدًا)` : `Top gainers in the last session (${filteredMobileStocks.length} gainers)`)
        : stockFilter === "losers"
        ? (isAr ? `أعلى الأسهم الهابطة في آخر جلسة (${filteredMobileStocks.length} هابطًا)` : `Top losers in the last session (${filteredMobileStocks.length} losers)`)
        : stockFilter === "watchlist"
        ? (filteredMobileStocks.length > 0
            ? (isAr ? `${filteredMobileStocks.length} سهمًا في قائمة متابعتك` : `${filteredMobileStocks.length} stocks on your watchlist`)
            : (isAr ? "قائمة متابعتك فاضية لسه" : "Your watchlist is still empty"))
        : (isAr ? "الأكثر سيولة في آخر جلسة" : "Most liquid in the last session");
    // Mobile tab visibility: hidden on phones unless its tab is active; desktop always shows everything.
    const tabVis = (tab: typeof mobileTab) => (mobileTab === tab ? "" : "hidden md:block");
    const mobileTabs = [
        { id: "stocks" as const, ar: "الأسهم", en: "Stocks" },
        { id: "analysis" as const, ar: "تحليلاتنا", en: "Our analysis" },
        { id: "tools" as const, ar: "أدواتنا", en: "Our tools" },
        { id: "pulse" as const, ar: "نبض السوق", en: "Market pulse" },
        { id: "news" as const, ar: "الأخبار", en: "News" },
    ];

    return (
        <div
            className="market-shell app-page-shell mx-auto max-w-[1600px] w-full px-4 py-4 md:px-6 md:py-12 mt-2 min-h-[calc(100vh-200px)]"
            dir={isAr ? "rtl" : "ltr"}
        >
            <div className="hidden md:block">
            <BrandedPageHeader
                eyebrow={isAr ? "تحليل السوق" : "MARKET ANALYSIS"}
                title={marketPageTitle}
                description={marketPageSubtitle}
                compact
                action={
                    <div className="flex flex-wrap items-center gap-3">
                        <span className="text-xs font-semibold text-zinc-600 dark:text-zinc-300">
                            {t("market.last_updated")} {new Date(data.updated_at).toLocaleTimeString(isAr ? "ar-EG" : "en-US")}
                        </span>
                        <button
                            type="button"
                            onClick={() => {
                                const prompt = isSaudi
                                    ? (isAr
                                        ? "اشرح لي وضع السوق السعودي (تاسي TASI) ككل اليوم بالتفصيل: حالة المؤشر العام واتجاه السوق، قوة واتساع السوق، السيولة الإجمالية وأهم القطاعات، وإيه الخلاصة للمستثمر حالياً؟"
                                        : "Explain the overall Saudi Tadawul (TASI) market status today in detail: TASI index trend and regime, market breadth and health, total liquidity and top sectors, and the key takeaway for investors right now.")
                                    : isUae
                                    ? (isAr
                                        ? "اشرح لي وضع أسواق الإمارات (دبي DFM وأبوظبي ADX) والذهب والفضة اليوم بالتفصيل: الاتجاه العام، السيولة، وأهم الأسهم القيادية."
                                        : "Explain the overall UAE markets (DFM & ADX) plus Gold & Silver status today in detail: trend, liquidity, and leading stocks.")
                                    : isQatar
                                    ? (isAr
                                        ? "اشرح لي وضع بورصة قطر (QSE) والذهب والفضة اليوم بالتفصيل: الاتجاه العام، السيولة، وأهم الأسهم القيادية."
                                        : "Explain the overall Qatar Stock Exchange (QSE) plus Gold & Silver status today in detail: trend, liquidity, and leading stocks.")
                                    : (isAr
                                        ? "اشرح لي وضع السوق المصري ككل اليوم بالتفصيل: حالة المؤشر العام EGX30 واتجاه السوق، قوة واتساع السوق، السيولة الإجمالية وأهم القطاعات، وإيه الخلاصة للمستثمر حالياً؟"
                                        : "Explain the overall Egyptian market status today in detail: EGX30 trend and regime, market breadth and health, total liquidity and top sectors, and what the key takeaway is for investors right now.");
                                window.dispatchEvent(new CustomEvent("open-chat-with-message", { detail: prompt }));
                            }}
                            className="inline-flex min-h-10 items-center justify-center gap-2 border-2 border-black bg-amber-300 hover:bg-amber-400 px-3.5 text-xs font-black text-black shadow-[3px_3px_0px_rgba(0,0,0,1)] transition hover:-translate-y-0.5 hover:shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:border-white"
                            title={isAr ? "افهم وضع السوق ككل مع أرتورو" : "Understand Overall Market Status with AI"}
                        >
                            <Sparkles className="h-4 w-4 shrink-0" />
                            <span>{isAr ? "افهم وضع السوق ككل" : "Explain Overall Market Status"}</span>
                        </button>
                    </div>
                }
            />
            </div>

            {/* Phone explore layout: title, stock search, and top tabs holding
                stocks, our analysis, our tools, market pulse, and news. */}
            {/* zIndex inline: .app-page-shell > * forces z-index 1 on every
                child, so the search dropdown needs its wrapper lifted above
                the stock list section that follows it. */}
            <div className="md:hidden" style={{ zIndex: 40 }}>
                <h1 className="mb-3 text-2xl font-black text-zinc-950 dark:text-white">
                    {isAr ? "استكشف السوق" : "Explore the market"}
                </h1>
                <MobileStockSearch stocks={stockFilter === "traps" ? mobileStocks : filteredMobileStocks} loading={heatmapLoading} isAr={isAr} market={market} />
                {/* Delayed-prices notice: prices refresh once a day after the
                    session close, so nothing here is a live quote. */}
                <p role="note" className="mb-3 flex items-start gap-2 rounded-xl border-2 border-black bg-amber-100 px-3 py-2 text-xs font-black leading-relaxed text-zinc-900 shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:border-white dark:bg-amber-400/15 dark:text-amber-100 dark:shadow-[2px_2px_0px_rgba(255,255,255,0.25)]">
                    <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                    <span>
                        {isAr
                            ? `تنبيه: الأسعار متأخرة وبتتحدث مرة واحدة يوميًا بعد إغلاق الجلسة، ومش أسعار لحظية${heatmapDate ? ` — آخر جلسة: ${heatmapDate}` : ""}.`
                            : `Note: prices are delayed and refresh once a day after the session close; they are not live quotes${heatmapDate ? ` — last session: ${heatmapDate}` : ""}.`}
                    </span>
                </p>
                {/* EGX index cards: Egypt market only, from the page's existing
                    market-status payload (no extra request). EGX70 stays
                    "unavailable" until a verified source exists. */}
                {market === "egx" && (
                    <section aria-label={isAr ? "أداء مؤشرات البورصة المصرية" : "Egyptian Exchange indices"} className="mb-3.5">
                        <div className="mb-2 flex items-center justify-between">
                            <h2 className="text-[15px] font-black text-zinc-950 dark:text-white">{isAr ? "مؤشرات البورصة" : "Exchange indices"}</h2>
                            {(() => {
                                const sessionDate = [...(data?.egx30 ?? []), ...(data?.egx100 ?? [])]
                                    .map((p) => p.date)
                                    .filter(Boolean)
                                    .sort()
                                    .at(-1);
                                return sessionDate ? (
                                    <span className="text-[11px] font-extrabold text-zinc-500 dark:text-zinc-400">
                                        {isAr ? `إغلاق جلسة ${sessionDate}` : `Session close ${sessionDate}`}
                                    </span>
                                ) : null;
                            })()}
                        </div>
                        <div className="grid grid-cols-3 gap-2">
                            <MobileIndexCard
                                symbol="EGX30"
                                subAr="المؤشر الرئيسي"
                                subEn="Main index"
                                href="/stocks/egx30"
                                points={data?.egx30}
                                stats={egx30Stats}
                                loading={loading}
                                isAr={isAr}
                                pointsLabel={t("market.points")}
                            />
                            <MobileIndexCard
                                symbol="EGX70"
                                subAr="الأسهم الصغيرة والمتوسطة"
                                subEn="Small & mid caps"
                                href={null}
                                loading={false}
                                isAr={isAr}
                                pointsLabel={t("market.points")}
                            />
                            <MobileIndexCard
                                symbol="EGX100"
                                subAr="المؤشر الأوسع"
                                subEn="Broader index"
                                href="/stocks"
                                points={data?.egx100}
                                stats={egx100Stats}
                                loading={loading}
                                isAr={isAr}
                                pointsLabel={t("market.points")}
                            />
                        </div>
                    </section>
                )}
                <nav aria-label={isAr ? "أقسام السوق" : "Market sections"} className="no-scrollbar sticky top-[calc(var(--header-offset,68px)+4px)] z-30 mb-4 -mx-1 flex gap-1 overflow-x-auto rounded-2xl border-2 border-black bg-white p-1.5 shadow-[3px_3px_0px_rgba(0,0,0,1)] dark:border-white dark:bg-zinc-950 dark:shadow-[3px_3px_0px_rgba(255,255,255,0.25)]">
                    {mobileTabs.map((tab) => (
                        <button
                            key={tab.id}
                            type="button"
                            aria-pressed={mobileTab === tab.id}
                            onClick={() => setMobileTab(tab.id)}
                            className={`min-h-10 shrink-0 rounded-xl px-3.5 text-sm font-black transition-colors ${mobileTab === tab.id ? "bg-[#FFE600] text-black" : "text-zinc-600 dark:text-zinc-300"}`}
                        >
                            {isAr ? tab.ar : tab.en}
                        </button>
                    ))}
                </nav>
            </div>

            {/* Market Breadth & Health Dashboard */}
            {breadthLoading && (
                <div className={`${mobileTab === "pulse" ? "grid" : "hidden md:grid"} grid-cols-1 lg:grid-cols-3 gap-6 mb-8 animate-pulse`}>
                    <div className="h-32 border-2 border-black dark:border-zinc-800 bg-zinc-900/50" />
                    <div className="lg:col-span-2 grid grid-cols-2 md:grid-cols-4 gap-2">
                        <div className="h-24 border-2 border-black dark:border-zinc-800 bg-zinc-900/50" />
                        <div className="h-24 border-2 border-black dark:border-zinc-800 bg-zinc-900/50" />
                        <div className="h-24 border-2 border-black dark:border-zinc-800 bg-zinc-900/50" />
                        <div className="h-24 border-2 border-black dark:border-zinc-800 bg-zinc-900/50" />
                    </div>
                </div>
            )}
            {!breadthLoading && breadthData && (
                <details open className={`mobile-collapse mb-4 md:mb-8 ${tabVis("pulse")}`}>
                    <summary className="hidden">
                        {isAr ? "نبض السوق والصحة" : "Market pulse & health"}
                        <span aria-hidden="true">▾</span>
                    </summary>
                <div className="mt-3 grid grid-cols-1 lg:grid-cols-3 gap-6 md:mt-0">
                    <div className="lg:col-span-1">
                        <MarketHealthScore data={breadthData} isAr={isAr} />
                    </div>
                    <div className="lg:col-span-2">
                        <MarketBreadthStrip data={breadthData} isAr={isAr} />
                    </div>
                </div>
                </details>
            )}

            {/* Metrics Cards Grid */}
            {isSaudi ? (
                <div className={`hidden md:grid grid-cols-2 gap-3 mb-3 md:gap-6 md:mb-10 font-sans font-medium`}>
                    {/* TASI Index Card */}
                    <div
                        onClick={() => setActiveTab("tasi")}
                        className={`relative flex cursor-pointer flex-col justify-between overflow-hidden rounded-2xl border bg-white p-4 shadow-sm transition-all hover:-translate-y-0.5 hover:shadow-md dark:bg-zinc-950/70 sm:p-6 border-emerald-400 ring-2 ring-emerald-500/10 dark:border-emerald-400/60`}
                    >
                        <div className={`flex items-center justify-between ${isAr ? "flex-row-reverse" : "flex-row"} mb-3`}>
                            <span className="text-xs font-bold text-zinc-600 dark:text-zinc-400 uppercase tracking-wider">
                                {isAr ? "المؤشر العام السعودي (تاسي TASI)" : "Tadawul All Share Index (TASI)"}
                            </span>
                            <Landmark className="w-5 h-5 text-emerald-400" />
                        </div>
                        <div className={`flex items-baseline gap-2 ${isAr ? "justify-start flex-row-reverse" : "justify-start"}`}>
                            <span className="text-xl sm:text-3xl font-black text-zinc-950 dark:text-white font-mono leading-none">
                                {tasiStats.last.toLocaleString(undefined, { maximumFractionDigits: 1 })}
                            </span>
                            <span className="text-xs text-zinc-600 dark:text-zinc-500 font-bold">{t("market.points")}</span>
                        </div>
                        <div className={`flex items-center gap-1.5 mt-4 font-mono ${isAr ? "flex-row-reverse" : "flex-row"}`}>
                            <span className={`text-sm font-black flex items-center ${tasiStats.changePct >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                                {tasiStats.changePct >= 0 ? "+" : ""}{tasiStats.changePct.toFixed(2)}%
                            </span>
                            {tasiStats.changePct >= 0
                                ? <ArrowUpRight className="w-4 h-4 text-emerald-400" />
                                : <ArrowDownRight className="w-4 h-4 text-rose-400" />
                            }
                        </div>
                    </div>

                    {/* Saudi Currency & Exchange Card */}
                    <div className="relative flex flex-col justify-between overflow-hidden rounded-2xl border border-zinc-200 bg-white p-4 shadow-sm dark:border-white/10 dark:bg-zinc-950/70 sm:p-6">
                        <div className={`flex items-center justify-between ${isAr ? "flex-row-reverse" : "flex-row"} mb-3`}>
                            <span className="text-xs font-bold text-zinc-600 dark:text-zinc-400 uppercase tracking-wider">
                                {isAr ? "السوق والعملة المعتمدة" : "Exchange & Currency"}
                            </span>
                            <DollarSign className="w-5 h-5 text-emerald-400" />
                        </div>
                        <div className={`flex items-baseline gap-2 ${isAr ? "justify-start flex-row-reverse" : "justify-start"}`}>
                            <span className="text-xl sm:text-3xl font-black text-zinc-950 dark:text-white font-mono leading-none">
                                {currencyCode}
                            </span>
                            <span className="text-xs text-zinc-600 dark:text-zinc-500 font-bold">{currencyLabel}</span>
                        </div>
                        <div className={`flex items-center gap-1.5 mt-4 text-xs font-bold text-zinc-500 ${isAr ? "flex-row-reverse" : "flex-row"}`}>
                            <span>{isAr ? "السوق المالية السعودية (تداول · TADAWUL)" : "Saudi Exchange (TADAWUL)"}</span>
                        </div>
                    </div>
                </div>
            ) : isUae ? (
                <div className={`hidden md:grid grid-cols-2 gap-3 mb-3 md:gap-6 md:mb-10 font-sans font-medium`}>
                    {/* DFM Index Card */}
                    <div
                        onClick={() => setActiveTab("dfm")}
                        className={`relative flex cursor-pointer flex-col justify-between overflow-hidden rounded-2xl border bg-white p-4 shadow-sm transition-all hover:-translate-y-0.5 hover:shadow-md dark:bg-zinc-950/70 sm:p-6 ${
                            effectiveTab === "dfm" ? "border-sky-400 ring-2 ring-sky-500/10 dark:border-sky-400/60" : "border-zinc-200 hover:border-sky-200 dark:border-white/10 dark:hover:border-white/20"
                        }`}
                    >
                        <div className={`flex items-center justify-between ${isAr ? "flex-row-reverse" : "flex-row"} mb-3`}>
                            <span className="text-xs font-bold text-zinc-600 dark:text-zinc-400 uppercase tracking-wider">
                                {isAr ? "مؤشر سوق دبي المالي (DFM)" : "Dubai Financial Market (DFM)"}
                            </span>
                            <Landmark className={`w-5 h-5 ${effectiveTab === "dfm" ? "text-sky-400" : "text-zinc-500"}`} />
                        </div>
                        <div className={`flex items-baseline gap-2 ${isAr ? "justify-start flex-row-reverse" : "justify-start"}`}>
                            <span className="text-xl sm:text-3xl font-black text-zinc-950 dark:text-white font-mono leading-none">
                                {dfmStats.last.toLocaleString(undefined, { maximumFractionDigits: 1 })}
                            </span>
                            <span className="text-xs text-zinc-600 dark:text-zinc-500 font-bold">{t("market.points")}</span>
                        </div>
                        <div className={`flex items-center gap-1.5 mt-4 font-mono ${isAr ? "flex-row-reverse" : "flex-row"}`}>
                            <span className={`text-sm font-black flex items-center ${dfmStats.changePct >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                                {dfmStats.changePct >= 0 ? "+" : ""}{dfmStats.changePct.toFixed(2)}%
                            </span>
                            {dfmStats.changePct >= 0
                                ? <ArrowUpRight className="w-4 h-4 text-emerald-400" />
                                : <ArrowDownRight className="w-4 h-4 text-rose-400" />
                            }
                        </div>
                    </div>

                    {/* ADX Index Card */}
                    <div
                        onClick={() => setActiveTab("adx")}
                        className={`relative flex cursor-pointer flex-col justify-between overflow-hidden rounded-2xl border bg-white p-4 shadow-sm transition-all hover:-translate-y-0.5 hover:shadow-md dark:bg-zinc-950/70 sm:p-6 ${
                            effectiveTab === "adx" ? "border-teal-400 ring-2 ring-teal-500/10 dark:border-teal-400/60" : "border-zinc-200 hover:border-teal-200 dark:border-white/10 dark:hover:border-white/20"
                        }`}
                    >
                        <div className={`flex items-center justify-between ${isAr ? "flex-row-reverse" : "flex-row"} mb-3`}>
                            <span className="text-xs font-bold text-zinc-600 dark:text-zinc-400 uppercase tracking-wider">
                                {isAr ? "مؤشر سوق أبوظبي (ADX)" : "Abu Dhabi Securities Exchange (ADX)"}
                            </span>
                            <Layers className={`w-5 h-5 ${effectiveTab === "adx" ? "text-teal-400" : "text-zinc-500"}`} />
                        </div>
                        <div className={`flex items-baseline gap-2 ${isAr ? "justify-start flex-row-reverse" : "justify-start"}`}>
                            <span className="text-xl sm:text-3xl font-black text-zinc-950 dark:text-white font-mono leading-none">
                                {adxStats.last.toLocaleString(undefined, { maximumFractionDigits: 1 })}
                            </span>
                            <span className="text-xs text-zinc-600 dark:text-zinc-500 font-bold">{t("market.points")}</span>
                        </div>
                        <div className={`flex items-center gap-1.5 mt-4 font-mono ${isAr ? "flex-row-reverse" : "flex-row"}`}>
                            <span className={`text-sm font-black flex items-center ${adxStats.changePct >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                                {adxStats.changePct >= 0 ? "+" : ""}{adxStats.changePct.toFixed(2)}%
                            </span>
                            {adxStats.changePct >= 0
                                ? <ArrowUpRight className="w-4 h-4 text-emerald-400" />
                                : <ArrowDownRight className="w-4 h-4 text-rose-400" />
                            }
                        </div>
                    </div>
                </div>
            ) : isQatar ? (
                <div className={`hidden md:grid grid-cols-2 gap-3 mb-3 md:gap-6 md:mb-10 font-sans font-medium`}>
                    {/* QSE Index Card */}
                    <div
                        onClick={() => setActiveTab("qse")}
                        className="relative flex cursor-pointer flex-col justify-between overflow-hidden rounded-2xl border bg-white p-4 shadow-sm transition-all hover:-translate-y-0.5 hover:shadow-md dark:bg-zinc-950/70 sm:p-6 border-purple-400 ring-2 ring-purple-500/10 dark:border-purple-400/60"
                    >
                        <div className={`flex items-center justify-between ${isAr ? "flex-row-reverse" : "flex-row"} mb-3`}>
                            <span className="text-xs font-bold text-zinc-600 dark:text-zinc-400 uppercase tracking-wider">
                                {isAr ? "مؤشر بورصة قطر (QSE)" : "Qatar Stock Exchange (QSE)"}
                            </span>
                            <Landmark className="w-5 h-5 text-purple-400" />
                        </div>
                        <div className={`flex items-baseline gap-2 ${isAr ? "justify-start flex-row-reverse" : "justify-start"}`}>
                            <span className="text-xl sm:text-3xl font-black text-zinc-950 dark:text-white font-mono leading-none">
                                {qseStats.last.toLocaleString(undefined, { maximumFractionDigits: 1 })}
                            </span>
                            <span className="text-xs text-zinc-600 dark:text-zinc-500 font-bold">{t("market.points")}</span>
                        </div>
                        <div className={`flex items-center gap-1.5 mt-4 font-mono ${isAr ? "flex-row-reverse" : "flex-row"}`}>
                            <span className={`text-sm font-black flex items-center ${qseStats.changePct >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                                {qseStats.changePct >= 0 ? "+" : ""}{qseStats.changePct.toFixed(2)}%
                            </span>
                            {qseStats.changePct >= 0
                                ? <ArrowUpRight className="w-4 h-4 text-emerald-400" />
                                : <ArrowDownRight className="w-4 h-4 text-rose-400" />
                            }
                        </div>
                    </div>

                    {/* Qatar Currency & Exchange Card */}
                    <div className="relative flex flex-col justify-between overflow-hidden rounded-2xl border border-zinc-200 bg-white p-4 shadow-sm dark:border-white/10 dark:bg-zinc-950/70 sm:p-6">
                        <div className={`flex items-center justify-between ${isAr ? "flex-row-reverse" : "flex-row"} mb-3`}>
                            <span className="text-xs font-bold text-zinc-600 dark:text-zinc-400 uppercase tracking-wider">
                                {isAr ? "السوق والعملة المعتمدة" : "Exchange & Currency"}
                            </span>
                            <DollarSign className="w-5 h-5 text-purple-400" />
                        </div>
                        <div className={`flex items-baseline gap-2 ${isAr ? "justify-start flex-row-reverse" : "justify-start"}`}>
                            <span className="text-xl sm:text-3xl font-black text-zinc-950 dark:text-white font-mono leading-none">
                                {currencyCode}
                            </span>
                            <span className="text-xs text-zinc-600 dark:text-zinc-500 font-bold">{currencyLabel}</span>
                        </div>
                        <div className={`flex items-center gap-1.5 mt-4 text-xs font-bold text-zinc-500 ${isAr ? "flex-row-reverse" : "flex-row"}`}>
                            <span>{isAr ? "بورصة قطر للأوراق المالية (QSE)" : "Qatar Stock Exchange (QSE)"}</span>
                        </div>
                    </div>
                </div>
            ) : (
            <div className={`hidden md:grid grid-cols-2 gap-3 mb-3 md:grid-cols-3 md:gap-6 md:mb-10 font-sans font-medium`}>
                {/* EGX 30 Card */}
                <div
                    onClick={() => setActiveTab("egx30")}
                    className={`relative flex cursor-pointer flex-col justify-between overflow-hidden rounded-2xl border bg-white p-4 shadow-sm transition-all hover:-translate-y-0.5 hover:shadow-md dark:bg-zinc-950/70 sm:p-6 ${
                        effectiveTab === "egx30" ? "border-indigo-400 ring-2 ring-indigo-500/10 dark:border-indigo-400/60" : "border-zinc-200 hover:border-indigo-200 dark:border-white/10 dark:hover:border-white/20"
                    }`}
                >
                    <div className={`flex items-center justify-between ${isAr ? "flex-row-reverse" : "flex-row"} mb-3`}>
                        <span className="text-xs font-bold text-zinc-600 dark:text-zinc-400 uppercase tracking-wider">{t("market.egx30_card")}</span>
                        <Landmark className={`w-5 h-5 ${effectiveTab === "egx30" ? "text-indigo-400" : "text-zinc-500"}`} />
                    </div>
                    <div className={`flex items-baseline gap-2 ${isAr ? "justify-start flex-row-reverse" : "justify-start"}`}>
                        <span className="text-xl sm:text-3xl font-black text-zinc-950 dark:text-white font-mono leading-none">
                            {egx30Stats.last.toLocaleString(undefined, { maximumFractionDigits: 1 })}
                        </span>
                        <span className="text-xs text-zinc-600 dark:text-zinc-500 font-bold">{t("market.points")}</span>
                    </div>
                    <div className={`flex items-center gap-1.5 mt-4 font-mono ${isAr ? "flex-row-reverse" : "flex-row"}`}>
                        <span className={`text-sm font-black flex items-center ${egx30Stats.changePct >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                            {egx30Stats.changePct >= 0 ? "+" : ""}{egx30Stats.changePct.toFixed(2)}%
                        </span>
                        {egx30Stats.changePct >= 0
                            ? <ArrowUpRight className="w-4 h-4 text-emerald-400" />
                            : <ArrowDownRight className="w-4 h-4 text-rose-400" />
                        }
                    </div>
                </div>

                {/* EGX 100 Card */}
                <div
                    onClick={() => setActiveTab("egx100")}
                    className={`relative flex cursor-pointer flex-col justify-between overflow-hidden rounded-2xl border bg-white p-4 shadow-sm transition-all hover:-translate-y-0.5 hover:shadow-md dark:bg-zinc-950/70 sm:p-6 ${
                        effectiveTab === "egx100" ? "border-blue-400 ring-2 ring-blue-500/10 dark:border-blue-400/60" : "border-zinc-200 hover:border-blue-200 dark:border-white/10 dark:hover:border-white/20"
                    }`}
                >
                    <div className={`flex items-center justify-between ${isAr ? "flex-row-reverse" : "flex-row"} mb-3`}>
                        <span className="text-xs font-bold text-zinc-600 dark:text-zinc-400 uppercase tracking-wider">{t("market.egx100_card")}</span>
                        <Layers className={`w-5 h-5 ${effectiveTab === "egx100" ? "text-blue-400" : "text-zinc-500"}`} />
                    </div>
                    <div className={`flex items-baseline gap-2 ${isAr ? "justify-start flex-row-reverse" : "justify-start"}`}>
                        <span className="text-xl sm:text-3xl font-black text-zinc-950 dark:text-white font-mono leading-none">
                            {egx100Stats.last.toLocaleString(undefined, { maximumFractionDigits: 1 })}
                        </span>
                        <span className="text-xs text-zinc-600 dark:text-zinc-500 font-bold">{t("market.points")}</span>
                    </div>
                    <div className={`flex items-center gap-1.5 mt-4 font-mono ${isAr ? "flex-row-reverse" : "flex-row"}`}>
                        <span className={`text-sm font-black flex items-center ${egx100Stats.changePct >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                            {egx100Stats.changePct >= 0 ? "+" : ""}{egx100Stats.changePct.toFixed(2)}%
                        </span>
                        {egx100Stats.changePct >= 0
                            ? <ArrowUpRight className="w-4 h-4 text-emerald-400" />
                            : <ArrowDownRight className="w-4 h-4 text-rose-400" />
                        }
                    </div>
                </div>

                {/* USD/EGP Forex Card */}
                <div
                    onClick={() => void setActiveTab("usdegp")}
                    className={`relative col-span-2 hidden cursor-pointer md:flex flex-col justify-between overflow-hidden rounded-2xl border bg-white p-4 shadow-sm transition-all hover:-translate-y-0.5 hover:shadow-md dark:bg-zinc-950/70 sm:p-6 md:col-span-1 ${
                        effectiveTab === "usdegp" ? "border-purple-400 ring-2 ring-purple-500/10 dark:border-purple-400/60" : "border-zinc-200 hover:border-purple-200 dark:border-white/10 dark:hover:border-white/20"
                    }`}
                >
                    <div className={`flex items-center justify-between ${isAr ? "flex-row-reverse" : "flex-row"} mb-3`}>
                        <span className="text-xs font-bold text-zinc-600 dark:text-zinc-400 uppercase tracking-wider">{t("market.usdegp_card")}</span>
                        <DollarSign className={`w-5 h-5 ${effectiveTab === "usdegp" ? "text-purple-400" : "text-zinc-500"}`} />
                    </div>
                    <div className={`flex items-baseline gap-2 ${isAr ? "justify-start flex-row-reverse" : "justify-start"}`}>
                        <span className="text-xl sm:text-3xl font-black text-zinc-950 dark:text-white font-mono leading-none">
                            {usdegpStats.last.toFixed(2)}
                        </span>
                        <span className="text-xs text-zinc-600 dark:text-zinc-500 font-bold">{t("market.egp")}</span>
                    </div>
                    <div className={`flex items-center gap-1.5 mt-4 font-mono ${isAr ? "flex-row-reverse" : "flex-row"}`}>
                        <span className={`text-sm font-black flex items-center ${usdegpStats.changePct >= 0 ? "text-emerald-400" : "text-rose-400"}`}>
                            {usdegpStats.changePct >= 0 ? "+" : ""}{usdegpStats.changePct.toFixed(2)}%
                        </span>
                        {usdegpStats.changePct >= 0
                            ? <ArrowUpRight className="w-4 h-4 text-emerald-400" />
                            : <ArrowDownRight className="w-4 h-4 text-rose-400" />
                        }
                    </div>
                </div>
            </div>
            )}

            {/* Phone stocks tab: default chip is the bear/bull trap
                detector; each other filter shows its top 10. No long
                price list, prices refresh once a day. */}
            <section aria-label={isAr ? "فلاتر الأسهم" : "Stock filters"} className={`mb-6 md:hidden ${mobileTab === "stocks" ? "" : "hidden"}`}>
                <div className="no-scrollbar -mx-1 mb-3 flex gap-2 overflow-x-auto px-1 py-1">
                    {([
                        { id: "traps" as const, ar: "مصائد الدببة والثيران", en: "Bear & bull traps" },
                        { id: "liquid" as const, ar: "الأكثر سيولة", en: "Most liquid" },
                        { id: "gainers" as const, ar: "الصاعدة", en: "Gainers" },
                        { id: "losers" as const, ar: "الهابطة", en: "Losers" },
                        { id: "watchlist" as const, ar: "متابعتي", en: "My watchlist" },
                    ]).map((chip) => (
                        <button
                            key={chip.id}
                            type="button"
                            aria-pressed={stockFilter === chip.id}
                            onClick={() => setStockFilter(chip.id)}
                            className={`min-h-10 shrink-0 rounded-full border-2 border-black px-4 text-sm font-black dark:border-white ${stockFilter === chip.id ? "bg-[#FFE600] text-black shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:shadow-[2px_2px_0px_rgba(255,255,255,0.35)]" : "bg-white text-zinc-700 dark:bg-zinc-900 dark:text-zinc-200"}`}
                        >
                            {isAr ? chip.ar : chip.en}
                        </button>
                    ))}
                </div>
                {stockFilter === "traps" ? (
                    // Rendered only while the stocks tab is open so the
                    // tools-tab copy never double-fetches alongside it.
                    mobileTab === "stocks" ? <TrapDetector /> : null
                ) : (
                <div className="overflow-hidden rounded-2xl border-2 border-black bg-white shadow-[3px_3px_0px_rgba(0,0,0,1)] dark:border-white dark:bg-zinc-900 dark:shadow-[3px_3px_0px_rgba(255,255,255,0.25)]">
                    {heatmapLoading ? (
                        <p className="flex items-center gap-2 p-4 text-sm font-bold text-zinc-500">
                            <Loader2 className="h-5 w-5 animate-spin" />
                            {isAr ? "جاري تحميل بيانات آخر جلسة..." : "Loading last session data..."}
                        </p>
                    ) : (
                        <>
                            <div className="p-4 pb-2">
                                <p className="text-base font-black text-zinc-950 dark:text-white">{mobileFilterSummary}</p>
                                <p className="mt-1 text-xs font-semibold leading-relaxed text-zinc-500">
                                    {isAr
                                        ? `الأسعار من آخر جلسة${heatmapDate ? ` (${heatmapDate})` : ""} وبتتحدث مرة يوميًا. ابحث فوق بالاسم أو الرمز للوصول لتحليل أي سهم.`
                                        : `Prices are from the last session${heatmapDate ? ` (${heatmapDate})` : ""} and refresh once a day. Search above by name or symbol to open any stock analysis.`}
                                </p>
                            </div>
                            {topMobileStocks.length === 0 ? (
                                <p className="px-4 pb-4 text-center text-sm font-black text-zinc-500">
                                    {stockFilter === "watchlist"
                                        ? (isAr ? "ضيف أسهم لقائمة متابعتك وهتظهر هنا" : "Add stocks to your watchlist and they will appear here")
                                        : (isAr ? "لا توجد أسهم في هذا الفلتر في آخر جلسة" : "No stocks in this filter in the last session")}
                                </p>
                            ) : (
                                <ul aria-label={isAr ? "نتيجة الفلتر" : "Filter results"} className="divide-y divide-zinc-100 dark:divide-zinc-800">
                                    {topMobileStocks.map((stock, index) => (
                                        <li key={stock.symbol}>
                                            <Link
                                                prefetch={false}
                                                href={getStockHref(stock.symbol, { market })}
                                                className="flex items-center gap-3 px-3 py-2.5 active:bg-[#FFE600]/40"
                                            >
                                                <span className="w-5 shrink-0 text-center font-mono text-xs font-black text-zinc-400">{index + 1}</span>
                                                <StockLogo symbol={stock.symbol} size="sm" className="shrink-0 rounded-xl border-2 border-black dark:border-white" />
                                                <span className="min-w-0 flex-1">
                                                    <span className="block truncate text-sm font-black text-zinc-950 dark:text-white">{stock.name}</span>
                                                    <span className="block font-mono text-[11px] font-bold text-zinc-500" dir="ltr">{stock.symbol}</span>
                                                </span>
                                                <span className="shrink-0 text-end" dir="ltr">
                                                    <span className="block font-mono text-sm font-black text-zinc-950 dark:text-white">
                                                        {stock.close.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                                                    </span>
                                                    <span className={`block font-mono text-[11px] font-black ${stock.changePct >= 0 ? "text-emerald-500" : "text-rose-500"}`}>
                                                        {stock.changePct >= 0 ? "+" : ""}{stock.changePct.toFixed(2)}%
                                                    </span>
                                                </span>
                                            </Link>
                                        </li>
                                    ))}
                                </ul>
                            )}
                            {filteredMobileStocks.length > topMobileStocks.length && (
                                <p className="border-t-2 border-black bg-[#FFE600] px-4 py-1.5 text-center text-[11px] font-black text-black dark:border-white">
                                    {isAr
                                        ? `عرض أعلى ${topMobileStocks.length} من ${filteredMobileStocks.length} — ابحث بالاسم أو الرمز لأي سهم تاني`
                                        : `Showing top ${topMobileStocks.length} of ${filteredMobileStocks.length} — search by name or symbol for any other stock`}
                                </p>
                            )}
                        </>
                    )}
                </div>
                )}
            </section>

            {/* Phone news tab: news, disclosures, and reports entry points. */}
            <section aria-label={isAr ? "الأخبار والإفصاحات" : "News and disclosures"} className={`mb-6 md:hidden ${mobileTab === "news" ? "" : "hidden"}`}>
                <div className="grid gap-3">
                    {[
                        { href: "/news", icon: Newspaper, ar: "أخبار السوق", en: "Market news", descAr: "آخر أخبار الأسهم والشركات", descEn: "Latest stock and company news" },
                        { href: "/disclosures", icon: BellRing, ar: "الإفصاحات", en: "Disclosures", descAr: "إفصاحات الشركات ملخصة ومصنفة", descEn: "Summarized, classified company disclosures" },
                        { href: "/reports", icon: FileText, ar: "تقارير السوق", en: "Market reports", descAr: "نظرة السوق والتقارير اليومية والأسبوعية", descEn: "Market outlook and daily/weekly reports" },
                    ].map((item) => (
                        <Link key={item.href} prefetch={false} href={item.href} className="flex items-center gap-3 rounded-2xl border-2 border-black bg-white p-4 shadow-[3px_3px_0px_rgba(0,0,0,1)] dark:border-white dark:bg-zinc-900 dark:shadow-[3px_3px_0px_rgba(255,255,255,0.25)]">
                            <span className="flex h-10 w-10 shrink-0 items-center justify-center border-2 border-black bg-[#FFE600] text-black">
                                <item.icon className="h-5 w-5" />
                            </span>
                            <span>
                                <span className="block text-sm font-black text-zinc-950 dark:text-white">{isAr ? item.ar : item.en}</span>
                                <span className="block text-xs font-semibold text-zinc-500">{isAr ? item.descAr : item.descEn}</span>
                            </span>
                        </Link>
                    ))}
                </div>
            </section>

            {/* Current Market Regime Status */}
            <div className={`${tabVis("analysis")} rounded-3xl border sm:border-4 sm:border-black dark:sm:border-white bg-white dark:bg-zinc-950 p-4 sm:p-6 shadow-sm sm:shadow-[4px_4px_0px_0px_rgba(0,0,0,1)] sm:dark:shadow-[4px_4px_0px_0px_rgba(255,255,255,0.15)] mb-6 sm:mb-10 font-sans ${activeRegime.border}`}>
                <div className={`flex flex-col md:flex-row md:items-center justify-between gap-4`}>
                    <div className={`flex items-start gap-3.5 ${isAr ? "flex-row-reverse" : "flex-row"}`}>
                        <AlertCircle className={`w-5 h-5 mt-0.5 flex-shrink-0 ${activeRegime.icon}`} />
                        <div className={isAr ? "text-right" : "text-left"}>
                            <h4 className={`text-sm font-black uppercase tracking-wider ${activeRegime.text}`}>
                                {t("market.regime_label")} {activeRegime.title}
                            </h4>
                            <p className="text-xs font-semibold text-zinc-700 dark:text-white/70 mt-1 max-w-2xl leading-relaxed">
                                {activeRegime.desc}
                            </p>
                        </div>
                    </div>
                    {data.reject_buys && (
                        <span className={`border-2 ${activeRegime.border} ${activeRegime.bg} ${activeRegime.text} px-3 py-1.5 text-[10px] font-black uppercase tracking-wider self-start md:self-auto shrink-0`}>
                            {t("market.buy_paused")}
                        </span>
                    )}
                </div>
            </div>

            {/* Main Chart Card */}
            <div id="market-chart" className={`market-chart-card scroll-mt-36 ${tabVis("analysis")} rounded-3xl border border-zinc-200 sm:border-4 sm:border-black dark:border-zinc-800 sm:dark:border-white bg-white dark:bg-zinc-950 p-3 sm:p-6 shadow-sm sm:shadow-[4px_4px_0px_0px_rgba(0,0,0,1)] sm:dark:shadow-[4px_4px_0px_0px_rgba(255,255,255,0.15)] mb-6 sm:mb-10 sm:rounded-none`}>
                <div className={`flex flex-col items-stretch gap-3 sm:flex-row sm:items-center sm:justify-between mb-4 sm:mb-6 ${isAr ? "sm:flex-row-reverse" : "sm:flex-row"}`}>
                    <div className="space-y-1">
                        <span className="text-xs font-black text-zinc-700 dark:text-zinc-400 uppercase tracking-wider">
                            {effectiveTab === "tasi" ? (isAr ? "المؤشر العام للسوق السعودي (تاسي TASI) — بيانات الجلسات التاريخية" : "Saudi Tadawul All Share Index (TASI) — Daily History") :
                             effectiveTab === "dfm" ? (isAr ? "مؤشر سوق دبي المالي (DFM) — بيانات الجلسات التاريخية" : "Dubai Financial Market (DFM) — Daily History") :
                             effectiveTab === "adx" ? (isAr ? "مؤشر سوق أبوظبي للأوراق المالية (ADX) — بيانات الجلسات التاريخية" : "Abu Dhabi Securities Exchange (ADX) — Daily History") :
                             effectiveTab === "qse" ? (isAr ? "مؤشر بورصة قطر (QSE) — بيانات الجلسات التاريخية" : "Qatar Stock Exchange (QSE) — Daily History") :
                             effectiveTab === "egx30" ? t("market.tab_egx30_desc") :
                             effectiveTab === "egx100" ? t("market.tab_egx100_desc") :
                             t("market.tab_usdegp_desc")}
                        </span>
                    </div>
                    <div className={`flex flex-wrap items-center gap-x-2 gap-y-1.5 ${isAr ? "flex-row-reverse" : "flex-row"}`}>
                        <span className="w-2.5 h-2.5 rounded-full inline-block" style={{ backgroundColor: chartColor }} />
                        <span className="text-xs text-zinc-600 dark:text-zinc-400 font-mono uppercase font-bold">{chartLabel}</span>
                        {showRecOverlay && <span className="ms-3 inline-flex items-center gap-1.5 text-[10px] font-bold text-amber-500"><span className="h-2 w-2 rounded-sm bg-amber-500" />{isAr ? "عدد التوصيات يومياً" : "Daily recommendations"}</span>}
                    </div>
                </div>

                <div className="h-[200px] sm:h-[380px] min-w-0 w-full touch-pan-y" dir="ltr" data-testid="market-index-chart">
                    {activeChartData && activeChartData.length > 0 ? (
                        <ResponsiveContainer width="100%" height="100%">
                            <ComposedChart data={chartWithRecommendationCounts} margin={{ top: 8, right: 4, left: 4, bottom: 2 }}>
                                <defs>
                                    <linearGradient id="chartGradient" x1="0" y1="0" x2="0" y2="1">
                                        <stop offset="5%" stopColor={chartColor} stopOpacity={0.25}/>
                                        <stop offset="95%" stopColor={chartColor} stopOpacity={0}/>
                                    </linearGradient>
                                </defs>
                                <CartesianGrid strokeDasharray="3 3" stroke="currentColor" className="text-black/[0.06] dark:text-white/[0.03]" />
                                <XAxis
                                    dataKey="date"
                                    tickFormatter={formatDate}
                                    stroke="currentColor"
                                    className="text-zinc-500/70 dark:text-white/15"
                                    tick={{ fontSize: 9, fontFamily: 'monospace' }}
                                    minTickGap={48}
                                    tickMargin={6}
                                />
                                <YAxis
                                    domain={['auto', 'auto']}
                                    tickFormatter={(value: number) => new Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 }).format(value)}
                                    stroke="currentColor"
                                    className="text-zinc-500/70 dark:text-white/15"
                                    tick={{ fontSize: 9, fontFamily: 'monospace' }}
                                    tickCount={4}
                                    width={42}
                                    orientation={isAr ? "left" : "right"}
                                />
                                {showRecOverlay && <YAxis yAxisId="recommendations" orientation={isAr ? "right" : "left"} hide domain={[0, (max: number) => Math.max(max * 3, 3)]} />}
                                <Tooltip content={<CustomTooltip />} />
                                {showRecOverlay && <Bar yAxisId="recommendations" dataKey="recommendation_count" name={isAr ? "التوصيات" : "Recommendations"} fill="#f59e0b" fillOpacity={0.78} barSize={8} radius={[2, 2, 0, 0]} />}
                                <Area
                                    type="monotone"
                                    dataKey="close"
                                    stroke={chartColor}
                                    strokeWidth={2}
                                    fillOpacity={1}
                                    fill="url(#chartGradient)"
                                />
                            </ComposedChart>
                        </ResponsiveContainer>
                    ) : (
                        <div className="flex flex-col items-center justify-center h-full w-full gap-3">
                            <AlertTriangle className="w-8 h-8 text-zinc-600" />
                            <p className="text-xs font-mono text-zinc-600 dark:text-zinc-500">{t("market.no_data")}</p>
                        </div>
                    )}
                </div>
            </div>

            {/* Scanner tools on the phone, first inside "our tools": the same
                unusual-activity and trap-detector pair that tops the web
                technical scanner. Rendered only when the tools tab is open
                so other tabs and desktop never fetch them. */}
            {mobileTab === "tools" && (
                <section aria-label={isAr ? "أدوات السكانر" : "Scanner tools"} className="mb-6 space-y-4 md:hidden">
                    <UnusualActivity />
                    <TrapDetector />
                </section>
            )}

            {/* Pinned Global Gold & Silver (XAUUSD & XAGUSD) Charts — Fixed Across All 4 Markets */}
            <details open className={`market-tools mb-6 sm:mb-10 ${tabVis("tools")}`}>
                <summary className="hidden">
                    {isAr ? "الذهب والفضة" : "Gold & silver"}
                    <span aria-hidden="true">▾</span>
                </summary>
                <div className="mt-3 md:mt-0">
                    <GlobalMetalsCharts gold={data.gold} silver={data.silver} isAr={isAr} />
                </div>
            </details>

            {/* Today's Opportunities Section */}
            <div id="market-opportunities" className={`${mobileTab === "analysis" ? "grid" : "hidden md:grid"} scroll-mt-36 grid-cols-1 ${isGccChatOnly ? "" : "lg:grid-cols-3"} gap-6 mb-10`}>
                {!isGccChatOnly && (
                <div className="lg:col-span-2">
                    {aiSignalsLoading && (
                        <div className="space-y-3">
                            <div className={`flex items-center gap-2 ${isAr ? "flex-row-reverse" : ""}`}>
                                <Cpu className="w-5 h-5 text-[#FFDC58] animate-pulse" />
                                <div className="h-4 w-40 bg-zinc-900/50 rounded animate-pulse" />
                            </div>
                            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                                <div className="h-48 border-2 border-black dark:border-zinc-800 bg-zinc-900/50 animate-pulse" />
                                <div className="h-48 border-2 border-black dark:border-zinc-800 bg-zinc-900/50 animate-pulse" />
                            </div>
                        </div>
                    )}
                    {!aiSignalsLoading && (
                        <ActiveAISignals
                            signals={aiSignals}
                            isAr={isAr}
                            isPro={!aiSignalsGated}
                            totalOpen={aiSignalsTotal}
                        />
                    )}
                </div>
                )}
                <div className={isGccChatOnly ? "w-full" : "lg:col-span-1"}>
                    {breadthLoading && (
                        <div className="space-y-3">
                            <div className="h-6 w-32 bg-zinc-900/50 rounded animate-pulse" />
                            <div className="h-80 border-2 border-black dark:border-zinc-800 bg-zinc-900/50 animate-pulse" />
                        </div>
                    )}
                    {!breadthLoading && breadthData && (
                        <TopMovers gainers={breadthData.top_gainers || []} losers={breadthData.top_losers || []} isAr={isAr} />
                    )}
                </div>
            </div>

            {/* Secondary market tools: collapsed on phones, always open on desktop (see .market-tools in globals.css) */}
            <details open id="market-tools" className={`market-tools scroll-mt-36 ${tabVis("tools")}`}>
                <summary className="hidden">
                    {isAr ? "أدوات السوق: السيولة وخريطة الأموال والارتباطات" : "Market tools: liquidity, money map & correlations"}
                    <span aria-hidden="true">▾</span>
                </summary>
                        {/* Daily Market-Wide Liquidity Update Section (below Chart & Recommendations) */}
            {!breadthLoading && breadthData && (
                <DailyLiquidityUpdateCard data={breadthData} isAr={isAr} />
            )}

            {/* Smart Money Heatmap Section */}
            <div ref={heatmapSectionRef} className="mb-10 rounded-3xl border border-zinc-200 bg-white/80 p-5 shadow-sm dark:border-white/10 dark:bg-zinc-950/55 sm:p-7">
                <div className={`mb-5 flex flex-col justify-between gap-4 border-b border-zinc-200 pb-4 md:flex-row md:items-center dark:border-white/10 ${isAr ? "md:flex-row-reverse" : "md:flex-row"}`}>
                    <div className={isAr ? "text-right" : "text-left"}>
                        <h3 className="text-xl font-black uppercase tracking-tight flex items-center gap-2 text-zinc-950 dark:text-white">
                            <span className="flex items-center justify-center w-8 h-8 bg-[#FFDC58] text-black border-2 border-black">
                                <Layers className="w-4.5 h-4.5" />
                            </span>
                            {t("market.heatmap.title")}
                        </h3>
                        <p className="text-xs font-semibold text-zinc-600 dark:text-zinc-400 mt-1.5 max-w-2xl">
                            {t("market.heatmap.subtitle")}
                        </p>
                    </div>
                    {heatmapData?.updated_at && (
                        <span className={`font-mono text-[10px] text-zinc-500 bg-zinc-50 dark:bg-zinc-900 border-2 border-black dark:border-zinc-700 px-3 py-1.5 self-start md:self-auto ${isAr ? "text-left" : "text-right"}`}>
                            <span className="text-zinc-400">{t("market.last_updated")}</span>
                            <br className="hidden sm:block" />
                            {new Date(heatmapData.updated_at).toLocaleDateString(isAr ? "ar-EG" : "en-US", { month: "short", day: "numeric", year: "numeric" })}
                        </span>
                    )}
                </div>

                <div className={`mb-5 flex flex-col gap-3 lg:flex-row lg:items-end lg:justify-between ${isAr ? "lg:flex-row-reverse" : "lg:flex-row"}`}>
                    <div className={isAr ? "text-right" : "text-left"}>
                        <p className="text-[10px] font-black uppercase tracking-widest text-zinc-500">
                            {isAr ? "خريطة سيولة الأموال الذكية" : "Smart Money Flow Heatmap"}
                        </p>
                        <p className="text-[11px] font-semibold text-zinc-500 dark:text-zinc-400">
                            {isAr ? "تتبع توزيع وحركة السيولة في القطاعات المختلفة والأسهم التابعة لها." : "Track the distribution and rotation of liquidity across sectors and their constituent stocks."}
                        </p>
                    </div>
                    <div className={`flex flex-wrap items-end gap-2.5 ${isAr ? "flex-row-reverse" : "flex-row"}`}>
                        <label className="flex flex-col gap-1">
                            <span className="text-[9px] font-black uppercase text-zinc-500">{isAr ? "تاريخ اليوم الحالي" : "Current Date"}</span>
                            <input
                                type="date"
                                value={heatmapDate ? heatmapDate.slice(0, 10) : ""}
                                max={availableHeatmapDates[0] ? availableHeatmapDates[0].slice(0, 10) : undefined}
                                min={availableHeatmapDates[availableHeatmapDates.length - 1] ? availableHeatmapDates[availableHeatmapDates.length - 1].slice(0, 10) : undefined}
                                onChange={(event) => handleHeatmapDateChange(event.target.value)}
                                className="h-10 border-2 border-black dark:border-white bg-white dark:bg-zinc-950 px-3 text-xs font-mono font-black text-zinc-950 dark:text-white shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:shadow-[2px_2px_0px_rgba(255,255,255,0.2)]"
                            />
                        </label>
                        <button
                            type="button"
                            onClick={() => void fetchHeatmapData(heatmapDate)}
                            className="h-10 inline-flex items-center gap-2 border-2 border-black dark:border-white bg-[#FFDC58] px-3.5 text-[10px] font-black uppercase text-black shadow-[2px_2px_0px_rgba(0,0,0,1)] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none hover:bg-[#FFDC58]/80 transition-colors"
                        >
                            <RefreshCw className={`h-3.5 w-3.5 ${heatmapLoading ? "animate-spin" : ""}`} />
                            {isAr ? "تحديث" : "Refresh"}
                        </button>
                    </div>
                </div>

                {heatmapLoading ? (
                    <div className="flex flex-col items-center justify-center min-h-[300px] gap-4">
                        <Loader2 className="w-8 h-8 animate-spin text-[#FFDC58]" />
                        <p className="text-xs font-mono text-zinc-500">
                            {isAr ? "جاري تحميل خريطة سيولة القطاعات..." : "Loading sector money heatmap..."}
                        </p>
                    </div>
                ) : heatmapError || !heatmapData ? (
                    <div className="flex flex-col items-center justify-center min-h-[250px] text-center border-2 border-dashed border-zinc-300 dark:border-zinc-800 gap-3">
                        <AlertTriangle className="w-8 h-8 text-rose-500" />
                        <p className="text-xs text-zinc-500 font-semibold">{heatmapError || (isAr ? "لا توجد بيانات متاحة لخريطة السيولة حالياً." : "No heatmap data found.")}</p>
                        <button
                            onClick={() => void fetchHeatmapData()}
                            className="px-4 py-2 bg-black dark:bg-white text-[#FFDC58] dark:text-black font-black text-xs uppercase border-2 border-black dark:border-white shadow-[2px_2px_0px_rgba(0,0,0,0.4)] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none transition-all hover:bg-zinc-800 dark:hover:bg-zinc-200"
                        >
                            {isAr ? "إعادة تحميل الخريطة" : "Retry Loading Heatmap"}
                        </button>
                    </div>
                ) : (
                    <div className="space-y-5">
                        {/* Sentiment Legend */}
                        <div className={`flex flex-wrap gap-2 ${isAr ? "flex-row-reverse" : "flex-row"}`}>
                            <div className="flex items-center gap-1.5 px-2.5 py-1.5 border-2 border-black dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-900">
                                <span className="w-3 h-3 bg-emerald-700 border border-black/20 inline-block" />
                                <span className="text-[10px] font-black text-zinc-700 dark:text-zinc-300 uppercase font-mono">{t("market.heatmap.strong_accumulation")}</span>
                            </div>
                            <div className="flex items-center gap-1.5 px-2.5 py-1.5 border-2 border-black dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-900">
                                <span className="w-3 h-3 bg-emerald-500 border border-black/20 inline-block" />
                                <span className="text-[10px] font-black text-zinc-700 dark:text-zinc-300 uppercase font-mono">{t("market.heatmap.accumulation")}</span>
                            </div>
                            <div className="flex items-center gap-1.5 px-2.5 py-1.5 border-2 border-black dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-900">
                                <span className="w-3 h-3 bg-zinc-400 border border-black/20 inline-block" />
                                <span className="text-[10px] font-black text-zinc-700 dark:text-zinc-300 uppercase font-mono">{t("market.heatmap.neutral")}</span>
                            </div>
                            <div className="flex items-center gap-1.5 px-2.5 py-1.5 border-2 border-black dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-900">
                                <span className="w-3 h-3 bg-rose-500 border border-black/20 inline-block" />
                                <span className="text-[10px] font-black text-zinc-700 dark:text-zinc-300 uppercase font-mono">{t("market.heatmap.distribution")}</span>
                            </div>
                            <div className="flex items-center gap-1.5 px-2.5 py-1.5 border-2 border-black dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-900">
                                <span className="w-3 h-3 bg-rose-700 border border-black/20 inline-block" />
                                <span className="text-[10px] font-black text-zinc-700 dark:text-zinc-300 uppercase font-mono">{t("market.heatmap.strong_distribution")}</span>
                            </div>
                        </div>

                        {/* Treemap Render Container */}
                        <div className="h-[300px] sm:h-[400px] w-full min-w-0 overflow-hidden border-2 border-black dark:border-zinc-800 shadow-[3px_3px_0px_rgba(0,0,0,1)] dark:shadow-[3px_3px_0px_rgba(255,255,255,0.15)]" dir="ltr" data-testid="market-liquidity-treemap">
                            <SmartMoneyTreemap
                                sectors={heatmapData.sectors}
                                isAr={isAr}
                                selectedSector={selectedSector}
                                currencyCode={currencyCode}
                                onSelect={(sec: any) => openDrill(sec)}
                            />
                        </div>

                        <div className="mt-6 border-2 border-black bg-white p-4 shadow-[3px_3px_0px_rgba(0,0,0,1)] dark:border-zinc-800 dark:bg-zinc-950 dark:shadow-[3px_3px_0px_rgba(255,255,255,0.15)]">
                            <div className={`mb-4 flex items-center justify-between gap-2 ${isAr ? "flex-row-reverse" : "flex-row"}`}>
                                <div className={isAr ? "text-right" : "text-left"}>
                                    <h4 className="text-sm font-black uppercase tracking-wider text-zinc-950 dark:text-white">{isAr ? "عجلة دوران القطاعات" : "Sector Rotation Wheel"}</h4>
                                    <p className="text-[10px] font-semibold text-zinc-500 dark:text-zinc-400">{isAr ? "نفس الإطارات المحلية، نفس المؤقت، نفس التوقيت" : "Same local frames, same timer, same playback cadence"}</p>
                                </div>
                                <span className="rounded-full border-2 border-black bg-[#FFDC58] px-2.5 py-1 text-[10px] font-black uppercase text-black">
                                    {heatmapDate || "—"}
                                </span>
                            </div>
                            <SectorRotationWheel
                                sectors={heatmapData.sectors}
                                isAr={isAr}
                                selectedSector={selectedSector}
                                onSelect={(sec: any) => openDrill(sec)}
                            />
                        </div>

                        <div className={`flex flex-col sm:flex-row sm:items-center justify-between gap-3 pt-1 ${isAr ? "sm:flex-row-reverse" : "sm:flex-row"}`}>
                            <p className={`text-xs font-mono text-zinc-500 ${isAr ? "text-right" : "text-left"}`}>
                                {isAr ? "اضغط على أي قطاع لعرض تفاصيل أسهمه في نافذة منبثقة." : "Click any sector to view its stock breakdown in a popup."}
                            </p>
                            {heatmapData?.total_market_flow > 0 && (
                                <span className={`text-[10px] font-mono font-black text-zinc-500 bg-zinc-50 dark:bg-zinc-900 border-2 border-black/10 dark:border-zinc-800 px-2.5 py-1 ${isAr ? "text-left" : "text-right"}`}>
                                    {isAr ? "إجمالي سيولة السوق" : "Total Market Flow"}: <span className="text-zinc-950 dark:text-white">{(heatmapData.total_market_flow / 1_000_000).toFixed(0)}M {currencyCode}</span>
                                </span>
                            )}
                        </div>

                        {/* Timeline toggle button */}
                        <div className={isAr ? "text-left" : "text-right"}>
                            <button
                                onClick={toggleTimeline}
                                className={`inline-flex items-center gap-2 px-4 py-2 text-[11px] font-black uppercase tracking-wider border-2 border-black dark:border-white bg-zinc-50 dark:bg-zinc-900 text-zinc-800 dark:text-zinc-200 shadow-[2px_2px_0px_rgba(0,0,0,0.4)] dark:shadow-[2px_2px_0px_rgba(255,255,255,0.15)] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none transition-all cursor-pointer hover:bg-[#FFDC58] hover:text-black ${isAr ? "flex-row-reverse" : "flex-row"}`}
                            >
                                <Activity className="w-3.5 h-3.5" />
                                {t("market.heatmap.timeline_title")}
                                <ChevronDown className={`w-3.5 h-3.5 transition-transform ${timelineOpen ? "rotate-180" : ""}`} />
                            </button>
                        </div>

                        {/* Monthly Money-Flow Timeline */}
                        {timelineOpen && (
                            <MoneyFlowTimeline
                                data={timelineData}
                                loading={timelineLoading}
                                error={timelineError}
                                isAr={isAr}
                                t={t}
                                currencyCode={currencyCode}
                                onRefresh={() => void fetchTimelineData(true)}
                                dailyFrames={dailyHeatmapFrames}
                                onSelectDay={selectLiquidityDay}
                            />
                        )}
                    </div>
                )}
            </div>

            {/* Sector Drill-down Modal */}
            {drillOpen && selectedSector && (
                <SectorDrillModal
                    sector={selectedSector}
                    isAr={isAr}
                    t={t}
                    currencyCode={currencyCode}
                    isSaudi={market !== "egx"}
                    market={market}
                    onClose={() => setDrillOpen(false)}
                />
            )}

            {/* Ready Hedge Filters & Macro-Correlation Sections (Egypt-specific USD/Gold macro) */}
            {market === "egx" ? (
                <>
            <HedgeFiltersSection
                scan={hedgeScan}
                loading={hedgeLoading}
                error={hedgeError}
                filter={hedgeFilter}
                query={hedgeQuery}
                isAr={isAr}
                t={t}
                onFilter={setHedgeFilter}
                onQuery={setHedgeQuery}
                onScan={() => void fetchHedgeScan(false)}
                onRescan={() => void fetchHedgeScan(true)}
                onPickSymbol={(sym) => {
                    setSelectedCorrSymbol(sym);
                    document.getElementById("macro-correlation-engine")?.scrollIntoView({ behavior: "smooth", block: "start" });
                }}
            />

            {/* Macro-Correlation Engine Section */}
            <div id="macro-correlation-engine" className="mb-10 scroll-mt-24 rounded-3xl border border-zinc-200 bg-white/80 p-5 shadow-sm dark:border-white/10 dark:bg-zinc-950/55 sm:p-7">
                    <div className={`flex flex-col md:flex-row md:items-center justify-between gap-4 mb-6 border-b-4 border-black dark:border-zinc-800 pb-4 ${isAr ? "flex-row-reverse" : "flex-row"}`}>
                        <div className={isAr ? "text-right" : "text-left"}>
                            <h3 className="text-xl sm:text-2xl font-black text-zinc-950 dark:text-white uppercase tracking-tight flex items-center gap-2">
                                <Activity className="w-5 h-5 text-indigo-500" />
                                {t("market.correlation_engine_title")}
                            </h3>
                            <p className="text-xs font-semibold text-zinc-500 dark:text-zinc-400 mt-1 max-w-xl">
                                {t("market.correlation_engine_desc")}
                            </p>
                        </div>
                        
                        {/* Stock Selector Dropdown */}
                        <div className={`flex flex-col sm:flex-row items-start sm:items-center gap-2 self-start md:self-auto ${isAr ? "sm:flex-row-reverse" : "sm:flex-row"}`}>
                            <span className="text-xs font-bold text-zinc-700 dark:text-zinc-300 font-sans shrink-0">{t("market.select_stock")}:</span>
                            <SearchableSymbolSelect
                                symbols={corrSymbols}
                                value={selectedCorrSymbol}
                                onChange={(sym) => setSelectedCorrSymbol(sym)}
                                isAr={isAr}
                                t={t}
                            />
                        </div>
                    </div>

                    {corrError || (!corrData && !corrLoading) ? (
                        <div className="flex flex-col items-center justify-center py-16 gap-3 text-center border-2 border-dashed border-zinc-200 dark:border-zinc-800">
                            <AlertTriangle className="w-8 h-8 text-amber-500" />
                            <p className="text-xs font-mono text-zinc-500">{corrError || (isAr ? "لا توجد بيانات متاحة حالياً" : "No correlation data available.")}</p>
                        </div>
                    ) : !corrData && corrLoading ? (
                        <div className="flex flex-col items-center justify-center py-16 gap-3">
                            <Loader2 className="w-8 h-8 animate-spin text-indigo-500" />
                            <p className="text-xs font-mono text-zinc-500">{isAr ? "جاري احتساب نسب الارتباط وعوامل التحوط..." : "Calculating correlation metrics and hedge factors..."}</p>
                        </div>
                    ) : (
                        <div className={`space-y-8 transition-opacity duration-300 ${corrLoading ? "opacity-40 pointer-events-none" : "opacity-100"}`}>
                            {/* Correlation Indicator Cards */}
                            <div className="grid grid-cols-1 md:grid-cols-4 gap-6">
                                {/* Official USD Card */}
                                <div className="border-2 border-black dark:border-zinc-800 p-4 bg-zinc-50 dark:bg-zinc-900/50 flex flex-col justify-between">
                                    <span className="text-[10px] font-black text-zinc-500 uppercase tracking-wider">{t("market.usd_official_corr")}</span>
                                    <div className="my-3 flex items-baseline gap-2">
                                        <span className={`text-3xl font-black font-mono ${corrData.corr_usd_official >= 0.5 ? "text-emerald-500" : corrData.corr_usd_official >= 0.2 ? "text-amber-500" : "text-zinc-500"}`}>
                                            {corrData.corr_usd_official >= 0 ? "+" : ""}{corrData.corr_usd_official.toFixed(2)}
                                        </span>
                                    </div>
                                    <div className="w-full bg-zinc-200 dark:bg-zinc-800 h-1.5">
                                        <div 
                                            className={`h-full ${corrData.corr_usd_official >= 0.5 ? "bg-emerald-500" : corrData.corr_usd_official >= 0.2 ? "bg-amber-500" : "bg-zinc-500"}`} 
                                            style={{ width: `${Math.max(0, Math.min(1, (corrData.corr_usd_official + 1) / 2)) * 100}%` }}
                                        />
                                    </div>
                                </div>

                                {/* Parallel USD Card */}
                                <div className="border-2 border-black dark:border-zinc-800 p-4 bg-zinc-50 dark:bg-zinc-900/50 flex flex-col justify-between">
                                    <span className="text-[10px] font-black text-zinc-500 uppercase tracking-wider">{t("market.usd_parallel_corr")}</span>
                                    <div className="my-3 flex items-baseline gap-2">
                                        <span className={`text-3xl font-black font-mono ${corrData.corr_usd_parallel >= 0.5 ? "text-emerald-500" : corrData.corr_usd_parallel >= 0.2 ? "text-amber-500" : "text-zinc-500"}`}>
                                            {corrData.corr_usd_parallel >= 0 ? "+" : ""}{corrData.corr_usd_parallel.toFixed(2)}
                                        </span>
                                    </div>
                                    <div className="w-full bg-zinc-200 dark:bg-zinc-800 h-1.5">
                                        <div 
                                            className={`h-full ${corrData.corr_usd_parallel >= 0.5 ? "bg-emerald-500" : corrData.corr_usd_parallel >= 0.2 ? "bg-amber-500" : "bg-zinc-500"}`} 
                                            style={{ width: `${Math.max(0, Math.min(1, (corrData.corr_usd_parallel + 1) / 2)) * 100}%` }}
                                        />
                                    </div>
                                </div>

                                {/* Gold Card */}
                                <div className="border-2 border-black dark:border-zinc-800 p-4 bg-zinc-50 dark:bg-zinc-900/50 flex flex-col justify-between">
                                    <span className="text-[10px] font-black text-zinc-500 uppercase tracking-wider">{t("market.gold_corr")}</span>
                                    <div className="my-3 flex items-baseline gap-2">
                                        <span className={`text-3xl font-black font-mono ${corrData.corr_gold >= 0.5 ? "text-emerald-500" : corrData.corr_gold >= 0.2 ? "text-amber-500" : "text-zinc-500"}`}>
                                            {corrData.corr_gold >= 0 ? "+" : ""}{corrData.corr_gold.toFixed(2)}
                                        </span>
                                    </div>
                                    <div className="w-full bg-zinc-200 dark:bg-zinc-800 h-1.5">
                                        <div 
                                            className={`h-full ${corrData.corr_gold >= 0.5 ? "bg-emerald-500" : corrData.corr_gold >= 0.2 ? "bg-amber-500" : "bg-zinc-500"}`} 
                                            style={{ width: `${Math.max(0, Math.min(1, (corrData.corr_gold + 1) / 2)) * 100}%` }}
                                        />
                                    </div>
                                </div>

                                {/* Hedge Rating Card */}
                                <div className="border-2 border-black dark:border-zinc-800 p-4 bg-zinc-50 dark:bg-zinc-900/50 flex flex-col justify-between">
                                    <span className="text-[10px] font-black text-zinc-500 uppercase tracking-wider">{t("market.inflation_hedge_rating")}</span>
                                    <div className="my-2.5">
                                        <span className={`inline-block px-3 py-1.5 text-xs font-black uppercase tracking-wider border-2 ${
                                            corrData.rating === "High Protection" ? "bg-emerald-500/10 border-emerald-500 text-emerald-500" :
                                            corrData.rating === "Moderate Protection" ? "bg-amber-500/10 border-amber-500 text-amber-500" :
                                            "bg-zinc-500/10 border-zinc-500 text-zinc-500"
                                        }`}>
                                            {corrData.rating === "High Protection" ? t("market.rating.high") :
                                             corrData.rating === "Moderate Protection" ? t("market.rating.moderate") :
                                             t("market.rating.low")}
                                        </span>
                                    </div>
                                    <span className="text-[10px] font-bold text-zinc-400 font-mono">30-DAY ROLLING WINDOW</span>
                                </div>
                            </div>

                            {/* Interactive Chart */}
                            <div className="border-2 border-black dark:border-zinc-800 p-3 sm:p-6 bg-white dark:bg-zinc-900">
                                <h3 className={`text-sm font-black uppercase tracking-wider mb-4 ${isAr ? "text-right" : "text-left"}`}>
                                    {t("market.chart_comparison")}
                                </h3>
                                <div className="h-[240px] sm:h-[280px] min-w-0 w-full touch-pan-y" dir="ltr" data-testid="market-correlation-chart">
                                    {corrData.chart_data && corrData.chart_data.length > 0 ? (
                                    <ResponsiveContainer width="100%" height="100%">
                                        <AreaChart data={corrData.chart_data} margin={{ top: 8, right: 4, left: 4, bottom: 2 }}>
                                            <defs>
                                                <linearGradient id="stockGrad" x1="0" y1="0" x2="0" y2="1">
                                                    <stop offset="5%" stopColor="#6366f1" stopOpacity={0.25}/>
                                                    <stop offset="95%" stopColor="#6366f1" stopOpacity={0}/>
                                                </linearGradient>
                                                <linearGradient id="usdGrad" x1="0" y1="0" x2="0" y2="1">
                                                    <stop offset="5%" stopColor="#a855f7" stopOpacity={0.25}/>
                                                    <stop offset="95%" stopColor="#a855f7" stopOpacity={0}/>
                                                </linearGradient>
                                                <linearGradient id="goldGrad" x1="0" y1="0" x2="0" y2="1">
                                                    <stop offset="5%" stopColor="#eab308" stopOpacity={0.25}/>
                                                    <stop offset="95%" stopColor="#eab308" stopOpacity={0}/>
                                                </linearGradient>
                                            </defs>
                                            <CartesianGrid strokeDasharray="3 3" stroke="currentColor" className="text-black/[0.06] dark:text-white/[0.03]" />
                                            <XAxis dataKey="date" tickFormatter={formatDate} tick={{ fontSize: 9, fontFamily: 'monospace' }} tickMargin={6} minTickGap={32} stroke="currentColor" className="text-zinc-500/70 dark:text-white/15" />
                                            <YAxis tick={{ fontSize: 9, fontFamily: 'monospace' }} tickCount={4} width={42} stroke="currentColor" className="text-zinc-500/70 dark:text-white/15" orientation="right" domain={[0, 100]} />
                                            <Tooltip
                                                content={({ active, payload, label }) => {
                                                    if (active && payload && payload.length && payload[0]?.payload) {
                                                        const d = payload[0].payload;
                                                        const stock = typeof d.stock === "number" ? d.stock : null;
                                                        const usd = typeof d.usd_parallel === "number" ? d.usd_parallel : null;
                                                        const gold = typeof d.gold_24k === "number" ? d.gold_24k : null;
                                                        return (
                                                            <div className="border-2 border-black dark:border-white bg-white dark:bg-zinc-950 p-3.5 shadow-[3px_3px_0px_rgba(0,0,0,1)] dark:shadow-[3px_3px_0px_rgba(255,255,255,0.2)] font-sans text-xs text-right space-y-1.5">
                                                                <p className="text-zinc-500 font-black font-mono border-b border-black/10 dark:border-white/10 pb-1.5 mb-1.5">{label}</p>
                                                                {stock !== null && (
                                                                    <p className="text-indigo-500 font-semibold font-mono flex items-center justify-between gap-4">
                                                                        <span className="inline-block w-2 h-2 bg-indigo-500" />
                                                                        <span>{selectedCorrSymbol}: <span className="font-black text-zinc-950 dark:text-white">{stock.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })} EGP</span></span>
                                                                    </p>
                                                                )}
                                                                {usd !== null && (
                                                                    <p className="text-purple-500 font-semibold font-mono flex items-center justify-between gap-4">
                                                                        <span className="inline-block w-2 h-2 bg-purple-500" />
                                                                        <span>{t("market.chart.usd_parallel")}: <span className="font-black text-zinc-950 dark:text-white">{usd.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })} EGP</span></span>
                                                                    </p>
                                                                )}
                                                                {gold !== null && (
                                                                    <p className="text-yellow-600 dark:text-yellow-500 font-semibold font-mono flex items-center justify-between gap-4">
                                                                        <span className="inline-block w-2 h-2 bg-yellow-500" />
                                                                        <span>{t("market.chart.gold_24k")}: <span className="font-black text-zinc-950 dark:text-white">{gold.toLocaleString(undefined, { maximumFractionDigits: 0 })} EGP</span></span>
                                                                    </p>
                                                                )}
                                                            </div>
                                                        );
                                                    }
                                                    return null;
                                                }}
                                            />
                                            <Area type="monotone" dataKey="stock_norm" stroke="#6366f1" strokeWidth={2} fill="url(#stockGrad)" name={selectedCorrSymbol} />
                                            <Area type="monotone" dataKey="usd_parallel_norm" stroke="#a855f7" strokeWidth={2} fill="url(#usdGrad)" name={t("market.chart.usd_parallel")} />
                                            <Area type="monotone" dataKey="gold_norm" stroke="#eab308" strokeWidth={2} fill="url(#goldGrad)" name={t("market.chart.gold_24k")} />
                                        </AreaChart>
                                    </ResponsiveContainer>
                                    ) : (
                                        <div className="flex flex-col items-center justify-center h-full w-full gap-3">
                                            <AlertTriangle className="w-8 h-8 text-zinc-600" />
                                            <p className="text-xs font-mono text-zinc-600 dark:text-zinc-500">{isAr ? "لا توجد بيانات كافية لرسم المقارنة" : "Not enough data to render comparison"}</p>
                                        </div>
                                    )}
                                </div>

                                <div className={`flex flex-wrap items-center justify-center gap-4 mt-4 text-xs font-mono font-bold ${isAr ? "flex-row-reverse" : "flex-row"}`}>
                                    <div className="flex items-center gap-1.5">
                                        <span className="w-2.5 h-2.5 bg-indigo-500 inline-block" />
                                        <span>{selectedCorrSymbol} ({t("market.chart.normalized")})</span>
                                    </div>
                                    <div className="flex items-center gap-1.5">
                                        <span className="w-2.5 h-2.5 bg-purple-500 inline-block" />
                                        <span>{t("market.chart.usd_parallel")} ({t("market.chart.normalized")})</span>
                                    </div>
                                    <div className="flex items-center gap-1.5">
                                        <span className="w-2.5 h-2.5 bg-yellow-500 inline-block" />
                                        <span>{t("market.chart.gold_24k")} ({t("market.chart.normalized")})</span>
                                    </div>
                                </div>
                            </div>

                            {/* Qualitative insights */}
                            <div className={`border-2 border-black dark:border-zinc-800 p-4 bg-zinc-50 dark:bg-zinc-900/40 flex items-start gap-3 ${isAr ? "flex-row-reverse text-right" : "flex-row text-left"}`}>
                                <AlertCircle className="w-5 h-5 text-[#FFDC58] mt-0.5 shrink-0" />
                                <div className="space-y-1">
                                    <h4 className="text-xs font-black text-zinc-950 dark:text-white uppercase tracking-wider">{t("market.insights_title")}</h4>
                                    <p className="text-xs font-semibold leading-relaxed text-zinc-700 dark:text-zinc-300">
                                        {(corrData.rating === "High Protection" ? t("market.insight.high") :
                                          corrData.rating === "Moderate Protection" ? t("market.insight.moderate") :
                                          t("market.insight.low")).replace("{symbol}", selectedCorrSymbol)}
                                    </p>
                                </div>
                            </div>
                        </div>
                    )}
                </div>
                </>
            ) : (
                <div className="mb-10 border-2 border-emerald-500/40 bg-emerald-500/5 p-4 text-xs font-bold text-zinc-700 dark:text-zinc-300">
                    {isUae
                        ? (isAr
                            ? "🇦🇪 محرك الارتباط بسعر الصرف الموازي مخصص للسوق المصري، بينما يرتبط الدرهم الإماراتي (AED) بالدولار بسعر ثابت — ويمكنك متابعة الذهب والفضة العالميين مباشرة في القسم الثابت بالأعلى."
                            : "🇦🇪 USD/Gold currency-hedging correlation is tailored for EGX (AED is pegged to USD); track Global Gold & Silver directly in the pinned panel above.")
                        : isQatar
                        ? (isAr
                            ? "🇶🇦 محرك الارتباط بسعر الصرف الموازي مخصص للسوق المصري، بينما يرتبط الريال القطري (QAR) بالدولار بسعر ثابت — ويمكنك متابعة الذهب والفضة العالميين مباشرة في القسم الثابت بالأعلى."
                            : "🇶🇦 USD/Gold currency-hedging correlation is tailored for EGX (QAR is pegged to USD); track Global Gold & Silver directly in the pinned panel above.")
                        : (isAr
                            ? "🇸🇦 محرك الارتباط بالدولار والذهب مخصص للسوق المصري نظراً لارتباط الجنيه بسعر الصرف الموازي، بينما يرتبط الريال السعودي بالدولار بسعر ثابت."
                            : "🇸🇦 USD/Gold Hedge & Macro-Correlation is tailored for EGX currency-hedging analysis (SAR is pegged to USD).")}
                </div>
            )}

            {/* Daily Analysis Summary Card */}
            {!breadthLoading && breadthData && (
                <div className="mt-10">
                    <DailyAnalysisSummary
                        healthScore={breadthData.health_score}
                        advancing={breadthData.advancing}
                        declining={breadthData.declining}
                        liquidity={breadthData.liquidity}
                        isAr={isAr}
                    />
                </div>
            )}
            </details>
        </div>
    );
}
