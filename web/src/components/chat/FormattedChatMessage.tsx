"use client";

import React, { useEffect, useRef, useState } from "react";
import { parseMarkdownTable, exportTableToExcel } from "@/lib/excelExport";
import { FileSpreadsheet, Download, Check, Sparkles, Copy, Share2, Clock, Zap, Briefcase, Loader2, Crown, Lock, AlertCircle, Volume2, VolumeX, FileText, Star, Send } from "lucide-react";
import { toast } from "sonner";
import StockCard, { StockData } from "./StockCard";
import { providerQuoteForChart, quoteForStock, quoteTableTitle } from "@/lib/ai/stock-quote-presentation";
import StockLogo from "@/components/StockLogo";
import { hfAuthFetch, resolveHfAssetUrl } from "@/lib/hf-browser-client";
import {
    ChatVisualsPayload,
    ComparisonMirrorCard,
    ConceptDiagramCard,
    ConceptDiagramKey,
    detectConceptDiagrams,
    DisclosuresTimelineCard,
    FairValueGaugeCard,
    MarketBreadthAccumulationCard,
    MiniPriceChartSvg,
    PortfolioVisualCard,
    PriceTrapsRadarCard,
    QuantIntelligenceCard,
    RecommendationsTrackerCard,
    ShariaPurificationCard,
    SmartDcaPlanCard,
    StockChartSeries,
} from "./StockVisuals";
import ScheduleAutomationModal from "./ScheduleAutomationModal";
import type { ChatTable } from "@/contexts/ChatContext";
import { sanitizeUiLabel, stripEnvironmentLeak } from "@/lib/ai/sanitizer";
import { getCanonicalStockName } from "@/lib/ai/stock-names";
import { isShariaCompliant } from "@/lib/shariaStocks";
import { calculateStockCompositeScore } from "@/lib/ai/stock-scoring";

interface FormattedChatMessageProps {
    content: string;
    role: "user" | "assistant" | "system";
    suggestedButtons?: string[];
    onButtonClick?: (text: string) => void;
    showSuggestedButtons?: boolean;
    isStreaming?: boolean;
    tables?: ChatTable[];
    showShareButton?: boolean;
    showVoiceButton?: boolean;
    onShare?: () => void;
    sharing?: boolean;
    latencyMs?: number;
    userQuery?: string;
    sessionId?: string | null;
    enableFeedback?: boolean;
}

interface RawPipeStock {
    symbol: string;
    score: string;
    val1: string;
    val2: string;
    val3: string;
    val4: string;
    val5: string;
    signal: string;
    days: string;
}

type ContentBlock = 
    | { type: "text"; content: string }
    | { type: "table"; headers: string[]; rows: string[][] }
    | { type: "stock_card"; stock: StockData; rawJson: string; tableData?: { headers: string[]; rows: string[][] } }
    | { type: "stock_cards"; stocks: StockData[]; tableData?: { headers: string[]; rows: string[][] } }
    | { type: "raw_pipe_table"; items: RawPipeStock[] };

export const EGX_STOCKS_METADATA: Record<string, { name: string; sector: string; isShariah?: boolean }> = {
    COMI: { name: "البنك التجاري الدولي", sector: "بنوك", isShariah: false },
    TMGH: { name: "مجموعة طلعت مصطفى", sector: "عقارات", isShariah: true },
    EAST: { name: "الشرقية - إيسترن كومباني", sector: "أغذية ومشروبات وتبغ", isShariah: false },
    SEIG: { name: "السعودية المصرية للاستثمار والتمويل", sector: "استثمار وخدمات مالية", isShariah: false },
    HRHO: { name: "إي إف جي القابضة", sector: "خدمات مالية غير مصرفية", isShariah: false },
    SWDY: { name: "السويدي إليكتريك", sector: "صناعي وهندسي", isShariah: true },
    FWRY: { name: "فوري لتكنولوجيا البنوك", sector: "تكنولوجيا مالية", isShariah: true },
    AMOC: { name: "الإسكندرية للزيوت المعدنية", sector: "طاقة وبترول", isShariah: true },
    EKHO: { name: "القابضة المصرية الكويتية", sector: "استثمار وخدمات مالية", isShariah: true },
    ABUK: { name: "أبو قير للأسمدة", sector: "كيماويات وأسمدة", isShariah: true },
    MFPC: { name: "مصر لإنتاج الأسمدة - موبكو", sector: "كيماويات وأسمدة", isShariah: true },
    ETEL: { name: "المصرية للاتصالات", sector: "اتصالات", isShariah: true },
    JUFO: { name: "جهينة للصناعات الغذائية", sector: "أغذية ومشروبات", isShariah: true },
    DOMT: { name: "دومتي للصناعات الغذائية", sector: "أغذية ومشروبات", isShariah: true },
    SKPC: { name: "سيدي كرير للبتروكيماويات", sector: "كيماويات وبتروكيماويات", isShariah: true },
    ISPH: { name: "ابن سينا فارما", sector: "رعاية صحية وأدوية", isShariah: true },
    GBCO: { name: "جي بي كوربوريشن", sector: "سيارات وتجارة", isShariah: true },
    GBAUTO: { name: "جي بي كوربوريشن", sector: "سيارات وتجارة", isShariah: true },
    HELI: { name: "مصر الجديدة للإسكان", sector: "عقارات", isShariah: true },
    PHDC: { name: "بالم هيلز للتعمير", sector: "عقارات", isShariah: true },
    ACGC: { name: "العربية لحليج الأقطان", sector: "غزل ونسيج", isShariah: true },
    EFID: { name: "إيديتا للصناعات الغذائية", sector: "أغذية ومشروبات", isShariah: true },
    EFIH: { name: "إي فاينانس", sector: "تكنولوجيا مالية", isShariah: true },
    CRST: { name: "كريست مارك", sector: "خدمات واستثمار", isShariah: true },
    EDFM: { name: "مطاحن شرق الدلتا", sector: "أغذية ومطاحن", isShariah: true },
    MILS: { name: "مطاحن ومخابز شمال القاهرة", sector: "أغذية ومطاحن", isShariah: true },
    MBEG: { name: "إم بي للهندسة", sector: "صناعي وهندسي", isShariah: true },
    WCDF: { name: "مطاحن ومخابز وسط وغرب الدلتا", sector: "أغذية ومطاحن", isShariah: true },
    LCSW: { name: "ليسيكو مصر", sector: "مواد بناء وسيراميك", isShariah: true },
    ETRS: { name: "المصرية لخدمات النقل - إيجيترانس", sector: "نقل ولوجستيات", isShariah: true },
    BTFH: { name: "بلتون المالية القابضة", sector: "خدمات مالية غير مصرفية", isShariah: false },
    AFMC: { name: "مطاحن الإسكندرية", sector: "أغذية ومطاحن", isShariah: true },
    CIEB: { name: "بنك كريدي أجريكول مصر", sector: "بنوك", isShariah: false },
    ADIB: { name: "مصرف أبوظبي الإسلامي", sector: "بنوك إسلامية", isShariah: true },
    CCAP: { name: "القلعة للاستشارات المالية", sector: "استثمار وخدمات مالية", isShariah: false },
    KORA: { name: "قرة للطاقة", sector: "طاقة وخدمات هندسية", isShariah: true },
    ORAS: { name: "أوراسكوم كونستراكشون", sector: "مقاولات وتشييد", isShariah: true },
    ORHD: { name: "أوراسكوم للتنمية مصر", sector: "عقارات وسياحة", isShariah: true },
    CICH: { name: "سي آي كابيتال القابضة", sector: "خدمات مالية غير مصرفية", isShariah: false },
    VALU: { name: "فاليو", sector: "تكنولوجيا مالية واستهلاكية", isShariah: false },
    POUL: { name: "القاهرة للدواجن", sector: "أغذية ودواجن", isShariah: true },
    ISMA: { name: "الإسماعيلية مصر للدواجن", sector: "أغذية ودواجن", isShariah: true },
    IRON: { name: "الحديد والصلب المصرية", sector: "تعدين وحديد", isShariah: true },
    MBSC: { name: "مصر بني سويف للأسمنت", sector: "مواد بناء وأسمنت", isShariah: true },
    MPCI: { name: "ممفيس للأدوية والصناعات الكيماوية", sector: "رعاية صحية وأدوية", isShariah: true },
    MCQE: { name: "مصر للأسمنت - قنا", sector: "مواد بناء وأسمنت", isShariah: true },
    DEIN: { name: "الدلتا للتأمين", sector: "تأمين وخدمات مالية", isShariah: false },
    CEFM: { name: "مطاحن مصر الوسطى", sector: "أغذية ومطاحن", isShariah: true },
    SCFM: { name: "مطاحن ومخابز جنوب القاهرة والجيزة", sector: "أغذية ومطاحن", isShariah: true },
    PHAR: { name: "المصرية الدولية للأدوية - إيبيكو", sector: "رعاية صحية وأدوية", isShariah: true },
    ODIN: { name: "أودن للاستثمارات المالية", sector: "استثمار وخدمات مالية", isShariah: false },
    TALM: { name: "تعليم لخدمات الإدارة", sector: "خدمات تعليمية", isShariah: true },
    GTWL: { name: "جولدن تكس للأصواف", sector: "غزل ونسيج", isShariah: true },
    MASR: { name: "مدينة مصر للإسكان والتعمير", sector: "عقارات", isShariah: true },
    RREI: { name: "العربية للاستثمار العقاري", sector: "عقارات", isShariah: true },
    MAAL: { name: "مرسيليا المصرية الخليجية للاستثمار", sector: "عقارات وسياحة", isShariah: true },
    EGBE: { name: "البنك المصري الخليجي", sector: "بنوك", isShariah: false },
};

function parseNum(val: string | undefined): number | undefined {
    if (!val) return undefined;
    let str = String(val).trim();
    if (!str || str === "-" || str === "—" || str === "N/A" || str === "null") return undefined;
    // Strip markdown formatting asterisks/backticks first
    str = str.replace(/[\*`]/g, "").trim();
    // CRITICAL: Guard against dates (e.g. 30-10-2026 or 2026-10-30 or 30/10/2026)
    // parseFloat("30-10-2026") evaluates to 30, which falsely becomes 30.00 EGP price!
    if (/^\d{1,4}[-/]\d{1,2}[-/]\d{1,4}/.test(str)) {
        return undefined;
    }
    // Normalize Eastern Arabic numerals:
    str = str.replace(/[٠-٩]/g, d => "٠١٢٣٤٥٦٧٨٩".indexOf(d).toString());
    // Normalize Arabic decimal separator (٫) to .
    str = str.replace(/٫/g, ".");
    // Remove thousand separators (comma followed by 3 digits)
    str = str.replace(/(?<=\d)[,،](?=\d{3}(?:\D|$))/g, "");
    // Normalize remaining Arabic comma decimal separator (،) to . if followed by digits
    str = str.replace(/،(?=\d)/g, ".");
    // Normalize Unicode minus (U+2212) and en-dash (U+2013) to ASCII minus
    str = str.replace(/[−–]/g, "-");
    // Extract only the FIRST valid numeric token (prevents "60/100" -> 60100)
    const match = str.match(/[+-]?\d+(?:\.\d+)?/);
    if (!match) return undefined;
    const n = parseFloat(match[0]);
    return isNaN(n) ? undefined : n;
}

export function tryParseRecommendationsTable(headers: string[], rows: string[][]): StockData[] | null {
    if (!headers || headers.length < 3 || !rows || rows.length === 0) return null;

    const findIdx = (pattern: RegExp, exclude?: RegExp) => {
        for (let i = 0; i < headers.length; i++) {
            if (pattern.test(headers[i])) {
                if (exclude && exclude.test(headers[i])) continue;
                return i;
            }
        }
        return -1;
    };

    const symbolIdx = findIdx(/السهم|الرمز|الكود/i);
    // CRITICAL: entryIdx must NOT match "تاريخ الدخول"
    let entryIdx = findIdx(/سعر الدخول|منطقة الدخول/i);
    if (entryIdx === -1) {
        entryIdx = findIdx(/الدخول/i, /تاريخ/i);
    }
    const currentPriceIdx = findIdx(/السعر الحالي|سعر الإغلاق|الإغلاق/i);
    const target1Idx = findIdx(/المستهدف\s*1?|الهدف\s*1?|تارجت\s*1?|المستهدف الأول/i);
    const target2Idx = findIdx(/المستهدف\s*2|الهدف\s*2|تارجت\s*2|المستهدف الثاني/i);
    const stopLossIdx = findIdx(/وقف الخسارة|الوقف|Stop\s*Loss/i);
    const returnIdx = findIdx(/العائد|التغير|الربح/i);
    const signalTypeIdx = findIdx(/نوع الإشارة|الإشارة|النوع/i);
    const timeframeIdx = findIdx(/الأفق|المدى|الفريم/i);
    const rsiIdx = findIdx(/RSI/i);
    const rvolIdx = findIdx(/الحجم النسبي|السيولة/i);
    const wyckoffIdx = findIdx(/وايكوف|التجميع|مرحلة/i);

    if (symbolIdx === -1 || entryIdx === -1 || (target1Idx === -1 && stopLossIdx === -1)) {
        return null;
    }

    const stocks: StockData[] = [];
    for (const row of rows) {
        if (!row || row.length <= symbolIdx) continue;
        const rawSymbol = row[symbolIdx]?.trim() || "";
        if (!rawSymbol || rawSymbol === "-" || rawSymbol.startsWith("---") || /المؤشر|المستوى/i.test(rawSymbol)) continue;

        const isExplicitShariah = rawSymbol.includes("شرعي") || rawSymbol.includes("EGX33") || rawSymbol.includes("شريعة");
        
        // Clean symbol: strip bold asterisks **CRST** -> CRST, badges, etc.
        const cleanSymbol = rawSymbol
            .replace(/\*/g, "")
            .replace(/[✅🚀⚡🧲]/g, "")
            .replace(/\(شرعي\)|\(شريعة\)|\(.*?\)|شرعي/g, "")
            .trim()
            .toUpperCase();

        const entry = parseNum(row[entryIdx]);
        const currentPrice = currentPriceIdx !== -1 ? parseNum(row[currentPriceIdx]) : undefined;
        const target1 = target1Idx !== -1 ? parseNum(row[target1Idx]) : undefined;
        const target2 = target2Idx !== -1 ? parseNum(row[target2Idx]) : undefined;
        const stopLoss = stopLossIdx !== -1 ? parseNum(row[stopLossIdx]) : undefined;
        
        let changePct: number | undefined;
        if (returnIdx !== -1 && row[returnIdx]) {
            changePct = parseNum(row[returnIdx]);
        }

        const rsiVal = rsiIdx !== -1 ? parseNum(row[rsiIdx]) : undefined;
        const rvolVal = rvolIdx !== -1 ? parseNum(row[rvolIdx]) : undefined;
        const wyckoffVal = wyckoffIdx !== -1 && row[wyckoffIdx] ? row[wyckoffIdx].replace(/\*/g, "").trim() : undefined;

        const signalType = signalTypeIdx !== -1 && row[signalTypeIdx] ? row[signalTypeIdx].replace(/\*/g, "").trim() : "فرصة مضاربة";
        const timeframe = timeframeIdx !== -1 && row[timeframeIdx] ? row[timeframeIdx].replace(/\*/g, "").trim() : "1-3 جلسات";

        const canonical = getCanonicalStockName(cleanSymbol);
        const meta = EGX_STOCKS_METADATA[cleanSymbol] || {
            name: canonical.name_ar,
            sector: canonical.sector || "سوق الأسهم المصرية",
            isShariah: isShariaCompliant(cleanSymbol)
        };

        if (cleanSymbol && (entry !== undefined || target1 !== undefined || stopLoss !== undefined || currentPrice !== undefined)) {
            const finalPrice = currentPrice !== undefined && currentPrice > 0 ? currentPrice : (entry || 0);
            stocks.push({
                symbol: cleanSymbol,
                name: meta?.name || cleanSymbol,
                sector: meta?.sector,
                price: finalPrice,
                changePercent: changePct !== undefined ? changePct : 0,
                entryRange: entry ? `${entry.toFixed(2)} ج.م` : undefined,
                target1,
                target2,
                stopLoss,
                recommendation: signalType || "فرصة مضاربة",
                signal: signalType || "دخول مؤكد",
                signalType,
                rsi: rsiVal,
                rVol: rvolVal,
                wyckoffPhase: wyckoffVal,
                isShariah: isExplicitShariah || meta?.isShariah,
                timeframe
            });
        }
    }

    return stocks.length > 0 ? stocks : null;
}

function extractHeaderStockSymbol(headerText: string): { symbol: string; name: string } | null {
    const clean = String(headerText || "").replace(/[\*`]/g, "").trim();
    if (!clean) return null;
    if (/^(?:البند|المعيار|المؤشر|المقياس|المستوى|القيمة|الوصف|القراءة|الدلالة|التقييم|الملاحظة|الأفضلية|الفرق|المقارنة|المصدر|النتيجة|السعر|المسافة)/i.test(clean)) {
        return null;
    }
    const parenMatch = clean.match(/^([^\(\[\n\r]{1,80}?)\s*[\(\[]\s*([A-Za-z0-9_]{2,8})\s*[\)\]]/);
    if (parenMatch) {
        const sym = parenMatch[2].trim().toUpperCase();
        const canonical = getCanonicalStockName(sym);
        if (KNOWN_STOCK_SYMBOLS.has(sym) || EGX_STOCKS_METADATA[sym] || canonical.name_ar !== sym || /^[A-Z0-9_]{2,8}$/.test(sym)) {
            return { symbol: sym, name: parenMatch[1].trim() };
        }
    }
    const directSym = clean.toUpperCase();
    if (/^[A-Z0-9_]{2,8}$/.test(directSym)) {
        const canonical = getCanonicalStockName(directSym);
        if (KNOWN_STOCK_SYMBOLS.has(directSym) || EGX_STOCKS_METADATA[directSym] || canonical.name_ar !== directSym) {
            return { symbol: directSym, name: canonical.name_ar || directSym };
        }
    }
    return null;
}

export function tryParseComparisonTable(headers: string[], rows: string[][], recentText: string): StockData[] | null {
    if (!headers || headers.length < 3 || !rows || rows.length < 2) return null;
    const stockColumns: Array<{ colIdx: number; symbol: string; name: string }> = [];
    const seenSymbols = new Set<string>();

    for (let colIdx = 1; colIdx < headers.length; colIdx++) {
        const info = extractHeaderStockSymbol(headers[colIdx]);
        if (info && !seenSymbols.has(info.symbol)) {
            seenSymbols.add(info.symbol);
            stockColumns.push({ colIdx, symbol: info.symbol, name: info.name });
        }
    }

    if (stockColumns.length < 2) return null;

    const parsedStocks: StockData[] = [];
    for (const sc of stockColumns) {
        const singleRows = rows.map(r => [r[0] || "", r[sc.colIdx] || ""]);
        const stockHint = `### 📊 تحليل سهم ${sc.name} (${sc.symbol})\n${recentText}`;
        const parsed = tryParseAnalysisTable([headers[0] || "البند", headers[sc.colIdx] || sc.symbol], singleRows, stockHint, sc.symbol, sc.name);
        if (parsed) {
            parsedStocks.push(parsed);
        }
    }

    return parsedStocks.length >= 2 ? parsedStocks : null;
}

export function tryParseAnalysisTable(
    headers: string[],
    rows: string[][],
    recentText: string,
    explicitSymbol?: string,
    explicitName?: string
): StockData | null {
    if (!rows || rows.length < 2) return null;

    // If this is a multi-stock comparison table (2+ stock columns) and no explicitSymbol was requested,
    // do not collapse it into a single stock card.
    if (!explicitSymbol && headers && headers.length >= 3) {
        let stockHeaderCount = 0;
        for (let c = 1; c < headers.length; c++) {
            if (extractHeaderStockSymbol(headers[c])) stockHeaderCount++;
        }
        if (stockHeaderCount >= 2) return null;
    }

    let hasClose = false;
    let hasSupport = false;
    let hasResistance = false;
    let hasRsi = false;
    let hasEma = false;

    let price: number | undefined;
    let support1: number | undefined;
    let support2: number | undefined;
    let resistance1: number | undefined;
    let resistance2: number | undefined;
    let stopLoss: number | undefined;
    let rsi: number | undefined;
    let macdVal: string | undefined;
    let volRatio: number | undefined;
    let pe: number | undefined;
    let eps: number | undefined;
    let marketCap: string | undefined;
    let wyckoffPhase: string | undefined;
    let ema50: number | undefined;
    let ema200: number | undefined;
    let changePct: number | undefined;
    let kingAiScore: number | undefined;
    let egxAiScore: number | undefined;
    let compositeScore: number | undefined;
    let compositeGrade: string | undefined;
    let compositeVerdict: string | undefined;
    let scoreFormula: string | undefined;
    let tableShariah: boolean | undefined;

    for (const row of rows) {
        if (!row || row.length < 2) continue;
        const rawKey = row[0]?.trim() || "";
        const key = rawKey.replace(/[\*`]/g, "").trim();
        const val = row[1]?.trim() || "";
        const cleanVal = val.replace(/[\*`]/g, "").trim();
        const extraVal = row[2]?.trim() || "";

        const isPriceRow = (
            /أحدث سعر|السعر اللحظي|سعر المزود|سعر التداول|الإغلاق الحالي|آخر سعر|سعر الإغلاق|آخر إغلاق|السعر الحالي|إغلاق|سعر السهم|السعر/i.test(key)
        ) && !/السعر العادل|سعر الدخول|سعر الوقف|سعر المستهدف|القيمة العادلة/i.test(key);

        const isDistanceOrPctRow = /المسافة|نسبة|بعد|التغير|فرق|قرب|هامش/i.test(key) || /%/.test(cleanVal);

        if (isPriceRow) {
            hasClose = true;
            price = parseNum(val);
            if (changePct === undefined) {
                const inlineChangeMatch = cleanVal.match(/\(\s*([+\-−–]?\d+(?:\.\d+)?)\s*%\s*\)/);
                if (inlineChangeMatch) {
                    changePct = parseNum(inlineChangeMatch[1]);
                } else if (extraVal) {
                    const rowChange = parseNum(extraVal);
                    if (rowChange !== undefined && /%/.test(extraVal)) {
                        changePct = rowChange;
                    }
                }
            }
        } else if (!isDistanceOrPctRow && /الدعم/i.test(key) && /المقاومة|مقاومة/i.test(key)) {
            hasSupport = true;
            hasResistance = true;
            const parts = cleanVal.split("/").map(s => parseNum(s)).filter((n): n is number => n !== undefined);
            if (/ثاني|الثانية|2/i.test(key)) {
                if (parts[0] !== undefined) support2 = parts[0];
                if (parts[1] !== undefined) resistance2 = parts[1];
            } else {
                if (parts[0] !== undefined) support1 = parts[0];
                if (parts[1] !== undefined) resistance1 = parts[1];
            }
        } else if (!isDistanceOrPctRow && /الدعم/i.test(key)) {
            hasSupport = true;
            if (cleanVal.includes("/")) {
                const parts = cleanVal.split("/").map(s => parseNum(s)).filter((n): n is number => n !== undefined);
                if (parts[0] !== undefined) support1 = parts[0];
                if (parts[1] !== undefined) support2 = parts[1];
            } else if (/ثاني|الثانية|2/i.test(key)) {
                support2 = parseNum(val);
            } else {
                support1 = parseNum(val);
            }
        } else if (!isDistanceOrPctRow && /المقاومة|مقاومة/i.test(key)) {
            hasResistance = true;
            if (cleanVal.includes("/")) {
                const parts = cleanVal.split("/").map(s => parseNum(s)).filter((n): n is number => n !== undefined);
                if (parts[0] !== undefined) resistance1 = parts[0];
                if (parts[1] !== undefined) resistance2 = parts[1];
            } else if (/ثاني|الثانية|2/i.test(key)) {
                resistance2 = parseNum(val);
            } else {
                resistance1 = parseNum(val);
            }
        } else if (!isDistanceOrPctRow && /(?:^|[\s\/\-_]|ال)وقف(?:\s*الخسارة)?|stop[\s_-]*loss/i.test(key) && !/موقف/i.test(key)) {
            hasSupport = true;
            stopLoss = parseNum(val);
        } else if (/RSI/i.test(key)) {
            hasRsi = true;
            rsi = parseNum(val);
        } else if (/MACD/i.test(key)) {
            macdVal = cleanVal;
        } else if (/الحجم النسبي/i.test(key)) {
            volRatio = parseNum(val);
        } else if (/مضاعف الربحية|P\/E/i.test(key)) {
            pe = parseNum(val);
        } else if (/ربحية السهم|EPS/i.test(key)) {
            eps = parseNum(val);
        } else if (/القيمة السوقية/i.test(key)) {
            marketCap = cleanVal;
        } else if (/مرحلة وايكوف|وايكوف/i.test(key)) {
            wyckoffPhase = cleanVal;
        } else if (/الشرعي|الشرعية|الشريعة|شريعة/i.test(key)) {
            if (/غير متوافق|خارج|غير شرعي|حرام|لا يتوافق/i.test(cleanVal)) {
                tableShariah = false;
            } else if (/متوافق|شرعي|EGX\s*33/i.test(cleanVal)) {
                tableShariah = true;
            }
        } else if (/EMA/i.test(key)) {
            hasEma = true;
            if (cleanVal.includes("/")) {
                const parts = cleanVal.split("/").map(s => parseNum(s)).filter((n): n is number => n !== undefined);
                if (parts[0] !== undefined) ema50 = parts[0];
                if (parts[1] !== undefined) ema200 = parts[1];
            } else if (/200/i.test(key)) {
                ema200 = parseNum(val);
            } else {
                ema50 = parseNum(val);
            }
        } else if (/KING.*EGX|KING|EGX/i.test(key)) {
            if (/KING/i.test(key) && /EGX/i.test(key) && cleanVal.includes("/")) {
                const parts = cleanVal.split("/").map(s => parseNum(s)).filter((n): n is number => n !== undefined);
                if (parts[0] !== undefined) kingAiScore = parts[0];
                if (parts[1] !== undefined) egxAiScore = parts[1];
            } else if (/KING/i.test(key)) {
                kingAiScore = parseNum(val);
            } else if (/EGX/i.test(key)) {
                egxAiScore = parseNum(val);
            }
        } else if (/سكور|التقييم الشامل|Composite|EGX\s*Score/i.test(key)) {
            const parsedScore = parseNum(val);
            if (parsedScore !== undefined) {
                compositeScore = Math.min(100, Math.max(0, parsedScore));
            }
            const gradeMatch = (cleanVal + " " + extraVal).match(/\b(A\+|A|B|C|D)\b/i);
            if (gradeMatch) compositeGrade = gradeMatch[1].toUpperCase();
            const verdictParen = cleanVal.match(/\(([^\)\d]{2,40})\)/);
            if (verdictParen) compositeVerdict = verdictParen[1].trim();
        }
    }

    const hasLevels = hasSupport || hasResistance;
    const matchCount = (hasClose ? 1 : 0) + (hasSupport ? 1 : 0) + (hasResistance ? 1 : 0) + (hasRsi ? 1 : 0) + (hasEma ? 1 : 0);
    if (matchCount < 1 && !rsi) {
        return null;
    }
    // If a table has only technical indicators (RSI/EMA/MACD) and neither price nor support/resistance levels,
    // require at least 2 indicator rows only when used standalone, or allow enrichment to extract it:
    const isIndicatorsOnlyTable = !hasClose && !hasLevels && (hasRsi || hasEma || Boolean(macdVal));

    let symbol = explicitSymbol ? explicitSymbol.trim().toUpperCase() : "";
    let name = explicitName ? explicitName.trim() : "";
    let recommendation = "";
    let isShariah = tableShariah ?? false;

    // Clean asterisks from text for reliable regex matching
    const cleanRecent = recentText.replace(/\*/g, "");

    // Extract symbol and name from recent preceding text
    const symbolMatch = cleanRecent.match(/(?:^|\n)\s*#{1,4}\s*📊?\s*(?:تحليل\s+سهم|سهم|شركة)?\s*([^\(\n\r#\|]{2,100}?)\s*[\(\[]\s*([A-Za-z0-9_]{2,8})\s*[\)\]]/i)
                     || cleanRecent.match(/(?:تحليل\s+سهم|سهم|شركة)\s+([^\(\n\r#\|]{2,100}?)\s*[\(\[]\s*([A-Za-z0-9_]{2,8})\s*[\)\]]/i)
                     || cleanRecent.match(/([^\(\n\r#\|]{2,80}?)\s*[\(\[]\s*([A-Za-z0-9_]{2,8})\s*[\)\]]/i)
                     || cleanRecent.match(/(?:تحليل سهم|سهم|سهمي)\s+([A-Za-z0-9_]{2,8})/i)
                     || cleanRecent.match(/[\(\[]\s*([A-Za-z0-9_]{2,8})\s*[\)\]]/);

    if (!symbol && symbolMatch) {
        if (symbolMatch[2]) {
            name = symbolMatch[1].replace(/#{1,6}|📊/g, "").replace(/^(?:تحليل\s+سهم|سهم|شركة)\s+/i, "").trim();
            name = name.replace(/^[0-9\s\u0030-\u0039\uFE0F\u20E3\u2700-\u27BF\.\-—–]+/u, "").trim();
            symbol = symbolMatch[2].trim().toUpperCase();
        } else {
            symbol = symbolMatch[1].trim().toUpperCase();
            name = symbol;
        }
    }

    // Fallback: check if any KNOWN_STOCK_SYMBOLS appears in recent text
    if (!symbol) {
        for (const s of KNOWN_STOCK_SYMBOLS) {
            const regex = new RegExp(`\\b${s}\\b`, "i");
            if (regex.test(cleanRecent)) {
                symbol = s;
                break;
            }
        }
    }

    if (!symbol) return null;

    // Always prioritize the latest live provider price from the header to keep the price 100% unified
    const liveHeaderPriceMatch = cleanRecent.match(/(?:السعر الأخير|أحدث سعر|السعر اللحظي)\s*[:=]?\s*([+\-−–]?[\d\.]+)\s*(?:ج\.م|ر\.س)/i);
    if (liveHeaderPriceMatch) {
        const liveHeaderPrice = parseNum(liveHeaderPriceMatch[1]);
        if (liveHeaderPrice && liveHeaderPrice > 0) {
            price = liveHeaderPrice;
            const liveHeaderChangeMatch = cleanRecent.match(/(?:تغير الجلسة|التغير)\s*[:=]?\s*([+\-−–]?[\d\.]+)\s*%/i)
                                       || cleanRecent.match(/\(([+\-−–]?[\d\.]+)%\s*—\s*أحدث سعر/i);
            if (liveHeaderChangeMatch) {
                const liveChange = parseNum(liveHeaderChangeMatch[1]);
                if (liveChange !== undefined) {
                    changePct = liveChange;
                }
            }
        }
    }

    // Price extraction fallback from preceding text if table didn't have it (e.g. ATQA, FWRY, COMI, IEEC, 2222)
    if (!price || price === 0) {
        const textPriceMatch = cleanRecent.match(/[\—\–\-]\s*([\d\.]+)\s*(?:ج\.م|ر\.س)/i)
                            || cleanRecent.match(/([\d\.]+)\s*(?:ج\.م|ر\.س)\s*\([+\-−–]?[\d\.]+%?\)/i)
                            || cleanRecent.match(/(?:السعر الأخير|أحدث سعر|السعر اللحظي|سعر المزود|آخر إغلاق متاح|آخر سعر|سعر الإغلاق|إغلاق):\s*([+\-−–]?[\d\.]+)/i)
                            || cleanRecent.match(/([+\-−–]?[\d\.]+)\s*(?:ج\.م|ر\.س)\s*(?:\(جلسة|\(تغير)/i)
                            || cleanRecent.match(/(?:سعر السهم|أحدث سعر|السعر اللحظي|سعر|الإغلاق)\s*[:=]?\s*([+\-−–]?[\d\.]+)\s*(?:ج\.م|ر\.س)/i);
        if (textPriceMatch) {
            price = parseNum(textPriceMatch[1]);
        }
    }

    // Price change percentage from text (supporting ASCII and Unicode minus)
    if (changePct === undefined) {
        const changeMatch = cleanRecent.match(/\(([+\-−–]?[\d\.]+)%\)/i)
                         || cleanRecent.match(/(?:تغير الجلسة|التغير):\s*([+\-−–]?[\d\.]+)\s*%/i)
                         || cleanRecent.match(/([+\-−–]?[\d\.]+)\s*%\s*بتاريخ/i)
                         || cleanRecent.match(/[،,]\s*([+\-−–]?[\d\.]+)\s*%\s*\)/i)
                         || cleanRecent.match(/\(\s*([+\-−–]?[\d\.]+)\s*%\s*\)/i);
        if (changeMatch) {
            changePct = parseNum(changeMatch[1]);
        }
    }

    // Evaluation / Recommendation
    const evalMatch = cleanRecent.match(/التقييم الفني العام:\s*([^\n\r\|]+)/i);
    if (evalMatch) {
        const rawEval = evalMatch[1].trim();
        const inlineScoreMatch = rawEval.match(/[\(\[]?\s*سكور\s*:?\s*(\d{1,3})\s*\/\s*100(?:\s*[—–\-]\s*(A\+|A|B|C|D))?\s*[\)\]]?/i);
        if (inlineScoreMatch) {
            if (compositeScore === undefined) {
                compositeScore = Number(inlineScoreMatch[1]);
            }
            if (!compositeGrade && inlineScoreMatch[2]) {
                compositeGrade = inlineScoreMatch[2].toUpperCase();
            }
        }
        recommendation = rawEval
            .replace(/\s*[\(\[]\s*سكور\s*:?\s*\d{1,3}\s*\/\s*100[^\)\]]*[\)\]]/gi, "")
            .trim();
    }

    const canonical = getCanonicalStockName(symbol);
    const meta = EGX_STOCKS_METADATA[symbol] || {
        name: canonical.name_ar,
        sector: canonical.sector || "سوق الأسهم المصرية",
        isShariah: isShariaCompliant(symbol)
    };
    const verifiedName = (canonical.name_ar && canonical.name_ar !== symbol)
        ? canonical.name_ar
        : (name || meta?.name || symbol);

    // Shariah check
    if (tableShariah !== undefined) {
        isShariah = tableShariah;
    } else if (/متوافق مع الشريعة|EGX\s*33|شريعة/i.test(cleanRecent)) {
        if (/غير متوافق|خارج EGX\s*33/i.test(cleanRecent)) {
            isShariah = false;
        } else {
            isShariah = true;
        }
    } else {
        isShariah = meta?.isShariah ?? isShariaCompliant(symbol);
    }

    if (compositeScore === undefined && (price || rsi || macdVal || ema50)) {
        const calculated = calculateStockCompositeScore({
            close: price,
            rsi_14: rsi,
            macd: typeof macdVal === "number" ? macdVal : parseNum(macdVal),
            ema_50: ema50,
            ema_200: ema200,
            r_vol: volRatio,
            king_ai_score: kingAiScore,
            egx_ai_score: egxAiScore,
            wyckoff_phase: wyckoffPhase,
            is_sharia_compliant: isShariah,
            pe_ratio: pe,
            eps: eps
        });
        compositeScore = calculated.totalScore;
        compositeGrade = calculated.grade;
        compositeVerdict = calculated.verdictLabel;
        scoreFormula = calculated.summaryArabic;
    }

    // Sanity check: ensure price levels make financial sense
    if (support1 !== undefined && resistance1 !== undefined && support1 > resistance1) {
        const temp = support1;
        support1 = resistance1;
        resistance1 = temp;
    }
    if (support2 !== undefined && resistance1 !== undefined && support2 > resistance1) {
        if (price !== undefined && price > 0 && support2 > price) {
            if (resistance2 === undefined) resistance2 = support2;
        }
        support2 = undefined;
    }
    if (support2 !== undefined && support1 !== undefined && support2 > support1) {
        const temp = support1;
        support1 = support2;
        support2 = temp;
    }
    if (resistance2 !== undefined && resistance1 !== undefined && resistance2 < resistance1) {
        const temp = resistance1;
        resistance1 = resistance2;
        resistance2 = temp;
    }

    const isSaudiAnalysis =
        /^\d{4}$/.test(symbol) ||
        /ر\.س|\bSAR\b|\bTASI\b|تاسي|السعود/i.test(`${headers.join(" ")} ${cleanRecent}`);

    return {
        symbol,
        name: verifiedName,
        sector: meta?.sector,
        currency: isSaudiAnalysis ? "ر.س" : "ج.م",
        market: isSaudiAnalysis ? "TASI" : "EGX",
        price: price || 0,
        changePercent: changePct !== undefined ? changePct : 0,
        entryRange: undefined,
        support1,
        support2,
        resistance1,
        resistance2,
        target1: undefined,
        target2: undefined,
        stopLoss,
        recommendation: recommendation || wyckoffPhase || "حيادي للمراقبة",
        signal: recommendation || "مراقبة فنية",
        rsi,
        macdSignal: macdVal,
        volumeRatio: volRatio,
        rVol: volRatio,
        peRatio: pe,
        eps,
        marketCap,
        wyckoffPhase,
        ema50,
        ema200,
        king_ai_score: kingAiScore,
        kingScore: kingAiScore,
        egx_ai_score: egxAiScore,
        egxScore: egxAiScore,
        isShariah: tableShariah !== undefined ? tableShariah : (isShariah ?? meta?.isShariah ?? false),
        compositeScore,
        composite_score: compositeScore,
        compositeGrade,
        composite_grade: compositeGrade,
        compositeVerdict,
        composite_verdict: compositeVerdict,
        scoreFormula
    };
}

const KNOWN_STOCK_SYMBOLS = new Set([
    "COMI", "EAST", "HRHO", "SWDY", "FWRY", "TMGH", "AMOC", "EKHO", "ABUK", "MFPC",
    "ORAS", "CICH", "ETEL", "JUFO", "DOMT", "SKPC", "ISPH", "ORWE", "GBAUTO", "GBCO",
    "HELI", "PHDC", "EGX30", "EGX70", "EGX100", "USDEGP", "AALR", "ACAMD", "ACAP",
    "ADCI", "ADPC", "AFMC", "AIH", "AJWA", "ALUM", "APPC", "ARAB", "AREH", "ARVA",
    "ATQA", "AXPH", "BIOC", "BTFH", "CIEB", "CNFN", "COPR", "CPCI", "CRST", "EEII",
    "EFID", "EFIH", "EGAL", "EGBE", "EGCH", "EGREF", "EGSA", "EGTS", "EHDR", "EITP",
    "ELKA", "ELSH", "EOSB", "ETRS", "FAIT", "FERC", "GDWA", "GGCC", "GGRN", "GMCI",
    "GOUR", "GSSC", "ICFC", "IDRE", "INFI", "IRON", "ISMA", "KABO", "KASABF", "KRDI",
    "KZPC", "LUTS", "MASR", "MBSC", "MCQE", "MENA", "MFSC", "MICH", "MILS", "MOIL",
    "MOSC", "MPCO", "MTIE", "NEDA", "NHPS", "NINH", "PHTV", "POUL", "PRDC", "RACC",
    "RTVC", "RUBX", "SAUD", "SCEM", "SCTS", "SEIG", "SIPC", "SNFC", "SPIN", "TANM",
    "TRTO", "TWSA", "UEFM", "UNIT", "VALU", "VLMRA", "WATP"
]);

function parseStockJson(text: string): StockData[] | null {
    try {
        const trimmed = text.trim();
        if (!trimmed.startsWith("{") && !trimmed.startsWith("[")) return null;
        
        const parsed = JSON.parse(trimmed);
        
        const isStockObj = (obj: any): obj is StockData => {
            if (!obj || typeof obj !== "object") return false;
            const symbol = obj.symbol || obj.ticker;
            if (!symbol || typeof symbol !== "string") return false;
            
            if (obj.type && ["stock", "stock_card", "stock_data", "stock_payload", "recommendation", "signal", "opportunity", "stock_cards"].includes(obj.type)) {
                return true;
            }
            
            const hasPrice = obj.price !== undefined;
            const hasRsi = obj.rsi !== undefined;
            const hasMacd = obj.macdSignal !== undefined || obj.macd_signal !== undefined || obj.macd !== undefined;
            const hasChange = obj.changePercent !== undefined || obj.change_percent !== undefined || obj.change !== undefined;
            
            const hasEntry = obj.entryRange !== undefined || obj.entry_range !== undefined || obj.entryPrice !== undefined || obj.entry_price !== undefined;
            const hasTarget = obj.target1 !== undefined || obj.target_1 !== undefined || obj.target !== undefined;
            return hasPrice || hasRsi || hasMacd || hasChange || hasEntry || hasTarget;
        };

        if (Array.isArray(parsed)) {
            const validStocks = parsed.filter(isStockObj);
            return validStocks.length > 0 ? validStocks : null;
        } else if (isStockObj(parsed)) {
            return [parsed];
        } else if (parsed && typeof parsed === "object") {
            const list = parsed.stocks || parsed.recommendations || parsed.signals || parsed.opportunities || parsed.items;
            if (Array.isArray(list)) {
                const validStocks = list.filter(isStockObj);
                return validStocks.length > 0 ? validStocks : null;
            }
        }

        return null;
    } catch {
        return null;
    }
}

function parseRawPipeLine(line: string): RawPipeStock[] | null {
    if (!line.includes("|")) return null;
    const trimmed = line.trim();
    if (trimmed.startsWith("|")) return null;
    if (!/(strong_?accumulation|strong_?distribution|accumulation|distribution)/i.test(line)) return null;
    const pipes = line.split("|").map(s => s.trim());
    if (pipes.length < 8) return null;

    const items: RawPipeStock[] = [];
    let i = 0;
    
    let currentHeader = pipes[0];
    
    try {
        while (i + 7 < pipes.length) {
            const val1 = pipes[i + 1];
            const val2 = pipes[i + 2];
            const val3 = pipes[i + 3];
            const val4 = pipes[i + 4];
            const val5 = pipes[i + 5];
            const signal = pipes[i + 6];
            const nextPart = pipes[i + 7];
            
            const headerMatch = currentHeader.match(/([A-Z0-9]{2,6})\s+([\d.]+)/i) || currentHeader.match(/([A-Z0-9]{2,6})/i);
            const symbol = headerMatch ? headerMatch[1].toUpperCase() : "STOCK";
            const score = headerMatch && headerMatch[2] ? headerMatch[2] : "N/A";
            const validSignal = /(strong\s+accumulation|strong\s+distribution|accumulation|distribution)/i.test(signal.replace(/_/g, " "));
            if (!/^[A-Z0-9]{2,10}$/.test(symbol) || !validSignal || !Number.isFinite(Number(val2)) || !Number.isFinite(Number(val4))) {
                return null;
            }
            
            const nextMatch = nextPart.match(/^([\d.]+)\s+(.*)$/);
            let days = nextPart;
            let nextHeader = "";
            if (nextMatch) {
                days = nextMatch[1];
                nextHeader = nextMatch[2].trim();
            }
            
            items.push({
                symbol,
                score,
                val1,
                val2,
                val3,
                val4,
                val5,
                signal: signal.replace(/_/g, " "),
                days
            });
            
            currentHeader = nextHeader;
            i += 7;
        }
    } catch (e) {
        console.warn("Failed to parse raw pipe line:", e);
    }
    
    return items.length > 0 ? items : null;
}

function normalizeTableText(content: string): string {
    if (!content.includes("|")) return content;
    const lines = content.split("\n");
    const newLines: string[] = [];
    const ignoredHeaders = new Set([
        "RSI", "MACD", "EMA", "SMA", "EGX", "AI", "KING", "VOL",
        "P/E", "ROE", "ROA", "EPS", "PB", "DY", "TICKER", "STOCK", "EGP"
    ]);

    for (const line of lines) {
        const trimmed = line.trim();
        // Detect collapsed multi-row single-line tables (where row boundaries were stripped or missing)
        if (trimmed.startsWith("|") && (trimmed.match(/\|/g) || []).length >= 10) {
            // First repair cells where two values got merged with 2+ spaces, e.g. "EGX AI  **ACAMD**" or "0.463  **ACAP**"
            const repairedLine = line.replace(/([^\n|]+?)\s{2,}(\*{0,2}[A-Z0-9]{2,10}\*{0,2})(?=\s*\|)/g, "$1 | $2");
            const pipeCount = (repairedLine.match(/\|/g) || []).length;

            if (pipeCount >= 15) {
                const cells = repairedLine.split("|").map(c => c.trim()).filter(Boolean);
                
                // Find where the first stock ticker or second-row identifier starts
                const firstRowIdx = cells.findIndex((cell, idx) => {
                    if (idx === 0) return false;
                    const clean = cell.replace(/\*/g, "").toUpperCase();
                    return /^[A-Z0-9]{2,6}$/.test(clean) && !ignoredHeaders.has(clean);
                });

                if (firstRowIdx >= 3 && cells.length >= firstRowIdx * 2) {
                    const colCount = firstRowIdx;
                    const headers = cells.slice(0, colCount);
                    newLines.push("| " + headers.join(" | ") + " |");
                    newLines.push("| " + headers.map(() => "---").join(" | ") + " |");
                    for (let i = colCount; i < cells.length; i += colCount) {
                        const row = cells.slice(i, i + colCount);
                        if (row.length > 0) {
                            newLines.push("| " + row.join(" | ") + " |");
                        }
                    }
                    continue;
                }
            }
            newLines.push(repairedLine);
        } else {
            newLines.push(line);
        }
    }

    return newLines.join("\n");
}

function parseContentBlocks(content: string): ContentBlock[] {
    const normalizedContent = normalizeTableText(content);
    const blocks: ContentBlock[] = [];
    const lines = normalizedContent.split("\n");
    let currentTextLines: string[] = [];
    let currentTableLines: string[] = [];
    let currentCodeBlockLines: string[] = [];
    let inTable = false;
    let inCodeBlock = false;
    let codeBlockLang = "";

    const flushText = () => {
        if (currentTextLines.length > 0) {
            blocks.push({ type: "text", content: currentTextLines.join("\n") });
            currentTextLines = [];
        }
    };

    const flushTable = () => {
        if (currentTableLines.length > 0) {
            const tableLines = currentTableLines.map(l => l.trim()).filter(Boolean);
            const contentLines = tableLines.filter(line => !/^\|[\s:\-|\+]+\|$/.test(line));
            
            if (contentLines.length >= 2) {
                const headers = contentLines[0]
                    .split("|")
                    .slice(1, -1)
                    .map(cell => cell.trim());
                const rows = contentLines.slice(1).map(line => {
                    const cells = line
                        .split("|")
                        .slice(1, -1)
                        .map(cell => cell.trim());
                    // Pad with "-" if row has fewer cells than headers
                    while (cells.length < headers.length) {
                        cells.push("-");
                    }
                    return cells;
                });
                if (headers.length > 0 && rows.length > 0) {
                    // 1. Try recommendations / opportunities table first
                    const recStocks = tryParseRecommendationsTable(headers, rows);
                    if (recStocks && recStocks.length > 0) {
                        flushText();
                        blocks.push({ 
                            type: "stock_cards", 
                            stocks: recStocks,
                            tableData: { headers, rows }
                        });
                        currentTableLines = [];
                        return;
                    }

                    // 2. Try comparative multi-stock table first, then single stock analysis table
                    const alreadyHasStockCard = blocks.some(b => b.type === "stock_card" || b.type === "stock_cards");
                    const recentText = currentTextLines.join("\n") + "\n" + (blocks.length > 0 && blocks[blocks.length - 1].type === "text" ? (blocks[blocks.length - 1] as any).content : "");
                    const comparisonStocks = !alreadyHasStockCard ? tryParseComparisonTable(headers, rows, recentText) : null;
                    if (comparisonStocks && comparisonStocks.length >= 2) {
                        flushText();
                        blocks.push({
                            type: "stock_cards",
                            stocks: comparisonStocks,
                            tableData: { headers, rows }
                        });
                        currentTableLines = [];
                        return;
                    }

                    const analyzedStock = !alreadyHasStockCard ? tryParseAnalysisTable(headers, rows, recentText) : null;
                    if (analyzedStock) {
                        flushText();
                        blocks.push({ 
                            type: "stock_card", 
                            stock: analyzedStock, 
                            rawJson: "",
                            tableData: { headers, rows }
                        });
                        currentTableLines = [];
                        return;
                    }

                    blocks.push({ type: "table", headers, rows });
                } else {
                    currentTextLines.push(...currentTableLines);
                }
            } else {
                currentTextLines.push(...currentTableLines);
            }
            currentTableLines = [];
        }
    };

    for (let i = 0; i < lines.length; i++) {
        const line = lines[i];
        const trimmed = line.trim();

        // Code block start/end
        if (trimmed.startsWith("```")) {
            if (inCodeBlock) {
                inCodeBlock = false;
                const codeContent = currentCodeBlockLines.join("\n");
                const stocks = parseStockJson(codeContent);
                if (stocks && stocks.length > 0) {
                    flushText();
                    stocks.forEach(stock => {
                        blocks.push({ type: "stock_card", stock, rawJson: codeContent });
                    });
                } else {
                    currentTextLines.push("```" + codeBlockLang);
                    currentTextLines.push(...currentCodeBlockLines);
                    currentTextLines.push("```");
                }
                currentCodeBlockLines = [];
                codeBlockLang = "";
                continue;
            } else {
                if (inTable) {
                    flushTable();
                    inTable = false;
                }
                flushText();
                inCodeBlock = true;
                codeBlockLang = trimmed.substring(3).trim();
                currentCodeBlockLines = [];
                continue;
            }
        }

        if (inCodeBlock) {
            currentCodeBlockLines.push(line);
            continue;
        }

        // Table line detection: starts with "|" and has at least two pipes
        const isTableLine = trimmed.startsWith("|") && (trimmed.endsWith("|") || (trimmed.match(/\|/g) || []).length >= 2);

        if (isTableLine) {
            if (!inTable) {
                flushText();
                inTable = true;
            }
            const normalizedRow = trimmed.endsWith("|") ? trimmed : `${trimmed} |`;
            currentTableLines.push(normalizedRow);
        } else {
            // Check if this is an empty line between table rows
            if (inTable && trimmed === "") {
                let nextIsTable = false;
                for (let k = i + 1; k < lines.length; k++) {
                    const nextTrim = lines[k].trim();
                    if (nextTrim === "") continue;
                    if (nextTrim.startsWith("|") && (nextTrim.endsWith("|") || (nextTrim.match(/\|/g) || []).length >= 2)) {
                        nextIsTable = true;
                    }
                    break;
                }
                if (nextIsTable) {
                    // Do not flush table on blank line between rows
                    continue;
                }
            }

            if (inTable) {
                flushTable();
                inTable = false;
            }
            const rawPipeItems = parseRawPipeLine(line);
            if (rawPipeItems) {
                flushText();
                blocks.push({ type: "raw_pipe_table", items: rawPipeItems });
            } else {
                currentTextLines.push(line);
            }
        }
    }

    if (inCodeBlock) {
        const codeContent = currentCodeBlockLines.join("\n");
        const stocks = parseStockJson(codeContent);
        if (stocks && stocks.length > 0) {
            flushText();
            stocks.forEach(stock => {
                blocks.push({ type: "stock_card", stock, rawJson: codeContent });
            });
        } else {
            currentTextLines.push("```" + codeBlockLang);
            currentTextLines.push(...currentCodeBlockLines);
        }
    } else if (inTable) {
        flushTable();
    }

    flushText();

    // Inline JSON scan in text blocks
    const finalBlocks: ContentBlock[] = [];
    for (const b of blocks) {
        if (b.type === "text") {
            const jsonRegex = /\{[\s\S]*?\}/g;
            let lastIndex = 0;
            let match: RegExpExecArray | null;
            let textAdded = false;

            while ((match = jsonRegex.exec(b.content)) !== null) {
                const jsonCandidate = match[0];
                const stocks = parseStockJson(jsonCandidate);
                if (stocks && stocks.length > 0) {
                    const prefix = b.content.substring(lastIndex, match.index).trim();
                    if (prefix) {
                        finalBlocks.push({ type: "text", content: prefix });
                    }
                    stocks.forEach(stock => {
                        finalBlocks.push({ type: "stock_card", stock, rawJson: jsonCandidate });
                    });
                    lastIndex = match.index + jsonCandidate.length;
                    textAdded = true;
                }
            }

            if (textAdded) {
                const suffix = b.content.substring(lastIndex).trim();
                if (suffix) {
                    finalBlocks.push({ type: "text", content: suffix });
                }
            } else {
                finalBlocks.push(b);
            }
        } else {
            finalBlocks.push(b);
        }
    }

    // Enrich a single-stock analysis card when indicators (RSI, MACD, EMA, KING/EGX AI) appear in a second table below the levels table
    const singleStockCardBlocks = finalBlocks.filter((b): b is Extract<ContentBlock, { type: "stock_card" }> => b.type === "stock_card");
    if (singleStockCardBlocks.length === 1) {
        const cardStock = singleStockCardBlocks[0].stock;
        for (const b of finalBlocks) {
            if (b.type === "table") {
                const extra = tryParseAnalysisTable(b.headers, b.rows, `${cardStock.name || ""} (${cardStock.symbol})`);
                if (extra) {
                    if (cardStock.rsi === undefined && extra.rsi !== undefined) cardStock.rsi = extra.rsi;
                    if (!cardStock.macdSignal && extra.macdSignal) cardStock.macdSignal = extra.macdSignal;
                    if (cardStock.ema50 === undefined && extra.ema50 !== undefined) cardStock.ema50 = extra.ema50;
                    if (cardStock.ema200 === undefined && extra.ema200 !== undefined) cardStock.ema200 = extra.ema200;
                    if (cardStock.rVol === undefined && extra.rVol !== undefined) { cardStock.rVol = extra.rVol; cardStock.volumeRatio = extra.rVol; }
                    if (!cardStock.wyckoffPhase && extra.wyckoffPhase) cardStock.wyckoffPhase = extra.wyckoffPhase;
                    if (cardStock.king_ai_score === undefined && extra.king_ai_score !== undefined) { cardStock.king_ai_score = extra.king_ai_score; cardStock.kingScore = extra.king_ai_score; }
                    if (cardStock.egx_ai_score === undefined && extra.egx_ai_score !== undefined) { cardStock.egx_ai_score = extra.egx_ai_score; cardStock.egxScore = extra.egx_ai_score; }
                }
            }
        }
        if (cardStock.rsi === undefined || cardStock.rVol === undefined) {
            const combinedProse = finalBlocks
                .filter((b): b is Extract<ContentBlock, { type: "text" }> => b.type === "text")
                .map(b => b.content.replace(/[\*`]/g, ""))
                .join("\n");
            if (cardStock.rsi === undefined) {
                const rsiMatch = combinedProse.match(/\bRSI(?:\s*(?:\(\s*14\s*\)|14(?!\.\d)(?=\s*(?:عند|[:=\-]|هو|\d))))?\s*(?:عند|[:=])?\s*(\d{1,2}(?:\.\d+)?)/i);
                if (rsiMatch) {
                    const parsedRsi = parseFloat(rsiMatch[1]);
                    if (!isNaN(parsedRsi) && parsedRsi >= 0 && parsedRsi <= 100) {
                        cardStock.rsi = parsedRsi;
                    }
                }
            }
            if (cardStock.rVol === undefined) {
                const rvolMatch = combinedProse.match(/(?:السيولة النسبية|الحجم النسبي|RVol)\s*[:=]?\s*(\d+(?:\.\d+)?)\s*x/i);
                if (rvolMatch) {
                    const parsedRvol = parseFloat(rvolMatch[1]);
                    if (!isNaN(parsedRvol) && parsedRvol >= 0) {
                        cardStock.rVol = parsedRvol;
                        cardStock.volumeRatio = parsedRvol;
                    }
                }
            }
        }
    }

    // Consolidate consecutive stock_card blocks into stock_cards grid/carousel
    const consolidatedBlocks: ContentBlock[] = [];
    for (const b of finalBlocks) {
        if (b.type === "stock_card") {
            const last = consolidatedBlocks[consolidatedBlocks.length - 1];
            if (last && last.type === "stock_cards") {
                last.stocks.push(b.stock);
            } else {
                consolidatedBlocks.push({ type: "stock_cards", stocks: [b.stock], tableData: b.tableData });
            }
        } else {
            consolidatedBlocks.push(b);
        }
    }

    return consolidatedBlocks;
}

function renderTableCell(cellText: string) {
    const raw = String(cellText ?? "").trim();
    if (!raw || raw === "-" || raw === "—" || raw === "N/A") {
        return <span className="text-zinc-400 dark:text-zinc-500 font-mono">—</span>;
    }

    const clean = raw.replace(/\*\*/g, "").trim();

    // Check for negative return/loss
    const isNegative = /^[-−–]\s*\d/.test(clean) || /\(\s*[-−–]\s*\d/.test(clean) || clean.includes("🔴") || clean.includes("خسارة");
    if (isNegative) {
        return (
            <span className="inline-flex items-center font-mono font-bold text-[11px] sm:text-xs text-rose-600 dark:text-rose-400 bg-rose-500/10 dark:bg-rose-500/15 px-1.5 py-0.5 rounded dir-ltr tabular-nums">
                {clean}
            </span>
        );
    }

    // Check for positive return/gain
    const isPositive = /^\+\s*\d/.test(clean) || /\(\s*\+\s*\d/.test(clean) || clean.includes("🟢") || clean.includes("ربح");
    if (isPositive) {
        return (
            <span className="inline-flex items-center font-mono font-bold text-[11px] sm:text-xs text-emerald-600 dark:text-emerald-400 bg-emerald-500/10 dark:bg-emerald-500/15 px-1.5 py-0.5 rounded dir-ltr tabular-nums">
                {clean}
            </span>
        );
    }

    // Numbers / Percentages / Decimals / Currency
    const isPureNumber = /^[\d,]+(?:\.\d+)?(?:\s*(?:ج\.م|EGP|جنيه|%|٪))?$/.test(clean);
    if (isPureNumber) {
        return (
            <span className="font-mono text-[11px] sm:text-xs tabular-nums text-zinc-900 dark:text-zinc-100 font-semibold dir-ltr">
                {clean}
            </span>
        );
    }

    // Check for stock ticker
    const isTicker = /^[A-Za-z]{2,6}$|^[A-Za-z]+[0-9]+[A-Za-z]*$/.test(clean) && !/^(RSI|MACD|EMA|SMA|EGX|AI|KING|VOL|EGP|BUY|SELL|HOLD)$/i.test(clean);
    if (isTicker) {
        return (
            <span className="inline-flex items-center px-2 py-0.5 rounded-md font-mono font-black text-[11px] sm:text-xs bg-zinc-100 dark:bg-black text-zinc-950 dark:text-white border border-zinc-200 dark:border-white/30 shadow-sm">
                {clean.toUpperCase()}
            </span>
        );
    }

    // General text (check if was bold)
    const wasBold = raw.startsWith("**") && raw.endsWith("**");
    return (
        <span className={`text-[11px] sm:text-xs text-zinc-800 dark:text-zinc-200 ${wasBold ? "font-bold" : "font-medium"}`}>
            {clean}
        </span>
    );
}

function ExportableTable({ headers, rows }: { headers?: string[]; rows?: string[][] }) {
    const [copied, setCopied] = useState(false);
    const safeRows = Array.isArray(rows) ? rows : [];
    const safeHeaders = Array.isArray(headers) ? headers : [];
    return (
        <div className="my-3.5 border border-zinc-200 dark:border-white/20 rounded-xl overflow-hidden bg-white dark:bg-black shadow-md max-w-full">
            <div className="flex flex-wrap items-center justify-between gap-2 px-3.5 py-2.5 bg-gradient-to-r from-zinc-50 to-zinc-100 dark:from-black dark:to-zinc-950 border-b border-zinc-200 dark:border-white/20 min-w-0">
                <div className="flex items-center gap-2">
                    <div className="p-1 rounded-md bg-emerald-500/10 dark:bg-emerald-500/20 text-emerald-600 dark:text-emerald-400">
                        <FileSpreadsheet className="w-4 h-4" />
                    </div>
                    <span className="text-xs font-black text-zinc-900 dark:text-zinc-100">
                        جدول البيانات والتحليل
                    </span>
                    <span className="text-[10px] px-2 py-0.5 rounded-full font-mono bg-zinc-200 dark:bg-black text-zinc-600 dark:text-zinc-200 dark:border dark:border-white/20 font-bold">
                        {safeRows.length} {safeRows.length === 1 ? "صف" : safeRows.length === 2 ? "صفين" : safeRows.length <= 10 ? "صفوف" : "صف"}
                    </span>
                </div>
                <button
                    onClick={() => {
                        exportTableToExcel(safeHeaders, safeRows);
                        setCopied(true);
                        setTimeout(() => setCopied(false), 2000);
                    }}
                    className="flex items-center gap-1.5 px-3 py-1 bg-emerald-600 hover:bg-emerald-500 text-white font-bold text-xs rounded-lg transition-all shadow-sm active:scale-95 cursor-pointer"
                    title="تصدير الجدول كملف Excel / CSV"
                >
                    {copied ? <Check className="w-3.5 h-3.5" /> : <Download className="w-3.5 h-3.5" />}
                    <span>{copied ? "تم التحميل!" : "تصدير لإكسيل (Excel)"}</span>
                </button>
            </div>

            <div className="w-full max-w-full overflow-x-auto scrollbar-thin">
                <table className="w-full text-right border-collapse text-xs">
                    <thead>
                        <tr className="bg-zinc-100/90 dark:bg-black text-zinc-900 dark:text-white border-b border-zinc-200 dark:border-white/20">
                            {safeHeaders.map((h, i) => {
                                const cleanH = h.replace(/\*\*/g, "").trim();
                                const headerSym = i > 0 ? extractHeaderStockSymbol(cleanH) : null;
                                return (
                                    <th
                                        key={i}
                                        className="px-3 py-2.5 text-[11px] sm:text-xs font-extrabold whitespace-nowrap text-zinc-700 dark:text-zinc-200 border-l border-zinc-200/80 dark:border-white/15 last:border-l-0"
                                    >
                                        {headerSym ? (
                                            <span className="inline-flex items-center gap-1.5">
                                                <StockLogo symbol={headerSym.symbol} size="sm" className="h-5 w-5 rounded-md text-[9px]" />
                                                <span>{cleanH}</span>
                                            </span>
                                        ) : (
                                            cleanH
                                        )}
                                    </th>
                                );
                            })}
                        </tr>
                    </thead>
                    <tbody className="divide-y divide-zinc-200/70 dark:divide-white/10">
                        {safeRows.map((row, rIdx) => (
                            <tr
                                key={rIdx}
                                className="even:bg-zinc-50/60 dark:even:bg-zinc-950/70 hover:bg-amber-500/5 dark:hover:bg-zinc-900/60 transition-colors"
                            >
                                {(Array.isArray(row) ? row : []).map((cell, cIdx) => {
                                    const hdr = (safeHeaders[cIdx] || "").trim();
                                    const isCodeCol = cIdx <= 1 && /^(?:الكود|الرمز|السهم|symbol|ticker)$/i.test(hdr);
                                    const rawCode = String(cell || "").replace(/[\*`]/g, "").trim().toUpperCase();
                                    const symMatch = isCodeCol ? rawCode.match(/^([A-Z]{2,10}|\d{4})(?:\.[A-Z]{2})?$/) : null;
                                    return (
                                        <td
                                            key={cIdx}
                                            className="px-3 py-2 text-[11px] sm:text-xs whitespace-nowrap border-l border-zinc-200/60 dark:border-white/10 last:border-l-0"
                                        >
                                            {symMatch ? (
                                                <span className="inline-flex items-center gap-1.5">
                                                    <StockLogo symbol={symMatch[1]} size="sm" className="h-5 w-5 rounded-md text-[9px]" />
                                                    {renderTableCell(cell)}
                                                </span>
                                            ) : (
                                                renderTableCell(cell)
                                            )}
                                        </td>
                                    );
                                })}
                            </tr>
                        ))}
                    </tbody>
                </table>
            </div>
        </div>
    );
}

function FormattedChatMessageInner({
    content,
    role,
    suggestedButtons,
    onButtonClick,
    showSuggestedButtons = true,
    isStreaming = false,
    tables = [],
    showShareButton = false,
    showVoiceButton = false,
    onShare,
    sharing = false,
    latencyMs,
    userQuery,
    sessionId,
    enableFeedback = true,
}: FormattedChatMessageProps) {
    content = stripEnvironmentLeak(sanitizeUiLabel(content));
    suggestedButtons = suggestedButtons?.map(button => stripEnvironmentLeak(sanitizeUiLabel(button))).filter(Boolean);
    if (/environment_details|Current time:|Working directory:|Workspace root folder:/i.test(content)) content = "";
    const [copiedText, setCopiedText] = useState(false);
    const [savingToPortfolio, setSavingToPortfolio] = useState(false);
    const [showScheduleModal, setShowScheduleModal] = useState(false);
    const [isPlayingAudio, setIsPlayingAudio] = useState(false);
    const [loadingAudio, setLoadingAudio] = useState(false);
    const [isHydrated, setIsHydrated] = useState(false);
    const [hoverStar, setHoverStar] = useState<number>(0);
    const [selectedRating, setSelectedRating] = useState<number | null>(null);
    const [selectedReason, setSelectedReason] = useState<string>("");
    const [feedbackComment, setFeedbackComment] = useState<string>("");
    const [feedbackSubmitted, setFeedbackSubmitted] = useState<boolean>(false);
    const [submittingFeedback, setSubmittingFeedback] = useState<boolean>(false);
    const [showLowRatingBox, setShowLowRatingBox] = useState<boolean>(false);
    const audioPlayerRef = useRef<HTMLAudioElement | null>(null);

    const feedbackRef = React.useMemo(() => {
        const seed = `${sessionId || "anon"}:${String(userQuery || "").trim().slice(0, 100)}:${String(content || "").trim().slice(0, 100)}`;
        let h = 2166136261;
        for (let i = 0; i < seed.length; i += 1) {
            h ^= seed.charCodeAt(i);
            h = Math.imul(h, 16777619);
        }
        return `web_${(h >>> 0).toString(16)}`;
    }, [sessionId, userQuery, content]);

    useEffect(() => {
        setIsHydrated(true);
        try {
            if (typeof window !== "undefined" && enableFeedback) {
                const saved = window.localStorage.getItem(`artoro_fb_${feedbackRef}`);
                if (saved) {
                    const parsed = JSON.parse(saved);
                    if (typeof parsed.rating === "number") {
                        setSelectedRating(parsed.rating);
                        setFeedbackSubmitted(true);
                        if (parsed.reason) setSelectedReason(String(parsed.reason));
                        if (parsed.comment) setFeedbackComment(String(parsed.comment));
                    }
                }
            }
        } catch {
            // Ignore localStorage failures
        }
        return () => {
            if (audioPlayerRef.current) {
                audioPlayerRef.current.pause();
                audioPlayerRef.current = null;
            }
        };
    }, [feedbackRef, enableFeedback]);

    const submitWebFeedback = async (ratingVal: number, reasonVal?: string, commentVal?: string) => {
        if (!enableFeedback || submittingFeedback) return;
        setSubmittingFeedback(true);
        try {
            const payload = {
                feedback_type: "nps",
                rating: ratingVal,
                reason: reasonVal ? reasonVal.trim() : undefined,
                comment: commentVal ? commentVal.trim() : undefined,
                session_id: sessionId || undefined,
                feedback_ref: feedbackRef,
                user_message: userQuery ? String(userQuery).slice(0, 450) : undefined,
                assistant_snippet: content ? String(content).slice(0, 650) : undefined,
            };
            const res = await hfAuthFetch("/api/ai-chat/feedback", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(payload),
            });
            if (!res.ok) throw new Error(`HTTP ${res.status}`);
            setSelectedRating(ratingVal);
            if (reasonVal !== undefined) setSelectedReason(reasonVal);
            setFeedbackSubmitted(true);
            try {
                window.localStorage.setItem(
                    `artoro_fb_${feedbackRef}`,
                    JSON.stringify({
                        rating: ratingVal,
                        reason: reasonVal || selectedReason || undefined,
                        comment: commentVal || feedbackComment || undefined,
                    })
                );
            } catch {
                // Ignore storage quota errors
            }
            if (ratingVal >= 4) {
                setShowLowRatingBox(false);
                toast.success("شكراً لتقييمك الإيجابي ⭐");
            } else if (reasonVal || commentVal) {
                setShowLowRatingBox(false);
                toast.success("تم إرسال ملاحظتك للمراجعة — شكراً لك");
            }
        } catch {
            toast.error("تعذر حفظ التقييم، حاول مرة أخرى");
        } finally {
            setSubmittingFeedback(false);
        }
    };

    const handleToggleSpeech = async () => {
        if (isPlayingAudio && audioPlayerRef.current) {
            audioPlayerRef.current.pause();
            setIsPlayingAudio(false);
            return;
        }

        try {
            setLoadingAudio(true);
            const res = await fetch("/api/voice/tts", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    text: content,
                    voice: "ar-EG-ShakirNeural",
                }),
            });

            if (!res.ok) throw new Error("TTS failed");

            const blob = await res.blob();
            const url = URL.createObjectURL(blob);
            const audio = new Audio(url);
            audioPlayerRef.current = audio;

            audio.onended = () => {
                setIsPlayingAudio(false);
                URL.revokeObjectURL(url);
            };
            audio.onerror = () => {
                setIsPlayingAudio(false);
                URL.revokeObjectURL(url);
            };

            await audio.play();
            setIsPlayingAudio(true);
        } catch {
            toast.error("تعذر تشغيل الصوت، يرجى المحاولة لاحقاً");
            setIsPlayingAudio(false);
        } finally {
            setLoadingAudio(false);
        }
    };

    const [portfolioFeedback, setPortfolioFeedback] = useState<{
        ok: boolean;
        message: string;
        isQuotaReached?: boolean;
        requiresAuth?: boolean;
        stocks?: Array<{ symbol: string; quantity: number; price: number | null }>;
    } | null>(null);

    const handleSaveToPortfolio = async () => {
        if (savingToPortfolio || !content) return;
        setSavingToPortfolio(true);
        setPortfolioFeedback(null);
        try {
            const res = await hfAuthFetch("/api/portfolio", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ action: "extract_and_save", text: content, userQuery: userQuery || undefined, suggestedButtons: suggestedButtons || undefined }),
            }, { requireToken: true });
            const data = await res.json();
            if (res.status === 401 || data.requiresAuth) {
                setPortfolioFeedback({
                    ok: false,
                    requiresAuth: true,
                    message: data.message || "يجب تسجيل الدخول أولاً لإضافة الأسهم إلى محفظتك الشخصية.",
                });
            } else {
                setPortfolioFeedback(data);
            }
        } catch {
            setPortfolioFeedback({
                ok: false,
                message: "تعذر الاتصال بالسيرفر لحفظ الأسهم. يرجى المحاولة مرة أخرى.",
            });
        } finally {
            setSavingToPortfolio(false);
        }
    };
    const mermaidContainerRef = useRef<HTMLDivElement>(null);

    const mermaidMatch = !isStreaming ? content.match(/```mermaid\s+([\s\S]*?)```/g) : null;
    const mermaidCode = mermaidMatch ? mermaidMatch[1].trim() : null;

    useEffect(() => {
        if (!isStreaming && mermaidCode && mermaidContainerRef.current) {
            const isDark = document.documentElement.classList.contains("dark");
            import("mermaid").then((mermaid) => {
                mermaid.default.initialize({
                    startOnLoad: false,
                    theme: isDark ? "dark" : "default",
                    securityLevel: "loose",
                });
                const id = "mermaid-" + Math.random().toString(36).substring(2, 9);
                mermaid.default.render(id, mermaidCode).then(({ svg }) => {
                    if (mermaidContainerRef.current) {
                        mermaidContainerRef.current.innerHTML = svg;
                    }
                }).catch((err) => {
                    console.error("Mermaid Render Error:", err);
                });
            });
        }
    }, [mermaidCode, isStreaming]);

    if (role === "user") {
        return (
            <div className="space-y-1 text-right" dir="rtl">
                <div className="dir-auto whitespace-pre-wrap text-zinc-900 dark:text-zinc-100 break-words overflow-wrap-anywhere text-xs sm:text-sm leading-relaxed">{content}</div>
                <div className="flex justify-start pt-0.5">
                    <button
                        type="button"
                        onClick={() => {
                            navigator.clipboard.writeText(content);
                            setCopiedText(true);
                            setTimeout(() => setCopiedText(false), 2000);
                        }}
                        className="flex items-center gap-1 px-2.5 py-1 rounded-xl bg-zinc-100 hover:bg-zinc-200 dark:bg-black dark:hover:bg-zinc-900 text-zinc-500 dark:text-zinc-200 dark:border dark:border-white/20 font-bold text-xs transition-all shadow-sm active:scale-95 cursor-pointer"
                        title="نسخ رسالتك"
                    >
                        {copiedText ? <Check className="w-3 h-3 text-emerald-500" /> : <Copy className="w-3 h-3" />}
                        <span className="font-sans">{copiedText ? "Copied!" : "Copy"}</span>
                    </button>
                </div>
            </div>
        );
    }

    const blocks: ContentBlock[] = parseContentBlocks(content).filter(block => {
        if (block.type !== "table") return true;
        return !tables.some(table => JSON.stringify(table.headers) === JSON.stringify(block.headers));
    });

    const chartsBySymbol: Record<string, StockChartSeries> = {};
    const mergedVisuals: ChatVisualsPayload = {};
    for (const t of tables) {
        if (t && t.charts && typeof t.charts === "object") {
            for (const [symKey, chartVal] of Object.entries(t.charts)) {
                if (chartVal && Array.isArray(chartVal.series) && chartVal.series.length >= 3) {
                    chartsBySymbol[symKey.toUpperCase()] = chartVal;
                }
            }
        }
        if (t && t.visuals && typeof t.visuals === "object") {
            if (t.visuals.portfolio) mergedVisuals.portfolio = t.visuals.portfolio;
            if (t.visuals.market_breadth) mergedVisuals.market_breadth = t.visuals.market_breadth;
            if (t.visuals.accumulation?.length) mergedVisuals.accumulation = t.visuals.accumulation;
            if (t.visuals.fair_value?.length) mergedVisuals.fair_value = t.visuals.fair_value;
            if (t.visuals.comparison?.length) mergedVisuals.comparison = t.visuals.comparison;
            if (t.visuals.recommendations?.length) mergedVisuals.recommendations = t.visuals.recommendations;
            if (t.visuals.sharia) mergedVisuals.sharia = t.visuals.sharia;
            if (t.visuals.price_traps) mergedVisuals.price_traps = t.visuals.price_traps;
            if (t.visuals.disclosures?.length) mergedVisuals.disclosures = t.visuals.disclosures;
            if (t.visuals.quant_analysis?.length) mergedVisuals.quant_analysis = t.visuals.quant_analysis;
            if (t.visuals.dca_plan) mergedVisuals.dca_plan = t.visuals.dca_plan;
        }
    }
    const quantBySymbol: Record<string, NonNullable<ChatVisualsPayload["quant_analysis"]>[number]> = {};
    for (const q of (mergedVisuals.quant_analysis || [])) {
        if (q?.symbol) {
            quantBySymbol[String(q.symbol).toUpperCase().replace(".CA", "")] = q;
        }
    }
    const hydrateStockFromQuant = (s: StockData, cleanSym: string) => {
        const q = quantBySymbol[cleanSym];
        if (!q) return;
        if (s.rsi === undefined && q.rsi_14 != null) s.rsi = q.rsi_14;
        if (s.rVol === undefined && s.r_vol === undefined && q.r_vol != null) {
            s.rVol = q.r_vol;
            s.volumeRatio = q.r_vol;
        }
        if (s.ema50 === undefined && q.ema_50 != null) s.ema50 = q.ema_50;
        if (s.ema200 === undefined && q.ema_200 != null) s.ema200 = q.ema_200;
        if (q.stop_loss != null) {
            s.stopLoss = q.stop_loss;
            if (s.stop_loss !== undefined) s.stop_loss = q.stop_loss;
        }
        if (q.support_1 != null) s.support1 = q.support_1;
        if (s.support2 === undefined && q.support_2 != null) s.support2 = q.support_2;
        if (q.resistance_1 != null) s.resistance1 = q.resistance_1;
        if (q.resistance_2 != null) s.resistance2 = q.resistance_2;
        if (q.setup_regime_label_ar || q.technical_rating_ar) {
            s.recommendation = q.setup_regime_label_ar || q.technical_rating_ar || s.recommendation;
        }
        if (typeof q.conviction_score === "number") {
            const cScore = Math.round(q.conviction_score);
            const cGrade = cScore >= 80 ? "A+" : cScore >= 68 ? "A" : cScore >= 52 ? "B" : cScore >= 38 ? "C" : "D";
            s.compositeScore = cScore;
            s.composite_score = cScore;
            s.compositeGrade = cGrade;
            s.composite_grade = cGrade;
            if (q.setup_regime_label_ar) {
                s.compositeVerdict = q.setup_regime_label_ar;
                s.composite_verdict = q.setup_regime_label_ar;
            }
            if (q.score_formula_ar) {
                s.scoreFormula = q.score_formula_ar;
            }
        }
        if (s.king_ai_score === undefined && s.kingScore === undefined && q.king_ai_score != null) {
            s.king_ai_score = q.king_ai_score;
            s.kingScore = q.king_ai_score;
        }
        if (!s.wyckoffPhase && q.wyckoff_phase) s.wyckoffPhase = q.wyckoff_phase;
        if ((s.changePercent === undefined || s.changePercent === 0) && !s.change_percent && q.change_pct != null) {
            s.changePercent = q.change_pct;
        }
    };

    let hasAttachedStockCard = false;
    for (const block of blocks) {
        if (block.type === "stock_card") {
            hasAttachedStockCard = true;
            const cleanSym = String(block.stock.symbol || "").toUpperCase().replace(".CA", "");
            if (!block.stock.chartData && chartsBySymbol[cleanSym]) {
                block.stock.chartData = chartsBySymbol[cleanSym];
            }
            hydrateStockFromQuant(block.stock, cleanSym);
        } else if (block.type === "stock_cards") {
            hasAttachedStockCard = true;
            for (const s of block.stocks) {
                const cleanSym = String(s.symbol || "").toUpperCase().replace(".CA", "");
                if (!s.chartData && chartsBySymbol[cleanSym]) {
                    s.chartData = chartsBySymbol[cleanSym];
                }
                hydrateStockFromQuant(s, cleanSym);
            }
        }
    }
    const renderedConcepts = new Set<ConceptDiagramKey>();
    const renderedDisclosureIds = new Set<string>();
    const renderFormattedText = (text: string, isLastBlock: boolean) => {
        let cleanText = text
            .replace(/```mermaid\s+[\s\S]*?```/g, "")
            .replace(/كود الإفصاح\s*`?[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}`?\s*(?:[—–-]\s*)?/gi, "")
            .trim();
        const rawLines = cleanText.split("\n");
        const seenInBlock = new Set<string>();
        const lines: string[] = [];
        for (let i = 0; i < rawLines.length; i++) {
            const rl = rawLines[i];
            const dm = rl.match(/\/api\/disclosures\/(?:pdf|image)\/([0-9a-f-]{36})/i);
            if (dm) {
                const dId = dm[1].toLowerCase();
                if (seenInBlock.has(dId) || renderedDisclosureIds.has(dId)) {
                    while (lines.length > 0 && /^\s*(?:\*\*)*\s*(?:صورة الإفصاح|المستند الرسمي(?:\s*\(PDF\))?)\s*[:：]?\s*(?:\*\*)*\s*[:：]?\s*$/i.test(lines[lines.length - 1])) {
                        lines.pop();
                    }
                    continue;
                }
                seenInBlock.add(dId);
            }
            lines.push(rl);
        }

        return lines.map((line, idx) => {
            const isLastLine = isLastBlock && idx === lines.length - 1;
            const isTableLine = line.trim().startsWith("|") && line.trim().endsWith("|");

            if (!line.trim() && !isLastLine) {
                return <div key={idx} className="h-2" />;
            }

            const trimmedLine = line.trim();

            // Headings
            let isHeading = false;
            let headingLevel = 0;
            let headingContent = line;

            if (trimmedLine.startsWith("#### ")) {
                isHeading = true;
                headingLevel = 4;
                headingContent = trimmedLine.substring(5);
            } else if (trimmedLine.startsWith("### ")) {
                isHeading = true;
                headingLevel = 3;
                headingContent = trimmedLine.substring(4);
            } else if (trimmedLine.startsWith("## ")) {
                isHeading = true;
                headingLevel = 2;
                headingContent = trimmedLine.substring(3);
            } else if (trimmedLine.startsWith("# ")) {
                isHeading = true;
                headingLevel = 1;
                headingContent = trimmedLine.substring(2);
            }

            if (isHeading) {
                const headingClass = headingLevel === 1 
                    ? "text-base sm:text-lg font-extrabold text-zinc-950 dark:text-white my-3 border-b border-zinc-200 dark:border-white/20 pb-1"
                    : headingLevel === 2
                    ? "text-sm sm:text-base font-bold text-zinc-900 dark:text-white my-2"
                    : "text-xs sm:text-sm font-bold text-emerald-600 dark:text-emerald-400 my-2";
                
                const HeadingTag = `h${headingLevel}` as "h1" | "h2" | "h3" | "h4";
                
                return (
                    <HeadingTag key={idx} className={headingClass} dir="rtl">
                        {headingContent.split(/(\*\*.*?\*\*)/g).map((boldPart, bpIdx) => {
                            const isBold = boldPart.startsWith("**") && boldPart.endsWith("**");
                            const cleanBold = isBold ? boldPart.substring(2, boldPart.length - 2) : boldPart;
                            if (isBold) {
                                return <strong key={bpIdx} className="font-extrabold">{cleanBold}</strong>;
                            }
                            return cleanBold;
                        })}
                    </HeadingTag>
                );
            }

            // Bullet check
            const isBullet = trimmedLine.startsWith("- ") || trimmedLine.startsWith("* ") || trimmedLine.startsWith("• ") || trimmedLine.startsWith("•");
            let lineContent = line;
            if (isBullet) {
                if (trimmedLine.startsWith("- ") || trimmedLine.startsWith("* ") || trimmedLine.startsWith("• ")) {
                    lineContent = trimmedLine.substring(2);
                } else if (trimmedLine.startsWith("•")) {
                    lineContent = trimmedLine.substring(1);
                }
            }

            const parseTextSpans = (textStr: string) => {
                const linkRegex = /(!\[[^\]]*\]\((?:https?:\/\/|\/api\/disclosures\/(?:image|pdf)\/|\/[a-zA-Z0-9_\-\/?&=#%]+)[^\s\)]*\)|(?:\[[^\]]+\]|!\[[^\]]*\])\((?:https?:\/\/|\/api\/disclosures\/(?:image|pdf)\/|\/[a-zA-Z0-9_\-\/?&=#%]+)[^\s\)]*\)|https?:\/\/[^\s<>]+)/g;
                const linkParts = textStr.split(linkRegex);
                return linkParts.map((linkPart, linkIdx) => {
                    if (!linkPart) return null;

                    // Dedicated EGX Disclosures PDF / Document Viewer Card (Deduplicated per message)
                    const discMatch = linkPart.match(/(?:\/api\/disclosures\/(?:pdf|image)\/([0-9a-f-]{36}))/i);
                    if (discMatch) {
                        const discId = discMatch[1].toLowerCase();
                        if (renderedDisclosureIds.has(discId)) {
                            return null;
                        }
                        renderedDisclosureIds.add(discId);
                        const pdfUrl = isHydrated
                            ? resolveHfAssetUrl(`/api/disclosures/pdf/${discId}`)
                            : `/api/disclosures/pdf/${discId}`;
                        return (
                            <div key={`disc-pdf-${discId}`} className="my-3 w-full block overflow-hidden border-3 border-black dark:border-white bg-zinc-100 dark:bg-zinc-950 shadow-[4px_4px_0_0_#000] dark:shadow-[4px_4px_0_0_#FFE600]">
                                <div className="px-3 py-1.5 bg-black text-white text-[11px] font-black flex items-center justify-between border-b-2 border-black dark:border-white">
                                    <span className="flex items-center gap-1.5 text-[#FFE600]">
                                        <FileText className="w-3.5 h-3.5" />
                                        مستند الإفصاح الرسمي (PDF معتمد من البورصة المصرية)
                                    </span>
                                    <span className="text-[10px] bg-emerald-500 text-black px-1.5 py-0.5 font-black uppercase">
                                        وثيقة أصلية
                                    </span>
                                </div>
                                <div className="relative w-full h-[340px] bg-white border-b-2 border-black">
                                    {isStreaming ? (
                                        <div className="w-full h-full flex flex-col items-center justify-center gap-2 bg-zinc-100 dark:bg-zinc-900 text-zinc-700 dark:text-zinc-300 text-xs font-black">
                                            <Loader2 className="w-6 h-6 animate-spin text-amber-500" />
                                            <span>جاري تجهيز مستند الـ PDF الرسمي للمعاينة...</span>
                                        </div>
                                    ) : (
                                        <iframe
                                            key={`iframe-pdf-${discId}`}
                                            src={`${pdfUrl}#toolbar=0&navpanes=0&view=FitH`}
                                            title="مستند الإفصاح الأصلي"
                                            className="w-full h-full block border-0 bg-white"
                                        />
                                    )}
                                </div>
                                <div className="px-3 py-2 bg-[#FFE600] text-black text-xs font-black flex flex-wrap items-center justify-between gap-2">
                                    <div className="flex items-center gap-2">
                                        <a
                                            href={pdfUrl}
                                            target="_blank"
                                            rel="noopener noreferrer"
                                            className="px-2.5 py-1 bg-black text-white hover:bg-white hover:text-black border border-black flex items-center gap-1 transition-all"
                                        >
                                            📄 فتح المستند بالحجم الكامل ↗
                                        </a>
                                        <a
                                            href={pdfUrl}
                                            download={`egx_disclosure_${discId}.pdf`}
                                            className="px-2.5 py-1 bg-white text-black hover:bg-black hover:text-white border border-black flex items-center gap-1 transition-all"
                                        >
                                            <Download className="w-3 h-3" />
                                            تحميل الـ PDF
                                        </a>
                                    </div>
                                    <a
                                        href="/disclosures"
                                        className="text-[11px] font-black underline hover:text-zinc-800"
                                    >
                                        رادار الإفصاحات ↗
                                    </a>
                                </div>
                            </div>
                        );
                    }

                    const imgMatch = linkPart.match(/^!\[([^\]]*)\]\((https?:\/\/[^\s\)]+)\)$/);
                    if (imgMatch) {
                        const [, altText, imgSrc] = imgMatch;
                        return (
                            <div key={`img-${linkIdx}`} className="my-3 overflow-hidden border-2 border-black dark:border-white bg-zinc-50 dark:bg-zinc-900 shadow-[4px_4px_0_0_#000] dark:shadow-[4px_4px_0_0_#FFE600]">
                                <a href={imgSrc} target="_blank" rel="noopener noreferrer" className="block">
                                    <img
                                        src={imgSrc}
                                        alt={altText || "صورة"}
                                        loading="lazy"
                                        className="w-full h-auto max-h-[520px] object-contain bg-white"
                                    />
                                </a>
                                <div className="px-3 py-1.5 border-t-2 border-black dark:border-white bg-[#FFE600] text-black text-[11px] font-black flex items-center justify-between">
                                    <span>{altText || "صورة"}</span>
                                    <a href={imgSrc} target="_blank" rel="noopener noreferrer" className="underline">فتح بالحجم الكامل ↗</a>
                                </div>
                            </div>
                        );
                    }
                    const mdMatch = linkPart.match(/^\[([^\]]+)\]\(((?:https?:\/\/|\/[a-zA-Z0-9_\-\/?&=#%]+)[^\s\)]*)\)$/);
                    if (mdMatch) {
                        const [, label, href] = mdMatch;
                        let displayLabel = label.trim();
                        if (displayLabel === href || displayLabel.replace(/^\/+|\/+$/g, '') === href.replace(/^\/+|\/+$/g, '')) {
                            if (href.startsWith('/scanner/technical')) displayLabel = "المسح الفني وكاشف المصائد";
                            else if (href.startsWith('/scanner/backtests')) displayLabel = "النماذج المتكررة والباك تست";
                            else if (href.startsWith('/scanner')) displayLabel = "صفحة الصفقات والمسح الفني";
                            else if (href.startsWith('/disclosures')) displayLabel = "رادار إفصاحات الشركات";
                            else if (href.startsWith('/fair-value')) displayLabel = "محدد السعر العادل";
                            else if (href.startsWith('/sharia')) displayLabel = "حاسبة التوافق الشرعي";
                            else if (href.startsWith('/portfolio')) displayLabel = "المحفظة الاستثمارية";
                            else if (href.startsWith('/chart')) displayLabel = "شارت الأسهم اللحظي";
                            else if (href.startsWith('/profile')) displayLabel = "الملف الشخصي وإعدادات التليجرام";
                            else if (href.startsWith('/pricing')) displayLabel = "صفحة الباقات والتسعير";
                        }
                        return (
                            <a
                                key={`link-${linkIdx}`}
                                href={href}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="inline font-semibold text-blue-700 underline decoration-blue-400 underline-offset-2 hover:text-blue-500 dark:text-sky-400 dark:hover:text-sky-300"
                            >
                                {displayLabel}
                            </a>
                        );
                    }
                    const rawUrl = /^https?:\/\//i.test(linkPart) ? linkPart : null;
                    if (rawUrl) {
                        const trailingPunctuation = rawUrl.match(/[)،.!?؟:;]+$/)?.[0] || "";
                        const href = trailingPunctuation ? rawUrl.slice(0, -trailingPunctuation.length) : rawUrl;
                        return (
                            <React.Fragment key={`link-${linkIdx}`}>
                                <a
                                    href={href}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    dir="ltr"
                                    className="inline break-all font-medium text-blue-700 underline decoration-blue-400 underline-offset-2 hover:text-blue-500 dark:text-sky-400 dark:hover:text-sky-300"
                                >
                                    {href}
                                </a>
                                {trailingPunctuation}
                            </React.Fragment>
                        );
                    }

                    const boldParts = linkPart.split(/(\*\*.*?\*\*)/g);
                    return boldParts.map((part, bIdx) => {
                        const isBold = part.startsWith("**") && part.endsWith("**");
                        const cleanPart = isBold ? part.substring(2, part.length - 2) : part;

                        const subParts = cleanPart.split(/(\d+(?:[,.]\d+)*|\b[A-Z0-9_]{2,10}\b|\$\d+(?:[,.]\d+)*)/g);
                        const renderedSubParts = subParts.map((sub, sIdx) => {
                            const upper = sub.toUpperCase();
                            const isStockSymbol = KNOWN_STOCK_SYMBOLS.has(upper) || /^EGX:\w+/i.test(sub);
                            const isNumericCurrency = /^(\d+(?:[,.]\d+)*|\$\d+(?:[,.]\d+)*|EGP)$/.test(sub);

                            if (isStockSymbol) {
                                return (
                                    <span 
                                        key={sIdx} 
                                        dir="ltr" 
                                        className="inline-block px-1.5 py-0.5 font-mono font-bold text-amber-700 dark:text-amber-300 bg-amber-500/10 dark:bg-black border border-amber-500/20 dark:border-white/30 rounded text-[11px] sm:text-xs mx-0.5"
                                        style={{ unicodeBidi: "isolate" }}
                                    >
                                        {sub}
                                    </span>
                                );
                            } else if (isNumericCurrency) {
                                return (
                                    <span 
                                        key={sIdx} 
                                        dir="ltr" 
                                        className="inline-block px-1 py-0.5 font-mono font-semibold text-emerald-700 dark:text-emerald-300 bg-emerald-500/10 dark:bg-black dark:border dark:border-emerald-500/30 rounded text-[11px] sm:text-xs mx-0.5"
                                        style={{ unicodeBidi: "isolate" }}
                                    >
                                        {sub}
                                    </span>
                                );
                            }
                            return sub;
                        });

                        if (isBold) {
                            return <strong key={`${linkIdx}-${bIdx}`} className="font-extrabold text-zinc-950 dark:text-white">{renderedSubParts}</strong>;
                        }
                        return <React.Fragment key={`${linkIdx}-${bIdx}`}>{renderedSubParts}</React.Fragment>;
                    });
                });
            };

            return (
                <div 
                    key={idx} 
                    className={`leading-relaxed text-xs sm:text-sm break-words overflow-wrap-anywhere my-1 dir-auto text-zinc-900 dark:text-zinc-100 ${isBullet ? 'flex items-start gap-2 pr-2' : ''} ${isTableLine ? 'font-mono text-[11px] bg-zinc-100/80 dark:bg-black dark:border dark:border-white/20 p-1 rounded overflow-x-auto' : ''}`}
                >
                    {isBullet && <span className="text-emerald-600 dark:text-emerald-400 font-bold mt-1">•</span>}
                    <div className="flex-1 min-w-0 w-full">
                        {parseTextSpans(lineContent)}

                        {isStreaming && isLastLine && (
                            <span 
                                className="inline-block w-2 text-amber-500 font-bold animate-pulse mr-1 select-none" 
                                title="جاري الكتابة..."
                                aria-hidden="true"
                            >
                                ▌
                            </span>
                        )}
                    </div>
                </div>
            );
        });
    };

    const actionButtons = (suggestedButtons && suggestedButtons.length > 0)
        ? suggestedButtons
        : ["قارن بـ COMI", "هل في تجميع مؤسسي؟", "شبه ده حصل امتى؟", "قد إيه بعيد عن الحد؟"];

    return (
        <div className="space-y-3 w-full max-w-full min-w-0 text-right overflow-hidden" dir="rtl">
            {tables
                .filter((table) => Array.isArray(table.headers) && table.headers.length > 0 && Array.isArray(table.rows) && table.rows.length > 0)
                .map((table) => (
                    <div key={`${table.id}-${table.data_time || ""}`} className="space-y-1">
                        <div className="text-xs font-bold text-zinc-700 dark:text-zinc-300">
                            {quoteTableTitle(table)}
                        </div>
                        <ExportableTable headers={table.headers} rows={table.rows} />
                    </div>
                ))}
            {!isStreaming && mergedVisuals.portfolio && (
                <PortfolioVisualCard portfolio={mergedVisuals.portfolio} />
            )}
            {!isStreaming && (mergedVisuals.market_breadth || (mergedVisuals.accumulation && mergedVisuals.accumulation.length >= 2)) && (
                <MarketBreadthAccumulationCard
                    breadth={mergedVisuals.market_breadth}
                    accumulation={mergedVisuals.accumulation}
                />
            )}
            {!isStreaming && mergedVisuals.fair_value && mergedVisuals.fair_value.length >= 1 && (
                <FairValueGaugeCard items={mergedVisuals.fair_value} />
            )}
            {!isStreaming && mergedVisuals.quant_analysis && mergedVisuals.quant_analysis.length >= 1 && (
                <QuantIntelligenceCard items={mergedVisuals.quant_analysis} />
            )}
            {!isStreaming && mergedVisuals.dca_plan && (
                <SmartDcaPlanCard plan={mergedVisuals.dca_plan} />
            )}
            {!isStreaming && mergedVisuals.comparison && mergedVisuals.comparison.length >= 2 && (
                <ComparisonMirrorCard stocks={mergedVisuals.comparison} />
            )}
            {!isStreaming && mergedVisuals.recommendations && mergedVisuals.recommendations.length >= 1 && (
                <RecommendationsTrackerCard items={mergedVisuals.recommendations} />
            )}
            {!isStreaming && mergedVisuals.sharia && (
                <ShariaPurificationCard sharia={mergedVisuals.sharia} />
            )}
            {!isStreaming && mergedVisuals.price_traps && (
                <PriceTrapsRadarCard traps={mergedVisuals.price_traps} />
            )}
            {!isStreaming && mergedVisuals.disclosures && mergedVisuals.disclosures.length >= 1 && (
                <DisclosuresTimelineCard items={mergedVisuals.disclosures} />
            )}
            {blocks.map((block, bIdx) => {
                const isLastBlock = bIdx === blocks.length - 1;
                if (block.type === "text") {
                    const blockConcepts = !isStreaming && role === "assistant" && renderedConcepts.size < 2
                        ? detectConceptDiagrams(block.content).filter((c) => {
                            if (renderedConcepts.has(c) || renderedConcepts.size >= 2) return false;
                            renderedConcepts.add(c);
                            return true;
                        })
                        : [];
                    return (
                        <div key={bIdx} className="space-y-1 break-words overflow-wrap-anywhere text-xs sm:text-sm leading-relaxed">
                            {renderFormattedText(block.content, isLastBlock)}
                            {blockConcepts.map((c) => (
                                <ConceptDiagramCard key={c} concept={c} />
                            ))}
                        </div>
                    );
                } else if (block.type === "table") {
                    return (
                        <div key={bIdx} className="space-y-1">
                            <ExportableTable headers={block.headers} rows={block.rows} />
                            {isStreaming && isLastBlock && (
                                <span className="inline-block w-2 text-amber-500 font-bold animate-pulse mr-1 select-none">▌</span>
                            )}
                        </div>
                    );
                } else if (block.type === "raw_pipe_table") {
                    const headers = ["السهم", "درجة التجميع", "نسبة السيولة", "RSI", "الحالة", "أيام التوالي"];
                    const rows = block.items.map(item => {
                        let signalText = item.signal;
                        if (item.signal.includes("strong accumulation") || item.signal.includes("strong_accumulation")) {
                            signalText = "تجميع قوي 📈";
                        } else if (item.signal.includes("accumulation")) {
                            signalText = "تجميع 📈";
                        } else if (item.signal.includes("strong distribution") || item.signal.includes("strong_distribution")) {
                            signalText = "تصريف قوي 📉";
                        } else if (item.signal.includes("distribution")) {
                            signalText = "تصريف 📉";
                        }
                        
                        return [
                            item.symbol,
                            `${item.score}/100`,
                            `${Number(item.val2).toFixed(2)}x`,
                            Number(item.val4).toFixed(1),
                            signalText,
                            `${item.days} أيام`
                        ];
                    });
                    
                    return (
                        <div key={bIdx} className="space-y-1">
                            <ExportableTable headers={headers} rows={rows} />
                            {isStreaming && isLastBlock && (
                                <span className="inline-block w-2 text-amber-500 font-bold animate-pulse mr-1 select-none">▌</span>
                            )}
                        </div>
                    );
                } else if (block.type === "stock_cards") {
                    return (
                        <div key={bIdx} className="my-4 space-y-3">
                            <div 
                                className={`${
                                    block.stocks.length === 1 
                                        ? "w-full max-w-4xl lg:max-w-5xl xl:max-w-6xl mx-auto" 
                                        : "grid grid-cols-1 md:grid-cols-2 gap-4"
                                }`}
                            >
                                {block.stocks.map((stock, sIdx) => (
                                    <StockCard 
                                        key={sIdx} 
                                        stock={stock} 
                                        quoteEvidence={quoteForStock(tables, stock.symbol, stock.price)}
                                        onSymbolClick={(symbol) => {
                                            if (onButtonClick) {
                                                onButtonClick(`تحليل سهم ${symbol}`);
                                            }
                                        }}
                                        onNewsClick={(symbol) => {
                                            if (onButtonClick) {
                                                onButtonClick(`أخبار سهم ${symbol}`);
                                            }
                                        }}
                                        onAddToPortfolio={(symbol) => {
                                            if (onButtonClick) {
                                                onButtonClick(`أضف سهم ${symbol} لمحفظتي`);
                                            }
                                        }}
                                    />
                                ))}
                            </div>
                            {block.tableData && (
                                <details className="mt-2 text-xs text-zinc-500 group">
                                    <summary className="cursor-pointer font-bold hover:text-amber-500 dark:hover:text-amber-400 transition-colors inline-flex items-center gap-1.5 py-1 px-2.5 rounded-lg bg-zinc-100 dark:bg-zinc-800/60 border border-zinc-200 dark:border-white/10 select-none">
                                        <span>📊 عرض جدول البيانات والأرقام الكاملة ({block.tableData.rows.length} صف / تصدير إكسيل)</span>
                                    </summary>
                                    <div className="mt-2">
                                        <ExportableTable headers={block.tableData.headers} rows={block.tableData.rows} />
                                    </div>
                                </details>
                            )}
                        </div>
                    );
                } else if (block.type === "stock_card") {
                    return (
                        <div key={bIdx} className="my-4 w-full max-w-4xl lg:max-w-5xl xl:max-w-6xl mx-auto space-y-2">
                            <StockCard 
                                stock={block.stock} 
                                quoteEvidence={quoteForStock(tables, block.stock.symbol, block.stock.price)}
                                onSymbolClick={(symbol) => {
                                    if (onButtonClick) {
                                        onButtonClick(`تحليل سهم ${symbol}`);
                                    }
                                }}
                                onNewsClick={(symbol) => {
                                    if (onButtonClick) {
                                        onButtonClick(`أخبار سهم ${symbol}`);
                                    }
                                }}
                                onAddToPortfolio={(symbol) => {
                                    if (onButtonClick) {
                                        onButtonClick(`أضف سهم ${symbol} لمحفظتي`);
                                    }
                                }}
                            />
                            {block.tableData && (
                                <details className="mt-2 text-xs text-zinc-500 group">
                                    <summary className="cursor-pointer font-bold hover:text-amber-500 dark:hover:text-amber-400 transition-colors inline-flex items-center gap-1.5 py-1 px-2.5 rounded-lg bg-zinc-100 dark:bg-zinc-800/60 border border-zinc-200 dark:border-white/10 select-none">
                                        <span>📊 عرض جدول البيانات الكامل ({block.tableData.rows.length} صف / تصدير إكسيل)</span>
                                    </summary>
                                    <div className="mt-2">
                                        <ExportableTable headers={block.tableData.headers} rows={block.tableData.rows} />
                                    </div>
                                </details>
                            )}
                        </div>
                    );
                }
                return null;
            })}

            {!hasAttachedStockCard && Object.keys(chartsBySymbol).length > 0 && !isStreaming && (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-3 my-2">
                    {Object.entries(chartsBySymbol).slice(0, 2).map(([sym, chartVal]) => (
                        <MiniPriceChartSvg
                            key={sym}
                            symbol={sym}
                            currency={chartVal.currency || (/^\d{4}$/.test(sym) ? "ر.س" : "ج.م")}
                            chartData={chartVal}
                            providerQuote={providerQuoteForChart(tables ?? [], sym)}
                        />
                    ))}
                </div>
            )}

            {mermaidCode && (
                <div className="my-4 p-4 bg-zinc-100 dark:bg-black border border-zinc-200 dark:border-white/20 rounded-xl overflow-x-auto shadow-sm max-w-full">
                    <div className="text-xs font-bold text-emerald-600 dark:text-emerald-400 mb-2 flex items-center gap-1">
                        📊 رسم بياني تفاعلي (Diagram)
                    </div>
                    <div ref={mermaidContainerRef} className="flex justify-center items-center min-h-[120px]" />
                </div>
            )}

            {role === "assistant" && !isStreaming && (
                <div className="pt-2 flex flex-wrap gap-1.5 justify-start items-center">
                    <button
                        type="button"
                        onClick={() => {
                            const tableText = tables.map(table => [
                                quoteTableTitle(table),
                                table.headers.join("\t"),
                                ...table.rows.map(row => row.join("\t"))
                            ].join("\n")).join("\n\n");
                            navigator.clipboard.writeText([tableText, content].filter(Boolean).join("\n\n"));
                            setCopiedText(true);
                            setTimeout(() => setCopiedText(false), 2000);
                        }}
                        className="flex items-center gap-1 px-3 py-1.5 rounded-xl bg-zinc-100 hover:bg-zinc-200 dark:bg-black dark:hover:bg-zinc-900 text-zinc-900 dark:text-zinc-200 border border-zinc-300 dark:border-white/20 font-bold text-xs transition-all shadow-xs active:scale-95 cursor-pointer"
                        title="نسخ الرد"
                    >
                        {copiedText ? <Check className="w-3.5 h-3.5 text-emerald-600 dark:text-emerald-400" /> : <Copy className="w-3.5 h-3.5" />}
                        <span className="font-sans">{copiedText ? "Copied!" : "Copy"}</span>
                    </button>

                    {/* 💼 1-Click Save to Portfolio powered by LLM */}
                    <button
                        type="button"
                        onClick={handleSaveToPortfolio}
                        disabled={savingToPortfolio}
                        className="flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-amber-500/10 hover:bg-amber-500/20 text-amber-900 dark:text-amber-300 border border-amber-500/40 font-bold text-xs transition-all shadow-xs active:scale-95 cursor-pointer disabled:opacity-60"
                        title="استخراج الأسهم المذكورة وإضافتها لمحفظتك الاستثمارية فوراً بالذكاء الاصطناعي"
                    >
                        {savingToPortfolio ? (
                            <>
                                <Loader2 className="w-3.5 h-3.5 animate-spin text-amber-600 dark:text-amber-400" />
                                <span>جاري الحفظ بالذكاء الاصطناعي...</span>
                            </>
                        ) : (
                            <>
                                <Briefcase className="w-3.5 h-3.5 text-amber-600 dark:text-amber-400" />
                                <span>حفظ في محفظتي</span>
                            </>
                        )}
                    </button>

                    {/* ⏰ 1-Click Automate Daily */}
                    <button
                        type="button"
                        onClick={() => setShowScheduleModal(true)}
                        className="flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-purple-500/10 hover:bg-purple-500/20 text-purple-900 dark:text-purple-300 border border-purple-500/40 font-bold text-xs transition-all shadow-xs active:scale-95 cursor-pointer"
                        title="أتمتة هذا السؤال كاستشارة يومية تصلك على تليجرام في موعد تحدده"
                    >
                        <Clock className="w-3.5 h-3.5 text-purple-600 dark:text-purple-400" />
                        <span>أتمتة السؤال يومياً</span>
                    </button>

                    {typeof latencyMs === "number" && latencyMs > 0 && (
                        <span
                            className="flex items-center gap-1 px-2.5 py-1 rounded-xl bg-emerald-500/10 dark:bg-emerald-950/40 text-emerald-700 dark:text-emerald-400 border border-emerald-500/30 font-mono font-bold text-xs shadow-xs"
                            title={`زمن الرد الإجمالي: ${latencyMs} ملي ثانية (${(latencyMs / 1000).toFixed(2)} ثانية)`}
                        >
                            <Zap className="w-3.5 h-3.5 text-emerald-600 dark:text-emerald-400" />
                            <span>{(latencyMs / 1000).toFixed(2)}s</span>
                        </span>
                    )}

                    {enableFeedback && (
                        <div
                            className="flex items-center gap-1 px-2.5 py-1 rounded-xl bg-amber-50/70 dark:bg-zinc-900 border border-amber-400/40 dark:border-amber-500/30 shadow-xs"
                            aria-label="تقييم الرد بالنجوم"
                        >
                            <span className="text-[11px] font-bold text-amber-900 dark:text-amber-300 ml-0.5">
                                {feedbackSubmitted && selectedRating ? `تقييمك (${selectedRating}/5):` : "قيّم الرد:"}
                            </span>
                            {[1, 2, 3, 4, 5].map((star) => {
                                const active = (hoverStar || selectedRating || 0) >= star;
                                return (
                                    <button
                                        key={star}
                                        type="button"
                                        disabled={submittingFeedback}
                                        aria-label={`تقييم ${star} من 5`}
                                        onMouseEnter={() => setHoverStar(star)}
                                        onMouseLeave={() => setHoverStar(0)}
                                        onClick={() => {
                                            setSelectedRating(star);
                                            if (star <= 3) {
                                                setShowLowRatingBox(true);
                                            }
                                            void submitWebFeedback(star);
                                        }}
                                        className="p-0.5 rounded hover:scale-110 transition-transform cursor-pointer disabled:opacity-60"
                                        title={`تقييم ${star} من 5 نجوم`}
                                    >
                                        <Star
                                            className={`w-3.5 h-3.5 transition-colors ${
                                                active
                                                    ? "fill-amber-400 text-amber-500"
                                                    : "text-zinc-400 dark:text-zinc-600 hover:text-amber-400"
                                            }`}
                                        />
                                    </button>
                                );
                            })}
                        </div>
                    )}

                    {enableFeedback && showLowRatingBox && (
                        <div className="w-full mt-2 p-2.5 rounded-xl bg-amber-50/80 dark:bg-zinc-900/90 border border-amber-400/50 text-xs space-y-2">
                            <div className="flex flex-wrap items-center justify-between gap-2">
                                <span className="font-bold text-amber-950 dark:text-amber-200">
                                    ما سبب التقييم؟ (اختياري — يصل مباشرة لفريق التحسين)
                                </span>
                                <div className="flex flex-wrap gap-1.5">
                                    {[
                                        "سعر أو رقم غير دقيق",
                                        "بيانات أو توصيات متأخرة",
                                        "لم يجب على سؤالي بدقة",
                                    ].map((reasonLabel) => (
                                        <button
                                            key={reasonLabel}
                                            type="button"
                                            disabled={submittingFeedback}
                                            onClick={() => {
                                                setSelectedReason(reasonLabel);
                                                void submitWebFeedback(selectedRating || 2, reasonLabel, feedbackComment);
                                            }}
                                            className={`px-2 py-1 rounded-lg text-[11px] font-bold border transition-colors cursor-pointer ${
                                                selectedReason === reasonLabel
                                                    ? "bg-amber-500 text-black border-black"
                                                    : "bg-white dark:bg-zinc-950 text-zinc-700 dark:text-zinc-200 border-amber-400/50 hover:bg-amber-100 dark:hover:bg-zinc-800"
                                            }`}
                                        >
                                            {reasonLabel}
                                        </button>
                                    ))}
                                </div>
                            </div>
                            <div className="flex items-center gap-1.5">
                                <input
                                    type="text"
                                    value={feedbackComment}
                                    onChange={(e) => setFeedbackComment(e.target.value)}
                                    placeholder="اكتب ملاحظتك لتحسين الرد..."
                                    className="flex-1 px-2.5 py-1.5 rounded-lg bg-white dark:bg-black border border-amber-300 dark:border-zinc-700 text-xs text-black dark:text-white focus:outline-none focus:border-amber-500"
                                />
                                <button
                                    type="button"
                                    disabled={submittingFeedback || (!feedbackComment.trim() && !selectedReason)}
                                    onClick={() => void submitWebFeedback(selectedRating || 2, selectedReason || undefined, feedbackComment)}
                                    className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-amber-500 hover:bg-amber-400 text-black font-bold text-xs border border-black cursor-pointer disabled:opacity-50"
                                >
                                    <Send className="w-3 h-3" />
                                    <span>إرسال</span>
                                </button>
                            </div>
                        </div>
                    )}

                    {showShareButton && onShare && (
                        <button
                            type="button"
                            onClick={onShare}
                            disabled={sharing}
                            className="flex items-center gap-1 border-2 border-black bg-[#67E8F9] px-3 py-1.5 text-xs font-black text-black shadow-[2px_2px_0_0_#000] transition-all hover:translate-x-0.5 hover:translate-y-0.5 hover:shadow-none disabled:cursor-wait disabled:opacity-60"
                            title="نشر آخر سؤال وإجابته في المدونة"
                        >
                            <Share2 className="h-3.5 w-3.5" />
                            {sharing ? "جاري إنشاء الرابط..." : "شير في المدونة"}
                        </button>
                    )}

                    {onButtonClick && showSuggestedButtons && actionButtons.map((btnText, bIdx) => (
                        <button
                            key={bIdx}
                            type="button"
                            onClick={() => onButtonClick(btnText)}
                            className="flex items-center gap-1.5 px-3 py-2 rounded-xl bg-amber-50 hover:bg-amber-100/90 text-amber-950 border-2 border-amber-400 font-black text-xs transition-all shadow-xs active:scale-95 cursor-pointer dark:bg-black dark:hover:bg-zinc-900 dark:text-amber-300 dark:border-amber-400/40"
                        >
                            <Sparkles className="w-3.5 h-3.5 text-amber-600 dark:text-amber-400 shrink-0" />
                            <span>{btnText}</span>
                        </button>
                    ))}
                {portfolioFeedback && (
                        <div className="w-full mt-2">
                            {portfolioFeedback.ok ? (
                                <div className="p-2.5 rounded-xl bg-emerald-50 dark:bg-emerald-950/40 border border-emerald-500/40 text-emerald-900 dark:text-emerald-200 text-xs flex flex-wrap items-center justify-between gap-2 shadow-xs animate-in fade-in duration-200">
                                    <div className="flex items-center gap-1.5 min-w-0">
                                        <Check className="w-4 h-4 text-emerald-600 dark:text-emerald-400 shrink-0" />
                                        <span>{portfolioFeedback.message}</span>
                                        {portfolioFeedback.stocks && portfolioFeedback.stocks.length > 0 && (
                                            <span className="font-mono font-bold text-emerald-800 dark:text-emerald-300">
                                                ({portfolioFeedback.stocks.map((s: any) => `${s.symbol} ${s.quantity ? `[${s.quantity}]` : ''}`).join(", ")})
                                            </span>
                                        )}
                                    </div>
                                    <a
                                        href="/profile#portfolio"
                                        className="shrink-0 px-2.5 py-1 bg-emerald-600 hover:bg-emerald-700 text-white font-bold rounded-lg transition-all text-[11px] shadow-xs"
                                    >
                                        عرض محفظتي ↗
                                    </a>
                                </div>
                            ) : portfolioFeedback.requiresAuth ? (
                                <div className="p-2.5 rounded-xl bg-blue-50 dark:bg-blue-950/40 border border-blue-500/40 text-blue-900 dark:text-blue-200 text-xs flex flex-wrap items-center justify-between gap-2 shadow-xs animate-in fade-in duration-200">
                                    <div className="flex items-center gap-1.5 min-w-0">
                                        <Lock className="w-4 h-4 text-blue-600 dark:text-blue-400 shrink-0" />
                                        <span>{portfolioFeedback.message}</span>
                                    </div>
                                    <a
                                        href="/login?redirect=%2Fprofile%23portfolio"
                                        className="shrink-0 px-2.5 py-1 bg-blue-600 hover:bg-blue-700 text-white font-bold rounded-lg transition-all text-[11px] shadow-xs"
                                    >
                                        تسجيل الدخول
                                    </a>
                                </div>
                            ) : portfolioFeedback.isQuotaReached ? (
                                <div className="p-3 rounded-xl bg-gradient-to-r from-amber-500/10 via-yellow-500/10 to-amber-500/10 border-2 border-amber-400 text-amber-950 dark:text-amber-200 text-xs flex flex-col sm:flex-row items-start sm:items-center justify-between gap-2 shadow-xs animate-in fade-in duration-200">
                                    <div className="flex items-center gap-2">
                                        <Crown className="w-4 h-4 text-amber-600 dark:text-amber-400 shrink-0" />
                                        <span>{portfolioFeedback.message}</span>
                                    </div>
                                    <a
                                        href="/pricing"
                                        className="shrink-0 px-3 py-1 bg-gradient-to-r from-amber-500 to-yellow-400 hover:from-amber-600 hover:to-yellow-500 text-black font-black rounded-lg transition-all text-xs border border-black shadow-[2px_2px_0_0_#000]"
                                    >
                                        ترقية إلى Pro (350 رسالة/شهر + VIP) 👑
                                    </a>
                                </div>
                            ) : (
                                <div className="p-2.5 rounded-xl bg-amber-50 dark:bg-amber-950/40 border border-amber-500/30 text-amber-900 dark:text-amber-200 text-xs flex items-center gap-1.5 animate-in fade-in duration-200">
                                    <AlertCircle className="w-4 h-4 text-amber-600 dark:text-amber-400 shrink-0" />
                                    <span>{portfolioFeedback.message}</span>
                                </div>
                            )}
                        </div>
                    )}
                    </div>
            )}

            {showScheduleModal && (() => {
                // Enrich ambiguous follow-up prompts (e.g. "طب انا اشتريت على ١ جنيه") with the
                // stock ticker or portfolio context discussed in the assistant reply, skipping indicator acronyms & years.
                const rawQuery = (userQuery || "").trim();
                const NON_TICKER_ACRONYMS = new Set([
                    "VWAP", "EMA", "SMA", "RSI", "MACD", "ATR", "ADX", "OBV", "CMF", "DCA",
                    "HHI", "GMV", "ROE", "ROA", "ROIC", "EPS", "EBITDA", "EGP", "SAR", "USD",
                    "AED", "QAR", "KWD", "TASI", "TADAWUL", "QSE", "DFM", "KSE", "EGX",
                    "AI", "OR", "SL", "TP", "BULL", "BEAR", "FVG", "BOS", "PDF", "UTC", "VIP", "PRO", "CVAR",
                ]);
                const SAUDI_YEAR_LOOKALIKE_TICKERS = new Set(["2001", "2010", "2020", "2030"]);
                let replySym = "";
                const headerSymMatch = content.match(/^#{1,4}\s*📊?\s*(?:تحليل\s+سهم|سهم)\s+[^\n]*?\(([A-Z]{2,10}|\d{4})\)/m);
                if (headerSymMatch && !NON_TICKER_ACRONYMS.has(headerSymMatch[1].toUpperCase())) {
                    replySym = headerSymMatch[1].toUpperCase();
                }
                if (!replySym) {
                    for (const m of content.matchAll(/\(([A-Z]{2,10}|\d{4})\)/g)) {
                        const cand = m[1].toUpperCase();
                        if (NON_TICKER_ACRONYMS.has(cand)) continue;
                        if (/^\d{4}$/.test(cand) && !SAUDI_YEAR_LOOKALIKE_TICKERS.has(cand)) {
                            const yr = Number(cand);
                            if (yr >= 1990 && yr <= 2035) continue;
                        }
                        replySym = cand;
                        break;
                    }
                }
                if (!replySym) {
                    const exMatch = content.match(/(?:EGX|TASI|DFM|ADX|QSE):([A-Z]{2,10}|\d{4})/);
                    if (exMatch) replySym = exMatch[1].toUpperCase();
                }
                const isPortfolioReply =
                    /(?:محفظتي|محفظتك|توزيع المحفظة|خطة التدوير|تدوير المحفظة|ال[أا]سهم المراد بيعها|اسهم البيع|إعادة التوازن)/.test(rawQuery) ||
                    (/(?:ملخص المحفظة|تدوير المحفظة|مراكز المحفظة|وزن السهم في المحفظة)/.test(content) && !content.match(/^###\s*📊\s*تحليل سهم/m));
                const queryHasSym =
                    !replySym ||
                    rawQuery.toUpperCase().includes(replySym) ||
                    /(?:السوق|التوصيات|التجميع|المؤشر|السيولة|محفظت|محفظ|ال[أا]سهم المراد بيعها|أقوى ال[أا]سهم|افضل ال[أا]سهم|النهارده)/.test(rawQuery);
                const portfolioHasContext = /(?:محفظت|محفظ|السوق)/.test(rawQuery);
                const enrichedPrompt = rawQuery
                    ? (isPortfolioReply && !portfolioHasContext
                        ? `بخصوص محفظتي: ${rawQuery}`
                        : (replySym && !queryHasSym && !isPortfolioReply ? `بخصوص سهم ${replySym}: ${rawQuery}` : rawQuery))
                    : (content.length > 200 ? content.slice(0, 200) : content);
                const enrichedTitle = rawQuery
                    ? (isPortfolioReply && !portfolioHasContext
                        ? `متابعة المحفظة: ${rawQuery.slice(0, 20)}`
                        : (replySym && !queryHasSym && !isPortfolioReply
                            ? `متابعة ${replySym}: ${rawQuery.slice(0, 22)}`
                            : `متابعة: ${rawQuery.slice(0, 30)}`))
                    : undefined;
                return (
                    <ScheduleAutomationModal
                        isOpen={showScheduleModal}
                        onClose={() => setShowScheduleModal(false)}
                        initialPrompt={enrichedPrompt}
                        initialTitle={enrichedTitle}
                    />
                );
            })()}
        </div>
    );
}

export const FormattedChatMessage = React.memo(FormattedChatMessageInner);
FormattedChatMessage.displayName = "FormattedChatMessage";