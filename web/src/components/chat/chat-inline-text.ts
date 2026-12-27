// Presentation only: never infer intent, change numbers, or rewrite response text.
export type ChatInlinePart = { text: string; kind: "text" | "latin" | "number" | "quote" };

const digits = "[0-9٠-٩۰-۹]";
const decimal = `${digits}+(?:[,.٬٫]${digits}+)*`;
const sign = "(?:[+−–-][ \\t]*)?";
const currency = "(?:USD|EGP|SAR|AED|QAR|\\$|ج\\.م|ر\\.س|د\\.إ|ر\\.ق|جنيه|دولار)";
const amount = `${sign}(?:${currency}[ \\t]*)?${decimal}(?:[ \\t]*(?:[%٪]|x|×|${currency}))?`;
const signedPercent = `[+−–-]?[ \\t]*${decimal}[ \\t]*[%٪]`;
const ticker = "[A-Z]{2,10}(?:[0-9]{1,4})?(?:\\.[A-Z]{2,3})?";
const clockOrDate = `${digits}{1,4}(?:[:/–-]${digits}{1,4}){1,2}`;
const quote = `${ticker}[ \\t]+${amount}[ \\t]*\\([ \\t]*${signedPercent}[ \\t]*\\)`;
const tokenPattern = new RegExp(
    `(?<quote>(?<![A-Za-z0-9_])${quote})(?![A-Za-z0-9_])|(?<number>\\([ \\t]*${signedPercent}[ \\t]*\\)|(?<![A-Za-z0-9_])(?:${clockOrDate}|${amount}))(?![A-Za-z0-9_])|(?<latin>\\b[A-Za-z][A-Za-z0-9_]*(?:\\.[A-Za-z]{2,3})?\\b)`,
    "gu",
);

export function splitChatInlineText(text: string): ChatInlinePart[] {
    const parts: ChatInlinePart[] = [];
    let offset = 0;
    for (const match of text.matchAll(tokenPattern)) {
        const start = match.index ?? 0;
        if (start > offset) parts.push({ text: text.slice(offset, start), kind: "text" });
        const kind = match.groups?.quote ? "quote" : match.groups?.number ? "number" : "latin";
        parts.push({ text: match[0], kind });
        offset = start + match[0].length;
    }
    if (offset < text.length) parts.push({ text: text.slice(offset), kind: "text" });
    return parts;
}

// Explicit paragraph direction is needed because browsers exclude bdi descendants
// when resolving dir="auto"; otherwise an all-English reply could inherit RTL.
export function chatLineDirection(text: string): "rtl" | "ltr" {
    const firstLetter = text.match(/\p{L}/u)?.[0];
    return !firstLetter || /[\p{Script=Arabic}\p{Script=Hebrew}]/u.test(firstLetter) ? "rtl" : "ltr";
}
