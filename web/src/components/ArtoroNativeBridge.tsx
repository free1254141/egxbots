"use client";

import { useEffect, useRef } from "react";
import { useAuth } from "@/contexts/AuthContext";

let linkedUser: string | null = null;
let nativeReady = false;
export function nativeLinkState(userId: string) {
  return { native: nativeReady, confirmed: !!userId && linkedUser === userId };
}

function recordOpen() {
  try {
    if (localStorage.getItem("artoro_open_recorded")) return;
    const visitor = localStorage.getItem("artoro_open_id") || crypto.randomUUID();
    localStorage.setItem("artoro_open_id", visitor);
    void fetch("/api/android-apk-download", {
      method: "POST", credentials: "omit", keepalive: true,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ event: "native_open", visitor_id: visitor }),
    }).then(r => { if (r.ok) localStorage.setItem("artoro_open_recorded", "1"); }).catch(() => {});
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
    let enable = false;
    let paused = false;
    const retryLater = () => {
      if (stopped || signingOut || retries >= 2 || retry) return;
      retry = setTimeout(() => { retry = undefined; void sync.current(); }, [2000, 8000][retries++]);
    };
    let linked: string | null | undefined = null;
    let pending: { requestId: string; user: string; channel: MessagePort } | null = null;
    const disconnect = () => {
      clearTimeout(retry); retry = undefined; clearTimeout(deadline);
      pending = null; linked = undefined; linkedUser = null; enable = false;
      port.current?.postMessage(JSON.stringify({ type: "artoro.signout" }));
    };
    const logout = () => { signingOut = true; disconnect(); };
    const resume = () => { signingOut = false; void sync.current(); };
    const activate = () => {
      if (!port.current || !identity.current.id || signingOut || pending || busy) return;
      paused = false; enable = true; retries = 0; linked = null; void sync.current();
    };
    sync.current = async () => {
      const current = identity.current;
      const channel = port.current;
      if (current.loading) return;
      if (!current.id) {
        if (!signingOut) disconnect();
        signingOut = false; paused = false; retries = 0; return;
      }
      if (!channel || signingOut || paused) return;
      if ((linked && linked !== current.id) || (pending && pending.user !== current.id)) disconnect();
      if (busy || linked === current.id || pending?.user === current.id) return;
      busy = true;
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 12000);
      const action = enable ? "enable" : "pair";
      enable = false;
      try {
        const response = await fetch("/api/android-push/native", {
          method: "POST", credentials: "same-origin", cache: "no-store",
          headers: { "Content-Type": "application/json" }, signal: controller.signal, body: JSON.stringify({ action }),
        });
        if (!response.ok) {
          if (response.status === 409) paused = true;
          if (response.status >= 500 || response.status === 429) retryLater();
          return;
        }
        const result = await response.json();
        if (!stopped && !signingOut && response.ok && identity.current.id === current.id &&
            typeof result.code === "string" && /^[A-Za-z0-9_-]{43}$/.test(result.code)) {
          if (channel !== port.current) return;
          const requestId = crypto.randomUUID();
          pending = { requestId, user: current.id, channel };
          deadline = setTimeout(() => {
            if (pending?.requestId === requestId) { pending = null; retryLater(); }
          }, 45000);
          channel.postMessage(JSON.stringify({ type: "artoro.enroll", grant: result.code, requestId }));
        }
      } catch {
        retryLater();
      } finally {
        clearTimeout(timer); busy = false;
        if (!stopped && (identity.current.id !== current.id || channel !== port.current)) void sync.current();
      }
    };
    const receive = (event: MessageEvent) => {
      if (event.origin !== "https://egxbots.com" || event.data !== "artoro.native.ready.v1" ||
          !event.ports?.[0]) return;
      clearTimeout(deadline); clearTimeout(retry); retry = undefined; retries = 0;
      paused = false; nativeReady = true; linkedUser = null; recordOpen();
      port.current?.close();
      port.current = event.ports[0];
      pending = null;
      port.current.onmessage = (message) => {
        try {
          const result = JSON.parse(message.data);
          if (result.type !== "artoro.enrolled" || !pending || result.requestId !== pending.requestId ||
              pending.channel !== port.current || pending.user !== identity.current.id) return;
          clearTimeout(deadline);
          linked = result.ok === true ? pending.user : null;
          linkedUser = linked;
          if (linked) retries = 0;
          else paused = true; // The APK also reports permission denial as false.
          pending = null;
          try { window.dispatchEvent(new Event("artoro-native-change")); } catch { /* non-browser test */ }
        } catch { /* Unrecognized native message. */ }
      };
      port.current.start();
      linked = null;
      void sync.current();
    };
    window.addEventListener("message", receive);
    window.addEventListener("artoro-local-signout", logout);
    window.addEventListener("artoro-signout-failed", resume);
    window.addEventListener("artoro-enable-current", activate);
    window.addEventListener("artoro-disabled", disconnect);
    const focus = () => { void sync.current(); };
    window.addEventListener("focus", focus);
    return () => {
      clearTimeout(deadline); clearTimeout(retry); nativeReady = false; linkedUser = null;
      window.removeEventListener("artoro-local-signout", logout);
      window.removeEventListener("artoro-signout-failed", resume);
      window.removeEventListener("artoro-enable-current", activate);
      window.removeEventListener("artoro-disabled", disconnect);
      stopped = true; window.removeEventListener("message", receive); window.removeEventListener("focus", focus); port.current?.close(); port.current = null; };
  }, []);
  useEffect(() => { void sync.current(); }, [user?.id, loading]);
  return null;
}
