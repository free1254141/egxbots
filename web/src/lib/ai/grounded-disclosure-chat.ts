/** Server-side rollout shared with the HF Python EGX chat. */
export const groundedDisclosureChatEnabled = () =>
    process.env.EGX_GROUNDED_DISCLOSURES_CHAT === "verified";

export const VERIFIED_DISCLOSURE_CHAT_COLUMNS = "id,symbol,company_name,disclosure_type,disclosure_date,title,ai_summary,action_type,stake_before,stake_after,party_name,party_role,metadata";

const officialHosts = new Set(["egx.com.eg", "www.egx.com.eg", "beta.egx.com.eg", "apigateway.adx.ae"]);

/** Match the grounded source allowlist; use the raw authority so default
 * ports or empty credentials cannot disappear during URL normalization. */
export function isOfficialDisclosureChatSource(value: unknown): value is string {
    if (typeof value !== "string" || !value || value.length > 1000 || /[\\\s#]/.test(value)) return false;
    const match = /^https:\/\/([^/?#]+)([^?#]*)/i.exec(value);
    if (!match) return false;
    const [, authority, path] = match;
    const host = authority.toLowerCase();
    if (!officialHosts.has(host)) return false;
    return host === "apigateway.adx.ae"
        ? path.startsWith("/adx/cdn/1.0/content/download/") && /\/[0-9]+$/.test(path)
        : path.toLowerCase().endsWith(".pdf");
}

const record = (value: unknown): Record<string, unknown> | null =>
    value && typeof value === "object" && !Array.isArray(value)
        ? value as Record<string, unknown>
        : null;

export function projectVerifiedDisclosureForChat(value: unknown) {
    const row = record(value);
    if (!row) return null;
    const grounding = record(record(row.metadata)?.grounded_disclosure);
    if (grounding?.status !== "verified") return null;
    const sourceUrl = grounding.source_url;
    if (!isOfficialDisclosureChatSource(sourceUrl)) return null;

    const facts = record(grounding.facts) || record(grounding.evidence) || {};
    const evidence = Object.fromEntries(Object.entries(facts).slice(0, 16).flatMap(([key, value]) => {
        const citation = record(value);
        return citation ? [[key, {
            page: citation.page,
            quote: typeof citation.quote === "string" ? citation.quote.slice(0, 700) : "",
        }]] : [];
    }));
    return {
        id: row.id,
        symbol: row.symbol,
        company_name: row.company_name,
        date: row.disclosure_date,
        type: row.disclosure_type,
        title: row.title,
        action: row.action_type,
        shares: grounding.transaction_status === "executed" && grounding.unit === "shares"
            ? grounding.quantity
            : null,
        party: row.party_name,
        role: row.party_role,
        stake_before: row.stake_before,
        stake_after: row.stake_after,
        ai_summary: row.ai_summary,
        source_url: sourceUrl,
        transaction_status: grounding.transaction_status,
        transaction_date: grounding.transaction_date,
        quantity: grounding.quantity,
        unit: grounding.unit,
        evidence,
    };
}
