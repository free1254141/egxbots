"use client";

import { useEffect, useRef } from "react";
import { useAuth } from "@/contexts/AuthContext";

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
    let linked: string | null | undefined = null;
    let pending: { requestId: string; user: string; channel: MessagePort } | null = null;
    sync.current = async () => {
      const current = identity.current;
      const channel = port.current;
      if (!channel || current.loading) return;
      if (!current.id) { pending = null; channel.postMessage(JSON.stringify({ type: "artoro.signout" })); linked = undefined; return; }
      if (busy || linked === current.id || pending?.user === current.id) return;
      busy = true;
      try {
        const response = await fetch("/api/android-push/native", {
          method: "POST", credentials: "same-origin", cache: "no-store",
          headers: { "Content-Type": "application/json" }, body: JSON.stringify({ action: "pair" }),
        });
        const result = await response.json();
        if (!stopped && response.ok && identity.current.id === current.id &&
            typeof result.code === "string" && /^[A-Za-z0-9_-]{43}$/.test(result.code)) {
          if (channel !== port.current) return;
          const requestId = crypto.randomUUID();
          pending = { requestId, user: current.id, channel };
          channel.postMessage(JSON.stringify({ type: "artoro.enroll", grant: result.code, requestId }));
        }
      } catch {
        // Fail closed. A new channel or auth event can retry; never poll.
      } finally {
        busy = false;
        if (!stopped && (identity.current.id !== current.id || channel !== port.current)) void sync.current();
      }
    };
    const receive = (event: MessageEvent) => {
      if (event.origin !== "https://egxbots.com" || event.data !== "artoro.native.ready.v1" ||
          !event.ports?.[0]) return;
      port.current?.close();
      port.current = event.ports[0];
      pending = null;
      port.current.onmessage = (message) => {
        try {
          const result = JSON.parse(message.data);
          if (result.type !== "artoro.enrolled" || !pending || result.requestId !== pending.requestId ||
              pending.channel !== port.current || pending.user !== identity.current.id) return;
          linked = result.ok ? pending.user : null;
          pending = null;
          try { window.dispatchEvent(new Event("artoro-native-change")); } catch { /* non-browser test */ }
        } catch { /* Unrecognized native message. */ }
      };
      port.current.start();
      linked = null;
      void sync.current();
    };
    window.addEventListener("message", receive);
    const focus = () => { void sync.current(); };
    window.addEventListener("focus", focus);
    return () => { stopped = true; window.removeEventListener("message", receive); window.removeEventListener("focus", focus); port.current?.close(); port.current = null; };
  }, []);
  useEffect(() => { void sync.current(); }, [user?.id, loading]);
  return null;
}
