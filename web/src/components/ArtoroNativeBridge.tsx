"use client";

import { useEffect, useRef } from "react";
import { recordPushStage } from "@/lib/native-push-telemetry";
import { sanitizeDeviceInfo, type PushDeviceInfo } from "@/lib/native-push-device";
import { useAuth } from "@/contexts/AuthContext";

let linkedUser: string | null = null;
let nativeReady = false;
/** App/Android/model facts from the native bridge (APK 1.0.5+), attached to
 * journey diagnostics so failures can be grouped by device. Old APKs never
 * send them and every report simply omits the field. Never an identifier:
 * no token, secret, user id or hardware id crosses this boundary. */
let nativeDevice: PushDeviceInfo | null = null;
const preferenceKey = (id: string) => "artoro:push:phone:" + id;
function preference(id: string) {
  try { return localStorage.getItem(preferenceKey(id)); }
  catch { return "off"; }
}
/** Last time the native bridge announced readiness on this install. Lets
 * the notifications page tell "inside the app but bridge state was lost"
 * (offer a retry) apart from an ordinary browser (offer the download),
 * and gates bridge_not_ready diagnostics to installs that have actually
 * run the app instead of every signed-in web visitor. */
const NATIVE_SEEN_KEY = "artoro_native_ready_at";
const NATIVE_SEEN_WINDOW_MS = 7 * 24 * 60 * 60 * 1000;
export function nativeSeenRecently(now = Date.now()) {
  try {
    const at = Number(localStorage.getItem(NATIVE_SEEN_KEY));
    return Number.isFinite(at) && at > 0 && now - at < NATIVE_SEEN_WINDOW_MS;
  } catch { return false; }
}
export function nativeLinkState(userId: string) {
  return {
    disabled: nativeReady && preference(userId) === "off",
    native: nativeReady,
    seenRecently: nativeReady || nativeSeenRecently(),
    confirmed: !!userId && linkedUser === userId,
  };
}

/** Stable failure codes shared with the APK and server (see
 * lib/native-push-diagnostics.ts). Old APKs reply without a code; those
 * failures stay paused exactly as before instead of retry-looping. */
const TRANSIENT_CODES = new Set([
  "NETWORK_ERROR", "TOKEN_TIMEOUT", "TOKEN_FETCH_FAILED",
  "BRIDGE_TIMEOUT", "DATABASE_WRITE_FAILED", "GRANT_EXPIRED",
]);
/** Paused, but a return to the app may have fixed it (settings/Play services). */
const RECOVERABLE_ON_RETURN = new Set([
  "NOTIFICATIONS_DISABLED", "PLAY_SERVICES_MISSING", "TOKEN_UNREGISTERED",
]);

function visitorId(): string | null {
  try {
    const existing = localStorage.getItem("artoro_open_id");
    if (existing) return existing;
    const created = crypto.randomUUID();
    localStorage.setItem("artoro_open_id", created);
    return created;
  } catch { return null; }
}

const reportedStages = new Set<string>();
/** Best-effort journey diagnostics: stage + failure code + sanitized device
 * facts only, never a token, grant or user id. Deduped per page session;
 * the server folds repeats per install into its attempt history. */
function reportJourney(event: string, code?: string) {
  const key = event + ":" + (code || "");
  if (reportedStages.has(key)) return;
  const visitor = visitorId();
  if (!visitor) return;
  reportedStages.add(key);
  void fetch("/api/android-push/native", {
    method: "POST", credentials: "omit", keepalive: true,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      action: "diagnostic", visitor_id: visitor, event,
      ...(code ? { code } : {}),
      ...(nativeDevice ? { device: nativeDevice } : {}),
    }),
  }).then(r => { if (!r.ok) reportedStages.delete(key); })
    .catch(() => { reportedStages.delete(key); });
}

function recordOpen() {
  try {
    if (localStorage.getItem("artoro_open_recorded_v2")) return;
    const visitor = localStorage.getItem("artoro_open_id") || crypto.randomUUID();
    localStorage.setItem("artoro_open_id", visitor);
    void fetch("/api/android-apk-download", {
      method: "POST", credentials: "omit", keepalive: true,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ event: "native_open", visitor_id: visitor }),
    }).then(r => { if (r.ok) localStorage.setItem("artoro_open_recorded_v2", "1"); }).catch(() => {});
  } catch { /* Storage may be unavailable. */ }
}

/** No credentials or FCM tokens cross the browser boundary: only a short-lived,
 * single-use enrollment grant issued by the authenticated server. */
export default function ArtoroNativeBridge() {
  const { user, loading } = useAuth();
  const port = useRef<MessagePort | null>(null);
  const identity = useRef({ id: user?.id, loading });
  identity.current = { id: user?.id, loading };
  const sync = useRef<() => void>(() => {});
  useEffect(() => {
    let busy = false;
    let stopped = false;
    let retries = 0;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let deadline: ReturnType<typeof setTimeout> | undefined;
    let signingOut = false;
    let signingOutAt = 0;
    let previousUser: string | undefined;
    let paused = false;
    let pausedCode: string | null = null;
    const retryLater = () => {
      if (stopped || signingOut || retries >= 2 || retry) return;
      retry = setTimeout(() => { retry = undefined; void sync.current(); }, [2000, 8000][retries++]);
    };
    let linked: string | null | undefined = null;
    let pending: { requestId: string; user: string; channel: MessagePort } | null = null;
    const disconnect = () => {
      clearTimeout(retry); retry = undefined; clearTimeout(deadline);
      pending = null; linked = undefined; linkedUser = null;
      port.current?.postMessage(JSON.stringify({ type: "artoro.signout" }));
    };
    const logout = () => { signingOut = true; signingOutAt = Date.now(); disconnect(); };
    const resume = () => { signingOut = false; void sync.current(); };
    const disable = (event: Event) => {
      const id = identity.current.id;
      if (!port.current || !id || id !== linkedUser) return;
      try {
        localStorage.setItem(preferenceKey(id), "off");
        paused = true; pausedCode = "ACCOUNT_OPT_OUT";
        disconnect();
        event.preventDefault(); // Command handed to the local APK.
      } catch { /* Do not report a saved preference on storage failure. */ }
    };
    const activate = (event: Event) => {
      if (!port.current || !identity.current.id || signingOut || pending || busy) return;
      try { localStorage.setItem(preferenceKey(identity.current.id), "on"); }
      catch { return; }
      event.preventDefault();
      paused = false; pausedCode = null; retries = 0; linked = null; void sync.current();
    };
    sync.current = async () => {
      const current = identity.current;
      const channel = port.current;
      if (current.loading) return;
      if (previousUser !== current.id) {
        // Sign-in (or account switch) is a recovery trigger: a previous
        // AUTH_REQUIRED / transient pause must not block the new session,
        // and a sign-out flag left over from the previous session must
        // not block the new identity forever.
        paused = false; pausedCode = null; retries = 0;
        if (current.id) signingOut = false;
        previousUser = current.id;
        if (current.id && nativeReady) reportJourney("signed_in");
      }
      if (signingOut && current.id && Date.now() - signingOutAt > 30000) {
        // Stuck sign-out: identity never passed through "no user" (same
        // account signed back in, or the sign-out silently failed), so
        // nothing would ever clear the flag and enrollment stayed off
        // for a signed-in user. A real sign-out settles in seconds.
        signingOut = false;
        reportJourney("signout_stuck_recovered");
      }
      if (!current.id) {
        if (!signingOut) disconnect();
        if (nativeReady) reportJourney("signed_out");
        signingOut = false; paused = false; pausedCode = null; retries = 0; return;
      }
      if (!channel) {
        // Signed in but no bridge port: either an ordinary browser (no
        // diagnostic — that is not an app install) or the app lost its
        // one-shot ready message across navigation/sign-in. Only the
        // latter is recorded, gated on a recent native announcement.
        if (nativeSeenRecently()) reportJourney("bridge_not_ready");
        return;
      }
      if (signingOut) { reportJourney("signing_out"); return; }
      recordPushStage("signed_in");
      if ((linked && linked !== current.id) || (pending && pending.user !== current.id)) disconnect();
      const choice = preference(current.id);
      if (choice === "off") {
        recordPushStage("local_opt_out");
        reportJourney("local_opt_out", "ACCOUNT_OPT_OUT");
        if (linked || pending) disconnect();
        return;
      }
      if (paused || busy || linked === current.id || pending?.user === current.id) {
        if (paused) reportJourney("sync_paused", pausedCode || undefined);
        else if (linked === current.id) reportJourney("already_linked");
        return;
      }
      busy = true;
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 12000);
      const action = choice === "on" ? "enable" : "pair";
      try {
        const response = await fetch("/api/android-push/native", {
          method: "POST", credentials: "same-origin", cache: "no-store",
          headers: { "Content-Type": "application/json" }, signal: controller.signal,
          body: JSON.stringify({
            action, visitor_id: visitorId() || undefined,
            ...(nativeDevice ? { device: nativeDevice } : {}),
          }),
        });
        const result = await response.json?.().catch(() => ({})) ?? {};
        if (!response.ok) {
          recordPushStage(response.status === 409 ? "account_opt_out" : response.status === 401 ? "auth_required" : "grant_failed");
          const code = typeof result?.error_code === "string" ? result.error_code
            : response.status === 401 ? "AUTH_REQUIRED"
            : response.status === 409 ? "ACCOUNT_OPT_OUT"
            : response.status >= 500 ? "DATABASE_WRITE_FAILED" : null;
          if (code) reportJourney("grant_failed", code);
          if (current.id !== identity.current.id) return;
          if (code && TRANSIENT_CODES.has(code)) retryLater();
          else if (response.status === 429) retryLater();
          else { paused = true; pausedCode = code; }
          return;
        }
        if (!stopped && !signingOut && preference(current.id) !== "off" && response.ok && identity.current.id === current.id &&
            typeof result.code === "string" && /^[A-Za-z0-9_-]{43}$/.test(result.code)) {
          if (channel !== port.current) return;
          reportJourney("grant_issued");
          reportJourney("registration_started");
          const requestId = crypto.randomUUID();
          pending = { requestId, user: current.id, channel };
          recordPushStage("grant_issued");
          // 120s: the user may be reading the Android permission prompt.
          // The grant itself stays valid for 5 minutes server-side.
          deadline = setTimeout(() => {
            if (pending?.requestId === requestId) {
              pending = null;
              reportJourney("native_timeout", "BRIDGE_TIMEOUT");
              reportJourney("registration_failed", "BRIDGE_TIMEOUT");
              recordPushStage("native_timeout");
              retryLater();
            }
          }, 120000);
          channel.postMessage(JSON.stringify({ type: "artoro.enroll", grant: result.code, requestId }));
        }
      } catch {
        reportJourney("network_error", "NETWORK_ERROR");
        reportJourney("grant_failed", "NETWORK_ERROR");
        recordPushStage("network_error");
        retryLater();
      } finally {
        clearTimeout(timer); busy = false;
        if (!stopped && (identity.current.id !== current.id || channel !== port.current)) void sync.current();
      }
    };
    // Custom Tabs transport reality (Chromium PostMessageHandler): when
    // the channel is created the browser posts an EMPTY message carrying
    // the MessagePort to the page, and every later native postMessage is
    // delivered through that port's onmessage — not as a window message.
    // The old code ignored the empty message (discarding the only port)
    // and waited for the ready string on window, so it never arrived:
    // the page believed it ran outside the app and enrollment never
    // started, on every version. Capture the port from ANY window
    // message (empty, device facts, or ready) and listen on it.
    const handleEnrolled = (message: MessageEvent) => {
      try {
        const result = JSON.parse(message.data);
        if (result.type !== "artoro.enrolled" || !pending || result.requestId !== pending.requestId ||
            pending.channel !== port.current || pending.user !== identity.current.id) return;
        clearTimeout(deadline);
        nativeDevice = sanitizeDeviceInfo(result.device) ?? nativeDevice;
        const code = typeof result.errorCode === "string" ? result.errorCode : null;
        if (result.tokenOk === true) reportJourney("token_received");
        linked = result.ok === true ? pending.user : null;
        linkedUser = linked;
        recordPushStage(linked ? "linked" : code ? "native_failed_" + code.toLowerCase() : "native_failed_unknown");
        if (linked) {
          retries = 0; paused = false; pausedCode = null;
          reportJourney("registration_succeeded");
          reportJourney("linked");
        } else if (code && TRANSIENT_CODES.has(code)) {
          reportJourney("registration_failed", code);
          if (code === "NETWORK_ERROR") reportJourney("network_error", code);
          if (code === "TOKEN_TIMEOUT" || code === "TOKEN_FETCH_FAILED") reportJourney("token_failed", code);
          pending = null;
          retryLater();
          try { window.dispatchEvent(new Event("artoro-native-change")); } catch { /* non-browser test */ }
          return;
        } else {
          paused = true; pausedCode = code;
          if (code === "PERMISSION_DENIED") reportJourney("permission_denied", code);
          else if (code === "NOTIFICATIONS_DISABLED") reportJourney("notifications_disabled", code);
          else if (code) reportJourney("registration_failed", code);
        }
        pending = null;
        try { window.dispatchEvent(new Event("artoro-native-change")); } catch { /* non-browser test */ }
      } catch { /* Unrecognized native message. */ }
    };
    const onReady = (freshChannel: boolean) => {
      try { localStorage.setItem(NATIVE_SEEN_KEY, String(Date.now())); } catch { /* storage optional */ }
      if (!port.current) { reportJourney("bridge_not_ready"); return; }
      // Acknowledge so the APK stops repeating the ready announcement.
      try { port.current.postMessage(JSON.stringify({ type: "artoro.ready.ack" })); } catch { /* old APK */ }
      if (freshChannel) {
        clearTimeout(deadline); clearTimeout(retry); retry = undefined; retries = 0;
        paused = false; pausedCode = null; linkedUser = null; linked = null; pending = null;
        recordOpen(); recordPushStage("native_ready");
        reportedStages.clear(); // a fresh app launch may re-report its stages
        reportJourney("app_first_open");
      } else if (pausedCode !== "PERMISSION_DENIED" && pausedCode !== "ACCOUNT_OPT_OUT") {
        paused = false; pausedCode = null; retries = 0;
      }
      nativeReady = true;
      reportJourney("native_ready");
      if (identity.current.id) reportJourney("signed_in");
      window.dispatchEvent(new Event("artoro-native-change"));
      void sync.current();
    };
    const handleNativeData = (data: unknown, freshChannel: boolean) => {
      if (typeof data === "string" && data.length <= 1024
          && data.includes("artoro.native.device.v1")) {
        try {
          const message = JSON.parse(data);
          if (message?.type === "artoro.native.device.v1") {
            nativeDevice = sanitizeDeviceInfo(message.device) ?? nativeDevice;
          }
        } catch { /* Unrecognized native message. */ }
        return;
      }
      if (data === "artoro.native.ready.v1") onReady(freshChannel);
    };
    let freshChannelPending = false;
    const adoptPort = (incoming: MessagePort) => {
      if (port.current === incoming) return;
      port.current?.close();
      port.current = incoming;
      pending = null;
      freshChannelPending = true;
      incoming.onmessage = (message) => {
        if (port.current !== incoming) return;
        if (typeof message.data === "string"
            && (message.data === "artoro.native.ready.v1"
              || message.data.includes("artoro.native.device.v1"))) {
          const fresh = freshChannelPending && message.data === "artoro.native.ready.v1";
          if (fresh) freshChannelPending = false;
          handleNativeData(message.data, fresh);
          return;
        }
        handleEnrolled(message);
      };
      incoming.start();
      reportJourney("bridge_port_captured");
    };
    const receive = (event: MessageEvent) => {
      // Apex is the validated source origin; www is accepted too because a
      // redirect or cached document can land the TWA on the www host, and
      // rejecting it silently discards the only port. Foreign origins are
      // still ignored: any window can postMessage us a port + ready string.
      if (event.origin !== "https://egxbots.com"
          && event.origin !== "https://www.egxbots.com") return;
      const incoming = event.ports?.[0];
      if (incoming) {
        // The port may ride the empty channel-open message, the device
        // facts, or the ready string depending on Chrome version; in
        // every case it is the only way back to the APK. Never drop it.
        adoptPort(incoming);
        const fresh = event.data === "artoro.native.ready.v1";
        if (fresh) freshChannelPending = false;
        handleNativeData(event.data, fresh);
        return;
      }
      handleNativeData(event.data, false);
    };
    window.addEventListener("message", receive);
    // Drain ports captured by the inline head script before hydration:
    // the channel-open empty message can arrive before this listener
    // exists, and the port queues native messages until we start it.
    try {
      const queued = (window as unknown as {
        __artoroBridgeQueue?: { origin: string; data: unknown; port: MessagePort }[];
      }).__artoroBridgeQueue;
      if (Array.isArray(queued)) {
        for (const item of queued.splice(0)) {
          receive({ origin: item.origin, data: item.data, ports: [item.port] } as unknown as MessageEvent);
        }
      }
    } catch { /* queue is best-effort */ }
    window.addEventListener("artoro-local-signout", logout);
    window.addEventListener("artoro-signout-failed", resume);
    window.addEventListener("artoro-enable-current", activate);
    window.addEventListener("artoro-disable-current", disable);
    const recover = () => {
      // Returning to the app / regaining connectivity retries transient and
      // settings-fixable pauses, but never re-prompts after a permission
      // denial or overrides an account opt-out.
      if (paused && pausedCode && (TRANSIENT_CODES.has(pausedCode) || RECOVERABLE_ON_RETURN.has(pausedCode))) {
        paused = false; pausedCode = null; retries = 0;
      }
      // Signed in inside the app but not linked: focus/identity return is
      // itself a retry trigger, even if an earlier pause had no code.
      if (nativeReady && identity.current.id && linked !== identity.current.id && !pending
          && pausedCode !== "PERMISSION_DENIED" && pausedCode !== "ACCOUNT_OPT_OUT") {
        paused = false; pausedCode = null; retries = 0;
      }
      void sync.current();
    };
    const retryLink = () => { recover(); };
    window.addEventListener("focus", recover);
    window.addEventListener("online", recover);
    window.addEventListener("artoro-retry-link", retryLink);
    const visibility = () => { if (document.visibilityState === "visible") recover(); };
    document.addEventListener("visibilitychange", visibility);
    return () => {
      clearTimeout(deadline); clearTimeout(retry); nativeReady = false; linkedUser = null; nativeDevice = null;
      window.removeEventListener("artoro-local-signout", logout);
      window.removeEventListener("artoro-signout-failed", resume);
      window.removeEventListener("artoro-enable-current", activate);
      window.removeEventListener("artoro-disable-current", disable);
      window.removeEventListener("artoro-retry-link", retryLink);
      stopped = true; window.removeEventListener("message", receive);
      window.removeEventListener("focus", recover); window.removeEventListener("online", recover);
      document.removeEventListener("visibilitychange", visibility);
      port.current?.close(); port.current = null; };
  }, []);
  useEffect(() => { void sync.current(); }, [user?.id, loading]);
  return null;
}
