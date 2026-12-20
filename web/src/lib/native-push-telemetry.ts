"use client";
const sent = new Set<string>();
export function recordPushStage(stage: string) {
  const key = new Date().toISOString().slice(0, 10) + ":" + stage;
  if (sent.has(key)) return;
  try {
    const visitor = localStorage.getItem("artoro_open_id") || crypto.randomUUID();
    localStorage.setItem("artoro_open_id", visitor);
    sent.add(key);
    void fetch("/api/android-apk-download", {
      method: "POST", credentials: "omit", keepalive: true,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ event: "push_stage", stage, visitor_id: visitor }),
    }).then(response => { if (!response.ok) sent.delete(key); }).catch(() => { sent.delete(key); });
  } catch { sent.delete(key); /* Diagnostics cannot interrupt enrollment. */ }
}
