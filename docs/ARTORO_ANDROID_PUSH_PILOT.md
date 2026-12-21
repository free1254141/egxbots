# ARTORO Android notifications (Firebase Cloud Messaging)

This replaces the manual browser/Web Push enrollment path for the Android app.
The APK (`com.egxbots.artoro`, version 1.0.3, versionCode 4) uses native
Firebase Cloud Messaging and the existing Firebase project `saas-stocks`.

## Linking flow

1. Sign in inside the ARTORO Android app (or sign in on the website first).
2. The TWA runs a single origin-bound Custom Tabs session (`NativePushBridge`).
   Once the authenticated page receives `artoro.native.ready.v1`, it asks the
   server for a one-time 5-minute pairing grant and posts it to the app over the
   validated `https://egxbots.com` message port.
3. The app requests Android 13+ notification permission if needed, obtains the
   FCM token, and redeems the grant with a device-held secret. Only hashes are
   stored in Supabase (`artoro_push_pairings` / `artoro_push_devices`).
4. Fallback: `/profile/android-push` has a one-tap button that creates a grant
   and opens `artoro://egxbots/pair/<grant>`; the same exported activity handles
   the deep link and finishes automatically after linking.
5. Signing out on the website calls `disable_all`, and the native bridge also
   sends `artoro.signout` to the app so the linked device is revoked.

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

The 1.0.3 APK is signed with the same release certificate as 1.0.1
(`SHA-256 04:51:0B:D4:55:C6:0E:CD:63:C9:85:7B:2A:F0:99:3C:0D:19:1A:17:89:16:E9:43:BF:7C:3C:8F:31:22:32:D7`)
so it installs as an in-place update. The file is served from the Hugging Face
CDN because `egxbots.com` WAF returns 429 to Android DownloadManager.
After installing, open the app, sign in, and allow notifications if prompted.
Test foreground, background, and locked-screen delivery; provider acceptance is
not proof of display.

## Firebase Console checklist (manual, needs project owner)

The client config `android/app/google-services.json` is **not in this repo**;
the Gradle build fails without it. Before building the 1.0.3 APK verify in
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
