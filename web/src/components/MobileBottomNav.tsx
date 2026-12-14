"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { Briefcase, BarChart3, Home, MessageCircle, UserRound } from "lucide-react";
import { useLanguage } from "@/contexts/LanguageContext";

const items = [
    { href: "/", ar: "الرئيسية", en: "Home", icon: Home },
    { href: "/chat", ar: "الشات", en: "Chat", icon: MessageCircle },
    { href: "/scanner/backtests?tab=bots", ar: "الصفقات", en: "Trades", icon: BarChart3 },
    { href: "/portfolio", ar: "المحفظة", en: "Portfolio", icon: Briefcase },
    { href: "/profile", ar: "حسابي", en: "Account", icon: UserRound },
];

function within(pathname: string, route: string) {
    return pathname === route || pathname.startsWith(route + "/");
}

export default function MobileBottomNav() {
    const pathname = usePathname();
    const { language } = useLanguage();
    const ar = language === "ar";
    if (!pathname || ["/admin", "/login", "/signup", "/chart/popout", "/antigrafity"].some((route) => within(pathname, route))) {
        return null;
    }

    return (
        <nav className="mobile-bottom-nav fixed inset-x-0 bottom-0 z-[90] border-t border-zinc-200 bg-white dark:border-zinc-800 dark:bg-zinc-950 md:hidden"
            aria-label={ar ? "التنقّل الرئيسي" : "Main navigation"} dir={ar ? "rtl" : "ltr"}>
            <div className="mx-auto grid max-w-lg grid-cols-5 gap-0.5 px-1 py-1">
                {items.map(({ href, ar: labelAr, en, icon: Icon }) => {
                    const route = href.split("?")[0];
                    const selected = route === "/" ? pathname === "/" :
                        route === "/scanner/backtests" ? within(pathname, "/scanner") : within(pathname, route);
                    return (
                        <Link key={href} href={href} aria-current={selected ? "page" : undefined} prefetch={false}
                            className={`flex min-h-[48px] min-w-0 flex-col items-center justify-center gap-1 rounded-xl px-0.5 text-center text-[10px] font-bold leading-tight focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-[-2px] ${selected ? "bg-amber-100 text-amber-950 dark:bg-amber-500/20 dark:text-amber-300" : "text-zinc-600 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-800"}`}>
                            <Icon className="h-[19px] w-[19px]" aria-hidden="true" />
                            <span>{ar ? labelAr : en}</span>
                        </Link>
                    );
                })}
            </div>
        </nav>
    );
}
