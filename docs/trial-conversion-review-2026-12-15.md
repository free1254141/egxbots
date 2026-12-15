# Trial conversion improvements — 15 December 2026

## Ready locally; release pending

This batch includes the pending yellow landing-page identity update and a factual trial journey. No production campaigns were dispatched. The new SQL function and frontend/backend changes in this batch have not been deployed.

- Bilingual inline card: actual Cairo deadline, free access after expiry, explicit plan-selection action, shared authenticated quota cache, entitlement/visibility refresh, no network polling. Dismissal is scoped to account, expiry and stage. Paid and previously paid users are excluded.
- Activation means a user question within the trial. Conversion uses approved positive EasyKash orders and server activation/review timestamps from trial start through seven days after expiry. Direct paid signups remain separate. Matured rate excludes incomplete conversion windows. Registered cohort defaults to 90 days, capped at 180.
- Admin authorization and private/no-store responses remain. SQL security invoker; execute only service_role. Apply migration 20261215082656_trial_growth_funnel.sql before publishing routes.
- Existing welcome/expiry emails reserve a deterministic durable message before delivery. Provider idempotency, process lock, opt-out, paid-user and daily-budget checks protect delivery. Failed/uncertain claims require reconciliation rather than automatic retries. Missing credentials no longer count as successful sends.
- Welcome skips already activated users. Expiry email is daytime Cairo only, within final 24h. Day-one/day-two nudges stay opt-in and disabled by default. Existing expired-trial and other campaign paths remain outside the new durable dispatcher; this is not system-wide exactly-once delivery.
- Dashboard explains attribution, shows sent-only campaign counts and avoids claiming runtime automation settings are enabled.

## Validation

- PGlite fixtures passed: empty cohort, trial-window activation, conversion window, direct-paid exclusion, mature denominator, sent-only counts, service-only privileges.
- 18 marketing fixture tests passed, including reservation-before-send, duplicates, missing credentials, claim failure, successful-send/outcome-write-failure, paid exclusions and daily budget. Heavy stock/ML module stubbed; no live providers used.
- Frontend: 17 ChatWidget regressions, 9 stage tests, 5 card tests passed (Arabic/English, account isolation, explicit CTA, dismissal, auth hiding, immediate paid refresh).
- Python/TypeScript compilation and Next compile-mode build passed. Compile-mode is not full production prerender validation.
- Previous branded mobile review covered 40 view/theme/language combinations plus 320/360px widths. New card has component coverage; no authenticated phone screenshot was captured for it.

## Release

Apply and verify SQL, sync both changed Python modules via the existing HF manifest, then publish frontend in one batch after the daily deploy override or tomorrow. Verify quota/card/admin aggregates without triggering campaigns. No conversion uplift is measured yet; compare matching cohorts with complete conversion windows.
