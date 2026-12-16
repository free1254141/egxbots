"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { useAuth } from "@/contexts/AuthContext";
import { ANDROID_APK_URL } from "@/lib/android-download";
import { trackApkDownload } from "@/lib/apk-download-track";

const API = "/api/android-push/native";

type NativeDevice = { seen_at?: string | null };
type NativeStatus = {
  enabled: boolean;
  mode?: string;
  firebase?: { configured?: boolean; projectId?: string | null };
  linked: boolean;
  devices?: NativeDevice[];
  device_count?: number;
};

type TestResult = {
  ok?: boolean;
  accepted?: number;
  failed?: number;
  status?: string;
  results?: Array<{ status?: string; error_code?: string | null }>;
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

function formatSeen(value?: string | null) {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleString("ar-EG", { dateStyle: "medium", timeStyle: "short" });
}

export default function NativePushAccount() {
  const { user, loading: authLoading } = useAuth();
  const [status, setStatus] = useState<NativeStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [confirmDisable, setConfirmDisable] = useState(false);
  const [twa, setTwa] = useState(false);

  const loadStatus = useCallback(async () => {
    if (authLoading) return;
    if (!user?.id) {
      setStatus(null);
      setLoading(false);
      return;
    }
    try {
      const { response, data } = await post({ action: "status" });
      if (response.ok) setStatus(data as NativeStatus);
      else setNotice("تعذر قراءة حالة الإشعارات دلوقتي. جرّب تحديث الحالة.");
    } catch {
      setNotice("فيه مشكلة في الاتصال. جرّب تاني.");
    } finally {
      setLoading(false);
    }
  }, [authLoading, user?.id]);

  useEffect(() => {
    setTwa(typeof document !== "undefined" && document.referrer.startsWith("android-app://com.egxbots.artoro"));
  }, []);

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

  async function sendTest() {
    if (busy) return;
    setBusy(true);
    setNotice("");
    try {
      const { response, data } = await post({ action: "test" });
      if (response.ok) {
        const result = data as TestResult;
        if ((result.accepted || 0) > 0) {
          setNotice("تم إرسال الإشعار التجريبي من Firebase. شوف شريط الإشعارات على الموبايل — لو التطبيق مقفول أو الشاشة مقفولة، الإشعار المفروض يظهر برضه.");
        } else {
          const firstError = result.results?.find((item) => item.error_code)?.error_code;
          setNotice(firstError === "UNREGISTERED"
            ? "الموبايل محتاج يربط تاني — افتح تطبيق ARTORO واعمل تسجيل دخول."
            : "Firebase رفض الإشعار التجريبي. راجع التشخيص أو جرّب تاني.");
        }
      } else if (response.status === 429) {
        setNotice(`استنى ${data?.retry_after || 20} ثانية بين كل إشعار تجريبي والتاني.`);
      } else if (response.status === 409) {
        setNotice("مفيش جهاز مربوط بالحساب ده. افتح تطبيق ARTORO وسجّل الدخول الأول.");
        void loadStatus();
      } else if (data?.error === "firebase_not_configured") {
        setNotice("إعدادات Firebase على السيرفر ناقصة — المشكلة في النشر مش في الموبايل.");
      } else if (response.status === 401) {
        setNotice("سجّل الدخول تاني وافتح الصفحة.");
      } else {
        setNotice("الإشعار التجريبي ما اتبعتش. جرّب تاني بعد شوية.");
      }
    } catch {
      setNotice("فيه مشكلة في الاتصال. جرّب تاني.");
    } finally {
      setBusy(false);
    }
  }

  async function disconnectAll() {
    if (!confirmDisable) {
      setConfirmDisable(true);
      return;
    }
    setBusy(true);
    setNotice("");
    try {
      const { response } = await post({ action: "disable_all" });
      setNotice(response.ok
        ? "تم فصل كل الأجهزة المرتبطة بالحساب. مش هتوصلك إشعارات على الموبايل لحد ما تربط تاني."
        : "تعذر فصل الأجهزة. جرّب تاني.");
      if (response.ok) setStatus((current) => current ? { ...current, linked: false, devices: [], device_count: 0 } : current);
    } catch {
      setNotice("فيه مشكلة في الاتصال. جرّب تاني.");
    } finally {
      setBusy(false);
      setConfirmDisable(false);
    }
  }

  async function openAutomaticLink() {
    if (busy) return;
    setBusy(true);
    setNotice("");
    try {
      const { response, data } = await post({ action: "pair" });
      if (response.ok && typeof data?.code === "string" && /^[A-Za-z0-9_-]{43}$/.test(data.code)) {
        const webFallback = `artoro://egxbots/pair/${data.code}`;
        const intentLink = `intent://egxbots/pair/${data.code}#Intent;scheme=artoro;package=com.egxbots.artoro;end`;
        setNotice("جاري فتح تطبيق ARTORO لإكمال الربط تلقائيًا. وافق على الإشعارات لو ظهر طلب الإذن.");
        window.location.href = /Android/i.test(navigator.userAgent) ? intentLink : webFallback;
        window.setTimeout(() => { void loadStatus(); }, 2500);
      } else if (response.status === 503) {
        setNotice("ربط التطبيق مش متاح للحساب ده دلوقتي.");
      } else if (response.status === 401) {
        setNotice("سجّل الدخول الأول.");
      } else {
        setNotice("تعذر إنشاء جلسة ربط. جرّب تاني.");
      }
    } catch {
      setNotice("فيه مشكلة في الاتصال. جرّب تاني.");
    } finally {
      setBusy(false);
    }
  }

  if (authLoading || (user?.id && loading && !status)) {
    return <section dir="rtl" className="mx-auto my-8 max-w-lg rounded-2xl border border-zinc-500 p-5"><p>جارٍ التحميل…</p></section>;
  }

  if (!user?.id) {
    return (
      <section dir="rtl" className="mx-auto my-8 max-w-lg space-y-3 rounded-2xl border border-zinc-500 p-5">
        <h1 className="text-xl font-bold">إشعارات ARTORO على أندرويد</h1>
        <p>سجّل الدخول بنفس حساب ARTORO اللي عليه التطبيق عشان تربط الإشعارات.</p>
        <Link href="/login" prefetch={false} className="inline-flex min-h-11 items-center rounded-xl border border-zinc-500 px-4 py-2 text-sm font-semibold">تسجيل الدخول</Link>
      </section>
    );
  }

  const linked = Boolean(status?.linked);
  const lastSeen = status?.devices?.[0]?.seen_at;
  const buttonClass = "min-h-11 rounded-xl border border-zinc-500 px-4 py-2 text-sm font-semibold disabled:opacity-50";

  return (
    <section dir="rtl" className="mx-auto my-8 max-w-lg space-y-4 rounded-2xl border border-zinc-500 p-5">
      <div className="flex items-center justify-between gap-2">
        <h1 className="text-xl font-bold">إشعارات ARTORO على أندرويد</h1>
        <span className="rounded-full border border-emerald-500/50 px-2 py-0.5 text-[11px] font-bold text-emerald-600 dark:text-emerald-400">Firebase</span>
      </div>
      <p className="text-sm">الإشعارات بقت من تطبيق ARTORO نفسه عن طريق Firebase، مش من المتصفح. الربط بيتم تلقائيًا أول ما تسجّل الدخول جوه التطبيق.</p>

      {status && !status.enabled && (
        <p role="status" className="rounded-xl border border-amber-500/50 bg-amber-500/10 p-3 text-sm">ربط إشعارات التطبيق مش مفعّل للحساب ده دلوقتي.</p>
      )}

      {status?.enabled && linked && (
        <div className="space-y-3 rounded-xl border border-emerald-500/50 bg-emerald-500/10 p-3">
          <p className="font-semibold text-emerald-700 dark:text-emerald-300">التطبيق مربوط بحسابك على {status.device_count || 1} جهاز.</p>
          <p className="text-xs opacity-80">آخر تحديث للجهاز: {formatSeen(lastSeen)}</p>
          <div className="flex flex-wrap gap-2">
            <button type="button" className={buttonClass} disabled={busy} onClick={() => void sendTest()}>إرسال إشعار تجريبي</button>
            <button type="button" className={buttonClass} disabled={busy} onClick={() => void loadStatus()}>تحديث الحالة</button>
            <button type="button" className={buttonClass} disabled={busy} onClick={() => void disconnectAll()}>
              {confirmDisable ? "تأكيد فصل كل الأجهزة" : "فصل الأجهزة"}
            </button>
          </div>
        </div>
      )}

      {status?.enabled && !linked && (
        <div className="space-y-3 rounded-xl border border-zinc-500/60 p-3">
          <p className="font-semibold">لسه مفيش جهاز مربوط بالحساب ده.</p>
          <ol className="list-decimal space-y-1 pr-5 text-sm leading-6">
            <li>نزّل أو حدّث تطبيق ARTORO على الموبايل (إصدار 1.0.2 أو أحدث) <a className="underline" href={ANDROID_APK_URL} onClick={() => trackApkDownload("profile_notifications")}>تحميل APK</a>.</li>
            <li>افتح التطبيق وسجّل الدخول بنفس الحساب.</li>
            <li>وافق على إذن الإشعارات لما أندرويد يطلبه.</li>
            <li>الربط بيكتمل تلقائيًا خلال ثواني، وبعدها الصفحة دي هتعرض «التطبيق مربوط».</li>
          </ol>
          {twa && <p className="text-sm text-emerald-700 dark:text-emerald-300">إنت فاتح الصفحة من داخل تطبيق ARTORO — جاري محاولة الربط التلقائي.</p>}
          <div className="flex flex-wrap gap-2">
            <button type="button" className={buttonClass} disabled={busy} onClick={() => void openAutomaticLink()}>فتح التطبيق وربط الإشعارات</button>
            <button type="button" className={buttonClass} disabled={busy} onClick={() => void loadStatus()}>تحديث الحالة</button>
          </div>
        </div>
      )}

      {status?.enabled && (
        <p className="text-xs opacity-75">لو الإذن مرفوض: افتح إعدادات أندرويد ← التطبيقات ← ARTORO ← الإشعارات وفعّلها، وبعدين افتح التطبيق تاني.</p>
      )}

      {notice && <p role="status" className="rounded-xl border border-zinc-500/50 p-3 text-sm leading-6">{notice}</p>}

      <details className="text-xs opacity-80">
        <summary className="cursor-pointer font-semibold">تشخيص</summary>
        <div className="mt-2 space-y-1 font-mono">
          <p>native_push_enabled: {String(Boolean(status?.enabled))}</p>
          <p>firebase_configured: {String(Boolean(status?.firebase?.configured))}</p>
          <p>linked_devices: {status?.device_count ?? 0}</p>
        </div>
      </details>
    </section>
  );
}
