import { getPublicStockSnapshot, getPublicStockPageBundle } from "@/lib/seo/stock-snapshot";
import { notFound, permanentRedirect } from "next/navigation";
import StockDetailClient from "./StockDetailClient";
import { Metadata } from "next";
import {
  getPublicStockDirectory,
  getPublicStockDirectoryWeekly,
  getPublicTasiStockDirectoryWeekly,
  getPublicGccMetalsDirectoryWeekly,
} from "@/lib/seo/stock-directory";
import { resolvePublicStockSlugs, seoStockCurrency, selectStockLinks } from "@/lib/seo/sitemap-entries";
import { getCanonicalStockName } from "@/lib/ai/stock-names";
import { SAUDI_STOCK_NAMES_AR, isSaudiSymbol } from "@/lib/saudi-stocks";
import type { MarketMode } from "@/lib/supabase/route-data";
import { formatStockPrice } from "@/lib/market/format-price";

// Pin to Frankfurt so every ISR render shares the same market-query-cache
// KV namespace. Without this, Vercel routes /stocks/* to the edge region
// closest to the visitor (iad1, sfo1...) and each region cold-fills Supabase
// independently -- wasting CPU and multiplying DB reads for identical data.
export const preferredRegion = "fra1";

// Stock price and technical data is invalidated on-demand via POST /api/revalidate
// after each trading day's pipeline finishes. A 7-day (604800s) ISR TTL prevents
// cache expiration across Thursday->Sunday weekends and multi-day holidays.
export const revalidate = 604800;

// Complete Egyptian stock exchange symbol directory for 100% pre-rendering at build time.
// Pre-render canonical slugs only; legacy casing and Saudi suffixes redirect.
const ALL_FALLBACK_EGX_SYMBOLS = [
  "aalr","abuk","acamd","acap","acgc","acro","actf","adci","adib","adpc","adri","afdi","afmc","agig","aidc","aih","aind","aivcb","ajwa","alcn","alex","alra","alum","amer","ames","amia","amii","amoc","ampi","anfi","appc","apsw","arab","arcc","areh","areha","arva","ascm","aspi","atlc","atqa","auto","axph","bcap","bidi","bigp","binv","bioc","bony","btfh","caed","cana","ccap","ccrs","cefm","cera","cfgh","cich","cieb","cilb","cira","cirf","clho","cnfn","comi","copr","cosg","cpci","cpme","crst","csag","daph","dcrc","dein","dgtz","domt","dscw","dtpp","ealr","easb","east","ebsc","ecap","edbm","edfm","eeii","efic","efid","efih","egal","egas","egbe","egch","egref","egsa","egts","ehdr","eitp","ekhoa","elec","elka","elna","elsh","elwa","emfd","engc","eosb","epco","eppk","esrs","etel","etrs","expa","fait","faita","fcmd","ferc","fire","fnar","ftns","fwry","gbco","gdwa","ggcc","ggrn","gihd","gmci","gour","gpim","gppl","grca","gssc","gtex","gthe","gtwl","hbco","hdbk","heli","hrho","ibct","icfc","icid","icle","idre","ieec","ifap","ineg","infi","irax","iron","isma","ismq","isph","jufo","kabo","kasabf","kora","krdi","kwin","kzpc","lcsw","luts","maal","masr","matd","mbeg","mbsc","mcqe","mcro","medp","megm","mena","mepa","mfpc","mfsc","mhot","mich","mils","miph","mkit","moed","moil","moin","mosc","mpci","mpco","mprc","mtie","naho","napr","nare","nbke","nccw","ncgc","ndrl","neda","nhps","ninh","niph","obri","ocdi","ocph","odin","ofh","oih","olfi","oras","orhd","ormt","orwe","pach","phar","phdc","phgc","phtv","pioh","poul","prcl","prdc","prmh","qnba","qnbe","racc","rakt","raya","rkaz","rmda","roto","rrei","rtvc","rubx","saib","saud","scem","scfm","scts","sdti","seig","seiga","simo","sipc","skpc","smfr","smpp","snfc","spht","spin","spmd","srwa","sugr","svce","swdy","talm","tanm","taqa","tmgh","tora","trto","twsa","tycn","uasg","ubee","uefm","uegc","unip","unit","upms","utop","valu","vert","vlmr","vlmra","wcdf","wkol","zeot","zmid"
];

export async function generateStaticParams() {
  const [egxResult, tasiResult, gccResult] = await Promise.allSettled([
    getPublicStockDirectoryWeekly(),
    getPublicTasiStockDirectoryWeekly(),
    getPublicGccMetalsDirectoryWeekly(),
  ]);
  const egx = egxResult.status === "fulfilled" && Array.isArray(egxResult.value) ? egxResult.value : [];
  const tasi = tasiResult.status === "fulfilled" && Array.isArray(tasiResult.value) ? tasiResult.value : [];
  const gcc = gccResult.status === "fulfilled" && Array.isArray(gccResult.value) ? gccResult.value : [];
  if (egxResult.status === "rejected") console.warn("[stocks] Failed to load EGX directory for static params:", egxResult.reason);
  if (tasiResult.status === "rejected") console.warn("[stocks] Failed to load TASI directory for static params:", tasiResult.reason);

  const entries = resolvePublicStockSlugs(
    [...egx, ...ALL_FALLBACK_EGX_SYMBOLS.map(symbol => ({ symbol }))],
    [...tasi, ...Object.keys(SAUDI_STOCK_NAMES_AR).map(symbol => ({ symbol }))],
    gcc,
  );
  const slugs = new Set(entries.map(entry => entry.slug));
  slugs.add("adib.adx");
  slugs.add("taqa.adx");
  return [...slugs].map(symbol => ({ symbol }));
}

interface PageProps {
  params: Promise<{
    symbol: string;
  }>;
}

function resolveSymbolAndMarket(rawSymbol: string): {
  cleanSymbol: string;
  marketMode: MarketMode;
  explicitExchange?: "DFM" | "ADX" | "QSE" | "COMMODITIES";
} {
  const upper = rawSymbol.toUpperCase();
  const gccMatch = upper.match(/^([A-Z0-9._-]+)\.(DFM|ADX|QSE|COMMODITIES)$/i);
  if (gccMatch) {
    const ex = gccMatch[2].toUpperCase() as "DFM" | "ADX" | "QSE" | "COMMODITIES";
    const mode: MarketMode = ex === "QSE" ? "qatar" : "uae";
    return {
      cleanSymbol: gccMatch[1],
      marketMode: mode,
      explicitExchange: ex,
    };
  }
  const stripped = upper.replace(/\.(SR|SA|TADAWUL)$/i, "");
  const saudi = isSaudiSymbol(upper) || /^\d{4}$/.test(stripped);
  return {
    cleanSymbol: saudi ? stripped : upper,
    marketMode: saudi ? "tasi" : "egx",
  };
}

// Generate dynamic metadata for SEO search indexers
export async function generateMetadata({ params }: PageProps): Promise<Metadata> {
  const raw = (await params).symbol;
  const { cleanSymbol: symbol, marketMode, explicitExchange } = resolveSymbolAndMarket(raw);
  const canonicalSlug = explicitExchange
    ? `${symbol.toLowerCase()}.${explicitExchange.toLowerCase()}`
    : symbol.toLowerCase();
  // Aliases resolve to the same URL before doing any stock-data fetch.
  if (raw !== canonicalSlug) {
    return { alternates: { canonical: `https://egxbots.com/stocks/${canonicalSlug}` } };
  }
  const isSaudi = marketMode === "tasi";
  const { snapshot } = typeof getPublicStockPageBundle === "function"
    ? await getPublicStockPageBundle(symbol, marketMode, explicitExchange)
    : { snapshot: await getPublicStockSnapshot(symbol, marketMode, explicitExchange) };
  if (!snapshot.fundamentals && !snapshot.latestPrice) notFound();
  const fundRow = snapshot.fundamentals;
  const fund = fundRow?.data || {};

  const actualExchange = String(
    fund.exchange || fundRow?.exchange || (snapshot.latestPrice as any)?.exchange || (isSaudi ? "TADAWUL" : "EGX")
  ).toUpperCase();
  const isCommodities = actualExchange === "COMMODITIES";
  const isUae = actualExchange === "DFM" || actualExchange === "ADX";
  const isQatar = actualExchange === "QSE";

  // Resolve official Arabic and English company names for high-CTR searches
  const canonical = isSaudi || isUae || isQatar || isCommodities
    ? { name_ar: symbol, name_en: symbol, sector: "" }
    : getCanonicalStockName(symbol);
  const nameAr = isSaudi || isUae || isQatar || isCommodities
    ? (fund.name_ar || SAUDI_STOCK_NAMES_AR[symbol] || fund.name || fund.Name || symbol)
    : (canonical.name_ar || fund.name || fund.Name || symbol);
  const nameEn = isSaudi || isUae || isQatar || isCommodities
    ? String(fund.name || fund.Name || SAUDI_STOCK_NAMES_AR[symbol] || symbol)
    : (canonical.name_en && canonical.name_en !== symbol
      ? canonical.name_en
      : String(fund.name || fund.Name || symbol));

  // Short Arabic display name for title
  const shortAr = nameAr
    .replace(/^(?:شركة|مجموعة|بنك|مصرف)\s+/g, (m: string) => (m.includes("بنك") ? "بنك " : m.includes("مصرف") ? "مصرف " : ""))
    .trim();

  const title = shortAr && shortAr !== symbol
    ? (isCommodities
      ? `سعر ${shortAr} (${symbol}) اليوم | التحليل الفني ومستويات الدعم والمقاومة`
      : isSaudi
        ? `سعر سهم ${shortAr} اليوم | ${symbol} تداول تاسي | تحليل فني ودعم ومقاومة`
        : isUae
          ? `سعر سهم ${shortAr} (${symbol}) اليوم في سوق ${actualExchange === "DFM" ? "دبي" : "أبوظبي"} | تحليل فني ودعم ومقاومة`
          : isQatar
            ? `سعر سهم ${shortAr} (${symbol}) اليوم في بورصة قطر | تحليل فني ودعم ومقاومة`
            : `سعر سهم ${shortAr} (${symbol}) اليوم | تحليل فني ودعم ومقاومة`)
    : (isSaudi
      ? `سعر سهم ${symbol} اليوم | ${symbol} تداول تاسي | تحليل ونقاط الدعم والمقاومة`
      : `سعر وتحليل ${symbol} اليوم | نقاط الدعم والمقاومة`);
  const useAbsoluteTitle = isSaudi || isUae || isQatar || isCommodities;

  const latest = (snapshot.latestPrice || null) as { close?: number | string; date?: string } | null;
  const lastClose = Number(latest?.close ?? 0);
  const lastDate = String(latest?.date ?? "").slice(0, 10);
  const defaultCurrency = isCommodities ? "USD" : isUae ? "AED" : isQatar ? "QAR" : isSaudi ? "SAR" : "EGP";
  const currencyAr = seoStockCurrency((latest as any)?.currency ?? fund.currency ?? fund.CurrencyCode, defaultCurrency);
  const marketAr = isCommodities
    ? "الأسواق العالمية (الذهب والفضة)"
    : actualExchange === "DFM"
      ? "سوق دبي المالي (DFM)"
      : actualExchange === "ADX"
        ? "سوق أبوظبي للأوراق المالية (ADX)"
        : isQatar
          ? "بورصة قطر (QSE)"
          : isSaudi
            ? "السوق السعودي (تداول / تاسي)"
            : "البورصة المصرية";
  const pricePart =
    Number.isFinite(lastClose) && lastClose > 0
      ? `آخر سعر إغلاق ${lastClose.toLocaleString("en-US", { maximumFractionDigits: 2 })} ${currencyAr}${lastDate ? ` (${lastDate})` : ""}. `
      : "";
  const description = isCommodities
    ? `${pricePart}سعر ${nameAr} (${symbol}) اليوم: التحليل الفني ومستويات الدعم والمقاومة والسعر العادل التقديري.`
    : isSaudi
      ? `${pricePart}سعر سهم ${nameAr} اليوم (${symbol} تداول - تاسي): التحليل الفني ونقاط الدعم والمقاومة والسعر العادل التقديري لسهم ${shortAr} في السوق السعودي.`
      : `${pricePart}سعر سهم ${nameAr} (${symbol}${nameEn !== symbol ? ` - ${nameEn}` : ""}) اليوم في ${marketAr}: التحليل الفني ونقاط الدعم والمقاومة والسعر العادل التقديري.`;

  return {
    title: useAbsoluteTitle ? { absolute: title } : title,
    description,
    keywords: [
      symbol,
      nameAr,
      nameEn,
      isCommodities ? `سعر ${nameAr} اليوم` : `سعر سهم ${nameAr}`,
      isCommodities ? `تحليل ${nameAr}` : `سهم ${nameAr}`,
      `تحليل ${isCommodities ? nameAr : `سهم ${nameAr}`}`,
      `توقعات ${isCommodities ? nameAr : `سهم ${nameAr}`}`,
      `سعر ${symbol}`,
      ...(isSaudi
        ? [
            `سعر سهم ${shortAr} اليوم`,
            `سهم ${shortAr} تداول`,
            `تاسي ${symbol}`,
            `${symbol} تداول`,
          ]
        : []),
      `${symbol} price`,
      marketAr,
      isSaudi ? "TASI BOTS" : isUae || isQatar ? "تحليل الأسهم الخليجية" : "EGX BOTS",
      "egxbots",
      actualExchange,
    ],
    alternates: {
      canonical: `https://egxbots.com/stocks/${canonicalSlug}`,
    },
    openGraph: {
      title,
      description,
      type: "website",
      url: `https://egxbots.com/stocks/${canonicalSlug}`,
      images: [
        {
          url: "https://egxbots.com/opengraph-image.png",
          width: 1200,
          height: 630,
          alt: title,
        },
      ],
    },
    twitter: {
      card: "summary_large_image",
      title,
      description,
      images: ["https://egxbots.com/opengraph-image.png"],
    },
  };
}

export default async function StockDetailPage({ params }: PageProps) {
  const rawSymbol = (await params).symbol;
  const { cleanSymbol: symbol, marketMode, explicitExchange } = resolveSymbolAndMarket(rawSymbol);
  const canonicalSlug = explicitExchange
    ? `${symbol.toLowerCase()}.${explicitExchange.toLowerCase()}`
    : symbol.toLowerCase();
  const isSaudi = marketMode === "tasi";

  // Enforce lowercase canonical URL: redirect uppercase or suffixed visits
  if (rawSymbol !== canonicalSlug) {
    permanentRedirect(`/stocks/${canonicalSlug}`);
  }

  const bundle = typeof getPublicStockPageBundle === "function"
    ? await getPublicStockPageBundle(symbol, marketMode, explicitExchange)
    : { snapshot: await getPublicStockSnapshot(symbol, marketMode, explicitExchange), related: null };
  const snapshot = bundle.snapshot;
  const { fundamentals: fundRow, latestPrice, latestTech, historicalPrices, latestScan } = snapshot;
  const recentDisclosures = Array.isArray((snapshot as any).recentDisclosures) ? (snapshot as any).recentDisclosures : [];
  if (!fundRow && !latestPrice) notFound();
  const snapshotExchange = String(
    (fundRow as any)?.data?.exchange || (fundRow as any)?.exchange || (latestPrice as any)?.exchange || ""
  ).toUpperCase();
  const isGccPage = !isSaudi && ["DFM", "ADX", "QSE", "COMMODITIES"].includes(snapshotExchange);
  const gccCurrencyNameAr = snapshotExchange === "QSE" ? "ريال قطري" : snapshotExchange === "COMMODITIES" ? "دولار" : "درهم إماراتي";
  const gccMarketLabelAr =
    snapshotExchange === "DFM"
      ? "سوق دبي المالي (DFM)"
      : snapshotExchange === "ADX"
        ? "سوق أبوظبي للأوراق المالية (ADX)"
        : snapshotExchange === "QSE"
          ? "بورصة قطر (QSE)"
          : "الأسواق العالمية (الذهب والفضة)";
  const gccDirectoryHref =
    snapshotExchange === "QSE" ? "/markets/qatar" : snapshotExchange === "COMMODITIES" ? "/markets/gold-silver" : "/markets/uae";
  const gccDirectoryNameAr =
    snapshotExchange === "QSE" ? "دليل أسهم بورصة قطر" : snapshotExchange === "COMMODITIES" ? "الذهب والفضة" : "دليل أسهم الإمارات";
  const exchange = isGccPage ? snapshotExchange : isSaudi ? "TADAWUL" : "EGX";
  const currencyNameAr = isGccPage ? gccCurrencyNameAr : isSaudi ? "ريال سعودي" : "جنيه مصري";
  const marketLabelAr = isGccPage ? gccMarketLabelAr : isSaudi ? "السوق السعودي (تاسي)" : "البورصة المصرية";

  const fund = fundRow?.data || {};
  const canonical = isSaudi || isGccPage ? { name_ar: symbol, name_en: symbol, sector: "" } : getCanonicalStockName(symbol);
  const nameAr = isSaudi || isGccPage
    ? (fund.name_ar || SAUDI_STOCK_NAMES_AR[symbol] || fund.name || fund.Name || symbol)
    : (canonical.name_ar || fund.name || fund.Name || symbol);
  const nameEn = isSaudi || isGccPage
    ? String(fund.name || fund.Name || SAUDI_STOCK_NAMES_AR[symbol] || symbol)
    : (canonical.name_en && canonical.name_en !== symbol
      ? canonical.name_en
      : String(fund.name || fund.Name || symbol));

  const compactFundData = fundRow?.data && typeof fundRow.data === "object"
    ? {
        name: fund.name,
        Name: fund.Name,
        name_ar: fund.name_ar,
        sector: fund.sector,
        Sector: fund.Sector,
        industry: fund.industry,
        country: fund.country,
        CountryName: fund.CountryName,
        currency: fund.currency,
        CurrencyCode: fund.CurrencyCode,
        financialCurrency: fund.financialCurrency,
        exchange: fund.exchange,
        marketCap: fund.marketCap,
        market_cap: fund.market_cap,
        MarketCapitalization: fund.MarketCapitalization,
        peRatio: fund.peRatio,
        pe_ratio: fund.pe_ratio,
        forwardPe: fund.forwardPe,
        forward_pe: fund.forward_pe,
        pbRatio: fund.pbRatio,
        pb_ratio: fund.pb_ratio,
        eps: fund.eps,
        trailing_eps: fund.trailing_eps,
        bookValuePerShare: fund.bookValuePerShare,
        book_value_per_share: fund.book_value_per_share,
        book_value: fund.book_value,
        bvps: fund.bvps,
        netIncome: fund.netIncome,
        net_income: fund.net_income,
        roe: fund.roe,
        dividendYield: fund.dividendYield,
        beta: fund.beta,
        high52: fund.high52,
        low52: fund.low52,
        totalShares: fund.totalShares,
        sharesOutstanding: fund.sharesOutstanding,
        shares_outstanding: fund.shares_outstanding,
        logoUrl: fund.logoUrl,
        ...(typeof (fund.description || fund.Description) === "string"
          ? { description: String(fund.description || fund.Description).slice(0, 360) }
          : {}),
      }
    : undefined;
  const compactFundRow = fundRow
    ? {
        symbol: fundRow.symbol,
        exchange: fundRow.exchange,
        updated_at: fundRow.updated_at,
        ...(compactFundData ? { data: compactFundData } : {}),
      }
    : null;
  const compactDisclosures = recentDisclosures.slice(0, 3).map((d: any) => ({
    id: d.id,
    symbol: d.symbol,
    disclosure_type: d.disclosure_type,
    disclosure_date: d.disclosure_date,
    title: d.title,
    sentiment: d.sentiment,
    ...(d.ai_summary ? { ai_summary: String(d.ai_summary).slice(0, 220) } : {}),
  }));

  const related = bundle.related ?? selectStockLinks(
    isGccPage
      ? await getPublicGccMetalsDirectoryWeekly().catch(() => [])
      : isSaudi && typeof getPublicTasiStockDirectoryWeekly === "function"
      ? await getPublicTasiStockDirectoryWeekly().catch(() => [])
      : typeof getPublicStockDirectoryWeekly === "function"
      ? await getPublicStockDirectoryWeekly()
      : await getPublicStockDirectory(),
    symbol,
    String(fund.sector || fund.Sector || canonical.sector || "")
  );
  const priceDate = (latestPrice as any)?.date || (latestTech as any)?.date;

  const lastPriceVal = Number((latestPrice as any)?.close ?? 0);
  const lpHigh = Number((latestPrice as any)?.high ?? (latestTech as any)?.close ?? lastPriceVal);
  const lpLow = Number((latestPrice as any)?.low ?? (latestTech as any)?.close ?? lastPriceVal);
  const hasPivot = Number.isFinite(lastPriceVal) && lastPriceVal > 0 && Number.isFinite(lpHigh) && lpHigh > 0 && Number.isFinite(lpLow) && lpLow > 0;
  const pivotP = hasPivot ? (lpHigh + lpLow + lastPriceVal) / 3 : 0;
  const pivotR1 = hasPivot ? 2 * pivotP - lpLow : 0;
  const pivotS1 = hasPivot ? 2 * pivotP - lpHigh : 0;
  const pivotR2 = hasPivot ? pivotP + (lpHigh - lpLow) : 0;
  const pivotS2 = hasPivot ? pivotP - (lpHigh - lpLow) : 0;
  const rsiVal = Number((latestTech as any)?.rsi_14);
  const rsiText = Number.isFinite(rsiVal) && rsiVal > 0 ? `، RSI(14): ${rsiVal.toFixed(1)}` : "";
  const latestDisc = compactDisclosures[0];

  // Compact Schema.org Breadcrumbs + WebPage + FAQPage for Google & GEO
  const structuredDataGraph = {
    "@context": "https://schema.org",
    "@graph": [
      {
        "@type": "BreadcrumbList",
        "itemListElement": [
          { "@type": "ListItem", "position": 1, "name": "الرئيسية", "item": "https://egxbots.com" },
          {
            "@type": "ListItem",
            "position": 2,
            "name": isGccPage ? gccDirectoryNameAr : isSaudi ? "دليل الأسهم السعودية" : "دليل الأسهم المصرية",
            "item": isGccPage ? `https://egxbots.com${gccDirectoryHref}` : "https://egxbots.com/stocks"
          },
          { "@type": "ListItem", "position": 3, "name": `سهم ${nameAr} (${symbol})`, "item": `https://egxbots.com/stocks/${canonicalSlug}` }
        ]
      },
      {
        "@type": "WebPage",
        "name": `سعر وتحليل سهم ${nameAr} (${symbol})`,
        "url": `https://egxbots.com/stocks/${canonicalSlug}`,
        ...(priceDate ? { dateModified: priceDate } : {}),
        "description": `آخر سعر إغلاق والتحليل الفني ونقاط الدعم والمقاومة والسعر العادل التقديري لسهم ${nameAr} (${symbol}) في ${marketLabelAr}.`,
        "publisher": { "@type": "Organization", "name": "EGX BOTS", "url": "https://egxbots.com" }
      },
      {
        "@type": "Dataset",
        "name": `بيانات سهم ${nameAr} (${symbol})`,
        "description": `آخر سعر إغلاق ونقاط الدعم والمقاومة ومؤشرات التحليل الفني لسهم ${nameAr} (${symbol}) في ${marketLabelAr}، لأغراض البحث والتعليم.`,
        "url": `https://egxbots.com/stocks/${canonicalSlug}`,
        ...(priceDate ? { "temporalCoverage": String(priceDate).slice(0, 10) } : {}),
        "creator": { "@type": "Organization", "name": "EGX BOTS", "url": "https://egxbots.com" },
        "license": "https://egxbots.com/legal",
        "variableMeasured": [
          ...(Number.isFinite(lastPriceVal) && lastPriceVal > 0 ? [{ "@type": "PropertyValue", "name": "آخر سعر إغلاق", "value": lastPriceVal, "unitText": currencyNameAr }] : []),
          ...(hasPivot ? [
            { "@type": "PropertyValue", "name": "الدعم S1", "value": Number(formatStockPrice(pivotS1)), "unitText": currencyNameAr },
            { "@type": "PropertyValue", "name": "المقاومة R1", "value": Number(formatStockPrice(pivotR1)), "unitText": currencyNameAr },
          ] : []),
          ...(Number.isFinite(rsiVal) && rsiVal > 0 ? [{ "@type": "PropertyValue", "name": "RSI(14)", "value": Number(rsiVal.toFixed(1)) }] : []),
        ]
      },
      {
        "@type": "FAQPage",
        "mainEntity": [
          {
            "@type": "Question",
            "name": `ما هو سعر سهم ${nameAr} (${symbol}) اليوم؟`,
            "acceptedAnswer": {
              "@type": "Answer",
              "text": Number.isFinite(lastPriceVal) && lastPriceVal > 0
                ? `آخر إغلاق لسهم ${nameAr} (${symbol}): ${lastPriceVal} ${currencyNameAr}${priceDate ? ` (${priceDate})` : ''}.`
                : `تابع آخر سعر إغلاق لسهم ${nameAr} (${symbol}) على EGX BOTS.`
            }
          },
          {
            "@type": "Question",
            "name": `ما هي مستويات الدعم والمقاومة لسهم ${nameAr} (${symbol})؟`,
            "acceptedAnswer": {
              "@type": "Answer",
              "text": hasPivot
                ? `الارتكاز ${formatStockPrice(pivotP)} ${currencyNameAr}، الدعم S1: ${formatStockPrice(pivotS1)} وS2: ${formatStockPrice(pivotS2)}، المقاومة R1: ${formatStockPrice(pivotR1)} وR2: ${formatStockPrice(pivotR2)}${rsiText}.`
                : `تحسب EGX BOTS مستويات Pivot S1/S2/R1/R2 ومؤشرات RSI وMACD لسهم ${nameAr} (${symbol}) بعد كل جلسة.`
            }
          },
          {
            "@type": "Question",
            "name": `كيف يُحسب السعر العادل لسهم ${nameAr} (${symbol})؟`,
            "acceptedAnswer": {
              "@type": "Answer",
              "text": `يُقدَّر إحصائياً من مضاعفات الربحية والقيمة الدفترية والسيولة التاريخية لأغراض البحث والتعليم${Number(fund.peRatio ?? fund.pe_ratio) > 0 ? `؛ مكرر الربحية الحالي ${Number(fund.peRatio ?? fund.pe_ratio).toFixed(1)}` : ""}${Number(fund.pbRatio ?? fund.pb_ratio) > 0 ? ` ومضاعف القيمة الدفترية ${Number(fund.pbRatio ?? fund.pb_ratio).toFixed(2)}` : ""}.`
            }
          },
          ...(latestDisc ? [{
            "@type": "Question",
            "name": `ما أحدث إفصاح لسهم ${nameAr} (${symbol})؟`,
            "acceptedAnswer": {
              "@type": "Answer",
              "text": `${String(latestDisc.disclosure_date || '').slice(0, 10)}: ${latestDisc.title || ''}${latestDisc.ai_summary ? ` — ${latestDisc.ai_summary}` : ''}`
            }
          }] : [])
        ]
      }
    ]
  };

  return (
    <>
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: JSON.stringify(structuredDataGraph).replace(/</g, '\\u003c') }}
      />
      <StockDetailClient
        key={canonicalSlug}
        symbol={symbol}
        exchange={exchange}
        market={isGccPage ? (snapshotExchange === "QSE" ? "qatar" : "uae") : isSaudi ? "tasi" : "egx"}
        fundamentals={compactFundRow}
        latestPrice={latestPrice}
        latestTech={latestTech}
        historicalPrices={historicalPrices}
        latestScan={latestScan}
        recentDisclosures={compactDisclosures}
        relatedStocks={related.stocks}
        relatedBasis={related.basis}
      />
    </>
  );
}
