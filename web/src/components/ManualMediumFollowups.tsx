"use client";

import * as Dialog from "@radix-ui/react-dialog";
import { useEffect, useState } from "react";
import {
  cairoFollowupSession,
  MANUAL_MEDIUM_SECTION_ID,
  parseCurrentFollowup,
  validFollowupId,
  type MediumFollowup,
} from "@/lib/manual-medium-followup";

type LoadState = { viewer: string; kind: "loading" | "unavailable" | "locked" }
  | { viewer: string; kind: "ready"; plans: MediumFollowup[] };

const priceFormat = new Intl.NumberFormat("en-US", { maximumFractionDigits: 6, useGrouping: false });

function readSelectedFollowup(): string | null {
  const id = new URL(window.location.href).searchParams.get("followup_id");
  return validFollowupId(id) ? id : null;
}

function Levels({ plan, isAr }: { plan: MediumFollowup; isAr: boolean }) {
  const conditionalEntry = plan.entry_trigger === plan.entry_ceiling
    ? priceFormat.format(plan.entry_trigger)
    : `${priceFormat.format(plan.entry_trigger)}–${priceFormat.format(plan.entry_ceiling)}`;
  const levels = [
    [isAr ? "شرط الدخول" : "Entry range", conditionalEntry, "text-amber-800 dark:text-amber-300"],
    [isAr ? "الهدف" : "Target", priceFormat.format(plan.target_price), "text-emerald-800 dark:text-emerald-300"],
    [isAr ? "وقف الخسارة" : "Stop", priceFormat.format(plan.stop_loss), "text-rose-800 dark:text-rose-300"],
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

export default function ManualMediumFollowups({ viewerId, isAr }: { viewerId: string; isAr: boolean }) {
  const [state, setState] = useState<LoadState>({ viewer: viewerId, kind: "loading" });
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);
  const [expiryTick, setExpiryTick] = useState(0);

  useEffect(() => {
    const syncSelection = () => setSelectedId(readSelectedFollowup());
    syncSelection();
    window.addEventListener("popstate", syncSelection);
    return () => window.removeEventListener("popstate", syncSelection);
  }, [viewerId]);

  useEffect(() => {
    const controller = new AbortController();
    setState({ viewer: viewerId, kind: "loading" });
    void (async () => {
      try {
        // Private same-origin endpoint. Never cache or route plan data through
        // the shared public browser caches.
        const res = await fetch("/api/ai_bot/manual-medium-plans?market=egx", {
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
        if (!Array.isArray(data?.plans) || data.plans.length > 5) throw new Error("Invalid followups");
        const now = Date.now();
        const session = cairoFollowupSession(now);
        if (data.plans.length && data.session !== session) throw new Error("Outdated followups");
        const plans = data.plans.map((p: unknown) => parseCurrentFollowup(p, session, now));
        if (!plans.every((p: MediumFollowup | null): p is MediumFollowup => p !== null)) {
          throw new Error("Invalid followup records");
        }
        setState({ viewer: viewerId, kind: "ready", plans });
      } catch {
        if (!controller.signal.aborted) setState({ viewer: viewerId, kind: "unavailable" });
      }
    })();
    return () => controller.abort();
  }, [viewerId, retry]);

  useEffect(() => {
    if (state.viewer !== viewerId || state.kind !== "ready") return;
    const now = Date.now();
    const expirations = state.plans.map(p => Date.parse(p.expires_at)).filter(ms => ms > now);
    if (!expirations.length) return;
    const timer = window.setTimeout(() => setExpiryTick(t => t + 1), Math.min(...expirations) - now + 20);
    return () => window.clearTimeout(timer);
  }, [state, viewerId, expiryTick]);

  const plans = state.viewer === viewerId && state.kind === "ready"
    ? state.plans.filter(p => Date.parse(p.expires_at) > Date.now())
    : [];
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

  return (
    <section id={MANUAL_MEDIUM_SECTION_ID} aria-label={heading} dir={isAr ? "rtl" : "ltr"}
      className="mx-auto w-full max-w-6xl scroll-mt-20 px-4 py-5 sm:px-6 sm:py-8">
      <div className="flex min-w-0 flex-wrap items-center justify-between gap-2">
        <h2 className="text-lg font-black text-zinc-950 dark:text-white sm:text-2xl">{heading}</h2>
        <span className="rounded-full border border-amber-300 bg-amber-100 px-3 py-1 text-xs font-black text-amber-900 dark:border-amber-700 dark:bg-amber-950 dark:text-amber-200">{isAr ? "دخول مشروط" : "Conditional entry"}</span>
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
        {plans.map(plan => (
          <article key={plan.id} className="min-w-0 rounded-2xl border border-zinc-300 bg-zinc-50 p-3 dark:border-zinc-700 dark:bg-zinc-900">
            <div className="mb-2 flex min-w-0 flex-wrap items-center justify-between gap-2">
              <h3 dir="ltr" className="break-all text-base font-black text-zinc-950 dark:text-white">{plan.symbol}</h3>
              <span className="text-xs font-bold text-zinc-700 dark:text-zinc-300">{isAr ? "في انتظار تحقق الدخول" : "Entry not confirmed"}</span>
            </div>
            <Levels plan={plan} isAr={isAr} />
            <p className="mt-2 line-clamp-2 break-words text-sm leading-relaxed text-zinc-800 dark:text-zinc-200" dir="auto">{plan.reason_ar}</p>
            <button type="button" onClick={() => setSelectedId(plan.id)} className="mt-2 min-h-11 w-full rounded-xl bg-zinc-900 px-3 font-black text-white focus-visible:outline focus-visible:outline-2 focus-visible:outline-amber-600 dark:bg-zinc-100 dark:text-zinc-950" aria-label={`${isAr ? "تفاصيل متابعة" : "Followup details"} ${plan.symbol}`}>
              {isAr ? "تفاصيل المتابعة" : "View followup"}
            </button>
          </article>
        ))}
      </div>
      <Dialog.Root open={Boolean(selected)} onOpenChange={open => { if (!open) closeDetail(); }}>
        {selected && (
          <Dialog.Portal>
            <Dialog.Overlay className="fixed inset-0 z-[2147483646] bg-black/65" />
            <Dialog.Content dir={isAr ? "rtl" : "ltr"}
              className="fixed inset-x-0 bottom-0 z-[2147483647] max-h-[92dvh] min-w-0 overflow-y-auto overscroll-contain rounded-t-3xl border border-zinc-300 bg-white p-3 pb-[max(.75rem,env(safe-area-inset-bottom))] text-zinc-950 shadow-2xl dark:border-zinc-700 dark:bg-zinc-950 dark:text-white sm:inset-x-auto sm:bottom-auto sm:left-1/2 sm:top-1/2 sm:max-h-[86dvh] sm:w-[min(36rem,calc(100vw-2rem))] sm:-translate-x-1/2 sm:-translate-y-1/2 sm:rounded-3xl sm:p-5">
              <div className="flex min-w-0 items-start justify-between gap-2 pb-3">
                <div className="min-w-0">
                  <Dialog.Title className="text-xl font-black">{isAr ? "متابعة" : "Followup"} <bdi>{selected.symbol}</bdi></Dialog.Title>
                  <Dialog.Description className="text-sm font-bold text-zinc-700 dark:text-zinc-300">
                    {isAr ? "الدخول مشروط ولم يتأكد بعد" : "Conditional plan; no entry confirmed"}
                  </Dialog.Description>
                </div>
                <Dialog.Close className="grid h-11 min-w-11 shrink-0 place-items-center rounded-xl border border-zinc-400 px-2 font-black focus-visible:outline focus-visible:outline-2 focus-visible:outline-amber-600" aria-label={isAr ? "إغلاق تفاصيل المتابعة" : "Close followup details"}>✕</Dialog.Close>
              </div>
              <Levels plan={selected} isAr={isAr} />
              <div className="mt-3 rounded-xl border border-zinc-300 bg-zinc-50 p-3 dark:border-zinc-700 dark:bg-zinc-900">
                <h4 className="text-sm font-black">{isAr ? "سبب المتابعة" : "Why it’s on the watchlist"}</h4>
                <p dir="auto" className="mt-1 break-words text-sm leading-relaxed text-zinc-800 dark:text-zinc-200">{selected.reason_ar}</p>
              </div>
              {selected.conditions_ar?.length ? (
                <div className="mt-3 rounded-xl border border-zinc-300 p-3 dark:border-zinc-700">
                  <h4 className="text-sm font-black">{isAr ? "شروط التأكيد" : "Confirmation conditions"}</h4>
                  <ul className="mt-1 list-disc space-y-1 ps-5 text-sm leading-relaxed">
                    {selected.conditions_ar.map((condition, i) => <li key={i} dir="auto" className="break-words">{condition}</li>)}
                  </ul>
                </div>
              ) : null}
              {selected.resistance_levels?.length ? (
                <p className="mt-3 break-words text-xs font-bold">{isAr ? "المقاومات" : "Resistance levels"}: <bdi>{selected.resistance_levels.map(n => priceFormat.format(n)).join(" · ")}</bdi></p>
              ) : null}
              {selected.potential_pct_at_ceiling != null ? (
                <p className="mt-2 text-xs font-bold text-zinc-700 dark:text-zinc-300">
                  {isAr ? "المسافة النظرية من أعلى دخول للهدف (ليست عائدًا مضمونًا):" : "Theoretical distance from maximum entry to target (not a guaranteed return):"}{" "}
                  <bdi>{selected.potential_pct_at_ceiling.toFixed(2)}%</bdi>
                </p>
              ) : null}
              <p className="mt-3 flex flex-wrap gap-x-3 gap-y-1 text-xs font-bold text-zinc-700 dark:text-zinc-300">
                <span>{isAr ? "إغلاق مرجعي" : "Reference close"}: <bdi>{priceFormat.format(selected.reference_close)} EGP</bdi> · <bdi>{selected.reference_session}</bdi></span>
                <span>{isAr ? "تنتهي المتابعة" : "Expires"}: <bdi>{new Intl.DateTimeFormat(isAr ? "ar-EG" : "en-GB", {
                  timeZone: "Africa/Cairo", hour: "2-digit", minute: "2-digit",
                }).format(new Date(selected.expires_at))}</bdi> {isAr ? "القاهرة" : "Cairo"}</span>
              </p>
            </Dialog.Content>
          </Dialog.Portal>
        )}
      </Dialog.Root>
    </section>
  );
}
