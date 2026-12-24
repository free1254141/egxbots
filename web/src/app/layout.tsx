import "./globals.css";
import type { ReactNode } from "react";
import { Suspense } from "react";
import Providers from "@/app/providers";
import Header from "@/components/Header";
import ArtoroAutoUpdate from "@/components/ArtoroAutoUpdate";
import MobileBottomNav from "@/components/MobileBottomNav";
import Footer from "@/components/Footer";
import ChatWidget from "@/components/ChatWidget";
import SupportChatWidget from "@/components/SupportChatWidget";
import PwaInstallPrompt from "@/components/PwaInstallPrompt";
import TrialJourneyCard from "@/components/TrialJourneyCard";
import TrialSuccessModal from "@/components/TrialSuccessModal";
import MarketWelcomeDialog from "@/components/MarketWelcomeDialog";
import TelegramOnboardingDialog from "@/components/TelegramOnboardingDialog";
import { Analytics } from "@vercel/analytics/react";
import type { Metadata, Viewport } from "next";

export const viewport: Viewport = {
  themeColor: "#09090b",
  width: "device-width",
  initialScale: 1,
  maximumScale: 5,
  viewportFit: "cover",
  // Shrink the layout viewport when the on-screen keyboard opens so
  // full-screen mobile forms (add holding) keep fields + save visible.
  interactiveWidget: "resizes-content",
};

export const metadata: Metadata = {
  metadataBase: new URL('https://egxbots.com'),
  alternates: {
    canonical: 'https://egxbots.com',
  },
  title: {
    default: "EGX BOTS | شات الذكاء الاصطناعي وتحليل الأسهم المصرية والسعودية والخليجية (EGX & TASI)",
    template: "%s | EGX BOTS"
  },
  description: "منصة وشات الذكاء الاصطناعي ARTORO على egxbots.com: أفضل شات بوت متخصص في تحليل أسهم البورصة المصرية (EGX)، السوق السعودي (تداول تاسي TASI)، أسهم الإمارات (DFM & ADX)، بورصة قطر (QSE)، والذهب (XAUUSD) بالدعم والمقاومة والسعر العادل والشرعية.",
  keywords: [
    "EGX BOTS",
    "egxbots",
    "egxbots.com",
    "ARTORO AI",
    "أفضل شات ذكاء اصطناعي للبورصة المصرية",
    "احسن شات ذكاء اصطناعي متخصص في البورصة المصرية او الخليجية",
    "شات ذكاء اصطناعي للأسهم السعودية تاسي",
    "شات بوت تحليل الأسهم الخليجية",
    "egx bot",
    "egx bots",
    "egx ai analyzer",
    "تحليل الأسهم المصرية بالذكاء الاصطناعي",
    "محلل الأسهم المصرية بالذكاء الاصطناعي",
    "تحليل الأسهم السعودية بالذكاء الاصطناعي",
    "توصيات تاسي",
    "سهم أرامكو 2222",
    "سهم الراجحي 1120",
    "تداول السعودية",
    "السوق السعودي تاسي TASI",
    "أسهم الإمارات دبي وأبوظبي DFM ADX",
    "بورصة قطر QSE",
    "أفضل برنامج تحليل الأسهم المصرية والسعودية",
    "بوت تحليل الاسهم",
    "إي جي إكس بوتس",
    "البورصة المصرية",
    "EGX",
    "TASI",
    "ذكاء اصطناعي",
    "تحليل أسهم",
    "ماسح البورصة المصرية والسعودية",
    "مؤشرات البورصة المصرية وتاسي",
    "تداول آلي",
    "إشارات تداول",
    "شات بوت ذكي",
    "AI Chatbot",
    "مساعد ذكي للبورصة"
  ],
  authors: [{ name: "EGX BOTS Team" }],
  creator: "EGX BOTS",
  openGraph: {
    type: "website",
    locale: "ar_AR",
    alternateLocale: ["ar_SA", "ar_AE", "ar_QA", "ar_KW", "ar_EG"],
    url: "https://egxbots.com",
    title: "EGX BOTS | تحليل الأسهم المصرية والسعودية (EGX & TASI) بالذكاء الاصطناعي",
    description: "منصة EGX BOTS لتحليل أسهم البورصة المصرية (EGX) والسوق السعودي تداول (TASI) بالذكاء الاصطناعي: رادار الصفقات، تقييمات AI Score، المحاكاة التاريخية، ومستويات الدعم والمقاومة.",
    siteName: "EGX BOTS",
    images: [
      {
        url: "https://egxbots.com/opengraph-image.png",
        secureUrl: "https://egxbots.com/opengraph-image.png",
        width: 1200,
        height: 630,
        type: "image/png",
        alt: "EGX BOTS - منصة تحليل الأسهم المصرية والسعودية بالذكاء الاصطناعي",
      },
    ],
  },
  twitter: {
    card: "summary_large_image",
    title: "EGX BOTS | EGX & Saudi TASI AI Stock Analyzer | محلل الأسهم المصرية والسعودية",
    description: "Advanced AI Stock Analyzer for the Egyptian Exchange (EGX) and Saudi Tadawul (TASI) with technical scanning, daily AI scores, backtests, and AI chatbot.",
    images: ["https://egxbots.com/dashboard_preview.png"],
  },
  manifest: "/manifest.json",
  appleWebApp: {
    capable: true,
    statusBarStyle: "black-translucent",
    title: "ARTORO",
  },
  icons: {
    icon: [
      { url: "/favicon_io/favicon.ico", type: "image/x-icon" },
      { url: "/favicon_io/favicon-32x32.png", type: "image/png", sizes: "32x32" },
      { url: "/favicon_io/favicon-16x16.png", type: "image/png", sizes: "16x16" }
    ],
    shortcut: "/favicon_io/favicon.ico",
    apple: "/favicon_io/apple-touch-icon.png",
  },
  robots: {
    index: true,
    follow: true,
    googleBot: {
      index: true,
      follow: true,
      'max-video-preview': -1,
      'max-image-preview': 'large',
      'max-snippet': -1,
    },
  },
  verification: {
    other: {
      'msvalidate.01': '0A096C457F5CBA6563B74FAF4EBB0F47',
    },
  },
};

export default function RootLayout({
  children,
}: Readonly<{
  children: ReactNode;
}>) {
  return (
    <html lang="ar" dir="ltr" suppressHydrationWarning>
      <head>
        {/* ARTORO bridge port capture, before hydration: Chrome Custom Tabs
            posts the only MessagePort in an empty window message as soon as
            the channel opens, which can precede React mounting its listener
            (slow phones, cached HTML). Queue every port-carrying message;
            ArtoroNativeBridge drains this on mount and validates origin. */}
        <script
          dangerouslySetInnerHTML={{
            __html: `
              (function() {
                try {
                  window.__artoroBridgeQueue = window.__artoroBridgeQueue || [];
                  window.addEventListener('message', function(e) {
                    try {
                      if (e.ports && e.ports[0]) {
                        window.__artoroBridgeQueue.push({ origin: e.origin, data: e.data, port: e.ports[0] });
                      }
                    } catch (err) {}
                  });
                } catch (e) {}
              })();
            `,
          }}
        />
        {/* Google Tag (GTM / Google Ads) */}
        <script async src="https://www.googletagmanager.com/gtm.js?id=GTM-532ZRZ68" />
        <script
          dangerouslySetInnerHTML={{
            __html: `
              window.dataLayer = window.dataLayer || [];
              function gtag(){dataLayer.push(arguments);}
              gtag('js', new Date());
            `,
          }}
        />
        {/* Hide the website footer inside the Android app / Android browsers before first paint. */}
        <script
          dangerouslySetInnerHTML={{
            __html: `
              (function() {
                try {
                  const ua = navigator.userAgent || '';
                  const ref = document.referrer || '';
                  const q = window.location.search || '';
                  var isCrawler = /bot|googlebot|crawler|spider|bingbot|yandex|duckduckbot|slurp|lighthouse|pagespeed/i.test(ua);
                  if (!isCrawler && (/Android/i.test(ua) || ref.indexOf('android-app://com.egxbots.artoro') === 0 || /[?&]source=twa(?:&|$)/.test(q))) {
                    document.documentElement.classList.add('artoro-android');
                  }
                } catch (e) {}
              })();
            `,
          }}
        />
        <style>{`html.artoro-android .app-footer-surface { display: none !important; }`}</style>
        {/* No landing flash for returning signed-in phones: the local hint
            (set after a verified sign-in, cleared on sign-out) hides the
            marketing landing in the server HTML before first paint, so the
            phone home is what shows while auth restores. Hint only — no
            account data is stored or shown from it. */}
        <script
          dangerouslySetInnerHTML={{
            __html: `
              (function() {
                try {
                  if (window.location.pathname !== '/') return;
                  if (localStorage.getItem('artoro:mobile-home-hint') !== '1') return;
                  var phone = window.matchMedia('(max-width: 767px)').matches ||
                    /Android/i.test(navigator.userAgent || '') ||
                    (document.referrer || '').indexOf('android-app://com.egxbots.artoro') === 0;
                  if (phone) document.documentElement.classList.add('artoro-mobile-home-hint');
                } catch (e) {}
              })();
            `,
          }}
        />
        <style>{`[data-mobile-home-skeleton] { display: none; } html.artoro-mobile-home-hint [data-mobile-landing], html.artoro-mobile-home-hint .app-footer-surface { display: none !important; } html.artoro-mobile-home-hint [data-mobile-home-skeleton] { display: block; }`}</style>
        {/* Script to prevent FOUC (Flash of Unstyled Content) */}
        <script
          dangerouslySetInnerHTML={{
            __html: `
              (function() {
                try {
                  const saved = localStorage.getItem('theme');
                  const preferred = window.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark';
                  const theme = saved || preferred;
                  
                  if (theme === 'light') {
                    document.documentElement.classList.remove('dark');
                    document.documentElement.classList.add('light');
                  } else {
                    document.documentElement.classList.remove('light');
                    document.documentElement.classList.add('dark');
                  }
                } catch (e) {}
              })();
            `,
          }}
        />
      </head>
      <body className="app-shell antialiased selection:dark:bg-blue-500/30 selection:light:bg-blue-300/30">
        <noscript>
          <iframe
            src="https://www.googletagmanager.com/ns.html?id=GTM-532ZRZ68"
            height="0"
            width="0"
            style={{ display: "none", visibility: "hidden" }}
          />
        </noscript>
        <Providers>
          <Suspense fallback={null}><ArtoroAutoUpdate /></Suspense>
          <Suspense fallback={null}><MobileBottomNav /></Suspense>
          <Suspense fallback={null}><Header /></Suspense>
          <main id="main-content" className="app-content-shell w-full pt-[var(--header-offset,88px)] pb-12 px-3 sm:px-6 md:px-8 mx-auto max-w-[1800px]">
            <Suspense fallback={null}><TrialJourneyCard /></Suspense>
            {children}
          </main>
          <Footer />
          <ChatWidget />
          <SupportChatWidget />
          <PwaInstallPrompt />
          <TrialSuccessModal />
          <MarketWelcomeDialog />
          <TelegramOnboardingDialog />
          <Analytics />
        </Providers>
      </body>
    </html>
  );
}
