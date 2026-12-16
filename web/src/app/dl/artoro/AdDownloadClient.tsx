"use client";

import { ANDROID_APK_URL } from "@/lib/android-download";
import { trackApkDownload } from "@/lib/apk-download-track";

const FEATURES = [
  "توصيات وتنبيهات فورية",
  "تقارير السوق اليومية والأسبوعية",
  "متابعة المحفظة والأتمتة الشخصية",
  "إشعارات على موبايلك حتى والتطبيق مقفول",
];

export default function AdDownloadClient({ source }: { source: string }) {
  return (
    <section dir="rtl" className="mx-auto my-8 max-w-xl space-y-5 rounded-3xl border-4 border-black bg-white p-6 text-black shadow-[6px_6px_0px_0px_#000] dark:border-white dark:bg-zinc-950 dark:text-white dark:shadow-[6px_6px_0px_0px_#fff]">
      <div className="flex items-center gap-3">
        <img src="/icon-192.png" alt="ARTORO" width={64} height={64} className="h-16 w-16 rounded-2xl border-2 border-black dark:border-white" />
        <div>
          <h1 className="text-2xl font-black leading-tight">تطبيق ARTORO للأندرويد</h1>
          <p className="text-xs font-bold text-zinc-600 dark:text-zinc-400">البورصة المصرية بالذكاء الاصطناعي</p>
        </div>
      </div>

      <p className="text-sm leading-7 text-zinc-700 dark:text-zinc-300">
        كل أخبار وتحليلات البورصة المصرية في تطبيق واحد:
      </p>
      <ul className="space-y-2 text-sm font-semibold leading-6">
        {FEATURES.map((item) => (
          <li key={item} className="flex items-center gap-2">
            <span className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-emerald-500 text-xs font-black text-black">✓</span>
            <span>{item}</span>
          </li>
        ))}
      </ul>

      <a
        href={ANDROID_APK_URL}
        download="artoro.apk"
        onClick={() => trackApkDownload(source)}
        className="flex min-h-14 w-full items-center justify-center gap-2 rounded-2xl border-4 border-black bg-emerald-400 px-5 text-center text-base font-black text-black shadow-[4px_4px_0px_0px_#000] transition-transform active:translate-x-[2px] active:translate-y-[2px] active:shadow-none"
      >
        ⬇️ حمّل التطبيق مجانًا (APK - 7.7MB)
      </a>

      <div className="rounded-2xl border border-zinc-300 bg-zinc-50 p-4 text-xs leading-6 text-zinc-700 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-300">
        <p className="font-black text-zinc-900 dark:text-white">خطوات التشغيل:</p>
        <p>1. نزّل ملف الـAPK وافتحه وثبّته على الموبايل.</p>
        <p>2. سجّل الدخول بحسابك في ARTORO.</p>
        <p>3. وافق على الإشعارات — وهتوصلك التوصيات والتقارير والتنبيهات على موبايلك.</p>
      </div>

      <p className="text-center text-[11px] font-bold text-zinc-500 dark:text-zinc-500">
        الإصدار 1.0.2 • Android 7.0 وأحدث • <a href="/" className="underline">egxbots.com</a>
      </p>
    </section>
  );
}
