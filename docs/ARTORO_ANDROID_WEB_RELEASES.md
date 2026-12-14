# Automatic updates for the ARTORO Android web shell

The existing signed APK starts a Chrome Trusted Web Activity at
`https://egxbots.com/chat?source=twa`. The server redirects it to Home.
The APK does not contain the web interface; this change does not rebuild it.

* Android cold opens revalidate the launch HTML and redirect. Only those
  Android entry URLs use the short edge window, not the regular web home.
* After this release loads once in the TWA, a small build-time JSON document
  is checked on open, return to the foreground, or navigation in read-only views
  (Home, Trades, Technical Scanner). A session allows at most one request per
  minute. Leaving a page open and idle generates no requests. There are no
  polling intervals, automatic retries, background checks, or database calls.
* If a different release is available, the app reloads the same URL and
  preserves query/hash. It won't interrupt chat, support, open dialogs, editing,
  profile, sign-in, admin or checkout. It catches up when back on a safe view.
  Reload attempts are bounded per target release; no cache deletion, persistent
  service-worker caching, new notification permission, or APK install.
* Vercel must expose deployment id or Git SHA to the Next build. For offline
  builds set `NEXT_PUBLIC_ARTORO_RELEASE` explicitly. The bundle and JSON read the
  same baked id; the static release URL has a 15-second edge cache.
* A running tab that predates this updater cannot be retroactively changed
  without making another network request. An update is picked up on the next
  eligible interaction after the rate limit, not while a view sits idle.

Release verification: record the revision on `/artoro-release.json` and the
APK launch path. Keep a TWA open on Trades across the next approved production
release and confirm it does not check while left alone. Switch tabs or return
to the app after the cooldown; confirm it reloads with the selected tab intact.
Repeat with a Chat draft to confirm it is not interrupted. Use an Android device for final
verification; browser fixtures alone are not APK evidence.
