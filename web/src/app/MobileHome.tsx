"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ArrowUpLeft, Briefcase, Lock, Sparkles, TrendingDown, TrendingUp } from "lucide-react";
import { useLanguage } from "@/contexts/LanguageContext";
import { useMarket } from "@/contexts/MarketContext";
import { usePortfolio } from "@/contexts/PortfolioContext";
import { hfPublicFetch } from "@/lib/hf-browser-client";

type Signal = {
    symbol: string;
    name?: string;
    signal?: string;
    current_price?: number;
    pnl_pct?: number;
};

const money = (v: number | null | undefined) =>
    v === null || v === undefined || !Number.isFinite(v)
        ? "—"
        : v.toLocaleString("en-US", { maximumFractionDigits: 0 });

/**
 * Mobile home for signed-in users: one hero number (portfolio value) and
 * today's opportunities. Everything else lives in its own bottom-nav tab.
 */
export default function MobileHome() {
    const { language } = useLanguage();
    const isAr = language === "ar";
    const { market, currencyLabel } = useMarket();
    const { snapshot, loading } = usePortfolio();
    const [signals, setSignals] = useState<Signal[]>([]);
    const [gated, setGated] = useState(false);
    const [totalOpen, setTotalOpen] = useState(0);
    const [signalsLoading, setSignalsLoading] = useState(true);

    useEffect(() => {
        let mounted = true;
        setSignalsLoading(true);
        hfPublicFetch(`/api/market/ai-signals?market=${market}`, undefined, { cacheTtlMs: 60_000 })
            .then((res) => (res.ok ? res.json() : null))
            .then((data) => {
                if (!mounted || !data) return;
                setSignals(Array.isArray(data.signals) ? data.signals.slice(0, 3) : []);
                setGated(Boolean(data.gated || data.is_pro === false));
                setTotalOpen(Number(data.total_open || 0));
            })
            .catch(() => {})
            .finally(() => {
                if (mounted) setSignalsLoading(false);
            });
        return () => {
            mounted = false;
        };
    }, [market]);

    const equity = snapshot?.totals?.equity ?? null;
    const profitPct = snapshot?.totals?.profit_pct ?? null;
    const positions = snapshot?.positions?.length ?? 0;
    const cash = snapshot?.cash_balance ?? null;

    return (
        <main dir={isAr ? "rtl" : "ltr"} className="mx-auto w-full max-w-lg px-4 pb-28 pt-5 md:hidden">
            {/* Portfolio hero: the one big number on this screen */}
            <section className="rounded-3xl border-2 border-black bg-white p-5 shadow-[3px_3px_0px_rgba(0,0,0,1)] dark:border-white/80 dark:bg-zinc-900 dark:shadow-[3px_3px_0px_rgba(255,255,255,0.25)]">
                <div className="flex items-center justify-between text-xs font-black text-zinc-500 dark:text-zinc-400">
                    <span className="flex items-center gap-1.5">
                        <Briefcase className="h-4 w-4 text-emerald-500" />
                        {isAr ? "قيمة محفظتي" : "My portfolio value"}
                    </span>
                    <span>
                        {positions} {isAr ? "سهم" : "stocks"}
                    </span>
                </div>
                <p className="mt-3 text-4xl font-black font-mono tracking-tight text-black dark:text-white" dir="ltr">
                    {loading && equity === null ? "…" : money(equity)}
                    <span className="ms-2 text-sm font-bold text-zinc-500">{currencyLabel}</span>
                </p>
                <div className="mt-2 flex items-center justify-between text-xs font-bold text-zinc-500 dark:text-zinc-400">
                    {profitPct !== null ? (
                        <span
                            dir="ltr"
                            className={`inline-flex items-center gap-1 font-mono font-black ${profitPct >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400"}`}
                        >
                            {profitPct >= 0 ? <TrendingUp className="h-3.5 w-3.5" /> : <TrendingDown className="h-3.5 w-3.5" />}
                            {profitPct >= 0 ? "+" : ""}
                            {profitPct.toFixed(1)}%
                        </span>
                    ) : (
                        <span>{isAr ? "لسه مفيش مراكز" : "No positions yet"}</span>
                    )}
                    <span>
                        {isAr ? "السيولة" : "Cash"}: <span className="font-mono" dir="ltr">{money(cash)}</span>
                    </span>
                </div>
                <Link
                    href="/profile#portfolio"
                    prefetch={false}
                    className="mt-4 flex min-h-11 items-center justify-center gap-1.5 rounded-2xl border-2 border-black bg-[#FFE600] text-sm font-black text-black shadow-[2px_2px_0px_rgba(0,0,0,1)] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none"
                >
                    {isAr ? "افتح محفظتي" : "Open my portfolio"}
                    <ArrowUpLeft className="h-4 w-4" />
                </Link>
            </section>

            {/* Today's opportunities */}
            <section className="mt-8">
                <div className="flex items-center justify-between">
                    <h2 className="flex items-center gap-2 text-lg font-black text-black dark:text-white">
                        <Sparkles className="h-5 w-5 text-amber-500" />
                        {isAr ? "فرص اليوم" : "Today's opportunities"}
                    </h2>
                    <Link href="/scanner/backtests?tab=bots" prefetch={false} className="text-xs font-black text-amber-600 dark:text-amber-400">
                        {isAr ? "كل الفرص ←" : "All opportunities →"}
                    </Link>
                </div>

                {signalsLoading ? (
                    <div className="mt-4 space-y-3" aria-hidden="true">
                        {[0, 1, 2].map((i) => (
                            <div key={i} className="h-16 animate-pulse rounded-2xl bg-zinc-200/70 dark:bg-zinc-800/70" />
                        ))}
                    </div>
                ) : gated ? (
                    <Link
                        href="/pricing"
                        prefetch={false}
                        className="mt-4 flex items-center gap-3 rounded-3xl border-2 border-black bg-[#FFE600] p-5 text-black shadow-[3px_3px_0px_rgba(0,0,0,1)]"
                    >
                        <Lock className="h-6 w-6 shrink-0" />
                        <span className="text-sm font-black leading-relaxed">
                            {totalOpen > 0
                                ? isAr
                                    ? `${totalOpen} فرصة نشطة دلوقتي — متاحة لمشتركي Pro`
                                    : `${totalOpen} active opportunities now — Pro only`
                                : isAr
                                  ? "فرص اليوم متاحة لمشتركي Pro"
                                  : "Today's opportunities are Pro only"}
                        </span>
                    </Link>
                ) : signals.length === 0 ? (
                    <p className="mt-4 rounded-3xl border border-zinc-200 bg-white p-5 text-sm font-bold text-zinc-500 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-400">
                        {isAr ? "مفيش فرص نشطة دلوقتي، ارجع بعد تحديث السوق." : "No active opportunities right now."}
                    </p>
                ) : (
                    <ul className="mt-4 space-y-3">
                        {signals.map((signal) => (
                            <li key={signal.symbol}>
                                <Link
                                    href={`/stocks/${signal.symbol.toLowerCase()}`}
                                    prefetch={false}
                                    className="flex min-h-16 items-center justify-between gap-3 rounded-2xl border border-zinc-200 bg-white px-4 py-3 dark:border-zinc-800 dark:bg-zinc-900"
                                >
                                    <span className="min-w-0">
                                        <span className="block font-mono text-base font-black text-black dark:text-white" dir="ltr">
                                            {signal.symbol}
                                        </span>
                                        {signal.name && (
                                            <span className="block truncate text-xs font-bold text-zinc-500 dark:text-zinc-400">{signal.name}</span>
                                        )}
                                    </span>
                                    <span className="shrink-0 text-end">
                                        {typeof signal.current_price === "number" && (
                                            <span className="block font-mono text-base font-black text-black dark:text-white" dir="ltr">
                                                {signal.current_price.toLocaleString("en-US", { maximumFractionDigits: 2 })}
                                            </span>
                                        )}
                                        {typeof signal.pnl_pct === "number" && (
                                            <span
                                                dir="ltr"
                                                className={`block font-mono text-xs font-black ${signal.pnl_pct >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400"}`}
                                            >
                                                {signal.pnl_pct >= 0 ? "+" : ""}
                                                {signal.pnl_pct.toFixed(1)}%
                                            </span>
                                        )}
                                    </span>
                                </Link>
                            </li>
                        ))}
                    </ul>
                )}
                <p className="mt-4 text-[11px] font-semibold leading-relaxed text-zinc-500 dark:text-zinc-500">
                    {isAr
                        ? "إعدادات فنية للبحث والتعليم، وليست توصيات استثمارية."
                        : "Technical setups for research and education, not investment advice."}
                </p>
            </section>
        </main>
    );
}
