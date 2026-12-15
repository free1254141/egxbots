# Mobile authentication and getting started — 2026-12-15

Base revision: `0a7626ed4dd785bc09a68fff32ba03b306c65342`.

## Result

- Shared Arabic/English, light/dark login and signup screens, Google first, with labeled 48px controls and 16px mobile input text.
- Password recovery request and password update screens, expired-session handling, matching-password validation, and a clear email-confirmation result when signup does not return a session.
- Same-origin return destinations preserved across email login, Google OAuth and signup email confirmation. External and looping auth destinations fall back to `/profile`; admin routing remains intact.
- Compact auth header/footer, without bottom navigation, chat overlay, market picker or install promotion covering the forms.
- Market picker waits for authenticated use outside auth pages, uses compact mobile cards and scrolls within the viewport.
- An inline profile getting-started card offers stock analysis or portfolio tracking. Completion is scoped to the signed-in user; the guide can be reopened afterward or from the global menu.
- Three-step guide uses a symbol matching the selected market, explains elementary concepts and leaves advanced terms optional. No profit guarantees or suggestion of brokerage execution.
- Trial activation requires a deliberate button click. Telegram setup opens only by user action. Closing trial success never starts chat. Tutorial/trial suggestions fill editable drafts and never submit a message automatically.
- Dialog keyboard focus is contained and restored; Escape closes dialogs. Dialogs scroll within dynamic viewport height.

## Validation

- 71 targeted offline tests across 10 suites, including auth destinations, signup confirmation, recovery, explicit trial activation, dismiss semantics, tutorial drafts, account-scoped setup completion, and existing chat/mobile-navigation regressions.
- `npx tsc --noEmit --pretty false`: passed after the final functional edits.
- `npx next build --experimental-build-mode compile`: passed. This is a compile-stage production check, **not** a completed prerender/deployment; it used placeholder auth environment values and did not generate market pages or invoke paid AI providers.
- `git diff --check`: passed.
- Browser connection to the local dev server failed (`ERR_CONNECTION_REFUSED`). No phone screenshot or physical-device result is claimed.

## Review artifact and blockers

A self-contained mobile UI review file, `egxbots-mobile-preview.html`, was saved to the user's Library. It bundles the modified components with inert authentication/account fixtures and provides 320/360/390px review frames, Arabic/English, light/dark controls. It is a component preview, not evidence of a live authenticated session or actual screenshot.

A Vercel preview publishing attempt was rejected by automatic approval review because external deployment/sharing of the local edits was not considered explicitly authorized. No deployment was created. Do not work around that rejection. Obtain explicit authorization before publishing a preview; repository rules additionally require explicit authorization before any Git push. Production is unchanged.

## Existing APK

`android/twa-manifest.json` points the existing `com.egxbots.artoro` TWA at `egxbots.com` and starts `/chat?source=twa`. These web UI changes use the shared site routes and require a web release, not a new APK binary. After authorized release, verify the existing installed app, a real Google/email login, a recovery email link, and 320/360/390px layouts. No signing keys, Android package/version identifiers, permissions, or database entitlements changed.

## Published first release and reviewed brand follow-up

The first functional release was published to GitHub `main` at `2a2ea472bc6eb36a92fc851e37bab2cc9cf3a1fd`. Vercel production deployment `dpl_Bsc1h2pKSNXn34qoXsnMrKnrMu8n` reached READY; live `egxbots.com/login` and its recovery link displayed the new screens. Actual language and theme controls were checked on the live recovery screen: English/LTR and dark mode persisted across reload, and Arabic/light mode was restored afterward. No credentials or recovery emails were submitted.

The user then requested landing-page visual consistency. A follow-up replaces the green/rounded styling with landing-page yellow/gold, square corners, thick black/white borders and offset shadows. It also aligns market selection and optional trial/Telegram dialogs, and fixes RTL guide counters. It preserves the existing financial meanings of unrelated market colors.

Validation of this follow-up:
- 76 offline tests across 10 suites, including changing language without losing form input or the current tutorial step.
- TypeScript check and diff whitespace check passed.
- 40 browser layout cases on actual modified UI components with inert account/auth fixtures: six views at 390px in both themes/languages, plus login and guide at 320/360px in all four combinations. No horizontal overflow or theme/language mismatch was observed. Native browser scrollbars can reduce the 320px English content area to 305px; it still did not overflow.
- Eight JPEG screenshots and a corrected standalone HTML preview were saved to the user's Library.
- Review-only staging URL: https://egxbots-e82b5wwx4-egxbots.vercel.app . This is a UI fixture, not a real authenticated account or physical APK session.

The branding follow-up is local and staged for review, not yet pushed to GitHub or production. The repository's once-per-Cairo-day frontend deployment guard now applies because the first release was already published today. Ask for an explicit override for a second production release before publishing this follow-up. Existing authorization to continue the first release was honored; no extra production deployment was made for the branding changes.
