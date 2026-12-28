import Link from "next/link";

const LINKS = [
  { href: "/stocks", ar: "اسعار الاسهم اليوم", en: "Stock prices today" },
  {
    href: "/markets",
    ar: "الأسواق العربية والخليجية",
    en: "Arabian and Gulf markets",
  },
  {
    href: "/markets/saudi",
    ar: "اسعار الاسهم السعودية",
    en: "Saudi stock prices",
  },
  { href: "/stocks/egx30", ar: "مؤشر EGX30", en: "EGX30 index" },
  { href: "/scanner/market", ar: "ماسح السوق", en: "Market scanner" },
] as const;

export default function LandingMarketLinks({ isAr }: { isAr: boolean }) {
  return (
    <nav
      aria-label={isAr ? "روابط السوق" : "Market links"}
      className="landing-fade-up landing-delay-4 mb-6 flex flex-wrap items-center justify-center gap-2 px-4 text-xs sm:text-sm font-black"
    >
      {LINKS.map(({ href, ar, en }) => (
        <Link
          key={href}
          href={href}
          prefetch={false}
          className="underline underline-offset-4"
        >
          {isAr ? ar : en}
        </Link>
      ))}
    </nav>
  );
}
