/** @jest-environment jsdom */
import React from "react";
import { render, screen } from "@testing-library/react";
import "@testing-library/jest-dom";
import { FormattedChatMessage } from "../FormattedChatMessage";
import { ComparisonMirrorCard } from "../StockVisuals";

jest.mock("next/navigation", () => ({ useRouter: () => ({ push: jest.fn() }) }));

test("mobile prose keeps each complete ticker quote in a single LTR isolation, honors numbered markers, and keeps links", () => {
    const content = "1) **مصائد دببة:** SAIB 3.03$ (+19.76%)، AMER 3.91 (+3.71%)، HELI 6.38 (+0.63%)، ORAS 736.03 (+0.92%)، ACGC 13.58 (−0.66%)، ELEC 1.61 (+3.87%)، UPMS 9.00 (−0.99%)، OCPH 176.27 (−0.01%).\n2. **مصائد ثيران:** APSW 7.50 (+1.35%)، SPIN 15.39 (+1.99%)، ZEOT 13.00 (−0.61%).\n3. English explanation.\n4. [SAIB](/stocks/SAIB)";
    const { container } = render(<FormattedChatMessage role="assistant" content={content} />);
    for (const quote of ["SAIB 3.03$ (+19.76%)", "AMER 3.91 (+3.71%)", "ACGC 13.58 (−0.66%)", "APSW 7.50 (+1.35%)", "SPIN 15.39 (+1.99%)", "ZEOT 13.00 (−0.61%)"]) {
        const el = screen.getByText(quote);
        expect(el.tagName).toBe("BDI");
        expect(el).toHaveAttribute("dir", "ltr");
        expect(el.className).not.toMatch(/border|bg-/);
        expect(el.closest("div[dir=rtl]")).toBeTruthy();
    }
    expect(screen.getByText("1)")).toHaveAttribute("dir", "ltr");
    expect(screen.getByText("English").closest("div[dir=ltr]")).toBeTruthy();
    expect(screen.getByRole("link", { name: "SAIB" })).toHaveAttribute("href", "/stocks/SAIB");
    expect(container.querySelector("bdi[dir=ltr]")).toBeTruthy();
});

test("comparison retains the paired values and responsive metric row", () => {
    const { container } = render(<ComparisonMirrorCard stocks={[
        { symbol: "AMER", close: 3.91, resistance_1: 4.26, rsi_14: 48 },
        { symbol: "SAIB", close: 3.03, resistance_1: 3.46, rsi_14: 60 },
    ]} />);
    expect(screen.getByTestId("comparison-mirror-card")).toBeInTheDocument();
    expect(screen.getByText("48.0 AMER")).toBeInTheDocument();
    expect(screen.getByText("SAIB 60.0")).toBeInTheDocument();
    expect(container.querySelector(".sm\\:flex-row")).toBeTruthy();
});
