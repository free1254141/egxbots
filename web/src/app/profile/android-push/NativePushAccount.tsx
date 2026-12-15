"use client";

import { useState } from "react";

export default function NativePushAccount() {
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  const [confirmDisable, setConfirmDisable] = useState(false);

  async function submit(action: "pair" | "disable_all") {
    setBusy(true);
    setStatus("");
    try {
      const res = await fetch("/api/android-push/native", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action }), cache: "no-store",
      });
      if (res.status === 401) { setStatus("سجّل دخولك بحساب ARTORO الأول."); return; }
      if (!res.ok) { setStatus("الربط مش متاح دلوقتي. حاول تاني بعد شوية."); return; }
      const result = await res.json();
      if (action === "pair") {
        setCode(result.code);
        setStatus("الكود صالح لخمس دقايق ويُستخدم مرة واحدة.");
      } else {
        setCode("");
        setConfirmDisable(false);
        setStatus("تم فصل أجهزة أندرويد المرتبطة بالحساب.");
      }
    } catch {
      setStatus("فيه مشكلة في الاتصال. جرّب تاني.");
    } finally { setBusy(false); }
  }

  return (
    <section dir="rtl" className="mx-auto my-5 max-w-lg space-y-3 rounded-2xl border p-5">
      <h1 className="text-xl font-bold">إشعارات ARTORO على أندرويد</h1>
      <p>اربط الموبايل عشان توصلك التقارير والتوصيات والأتمتة المتاحة لحسابك.</p>
      <button className="rounded-lg border px-4 py-2" disabled={busy} onClick={() => submit("pair")}>
        اعمل كود ربط
      </button>
      {code && (
        <div className="space-y-2">
          <input aria-label="كود الربط" readOnly value={code} dir="ltr"
            className="w-full rounded-lg border bg-transparent px-3 py-2" />
          <button className="rounded-lg border px-4 py-2" onClick={async () => {
            try { await navigator.clipboard.writeText(code); setStatus("الكود اتنسخ."); }
            catch { setStatus("حدد الكود من الخانة وانسخه."); }
          }}>انسخ الكود</button>
          <p>اضغط مطولًا على أيقونة ARTORO، اختار «الإشعارات»، والصق الكود.</p>
        </div>
      )}
      <div>
        <button className="rounded-lg border px-4 py-2" disabled={busy} onClick={() => {
          if (confirmDisable) void submit("disable_all"); else setConfirmDisable(true);
        }}>{confirmDisable ? "أكد فصل كل الأجهزة" : "افصل كل الأجهزة"}</button>
      </div>
      {status && <p role="status">{status}</p>}
    </section>
  );
}
