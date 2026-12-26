# Follow-up task continuity and official EGX30 membership — 26 December 2026

The live conversation lost the financial/SMA screen when the user supplied only dates, an index or a short acceptance. Some legacy standalone cache paths could also substitute an index summary during a conversation.

The main model now resolves the active user task before tool planning on follow-up turns. User predicates, session count, dates and universe are retained in structured context. This resolution has no portfolio mutation authority. Its token use is included in chat usage. If the context call is unavailable, original history remains available to the planner.

Market screening supports explicit start/end bounds while retaining the last N completed sessions. A range containing fewer than N sessions is rejected. Fundamentals remain the dated platform snapshot; this does not claim historical fundamentals or historical index membership.

EGX30 is intersected inside the tool using the Egyptian Exchange endpoint:
https://beta.egx.com.eg/api/bff/egx/index-constituents?indexName=CASE30
Official page:
https://beta.egx.com.eg/en/market/indices/constituents?index=CASE30
The official response on the review date contains 31 securities, including VLMR and VLMRA. Returned security identifiers are preserved. Missing/partial source pages fail verification; a truncated screen cannot claim a complete intersection. Source and retrieval timestamp accompany the result. The response is cached in-process by UTC day.

The production HF pipeline, tool dispatcher and SMA screen had changes absent from origin/main. This change reconciles those deployed versions into Git before applying follow-up changes. It retains signed portfolio confirmation and dispatcher authorization already on HF. Offline fixtures now explicitly authorize synthetic post-confirmation ledger tests, while a separate negative test verifies that context resolution cannot bypass authorization. Existing notification tests are aligned with current bot/report routes and report readiness fields; notification runtime behavior is unchanged in this patch.

Local runtime with live model/data replayed the four original messages in one history: financial SMA screen, January–December bounds, EGX30 restriction, then acceptance. It returned 38 market matches and 10 officially intersected securities while retaining the 25-session window ending 24 December. The previous guessed index list included CIEB/HDBK/EXPA, which are absent from the current official membership response. The verified matches were ADIB, MFPC, ORHD, MCQE, VLMRA, VLMR, EGAL, ALCN, EMFD and ORAS. VLMR prices remain USD, VLMRA EGP.

Production acceptance and revision results are appended after deployment. Additional task-resolution inference adds latency and tokens to follow-up turns; no performance saving is claimed.

Offline acceptance: complete invariant gate PASS, 488 tests, 64 compiled files, 32 HF import modules. Four additional official-source/authorization regressions passed.

Production replay on HF cc65e1ec completed all four original turns in one session, retaining 38 market matches then 10 official EGX30 matches. Added an exportable SMA table to the same result, preserving currencies and official provenance. Table-focused regression run passed 49 tests and the complete 488-test invariant gate passed again.

Final production acceptance completed on HF 37666f61e91e2a6c98c497ede0ad895bd9600bbd, code commit 91d6ac8b. All four original messages completed in one session. Both EGX30 follow-ups returned an exportable table with exactly 10 rows and the official EGX constituent page as source. The date-only turn retained the 25-session screen and 38 market matches. HF reached RUNNING and health returned HTTP 200. Current membership, dated fundamentals and incomplete market coverage remain explicitly described in the result.
