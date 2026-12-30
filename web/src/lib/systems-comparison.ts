import { SAUDI_FAST_PUBLICATION_BASIS, SAUDI_MEDIUM_PUBLISHED_KIND } from "./saudi-signal-provenance";

export type ComparisonPeriod = "august" | "september" | "full_year" | `year:${number}` | `month:${number}-${string}`;
export type ComparisonSource = "medium" | "short" | "fast";
export type SourceStatus = "loading" | "ready" | "error" | "empty" | "unavailable";

export interface ComparisonMetric {
  status: SourceStatus;
  tradeCount: number | null;
  winRate: number | null;
  totalReturn: number | null;
  profitFactor: number | null;
  avgHolding: string;
  bestTrade: string;
  summary: string;
  performanceBasis: "published_net" | "published_gross" | "historical_simulation" | "unverified" | "unavailable";
}

type Row = Record<string, any>;

/** Separate human-reviewed watch observations from the automated model population. */
export function isManualMediumRow(value: unknown): boolean {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const row = value as Row;
  return row.model_name === "manual_reviewed" || row.kind === "manual_observed_followup"
    || row.kind === "manual_conditional_plan" || row.rich_details?.recommendation_source?.kind === "manual"
    || row.top_reasons?.recommendation_source === "manual" || row.manual_followup === true;
}


function numberValue(value: unknown): number | null {
  if ((typeof value !== "number" && typeof value !== "string") || (typeof value === "string" && !value.trim())) return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

// A row's update time is not the session in which it closed. Keep historical
// aliases for existing callers; new UI uses explicit year/month keys.
function validSessionDate(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const match = /^(\d{4}-\d{2}-\d{2})(?:$|[T ])/.exec(value);
  if (!match) return null;
  const stamp = Date.parse(`${match[1]}T00:00:00Z`);
  return Number.isFinite(stamp) && new Date(stamp).toISOString().slice(0, 10) === match[1] ? match[1] : null;
}
export function comparisonCloseDate(row: Row, source: ComparisonSource): string | null {
  const values = source === "medium"
    ? [row.rich_details?.evaluation?.closed_on, row.rich_details?.evaluation?.exit_date, row.rich_details?.exit_date,
      row.exit_date, row.closed_at, row.recorded_close_at]
    : [row.exit_date, row.closed_at];
  for (const value of values) {
    if (value == null || value === "") continue;
    // A present but malformed authoritative date is not evidence.
    return validSessionDate(value);
  }
  return null;
}
function inPeriod(row: Row, source: ComparisonSource, period: ComparisonPeriod): boolean {
  const date = comparisonCloseDate(row, source);
  if (!date) return false;
  const prefix = period === "august" ? "2026-08" : period === "september" ? "2026-09" : period === "full_year" ? "2026" : period.split(":")[1];
  if (!prefix || !/^\d{4}(?:-(?:0[1-9]|1[0-2]))?$/.test(prefix)) return false;
  return date.startsWith(prefix + "-");
}

export function comparisonPeriodOptions(
  records: Record<ComparisonSource, Row[]>, currentYear: number,
): { years: number[]; monthsByYear: Record<number, string[]> } {
  const years = new Set([currentYear]);
  const monthsByYear: Record<number, Set<string>> = {};
  for (const source of ["medium", "short", "fast"] as const) {
    for (const row of records[source]) {
      if (!terminal(row, source)) continue;
      const date = comparisonCloseDate(row, source);
      if (!date) continue;
      const year = Number(date.slice(0, 4));
      // A future calendar year in stored data cannot create a valid period.
      if (year > currentYear) continue;
      years.add(year);
      (monthsByYear[year] ??= new Set()).add(date.slice(0, 7));
    }
  }
  return { years: [...years].sort((a, b) => b - a), monthsByYear: Object.fromEntries(Object.entries(monthsByYear).map(([year, months]) => [year, [...months].sort().reverse()])) };
}

function terminal(row: Row, source: ComparisonSource): boolean {
  const status = String(row.status ?? "").trim().toLowerCase();
  if (source === "short") return Boolean(row.exit_date && row.published === true && row.reason && !row.is_pending_entry);
  if (source === "fast") return ["target_hit", "stopped_out", "expired", "breakeven"].includes(status);
  return ["win", "loss"].includes(status);
}

function basisOf(row: Row, source: ComparisonSource): ComparisonMetric["performanceBasis"] {
  const raw = String(row.performance_basis ?? "");
  if (source === "fast" && raw === "explicit_delivery_recorded_reference_returns_not_customer_fills")
    return numberValue(row.net_return_pct) !== null ? "published_net" : "unavailable";
  if (source === "short" && raw === "modeled_historical_and_published_reference_outcomes_not_customer_fills")
    return row.published === true ? "published_net" : "historical_simulation";
  if (source === "medium" && row.is_public === true && !raw) return "published_gross";
  return ["published_net", "published_gross", "historical_simulation"].includes(raw) ? raw as ComparisonMetric["performanceBasis"] : "unavailable";
}
function recordedReturn(row: Row, source: ComparisonSource): number | null {
  if (source === "medium") return numberValue(row.profit_loss_pct);
  if (source === "fast" && basisOf(row, source) === "published_net") return numberValue(row.net_return_pct);
  return numberValue(row.return_pct);
}

function eligible(row: Row, source: ComparisonSource): boolean {
  if (!terminal(row, source) || row.is_locked === true || row.kpi_counted === false || row.is_unverified === true || row.verified === false) return false;
  if (source === "fast") {
    if (row.delivered !== true || row.entry_evidence !== "post_publication_provider_quote_not_actual_fill" ||
        row.outcome_evidence !== "provider_observed_model_exit_not_actual_fill") return false;
  } else {
    const explicitlyEligible = row.kpi_counted === true || row.published === true || (source === "medium" && row.is_public === true);
    if (!explicitlyEligible) return false;
  }
  if (source === "short" && row.published !== true) return false;
  if (basisOf(row, source) === "unavailable" || basisOf(row, source) === "historical_simulation") return false;
  // Only a recorded outcome is comparable. Never synthesize return from entry/exit;
  // that can mix gross/net conventions and falsely validate unconfirmed signals.
  const direct = recordedReturn(row, source);
  if (direct === null) return false;
  return true;
}

export function calculateComparisonMetric(
  rows: Row[], source: ComparisonSource, period: ComparisonPeriod,
  status: SourceStatus, isAr: boolean,
): ComparisonMetric {
  const dash = "—";
  const base: ComparisonMetric = {
    status, tradeCount: null, winRate: null, totalReturn: null, profitFactor: null,
    avgHolding: dash, bestTrade: dash, performanceBasis: "unavailable",
    summary: status === "loading"
      ? (isAr ? "جارٍ تحميل البيانات." : "Loading data.")
      : status === "error"
        ? (isAr ? "تعذر تحميل بيانات الأداء." : "Performance data could not be loaded.")
        : (isAr ? "الأداء الموثق غير متاح." : "Verified performance is unavailable."),
  };
  if (status !== "ready") return base;
  if (source === "medium") rows = rows.filter(row => !isManualMediumRow(row));
  if (!rows.length) return {
    ...base, status: "empty", tradeCount: 0,
    summary: isAr ? "لا توجد سجلات في الفترة المحددة." : "No records in the selected period.",
  };
  const allEligible = rows.filter((row) => eligible(row, source));
  const dated = rows.filter((row) => terminal(row, source) && inPeriod(row, source, period));
  // An empty period differs from a period with records which lack evidence.
  if (!dated.length && !rows.some(row => terminal(row, source) && !comparisonCloseDate(row, source))) return {
    ...base, status: "empty", tradeCount: 0,
    summary: isAr ? "لا توجد نتائج مغلقة مؤرخة في الفترة المحددة." : "No dated closed outcomes in the selected period.",
  };
  const trades = allEligible.filter((row) => inPeriod(row, source, period));
  if (!trades.length) return {
    ...base, status: "unavailable", performanceBasis: "unverified",
    summary: isAr
      ? "توجد سجلات، لكن لا توجد نتائج مغلقة موثقة ومؤهلة للمقارنة في هذه الفترة."
      : "Records exist, but no verified eligible closed outcomes are available for this period.",
  };
  const values = trades.map((row) => recordedReturn(row, source)!);
  const wins = values.filter((value) => value > 0);
  const gains = wins.reduce((sum, value) => sum + value, 0);
  const lossValues = values.filter((value) => value < 0);
  const losses = -lossValues.reduce((sum, value) => sum + value, 0);
  const bestIndex = wins.length ? values.indexOf(Math.max(...values)) : -1;
  const symbol = bestIndex >= 0 ? String(trades[bestIndex].symbol ?? "") : "";
  const holding = trades.map((row) => numberValue(row.sessions_held ?? row.sessions ?? row.holding_days))
    .filter((value): value is number => value !== null && value >= 0);
  const isSessions = trades.some((row) => row.sessions_held != null || row.sessions != null);
  const avgHolding = holding.length
    ? (holding.reduce((sum, value) => sum + value, 0) / holding.length).toFixed(1) + " " +
      (isSessions ? (isAr ? "جلسات" : "sessions") : (isAr ? "يوم" : "days"))
    : dash;
  const basisValues = new Set(trades.map((row) => basisOf(row, source)));
  if (basisValues.size !== 1) return {
    ...base, status: "unavailable", performanceBasis: "unverified",
    summary: isAr ? "السجلات تستخدم أسس عائد مختلفة؛ لن أخلطها في رقم واحد." : "Records use different return bases; they are not combined into one metric.",
  };
  const performanceBasis = basisValues.size === 1
    ? (basisValues.has("historical_simulation") ? "historical_simulation"
      : basisValues.has("published_gross") ? "published_gross"
      : basisValues.has("published_net") ? "published_net" : "unverified")
    : "unverified";
  const winRate = wins.length / trades.length * 100;
  const totalReturn = values.reduce((sum, value) => sum + value, 0);
  const profitFactor = lossValues.length > 0 ? gains / losses : null;
  if (!Number.isFinite(totalReturn) || !Number.isFinite(gains) || !Number.isFinite(losses) || (profitFactor !== null && !Number.isFinite(profitFactor))) return {
    ...base, status: "unavailable", performanceBasis: "unverified",
    summary: isAr ? "تعذر تجميع العوائد في رقم محدود؛ راجع السجلات." : "Returns could not be aggregated into a finite metric; review the records.",
  };
  return {
    status: "ready", tradeCount: trades.length, winRate, totalReturn,
    profitFactor,
    avgHolding, bestTrade: symbol ? `${symbol} +${values[bestIndex].toFixed(1)}%` : dash,
    performanceBasis,
    summary: isAr
      ? `عدد النتائج المغلقة المؤهلة ${trades.length}، ونسبة النتائج الموجبة ${winRate.toFixed(1)}%. أساس العائد: ${performanceBasis === "published_net" ? "عائد نموذج الإشارات المنشورة بعد الانزلاق المقدر (ليس تنفيذ العميل)" : performanceBasis === "published_gross" ? "عائد إجمالي قبل التكاليف" : performanceBasis === "historical_simulation" ? "محاكاة تاريخية" : "غير محدد/غير موثق"}.`
      : `${trades.length} eligible closed outcomes; ${winRate.toFixed(1)}% positive. Basis: ${performanceBasis === "published_net" ? "published modeled net (not customer fills)" : performanceBasis === "published_gross" ? "gross before costs" : performanceBasis === "historical_simulation" ? "historical simulation" : "unknown/unverified"}.`,
  };
}

export function formatComparisonPercent(value: number | null, signed = false): string {
  return value === null ? "—" : `${signed && value >= 0 ? "+" : ""}${value.toFixed(1)}%`;
}

export function formatComparisonProfitFactor(metric: ComparisonMetric, isAr: boolean): string {
  if (metric.profitFactor !== null) return `${metric.profitFactor.toFixed(2)}x`;
  return metric.status === "ready" && metric.totalReturn !== null
    ? (isAr ? "غير معرّف (لا خسائر)" : "Undefined (no losses)") : "—";
}

export async function readComparisonResponse(
  response: Pick<Response, "ok" | "json">,
  field: "closed_trades" | "closed_signals" | null,
  market?: string,
): Promise<Row[]> {
  if (!response.ok) throw new Error("Request failed");
  const data = await response.json();
  const rows = field ? data?.[field] : data;
  if (!Array.isArray(rows)) throw new Error("Invalid response");
  if (market === "tasi" && ((field === "closed_signals" && data.live_publication_basis !== SAUDI_FAST_PUBLICATION_BASIS) ||
      (field === null && rows.some(row => row?.publication_kind !== SAUDI_MEDIUM_PUBLISHED_KIND)))) {
    throw new Error("Saudi published provenance unavailable");
  }
  const basis = data?.performance_basis ?? data?.signals_kpis?.performance_basis ?? data?.published_signal_kpis?.performance_basis;
  return rows.map((row: Row) => ({ ...row, performance_basis: row?.performance_basis ?? basis }));
}
