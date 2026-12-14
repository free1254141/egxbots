# ARTORO Android push pilot

This enables a **manual, generic Android system push test for one account**.
It does not send trade, portfolio, or dividend alerts automatically and does
not change Telegram delivery or existing in-app notifications.

## Enable only after release approval

1. Apply `supabase/migrations/20261214190000_android_push_pilot.sql` to the
   project. The table is service-role-only; never expose subscription keys.
2. Generate one VAPID key pair in an authorized secret-handling environment
   (`cd web && npm exec -- web-push generate-vapid-keys --json`). Keep the private
   key in server secrets; do not paste keys into chat, commits, or CI logs.
3. Configure the same Vercel project / origin that the APK uses:
   - `ARTORO_PUSH_PILOT_USER_ID`: the owner's **verified Supabase Auth UUID**,
     server only. Do not use a profile id or a user-supplied email.
   - `ARTORO_PUSH_PUBLIC_KEY`, `ARTORO_PUSH_PRIVATE_KEY`:
     the matching VAPID keys, both read as server env values.
   - `ARTORO_PUSH_VAPID_SUBJECT`: operator contact, e.g. `mailto:ops@example.com`.
   - `NEXT_PUBLIC_ARTORO_PUSH_PILOT=1`: optional link in the notification drawer.
     Without it the page remains reachable by URL, scoped by server authorization.
   - Use the project's existing server Supabase service credential.
4. Once the approved release is live, open the APK on Android (Chrome as TWA
   provider), sign in as the pilot, navigate to **More → Android push test**, enroll that phone, and allow notifications if prompted. Enrolling
   replaces the registered pilot device. No APK rebuild should be needed for a
   Chrome TWA with the existing notifications declaration/delegation.
5. Close the app normally (not Android **Force stop**). From a second browser,
   sign into the same account at `/profile/android-push`, then send the test.
   Provider acceptance is not proof of delivery: look for the generic ARTORO
   notification in Android's system tray and confirm tapping it opens the
   test page, not chat. If not visible, check app/Chrome notification permissions
   and verify that Chrome is serving the TWA.
   To isolate Android display from Push transport, select **Test notification
   display on this phone** on the Android device. It requests a local system
   notification without sending a push, consuming the send cooldown, or
   changing the device registration. If local display works but a provider-
   accepted test isn't visible, check the browser's background delivery and
   the Chrome/TWA permissions separately.
6. Use **Unenroll** on the enrolled phone when done. Removing the public link
   is only cosmetic; unset `ARTORO_PUSH_PILOT_USER_ID` to shut down the pilot.
   The owner can remove the old subscription record as part of authorized
   rollback. Key rotation requires re-enrolling the phone.

No market cron, public-page polling, service worker fetch caching, broadcast,
or triggered send was added. Each test uses a bounded provider request and a
per-enrollment cooldown; expired subscriptions are removed.
