/**
 * Display formatting for stock prices and price levels.
 *
 * Two decimals collapse distinct levels on cheap stocks (e.g. pivots at
 * 0.0812 / 0.0785 / 0.0749 all render as "0.08" / "0.07"), so precision
 * scales with magnitude. Trailing zeros are trimmed down to a floor so
 * ordinary prices keep their familiar shape (0.290, 5.10, 129.97).
 */
export function formatStockPrice(value: number): string {
  const n = Number(value);
  if (!Number.isFinite(n)) return "—";
  const abs = Math.abs(n);
  const maxDecimals = abs >= 10 ? 2 : abs >= 1 ? 3 : abs >= 0.01 ? 4 : 5;
  const minDecimals = abs >= 1 ? 2 : 3;
  let out = n.toFixed(maxDecimals);
  if (out.includes(".")) {
    const [intPart, fracPart] = out.split(".");
    let frac = fracPart;
    while (frac.length > minDecimals && frac.endsWith("0")) {
      frac = frac.slice(0, -1);
    }
    out = `${intPart}.${frac}`;
  }
  return out;
}
