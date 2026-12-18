# Agent Workflow and Rules

## Workflow
```mermaid
graph TD
    Planner --> DeveloperAgent[Developer Agent]
    DeveloperAgent --> QAReviewer[QA Reviewer Agent]
    QAReviewer --> Check{Passed?}
    Check -- Yes --> NextTask[✅ Pass - Next Task]
    Check -- No --> DeveloperAgent[❌ Fail - Back to Developer]
```

## Core Agent Rules
- **Rule**: After completing every task, the Developer must invoke the QA Reviewer.
- **Rule**: No task may be marked complete until the QA Reviewer returns PASS.
- **Rule**: If FAIL is returned, the Developer must fix all issues and repeat the review.
- **Strict Git Push Rule**: **NEVER** push to Git (`git push`) automatically under any circumstances. Always wait for explicit user authorization.
- **Once-Per-Day Web / Vercel Deploy Rule (Vercel Hobby Quota Guard)**: **NEVER** push frontend / `web/` updates to Git (triggering Vercel builds & cache invalidation) more than **ONCE per day** (Cairo date), because repeated Vercel deploys burn through the free Vercel Hobby cache quota. Batch `web/` edits locally into at most one daily Git push; push Python-only updates directly to Hugging Face Space (`scripts/sync_to_hf_space.py`). Before pushing `web/`, check `git log --since="00:00" --name-only -- web/` and warn the user if a web deploy already happened today.

## 🛑 Strict Resource Guard & Supabase Log Waste Prevention
All agents (Planners, Developers, QA Reviewers, Subagents, and AI tools) must strictly adhere to these rules:

1. **NO Broad Supabase Log Queries (Zero Log Query Waste)**:
   - **NEVER** use Supabase MCP tools (`query_logs`), Management API, or CLI to read remote logs during routine reviews, feature verification, healthy monitoring, or normal debugging.
   - Supabase `Log Query` usage measures the uncompressed gigabytes *scanned* in BigQuery/Logflare. A single broad scan burns 5–10 GB of the monthly allowance!
   - Always check application state and database tables directly instead of logs:
     * Check daily bot job status via `daily_job_runs` table with `.limit(1)` and targeted fields (`status, finished_at, error`).
     * Check Hugging Face / API status via local endpoint responses (`/api/health`) or local file logs in `logs/structured.json`.
     * Check error causes from thrown exceptions, stack traces, and local test runners, never from cloud log queries.

2. **Emergency-Only Log Inspection Protocol**:
   - If querying remote logs is strictly unavoidable (e.g. fatal unhandled edge function crash with no local trace):
     * Time window MUST be strictly limited to a maximum of 15 minutes around the event (`iso_timestamp_start`, `iso_timestamp_end`).
     * Must target the exact single service (e.g. `edge-runtime` or `postgres`), never all services.
     * The result MUST be cached in memory or a scratch file; **NEVER** re-query the same timeframe.

3. **Database Query Economy**:
   - Never run `SELECT *` on high-volume tables (`stock_prices`, `scan_results`, `stock_technical_indicators`). Always specify exact columns and strict `LIMIT` clauses.
   - Never write scripts or background tasks that poll Supabase in tight loops (`while True: fetch(); sleep()`).
   - Use deterministic offline unit tests and fixtures before invoking any live services or remote tools.

4. **Frontend & Polling Guard**:
   - Do not add rapid client-side network polling intervals (`setInterval < 30s`) in UI components.
   - Rely on Vercel Data Cache, SWR revalidation on focus/action, and event-driven updates.

5. **Agentic AI Chat Architecture & Integrity**:
   - All user chat queries are routed permanently through the pure LLM-driven Agentic architecture in the Python FastAPI backend (`api/agentic_chat/`), running on Hugging Face Space (`weeasdwee-ai-bot.hf.space`) in production and `http://127.0.0.1:8000` locally, completely eliminating Vercel Active CPU. Next.js proxies/rewrites `/api/ai-chat` directly to the Python backend.
   - DeepSeek-V3 determines intent and selects tools in parallel (`get_stock`, `get_stock_levels`, `manage_portfolio`, `get_market`, `get_recommendations`, `get_technical_scan`, `get_accumulation_stocks`, `get_news`, `get_comparison`).
   - NEVER re-introduce brittle regex intent routers, rigid keyword blocklists, or mechanical symbol substitutions (e.g. swapping `ADRI` for `ADCI`) that break Egyptian dialect, Nile market stocks, or multi-turn queries.
   - All tool executions against Supabase must specify explicit column projections and strict `limit()` clauses.
   - Reference documentation is maintained in `docs/chatbot-python-agentic-architecture-2026-11-10.md`, `docs/chatbot-current-architecture.md`, and `docs/chatbot-agentic-architecture-2026-10-08.md`.
   - **Chatbot Review Must Include Latest Grounded Disclosures:** Whenever reviewing/auditing the chatbot, ALWAYS check the latest updates on EGX disclosures from the new grounded system and include them in the audit: verified rows in `egx_disclosures` (`metadata.grounded_disclosure`), recent `egx_disclosure_revisions` / `egx_disclosure_source_documents`, the `egx_disclosures` step in `daily_job_runs`, live-run outcomes (`published` / `needs_review` / `source_read_failed` / `model_deferred` / `missing_required_facts`), mirror (`foudalens.com`) and HF OCR status, and how verified disclosures appear in chat/reports under `EGX_GROUNDED_DISCLOSURES_CHAT=verified` / `EGX_GROUNDED_DISCLOSURES_REPORT=verified`. Record stale/missing/misclassified disclosure context in the audit findings and backlog; see `docs/grounded-egx-disclosures-local.md` and `docs/egx-grounded-disclosure-archive.md`.

6. **Hugging Face Deployment Rule (Python Backend Only)**:
   - When deploying or syncing updates to the Hugging Face Space (`weeasdwee/AI_BOT`), **ONLY push updated Python files (`.py`)** and backend configuration files (e.g. `api/`, `jobs/`, `scripts/`, `requirements*.txt`, `daily_job_config.json`, `Dockerfile`).
   - **Mandatory HF Sync Manifest (`scripts/sync_to_hf_space.py`):** `FILES_TO_SYNC` MUST ALWAYS include **all daily operations/scheduler/pipeline/disclosures/GCC modules** (highest priority), **all AI chatbot modules (`api/agentic_chat/*`)**, and **every newly created or imported Python backend module**. Whenever adding a new `.py` runtime file in `api/`, `jobs/`, or `scripts/`, add it immediately to `scripts/sync_to_hf_space.py`.
   - **NEVER** push frontend Next.js files (`web/`), UI components, static images, icons, Android APKs, docs, or non-Python packages to Hugging Face. The Space only runs the Python bot/FastAPI backend.

7. **DNS & Vercel Direct Resolution Guard**:
   - The authoritative nameservers for `egxbots.com` are kept directly on Vercel (`ns1.vercel-dns.com`, `ns2.vercel-dns.com`).
   - **CRITICAL Egyptian ISP Guard:** Never proxy `egxbots.com` through Cloudflare's shared free proxy IP pools (`104.21.x.x` / `172.67.x.x`). Egyptian telecommunications providers (WE / Telecom Egypt, Vodafone) drop traffic to these Cloudflare free ranges at the DPI level, causing `ERR_CONNECTION_TIMED_OUT` for Egyptian visitors.
   - Traffic routes directly to Vercel's Anycast nodes (`76.76.21.21`, `216.198.79.1`).
   - Caching protection relies on Vercel Edge ISR (`Cache-Control: public, max-age=14400`) and SWR.
