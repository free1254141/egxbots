"use client";

import Link, { useLinkStatus } from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { BarChart3, Briefcase, Globe, Home, Menu, UserRound } from "lucide-react";
import { useLanguage } from "@/contexts/LanguageContext";
import { usesMobileBottomNav } from "@/lib/mobile-navigation";

// Five destinations only, one job each. The full site menu (search,
// notifications, app download) opens from the floating button below,
// since the desktop header shell is hidden on phones.
const items = [
    { href: "/", ar: "الرئيسية", en: "Home", icon: Home },
    { href: "/scanner/backtests?tab=bots", ar: "الفرص", en: "Opportunities", icon: BarChart3 },
    { href: "/profile#portfolio", ar: "المحفظة", en: "Portfolio", icon: Briefcase },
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
    const { language } = useLanguage();
    const ar = language === "ar";
    if (!usesMobileBottomNav(pathname)) {
        return null;
    }

    return (
        <>
        <button id="mobile-site-menu-trigger" type="button" aria-haspopup="dialog" aria-controls="mobile-site-menu"
            onClick={() => window.dispatchEvent(new Event("open-site-menu"))}
            aria-label="Toggle menu"
            className="fixed left-3 top-[calc(env(safe-area-inset-top,0px)+0.75rem)] z-[95] grid h-11 w-11 place-items-center rounded-full border border-zinc-200 bg-white/95 text-zinc-700 shadow-md backdrop-blur dark:border-zinc-800 dark:bg-zinc-950/95 dark:text-zinc-200 md:hidden">
            <Menu className="h-5 w-5" aria-hidden="true" />
        </button>
        <nav className="mobile-bottom-nav fixed inset-x-0 bottom-0 z-[90] border-t border-zinc-200 bg-white dark:border-zinc-800 dark:bg-zinc-950 md:hidden"
            aria-label={ar ? "التنقّل الرئيسي" : "Main navigation"} dir={ar ? "rtl" : "ltr"}>
            <div className="mx-auto grid max-w-lg grid-cols-5 gap-0.5 px-1 py-1">
                {items.map(({ href, ar: labelAr, en, icon: Icon }) => {
                    const route = href.split(/[?#]/)[0];
                    const hash = href.includes("#") ? href.slice(href.indexOf("#")) : "";
                    const selected = route === "/scanner/backtests"
                        ? pathname === route && tab !== "similarity" && tab !== "backtests"
                        : pathname === route && (!hash || (typeof window !== "undefined" && window.location.hash === hash));
                    return (
                        <Link key={href} href={href} aria-current={selected ? "page" : undefined} prefetch={false}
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
                            </span>
                            <span>{ar ? labelAr : en}</span>
                            <NavigationProgress />
                        </Link>
                    );
                })}
            </div>
        </nav>
        </>
    );
}