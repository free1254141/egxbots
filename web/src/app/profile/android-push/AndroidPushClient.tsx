"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useAuth } from "@/contexts/AuthContext";
import { useLanguage } from "@/contexts/LanguageContext";

const API = "/api/android-push";
const WORKER = "/artoro-push-sw.js";

function applicationServerKey(key: string) {
    const encoded = key.replace(/-/g, "+").replace(/_/g, "/");
    return Uint8Array.from(atob(encoded + "=".repeat((4 - encoded.length % 4) % 4)), (char) => char.charCodeAt(0));
}

async function getWorker() {
    const existing = await navigator.serviceWorker.getRegistration("/");
    const absoluteWorker = new URL(WORKER, location.origin).href;
    if (existing && [existing.active, existing.waiting, existing.installing]
        .some((worker) => worker && worker.scriptURL !== absoluteWorker)) {
        throw new Error("worker_conflict");
    }
    const registration = existing ?? await navigator.serviceWorker.register(WORKER, { updateViaCache: "none" });
    if (registration.active?.state === "activated") return registration;
    const worker = registration.installing ?? registration.waiting ?? registration.active;
    if (!worker) throw new Error("worker_conflict");
    await new Promise<void>((resolve, reject) => {
        const finish = (error?: Error) => {
            window.clearTimeout(timer);
            worker.removeEventListener("statechange", handle);
            if (error) reject(error); else resolve();
        };
        const handle = () => {
            if (worker.state === "activated") finish();
            if (worker.state === "redundant") finish(new Error("worker_conflict"));
        };
        const timer = window.setTimeout(() => finish(new Error("worker_conflict")), 8000);
        worker.addEventListener("statechange", handle);
        handle();
    });
    return registration;
}

async function post(body: object) {
    const response = await fetch(API, {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "not_ready");
    return data;
}

type Status = "loading" | "signed_out" | "ready" | "unavailable" | "error";

export default function AndroidPushClient() {
    const { user, loading: authLoading } = useAuth();
    const { language } = useLanguage();
    const ar = language === "ar";
    const [status, setStatus] = useState<Status>("loading");
    const [publicKey, setPublicKey] = useState("");
    const [enrolled, setEnrolled] = useState(false);
    const [android, setAndroid] = useState(false);
    const [canEnroll, setCanEnroll] = useState(false);
    const [busy, setBusy] = useState(false);
    const [notice, setNotice] = useState("");

    useEffect(() => {
        const androidDevice = /Android/i.test(navigator.userAgent);
        setAndroid(androidDevice);
        setCanEnroll(androidDevice && window.isSecureContext &&
            "Notification" in window && "serviceWorker" in navigator && "PushManager" in window);
    }, []);

    useEffect(() => {
        const controller = new AbortController();
        setPublicKey("");
        setEnrolled(false);
        setNotice("");
        if (authLoading) { setStatus("loading"); return; }
        if (!user?.id) { setStatus("signed_out"); return; }
        setStatus("loading");
        void fetch(API, { cache: "no-store", signal: controller.signal }).then(async (res) => {
            if (res.status === 404) { if (!controller.signal.aborted) setStatus("unavailable"); return; }
            if (!res.ok) throw new Error("not_ready");
            const data = await res.json();
            if (controller.signal.aborted) return;
            setPublicKey(data.publicKey);
            setEnrolled(data.enrolled);
            setStatus("ready");
        }).catch(() => { if (!controller.signal.aborted) setStatus("error"); });
        return () => controller.abort();
    }, [authLoading, user?.id]);

    async function operate(action: "enroll" | "disable" | "test" | "local") {
        if (busy || status !== "ready") return;
        setBusy(true);
        setNotice("");
        try {
            if (action === "enroll" || action === "local") {
                // Must be called directly from the click, before awaiting worker setup.
                const permission = Notification.permission === "granted"
                    ? "granted" : await Notification.requestPermission();
                if (permission !== "granted") throw new Error("permission");
                const worker = await getWorker();
                if (action === "local") {
                    // Test Android/browser display without invoking the sender,
                    // altering the registration or contacting the push provider.
                    await worker.showNotification("ARTORO", {
                        body: ar ? "اختبار عرض الإشعار من الموبايل ده." : "Local display test from this phone.",
                        icon: "/icon-192.png",
                        tag: "artoro-android-local-test",
                        lang: ar ? "ar" : "en",
                        dir: ar ? "rtl" : "ltr",
                    });
                    setNotice(ar
                        ? "الموبايل قبل طلب العرض المحلي. لو ظهر في شريط الإشعارات، يبقى عرض الإشعار شغّال. الاختبار ده ما بيختبرش الإرسال من السيرفر."
                        : "The phone accepted a local display request. If it appears in the notification tray, display works. This doesn't test server delivery.");
                    return;
                }
                const key = applicationServerKey(publicKey);
                let subscription = await worker.pushManager.getSubscription();
                if (subscription) {
                    const previous = subscription.options.applicationServerKey;
                    if (!previous || key.toString() !== new Uint8Array(previous).toString()) {
                        await subscription.unsubscribe();
                        subscription = null;
                    }
                }
                subscription ??= await worker.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
                await post({ action, subscription: subscription.toJSON() });
                setEnrolled(true);
                setNotice(ar ? "اتسجل الموبايل. اقفل التطبيق وابعت الاختبار من متصفح تاني بنفس الحساب." : "Phone enrolled. Close the app, then send the test from another browser signed into the same account.");
            } else if (action === "disable") {
                const worker = await navigator.serviceWorker.getRegistration("/");
                const subscription = worker?.active?.scriptURL === new URL(WORKER, location.origin).href
                    ? await worker.pushManager.getSubscription() : null;
                if (!subscription) throw new Error("reenroll");
                await post({ action, endpoint: subscription.endpoint });
                await subscription.unsubscribe();
                setEnrolled(false);
                setNotice(ar ? "تم إلغاء الاشتراك على الموبايل ده." : "This phone has been unenrolled.");
            } else {
                await post({ action });
                setNotice(ar ? "مزود الإشعارات قبل الرسالة. اتأكد إنها ظهرت في شريط إشعارات الموبايل." : "The push provider accepted the test. Check the phone’s notification tray to confirm delivery.");
            }
        } catch (error) {
            const code = error instanceof Error ? error.message : "";
            if (code === "reenroll") setEnrolled(false);
            const messages: Record<string, [string, string]> = {
                permission: ["اسمح بالإشعارات من إعدادات أندرويد وChrome وحاول تاني.", "Allow notifications in Android and Chrome settings, then try again."],
                no_device_or_cooldown: ["سجّل الموبايل الأول، أو استنى دقيقة بين كل اختبار والتاني.", "Enroll the phone first, or wait a minute between tests."],
                reenroll: ["سجّل الموبايل مرة تانية من جوه APK.", "Enroll the phone again from inside the APK."],
                unsupported_subscription: ["افتح APK باستخدام Chrome على أندرويد.", "Open the APK using Chrome on Android."],
            };
            const message = messages[code] || ["الخطوة ما كملتش. جرّب تاني من نفس الحساب.", "That step didn’t complete. Try again from the same account."];
            setNotice(message[ar ? 0 : 1]);
        } finally {
            setBusy(false);
        }
    }

    const buttonClass = "min-h-11 rounded-xl border border-zinc-500 px-4 py-2 text-sm font-semibold disabled:opacity-50";
    return (
        <section dir={ar ? "rtl" : "ltr"} className="mx-auto my-8 max-w-lg space-y-4 rounded-2xl border border-zinc-500 p-5">
            <h1 className="text-xl font-bold">{ar ? "اختبار إشعارات أندرويد" : "Android push test"}</h1>
            {status === "loading" && <p>{ar ? "جارٍ التحميل…" : "Loading…"}</p>}
            {status === "signed_out" && <div className="space-y-3">
                <p>{ar ? "سجّل الدخول بحساب الاختبار، وبعدها افتح نفس رابط الاختبار تاني." : "Sign in with the test account, then reopen this test link."}</p>
                <Link href="/login" prefetch={false} className={`inline-flex items-center ${buttonClass}`}>{ar ? "تسجيل الدخول" : "Sign in"}</Link>
            </div>}
            {status === "unavailable" && <p>{ar ? "الاختبار مش متاح للحساب اللي فاتح دلوقتي. اتأكد إنك على حساب الاختبار." : "This account cannot use the test. Check you are signed into the test account."}</p>}
            {status === "error" && <p>{ar ? "الاختبار مش متاح دلوقتي." : "The test is not ready yet."}</p>}
            {status === "ready" && <>
                <p className="text-sm">{ar ? "سجّل الموبايل من الـAPK. التسجيل بيستبدل أي موبايل سبق تسجيله للاختبار." : "Enroll from the APK. Enrolling replaces the previously enrolled test phone."}</p>
                {android && !canEnroll && <p className="text-sm">{ar ? "المتصفح الحالي مش بيدعم تسجيل الإشعارات. افتح التطبيق أو جرّب Chrome على نفس الموبايل." : "This browser cannot enroll for push. Use the app or Chrome on this Android phone."}</p>}
                <div className="flex flex-wrap gap-2">
                    {canEnroll && <button type="button" className={buttonClass} disabled={busy} onClick={() => void operate("enroll")}>{ar ? "تسجيل الموبايل ده" : "Enroll this phone"}</button>}
                    {canEnroll && <button type="button" className={buttonClass} disabled={busy} onClick={() => void operate("local")}>{ar ? "اختبار عرض الإشعار على الموبايل ده" : "Test notification display on this phone"}</button>}
                    {canEnroll && enrolled && <button type="button" className={buttonClass} disabled={busy} onClick={() => void operate("disable")}>{ar ? "إلغاء التسجيل" : "Unenroll"}</button>}
                    <button type="button" className={buttonClass} disabled={busy || !enrolled} onClick={() => void operate("test")}>{ar ? "إرسال إشعار تجريبي" : "Send test notification"}</button>
                </div>
                {notice && <p role="status" className="text-sm">{notice}</p>}
            </>}
        </section>
    );
}
