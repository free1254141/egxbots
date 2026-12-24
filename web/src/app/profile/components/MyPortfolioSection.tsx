"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useAuth } from "@/contexts/AuthContext";
import { useLanguage } from "@/contexts/LanguageContext";
import {
    Loader2, RefreshCw, Plus, Trash2, Pencil, Check, X, Wallet,
    TrendingUp, TrendingDown, Coins, Save, BadgeDollarSign, MessageSquare,
    ChevronDown, ChevronUp, Search,
} from "lucide-react";
import { toast } from "sonner";
import { usePortfolio, type PortfolioRow, type PortfolioSnapshot } from "@/contexts/PortfolioContext";
import PortfolioPerformanceDashboard from "./PortfolioPerformanceDashboard";
import PortfolioOverview from "./PortfolioOverview";
import PortfolioTransactions from "./PortfolioTransactions";
import PhoneFormPortal from "./PhoneFormPortal";
import PortfolioRebalancerModal from "./PortfolioRebalancerModal";
import PortfolioDividendsCard from "@/components/dividends/PortfolioDividendsCard";
import { usePortfolioReport } from "./usePortfolioReport";
import { hfAuthFetch } from "@/lib/hf-browser-client";
import styles from "./MyPortfolioSection.module.css";


const money = (v: number | null | undefined, digits = 2) => {
    if (v === null || v === undefined || !Number.isFinite(v)) return "—";
    return v.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
};

/** Allow digits and one decimal point only (Arabic digits normalized). */
const numericOnly = (value: string): string => {
    const normalized = value.replace(/[٠-٩]/g, (d) => String("٠١٢٣٤٥٦٧٨٩".indexOf(d)));
    const cleaned = normalized.replace(/[^\d.]/g, "");
    // Keep only the first decimal point
    const firstDot = cleaned.indexOf(".");
    if (firstDot === -1) return cleaned;
    return cleaned.slice(0, firstDot + 1) + cleaned.slice(firstDot + 1).replace(/\./g, "");
};

export default function MyPortfolioSection({
    onPortfolioUpdated,
    hideCollapseToggle = false,
}: {
    onPortfolioUpdated?: () => void;
    hideCollapseToggle?: boolean;
}) {
    const { user, loading: authLoading } = useAuth();
    const { language } = useLanguage();
    const isAr = language === "ar";

    const { snapshot, loading, refresh: load } = usePortfolio();
    const [busy, setBusy] = useState(false);
    const reportState = usePortfolioReport(user?.id || null, snapshot);
    const [saleDraft, setSaleDraft] = useState<{ symbol: string; quantity: number | null; key: number } | null>(null);
    const [holdingsQuery, setHoldingsQuery] = useState("");
    const [sortBy, setSortBy] = useState<"default" | "value" | "pnl">("default");
    const [showEmptyAdvanced, setShowEmptyAdvanced] = useState(false);

    const [isCollapsed, setIsCollapsed] = useState<boolean>(() => {
        if (typeof window !== "undefined") {
            try {
                return localStorage.getItem("egx_portfolio_section_collapsed") === "true";
            } catch {
                return false;
            }
        }
        return false;
    });
    const effectiveCollapsed = hideCollapseToggle ? false : isCollapsed;

    const toggleCollapse = () => {
        setIsCollapsed(prev => {
            const next = !prev;
            try {
                localStorage.setItem("egx_portfolio_section_collapsed", String(next));
            } catch {}
            return next;
        });
    };

    // add form (multi-row bulk add)
    interface AddRow {
        id: string;
        symbol: string;
        quantity: string;
        price: string;
        menuOpen?: boolean;
    }
    const [showAdd, setShowAdd] = useState(false);
    const addFormRef = useRef<HTMLDivElement | null>(null);
    const [addRows, setAddRows] = useState<AddRow[]>([{ id: "row-1", symbol: "", quantity: "", price: "" }]);

    const updateRow = (id: string, field: keyof AddRow, val: any) => {
        setAddRows(prev => prev.map(r => r.id === id ? { ...r, [field]: val } : r));
    };

    const addRow = () => {
        setAddRows(prev => [...prev, { id: `row-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`, symbol: "", quantity: "", price: "" }]);
    };

    const removeRow = (id: string) => {
        setAddRows(prev => prev.length > 1 ? prev.filter(r => r.id !== id) : prev);
    };

    // inline edit
    const [editingId, setEditingId] = useState<string | null>(null);
    const [editQty, setEditQty] = useState("");
    const [editPrice, setEditPrice] = useState("");

    // cash edit
    const [cashDraft, setCashDraft] = useState("");
    const [editingCash, setEditingCash] = useState(false);

    useEffect(() => { if (snapshot) setCashDraft(snapshot.cash_balance ? String(Math.round(snapshot.cash_balance)) : "0"); }, [snapshot]);

    useEffect(() => {
        if (typeof window !== "undefined" && (window.location.hash === "#portfolio" || window.location.hash === "#my-portfolio")) {
            // Mobile portfolio navigation opens the overview; adding holdings is
            // a separate explicit action. Keep the existing desktop behavior.
            if (typeof window.matchMedia !== "function" || !window.matchMedia("(max-width: 767px)").matches) setShowAdd(true);
            setIsCollapsed(false);
        }
    }, []);

    const api = useCallback(async (body: Record<string, unknown>) => {
        setBusy(true);
        try {
            const res = await hfAuthFetch("/api/portfolio", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(body),
            }, { requireToken: true });
            const data = await res.json();
            if (data.ok) {
                toast.success(data.message);
                window.dispatchEvent(new Event("portfolio-updated"));
            } else {
                toast.error(data.message || "Failed");
            }
            await load(true);
            onPortfolioUpdated?.();
            return data.ok;
        } catch (e: any) {
            toast.error(e?.message || "Connection failed");
            return false;
        } finally {
            setBusy(false);
        }
    }, [load, onPortfolioUpdated]);

    const handleBulkSave = async () => {
        const validItems: Array<{ symbol: string; quantity: number; price: number | null }> = [];
        const symbolList = snapshot?.market_symbols || [];
        for (const row of addRows) {
            const sym = row.symbol.trim().toUpperCase();
            if (!sym && !row.quantity) continue;
            const qty = parseFloat(row.quantity);
            if (!sym || !Number.isFinite(qty) || qty <= 0) {
                toast.error(isAr ? `تأكد من اختيار الرمز والكمية بشكل صحيح لجميع الأسهم` : "Please ensure valid symbol and quantity for all stocks");
                return;
            }
            const exactMatch = symbolList.find((s) => s.symbol === sym);
            const cleanSym = exactMatch ? exactMatch.symbol : sym;
            if (!/^[A-Z0-9]{2,10}$/.test(cleanSym)) {
                toast.error(isAr ? `الرمز ${sym} غير صالح — اختر من القائمة أو اكتب رمزاً صحيحاً` : `Invalid symbol ${sym} — pick from the list`);
                return;
            }
            const price = row.price.trim() ? parseFloat(row.price) : null;
            validItems.push({ symbol: cleanSym, quantity: qty, price });
        }

        if (validItems.length === 0) {
            toast.error(isAr ? "يرجى كتابة بيانات سهم واحد على الأقل" : "Please fill in at least one stock");
            return;
        }

        const ok = await api({ action: "bulk_add", items: validItems });
        if (ok) {
            setShowAdd(false);
            setAddRows([{ id: `row-${Date.now()}`, symbol: "", quantity: "", price: "" }]);
        }
    };

    const handleSaveEdit = async (row: PortfolioRow) => {
        const qty = editQty.trim() ? parseFloat(editQty) : null;
        const price = editPrice.trim() ? parseFloat(editPrice) : null;
        const ok = await api({ action: "update", symbol: row.symbol, quantity: qty, price });
        if (ok) setEditingId(null);
    };

    const handleSell = (row: PortfolioRow) => {
        setSaleDraft({symbol:row.symbol,quantity:row.quantity,key:Date.now()});
    };

    const handleRemove = async (row: PortfolioRow) => {
        if (!window.confirm(isAr ? `حذف ${row.symbol} من المحفظة؟ (بدون تسجيل بيع)` : `Remove ${row.symbol} from portfolio? (no sale recorded)`)) return;
        const ok = await api({ action: "remove", symbol: row.symbol });
        if (ok) {
            setEditingId(null);
            toast.success(isAr ? `تم حذف ${row.symbol} من المحفظة وتحديث البيانات.` : `${row.symbol} was removed and the portfolio was refreshed.`);
        }
    };

    const handleSaveCash = async () => {
        const val = parseFloat(cashDraft);
        if (!Number.isFinite(val) || val < 0) {
            toast.error(isAr ? "قيمة غير صحيحة" : "Invalid amount");
            return;
        }
        const ok = await api({ action: "cash_set", quantity: val });
        if (ok) setEditingCash(false);
    };

    const handleDepositCash = async () => {
        const val = parseFloat(cashDraft);
        if (!Number.isFinite(val) || val <= 0) {
            toast.error(isAr ? "اكتب مبلغ أكبر من صفر للإيداع" : "Enter an amount greater than zero to deposit");
            return;
        }
        const ok = await api({ action: "cash_add", quantity: val });
        if (ok) {
            setEditingCash(false);
            setCashDraft(snapshot?.cash_balance ? String(Math.round(snapshot.cash_balance)) : "0");
        }
    };

    const totals = snapshot?.totals;
    const positions = useMemo(() => snapshot?.positions || [], [snapshot?.positions]);
    const loadedEmptyPortfolio = Boolean(!loading && snapshot?.ok === true && positions.length === 0);
    const filteredPositions = useMemo(() => {
        const q = holdingsQuery.trim().toUpperCase();
        const list = q
            ? positions.filter(
                  (r) =>
                      r.symbol.toUpperCase().includes(q) ||
                      (r.name || "").toUpperCase().includes(q),
              )
            : [...positions];
        if (sortBy === "value") {
            list.sort((a, b) => (b.market_value ?? -Infinity) - (a.market_value ?? -Infinity));
        } else if (sortBy === "pnl") {
            list.sort((a, b) => (b.profit_pct ?? -Infinity) - (a.profit_pct ?? -Infinity));
        }
        return list;
    }, [holdingsQuery, positions, sortBy]);

    if (authLoading) return null;

    const totalProfit = totals?.profit_value ?? null;
    const profitTone = totalProfit === null ? "text-zinc-500" : totalProfit >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400";

    return (
        <section className={`relative z-10 min-w-0 rounded-2xl p-3 sm:p-6 bg-white dark:bg-zinc-900 border border-zinc-200 dark:border-zinc-700 shadow-sm transition-all duration-200 ${effectiveCollapsed ? "space-y-0" : "space-y-3 sm:space-y-5"}`}>
            {/* Mobile headline uses the same saved snapshot as the table below. */}
            {!effectiveCollapsed && !loadedEmptyPortfolio && (
                <div className="md:hidden rounded-2xl border border-zinc-200 bg-zinc-50 p-4 text-zinc-950 dark:border-zinc-700 dark:bg-zinc-950 dark:text-white">
                    <div className="flex items-start justify-between gap-3">
                        <div className="min-w-0">
                            <p className="text-xs font-bold text-zinc-500 dark:text-zinc-400">{isAr ? "إجمالي قيمة المحفظة" : "Total portfolio value"}</p>
                            <p dir="ltr" className="mt-1 break-words text-2xl font-black tracking-tight text-zinc-950 dark:text-white">{money(totals?.equity)} <span className="text-xs font-bold text-zinc-500 dark:text-zinc-400">{isAr ? "ج.م" : "EGP"}</span></p>
                        </div>
                        <span className={`shrink-0 rounded-full border px-2 py-1 text-[10px] font-black ${totalProfit == null || totalProfit === 0 ? "border-zinc-300 bg-zinc-200/70 text-zinc-600 dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-300" : totalProfit < 0 ? "border-rose-500/40 bg-rose-500/10 text-rose-700 dark:text-rose-300" : "border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"}`}>
                            {totalProfit == null ? (isAr ? "الأداء غير متاح" : "P/L unavailable") : totalProfit === 0 ? (isAr ? "متعادل" : "Even") : totalProfit < 0 ? (isAr ? "خسارة" : "Loss") : (isAr ? "ربح" : "Profit")}
                        </span>
                    </div>
                    <div className="mt-3 grid grid-cols-2 gap-3 border-t border-zinc-200 pt-3 dark:border-white/10">
                        <div>
                            <p className="text-[10px] text-zinc-500 dark:text-zinc-400">{isAr ? "الربح / الخسارة" : "Unrealized P/L"}</p>
                            <p dir="ltr" className={`mt-1 text-base font-black font-mono ${profitTone}`}>{totalProfit == null ? "—" : `${totalProfit > 0 ? "+" : ""}${money(totalProfit)}`} {totals?.profit_pct == null ? "" : `(${totals.profit_pct > 0 ? "+" : ""}${money(totals.profit_pct)}%)`}</p>
                        </div>
                        <div>
                            <p className="text-[10px] text-zinc-500 dark:text-zinc-400">{isAr ? "القيمة السوقية للأسهم" : "Stocks market value"}</p>
                            <p dir="ltr" className="mt-1 text-base font-black font-mono">{money(totals?.market_value)} <span className="text-[10px] text-zinc-500 dark:text-zinc-400">{isAr ? "ج.م" : "EGP"}</span></p>
                        </div>
                    </div>
                </div>
            )}

            <div className={`flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between ${effectiveCollapsed ? "" : "border-b border-zinc-200 dark:border-zinc-800 pb-5"}`}>
                <div className="flex flex-col gap-1">
                    <div className="flex items-center gap-3">
                        <div className="h-10 w-10 border-4 border-black dark:border-white bg-emerald-500 text-white flex items-center justify-center shadow-[3px_3px_0px_rgba(0,0,0,1)] dark:shadow-[3px_3px_0px_rgba(255,255,255,1)] shrink-0">
                            <Wallet className="h-5 w-5" />
                        </div>
                        <div className="flex flex-wrap items-center gap-2">
                            <h2 className="text-2xl font-black text-black dark:text-white uppercase tracking-tight">
                                {isAr ? "محفظتى" : "My Portfolio"}
                            </h2>
                            {effectiveCollapsed && (
                                <span className="border-2 border-black dark:border-white bg-zinc-200 dark:bg-zinc-800 text-zinc-700 dark:text-zinc-300 px-2 py-0.5 text-[10px] font-black uppercase tracking-wider shadow-[1px_1px_0px_rgba(0,0,0,1)]">
                                    {isAr ? "مطوية" : "Collapsed"}
                                </span>
                            )}
                        </div>
                    </div>
                    {!effectiveCollapsed ? (
                        <p className="text-xs text-zinc-600 dark:text-zinc-400 font-black uppercase tracking-widest leading-relaxed">
                            {isAr
                                ? "أسهمك وسيولتك — حدّثها من هنا أو كلّم الشات بوت وهو يحدّثها لك"
                                : "Your holdings and cash — edit here or just tell the chatbot"}
                        </p>
                    ) : (
                        <div className="flex flex-wrap items-center gap-2 text-xs font-bold mt-1 text-zinc-600 dark:text-zinc-400">
                            <span className="font-mono">
                                {loadedEmptyPortfolio ? (isAr ? "لا توجد حيازات بعد" : "No holdings yet") : `${positions.length} ${isAr ? "أسهم" : "holdings"}`}
                            </span>
                            {!loadedEmptyPortfolio && <><span className="text-zinc-300 dark:text-zinc-600">•</span>
                            <span className="text-black dark:text-white font-mono font-black">
                                {money(totals?.market_value)} {isAr ? "ج.م" : "EGP"}
                            </span></>}
                            {!loadedEmptyPortfolio && totalProfit !== null && (
                                <>
                                    <span className="text-zinc-300 dark:text-zinc-600">•</span>
                                    <span className={`font-mono font-black ${profitTone}`}>
                                        {totalProfit >= 0 ? "+" : ""}{money(totalProfit)} ({totals?.profit_pct != null && totals.profit_pct >= 0 ? "+" : ""}{money(totals?.profit_pct)}%)
                                    </span>
                                </>
                            )}
                        </div>
                    )}
                </div>

                <div className="grid grid-cols-2 gap-2 sm:flex sm:flex-wrap sm:items-center">
                    <button
                        onClick={() => void load()}
                        className="h-11 w-full sm:w-10 flex items-center justify-center border-4 border-black dark:border-white bg-white dark:bg-zinc-800 text-black dark:text-white shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:shadow-[2px_2px_0px_rgba(255,255,255,1)] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none"
                        title={isAr ? "تحديث" : "Refresh"}
                    >
                        <RefreshCw className={`h-4 w-4 ${loading ? "animate-spin" : ""}`} />
                    </button>

                    {!effectiveCollapsed && (
                        <>
                            <button
                                onClick={() => {
                                    setShowAdd((prev) => {
                                        const next = !prev;
                                        if (next) {
                                            setTimeout(() => addFormRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" }), 40);
                                        }
                                        return next;
                                    });
                                }}
                                className="min-h-11 min-w-0 px-2 sm:px-4 flex items-center justify-center gap-2 border-4 border-black dark:border-white bg-emerald-400 text-black font-black text-xs uppercase tracking-widest shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:shadow-[2px_2px_0px_rgba(255,255,255,1)] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none"
                            >
                                <Plus className="h-4 w-4" />
                                {isAr ? "إضافة حيازة" : "Add Holding"}
                            </button>
                            <button
                                onClick={() => {
                                    window.dispatchEvent(new CustomEvent("open-chat-with-message", { detail: "حلل محفظتي" }));
                                }}
                                disabled={positions.length === 0}
                                className="min-h-11 min-w-0 px-2 sm:px-4 flex items-center justify-center gap-2 border-4 border-black dark:border-white bg-sky-300 text-black font-black text-xs uppercase tracking-widest shadow-[2px_2px_0px_rgba(0,0,0,1)] disabled:opacity-40 disabled:cursor-not-allowed"
                            >
                                <MessageSquare className="h-4 w-4" />
                                {isAr ? "حلل محفظتي" : "Analyze Portfolio"}
                            </button>
                            <PortfolioRebalancerModal disabled={positions.length === 0} isAr={isAr} />
                        </>
                    )}

                    {!hideCollapseToggle && (
                        <button
                            type="button"
                            onClick={toggleCollapse}
                            className={`h-10 px-3 flex items-center justify-center gap-1.5 border-4 border-black dark:border-white font-black text-xs uppercase tracking-widest shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:shadow-[2px_2px_0px_rgba(255,255,255,1)] active:translate-x-[1px] active:translate-y-[1px] active:shadow-none transition-all ${
                                effectiveCollapsed
                                    ? "bg-[#FFE600] text-black hover:bg-amber-300"
                                    : "bg-zinc-200 dark:bg-zinc-800 text-black dark:text-white hover:bg-zinc-300 dark:hover:bg-zinc-700"
                            }`}
                            title={effectiveCollapsed ? (isAr ? "فتح وتوسيع المحفظة" : "Expand Portfolio") : (isAr ? "إغلاق وطي السيكشن" : "Collapse Section")}
                        >
                            {effectiveCollapsed ? (
                                <>
                                    <ChevronDown className="h-4 w-4" />
                                    <span>{isAr ? "عرض المحفظة" : "Expand"}</span>
                                </>
                            ) : (
                                <>
                                    <ChevronUp className="h-4 w-4" />
                                    <span>{isAr ? "طي السيكشن" : "Collapse"}</span>
                                </>
                            )}
                        </button>
                    )}
                </div>
            </div>

            {!effectiveCollapsed && (
              <>

            {/* Add form — Multi-stock bulk add */}
            {showAdd && (
              <PhoneFormPortal>
                <div ref={addFormRef} role="dialog" aria-modal="true" dir={isAr ? "rtl" : "ltr"} aria-label={isAr ? "إضافة حيازة" : "Add holding"} className="max-sm:fixed max-sm:inset-0 max-sm:z-[10020] max-sm:h-[100dvh] max-sm:flex max-sm:flex-col max-sm:overflow-y-auto max-sm:overscroll-contain max-sm:bg-emerald-50 max-sm:dark:bg-zinc-950 max-sm:border-0 border-4 border-dashed border-black/50 dark:border-white/40 bg-emerald-50 dark:bg-emerald-950/20 p-4 sm:p-5 space-y-4">
                    <div className="flex flex-col gap-1 sm:flex-row sm:items-center sm:justify-between border-b-2 border-emerald-200 dark:border-emerald-800 pb-2">
                        <span className="font-black text-xs uppercase tracking-widest text-emerald-800 dark:text-emerald-300">
                            {isAr ? "إضافة حيازاتك الحالية" : "Import current holdings"}
                        </span>
                        <span className="text-[11px] font-bold text-zinc-500">
                            {isAr ? "تسجيل حيازات موجودة؛ لا يخصم ثمن شراء من السيولة" : "Record existing holdings; no purchase cost is deducted from cash"}
                        </span>
                    </div>

                    <div className="space-y-3">
                        {addRows.map((row, index) => (
                            <div key={row.id} className="flex flex-col sm:flex-row items-stretch sm:items-center gap-2">
                                <span className="font-mono font-black text-xs w-6 text-zinc-400 hidden sm:inline-block">
                                    #{index + 1}
                                </span>
                                {/* Symbol autocomplete */}
                                <div className="relative flex-1 min-w-[160px]">
                                    <input
                                        value={row.symbol}
                                        onChange={(e) => {
                                            updateRow(row.id, "symbol", e.target.value.toUpperCase().replace(/[^A-Z0-9]/g, ""));
                                            updateRow(row.id, "menuOpen", true);
                                        }}
                                        onFocus={() => updateRow(row.id, "menuOpen", true)}
                                        onBlur={() => setTimeout(() => updateRow(row.id, "menuOpen", false), 150)}
                                        placeholder={isAr ? "رمز السهم (مثلاً COMI)" : "Symbol (e.g. COMI)"}
                                        autoComplete="off"
                                        className="h-12 sm:h-11 w-full border-4 border-black dark:border-white bg-white dark:bg-zinc-950 px-3 text-sm font-black font-mono text-black dark:text-white outline-none shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:shadow-[2px_2px_0px_rgba(255,255,255,1)]"
                                    />
                                    {row.menuOpen && (() => {
                                        const list = (snapshot?.market_symbols || []);
                                        const query = row.symbol.trim().toUpperCase();
                                        const filtered = query
                                            ? list.filter((s) => s.symbol.includes(query) || (s.name || "").toUpperCase().includes(query))
                                            : list;
                                        const shown = filtered.slice(0, 8);
                                        if (shown.length === 0) return null;
                                        return (
                                            <div className="absolute z-20 mt-1 w-full max-h-56 overflow-y-auto border-4 border-black dark:border-white bg-white dark:bg-zinc-950 shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_rgba(255,255,255,1)]">
                                                {shown.map((s) => (
                                                    <button
                                                        key={s.symbol}
                                                        type="button"
                                                        onMouseDown={(e) => { e.preventDefault(); updateRow(row.id, "symbol", s.symbol); updateRow(row.id, "menuOpen", false); }}
                                                        className="w-full text-right px-3 py-2 hover:bg-emerald-100 dark:hover:bg-emerald-900/40 flex items-center justify-between gap-2 border-b border-zinc-100 dark:border-zinc-800 last:border-b-0"
                                                    >
                                                        <span className="font-black font-mono text-black dark:text-white">{s.symbol}</span>
                                                        <span className="text-[10px] text-zinc-500 font-bold truncate max-w-[180px]">{s.name}</span>
                                                    </button>
                                                ))}
                                                {filtered.length > 8 && (
                                                    <div className="px-3 py-1.5 text-[10px] text-zinc-500 font-bold text-center">{isAr ? `و ${filtered.length - 8} رمز آخر...` : `+${filtered.length - 8} more...`}</div>
                                                )}
                                            </div>
                                        );
                                    })()}
                                </div>
                                <input
                                    value={row.quantity}
                                    onChange={(e) => updateRow(row.id, "quantity", numericOnly(e.target.value))}
                                    inputMode="decimal"
                                    placeholder={isAr ? "الكمية / عدد الأسهم" : "Quantity"}
                                    className="h-12 sm:h-11 flex-1 min-w-[110px] border-4 border-black dark:border-white bg-white dark:bg-zinc-950 px-3 text-sm font-black font-mono text-black dark:text-white outline-none shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:shadow-[2px_2px_0px_rgba(255,255,255,1)]"
                                />
                                <input
                                    value={row.price}
                                    onChange={(e) => updateRow(row.id, "price", numericOnly(e.target.value))}
                                    inputMode="decimal"
                                    placeholder={isAr ? "سعر الشراء (اختياري)" : "Entry price (optional)"}
                                    className="h-12 sm:h-11 flex-1 min-w-[130px] border-4 border-black dark:border-white bg-white dark:bg-zinc-950 px-3 text-sm font-black font-mono text-black dark:text-white outline-none shadow-[2px_2px_0px_rgba(0,0,0,1)] dark:shadow-[2px_2px_0px_rgba(255,255,255,1)]"
                                />
                                {addRows.length > 1 && (
                                    <button
                                        type="button"
                                        onClick={() => removeRow(row.id)}
                                        className="h-11 w-11 flex items-center justify-center border-4 border-black dark:border-white bg-rose-100 hover:bg-rose-200 dark:bg-rose-950/40 text-rose-600 shadow-[2px_2px_0px_rgba(0,0,0,1)]"
                                        title={isAr ? "حذف هذا السطر" : "Remove row"}
                                    >
                                        <Trash2 className="h-4 w-4" />
                                    </button>
                                )}
                            </div>
                        ))}
                    </div>

                    <div className="max-sm:sticky max-sm:bottom-0 max-sm:mt-auto max-sm:-mx-4 max-sm:px-4 max-sm:py-3 max-sm:bg-emerald-50 max-sm:dark:bg-zinc-950 flex flex-col-reverse sm:flex-row sm:flex-wrap sm:items-center sm:justify-between gap-3 pt-2">
                        <button
                            type="button"
                            onClick={addRow}
                            className="h-11 sm:h-10 px-3 flex items-center justify-center sm:justify-start gap-1.5 border-2 border-black dark:border-white bg-white dark:bg-zinc-800 text-black dark:text-white font-black text-xs uppercase shadow-[2px_2px_0px_rgba(0,0,0,1)] active:translate-x-[1px] active:translate-y-[1px]"
                        >
                            <Plus className="h-4 w-4" />
                            {isAr ? "إضافة سهم آخر للقائمة" : "Add Another Stock"}
                        </button>

                        <div className="flex items-center gap-2">
                            <button
                                type="button"
                                onClick={() => setShowAdd(false)}
                                className="h-12 sm:h-10 flex-1 sm:flex-none px-4 border-2 border-black dark:border-white bg-zinc-200 dark:bg-zinc-700 text-black dark:text-white font-black text-xs uppercase shadow-[2px_2px_0px_rgba(0,0,0,1)]"
                            >
                                {isAr ? "إلغاء" : "Cancel"}
                            </button>
                            <button
                                type="button"
                                onClick={() => void handleBulkSave()}
                                disabled={busy}
                                className="h-12 sm:h-10 flex-[2] sm:flex-none px-5 flex items-center justify-center gap-2 border-4 border-black dark:border-white bg-emerald-400 text-black font-black text-xs uppercase tracking-widest shadow-[3px_3px_0px_rgba(0,0,0,1)] active:translate-x-[1px] active:translate-y-[1px] disabled:opacity-50"
                            >
                                {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Save className="h-4 w-4" />}
                                {isAr ? "حفظ وإضافة كل الأسهم دفعة واحدة" : "Save All Stocks"}
                            </button>
                        </div>
                    </div>
                </div>
              </PhoneFormPortal>
            )}

            {/* Summary tiles: on mobile retain the cash editor and holding count;
                equity/P&L already appear in the headline above. */}
            <div className="grid grid-cols-2 lg:grid-cols-4 gap-2 sm:gap-3">
                {!loadedEmptyPortfolio && <>
                <div className="hidden md:block min-w-0 rounded-xl border border-zinc-200 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-950/35 p-3">
                    <span className="text-[9px] font-black text-zinc-500 uppercase tracking-widest block mb-1">{isAr ? "القيمة السوقية" : "Market Value"}</span>
                    <span dir="ltr" className={`${styles.amount} text-lg font-black text-black dark:text-white font-mono`}>{money(totals?.market_value)}</span>
                    <span className="text-[9px] text-zinc-500 font-bold block">{isAr ? "ج.م" : "EGP"}</span>
                </div>
                <div className="hidden md:block min-w-0 rounded-xl border border-zinc-200 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-950/35 p-3">
                    <span className="text-[9px] font-black text-zinc-500 uppercase tracking-widest block mb-1">{isAr ? "الربح / الخسارة" : "P / L"}</span>
                    <span className={`text-lg font-black font-mono flex items-center gap-1.5 ${profitTone}`}>
                        {totalProfit === null ? null : totalProfit >= 0 ? <TrendingUp className="w-4 h-4" /> : <TrendingDown className="w-4 h-4" />}
                        <bdi dir="ltr" className={styles.amount}>{money(totalProfit)}</bdi>
                    </span>
                    <span dir="ltr" className={`text-[9px] font-black font-mono block ${profitTone}`}>
                        {totals?.profit_pct != null && totals.profit_pct >= 0 ? "+" : ""}{money(totals?.profit_pct)}%
                    </span>
                </div>
                </>}
                <div className={`${editingCash ? styles.cashEditing : ""} min-w-0 rounded-xl border border-zinc-200 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-950/35 p-3`}>
                    <span className="text-[9px] font-black text-zinc-500 uppercase tracking-widest block mb-1">{isAr ? "السيولة" : "Cash"}</span>
                    {editingCash ? (
                        <div className={styles.cashEditor}>
                            <input
                                aria-label={isAr ? "مبلغ السيولة — ج.م" : "Cash amount — EGP"}
                                dir="ltr"
                                value={cashDraft}
                                onChange={(e) => setCashDraft(numericOnly(e.target.value))}
                                inputMode="decimal"
                                className={`${styles.cashInput} border-2 border-black dark:border-white bg-white dark:bg-zinc-900 px-2 font-black font-mono text-black dark:text-white outline-none`}
                            />
                            <div className={styles.cashActions}>
                                <button onClick={() => void handleSaveCash()} disabled={busy} className="flex items-center justify-center border-2 border-black dark:border-white bg-emerald-400 text-black" aria-label={isAr ? "حفظ القيمة" : "Save value"} title={isAr ? "حفظ القيمة" : "Save value"}>
                                    <Check className="h-4 w-4" />
                                </button>
                                <button onClick={() => void handleDepositCash()} disabled={busy} className="flex items-center gap-1 px-2 border-2 border-black dark:border-white bg-amber-400 text-black" title={isAr ? "إيداع المبلغ على السيولة الحالية" : "Deposit amount on top of current cash"}>
                                    <Plus className="h-4 w-4" />
                                    <span className="text-[10px] font-black">{isAr ? "إيداع" : "Deposit"}</span>
                                </button>
                                <button onClick={() => { setEditingCash(false); setCashDraft(snapshot?.cash_balance ? String(Math.round(snapshot.cash_balance)) : "0"); }} className="flex items-center justify-center border-2 border-black dark:border-white bg-white dark:bg-zinc-800 text-black dark:text-white" aria-label={isAr ? "إلغاء تعديل السيولة" : "Cancel cash edit"} title={isAr ? "إلغاء" : "Cancel"}>
                                    <X className="h-4 w-4" />
                                </button>
                            </div>
                        </div>
                    ) : (
                        <button onClick={() => setEditingCash(true)} className="min-w-0 max-w-full text-start group" title={isAr ? "اضغط للتعديل" : "Click to edit"}>
                            <span className="text-lg font-black text-black dark:text-white font-mono flex items-center gap-1.5 group-hover:text-amber-500 transition-colors">
                                <Coins className="w-4 h-4 text-amber-500" />
                                <bdi dir="ltr" className={styles.amount}>{money(snapshot?.cash_balance)}</bdi>
                            </span>
                            <span className="text-[9px] text-zinc-500 font-bold block">{isAr ? "اضغط للتعديل" : "Click to edit"}</span>
                        </button>
                    )}
                </div>
                {!loadedEmptyPortfolio && <div className="hidden md:block min-w-0 rounded-xl border border-zinc-200 dark:border-zinc-700 bg-zinc-50 dark:bg-zinc-950/35 p-3">
                    <span className="text-[9px] font-black text-zinc-500 uppercase tracking-widest block mb-1">{isAr ? "إجمالي المحفظة" : "Total Equity"}</span>
                    <span className="text-lg font-black text-black dark:text-white font-mono flex items-center gap-1.5">
                        <BadgeDollarSign className="w-4 h-4 text-indigo-500" />
                        <bdi dir="ltr" className={styles.amount}>{money(totals?.equity)}</bdi>
                    </span>
                    <span className="text-[9px] text-zinc-500 font-bold block">{positions.length} {isAr ? "سهم" : "stocks"}</span>
                </div>}
            </div>

            {/* 2-Column Bento Workspace */}
            {loadedEmptyPortfolio && <button type="button" aria-expanded={showEmptyAdvanced} onClick={() => setShowEmptyAdvanced(value => !value)} className="min-h-10 rounded-lg border border-zinc-300 px-3 text-xs font-bold dark:border-zinc-700">
                {showEmptyAdvanced ? (isAr ? "إخفاء تفاصيل المحفظة المتقدمة" : "Hide advanced portfolio details") : (isAr ? "عرض تفاصيل المحفظة المتقدمة" : "Show advanced portfolio details")}
            </button>}
            <div className="grid grid-cols-1 xl:grid-cols-12 gap-5 items-start">
                {/* Main Column: Holdings (front & center), Performance & Transactions */}
                <div className="xl:col-span-8 space-y-5 min-w-0">
                    {/* Positions Card */}
                    <div className="rounded-2xl border border-zinc-200 dark:border-zinc-700 bg-zinc-50/40 dark:bg-zinc-950/30 p-3 sm:p-4 space-y-3">
                        <div className="flex flex-wrap items-center justify-between gap-3">
                            <div className="flex items-center gap-2">
                                <h3 className="text-sm sm:text-base font-black text-black dark:text-white">
                                    {isAr ? "الحيازات الحالية" : "Current Holdings"}
                                </h3>
                                <span className="rounded-full bg-zinc-200 dark:bg-zinc-800 px-2.5 py-0.5 text-xs font-black font-mono text-zinc-700 dark:text-zinc-300">
                                    {positions.length}
                                </span>
                            </div>

                            {positions.length > 5 && (
                                <div className="flex flex-wrap items-center gap-2">
                                    <div className="relative">
                                        <Search className="w-3.5 h-3.5 text-zinc-400 absolute top-1/2 -translate-y-1/2 start-2.5 pointer-events-none" />
                                        <input
                                            type="text"
                                            value={holdingsQuery}
                                            onChange={(e) => setHoldingsQuery(e.target.value)}
                                            placeholder={isAr ? "بحث بالرمز..." : "Filter symbol..."}
                                            className="h-8 w-36 sm:w-44 ps-8 pe-2.5 rounded-lg border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-zinc-900 text-xs font-bold text-black dark:text-white outline-none focus:border-emerald-500"
                                        />
                                    </div>
                                    <div className="flex items-center gap-1 rounded-lg border border-zinc-200 dark:border-zinc-700 bg-white dark:bg-zinc-900 p-0.5 text-[11px] font-bold">
                                        {(
                                            [
                                                ["default", isAr ? "الافتراضي" : "Default"],
                                                ["value", isAr ? "القيمة" : "Value"],
                                                ["pnl", isAr ? "الربح %" : "P/L %"],
                                            ] as const
                                        ).map(([key, label]) => (
                                            <button
                                                key={key}
                                                type="button"
                                                onClick={() => setSortBy(key)}
                                                className={`px-2 py-1 rounded-md transition-colors cursor-pointer ${
                                                    sortBy === key
                                                        ? "bg-black dark:bg-white text-white dark:text-black font-black"
                                                        : "text-zinc-600 dark:text-zinc-400 hover:text-black dark:hover:text-white"
                                                }`}
                                            >
                                                {label}
                                            </button>
                                        ))}
                                    </div>
                                </div>
                            )}
                        </div>

                        {loading ? (
                            <div className="flex items-center justify-center py-12">
                                <Loader2 className="w-6 h-6 animate-spin text-emerald-500" />
                            </div>
                        ) : !snapshot?.ok ? (
                            <p role="status" className="text-sm text-zinc-500">{isAr ? "تعذّر تأكيد بيانات المحفظة الآن. جرّب التحديث مرة أخرى." : "Portfolio details could not be confirmed. Please try refreshing."}</p>
                        ) : loadedEmptyPortfolio ? (
                            <div className="rounded-xl border border-dashed border-zinc-300 bg-zinc-50 p-4 dark:border-zinc-700 dark:bg-zinc-950/30">
                                <div className="flex items-start gap-3">
                                    <Wallet className="mt-0.5 h-5 w-5 shrink-0 text-zinc-500" />
                                    <div className="min-w-0 flex-1">
                                        <p className="text-sm font-bold text-zinc-800 dark:text-zinc-200">{isAr ? "ابدأ بإضافة أسهمك لمتابعة محفظتك" : "Add your holdings to track your portfolio"}</p>
                                        <p className="mt-1 text-xs leading-5 text-zinc-600 dark:text-zinc-400">{isAr ? "تقدر تضيفها يدويًا، أو تسأل ARTORO عن سهم. لو أرسلت صورة، يحللها ARTORO، ويمكنك تسجيل المراكز يدويًا بعد مراجعتها." : "Add them manually or ask ARTORO about a stock. If you share a screenshot, ARTORO can analyze it; review the details before adding holdings manually."}</p>
                                        <div className="mt-3 flex flex-wrap gap-2">
                                            <Link href="/chat" prefetch={false} className="inline-flex min-h-10 items-center gap-2 rounded-md bg-sky-200 px-3 text-xs font-black text-black">
                                                <MessageSquare className="h-4 w-4" />{isAr ? "اسأل ARTORO عن محفظتي" : "Ask ARTORO about my portfolio"}
                                            </Link>
                                            <button type="button" onClick={() => setShowAdd(true)} className="inline-flex min-h-10 items-center gap-2 rounded-md bg-emerald-400 px-3 text-xs font-black text-black">
                                                <Plus className="h-4 w-4" />{isAr ? "أضف الأسهم يدويًا" : "Add holdings manually"}
                                            </button>
                                        </div>
                                    </div>
                                </div>
                            </div>
                        ) : filteredPositions.length === 0 ? (
                            <div className="py-8 text-center text-xs font-bold text-zinc-500">
                                {isAr ? "لا توجد أسهم مطابقة للبحث." : "No holdings match your filter."}
                            </div>
                        ) : (
                            <div className="overflow-x-auto">
                                <table className={`${styles.holdings} w-full text-sm`}>
                                    <thead>
                                        <tr className="border-b border-zinc-200 dark:border-zinc-800 text-[10px] font-black text-zinc-500 uppercase tracking-widest">
                                            <th className="py-3 pr-3 text-right">{isAr ? "السهم" : "Stock"}</th>
                                            <th className="py-3 px-2 text-right">{isAr ? "العدد" : "Qty"}</th>
                                            <th className="py-3 px-2 text-right">{isAr ? "متوسط الشراء" : "Avg Cost"}</th>
                                            <th className="py-3 px-2 text-right">{isAr ? "آخر سعر" : "Last"}</th>
                                            <th className="py-3 px-2 text-right">{isAr ? "القيمة" : "Value"}</th>
                                            <th className="py-3 px-2 text-right">{isAr ? "الربح/الخسارة" : "P/L"}</th>
                                            <th className="py-3 pl-3 text-left">{isAr ? "إجراءات" : "Actions"}</th>
                                        </tr>
                                    </thead>
                                    <tbody>
                                        {filteredPositions.map((row) => {
                                            const isEditing = editingId === row.id;
                                            const profitPositive = (row.profit_value ?? 0) >= 0;
                                            return (
                                                <tr key={row.id} className="border-b-2 border-zinc-200 dark:border-zinc-800/60 hover:bg-zinc-50 dark:hover:bg-zinc-950/40 transition-colors">
                                                    <td data-label={isAr ? "السهم" : "Stock"} className="py-3 pr-3">
                                                        <div className="flex items-center gap-2">
                                                            <span className="font-black text-black dark:text-white uppercase">{row.symbol}</span>
                                                            {row.name && <span className="text-[10px] text-zinc-500 font-bold truncate max-w-[140px] hidden sm:block">{row.name}</span>}
                                                        </div>
                                                    </td>
                                                    <td data-label={isAr ? "العدد" : "Quantity"} className="py-3 px-2 font-mono font-bold text-black dark:text-white">
                                                        {isEditing ? (
                                                            <input value={editQty} onChange={(e) => setEditQty(numericOnly(e.target.value))} inputMode="decimal" placeholder={String(row.quantity ?? "")} className="h-8 w-20 border-2 border-black dark:border-white bg-white dark:bg-zinc-900 px-2 text-xs font-mono outline-none" />
                                                        ) : (
                                                            money(row.quantity, 0)
                                                        )}
                                                    </td>
                                                    <td data-label={isAr ? "متوسط الشراء" : "Average cost"} className="py-3 px-2 font-mono text-zinc-600 dark:text-zinc-300">
                                                        {isEditing ? (
                                                            <input value={editPrice} onChange={(e) => setEditPrice(numericOnly(e.target.value))} inputMode="decimal" placeholder={String(row.entry_price ?? "")} className="h-8 w-20 border-2 border-black dark:border-white bg-white dark:bg-zinc-900 px-2 text-xs font-mono outline-none" />
                                                        ) : (
                                                            money(row.entry_price)
                                                        )}
                                                    </td>
                                                    <td data-label={isAr ? "آخر سعر" : "Last price"} className="py-3 px-2 font-mono text-zinc-600 dark:text-zinc-300">{money(row.last_price)}
                                                        <span className="mt-1 block text-[11px] text-zinc-500">{row.price_updated_at ? row.price_updated_at.slice(0,10) : (isAr ? "تاريخ السعر غير متاح" : "Price date unavailable")}</span></td>
                                                    <td data-label={isAr ? "القيمة" : "Value"} className="py-3 px-2 font-mono font-black text-black dark:text-white">{money(row.market_value)}</td>
                                                    <td data-label={isAr ? "الربح/الخسارة" : "P/L"} className="py-3 px-2">
                                                        <div className={`font-mono font-black ${row.profit_value === null ? "text-zinc-500" : profitPositive ? "text-emerald-600 dark:text-emerald-400" : "text-rose-600 dark:text-rose-400"}`}>
                                                            {row.profit_value !== null && profitPositive ? "+" : ""}{money(row.profit_value)}
                                                        </div>
                                                        <div className={`text-[10px] font-bold font-mono ${row.profit_pct === null ? "text-zinc-500" : profitPositive ? "text-emerald-600/80 dark:text-emerald-400/80" : "text-rose-600/80 dark:text-rose-400/80"}`}>
                                                            {row.profit_pct !== null && row.profit_pct >= 0 ? "+" : ""}{money(row.profit_pct)}%
                                                        </div>
                                                    </td>
                                                    <td data-label={isAr ? "إجراءات" : "Actions"} className="py-3 pl-3">
                                                        <div className="flex items-center justify-end gap-1.5">
                                                            {isEditing ? (
                                                                <>
                                                                    <button onClick={() => void handleSaveEdit(row)} disabled={busy} className="h-8 w-8 flex items-center justify-center border-2 border-black dark:border-white bg-emerald-400 text-black" title={isAr ? "حفظ" : "Save"}>
                                                                        <Check className="h-4 w-4" />
                                                                    </button>
                                                                    <button onClick={() => setEditingId(null)} className="h-8 w-8 flex items-center justify-center border-2 border-black dark:border-white bg-white dark:bg-zinc-800 text-black dark:text-white" title={isAr ? "إلغاء" : "Cancel"}>
                                                                        <X className="h-4 w-4" />
                                                                    </button>
                                                                </>
                                                            ) : (
                                                                <>
                                                                    <button onClick={() => { setEditingId(row.id); setEditQty(row.quantity !== null ? String(row.quantity) : ""); setEditPrice(row.entry_price !== null ? String(row.entry_price) : ""); }} className="h-8 w-8 flex items-center justify-center border-2 border-black dark:border-white bg-amber-300 text-black" title={isAr ? "تعديل" : "Edit"}>
                                                                        <Pencil className="h-4 w-4" />
                                                                    </button>
                                                                    <button onClick={() => void handleSell(row)} disabled={busy} className="h-8 w-8 flex items-center justify-center border-2 border-black dark:border-white bg-cyan-400 text-black" title={isAr ? "تسجيل بيع" : "Record sell"}>
                                                                        <BadgeDollarSign className="h-4 w-4" />
                                                                    </button>
                                                                    <button onClick={() => void handleRemove(row)} disabled={busy} className="h-8 w-8 flex items-center justify-center border-2 border-black dark:border-white bg-red-400 text-black" title={isAr ? "حذف" : "Remove"}>
                                                                        <Trash2 className="h-4 w-4" />
                                                                    </button>
                                                                </>
                                                            )}
                                                        </div>
                                                    </td>
                                                </tr>
                                            );
                                        })}
                                    </tbody>
                                </table>
                            </div>
                        )}
                    </div>

                    {(!loadedEmptyPortfolio || showEmptyAdvanced) && <>
                        <PortfolioPerformanceDashboard userId={user?.id || null} snapshot={snapshot} isAr={isAr} supplied={reportState} />
                        <PortfolioTransactions snapshot={snapshot} events={reportState.report?.transactions || []} isAr={isAr} initialSale={saleDraft}
                            onSaved={async()=>{ await load(true); reportState.refresh(); onPortfolioUpdated?.(); }} />
                    </>}
                </div>

                {/* Side Rail: Concentration, Stress Simulator & Dividends */}
                <div className="xl:col-span-4 space-y-5 min-w-0 xl:sticky xl:top-44">
                    {(!loadedEmptyPortfolio || showEmptyAdvanced) && <>
                        <PortfolioOverview report={reportState.report} snapshot={snapshot} isAr={isAr} loading={reportState.loading} error={reportState.error} onRefresh={reportState.refresh} compact />
                        <PortfolioDividendsCard positions={snapshot?.positions || []} />
                    </>}
                </div>
            </div>

            <p className="text-[10px] text-zinc-500 font-bold text-center uppercase tracking-wider">
                {isAr
                    ? "الأسعار آخر إغلاق من قاعدة البيانات — تحدّث تلقائياً مع كل جلسة"
                    : "Prices from latest DB close — refreshed with every session"}
            </p>
              </>
            )}
        </section>
    );
}
