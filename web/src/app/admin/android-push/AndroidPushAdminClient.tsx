"use client";

import { useCallback, useEffect, useState } from "react";

type AdminDevice = { id: string; user_id: string; seen_at: string | null; active: boolean };
type AdminEvent = {
  event_key: string;
  kind: string;
  subkind?: string;
  title?: string;
  status: string;
  devices: number;
  accepted: number;
  failed: number;
  finished_at?: string;
  source?: string;
  results?: Array<{ status: string; error_code?: string }>;
};
type AdminData = {
  ok: boolean;
  config: { enrollmentMode: string; enrollmentEnabled: boolean; packageName: string; firebase: { configured: boolean; projectId: string | null } };
  summary: { devices_total: number; devices_active: number; events: number; accepted: number; failed: number; errors: Record<string, number> };
  apk_downloads?: {
    native_opens?: number | null;
    total: number;
    unique_visitors: number;
    today: number;
    last7: number;
    by_source: Record<string, number>;
    recent: Array<{ at: string | null; source: string; day: string }>;
  };
  enrollment_diagnostics?: { available: boolean; limited: boolean; recent: Array<{ stage: string; day: string; at: string }> };
  journey?: {
    stages: Record<string, number>;
    failures: Record<string, number>;
    installs: number;
    devices?: {
      installs_with_device: number;
      app_versions: Record<string, number>;
      android_versions: Record<string, number>;
      manufacturers: Record<string, number>;
      models: Record<string, number>;
    };
  } | null;
  attempts?: {
    available: boolean;
    recent: Array<{
      visitor: string;
      event: string;
      code?: string;
      device?: {
        app_version?: string;
        app_version_code?: number;
        android_version?: string;
        android_sdk?: number;
        manufacturer?: string;
        model?: string;
      };
      attempt_count: number;
      first_at: string;
      last_at: string;
    }>;
  };
  devices: AdminDevice[];
  events: AdminEvent[];
};

function deviceLabel(device?: {
  app_version?: string;
  android_version?: string;
  manufacturer?: string;
  model?: string;
}) {
  if (!device) return "—";
  const phone = [device.manufacturer, device.model].filter(Boolean).join(" ");
  const versions = [
    device.app_version ? `تطبيق ${device.app_version}` : "",
    device.android_version ? `Android ${device.android_version}` : "",
  ].filter(Boolean).join(" · ");
  return [phone, versions].filter(Boolean).join(" — ") || "—";
}

function topEntries(map?: Record<string, number>, limit = 12) {
  return Object.entries(map || {}).sort((a, b) => b[1] - a[1]).slice(0, limit);
}

function fmt(value?: string | null) {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "—" : date.toLocaleString("ar-EG", { dateStyle: "medium", timeStyle: "short" });
}

export default function AndroidPushAdminClient() {
  const [data, setData] = useState<AdminData | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [testUserId, setTestUserId] = useState("");
  const [version, setVersion] = useState("1.0.3");
  const [reportDate, setReportDate] = useState(() => new Intl.DateTimeFormat("en-CA", { timeZone: "Africa/Cairo", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date(Date.now() - 86_400_000)));
  const [confirmBroadcast, setConfirmBroadcast] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const response = await fetch("/api/admin/android-push", { cache: "no-store", credentials: "same-origin" });
      const body = await response.json().catch(() => ({}));
      if (response.ok) setData(body as AdminData);
      else setNotice("تعذر تحميل بيانات الإشعارات.");
    } catch {
      setNotice("فيه مشكلة في الاتصال.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  async function postAction(body: object) {
    setBusy(true);
    setNotice("");
    try {
      const response = await fetch("/api/admin/android-push", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const result = await response.json().catch(() => ({}));
      if (response.ok && result.ok) {
        setNotice(`تم قبول الإشعار: ${result.event?.accepted || 0} من ${result.event?.devices || 0} جهاز.`);
        await load();
      } else if (result.error === "already_sent") {
        setNotice("إشعار التحديث ده اتبعت النهارده بالفعل. استخدم «إعادة الإرسال» لو متأكد.");
      } else if (result.error === "report_not_ready") {
        setNotice("تقرير الجلسة المختارة مش جاهز للنشر.");
      } else if (result.error === "no_device") {
        setNotice("مفيش أجهزة مرتبطة بالحساب ده.");
      } else if (result.error === "no_devices") {
        setNotice("مفيش أجهزة نشطة.");
      } else if (result.error === "firebase_not_configured") {
        setNotice("إعدادات Firebase مش مكتملة على السيرفر.");
      } else {
        setNotice("العملية ما كملتش. راجع الحالة وحاول تاني.");
      }
    } catch {
      setNotice("فيه مشكلة في الاتصال.");
    } finally {
      setBusy(false);
    }
  }

  const button = "min-h-10 rounded-lg border-2 border-black dark:border-white px-4 py-2 text-xs font-black";

  return (
    <main dir="rtl" className="min-h-screen bg-white dark:bg-zinc-950 px-4 py-6 text-black dark:text-white md:px-8">
      <div className="mx-auto max-w-6xl space-y-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h1 className="text-2xl font-black">إشعارات أندرويد (Firebase)</h1>
            <p className="text-xs opacity-70">متابعة الأجهزة المرتبطة ونتائج الإرسال والأخطاء.</p>
          </div>
          <div className="flex items-center gap-2">
            <a href="/admin" className={button}>رجوع للأدمن</a>
            <button type="button" className={button} disabled={loading} onClick={() => void load()}>تحديث</button>
          </div>
        </div>

        {notice && <p role="status" className="rounded-xl border-2 border-black dark:border-white p-3 text-sm">{notice}</p>}

        {loading && !data && <p>جارٍ التحميل…</p>}

        {data && (
          <>
            <section className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <div className="rounded-2xl border-2 border-black p-4 dark:border-white">
                <p className="text-xs opacity-70">Firebase</p>
                <p className={`mt-1 text-lg font-black ${data.config.firebase.configured ? "text-emerald-600" : "text-red-600"}`}>
                  {data.config.firebase.configured ? "مُعد بالكامل" : "ناقص الإعدادات"}
                </p>
                <p className="text-[11px] opacity-70">{data.config.firebase.projectId || "saas-stocks"}</p>
              </div>
              <div className="rounded-2xl border-2 border-black p-4 dark:border-white">
                <p className="text-xs opacity-70">تفعيل التسجيل</p>
                <p className="mt-1 text-lg font-black">{data.config.enrollmentEnabled ? "مفعّل لكل المستخدمين" : data.config.enrollmentMode}</p>
                <p className="text-[11px] opacity-70">{data.config.packageName || "—"}</p>
              </div>
              <div className="rounded-2xl border-2 border-black p-4 dark:border-white">
                <p className="text-xs opacity-70">الأجهزة</p>
                <p className="mt-1 text-lg font-black">{data.summary.devices_active} نشط / {data.summary.devices_total}</p>
                <p className="text-[11px] opacity-70">نشط خلال 60 يوم</p>
              </div>
              <div className="rounded-2xl border-2 border-black p-4 dark:border-white">
                <p className="text-xs opacity-70">آخر 100 حدث</p>
                <p className="mt-1 text-lg font-black">{data.summary.accepted} مقبول / {data.summary.failed} فشل</p>
                <p className="text-[11px] opacity-70">{data.summary.events} حدث مسجل</p>
              </div>
            </section>

            {data.enrollment_diagnostics && <section className="rounded-xl border p-4 my-4" dir="rtl">
        <h2 className="font-bold">تشخيص ربط إشعارات التطبيق</h2>
        <p>مراحل أبلغ عنها التطبيق خلال آخر ٧ أيام. لا تثبت اكتمال التحميل أو عدد الأجهزة الفعلية. النسخ القديمة قد لا تحدد سبب فشل الربط.</p>
        {!data.enrollment_diagnostics.available ? <p>تعذر تحميل التشخيص</p> :
          <ul>{Object.entries(data.enrollment_diagnostics.recent.reduce((acc, item) => {
            acc[item.stage] = (acc[item.stage] || 0) + 1; return acc;
          }, {} as Record<string, number>)).map(([stage, count]) => <li key={stage}>{({
            native_ready: "فتح التطبيق ووصول الجسر", signed_in: "تسجيل الدخول",
            local_opt_out: "الإشعارات موقوفة على الهاتف", account_opt_out: "الإشعارات موقوفة للحساب",
            auth_required: "يلزم تسجيل الدخول", grant_failed: "فشل إصدار إذن الربط",
            grant_issued: "بدأ الربط الأصلي وطلب الإذن والتوكن",
            native_timeout: "انتهت مهلة رد التطبيق", network_error: "خطأ اتصال",
            linked: "أكد التطبيق نجاح الربط", native_failed_unknown: "فشل أصلي دون سبب مفصل",
          } as Record<string, string>)[stage] || stage}: {count}</li>)}</ul>}
        <ul>{data.enrollment_diagnostics.recent.slice(0, 15).map((item, index) =>
          <li key={index}>{fmt(item.at)} — {item.stage}</li>)}</ul>
        {data.enrollment_diagnostics.limited && <p>المعروض أحدث ٢٠٠٠ سجل فقط</p>}
      </section>}
      {data.apk_downloads && (
              <section className="space-y-3 rounded-2xl border-2 border-black p-4 dark:border-white">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h2 className="font-black">تحميلات تطبيق ARTORO (APK)</h2>
                  <p className="text-xs opacity-70">الضغطات من روابط الموقع. أول فتح تقديري لكل متصفح اتصل بالتطبيق من بداية التتبع، حتى بدون إشعارات.</p>
                </div>
                <div className="grid gap-3 sm:grid-cols-4">
                  <div className="rounded-xl border p-3">
                    <p className="text-xs opacity-70">ضغطات التحميل</p>
                    <p className="mt-1 text-2xl font-black">{data.apk_downloads.total}</p>
                  </div>
                  <div className="rounded-xl border p-3">
                    <p className="text-xs opacity-70">زوار مختلفون (تقديري)</p>
                    <p className="mt-1 text-2xl font-black">{data.apk_downloads.unique_visitors}</p>
                  </div>
                  <div className="rounded-xl border p-3">
                    <p className="text-xs opacity-70">اليوم (القاهرة)</p>
                    <p className="mt-1 text-2xl font-black">{data.apk_downloads.today}</p>
                  </div>
                  <div className="rounded-xl border p-3">
                    <p className="text-xs opacity-70">آخر 7 أيام</p>
                    <p className="mt-1 text-2xl font-black">{data.apk_downloads.last7}</p>
                  </div>
                </div>
                <p className="rounded-xl border p-3">أول فتح مسجّل للتطبيق (تقديري) <strong>{data.apk_downloads.native_opens ?? "غير متاح"}</strong></p>
                {Object.keys(data.apk_downloads.by_source || {}).length > 0 && (
                  <div className="flex flex-wrap gap-2 text-xs">
                    {Object.entries(data.apk_downloads.by_source).map(([source, count]) => (
                      <span key={source} className="rounded-full border px-2 py-1 font-mono">{source}: {count}</span>
                    ))}
                  </div>
                )}
                <div className="overflow-x-auto">
                  <table className="w-full text-right text-xs">
                    <thead className="opacity-70">
                      <tr><th className="p-2">الوقت</th><th className="p-2">المصدر</th><th className="p-2">اليوم</th></tr>
                    </thead>
                    <tbody>
                      {data.apk_downloads.recent.map((item, index) => (
                        <tr key={`${item.at}-${index}`} className="border-t border-black/20 dark:border-white/20">
                          <td className="p-2 whitespace-nowrap">{fmt(item.at)}</td>
                          <td className="p-2 font-mono" dir="ltr">{item.source}</td>
                          <td className="p-2 font-mono" dir="ltr">{item.day}</td>
                        </tr>
                      ))}
                      {data.apk_downloads.recent.length === 0 && <tr><td colSpan={3} className="p-4 text-center opacity-70">مفيش تحميلات مسجلة لسه.</td></tr>}
                    </tbody>
                  </table>
                </div>
              </section>
            )}

            <section className="space-y-3 rounded-2xl border-2 border-black p-4 dark:border-white">
              <h2 className="font-black">رحلة تسجيل الجهاز (أجهزة مختلفة لكل مرحلة)</h2>
              <p className="text-xs opacity-70">من أول فتح للتطبيق لحد الربط، مع أكواد الفشل. صفر في مرحلة يعني إن مفيش جهاز وصلها أو إن نسخة التطبيق/الموقع اللي بتبلّغ عنها لسه ما اتنشرتش.</p>
              {data.journey ? (
                <>
                  <div className="flex flex-wrap gap-2 text-xs">
                    {["app_first_open","native_ready","signed_in","permission_requested","permission_granted","permission_denied","notifications_disabled","token_received","token_failed","grant_issued","registration_started","registration_succeeded","registration_failed","linked"].map((stage) => (
                      <span key={stage} className="rounded-full border px-2 py-1 font-mono">{stage}: {data.journey?.stages[stage] || 0}</span>
                    ))}
                  </div>
                  {Object.keys(data.journey.failures).length > 0 && (
                    <div className="flex flex-wrap gap-2 text-xs">
                      {Object.entries(data.journey.failures).map(([code, count]) => (
                        <span key={code} className="rounded-full border border-red-500 px-2 py-1 font-mono text-red-600">{code}: {count}</span>
                      ))}
                    </div>
                  )}
                  {data.journey.devices && (
                    <div className="space-y-2">
                      <p className="text-xs opacity-70">
                        أجهزة بلّغت عن نسختها وموديلها: {data.journey.devices.installs_with_device} من {data.journey.installs} تثبيت
                        (النسخ القديمة قبل APK 1.0.5 ما بتبعتش البيانات دي).
                      </p>
                      {([
                        ["نسخة التطبيق", data.journey.devices.app_versions],
                        ["نسخة Android", data.journey.devices.android_versions],
                        ["الموديل", data.journey.devices.models],
                      ] as Array<[string, Record<string, number>]>).map(([label, map]) => (
                        topEntries(map).length > 0 && (
                          <div key={label} className="flex flex-wrap items-center gap-2 text-xs">
                            <span className="font-black">{label}:</span>
                            {topEntries(map).map(([value, count]) => (
                              <span key={value} className="rounded-full border px-2 py-1" dir="ltr">{value}: {count}</span>
                            ))}
                          </div>
                        )
                      ))}
                    </div>
                  )}
                </>
              ) : <p className="text-xs">بيانات الرحلة غير متاحة.</p>}
            </section>

            <section className="space-y-3 rounded-2xl border-2 border-black p-4 dark:border-white">
              <h2 className="font-black">تاريخ محاولات الربط</h2>
              <p className="text-xs opacity-70">
                كل محاولة بسجلها، والتكرار لنفس الجهاز والسبب خلال 15 دقيقة بيتحسب عدّاد في نفس السجل.
                السجل بيحتفظ بآخر 200 محاولة لكل جهاز ولمدة 90 يوم.
              </p>
              {!data.attempts?.available ? (
                <p className="text-xs">سجل المحاولات لسه مش مفعّل (جدول التشخيص ما اتطبقش على قاعدة البيانات بعد) — عدّاد الرحلة اللي فوق شغال عادي.</p>
              ) : data.attempts.recent.length === 0 ? (
                <p className="text-xs">مفيش محاولات مسجلة لسه.</p>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-right text-xs">
                    <thead className="opacity-70">
                      <tr>
                        <th className="p-2">آخر محاولة</th><th className="p-2">المرحلة</th>
                        <th className="p-2">السبب</th><th className="p-2">مرات</th>
                        <th className="p-2">الجهاز</th><th className="p-2">التثبيت</th>
                      </tr>
                    </thead>
                    <tbody>
                      {data.attempts.recent.map((attempt, index) => (
                        <tr key={`${attempt.visitor}-${attempt.last_at}-${index}`} className="border-t border-black/20 dark:border-white/20">
                          <td className="p-2 whitespace-nowrap">{fmt(attempt.last_at)}</td>
                          <td className="p-2 font-mono" dir="ltr">{attempt.event}</td>
                          <td className="p-2 font-mono" dir="ltr">{attempt.code || "—"}</td>
                          <td className="p-2 font-mono" dir="ltr">{attempt.attempt_count}</td>
                          <td className="p-2">{deviceLabel(attempt.device)}</td>
                          <td className="p-2 font-mono" dir="ltr">{attempt.visitor.slice(0, 8)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>

            {Object.keys(data.summary.errors).length > 0 && (
              <section className="rounded-2xl border-2 border-black p-4 dark:border-white">
                <h2 className="font-black">توزيع الأخطاء</h2>
                <div className="mt-2 flex flex-wrap gap-2 text-xs">
                  {Object.entries(data.summary.errors).map(([code, count]) => (
                    <span key={code} className="rounded-full border px-2 py-1 font-mono">{code}: {count}</span>
                  ))}
                </div>
              </section>
            )}

            <section className="grid gap-4 lg:grid-cols-2">
              <div className="space-y-2 rounded-2xl border-2 border-black p-4 dark:border-white">
                <h2 className="font-black">إرسال إشعار تجريبي لحساب</h2>
                <div className="flex flex-wrap gap-2">
                  <input value={testUserId} onChange={(event) => setTestUserId(event.target.value)} dir="ltr"
                    placeholder="Supabase user UUID" className="min-h-10 flex-1 rounded-lg border px-3 text-xs" />
                  <button type="button" className={button} disabled={busy || !testUserId.trim()}
                    onClick={() => void postAction({ action: "test_user", user_id: testUserId })}>إرسال تجريبي</button>
                </div>
              </div>
              <div className="space-y-2 rounded-2xl border-2 border-black p-4 dark:border-white">
                <h2 className="font-black">معاينة إشعار تقرير السوق</h2>
                <p className="text-xs opacity-70">يرسل رابط التقرير المعتمد للحساب المحدد بالأعلى مع شعار الموقع داخل الإشعار.</p>
                <div className="flex flex-wrap gap-2">
                  <input type="date" value={reportDate} onChange={(event) => setReportDate(event.target.value)}
                    aria-label="تاريخ جلسة التقرير" className="min-h-10 rounded-lg border px-3 text-xs" />
                  <button type="button" className={button} disabled={busy || !testUserId.trim() || !reportDate}
                    onClick={() => void postAction({ action: "test_report", user_id: testUserId, date: reportDate })}>إرسال تقرير تجريبي</button>
                </div>
              </div>
              <div className="space-y-2 rounded-2xl border-2 border-black p-4 dark:border-white">
                <h2 className="font-black">بث إشعار تحديث التطبيق</h2>
                <div className="flex flex-wrap items-center gap-2">
                  <input value={version} onChange={(event) => setVersion(event.target.value)} dir="ltr"
                    className="min-h-10 w-28 rounded-lg border px-3 text-xs" />
                  <button type="button" className={button} disabled={busy}
                    onClick={() => {
                      if (!confirmBroadcast) { setConfirmBroadcast(true); return; }
                      setConfirmBroadcast(false);
                      void postAction({ action: "broadcast_update", version });
                    }}>{confirmBroadcast ? "تأكيد الإرسال للكل" : "إرسال تحديث"}</button>
                  <button type="button" className={button} disabled={busy}
                    onClick={() => {
                      if (!confirmBroadcast) { setConfirmBroadcast(true); return; }
                      setConfirmBroadcast(false);
                      void postAction({ action: "broadcast_update", version, force: true });
                    }}>{confirmBroadcast ? "تأكيد إعادة الإرسال" : "إعادة الإرسال (قسري)"}</button>
                </div>
              </div>
            </section>

            <section className="rounded-2xl border-2 border-black p-4 dark:border-white">
              <h2 className="font-black">آخر الأجهزة</h2>
              <div className="mt-2 overflow-x-auto">
                <table className="w-full text-right text-xs">
                  <thead className="opacity-70">
                    <tr><th className="p-2">User ID</th><th className="p-2">Device</th><th className="p-2">آخر ظهور</th><th className="p-2">الحالة</th></tr>
                  </thead>
                  <tbody>
                    {data.devices.map((device) => (
                      <tr key={device.id} className="border-t border-black/20 dark:border-white/20">
                        <td className="p-2 font-mono" dir="ltr">{device.user_id}</td>
                        <td className="p-2 font-mono" dir="ltr">{device.id.slice(0, 8)}</td>
                        <td className="p-2">{fmt(device.seen_at)}</td>
                        <td className="p-2">{device.active ? "نشط" : "قديم"}</td>
                      </tr>
                    ))}
                    {data.devices.length === 0 && <tr><td colSpan={4} className="p-4 text-center opacity-70">مفيش أجهزة مسجلة.</td></tr>}
                  </tbody>
                </table>
              </div>
            </section>

            <section className="rounded-2xl border-2 border-black p-4 dark:border-white">
              <h2 className="font-black">آخر عمليات الإرسال</h2>
              <div className="mt-2 overflow-x-auto">
                <table className="w-full text-right text-xs">
                  <thead className="opacity-70">
                    <tr><th className="p-2">الوقت</th><th className="p-2">النوع</th><th className="p-2">الحالة</th><th className="p-2">مقبول / فشل</th><th className="p-2">الأخطاء</th><th className="p-2">المصدر</th></tr>
                  </thead>
                  <tbody>
                    {data.events.map((event) => (
                      <tr key={event.event_key} className="border-t border-black/20 dark:border-white/20">
                        <td className="p-2 whitespace-nowrap">{fmt(event.finished_at)}</td>
                        <td className="p-2">{event.kind}{event.subkind ? ` / ${event.subkind}` : ""}</td>
                        <td className="p-2">{event.status}</td>
                        <td className="p-2 font-mono" dir="ltr">{event.accepted} / {event.failed}</td>
                        <td className="p-2 font-mono" dir="ltr">
                          {Array.from(new Set((event.results || []).map((item) => item.error_code).filter(Boolean))).join(", ") || "—"}
                        </td>
                        <td className="p-2">{event.source || "—"}</td>
                      </tr>
                    ))}
                    {data.events.length === 0 && <tr><td colSpan={6} className="p-4 text-center opacity-70">مفيش عمليات إرسال مسجلة.</td></tr>}
                  </tbody>
                </table>
              </div>
            </section>
          </>
        )}
      </div>
    </main>
  );
}
