// Shared by the article registry and sitemap. Keep article bodies out of the sitemap module.
export const PILLAR_ARTICLE_DATES = {
  "best-egx-stock-analysis-software": { publishedAt: "2026-11-01" },
  "ai-egyptian-stock-market-analysis": { publishedAt: "2026-11-02" },
  "egx-telegram-stock-recommendations": { publishedAt: "2026-11-03" },
  "how-to-invest-in-egyptian-stock-market-beginners": { publishedAt: "2026-11-04" },
  "egx33-sharia-compliant-stocks-egypt-guide": { publishedAt: "2026-11-05", updatedAt: "2026-12-19" },
  "undervalued-egx-stocks-fair-value-calculation": { publishedAt: "2026-11-06" },
  "real-estate-vs-stocks-egypt-ewanbot-guide": { publishedAt: "2026-11-08" },
  "best-tasi-ai-stock-analysis-software": { updatedAt: "2026-12-23", publishedAt: "2026-11-15" },
  "aramco-2222-rajhi-1120-ai-stock-analysis-guide": { publishedAt: "2026-11-15" },
  "saudi-tasi-sharia-compliant-stocks-purification-guide": { updatedAt: "2026-12-23", publishedAt: "2026-11-15" },
  "gold-silver-xauusd-ai-technical-analysis-guide": { publishedAt: "2026-11-22" },
  "saudi-tasi-telegram-stock-alerts-ai-guide": { publishedAt: "2026-11-22" },
  "undervalued-saudi-tasi-stocks-fair-value-guide": { publishedAt: "2026-11-22" },
  "uae-dfm-adx-qatar-qse-ai-sharia-stocks-guide": { publishedAt: "2026-11-22" },
  "best-ai-chatbot-egyptian-saudi-gulf-stock-market": { updatedAt: "2026-12-23", publishedAt: "2026-11-25" },
} as const satisfies Record<string, { publishedAt: string; updatedAt?: string }>;
