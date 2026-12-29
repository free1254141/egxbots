"""
api/agentic_chat/tools_schema.py
OpenAI/DeepSeek compatible tool schemas for the dual-market (EGX & Saudi TASI) agentic financial chatbot.
"""

from typing import List, Dict, Any

_MARKET_PARAM_SCHEMA: Dict[str, Any] = {
    "type": "string",
    "description": (
        "كود البورصة/السوق المطلوب: مثل 'EGX' (مصر)، 'TASI' (السعودية)، 'QSE' (قطر)، 'DFM' (دبي)، 'ADX' (أبوظبي)، 'KSE' (الكويت) "
        "أو أي بورصة مضافة في قاعدة البيانات. اتركه فارغاً لاستخدام السوق النشط أو التوجيه التلقائي حسب الرموز."
    ),
}

_FOLLOWUP_PARAM_SCHEMA: Dict[str, Any] = {
    "type": "boolean",
    "description": (
        "إلزامي: اضبطه على true إذا كان السؤال تساؤل متابعة مرتبطاً بالحوار السابق، أو يتضمن تصحيحاً من المستخدم («لم تفهمني»)، "
        "أو يفرض شروطاً/فلاتر خاصة غير ممثلة في معاملات الأداة (مثل: أسهم خارج المقصورة OTC، أو نطاق سعري محدد، أو استبعاد قيود غير مدعومة). "
        "اضبطه على false فقط إذا كان المستخدم يطلب تحليلاً أو مستويات أو ترشيحات أو مسحاً أو أخباراً أو مقارنة قياسية عامة ومستقلة تماماً."
    ),
}

AGENTIC_TOOLS_SCHEMA: List[Dict[str, Any]] = [
    {"type": "function", "function": {
        "name": "manage_goal",
        "description": "حفظ أو متابعة هدف مالي شخصي قابل للقياس. لا تنفذ هذه الأداة أي شراء أو بيع. إنشاء الهدف يتطلب هدفاً رقمياً وموعد انتهاء صريحين من المستخدم. الأنواع المتاحة تقليل عدد مراكز المحفظة أو رفع حد السيولة المسجلة.",
        "parameters": {"type": "object", "properties": {
            "operation": {"type": "string", "enum": ["list", "create", "evaluate", "history", "replan", "pause", "resume", "cancel"]},
            "goal_id": {"type": "string", "description": "معرف الهدف المطلوب تقييمه أو إيقافه"},
            "kind": {"type": "string", "enum": ["portfolio_position_count", "portfolio_cash_floor"]},
            "title": {"type": "string"}, "target": {"type": "number"},
            "deadline": {"type": "string", "description": "تاريخ انتهاء الهدف YYYY-MM-DD"},
            "plan_summary": {"type": "string", "description": "خطوات متابعة قابلة للقياس دون تداول آلي"},
            "reason": {"type": "string", "description": "سبب تغيير الخطة المرتبط بقياس التقدم"}
        }, "required": ["operation"]}
    }},
    {
        "type": "function",
        "function": {
            "name": "get_price_history",
            "description": "جلب أعلى وأدنى سعر يومي وتواريخ حدوثهما خلال فترة يحددها المستخدم لسهم أو قائمة أسهم، من جدول أسعار البورصة التاريخي. استدعها للسؤال عن قمة أو قاع بين تاريخين؛ لقطة get_stock الحالية لا تكفي. عند طلب متوسط إغلاق آخر N جلسات اضبط last_sessions=N بدلاً من تخمين نطاق تقويمي أو استخدام EMA. الأداة تحسب average_close لعدد مكتمل فقط. high_low_range_pct مدى غير زمني؛ max_close_drawdown_pct أكبر تراجع زمني محسوب من الإغلاقات فقط. OTE uses dated, opposite daily local pivots with a confirming bar on each side. If ote is null, say the requested period has no verified daily swing pair; never substitute support/resistance or present the daily range as an intraday swing.",
            "parameters": {
                "type": "object",
                "properties": {
                    "symbols": {"type": "array", "items": {"type": "string"}},
                    "start_date": {"type": "string", "description": "بداية الفترة YYYY-MM-DD مع end_date فقط، لا تستخدمها مع last_sessions"},
                    "end_date": {"type": "string", "description": "نهاية الفترة YYYY-MM-DD شاملة (اختيارية مع last_sessions)"},
                    "last_sessions": {"type": "integer", "minimum": 1, "maximum": 250,
                                      "description": "عدد الجلسات اليومية المسجلة لحساب متوسط إغلاقاتها، دون إغلاق اليوم إن لم يكن مثبتاً"},
                    "market": dict(_MARKET_PARAM_SCHEMA),
                    "is_contextual_followup": dict(_FOLLOWUP_PARAM_SCHEMA),
                },
                "required": ["symbols", "is_contextual_followup"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_market_sma_screen",
            "description": "مسح السوق فوق أو تحت متوسط الإغلاق الحسابي SMA لآخر N جلسة. حدّد الاتجاه وعدد الجلسات. لا تضف شروطا مالية إلا بطلب المستخدم. للشركات القوية الرابحة استخدم financial_score_min=80 وprofitable=true ما لم يحدد غير ذلك.",
            "parameters": {
                "type": "object",
                "properties": {
                    "market": dict(_MARKET_PARAM_SCHEMA),
                    "sort_by": {"type": "string", "enum": ["financial_score", "gap_ascending"], "description": "gap_ascending sorts furthest below SMA first. Carry ordering and limit across follow-ups."},
                    "index": {"type": "string", "enum": ["EGX30"], "description": "Restrict to official EGX30 constituents. Never infer membership from memory."},
                    "start_date": {"type": "string", "description": "Optional YYYY-MM-DD earliest permitted session, retain the requested N-session SMA."},
                    "end_date": {"type": "string", "description": "Optional YYYY-MM-DD latest completed session. Calculate last N sessions ending at this date, not highs/lows."},
                    "direction": {"type": "string", "enum": ["above", "below"], "description": "فوق above، تحت below، احفظ الاتجاه في المتابعة"},
                    "profitable": {"type": "boolean", "description": "شرط صافي الربح وربحية السهم موجبين فقط بطلب المستخدم، الافتراضي false"},
                    "moving_average_sessions": {"type": "integer", "minimum": 2, "maximum": 250, "description": "عدد جلسات المتوسط الحسابي المطلوب؛ 25 إن كان الطلب 25 جلسة"},
                    "financial_score_min": {"type": "number", "minimum": 0, "maximum": 100, "description": "اختياري للقوة المالية فقط. احذف الحقل في المسح السعري"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 100, "description": "عدد أمثلة الملخص؛ الجدول المرفق يشمل كل المطابقات"},
                    "is_contextual_followup": dict(_FOLLOWUP_PARAM_SCHEMA),
                },
                "required": ["moving_average_sessions", "direction", "is_contextual_followup"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_stocks",
            "description": (
                "بحث سريع ومباشر في قاعدة بيانات المنصة عن الرمز الرسمي والاسم العربي والإنجليزي لأي شركة أو قائمة أسهم "
                "(EGX، تداول السعودية، قطر، دبي، أبوظبي). استدعِ هذه الأداة فوراً عندما يذكر المستخدم أسماء شركات عربية، ألقاباً دارجة، "
                "أو قائمة أسهم غير متأكد من أكوادها، ولا تخمّن أي كود سهم من الذاكرة أبداً."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "queries": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "قائمة بأسماء الشركات أو الكلمات البحثية مثل ['اسكندرية زيوت', 'فتنس برايم', 'بنك أبوظبي', 'بورتلاند طرة']",
                    },
                    "market": dict(_MARKET_PARAM_SCHEMA),
                },
                "required": ["queries"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_stock",
            "description": (
                "جلب أحدث سعر ومؤشرات فنية وأسماء الشركات والتقييم الفني والبيانات الأساسية لسهم أو قائمة أسهم "
                "في البورصة المصرية (EGX، ج.م) أو السوق السعودي تداول (TASI، ر.س) أو كليهما معاً. "
                "يتم التوجيه تلقائياً حسب رمز السهم (أحرف مثل COMI/FWRY لمصر، أو 4 أرقام مثل 2222/1120 للسعودية) أو الاسم العربي (أرامكو، الراجحي، فوري)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "symbols": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "قائمة بأكواد أو أسماء الأسهم مثل ['FWRY', 'COMI', '2222', '1120'] أو ['أرامكو', 'الراجحي', 'فوري']",
                    },
                    "market": dict(_MARKET_PARAM_SCHEMA),
                    "is_contextual_followup": dict(_FOLLOWUP_PARAM_SCHEMA),
                },
                "required": ["symbols", "is_contextual_followup"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_stock_levels",
            "description": (
                "جلب مستويات الدعم والمقاومة الأولى والثانية ومناطق الدخول المقترحة ووقف الخسارة (Stop Loss) "
                "والمستهدفات الفنية وجني الأرباح (Take Profit) لسهم معين أو قائمة أسهم في السوق المصري (EGX) أو السعودي (TASI)، "
                "مع فحص وجود توصية شراء مفتوحة."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "symbols": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "قائمة بأكواد الأسهم مثل ['FWRY', 'COMI', '2222', '1120']",
                    },
                    "market": dict(_MARKET_PARAM_SCHEMA),
                    "is_contextual_followup": dict(_FOLLOWUP_PARAM_SCHEMA),
                },
                "required": ["symbols", "is_contextual_followup"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_market",
            "description": (
                "جلب حالة السوق الكاملة: في البورصة المصرية (EGX30، سيولة السوق، الصاعد والهابط) "
                "أو في السوق السعودي تداول (مؤشر TASI، اتساع السوق، وأعلى الأسهم صعوداً وهبوطاً بالريال السعودي ر.س)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "market": dict(_MARKET_PARAM_SCHEMA),
                    "is_contextual_followup": dict(_FOLLOWUP_PARAM_SCHEMA),
                },
                "required": ["is_contextual_followup"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_recommendations",
            "description": (
                "جلب إشارات وتوصيات الشراء الصادرة رسمياً من خوارزميات المنصة في السوق المصري (EGX) أو السعودي (TASI)، "
                "تشمل صفقات السوينغ والإشارات اللحظية. يدعم فلترة الشريعة عبر sharia_only واختيار السوق عبر market. "
                "استدعِ هذه الأداة حتماً عند سؤال المستخدم عن ترشيح سهم أو مضاربة أو فرص شراء أو إشارات اليوم. "
                "لطلب الإشارات اللحظية المفتوحة من السياق اختر strategy=intraday وstatus=open واعرض فقط النوع المطلوب من النتيجة، "
                "ولا ترسل symbols إلا إذا طلب المستخدم حصرها. غياب الإشارات لا يحوّل نتائج المسح إلى توصيات."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "status": {
                        "type": "string",
                        "enum": ["open", "closed", "all"],
                        "description": "حالة التوصية: open للمفتوحة، closed للمغلقة، all للكل",
                    },
                    "strategy": {
                        "type": "string",
                        "enum": ["all", "intraday"],
                        "description": "intraday للإشارات اللحظية المنشورة والنشطة فقط في EGX مع status=open؛ all لباقي التوصيات.",
                    },
                    "timeframe": {
                        "type": "string",
                        "enum": ["this_week", "last_week", "this_month", "last_month", "last_30_days", "all"],
                        "description": "الفترة الزمنية المطلوبة",
                    },
                    "symbols": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "رموز الأسهم لتصفية توصياتها",
                    },
                    "sharia_only": {
                        "type": "boolean",
                        "description": "تصفية حصرية للأسهم المتوافقة مع الشريعة الإسلامية",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "الحد الأقصى للتوصيات المعروضة",
                    },
                    "market": dict(_MARKET_PARAM_SCHEMA),
                    "is_contextual_followup": dict(_FOLLOWUP_PARAM_SCHEMA),
                },
                "required": ["is_contextual_followup"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_technical_scan",
            "description": (
                "مسح فني للسوق واستخراج أفضل الأسهم بناءً على معايير فنية محددة (أقوى زخم وسيولة، ذروة البيع RSI، "
                "اختراق حجم، التقاطع الذهبي MACD، إلخ) في البورصة المصرية (EGX) أو السوق السعودي تداول (TASI). "
                "يدعم فلترة الشريعة عبر sharia_only وتحديد السوق عبر market."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "preset": {
                        "type": "string",
                        "enum": ["momentum_and_volume", "top_gainers", "top_losers", "rsi_oversold", "macd_cross", "smart_money_flow"],
                        "description": "قالب المسح الفني المطلوب",
                    },
                    "sharia_only": {
                        "type": "boolean",
                        "description": "تصفية حصرية للأسهم المتوافقة مع الشريعة",
                    },
                    "market": dict(_MARKET_PARAM_SCHEMA),
                    "is_contextual_followup": dict(_FOLLOWUP_PARAM_SCHEMA),
                },
                "required": ["preset", "is_contextual_followup"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_accumulation_stocks",
            "description": (
                "جلب الأسهم التي تمر بمرحلة تجميع مؤسسي وفق منهجية وايكوف (Wyckoff Accumulation) وتدفق سيولة ذكية (CMF / Volume) "
                "في البورصة المصرية (EGX) أو السوق السعودي (TASI). يدعم فلترة الشريعة وتحديد السوق عبر market."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "sharia_only": {
                        "type": "boolean",
                        "description": "تصفية حصرية للأسهم المتوافقة مع الشريعة",
                    },
                    "market": dict(_MARKET_PARAM_SCHEMA),
                    "is_contextual_followup": dict(_FOLLOWUP_PARAM_SCHEMA),
                },
                "required": ["is_contextual_followup"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_news",
            "description": (
                "جلب عناوين الأخبار الجوهرية الموثقة والإفصاحات الحديثة لسهم محدد أو لأخبار السوق العامة في EGX أو TASI."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "symbols": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "أكواد الأسهم المطلوبة، أو اتركها فارغة لأخبار السوق العامة",
                    },
                    "market": dict(_MARKET_PARAM_SCHEMA),
                    "is_contextual_followup": dict(_FOLLOWUP_PARAM_SCHEMA),
                },
                "required": ["is_contextual_followup"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_comparison",
            "description": (
                "مقارنة فنية مباشرة بين سهمين أو أكثر من حيث السعر، العملة، الزخم (RSI)، السيولة، والدعم والمقاومة — "
                "تأكد من comparison_ready وتاريخ كل سهم. price_type=provider_snapshot يعني سعر مزود قد يتأخر؛ quote_fetched_at وقت الجلب وليس الصفقة، والمؤشرات بتاريخ technical_date. لا ترتّب أسعار عملات مختلفة ولا تستنتج المخاطر الإجمالية من مسافة وقف الخسارة وحدها. يدعم المقارنة داخل نفس السوق أو بين السوقين معاً (مثل ['2222', 'COMI'] أو ['2222', '1120'] أو ['ETEL', 'COMI'])."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "symbols": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "أكواد أو أسماء الأسهم المراد مقارنتها، مثل ['2222', 'COMI'] أو ['1120', '2010'] أو ['ETEL', 'COMI']",
                    },
                    "is_contextual_followup": dict(_FOLLOWUP_PARAM_SCHEMA),
                },
                "required": ["symbols", "is_contextual_followup"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_fair_value",
            "description": (
                "حساب واستخراج السعر العادل ومؤشر الرخص لسهم أو أكثر في البورصة المصرية (ج.م) أو السوق السعودي تداول (ر.س)، "
                "أو استخراج أرخص الأسهم المقومة بأقل من قيمتها العادلة في السوق المحدد."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "symbols": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "قائمة بأكواد الأسهم مثل ['COMI', 'FWRY'] أو ['2222', '1120']",
                    },
                    "mode": {
                        "type": "string",
                        "enum": ["screen_undervalued", "screen_overvalued", "specific_stocks"],
                        "description": "وضع الفحص: screen_undervalued لأرخص الأسهم في السوق، screen_overvalued للمتضخمة، أو specific_stocks لأسهم محددة",
                    },
                    "sharia_only": {
                        "type": "boolean",
                        "description": "تصفية حصرية لأسهم الشريعة",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "الحد الأقصى لعدد النتائج",
                    },
                    "market": dict(_MARKET_PARAM_SCHEMA),
                    "is_contextual_followup": dict(_FOLLOWUP_PARAM_SCHEMA),
                },
                "required": ["is_contextual_followup"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_sharia_cleanser",
            "description": (
                "فحص التوافق الشرعي للأسهم (مؤشر EGX33 Shariah للبورصة المصرية، وحاسبة التطهير والزكاة للسوق المصري والسوق السعودي تداول)، "
                "وحساب مبلغ تطهير الكوبونات والتوزيعات النقدية وزكاة الأسهم بالعملة المناسبة (ج.م أو ر.س)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {
                        "type": "string",
                        "description": "كود السهم مثل ABUK أو COMI (مصر) أو 2222 أو 1120 (السعودية)",
                    },
                    "shares_count": {
                        "type": "number",
                        "description": "عدد الأسهم (لو لم يذكره المستخدم استخدم 1000 كمثال واذكر ذلك)",
                    },
                    "coupon_per_share": {
                        "type": "number",
                        "description": "اتركه فارغاً إن لم يذكره المستخدم (سيُستخدم الكوبون القادم المسجل إن وجد)",
                    },
                    "purification_rate_pct": {
                        "type": "number",
                        "description": "نسبة التطهير % — اتركها فارغة إن لم يذكرها المستخدم؛ لا تفترض قيمة",
                    },
                    "market": dict(_MARKET_PARAM_SCHEMA),
                },
                "required": ["symbol"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_price_traps",
            "description": (
                "كاشف المصائد السعرية والانعكاسات الحية بعد إغلاق الجلسة في السوق المصري (EGX) أو السوق السعودي (TASI): "
                "مصيدة الدببة والكسر الوهمي الارتدادي (Bear Trap / Spring) ومصيدة الثيران والاختراق الكاذب للتصريف (Bull Trap / Upthrust). "
                "يمكن تمرير symbol لفحص سهم محدد أثناء تحليله."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {
                        "type": "string",
                        "description": "كود السهم اختياري لفحص مصيدة سعرية على سهم محدد مثل FWRY أو COMI أو 2222",
                    },
                    "trap_type": {
                        "type": "string",
                        "enum": ["all", "BEAR_TRAP", "BULL_TRAP"],
                        "description": "نوع المصيدة: BEAR_TRAP أو BULL_TRAP أو all",
                    },
                    "market": dict(_MARKET_PARAM_SCHEMA),
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_disclosures",
            "description": (
                "جلب إفصاحات الشركات المخزنة (تعاملات الداخليين، كبار المساهمين، قرارات مجلس الإدارة) مع رابط المستند الرسمي "
                "في السوق المصري (EGX) أو فحص حالة إفصاحات السوق السعودي (TASI)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {
                        "type": "string",
                        "description": "كود السهم مثل COMI أو 2222",
                    },
                    "disclosure_type": {
                        "type": "string",
                        "enum": ["all", "insider_trading", "major_shareholders", "board_resolution", "material_event"],
                        "description": "نوع الإفصاح — عند طلب تعاملات الداخليين وهيكل المساهمين والإفصاحات معاً لنفس السهم، استدعِ الأداة مرة واحدة فقط بـ disclosure_type='all' لجلب جميع الأنواع دفعة واحدة دون تكرار الاستدعاء.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "الحد الأقصى",
                    },
                    "market": dict(_MARKET_PARAM_SCHEMA),
                    "is_contextual_followup": dict(_FOLLOWUP_PARAM_SCHEMA),
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_dividends",
            "description": (
                "تقويم توزيعات الكوبونات النقدية القادمة والحديثة لجميع الأسواق (البورصة المصرية EGX، السوق السعودي تداول TASI، بورصة قطر QSE، وأسواق الإمارات DFM/ADX). "
                "يعرض قيمة الكوبون لكل سهم، عائد الكوبون %، تاريخ التداول بدون كوبون (Ex-Date)، تاريخ نهاية الحق (Record Date)، وتاريخ الصرف الفعلي (Pay Date) والتاريخ التوزيعي السابق للسهم. "
                "استدعِ هذه الأداة عند سؤال المستخدم عن مواعيد الكوبونات الجاية، أو الأسهم التي ستوزع أرباحاً قريباً، أو موعد كوبون سهم معين."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "symbols": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "أكواد أسهم محددة للاستعلام عن كوبوناتها (اختياري؛ اتركها فارغة لعرض تقويم التوزيعات القادمة في السوق بالكامل)",
                    },
                    "upcoming_only": {
                        "type": "boolean",
                        "description": "اضبطه على true لعرض الكوبونات القادمة والمنتظر صرفها فقط (الافتراضي true عند الاستعراض العام)",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "عدد النتائج (الافتراضي 15، بحد أقصى 30)",
                    },
                    "market": dict(_MARKET_PARAM_SCHEMA),
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "manage_portfolio",
            "description": "عرض أو تسجيل أو تحديث مراكز محفظة المستخدم الاستثمارية والسيولة النقدية في قاعدة البيانات (يدعم الأسهم المصرية والسعودية مثل COMI و 2222).",
            "parameters": {
                "type": "object",
                "properties": {
                    "operation": {
                        "type": "string",
                        "enum": ["view", "add", "buy", "update", "remove", "sell", "compound", "set_cash", "add_cash", "deduct_cash"],
                        "description": (
                            "نوع العملية: 'view' لعرض/تحديث تقييم المحفظة بالأسعار الحالية؛ "
                            "'buy' أو 'add' لتسجيل شراء أو إضافة مركز (مرّر deduct_from_cash=true إذا تم الشراء من الكاش المتاح)؛ "
                            "'sell' لتسجيل بيع كلي أو جزئي (يُضاف عائده للكاش تلقائياً بعملة السوق المطابقة)؛ "
                            "'compound' لتنفيذ طلب مركب واحد فيه بيع وشراء معاً ذرياً عبر legs (الكل أو لا شيء، ولا تقسّمه لاستدعاءات منفصلة)؛ "
                            "'update' لتعديل كمية أو متوسط سعر مركز قائم (مرّر quantity وprice معاً عند التراجع عن شراء خاطئ)؛ "
                            "'remove' لحذف مركز؛ 'set_cash' لضبط إجمالي رصيد الكاش؛ 'add_cash' لإيداع سيولة؛ "
                            "'deduct_cash' لخصم/سحب مبلغ موجب مباشر من رصيد الكاش."
                        ),
                    },
                    "symbol": {
                        "type": "string",
                        "description": "كود السهم مثل COMI أو 2222 (غير مطلوب مع set_cash أو add_cash أو deduct_cash)",
                    },
                    "quantity": {
                        "type": "number",
                        "description": "عدد الأسهم",
                    },
                    "price": {
                        "type": "number",
                        "description": "سعر الشراء أو البيع أو متوسط التكلفة بعملة السهم",
                    },
                    "cash_amount": {
                        "type": "number",
                        "description": "مبلغ السيولة النقدية (الكاش) الموجب بعملة المحفظة عند استخدام set_cash أو add_cash أو deduct_cash",
                    },
                    "legs": {
                        "type": "array",
                        "minItems": 2,
                        "maxItems": 10,
                        "description": (
                            "مع operation='compound' فقط: كل أطراف الطلب المركب بالترتيب المطلوب. "
                            "في طرف البيع احذف quantity إذا كان المقصود بيع المركز المسجل كله، "
                            "واحذف price إذا لم يحدد المستخدم سعراً ليستخدم آخر إغلاق مسجل ويُذكر في التأكيد."
                        ),
                        "items": {
                            "type": "object",
                            "properties": {
                                "action": {"type": "string", "enum": ["buy", "sell"]},
                                "symbol": {"type": "string"},
                                "quantity": {"type": "number"},
                                "price": {"type": "number"},
                            },
                            "required": ["action", "symbol"],
                        },
                    },
                    "portfolio_write_basis": {
                        "type": "string",
                        "enum": ["explicit_current_text", "screenshot_import"],
                        "description": "مصدر طلب التعديل: explicit_current_text فقط لصفقة نصية مستقلة وصريحة في الرسالة الحالية بلا اعتماد على الصورة؛ screenshot_import عند محاولة حفظ مراكز من لقطة (لا تحولها إلى buy/add؛ الاستيراد غير مدعوم). يلزم تحديد المصدر عند وجود صورة محفظة سابقاً.",
                    },
                    "deduct_from_cash": {
                        "type": "boolean",
                        "description": (
                            "مع operation='buy' أو 'add' فقط: اضبطه على true لخصم قيمة الصفقة (الكمية × السعر) تلقائياً "
                            "من رصيد الكاش المتاح في نفس العملية عندما يشتري المستخدم من السيولة/الكاش المتاح في المحفظة؛ "
                            "اضبطه على false (الافتراضي) عند تسجيل أسهم مملوكة مسبقاً دون سحب من رصيد الكاش الحالي."
                        ),
                    },
                },
                "required": ["operation"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "optimize_portfolio",
            "description": (
                "لا تستخدم للتحليل أو تقييم المحفظة وحدهما. اشترط طلب توزيع أو تدوير صريح. محرك بحوث العمليات (Operations Research) لتوزيع رأس المال أو إعادة توازن المحفظة رياضياً تحت قيود المخاطرة والقطاعات "
                "(يدعم جميع الأسواق: مصر EGX، السعودية TASI، الإمارات DFM/ADX، قطر QSE). "
                "يحسب مصفوفة التغاير والارتباط التاريخية (Covariance/Correlation) من الأسعار الفعلية، ويستخرج الأوزان المثلى وعدد الأسهم الصحيح (Integer Shares) "
                "وتقدير عمولات التداول ومؤشرات التذبذب والتنويع قبل وبعد التحسين. "
                "استدعِ هذه الأداة عندما يطلب المستخدم توزيع مبلغ مالي على قائمة أسهم، أو إعادة توازن محفظته بطريقة علمية/بأقل مخاطرة/بتوزيع متكافئ للمخاطرة، "
                "أو فرض حد أقصى لوزن السهم أو القطاع."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "symbols": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "قائمة أكواد أو أسماء الأسهم المطلوب توزيع رأس المال عليها (مثلاً ['COMI', 'FWRY', 'ABUK', 'TMGH'] أو ['2222', '1120', '2010']). اتركها فارغة إذا كان use_my_portfolio=true.",
                    },
                    "capital": {
                        "type": "number",
                        "description": "المبلغ المراد توزيعه بعملة السوق. عند use_my_portfolio=true يجب تحديد capital_mode صراحة أو ترك capital فارغاً لحساب المحفظة والكاش المسجل.",
                    },
                    "capital_mode": {
                        "type": "string", "enum": ["total", "additional"],
                        "description": "مع use_my_portfolio=true وcapital: total يعني إجمالي رأس المال المستهدف، additional يعني إيداع سيولة جديدة فوق المراكز والكاش المسجل. لا تخمن المعنى من حجم الرقم؛ اسأل المستخدم عند الغموض.",
                    },
                    "use_my_portfolio": {
                        "type": "boolean",
                        "description": "اضبطه على true لإعادة توازن مراكز محفظة المستخدم المحفوظة حالياً (يمكن دمجه مع symbols لإضافة أسهم جديدة مع المحفظة الحالية).",
                    },
                    "objective": {
                        "type": "string",
                        "enum": ["hrp", "balanced", "min_risk", "risk_parity", "max_diversification"],
                        "description": "هدف التحسين الرياضي: hrp (توزيع مخاطر هرمي صامد للتقلبات والانهيارات - افتراضي)، balanced (متوازن عائد ومخاطرة)، min_risk (أقل مخاطرة وتذبذب GMV)، risk_parity (توزيع متكافئ للمخاطرة)، max_diversification (أقصى تنويع).",
                    },
                    "max_weight_pct": {
                        "type": "number",
                        "description": "الحد الأقصى لوزن السهم الواحد كنسبة مئوية (الافتراضي 35، بين 10 و 100).",
                    },
                    "max_sector_pct": {
                        "type": "number",
                        "description": "الحد الأقصى لوزن القطاع الواحد كنسبة مئوية (الافتراضي 45، بين 15 و 100).",
                    },
                    "min_cash_pct": {
                        "type": "number",
                        "description": "الحد الأدنى للكاش بعد الرسوم (% من قيمة المحفظة؛ 5% افتراضياً لتدوير المراكز المحفوظة، و0% للتوزيع المستقل).",
                    },
                    "sharia_only": {
                        "type": "boolean",
                        "description": "اضبطه على true لاستبعاد الأسهم غير المتوافقة مع الشريعة قبل التوزيع الرياضي.",
                    },
                    "market": dict(_MARKET_PARAM_SCHEMA),
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "calculate_position",
            "description": (
                "حساب مركز مالي مؤقت (الربح/الخسارة والقيمة السوقية) وتوليد خطة التبريد الذكي وتعديل المتوسط (Smart DCA Ladder) "
                "على الدعوم باحتمالية التعادل خلال 10 جلسات عند وجود خسارة أو ذكر ميزانية تبريد (dca_budget). "
                "تحقق حسابياً من سيناريو شراء عبر entry_price,target_price,stop_price أو هدف سيولة عبر equity,cash,cash_target_pct."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string"},
                    "quantity": {"type": "number", "description": "عدد الأسهم الحالية (اختياري؛ يُستخدم 100 سهم كمرجع عند عدم الذكر)."},
                    "entry_price": {"type": "number", "description": "سعر الشراء / متوسط التكلفة الحالي."},
                    "total_cost": {"type": "number"},
                    "received_net_dividends": {"type": "number", "minimum": 0, "description": "إجمالي صافي التوزيعات المستلمة للمركز مرة واحدة، لحساب العائد الكلي فقط. ليس قيمة السهم الواحد."},
                    "dca_budget": {"type": "number", "description": "السيولة الإضافية المخصصة للتبريد / تعديل المتوسط بعملة السوق (اختياري)."},
                    "cash": {"type": "number", "description": "المبلغ المتاح للشراء بعملة تداول السهم (لحساب حجم المركز الجديد من الكاش)."},
                    "price": {"type": "number", "description": "السعر المرجعي المحدد لحساب الكمية؛ لا تخمّنه. إذا أغفلته مع رمز السهم تُستخدم قراءة يومية مؤرخة لا سعر لحظي؛ اذكر price_source وprice_as_of إن توفر."},
                    "target_price": {"type": "number", "description": "مستهدف السيناريو الشرطي أعلى من الدخول."},
                    "stop_price": {"type": "number", "description": "وقف السيناريو الشرطي أقل من الدخول."},
                    "equity": {"type": "number", "description": "إجمالي قيمة المحفظة متضمنة الكاش بنفس العملة."},
                    "cash_target_pct": {"type": "number", "description": "نسبة الكاش المستهدفة من equity بين 0 و100؛ cash هو الكاش الحالي."},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "enable_autonomous_recommendations",
            "description": "تفعيل وضع التوصيات الحرة المستقلة للذكاء الاصطناعي في واجهة الشات بناءً على طلب المستخدم.",
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {"type": "string"}
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "disable_autonomous_recommendations",
            "description": "إيقاف وضع التوصيات الحرة المستقلة للذكاء الاصطناعي في واجهة الشات.",
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {"type": "string"}
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "manage_user_preferences",
            "description": (
                "إدارة ذاكرة المستخدم الدائمة وقواعده المخصصة المحفوظة عبر كل المحادثات في حسابه "
                "(مثل تفضيل الأسهم الشرعية فقط، استراتيجية التداول، المدى الزمني، أو أسلوب الردود). "
                "استخدم 'add' لحفظ قاعدة جديدة، 'delete' لحذف قاعدة، 'replace' لاستبدال القائمة بالكامل، أو 'get' لعرض القواعد الحالية. "
                "استدعها عندما يطلب المستخدم تذكر تفضيل دائم أو تعديل/حذف قاعدة من ذاكرته الدائمة."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "operation": {
                        "type": "string",
                        "enum": ["add", "delete", "replace", "get"],
                        "description": "نوع العملية: 'add' للإضافة، 'delete' للحذف، 'replace' للاستبدال، 'get' لعرض الذاكرة.",
                    },
                    "rule": {
                        "type": "string",
                        "description": "نص القاعدة المطلوب إضافتها أو جزء من نص القاعدة المراد حذفها.",
                    },
                    "rules": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "قائمة القواعد بالكامل عند استخدام operation='replace'.",
                    },
                },
                "required": ["operation"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "manage_automations",
            "description": (
                "إنشاء وعرض وتفعيل/إيقاف وحذف مهام الأتمتة اليومية المجدولة (Scheduled AI Automations) التي ترسل تقارير أرتورو تلقائياً إلى تليجرام المستخدم. "
                "تدعم إنشاء عدة مواعيد يومية في طلب واحد عبر scheduled_times (مثلاً 3 مرات يومياً: ['10:30', '12:15', '14:00']). "
                "استخدمها فوراً عندما يطلب المستخدم جدولة سؤال أو أتمتة أو إرسال تقرير يومي أو عدة مرات يومياً، "
                "ولا تقم بتشغيل تحليل المحفظة الثقيل تلقائياً إذا كان طلب المستخدم يقتصر على إضافة/جدولة الأتمتة فقط."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "operation": {
                        "type": "string",
                        "enum": ["list", "create", "toggle", "disable_all", "delete"],
                        "description": "نوع العملية: 'list' لعرض المهام المجدولة الحالية، 'create' لإنشاء مهمة أو عدة مواعيد، 'toggle' لتفعيل أو إيقاف مهمة، 'disable_all' لإيقاف كل الرسائل/المهام التلقائية للمستخدم فوراً بدون سؤال، 'delete' لحذف مهمة. لو المستخدم طلب إيقاف الرسائل الأوتوماتيك أو التلقائية استخدم disable_all مباشرة.",
                    },
                    "name": {
                        "type": "string",
                        "description": "اسم قصير وواضح للمهمة المجدولة (مثل: تحليل المحفظة اليومي).",
                    },
                    "prompt": {
                        "type": "string",
                        "description": "نص السؤال أو الاستشارة المطلوب تنفيذها تلقائياً في الموعد المحدد (بدون عبارات مثل 'أضف هذا للأتمتة' أو '3 مرات يومياً').",
                    },
                    "scheduled_times": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "قائمة المواعيد بتوقيت القاهرة بصيغة HH:MM بنظام 24 ساعة (مثل ['10:30', '12:15', '14:00']).",
                    },
                    "scheduled_time": {
                        "type": "string",
                        "description": "موعد واحد بصيغة HH:MM بتوقيت القاهرة (مثل '08:30') إذا لم تُمرر scheduled_times.",
                    },
                    "days_of_week": {
                        "type": "string",
                        "enum": ["trading_days", "all_days"],
                        "description": "أيام التشغيل: 'trading_days' (أيام التداول الأحد-الخميس، وهو الافتراضي لتحليل السوق والمحفظة) أو 'all_days' (يومياً).",
                    },
                    "automation_id": {
                        "type": "string",
                        "description": "معرف المهمة عند استخدام operation='toggle' أو 'delete'.",
                    },
                    "is_active": {
                        "type": "boolean",
                        "description": "الحالة المطلوبة عند استخدام operation='toggle' (true للتفعيل، false للإيقاف المؤقت).",
                    },
                },
                "required": ["operation"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "calculate_corporate_action",
            "description": (
                "حاسبة حتمية دقيقة لأثر الإجراءات المؤسسية يوم التداول بدون حق (Ex-Date): "
                "الأسهم المجانية (bonus_shares)، تجزئة السهم (stock_split)، الكوبون النقدي وصافي العائد بعد الضريبة والعائد على متوسط الشراء (cash_dividend)، "
                "وزيادة رأس المال بحقوق الاكتتاب وحساب السعر النظري TERP وقيمة الحق (rights_issue). "
                "للحقوق المصرية تجلب شروط الإصدار الأصلية بالرمز؛ مرر الكمية ومتوسط التكلفة المذكورين صراحة، ولا تستدع المحفظة عند توفرهما. تحسب تكلفة الاكتتاب دون اشتراط سعر السوق. للإجراءات الأخرى تسحب السعر والكمية/المتوسط عند توفرها."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action_type": {
                        "type": "string",
                        "enum": ["bonus_shares", "stock_split", "cash_dividend", "rights_issue"],
                        "description": "نوع الإجراء: bonus_shares (أسهم مجانية/منحة)، stock_split (تجزئة)، cash_dividend (كوبون نقدي)، rights_issue (حق اكتتاب/زيادة رأس مال).",
                    },
                    "symbol": {
                        "type": "string",
                        "description": "كود أو اسم السهم (اختياري، لجلب السعر الحالي وكمية/متوسط محفظة المستخدم تلقائياً).",
                    },
                    "pre_ex_price": {
                        "type": "number",
                        "description": "سعر السهم قبل تاريخ الحق (اختياري إذا تم تمرير symbol؛ يُجلب آخر سعر إغلاق تلقائياً).",
                    },
                    "shares": {
                        "type": "number",
                        "description": "عدد الأسهم المملوكة. لحقوق الاكتتاب المصرية مرر كمية السؤال صراحة؛ لا تفترض 1000 سهم ولا تستبدلها بالمحفظة.",
                    },
                    "avg_buy_price": {
                        "type": "number",
                        "description": "متوسط سعر شراء المستخدم الحالي (اختياري؛ يُجلب من المحفظة أو يُفترض مساوياً لـ pre_ex_price).",
                    },
                    "ratio_new": {
                        "type": "number",
                        "description": "عدد الأسهم الجديدة/المجانية (مثلاً 1 في 'سهم مجاني لكل 4 أسهم' أو 5 في 'تجزئة 5 إلى 1').",
                    },
                    "ratio_for": {
                        "type": "number",
                        "description": "عدد الأسهم الأصلية المقابلة (مثلاً 4 في 'سهم لكل 4 أسهم'، الافتراضي 1).",
                    },
                    "dividend_per_share": {
                        "type": "number",
                        "description": "قيمة الكوبون النقدي للسهم الواحد (عند action_type='cash_dividend').",
                    },
                    "tax_rate_pct": {
                        "type": "number",
                        "description": "نسبة ضريبة التوزيعات % (الافتراضي 5% للبورصة المصرية EGX و0% للسوق السعودي والخليجي).",
                    },
                    "subscription_price": {
                        "type": "number",
                        "description": "سعر الاكتتاب للسهم الجديد (عند action_type='rights_issue').",
                    },
                    "rights_terms_are_hypothetical": {
                        "type": "boolean",
                        "description": "true فقط عندما يطلب المستخدم حساب سيناريو افتراضي ويحدد النسبة وسعر الإصدار بنفسه؛ لا تستخدمه لتجاوز جلب شروط الاكتتاب الفعلي، والنتيجة غير موثقة من البورصة.",
                    },
                    "market": dict(_MARKET_PARAM_SCHEMA),
                },
                "required": ["action_type"],
            },
        },
    },
]
