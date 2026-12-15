# Trial conversion: local continuation after Git sync (15 Dec 2026)

## Git baseline

Fast-forwarded local `main` from `45bb9a15` to `93752fdb`. The three incoming commits added Android push diagnostics, mobile authentication/onboarding improvements, and a refreshed trial conversion journey. Their new `trial_growth_funnel` database aggregate and mobile onboarding UI replaced older local versions during merge resolution. This report describes only local, unpushed continuation.

## Local changes retained

- Decode a successful trial activation RPC result when the PostgREST client raises with a stringified scalar payload; parse data safely with JSON or Python literal parsing.
- Add an authenticated, owner-scoped trial chat usage endpoint and show the actual count in the expired-trial prompt. Scheduled automation messages are excluded. Responses are private and not cached.
- Offer three optional first-question goals after trial activation. Selecting one places an editable draft in chat; it does not submit a chat request automatically.
- Route the usage endpoint to the Hugging Face backend under the existing offload configuration.

## Verification and release boundary

The backend suite passed 48 tests, including stringified RPC and owner isolation/counting cases. The frontend trial suites passed 15 tests, including selected goal draft behavior. TypeScript checking and the production web build passed. A local production server rendered and completed the trial-goal interaction at 360×640, 390×844, and 412×915 mobile viewports. No messages, campaigns, Git push, Hugging Face deployment, database migration, or Vercel deployment were initiated by this local continuation. Physical APK and iPhone payment/notification flows require device access and a released build; browser viewport checks only establish mobile web layout behavior.

The incoming `supabase/migrations/20261215082656_trial_growth_funnel.sql` is needed before publishing routes that call the new aggregate. Backend and frontend local changes should be released together; otherwise the usage endpoint will return 404 until the backend is deployed.

## Release update, 15 Dec 2026

After the owner explicitly requested upload, Python backend files were synced to Hugging Face revision `28cf0fd8f45811b26b93745ae0551f1cdf9bd616`. The earlier verification paragraph records the local test state before that deployment. Web changes await the once-per-Cairo-day Git/Vercel guard decision; no second web push was made at the time of this update.
