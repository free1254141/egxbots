# ARTORO Android: same-package update with native notifications

The release keeps the existing package `com.egxbots.artoro`. An Android
update must use the same release signing certificate and a higher
versionCode. The website cannot add a Firebase messaging service to
a previously installed APK, and sideloaded devices do not get a silent
upgrade from Vercel.

## Build and verify

Provide the Android client config for `com.egxbots.artoro` in
`android/app/google-services.json`; it is ignored by Git.
From android, run `gradlew -PartoroNativePushPilot=true :app:assembleRelease`.
Use the established release keystore to sign in the owner’s environment.
Verify the new Android package, versionCode, and signature against
`web/public/artoro.apk`. Install in-place on one test device before
replacing the website download or offering any subscriber rollout.
## Owner-only rollout (all switches default off)

- Apply the new Supabase migration first. RLS + table privileges keep device
  secrets, tokens and delivery keys server only.
- Configure `ARTORO_NATIVE_PUSH_ENROLLMENT=true` and the existing
  `ARTORO_PUSH_PILOT_USER_ID` on Vercel. These routes are only triggered by
  explicit user interaction or limited device refresh events. No periodic
  HTTP loop is added.
- Grant a dedicated workload identity permission to send FCM messages in
  `saas-stocks`. Configure application default credentials only on the
  Python runner. Never ship them in an APK, browser, Git, or logs.
- Set `ARTORO_ANDROID_PUSH_MODE=owner`, `ARTORO_ANDROID_PUSH_PACKAGE=com.egxbots.artoro`
  and the same `ARTORO_PUSH_PILOT_USER_ID` on the Python runner. The
  pilot package cannot enter subscriber mode. No actual Telegram flow is
  removed or replaced.
- On the phone, get a single-use code from the signed-in ARTORO account's
  Android notifications page. Long-press the ARTORO icon and choose
  Notifications. Paste the code there and allow notification permission.
  Confirm device linking, lock the phone normally, and verify one bounded
  background notification before enabling regular owner delivery.
- Reports and stock updates use the existing validated EGX job results.
  Scheduled AI messages use the owner's existing entitlement+quota checks.
  The notification contains generic copy, not report text, private holdings,
  account details or paid advice. Opening it hands off to the corresponding
  site section, where existing website authorization still applies.
- Provider acceptance is not device delivery proof. Turn off enrollment
  and sending using the switches above. Use the account page or Android
  settings to disconnect devices. Never run a real market job as a smoke test.

If the account page is disabled, the APK can still open the ARTORO website;
automated pushes are not live. Subscriber rollout is a separate step after
owner-only verification. It requires the original package and its signing key,
and a reviewed enrollment enablement change.
