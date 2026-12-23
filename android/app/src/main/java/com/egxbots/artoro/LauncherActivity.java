/*
 * Copyright 2020 Google Inc. All Rights Reserved.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *      http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */
package com.egxbots.artoro;

import android.content.ComponentName;
import android.content.Intent;
import android.content.pm.ActivityInfo;
import android.content.pm.ShortcutInfo;
import android.content.pm.ShortcutManager;
import android.graphics.drawable.Icon;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import java.util.Collections;

public class LauncherActivity
        extends com.google.androidbrowserhelper.trusted.LauncherActivity {
    private static final String ORIGIN = "https://egxbots.com";
    private Object nativeBridge;
    private boolean resumedOnce;

    @Override
    protected boolean shouldLaunchImmediately() {
        return !getResources().getBoolean(R.bool.artoroNativePushPilot);
    }

    @Override
    public void onRequestPermissionsResult(int code, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(code, permissions, results);
        if (code == 992 && nativeBridge != null) {
            String method = results.length > 0
                    && results[0] == android.content.pm.PackageManager.PERMISSION_GRANTED
                    ? "permissionGranted" : "permissionDenied";
            try { nativeBridge.getClass().getMethod(method).invoke(nativeBridge); }
            catch (Throwable ignored) {}
        }
    }

    @Override
    protected void onDestroy() {
        if (nativeBridge != null) {
            try { nativeBridge.getClass().getMethod("destroy").invoke(nativeBridge); }
            catch (Throwable ignored) {}
        }
        super.onDestroy();
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        if (getResources().getBoolean(R.bool.artoroNativePushPilot)) {
            try {
                nativeBridge = Class.forName("com.egxbots.artoro.push.NativePushBridge")
                        .getConstructor(android.app.Activity.class, Uri.class)
                        .newInstance(this, getLaunchingUrl());
            } catch (Throwable error) {
                // LinkageError (missing/mismatched library class) must not
                // crash launch; fall back to the plain TWA.
                try { super.launchTwa(); } catch (Throwable ignored) { finish(); }
            }
        }
        try { publishNativePushShortcut(); } catch (Throwable ignored) {}
        try { refreshNativePushLink(); } catch (Throwable ignored) {}
        // Setting an orientation crashes the app due to the transparent background on Android 8.0
        // Oreo and below. We only set the orientation on Oreo and above. This only affects the
        // splash screen and Chrome will still respect the orientation.
        // See https://github.com/GoogleChromeLabs/bubblewrap/issues/496 for details.
        if (Build.VERSION.SDK_INT > Build.VERSION_CODES.O) {
            setRequestedOrientation(ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED);
        } else {
            setRequestedOrientation(ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED);
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        // Returning to the app (e.g. after fixing notification settings or
        // regaining connectivity) retries token refresh / pending recovery.
        // onLaunch throttles itself; skip the resume that follows onCreate.
        if (resumedOnce) {
            try { refreshNativePushLink(); } catch (Throwable ignored) {}
            // Re-announce bridge readiness on return to the app: the web
            // layer may have lost the one-shot ready message across an SPA
            // navigation or sign-in reload and would otherwise never
            // request enrollment.
            if (nativeBridge != null) {
                try { nativeBridge.getClass().getMethod("reannounce").invoke(nativeBridge); }
                catch (Throwable ignored) {}
            }
        }
        resumedOnce = true;
    }

    private void refreshNativePushLink() {
        if (!getResources().getBoolean(R.bool.artoroNativePushPilot)) return;
        try {
            Class.forName("com.egxbots.artoro.push.NativePushLink")
                    .getMethod("onLaunch", android.content.Context.class).invoke(null, this);
        } catch (Throwable ignored) {}
    }

    private void publishNativePushShortcut() {
        if (!getResources().getBoolean(R.bool.artoroNativePushPilot)
                || Build.VERSION.SDK_INT < Build.VERSION_CODES.N_MR1) {
            return;
        }
        ShortcutManager shortcuts = getSystemService(ShortcutManager.class);
        if (shortcuts == null || shortcuts.isRateLimitingActive()) {
            return;
        }
        String id = "artoro-native-push-settings";
        for (ShortcutInfo existing : shortcuts.getDynamicShortcuts()) {
            if (id.equals(existing.getId())) {
                return;
            }
        }
        Intent pilot = new Intent(Intent.ACTION_VIEW);
        pilot.setClassName(this, "com.egxbots.artoro.push.NativePushPilotActivity");
        String label = getResources().getConfiguration().getLocales().get(0).getLanguage().equals("ar")
                ? "الإشعارات" : "Notifications";
        try {
            shortcuts.addDynamicShortcuts(Collections.singletonList(
                    new ShortcutInfo.Builder(this, id)
                            .setActivity(new ComponentName(this, LauncherActivity.class))
                            .setShortLabel(label)
                            .setIcon(Icon.createWithResource(this, R.drawable.shortcut_0))
                            .setIntent(pilot)
                            .build()));
        } catch (IllegalArgumentException | IllegalStateException ignored) {
            // A launcher lacking a free shortcut slot must not block opening ARTORO.
        }
    }

    private static String pathFor(String kind, String subkind) {
        String sub = subkind == null ? "" : subkind;
        if ("daily_report".equals(sub) || "daily_report".equals(kind)) return "/reports";
        if ("update".equals(sub)) return "/dl/artoro";
        if ("short_swing".equals(sub)) return "/scanner/backtests?tab=short_swings";
        if ("scanner_alert".equals(sub)) return "/scanner/backtests?tab=fast_scanner";
        if ("no_buy".equals(sub)) return "/scanner/backtests?tab=bots";
        if ("market_outlook".equals(sub)) return "/reports";
        if ("weekly_report".equals(sub) || "recommendation_new".equals(sub)
                || "recommendation_update".equals(sub) || "recommendation_exit".equals(sub)
                || "signal".equals(kind)) return "/scanner/backtests?tab=bots";
        if ("automation".equals(kind)) return "/chat?source=twa";
        return "/";
    }

    @Override
    protected Uri getLaunchingUrl() {
        if ("com.egxbots.artoro.PUSH_OPEN".equals(getIntent().getAction())
                || getIntent().getStringExtra("href") != null) {
            String href = getIntent().getStringExtra("href");
            String path;
            if (href != null && href.length() <= 300 && href.startsWith("/") && !href.startsWith("//")) {
                path = href;
            } else {
                path = pathFor(getIntent().getStringExtra("kind"), getIntent().getStringExtra("subkind"));
            }
            return Uri.parse(ORIGIN + path);
        }
        // Native device-code registration: when not enrolled, launch the
        // server approval URL directly. The signed-in session binds the
        // device server-side; no web bridge or client JS is involved.
        if (getResources().getBoolean(R.bool.artoroNativePushPilot)) {
            try {
                Object url = Class.forName("com.egxbots.artoro.push.NativePushLink")
                        .getMethod("nativeRegistrationUrl", android.content.Context.class)
                        .invoke(null, this);
                if (url instanceof String) return Uri.parse((String) url);
            } catch (Throwable ignored) {}
        }
        return super.getLaunchingUrl();
    }
}
