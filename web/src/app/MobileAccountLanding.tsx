"use client";

import { type ReactNode, useEffect, useSyncExternalStore } from "react";
import { useRouter } from "next/navigation";
import { useAuth } from "@/contexts/AuthContext";
import { useLanguage } from "@/contexts/LanguageContext";
import { isArtoroAndroid } from "@/lib/artoro-auto-update";
import { readMobileHomeHint, writeMobileHomeHint } from "@/lib/mobile-home-hint";
import MobileHome from "./MobileHome";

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
 * Signed-in mobile users land on the mobile home (portfolio + today's
 * opportunities); signed-out Android launches go to login first.
 *
 * No landing flash: a non-sensitive local hint remembers this device was
 * signed in, so while auth restores we render the phone home immediately
 * (account numbers stay gated on the verified user inside MobileHome).
 * The layout's pre-paint script uses the same hint to hide the landing
 * in the server HTML before hydration. */
export default function MobileAccountLanding({ children }: { children: ReactNode }) {
    const router = useRouter();
    const { user, loading } = useAuth();
    const { language } = useLanguage();
    const mobile = useSyncExternalStore(subscribe, mobileSnapshot, () => false);
    const android = useSyncExternalStore(subscribeStatic, androidSnapshot, () => false);
    const hinted = useSyncExternalStore(subscribeStatic, readMobileHomeHint, () => false);
    const phone = mobile || android;
    const showMobileHome = phone && (Boolean(user) || (loading && hinted));
    const redirectToLogin = android && !user && !loading;

    useEffect(() => {
        if (!loading) writeMobileHomeHint(Boolean(user));
    }, [loading, user]);

    useEffect(() => {
        if (redirectToLogin) router.replace(LOGIN);
    }, [redirectToLogin, router]);

    // Once React decides, the pre-paint hint class has done its job.
    useEffect(() => {
        document.documentElement.classList.remove("artoro-mobile-home-hint");
    }, []);

    if (showMobileHome) return <MobileHome />;
    if (redirectToLogin || (phone && loading)) {
        return <div role="status" className="grid min-h-[50dvh] place-items-center text-sm text-zinc-500">
            {language === "ar" ? "جارٍ فتح حسابك…" : "Opening your account…"}
        </div>;
    }
    return (
        <>
            {/* Shown only by the pre-paint hint class (returning signed-in
                phone, before hydration); hidden otherwise. */}
            <div data-mobile-home-skeleton aria-hidden="true" className="mx-auto w-full max-w-lg px-4 pt-5">
                <div className="h-44 animate-pulse rounded-3xl bg-zinc-200/70 dark:bg-zinc-800/70" />
                <div className="mt-8 space-y-3">
                    <div className="h-16 animate-pulse rounded-2xl bg-zinc-200/70 dark:bg-zinc-800/70" />
                    <div className="h-16 animate-pulse rounded-2xl bg-zinc-200/70 dark:bg-zinc-800/70" />
                </div>
            </div>
            <div data-mobile-landing>{children}</div>
        </>
    );
}
