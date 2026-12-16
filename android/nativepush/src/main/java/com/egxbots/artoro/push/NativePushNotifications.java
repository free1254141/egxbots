package com.egxbots.artoro.push;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Build;

final class NativePushNotifications {
    static final int LOCAL_ID = 21001;
    static final int CLOUD_ID = 21002;
    private static final String PREFS = "artoro_native_push_pilot";
    private static final String ENROLLED = "enabled";
    private static final String REVOCATION_PENDING = "revocation_pending";

    private NativePushNotifications() {}

    static boolean isEnrolled(Context context) {
        return context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean(ENROLLED, false);
    }

    static boolean revocationPending(Context context) {
        return context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean(REVOCATION_PENDING, false);
    }

    static void setEnrollment(Context context, boolean enabled, boolean revocationPending) {
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
                .putBoolean(ENROLLED, enabled)
                .putBoolean(REVOCATION_PENDING, revocationPending)
                .apply();
    }

    static void ensureChannel(Context context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return;
        NotificationManager manager = context.getSystemService(NotificationManager.class);
        if (manager != null) {
            NotificationChannel channel = new NotificationChannel(
                    context.getString(R.string.artoro_native_push_channel_id),
                    context.getString(R.string.artoro_native_push_channel),
                    NotificationManager.IMPORTANCE_HIGH);
            channel.enableVibration(true);
            manager.createNotificationChannel(channel);
        }
    }

    static boolean canDisplay(Context context) {
        if (Build.VERSION.SDK_INT >= 33
                && context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                != PackageManager.PERMISSION_GRANTED) {
            return false;
        }
        NotificationManager manager = context.getSystemService(NotificationManager.class);
        if (manager == null || !manager.areNotificationsEnabled()) return false;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            NotificationChannel channel = manager.getNotificationChannel(
                    context.getString(R.string.artoro_native_push_channel_id));
            return channel != null && channel.getImportance() != NotificationManager.IMPORTANCE_NONE;
        }
        return true;
    }

    static boolean show(Context context, int id, String title, String body,
                        String href, String kind, String subkind) {
        ensureChannel(context);
        if (!canDisplay(context)) return false;
        NotificationManager manager = context.getSystemService(NotificationManager.class);
        if (manager == null) return false;

        Intent open = new Intent("com.egxbots.artoro.PUSH_OPEN");
        open.setComponent(new ComponentName(context.getPackageName(), "com.egxbots.artoro.LauncherActivity"));
        if (kind != null) open.putExtra("kind", kind);
        if (subkind != null) open.putExtra("subkind", subkind);
        if (href != null) open.putExtra("href", href);
        open.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        PendingIntent openApp = PendingIntent.getActivity(context, id, open,
                PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        String text = body == null || body.isEmpty() ? context.getString(R.string.artoro_native_push_signal) : body;
        String heading = title == null || title.isEmpty() ? "ARTORO" : title;
        Notification.Builder builder = Build.VERSION.SDK_INT >= Build.VERSION_CODES.O
                ? new Notification.Builder(context, context.getString(R.string.artoro_native_push_channel_id))
                : new Notification.Builder(context).setPriority(Notification.PRIORITY_HIGH)
                        .setDefaults(Notification.DEFAULT_ALL);
        try {
            manager.notify(id, builder
                    .setSmallIcon(R.drawable.ic_artoro_native_notification)
                    .setContentTitle(heading)
                    .setContentText(text)
                    .setStyle(new Notification.BigTextStyle().bigText(text))
                    .setVisibility(Notification.VISIBILITY_PRIVATE)
                    .setContentIntent(openApp)
                    .setAutoCancel(true)
                    .build());
            return true;
        } catch (SecurityException denied) {
            return false;
        }
    }
}
