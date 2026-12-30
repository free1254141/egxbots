import { cairoFollowupSession, validFollowupId, type MediumFollowup, type ExpiredMediumFollowup } from "./manual-medium-followup";

export const MANUAL_MEDIUM_ATTEMPT_KEY = "manual_medium_intraday_attempt_v1:";
export const MANUAL_MEDIUM_MODEL = "manual_reviewed";
type Row = Record<string, unknown>;
const symbolPattern = /^[A-Z][A-Z0-9_]{0,14}$/;
const timestampPattern = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$/;
const numericId = /^(?:[1-9]\d{0,18})$/;
const dayPattern = /^\d{4}-\d{2}-\d{2}$/;
function obj(v: unknown): Row | null { return v && typeof v === "object" && !Array.isArray(v) ? v as Row : null; }
function positive(v: unknown): v is number { return typeof v === "number" && Number.isFinite(v) && v > 0; }
function stamp(v: unknown): number { return typeof v === "string" && timestampPattern.test(v) ? Date.parse(v) : NaN; }
function cleanText(v: unknown): v is string {
  return typeof v === "string" && v.trim().length >= 8 && v.length <= 500 && !/[<>\r\n\u0000-\u001f]|:\/\//.test(v);
}
function same(a: unknown, b: unknown): boolean {
  if (a === b) return true;
  if (Array.isArray(a) && Array.isArray(b)) return a.length === b.length && a.every((v,i) => same(v,b[i]));
  const oa = obj(a), ob = obj(b);
  return Boolean(oa && ob && Object.keys(oa).length === Object.keys(ob).length
    && Object.keys(oa).every(k => Object.prototype.hasOwnProperty.call(ob,k) && same(oa[k],ob[k])));
}
function validDay(v: unknown): v is string {
  if (typeof v !== "string" || !dayPattern.test(v)) return false;
  const d = Date.parse(v);
  return Number.isFinite(d) && new Date(d).toISOString().slice(0,10) === v;
}
function factorClose(a: number,b: number): boolean {
  return Math.abs(a-b) <= 0.00000051 + Math.abs(b)*Number.EPSILON*4;
}
function scaled(old: unknown, next: unknown, factor: number, digits: number): boolean {
  if (!positive(old) || !positive(next)) return false;
  const tick = 10 ** -digits;
  return Math.abs(next - Math.round(next/tick)*tick) <= Number.EPSILON*Math.max(1,next)*8
    && Math.abs(next-old*factor) <= tick/2 + old*0.00000051 + Number.EPSILON*Math.max(1,next)*8;
}

/** The evaluator persists a rounded factor for each confirmed effective day.
 * Historic observed quote never changes; only the stock's current price basis
 * may be rebased. Compare exact persisted transitions against the audit chain.
 */
function verifyEntryBasis(row: Row, details: Row, entry: Row, original: number, now: number): { adjusted: boolean; current: number } | null {
  if (!positive(row.entry_price)) return null;
  const adjustments = row.adjustments;
  const ev = obj(details.evaluation);
  const chain = Array.isArray(adjustments) ? adjustments.filter(a=>obj(a)?.type === "corporate_action_rebase") : [];
  if (!chain.length) return row.entry_price === original && ev?.rebased !== true ? {adjusted:false,current:original} : null;
  if (chain.length > 50 || ev?.rebased !== true || !positive(ev.rebase_factor) ||
      !validDay(ev.last_evaluated_date) || !validDay(entry.price_date) ||
      ev.last_evaluated_date > cairoFollowupSession(now) ||
      obj(ev.original_barriers)?.entry_price !== original) return null;
  let previous = original, day = entry.price_date;
  const factors: number[] = [];
  const dates = new Map<string,number>();
  for (const raw of chain) {
    const adj = obj(raw);
    if (!adj || adj.confirmed !== true || adj.old_entry !== previous || !positive(adj.new_entry) ||
        !positive(adj.rebase_factor) || adj.rebase_factor === 1 || !validDay(adj.effective_after) ||
        adj.effective_after <= day || adj.effective_after > ev.last_evaluated_date ||
        (adj.action_date != null && adj.action_date !== adj.effective_after)) return null;
    const digits = previous*adj.rebase_factor < 2 ? 3 : 2;
    if (!scaled(previous,adj.new_entry,adj.rebase_factor,digits) ||
        !scaled(adj.old_target,adj.new_target,adj.rebase_factor,digits) ||
        !scaled(adj.old_stop,adj.new_stop,adj.rebase_factor,digits)) return null;
    previous = adj.new_entry;
    day = adj.effective_after;
    factors.push(adj.rebase_factor);
    dates.set(day,adj.rebase_factor);
  }
  if (previous !== row.entry_price) return null;
  // Lifecycle stores the latest evaluation run's factor, not necessarily the
  // lifetime product: permit an exact suffix of confirmed ordered transitions.
  let latestFactorFound = false;
  for (let start=0;start<factors.length;start++) {
    let suffix = 1, error = 0;
    for (let i=start;i<factors.length;i++) {
      // Individual stored factors have 6-decimal rounding of the actual
      // documented ratio; propagate that tiny bound along the same direction.
      error = error*(factors[i]+0.00000051) + Math.abs(suffix)*0.00000051 + 0.00000051;
      suffix = Math.round(suffix*factors[i]*1e6)/1e6;
    }
    if (Number.isFinite(suffix) && Math.abs(suffix-ev.rebase_factor) <= error) latestFactorFound=true;
  }
  if (!latestFactorFound) return null;
  // When the evaluator additionally recorded live corporate action evidence,
  // it must agree with a confirmed transition, even after later rebase runs.
  if (ev.verified_corporate_action != null) {
    const evidence = obj(ev.verified_corporate_action);
    if (!evidence || evidence.confirmed !== true || evidence.executed !== true ||
        !validDay(evidence.date) || !positive(evidence.factor) || !dates.has(evidence.date) ||
        !factorClose(evidence.factor,dates.get(evidence.date)!) ||
        !(evidence.provenance || evidence.source || evidence.source_url || evidence.url)) return null;
  }
  return {adjusted:true,current:row.entry_price};
}

function receiptPrice(v: unknown): number {
  return typeof v === "string" && /^\d+(?:\.\d+)?$/.test(v) ? Number(v) : NaN;
}

export const FOLLOWUP_HISTORY_DAYS = 30;
export const FOLLOWUP_HISTORY_LIMIT = 30;

const EXIT_REASONS = ["target_hit","stop_hit","time_exit","sector_distribution_exit","observed_target_hit","observed_stop_hit","corporate_action_adjustment"] as const;
type ExitReason = typeof EXIT_REASONS[number];
type ClosureBasis = "provider_delayed_point" | "certified_session_close" | "modeled_daily_reference" | "technical_cancellation" | "unverified";
export type FollowupClosure = {
  recorded_at: string | null;
  closed_on: string | null;
  basis: ClosureBasis;
  reason: ExitReason | null;
  exit_price: number | null;
  return_pct: number | null;
};
function knownReason(v: unknown): v is ExitReason {
  return EXIT_REASONS.includes(v as ExitReason);
}
function persistedUtc(v: unknown): number {
  // The existing evaluator explicitly writes naive datetime.utcnow() ISO.
  // Only this server-owned updated_at field uses that known UTC convention.
  const value = typeof v==="string" && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?$/.test(v) ? v+"Z" : v;
  return stamp(value);
}
function returnMatches(exit: number, basis: number, value: unknown, status: unknown): value is number {
  const expected = (exit/basis-1)*100;
  return typeof value==="number" && Number.isFinite(value) && Number.isFinite(expected)
    && Math.abs(value-expected)<=0.000051 && (status==="win" ? expected>=0 : status==="loss" && expected<0);
}
function delayedExitMatches(proof: Row, row: Row, date: string, after: number, updated: number): boolean {
  const a=stamp(proof.as_of),r=stamp(proof.recorded_at);
  return proof.source==="tradingview_quote_cache" && proof.version==="manual_medium_delayed_observation_v1"
      && proof.update_mode==="delayed_streaming_900" && proof.quote_delay_seconds===900
      && proof.symbol===row.symbol && proof.exchange==="EGX" && proof.execution==="observed_price_not_broker_fill"
      && positive(receiptPrice(proof.volume)) && Number.isFinite(a) && Number.isFinite(r)
      && Number.isFinite(after) && a>after && r<=updated && r-a>=900000 && r-a<=1500000
      && cairoFollowupSession(a)===date && cairoFollowupSession(r)===date;
}
function projectClosure(row: Row, details: Row, session: string, currentBasis: number, now: number): FollowupClosure | null {
  if (row.status==="open") return null;
  const ev = obj(details.evaluation);
  const updated = persistedUtc(row.updated_at);
  const validUpdated = Number.isFinite(updated) && updated <= now && cairoFollowupSession(updated)>=session;
  const recorded = validUpdated ? new Date(updated).toISOString() : null;
  const date = validDay(ev?.closed_on) && ev.closed_on>=session && validUpdated && ev.closed_on<=cairoFollowupSession(updated)
    ? ev.closed_on : null;
  const unknown: FollowupClosure = {recorded_at:recorded,closed_on:date,basis:"unverified",reason:null,exit_price:null,return_pct:null};
  if (!ev || !date || !validUpdated || !knownReason(ev.exit_reason)) return unknown;
  if (row.status==="cancelled") return ev.exit_reason==="corporate_action_adjustment"
    ? {...unknown,basis:"technical_cancellation",reason:ev.exit_reason} : unknown;
  if (!positive(row.exit_price) || !returnMatches(row.exit_price,currentBasis,row.profit_loss_pct,row.status)) return unknown;
  const reason=ev.exit_reason;
  if (date > session) {
    if (reason==="observed_stop_hit" && ev.execution==="observed_exit_price_not_broker_fill") {
      const proof=obj(ev.exit_evidence), prior=obj(ev.prior_stop_basis);
      const published=persistedUtc(row.created_at), stableVersion=stamp(prior?.version_at);
      if (!proof || !prior || !validDay(prior.session) || prior.session<session || prior.session>=date ||
          prior.session!==ev.last_evaluated_date || ev.live_management_policy!=="egx_public_medium_stop_only_v1" ||
          !Number.isFinite(published) || !Number.isFinite(stableVersion) || stableVersion<published ||
          !(cairoFollowupSession(stableVersion)<date) || !positive(row.stop_loss) || prior.stop_loss!==row.stop_loss ||
          row.exit_price>=row.stop_loss || receiptPrice(proof.price)!==row.exit_price ||
          !delayedExitMatches(proof,row,date,stableVersion,updated)) return unknown;
      return {...unknown,basis:"provider_delayed_point",reason,exit_price:row.exit_price,return_pct:row.profit_loss_pct};
    }
    // Preserve the evaluator's recorded later-session exit reference; it is
    // not a fill and does not share the same-day delayed-quote evidence kind.
    const reference=obj(ev.signal_reference);
    if (!reference || reference.ok!==true || reference.reason!=="confirmed_delayed_observed_price_not_fill" ||
        reference.price_date!==session || reference.observed_price!==obj(details.entry_snapshot)?.entry_price || reference.close!==null ||
        ev.last_evaluated_date!==date || !["target_hit","stop_hit","time_exit","sector_distribution_exit"].includes(reason) ||
        (reason==="target_hit" && row.exit_price!==row.target_price) ||
        (reason==="stop_hit" && row.exit_price>Number(row.stop_loss))) return unknown;
    return {...unknown,basis:"modeled_daily_reference",reason,exit_price:row.exit_price,return_pct:row.profit_loss_pct};
  }
  if (!["observed_stop_hit","observed_target_hit"].includes(reason) || ev.execution!=="observed_exit_price_not_broker_fill") return unknown;
  const proof=obj(ev.exit_evidence);
  const published=persistedUtc(row.created_at);
  if (!proof || !Number.isFinite(published) || receiptPrice(proof.price)!==row.exit_price || published>updated ||
      (reason==="observed_target_hit" ? row.exit_price<Number(row.target_price) : row.exit_price>Number(row.stop_loss))) return unknown;
  if (proof.kind==="certified_daily_close" && proof.source==="certified_daily_close_not_tick" && proof.session===session) {
    const verified=stamp(proof.row_verified_at);
    if (!Number.isFinite(verified) || verified<published || verified>updated || cairoFollowupSession(verified)!==session) return unknown;
    return {...unknown,basis:"certified_session_close",reason,exit_price:row.exit_price,return_pct:row.profit_loss_pct};
  }
  if (!delayedExitMatches(proof,row,session,published,updated)) return unknown;
  return {...unknown,basis:"provider_delayed_point",reason,exit_price:row.exit_price,return_pct:row.profit_loss_pct};
}

/** Retention keyed to authoritative closure day; unknown date stays unknown.
 * A recent terminal record with no date can be shown without a price or P&L.
 */
export function isRetainedClosedFollowup(plan: ActiveMediumFollowup, now: number): boolean {
  if (plan.status!=="closed" || !plan.closure) return false;
  const record = stamp(plan.closure.recorded_at);
  if (!Number.isFinite(record) || record>now) return false;
  const day = plan.closure.closed_on ?? cairoFollowupSession(record);
  const cutoff = new Date(Date.parse(cairoFollowupSession(now))-(FOLLOWUP_HISTORY_DAYS-1)*86400000).toISOString().slice(0,10);
  return validDay(day) && day>=cutoff && day<=cairoFollowupSession(now);
}

export type ActiveMediumFollowup = Pick<MediumFollowup, "id" | "symbol" | "exchange" | "session" | "reason_ar" | "conditions_ar" | "entry_trigger" | "entry_ceiling" | "reference_close" | "reference_session" | "target_price" | "stop_loss"> & {
  kind: "manual_observed_followup"; status: "confirmed" | "closed"; needs_confirmation: false;
  observed_price: number; observed_as_of: string; observed_recorded_at: string; quote_delay_seconds: 900;
  execution: "observed_price_not_broker_fill";
  basis_adjusted: boolean; current_entry_basis: number;
  closure: FollowupClosure | null;
};
export type DisplayMediumFollowup = MediumFollowup | ExpiredMediumFollowup | ActiveMediumFollowup;

export { isManualMediumRow } from "./systems-comparison";
export function watchIdFromActiveRow(v: unknown): string | null {
  const row = obj(v), source = obj(obj(row?.rich_details)?.recommendation_source);
  return validFollowupId(source?.watch_plan_id) ? source.watch_plan_id : null;
}

/** Validate persisted row + exact durable checkpoint; never treat quote alone as a fill. */
export function projectConfirmedMediumFollowup(value: unknown, checkpoint: unknown, now: number): ActiveMediumFollowup | null {
  const row = obj(value), cp = obj(checkpoint);
  const details = obj(row?.rich_details), source = obj(details?.recommendation_source), entry = obj(details?.entry_snapshot);
  const proposed = obj(cp?.proposed), proposedDetails = obj(proposed?.rich_details);
  const receipt = obj(entry?.quote_receipt);
  if (!row || !cp || !details || !source || !entry || !receipt || !proposed || !proposedDetails ||
      row.model_name !== MANUAL_MEDIUM_MODEL || row.exchange !== "EGX" || row.is_public !== true ||
      row.signal !== "BUY" || !["open","win","loss","cancelled"].includes(String(row.status)) ||
      row.precision !== null || row.risk_adjusted_return !== null || !validFollowupId(row.batch_id) ||
      !numericId.test(String(row.id)) || !validFollowupId(source.watch_plan_id) ||
      source.kind !== "manual" || source.version !== "manual_medium_v1" ||
      !((source.activation_mode === "approved_numeric_intraday_rules" && source.technical_conditions_confirmed === true) ||
        (source.activation_mode === "approved_range_only_v1" && source.technical_conditions_confirmed === false &&
          source.range_confirmed === true && validDay(source.original_watch_session))) ||
      !validFollowupId(source.decision_id) || typeof row.symbol !== "string" || !symbolPattern.test(row.symbol) ||
      cp.status !== "confirmed" || !validFollowupId(cp._version) || cp.plan_id !== source.watch_plan_id ||
      cp.batch_id !== row.batch_id || cp.row_id !== String(row.id) ||
      proposed.model_name !== MANUAL_MEDIUM_MODEL || proposed.exchange !== "EGX" ||
      proposed.signal !== "BUY" || proposed.is_public !== true || proposed.symbol !== row.symbol ||
      proposed.batch_id !== row.batch_id || proposed.precision !== null || proposed.risk_adjusted_return !== null ||
      !same(proposedDetails.recommendation_source,source) || !same(proposedDetails.entry_snapshot,entry) ||
      !same(cp.quote_receipt,receipt)) return null;
  const price = receiptPrice(receipt.price), volume = receiptPrice(receipt.volume);
  const asOf = stamp(receipt.as_of), recorded = stamp(receipt.recorded_at), approval = stamp(source.approved_at);
  const session = entry.price_date;
  if (!positive(price) || !positive(volume) || !Number.isFinite(now) || !Number.isFinite(approval) ||
      !Number.isFinite(asOf) || !Number.isFinite(recorded) || recorded > now ||
      approval > recorded || approval > asOf ||
      recorded-asOf < 900000 || recorded-asOf > 1500000 ||
      typeof session !== "string" || !dayPattern.test(session) ||
      cairoFollowupSession(asOf) !== session || cairoFollowupSession(recorded) !== session ||
      receipt.source !== "tradingview_quote_cache" || receipt.version !== "manual_medium_delayed_observation_v1" ||
      receipt.update_mode !== "delayed_streaming_900" || receipt.quote_delay_seconds !== 900 ||
      receipt.symbol !== row.symbol || receipt.exchange !== "EGX" || receipt.execution !== "observed_price_not_broker_fill" ||
      entry.entry_price !== price || proposed.entry_price !== price ||
      !positive(entry.entry_trigger) || !positive(entry.entry_ceiling) || price < entry.entry_trigger || price > entry.entry_ceiling ||
      !positive(entry.reference_close) || typeof entry.reference_session !== "string" ||
      !dayPattern.test(entry.reference_session) || entry.reference_session >= session ||
      !positive(entry.target_price) || !positive(entry.stop_loss) || !(entry.stop_loss < price && price < entry.target_price) ||
      !positive(row.target_price) || !positive(row.stop_loss) ||
      !cleanText(entry.reason_ar) || !Array.isArray(entry.conditions_ar) || entry.conditions_ar.length < 1 ||
      entry.conditions_ar.length > 4 || !entry.conditions_ar.every(cleanText)) return null;
  const basis=verifyEntryBasis(row,details,entry,price,now);
  if (!basis) return null;
  return {
    basis_adjusted: basis.adjusted, current_entry_basis: basis.current,
    closure: projectClosure(row,details,session,basis.current,now),
    id: source.watch_plan_id, symbol: row.symbol, exchange: "EGX", session,
    kind: "manual_observed_followup", status: row.status === "open" ? "confirmed" : "closed",
    observed_price: price, observed_as_of: String(receipt.as_of), observed_recorded_at: String(receipt.recorded_at),
    quote_delay_seconds: 900, execution: "observed_price_not_broker_fill",
    entry_trigger: entry.entry_trigger, entry_ceiling: entry.entry_ceiling, reference_close: entry.reference_close,
    reference_session: entry.reference_session, target_price: row.target_price, stop_loss: row.stop_loss,
    reason_ar: entry.reason_ar.trim(), conditions_ar: entry.conditions_ar.map(v=>v.trim()),
    needs_confirmation: false,
  };
}

/** Parse only public projection for the private Home client or app deep link. */
export function parseObservedFollowup(value: unknown, now: number): ActiveMediumFollowup | null {
  const p = obj(value);
  if (!p || !validFollowupId(p.id) || typeof p.symbol !== "string" || !symbolPattern.test(p.symbol) ||
      p.kind !== "manual_observed_followup" || !["confirmed","closed"].includes(String(p.status)) ||
      p.exchange !== "EGX" || p.needs_confirmation !== false || p.execution !== "observed_price_not_broker_fill" ||
      p.quote_delay_seconds !== 900 || typeof p.basis_adjusted !== "boolean" || !positive(p.current_entry_basis) ||
      (!p.basis_adjusted && p.current_entry_basis !== p.observed_price) || !positive(p.observed_price) || !positive(p.target_price) || !positive(p.stop_loss) ||
      !positive(p.entry_trigger) || !positive(p.entry_ceiling) || !(p.entry_trigger <= p.observed_price && p.observed_price <= p.entry_ceiling) ||
      !positive(p.reference_close) || typeof p.reference_session !== "string" || !dayPattern.test(p.reference_session) ||
      typeof p.session !== "string" || !dayPattern.test(p.session) || p.reference_session >= p.session ||
      !cleanText(p.reason_ar) || !Array.isArray(p.conditions_ar) || p.conditions_ar.length < 1 ||
      p.conditions_ar.length > 4 || !p.conditions_ar.every(cleanText)) return null;
  const a=stamp(p.observed_as_of),r=stamp(p.observed_recorded_at);
  if (!Number.isFinite(a) || !Number.isFinite(r) || !Number.isFinite(now) || r>now ||
      r-a<900000 || r-a>1500000 || cairoFollowupSession(a)!==p.session || cairoFollowupSession(r)!==p.session) return null;
  if (p.status==="confirmed" && p.closure!==null) return null;
  if (p.status==="closed") {
    const c=obj(p.closure);
    if (!c || !["provider_delayed_point","certified_session_close","modeled_daily_reference","technical_cancellation","unverified"].includes(String(c.basis)) ||
        (c.closed_on!==null && (!validDay(c.closed_on) || c.closed_on<p.session)) ||
        (c.recorded_at!==null && (!Number.isFinite(stamp(c.recorded_at)) || stamp(c.recorded_at)>now))) return null;
    if (["technical_cancellation","unverified"].includes(String(c.basis))) {
      if (c.exit_price!==null || c.return_pct!==null ||
          (c.basis==="technical_cancellation" ? c.reason!=="corporate_action_adjustment" : c.reason!==null)) return null;
    } else {
      if (!positive(c.exit_price) || typeof c.return_pct!=="number" || !Number.isFinite(c.return_pct) ||
          !knownReason(c.reason) || !c.closed_on || !c.recorded_at ||
          Math.abs(c.return_pct - (c.exit_price/p.current_entry_basis-1)*100)>0.000051) return null;
    }
  }
  return p as unknown as ActiveMediumFollowup;
}
