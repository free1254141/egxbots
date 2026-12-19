# تجربة محلية لمسار إفصاحات DeepSeek

> **المعمارية الكاملة للنظام الجديد (محدّثة 19 ديسمبر 2026):** راجع `docs/EGX-GROUNDED-DISCLOSURES-ARCHITECTURE.md`. هذا المستند يحتفظ بتفاصيل الاختبار المحلي والتحقق التاريخية.

التفعيل الافتراضي مغلق. لا ينشر الاختبار أي رسالة ولا يغيّر Supabase. صفحة الإفصاحات تظل بكارت واحد لكل سهم، ومعه الإفصاحات المستقلة.

## تجربة SWDY من الملف الرسمي

من جذر المشروع على ويندوز (باستخدام PowerShell):

```powershell
.\venv\Scripts\python.exe -m scripts.disclosures.grounded_sources tests/fixtures/egx_grounded_swdy_manifest.json --output "$env:TEMP\egx-grounded-swdy-preview.json"
.\venv\Scripts\python.exe -m pytest -q -p no:cacheprovider tests/test_grounded_disclosure_agent.py tests/test_daily_report_dispatch.py api/tests/test_grounded_disclosure_chat.py api/tests/test_grounded_disclosure_archive.py
```

الأمر الأول يقرأ PDF عامًا من ADX ويرسل النص إلى DeepSeek باستخدام إعدادات البيئة الموجودة، ولا يطلب مفتاحًا أو يطبعه. يشغّل DeepSeek أدوات بحث وقراءة واطلاع محدود واقتراح، ثم يتحقق مرور ثانٍ من أن الحقول تترتب على المستند. النصوص الممسوحة تحتاج `pdftoppm` و`tesseract` وحزمتي العربية والإنجليزية؛ غيابها أو غياب المستند أو فشل التحقق يعني مراجعة، لا Regex fallback في المسار الجديد. المعاينة اليدوية تقبل 25 مدخلًا كحد أقصى؛ الافتراضي محاولة معالجة 20 مستندًا في الدفعة، وقد توقفها ميزانية الوقت أو الطلبات أو التوكنات قبل ذلك. الملف متعدد الأحداث الذي لا يمكن تمثيله دون فقد بيانات يتحول إلى مراجعة بدل أن يُختزل في سجل واحد.

للتحقق من رابط أو سطر منشور، استخدم الاقتباس ورقم الصفحة في `metadata.grounded_disclosure.facts`. تاريخ النشر منفصل عن تاريخ العملية؛ لا ننقل تاريخ النشر إلى خانة التنفيذ لو لم يذكر المستند تاريخ تنفيذ مستقل. لا نستخدم سعر السوق الحالي بديلًا لسعر التنفيذ.

## معاينة تكامل المزامنة والبوت

- `EGX_GROUNDED_DISCLOSURES_MODE=shadow` مع `EGX_GROUNDED_DISCLOSURE_MANIFEST` لمسار الـJSON و`EGX_GROUNDED_DISCLOSURE_PREVIEW` لمخرج المعاينة يشغل مسار المصدر فقط، بدون حفظ أو نشر. الوضع العادي `off` لا يتغير بمجرد وجود الكود.
- `EGX_GROUNDED_DISCLOSURES_CHAT=verified` يختبر استرجاع الإفصاحات المصرية المتحققة فقط من البوت. لا تشغّله في الإنتاج قبل اكتمال البيانات والتحقق؛ السجل غير الموثق لا يظهر بدل نتيجة رسمية.
- تفعيل `EGX_GROUNDED_DISCLOSURES_REPORT=verified` يختبر استبعاد السجلات القديمة غير المتحققة من توافق الأدوات. عند غياب الخيار يبقى سلوك التقرير القديم للسجلات القديمة. البيع المتحقق سياق لا توافق إيجابي؛ ولا يكسب الشراء المتحقق نقطة إيجابية إلا إذا كان منفذًا وله إشارة إيجابية مستقلة وصريحة. لا يوجد إرسال أو تعديل لرسالة منشورة في اختبار المعاينة.
- مراجعة الأرشيف في `scripts/disclosures/audit_grounded_archive.py` للفروق دون كتابة. ترحيل SQL يتطلب اختبارًا وموافقة منفصلة قبل تطبيقه على أي بيئة فعلية. سجل النسخ والرجوع منفصل عن مصدر الصفحة الأصلي؛ المستندات الكاملة تحفظ في تخزين مقيد الخدمة على مستوى قاعدة البيانات.

## الوضع المباشر اليومي (2026-12-18)

- `EGX_GROUNDED_DISCLOSURES_MODE=live` (الافتراضي الآن في `jobs/daily_disclosures_sync.py`): يكتشف إعلانات EGX الرسمية، يقرأ PDF الرسمي، يحلل عبر الوكيل والتحقق، ثم ينشر الصفوف المتحققة فقط. لم يعد مسار RSS القديم (Google News) يُستدعى في الوظيفة اليومية، وحُذفت كل صفوف الأرشيف القديم (230 صفاً) من `egx_disclosures` بعد نسخة احتياطية في `Documents/EGXBOTS-egx_disclosures-legacy-backup-2026-12-18.json`.
- النشر يستخدم `apply_egx_disclosure_revision` إن كان ترحيل SQL مثبتاً، وإلا يسقط إلى إدخال مباشر عبر service_role بنفس المعرّفات الحتمية (`grounded_identifiers`) حتى لا يتكرر الصف عند إعادة المحاولة. فشل تحميل PDF رسمي لا يستهلك أي نداء مدفوع ويُعيد العنصر لقائمة الانتظار (`source_unavailable`) لإعادة فحصه في يوم لاحق.
- `EGX_GROUNDED_DISCLOSURES_CHAT=verified` و`EGX_GROUNDED_DISCLOSURES_REPORT=verified` مفعّلان على مساحة HF؛ يعرضان فقط الصفوف الموثقة بمصدر رسمي. الصفوف الموثقة الجديدة كلها `sentiment: neutral`، لذا تظهر للسياق ولا تضيف نقطة إيجابية تلقائياً.
- قفل اليوم الواحد في `run_grounded_live` يستخدم `EGX_GROUNDED_DISCLOSURE_STATE_DB` إن ضُبط، وإلا `/data/egx_grounded_disclosures.sqlite` عند توفره، وإلا ملفاً بجوار مجلد التشغيل. في حالة تعذر تحميل مرفقات EGX (HTTP 500 من `beta.egx.com.eg/api/news-attachments` أو استجابة HTML من `www.egx.com.eg/downloads/Bulletins`) ستظهر حالة `live_official_feed_unavailable` أو `source_unavailable` دون نشر أي شيء، وتُعاد المحاولة تلقائياً في اليوم التالي.
- مسار `/api/disclosures/pdf/{id}` لا يستبدل تنبيهاً عاماً للجلسة: الصف الموثق يحوّل (302) إلى مصدره الرسمي المتحقق، وأي صف بلا PDF خاص به يرجع 404.
- **مصدر مرآة معتمد (2026-12-18):** عند فشل تحميل المرفق الرسمي (`beta.egx.com.eg/api/news-attachments` أو `www.egx.com.eg/downloads/Bulletins`) يحاول `run_grounded_live` قراءة **نفس الإعلان** من أرشيف `foudalens.com` عبر `read_official_or_mirror` (للإعلانات أحادية المرفق والرمز فقط): يبحث في صفحة الشركة عن ملف بنفس تاريخ النشر ورقم الإعلان EGX (`/disclosures/{SYMBOL}.CA/{category}/{date}_{announcement_code}_{index}.pdf`)، ويحمل الـPDF كاملاً ثم يمرره لنفس `document_from_pdf` ووكيل التحليل والتحقق. يبقى `source_url` هو رابط EGX الرسمي، وتُسجل `mirror_url` و`mirror_source="foudalens.com"` و`fetched_via="mirror"` في `metadata.grounded_disclosure` وفي `p_source`. الملاحظات: أرشيف المرآة يتأخر عادةً نحو يوم عن نشر EGX، وبعض ملفاته ممسوحة (تحتاج OCR). اختبار حقيقي ناجح: TAQA إعلان 299525 (16 ديسمبر 2026) → `verified` في 5 نداءات.
- **OCR على HF (2026-12-18):** أُضيفت حزم `poppler-utils` و`tesseract-ocr` و`tesseract-ocr-ara` و`tesseract-ocr-eng` في طبقة `RUN` مستقلة بعد طبقات pip في `Dockerfile` (لإعادة استخدام طبقة الاعتماد المخزنة وتجنب فشل `tvdatafeed` من GitHub). مساحة HF أُعيد بناؤها بالصورة الجديدة، والفحص الإداري `GET /api/admin/grounded-ocr-selftest` (بترويسة `x-admin-key`) أكد وجود الأدوات واللغات `ara/eng` ونجاح تحويل PDF صوري إلى نص (`method=ocr`).
- **إعادة استخراج PHGC (المراجعة 5):** بعد تحسين تعليمات الوكيل لاستخراج `transaction_status` و`quantity` من نماذج «بعد التنفيذ» (بما فيها تجميع الأرقام المعكوسة في PDF العربي)، أُعيد استخراج إعلان 299366 ونُشرت المراجعة 5: شراء المساهم **إيهاب شكري رياض داود** (كود 2363781) عدد **70,734,606 سهم** بمتوسط **0.0805 ج.م** وقيمة **5,696,219 ج.م**، الحصة **9.97% ← 10.26%**، `transaction_status=executed`، `unit=shares`. أصبح PHGC أول سهم موثق يدخل قسم «مقارنة تكلفة الداخلي بسعر السوق».
- **تنقية قسم تكلفة الداخلي (2026-12-18):** `disclosures-analytics.ts` أصبح يحسب قسم «مقارنة تكلفة الداخلي بسعر السوق» وميزان تدفق السيولة فقط من الصفوف التي لها `metadata.execution_price` مسجل في الإفصاح (غير المعتمد على سعر السوق الحالي). الصفوف القديمة الـ35 بلا سعر تنفيذ لم تعد تظهر بخصم 0.0% زائف؛ القسم يعرض حاليًا **PHGC فقط** (تكلفة 0.0805 مقابل سعر 0.078، خصم -3.1%). كما تُعرض الأسعار تحت 1 جنيه بدقة 4 منازل عشرية لتمييز 0.0805 من 0.078.

لا تُحدّث السجلات الصحفية بكمية منفّذة لمجرد وجودها في العنوان. عند التصحيح نربط الخبر بالحدث الرسمي ولا نمسح الأحداث الأخرى من كارت السهم أو نحسب الخبر والحدث مرتين.


## الاكتشاف التلقائي في وضع المعاينة

- لا يحتاج وضع shadow إلى manifest إذا ضُبط EGX_GROUNDED_DISCLOSURE_STATE_DB كمسار SQLite مطلق داخل مجلد دائم. يجلب المسار صفحات البحث في مركز أخبار EGX للفئات المطلوبة داخل نافذة زمنية محدودة. لا يرجع إلى نتائج الصفحة الرئيسية عند فشل البحث، ولا يعني إكمال النافذة تغطية أرشيف البورصة كله. صفحة البورصة الرسمية وملفاتها هي المصدر؛ تغيّر تركيب الصفحة أو تعذر الملف يعني التوقف أو المراجعة، لا اللجوء لعنوان خبر صحفي.
- خزّن الملف في مساحة دائمة على نفس عامل HF، ولا تستخدم هذا القفل بين نسخ خدمة لا تتشارك الملف نفسه. حجز SQLite يسمح بتشغيل معاينة تلقائي واحد لكل يوم بالقاهرة ضمن نفس المسار، حتى بعد إعادة تشغيل العامل. المعاينة اليدوية من ملف منفصل ليست ضمن هذا الحجز. الطلب غير المعروف لا يُعاد تلقائيًا. انقطاع التحميل قبل أي طلب مدفوع يمكن إعادة فحصه اليوم التالي.
- لكل إعلان معرف مستقل من EGX. مثال: CIEB في 17 ديسمبر، 299650 مسؤول علاقات المستثمرين و299649 الإطار التنظيمي، ومعرف الملف منفصل. يبقيهما الموقع داخل كارت واحد دون دمجهما. الإعلانات ذات المرفقات المختلفة تُحال للمراجعة، ولا يختار العامل أول ملف منها على أنه الخبر الكامل.
- اختبار الاكتشاف بلا أي نداء DeepSeek: python -m scripts.disclosures.egx_official_feed --output preview.json

## Local verification: 2026-12-18

- Discovery now reads the public EGX News Center's paginated Disclosures search (up to 16 pages, no partial homepage fallback). In the Dec 11–18 test, all 6 pages returned 258 upstream results, of which 143 matched the tracked EGX equity format. This is a bounded category/window snapshot, not full exchange coverage. Of 143, 88 had a single PDF, 9 had multiple PDFs and were held for review, and 46 had no PDF. This measures candidates, not verified transactions or billed documents.
- The PDF downloader may try the same filename on the paired official EGX host within the existing 26-second per-document download budget. It does not substitute a different attachment or follow redirects. The CIEB beta file route returned HTTP 500 and reported missing server-side attachment storage configuration; no CIEB evidence was published or sent to DeepSeek.
- A genuine scanned Arabic EGX page was decoded in an isolated test environment with Poppler and Arabic/English Tesseract. No tools were installed on the Windows host. The synthetic image-only regression runs on hosts with both tools and both language packs; otherwise it reports an explicit skip. Both packs are mandatory for OCR; the Dockerfile includes the tools and language packs (as a separate layer after the cached pip layer). Review noisy quotations manually. The Docker image is now deployed on the HF Space `weeasdwee/AI_BOT` (commit `6857143b`) and the admin OCR selftest passed there (Poppler + Tesseract with `ara`, `eng`, `osd`).
- Reproduce the offline ORAS case for EGX announcement 298276 with the exact issuer PDF at https://orascom.com/wp-content/uploads/Aqaba-Amman-Water-Desalination-Project.pdf. The fixture pins its SHA-256, uses reviewed citations in place of paid calls, and produces the same data for the rendered UI and Telegram markup. This is not a live DeepSeek test, and it does not approve issuer domains in runtime fetching.
 
```powershell
$env:PYTHONPATH = (Get-Location).Path
$env:EGX_ORAS_REPLAY_JSON = Join-Path $env:TEMP 'EGX-ORAS-298276-replay.json'
.\venv\Scripts\python.exe tests/replay_oras_official_filing.py path-to-reviewed-issuer.pdf $env:EGX_ORAS_REPLAY_JSON
.\venv\Scripts\python.exe -m pytest -q -p no:cacheprovider tests/test_grounded_disclosure_agent.py tests/test_grounded_pdf_mirrors.py tests/test_grounded_ocr.py tests/test_egx_official_discovery.py tests/test_daily_report_dispatch.py api/tests/test_grounded_disclosure_chat.py api/tests/test_grounded_disclosure_archive.py
Push-Location web
node .\node_modules\jest\bin\jest.js --config jest.offline.config.js --runInBand src/lib/__tests__/grounded-disclosure-card.test.tsx
Pop-Location
```

### Follow-up review safeguards

- Aggregate verifier input above 48,000 characters is held before any provider call. Missing credentials, unusable provider replies (including truncated or invalid JSON responses), timeouts and HTTP errors stop the current paid batch. A related-record lookup failure defers only the affected filing without paying or assuming there is no prior disclosure; known unstarted records can be picked up on a subsequent Cairo day.
- EGX timestamps without an offset are interpreted as Cairo wall time to match the official detail page; explicit time zones are converted to Cairo before choosing a publication date.
- Validation of the project in this checkout is local. A successful ORAS replay uses reviewed facts, not the paid provider, and could not prove the exchange attachment route. Installing code or schema on an external service, replaying live inference or sending reports is not part of this test.


## ربط طلب العملية بنتيجته (محلي، دون نشر)

- ترجع أداة الإفصاحات المرتبطة السياق المختصر للسهم نفسه: الطرف والاتجاه والكمية والوحدة وحالة العملية والمعرّف، من سجلات متحققة. لا تستخدم الإفصاح السابق لإثبات رقم في المستند الحالي.
- الربط للتنفيذ الكامل أو إلغاء طلب/خطة، بعد تطابق الطرف والاتجاه والكمية ووجود مرجع الإعلان السابق أو تاريخه في اقتباس من المستند الحالي وموافقة المراجع. التنفيذ الجزئي أو الملتبس للمراجعة.
- يبقى لكل إعلان مستنده. الطلب لا يدخل في عدد الأسهم المنفذة، وتظهر إحالة إلى مستند الطلب ومستند النتيجة في بيانات الشات المتحققة. التحقق المحلي لا ينشر ولا يغير قاعدة بيانات الإنتاج.
