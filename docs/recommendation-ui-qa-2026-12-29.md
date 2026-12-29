# Recommendations UI QA — 29 December 2026

## Scope

Read-only production browser inspection and local deterministic testing, following the supplied DevTools guide. Existing model weights and strategy thresholds were retained. No trade, trial activation, payment, customer notification, production job, or deployment was triggered during this QA. The production site was inspected using an existing signed-in session; no credentials, portfolio details, or private network payloads were retained.

## Production observation before the UI fixes

- Viewed `/scanner/backtests?tab=bots` through the Opportunities navigation, reloaded, opened medium, short, intraday and comparison views. Browser console error/warning reads returned no entries in this round, including no React #418. This is not proof that the intermittent hydration issue is resolved for other browsers or sessions.
- Final visible closed archive counts were medium 156, short 291, intraday 187. All three showed zero active signals after their data arrived. The short view showed a verified 29 December session. These are visible archive counts, not a count of independently validated trading outcomes.
- Reproduced a misleading UI transition: medium and intraday archive buttons displayed zero before their requests completed; the intraday list reported no matching signals before the data arrived. The counts subsequently populated. This is distinct from absence of qualified new signals.

## Local changes and checks

- `RecommendationsTable.tsx`: scope initial request completion to viewer/market/view, distinguish pending, unavailable and verified counts, do not auto-pick a strategy based on an unverified zero; reject unavailable/malformed sibling counts; key the short and intraday components by viewer and market.
- `FastScannerTab.tsx`: show load/unavailable status instead of an empty list, suppress unverified counts and calendar/statistics, require both lists in the response, ignore late responses after market change or unmount.
- `ShortSwingsTab.tsx`: do not present a zero archive or empty list/calendar before verified data or after a failed request.
- Regression tests: `FastScannerLoading.test.tsx`, `ClosedRecommendationNotification.test.tsx`, `short-swings-session-ui.test.tsx` — 17 pass in the final targeted run with `net.Socket.connect` blocked in-process. The existing closed-notification assertions now use the actual accessible dialog name including the exact symbol; historic identity and price isolation assertions remain intact. This is component testing with mocked reads.
- Backend offline tests, socket connect/connect_ex blocked and pytest plugin autoload disabled: 31 pass across `test_fast_scan_limit_contract.py`, `test_model_market_return_contract.py`, `test_ml_score_session_integrity.py`, `test_egx_v2_trade_upgrade.py`. These exercise scan limits, index return causality, paired session score storage and EGX model gates. They do not establish financial performance.
- TypeScript `tsc --noEmit --pretty false --incremental false`: pass. Earlier targeted FastScanner coverage (before final calendar display guards) was 42.25% lines, 17.92% branches; no claim of full coverage. The broader combined navigation run was interrupted after stalling, and is not counted as passed.
- Local EGX and KING SHA256 still match the approved November artifacts (`68fb3dd1…`, `a44e0a47…`). No model replacement.

## Limits / next check

- Production readiness of an independently triggered release needs confirmation; use the reported Vercel deployment status and browser recheck after it reaches READY. No new deployment from this QA.
- A physical Android device, authenticated QA state-changing flows, cold-cache throttled measurements, and live network waterfall evidence were not exercised. The current user browser console and mock-based tests do not substitute for these.
- Forward financial performance, the next normal scheduled run, and whether additional opportunities satisfy all filters still require prospective data. Do not lower thresholds for the sake of issuing a fixed number of signals.
