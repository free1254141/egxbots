package com.egxbots.artoro.push;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.provider.Settings;
import android.text.InputType;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.util.List;

public final class NativePushPilotActivity extends Activity {
    private EditText codeField;
    private TextView status;
    private Button pair, disable;
    private boolean busy;
    private boolean launchedFromLink;
    private static final int ASK_NOTIFICATIONS = 991;

    @Override
    public void onCreate(Bundle state) {
        super.onCreate(state);
        setTitle(R.string.artoro_native_push_title);
        NativePushNotifications.ensureChannel(this);
        ScrollView scroll = new ScrollView(this);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        int gap = (int) (20 * getResources().getDisplayMetrics().density);
        root.setPadding(gap, gap, gap, gap);
        scroll.addView(root);
        setContentView(scroll);
        TextView intro = new TextView(this);
        intro.setText(R.string.artoro_native_push_intro);
        root.addView(intro);
        Button account = button(root, R.string.artoro_native_push_account);
        account.setOnClickListener(v -> {
            Intent open = new Intent(Intent.ACTION_VIEW,
                    Uri.parse("https://egxbots.com/profile/android-push"));
            open.setClassName(getPackageName(), "com.egxbots.artoro.LauncherActivity");
            startActivity(open);
        });
        codeField = new EditText(this);
        codeField.setSaveEnabled(false);
        codeField.setSingleLine(true);
        codeField.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD
                | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        codeField.setHint(R.string.artoro_native_push_code);
        codeField.setTextDirection(android.view.View.TEXT_DIRECTION_LTR);
        root.addView(codeField);
        pair = button(root, R.string.artoro_native_push_enroll);
        pair.setOnClickListener(v -> begin());
        disable = button(root, R.string.artoro_native_push_remove);
        disable.setOnClickListener(v -> {
            setBusy(true);
            NativePushLink.disable(getApplicationContext(), (result, errorCode, tokenOk) -> runOnUiThread(() -> {
                setBusy(false);
                status.setText(result == 200 ? getString(R.string.artoro_native_push_removed)
                        : getString(R.string.artoro_native_push_remove_error) + codeSuffix(errorCode));
            }));
        });
        Button settings = button(root, R.string.artoro_native_push_settings);
        settings.setOnClickListener(v -> startActivity(new Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                .putExtra(Settings.EXTRA_APP_PACKAGE, getPackageName())));
        status = new TextView(this);
        root.addView(status);
        if (NativePushNotifications.isEnrolled(this)) status.setText(R.string.artoro_native_push_ready);
        setBusy(false);
        handleLink(getIntent());
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        handleLink(intent);
    }

    private void handleLink(Intent intent) {
        if (intent == null) return;
        Uri link = intent.getData();
        if (link == null || !"artoro".equals(link.getScheme()) || !"egxbots".equals(link.getHost())) return;
        List<String> parts = link.getPathSegments();
        if (parts != null && parts.size() == 2 && "pair".equals(parts.get(0))
                && parts.get(1).matches("[A-Za-z0-9_-]{43}")) {
            codeField.setText(parts.get(1));
            intent.setData(null);
            launchedFromLink = true;
            begin();
        }
    }

    private static String codeSuffix(String errorCode) {
        return errorCode == null ? "" : " (" + errorCode + ")";
    }

    private Button button(LinearLayout root, int text) {
        Button result = new Button(this);
        result.setText(text);
        root.addView(result);
        return result;
    }

    private void setBusy(boolean value) {
        busy = value;
        pair.setEnabled(!value);
        disable.setEnabled(!value && (NativePushNotifications.isEnrolled(this)
                || NativePushNotifications.revocationPending(this)));
    }

    private void begin() {
        if (busy) return;
        String code = codeField.getText().toString().trim();
        if (!code.matches("[A-Za-z0-9_-]{43}")) {
            status.setText(R.string.artoro_native_push_invalid);
            return;
        }
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                != PackageManager.PERMISSION_GRANTED) {
            NativePushLink.reportJourney(this, "permission_requested", null);
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, ASK_NOTIFICATIONS);
            return;
        }
        if (!NativePushNotifications.canDisplay(this)) {
            NativePushLink.reportJourney(this, "notifications_disabled", "NOTIFICATIONS_DISABLED");
            status.setText(getString(R.string.artoro_native_push_permission) + codeSuffix("NOTIFICATIONS_DISABLED"));
            return;
        }
        setBusy(true);
        NativePushLink.pair(getApplicationContext(), code, (result, errorCode, tokenOk) -> runOnUiThread(() -> {
            setBusy(false);
            if (result == 200) codeField.setText("");
            status.setText(result == 200 ? getString(R.string.artoro_native_push_ready)
                    : getString(result == 401 ? R.string.artoro_native_push_invalid
                            : R.string.artoro_native_push_failed) + codeSuffix(errorCode));
            if (result == 200 && launchedFromLink) {
                status.postDelayed(() -> { if (!isFinishing()) finish(); }, 900);
            }
        }));
    }

    @Override
    public void onRequestPermissionsResult(int code, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(code, permissions, results);
        if (code != ASK_NOTIFICATIONS) return;
        if (results.length != 0 && results[0] == PackageManager.PERMISSION_GRANTED) {
            NativePushLink.reportJourney(this, "permission_granted", null);
            begin();
        } else {
            NativePushLink.reportJourney(this, "permission_denied", "PERMISSION_DENIED");
            status.setText(getString(R.string.artoro_native_push_permission) + codeSuffix("PERMISSION_DENIED"));
        }
    }
}
