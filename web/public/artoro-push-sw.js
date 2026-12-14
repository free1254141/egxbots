/* Push-only: no fetch interception, precaching, analytics, or chat startup. */
self.addEventListener("push", (event) => {
  let message;
  try { message = event.data?.json(); } catch { return; }
  if (message?.kind !== "artoro_android_test") return;
  event.waitUntil(self.registration.showNotification("ARTORO", {
    body: "ده إشعار تجريبي من ARTORO لأندرويد.",
    icon: "/icon-192.png",
    tag: "artoro-android-test",
    lang: "ar",
    dir: "rtl",
  }));
});

self.addEventListener("notificationclick", (event) => {
  if (!["artoro-android-test", "artoro-android-local-test"].includes(event.notification.tag)) return;
  event.notification.close();
  const target = new URL("/profile/android-push", self.location.origin).href;
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    const existing = windows.find((client) => client.url === target);
    if (existing) return existing.focus();
    return self.clients.openWindow(target);
  })());
});
