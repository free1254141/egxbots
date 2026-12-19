/** @jest-environment jsdom */
import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import StockCard from "../StockCard";
import { FormattedChatMessage } from "../FormattedChatMessage";
import {
    quoteForStock,
    quoteTableTitle,
    stockQuoteLabel,
    type StockQuoteEvidence,
} from "@/lib/ai/stock-quote-presentation";

jest.mock("next/navigation", () => ({ useRouter: () => ({ push: jest.fn() }) }));

const stored: StockQuoteEvidence = {
    symbol: "ABUK",
    close: 68.9,
    session_date: "2026-12-17",
    price_type: "saved_snapshot",
    source: "stock_prices",
};
const provider: StockQuoteEvidence = {
    symbol: "ABUK",
    close: 68.9,
    observed_at: "2026-12-19T10:00:00+02:00",
    price_type: "provider_snapshot",
    source: "TradingView",
};
const legacy = {
    title: "التحليل الفني لسهم أبو قير (ABUK)",
    data_time: "2026-12-19",
    headers: ["الكود", "اسم الشركة", "السعر"],
    rows: [["ABUK", "أبو قير", "68.9 ج.م"]],
    charts: { ABUK: { series: [
        { d: "2026-12-16", c: 68.01 }, { d: "2026-12-17", c: 68.9 },
    ] } },
};

test("does not render generation date in a stock table or imply a saved close is live", () => {
    const table = { ...legacy, stock_quote: stored };
    expect(quoteTableTitle(table)).toContain("(2026-12-17)");
    expect(quoteTableTitle(table)).not.toContain("2026-12-19");
    const evidence = quoteForStock([table], "ABUK", 68.9);
    render(<StockCard stock={{ symbol: "ABUK", price: 68.9 }} quoteEvidence={evidence} />);
    expect(screen.getByText("إغلاق محفوظ · 2026-12-17")).toBeTruthy();
    expect(screen.queryByText(/^لحظي$/)).toBeNull();
});

test("treats provider timestamps as observations, not exchange session dates", () => {
    const title = quoteTableTitle({ ...legacy, stock_quote: provider });
    expect(title).toContain("قد يتأخر");
    expect(title).not.toContain("2026-12-19");
    render(<StockCard stock={{ symbol: "ABUK", price: 68.9 }} quoteEvidence={provider} />);
    expect(screen.getByText("سعر من المزود · قد يتأخر")).toBeTruthy();
    expect(screen.queryByText(/^لحظي$/)).toBeNull();
});

test("preserves unknown date when evidence cannot establish the displayed price or session", () => {
    expect(quoteTableTitle({ ...legacy, charts: { ...legacy.charts, ABUK: { series: [{ d: "2026-12-17", c: 68.01 }] } } }))
        .toBe(legacy.title);
    expect(quoteForStock([{ ...legacy, stock_quote: stored }], "ABUK", 67)).toBeUndefined();
    expect(quoteForStock([{ ...legacy, stock_quote: { ...stored, close: 67 } }], "ABUK", 68.9)).toBeUndefined();
    expect(quoteTableTitle({ ...legacy, stock_quote: { ...stored, session_date: "2026-02-30" } })).toBe(legacy.title);
    expect(stockQuoteLabel(undefined)).toBe("تاريخ السعر غير موثّق");
    render(<StockCard stock={{ symbol: "ABUK", price: 68.9, updatedAt: "2026-12-19" }} />);
    expect(screen.getByText("تاريخ السعر غير موثّق")).toBeTruthy();
});

test("dates a legacy snapshot only from the final daily chart point for the same symbol and price", () => {
    expect(quoteTableTitle(legacy)).toContain("2026-12-17");
    expect(quoteForStock([legacy], "ABUK.CA", "٦٨٫٩٠ ج.م")?.session_date).toBe("2026-12-17");
    expect(quoteForStock([legacy], "FWRY", 68.9)).toBeUndefined();
    expect(quoteTableTitle({ ...legacy, title: "تقرير المحفظة" })).toContain("2026-12-19");
});

test("dates comparison headers only when every displayed close has the same proven date", () => {
    const comparison = {
        title: "مقارنة الأسهم الفنية والمالية",
        data_time: "2026-12-19",
        headers: ["المعيار", "أبو قير (ABUK)", "فوري (FWRY)"],
        rows: [["السعر الحالي", "68.9 ج.م", "17.9 ج.م"]],
        stock_quotes: [stored, { ...stored, symbol: "FWRY", close: 17.9 }],
    };
    expect(quoteTableTitle(comparison)).toContain("2026-12-17");
    expect(quoteForStock([comparison], "FWRY", 17.9)?.session_date).toBe("2026-12-17");
    expect(quoteTableTitle({ ...comparison, rows: [["السعر الحالي", "68.9 ج.م", "17 ج.م"]] })).toBe(comparison.title);
    expect(quoteTableTitle({ ...comparison, stock_quotes: [stored, { ...provider, symbol: "FWRY", close: 17.9 }] }))
        .toBe(comparison.title);
});


test("chat renderer shows the same proven date in the stock card, table, and copied answer", () => {
    const content = "```json\n" + JSON.stringify([{ type: "stock_card", symbol: "ABUK", nameAr: "أبو قير", price: 68.9 }]) + "\n```";
    const clipboard = jest.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: clipboard } });
    const { getByTitle } = render(<FormattedChatMessage role="assistant" content={content}
        tables={[{ ...legacy, id: "table_123", stock_quote: stored }]} />);
    expect(screen.getByText("إغلاق محفوظ · 2026-12-17")).toBeTruthy();
    expect(screen.getByText(`${legacy.title} (2026-12-17)`)).toBeTruthy();
    fireEvent.click(getByTitle("نسخ الرد"));
    expect(String(clipboard.mock.calls[0]?.[0])).toContain("(2026-12-17)");
    expect(String(clipboard.mock.calls[0]?.[0])).not.toContain("(2026-12-19)");
});
