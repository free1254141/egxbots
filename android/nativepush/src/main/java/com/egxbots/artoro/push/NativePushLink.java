package com.egxbots.artoro.push;

import android.content.Context;
import android.content.SharedPreferences;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.os.Build;
import android.util.AtomicFile;
import android.util.Base64;
import com.google.firebase.messaging.FirebaseMessaging;
import org.json.JSONObject;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.SocketTimeoutException;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import java.util.UUID;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.Executor;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicLong;
import java.util.concurrent.atomic.AtomicReference;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ScheduledExecutorService;

/**
 * Enrollment link between this device and the signed-in account.
 *
 * Every failure carries a stable machine-readable code (PERMISSION_DENIED,
 * TOKEN_TIMEOUT, NETWORK_ERROR, GRANT_EXPIRED, ...) instead of a bare 0, so
 * the web bridge can retry transient failures, respect permission denial,
 * and report which stage of the device journey actually broke. Journey
 * reports contain only a random install id, the stage, the failure code and
 * non-sensitive device facts (app version, Android version, phone
 * make/model): never the FCM token, the enrollment grant, the device
 * secret, or any hardware/user identifier.
 */
public final class NativePushLink {
    private static final String ENDPOINT = "https://egxbots.com/api/android-push/native";
    private static final Executor IO = Executors.newSingleThreadExecutor();
    // Diagnostics get their own thread: registration/pairing occupy IO for
    // minutes (token retries + polling), and journey reports queued behind
    // them never arrived — registration_started/token_requested were
    // invisible exactly while registration was stuck.
    private static final Executor DIAGNOSTICS = Executors.newSingleThreadExecutor();
    // Token watchdog: fires even if the FCM task never completes, so a
    // hung getToken() can no longer hold registration hostage.
    private static final ScheduledExecutorService TOKEN_WATCHDOG =
            Executors.newSingleThreadScheduledExecutor();
    // Attempts run here, never on the watchdog thread: a synchronous hang
    // inside getToken() must not be able to block the watchdog itself.
    private static final Executor TOKEN_ATTEMPTS = Executors.newCachedThreadPool();
    private static final long DAY = 86_400_000L;
    private static final String JOURNEY_PREFS = "artoro_native_push_journey";
    private static boolean maintenanceQueued;
    private static boolean nativePollQueued;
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
    /** Returns null when any pending revocation is settled, else a failure code. */
    private static String recover(Context ctx) {
        String candidate;
        try { candidate = new String(journal(ctx).readFully(), StandardCharsets.UTF_8); }
        catch (java.io.FileNotFoundException missing) { return null; }
        catch (Exception unreadable) { return "DATABASE_WRITE_FAILED"; }
        // The active secret + enabled marker constitute a committed enrollment.
        // A process death immediately before removing its journal must not revoke it.
        if (candidate.equals(secret(ctx)) && NativePushNotifications.isEnrolled(ctx)
                && !NativePushNotifications.revocationPending(ctx)) {
            journal(ctx).delete();
            return null;
        }
        Response response = request("disable", candidate, null, null);
        if (response.status != 200) return response.errorCode;
        journal(ctx).delete();
        return null;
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

    private static final class Response {
        final int status;
        final String errorCode;
        final boolean linked;
        final String serverStatus;
        Response(int status, String errorCode) { this(status, errorCode, false, null); }
        Response(int status, String errorCode, boolean linked) {
            this(status, errorCode, linked, null);
        }
        Response(int status, String errorCode, boolean linked, String serverStatus) {
            this.status = status; this.errorCode = errorCode; this.linked = linked;
            this.serverStatus = serverStatus;
        }
    }

    private static String readBody(HttpURLConnection request, int status) {
        try {
            InputStream stream = status >= 400 ? request.getErrorStream() : request.getInputStream();
            if (stream == null) return "";
            byte[] buffer = new byte[2048];
            int read = stream.read(buffer);
            stream.close();
            return read <= 0 ? "" : new String(buffer, 0, read, StandardCharsets.UTF_8);
        } catch (Exception ignored) { return ""; }
    }

    private static Response request(String action, String secret, String token, String code) {
        return post(new JSONObject(), action, secret, token, code);
    }

    private static Response post(JSONObject extra, String action, String secret, String token, String code) {
        HttpURLConnection request = null;
        try {
            JSONObject body = extra.put("action", action);
            if (secret != null) body.put("secret", secret);
            if (token != null) body.put("token", token);
            if (code != null) body.put("code", code);
            request = (HttpURLConnection) new URL(ENDPOINT).openConnection();
            request.setRequestMethod("POST");
            request.setConnectTimeout(5000);
            request.setReadTimeout(5000);
            request.setInstanceFollowRedirects(false);
            request.setRequestProperty("Content-Type", "application/json");
            request.setDoOutput(true);
            byte[] bytes = body.toString().getBytes(StandardCharsets.UTF_8);
            request.setFixedLengthStreamingMode(bytes.length);
            try (java.io.OutputStream out = request.getOutputStream()) { out.write(bytes); }
            int status = request.getResponseCode();
            if (status == 200) {
                String serverStatus = null;
                try { serverStatus = new JSONObject(readBody(request, status)).optString("status", null); }
                catch (Exception ignored) { /* plain ok */ }
                return new Response(status, null, "linked".equals(serverStatus), serverStatus);
            }
            String serverCode = null;
            try { serverCode = new JSONObject(readBody(request, status)).optString("error_code", null); }
            catch (Exception ignored) { /* fall through to status mapping */ }
            return new Response(status, serverCode != null && !serverCode.isEmpty()
                    ? serverCode : codeForStatus(action, status));
        } catch (SocketTimeoutException timeout) {
            return new Response(0, "NETWORK_ERROR");
        } catch (IOException network) {
            return new Response(0, "NETWORK_ERROR");
        } catch (Exception unexpected) {
            return new Response(0, "NETWORK_ERROR");
        } finally { if (request != null) request.disconnect(); }
    }

    private static String codeForStatus(String action, int status) {
        if (status == 401 && "redeem".equals(action)) return "GRANT_EXPIRED";
        if (status == 401 && "refresh".equals(action)) return "TOKEN_UNREGISTERED";
        if (status == 401) return "AUTH_REQUIRED";
        if (status == 409) return "ACCOUNT_OPT_OUT";
        if (status >= 500 || status == 429) return "DATABASE_WRITE_FAILED";
        return "NETWORK_ERROR";
    }

    // --- Journey diagnostics (stage + failure code + device facts, no secrets) ---

    private static String truncate(String value, int maxLength) {
        if (value == null) return null;
        String trimmed = value.trim();
        return trimmed.isEmpty() ? null
                : trimmed.length() > maxLength ? trimmed.substring(0, maxLength) : trimmed;
    }

    /**
     * App version, Android version and phone make/model for diagnostics, so
     * a failure can be tied to e.g. "1.0.4 on Android 13, samsung SM-A145F".
     * Field names and length caps mirror web/src/lib/native-push-device.ts,
     * which re-sanitizes everything server-side; older web builds ignore
     * the extra object entirely. No serial, Android ID, IMEI or user id.
     */
    static JSONObject deviceInfo(Context ctx) {
        JSONObject device = new JSONObject();
        try {
            String appVersion = null;
            long appVersionCode = 0;
            try {
                PackageInfo info = ctx.getPackageManager()
                        .getPackageInfo(ctx.getPackageName(), 0);
                appVersion = info.versionName;
                appVersionCode = Build.VERSION.SDK_INT >= 28
                        ? info.getLongVersionCode() : info.versionCode;
            } catch (Exception ignored) { /* version facts are best-effort */ }
            if (truncate(appVersion, 32) != null) device.put("app_version", truncate(appVersion, 32));
            if (appVersionCode > 0 && appVersionCode <= Integer.MAX_VALUE)
                device.put("app_version_code", appVersionCode);
            if (truncate(Build.VERSION.RELEASE, 16) != null)
                device.put("android_version", truncate(Build.VERSION.RELEASE, 16));
            device.put("android_sdk", Build.VERSION.SDK_INT);
            if (truncate(Build.MANUFACTURER, 48) != null)
                device.put("manufacturer", truncate(Build.MANUFACTURER, 48));
            if (truncate(Build.MODEL, 64) != null) device.put("model", truncate(Build.MODEL, 64));
            // Play services state/version: a token timeout is otherwise
            // indistinguishable between outdated GMS and a network stall.
            try {
                device.put("gms_status", com.google.android.gms.common.GoogleApiAvailability
                        .getInstance().isGooglePlayServicesAvailable(ctx));
                PackageInfo gms = ctx.getPackageManager()
                        .getPackageInfo("com.google.android.gms", 0);
                long gmsCode = Build.VERSION.SDK_INT >= 28
                        ? gms.getLongVersionCode() : gms.versionCode;
                if (gmsCode > 0) device.put("gms_version_code", gmsCode);
            } catch (Throwable ignored) { /* GMS facts are best-effort */ }
        } catch (Exception ignored) { /* diagnostics must never break enrollment */ }
        return device;
    }

    private static String installId(Context ctx) {
        SharedPreferences prefs = ctx.getSharedPreferences(JOURNEY_PREFS, Context.MODE_PRIVATE);
        String id = prefs.getString("install_id", null);
        if (id == null) {
            id = UUID.randomUUID().toString();
            prefs.edit().putString("install_id", id).apply();
        }
        return id;
    }

    /** Fire-and-forget; a failed report is retried by the next journey event. */
    static void reportJourney(Context ctx, String event, String code) {
        final Context app = ctx.getApplicationContext();
        DIAGNOSTICS.execute(() -> {
            try {
                JSONObject body = new JSONObject()
                        .put("visitor_id", installId(app))
                        .put("event", event)
                        .put("device", deviceInfo(app));
                if (code != null) body.put("code", code);
                Response response = post(body, "diagnostic", null, null, null);
                if (response.status == 200 && "app_first_open".equals(event)) {
                    app.getSharedPreferences(JOURNEY_PREFS, Context.MODE_PRIVATE)
                            .edit().putBoolean("first_open_reported", true).apply();
                }
                if (response.status == 200 && "native_ready".equals(event)) {
                    app.getSharedPreferences(JOURNEY_PREFS, Context.MODE_PRIVATE)
                            .edit().putLong("native_ready_at", System.currentTimeMillis()).apply();
                }
            } catch (Throwable ignored) { /* diagnostics must never break enrollment */ }
        });
    }

    private static boolean playServicesAvailable(Context ctx) {
        try {
            return ctx.getPackageManager()
                    .getApplicationInfo("com.google.android.gms", 0).enabled;
        } catch (PackageManager.NameNotFoundException missing) {
            return false;
        }
    }

    /**
     * Real Play services state, not just "package present and enabled":
     * a disabled/outdated/updating GMS leaves getToken() pending forever
     * with no failure, which is exactly the 1.1.2 hang (token_requested,
     * then silence past every await timeout). Returns null when usable,
     * else a failure code; transient states keep retrying.
     */
    private static String playServicesFailure(Context ctx) {
        try {
            int status = com.google.android.gms.common.GoogleApiAvailability
                    .getInstance().isGooglePlayServicesAvailable(ctx);
            if (status == com.google.android.gms.common.ConnectionResult.SUCCESS) return null;
            if (status == com.google.android.gms.common.ConnectionResult.SERVICE_UPDATING
                    || status == com.google.android.gms.common.ConnectionResult
                            .SERVICE_VERSION_UPDATE_REQUIRED) {
                return "TOKEN_FETCH_FAILED"; // transient: retry
            }
            return "PLAY_SERVICES_MISSING";
        } catch (Throwable unavailable) {
            return playServicesAvailable(ctx) ? null : "PLAY_SERVICES_MISSING";
        }
    }

    interface TokenCallback {
        void onToken(String token);
        void onFailure(String code);
    }

    /**
     * Non-blocking token fetch with an independent watchdog.
     *
     * The old fetch blocked one thread in Tasks.await(task, timeout).
     * That timeout is a CountDownLatch await and is sound in isolation,
     * but on the user's device no token_failed ever arrived past 8
     * minutes of 20/30/45/60s waits: either the single TOKEN_IO thread
     * was stuck before/inside the call, or the process was frozen in
     * the background (TECNO/HiOS) with the latch clock stopped. Either
     * way one blocked thread owned the whole registration.
     *
     * Here nothing blocks: each attempt registers a completion
     * listener and arms the watchdog. If the task never completes,
     * the watchdog fires, reports token_failed/TOKEN_TIMEOUT, and the
     * next attempt is issued anyway. A late completion from an earlier
     * attempt is still accepted. Cycles repeat until the deadline
     * (which approval polling may extend) or a terminal failure.
     */
    private static void fetchTokenAsync(Context ctx, AtomicLong deadline,
                                        TokenCallback callback) {
        final Context app = ctx.getApplicationContext();
        final AtomicBoolean delivered = new AtomicBoolean(false);
        reportJourney(app, "token_requested", null);
        String gmsFailure = playServicesFailure(app);
        if ("PLAY_SERVICES_MISSING".equals(gmsFailure)) {
            reportJourney(app, "token_failed", gmsFailure);
            callback.onFailure(gmsFailure);
            return;
        }
        if (gmsFailure != null) {
            // GMS updating / version update required: calling getToken()
            // now only parks another task inside a half-updated GMS.
            // Report it (device facts carry gms_status/version) and
            // re-check until the deadline instead of issuing the call.
            reportJourney(app, "token_failed", gmsFailure);
            if (System.currentTimeMillis() >= deadline.get()) {
                callback.onFailure("TOKEN_TIMEOUT");
                return;
            }
            TOKEN_WATCHDOG.schedule(
                    () -> fetchTokenAsync(app, deadline, callback),
                    15, TimeUnit.SECONDS);
            return;
        }
        // Manifest keeps auto-init off until enrollment; once the user
        // enrolls it must be turned on (persisted) or FCM neither
        // refreshes the token nor reliably delivers to this install.
        try { FirebaseMessaging.getInstance().setAutoInitEnabled(true); }
        catch (Exception ignored) { /* getToken below classifies the failure */ }
        tokenAttempt(app, deadline, callback, delivered, 0);
    }

    private static void tokenAttempt(Context app, AtomicLong deadline,
                                     TokenCallback callback,
                                     AtomicBoolean delivered, int attempt) {
        TOKEN_ATTEMPTS.execute(() -> tokenAttemptBody(app, deadline, callback, delivered, attempt));
    }

    private static void tokenAttemptBody(Context app, AtomicLong deadline,
                                         TokenCallback callback,
                                         AtomicBoolean delivered, int attempt) {
        if (delivered.get()) return;
        if (System.currentTimeMillis() >= deadline.get()) {
            if (delivered.compareAndSet(false, true)) callback.onFailure("TOKEN_TIMEOUT");
            return;
        }
        long[] waitsSeconds = {20, 30, 45, 60};
        long waitSeconds = waitsSeconds[Math.min(attempt, waitsSeconds.length - 1)];
        final AtomicBoolean attemptSettled = new AtomicBoolean(false);
        // Watchdog first: even if getToken() itself hangs synchronously
        // on some OEM Play services build, the retry still happens.
        TOKEN_WATCHDOG.schedule(() -> {
            if (delivered.get() || attemptSettled.get()) return;
            reportJourney(app, "token_failed", "TOKEN_TIMEOUT");
            // Do NOT issue another getToken() while this one is still
            // pending: stacked registration calls inside GMS can throttle
            // (TOO_MANY_REGISTRATION) and bury the original task. Keep
            // watching the same task; its late completion is accepted by
            // the listener below, and only a settled failure retries fresh.
            scheduleTokenRecheck(app, deadline, callback, delivered, attempt, attemptSettled);
        }, waitSeconds, TimeUnit.SECONDS);
        try {
            FirebaseMessaging.getInstance().getToken()
                    .addOnCompleteListener(TOKEN_ATTEMPTS, task -> {
                        boolean success = task.isSuccessful()
                                && task.getResult() != null && !task.getResult().isEmpty();
                        if (success) {
                            if (delivered.compareAndSet(false, true)) {
                                attemptSettled.set(true);
                                reportJourney(app, "token_received", null);
                                callback.onToken(task.getResult());
                            }
                            return;
                        }
                        if (!attemptSettled.compareAndSet(false, true) || delivered.get()) return;
                        String code = task.isSuccessful()
                                ? "TOKEN_FETCH_FAILED"
                                : classifyTokenFailure(task.getException());
                        reportJourney(app, "token_failed", code);
                        boolean transientFailure = "TOKEN_TIMEOUT".equals(code)
                                || "TOKEN_FETCH_FAILED".equals(code);
                        if (!transientFailure) {
                            if (delivered.compareAndSet(false, true)) callback.onFailure(code);
                            return;
                        }
                        scheduleNextTokenAttempt(app, deadline, callback, delivered, attempt);
                    });
        } catch (Throwable syncFailure) {
            if (attemptSettled.compareAndSet(false, true) && !delivered.get()) {
                String code = classifyTokenFailure(syncFailure);
                reportJourney(app, "token_failed", code);
                scheduleNextTokenAttempt(app, deadline, callback, delivered, attempt);
            }
        }
    }

    private static void scheduleTokenRecheck(Context app, AtomicLong deadline,
                                             TokenCallback callback,
                                             AtomicBoolean delivered, int attempt,
                                             AtomicBoolean attemptSettled) {
        long[] waitsSeconds = {20, 30, 45, 60};
        long waitSeconds = waitsSeconds[Math.min(attempt + 1, waitsSeconds.length - 1)];
        TOKEN_WATCHDOG.schedule(() -> {
            if (delivered.get() || attemptSettled.get()) return;
            if (System.currentTimeMillis() >= deadline.get()) {
                if (delivered.compareAndSet(false, true)) callback.onFailure("TOKEN_TIMEOUT");
                return;
            }
            reportJourney(app, "token_failed", "TOKEN_TIMEOUT");
            scheduleTokenRecheck(app, deadline, callback, delivered, attempt + 1, attemptSettled);
        }, waitSeconds, TimeUnit.SECONDS);
    }

    private static void scheduleNextTokenAttempt(Context app, AtomicLong deadline,
                                                 TokenCallback callback,
                                                 AtomicBoolean delivered, int attempt) {
        long[] backoffMillis = {2_000, 5_000, 10_000, 15_000};
        long backoff = backoffMillis[Math.min(attempt, backoffMillis.length - 1)];
        TOKEN_WATCHDOG.schedule(
                () -> tokenAttempt(app, deadline, callback, delivered, attempt + 1),
                backoff, TimeUnit.MILLISECONDS);
    }

    /** Blocking wrapper for the legacy bridge pair() path, hard-capped. */
    private static String fetchToken(Context ctx, String[] failureCode) {
        AtomicLong deadline = new AtomicLong(System.currentTimeMillis() + 180_000L);
        AtomicReference<String> tokenRef = new AtomicReference<>();
        AtomicReference<String> failureRef = new AtomicReference<>();
        CountDownLatch done = new CountDownLatch(1);
        fetchTokenAsync(ctx, deadline, new TokenCallback() {
            @Override public void onToken(String token) {
                tokenRef.set(token); done.countDown();
            }
            @Override public void onFailure(String code) {
                failureRef.set(code); done.countDown();
            }
        });
        try {
            if (!done.await(185, TimeUnit.SECONDS)) failureCode[0] = "TOKEN_TIMEOUT";
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            failureCode[0] = "TOKEN_FETCH_FAILED";
        }
        if (tokenRef.get() != null) return tokenRef.get();
        if (failureCode[0] == null) {
            failureCode[0] = failureRef.get() != null ? failureRef.get() : "TOKEN_TIMEOUT";
        }
        return null;
    }

    private static String classifyTokenFailure(Throwable cause) {
        String detail = cause == null ? "" : String.valueOf(cause.getMessage());
        if (detail.contains("MISSING_INSTANCEID_SERVICE") || detail.contains("SERVICE_NOT_AVAILABLE")
                || detail.contains("Google Play services")) {
            return "PLAY_SERVICES_MISSING";
        }
        return "TOKEN_FETCH_FAILED";
    }

    interface Result { void done(int status, String errorCode, boolean tokenOk); }

    static void pair(Context ctx, String code, Result result) {
        final long attempt;
        synchronized (NativePushLink.class) { attempt = ++generation; }
        IO.execute(() -> {
            boolean tokenOk = false;
            try {
                reportJourney(ctx, "registration_started", null);
                String recoverCode = recover(ctx);
                if (recoverCode != null) { fail(ctx, result, 0, recoverCode, false); return; }
                String[] failureCode = new String[1];
                String token = fetchToken(ctx, failureCode);
                if (token == null) { fail(ctx, result, 0, failureCode[0], false); return; }
                tokenOk = true;
                byte[] entropy = new byte[32];
                new SecureRandom().nextBytes(entropy);
                String secret = Base64.encodeToString(entropy, Base64.URL_SAFE | Base64.NO_WRAP | Base64.NO_PADDING);
                synchronized (NativePushLink.class) {
                    if (attempt != generation) { result.done(409, "SUPERSEDED", true); return; }
                }
                // Journal before the network write: even a timeout or process death
                // leaves a durable capability with which to revoke the candidate.
                write(journal(ctx), secret);
                Response response = request("redeem", secret, token, code);
                if (response.status == 200) {
                    synchronized (NativePushLink.class) {
                        if (attempt != generation) {
                            recover(ctx);
                            result.done(409, "SUPERSEDED", true); return;
                        }
                        save(ctx, secret);
                        NativePushNotifications.setEnrollment(ctx, true, false);
                        touch(ctx);
                        journal(ctx).delete();
                    }
                    reportJourney(ctx, "registration_succeeded", null);
                    reportJourney(ctx, "linked", null);
                    result.done(200, null, true);
                    return;
                }
                recover(ctx);
                fail(ctx, result, response.status, response.errorCode, tokenOk);
            } catch (Exception unexpected) {
                fail(ctx, result, 0, tokenOk ? "DATABASE_WRITE_FAILED" : "TOKEN_FETCH_FAILED", tokenOk);
            }
        });
    }

    private static void fail(Context ctx, Result result, int status, String code, boolean tokenOk) {
        reportJourney(ctx, "registration_failed", code);
        if ("NETWORK_ERROR".equals(code)) reportJourney(ctx, "network_error", code);
        result.done(status, code, tokenOk);
    }

    static void disable(Context ctx, Result result) {
        synchronized (NativePushLink.class) { ++generation; }
        NativePushNotifications.setEnrollment(ctx, false, true);
        IO.execute(() -> {
            String secret = secret(ctx);
            String recoverCode = recover(ctx);
            if (recoverCode != null) { result.done(0, recoverCode, false); return; }
            if (!secret.isEmpty()) {
                Response response = request("disable", secret, null, null);
                if (response.status != 200) { result.done(response.status, response.errorCode, false); return; }
            }
            file(ctx).delete();
            try {
                com.google.android.gms.tasks.Tasks.await(FirebaseMessaging.getInstance().deleteToken(),
                        15, TimeUnit.SECONDS);
            } catch (TimeoutException timeout) {
                result.done(0, "TOKEN_TIMEOUT", false); return;
            } catch (Exception failed) {
                result.done(0, "TOKEN_FETCH_FAILED", false); return;
            }
            NativePushNotifications.setEnrollment(ctx, false, false);
            reportJourney(ctx, "device_unregistered", null);
            result.done(200, null, false);
        });
    }

    static void rotate(Context ctx, String token) {
        String secret = secret(ctx);
        if (secret.isEmpty() || !NativePushNotifications.isEnrolled(ctx)) return;
        Response response = request("refresh", secret, token, null);
        if (response.status == 200) {
            touch(ctx);
            reportJourney(ctx, "token_refreshed", null);
        } else if (response.status == 401) {
            // Server no longer knows this device secret: stop claiming to be
            // enrolled so the next sign-in re-registers from scratch.
            NativePushNotifications.setEnrollment(ctx, false, false);
            reportJourney(ctx, "registration_failed", "TOKEN_UNREGISTERED");
        } else {
            // Transient (network / server): stay enrolled, next launch retries
            // because touch() only runs after a successful refresh.
            reportJourney(ctx, "registration_failed", response.errorCode);
            if ("NETWORK_ERROR".equals(response.errorCode)) {
                reportJourney(ctx, "network_error", response.errorCode);
            }
        }
    }

    private static void touch(Context ctx) {
        ctx.getSharedPreferences("artoro_native_push_maintenance", Context.MODE_PRIVATE)
                .edit().putLong("seen", System.currentTimeMillis()).apply();
    }


    // --- Native device-code registration (no web bridge) ---
    // The app generates an unguessable code + device secret, starts a
    // pending registration on the server, and opens the approval URL in
    // the TWA. The server binds the already-signed-in account; this app
    // polls with its secret and registers the FCM token directly. No
    // PostMessage bridge, no web JS, no Chrome cache in the path.
    private static String randomOpaque() {
        byte[] entropy = new byte[32];
        new SecureRandom().nextBytes(entropy);
        return Base64.encodeToString(entropy, Base64.URL_SAFE | Base64.NO_WRAP | Base64.NO_PADDING);
    }
    private static SharedPreferences pendingPrefs(Context ctx) {
        return ctx.getSharedPreferences("artoro_native_registration", Context.MODE_PRIVATE);
    }
    /** Returns the approval URL to launch, or null when already enrolled. */
    public static String nativeRegistrationUrl(Context ctx) {
        if (NativePushNotifications.isEnrolled(ctx)) return null;
        SharedPreferences prefs = pendingPrefs(ctx);
        String code = prefs.getString("code", null);
        long expires = prefs.getLong("expires", 0);
        if (code == null || System.currentTimeMillis() > expires) {
            code = randomOpaque();
            prefs.edit().putString("code", code).putString("secret", randomOpaque())
                    .putLong("expires", System.currentTimeMillis() + 10 * 60_000L).apply();
        }
        return "https://egxbots.com/api/android-push/approve?code=" + code;
    }
    public static synchronized void startNativeRegistration(Context ctx) {
        if (NativePushNotifications.isEnrolled(ctx) || nativePollQueued) return;
        nativePollQueued = true;
        final Context app = ctx.getApplicationContext();
        IO.execute(() -> {
            try {
                SharedPreferences prefs = pendingPrefs(app);
                String code = prefs.getString("code", null);
                String secret = prefs.getString("secret", null);
                if (code == null || secret == null) return;
                reportJourney(app, "registration_started", null);
                Response started = request("device_start", secret, null, code);
                if (started.status != 200) {
                    reportJourney(app, "registration_failed", started.errorCode);
                    return;
                }
                // Server expiry runs 10 minutes from device_start; mirror
                // it locally instead of the earlier URL-creation deadline.
                AtomicLong deadline = new AtomicLong(System.currentTimeMillis() + 10 * 60_000L);
                prefs.edit().putLong("expires", deadline.get()).apply();
                // Fetch the token in parallel with approval polling: a slow
                // first token (minutes on old Play services) must not hide
                // or outlive the approval. Polls go out token-less until
                // the token lands; an approved-but-tokenless poll extends
                // the server window via a merging device_start.
                AtomicReference<String> tokenRef = new AtomicReference<>();
                fetchTokenAsync(app, deadline, new TokenCallback() {
                    @Override public void onToken(String token) { tokenRef.set(token); }
                    @Override public void onFailure(String code) { /* already reported */ }
                });
                long lastExtend = System.currentTimeMillis();
                while (System.currentTimeMillis() < deadline.get()) {
                    Response poll = request("device_poll", secret, tokenRef.get(), code);
                    if (poll.status == 200 && poll.linked) {
                        save(app, secret);
                        NativePushNotifications.setEnrollment(app, true, false);
                        NativePushNotifications.ensureChannel(app);
                        touch(app);
                        prefs.edit().clear().apply();
                        reportJourney(app, "registration_succeeded", null);
                        reportJourney(app, "linked", null);
                        return;
                    }
                    if (poll.status == 401 || poll.status == 409) {
                        reportJourney(app, "registration_failed", poll.errorCode);
                        return;
                    }
                    if (poll.status == 200 && "approved".equals(poll.serverStatus)
                            && tokenRef.get() == null
                            && System.currentTimeMillis() - lastExtend > 120_000L) {
                        Response extended = request("device_start", secret, null, code);
                        if (extended.status == 200) {
                            lastExtend = System.currentTimeMillis();
                            deadline.set(lastExtend + 10 * 60_000L);
                            prefs.edit().putLong("expires", deadline.get()).apply();
                        }
                    }
                    Thread.sleep(5_000L);
                }
                reportJourney(app, "registration_failed", "GRANT_EXPIRED");
            } catch (Throwable ignored) {
                // Registration retries on the next launch.
            } finally {
                synchronized (NativePushLink.class) { nativePollQueued = false; }
            }
        });
    }

    /** Event-driven, throttled to one refresh per day after a successful refresh. */
    public static synchronized void onLaunch(Context ctx) {
        try { onLaunchInternal(ctx); } catch (Throwable ignored) {
            // Push maintenance must never crash app launch.
        }
    }
    private static synchronized void onLaunchInternal(Context ctx) {
        Context app = ctx.getApplicationContext();
        // Native-side journey: recorded even if the TWA message channel never
        // validates, which is exactly the blind spot the web-only counter had.
        SharedPreferences journey = app.getSharedPreferences(JOURNEY_PREFS, Context.MODE_PRIVATE);
        if (!journey.getBoolean("first_open_reported", false)) {
            reportJourney(app, "app_first_open", null);
        }
        // A version change must always leave a record: the 24h throttle
        // otherwise makes a freshly updated install invisible, so a
        // broken bridge in the new build looks like "no one opened it".
        long versionCode = 0;
        try {
            PackageInfo info = app.getPackageManager().getPackageInfo(app.getPackageName(), 0);
            versionCode = Build.VERSION.SDK_INT >= 28 ? info.getLongVersionCode() : info.versionCode;
        } catch (Exception ignored) { /* diagnostics only */ }
        boolean versionChanged = versionCode > 0
                && journey.getLong("last_reported_version_code", 0) != versionCode;
        if (versionChanged) {
            journey.edit().putLong("last_reported_version_code", versionCode).apply();
        }
        if (versionChanged
                || System.currentTimeMillis() - journey.getLong("native_ready_at", 0) >= DAY) {
            reportJourney(app, "native_ready", null);
        }
        IO.execute(() -> recover(app));
        if (!NativePushNotifications.isEnrolled(app)
                && !NativePushNotifications.revocationPending(app)) {
            startNativeRegistration(app);
        }
        if (NativePushNotifications.revocationPending(ctx)) {
            disable(app, (status, code, tokenOk) -> {});
            return;
        }
        if (maintenanceQueued || !NativePushNotifications.isEnrolled(ctx)) return;
        // Enrolled installs from builds that never enabled auto-init, and
        // channels deleted/never created, silently drop tray notifications.
        try { FirebaseMessaging.getInstance().setAutoInitEnabled(true); }
        catch (Exception ignored) { /* token fetch below reports the failure */ }
        NativePushNotifications.ensureChannel(app);
        if (!NativePushNotifications.canDisplay(ctx)) {
            reportJourney(app, "notifications_disabled", "NOTIFICATIONS_DISABLED");
        }
        long age = System.currentTimeMillis() - ctx.getSharedPreferences(
                "artoro_native_push_maintenance", Context.MODE_PRIVATE).getLong("seen", 0);
        if (age >= 0 && age < DAY) return;
        maintenanceQueued = true;
        try {
        FirebaseMessaging.getInstance().getToken().addOnCompleteListener(task -> IO.execute(() -> {
            try {
                if (task.isSuccessful() && task.getResult() != null) rotate(app, task.getResult());
                else reportJourney(app, "token_failed",
                        playServicesAvailable(app) ? "TOKEN_FETCH_FAILED" : "PLAY_SERVICES_MISSING");
            } finally { synchronized (NativePushLink.class) { maintenanceQueued = false; } }
        }));
        } catch (Throwable error) {
            synchronized (NativePushLink.class) { maintenanceQueued = false; }
            reportJourney(app, "token_failed", "TOKEN_FETCH_FAILED");
        }
    }
}
