/** A closure notification identifies one persisted scan_results row, not a ticker. */
export function validClosedRecommendationId(value: string | null): value is string {
  return value !== null && /^[1-9][0-9]{0,18}$/.test(value) &&
    (value.length < 19 || value <= "9223372036854775807");
}

export function selectExactClosedRecommendation(payload: unknown, id: string, market: "egx" | "tasi", closedOnly = true): any | null {
  if (!validClosedRecommendationId(id) || !Array.isArray(payload) || payload.length !== 1) return null;
  const row = payload[0];
  const exchange = market === "tasi" ? "TADAWUL" : "EGX";
  if (!row || String(row.id) !== id || row.exchange !== exchange || !(closedOnly ? ["win", "loss"] : ["open", "win", "loss"]).includes(row.status)) return null;
  if (row.identity_locked === true || row.locked === true) {
    // Do not retain full data even if an upstream redaction regression occurs.
    return { id, exchange, status: row.status, identity_locked: true,
      profit_loss_pct: typeof row.profit_loss_pct === "number" && Number.isFinite(row.profit_loss_pct) ? row.profit_loss_pct : null };
  }
  return typeof row.symbol === "string" && row.symbol && row.is_public === true ? row : null;
}
