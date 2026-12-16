# ARTORO Android notifications (Firebase Cloud Messaging)

This replaces the manual browser/Web Push enrollment path for the Android app.
The APK (`com.egxbots.artoro`, version 1.0.2, versionCode 3) uses native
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

The 1.0.2 APK is signed with the same release certificate as 1.0.1
(`SHA-256 04:51:0B:D4:55:C6:0E:CD:63:C9:85:7B:2A:F0:99:3C:0D:19:1A:17:89:16:E9:43:BF:7C:3C:8F:31:22:32:D7`)
so it installs as an in-place update. The file is served from the Hugging Face
CDN because `egxbots.com` WAF returns 429 to Android DownloadManager.
After installing, open the app, sign in, and allow notifications if prompted.
Test foreground, background, and locked-screen delivery; provider acceptance is
not proof of display.
