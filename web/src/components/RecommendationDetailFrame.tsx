import type { ReactNode } from "react";
import { BarChart2 } from "lucide-react";
import StockLogo from "./StockLogo";

export function RecommendationDetailHeader({
    isDark, symbol, name, logoUrl, eyebrow, title, closeAction, badges,
}: {
    isDark: boolean;
    symbol: string;
    name?: string | null;
    logoUrl?: string | null;
    eyebrow: string;
    title: ReactNode;
    closeAction: ReactNode;
    badges: ReactNode;
}) {
    const tone = (dark: string, light: string) => isDark ? dark : light;
    return (
        <header className={`shrink-0 border-b px-3 py-2.5 sm:px-6 sm:py-3 ${tone("border-zinc-800 bg-zinc-900 text-white", "border-zinc-200 bg-zinc-50 text-zinc-900")}`}>
            <div className="flex items-start gap-2.5">
                <StockLogo symbol={symbol} logoUrl={logoUrl} size="md" />
                <div className="min-w-0 flex-1">
                    <p className={`text-[11px] font-bold ${tone("text-zinc-400", "text-zinc-600")}`}>{eyebrow}</p>
                    <h2 className="break-words text-lg font-black leading-tight sm:text-2xl">{title}</h2>
                    {name && <p className={`break-words text-sm leading-snug ${tone("text-zinc-200", "text-zinc-700")}`}>{name}</p>}
                </div>
                {closeAction}
            </div>
            <div className="mt-2 flex flex-wrap items-center gap-1.5">{badges}</div>
        </header>
    );
}

export function RecommendationDetailChart({
    isAr, isDark, symbol, children,
}: {
    isAr: boolean;
    isDark: boolean;
    symbol: string;
    children: ReactNode;
}) {
    const tone = (dark: string, light: string) => isDark ? dark : light;
    return (
        <div className={`min-w-0 overflow-hidden border-2 lg:col-span-2 ${tone("border-white/5 bg-zinc-950", "border-zinc-300 bg-white")}`}>
            <div className={`flex items-center justify-between border-b px-4 py-3 ${tone("border-white/5 bg-zinc-900", "border-zinc-200 bg-zinc-100")}`}>
                <span className={`flex items-center gap-2 text-xs font-black uppercase tracking-widest ${tone("text-zinc-300", "text-zinc-600")}`}>
                    <BarChart2 className="h-3.5 w-3.5" aria-hidden="true" />
                    {isAr ? "الشارت التفاعلي" : "Interactive Chart"}
                </span>
                <bdi className="text-xs font-bold text-zinc-500">{symbol}</bdi>
            </div>
            <div className="h-[320px] min-w-0 sm:h-[520px]">{children}</div>
        </div>
    );
}
