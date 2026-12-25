export type ScannerType = "volume_surge" | "breakout" | "rsi_oversold";

export interface ScannerTradePlan {
  entryPrice: number;
  target1: number;
  target1Pct: number;
  target2: number;
  target2Pct: number;
  stopLoss: number;
  stopLossPct: number;
  riskRewardRatio: number;
  maxHoldingSessions: number;
  /** Widest fill that still preserves the advertised reward/risk (signal price +0.5%). */
  maxEntryPrice: number;
  maxEntryPct: number;
  recommendationTextAr: string;
  recommendationTextEn: string;
}

/** Must match api/scanner_alerts_engine.py (SLIPPAGE_PCT / MAX_ENTRY_PCT). */
export const SCANNER_SLIPPAGE_PCT = 0.5;

/**
 * Predefined disciplined risk/reward profiles per scanner type. These mirror the
 * Python engine exactly so a fallback run can never publish different levels:
 * - Volume Surge: target +4.5% / +7.5%, stop -3.0%
 * - Breakout: target +6.0% / +9.5%, stop -3.5%
 * - RSI Oversold: target +4.0% / +6.5%, stop -2.8%
 */
export const SCANNER_PROFILES: Record<
  ScannerType,
  {
    t1Pct: number;
    t2Pct: number;
    slPct: number;
    maxSessions: number;
    titleAr: string;
    titleEn: string;
  }
> = {
  volume_surge: {
    t1Pct: 4.5,
    t2Pct: 7.5,
    slPct: 3.0,
    maxSessions: 4,
    titleAr: "السيولة الفائقة",
    titleEn: "Volume Surge",
  },
  breakout: {
    t1Pct: 6.0,
    t2Pct: 9.5,
    slPct: 3.5,
    maxSessions: 5,
    titleAr: "اختراق فني",
    titleEn: "Technical Breakout",
  },
  rsi_oversold: {
    t1Pct: 4.0,
    t2Pct: 6.5,
    slPct: 2.8,
    maxSessions: 3,
    titleAr: "تشبع بيعي",
    titleEn: "RSI Oversold",
  },
};

/**
 * Calculates disciplined targets, stop loss and risk/reward ratio for any scanner entry.
 */
export function calculateScannerTradePlan(
  entryPrice: number,
  scannerType: ScannerType = "volume_surge"
): ScannerTradePlan {
  const safeEntry = Math.max(0.01, Number(entryPrice) || 1.0);
  const profile = SCANNER_PROFILES[scannerType] || SCANNER_PROFILES.volume_surge;

  const target1 = Number((safeEntry * (1 + profile.t1Pct / 100)).toFixed(2));
  const target2 = Number((safeEntry * (1 + profile.t2Pct / 100)).toFixed(2));
  const stopLoss = Number((safeEntry * (1 - profile.slPct / 100)).toFixed(2));
  const maxEntryPrice = Number(
    (safeEntry * (1 + SCANNER_SLIPPAGE_PCT / 100)).toFixed(safeEntry < 20 ? 3 : 2)
  );

  const reward = target1 - safeEntry;
  const risk = safeEntry - stopLoss;
  const rr = risk > 0 ? Number((reward / risk).toFixed(2)) : 1.5;

  const recommendationTextAr = `دخول عند ${safeEntry.toFixed(2)} ج.م (أقصى ${maxEntryPrice.toFixed(2)}) • هدف أول ${target1.toFixed(2)} (+${profile.t1Pct}%) • وقف خسارة ${stopLoss.toFixed(2)} (-${profile.slPct}%)`;
  const recommendationTextEn = `Entry @ ${safeEntry.toFixed(2)} EGP (max ${maxEntryPrice.toFixed(2)}) • T1: ${target1.toFixed(2)} (+${profile.t1Pct}%) • SL: ${stopLoss.toFixed(2)} (-${profile.slPct}%)`;

  return {
    entryPrice: safeEntry,
    target1,
    target1Pct: profile.t1Pct,
    target2,
    target2Pct: profile.t2Pct,
    stopLoss,
    stopLossPct: profile.slPct,
    riskRewardRatio: rr,
    maxHoldingSessions: profile.maxSessions,
    maxEntryPrice,
    maxEntryPct: SCANNER_SLIPPAGE_PCT,
    recommendationTextAr,
    recommendationTextEn,
  };
}

/**
 * Formats a clean Telegram markdown line for targets & stop loss
 */
export function formatTelegramTradePlanSnippet(entryPrice: number, scannerType: ScannerType): string {
  const plan = calculateScannerTradePlan(entryPrice, scannerType);
  return `🎯 <b>الهدف 1:</b> ${plan.target1.toFixed(2)} ج.م (+${plan.target1Pct.toFixed(1)}%) | 🛑 <b>الوقف:</b> ${plan.stopLoss.toFixed(2)} ج.م (-${plan.stopLossPct.toFixed(1)}%)`;
}

export interface TrackedScannerSignal {
  id: string;
  symbol: string;
  name_ar?: string;
  name_en?: string;
  sector?: string;
  scanner_type: ScannerType;
  entry_price: number;
  /** Immutable raw signal price kept for audit; equals entry_price. */
  signal_price?: number;
  /** Widest fill that keeps the published reward/risk (signal price +0.5%). */
  max_entry_price?: number;
  max_entry_pct?: number;
  entry_date: string;
  entry_time: string;
  target_1: number;
  target_1_pct: number;
  target_2: number;
  target_2_pct: number;
  stop_loss: number;
  stop_loss_pct: number;
  current_price: number;
  highest_price: number;
  lowest_price: number;
  return_pct: number;
  /** return_pct minus round-trip slippage, i.e. what the user could keep. */
  net_return_pct?: number;
  max_gain_pct: number;
  status: "active" | "target_hit" | "stopped_out" | "expired" | "breakeven" | "cancelled" | "delivery_unconfirmed" | "outcome_unverified";
  exit_price?: number;
  exit_date?: string;
  exit_time?: string;
  exit_reason?: string;
  sessions_count: number;
  max_sessions: number;
  updated_at: string;
  is_locked?: boolean;
  /** True only after Telegram accepted the batch containing this signal. */
  delivered?: boolean;
  delivered_at?: string;
  kpi_counted?: boolean;
  entry_state?: "pending_observation" | "reference_eligible" | "not_eligible";
  entry_evidence?: string;
  outcome_evidence?: string;
  data_delay_seconds?: number;
  price_as_of?: string;
  current_price_basis?: string;
  current_price_date?: string;
  price_source?: string;
  distance_from_open_pct?: number;
  is_extended_from_open?: boolean;
  is_late_session?: boolean;
  session_note?: string;
  /** "target" closes at T1; "runner" rides the trend until EMA10 breaks. */
  exit_mode?: "target" | "runner";
  t1_reached?: boolean;
  /** Derived rows without a confirmed exit must never be counted as wins. */
  is_unverified?: boolean;
}

/** Recorded model outcomes only. Unknown delivery and missing/invalid fills are not wins. */
export function isCountedScannerOutcome(s: TrackedScannerSignal): boolean {
  return s.delivered === true && s.kpi_counted !== false && !s.is_unverified &&
    s.status !== "active" && s.status !== "cancelled" && s.status !== "delivery_unconfirmed" &&
    (s.outcome_evidence == null || s.outcome_evidence === "" || s.outcome_evidence === "provider_observed_model_exit_not_actual_fill") &&
    ["target_hit","stopped_out","expired","breakeven"].includes(s.status) &&
    typeof s.return_pct === "number" && Number.isFinite(s.return_pct);
}

/** Reference model return, not a customer execution. Pending/cancelled is unavailable. */
export function scannerOutcomeLabel(s: TrackedScannerSignal, isAr: boolean): string | null {
  if (s.status === "outcome_unverified") return isAr ? "نتيجة قيد التحقق" : "Outcome under review";
  if (s.status === "delivery_unconfirmed") return isAr ? "تسليم غير مؤكد" : "Delivery unconfirmed";
  if (s.status === "cancelled" || s.entry_state === "not_eligible") return isAr ? "لم يتحقق الدخول" : "Entry not eligible";
  if (s.entry_state === "pending_observation") return isAr ? "بانتظار تحقق الدخول" : "Awaiting eligible quote";
  if (s.status !== "active" && !isCountedScannerOutcome(s)) return isAr ? "نتيجة غير محتسبة" : "Outcome not counted";
  return null;
}

export function scannerNetRecordedReturn(s: TrackedScannerSignal): number {
  if (!isCountedScannerOutcome(s)) return 0;
  return typeof s.net_return_pct === "number" && Number.isFinite(s.net_return_pct)
    ? s.net_return_pct : s.return_pct - SCANNER_SLIPPAGE_PCT;
}

export interface ScannerSignalsKPIs {
  win_rate_pct: number;
  total_closed: number;
  total_active: number;
  avg_win_pct: number;
  avg_loss_pct: number;
  profit_factor: number | null;
  top_win_pct: number;
  avg_return_pct?: number;
  strict_win_rate_pct?: number;
  breakeven_count?: number;
  /** Round-trip slippage applied to the net numbers. */
  slippage_pct?: number;
  counted_closed?: number;
  excluded_undelivered?: number;
  legacy_unknown_delivery?: number;
  verified_observed_model_closed?: number;
  legacy_recorded_unverified_closed?: number;
  verified_observed_model_net_avg_return_pct?: number | null;
  performance_basis?: string;
  unverified_excluded?: number;
  net_win_rate_pct?: number;
  net_strict_win_rate_pct?: number;
  net_avg_return_pct?: number;
  net_avg_win_pct?: number;
  net_avg_loss_pct?: number;
  net_profit_factor?: number | null;
  net_top_win_pct?: number;
}

/**
 * Derives active and closed tracked scanner signals from scan history
 */
export function deriveTrackedSignalsFromHistory(
  history: any[],
  lastScan?: any
): {
  activeSignals: TrackedScannerSignal[];
  closedSignals: TrackedScannerSignal[];
  kpis: ScannerSignalsKPIs;
} {
  const allScans: any[] = [];
  if (lastScan?.stage_results) {
    allScans.push({
      timestamp: lastScan.timestamp || new Date().toISOString(),
      stage_results: lastScan.stage_results,
    });
  }
  if (Array.isArray(history)) {
    for (const h of history) {
      if (h?.stage_results) {
        allScans.push(h);
      }
    }
  }

  if (allScans.length === 0) {
    return {
      activeSignals: [],
      closedSignals: [],
      kpis: {
        win_rate_pct: 0,
        total_closed: 0,
        total_active: 0,
        avg_win_pct: 0,
        avg_loss_pct: 0,
        profit_factor: 0,
        top_win_pct: 0,
      },
    };
  }

  const seenKeys = new Set<string>();
  const activeSignals: TrackedScannerSignal[] = [];
  const closedSignals: TrackedScannerSignal[] = [];

  // Sort history chronologically (newest first)
  const sorted = [...allScans].sort(
    (a, b) => new Date(b.timestamp).getTime() - new Date(a.timestamp).getTime()
  );
  const latestDate = sorted[0]?.timestamp ? sorted[0].timestamp.split("T")[0] : "";

  for (const h of sorted) {
    if (!h.timestamp || !h.stage_results) continue;
    const dateStr = h.timestamp.split("T")[0];
    const timeMatch = h.timestamp.match(/T(\d{2}:\d{2})/);
    const timeStr = timeMatch ? timeMatch[1] : "10:15";

    const stages: Array<{ type: ScannerType; list: any[] }> = [
      { type: "volume_surge", list: h.stage_results.volume_surge || [] },
      { type: "breakout", list: h.stage_results.breakout || [] },
      { type: "rsi_oversold", list: h.stage_results.rsi_oversold || [] },
    ];

    for (const { type, list } of stages) {
      for (const item of list) {
        if (!item.symbol || !item.close) continue;
        const sym = String(item.symbol).toUpperCase().replace(".CA", "").replace(".EGX", "");
        const key = `${dateStr}:${sym}:${type}`;
        if (seenKeys.has(key)) continue;
        seenKeys.add(key);

        const entryPrice = Number(item.close);
        const plan = calculateScannerTradePlan(entryPrice, type);

        const isToday = dateStr === latestDate;

        // No confirmed exit data exists in scan history. Never synthesize a target
        // hit: archive the row as unverified and keep it out of every KPI.
        const status: TrackedScannerSignal["status"] = isToday ? "active" : "expired";

        const signal: TrackedScannerSignal = {
          id: `${sym}_${dateStr}_${type}`,
          symbol: sym,
          scanner_type: type,
          entry_price: entryPrice,
          signal_price: entryPrice,
          max_entry_price: plan.maxEntryPrice,
          max_entry_pct: plan.maxEntryPct,
          entry_date: dateStr,
          entry_time: timeStr,
          target_1: plan.target1,
          target_1_pct: plan.target1Pct,
          target_2: plan.target2,
          target_2_pct: plan.target2Pct,
          stop_loss: plan.stopLoss,
          stop_loss_pct: plan.stopLossPct,
          current_price: entryPrice,
          highest_price: entryPrice,
          lowest_price: entryPrice,
          return_pct: 0,
          net_return_pct: isToday ? -SCANNER_SLIPPAGE_PCT : 0,
          max_gain_pct: 0,
          status,
          exit_reason: isToday ? undefined : "لا يوجد سجل خروج مؤكد لهذه الإشارة",
          sessions_count: isToday ? 1 : 2,
          max_sessions: plan.maxHoldingSessions,
          updated_at: h.timestamp,
          is_unverified: !isToday,
        };

        if (status === "active") {
          activeSignals.push(signal);
        } else {
          closedSignals.push(signal);
        }
      }
    }
  }

  // KPIs come only from rows with a confirmed exit, never from derived guesses.
  const verifiedClosed = closedSignals.filter((s) => !s.is_unverified);
  const totalClosed = verifiedClosed.length;
  const wins = verifiedClosed.filter((s) => (s.return_pct || 0) > 0);
  const losses = verifiedClosed.filter((s) => (s.return_pct || 0) < 0);
  const decidedCount = wins.length + losses.length;
  const winRate = decidedCount > 0 ? Number(((wins.length / decidedCount) * 100).toFixed(1)) : 0;

  const sumWins = wins.reduce((sum, s) => sum + (s.return_pct || 0), 0);
  const sumLosses = Math.abs(losses.reduce((sum, s) => sum + (s.return_pct || 0), 0));

  const avgWin = wins.length > 0 ? Number((sumWins / wins.length).toFixed(1)) : 0;
  const avgLoss = losses.length > 0 ? Number((sumLosses / losses.length).toFixed(1)) : 0;
  const profitFactor = sumLosses > 0 ? Number((sumWins / sumLosses).toFixed(2)) : (sumWins > 0 ? Number(sumWins.toFixed(2)) : 0);
  const topWin = verifiedClosed.reduce((max, s) => Math.max(max, s.return_pct || 0), 0);

  return {
    activeSignals,
    closedSignals,
    kpis: {
      win_rate_pct: winRate,
      total_closed: totalClosed,
      total_active: activeSignals.length,
      avg_win_pct: avgWin,
      avg_loss_pct: avgLoss,
      profit_factor: profitFactor,
      top_win_pct: Number(topWin.toFixed(1)),
      avg_return_pct: 0,
      slippage_pct: SCANNER_SLIPPAGE_PCT,
      counted_closed: totalClosed,
      excluded_undelivered: 0,
      unverified_excluded: closedSignals.length - verifiedClosed.length,
      net_win_rate_pct: 0,
      net_avg_return_pct: 0,
      net_profit_factor: 0,
      net_top_win_pct: 0,
    },
  };
}
