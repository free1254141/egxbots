# التشغيل اليومي الحالي

**آخر تحقق تشغيلي، 30 ديسمبر 2026 (القاهرة):** راجع [الجوبات الثلاثة، تغطية اللحظي، وإصدار HF](reports/egx-daily-ops-2026-12-30.md). هذا هو مرجع الحالة المرصودة لذلك اليوم؛ التغييرات المحلية واختباراتها منفصلة عن الإنتاج.

> **لقطة تاريخية بتاريخ 25 ديسمبر 2026 (لا تصف حالة النشر الحالية):** اقرأ [تدقيق الأنظمة الثلاثة 25 ديسمبر](reports/egx-three-strategy-integrity-2026-12-25.md) للأنظمة الثلاثة ونتائج الاختبار الفعلي والإصدارات المنشورة، و[جدولة EODHD والكوتا](reports/egx-inventory-early-weekly-2026-12-25.md) للتعديل الإضافي المحلي. بعد نشر الإصلاح الحالي سوف تتحقق قائمة الإدراج قبل اليوم التداولي؛ المسار الجديد المحلي يعمل الأحد 00:05 UTC (02:05 القاهرة شتاءً، 03:05 صيفًا)، بمحاولة احتياطية واحدة صباح الاثنين فقط عند عدم النجاح. لا جلب EODHD من إغلاق السوق بعد النشر. الأرقام التاريخية التالية لا تمثل حالة 25 ديسمبر.

**تحقق تاريخي في 26 ديسمبر (ليس الإصدار الحالي):** انظر [تدقيق الأنظمة الثلاثة](reports/egx-three-strategy-integrity-2026-12-25.md) لسجل التقييم التاريخي، وكان إصدار HF المرصود وقتها `148c6c3d992e6a365ee12c37ffec42ec24498293` (19 من 20 ملف استراتيجية مطابق لـR2 `b9b9cb956fab117a13dd1944cf03f9e38fab8239`؛ ملف هوية سوق واحد مختلف). لا يثبت ذلك تشغيلًا أماميًا أو أداءً جديدًا؛ كان اختبار الجلسة التالية معلقًا وقت كتابة ذلك السجل. لا تستخدم هذا السجل لتحديد حالة نشر ديسمبر 30.

المرجع الشامل الأحدث مع حالة إنتاج 14 أكتوبر وخطوات التشغيلين: [مرجع التشغيل اليومي](daily-operation-reference.md). الأرقام والتحقق أدناه سجل تاريخي لجولة 13 أكتوبر.

مرجع التشغيل المحلي، محدث في 13 أكتوبر 2026 بتوقيت القاهرة. هذه الجولة محلية فقط: لا رفع Git، ولا نشر HF/Vercel، ولا تشغيل دورة إنتاج للتحقق.

## مراحل التشغيل والاستكمال

- المسار المعتمد هو `api/daily_bot_run.py`؛ لا تستبدله بنسخة قديمة. تحديث الأسعار محدود الوقت والمحاولات، ويحفظ التقدم. قائمة EGX تتحدث أسبوعيًا من EODHD مع الاحتفاظ بآخر قائمة سليمة عند الفشل.
- الاستكمال يستخدم نفس معرف التشغيل وتاريخه ومرحلته. سجلات التدقيق محفوظة؛ محاولة محجوبة بسبب نقص الأسعار لا تمحو نجاح مرحلة سابقة ولا تستهلك إعادة تنفيذ فعلية. قرارات الجاهزية تستخدم النتائج الفعالة، لا كل حالات الفشل التاريخية.
- الحسابات والمؤشرات تسبق التوصيات القصيرة، ثم ML والأخبار وبقية المراحل. مراحل النجاح لا تعاد لمجرد تشغيل الاستكمال.
- إصلاح أسعار التوصيات المفتوحة محدود بالأسهم المحتاجة، ويشترط قراءة سعر جلسة صالح بعد الإصلاح. نقص سعر EITP أو EPPK لا يبرر إغلاقًا مصطنعًا أو توصية BUY لتعويض العدد.

## التوصيات القصيرة

- الدخول أثناء الجلسة يحتاج جلسة مفتوحة، وسعرًا مرصودًا في نفس يوم الجلسة، وحجمًا موجبًا، وشروط الاستراتيجية وبوابة السوق. يسجل `entry_mode=intraday` وسعر الدخول و`observed_at`.
- وقت الرصد هو وقت الحصول على لقطة المزود، وليس إثباتًا لوقت آخر صفقة أو ضمان عدم تأخر المزود. جمع اللقطات يعيد استخدام تحديث الأسعار نفسه؛ لا طلب مزود لكل زائر.
- لا يعاد تمثيل الدخول كأنه حدث عند افتتاح اليوم، ولا تستخدم قمة/قاع الشمعة اليومية السابقان للدخول لحساب خروج أو تأمين. الدخول المنشور يظل ثابتًا عند إعادة الحساب في الإغلاق.
- إشارات الغد المعلقة تولد في مرحلة close وحدها. إعادة استخدام snapshot تتطلب يوم الجلسة ومرحلتها، مع المحافظة على سجل التسليم ومنع إعادة الرسائل المؤكدة.

## الشات والبيانات

- تعريف شمعة اليوم لا يؤكد إغلاقها النهائي؛ يلزم دليل اكتمال الجلسة من المصدر. المرجع التفصيلي هو [توثيق الشات](chatbot-current-architecture.md).
- الملاحظات التفسيرية تدخل جولة التحسين الإرشادية الحالية، ولا تتحول إلى سبب رفض جديد أو رد جاف. تبقى حواجز الأرقام غير المدعومة والخصوصية فعالة.
- `country_summary` قد يغيب أو يعيد استجابة `None`؛ تستخدم نسخة محلية سليمة أو قاموسًا فارغًا دون قراءة `.data` من `None`.

## مصادر السجل وحدود التحقق

- [تفاصيل الاستكمال وقائمة الأسهم](reports/daily-continuation-and-inventory-2026-10-12.md).
- [تقليل زمن تحديث الأسعار](reports/daily-price-sync-speed-2026-10-12.md).
- [التشغيل على مرحلتين وتسليم التوصيات](daily-two-phase-runbook-2026-10-07.md): سجل تاريخي؛ قواعد الدخول أثناء الجلسة أعلاه أحدث من وصف الدخول في الغد فقط.
- أفاد المستخدم بأن تشغيل 13 أكتوبر سجل 211/275 سعرًا ثم استعاد سهمًا واحدًا من 64 فشلًا. لم تُقرأ سجلات إنتاج أو تُشغّل دورة إنتاج في هذه الجولة للتحقق من هذه الأرقام؛ لا تعتبر نتائج الاختبارات المحلية إثبات نشر حي.

## 2026-12-25 — follow-up benchmark and execution integrity (لقطة مراجعة محلية كما كانت وقتها)

Independent GPT-6.2 Sol High review of HF ab9d006 and the local follow-up:
- Egyptian benchmarks have exact canonical identities; the free provider never substitutes EGX30 for EGX100EWI, and manual sync records canonical INDX storage and actual provider.
- All public/backend market readers validate current Cairo expected index session, raw index history coverage, exact latest values, and identity conflicts. Invalid context stays explicitly unavailable/blocked, not a bearish market signal. Foreign branches unchanged.
- Fast EGX scanner uses a separate verified benchmark availability gate for fresh entries only; existing position follow-up, exact observed quotes, dedup and exits are not blocked. Verified bearish oversold rules remain unchanged.
- Medium defensive sector exit is derived only from full valid OHLC, same session as sector snapshot; missing/duplicated indices cannot generate sector exit. Normal stop/target lifecycle remains intact.
- Short swing RSI uses 100 for gain with zero loss, 0 for loss with zero gain, 50 for flat/warmup; thresholds unchanged, no edits to published historical ledger.
- Morning recovery uses daily_morning and intraday-only stages. Retry coverage combines previously verified exchange universe with actually recovered failed symbols; unresolved/terminal symbols remain, and subset-only coverage is never misrepresented as the full exchange.
- ML score update writes/verifies today-only indicator rows with finite valid probabilities, reports actual symbol counts and partial/failure instead of false success. No backdating.
- Production dry_run explicitly returns a non-executing preview before initialization; historical replay belongs in isolated fixtures, not the production daily job.

Verification: root 132 targeted tests passed under network socket block; Sol independently reran 131 before the additional direct morning query assertion. Both final and baseline ran the same 7 broader suites: 41 passed, 12 failed with identical test names/errors (missing dependency yfinance plus outdated short-swing mock/receipt/live-tail expectations). No newly introduced failure in that comparison. No critical blocker reported by Sol. Compile passed. No production job, provider call, schema change, payment/Telegram or deployment. At the time of writing, the following Sunday session was still unverified.

## 2026-12-25 — final sell and exit integrity review (لقطة محلية بتاريخها؛ حالة الكود المنشور موضحة أعلاه)

Independent Sol High review reproduced six actual execution defects and additional close/continuation gaps. All are addressed in consolidated staged files:
- Medium: only exact executed ex-date + documented positive non-unity adjustment factor with trusted provenance can change barriers. A matching gap validates the documented factor, never infers it. Conflicts or incomplete corporate action evidence leave uncertain extreme discontinuities for review; mild ordinary price moves follow normal barriers. Persisted cursor prevents double rebase; historical local normalization never changes shared raw stock_prices. Opening gaps beyond a target execute the reference target before a later low; opening through stop uses the opening, inside-bar dual hit remains stop-first.
- Short: entry-day stop takes precedence over target for actual open-auction entry only, not pre-entry extrema for intraday/limit fills. Exact documented compatible split factors only. Verified small factors apply even below generic gap threshold.
- Fast: runner T1 is not an exit and no longer suppresses a valid stop. Newly observed eligible flat breakeven exits queue one VIP protection notice via the existing claim/receipt ledger. Do not backfill legacy closures or duplicate accepted events. Exact corporate factor matching the observed price basis required.
- Legacy managed positions: only documented ai_scanner/tech_scanner positions with an explicit consistent Egyptian identity; personal/chatbot/manual positions untouched. Exact symbol, market, current executable post-entry verified close plus CAS identity/source/market/status readback are mandatory before reference exit or alert. Gap-aware open and conservative same-day ordering.
- Daily freshness: per-symbol quote evidence binds actual updated_at readback after Cairo close, including critical open-position lane and partial recovery, no certification of a cached midday row on unknown sync failure. Historical verified exits remain eligible while current-day stale bars are excluded. Morning and midday continuation use intraday terminal stage and phase-specific thresholds.
- Corporate-action data currently saved from classified headlines normally lacks documented executed effective date and factor; it must not automatically authorize price-basis correction. The exact-day verified Yahoo split ledger can supply its recorded split ratio where available. No fabricated confirmation and no migration.

Validation: 203 focused integrated pytest tests passed (2 baseline tests requiring yfinance deselected), plus 9 short/fast actual engine regression tests passed with unrelated eager chatbot package isolated and the real intraday volume helper, outbound network blocked. Sol independently reran 75 final checks (66 daily/corporate +9 short/fast), no critical blocker. Broader previous comparison: 41 passed /12 identical baseline failures; scanner guardrails 13 passed /3 identical pre-existing failures; two archive evaluator tests fail baseline on missing yfinance. Runtime compile passed. No production task, payment, message, provider use, Supabase schema or data update, or publishing. The following Sunday session was not part of this 25 December review.

Consolidated runtime scope: 17 Python files relative to HF ab9d006. All prior local index, recovery, RSI and ML-score fixes included. Explicit publication approval required.

### R2 close-refresh evidence and manual entrypoints (2026-12-25)

- Medium BUY publication now requires per-symbol exact EOD readback evidence from the current close operation. A coherent same-date intraday candle, a provider result without fresh readback, a changed timestamp, foreign identity, or mismatched model entry price is not eligible. The candidate set is rechecked after ranking and before publication. New entry audits record `close_verified_at`. A missing proof returns a technical block, not a false zero-signal or market judgement.
- The canonical close runner and its one-time recovery supply the same persisted `verified_quotes` map to medium generation and short monitoring. The short runner also reads the original job's saved evidence during interrupted recovery. Morning/midday continue using their observation-time paths, without treating daily candles as intraday quotes.
- Manual Telegram `/daily` and internal EGX short-refresh preview retrieve only the latest close job's persisted evidence for the expected EGX session, filtering pre-close/future timestamps. Retrieval does not initiate provider calls. Manual preview remains read-only; if evidence is unavailable, Telegram explains the hold and the web route preserves historical results while withholding active signals and marking the snapshot not current.
- New short snapshot policy rejects uncertified pre-upgrade EOD results. Short-bar order cannot use pre-entry intraday highs to arm trailing protection; a verified final close below an intraday entry's stop is handled causally at the next executable session. Corporate-action adjusted replay that cannot reconcile the original published entry remains open for review.

- Partial close: retain the exact verified subset only if existing session coverage passes, never use uncertified current rows. The operation is incomplete while unresolved symbols remain; retry only changes in evidence and do not duplicate deliveries. Pending/retried notifications carry immutable trade snapshots; close-pending cohort reservation enforces the original 15 prospective-entry cap across partial close runs without changing morning/midday. No overwrite of published entry identity. Operator metadata identifies unresolved symbols, public metadata gives the count.


## ملاحظة مزامنة backend — 27 ديسمبر 2026

المزامنة المحلية المرجعية تجمع ملفات backend الاثني عشر ذات اختلاف المحتوى بين main وHF؛ تفاصيل التحقق ومخاطر التشغيل في `docs/sync-main-hf-2026-12-27.md`. لا تغيّر هذه الخطوة ملفات الواجهة، إعدادات Vercel، جداول Supabase، ولا تشغّل مهام السوق أو الإفصاحات. اختبارات الهدف المرفقة موضعية؛ لا يجوز وصف بوابة المشروع الكاملة بأنها ناجحة.
