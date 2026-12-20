# Android enrollment diagnostics

Local implementation, not deployed.

The admin endpoint now reads the latest 2,000 client observations from the last seven days.
The admin UI displays stage counts and recent timestamps. Counts represent browser-stage-day
observations, not unique physical hardware or verified installs.

The bridge reports native ready, signed in, local/account opt out, authentication failure,
grant failure, grant issued, native timeout, network failure, enrollment acknowledged,
and enrollment failure without a detailed reason. No grants, FCM tokens, message text or
user identifiers are included in diagnostic payloads.

The API validates same-origin, fixed stages and hashed browser identifiers. Upsert keys
deduplicate each browser-stage-day. Telemetry failures never block enrollment.
The new first-open marker permits another attempt on existing clients. It still depends
on the native bridge arriving; a missing bridge cannot be diagnosed as a successful install.
Historical failed attempts cannot be reconstructed from this feature.

Current APKs expose enrollment success/failure only. Permission request, FCM token retrieval,
and their individual errors are not yet independently observable. The admin labels the generic
failure accordingly. Detailed native instrumentation requires an APK update.

Validation: three Jest suites, 12 tests. TypeScript checked separately.
No production messages, enrollment settings or user preferences were modified.
