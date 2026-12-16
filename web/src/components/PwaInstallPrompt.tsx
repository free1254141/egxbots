"use client";

import { useEffect, useRef, useState } from "react";
import { usePathname } from "next/navigation";
import { Download, X } from "lucide-react";
import { useLanguage } from "@/contexts/LanguageContext";
import { ANDROID_APK_URL } from "@/lib/android-download";
import { trackApkDownload } from "@/lib/apk-download-track";
import { useDialogFocus } from "@/lib/use-dialog-focus";

const DISMISSED_KEY = "artoro_pwa_dismissed";

export default function PwaInstallPrompt() {
  const pathname = usePathname();
  const { language } = useLanguage();
  const ar = language === "ar";
  const [mode, setMode] = useState<"install" | "update" | null>(null);
  const [open, setOpen] = useState(false);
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

  return (
    <div dir={ar ? "rtl" : "ltr"} className="neobrutal-layout">
      <div className="artoro-install-launcher fixed start-3 z-40 flex items-center gap-1 md:bottom-6">
        <button type="button" aria-haspopup="dialog" onClick={() => setOpen(true)}
          className="onboarding-badge flex min-h-11 items-center gap-2 px-3 text-xs font-black">
          <Download size={16} aria-hidden="true" />
          {updating ? (ar ? "تحديث ARTORO" : "Update ARTORO") : (ar ? "تثبيت ARTORO" : "Install ARTORO")}
        </button>
        <button type="button" onClick={dismiss} aria-label={ar ? "إخفاء اقتراح التثبيت" : "Dismiss install suggestion"}
          className="onboarding-choice grid h-11 w-11 place-items-center">
          <X size={16} aria-hidden="true" />
        </button>
      </div>

      {open && (
        <div className="artoro-install-overlay fixed inset-0 z-[10020] flex overflow-y-auto overscroll-contain bg-black/60"
          onClick={(event) => { if (event.target === event.currentTarget) setOpen(false); }}>
          <div ref={dialog} role="dialog" aria-modal="true" aria-labelledby="artoro-install-title" tabIndex={-1}
            className="onboarding-choice m-auto grid w-full max-w-sm gap-3 p-4">
            <h2 id="artoro-install-title" className="text-base font-black">{updating ? (ar ? "تحديث تطبيق ARTORO" : "Update ARTORO") : (ar ? "تثبيت ARTORO على أندرويد" : "Install ARTORO on Android")}</h2>
            <a href={ANDROID_APK_URL} download="artoro.apk" onClick={() => trackApkDownload(updating ? "pwa_update" : "pwa_install")} target={updating ? "_blank" : undefined} rel={updating ? "noopener noreferrer" : undefined}
              className="onboarding-badge flex min-h-11 items-center justify-center gap-2 px-3 text-sm font-black">
              <Download size={17} aria-hidden="true" />
              {ar ? "تحميل APK" : "Download APK"}
            </a>
            <p className="text-xs leading-5">{updating
              ? (ar ? "بعد التحميل، احذف النسخة القديمة قبل تثبيت النسخة الجديدة." : "After downloading, uninstall the old version before installing the new one.")
              : (ar ? "بعد اكتمال التحميل، افتح الملف من التنزيلات لإكمال التثبيت." : "After downloading, open the file from Downloads to install it.")}</p>
            <button type="button" onClick={() => setOpen(false)} className="onboarding-choice min-h-11 px-3 text-sm font-bold">
              {ar ? "إغلاق" : "Close"}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
