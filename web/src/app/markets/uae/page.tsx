import { Metadata } from "next";
import { getPublicGccMetalsDirectoryWithPrices } from "@/lib/seo/stock-directory";
import MarketDirectoryPage from "@/components/seo/MarketDirectoryPage";

export const preferredRegion = "fra1";
export const revalidate = 604800;

export const metadata: Metadata = {
  title: { absolute: "دليل أسهم الإمارات (سوق دبي DFM وسوق أبوظبي ADX) والتحليل الفني بالذكاء الاصطناعي" },
  description:
    "تصفح أسعار أسهم سوق دبي المالي (DFM) وسوق أبوظبي للأوراق المالية (ADX) مثل إعمار والدار وأدنوك وبنك أبوظبي الأول مع مؤشرات RSI والدعم والمقاومة وتحليل الشات بوت AI.",
  keywords: [
    "أسهم الإمارات",
    "سوق دبي المالي DFM",
    "سوق أبوظبي للأوراق المالية ADX",
    "سهم إعمار العقارية EMAAR",
    "سهم الدار العقارية ALDAR",
    "أسهم أدنوك",
    "تحليل الأسهم الإماراتية بالذكاء الاصطناعي",
    "EGX BOTS",
  ],
  alternates: { canonical: "https://egxbots.com/markets/uae" },
  openGraph: {
    title: "دليل أسهم الإمارات (سوق دبي DFM وسوق أبوظبي ADX) | EGX BOTS",
    description: "أسعار ومؤشرات أسهم دبي وأبوظبي محدثة يومياً مع تحليل الذكاء الاصطناعي ومستويات الدعم والمقاومة.",
    type: "website",
    url: "https://egxbots.com/markets/uae",
    images: [{ url: "https://egxbots.com/opengraph-image.png", width: 1200, height: 630, alt: "أسهم الإمارات DFM & ADX" }],
  },
  twitter: {
    card: "summary_large_image",
    title: "دليل أسهم الإمارات (دبي DFM وأبوظبي ADX) | EGX BOTS",
    description: "أسعار ومؤشرات أسهم دبي وأبوظبي محدثة يومياً مع تحليل الذكاء الاصطناعي ومستويات الدعم والمقاومة.",
    images: ["https://egxbots.com/opengraph-image.png"],
  },
};

export default async function UaeMarketPage() {
  const all = await getPublicGccMetalsDirectoryWithPrices();
  const items = all.filter((s) => s.exchange === "DFM" || s.exchange === "ADX");

  return (
    <MarketDirectoryPage
      canonicalUrl="https://egxbots.com/markets/uae"
      badge="🇦🇪 سوق دبي المالي (DFM) وسوق أبوظبي (ADX)"
      title="دليل أسهم الإمارات (دبي وأبوظبي) بالذكاء الاصطناعي"
      subtitle="دليل أسهم دبي وأبوظبي مثل إعمار والدار وأدنوك وبنك أبوظبي الأول. قارن آخر أسعار ومؤشرات محفوظة بالدرهم الإماراتي، وراجع تاريخ كل سهم؛ البيانات ليست أسعارًا لحظية."
      currencyLabel="د.إ"
      items={items}
      otherMarketLinks={[
        { href: "/markets/qatar", label: "🇶🇦 بورصة قطر (QSE)" },
        { href: "/markets/saudi", label: "🇸🇦 الأسهم السعودية" },
        { href: "/dividends/uae", label: "توزيعات أسهم الإمارات" },
        { href: "/blogs/uae-dfm-adx-qatar-qse-ai-sharia-stocks-guide", label: "دليل التحليل والشرعي للأسهم الخليجية" },
        { href: "/markets/gold-silver", label: "🥇 الذهب والفضة" },
        { href: "/stocks", label: "🇪🇬🇸🇦 مصر والسعودية" },
      ]}
      faqs={[
        {
          q: "ما هي الأسواق الإماراتية المدعومة في EGX BOTS؟",
          a: "يغطي الدليل سوق دبي المالي (DFM) وسوق أبوظبي للأوراق المالية (ADX). تختلف التغطية والتواريخ بين الأسهم؛ راجع الرمز والسوق وتاريخ السعر الظاهر بدل افتراض تحديث جميع الشركات معًا.",
        },
        {
          q: "هل يمكنني تحليل أي سهم إماراتي عبر الشات بوت؟",
          a: "نعم، يمكنك سؤال الشات بوت ARTORO مباشرة بالعربية أو الإنجليزية عن أي سهم إماراتي (مثل إعمار أو الدار أو أدنوك للغاز) للحصول على الدعم والمقاومة ومؤشرات RSI وMACD.",
        },
      ]}
    />
  );
}
