# Gulf SEO/GEO release

## Scope
- Dedicated `/markets/saudi` canonical static hub using the existing bounded cached directory.
- Permanent edge redirect for `/stocks?market=tasi`; the generic EGX directory remains unchanged.
- Saudi/Qatar/UAE research methodology, official reference links, data-date caveats and related research links.
- Sitemap, breadcrumbs and LLM discovery files link the canonical Saudi hub.
- GCC backend and frontend fallback choose newer indicator rows and retain same-symbol listings on different exchanges. Existing 500-row limits, cache TTLs, tags and query counts are unchanged.

## Crawler policy
Vercel Bot Protection already allows verified bots. A Python client receiving 429 is not evidence that Googlebot is blocked. Do not bypass protection for User-Agent strings or expose protected APIs.

The proposed firewall draft retains all existing groups and adds only GET/HEAD requests to exact public discovery paths: `/robots.txt`, `/sitemap.xml`, `/llms.txt`, `/llms-full.txt`. Do not publish without reviewing the draft. Private routes and ordinary page crawling remain protected. Cache headers reduce repeat origin reads; increased legitimate crawling can still consume request/bandwidth quota, so no zero-usage guarantee is made.

## Release constraints
Preserve unrelated local chatbot work. User must explicitly override today's once-per-day web deployment guard before another production push. Hugging Face receives only the changed Python runtime file after verifying no remote conflicting changes; no frontend files or secrets.

## Verification
- Offline Gulf SEO canonical/redirect/discovery tests.
- Offline GCC directory latest-date, exchange identity and cache tests.
- No paid LLM generation, daily jobs, full cache flush, polling, or repeated cloud log scans.
- GA4 assistant-referral measurement is not configured by this patch: use existing analytics access for a separate first-party measurement. No tracking ID or success metrics are invented.
