import sitemap from '@/app/sitemap';
import { PILLAR_ARTICLES } from '@/lib/seo/pillar-articles';
import { resolvePublicStockSlugs } from '@/lib/seo/sitemap-entries';
import { getPublicMarketClient } from '@/lib/supabase/route-data';
import { fetchHfPublicJson } from '@/lib/hf-public-read';
jest.mock('@/lib/seo/stock-directory', () => ({
    getPublicStockDirectory: async () => [{ symbol: 'ABUK', updatedAt: '2026-10-01T00:00:00Z' }, { symbol: 'ADIB' }],
    getPublicTasiStockDirectory: jest.fn(async () => [{ symbol: '2222.SR', updatedAt: '2026-10-01T00:00:00Z' }]),
    getPublicGccMetalsDirectory: jest.fn(async () => [{ symbol: 'ADIB', exchange: 'ADX' }, { symbol: 'DIB', exchange: 'DFM' }]),
}));
jest.mock('@/lib/social/public-reports', () => ({ getPublicReports: async () => [{ session_date: '2026-10-06', kind: 'market', updated_at: '2026-10-06T15:00:00Z' }],
    reportUrl: (r: any) => `/reports/${r.session_date}/${r.kind}` }));
jest.mock('@/lib/hf-public-read', () => ({ fetchHfPublicJson: jest.fn(async () => null) }));
jest.mock('@/lib/supabase/route-data', () => ({ getPublicMarketClient: jest.fn() }));
function mockPosts(data: any[], count: number) {
    const q: any = new Proxy({}, { get: (_, key: string) => key === 'then'
        ? (yes: any, no: any) => Promise.resolve({ data, count, error: null }).then(yes, no) : () => q });
    (getPublicMarketClient as jest.Mock).mockReturnValue({ from: () => q });
}
test('actual sitemap combines canonical stocks, published posts and approved reports only', async () => {
    mockPosts([{ slug: 'ready', is_published: true }, { slug: 'draft', is_published: false }], 2);
    const pages = await sitemap(); const urls = pages.map(p => p.url);
    expect(fetchHfPublicJson).toHaveBeenCalledWith('/api/public/sitemap-posts', 86400, 5000, ['daily-public-reports']);
    expect(urls).toContain('https://egxbots.com/stocks/abuk'); expect(urls).toContain('https://egxbots.com/stocks/2222');
    expect(urls).toContain('https://egxbots.com/reports/2026-10-06/market');
    expect(urls).toContain('https://egxbots.com/blogs/best-tasi-ai-stock-analysis-software');
    expect(urls).toContain('https://egxbots.com/blogs/aramco-2222-rajhi-1120-ai-stock-analysis-guide');
    expect(urls).toContain('https://egxbots.com/blogs/saudi-tasi-sharia-compliant-stocks-purification-guide');
    expect(urls).toContain('https://egxbots.com/blogs/chat/ready'); expect(urls).not.toContain('https://egxbots.com/blogs/chat/draft');
    expect(urls.some(url => /\/profile|\/admin|\/api\//.test(url))).toBe(false);
});
test('a lower server row cap cannot silently publish a truncated sitemap', async () => {
    mockPosts([{ slug: 'ready', is_published: true }], 1500);
    await expect(sitemap()).rejects.toThrow('Unable to load complete published blog sitemap');
});

test.each(['TASI', 'GCC'])('a transient %s directory failure cannot regenerate a successful shortened sitemap', async (market) => {
    const stockDirectories = require('@/lib/seo/stock-directory');
    const request = market === 'TASI' ? stockDirectories.getPublicTasiStockDirectory : stockDirectories.getPublicGccMetalsDirectory;
    request.mockRejectedValueOnce(new Error(`${market} temporarily unavailable`));
    mockPosts([], 0);
    await expect(sitemap()).rejects.toThrow(`${market} temporarily unavailable`);
});

test('empty TASI or GCC source cannot silently remove an entire market from the sitemap', async () => {
    const stockDirectories = require('@/lib/seo/stock-directory');
    stockDirectories.getPublicTasiStockDirectory.mockResolvedValueOnce([]);
    mockPosts([], 0);
    await expect(sitemap()).rejects.toThrow('Unable to load complete TASI and GCC sitemap directories');
});


test('sitemap uses canonical only; stock exchange collisions and pillar lastmod are preserved', async () => {
    mockPosts([], 0);
    const pages = await sitemap();
    const urls = pages.map(p => p.url);
    expect(urls.every(url => !new URL(url).search)).toBe(true);
    expect(pages.every(p => !('priority' in p) && !('changeFrequency' in p))).toBe(true);
    expect(urls).toContain('https://egxbots.com/stocks/adib');
    expect(urls).toContain('https://egxbots.com/stocks/adib.adx');
    expect(urls).toContain('https://egxbots.com/stocks/dib');
    expect(urls).not.toContain('https://egxbots.com/stocks/2222.sr');
    for (const slug of Object.keys(PILLAR_ARTICLES)) expect(urls).toContain(`https://egxbots.com/blogs/${slug}`);
    const guide = pages.find(p => p.url.endsWith('/egx33-sharia-compliant-stocks-egypt-guide'));
    expect(guide?.lastModified).toEqual(new Date('2026-12-19T00:00:00.000Z'));
});

test('ambiguous Gulf symbols are exchange qualified regardless of source order', () => {
    const gulf = [{ symbol: 'ABC', exchange: 'QSE' }, { symbol: 'ABC', exchange: 'DFM' }];
    for (const rows of [gulf, [...gulf].reverse()]) {
        const slugs = resolvePublicStockSlugs([], [], rows).map(row => row.slug);
        expect(slugs.sort()).toEqual(['abc.dfm', 'abc.qse']);
    }
});
