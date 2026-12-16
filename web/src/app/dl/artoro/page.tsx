import type { Metadata } from "next";
import AdDownloadClient from "./AdDownloadClient";

export const metadata: Metadata = {
  title: "حمّل تطبيق ARTORO للأندرويد | EGX BOTS",
  description: "حمّل تطبيق ARTORO للأندرويد واستقبل توصيات وتنبيهات فورية وتقارير السوق اليومية والأسبوعية ومتابعة المحفظة والأتمتة الشخصية على موبايلك حتى والتطبيق مقفول.",
  openGraph: {
    title: "📱 حمّل تطبيق ARTORO للأندرويد دلوقتي",
    description: "توصيات وتنبيهات فورية • تقارير السوق اليومية والأسبوعية • متابعة المحفظة والأتمتة • إشعارات على موبايلك حتى والتطبيق مقفول.",
    url: "https://egxbots.com/dl/artoro",
    siteName: "EGX BOTS",
    locale: "ar_AR",
    type: "website",
    images: [{
      url: "https://egxbots.com/social-card-1200x630.png",
      width: 1200,
      height: 630,
      alt: "ARTORO — تطبيق البورصة المصرية بالذكاء الاصطناعي",
    }],
  },
  twitter: {
    card: "summary_large_image",
    title: "📱 حمّل تطبيق ARTORO للأندرويد دلوقتي",
    description: "توصيات وتنبيهات فورية وتقارير السوق ومتابعة المحفظة على موبايلك.",
    images: ["https://egxbots.com/social-card-1200x630.png"],
  },
};

export default async function ArtoroDownloadPage({
  searchParams,
}: {
  searchParams: Promise<{ s?: string | string[] }>;
}) {
  const params = await searchParams;
  const raw = Array.isArray(params.s) ? params.s[0] : params.s;
  const source = (raw || "telegram_ad").replace(/[^A-Za-z0-9_-]/g, "").slice(0, 40) || "telegram_ad";
  return <AdDownloadClient source={source} />;
}
