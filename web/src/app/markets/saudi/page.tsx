import type { Metadata } from "next";
import { getPublicTasiStockDirectory } from "@/lib/seo/stock-directory";
import MarketDirectoryPage from "@/components/seo/MarketDirectoryPage";

export const preferredRegion = "fra1";
export const revalidate = 86400;
const url = "https://egxbots.com/markets/saudi";
const title = "اسعار الاسهم السعودية اليوم | دليل أسهم تداول (TASI) والتحليل الفني | EGX BOTS";
const description = "استعرض شركات السوق السعودي تداول بالاسم والرمز، مثل أرامكو والراجحي وسابك وSTC، وافتح بيانات كل سهم ومؤشراته وتاريخ تحديثها. بيانات بحثية وليست أسعارًا لحظية أو توصية استثمارية.";
export const metadata: Metadata = {
  title: { absolute: title }, description,
  alternates: { canonical: url },
  openGraph: { title, description, url, type: "website" },
  twitter: { card: "summary_large_image", title, description },
};
export default async function SaudiMarketPage() {
  const items = await getPublicTasiStockDirectory();
  return <MarketDirectoryPage canonicalUrl={url} badge="🇸🇦 السوق السعودي · تداول TASI"
    title="دليل الأسهم السعودية (تداول / تاسي)" subtitle={description}
    currencyLabel="ر.س" items={items}
    otherMarketLinks={[
      { href: "/markets/uae", label: "أسهم الإمارات" },
      { href: "/markets/qatar", label: "أسهم قطر" },
      { href: "/dividends/tasi", label: "توزيعات الأسهم السعودية" },
      { href: "/blogs/saudi-tasi-sharia-compliant-stocks-purification-guide", label: "الشرعي والتطهير في السوق السعودي" },
      { href: "/blogs/best-tasi-ai-stock-analysis-software", label: "دليل أدوات التحليل السعودي" },
    ]}
    faqs={[
      { q: "كيف أبحث عن سهم سعودي؟", a: "اختر الشركة من الدليل أو ابحث في الموقع بالاسم أو رمز تداول، مثل أرامكو 2222 والراجحي 1120. صفحة السهم تعرض البيانات المتاحة وتاريخها." },
      { q: "هل الأسعار والتحليل لحظيان؟", a: "لا. تُعرض آخر بيانات محفوظة متاحة، وقد يختلف تاريخ التحديث بين الأسهم. راجع تاريخ السعر قبل المقارنة أو اتخاذ قرار." },
      { q: "ما معنى RSI والدعم والمقاومة؟", a: "RSI مقياس زخم، والدعم والمقاومة مستويات حسابية مستخرجة من التاريخ السعري. هي أدوات بحثية وليست ضمانًا للاتجاه القادم أو توصية شراء وبيع." },
    ]} />;
}
