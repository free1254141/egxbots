/** Quote provenance emitted by the market tool, not inferred from chat generation time. */
export interface StockQuoteEvidence {
    symbol: string;
    close?: number | string | null;
    session_date?: string | null;
    source?: string | null;
    price_type?: string | null;
    observed_at?: string | null;
}

interface QuoteChart {
    series: Array<{ d: string; c: number }>;
}

interface QuoteTable {
    title: string;
    data_time?: string;
    headers: string[];
    rows: string[][];
    charts?: Record<string, QuoteChart>;
    stock_quote?: StockQuoteEvidence;
    stock_quotes?: StockQuoteEvidence[];
    visuals?: {
        stock_quote?: StockQuoteEvidence;
    };
}

export function quoteSymbol(value: unknown): string {
    return String(value ?? "").trim().toUpperCase().replace(/\.CA$/, "");
}

function isoSessionDate(value: unknown): string | undefined {
    if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return undefined;
    const time = Date.parse(value);
    return Number.isFinite(time) && new Date(time).toISOString().slice(0, 10) === value ? value : undefined;
}

function numericQuote(value: unknown): number | undefined {
    const normalized = String(value ?? "").trim()
        .replace(/[٠-٩]/g, (digit) => String("٠١٢٣٤٥٦٧٨٩".indexOf(digit)))
        .replace(/[۰-۹]/g, (digit) => String("۰۱۲۳۴۵۶۷۸۹".indexOf(digit)))
        .replace(/[٬,]/g, "").replace(/٫/g, ".");
    const literal = normalized.match(/^\d+(?:\.\d+)?(?=\s|$)/)?.[0];
    const price = literal == null ? NaN : Number(literal);
    return Number.isFinite(price) && price > 0 ? price : undefined;
}

function matchesPrice(displayed: unknown, actual: unknown): boolean {
    const left = numericQuote(displayed);
    const right = numericQuote(actual);
    return left !== undefined && right !== undefined && Math.abs(left - right) < 0.0000001;
}

export function quoteEvidenceMatches(evidence: StockQuoteEvidence, symbol: unknown, displayedPrice: unknown): boolean {
    return Boolean(quoteSymbol(symbol)) && quoteSymbol(evidence.symbol) === quoteSymbol(symbol)
        && matchesPrice(displayedPrice, evidence.close);
}

function singleStockPrice(table: QuoteTable): { symbol: string; price: unknown } | undefined {
    if (table.rows.length !== 1) return undefined;
    const codeIndex = table.headers.findIndex((header) => /^(الكود|الرمز|symbol)$/i.test(header.trim()));
    const priceIndex = table.headers.findIndex((header) => /^(السعر|سعر الإغلاق|الإغلاق|price|close)$/i.test(header.trim()));
    if (codeIndex < 0 || priceIndex < 0) return undefined;
    return { symbol: quoteSymbol(table.rows[0][codeIndex]), price: table.rows[0][priceIndex] };
}

function matchLegacyClosingChart(table: QuoteTable): StockQuoteEvidence | undefined {
    const row = singleStockPrice(table);
    if (!row || !table.charts) return undefined;
    const { symbol, price } = row;
    const chart = Object.entries(table.charts).find(([key]) => quoteSymbol(key) === symbol)?.[1];
    const last = chart?.series?.[chart.series.length - 1];
    // Do not date an undated quote from arbitrary history: require the same symbol
    // and exact closing price on the final dated daily chart point.
    if (!symbol || !last || !isoSessionDate(last.d) || !matchesPrice(price, last.c)) return undefined;
    return { symbol, close: last.c, session_date: last.d, price_type: "saved_snapshot" };
}

function extractTableQuote(table: QuoteTable): StockQuoteEvidence | undefined {
    return table.stock_quote ?? table.visuals?.stock_quote;
}

export function quoteForStock(tables: QuoteTable[], symbol: string, price: unknown): StockQuoteEvidence | undefined {
    const explicit = tables.flatMap((table) => [extractTableQuote(table), ...(table.stock_quotes ?? [])])
        .filter((quote): quote is StockQuoteEvidence =>
        quote != null && quoteSymbol(quote.symbol) === quoteSymbol(symbol));
    if (explicit.length) {
        return explicit.find((quote) => quoteEvidenceMatches(quote, symbol, price));
    }
    for (const table of tables) {
        if (!isTechnicalPriceTable(table)) continue;
        const fallback = matchLegacyClosingChart(table);
        if (fallback && quoteEvidenceMatches(fallback, symbol, price)) return fallback;
    }
    return undefined;
}

function isTechnicalPriceTable(table: QuoteTable): boolean {
    return Boolean(extractTableQuote(table) || table.stock_quotes?.length) || /^(التحليل الفني لسهم\s|مقارنة الأسهم الفنية والمالية)/.test(table.title);
}

function quoteSessionDate(evidence?: StockQuoteEvidence): string | undefined {
    return evidence?.price_type === "saved_snapshot" || evidence?.price_type === "daily_close"
        ? isoSessionDate(evidence.session_date) : undefined;
}

export function stockQuoteLabel(evidence?: StockQuoteEvidence): string {
    if (evidence?.price_type === "provider_snapshot") {
        return "سعر من المزود · قد يتأخر";
    }
    const date = quoteSessionDate(evidence);
    return date ? `إغلاق محفوظ · ${date}` : "تاريخ السعر غير موثّق";
}

export function quoteTableTitle(table: QuoteTable): string {
    if (!isTechnicalPriceTable(table)) {
        return table.data_time ? `${table.title} (${String(table.data_time).slice(0, 10)})` : table.title;
    }
    if (table.stock_quotes?.length) {
        const prices = table.rows.find((row) => /^(السعر الحالي|السعر|سعر الإغلاق|الإغلاق)$/.test(row[0]?.trim()));
        const symbols = table.headers.slice(1).map((header) => header.match(/\(([A-Z0-9_.-]+)\)\s*$/i)?.[1]);
        if (!prices || symbols.length !== table.stock_quotes.length || symbols.length < 2) return table.title;
        const dates = symbols.map((symbol, index) => quoteSessionDate(table.stock_quotes?.find((quote) =>
            quoteEvidenceMatches(quote, symbol, prices[index + 1]))));
        return dates[0] && dates.every((date) => date === dates[0]) ? `${table.title} (${dates[0]})` : table.title;
    }
    const explicit = extractTableQuote(table);
    const row = singleStockPrice(table);
    if (explicit && (!row || !quoteEvidenceMatches(explicit, row.symbol, row.price))) return table.title;
    const evidence = explicit ?? matchLegacyClosingChart(table);
    const date = quoteSessionDate(evidence);
    if (date) return `${table.title} (${date})`;
    if (evidence?.price_type === "provider_snapshot") return `${table.title} (${stockQuoteLabel(evidence)})`;
    return table.title;
}
