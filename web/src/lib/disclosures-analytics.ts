/**
 * web/src/lib/disclosures-analytics.ts
 *
 * Core analytical engine for EGX Disclosures and Smart Money Intelligence:
 * 1. Computes Insider VWAP (Volume-Weighted Average Price) per symbol.
 * 2. Compares Current Market Price vs Insider Cost to calculate discount/premium.
 * 3. Builds Smart Money Liquidity Heatmap metrics (Net Flow EGP, volume, buy/sell streak).
 * 4. Extracts and groups Major Shareholders / Article 30 structures (Founders, 5%+ stakes, Free Float).
 */

export interface EventRealityCheck {
  code: "institutional_confirmation" | "sell_the_news" | "quiet_absorption" | "confirmed_selloff" | "neutral_watch" | string;
  tone: "positive" | "warning" | "negative" | "neutral" | string;
  polarity?: string;
  label_ar: string;
  label_en: string;
  change_pct?: number;
  r_vol?: number | null;
  summary_ar: string;
  summary_en: string;
}

export interface GroundedDisclosure {
  status: "verified" | "needs_review";
  transaction_status?: "executed" | "planned" | "requested" | "cancelled" | "not_applicable" | null;
  transaction_date?: string | null;
  quantity?: number | null;
  unit?: "shares" | "egp" | "percent" | null;
  source_url?: string | null;
  announcement_id?: string | null;
  mirror_url?: string | null;
  mirror_source?: string | null;
  fetched_via?: string | null;
  facts?: Record<string, unknown>;
  evidence?: Record<string, { page: number; quote: string; value: unknown }>;
}

export interface DisclosureItem {
  id: string;
  symbol: string | null;
  company_name: string;
  disclosure_type: string;
  disclosure_date: string;
  title: string;
  raw_content?: string | null;
  ai_summary: string;
  sentiment: "bullish" | "bearish" | "neutral" | string;
  action_type: string | null;
  shares_count: number | null;
  stake_before?: number | null;
  stake_after?: number | null;
  party_name: string | null;
  party_role: string | null;
  source_url: string | null;
  reality_check?: EventRealityCheck | null;
  metadata?: {
    key_takeaway?: string;
    free_float_before?: number;
    free_float_after?: number;
    session?: string;
    execution_price?: number;
    grounded_disclosure?: GroundedDisclosure;
  };
}

export type DisclosureRecord = DisclosureItem;

function eligibleForExecutionTotals(item: Pick<DisclosureItem, "metadata" | "source_url">): boolean {
  const grounding = item.metadata?.grounded_disclosure;
  return !grounding || (grounding.status === "verified" && grounding.transaction_status === "executed" && disclosureSourceUrl(item) != null);
}

function executedShares(item: DisclosureItem): number {
  if (!eligibleForExecutionTotals(item)) return 0;
  const grounding = item.metadata?.grounded_disclosure;
  if (!grounding) return Math.abs(item.shares_count || 0);
  const quantity = grounding.quantity;
  return grounding.unit === "shares" && typeof quantity === "number" && Number.isSafeInteger(quantity) && quantity > 0
    ? quantity
    : 0;
}

export function countedDisclosureSide(item: Pick<DisclosureItem, "metadata" | "action_type" | "sentiment" | "source_url">, side: "buy" | "sell"): boolean {
  if (item.metadata?.grounded_disclosure) {
    return eligibleForExecutionTotals(item) && item.action_type === side;
  }
  return item.action_type === side || item.sentiment === (side === "buy" ? "bullish" : "bearish");
}

export function disclosureExecutionValue(item: DisclosureItem, lastPrice: number): number | null {
  const shares = executedShares(item);
  const price = executionPrice(item, lastPrice);
  return shares > 0 && price != null && price > 0 ? shares * price : null;
}

export function recordedExecutionPrice(item: Pick<DisclosureItem, "metadata" | "source_url">): number | null {
  if (!eligibleForExecutionTotals(item)) return null;
  const recorded = item.metadata?.execution_price;
  return typeof recorded === "number" && Number.isFinite(recorded) && recorded > 0 ? recorded : null;
}

function roundCostPrice(value: number): number {
  return value > 0 && value < 1 ? Number(value.toFixed(4)) : Number(value.toFixed(2));
}

export function executionPrice(item: DisclosureItem, lastPrice: number): number | null {
  if (!eligibleForExecutionTotals(item)) return null;
  const recorded = recordedExecutionPrice(item);
  if (recorded != null) return recorded;
  if (item.metadata?.grounded_disclosure) return null;
  return lastPrice > 0 ? lastPrice : 1;
}

const OFFICIAL_DISCLOSURE_HOSTS = new Set(["egx.com.eg", "www.egx.com.eg", "beta.egx.com.eg", "apigateway.adx.ae"]);

export function officialDisclosureSource(value: string | null | undefined): string | null {
  if (!value || value.length > 1000 || value !== value.trim() || value.includes("#") || value.includes("\\")) return null;
  try {
    // Compare the raw authority as well: URL normalizes away the default port.
    const authority = /^https:\/\/([^/?#]+)/i.exec(value)?.[1].toLowerCase();
    const url = new URL(value);
    if (url.protocol !== "https:" || !authority || !OFFICIAL_DISCLOSURE_HOSTS.has(authority) || url.host !== authority) return null;
    const officialPath = authority === "apigateway.adx.ae"
      ? /^\/adx\/cdn\/1\.0\/content\/download\/(?:[^/]+\/)*[0-9]+$/.test(url.pathname)
      : url.pathname.toLowerCase().endsWith(".pdf");
    return officialPath ? url.href : null;
  } catch {
    return null;
  }
}

export function disclosureSourceUrl(item: Pick<DisclosureItem, "metadata" | "source_url">): string | null {
  const grounding = item.metadata?.grounded_disclosure;
  if (!grounding) return item.source_url;
  return officialDisclosureSource(grounding.source_url ?? item.source_url);
}

export function groundedDisclosureDisplay(item: DisclosureItem, isAr: boolean) {
  const grounding = item.metadata?.grounded_disclosure;
  const sourceUrl = disclosureSourceUrl(item);
  if (grounding?.status !== "verified" || !sourceUrl) return null;
  const units = isAr ? { shares: "سهم", egp: "جنيه مصري", percent: "%" } : { shares: "shares", egp: "EGP", percent: "%" };
  const labels = isAr
    ? { executed: "تم التنفيذ", planned: "مخطط", requested: "طلب", cancelled: "ملغى", not_applicable: "لا ينطبق" }
    : { executed: "Executed", planned: "Planned", requested: "Requested", cancelled: "Cancelled", not_applicable: "Not applicable" };
  const quantity = grounding.quantity;
  const unit = grounding.unit;
  const formatted = typeof quantity === "number" && Number.isFinite(quantity) && quantity >= 0 && unit && units[unit]
    ? Number(quantity).toLocaleString(isAr ? "ar-EG" : "en-GB", { maximumFractionDigits: 8 }) + " " + units[unit]
    : null;
  return {
    statusLabel: (grounding.transaction_status && labels[grounding.transaction_status]) || (isAr ? "حالة العملية غير محددة" : "Transaction status unspecified"),
    transactionDate: grounding.transaction_date,
    publicationDate: item.disclosure_date,
    quantity: formatted,
    sourceUrl,
    quantityPage: Number.isSafeInteger(grounding.evidence?.quantity?.page) && (grounding.evidence?.quantity?.page ?? 0) > 0 ? grounding.evidence?.quantity?.page : null,
  };
}

interface _UnusedDisclosureRecord {
  id: string;
  symbol: string | null;
  company_name: string;
  disclosure_type: string;
  disclosure_date: string;
  title: string;
  raw_content?: string | null;
  ai_summary: string;
  sentiment: "bullish" | "bearish" | "neutral" | string;
  action_type: string | null;
  shares_count: number | null;
  stake_before?: number | null;
  stake_after?: number | null;
  party_name: string | null;
  party_role: string | null;
  source_url: string | null;
  metadata?: {
    key_takeaway?: string;
    free_float_before?: number;
    free_float_after?: number;
    session?: string;
    execution_price?: number;
  };
}

export interface SymbolPriceInfo {
  close: number;
  change_pct?: number;
  market_cap?: number;
  total_shares?: number;
}

export type TimeframePeriod = "all" | "today" | "yesterday" | "3d" | "7d" | "14d" | "30d" | "90d";

export interface SectorDefinition {
  id: string;
  label_ar: string;
  label_en: string;
  symbols: string[];
}

export const EGX_SECTORS: SectorDefinition[] = [
  {
    id: "all",
    label_ar: "جميع القطاعات",
    label_en: "All Sectors",
    symbols: [],
  },
  {
    id: "banking_finance",
    label_ar: "بنوك وخدمات مالية",
    label_en: "Banks & Financial Services",
    symbols: [
      "COMI", "HRHO", "PRMH", "NAHO", "CCAP", "CICH", "CIEB", "EGBE", "FAIT", "ADIB",
      "SAUD", "SAIB", "QNBE", "HDBK", "EXPA", "BTFH", "CNFN", "OFH", "EHDR", "GPIM",
      "ZMID", "AALR", "ICID", "DCRC", "SEIG", "PRDC", "TYCN", "VALU", "UNIT", "ADRI",
      "ACAP", "AIH", "AFDI", "ANFI", "ASPI", "ATLC", "BONY", "CANA", "COPR", "EALR",
      "EASB", "EMFD", "ELSH", "EIUD", "ELKA", "GPPL", "GRCA", "ICLE", "KRDI", "KWIN",
      "FIRE", "ARAB", "ODIN", "EBSC", "DEIN", "BINV", "AMIA", "AIDC", "FAITA", "VLMR",
      "SEIGA", "CPME", "TWSA", "DAPH"
    ],
  },
  {
    id: "real_estate",
    label_ar: "عقارات وتشييد ومقاولات",
    label_en: "Real Estate & Construction",
    symbols: [
      "TMGH", "PHDC", "DSCW", "ACRO", "SMCR", "SCCD", "AGIG", "AIND", "PHTV", "MHOT",
      "HELI", "ORHD", "AMER", "ROTO", "SDTI", "TALM", "IDRE", "MASR", "MAAL", "RTVC",
      "RREI", "UTOP", "EITP", "CIRA", "MENA", "NARE", "NCCW", "OBRI", "RMTV", "SPHT",
      "SMPP", "UBEE", "WKOL", "CAED", "CCRS", "GOCO", "GGCC", "GIHD", "ELWA", "MPRC",
      "TOUR", "ORAS", "HBCO", "OCDI", "EGSA"
    ],
  },
  {
    id: "chemicals_fertilizers",
    label_ar: "أسمدة وبتروكيماويات وكيماويات",
    label_en: "Fertilizers & Petrochemicals",
    symbols: [
      "MFPC", "ABUK", "FERC", "ICFC", "AMOC", "SKPC", "EFIC", "RKAZ", "EPPK", "BIDI",
      "MPCO", "AIVCB", "APSW", "EGCH", "NEDA", "PACH", "IFAP", "ISMA", "KZPC", "MOSC",
      "SCFM", "EPCO", "POUL", "ZEOT", "APPC", "MEPA", "WCDF", "UNIP", "MEGM", "SUGR",
      "MICH", "MILS", "NCGC", "RAKT", "SNFC", "SPIN", "UEFM", "WATP", "ACGC", "CEFM",
      "ELNA", "GTWL"
    ],
  },
  {
    id: "industrial_manufacturing",
    label_ar: "صناعة وتصنيع وموارد أساسية",
    label_en: "Industrial Goods & Materials",
    symbols: [
      "SWDY", "EEII", "MTIE", "ORWE", "ACAMD", "AMII", "IEEC", "EGAL", "IRON", "CERA",
      "FNAR", "TORA", "SUCE", "SVCE", "INEG", "ISMQ", "ALUM", "ENGC", "GDWA", "ALEX",
      "LCSW", "ARCC", "CRST", "ELEC", "RUBX", "ARVA", "ATQA", "AREH", "ASCM", "ECAP",
      "MCQE", "MBSC", "SMFR", "ESRS", "IRAX", "SCEM", "NDRL"
    ],
  },
  {
    id: "telecom_tech",
    label_ar: "اتصالات وتكنولوجيا ومدفوعات",
    label_en: "Telecom & Technology",
    symbols: ["ETEL", "FWRY", "RAYA", "EFIH", "FTNS", "AMPI", "VERT", "DGTZ", "GTHE", "OIH"],
  },
  {
    id: "healthcare_pharma",
    label_ar: "رعاية صحية وأدوية",
    label_en: "Healthcare & Pharma",
    symbols: [
      "ISPH", "ADCI", "AMES", "RMDA", "CLHO", "UPMS", "MIPH", "CPCI", "MPCI", "PHAR",
      "OCPH", "MCRO", "NIPH", "SIPC", "SPMD", "AXPH", "PHGC"
    ],
  },
  {
    id: "consumer_food",
    label_ar: "أغذية ومحاصيل واستهلاكي",
    label_en: "Consumer & Food",
    symbols: [
      "UFMH", "GTEX", "DOMT", "JUFO", "EAST", "EDFM", "IBCT", "BIGP", "CFGH", "BIOC",
      "INFI", "EFID", "KABO", "GOUR", "GSSC", "PRCL", "ADPC", "AJWA", "OLFI", "AFMC",
      "COSG", "MBEG"
    ],
  },
  {
    id: "energy_utilities",
    label_ar: "طاقة ومرافق ونقل",
    label_en: "Energy & Utilities",
    symbols: ["TAQA", "EGAS", "EGTS", "CSAG", "ETRS", "ALCN", "KORA"],
  },
];

export function getSymbolSector(symbol: string): { id: string; ar: string; en: string } {
  if (!symbol) return { id: "other", ar: "سوق عام", en: "General Market" };
  const upper = symbol.toUpperCase();
  for (const sec of EGX_SECTORS) {
    if (sec.id === "all") continue;
    if (sec.symbols.includes(upper)) {
      return { id: sec.id, ar: sec.label_ar, en: sec.label_en };
    }
  }
  return { id: "other", ar: "سوق عام", en: "General Market" };
}

export function filterDisclosuresByTimeframeAndSector(
  disclosures: DisclosureRecord[],
  timeframe: TimeframePeriod,
  sector: string,
  referenceDate?: string
): DisclosureRecord[] {
  let filtered = disclosures;

  // 1. Timeframe filter
  if (timeframe !== "all" && filtered.length > 0) {
    const latestDateStr =
      referenceDate ||
      filtered.reduce((max, d) => {
        return !max || (d.disclosure_date && d.disclosure_date > max)
          ? d.disclosure_date
          : max;
      }, "");

    if (latestDateStr) {
      // Find all unique dates descending to accurately determine "yesterday" (the previous trading session)
      const uniqueDates = Array.from(
        new Set(filtered.map((d) => d.disclosure_date).filter(Boolean))
      ).sort((a, b) => b.localeCompare(a));

      const yesterdayDateStr = uniqueDates.length > 1 ? uniqueDates[1] : null;
      const latestTime = new Date(latestDateStr).getTime();

      filtered = filtered.filter((d) => {
        if (!d.disclosure_date) return false;
        if (timeframe === "today") {
          return d.disclosure_date === latestDateStr;
        }
        if (timeframe === "yesterday") {
          return yesterdayDateStr ? d.disclosure_date === yesterdayDateStr : false;
        }
        const itemTime = new Date(d.disclosure_date).getTime();
        const diffDays = Math.max(0, (latestTime - itemTime) / (1000 * 60 * 60 * 24));

        if (timeframe === "3d") return diffDays <= 3;
        if (timeframe === "7d") return diffDays <= 7;
        if (timeframe === "14d") return diffDays <= 14;
        if (timeframe === "30d") return diffDays <= 30;
        if (timeframe === "90d") return diffDays <= 90;
        return true;
      });
    }
  }

  // 2. Sector filter
  if (sector && sector !== "all") {
    const secDef = EGX_SECTORS.find((s) => s.id === sector);
    if (secDef && secDef.symbols.length > 0) {
      const allowed = new Set(secDef.symbols.map((s) => s.toUpperCase()));
      filtered = filtered.filter((d) => {
        const sym = d.symbol ? d.symbol.toUpperCase() : null;
        return sym && allowed.has(sym);
      });
    }
  }

  return filtered;
}

export interface InsiderMetric {
  symbol: string;
  company_name: string;
  sector?: { id: string; ar: string; en: string };
  current_price: number;
  change_pct: number;
  market_cap?: number;
  total_shares?: number;
  insider_vwap: number;
  discount_pct: number; // Negative means trading below insider cost (undervalued vs insider)
  total_buy_shares: number;
  total_sell_shares: number;
  net_shares: number;
  total_buy_value_egp: number;
  total_sell_value_egp: number;
  net_value_egp: number;
  buy_count: number;
  sell_count: number;
  streak: number; // Positive for buy streak, negative for sell streak
  action_bias: "accumulating" | "distributing" | "neutral";
  last_action_date: string;
}

export interface HeatmapItem {
  symbol: string;
  company_name: string;
  sector?: { id: string; ar: string; en: string };
  net_value_egp: number;
  abs_value_egp: number;
  volume: number;
  action_bias: "accumulating" | "distributing" | "neutral";
  insider_vwap: number;
  current_price: number;
  discount_pct: number;
  buy_count: number;
  sell_count: number;
  weight: number; // 1 to 5 for relative box sizing
}

export interface CostComparisonItem {
  symbol: string;
  company_name: string;
  sector?: { id: string; ar: string; en: string };
  insider_vwap: number;
  current_price: number;
  discount_pct: number;
  price_diff_pct: number; // Negative = below insider cost (discount), Positive = above insider cost (still held)
  is_below_cost: boolean;
  shares_accumulated: number;
  buy_value_egp: number;
  buy_count: number;
  sell_count: number;
  last_action_date: string;
}

export interface FlowDistribution {
  total_buy_value_egp: number;
  total_sell_value_egp: number;
  net_value_egp: number;
  buy_ratio_pct: number;
  sell_ratio_pct: number;
  total_companies_tracked: number;
}

export interface MajorShareholderEntry {
  party_name: string;
  party_role: string;
  stake_before: number | null;
  stake_after: number | null;
  change_direction: "increase" | "decrease" | "unchanged";
  change_amount_pct: number;
  disclosure_date: string;
  source_url: string | null;
  title: string;
}

export interface CompanyOwnershipStructure {
  symbol: string;
  company_name: string;
  sector?: { id: string; ar: string; en: string };
  shareholders: MajorShareholderEntry[];
  free_float_pct?: number;
  total_shares?: number;
  free_float_shares?: number;
  free_float_market_cap_egp?: number;
  locked_shares?: number;
  locked_pct?: number;
  last_updated: string;
  source_url?: string | null;
}

export interface DisclosuresAnalyticsResult {
  symbolMetrics: Record<string, InsiderMetric>;
  heatmapItems: HeatmapItem[];
  costDiscountTop: CostComparisonItem[];
  flowDistribution: FlowDistribution;
  majorShareholders: CompanyOwnershipStructure[];
  executiveStats: {
    total_disclosures: number;
    total_accumulating_symbols: number;
    total_distributing_symbols: number;
    symbols_below_cost_count: number;
    net_insider_flow_egp: number;
  };
}

/**
 * Computes all analytics from raw disclosures and market prices.
 */
export function analyzeDisclosures(
  disclosures: DisclosureRecord[],
  priceMap: Record<string, SymbolPriceInfo>
): DisclosuresAnalyticsResult {
  const symbolMap: Record<
    string,
    {
      company_name: string;
      buys: { shares: number; price: number | null; date: string; recorded_price: boolean }[];
      sells: { shares: number; price: number | null; date: string; recorded_price: boolean }[];
      all_actions: { action: "buy" | "sell"; date: string }[];
    }
  > = {};

  const majorShareholderMap: Record<string, CompanyOwnershipStructure> = {};

  let totalDisclosuresCount = disclosures.length;

  for (const d of disclosures) {
    const sym = d.symbol ? d.symbol.toUpperCase() : null;
    const act = (d.action_type || "").toLowerCase();
    const dtype = (d.disclosure_type || "").toLowerCase();
    const shares = executedShares(d);

    // 1. Process Major Shareholders / Article 30 structures
    if (sym && (dtype === "major_shareholders" || d.stake_after != null || d.stake_before != null) &&
        (eligibleForExecutionTotals(d) || (d.metadata?.grounded_disclosure?.status === "verified" &&
          d.metadata.grounded_disclosure.transaction_status === "not_applicable" && disclosureSourceUrl(d) != null))) {
      if (!majorShareholderMap[sym]) {
        majorShareholderMap[sym] = {
          symbol: sym,
          company_name: d.company_name || sym,
          sector: getSymbolSector(sym),
          shareholders: [],
          free_float_pct: d.metadata?.free_float_after,
          last_updated: d.disclosure_date || "",
          source_url: disclosureSourceUrl(d),
        };
      }

      const before = d.stake_before != null ? Number(d.stake_before) : null;
      const after = d.stake_after != null ? Number(d.stake_after) : null;
      let changeDir: "increase" | "decrease" | "unchanged" = "unchanged";
      let diff = 0;

      if (before != null && after != null) {
        diff = Number((after - before).toFixed(3));
        if (diff > 0.001) changeDir = "increase";
        else if (diff < -0.001) changeDir = "decrease";
      }

      majorShareholderMap[sym].shareholders.push({
        party_name: d.party_name || "مساهم رئيسي",
        party_role: d.party_role || "مساهم رئيسي / مؤسس",
        stake_before: before,
        stake_after: after,
        change_direction: changeDir,
        change_amount_pct: Math.abs(diff),
        disclosure_date: d.disclosure_date,
        source_url: disclosureSourceUrl(d),
        title: d.title || "",
      });

      if (d.metadata?.free_float_after != null) {
        majorShareholderMap[sym].free_float_pct = d.metadata.free_float_after;
      }
    }

    // 2. Process Insider Trading Operations (Buys & Sells with verified share counts)
    if (!sym || (act !== "buy" && act !== "sell") || shares <= 0) {
      continue;
    }

    if (!symbolMap[sym]) {
      symbolMap[sym] = {
        company_name: d.company_name || sym,
        buys: [],
        sells: [],
        all_actions: [],
      };
    }

    const currentPriceInfo = priceMap[sym] || { close: 1.0, change_pct: 0 };
    const recordedPrice = recordedExecutionPrice(d);
    const estimatedPrice = executionPrice(d, currentPriceInfo.close);
    const actionDate = d.metadata?.grounded_disclosure?.transaction_date || d.disclosure_date;
    const recorded_price = recordedPrice != null;

    if (act === "buy") {
      symbolMap[sym].buys.push({ shares, price: estimatedPrice, date: actionDate, recorded_price });
      symbolMap[sym].all_actions.push({ action: "buy", date: actionDate });
    } else if (act === "sell") {
      symbolMap[sym].sells.push({ shares, price: estimatedPrice, date: actionDate, recorded_price });
      symbolMap[sym].all_actions.push({ action: "sell", date: actionDate });
    }
  }

  // 3. Compute per-symbol metrics (VWAP, Net Volume, Net Value, Discount)
  const symbolMetrics: Record<string, InsiderMetric> = {};
  const heatmapItems: HeatmapItem[] = [];
  const costDiscountTop: CostComparisonItem[] = [];

  let grandTotalBuyValue = 0;
  let grandTotalSellValue = 0;
  let pricedSymbolsCount = 0;
  let symbolsBelowCostCount = 0;
  let totalAccumulatingSymbols = 0;
  let totalDistributingSymbols = 0;

  for (const [sym, info] of Object.entries(symbolMap)) {
    const priceInfo = priceMap[sym] || { close: 0, change_pct: 0 };
    const curPrice = priceInfo.close;

    const totalBuyShares = info.buys.reduce((sum, b) => sum + b.shares, 0);
    const totalSellShares = info.sells.reduce((sum, s) => sum + s.shares, 0);

    const totalBuyValueEgp = info.buys.reduce((sum, b) => sum + b.shares * (b.price ?? 0), 0);
    const totalSellValueEgp = info.sells.reduce((sum, s) => sum + s.shares * (s.price ?? 0), 0);

    // Only trades whose per-share execution price is recorded in the filing
    // (metadata.execution_price) feed the market-wide flow totals and the
    // confirmed insider-cost comparison. Legacy rows without a recorded price
    // must never fall back to the live market price there.
    const recordedBuyValueEgp = info.buys.reduce(
      (sum, b) => sum + (b.recorded_price ? b.shares * (b.price ?? 0) : 0),
      0
    );
    const recordedSellValueEgp = info.sells.reduce(
      (sum, s) => sum + (s.recorded_price ? s.shares * (s.price ?? 0) : 0),
      0
    );
    grandTotalBuyValue += recordedBuyValueEgp;
    grandTotalSellValue += recordedSellValueEgp;
    if (recordedBuyValueEgp + recordedSellValueEgp > 0) {
      pricedSymbolsCount++;
    }

    const netShares = totalBuyShares - totalSellShares;
    const netValueEgp = totalBuyValueEgp - totalSellValueEgp;

    // Insider VWAP (Weighted by buy volume)
    const insiderVWAP = totalBuyShares > 0
      ? (info.buys.some((buy) => buy.price == null) ? 0 : totalBuyValueEgp / totalBuyShares)
      : (info.sells.some((sell) => sell.price == null) ? 0 : curPrice);

    // Discount percentage = (Current Price - VWAP) / VWAP * 100
    // If curPrice is 1.80 and VWAP is 2.00 -> discount is -10.0% (Opportunity!)
    let discountPct = 0;
    if (insiderVWAP > 0 && curPrice > 0) {
      discountPct = Number((((curPrice - insiderVWAP) / insiderVWAP) * 100).toFixed(1));
    }

    const hasRecordedPricing =
      info.buys.length > 0 && [...info.buys, ...info.sells].every((trade) => trade.recorded_price);
    const verifiedInsiderVWAP = hasRecordedPricing && totalBuyShares > 0 ? recordedBuyValueEgp / totalBuyShares : 0;
    let verifiedDiscountPct = 0;
    if (verifiedInsiderVWAP > 0 && curPrice > 0) {
      verifiedDiscountPct = Number((((curPrice - verifiedInsiderVWAP) / verifiedInsiderVWAP) * 100).toFixed(1));
    }

    const sec = getSymbolSector(sym);

    // Determine Action Bias & Streak
    let actionBias: "accumulating" | "distributing" | "neutral" = "neutral";
    if (netShares > 0) {
      actionBias = "accumulating";
      totalAccumulatingSymbols++;
    } else if (netShares < 0) {
      actionBias = "distributing";
      totalDistributingSymbols++;
    }

    // Sort actions by date to calculate current streak
    const sortedActions = [...info.all_actions].sort((a, b) => b.date.localeCompare(a.date));
    let streak = 0;
    if (sortedActions.length > 0) {
      const firstAction = sortedActions[0].action;
      for (const actItem of sortedActions) {
        if (actItem.action === firstAction) {
          streak += firstAction === "buy" ? 1 : -1;
        } else {
          break;
        }
      }
    }

    const lastActionDate = sortedActions.length > 0 ? sortedActions[0].date : "";

    // Retain verified stocks where insiders have positive net accumulated shares,
    // every trade has a recorded filing execution price, and no subsequent sell
    // disclosures cancelled out their accumulation.
    if (netShares > 0 && verifiedInsiderVWAP > 0) {
      const isBelowCost = verifiedDiscountPct < 0;
      if (isBelowCost) {
        symbolsBelowCostCount++;
      }
      costDiscountTop.push({
        symbol: sym,
        company_name: info.company_name,
        sector: sec,
        insider_vwap: roundCostPrice(verifiedInsiderVWAP),
        current_price: roundCostPrice(curPrice),
        discount_pct: Math.abs(verifiedDiscountPct),
        price_diff_pct: verifiedDiscountPct,
        is_below_cost: isBelowCost,
        shares_accumulated: netShares,
        buy_value_egp: Math.round(recordedBuyValueEgp - recordedSellValueEgp),
        buy_count: info.buys.length,
        sell_count: info.sells.length,
        last_action_date: lastActionDate,
      });
    }

    const metric: InsiderMetric = {
      symbol: sym,
      company_name: info.company_name,
      sector: sec,
      current_price: roundCostPrice(curPrice),
      change_pct: priceInfo.change_pct || 0,
      market_cap: priceInfo.market_cap,
      total_shares: priceInfo.total_shares,
      insider_vwap: roundCostPrice(verifiedInsiderVWAP),
      discount_pct: verifiedDiscountPct,
      total_buy_shares: totalBuyShares,
      total_sell_shares: totalSellShares,
      net_shares: netShares,
      total_buy_value_egp: totalBuyValueEgp,
      total_sell_value_egp: totalSellValueEgp,
      net_value_egp: netValueEgp,
      buy_count: info.buys.length,
      sell_count: info.sells.length,
      streak,
      action_bias: actionBias,
      last_action_date: lastActionDate,
    };

    symbolMetrics[sym] = metric;

    const absVal = Math.max(totalBuyValueEgp, totalSellValueEgp);
    heatmapItems.push({
      symbol: sym,
      company_name: info.company_name,
      sector: sec,
      net_value_egp: netValueEgp,
      abs_value_egp: absVal,
      volume: totalBuyShares + totalSellShares,
      action_bias: actionBias,
      insider_vwap: roundCostPrice(verifiedInsiderVWAP),
      current_price: roundCostPrice(curPrice),
      discount_pct: verifiedDiscountPct,
      buy_count: info.buys.length,
      sell_count: info.sells.length,
      weight: 1, // Will assign below based on rank
    });
  }

  // Assign Heatmap weights (1 to 5) based on absolute EGP transaction volume
  heatmapItems.sort((a, b) => b.abs_value_egp - a.abs_value_egp);
  const totalHeat = heatmapItems.length;
  heatmapItems.forEach((item, idx) => {
    if (totalHeat <= 4) {
      item.weight = 3;
    } else if (idx < Math.ceil(totalHeat * 0.2)) {
      item.weight = 5; // Top 20%
    } else if (idx < Math.ceil(totalHeat * 0.45)) {
      item.weight = 4;
    } else if (idx < Math.ceil(totalHeat * 0.75)) {
      item.weight = 3;
    } else {
      item.weight = 2;
    }
  });

  // Sort cost comparisons ascending by price_diff_pct (largest discount below insider cost first, then held positions above cost)
  costDiscountTop.sort((a, b) => a.price_diff_pct - b.price_diff_pct);

  // Flow Distribution summary
  const grandTotal = grandTotalBuyValue + grandTotalSellValue;
  const buyRatio = grandTotal > 0 ? Number(((grandTotalBuyValue / grandTotal) * 100).toFixed(1)) : 50;
  const sellRatio = grandTotal > 0 ? Number(((grandTotalSellValue / grandTotal) * 100).toFixed(1)) : 50;

  const flowDistribution: FlowDistribution = {
    total_buy_value_egp: grandTotalBuyValue,
    total_sell_value_egp: grandTotalSellValue,
    net_value_egp: grandTotalBuyValue - grandTotalSellValue,
    buy_ratio_pct: buyRatio,
    sell_ratio_pct: sellRatio,
    total_companies_tracked: pricedSymbolsCount,
  };

  // Enrich majorShareholder structures with mathematical free float and shares count
  for (const [sym, comp] of Object.entries(majorShareholderMap)) {
    const curPrice = priceMap[sym]?.close || 0;
    let totalShares = comp.total_shares || priceMap[sym]?.total_shares || 0;

    if (!totalShares) {
      for (const d of disclosures) {
        if (
          d.symbol?.toUpperCase() === sym &&
          d.shares_count &&
          d.stake_after &&
          Number(d.stake_after) > 0
        ) {
          const derived = Math.round(Math.abs(d.shares_count) / (Number(d.stake_after) / 100));
          if (derived > totalShares) totalShares = derived;
        }
      }
    }

    if (totalShares > 0) {
      comp.total_shares = totalShares;
      const ffPct = comp.free_float_pct ?? 25;
      comp.free_float_shares = Math.round(totalShares * (ffPct / 100));
      comp.locked_shares = Math.max(0, totalShares - comp.free_float_shares);
      comp.locked_pct = Number((100 - ffPct).toFixed(1));
      if (curPrice > 0) {
        comp.free_float_market_cap_egp = comp.free_float_shares * curPrice;
      }
    }
  }

  const majorShareholders = Object.values(majorShareholderMap);

  return {
    symbolMetrics,
    heatmapItems,
    costDiscountTop,
    flowDistribution,
    majorShareholders,
    executiveStats: {
      total_disclosures: totalDisclosuresCount,
      total_accumulating_symbols: totalAccumulatingSymbols,
      total_distributing_symbols: totalDistributingSymbols,
      symbols_below_cost_count: symbolsBelowCostCount,
      net_insider_flow_egp: grandTotalBuyValue - grandTotalSellValue,
    },
  };
}

export interface GroupedStockDisclosure {
  key: string;
  symbol: string | null;
  company_name: string;
  sector?: { id: string; ar: string; en: string };
  latest_date: string;
  items: DisclosureRecord[];

  // Net insider trading metrics in the period:
  has_insider_trades: boolean;
  total_buy_shares: number;
  total_sell_shares: number;
  net_shares: number;
  total_buy_value_egp: number;
  total_sell_value_egp: number;
  net_value_egp: number;
  trade_summary: {
    status: "net_accumulation" | "net_distribution" | "offset" | "none";
    message_ar: string;
    message_en: string;
  };

  // Consolidated sentiment & status:
  overall_sentiment: "bullish" | "bearish" | "neutral" | "mixed";
  sentiment_badge_ar: string;
  sentiment_badge_en: string;
  badge_color: "green" | "red" | "yellow" | "blue";
}

export function groupDisclosuresByStock(
  disclosures: DisclosureRecord[],
  priceMap: Record<string, SymbolPriceInfo> = {}
): GroupedStockDisclosure[] {
  const groups: Map<string, GroupedStockDisclosure> = new Map();

  for (const item of disclosures) {
    const sym = item.symbol ? item.symbol.toUpperCase().trim() : null;
    const isGenericCompany =
      !item.company_name ||
      item.company_name.trim() === "البورصة المصرية" ||
      item.company_name.trim() === "EGX";
    const groupKey = sym || (!isGenericCompany ? item.company_name.trim() : item.id);

    if (!groups.has(groupKey)) {
      groups.set(groupKey, {
        key: groupKey,
        symbol: sym,
        company_name: item.company_name || sym || "إفصاح عام",
        sector: sym ? getSymbolSector(sym) : undefined,
        latest_date: item.disclosure_date,
        items: [],
        has_insider_trades: false,
        total_buy_shares: 0,
        total_sell_shares: 0,
        net_shares: 0,
        total_buy_value_egp: 0,
        total_sell_value_egp: 0,
        net_value_egp: 0,
        trade_summary: { status: "none", message_ar: "", message_en: "" },
        overall_sentiment: "neutral",
        sentiment_badge_ar: "محايد / إداري",
        sentiment_badge_en: "Neutral",
        badge_color: "yellow",
      });
    }

    const group = groups.get(groupKey)!;
    group.items.push(item);
    if (item.disclosure_date && item.disclosure_date > group.latest_date) {
      group.latest_date = item.disclosure_date;
    }

    // Accumulate trades if buy/sell
    const act = (item.action_type || "").toLowerCase();
    const shares = executedShares(item);
    const priceInfo = sym && priceMap[sym] ? priceMap[sym] : { close: 1.0 };
    const execPrice = executionPrice(item, priceInfo.close);

    if (act === "buy" && shares > 0) {
      group.has_insider_trades = true;
      group.total_buy_shares += shares;
      group.total_buy_value_egp += shares * (execPrice ?? 0);
    } else if (act === "sell" && shares > 0) {
      group.has_insider_trades = true;
      group.total_sell_shares += shares;
      group.total_sell_value_egp += shares * (execPrice ?? 0);
    }
  }

  // Finalize net metrics & sentiment per group
  for (const group of groups.values()) {
    group.net_shares = group.total_buy_shares - group.total_sell_shares;
    group.net_value_egp = group.total_buy_value_egp - group.total_sell_value_egp;

    // Check trade offset logic: "عشان نحدث اذا كان فيه بيع الغى شراء معين او العكس وهكذا"
    if (group.has_insider_trades) {
      if (group.total_buy_shares > 0 && group.total_sell_shares > 0 && group.net_shares === 0) {
        group.trade_summary = {
          status: "offset",
          message_ar: "عمليات البيع عادلت الشراء بالكامل (الصافي = 0 سهم)",
          message_en: "Selling fully cancelled out buying (Net = 0 shares)",
        };
      } else if (group.net_shares > 0) {
        const offsetNote = group.total_sell_shares > 0
          ? ` (بعد خصم مبيعات ${group.total_sell_shares.toLocaleString()} سهم)`
          : "";
        group.trade_summary = {
          status: "net_accumulation",
          message_ar: `صافي تجميع إيجابي: +${group.net_shares.toLocaleString()} سهم${offsetNote}`,
          message_en: `Net Accumulation: +${group.net_shares.toLocaleString()} shares`,
        };
      } else if (group.net_shares < 0) {
        const offsetNote = group.total_buy_shares > 0
          ? ` (بعد خصم مشتريات ${group.total_buy_shares.toLocaleString()} سهم)`
          : "";
        group.trade_summary = {
          status: "net_distribution",
          message_ar: `صافي تخارج وتسييل: ${group.net_shares.toLocaleString()} سهم${offsetNote}`,
          message_en: `Net Distribution: ${group.net_shares.toLocaleString()} shares`,
        };
      }
    }

    // Determine overall sentiment
    const includesGrounded = group.items.some((it) => Boolean(it.metadata?.grounded_disclosure));
    const sentiments = group.items
      .filter((it) => !it.metadata?.grounded_disclosure)
      .map((it) => (it.sentiment || "neutral").toLowerCase());
    const hasBullish = sentiments.includes("bullish") || (!includesGrounded && group.net_shares > 0);
    const hasBearish = sentiments.includes("bearish") || (!includesGrounded && group.net_shares < 0);

    if (hasBullish && hasBearish) {
      // Mixed: e.g. EGCH had 1 neutral/bullish operational event and 1 bearish lawsuit
      group.overall_sentiment = "mixed";
      group.sentiment_badge_ar = "مختلط / أحداث متعددة";
      group.sentiment_badge_en = "Mixed Events";
      group.badge_color = "yellow";
    } else if (hasBullish) {
      group.overall_sentiment = "bullish";
      group.sentiment_badge_ar = "إيجابي / تجميع ومحفز";
      group.sentiment_badge_en = "Bullish / Accumulation";
      group.badge_color = "green";
    } else if (hasBearish) {
      group.overall_sentiment = "bearish";
      group.sentiment_badge_ar = "سلبي / تسييل وتخارج";
      group.sentiment_badge_en = "Bearish / Liquidation";
      group.badge_color = "red";
    } else {
      group.overall_sentiment = "neutral";
      group.sentiment_badge_ar = "محايد / إداري";
      group.sentiment_badge_en = "Neutral / Admin";
      group.badge_color = "yellow";
    }
  }

  // Return groups sorted by latest date descending
  return Array.from(groups.values()).sort((a, b) => b.latest_date.localeCompare(a.latest_date));
}
