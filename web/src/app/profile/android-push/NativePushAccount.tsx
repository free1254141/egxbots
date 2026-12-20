"use client";

import { nativeLinkState } from "@/components/ArtoroNativeBridge";
import Link from "next/link";
import { Bell, CheckCheck, Trash2, ArrowUpLeft, Smartphone } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { useAuth } from "@/contexts/AuthContext";
import { ANDROID_APK_URL } from "@/lib/android-download";
import { trackApkDownload } from "@/lib/apk-download-track";

const API = "/api/android-push/native";

type InboxItem = { id: string; kind: string; title: string; body: string; href: string; created_at: string; read_at: string | null };

type NativeStatus = {
  enabled: boolean;
  linked: boolean;
  count: number;
};

async function post(body: object) {
  const response = await fetch(API, {
    method: "POST",
    credentials: "same-origin",
    cache: "no-store",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await response.json().catch(() => ({}));
  return { response, data };
}

export default function NativePushAccount() {
  const { user, loading: authLoading } = useAuth();
  const [status, setStatus] = useState<NativeStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [confirmDisable, setConfirmDisable] = useState(false);
  const [items, setItems] = useState<InboxItem[]>([]);
  const [visibleCount, setVisibleCount] = useState(25);
  const [inboxLoading, setInboxLoading] = useState(true);
  const [inboxError, setInboxError] = useState(false);
  const [showSettings, setShowSettings] = useState(false);
  const loadInbox = useCallback(async () => {
    if (!user?.id) { setInboxLoading(false); return; }
    try {
      const result = await fetch("/api/notifications/inbox", { credentials: "same-origin", cache: "no-store" });
      if (!result.ok) throw new Error("inbox");
      const data = await result.json();
      setItems(data.items || []);
      setInboxError(false);
      window.dispatchEvent(new CustomEvent("artoro-inbox-count", { detail: data.unread || 0 }));
    } catch { setInboxError(true); }
    finally { setInboxLoading(false); }
  }, [user?.id]);

  useEffect(() => { void loadInbox(); }, [loadInbox]);

  async function changeItem(item: InboxItem, action: "read" | "delete") {
    const result = await fetch("/api/notifications/inbox", {
      method: "PATCH", credentials: "same-origin", keepalive: true,
      headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id: item.id, action }),
    }).catch(() => null);
    if (!result?.ok) { setInboxError(true); return; }
    setItems((current) => {
      const next = action === "delete" ? current.filter((n) => n.id !== item.id) :
        current.map((n) => n.id === item.id ? { ...n, read_at: new Date().toISOString() } : n);
      window.dispatchEvent(new CustomEvent("artoro-inbox-count", { detail: next.filter((n) => !n.read_at).length }));
      return next;
    });
  }


  const loadStatus = useCallback(async () => {
    if (authLoading) return;
    if (!user?.id) {
      setStatus(null);
      setLoading(false);
      return;
    }
    try {
      const { response, data } = await post({ action: "status" });
      if (response.ok) {
        setStatus({ enabled: Boolean(data?.enabled), linked: Boolean(data?.linked), count: Number(data?.device_count || 0) });
        setNotice("");
      } else {
        setNotice("تعذر قراءة حالة الإشعارات. جرّب تحديث الحالة.");
      }
    } catch {
      setNotice("فيه مشكلة في الاتصال. جرّب تحديث الحالة.");
    } finally {
      setLoading(false);
    }
  }, [authLoading, user?.id]);

  useEffect(() => {
    setLoading(true);
    void loadStatus();
  }, [loadStatus]);

  useEffect(() => {
    if (!user?.id) return;
    const refresh = () => {
      if (document.visibilityState === "visible") void loadStatus();
    };
    const onBridgeChange = () => void loadStatus();
    window.addEventListener("focus", refresh);
    document.addEventListener("visibilitychange", refresh);
    window.addEventListener("artoro-native-change", onBridgeChange);
    return () => {
      window.removeEventListener("focus", refresh);
      document.removeEventListener("visibilitychange", refresh);
      window.removeEventListener("artoro-native-change", onBridgeChange);
    };
  }, [loadStatus, user?.id]);

  async function activateOnPhone() {
    if (busy) return;
    setBusy(true);
    setNotice("");
    try {
      if (nativeLinkState(user?.id || "").native) {
        setNotice("جاري ربط الجهاز. وافق على إذن الإشعارات لو ظهر لك.");
        window.dispatchEvent(new Event("artoro-enable-current"));
        return;
      }
      const { response, data } = await post({ action: "enable" });
      if (response.ok && typeof data?.code === "string" && /^[A-Za-z0-9_-]{43}$/.test(data.code)) {
        const webFallback = `artoro://egxbots/pair/${data.code}`;
        const intentLink = `intent://egxbots/pair/${data.code}#Intent;scheme=artoro;package=com.egxbots.artoro;end`;
        window.location.href = /Android/i.test(navigator.userAgent) ? intentLink : webFallback;
        window.setTimeout(() => { void loadStatus(); }, 2500);
      } else {
        setNotice("مش قادرين نفعّل الإشعارات دلوقتي. جرّب تاني بعد شوية.");
      }
    } catch {
      setNotice("فيه مشكلة في الاتصال. جرّب تاني.");
    } finally {
      setBusy(false);
    }
  }

  async function disableNotifications() {
    if (!confirmDisable) {
      setConfirmDisable(true);
      return;
    }
    setBusy(true);
    setNotice("");
    try {
      const { response } = await post({ action: "disable_all" });
      if (response.ok) {
        window.dispatchEvent(new Event("artoro-disabled"));
        setStatus((current) => current ? { ...current, linked: false, count: 0 } : current);
        setNotice("تم إلغاء تفعيل الإشعارات.");
      } else {
        setNotice("تعذر إلغاء التفعيل دلوقتي. جرّب تاني.");
      }
    } catch {
      setNotice("فيه مشكلة في الاتصال. جرّب تاني.");
    } finally {
      setBusy(false);
      setConfirmDisable(false);
    }
  }

  if (authLoading || (user?.id && loading && !status)) {
    return (
      <section dir="rtl" className="mx-auto my-8 max-w-lg rounded-2xl border border-zinc-500 p-5">
        <p>جارٍ التحميل…</p>
      </section>
    );
  }

  if (!user?.id) {
    return (
      <section dir="rtl" className="mx-auto my-8 max-w-lg space-y-3 rounded-2xl border border-zinc-500 p-5">
        <h1 className="text-xl font-bold">الإشعارات</h1>
        <p>سجّل الدخول الأول عشان تفعّل الإشعارات على موبايلك.</p>
        <Link href="/login" prefetch={false} className="inline-flex min-h-11 items-center rounded-xl border border-zinc-500 px-4 py-2 text-sm font-semibold">
          تسجيل الدخول
        </Link>
      </section>
    );
  }

  const linked = Boolean(status?.linked && nativeLinkState(user.id).confirmed);
  const buttonClass = "min-h-11 rounded-xl border border-zinc-500 px-4 py-2 text-sm font-semibold disabled:opacity-50";

  return (
    <section dir="rtl" className="mx-auto my-4 w-full max-w-2xl space-y-4 px-3 pb-24 sm:my-8 sm:px-5">
      <header className="rounded-2xl border border-zinc-700 bg-zinc-950 p-4 text-white sm:p-6">
        <div className="flex items-center gap-3"><span className="rounded-xl bg-amber-400 p-2 text-black"><Bell size={22} /></span>
          <div><h1 className="text-xl font-black">الإشعارات</h1><p className="text-sm text-zinc-300">تقاريرك وتنبيهاتك في مكان واحد</p></div></div>
        <p className="mt-3 text-xs text-zinc-400">الإشعارات الجديدة تظهر هنا، والتقارير السابقة متاحة للرجوع إليها.</p>
      </header>
      <div className="flex items-center justify-between gap-2">
        <h2 className="font-bold">الرسائل والتقارير</h2>
        <button type="button" onClick={() => { setInboxLoading(true); void loadInbox(); }}
          className="min-h-11 rounded-xl border border-zinc-500 px-3 text-xs font-bold">تحديث</button>
      </div>
      {inboxError && <p role="alert" className="rounded-xl border border-rose-500 p-3 text-sm">تعذر تحديث الإشعارات. جرّب مرة تانية.</p>}
      {inboxLoading && <p role="status" className="p-4 text-sm">جارٍ تحميل الإشعارات…</p>}
      {!inboxLoading && !items.length && !inboxError && <p className="rounded-2xl border border-zinc-700 p-6 text-center text-sm">مفيش إشعارات أو تقارير حالياً.</p>}
      <div className="space-y-2">
        {items.slice(0, visibleCount).map((item) => (
          <article key={item.id} className={item.read_at ? "min-w-0 rounded-2xl border border-zinc-700/50 bg-zinc-500/5 p-3 sm:p-4" : "min-w-0 rounded-2xl border border-amber-500/70 bg-amber-500/10 p-3 sm:p-4"}>
            <div className="flex min-w-0 items-start gap-3">
              <span aria-hidden="true" className={item.read_at ? "mt-1 h-2.5 w-2.5 shrink-0 rounded-full bg-transparent" : "mt-1 h-2.5 w-2.5 shrink-0 rounded-full bg-amber-400"} />
              <div className="min-w-0 flex-1">
                <Link href={item.href} prefetch={false} onClick={() => { if (!item.read_at) void changeItem(item, "read"); }}
                  className="group block min-w-0 rounded-lg focus-visible:outline focus-visible:outline-2 focus-visible:outline-amber-400">
                  <span className="flex items-start justify-between gap-2 font-bold"><span className="break-words">{item.title}</span><ArrowUpLeft className="mt-1 shrink-0 opacity-60" size={16} /></span>
                  <span className="mt-1 block break-words text-sm leading-6 text-zinc-600 dark:text-zinc-300">{item.body}</span>
                </Link>
                <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
                  <time dateTime={item.created_at} className="text-xs text-zinc-500">{new Date(item.created_at).toLocaleDateString("ar-EG", { day: "numeric", month: "short", year: "numeric" })}</time>
                  <div className="flex gap-2">
                    {!item.read_at && <button type="button" onClick={() => void changeItem(item, "read")} className="inline-flex min-h-11 items-center gap-1 rounded-lg px-2 text-xs font-semibold"><CheckCheck size={15} /> تحديد كمقروء</button>}
                    <button type="button" onClick={() => void changeItem(item, "delete")} aria-label={"حذف " + item.title}
                      className="inline-flex min-h-11 items-center gap-1 rounded-lg px-2 text-xs font-semibold text-rose-600 dark:text-rose-400"><Trash2 size={15} /> حذف</button>
                  </div>
                </div>
              </div>
            </div>
          </article>
        ))}
      </div>
      {items.length > visibleCount && <button type="button" onClick={() => setVisibleCount((n) => n + 25)} className="min-h-11 w-full rounded-xl border border-zinc-600 text-sm font-bold">عرض المزيد من التقارير</button>}
      <button type="button" onClick={() => setShowSettings((v) => !v)}
        aria-expanded={showSettings} className="flex min-h-12 w-full items-center gap-2 rounded-xl border border-zinc-600 px-4 text-sm font-bold">
        <Smartphone size={18} /> إعدادات إشعارات الموبايل <span className="ms-auto">{showSettings ? "−" : "+"}</span>
      </button>
      {showSettings && <div className="space-y-4">

      {!status && (
        <button type="button" className="min-h-11 rounded-xl border border-zinc-500 px-4 py-2 text-sm font-semibold" onClick={() => void loadStatus()}>
          تحديث الحالة
        </button>
      )}

      {status && !status.enabled && (
        <p role="status" className="rounded-xl border border-zinc-500/60 p-3 text-sm">
          الإشعارات مش متاحة دلوقتي. جرّب تاني بعد شوية.
        </p>
      )}

      {status?.enabled && <p>عدد الأجهزة المرتبطة بحسابك حاليًا {status.count}</p>}
      {status?.enabled && status.linked && (
        <div className="space-y-3 rounded-xl border border-emerald-500/50 bg-emerald-500/10 p-3">
          <p className="font-semibold text-emerald-700 dark:text-emerald-300">{linked ? "تم تأكيد ربط الجهاز الحالي ✅" : "فيه أجهزة مرتبطة بحسابك"}</p>
          <p className="text-sm leading-6">تسجيل الخروج بيفصل الجهاز الحالي فقط.</p>
          <div>
            <button type="button" className={buttonClass} disabled={busy} onClick={() => void disableNotifications()}>
              {confirmDisable ? "تأكيد الإلغاء على كل الأجهزة" : "إلغاء الإشعارات على كل الأجهزة"}
            </button>
          </div>
        </div>
      )}

      {status?.enabled && !linked && (
        <div className="space-y-3 rounded-xl border border-zinc-500/60 p-3">
          <p className="font-semibold">ربط الجهاز الحالي لسه مش متأكد</p>
          <ol className="list-decimal space-y-1 pr-5 text-sm leading-6">
            <li>حمّل تطبيق ARTORO وافتحه على موبايلك.</li>
            <li>سجّل الدخول بنفس الحساب.</li>
            <li>وافق على الإشعارات لو ظهرلك طلب الإذن — التفعيل هيكمل لوحده.</li>
          </ol>
          <div className="flex flex-wrap gap-2">
            <button type="button" className={buttonClass} disabled={busy} onClick={() => void activateOnPhone()}>
              تفعيل الإشعارات على الموبايل
            </button>
            <a
              href={ANDROID_APK_URL}
              onClick={() => trackApkDownload("profile_notifications")}
              className="inline-flex min-h-11 items-center rounded-xl border border-zinc-500 px-4 py-2 text-sm font-semibold"
            >
              تحميل تطبيق ARTORO
            </a>
          </div>
        </div>
      )}

      {notice && <p role="status" className="rounded-xl border border-zinc-500/50 p-3 text-sm leading-6">{notice}</p>}
      </div>}
    </section>
  );
}
