"""
api/agentic_chat/output_guard.py
Deterministic post-generation output guardrail for ARTORO Agentic Chat (<2ms, zero LLM/DB calls).

Verifies model-synthesized replies against actual tool payloads before streaming completion / caching:
1. Enforces stale-quote warnings when `data_is_stale: true` was returned by tools.
2. Flags numeric currency mismatches (e.g. quoting ج.م for a $, SAR, QAR, or AED stock).
3. Blocks shared caching when any fetched stock had missing quote / suggested matches.
4. Sanitizes leaked internal Python tool identifiers from user-facing prose.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, DecimalException, InvalidOperation, ROUND_HALF_UP
from typing import Any, Dict, List, Optional, Set, Tuple

from api.agentic_chat.level_evidence import guard_unsupported_level_claims

_STALE_MENTION_HINTS = ("موقوف", "قديم", "غير محدث", "غير محدّث", "تنبيه شفافية")
_NUMERIC_EGP_RE = re.compile(r"\d[\d.,]*\s*ج\.م")


def _fix_quantity_price_table_subtotals(reply: str) -> Tuple[str, bool]:
    """Reconcile a section amount with the following quantity/price markdown table."""
    lines = reply.splitlines()
    changed = False
    amount_re = re.compile(r"(?P<amount>\d[\d,]*(?:\.\d+)?)\s*(?P<currency>ج\.م|جنيه)")
    for index, heading in enumerate(lines):
        if not heading.lstrip().startswith("#"):
            continue
        amount_match = amount_re.search(heading)
        if not amount_match:
            continue
        section = []
        for line in lines[index + 1:]:
            if line.lstrip().startswith("#"):
                break
            section.append(line)
        table = [line for line in section if line.strip().startswith("|")]
        if len(table) < 3:
            continue
        headers = [cell.strip() for cell in table[0].strip().strip("|").split("|")]
        qty_index = next((i for i, cell in enumerate(headers) if cell in ("الكمية", "عدد الأسهم")), None)
        price_index = next((i for i, cell in enumerate(headers) if cell in ("السعر", "سعر السهم")), None)
        if qty_index is None or price_index is None:
            continue
        subtotal = Decimal("0")
        valid_table = True
        try:
            for row in table[2:]:
                cells = [cell.strip().replace("**", "") for cell in row.strip().strip("|").split("|")]
                if len(cells) != len(headers):
                    valid_table = False
                    break
                qty = Decimal(cells[qty_index].replace(",", ""))
                price = Decimal(cells[price_index].replace(",", ""))
                if not qty.is_finite() or not price.is_finite() or qty < 0 or price < 0:
                    valid_table = False
                    break
                subtotal += qty * price
            if not valid_table:
                continue
            actual = subtotal.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        except DecimalException:
            # Never rewrite a subtotal from an incomplete or non-numeric table.
            continue
        stated = Decimal(amount_match.group("amount").replace(",", ""))
        if abs(actual - stated) > Decimal("0.01"):
            corrected = f"{actual:,.2f}"
            lines[index] = heading[:amount_match.start("amount")] + corrected + heading[amount_match.end("amount"):]
            changed = True
    return "\n".join(lines), changed

_TOOL_NAME_LABELS: Dict[str, str] = {
    "get_stock_levels": "مستويات الدعم والمقاومة",
    "get_accumulation_stocks": "رادار التجميع المؤسسي",
    "get_technical_scan": "المسح الفني",
    "get_sharia_cleanser": "حاسبة التوافق الشرعي والزكاة",
    "get_fair_value": "محرك القيمة العادلة",
    "get_price_traps": "كاشف المصائد السعرية",
    "get_disclosures": "رادار الإفصاحات",
    "get_dividends": "تقويم التوزيعات",
    "manage_portfolio": "إدارة المحفظة",
    "optimize_portfolio": "محرك التحسين الرياضي للمحفظة",
    "calculate_position": "حاسبة المراكز والتبريد الذكي",
    "manage_automations": "إدارة الاستشارات المجدولة",
    "search_stocks": "البحث في قاعدة البيانات",
    "get_stock": "بيانات السهم",
    "set_cash": "تحديث رصيد الكاش",
    "add_cash": "إضافة رصيد الكاش",
    "deduct_cash": "خصم من رصيد الكاش",
}
_ORDERED_TOOL_PATTERNS: List[Tuple[str, re.Pattern[str], str]] = [
    (name, re.compile(rf"`?\b{re.escape(name)}\b`?"), label)
    for name, label in sorted(_TOOL_NAME_LABELS.items(), key=lambda kv: len(kv[0]), reverse=True)
]

_LEAKED_FIELD_EXPR_RE = re.compile(
    r"\s*\(?`?(?:close|is_sharia_compliant|data_is_stale|support_1_is_distant|has_active_recommendation|distribution_score|dist_score|acc_score|consecutive)`?\s*[:=]\s*(?:true|false|null|none|\d+(?:\.\d+)?)\s*`?\)?",
    re.IGNORECASE,
)
_PLACEHOLDER_PCT_RE = re.compile(r"(?:[-+−]\s*)?\bX\s*%", re.IGNORECASE)
_TRADITIONAL_EGX_BANKS: Tuple[str, ...] = (
    "COMI", "HDBK", "CIEB", "QNBA", "EXPA", "CANA", "EGBE", "SAIB", "UBEE", "SCBK",
)
_TRAD_BANK_ALT = "|".join(_TRADITIONAL_EGX_BANKS)
_SHARIA_REPLACEMENT_TARGET_RE = re.compile(
    rf"استبدل[^\n|؛.]{{0,60}}\b(?:بـ|ب)\s*[*`_]*(?<![A-Z0-9])(?P<sym>{_TRAD_BANK_ALT})(?![A-Z0-9])[*`_]*[^\n|؛.]{{0,45}}(?:شرعي|الشريع|متوافق)",
    re.IGNORECASE,
)
_DIRECT_BANK_SHARIA_CLAIM_RE = re.compile(
    rf"\b(?P<sym>{_TRAD_BANK_ALT})\b[*`_():—–-]*(?!\s*(?:ب(?:ـ|\s)*(?:بنك|بنوك|مصرف|مصارف|سهم|أسهم|اسهم|بديل)))[^\n|؛.]{{0,26}}?(?:بنك\s*متوافق|بنوك\s*متوافق[ةه]|بديل\s*شرعي|متوافق(?:[ةه])?\s*(?:مع\s*)?الشريع|سهم\s*شرعي)",
    re.IGNORECASE,
)
_SHARIA_CLAIM_NEGATION_RE = re.compile(
    r"غير\s*متوافق|غير\s*شرعي|ليس\s*متوافق|ليست\s*متوافق|مش\s*متوافق|مش\s*شرعي",
    re.IGNORECASE,
)
_ZERO_DIV_PAREN_LEAK_RE = re.compile(
    r"\s*\(\s*`?(?:dividend_per_share|payout_ratio_pct|dividend_yield_pct)`?\s*[:=]\s*(?:0(?:\.0+)?|null)\s*`?\)",
    re.IGNORECASE,
)
_LEAKED_FIELD_LABELS: Dict[str, str] = {
    "has_active_recommendation": "التوصية المفتوحة",
    "open_count": "عدد التوصيات المفتوحة",
    "calibrated_target_prob_pct": "احتمال الصعود المعاير",
    "prob_hit_target_first_pct": "احتمال بلوغ الهدف أولاً",
    "prob_hit_stop_first_pct": "احتمال كسر الوقف أولاً",
    "portfolio_rotation_matrix": "مصفوفة تدوير المحفظة",
    "exit_priority_symbols": "أسهم أولوية الخروج",
    "trim_excess_symbols": "أسهم تخفيف التركّز",
    "hold_core_symbols": "أسهم الاحتفاظ الأساسي",
    "hold_watch_symbols": "أسهم المراقبة",
    "do_not_buy_symbols": "الأسهم الممنوعة من الشراء",
    "REDUCE_CONCENTRATION": "تخفيف التركّز",
    "REDUCE CONCENTRATION": "تخفيف التركّز",
    "book_value_per_share": "القيمة الدفترية للسهم",
    "operating_margin_pct": "الهامش التشغيلي",
    "strong_accumulation": "تجميع قوي",
    "strong_distribution": "تصريف قوي",
    "dividend_per_share": "التوزيع النقدي للسهم",
    "dividend_yield_pct": "عائد التوزيعات",
    "weak_accumulation": "تجميع ضعيف",
    "EXIT_PRIORITY": "أولوية خروج",
    "EXIT PRIORITY": "أولوية خروج",
    "SELL_PRIORITY": "أولوية بيع",
    "SELL PRIORITY": "أولوية بيع",
    "TRIM_EXCESS": "تخفيف التركّز",
    "TRIM EXCESS": "تخفيف التركّز",
    "HOLD_WATCH": "مراقبة دون تعزيز",
    "HOLD WATCH": "مراقبة دون تعزيز",
    "HOLD_CORE": "احتفاظ أساسي",
    "HOLD CORE": "احتفاظ أساسي",
    "support_1_is_distant": "بعد الدعم الهيكلي",
    "fundamental_diagnosis": "التشخيص المالي",
    "quant_intelligence": "التحليل الكمي ومحاكاة مونت كارلو",
    "is_sharia_compliant": "التوافق الشرعي",
    "consecutive_acc_days": "أيام التجميع المتتالية",
    "value_trap_warning": "تحذير فخ القيمة",
    "distribution_score": "درجة التصريف المؤسسي",
    "max_diversification": "أقصى تنويع ممكن",
    "weak_distribution": "تصريف ضعيف",
    "upcoming_dividend": "التوزيع النقدي القادم",
    "upcoming_events": "الأحداث القادمة ومواعيد النتائج",
    "payout_ratio_pct": "نسبة توزيع الأرباح",
    "gross_margin_pct": "هامش مجمل الربح",
    "smart_dca_plan": "خطة التبريد الذكي",
    "free_cash_flow": "التدفق النقدي الحر",
    "debt_to_equity": "نسبة الديون لحقوق الملكية",
    "net_margin_pct": "هامش صافي الربح",
    "current_ratio": "نسبة التداول",
    "king_ai_score": "تقييم الذكاء الاصطناعي",
    "data_is_stale": "قدم البيانات",
    "use_my_portfolio": "استخدام المحفظة المحفوظة",
    "sharia_only": "فلتر التوافق الشرعي فقط",
    "is_thin_liquidity": "سيولة محدودة",
    "excludedDifferentCurrency": "الأسهم المفصولة لاختلاف العملة",
    "excludedCrossMarket": "الأسهم المفصولة لاختلاف السوق",
    "setup_regime": "التصنيف الكمي للإعداد",
    "brier_score": "دقة المعايرة التاريخية",
    "risk_parity": "توزيع متكافئ للمخاطرة",
    "consecutive": "أيام التتالي",
    "dist_score": "درجة التصريف",
    "fund_score": "التقييم المالي",
    "acc_score": "درجة التجميع",
    "vol_ratio": "السيولة النسبية",
    "min_risk": "أقل مخاطرة",
    "r_vol": "السيولة النسبية",
}
_IDX_NAME_RE = r"(?:مؤشر\s+)?(?:EGX\s*(?:30|70|100|33)|TASI|تاسي|QSI|DFMGI|FADGI)"
_IDX_MAG_RE = r"(?:\d{1,3},\d{3}(?:\.\d+)?|\d{4,}(?:\.\d+)?)"
_IDX_CURR_RE = r"(?:ج\.م\.?|جنيه(?:\s+مصري)?|ر\.س\.?|ريال(?:\s+سعودي|\s+قطري)?|د\.إ\.?|درهم(?:\s+إماراتي)?|EGP|SAR)"
_INDEX_TABLE_CURRENCY_RE = re.compile(
    rf"(^\s*\|\s*[*`_]*\s*{_IDX_NAME_RE}(?:\s*\([^)\n]{{1,20}}\))?\s*[*`_]*\s*\|\s*[*`_]*\s*{_IDX_MAG_RE}\s*){_IDX_CURR_RE}"
    r"(?=\s*(?:\*\*|\||$|[\s،.,()]))",
    re.IGNORECASE | re.MULTILINE,
)
_INDEX_PROSE_CURRENCY_RE = re.compile(
    rf"({_IDX_NAME_RE}(?:\s*\([^)\n]{{1,20}}\))?\s*(?:عند|أغلق\s+عند|اغلق\s+عند|يسجل|مسجلاً|مسجلا|مستوى|[:=])\s*[*`_]*\s*{_IDX_MAG_RE}\s*){_IDX_CURR_RE}"
    r"(?=\s*(?:\*\*|\||$|[\s،.,()]))",
    re.IGNORECASE,
)
_MA_TOKEN_RE = r"(?:EMA\s*(?:20|50|200)|VWAP|المتوسطات(?:\s+المتحركة)?)(?:\s*\([^)\n]{1,20}\))?"
_EMA_BELOW_PRICE_INVERTED_RE = re.compile(
    rf"({_MA_TOKEN_RE}(?:\s*(?:و|/|،|,)\s*{_MA_TOKEN_RE}){{0,3}}\s*(?:كلها\s+|جميعها\s+|وكلها\s+)?)تحت\s+السعر(?!\s+(?:العادل|المستهدف[ةه]?|الاسمي|الافتتاحي))",
    re.IGNORECASE,
)
_EMA_ABOVE_PRICE_INVERTED_RE = re.compile(
    rf"({_MA_TOKEN_RE}(?:\s*(?:و|/|،|,)\s*{_MA_TOKEN_RE}){{0,3}}\s*(?:كلها\s+|جميعها\s+|وكلها\s+)?)فوق\s+السعر(?!\s+(?:العادل|المستهدف[ةه]?|الاسمي|الافتتاحي))",
    re.IGNORECASE,
)
_REDUNDANT_PAREN_FIELD_RE = re.compile(
    r"\s*\(\s*`?("
    + "|".join(sorted((re.escape(k) for k in _LEAKED_FIELD_LABELS), key=len, reverse=True))
    + r")`?\s*\)"
)
_ORDERED_FIELD_PATTERNS: List[Tuple[str, re.Pattern[str], str]] = [
    (name, re.compile(rf"`?\b{re.escape(name)}\b`?"), label)
    for name, label in sorted(_LEAKED_FIELD_LABELS.items(), key=lambda kv: len(kv[0]), reverse=True)
]
_DUP_LIQUIDITY_RE = re.compile(r"(?:السيولة(?:\s+النسبية)?\s+){1,2}(السيولة\s+النسبية)`?")
_SHARIA_TAX_TYPO_RE = re.compile(r"الضريبة\s+الشرعية")
_EX_DATE_INVERTED_RE = re.compile(
    r"(?:"
    r"البيع\s+(?:هنا|يوم[^\n]{0,25}Ex-?Date)\s*[=:]\s*بدون\s+كوبون"
    r"|(?:لو\s+بعت|البيع|أي\s+شراء\s+أو\s+بيع|عند\s+البيع)[^\n.]{0,75}(?:يوم\s+[^\n.]{0,30}|في\s+هذا\s+اليوم)[^\n.]{0,55}(?:مش\s+هتستحق|لا\s+تستحق|لا\s+يمنحك|بدون\s+كوبون|لن\s+تستحق)"
    r")",
    re.IGNORECASE,
)
_EX_DATE_CORRECTION_BANNER = (
    "> ⚠️ **تصحيح قاعدة الـ Ex-Date الرسمية:** يوم الـ `Ex-Date` هو أول جلسة يتداول فيها السهم **بدون كوبون للمشتري الجديد فقط**. "
    "أما إذا كنت تمتلك الأسهم عند إغلاق الجلسة السابقة للـ `Ex-Date` (`Cum-Date`)، **فإنك تستحق الكوبون كاملاً حتى لو بعت أسهمك في يوم الـ `Ex-Date` نفسه أو بعده.**"
)

_AUTOMATION_NO_QUOTA_LINE_RE = re.compile(
    r"^[^\n]*(?:الأتمتة\s+المجدولة|الاتمتة\s+المجدولة|الاتوميشن|Scheduled\s+Automations)[^\n]*"
    r"(?:مش\s+بتاكل|لا\s+تأكل|لا\s+تاكل|لا\s+تستهلك|مش\s+بتستهلك|مش\s+بتتحسب|لا\s+تحتسب|لا\s+تُحتسب|لا\s+تخصم|مش\s+بتخصم|بدون\s+استهلاك)[^\n]*$",
    re.IGNORECASE | re.MULTILINE,
)
_AUTOMATION_QUOTA_CORRECTION_LINE = (
    "- **الأتمتة المجدولة (Scheduled Automations)** — ⚠️ **تستهلك من الكوتة** "
    "(كل تقرير مجدول يتنفذ تلقائياً يخصم رسالة واحدة `1` من كوتة الشات الشهرية الموحدة)."
)


_AR_DIACRITICS_RE = re.compile(r"[\u0617-\u061A\u064B-\u0652\u0640]")


def _norm_ar_guard(text: str) -> str:
    """Strip Arabic diacritics/shadda/tatweel and normalize alef/yaa variants for reliable negation matching."""
    s = _AR_DIACRITICS_RE.sub("", text or "")
    s = s.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ى", "ي")
    return s


_BUY_INCREASE_CUES_RE = re.compile(
    r"(?:زيادة|تعزيز|شراء|زود|تزود|(?<![\u0621-\u064A])اضف(?![\u0621-\u064A])|(?<![\u0621-\u064A])(?:ال)?اضافة(?!\s+الي)|التعزيز|الزيادة|ادخل|دخول|شراء\s+اضافي|(?<![\u0621-\u064A])و?اشتر[ي]?(?![\u0621-\u064A]))"
)
_LOCAL_NEGATION_SCOPE_RE = re.compile(
    r"(?:^|[\s(«\"'،؛:\-/])(?:لا|لم|لن|ليس|ليست|مش|غير|عدم|بدون|دون|بلا|ممنوع|منع|يمنع|تمنع|امنع|"
    r"استبعد|يستبعد|تستبعد|نستبعد|استبعاد|تجنب|ابتعد|توقف|ايقاف|وقف(?!\s+(?:ال)?خسارة)|الغاء|تاجيل|مستبعد|مستبعدة|فلا|ولا)"
    r"(?:\s+(?:اي|ادني|تماما|حاليا|جديد|جديدة|اضافي|التلقائي|الفوري|فكرة|قرار|امر|محاولة|ينصح|انصح|توجد|يوجد|"
    r"مبرر|مسموح|مناسب|تسرع|اندفاع|وقت|بـ|في|عن|علي|لـ|ل|\S{1,12})){0,4}\s*(?:ال)?$"
)
_CLAUSE_HOLD_OR_NEGATION_RE = re.compile(
    r"(?:(?:دون|بدون|بلا)\s+(?:\S+\s+){0,2}(?:زيادة|تعزيز|اضافة|شراء|توسع)|"
    r"مراقبة\s+(?:دون|بدون|بلا)\s+(?:\S+\s+){0,2}(?:تعزيز|شراء|زيادة)|"
    r"(?:احتفظ|الاحتفاظ)\s+ب[^\n]{0,140}كما\s+هو|"
    r"احتفظ\s+ب[^\n]{0,160}(?:(?:دون|بدون|بلا)\s+(?:\S+\s+){0,2}(?:تعزيز|شراء|زيادة|اضافة)|فقط|ولا\s+تعزز|ولا\s+تزود))"
)
_STRONG_CLAUSE_DELIM_RE = re.compile(
    r"\s*(?:[|؛;—–→←]|->|=>|\bبينما\b|\bاما\b|\bلكن\b|(?<!\d)(?<!\b[جرد])(?<!\bش)\.(?!\d)(?![مسإق]\b)\s+)\s*"
)
_SELL_THEN_CONTRAST_BUY_RE = re.compile(
    r"((?:بيع|تصفية|تخارج|خروج)[^\n]{1,45}?)\s+(و(?:شراء|تعزيز|زيادة|اضافة)(?![\u0621-\u064A]))"
)
_HOLD_AS_IS_CONTRAST_RE = re.compile(
    r"((?:احتفظ|الاحتفاظ)\s+ب[^\n]{1,75}?كما\s+هو(?:\s*\([^)\n]{1,45}\))?)\s+(و(?=[`*\sA-Z0-9\u0621-\u064A]))"
)
_SAFE_SNAKE_TOKENS = frozenset({
    "egx_30", "egx_70", "egx_100", "egx_33",
    "mosc_usd", "unip_usd",
    "ema_20", "ema_50", "ema_200", "sma_20", "sma_50", "sma_200",
    "rsi_14", "atr_14", "vwap_20", "adx_14", "cmf_20",
})
_GENERIC_SNAKE_LITERAL_RE = re.compile(
    r"(?<![A-Za-z0-9_/@#])(?:\(\s*)?`?([a-z][a-z0-9]{1,20}(?:_[a-z0-9]{1,20}){1,4})`?\s*[:=]\s*"
    r"(?:(?i:true|false|null|none)|-?\d+(?:\.\d+)?)\s*`?(?:\s*\))?",
)
_EXIT_OR_NEGATION_CUES_RE = re.compile(
    r"(?:لا\s+تزيد|لا\s+ينصح|لا\s+انصح|تجنب|ممنوع|مستبعد|مستبعدة|استبعد|يستبعد|تستبعد|نستبعد|استبعاد|"
    r"حماية\s+من\s+(?:الشراء|التعزيز)|السيناريو\s+الايجابي|شرط\s+التفعيل|نعيد\s+تقييم|يعاد\s+تقييم|"
    r"وقتها\s+(?:يبقي|نعيد|يمكن)|لو\s+[^\n|؛.]{1,35}(?:استعاد|اخترق)|بعد\s+(?:اختراق|استعادة)|"
    r"بيع|تصفية|تخارج|الغاء|خروج|"
    r"قبل\s+بيع|عوضا\s+عن|بدلا\s+من|عدم\s+الشراء|عدم\s+الزيادة|لا\s+تشتري|غير\s+مناسب|"
    r"(?:دون|بدون|بلا)\s+(?:اي\s+)?(?:زيادة|تعزيز|اضافة|شراء|توسع)|"
    r"لا\s+اضافة|لا\s+مضاعفة|فلا\s+مضاعفة|"
    r"سيخرج|ستخرج|يخرج|تخرج|يبقي\s+دون|لا\s+تشتر|لا\s+تعزز|لا\s+تزود|"
    r"ولا\s+تعزز|ولا\s+تزود|ولا\s+تشتر|ولا\s+تشتري|ولا\s+تضف|ولا\s+تضيف|"
    r"منع\s+التعزيز|منع\s+الشراء|يمنع\s+التعزيز|يمنع\s+الشراء|امنع|غير\s+مسموح|مش\s+للشراء|"
    r"مراقبة\s+(?:دون|بدون|بلا)\s+(?:اي\s+)?(?:تعزيز|شراء|زيادة)|مراقبة\s+فقط|"
    r"احتفظ\s+ب[^\n]{0,140}(?:(?:دون|بدون|بلا)\s+(?:اي\s+)?(?:تعزيز|شراء|زيادة|اضافة)|فقط|ولا\s+تعزز|ولا\s+تزود))"
)


def _is_buy_cue_negated_in_clause(clause_norm: str, match_start: int, match_end: int) -> bool:
    """Determine structurally whether a buy/increase cue match is negated within its local clause."""
    local_prefix = clause_norm[max(0, match_start - 56):match_start]
    if _LOCAL_NEGATION_SCOPE_RE.search(local_prefix):
        return True
    local_suffix = clause_norm[match_end:match_end + 28]
    if re.search(r"^\s+(?:ممنوع|غير\s+مسموح|غير\s+مبرر|غير\s+مناسب|مش\s+مطلوب)", local_suffix):
        return True
    if _CLAUSE_HOLD_OR_NEGATION_RE.search(clause_norm) or _EXIT_OR_NEGATION_CUES_RE.search(clause_norm):
        return True
    return False


def _find_affirmative_buy_symbols_on_line(raw_line: str, symbols: Any) -> List[str]:
    """Split a line into polarity-coherent clauses and return symbols governed by an affirmative buy cue."""
    if not symbols:
        return []
    clean_line = _norm_ar_guard(raw_line.replace("*", "").replace("`", ""))
    if not _BUY_INCREASE_CUES_RE.search(clean_line):
        return []
    prepared = _SELL_THEN_CONTRAST_BUY_RE.sub(r"\1 | \2", clean_line)
    prepared = _HOLD_AS_IS_CONTRAST_RE.sub(r"\1 | \2", prepared)
    clauses = [c.strip() for c in _STRONG_CLAUSE_DELIM_RE.split(prepared) if c and c.strip()]
    matched_syms: List[str] = []
    for clause in clauses:
        buy_matches = list(_BUY_INCREASE_CUES_RE.finditer(clause))
        if not buy_matches:
            continue
        has_affirmative_buy = any(
            not _is_buy_cue_negated_in_clause(clause, m.start(), m.end())
            for m in buy_matches
        )
        if not has_affirmative_buy:
            continue
        for sym in symbols:
            if re.search(rf"(?<![A-Z0-9]){re.escape(sym)}(?![A-Z0-9])", clause):
                if sym not in matched_syms:
                    matched_syms.append(sym)
    return matched_syms
_FUNDAMENTAL_EXCLUSION_RE = re.compile(
    r"(?:خسائر|خسار|خاسر|سالبة|سالب|منعدم|صفري|تصفية|خروج|ضعيف|متضخم|loss|negative|illiquid|zero|exit|ميتة|متعثر)",
    re.IGNORECASE,
)
_TECHNICAL_ONLY_EXCLUSION_RE = re.compile(
    r"(?:تحت\s+المتوسط|EMA|اتجاه\s+هابط|هابط|downtrend|HOLD_WATCH|فنيا|مراقبة)",
    re.IGNORECASE,
)


def _classify_excluded_portfolio_symbols(
    tool_payloads: List[Dict[str, Any]],
) -> Tuple[Dict[str, str], Dict[str, str]]:
    """
    Split portfolio buy-restricted symbols (order-independently across all tool payloads) into:
    1) fundamental_excluded: loss-making, negative equity, zero liquidity, weak fundamentals, or EXIT_PRIORITY.
    2) technical_hold_only: financially healthy positions capped from buying solely due to technical downtrend (HOLD_WATCH).
    """
    hard_fundamental: Dict[str, str] = {}
    excl_reasons: Dict[str, str] = {}
    healthy_hold_positions: Dict[str, str] = {}

    def _visit(node: Any, depth: int) -> None:
        if depth > 4:
            return
        if isinstance(node, list):
            for item in node:
                _visit(item, depth + 1)
            return
        if not isinstance(node, dict):
            return

        if isinstance(node.get("excludedFromBuying"), list):
            for item in node["excludedFromBuying"]:
                if isinstance(item, dict) and item.get("symbol"):
                    s = str(item["symbol"]).strip().upper()
                    reason = str(item.get("reason") or "مستبعد من الشراء")
                    excl_reasons.setdefault(s, reason)

        rot = node.get("portfolio_rotation_matrix")
        if isinstance(rot, dict) and isinstance(rot.get("exit_priority_symbols"), list):
            for raw_s in rot["exit_priority_symbols"]:
                if isinstance(raw_s, str) and raw_s.strip():
                    hard_fundamental.setdefault(
                        raw_s.strip().upper(),
                        "مصنّف كمستبعد/تصفية أولوية في مصفوفة المحفظة",
                    )

        if isinstance(node.get("positions"), list):
            for p in node["positions"]:
                if isinstance(p, dict) and p.get("symbol"):
                    s = str(p["symbol"]).strip().upper()
                    is_bad_fund = bool(
                        p.get("is_loss_making") or p.get("is_illiquid") or p.get("is_negative_equity")
                    )
                    if p.get("rotation_action") == "EXIT_PRIORITY" or (p.get("forbidden_to_buy") and is_bad_fund):
                        hard_fundamental.setdefault(
                            s,
                            str(p.get("rotation_reason_ar") or "شركة خاسرة أو سيولة منعدمة — ممنوع التعزيز"),
                        )
                    elif p.get("rotation_action") in ("HOLD_WATCH", "HOLD_CORE") and not is_bad_fund:
                        healthy_hold_positions.setdefault(
                            s,
                            str(p.get("rotation_reason_ar") or "مركز مراقبة دون تعزيز تحت المتوسطات الرئيسية"),
                        )

        for v in node.values():
            if isinstance(v, (dict, list)):
                _visit(v, depth + 1)

    for payload in tool_payloads or []:
        _visit(payload, 0)

    fundamental: Dict[str, str] = dict(hard_fundamental)
    technical: Dict[str, str] = {}
    for s, reason in excl_reasons.items():
        if s in fundamental:
            continue
        reason_norm = _norm_ar_guard(reason)
        if _FUNDAMENTAL_EXCLUSION_RE.search(reason_norm):
            fundamental[s] = reason
        elif _TECHNICAL_ONLY_EXCLUSION_RE.search(reason_norm) or s in healthy_hold_positions:
            technical[s] = healthy_hold_positions.get(s) or reason
        else:
            fundamental[s] = reason

    return fundamental, technical


def _collect_excluded_portfolio_symbols(tool_payloads: List[Dict[str, Any]]) -> Dict[str, str]:
    """Collect symbols explicitly excluded from buying by optimizer or deterministic rotation matrix."""
    fundamental, technical = _classify_excluded_portfolio_symbols(tool_payloads)
    combined = dict(technical)
    combined.update(fundamental)
    return combined


def _collect_ground_truth(
    tool_payloads: List[Dict[str, Any]],
) -> Tuple[List[Tuple[str, str, str]], Set[Tuple[str, str]], bool]:
    stale_stocks: List[Tuple[str, str, str]] = []
    seen_stale_syms: Set[str] = set()
    fetched_currencies: Set[Tuple[str, str]] = set()
    missing_data = False

    def _visit(node: Any, depth: int) -> None:
        nonlocal missing_data
        if depth > 4:
            return
        if isinstance(node, list):
            for item in node:
                _visit(item, depth + 1)
            return
        if not isinstance(node, dict):
            return

        if node.get("suggested_matches"):
            missing_data = True

        sym_raw = node.get("symbol")
        if isinstance(sym_raw, str) and sym_raw.strip():
            sym = sym_raw.strip().upper()
            if node.get("data_is_stale") is True and node.get("stale_data_warning"):
                if sym not in seen_stale_syms:
                    seen_stale_syms.add(sym)
                    stale_stocks.append((sym, str(node.get("date") or "")[:10], str(node["stale_data_warning"])))

            curr = str(node.get("currency") or "").strip()
            has_price_context = (
                node.get("close") is not None
                or node.get("current_price") is not None
                or node.get("fair_value") is not None
                or node.get("support_1") is not None
                or node.get("market_value") is not None
            )
            if curr and has_price_context:
                fetched_currencies.add((sym, curr))

        if isinstance(node.get("stocks"), list):
            for s in node["stocks"]:
                if isinstance(s, dict) and s.get("close") is None:
                    missing_data = True

        for v in node.values():
            if isinstance(v, (dict, list)):
                _visit(v, depth + 1)

    for payload in tool_payloads or []:
        _visit(payload, 0)

    return stale_stocks, fetched_currencies, missing_data


_DISCLAIMER_LINE_RE = re.compile(
    r"ليس(?:ت)?\s+(?:نصيحة|توصية)\s+استثمارية",
    re.IGNORECASE,
)


def _dedupe_trailing_disclaimers(text: str) -> str:
    """Collapse consecutive trailing investment disclaimer footers down to a single clean footer."""
    lines = text.splitlines()
    div_re = re.compile(r"^\s*[-_*]{3,}\s*$")
    content_idx = [
        i for i, ln in enumerate(lines)
        if ln.strip() and not div_re.match(ln)
    ]
    if len(content_idx) < 2:
        return text
    last_i = content_idx[-1]
    prev_i = content_idx[-2]
    if _DISCLAIMER_LINE_RE.search(lines[last_i]) and _DISCLAIMER_LINE_RE.search(lines[prev_i]):
        # Keep the richer disclaimer line (prefer the one without bare markdown italics-only short text)
        keep_last = len(lines[last_i].strip()) >= len(lines[prev_i].strip())
        drop_i = prev_i if keep_last else last_i
        del lines[drop_i]
        cleaned: List[str] = []
        prev_nonempty_is_div = False
        for ln in lines:
            is_div = bool(div_re.match(ln))
            if is_div and prev_nonempty_is_div:
                continue
            cleaned.append(ln)
            if ln.strip():
                prev_nonempty_is_div = is_div
        while cleaned and (not cleaned[-1].strip() or div_re.match(cleaned[-1])):
            cleaned.pop()
        return re.sub(r"\n{3,}", "\n\n", "\n".join(cleaned)).strip()
    return text


def _find_missing_rotation_trades(
    reply: str,
    tool_payloads: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Detect active optimize_portfolio SELL/BUY orders omitted from final tables/prose."""
    seen: Set[str] = set()
    missing: List[Dict[str, Any]] = []
    txt = str(reply or "")
    for pl in (tool_payloads or []):
        if not isinstance(pl, dict):
            continue
        opt = pl.get("optimization")
        if not isinstance(opt, dict):
            continue
        allocs = opt.get("allocations")
        if not isinstance(allocs, list):
            continue
        curr = str(pl.get("currency") or ("ر.س" if str(pl.get("exchange") or "").upper() == "TADAWUL" else "ج.م")).strip()
        for row in allocs:
            if not isinstance(row, dict):
                continue
            sym = str(row.get("symbol") or "").strip().upper()
            action = str(row.get("action") or "").strip().upper()
            if not sym or action not in ("SELL", "BUY") or sym in seen:
                continue
            try:
                delta_sh = int(round(float(row.get("deltaShares") or 0)))
                target_sh = int(round(float(row.get("targetShares") or 0)))
                val = float(row.get("tradeValue") or 0.0)
            except (TypeError, ValueError):
                continue
            if abs(delta_sh) <= 0 or val <= 0:
                continue
            if not re.search(rf"(?<![A-Z0-9]){re.escape(sym)}(?![A-Z0-9])", txt, re.IGNORECASE):
                seen.add(sym)
                missing.append({
                    "symbol": sym,
                    "action": action,
                    "deltaShares": delta_sh,
                    "targetShares": target_sh,
                    "tradeValue": round(val, 2),
                    "currency": curr,
                })
    return missing


def _insert_before_trailing_disclaimer(text: str, block: str) -> str:
    """Insert a reconciliation callout before any trailing disclaimer footer (or append cleanly)."""
    lines = text.splitlines()
    for idx in range(len(lines) - 1, max(-1, len(lines) - 6), -1):
        if lines[idx].strip() and _DISCLAIMER_LINE_RE.search(lines[idx]):
            insert_at = idx
            while insert_at > 0 and not lines[insert_at - 1].strip():
                insert_at -= 1
            head = "\n".join(lines[:insert_at]).rstrip()
            tail = "\n".join(lines[idx:]).strip()
            return f"{head}\n\n{block}\n\n{tail}".strip() if head else f"{block}\n\n{tail}".strip()
    return f"{text.rstrip()}\n\n{block}".strip()


def _extract_single_stock_truth(
    tool_payloads: List[Dict[str, Any]],
) -> Tuple[Optional[Tuple[str, Dict[str, Any]]], bool, bool]:
    """Collect authoritative per-stock truth and dividend context from tool payloads."""
    stock_records: Dict[str, Dict[str, Any]] = {}
    checked_dividends = False
    has_any_upcoming_dividend = False

    def _visit(node: Any, depth: int) -> None:
        nonlocal checked_dividends, has_any_upcoming_dividend
        if depth > 4:
            return
        if isinstance(node, list):
            for item in node:
                _visit(item, depth + 1)
            return
        if not isinstance(node, dict):
            return

        if "upcoming_dividend" in node and isinstance(node.get("upcoming_dividend"), dict) and node["upcoming_dividend"]:
            checked_dividends = True
            has_any_upcoming_dividend = True
        if "upcoming_dividends" in node:
            checked_dividends = True
            if isinstance(node.get("upcoming_dividends"), list) and len(node["upcoming_dividends"]) > 0:
                has_any_upcoming_dividend = True
        if "dividends" in node:
            checked_dividends = True
            if isinstance(node.get("dividends"), list):
                for div_row in node["dividends"]:
                    if isinstance(div_row, dict) and (
                        div_row.get("is_upcoming")
                        or div_row.get("upcoming")
                        or div_row.get("status") in ("upcoming", "pending_pay")
                    ):
                        has_any_upcoming_dividend = True

        sym_raw = node.get("symbol")
        if isinstance(sym_raw, str) and sym_raw.strip():
            sym = sym_raw.strip().upper()
            close_v = node.get("close") if node.get("close") is not None else node.get("current_price")
            has_core = (
                close_v is not None
                or node.get("fair_value") is not None
                or isinstance(node.get("quant_intelligence"), dict)
            )
            if has_core:
                if "payout_ratio_pct" in node or "dividend_yield" in node:
                    checked_dividends = True
                rec = stock_records.setdefault(sym, {})
                if close_v is not None and rec.get("close") is None:
                    try:
                        c_f = float(close_v)
                        if c_f > 0:
                            rec["close"] = c_f
                    except (TypeError, ValueError):
                        pass
                if node.get("date") and not rec.get("date"):
                    rec["date"] = str(node["date"])[:10]
                if node.get("currency") and not rec.get("currency"):
                    rec["currency"] = str(node["currency"]).strip()
                up_raw = node.get("valuation_upside_pct") if node.get("valuation_upside_pct") is not None else node.get("upside_pct")
                if up_raw is not None and rec.get("upside") is None:
                    try:
                        rec["upside"] = float(up_raw)
                    except (TypeError, ValueError):
                        pass
                if node.get("fair_value") is not None:
                    try:
                        fv_v = float(node["fair_value"])
                        if fv_v > 0:
                            fvs = rec.setdefault("valid_fair_values", [])
                            if not any(abs(fv_v - ex) <= 1e-4 for ex in fvs):
                                fvs.append(fv_v)
                            # Prefer authoritative get_fair_value record (which carries `formula_substitution_ar` or `status_ar`)
                            if rec.get("fair_value") is None or node.get("formula_substitution_ar") or node.get("status_ar"):
                                rec["fair_value"] = fv_v
                    except (TypeError, ValueError):
                        pass
                for avg_k in ("ema_50", "ema_200", "vwap_20"):
                    if node.get(avg_k) is not None and rec.get(avg_k) is None:
                        try:
                            av = float(node[avg_k])
                            if av > 0:
                                rec[avg_k] = av
                        except (TypeError, ValueError):
                            pass
                for sl_k in ("stop_loss", "tactical_stop_loss"):
                    if node.get(sl_k) is not None:
                        try:
                            sl_v = float(node[sl_k])
                            if sl_v > 0:
                                rec.setdefault("valid_stops", []).append(sl_v)
                        except (TypeError, ValueError):
                            pass
                for r_k in ("resistance_1", "resistance_2"):
                    if node.get(r_k) is not None:
                        try:
                            r_v = float(node[r_k])
                            if r_v > 0:
                                rec.setdefault("valid_resistances", []).append(r_v)
                        except (TypeError, ValueError):
                            pass
                qi = node.get("quant_intelligence")
                if isinstance(qi, dict) and isinstance(qi.get("monte_carlo"), dict):
                    mc = qi["monte_carlo"]
                    if mc.get("stop_barrier") is not None:
                        try:
                            sb_v = float(mc["stop_barrier"])
                            if sb_v > 0:
                                rec.setdefault("valid_stops", []).append(sb_v)
                        except (TypeError, ValueError):
                            pass
                    if mc.get("target_barrier") is not None:
                        try:
                            tb_v = float(mc["target_barrier"])
                            if tb_v > 0:
                                rec.setdefault("valid_resistances", []).append(tb_v)
                        except (TypeError, ValueError):
                            pass
                    if mc.get("prob_hit_target_first_pct") is not None and rec.get("mc_t") is None:
                        try:
                            rec["mc_t"] = float(mc["prob_hit_target_first_pct"])
                            rec["mc_s"] = float(mc.get("prob_hit_stop_first_pct") or 0.0)
                        except (TypeError, ValueError):
                            pass

        for v in node.values():
            if isinstance(v, (dict, list)):
                _visit(v, depth + 1)

    for payload in tool_payloads or []:
        _visit(payload, 0)

    single = next(iter(stock_records.items())) if len(stock_records) == 1 else None
    return single, checked_dividends, has_any_upcoming_dividend


_STATED_CLOSE_RE = re.compile(
    r"(?:^|\n|\|)\s*(?:\*{0,2}(?:السعر\s+الأخير|السعر\s+الحالي|آخر\s+إغلاق(?:\s+متاح)?)\*{0,2}\s*:?\s*\|?\s*\*{0,2}\s*)(\d[\d,]*(?:\.\d+)?)"
)
_STATED_FV_RE = re.compile(
    r"(?:\*{0,2}(?:القيمة\s+العادلة|السعر\s+العادل)(?:\s+(?:المرجحة|المرجّحة|الأساسية|التقديرية|المحسوبة))?(?:\s*\((?!.*جراهام)[^)\n]{1,28}\))?\*{0,2}\s*:?\s*\|?\s*(?:≈\s*)?\*{0,2}\s*)(\d[\d,]*(?:\.\d+)?)"
)
_STATED_STOP_ROW_RE = re.compile(
    r"(?:^|\n)\s*\|\s*\*{0,2}(?:وقف\s+الخسارة[^\n|]{0,30})\*{0,2}\s*\|\s*\*{0,2}(\d[\d,]*(?:\.\d+)?)"
)
_STATED_RES1_ROW_RE = re.compile(
    r"(?:^|\n)\s*\|\s*\*{0,2}(?:المقاومة\s+الأولى[^\n|]{0,25})\*{0,2}\s*\|\s*\*{0,2}(\d[\d,]*(?:\.\d+)?)"
)
_CHEAP_VALUATION_CUE_RE = re.compile(
    r"(?:سهم\s+رخيص|رخيص\s+جدا|فرصة\s+قيمة\s+بخصم|اقل\s+من\s+قيمته\s+العادلة|تحت\s+القيمة\s+العادلة)"
)
_CHEAP_NEGATION_RE = re.compile(
    r"(?:ليس|ليست|غير|مش|لا\s+يعد|لا\s+تعد|لا\s+يعتبر|لا\s+تعتبر|عكس|بعيد|اعلي\s+من|فوق\s+القيم|متضخم|غالي|غالية|مبالغ|مقارنة\s+ب|تجاهل)"
)
_EXPENSIVE_VALUATION_CUE_RE = re.compile(
    r"(?:سهم\s+متضخم\s+سعريا|اعلي\s+من\s+قيمته\s+العادلة|فوق\s+القيمة\s+العادلة\s+بشكل\s+كبير)"
)
_EXPENSIVE_NEGATION_RE = re.compile(
    r"(?:ليس|ليست|غير|مش|لا\s+يعد|لا\s+تعد|لا\s+يعتبر|لا\s+تعتبر|عكس|اقل\s+من|تحت\s+القيم|رخيص|بخصم|مقارنة\s+ب|تجاهل)"
)
_TABLE_TICKER_STOPWORDS = frozenset({
    "RSI", "EMA", "SMA", "MACD", "EGX", "TASI", "QSE", "DFM", "ADX", "VWAP",
    "ATR", "OBV", "CMF", "ROE", "ROA", "ROIC", "EPS", "EGP", "SAR", "USD",
    "AED", "QAR", "KWD", "BUY", "SELL", "HOLD", "SKIP", "VIP", "PRO", "PDF",
    "DCA", "HRP", "OTC", "TOP", "AVG", "MIN", "MAX", "ALL", "NEW", "PER",
    "YOY", "QOQ", "TTM", "NAV", "FCF", "PEG", "BVPS", "CVAR", "API",
    "STRONG", "WEAK", "HIGH", "LOW", "FAIR", "BULL", "BEAR", "EXIT", "TRIM",
    "WAIT", "PASS", "FAIL", "GOOD", "SAFE", "RISK", "TRAP", "NONE", "TRUE",
    "FALSE", "RVOL", "MFI", "CCI", "ROC", "VOL", "EBITDA", "SHARIA", "GOLD",
    "CASH", "CORE", "WATCH", "OPEN", "LONG", "SHORT", "FLAT",
})
_TABLE_STOCK_ID_HDR_RE = re.compile(
    r"(?:السهم|سهم|الرمز|رمز|الكود|كود|الشركه|شركه|symbol|ticker|stock|code)",
    re.IGNORECASE,
)
_TABLE_DEDICATED_CODE_HDR_RE = re.compile(
    r"(?:الرمز|رمز|الكود|كود|symbol|ticker|code)",
    re.IGNORECASE,
)
_TABLE_NON_ID_HDR_RE = re.compile(
    r"(?:كميه|عدد|مبلغ|حجم|وزن|نسب|اشاره|تقييم|تغير|اجراء|سعر|دعم|مقاوم|وقف|هدف|قيمه|ربح|خسار|عائد|الدفعه|دفعه)",
    re.IGNORECASE,
)
_TABLE_EXPLICIT_CURRENT_PRICE_HDR_RE = re.compile(
    r"(?:السعر\s+الحالي|اخر\s+سعر|سعر\s+الاغلاق|الاغلاق|current\s*price|last\s*close|last\s*price|close)",
    re.IGNORECASE,
)
_TABLE_PRICE_HDR_RE = re.compile(
    r"(?:السعر|الاغلاق|سعر\s+السهم|السعر\s+الحالي|اخر\s+سعر|price|close)",
    re.IGNORECASE,
)
_TABLE_NON_MARKET_PRICE_HDR_RE = re.compile(
    r"(?:شراء|متوسط|تكلف|هدف|وقف|مبلغ|قيم|عادل|ربح|خسار|عائد|توزيع|كوبون|دخول|"
    r"r\s*[:/]\s*r|مخاطر|من\s+(?:الإ|ا)غلاق|سيول[ةه]\s+نسبي[ةه]|r_vol|"
    r"entry|target|stop|fair|avg|average|buy|cost|purchase|dividend|coupon|yield|amount|value|profit|loss|risk\s*/?\s*reward)",
    re.IGNORECASE,
)
_TABLE_MARKET_DATA_HDR_RE = re.compile(
    r"(?:rsi|القيمه\s+العادله|العادله|التغير|ema|الشرعيه|التقييم|السيوله|تجميع|الدعم|المقاومه|الجوده)",
    re.IGNORECASE,
)
_TABLE_TICKER_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])([A-Z]{3,6}|[1-9]\d{3})(?![A-Za-z0-9])")
_TABLE_NUM_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)")


def _collect_all_fetched_stock_grounding(
    tool_payloads: List[Dict[str, Any]],
) -> Tuple[Set[str], Dict[str, Tuple[float, str]]]:
    """Collect every stock symbol and authoritative market price returned by any tool in the current turn."""
    fetched_syms: Set[str] = set()
    fetched_prices: Dict[str, Tuple[float, str]] = {}

    def _visit(node: Any, depth: int) -> None:
        if depth > 5:
            return
        if isinstance(node, list):
            for item in node:
                _visit(item, depth + 1)
            return
        if not isinstance(node, dict):
            return

        sym_raw = node.get("symbol")
        if isinstance(sym_raw, str) and sym_raw.strip():
            full_s = sym_raw.strip().upper()
            base_s = full_s.split(".")[0]
            fetched_syms.add(full_s)
            fetched_syms.add(base_s)
            curr = str(node.get("currency") or "ج.م").strip() or "ج.م"
            for pk in ("close", "current_price", "price", "last_close"):
                pv = node.get(pk)
                if pv is not None:
                    try:
                        pf = float(pv)
                        if pf > 0:
                            fetched_prices.setdefault(full_s, (pf, curr))
                            fetched_prices.setdefault(base_s, (pf, curr))
                            break
                    except (TypeError, ValueError):
                        pass

        for v in node.values():
            if isinstance(v, (dict, list)):
                _visit(v, depth + 1)

    for payload in tool_payloads or []:
        _visit(payload, 0)

    return fetched_syms, fetched_prices



def _collect_tool_levels(tool_payloads: List[Dict[str, Any]]) -> Dict[str, Dict[str, float]]:
    """Authoritative support/resistance per symbol from this turn's tools."""
    candidates: Dict[str, Dict[str, List[Tuple[float, str]]]] = {}
    def _visit(node: Any, depth: int) -> None:
        if depth > 5:
            return
        if isinstance(node, list):
            for item in node:
                _visit(item, depth + 1)
            return
        if not isinstance(node, dict):
            return
        sym = str(node.get("symbol") or "").strip().upper().split(".")[0]
        if sym:
            rec = candidates.setdefault(sym, {})
            method = str(node.get("levels_method") or "")
            for key in ("support_1", "support_2", "resistance_1", "resistance_2"):
                val = node.get(key)
                try:
                    fv = float(val)
                except (TypeError, ValueError):
                    continue
                if fv > 0:
                    rec.setdefault(key, []).append((fv, method))
        for value in node.values():
            if isinstance(value, (dict, list)):
                _visit(value, depth + 1)
    for payload in tool_payloads or []:
        _visit(payload, 0)
    result = {}
    for sym, fields in candidates.items():
        record = {}
        for key, vals in fields.items():
            structural = [v for v, method in vals if method == "ohlcv_structural_20"]
            values = structural or [v for v, _ in vals]
            # No first-found wins on contradictory source values.
            if values and max(values) - min(values) <= max(0.000001, max(values) * 0.00001):
                record[key] = values[0]
        if record:
            result[sym] = record
    return result

def _fix_level_table_values(
    guarded: str, tool_payloads: List[Dict[str, Any]]
) -> Tuple[str, List[str]]:
    """Correct support/resistance table cells that conflict with tool data.

    Only cells in explicit support/resistance columns of a symbol table are
    touched, and only when the tool returned that level for that symbol and
    the stated value differs by more than 2.5%.
    """
    tool_levels = _collect_tool_levels(tool_payloads)
    if not tool_levels or "|" not in guarded:
        return guarded, []
    lines = guarded.splitlines()
    warnings: List[str] = []
    i = 0
    while i < len(lines):
        if not (lines[i].strip().startswith("|") and lines[i].strip().count("|") >= 3):
            i += 1
            continue
        start = i
        while i < len(lines) and lines[i].strip().startswith("|") and lines[i].strip().count("|") >= 3:
            i += 1
        end = i
        if end - start < 3 or "---" not in lines[start + 1]:
            continue
        hdr = [
            _norm_ar_guard(c.strip().replace("*", "").replace("`", "")).replace("ة", "ه").lower()
            for c in lines[start].strip().strip("|").split("|")
        ]
        id_cols = [j for j, h in enumerate(hdr)
                   if _TABLE_STOCK_ID_HDR_RE.search(h) and not _TABLE_NON_ID_HDR_RE.search(h)]
        level_cols: Dict[int, str] = {}
        for j, h in enumerate(hdr):
            if j in id_cols:
                continue
            second = bool(re.search(r"(?:2|٢|الثاني|ثاني)", h))
            if "دعم" in h or "support" in h:
                level_cols[j] = "support_2" if second else "support_1"
            elif "مقاوم" in h or "resistance" in h:
                level_cols[j] = "resistance_2" if second else "resistance_1"
        if not id_cols or not level_cols:
            continue
        for r in range(start + 2, end):
            cells = [c.strip() for c in lines[r].strip().strip("|").split("|")]
            row_sym = None
            for j in id_cols:
                if j >= len(cells):
                    continue
                for tok in _TABLE_TICKER_TOKEN_RE.findall(cells[j].replace("*", "").replace("`", "")):
                    if tok in tool_levels:
                        row_sym = tok
                        break
                if row_sym:
                    break
            if not row_sym:
                continue
            changed = False
            for j, key in level_cols.items():
                if j >= len(cells):
                    continue
                actual = tool_levels[row_sym].get(key)
                m = _TABLE_NUM_RE.search(cells[j].replace("*", "").replace("`", ""))
                if actual is None:
                    continue
                if not m:
                    if cells[j].strip().lower() in {"", "-", "—", "–", "غير متاح", "غير متوفرة", "غير متوفر", "n/a"}:
                        cells[j] = f"{actual:g}"
                        changed = True
                        warnings.append(f"level_table_completed:{row_sym}:{key}")
                    continue
                try:
                    stated = float(m.group(1).replace(",", ""))
                except ValueError:
                    continue
                if stated > 0 and abs(stated - actual) / actual > 0.025:
                    cells[j] = f"{actual:g}"
                    changed = True
                    tag = f"level_table_corrected:{row_sym}:{key}"
                    if tag not in warnings:
                        warnings.append(tag)
            if changed:
                lines[r] = "| " + " | ".join(cells) + " |"
    return "\n".join(lines), warnings


_FAIR_VALUE_CONTRADICTION_PREFIXES = (
    "fair_value_hallucination:",
    "fair_value_direction_fixed:",
    "valuation_direction_contradiction:",
    "fv_denominator_swapped_fixed:",
)


def fair_value_contradiction_warnings(warnings: List[str]) -> List[str]:
    """Guard warnings that mean the draft contradicted tool fair-value data."""
    return [w for w in (warnings or [])
            if any(str(w).startswith(pfx) for pfx in _FAIR_VALUE_CONTRADICTION_PREFIXES)]


def build_fair_value_rephrase_instruction(
    warnings: List[str], tool_payloads: List[Dict[str, Any]]
) -> str:
    """One-shot correction instruction carrying only verified valuation facts."""
    facts = []
    for sym, (close_v, fv_v) in sorted(_collect_symbol_close_fv(tool_payloads).items()):
        rel = "أقل من السعر" if fv_v < close_v else ("أعلى من السعر" if fv_v > close_v else "مساوية للسعر")
        facts.append(f"{sym}: السعر {close_v:g}، القيمة العادلة {fv_v:g} ({rel})")
    return (
        "مسودتك السابقة ناقضت بيانات القيمة العادلة من الأدوات ("
        + ", ".join(fair_value_contradiction_warnings(warnings)[:4])
        + "). أعد صياغة الرد مرة واحدة ملتزمًا بهذه الأرقام فقط: "
        + ("؛ ".join(facts) if facts else "أرقام الأدوات في السياق")
        + ". لا تغيّر اتجاه المقارنة ولا تخترع أرقامًا جديدة."
    )


def _verify_markdown_stock_tables(
    guarded: str,
    tool_payloads: List[Dict[str, Any]],
    market: str = "EGX",
) -> Tuple[str, List[str], bool, bool]:
    """
    Check G (Multi-Stock Price Cross-Verification & Ungrounded History Table Circuit-Breaker):
    1) Verifies every ticker price row in Markdown market tables against live tool_payloads (>5% mismatch flagged).
    2) Quarantines/redacts fabricated numeric columns for stock rows that were NEVER fetched in this turn's tools
       (e.g., LLM hallucinating GSSC = 8.42 instead of 225.25 from truncated chat history).
    Restricts ticker extraction strictly to explicit stock/symbol/code columns so DCA, portfolio quantities,
    entry prices, and English rating/signal labels never trigger false positives.
    """
    lines = guarded.splitlines()
    if len(lines) < 3:
        return guarded, [], False, False

    fetched_syms, fetched_prices = _collect_all_fetched_stock_grounding(tool_payloads)
    has_tool_payloads = bool(tool_payloads)
    mkt_up = str(market or "EGX").strip().upper()

    price_mismatches: List[Tuple[str, float, float, str]] = []
    # (row_idx, sym, price_col, preserve_cols)
    ungrounded_rows: List[Tuple[int, str, int, Set[int]]] = []
    seen_mismatch_syms: Set[str] = set()

    n_lines = len(lines)
    i = 0
    while i < n_lines:
        ln_strip = lines[i].strip()
        if not (ln_strip.startswith("|") and ln_strip.count("|") >= 3):
            i += 1
            continue
        start_idx = i
        while i < n_lines and lines[i].strip().startswith("|") and lines[i].strip().count("|") >= 3:
            i += 1
        end_idx = i
        if end_idx - start_idx < 3:
            continue
        divider_ln = lines[start_idx + 1].strip()
        if "---" not in divider_ln and ":--" not in divider_ln and "--:" not in divider_ln:
            continue

        hdr_cells = [
            _norm_ar_guard(c.strip().replace("*", "").replace("`", "")).replace("ة", "ه").lower()
            for c in lines[start_idx].strip().strip("|").split("|")
        ]

        # 1. Identify explicit stock/symbol/code identifier columns; skip tables with no stock identifier column
        id_cols: List[int] = []
        dedicated_code_cols: Set[int] = set()
        for c_idx, h_txt in enumerate(hdr_cells):
            if _TABLE_STOCK_ID_HDR_RE.search(h_txt) and not _TABLE_NON_ID_HDR_RE.search(h_txt):
                id_cols.append(c_idx)
                if _TABLE_DEDICATED_CODE_HDR_RE.search(h_txt):
                    dedicated_code_cols.add(c_idx)
        if not id_cols:
            continue

        # 2. Identify market close/current price column (prefer explicit current/close header over generic price)
        price_col: Optional[int] = None
        fallback_price_col: Optional[int] = None
        for c_idx, h_txt in enumerate(hdr_cells):
            if c_idx in id_cols:
                continue
            if _TABLE_NON_MARKET_PRICE_HDR_RE.search(h_txt):
                continue
            if _TABLE_EXPLICIT_CURRENT_PRICE_HDR_RE.search(h_txt):
                price_col = c_idx
                break
            if fallback_price_col is None and _TABLE_PRICE_HDR_RE.search(h_txt):
                fallback_price_col = c_idx
        if price_col is None:
            price_col = fallback_price_col
        if price_col is None:
            continue

        has_mkt_cols = any(
            _TABLE_MARKET_DATA_HDR_RE.search(h_txt)
            for c_idx, h_txt in enumerate(hdr_cells)
            if c_idx != price_col and c_idx not in id_cols
        )
        if not has_mkt_cols:
            continue

        # Columns to preserve intact if redacting an ungrounded row (index col '#'/'م' + stock/symbol id cols)
        preserve_cols: Set[int] = set(id_cols)
        if hdr_cells and hdr_cells[0].strip() in ("#", "م", "رقم", "no", "no."):
            preserve_cols.add(0)

        for r_idx in range(start_idx + 2, end_idx):
            raw_cells = [c.strip() for c in lines[r_idx].strip().strip("|").split("|")]
            if price_col >= len(raw_cells):
                continue

            # Extract ticker ONLY from explicit stock/symbol/code identifier columns
            row_sym: Optional[str] = None
            for id_col in id_cols:
                if id_col >= len(raw_cells):
                    continue
                cleaned_cell = raw_cells[id_col].replace("*", "").replace("`", "")
                for tok in _TABLE_TICKER_TOKEN_RE.findall(cleaned_cell):
                    if tok in _TABLE_TICKER_STOPWORDS:
                        continue
                    if tok.isdigit():
                        v_num = int(tok)
                        if v_num < 1010 or (2015 <= v_num <= 2035) or v_num % 1000 == 0:
                            continue
                        # Treat 4-digit numeric token as a ticker only in Tadawul, dedicated code col, or fetched_syms
                        is_saudi_ctx = (
                            mkt_up in ("TADAWUL", "TASI", "SA", "SAUDI")
                            or id_col in dedicated_code_cols
                            or tok in fetched_syms
                            or f"{tok}.SR" in cleaned_cell.upper()
                            or f"{tok}.SA" in cleaned_cell.upper()
                        )
                        if not is_saudi_ctx:
                            continue
                    row_sym = tok
                    break
                if row_sym:
                    break
            if not row_sym:
                continue

            px_cell = raw_cells[price_col].replace("*", "").replace("`", "").strip()
            if not px_cell or px_cell in ("—", "-", "–", "N/A"):
                continue
            m_px = _TABLE_NUM_RE.search(px_cell)
            if not m_px:
                continue
            try:
                stated_px = float(m_px.group(1).replace(",", ""))
            except (TypeError, ValueError):
                continue
            if stated_px <= 0:
                continue

            if row_sym in fetched_prices:
                actual_px, curr = fetched_prices[row_sym]
                if actual_px > 0 and abs(stated_px - actual_px) / actual_px > 0.05:
                    if row_sym not in seen_mismatch_syms:
                        seen_mismatch_syms.add(row_sym)
                        price_mismatches.append((row_sym, stated_px, actual_px, curr))
            elif row_sym not in fetched_syms:
                ungrounded_rows.append((r_idx, row_sym, price_col, preserve_cols))

    out_warnings: List[str] = []
    block_cache = False
    prepended = False
    banners: List[str] = []

    if price_mismatches:
        block_cache = True
        prepended = True
        parts = []
        for sym, st_px, act_px, curr in price_mismatches:
            out_warnings.append(f"multi_stock_price_mismatch:{sym}:stated={st_px}_actual={act_px}")
            parts.append(f"**{sym}** = **{act_px} {curr}**")
        if "تدقيق أسعار الجدول الحتمي" not in guarded:
            banners.append(
                f"> ⚠️ **تدقيق أسعار الجدول الحتمي:** الأسعار الموثّقة في قاعدة البيانات هي: {' | '.join(parts)} — تُعتمد هذه الأرقام على أي رقم مخالف في الجدول."
            )

    if ungrounded_rows and (len(ungrounded_rows) >= 2 or (has_tool_payloads and len(ungrounded_rows) >= 1)):
        block_cache = True
        prepended = True
        ungrounded_syms: List[str] = []
        for r_idx, sym, p_col, keep_cols in ungrounded_rows:
            if sym not in ungrounded_syms:
                ungrounded_syms.append(sym)
            raw_cells = [c.strip() for c in lines[r_idx].strip().strip("|").split("|")]
            redacted: List[str] = []
            for c_pos, c_val in enumerate(raw_cells):
                if c_pos in keep_cols:
                    redacted.append(c_val)
                elif c_pos == p_col:
                    redacted.append("⚠️ غير مُحدّث في هذا الدور")
                else:
                    redacted.append("—")
            lines[r_idx] = "| " + " | ".join(redacted) + " |"
        out_warnings.append(f"ungrounded_stock_table:{','.join(ungrounded_syms[:8])}")
        if "حماية دقة البيانات التلقائية" not in guarded:
            banners.append(
                f"> ⚠️ **حماية دقة البيانات التلقائية:** الأسهم التالية (**{', '.join(ungrounded_syms[:12])}**) لم تُجلب أسعارها أو مؤشراتها من قاعدة البيانات في هذا الدور، "
                "لذلك تم إخفاء أرقامها غير الموثّقة لمنع أي خطأ من الذاكرة — اكتب كود السهم أو «حلل القائمة بالتفصيل» لجلب قراءاتها الحية الدقيقة."
            )

    out_text = "\n".join(lines)
    if banners:
        out_text = "\n".join(banners) + "\n\n" + out_text
    return out_text, out_warnings, block_cache, prepended


_PHANTOM_DIV_RE = re.compile(r"🎁\s*كوبون\s+قادم\s*:")
_MC_PROB_INVERSION_RE = re.compile(
    r"احتمال\s+(?:الصعود|بلوغ\s+الهدف)[^\n]{0,40}(?:أعلى|أكبر)\s+من\s+(?:كسر\s+الوقف|الهبوط)"
)
_INVERTED_BREAKDOWN_STOP_RE = re.compile(
    r"كسر\s+(?:الدعم\s+)?(?P<bold_wrap>\**)(?P<a_s>\d[\d,]*(?:\.\d+)?)(?P=bold_wrap)\s+يفتح(?:\s+الطريق)?\s+(?:لـ\s*|نحو\s+|إلى\s+)?(?P<b_mid>\**)(?P<b_s>\d[\d,]*(?:\.\d+)?)(?P=b_mid)(?:\s*،)?\s*(?:ثم|وكسر|مع\s+كسر)\s+(?:مستوى\s+)?وقف(?:\s+الخسارة)?(?:\s+الصارم|\s+العملي)?(?:\s+عند)?\s+(?P<b_end>\**)(?P<c_s>\d[\d,]*(?:\.\d+)?)(?P=b_end)"
)
_STOP_TO_HIGHER_SUPPORT_RE = re.compile(
    r"(?P<prefix>(?:الوقف|وقف\s+الخسارة)(?:\s+الحقيقي|\s+المحسوب|\s+الصارم)?[^\n\d*]{0,14}\**(?<![\d.])(?P<stop_s>\d[\d,]*(?:\.\d+)?)(?!\s*%)\**[^\n]{0,40}?كسره[^\n]{0,30}?)"
    r"(?<![\u0621-\u064A])(?:الهبوط|هبوط)\s+نحو\s+الدعم\s+(?P<b_sup>\**)(?<![\d.])(?P<sup_s>\d[\d,]*(?:\.\d+)?)(?!\s*%)(?P=b_sup)"
)
_RES_TO_LOWER_EMA_RE = re.compile(
    r"(\**المقاومة(?:\s+الأولى)?\s+(\d[\d,]*(?:\.\d+)?)\**[^\n]{0,95}اختراق[^\n]{0,45})لاختبار\s+\**(?:متوسط\s+)?(EMA\s*(?:200|50))\**\s+عند\s+\**(\d[\d,]*(?:\.\d+)?)\**\s*كعتبة\s+تأكيد\s+أعلى"
)
_INVERTED_OPEN_BEFORE_STOP_RE = re.compile(
    r"(?P<verb>و?يفتح(?:\s+الطريق)?\s+(?:لـ\s*|نحو\s+|إلى\s+)?)"
    r"(?P<b_mid>\**)(?P<b_s>\d[\d,]*(?:\.\d+)?)(?P=b_mid)"
    r"(?:\s*،)?\s*ثم\s+(?:مستوى\s+)?وقف(?:\s+الخسارة)?(?:\s+الصارم|\s+العملي)?(?:\s+عند)?\s+"
    r"(?P<b_end>\**)(?P<c_s>\d[\d,]*(?:\.\d+)?)(?P=b_end)"
)
_INVERTED_BREAKDOWN_PAIR_RE = re.compile(
    r"كسر\s+(?P<w1>\**)(?P<p1>\d[\d,]*(?:\.\d+)?)(?P<l1>\s*\([^)\n]{1,24}\))?(?P=w1)"
    r"\s+ثم\s+"
    r"(?P<w2>\**)(?P<p2>\d[\d,]*(?:\.\d+)?)(?P<l2>\s*\([^)\n]{1,24}\))?(?P=w2)"
)
_FV_PREMIUM_PCT_RE = re.compile(
    r"(?P<prefix>السعر(?:\s+الحالي)?\s+أعلى\s+من\s+القيمة\s+العادلة[^\n%]{0,45}?(?:بنحو|بنسبة|بـ)\s*)"
    r"(?P<b1>\**)(?P<plus>\+?)(?P<pct>\d+(?:\.\d+)?)\s*%(?P<b2>\**)"
)
_BREAKOUT_SAME_TARGET_RE = re.compile(
    r"(?P<head>(?:اختراق|الدخول\s+فوق)\s+(?:المقاومة(?:\s+الأولى)?\s+)?(?P<w0>\**)(?P<brk>\d[\d,]*(?:\.\d+)?)(?P=w0)"
    r"[^\n]{0,95}?(?:الهدف(?:\s+الأول)?|الأهداف)\s*:?\s*)"
    r"(?P<w1>\**)(?P<t1>\d[\d,]*(?:\.\d+)?)(?P=w1)\s*ثم\s+(?P<t2>(?:\**\d[\d,]*(?:\.\d+)?\**|امتداد))"
)
_ENTRY_LOWER_TARGET_RE = re.compile(
    r"(?P<head>(?:استعادة|اختراق|تجاوز|إغلاق\s+فوق)\s+"
    r"(?:(?:متوسط\s+)?(?:EMA\s*(?:20|50|200)|المقاومة(?:\s+الأولى)?)(?:\s+(?:عند|فوق))?\s*)?"
    r"\(?\**(?P<entry>\d[\d,]*(?:\.\d+)?)\**\)?"
    r"[^\n]{0,80}?(?:الهدف\s+الأول|الأهداف)\s*:?\s*)"
    r"(?P<chain>\**\d[\d,]*(?:\.\d+)?\**(?:\s*(?:ثم|←|->|,|و)\s*\**\d[\d,]*(?:\.\d+)?\**){1,3})"
)


def _fix_inverted_level_ordering(text: str) -> Tuple[str, bool]:
    """Deterministically fix mathematically inverted downside/upside level prose (e.g. 'كسر 1.19 يفتح 1.14 ثم وقف 1.1662')."""
    changed = False

    def _repl_breakdown(m: re.Match) -> str:
        nonlocal changed
        bold_wrap = m.group("bold_wrap")
        a_s = m.group("a_s")
        b_mid = m.group("b_mid")
        b_s = m.group("b_s")
        b_end = m.group("b_end")
        c_s = m.group("c_s")
        try:
            a_v = float(a_s.replace(",", ""))
            b_v = float(b_s.replace(",", ""))
            c_v = float(c_s.replace(",", ""))
        except (TypeError, ValueError):
            return m.group(0)
        if a_v > c_v > b_v:
            changed = True
            return (
                f"كسر {bold_wrap}{a_s}{bold_wrap} يفعّل وقف الخسارة الصارم عند {b_end}{c_s}{b_end} "
                f"ثم يفتح الطريق نحو {b_mid}{b_s}{b_mid}"
            )
        return m.group(0)

    def _repl_open_before_stop(m: re.Match) -> str:
        nonlocal changed
        verb = m.group("verb")
        b_mid = m.group("b_mid")
        b_s = m.group("b_s")
        b_end = m.group("b_end")
        c_s = m.group("c_s")
        try:
            b_v = float(b_s.replace(",", ""))
            c_v = float(c_s.replace(",", ""))
        except (TypeError, ValueError):
            return m.group(0)
        if c_v > b_v:
            changed = True
            act = "ويفعّل" if verb.startswith("و") else "يفعّل"
            return f"{act} وقف الخسارة عند {b_end}{c_s}{b_end} ثم يفتح {b_mid}{b_s}{b_mid}"
        return m.group(0)

    def _repl_breakdown_pair(m: re.Match) -> str:
        nonlocal changed
        w1, p1, l1 = m.group("w1"), m.group("p1"), m.group("l1") or ""
        w2, p2, l2 = m.group("w2"), m.group("p2"), m.group("l2") or ""
        try:
            p1_v = float(p1.replace(",", ""))
            p2_v = float(p2.replace(",", ""))
        except (TypeError, ValueError):
            return m.group(0)
        if 0 < p1_v < p2_v and (p2_v / p1_v) <= 1.5:
            changed = True
            return f"كسر {w2}{p2}{l2}{w2} ثم {w1}{p1}{l1}{w1}"
        return m.group(0)

    def _repl_stop_sup(m: re.Match) -> str:
        nonlocal changed
        prefix = m.group("prefix")
        stop_s = m.group("stop_s")
        b_sup = m.group("b_sup")
        sup_s = m.group("sup_s")
        try:
            stop_v = float(stop_s.replace(",", ""))
            sup_v = float(sup_s.replace(",", ""))
        except (TypeError, ValueError):
            return m.group(0)
        if stop_v < sup_v:
            changed = True
            return f"{prefix}الهبوط أسفل الدعم {b_sup}{sup_s}{b_sup}"
        return m.group(0)

    def _repl_res_ema(m: re.Match) -> str:
        nonlocal changed
        prefix, res_s, ema_lbl, ema_s = m.group(1), m.group(2), m.group(3), m.group(4)
        try:
            res_v = float(res_s.replace(",", ""))
            ema_v = float(ema_s.replace(",", ""))
        except (TypeError, ValueError):
            return m.group(0)
        if ema_v < res_v:
            changed = True
            return f"{prefix}للتأكيد بعد تجاوز **{ema_lbl} عند {ema_s}** الذي يسبق المقاومة {res_s}"
        return m.group(0)

    def _repl_breakout_same_target(m: re.Match) -> str:
        nonlocal changed
        head, w0, brk_s, t1_s, t2 = (
            m.group("head"),
            m.group("w0"),
            m.group("brk"),
            m.group("t1"),
            m.group("t2"),
        )
        try:
            brk_v = float(brk_s.replace(",", ""))
            t1_v = float(t1_s.replace(",", ""))
        except (TypeError, ValueError):
            return m.group(0)
        if abs(brk_v - t1_v) > max(brk_v * 0.002, 1e-4):
            return m.group(0)
        if t2 == "امتداد":
            changed = True
            return f"{head}امتداد فوق {w0}{brk_s}{w0}"
        try:
            t2_v = float(t2.replace("*", "").replace(",", ""))
        except (TypeError, ValueError):
            return m.group(0)
        if t2_v > brk_v:
            changed = True
            return f"{head}{t2}"
        return m.group(0)

    def _repl_entry_lower_target(m: re.Match) -> str:
        nonlocal changed
        head, entry_s, chain = m.group("head"), m.group("entry"), m.group("chain")
        try:
            entry_v = float(entry_s.replace(",", ""))
        except (TypeError, ValueError):
            return m.group(0)
        if entry_v <= 0:
            return m.group(0)
        tol = max(entry_v * 0.002, 1e-4)
        tokens = re.findall(r"\**\d[\d,]*(?:\.\d+)?\**", chain)
        if len(tokens) < 2:
            return m.group(0)
        higher_tokens: List[str] = []
        had_invalid = False
        seen_vals: List[float] = []
        for tok in tokens:
            try:
                v = float(tok.replace("*", "").replace(",", ""))
            except (TypeError, ValueError):
                return m.group(0)
            if v <= entry_v + tol:
                had_invalid = True
            elif not any(abs(v - prev) <= tol for prev in seen_vals):
                seen_vals.append(v)
                higher_tokens.append(tok)
        if had_invalid and higher_tokens:
            changed = True
            return f"{head}{' ثم '.join(higher_tokens)}"
        return m.group(0)

    out = _INVERTED_BREAKDOWN_STOP_RE.sub(_repl_breakdown, text)
    out = _INVERTED_OPEN_BEFORE_STOP_RE.sub(_repl_open_before_stop, out)
    out = _INVERTED_BREAKDOWN_PAIR_RE.sub(_repl_breakdown_pair, out)
    out = _STOP_TO_HIGHER_SUPPORT_RE.sub(_repl_stop_sup, out)
    out = _RES_TO_LOWER_EMA_RE.sub(_repl_res_ema, out)
    out = _BREAKOUT_SAME_TARGET_RE.sub(_repl_breakout_same_target, out)
    out = _ENTRY_LOWER_TARGET_RE.sub(_repl_entry_lower_target, out)
    return out, changed


_PIOTROSKI_SCALE_RE = re.compile(
    r"((?:Piotroski(?:\s+F-?Score)?|بيوتروسكي)\s*[:=]?\s*\d)\s*/\s*10(?![\d.])",
    re.IGNORECASE,
)

_TRIM_SELL_CLAUSE_VERB_RE = re.compile(
    r"(?<![\u0621-\u064A])(?:خفف|قلص|تخفيف|تقليص|تصفية|بيع|اخرج\s+من|تخرج\s+من|بع)(?![\u0621-\u064A])"
)
_BUY_CLAUSE_STOP_RE = re.compile(
    r"(?<![\u0621-\u064A])(?:واشتر|وشراء|لشراء|وتعزيز|لتعزيز|وزيادة|لزيادة|واضافة|لاضافة|لتمويل\s+(?:شراء|تعزيز|زيادة)|مقابل\s+(?:شراء|تعزيز|زيادة)|ثم\s+(?:شراء|تعزيز|زيادة|اضافة)|احتفظ|واحتفظ|بدلا\s+من|بدل|عوضا\s+عن)(?![\u0621-\u064A])"
)
_TRIM_NEGATION_PREFIX_RE = re.compile(
    r"(?:لا|لم|لن|مش|غير|عدم|دون|بدون|توقف\s+عن|لا\s+حاجة\s+ل)\s*$"
)
_ABOVE_R1_PROSE_RE = re.compile(
    r"(?P<prefix>و?سعر(?:ها|ه)?\s+)(?:أعلى|اعلى|فوق)\s+من\s+(?P<noun>مقاومت(?:ها|ه)?\s+الأولى|المقاومة\s+الأولى)"
    r"|(?P<brk>اخترق(?:ت)?\s+(?:مقاومت(?:ها|ه)?\s+الأولى|المقاومة\s+الأولى)(?:\s+تقريباً)?)"
)
_R1_NEGATION_BEFORE_RE = re.compile(
    r"(?:لا|لم|لن|ليس|ليست|مش|غير|دون|بدون|ما\s*زال(?:ت)?|قبل|عند|إذا|اذا|لو|شرط|بشرط|انتظر|تحت|أدنى|ادنى|قرب|ملاصق[^\n]{0,12})\s*$"
)
_R1_RHETORICAL_AFTER_RE = re.compile(
    r"^\s*(?:(?:\([^)\n]{1,25}\)|\d[\d,]*(?:\.\d+)?)\s*)*[؟?]\s*لا\b"
)
_LT_ONE_PCT_CHANGE_RE = re.compile(
    r"(?:تغيّ?رات?(?:ها|ه)?|تحركات(?:ها|ه)?)\s+اليومي[ةه]?\s+(?:أقل|اقل|دون)\s+من\s+(?:1|١)\s*%"
)


def _find_rotation_action_contradictions(
    reply: str,
    tool_payloads: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Detect prose telling the user to trim/sell a symbol whose optimize_portfolio order is BUY."""
    buy_orders: Dict[str, int] = {}
    for pl in tool_payloads or []:
        if not isinstance(pl, dict):
            continue
        opt = pl.get("optimization")
        if not isinstance(opt, dict):
            continue
        for row in (opt.get("allocations") or []):
            if not isinstance(row, dict):
                continue
            sym = str(row.get("symbol") or "").strip().upper()
            action = str(row.get("action") or "").strip().upper()
            try:
                delta_sh = int(round(float(row.get("deltaShares") or 0)))
            except (TypeError, ValueError):
                delta_sh = 0
            if sym and action == "BUY" and delta_sh > 0:
                buy_orders[sym] = delta_sh
    if not buy_orders:
        return []

    conflicts: List[Dict[str, Any]] = []
    seen: Set[str] = set()
    buy_sym_re = re.compile(
        r"(?<![A-Z0-9])(" + "|".join(re.escape(s) for s in sorted(buy_orders, key=len, reverse=True)) + r")(?![A-Z0-9])"
    )
    for raw_ln in str(reply or "").splitlines():
        st = raw_ln.strip()
        if not st or st.startswith("|") or st.startswith(">"):
            continue
        for clause in _STRONG_CLAUSE_DELIM_RE.split(raw_ln):
            if not clause or not clause.strip():
                continue
            cl_norm = _norm_ar_guard(clause.replace("*", "").replace("`", ""))
            for vm in _TRIM_SELL_CLAUSE_VERB_RE.finditer(cl_norm):
                before_verb = cl_norm[max(0, vm.start() - 24):vm.start()]
                if _TRIM_NEGATION_PREFIX_RE.search(before_verb):
                    continue
                tail = cl_norm[vm.end():]
                m_stop = _BUY_CLAUSE_STOP_RE.search(tail)
                action_span = tail[:m_stop.start()] if m_stop else tail
                for m_sym in buy_sym_re.finditer(action_span):
                    sym = m_sym.group(1)
                    if sym not in seen:
                        seen.add(sym)
                        conflicts.append({"symbol": sym, "deltaShares": buy_orders[sym]})
    return conflicts


def _collect_screener_stock_facts(
    tool_payloads: List[Dict[str, Any]],
) -> Dict[str, Dict[str, float]]:
    """Collect close, resistance_1, and change_pct per stock symbol across all tool payloads."""
    facts: Dict[str, Dict[str, float]] = {}

    def _visit(node: Any, depth: int) -> None:
        if depth > 5:
            return
        if isinstance(node, list):
            for item in node:
                _visit(item, depth + 1)
            return
        if not isinstance(node, dict):
            return
        sym_raw = node.get("symbol")
        if isinstance(sym_raw, str) and sym_raw.strip():
            full_s = sym_raw.strip().upper()
            base_s = full_s.split(".")[0]
            for s_key in (full_s, base_s):
                rec = facts.setdefault(s_key, {})
                for pk in ("close", "current_price", "price"):
                    if "close" not in rec and node.get(pk) is not None:
                        try:
                            v = float(node[pk])
                            if v > 0:
                                rec["close"] = v
                                break
                        except (TypeError, ValueError):
                            pass
                for rk in ("resistance_1", "resistance1", "r1", "resistance"):
                    if "resistance_1" not in rec and node.get(rk) is not None:
                        try:
                            v = float(node[rk])
                            if v > 0:
                                rec["resistance_1"] = v
                                break
                        except (TypeError, ValueError):
                            pass
                for ck in ("change_pct", "changePct", "daily_change_pct"):
                    if "change_pct" not in rec and node.get(ck) is not None:
                        try:
                            rec["change_pct"] = float(node[ck])
                            break
                        except (TypeError, ValueError):
                            pass
        for v in node.values():
            if isinstance(v, (dict, list)):
                _visit(v, depth + 1)

    for pl in tool_payloads or []:
        _visit(pl, 0)
    return facts


def _verify_screener_prose_claims(
    guarded: str,
    tool_payloads: List[Dict[str, Any]],
) -> Tuple[str, List[str], bool]:
    """Check G2: fix inverted 'above R1' claims when close < r1, and flag '< 1% daily change' misstatements."""
    facts = _collect_screener_stock_facts(tool_payloads)
    if not facts:
        return guarded, [], False
    sym_pat = re.compile(
        r"(?<![A-Z0-9])(" + "|".join(re.escape(s) for s in sorted(facts, key=len, reverse=True)) + r")(?![A-Z0-9])"
    )
    lines = guarded.splitlines()
    warnings: List[str] = []
    block_cache = False

    for idx, ln in enumerate(lines):
        st = ln.strip()
        if not st or st.startswith("|") or st.startswith(">"):
            continue

        # G2a: Check inverted price-vs-R1 claims per clause/segment on this line
        if _ABOVE_R1_PROSE_RE.search(ln):
            segs = re.split(r"(—|،)", ln)
            changed_seg = False
            for s_idx in range(0, len(segs), 2):
                seg = segs[s_idx]
                m_claim = _ABOVE_R1_PROSE_RE.search(seg)
                if not m_claim:
                    continue
                ctx_segs = [seg]
                if s_idx - 2 >= 0 and not sym_pat.search(seg):
                    ctx_segs.append(segs[s_idx - 2])
                matched_syms = sym_pat.findall(" ".join(ctx_segs))
                if not matched_syms:
                    continue
                target_sym = matched_syms[-1]
                sf = facts.get(target_sym) or {}
                c_val, r1_val = sf.get("close"), sf.get("resistance_1")
                if not (c_val and r1_val and c_val < r1_val * 0.995):
                    continue
                before_ctx = seg[max(0, m_claim.start() - 28):m_claim.start()]
                after_ctx = seg[m_claim.end():m_claim.end() + 20]
                if _R1_NEGATION_BEFORE_RE.search(before_ctx) or _R1_RHETORICAL_AFTER_RE.search(after_ctx):
                    continue
                if m_claim.group("brk"):
                    new_seg = _ABOVE_R1_PROSE_RE.sub("اقترب من مقاومته الأولى دون اختراقها", seg, count=1)
                else:
                    new_seg = _ABOVE_R1_PROSE_RE.sub(r"\g<prefix>أدنى من \g<noun>", seg, count=1)
                if new_seg != seg:
                    segs[s_idx] = new_seg
                    changed_seg = True
                    block_cache = True
                    tag = f"price_vs_resistance_inverted:{target_sym}"
                    if tag not in warnings:
                        warnings.append(tag)
            if changed_seg:
                lines[idx] = "".join(segs)
                ln = lines[idx]

        # G2b: Check '< 1%' daily change claims against tool change_pct
        if _LT_ONE_PCT_CHANGE_RE.search(ln):
            bad_notes: List[str] = []
            for sym_m in dict.fromkeys(sym_pat.findall(ln)):
                chg = (facts.get(sym_m) or {}).get("change_pct")
                if chg is not None and abs(chg) >= 1.5:
                    block_cache = True
                    tag = f"change_pct_claim_mismatch:{sym_m}"
                    if tag not in warnings:
                        warnings.append(tag)
                    bad_notes.append(f"{sym_m} تغيّره الفعلي {chg:+.2f}%")
            if bad_notes and "تدقيق التغير:" not in lines[idx]:
                lines[idx] = f"{lines[idx]} (تدقيق التغير: {'، '.join(bad_notes)})"

    return "\n".join(lines), warnings, block_cache


def _fix_single_stock_current_ema_claim(guarded: str, symbol: str, payloads: List[Dict[str, Any]]) -> Tuple[str, bool]:
    """Correct an explicit current-price vs EMA claim from one coherent, dated tool row.

    Not an intent router: this only validates answer text. Never combine a price and
    average from different tool observations; conflicting dates/values fail closed.
    """
    import math
    import datetime
    rows = []
    def visit(node, depth=0):
        if depth > 5:
            return
        if isinstance(node, list):
            for value in node:
                visit(value, depth + 1)
        elif isinstance(node, dict):
            if str(node.get("symbol", "")).strip().upper() == symbol:
                rows.append(node)
            for value in node.values():
                if isinstance(value, (list, dict)):
                    visit(value, depth + 1)
    visit(payloads)
    def positive(value):
        try:
            value = float(value)
            return value if math.isfinite(value) and value > 0 else None
        except (ValueError, TypeError):
            return None
    # Only an answer explicitly quoting the symbol and current price can qualify.
    if not re.search(rf"(?<![A-Z0-9]){re.escape(symbol)}(?![A-Z0-9])", guarded, re.I):
        return guarded, False
    quotes = set()
    for m in re.finditer(r"السعر(?:\s+(?:الحالي|الأخير))?\s*[:=*]*\s*(\d+(?:\.\d+)?)", guarded):
        q = positive(m.group(1))
        if q is not None:
            quotes.add(q)
    if len(quotes) != 1:
        return guarded, False
    price = next(iter(quotes))
    # Match only clauses whose subject is explicitly the price. An adjacent
    # conjunct may follow another verified EMA/VWAP; hypothetical targets are untouched.
    direct = re.compile(
        r"(?P<head>(?:^|[\n،؛:])\s*(?:[-*]+\s*)?(?:و)?السعر(?:\s+(?:الحالي|الأخير))?\s*[:=*]*\s*"
        r"(?:\d+(?:\.\d+)?\s*(?:ج\.م)?\s*)?"
        r"(?:(?:فوق|تحت|أعلى من|أقل من)\s+(?:VWAP|EMA\s*\d{2,3})\s*\([^\n)]*\)\s+و\s*)?)"
        r"(?P<dir>فوق|تحت|أعلى من|أقل من)\s+EMA\s*(?P<period>20|50|200)"
        r"(?:\s*\(\s*(?P<level>\d+(?:\.\d+)?)\s*\))?"
        r"(?:\s*(?:بـ|بنسبة|ب)\s*(?P<pct>[+−-]?\d+(?:\.\d+)?)\s*%)?",
        re.I,
    )
    changed = False
    def validate(match):
        nonlocal changed
        period = int(match.group("period"))
        tuples = set()
        for row in rows:
            close = positive(row.get("close") if row.get("close") is not None else row.get("current_price"))
            avg = positive(row.get(f"ema_{period}"))
            day = str(row.get("date") or "")[:10]
            try:
                datetime.date.fromisoformat(day)
            except ValueError:
                continue
            if close is not None and avg is not None:
                tuples.add((day, close, avg, str(row.get("exchange") or row.get("market") or "").upper()))
        if len(tuples) != 1:
            return match.group(0)
        _, close, avg, _ = next(iter(tuples))
        if abs(close-price) > 1e-8 or abs(close-avg) < 1e-8:
            return match.group(0)
        if match.group("level") is not None and abs(float(match.group("level"))-avg) > 1e-8:
            return match.group(0)
        actual_above = close > avg
        stated_above = match.group("dir") in ("فوق", "أعلى من")
        if actual_above == stated_above:
            return match.group(0)
        direction = "فوق" if actual_above else "تحت"
        # Report a clearly labelled magnitude relative to the average, not a
        # naked, ambiguously signed distance-to-target percentage.
        distance = abs((close-avg)/avg)*100.0
        changed = True
        return f"{match.group('head')}{direction} EMA{period} ({avg:g}) بنسبة {distance:.2f}% من قيمة المتوسط"
    return direct.sub(validate, guarded), changed


def _fix_ema_table_distance_signs(
    guarded: str,
    sym: str,
    close: Optional[float],
    ema_50: Optional[float],
    ema_200: Optional[float],
) -> Tuple[str, bool]:
    """Check F4: fix inverted EMA distance signs in single-stock Markdown level tables."""
    if not close or close <= 0 or (not ema_50 and not ema_200):
        return guarded, False
    lines = guarded.splitlines()
    changed = False
    pct_tok_re = re.compile(r"([+−-])\s*(\d+(?:\.\d+)?)\s*%")

    for idx, ln in enumerate(lines):
        st = ln.strip()
        if not (st.startswith("|") and st.count("|") >= 3):
            continue
        cells = [c.strip() for c in st.strip("|").split("|")]
        if len(cells) < 3:
            continue
        label_norm = cells[0].replace("*", "").replace("`", "").upper()
        # Apply only on dedicated single-MA rows (avoid merged 'EMA50 / EMA200' rows)
        ref_lvl: Optional[float] = None
        if "EMA50" in label_norm and "EMA200" not in label_norm and ema_50 and ema_50 > 0:
            ref_lvl = ema_50
        elif "EMA200" in label_norm and "EMA50" not in label_norm and ema_200 and ema_200 > 0:
            ref_lvl = ema_200
        if not ref_lvl:
            continue

        dist_cell = cells[-1]
        if any(phrase in dist_cell for phrase in ("تحته ب", "فوقه ب", "السعر أدنى", "السعر أعلى")):
            continue
        m_pct = pct_tok_re.search(dist_cell)
        if not m_pct:
            continue
        sign_ch = m_pct.group(1)
        expected_pct = ((ref_lvl - close) / close) * 100.0
        if ref_lvl > close * 1.001 and sign_ch in ("-", "−"):
            cells[-1] = dist_cell[:m_pct.start()] + f"+{abs(expected_pct):.1f}%" + dist_cell[m_pct.end():]
            lines[idx] = "| " + " | ".join(cells) + " |"
            changed = True
        elif ref_lvl < close * 0.999 and sign_ch == "+":
            cells[-1] = dist_cell[:m_pct.start()] + f"-{abs(expected_pct):.1f}%" + dist_cell[m_pct.end():]
            lines[idx] = "| " + " | ".join(cells) + " |"
            changed = True

    return "\n".join(lines), changed


def _to_pos_float_guard(val: Any) -> Optional[float]:
    try:
        if val is None or isinstance(val, bool):
            return None
        num = float(val)
        return num if num > 0 else None
    except (TypeError, ValueError):
        return None


def _collect_above_all_emas_symbols(tool_payloads: List[Dict[str, Any]]) -> set:
    """Collect distinct stock symbols whose ground-truth data shows them above all EMAs."""
    above_syms: set = set()
    if not isinstance(tool_payloads, list):
        return above_syms

    candidates: List[Dict[str, Any]] = []
    for p in tool_payloads:
        if not isinstance(p, dict):
            continue
        if p.get("symbol") or p.get("ticker"):
            candidates.append(p)
        for key in (
            "stocks",
            "holdings",
            "results",
            "recommendations",
            "items",
            "opportunities",
            "accumulation_stocks",
            "data",
            "rows",
            "positions",
            "portfolio",
        ):
            val = p.get(key)
            if isinstance(val, list):
                for item in val:
                    if isinstance(item, dict):
                        candidates.append(item)
            elif isinstance(val, dict) and (val.get("symbol") or val.get("ticker")):
                candidates.append(val)

    for row in candidates:
        sym = str(row.get("symbol") or row.get("ticker") or "").strip().upper()
        if not sym:
            continue
        above_flag = row.get("above_all_emas")
        if above_flag is True:
            above_syms.add(sym)
            continue
        if above_flag is False:
            continue

        above_50 = row.get("above_ema50")
        above_200 = row.get("above_ema200")
        close_f = _to_pos_float_guard(row.get("close") or row.get("last_price") or row.get("price"))
        ema20 = _to_pos_float_guard(row.get("ema_20") or row.get("ema20"))
        ema50 = _to_pos_float_guard(row.get("ema_50") or row.get("ema50"))
        ema200 = _to_pos_float_guard(row.get("ema_200") or row.get("ema200"))

        if above_50 is True and above_200 is True:
            if ema20 is None or (close_f is not None and close_f >= ema20):
                above_syms.add(sym)
                continue

        if close_f and ema50 and ema200 and close_f >= ema50 and close_f >= ema200:
            if ema20 is None or close_f >= ema20:
                above_syms.add(sym)

    return above_syms


_ONLY_CONJUNCTION_RE = re.compile(
    r"(?:بجانب|إلى\s+جانب|الى\s+جانب|بالإضافة\s+إلى|بالاضافة\s+الى|\bمع\s+#?[A-Z0-9]{2,10}\b)"
)
_ONLY_STOCK_RE = re.compile(r"(?:السهم\s+الوحيد|الوحيد\s+في\s+(?:محفظتك|القائمة|السوق))")
_ONLY_ABOVE_EMAS_RE = re.compile(
    r"(?:السهم\s+)?الوحيد[^\n]{0,45}(?:فوق(?:\s+كل)?\s+المتوسطات|فوق\s+(?:جميع\s+)?EMA|أعلى\s+(?:كل\s+)?المتوسطات)"
)
_ONLY_POSITIVE_FV_RE = re.compile(
    r"(?:السهم\s+)?الوحيد[^\n]{0,45}(?:فارق\s+تقييمي\s+إيجابي|تقييم\s+إيجابي|قيمة\s+عادلة\s+أعلى|بخصم\s+عن\s+القيمة\s+العادلة)"
)
_TEXT_POS_FV_BLOCK_RE = re.compile(
    r"\*\*#?(?P<sym>[A-Z0-9]{2,10})\b[^\n]{0,120}\n(?:[^\n]{0,180}\n){0,2}[^\n]{0,160}القيمة\s+العادلة\s+\d[\d,]*(?:\.\d+)?[^\n]{0,35}\(\+\d+(?:\.\d+)?%\)"
)
_ONLY_NEGATION_RE = re.compile(r"(?:ليس|ليست|غير\s+الوحيد|يُمنع|يمنع)")


def _collect_positive_fv_symbols(tool_payloads: List[Dict[str, Any]], text: str) -> set:
    """Collect distinct symbols whose fair value strictly exceeds price (> +0.5% upside)."""
    pos_syms: set = set()
    if isinstance(tool_payloads, list):
        candidates: List[Dict[str, Any]] = []
        for p in tool_payloads:
            if not isinstance(p, dict):
                continue
            if p.get("symbol") or p.get("ticker"):
                candidates.append(p)
            for key in (
                "stocks",
                "holdings",
                "results",
                "recommendations",
                "items",
                "opportunities",
                "accumulation_stocks",
                "data",
                "rows",
                "positions",
                "portfolio",
            ):
                val = p.get(key)
                if isinstance(val, list):
                    for item in val:
                        if isinstance(item, dict):
                            candidates.append(item)
                elif isinstance(val, dict) and (val.get("symbol") or val.get("ticker")):
                    candidates.append(val)
        for row in candidates:
            sym = str(row.get("symbol") or row.get("ticker") or "").strip().upper()
            if not sym:
                continue
            up = _to_pos_float_guard(
                row.get("valuation_upside_pct")
                if row.get("valuation_upside_pct") is not None
                else row.get("upside_pct")
            )
            if up is not None and up > 0.5:
                pos_syms.add(sym)
                continue
            fv = _to_pos_float_guard(row.get("fair_value"))
            close_f = _to_pos_float_guard(row.get("close") or row.get("last_price") or row.get("price"))
            if fv and close_f and fv > close_f * 1.005:
                pos_syms.add(sym)
    for m_txt in _TEXT_POS_FV_BLOCK_RE.finditer(text or ""):
        pos_syms.add(m_txt.group("sym").upper())
    return pos_syms


def _fix_contradictory_only_stock_claims(
    text: str, tool_payloads: List[Dict[str, Any]]
) -> Tuple[str, List[str]]:
    """Rewrite self-contradictory or false 'السهم الوحيد' claims (Check F4a/F4b/F4c)."""
    if not text:
        return text, []

    above_all_syms = _collect_above_all_emas_symbols(tool_payloads)
    multi_above_emas = len(above_all_syms) >= 2
    multi_pos_fv = len(_collect_positive_fv_symbols(tool_payloads, text)) >= 2
    lines = text.splitlines()
    f4a_fixed = False
    f4b_fixed = False
    f4c_fixed = False

    for idx, line in enumerate(lines):
        stripped = line.lstrip()
        if not stripped or stripped.startswith(">"):
            continue
        if _ONLY_NEGATION_RE.search(line):
            continue

        updated = line
        if _ONLY_STOCK_RE.search(updated) and _ONLY_CONJUNCTION_RE.search(updated):
            new_line = re.sub(r"السهم\s+الوحيد", "أحد الأسهم", updated)
            if new_line == updated:
                new_line = re.sub(
                    r"الوحيد(\s+في\s+(?:محفظتك|القائمة|السوق))",
                    r"ضمن الأسهم\1",
                    updated,
                )
            if new_line != updated:
                updated = new_line
                f4a_fixed = True

        if multi_above_emas and _ONLY_ABOVE_EMAS_RE.search(updated):
            new_line = re.sub(
                r"(?:السهم\s+)?الوحيد(?=[^\n]{0,45}(?:المتوسطات|EMA))",
                "من بين الأسهم",
                updated,
            )
            if new_line != updated:
                updated = new_line
                f4b_fixed = True

        if multi_pos_fv and _ONLY_POSITIVE_FV_RE.search(updated):
            new_line = re.sub(
                r"(?:السهم\s+)?الوحيد(?=[^\n]{0,45}(?:فارق\s+تقييمي|تقييم\s+إيجابي|قيمة\s+عادلة|القيمة\s+العادلة))",
                "من بين الأسهم",
                updated,
            )
            if new_line != updated:
                updated = new_line
                f4c_fixed = True

        if updated != line:
            lines[idx] = updated

    warnings: List[str] = []
    if f4a_fixed:
        warnings.append("contradictory_only_stock_fixed")
    if f4b_fixed:
        warnings.append("false_only_above_emas_fixed")
    if f4c_fixed:
        warnings.append("false_only_positive_fv_fixed")
    return "\n".join(lines), warnings


# ── Internal review/repair narration leak sanitizer ─────────────────────────
# The planner/review policy occasionally bleeds its own instructions into the
# final answer (e.g. "لكن لا وصف لأي منها بـ«الوحيد»" or "نُقلت الصفة لكل سهم
# على حدة دون حصرها في سهم واحد"). These are internal meta notes, not user
# content, and must never reach the customer.
_INTERNAL_NARRATION_CUES = (
    "نُقلت الصفة",
    "نقلت الصفة",
    "لا وصف لأي",
    "دون حصرها في سهم واحد",
    "دون حصرها في سهم",
    "تم تصحيح الرد",
    "تم تعديل الرد",
    "أعدت صياغة",
    "أُعيدت صياغة",
    "وفق سياسة المراجعة",
    "سياسة المراجعة",
    "المراجعة الداخلية",
    "كما هو مطلوب في التعليمات",
)

# Cues that are only meta when the same line also talks about the reply/text.
_WEAK_NARRATION_CUES = (
    "تم تصحيح الرد",
    "تم تعديل الرد",
    "أعدت صياغة",
    "أُعيدت صياغة",
    "وفق سياسة المراجعة",
    "سياسة المراجعة",
    "المراجعة الداخلية",
    "كما هو مطلوب في التعليمات",
)
_SELF_REFERENCE_CUES = ("الرد", "الصياغة", "الإجابة", "النص")


def _is_narration_line(line: str) -> bool:
    if not line:
        return False
    if any(cue in line for cue in _WEAK_NARRATION_CUES):
        return any(ref in line for ref in _SELF_REFERENCE_CUES)
    return any(
        cue in line
        for cue in (
            "نُقلت الصفة",
            "نقلت الصفة",
            "لا وصف لأي",
            "دون حصرها في سهم واحد",
            "دون حصرها في سهم",
        )
    )

_INTERNAL_NARRATION_PATTERNS = (
    re.compile(r"\s*[—–\-]\s*لكن\s+لا\s+وصف\s+لأي[^،.;\n]{0,80}[،.;]?"),
    re.compile(r"\s*[—–\-]\s*نُقلت\s+الصفة[^)\n]{0,160}"),
    re.compile(r"\s*[—–\-]\s*نقلت\s+الصفة[^)\n]{0,160}"),
    re.compile(r"\s*[—–\-]\s*دون\s+حصرها\s+في\s+سهم\s+واحد"),
    re.compile(r"\s*[—–\-]\s*(?:تم\s+(?:تصحيح|تعديل)\s+(?:الرد|الصياغة))[^.\n]{0,90}\.?"),
    re.compile(r"\s*[—–\-]\s*(?:أعدت|أُعيدت)\s+صياغة[^.\n]{0,90}\.?"),
    re.compile(r"\s*[—–\-]\s*وفق\s+سياسة\s+المراجعة[^.\n]{0,90}\.?"),
    re.compile(r"\s*[—–\-]\s*المراجعة\s+الداخلية[^.\n]{0,90}\.?"),
    re.compile(r"\s*[—–\-]\s*كما\s+هو\s+مطلوب\s+في\s+التعليمات[^.\n]{0,90}\.?"),
    # Fallback when the cue is not dash-prefixed (e.g. inside a comma clause).
    re.compile(r"،\s*لا\s+وصف\s+لأي[^،.;\n]{0,80}(?=[،.;])"),
    re.compile(r"،\s*دون\s+حصرها\s+في\s+سهم\s+واحد"),
)


def _strip_internal_review_narration(text: str) -> Tuple[str, bool]:
    """Remove leaked internal review/repair meta-commentary from the reply text."""
    if not text or not any(cue in text for cue in _INTERNAL_NARRATION_CUES):
        return text, False
    changed = False
    out_lines: List[str] = []
    for raw_line in text.splitlines():
        line = raw_line
        if _is_narration_line(line):
            for pat in _INTERNAL_NARRATION_PATTERNS:
                new_line = pat.sub("", line)
                if new_line != line:
                    line = new_line
                    changed = True
            # Tidy spacing/punctuation left behind by clause removal.
            line = re.sub(r"\s+([،.;])", r"\1", line)
            line = re.sub(r"[ \t]{2,}", " ", line).rstrip()
            # If the line became an empty parenthetical/bullet, drop it.
            if re.fullmatch(r"[\s*_\-•()]*", line):
                changed = True
                continue
        out_lines.append(line)
    if not changed:
        return text, False
    return "\n".join(out_lines), True


_BROKEN_QUOTE_ASTERISKS_RE = re.compile(r"^>\s*\*{2,}\s*")


def _fix_broken_quote_markdown(text: str) -> Tuple[str, bool]:
    """Repair broken blockquotes such as `> **** - ...` that render literally."""
    if not text or "****" not in text:
        return text, False
    changed = False
    out_lines: List[str] = []
    for line in text.splitlines():
        if _BROKEN_QUOTE_ASTERISKS_RE.match(line):
            new_line = _BROKEN_QUOTE_ASTERISKS_RE.sub("> ", line)
            changed = True
            if new_line.strip() in ("", ">"):
                continue
            out_lines.append(new_line)
        else:
            out_lines.append(line)
    if not changed:
        return text, False
    return "\n".join(out_lines), True


# A direct RSI reading only: "RSI 37.4", "RSI = 37.4", "RSI (14): 37.4".
# Threshold phrasings ("RSI فوق 70", "RSI>70") are NOT readings and must not be
# parsed as one — doing so flipped the label on lines whose real value was valid.
_RSI_VALUE_RE = re.compile(
    r"RSI\s*(?:\(\s*14\s*\))?\s*(?:عند|عندما|هو|تبلغ|=|:|：)?\s*(\d{1,3}(?:\.\d+)?)", re.I
)
# "ليس تشبع بيعي", "دون تشبع شرائي", "لا تشبع بيعي" are already correct statements.
_RSI_NEGATION_BEFORE_RE = re.compile(r"(?:ليس|ليست|دون|غير|بدون|بلا|لا)\s*$")
# Non-threshold labels used where the threshold label is mandatory.
_RSI_STRENGTH_RE = re.compile(r"قوة\s+نسبية(?:\s+(?:مرتفعة|عالية|قوية|واضحة))?")
_RSI_WEAKNESS_RE = re.compile(r"ضعف\s+نسبي(?:\s+(?:حاد|واضح|شديد))?")
# "قوة نسبية، لم يصل قوة نسبية" is a duplicated phrase produced by the model.
_DUP_RSI_PHRASE_RE = re.compile(r"(قوة\s+نسبية|ضعف\s+نسبي)\s*[،,]\s*(?:لم\s+يصل|ولا)\s*\1")
# Lines that compare two tickers can carry a label that belongs to the other
# stock, so the directional rewrite must skip them.
_TICKER_LIKE_RE = re.compile(r"\b[A-Z]{3,5}\b")
_TECH_ACRONYMS = {
    "RSI", "EMA", "MACD", "VWAP", "ATR", "CMF", "ADX", "CCI", "ROC",
    "OBV", "SMA", "BB", "EGX", "TASI", "QSE", "DFM", "USD", "EGP", "IPO",
    "SMC", "AI",
}


def _align_rsi_label(line: str, pattern: str, replacement: str) -> Tuple[str, bool]:
    """Replace a misused label unless it is already negated in the sentence."""
    changed = False

    def _sub(match: "re.Match[str]") -> str:
        nonlocal changed
        before = line[max(0, match.start() - 14):match.start()]
        if _RSI_NEGATION_BEFORE_RE.search(before):
            return match.group(0)
        changed = True
        return replacement

    new_line = re.sub(pattern, _sub, line)
    return new_line, changed


_DISPLAY_NUMBER_TRANS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹٫٬", "01234567890123456789.,")
_RSI_ASSERTION_RE = re.compile(
    r"(?P<neg>(?:ليس|ليست|لا|مش)\s+)?(?P<rel>أقل\s+من|اقل\s+من|أدنى\s+من|ادنى\s+من"
    r"|أعلى\s+من|اعلى\s+من|أكثر\s+من|اكثر\s+من|دون|تحت|فوق|<=|>=|[<>≤≥])"
    r"\s*(?P<bound>30|70)(?!\d|[.,]\d)",
)
_RSI_SCOPE_BREAK_RE = re.compile(
    r"\b(?:إذا|اذا|لو|بشرط|يشترط|شرط|حتى|قبل|بعد|أمس|امس|سابقاً|سابقا|سابق|السابق|كان|"
    r"عندها|تجاوز|يتجاوز|يهبط|يرتفع|ينخفض|أو)\b"
)
_RSI_ADJACENT_LABEL_RE = re.compile(
    r"[\s()*_:،,–—=\-]*(?:(?:في\s+(?:منطقة|نطاق)|بمنطقة|ضمن|"
    r"(?:ضعف|قوة)\s+نسبي[ةه]?|تشبع\s+(?:بيعي|شرائي))[\s()*_:،,–—=\-]*)*"
)


def _fix_explicit_rsi_threshold_claims(
    text: str, tool_payloads: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[str, bool]:
    """Reconcile literal comparisons against a reading or unambiguous same-stock evidence.

    This is an assertion check, not an intent router. Keep conditional rules
    and other dates/assets untouched; a naked threshold is not an RSI reading.
    """
    observations: Dict[str, Set[float]] = {}
    for payload in tool_payloads or []:
        if not isinstance(payload, dict):
            continue
        for row in (payload.get("stocks") or []):
            if not isinstance(row, dict) or not row.get("symbol"):
                continue
            sym = str(row["symbol"]).strip().upper()
            raw = row.get("rsi_14")
            try:
                value = float(raw) if not isinstance(raw, bool) else -1
            except (ValueError, TypeError, OverflowError):
                continue
            if 0 <= value <= 100 and re.fullmatch(r"[A-Z0-9][A-Z0-9._-]{0,15}", sym):
                observations.setdefault(sym, set()).add(value)

    def symbols_in(line: str) -> Set[str]:
        return {
            sym for sym in observations
            if re.search(rf"(?<![A-Z0-9]){re.escape(sym)}(?![A-Z0-9])", line, re.I)
        }

    changed = False
    lines = []
    for line in text.splitlines(keepends=True):
        # Keep the normalized view length-aligned so we only replace the claim.
        view = line.translate(_DISPLAY_NUMBER_TRANS).translate(str.maketrans({"*": " ", "`": " "}))
        tokens = list(re.finditer(r"(?<![A-Z0-9])RSI(?![A-Z0-9])", view, re.I))
        if len(tokens) != 1:
            lines.append(line)
            continue
        rsi = tokens[0]
        if _RSI_SCOPE_BREAK_RE.search(view[max(0, rsi.start()-80):rsi.start()]):
            lines.append(line)
            continue
        attached = symbols_in(view)
        if not attached and len(observations) == 1 and not (
            set(_TICKER_LIKE_RE.findall(view)) - _TECH_ACRONYMS
        ):
            attached = set(observations)
        values = observations.get(next(iter(attached))) if len(attached) == 1 else None
        source_value = next(iter(values)) if values is not None and len(values) == 1 else None
        reading = _RSI_VALUE_RE.match(view, rsi.start())
        if reading:
            literal = reading.group(1)
            value = float(literal)
            places = len(literal.partition(".")[2])
            if source_value is not None and abs(source_value - value) <= 0.5 * 10 ** -places + 1e-8:
                value = source_value
            start = reading.end()
        elif source_value is not None:
            value, start = source_value, rsi.end()
        else:
            lines.append(line)
            continue
        claim = _RSI_ASSERTION_RE.search(view, start, min(len(view), start + 85))
        # Attach the inequality to RSI only within the same local indicator
        # phrase, never to a different number elsewhere in the same sentence.
        if (
            claim is None or not 0 <= value <= 100 or len(attached) > 1
            or not _RSI_ADJACENT_LABEL_RE.fullmatch(view[start:claim.start()])
            or re.match(r"\s*(?:يوم|جلس|%|جنيه|ج\.م|سهم|نقط)", view[claim.end():])
            or not reading and not re.search(r"ضعف|قوة|تشبع", view[start:claim.start()])
        ):
            lines.append(line)
            continue
        bound = float(claim.group("bound"))
        rel = claim.group("rel")
        below = (
            rel in ("دون", "تحت", "<", "<=", "≤")
            or rel.startswith(("أقل", "اقل", "أدنى", "ادنى"))
        )
        inclusive = rel in ("<=", "≤", ">=", "≥")
        true_relation = value < bound if below else value > bound
        true_relation = true_relation or (inclusive and value == bound)
        if true_relation == (not bool(claim.group("neg"))):
            lines.append(line)
            continue
        actual = "أقل من" if value < bound else "أعلى من" if value > bound else "عند مستوى"
        lines.append(line[:claim.start()] + f"{actual} {claim.group('bound')}" + line[claim.end():])
        changed = True
    return "".join(lines), changed


def _fix_rsi_extreme_labels(text: str) -> Tuple[str, bool]:
    """RSI < 30 is oversold and RSI > 70 is overbought; correct labels both ways.

    The replacement is a plain noun phrase (no nested parentheses) so that
    sentences such as "RSI 67.0 | قوة نسبية (دون تشبع شرائي)" stay readable, and
    negated labels are left untouched. The threshold is enforced symmetrically:
    a line with RSI > 70 may not call it "قوة نسبية", and RSI < 30 may not call
    it "ضعف نسبي".
    """
    if not text or not any(
        token in text
        for token in ("تشبع بيعي", "تشبع شرائي", "قوة نسبية", "ضعف نسبي")
    ):
        return text, False
    changed = False
    out_lines: List[str] = []
    for line in text.splitlines():
        has_overbought = "تشبع شرائي" in line
        has_oversold = "تشبع بيعي" in line
        has_strength = "قوة نسبية" in line
        has_weakness = "ضعف نسبي" in line
        if (
            has_overbought
            or has_oversold
            or ((has_strength or has_weakness) and "تشبع" not in line)
        ):
            m = _RSI_VALUE_RE.search(line)
            val: Optional[float] = None
            if m:
                try:
                    parsed = float(m.group(1))
                except (TypeError, ValueError):
                    parsed = None
                if parsed is not None and 0.0 <= parsed <= 100.0:
                    val = parsed
            if val is not None:
                tickers = set(_TICKER_LIKE_RE.findall(line)) - _TECH_ACRONYMS
                compares_two_symbols = len(tickers) >= 2
                if has_oversold and val >= 30.0:
                    line, fixed = _align_rsi_label(
                        line, r"تشبع\s+بيعي(?:\s+حاد)?(?:\s+واضح)?", "ضعف نسبي"
                    )
                    changed = changed or fixed
                if has_overbought and val <= 70.0:
                    line, fixed = _align_rsi_label(
                        line, r"تشبع\s+شرائي(?:\s+حاد)?(?:\s+واضح)?", "قوة نسبية"
                    )
                    changed = changed or fixed
                if (
                    val > 70.0
                    and has_strength
                    and not has_overbought
                    and not compares_two_symbols
                ):
                    line, fixed = _align_rsi_label(
                        line, _RSI_STRENGTH_RE.pattern, "تشبع شرائي"
                    )
                    changed = changed or fixed
                if (
                    val < 30.0
                    and has_weakness
                    and not has_oversold
                    and not compares_two_symbols
                ):
                    line, fixed = _align_rsi_label(
                        line, _RSI_WEAKNESS_RE.pattern, "تشبع بيعي"
                    )
                    changed = changed or fixed
        out_lines.append(line)
    if not changed:
        return text, False
    return "\n".join(out_lines), True


_INDEX_CLOSE_ASSERTION_RE = re.compile(
    r"(?:[أا]غلق|[أا]قفل)(?:\s+(?:أمس|امس|اليوم))?\s+(?:عند|على)"
    r"|[إا](?:غلاق|قفال)(?:[ًا]*)\s+(?:نهائي[ًاأ]*|مؤكد[ًاأ]*|رسمي[ًاأ]*|جلسة\s+مكتملة)",
    re.I,
)
_INDEX_ASSERTION_NEGATED_RE = re.compile(
    r"(?:ليس[ت]?|لا\s+يمثل|لا\s+يُ?عدّ?|غير|لم\s+يتأكد)[ *`_():]*$"
)


def _fix_unverified_index_close_claims(
    text: str, tool_payloads: List[Dict[str, Any]],
) -> Tuple[str, bool]:
    """A sourced index observation may not be called final without exact-row evidence."""
    observations = []
    for payload in tool_payloads or []:
        if not isinstance(payload, dict) or payload.get("index_close_verified") is not False:
            continue
        name, day = str(payload.get("index_name") or ""), str(payload.get("date") or "")
        if not re.fullmatch(r"[A-Z0-9 ]{2,15}", name) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            continue
        raw = next((payload.get(k) for k in ("index_close", "egx30_close", "tasi_close") if payload.get(k) is not None), None)
        value = _to_pos_float_guard(raw)
        if value is not None:
            observations.append((name, value, day))
    if not observations:
        return text, False

    changed = False
    lines = []
    for line in text.splitlines(keepends=True):
        view = line.translate(_DISPLAY_NUMBER_TRANS)
        dates = set(re.findall(r"\d{4}-\d{2}-\d{2}", view))
        quoted_numbers = re.findall(rf"(?<![\d.,])({_IDX_MAG_RE})(?!\d|[.,]\d)", view)
        for name, value, day in observations:
            parts = re.findall(r"[A-Z]+|[0-9]+", name)
            name_pattern = rf"(?<![A-Z0-9]){'[ ]*'.join(map(re.escape, parts))}(?![A-Z0-9])"
            is_named = re.search(name_pattern, view, re.I)
            if dates - {day} or not (
                is_named or len(observations) == 1
                and re.search(r"المؤشر", view) and not re.search(_IDX_NAME_RE, view, re.I)
            ):
                continue
            if not any(
                abs(float(raw.replace(",", "")) - value) <= 0.5 * 10 ** -len(raw.partition(".")[2]) + 1e-8
                for raw in quoted_numbers
            ):
                continue

            def _replace(m):
                nonlocal changed
                if _INDEX_ASSERTION_NEGATED_RE.search(line[max(0, m.start()-35):m.start()]):
                    return m.group(0)
                changed = True
                if m.group(0).startswith(("أغلق", "اغلق", "أقفل", "اقفل")):
                    return f"سجّل في لقطة {day} غير المؤكدة كإغلاق عند"
                return "لقطة غير مؤكدة كإغلاق"

            line = _INDEX_CLOSE_ASSERTION_RE.sub(_replace, line)
            break
        lines.append(line)
    return "".join(lines), changed


def _has_stale_quote_payload(tool_payloads: List[Dict[str, Any]]) -> bool:
    """Return True when any tool payload explicitly marks an old quote date."""

    def _visit(node: Any, depth: int) -> bool:
        if depth > 4:
            return False
        if isinstance(node, list):
            return any(_visit(item, depth + 1) for item in node)
        if not isinstance(node, dict):
            return False
        if node.get("quote_is_stale") is True or node.get("quote_stale_note_ar"):
            return True
        return any(
            _visit(value, depth + 1)
            for value in node.values()
            if isinstance(value, (dict, list))
        )

    return any(_visit(payload, 0) for payload in (tool_payloads or []))


_FV_CLAUSE_DIR_RE = re.compile(
    r"((?:القيمة\s+العادلة|السعر\s+العادل|عادلة)(?:[^.\n|;؛]|\.(?=\d|م)){0,55}?)(أعلى|أقل)(\s+من\s+السعر)"
)


# A bare group statement applies the same direction to every listed stock.
# Keep this narrow: a line that contains separate numbers/claims is not a group.
_FV_GROUP_RELATION_RE = re.compile(
    r"^(?P<lead>\s*(?:[-•]\s+)?)"
    r"(?P<symbols>[A-Z][A-Z0-9]{1,11}(?:\s*(?:/|،|,|و|&)\s*[A-Z][A-Z0-9]{1,11})+)"
    r"\s*(?::\s*|\s+)(?:القيمة\s+العادلة|السعر\s+العادل)\s+(?P<rel>أعلى|أقل)"
    r"\s+من\s+السعر(?:\s+الحالي)?[.!؟]?\s*$",
)


def _collect_symbol_close_fv(tool_payloads: List[Dict[str, Any]]) -> Dict[str, Tuple[float, float]]:
    """Collect authoritative `(close, fair_value)` pairs across all stock payloads in a turn."""
    out: Dict[str, Tuple[float, float]] = {}

    def _visit(node: Any, depth: int = 0) -> None:
        if depth > 6:
            return
        if isinstance(node, list):
            for it in node:
                _visit(it, depth + 1)
            return
        if not isinstance(node, dict):
            return
        raw_sym = node.get("symbol")
        if isinstance(raw_sym, str) and raw_sym.strip():
            sym = raw_sym.strip().upper().split(".")[0]
            close_v = _to_pos_float_guard(
                node.get("close") if node.get("close") is not None else node.get("current_price")
            )
            fv_v = _to_pos_float_guard(node.get("fair_value"))
            if close_v is not None and fv_v is not None:
                out[sym] = (close_v, fv_v)
        for v in node.values():
            if isinstance(v, (dict, list)):
                _visit(v, depth + 1)

    for pl in tool_payloads or []:
        _visit(pl, 0)
    return out


def _valuation_line_symbols(line: str, symbol_values: Dict[str, Tuple[float, float]]) -> List[str]:
    upper = line.upper()
    return [sym for sym in symbol_values if re.search(rf"(?<![A-Z0-9]){re.escape(sym)}(?![A-Z0-9])", upper)]


def _fix_fair_value_direction_inversion(
    reply: str,
    tool_payloads: List[Dict[str, Any]],
) -> Tuple[str, List[str]]:
    """
    Fix inverted fair-value-vs-price prose statements such as:
    - 'القيمة العادلة 15.65 ج.م (أعلى من السعر بـ6.3%)' when fair_value=15.65 < close=16.71.
    - 'القيمة العادلة 9.72 ج.م (−16.3%) أعلى من السعر الحالي' when fair_value=9.72 < close=11.61.
    Never alters valid 'السعر الحالي أعلى من القيمة العادلة' clauses.
    """
    if not reply or not _FV_CLAUSE_DIR_RE.search(reply):
        return reply, []
    sym_map = _collect_symbol_close_fv(tool_payloads)
    if not sym_map:
        return reply, []

    warnings_out: List[str] = []
    lines = reply.splitlines()
    new_lines: List[str] = []
    active_symbol: Optional[str] = None
    for ln in lines:
        # Match an evidence ticker in this clause or its explicit stock section.
        # Never use the first ticker when multiple securities share a line.
        mentioned = _valuation_line_symbols(ln, sym_map)
        if len(mentioned) > 1:
            active_symbol = None
            group = _FV_GROUP_RELATION_RE.fullmatch(ln.replace("**", ""))
            if group:
                names = list(dict.fromkeys(re.findall(r"[A-Z][A-Z0-9]{1,11}", group["symbols"])))
                if len(names) > 1 and all(sym in sym_map for sym in names):
                    directions = {}
                    for sym in names:
                        close_v, fv_v = sym_map[sym]
                        directions[sym] = (
                            "أقل" if fv_v < close_v * 0.99 else
                            "أعلى" if fv_v > close_v * 1.01 else "قريبة"
                        )
                    if any(rel != group["rel"] for rel in directions.values()):
                        text = "، ".join(f"{sym}: {rel} من السعر" for sym, rel in directions.items())
                        new_lines.append(f"{group['lead']}القيمة العادلة لكل سهم: {text}.")
                        warnings_out.append("fair_value_direction_fixed:" + ",".join(names))
                        continue
            new_lines.append(ln)
            continue
        if mentioned:
            active_symbol = mentioned[0]
        elif ln.lstrip().startswith("#") or not ln.strip() or re.match(r"^\s*(?:[-•]|\d+[.)])\s+", ln):
            active_symbol = None
        if "من السعر" not in ln:
            new_lines.append(ln)
            continue
        matched_sym = mentioned[0] if mentioned else active_symbol
        if not matched_sym and len(sym_map) == 1:
            matched_sym = next(iter(sym_map))
        if not matched_sym:
            new_lines.append(ln)
            continue
        close_v, fv_v = sym_map[matched_sym]
        if fv_v < close_v * 0.99:
            expected_rel = "أقل"
        elif fv_v > close_v * 1.01:
            expected_rel = "أعلى"
        else:
            new_lines.append(ln)
            continue

        line_fixed = False

        def _repl(m_fv: re.Match) -> str:
            nonlocal line_fixed
            if m_fv.group(2) != expected_rel:
                line_fixed = True
                return f"{m_fv.group(1)}{expected_rel}{m_fv.group(3)}"
            return m_fv.group(0)

        fixed_ln = _FV_CLAUSE_DIR_RE.sub(_repl, ln)
        if line_fixed:
            warnings_out.append(f"fair_value_direction_fixed:{matched_sym}")
        new_lines.append(fixed_ln)

    return "\n".join(new_lines), list(dict.fromkeys(warnings_out))


def render_verified_portfolio_rotation(tool_payloads: List[Dict[str, Any]]) -> Optional[str]:
    """Saved-portfolio rotations render directly from reconciled tool data, not generated prose."""
    import math

    event = next((p for p in reversed(tool_payloads or []) if isinstance(p, dict) and (p.get("portfolioRotation") is True or (p.get("portfolioRotation") is False and p.get("capitalMode") == "independent" and p.get("status") == "success"))), None)
    if event is None:
        # A bare portfolio lookup cannot establish an execution plan. Preserve unrelated multi-tool replies.
        actual = [p for p in tool_payloads or [] if isinstance(p, dict)]
        if len(actual) != 1 or actual[0].get("operation") != "view":
            return None
        totals = actual[0].get("totals") or {}
        if "price_snapshot_complete" not in totals:
            return None
        if not totals.get("price_snapshot_complete"):
            return "لقطة المحفظة غير مكتملة: بعض الأسعار ناقصة أو من جلسات مختلفة. لم تُحسب أوزان موثوقة أو خطة بيع وشراء."
        currency = str(totals.get("currency") or "")
        pnl = totals.get("profit_value")
        pnl_line = f" وصافي الربح/الخسارة غير المحققة **{float(pnl):+,.2f} {currency}**." if pnl is not None else "."
        return (
            f"### لقطة المحفظة • أسعار جلسة {totals['price_as_of']}\n"
            f"قيمة **{totals['positions_count']}** مراكز: **{totals['market_value']:,.2f}**، "
            f"الكاش **{totals['cash']:,.2f}**، والإجمالي **{totals['equity']:,.2f} {currency}**{pnl_line}\n"
            "دي لقطة تقييم، مش خطة تدوير. لم تُحسب أوامر بيع أو شراء."
        )
    if event.get("requires_private_chat"):
        return "تدوير المحفظة متاح في المحادثة الخاصة حفاظًا على بياناتك. افتح [المحادثة الخاصة](https://t.me/egxbots_bot?start=b2b_portfolio)."
    if event.get("requires_login"):
        return "سجّل دخولك أولًا حتى أقدر أقرأ محفظتك وأحسب محاكاة التدوير."
    if event.get("status") != "success":
        if event.get("priceHistoryUnavailable"):
            return "تعذر جلب سجل الأسعار كاملًا. لم تُحسب خطة تدوير. جرّب مرة تانية."
        if event.get("cashFloorInfeasible"):
            return "لم تُعرض خطة تدوير: الحد الأدنى المطلوب للكاش بعد الرسوم لم يتحقق ضمن قيود الخطة."
        missing = ", ".join(str(s) for s in (event.get("missingHeldSymbols") or []))
        stalled = ", ".join(str(s) for s in (event.get("zeroLiquidityHeldSymbols") or []))
        dates = event.get("priceDates") or []
        fractional = event.get("fractionalHeldSymbols") or []
        if fractional:
            return "لم تُحسب خطة تدوير: توجد كميات غير صحيحة كوحدات كاملة في " + "، ".join(fractional) + ". لم نقرّبها."
        if missing or stalled:
            return ("لم تُحسب خطة تدوير كاملة؛ لم أعتبر المراكز الناقصة حصيلة بيع."
                    + (f" بلا سعر: {missing}." if missing else "")
                    + (f" بلا تداول كافٍ: {stalled}." if stalled else ""))
        if len(dates) > 1:
            return "لم تُحسب خطة تدوير؛ أسعار المراكز من جلسات مختلفة: " + "، ".join(dates) + "."
        return "لم تُحسب خطة تدوير متحققة. راجع توافر أسعار المراكز وحدّ المحفظة (20 سهمًا مختلفًا)، وإذا حددت مبلغًا إضافيًا وضّح هل هو إيداع جديد أم إجمالي مستهدف."
    opt = event.get("optimization") or {}
    ts = opt.get("tradeSummary") or {}
    rows = opt.get("allocations") or []
    if not event.get("priceSnapshotComplete") or not event.get("priceAsOf"):
        return "الأسعار لا تحتوي على تاريخ جلسة موحّد ومتحقق لكل المراكز، لذلك لن أعرض خطة بيع وشراء على إنها جاهزة للتنفيذ."
    try:
        funding = float(event["startingCash"])
        proceeds, purchases = float(ts["totalSellValue"]), float(ts["totalBuyValue"])
        net, fees = float(opt["cashAfterFees"]), float(opt["estimatedFees"])
        before, after, gross_cash = float(event["beforeHoldingsValue"]), float(opt["investedAmount"]), float(opt["leftoverCash"])
        if not rows or not all(math.isfinite(v) for v in (funding, proceeds, purchases, net, fees, before, after, gross_cash)):
            raise ValueError("incomplete plan")
        if any(v < 0 for v in (funding, proceeds, purchases, net, fees, before, after, gross_cash)):
            raise ValueError("negative cash or fees")
        if abs(funding + proceeds - purchases - gross_cash) > 0.1 or abs(gross_cash - fees - net) > 0.02:
            raise ValueError("cash does not reconcile")
        rounding_delta = round(net - (funding + proceeds - purchases - fees), 2)
        if abs(before + funding - after - gross_cash) > 0.1:
            raise ValueError("equity does not reconcile")
        frozen = event.get("frozenHoldings") or []
        if bool(frozen) != bool(event.get("partialRotation")):
            raise ValueError("inconsistent partial rotation")
        frozen_symbols = set()
        frozen_value = 0.0
        traded_symbols = {str(r["symbol"]).upper() for r in rows}
        if len(traded_symbols) != len(rows):
            raise ValueError("duplicate allocation")
        def whole_shares(value):
            if isinstance(value, bool) or int(value) != float(value):
                raise ValueError("non-integer quantity")
            return int(value)

        for f in frozen:
            sym, qty, px, value = str(f["symbol"]).upper(), whole_shares(f["shares"]), float(f["price"]), float(f["referenceValue"])
            if (not re.fullmatch(r"[A-Za-z0-9_.-]{1,32}", sym)
                    or sym in traded_symbols or sym in frozen_symbols or qty <= 0
                    or not math.isfinite(px) or not math.isfinite(value) or px <= 0
                    or abs(round(qty * px, 2) - value) > 0.01
                    or f["reason"] != "zero_liquidity" or f["priceAsOf"] != event["priceAsOf"]):
                raise ValueError("invalid frozen holding")
            frozen_symbols.add(sym)
            frozen_value += value
        if frozen and (not math.isfinite(float(event["frozenHoldingsValue"]))
                       or not math.isfinite(float(event["fullPortfolioBeforeHoldingsValue"]))
                       or abs(float(event["frozenHoldingsValue"]) - frozen_value) > 0.01
                       or abs(float(event["fullPortfolioBeforeHoldingsValue"]) - before - frozen_value) > 0.02):
            raise ValueError("frozen holding values do not reconcile")
        initial_equity = round(before + funding + frozen_value, 2)
        post_fee_equity = round(initial_equity - fees, 2)
        floor_pct = float((opt.get("constraints") or {}).get("minCashPct") or 0.0)
        if not math.isfinite(floor_pct) or not 0.0 <= floor_pct <= 80.0 or post_fee_equity <= 0:
            raise ValueError("invalid cash floor")
        if net < math.ceil(round(post_fee_equity * floor_pct, 8)) / 100:
            return "لم تُعرض خطة تدوير: الحد الأدنى المطلوب للكاش بعد الرسوم لم يتحقق ضمن قيود الخطة."
        net_pct = net / post_fee_equity * 100
        if (abs(sum(float(r["tradeValue"]) for r in rows if r["action"] == "SELL") - proceeds) > 0.02
                or abs(sum(float(r["tradeValue"]) for r in rows if r["action"] == "BUY") - purchases) > 0.02):
            raise ValueError("trade totals do not reconcile")

        names = {"BUY": "شراء", "SELL": "بيع", "HOLD": "احتفاظ", "SKIP": "بدون عملية"}
        table = []
        old_total = new_total = 0.0
        for r in rows:
            symbol = str(r["symbol"])
            if not re.fullmatch(r"[A-Za-z0-9_.-]{1,32}", symbol):
                raise ValueError("invalid symbol")
            old_shares, new_shares = whole_shares(r["currentShares"]), whole_shares(r["targetShares"])
            delta = whole_shares(r["deltaShares"])
            action = r["action"]
            if (delta != new_shares - old_shares or min(old_shares, new_shares) < 0
                    or (delta > 0 and action != "BUY") or (delta < 0 and action != "SELL")
                    or (delta == 0 and action not in ("HOLD", "SKIP"))):
                raise ValueError("invalid share counts")
            old_w, new_w = float(r["currentWeightPct"]), float(r["actualWeightPct"])
            if not all(math.isfinite(v) and 0 <= v <= 100.1 for v in (old_w, new_w)):
                raise ValueError("invalid weights")
            price = float(r["price"])
            value = float(r["tradeValue"])
            if not math.isfinite(price) or not math.isfinite(value) or price <= 0 or abs(round(abs(delta) * price, 2) - value) > 0.01:
                raise ValueError("unit price and trade value do not reconcile")
            # Optimizer weights refer to tradable capital. Display all positions
            # and cash on the same basis, including suspended holdings.
            old_total += old_shares * price
            new_total += new_shares * price
            old_w = old_shares * price * 100 / initial_equity
            new_w = new_shares * price * 100 / post_fee_equity
            unit = f"{price:,.8f}".rstrip("0").rstrip(".")
            table.append(f"| {symbol} | {old_w:.2f}% | {new_w:.2f}% | {names[action]} | {abs(delta):,} | {unit} | {value:,.2f} |")
        if abs(old_total - before) > 0.02 or abs(new_total - after) > 0.02:
            raise ValueError("share values do not reconcile")
        risk_note = ""
        if event.get("portfolioRotation") and (purchases or proceeds):
            fee_rate = float(opt["feeRatePct"]) / 100
            if (not math.isfinite(fee_rate) or not 0 <= fee_rate < 1
                    or abs((proceeds + purchases) * fee_rate - fees) > 0.01):
                raise ValueError("invalid fee rate")
            from api.portfolio_or_optimizer import rotation_cash_stress
            stressed_cash, required, loss = rotation_cash_stress(
                proceeds, purchases, fee_rate, fees, net, post_fee_equity, floor_pct / 100,
            )
            risk_note = (f"\n- **اختبار انزلاق افتراضي** لو البيع أقل والشراء أعلى بـ0.5% لكل جانب، "
                         f"الكاش بعد العمولة يبقى **{stressed_cash:,.2f}**، بتكلفة إضافية **{loss:,.2f}**.")
            if stressed_cash < required:
                return (f"لم تُعرض خطة تدوير. بعد اختبار انزلاق 0.5% لكل جانب، ينقص الكاش "
                        f"{required - stressed_cash:,.2f} عن الحد المطلوب ({floor_pct:g}%).")
            risk_note += f" الحد المطلوب في الاختبار **{required:,.2f}** ({floor_pct:g}%)."
            if purchases:
                largest = max((r for r in rows if r["action"] == "BUY"), key=lambda r: float(r["tradeValue"]))
                size = float(largest["tradeValue"])
                risk_note += (f"\n- أكبر شراء **{largest['symbol']}** يمثل **{size / purchases * 100:.2f}%** "
                              f"من المشتريات. انخفاضه 1% عن السعر المرجعي يقلل قيمة الكمية المضافة بنحو **{size * 0.01:,.2f}**.")
    except (KeyError, TypeError, ValueError, OverflowError):
        return "خطة التدوير لم تجتز مطابقة الأسهم والقيمة والكاش بعد العمولة، لذلك لم أعرض أوامر بيع أو شراء غير متحققة."

    excluded = [str(x["symbol"]) for x in event.get("excludedCrossMarket", []) if isinstance(x, dict) and x.get("symbol")]
    excluded += [str(x) for x in event.get("excludedDifferentCurrency", [])]
    excluded += [str(x) for x in event.get("missingSymbols", [])]
    scope = ("\n- خارج هذه المحاكاة لاختلاف السوق أو العملة أو غياب السعر: " + "، ".join(excluded) + ".") if excluded else ""
    currency = str(event.get("currency") or "")
    partial_note = (
        "\n- **المراكز المثبّتة خارج التدوير:** "
        + "، ".join(f"{f['symbol']} ({f['shares']:,} سهم)" for f in frozen)
        + f". قيمتها المرجعية **{frozen_value:,.2f} {currency}**، ولم تُحسب منها حصيلة بيع. "
          f"وزنها قبل التدوير **{100*frozen_value/initial_equity:.2f}%** وبعده **{100*frozen_value/post_fee_equity:.2f}%**."
    ) if frozen else ""
    independent = event.get("portfolioRotation") is False
    title = "محاكاة توزيع مبلغ مستقل" if independent else ("محاكاة تدوير جزئي للمحفظة" if frozen else "محاكاة تدوير المحفظة")
    independent_details = ""
    if independent:
        # A dated optimizer allocation is the authoritative price basis;
        # enrich with exact same-turn market facts only when the quote matches.
        details = []
        stocks = [r for p in tool_payloads if isinstance(p, dict)
                  for r in (p.get("stocks") or []) if isinstance(r, dict)]
        for row in rows:
            if row["action"] != "BUY":
                continue
            sym = row["symbol"]
            same = [st for st in stocks if st.get("symbol") == sym
                    and str(st.get("exchange") or st.get("market") or "").upper() == str(event.get("exchange") or "").upper()
                    and event.get("exchange")
                    and _to_pos_float_guard(st.get("close")) == float(row["price"])
                    and st.get("live_quote_available") is False
                    and st.get("provider_change_mismatch") is not True
                    and str(st.get("date") or st.get("price_date") or "")[:10] == str(event["priceAsOf"])[:10]]
            def consistent_numeric(field, records):
                vals = {float(st[field]) for st in records if isinstance(st.get(field), (float, int))
                        and not isinstance(st.get(field), bool) and math.isfinite(st[field])}
                return next(iter(vals)) if len(vals) == 1 else None
            daily = consistent_numeric("change_pct", [st for st in same if st.get("change_pct_rankable") is not False])
            technical = [st for st in same if str(st.get("technical_date") or "")[:10] == str(event["priceAsOf"])[:10]]
            desc = [sym]
            if daily is not None:
                desc.append(f"تغير السعر المرجعي {daily:+.2f}%")
            rsi = consistent_numeric("rsi_14", technical)
            rvol = consistent_numeric("r_vol", technical)
            ema50 = consistent_numeric("ema_50", technical)
            ema200 = consistent_numeric("ema_200", technical)
            if rsi is not None and 0 <= rsi <= 100:
                desc.append(f"RSI {rsi:.1f}")
            if rvol is not None and rvol >= 0:
                desc.append(f"السيولة النسبية {rvol:.2f}x")
            for label, ema in (("EMA50", ema50), ("EMA200", ema200)):
                if ema is not None and ema > 0:
                    relation = "فوق" if float(row["price"]) > ema else ("تحت" if float(row["price"]) < ema else "عند")
                    desc.append(f"{relation} {label}")
            if isinstance(row.get("fund_score"), (int, float)) and math.isfinite(row["fund_score"]):
                desc.append(f"التقييم المالي {row['fund_score']:.1f}/100")
            if row.get("sector"):
                desc.append(str(row["sector"]))
            details.append("- " + "، ".join(desc))
        if details:
            independent_details = "\n\n**بيانات الأسهم الداخلة في المحاكاة:**\n" + "\n".join(details)
        independent_details += "\n\nتوزيع مستقل للمبلغ المفترض توفره؛ لا يثبت بيع المراكز السابقة أو توفر حصيلتها، ولا يضمن تعويض الخسارة."
    rounding_note = (f"\n- فرق تقريب قيم الصفقات المعروضة **{rounding_delta:+.2f} {currency}**."
                     if rounding_delta else "")
    scope_label = "المراكز القابلة للتدوير" if frozen else "المراكز"
    # An independent allocation has no presumed holdings/sale proceeds. Show
    # the arithmetic in the same authoritative ledger, not model prose.
    reconciliation = (
        f"\n- مطابقة الرصيد بعد العمولة: **{funding:,.2f} + {proceeds:,.2f} − {purchases:,.2f} − {fees:,.2f} = {net:,.2f} {currency}**."
        if independent and not rounding_delta else ""
    )
    return (
        f"### {title} • أسعار مرجعية مؤرخة {event['priceAsOf']}\n"
        f"- قيمة {scope_label} قبل التدوير: **{before:,.2f}**، والكاش المبدئي المتاح: **{funding:,.2f} {currency}**.\n"
        f"- مبيعات **{proceeds:,.2f}**، مشتريات **{purchases:,.2f}**، عمولة تقديرية **{fees:,.2f}**، "
        f"والكاش بعد العمولة **{net:,.2f} {currency} ({net_pct:.2f}%)**."
        f"{reconciliation}{rounding_note}{partial_note}{scope}\n"
        f"- الأوزان من إجمالي المحفظة بما فيها الكاش وأي مراكز مثبّتة. الإجمالي قبل العمولة "
        f"**{initial_equity:,.2f}** (الكاش **{100*funding/initial_equity:.2f}%**) وبعدها **{post_fee_equity:,.2f} {currency}**."
        f"{risk_note}\n\n"
        f"| السهم | الوزن قبل | الوزن بعد | الإجراء | الكمية | سعر السهم ({currency}) | القيمة ({currency}) |\n"
        "|---|---:|---:|---|---:|---:|---:|\n" + "\n".join(table)
        + ("\n\n**تنبيهات السيولة:** " + "؛ ".join(str(r["executionPlan"]["noteAr"]) for r in rows
           if isinstance(r.get("executionPlan"), dict) and r["executionPlan"].get("noteAr"))
           if any(isinstance(r.get("executionPlan"), dict) and r["executionPlan"].get("noteAr") for r in rows) else "")
        + independent_details
        + ("\n\n**تنبيه التنويع:** " + str(opt["sectorConcentrationWarningAr"]) if opt.get("sectorConcentrationWarningAr") else "")
        + "\n\nدي محاكاة على أسعار الجلسة المذكورة، مش أسعار تنفيذ مؤكدة. لم تُنفّذ أي عملية."
    )


def _render_verified_fair_value(payloads: List[Dict[str, Any]]) -> Optional[str]:
    """Single-symbol valuation reply uses published tool evidence, not model prose."""
    if len(payloads) != 1 or not isinstance(payloads[0], dict):
        return None
    event = payloads[0]
    rows = event.get("fair_value_stocks")
    if event.get("valuation_mode") != "specific_stocks" or not isinstance(rows, list) or len(rows) != 1:
        return None
    row = rows[0]
    if not isinstance(row, dict) or row.get("valuation_quality") not in ("fundamental", "technical_only", "unavailable"):
        return None
    symbol = str(row.get("symbol") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,24}", symbol):
        return None
    currency = row.get("currency") or "ج.م"
    price = _to_pos_float_guard(row.get("current_price"))
    day = str(row.get("price_session_date") or "")
    try:
        date_is_known = date.fromisoformat(day).isoformat() == day
    except ValueError:
        date_is_known = False
    lines = [f"### تقييم {symbol}"]
    if price is not None:
        if row.get("live_quote_available") is True or row.get("price_type") == "provider_snapshot":
            basis = "لقطة مزوّد قد تتأخر، وليست إغلاقًا نهائيًا"
        elif date_is_known and row.get("final_close_confirmed") is True:
            basis = f"إغلاق جلسة {day}"
        elif date_is_known:
            basis = f"سعر محفوظ بتاريخ {day}، والإغلاق النهائي غير مؤكد"
        else:
            basis = "تاريخ السعر غير موثّق"
        lines.append(f"- سعر السوق المرجعي: **{price:,.4f} {currency}** ({basis}).")
    fair = _to_pos_float_guard(row.get("fair_value"))
    if row["valuation_quality"] == "fundamental" and fair is not None:
        lines.append(f"- تقدير القيمة العادلة: **{fair:,.2f} {currency}**. تقدير بالنموذج، مش سعر تنفيذ أو هدف تداول.")
        updated = str(row.get("fundamentals_updated_at") or "")[:10]
        lines.append("- تحديث سجل البيانات المالية: " + (updated if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", updated) else "غير موثّق") + " (ليس تاريخ انتهاء القوائم المالية).")
        formula = row.get("formula_substitution_ar")
        if isinstance(formula, str) and formula.strip():
            lines.append(f"- طريقة الحساب: {formula.strip()}")
    else:
        lines.append("- لا توجد بيانات مالية كافية لحساب قيمة عادلة موثوقة؛ لم يُصنّف السهم رخيصًا أو غاليًا.")
        benchmark = _to_pos_float_guard(row.get("technical_benchmark"))
        if benchmark is not None:
            lines.append(f"- مرجع فني فقط: **{benchmark:,.2f} {currency}**، وليس تقييمًا ماليًا للشركة.")
    return "\n".join(lines)


# Affirmative profit-guarantee phrasing must never reach the customer.
# Negated/disclaimer phrasing ("مفيش ضمان ربح", "أي حد يوعدك بعائد مضمون")
# is correct compliance language and is left untouched: a match is skipped
# when a negation or hypothetical-promise marker precedes it in the sentence.
# Single-pass substitution so a replacement can never mask a later claim
# in the same sentence.
_PROFIT_GUARANTEE_PATTERNS = (
    (r"مضمون(?:ة)?\s+(?:ال)?ربح", "مؤمِّن ربح الجزء المنفَّذ فعليًا فقط"),
    (r"(?:ال)?ربح\s+مضمون", "الربح محتمل وغير مضمون"),
    (r"ربح\s+مؤكد", "ربح محتمل غير مؤكد"),
    (r"عائد\s+مضمون", "عائد محتمل غير مضمون"),
    (r"مكسب\s+مضمون", "مكسب محتمل غير مضمون"),
    (r"صعود\s+مضمون", "صعود محتمل غير مضمون"),
    (r"ضمان\s+(?:ال)?ربح", "احتمالية ربح غير مضمونة"),
    (r"محمي(?:ة)?\s+من\s+(?:ال)?خسارة", "أقل تعرضًا للخسارة دون حماية كاملة منها"),
    (r"حماية\s+كاملة\s+من\s+(?:ال)?خسارة", "تقليل للتعرض للخسارة دون حماية كاملة منها"),
    (r"(?:بدون|من\s+غير)\s+أي\s+مخاطرة", "مع بقاء مخاطرة قائمة"),
    (r"صفر\s+مخاطرة", "مخاطرة قائمة"),
    (r"guaranteed\s+(?:profit|return)", "possible, not guaranteed, return"),
)
_PROFIT_GUARANTEE_RE = re.compile(
    "|".join(f"(?P<g{i}>{pat})" for i, (pat, _) in enumerate(_PROFIT_GUARANTEE_PATTERNS)),
    re.IGNORECASE,
)
_GUARANTEE_NEGATION_RE = re.compile(
    r"(?:مفيش|لا\s+يوجد|ليس|ليست|مش|غير|لا\s+أضمن|لا\s+نضمن|يوعدك|وعد|أي\s+حد|اي\s+حد|"
    r"not\s+guaranteed|no\s+guarantee|never\s+guarantee)",
    re.IGNORECASE,
)


def _fix_profit_guarantee_claims(text: str) -> Tuple[str, bool]:
    """Rewrite affirmative profit-guarantee claims into conditional wording."""
    changed = False

    def _sub(m: re.Match) -> str:
        nonlocal changed
        start = max(
            text.rfind(".", 0, m.start()),
            text.rfind("\n", 0, m.start()),
            text.rfind("—", 0, m.start()),
            text.rfind("؛", 0, m.start()),
        )
        if _GUARANTEE_NEGATION_RE.search(text[start + 1:m.start()]):
            return m.group(0)
        changed = True
        for i, (_, replacement) in enumerate(_PROFIT_GUARANTEE_PATTERNS):
            if m.group(f"g{i}") is not None:
                return replacement
        return m.group(0)

    return _PROFIT_GUARANTEE_RE.sub(_sub, text), changed


# Validate public output, not the user's intent. Corporate-action offer and par
# prices are not exchange quotes and must not match this narrow claim pattern.
_NEWS_ONLY_QUOTE_CLAIM_RE = re.compile(
    r"(?:سعر\s+السهم(?:\s+(?:الحالي|الآن|دلوقتي|حالي[ًا]*|في\s+السوق))?"
    r"|(?:آخر\s+)?(?:سعر\s+)?إغلاق(?:\s+السهم)?"
    r"|السعر\s+(?:الحالي|اللحظي)|(?:بيتداول|يتداول|أغلق)\s+(?:السهم\s+)?(?:عند|على|بسعر))"
    r"\s*(?:[:=]\s*|هو\s+|عند\s+)?[+−-]?\d",
)


def _strip_unsupported_news_only_quotes(reply: str, payloads: List[Dict[str, Any]]) -> str:
    if not payloads or not all(
        isinstance(p, dict)
        and (isinstance(p.get("news"), list) or isinstance(p.get("disclosures"), list))
        for p in payloads
    ):
        return reply
    removed = False
    lines: List[str] = []
    for line in reply.splitlines():
        # Separate sentences without splitting decimal numbers or abbreviations
        # like ج.م. Drop an affected Markdown row intact rather than shifting cells.
        clauses = re.split(r"(?<=[.!؟؛])\s+", line) if "|" not in line else [line]
        kept = []
        for clause in clauses:
            if _NEWS_ONLY_QUOTE_CLAIM_RE.search(clause.replace("**", "").replace("__", "")):
                removed = True
            else:
                kept.append(clause)
        if kept:
            lines.append(" ".join(kept))
    if not removed:
        return reply
    remaining = "\n".join(lines).strip()
    notice = "بيانات الأخبار والإفصاحات اللي اتراجعت مش مصدر لسعر تداول موثّق."
    return f"{remaining}\n\n{notice}" if remaining else notice


_DAILY_CHART_CLAIM_LINE = re.compile(
    r"^(?P<prefix>\s*(?:[-•]|\d+[.)])?\s*\*{0,2})(?:"
    r"(?:آخر\s+)?(?:نقطة\s+يومية\s+محفوظة|نقطة\s+محفوظة|سعر\s+الشارت)"
    r"(?:\s+في\s+الشارت)?|last\s+stored\s+daily\s+(?:chart\s+)?(?:point|price))"
    r"\s*[:：]?", re.IGNORECASE,
)


def _correct_single_stock_chart_claim(reply: str, payloads: List[Dict[str, Any]]) -> Tuple[str, bool]:
    """Render an explicitly labeled chart-price claim from the actual chart series.

    No user-question routing; only a standalone labeled output line for one
    unambiguous symbol with provider and stored chart evidence is corrected.
    """
    import math
    rows = [row for p in payloads if isinstance(p, dict)
            for row in (p.get("stocks") or []) if isinstance(row, dict)]
    keys = {(str(row.get("symbol") or "").upper(), str(row.get("exchange") or row.get("market") or "EGX"))
            for row in rows if row.get("symbol")}
    if len(keys) != 1:
        return reply, False
    chart_row = next((row for row in rows if row.get("price_type") == "provider_snapshot"
                      and row.get("live_quote_available") is True
                      and isinstance(row.get("_ui_chart"), dict)
                      and row["_ui_chart"].get("basis") == "stored_daily_series"), None)
    if not chart_row:
        return reply, False
    points = chart_row["_ui_chart"].get("series") or []
    point = points[-1] if points and isinstance(points[-1], dict) else {}
    stored = _to_pos_float_guard(point.get("c"))
    quote = _to_pos_float_guard(chart_row.get("close"))
    date = str(point.get("d") or "")
    currency = str(chart_row.get("currency") or "")
    if (stored is None or quote is None or not math.isfinite(stored) or not math.isfinite(quote)
            or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date)
            or len(currency) > 12 or "\n" in currency):
        return reply, False
    if abs(stored - quote) < 1e-9:
        return reply, False
    lines = reply.splitlines()
    changed = False
    for i, line in enumerate(lines):
        match = _DAILY_CHART_CLAIM_LINE.match(line)
        if not match:
            continue
        if match.group(0).lower().lstrip(" *-0123456789.)").startswith("last"):
            line_out = (f"Last stored daily chart point: {stored:g} {currency} ({date}); "
                        f"provider observation: {quote:g} {currency}, a separate reading.")
        else:
            line_out = (f"آخر نقطة يومية محفوظة في الشارت: **{stored:g} {currency}** ({date})؛ "
                        f"سعر المزود **{quote:g} {currency}** قراءة منفصلة (ليست إغلاقاً نهائياً).")
        prefix = match.group("prefix").replace("*", "")
        replacement = prefix + line_out
        if replacement != line:
            lines[i] = replacement
            changed = True
    return "\n".join(lines), changed


_BLANKET_BELOW_EMAS = re.compile(
    r"(?:جميع|كل)\s+(?:الأسهم|المراكز)(?:\s+[^\s،.:]+){0,3}\s+تحت\s+(?:كل\s+|جميع\s+)?(?:متوسطاتها|المتوسطات)"
)


def _correct_blanket_below_emas(reply: str, payloads: List[Dict[str, Any]]) -> Tuple[str, bool]:
    collections = [p.get("stocks") for p in payloads if isinstance(p, dict) and isinstance(p.get("stocks"), list)]
    if len(collections) != 1:
        return reply, False
    rows = collections[0]
    if len(rows) < 2 or any(not isinstance(r, dict) or not r.get("symbol") for r in rows):
        return reply, False
    if len({r["symbol"] for r in rows}) != len(rows):
        return reply, False
    claims = re.compile(r"\d+\s+(?:مركزاً?|مراكز|سهماً?|أسهم)\s+تحت\s+EMA\s*(?:200|50|20)|(?:جميع|كل)\s+(?:الأسهم|المراكز)(?:\s+[^\s،.:]+){0,3}\s+تحت\s+(?:كل\s+|جميع\s+)?(?:متوسطاتها|المتوسطات)(?:\s+(?:الثلاثة|الرئيسية))?|(?:و?كلها|و?جميعها)\s+تحت\s+EMA\s*(?:200|50|20)", re.I)
    changed = False
    def fix(m):
        nonlocal changed
        prefix = reply[max(0,m.start()-12):m.start()]
        if re.search(r"(?:ليس|ليست|مش|لا)\s*$", prefix):
            return m.group()
        metric = re.search(r"EMA\s*(200|50|20)", m.group(), re.I)
        keys = [metric.group(1)] if metric else ["20", "50", "200"]
        pieces = []
        contradicted = False
        for k in keys:
            vals = [(r["symbol"], _to_pos_float_guard(r.get("close") or r.get("last_price")), _to_pos_float_guard(r.get("ema_"+k))) for r in rows]
            above = [sym for sym,c,e in vals if c is not None and e is not None and c >= e]
            if above and not re.match(r"\d", m.group()):
                contradicted = True
            if any(c is None or e is None for _,c,e in vals):
                if above:
                    pieces.append(f"ليس الجميع تحت EMA{k} ({'، '.join(above)} عنده أو فوقه؛ بعض القراءات ناقصة)")
                continue
            below = sum(c < e for _,c,e in vals)
            stated = re.match(r"\d+", m.group())
            if stated and int(stated.group()) != below:
                contradicted = True
            pieces.append(f"{below} من {len(rows)} تحت EMA{k}" + (f" ({'، '.join(above)} عنده أو فوقه)" if above else ""))
        if not contradicted:
            return m.group()
        changed = True
        return "؛ ".join(pieces)
    return claims.sub(fix, reply), changed


_OPEN_DENIAL = re.compile(
    r"لا\s+توجد(?:\s+حالياً)?\s+(?:أي\s+)?(?:توصية|توصيات)\s+(?:شراء\s+)?(?:رسمية\s+)?مفتوحة(?:\s+حالياً)?"
)


def _correct_open_signal_denial(reply: str, payloads: List[Dict[str, Any]]) -> Tuple[str, bool]:
    """An empty traditional result cannot deny separately published active signals."""
    rows = [p for p in payloads if isinstance(p, dict) and p.get("exchange") == "EGX"
            and isinstance(p.get("recommendations"), list)
            and isinstance(p.get("strategy_signals"), list)]
    if len(rows) != 1 or rows[0].get("recommendations") or not rows[0].get("strategy_signals"):
        return reply, False
    p = rows[0]
    signals = [s for s in p["strategy_signals"] if isinstance(s, dict) and s.get("status") in ("active","open")]
    if not signals or p.get("strategy_filter") == "intraday":
        return reply, False
    lines = reply.splitlines()
    changed = False
    for i, line in enumerate(lines):
        if not _OPEN_DENIAL.search(line) or re.search(r"تقليدي|جدول المسح|متوسط الأجل", line):
            continue
        lines[i] = _OPEN_DENIAL.sub("لا توجد توصيات مفتوحة في جدول المسح التقليدي؛ توجد إشارات استراتيجيات نشطة", line, count=1)
        changed = changed or lines[i] != line
    return "\n".join(lines), changed


_BLANKET_ABOVE_FAIR_VALUE = re.compile(
    r"(?:جميع|كل)\s+(?:الأسهم|المراكز)(?:\s+[^\s،.:]+){0,2}\s+(?:تتداول\s+)?(?:أعلى|فوق)\s+(?:من\s+)?(?:قيمها|قيمتها|القيمة)\s+العادلة"
)


def _fix_group_fair_value_ranges(reply: str, payloads: List[Dict[str, Any]]) -> Tuple[str, List[str]]:
    """Validate an explicitly stated multi-stock downside range against every member."""
    data = _collect_symbol_close_fv(payloads)
    if len(data) < 2:
        return reply, []
    warnings = []
    output = []
    range_re = re.compile(r"[-−–]?\s*(\d+(?:\.\d+)?)\s*%\s*(?:إلى|الى|–|—|-)\s*[-−–]?\s*(\d+(?:\.\d+)?)\s*%")
    for line in reply.splitlines():
        names = _valuation_line_symbols(line, data)
        m = range_re.search(line)
        if "القيمة العادلة" not in line and "القيم العادلة" not in line:
            output.append(line)
            continue
        if len(names) < 2 or not m or not re.search(r"أقل|تحت|أدنى|\u2212|(?<![\d])[-]\d", line):
            output.append(line)
            continue
        gaps = {symbol: (data[symbol][1] / data[symbol][0] - 1) * 100 for symbol in names}
        if any(v >= 0 for v in gaps.values()):
            # Do not silently rewrite a mixed-direction group as entirely negative.
            line += "؛ الفجوات المحسوبة لكل سهم: " + "، ".join(f"{sym} {gap:+.1f}%" for sym, gap in gaps.items())
            warnings.append("fair_value_group_mixed:" + ",".join(names))
        else:
            magnitudes = sorted(abs(gap) for gap in gaps.values())
            stated = sorted(float(x) for x in m.groups())
            if abs(stated[0] - magnitudes[0]) > 1 or abs(stated[1] - magnitudes[-1]) > 1:
                line = line[:m.start()] + f"{magnitudes[0]:.1f}% إلى {magnitudes[-1]:.1f}%" + line[m.end():]
                warnings.append("fair_value_group_range_fixed:" + ",".join(names))
        output.append(line)
    return "\n".join(output), warnings


def _correct_blanket_fair_value(reply: str, payloads: List[Dict[str, Any]]) -> Tuple[str, bool]:
    collections = [p.get("stocks") for p in payloads if isinstance(p, dict) and isinstance(p.get("stocks"), list)]
    if len(collections) != 1:
        return reply, False
    data = collections[0]
    exceptions = []
    if len(data) < 2:
        return reply, False
    for r in data:
        if not isinstance(r, dict):
            continue
        px, fv = _to_pos_float_guard(r.get("close")), _to_pos_float_guard(r.get("fair_value"))
        sym = str(r.get("symbol") or "")
        if px and fv and fv > px and re.fullmatch(r"[A-Za-z0-9_.-]{1,24}", sym):
            exceptions.append(f"{sym} (السعر {px:g}، العادل {fv:g})")
    if not exceptions:
        return reply, False
    changed = False
    lines = reply.splitlines()
    for i, line in enumerate(lines):
        if _BLANKET_ABOVE_FAIR_VALUE.search(line) and not re.search(r"(?:ليس|ليست|مش|لا)\s+(?:جميع|كل)", line):
            lines[i] = "> **ملخص القيمة العادلة:** ليست كل الأسهم أعلى من قيمتها العادلة التقديرية؛ " + "، ".join(exceptions) + " أقل منها."
            changed = True
    return "\n".join(lines), changed



_PE_CLAIM_RE = re.compile(r"P\s*/\s*E\s*[:=]?\s*(\d+(?:\.\d+)?)", re.IGNORECASE)
_SCORE_CLAIM_RE = re.compile(r"سكور\s*(\d{1,3})")
_INCONSISTENT_PROFIT_RE = re.compile(r"(?:بيانات\s+)?(?:ال)?ربحية\s+غير\s+متسقة|البيانات\s+غير\s+متسقة|بيانات\s+غير\s+متسقة")


def _fix_multi_stock_ratio_claims(reply: str, payloads: List[Dict[str, Any]]) -> Tuple[str, List[str]]:
    """Check F6: per-symbol P/E, composite-score and data-quality claims.

    Multi-stock comparison replies bypass the single-stock fact checker, so
    invented ratios survived there (2026-12-24: EGTS quoted "P/E 27" while
    EPS is negative and the tool deliberately omits pe_ratio; CIEB called
    "بيانات ربحية غير متسقة" with no basis note in its payload). Verify
    each claim against the tool payload for the symbol named on the line.
    """
    from api.agentic_chat.domain_facts import profitability_basis
    records: Dict[str, Dict[str, Any]] = {}

    def _visit(node: Any, depth: int) -> None:
        if depth > 4:
            return
        if isinstance(node, list):
            for item in node:
                _visit(item, depth + 1)
            return
        if not isinstance(node, dict):
            return
        sym_raw = node.get("symbol")
        if isinstance(sym_raw, str) and sym_raw.strip() and (
            node.get("close") is not None or node.get("last_price") is not None
            or node.get("composite_score") is not None or isinstance(node.get("profitability_basis"), dict)
        ):
            rec = records.setdefault(sym_raw.strip().upper(), {})
            sources = [node] + [v for v in node.values() if isinstance(v, dict)]
            for src in sources:
                # Never synthesize conflicts from EPS and NI in different
                # observations. Honor explicit provenance or derive from one row.
                basis = src.get("profitability_basis")
                if not isinstance(basis, dict) or not basis.get("conflicts"):
                    basis = profitability_basis(
                        src.get("net_income", src.get("netIncome")), src.get("revenue"),
                        src.get("eps"), src.get("net_margin_pct", src.get("netMargin")),
                    )
                if basis.get("conflicts"):
                    rec["profitability_conflict"] = True
                for key in ("pe_ratio", "eps", "composite_score", "roe_basis_note_ar",
                            "ratio_anomaly_note_ar", "margin_basis_note_ar", "ratio_basis_notes_ar",
                            "net_margin_pct", "revenue", "net_income"):
                    if src.get(key) is not None and rec.get(key) is None:
                        rec[key] = src[key]
        for v in node.values():
            if isinstance(v, (dict, list)):
                _visit(v, depth + 1)

    for payload in payloads or []:
        _visit(payload, 0)
    if not records:
        return reply, []

    warnings: List[str] = []
    out_lines: List[str] = []
    for line in reply.splitlines():
        syms = [s for s in records if re.search(rf"(?<![A-Za-z0-9]){re.escape(s)}(?![A-Za-z0-9])", line)]
        # Only use an unnamed line as single-stock context where the
        # statement itself refers to company earnings, not portfolio P/L.
        if not syms and len(records) == 1 and re.search(r"(?:الشركة|ربحية|P\s*/\s*E)", line, re.I):
            syms = list(records)
        if len(syms) == 1:
            sym = syms[0]
            rec = records[sym]
            conflicted = rec.get("profitability_conflict") is True
            pe_m = _PE_CLAIM_RE.search(line)
            if pe_m:
                stated = float(pe_m.group(1))
                actual_pe = rec.get("pe_ratio")
                eps_v = rec.get("eps")
                try:
                    actual_pe_f = float(actual_pe) if actual_pe is not None else None
                except (TypeError, ValueError):
                    actual_pe_f = None
                try:
                    eps_f = float(eps_v) if eps_v is not None else None
                except (TypeError, ValueError):
                    eps_f = None
                if conflicted or actual_pe_f is None or actual_pe_f <= 0 or (eps_f is not None and eps_f <= 0):
                    replacement = "مكرر الربحية غير محسوم (تعارض بيانات الربحية)" if conflicted else "مكرر ربحية غير ذي معنى (ربحية سالبة أو غير متاحة)"
                    line = _PE_CLAIM_RE.sub(replacement, line, count=1)
                    warnings.append(f"pe_claim_without_payload:{sym}")
                elif abs(stated - actual_pe_f) / actual_pe_f > 0.15:
                    line = _PE_CLAIM_RE.sub(f"P/E {actual_pe_f:g}", line, count=1)
                    warnings.append(f"pe_claim_corrected:{sym}")
            score_m = _SCORE_CLAIM_RE.search(line)
            if score_m and rec.get("composite_score") is not None:
                try:
                    actual_score = int(float(rec["composite_score"]))
                except (TypeError, ValueError):
                    actual_score = None
                if actual_score is not None and int(score_m.group(1)) != actual_score:
                    line = _SCORE_CLAIM_RE.sub(f"سكور {actual_score}", line, count=1)
                    warnings.append(f"score_claim_corrected:{sym}")
            margin_supported = conflicted or bool(
                rec.get("roe_basis_note_ar") or rec.get("ratio_anomaly_note_ar")
                or rec.get("margin_basis_note_ar") or rec.get("ratio_basis_notes_ar")
            )
            if not margin_supported:
                try:
                    nm = float(rec["net_margin_pct"]); rev = float(rec["revenue"]); ni = float(rec["net_income"])
                    if rev > 0 and abs(nm - ni / rev * 100.0) > max(3.0, abs(nm) * 0.15):
                        margin_supported = True
                except (KeyError, TypeError, ValueError):
                    pass
            if conflicted:
                # Only affirmative company-level summaries; keep explicit
                # EPS observations and already-qualified conflict statements.
                directional = re.compile(
                    r"ربحية\s+(?:سلبية|سالبة|إيجابية|موجبة|مستقرة)"
                    r"|(?:ال)?شركة\s+(?:خاسرة|رابحة|مربحة)"
                    r"|(?:الشركة\s+)?تحقق\s+(?:خسائر|أرباحاً?|ارباحاً?)\s*(?:صافية)?"
                    r"|بيانات ربحية موثقة في الأداة"
                )
                def replace_direction(m):
                    before = line[max(0, m.start()-35):m.start()]
                    if re.search(r"(?:لا يمكن الجزم|لا نستطيع الجزم|لا يعني|لا يثبت|ليس|ليست|غير مؤكدة|عدم)\s*(?:بأن|أن|أنها|بكون)?\s*$", before):
                        return m.group()
                    return "بيانات ربحية متعارضة (لا جزم بربحية أو خسارة الشركة)"
                updated = directional.sub(replace_direction, line)
                if updated != line:
                    warnings.append(f"profitability_direction_unverified:{sym}")
                    line = updated
            elif _INCONSISTENT_PROFIT_RE.search(line) and not margin_supported:
                line = _INCONSISTENT_PROFIT_RE.sub("لم يُثبت تعارض الربحية في بيانات الأداة", line, count=1)
                warnings.append(f"inconsistent_profit_claim_removed:{sym}")
        out_lines.append(line)
    return "\n".join(out_lines), warnings


# These output-only presentation checks do not infer intent, pick tools or
# change market/risk policies. All corrections require actual scoped payloads.
_MARKET_WIDE_RANK = re.compile(
    r"(?:الأعلى|الأكثر\s+(?:ارتفاعاً?|صعوداً?|نشاطاً?|تداولاً?)|الأول|الأقوى|أعلى\s+ارتفاع)"
    r"\s*(?:\([^)]*\)\s*)?(?:في|على مستوى)\s+(?:السوق\s+كله|السوق|البورصة)"
)
_SECTOR_SUPERLATIVE = re.compile(
    r"(?:أنشط|أكثر|أقوى|أعلى)\s+(?:ال)?قطاع(?:ات)?\b|القطاع\s+(?:الأكثر نشاطاً?|الأنشط|الأقوى)"
)
# Both EMAs must be in the same aggregate clause; the patterns intentionally
# exclude EMA20 triple comparisons and price-level / percentages.
_E50 = r"EMA\s*50"
_E200 = r"EMA\s*200"
_MA_GROUPS = {
    "above50_below200": rf"فوق\s+{_E50}\s*و\s*تحت\s+{_E200}",
    "below50_above200": rf"تحت\s+{_E50}\s*و\s*فوق\s+{_E200}",
    "above_both": rf"فوق\s+{_E50}\s*(?:و\s*{_E200}|/\s*200)",
    "below_both": rf"تحت\s+{_E50}\s*(?:و\s*{_E200}|/\s*200)|تحت\s+المتوسطين",
}
_MA_COUNT = r"(?P<count>\d+)\s*(?:أسهم|اسهم|سهم(?:اً|ا)?|مراكز|مركز(?:اً|ا)?)?"


def _fix_scoped_market_claims(reply: str, payloads: List[Dict[str, Any]]) -> Tuple[str, List[str]]:
    markets = [p for p in payloads if isinstance(p, dict) and p.get("market_movers_scope_ar")]
    scans = [p for p in payloads if isinstance(p, dict) and isinstance(p.get("scan_scope"), dict)]
    if not markets and not scans:
        return reply, []
    warnings = []
    lines = []
    scope_used = False
    for line in reply.splitlines():
        def scope_rank(m):
            before = line[max(0, m.start()-20):m.start()]
            if re.search(r"(?:ليس|ليست|مش|لا يُعد|غير)\s*$", before):
                return m.group()
            return "من الأسهم البارزة في نتائج البيانات المعروضة"
        changed = _MARKET_WIDE_RANK.sub(scope_rank, line)
        if changed != line:
            warnings.append("unverified_market_wide_rank_scoped")
            scope_used = True
        if _SECTOR_SUPERLATIVE.search(changed) and not re.search(r"(?:لا يتوفر|غير متاح|لا يمكن|لا توجد|لا أستطيع|لم يُثبت)", changed):
            # Only replace the sector-ranking clause/heading, not surrounding
            # per-stock analysis. Multiple market contexts cannot be mixed.
            activity = (markets[0].get("sector_activity") if len(markets) == 1 else None)
            scoped_correct = (isinstance(activity, dict) and activity.get("leaders")
                              and all(str(leader) in changed for leader in activity["leaders"])
                              and re.search(r"لقطة|العينة|القطاعات المصنفة", changed)
                              and re.search(r"حجم|كمية|وحدات", changed)
                              and not re.search(r"صافي (?:السيولة|التدفقات)|السوق كله|السوق بالكامل", changed))
            if scoped_correct:
                lines.append(changed)
                continue
            if isinstance(activity, dict) and activity.get("leaders") and activity.get("metric") == "reported_share_volume":
                label = "، ".join(activity["leaders"])
                replacement = (f"**أعلى حجم وحدات مسجل بين القطاعات المصنفة في اللقطة:** {label} "
                    f"({activity['leader_volume']:,.0f} وحدة). {activity['note_ar']}")
            else:
                replacement = "**ترتيب القطاعات:** لا تتوفر في هذه القراءة بيانات قطاعية تكفي لتحديد القطاع الأنشط."
            parts = re.split(r"(؛|(?<=[.!؟])\s+)", changed)
            changed = "".join(replacement if _SECTOR_SUPERLATIVE.search(part) else part for part in parts)
            warnings.append("unverified_sector_rank_replaced")
            scope_used = True
        # Any reported breadth number belongs to the specific reading, not
        # the entire exchange. Attach the evidence scope, once, below.
        if markets and re.search(r"\d", changed) and re.search(r"الصاعد[ةه]|الهابط[ةه]|صاعد[ةه]|هابط[ةه]|اتساع", changed):
            scope_used = True
        lines.append(changed)
    if scope_used:
        notes = list(dict.fromkeys(
            [p["breadth_scope_ar"] for p in markets if p.get("breadth_scope_ar")]
            + [p["market_movers_scope_ar"] for p in markets if p.get("market_movers_scope_ar")]
            + [p["scan_scope"]["note_ar"] for p in scans if p["scan_scope"].get("note_ar")]
        ))
        for note in notes:
            if note not in reply:
                lines.append(f"_{note}_")
        if notes:
            warnings.append("market_observed_universe_disclosed")
    return "\n".join(lines), list(dict.fromkeys(warnings))


def _fix_portfolio_ma_counts(reply: str, payloads: List[Dict[str, Any]]) -> Tuple[str, List[str]]:
    summaries = []
    for p in payloads:
        if not isinstance(p, dict):
            continue
        view = p.get("scheduled_portfolio") if isinstance(p.get("scheduled_portfolio"), dict) else p
        bucket = view.get("portfolio_ma_buckets")
        if isinstance(bucket, dict) and isinstance(bucket.get("buckets"), dict):
            if bucket not in summaries:
                summaries.append(bucket)
    if len(summaries) != 1:
        return reply, []
    snapshot = summaries[0]
    groups = snapshot["buckets"]
    changes = []
    result = []
    for line in reply.splitlines():
        new = line
        for key, phrase in _MA_GROUPS.items():
            facts = groups.get(key) or {}
            expected = facts.get("count")
            if not isinstance(expected, int):
                continue
            # Count before relation (e.g. 3 أسهم فوق EMA50 وEMA200),
            # or right after the relation (e.g. تحت المتوسطين: 10 أسهم).
            # Count in "الباقي (10 أسهم) تحت المتوسطين" is also covered.
            patterns = [
                rf"(?<![\w.]){_MA_COUNT}\s*\)?\s*[*_]*\s*(?:{phrase})",
                rf"(?:{phrase})\s*(?:معاً|معا)?\s*[*_]*[:：=]\s*\(?{_MA_COUNT}",
            ]
            for pat in patterns:
                def correct(match):
                    if int(match["count"]) == expected:
                        return match.group()
                    changes.append(f"portfolio_ma_count_corrected:{key}")
                    start, end = match.span("count")
                    return match.group()[:start-match.start()] + str(expected) + match.group()[end-match.start():]
                new = re.sub(pat, correct, new, flags=re.I)
        result.append(new)
    if changes:
        # Preserve the rest of the model response, but explicitly distinguish
        # all mutually-exclusive groups including undisclosed unknowns.
        result.append(snapshot["summary_ar"])
    return "\n".join(result), list(dict.fromkeys(changes))


_SCORE_TABLE_HEADERS = {
    "egx": "egx_ai_score", "egx ai": "egx_ai_score", "سكور egx": "egx_ai_score",
    "سكور egx ai": "egx_ai_score", "king": "king_ai_score", "king ai": "king_ai_score",
    "سكور king": "king_ai_score", "سكور king ai": "king_ai_score",
}


def _verify_model_score_cells(reply: str, payloads: List[Dict[str, Any]], market: str) -> Tuple[str, List[str]]:
    """Check explicit model columns only; composite grades cannot stand in for model scores."""
    observations: Dict[str, Dict[str, Set[float]]] = {}
    market = str(market or "EGX").upper()
    for payload in payloads or []:
        if not isinstance(payload, dict) or not isinstance(payload.get("stocks"), list):
            continue
        for row in payload["stocks"]:
            if not isinstance(row, dict):
                continue
            row_market = str(row.get("exchange") or row.get("market") or payload.get("exchange") or "").upper()
            if row_market != market:
                continue
            symbol = str(row.get("symbol") or "").upper()
            for field in ("egx_ai_score", "king_ai_score"):
                try:
                    value = float(row[field])
                except (KeyError, ValueError, TypeError):
                    continue
                if 0 <= value <= 100:
                    observations.setdefault(symbol, {}).setdefault(field, set()).add(
                        round(value * 100 if field == "egx_ai_score" and 0 < value <= 1 else value, 2))
    lines = reply.splitlines()
    columns: Dict[int, str] = {}
    id_cols: List[int] = []
    warnings: List[str] = []
    expecting_separator = False
    for i, line in enumerate(lines):
        if not line.strip().startswith("|"):
            columns = {}
            expecting_separator = False
            continue
        cells = [v.strip() for v in line.strip().strip("|").split("|")]
        labels = [v.replace("*", "").replace("`", "").strip().casefold() for v in cells]
        detected = {j: _SCORE_TABLE_HEADERS[v] for j, v in enumerate(labels) if v in _SCORE_TABLE_HEADERS}
        if detected:
            columns = detected
            id_cols = [j for j, v in enumerate(labels) if _TABLE_STOCK_ID_HDR_RE.search(v)]
            expecting_separator = True
            continue
        if expecting_separator:
            if not all(re.fullmatch(r":?-{3,}:?", v) for v in cells):
                columns = {}
            expecting_separator = False
            continue
        symbols = set()
        for j in id_cols:
            if j < len(cells):
                symbols.update(re.findall(r"[A-Z0-9]{2,14}", cells[j].upper()))
        matches = symbols & observations.keys()
        if not columns or len(matches) != 1:
            continue
        symbol = matches.pop()
        changed = False
        for j, field in columns.items():
            values = observations[symbol].get(field, set())
            if j >= len(cells) or len(values) != 1:
                continue
            value = next(iter(values))
            exact = re.fullmatch(r"(\d+(?:\.\d+)?)\s*%?", labels[j])
            if not exact or abs(float(exact.group(1)) - value) > 0.51:
                cells[j] = f"{value:g}%"
                warnings.append(f"model_score_cell_corrected:{symbol}:{field}")
                changed = True
        if changed:
            lines[i] = "| " + " | ".join(cells) + " |"
    return "\n".join(lines), warnings


def _verified_multi_stock_rr(reply: str, payloads: List[Dict[str, Any]]) -> Tuple[str, bool]:
    """Replace ungrounded multi-stock ratio prose with same-basis verified arithmetic."""
    rr_claim = re.compile(r'R\s*:\s*R|(?:العائد|عائد)\s*/\s*(?:المخاطرة|مخاطرة|المخاطر|مخاطر)|(?:العائد|عائد)\s+للمخاطر(?:ة)?|(?:العائد|عائد)\s+مقابل\s+المخاطر', re.I)
    if not rr_claim.search(reply):
        return reply, False
    from api.agentic_chat.domain_facts import long_trade_math
    observations = {}
    labels = {'from_close':'السعر الحالي / الوقف الهيكلي', 'from_close_practical_stop':'السعر الحالي / الوقف العملي', 'from_support':'الدعم الهيكلي', 'from_practical_support':'الدعم العملي'}
    for payload in payloads or []:
        if not isinstance(payload, dict):
            continue
        for row in payload.get('stocks') or []:
            if not isinstance(row, dict):
                continue
            sym = str(row.get('symbol') or '').upper()
            market = str(row.get('exchange') or row.get('market') or '').upper()
            if not re.fullmatch(r'[A-Z0-9_.-]{1,24}', sym):
                continue
            scenarios = row.get('long_scenarios')
            if not isinstance(scenarios, dict):
                continue
            for key in labels:
                sc = scenarios.get(key)
                if isinstance(sc, dict) and sc.get('status') == 'success':
                    verified = long_trade_math(sc.get('entry'), sc.get('target'), sc.get('stop'))
                    if verified.get('status') == 'success':
                        observations.setdefault((market,sym), {}).setdefault(key, []).append(verified)
    unique = {sym: {k: xs[0] for k, xs in bases.items() if all(x == xs[0] for x in xs[1:])} for sym, bases in observations.items()}
    if len(unique) < 2:
        return reply, False
    base = [(sym, bases['from_close']['reward_to_risk']) for sym, bases in unique.items() if 'from_close' in bases]
    if len(base) < 2 or len({key[0] for key in unique}) != 1:
        return reply, False
    lines = ['**العائد/المخاطرة المحسوب لنفس أساس السيناريو:**', '| السهم | الأساس | الدخول | الهدف | الوقف | R:R |', '|---|---|---:|---:|---:|---:|']
    for (_,sym),bases in unique.items():
        for key,sc in bases.items():
            lines.append(f"| {sym} | {labels[key]} | {sc['entry']:g} | {sc['target']:g} | {sc['stop']:g} | {sc['reward_to_risk']:.2f} |")
    top = max(v for _,v in base)
    lines.append('من السعر الحالي والوقف الهيكلي فقط، أعلى نسبة حسابية بين ' + str(len(base)) + ' سيناريوهات متحققة: ' + '، '.join(sym for (_,sym),v in base if v == top) + f' ({top:.2f}). لا يعني ذلك أن السهم الأفضل إجمالاً.')
    # A ratio claim must identify the same basis; the verified table supplants it.
    # Retain unrelated independent analysis, rather than replacing the answer.
    kept = []
    # A heading or qualitative conclusion mentioning the metric is not a ratio claim.
    explicit_ratio = re.compile(r"(?:\d+(?:\.\d+)?)\s*(?:R|[×x]|:1)", re.I)
    source_lines = reply.splitlines()
    i = 0
    while i < len(source_lines):
        line = source_lines[i]
        if line.strip().startswith('|'):
            columns = [c.strip() for c in line.strip().strip('|').split('|')]
            next_is_divider = (i + 1 < len(source_lines)
                               and source_lines[i + 1].strip().startswith('|')
                               and all(re.fullmatch(r":?-{3,}:?", x.strip())
                                       for x in source_lines[i + 1].strip().strip('|').split('|')))
            if next_is_divider and any(rr_claim.search(c) for c in columns):
                indexes = [j for j, c in enumerate(columns) if not rr_claim.search(c)]
                while i < len(source_lines) and source_lines[i].strip().startswith('|'):
                    cells = [c.strip() for c in source_lines[i].strip().strip('|').split('|')]
                    if indexes and len(cells) == len(columns):
                        kept.append('| ' + ' | '.join(cells[j] for j in indexes) + ' |')
                    else:
                        # Keep structurally different rows separate; do not delete unrelated labels.
                        kept.append(source_lines[i])
                    i += 1
                continue
            if not rr_claim.search(columns[0]) or not any(re.search(r"\d", c) for c in columns[1:]):
                kept.append(line)
            i += 1
            continue
        if rr_claim.search(line) and (explicit_ratio.search(line) or re.search(
            rf"(?:{rr_claim.pattern})\s*(?:هي|=|:)?\s*\d", line, re.I
        )):
            # Keep independent findings even when a following clause had an incorrect ratio.
            for part in re.split(r'؛|;|(?<=[.!؟])\s+', line):
                if not part.strip():
                    continue
                if explicit_ratio.search(part) or (rr_claim.search(part) and re.search(r"\d", part)):
                    continue
                kept.append(part.strip().rstrip("،"))
        else:
            kept.append(line)
        i += 1
    return '\n'.join(kept).strip() + '\n\n' + '\n'.join(lines), True


_BROAD_NOTIFICATION_STOP_RE = re.compile(
    r"(?:كل|جميع)\s+(?:الإشعارات|التنبيهات|رسائل\s+التنبيه)|"
    r"(?:أوقفت|تم\s+إيقاف)\s+(?:كل|جميع)\s+(?:الإشعارات|التنبيهات|الرسائل)|"
    r"تم\s+إيقاف\s+(?:الرسائل\s+التلقائية|الإشعارات|التنبيهات)|"
    r"مش\s+هتوصلك\s+(?:رسائل|إشعارات|تنبيهات)",
    re.IGNORECASE,
)


def _guard_broad_notification_stop_claim(
    reply: str, tool_payloads: List[Dict[str, Any]]
) -> Tuple[str, bool]:
    """Keep scheduled-automation results from being overstated as global notification changes."""
    relevant = [
        p for p in (tool_payloads or [])
        if isinstance(p, dict) and p.get("operation") in ("disable_all", "stop_all")
    ]
    if not _BROAD_NOTIFICATION_STOP_RE.search(reply or ""):
        return reply or "", False
    successful = [p for p in relevant if p.get("status") == "success"]
    success = bool(successful)
    in_flight = max((int(p.get("in_flight_count") or 0) for p in successful), default=0)
    if success and in_flight:
        safe = (
            "تم تعطيل مواعيد الاستشارات المجدولة. كان هناك تشغيل جارٍ عند التعطيل؛ "
            "رغم إعادة فحص الحالة قبل الإرسال، قد يكتمل طلب بدأ إرساله بالفعل. "
            "هذا لا يعني إيقاف الإشعارات العامة."
        )
    elif success:
        safe = "تم تعطيل مواعيد الاستشارات المجدولة فقط؛ لم أؤكد إيقاف الإشعارات العامة."
    else:
        safe = "لا يوجد تأكيد موثق لإيقاف الإشعارات أو المهام المجدولة."
    lines = [line for line in (reply or "").splitlines() if not _BROAD_NOTIFICATION_STOP_RE.search(line)]
    kept = "\n".join(lines).strip()
    return ((kept + "\n\n") if kept else "") + safe, True


def verify_and_guard_reply(
    reply: str,
    tool_payloads: List[Dict[str, Any]],
    market: str = "EGX",
) -> Dict[str, Any]:
    """Verify and enforce deterministic factual guardrails on the generated reply."""
    reply, broad_notification_claim_fixed = _guard_broad_notification_stop_claim(reply, tool_payloads)
    rotation_event = any(
        isinstance(payload, dict) and (payload.get("portfolioRotation") is True or (payload.get("portfolioRotation") is False and payload.get("capitalMode") == "independent" and payload.get("status") == "success"))
        for payload in tool_payloads or []
    )
    # A portfolio view is evidence for an answer, not an answer contract. Replacing
    # every view-only draft with a fixed snapshot discarded legitimate analysis and
    # support/resistance tables. Keep deterministic rendering for actual rotations
    # and for drafts that assert an uncomputed trade/rotation plan.
    unverified_rotation_claim = bool(re.search(
        r"(?:أولوية\s+خروج|خطة\s+تدوير|محاكاة\s+تدوير|صف[ِّىي]|بع\s+\d|اشتر[ِي]\s+\d)",
        reply or "", re.IGNORECASE,
    ))
    rotation_reply = render_verified_portfolio_rotation(tool_payloads) if (rotation_event or unverified_rotation_claim) else None
    if rotation_reply is not None:
        independent = any(
            isinstance(p, dict) and p.get("portfolioRotation") is False
            and p.get("capitalMode") == "independent" and p.get("status") == "success"
            for p in tool_payloads or [])
        # Only a deliberately isolated qualitative discussion can accompany an
        # independent authoritative ledger. Never re-emit competing numerical
        # scenarios or claims of execution from the draft.
        prefix = ""
        if independent and rotation_reply.startswith("### محاكاة توزيع مبلغ مستقل"):
            start, end = "[[ALLOCATION_CONTEXT]]", "[[/ALLOCATION_CONTEXT]]"
            raw = str(reply or "")
            if raw.count(start) == raw.count(end) == 1 and raw.index(start) < raw.index(end):
                context = raw.split(start, 1)[1].split(end, 1)[0].strip()
                without_indicators = re.sub(r"\b(?:EMA|SMA|RSI|EGX)\s*\d+\b", "", context, flags=re.I)
                if context and len(context) <= 2500 and not any(c.isdigit() for c in without_indicators):
                    other_payloads = [p for p in tool_payloads if not (
                        isinstance(p, dict) and p.get("portfolioRotation") is False
                        and p.get("capitalMode") == "independent")]
                    checked = verify_and_guard_reply(context, other_payloads, market)
                    prefix = checked["reply"].strip() + "\n\n"
        return {"reply": prefix + rotation_reply, "warnings": [], "block_cache": True, "prepended_warning": False}
    valuation_reply = _render_verified_fair_value(tool_payloads)
    if valuation_reply is not None:
        return {"reply": valuation_reply, "warnings": [], "block_cache": True, "prepended_warning": False}
    unavailable = [p for p in tool_payloads if isinstance(p, dict) and p.get("comparison_ready") is False]
    guarded = str(reply or "")
    warnings: List[str] = []
    if broad_notification_claim_fixed:
        warnings.append("broad_notification_stop_claim_fixed")
    block_cache = False
    prepended_warning = False
    if any(isinstance(p, dict) and p.get("operation") == "view" for p in tool_payloads or []):
        guarded, level_warnings = guard_unsupported_level_claims(guarded, _collect_tool_levels(tool_payloads or []))
        if level_warnings:
            warnings.extend(level_warnings)
            block_cache = True
    def keys(payload):
        return {(str(r.get("exchange") or r.get("market") or "EGX").upper(), str(r.get("symbol") or "").upper())
                for r in payload.get("stocks", []) if isinstance(r, dict)}
    def resolved(old):
        old_keys = keys(old)
        for ready in tool_payloads:
            if not isinstance(ready, dict) or ready.get("comparison_ready") is not True:
                continue
            if tool_payloads.index(ready) <= tool_payloads.index(old):
                continue
            ready_keys = keys(ready)
            if old_keys <= ready_keys:
                return True
            if old.get("review_alternative_allowed") is True:
                primary = {(str(r.get("exchange") or r.get("market") or "EGX").upper(), str(r.get("symbol") or "").upper())
                           for r in old.get("stocks", []) if isinstance(r, dict) and _to_pos_float_guard(r.get("close")) is not None}
                if len(primary) == 1 and primary <= ready_keys and len(ready_keys) >= 2 and {k[0] for k in ready_keys} == {k[0] for k in primary}:
                    return True
        return False
    unavailable = [p for p in unavailable if not resolved(p)]
    if unavailable:
        details = "؛ ".join(dict.fromkeys(str(x) for p in unavailable for x in (p.get("comparison_limitations") or [])))
        independent = [row for p in tool_payloads if isinstance(p, dict) and p.get("comparison_ready") is not False
                       for row in (p.get("stocks") or []) if isinstance(row, dict)
                       and _to_pos_float_guard(row.get("close")) is not None]
        valid_syms = {str(row.get("symbol") or "").upper() for row in independent}
        missing = {str(row.get("symbol") or "").upper() for p in unavailable for row in (p.get("stocks") or [])
                   if isinstance(row, dict) and _to_pos_float_guard(row.get("close")) is None} - valid_syms
        missing.discard("")
        prices = []
        for p in unavailable:
            for row in p.get("stocks") or []:
                if not isinstance(row, dict):
                    continue
                price = _to_pos_float_guard(row.get("close"))
                if price is not None:
                    day = ("وقت جلب المزود " + str(row.get("quote_fetched_at") or "غير متاح")) if row.get("live_quote_available") else str(row.get("date") or "")[:10] or "تاريخ غير متاح"
                    prices.append(f"- {row.get('symbol')}: {price:g} {row.get('currency') or ''} ({day})")
        notice = "المقارنة المباشرة غير مكتملة: " + (details or "بعض أسعار الأسهم غير متاحة أو غير قابلة للمقارنة") + "."
        if independent:
            # No free-form comparison prose is trusted when one side is missing.
            # Reconstruct the independent evidence without silently ranking an
            # unpriced stock or dropping the primary quote/technical analysis.
            supported = []
            for row in independent:
                sym = str(row.get("symbol") or "")
                if not re.fullmatch(r"[A-Za-z0-9_.-]{1,24}", sym):
                    continue
                close = _to_pos_float_guard(row.get("close"))
                parts = [f"{sym}: سعر متاح {close:g} {row.get('currency') or ''}"]
                day = row.get("price_session_date") or row.get("date")
                if day:
                    parts.append(f"تاريخ {str(day)[:10]}")
                for key, label in (("rsi_14","RSI"), ("ema_50","EMA50"), ("ema_200","EMA200"),
                                   ("support_1","الدعم الأول"),("resistance_1","المقاومة الأولى"),("fair_value","القيمة العادلة")):
                    v = _to_pos_float_guard(row.get(key))
                    if v is not None:
                        parts.append(f"{label} {v:g}")
                supported.append("؛ ".join(parts))
            missing_names = {str(r.get(k) or "").strip() for p in unavailable for r in p.get("stocks", [])
                             if isinstance(r, dict) and _to_pos_float_guard(r.get("close")) is None
                             for k in ("name", "name_ar", "symbol")}
            missing_names.discard("")
            unsafe_comparison = re.compile(r"أقوى|أضعف|أفضل|أسوأ|مقارنت|مقارن[ةه]|مقابل|الشرك[ةه] الثاني[ةه]|السهم الثاني|البديل|الأول\s+أفضل")
            scoped = []
            for line in guarded.splitlines():
                # A directly named primary stock line is independent only when it
                # does not refer to the missing entity or assert a cross-stock ranking.
                if not any(re.search(rf"(?<![A-Z0-9]){re.escape(sym)}(?![A-Z0-9])", line, re.I) for sym in valid_syms):
                    continue
                if any(name in line for name in missing_names) or unsafe_comparison.search(line):
                    continue
                if re.search(r"[0-9]", line):
                    # Numeric lines are rendered from tool evidence below, not copied.
                    continue
                scoped.append(line)
            guarded = "\n".join(dict.fromkeys([*scoped, *supported]))
        else:
            guarded = ""
        guarded = (guarded + "\n\n" if guarded else "") + notice + ("\n\nآخر الأسعار المسجلة:\n" + "\n".join(prices) if prices else "")
        warnings.append("comparison_data_incomplete")
        block_cache = True

    if not guarded:
        return {
            "reply": guarded,
            "warnings": warnings,
            "block_cache": False,
            "prepended_warning": False,
        }

    scheduled = next((p["scheduled_portfolio"] for p in tool_payloads if isinstance(p, dict) and isinstance(p.get("scheduled_portfolio"), dict)), None)
    if scheduled and scheduled.get("watchlist_symbols"):
        # Never endorse a concentration assertion when quantity coverage is incomplete.
        clauses = re.split(r"(?<=[؛.!؟،])\s+|\n", guarded)
        kept = [part for part in clauses if not re.search(r"وزن|ترك[ّ]?ز|توزيع\s+رأس\s+المال", part)]
        if len(kept) != len(clauses):
            guarded = "\n".join(kept) + "\n\nلا تتوفر كميات لكل الأسهم؛ لا يمكن إثبات توزيع الأوزان أو التركّز."
            warnings.append("scheduled_unknown_quantity_weight_removed")
            block_cache = True
    if scheduled:
        impact_lines = []
        for row in scheduled.get("positions", []):
            q, c = _to_pos_float_guard(row.get("quantity")), _to_pos_float_guard(row.get("close"))
            if q is not None and c is not None:
                impact_lines.append(f"{row['symbol']}: قيمة المركز {q*c:,.2f}، أثر تغير 1% = {q*c*.01:,.2f}")
        # Only replace unsupported prose that explicitly compares 1% to another
        # full position value; keep all other analysis.
        lines = re.split(r"(?<=[؛.!؟])\s+|\n", guarded)
        if impact_lines and any(re.search(r"1\s*%", ln) and re.search(r"أكبر|أعلى|يتجاوز|تتجاوز|أقل|يعادل",ln) for ln in lines):
            guarded = "\n".join(ln for ln in lines if not (re.search(r"1\s*%",ln) and re.search(r"أكبر|أعلى|يتجاوز|تتجاوز|أقل|يعادل",ln))) + "\n\n" + "\n".join(impact_lines)
            warnings.append("scheduled_position_impact_verified")
            block_cache = True

    scenario_rows = [r for p in tool_payloads if isinstance(p, dict) for r in p.get("stocks", [])
                     if isinstance(r, dict) and isinstance(r.get("long_scenarios"), dict)]
    if len(scenario_rows) == 1:
        scenarios = scenario_rows[0]["long_scenarios"]
        scenario_lines = []
        for key, label in (("from_close_practical_stop", "من السعر الحالي بالوقف العملي"),
                           ("from_practical_support", "من الدعم العملي"),
                           ("from_close", "من السعر الحالي بالوقف الهيكلي")):
            sc = scenarios.get(key) or {}
            if sc.get("status") != "success":
                continue
            scenario_lines.append(f"{label}: دخول {sc['entry']:g}، هدف {sc['target']:g}، وقف {sc['stop']:g}، مخاطر {sc['risk_pct']:.2f}%، عائد {sc['reward_pct']:.2f}%، R:R {sc['reward_to_risk']:.2f}.")
        rr_claim = re.compile(r"R\s*:\s*R|(?:عائد|العائد)\s*/\s*(?:مخاطر|المخاطر)|(?:نسبة\s+)?العائد\s+(?:إلى|مقابل)\s+المخاطر", re.I)
        # Keep each numbered scenario together. Decimal points and Arabic
        # commas are part of its evidence, not independent assertions.
        clauses = guarded.splitlines()
        def scenario_claim_wrong(clause):
            if not rr_claim.search(clause):
                return False
            # A fully labeled ratio must equal its own explicit scenario.
            for key, clue in (("from_close_practical_stop", "الوقف العملي"), ("from_practical_support", "الدعم العملي"), ("from_close", "الوقف الهيكلي")):
                sc = scenarios.get(key) or {}
                if clue in clause and sc.get("status") == "success":
                    ratio = re.search(r"(?:R\s*:\s*R|المخاطر)\s*[:=]?\s*(\d+(?:\.\d+)?)", clause, re.I)
                    if ratio and abs(float(ratio.group(1)) - sc["reward_to_risk"]) <= 0.01:
                        return False
            return True
        if scenario_lines and any(scenario_claim_wrong(ln) for ln in clauses):
            retained = []
            for line in clauses:
                if scenario_claim_wrong(line):
                    continue
                marker = line.strip().rstrip(".)")
                if marker.isdecimal() and line.strip() != marker:
                    continue
                prefix, space, rest = line.lstrip().partition(" ")
                if space and prefix.endswith((".", ")")) and prefix[:-1].isdecimal():
                    line = line[:len(line) - len(line.lstrip())] + "• " + rest
                retained.append(line)
            guarded = "\n".join(retained).rstrip() + "\n\n" + "\n".join(scenario_lines)
            warnings.append("trade_scenario_basis_verified")
            block_cache = True

    guarded, signal_denial_fixed = _correct_open_signal_denial(guarded, tool_payloads)
    if signal_denial_fixed:
        warnings.append("open_strategy_scope_corrected")
        block_cache = True
    guarded, fv_blanket_fixed = _correct_blanket_fair_value(guarded, tool_payloads)
    if fv_blanket_fixed:
        warnings.append("blanket_fair_value_claim_corrected")
        block_cache = True
    guarded, blanket_fixed = _correct_blanket_below_emas(guarded, tool_payloads)
    if blanket_fixed:
        warnings.append("blanket_ema_claim_corrected")
        block_cache = True
    guarded, chart_claim_fixed = _correct_single_stock_chart_claim(guarded, tool_payloads)
    if chart_claim_fixed:
        warnings.append("stored_daily_chart_claim_reconciled")
        block_cache = True

    if any(isinstance(p, dict) and isinstance(p.get("optimization"), dict) for p in tool_payloads):
        guarded, subtotal_fixed = _fix_quantity_price_table_subtotals(guarded)
        if subtotal_fixed:
            warnings.append("quantity_price_subtotal_fixed")
            block_cache = True

    cleaned = re.sub(r"((?:منطق[ةه]|مناطق|نقطة|نقاط)\s+(?:ال)?دخول)\s+(?:ال)?[آا]من[ةه]", r"\1 مشروطة", guarded)
    cleaned = re.sub(r"(?<=\d)\s+ج\.00(?=\s*(?:\*\*)?\s*\|)", " ج.م", cleaned)
    cleaned = cleaned.replace("إذا ظهرت شاشة تداول أحدث فلا تجادلها", "قد تعرض شاشة التداول قراءة أحدث")
    if cleaned != guarded:
        guarded = cleaned
        warnings.append("public_wording_fixed")
        block_cache = True

    news_grounded = _strip_unsupported_news_only_quotes(guarded, tool_payloads)
    if news_grounded != guarded:
        guarded = news_grounded
        warnings.append("news_only_unsupported_quote_removed")
        block_cache = True

    # Check 0a: Broken blockquote markdown (`> **** - ...`) must render cleanly.
    guarded, quote_fixed = _fix_broken_quote_markdown(guarded)
    if quote_fixed:
        warnings.append("broken_quote_markdown_fixed")
        block_cache = True

    # Check 0b: Internal review/repair narration must never reach the customer.
    guarded, narration_stripped = _strip_internal_review_narration(guarded)
    if narration_stripped:
        warnings.append("internal_review_narration_stripped")
        block_cache = True

    # Check 0c: RSI extreme labels must respect the <30 / >70 thresholds.
    guarded, rsi_threshold_fixed = _fix_explicit_rsi_threshold_claims(guarded, tool_payloads)
    if rsi_threshold_fixed:
        warnings.append("rsi_threshold_claim_fixed")
        block_cache = True
    guarded, rsi_labels_fixed = _fix_rsi_extreme_labels(guarded)
    if rsi_labels_fixed:
        warnings.append("rsi_extreme_label_fixed")
        block_cache = True

    # Check 0c2: collapse duplicated relative-strength phrasing.
    if _DUP_RSI_PHRASE_RE.search(guarded):
        guarded = _DUP_RSI_PHRASE_RE.sub(r"\1", guarded)
        warnings.append("rsi_phrase_duplicate_fixed")
        block_cache = True

    # Check 0d: Stale quotes must be labelled, never presented as today's move.
    if _has_stale_quote_payload(tool_payloads) and not re.search(
        r"(?:آخر\s+إغلاق|تاريخ\s+أقدم|غير\s+محدث|غير\s+محدّث|لم\s+تُحدَّث|حداثة)",
        guarded,
    ):
        guarded = (
            "> ⚠️ تنبيه حداثة: بعض الأسعار/التغيرات في هذا الرد بتاريخ سابق لجلسة اليوم "
            "وليست لحظية — راجع تاريخ كل سهم.\n\n" + guarded
        )
        warnings.append("stale_quote_note_injected")
        block_cache = True
        prepended_warning = True

    stale_stocks, fetched_currencies, missing_data = _collect_ground_truth(tool_payloads)

    # Check A: Stale Data Enforcement
    head = guarded[:500]
    prepends: List[str] = []
    for sym, dt_str, warn_txt in stale_stocks:
        date_present = bool(dt_str and dt_str in guarded)
        hint_present = any(h in head for h in _STALE_MENTION_HINTS)
        if not date_present and not hint_present:
            prepends.append(f"> {warn_txt}")
            warnings.append(f"stale_warning_injected:{sym}")
            prepended_warning = True
            block_cache = True
    if prepends:
        guarded = "\n".join(prepends) + "\n\n" + guarded

    # Check B: Currency Consistency Guard
    distinct_currs = {curr for _, curr in fetched_currencies if curr}
    if len(distinct_currs) == 1:
        expected_curr = next(iter(distinct_currs))
        if expected_curr != "ج.م" and _NUMERIC_EGP_RE.search(guarded):
            warnings.append(f"currency_mismatch:expected_{expected_curr}_found_EGP")
            block_cache = True

    # Check C: Missing Data Poison Guard
    if missing_data:
        warnings.append("missing_stock_data")
        block_cache = True

    # Check D: Internal Tool-Name & Schema Field Leak Sanitizer
    for name, pat, label in _ORDERED_TOOL_PATTERNS:
        if pat.search(guarded):
            guarded = pat.sub(label, guarded)
            warnings.append(f"tool_name_leaked:{name}")

    if _LEAKED_FIELD_EXPR_RE.search(guarded):
        guarded = _LEAKED_FIELD_EXPR_RE.sub("", guarded)
        warnings.append("internal_field_leaked")

    if _ZERO_DIV_PAREN_LEAK_RE.search(guarded):
        guarded = _ZERO_DIV_PAREN_LEAK_RE.sub("", guarded)
        warnings.append("internal_field_leaked:dividend_per_share")

    for paren_match in list(_REDUNDANT_PAREN_FIELD_RE.finditer(guarded)):
        fname = paren_match.group(1)
        warnings.append(f"internal_field_leaked:{fname}")
    if _REDUNDANT_PAREN_FIELD_RE.search(guarded):
        guarded = _REDUNDANT_PAREN_FIELD_RE.sub("", guarded)

    for fname, fpat, flabel in _ORDERED_FIELD_PATTERNS:
        if fpat.search(guarded):
            guarded = fpat.sub(flabel, guarded)
            warnings.append(f"internal_field_leaked:{fname}")

    def _strip_generic_snake_leak(m: re.Match) -> str:
        raw_tok = m.group(1)
        if raw_tok.lower() in _SAFE_SNAKE_TOKENS:
            return m.group(0)
        url_ctx = guarded[max(0, m.start() - 60):m.start()]
        if re.search(r"(?:https?://|@)[^\s)]*$", url_ctx, re.IGNORECASE):
            return m.group(0)
        warn_tag = f"internal_field_leaked:{raw_tok}"
        if warn_tag not in warnings:
            warnings.append(warn_tag)
        return ""

    if _GENERIC_SNAKE_LITERAL_RE.search(guarded):
        guarded = _GENERIC_SNAKE_LITERAL_RE.sub(_strip_generic_snake_leak, guarded)

    if _DUP_LIQUIDITY_RE.search(guarded):
        guarded = _DUP_LIQUIDITY_RE.sub(r"\1", guarded)
    guarded = re.sub(r"`\s*السيولة النسبية\s*`?", "السيولة النسبية", guarded)

    if _SHARIA_TAX_TYPO_RE.search(guarded):
        guarded = _SHARIA_TAX_TYPO_RE.sub("الضوابط الشرعية", guarded)
        warnings.append("sharia_typo_fixed")

    # Check D2b: Affirmative profit-guarantee claims are rewritten to
    # conditional wording; negated disclaimers pass through unchanged.
    guarded, guarantee_fixed = _fix_profit_guarantee_claims(guarded)
    if guarantee_fixed:
        warnings.append("profit_guarantee_fixed")
        block_cache = True

    # Check D3: Piotroski scale sanitizer (F-Score is /9, never /10)
    if _PIOTROSKI_SCALE_RE.search(guarded):
        guarded = _PIOTROSKI_SCALE_RE.sub(r"\1/9", guarded)
        warnings.append("piotroski_scale_fixed")

    # Check D1: Stock Index Unit Sanitizer (indices >= 1,000 in col-1 tables or direct index prose -> 'نقطة')
    idx_unit_fixed = False
    if _INDEX_TABLE_CURRENCY_RE.search(guarded):
        guarded = _INDEX_TABLE_CURRENCY_RE.sub(r"\1نقطة", guarded)
        idx_unit_fixed = True
    if _INDEX_PROSE_CURRENCY_RE.search(guarded):
        guarded = _INDEX_PROSE_CURRENCY_RE.sub(r"\1نقطة", guarded)
        idx_unit_fixed = True
    if idx_unit_fixed:
        warnings.append("index_currency_unit_fixed")

    guarded, index_status_fixed = _fix_unverified_index_close_claims(guarded, tool_payloads)
    if index_status_fixed:
        warnings.append("unverified_index_close_claim_fixed")
        block_cache = True

    # Check D2: Equal-Weight Composite Benchmark Transparency Guard
    ew_indices: List[Tuple[str, float]] = []
    for pl in (tool_payloads or []):
        if isinstance(pl, dict):
            candidates_ew = [pl]
            if isinstance(pl.get("stocks"), list):
                candidates_ew.extend(x for x in pl["stocks"] if isinstance(x, dict))
            for item_ew in candidates_ew:
                if item_ew.get("index_type") == "equal_weight_composite":
                    ew_val = item_ew.get("composite_index_close") or item_ew.get("index_close") or item_ew.get("close")
                    ew_sym = str(item_ew.get("official_index_symbol") or item_ew.get("symbol") or item_ew.get("market") or "").strip().upper()
                    if ew_val is not None and ew_sym:
                        try:
                            ew_f = float(ew_val)
                            if ew_f > 0 and (ew_sym, ew_f) not in ew_indices:
                                ew_indices.append((ew_sym, ew_f))
                        except (TypeError, ValueError):
                            pass
    if ew_indices:
        norm_ew_reply = _norm_ar_guard(guarded)
        disclosed_ew = any(
            cue in norm_ew_reply
            for cue in (
                "مركب",
                "متساوي الاوزان",
                "متساوى الاوزان",
                "سنة الاساس",
                "سنه الاساس",
                "اساس 1000",
                "الاساس 1000",
                "الاساس = 1000",
                "equal weight",
                "equal-weight",
            )
        )
        if not disclosed_ew:
            for ew_sym, ew_f in ew_indices:
                c_plain = f"{ew_f:.2f}"
                c_comma = f"{ew_f:,.2f}"
                c_one = f"{ew_f:,.1f}"
                sym_mentioned = (
                    ew_sym in guarded.upper()
                    or (ew_sym == "TASI" and "تاسي" in guarded)
                )
                val_mentioned = any(tok in guarded for tok in (c_plain, c_comma, c_one))
                if sym_mentioned and val_mentioned:
                    ew_banner = (
                        f"> ℹ️ **توضيح المؤشر ({ew_sym}):** الرقم المذكور (**{c_comma} نقطة**) يمثّل "
                        f"**المؤشر المركب متساوي الأوزان الداخلي للمنصة (سنة الأساس = 1000)** لقياس متوسط حركة أسهم السوق، "
                        f"وليس قيمة مؤشر **{ew_sym}** الرسمي."
                    )
                    if f"توضيح المؤشر ({ew_sym})" not in guarded:
                        guarded = f"{ew_banner}\n\n{guarded}"
                    warnings.append(f"equal_weight_index_disclosed:{ew_sym}")
                    block_cache = True
                    prepended_warning = True

    has_div_context = any(
        k in guarded for k in ("Ex-Date", "ex_date", "تاريخ التداول بدون كوبون", "الكوبون")
    )
    if has_div_context and _EX_DATE_INVERTED_RE.search(guarded):
        guarded = re.sub(
            r"(?:←|->)?\s*البيع\s+(?:هنا|يوم[^\n]{0,25}Ex-?Date)\s*[=:]\s*بدون\s+كوبون",
            "← الشراء هنا = بدون كوبون (أما من امتلك السهم بإغلاق الجلسة السابقة وباع هنا فيستحق الكوبون)",
            guarded,
            flags=re.IGNORECASE,
        )
        if _EX_DATE_CORRECTION_BANNER not in guarded:
            guarded = f"{_EX_DATE_CORRECTION_BANNER}\n\n{guarded}"
        warnings.append("ex_date_rule_inverted_corrected")
        block_cache = True

    if _AUTOMATION_NO_QUOTA_LINE_RE.search(guarded):
        guarded = _AUTOMATION_NO_QUOTA_LINE_RE.sub(_AUTOMATION_QUOTA_CORRECTION_LINE, guarded)
        warnings.append("automation_quota_misstatement_fixed")
        block_cache = True

    # Check E: Portfolio Contradiction Guard
    # Splits fundamental exclusions (loss-making/negative equity/zero liquidity/EXIT_PRIORITY)
    # from technical downtrend hold-only caps (HOLD_WATCH) so healthy stocks are NEVER falsely accused of losses.
    fundamental_excl, technical_hold_only = _classify_excluded_portfolio_symbols(tool_payloads)
    if fundamental_excl or technical_hold_only:
        fund_conflicts: List[str] = []
        tech_conflicts: List[str] = []
        for raw_line in guarded.splitlines():
            for sym in _find_affirmative_buy_symbols_on_line(raw_line, fundamental_excl):
                if sym not in fund_conflicts:
                    fund_conflicts.append(sym)
            for sym in _find_affirmative_buy_symbols_on_line(raw_line, technical_hold_only):
                if sym not in tech_conflicts and sym not in fund_conflicts:
                    tech_conflicts.append(sym)
        if fund_conflicts:
            for sym in fund_conflicts:
                warnings.append(f"excluded_stock_buy_conflict:{sym}")
            block_cache = True
            prepended_warning = True
            banner = (
                f"> ⚠️ **تنبيه اتساق المحفظة التلقائي:** الأسهم التالية (**{', '.join(fund_conflicts)}**) "
                "مصنّفة برمجياً كمراكز مستبعدة من الشراء أو التوسع لوجود خسائر صافية أو حقوق ملكية سالبة أو سيولة منعدمة — "
                "تجاهل أي إشارة تعزيز لها وأولِ الأولوية للتصفية لصالح الأسهم السليمة مالياً."
            )
            if "تنبيه اتساق المحفظة التلقائي" not in guarded:
                guarded = f"{banner}\n\n{guarded}"
        if tech_conflicts:
            for sym in tech_conflicts:
                warnings.append(f"downtrend_stock_buy_conflict:{sym}")
            block_cache = True
            prepended_warning = True
            tech_banner = (
                f"> ⚠️ **تنبيه اتجاه المحفظة التلقائي:** الأسهم التالية (**{', '.join(tech_conflicts)}**) "
                "مصنّفة فنياً كمراكز **مراقبة دون تعزيز** لوقوعها حالياً تحت المتوسطات الرئيسية (اتجاه هابط) رغم قوة أساسياتها — "
                "يُفضّل عدم ضخ سيولة إضافية فيها قبل استعادة الاتجاه الصاعد."
            )
            if "تنبيه اتجاه المحفظة التلقائي" not in guarded:
                guarded = f"{tech_banner}\n\n{guarded}"

    # Check E2: Rotation Trade Completeness Guard (catches dropped partial-trim / buy orders such as GBCO)
    missing_rot_trades = _find_missing_rotation_trades(guarded, tool_payloads)
    if missing_rot_trades:
        parts: List[str] = []
        for tr in missing_rot_trades:
            sym_t = tr["symbol"]
            abs_sh = abs(int(tr["deltaShares"]))
            val_t = float(tr["tradeValue"])
            curr_t = tr["currency"]
            warnings.append(f"missing_rotation_trade:{sym_t}")
            if tr["action"] == "SELL" and int(tr["targetShares"]) == 0:
                parts.append(f"**{sym_t}** (تصفية كاملة −{abs_sh:,} سهم = {val_t:,.2f} {curr_t})")
            elif tr["action"] == "SELL":
                parts.append(f"**{sym_t}** (تقليص جزئي −{abs_sh:,} سهم = {val_t:,.2f} {curr_t})")
            else:
                parts.append(f"**{sym_t}** (شراء +{abs_sh:,} سهم = {val_t:,.2f} {curr_t})")
        block_cache = True
        recon_note = (
            "> ⚠️ **استكمال صفقات خطة التدوير (تطابق السيولة):** شمل المحرك أيضاً أوامر لم تُذكر في الجداول أعلاه: "
            + "، ".join(parts)
            + " — لتتطابق السيولة المتحررة مع إجمالي المشتريات بالقرش."
        )
        if "استكمال صفقات خطة التدوير" not in guarded:
            guarded = _insert_before_trailing_disclaimer(guarded, recon_note)

    # Check E3: Summary-vs-HRP BUY/SELL Contradiction Guard (prevents telling user to trim/sell a BUY symbol)
    rot_contradictions = _find_rotation_action_contradictions(guarded, tool_payloads)
    if rot_contradictions:
        parts_e3: List[str] = []
        for rc in rot_contradictions:
            warnings.append(f"rotation_action_contradiction:{rc['symbol']}")
            parts_e3.append(f"**{rc['symbol']}** (أمر المحرك الفعلي: **شراء +{rc['deltaShares']:,} سهم** وليس تخفيفاً أو بيعاً)")
        block_cache = True
        prepended_warning = True
        e3_banner = (
            "> ⚠️ **تنبيه اتساق ملخص التدوير التلقائي:** الأسهم التالية وردت في الملخص بعبارة تخفيف/بيع رغم أن جدول المحرك يأمر بزيادتها: "
            + " | ".join(parts_e3)
            + " — اعتمد أوامر جدول الأوزان والأعداد المرفق."
        )
        if "تنبيه اتساق ملخص التدوير التلقائي" not in guarded:
            guarded = f"{e3_banner}\n\n{guarded}"

    # Check F: Deterministic Single-Stock Close, Valuation, Dividend & Monte Carlo Fact-Checker
    single_truth, checked_dividends, has_any_upcoming_dividend = _extract_single_stock_truth(tool_payloads)
    if single_truth is not None:
        sym_f, rec_f = single_truth
        actual_close = rec_f.get("close")
        if actual_close and actual_close > 0:
            m_close = _STATED_CLOSE_RE.search(guarded)
            if m_close:
                try:
                    stated_close = float(m_close.group(1).replace(",", ""))
                    if abs(stated_close - actual_close) / actual_close > 0.025:
                        warnings.append(f"price_hallucination:{sym_f}:stated={stated_close}_actual={actual_close}")
                        block_cache = True
                        prepended_warning = True
                        curr_f = rec_f.get("currency") or "ج.م"
                        dt_f = rec_f.get("date") or "أحدث إغلاق"
                        price_banner = (
                            f"> ⚠️ **تدقيق السعر الحتمي ({sym_f}):** السعر الموثق في آخر جلسة ({dt_f}) هو "
                            f"**{actual_close} {curr_f}** — يُعتمد هذا الرقم على أي سعر مخالف في النص."
                        )
                        if "تدقيق السعر الحتمي" not in guarded:
                            guarded = f"{price_banner}\n\n{guarded}"
                except (TypeError, ValueError):
                    pass

        upside_f = rec_f.get("upside")
        if upside_f is not None:
            dir_conflict = False
            if upside_f <= -15.0:
                for raw_ln in guarded.splitlines():
                    cl_ln = _norm_ar_guard(raw_ln.replace("*", "").replace("`", ""))
                    if _CHEAP_VALUATION_CUE_RE.search(cl_ln) and not _CHEAP_NEGATION_RE.search(cl_ln):
                        dir_conflict = True
                        break
            elif upside_f >= 20.0:
                for raw_ln in guarded.splitlines():
                    cl_ln = _norm_ar_guard(raw_ln.replace("*", "").replace("`", ""))
                    if _EXPENSIVE_VALUATION_CUE_RE.search(cl_ln) and not _EXPENSIVE_NEGATION_RE.search(cl_ln):
                        dir_conflict = True
                        break
            if dir_conflict:
                warnings.append(f"valuation_direction_contradiction:{sym_f}")
                block_cache = True
                prepended_warning = True
                fv_f = rec_f.get("fair_value")
                if upside_f < 0:
                    premium_pct: Optional[float] = None
                    if actual_close and fv_f and fv_f > 0 and actual_close > fv_f:
                        premium_pct = ((actual_close - fv_f) / fv_f) * 100.0
                    elif upside_f > -99.0:
                        premium_pct = (-upside_f / (100.0 + upside_f)) * 100.0
                    if premium_pct is not None:
                        val_banner = (
                            f"> ⚠️ **تدقيق التقييم الحتمي ({sym_f}):** السهم يتداول حالياً **أعلى من قيمته العادلة** بنحو "
                            f"`+{premium_pct:.1f}%` (أي القيمة العادلة أقل من السعر الحالي بنحو `{abs(upside_f):.1f}%`) "
                            "وفق بيانات الأداة — تجاهل أي وصف معاكس له كسهم رخيص."
                        )
                    else:
                        val_banner = (
                            f"> ⚠️ **تدقيق التقييم الحتمي ({sym_f}):** السهم يتداول حالياً **أعلى من قيمته العادلة بكثير** "
                            f"(القيمة العادلة أقل من السعر الحالي بنحو `{abs(upside_f):.1f}%`) "
                            "وفق بيانات الأداة — تجاهل أي وصف معاكس له كسهم رخيص."
                        )
                else:
                    val_banner = (
                        f"> ⚠️ **تدقيق التقييم الحتمي ({sym_f}):** السهم يتداول حالياً **أقل من قيمته العادلة** بفرصة صعود نحو "
                        f"`+{upside_f:.1f}%` وفق بيانات الأداة."
                    )
                if "تدقيق التقييم الحتمي" not in guarded:
                    guarded = f"{val_banner}\n\n{guarded}"

        mc_t_f = rec_f.get("mc_t")
        mc_s_f = rec_f.get("mc_s")
        if mc_t_f is not None and mc_s_f is not None and mc_t_f <= 15.0 and mc_s_f >= 50.0:
            if _MC_PROB_INVERSION_RE.search(guarded.replace("*", "")):
                warnings.append(f"mc_probability_inversion:{sym_f}")
                block_cache = True
                prepended_warning = True
                mc_banner = (
                    f"> ⚠️ **تدقيق مونت كارلو الحتمي ({sym_f}):** احتمال كسر الوقف (`{mc_s_f:.1f}%`) **أعلى** من "
                    f"احتمال بلوغ الهدف (`{mc_t_f:.1f}%`) خلال 10 جلسات."
                )
                if "تدقيق مونت كارلو الحتمي" not in guarded:
                    guarded = f"{mc_banner}\n\n{guarded}"

        actual_fv = rec_f.get("fair_value")
        valid_fvs = rec_f.get("valid_fair_values") or ([actual_fv] if actual_fv and actual_fv > 0 else [])
        if valid_fvs:
            m_fv = _STATED_FV_RE.search(guarded)
            if m_fv:
                try:
                    stated_fv = float(m_fv.group(1).replace(",", ""))
                    if all(abs(stated_fv - fv_cand) / max(fv_cand, 1e-6) > 0.03 for fv_cand in valid_fvs):
                        ref_fv = actual_fv if (actual_fv and actual_fv > 0) else valid_fvs[0]
                        warnings.append(f"fair_value_hallucination:{sym_f}:stated={stated_fv}_actual={ref_fv}")
                        block_cache = True
                        prepended_warning = True
                        curr_f = rec_f.get("currency") or "ج.م"
                        fv_banner = (
                            f"> ⚠️ **تدقيق القيمة العادلة الحتمي ({sym_f}):** القيمة العادلة المحسوبة برمجياً هي "
                            f"**{ref_fv} {curr_f}** — يُعتمد هذا الرقم على أي رقم مخالف في النص."
                        )
                        if "تدقيق القيمة العادلة الحتمي" not in guarded:
                            guarded = f"{fv_banner}\n\n{guarded}"
                except (TypeError, ValueError):
                    pass

        if actual_close and actual_close > 0 and actual_fv and actual_fv > 0 and actual_close > actual_fv * 1.15:
            discount_pct = ((actual_close - actual_fv) / actual_close) * 100.0
            premium_pct = ((actual_close - actual_fv) / actual_fv) * 100.0
            fv_swap_fixed = False

            def _repl_fv_denom(m_fvp: re.Match) -> str:
                nonlocal fv_swap_fixed
                try:
                    stated_pct = float(m_fvp.group("pct"))
                except (TypeError, ValueError):
                    return m_fvp.group(0)
                ls = guarded.rfind("\n", 0, m_fvp.start()) + 1
                le = guarded.find("\n", m_fvp.end())
                line_slice = guarded[ls : (le if le != -1 else len(guarded))]
                if "أقل من السعر" in line_slice:
                    return m_fvp.group(0)
                if abs(stated_pct - discount_pct) <= 3.5 and abs(stated_pct - premium_pct) >= 8.0:
                    fv_swap_fixed = True
                    return (
                        f"{m_fvp.group('prefix')}{m_fvp.group('b1')}+{premium_pct:.1f}%{m_fvp.group('b2')} "
                        f"(أي القيمة العادلة أقل من السعر بنحو {discount_pct:.1f}%)"
                    )
                return m_fvp.group(0)

            guarded = _FV_PREMIUM_PCT_RE.sub(_repl_fv_denom, guarded)
            if fv_swap_fixed:
                warnings.append(f"fv_denominator_swapped_fixed:{sym_f}")

        valid_stops = rec_f.get("valid_stops") or []
        valid_res = rec_f.get("valid_resistances") or []
        lvl_fixes: List[str] = []
        if valid_stops:
            m_sl = _STATED_STOP_ROW_RE.search(guarded)
            if m_sl:
                try:
                    stated_sl = float(m_sl.group(1).replace(",", ""))
                    if all(abs(stated_sl - vs) / max(vs, 1e-6) > 0.025 for vs in valid_stops):
                        warnings.append(f"level_hallucination:{sym_f}:stop_loss")
                        block_cache = True
                        lvl_fixes.append(f"وقف الخسارة الموثق = **{valid_stops[-1]}**")
                except (TypeError, ValueError):
                    pass
        if valid_res:
            m_r1 = _STATED_RES1_ROW_RE.search(guarded)
            if m_r1:
                try:
                    stated_r1 = float(m_r1.group(1).replace(",", ""))
                    if all(abs(stated_r1 - vr) / max(vr, 1e-6) > 0.025 for vr in valid_res):
                        warnings.append(f"level_hallucination:{sym_f}:resistance_1")
                        block_cache = True
                        lvl_fixes.append(f"المقاومة الأولى الموثقة = **{valid_res[0]}**")
                except (TypeError, ValueError):
                    pass
        if lvl_fixes:
            prepended_warning = True
            curr_f = rec_f.get("currency") or "ج.م"
            lvl_banner = f"> ⚠️ **تدقيق المستويات الحتمي ({sym_f}):** {' | '.join(lvl_fixes)} ({curr_f})."
            if "تدقيق المستويات الحتمي" not in guarded:
                guarded = f"{lvl_banner}\n\n{guarded}"

        guarded, current_ema_fixed = _fix_single_stock_current_ema_claim(guarded, sym_f, tool_payloads)
        if current_ema_fixed:
            warnings.append(f"ema_current_price_relation_fixed:{sym_f}")
            block_cache = True

        # Check F2: Inverted Moving-Average Direction Prose Fix (e.g. 'EMA50 (6.49) وEMA200 (6.00) كلها تحت السعر' when close=5.47)
        ema50_f = rec_f.get("ema_50")
        ema200_f = rec_f.get("ema_200")
        if actual_close and actual_close > 0 and ema50_f and ema200_f:
            if actual_close < ema50_f and actual_close < ema200_f:
                if _EMA_BELOW_PRICE_INVERTED_RE.search(guarded):
                    guarded = _EMA_BELOW_PRICE_INVERTED_RE.sub(r"\1فوق السعر (أي السعر أسفلها)", guarded)
                    warnings.append(f"ema_direction_prose_fixed:{sym_f}")
            elif actual_close > ema50_f and actual_close > ema200_f:
                if _EMA_ABOVE_PRICE_INVERTED_RE.search(guarded):
                    guarded = _EMA_ABOVE_PRICE_INVERTED_RE.sub(r"\1تحت السعر (أي السعر أعلاها)", guarded)
                    warnings.append(f"ema_direction_prose_fixed:{sym_f}")

        # Check F4: Single-stock Markdown level table EMA distance sign correction (e.g. +3.2% vs -3.1% for above-price EMA50)
        guarded, ema_sign_fixed = _fix_ema_table_distance_signs(
            guarded, sym_f, actual_close, ema50_f, ema200_f
        )
        if ema_sign_fixed:
            warnings.append(f"ema_distance_sign_fixed:{sym_f}")

    # Check F3: Deterministic Price-Level Ordering Sanitizer (S1 > Stop > S2 and EMA200 < R1 prose inversions)
    guarded, level_order_fixed = _fix_inverted_level_ordering(guarded)
    if level_order_fixed:
        warnings.append("level_order_inverted_fixed")

    # Check F4: Self-contradictory / false 'الوحيد فوق كل المتوسطات' guard
    guarded, only_warnings = _fix_contradictory_only_stock_claims(guarded, tool_payloads)
    warnings.extend(only_warnings)

    # Check F5: Fair-value vs current-price direction inversion guard ('القيمة العادلة ... أعلى من السعر' when fv < close)
    guarded, fv_dir_warnings = _fix_fair_value_direction_inversion(guarded, tool_payloads)
    if fv_dir_warnings:
        warnings.extend(fv_dir_warnings)
        block_cache = True

    # Check F6: multi-stock P/E / score / data-quality claims vs tool payloads
    guarded, score_warnings = _verify_model_score_cells(guarded, tool_payloads, market)
    if score_warnings:
        warnings.extend(score_warnings)
        block_cache = True
    guarded, ratio_warnings = _fix_multi_stock_ratio_claims(guarded, tool_payloads)
    if ratio_warnings:
        warnings.extend(ratio_warnings)
        block_cache = True

    guarded, scope_warnings = _fix_scoped_market_claims(guarded, tool_payloads)
    guarded, ma_warnings = _fix_portfolio_ma_counts(guarded, tool_payloads)
    if scope_warnings or ma_warnings:
        warnings.extend(scope_warnings + ma_warnings)
        block_cache = True

    if checked_dividends and not has_any_upcoming_dividend and _PHANTOM_DIV_RE.search(guarded):
        warnings.append("phantom_upcoming_dividend")
        block_cache = True
        guarded = re.sub(
            r"^[^\n]*🎁\s*كوبون\s+قادم\s*:[^\n]*$",
            "- **التوزيعات القادمة:** لا يوجد كوبون قادم معلن حالياً في قاعدة البيانات (الأرقام المذكورة تخص التوزيعات التاريخية فقط).",
            guarded,
            flags=re.MULTILINE,
        )

    # Check G: Multi-Stock Markdown Table Price Cross-Verification & Ungrounded History Table Circuit-Breaker
    guarded, tbl_warnings, tbl_block_cache, tbl_prepended = _verify_markdown_stock_tables(
        guarded, tool_payloads, market=market
    )
    if tbl_warnings:
        warnings.extend(tbl_warnings)
    if tbl_block_cache:
        block_cache = True
    if tbl_prepended:
        prepended_warning = True

    # Check G1b: Correct level-table cells conflicting with tool levels
    guarded, lvl_tbl_warnings = _fix_level_table_values(guarded, tool_payloads)
    if lvl_tbl_warnings:
        warnings.extend(lvl_tbl_warnings)
        block_cache = True
    guarded, group_range_warnings = _fix_group_fair_value_ranges(guarded, tool_payloads)
    if group_range_warnings:
        warnings.extend(group_range_warnings)
        block_cache = True

    # Check G2: Screener prose price-vs-resistance & <1% change claim verifier (blocks bad VIP cache writes)
    guarded, g2_warnings, g2_block_cache = _verify_screener_prose_claims(guarded, tool_payloads)
    if g2_warnings:
        warnings.extend(g2_warnings)
    if g2_block_cache:
        block_cache = True

    # Check H: Placeholder %-leak sanitizer ('-X%') and Traditional-Bank Sharia Claim Guard (COMI)
    if _PLACEHOLDER_PCT_RE.search(guarded):
        guarded = re.sub(
            r"[-−]\s*\bX\s*%",
            "نسبة الخسارة",
            re.sub(r"\+\s*\bX\s*%", "نسبة التغير", guarded, flags=re.IGNORECASE),
            flags=re.IGNORECASE,
        )
        guarded = _PLACEHOLDER_PCT_RE.sub("نسبة مئوية", guarded)
        warnings.append("placeholder_token_leaked")

    bad_sharia_banks: List[str] = []
    for raw_ln in guarded.splitlines():
        cl_ln = raw_ln.replace("*", "").replace("`", "")
        for pat in (_SHARIA_REPLACEMENT_TARGET_RE, _DIRECT_BANK_SHARIA_CLAIM_RE):
            for m_bank in pat.finditer(cl_ln):
                if not _SHARIA_CLAIM_NEGATION_RE.search(m_bank.group(0)):
                    sym_b = m_bank.group("sym").upper()
                    if sym_b not in bad_sharia_banks:
                        bad_sharia_banks.append(sym_b)
    if bad_sharia_banks:
        for sym_b in bad_sharia_banks:
            warnings.append(f"false_sharia_bank_claim:{sym_b}")
        block_cache = True
        prepended_warning = True
        joined_banks = " / ".join(bad_sharia_banks)
        sharia_bank_banner = (
            f"> ⚠️ **تدقيق التوافق الشرعي الحتمي:** البنوك التقليدية (**{joined_banks}**) "
            "**غير متوافقة مع الشريعة (EGX33)**؛ البدائل البنكية المتوافقة شرعياً في البورصة المصرية هي: "
            "**مصرف أبوظبي الإسلامي - مصر (ADIB)** و**بنك فيصل الإسلامي المصري (FAIT)** و**بنك البركة مصر (SAUD)** فقط."
        )
        if "تدقيق التوافق الشرعي الحتمي" not in guarded:
            guarded = f"{sharia_bank_banner}\n\n{guarded}"

    mkt_upper_h = str(market or "EGX").strip().upper()
    if (
        mkt_upper_h in ("EGX", "NILEX", "")
        and not re.search(r"\b1050\b", guarded)
        and (re.search(r"\bSAUD\b", guarded) or re.search(r"السعودي\s+الفرنسي\s*\(\s*مصر\s*\)", guarded))
        and re.search(r"السعودي\s+الفرنسي", guarded)
    ):
        guarded = re.sub(r"(?:البنك\s+)?السعودي\s+الفرنسي(?:\s*\(\s*مصر\s*\))?", "بنك البركة مصر", guarded)
        warnings.append("canonical_bank_name_fixed:SAUD")
        block_cache = True

    if re.search(r"\bthin\s+liquidity\b", guarded, re.IGNORECASE):
        guarded = re.sub(r"\(\s*thin\s+liquidity\s*\)", "(سيولة محدودة)", guarded, flags=re.IGNORECASE)
        guarded = re.sub(r"\bthin\s+liquidity\b", "سيولة محدودة", guarded, flags=re.IGNORECASE)
        warnings.append("internal_field_leaked:thin_liquidity")

    _has_portfolio_payload = False
    for pl in (tool_payloads or []):
        if isinstance(pl, dict) and any(
            k in pl
            for k in (
                "optimization",
                "allocations",
                "trade_summary",
                "portfolio_rotation_matrix",
                "smart_dca_plan",
                "profit_loss",
                "is_sharia_compliant",
            )
        ):
            _has_portfolio_payload = True
            break
    if _has_portfolio_payload and not re.search(
        r"ليست\s+توصية\s+استثمارية|ليس\s+نصيحة\s+استثمارية|أغراض\s+البحث\s+والتعليم|لأغراض\s+التعليم",
        guarded,
    ):
        guarded = (
            f"{guarded.rstrip()}\n\n"
            "*تنويه: المخرجات أداة تحليل كمي لإدارة المخاطر لأغراض البحث والتعليم الشخصي، "
            "وليست توصية استثمارية مرخصة ولا تضمن أي عوائد.*"
        )

    guarded, rr_verified = _verified_multi_stock_rr(guarded, tool_payloads)
    if rr_verified:
        warnings.append("multi_stock_rr_basis_verified")
        block_cache = True
    guarded = _dedupe_trailing_disclaimers(guarded)

    return {
        "reply": guarded,
        "warnings": warnings,
        "block_cache": block_cache,
        "prepended_warning": prepended_warning,
    }
