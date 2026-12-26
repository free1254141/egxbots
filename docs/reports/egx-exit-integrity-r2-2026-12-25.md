# EGX exit integrity — R2 review follow-up
Date: 25 December 2026. Local patch only; no live database mutation, paid calls, alerts, source control push or deployment.

## Defects closed
1. Medium candidate gate previously accepted an apparently coherent same-session candle even if exact post-close refresh verification was absent. Gate now validates identity, current-session, positive trading volume, exact persisted row timestamp at/after Cairo settlement, and matching model entry price. It re-checks prior to insertion.
2. Both normal daily and independent recovery paths now forward a per-symbol proof map to medium BUY generation and short close. No proof is never interpreted as success. Intraday observations remain distinct.
3. Manual Telegram /daily and internal web short preview retrieve the same read-only proof from the latest expected-session close job; missing evidence is explained, historical short records are retained and active stale signals withheld.
4. Short close history evidence and execution ordering tightened: current bars must be certified; no premature trailing protection from a pre-entry high; intraday entry stop breached by a verified final close is handled at next executable open; corporate action history with irreconcilable basis remains for review.

## Tests and boundaries
- R1 manifest retained and validated before R2 overlay (17 runtime files). R2 modifies only explicitly changed files and adds the required short/manual caller modules.
- The reset cloud Python runtime lacks pytest and requests; no attempt to install provider packages or call network. Direct fixture harness invoked real test functions and real runtime policy code or actual AST-extracted heavy entrypoints, with all socket connect/connect_ex/create_connection hard blocked and provider calls replaced by a failing stub only at external integration boundaries.
- 56 direct focused tests passed covering legacy position write guards, medium close historical/stale/current, independent medium and short generator proof forwarding, daily continuation thresholds, price verification, critical lane and current candidate proof, manual Telegram and web caller branches.
- Prior release evidence (pre-R2): 203 integrated + 9 short/fast tests; independent reviewer 75 tests; existing baseline limitations noted in R1 manifest/documentation. Not represented as a R2 pytest run.

- Additional direct isolated fixture results: 9 short/fast exit tests and 44 corporate/medium/operation follow-up tests passed. The broader index test module could not import requests.adapters in the reset runtime; it is not counted as passed.

- Final short replay patch independently exercised 12/12 short-focused tests with sockets blocked. The exact verified current subset is allowed only if existing session coverage passes; unresolved symbols are named internally, phase status remains partial, and only changed proof can trigger recomputation. Previously reserved delivery intents keep immutable trade snapshots and durable entry cap: changed later calculations cannot rewrite an already-published signal, generate duplicate delivery, or exceed the original close-pending cohort cap of 15 across partial retries (morning/midday entries unchanged). Public web metadata exposes unresolved count, not protected active symbols.


## HF publication
Published after explicit user approval: `b9b9cb956fab117a13dd1944cf03f9e38fab8239`, parent `a85d486f04eb42d5a6ba72843952cf2bedca8d8b`. Offload merge preserved upstream stock schema correction; 19 unchanged reviewed blobs, one merged non-overlapping AST verified. 20/20 published blob matches. Space RUNNING; /health 200; COMI.EGX 127.75 via Supabase as of 2026-12-24, HTTP 200. No GitHub, Vercel, Supabase schema changes, production jobs, or external alerts initiated. Sunday live session verification still pending.


## ملحق حالة التوثيق — 26 ديسمبر 2026
هذا التقرير يسجل وقائع/اختبارات 25 ديسمبر كما كانت وقتها، لا يعاد تأريخ نتائجه على الإصدار الأحدث. آخر HF موثق من المراجعة اللاحقة هو `148c6c3d992e6a365ee12c37ffec42ec24498293`؛ 19/20 من ملفات الأنظمة الثلاثة مطابقة لـR2 `b9b9cb956fab117a13dd1944cf03f9e38fab8239`، والتغيير المختلف هو `api/routers/offload.py` لإصلاح هوية السوق. اختبار جلسة أمامية بعد هذا الإصدار ما زال مطلوبًا؛ لا استنتاج جديد عن الربحية أو أداء العملاء. تحديثات النصوص في هذه الحزمة محلية ولم تُنشر.
