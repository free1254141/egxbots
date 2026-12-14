"use client";

import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { Briefcase, BarChart3, Home, MessageCircle, UserRound, Menu } from "lucide-react";
import { useLanguage } from "@/contexts/LanguageContext";

const items = [
    { href: "/", ar: "الرئيسية", en: "Home", icon: Home },
    { href: "/chat", ar: "الشات", en: "Chat", icon: MessageCircle },
    { href: "/scanner/backtests?tab=bots", ar: "الصفقات", en: "Trades", icon: BarChart3 },
    { href: "/profile#portfolio", ar: "المحفظة", en: "Portfolio", icon: Briefcase },
    { href: "/profile#account", ar: "حسابي", en: "Account", icon: UserRound },
];

function within(pathname: string, route: string) {
    return pathname === route || pathname.startsWith(route + "/");
}

export default function MobileBottomNav() {
    const pathname = usePathname();
    const tab = useSearchParams()?.get("tab");
    const [profileTab, setProfileTab] = useState("portfolio");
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
    if (!pathname || ["/admin", "/chart/popout", "/antigrafity"].some((route) => within(pathname, route))) {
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
                        <Link key={href} href={href} aria-current={selected ? "page" : undefined} prefetch={false}
                            onClick={(event) => {
                                window.dispatchEvent(new Event("close-site-menu"));
                                if (pathname !== "/profile" || !href.includes("#")) return;
                                event.preventDefault();
                                const hash = href.slice(href.indexOf("#"));
                                if (location.hash !== hash) location.hash = hash;
                                else window.dispatchEvent(new HashChangeEvent("hashchange"));
                            }}
                            className={`flex min-h-[48px] min-w-0 flex-col items-center justify-center gap-1 rounded-xl px-0.5 text-center text-[10px] font-bold leading-tight focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-[-2px] ${selected ? "bg-amber-100 text-amber-950 dark:bg-amber-500/20 dark:text-amber-300" : "text-zinc-600 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-800"}`}>
                            <Icon className="h-[19px] w-[19px]" aria-hidden="true" />
                            <span>{ar ? labelAr : en}</span>
                        </Link>
                    );
                })}
                <button id="mobile-site-menu-trigger" type="button" aria-haspopup="dialog" aria-controls="mobile-site-menu"
                    onClick={() => window.dispatchEvent(new Event("open-site-menu"))}
                    className="flex min-h-[48px] flex-col items-center justify-center gap-1 rounded-xl text-[10px] font-bold text-zinc-600 dark:text-zinc-300">
                    <Menu className="h-[19px] w-[19px]" aria-hidden />
                    {ar ? "المزيد" : "More"}
                </button>
            </div>
        </nav>
    );
}
