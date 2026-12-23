"use client";

import { type ReactNode, useEffect, useSyncExternalStore } from "react";
import { useRouter } from "next/navigation";
import { useAuth } from "@/contexts/AuthContext";
import { useLanguage } from "@/contexts/LanguageContext";
import { isArtoroAndroid } from "@/lib/artoro-auto-update";

const MOBILE_QUERY = "(max-width: 767px)";
const ACCOUNT = "/profile#account";
const LOGIN = "/login?redirect=" + encodeURIComponent(ACCOUNT);

function subscribe(callback: () => void) {
    const mq = window.matchMedia(MOBILE_QUERY);
    mq.addEventListener("change", callback);
    return () => mq.removeEventListener("change", callback);
}

const subscribeStatic = () => () => {};

function mobileSnapshot() {
    return window.matchMedia(MOBILE_QUERY).matches;
}

function androidSnapshot() {
    let remembered = false;
    try {
        remembered = sessionStorage.getItem("artoro:android-shell") === "1";
    } catch { /* URL and referrer still identify the app. */ }
    return isArtoroAndroid(location.href, document.referrer, navigator.userAgent, remembered);
}

/** Keep the public marketing route static for crawlers and desktop browsers.
 * Signed-in mobile users and Android app launches land at Account instead. */
export default function MobileAccountLanding({ children }: { children: ReactNode }) {
    const router = useRouter();
    const { user, loading } = useAuth();
    const { language } = useLanguage();
    const mobile = useSyncExternalStore(subscribe, mobileSnapshot, () => false);
    const android = useSyncExternalStore(subscribeStatic, androidSnapshot, () => false);
    const redirect = android || (mobile && Boolean(user));
    useEffect(() => {
        if (redirect && !loading) router.replace(user ? ACCOUNT : LOGIN);
    }, [redirect, loading, user, router]);

    if (redirect) {
        return <div role="status" className="grid min-h-[50dvh] place-items-center text-sm text-zinc-500">
            {language === "ar" ? "جارٍ فتح حسابك…" : "Opening your account…"}
        </div>;
    }
    return <>{children}</>;
}
