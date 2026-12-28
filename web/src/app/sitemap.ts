import { MetadataRoute } from 'next'
import { getPublicMarketClient } from '@/lib/supabase/route-data'
import { getPublicStockDirectory, getPublicTasiStockDirectory, getPublicGccMetalsDirectory } from '@/lib/seo/stock-directory'
import { canonicalSitemap, publicStockEntries, publishedBlogEntries, validLastModified } from '@/lib/seo/sitemap-entries'
import { getPublicReports, reportUrl } from '@/lib/social/public-reports'
import { PILLAR_ARTICLE_DATES } from '@/lib/seo/pillar-index'
import { fetchHfPublicJson } from '@/lib/hf-public-read'

export const revalidate = 86400;

export default async function sitemap(): Promise<MetadataRoute.Sitemap> {
  const baseUrl = 'https://egxbots.com'
  
  const staticPages: MetadataRoute.Sitemap = [
    {
      url: baseUrl,
      changeFrequency: 'daily',
      priority: 1.0,
    },
    {
      url: `${baseUrl}/scanner/ai`,
      changeFrequency: 'daily',
      priority: 0.95,
    },
    {
      url: `${baseUrl}/chat`,
      changeFrequency: 'daily',
      priority: 0.95,
    },
    {
      url: `${baseUrl}/stocks`,
      changeFrequency: 'daily',
      priority: 0.90,
    },
    {
      url: `${baseUrl}/fair-value`,
      changeFrequency: 'daily',
      priority: 0.90,
    },
    {
      url: `${baseUrl}/sharia`,
      changeFrequency: 'weekly',
      priority: 0.90,
    },
    {
      url: `${baseUrl}/disclosures`,
      changeFrequency: 'hourly',
      priority: 0.95,
    },
    {
      url: `${baseUrl}/scanner/technical`,
      changeFrequency: 'daily',
      priority: 0.85,
    },
    {
      url: `${baseUrl}/scanner/backtests`,
      changeFrequency: 'daily',
      priority: 0.85,
    },
    {
      url: `${baseUrl}/scanner/market`,
      changeFrequency: 'daily',
      priority: 0.85,
    },
    {
      url: `${baseUrl}/blogs`,
      changeFrequency: 'daily',
      priority: 0.85,
    },
    {
      url: `${baseUrl}/news`,
      changeFrequency: 'hourly',
      priority: 0.8,
    },
    {
      url: `${baseUrl}/pricing`,
      changeFrequency: 'weekly',
      priority: 0.8,
    },
    {
      url: `${baseUrl}/b2b`,
      changeFrequency: 'weekly',
      priority: 0.85,
    },
    {
      url: `${baseUrl}/chart`,
      changeFrequency: 'weekly',
      priority: 0.75,
    },
    {
      url: `${baseUrl}/faq`,
      changeFrequency: 'weekly',
      priority: 0.75,
    },
    {
      url: `${baseUrl}/legal-status`,
      changeFrequency: 'monthly',
      priority: 0.5,
    },
    {
      url: `${baseUrl}/disclaimer`,
      changeFrequency: 'monthly',
      priority: 0.3,
    },
  ]

  const pillarPages: MetadataRoute.Sitemap = Object.entries(PILLAR_ARTICLE_DATES).map(([slug, dates]) => ({
    url: `${baseUrl}/blogs/${slug}`,
    lastModified: validLastModified('updatedAt' in dates ? dates.updatedAt : dates.publishedAt),
    changeFrequency: 'weekly',
    priority: .9,
  }));

  const reportPages: MetadataRoute.Sitemap = (await getPublicReports()).map(r => ({
    url: baseUrl + reportUrl(r), lastModified: validLastModified(r.updated_at), changeFrequency: 'never', priority: 0.8
  }));
  staticPages.push({ url: baseUrl + '/reports', changeFrequency: 'daily', priority: 0.8 });

  const saudiLandingPages: MetadataRoute.Sitemap = [
    { url: `${baseUrl}/markets`, changeFrequency: 'daily', priority: 0.90 },
    { url: `${baseUrl}/markets/saudi`, changeFrequency: 'daily', priority: 0.90 },
    { url: `${baseUrl}/markets/uae`, changeFrequency: 'daily', priority: 0.90 },
    { url: `${baseUrl}/markets/qatar`, changeFrequency: 'daily', priority: 0.90 },
    { url: `${baseUrl}/markets/gold-silver`, changeFrequency: 'daily', priority: 0.90 },
    { url: `${baseUrl}/dividends`, changeFrequency: 'daily', priority: 0.90 },
    { url: `${baseUrl}/dividends/tasi`, changeFrequency: 'daily', priority: 0.90 },
    { url: `${baseUrl}/dividends/uae`, changeFrequency: 'daily', priority: 0.90 },
    { url: `${baseUrl}/dividends/qatar`, changeFrequency: 'daily', priority: 0.90 },
  ];

  const [stocks, tasiStocks, gccMetals] = await Promise.all([
    getPublicStockDirectory(),
    getPublicTasiStockDirectory(),
    typeof getPublicGccMetalsDirectory === 'function'
      ? getPublicGccMetalsDirectory()
      : Promise.resolve([]),
  ]);
  // A transient upstream failure must not be turned into a successful, shorter
  // sitemap. Throwing makes ISR preserve the last complete XML response.
  if (tasiStocks.length === 0 || gccMetals.length === 0) {
    throw new Error('Unable to load complete TASI and GCC sitemap directories');
  }
  const stockPages = publicStockEntries(stocks, tasiStocks, gccMetals, baseUrl);
  const hfPosts = await fetchHfPublicJson<{ posts?: any[] }>(
    '/api/public/sitemap-posts',
    86400,
    5000,
    ['daily-public-reports']
  );
  let posts: any[] | null = Array.isArray(hfPosts?.posts) ? hfPosts.posts : null;
  if (!posts) {
    const { data, error, count } = await getPublicMarketClient().from('shared_chat_posts')
      .select('slug,is_published,updated_at,created_at', { count: 'exact' }).eq('is_published', true)
      .order('slug', { ascending: true }).limit(2001);
    if (error || !Array.isArray(data) || data.length > 2000 || (typeof count === 'number' && count > data.length))
      throw new Error('Unable to load complete published blog sitemap');
    posts = data;
  }
  const canonicalPages = canonicalSitemap([
    ...staticPages, ...saudiLandingPages, ...pillarPages, ...stockPages,
    ...publishedBlogEntries(posts, baseUrl), ...reportPages,
  ]);
  // Google ignores priority and changefreq. Keep canonical locations and accurate
  // lastmod, without repeating ignored hints across hundreds of entries.
  return canonicalPages.map(({ url, lastModified }) => ({ url, ...(lastModified ? { lastModified } : {}) }));
}
