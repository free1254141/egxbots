import { renderToStaticMarkup } from 'react-dom/server';
import StockDetailPage, { generateMetadata as stockMetadata } from '@/app/stocks/[symbol]/page';
import PillarArticlePage, { generateMetadata as pillarMetadata } from '@/app/blogs/[slug]/page';
import { getPublicStockPageBundle } from '@/lib/seo/stock-snapshot';

jest.mock('@/lib/seo/stock-directory', () => ({
    getPublicStockDirectory: async () => [],
    getPublicStockDirectoryWeekly: async () => [],
    getPublicTasiStockDirectoryWeekly: async () => [],
    getPublicGccMetalsDirectoryWeekly: async () => [],
}));
jest.mock('@/lib/seo/stock-snapshot', () => ({ getPublicStockPageBundle: jest.fn() }));
jest.mock('@/app/stocks/[symbol]/StockDetailClient', () => ({
    __esModule: true, default: ({ symbol }: { symbol: string }) => <div data-symbol={symbol} />,
}));
jest.mock('@/contexts/LanguageContext', () => ({ useLanguage: () => ({ language: 'ar' }) }));
jest.mock('@/contexts/MarketContext', () => ({ useMarket: () => ({ isSaudi: false }) }));
jest.mock('next/navigation', () => ({
    permanentRedirect: (path: string) => { throw new Error(`308:${path}`); },
    notFound: () => { throw new Error('404:missing'); },
}));
const mockBundle = getPublicStockPageBundle as jest.Mock;
const stock = (symbol: string) => ({ params: Promise.resolve({ symbol }) });
const guideSlug = 'egx33-sharia-compliant-stocks-egypt-guide';

beforeEach(() => mockBundle.mockReset());

test.each([['ABUK', 'abuk'], ['2222.sr', '2222'], ['ADIB.ADX', 'adib.adx']])(
    'known stock alias %s permanently resolves to %s without hitting data', async (alias, slug) => {
        expect((await stockMetadata(stock(alias))).alternates?.canonical).toBe(`https://egxbots.com/stocks/${slug}`);
        await expect(StockDetailPage(stock(alias))).rejects.toThrow(`308:/stocks/${slug}`);
        expect(mockBundle).not.toHaveBeenCalled();
    },
);

test('stock snippets use verified closing price date and currency without offering the security for sale', async () => {
    mockBundle.mockResolvedValue({
        snapshot: { fundamentals: { data: { currency: 'USD', name: 'Holding' }, exchange: 'EGX' },
            latestPrice: { date: '2026-12-17', close: 2.37 }, historicalPrices: [], latestScan: null, latestTech: null },
        related: { stocks: [], basis: 'directory' },
    });
    const info = await stockMetadata(stock('ndrl'));
    expect(info.alternates?.canonical).toBe('https://egxbots.com/stocks/ndrl');
    expect(info.description).toContain('2.37 دولار (2026-12-17)');
    expect(info.description).not.toContain('لحظي');
    const html = renderToStaticMarkup(await StockDetailPage(stock('ndrl')));
    expect(html).toContain('2026-12-17');
    expect(html).not.toMatch(/FinancialProduct|priceValidUntil|"Offer"/);
});

test('unknown stock stays not found; errors from the data source are not swallowed by its route', async () => {
    mockBundle.mockResolvedValueOnce({snapshot:{fundamentals:null,latestPrice:null},related:null});
    await expect(StockDetailPage(stock('unknown'))).rejects.toThrow('404:missing');
    mockBundle.mockRejectedValueOnce(new Error('data source unavailable'));
    await expect(StockDetailPage(stock('abuk'))).rejects.toThrow('data source unavailable');
});

test('EGX33 uses a single brand title, preserves dates, and renders sources and site links without JavaScript', async () => {
    const params = { params: Promise.resolve({ slug: guideSlug }) };
    const meta = await pillarMetadata(params);
    expect(meta.title).toEqual({absolute: 'دليل مؤشر EGX33: قائمة الأسهم المتوافقة مع الشريعة | EGX BOTS'});
    expect(meta.alternates?.canonical).toBe(`https://egxbots.com/blogs/${guideSlug}`);
    const markup = renderToStaticMarkup(await PillarArticlePage(params));
    expect(markup.match(/<h1\b/g)).toHaveLength(1);
    expect(markup).toContain('constituents?index=EGX_SHARIAH');
    expect(markup).toContain('methodology?index=EGX_SHARIAH');
    expect(markup).toContain('href="/stocks"');
    expect(markup).toContain('href="/sharia"');
    expect(markup).toContain('"datePublished":"2026-11-05","dateModified":"2026-12-19"');
});
