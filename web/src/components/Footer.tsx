"use client";

import { ANDROID_APK_URL } from "@/lib/android-download";
import { trackApkDownload } from "@/lib/apk-download-track";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { useLanguage } from "@/contexts/LanguageContext";
import { useMarket } from "@/contexts/MarketContext";
import { ShieldCheck, Lock, Smartphone, ExternalLink, Download } from "lucide-react";

export default function Footer() {
  const { t, language } = useLanguage();
  const { isSaudi } = useMarket();
  const isAr = language === "ar";
  const pathname = usePathname();
  const [hiddenOnAndroid, setHiddenOnAndroid] = useState(false);

  useEffect(() => {
    try {
      const ua = navigator.userAgent || "";
      // Googlebot Smartphone's UA contains "Android" — never hide the
      // footer (and its internal links) from search crawlers.
      const isCrawler = /bot|googlebot|crawler|spider|bingbot|yandex|duckduckbot|slurp|lighthouse|pagespeed/i.test(ua);
      const inAndroid = !isCrawler && (/Android/i.test(ua)
        || document.documentElement.classList.contains("artoro-android")
        || (document.referrer || "").startsWith("android-app://com.egxbots.artoro")
        || /[?&]source=twa(?:&|$)/.test(window.location.search || ""));
      if (inAndroid) setHiddenOnAndroid(true);
    } catch {
      // Keep the desktop footer if detection is unavailable.
    }
  }, []);

  if (hiddenOnAndroid || pathname === "/antigrafity" || pathname?.startsWith("/antigrafity") || pathname === "/chat" || pathname?.startsWith("/chat") || pathname === "/chart" || pathname?.startsWith("/chart") || pathname === "/profile/android-push" || pathname?.startsWith("/profile/android-push/") || pathname === "/dl/artoro" || pathname?.startsWith("/dl/artoro/")) {
    return null;
  }

  if (["/login", "/signup", "/forgot-password", "/update-password"].includes(pathname || "")) {
    return <footer className="px-4 pb-6 text-center text-xs text-zinc-500"><Link href="/" prefetch={false}>EGX BOTS</Link> · {isAr ? "أدوات للأبحاث والتعليم" : "Research & education tools"}</footer>;
  }

  // Keep per-stock ISR pages (/stocks/[symbol]) ultra-light (~3.5 KB instead of ~43 KB)
  // while preserving the full directory & ecosystem footer on landing/index pages.
  const isCompactStockFooter = Boolean(pathname?.startsWith("/stocks/") && pathname !== "/stocks");
  if (isCompactStockFooter) {
    const compactLinks = [
      { href: "/stocks", label: t("nav.stocks") },
      { href: "/disclosures", label: isAr ? "رادار الإفصاحات" : "Disclosures" },
      { href: "/fair-value", label: isAr ? "السعر العادل" : "Fair Value" },
      { href: "/sharia", label: isAr ? "الأسهم الحلال" : "Sharia" },
      { href: "/scanner/technical", label: t("nav.scanner.tech") },
      { href: "/markets", label: isAr ? "الأسواق" : "Markets" },
      { href: "/blogs", label: t("footer.blogs") },
      { href: "/pricing", label: t("footer.pricing") },
      { href: "/faq", label: t("footer.faq") },
      { href: "/disclaimer", label: t("footer.disclaimer") },
      { href: "/legal-status", label: t("footer.legal_status") },
      { href: "/refund", label: t("footer.refund") },
    ];
    return (
      <footer className="app-footer-surface relative overflow-hidden w-full py-8 mt-14">
        <div className="mx-auto max-w-5xl px-4 sm:px-6 space-y-5">
          <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
            <div>
              <h3 className="text-lg font-black dark:text-white light:text-gray-900 italic tracking-tighter uppercase">
                {t("app.title")}
              </h3>
              <p className="text-xs text-zinc-500 max-w-md mt-1">{t("footer.tagline")}</p>
            </div>
            <nav className="flex flex-wrap gap-x-4 gap-y-2 text-xs font-bold text-zinc-600 dark:text-zinc-400">
              {compactLinks.map((item) => (
                <Link key={item.href} href={item.href} prefetch={false} className="hover:text-amber-500 transition-colors">
                  {item.label}
                </Link>
              ))}
            </nav>
          </div>
          <div className="border-t border-white/5 light:border-gray-300 pt-4 flex flex-col sm:flex-row justify-between items-center gap-2 text-[10px] font-bold text-zinc-500">
            <p className="uppercase tracking-widest">{t("footer.copyright")}</p>
            <span className="inline-flex items-center gap-1.5">
              <Lock className="w-3 h-3 text-emerald-500" />
              {isSaudi ? (isAr ? "مدفوعات مشفرة عبر PayPal و EasyKash" : "Secured by PayPal & EasyKash") : (isAr ? "بوابة الدفع مؤمنة بواسطة EasyKash" : "Payments securely powered by EasyKash")}
            </span>
          </div>
          <p className="text-[9px] font-bold text-zinc-700 dark:text-zinc-600 text-center uppercase tracking-widest leading-relaxed">
            {t("home.footer.disclaimer")}
          </p>
        </div>
      </footer>
    );
  }

  return (
    <footer className="app-footer-surface relative overflow-hidden w-full py-12 mt-20">
      {/* Left-side Hanging Palestine Watermelon Pennant (0% -> 75% of footer height, aligned with Header left side) */}
      <div
        dir="ltr"
        aria-label={isAr ? "تضامناً مع إخوتنا في فلسطين" : "Standing in solidarity with Palestine"}
        title={isAr ? "في القلب يا فلسطين" : "Standing with Palestine"}
        className="pointer-events-none select-none absolute left-2 sm:left-4 md:left-8 top-0 h-[75%] w-11 sm:w-16 md:w-20 lg:w-24 z-10 flex flex-col items-stretch drop-shadow-[0_6px_12px_rgba(0,0,0,0.32)]"
      >
        {/* Top Section: Stripes + Red Downward Triangle (aspect-ratio preserved) */}
        <svg
          viewBox="0 0 128 68"
          className="w-full h-auto shrink-0 block"
          aria-hidden="true"
        >
          <rect x="0" y="0" width="43" height="68" fill="#15803D" />
          <rect x="43" y="0" width="42" height="68" fill="#F8FAFC" />
          <rect x="85" y="0" width="43" height="68" fill="#18181B" />
          <polygon points="0,0 128,0 64,66" fill="#B91C1C" />
          <polyline
            points="0,0 64,66 128,0"
            fill="none"
            stroke="#000000"
            strokeOpacity="0.22"
            strokeWidth="3"
          />
        </svg>

        {/* Middle Section: Flexible Vertical Flag Shaft + Undistorted Tilted Watermelon Slice */}
        <div className="relative flex-1 w-full flex items-center justify-center pb-4 -my-px">
          <svg
            viewBox="0 0 128 100"
            preserveAspectRatio="none"
            className="absolute inset-0 w-full h-full block"
            aria-hidden="true"
          >
            <rect x="0" y="0" width="43" height="100" fill="#15803D" />
            <rect x="43" y="0" width="42" height="100" fill="#F8FAFC" />
            <rect x="85" y="0" width="43" height="100" fill="#18181B" />
            <polygon points="0,30 128,0 128,100 0,100" fill="#000000" fillOpacity="0.08" />
          </svg>
          {/* Center Tilted Watermelon Slice */}
          <svg
            viewBox="0 0 128 110"
            className="relative z-10 w-[92%] h-auto object-contain drop-shadow-[0_4px_5px_rgba(0,0,0,0.38)]"
            aria-hidden="true"
          >
            <g transform="translate(66, 52) rotate(-28)">
              <path
                d="M -54 0 A 54 54 0 0 0 54 0 Z"
                fill="#16A34A"
                stroke="#14532D"
                strokeWidth="1.8"
                strokeLinejoin="round"
              />
              <path d="M -48 0 A 48 48 0 0 0 48 0 Z" fill="#ECFDF5" />
              <path d="M -45 0 A 45 45 0 0 0 45 0 Z" fill="#DCFCE7" />
              <path d="M -42 0 A 42 42 0 0 0 42 0 Z" fill="#EF4444" />
              <line
                x1="-42"
                y1="0.8"
                x2="42"
                y2="0.8"
                stroke="#FCA5A5"
                strokeWidth="1.2"
                strokeOpacity="0.5"
              />
              <ellipse cx="-19" cy="12" rx="2" ry="3.5" transform="rotate(28 -19 12)" fill="#18181B" />
              <ellipse cx="-6.5" cy="16" rx="2" ry="3.5" transform="rotate(10 -6.5 16)" fill="#18181B" />
              <ellipse cx="6.5" cy="16" rx="2" ry="3.5" transform="rotate(-10 6.5 16)" fill="#18181B" />
              <ellipse cx="19" cy="12" rx="2" ry="3.5" transform="rotate(-28 19 12)" fill="#18181B" />
              <ellipse cx="-28" cy="20" rx="2" ry="3.5" transform="rotate(40 -28 20)" fill="#18181B" />
              <ellipse cx="-15" cy="27" rx="2" ry="3.5" transform="rotate(20 -15 27)" fill="#18181B" />
              <ellipse cx="0" cy="30" rx="2" ry="3.5" fill="#18181B" />
              <ellipse cx="15" cy="27" rx="2" ry="3.5" transform="rotate(-20 15 27)" fill="#18181B" />
              <ellipse cx="28" cy="20" rx="2" ry="3.5" transform="rotate(-40 28 20)" fill="#18181B" />
            </g>
          </svg>
        </div>

        {/* Bottom Section: Pointed V-Tip + White Keffiyeh Fringes (aspect-ratio preserved) */}
        <svg
          viewBox="0 0 128 84"
          className="w-full h-auto shrink-0 block"
          aria-hidden="true"
        >
          <defs>
            <clipPath id="footerPennantBottomClip">
              <polygon points="0,0 128,0 128,10 64,56 0,10" />
            </clipPath>
            <pattern id="footerKeffiyehFringe" width="5" height="90" patternUnits="userSpaceOnUse">
              <line x1="2.5" y1="0" x2="2.5" y2="90" stroke="#E2E8F0" strokeWidth="2.4" />
            </pattern>
          </defs>
          <polygon points="0,10 64,56 128,10 128,36 64,80 0,36" fill="url(#footerKeffiyehFringe)" />
          <g clipPath="url(#footerPennantBottomClip)">
            <rect x="0" y="0" width="43" height="60" fill="#15803D" />
            <rect x="43" y="0" width="42" height="60" fill="#F8FAFC" />
            <rect x="85" y="0" width="43" height="60" fill="#18181B" />
            <polygon points="0,0 128,0 128,60 0,60" fill="#000000" fillOpacity="0.1" />
          </g>
        </svg>
      </div>

      <div className="relative z-10 mx-auto max-w-5xl pr-6 pl-16 sm:pl-24 md:pl-32 lg:pl-36 xl:px-6">
        <div className="grid grid-cols-1 md:grid-cols-4 gap-12 mb-10">
          <div className="col-span-1 md:col-span-2 space-y-4">
            <h3 className="text-xl font-black dark:text-white light:text-gray-900 italic tracking-tighter uppercase">
              {t("app.title")}
            </h3>
            <p className="text-sm text-zinc-500 dark:text-zinc-500 light:text-gray-600 max-w-xs leading-relaxed">
              {t("footer.tagline")}
            </p>
            <div className="pt-1 flex flex-wrap items-center gap-2">
              <span className="inline-flex items-center gap-1.5 px-2.5 py-1 border border-emerald-500/30 bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 text-xs font-bold rounded">
                <ShieldCheck className="w-3.5 h-3.5 text-emerald-500" />
                <span>
                  {isSaudi
                    ? isAr
                      ? "مدفوعات مشفرة ومعتمدة عبر PayPal و EasyKash"
                      : "Secured by PayPal & EasyKash"
                    : isAr
                      ? "مدفوعات مشفرة ومعتمدة عبر EasyKash"
                      : "Secured by EasyKash Payment Gateway"}
                </span>
              </span>

              <a
                href={ANDROID_APK_URL}
                download="artoro.apk"
                onClick={() => trackApkDownload("footer_badge")}
                className="inline-flex items-center gap-1.5 px-2.5 py-1 border border-emerald-500/40 bg-emerald-500/10 hover:bg-emerald-500/20 text-emerald-600 dark:text-emerald-400 text-xs font-bold rounded transition-colors shadow-2xs"
                title="تحميل تطبيق أندرويد APK"
              >
                <Smartphone className="w-3.5 h-3.5 text-emerald-500" />
                <span>{isAr ? "تطبيق أندرويد APK" : "Android App APK"}</span>
                <Download className="w-3 h-3" />
              </a>
            </div>
          </div>

          <div className="space-y-4">
            <h4 className="text-[10px] font-black dark:text-white light:text-gray-900 uppercase tracking-[0.3em]">
              {t("footer.platform")}
            </h4>
            <ul className="space-y-2">
              <li>
                <Link
                  href="/stocks"
                  className="text-sm font-bold text-yellow-600 dark:text-yellow-400 hover:underline transition-colors"
                  prefetch={false}
                >
                  {t("nav.stocks")}
                </Link>
              </li>
              <li>
                <Link
                  href="/scanner/ai"
                  className="text-sm text-zinc-500 dark:text-zinc-500 light:text-gray-600 hover:text-indigo-400 dark:hover:text-indigo-400 light:hover:text-indigo-600 transition-colors font-bold text-indigo-400/80 dark:text-indigo-400/80 light:text-indigo-600/80"
                  prefetch={false}
                >
                  {t("nav.scanner.ai")}
                </Link>
              </li>
                <li>
                  <Link
                    href="/news"
                    className="text-sm text-zinc-500 dark:text-zinc-500 light:text-gray-600 hover:text-indigo-400 dark:hover:text-indigo-400 light:hover:text-indigo-600 transition-colors font-bold text-indigo-400/80 dark:text-indigo-400/80 light:text-indigo-600/80"
                    prefetch={false}
                  >
                    {t("nav.scanner.news")}
                  </Link>
                </li>
              <li>
                <Link
                  href="/scanner/technical"
                  className="text-sm text-zinc-500 dark:text-zinc-500 light:text-gray-600 hover:text-indigo-400 dark:hover:text-indigo-400 light:hover:text-indigo-600 transition-colors"
                  prefetch={false}
                >
                  {t("nav.scanner.tech")}
                </Link>
              </li>
              <li>
                <Link
                  href="/scanner/market"
                  className="text-sm text-zinc-500 dark:text-zinc-500 light:text-gray-600 hover:text-indigo-400 dark:hover:text-indigo-400 light:hover:text-indigo-600 transition-colors"
                  prefetch={false}
                >
                  {t("nav.scanner.market")}
                </Link>
              </li>
              <li>
                <Link
                  href="/scanner/backtests?tab=bots"
                  className="text-sm text-zinc-500 dark:text-zinc-500 light:text-gray-600 hover:text-indigo-400 dark:hover:text-indigo-400 light:hover:text-indigo-600 transition-colors"
                  prefetch={false}
                >
                  {isAr ? "بوتات التداول اليومية (AI)" : "AI Trading Bots"}
                </Link>
              </li>
              {!isSaudi && (
                <li>
                  <Link
                    href="/scanner/backtests?tab=similarity"
                    className="text-sm text-zinc-500 dark:text-zinc-500 light:text-gray-600 hover:text-indigo-400 dark:hover:text-indigo-400 light:hover:text-indigo-600 transition-colors"
                    prefetch={false}
                  >
                    {isAr ? "النماذج الفنية المتكررة (شبه ده)" : "Historical Pattern Similarity"}
                  </Link>
                </li>
              )}
                <li>
                  <Link
                    href="/disclosures"
                    className="text-sm font-bold text-yellow-600 dark:text-yellow-400 hover:underline transition-colors"
                    prefetch={false}
                  >
                    {isSaudi
                      ? (isAr ? "رادار إفصاحات السوق السعودي (تداول)" : "Saudi Tadawul Disclosures Radar")
                      : (isAr ? "رادار إفصاحات البورصة المصرية (PDF)" : "EGX Disclosures Radar (PDF)")}
                  </Link>
                </li>
              <li>
                <a
                  href={ANDROID_APK_URL}
                  download="artoro.apk"
                  onClick={() => trackApkDownload("footer_link")}
                  className="inline-flex items-center gap-1.5 text-sm font-bold text-emerald-600 dark:text-emerald-400 hover:underline transition-colors"
                >
                  <Smartphone className="w-3.5 h-3.5" />
                  <span>{isAr ? "تحميل تطبيق أندرويد (APK)" : "Download Android App (APK)"}</span>
                </a>
              </li>
            </ul>
          </div>

          <div className="space-y-4">
            <h4 className="text-[10px] font-black dark:text-white light:text-gray-900 uppercase tracking-[0.3em]">
              {t("footer.resources")}
            </h4>
            <ul className="space-y-2">
              <li>
                <Link
                  href="/blogs"
                  className="text-sm text-zinc-500 dark:text-zinc-500 light:text-gray-600 hover:text-indigo-400 dark:hover:text-indigo-400 light:hover:text-indigo-600 transition-colors"
                  prefetch={false}
                >
                  {t("footer.blogs")}
                </Link>
              </li>
              {!isSaudi && (
                <li><Link href="/reports" className="text-sm text-zinc-500 hover:text-amber-500" prefetch={false}>تقارير السوق والتجميع · Daily reports</Link></li>
              )}
              <li><Link href="/fair-value" className="text-sm font-bold text-emerald-500 hover:text-emerald-400 transition-colors" prefetch={false}>💎 {isAr ? "محدد السعر العادل ومؤشر الرخص" : "Fair Value Screener"}</Link></li>
              <li><Link href="/dividends" className="text-sm font-bold text-amber-500 hover:text-amber-400 transition-colors" prefetch={false}>💰 {isAr ? "تقويم كوبونات البورصة المصرية (EGX)" : "EGX Dividend Calendar"}</Link></li>
              <li><Link href="/dividends/tasi" className="text-sm font-bold text-emerald-500 hover:text-emerald-400 transition-colors" prefetch={false}>🇸🇦 {isAr ? "تقويم كوبونات السوق السعودي (TASI)" : "Saudi TASI Dividend Calendar"}</Link></li>
              <li><Link href="/dividends/qatar" className="text-sm font-bold text-rose-400 hover:text-rose-300 transition-colors" prefetch={false}>🇶🇦 {isAr ? "تقويم كوبونات بورصة قطر (QSE)" : "Qatar QSE Dividend Calendar"}</Link></li>
              <li><Link href="/dividends/uae" className="text-sm font-bold text-cyan-400 hover:text-cyan-300 transition-colors" prefetch={false}>🇦🇪 {isAr ? "تقويم كوبونات الإمارات (DFM & ADX)" : "UAE DFM & ADX Dividend Calendar"}</Link></li>
              <li><Link href="/sharia" className="text-sm font-bold text-emerald-500 hover:text-emerald-400 transition-colors" prefetch={false}>⚖️ {isAr ? "حاسبة التوافق الشرعي وتطهير الكوبونات" : "Sharia & Dividend Cleanser"}</Link></li>
              <li><Link href="/profile" className="text-sm font-bold text-indigo-400 hover:text-indigo-300 transition-colors" prefetch={false}>🔄 {isAr ? "إعادة تدوير المحفظة الذكي (AI)" : "AI Portfolio Rebalancer"}</Link></li>
              <li>
                <Link
                  href="/faq"
                  className="text-sm text-zinc-500 dark:text-zinc-500 light:text-gray-600 hover:text-indigo-400 dark:hover:text-indigo-400 light:hover:text-indigo-600 transition-colors"
                  prefetch={false}
                >
                  {t("footer.faq")}
                </Link>
              </li>
              <li>
                <Link
                  href="/disclaimer"
                  className="text-sm text-zinc-500 dark:text-zinc-500 light:text-gray-600 hover:text-indigo-400 dark:hover:text-indigo-400 light:hover:text-indigo-600 transition-colors"
                  prefetch={false}
                >
                  {t("footer.disclaimer")}
                </Link>
              </li>
              <li>
                <Link
                  href="/legal-status"
                  className="text-sm text-amber-500/90 dark:text-amber-400/90 light:text-amber-600 hover:text-amber-500 dark:hover:text-amber-300 transition-colors font-bold"
                  prefetch={false}
                >
                  {t("footer.legal_status")}
                </Link>
              </li>
              <li>
                <Link
                  href="/pricing"
                  className="text-sm text-zinc-500 dark:text-zinc-500 light:text-gray-600 hover:text-indigo-400 dark:hover:text-indigo-400 light:hover:text-indigo-600 transition-colors"
                  prefetch={false}
                >
                  {t("footer.pricing")}
                </Link>
              </li>
              <li>
                <Link
                  href="/affiliate"
                  className="inline-flex items-center gap-1.5 text-sm font-black text-emerald-500 hover:text-emerald-400 transition-colors"
                  prefetch={false}
                >
                  <span>💰 {isAr ? "التسويق بالعمولة (اربح 25% كاش)" : "Affiliate Program (Earn 25% Cash)"}</span>
                </Link>
              </li>
              <li>
                <Link
                  href="/b2b"
                  className="inline-flex items-center gap-1.5 text-sm font-black text-amber-500 hover:text-amber-400 transition-colors"
                  prefetch={false}
                >
                  <span>🤖 {isAr ? "حلول الشركات وبوت القنوات (B2B)" : "Enterprise & Channel Bot (B2B)"}</span>
                </Link>
              </li>
              <li>
                <a
                  href="https://wa.me/201024359109?text=مرحباً، أنا صاحب موقع / معلن وأود الاستفسار عن الشراكات الإعلانية والتبادل التسويقي مع منصاتكم"
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1.5 text-sm font-bold text-amber-500/80 hover:text-amber-400 transition-colors"
                >
                  <span>📢 {isAr ? "للإعلان وشراكات المواقع" : "Advertise & Media Partnerships"}</span>
                </a>
              </li>
              <li>
                <Link
                  href="/refund"
                  className="text-sm text-zinc-500 dark:text-zinc-500 light:text-gray-600 hover:text-indigo-400 dark:hover:text-indigo-400 light:hover:text-indigo-600 transition-colors"
                  prefetch={false}
                >
                  {t("footer.refund")}
                </Link>
              </li>
              <li>
                <a
                  href="https://www.facebook.com/egxbots"
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-sm text-zinc-500 dark:text-zinc-500 light:text-gray-600 hover:text-indigo-400 dark:hover:text-indigo-400 light:hover:text-indigo-600 transition-colors"
                >
                  {t("footer.facebook")}
                </a>
              </li>
              <li>
                <a
                  href={isSaudi ? "https://web.telegram.org/a/#-1004397045436" : "https://web.telegram.org/a/#-1002083067817_153"}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-sm text-zinc-500 dark:text-zinc-500 light:text-gray-600 hover:text-indigo-400 dark:hover:text-indigo-400 light:hover:text-indigo-600 transition-colors"
                >
                  {isSaudi ? (isAr ? "قناة تليجرام VIP (السعودية)" : "Saudi VIP Telegram") : t("footer.telegram")}
                </a>
              </li>
              <li>
                <a
                  href="https://wa.me/201024359109"
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-sm font-bold text-emerald-500 hover:text-emerald-400 transition-colors"
                >
                  {isAr ? "الدعم عبر واتساب" : "WhatsApp Support"}
                </a>
              </li>
            </ul>
          </div>
        </div>

        {/* ── B2B Advertisers & Publisher Partnerships Callout ── */}
        <div className="border-4 border-black dark:border-white bg-gradient-to-r from-emerald-500/15 via-teal-500/10 to-indigo-500/15 border-dashed p-4 sm:p-5 mb-8 shadow-[4px_4px_0px_rgba(0,0,0,1)] dark:shadow-[4px_4px_0px_#10b981]">
          <div className="flex flex-col lg:flex-row items-center justify-between gap-4">
            <div className="text-center lg:text-start space-y-1">
              <div className="flex items-center justify-center lg:justify-start gap-2 flex-wrap">
                <span className="px-2 py-0.5 bg-black dark:bg-white text-white dark:text-black text-[10px] font-black uppercase tracking-wider">
                  B2B & Advertising
                </span>
                <span className="text-xs sm:text-sm font-black text-emerald-700 dark:text-emerald-300">
                  📢 {isAr ? "لأصحاب المواقع، المنصات، والمعلنين: شراكات الترافيك والإعلانات" : "For Website Owners, Publishers & Advertisers: Traffic & Ad Partnerships"}
                </span>
              </div>
              <p className="text-xs font-semibold text-zinc-700 dark:text-zinc-300 max-w-2xl leading-relaxed">
                {isAr
                  ? "هل تمتلك موقعاً أو قناة وترغب في تبادل الزيارات أو تسويق منتجاتك؟ نوفر لأصحاب الأعمال رعاية تقارير السوق، حملات إعلانية مستهدفة لآلاف المتداولين والمستثمرين، وتكامل تقني عبر شبكتنا (EGX BOTS & EWAN BOT)."
                  : "Own a website, blog, or financial service? Partner with us for traffic exchange, sponsored reports, targeted campaigns reaching thousands of Egyptian investors, and ecosystem integration."}
              </p>
            </div>
            <div className="flex items-center gap-2.5 shrink-0 flex-wrap justify-center">
              <a
                href="https://wa.me/201024359109?text=مرحباً، أنا صاحب موقع / معلن وأود الاستفسار عن الشراكات الإعلانية والأفلييت والتبادل التسويقي مع منصاتكم"
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1.5 px-4 py-2 border-2 border-black dark:border-white bg-emerald-500 hover:bg-emerald-400 text-black text-xs font-black shadow-[2px_2px_0px_#000] transition-transform hover:-translate-y-0.5"
              >
                <span>{isAr ? "تواصل معنا للإعلان والشراكة 💬" : "Contact for Partnership 💬"}</span>
              </a>
              <Link
                href="/affiliate#advertisers"
                className="inline-flex items-center gap-1 px-3 py-2 border-2 border-black dark:border-white bg-white dark:bg-zinc-900 text-zinc-900 dark:text-white text-xs font-bold shadow-[2px_2px_0px_#000] hover:bg-zinc-100 dark:hover:bg-zinc-800 transition-colors"
                prefetch={false}
              >
                <span>{isAr ? "تفاصيل الشراكات ←" : "Partnership Details ←"}</span>
              </Link>
            </div>
          </div>
        </div>

        {/* ── Our Ecosystem Products (منظومة منتجاتنا الذكية - EGX Only) ── */}
        {!isSaudi && (
        <div className="border-2 border-black/15 dark:border-white/15 bg-gradient-to-r from-emerald-500/10 via-amber-500/5 to-indigo-500/10 dark:from-emerald-950/30 dark:via-zinc-900/40 dark:to-indigo-950/30 p-5 sm:p-6 mb-8 shadow-xs">
          <div className="flex flex-col lg:flex-row items-center justify-between gap-5">
            <div className="space-y-1.5 text-center lg:text-start">
              <div className="flex items-center justify-center lg:justify-start gap-2 flex-wrap">
                <span className="px-2.5 py-0.5 bg-black dark:bg-white text-white dark:text-black text-[10px] font-black uppercase tracking-wider">
                  {isAr ? "منظومة منتجاتنا" : "Our Ecosystem"}
                </span>
                <span className="text-xs font-black text-zinc-900 dark:text-white">
                  {isAr ? "شبكة منصات الذكاء الاصطناعي للاستثمار في مصر" : "AI Investment Platforms Network in Egypt"}
                </span>
              </div>
              <p className="text-xs text-zinc-600 dark:text-zinc-400 max-w-xl leading-relaxed">
                {isAr
                  ? "منظومتنا تدير أدوات مالية وعقارية ذكية: EGX BOTS لتحليل وتداول البورصة المصرية، و Ewan Bot مستشارك العقاري الذكي للبحث في أكثر من 2,800 كمبوند ومشروع معتمد بدون سماسرة أو مكالمات مزعجة."
                  : "We develop dedicated AI solutions: EGX BOTS for Egyptian stock market quantitative screening, and Ewanbot for discovering 2,800+ verified compound properties without cold calls."}
              </p>
            </div>

            <div className="flex items-center gap-3 shrink-0 flex-wrap justify-center">
              {/* Ewanbot Official Link Card */}
              <a
                href="https://ewanbot.com"
                target="_blank"
                rel="noopener"
                className="group inline-flex items-center gap-2.5 px-4 py-2 bg-white dark:bg-zinc-950 border-2 border-emerald-500/60 hover:border-emerald-500 transition-all shadow-[2px_2px_0px_rgba(16,185,129,0.3)] hover:scale-105"
                title="إيوان بوت Ewanbot - مستشارك العقاري الذكي في مصر"
              >
                <span className="text-lg">🏠</span>
                <div className="text-start">
                  <div className="flex items-center gap-1.5 font-black text-xs text-zinc-900 dark:text-white">
                    <span>Ewan Bot</span>
                    <span className="text-[10px] text-emerald-600 dark:text-emerald-400 font-bold">({isAr ? "إيوان بوت" : "Real Estate AI"})</span>
                  </div>
                  <p className="text-[10px] text-zinc-500 dark:text-zinc-400 font-medium">
                    {isAr ? "عقارات وكمبوندات مصر بالـ AI" : "AI Egypt Real Estate Advisor"}
                  </p>
                </div>
                <ExternalLink className="w-3.5 h-3.5 text-emerald-500 group-hover:translate-x-0.5 transition-transform" />
              </a>

              {/* Comprehensive Guide Link */}
              <Link
                href="/blogs/real-estate-vs-stocks-egypt-ewanbot-guide"
                className="inline-flex items-center gap-1.5 px-3 py-2 bg-zinc-100 dark:bg-zinc-800 hover:bg-zinc-200 dark:hover:bg-zinc-700 text-zinc-800 dark:text-zinc-200 text-xs font-bold border border-zinc-300 dark:border-zinc-700 transition-colors"
                prefetch={false}
              >
                <span>📖 {isAr ? "دليل العقار vs البورصة" : "Real Estate vs Stocks Guide"}</span>
              </Link>
            </div>
          </div>
        </div>
        )}

        {/* ── SEO Internal Linking Hub: Top Stocks, Free Tools & Pillar Guides (Dual-Market SSR) ── */}
        <div className="border-2 border-black/15 dark:border-white/15 bg-white/70 dark:bg-zinc-900/50 p-5 sm:p-6 mb-8 shadow-xs space-y-6">
          {/* Free Tools Quick Bar */}
          <div className="pb-4 border-b border-black/10 dark:border-white/10">
            <h4 className="text-xs font-black text-zinc-900 dark:text-white uppercase tracking-wider mb-2.5">
              {isAr ? "🛠️ أدوات التحليل المجانية (EGX & TASI)" : "🛠️ Free Market & AI Analysis Tools (EGX & TASI)"}
            </h4>
            <div className="flex flex-wrap gap-2">
              {[
                { href: "/disclosures", ar: "📄 رادار الإفصاحات والداخليين (مجاناً)", en: "📄 Disclosures & Insider Radar (Free)" },
                { href: "/fair-value", ar: "💎 حاسبة السعر العادل ومؤشر الرخص", en: "💎 Fair Value & Undervalued Screener" },
                { href: "/sharia", ar: "⚖️ الأسهم الحلال وحاسبة التطهير (EGX33 & TASI)", en: "⚖️ Sharia Stocks & Dividend Cleanser" },
                { href: "/scanner/technical", ar: "📈 الماسح الفني للأسهم (RSI & MACD)", en: "📈 Technical Stock Screener" },
                { href: "/scanner/market", ar: "🧭 اتساع السوق ومؤشرات EGX30 & TASI", en: "🧭 Market Breadth & Liquidity" },
                { href: "/reports", ar: "🗓️ تقارير السوق والتجميع اليومية", en: "🗓️ Daily Market & Accumulation Reports" },
              ].map((tool) => (
                <Link
                  key={tool.href}
                  href={tool.href}
                  className="px-2.5 py-1 text-[11px] font-bold bg-emerald-500/10 dark:bg-emerald-950/40 text-emerald-800 dark:text-emerald-300 border border-emerald-500/30 hover:border-emerald-500 transition-colors"
                  prefetch={false}
                >
                  {isAr ? tool.ar : tool.en}
                </Link>
              ))}
            </div>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
            <div>
              <h4 className="text-xs font-black text-zinc-900 dark:text-white uppercase tracking-wider mb-3">
                {isAr ? "📊 أبرز أسهم البورصة المصرية (تحليل فني و AI)" : "📊 Most Searched EGX Stocks (AI & Technical Analysis)"}
              </h4>
              <div className="flex flex-wrap gap-1.5 mb-5">
                {[
                  { sym: "alum", ar: "العربية للألومنيوم ALUM", en: "Arab Aluminum (ALUM)" },
                  { sym: "auto", ar: "جي بي أوتو AUTO", en: "GB Auto (AUTO)" },
                  { sym: "gbco", ar: "جي بي كورب GBCO", en: "GB Corp (GBCO)" },
                  { sym: "ames", ar: "إسكندرية للخدمات الطبية AMES", en: "Alex Medical (AMES)" },
                  { sym: "kora", ar: "كوبر للاستثمار KORA", en: "Copper Investment (KORA)" },
                  { sym: "aalr", ar: "العامة لاستصلاح الأراضي AALR", en: "AALR" },
                  { sym: "mfpc", ar: "موبكو للأسمدة MFPC", en: "MOPCO (MFPC)" },
                  { sym: "abuk", ar: "أبو قير للأسمدة ABUK", en: "Abu Qir Fertilizers (ABUK)" },
                  { sym: "swdy", ar: "السويدي إليكتريك SWDY", en: "Elsewedy Electric (SWDY)" },
                  { sym: "comi", ar: "التجاري الدولي COMI", en: "CIB Bank (COMI)" },
                  { sym: "fwry", ar: "فوري FWRY", en: "Fawry (FWRY)" },
                  { sym: "tmgh", ar: "طلعت مصطفى TMGH", en: "Talaat Moustafa (TMGH)" },
                  { sym: "etel", ar: "المصرية للاتصالات ETEL", en: "Telecom Egypt (ETEL)" },
                  { sym: "amoc", ar: "أموك AMOC", en: "AMOC" },
                ].map((s) => (
                  <Link
                    key={s.sym}
                    href={`/stocks/${s.sym}`}
                    prefetch={false}
                    className="px-2.5 py-1 text-[11px] font-bold bg-zinc-100 dark:bg-zinc-950 text-zinc-800 dark:text-zinc-300 border border-zinc-300 dark:border-zinc-800 hover:border-amber-500 hover:text-amber-600 dark:hover:text-amber-400 transition-colors"
                  >
                    {isAr ? s.ar : s.en}
                  </Link>
                ))}
              </div>

              <h4 className="text-xs font-black text-zinc-900 dark:text-white uppercase tracking-wider mb-3">
                {isAr ? "🇸🇦 أبرز أسهم السوق السعودي تاسي (TASI)" : "🇸🇦 Top Saudi TASI Stocks (AI & Technical Analysis)"}
              </h4>
              <div className="flex flex-wrap gap-1.5 mb-5">
                {[
                  { sym: "2222", ar: "أرامكو السعودية 2222", en: "Saudi Aramco (2222)" },
                  { sym: "1120", ar: "مصرف الراجحي 1120", en: "Al Rajhi Bank (1120)" },
                  { sym: "2010", ar: "سابك 2010", en: "SABIC (2010)" },
                  { sym: "7010", ar: "إس تي سي STC 7010", en: "stc (7010)" },
                  { sym: "1180", ar: "البنك الأهلي SNB 1180", en: "SNB Bank (1180)" },
                  { sym: "1211", ar: "معادن 1211", en: "Maaden (1211)" },
                  { sym: "2082", ar: "أكوا باور 2082", en: "ACWA Power (2082)" },
                  { sym: "1150", ar: "مصرف الإنماء 1150", en: "Alinma Bank (1150)" },
                  { sym: "2280", ar: "المراعي 2280", en: "Almarai (2280)" },
                  { sym: "4013", ar: "سليمان الحبيب 4013", en: "Sulaiman Al Habib (4013)" },
                  { sym: "4030", ar: "البحري 4030", en: "Bahri (4030)" },
                  { sym: "4190", ar: "جرير 4190", en: "Jarir (4190)" },
                ].map((s) => (
                  <Link
                    key={s.sym}
                    href={`/stocks/${s.sym}`}
                    prefetch={false}
                    className="px-2.5 py-1 text-[11px] font-bold bg-zinc-100 dark:bg-zinc-950 text-zinc-800 dark:text-zinc-300 border border-zinc-300 dark:border-zinc-800 hover:border-emerald-500 hover:text-emerald-600 dark:hover:text-emerald-400 transition-colors"
                  >
                    {isAr ? s.ar : s.en}
                  </Link>
                ))}
              </div>

              <h4 className="text-xs font-black text-zinc-900 dark:text-white uppercase tracking-wider mb-3">
                {isAr ? "🌍 الأسواق الخليجية والمعادن (DFM, ADX, QSE, XAU)" : "🌍 Gulf Markets & Precious Metals"}
              </h4>
              <div className="flex flex-wrap gap-1.5">
                {[
                  { href: "/markets", ar: "🌐 بوابة الأسواق العربية والخليجية", en: "🌐 All Regional & Gulf Markets" },
                  { href: "/markets/uae", ar: "🇦🇪 أسهم الإمارات (دبي DFM وأبوظبي ADX)", en: "🇦🇪 UAE Stocks (DFM & ADX)" },
                  { href: "/markets/qatar", ar: "🇶🇦 أسهم بورصة قطر (QSE)", en: "🇶🇦 Qatar Exchange (QSE)" },
                  { href: "/markets/gold-silver", ar: "🥇 الذهب والفضة (XAUUSD & XAGUSD)", en: "🥇 Gold & Silver (XAUUSD & XAGUSD)" },
                  { href: "/dividends/tasi", ar: "💰 توزيعات أرباح تاسي", en: "💰 Saudi TASI Dividends" },
                  { href: "/dividends/uae", ar: "💰 توزيعات أسهم الإمارات", en: "💰 UAE Dividends" },
                  { href: "/dividends/qatar", ar: "💰 توزيعات بورصة قطر", en: "💰 Qatar Dividends" },
                ].map((mkt) => (
                  <Link
                    key={mkt.href}
                    href={mkt.href}
                    prefetch={false}
                    className="px-2.5 py-1 text-[11px] font-bold bg-sky-500/10 dark:bg-sky-950/40 text-sky-900 dark:text-sky-300 border border-sky-500/30 hover:border-sky-500 transition-colors"
                  >
                    {isAr ? mkt.ar : mkt.en}
                  </Link>
                ))}
              </div>
            </div>

            <div>
              <h4 className="text-xs font-black text-zinc-900 dark:text-white uppercase tracking-wider mb-3">
                {isAr ? "📚 الأدلة المرجعية للسوق المصري والسعودي (تاسي)" : "📚 Comprehensive EGX & Saudi TASI Quantitative Guides"}
              </h4>
              <ul className="space-y-2 text-xs font-bold">
                <li>
                  <Link
                    href="/blogs/best-ai-chatbot-egyptian-saudi-gulf-stock-market"
                    prefetch={false}
                    className="text-zinc-700 dark:text-zinc-300 hover:text-emerald-600 dark:hover:text-emerald-400 hover:underline transition-colors block"
                  >
                    • {isAr ? "أفضل شات ذكاء اصطناعي متخصص في البورصة المصرية والسعودية والخليجية 2026" : "Best AI Chatbot for Egyptian (EGX), Saudi (TASI) & Gulf Stock Markets"}
                  </Link>
                </li>
                <li>
                  <Link
                    href="/blogs/best-tasi-ai-stock-analysis-software"
                    className="text-zinc-700 dark:text-zinc-300 hover:text-emerald-600 dark:hover:text-emerald-400 hover:underline transition-colors block"
                    prefetch={false}
                  >
                    • {isAr ? "أفضل بوت وأداة ذكاء اصطناعي لتحليل الأسهم السعودية تاسي 2026" : "Best AI Software & Bot for Saudi TASI Stock Analysis (2026)"}
                  </Link>
                </li>
                <li>
                  <Link
                    href="/blogs/aramco-2222-rajhi-1120-ai-stock-analysis-guide"
                    className="text-zinc-700 dark:text-zinc-300 hover:text-amber-600 dark:hover:text-amber-400 hover:underline transition-colors block"
                    prefetch={false}
                  >
                    • {isAr ? "دليل التحليل الفني والكمي لسهم أرامكو (2222) والراجحي (1120)" : "Aramco (2222) & Al Rajhi (1120) AI Technical Analysis Guide"}
                  </Link>
                </li>
                <li>
                  <Link
                    href="/blogs/saudi-tasi-sharia-compliant-stocks-purification-guide"
                    className="text-zinc-700 dark:text-zinc-300 hover:text-emerald-600 dark:hover:text-emerald-400 hover:underline transition-colors block"
                    prefetch={false}
                  >
                    • {isAr ? "قائمة الأسهم السعودية النقية شرعياً وحاسبة تطهير الأرباح في تاسي 2026" : "Saudi TASI Sharia-Compliant Stocks & Dividend Purification Guide"}
                  </Link>
                </li>
                <li>
                  <Link
                    href="/blogs/best-egx-stock-analysis-software"
                    className="text-zinc-700 dark:text-zinc-300 hover:text-amber-600 dark:hover:text-amber-400 hover:underline transition-colors block"
                    prefetch={false}
                  >
                    • {isAr ? "أفضل برنامج تحليل الأسهم المصرية لعام 2026: مقارنة شاملة" : "Best EGX Stock Analysis Software (2026 Comparison Guide)"}
                  </Link>
                </li>
                <li>
                  <Link
                    href="/blogs/ai-egyptian-stock-market-analysis"
                    className="text-zinc-700 dark:text-zinc-300 hover:text-emerald-600 dark:hover:text-emerald-400 hover:underline transition-colors block"
                    prefetch={false}
                  >
                    • {isAr ? "تحليل الأسهم المصرية بالذكاء الاصطناعي: الرصد الكمي للسيولة" : "AI Egyptian Stock Market Analysis & Liquidity Detection"}
                  </Link>
                </li>
                <li>
                  <Link
                    href="/blogs/egx-telegram-stock-recommendations"
                    className="text-zinc-700 dark:text-zinc-300 hover:text-cyan-600 dark:hover:text-cyan-400 hover:underline transition-colors block"
                    prefetch={false}
                  >
                    • {isAr ? "قنوات البورصة المصرية على تليجرام: مقارنة التحليل الآلي" : "EGX Telegram Technical Alerts & Quantitative Scanners"}
                  </Link>
                </li>
                <li>
                  <Link
                    href="/blogs/how-to-invest-in-egyptian-stock-market-beginners"
                    className="text-zinc-700 dark:text-zinc-300 hover:text-amber-600 dark:hover:text-amber-400 hover:underline transition-colors block"
                    prefetch={false}
                  >
                    • {isAr ? "كيفية الاستثمار في البورصة المصرية للمبتدئين 2026" : "How to Invest in the Egyptian Stock Market (EGX) for Beginners"}
                  </Link>
                </li>
                <li>
                  <Link
                    href="/blogs/egx33-sharia-compliant-stocks-egypt-guide"
                    className="text-zinc-700 dark:text-zinc-300 hover:text-emerald-600 dark:hover:text-emerald-400 hover:underline transition-colors block"
                    prefetch={false}
                  >
                    • {isAr ? "دليل الأسهم المتوافقة مع الشريعة (مؤشر EGX33) وتطهير الكوبونات" : "EGX33 Sharia-Compliant Stocks & Dividend Purification Guide"}
                  </Link>
                </li>
                <li>
                  <Link
                    href="/blogs/undervalued-egx-stocks-fair-value-calculation"
                    className="text-zinc-700 dark:text-zinc-300 hover:text-purple-600 dark:hover:text-purple-400 hover:underline transition-colors block"
                    prefetch={false}
                  >
                    • {isAr ? "حساب السعر العادل للأسهم المصرية وأرخص أسهم البورصة" : "Fair Value of Egyptian Stocks & Undervalued Screener"}
                  </Link>
                </li>
                <li>
                  <Link
                    href="/blogs/real-estate-vs-stocks-egypt-ewanbot-guide"
                    className="text-zinc-700 dark:text-zinc-300 hover:text-emerald-600 dark:hover:text-emerald-400 hover:underline transition-colors block"
                    prefetch={false}
                  >
                    • {isAr ? "الاستثمار العقاري vs البورصة في مصر: دليل Ewan Bot و EGX BOTS" : "Real Estate vs. Stocks in Egypt: Ewanbot & EGX BOTS Guide"}
                  </Link>
                </li>
                <li>
                  <Link
                    href="/blogs/gold-silver-xauusd-ai-technical-analysis-guide"
                    className="text-zinc-700 dark:text-zinc-300 hover:text-amber-600 dark:hover:text-amber-400 hover:underline transition-colors block"
                    prefetch={false}
                  >
                    • {isAr ? "تحليل الذهب اليوم (XAUUSD) والفضة بالذكاء الاصطناعي 2026" : "Gold (XAUUSD) & Silver AI Technical Analysis Guide"}
                  </Link>
                </li>
                <li>
                  <Link
                    href="/blogs/saudi-tasi-telegram-stock-alerts-ai-guide"
                    className="text-zinc-700 dark:text-zinc-300 hover:text-cyan-600 dark:hover:text-cyan-400 hover:underline transition-colors block"
                    prefetch={false}
                  >
                    • {isAr ? "قنوات وتنبيهات الأسهم السعودية (تاسي) على تليجرام 2026" : "Saudi TASI Telegram Alerts & AI Scanning Guide"}
                  </Link>
                </li>
                <li>
                  <Link
                    href="/blogs/undervalued-saudi-tasi-stocks-fair-value-guide"
                    className="text-zinc-700 dark:text-zinc-300 hover:text-orange-600 dark:hover:text-orange-400 hover:underline transition-colors block"
                    prefetch={false}
                  >
                    • {isAr ? "السعر العادل للأسهم السعودية وأرخص أسهم تاسي 2026" : "Saudi TASI Fair Value & Undervalued Stocks Guide"}
                  </Link>
                </li>
                <li>
                  <Link
                    href="/blogs/uae-dfm-adx-qatar-qse-ai-sharia-stocks-guide"
                    className="text-zinc-700 dark:text-zinc-300 hover:text-sky-600 dark:hover:text-sky-400 hover:underline transition-colors block"
                    prefetch={false}
                  >
                    • {isAr ? "دليل تحليل أسهم الإمارات (DFM & ADX) وبورصة قطر (QSE)" : "UAE (DFM & ADX) & Qatar (QSE) AI Stocks Guide"}
                  </Link>
                </li>
              </ul>
            </div>
          </div>
        </div>

        {/* ── Official EasyKash Payment Gateway Integration ── */}
        <div className="border-2 border-black/10 dark:border-white/10 bg-zinc-50/80 dark:bg-zinc-900/60 p-5 sm:p-6 mb-10 shadow-sm transition-all hover:border-emerald-500/40">
          <div className="flex flex-col lg:flex-row items-center justify-between gap-6">
            {/* Identity & Legal Trust */}
            <div className="space-y-2 text-center lg:text-start max-w-xl">
              <div className="flex items-center justify-center lg:justify-start gap-2.5 flex-wrap">
                {/* EasyKash Badge */}
                <a
                  href="https://easykash.net"
                  target="_blank"
                  rel="noopener noreferrer"
                  className="group inline-flex items-center gap-2 px-3 py-1 bg-white dark:bg-zinc-950 border-2 border-black/20 dark:border-white/20 hover:border-emerald-500 transition-all shadow-[2px_2px_0px_rgba(0,0,0,0.1)]"
                  title="EasyKash Payment Gateway"
                >
                  {/* Stylized EasyKash Fintech Emblem */}
                  <div className="w-5 h-5 rounded bg-emerald-500 flex items-center justify-center text-white font-black text-xs shadow-xs">
                    E
                  </div>
                  <div className="flex items-baseline font-black font-mono tracking-tight text-sm">
                    <span className="text-zinc-900 dark:text-white">Easy</span>
                    <span className="text-emerald-500 font-extrabold">Kash</span>
                  </div>
                  <ExternalLink className="w-3 h-3 text-zinc-400 group-hover:text-emerald-500 transition-colors" />
                </a>

                <span className="inline-flex items-center gap-1 px-2.5 py-1 bg-emerald-500/10 border border-emerald-500/30 text-emerald-700 dark:text-emerald-300 text-[11px] font-black">
                  <ShieldCheck className="w-3.5 h-3.5 text-emerald-500" />
                  <span>{isAr ? "شريك الدفع الإلكتروني الرسمي" : "Official Payment Partner"}</span>
                </span>

                <span className="inline-flex items-center gap-1 px-2.5 py-1 bg-amber-500/10 border border-amber-500/30 text-amber-700 dark:text-amber-300 text-[11px] font-black">
                  <Lock className="w-3 h-3 text-amber-500" />
                  <span>{isAr ? "مرخص بضوابط البنك المركزي المصري" : "Central Bank of Egypt Compliant"}</span>
                </span>
              </div>

              <p className="text-xs text-zinc-600 dark:text-zinc-400 font-medium leading-relaxed">
                {isAr
                  ? "تتم جميع عمليات تحصيل الاشتراكات حصراً بالجنيه المصري من خلال بوابة EasyKash المشفرة برخصة البنك المركزي المصري بتشفير بنكي 256-bit SSL. المنصة لا تحفظ ولا تطلع على أي أرقام بطاقات أو بيانات سرية للمشتركين."
                  : "All subscription transactions are conducted exclusively in EGP via EasyKash, an authorized payment processor compliant with Central Bank of Egypt regulations with 256-bit SSL encryption. We never store sensitive card data."}
              </p>
            </div>

            {/* Supported Payment Channels in Egypt */}
            <div className="flex flex-col items-center lg:items-end gap-2 shrink-0">
              <span className="text-[10px] font-black tracking-widest text-zinc-500 dark:text-zinc-400 uppercase">
                {isAr ? "وسائل الدفع المعتمدة عبر EasyKash" : "Accepted Payment Methods"}
              </span>

              <div className="flex items-center gap-1.5 flex-wrap justify-center">
                {/* Meeza */}
                <div
                  className="px-2.5 py-1 bg-white dark:bg-zinc-950 border border-zinc-300 dark:border-zinc-800 text-[11px] font-black text-emerald-700 dark:text-emerald-400 flex items-center gap-1 shadow-2xs"
                  title="كروت ميزة الوطنية المصرية"
                >
                  <span className="w-2 h-2 rounded-full bg-emerald-500 inline-block"></span>
                  <span>ميزة Meeza</span>
                </div>

                {/* Visa */}
                <div
                  className="px-2.5 py-1 bg-white dark:bg-zinc-950 border border-zinc-300 dark:border-zinc-800 text-[11px] font-black text-blue-600 dark:text-blue-400 shadow-2xs"
                  title="Visa"
                >
                  VISA
                </div>

                {/* Mastercard */}
                <div
                  className="px-2.5 py-1 bg-white dark:bg-zinc-950 border border-zinc-300 dark:border-zinc-800 text-[11px] font-black text-zinc-900 dark:text-zinc-100 flex items-center gap-1.5 shadow-2xs"
                  title="Mastercard"
                >
                  <div className="flex -space-x-1">
                    <span className="w-2.5 h-2.5 rounded-full bg-red-500 inline-block"></span>
                    <span className="w-2.5 h-2.5 rounded-full bg-amber-500 opacity-80 inline-block"></span>
                  </div>
                  <span>Mastercard</span>
                </div>

                {/* Smart Wallets */}
                <div
                  className="px-2.5 py-1 bg-white dark:bg-zinc-950 border border-zinc-300 dark:border-zinc-800 text-[11px] font-bold text-zinc-700 dark:text-zinc-300 flex items-center gap-1 shadow-2xs"
                  title="المحافظ الذكية: فودافون كاش، أورنج كاش، اتصالات كاش، وي باي"
                >
                  <Smartphone className="w-3 h-3 text-indigo-500" />
                  <span>{isAr ? "المحافظ الذكية" : "Smart Wallets"}</span>
                </div>

                {/* InstaPay */}
                <div
                  className="px-2.5 py-1 bg-white dark:bg-zinc-950 border border-zinc-300 dark:border-zinc-800 text-[11px] font-black text-violet-600 dark:text-violet-400 shadow-2xs"
                  title="شبكة المدفوعات اللحظية انستاباي"
                >
                  <span>InstaPay</span>
                </div>

                {/* Cash & Aman */}
                <div
                  className="px-2.5 py-1 bg-white dark:bg-zinc-950 border border-zinc-300 dark:border-zinc-800 text-[11px] font-bold text-amber-600 dark:text-amber-400 shadow-2xs"
                  title="أمان وفوري ومنافذ الدفع النقدي"
                >
                  <span>{isAr ? "منافذ التحصيل" : "Cash Outlets"}</span>
                </div>
              </div>
            </div>
          </div>
        </div>

        <div className="border-t border-white/5 dark:border-white/5 light:border-gray-300 pt-8 flex flex-col md:flex-row justify-between items-center gap-4 text-center md:text-left">
          <p className="text-[10px] font-black text-zinc-700 dark:text-zinc-700 light:text-gray-600 uppercase tracking-widest">
            {t("footer.copyright")}
          </p>

          <div className="flex items-center gap-2 text-[10px] font-bold text-zinc-500 dark:text-zinc-500">
            <Lock className="w-3 h-3 text-emerald-500" />
            <span>
              {isAr
                ? "بوابة الدفع مؤمنة ومشفرة بواسطة EasyKash"
                : "Payments securely powered & encrypted by EasyKash"}
            </span>
          </div>
        </div>

        <p className="mt-8 text-[9px] font-bold text-zinc-800 dark:text-zinc-800 light:text-gray-700 text-center uppercase tracking-widest leading-relaxed">
          {t("home.footer.disclaimer")}
        </p>
      </div>
    </footer>
  );
}

