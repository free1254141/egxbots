import { MetadataRoute } from 'next'

export default function robots(): MetadataRoute.Robots {
  return {
    rules: [
      {
        userAgent: '*',
        allow: '/',
        disallow: ['/admin', '/api', '/profile'],
      },
      {
        // Search/answer crawlers only (bring visits/citations). Training crawlers
        // (GPTBot, ClaudeBot, Google-Extended, Applebot-Extended) are in the
        // disallow list below and denied in the Vercel firewall (2026-12-24 quota).
        userAgent: [
          'ChatGPT-User',
          'OAI-SearchBot',
          'PerplexityBot',
          'Perplexity-User',
          'Claude-Web',
          'MistralAI-User',
          'Bravebot',
          'DuckAssistBot',
          'YouBot'
        ],
        allow: [
          '/',
          '/chat',
          '/markets',
          '/markets/*',
          '/stocks',
          '/stocks/*',
          '/fair-value',
          '/sharia',
          '/disclosures',
          '/scanner/ai',
          '/scanner/technical',
          '/scanner/market',
          '/scanner/backtests',
          '/faq',
          '/news',
          '/blogs',
          '/blogs/*',
          '/reports',
          '/reports/*',
          '/llms.txt',
          '/llms-full.txt'
        ],
        disallow: ['/admin', '/api', '/profile'],
      },
      {
        // SEO-tool / bulk AI-training & scraper crawlers: no search or AI-answer visibility,
        // but heavy crawling across 600+ /stocks/* pages burns ISR Reads & Origin Transfer.
        userAgent: [
          'GPTBot',
          'ClaudeBot',
          'Google-Extended',
          'Applebot-Extended',
          'AhrefsBot',
          'SemrushBot',
          'MJ12bot',
          'DotBot',
          'PetalBot',
          'Bytespider',
          'DataForSeoBot',
          'BLEXBot',
          'Baiduspider',
          'ExaSearchBot',
          'ExaUser',
          'Amzn-SearchBot',
          'Meta-ExternalAgent',
          'meta-webindexer',
          'anthropic-ai',
          'cohere-ai',
          'CCBot',
          'Amazonbot',
          'FacebookBot',
          'Diffbot',
          'ImagesiftBot',
          'Omgilibot'
        ],
        disallow: '/',
      },
    ],
    sitemap: 'https://egxbots.com/sitemap.xml',
  }
}
