"use client";

import { Layers, Scale, Target, Zap } from "lucide-react";

export type TradeStrategy = "medium_swings" | "short_swings" | "fast_scanner" | "comparison";
export type TradeView = "active" | "closed" | "all" | "calendar";

export function tradeViewFromQuery(view: string | null): TradeView {
    return view === "closed" || view === "all" || view === "calendar" ? view : "active";
}

const strategies = [
    { id: "medium_swings", ar: "متوسطة", en: "Medium", timeAr: "٢–٦ أسابيع", timeEn: "2–6 weeks", icon: Layers },
    { id: "short_swings", ar: "قصيرة", en: "Short", timeAr: "٣–١٠ جلسات", timeEn: "3–10 sessions", icon: Zap },
    { id: "fast_scanner", ar: "لحظية", en: "Intraday", timeAr: "فريم ١٥ دقيقة", timeEn: "15-minute chart", icon: Target, beta: true },
] as const;

export function strategyFromTab(tab: string | null): TradeStrategy {
    if (tab === "short_swings" || tab === "comparison") return tab;
    if (tab === "fast_scanner" || tab === "scanner" || tab === "scanner_signals") return "fast_scanner";
    return "medium_swings";
}

export default function TradeStrategyTabs({ selected, isAr, onSelect, counts }: {
    selected: TradeStrategy;
    isAr: boolean;
    onSelect: (strategy: TradeStrategy) => void;
    counts?: Partial<Record<TradeStrategy, number | null>>;
}) {
    return (
        <div dir={isAr ? "rtl" : "ltr"} className="min-w-0 rounded-2xl border border-zinc-200 bg-white p-1.5 shadow-sm dark:border-zinc-800 dark:bg-zinc-950 sm:p-2">
            <div className="grid grid-cols-3 gap-1 sm:gap-2" role="group" aria-label={isAr ? "استراتيجيات الصفقات" : "Trade strategies"}>
                {strategies.map(({ id, ar, en, timeAr, timeEn, icon: Icon, ...extra }) => {
                    const active = id === selected;
                    return (
                        <button key={id} type="button" aria-pressed={active} onClick={() => onSelect(id)}
                            className={`relative flex min-h-14 min-w-0 flex-col items-center justify-center gap-1 rounded-xl border px-1 py-1.5 text-center focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-[-2px] sm:min-h-16 sm:py-2 ${active ? "border-amber-500/70 bg-amber-100 text-amber-950 dark:bg-amber-500/20 dark:text-amber-200" : "border-transparent bg-zinc-100 text-zinc-800 hover:border-zinc-300 dark:bg-zinc-900 dark:text-zinc-100 dark:hover:border-zinc-700"}`}>
                            <span className="flex flex-wrap items-center justify-center gap-1 text-xs font-black sm:text-sm">
                                <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                                {isAr ? ar : en}
                                {"beta" in extra && <span className="rounded bg-zinc-800 px-1 py-0.5 text-[8px] leading-none text-white dark:bg-zinc-200 dark:text-zinc-900">BETA</span>}
                                {typeof counts?.[id] === "number" && (
                                    <span className={`rounded-full px-1.5 py-0.5 font-mono text-[10px] font-black leading-none ${counts[id] ? "bg-emerald-500 text-white" : "bg-zinc-300 text-zinc-700 dark:bg-zinc-700 dark:text-zinc-200"}`} aria-label={isAr ? `${counts[id]} توصية نشطة` : `${counts[id]} active recommendations`}>
                                        {counts[id]}
                                    </span>
                                )}
                            </span>
                            <span className="text-[10px] font-semibold leading-tight opacity-80 sm:text-xs">{isAr ? timeAr : timeEn}</span>
                        </button>
                    );
                })}
            </div>
            <button type="button" aria-pressed={selected === "comparison"} onClick={() => onSelect("comparison")}
                className="mt-1 inline-flex min-h-[44px] items-center gap-1.5 rounded-lg px-2 text-xs font-bold text-zinc-700 aria-pressed:bg-zinc-200 dark:text-zinc-200 dark:aria-pressed:bg-zinc-800">
                <Scale className="h-3.5 w-3.5" aria-hidden="true" />
                {isAr ? "قارن أداء الاستراتيجيات" : "Compare strategy performance"}
            </button>
        </div>
    );
}
