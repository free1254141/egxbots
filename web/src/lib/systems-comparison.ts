export type ComparisonPeriod = "august" | "september" | "full_year";
export type ComparisonSource = "medium" | "short" | "fast";
export type SourceStatus = "loading" | "ready" | "error";

export interface ComparisonMetric {
  status: SourceStatus | "empty";
  tradeCount: number | null;
  winRate: number | null;
  totalReturn: number | null;
  profitFactor: number | null;
  avgHolding: string;
  bestTrade: string;
  summary: string;
}

type Row = Record<string, any>;

function numberValue(value: unknown): number | null {
  if (typeof value !== "number" && (typeof value !== "string" || !value.trim())) return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

function inPeriod(row: Row, source: ComparisonSource, period: ComparisonPeriod): boolean {
  const date = String(source === "medium"
    ? row.rich_details?.exit_date ?? row.exit_date ?? ""
    : row.exit_date ?? "");
  const prefix = period === "august" ? "2026-08" : period === "september" ? "2026-09" : "2026";
  return date.startsWith(prefix + (period === "full_year" ? "-" : ""));
}

export function calculateComparisonMetric(
  rows: Row[], source: ComparisonSource, period: ComparisonPeriod,
  status: SourceStatus, isAr: boolean,
): ComparisonMetric {
  const unavailable = isAr ? "—" : "—";
  const base: ComparisonMetric = {
    status, tradeCount: null, winRate: null, totalReturn: null, profitFactor: null,
    avgHolding: unavailable, bestTrade: unavailable,
    summary: status === "loading"
      ? (isAr ? "جارٍ تحميل البيانات." : "Loading data.")
      : (isAr ? "تعذر تحميل بيانات الأداء." : "Performance data could not be loaded."),
  };
  if (status !== "ready") return base;
  const closed = rows.filter((row) => {
    const state = String(row.status ?? "").trim().toLowerCase();
    if (["cancelled", "canceled", "open", "active", "pending", "pending_entry"].includes(state)) return false;
    if (source !== "medium") return true;
    return state === "win" || state === "loss" || numberValue(row.profit_loss_pct) !== null;
  });
  const trades = closed.filter((row) => inPeriod(row, source, period));
  if (!trades.length) return {
    ...base, status: "empty", tradeCount: 0,
    summary: isAr ? "لا توجد صفقات مغلقة في الفترة المحددة." : "No closed trades in the selected period.",
  };
  const returns = trades.map((row) => {
    const direct = numberValue(source === "medium" ? row.profit_loss_pct : row.return_pct);
    if (direct !== null) return direct;
    if (source !== "fast") return null;
    const entry = numberValue(row.entry_price), exit = numberValue(row.exit_price);
    return entry !== null && entry > 0 && exit !== null ? ((exit - entry) / entry) * 100 : null;
  });
  const complete = returns.every((value): value is number => value !== null);
  const values = complete ? returns as number[] : [];
  const wins = values.filter((value) => value > 0);
  const gains = wins.reduce((sum, value) => sum + value, 0);
  const losses = -values.filter((value) => value < 0).reduce((sum, value) => sum + value, 0);
  const bestIndex = complete && wins.length ? returns.indexOf(Math.max(...values)) : -1;
  const symbol = bestIndex >= 0 ? String(trades[bestIndex].symbol ?? "") : "";
  const holding = trades.map((row) => numberValue(row.sessions_held ?? row.sessions))
    .filter((value): value is number => value !== null && value > 0);
  const holdingDays = trades.map((row) => numberValue(row.holding_days))
    .filter((value): value is number => value !== null && value > 0);
  const samples = holding.length ? holding : holdingDays;
  const avgHolding = samples.length
    ? (samples.reduce((sum, value) => sum + value, 0) / samples.length).toFixed(1) + " " +
      (holding.length ? (isAr ? "جلسات" : "sessions") : (isAr ? "يوم" : "days"))
    : unavailable;
  const winRate = complete ? wins.length / trades.length * 100 : null;
  const totalReturn = complete ? values.reduce((sum, value) => sum + value, 0) : null;
  return {
    status: "ready", tradeCount: trades.length, winRate, totalReturn,
    profitFactor: complete && losses > 0 ? gains / losses : null,
    avgHolding, bestTrade: symbol ? `${symbol} +${values[bestIndex].toFixed(1)}%` : unavailable,
    summary: !complete
      ? (isAr ? "بعض عوائد الصفقات غير متاحة، لذا تعذر حساب الأداء." : "Some trade returns are unavailable, so performance cannot be calculated.")
      : (isAr ? `عدد الصفقات المغلقة ${trades.length}، ونسبة الصفقات الرابحة ${winRate!.toFixed(1)}%.`
        : `${trades.length} closed trades, with ${winRate!.toFixed(1)}% profitable.`),
  };
}

export function formatComparisonPercent(value: number | null, signed = false): string {
  return value === null ? "—" : `${signed && value >= 0 ? "+" : ""}${value.toFixed(1)}%`;
}

export function formatComparisonProfitFactor(metric: ComparisonMetric, isAr: boolean): string {
  if (metric.profitFactor !== null) return `${metric.profitFactor.toFixed(2)}x`;
  return metric.status === "ready" && metric.totalReturn !== null
    ? (isAr ? "غير معرّف (بلا خسائر)" : "Undefined (no losses)") : "—";
}

export async function readComparisonResponse(
  response: Pick<Response, "ok" | "json">,
  field: "closed_trades" | "closed_signals" | null,
): Promise<Row[]> {
  if (!response.ok) throw new Error("Request failed");
  const data = await response.json();
  const rows = field ? data?.[field] : data;
  if (!Array.isArray(rows)) throw new Error("Invalid response");
  return rows;
}

