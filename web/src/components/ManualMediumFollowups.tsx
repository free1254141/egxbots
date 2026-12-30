"use client";

import * as Dialog from "@radix-ui/react-dialog";
import { useEffect, useState } from "react";
import { Calendar, X } from "lucide-react";
import { useTheme } from "@/contexts/ThemeContext";
import { getCanonicalStockName } from "@/lib/ai/stock-names";
import ManualMediumFollowupChart from "./ManualMediumFollowupChart";
import { RecommendationDetailHeader } from "./RecommendationDetailFrame";
import RecommendationDetailLevels from "./RecommendationDetailLevels";
import detailStyles from "./RecommendationDetail.module.css";
import {
  cairoFollowupSession,
  MANUAL_MEDIUM_SECTION_ID,
  parseCurrentFollowup,
  parseMonitoringFollowup,
  followupDisplayEnd,
  parseExpiredFollowup,
  expireFollowup,
  isRetainedExpiredFollowup,
  EXPIRED_FOLLOWUP_HISTORY_LIMIT,
  validFollowupId,
} from "@/lib/manual-medium-followup";

import { FOLLOWUP_HISTORY_LIMIT, isRetainedClosedFollowup, parseObservedFollowup, type DisplayMediumFollowup, type FollowupClosure } from "@/lib/manual-medium-active";

type LoadState = { viewer: string; kind: "loading" | "unavailable" | "locked" }
  | { viewer: string; kind: "ready"; plans: DisplayMediumFollowup[]; historyTruncated: boolean; expiredTruncated: boolean };

const priceFormat = new Intl.NumberFormat("en-US", { maximumFractionDigits: 6, useGrouping: false });

function readSelectedFollowup(): string | null {
  const id = new URL(window.location.href).searchParams.get("followup_id");
  return validFollowupId(id) ? id : null;
}

function entryRange(plan: DisplayMediumFollowup): string {
  return plan.entry_trigger === plan.entry_ceiling
    ? priceFormat.format(plan.entry_trigger)
    : `${priceFormat.format(plan.entry_trigger)}–${priceFormat.format(plan.entry_ceiling)}`;
}

function followupStatus(plan: DisplayMediumFollowup, isAr: boolean): string {
  return plan.kind === "manual_conditional_plan"
    ? (plan.status === "expired" ? (isAr ? "انتهت المتابعة دون دخول" : "Watch ended without entry") : (isAr ? "في انتظار تحقق الدخول" : "Entry not confirmed"))
    : plan.status === "closed"
      ? (isAr ? "متابعة مغلقة" : "Closed followup")
      : (isAr ? "تم رصد تحقق الدخول" : "Observed entry confirmed");
}

function Levels({ plan, isAr }: { plan: DisplayMediumFollowup; isAr: boolean }) {
  const conditionalEntry = entryRange(plan);
  const levels = [
    [plan.kind === "manual_observed_followup" ? (isAr ? "سعر مرصود" : "Observed price") : (isAr ? "شرط الدخول" : "Entry range"), plan.kind === "manual_observed_followup" ? priceFormat.format(plan.observed_price) : conditionalEntry, "text-amber-800 dark:text-amber-300"],
    [plan.kind === "manual_observed_followup" && plan.basis_adjusted ? (isAr ? "الهدف المعدل" : "Adjusted target") : (isAr ? "الهدف" : "Target"), priceFormat.format(plan.target_price), "text-emerald-800 dark:text-emerald-300"],
    [plan.kind === "manual_observed_followup" && plan.basis_adjusted ? (isAr ? "الوقف المعدل" : "Adjusted stop") : (isAr ? "وقف الخسارة" : "Stop"), priceFormat.format(plan.stop_loss), "text-rose-800 dark:text-rose-300"],
  ];
  return (
    <dl className="grid min-w-0 grid-cols-3 gap-1.5 sm:gap-3">
      {levels.map(([label, value, tone]) => (
        <div key={label} className="min-w-0 rounded-xl border border-zinc-300 bg-white px-1.5 py-2 dark:border-zinc-700 dark:bg-zinc-950 sm:px-3">
          <dt className="text-[11px] font-bold leading-tight text-zinc-700 dark:text-zinc-300">{label}</dt>
          <dd dir="ltr" className={`mt-1 break-words text-[13px] font-black tabular-nums [overflow-wrap:anywhere] sm:text-base ${tone}`}>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

function ClosureDetails({closure,isAr}:{closure:FollowupClosure;isAr:boolean}) {
  const labels:Record<string,[string,string]>={
    target_hit:["بلوغ الهدف","Target reached"], stop_hit:["وقف الخسارة","Stop reached"],
    observed_target_hit:["رصد بلوغ الهدف","Observed target reached"], observed_stop_hit:["رصد وقف الخسارة","Observed stop reached"],
    time_exit:["انتهاء مدة المتابعة","Time limit"], sector_distribution_exit:["ضعف القطاع","Sector weakness"],
    corporate_action_adjustment:["إلغاء تقني بسبب إجراء رأسمالي","Technical corporate-action cancellation"],
  };
  const basis:Record<FollowupClosure["basis"],[string,string]>={
    provider_delayed_point:["سعر مرصود من المزود المتأخر 15 دقيقة","15-minute delayed provider exit observation"],
    certified_session_close:["سعر الإغلاق اليومي المعتمد","Certified daily closing price"],
    modeled_daily_reference:["نتيجة متابعة محسوبة على أسعار الجلسة","Modeled daily-session reference outcome"],
    technical_cancellation:["إلغاء تقني دون نتيجة مالية مثبتة","Technical cancellation, no verified return"],
    unverified:["نتيجة قيد التحقق — لا توجد نتيجة مالية مؤكدة","Outcome under review — no verified financial result"],
  };
  const language=isAr?0:1;
  return <div className="mt-2 min-w-0 rounded-xl border border-zinc-300 bg-white p-2 text-xs font-bold leading-relaxed dark:border-zinc-700 dark:bg-zinc-950">
    <p>{basis[closure.basis][language]}{closure.closed_on && <> · <bdi>{closure.closed_on}</bdi></>}</p>
    {closure.reason && labels[closure.reason] && <p>{isAr?"سبب الإغلاق":"Exit reason"}: {labels[closure.reason][language]}</p>}
    {closure.exit_price!==null && closure.return_pct!==null && <div className="mt-1 flex flex-wrap gap-x-3">
      <span>{isAr?"سعر الخروج المرجعي":"Reference exit price"}: <bdi>{priceFormat.format(closure.exit_price)} EGP</bdi></span>
      <span>{isAr?"العائد المرجعي":"Reference return"}: <bdi>{closure.return_pct.toFixed(2)}%</bdi></span>
    </div>}
    <p className="text-zinc-700 dark:text-zinc-300">{isAr?"ليس تنفيذًا فعليًا أو عائدًا محققًا للعميل.":"Not a broker execution or realized customer return."}</p>
  </div>;
}

export default function ManualMediumFollowups({ viewerId, isAr, onConfirmedCount }: { viewerId: string; isAr: boolean; onConfirmedCount?: (count: number) => void }) {
  const { theme } = useTheme();
  const isDark = theme === "dark";
  const tone = (dark: string, light: string) => isDark ? dark : light;
  const [state, setState] = useState<LoadState>({ viewer: viewerId, kind: "loading" });
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);
  const [expiryTick, setExpiryTick] = useState(0);
  useEffect(() => {
    if (!onConfirmedCount || state.viewer!==viewerId || state.kind==="loading") return;
    onConfirmedCount(state.kind==="ready"
      ? new Set(state.plans.filter(p=>p.kind==="manual_observed_followup"&&p.status==="confirmed").map(p=>p.id)).size
      : 0);
  },[state,viewerId,onConfirmedCount]);
  const refreshable = state.viewer === viewerId && state.kind === "ready" && state.plans.some(p=>p.status==="confirmed" || (p.status==="pending" && followupDisplayEnd(p)>Date.now()));
  const pollMs=state.viewer===viewerId && state.kind==="ready" && state.plans.some(p=>p.status==="confirmed") ? 300_000 : 900_000;
  useEffect(() => {
    if (!refreshable) return;
    // The delayed provider does not warrant frequent polling. Read fresh
    // private state only while visible: five minutes for an observed entry,
    // fifteen minutes for pending watches. No extra daily-job polling.
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") setRetry(i => i+1);
    }, pollMs);
    return () => window.clearInterval(timer);
  }, [viewerId, refreshable, pollMs]);

  useEffect(() => {
    const syncSelection = () => setSelectedId(readSelectedFollowup());
    syncSelection();
    const syncHistoryLink = () => { syncSelection(); setRetry(i=>i+1); };
    window.addEventListener("popstate", syncHistoryLink);
    const refreshOnReturn = () => { if (document.visibilityState === "visible") setRetry(i=>i+1); };
    document.addEventListener("visibilitychange", refreshOnReturn);
    return () => {
      window.removeEventListener("popstate", syncHistoryLink);
      document.removeEventListener("visibilitychange", refreshOnReturn);
    };
  }, [viewerId]);

  useEffect(() => {
    const controller = new AbortController();
    setState(current => current.viewer === viewerId && current.kind === "ready" ? current : { viewer: viewerId, kind: "loading" });
    void (async () => {
      try {
        // Private same-origin endpoint. Never cache or route plan data through
        // the shared public browser caches.
        const query=new URLSearchParams({market:"egx"});
        const linked=readSelectedFollowup();
        if (linked) query.set("followup_id",linked);
        const res = await fetch("/api/ai_bot/manual-medium-plans?"+query.toString(), {
          credentials: "same-origin", cache: "no-store", signal: controller.signal,
        });
        if (controller.signal.aborted) return;
        if (res.status === 401 || res.status === 403) {
          setState({ viewer: viewerId, kind: "locked" });
          return;
        }
        if (!res.ok) throw new Error("Followups unavailable");
        const data = await res.json();
        if (controller.signal.aborted) return;
        if (!Array.isArray(data?.plans) || data.plans.length > 5 || !Array.isArray(data?.active) || data.active.length > 50 || !Array.isArray(data?.history) || data.history.length > FOLLOWUP_HISTORY_LIMIT+1 || typeof data.history_truncated!=="boolean"
          || !Array.isArray(data?.expired) || data.expired.length > EXPIRED_FOLLOWUP_HISTORY_LIMIT+1 || typeof data.expired_truncated!=="boolean") throw new Error("Invalid followups");
        const now = Date.now();
        const session = cairoFollowupSession(now);
        if (data.plans.length && typeof data.session !== "string") throw new Error("Invalid followup session");
        const active = data.active.map((p: unknown) => parseObservedFollowup(p,now));
        const history = data.history.map((p: unknown) => parseObservedFollowup(p,now));
        if (active.some((p: DisplayMediumFollowup | null)=>p?.status!=="confirmed") ||
          history.some((p: DisplayMediumFollowup | null)=>p?.kind!=="manual_observed_followup" || !isRetainedClosedFollowup(p,now))) throw new Error("Invalid followup groups");
        const expired = data.expired.map((p:unknown) => parseExpiredFollowup(p,now));
        const pending = data.plans.map((p:unknown) => {
          const raw = p && typeof p==="object" ? p as Record<string,unknown> : null;
          if (!raw || raw.status!=="pending" || raw.needs_confirmation!==true) return null;
          if (raw.monitoring===true) return parseMonitoringFollowup(raw,now);
          if (raw.session!==data.session) return null;
          return parseCurrentFollowup(raw,session,now)
            ?? parseExpiredFollowup({...raw,status:"expired",needs_confirmation:false},now);
        });
        const plans = [...active,...pending,...history,...expired];
        if (!plans.every((p: DisplayMediumFollowup | null): p is DisplayMediumFollowup => p !== null) || new Set(plans.map((p: DisplayMediumFollowup)=>p.id)).size !== plans.length) {
          throw new Error("Invalid followup records");
        }
        setState({ viewer: viewerId, kind: "ready", plans, historyTruncated:data.history_truncated, expiredTruncated:data.expired_truncated });
      } catch {
        if (!controller.signal.aborted) setState({ viewer: viewerId, kind: "unavailable" });
      }
    })();
    return () => controller.abort();
  }, [viewerId, retry]);

  useEffect(() => {
    if (state.viewer !== viewerId || state.kind !== "ready") return;
    const now = Date.now();
    const expirations = state.plans.flatMap(p => p.status === "pending" ? [followupDisplayEnd(p)] : []).filter(ms => Number.isFinite(ms) && ms > now);
    if (!expirations.length) return;
    const timer = window.setTimeout(() => { setExpiryTick(t => t + 1); setRetry(i => i+1); }, Math.min(...expirations) - now + 20);
    return () => window.clearTimeout(timer);
  }, [state, viewerId, expiryTick]);

  const now = Date.now();
  const plans = state.viewer === viewerId && state.kind === "ready"
    ? state.plans.flatMap((p):DisplayMediumFollowup[] => {
      if (p.kind === "manual_observed_followup") return p.status==="confirmed" || isRetainedClosedFollowup(p,now) ? [p] : [];
      if (p.status === "expired") return isRetainedExpiredFollowup(p,now) ? [p] : [];
      if (followupDisplayEnd(p) > now) return [p];
      // At the exact client expiry instant, never keep showing a stale active
      // price range while the private route checks for a durable observation.
      const expired = expireFollowup(p,now);
      return expired ? [expired] : [];
    })
    : [];
  const currentPlans = plans.filter(p=>p.status==="pending"||p.status==="confirmed");
  const expiredPlans = plans.filter(p=>p.status==="expired");
  // Only a verified exact id may cause a dialog. No fallback to another pick.
  const selected = selectedId ? plans.find(p => p.id === selectedId) : null;
  const heading = isAr ? "متابعة المدى المتوسط" : "Medium-term followups";

  function closeDetail() {
    setSelectedId(null);
    const url = new URL(window.location.href);
    if (url.searchParams.has("followup_id")) {
      url.searchParams.delete("followup_id");
      window.history.replaceState(window.history.state, "", url);
    }
  }

  // Do not display an entitlement upsell section to every free viewer;
  // show only the no-access message to an exact notification-link visitor.
  if (state.viewer !== viewerId || (state.kind === "locked" && !selectedId)) return null;

  function renderCard(plan:DisplayMediumFollowup) {
    return (
          <article key={plan.id} className="relative min-w-0 rounded-2xl border border-zinc-300 bg-zinc-50 p-3 dark:border-zinc-700 dark:bg-zinc-900">
            <div className="mb-2 flex min-w-0 flex-wrap items-center justify-between gap-2">
              <h3 dir="ltr" className="break-all text-base font-black text-zinc-950 dark:text-white">{plan.symbol}</h3>
              <span className="text-xs font-bold text-zinc-700 dark:text-zinc-300">{followupStatus(plan, isAr)}</span>
            </div>
            {plan.kind==="manual_conditional_plan" && plan.status==="pending" && plan.monitoring && <p className="mb-2 text-xs font-bold text-amber-800 dark:text-amber-300">{isAr?"متابعة مستمرة من":"Monitoring since"} <bdi>{plan.session}</bdi> · {isAr?"دون دخول مؤكد":"No confirmed entry"}</p>}
            {plan.status==="expired" && <p className="mb-2 text-xs font-bold text-zinc-700 dark:text-zinc-300">
              {plan.watch_end_reason && <>{plan.watch_end_reason==="stop_before_entry"?(isAr?"رُصد الوقف قبل الدخول":"Stop observed before entry"):(isAr?"رُصد الهدف قبل الدخول":"Target observed before entry")} · </>}{isAr?"جلسة بدء المتابعة":"Original watch session"}: <bdi>{plan.session}</bdi> · {isAr?"لا توجد نتيجة دخول مؤكدة؛ المستويات تاريخية وليست إشارة حالية.":"No confirmed entry outcome; these are historical levels, not a current signal."}
            </p>}
            <Levels plan={plan} isAr={isAr} />
            {plan.kind==="manual_conditional_plan" && plan.status==="pending" && plan.first_range_evidence && <p className="mt-1 text-xs font-bold text-emerald-800 dark:text-emerald-300">
              {isAr?"رُصد سعر داخل نطاق الدخول":"Price observed inside entry range"} <bdi>{priceFormat.format(plan.first_range_evidence.price)}</bdi> · <bdi>{plan.first_range_evidence.session}</bdi>
              {" · "}{isAr?"لم يُؤكد دخول الصفقة بعد":"Trade entry not yet confirmed"}
            </p>}
            {plan.kind==="manual_conditional_plan" && plan.status==="pending" && plan.monitoring_review && <p className="mt-1 text-xs font-bold text-zinc-700 dark:text-zinc-300">
              {isAr?"آخر مراجعة":"Last review"} <bdi>{plan.monitoring_review.session}</bdi> · {plan.monitoring_review.price===null
                ? (isAr?"سعر غير مؤكد":"Unverified price")
                : <><bdi>{priceFormat.format(plan.monitoring_review.price)}</bdi> · {plan.monitoring_review.inside_range?(isAr?"داخل النطاق؛ التأكيد مطلوب":"Inside range; confirmation required"):(isAr?"خارج النطاق":"Outside range")}</>}
            </p>}
            {plan.kind === "manual_observed_followup" && plan.basis_adjusted && <p className="mt-1 text-xs font-bold text-zinc-700 dark:text-zinc-300">{isAr ? "تم تعديل أساس الأسعار بعد إجراء رأسمالي؛ المرجع الحالي:" : "Price basis adjusted after corporate action; current reference:"} <bdi>{priceFormat.format(plan.current_entry_basis)}</bdi></p>}
            {plan.kind === "manual_observed_followup" && <p className="mt-1 text-xs font-bold text-zinc-700 dark:text-zinc-300">{isAr ? "بيانات متأخرة 15 دقيقة، ليست تنفيذًا فعليًا" : "15-minute delayed data, not a broker fill"}</p>}
            {plan.kind==="manual_observed_followup" && plan.closure && <ClosureDetails closure={plan.closure} isAr={isAr} />}
            <p className="mt-2 line-clamp-2 break-words text-sm leading-relaxed text-zinc-800 dark:text-zinc-200" dir="auto">{plan.reason_ar}</p>
            <button type="button" onClick={() => setSelectedId(plan.id)} className="mt-2 min-h-11 w-full rounded-xl bg-zinc-900 after:absolute after:inset-0 after:rounded-2xl px-3 font-black text-white focus-visible:outline focus-visible:outline-2 focus-visible:outline-amber-600 dark:bg-zinc-100 dark:text-zinc-950" aria-label={`${isAr ? "تفاصيل متابعة" : "Followup details"} ${plan.symbol}`}>
              {isAr ? "تفاصيل المتابعة" : "View followup"}
            </button>
          </article>
    );
  }
  return (
    <section id={MANUAL_MEDIUM_SECTION_ID} aria-label={heading} dir={isAr ? "rtl" : "ltr"}
      className="mx-auto w-full max-w-6xl scroll-mt-20 px-4 py-5 sm:px-6 sm:py-8">
      <div className="flex min-w-0 flex-wrap items-center justify-between gap-2">
        <h2 className="text-lg font-black text-zinc-950 dark:text-white sm:text-2xl">{heading}</h2>
        <span className="rounded-full border border-amber-300 bg-amber-100 px-3 py-1 text-xs font-black text-amber-900 dark:border-amber-700 dark:bg-amber-950 dark:text-amber-200">{isAr ? "متابعات مستقلة" : "Separate followups"}</span>
      </div>
      {state.kind === "loading" && <p role="status" className="py-3 text-sm text-zinc-700 dark:text-zinc-300">{isAr ? "جاري تحميل المتابعة…" : "Loading followups…"}</p>}
      {state.kind === "locked" && <p role="status" className="py-3 text-sm text-zinc-700 dark:text-zinc-300">{isAr ? "هذه المتابعة متاحة لمشتركي PRO." : "This followup requires PRO."}</p>}
      {state.kind === "unavailable" && (
        <div role="status" className="mt-2 flex flex-wrap items-center gap-2 text-sm text-zinc-800 dark:text-zinc-200">
          <span>{isAr ? "تعذّر تحميل المتابعة الآن." : "Followups are temporarily unavailable."}</span>
          <button type="button" onClick={() => setRetry(i => i + 1)} className="min-h-11 rounded-lg border border-zinc-400 px-3 font-black focus-visible:outline focus-visible:outline-2 focus-visible:outline-amber-600">{isAr ? "إعادة المحاولة" : "Retry"}</button>
        </div>
      )}
      {state.kind === "ready" && (!plans.length || (selectedId && !selected)) && <p role="status" className="py-3 text-sm text-zinc-700 dark:text-zinc-300">{selectedId
        ? (isAr ? "المتابعة المطلوبة غير متاحة الآن أو انتهت صلاحيتها." : "This followup is unavailable or expired.")
        : (isAr ? "لا توجد متابعات معتمدة للجلسة." : "No approved followups for this session.")}</p>}
      <div className="mt-3 grid min-w-0 gap-3 md:grid-cols-2 lg:grid-cols-3">
        {currentPlans.map(renderCard)}
      </div>
      {expiredPlans.length > 0 && (
        <details open={currentPlans.length===0} className="mt-5 rounded-xl border border-zinc-300 p-3 dark:border-zinc-700">
          <summary className="flex min-h-11 cursor-pointer items-center gap-2 font-black text-zinc-950 focus-visible:outline focus-visible:outline-2 focus-visible:outline-amber-600 dark:text-white">
            {isAr?"متابعات سابقة انتهت دون دخول":"Watches ended without entry"} <bdi>({expiredPlans.length})</bdi>
          </summary>
          <p className="mt-1 text-xs font-bold text-zinc-700 dark:text-zinc-300">{isAr?"لا يوجد دخول مؤكد لهذه المتابعات. تنتهي فقط عند فقد شروطها.":"No confirmed entry. Watches end when invalidated."}</p>
          {state.kind==="ready" && state.expiredTruncated && <p className="text-xs text-zinc-700 dark:text-zinc-300">{isAr?"تُعرض أحدث السجلات ضمن الحد المحدد.":"Showing the latest records within the list limit."}</p>}
          <div className="mt-2 grid min-w-0 gap-3 md:grid-cols-2 lg:grid-cols-3">{expiredPlans.map(renderCard)}</div>
        </details>
      )}
      {plans.some(p=>p.status==="closed") && (
        <details className="mt-5 rounded-xl border border-zinc-300 p-3 dark:border-zinc-700">
          <summary className="flex min-h-11 cursor-pointer items-center gap-2 font-black text-zinc-950 focus-visible:outline focus-visible:outline-2 focus-visible:outline-amber-600 dark:text-white">{isAr?"سجل المتابعات المغلقة":"Closed followup history"} <bdi>({plans.filter(p=>p.status==="closed").length})</bdi></summary>
          <p className="mt-1 text-xs font-bold text-zinc-700 dark:text-zinc-300">{isAr?"آخر 30 يومًا • المتابعات مستقلة عن أداء الموديلات":"Last 30 days • separate from automated model performance"}</p>
          {state.kind==="ready" && state.historyTruncated && <p className="text-xs text-zinc-700 dark:text-zinc-300">{isAr?"تُعرض أحدث السجلات ضمن الحد المحدد.":"Showing the latest records within the list limit."}</p>}
          <div className="mt-2 grid min-w-0 gap-3 md:grid-cols-2 lg:grid-cols-3">{plans.filter(p=>p.status==="closed").map(renderCard)}</div>
        </details>
      )}

      <Dialog.Root open={Boolean(selected)} onOpenChange={open => { if (!open) closeDetail(); }}>
        {selected && (() => {
          const { name_ar, name_en } = getCanonicalStockName(selected.symbol);
          const pending = selected.kind === "manual_conditional_plan";
          const currency = isAr ? "ج.م" : "EGP";
          const formatCairo = new Intl.DateTimeFormat(isAr ? "ar-EG" : "en-GB", {
            timeZone: "Africa/Cairo", dateStyle: "medium", timeStyle: "short",
          });
          const closeLabel = isAr ? "إغلاق تفاصيل المتابعة" : "Close followup details";
          const summary = pending
            ? (selected.status==="expired"
              ? (isAr ? "انتهت المتابعة دون دخول مؤكد، وهذه مستويات تاريخية فقط." : "The plan expired; no confirmed entry outcome. Historical levels only.")
              : (isAr ? "الدخول مشروط ولم يتأكد بعد" : "Conditional plan; no entry confirmed"))
            : (isAr ? "بيانات مزود السوق متأخرة 15 دقيقة؛ السعر المرصود ليس تنفيذًا من وسيط." : "Provider data is 15 minutes delayed; the observed price is not a broker fill.");

          return (
            <Dialog.Portal>
              <Dialog.Overlay className="fixed inset-0 z-[2147483646] bg-black/70" />
              <div className={`pointer-events-none fixed inset-0 z-[2147483647] grid place-items-center ${detailStyles.overlay}`}>
                <Dialog.Content dir={isAr ? "rtl" : "ltr"}
                  className={`pointer-events-auto ${detailStyles.panel} flex h-full max-w-6xl flex-col overflow-hidden rounded-2xl border shadow-2xl ${tone("border-zinc-700 bg-zinc-950 text-white", "border-zinc-300 bg-white text-zinc-950")}`}>
                  <RecommendationDetailHeader
                    isDark={isDark}
                    symbol={selected.symbol}
                    name={isAr ? name_ar : name_en}
                    eyebrow={isAr ? "تفاصيل المتابعة" : "Followup details"}
                    title={<Dialog.Title asChild><bdi>{selected.symbol}</bdi></Dialog.Title>}
                    closeAction={(
                      <Dialog.Close className={`${detailStyles.action} grid place-items-center rounded-lg border transition-colors ${tone("border-zinc-700 bg-zinc-800 text-white hover:bg-zinc-700", "border-zinc-300 bg-white text-zinc-900 hover:bg-zinc-100")}`} aria-label={closeLabel}>
                        <X className="h-5 w-5" aria-hidden="true" />
                      </Dialog.Close>
                    )}
                    badges={<>
                      <span className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-xs font-bold ${tone("border-zinc-700 text-zinc-200", "border-zinc-300 text-zinc-700")}`}>
                        <span aria-label={isAr ? "مصر" : "Egypt"} role="img">🇪🇬</span><bdi>{selected.exchange}</bdi>
                      </span>
                      <span className="inline-flex items-center gap-1 rounded-md bg-amber-100 px-2 py-0.5 text-xs font-black text-amber-900 dark:bg-amber-950 dark:text-amber-200">
                        {followupStatus(selected, isAr)}
                      </span>
                    </>}
                  />
                  <div className={`relative z-10 flex-1 ${detailStyles.scroller}`} style={{ scrollbarWidth: "thin" }}>
                    <div className="mx-auto max-w-6xl space-y-4 p-3 sm:space-y-6 sm:p-6">
                      <RecommendationDetailLevels
                        isAr={isAr}
                        dark={isDark}
                        currencyLabel={currency}
                        ariaLabel={isAr ? "مستويات المتابعة" : "Followup levels"}
                        levels={[
                          { kind: "entry", label: pending ? (isAr ? "شرط الدخول" : "Entry range") : (isAr ? "سعر مرصود" : "Observed price"), value: pending ? entryRange(selected) : priceFormat.format(selected.observed_price) },
                          { kind: "target", label: !pending && selected.basis_adjusted ? (isAr ? "الهدف المعدل" : "Adjusted target") : (isAr ? "الهدف" : "Target"), value: priceFormat.format(selected.target_price) },
                          { kind: "stop", label: !pending && selected.basis_adjusted ? (isAr ? "الوقف المعدل" : "Adjusted stop") : (isAr ? "وقف الخسارة" : "Stop loss"), value: priceFormat.format(selected.stop_loss) },
                        ]}
                      />
                      <div className="grid min-w-0 grid-cols-1 gap-4 lg:grid-cols-3">
                        <div className={`h-fit min-w-0 space-y-4 border p-3 sm:p-5 ${tone("border-white/5 bg-zinc-900/50", "border-zinc-200 bg-zinc-50")}`}>
                          <h3 className={`flex items-center gap-2 text-xs font-black uppercase tracking-widest ${tone("text-zinc-300", "text-zinc-700")}`}>
                            <Calendar className="h-3.5 w-3.5" aria-hidden="true" />
                            {isAr ? "تفاصيل المتابعة" : "Followup details"}
                          </h3>
                          <Dialog.Description className="text-xs font-bold leading-relaxed">{summary}</Dialog.Description>
                          {!pending && selected.closure && <ClosureDetails closure={selected.closure} isAr={isAr} />}
                          <div className="space-y-2 break-words text-xs font-bold leading-relaxed text-zinc-700 dark:text-zinc-300">
                            <p>{isAr ? "إغلاق مرجعي" : "Reference close"}: <bdi>{priceFormat.format(selected.reference_close)} {currency}</bdi> · <bdi>{selected.reference_session}</bdi></p>
                            {pending ? (
                              selected.status==="pending" && selected.monitoring ? <p>{isAr?"متابعة مستمرة حتى تحقق الدخول أو فقد سبب المتابعة، دون موعد انتهاء.":"Monitoring continues until entry or invalidation, without an expiry date."}</p> : <p>{selected.status==="expired" ? (isAr?"انتهت المتابعة":"Expired") : (isAr ? "تنتهي المتابعة" : "Expires")}: <bdi>{formatCairo.format(new Date((selected.status==="expired" ? selected.watch_ended_at : undefined) ?? selected.expires_at))}</bdi> {isAr ? "القاهرة" : "Cairo"}</p>
                            ) : (
                              <>
                                <p>{isAr ? "توقيت السعر المرصود" : "Observed price time"}: <bdi>{formatCairo.format(new Date(selected.observed_as_of))}</bdi></p>
                                <p>{isAr ? "وقت الرصد" : "Recorded at"}: <bdi>{formatCairo.format(new Date(selected.observed_recorded_at))}</bdi></p>
                                {selected.basis_adjusted && <p>{isAr ? "أساس السعر الحالي بعد إجراء رأسمالي مؤكد (ليس تنفيذًا جديدًا):" : "Current basis after confirmed corporate action (not a new fill):"} <bdi>{priceFormat.format(selected.current_entry_basis)} {currency}</bdi></p>}
                              </>
                            )}
                          </div>
                        </div>
                        <ManualMediumFollowupChart key={selected.id} plan={selected} isAr={isAr} isDark={isDark} />
                      </div>
                      <div className={`min-w-0 space-y-3 border p-3 sm:p-5 ${tone("border-white/5 bg-zinc-900/50", "border-zinc-200 bg-zinc-50")}`}>
                        <h3 className="text-sm font-black">{isAr ? "سبب المتابعة" : "Why it’s on the watchlist"}</h3>
                        <p dir="auto" className="break-words text-sm leading-relaxed text-zinc-800 dark:text-zinc-200">{selected.reason_ar}</p>
                        {selected.conditions_ar.length > 0 && <>
                          <h4 className="text-sm font-black">{isAr ? "شروط التأكيد" : "Confirmation conditions"}</h4>
                          <ul className="list-disc space-y-1 ps-5 text-sm leading-relaxed">
                            {selected.conditions_ar.map((condition, i) => <li key={i} dir="auto" className="break-words">{condition}</li>)}
                          </ul>
                        </>}
                        {pending && selected.resistance_levels.length > 0 && <p className="break-words text-xs font-bold">
                          {isAr ? "المقاومات" : "Resistance levels"}: <bdi>{selected.resistance_levels.map(n => priceFormat.format(n)).join(" · ")}</bdi>
                        </p>}
                        {pending && <p className="break-words text-xs font-bold text-zinc-700 dark:text-zinc-300">
                          {isAr ? "المسافة النظرية من أعلى دخول للهدف (ليست عائدًا مضمونًا):" : "Theoretical distance from maximum entry to target (not a guaranteed return):"}{" "}
                          <bdi>{selected.potential_pct_at_ceiling.toFixed(2)}%</bdi>
                        </p>}
                      </div>
                      <div className="flex justify-center pt-4 pb-8">
                        <Dialog.Close className={`${detailStyles.action} flex h-12 items-center gap-2 rounded-lg bg-rose-600 px-8 text-sm font-black text-white transition-colors hover:bg-rose-500 active:scale-95`}>
                          <X className="h-5 w-5" aria-hidden="true" />
                          {isAr ? "إغلاق التفاصيل" : "Close Details"}
                        </Dialog.Close>
                      </div>
                    </div>
                  </div>
                </Dialog.Content>
              </div>
            </Dialog.Portal>
          );
        })()}
      </Dialog.Root>
    </section>
  );
}
