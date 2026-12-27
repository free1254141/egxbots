# Portfolio image import: draft only, blocked before activation

Local design proposal, not a deployed migration or working feature.

## Intended semantics
- Authenticated user previews explicitly visible symbol, absolute quantity, and confirmed actual average_price. Unknown/missing average or quantity is a question for the user, not a fetched quote or guessed value. No symbols inferred from P/L.
- Existing matching rows are unchanged, new rows are adds, and differing visible rows are conflicts. Default add-only; corrections require explicit approval of the displayed replace-visible-rows choice. No unseen holding removed/closed, no additive buy, no cash mutation or fake transaction.
- Stable evidence ID comes from trusted backend's authenticated evidence/session record; DB creates opaque confirmation ID. Backend UI/Telegram must independently receive actual user confirmation and choice, and model must not directly execute apply. JWT alone does not establish human confirmation.
- Current subscription cap checked in DB on preview and apply (same 15/5 plan eligibility as current ledger). Changed plan/portfolio makes preview stale. Writes and idempotency result commit together. Replay does not add rows; conflicting evidence needs fresh approval. Updates preserve prior source and entry timestamp; new rows use registration time, not invented trade time. Snapshot import is not a ledger transaction.
- Both RPCs disabled by private activation row until prerequisites pass. Public invoker wrappers restricted to authenticated; private definer helpers use explicit auth.uid() owner scoping and pinned empty search_path, direct table access revoked. Confirm private schema is not exposed via Data API. No caller-supplied owner/tier.

## Exact blockers
1. 20260906_my_portfolio.sql adds quantity/source; 20261012092359_portfolio_transaction_ledger.sql creates the ledger RPC and event uniqueness. Latest executable definition is 20261119031500_fix_founders_trigger_and_portfolio_split.sql (5 basic versus 15 eligible paid/trial). Ledger locks profiles WHERE id=owner_id FOR UPDATE before writes.
2. This lock does not serialize existing direct writers. api/agentic_chat/tools_execution.py directly updates/inserts positions around lines 9385, 9404, 9492, 9522 (line numbers may shift); web/src/app/api/portfolio/route.ts calls direct bulk-add/edit helpers. They can read-modify-write outside the profile lock. Locking current visible rows does not block concurrent new rows or stale direct writers overwriting new data after commit. Global table locking per import would hinder unrelated users and still not fix stale legacy writers.
3. Tracked migrations lack canonical uniqueness invariant for normalized open symbols (only positions_user_status_idx and ledger position_events request uniqueness). Existing duplicate/case/incomplete rows need audited data review, never silently deleted/closed. Establish canonical market+symbol identity where needed. Draft is EGX-only and refuses duplicate visible holdings.
4. supabase/schema.sql does not contain full live positions/policy schema. Review current constraints, RLS, data precision and grants against read-only metadata and staging, including non-exposed schema settings.
5. Supabase CLI, psql, PostgreSQL, Docker and SQL parser are absent on attached Windows. No tooling installation or production connection to verify. Draft intentionally outside auto-run migrations, standalone fixture for disposable DB. Has not been executed or syntax-validated by PostgreSQL.

## Integration before enabling
1. Inventory every positions mutation path (chat, web bulk/profile edits, trade/cash ledger, service-role jobs/correction). Route all through shared atomic writers/common owner-lock contract. Test two concurrent writers, conflict/staleness, duplicate new open-row insertion, and independent owners. Verify retries once-or-fail; fix canonical unique identity only after audited duplicate resolution.
2. Register draft via Supabase CLI in development, run synthetic fixture and staging with equivalent RLS/grants. Confirm anon denied, authenticated cannot read/write private records or approve another user's token. Review schema exposure, role ownership and DB advisors. Establish cleanup of expired previews; retain minimal applied hashes/counts for replay.
3. Implement backend binding of screenshot evidence to authenticated owner/session, exact displayed rows and real user approval. Preview survives reload/unrelated conversation; stale approval requires fresh preview. Model read-only while awaiting confirmation; no mapping to add/buy. Web and Telegram parity.
4. Run isolated fixture, concurrency and integration checks, then user-approved synthetic owner-only staging/live smoke. No production migration, activation, customer portfolio edits or publish without separate explicit approval.

## Files/tests
- docs/portfolio_screenshot_atomic_import_proposal.sql: dormant draft SQL, no production apply.
- docs/portfolio_screenshot_atomic_import_fixture.sql: psql script guarded for fresh empty database scratch_portfolio_import_test; synthetic records only. Disabled activation, no portfolio write from preview, owner isolation, add-only conflict, stale fingerprint, 5-stock cap, canonical evidence and duplicate handling, missing average rejection, replay, explicit absolute update, no unseen/cash writes. NOT RUN.
- Example only after fresh local DB provisioned: psql -d scratch_portfolio_import_test -f docs/portfolio_screenshot_atomic_import_fixture.sql. Never run against Supabase project.

