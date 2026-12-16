/** Fire-and-forget APK download click tracking; never blocks the download. */
export function trackApkDownload(source: string) {
  if (typeof window === "undefined") return;
  try {
    const key = "artoro_apk_visitor";
    let visitor = window.localStorage.getItem(key);
    if (!visitor || !/^[A-Za-z0-9_-]{8,64}$/.test(visitor)) {
      visitor = typeof crypto !== "undefined" && "randomUUID" in crypto
        ? crypto.randomUUID()
        : `v_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 10)}`;
      window.localStorage.setItem(key, visitor);
    }
    const payload = JSON.stringify({ source: source.slice(0, 40), visitor_id: visitor });
    if (typeof navigator !== "undefined" && typeof navigator.sendBeacon === "function") {
      const blob = new Blob([payload], { type: "application/json" });
      if (navigator.sendBeacon("/api/android-apk-download", blob)) return;
    }
    void fetch("/api/android-apk-download", {
      method: "POST",
      credentials: "same-origin",
      keepalive: true,
      headers: { "Content-Type": "application/json" },
      body: payload,
    }).catch(() => {});
  } catch {
    // Analytics must never block the APK download.
  }
}
