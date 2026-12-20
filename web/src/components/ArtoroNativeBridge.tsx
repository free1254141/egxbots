"use client";

import { useEffect, useRef } from "react";
import { recordPushStage } from "@/lib/native-push-telemetry";
import { useAuth } from "@/contexts/AuthContext";

let linkedUser: string | null = null;
let nativeReady = false;
const preferenceKey = (id: string) => "artoro:push:phone:" + id;
function preference(id: string) {
  try { return localStorage.getItem(preferenceKey(id)); }
  catch { return "off"; }
}
export function nativeLinkState(userId: string) {
  return { disabled: nativeReady && preference(userId) === "off", native: nativeReady, confirmed: !!userId && linkedUser === userId };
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
    let previousUser: string | undefined;
    let paused = false;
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
    const logout = () => { signingOut = true; disconnect(); };
    const resume = () => { signingOut = false; void sync.current(); };
    const disable = (event: Event) => {
      const id = identity.current.id;
      if (!port.current || !id || id !== linkedUser) return;
      try {
        localStorage.setItem(preferenceKey(id), "off");
        paused = true;
        disconnect();
        event.preventDefault(); // Command handed to the local APK.
      } catch { /* Do not report a saved preference on storage failure. */ }
    };
    const activate = (event: Event) => {
      if (!port.current || !identity.current.id || signingOut || pending || busy) return;
      try { localStorage.setItem(preferenceKey(identity.current.id), "on"); }
      catch { return; }
      event.preventDefault();
      paused = false; retries = 0; linked = null; void sync.current();
    };
    sync.current = async () => {
      const current = identity.current;
      const channel = port.current;
      if (current.loading) return;
      if (previousUser !== current.id) {
        paused = false;
        previousUser = current.id;
      }
      if (!current.id) {
        if (!signingOut) disconnect();
        signingOut = false; paused = false; retries = 0; return;
      }
      if (!channel || signingOut) return;
      recordPushStage("signed_in");
      if ((linked && linked !== current.id) || (pending && pending.user !== current.id)) disconnect();
      const choice = preference(current.id);
      if (choice === "off") {
        recordPushStage("local_opt_out");
        if (linked || pending) disconnect();
        return;
      }
      if (paused || busy || linked === current.id || pending?.user === current.id) return;
      busy = true;
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 12000);
      const action = choice === "on" ? "enable" : "pair";
      try {
        const response = await fetch("/api/android-push/native", {
          method: "POST", credentials: "same-origin", cache: "no-store",
          headers: { "Content-Type": "application/json" }, signal: controller.signal, body: JSON.stringify({ action }),
        });
        if (!response.ok) {
          recordPushStage(response.status === 409 ? "account_opt_out" : response.status === 401 ? "auth_required" : "grant_failed");
          if (response.status === 409 && current.id === identity.current.id) paused = true;
          if (response.status >= 500 || response.status === 429) retryLater();
          return;
        }
        const result = await response.json();
        if (!stopped && !signingOut && preference(current.id) !== "off" && response.ok && identity.current.id === current.id &&
            typeof result.code === "string" && /^[A-Za-z0-9_-]{43}$/.test(result.code)) {
          if (channel !== port.current) return;
          const requestId = crypto.randomUUID();
          pending = { requestId, user: current.id, channel };
          recordPushStage("grant_issued");
          deadline = setTimeout(() => {
            if (pending?.requestId === requestId) { pending = null; recordPushStage("native_timeout"); retryLater(); }
          }, 45000);
          channel.postMessage(JSON.stringify({ type: "artoro.enroll", grant: result.code, requestId }));
        }
      } catch {
        recordPushStage("network_error"); retryLater();
      } finally {
        clearTimeout(timer); busy = false;
        if (!stopped && (identity.current.id !== current.id || channel !== port.current)) void sync.current();
      }
    };
    const receive = (event: MessageEvent) => {
      if (event.origin !== "https://egxbots.com" || event.data !== "artoro.native.ready.v1" ||
          !event.ports?.[0]) return;
      clearTimeout(deadline); clearTimeout(retry); retry = undefined; retries = 0;
      paused = false; nativeReady = true; linkedUser = null; recordOpen(); recordPushStage("native_ready");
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
          recordPushStage(linked ? "linked" : "native_failed_unknown");
          if (linked) retries = 0;
          else paused = true; // The APK also reports permission denial as false.
          pending = null;
          try { window.dispatchEvent(new Event("artoro-native-change")); } catch { /* non-browser test */ }
        } catch { /* Unrecognized native message. */ }
      };
      port.current.start();
      window.dispatchEvent(new Event("artoro-native-change"));
      linked = null;
      void sync.current();
    };
    window.addEventListener("message", receive);
    window.addEventListener("artoro-local-signout", logout);
    window.addEventListener("artoro-signout-failed", resume);
    window.addEventListener("artoro-enable-current", activate);
    window.addEventListener("artoro-disable-current", disable);
    const focus = () => { void sync.current(); };
    window.addEventListener("focus", focus);
    return () => {
      clearTimeout(deadline); clearTimeout(retry); nativeReady = false; linkedUser = null;
      window.removeEventListener("artoro-local-signout", logout);
      window.removeEventListener("artoro-signout-failed", resume);
      window.removeEventListener("artoro-enable-current", activate);
      window.removeEventListener("artoro-disable-current", disable);
      stopped = true; window.removeEventListener("message", receive); window.removeEventListener("focus", focus); port.current?.close(); port.current = null; };
  }, []);
  useEffect(() => { void sync.current(); }, [user?.id, loading]);
  return null;
}
