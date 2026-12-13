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
- **2026-12-13:** إصلاح تعارض فلتر الافتتاح وترقية السكانر السعودي للرصد الحي كل 5 دقائق:
  - **سبب التعديل (EGX):** شرط `MAX_DISTANCE_FROM_OPEN_PCT = 1.0` كان يتعارض رياضياً مع شرط صعود `volume_surge` (`>= +1.5%`) و`breakout` (`>= +2.2%`) للأسهم التي تفتح قرب إغلاق أمس بدون فجوة (Gap Up).
  - **القياس السببي بعد تطبيق سقوف `EMA20` (`5%` للسيولة / `8%` للاختراق) على `168/169` إشارة مُسلَّمة (صافي بعد `SLIPPAGE_PCT = 0.5`، بيانات `EMA20` من اليوم السابق و`open` من يوم الإشارة فقط، in-sample):**
    - `open <= 1.0%`: `volume_surge` (`n=12`, avg `-0.18%`, win `33.3%`, PF `0.88`)، `breakout` (`n=5`, avg `+2.61%`, win `80.0%`, PF `4.28`)، إجمالي الزخم (`n=17`, avg `+0.64%`, PF `1.49`)، الإجمالي مع `rsi_oversold` (`n=55`, avg `+0.56%`, PF `1.49`).
    - **`open <= 2.5%` (`MAX_DISTANCE_FROM_OPEN_PCT = 2.5`):** `volume_surge` تحوّل للربحية (`n=19`, avg `+0.45%`, win `42.1%`, PF `1.37`)، `breakout` حافظ على (`n=5`, avg `+2.61%`, win `80.0%`, PF `4.28`) مع السماح للأسهم غير المفتوحة بفجوة في نطاق `+2.2%..+2.5%`، إجمالي الزخم ارتفع `+41%` عدداً (`n=24`, avg `+0.90%`, win `50.0%`, PF `1.80`)، والإجمالي الكلي (`n=62`, avg `+0.67%`, win `53.2%`, PF `1.61`)، مع البقاء دون عتبة الامتداد (`EXTENDED_FROM_OPEN_PCT = 3.0%`) وبدون أي مساس بـ `rsi_oversold` (`n=38`, avg `+0.53%`, PF `1.49`) أو وضع `runner`.
    - *قيد العينة:* العتبة مقاسة على نفس العينة التاريخية (`in-sample`) وتحتاج متابعة أمامية عبر `signals_kpis`.
  - **الترقية السعودية (`TADAWUL`):**
    - تقليص دورية الفحص في [`api/scanner_alerts_scheduler.py`](../api/scanner_alerts_scheduler.py) من 15 دقيقة إلى **5 دقائق** (`SAUDI_SCAN_INTERVAL_SECONDS = 300`, `SAUDI_SCAN_COOLDOWN_SECONDS = 240`).
    - تفعيل التغذية الحية الجماعية من TradingView (`Query().set_markets("ksa")`, `delayed_streaming_900`) مع **Bayesian intraday volume pacing** (`resolve_intraday_r_vol(..., exchange="TADAWUL")`) في [`api/saudi_scanner_alerts_engine.py`](../api/saudi_scanner_alerts_engine.py)، واستخدام `sync_saudi_daily_prices` كمسار احتياطي فقط عند غياب التغطية الحية.
