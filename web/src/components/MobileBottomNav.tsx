"use client";

import Link, { useLinkStatus } from "next/link";
import { usePathname } from "next/navigation";
import { NavigationTabSync, useNavigationTab } from "@/components/NavigationTabSync";
import { BarChart3, Globe, Home, Menu, UserRound } from "lucide-react";
import { useLanguage } from "@/contexts/LanguageContext";
import { usesMobileBottomNav } from "@/lib/mobile-navigation";
import NotificationBell from "@/components/NotificationBell";

// Five slots: home first, account (portfolio lives inside it),
// opportunities, market, and More at the far left in RTL.
const items = [
    { href: "/", ar: "الرئيسية", en: "Home", icon: Home },
    { href: "/profile#account", ar: "حسابي", en: "Account", icon: UserRound },
    { href: "/scanner/backtests?tab=bots", ar: "الفرص", en: "Opportunities", icon: BarChart3 },
    { href: "/scanner/market", ar: "السوق", en: "Market", icon: Globe },
    { href: null, ar: "المزيد", en: "More", icon: Menu },
];

function NavigationProgress() {
    const { pending } = useLinkStatus();
    return pending ? <span aria-hidden="true" className="absolute inset-x-2 top-0 h-0.5 rounded-full bg-amber-500 motion-safe:animate-pulse" /> : null;
}

export default function MobileBottomNav() {
    const pathname = usePathname();
    const [tab, setTab, tabReady] = useNavigationTab(pathname);
    const { language } = useLanguage();
    const ar = language === "ar";
    if (!usesMobileBottomNav(pathname)) {
        return null;
    }

    return (
        <>
        <NavigationTabSync onTab={setTab} />
        {/* Floating notifications button, top-left of the phone app */}
        <NotificationBell floating />
        <nav className="mobile-bottom-nav fixed inset-x-0 bottom-0 z-[90] border-t border-zinc-200 bg-white dark:border-zinc-800 dark:bg-zinc-950 md:hidden"
            aria-label={ar ? "التنقّل الرئيسي" : "Main navigation"} dir={ar ? "rtl" : "ltr"}>
            <div className="mx-auto grid max-w-lg grid-cols-5 gap-0.5 px-1 py-1">
                {items.map(({ href, ar: labelAr, en, icon: Icon }) => {
                    if (!href) {
                        return (
                            <button key="more" id="mobile-site-menu-trigger" type="button" aria-haspopup="dialog" aria-controls="mobile-site-menu"
                                onClick={() => window.dispatchEvent(new Event("open-site-menu"))}
                                className="relative flex min-h-[48px] min-w-0 flex-col items-center justify-center gap-1 rounded-xl px-0.5 text-center text-[10px] font-bold leading-tight text-zinc-600 hover:bg-zinc-100 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-[-2px] dark:text-zinc-300 dark:hover:bg-zinc-800">
                                <Icon className="h-[19px] w-[19px]" aria-hidden="true" />
                                <span>{ar ? labelAr : en}</span>
                            </button>
                        );
                    }
                    const route = href.split(/[?#]/)[0];
                    const selected = route === "/scanner/backtests"
                        ? pathname === route && tabReady && tab !== "similarity" && tab !== "backtests"
                        : pathname === route;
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