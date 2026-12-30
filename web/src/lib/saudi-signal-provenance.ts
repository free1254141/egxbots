export const SAUDI_MEDIUM_PROVENANCE_COLUMN = "rich_details->recommendation_source->>kind";
export const SAUDI_MEDIUM_PUBLISHED_KIND = "saudi_live_published";
export const SAUDI_FAST_PUBLICATION_BASIS = "telegram_provider_acceptance_not_customer_fills";
export const SAUDI_RESEARCH_BASIS = "historical_simulation_not_published";

export type SaudiResearchSummary = {
  performance_basis: typeof SAUDI_RESEARCH_BASIS;
  as_of?: string | null;
  total_closed?: number | null;
  counted_closed?: number | null;
  win_rate_pct?: number | null;
  avg_return_pct?: number | null;
  profit_factor?: number | null;
  net_avg_return_pct?: number | null;
  net_profit_factor?: number | null;
  slippage_pct?: number | null;
};
