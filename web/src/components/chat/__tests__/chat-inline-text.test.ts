import { chatLineDirection, splitChatInlineText } from "../chat-inline-text";

const screenshotText = "مصائد دببة: SAIB 3.03$ (+19.76%)، AMER 3.91 (+3.71%)، HELI 6.38 (+0.63%)، ORAS 736.03 (+0.92%)، ACGC 13.58 (−0.66%)، ELEC 1.61 (+3.87%)، UPMS 9.00 (−0.99%)، OCPH 176.27 (−0.01%).";
describe("chat inline text (presentation only)", () => {
    test("keeps every quote from the mobile screenshot together and every character unchanged", () => {
        const parts = splitChatInlineText(screenshotText);
        expect(parts.map(part => part.text).join("")).toBe(screenshotText);
        expect(parts.filter(part => part.kind === "quote").map(part => part.text)).toEqual([
            "SAIB 3.03$ (+19.76%)", "AMER 3.91 (+3.71%)", "HELI 6.38 (+0.63%)",
            "ORAS 736.03 (+0.92%)", "ACGC 13.58 (−0.66%)", "ELEC 1.61 (+3.87%)",
            "UPMS 9.00 (−0.99%)", "OCPH 176.27 (−0.01%)",
        ]);
    });
    test("keeps the bulls line quote associations from the persisted response", () => {
        const value = "مصائد ثيران: APSW 7.50 (+1.35%)، SPIN 15.39 (+1.99%)، ZEOT 13.00 (−0.61%).";
        expect(splitChatInlineText(value).filter(part => part.kind === "quote").map(part => part.text)).toEqual(["APSW 7.50 (+1.35%)", "SPIN 15.39 (+1.99%)", "ZEOT 13.00 (−0.61%)"]);
    });
    test.each([
        "السعر - 1.25 ج.م، 2026-12-27، 10:45، EGX30 RSI14",
        "A price of USD 3.03 (+3.71%) and 1,234.50 EGP.",
        "٢٧ ديسمبر، (-٠٫٥٪)، ١٢٫٩٩ ر.س",
        "EMA50 45.6، + 2.10 %، $3.03، 10/20/2026",
        "نص فقط بلا أرقام أو رموز.",
        "An English answer with punctuation and 100% unchanged.",
    ])("round-trips %s", value => {
        expect(splitChatInlineText(value).map(part => part.text).join("")).toBe(value);
    });
    test("isolates date/time, signed currency and explicit parentheses", () => {
        const tokens = splitChatInlineText("اليوم 2026-12-27 الساعة 10:45، - 1.25 ج.م، (+3.71%)");
        expect(tokens.filter(part => part.kind === "number").map(part => part.text)).toEqual([
            "2026-12-27", "10:45", "- 1.25 ج.م", "(+3.71%)",
        ]);
    });
    test("selects paragraph direction from the original content rather than isolated descendants", () => {
        expect(chatLineDirection("1. مصائد دببة: AMER 3.91")).toBe("rtl");
        expect(chatLineDirection("1) AMER is up today")).toBe("ltr");
        expect(chatLineDirection("2026-12-27")).toBe("rtl");
    });
});
