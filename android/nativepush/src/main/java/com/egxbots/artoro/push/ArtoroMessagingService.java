package com.egxbots.artoro.push;

import com.google.firebase.messaging.FirebaseMessagingService;
import com.google.firebase.messaging.RemoteMessage;

import java.util.Map;

public final class ArtoroMessagingService extends FirebaseMessagingService {
    @Override
    public void onNewToken(String token) {
        if (token == null || token.isEmpty()) return;
        if (NativePushNotifications.isEnrolled(this)) {
            NativePushLink.rotate(this, token);
        } else {
            // Token arrived late (after a fetch timeout): resume the
            // pending native registration instead of waiting for relaunch.
            NativePushLink.startNativeRegistration(this);
        }
    }

    @Override
    public void onMessageReceived(RemoteMessage message) {
        if (!NativePushNotifications.isEnrolled(this)) return;
        Map<String, String> data = message.getData();
        String kind = data.get("kind");
        String subkind = data.get("subkind");
        if (kind == null || kind.isEmpty()) {
            if (message.getNotification() == null) return;
            kind = "signal";
        }
        if (!allowed(kind)) return;
        String title = clean(data.get("title"), 120);
        if (title == null && message.getNotification() != null) title = clean(message.getNotification().getTitle(), 120);
        String body = clean(data.get("body"), 500);
        if (body == null && message.getNotification() != null) body = clean(message.getNotification().getBody(), 500);
        if (title == null || title.isEmpty()) title = "ARTORO";
        if (body == null || body.isEmpty()) body = fallbackBody(kind);
        String href = safeHref(data.get("href"));
        String event = data.get("event");
        int id = event == null || event.isEmpty() ? NativePushNotifications.CLOUD_ID : event.hashCode();
        NativePushNotifications.show(this, id, title, body, href, kind, subkind);
    }

    private static boolean allowed(String kind) {
        return "daily_report".equals(kind) || "signal".equals(kind)
                || "automation".equals(kind) || "artoro_native_test".equals(kind);
    }

    private static String clean(String value, int max) {
        if (value == null) return null;
        String trimmed = value.replace('\u0000', ' ').trim();
        if (trimmed.isEmpty()) return null;
        return trimmed.length() > max ? trimmed.substring(0, max) : trimmed;
    }

    private static String safeHref(String href) {
        if (href == null) return null;
        String value = href.trim();
        if (value.length() > 300 || !value.startsWith("/") || value.startsWith("//")) return null;
        return value;
    }

    private String fallbackBody(String kind) {
        if ("daily_report".equals(kind)) return getString(R.string.artoro_native_push_report);
        if ("automation".equals(kind)) return getString(R.string.artoro_native_push_automation);
        if ("artoro_native_test".equals(kind)) return getString(R.string.artoro_native_push_message);
        return getString(R.string.artoro_native_push_signal);
    }
}
