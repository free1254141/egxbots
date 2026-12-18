import { IntentPlan, ToolResult } from "./types";
import { AI_CONFIG } from "./config";
import { classificationMatchesSector } from "./sector-taxonomy";
import { searchWeb } from "./web-search";
import { isEgxSessionOpen, fetchLiveStockIndicators } from "./live-stock-updater";
import { getCorporateActionsForSymbols, formatCorporateActionsSummary, CORPORATE_ACTIONS_QUERY_PATTERN } from "./corporate-actions";
import { sanitizeNewsRows, summarizeNewsEvidence } from "./news-evidence";
import { groundedDisclosureChatEnabled, projectVerifiedDisclosureForChat, VERIFIED_DISCLOSURE_CHAT_COLUMNS } from "./grounded-disclosure-chat";
import {
    getPortfolioSnapshot, addPortfolioPosition, updatePortfolioPosition,
    removePortfolioPosition, sellPortfolioPosition, setPortfolioCash, addPortfolioCash,
} from "./portfolio-tools";
import { attachEvidenceContract } from "./evidence";
import { validatedObservationDate } from "./facts";
import { todayInCairo } from "./cairo-date";
import { paymentsEnabled, filterByDelay } from "./plan-gate";
import { fetchRecommendationPages, positiveRecommendationPrice, recommendationPerformance, summarizeRecommendationEvidence } from "./recommendation-evidence";
import { bollingerScanUnsupportedReason, bollingerTouchEvidence, consistentDailyRange, explicitBollingerPreset, requestedAllScanRows, requestedRsiCriterion, satisfiesNumericCriterion, scanSessionRows } from "./scan-request";

function normalizeArabic(str: string): string {
    return str
        .replace(/[أإآ]/g, "ا")
        .replace(/ة/g, "ه")
        .replace(/ى/g, "ي")
        .replace(/ؤ/g, "و")
        .toLowerCase();
}

export function formatRecDuration(dateStr: string): string {
    if (!dateStr) return "";
    const createdDate = new Date(dateStr);
    const now = new Date();
    const diffMs = now.getTime() - createdDate.getTime();
    const diffDays = Math.floor(diffMs / (1000 * 60 * 60 * 24));
    const dateFormatted = dateStr.slice(0, 10);
    if (diffDays <= 0) return `اليوم (${dateFormatted})`;
    if (diffDays === 1) return `منذ يوم واحد (${dateFormatted})`;
    if (diffDays === 2) return `منذ يومين (${dateFormatted})`;
    if (diffDays < 7) return `منذ ${diffDays} أيام (${dateFormatted})`;
    const diffWeeks = Math.floor(diffDays / 7);
    if (diffWeeks === 1) return `منذ أسبوع (${dateFormatted})`;
    if (diffWeeks === 2) return `منذ أسبوعين (${dateFormatted})`;
    if (diffWeeks <= 4) return `منذ ${diffWeeks} أسابيع (${dateFormatted})`;
    return `منذ ${diffDays} يوماً (${dateFormatted})`;
}

export function getWeekDateRanges(baseDate = new Date()) {
    const d = new Date(baseDate);
    const day = d.getDay(); // 0 is Sunday in EGX trading week
    const sunday = new Date(d);
    sunday.setDate(d.getDate() - day);
    sunday.setHours(0, 0, 0, 0);

    const prevSunday = new Date(sunday);
    prevSunday.setDate(sunday.getDate() - 7);
    prevSunday.setHours(0, 0, 0, 0);

    const prevSaturday = new Date(sunday);
    prevSaturday.setMilliseconds(-1);

    return {
        thisWeekStart: sunday.toISOString(),
        lastWeekStart: prevSunday.toISOString(),
        lastWeekEnd: prevSaturday.toISOString()
    };
}

export const EGYPTIAN_MUTUAL_FUNDS: Record<string, { name: string; nameAr: string; type: string; category: "money_market" | "gold" | "equity" | "savings" | "index" }> = {
    "BMM": {
        name: "Beltone Money Market Fund",
        nameAr: "صندوق بلتون للسيولة النقدية (BMM)",
        type: "صندوق استثمار نقدي ذو عائد يومي تراكمي للسيولة والتحوط (منخفض المخاطر)",
        category: "money_market"
    },
    "AZST": {
        name: "Azimut Opportunity Equity Fund",
        nameAr: "صندوق أزيموت لفرص الأسهم (AZST)",
        type: "صندوق استثمار في الأسهم المصرية",
        category: "equity"
    },
    "AZGD": {
        name: "Azimut Gold Fund",
        nameAr: "صندوق أزيموت للذهب (AZGD)",
        type: "صندوق استثمار في الذهب والمعادن النفيسة",
        category: "gold"
    },
    "AZSD": {
        name: "Azimut Savings Fund",
        nameAr: "صندوق أزيموت للادخار (AZSD)",
        type: "صندوق ادخار ذو عائد ثابت",
        category: "savings"
    },
    "AZEM": {
        name: "Azimut Egypt Fund",
        nameAr: "صندوق أزيموت مصر (AZEM)",
        type: "صندوق استثمار في الأسهم",
        category: "equity"
    },
    "CI30": {
        name: "CI30 Index Fund",
        nameAr: "صندوق مؤشر سي آي كابيتال EGX30 (CI30)",
        type: "صندوق مؤشرات متداول يتبع مؤشر EGX30",
        category: "index"
    },
    "EGFD": {
        name: "EFG Hermes Money Market",
        nameAr: "صندوق إي إف جي هيرميس للسيولة النقدية",
        type: "صندوق نقد للسيولة ذو عائد يومي",
        category: "money_market"
    },
};

// Symbols that are indices, currencies, funds, or non-stock entities — must never appear in stock rankings
const NON_EQUITY_SYMBOLS = new Set([
    "USD", "USDEGP", "USDMXN", "USDEUR", "USDGBP",
    "EGX30", "EGX70", "EGX100", "EGX", "INDEX",
    "TASI", "DFM", "ADX", "QE", "MSM",
    ...Object.keys(EGYPTIAN_MUTUAL_FUNDS)
]);

export interface StructuredToolOutput {
    results: ToolResult[];
    formattedText: string;
}

async function fetchAccumulationMarketAlternatives(
    supabase: any,
    targetDate?: string | null,
    limit = 10
): Promise<{ stocks: any[]; date: string | null }> {
    try {
        let techQuery = supabase
            .from("stock_technical_indicators")
            .select("symbol, close, rsi_14, change_pct, volume, vol_sma20, momentum_10, date")
            .order("date", { ascending: false })
            .limit(300);
        if (targetDate) techQuery = techQuery.eq("date", targetDate);
        const { data: techRows, error } = await techQuery;
        if (error || !techRows || techRows.length === 0) return { stocks: [], date: targetDate || null };
        const latestDate = targetDate || techRows[0].date;
        const todayTechs = techRows.filter((r: any) => r.date === latestDate && !NON_EQUITY_SYMBOLS.has(String(r.symbol).toUpperCase()));

        const sorted = todayTechs
            .filter((r: any) => Number(r.close || 0) > 0)
            .sort((a: any, b: any) => {
                const volRatioA = a.volume != null && Number(a.vol_sma20) > 0 ? Number(a.volume) / Number(a.vol_sma20) : 0;
                const volRatioB = b.volume != null && Number(b.vol_sma20) > 0 ? Number(b.volume) / Number(b.vol_sma20) : 0;
                const changeA = Number(a.change_pct || 0);
                const changeB = Number(b.change_pct || 0);
                const rsiA = Number(a.rsi_14 || 50);
                const rsiB = Number(b.rsi_14 || 50);
                const scoreA = volRatioA * 2 + changeA + (rsiA >= 45 && rsiA <= 75 ? 2 : 0);
                const scoreB = volRatioB * 2 + changeB + (rsiB >= 45 && rsiB <= 75 ? 2 : 0);
                return scoreB - scoreA;
            })
            .slice(0, limit);

        const syms = sorted.map((r: any) => String(r.symbol).toUpperCase());
        const { data: stocksData } = await supabase.from("stocks").select("symbol, name").in("symbol", syms);
        const nameMap = new Map((stocksData || []).map((s: any) => [String(s.symbol).toUpperCase(), s.name || s.symbol]));

        const stocks = sorted.map((r: any) => {
            const sym = String(r.symbol).toUpperCase();
            const volRatio = r.volume != null && Number(r.vol_sma20) > 0 ? Number((Number(r.volume) / Number(r.vol_sma20)).toFixed(2)) : null;
            return {
                symbol: sym,
                name: nameMap.get(sym) || sym,
                close: Number(r.close),
                change_pct: r.change_pct != null ? Number(r.change_pct) : null,
                volume: r.volume != null ? Number(r.volume) : null,
                vol_ratio: volRatio,
                rsi_14: r.rsi_14 != null ? Number(r.rsi_14) : null,
                momentum_10: r.momentum_10 != null ? Number(r.momentum_10) : null,
                is_market_alternative: true,
            };
        });

        return { stocks, date: latestDate };
    } catch (e) {
        console.warn("Error fetching accumulation alternatives:", e);
        return { stocks: [], date: targetDate || null };
    }
}

export async function executeStructuredTools(
    supabase: any,
    plan: IntentPlan,
    apiKeys: string[],
    userId: string = "",
    sessionId: string = "",
    userMessage: string = "",
    history: Array<{ role: string; content: string }> = [],
    userIsPro: boolean = false
): Promise<StructuredToolOutput> {
    const results: ToolResult[] = [];
    const textParts: string[] = [];
    const finalize = (formattedText: string): StructuredToolOutput =>
        attachEvidenceContract({ results, formattedText });

    const now = new Date().toISOString();
    const symbols = plan.entities.symbols || [];
    const requestedDate = plan.entities.requested_date || null;
    const requestedStartDate = plan.entities.requested_start_date || null;
    const requestedEndDate = plan.entities.requested_end_date || null;
    const excludedSectors = (plan.entities.excluded_sectors || []).map(normalizeArabic);

    // Explicit count requests ("أقوى 5 أسهم", "أرخص 10 أسهم", "أول 3 أسهم") cap every list,
    // otherwise rankings fall back to their default depths. Arabic-Indic digits (٥٠)
    // are normalized to ASCII before matching.
    const countInput = userMessage.replace(/[٠-٩]/g, d => String("٠١٢٣٤٥٦٧٨٩".indexOf(d)));
    const countMatch = countInput.match(/(?:^|[\s،,])(\d{1,2})\s*(?:سهم|سمهم|أسهم|اسهم|شرك[هة]|سهما|أسهما)(?:[\s،,.]|$)/);
    const requestedCount = countMatch ? Math.min(Math.max(parseInt(countMatch[1], 10), 1), 50) : null;

    const isExcludedSector = (value: unknown): boolean => {
        if (!excludedSectors.length) return false;
        return (plan.entities.excluded_sectors || []).some(excluded => classificationMatchesSector(value, excluded));
    };

    // ===== "My Portfolio" (محفظتى) management tool =====
    // Parses quantities/prices from natural Arabic text and applies the
    // requested operation against the user's Supabase positions/cash.
    if (plan.tools.includes("manage_portfolio")) {
        const operation = (plan.entities as any).portfolio_operation || "view";
        const fmtMoney = (v: number | null | undefined) => {
            if (v === null || v === undefined || !Number.isFinite(v)) return "—";
            return v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
        };

        try {
            if (!userId) {
                results.push({ tool: "manage_portfolio", source: "portfolio", data_time: now, symbols: [], data_type: "cached", data: { ok: false, message: "محتاج تسجل دخول الأول عشان أدير محفظتك." }, error: "no user" });
            } else if (operation === "view") {
                const snapshot = await getPortfolioSnapshot(supabase, userId);
                results.push({ tool: "manage_portfolio", source: "positions", data_time: now, symbols: snapshot.positions.map((p) => p.symbol), data_type: "cached", data: snapshot });
            } else if (operation === "cash_set" || operation === "cash_add") {
                // Absolute "السيولة اللي معايا 50 ألف" vs add/deposit "ضيف 20 ألف
                // سيولة" — the amount parser tolerates both bare and scaled figures.
                const amount = parseCashAmountFromArabicText(userMessage) ?? parseMoneyFromArabicText(userMessage);
                if (amount === null) {
                    results.push({ tool: "manage_portfolio", source: "portfolio", data_time: now, symbols: [], data_type: "cached", data: { ok: false, message: operation === "cash_add" ? "محتاج قيمة الإيداع بالأرقام — مثلاً: «ضيف 50 ألف سيولة»." : "محتاج قيمة السيولة بالأرقام — مثلاً: «السيولة اللي معايا 50 ألف جنيه»." } });
                } else {
                    const res = operation === "cash_add"
                        ? await addPortfolioCash(supabase, userId, amount)
                        : await setPortfolioCash(supabase, userId, amount);
                    results.push({ tool: "manage_portfolio", source: "portfolio", data_time: now, symbols: [], data_type: "cached", data: res });
                }
            } else {
                // add / update / remove / sell need a symbol
                const targetSymbol = (symbols.length > 0 ? symbols[0] : null) || parseSymbolFromArabicText(userMessage);
                if (!targetSymbol) {
                    results.push({ tool: "manage_portfolio", source: "portfolio", data_time: now, symbols: [], data_type: "cached", data: { ok: false, message: "قولي رمز السهم اللي عايز تعدّله في محفظتك (مثلاً: COMI أو EAST)." } });
                } else {
                    const quantity = parseQuantityFromArabicText(userMessage);
                    const price = parseMoneyFromArabicText(userMessage);
                    let res: { ok: boolean; message: string };
                    if (operation === "add") {
                        res = quantity === null
                            ? { ok: false, message: `محتاج أعرف عدد أسهم ${targetSymbol} — مثلاً: «عندي 200 سهم COMI».` }
                            : await addPortfolioPosition(supabase, userId, targetSymbol, quantity, price);
                    } else if (operation === "update") {
                        res = await updatePortfolioPosition(supabase, userId, targetSymbol, quantity, price);
                    } else if (operation === "remove") {
                        res = await removePortfolioPosition(supabase, userId, targetSymbol);
                    } else {
                        res = await sellPortfolioPosition(supabase, userId, targetSymbol, quantity, price);
                    }
                    results.push({ tool: "manage_portfolio", source: "positions", data_time: now, symbols: [targetSymbol], data_type: "cached", data: { ...res, operation, persisted: res.ok === true } });
                }
            }
        } catch (e: any) {
            console.error("Portfolio management tool failed:", e);
            results.push({ tool: "manage_portfolio", source: "portfolio", data_time: now, symbols: [], data_type: "cached", data: { ok: false, message: "حصل خطأ مؤقت في إدارة المحفظة." }, error: "portfolio_tool_failed" });
        }

        // A read is evidence for an analysis, so continue to the market tools
        // in a compound plan. Writes remain transactional and stop here.
        if (operation !== "view" || plan.tools.length === 1) {
            const portfolioMessage = results[results.length - 1]?.data?.message || "";
            return {
                results,
                formattedText: `### إدارة المحفظة\n${portfolioMessage}`,
            };
        }
    }

    const dataDateQuality = (date: unknown, maxAgeDays: number, requested: string | null = null) => {
        const value = String(date || "").slice(0, 10);
        if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return { ok: false, reason: "missing_date" };
        if (requested && value !== requested) return { ok: false, reason: "date_mismatch" };
        const ageDays = Math.floor((Date.now() - Date.parse(`${value}T23:59:59Z`)) / 86400000);
        return { ok: ageDays <= maxAgeDays, reason: ageDays <= maxAgeDays ? null : "stale", ageDays };
    };

    if (plan.tools.includes("get_price_history")) {
        if (symbols.length === 0) {
            try {
                const { data: latestDateRow } = await supabase.from("stock_prices").select("date").eq("exchange", "EGX").order("date", { ascending: false }).limit(1);
                const latestDate = latestDateRow?.[0]?.date;
                if (!latestDate) throw new Error("No recorded price date for period ranking");
                const isWtd = /(?:اسبوع|wtd)/i.test(userMessage) || /(?:اسبوع|wtd)/i.test(plan.entities?.requested_date || "") || plan.entities?.requested_date === "wtd";
                const isMtd = !isWtd && (/(?:شهر|mtd)/i.test(userMessage) || /(?:شهر|mtd)/i.test(plan.entities?.requested_date || "") || plan.entities?.requested_date === "mtd");
                
                const year = latestDate.slice(0, 4);
                let startGte = `${year}-01-01`;
                let startLte = `${year}-01-10`;
                let periodType = "YTD";
                let periodLabel = `من أول إغلاق متاح في بداية العام ${year} (YTD)`;
                let startPeriod = startGte;

                const currentMonthPrefix = latestDate.slice(0, 7);
                if (isWtd) {
                    const dateObj = new Date(latestDate);
                    const day = dateObj.getUTCDay();
                    const sunday = new Date(dateObj);
                    sunday.setUTCDate(dateObj.getUTCDate() - day);
                    const sunStr = sunday.toISOString().split("T")[0];

                    const { data: wRow } = await supabase.from("stock_prices")
                        .select("date")
                        .gte("date", sunStr)
                        .order("date", { ascending: true })
                        .limit(1);
                    const wStart = wRow?.[0]?.date || sunStr;
                    
                    startGte = wStart;
                    const lteDate = new Date(wStart);
                    lteDate.setUTCDate(lteDate.getUTCDate() + 2);
                    startLte = lteDate.toISOString().split("T")[0];
                    periodType = "WTD";
                    periodLabel = `من بداية الأسبوع الحالي (${wStart}) حتى ${latestDate}`;
                    startPeriod = wStart;
                } else if (isMtd) {
                    const { data: mRow } = await supabase.from("stock_prices")
                        .select("date")
                        .gte("date", currentMonthPrefix + "-01")
                        .order("date", { ascending: true })
                        .limit(1);
                    const mStart = mRow?.[0]?.date || (currentMonthPrefix + "-01");
                    startGte = mStart;
                    startLte = currentMonthPrefix + "-07";
                    periodType = "MTD";
                    periodLabel = `من بداية الشهر الحالي (${currentMonthPrefix}) حتى ${latestDate}`;
                    startPeriod = mStart;
                }

                const { data: startPrices } = await supabase.from("stock_prices")
                    .select("symbol, close, date")
                    .gte("date", startGte)
                    .lte("date", startLte)
                    .eq("exchange", "EGX")
                    .order("date", { ascending: true });
                const { data: endPrices } = await supabase.from("stock_prices")
                    .select("symbol, close, date, volume")
                    .eq("date", latestDate).eq("exchange", "EGX");
                const { data: stocksData } = await supabase.from("stocks").select("symbol, name");
                const sMap = new Map((stocksData || []).map((s: any) => [s.symbol, s.name]));

                const startMap = new Map();
                (startPrices || []).forEach((p: any) => {
                    if (!startMap.has(p.symbol)) startMap.set(p.symbol, Number(p.close));
                });

                const wantsLiquidity = /(?:سيول|تداول|حجم)/i.test(userMessage);
                const wantsLowest = /(?:اقل|أقل|ارخص|أرخص|ادنى|أدنى)/i.test(userMessage);
                const wantsCheapest = /(?:ارخص|أرخص)/i.test(userMessage)
                    || /(?:اقل|أقل|ادنى|أدنى|اخفض|أخفض).{0,15}(?:سعر|سعرا)/i.test(userMessage)
                    || /(?:سعر).{0,10}(?:اقل|أقل|ادنى|أدنى|اخفض|أخفض)/i.test(userMessage);

                const rankingList = (endPrices || []).map((p: any) => {
                    const sClose = startMap.get(p.symbol);
                    if (!sClose || sClose <= 0) return null;
                    const retPct = ((Number(p.close) - sClose) / sClose) * 100;
                    const hasVolume = p.volume != null && !isNaN(Number(p.volume)) && Number(p.volume) > 0;
                    const liquidity = hasVolume && p.close != null && Number(p.close) > 0 ? Number(p.close) * Number(p.volume) : null;
                    return {
                        symbol: p.symbol,
                        name: sMap.get(p.symbol) || p.symbol,
                        start_price: Number(sClose).toFixed(2),
                        current_price: Number(p.close).toFixed(2),
                        return_pct: Number(retPct.toFixed(2)),
                        ytd_return_pct: Number(retPct.toFixed(2)),
                        mtd_return_pct: Number(retPct.toFixed(2)),
                        volume: hasVolume ? Number(p.volume) : null,
                        liquidity: liquidity
                    };
                }).filter(Boolean).filter((r: any) => !NON_EQUITY_SYMBOLS.has(r.symbol));

                if (wantsCheapest) {
                    rankingList.sort((a: any, b: any) => Number(a.current_price) - Number(b.current_price));
                } else if (wantsLiquidity) {
                    if (wantsLowest) {
                        rankingList.sort((a: any, b: any) => (a.liquidity ?? 0) - (b.liquidity ?? 0));
                    } else {
                        rankingList.sort((a: any, b: any) => (b.liquidity ?? 0) - (a.liquidity ?? 0));
                    }
                } else {
                    if (wantsLowest) {
                        rankingList.sort((a: any, b: any) => a.return_pct - b.return_pct);
                    } else {
                        rankingList.sort((a: any, b: any) => b.return_pct - a.return_pct);
                    }
                }

                const rankingToSave = rankingList.slice(0, requestedCount || 100);
                if (rankingToSave.length > 0) {
                    const orderLabel = wantsCheapest ? "الأرخص" : wantsLowest ? "الأقل" : "الأعلى";
                    const metricLabel = wantsCheapest ? "سعر السهم" : wantsLiquidity ? "سيولة وتداول" : "ربحية وأداءً";
                    textParts.push(`\n [جدول ترتيب ${orderLabel} الأسهم من حيث ${metricLabel} بالبورصة المصرية ${periodLabel}]:\n`);
                    const colHeaderName = wantsCheapest ? "سعر الإغلاق (ج.م)" : wantsLiquidity ? "السيولة (قيمة التداول)" : "نسبة التغيير";
                    textParts.push(`| # | الرمز | اسم الشركة | آخر سعر متاح | سعر بداية الفترة | ${colHeaderName} |`);
                    textParts.push(`| :--- | :--- | :--- | :--- | :--- | :--- |`);
                    rankingToSave.forEach((s: any, idx: number) => {
                        let metricVal = "";
                        if (wantsCheapest) {
                            metricVal = `${Number(s.current_price).toFixed(2)} ج.م`;
                        } else if (wantsLiquidity) {
                            if (s.liquidity == null || !Number.isFinite(Number(s.liquidity)) || Number(s.liquidity) <= 0) {
                                metricVal = "غير متاح";
                            } else {
                                const liqM = Number(s.liquidity);
                                if (liqM >= 1_000_000) {
                                    metricVal = `${(liqM / 1_000_000).toFixed(2)} مليون ج.م`;
                                } else if (liqM >= 1_000) {
                                    metricVal = `${(liqM / 1_000).toFixed(2)} ألف ج.م`;
                                } else {
                                    metricVal = `${liqM.toFixed(2)} ج.م`;
                                }
                            }
                        } else {
                            const sign = Number(s.return_pct) >= 0 ? "+" : "";
                            metricVal = `${sign}${s.return_pct}%`;
                        }
                        textParts.push(`| ${idx + 1} | ${s.symbol} | ${s.name} | ${s.current_price} ج.م | ${s.start_price} ج.م | ${metricVal} |`);
                    });
                    results.push({
                        tool: "get_price_history",
                        source: "stock_prices",
                        data_time: latestDate,
                        symbols: rankingToSave.map((s: any) => s.symbol),
                        data_type: "historical",
                        data: {
                            market_period_ranking: rankingToSave,
                            market_ytd_ranking: rankingToSave,
                            period_type: periodType,
                            period_label: periodLabel,
                            total_scanned: rankingList.length,
                            start_period: startPeriod,
                            end_date: latestDate,
                            wants_liquidity: wantsLiquidity,
                            wants_lowest: wantsLowest
                        }
                    });
                }
            } catch (err) {
                console.warn("Error calculating market period performance:", err);
            }
        }
        for (const symbol of symbols) {
            const { data: rows } = await supabase.from("stock_prices")
                .select("date,open,high,low,close")
                .eq("exchange", AI_CONFIG.tools.defaultExchange)
                .ilike("symbol", symbol)
                .order("date", { ascending: false })
                .limit(250);
            const prices = rows || [];
            if (!prices.length) {
                results.push({ tool: "get_price_history", source: "empty", data_time: now, symbols: [symbol], data_type: "historical", data: {} });
                continue;
            }
            const latest = prices[0];
            const highest = prices.reduce((best: any, row: any) => Number(row.high) > Number(best.high) ? row : best, prices[0]);
            const previous = prices[1] || null;
            const recentFive = prices.slice(0, 5).map((row: any, idx: number) => {
                const prev = prices[idx + 1];
                const changePct = prev && prev.close ? (((Number(row.close) - Number(prev.close)) / Number(prev.close)) * 100).toFixed(2) + "%" : "N/A";
                return {
                    date: row.date,
                    close: Number(row.close),
                    change_pct: changePct,
                    high: Number(row.high),
                    low: Number(row.low)
                };
            });
            const recentFifteen = prices.slice(0, 15).map((row: any, idx: number) => {
                const prev = prices[idx + 1];
                const changePct = prev && prev.close ? (((Number(row.close) - Number(prev.close)) / Number(prev.close)) * 100).toFixed(2) + "%" : "N/A";
                return {
                    date: row.date,
                    close: Number(row.close),
                    change_pct: changePct,
                    high: Number(row.high),
                    low: Number(row.low)
                };
            });

            textParts.push(`\n [التاريخ السعري والتغير اليومي لسهم ${symbol} (آخر 5 جلسات)]:\n`);
            textParts.push(`| التاريخ | سعر الإغلاق | نسبة التغير اليومي | أعلى سعر | أدنى سعر |`);
            textParts.push(`| :--- | :--- | :--- | :--- | :--- |`);
            recentFive.forEach((s: any) => {
                textParts.push(`| ${s.date} | ${s.close} ج.م | ${s.change_pct} | ${s.high} | ${s.low} |`);
            });

            results.push({ tool: "get_price_history", source: "stock_prices", data_time: latest.date, symbols: [symbol], data_type: "historical", data: { symbol, latest, previous_close: previous?.close ?? null, recent_5_sessions: recentFive, recent_15_sessions: recentFifteen, highest_250_sessions: { price: highest.high, date: highest.date } } });
        }
    }

    const resolveSectorSymbols = async (): Promise<string[]> => {
        const targetSector = plan.entities.sector;
        if (!targetSector) return [];
        const { data: fundamentalsRows } = await supabase.from("stock_fundamentals").select("symbol, data").eq("exchange", "EGX").limit(1000);
        const normalizedTarget = targetSector.toLowerCase().replace(/[أإآ]/g, "ا").replace(/ة/g, "ه").replace(/^ال/, "");
        const terms: Record<string, string[]> = {
            "بنوك": ["bank", "banking", "بنك", "بنوك"],
            "ادويه": ["pharma", "pharmaceutical", "health technology", "health services", "health"],
            "عقارات": ["real estate", "homebuilding", "consumer durables", "durables", "housing", "development", "construction"],
            "استصلاح اراضي": ["reclamation", "land", "agriculture", "agricultural", "farming", "crop", "استصلاح", "اراضي", "زراعة", "زراعي"],
            "استصلاح": ["reclamation", "land", "agriculture", "agricultural", "farming", "crop", "استصلاح", "اراضي", "زراعة", "زراعي"],
            "اراضي": ["reclamation", "land", "agriculture", "agricultural", "farming", "crop", "استصلاح", "اراضي", "زراعة", "زراعي"],
            "زراعة": ["reclamation", "land", "agriculture", "agricultural", "farming", "crop", "استصلاح", "اراضي", "زراعة", "زراعي"],
            "اغذيه": ["food", "beverage", "consumer non-durables", "agriculture"],
            "بترول": ["oil", "gas", "petroleum", "energy minerals", "energy"],
            "بناء": ["building", "non-energy minerals", "construction", "materials"],
            "مواد بناء وتعدين": ["non-energy minerals", "building", "construction", "materials", "cement", "steel", "mining"],
            "سياحه": ["tourism", "travel", "consumer services", "hotel"],
            "اتصالات": ["telecom", "telecommunications", "communications", "technology services"]
        };
        const searchTerms = terms[normalizedTarget]
            || (normalizedTarget.includes("بنوك") ? terms["بنوك"] : null)
            || (normalizedTarget.includes("ادويه") || normalizedTarget.includes("صحه") ? terms["ادويه"] : null)
            || (normalizedTarget.includes("عقارات") ? terms["عقارات"] : null)
            || [normalizedTarget, targetSector.toLowerCase()];
        return (fundamentalsRows || []).filter((row: any) => {
            const raw = typeof row.data === "string" ? (() => { try { return JSON.parse(row.data); } catch { return {}; } })() : row.data || {};
            const classification = `${raw.sector || raw.Sector || ""} ${raw.industry || raw.Industry || ""} ${raw.sector_ar || raw.SectorAr || ""}`.toLowerCase();
            const realEstateClassification = /real estate|realestate|عقارات|عقاري|development|construction|housing|property/i.test(classification);
            if (normalizedTarget.includes("بنوك") && realEstateClassification) return false;
            return searchTerms.some(term => classification.includes(term))
                || (normalizedTarget.includes("بنوك") && /بنك|بنوك|bank|banking/i.test(classification));
        }).map((row: any) => String(row.symbol).toUpperCase());
    };

    if (!plan.needs_live_data && !plan.needs_historical_data) {
        return finalize("");
    }

    // ===== MARKET-WIDE TECHNICAL VALUATION SCAN =====
    if (plan.tools.includes("get_fair_value_scan")) {
        try {
            const fairValueDirection = plan.entities.fair_value_direction || "above";
            const requireDistribution = Boolean(plan.entities.require_distribution);
            const requireAccumulation = Boolean(plan.entities.require_accumulation);
            let techQuery = supabase.from("stock_technical_indicators")
                .select("symbol, close, rsi_14, change_pct, volume, vol_sma20, date, king_ai_score, egx_ai_score")
                .order("date", { ascending: false })
                .limit(1000);
            if (requestedDate) techQuery = techQuery.eq("date", requestedDate);
            const { data: techRows } = await techQuery;
            const dataDate = requestedDate || techRows?.[0]?.date || now.slice(0, 10);
            const requestedSymbols = new Set(symbols.map(symbol => symbol.toUpperCase()));
            const latestRows = (techRows || []).filter((row: any) =>
                row.date === dataDate
                && Number.isFinite(Number(row.close))
                && (!requestedSymbols.size || requestedSymbols.has(String(row.symbol || "").toUpperCase()))
            );
            const quality = dataDateQuality(dataDate, requestedDate ? 3650 : 3, requestedDate);
            if (!quality.ok) {
                results.push({ tool: "get_fair_value_scan", source: "validation", data_time: dataDate, symbols: [], data_type: requestedDate ? "historical" : "cached", data: { stocks: [], validation: quality } });
                textParts.push(`[مسح التقييم]: البيانات غير صالحة للعرض (${quality.reason}).`);
                return finalize(textParts.join("\n"));
            }
            const latestSymbols = Array.from(new Set(latestRows.map((row: any) => String(row.symbol).toUpperCase())));
            const { data: priceRows } = await supabase.from("stock_prices")
                .select("symbol, close, high, low, date")
                .eq("exchange", AI_CONFIG.tools.defaultExchange)
                .in("symbol", latestSymbols)
                .lte("date", dataDate)
                .order("date", { ascending: false })
                .limit(20000);
            const distributionBySymbol = new Map<string, any>();
            if (requireDistribution || requireAccumulation) {
                const distributionQuery = supabase.from("stock_scans_summary")
                    .select("symbol, scan_date, signal, acc_score, dist_score, consecutive_acc_days, consecutive_dist_days")
                    .lte("scan_date", dataDate)
                    .order("scan_date", { ascending: false })
                    .limit(5000);
                const { data: distributionRows } = await distributionQuery;
                (distributionRows || []).forEach((row: any) => {
                    const symbol = String(row.symbol || "").toUpperCase();
                    if (symbol && !distributionBySymbol.has(symbol)) distributionBySymbol.set(symbol, row);
                });
            }
            const excludedSectorsList = plan.entities.excluded_sectors || [];
            const fundamentalsMap = new Map<string, string>();
            if (excludedSectorsList.length > 0) {
                const { data: fundRows } = await supabase.from("stock_fundamentals")
                    .select("symbol, data")
                    .eq("exchange", AI_CONFIG.tools.defaultExchange)
                    .limit(1000);
                (fundRows || []).forEach((row: any) => {
                    const raw = typeof row.data === "string" ? (() => { try { return JSON.parse(row.data); } catch { return {}; } })() : row.data || {};
                    const classification = `${raw.sector || raw.Sector || ""} ${raw.industry || raw.Industry || ""} ${raw.sector_ar || raw.SectorAr || ""} ${raw.name || ""}`.toLowerCase();
                    fundamentalsMap.set(String(row.symbol).toUpperCase(), classification);
                });
            }

            const pricesBySymbol = new Map<string, any[]>();
            (priceRows || []).forEach((price: any) => {
                const key = String(price.symbol || "").toUpperCase();
                const rows = pricesBySymbol.get(key) || [];
                if (rows.length < 60) rows.push(price);
                pricesBySymbol.set(key, rows);
            });
            const candidates = latestRows.map((row: any) => {
                const symbol = String(row.symbol).toUpperCase();
                if (excludedSectorsList.length > 0) {
                    const classification = fundamentalsMap.get(symbol);
                    if (!classification) return null;
                    if (isExcludedSector(classification)) return null;
                }
                const prices = pricesBySymbol.get(symbol) || [];
                if (!prices.length) return null;
                const support = Math.min(...prices.map((price: any) => Number(price.low ?? price.close)));
                const resistance = Math.max(...prices.map((price: any) => Number(price.high ?? price.close)));
                const midpoint = (support + resistance) / 2;
                const close = Number(row.close);
                if (![support, resistance, midpoint, close].every(Number.isFinite)) return null;
                if (fairValueDirection === "above" && close <= midpoint) return null;
                if (fairValueDirection === "below" && close >= midpoint) return null;
                const distribution = distributionBySymbol.get(symbol);
                const scanDate = String(distribution?.scan_date || "").slice(0, 10);
                const scanAgeDays = scanDate ? Math.floor((Date.parse(`${dataDate}T23:59:59Z`) - Date.parse(`${scanDate}T23:59:59Z`)) / 86400000) : Number.POSITIVE_INFINITY;
                const isDistribution = distribution?.signal === "distribution" || Number(distribution?.dist_score || 0) >= 50;
                const isAccumulation = distribution?.signal === "accumulation" || distribution?.signal === "strong_accumulation" || Number(distribution?.acc_score || 0) >= 50;
                // A fair-value scan explicitly requesting accumulation/distribution needs a
                // current technical signal; a stale signal must not qualify the stock.
                if (requireDistribution && (!isDistribution || scanAgeDays > 30)) return null;
                if (requireAccumulation && (!isAccumulation || scanAgeDays > 30)) return null;
                if (plan.entities.min_acc_score != null && Number(distribution?.acc_score || 0) <= Number(plan.entities.min_acc_score)) return null;
                if (plan.entities.max_dist_score != null && (distribution?.dist_score == null || !Number.isFinite(Number(distribution.dist_score)) || Number(distribution.dist_score) > plan.entities.max_dist_score)) return null;
                if (plan.entities.min_consecutive_acc_days != null && (distribution?.consecutive_acc_days == null || !Number.isFinite(Number(distribution.consecutive_acc_days)) || Number(distribution.consecutive_acc_days) < plan.entities.min_consecutive_acc_days)) return null;
                if (plan.entities.min_vol_ratio != null) {
                    const volRatio = Number(row.vol_sma20) > 0 ? Number(row.volume) / Number(row.vol_sma20) : 0;
                    if (volRatio <= Number(plan.entities.min_vol_ratio)) return null;
                }
                return {
                    symbol, close, support, resistance, midpoint,
                    premium_pct: midpoint > 0 ? ((close / midpoint) - 1) * 100 : null,
                    rsi_14: row.rsi_14,
                    change_pct: row.change_pct,
                    vol_ratio: Number(row.vol_sma20) > 0 ? Number(row.volume) / Number(row.vol_sma20) : null,
                    dist_score: distribution?.dist_score ?? null,
                    acc_score: distribution?.acc_score ?? null,
                    consecutive_acc_days: distribution?.consecutive_acc_days ?? null,
                    consecutive_dist_days: distribution?.consecutive_dist_days ?? null,
                    scan_date: scanDate || null,
                    king_ai_score: row.king_ai_score ?? null,
                    egx_ai_score: row.egx_ai_score ?? null
                };
            });
            const stocks = candidates.filter(Boolean)
                .sort((a: any, b: any) => fairValueDirection === "above"
                    ? Number(b.premium_pct) - Number(a.premium_pct)
                    : Number(a.premium_pct) - Number(b.premium_pct))
                .slice(0, 30);
            const finalStocks = (requireAccumulation || plan.entities.min_acc_score != null || plan.entities.min_vol_ratio != null)
                ? stocks.filter((stock: any) => {
                    const scoreOk = plan.entities.min_acc_score == null || Number(stock.acc_score || 0) > Number(plan.entities.min_acc_score);
                    const volumeOk = plan.entities.min_vol_ratio == null || Number(stock.vol_ratio || 0) > Number(plan.entities.min_vol_ratio);
                    return scoreOk && volumeOk;
                })
                : stocks;
            const relation = fairValueDirection === "above" ? "above" : "below";
            const source = requireDistribution || requireAccumulation ? "stock_prices+stock_scans_summary" : "stock_prices";
            results.push({ tool: "get_fair_value_scan", source, data_time: dataDate, symbols: finalStocks.map((stock: any) => stock.symbol), data_type: requestedDate ? "historical" : "cached", data: { metric: `price_${relation}_60_session_midpoint`, direction: fairValueDirection, require_distribution: requireDistribution, require_accumulation: requireAccumulation, excluded_sectors: excludedSectorsList, stocks: finalStocks } });
            textParts.push(`[مسح التقييم الفني السوقي بتاريخ ${dataDate}]: ${finalStocks.length} سهم ${fairValueDirection === "above" ? "فوق" : "تحت"} القيمة الوسطية لنطاق 60 جلسة${requireDistribution ? " مع إشارة تصريف" : requireAccumulation ? " مع إشارة تجميع" : ""}.`);
        } catch (e) {
            console.warn("Error computing fair-value scan:", e);
            results.push({ tool: "get_fair_value_scan", source: "error", data_time: now, symbols: [], data_type: requestedDate ? "historical" : "cached", data: { direction: plan.entities.fair_value_direction || "above", require_distribution: Boolean(plan.entities.require_distribution), require_accumulation: Boolean(plan.entities.require_accumulation), stocks: [] }, error: "تعذر إكمال تقاطع بيانات الأسعار والمسح الفني ضمن المهلة." });
        }
    }

    // ===== HISTORICAL RECALL =====
    if (plan.intent === "historical_recall" && !plan.tools.includes("get_recommendations") && !plan.tools.includes("get_signals")) {
        const requestedDate = plan.entities.requested_date;
        if (symbols.length === 0 && requestedDate) {
            try {
                const { data: scans } = await supabase
                    .from("stock_scans_summary")
                    .select("symbol, scan_date, signal, acc_score, dist_score, vol_ratio, change_pct, rsi_14, macd_signal, consecutive_acc_days")
                    .eq("scan_date", requestedDate)
                    .order("acc_score", { ascending: false })
                    .limit(15);
                const rows = (scans || []).filter((row: any) => Number(row.acc_score || 0) >= 50 || row.signal === "accumulation");
                results.push({
                    tool: "get_accumulation_stocks",
                    source: rows.length ? "stock_scans_summary" : "empty",
                    data_time: requestedDate,
                    symbols: rows.map((row: any) => row.symbol),
                    data_type: "historical",
                    data: rows.length ? { stocks: rows, date: requestedDate } : {}
                });
                return finalize(rows.length ? `[مسح السيولة التاريخي بتاريخ ${requestedDate}]` : `[مسح السيولة التاريخي]: لا توجد بيانات مسح مسجلة بتاريخ ${requestedDate}.`);
            } catch (e) {
                console.warn("Error fetching dated accumulation scan:", e);
                return finalize(`[مسح السيولة التاريخي]: تعذر جلب بيانات ${requestedDate}.`);
            }
        }
        if (symbols.length === 0) {
            return finalize("[بيانات تاريخية]: يلزم تحديد السهم أو الإشارة إليه بوضوح.");
        }
        try {
            let query = supabase
                .from("ai_chat_facts")
                .select("*")
                .order("created_at", { ascending: false })
                .limit(3);

            if (userId) query = query.eq("user_id", userId);
            if (sessionId) query = query.eq("session_id", sessionId);
            if (symbols.length > 0) {
                query = query.overlaps("symbols", symbols);
            }
            if (requestedDate) query = query.eq("as_of", requestedDate);

            const { data: snapshots } = await query;

            if (snapshots && snapshots.length > 0) {
                const snapshot = snapshots[0];
                textParts.push(`\n [بيانات تاريخية مسترجعة - ${snapshot.as_of}]:`);
                const formatted = formatSnapshotFacts(snapshot.facts);
                textParts.push(formatted);
                results.push({
                    tool: "get_historical_facts",
                    source: "snapshot",
                    data_time: snapshot.as_of || now,
                    symbols: snapshot.symbols || [],
                    data_type: "historical",
                    data: snapshot.facts
                });
            } else {
                // Facts may be unavailable when the insert was blocked by RLS. Use the
                // prior assistant message as a bounded, explicitly historical fallback.
                let priorQuery = supabase
                    .from("ai_chat_messages")
                    .select("content, created_at")
                    .eq("role", "assistant")
                    .order("created_at", { ascending: false })
                    .limit(1);
                if (userId) priorQuery = priorQuery.eq("user_id", userId);
                if (sessionId) priorQuery = priorQuery.eq("session_id", sessionId);
                const { data: priorMessages } = await priorQuery;
                const prior = priorMessages?.[0];
                if (prior?.content) {
                    textParts.push(`\n [آخر رد سابق موثق - ${prior.created_at || "تاريخ غير محدد"}]:`);
                    textParts.push(String(prior.content).slice(0, 6000));
                    results.push({
                        tool: "get_historical_facts",
                        source: "prior_assistant_message",
                        data_time: prior.created_at || now,
                        symbols,
                        data_type: "historical",
                        data: { prior_response: String(prior.content).slice(0, 6000) }
                    });
                } else {
                    textParts.push("\n [بيانات تاريخية]: لا توجد بيانات تاريخية مسجلة لهذا الطلب.");
                    results.push({
                        tool: "get_historical_facts",
                        source: "empty",
                        data_time: now,
                        symbols,
                        data_type: "historical",
                        data: {}
                    });
                }
            }
        } catch (e) {
            console.warn("Error fetching historical facts:", e);
        }
        return finalize(textParts.join("\n"));
    }

    // ===== ACCUMULATION / DISTRIBUTION STOCKS =====
    const hasBothScanTools = plan.tools.includes("get_accumulation_stocks") && plan.tools.includes("get_distribution_stocks");
    const scanTool = hasBothScanTools
        ? "get_accumulation_stocks" // run once for both; direction handled below
        : plan.tools.includes("get_distribution_stocks")
            ? "get_distribution_stocks"
            : plan.tools.includes("get_accumulation_stocks")
                ? "get_accumulation_stocks"
                : null;
    if (scanTool) {
        const hasHardScanCriterion = [plan.entities.min_acc_score, plan.entities.min_vol_ratio, plan.entities.max_dist_score,
            plan.entities.min_consecutive_acc_days].some(value => value != null)
            || Boolean(plan.entities.technical_preset || plan.entities.require_accumulation || plan.entities.require_distribution)
            || /wyckoff|وايكوف|درج[ةه]|score|(?:فوق|اقل|اكتر|اعلي|نسب[ةه]).{0,16}\d|rsi|bollinger|بولنجر|بولينجر|متوسط|macd/i.test(normalizeArabic(userMessage));
        const allowMarketAlternatives = symbols.length === 0 && !plan.entities.sector
            && !(plan.entities.requested_sectors?.length || plan.entities.excluded_sectors?.length)
            && !requestedDate && !requestedStartDate && !requestedEndDate
            && plan.entities.timeframe !== "historical" && !plan.needs_historical_data && !hasHardScanCriterion
            && !/الاسبوع\s+(?:(?:اللي|اللى)\s+فات|الماضي)|last\s+week|امس|مبارح|yesterday|\d{4}-\d{2}-\d{2}/i.test(normalizeArabic(userMessage));
        const appendMarketAlternatives = async (targetDate?: string | null) => {
            if (!allowMarketAlternatives || results.some(result => result.tool === "get_market_alternatives")) return;
            const alt = await fetchAccumulationMarketAlternatives(supabase, targetDate, requestedCount || 10);
            if (!alt.stocks.length) return;
            results.push({ tool: "get_market_alternatives", source: "stock_technical_indicators", availability: "available",
                data_time: alt.date || now, symbols: alt.stocks.map(stock => stock.symbol), data_type: "cached",
                data: { stocks: alt.stocks, date: alt.date, coverage: "market_alternatives", reason: "no_accumulation_matches",
                    description_ar: "بدائل استكشافية مرتبة حسب الزخم والحجم النسبي؛ ليست إشارات تجميع مؤكدة." } });
            textParts.push(`\n[بدائل استكشافية للسوق بتاريخ ${alt.date}]: لا توجد أسهم مطابقة لمسح التجميع؛ هذه بدائل للمتابعة حسب الزخم والحجم النسبي.`);
            alt.stocks.forEach((stock, index) => {
                textParts.push(`• ${index + 1}. ${stock.symbol} (${stock.name}): السعر = ${stock.close} | التغير = ${stock.change_pct ?? "غير متاح"}% | RSI = ${stock.rsi_14 ?? "غير متاح"} | نسبة الحجم = ${stock.vol_ratio == null ? "غير متاحة" : `${stock.vol_ratio}x`}`);
            });
        };
        // For "both" mode we run accumulation query and use scan_rows for distribution too
        const scanDirections: Array<"accumulation" | "distribution"> = hasBothScanTools
            ? ["accumulation", "distribution"]
            : [scanTool === "get_distribution_stocks" ? "distribution" : "accumulation"];

        try {
                let summaryQuery = supabase
                    .from("stock_scans_summary")
                .select("symbol, scan_date, signal, wyckoff_phase, acc_score, dist_score, vol_ratio, consecutive_acc_days, consecutive_dist_days, change_pct, volume, rsi_14, macd_signal")
                .order("scan_date", { ascending: false })
                .order("acc_score", { ascending: false })
                    .limit(1000);
                if (requestedDate) summaryQuery = summaryQuery.eq("scan_date", requestedDate);
                else if (requestedStartDate) {
                    summaryQuery = summaryQuery.gte("scan_date", requestedStartDate);
                    if (requestedEndDate) summaryQuery = summaryQuery.lte("scan_date", requestedEndDate);
                } else if (/الاسبوع\s+(?:(?:اللي|اللى)\s+فات|الماضي)|last\s+week/i.test(normalizeArabic(userMessage))) {
                    const start = new Date(`${todayInCairo()}T00:00:00Z`);
                    start.setUTCDate(start.getUTCDate() - start.getUTCDay() - 7);
                    const end = new Date(start);
                    end.setUTCDate(end.getUTCDate() + 6);
                    summaryQuery = summaryQuery.gte("scan_date", start.toISOString().slice(0, 10))
                        .lte("scan_date", end.toISOString().slice(0, 10));
                }
                const compoundMarketScan = plan.tools.includes("get_stock") && (plan.tools.includes("get_accumulation_stocks") || plan.tools.includes("get_distribution_stocks"));
                const asksForMarketWideList = /(?:الأسهم|الاسهم|أسهم|اسهم|قائمة|قائمه|شاشه|شاشة)\s+(?:التجميع|التصريف|تجميع|تصريف)/i.test(userMessage)
                    || /(?:أقوى|اقوى|أفضل|افضل|أعلى|اعلى|أرخص|ارخص)\s+(?:الأسهم|الاسهم|أسهم|اسهم)/i.test(userMessage)
                    || /(?:بالاسهم|بالأسهم).{0,20}(?:تجميع|تصريف|منطقه|منطقة)/i.test(userMessage)
                    || /(?:ايه|اي|فين|هل في|هل فيه).{0,12}(?:اسهم|أسهم).{0,15}(?:تجميع|تصريف)/i.test(userMessage)
                    || /(?:منطقه|منطقة|فرص)\s+(?:تجميع|تصريف)/i.test(userMessage)
                    || /(?:اسهم|أسهم).{0,10}(?:تجميع|تصريف)/i.test(userMessage);
                const sectorRequested = Boolean(plan.entities.sector);
                const scopedSymbols = (compoundMarketScan && asksForMarketWideList) ? [] : symbols.length > 0 ? symbols : await resolveSectorSymbols();
                if (scopedSymbols.length > 0) summaryQuery = summaryQuery.in("symbol", scopedSymbols);
                const { data: summaryScans, error: summaryError } = await summaryQuery;
                if (summaryError) throw summaryError;

            if (summaryScans && summaryScans.length > 0) {
                const maxDate = requestedDate || summaryScans[0].scan_date;
                const todayScans = summaryScans.filter((r: any) => r.scan_date === maxDate);
                const scanQuality = requestedDate
                    ? { ok: true, reason: null }
                    : dataDateQuality(maxDate, 7);

                // Fetch stock names for results
                const allSymbolsList = Array.from(new Set(todayScans.map((r: any) => r.symbol)));
                const { data: stocksData } = await supabase
                    .from("stocks")
                    .select("symbol, name")
                    .in("symbol", allSymbolsList);
                const stocksMap = new Map<string, string>();
                (stocksData || []).forEach((s: any) => {
                    if (s?.symbol) stocksMap.set(s.symbol, s.name || s.symbol);
                });

                if (todayScans.length > 0) {
                    const isStale = !scanQuality.ok;

                    // Process each direction (accumulation and/or distribution)
                    for (const direction of scanDirections) {
                        const scoreField = direction === "distribution" ? "dist_score" : "acc_score";
                        const consecutiveField = direction === "distribution" ? "consecutive_dist_days" : "consecutive_acc_days";
                        const directionAr = direction === "distribution" ? "التصريف" : "التجميع";
                        const currentScanTool = direction === "distribution" ? "get_distribution_stocks" : "get_accumulation_stocks";

                        if (isStale && !requestedDate && !requestedStartDate && symbols.length > 0) {
                            results.push({
                                tool: currentScanTool,
                                source: "validation",
                                data_time: maxDate,
                                symbols: symbols.map(symbol => symbol.toUpperCase()),
                                data_type: "historical",
                                availability: "stale",
                                data: {
                                    stocks: [],
                                    scan_rows: [],
                                    date: maxDate,
                                    direction,
                                    validation: scanQuality,
                                    stale_served: false,
                                },
                            });
                            textParts.push(`[مسح ${directionAr}]: آخر مسح للسهم مؤرخ ${maxDate} وقديم؛ لم أقدمه كإشارة حالية.`);
                            continue;
                        }

                        const matchingStocks = todayScans
                            .filter((r: any) => {
                                 // An explicit sector is a hard scope. If fundamentals cannot
                                 // resolve it, never fall back to a market-wide scan.
                                 if (sectorRequested && (scopedSymbols.length === 0 || !scopedSymbols.includes(r.symbol))) return false;
                                 if (scopedSymbols.length > 0 && !scopedSymbols.includes(r.symbol)) return false;
                                // A question about a named stock asks for its
                                // recorded scores even when it does not pass the
                                // market-wide >=50 screener threshold.
                                const namedStock = symbols.length > 0 && scopedSymbols.includes(r.symbol);
                                const hasScoreThreshold = direction === "accumulation" && plan.entities.min_acc_score != null;
                                if (!namedStock && !hasScoreThreshold && r.signal !== direction && Number(r[scoreField] || 0) < 50) return false;
                                const matches = (field: string, threshold: number | null | undefined, compare: (value: number, bound: number) => boolean) =>
                                    threshold == null || (r[field] != null && Number.isFinite(Number(r[field])) && compare(Number(r[field]), threshold));
                                return matches("acc_score", plan.entities.min_acc_score, (v, b) => v > b)
                                    && matches("vol_ratio", plan.entities.min_vol_ratio, (v, b) => v > b)
                                    && matches("dist_score", plan.entities.max_dist_score, (v, b) => v <= b)
                                    && matches("consecutive_acc_days", plan.entities.min_consecutive_acc_days, (v, b) => v >= b);
                            })
                            .sort((a: any, b: any) => Number(b[scoreField] || 0) - Number(a[scoreField] || 0));

                        const displayedStocks = (symbols.length > 0 || plan.entities.sector)
                            ? matchingStocks
                            : matchingStocks.slice(0, requestedCount || 15);
                        const stocksWithNames = displayedStocks.map((r: any) => ({
                            ...r,
                            name: stocksMap.get(r.symbol) || r.symbol
                        }));

                        // The scan snapshot may be a day older than the live technical
                        // indicators. Never present the scan row's change_pct as today's
                        // move: overlay the latest TI row and keep both dates explicit.
                        const scanSymbolList = Array.from(new Set(stocksWithNames.map((r: any) => r.symbol)));
                        const latestTech = new Map<string, any>();
                        if (scanSymbolList.length > 0) {
                            try {
                                const { data: techRows } = await supabase
                                    .from("stock_technical_indicators")
                                    .select("symbol,date,close,change_pct,rsi_14,volume,r_vol")
                                    .in("symbol", scanSymbolList)
                                    .order("date", { ascending: false })
                                    .limit(scanSymbolList.length * 3);
                                (techRows || []).forEach((row: any) => {
                                    if (row?.symbol && !latestTech.has(row.symbol)) latestTech.set(row.symbol, row);
                                });
                            } catch {
                                // Fall back to the scan snapshot; the dates remain explicit below.
                            }
                        }
                        const enrichedStocks = stocksWithNames.map((r: any) => {
                            const tech = latestTech.get(r.symbol);
                            if (!tech) return { ...r, price_date: r.scan_date ?? null };
                            return {
                                ...r,
                                close: tech.close ?? r.close,
                                change_pct: tech.change_pct ?? r.change_pct,
                                rsi_14: tech.rsi_14 ?? r.rsi_14,
                                volume: tech.volume ?? r.volume,
                                r_vol: tech.r_vol ?? r.vol_ratio,
                                price_date: tech.date ?? null,
                                scan_date: r.scan_date ?? maxDate,
                            };
                        });

                        const staleNote = isStale ? ` (أحدث مسح مسجل — يُرجى الإشارة للتاريخ)` : "";
                        const finalStocks = enrichedStocks;
                        if (displayedStocks.length > 0) {
                            textParts.push(`\n [بيانات مسح ${directionAr} بتاريخ ${maxDate}${staleNote}]:\n`);
                            enrichedStocks.forEach((r: any, idx: number) => {
                                const name = stocksMap.get(r.symbol) || r.symbol;
                                const changeStr = r.change_pct == null ? "غير متاح" : `${Number(r.change_pct) >= 0 ? "+" : ""}${Number(r.change_pct).toFixed(2)}%`;
                                const consecutiveDays = Number(r[consecutiveField] || 0);
                                const consecStr = consecutiveDays > 1 ? ` | ${directionAr} لـ ${consecutiveDays} أيام متتالية` : "";
                                const accScoreStr = r.acc_score != null ? `${r.acc_score}` : "غير متاحة";
                                const distScoreStr = r.dist_score != null ? `${r.dist_score}` : "غير متاحة";
                                const priceDateStr = r.price_date ? ` | تاريخ السعر = ${r.price_date}` : "";
                                textParts.push(`• ${idx + 1}. سهم ${r.symbol} (${name}): درجة التجميع (acc_score) = ${accScoreStr}/100 | درجة التصريف (dist_score) = ${distScoreStr}/100 | نسبة الحجم = ${r.vol_ratio}x | التغير = ${changeStr}${consecStr}${priceDateStr} | Wyckoff: ${r.wyckoff_phase || "N/A"}`);
                            });
                        }
                        results.push({
                            tool: currentScanTool,
                            source: "stock_scans_summary",
                            data_time: maxDate,
                            symbols: finalStocks.map((r: any) => r.symbol),
                            data_type: isStale || requestedDate || requestedStartDate ? "historical" : "cached",
                            availability: isStale ? "stale" : finalStocks.length ? "available" : "empty",
                            data: {
                                stocks: finalStocks,
                                matches: finalStocks,
                                scan_rows: finalStocks,
                                date: maxDate,
                                direction,
                                stale_served: isStale,
                                coverage: "recorded_snapshot",
                                matched_count: matchingStocks.length,
                            }
                        });
                        if (direction === "accumulation" && finalStocks.length === 0) await appendMarketAlternatives(maxDate);
                    }
                }

                // Evaluate an actual dated snapshot against a recorded closing
                // date. No fixed dates or inferred target/stop-loss outcomes.
                const asksForPerformance = /نسب[ةه].{0,8}(?:نجاح|خسار)|معدل.{0,8}(?:نجاح|خسار)|[اأ]داء.{0,10}(?:المسح|التجميع|التصريف)/i.test(userMessage);
                if (asksForPerformance) {
                    const rangeEnd = requestedEndDate || requestedDate || todayInCairo();
                    const { data: endDateRows, error: endDateError } = await supabase.from("stock_prices")
                        .select("date").eq("exchange", "EGX").lte("date", rangeEnd)
                        .order("date", { ascending: false }).limit(1);
                    const endDate = endDateRows?.[0]?.date;
                    const snapshotDate = maxDate;
                    if (endDateError) throw endDateError;
                    if (endDate && endDate > snapshotDate) {
                        const evaluatedSymbols = Array.from(new Set(todayScans.map((r: any) => String(r.symbol))));
                        const { data: evaluationPrices, error: pricesError } = await supabase.from("stock_prices")
                            .select("symbol,date,close").eq("exchange", "EGX").in("symbol", evaluatedSymbols)
                            .in("date", [snapshotDate, endDate]);
                        if (pricesError) throw pricesError;
                        const pricesByDate = new Map<string, number>((evaluationPrices || [])
                            .filter((r: any) => r.close != null && Number.isFinite(Number(r.close)) && Number(r.close) > 0)
                            .map((r: any) => [r.symbol + "|" + r.date, Number(r.close)]));
                        for (const result of results.filter(r => scanDirections.some(d => r.tool === (d === "distribution" ? "get_distribution_stocks" : "get_accumulation_stocks")))) {
                            const rows = (result.data?.stocks || []).flatMap((stock: any) => {
                                const first = pricesByDate.get(stock.symbol + "|" + snapshotDate);
                                const last = pricesByDate.get(stock.symbol + "|" + endDate);
                                if (first == null || last == null) return [];
                                return [{ symbol: stock.symbol, scan_price: first, latest_price: last, return_pct: (last - first) / first * 100 }];
                            });
                            result.data.performance = {
                                start_date: snapshotDate, end_date: endDate, total_evaluated: rows.length,
                                missing_prices: (result.data?.stocks || []).length - rows.length,
                                rising_count: rows.filter((r: any) => r.return_pct > 0).length,
                                falling_count: rows.filter((r: any) => r.return_pct < 0).length,
                                flat_count: rows.filter((r: any) => r.return_pct === 0).length,
                                details: rows,
                                note: "مقارنة إغلاقين فقط، وليست نسبة تحقق أهداف أو وقف خسارة ولا عائداً بعد التكاليف.",
                            };
                        }
                    } else {
                        textParts.push("لا توجد جلسة لاحقة موثقة ضمن الفترة المطلوبة لتقييم أداء المسح؛ لا يمكن حساب نسبة نجاح منه.");
                        for (const result of results.filter(r => r.tool === "get_accumulation_stocks" || r.tool === "get_distribution_stocks")) {
                            result.data.performance = { available: false, reason: "no_later_session_in_requested_period" };
                        }
                    }
                }
            }

            // Only the recorded scan can establish Wyckoff direction/scores.
            // Missing coverage remains empty; RSI/volume must not manufacture
            // accumulation or distribution evidence for the validator.

            // Ensure every requested direction emits a ToolResult object
            for (const dir of scanDirections) {
                const targetTool = dir === "distribution" ? "get_distribution_stocks" : "get_accumulation_stocks";
                if (!results.some(r => r.tool === targetTool)) {
                    results.push({
                        tool: targetTool,
                        source: "empty",
                        availability: "empty",
                        data_time: requestedDate || now,
                        symbols,
                        data_type: requestedDate ? "historical" : "live",
                        data: {
                            stocks: [],
                            matches: [],
                            scan_rows: [],
                            date: requestedDate,
                            direction: dir,
                            coverage: "missing",
                            message: `No recorded scan coverage for ${dir} in the requested scope.`
                        }
                    });
                    if (dir === "accumulation") await appendMarketAlternatives();
                }
            }
        } catch (e) {
            console.warn("Error fetching accumulation stocks:", e);
            for (const dir of scanDirections) {
                const targetTool = dir === "distribution" ? "get_distribution_stocks" : "get_accumulation_stocks";
                if (!results.some(r => r.tool === targetTool)) {
                    results.push({ tool: targetTool, source: "stock_scans_summary", data_time: now, symbols,
                        data_type: "cached", availability: "failed", error: "scan_fetch_failed",
                        data: { stocks: [], scan_rows: [], direction: dir, coverage: "failed" } });
                }
            }
        }
    }

    // ===== TECHNICAL SCREENER TEMPLATES =====
    if (plan.tools.includes("get_technical_scan")) {
        try {
            await (async () => {
            let preset = plan.entities.technical_preset;
            const norm = normalizeArabic(userMessage);
            const bollingerReason = bollingerScanUnsupportedReason(userMessage);
            const crossingRequested = /تقاطع|تقاطع\s*ذهبي|(?:اختراق|اخترق\S*)\s*(?:الاتجاه|(?:ال)?متوسط|(?:ال)?موفينج|sma|ema)|(?:sma|ema)\s*200.{0,20}(?:break|cross)|(?:break|cross).{0,20}(?:sma|ema)\s*200|macd.{0,20}(?:cross|تقاطع)|cross.{0,20}macd/i.test(norm);
            const unsupportedReason = bollingerReason || (crossingRequested ? "crossing_requires_previous_session_indicators" : null)
                || (/\bcmf\b/i.test(norm) ? "cmf_indicator_unavailable" : null)
                || (requestedStartDate || requestedEndDate ? "technical_history_range_unsupported" : null);
            if (unsupportedReason) {
                const reasonAr = crossingRequested ? "البيانات المتاحة لقطة واحدة للمؤشرات؛ إثبات التقاطع يتطلب قيم الجلسة السابقة."
                    : bollingerReason === "bollinger_side_unspecified" ? "حدد الحد السفلي أو العلوي لبولينجر المطلوب لمسه."
                        : bollingerReason ? "شرط بولينجر المطلوب غير مدعوم بالماسح الحالي؛ المتاح هو لمس حد واحد محدد بمدى الجلسة."
                            : "البيانات المتاحة لا تغطي شرط المؤشر أو الفترة المطلوبة.";
                results.push({ tool: "get_technical_scan", source: "stock_technical_indicators", data_time: requestedDate || now,
                    symbols: [], data_type: "cached", availability: "unsupported",
                    data: { preset, stocks: [], matches: [], count: 0, reason: unsupportedReason, description_ar: reasonAr } });
                textParts.push(`[الماسح الفني]: ${reasonAr}`);
                return;
            }
            const explicitBandPreset = explicitBollingerPreset(userMessage);
            if (explicitBandPreset) preset = explicitBandPreset;
            if (requestedRsiCriterion(userMessage)) preset = "rsi_oversold";
            if (!preset && userMessage) {
                const norm = userMessage.toLowerCase().replace(/[أإآ]/g, "ا").replace(/ة/g, "ه").replace(/ى/g, "ي");
                if (/(?:ذرو[ةه]\s*البيع|تشبع\s*(?:بيعي|البيع)|oversold|rsi\s*(?:اقل|أقل|تحت|دون|<=|<)?\s*(?:30|35))/i.test(norm)) preset = "rsi_oversold";
                else if (/(?:اختراق\s*حجم|انفجار\s*حجم|فوليوم\s*(?:عالي|انفجاري|غير\s*عادي)|volume\s*breakout)/i.test(norm)) preset = "volume_breakout";
                else if (/(?:اختراق\s*الاتجاه|متوسط\s*200|موفينج\s*200|ema\s*200|sma\s*200|فوق\s*(?:متوسط\s*)?200\s*يوم)/i.test(norm)) preset = "sma_200_breakout";
                else if (/(?:[اأ]موال\s*ذكي[ةه]|تدفق\s*(?:ال)?[اأ]موال|سيول[ةه]\s*ذكي[ةه]|smart\s*money|cmf|[اأ]قوى\s+زخم|زخم\s+فني|الزخم\s+الفني|زخم|الزخم|momentum)/i.test(norm)) preset = "smart_money_flow";
                else if (/(?:دايفرجنس\s*(?:ايجابي|إيجابي|صعودي)|تباعد\s*(?:صعودي|ايجابي)|bullish\s*divergence|دايفرجنس.{0,15}ايجابي)/i.test(norm)) preset = "rsi_bullish_divergence";
                else if (/(?:دايفرجنس\s*(?:سلبي|هبوطي)|تباعد\s*(?:هبوطي|سلبي)|bearish\s*divergence|تنبيه\s*تباعد|دايفرجنس.{0,15}(?:سلبي|هبوطي))/i.test(norm)) preset = "bearish_divergence_alert";
            }
            if (!preset) {
                results.push({ tool: "get_technical_scan", source: "validation", data_time: now, symbols: [], data_type: "cached", availability: "unsupported",
                    data: { stocks: [], matches: [], reason: "technical_criterion_unspecified", description_ar: "حدد شرط الماسح الفني المطلوب." } });
                return;
            }
            let technicalQuery = supabase
                .from("stock_technical_indicators")
                .select("symbol, exchange, date, close, volume, ema_20, ema_50, ema_200, sma_20, sma_50, sma_200, rsi_14, macd, macd_signal, macd_histogram, momentum_10, roc_12, atr_14, adx_14, stoch_k, stoch_d, vol_sma20, vwap_20, r_vol, change_pct, bb_upper, bb_lower, rsi_divergence, macd_divergence, stoch_divergence, divergence_strength, divergence_periods, divergence_summary")
                .eq("exchange", "EGX")
                .order("date", { ascending: false })
                .limit(1000);
            if (requestedDate) technicalQuery = technicalQuery.eq("date", requestedDate);
            const { data: rawTechs, error: techError } = await technicalQuery;
            if (techError) throw techError;

            // Deduplicate per symbol (keep latest row per symbol)
            const latestBySymbol = new Map<string, any>();
            (rawTechs || []).forEach((row: any) => {
                const sym = String(row.symbol || "").toUpperCase();
                if (sym && !latestBySymbol.has(sym) && !NON_EQUITY_SYMBOLS.has(sym)) {
                    latestBySymbol.set(sym, row);
                }
            });

            const session = scanSessionRows(Array.from(latestBySymbol.values()), requestedDate);
            const scopedSymbols = symbols.length > 0 ? symbols.map(symbol => symbol.toUpperCase()) : await resolveSectorSymbols();
            const allTechList = session.rows.filter(row => !symbols.length && !plan.entities.sector || scopedSymbols.includes(String(row.symbol).toUpperCase()));
            const latestDate = session.date;

            // Fetch company names
            const allSymbols = allTechList.map(t => t.symbol);
            const { data: stocksData } = await supabase
                .from("stocks")
                .select("symbol, name")
                .in("symbol", allSymbols);
            const namesMap = new Map<string, string>();
            (stocksData || []).forEach((s: any) => {
                if (s?.symbol) namesMap.set(String(s.symbol).toUpperCase(), s.name || s.symbol);
            });

            let filtered: any[] = [];
            let presetTitleAr = "";
            let presetDescAr = "";
            let missingEvidenceCount = 0;
            const criterion = requestedRsiCriterion(userMessage) || { operator: "<" as const, threshold: 30 };

            if (preset === "bollinger_lower_touch" || preset === "bollinger_upper_touch") {
                const side = preset === "bollinger_lower_touch" ? "lower" : "upper";
                presetTitleAr = side === "lower" ? "لمس الحد السفلي لبولينجر" : "لمس الحد العلوي لبولينجر";
                presetDescAr = "مدى أدنى وأعلى سعر في الجلسة يشمل قيمة حد بولينجر لنفس السهم والتاريخ.";
                const { data: priceRows, error: priceError } = latestDate && allTechList.length ? await supabase.from("stock_prices")
                    .select("symbol,date,low,high").eq("exchange", "EGX").eq("date", latestDate).in("symbol", allSymbols).limit(2000) : { data: [], error: null };
                if (priceError) throw priceError;
                const ranges = new Map<string, any[]>();
                (priceRows || []).forEach((row: any) => { const symbol = String(row.symbol).toUpperCase(); ranges.set(symbol, [...(ranges.get(symbol) || []), row]); });
                filtered = allTechList.flatMap(indicator => {
                    const quote = consistentDailyRange(ranges.get(String(indicator.symbol).toUpperCase()) || []);
                    const evidence = bollingerTouchEvidence(indicator, quote, side);
                    if (!evidence.available) missingEvidenceCount++;
                    return evidence.matches ? [{ ...indicator, bollinger_evidence: evidence }] : [];
                });
            } else if (preset === "macd_cross") {
                presetTitleAr = "MACD أعلى خط الإشارة";
                presetDescAr = "MACD أعلى خط الإشارة والسعر أعلى EMA 50 في اللقطة الحالية؛ لا يثبت حدوث تقاطع جديد.";
                filtered = allTechList.filter(t => {
                    const macd = Number(t.macd ?? 0);
                    const macdSig = Number(t.macd_signal ?? 0);
                    const hist = Number(t.macd_histogram ?? 0);
                    const close = Number(t.close ?? 0);
                    const ema50 = Number(t.ema_50 ?? 0);
                    const isBullishSignal = t.macd != null && t.macd_signal != null && Number.isFinite(macd) && Number.isFinite(macdSig) && macd > macdSig;
                    return isBullishSignal && ema50 > 0 && close > ema50;
                }).sort((a, b) => Number(b.change_pct ?? 0) - Number(a.change_pct ?? 0));
            } else if (preset === "rsi_oversold") {
                presetTitleAr = "منطقة ذروة البيع RSI (RSI Oversold)";
                presetDescAr = `RSI ${criterion.operator} ${criterion.threshold}`;
                filtered = allTechList.filter(t => {
                    return t.rsi_14 != null && Number(t.rsi_14) >= 0 && Number(t.rsi_14) <= 100 && satisfiesNumericCriterion(t.rsi_14, criterion);
                }).sort((a, b) => Number(a.rsi_14 ?? 0) - Number(b.rsi_14 ?? 0));
            } else if (preset === "volume_breakout") {
                presetTitleAr = "اختراق حجم التداول (Volume Breakout)";
                presetDescAr = "ارتفاع حجم التداول بشكل غير عادي متجاوزاً متوسط 20 يوماً بنسبة ملحوظة";
                filtered = allTechList.filter(t => {
                    const rVol = Number(t.r_vol ?? 0);
                    const vol = Number(t.volume ?? 0);
                    const volSma = Number(t.vol_sma20 ?? 0);
                    const ratio = rVol > 0 ? rVol : (volSma > 0 ? vol / volSma : 0);
                    return ratio >= 1.3 && Number(t.close ?? 0) > 0;
                }).sort((a, b) => {
                    const rA = Number(a.r_vol ?? (Number(a.vol_sma20 ?? 0) > 0 ? Number(a.volume ?? 0) / Number(a.vol_sma20) : 0));
                    const rB = Number(b.r_vol ?? (Number(b.vol_sma20 ?? 0) > 0 ? Number(b.volume ?? 0) / Number(b.vol_sma20) : 0));
                    return rB - rA;
                });
            } else if (preset === "sma_200_breakout") {
                const averageField = /ema\s*200/.test(norm) ? "ema_200" : "sma_200";
                const below = /تحت|دون|اقل|below|</.test(norm);
                const inclusive = /<=|>=|يساوي/.test(norm);
                presetTitleAr = `السعر ${below ? "تحت" : "فوق"} ${averageField === "ema_200" ? "EMA" : "SMA"} 200`;
                presetDescAr = `السعر ${below ? "<" : ">"}${inclusive ? "=" : ""} المتوسط المطلوب في اللقطة الحالية؛ لا يثبت حدوث اختراق جديد.`;
                filtered = allTechList.filter(t => {
                    const close = Number(t.close ?? 0);
                    const ref200 = Number(t[averageField]);
                    return t[averageField] != null && ref200 > 0 && close > 0
                        && satisfiesNumericCriterion(close, { operator: below ? inclusive ? "<=" : "<" : inclusive ? ">=" : ">", threshold: ref200 });
                }).sort((a, b) => Number(b.change_pct ?? 0) - Number(a.change_pct ?? 0));
            } else if (preset === "smart_money_flow") {
                presetTitleAr = "زخم وحجم نسبي مرتفع";
                presetDescAr = "حجم نسبي مرتفع مع تغير أو زخم موجب؛ لا يثبت تجميعاً مؤسسياً أو تدفق أموال ذكية.";
                filtered = allTechList.filter(t => {
                    const rVol = Number(t.r_vol ?? 0);
                    const vol = Number(t.volume ?? 0);
                    const volSma = Number(t.vol_sma20 ?? 0);
                    const ratio = rVol > 0 ? rVol : (volSma > 0 ? vol / volSma : 0);
                    const change = Number(t.change_pct ?? 0);
                    const momentum = Number(t.momentum_10 ?? 0);
                    return (ratio >= 1.1 && change > 0) || (ratio >= 1.3 && momentum > 0);
                }).sort((a, b) => Number(b.change_pct ?? 0) - Number(a.change_pct ?? 0));
            } else if (preset === "rsi_bullish_divergence") {
                presetTitleAr = "صعودي RSI تباعد (Bullish RSI Divergence)";
                presetDescAr = "ظهور تباعد إيجابي بين حركة السعر ومؤشر القوة النسبية تمهيداً لانعكاس صعودي";
                filtered = allTechList.filter(t => {
                    const div = String(t.rsi_divergence || "").toUpperCase();
                    return div.includes("BULLISH") || div.includes("صعودي") || div.includes("إيجابي");
                }).sort((a, b) => Number(b.divergence_strength ?? 50) - Number(a.divergence_strength ?? 50));
            } else if (preset === "bearish_divergence_alert") {
                presetTitleAr = "تنبيه تباعد هبوطي (Bearish Divergence Alert)";
                presetDescAr = "تحذير من استنفاد الاتجاه وظهور قمم أدنى في المؤشرات الفنية مقارنة بالسعر";
                filtered = allTechList.filter(t => {
                    const rsiDiv = String(t.rsi_divergence || "").toUpperCase();
                    const macdDiv = String(t.macd_divergence || "").toUpperCase();
                    const stochDiv = String(t.stoch_divergence || "").toUpperCase();
                    return rsiDiv.includes("BEARISH") || macdDiv.includes("BEARISH") || stochDiv.includes("BEARISH") ||
                           rsiDiv.includes("هبوطي") || macdDiv.includes("هبوطي") || stochDiv.includes("سلبي");
                }).sort((a, b) => Number(b.divergence_strength ?? 50) - Number(a.divergence_strength ?? 50));
            }

            const limitCount = requestedAllScanRows(userMessage) ? filtered.length : requestedCount || 10;
            const topMatches = filtered.slice(0, limitCount).map(t => ({
                symbol: t.symbol,
                name: namesMap.get(t.symbol) || t.symbol,
                close: t.close != null && Number(t.close) > 0 ? Number(t.close).toFixed(2) : "غير متاح",
                change_pct: t.change_pct != null ? Number(t.change_pct).toFixed(2) : "غير متاح",
                rsi: t.rsi_14 != null ? Number(t.rsi_14).toFixed(2) : "N/A",
                macd: t.macd != null ? Number(t.macd).toFixed(4) : "N/A",
                macd_signal: t.macd_signal != null ? Number(t.macd_signal).toFixed(4) : "N/A",
                r_vol: t.r_vol != null ? Number(t.r_vol).toFixed(2) : (t.volume != null && t.vol_sma20 != null && Number(t.vol_sma20) > 0 ? (Number(t.volume) / Number(t.vol_sma20)).toFixed(2) : "غير متاح"),
                ema_50: t.ema_50 != null ? Number(t.ema_50).toFixed(2) : "N/A",
                ema_200: t.ema_200 != null ? Number(t.ema_200).toFixed(2) : "N/A",
                divergence_summary: t.divergence_summary || null,
                date: t.date || latestDate,
                bollinger_evidence: t.bollinger_evidence,
                sma_200: t.sma_200 != null ? Number(t.sma_200).toFixed(2) : "N/A",
            }));

            if (topMatches.length > 0) {
                textParts.push(`\n [نتائج الماسح الفني - قالب: ${presetTitleAr} (${presetDescAr}) بتاريخ ${latestDate}]:\n`);
                textParts.push(`| # | السهم | الاسم | السعر | التغير | RSI | حجم نسبي | تفاصيل فنية أخرى |`);
                textParts.push(`|---|---|---|---|---|---|---|---|`);
                topMatches.forEach((s, idx) => {
                    const changeSign = Number(s.change_pct) >= 0 ? `+${s.change_pct}%` : `${s.change_pct}%`;
                    const extra: string[] = [];
                    if (s.ema_50 && s.ema_50 !== "N/A") extra.push(`EMA 50: ${s.ema_50}`);
                    if (s.ema_200 && s.ema_200 !== "N/A") extra.push(`EMA 200: ${s.ema_200}`);
                    if (s.divergence_summary) extra.push(s.divergence_summary);
                    const detailText = extra.length > 0 ? extra.join(" ، ") : "-";
                    textParts.push(`| ${idx + 1} | **${s.symbol}** | ${s.name || s.symbol} | ${s.close} ج.م | ${changeSign} | ${s.rsi || "N/A"} | ${s.r_vol || "1.00"}x | ${detailText} |`);
                });
            } else {
                textParts.push(`\n [نتائج الماسح الفني - قالب: ${presetTitleAr} بتاريخ ${latestDate}]: لم يتم العثور على أسهم تطابق الشروط الدقيقة حالياً في جلسة ${latestDate}.\n`);
            }

            results.push({
                tool: "get_technical_scan",
                source: "stock_technical_indicators",
                data_time: latestDate || requestedDate || now,
                symbols: topMatches.map(s => s.symbol),
                data_type: requestedDate ? "historical" : "cached",
                availability: missingEvidenceCount ? "partial" : topMatches.length ? "available" : "empty",
                data: {
                    preset,
                    preset_name_ar: presetTitleAr,
                    description_ar: presetDescAr,
                    stocks: topMatches,
                    matches: topMatches,
                    matched_count: filtered.length,
                    excluded_session_rows: session.excluded_count,
                    missing_evidence_count: missingEvidenceCount,
                    scan_collection: { complete: missingEvidenceCount === 0 && (rawTechs || []).length < 1000,
                        total_candidates: allTechList.length, missing_evidence_count: missingEvidenceCount, excluded_session_rows: session.excluded_count },
                    ...(preset === "rsi_oversold" ? { criterion } : {}),
                    count: topMatches.length,
                    date: latestDate
                }
            });
            })();
        } catch (e) {
            console.warn("Error in get_technical_scan tool:", e);
            results.push({ tool: "get_technical_scan", source: "stock_technical_indicators", data_time: requestedDate || now, symbols: [], data_type: "cached", availability: "failed",
                error: "technical_scan_fetch_failed", data: { stocks: [], matches: [], reason: "technical_scan_fetch_failed" } });
        }
    }

    // ===== LIVE STOCK DATA =====
    if (plan.needs_live_data && plan.tools.includes("get_stock") && symbols.length > 0) {
        try {
            const [pricesRes, techsRes, stocksRes, fundamentalsRes, scansRes, scanResultsRes] = await Promise.all([
                Promise.all(
                    symbols.map(sym => {
                        let query = supabase.from("stock_prices")
                            .select("symbol, close, volume, date")
                            .ilike("symbol", sym)
                            .eq("exchange", "EGX");
                        if (requestedDate) query = query.eq("date", requestedDate);
                        return query.order("date", { ascending: false }).limit(1).maybeSingle();
                    })
                ),
                Promise.all(
                    symbols.map(async sym => {
                        let query = supabase.from("stock_technical_indicators")
                            .select("symbol, close, rsi_14, macd_signal, macd, macd_histogram, change_pct, volume, vol_sma20, vwap_20, adx_14, momentum_10, date, sma_50, ema_50, sma_200, ema_200, bb_upper, bb_lower, stoch_k, stoch_d, king_ai_score, egx_ai_score")
                            .ilike("symbol", sym)
                            .eq("exchange", "EGX");
                        if (requestedDate) query = query.eq("date", requestedDate);
                        const { data } = await query.order("date", { ascending: false }).limit(5);
                        if (!data || data.length === 0) return { data: null };
                        const latest = { ...data[0] };
                        latest.metric_dates = Object.fromEntries(Object.keys(latest).map(key => [key, latest.date || null]));
                        if (latest.king_ai_score == null || latest.egx_ai_score == null) {
                            for (let i = 1; i < data.length; i++) {
                                if (latest.king_ai_score == null && data[i].king_ai_score != null) {
                                    latest.king_ai_score = data[i].king_ai_score;
                                    latest.metric_dates.king_ai_score = data[i].date || null;
                                }
                                if (latest.egx_ai_score == null && data[i].egx_ai_score != null) {
                                    latest.egx_ai_score = data[i].egx_ai_score;
                                    latest.metric_dates.egx_ai_score = data[i].date || null;
                                }
                            }
                        }
                        return { data: latest };
                    })
                ),
                supabase.from("stocks").select("symbol, name").eq("exchange", "EGX").or(
                    symbols.map(s => `symbol.ilike.${s}`).join(",")
                ),
                supabase.from("stock_fundamentals").select("symbol, data").eq("exchange", "EGX").in("symbol", symbols),
                supabase.from("stock_scans_summary")
                    .select("symbol, scan_date, signal, wyckoff_phase, acc_score, dist_score, vol_ratio, consecutive_acc_days, consecutive_dist_days")
                    .or(symbols.map(s => `symbol.ilike.${s}`).join(","))
                    .order("scan_date", { ascending: false }),
                supabase.from("scan_results")
                    .select("id, symbol, name, signal, status, entry_price, target_price, stop_loss, exit_price, profit_loss_pct, created_at, updated_at", { count: "exact" })
                    .or(symbols.map(s => `symbol.ilike.${s}`).join(","))
                    .order("created_at", { ascending: false })
            ]);

            const pricesMap = new Map<string, any>();
            pricesRes.forEach(r => {
                if (r.data?.symbol) pricesMap.set(r.data.symbol.toUpperCase(), r.data);
            });
            const techsMap = new Map<string, any>();
            techsRes.forEach(r => {
                if (r.data?.symbol) techsMap.set(r.data.symbol.toUpperCase(), r.data);
            });

            // Always ask the live capability layer for a small symbol set. It
            // exits locally when the market is closed, and—critically—can mark
            // instruments whose live feed is unsupported even outside session.
            const liveRefreshedMap = new Map<string, { data?: any; success: boolean; error?: string; from_cache?: boolean; unsupported?: boolean }>();
            const sessionIsOpen = isEgxSessionOpen();

            if (!requestedDate && !requestedStartDate && symbols.length > 0 && symbols.length <= 5) {
                await Promise.all(symbols.map(async (sym) => {
                    const upperSym = sym.toUpperCase();
                    try {
                        const liveRes = await fetchLiveStockIndicators(upperSym, supabase);
                        liveRefreshedMap.set(upperSym, liveRes);
                        if (liveRes.success && liveRes.data && liveRes.data.close > 0) {
                            const ld = liveRes.data;
                            const existingTech = techsMap.get(upperSym) || {};
                            const metricDates = { ...existingTech.metric_dates,
                                price: ld.updated_at, close: ld.updated_at, open: ld.updated_at, high: ld.updated_at,
                                low: ld.updated_at, change_pct: ld.updated_at, change_abs: ld.updated_at };
                            for (const key of ["rsi_14", "macd", "macd_signal", "ema_50", "ema_200", "sma_50", "sma_200", "bb_upper", "bb_lower", "stoch_k", "stoch_d", "volume"] as const) {
                                metricDates[key] = ld[key] != null ? ld.updated_at : existingTech.metric_dates?.[key] || existingTech.date || null;
                            }
                            metricDates.vol_ratio = metricDates.volume;
                            techsMap.set(upperSym, {
                                ...existingTech,
                                metric_dates: metricDates,
                                symbol: upperSym,
                                close: ld.close,
                                open: ld.open,
                                high: ld.high,
                                low: ld.low,
                                change_pct: ld.change_pct,
                                change_abs: ld.change_abs,
                                rsi_14: ld.rsi_14 ?? existingTech.rsi_14,
                                macd: ld.macd ?? existingTech.macd,
                                macd_signal: ld.macd_signal ?? existingTech.macd_signal,
                                ema_50: ld.ema_50 ?? existingTech.ema_50,
                                ema_200: ld.ema_200 ?? existingTech.ema_200,
                                sma_50: ld.sma_50 ?? existingTech.sma_50,
                                sma_200: ld.sma_200 ?? existingTech.sma_200,
                                bb_upper: ld.bb_upper ?? existingTech.bb_upper,
                                bb_lower: ld.bb_lower ?? existingTech.bb_lower,
                                stoch_k: ld.stoch_k ?? existingTech.stoch_k,
                                stoch_d: ld.stoch_d ?? existingTech.stoch_d,
                                volume: ld.volume ?? existingTech.volume,
                                date: ld.updated_at.split("T")[0],
                                is_live_intraday: true,
                                live_update_time: ld.cairo_time_str,
                                live_updated_at: ld.updated_at,
                            });
                        }
                    } catch (e: any) {
                        liveRefreshedMap.set(upperSym, { success: false, error: e?.message || "تعذر التحديث" });
                    }
                }));
            }

            const stocksMap = new Map<string, any>();
            (stocksRes.data || []).forEach((s: any) => {
                if (s?.symbol) stocksMap.set(s.symbol.toUpperCase(), s);
            });
            const fundamentalsMap = new Map<string, any>();
            (fundamentalsRes.data || []).forEach((row: any) => {
                if (row?.symbol) fundamentalsMap.set(String(row.symbol).toUpperCase(), row.data || {});
            });
            const scansMap = new Map<string, any>();
            (scansRes?.data || []).forEach((row: any) => {
                const sym = String(row.symbol || "").toUpperCase();
                if (sym && !scansMap.has(sym)) {
                    scansMap.set(sym, row);
                }
            });

            const recsMap = new Map<string, any[]>();
            (scanResultsRes?.data || []).forEach((row: any) => {
                const sym = String(row.symbol || "").toUpperCase();
                if (sym) {
                    if (!recsMap.has(sym)) recsMap.set(sym, []);
                    recsMap.get(sym)!.push(row);
                }
            });

            if (pricesMap.size > 0 || techsMap.size > 0) {
                textParts.push(`\n [أحدث بيانات سوق متاحة - ${now.split("T")[0]}]:\n`);
                symbols.forEach(sym => {
                    const upperSym = sym.toUpperCase();
                    const price = pricesMap.get(upperSym);
                    const tech = techsMap.get(upperSym);
                    const stockData: any = stocksMap.get(upperSym);
                    const fundamentals = fundamentalsMap.get(upperSym) || {};
                    const scanData = scansMap.get(upperSym);
                    const liveInfo = liveRefreshedMap.get(upperSym);

                    if (price || tech) {
                        const priceData = price as any;
                        const techData = tech as any;
                        const closePrice = techData?.close ?? priceData?.close ?? "N/A";
                        // The quote date must follow the row that supplied the winning close.
                        // A technical-indicator date cannot date a fallback close from stock_prices.
                        const closeFromTech = techData?.close != null;
                        const priceDate = closeFromTech
                            ? validatedObservationDate(techData?.metric_dates?.close) || validatedObservationDate(techData?.date)
                            : validatedObservationDate(priceData?.date);
                        const priceLabel = techData?.is_live_intraday
                            ? `السعر الحالي = ${closePrice}`
                            : `آخر إغلاق مسجل = ${closePrice} بتاريخ ${priceDate || "غير محدد"}`;
                        const changeStr = techData && typeof techData.change_pct === "number"
                            ? `${techData.change_pct >= 0 ? "+" : ""}${techData.change_pct.toFixed(2)}%`
                            : "N/A";
                        const rsi = techData?.rsi_14 != null ? Number(techData.rsi_14).toFixed(2) : "N/A";
                        const macdMain = techData?.macd != null ? Number(techData.macd).toFixed(4) : "N/A";
                        const macdSignal = techData?.macd_signal != null ? Number(techData.macd_signal).toFixed(4) : "N/A";
                        const vol = techData?.volume ?? priceData?.volume ?? null;
                        const volSma20 = techData?.vol_sma20 ?? null;
                        let volRatioStr = "غير متاح";
                        let volRatioNum: number | null = null;
                        if (vol !== null && volSma20 !== null && Number(volSma20) > 0) {
                            const ratio = Number(vol) / Number(volSma20);
                            volRatioStr = `${ratio.toFixed(2)}x`;
                            volRatioNum = ratio;
                        }

                        const sma50 = techData?.sma_50 != null ? Number(techData.sma_50).toFixed(2) : "N/A";
                        const ema50 = techData?.ema_50 != null ? Number(techData.ema_50).toFixed(2) : "N/A";
                        const sma200 = techData?.sma_200 != null ? Number(techData.sma_200).toFixed(2) : "N/A";
                        const ema200 = techData?.ema_200 != null ? Number(techData.ema_200).toFixed(2) : "N/A";
                        const bbUpper = techData?.bb_upper != null ? Number(techData.bb_upper).toFixed(2) : "N/A";
                        const bbLower = techData?.bb_lower != null ? Number(techData.bb_lower).toFixed(2) : "N/A";
                        const stochK = techData?.stoch_k != null ? Number(techData.stoch_k).toFixed(2) : "N/A";
                        const stochD = techData?.stoch_d != null ? Number(techData.stoch_d).toFixed(2) : "N/A";
                        
                        const kingScore = techData?.king_ai_score != null ? `${(Number(techData.king_ai_score) * 100).toFixed(1)}%` : "N/A";
                        const egxScore = techData?.egx_ai_score != null ? `${(Number(techData.egx_ai_score) * 100).toFixed(1)}%` : "N/A";

                        const changePctNum = techData?.change_pct != null ? Number(techData.change_pct) : null;
                        const rsiNum = techData?.rsi_14 != null ? Number(techData.rsi_14) : null;
                        const macdNum = techData?.macd != null ? Number(techData.macd) : null;
                        const macdSignalNum = techData?.macd_signal != null ? Number(techData.macd_signal) : null;

                        const wyckoffPhase = scanData?.wyckoff_phase || null;
                        const accScore = scanData?.acc_score != null ? scanData.acc_score : null;
                        const distScore = scanData?.dist_score != null ? scanData.dist_score : null;
                        const wyckoffStr = wyckoffPhase ? `, مرحلة وايكوف = ${wyckoffPhase}` : "";
                        const accScoreStr = accScore != null ? `, درجة التجميع = ${accScore}/100` : "";
                        const distScoreStr = distScore != null ? `, درجة التصريف = ${distScore}/100` : "";
                        const liveStatusStr = techData?.is_live_intraday ? ` (محدث لحظياً ${techData.live_update_time})` : "";

                        // Stock recommendation status on the platform
                        const symbolRecs = recsMap.get(upperSym) || [];
                        const activeRec = symbolRecs.find((r: any) => String(r.status || "").toLowerCase() === "open");
                        const latestRec = activeRec || symbolRecs[0] || null;

                        let recInfoText = "";
                        let recDataObj: any = null;

                        if (activeRec) {
                            const entry = Number(activeRec.entry_price);
                            const curP = Number(closePrice);
                            let retPct = activeRec.profit_loss_pct != null ? Number(activeRec.profit_loss_pct) : null;
                            if (retPct == null && entry > 0 && curP > 0) {
                                retPct = ((curP - entry) / entry) * 100;
                            }
                            const retStr = retPct != null ? `${retPct >= 0 ? "+" : ""}${retPct.toFixed(2)}%` : "قيد المتابعة";
                            const durStr = formatRecDuration(activeRec.created_at);
                            recInfoText = `🟢 توجد توصية نشطة (مفتوحة) حالياً على منصة EGX Bots: إشارة ${activeRec.signal || "BUY"}، سعر الدخول ${activeRec.entry_price} ج.م، المستهدف ${activeRec.target_price} ج.م، وقف الخسارة ${activeRec.stop_loss} ج.م، صدرت ${durStr}، وحققت حتى الآن عائداً قدره ${retStr}.`;
                            recDataObj = {
                                has_recommendation: true,
                                is_active: true,
                                status: "open",
                                signal: activeRec.signal || "BUY",
                                entry_price: activeRec.entry_price,
                                target_price: activeRec.target_price,
                                stop_loss: activeRec.stop_loss,
                                created_at: activeRec.created_at,
                                duration: durStr,
                                profit_loss_pct: retPct,
                                profit_loss_str: retStr
                            };
                        } else if (latestRec) {
                            const statusLower = String(latestRec.status || "").toLowerCase();
                            const retPct = latestRec.profit_loss_pct != null ? Number(latestRec.profit_loss_pct) : null;
                            const retStr = retPct != null ? `${retPct >= 0 ? "+" : ""}${retPct.toFixed(2)}%` : "N/A";
                            const durStr = formatRecDuration(latestRec.created_at);
                            const statusDesc = statusLower === "win"
                                ? `حققت هدفها بنجاح بربح ${retStr}`
                                : statusLower === "loss"
                                    ? `ضربت وقف الخسارة بخسارة ${retStr}`
                                    : `أغلقت بعائد ${retStr}`;
                            recInfoText = `⚪ لا توجد توصية نشطة حالياً. آخر توصية سابقة صدرت للسهم على المنصة كانت ${durStr} (إشارة ${latestRec.signal || "BUY"} بسعر دخول ${latestRec.entry_price} ج.م)، وقد ${statusDesc}.`;
                            recDataObj = {
                                has_recommendation: true,
                                is_active: false,
                                status: latestRec.status,
                                signal: latestRec.signal || "BUY",
                                entry_price: latestRec.entry_price,
                                target_price: latestRec.target_price,
                                stop_loss: latestRec.stop_loss,
                                exit_price: latestRec.exit_price,
                                created_at: latestRec.created_at,
                                duration: durStr,
                                profit_loss_pct: retPct,
                                profit_loss_str: retStr,
                                outcome_desc: statusDesc
                            };
                        } else {
                            recInfoText = "⚪ لا توجد توصيات سابقة أو حالية مسجلة لهذا السهم على منصة EGX Bots.";
                            recDataObj = {
                                has_recommendation: false,
                                is_active: false,
                                status: "none",
                                message: "لا توجد توصيات سابقة أو حالية مسجلة لهذا السهم على المنصة."
                            };
                        }

                        textParts.push(`• ${sym} (${stockData?.name || sym}): ${priceLabel} ج.م${liveStatusStr}, التغير = ${changeStr}, RSI = ${rsi}, MACD = ${macdMain}, MACD Signal = ${macdSignal}, SMA 50 = ${sma50}, EMA 50 = ${ema50}, SMA 200 = ${sma200}, EMA 200 = ${ema200}, Bollinger Upper = ${bbUpper}, Bollinger Lower = ${bbLower}, Stochastic %K = ${stochK}, Stochastic %D = ${stochD}, نسبة السيولة = ${volRatioStr}${wyckoffStr}${accScoreStr}${distScoreStr}, تقييم نموذج KING AI = ${kingScore}, تقييم نموذج EGX AI = ${egxScore}\n  [موقف توصيات المنصة لسهم ${sym}]: ${recInfoText}`);

                        const isLive = Boolean(techData?.is_live_intraday);
                        const liveFailed = Boolean(sessionIsOpen && liveInfo && !liveInfo.success && !liveInfo.unsupported);

                        results.push({
                            tool: "get_stock",
                            availability: liveInfo?.unsupported && (price || tech) ? "partial" : liveInfo?.unsupported ? "unsupported" : liveFailed ? "stale" : isLive ? "available" : price || tech ? "stale" : "empty",
                            source: isLive ? "live_session" : "database",
                            // Fetch time is not an observation time. Preserve an unknown date as
                            // unknown so downstream portfolio valuation cannot treat it as today.
                            data_time: isLive ? (validatedObservationDate(techData?.live_updated_at) || "") : (priceDate || ""),
                            symbols: [upperSym],
                            data_type: isLive ? "live" : "historical",
                            data: {
                                symbol: upperSym,
                                name: stockData?.name || upperSym,
                                price: closePrice,
                                change_pct: changeStr,
                                change_pct_num: changePctNum,
                                rsi_14: rsi,
                                rsi_14_num: rsiNum,
                                macd_signal: macdSignal,
                                macd_signal_num: macdSignalNum,
                                macd: macdNum,
                                macd_histogram: macdNum != null && macdSignalNum != null ? macdNum - macdSignalNum : null,
                                vol_ratio: volRatioStr,
                                vol_ratio_num: volRatioNum,
                                volume: vol,
                                vol_sma20: volSma20,
                                sma_50: sma50,
                                ema_50: ema50,
                                sma_200: sma200,
                                ema_200: ema200,
                                bb_upper: bbUpper,
                                bb_lower: bbLower,
                                stoch_k: stochK,
                                stoch_d: stochD,
                                is_live_intraday: isLive,
                                live_update_time: techData?.live_update_time || null,
                                live_refresh_failed: liveFailed,
                                live_refresh_unsupported: Boolean(liveInfo?.unsupported),
                                live_refresh_error: liveInfo?.error || null,
                                session_open: sessionIsOpen,
                                king_ai_score: techData?.king_ai_score ?? null,
                                egx_ai_score: techData?.egx_ai_score ?? null,
                                metric_dates: { ...techData?.metric_dates, price: priceDate, close: priceDate,
                                    acc_score: scanData?.scan_date || null,
                                    vol_ratio: techData?.metric_dates?.volume || techData?.date || null,
                                    dist_score: scanData?.scan_date || null, wyckoff_phase: scanData?.scan_date || null },
                                wyckoff_phase: wyckoffPhase,
                                wyckoff_status: scanData && (wyckoffPhase != null || accScore != null || distScore != null) ? "observed" : "unavailable",
                                wyckoff_as_of: scanData?.scan_date || null,
                                acc_score: accScore,
                                dist_score: distScore,
                                signal: scanData?.signal || null,
                                consecutive_acc_days: scanData?.consecutive_acc_days ?? null,
                                consecutive_dist_days: scanData?.consecutive_dist_days ?? null,
                                market_cap: fundamentals.marketCap ?? fundamentals.market_cap ?? null,
                                eps: fundamentals.eps ?? null,
                                book_value_per_share: fundamentals.bookValuePerShare ?? fundamentals.book_value_per_share ?? null,
                                pe_ratio: fundamentals.peRatio ?? fundamentals.pe_ratio ?? null,
                                recommendation: recDataObj
                            }
                        });
                    }
                });
            }
        } catch (e) {
            console.warn("Error fetching live stock data:", e);
        }
    }

    // ===== CORPORATE ACTIONS (rights issues / splits / dividends / bonus shares) =====
    // Free + smart: database first; for symbols with no coverage, a keyless web
    // search runs during the chat and its classified results are saved back
    // into corporate_actions so future questions hit the DB directly.
    const caMentioned = CORPORATE_ACTIONS_QUERY_PATTERN.test(userMessage);
    const caToolsRelevant = plan.tools.includes("get_stock")
        || plan.tools.includes("get_news")
        || plan.tools.includes("get_comparison")
        || plan.tools.includes("get_corporate_actions");
    if ((caMentioned || caToolsRelevant) && symbols.length > 0 && !requestedDate && !requestedStartDate) {
        try {
            const caResult = await getCorporateActionsForSymbols(supabase, symbols, {
                // Routine stock analysis stays DB-first/read-only. Use the web
                // fallback only when the user explicitly asks about a corporate
                // action, which avoids unnecessary latency on normal stock chats.
                enableWebSearch: caMentioned,
            });
            if (caResult.items.length > 0) {
                textParts.push(formatCorporateActionsSummary(caResult));
                results.push({
                    tool: "get_corporate_actions",
                    source: caResult.fromWeb > 0 ? "database+web" : caResult.fromCache ? "database+web_cache" : "database",
                    data_time: now,
                    symbols: caResult.symbolsCovered,
                    data_type: "live",
                    availability: caResult.failedSymbols?.length ? "partial" : "available",
                    data: {
                        corporate_actions: caResult.items,
                        failed_symbols: caResult.failedSymbols || [],
                        counts: {
                            total: caResult.items.length,
                            from_database: caResult.fromDatabase,
                            from_web: caResult.fromWeb,
                            saved_to_database: caResult.savedToDatabase,
                        },
                    },
                });
                // Attach per-symbol actions to every get_stock result so
                // single-stock analysis always carries its corporate actions
                results
                    .filter(r => r.tool === "get_stock" && r.data && typeof r.data === "object")
                    .forEach(r => {
                        const sym = String(r.symbols?.[0] || r.data?.symbol || "").toUpperCase();
                        r.data.corporate_actions = caResult.items.filter(
                            i => String(i.symbol).toUpperCase() === sym
                        );
                    });
            } else if (caMentioned) {
                const failed = Boolean(caResult.failedSymbols?.length);
                textParts.push(failed
                    ? `\n [أحداث مالية]: تعذر استكمال البحث للأسهم ${caResult.failedSymbols!.join("، ")}؛ غياب النتائج لا يؤكد عدم وجود أحداث مالية.\n`
                    : `\n [أحداث مالية]: لم يُعثر على أحداث مالية ضمن المصادر والفترة التي تم فحصها للأسهم ${symbols.join("، ")}.\n`);
                results.push({ tool: "get_corporate_actions", source: "database+web", data_time: now,
                    symbols, data_type: "cached", availability: failed ? "failed" : "empty",
                    data: { corporate_actions: [], failed_symbols: caResult.failedSymbols || [] },
                    ...(failed ? { error: "corporate_actions_lookup_incomplete" } : {}),
                });
            }
        } catch (e) {
            console.warn("Error fetching corporate actions:", e);
        }
    }

    // ===== MARKET / INDICES =====
    const needsGeneralMarketData = plan.tools.includes("get_market")
        || plan.tools.includes("get_indices")
        || (plan.intent === "market_summary" && plan.tools.length === 0);
    if (needsGeneralMarketData && plan.needs_live_data) {
        let usedCache = false;
        try {
            const { data: marketCache } = await supabase
                .from("market_cache")
                .select("payload")
                .eq("cache_key", `market_status_${AI_CONFIG.tools.defaultCountry}`)
                .maybeSingle();

            if (marketCache?.payload && !requestedDate) {
                usedCache = true;
                const payload = marketCache.payload;
                const egxDate = payload.egx30?.[payload.egx30.length - 1]?.date || "";
                textParts.push(`\n [حالة السوق - ${egxDate}]:`);

                const latestClose = (rows: any[]) => Number(rows?.[rows.length - 1]?.close);
                const dailyChangePct = (rows: any[]) => {
                    const latest = latestClose(rows);
                    const previous = Number(rows?.[rows.length - 2]?.close);
                    return rows?.length > 1 && Number.isFinite(latest) && Number.isFinite(previous) && previous !== 0
                        ? ((latest / previous) - 1) * 100
                        : null;
                };
                const egx30Close = latestClose(payload.egx30);
                const egx100Close = latestClose(payload.egx100);
                const egx30ChangePct = dailyChangePct(payload.egx30);
                const egx100ChangePct = dailyChangePct(payload.egx100);

                if (payload.egx30?.[0]) {
                    textParts.push(`• EGX30: ${egx30Close || "N/A"} نقطة${egx30ChangePct == null ? "" : ` (${egx30ChangePct >= 0 ? "+" : ""}${egx30ChangePct.toFixed(2)}% عن الجلسة السابقة)`}`);
                }
                if (payload.egx100?.[0]) {
                    textParts.push(`• EGX100: ${egx100Close || "N/A"} نقطة${egx100ChangePct == null ? "" : ` (${egx100ChangePct >= 0 ? "+" : ""}${egx100ChangePct.toFixed(2)}% عن الجلسة السابقة)`}`);
                }
                if (payload.usdegp?.[0]) {
                    textParts.push(`• USD/EGP: ${payload.usdegp[payload.usdegp.length - 1]?.close || "N/A"} جنيه`);
                }
                if (payload.regime) {
                    textParts.push(`• اتجاه السوق: ${payload.regime}`);
                }
                if (payload.top_gainers && Array.isArray(payload.top_gainers) && payload.top_gainers.length > 0) {
                    textParts.push(`\n أعلى الأسهم ارتفاعاً:`);
                    payload.top_gainers.slice(0, AI_CONFIG.tools.topGainersLosersLimit).forEach((stock: any) => {
                        textParts.push(`• ${stock.symbol}: ${stock.change || 'N/A'}%`);
                    });
                }
                if (payload.top_losers && Array.isArray(payload.top_losers) && payload.top_losers.length > 0) {
                    textParts.push(`\n أعلى الأسهم انخفاضاً:`);
                    payload.top_losers.slice(0, AI_CONFIG.tools.topGainersLosersLimit).forEach((stock: any) => {
                        textParts.push(`• ${stock.symbol}: ${stock.change || 'N/A'}%`);
                    });
                }

                results.push({
                    tool: "get_market",
                    source: "database",
                    data_time: egxDate,
                    symbols: ["EGX30", "EGX100", "USDEGP"],
                    data_type: "historical",
                    data: {
                        quote_kind: "daily_close",
                        is_live_intraday: false,
                        component_dates: {
                            egx30: egxDate || null,
                            egx100: payload.egx100?.[payload.egx100.length - 1]?.date || null,
                            usd: payload.usdegp?.[payload.usdegp.length - 1]?.date || null,
                        },
                        egx30: egx30Close,
                        egx30_change_pct: egx30ChangePct,
                        egx100: egx100Close,
                        egx100_change_pct: egx100ChangePct,
                        usd: payload.usdegp?.[payload.usdegp.length - 1]?.close,
                        regime: payload.regime,
                        top_gainers: payload.top_gainers,
                        top_losers: payload.top_losers
                    }
                });
            }
        } catch (e) {
            console.warn("Error fetching market data:", e);
        }

        if (!usedCache || results.find(r => r.tool === "get_market")?.data?.top_gainers?.length === 0 || plan.tools.includes("get_market")) {
            // Complete the market cache with session-level movers from technical indicators.
            try {
                let techQuery = supabase
                    .from("stock_technical_indicators")
                    .select("symbol, change_pct, volume, vol_sma20, date")
                    .order("date", { ascending: false })
                    .limit(500);
                if (requestedDate) techQuery = techQuery.eq("date", requestedDate);
                const { data: latestTechs } = await techQuery;

            if (latestTechs && latestTechs.length > 0) {
                const maxTechDate = latestTechs[0].date;
                const todayTechs = latestTechs.filter((r: any) => r.date === maxTechDate && !NON_EQUITY_SYMBOLS.has(r.symbol));

                if (todayTechs.length > 0) {
                    let gainers = todayTechs
                        .filter((r: any) => Number(r.change_pct || 0) > 0)
                        .sort((a: any, b: any) => Number(b.change_pct || 0) - Number(a.change_pct || 0))
                        .slice(0, requestedCount || 10); // get top N

                    let losers = todayTechs
                        .filter((r: any) => Number(r.change_pct || 0) < 0)
                        .sort((a: any, b: any) => Number(a.change_pct || 0) - Number(b.change_pct || 0))
                        .slice(0, requestedCount || 10); // get top N

                    const moverSymbols = Array.from(new Set([...gainers, ...losers].map((r: any) => r.symbol)));
                    if (moverSymbols.length > 0) {
                        const { data: moverStocks } = await supabase.from('stocks').select('symbol, name').in('symbol', moverSymbols);
                        const moverNames = new Map<string, string>();
                        (moverStocks || []).forEach((s: any) => { if (s?.symbol) moverNames.set(s.symbol, s.name || s.symbol); });

                        gainers = gainers.map((r: any) => ({ ...r, name: moverNames.get(r.symbol) || r.symbol }));
                        losers = losers.map((r: any) => ({ ...r, name: moverNames.get(r.symbol) || r.symbol }));
                    }

                    if (gainers.length > 0) {
                        textParts.push(`\n [أعلى الأسهم ارتفاعاً - إغلاق يومي ${maxTechDate}]:`);
                        gainers.forEach((r: any) => {
                            textParts.push(`• ${r.symbol}: +${Number(r.change_pct).toFixed(2)}%`);
                        });
                    }
                    if (losers.length > 0) {
                        textParts.push(`\n [أعلى الأسهم انخفاضاً - إغلاق يومي ${maxTechDate}]:`);
                        losers.forEach((r: any) => {
                            textParts.push(`• ${r.symbol}: ${Number(r.change_pct).toFixed(2)}%`);
                        });
                    }

                    // Update results array for other components like buildMarketLiquidityResponse
                    let marketResult = results.find(r => r.tool === "get_market");
                    if (!marketResult) {
                        marketResult = {
                            tool: "get_market",
                            source: "database",
                            data_time: maxTechDate,
                            symbols: ["EGX30", "USDEGP"],
                            data_type: "historical",
                            data: {
                                quote_kind: "daily_close",
                                is_live_intraday: false,
                                egx30: null,
                                usd: null,
                                regime: null,
                                top_gainers: [],
                                top_losers: []
                            }
                        };
                        results.push(marketResult);
                    }
                    marketResult.data.component_dates = { ...marketResult.data.component_dates, movers: maxTechDate };
                    marketResult.data.top_gainers = gainers.map((g: any) => ({ symbol: g.symbol, name: g.name, change: g.change_pct }));
                    marketResult.data.top_losers = losers.map((l: any) => ({ symbol: l.symbol, name: l.name, change: l.change_pct }));
                }
            }
        } catch (e) {
            console.warn("Error computing top gainers/losers:", e);
        }
        }
    }

    // ===== NEWS =====
    if (plan.tools.includes("get_news")) {
        try {
            const lookbackDate = requestedStartDate ? new Date(`${requestedStartDate}T00:00:00Z`) : requestedDate ? new Date(`${requestedDate}T00:00:00Z`) : new Date();
            if (!requestedStartDate) lookbackDate.setDate(lookbackDate.getDate() - AI_CONFIG.tools.newsDaysLookback);
            const lookbackDateStr = lookbackDate.toISOString().split("T")[0];
            const scopedNewsSymbols = symbols.length > 0 ? symbols : await resolveSectorSymbols();
            let newsQuery = supabase
                .from("stock_news_sentiment")
                .select("symbol, date, sentiment_score, news_count, headlines")
                .eq("exchange", AI_CONFIG.tools.defaultExchange)
                .gte("date", lookbackDateStr)
                .gt("news_count", 0)
                .order("date", { ascending: false })
                .limit(AI_CONFIG.tools.newsLimit);

            if (scopedNewsSymbols.length > 0) {
                newsQuery = newsQuery.or(scopedNewsSymbols.map(s => `symbol.ilike.${s}`).join(","));
            }

            if (requestedDate) newsQuery = newsQuery.eq("date", requestedDate);
            if (requestedStartDate && requestedEndDate) newsQuery = newsQuery.gte("date", requestedStartDate).lte("date", requestedEndDate);
            const { data: newsData } = await newsQuery;

            const uniqueSymbols = Array.from(new Set((newsData || []).map((r: any) => String(r.symbol || "").toUpperCase()).filter(Boolean))) as string[];
            const { data: nameRows } = uniqueSymbols.length
                ? await supabase.from("stocks").select("symbol, name").in("symbol", uniqueSymbols).limit(uniqueSymbols.length)
                : { data: [] };
            const nameMap = new Map<string, string>((nameRows || []).map((r: any): [string, string] => [String(r.symbol).toUpperCase(), String(r.name || "")]));
            const filteredNewsData = sanitizeNewsRows(newsData || [], nameMap);
            const newsEvidence = summarizeNewsEvidence(filteredNewsData);
            textParts.push(`\n[تغطية أخبار اليوم ${newsEvidence.today} بتوقيت القاهرة]: ${newsEvidence.today_count ? `${newsEvidence.today_count} عنوان بتاريخ اليوم` : "لم نعثر على خبر موثق بتاريخ اليوم في المصدر المتاح؛ هذا لا يثبت عدم وجود أخبار"}.`);
            if (filteredNewsData.length > 0) {
                const newsPeriodLabel = requestedStartDate && requestedEndDate
                    ? `الفترة من ${requestedStartDate} إلى ${requestedEndDate}`
                    : `آخر ${AI_CONFIG.tools.newsDaysLookback} أيام`;
                textParts.push(`\n [أخبار وتحليلات المعنويات للأسهم - ${newsPeriodLabel}]:\n`);
                const newsByDate = new Map<string, any[]>();
                filteredNewsData.forEach((item: any) => {
                    const dateKey = item.event_date || "تاريخ النشر غير موثق";
                    if (!newsByDate.has(dateKey)) {
                        newsByDate.set(dateKey, []);
                    }
                    newsByDate.get(dateKey)!.push(item);
                });

                const sortedDates = Array.from(newsByDate.keys()).sort().reverse();
                sortedDates.forEach((date) => {
                    textParts.push(` تاريخ: ${date}`);
                    const items = newsByDate.get(date) || [];
                    items.slice(0, AI_CONFIG.tools.newsHeadlinesMaxPerDay).forEach((item: any) => {
                        const sentiment = item.sentiment_score == null ? "غير متاح" : item.sentiment_score > 0.15 ? "إيجابي" :
                            item.sentiment_score < -0.15 ? "سلبي" : "محايد";
                        const scorePercent = item.sentiment_score == null ? "غير متاح" : `${(item.sentiment_score * 100).toFixed(1)}%`;
                        textParts.push(`  • ${item.symbol}: معنويات = ${sentiment} (${scorePercent}) | عدد الأخبار: ${item.news_count || 0}`);

                        if (Array.isArray(item.headlines) && item.headlines.length > 0) {
                            item.headlines.forEach((hl: string) => {
                                textParts.push(`    - ${hl}`);
                            });
                        }
                    });
                });
            }

            results.push({
                tool: "get_news",
                source: "database",
                data_time: newsEvidence.latest_event_date || "",
                symbols,
                data_type: newsEvidence.today_count ? "cached" : "historical",
                availability: !newsEvidence.headline_count ? "empty" : newsEvidence.today_count ? "available" : "stale",
                data: filteredNewsData,
                evidence: newsEvidence.articles.map((article, index) => ({
                    id: `get_news-${index}`, source: "stock_news_sentiment", title: article.title,
                    as_of: article.event_date, fetched_at: now,
                    freshness: article.event_date === newsEvidence.today ? "fresh" as const : article.event_date ? "stale" as const : "unknown" as const,
                    claim: article.title, confidence: null,
                })),
            });

            // The requested news is not in the database: fall back to a keyless
            // web search so the user still gets sourced results instead of a
            // plain "no news" answer (only for undated, current-news requests).
            const combinedNews = filteredNewsData;
            const hasNewsContent = combinedNews.some((item: any) => (Array.isArray(item?.headlines) && item.headlines.length > 0) || Number(item?.news_count) > 0);
            const requestsCurrentNews = !requestedStartDate && (!requestedDate || requestedDate === todayInCairo());
            if (requestsCurrentNews && (!hasNewsContent || newsEvidence.today_count === 0) && symbols.length > 0) {
                const { data: nameRows } = await supabase.from("stocks").select("symbol, name");
                const nameMap = new Map((nameRows || []).map((r: any) => [String(r.symbol).toUpperCase(), r.name]));
                const names = symbols.map(s => nameMap.get(String(s).toUpperCase()) || s);
                const webQuery = `أخبار ${names.join(" ")} البورصة المصرية`;
                const webResults = await searchWeb(webQuery, 5);
                if (webResults.length > 0) {
                    textParts.push(`\n [بحث على الإنترنت بعد غياب الأخبار في قاعدة البيانات]: ${webResults.length} نتيجة للطلب "${webQuery}".`);
                    results.push({ tool: "search_web", source: "web", data_time: now, symbols, data_type: "live", data: { query: webQuery, fallback_for: "get_news", results: webResults } });
                }
            }
        } catch (e) {
            console.warn("Error fetching news:", e);
        }
    }

    // ===== EGX DISCLOSURES & INSIDER TRACKING =====
    if (plan.tools.includes("get_disclosures")) {
        try {
            const groundedOnly = groundedDisclosureChatEnabled();
            let query = supabase.from("egx_disclosures")
                .select(groundedOnly ? VERIFIED_DISCLOSURE_CHAT_COLUMNS :
                    "id, symbol, company_name, disclosure_type, disclosure_date, title, raw_content, ai_summary, sentiment, action_type, shares_count, party_name, party_role, source_url, metadata")
                .order("disclosure_date", { ascending: false });
            if (groundedOnly) query = query.eq("metadata->grounded_disclosure->>status", "verified");

            if (symbols.length > 0) {
                query = query.in("symbol", symbols);
            }
            const uuidMatch = userMessage.match(/\b([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\b/i);
            if (uuidMatch && typeof (query as any).eq === "function") {
                query = (query as any).eq("id", uuidMatch[1]);
            }
            query = query.limit(10);
            const { data: disclosures, error } = await query;
            if (!error && groundedOnly) {
                const filings = (disclosures || []).flatMap((row: unknown) => {
                    const verified = projectVerifiedDisclosureForChat(row);
                    return verified ? [verified] : [];
                });
                results.push({
                    tool: "get_disclosures",
                    source: "database",
                    data_time: now,
                    symbols,
                    data_type: "cached",
                    availability: filings.length ? "available" : "empty",
                    data: filings,
                });
                textParts.push(
                    "\n[Verified official filings; publication and transaction dates are separate. A plan/request is not an execution.]\n" +
                    filings.map((d: ReturnType<typeof projectVerifiedDisclosureForChat>) => d &&
                        `- ${d.date || ""} [${d.symbol || ""}]: ${d.title || ""} | ${d.source_url}`).join("\n") +
                    "\n"
                );
            } else if (!error && disclosures && disclosures.length > 0) {
                const enriched = disclosures.map((d: any) => ({
                    ...d,
                    image_url: `/api/disclosures/image/${d.id}`,
                    markdown_image: `![صورة الإفصاح الرسمي](/api/disclosures/image/${d.id})`,
                }));
                results.push({
                    tool: "get_disclosures",
                    source: "database",
                    data_time: now,
                    symbols,
                    data_type: "cached",
                    availability: "available",
                    data: enriched,
                });
                textParts.push(`\n [إفصاحات وتعاملات الداخليين]: تم العثور على ${enriched.length} إفصاح حديث:\n` +
                    enriched.map((d: any) => `- [ID: ${d.id}] ${d.disclosure_date} [${d.symbol || "عام"}]: ${d.title} (تحليل الذكاء الاصطناعي: ${d.ai_summary}) | صورة المستند: ![صورة الإفصاح الرسمي](/api/disclosures/image/${d.id})`).join("\n") + "\n");
            }
        } catch (e) {
            console.warn("Error fetching disclosures in tools-v2:", e);
        }
    }

    // ===== WEB SEARCH (explicit request / information missing from database) =====
    if (plan.tools.includes("search_web")) {
        try {
            let webQuery = userMessage
                .replace(/(?:ابحث|دور|فتش|بحث|شوف|بص|سيرش|شيك|تشيك)/gi, "")
                .replace(/(?:في|فى|على|عن|من|عبر)\s*(?:النت|الانترنت|الإنترنت|جوجل|المواقع|الويب)/gi, "")
                .replace(/\s+/g, " ")
                .trim();
            
            // Clean up referential pronouns
            if (webQuery === "عنها" || webQuery === "عنه" || webQuery === "عنهم" || webQuery === "عليها" || webQuery === "عليه") {
                webQuery = "";
            }

            // Normalize colloquial time words and localize market-scoped
            // queries to the Egyptian market so the search engine does not
            // default to Gulf markets (Saudi etc.).
            webQuery = webQuery
                .replace(/(?:الجاى|الجاي|الجايه|الجاية|اللي جاي|اللي جاية)/g, "القادم")
                .trim();
            const hasOtherCountry = /(?:سعودي|سعودية|إمارات|امارات|كويت|بحرين|قطر|أمريكا|امريكا|عالمي|عالمية)/i.test(webQuery);
            if (webQuery && !hasOtherCountry && !/البورص[ةه]|مصر|egx/i.test(webQuery)) {
                webQuery = `${webQuery} البورصة المصرية`;
            }

            // Fallback: extract search query from previous user turn (excluding search trigger commands)
            if (!webQuery && Array.isArray(history) && history.length > 0) {
                const searchKeywordsRegex = /(?:ابحث|دور|فتش|بحث|شوف|بص|سيرش|شيك|تشيك)\s*(?:في|فى|على|عن)\s*(?:النت|الانترنت|الإنترنت|جوجل|المواقع|الويب)/i;
                const lastActualUserMsg = [...history]
                    .reverse()
                    .find(m => m.role === "user" && !searchKeywordsRegex.test(m.content))
                    ?.content || "";

                if (lastActualUserMsg) {
                    const cleanedPrev = lastActualUserMsg
                        .replace(/(?:عندك|هل|ايه|إيه|أخبار|اخبار|عن|سهم|شركة|شركه|تحليل|في|فيها|ليه|لماذا|ازاي|إزاي|مقارنة|قارن|قريب|سعر|سعرها|\?|؟)/gi, "")
                        .replace(/(?:الاسبوع\s*ده|الأسبوع\s*ده|الاسبوع\s*الحالي|الاسبوع\s*الجاري|النهارده|اليوم|كلها|كل|جميع|الفتره\s*دي|الفترة\s*دي|ده|دى|هذا|هذه|السهم|الاسهم|للاسهم|للأسهم)/gi, "")
                        .trim();
                    
                    if (cleanedPrev) {
                        let targetSubject = cleanedPrev;
                        if (symbols.length > 0) {
                            const { data: nameRows } = await supabase.from("stocks").select("symbol, name").in("symbol", symbols);
                            if (nameRows && nameRows.length > 0) {
                                const names = nameRows.map((r: any) => r.name || r.symbol);
                                targetSubject = `${cleanedPrev} ${names.join(" ")}`;
                            } else {
                                targetSubject = `${cleanedPrev} ${symbols.join(" ")}`;
                            }
                        }
                        webQuery = `${targetSubject} البورصة المصرية`;
                    }
                }
            }

            if (!webQuery) {
                if (symbols.length > 0) {
                    const { data: nameRows } = await supabase.from("stocks").select("symbol, name").in("symbol", symbols);
                    if (nameRows && nameRows.length > 0) {
                        const names = nameRows.map((r: any) => r.name || r.symbol);
                        webQuery = `أخبار سهم ${names.join(" ")} البورصة المصرية`;
                    } else {
                        webQuery = `أخبار سهم ${symbols.join(" ")} البورصة المصرية`;
                    }
                } else {
                    webQuery = "البورصة المصرية";
                }
            }

            const webResults = await searchWeb(webQuery, 6);
            results.push({ tool: "search_web", source: "web", data_time: now, symbols, data_type: "live", data: { query: webQuery, results: webResults } });
            if (webResults.length > 0) {
                textParts.push(`\n [نتائج بحث الإنترنت للطلب "${webQuery}"]: ${webResults.length} نتيجة موثقة بمصادرها.`);
            }
        } catch (e) {
            console.warn("Error running web search:", e);
        }
    }

    // ===== RECOMMENDATIONS / SIGNALS =====
    if (plan.tools.includes("get_recommendations") || plan.tools.includes("get_signals")) {
        try {
            const oldestRequest = plan.entities.recommendation_order === "oldest";
            const normMsg = userMessage.toLowerCase().replace(/[أإآ]/g, "ا").replace(/ة/g, "ه").replace(/ى/g, "ي");
            const isHistoricalRec = /(?:قديم|أقدم|اقدم|سابق|سابق[ةه]|تاريخ|أرشيف|ارشيف|مغلق[ةه]|حققت|ضربت|نتائج|أداء|اداء|سجل)/i.test(normMsg);
            const recFilter = plan.entities.recommendation_filter === "open_public"
                ? "open"
                : plan.entities.recommendation_filter || (
                /(?:مفتوح|نشط)/i.test(normMsg) ? "open" :
                /(?:الاسبوع\s+الحال|هذا\s+الاسبوع)/i.test(normMsg) ? "this_week" :
                /(?:الاسبوع\s+الماضي|الاسبوع\s+اللى\s+فات|الاسبوع\s+السابق)/i.test(normMsg) ? "last_week" :
                isHistoricalRec ? "all" : "open"
            );

            const isGated = paymentsEnabled() && !userIsPro;

            // Free user requesting recommendations (general, specific symbol, this week, last week, etc.)
            if (isGated) {
                let openCount = 10;
                try {
                    const { count } = await supabase.from("scan_results")
                        .select("id", { count: "exact", head: true })
                        .eq("country", AI_CONFIG.tools.defaultCountry)
                        .eq("status", "open");
                    if (typeof count === "number") openCount = count;
                } catch (err) {
                    console.warn("[RECOMMENDATIONS] failed to count open recs:", err);
                }
                const proMsg = symbols.length > 0
                    ? `إشارات وتوصيات الأسهم الفورية بمستهدفاتها وأسعار الدخول ووقف الخسارة هي ميزة حصرية لمشتركي باقة Pro. يمكنك ترقية حسابك للوصول إلى توصيات وإشارات النظام الفورية.`
                    : `إشارات وتوصيات المنصة الفورية المفتوحة (مع مستهدفات وأسعار الدخول ووقف الخسارة المحدثة) هي ميزة حصرية لمشتركي باقة Pro. يوجد حالياً ${openCount} توصيات مفتوحة بالمنصة متاحة بالكامل للمشتركين. للوصول إلى التوصيات الفورية وتنبيهات قناة VIP، يمكنك ترقية حسابك إلى Pro.`;
                results.push({
                    tool: "get_recommendations",
                    source: "scan_results",
                    data_time: now,
                    symbols: symbols,
                    data_type: "historical",
                    data: [],
                    pro_locked: true,
                    error: proMsg,
                    availability: "partial",
                    recommendation_collection: {
                        matched_total: openCount,
                        fetched_count: 0,
                        returned_count: 0,
                        excluded_count: 0,
                        complete: true,
                        capped: false,
                        fetch_failed: false
                    }
                });
                textParts.push(`[توصيات المنصة]: ${proMsg}`);
            } else {
                const fetchRecommendationPage = (from: number, to: number) => {
                    let query = supabase.from("scan_results")
                        .select("id, symbol, name, signal, status, entry_price, target_price, stop_loss, exit_price, profit_loss_pct, created_at, updated_at", { count: "exact" })
                        .eq("country", AI_CONFIG.tools.defaultCountry);
                    if (symbols.length > 0) query = query.or(symbols.map(s => `symbol.ilike.${s}`).join(","));

                    if (recFilter === "open") {
                        query = query.eq("status", "open");
                    } else if (recFilter === "this_week") {
                        const { thisWeekStart } = getWeekDateRanges();
                        query = query.gte("created_at", thisWeekStart);
                    } else if (recFilter === "last_week") {
                        const { lastWeekStart, lastWeekEnd } = getWeekDateRanges();
                        query = query.gte("created_at", lastWeekStart).lte("created_at", lastWeekEnd);
                    }

                    return query.order("created_at", { ascending: oldestRequest }).order("id", { ascending: oldestRequest }).range(from, to);
                };
                const page = await fetchRecommendationPages(fetchRecommendationPage);
                if (page.error && !page.rows.length) throw page.error;
                let recsData = (page.rows || []).filter(
                    (row: any) => String(row?.status || "").toLowerCase() !== "cancelled"
                );

                // For gated users, apply signal delay / lock logic to rows:
                if (isGated) {
                    const delayDays = Number(process.env.FREE_SIGNAL_DELAY_DAYS || 15) || 15;
                    const cutoffTime = Date.now() - delayDays * 86400000;
                    recsData = recsData.filter((row: any) => {
                        const isClosed = ["win", "loss"].includes(String(row.status || "").toLowerCase());
                        if (!isClosed) return false; // Open signals are never revealed to gated users
                        const createdMs = row.created_at ? new Date(String(row.created_at)).getTime() : Number.NaN;
                        const closedAtMs = row.updated_at ? new Date(String(row.updated_at)).getTime() : createdMs;
                        return Number.isFinite(closedAtMs) && closedAtMs <= cutoffTime;
                    });
                }

                const scopedRecs = symbols.length > 0
                    ? (recsData || []).filter((row: any) => symbols.includes(String(row.symbol || "").toUpperCase()))
                    : (recsData || []);
                if (scopedRecs.length > 0) {
                    const recommendationSymbols = Array.from(new Set(scopedRecs.map((row: any) => String(row.symbol || "").toUpperCase()).filter(Boolean)));
                    const latestBySymbol = new Map<string, any>();
                    const quoteFailures = new Set<string>();
                    for (let offset = 0; offset < recommendationSymbols.length; offset += 8) {
                        await Promise.all(recommendationSymbols.slice(offset, offset + 8).map(async symbol => {
                            try {
                                const { data: quotes, error: quoteError } = await supabase.from("stock_prices")
                                    .select("symbol, close, date").eq("exchange", AI_CONFIG.tools.defaultExchange)
                                    .eq("symbol", symbol).order("date", { ascending: false }).limit(1);
                                if (quoteError) quoteFailures.add(symbol);
                                else if (quotes?.[0]) latestBySymbol.set(symbol, quotes[0]);
                            } catch { quoteFailures.add(symbol); }
                        }));
                    }
                    const enrichedRecommendations = scopedRecs.map((row: any) => {
                        const entry = positiveRecommendationPrice(row.entry_price);
                        const target = positiveRecommendationPrice(row.target_price);
                        const stop = positiveRecommendationPrice(row.stop_loss);
                        const signal = String(row.signal || "").toUpperCase();
                        const validDate = !!row.created_at && Number.isFinite(Date.parse(row.created_at));
                        const quality = { ok: validDate, reason: validDate ? null : "missing_date" };
                        const levelsValid = signal === "BUY"
                            ? entry != null && target != null && stop != null && target > entry
                            : signal === "SELL"
                                ? entry != null && target != null && stop != null && target < entry
                                : false;
                        const current = latestBySymbol.get(String(row.symbol || "").toUpperCase());
                        const currentPrice = positiveRecommendationPrice(current?.close);
                        const performance = recommendationPerformance({ ...row, current_price: currentPrice, current_date: current?.date || null });
                        return {
                            ...row,
                            current_price: currentPrice,
                            current_date: current?.date || null,
                            stored_profit_loss_pct: row.profit_loss_pct,
                            profit_loss_pct: performance.return_pct,
                            ...performance,
                            quote_status: quoteFailures.has(String(row.symbol || "").toUpperCase()) ? "failed" : currentPrice == null ? "missing" : "available",
                            status_label: row.status === "open" ? "نشطة (مفتوحة)" : row.status === "win" ? "حققت الهدف (رابحة)" : row.status === "loss" ? "ضربت الوقف (خاسرة)" : (row.status || "مغلقة"),
                            validation: { ok: quality.ok && levelsValid, date: quality, levels: levelsValid ? null : "invalid_trade_levels" }
                        };
                    }).filter((row: any) => row.validation.ok);
                    const collection = {
                        ...page.collection, returned_count: enrichedRecommendations.length,
                        excluded_count: page.rows.length - enrichedRecommendations.length,
                        complete: page.collection.complete && page.rows.length === enrichedRecommendations.length,
                    };

                    if (enrichedRecommendations.length === 0) {
                        const noRecMsg = `وُجدت ${page.rows.length} توصية مطابقة، لكن بياناتها لا تجتاز التحقق من التاريخ ومستويات الدخول والهدف والوقف. تعذر عرض قائمة موثقة.`;
                        results.push({ tool: "get_recommendations", source: "validation", data_time: now, symbols: [], data_type: "historical", data: [], error: noRecMsg, availability: "partial", recommendation_collection: collection });
                        textParts.push(`[توصيات المنصة]: ${noRecMsg}`);
                    } else {
                        const filterTitle = recFilter === "open" ? "التوصيات المفتوحة الحالية" : recFilter === "this_week" ? "توصيات الأسبوع الحالي" : recFilter === "last_week" ? "توصيات الأسبوع الماضي" : "إشارات وتوصيات التداول";
                        const summary = summarizeRecommendationEvidence(enrichedRecommendations, collection);
                        textParts.push(`\n [${filterTitle} من منصة EGX Bots]: المعروض ${summary.count} من ${collection.matched_total ?? "إجمالي غير مؤكد"} توصية مطابقة. ${collection.complete ? "القائمة كاملة." : `القائمة غير مكتملة؛ المستبعد للتحقق ${collection.excluded_count}${collection.capped ? "؛ بلغ الجلب الحد الأقصى" : ""}${collection.fetch_failed ? "؛ تعذر استكمال الجلب" : ""}.`}`);
                        textParts.push(`التقييم: ${summary.profit} رابحة، ${summary.loss} خاسرة، ${summary.flat} متعادلة، ${summary.unknown} غير قابلة للحساب. عوائد المفتوح غير محققة؛ المغلق محسوب من سعر الخروج.`);
                        enrichedRecommendations.forEach((r: any, idx: number) => {
                            const retSign = r.return_pct != null ? `${r.return_pct >= 0 ? "+" : ""}${Number(r.return_pct).toFixed(2)}%` : "-";
                            const dur = formatRecDuration(r.created_at);
                            textParts.push(`• ${idx + 1}. ${r.symbol} (${r.name || r.symbol}): إشارة ${r.signal || "BUY"} | حالة ${r.status_label} | دخول ${r.entry_price} ج.م | مستهدف ${r.target_price} ج.م | وقف ${r.stop_loss} ج.م | عائد ${retSign} (${r.return_basis}) | سعر التقييم ${r.valuation_price ?? "غير متاح"} بتاريخ ${r.valuation_date || "غير موثق"} | تاريخ الإشارة ${r.signal_date} | ${dur}`);
                        });

                        results.push({
                            tool: "get_recommendations",
                            source: "scan_results",
                            data_time: enrichedRecommendations.map((r: any) => String(r.created_at || "").slice(0, 10)).filter(Boolean).sort().pop() || now,
                            symbols: enrichedRecommendations.map((r: any) => r.symbol),
                            data_type: "historical",
                            data: enrichedRecommendations,
                            recommendation_collection: collection,
                            availability: collection.complete && !quoteFailures.size && !summary.unknown ? "available" : "partial",
                            evidence: enrichedRecommendations.flatMap((r: any) => [
                                { source: "scan_results", as_of: r.signal_date, fetched_at: now, claim: `${r.symbol}: entry ${r.entry_price}, exit ${r.exit_price ?? "unknown"}`, freshness: "unknown" as const, confidence: null },
                                { source: "stock_prices", as_of: r.quote_date, fetched_at: now, claim: `${r.symbol}: close ${r.current_price ?? "unknown"}`, freshness: "unknown" as const, confidence: null },
                            ]),
                        });
                    }
                } else {
                    const targetSymbol = symbols.length > 0 ? symbols.join(", ") : "";
                    const noRecMsg = isGated && symbols.length > 0
                        ? `لا توجد توصيات مؤرشفة متاحة لسهم (${targetSymbol}) في المنصة، أو قد تكون التوصيات الحديثة محجوبة وتتطلب ترقية Pro.`
                        : (targetSymbol
                            ? `لا توجد توصيات مسجلة لسهم (${targetSymbol}) في المنصة حالياً.`
                            : (recFilter === "open"
                                ? "لا توجد توصيات مفتوحة حالياً في النظام."
                                : recFilter === "this_week"
                                    ? "لم تصدر توصيات خلال هذا الأسبوع حتى الآن."
                                    : recFilter === "last_week"
                                        ? "لم يتم العثور على توصيات مسجلة للأسبوع الماضي."
                                        : "لا توجد توصيات مسجلة في المنصة حالياً."));
                    results.push({
                        tool: "get_recommendations",
                        source: "scan_results",
                        data_time: now,
                        symbols,
                        data_type: "historical",
                        data: [],
                        error: noRecMsg,
                        availability: "empty",
                        recommendation_collection: page.collection,
                    });
                    textParts.push(`[توصيات المنصة]: ${noRecMsg}`);
                }
            }
        } catch (e) {
            console.warn("Error fetching recommendations:", e);
            const error = "تعذر جلب التوصيات من المصدر حالياً؛ لا يمكن تأكيد عددها أو أدائها.";
            results.push({ tool: "get_recommendations", source: "scan_results", data_time: now, symbols, data_type: "historical", data: [], error, availability: "failed",
                recommendation_collection: { matched_total: null, fetched_count: 0, returned_count: 0, excluded_count: 0, complete: false, capped: false, fetch_failed: true } });
            textParts.push(error);
        }
    }

    
    // ===== SECTOR LIST =====
    if (plan.tools.includes("get_sector_list")) {
        try {
            const { data: fundamentalsRows } = await supabase
                .from("stock_fundamentals")
                .select("data")
                .limit(1000);

            const sectorCounts = new Map<string, number>();
            const SECTOR_ARABIC_MAP: Record<string, string> = {
                "Health Technology": "أدوية وتكنولوجيا صحية",
                "Health Services": "رعاية صحية وخدمات طبية",
                "Producer Manufacturing": "تصنيع وإنتاج تصنيعي",
                "Finance": "بنوك وخدمات مالية",
                "Distribution Services": "خدمات التوزيع واللوجستيات",
                "Consumer Non-Durables": "أغذية ومستهلكات غير معمرة",
                "Process Industries": "صناعات تحويلية ومعالجة",
                "Energy Minerals": "بترول وطاقة",
                "Retail Trade": "تجارة التجزئة",
                "Non-Energy Minerals": "مواد بناء وتعدين",
                "Transportation": "نقل وشحن",
                "Utilities": "مرافق عامة",
                "Technology Services": "اتصالات وتكنولوجيا المعلومات",
                "Consumer Services": "سياحة وخدمات استهلاكية",
                "Commercial Services": "خدمات تجارية ومقاولات",
                "Industrial Services": "خدمات صناعية",
                "Communications": "اتصالات والإعلام",
                "Consumer Durables": "عقارات وسلع معمرة",
                "Electronic Technology": "إلكترونيات وتكنولوجيا"
            };

            (fundamentalsRows || []).forEach((row: any) => {
                let sector = "";
                if (row.data && typeof row.data === "object") {
                    sector = row.data.sector || row.data.Sector || row.data.industry || row.data.Industry || "";
                } else if (typeof row.data === "string") {
                    try {
                        const parsed = JSON.parse(row.data);
                        sector = parsed.sector || parsed.Sector || parsed.industry || parsed.Industry || "";
                    } catch {}
                }
                if (sector) {
                    const arabicName = SECTOR_ARABIC_MAP[sector] || sector;
                    sectorCounts.set(arabicName, (sectorCounts.get(arabicName) || 0) + 1);
                }
            });

            const sectors = Array.from(sectorCounts.entries())
                .map(([sector, stock_count]) => ({ sector, stock_count }))
                .sort((a, b) => b.stock_count - a.stock_count);

            results.push({
                tool: "get_sector_list",
                source: "stock_fundamentals",
                data_time: now,
                symbols: [],
                data_type: "live",
                data: { sectors }
            });
        } catch (e) {
            console.warn("Error fetching sector list:", e);
        }
    }

    // ===== SECTOR LIQUIDITY SCAN =====
    if (plan.tools.includes("get_sector_liquidity")) {
        try {
            const [{ data: fundamentalsRows }, { data: technicalRows }] = await Promise.all([
                supabase.from("stock_fundamentals").select("symbol, data").eq("exchange", "EGX").limit(1000),
                (() => {
                    let query = supabase
                        .from("stock_technical_indicators")
                        .select("symbol, close, volume, vol_sma20, date")
                        .eq("exchange", "EGX")
                        .order("date", { ascending: false })
                        .limit(2000);
                    if (requestedDate) query = query.eq("date", requestedDate);
                    return query;
                })()
            ]);

            const parseFundamentalData = (value: unknown): Record<string, any> => {
                if (value && typeof value === "object") return value as Record<string, any>;
                if (typeof value === "string") {
                    try { return JSON.parse(value); } catch { return {}; }
                }
                return {};
            };
            const sectorTerms: Record<string, string[]> = {
                "بنوك": ["bank", "banking"],
                "ادويه": ["pharma", "pharmaceutical", "drug", "health technology", "health services"],
                "عقارات": ["real estate", "realestate", "homebuilding", "housing"],
                "اغذيه": ["food", "beverage", "consumer non-durables"],
                "بترول": ["oil", "gas", "petroleum", "energy"],
                "اتصالات": ["telecom", "telecommunications", "communications", "technology services"]
            };
            const rawSector = plan.entities.sector ? normalizeArabic(plan.entities.sector).replace(/^ال/, "") : "";
            const isGeneralMarketQuery = !rawSector || /سوق|كل|قطاعات|كامل|شامل|عام/i.test(rawSector);
            const requestedSector = isGeneralMarketQuery ? "" : rawSector;
            const requestedTerms = requestedSector ? (sectorTerms[requestedSector] || [requestedSector]) : [];
            const fundamentalsBySymbol = new Map<string, Record<string, any>>();
            (fundamentalsRows || []).forEach((row: any) => fundamentalsBySymbol.set(String(row.symbol).toUpperCase(), parseFundamentalData(row.data)));
            const dataDate = requestedDate || (technicalRows || [])[0]?.date || now.slice(0, 10);
            const aggregates = new Map<string, { traded_value: number; stock_count: number; volume_ratio_sum: number; volume_ratio_count: number }>();

            (technicalRows || []).filter((row: any) => row.date === dataDate).forEach((row: any) => {
                const fundamental = fundamentalsBySymbol.get(String(row.symbol).toUpperCase()) || {};
                const sector = String(fundamental.sector || fundamental.Sector || fundamental.industry || fundamental.Industry || "غير مصنف");
                const classification = normalizeArabic(`${sector} ${fundamental.industry || fundamental.Industry || ""}`);
                if (isExcludedSector(classification)) return;
                if (requestedTerms.length && !requestedTerms.some(term => classification.includes(normalizeArabic(term)))) return;
                const close = Number(row.close);
                const volume = Number(row.volume);
                if (!Number.isFinite(close) || !Number.isFinite(volume)) return;
                const aggregate = aggregates.get(sector) || { traded_value: 0, stock_count: 0, volume_ratio_sum: 0, volume_ratio_count: 0 };
                aggregate.traded_value += close * volume;
                aggregate.stock_count += 1;
                const volumeAverage = Number(row.vol_sma20);
                if (volumeAverage > 0) {
                    aggregate.volume_ratio_sum += volume / volumeAverage;
                    aggregate.volume_ratio_count += 1;
                }
                aggregates.set(sector, aggregate);
            });

            const sectors = Array.from(aggregates.entries())
                .map(([sector, aggregate]) => ({
                    sector,
                    traded_value: aggregate.traded_value,
                    stock_count: aggregate.stock_count,
                    average_volume_ratio: aggregate.volume_ratio_count ? aggregate.volume_ratio_sum / aggregate.volume_ratio_count : null
                }))
                .filter(sector => {
                    const requestedSectors = plan.entities.requested_sectors || [];
                    return requestedSectors.length === 0 || requestedSectors.some(requested => classificationMatchesSector(sector.sector, requested));
                })
                .sort((left, right) => right.traded_value - left.traded_value);
            results.push({
                tool: "get_sector_liquidity",
                source: "stock_fundamentals+stock_technical_indicators",
                data_time: dataDate,
                symbols: [],
                data_type: requestedDate ? "historical" : "live",
                data: { sectors, requested_sector: plan.entities.sector || null, requested_sectors: plan.entities.requested_sectors || [], excluded_sectors: plan.entities.excluded_sectors || [] }
            });
        } catch (e) {
            console.warn("Error fetching sector liquidity:", e);
            results.push({ tool: "get_sector_liquidity", source: "error", data_time: now, symbols: [], data_type: requestedDate ? "historical" : "live", data: { sectors: [] }, error: "sector_liquidity_failed" });
        }
    }

    // ===== STOCK LEVELS =====
    if ((plan.tools.includes("get_stock_levels") || plan.tools.includes("get_stock")) && symbols.length > 0) {
        const levelResults = await Promise.all(symbols.map(async symbol => {
            const requested = symbol.toUpperCase();
            let query = supabase.from("stock_prices").select("symbol, date, close, high, low").ilike("symbol", requested).order("date", { ascending: false }).limit(60);
            if (requestedDate) query = query.lte("date", requestedDate);
            const { data: prices } = await query;
            const rows = (prices || []).filter((row: any) => Number.isFinite(Number(row.close)));
            if (!rows.length) return { tool: "get_stock_levels", source: "empty", data_time: requestedDate || now.slice(0, 10), symbols: [requested], data_type: requestedDate ? "historical" : "live", data: { symbol: requested } } as ToolResult;
            const latest = rows[0];
            const close = Number(latest.close);

            // Practical levels: pick the NEAREST meaningful level to the price from a
            // recent window (20 sessions) and a long window (60 sessions). Using the raw
            // 60-session min/max produced absurd levels for trending stocks (e.g. support
            // 65% below the price after a big rally), which confused users.
            const recentRows = rows.slice(0, 20);
            const recentLows = recentRows.map((row: any) => Number(row.low ?? row.close));
            const recentHighs = recentRows.map((row: any) => Number(row.high ?? row.close));
            const longLows = rows.map((row: any) => Number(row.low ?? row.close));
            const longHighs = rows.map((row: any) => Number(row.high ?? row.close));
            const longSupport = Math.min(...longLows);
            const longResistance = Math.max(...longHighs);

            const pickSupport = (candidates: number[]): number => {
                const valid = candidates.filter((v) => Number.isFinite(v) && v > 0);
                if (!valid.length) return 0;
                const below = valid.filter((v) => v <= close);
                return below.length ? Math.max(...below) : Math.max(...valid);
            };
            const pickResistance = (candidates: number[]): number => {
                const valid = candidates.filter((v) => Number.isFinite(v) && v > 0);
                if (!valid.length) return 0;
                const above = valid.filter((v) => v >= close);
                return above.length ? Math.min(...above) : Math.max(...valid);
            };

            const support = pickSupport([Math.min(...recentLows), longSupport]);
            const resistance = pickResistance([Math.max(...recentHighs), longResistance]);

            const price_vs_support = close >= support ? "فوق الدعم" : "تحت الدعم (كسر الدعم)";
            const price_vs_resistance = close >= resistance ? "فوق المقاومة (اختراق المقاومة)" : "تحت المقاومة";
            // Distance is measured FROM the current price (how far the level is from it),
            // not from the level itself — the old formula inflated the figure and misled users.
            const distance_from_support_pct = support > 0 ? Number((((close - support) / close) * 100).toFixed(2)) : 0;
            const distance_from_resistance_pct = resistance > 0 ? Number((((resistance - close) / close) * 100).toFixed(2)) : 0;
            const range = resistance - support;
            const position_pct = range > 0 ? Number((((close - support) / range) * 100).toFixed(2)) : 50;

            let trading_zone = "منطقة حيادية للمراقبة (بين الدعم والمقاومة)";
            if (close < support) {
                trading_zone = "تحت مستوى الدعم (تم كسر الدعم فنيّاً)";
            } else if (distance_from_support_pct <= 2.5) {
                trading_zone = "عند منطقة الدعم تماماً";
            } else if (position_pct <= 25) {
                trading_zone = "فوق مستوى الدعم وقريب منه (منطقة دعم فنية)";
            } else if (close > resistance) {
                trading_zone = "فوق مستوى المقاومة (تم اختراق المقاومة صعوداً)";
            } else if (distance_from_resistance_pct <= 2.5) {
                trading_zone = "عند منطقة المقاومة تماماً";
            } else if (position_pct >= 75) {
                trading_zone = "تحت مستوى المقاومة وقريب منها (منطقة مقاومة وجني أرباح مضاربية)";
            }
            if (distance_from_support_pct > 40) {
                trading_zone += ` (تنبيه: أقرب مستوى دعم ${support} لا يزال بعيداً عن السعر الحالي بنحو ${distance_from_support_pct}% — لا يوجد دعم فني قريب عملي)`;
            }
            if (distance_from_resistance_pct > 40) {
                trading_zone += ` (تنبيه: أقرب مستوى مقاومة ${resistance} بعيد عن السعر الحالي بنحو ${distance_from_resistance_pct}%)`;
            }

            return {
                tool: "get_stock_levels",
                source: "stock_prices",
                data_time: latest.date,
                symbols: [requested],
                data_type: requestedDate ? "historical" : "live",
                data: {
                    symbol: requested,
                    close,
                    support,
                    resistance,
                    long_term_support: longSupport,
                    long_term_resistance: longResistance,
                    lookback_sessions: rows.length,
                    price_vs_support,
                    price_vs_resistance,
                    distance_from_support_pct,
                    distance_from_resistance_pct,
                    position_pct,
                    trading_zone
                }
            } as ToolResult;
        }));
        results.push(...levelResults);
    }

    if (plan.tools.includes("get_sector")) {
        try {
            const targetSector = plan.entities.sector || "";

            if (targetSector) {
                const { data: fundamentalsRows } = await supabase
                    .from("stock_fundamentals")
                    .select("symbol, data")
                    .eq("exchange", "EGX")
                    .limit(1000);

                const SECTOR_TERMS: Record<string, string[]> = {
                    "اسمده": ["chemicals: agricultural", "fertilizer", "fertiliser", "اسمده", "سماد"],
                    "ادويه": ["pharmaceutical", "pharma", "drug", "health technology", "health services", "أدوية", "صيدلة", "رعاية صحية"],
                    "عقارات": ["real estate", "realestate", "عقارات", "عقاري", "homebuilding"],
                    "اغذيه": ["food", "beverage", "أغذية", "غذائية", "consumer non-durables", "agricultural"],
                    "استصلاح اراضي": ["reclamation", "land", "agriculture", "agricultural", "farming", "crop", "استصلاح", "اراضي", "زراعة", "زراعي"],
                    "استصلاح": ["reclamation", "land", "agriculture", "agricultural", "farming", "crop", "استصلاح", "اراضي", "زراعة", "زراعي"],
                    "اراضي": ["reclamation", "land", "agriculture", "agricultural", "farming", "crop", "استصلاح", "اراضي", "زراعة", "زراعي"],
                    "زراعة": ["reclamation", "land", "agriculture", "agricultural", "farming", "crop", "استصلاح", "اراضي", "زراعة", "زراعي"],
                    "بترول": ["oil", "gas", "petroleum", "energy", "بترول", "طاقة"],
                };

                const normalizedTargetSector = normalizeArabic(targetSector);
                let cleanedTargetSector = normalizedTargetSector;
                if (cleanedTargetSector.startsWith("ال")) {
                    cleanedTargetSector = cleanedTargetSector.substring(2);
                }

                const parseFundamentalData = (value: unknown): Record<string, any> => {
                    if (value && typeof value === "object") return value as Record<string, any>;
                    if (typeof value === "string") {
                        try { return JSON.parse(value); } catch { return {}; }
                    }
                    return {};
                };

                const sectorStocks = (fundamentalsRows || []).flatMap((row: any) => {
                    const data = parseFundamentalData(row.data);
                    const sector = String(data.sector || data.Sector || "");
                    const industry = String(data.industry || data.Industry || "");
                    const name = String(data.name || data.Name || row.symbol);
                    const classification = `${sector} ${industry}`.toLowerCase();
                    const industryClassification = industry.toLowerCase();
                    const isBank = /\bbank(s|ing)?\b/.test(industryClassification)
                        && !/investment banks?\/?brokers?/.test(industryClassification);
                    const matchesRequestedSector = cleanedTargetSector === "بنوك"
                        ? isBank
                        : (SECTOR_TERMS[cleanedTargetSector] || [targetSector.toLowerCase(), normalizedTargetSector, cleanedTargetSector])
                            .some((term) => classification.includes(term.toLowerCase()));

                    return matchesRequestedSector && !isExcludedSector(`${sector} ${industry} ${name}`)
                        ? [{ symbol: row.symbol, name, sector: sector || industry }]
                        : [];
                }).slice(0, 100);

                if (sectorStocks && sectorStocks.length > 0) {
                    const sectorSymbols = sectorStocks.map((s: any) => s.symbol);
                    let sectorTechQuery = supabase
                        .from("stock_technical_indicators")
                            .select("symbol, close, change_pct, volume, vol_sma20, rsi_14, macd, macd_signal, date, king_ai_score, egx_ai_score")
                        .eq("exchange", "EGX")
                        .in("symbol", sectorSymbols)
                        .order("date", { ascending: false })
                        .limit(500);
                    if (requestedDate) sectorTechQuery = sectorTechQuery.eq("date", requestedDate);
                    const { data: latestTechs } = await sectorTechQuery;

                    if (latestTechs && latestTechs.length > 0) {
                        const maxDate = requestedDate || latestTechs[0].date;
                        const todayTechs = latestTechs.filter((r: any) => r.date === maxDate);
                        const techMap = new Map(todayTechs.map((t: any) => [t.symbol.toUpperCase(), t]));

                        const stocksWithTech = sectorStocks
                            .map((s: any) => ({
                                ...s,
                                tech: techMap.get(s.symbol.toUpperCase())
                            }))
                            .filter((s: any) => s.tech)
                            .sort((a: any, b: any) => Math.abs(Number(b.tech.change_pct || 0)) - Math.abs(Number(a.tech.change_pct || 0)))
                            .slice(0, 15);

                        const gainers = stocksWithTech
                            .filter((s: any) => s.tech && Number(s.tech.change_pct || 0) > 0)
                            .sort((a: any, b: any) => Number(b.tech.change_pct || 0) - Number(a.tech.change_pct || 0))
                            .slice(0, 10);

                        const losers = stocksWithTech
                            .filter((s: any) => s.tech && Number(s.tech.change_pct || 0) < 0)
                            .sort((a: any, b: any) => Number(a.tech.change_pct || 0) - Number(b.tech.change_pct || 0))
                            .slice(0, 10);

                        textParts.push(`\n [تحليل قطاع ${targetSector} - ${sectorStocks.length} سهم]:\n`);

                        if (gainers.length > 0) {
                            textParts.push(`أعلى ارتفاعاً في القطاع:`);
                            gainers.forEach((s: any) => {
                                const ch = Number(s.tech.change_pct).toFixed(2);
                                const vRatio = (Number(s.tech.volume || 0) / Number(s.tech.vol_sma20 || 1)).toFixed(2);
                                textParts.push(`• سهم ${s.symbol} (${s.name}): التغير = +${ch}%, RSI = ${s.tech.rsi_14 ?? "N/A"}, نسبة السيولة = ${vRatio}x`);
                            });
                        }
                        if (losers.length > 0) {
                            textParts.push(`\nأعلى انخفاضاً في القطاع:`);
                            losers.forEach((s: any) => {
                                const ch = Number(s.tech.change_pct).toFixed(2);
                                const vRatio = (Number(s.tech.volume || 0) / Number(s.tech.vol_sma20 || 1)).toFixed(2);
                                textParts.push(`• سهم ${s.symbol} (${s.name}): التغير = ${ch}%, RSI = ${s.tech.rsi_14 ?? "N/A"}, نسبة السيولة = ${vRatio}x`);
                            });
                        }

                        results.push({
                            tool: "get_sector",
                            source: "database",
                            data_time: maxDate,
                            symbols: stocksWithTech.map((stock: any) => stock.symbol),
                            data_type: "live",
                            data: { sector: targetSector, stocks: stocksWithTech, gainers, losers }
                        });
                    }
                }
            }
        } catch (e) {
            console.warn("Error fetching sector data:", e);
        }
    }

    // ===== COMPARISON =====
    if (plan.tools.includes("get_comparison") || plan.intent === "comparison") {
        try {
            // Support comparison of 2 to 6 symbols from the DB (not just the first 2)
            const compareSymbols = symbols.length >= 2 ? symbols.slice(0, 6) : [];
            const quotes = compareSymbols.map((symbol: string) => results.find(r => r.tool === "get_stock"
                && !r.error && String(r.data?.symbol).toUpperCase() === symbol.toUpperCase() && Number(r.data?.price) > 0));
            if (compareSymbols.length >= 2 && quotes.every(Boolean)) {
                results.push({ tool: "get_comparison", source: "database", data_time: quotes[0]!.data_time,
                    symbols: compareSymbols, data_type: "historical", data: { comparisons: quotes.map(q => ({
                        symbol: q!.data.symbol, name: q!.data.name, price: q!.data.price,
                        as_of: q!.data_time, source: q!.source, quote_kind: q!.data.is_live_intraday ? "live_intraday" : "daily_close",
                    })) } });
            } else if (compareSymbols.length >= 2) {
                const upperSymbols = compareSymbols.map((s: string) => s.toUpperCase());

                // Fetch technical data for ALL symbols in a single batch query
                let techQuery = supabase
                    .from("stock_technical_indicators")
                    .select("symbol, rsi_14, macd, macd_signal, change_pct, volume, vol_sma20, adx_14, date, king_ai_score, egx_ai_score, sma_50, sma_200, ema_50, ema_200, bb_upper, bb_lower, close")
                    .in("symbol", upperSymbols)
                    .order("date", { ascending: false });
                if (requestedDate) techQuery = techQuery.eq("date", requestedDate);
                const { data: allTechRows } = await techQuery;

                // Fetch price data for ALL symbols in one query
                let priceQuery = supabase
                    .from("stock_prices")
                    .select("symbol, close, volume, date")
                    .in("symbol", upperSymbols)
                    .order("date", { ascending: false });
                if (requestedDate) priceQuery = priceQuery.eq("date", requestedDate);
                const { data: allPriceRows } = await priceQuery;

                // Fetch stock info + fundamentals
                const [stocksData, fundamentalsData] = await Promise.all([
                    supabase.from("stocks").select("symbol, name").in("symbol", upperSymbols),
                    supabase.from("stock_fundamentals").select("symbol, data").in("symbol", upperSymbols)
                ]);

                // Build per-symbol maps — keep latest row only
                const techMap = new Map<string, any>();
                (allTechRows || []).forEach((row: any) => {
                    const sym = row.symbol?.toUpperCase();
                    if (sym && !techMap.has(sym)) techMap.set(sym, row);  // first = latest (already ordered desc)
                });

                const priceMap = new Map<string, any>();
                (allPriceRows || []).forEach((row: any) => {
                    const sym = row.symbol?.toUpperCase();
                    if (sym && !priceMap.has(sym)) priceMap.set(sym, row);
                });

                const sMap = new Map<string, any>();
                (stocksData.data || []).forEach((s: any) => { if (s?.symbol) sMap.set(s.symbol.toUpperCase(), s); });

                const sectorMap = new Map<string, string>();
                (fundamentalsData.data || []).forEach((row: any) => {
                    if (row?.symbol) {
                        let sectorStr = "N/A";
                        try {
                            const parsed = typeof row.data === "object" ? row.data : JSON.parse(row.data);
                            sectorStr = parsed.sector || parsed.Sector || parsed.industry || parsed.Industry || "N/A";
                        } catch {}
                        sectorMap.set(row.symbol.toUpperCase(), sectorStr);
                    }
                });

                // Only produce comparison if at least 2 symbols have DB data
                const symbolsWithData = compareSymbols.filter((s: string) => techMap.has(s.toUpperCase()) || priceMap.has(s.toUpperCase()));
                if (symbolsWithData.length >= 2) {
                    // Build comparison table header
                    const colHeader = compareSymbols.map((s: string) => `${s} (${sMap.get(s.toUpperCase())?.name || s})`).join(" | ");
                    textParts.push(`\n [مقارنة بين ${compareSymbols.join(" و ")}]:\n`);
                    textParts.push(`| المؤشر | ${colHeader} |`);
                    textParts.push(`| :--- |${compareSymbols.map(() => " :--- |").join("")}`);

                    const row = (label: string, vals: string[]) => `| ${label} | ${vals.join(" | ")} |`;

                    textParts.push(row("السعر اللحظي", compareSymbols.map((s: string) => {
                        const p = priceMap.get(s.toUpperCase());
                        const t = techMap.get(s.toUpperCase());
                        const price = p?.close ?? t?.close ?? null;
                        return price != null ? `${Number(price).toFixed(2)} ج.م` : "N/A";
                    })));

                    textParts.push(row("التغير اليومي", compareSymbols.map((s: string) => {
                        const t = techMap.get(s.toUpperCase());
                        if (!t?.change_pct) return "N/A";
                        const n = Number(t.change_pct);
                        return `${n >= 0 ? "+" : ""}${n.toFixed(2)}%`;
                    })));

                    textParts.push(row("نسبة السيولة", compareSymbols.map((s: string) => {
                        const t = techMap.get(s.toUpperCase());
                        if (!t?.vol_sma20 || !t?.volume) return "N/A";
                        return `${(Number(t.volume) / Number(t.vol_sma20)).toFixed(2)}x`;
                    })));

                    textParts.push(row("RSI (14)", compareSymbols.map((s: string) => {
                        const t = techMap.get(s.toUpperCase());
                        return t?.rsi_14 != null ? Number(t.rsi_14).toFixed(2) : "N/A";
                    })));

                    textParts.push(row("MACD", compareSymbols.map((s: string) => {
                        const t = techMap.get(s.toUpperCase());
                        return t?.macd != null ? Number(t.macd).toFixed(4) : "N/A";
                    })));

                    textParts.push(row("خط الإشارة (MACD)", compareSymbols.map((s: string) => {
                        const t = techMap.get(s.toUpperCase());
                        return t?.macd_signal != null ? Number(t.macd_signal).toFixed(4) : "N/A";
                    })));

                    textParts.push(row("تقييم KING AI", compareSymbols.map((s: string) => {
                        const t = techMap.get(s.toUpperCase());
                        return t?.king_ai_score != null ? `${(Number(t.king_ai_score) * 100).toFixed(1)}%` : "N/A";
                    })));

                    textParts.push(row("تقييم EGX AI", compareSymbols.map((s: string) => {
                        const t = techMap.get(s.toUpperCase());
                        return t?.egx_ai_score != null ? `${(Number(t.egx_ai_score) * 100).toFixed(1)}%` : "N/A";
                    })));

                    textParts.push(row("القطاع", compareSymbols.map((s: string) => sectorMap.get(s.toUpperCase()) || "N/A")));

                    // Build data payload for each symbol
                    const symbolData: Record<string, any> = {};
                    const comparisonsList: any[] = [];
                    compareSymbols.forEach((s: string) => {
                        const key = s.toUpperCase();
                        const pRow = priceMap.get(key) || null;
                        const tRow = techMap.get(key) || null;
                        const sInfo = { ...(sMap.get(key) || { symbol: s }), sector: sectorMap.get(key) || "N/A" };
                        symbolData[key] = {
                            price: pRow,
                            tech: tRow,
                            info: sInfo
                        };
                        const rawPrice = pRow?.close ?? tRow?.close ?? null;
                        const priceNum = rawPrice != null && Number(rawPrice) > 0 ? Number(rawPrice) : null;
                        const vRatio = tRow?.vol_ratio != null
                            ? Number(String(tRow.vol_ratio).replace(/x/gi, ""))
                            : (tRow?.volume != null && tRow?.vol_sma20 != null && Number(tRow.vol_sma20) > 0
                                ? Number((Number(tRow.volume) / Number(tRow.vol_sma20)).toFixed(2))
                                : null);

                        comparisonsList.push({
                            symbol: key,
                            name: sInfo.name || key,
                            price: priceNum,
                            change_pct: tRow?.change_pct != null ? Number(tRow.change_pct) : null,
                            rsi_14: tRow?.rsi_14 != null ? Number(tRow.rsi_14) : null,
                            macd: tRow?.macd != null ? Number(tRow.macd) : null,
                            macd_signal: tRow?.macd_signal != null ? Number(tRow.macd_signal) : null,
                            vol_ratio: vRatio,
                            support: tRow?.support ?? null,
                            resistance: tRow?.resistance ?? null,
                        });
                    });

                    const sym1Key = compareSymbols[0]?.toUpperCase();
                    const sym2Key = compareSymbols[1]?.toUpperCase();

                    const comparisonPayload = {
                        ...symbolData,
                        sym1: sym1Key ? symbolData[sym1Key] : null,
                        sym2: sym2Key ? symbolData[sym2Key] : null,
                        comparisons: comparisonsList
                    };

                    // Determine the data date
                    const dataDate = requestedDate
                        || compareSymbols.map((s: string) => techMap.get(s.toUpperCase())?.date).find(Boolean)
                        || compareSymbols.map((s: string) => priceMap.get(s.toUpperCase())?.date).find(Boolean)
                        || now;

                    results.push({
                        tool: "get_comparison",
                        source: "database",
                        data_time: dataDate,
                        symbols: compareSymbols,
                        symbol_count: compareSymbols.length,
                        data_type: requestedDate ? "historical" : "live",
                        data: comparisonPayload
                    });
                }
            }
        } catch (e) {
            console.warn("Error fetching comparison data:", e);
        }
    }

    // 1. Process Egyptian Mutual Funds: If user or portfolio image includes a fund (e.g. BMM, AZGD, AZST), provide accurate fund context
    const fundSymbols = symbols.filter(s => !!EGYPTIAN_MUTUAL_FUNDS[s.toUpperCase()]);
    for (const fundSym of fundSymbols) {
        const fund = EGYPTIAN_MUTUAL_FUNDS[fundSym.toUpperCase()];
        results.push({
            tool: "get_fund_info",
            source: "funds",
            data_time: now,
            symbols: [fundSym],
            data_type: "live",
            data: fund
        });
        textParts.push(`\n [معلومات الصندوق ${fund.nameAr}]: هذا ${fund.type}. الصناديق ووثائق الاستثمار لا يتم تداولها بالشموع اليومية أو مؤشرات RSI والدعم والمقاومة مثل الأسهم العادية، وإنما تمثل جانباً من المحفظة مخصصاً للسيولة النقدية أو التحوط أو الادخار بعائد دوري.`);
    }

    // 2. Symbol-level database failure fallback: only for genuine unlisted equity stocks
    const untrackedSymbols = symbols.filter(symbol => {
        if (EGYPTIAN_MUTUAL_FUNDS[symbol.toUpperCase()]) return false;
        if (NON_EQUITY_SYMBOLS.has(symbol.toUpperCase())) return false;
        const symbolResults = results.filter(res => res.symbols && res.symbols.map(s => s.toUpperCase()).includes(symbol.toUpperCase()));
        return symbolResults.length === 0 || symbolResults.every(res => res.source === "empty" || res.source === "error");
    });

    if (untrackedSymbols.length > 0 && !plan.tools.includes("search_web")) {
        try {
            // Resolve company names if possible, otherwise use the tickers
            const { data: nameRows } = await supabase.from("stocks").select("symbol, name").in("symbol", untrackedSymbols);
            const nameMap = new Map((nameRows || []).map((r: any) => [String(r.symbol).toUpperCase(), r.name]));
            const names = untrackedSymbols.map(s => nameMap.get(String(s).toUpperCase()) || s);
            
            const webQuery = `أخبار سهم ${names.join(" ")} البورصة المصرية`;
            const webResults = await searchWeb(webQuery, 6);
            
            results.push({ 
                tool: "search_web", 
                source: "web", 
                data_time: now, 
                symbols: untrackedSymbols, 
                data_type: "live", 
                data: { query: webQuery, results: webResults } 
            });
            if (webResults.length > 0) {
                textParts.push(`\n [نتائج بحث الإنترنت البديلة للرموز غير المدرجة "${webQuery}"]: ${webResults.length} نتيجة موثقة بمصادرها.`);
            }
        } catch (e) {
            console.warn("Error running automatic fallback web search:", e);
        }
    }

    return finalize(textParts.join("\n"));
}

// ===== Arabic text parsing helpers for portfolio management =====

/** Parse "200 سهم" / "200 سهمين" / "كمية 500" / "لـ 300" → quantity. */
function parseQuantityFromArabicText(text: string): number | null {
    const v = text.replace(/[٠-٩]/g, d => String("٠١٢٣٤٥٦٧٨٩".indexOf(d)));
    const patterns = [
        /(\d[\d,]*)\s*(?:سهم|سهمين|حصه|حصص|share|share?s)/i,
        /(?:كميه|كمية)\s*[:=]?\s*(\d[\d,]*)/i,
        /(?:عدد)\s*[:=]?\s*(\d[\d,]*)/i,
        /(?:الى|إلى|ل|لـ)\s*(\d[\d,]*)\s*(?:سهم)?\s*$/i,
        // "سهم AMER 200" — number after the symbol and before a price keyword
        /(?:سهم|حصه|حصص)\s*[A-Z]{2,10}\s+(\d[\d,]*)\s*(?:بسعر|سعر|بـ|ب|جنيه|ج\.م|egp|$)/i,
        // bare "ضيف AMER 200" — symbol then number followed by optional price marker
        /(?:ضيف|اضيف|هضيف|اضفت|اشتريت)\s+(?:\S+\s+)?[A-Z]{2,10}\s+(\d[\d,]*)\s*(?:بسعر|سعر|بـ|ب|جنيه|ج\.م|egp|$)/i,
        // Multiline/natural phrasing: "ضيف في محفظتي سهم AMER 200 بسعر 45.65".
        /(?:ضيف|اضيف|هضيف|اضفت|اشتريت)[\s\S]*?\b[A-Z]{2,10}\b\s+(\d[\d,]*)\s*(?=بسعر|سعر|بـ|ب|جنيه|ج\.م|egp|$)/i,
    ];
    for (const p of patterns) {
        const m = v.match(p);
        if (m) {
            const n = parseInt(m[1].replace(/,/g, ""), 10);
            if (Number.isFinite(n)) return n;
        }
    }
    return null;
}

/** Parse money amounts: "بـ 15.5 جنيه" / "بسعر 20" / "50 ألف" / "1.5 مليون" / "20k". */
function parseMoneyFromArabicText(text: string): number | null {
    const v = text.replace(/[٠-٩]/g, d => String("٠١٢٣٤٥٦٧٨٩".indexOf(d)));
    const toNum = (raw: string, scale: number): number | null => {
        const n = parseFloat(raw.replace(/,/g, ""));
        return Number.isFinite(n) ? n * scale : null;
    };
    // مليون
    let m = v.match(/(\d[\d,.]*)\s*(?:مليون|مليونه)/i);
    if (m) { const n = toNum(m[1], 1_000_000); if (n !== null) return n; }
    // ألف / ك / k
    m = v.match(/(\d[\d,.]*)\s*(?:الف|ألف|الفين|k\b)/i);
    if (m) { const n = toNum(m[1], 1_000); if (n !== null) return n; }
    // Explicit currency/price wording ("بمتوسط" — the bot's own ask example
    // uses "بمتوسط 45.65", so the user's reply must parse).
    m = v.match(/(?:بسعر|سعر|بـ|ب|بمبلغ|بمتوسط|متوسط|قيمه|قيمة)\s*(\d[\d,.]*)\s*(?:جنيه|ج\.?م|egp)?/i);
    if (m) { const n = toNum(m[1], 1); if (n !== null && n > 0) return n; }
    // Plain number followed by currency
    m = v.match(/(\d[\d,.]*)\s*(?:جنيه|ج\.?م|egp)/i);
    if (m) { const n = toNum(m[1], 1); if (n !== null) return n; }
    return null;
}

/**
 * Parse the amount in a cash operation. Unlike parseMoneyFromArabicText this
 * also catches plain figures near cash keywords ("زود السيولة 5000",
 * "حط 100 الف في الكاش", "سيولتي دلوقتي 250000").
 */
function parseCashAmountFromArabicText(text: string): number | null {
    const v = text.replace(/[٠-٩]/g, d => String("٠١٢٣٤٥٦٧٨٩".indexOf(d)));
    const matches: Array<{ value: number; index: number }> = [];
    const numberPattern = /(\d[\d,.]*)\s*(الف|ألف|الاف|آلاف|مليون|مليونه|k|kilo)?/gi;
    let m: RegExpExecArray | null;
    while ((m = numberPattern.exec(v)) !== null) {
        const raw = m[1].replace(/,/g, "");
        let value = parseFloat(raw);
        if (!Number.isFinite(value)) continue;
        const unit = (m[2] || "").toLowerCase();
        if (/الف|ألف|الاف|آلاف|k|kilo/.test(unit)) value *= 1000;
        else if (/مليون|مليونه/.test(unit)) value *= 1_000_000;
        if (value <= 0) continue;
        matches.push({ value, index: m.index });
    }
    if (matches.length === 0) return null;

    // Prefer a number that sits on the right of an add/deposit verb or a cash
    // keyword, then fall back to the last numeric figure in the sentence.
    const verbZone = /(ضيف|اضيف|هضيف|زود|زد|حط|حطي?ت|اودع|ودع|ادخل|اضفت|زودت|حطيت|السيول|سيولتي|سيوله|سيولة|فلوس|كاش|الكاش|عندي|معايا)/i;
    const verbIndex = v.search(verbZone);
    let best = matches[matches.length - 1];
    if (verbIndex >= 0) {
        const afterVerb = matches.filter(x => x.index >= verbIndex - 2);
        if (afterVerb.length > 0) best = afterVerb[0];
    }
    return Math.round(best.value);
}
function parseSymbolFromArabicText(text: string): string | null {
    // "سهم COMI" / "من EAST" / "symbol: HRHO"
    const m = text.match(/(?:سهم|من|في|بتاع|symbol)\s*[:\s]?\s*([A-Za-z]{2,10})\b/i);
    if (m) return m[1].toUpperCase();
    // Bare Latin ticker (2-10 letters) not part of a longer word
    const bare = text.match(/\b([A-Za-z]{2,10})\b/);
    if (bare) return bare[1].toUpperCase();
    return null;
}

function formatSnapshotFacts(facts: any): string {
    if (!facts || typeof facts !== "object") return "";
    const lines: string[] = [];
    for (const [key, value] of Object.entries(facts)) {
        lines.push(`• ${key}: ${value}`);
    }
    return lines.join("\n");
}
