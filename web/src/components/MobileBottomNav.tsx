"use client";

import Link, { useLinkStatus } from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { BarChart3, Home, UserRound, Menu, Wallet, Globe, Bell } from "lucide-react";
import { useLanguage } from "@/contexts/LanguageContext";
import { useAuth } from "@/contexts/AuthContext";
import { usesMobileBottomNav } from "@/lib/mobile-navigation";

const items = [
    { href: "/", ar: "الرئيسية", en: "Home", icon: Home },
    { href: "/profile#portfolio", ar: "محفظتي", en: "My Portfolio", icon: Wallet },
    { href: "/scanner/backtests?tab=bots", ar: "الفرص", en: "Opportunities", icon: BarChart3 },
    { href: "/scanner/market", ar: "السوق", en: "Market", icon: Globe },
    { href: "/profile#account", ar: "حسابي", en: "Account", icon: UserRound },
];

function NavigationProgress() {
    const { pending } = useLinkStatus();
    return pending ? <span aria-hidden="true" className="absolute inset-x-2 top-0 h-0.5 rounded-full bg-amber-500 motion-safe:animate-pulse" /> : null;
}

export default function MobileBottomNav() {
    const pathname = usePathname();
    const tab = useSearchParams()?.get("tab");
    const [profileTab, setProfileTab] = useState("portfolio");
    const [unread, setUnread] = useState(0);
    const { user } = useAuth();
    useEffect(() => {
        if (!user?.id) { setUnread(0); return; }
        let mounted = true;
        const refresh = () => {
            if (document.visibilityState !== "visible") return;
            fetch("/api/notifications/inbox?count=1", { credentials: "same-origin", cache: "no-store" })
                .then((response) => response.ok ? response.json() : null)
                .then((data) => { if (mounted && data) setUnread(Number(data.unread) || 0); })
                .catch(() => {});
        };
        const onCount = (event: Event) => setUnread(Number((event as CustomEvent<number>).detail) || 0);
        refresh();
        window.addEventListener("focus", refresh);
        window.addEventListener("artoro-inbox-count", onCount);
        document.addEventListener("visibilitychange", refresh);
        return () => {
            mounted = false;
            window.removeEventListener("focus", refresh);
            window.removeEventListener("artoro-inbox-count", onCount);
            document.removeEventListener("visibilitychange", refresh);
        };
    }, [user?.id]);

    useEffect(() => {
        const sync = (event?: Event) => setProfileTab(
            event instanceof CustomEvent ? event.detail : window.location.hash.slice(1) || "portfolio"
        );
        sync();
        window.addEventListener("hashchange", sync);
        window.addEventListener("profile-tab", sync);
        return () => {
            window.removeEventListener("hashchange", sync);
            window.removeEventListener("profile-tab", sync);
        };
    }, [pathname]);
    const { language } = useLanguage();
    const ar = language === "ar";
    if (!usesMobileBottomNav(pathname)) {
        return null;
    }

    return (
        <nav className="mobile-bottom-nav fixed inset-x-0 bottom-0 z-[90] border-t border-zinc-200 bg-white dark:border-zinc-800 dark:bg-zinc-950 md:hidden"
            aria-label={ar ? "التنقّل الرئيسي" : "Main navigation"} dir={ar ? "rtl" : "ltr"}>
            <div className="mx-auto grid max-w-lg grid-cols-6 gap-0.5 px-1 py-1">
                {items.map(({ href, ar: labelAr, en, icon: Icon }) => {
                    const route = href.split("?")[0];
                    const portfolio = ["portfolio", "my-portfolio"].includes(profileTab);
                    const selected = href.includes("#") ? pathname === "/profile" && portfolio === href.endsWith("#portfolio") :
                        route === "/scanner/backtests" ? pathname === route && tab !== "similarity" && tab !== "backtests" :
                        pathname === route;
                    return (
                        <Link key={href} href={href} aria-current={selected ? "page" : undefined} prefetch={!selected && (route === "/" || route === "/chat") ? null : false}
                            onClick={(event) => {
                                window.dispatchEvent(new Event("close-site-menu"));
                                if (pathname !== "/profile" || !href.includes("#")) return;
                                event.preventDefault();
                                const hash = href.slice(href.indexOf("#"));
                                if (location.hash !== hash) location.hash = hash;
                                else window.dispatchEvent(new HashChangeEvent("hashchange"));
                            }}
                            className={`relative flex min-h-[48px] min-w-0 flex-col items-center justify-center gap-1 rounded-xl px-0.5 text-center text-[10px] font-bold leading-tight focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-[-2px] ${selected ? "bg-amber-100 text-amber-950 dark:bg-amber-500/20 dark:text-amber-300" : "text-zinc-600 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-800"}`}>
                            <span className="relative">
                                <Icon className="h-[19px] w-[19px]" aria-hidden="true" />
                                {route === "/profile/android-push" && unread > 0 && <span className="absolute -end-3 -top-2 min-w-4 rounded-full bg-rose-500 px-0.5 text-[9px] leading-4 text-white" aria-label={ar ? unread + " إشعارات غير مقروءة" : unread + " unread notifications"}>{unread > 9 ? "9+" : unread}</span>}
                            </span>
                            <span>{ar ? labelAr : en}</span>
                            <NavigationProgress />
                        </Link>
                    );
                })}
                <button id="mobile-site-menu-trigger" type="button" aria-haspopup="dialog" aria-controls="mobile-site-menu"
                    onClick={() => window.dispatchEvent(new Event("open-site-menu"))}
                    aria-label={ar ? `المزيد${unread ? `، ${unread} إشعارات غير مقروءة` : ""}` : `More${unread ? `, ${unread} unread notifications` : ""}`}
                    className="relative flex min-h-[48px] flex-col items-center justify-center gap-1 rounded-xl text-[10px] font-bold text-zinc-600 dark:text-zinc-300">
                    <span className="relative">
                        <Menu className="h-[19px] w-[19px]" aria-hidden />
                        {unread > 0 && <span className="absolute -end-3 -top-2 min-w-4 rounded-full bg-rose-500 px-0.5 text-[9px] leading-4 text-white" aria-hidden="true">{unread > 9 ? "9+" : unread}</span>}
                    </span>
                    {ar ? "المزيد" : "More"}
                </button>
            </div>
        </nav>
    );
}
