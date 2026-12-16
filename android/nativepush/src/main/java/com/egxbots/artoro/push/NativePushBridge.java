package com.egxbots.artoro.push;

import android.app.Activity;
import android.content.ComponentName;
import android.net.Uri;
import android.os.Bundle;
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
    private String pending;
    private boolean busy;
    private boolean destroyed;
    private String requestId;
    private long generation;
    private final CustomTabsServiceConnection connection;
    public NativePushBridge(Activity activity, Uri url) {
        this.activity = activity;
        if (!"https".equals(url.getScheme()) || !"egxbots.com".equals(url.getHost()))
            throw new IllegalArgumentException("Untrusted launch origin");
        connection = new CustomTabsServiceConnection() {
            @Override public void onCustomTabsServiceConnected(ComponentName name, CustomTabsClient client) {
                client.warmup(0);
                session = client.newSession(callback);
                if (session == null) { activity.finish(); return; }
                session.validateRelationship(CustomTabsService.RELATION_USE_AS_ORIGIN, ORIGIN, null);
                new TrustedWebActivityIntentBuilder(url).build(session).launchTrustedWebActivity(activity);
            }
            @Override public void onServiceDisconnected(ComponentName name) { validated = false; session = null; }
        };
        String browser = CustomTabsClient.getPackageName(activity, null);
        if (browser == null || !CustomTabsClient.bindCustomTabsService(activity, browser, connection))
            throw new IllegalStateException("Custom Tabs provider unavailable");
    }
    private void channel() {
        if (session != null && validated && loaded)
            session.requestPostMessageChannel(ORIGIN, ORIGIN, new Bundle());
    }
    private final CustomTabsCallback callback = new CustomTabsCallback() {
        @Override public void onRelationshipValidationResult(int relation, Uri origin, boolean result, Bundle extras) {
            validated = relation == CustomTabsService.RELATION_USE_AS_ORIGIN && ORIGIN.equals(origin) && result;
            channel();
        }
        @Override public void onNavigationEvent(int event, Bundle extras) {
            if (event == NAVIGATION_STARTED) loaded = false;
            if (event == NAVIGATION_FINISHED) { loaded = true; channel(); }
        }
        @Override public void onMessageChannelReady(Bundle extras) {
            if (validated && session != null) session.postMessage("artoro.native.ready.v1", null);
        }
        @Override public void onPostMessage(String message, Bundle extras) {
            if (!validated || message.length() > 512) return;
            try {
                JSONObject item = new JSONObject(message);
                if ("artoro.signout".equals(item.optString("type"))) {
                    ++generation;
                    pending = null;
                    NativePushLink.disable(activity.getApplicationContext(), status -> {});
                } else if ("artoro.enroll".equals(item.optString("type"))) {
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
            activity.requestPermissions(new String[]{android.Manifest.permission.POST_NOTIFICATIONS}, 992);
            return;
        }
        if (!NativePushNotifications.canDisplay(activity)) { permissionDenied(); return; }
        String grant = pending; pending = null; busy = true;
        final String id = requestId;
        final long attempt = generation;
        NativePushLink.pair(activity.getApplicationContext(), grant, status -> {
            activity.runOnUiThread(() -> {
                busy = false;
                if (!destroyed && attempt == generation && session != null) {
                    try { session.postMessage(new JSONObject().put("type", "artoro.enrolled")
                            .put("requestId", id).put("ok", status == 200).toString(), null); }
                    catch (Exception ignored) {}
                }
                if (pending != null) enroll();
            });
        });
    }
    public void destroy() {
        destroyed = true;
        ++generation;
        validated = false;
        session = null;
        NativePushLink.cancelPending();
        pending = null;
        try { activity.unbindService(connection); } catch (IllegalArgumentException ignored) {}
    }
    public void permissionDenied() {
        if (pending != null && session != null) {
            try { session.postMessage(new JSONObject().put("type", "artoro.enrolled")
                    .put("requestId", requestId).put("ok", false).toString(), null); }
            catch (Exception ignored) {}
        }
        pending = null;
    }
}
