# تسليم رحلة التجربة والاشتراك إلى Dot

تاريخ العمل 28 ديسمبر 2026 بتوقيت القاهرة. المجلد `E:\stokscan_AI` والمستودع `free1254141/egxbots` والفرع الوحيد `main`. اقرأ هذا الملف و`AGENTS.md` و`api/AGENTS.md` أولًا. ابدأ من أول بند غير مثبت بالدليل، ولا تكرر نشرًا نجح بالفعل.

## آخر نقطة مؤكدة

- الحالة عند كتابة المسودة هي تعديلات محلية قيد التحقق، ولم يكن هناك نشر لهذه الدفعة بعد. راجع سجل التحقق في آخر الملف ثم افحص الحالة الحالية قبل اتخاذ أي إجراء.
- وافق صاحب المشروع صراحة على رفع دفعة واحدة بعد الاختبارات إلى GitHub main وVercel وHF. عرض الشاملة 100 جنيه لأول 30 يومًا للمشترك الجديد **للمراجعة فقط**. لا تفعّله ولا تعدّل أسعار التحصيل أو المؤسسين. لا حملة جديدة، ولا إرسال لعملاء أو دفعة حقيقية ضمن الاختبار.
- نقطة بداية GitHub هي `56f80b003257d4b3fac1b999218a07f7e376f5ee`. آخر إنتاج Vercel الجاهز قبل الدفعة كان `1f7f984b` في 27 ديسمبر والطلبان اللاحقان ملغيان. نقطة بداية HF هي `weeasdwee/AI_BOT` عند `2e60dee6101a8248c919e4e1e685b43630c17474` وحالتها RUNNING.
- على جهاز Windows كانت `.git` للقراءة فقط وHEAD وorigin/main عند `b54bda82`. تمت مزامنة المحتوى من GitHub في الجلسة الماضية. هناك 54 مسارًا ظاهرًا كفروق قديمة، بينها تعليمات محلية أشمل في AGENTS.md. لا تستخدم git add -A أو reset أو stash ولا تنشر الفرق كله. لا تنشئ فرعًا أو worktree أو checkout منفصلًا. افحص `git branch --show-current` و`git -c core.fsmonitor=false status --short --branch` وقارن الملفات بالنسخة البعيدة الفعلية. لو الملفات المحلية غير متاحة اطلب نسخة مجلد العمل أو حزمة التغييرات بدل افتراض وجودها على GitHub.
- سجّل نتائج الاختبارات وعددها وSHA كل هدف على حدة. إذا انقطعت الجلسة بين إنشاء commit وتحديث main تحقّق من رأس main أولًا. لا تعِد رفع نفس التعديلات.

## الأولويات ومعايير القبول

| الترتيب | المهمة والملفات | دليل القبول |
| --- | --- | --- |
| 1 | بدء التجربة في `web/src/components/TelegramOnboardingDialog.tsx` و`TrialWelcomePrompt.tsx` و`GettingStartedCard.tsx` و`web/src/app/layout.tsx` و`web/src/app/profile/` | عرض واحد واضح للمؤهل. الإغلاق خاص بالحساب، مع طريق للعودة. لا بدء عند الدخول ولا إرسال تلقائي. تليجرام اختياري، مع ربط مباشر ونسخ الكود. اختبر فشل الشبكة وتبديل الحساب أثناء الطلب والنقر المزدوج. |
| 2 | أول فائدة وعودة المستخدم في `TrialSuccessModal.tsx` و`ChatWidget.tsx` و`web/src/lib/trial-onboarding.ts` | مسودة سؤال عن سهم أو المحفظة يراجعها المستخدم ويرسلها بنفسه. لا كتابة لمحفظة فعلية، ولا انتقال مسودة أو رابط دعوة لحساب آخر. لا تكرار للعرض عند فتح الشات. |
| 3 | قرب انتهاء التجربة وبعدها في `TrialJourneyCard.tsx` و`web/src/lib/trial-journey.ts` | موعد القاهرة صحيح، القيمة مبنية على استخدام الحساب الفعلي، المستخدم المدفوع مستبعد، ومسموح باستمرار الاستخدام المجاني. لا يوجد polling جديد. |
| 4 | اختيار الباقة في `web/src/app/pricing/PricingClient.tsx` و`TrialPricingGuide.tsx` ومسار `web/src/app/api/user/quota/route.ts` الاحتياطي | الباقة والمدة الصريحتان لهما الأولوية. الشات والمحفظة منفصلان عن VIP. راجع إجمالي السعر قبل EasyKash. اختبر المؤسسين 50 و100، الخليج، الإحالة، تغيير الحساب، الدفع القديم، وإعادة التوجيه بعد تسجيل الدخول. |
| 5 | عرض أول شهر في `docs/first-month-offer-review-2026-12-28.html` و`web/src/lib/__tests__/trial-first-month-offer-simulation.test.ts` | معاينة واختبار معزول فقط. مصر، شامل، شهر واحد، أول اشتراك مدفوع، دون دمج خصومات أو إحالات. 100 لأول 30 يومًا ثم 150 عند التجديد اليدوي. لا استيراد للمعاينة في كود التشغيل. |
| 6 | الرسائل في `api/marketing_lifecycle.py` و`api/routers/marketing.py` | رسالة التفعيل تفتح الويب، الشات يفتح مسودة، المحفظة تفتح التبويب الصحيح. تحقق من التوقيع والوجهات والربط بمعرف الرسالة ومنع التكرار والانسحاب والدفع السابق والحد اليومي وحالة فشل المزوّد. لا تشغّل أي حملة. |
| 7 | مصادر الزيارات في `web/src/lib/attribution.ts` | حفظ فئة المصدر فقط، أولوية UTM وعدم تسريب رابط الإحالة أو استعلام البحث، وغياب المصدر يُسجّل كمجهول. افحص robots وsitemap والوصول عبر Google Search Console عند توفره. لا تعدّل سياسات الزحف أو DNS بناء على تخمين. |
| 8 | قياس التحويل والاحتفاظ | افصل مشاهدة الأسعار ومراجعة الطلب والانتقال للدفع عن دفع مؤكد. لا تعتبر فتح الطلب بيعًا. راجع المعايير أسفل الملف واستخدم قراءات مجمعة فقط. |

## اختبارات محلية قبل أي رفع

شغّل من الجذر في PowerShell. لو في جلسة اختبار جارية، استلم نتيجتها قبل تكرارها. لا تستخدم مفاتيح إنتاج في اختبارات المزوّدين. افحص وجود الملفات الجديدة في مجلد العمل قبل تنفيذ الأوامر.

```powershell
git branch --show-current
git -c core.fsmonitor=false status --short --branch
git -c core.fsmonitor=false log --since="00:00" --name-only -- web/
$env:PYTHONUTF8='1'
$env:PYTHONDONTWRITEBYTECODE='1'
.\venv\Scripts\python.exe -m pytest -q -p no:cacheprovider api/tests/test_trial_delivery.py api/tests/test_marketing_send_window.py api/tests/test_signup_telegram_nudge.py api/tests/test_marketing_router.py tests/test_marketing_emails_compliance.py
Set-Location web
$env:CI='true'
.\node_modules\.bin\jest.cmd --runInBand --runTestsByPath src/components/__tests__/GettingStartedCard.test.tsx src/components/__tests__/TelegramOnboardingDialog.test.tsx src/components/__tests__/TrialWelcomePrompt.test.tsx src/components/__tests__/TrialSuccessModal.test.tsx src/components/__tests__/TrialJourneyCard.test.tsx src/components/__tests__/ChatWidget.test.tsx src/lib/__tests__/trial-onboarding.test.ts src/lib/__tests__/trial-journey.test.ts src/lib/__tests__/pricing-entitlement-refresh.test.tsx src/lib/__tests__/trial-first-month-offer-simulation.test.ts src/lib/__tests__/attribution.test.ts src/lib/__tests__/saudi-pricing.test.ts src/lib/__tests__/founders-offer.test.ts
.\node_modules\.bin\tsc.cmd --noEmit --pretty false
Set-Location ..
git -c core.fsmonitor=false diff --check
```

راجع أي اختبار مساره تغيّر وأضف اختبارات المسار الاحتياطي الموجودة في قائمة الدفعة. لا تتخطَّ خطأ TypeScript. شغّل بناء الإنتاج مرة واحدة بعد اكتمال الواجهة في بيئة البناء المناسبة، وتأكد من READY على Vercel. لو مسّ العمل أي ملف مشمول ببوابة الشات في AGENTS.md، شغّل `python scripts/verify_chat_invariants.py` واشترط PASS قبل نشره. لا تضمّن تغييرات الشات الخلفية القديمة في هذه الدفعة.

## النشر والاسترداد

1. راجع فرق كل ملف من القائمة مع GitHub main. إذا تقدمت النسخة البعيدة راجع التداخل واحفظ العمل الجديد. لا force push. لو .git محمية استخدم موصل GitHub لإنشاء شجرة مبنية على الرأس الصحيح، ثم commit أب واحد، ثم قارن المسارات والمحتوى قبل تحديث main مرة واحدة بشرط تطابق الرأس.
2. تحقق من سجل Git وسجل الإنتاج على Vercel بنفس يوم القاهرة. لو نُشرت الواجهة بالفعل اليوم لا ترفع واجهة ثانية دون استثناء. لا تجمع التعليمات المحلية أو ملفات الأسرار أو ملفات أخرى. لا تطلق إعادة نشر يدويًا لمجرد تحديث الوثائق.
3. مشروع Vercel هو `egxbots`. افحص حالة النشر على SHA الجديد حتى READY أو حالة نهائية، مع فواصل متزايدة. نجاح GitHub وحده غير كافٍ. عند فشل البناء افحص الخطأ المحدد فقط ولا تُعد النشر تلقائيًا.
4. على HF ارفع فقط `api/marketing_lifecycle.py` و`api/routers/marketing.py` في دفعة واحدة بعد اختبارهما. تحقّق من وجودهما و`api/web_origin.py` في manifest، وقارن بالنسخة الحالية أولًا. استخدم مزامنة مقيّدة بالملفين مع شرط parentCommit، ولا ترفع الاختبارات أو الواجهة أو الوثائق. لا يوجد تهجير قاعدة بيانات في هذه الخطة.
5. إذا تعطل إطلاق واحد وثبت نجاح الآخر، لا تكرر الناجح. أوقف أي توسيع للإطلاق، وسجّل الخطأ وراجع استرداد آخر إصدار سليم مع صاحب المشروع. لا تعِد كتابة تاريخ Git.

## التحقق الحي

- افتح `https://egxbots.com/pricing?plan=pro&months=1` في متصفح بعد النشر. تأكد من شهر واحد والشاملة 150 وباقتي الشات وVIP بسعر 100 لكل منهما. اختبر رابط رسالة التسجيل وتسجيل الدخول والعودة، ونسخة هاتف. لا تنشئ طلبًا حقيقيًا.
- تحقّق من HF عند RUNNING ومطابقة بصمة الملفين للإصدار، وحالة صفحة webhook الصحية دون إرسال حدث. لا تختبر بنقرة على رابط متتبّع يخص عميلًا.
- لحساب QA معزول فقط، اختبر المؤهل، التجربة القائمة، آخر يوم، المنتهية، والمدفوع. افحص عزل الحسابات. لو لم تتوفر جلسة QA لا تستخدم حساب عميل ولا تغيّر اشتراك مدير الموقع. دوّن بوضوح ما لم يتسن اختباره.
- احتفظ بفرق واضح بين نجاح البناء، وظهور الواجهة، واستلام رسالة حقيقية، ودفع ناجح، وتحسن تحويل العملاء. لا تدّعِ تحقق أي منها بدليل على الآخر.

## خط أساس القياس

- مقارنة مسجلي 1–20 نوفمبر وديسمبر 2026 خلال أول سبعة أيام لكل حساب، بتوقيت القاهرة، بعد استبعاد الإداريين والحسابات التجريبية. العدد 136 و97. الدفع في الأسبوع الأول 8 و0، وبدء طلب 9 و1.
- التصحيح بعد التحقق من نوع الحدث: فتح صفحة الأسعار الموثق بـ `event_name='page_view'` بلغ 40 و15. أي حدث على مسار الأسعار يعطينا 56 و22 ويشمل فشل تفعيل التجربة. في ديسمبر 5 فقط من أصل 7 لديهم زيارة صفحة مؤكدة وعودة بعد 24 ساعة ورسالة شات. لا تتواصل معهم بدون موافقة مستقلة.
- بعد الإطلاق قارن مجموعتين مكتملتي نافذة القياس. احسب التفعيل من `subscription_trials.started_at` خلال 24 ساعة، والرجوع من مشاهدة صفحة بعد 24 ساعة، وأيام الشات من رسائل المستخدم. افصل أحداث `trial_journey` عن أوامر الشراء المدفوعة. راجع التجديد بدفعة أخرى في يوم مختلف خلال 45 يومًا، واستبعد مدى الحياة وتكرار نفس اليوم عند حساب التجديد الشهري.
- لا تتوفر مقارنة Google مؤكدة أثناء إعداد المسودة. اشتراك GSC Wizard منتهٍ واتصال خدمة Google المحلية فشل. افحص نفس فترتي 1–20 نوفمبر وديسمبر عند عودة الوصول، مع النقرات والظهور والصفحات والأجهزة. التصنيف الجديد للمصدر لا يسترد الماضي.
- التتبع القديم لتقرير الحملات قد يشمل سجلات معلقة أو فاشلة، فلا تعتمد على إجمالي الرسائل وحده. لم يُطلب تعديل SQL للإنتاج أو تشغيل حملات جديدة.

## سجل التحقق

- اختبارات مصدر التسجيل المحلية 32 ناجحة. اختبارات الرسائل الأولية 37 ناجحة حسب وكيل التنفيذ. أول فحص TypeScript وجد أخطاء في اختبارات واجهة قديمة وتم توجيه إصلاحها. فحص الأسعار في المتصفح قبل الدفعة أكد 150 للشاملة. راجع آخر تحديث أدناه قبل المتابعة.

### نتيجة المراجعة قبل النشر

- اجتاز الفرع المرشح 150 اختبار واجهة في 17 مجموعة، و37 اختبار بايثون في 6 ملفات. أعدت تشغيلها مركزيًا ولم أجمع اختبارات الوكلاء المتكررة. نجح فحص TypeScript النهائي بعد تصحيح الاختبارين. راجع بناء Vercel الفعلي عند النشر.
- لإعادة نفس التغطية أضف إلى أمر Jest السابق `src/lib/__tests__/duration-pricing.test.ts src/lib/__tests__/trial-funnel.test.ts src/lib/__tests__/user-quota-trial-history.test.ts src/app/profile/__tests__/ProfileWorkspace.test.tsx` وإلى pytest أضف `tests/test_marketing_tracking.py`. استُخدم عزل شبكة محلي لاختبارات بايثون. التحذيرات عن تعدد ملفات القفل ومكتبة gotrue.
- عولج تبديل الحساب أثناء التفعيل في البروفايل وصفحة التسعير. أُضيف اختبار يمنع تسرب رابط الدعوة السابق، وآخر لحالة اشتراك مصدره trial وحالته active. لا تتعامل مع بدء طلب دفع على أنه تحصيل.
- إذا وجدت هذا الملف في GitHub main فقد رُفعت الدفعة إليه بالفعل. ابحث عن commit بعنوان `Improve explicit trial activation, renewal guidance and email attribution` وتحقق من حالة Vercel عليه. لا تكرر الرفع.
- تعذّر الرفع الأول لـHF. موصل الحساب متاح للقراءة فقط وظهر WinError 10051 عند محاولة الاتصال من البيئة المحلية. نفّذ التالي من جذر المشروع فقط إذا ظل HF على الإصدار القديم وكانت بيئة النشر مخوّلة ولها شبكة. يتوقف الأمر إذا تغيرت بصمة الملفات أو تغيّر رأس HF. تحقق من أن Python يعمل دون الخيار -O. لا تعرض متغيرات البيئة.

```powershell
@'
from scripts.sync_to_hf_space import FILES_TO_SYNC, CommitOperationAdd, HfApi
from pathlib import Path
import os,hashlib,sys
expected={"api/marketing_lifecycle.py":"ba28bdcb86093c0dd1ee620a8e08dcc9e8a61122","api/routers/marketing.py":"454f7b1fcd72b1f72e42191f224828f60dc900c7"}
ops=[]
for p,sha in expected.items():
    b=Path(p).read_bytes().replace(b'\r\n',b'\n')
    if not (p in FILES_TO_SYNC and hashlib.sha1(b'blob '+str(len(b)).encode()+b'\0'+b).hexdigest()==sha): sys.exit('Unexpected file: '+p)
    ops.append(CommitOperationAdd(path_in_repo=p,path_or_fileobj=b))
if not os.getenv('HF_TOKEN'): sys.exit("HF_TOKEN missing")
try:
    api=HfApi(token=os.environ["HF_TOKEN"])
    live=api.space_info("weeasdwee/AI_BOT")
    if live.sha!="2e60dee6101a8248c919e4e1e685b43630c17474": sys.exit("HF has changed. Compare the two blobs before doing anything.")
    info=api.create_commit(repo_id="weeasdwee/AI_BOT",repo_type="space",revision="main",parent_commit="2e60dee6101a8248c919e4e1e685b43630c17474",operations=ops,commit_message="Improve trial email journey and signed click attribution")
    print("HF revision", info.oid)
except Exception as e:
    print("HF sync failed",type(e).__name__,getattr(getattr(e,"response",None),"status_code",None))
    sys.exit(1)
'@ | .\venv\Scripts\python.exe -X utf8 -B -
```

### قائمة ملفات المراجعة والرفع الحصرية

- `docs/dot-trial-conversion-handoff-2026-12-28.md`
- `docs/first-month-offer-review-2026-12-28.html`
- `web/src/app/pricing/TrialPricingGuide.tsx`
- `web/src/lib/__tests__/trial-first-month-offer-simulation.test.ts`
- `web/src/lib/__tests__/user-quota-trial-history.test.ts`
- `api/marketing_lifecycle.py`
- `api/routers/marketing.py`
- `api/tests/test_marketing_router.py`
- `api/tests/test_signup_telegram_nudge.py`
- `tests/test_marketing_emails_compliance.py`
- `web/src/app/api/user/quota/route.ts`
- `web/src/app/layout.tsx`
- `web/src/app/pricing/PricingClient.tsx`
- `web/src/app/profile/components/PlanQuotaCard.tsx`
- `web/src/app/profile/page.tsx`
- `web/src/components/ChatWidget.tsx`
- `web/src/components/GettingStartedCard.tsx`
- `web/src/components/TelegramOnboardingDialog.tsx`
- `web/src/components/TrialJourneyCard.tsx`
- `web/src/components/TrialSuccessModal.tsx`
- `web/src/components/TrialWelcomePrompt.tsx`
- `web/src/components/__tests__/ChatWidget.test.tsx`
- `web/src/components/__tests__/GettingStartedCard.test.tsx`
- `web/src/components/__tests__/TelegramOnboardingDialog.test.tsx`
- `web/src/components/__tests__/TrialJourneyCard.test.tsx`
- `web/src/components/__tests__/TrialSuccessModal.test.tsx`
- `web/src/components/__tests__/TrialWelcomePrompt.test.tsx`
- `web/src/lib/__tests__/attribution.test.ts`
- `web/src/lib/__tests__/pricing-entitlement-refresh.test.tsx`
- `web/src/lib/__tests__/trial-journey.test.ts`
- `web/src/lib/attribution.ts`
- `web/src/lib/trial-journey.ts`
- `web/src/lib/trial-onboarding.ts`

### تحديث بعد دمج دفعة SEO

- نُشرت دفعة SEO مستقلة عند 02:21 بتوقيت القاهرة يوم 28 ديسمبر على `f2213d38a1d67f4b9185c2e762b07c2df9bae32b`. وافق صاحب المشروع على استثناء صريح للدفعة الثانية يوم 28 بعد الاختبار. لا يمتد الاستثناء إلى أي دفعة ثالثة.
- أُدخلت الملفات الخمسة للنسخة الجديدة محليًا. يتضمن layout تغيير موضع مكوّن التجربة فقط فوق نسخة SEO. أعدنا التأكد من نجاح الاختبارات الـ150 وTypeScript بعد الدمج. ابْنِ شجرة Git فوق `f2213d38` وليس النسخة السابقة. تحقّق من عدم شمول أي مسار خارج الـ33 المذكورة.
- إذا كنت تقرأ هذا الملف من GitHub، ابدأ بفحص Vercel والإصدار الحي لـHF قبل أي تغيير. إذا كان HF ما زال على `2e60dee6` فرفع الملفين هو الخطوة المتبقية ذات الأولوية بعد التأكد من صلاحية الكتابة.

### مراجعة Sol — 28 ديسمبر 2026 (بعد نشر الواجهة)

- دفعة التجربة ذات الـ33 مسارًا موجودة بالفعل على main في `4b212fefd8edb1e85b1c87077e0d76b56135ce4e`؛ الرأس `89bfb5d799f7224a51a588270f1e0adfe2e1b1e9` تغيّر ب18 مسار SEO غير متداخلة. النشر READY في Vercel؛ صفحة الأسعار الحية للشهر تعرض الشاملة 150 والشات وVIP كل منهما 100. عرض الـ100 لأول شهر للمشترك الجديد ما زال للمراجعة فقط. اختبار رحلة الحساب الحية لم يتوفر دون جلسة QA معزولة.
- اختبارات الواجهة المعزولة: 150/150 في 17 مجموعة، وTypeScript ناجح. اختبارات بايثون الأصلية الستة: 37 دالة ناجحة عبر مشغّل معزول ببدائل DB/مزوّد واتصال ASGI داخلي. إعادة التشغيل بـpytest الفعلي غير متاحة في البيئة الحالية؛ لا يُعامل المشغّل البديل كاختبار تكامل.
- HF عند الفحص `2e60dee6101a8248c919e4e1e685b43630c17474` RUNNING، والملفان لا يزالان على بصمتي ما قبل الدفعة. ملف `api/web_origin.py` مطابق وموجود في manifest. لا تكرر نشر الواجهة؛ HF لم يُنشر أثناء المراجعة.
- أثبت اختبار معزول أن الدفع أو الانسحاب أثناء حجز سجل الرسالة يؤدي إلى إرسال في المسار القديم والجديد. مرشح محلي منفصل يعيد فحص الأهلية والدفع والانسحاب والوقت بعد الحجز وقبل استدعاء المزوّد، ويحفظ عدم الإرسال على أنه `cancelled` مع السبب (أو يبقي `pending` إن فشل الحفظ). ثمانية اختبارات سباق إضافية + 37 الأصلية = 45 ناجحة في المشغّل المعزول. لا إعادة إرسال تلقائية، ولا تعديل قاعدة بيانات، ولا تشغيل حملة. التغيير بعد آخر قراءة أو أثناء طلب مزوّد الإرسال ليس مضمون المنع دون تنسيق ذري/مشترك مع عمليات الدفع والانسحاب. حجز الحصة يبقى محافظًا؛ تقرير الحملات القديم يحسب كل السجلات بدل المرسلة فقط، بخلاف تقرير مسار التجربة الذي يرشّح `status='sent'`. هذا يحتاج تصحيح قياس منفصل وليس جزءًا من المرشح.
