"use client";

import { useCallback, useEffect, useState } from "react";
import { hfAuthFetch } from "@/lib/hf-browser-client";

type Goal = {
  id: string; title: string; kind: string; baseline: number; target: number;
  deadline: string; status: string; progress_pct?: number;
};

export default function PortfolioGoalsCard({ userId, isAr, portfolioVersion }: {
  userId: string | null; isAr: boolean; portfolioVersion: number;
}) {
  const [goals, setGoals] = useState<Goal[]>([]);
  const [target, setTarget] = useState("");
  const [deadline, setDeadline] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [progress, setProgress] = useState<Record<string, number>>({});

  const load = useCallback(async () => {
    if (!userId) { setGoals([]); return; }
    try {
      const res = await hfAuthFetch("/api/ai-chat/goals", {}, { requireToken: true });
      if (!res.ok) throw new Error(isAr ? "تعذر تحميل الأهداف" : "Could not load goals");
      const data = await res.json();
      if (data.status !== "success") throw new Error(data.message || "Goal service unavailable");
      setGoals(data.goals || []);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Goal service unavailable"); }
  }, [userId, isAr]);

  useEffect(() => { void load(); }, [load, portfolioVersion]);

  async function act(operation: string, extra: Record<string, unknown>) {
    setBusy(true); setError("");
    try {
      const res = await hfAuthFetch("/api/ai-chat/goals", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ operation, ...extra }),
      }, { requireToken: true });
      const data = await res.json();
      if (!res.ok || data.status !== "success") throw new Error(data.message || "Goal update failed");
      if (operation === "evaluate") setProgress(previous => ({ ...previous, [String(extra.goal_id)]: data.progress_pct }));
      if (operation === "create") { setTarget(""); setDeadline(""); }
      await load();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Goal update failed"); }
    finally { setBusy(false); }
  }

  if (!userId) return null;
  return <section className="mt-6 rounded-2xl border-2 border-zinc-700 bg-zinc-950 p-4 text-white" dir={isAr ? "rtl" : "ltr"}>
    <h2 className="text-xl font-bold">{isAr ? "أهداف محفظتي" : "Portfolio goals"}</h2>
    <p className="mt-2 text-sm text-zinc-300">{isAr ? "حدد عدد الأسهم المطلوب وتاريخ الوصول إليه. القياس يعتمد على المراكز المسجلة." : "Set a target number of holdings and a deadline. Progress uses your saved positions."}</p>
    <div className="mt-4 flex flex-wrap gap-2">
      <input aria-label={isAr ? "عدد الأسهم المستهدف" : "Target holdings"} type="number" min="0" step="1" value={target} onChange={e => setTarget(e.target.value)} className="min-h-11 w-36 rounded border border-zinc-500 bg-zinc-900 px-2" placeholder={isAr ? "عدد الأسهم" : "Holdings"} />
      <input aria-label={isAr ? "تاريخ انتهاء الهدف" : "Goal deadline"} type="date" value={deadline} onChange={e => setDeadline(e.target.value)} className="min-h-11 rounded border border-zinc-500 bg-zinc-900 px-2" />
      <button type="button" disabled={busy || !target || !deadline} onClick={() => void act("create", { kind: "portfolio_position_count", title: isAr ? "تقليل عدد مراكز المحفظة" : "Reduce portfolio holdings", target: Number(target), deadline })} className="min-h-11 rounded bg-amber-400 px-4 font-bold text-black disabled:opacity-50">{isAr ? "حفظ الهدف" : "Save goal"}</button>
    </div>
    {error && <p role="alert" className="mt-3 text-sm text-rose-400">{error}</p>}
    <ul className="mt-4 space-y-3">{goals.map(goal => <li key={goal.id} className="rounded border border-zinc-700 p-3">
      <strong>{goal.title}</strong>
      <p className="text-sm text-zinc-300">{isAr ? `من ${goal.baseline} إلى ${goal.target} قبل ${goal.deadline} · ${goal.status}` : `From ${goal.baseline} to ${goal.target} by ${goal.deadline} · ${goal.status}`}</p>
      {(progress[goal.id] ?? goal.progress_pct) !== undefined && <p className="text-sm text-emerald-400">{isAr ? "التقدم" : "Progress"} {progress[goal.id] ?? goal.progress_pct}%</p>}
      {goal.status === "active" && <div className="mt-2 flex flex-wrap gap-2">
        <button disabled={busy} onClick={() => void act("evaluate", { goal_id: goal.id })} className="min-h-10 rounded border border-zinc-500 px-3">{isAr ? "قياس التقدم" : "Check progress"}</button>
        <button disabled={busy} onClick={() => void act("pause", { goal_id: goal.id })} className="min-h-10 rounded border border-zinc-500 px-3">{isAr ? "إيقاف مؤقت" : "Pause"}</button>
        <button disabled={busy} onClick={() => void act("cancel", { goal_id: goal.id })} className="min-h-10 rounded border border-zinc-500 px-3">{isAr ? "إلغاء" : "Cancel"}</button>
      </div>}
      {goal.status === "paused" && <button disabled={busy} onClick={() => void act("resume", { goal_id: goal.id })} className="mt-2 min-h-10 rounded border border-zinc-500 px-3">{isAr ? "استئناف" : "Resume"}</button>}
    </li>)}</ul>
  </section>;
}
