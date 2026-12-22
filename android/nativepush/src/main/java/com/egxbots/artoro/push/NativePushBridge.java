package com.egxbots.artoro.push;

import android.app.Activity;
import android.content.ComponentName;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import androidx.browser.customtabs.CustomTabsCallback;
import androidx.browser.customtabs.CustomTabsClient;
import androidx.browser.customtabs.CustomTabsService;
import androidx.browser.customtabs.CustomTabsServiceConnection;
import androidx.browser.customtabs.CustomTabsSession;
import androidx.browser.trusted.TrustedWebActivityIntentBuilder;
import org.json.JSONObject;

/** A single origin-bound Custom Tabs session, never a WebView or JS interface. */
public final class NativePushBridge {
    private static final Uri ORIGIN = Uri.parse("https://egxbots.com");
    private final Activity activity;
    private CustomTabsSession session;
    private boolean validated;
    private boolean loaded;
    private boolean channelReady;
    private String pending;
    private boolean busy;
    private boolean destroyed;
    private String requestId;
    private long generation;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private boolean readyAcked;
    private int announceAttempt;
    /**
     * The ready announcement races web hydration: NAVIGATION_FINISHED can
     * fire (and the channel open) before the page's React bridge has
     * registered its message listener, so a single announcement is lost
     * and the page believes it runs outside the app. LauncherActivity
     * onResume cannot rescue this — the TWA runs in the browser's task,
     * so the launcher does not resume on SPA navigation or app return.
     * Repeat the announcement on a bounded schedule until the web layer
     * acknowledges it (artoro.ready.ack), an enrollment/sign-out message
     * arrives, or the schedule ends (~60s, covering slow hydration on
     * low-end phones). Old web builds never ack; the cap bounds that.
     */
    private static final long[] ANNOUNCE_DELAYS_MS =
            {1500, 3000, 5000, 8000, 12000, 20000, 30000, 45000, 60000};
    private boolean repeatChannel;
    private boolean channelRefusedReported;
    private final Runnable repeatAnnounce = new Runnable() {
        @Override public void run() {
            if (destroyed || readyAcked || session == null || !validated || !loaded) return;
            // A repeat on the existing channel carries no MessagePort, so
            // if the first announcement (the one with the port) was lost
            // before hydration, port-less repeats can never enroll. Each
            // repeat therefore requests a fresh channel; the web layer
            // receives ready + a new port and replaces the old one.
            repeatChannel = true;
            channel();
        }
    };
    private void scheduleRepeat() {
        if (readyAcked) return;
        if (announceAttempt >= ANNOUNCE_DELAYS_MS.length) {
            // The web layer never acknowledged: record it instead of
            // going silent, so a dead bridge is visible server-side.
            NativePushLink.reportJourney(activity, "bridge_announce_exhausted", null);
            return;
        }
        long delay = ANNOUNCE_DELAYS_MS[announceAttempt++];
        handler.removeCallbacks(repeatAnnounce);
        handler.postDelayed(repeatAnnounce, delay);
    }
    private void stopRepeating(String why) {
        readyAcked = true;
        handler.removeCallbacks(repeatAnnounce);
        Log.i("ARTORO_PUSH", "ready acknowledged (" + why + ")");
    }
    private final CustomTabsServiceConnection connection;
    public NativePushBridge(Activity activity, Uri url) {
        this.activity = activity;
        if (!"https".equals(url.getScheme()) || !"egxbots.com".equals(url.getHost()))
            throw new IllegalArgumentException("Untrusted launch origin");
        connection = new CustomTabsServiceConnection() {
            @Override public void onCustomTabsServiceConnected(ComponentName name, CustomTabsClient client) {
                try {
                    client.warmup(0);
                    session = client.newSession(callback);
                    if (session == null) { activity.finish(); return; }
                    session.validateRelationship(CustomTabsService.RELATION_USE_AS_ORIGIN, ORIGIN, null);
                    new TrustedWebActivityIntentBuilder(url).build(session).launchTrustedWebActivity(activity);
                } catch (Throwable error) {
                    // A Custom Tabs failure must not crash launch; close the
                    // transparent launcher instead of dying with a dialog.
                    try { activity.finish(); } catch (Throwable ignored) {}
                }
            }
            @Override public void onServiceDisconnected(ComponentName name) {
                validated = false; channelReady = false; session = null;
            }
        };
        String browser = CustomTabsClient.getPackageName(activity, null);
        if (browser == null || !CustomTabsClient.bindCustomTabsService(activity, browser, connection))
            throw new IllegalStateException("Custom Tabs provider unavailable");
    }
    private void channel() {
        if (session != null && validated && loaded && !destroyed) {
            boolean ok = session.requestPostMessageChannel(ORIGIN, ORIGIN, new Bundle());
            Log.i("ARTORO_PUSH", "channel requested ok=" + ok);
            if (!ok) {
                if (!channelRefusedReported) {
                    channelRefusedReported = true;
                    NativePushLink.reportJourney(activity,
                            "bridge_channel_refused", "CHANNEL_REFUSED");
                }
                // A refused channel request used to end the story silently.
                handler.postDelayed(() -> { if (!channelReady) channel(); }, 3000);
            }
        }
    }
    /**
     * Re-announce bridge readiness. The ready message used to fire exactly
     * once, when the first message channel was created; an SPA navigation,
     * a reload during sign-in, or returning to the app could leave the web
     * layer believing it runs outside the app, so enrollment was never
     * requested and the device stayed unlinked with no diagnostic. Called
     * on every NAVIGATION_FINISHED (fresh document: new channel + port)
     * and from LauncherActivity.onResume (same document: re-post ready on
     * the existing channel; the web layer reuses its port).
     */
    public void reannounce() {
        if (destroyed || session == null || !validated || !loaded) return;
        try {
            // Fresh channel (new port) rather than a port-less re-post:
            // if the original announcement was lost, only a new port
            // lets the web layer enroll.
            readyAcked = false; announceAttempt = 0; repeatChannel = false;
            channel();
        } catch (Throwable ignored) { /* never crash launch/resume */ }
    }
    private void announce(String why) {
        // Device facts (app/Android version, make/model) go first so the
        // web layer can attach them to its first journey reports. Older
        // web builds ignore this message and still act on the ready
        // string, so a new APK never breaks against an old deployment.
        // Ready FIRST: on some Chrome versions the first postMessage on a
        // fresh channel is the one delivered to the page window with the
        // MessagePort; a device-facts message sent first would consume
        // that slot and the ready string would arrive port-less (or via
        // the port) where older web builds never listened.
        session.postMessage("artoro.native.ready.v1", null);
        try {
            session.postMessage(new JSONObject()
                    .put("type", "artoro.native.device.v1")
                    .put("device", NativePushLink.deviceInfo(activity.getApplicationContext()))
                    .toString(), null);
        } catch (Exception ignored) { /* diagnostics only */ }
        Log.i("ARTORO_PUSH", "ready announced (" + why + ")");
    }
    private final CustomTabsCallback callback = new CustomTabsCallback() {
        @Override public void onRelationshipValidationResult(int relation, Uri origin, boolean result, Bundle extras) {
            validated = relation == CustomTabsService.RELATION_USE_AS_ORIGIN && ORIGIN.equals(origin) && result;
            Log.i("ARTORO_PUSH", "relationship validated=" + validated);
            NativePushLink.reportJourney(activity, validated
                    ? "bridge_validation_ok" : "bridge_validation_failed",
                    validated ? null : "VALIDATION_FAILED");
            channel();
        }
        @Override public void onNavigationEvent(int event, Bundle extras) {
            if (event == NAVIGATION_STARTED) {
                loaded = false; channelReady = false; repeatChannel = false;
                handler.removeCallbacks(repeatAnnounce);
            }
            if (event == NAVIGATION_FINISHED) {
                // Every finished navigation (first load, reload, sign-in
                // redirect) gets a fresh channel and a fresh ready
                // announcement, so the new document always learns it runs
                // inside the app and can request enrollment.
                loaded = true; channelReady = false; channel();
            }
        }
        @Override public void onMessageChannelReady(Bundle extras) {
            if (!validated || session == null) return;
            channelReady = true;
            NativePushLink.reportJourney(activity, "bridge_channel_ready", null);
            if (repeatChannel) {
                repeatChannel = false;
                announce("repeat");
            } else {
                readyAcked = false; announceAttempt = 0;
                announce("channel");
            }
            scheduleRepeat();
        }
        @Override public void onPostMessage(String message, Bundle extras) {
            if (!validated || message.length() > 512) return;
            try {
                JSONObject item = new JSONObject(message);
                if ("artoro.ready.ack".equals(item.optString("type"))) {
                    NativePushLink.reportJourney(activity, "bridge_ready_acked", null);
                    stopRepeating("ack");
                } else if ("artoro.signout".equals(item.optString("type"))) {
                    stopRepeating("signout");
                    ++generation;
                    pending = null;
                    NativePushLink.disable(activity.getApplicationContext(), (status, code, tokenOk) -> {});
                } else if ("artoro.enroll".equals(item.optString("type"))) {
                    stopRepeating("enroll");
                    String grant = item.optString("grant");
                    if (!grant.matches("[A-Za-z0-9_-]{43}")) return;
                    pending = grant;
                    requestId = item.optString("requestId");
                    ++generation;
                    activity.runOnUiThread(() -> enroll());
                }
            } catch (Exception invalid) { /* Never log grants, tokens or message bodies. */ }
        }
    };
    public void enroll() {
        if (destroyed || pending == null || busy) return;
        NativePushNotifications.ensureChannel(activity);
        if (android.os.Build.VERSION.SDK_INT >= 33 && activity.checkSelfPermission(
                android.Manifest.permission.POST_NOTIFICATIONS) != android.content.pm.PackageManager.PERMISSION_GRANTED) {
            NativePushLink.reportJourney(activity, "permission_requested", null);
            activity.requestPermissions(new String[]{android.Manifest.permission.POST_NOTIFICATIONS}, 992);
            return;
        }
        if (!NativePushNotifications.canDisplay(activity)) { notificationsDisabled(); return; }
        String grant = pending; pending = null; busy = true;
        final String id = requestId;
        final long attempt = generation;
        NativePushLink.pair(activity.getApplicationContext(), grant, (status, errorCode, tokenOk) -> {
            activity.runOnUiThread(() -> {
                busy = false;
                if (!destroyed && attempt == generation && session != null) {
                    try {
                        JSONObject reply = new JSONObject().put("type", "artoro.enrolled")
                                .put("requestId", id).put("ok", status == 200)
                                .put("tokenOk", tokenOk)
                                .put("device", NativePushLink.deviceInfo(activity.getApplicationContext()));
                        if (errorCode != null) reply.put("errorCode", errorCode);
                        session.postMessage(reply.toString(), null);
                    } catch (Exception ignored) {}
                }
                if (pending != null) enroll();
            });
        });
    }
    public void destroy() {
        destroyed = true;
        handler.removeCallbacks(repeatAnnounce);
        ++generation;
        validated = false;
        channelReady = false;
        session = null;
        NativePushLink.cancelPending();
        pending = null;
        try { activity.unbindService(connection); } catch (IllegalArgumentException ignored) {}
    }
    public void permissionGranted() {
        NativePushLink.reportJourney(activity, "permission_granted", null);
        enroll();
    }
    public void permissionDenied() {
        NativePushLink.reportJourney(activity, "permission_denied", "PERMISSION_DENIED");
        replyFailure("PERMISSION_DENIED");
    }
    private void notificationsDisabled() {
        NativePushLink.reportJourney(activity, "notifications_disabled", "NOTIFICATIONS_DISABLED");
        replyFailure("NOTIFICATIONS_DISABLED");
    }
    private void replyFailure(String errorCode) {
        if (pending != null && session != null) {
            try { session.postMessage(new JSONObject().put("type", "artoro.enrolled")
                    .put("requestId", requestId).put("ok", false)
                    .put("errorCode", errorCode)
                    .put("device", NativePushLink.deviceInfo(activity.getApplicationContext()))
                    .toString(), null); }
            catch (Exception ignored) {}
        }
        pending = null;
    }
}
