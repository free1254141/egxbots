/** Public projection of authenticated, approved EGX followups.
 * A followup is still a plan, not an open recommendation or executed entry.
 */
export const MANUAL_MEDIUM_PLAN_KEY = "manual_medium_plan_day_v1:";
export const MANUAL_MEDIUM_SECTION_ID = "medium-followups";
export const EXPIRED_FOLLOWUP_HISTORY_DAYS = 30;
export const EXPIRED_FOLLOWUP_HISTORY_LIMIT = 30;
const SESSION_RE = /^\d{4}-\d{2}-\d{2}$/;
const ID_RE = /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/;
const TICKER_RE = /^[A-Z][A-Z0-9_]{0,14}$/;
const TIMESTAMP_RE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$/;
const cairoFormatter = new Intl.DateTimeFormat("en-CA", {
  timeZone: "Africa/Cairo", year: "numeric", month: "2-digit", day: "2-digit",
});
const cairoTimeFormatter = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Africa/Cairo", hourCycle: "h23", hour: "2-digit", minute: "2-digit", second: "2-digit",
});

export type MediumFollowup = {
  id: string;
  symbol: string;
  exchange: "EGX";
  kind: "manual_conditional_plan";
  status: "pending";
  session: string;
  reference_session: string;
  reference_close: number;
  entry_trigger: number;
  entry_ceiling: number;
  target_price: number;
  stop_loss: number;
  reason_ar: string;
  conditions_ar: string[];
  resistance_levels: number[];
  potential_pct_at_ceiling: number;
  needs_confirmation: true;
  expires_at: string;
};

/** Historical display only. This does not grant permission to enter or extend a plan. */
export type ExpiredMediumFollowup = Omit<MediumFollowup, "status" | "needs_confirmation"> & {
  status: "expired";
  needs_confirmation: false;
};

export function cairoFollowupSession(now: number): string {
  const parts = cairoFormatter.formatToParts(new Date(now));
  const [year, month, day] = ["year", "month", "day"].map(type => parts.find(x => x.type === type)?.value);
  return `${year}-${month}-${day}`;
}

export function validFollowupId(id: unknown): id is string {
  return typeof id === "string" && ID_RE.test(id);
}

function properDate(s: unknown): s is string {
  if (typeof s !== "string" || !SESSION_RE.test(s)) return false;
  const ms = Date.parse(s);
  return Number.isFinite(ms) && new Date(ms).toISOString().slice(0, 10) === s;
}

function timestamp(value: unknown): number {
  if (typeof value !== "string" || !TIMESTAMP_RE.test(value) || !properDate(value.slice(0, 10))) return Number.NaN;
  return Date.parse(value);
}

function record(x: unknown): Record<string, unknown> | null {
  return x && typeof x === "object" && !Array.isArray(x) ? x as Record<string, unknown> : null;
}

function positive(x: unknown): x is number {
  return typeof x === "number" && Number.isFinite(x) && x > 0;
}

function approvedText(value: unknown, maxLength: number): value is string {
  return typeof value === "string" && value.trim().length >= 8 && value.length <= maxLength
    && !/[<>\r\n]|:\/\//.test(value);
}

/** Reconstruct exactly the display-safe fields, never spread DB payload. */
export function parseCurrentFollowup(value: unknown, session: string, now: number): MediumFollowup | null {
  const p = record(value);
  if (!p || !validFollowupId(p.id) || typeof p.symbol !== "string" || !TICKER_RE.test(p.symbol)
      || p.exchange !== "EGX" || p.kind !== "manual_conditional_plan" || p.status !== "pending"
      || !properDate(session) || p.session !== session || p.needs_confirmation !== true
      || !properDate(p.reference_session) || p.reference_session >= session
      || !positive(p.reference_close) || !positive(p.entry_trigger) || !positive(p.entry_ceiling) || !positive(p.target_price) || !positive(p.stop_loss)
      || !(p.stop_loss < p.entry_trigger && p.entry_trigger <= p.entry_ceiling && p.entry_ceiling < p.target_price)
      || !approvedText(p.reason_ar, 500)
      || typeof p.expires_at !== "string") return null;
  const expiry = timestamp(p.expires_at);
  if (!Number.isFinite(expiry) || !Number.isFinite(now) || expiry <= now || cairoFollowupSession(expiry) !== session) return null;
  const conditions = p.conditions_ar;
  if (!Array.isArray(conditions) || conditions.length < 1 || conditions.length > 4
      || !conditions.every(v => approvedText(v, 500))
      || new Set(conditions.map((v: string) => v.trim())).size !== conditions.length) return null;
  const resistance = p.resistance_levels;
  if (!Array.isArray(resistance) || resistance.length > 5
      || !resistance.every((v, i) => positive(v) && (i === 0 || resistance[i - 1] < v))) return null;
  const potential = p.potential_pct_at_ceiling;
  if (!positive(potential) || Math.abs(potential - (p.target_price / p.entry_ceiling - 1) * 100) > 0.000051) return null;
  return {
    id: p.id, symbol: p.symbol, exchange: "EGX", kind: "manual_conditional_plan",
    status: "pending", session, reference_session: p.reference_session,
    reference_close: p.reference_close, entry_trigger: p.entry_trigger, entry_ceiling: p.entry_ceiling,
    target_price: p.target_price, stop_loss: p.stop_loss, reason_ar: p.reason_ar.trim(),
    needs_confirmation: true, expires_at: p.expires_at,
    conditions_ar: conditions.map((v: string) => v.trim()),
    resistance_levels: [...resistance],
    potential_pct_at_ceiling: potential,
  };
}

export function canReadMediumFollowups(viewer: { authenticated?: boolean; pro?: boolean; userId?: string | null }, payments: boolean): boolean {
  // The product viewer intentionally grants free-unlimited access when billing
  // is disabled. Followups were requested for actual PRO viewers, not that fallback.
  return payments === true && viewer.authenticated === true && viewer.pro === true && Boolean(viewer.userId);
}

/** Invalid current checkpoint -> null (availability error), not fake empty. */
export function projectApprovedFollowups(value: unknown, session: string, now: number): MediumFollowup[] | null {
  const data = record(value);
  if (!data || data.schema_version !== "manual_medium_plan_v1"
      || data.status !== "approved_pending" || data.session !== session
      || !validFollowupId(data.approval_ref) || !validFollowupId(data._version)
      || !Array.isArray(data.plans) || data.plans.length < 1 || data.plans.length > 5) return null;
  const start = timestamp(data.display_from);
  const end = timestamp(data.expires_at);
  if (!Number.isFinite(start) || !Number.isFinite(end) || !Number.isFinite(now) || start >= end
      || cairoFollowupSession(start) !== session || cairoFollowupSession(end) !== session
      || cairoTimeFormatter.format(end) !== "20:00:00") return null;
  if (now < start || now >= end) return [];
  const byId = new Set<string>();
  const byTicker = new Set<string>();
  const result: MediumFollowup[] = [];
  for (const raw of data.plans) {
    const row = record(raw);
    if (row?.source !== "manual") return null;
    const rowExpiry = timestamp(row.expires_at);
    if (!Number.isFinite(rowExpiry) || rowExpiry !== end) return null;
    const p = parseCurrentFollowup(row, session, now);
    if (!p || byId.has(p.id) || byTicker.has(p.symbol)) return null;
    byId.add(p.id);
    byTicker.add(p.symbol);
    result.push(p);
  }
  return result;
}

/** Exact Cairo date keys, including today, with no weekend guess or renewal. */
export function retainedFollowupSessions(now: number): string[] {
  const current = Date.parse(cairoFollowupSession(now));
  if (!Number.isFinite(current)) return [];
  return Array.from({length: EXPIRED_FOLLOWUP_HISTORY_DAYS}, (_, i) =>
    new Date(current-i*86400000).toISOString().slice(0,10));
}

export function isRetainedExpiredFollowup(p: ExpiredMediumFollowup, now: number): boolean {
  return p.status === "expired" && Number.isFinite(now) && timestamp(p.expires_at) <= now
    && retainedFollowupSessions(now).includes(p.session);
}

/** At expiry, use the exact validated immutable plan, never its levels as an active signal. */
export function expireFollowup(p: MediumFollowup, now: number): ExpiredMediumFollowup | null {
  const expired: ExpiredMediumFollowup = { ...p, status: "expired", needs_confirmation: false };
  return isRetainedExpiredFollowup(expired, now) ? expired : null;
}

export function parseExpiredFollowup(value: unknown, now: number): ExpiredMediumFollowup | null {
  const p = record(value);
  if (!p || p.status !== "expired" || p.needs_confirmation !== false || !properDate(p.session)
      || !Number.isFinite(now) || !retainedFollowupSessions(now).includes(p.session)) return null;
  const end = timestamp(p.expires_at);
  if (!Number.isFinite(end) || end > now || cairoTimeFormatter.format(end) !== "20:00:00") return null;
  const pending = parseCurrentFollowup({...p,status:"pending",needs_confirmation:true}, p.session, end-1);
  return pending ? expireFollowup(pending, now) : null;
}

/** Validate the original approval at its immutable end, then relabel only as expired. */
export function projectExpiredFollowups(value: unknown, session: string, now: number): ExpiredMediumFollowup[] | null {
  if (!retainedFollowupSessions(now).includes(session)) return [];
  const data = record(value);
  if (!data) return null;
  const end = timestamp(data.expires_at);
  if (!Number.isFinite(end)) return null;
  if (end > now) return [];
  const pending = projectApprovedFollowups(value, session, end-1);
  return pending?.map(p => expireFollowup(p, now)!).filter(Boolean) ?? null;
}

export function followupHref(id: unknown): string | null {
  return validFollowupId(id) ? `/?market=egx&followup_id=${id}#${MANUAL_MEDIUM_SECTION_ID}` : null;
}
