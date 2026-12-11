# إصلاح استراتيجيات السكانر — 10 ديسمبر 2026

> **مرجع سابق أساسي:** [`docs/scanner-signal-integrity-2026-12-09.md`](scanner-signal-integrity-2026-12-09.md)
> — ثبّت تأخير مزود TradingView (15 دقيقة)، سقف الدخول `+0.5%`، فلتر «≤ +1% من الافتتاح»
> لـ`volume_surge`/`breakout`، ووضع `runner` لـ`rsi_oversold`.
>
> **هذه الوثيقة تكملة له:** تعالج الضعف المتبقي في `breakout` و`volume_surge` بعد تلك
> الفلاتر، بإضافة **سقف بُعد سعر الإشارة عن EMA20**.

## لماذا هذا التغيير
بعد فلتر الوثيقة السابقة، ظل الأداء الصافي (بعد `SLIPPAGE_PCT = 0.5`) قريباً من التعادل:

| النوع | n | متوسط صافي | Win% | PF |
|---|---|---|---|---|
| `breakout` | 55 | **−0.56%** | 34.5% | **0.75** |
| `volume_surge` | 76 | **−0.00%** | 42.1% | **1.00** |
| `rsi_oversold` | 38 | **+0.53%** | 55.3% | **1.49** |
| **الإجمالي** | 169 | **−0.07%** | 42.6% | **0.96** |

## البيانات والمنهج
- **169 إشارة مقفولة ومُسلَّمة** من `bot_states.scanner_alerts` (2026-11-01 → 2026-12-03)،
  مستثنى منها `delivered=false` و`kpi_counted=false`.
- العائد: `net_return_pct` (بعد 0.5% slippage).
- الميزات محسوبة **بشكل سببي**: `signal_price` (معروف وقت الإشارة) مقابل **مؤشرات اليوم
  السابق فقط** (`ema20`, `bb_upper`, `rsi`, `r_vol`, `turnover`, `ret5`).
  تم استبعاد بيانات يوم الإشارة نفسه لمنع look-ahead.
- تقسيم زمني: تدريب حتى 2026-11-20، واختبار بعده (عينة صغيرة جداً — انظر القيود).

## النتيجة الأساسية
أقوى فاصل سببي كان **بُعد سعر الإشارة عن EMA20**: الإشارات الممتدة فوق المتوسط تفقد
الميزة. لذلك:

| النوع | قبل | بعد كاب EMA20 |
|---|---|---|
| `breakout` | n=55, avg −0.56%, win 34.5%, PF **0.75** | n=23, avg **+1.06%**, win 56.5%, PF **1.65** |
| `volume_surge` | n=76, avg −0.00%, win 42.1%, PF **1.00** | n=35, avg **+0.80%**, win 51.4%, PF **1.65** |
| `rsi_oversold` | n=38, avg +0.53%, win 55.3%, PF **1.49** | بدون تغيير |
| **الإجمالي** | n=169, avg **−0.07%**, win 42.6%, PF **0.96** | n=96, avg **+0.75%**, win 54.2%, PF **1.59** |

## التغيير في الكود
في [`api/scanner_alerts_engine.py`](../api/scanner_alerts_engine.py):

```python
MAX_DIST_FROM_EMA20_PCT_VOL = 5.0   # كان 12.0 مشترك
MAX_DIST_FROM_EMA20_PCT_BO  = 8.0   # كان 12.0 مشترك
```

- `volume_surge`: يرفض الإشارة إذا كان السعر أعلى من `EMA20 × 1.05`.
- `breakout`: يرفض الإشارة إذا كان السعر أعلى من `EMA20 × 1.08`.
- `rsi_oversold`: لم يتغير (يعمل أسفل EMA20 أصلاً).
- لم تتغير: فلاتر RSI، السيولة، `dist_from_open`، وايكوف، حد المجلس، أو ملفات التعريف.

## علاقة الأرقام بالوثيقة السابقة (مهم للمراجعين)
- الوثيقة السابقة قاست **177 إشارة** قبل فلتر «≤ +1% من الافتتاح» وقبل إصلاح سجل
  التسليم، وظهر فيها `volume_surge` +0.66%/PF 1.49 و`breakout` −0.04%/PF 0.98.
- الأرقام الرسمية الحالية بعد إصلاح التاريخ والفلتر هي **169 إشارة** وPF صافي **0.96**
  (كما في `signals_kpis`). هذا التحليل يبدأ من هذه الـ169، وليس من جدول الـ177.
- الفلتر الجديد **مكمّل** لفلتر «≤ +1% من الافتتاح»، وليس بديلاً عنه. الاثنان يعملان معاً.
- وضع `runner` لـ`rsi_oversold` (في الوثيقة السابقة) لم يُمس.

## القيود (يجب ذكرها في أي مراجعة)
1. **العتبات اختيرت على نفس العينة** (in-sample). النتيجة فرضية تحتاج **forward test**
   قبل اعتبارها مؤكدة.
2. الشريحة بعد 2026-11-20 كانت **7 إشارات فقط** وسالبة (PF 0.21) لأن السوق تحول إلى
   **bear** (`reject_buys=True`). السكانر يعطّل `volume_surge`/`breakout` في الـbear عبر
   `market_downtrend`، لكن رصد التحول قد يتأخر حتى تحديث `market_status_Egypt`.
3. حجم العينة شهر فعلي واحد (159 إشارة في نوفمبر)، ولا يوجد سجل تاريخي لميزات اللقطة
   اللحظية (intraday snapshot) لتقييم أدق.
4. الأرقام تقيس الإشارات المُسلَّمة فقط، وليست كل الإشارات المولَّدة.

## دليل مراجعة للاجينتس (Review checklist)
1. اقرأ هذه الوثيقة + [`scanner-signal-integrity-2026-12-09.md`](scanner-signal-integrity-2026-12-09.md).
2. راجع الثوابت في `api/scanner_alerts_engine.py`:
   - `MAX_DIST_FROM_EMA20_PCT_VOL`
   - `MAX_DIST_FROM_EMA20_PCT_BO`
   - `SLIPPAGE_PCT`, `MAX_DISTANCE_FROM_OPEN_PCT`, `SCANNER_PROFILES`, `EXIT_MODE_BY_TYPE`
3. تأكد أن التغيير ما زال **قابلاً للقياس**: أي تعديل جديد يجب أن يُقاس على الإشارات
   المُسلَّمة بصافي العائد، ويُوثّق قبل/بعد + حجم العينة.
4. لا تغيّر `rsi_oversold` أو `runner` بدون قياس منفصل.
5. شغّل الاختبارات (أدناه) وبوابة العقود إن كان التغيير يمس الشات أيضاً.

### أوامر التحقق
```bash
python -m py_compile api/scanner_alerts_engine.py
python -m pytest api/tests -k scanner -q
python -m pytest api/tests/test_scanner_strategy_filters_2026_12_10.py -q
python scripts/verify_chat_invariants.py   # فقط إذا مُسّ الشات
```

### الرجوع (Rollback)
إعادة القيمتين إلى `12.0` يعيد السلوك السابق فوراً، بدون تغيير بيانات أو واجهة.

## الاختبارات
- ملف جديد: [`api/tests/test_scanner_strategy_filters_2026_12_10.py`](../api/tests/test_scanner_strategy_filters_2026_12_10.py)
  — 6 اختبارات: كاب 5%/8%، قبول ما دون الكاب، وعدم تأثر `rsi_oversold`.
- `pytest api/tests -k scanner` → **45 passed**.
- `pytest api/tests/test_scanner_strategy_filters_2026_12_10.py` → **6 passed**.
- `python scripts/verify_chat_invariants.py` → **253 passed** (لا تأثير على الشات).
- `py_compile` ناجح.

## سجل التغييرات
- **2026-12-10:** إضافة سقف بُعد EMA20 (`volume_surge` 5%، `breakout` 8%) + اختبارات
  + توثيق. لم يُنشر (لا push / لا deploy).
