# Repository Agent Instructions

These instructions apply to the entire repository, including AI assistants, reviewers and delegated agents. Nested AGENTS.md files add module-specific rules. Follow the user's requested scope; do not change production behavior merely because an optimization is suggested.

## Resource-conscious investigation

- Start with local code, `rg`, git diffs, existing test results and available status records. Reuse results within the task instead of repeating remote reads.
- Supabase Log Query measures logs scanned while reading; it is not database query count or visitor bandwidth. Log Ingestion measures generated logs. Do not attribute a usage spike to a particular actor without evidence.
- Do not open or query remote logs during routine reviews, successful builds or healthy monitoring. Query logs only for a specific failure that simpler status checks cannot explain.
- For an incident, start with one project, one relevant service and an explicit 15-minute interval around the failure; widen to at most 60 minutes initially if needed. Convert Cairo incident times to the requested timezone explicitly. Longer windows require a concrete diagnostic reason, not another user approval if investigation is already authorized.
- Filter by request/job ID, severity or endpoint where supported. A row LIMIT does not necessarily limit bytes scanned. Never repeatedly scan the same interval or all projects/services just to check progress.
- Prefer a narrowly filtered `daily_job_runs` read for job status over reading runtime logs. Select only required fields and rows. Stop polling at a terminal state; use bounded retries, backoff and in-flight deduplication.
- Do not dump entire price/history tables to answer a count or status question. Use bounded date/symbol filters, aggregates and targeted projections. Never print secrets or full environment files.

## Daily data and caching

- Reuse the existing HF daily pipeline and Vercel daily cache/tag invalidation for shared public market data. Do not add per-visitor daily calculations, LLM generation or database refresh jobs.
- Invalidate only affected tags after the relevant successful pipeline stage; do not flush or warm every cache on each diagnostic check or deployment.
- Private account, quota, payment and entitlement data must remain authenticated and isolated per user. Never apply shared public caching to them or weaken RLS/auth to reduce requests.
- Prefer explicit refresh events for public daily data. Network polling must have a real freshness requirement, be bounded, pause in hidden tabs where appropriate and stop when work completes.
- Distinguish local UI timers and active-stream keepalives from database/network polling before proposing their removal.
- Preserve error, security and operational audit logging. Do not disable logging, change database log settings or remove useful evidence merely to reduce usage.

## Scanner strategies (`api/scanner_alerts_engine.py`)

- Before changing scanner entry filters, exits, profiles or the `rsi_oversold` runner mode, read `docs/scanner-signal-integrity-2026-12-09.md` and `docs/scanner-strategy-fix-2026-12-10.md`.
- Measure any change on delivered signals (net of `SLIPPAGE_PCT`) using causal features only (no entry-day look-ahead), and document before/after, sample size, and the in-sample limitation.
- Run `python -m pytest api/tests -k scanner -q` and the scanner-specific test file. Do not change the profitable `rsi_oversold` strategy to "fix" a losing one without separate evidence.

## AI tools, verification and deployments

- Use deterministic checks and fixtures before paid/live LLM, image, video, search or inference calls. Reuse an existing approved asset/report; do not regenerate it just to verify publishing.
- Do not run daily production jobs, training, large backtests, cache rebuilds or live provider suites as ordinary smoke tests. If genuinely necessary and in scope, use one bounded case with explicit limits and no uncontrolled retries.
- Run the smallest relevant offline tests first. Perform a full production build only when runtime/build changes justify it, normally once after the final changes. Instructions/docs-only changes need a diff/consistency check, not a build or paid tool call.
- Batch related deployments. Do not manually redeploy/restart HF for documentation-only changes. Do not repeatedly check unchanged deployment state; reuse revision/status results and back off.
- Coordinate delegated work so agents do not independently repeat the same remote query, live test or generation. Share compact findings rather than large logs.
- Before an external call, determine the question it answers, the smallest scope and whether an existing result already answers it. Report measured savings separately from estimates; never promise a percentage without measurements.

## 🛡️ DNS & Infrastructure Configuration (Vercel Origin Direct)

- **Domain & Nameservers:**
  * Authoritative Nameservers are managed directly on Vercel: `ns1.vercel-dns.com` and `ns2.vercel-dns.com`.
  * **CRITICAL Egyptian ISP Guard:** Never proxy `egxbots.com` through Cloudflare's shared free IP pools (`104.21.x.x` / `172.67.x.x`). Egyptian telecommunications providers (WE / Telecom Egypt, Vodafone) filter and drop traffic to these Cloudflare free ranges at the DPI level, causing fatal `ERR_CONNECTION_TIMED_OUT` for Egyptian visitors.
  * DNS resolves directly to Vercel Anycast edge IPs (`76.76.21.21`, `216.198.79.1`).
  * Cache and quota protection rely on Next.js 15 Incremental Static Regeneration (ISR) and Vercel Data Cache (`Cache-Control: public, max-age=14400`), which serve public stock pages directly from Vercel's global edge without invoking backend functions on cache hits.
- **Backend & ML Services (Hugging Face):** Python FastAPI backend (`weeasdwee/AI_BOT`) executes heavy market jobs and Telegram bots.
- **Database & Auth (Supabase):** PostgreSQL with Row-Level Security, persistent storage, and authentication.
- **Email Services (Resend & ImprovMX):** Outbound emails via Resend (DKIM `resend._domainkey`), inbound via ImprovMX MX.
- Full architectural reference is documented in `docs/SYSTEM_ARCHITECTURE_AND_CDN_EDGE.md`.

## Email Campaign Reporting Rule

- Whenever an email batch or campaign is dispatched, ALWAYS automatically report the complete live analytics breakdown immediately after dispatch without waiting for the user to request it:
  1. Total cumulative emails sent across all campaigns and database records.
  2. Total opened emails and open rate percentage (`open_rate = opened / total * 100`).
  3. Total clicks and conversions (`click_rate`).
  4. Bounced/failed count.
  5. Detailed list of users who opened and clicked (with timestamps).

## 🚫 Strict Git Push Rule (No Automatic Git Push)

- **NEVER** push changes to Git (`git push`) automatically under any circumstances.
- You must ALWAYS wait for the user to explicitly request or approve pushing to Git (e.g., "ارفع", "ادفع لجيت", "git push").
- All local edits, commits, and builds remain strictly local until explicit user authorization to push.

## 🧱 Strict Once-Per-Day Web / Vercel Deploy Rule (Vercel Hobby Cache Quota Guard)

- **NEVER push frontend / `web/` updates to Git (triggering a Vercel production deploy) more than ONCE per day (Cairo date)!**
- Every Vercel production deployment rebuilds and invalidates Vercel's ISR & Data Cache, rapidly exhausting the free Vercel Hobby quota (ISR Writes, Fast Origin Transfer, and Fluid Active CPU).
- **Mandatory workflow:**
  1. Keep all `web/` changes local during the day and **batch them into AT MOST ONE consolidated Git push per day** (ideally end-of-day after all web & backend edits are tested and QA-verified).
  2. For **Python backend-only updates** (`api/`, `jobs/`, `scripts/`), deploy directly to Hugging Face Space (`python scripts/sync_to_hf_space.py`) without pushing to Git/Vercel repeatedly.
  3. Before running `git push` on changes touching `web/` (or triggering a Vercel deploy), ALWAYS check `git log --since="00:00" --name-only -- web/` first: if a `web/` push already happened today, **STOP and warn the user** about the once-per-day Vercel free-quota guard, recommending holding the web push until tomorrow's single daily batch (and only proceed if the user explicitly overrides).

## 🚀 Hugging Face Deployment Rule (Python Backend Only)

- When deploying or syncing updates to the Hugging Face Space (`weeasdwee/AI_BOT`), **ONLY push updated Python files (`.py`)** and backend configuration files (e.g. `api/`, `jobs/`, `scripts/`, `requirements*.txt`, `daily_job_config.json`, `Dockerfile`).
- **Mandatory HF Sync Manifest (`scripts/sync_to_hf_space.py`):** `FILES_TO_SYNC` MUST ALWAYS include:
  1. **All Daily Operations & Scheduling modules (Top Priority):** every EGX, Saudi, UAE/Qatar/Metals daily runner, price/news/disclosure sync, indicators/ML/systems, traps, Telegram dispatch, and scheduler module (`api/daily_*`, `api/saudi_*`, `api/gcc_*`, `jobs/daily_disclosures_sync.py`, `scripts/disclosures/sync_egx_disclosures.py`, `daily_job_config.json`, etc.).
  2. **All AI Chatbot modules:** the entire `api/agentic_chat/` package (`pipeline.py`, `market_registry.py`, `tools_execution.py`, `prompts.py`, etc.).
  3. **Every newly created or imported Python backend file:** whenever creating or importing a new `.py` backend module in `api/`, `jobs/`, or `scripts/` used at HF runtime, immediately add it to `scripts/sync_to_hf_space.py` (`FILES_TO_SYNC`) and verify zero missing runtime imports before syncing.
- **NEVER** push frontend Next.js files (`web/`), UI assets/images, Android APKs, docs, or non-Python packages to Hugging Face. The HF Space runs the Python backend & bots only.

## AI Chat Architecture (Agentic Function Calling)

- All user chat queries are routed permanently through the pure LLM-driven Agentic architecture in the Python FastAPI backend (`api/agentic_chat/`), running on Hugging Face Space (`weeasdwee-ai-bot.hf.space`) in production and `http://127.0.0.1:8000` locally, completely eliminating Vercel Active CPU. Next.js proxies/rewrites `/api/ai-chat` directly to the Python backend.
- DeepSeek-V3 determines user intent and selects from the 9 available tools in parallel (`get_stock`, `get_stock_levels`, `manage_portfolio`, `get_market`, `get_recommendations`, `get_technical_scan`, `get_accumulation_stocks`, `get_news`, `get_comparison`).
- Do NOT re-introduce brittle regex intent routers, rigid keyword blocklists, or mechanical symbol substitutions (e.g., swapping `ADRI` for `ADCI`) that break Egyptian dialect, Nile market stocks, or multi-turn queries.
- Tool executions must always query Supabase directly with explicit column projections and strict `limit()` clauses.
- Public read-only tool results (`get_stock`, `get_market`, `get_recommendations`, `get_technical_scan`, `get_news`, `get_fair_value`, `get_sharia_cleanser`, ...) are cached per Cairo trading day in `web/src/lib/ai/tool-result-cache.ts`. Never add portfolio, alert, automation or live-quote tools to that allowlist: they read `userId` or must stay intraday. Disable the cache with `TOOL_RESULT_CACHE=off` if it ever misbehaves.
- Detailed architecture, Python backend engine (`api/agentic_chat/`), and historical reviews are in `docs/chatbot-python-agentic-architecture-2026-11-10.md`, `docs/chatbot-current-architecture.md`, and `docs/chatbot-agentic-architecture-2026-10-08.md`.
- **Mandatory Pre-Deploy Chat Invariant Gate (`scripts/verify_chat_invariants.py`):** Before committing, pushing, or syncing ANY change to `api/agentic_chat/`, `api/portfolio_or_optimizer.py`, `api/scheduled_automations_worker.py`, or stock alias modules, ALWAYS run `python scripts/verify_chat_invariants.py` and confirm `[PASS]` (`py_compile` + AST `FILES_TO_SYNC` import parity + all 9 offline regression suites).
- **Mandatory Chat Audit Workflow (`"راجع الشات"`):** Whenever the user asks to review or audit the chatbot (`"راجع الشات"` / `"راجع ردود الشات"`), ALWAYS execute the full protocol in `.agent/skills/chat-audit/SKILL.md` (logic & math accuracy, `guard_warnings`, user corrections/complaints, VIP & DeepSeek Prefix Cache rates, token/USD cost, latency percentiles, recent commit impact, and P1/P2/P3 fix backlog — using `scripts/audit_chat_cost_and_latency.py` and targeted table queries, NEVER `query_logs`) and record the dated findings in `docs/CHAT_COST_TOKEN_LATENCY_TRACKER.md` strictly locally without pushing to Git or Hugging Face unless explicitly authorized.
- **Mandatory Grounded-Disclosures Freshness Check During Chat Reviews:** Whenever reviewing/auditing the chatbot, ALWAYS review the latest updates on EGX disclosures from the new grounded system and include them (or their absence/staleness) in the audit findings and backlog: verified rows in `egx_disclosures` (`metadata.grounded_disclosure` — PHGC, EGTS, etc.), recent `egx_disclosure_revisions` and `egx_disclosure_source_documents`, the `egx_disclosures` step in recent `daily_job_runs`, live-run outcomes (`published` / `needs_review` / `source_read_failed` / `model_deferred` / `missing_required_facts`), mirror fallback (`foudalens.com`) and HF OCR availability, and whether chat/report answers reflect the verified grounded rows correctly under `EGX_GROUNDED_DISCLOSURES_CHAT=verified` / `EGX_GROUNDED_DISCLOSURES_REPORT=verified`. Use targeted table queries (never `query_logs`) and reference `docs/grounded-egx-disclosures-local.md` and `docs/egx-grounded-disclosure-archive.md`.

## Google Search Console & SEO / GEO Intelligence

- Official API integration via Service Account (`egxbots-seo@neon-dryad-454519-r2.iam.gserviceaccount.com`).
- Full documentation and usage guide: `docs/GOOGLE_SEARCH_CONSOLE_INTEGRATION.md`.
- Tool for immediate query, ranking, and opportunity auditing:
  ```bash
  python scripts/seo/gsc_audit.py --action wins
  ```
- Before creating or modifying public SEO/GEO routes, consult `gsc_audit.py` to identify high-impression / low-CTR pages (e.g., stock symbols with thousands of impressions on Google page 1).

The current resource review and prioritized implementation candidates are in `docs/resource-usage-review-2026-10-05.md`.

## ⚡ Vercel CPU Conservation & Hugging Face Offloading Playbook

> **MANDATORY READ:** `docs/VERCEL_ZERO_CPU_ARCHITECTURE.md` is the canonical reference for the zero-CPU Vercel architecture (edge rewrites, 1-week ISR, tag-based Run-1/Run-2 invalidation, client-side freshness guards, HF cache maps, postgrest 0.16.11 rules) and its design-pattern glossary. Every agent must follow its checklist before adding or changing any page, API route, cache, or query.

To stay comfortably inside Vercel Hobby limits (Fluid Active CPU, Fast Origin Transfer, and ISR Writes) while keeping latency low, ALL new features and updates MUST follow these architecture, algorithmic, and security standards:

### 1. HF-First Compute & Rewrite Routing (`0` Vercel Active CPU)
- Keep Vercel focused strictly on SSR/ISR UI pages, auth session cookies, and lightweight Edge/BFF glue that cannot run elsewhere.
- Route high-traffic API endpoints, webhooks, email campaigns, AI inference, market scanners, candles, symbol search, quota checks, and analytics directly to the FastAPI backend on Hugging Face (`weeasdwee-ai-bot.hf.space`) via `beforeFiles` rewrites in `web/next.config.js` (gated by `OFFLOAD_TO_HF !== "false"`).
- Using `beforeFiles` rewrites bypasses Next.js App Router serverless functions (`0` Fluid Active CPU) while preserving local `route.ts` fallback files for Jest contract tests and `OFFLOAD_TO_HF=false` debugging.
- Never call heavy database aggregations or LLM loops inside Vercel Server Functions when Hugging Face + Supabase can execute them once and cache the result.

### 2. Algorithmic Performance & Smart Caching
- **Bounded LRU + TTL + SingleFlight (`api/perf_utils.py`):** Protect every hot backend read path with `BoundedTTLCache` (O(1) `OrderedDict` LRU eviction, bounded memory, automatic TTL expiry) paired with `SingleFlight` request coalescing so concurrent burst traffic collapses into one upstream query.
- **Parallel Independent I/O:** Use `ThreadPoolExecutor` / `asyncio.gather` whenever an endpoint needs multiple independent reads (e.g. `user/quota`: profile + subscriptions + usage counters + founding-member count in parallel).
- **Debounced Revalidation (`api/cache_invalidation.py`):** Deduplicate cache tags and respect `REVALIDATE_COOLDOWN_SECONDS` (default `900s`) before calling Vercel `/api/revalidate` so clustered pipeline steps never trigger redundant ISR rebuilds. All jobs and publish actions MUST call `api/cache_invalidation.py` (`invalidate_cache_tags` / `invalidate_daily_cache`), never raw `/api/revalidate` HTTP requests.
- **Edge HTTP Caching Headers:** Public unauthenticated daily payloads MUST return `Cache-Control: public, s-maxage=900, stale-while-revalidate=3600` (with appropriate `Vary` when entitlement affects output); authenticated or user-specific payloads MUST return `Cache-Control: private, no-store, max-age=0`.

### 3. Compact Database Queries & Smart Projections
- **Targeted Column Projections:** Never run `SELECT *` on large or medium tables (`stock_prices`, `recommendations`, `scan_results`, `user_usage`, `telemetry_events`, `market_cache`). Always select only the exact columns serialized in the response.
- **Strict Bounded Limits & Indexed Filters:** Every list/search query MUST apply indexed equality/range filters and explicit `.limit(n)` caps (clamp user-supplied `limit` parameters server-side).
- **Zero-Allocation Hot Paths:** Normalize symbols, validate inputs with precompiled regexes, and strip sensitive or unneeded fields before caching or JSON serialization.

### 4. Zero-Trust Request & Entitlement Security
- **Verified Identity Only (`resolve_verified_viewer`):** Never trust client-supplied `is_pro`, `user_id`, or `tier` query/body flags on HF endpoints. Extract bearer tokens or `@supabase/ssr` cookies via `api/agentic_chat/auth_guard.py`, verify via Supabase Auth (`get_user` cached briefly by SHA-256 token hash), and verify active entitlement (`subscriptions` table + `paymentsEnabled` gate).
- **Timing-Safe Secrets & Input Sanitization:** Compare internal keys (`x-admin-key`) with `hmac.compare_digest` (failing closed when unset), verify webhook signatures (`svix` HMAC on Resend webhooks), and validate ticker/exchange/metadata keys with strict regex allowlists.
- **Per-User Isolation:** Never mix user-specific quota, portfolio, or unlocked PRO fields into shared public cache keys.

### 5. Mandatory ISR & Zero-CPU Anti-Regression Checklist
- **Cookie-Free Public ISR Pages:** Never call `createSupabaseServerClient()`, `cookies()`, or `headers()` inside public ISR pages (`export const revalidate = ...`) — reading cookies forces Next.js dynamic SSR on every visit and disables Edge/ISR caching. Always use `getPublicMarketClient()` or `fetchHfPublicJson()` wrapped with `React.cache()`.
- **Single-Region Pinning (`fra1`):** Every public ISR page (`revalidate = 604800`) MUST declare `export const preferredRegion = "fra1";` so all regions share one Data Cache / KV namespace instead of cold-rebuilding per edge region.
- **Offload Heavy Public Aggregations to HF:** Never query multi-hundred-row Supabase tables directly from Vercel SSR (`disclosures`, `fair-value`, `stock-directory`, `gcc-metals-directory`, `reports-archive`); serve cached endpoints from `api/routers/offload_public.py` (`BoundedTTLCache` + `SingleFlight`) via `fetchHfPublicJson()`, and never select unused large columns (e.g., `raw_content`).
- **Centralized Debounced Revalidation:** Never bypass `api/cache_invalidation.py` with direct `/api/revalidate` calls; preserve `REVALIDATE_COOLDOWN_SECONDS` (default `900s`) debouncing and avoid `revalidatePath("/", "layout")` on routine updates.
- **Full Multi-Market Pre-rendering & Edge Redirects:** `generateStaticParams()` on dynamic SEO routes (e.g., `/stocks/[symbol]`) MUST cover all active markets (EGX + TASI via weekly directory caches), and canonical suffix redirects (`.sr`/`.sa`/`.tadawul`) MUST live in `web/next.config.js` `redirects()` at 0 Vercel CPU.
- **CDN & Origin Transfer Guard (`prefetch={false}` + Static Cache + Direct HF):** Every `<Link>` inside global chrome (`Header`, `Footer`), directories, and tables MUST pass `prefetch={false}` so browsers do not fire unsolicited RSC prerender requests. Static `public/` assets (`logos/`, `favicon_io/`, `manifest.json`) MUST carry long-lived `Cache-Control` headers in `web/next.config.js`, tiny repeated icons (`apple-touch-icon.png`) MUST use `unoptimized`, and heavy unauthenticated public browser fetches (candles, disclosures listing, market status/breadth, technical/traps/unusual scanners, dividends, symbol search) MUST go through `hfPublicFetch` (`web/src/lib/hf-browser-client.ts`) directly to Hugging Face (NEVER cookie-authenticated routes).

## 💳 Subscription Tiers, Capability Isolation & Payment/FRA Architecture

- **Canonical Reference:** Always follow `docs/PRICING_AND_ENTITLEMENTS_ARCHITECTURE.md` before changing plans, pricing UI, quotas, checkout triggers, or Telegram VIP access.
- **3-Tier Retail Split:** `chat_only` (100 EGP / 10 SAR), `vip_only` (100 EGP / 10 SAR), and `pro` Full Bundle Hero (150 EGP/mo, 750 EGP/6m, 1,350 EGP/1y; 15 / 75 / 135 SAR; EasyKash `tasi` billing mapped via `_SAUDI_SAR_EXCHANGE_MAP`), plus `lifetime` (2,250 EGP / 225 SAR).
- **Founders 50 & 100 EGP Protection:** Applies strictly to the Full Bundle (`pro`, `pro_6m`, `pro_1y`); never grant Founders status or discounted Full Bundle rates from `chat_only` or `vip_only`. Preserve the `COALESCE(new.customer_note, '') NOT ILIKE 'Market: tasi%'` bypass in `public.check_founders_checkout_amount()`.
- **Strict Capability Isolation:** Gate AI Chat (`350`/mo), Vision AI uploads (`403 PRO_REQUIRED`), `15`-stock portfolio (`record_portfolio_transaction`), portfolio rebalance, and scheduled automations strictly on `has_chat_pro` / `egx_chat_pro_active`. Gate VIP Telegram channel invites strictly on `has_vip_access`. Reserve `is_pro` / `egx_pro_active` solely for shared zero-delay site signals and paid backtests.
- **EasyKash-Only & FRA Compliance:** EasyKash (`DirectPayV1/pay`) is the sole approved payment gateway — never promote InstaPay or manual external wallets. Keep all copy strictly SaaS analytical tooling for personal research/education per `docs/fra-submission-dossier/` (no advisory/recommendation claims or profit guarantees).




## Git workflow invariant

- The only allowed branch is `main`. Never create or switch to another branch, worktree, or detached working checkout; all agents and reviewers must work directly from the existing `main` checkout.

## EGX BOTS / stokscan_AI: main-only Git workflow (mandatory)

- This rule applies to all work on EGX BOTS (`E:\stokscan_AI`, `free1254141/egxbots`) on every computer, including delegated agents, reviewers, Codex, and temporary checkouts.
- `main` is the only permitted working and release branch. Never create, switch to, or push another branch, including feature, fix, review, backup, temporary, or agent-generated branches. Never create a Git worktree or detached-HEAD working checkout for this project. Disable or avoid any automatic branch/worktree workflow.
- Before editing, verify the checkout is on `main` with `git branch --show-current`, and inspect `git status --short --branch`. If it is not on `main` or a conflicting checkout is required, stop and report the blocker; do not create another branch or disturb existing work. Use a normal working directory, non-Git scratch files, or a patch for isolated review and coordinate edits on the same main checkout.
- Keep changes on local `main`, review diffs and test before committing. Push only to the existing `main` branch after explicit user authorization, retaining the existing deployment restrictions. Never use pull-request workflows that create a branch; never force-push, rewrite published history, or delete existing branches/worktrees without separate explicit authorization. Existing remote-tracking refs and historical graph lines are not permission to create branches.

### Mandatory linear main synchronization for this project

- Before starting any task, including after a handoff, and again immediately before committing or pushing, verify git branch --show-current is main and inspect git status --short --branch. Fetch with git fetch origin main. Compare git rev-list --left-right --count HEAD...origin/main. Stop on fetch failure or an unexpected checkout.
- If clean and only behind, run git pull --ff-only origin main before working. If dirty and behind, preserve local edits and coordinate with their owner before integrating. Never discard, silently stash or commit unrelated work. If aligned or only ahead, preserve existing changes and inspect any unpublished commits.
- Never create a merge commit, including via git merge, pull, Sync Changes or automatic conflict recovery. If both sides advanced, inspect git log --left-right --cherry-mark HEAD...origin/main and verify the local commits are unpublished and safe to replay. Only on a clean main with no local merges, use git rebase origin/main for those unpublished commits. Never rebase published commits. Stop on conflicts, ambiguous ownership or unsafe history. After a replay, review the combined changes and rerun affected tests.
- Immediately before an authorized push, fetch again, verify git merge-base --is-ancestor origin/main HEAD succeeds and git rev-list --merges origin/main..HEAD is empty. Push with git push origin main only. On rejection repeat these checks. Never force push. After push fetch again and verify identical HEAD and origin/main plus git status --short --branch. Report concurrent edits separately. Coordinate simultaneous writers.
