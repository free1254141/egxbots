# EGX EODHD — تحديث أسبوعي مبكر بعد تصفير الكوتا

**الحالة: منشور HF فقط — cb209bd0e521481beda97ba80a1c3aeb840fa0da، RUNNING و/health HTTP 200، الأربع ملفات مطابقة.** قاعدة HF المنشورة `4a48dce774c668459a50a6407c559aaa1e8c0f72`. تم اعتماد ونشر تغيير الجدولة، دون تعديل schema أو شراء باقة أو تشغيل مهمة إنتاج يدويًا. [توثيق EODHD الرسمي](https://eodhd.com/financial-apis/api-limits) يوضح أن 402 مرتبط باستنفاد كوتا اليوم والرصيد الإضافي، وأن /api/user لا يكلف API call وقائمة بورصة كاملة تكلف 1 call. الرقم الحقيقي للمفتاح المنشور لم يُتحقق منه، لأن مفتاح التشغيل موجود على السيرفر وليس السحابة الحالية؛ لا تُطبع قيمة المفتاح أو بيانات الحساب.

## الجدولة

- الأحد 00:05 UTC (02:05 القاهرة شتاءً، 03:05 صيفًا) قبل المراحل اليومية وبعد تصفير الكوتا بمنتصف الليل GMT. نافذة catch-up محدودة حتى 06:00 UTC فقط. الاثنين نفس النافذة لمحاولة احتياطية إذا لم ينجح الأحد. الحد محاولة واحدة محجوزة لكل UTC date، ومحاولتان كحد أقصى للأسبوع، ونجاح واحد فقط.
- تستعمل `daily_recovery_state` والجدول الخاص الموجود للـcheckpoints بعلامة `egx_inventory_weekly:<Cairo Sunday>`، مع claim CAS قبل أي طلب مزود وحفظ نتيجة موثقة. لا schema جديد. عدم تأكد claim/storage يمنع الصرف، إعادة البداية لا تصرف ثانية في نفس اليوم. بعد نجاح حفظ القائمة وفشل دمج flags، المحاولة التالية تعيد دمجها **بدون طلب EODHD جديد**.
- يقرأ `/api/user` أولًا؛ يستخدم فقط تاريخ استهلاك UTC وعدده والحد والرصيد الإضافي. إذا كان التاريخ سابقًا تعرف الخدمة على lazy reset حسب المزود؛ لا تستخدم رصيد extra تلقائيًا. إن انتهى الحد أو لم تؤكد واجهة الاستخدام الحالة، لا تطلب القائمة.
- جلب `exchange-symbol-list/EGX` واحد عند الحاجة، مع delisted=0، والتحقق الحالي من اكتمال/انكماش القائمة وsnapshot ثم الدمج غير المتلف للأساسيات كما في إصلاح HF السابق. close يقرأ حالة الأسبوع دون أي طلب EODHD أو إعادة job. عمر القائمة المنتهية يبقى منعًا تقنيًا.
- `GET /admin/eodhd-quota` محمي بنظام المصادقة الحالي؛ JSON خاص/لا cache، لا يرد بيانات شخصية أو المفتاح. يستخدم نفس مفتاح runtime دون استهلاك API call.
- الملفات الأربعة: `api/egx_inventory.py`, `api/daily_job_scheduler.py`, `api/daily_bot_run.py`, `api/routers/admin.py`.
- التحقق المحلي: 22 اختبارًا ناجحًا تشمل السابق والجديد، UTC/DST، quota exhausted/unknown، عدم صرف extra، dedupe across processes/restart، إعادة محاولة محدودة، استرداد flags بلا طلب جديد، دمج آمن، paths وauth، close read-only. اختبار حي للحساب بعد نشر معتمد، وأول دورة تلقائية الأحد وفق جدول السيرفر؛ لا تشغّل دورة تداول أو رسائل أثناء smoke.

## ملاحظة بعد النشر
- /admin/eodhd-quota دون مصادقة HTTP 403 (المسار موجود ومحمي)، ومسار egxbots.com/api/admin/eodhd-quota من جلسة السحابة بلا إدارة HTTP 401. لا توجد قراءة فعلية لكوتا الحساب حتى الآن، وسجل الأحد سيحفظ الأرقام المسموح بها.
- audit قراءة الكود: الأسعار اليومية EGX من TradingView، بينما ملف admin_config.json في HF يشير إلى source=eodhd وpriceSource=eodhd وfundSource=tradingview. يوجد EODHD في /price عند اختيار المصدر، fallback تاريخ الأسعار بعد Supabase/TradingView، ومسارات legacy /market/status للـEGX30/100. هذا يثبت وجود مسارات ممكنة لا استهلاكًا فعليًا لكل منها؛ لا تدّعِ أن الكوتا تستهلك فقط في الإدراج.

## Follow-up: EGX inventory-only provider policy (25 Dec, prepared locally)

Owner chose EGX-only: continue using EODHD for stock lists, including existing foreign-market inventories, but no Egyptian stock/index prices, fundamentals, or intraday fallback through EODHD. Foreign markets with explicit identities retain their previous provider selection. Unknown-market requests are not allowed to spend EODHD quota by guessing an exchange.

Audit against HF cb209bd0e521481beda97ba80a1c3aeb840fa0da: 249 Python paths examined (the operational API and jobs). GitHub default-branch code search for EODHD_API_KEY and eodhd.com found no independent Next.js provider request (admin UI text only). This is source evidence, not a measured quota attribution. Legacy manual/admin routes, historical loader, cold/background market-status code, intraday choice, and daily/current recommendation recovery permitted paid EGX requests. The latter is especially important: the prior daily verification could submit up to 80 alternate provider calls after failed TradingView data acquisition.

Prepared changes:
- central market-data policy denies explicit EGX aliases, EGX index data, Egyptian FX and ambiguous ticker-only paid fallbacks; no changes to inventory endpoints or scheduler.
- historical and manual prices: archive/Supabase/TradingView paths remain; no EODHD call after EGX source failures.
- market status cold/warm path uses shared free market-context engine; incomplete data fails closed rather than inventing a regime.
- price endpoint reuses session-aware TradingView snapshot, otherwise dated last recorded close; no claim of live delivery from old stored data.
- EGX intraday, manual index, and fundamentals source selections switch away from EODHD. Explicit non-EGX requests retain their existing paths.
- daily and critical open recommendation verification cannot spend paid quota on unresolved bars. Existing bounded TradingView recovery remains; missing/invalid/stale bars block certification. No fabricated fills, no relaxation of signal gates.
- legacy scanner routes can use EGX stored data without EODHD API credentials.
- The approved early weekly inventory deployment remains unmodified, and manual foreign-market inventory paths remain intact.

Verification: 75 offline tests passed including focused policy/routing/zero-paid-call fixtures, daily price verification, open-trade lane, market context and weekly inventory. The unmodified HF copy of two legacy inventory fixtures failed against baseline because their mock rejected the production country filter; reused the previously corrected fixture, with the weekly suite. Compile passed. A full server boot and live paid/production ingestion were not exercised; no real provider quota consumed, no customer messages or Supabase changes. This follow-up is **not published**. Fresh user approval required for HF upload.

Existing shared API key's total daily quota can still be used by authorized other-market operations, so the policy does not imply that all key consumption is inventory-only or that actual quota is now sufficient. Confirm next Sunday using the existing quota checkpoint.

### Approved HF-only rollout (25 Dec, 08:58 Cairo)
User approved this change only. HF commit ab9d0061047d5aaee70e1deb8c17290fd713f5e5: all 10 published blobs match the tested manifest. Space RUNNING, /health HTTP 200. After RUNNING, /price?ticker=COMI.EGX returned HTTP 200, 127.75, source supabase, asOf 2026-12-24, last_recorded_close. Before new process was active a legacy probe during startup returned EODHD price unavailable (404); its quota usage was not verified. No GitHub main or Vercel publication, no schema change or manual ingestion/recommendation job. Sunday existing follow-up updated.

## Independent Sol High review and benchmark correction (25 Dec 09:44 Cairo request)

Review found exact deployed HF ab9d006 RUNNING /health 200; the previous archive/DB snapshot for 24 Dec had 300 shared index sessions, no identical closes (EGX30 50,760.8 vs EGX100 22,305.2). Source defect: TradingView EGX100EWI failure could substitute Yahoo CASE30 under EGX100 and overwrite history; this was reproduced offline, not observed in current persisted snapshot. Manual sync requested EGX100 instead of EGX100EWI and could save bare EGX30 under US. Latest prior-session coverage 181/250 morning, 225/250 midday, 238/250 close; medium and short zero qualifying new signals, fast scanned 227 and dispatched zero. These were pre-release evidence. Sunday is first post-release session; inventory remains stale from October pending weekly refresh.

Local corrective patch:
- shared benchmark mapping exact TradingView EGX30 / EGX100EWI and canonical database EGX30.INDX / EGX100.INDX. Conflicting market identity rejected.
- no Yahoo proxy-to-EGX30 when EGX100 unavailable; retain only validated date-bound stored EGX100 or report unavailable. Accept no fabricated rows, invalid/future OHLC, or repeated duplicated series. Stale/incomplete market context pauses new medium BUYs and is not described as a genuine downtrend or a defensive exit signal.
- manual /sync-index reports effective provider and canonical target; valid selected EGX date span; other-market paths unchanged.
- /market/status validates expected Cairo market session and full benchmark context, including weekend/pre-open last session; returns stale/incomplete unavailable when appropriate rather than certifying a recent but wrong session.
- daily cache refresh reports false if benchmark data stale/invalid/duplicate or durable index/cache write failed. Repeated identical index series is withheld from cache and stock_prices upserts. Existing targeted price recovery remains intact; no additional EODHD requests, no changes to strategy thresholds or database schema.
- Initial 104 offline tests (29 new + previous 75) passed. Test fixtures model exact provider calls and full daily cache refresh, including write failures. Independent Sol High follow-up requested to review all three systems, full daily runner and the scheduler/recovery. No release yet.

### Second Sol High review and broader daily/three-system fixes

After initial 104 tests, Sol independently reproduced missing benchmark evidence allowing fast oversold publication, identical close-only benchmark histories triggering defensive medium exit, legacy market-cache reader bypass, monotonic-rise RSI=50, morning recovery querying close job type, partial recovery reporting subset coverage, false success on failed model/DB score writes, and unsafe dry_run. The final local batch fixes these paths: see daily-operation-current.md. Sol independently reran 131 targeted tests (all passed); root reran 132 including direct morning query mapping. Broader 7-suite baseline comparison: 41 passed, 12 failed identically on both versions, no newly introduced failure (missing yfinance and outdated mock/receipt/verified-tail contracts). No live market simulation with paid providers; no deployment or changes to existing production DB. First Sunday session remains required for live proof.


## ملحق توثيقي — 26 ديسمبر 2026
نتائج هذه المراجعة تظل مؤرخة بتاريخها. جدولة تحديث قائمة EGX الأسبوعية نُشرت لاحقًا على HF في `cb209bd`، مع حراسة النطاق/الكوتا `ab9d006`؛ لا يثبت ذلك نجاح طلب جلب جديد بعد إعادة ضبط الحصة، ويلزم فحص سجل التشغيل الفعلي. نسخة التوثيق هنا محلية وغير منشورة.
