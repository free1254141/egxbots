"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { ArrowUpLeft, Briefcase, FileText, Gem, Lock, Sparkles, TrendingDown, TrendingUp } from "lucide-react";
import { useLanguage } from "@/contexts/LanguageContext";
import { useMarket } from "@/contexts/MarketContext";
import { usePortfolio } from "@/contexts/PortfolioContext";
import { hfPublicFetch } from "@/lib/hf-browser-client";
import { analyzeDisclosures, type CostComparisonItem, type DisclosureItem } from "@/lib/disclosures-analytics";
import { useAuth } from "@/contexts/AuthContext";
import { requestShortSwings } from "@/lib/short-swings-client";
import ManualMediumFollowups from "@/components/ManualMediumFollowups";
import { combinedMediumActiveCount, confirmedMediumActiveCount, type ScopedMediumActiveCount } from "@/lib/medium-active-count";
import { MANUAL_MEDIUM_SECTION_ID } from "@/lib/manual-medium-followup";

type Signal = {
    symbol: string;
    name?: string;
    signal?: string;
    current_price?: number;
    pnl_pct?: number;
    return_pct?: number | null;
    locked?: boolean;
    is_locked?: boolean;
};

type StrategyId = "medium_swings" | "short_swings" | "fast_scanner";
type StrategyGroup = {
    id: StrategyId;
    ar: string;
    en: string;
    signals: Signal[];
    total: number;
    gated: boolean;
};

const STRATEGY_ORDER: StrategyId[] = ["medium_swings", "short_swings", "fast_scanner"];
type StrategyState = {
    scope: string;
    results: Partial<Record<StrategyId, StrategyGroup | null>>;
};
type MarketRows<T> = { market: string; items: T[] };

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
    const { user } = useAuth();
    const accountId = user?.id;
    const supportedMarket = market === "egx" || market === "tasi";
    const scope = accountId && supportedMarket ? `${accountId}:${market}` : null;
    const [strategyState, setStrategyState] = useState<StrategyState | null>(null);
    const [belowCostState, setBelowCostState] = useState<MarketRows<CostComparisonItem> | null>(null);
    const [disclosureState, setDisclosureState] = useState<MarketRows<DisclosureItem> | null>(null);
    const results: StrategyState["results"] = scope && strategyState?.scope === scope ? strategyState.results : {};
    const followupScope = market === "egx" ? scope : null;
    const [observedCount, setObservedCount] = useState<ScopedMediumActiveCount | null>(null);
    const confirmedCount = confirmedMediumActiveCount(followupScope, observedCount);
    const reportConfirmedCount = useCallback((count: number) => {
        if (followupScope && Number.isSafeInteger(count) && count >= 0) {
            setObservedCount(current => current?.scope === followupScope && current.count === count
                ? current : { scope: followupScope, count });
        }
    }, [followupScope]);
    const groups = STRATEGY_ORDER.flatMap(id => {
        const group = results[id];
        if (id === "medium_swings" && confirmedCount) {
            const medium = group ?? { id, ar: "المتوسطة", en: "Medium", signals: [], total: 0, gated: false };
            return [{ ...medium, activeCount: combinedMediumActiveCount(group?.total ?? null, confirmedCount) ?? 0 }];
        }
        return group && group.total > 0 ? [{ ...group, activeCount: group.total }] : [];
    });
    const groupsLoading = supportedMarket && (!accountId || STRATEGY_ORDER.some(id => results[id] === undefined));
    const groupsUnavailable = STRATEGY_ORDER.some(id => results[id] === null);
    const belowCost = belowCostState?.market === market ? belowCostState.items : [];
    const disclosures = disclosureState?.market === market ? disclosureState.items : [];

    useEffect(() => {
        // The mobile shell can mount from a non-sensitive previous-login hint
        // while authentication restores. Do not start private reads until the
        // user is known, and never reuse another account or market's results.
        if (!scope || !accountId || (market !== "tasi" && market !== "egx")) return;
        const marketParam = market;
        let mounted = true;
        setStrategyState({ scope, results: {} });
        const settle = (id: StrategyId, group: StrategyGroup | null) => {
            if (!mounted) return;
            setStrategyState(prev => prev?.scope === scope
                ? { scope, results: { ...prev.results, [id]: group } }
                : { scope, results: { [id]: group } });
        };
        const readJson = (res: Response) => {
            if (!res.ok) throw new Error("Strategy temporarily unavailable");
            return res.json();
        };

        // These endpoints are independent. Paint each as soon as it arrives,
        // retaining strategy order and differentiating an outage from zero trades.
        void hfPublicFetch(`/api/market/ai-signals?market=${marketParam}`, undefined, { cacheTtlMs: 60_000 })
            .then(readJson)
            .then((data) => settle("medium_swings", {
                id: "medium_swings", ar: "المتوسطة", en: "Medium",
                signals: Array.isArray(data?.signals) ? data.signals.slice(0, 3) : [],
                total: Number(data?.total_open || data?.signals?.length || 0),
                gated: Boolean(data?.gated || data?.is_pro === false),
            }))
            .catch(() => settle("medium_swings", null));
        void requestShortSwings(accountId, false, marketParam)
            .then((data) => settle("short_swings", {
                id: "short_swings", ar: "القصيرة", en: "Short",
                signals: (data.active_trades || []).slice(0, 3).map((t) => ({
                    symbol: t.symbol, name: t.name_ar, current_price: t.current_price ?? undefined,
                    return_pct: t.return_pct, is_locked: t.is_locked,
                })),
                total: data.active_trades?.length ?? data.total_active ?? 0,
                gated: !data.is_pro,
            }))
            .catch(() => settle("short_swings", null));
        void fetch(`/api/user/scanner-alerts?market=${marketParam}`, { cache: "no-store" })
            .then(readJson)
            .then((data) => settle("fast_scanner", {
                id: "fast_scanner", ar: "اللحظية", en: "Intraday",
                signals: Array.isArray(data?.active_signals) ? data.active_signals.slice(0, 3).map((t: any) => ({
                    symbol: t.symbol, name: t.name_ar, current_price: t.current_price, return_pct: t.return_pct,
                })) : [],
                total: Array.isArray(data?.active_signals) ? data.active_signals.length : 0,
                gated: data?.is_pro === false,
            }))
            .catch(() => settle("fast_scanner", null));
        return () => { mounted = false; };
    }, [scope, accountId, market]);

    useEffect(() => {
        let mounted = true;
        // Start the small recent-disclosure request independently; the larger
        // analytics payload need not be downloaded to display recent headlines.
        void hfPublicFetch(`/api/disclosures?limit=12&offset=0&market=${market}`, undefined, { cacheTtlMs: 60_000 })
            .then((res) => (res.ok ? res.json() : null))
            .then((json) => {
                if (!mounted || !json) return;
                const rows: DisclosureItem[] = Array.isArray(json.data) ? json.data : [];
                const rank = (d: DisclosureItem) => (d.sentiment === "bullish" ? 0 : d.sentiment === "bearish" ? 2 : 1);
                setDisclosureState({ market, items: [...rows].sort((a, b) => rank(a) - rank(b) || String(b.disclosure_date).localeCompare(String(a.disclosure_date))).slice(0, 3) });
            })
            .catch(() => {});
        if (market === "egx") {
            void hfPublicFetch("/api/public/disclosures-page-data", undefined, { cacheTtlMs: 300_000 })
                .then((res) => (res.ok ? res.json() : null))
                .then((payload) => {
                    if (!mounted || !payload) return;
                    const pool = Array.isArray(payload.allPool) ? payload.allPool : [];
                    const analytics = analyzeDisclosures(pool, payload.priceMap || {});
                    setBelowCostState({ market, items: analytics.costDiscountTop.filter((i) => i.is_below_cost).slice(0, 3) });
                })
                .catch(() => {});
        }
        return () => { mounted = false; };
    }, [market]);

    const equity = snapshot?.totals?.equity ?? null;
    const profitPct = snapshot?.totals?.profit_pct ?? null;
    const positions = snapshot?.positions?.length;
    const waitingForPortfolio = !accountId || (loading && !snapshot);
    const cash = snapshot?.cash_balance ?? null;

    return (
        <div dir={isAr ? "rtl" : "ltr"} className="mx-auto w-full max-w-lg px-4 pb-28 pt-[4.75rem] md:hidden">
            {/* Portfolio hero: the one big number on this screen */}
            <section className="rounded-xl border-[3px] border-black bg-[#FFE600] p-5 text-black shadow-[5px_5px_0px_rgba(0,0,0,1)] dark:border-white dark:shadow-[5px_5px_0px_rgba(255,255,255,0.35)]">
                <div className="flex items-center justify-between text-xs font-black text-black/70">
                    <span className="flex items-center gap-1.5">
                        <Briefcase className="h-4 w-4 text-black" />
                        {isAr ? "قيمة محفظتي" : "My portfolio value"}
                    </span>
                    <span>
                        {positions ?? "—"} {isAr ? "سهم" : "stocks"}
                    </span>
                </div>
                <p className="mt-3 text-4xl font-black font-mono tracking-tight text-black" dir="ltr">
                    {waitingForPortfolio && equity === null ? "…" : money(equity)}
                    <span className="ms-2 text-sm font-bold text-black/60">{currencyLabel}</span>
                </p>
                <div className="mt-2 flex items-center justify-between text-xs font-bold text-black/70">
                    {profitPct !== null ? (
                        <span
                            dir="ltr"
                            className={`inline-flex items-center gap-1 font-mono font-black ${profitPct >= 0 ? "text-emerald-700" : "text-rose-700"}`}
                        >
                            {profitPct >= 0 ? <TrendingUp className="h-3.5 w-3.5" /> : <TrendingDown className="h-3.5 w-3.5" />}
                            {profitPct >= 0 ? "+" : ""}
                            {profitPct.toFixed(1)}%
                        </span>
                    ) : (
                        <span>{waitingForPortfolio
                            ? (isAr ? "جارٍ تحميل المحفظة…" : "Loading portfolio…")
                            : !snapshot
                                ? (isAr ? "بيانات المحفظة غير متاحة" : "Portfolio data unavailable")
                                : positions === 0
                                    ? (isAr ? "لسه مفيش مراكز" : "No positions yet")
                                    : (isAr ? "الربح غير متاح" : "Profit unavailable")}</span>
                    )}
                    <span>
                        {isAr ? "السيولة" : "Cash"}: <span className="font-mono" dir="ltr">{money(cash)}</span>
                    </span>
                </div>
                <Link
                    href="/profile#portfolio"
                    prefetch={false}
                    className="mt-4 flex min-h-11 items-center justify-center gap-1.5 rounded-xl border-[3px] border-black bg-black text-sm font-black text-[#FFE600] shadow-[3px_3px_0px_rgba(0,0,0,0.35)] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none"
                >
                    {isAr ? "افتح محفظتي" : "Open my portfolio"}
                    <ArrowUpLeft className="h-4 w-4" />
                </Link>
            </section>

            {/* Trades grouped by strategy; empty strategies are hidden */}
            <section className="mt-8">
                <div className="flex items-center justify-between">
                    <h2 className="flex items-center gap-2 text-lg font-black text-black dark:text-white">
                        <span className="flex h-8 w-8 items-center justify-center rounded-lg border-2 border-black bg-[#FFE600] shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:border-white"><Sparkles className="h-4 w-4 text-black" /></span>
                        {isAr ? "الصفقات" : "Trades"}
                    </h2>
                    <Link href="/scanner/backtests?tab=bots" prefetch={false} className="text-xs font-black text-amber-600 dark:text-amber-400">
                        {isAr ? "كل الفرص ←" : "All opportunities →"}
                    </Link>
                </div>
                {/* The signed-in phone shell replaces LandingClient entirely.
                    Mount the same private followups here, independent of automated strategy results. */}
                {followupScope && accountId && (
                    <div className="-mx-4 sm:-mx-6">
                        <ManualMediumFollowups key={followupScope} viewerId={accountId} isAr={isAr} onConfirmedCount={reportConfirmedCount} />
                    </div>
                )}
                {!supportedMarket && <p className="mt-4 text-sm text-zinc-600 dark:text-zinc-300">
                    {isAr ? "أنظمة الصفقات غير متاحة لهذا السوق." : "Trade strategies are not available for this market."}
                </p>}
                {supportedMarket && !groupsLoading && !groupsUnavailable && groups.length === 0 && (
                    <p className="mt-4 rounded-xl border-2 border-black bg-white p-5 text-sm font-black text-zinc-600 shadow-[3px_3px_0px_rgba(0,0,0,1)] dark:border-white dark:bg-zinc-900 dark:text-zinc-300 dark:shadow-[3px_3px_0px_rgba(255,255,255,0.3)]">
                        {market === "egx"
                            ? (isAr ? "لا توجد صفقات آلية نشطة حاليًا." : "No active automated trades right now.")
                            : (isAr ? "لا توجد توصية نشطة حاليًا في أي استراتيجية." : "No active recommendation in any strategy right now.")}
                    </p>
                )}
                {groups.map((group) => (
                    <div key={group.id} className="mt-5">
                        <div className="flex items-center justify-between">
                            <h3 className="text-sm font-black text-black dark:text-white">
                                {isAr ? `استراتيجية ${group.ar}` : `${group.en} strategy`}
                                <span className="ms-2 rounded-md border-2 border-black bg-emerald-400 px-2 py-0.5 font-mono text-[11px] font-black text-black dark:border-white">{group.activeCount}</span>
                            </h3>
                            <Link href={`/scanner/backtests?tab=${group.id}`} prefetch={false} className="text-xs font-black text-amber-600 dark:text-amber-400">
                                {isAr ? "عرض الكل ←" : "View all →"}
                            </Link>
                        </div>
                        {group.id === "medium_swings" && group.total === 0 && confirmedCount ? (
                            <Link href={`#${MANUAL_MEDIUM_SECTION_ID}`} prefetch={false} className="mt-2 inline-flex min-h-11 items-center text-xs font-black text-amber-700 dark:text-amber-400">
                                {isAr ? "عرض صفقات المتابعة المفتوحة" : "View open follow-up trades"}
                            </Link>
                        ) : group.signals.length === 0 ? (
                            <Link href="/pricing" prefetch={false} className="mt-3 flex items-center gap-3 rounded-xl border-[3px] border-black bg-[#FFE600] p-4 text-black shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:border-white">
                                <Lock className="h-5 w-5 shrink-0" />
                                <span className="text-sm font-black">{isAr ? `${group.total} صفقة نشطة — متاحة لمشتركي Pro` : `${group.total} active trades — Pro only`}</span>
                            </Link>
                        ) : (
                            <ul className="mt-3 space-y-3">
                                {group.signals.map((signal) => (
                                    <li key={`${group.id}-${signal.symbol}`}>
                                        <Link href={`/stocks/${signal.symbol.toLowerCase()}`} prefetch={false} className="flex min-h-16 items-center justify-between gap-3 rounded-xl border-2 border-black bg-white px-4 py-3 shadow-[3px_3px_0px_rgba(0,0,0,1)] dark:border-white dark:bg-zinc-900 dark:shadow-[3px_3px_0px_rgba(255,255,255,0.3)]">
                                            <span className="min-w-0">
                                                <span className="block font-mono text-base font-black text-black dark:text-white" dir="ltr">{signal.symbol}</span>
                                                {signal.name && <span className="block truncate text-xs font-bold text-zinc-500 dark:text-zinc-400">{signal.name}</span>}
                                            </span>
                                            <span className="shrink-0 text-end">
                                                {typeof signal.current_price === "number" && (
                                                    <span className="block font-mono text-base font-black text-black dark:text-white" dir="ltr">{signal.current_price.toLocaleString("en-US", { maximumFractionDigits: 2 })}</span>
                                                )}
                                                {typeof (signal.return_pct ?? signal.pnl_pct) === "number" && (
                                                    <span dir="ltr" className={`block font-mono text-xs font-black ${(signal.return_pct ?? signal.pnl_pct)! >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400"}`}>
                                                        {(signal.return_pct ?? signal.pnl_pct)! >= 0 ? "+" : ""}{(signal.return_pct ?? signal.pnl_pct)!.toFixed(1)}%
                                                    </span>
                                                )}
                                            </span>
                                        </Link>
                                    </li>
                                ))}
                            </ul>
                        )}
                    </div>
                ))}
                {groupsLoading && <div className="mt-4 space-y-3" role="status" aria-label={isAr ? "جاري تحميل باقي الاستراتيجيات" : "Loading remaining strategies"}>
                    {[0, 1].map((i) => <div key={i} aria-hidden="true" className="h-16 animate-pulse rounded-2xl bg-zinc-200/70 dark:bg-zinc-800/70" />)}
                </div>}
                {groupsUnavailable && <p role="status" className="mt-4 text-sm text-zinc-600 dark:text-zinc-300">
                    {isAr ? "تعذر تحميل بعض الاستراتيجيات. البيانات المعروضة تخص الأنظمة المتاحة فقط." : "Some strategies could not be loaded. Showing only available systems."}
                </p>}
                <p className="mt-4 text-[11px] font-semibold leading-relaxed text-zinc-500 dark:text-zinc-500">
                    {isAr ? "إعدادات فنية للبحث والتعليم، وليست توصيات استثمارية." : "Technical setups for research and education, not investment advice."}
                </p>
            </section>

            {/* Below insider cost */}
            {belowCost.length > 0 && (
                <section className="mt-8">
                    <div className="flex items-center justify-between">
                        <h2 className="flex items-center gap-2 text-lg font-black text-black dark:text-white">
                            <span className="flex h-8 w-8 items-center justify-center rounded-lg border-2 border-black bg-emerald-400 shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:border-white"><Gem className="h-4 w-4 text-black" /></span>
                            {isAr ? "أقل من تكلفة الداخليين" : "Below insider cost"}
                        </h2>
                        <Link href="/disclosures?market=egx" prefetch={false} className="text-xs font-black text-amber-600 dark:text-amber-400">
                            {isAr ? "الكل ←" : "All →"}
                        </Link>
                    </div>
                    <ul className="mt-4 space-y-3">
                        {belowCost.map((item) => (
                            <li key={item.symbol}>
                                <Link href={`/stocks/${item.symbol.toLowerCase()}`} prefetch={false} className="flex min-h-16 items-center justify-between gap-3 rounded-xl border-2 border-black bg-emerald-50 px-4 py-3 shadow-[3px_3px_0px_rgba(0,0,0,1)] dark:border-white dark:bg-emerald-950/40 dark:shadow-[3px_3px_0px_rgba(255,255,255,0.3)]">
                                    <span className="min-w-0">
                                        <span className="block font-mono text-base font-black text-black dark:text-white" dir="ltr">{item.symbol}</span>
                                        <span className="block truncate text-xs font-bold text-zinc-500 dark:text-zinc-400">{item.company_name}</span>
                                    </span>
                                    <span className="shrink-0 text-end">
                                        <span className="block font-mono text-base font-black text-black dark:text-white" dir="ltr">{item.current_price.toLocaleString("en-US", { maximumFractionDigits: 3 })}</span>
                                        <span dir="ltr" className="block font-mono text-xs font-black text-emerald-600 dark:text-emerald-400">{item.discount_pct.toFixed(1)}%</span>
                                    </span>
                                </Link>
                            </li>
                        ))}
                    </ul>
                </section>
            )}

            {/* Top disclosures */}
            {disclosures.length > 0 && (
                <section className="mt-8">
                    <div className="flex items-center justify-between">
                        <h2 className="flex items-center gap-2 text-lg font-black text-black dark:text-white">
                            <span className="flex h-8 w-8 items-center justify-center rounded-lg border-2 border-black bg-white shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:border-white dark:bg-zinc-900"><FileText className="h-4 w-4 text-black dark:text-[#FFE600]" /></span>
                            {isAr ? "أهم الإفصاحات" : "Top disclosures"}
                        </h2>
                        <Link href={`/disclosures?market=${market}`} prefetch={false} className="text-xs font-black text-amber-600 dark:text-amber-400">
                            {isAr ? "الكل ←" : "All →"}
                        </Link>
                    </div>
                    <ul className="mt-4 space-y-3">
                        {disclosures.map((item) => (
                            <li key={item.id}>
                                <Link href={`/disclosures?market=${market}`} prefetch={false} className="block rounded-xl border-2 border-black bg-white px-4 py-3 shadow-[3px_3px_0px_rgba(0,0,0,1)] dark:border-white dark:bg-zinc-900 dark:shadow-[3px_3px_0px_rgba(255,255,255,0.3)]">
                                    <span className="flex items-center justify-between gap-2 text-[11px] font-black text-zinc-500 dark:text-zinc-400">
                                        <span className="truncate">{item.company_name}{item.symbol ? ` · ${item.symbol}` : ""}</span>
                                        <span dir="ltr" className="shrink-0 font-mono">{item.disclosure_date}</span>
                                    </span>
                                    <span className="mt-1 block text-sm font-black leading-relaxed text-black dark:text-white">{item.title}</span>
                                </Link>
                            </li>
                        ))}
                    </ul>
                </section>
            )}
        </div>
    );
}
