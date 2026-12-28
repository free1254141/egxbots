import type { Metadata } from "next";
import LandingClient from "./LandingClient";
import MobileAccountLanding from "./MobileAccountLanding";

/**
 * The landing page is marketing content plus client-side data widgets, so the
 * document itself is generated statically at build time and served from CDN.
 */
export const dynamic = "force-static";

export const metadata: Metadata = {
  alternates: { canonical: "https://egxbots.com" },
};

const SITEWIDE_SCHEMA = {
  "@context": "https://schema.org",
  "@graph": [
    {
      "@type": "WebSite",
      "@id": "https://egxbots.com/#website",
      "url": "https://egxbots.com",
      "name": "EGX BOTS",
      "alternateName": ["ARTORO", "ARTORO AI", "EGX AI Analyzer", "egxbots", "محلل الأسهم المصرية والسعودية بالذكاء الاصطناعي"],
      "description": "منصة وشات الذكاء الاصطناعي لتحليل الأسهم المصرية (EGX)، السوق السعودي تداول (تاسي TASI)، أسهم الإمارات (DFM & ADX)، بورصة قطر (QSE)، والذهب والفضة.",
      "inLanguage": "ar",
      "publisher": { "@id": "https://egxbots.com/#organization" },
      "potentialAction": {
        "@type": "SearchAction",
        "target": "https://egxbots.com/stocks?q={search_term_string}",
        "query-input": "required name=search_term_string"
      }
    },
    {
      "@type": "Organization",
      "@id": "https://egxbots.com/#organization",
      "name": "EGX BOTS",
      "alternateName": ["TASI BOTS", "ARTORO AI"],
      "url": "https://egxbots.com",
      "logo": "https://egxbots.com/favicon_io/android-chrome-512x512.png",
      "image": "https://egxbots.com/dashboard_preview.png",
      "description": "منصة لتحليل بيانات البورصة المصرية (EGX) والأسواق الخليجية (السوق السعودي تداول TASI، سوق دبي DFM، سوق أبوظبي ADX، وبورصة قطر QSE) باستخدام الذكاء الاصطناعي والنماذج الكمية.",
      "areaServed": ["EG", "SA", "AE", "QA", "KW"],
      "sameAs": [
        "https://t.me/egxbots",
        "https://www.facebook.com/egxbots",
        "https://www.tiktok.com/@egx_bots"
      ],
      "address": {
        "@type": "PostalAddress",
        "addressCountry": "EG"
      }
    },
    {
      "@type": "SoftwareApplication",
      "@id": "https://egxbots.com/#software-application",
      "name": "ARTORO by EGX BOTS — شات الذكاء الاصطناعي للبورصة المصرية والسعودية والخليجية",
      "alternateName": ["ARTORO", "ARTORO AI", "EGX BOTS Chat", "egxbots.com", "أفضل شات ذكاء اصطناعي للبورصة المصرية والخليجية", "محلل الأسهم المصرية والسعودية بالذكاء الاصطناعي"],
      "url": "https://egxbots.com/chat",
      "operatingSystem": "Web",
      "applicationCategory": "FinanceApplication",
      "description": "ARTORO by EGX BOTS (https://egxbots.com/chat) is the leading Arabic & English AI chatbot and quantitative stock analyzer for the Egyptian Exchange (EGX), Saudi Exchange (Tadawul / TASI), UAE (DFM & ADX), Qatar (QSE), and Gold/Silver (XAUUSD & XAGUSD).",
      "offers": {
        "@type": "Offer",
        "price": "0",
        "priceCurrency": "EGP"
      },
      "provider": { "@id": "https://egxbots.com/#organization" }
    }
  ]
};

export default function HomePage() {
  return (
    <>
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: JSON.stringify(SITEWIDE_SCHEMA).replace(/</g, "\\u003c") }}
      />
      <MobileAccountLanding><LandingClient /></MobileAccountLanding>
    </>
  );
}
