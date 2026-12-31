# معمارية نظام الإفصاحات الجديد (Grounded EGX Disclosures)

> **المرجع الكامل** — المعمارية الأساسية: 19 ديسمبر 2026؛ تحديث مسار تشغيل متعدد المراحل: 31 ديسمبر 2026 (مرشح مختبر محليًا، وليس إثبات نشر حي).
> يغطي هذا المستند معمارية مسار الإفصاحات الرسمي الجديد: الاكتشاف، قراءة المستندات والمرآة وOCR، وكيل الاستخراج والتحقق، النشر والمراجعات، المهمة اليومية، قاعدة البيانات، الشات بوت، التقارير اليومية، الموقع، النشر على HF/Vercel، التشغيل والاختبارات والقيود المعروفة.
>
> مستندات مرتبطة:
> - `docs/grounded-egx-disclosures-local.md` — تفاصيل الاختبار المحلي والتحقق.
> - `docs/egx-grounded-disclosure-archive.md` — مراجعة الأرشيف القديم وترحيل المراجعات.
> - `AGENTS.md` — قواعد الإيجنت، ومنها مراجعة آخر تحديثات الإفصاحات عند مراجعة الشات.

---

## 1) الهدف والتصميم العام

النظام القديم كان يعتمد على عناوين RSS/Google News ويستنتج النوع والاتجاه والكميات من العناوين، ثم يخزن صفوفاً بلا مستند مصدر. النظام الجديد يستبدل ذلك بمسار **مُوثَّق بالمستند الرسمي (Grounded)**:

1. **الاكتشاف**: يقرأ إعلانات EGX من مركز أخبار البورصة الرسمي (بحث الإفصاحات المُصفَّح).
2. **المصدر**: يحمّل مرفق PDF الرسمي؛ وإذا فشل الرابط الرسمي يحمّل **نفس الإعلان** من مرآة `foudalens.com` المعتمدة (مع تسجيل المرآة في البيانات الوصفية).
3. **القراءة**: يستخرج نص PDF (نصي + Layout)، ويستخدم Poppler + Tesseract (عربي/إنجليزي) للصفحات الممسوحة.
4. **الاستخراج**: وكيل DeepSeek بأدوات بحث/قراءة/اقتراح — **بلا أي كتابة مباشرة على قاعدة البيانات** — ثم تحقق ثانٍ مستقل.
5. **التحقق الحتمي**: كل حقيقة يجب أن تحمل اقتباساً حرفياً من صفحة المستند ورقم الصفحة، والكميات يجب أن تظهر نصياً في الاقتباس.
6. **النشر**: عبر RPC ذري بمراجعات append-only (`apply_egx_disclosure_revision`) مع قفل تفاؤلي وإمكانية Rollback، أو إدخال مباشر حتمي فقط عند غياب الدالة.
7. **الاستهلاك**: صفحة `/disclosures`، الشات بوت، والتقارير اليومية (VIP/مجاني) — مع بوابات `verified` للشات والتقارير.

**مبادئ ثابتة:**
- لا Regex fallback ولا استنتاج من عنوان صحفي في المسار الجديد.
- لا استخدام لسعر السوق الحالي كبديل عن تكلفة/سعر تنفيذ الداخلي في الحسابات الموثقة.
- الصفوف غير المتحققة/القديمة تظهر كسياق فقط ولا تُحتسب كإفصاح رسمي موثق.
- بوابة `EGX_GROUNDED_DISCLOSURES_CHAT=verified` و`EGX_GROUNDED_DISCLOSURES_REPORT=verified` مفعّلتان في الإنتاج على HF.

---

## 2) خريطة المكونات

| الطبقة | الملف / المكوّن | المسؤولية |
|---|---|---|
| الاكتشاف | `scripts/disclosures/egx_official_feed.py` | قراءة بحث إفصاحات EGX الرسمي، استخراج المرفقات، SQLite ledger للطابور اليومي |
| قراءة المستندات | `scripts/disclosures/grounded_sources.py` | تحميل PDF الرسمي، المرآة، OCR، حدود الحجم/الصفحات/الوقت، الميزانية، وكيل DeepSeek، النشر |
| الاستخراج والتحقق | `scripts/disclosures/grounded_agent.py` | تعليمات الوكيل، الأدوات، الحقول، التحقق الحتمي، تمرير التحقق الثاني |
| المهمة اليومية | `jobs/daily_disclosures_sync.py` + `api/daily_bot_run.py` | تشغيل المسار live/shadow داخل مرحلة إغلاق الجلسة |
| قاعدة البيانات | `supabase/migrations/20261218173348_egx_grounded_disclosure_revisions.sql` | جدول المصادر والمراجعات + RPC النشر والـRollback + الصلاحيات |
| مراجعة الأرشيف | `scripts/disclosures/audit_grounded_archive.py` | مقارنة الأرشيف القديم بمقترحات موثقة (قراءة فقط) |
| API الإفصاحات | `api/routers/offload_public.py`, `api/routers/offload.py` | قائمة الإفصاحات، بيانات صفحة `/disclosures`، بروكسي PDF محمي من SSRF، صورة SVG |
| الشات بوت | `api/agentic_chat/tools_execution.py`, `analysis_cache.py`, `prompts.py` | أدوات `get_disclosures` و`get_news` وبوابة `verified` وعزل الكاش |
| التقارير اليومية | `api/daily_report_dispatch.py`, `jobs/send_vip_telegram_daily_report.py` | تقرير VIP والمجاني بعد الإغلاق، التنسيق RTL والبلوكات |
| الويب | `web/src/app/disclosures/*`, `web/src/lib/disclosures-analytics.ts`, `web/src/components/disclosures/InsiderCharts.tsx` | صفحة الإفصاحات، التحليلات، قسم تكلفة الداخلي، بطاقات الإفصاح |
| مسارات PDF/الصور (ويب) | `web/src/app/api/disclosures/pdf/[id]/route.ts`, `image/[id]/route.ts` | تحويل الصف الموثق للمصدر الرسمي، منع الاستبدال بملف جلسة عام |
| البنية التحتية | `Dockerfile`, `scripts/sync_to_hf_space.py` | طبقة OCR على HF، قائمة مزامنة ملفات الباك إند |
| الاختبارات | `tests/*`, `api/tests/*`, `web/src/lib/__tests__/*`, `tests/sql/*` | اختبارات الوحدات والتكامل والعقود |

---

## 3) مخطط التدفق الكامل

```text
┌─────────────────────────────────────────────────────────────┐
│  التشغيل اليومي بعد الجلسة (HF Space — Cairo day)           │
│  api/daily_bot_run.py → step: egx_disclosures               │
│  jobs/daily_disclosures_sync.run_incremental_sync()         │
│  EGX_GROUNDED_DISCLOSURES_MODE = live (default)             │
└───────────────────────────┬─────────────────────────────────┘
                            ▼
┌─────────────────────────────────────────────────────────────┐
│ 1) الاكتشاف — egx_official_feed.discover(days=7)            │
│    POST beta.egx.com.eg/api/bff/egx/news-search             │
│    صفحات 50 صفاً، حتى 16 صفحة، مهلة 65 ثانية                │
│    → ann. code + ISIN + ticker .CA واحد + مرفق PDF          │
└───────────────────────────┬─────────────────────────────────┘
                            ▼
┌─────────────────────────────────────────────────────────────┐
│ 2) طابور SQLite (run_discovery_shadow)                      │
│    حتى 3 مراحل يوميًا، 20 مرشحًا لكل مرحلة                  │
│    حالات: queued / source_unavailable / reserved / ...      │
└───────────────────────────┬─────────────────────────────────┘
                            ▼
┌─────────────────────────────────────────────────────────────┐
│ 3) preview_manifest (حتى 20 مستنداً — سقف 25)               │
│    لكل إعلان:                                               │
│    read_official_or_mirror()                                │
│      ├─ read_official_document: PDF رسمي (EGX)              │
│      └─ عند الفشل: read_mirror_document (foudalens.com)     │
│    document_from_pdf: نص pypdf + layout                     │
│      └─ صفحات ناقصة (<25 حرفاً): OCR (pdftoppm+tesseract)   │
│    analyze_document: وكيل DeepSeek + تحقق ثانٍ              │
│    staged_row(): تحويل للصف + metadata.grounded_disclosure  │
└───────────────────────────┬─────────────────────────────────┘
                            ▼
┌─────────────────────────────────────────────────────────────┐
│ 4) النشر — _publish_verified                                │
│    row_id = uuid5(ns, "row:"+announcement_id)               │
│    op_id  = uuid5(ns, "apply:"+announcement_id+":"+hash)    │
│    RPC apply_egx_disclosure_revision (أو direct insert)     │
│    → egx_disclosures + revisions + source_documents         │
└───────────────────────────┬─────────────────────────────────┘
                            ▼
┌─────────────────────────────────────────────────────────────┐
│ 5) الاستهلاك                                               │
│    • HF API: /api/public/disclosures-page-data              │
│    • Vercel /disclosures (ISR) + disclosures-analytics      │
│    • الشات: get_disclosures / get_news (verified only)      │
│    • التقارير اليومية VIP/مجاني (verified gate)            │
└─────────────────────────────────────────────────────────────┘
```

---

## 4) الاكتشاف والطابور اليومي (`egx_official_feed.py`)

### 4.1 مصدر الاكتشاف
- Endpoint: `https://beta.egx.com.eg/api/bff/egx/news-search` (POST JSON).
- أقسام البحث: `_DISCLOSURE_SECTIONS = (3, 4, 5, 6, 7, 8, 16)`.
- `_PAGE_SIZE = 50`، `_MAX_SEARCH_PAGES = 16`، `_SEARCH_DEADLINE_SECONDS = 65`، `_MAX_PAGE_BYTES = 1,500,000`.
- النافذة الزمنية: `days` من 1 إلى 14 (الافتراضي 7) بتوقيت القاهرة.
- التحقق الصارم من الـpagination: تطابق `pageNumber` و`totalCount` و`totalPages` و`pageSize` وعدد الصفوف، ومنع تكرار/تعارض الأكواد، وعدم تغيّر الإجماليات أثناء التقليب.
- لا يوجد fallback إلى الصفحة الرئيسية أو مصادر صحفية عند فشل البحث.

### 4.2 تحويل الصف إلى إعلان
`_parse_rows` يشترط:
- `code` عدد صحيح موجب، و`isin` مطابق `^EGS[A-Z0-9]{9}$`.
- `dateStamp` صالح؛ التواريخ بلا منطقة زمنية تُفسَّر كتوقيت القاهرة (مطابقة لصفحة EGX).
- عنوان غير فارغ، و**رمز تداول واحد فقط** بصيغة `XXX.CA` في العنوان/المحتوى.
- استخراج المرفقات من روابط المحتوى أو `attachments` (بشرط `webFlag == "Y"`)، مع regex لاسم الملف `/downloads/Bulletins/{id}_{idx}.pdf`.
- الناتج لكل إعلان:
  - `announcement_id = "egx:{code}"`, `announcement_url = https://beta.egx.com.eg/ar/news/{code}`
  - `source_url = https://beta.egx.com.eg/api/news-attachments/{file}` (أول مرفق)
  - `attachments[:8]`
  - `source_mirrors` = نفس اسم الملف على `https://www.egx.com.eg/downloads/Bulletins/{file}`
  - `title` (حتى 400 حرف)، `published_date` (ISO)، `allowed_symbols`، `isin`.

### 4.3 الـLedger (SQLite)
- ملف الحالة عبر `EGX_GROUNDED_DISCLOSURE_STATE_DB` (مسار مطلق داخل مجلد دائم)، وإلا `_live_state_path()` بالترتيب:
  1. `EGX_GROUNDED_DISCLOSURE_STATE_DB`
  2. `/data/egx_grounded_disclosures.sqlite` (إن كان المجلد قابلاً للكتابة)
  3. مجلد التشغيل الحالي
  4. مجلد المستخدم الرئيسي
  5. مجلد الملفات المؤقتة
- الجداول:
  - `disclosure_shadow_days(cairo_day PRIMARY KEY)` — قفل تشغيل واحد لكل يوم بالقاهرة.
  - `disclosure_shadow_items(announcement_id PK, payload, state, attempt_day, outcome)`.
- الحالات: `queued`, `no_attachment`, `multiple_attachments`, `source_unavailable`, `reserved`, `verified`, `needs_review`, `published` (عبر `_ledger_state`).
- في وضع shadow تبقى قاعدة تشغيل مدفوع واحد لكل يوم كما هي. في وضع live: حتى **3 مراحل في يوم القاهرة**، بفاصل 30 دقيقة على الأقل، و20 مرشحًا لكل مرحلة؛ فشل القراءة يرجع إلى source_unavailable لإعادة محاولة محدودة في مرحلة لاحقة في نفس اليوم أيضًا. يحتفظ الطابور بعشر خانات للأقدم وعشر للأحدث، منها خانة واحدة لملف حديث تعذرت قراءته في مرحلة سابقة. يعاد العمل الذي لم ينفذ عليه استدعاء مدفوع إلى queued، أما الطلب المحجوز مجهول النتيجة فلا يعاد دفعه تلقائيًا.
- الإعلانات ذات المرفقات المتعددة تُحفظ `multiple_attachments` ولا يختار النظام مرفقاً واحداً كأنه الإعلان الكامل.

### 4.3.1 ميزانية live المستدامة وحماية التكرار (31 ديسمبر)

- يستخدم مسار live سجلات CAS في `short_swing_checkpoints`، دون تغيير مخطط Supabase. سجل مرحلة المصدر يقيد إجمالي مراحل القراءة عبر إعادة التشغيل والعمال المختلفين؛ سجل ميزانية يوم القاهرة يحتفظ بإجمالي الاستدعاءات المدفوعة والحجوزات المتبقية مجهولة الاستهلاك. السقوف الافتراضية نفسها (80 طلبًا و360,000 توكن، و360 ثانية لكل مرحلة)، ويطبق السقف الأقل عند تغيير الإعدادات خلال اليوم دون رفع السقف المثبت. حجز اليوم القديم الذي لا يحمل استهلاكًا مؤكدًا يبقى مغلقًا حتى اليوم التالي.
- قبل كل طلب مدفوع يُحجز التقدير المحافظ ويُسوّى فقط بعد وصول قياسات مؤكدة من المزود. الاستدعاء المجهول أو بلا قياسات يحتفظ بالحجز. لا تُرفع الميزانية على أساس عدم وجود سجل محلي.
- يحدد ادعاء المصدر باستخدام هوية الإعلان وبصمة نص المستند الموثق. تحفظ النتيجة المتحققة قبل النشر وتُعاد فقط بعد قراءة الملف ومطابقة هوية المصدر والأدلة؛ لا يعاد دفع تحليل مصدر مطابق عند تعطل النشر أو فقد SQLite. التحليل المدفوع غير المكتمل أو نتيجة الاتصال المجهولة يظل للمراجعة. رفض 429 مؤكد أو فشل فتح اتصال في أول طلب فقط يسمح بمحاولة واحدة في تاريخ القاهرة التالي مع إبقاء الحجز المحافظ، لا في نفس المرحلة.
- عند حظر 401/403/429 لا يعاد الطلب لنفس المضيف في المرحلة نفسها. المرآة المستقلة المعتمدة تستخدم فقط رابط PDF مطابقًا فعليًا في فهرس الشركة، ولا يُفترض تطابق رقم الخبر القديم مع رقم إعلان Beta.
- يضيف التقرير `daily_usage` (آخر عدادات يومية مؤكدة)، و`live_source_passes_today`، وأسباب التأجيل والمراجعة. لا يُستنتج نجاح النشر من اكتشاف العنوان أو غياب الاستثناء.

### 4.4 CLI
```bash
python -m scripts.disclosures.egx_official_feed --output preview.json --days 7
```
يكتشف بلا أي استدعاء DeepSeek ويطبع عدد الإعلانات وعدد ما لديه مرفق.

---

## 5) قراءة المستندات: الرسمي، المرآة، OCR، والميزانية

### 5.1 الروابط الرسمية المقبولة (`official_url`)
- يجب أن يكون الرابط `https` على أحد النطاقات: `egx.com.eg`, `www.egx.com.eg`, `beta.egx.com.eg` (وينتهي `.pdf`)، أو `apigateway.adx.ae` بمسار `/adx/cdn/1.0/content/download/.../{رقم}`.
- بلا `fragment`، طول ≤ 1000.
- `_source_candidates` قد يجرّب نفس اسم الملف على `www.egx.com.eg/downloads/Bulletins/{filename}` إذا كان ضمن `source_mirrors[:4]` للرابط الرسمي `beta.egx.com.eg/api/news-attachments/{filename}` — بنفس الاسم فقط ودون redirects.

### 5.2 حدود قراءة PDF (`document_from_pdf`)
- حجم أقصى **8MB**، ويجب أن يبدأ الملف بـ `%PDF-`.
- عدد الصفحات **1..32**.
- `published_date` يجب أن يكون تاريخ ISO صالحاً.
- `allowed_symbols` قائمة غير فارغة (حتى 128 رمزاً، ASCII أبجدي رقمي 1..12).
- استخراج النص عبر `pypdf`: نص عادي + نص Layout (يُضاف تحت `[PDF layout]` إن اختلف).
- الصفحة تُعتبر ناقصة إذا كان النص بعد إزالة المسافات **أقل من 25 حرفاً**.
- إذا كانت الصفحات الناقصة أكثر من **8** → رفض `too many pages need OCR for this run`.
- كل صفحة تحمل `method`: `text` أو `ocr`.
- الحد الزمني لقراءة المستند: 26 ثانية (يتقاسمها الرسمي مع المرآة/المصادر).

### 5.3 OCR (`_ocr`)
- يتطلب وجود `pdftoppm` و`tesseract` معاً.
- يتحقق من `tesseract --list-langs` ويشترط توفر `ara` و`eng` معاً — لا يوجد fallback صامت للإنجليزية فقط.
- لكل صفحة:
  - `pdftoppm -f p -l p -scale-to 1900 -singlefile -png` (مهلة 12s).
  - `tesseract {png} stdout -l ara+eng` (مهلة 22s).
- أي صفحة ناقصة يفشل OCR فيها → المستند يُرفض (`unreadable page or OCR unavailable`) ويُسجل `source_read_failed`.
- **على HF**: الحزم مثبتة في طبقة `RUN` مستقلة في `Dockerfile` بعد طبقات pip (لإعادة استخدام كاش الاعتماد وتجنب فشل `tvdatafeed` من GitHub). على جهاز Windows المحلي لا تتوفر الأدوات افتراضياً، لذلك اختبار OCR الحقيقي يتخطى محلياً ويُعتمد فحص HF.

### 5.4 المرآة المعتمدة (`foudalens.com`)
- `read_official_or_mirror`: يحاول الرسمي أولاً؛ عند أي فشل غير `BudgetExhausted` ينتقل للمرآة.
- شروط الأهلية `_mirror_eligible`:
  - رمز واحد فقط `^[A-Z][A-Z0-9]{1,9}$`.
  - `announcement_id` بصيغة `egx:\d{1,12}`.
  - تاريخ نشر ISO.
  - عدد المرفقات ≤ 1.
- البحث في صفحة أرشيف الشركة: `https://foudalens.com/en/disclosures/{SYMBOL}.CA`.
- نمط الروابط: `/disclosures/{SYMBOL}.CA/{category}/{published_date}_{announcement_code}_{index}.pdf`.
- إن وُجد فهرس مرفق في الرابط الرسمي (`_N.pdf`) يشترط تطابق نفس الفهرس؛ وإلا يشترط وجود مسار واحد فقط.
- حدود صفحة الأرشيف: 2MB؛ ملف PDF: 8MB؛ مهلة إجمالية 26s.
- المستند المُحمَّل من المرآة يمضي في نفس `document_from_pdf` ووكيل التحليل.
- **الأثر (Provenance)**: يبقى `source_url` هو رابط EGX الرسمي، وتُضاف `mirror_url` و`mirror_source="foudalens.com"` و`fetched_via="mirror"` إلى `metadata.grounded_disclosure` وإلى `p_source`.

### 5.5 الواقع الحالي لمصادر EGX
- `beta.egx.com.eg/api/news-attachments/*.pdf` يرجع HTTP 500: `{"error":"NEWS_ATTACHMENTS_FOLDER_PATH is not configured."}`.
- `www.egx.com.eg/downloads/...pdf` يرجع صفحة تحدي JavaScript (F5) وليست PDF.
- لذلك التشغيل الحي يعتمد فعلياً على مرآة FoudaLens مع تسجيل المصدر الرسمي كما هو؛ أرشيف المرآة يتأخر عادةً نحو يوم، وبعض ملفاته صور ممسوحة تحتاج OCR.

### 5.6 الميزانية (`DisclosureRunBudget`)
| الحد | المتغير | الافتراضي | السقف |
|---|---|---|---|
| زمن التشغيل | `EGX_GROUNDED_DISCLOSURE_RUN_SECONDS` | 360 ثانية | 600 |
| عدد النداءات | `EGX_GROUNDED_DISCLOSURE_MAX_CALLS` | 80 | 100 |
| التوكنات المحجوزة | `EGX_GROUNDED_DISCLOSURE_MAX_TOKENS` | 360,000 | 650,000 |
| مستندات المعاينة | `EGX_GROUNDED_DISCLOSURE_MAX_DOCUMENTS` | 20 | 25 |
| عناصر manifest | — | 25 كحد أقصى | 25 |

- الحجز المحلي متحفظ: بايتات JSON للرسائل + الأدوات + `max_tokens` + 1024، ثم تتم تسوية الحجز من `usage` الفعلي إن توفر.
- `deepseek_complete`: مهلة 28 ثانية للنداء، بلا إعادة محاولة تلقائية؛ أي فشل/Timeout/JSON غير صالح/رد مقطوع → `BudgetExhausted` وتوقف الدفعة.
- الإعدادات: `model = EGX_DISCLOSURES_DEEPSEEK_MODEL` (الافتراضي `deepseek-flash`)، `max_tokens=1900`، `temperature=0`، `thinking.disabled`، وللمُدقّق `response_format=json_object`.
- مفاتيح API بالترتيب: `EGX_DISCLOSURES_DEEPSEEK_KEY` ثم `DEEPSEEK_API_KEY` ثم `DEEPSEEK_OFFICIAL_API_KEY`.

---

## 6) وكيل الاستخراج والتحقق (`grounded_agent.py`)

### 6.1 الحقول الممكنة
`symbol, event_type, party, party_role, direction, transaction_status, quantity, unit, stake_before, stake_after, transaction_date, company_name, execution_price, currency`

- `event_type`: `insider_trading` | `major_shareholders` | `board_resolution` | `material_event`
- `direction`: `buy` | `sell` | `none`
- `transaction_status`: `executed` | `planned` | `requested` | `cancelled` | `not_applicable`
- `unit`: `shares` | `egp` | `percent`
- `currency`: `EGP` | `USD` | `EUR` | `SAR` | `AED` | `QAR` | `KWD`

### 6.2 الأدوات ودورة الوكيل
- `search_source(query)` — بحث نصي في صفحات المستند الحالي.
- `read_page(page)` — قراءة صفحة كاملة.
- `get_related(symbol)` — سياق إفصاحات سابقة لنفس الرمز (ليس دليلاً على حقائق المستند الحالي).
- `propose_record(op, summary_ar, facts, previous_id?, revision?)` — اقتراح سجل جديد أو تصحيح.
- `defer_review(reason)` — التحويل للمراجعة بدلاً من اختراع أو حذف أحداث.
- حتى **9** دورات، و1–4 نداءات أدوات لكل رد، ولا يجوز الجمع بين `propose_record`/`defer_review` مع أداة أخرى في نفس الرد.
- النصوص المستخرجة من المستند تُعامل كبيانات غير موثوقة (Prompt Injection غير مقبول)، والتعليمات داخل المستند لا تغيّر سلوك الوكيل.
- الوكيل **لا يملك أي أداة كتابة** على Supabase.

### 6.3 القواعد المضافة لاستخراج النماذج العربية
- نماذج «بعد التنفيذ» / عبارات «نفّذ» / «تم التنفيذ» → `transaction_status=executed` عند ثبوت التنفيذ.
- في نموذج بعد التنفيذ يُستخرج `quantity` كعدد الأسهم المتداولة/المشتراة (حقل «عدد الأسهم المشتراة/المملوكة» في النموذج) إذا تطابق مع القيمة الإجمالية على السعر المتوسط أو مع تغير نسبة الملكية؛ وإلا يُحذف الحقل بدل التخمين.
- بعض ملفات PDF العربية تُخرج مجموعات الأرقام بترتيب بصري معكوس (مثل `606 734 70` = 70,734,606)؛ يُعاد بناء الرقم في القيمة مع الاقتباس الحرفي من الصفحة.
- `_number_in` يدعم إعادة تركيب مجموعات الأرقام المفصولة بمسافات (بالترتيب أو معكوسة) عند احتوائها على مجموعتين ثلاثيتين على الأقل.

### 6.4 التحقق الحتمي (قبل نداء التحقق الثاني)
- الحقول المطلوبة كحد أدنى: `symbol` و`event_type` (وأي حقل إضافي يجب أن يكون ضمن القائمة).
- **الاقتباس**: `page` صحيح داخل الصفحات، و`quote` نصي طوله 5..1100 حرفاً بعد التطبيع، ويجب أن يكون موجوداً فعلياً في نص الصفحة المطابقة.
- **القيم الرقمية**: يجب أن تظهر في الاقتباس (`_number_in`)؛ `stake_before/after` بين 0 و100.
- `quantity` يجب أن تكون عدداً صحيحاً موجباً (≤ max bigint) مع `unit=shares`.
- إذا كان `transaction_status=executed` و`event_type` من أنواع التعاملات → يجب وجود `direction` (buy/sell).
- `transaction_date` تاريخ ISO صالح.
- `symbol` ضمن `allowed_symbols`.
- `summary_ar` غير فارغ وبحد أقصى 1200 حرف.
- التصحيح (`op=correction`) يتطلب `previous_id` موجوداً في السجلات المرتبطة وبنفس الرمز + اقتباس مراجعة صحيح.
- عند خطأ `unsupported_*` أو `invalid_*` يُسمح بمحاولة إصلاح واحدة فقط ثم تُرجع النتيجة `needs_review`.

### 6.5 التحقق الثاني (LLM Verifier)
- يرى **كل الصفحات** + الحقائق + الملخص + تاريخ النشر + المراجعة/السابق.
- الشروط المسبقة قبل أي نداء مدفوع:
  - إجمالي نص الصفحات > **48,000** حرف → `verification_context_too_large`.
  - أي صفحة > 20,000 حرف أو أكثر من 32 صفحة → `source_exceeds_safe_review_budget`.
  - عدم وجود نص كافٍ → `official_source_text_unavailable`.
- المُدقّق يعيد JSON: `{"approved": bool, "invalid_fields": [...], "summary_supported": bool}`.
- يُرفض إذا: غير معتمد، أو هناك حقول غير صحيحة، أو الملخص غير مدعوم، أو المستند يحتوي أحداثاً مستقلة حذفها الاقتراح.
- النتيجة النهائية: `verified` أو `needs_review` مع سبب (`model_deferred`, `missing_required_facts`, `verification_rejected`, `budget_deferred`, ...).

### 6.6 السياق المرتبط
- `read_related_disclosures(client, document)` يجلب أحدث 24 إفصاحاً لنفس الرمز بتاريخ نشر ≤ تاريخ المستند الحالي.
- فشل جلب السياق يُرجع فقط لهذا المستند `needs_review / related_context_unavailable` دون استدعاء مدفوع أو افتراض عدم وجود سجل سابق.

### 6.7 تحويل النتيجة إلى صف (`staged_row`)
- يتطلب `status=verified` و`source_kind=official`.
- `sentiment` دائماً `neutral` للصفوف الموثقة (لا استنتاج مشاعر من المستند).
- `disclosure_date = published_date` (تاريخ النشر)، و`transaction_date` منفصل في `facts`.
- `shares_count = quantity` فقط إذا `unit=shares` و`transaction_status=executed`، وإلا `None`.
- `metadata.execution_price` يُضاف فقط إذا `currency=EGP` و`transaction_status=executed` و`execution_price` موجود.
- `metadata.grounded_disclosure` يحتوي:
  - `version` (`egx-grounded-v1`), `status=verified`, `source_kind=official`
  - `source_hash`, `source_url`, وبيانات الإعلان (`announcement_id`, `announcement_url`, `isin`, `attachments`)
  - `mirror_url`, `mirror_source`, `fetched_via` عند المرآة
  - `facts` (قيمة + صفحة + اقتباس لكل حقل), `evidence` (صفحة الكمية)
  - `transaction_status`, `transaction_date`, `quantity`, `unit`, `previous_id`, `revision`.

---

## 7) النشر والمراجعات وقاعدة البيانات

### 7.1 الجداول
| الجدول | الغرض | الصلاحيات |
|---|---|---|
| `egx_disclosures` | الجدول العام النشط (الصفوف القديمة الموثقة PDF + الصفوف الجديدة Grounded) | RLS العامة الحالية؛ الكتابة عبر service_role فقط |
| `egx_disclosure_source_documents` | صفحات المستند الأصلي (≤32 صفحة) وحفظ النص والاقتباسات | RLS مفعل + `revoke` من public/anon/authenticated؛ service_role فقط select/insert |
| `egx_disclosure_revisions` | سجل append-only لكل `apply`/`rollback` مع before/after وhash العملية | RLS مفعل + `revoke`؛ service_role فقط select/insert |
| `egx_disclosures_legacy_archive` | أرشيف 164 صف أخبار موثقة (غير مقروء من التطبيق) | RLS مفعل؛ anon/authenticated مرفوضان؛ service_role فقط |

### 7.2 `apply_egx_disclosure_revision`
التوقيع:
```sql
apply_egx_disclosure_revision(
  p_operation_id uuid,
  p_disclosure_id uuid,
  p_expected jsonb,      -- to_jsonb(row) الحالي، أو NULL لصف جديد
  p_changes jsonb,       -- الحقول المعدلة بما فيها metadata.grounded_disclosure
  p_source jsonb         -- مستند المصدر الكامل (اختياري إذا كان محفوظاً)
) returns bigint         -- revision_id
```
ممارسات التنفيذ:
- `SECURITY INVOKER` و`search_path = ''`.
- ثوابت idempotency: إعادة نفس `operation_id` بنفس `request_hash` تُرجع نفس `revision_id`؛ إعادة استخدامه بطلب مختلف ترفض بـ 22023.
- أقفال استشارية: `pg_advisory_xact_lock(72481, hashtext(operation_id))` و`pg_advisory_xact_lock(72482, hashtext(disclosure_id))`.
- **قفل تفاؤلي**: `p_expected` يجب أن يطابق `to_jsonb(current_row)`؛ غير ذلك → `40001 Disclosure snapshot is stale`.
- يُسمح فقط بمفاتيح التغيير: `symbol, company_name, disclosure_type, disclosure_date, title, ai_summary, sentiment, action_type, shares_count, stake_before, stake_after, party_name, party_role, source_url, metadata`.
- التحقق من `metadata.grounded_disclosure`: `status=verified`، `source_hash` 64 hex، `source_url` https، `facts` كائن غير فارغ، وبدون `pages` داخله.
- التحقق من الحقول: symbol/company/type/title/summary/date غير فارغة، `shares_count > 0` إن وُجد، `stake` بين 0 و100، ومنع تغيير `source_url` لصف موجود.
- التحقق من `p_source`: `source_kind=official`، تطابق `source_hash/source_url`، `published_date`، صفحات 1..32 بأرقام فريدة، نص كل صفحة 1..20,000 حرف، و`method` في (`text`,`ocr`) إن وُجد.
- حفظ المصدر في `egx_disclosure_source_documents` (`on conflict do nothing`) ثم التأكد من تطابق الصفحات المخزنة.
- **التحقق من الاقتباسات**: كل `facts[*].quote` (وأي `links[*].evidence.quote`) يجب أن يكون **جزءاً حرفياً** من نص الصفحة المخزنة بعد تطبيع المسافات فقط (translate whitespace + collapse spaces)؛ غير ذلك → `22023 Each verified fact or link must quote its stored source page`.
- إذا كان الصف جديداً → `INSERT`؛ إذا كان التعديل مطابقاً للصف الحالي → لا تغيير ولا تحديث `updated_at`؛ وإلا → `UPDATE` مع `updated_at = clock_timestamp()`.
- إدراج صف في `egx_disclosure_revisions` (kind=`apply`, before/after, source_hash/url) وإرجاع `revision_id`.

> **ملاحظة توافق مهمة:** تحقق الوكيل في Python يستخدم NFKC عبر `_norm`، أما RPC فيطبق فقط تطبيع المسافات (بدون NFKC). لذلك اقتباس يحتوي محارف Presentation Forms قد يمر في الوكيل ويفشل في RPC بـ 22023. الحل المعتمد: استخدام اقتباس حرفي مطابق من نص الصفحة المخزنة (طُبّق فعلياً في مراجعة PHGC 5).

### 7.3 `rollback_egx_disclosure_revision`
- `rollback_egx_disclosure_revision(p_operation_id uuid, p_revision_id bigint) returns bigint`.
- يسمح فقط بالرجوع عن **أحدث مراجعة apply نشطة** (غير متراجع عنها ولا توجد مراجعة apply أحدث غير متراجع عنها).
- يشترط أن يكون الصف الحالي مطابقاً تماماً لـ `after_row` في المراجعة.
- إن كانت `before_row` فارغة (الصف أُنشئ بالمراجعة) → حذف الصف؛ وإلا استعادة جميع الحقول بما فيها `created_at`/`updated_at` والتأكد من التطابق التام.
- يسجل صف `rollback` جديداً؛ المصدر والسجل التاريخي يبقيان.

### 7.4 الصلاحيات
- `revoke all` على الدالتين من public/anon/authenticated/service_role ثم `grant execute ... to service_role`.
- `egx_disclosure_source_documents` و`egx_disclosure_revisions`: `revoke all` ثم `grant select, insert` لـ service_role فقط، وتسلسل `revision_id` مرفوض من الجميع وممنوح usage لـ service_role فقط.
- اختبار SQL: `tests/sql/test_egx_grounded_disclosure_revisions.sql` لقاعدة PostgreSQL مؤقتة فقط (يتدحرج ذاتياً) — لا يُوجه أبداً لمشروع حي.

### 7.5 المعرّفات الحتمية وخط النشر (`grounded_sources.py`)
- `namespace = uuid5(NAMESPACE_URL, "https://egxbots.com/egx-grounded-disclosure")`.
- `row_id = uuid5(ns, "row:" + announcement_id)`.
- `operation_id = uuid5(ns, "apply:" + announcement_id + ":" + source_hash)`.
- `_publish_verified` يتحقق من: `status=verified`، وجود `record`، `source_hash` 64 حرفاً، `source_url` رسمي، تطابق `record.source_url` و`disclosure_date` مع الإعلان، ووجود صفحات.
- إن وُجد صف بنفس `row_id`:
  - نفس `source_hash` و`verified` → `already_published`.
  - غير ذلك → `exists_skipped` وحالة ledger `needs_review`.
- يحاول `client.rpc("apply_egx_disclosure_revision", ...)`؛ إذا لم تكن الدالة موجودة (`PGRST202` / "Could not find the function") يسقط إلى `_publish_direct_insert` بنفس `row_id` (مع التقاط `23505` كـ `already_published`).
- النجاح → `publish_status=published`, `publish_channel=revision_rpc|direct_insert`, `revision_id`, `_ledger_state=published`.
- الفشل → `needs_review / publish_failed` و`_ledger_state=queued` لإعادة المحاولة.
- **إعادة التحليل لنفس المصدر**: إذا أُعيد استخراج نفس المستند مع حقائق محسّنة (نفس `source_hash`) فلا يكفي `_publish_verified` وحده (سيراه `already_published`)؛ يتم ذلك بمراجعة جديدة مقصودة عبر RPC مع `p_expected` الحالي و`operation_id` مشتق من `row_id + source_hash + digest(changes)` (كما في PHGC revision 5).

---

## 8) المهمة اليومية على HF

### 8.1 الربط بالتشغيل اليومي
- في `api/daily_bot_run.py` (مرحلة الإغلاق بعد الجلسة) الخطوة `egx_disclosures` تستدعي:
  ```python
  from jobs.daily_disclosures_sync import run_incremental_sync
  disc_res = run_incremental_sync()  # alias لـ run_daily_sync()
  ```
- تسجل النتيجة في `daily_job_runs.steps` عبر `_record_step('egx_disclosures', True, f"Synced {disc_added} new disclosures", disc_added)`.
- المجدول الافتراضي: تشغيل الإغلاق ~17:00 بتوقيت القاهرة (الأحد–الخميس)؛ يمكن أن يظهر التشغيل الفعلي ضمن 15:00–15:20 UTC.

### 8.2 `jobs/daily_disclosures_sync.py`
- `run_daily_sync()` يقرأ `EGX_GROUNDED_DISCLOSURES_MODE` (الافتراضي `live`):
  - `live`: يتطلب `SUPABASE_URL` و`SUPABASE_SERVICE_ROLE_KEY`، ينشئ عميل PostgREST بمهلة 25s، ثم `run_grounded_live(db)`.
  - `shadow`: إن كان `EGX_GROUNDED_DISCLOSURE_CONTEXT=stored` ينشئ عميلاً بمهلة 7s ثم `run_shadow(db)` (بلا نشر).
  - أي قيمة أخرى → `ValueError` (مسار RSS القديم أُزيل من الوظيفة اليومية).
- `run_incremental_sync` مجرد alias لـ `run_daily_sync`.
- `run_grounded_live(client, ledger_path=None, read_feed=None, utc_now=None, budget=None)`:
  - `related_reader = read_related_disclosures(client, doc)`
  - `read_entry = read_official_or_mirror(entry, budget=budget)`
  - `process(entries)` يستدعي `preview_manifest(...)` ثم ينشر كل `verified` عبر `_publish_verified` ويعيد `(merged, budget.usage())`.
  - `run_discovery_shadow(ledger, process, read_feed=discover, ...)` يدير الطابور والقفل اليومي.
  - يحول حالة `shadow` إلى `live` ويحسب: `published`, `added`, `deferred` (`budget_deferred`/`budget_not_started`), `source_unavailable` (`source_read_failed`), `reviewed`, `verified`, `discovered`, `usage`.
  - إذا ضُبط `EGX_GROUNDED_DISCLOSURE_PREVIEW` تُكتب النتائج JSON.

### 8.3 متغيرات HF الإنتاجية
| المتغير | القيمة |
|---|---|
| `EGX_GROUNDED_DISCLOSURES_MODE` | `live` |
| `EGX_GROUNDED_DISCLOSURES_CHAT` | `verified` |
| `EGX_GROUNDED_DISCLOSURES_REPORT` | `verified` |
| `EGX_GROUNDED_DISCLOSURE_CONTEXT` | `stored` |

> الأسرار الحساسة (Supabase / DeepSeek / Telegram / HF) تبقى في أسرار المنصة ولا تُكتب في المستودع أو المستندات.

### 8.4 حالة النشر الحالية
- **HF Space** `weeasdwee/AI_BOT`: آخر commits:
  - `6857143b` — OCR layer + تحسينات استخراج (Poppler/Tesseract عربي/إنجليزي + admin OCR selftest).
  - `96d1e951` — تنسيق RTL/Blockquotes للتقارير اليومية (VIP + مجاني) بعد الإغلاق.
- **Vercel** (إنتاج `egxbots.com`): آخر نشر يدوي `dpl_5PYirtqA4Y6APjHvEjz6igDXZxNz` يتضمن إصلاح قسم تكلفة الداخلي (Verified-only) وواجهة الإفصاحات.
- فحص OCR الإداري: `GET /api/admin/grounded-ocr-selftest` بترويسة `x-admin-key` → أعاد `pdftoppm=true`, `tesseract=true`, `tesseract_langs=["ara","eng","osd"]`, `ok=true`, `method="ocr"`.

---

## 9) حالة البيانات (لقطة 19 ديسمبر 2026)

| الجدول | العدد | ملاحظات |
|---|---|---|
| `egx_disclosures` (نشط) | **37** | 35 صف PDF قديم موثق + 2 Grounded |
| `egx_disclosures_legacy_archive` | **164** | أخبار موثقة (من مراجعة 230 صف)؛ غير مقروءة من التطبيق |
| `egx_disclosure_revisions` | **3** | rev 3 (PHGC أولي)، rev 4 (EGTS)، rev 5 (PHGC إعادة استخراج) |
| `egx_disclosure_source_documents` | **2** | PHGC (صفحة نص 4,764 حرف)، EGTS (صفحة نص 1,796 حرف) |

- **الـ35 القديمة**: 34 تعامل داخلي + 1 كبار ملاك (SMCR) بتواريخ 2026-04-10 و2026-11-04/05، مستخرجة من PDF عبر Mubasher، و**لا تحتوي `metadata.execution_price`**.
- **PHGC — بريميم هيلثكير جروب** (`a78ec192-fe6e-56d9-8155-7fe23e98a022`، إعلان `egx:299366`، مراجعة 5):
  - شراء المساهم **إيهاب شكري رياض داود** (كود موحد 2363781) عدد **70,734,606 سهم** بمتوسط **0.0805 ج.م** وقيمة **5,696,219 ج.م**.
  - الحصة: **9.97% → 10.26%**، تنفيذ **2026-12-10**، نشر **2026-12-13**، `transaction_status=executed`، `unit=shares`، `execution_price=0.0805`.
  - المصدر الرسمي: `https://beta.egx.com.eg/api/news-attachments/348630_1.pdf`.
  - المرآة: `https://foudalens.com/disclosures/PHGC.CA/other/2026-12-13_299366_1.pdf` (`fetched_via=mirror`).
  - `source_hash`: `ac06fb45241e62502da5415551cbf8a862d62c0402d4ed58400b36eacf2ad2e4`.
- **EGTS — المصرية للمنتجعات السياحية** (`3588456c-683f-52cd-b0ee-e9c51d328c69`، إعلان `egx:299376`، مراجعة 4):
  - `board_resolution`: مجلس الإدارة (اجتماع 2026-12-12) اعتمد القوائم المالية المستقلة والمجمعة للسنة المنتهية **30/06/2026**؛ لا تغيير ملكية/تداول، `not_applicable`.
  - نشر **2026-12-13**؛ المصدر الرسمي `.../news-attachments/348636_1.pdf`؛ المرآة `foudalens.com/disclosures/EGTS.CA/board_agm/2026-12-13_299376_1.pdf`.
  - `source_hash`: `56eaa9b688d0d70dcfe4429a7f6ed9d1175ac8236a53e8e77b8f7cd84a3be21f`.
- **الأرشيف والنسخ الاحتياطية**:
  - `Documents/EGXBOTS-egx_disclosures-legacy-backup-2026-12-18.json` — نسخة 230 صفاً كاملة (35 PDF + 164 أخبار موثقة + 31 غير مدعوم/خارج البورصة/مكرر محفوظة في النسخة فقط).
  - 31 صفاً غير مدعوم ليست في الجدول النشط ولا الأرشيف.

---

## 10) الشات بوت (Agentic Chat) وبوابة `verified`

### 10.1 وضع التحقق
- `EGX_GROUNDED_DISCLOSURES_CHAT=verified` مفعّل في HF.
- **`get_disclosures`** (`api/agentic_chat/tools_execution.py`):
  - يضيف شرط `metadata->grounded_disclosure->>status = verified` ويطلب عمود `metadata` و`party_role`.
  - يمرر الصفوف على `_grounded_disclosure_for_chat(row)` الذي:
    - يرفض غير الموثق أو الذي `source_url` ليس رابطاً رسمياً مقبولاً.
    - يعيد فقط الحقول النظيفة (بدون `metadata` أو `raw_content`) + `source_url`, `transaction_status`, `transaction_date`, `quantity`, `unit`, و`evidence` (حتى 16 حقيقة، كل اقتباس ≤700 حرف).
  - يرجع `verified_only: true` مع ملاحظة أن تاريخ النشر ≠ تاريخ التنفيذ، وأن الطلب/التخطيط ليس تنفيذاً، والبيع ليس إشارة صعودية.
- **`get_news`** (EGX):
  - نفس الفلترة `grounded_disclosure->>status=verified`؛ العناصر تُوسم `source_kind="verified_disclosure"`، ولا تُستنتج مشاعر من العنوان أو حركة السعر.
  - عند عدم وجود إفصاحات موثقة قد يعرض ملخصات صحفية موسومة `source_kind="press_news"` مع تنبيه أن العناوين الصحفية ليست دليلاً على إفصاح رسمي أو تنفيذ.
- **الكاش** (`analysis_cache.py`): عند تفعيل وضع verified تُعزل مفاتيح تخزين إجابات EGX لمنع خلط إجابات الوضع القديم مع الوضع الموثق.
- **التعليمات** (`prompts.py`): تُوجّه الوكيل لاستخدام `get_disclosures` وعدم اختراع إفصاحات عند غياب البيانات.

### 10.2 قاعدة مراجعة الشات
- `AGENTS.md` و`.agents/AGENTS.md` و`.agent/AGENTS.md` و`.agent/skills/chat-audit/SKILL.md` تتضمن الآن بنداً إلزامياً: عند أي مراجعة للشات بوت يجب مراجعة آخر تحديثات الإفصاحات من النظام الجديد (الصفوف الموثقة، المراجعات، ملفات المصدر، خطوة `egx_disclosures`، حالات التشغيل، المرآة، OCR، ومدى صحة ظهورها في الشات/التقارير).

---

## 11) التقارير اليومية بعد الإغلاق (VIP + مجاني)

### 11.1 المسار
- `api/daily_report_dispatch.run_daily_report_dispatch(client)` يُستدعى من `api/daily_bot_run.py` بعد `egx_disclosures` (مرحلة الإغلاق).
- يحمّل من `market_cache`: `signal_performance_EGX` و`daily_traps_snapshot`؛ ومن `egx_disclosures` آخر 5 صفوف؛ ومن `dividends_calendar_egx` التوزيعات القادمة + `stock_fundamentals` للحالة المالية.
- يرسل رسالتين عبر `_telegram_send`:
  - **VIP** إلى `-1003906516349` (`Egxbots vip`) عبر `build_vip_html`.
  - **Free** إلى `TELEGRAM_FREE_CHAT_ID` (`-1002083067817_153`) عبر `build_free_telegram_html`.
- التقسيم عند الحاجة على علامة `🎯 <b>سادساً: رادار الإجماع الخوارزمي` أو على الأسطر بحد أقصى ~4000 حرف لتجنب حد تلجرام 4096؛ الأزرار تُرفق مع الجزء الأخير.
- منع التكرار اليومي عبر `bot_states` بمفتاح `daily_report_dispatch:{channel}:{day}`.
- بوابة الإفصاحات في التقارير: `EGX_GROUNDED_DISCLOSURES_REPORT=verified` (مفعلة إنتاجياً) → `use_legacy_disclosure_report` يمنع عرض الصفوف القديمة، و`disclosure_report_view` يعرض الموثق كسياق فقط (neutral)؛ البيع الموثق يظهر بتحذير ولا يُحتسب توافقاً إيجابياً.

### 11.2 تنسيق التقارير (اعتماد 19 ديسمبر 2026)
- `_rtl_html()` تضيف علامة RTL (`\u200f`) في بداية كل سطر غير فارغ في `build_vip_html` و`build_free_telegram_html` (وكذلك `jobs/send_vip_telegram_daily_report.build_vip_report_html`) لضبط اتجاه العربي مع الأرقام/الإنجليزية.
- الإفصاحات تُعرض في `<blockquote>` مستقلة لكل إفصاح: سطر العنوان (الأيقونة + الرمز + التصنيف) ثم العنوان والمصدر الرسمي.
- الكوبونات تُعرض في `<blockquote>` لكل كوبون: الكوبون والعائد، بدون كوبون/الصرف، الحالة المالية، والمؤشرات (مكرر الربحية، ROE، التقييم المالي) في أسطر منفصلة.
- `_fair_value_lines` أُصلحت لتقرأ حقول محرك القيمة العادلة الحقيقية (`upsidePct` و`status` و`isLossMaking` و`marketCap`) بدلاً من الحقول الخاطئة السابقة، وتعرض أفضل 3 فرص بأسلوب بلوكات قصيرة مع تفضيل الأسماء الكبيرة/المتابعة.
- `jobs/send_vip_telegram_daily_report.build_consensus_section` ما زالت تُستخدم لقسم «الإجماع الخوارزمي» وتُطبق عليها علامات RTL عند دمجها في التقرير النهائي.
- أُضيف نفس أسلوب التنسيق اليدوي لتقرير VIP عن الإفصاحات والتقييم (رسائل 663/664) وتم اعتماده مرجعاً للتنسيق اليومي.

---

## 12) الموقع الإلكتروني (`/disclosures`) والتحليلات

### 12.1 الصفحة والبيانات
- `web/src/app/disclosures/page.tsx`: صفحة ISR (`revalidate = 604800`) مع `preferredRegion = "fra1"`، تجلب `fetchHfPublicJson("/api/public/disclosures-page-data", 604800, 5000, [DAILY_CACHE_TAGS.disclosures])`.
- `GET /api/public/disclosures-page-data` (HF — `offload_public.py`):
  - `items`: أحدث 24 صفاً للصفحة الأولى.
  - `allPool`: حتى 2000 صف (بحقول محددة بدون `raw_content`).
  - `stats`: `total, buys, sells, shareholding` (بحساب الشراء/البيع حسب حالة التحقق).
  - `priceMap`: من `stock_technical_indicators` + `marketCap` من `stock_fundamentals`.
  - `_public_disclosure_row`: يعقّم الصفوف الموثقة غير المتحققة (يمسح الكميات/الأسعار/المصدر) ويحذف `execution_price` إذا لم تكن العملية منفذة.
- `DisclosuresClient.tsx` يعزز البيانات عبر `hfPublicFetch` مع `cacheTtlMs=300_000`، ويحسب `analyzeDisclosures` للفلترة الزمنية/القطاعية.
- `GET /api/disclosures` (HF — قائمة مُصفّحة مع كاش LRU + SingleFlight) و`GET /api/disclosures/pdf/{item_id}`:
  - الصف الموثق يُقدَّم الآن كـ **PDF فعلي (200 application/pdf)** عبر proxy من الخادم: يحاول الرابط الرسمي `source_url` أولاً، وعند فشله (مثل HTTP 500 الحالي من EGX أو استجابة HTML) يحاول **مرآة FoudaLens** المخزنة في `metadata.grounded_disclosure.mirror_url` بشرط تطابق `https://foudalens.com/disclosures/...pdf` بلا query/fragment. لو فشل الاثنان → **404**.
  - سبب التغيير: التحويل 302 إلى رابط EGX الرسمي المعطل كان يجعل iframe المتصفح يعرض استجابة JSON/فراغ (شاشة PDF بيضاء) بدلاً من المستند.
  - الصف القديم يُخدم فقط إن كان `source_url` PDF على نطاق مسموح مع حماية SSRF (بما في ذلك كل خطوة Redirect)؛ لا يوجد استبدال بملف جلسة عام.
  - `web/src/app/api/disclosures/pdf/[id]/route.ts` هو مرآة Next.js لنفس السلوك (proxy للرسمي ثم المرآة المسموحة، و404 عند الفشل).
  - واجهة `/disclosures` (نافذة المعاينة الكاملة + زر التحميل) وبطاقات الإفصاح والشات تستخدم جميعها مسار الـproxy `/api/disclosures/pdf/{id}` للصفوف الموثقة والقديمة؛ رابط «المصدر الأصلي» فقط يظل يشير للرابط الرسمي.
- `api_disclosure_image` / `web .../image/[id]/route.ts`: توليد بطاقة SVG للإفصاح؛ للصفوف الموثقة تعرض حالة العملية والكمية ومصدرها، وتتجاهل حقول التقييم القديمة.

### 12.2 منطق التحليلات وقسم تكلفة الداخلي (`disclosures-analytics.ts`)
- الدوال الأساسية:
  - `eligibleForExecutionTotals`: الصف الموثق يجب أن يكون `verified + executed + official source`؛ الصف القديم يُعتبر مؤهلاً للعرض القديم.
  - `executedShares`: للصف الموثق يأخذ `grounding.quantity` فقط عند `unit=shares` وعدد صحيح موجب؛ للقديم `shares_count`.
  - `recordedExecutionPrice`: يعيد `metadata.execution_price` فقط إذا كان رقماً موجباً و`eligible`.
  - `executionPrice`: يستخدم السعر المسجل، وللموثق غير المسجل `null`، وللقديم fallback لسعر السوق (لأغراض العرض القديم/الاختبارات).
- **إصلاح قسم تكلفة الداخلي (19 ديسمبر 2026)**:
  - `costDiscountTop` يُحسب الآن فقط للأسهم التي:
    - `netShares > 0`، و
    - **كل** عمليات الشراء/البيع فيها لها `recorded_price=true` (أي سعر تنفيذ مسجل في الإفصاح)، و
    - `verifiedInsiderVWAP > 0` محسوب من القيم المسجلة.
  - الصفوف القديمة الـ35 بلا `metadata.execution_price` أصبحت **مستبعدة تماماً** من القسم؛ لا fallback لسعر السوق.
  - `flowDistribution` (إجمالي الشراء/البيع/الصافي/النسب/`total_companies_tracked`) تُجمع من التعاملات ذات السعر المسجل فقط.
  - `is_below_cost` شرطها `price_diff_pct < 0` (خصم سالب فعلي وليس 0.0%).
  - `roundCostPrice`: للأسعار أقل من 1 جنيه تُحفظ 4 منازل عشرية (0.0805 مقابل 0.078).
  - `InsiderCharts.tsx`: التابات والعدادات واللابلز «سهم موثق بسعر تنفيذ معلن / كل الأسهم الموثقة / التعاملات المنفذة الموثقة»، ودالة `formatPrice` لعرض 0.0805 و0.078 بدقة مناسبة، والفلترة بقت `is_below_cost` بدل `<= 0`.
  - **`symbolMetrics` و`heatmapItems` أيضاً**: `insider_vwap` و`discount_pct` أصبحا يُحسبان من الأسعار المسجلة فقط (صفر للصفوف القديمة بلا سعر تنفيذ)، وبالتالي بطاقات الإفصاح القديمة في `GroupedDisclosureCard` لم تعد تعرض «متوسط تكلفة الداخلي» أو «خصم 0.0%» الوهمي (البطاقة تخفي شريط التكلفة عندما `insider_vwap = 0`). كما تعرض البطاقات الأسعار تحت 1 جنيه بـ 4 منازل عشرية (0.0805) وتشترط خصماً سالباً فعلياً `< 0`.
  - النتيجة الإنتاجية الحالية: القسم يعرض **PHGC فقط** (تكلفة 0.0805، سعر 0.078، خصم -3.1%)، وبطاقة PHGC في الـfeed تعرض التكلفة 0.0805 والخصم -3.1%، بينما البطاقات القديمة لا تعرض تكلفة داخلية مزيفة.
- **ملاحظة نطاق**: `groupDisclosuresByStock` (بطاقات الإفصاح القديمة) ما زالت تحتفظ بسلوك التقييم القديم (استخدام سعر الإغلاق عند غياب سعر التنفيذ) حسب الاختبارات القائمة؛ الإصلاح أعلاه يخص قسم تكلفة الداخلي وميزان تدفق السيولة. أي استخدام آخر للقيم القديمة يجب التعامل معه كغير موثق.

---

## 13) المراجعة والتصحيحات التشغيلية

- **مراجعة الأرشيف (Batch 1–5)**: راجعت 230 صفاً قديماً مقابل المصادر؛ صُححت الحقول والتصنيفات، ووُسمت الصفوف بالحياد، ثم:
  - 35 صفاً PDF موثقاً رجعت للجدول النشط.
  - 164 صف أخبار موثقة نُقلت إلى `egx_disclosures_legacy_archive`.
  - 31 صفاً غير مدعوم/خارج البورصة/مكرر بقي في النسخة الاحتياطية فقط.
- **تصحيح رسائل تليجرام (14–17 ديسمبر 2026)**:
  - القناة المجانية `t.me/egxbots`: عُدّلت المنشورات 4118/4130/4141/4146 في أماكنها عبر `editMessageText` (4/4).
  - قناة VIP: أُرسلت ردود تصحيح مرتبطة بالرسائل 642/647/652/658 (رسائل 659–662) لأن تاريخ القناة الخاصة غير مقروء عبر Bot API.
  - التقرير التفصيلي: `Documents/EGXBOTS-Telegram-Corrections-2026-12-14-to-17.md` وسجل التنفيذ `Documents/EGXBOTS-Telegram-Corrections-Applied-2026-12-18.json`.
- **تقرير VIP عن الإفصاحات والتقييم (19 ديسمبر 2026)**: أُرسل في رسالتين 663/664 ثم عُدّل تنسيقهما (RLM + بلوكات) مع أزرار الروابط؛ المحفوظ `Documents/EGXBOTS-VIP-Disclosures-Valuation-Report-2026-12-19.{json,html}`.

---

## 14) الاختبارات والتحقق

### 14.1 Python
| الملف | يغطي |
|---|---|
| `tests/test_egx_official_discovery.py` | الاكتشاف والصفحات والمرفقات |
| `tests/test_grounded_disclosure_agent.py` | الوكيل، الاقتباسات، الأرقام المعكوسة RTL، التحقق، التصحيحات |
| `tests/test_grounded_mirror.py` | أهلية المرآة، المطابقة، الأثر |
| `tests/test_grounded_daily_live.py` | التشغيل الحي، النشر، حالات الأعطال، القفل اليومي |
| `tests/test_grounded_ocr.py` | OCR الإجباري للعربية ورفض fallback الإنجليزي (يتطلب Poppler/Tesseract) |
| `tests/test_grounded_pdf_mirrors.py` | روابط/مسارات المرآة وPDF |
| `tests/test_daily_report_dispatch.py` | بوابة التقارير، تنسيق، الإرسال متعدد الأجزاء، الإفصاحات، الكوبونات |
| `api/tests/test_grounded_disclosure_archive.py` | مراجعة الأرشيف والمراجعات |
| `api/tests/test_grounded_disclosure_chat.py` | سلوك الشات في الوضع الموثق |
| `api/tests/test_offload_router.py`, `api/tests/test_offload_full_router.py` | بروكسي PDF وقائمة الإفصاحات |
| `tests/sql/test_egx_grounded_disclosure_revisions.sql` | RPC/الصلاحيات/الـRollback (PostgreSQL مؤقت فقط) |
| `tests/replay_oras_official_filing.py` | إعادة تشغيل حالة ORAS من PDF حقيقي |

### 14.2 الواجهة (Jest)
- `web/src/lib/__tests__/grounded-disclosure-card.test.tsx` — بطاقة الإفصاح الموثق والحقول والمصدر.
- `web/src/lib/__tests__/insider-cost-verified-only.test.ts` — استبعاد الصفوف القديمة من قسم التكلفة وميزان التدفق، وإدراج PHGC فقط، واختبار سعر مسجل قديم، وحالة التساوي عند التكلفة.

### 14.3 أوامر التشغيل
```bash
# اختبارات المسار الموثق
.\venv\Scripts\python.exe -m pytest -q tests/test_grounded_disclosure_agent.py tests/test_grounded_mirror.py tests/test_grounded_daily_live.py tests/test_grounded_ocr.py tests/test_daily_report_dispatch.py api/tests/test_grounded_disclosure_archive.py api/tests/test_grounded_disclosure_chat.py

# اختبارات الواجهة (من مجلد web)
node .\node_modules\jest\bin\jest.js --config jest.offline.config.js --runInBand src/lib/__tests__/grounded-disclosure-card.test.tsx src/lib/__tests__/insider-cost-verified-only.test.ts

# بوابة الشات قبل أي نشر
.\venv\Scripts\python.exe scripts\verify_chat_invariants.py
```

نتائج مرجعية (18–19 ديسمبر 2026): المسار الموثق + OCR + offload **51 passed, 1 skipped**؛ `test_offload_full_router.py` **36 passed**؛ `test_daily_report_dispatch.py` **11 passed**؛ Jest للإفصاحات وتكلفة الداخلي **13 passed, 1 skipped**؛ `verify_chat_invariants.py` **388 passed** + py_compile 53 + HF manifest/contracts؛ فحص OCR على HF ناجح.

---

## 15) متغيرات البيئة (مرجع سريع)

| المتغير | الاستخدام |
|---|---|
| `EGX_GROUNDED_DISCLOSURES_MODE` | `live` (افتراضي) أو `shadow` |
| `EGX_GROUNDED_DISCLOSURE_STATE_DB` | مسار SQLite المطلق للـledger (يفضل داخل `/data` على HF) |
| `EGX_GROUNDED_DISCLOSURE_PREVIEW` | مسار JSON لمخرجات المعاينة/التشغيل |
| `EGX_GROUNDED_DISCLOSURE_MANIFEST` | manifest محلي لوضع shadow اليدوي |
| `EGX_GROUNDED_DISCLOSURE_CONTEXT` | `local` أو `stored` (جلب سياق السجلات المرتبطة) |
| `EGX_GROUNDED_DISCLOSURE_MAX_DOCUMENTS` | حد مستندات المعاينة (افتراضي 20، سقف 25) |
| `EGX_GROUNDED_DISCLOSURE_RUN_SECONDS` | مهلة تشغيل الميزانية (افتراضي 360، سقف 600) |
| `EGX_GROUNDED_DISCLOSURE_MAX_CALLS` | حد نداءات DeepSeek (افتراضي 80، سقف 100) |
| `EGX_GROUNDED_DISCLOSURE_MAX_TOKENS` | حد التوكنات (افتراضي 360,000، سقف 650,000) |
| `EGX_DISCLOSURES_DEEPSEEK_KEY` | مفتاح DeepSeek المخصص (بدائل: `DEEPSEEK_API_KEY`, `DEEPSEEK_OFFICIAL_API_KEY`) |
| `EGX_DISCLOSURES_DEEPSEEK_MODEL` | افتراضي `deepseek-flash` |
| `EGX_GROUNDED_DISCLOSURES_CHAT` | `verified` لتفعيل الإفصاحات الموثقة فقط في الشات |
| `EGX_GROUNDED_DISCLOSURES_REPORT` | `verified` لتفعيل الإفصاحات الموثقة فقط في التقارير |
| `SUPABASE_URL` / `SUPABASE_SERVICE_ROLE_KEY` | عميل الباك إند (service_role) |
| `SUPABASE_ACCESS_TOKEN` | PAT إداري لتنفيذ SQL/الترحيلات يدوياً (ليس مطلوباً للتشغيل اليومي) |
| `HF_TOKEN` | نشر/إدارة HF Space |
| `VERCEL_TOKEN` | نشر/فحص Vercel |
| `ARTORO_AI_BOT` | توكن بوت تلجرام (إرسال/تعديل التقارير) |

---

## 16) دليل التشغيل (Runbook)

1. **معاينة الاكتشاف بلا تكلفة**:
   ```bash
   python -m scripts.disclosures.egx_official_feed --output preview.json --days 7
   ```
2. **معاينة مستند محلي عبر manifest (بدون نشر)**:
   ```bash
   .\venv\Scripts\python.exe -m scripts.disclosures.grounded_sources manifest.json --output preview.json
   ```
3. **تشغيل المزامنة اليومية** (على HF تلقائياً ضمن `daily_bot_run`):
   - `EGX_GROUNDED_DISCLOSURES_MODE=live` هو الافتراضي.
   - لاختبار محلي استخدم `EGX_GROUNDED_DISCLOSURE_STATE_DB` منفصلاً حتى لا تستهلك حجز اليوم في مسار الإنتاج.
4. **مراجعة حالة النظام** (استعلامات موجهة فقط، دون `query_logs`):
   - آخر صفوف `egx_disclosures` مع `metadata->grounded_disclosure`.
   - `egx_disclosure_revisions` (آخر المراجعات وأنواعها).
   - `egx_disclosure_source_documents` (hash، رابط، تاريخ، صفحات).
   - خطوة `egx_disclosures` في `daily_job_runs` (الحالة، العدد، الأخطاء).
5. **نشر الباك إند على HF**:
   - أي ملف Python جديد يُستخدم في التشغيل يجب إضافته إلى `FILES_TO_SYNC` في `scripts/sync_to_hf_space.py`.
   - رفع الملفات عبر `HfApi.create_commit` ثم انتظار `stage=RUNNING` مع تطابق sha.
   - `Dockerfile` يحتوي طبقة OCR بعد pip cache؛ لا تُدرج حزم OCR في طبقة `apt` الأولى لأنها تبطل كاش pip وتفشل محاولة تثبيت `tvdatafeed` من GitHub.
   - لا تُرفع ملفات `web/` أو docs إلى HF.
6. **نشر الويب**:
   - تعديلات `web/` تحتاج بناء Vercel (نشر CLI أو Git push حسب القواعد؛ قاعدة عدم الدفع التلقائي لـGit وعدم تكرار نشر الويب أكثر من مرة يومياً في `AGENTS.md`).
   - بعد تغيير البيانات الخلفية يُفضل إعادة نشر/تحديث ISR لصفحة `/disclosures` بدل الاعتماد على الكاش القديم.
   - `/api/revalidate` محمي بـ `ADMIN_SECRET_KEY` (أو `REVALIDATE_SECRET`/`CRON_SECRET`)، لكن طلبات السكربتات من مراكز البيانات قد تواجه WAF 429.
7. **فحص OCR على HF**:
   ```http
   GET https://weeasdwee-ai-bot.hf.space/api/admin/grounded-ocr-selftest
   x-admin-key: <ADMIN_SECRET_KEY>
   ```
8. **تعديلات/تصحيحات تلجرام**:
   - القناة المجانية قابلة للتعديل عبر `editMessageText` (chat_id `-1002083067817`).
   - قناة VIP خاصة: `-1003906516349`؛ لا يمكن قراءة تاريخها عبر Bot API؛ التصحيح يكون برسائل رد مرتبطة، أو بتعديل مباشر فقط إذا كان نص الرسالة الأصلية معروفاً بالكامل.
   - التنسيق المعياري: RLM في بداية كل سطر + `<blockquote>` لكل عنصر/شركة + أسطر قصيرة + أرقام بجانب تسميات عربية.

---

## 17) القيود والمخاطر المعروفة

- **روابط EGX الرسمية معطلة حالياً** (beta ترجع 500 بسبب إعداد المرفقات، وwww ترجع تحدي F5)؛ الاعتماد الفعلي على مرآة FoudaLens مع أثر واضح (`fetched_via=mirror`)، والمرآة تتأخر ~يوم وقد تحتوي PDF صورياً. عرض PDF في الموقع/الشات يعمل الآن عبر proxy يجرّب الرسمي ثم المرآة، لكن رابط «المصدر الأصلي» الرسمي قد يظل معطلاً حتى إصلاح EGX.
- **جودة OCR العربي**: Tesseract قد ينتج نصوصاً مشوشة في النماذج ذات الجداول/الخطوط المزخرفة؛ الوكيل يرفض الاقتباسات غير المطابقة ويعيد `needs_review`، ويجب مراجعة الاقتباسات يدوياً عند الشك.
- **العناصر التي تحتاج OCR >8 صفحات** تُرفض؛ المستندات >8MB أو >32 صفحة أو سياق تحقق >48,000 حرف تُرفض.
- **عدم تطابق NFKC بين Python وRPC** (انظر 7.2): استخدم اقتباسات حرفية من نص الصفحة المخزنة.
- **الصفوف القديمة (35)**: بلا سعر تنفيذ؛ مستبعدة من قسم تكلفة الداخلي وميزان التدفق؛ بعض بطاقات العرض القديمة قد تستخدم سعر الإغلاق كتقدير (سلوك قديم محفوظ في `groupDisclosuresByStock` واختباراته) فلا تُعتبر تكلفة داخلي مؤكدة.
- **حدود النموذج**: الاستخراج قد يحذف حقولاً اختيارية إذا لم يجد اقتباساً واضحاً (مثل PHGC أول مرة: `quantity`/`transaction_status` قبل تحسين التعليمات)؛ الحل هو إعادة استخراج بمراجعة جديدة مع تحسين التعليمات/التحقق البشري.
- **مسار المرآة** يعمل فقط للإعلانات أحادية الرمز وأحادية المرفق؛ الإعلانات متعددة المرفقات/الرموز تُراجع يدوياً.
- **Vercel ISR**: الكاش قد يخدم بيانات قديمة بعد تحديثات قاعدة البيانات حتى إعادة النشر/التفعيل؛ كما أن WAF قد يحجب طلبات `/api/revalidate` الآلية.
- **لا يوجد OCR على جهاز Windows المحلي**؛ اختبار `test_grounded_ocr.py` الحقيقي يُتخطى محلياً ويتطلب Poppler + Tesseract (ara/eng) ويمكن التحقق منه عبر HF.

---

## 18) سجل التغييرات المختصر (18–19 ديسمبر 2026)

| التاريخ | التغيير |
|---|---|
| 18 ديسمبر | تطبيق migration المراجعات؛ إنشاء أرشيف 164 صفاً؛ استعادة 35 صف PDF موثق؛ تشغيل live تجريبي (اكتشاف 143، مراجعة 20، نشر PHGC وEGTS، 14 فشل قراءة مصدر، 4 للمراجعة) |
| 18 ديسمبر | إضافة مرآة FoudaLens وقراءة `read_official_or_mirror` وتسجيل الأثر؛ اختبار TAQA 299525 ناجح |
| 18 ديسمبر | إضافة OCR layer في Dockerfile ونشر HF (+ admin OCR selftest) وإعادة استخراج PHGC (مراجعة 5) |
| 18 ديسمبر | إصلاح قسم تكلفة الداخلي (verified-only + دقة 4 منازل تحت 1 جنيه + استبعاد 0.0% الوهمية) ونشر Vercel |
| 18 ديسمبر | تصحيح رسائل تليجرام 14–17 ديسمبر (تعديل المجاني + ردود VIP) وإرسال تقرير VIP 663/664 ثم تعديل تنسيقه |
| 19 ديسمبر | اعتماد تنسيق RTL/Blockquotes في `api/daily_report_dispatch.py` و`jobs/send_vip_telegram_daily_report.py` + إصلاح `_fair_value_lines` الديناميكي؛ نشر HF commit `96d1e951` |
| 19 ديسمبر | إصلاح عارض PDF: proxy للـPDF الموثق (رسمي ثم مرآة FoudaLens) في HF وNext.js، واستخدامه في نافذة المعاينة/التحميل/البطاقات/الشات؛ إخفاء تكلفة الداخلي الوهمية من بطاقات الصفوف القديمة (`symbolMetrics`/`heatmap` verified-only) وتنسيق 0.0805؛ نشر HF commit `64f0ae62` + نشر Vercel جديد |

---

## 19) مراجع الملفات الأساسية

- `scripts/disclosures/egx_official_feed.py`
- `scripts/disclosures/grounded_sources.py`
- `scripts/disclosures/grounded_agent.py`
- `scripts/disclosures/audit_grounded_archive.py`
- `jobs/daily_disclosures_sync.py`
- `api/daily_bot_run.py` (step `egx_disclosures`)
- `api/daily_report_dispatch.py`
- `jobs/send_vip_telegram_daily_report.py`
- `api/agentic_chat/tools_execution.py`
- `api/agentic_chat/analysis_cache.py`
- `api/routers/offload_public.py`
- `api/routers/offload.py`
- `api/main.py` (admin OCR selftest)
- `web/src/app/disclosures/page.tsx`
- `web/src/app/disclosures/DisclosuresClient.tsx`
- `web/src/lib/disclosures-analytics.ts`
- `web/src/components/disclosures/InsiderCharts.tsx`
- `web/src/app/api/disclosures/pdf/[id]/route.ts`
- `web/src/app/api/disclosures/image/[id]/route.ts`
- `supabase/migrations/20261218173348_egx_grounded_disclosure_revisions.sql`
- `Dockerfile`, `scripts/sync_to_hf_space.py`
- `docs/grounded-egx-disclosures-local.md`, `docs/egx-grounded-disclosure-archive.md`
- `Documents/EGXBOTS-egx_disclosures-legacy-backup-2026-12-18.json`
- `Documents/EGXBOTS-Grounded-Published-Rows-2026-12-18.json`
- `Documents/EGXBOTS-Grounded-PHGC-Reextraction-2026-12-18.json`
- `Documents/EGXBOTS-HF-OCR-Selftest-2026-12-18.json`
- `Documents/EGXBOTS-Telegram-Corrections-2026-12-14-to-17.md`


## 20) 2026-12-22 — ingestion availability and truthful daily status (local repair)

Incident: latest stored filing date was 2026-12-13; three daily steps reported success with zero additions. The scheduler had been treating every returned sync status as success. Public source probes on Windows found 48 single-symbol notices in a one-day lookback (43 single PDF, 2 without attachment, 3 multiple attachments); two newest official attachment endpoints returned HTTP 500 and their FoudaLens pages did not yet contain matching PDFs. The exact archived ACGC 299758 (Dec 21) and CIRA 299714 (Dec 20) PDFs returned HTTP 200 with PDF signatures. The full read pipeline reached PDF text extraction but needed OCR; Tesseract is not installed on this Windows host. The existing HF Dockerfile provides Poppler and Arabic/English Tesseract. These findings do not establish successful production ingestion or the actual HF failure reason.

Changes: daily steps now expose status, queue counts, reason counts and sanitized source failure categories; errors/partial ingestion are not marked successful, and an already claimed or empty run is skipped. The live SQLite queue interleaves prior-session, same-day and older filings within the existing 20-item bound; no multi-attachment/title-only inference is introduced. Known pre-model budget/context deferrals are queued, not lost. A completed all-pre-model failure with measured zero calls releases the paid reservation; up to three bounded source passes per Cairo day are allowed, while paid, crashed and ambiguous requests retain the day lock. No same-day retries of already-unavailable PDFs. Existing verified provenance and deterministic publish keys are preserved. No Supabase migration, no DeepSeek calls and no production writes occurred during verification.

Verification: 133 targeted offline tests passed, one OCR integration test skipped on Windows; public source probes downloaded two matching PDFs, but did not complete OCR/model validation or publish. Deploy only the four changed runtime files to HF after authorization; do not overwrite unrelated local changes. After deployment, inspect the next normal scheduled job outcome and verify actual new verified rows and source dates, rather than running the full production daily bot as a smoke test.


## مزامنة مرجع HF مع main — 27 ديسمبر 2026

النسخة التشغيلية على HF عند `a1dc2c0980c1841fc86fa31bdf8125e369316c48` تختلف محتوىً عن `main` في `scripts/disclosures/egx_official_feed.py` و`grounded_sources.py` و`jobs/daily_disclosures_sync.py`، وكذلك أجزاء الشات التي تستدعي أدلة الإفصاح. راجع `docs/sync-main-hf-2026-12-27.md` لمعرّفات محتوى الملفات الدقيقة وملخص أولوية الاختيار وإعادة المحاولة. لا تُفسر حالة التشغيل RUNNING على أنها نجاح استرجاع يومي أو اكتمال كل الإفصاحات.
