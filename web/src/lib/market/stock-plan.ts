export interface StockPlanInput {
  close: number;
  score: number; // 0-100 composite
  pivot?: { P: number; R1: number; R2: number; S1: number; S2: number } | null;
  fairValue?: number | null;
  /** Average daily range as % of price (volatility proxy). */
  avgRangePct?: number | null;
  activeSignal?: {
    entryPrice?: number | null;
    targetPrice?: number | null;
    stopLoss?: number | null;
  } | null;
}

export interface StockPlan {
  strength: "strong_buy" | "buy" | "hold" | "sell" | "strong_sell";
  confidencePct: number;
  bestBuy: number;
  entryLow: number;
  entryHigh: number;
  target1: number;
  target2: number;
  stopLoss: number;
  target1Pct: number;
  target2Pct: number;
  stopPct: number;
  fromActiveSignal: boolean;
}

const pos = (v: unknown): number | null => {
  const n = Number(v);
  return Number.isFinite(n) && n > 0 ? n : null;
};

/**
 * Indicative technical plan for every stock, derived only from data the
 * stock page already has (close, classic pivots, fair value, volatility).
 * When a real active system signal exists for the viewer, its
 * entry/target/stop win over the indicative levels.
 */
export function computeStockPlan(input: StockPlanInput): StockPlan | null {
  const close = pos(input.close);
  if (!close) return null;
  const score = Math.max(0, Math.min(100, Number(input.score) || 50));
  const strength: StockPlan["strength"] =
    score >= 75 ? "strong_buy" : score >= 60 ? "buy" : score > 40 ? "hold" : score > 25 ? "sell" : "strong_sell";
  const confidencePct = Math.round(score >= 50 ? score : 100 - score);

  const vol = Math.max(0.015, Math.min(0.08, (pos(input.avgRangePct) ?? 2.5) / 100));
  const p = input.pivot ?? null;
  const fair = pos(input.fairValue);

  // Entry: near support when it is close under price, else a small pullback.
  const support = p ? pos(p.S1) : null;
  let bestBuy = close * (1 - Math.max(0.005, vol * 0.4));
  if (support && support < close && support > close * 0.92) {
    bestBuy = Math.max(support, close * 0.97);
  }
  const entryLow = bestBuy * 0.995;
  const entryHigh = Math.min(close, bestBuy * 1.01);

  // Targets: resistance first, fair value when it sits above price.
  let target1 = Math.max(close * (1 + Math.max(0.03, vol * 1.6)), p ? pos(p.R1) ?? 0 : 0);
  if (fair && fair > close) target1 = Math.max(target1, Math.min(fair, close * 1.25));
  let target2 = Math.max(target1 * (1 + Math.max(0.04, vol * 1.8)), p ? pos(p.R2) ?? 0 : 0);
  if (fair && fair > target1) target2 = Math.max(target2, fair);
  if (target2 <= target1) target2 = target1 * 1.05;

  // Stop: below support, at least one volatility unit under entry.
  let stopLoss = bestBuy * (1 - Math.max(0.03, vol * 1.5));
  if (support && support < bestBuy) stopLoss = Math.min(stopLoss, support * 0.99);
  if (stopLoss >= entryLow) stopLoss = entryLow * 0.97;

  let fromActiveSignal = false;
  const sig = input.activeSignal;
  const sigEntry = sig ? pos(sig.entryPrice) : null;
  const sigTarget = sig ? pos(sig.targetPrice) : null;
  const sigStop = sig ? pos(sig.stopLoss) : null;
  if (sigEntry && sigTarget && sigStop && sigTarget > sigEntry && sigStop < sigEntry) {
    fromActiveSignal = true;
    bestBuy = sigEntry;
    target1 = sigTarget;
    target2 = sigEntry + (sigTarget - sigEntry) * 1.5;
    stopLoss = sigStop;
  }

  const pct = (v: number) => ((v - close) / close) * 100;
  return {
    strength,
    confidencePct,
    bestBuy,
    entryLow: fromActiveSignal ? bestBuy * 0.995 : entryLow,
    entryHigh: fromActiveSignal ? bestBuy * 1.005 : entryHigh,
    target1,
    target2,
    stopLoss,
    target1Pct: pct(target1),
    target2Pct: pct(target2),
    stopPct: pct(stopLoss),
    fromActiveSignal,
  };
}
