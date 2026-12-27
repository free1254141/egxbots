# Backend synchronization record — 27 December 2026

Reference snapshots: GitHub `free1254141/egxbots` main `1f7f984baf2fa622c899eed7e471a212a18d0167`; HF Space `weeasdwee/AI_BOT` `a1dc2c0980c1841fc86fa31bdf8125e369316c48`. The 12 runtime files below differ between these snapshots. The synchronized version of each listed file is the exact HF blob. This record documents the intended reconciliation; it does not by itself certify publication, a live deployment, or Windows synchronization.

## Source identity

| File | main blob (before sync) | HF blob (source) |
|---|---|---|
| `api/daily_bot_run.py` | `9ee3993f42c2e8444d567eaacb562627ff611ec4` | `d74bdab999d2c8251928d6bee5f87a5dbec9e6a7` |
| `api/scanner_alerts_engine.py` | `ec709200e947ff9e98e3ce6699d73add6d90b911` | `54ce74bc8768a4a3db9742e06bd508eab8fb4e78` |
| `api/scanner_history_evidence.py` | `38361fa4c6f8a63e4fa41b7e2c0d3d4d26ae95e6` | `5178e6b7f45f55fa456a5da9b4cb8ebe5df3c455` |
| `api/short_swings_engine.py` | `c251a4d305acf4045367f76d1f08f7594deafe5a` | `38ed1c01e745008b4480306d070e3f7c66e7f79b` |
| `api/agentic_chat/deterministic_calc.py` | `b04eba7e3344cfb972d6bf89a80e2f360e489b66` | `e658f5fb8f87fab81b8cf723017cb5d8fbc48cb4` |
| `api/agentic_chat/image_portfolio_evidence.py` | `9e655a6119128f5f1cd491355fd4e8fc10fb711e` | `04fec048a579d25b96af047feb31f441b7750c1c` |
| `api/agentic_chat/output_guard.py` | `7b0343ed3b63ad4f575f5093bbbf72dd8a2c23c2` | `f3c6ca7f9c40a658c8f6e877eda09a244cd5cfb4` |
| `api/agentic_chat/prompts.py` | `e2667e2ee336833726d8c716e63e71b8451df04a` | `607385fe9f9d2448e6cc69c613b7be1696d1b761` |
| `api/agentic_chat/tools_execution.py` | `f8e20f0b21bea43906c212314cb9e60e4fb3b036` | `2977dd4ab5e7b883aec509826ba913b5bf9b74b4` |
| `scripts/disclosures/egx_official_feed.py` | `5888490f0e78d4ee66c533f6e12f834c22c7637f` | `e9fc4d09fc4065e8921e04d78238a9541373bd30` |
| `scripts/disclosures/grounded_sources.py` | `8a05dd5bceb7095bbe697701e58ba99428ad6083` | `5d0ed873af9d0b468764bfc794e548ee46cec516` |
| `jobs/daily_disclosures_sync.py` | `b1ff8c5bb4b342149626621d9158bccc85b4896f` | `0a9522f2cc0d6c77e24fd28c39dc789a759704ee` |

## Scope

- ARTORO (five modules): evidence-bound arithmetic, cash/fees accounting, image totals and requested scope, RSI/EMA comparisons, output coverage, and differentiation of scanner observations from verified trades.
- Three official-disclosure modules: current-day priority (up to 10 of a stable 20-document selection), next-day requeue of needs-review items only when official attachment identity changes, delayed publication retries, source-check freshness and selected/published dates.
- Four systems/daily modules: non-destructive indicator upserts, recovery of exactly the previous completed EGX session baseline, actual per-symbol provider timestamps, bounded quote-cache batches, and separate price-only monitoring versus technically eligible entry evidence. Strategy thresholds, model weights and session windows were not changed by this reconciliation.

The December 27 disclosure close step ran at approximately 17:19 Cairo, before official notices at 17:37–17:51. This synchronization includes the selection and freshness improvements above; it does not introduce delayed paid scheduling, durable cross-restart day claims, or recover those missing filings.

## Verification at preparation

- All 12 candidate Git blob hashes matched the HF source; Python compilation succeeded for all 12.
- Focused standalone chat regression groups: 7/7 passed. Focused standalone disclosure groups: 6/6 passed.
- Partial chat pure suite: 45 passed, 4 failed because required modules were absent, and 4 skipped.
- Earlier scanner suite: 55 passed / 19 failed after the repair, compared with 36 passed / 19 failed at baseline; the same 19 failures remained.
- Full source archive gate re-run in isolated, pinned test dependencies with synthetic Supabase credentials and outbound network blocked: both baseline and synchronized candidate passed compilation of 86 files, manifest parity for 36 modules and the static architecture contracts. The full pytest run with AnyIO (asyncio and Trio) had **632 passed, 5 failed** on both versions, with exactly the same five Trio-only exceptions (the production code uses asyncio-specific event loops). No new failed test IDs were observed; the mandatory full gate is not green.
- New regression suites (`api/tests/test_chat_dec27_pm_regressions.py`, `tests/test_disclosure_queue_dec27.py`, `api/tests/test_scanner_egx_data_integrity.py`): **35 passed**, 1 warning, actual full source archive; no live credentials or provider requests.

No live model calls, market jobs, customer communications or Supabase writes were made while preparing the synchronization. See the current architecture and daily operation documents for the operational design. Only main is permitted; no branches or worktrees were created.
