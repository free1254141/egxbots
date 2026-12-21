# ARTORO: إصلاحات مراجعة 21 ديسمبر 2026

- **المحفظة:** المراجع يقيس طلب المستخدم كما ورد، ولا يفترض طلب مستويات لمجرد ظهور محفظة. يستعيد البيانات بالأدوات التي اختارها النموذج؛ جولة الاستكمال للقراءات لا تنفّذ أدوات تعديل.
- **الجلسة:** حالة كل بورصة من تقويمها وساعتها. يراها النموذج في اختيار الأدوات وفي الصياغة. الحارس يصحح صيغة عربية صريحة تدّعي فتح EGX وقت إغلاقها، دون خلط حالة الصفقة بحالة البورصة أو تغيير المقارنات عبر أسواق.
- **OTE:** من آخر زوج محلي متعاكس في شموع اليوم، مع شمعة على كل جانب من المحور ونسب 62/70.5/79%. لا تُستخدم شمعة اليوم غير المكتملة لتأكيد المحور، ولا تُفترض القمة/القاع من الدعم والمقاومة؛ نقص الدليل يُرجع null. هذا حساب على الفريم اليومي، لا إثبات لحركة لحظية.
- **المؤشر في الاستشارات:** أرقام EGX30 التاريخية لا تستمر بعد صلاحية لقطتها، وأزيل المثال الرقمي القديم من التعليمات الثابتة. ما فيش قراءة بديلة مُختلقة أو طلب بيانات إضافي.
- **القيمة العادلة:** مقارنة السعر والقيمة من أداة السهم نفسه. يتفادى الحارس اختيار أول سهم من سطر يضم أكثر من رمز.
- **الإشارات اللحظية:** النموذج يختار من السياق فلتر `strategy=intraday,status=open` في EGX. الفلتر يقرأ مصدر الإشارات اللحظية المنشورة فقط، ولا يحوّل نتائج المسح لصفقات أو يساوي المصدر المتعذر بقائمة فارغة.
- **تحليل عدة أسهم:** إذا نجحت بعض أدوات القراءة وعادت أخرى بدون بيانات سليمة، تُحفظ النتائج المتحققة مع تسمية الرموز الناقصة. عند فشل الصياغة يرجع ملخّص جزئي مؤرّخ حيث يوجد الدليل، ولا يُحفظ في الكاش على أنه إجابة مكتملة.

اختبارات التراجع: `api/tests/test_chat_dec21_evidence.py`، `api/tests/test_market_events_2026_12_11.py`، ومسار `test_trial_answer_outcome.py`. مجموعة 37 اختبارًا مركّزًا نجحت محليًا على Windows بمزود وبيانات وهميين ومع حجب اتصالات الاختبار الخارجية. تحقق الصحة المعمارية وتجميع Python وملف مزامنة HF من خلال `scripts/verify_chat_invariants.py`. النتيجة النهائية للبوابة المعزولة: 402 اختبارًا ناجحًا، تجميع 54 ملفًا، وتحقق واردات 27 وحدة في ملف مزامنة HF. كشفت الجولة الأولى عطلًا في تسجيل انقطاع TradingView؛ أُصلح وثبت اختبار الرجوع للسعر المحفوظ من دون اعتباره لحظيًا.

لم تُشغّل محادثات إنتاجية، ولم تُنشر تغيرات أو يُعدّل مخطط قاعدة البيانات. مراجعة حداثة الإفصاحات، والتحقق الحي من FWRY، وقياس أثر المراجعة الإضافية على الزمن والتكلفة تحتاج بيانات فعلية منفصلة بعد اعتماد الإصدار.

## Follow-up implementation and live-provider verification

- Synced origin/main through a78fd17c, preserved new valuation/disclosure changes. Resolved logger-only merge conflict and added missing valuation_provenance.py to HF manifest.
- IEEC incident: persisted turns used only get_news/get_disclosures; those source records contain headlines, not a 10.48 quote. This establishes unsupported quote synthesis, not a proven bad quote-provider row. Exact internal origin of the invented number cannot be reconstructed from stored metadata.
- Added evidence-scope instructions after news/disclosure batches: quote/technical claims require a current exact-symbol stock tool; empty records mean absence from this platform only.
- Found reproducible multi-stock failure: prompt alias extraction rejected ATLC when GDWA/ASPI were recognized. Removed that gate from stock and levels dispatch; model selects entities. Strengthened result validation to reject any extra unrequested ticker, not just entirely disjoint batches.
- Live model + production data through local runtime: original IEEC question, bare IEEC, and repeated capital-increase question completed with 0.614 dated 2026-12-21 or no unrequested quote. Follow-up retest qualified absent disclosure to platform data.
- Live original three-stock question initially reproduced ATLC rejection; after repair completed GDWA 0.491, ASPI 0.308, ATLC 4.92. This call took 28.38s; latency remains a limitation. A sweeping weak-volume sentence included ATLC 1.17x and should be interpreted per stock, not as a validated universal claim.
- Live OTE COMI returned dated swing anchors; live intraday question retrieved published signals and dated them December 20, explicitly distinguishing closed session from active signal. These are live-provider local-runtime checks, not a browser/production deployment acceptance claim.
- Regression: 44 merged-change focused tests and 2 entity dispatch/data isolation tests passed. Full invariant gate required before publication.
