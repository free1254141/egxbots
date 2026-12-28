"use client";

import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { usePathname } from "next/navigation";
import { BellRing, CheckCircle2, Download, Link2, Smartphone, X } from "lucide-react";
import { useLanguage } from "@/contexts/LanguageContext";
import { ANDROID_APK_URL } from "@/lib/android-download";
import { trackApkDownload } from "@/lib/apk-download-track";
import { useDialogFocus } from "@/lib/use-dialog-focus";
import { usePricingUtilitySlot } from "@/lib/use-pricing-utility-slot";

const DISMISSED_KEY = "artoro_pwa_dismissed";

export default function PwaInstallPrompt() {
  const pathname = usePathname();
  const { language } = useLanguage();
  const ar = language === "ar";
  const [mode, setMode] = useState<"install" | "update" | null>(null);
  const [open, setOpen] = useState(false);
  const { pricingRoute, pricingUtilitySlot } = usePricingUtilitySlot(pathname);
  const dialog = useRef<HTMLDivElement>(null);
  const isChat = /^\/chat(\/|$)/.test(pathname ?? "");
  const updating = mode === "update";
  const hidden = !mode || (updating ? !isChat : isChat
    || /^\/(admin|login|signup|forgot-password|update-password)(\/|$)/.test(pathname ?? ""));

  useEffect(() => {
    const standalone = window.matchMedia("(display-mode: standalone)").matches;
    const fromApp = document.referrer.startsWith("android-app://")
      || new URLSearchParams(window.location.search).get("source") === "twa";
    if (fromApp) {
      if (!standalone) setMode("update");
      return;
    }
    if (standalone || window.matchMedia("(display-mode: fullscreen)").matches
      || !/Android/i.test(navigator.userAgent)) return;

    let dismissed = false;
    try {
      const timestamp = Number(localStorage.getItem(DISMISSED_KEY));
      dismissed = Date.now() - timestamp < 7 * 24 * 60 * 60 * 1000;
    } catch {
      // Downloads still work when browser storage is unavailable.
    }
    if (!dismissed) setMode("install");
  }, []);

  useEffect(() => { setOpen(false); }, [pathname]);
  useDialogFocus(dialog, open && !hidden, () => setOpen(false));

  if (hidden) return null;

  function dismiss() {
    setOpen(false);
    setMode(null);
    try { localStorage.setItem(DISMISSED_KEY, String(Date.now())); } catch {}
  }

  const launcher = (
      <div dir={ar ? "rtl" : "ltr"} className={pricingRoute
        ? "pricing-inline-install"
        : "artoro-install-launcher fixed left-3 z-40 flex items-center gap-1 rounded-xl border border-zinc-200 bg-white p-1 shadow-sm dark:border-zinc-800 dark:bg-zinc-950"}>
        <button type="button" aria-haspopup="dialog" onClick={() => setOpen(true)}
          className={pricingRoute ? "pricing-utility-action" : "flex min-h-11 items-center gap-1.5 rounded-lg bg-amber-400 px-3 text-xs font-black text-zinc-950 hover:bg-amber-300"}>
          <Download size={pricingRoute ? 15 : 16} aria-hidden="true" />
          <span>{updating ? (ar ? "تحديث ARTORO" : "Update ARTORO") : (ar ? "تثبيت ARTORO" : "Install ARTORO")}</span>
        </button>
        <button type="button" onClick={dismiss} aria-label={ar ? "إخفاء اقتراح التثبيت" : "Dismiss install suggestion"}
          className={pricingRoute ? "pricing-utility-action pricing-utility-dismiss" : "grid h-11 w-11 place-items-center rounded-lg text-zinc-700 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-800"}>
          <X size={pricingRoute ? 14 : 16} aria-hidden="true" />
        </button>
      </div>
  );

  return (
    <div dir={ar ? "rtl" : "ltr"} className="neobrutal-layout">
      {pricingRoute ? pricingUtilitySlot && createPortal(launcher, pricingUtilitySlot) : launcher}

      {open && (
        <div className="artoro-install-overlay fixed inset-0 z-[10020] flex overflow-y-auto overscroll-contain bg-black/60"
          onClick={(event) => { if (event.target === event.currentTarget) setOpen(false); }}>
          <div ref={dialog} role="dialog" aria-modal="true" aria-labelledby="artoro-install-title" aria-describedby="artoro-install-description" tabIndex={-1}
            className="m-auto grid w-[calc(100vw-2rem)] max-w-md gap-5 rounded-[2rem] border border-zinc-200 bg-white p-6 text-zinc-900 shadow-2xl dark:border-zinc-800 dark:bg-zinc-950 dark:text-white sm:p-7">
            <div className="flex items-start gap-4">
              <div className="grid h-14 w-14 shrink-0 place-items-center rounded-2xl bg-amber-400 text-zinc-950 shadow-sm" aria-hidden="true">
                <Smartphone size={28} strokeWidth={2.25} />
              </div>
              <div className="min-w-0 flex-1">
                <p className="mb-1 text-xs font-black text-amber-600 dark:text-amber-400">
                  {ar ? "تطبيق أندرويد" : "Android app"}
                </p>
                <h2 id="artoro-install-title" className="text-lg font-black leading-7 sm:text-2xl">
                  {updating ? (ar ? "حدّث ARTORO وخلي الإشعارات توصلك" : "Update ARTORO and keep alerts coming") : (ar ? "ثبّت ARTORO وخلي السوق يوصلك" : "Install ARTORO and let the market reach you")}
                </h2>
              </div>
              <button type="button" onClick={() => setOpen(false)} aria-label={ar ? "إغلاق" : "Close"}
                className="grid h-10 w-10 shrink-0 place-items-center rounded-full text-zinc-500 transition hover:bg-zinc-100 hover:text-zinc-900 dark:text-zinc-400 dark:hover:bg-zinc-800 dark:hover:text-white">
                <X size={20} aria-hidden="true" />
              </button>
            </div>

            <p id="artoro-install-description" className="text-sm leading-7 text-zinc-600 dark:text-zinc-300">
              {updating
                ? (ar ? "النسخة الجديدة بتفعّل إشعارات الأسهم والإفصاحات على موبايلك، فتوصلك التنبيهات المهمة أول ما تحصل من غير ما تفضل فاتح الموقع." : "The new version enables stock and disclosure alerts on your phone, so important updates reach you as they happen without keeping the website open.")
                : (ar ? "مع تطبيق ARTORO هتوصلك إشعارات الأسهم والإفصاحات على موبايلك أول ما تحصل، من غير ما تفضل فاتح الموقع أو تدور على الجديد بنفسك." : "With the ARTORO app, stock and disclosure alerts reach your phone as they happen, without keeping the website open or checking for updates yourself.")}
            </p>

            <ul className="grid gap-3 text-sm font-bold leading-6">
              <li className="flex items-start gap-3 rounded-2xl bg-zinc-100 p-3.5 dark:bg-zinc-900">
                <BellRing className="mt-0.5 shrink-0 text-amber-600 dark:text-amber-400" size={20} aria-hidden="true" />
                <span>{ar ? "تنبيهات للأسهم والإفصاحات المهمة في وقتها" : "Timely alerts for important stocks and disclosures"}</span>
              </li>
              <li className="flex items-start gap-3 rounded-2xl bg-zinc-100 p-3.5 dark:bg-zinc-900">
                <Link2 className="mt-0.5 shrink-0 text-amber-600 dark:text-amber-400" size={20} aria-hidden="true" />
                <span>{ar ? "بعد التثبيت وتسجيل الدخول، ربط الإشعارات بيتم تلقائيًا" : "After installing and signing in, notifications link automatically"}</span>
              </li>
              <li className="flex items-start gap-3 rounded-2xl bg-zinc-100 p-3.5 dark:bg-zinc-900">
                <CheckCircle2 className="mt-0.5 shrink-0 text-amber-600 dark:text-amber-400" size={20} aria-hidden="true" />
                <span>{ar ? "من غير خطوات إضافية منك بعد فتح التطبيق" : "No extra setup steps after opening the app"}</span>
              </li>
            </ul>

            <div className="grid gap-3">
              <a href={ANDROID_APK_URL} download="artoro.apk" onClick={() => trackApkDownload(updating ? "pwa_update" : "pwa_install")} target={updating ? "_blank" : undefined} rel={updating ? "noopener noreferrer" : undefined}
                className="flex min-h-14 items-center justify-center gap-2 rounded-full bg-amber-400 px-5 text-base font-black text-zinc-950 shadow-sm transition hover:bg-amber-300 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400 focus-visible:ring-offset-2 dark:focus-visible:ring-offset-zinc-950">
                <Download size={20} aria-hidden="true" />
                {updating ? (ar ? "تحميل التحديث الآن" : "Download the update now") : (ar ? "تحميل تطبيق ARTORO الآن" : "Download the ARTORO app now")}
              </a>
              <button type="button" onClick={() => setOpen(false)} className="min-h-12 rounded-full border border-zinc-200 px-5 text-sm font-bold transition hover:bg-zinc-100 dark:border-zinc-800 dark:hover:bg-zinc-800">
                {ar ? "لاحقًا" : "Later"}
              </button>
            </div>

            <p className="text-center text-xs leading-5 text-zinc-500 dark:text-zinc-400">{updating
              ? (ar ? "بعد التحميل، افتح الملف وثبّت التحديث فوق النسخة الحالية." : "After downloading, open the file and install the update over the current version.")
              : (ar ? "بعد اكتمال التحميل، افتح الملف من التنزيلات لإكمال التثبيت." : "After downloading, open the file from Downloads to install it.")}</p>
          </div>
        </div>
      )}
    </div>
  );
}
