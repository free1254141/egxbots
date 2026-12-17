"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { useAuth } from "@/contexts/AuthContext";
import { ANDROID_APK_URL } from "@/lib/android-download";
import { trackApkDownload } from "@/lib/apk-download-track";

const API = "/api/android-push/native";

type NativeStatus = {
  enabled: boolean;
  linked: boolean;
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
        setStatus({ enabled: Boolean(data?.enabled), linked: Boolean(data?.linked) });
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
        setStatus((current) => current ? { ...current, linked: false } : current);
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

  const linked = Boolean(status?.linked);
  const buttonClass = "min-h-11 rounded-xl border border-zinc-500 px-4 py-2 text-sm font-semibold disabled:opacity-50";

  return (
    <section dir="rtl" className="mx-auto my-8 max-w-lg space-y-4 rounded-2xl border border-zinc-500 p-5">
      <h1 className="text-xl font-bold">الإشعارات</h1>
      <p className="text-sm leading-6">خليك على اطلاع بكل جديد: التقارير والتوصيات والتنبيهات المهمة لحسابك.</p>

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

      {status?.enabled && linked && (
        <div className="space-y-3 rounded-xl border border-emerald-500/50 bg-emerald-500/10 p-3">
          <p className="font-semibold text-emerald-700 dark:text-emerald-300">الإشعارات مفعّلة على موبايلك ✅</p>
          <p className="text-sm leading-6">هتوصلك التنبيهات على التطبيق طالما مسجّل الدخول بحسابك.</p>
          <div>
            <button type="button" className={buttonClass} disabled={busy} onClick={() => void disableNotifications()}>
              {confirmDisable ? "تأكيد إلغاء التفعيل" : "إلغاء تفعيل الإشعارات"}
            </button>
          </div>
        </div>
      )}

      {status?.enabled && !linked && (
        <div className="space-y-3 rounded-xl border border-zinc-500/60 p-3">
          <p className="font-semibold">الإشعارات مش مفعّلة على الموبايل لسه</p>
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
    </section>
  );
}
