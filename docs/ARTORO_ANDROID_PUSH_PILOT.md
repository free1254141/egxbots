# ARTORO Android notifications (Firebase Cloud Messaging)

This replaces the manual browser/Web Push enrollment path for the Android app.
The APK (`com.egxbots.artoro`; 1.0.8/versionCode 9 published 2026-12-22,
1.0.9/versionCode 10 published with full bridge diagnostics,
1.1.0/versionCode 11 published with native device-code registration,
1.1.1/versionCode 12 published 2026-12-23 with FCM token retry,
1.1.2/versionCode 13 published 2026-12-23 with approval-race fix,
1.1.3/versionCode 14 published 2026-12-23 with non-blocking token watchdog,
1.1.4/versionCode 15 published 2026-12-23 with Play services diagnostics) uses native
Firebase Cloud Messaging and the existing Firebase project `saas-stocks`.
Linking is automatic for an already-signed-in user: no logout/login and no
manual code entry (first-time OS notification permission on Android 13+ is
the only prompt).

## Architecture

- **Android app (TWA):** a Trusted Web Activity wrapping `https://egxbots.com`
  plus a native push module (`android/nativepush`, `NativePushBridge` /
  `NativePushLink`). The TWA relationship is proven by Digital Asset Links
  (`/.well-known/assetlinks.json`, relations `handle_all_urls` and
  `use_as_origin`, release certificate SHA-256 starting `04510bd4`). The APK
  is served from the Hugging Face CDN (`artoro.apk` in Space
  `weeasdwee/AI_BOT`) because Vercel protection blocks mobile downloads; the
  site download link carries a `v=NNN` cache-buster (currently `v=113`).
- **Web bridge:** `web/src/components/ArtoroNativeBridge.tsx`, mounted
  globally in `providers.tsx`. It receives the native ready announcement,
  acknowledges it (`artoro.ready.ack`), and drives enrollment for the
  signed-in account.
- **Server (web):** Next.js routes under `web/src/app/api/android-push/`
  issue one-time pairing grants, redeem them, and record journey diagnostics
  (`web/src/lib/native-push-diagnostics.ts`, `native-push-events.ts`).
- **Server (Python):** `api/artoro_native_push.py` on Hugging Face sends FCM
  messages (FCM HTTP v1, project `saas-stocks`) and mirrors Telegram
  deliveries to linked devices.
- **Supabase (main project `ai scanner`):** device records live in
  `public.market_cache` under `country = 'ARTORO_PUSH_DEVICE'` (the
  `artoro_push_devices` table exists but is unused because of a broken regex
  CHECK constraint); delivery events under `country = 'ARTORO_PUSH'`
  (`cache_key` prefix `artoro_push_event_`, dedupe via
  `artoro_push_delivery`); journey diagnostics in
  `public.artoro_push_diagnostic_attempts` (append-only attempts) and the
  `ARTORO_PUSH_JOURNEY` market_cache funnel. Only hashes of grants/device
  secrets are stored; diagnostics never contain an FCM token, grant, device
  secret or user id.

## Native device-code registration (1.1.0, replaces bridge dependence)

The web bridge proved unreliable in production (discarded MessagePort,
stale Chrome cache inside the TWA), so registration no longer depends on
web JS at all:

1. On launch, if not enrolled, the native app generates a 256-bit device
   code + device secret (only hashes leave the device), calls
   `device_start` on `/api/android-push/native`, and launches the TWA at
   `/api/android-push/approve?code=...`.
2. The approval route is server-only: it checks the Supabase session
   cookie, binds the pending device to the signed-in account, and
   redirects back into the app. No client JS, no bridge, no cache. A
   signed-out user is sent to login with a redirect back to approval.
3. The native app polls `device_poll` with its secret + FCM token every
   5s (10-minute expiry); once approved, the server registers the device
   directly and the app stores its secret as enrolled. Wrong secret,
   expired code, or account opt-out never link.
4. Already-enrolled installs skip all of this and keep the daily token
   refresh. The old bridge remains as a fallback only.
5. FCM token fetch (1.1.1): the first token generation after auto-init is
   enabled can exceed a single short wait on older Android/Play Services
   (observed `TOKEN_TIMEOUT` on Android 10 in 1.1.0, which killed linking).
   Token fetch now retries with escalating waits (20/30/45/60s, backoff
   2/5/10s) for transient `TOKEN_TIMEOUT`/`TOKEN_FETCH_FAILED`, polling
   keeps re-requesting the token every 15s until the 10-minute approval
   code expires, and `onNewToken` resumes a pending registration.

Race fixed in 1.1.2 (2026-12-23): the TWA approval visit can reach the
server before `device_start` (launch work queues ahead of it), and the
approval used to be discarded when no pending row existed yet; a later
`device_start` restart also reset approved rows back to pending. Both
1.1.0 and 1.1.1 requests therefore sat pending until expiry with no user
bound. Now approval-before-start is recorded and `device_start` merges
into it without resetting approval. The FCM token is fetched in parallel
with approval polling (token-less polls report `approved` and extend the
window), and journey diagnostics run on their own thread so
`registration_started`/`token_requested` are no longer stuck behind the
minutes-long registration task on the single IO thread.

Security: codes/secrets are 256-bit random, stored only as SHA-256
hashes, single-use, 10-minute expiry; approval requires the account
session; registration requires the device secret.

## The PostMessage port (root cause of the 2026-12-21/22 linking failure)

Chromium's Custom Tabs `PostMessageHandler` does **not** deliver native
messages as window `message` events. When the message channel opens, the
browser posts an **empty-string message `""` carrying the sole
`MessagePort`**; every native message after that (`artoro.native.device.v1`,
then `artoro.native.ready.v1`) arrives via `port.onmessage`. The original web
bridge ignored the empty message — discarding the only port — and waited for
ready on `window`, so it never arrived: the notifications page always
believed it was outside the app (0 linked devices, download instructions) in
every APK version, and the re-announce retries added in 1.0.7/1.0.8 could not
help because they were sent on the same discarded channel. The old unit tests
simulated the transport wrongly (ready on window with a port) and passed
while production was broken.

Fix (web-only, repairs the already-installed 1.0.8 without a new APK):
capture the port from **any** window message (empty, device or ready), listen
on it for ready/device/enrollment-result, ack with `artoro.ready.ack`, and
sync enrollment when ready arrives over the port. Regression tests simulate
the real Chromium transport (empty message with port, then device and ready
over the port). Native side additionally re-announces on a bounded schedule
(1.5–60s, new channel/port per attempt) until ack/enroll/signout, sends ready
before the device message, and reports each stage to the server (below).

## Linking flow (automatic)

1. User opens the app already signed in (or signs in inside it).
2. Native validates the TWA relationship, opens the message channel, and
   announces `artoro.native.ready.v1` over the port (repeating on the bounded
   schedule until acknowledged).
3. The web bridge captures the port, acks, records `signed_in`, asks the
   server for a one-time 5-minute pairing grant (`grant_issued`) and posts
   `artoro.enroll` with it over the port.
4. The app requests Android 13+ notification permission if needed (not
   applicable on Android ≤12), obtains the FCM token
   (`registration_started`), and redeems the grant with a device-held secret.
   The device record's `seen_at` refreshes and the account shows ≥1 linked
   device. `firebase_messaging_auto_init_enabled` is re-enabled after
   registration and the notification channel is created on app open, so
   delivery does not silently stop for registered users.
5. Fallback: `/profile/android-push` has a one-tap button that creates a grant
   and opens `artoro://egxbots/pair/<grant>`; the same exported activity handles
   the deep link and finishes automatically after linking.
6. Signing out on the website calls `disable_all`, and the native bridge also
   sends `artoro.signout` to the app so the linked device is revoked.
7. Silent exits are diagnosed, not swallowed: `local_opt_out`,
   `bridge_not_ready`, `signing_out` (with a stuck-flag recovery),
   `sync_paused`, `already_linked`, `signed_out`, plus a retry button
   («إعادة محاولة ربط الجهاز») instead of download instructions when the
   bridge was seen recently but linking did not complete.

## Diagnostics and admin monitoring

- `/profile/android-push` shows server/Firebase configuration booleans, linked
  device count, last seen time, a test-send button and clear errors.
- `/admin/android-push` (admin only) shows device count, recent devices, recent
  delivery events (accepted/failed/error codes), and can send a test push to a
  user or broadcast an app-update notification.
- Delivery events are logged in `public.market_cache` with
  `country = 'ARTORO_PUSH'` and `cache_key` prefix `artoro_push_event_` so no
  schema migration is required. Deduplication/reservations use
  `artoro_push_delivery`.
- Device-journey stages are logged in `public.market_cache` with
  `country = 'ARTORO_PUSH_JOURNEY'`, one row per (install, stage, failure
  code): `app_first_open`, `native_ready`, `signed_in`,
  `permission_requested/granted/denied`, `notifications_disabled`,
  `token_requested/received/failed/refreshed`, `grant_issued/failed`,
  `registration_started/succeeded/failed`, `linked`, `native_timeout`,
  `network_error`, `device_unregistered`. `/admin/android-push` shows the
  funnel as distinct installs per stage plus failure-code counts. Rows store
  only a hashed random install id, the stage and the code — never an FCM
  token, grant, device secret or user id. The APK reports `app_first_open`
  natively on launch, so the funnel no longer depends on the TWA message
  channel validating (the old web-only `native_open` counter stayed at zero
  for devices that linked through the deep-link fallback).
- Failure codes are stable across APK, web bridge and server:
  `PERMISSION_DENIED`, `NOTIFICATIONS_DISABLED`, `PLAY_SERVICES_MISSING`,
  `TOKEN_TIMEOUT`, `TOKEN_FETCH_FAILED`, `BRIDGE_TIMEOUT`, `AUTH_REQUIRED`,
  `GRANT_EXPIRED`, `DATABASE_WRITE_FAILED`, `ACCOUNT_OPT_OUT`,
  `TOKEN_UNREGISTERED`, plus `NETWORK_ERROR` / `ENROLLMENT_DISABLED` /
  `SUPERSEDED`. Transient codes (network, token timeout/fetch, bridge
  timeout, database write, expired grant) retry automatically with a fresh
  grant and again on connectivity return, app focus/resume and sign-in.
  `PERMISSION_DENIED` and `ACCOUNT_OPT_OUT` never auto-retry or re-prompt;
  they wait for explicit activation or a fresh app launch.
- Device rows still live in `market_cache` (`ARTORO_PUSH_DEVICE`) because
  `artoro_push_devices` has a broken regex CHECK constraint; fixing that
  table needs DDL access and a data migration, and is not required for the
  journey diagnostics above.
- The Python helper `api/artoro_native_push.py` exposes `/api/artoro-push/health`
  on HF (requires `x-admin-key`). It sends generic notification copy only;
  tapping opens the relevant authenticated page.

## Bridge diagnostics (server-visible stages)

So a linking failure is never blind again, native and web report each bridge
stage to the server allowlist: `bridge_validation_ok` /
`bridge_validation_failed`, `bridge_channel_ready` / `bridge_channel_refused`,
`bridge_port_captured` (web), `bridge_ready_acked`,
`bridge_announce_exhausted`, with failure codes `VALIDATION_FAILED` /
`CHANNEL_REFUSED`. A version change forces an immediate `native_ready`
report (the usual 24-hour suppression must not hide a new APK). Reading the
funnel: `native_ready` alone only proves the native side announced; linking
progress requires `bridge_port_captured` → `signed_in` → `grant_issued` →
`registration_started` → device `seen_at` refresh. SPA navigation does not
re-announce; a full app reopen does.

## Delivery states — `completed` is not delivered

A push event status of `completed` means **only that FCM accepted the
message (HTTP 200)**. It is never proof of delivery or display. Senders
persist the FCM `message_id` and record
`delivery_state: "fcm_accepted_only"` (`api/artoro_native_push.py`).
Firebase Messaging Reports also under-report here because the app sets
`firebase_analytics_collection_enabled=false`. Real delivery evidence is:
journey/diagnostic records, a refreshed device token/`seen_at`, and the user
seeing the notification on the device. Never report a notification as
delivered from `completed` alone.

## Verification checklist

1. Install the signed APK over the previous version (same package, same
   certificate, higher versionCode — no uninstall, account/data preserved).
2. Open it already signed in; do **not** log out/in.
3. Server-side: expect journey records for the new versionCode,
   `bridge_port_captured`, `signed_in`, `grant_issued`,
   `registration_started`, linked devices ≥1 and a fresh `seen_at`.
4. Send one bounded admin test push; confirm display on the device
   (foreground, background, locked screen) — FCM acceptance is not enough.
5. Unit/regression: bridge tests must simulate the real Chromium transport
   (empty message carrying the port, then device/ready over the port), never
   ready-on-window. Emulator note: the local API 29 emulator cannot resolve
   `egxbots.com`, so bridge/linking cannot be proven there; the owner's
   device is the proof.
6. Manual APK builds must include `-jvm` jars, `libs` jars and variant
   artifacts and resolve the highest dependency versions numerically
   (missing `androidx.collection` classes crashed 1.0.3–1.0.5 on open);
   verify open + logcat on the emulator before publishing any APK.

## Unified Telegram/Firebase events

Successful VIP/free Telegram deliveries in `api/daily_bot_run.py` are mirrored
to Pro/Free linked app devices via `notify_from_telegram_delivery` (daily
recommendations, adjustments, exits, short swings, market outlook, buy-hold
notices, weekly reports). Daily report dispatch and scheduled personal
automations have explicit hooks. Free devices only receive generic teaser copy,
never paid details; full content remains gated behind website auth.

## Environment

- Vercel: `ARTORO_NATIVE_PUSH_ENROLLMENT=enabled`,
  `ARTORO_ANDROID_PUSH_PACKAGE=com.egxbots.artoro`,
  `FIREBASE_SERVICE_ACCOUNT_JSON` (service account for `saas-stocks`),
  `NEXT_PUBLIC_ARTORO_PUSH_PILOT=1`.
- HF Space: `ARTORO_ANDROID_PUSH_MODE=enabled`,
  `ARTORO_ANDROID_PUSH_PACKAGE=com.egxbots.artoro`, and secret
  `FIREBASE_SERVICE_ACCOUNT_JSON`.

## APK signing and delivery

Release APKs are signed with the same release certificate as 1.0.1
(`SHA-256 04:51:0B:D4:55:C6:0E:CD:63:C9:85:7B:2A:F0:99:3C:0D:19:1A:17:89:16:E9:43:BF:7C:3C:8F:31:22:32:D7`)
so it installs as an in-place update. The file is served from the Hugging Face
CDN because `egxbots.com` WAF returns 429 to Android DownloadManager.
After installing, open the app, sign in, and allow notifications if prompted.
Test foreground, background, and locked-screen delivery; provider acceptance is
not proof of display.

## Firebase Console checklist (manual, needs project owner)

The client config `android/app/google-services.json` is **not in this repo**;
the Gradle build fails without it. Before building a release APK verify in
the Firebase Console for project `saas-stocks`:

1. An Android app with package `com.egxbots.artoro` exists (and
   `com.egxbots.artoro.pilot` only if the pilot identity is still used), and
   its `google-services.json` is the file placed at `android/app/`.
2. The release signing certificate SHA-256 fingerprint matches the APK
   signing key (see below); add the debug fingerprint too if debug builds
   must receive push.
3. Cloud Messaging API (V1) is enabled for the project, and the service
   account behind `FIREBASE_SERVICE_ACCOUNT_JSON` belongs to `saas-stocks`
   with the Firebase Cloud Messaging API Admin role (or equivalent
   `cloudmessaging.messages.create` permission).
4. No sender-id / project-number mismatch: a mismatch surfaces as
   `SENDER_ID_MISMATCH`, which the senders record as `TOKEN_UNREGISTERED`
   and delete the device row.

## Approval session failure (1.1.0–1.1.2, fixed server-side)

Native registration requests stayed `pending` with no user bound across
1.1.0/1.1.1/1.1.2 while `token_requested` fired. The approval GET only
reads the access token from cookies and never refreshes it (the browser
owns refresh-token rotation), so a signed-in user whose access token had
expired read as "no session", bounced to `/login`, and the login page's
client-side return navigation to the API route silently dropped the
approval. Account opt-out was also silently dropped. Neither branch left
any trace, so a pending row was indistinguishable from "approval URL
never loaded" (Vercel runtime logs carry no access log for the route).

Fix (server only, no new APK): every approval branch records
`approve_outcome` (`no_session` / `account_opt_out` /
`enrollment_disabled` / `error`) on the pairing payload, preserved across
`device_start` merges; the no-session and opt-out branches land on
`/profile/android-push?approve_code=…`, which refreshes the session in
the browser and posts `device_approve` with a Bearer token. Opt-out is
shown to the user, never overridden silently.

## Token fetch hang (1.1.2, fixed in 1.1.3)

After approval completed, `token_requested` fired but neither
`token_received` nor `token_failed` arrived for 8+ minutes, past the
20/30/45/60s `Tasks.await` waits. That await is a CountDownLatch with
a timeout and is sound in isolation (verified in the shipped
play-services-tasks 18.4.0 bytecode), and `getToken()` itself is
non-blocking, so the hang was the single blocked TOKEN_IO thread
owning registration — stuck before/inside the call or frozen with the
background process on TECNO/HiOS — plus a Play services check that
only verified the GMS package exists and is enabled.

1.1.3 makes token fetch non-blocking: completion listener plus an
independent watchdog executor. If the FCM task never completes, the
watchdog reports `token_failed`/`TOKEN_TIMEOUT` and issues the next
attempt anyway; attempts run on a cached pool so a synchronous hang
inside `getToken()` cannot block the watchdog, and a late completion
from an earlier attempt is still accepted. Play services state is
checked via `GoogleApiAvailability` (updating/version-required retry
as transient, missing/disabled/invalid report `PLAY_SERVICES_MISSING`).

## Token timeout with approval complete (1.1.3, diagnosed in 1.1.4)

On the owner's device approval completed and the 1.1.3 watchdog retried
as designed, but FCM `getToken()` still timed out with no
`token_received`. Firebase configuration was verified end to end
(project `saas-stocks`, sender id, package `com.egxbots.artoro`, values
embedded in the shipped APK matching `google-services.json` by hash,
consistent library versions), so the stall is on the device side —
Play services state or network — which the old diagnostics could not
distinguish.

1.1.4: transient Play services states (updating / version update
required) are reported and re-checked every 15s instead of issuing
`getToken()` over a half-updated GMS; the watchdog no longer stacks a
fresh `getToken()` over a still-pending one (stacked registrations can
throttle inside GMS) — it keeps watching the same task, accepts its
late completion, and only retries fresh after a settled failure.
Device facts now carry `gms_status` and `gms_version_code`, accepted by
the server allowlist in `web/src/lib/native-push-device.ts`, so any
further timeout identifies the Play services state/version.

## Gradle-built diagnostic proved FCM works (1.1.5, versionCode 17)

A same-package diagnostic build (1.1.5-diagnostic/versionCode 16) built
with a full Gradle release build was tested on the owner's device on
2026-12-23: `INSTALLATION_ID: OK (227 ms)`,
`INSTALLATION_AUTH: OK (12 ms)`, `FCM_TOKEN: OK (3360 ms)`. Firebase
configuration, Play services, network and the device are therefore
sound; the token timeouts in 1.0.3-1.1.4 were an artifact of the manual
APK assembly used for those releases, not of the enrollment code.

1.1.5/versionCode 17 is the normal enrollment release on that
Gradle-built base (diagnostic screen disabled), signed with the
original release certificate, published to the HF CDN with download
`v=115`. Notifications are not considered fixed until a device links
(`token_received` + linked device + fresh `seen_at`) and a visible
push is confirmed on a real device. Future releases must be built with
Gradle, never by manual APK assembly.

### 2026-12-24 — notification tap destinations (local candidate, not deployed)
- Medium recommendation closure and adjustment notifications carry the durable scan_results record ID and explicit market from their source event. The launcher already uses href; no APK change. The web entry point fetches the exact public record (not the cached first 200 or a ticker guess) and opens the existing detail dialog. Both HF and the Next fallback enforce the existing entitlement masking. Fresh Free outcomes display a masked result only; the push copy does not expose the identity. Historical pushes already containing a generic URL cannot retrospectively identify their record.
- Short swings entry/exit/update now route to active/closed/all respectively. Intraday scanner target/stop exits route to closed, new batches to active. These routes remain category-level; no specific short/scanner signal ID is presented as proof. Technical cancellation/stale cases remain archive fallback because the ordinary website archive excludes cancelled rows.
- Reports open their verified date/kind only when a bounded read confirms the ready record and, for market reports, its matching completed job and data prerequisites. Otherwise use the report archive. A stale archive miss now uses an exact date/kind lookup rather than re-reading the full archive. Personal automation remains exact/session-owned; dividend and other links unchanged.
- Isolated verification: 56 Python tests passed (one pre-existing date-dependent corporate action fixture failed identically on baseline), 21 Jest tests passed including rendered record detail/Free masking, TypeScript noEmit and Python compile passed. No actual FCM send, no device tap, no DB change, no deployment.
