package com.egxbots.artoro.push;

import android.content.Context;
import android.util.AtomicFile;
import android.util.Base64;
import com.google.firebase.messaging.FirebaseMessaging;
import org.json.JSONObject;
import java.io.File;
import java.io.FileOutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import java.util.concurrent.Executor;
import java.util.concurrent.Executors;

public final class NativePushLink {
    private static final String ENDPOINT = "https://egxbots.com/api/android-push/native";
    private static final Executor IO = Executors.newSingleThreadExecutor();
    private static final long DAY = 86_400_000L;
    private static boolean maintenanceQueued;
    private static long generation;

    private NativePushLink() {}
    private static AtomicFile file(Context ctx) {
        return new AtomicFile(new File(ctx.getNoBackupFilesDir(), "artoro-notification-link"));
    }
    private static AtomicFile journal(Context ctx) {
        return new AtomicFile(new File(ctx.getNoBackupFilesDir(), "artoro-notification-revocation"));
    }
    private static void write(AtomicFile target, String value) throws Exception {
        FileOutputStream stream = target.startWrite();
        try { stream.write(value.getBytes(StandardCharsets.UTF_8)); target.finishWrite(stream); }
        catch (Exception error) { target.failWrite(stream); throw error; }
    }
    private static boolean recover(Context ctx) throws Exception {
        String candidate;
        try { candidate = new String(journal(ctx).readFully(), StandardCharsets.UTF_8); }
        catch (java.io.FileNotFoundException missing) { return true; }
        // The active secret + enabled marker constitute a committed enrollment.
        // A process death immediately before removing its journal must not revoke it.
        if (candidate.equals(secret(ctx)) && NativePushNotifications.isEnrolled(ctx)
                && !NativePushNotifications.revocationPending(ctx)) {
            journal(ctx).delete();
            return true;
        }
        if (request("disable", candidate, null, null) != 200) return false;
        journal(ctx).delete();
        return true;
    }
    public static synchronized void cancelPending() { ++generation; }
    static synchronized String secret(Context ctx) {
        try { return new String(file(ctx).readFully(), StandardCharsets.UTF_8); }
        catch (Exception missing) { return ""; }
    }
    private static synchronized void save(Context ctx, String secret) throws Exception {
        AtomicFile file = file(ctx);
        FileOutputStream stream = file.startWrite();
        try {
            stream.write(secret.getBytes(StandardCharsets.UTF_8));
            file.finishWrite(stream);
        } catch (Exception error) {
            file.failWrite(stream);
            throw error;
        }
    }
    private static int request(String action, String secret, String token, String code) throws Exception {
        JSONObject body = new JSONObject().put("action", action).put("secret", secret);
        if (token != null) body.put("token", token);
        if (code != null) body.put("code", code);
        HttpURLConnection request = (HttpURLConnection) new URL(ENDPOINT).openConnection();
        try {
            request.setRequestMethod("POST");
            request.setConnectTimeout(5000);
            request.setReadTimeout(5000);
            request.setInstanceFollowRedirects(false);
            request.setRequestProperty("Content-Type", "application/json");
            request.setDoOutput(true);
            byte[] bytes = body.toString().getBytes(StandardCharsets.UTF_8);
            request.setFixedLengthStreamingMode(bytes.length);
            try (java.io.OutputStream out = request.getOutputStream()) { out.write(bytes); }
            return request.getResponseCode();
        } finally { request.disconnect(); }
    }
    interface Result { void done(int status); }
    static void pair(Context ctx, String code, Result result) {
        final long attempt;
        synchronized (NativePushLink.class) { attempt = ++generation; }
        IO.execute(() -> {
                try {
                    if (!recover(ctx)) { result.done(0); return; }
                    String token = com.google.android.gms.tasks.Tasks.await(
                            FirebaseMessaging.getInstance().getToken(), 15, java.util.concurrent.TimeUnit.SECONDS);
                    byte[] entropy = new byte[32];
                    new SecureRandom().nextBytes(entropy);
                    String secret = Base64.encodeToString(entropy, Base64.URL_SAFE | Base64.NO_WRAP | Base64.NO_PADDING);
                    synchronized (NativePushLink.class) {
                        if (attempt != generation) { result.done(409); return; }
                    }
                    // Journal before the network write: even a timeout or process death
                    // leaves a durable capability with which to revoke the candidate.
                    write(journal(ctx), secret);
                    int status = request("redeem", secret, token, code);
                    if (status == 200) {
                        synchronized (NativePushLink.class) {
                            if (attempt != generation) {
                                recover(ctx);
                                result.done(409); return;
                            }
                            save(ctx, secret);
                            NativePushNotifications.setEnrollment(ctx, true, false);
                            touch(ctx);
                            journal(ctx).delete();
                        }
                    }
                    if (status != 200) recover(ctx);
                    result.done(status);
                } catch (Exception network) { result.done(0); }
        });
    }
    static void disable(Context ctx, Result result) {
        synchronized (NativePushLink.class) { ++generation; }
        NativePushNotifications.setEnrollment(ctx, false, true);
        IO.execute(() -> {
            String secret = secret(ctx);
            try {
                if (!recover(ctx)) { result.done(0); return; }
                if (!secret.isEmpty() && request("disable", secret, null, null) != 200) {
                    result.done(0); return;
                }
                file(ctx).delete();
                com.google.android.gms.tasks.Tasks.await(FirebaseMessaging.getInstance().deleteToken(),
                        15, java.util.concurrent.TimeUnit.SECONDS);
                NativePushNotifications.setEnrollment(ctx, false, false);
                result.done(200);
            } catch (Exception network) { result.done(0); }
        });
    }
    static void rotate(Context ctx, String token) {
        String secret = secret(ctx);
        if (secret.isEmpty() || !NativePushNotifications.isEnrolled(ctx)) return;
        try {
            int status = request("refresh", secret, token, null);
            if (status == 200) touch(ctx);
            if (status == 401) NativePushNotifications.setEnrollment(ctx, false, false);
        } catch (Exception ignored) { /* next foreground event retries */ }
    }
    private static void touch(Context ctx) {
        ctx.getSharedPreferences("artoro_native_push_maintenance", Context.MODE_PRIVATE)
                .edit().putLong("seen", System.currentTimeMillis()).apply();
    }
    /** Event-driven, throttled to one refresh per day after a successful refresh. */
    public static synchronized void onLaunch(Context ctx) {
        Context app = ctx.getApplicationContext();
        IO.execute(() -> { try { recover(app); } catch (Exception ignored) {} });
        if (NativePushNotifications.revocationPending(ctx)) {
            disable(app, status -> {});
            return;
        }
        if (maintenanceQueued || !NativePushNotifications.isEnrolled(ctx)) return;
        long age = System.currentTimeMillis() - ctx.getSharedPreferences(
                "artoro_native_push_maintenance", Context.MODE_PRIVATE).getLong("seen", 0);
        if (age >= 0 && age < DAY) return;
        maintenanceQueued = true;
        FirebaseMessaging.getInstance().getToken().addOnCompleteListener(task -> IO.execute(() -> {
            try { if (task.isSuccessful()) rotate(app, task.getResult()); }
            finally { synchronized (NativePushLink.class) { maintenanceQueued = false; } }
        }));
    }
}
