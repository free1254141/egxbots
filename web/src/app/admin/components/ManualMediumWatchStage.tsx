"use client";

import { useRef, useState } from "react";

type PlanPreview = {
  symbol?: string;
  entry_trigger?: string;
  entry_ceiling?: string;
  target?: string;
  stop?: string;
};
type ReviewedPacket = {
  confirm_scope?: string;
  session?: string;
  approved_at?: string;
  vip_dispatch_at?: string;
  items?: PlanPreview[];
};

export default function ManualMediumWatchStage() {
  const [text, setText] = useState("");
  const [packet, setPacket] = useState<ReviewedPacket | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const running = useRef(false);

  function review() {
    setConfirmed(false);
    setPacket(null);
    try {
      if (text.length > 20_000) throw new Error();
      const decoded: ReviewedPacket = JSON.parse(text);
      if (!decoded || decoded.confirm_scope !== "publish_pending_egx_followups" ||
          typeof decoded.session !== "string" || !Array.isArray(decoded.items) ||
          !decoded.items.length || decoded.items.length > 5 ||
          !decoded.items.every((row) => row && [
            row.symbol, row.entry_trigger, row.entry_ceiling, row.target, row.stop,
          ].every((field) => typeof field === "string" && field.length > 0))) throw new Error();
      setPacket(decoded);
      setStatus("راجع المستويات والجلسة أدناه قبل النشر.");
    } catch {
      setStatus("بيانات المتابعات غير صالحة للمعاينة.");
    }
  }

  async function publish() {
    if (!confirmed || !packet || running.current) return;
    running.current = true;
    setBusy(true);
    setStatus("جارٍ التحقق من قائمة المتابعات…");
    try {
      const response = await fetch("/api/admin/daily-jobs/manual-medium-watch", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(packet),
        cache: "no-store",
      });
      const result = await response.json();
      if (response.ok && (result.status === "staged" || result.status === "already_staged")) {
        setStatus(result.status === "already_staged"
          ? "نفس قائمة المتابعات منشورة بالفعل. لم يُرسل إشعار الآن."
          : "تم تسجيل قائمة المتابعات المعلقة. تأكد من ظهورها في الرئيسية بحساب Pro.");
        setConfirmed(false);
      } else {
        const reason = typeof result.reason === "string" ? ` (${result.reason})` : "";
        setStatus(`لم يتم تأكيد نشر المتابعات${reason}.`);
      }
    } catch {
      setStatus("النتيجة غير مؤكدة. راجع الرئيسية بحساب Pro قبل إعادة نفس الطلب.");
    } finally {
      running.current = false;
      setBusy(false);
    }
  }

  return (
    <details dir="rtl" className="mb-4 rounded-xl border border-white/20 p-4">
      <summary className="cursor-pointer font-bold">متابعات المدى المتوسط المعلّقة</summary>
      <p className="mt-2 text-sm text-zinc-400">
        انشر فقط قائمة تمت مراجعتها واعتمادها. ظهورها في الرئيسية لا يفعّل دخولًا ولا يسجل صفقة.
        لو القائمة فيها موافقة إرسال صباحية، إشعاراتها لا تُرسل قبل ٧ صباحًا بتوقيت القاهرة.
      </p>
      <label className="mt-3 block" htmlFor="manual-watch-reviewed-packet">بيانات القائمة المعتمدة (JSON)</label>
      <textarea id="manual-watch-reviewed-packet" dir="ltr" maxLength={20_000} rows={7}
        className="mt-1 w-full rounded-lg border border-white/20 bg-zinc-950 p-2 text-white"
        onChange={(event) => {
          setText(event.target.value); setPacket(null); setConfirmed(false); setStatus("");
        }}
        value={text} disabled={busy} spellCheck={false} />
      <button type="button" className="mt-2 min-h-11 rounded-lg border border-white/20 px-4 font-bold"
        onClick={review} disabled={!text.trim() || busy}>معاينة القائمة</button>
      {packet && (
        <div className="mt-3">
          <p>الجلسة: <bdi>{packet.session}</bdi></p>
          <p>موعد الإشعار: <bdi>{packet.vip_dispatch_at ?? "غير مطلوب"}</bdi></p>
          <ul className="my-2 space-y-1">
            {packet.items?.map((row, index) => (
              <li key={`${row.symbol}-${index}`}>
                <bdi>{row.symbol}</bdi>: دخول مشروط <bdi>{row.entry_trigger}–{row.entry_ceiling}</bdi>
                {" | "}هدف <bdi>{row.target}</bdi>{" | "}وقف <bdi>{row.stop}</bdi>
              </li>
            ))}
          </ul>
          <label className="flex min-h-11 items-center gap-2">
            <input type="checkbox" checked={confirmed} disabled={busy}
              onChange={(event) => setConfirmed(event.target.checked)} />
            راجعت القائمة وأوافق على نشرها كمتابعات معلّقة فقط.
          </label>
          <button type="button" className="min-h-11 rounded-lg bg-amber-400 px-4 font-bold text-zinc-950"
            onClick={publish} disabled={!confirmed || busy}>نشر المتابعات المعلّقة</button>
        </div>
      )}
      <p role="status" className="mt-2 text-sm">{status}</p>
    </details>
  );
}
