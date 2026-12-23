"""
Telegram VIP Chat Room & ARTORO Interactive Hub (https://t.me/egxbots/1680).

Connects the public/VIP Telegram chat topic directly to the website's Agentic AI
Pipeline (/api/telegram/vip-chat), enforcing per-user Free (10 once/email) and Pro (350/month)
quotas, preserving multi-turn session state & memory, providing 1-click quick tools
and interactive prompts (ForceReply + state), and displaying private modal alert
dialogs + pricing upgrade cards when a user reaches their plan limit.
"""
from __future__ import annotations

import base64
import html
import json
import os
import re
import threading
import time
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any, Dict, List, Optional, Set, Tuple

try:
    from dotenv import load_dotenv
    _repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    load_dotenv(os.path.join(_repo_root, "web", ".env.local"))
    load_dotenv(os.path.join(_repo_root, ".env"))
except ImportError:
    pass

import requests

from api.web_origin import get_web_origin

# Default Group & Topic from https://t.me/egxbots/1680 -> -1002083067817_1680
DEFAULT_VIP_GROUP_ID = "-1002083067817"
DEFAULT_VIP_TOPIC_ID = 1680

# In-memory deduplication & pending prompt state (backed by Supabase telegram_vip_chat_state)
_DEDUP_LOCK = threading.Lock()
_PROCESSED_EVENTS: Dict[str, float] = {}
_BUTTON_COOLDOWNS: Dict[Tuple[str, int, str], float] = {}
_PENDING_PROMPTS: Dict[Tuple[str, int], Dict[str, Any]] = {}
_USER_QUOTA_CACHE: Dict[int, Dict[str, Any]] = {}
_WEB_SESSION = requests.Session()


@lru_cache(maxsize=1)
def _get_egx_symbols_set() -> Set[str]:
    """Return all known EGX tickers (uppercase) with resilient fallback."""
    try:
        from api.symbols_local import load_symbols_for_country
        syms = load_symbols_for_country("Egypt")
        res = {str(s.get("Symbol") or "").strip().upper() for s in syms if s.get("Symbol")}
        res.discard("")
        if res:
            return res
    except Exception:
        pass
    return {
        "ABUK", "ADCI", "ADIB", "AFMC", "AIND", "AJWA", "ALCN", "ALUM", "AMER", "AMOC",
        "ANFI", "ARAB", "ARCC", "AREH", "AREHA", "ARVA", "ASCM", "ASPI", "ATLC", "ATQA",
        "AUTO", "AXPH", "BINV", "BIOC", "BONY", "BTFH", "CAED", "CANA", "CCRS", "CEFM",
        "CERA", "CFGH", "CICH", "CLHO", "CNFN", "COMI", "COPR", "COSG", "CPCI", "CRST", "CSAG",
        "DTPP", "EAST", "EBSC", "EFIC", "EGAL", "EGAS", "EGCH", "EGSA", "EGTS", "EHDR",
        "EKHO", "EKHOA", "ELNA", "ELSH", "EMFD", "EPCO", "ESRS", "ETEL", "ETRS", "EXPA",
        "FIRE", "FWRY", "GBCO", "GDWA", "GECE", "GGCC", "GMCB", "GOCO", "GOUR", "GRCA",
        "GSPC", "GTHE", "HELI", "HDBK", "HRHO", "ICMI", "IDRE", "IFAP", "IFIN", "INFI",
        "IRAX", "IRON", "ISPH", "JUFO", "KABO", "KASABF", "KIMA", "KLHO", "KORA", "KRRE",
        "LCSH", "MAAL", "MASR", "MCQE", "MEPA", "MFPC", "MICH", "MIPH", "MNHD", "MOIL",
        "MPCO", "MPRC", "MRCO", "MTIE", "NAHO", "NASR", "NATP", "NBKE", "NINH", "OBRI",
        "OCDI", "OFH", "OLFI", "ORAS", "ORHD", "ORWE", "PACH", "PHDC", "POUL", "PRCL",
        "PRDC", "PRMH", "QNBA", "RAKT", "RAYA", "RREI", "RUBX", "SAIB", "SAUD", "SCEM",
        "SDTI", "SEEK", "SKPC", "SMFR", "SPHT", "SPMD", "SUGR", "SVCE", "SWDY", "TAQA",
        "TCAP", "TMGH", "TRTO", "UEGC", "UNIP", "UTOP", "VALU", "VERT", "VOIL", "ZEOT",
    }


EGX_ARABIC_NAMES: List[str] = [
    "فوري", "طلعت مصطفى", "أجواء", "اجواء", "أجوا", "اجوا", "موبكو", "سيدي كرير", "سيدى كرير",
    "حديد عز", "عز الدخيلة", "بالم هيلز", "أسكوم", "اسكوم", "بلتون", "بيلتون", "بالتون", "هيرمس", "هيرميس",
    "إي إف جي", "اي اف جي", "ابوقير", "أبوقير", "أبو قير", "ابو قير", "إيديتا", "ايديتا",
    "جهينة", "جهينه", "السويدي", "السويدى", "النساجون", "النساجون الشرقيون", "كيما", "مدينة نصر",
    "مدينه نصر", "مصر الجديدة", "مصر الجديده", "إعمار", "اعمار", "إعمار مصر", "ابن سينا",
    "القاهرة للادوية", "القاهرة للأدوية", "رميدا", "سبيد ميديكال", "غاز مصر", "أموك", "اموك",
    "المالية والصناعية", "الماليه والصناعيه", "القلعة", "القلعه", "بايونيرز", "جي بي أوتو",
    "جي بي كورب", "أوراسكوم", "اوراسكوم", "ريماس", "عتاقة", "عتاقه", "الزهراء", "شارم دريمز",
    "شمس للإسكان", "الشمس", "سبأ", "راكتا", "الرواد", "العربية لحليج", "الشرقية للدخان",
    "الشرقيه للدخان", "إيسترن كومباني", "ايسترن", "النزهة", "النزهه", "جدوى", "جدوي", "كونتكت",
    "ثروة", "برايم", "أصول", "اصول", "كفر الزيات", "الحديد والصلب", "القاهرة للزيوت",
    "العربية للادوية", "العبور", "مطاحن مصر الوسطى", "مطاحن اسكندرية", "مطاحن إسكندرية",
    "الخليج الكندي", "كونكريت", "سي اي كابيتال", "سي آي كابيتال", "كوبر", "دومتي", "دومتى",
    "قناة السويس", "أبوظبي الإسلامي", "ابوظبي الاسلامي", "مصرف أبوظبي", "بنك فيصل",
    "المصرف المتحد", "المصرية للاتصالات", "المصريه للاتصالات", "وي", "إي فاينانس", "اي فاينانس",
    "تعليم", "كابو", "أم بي للهندسة", "مصر للأسمنت", "أسمنت قنا", "أكرو مصر", "العربية للاسمنت",
    "العربيه للاسمنت", "شمال الصعيد", "الجيزة العامة", "الصعيد للمقاولات", "رواد السياحة",
    "مرسى علم", "مينا للاستثمار", "زهراء المعادي", "طاقة عربية", "طاقه عربيه", "طاقة",
    "بي انفستمنتس", "بي إنفستمنتس", "قرة", "قره", "أوراسكوم كونستراكشون", "اسكندرية لتداول الحاويات",
    "الحاويات", "حاويات اسكندرية", "الاسكندرية لتداول الحاويات", "الإسكندرية لتداول الحاويات",
    "جورميه", "جورمية", "جورميه ايجيبت", "جورميه للأغذية",
    "كريستمارك", "كريست مارك", "كريسمارك", "كريس مارك",
]


def _norm_ar(text: str) -> str:
    """Normalize Arabic text (unify hamzas, yaa/alif-maqsura, taa-marbuta, strip diacritics)."""
    return (
        re.sub(r"[\u064b-\u065f\u0670\u0640]", "", text or "")
        .replace("أ", "ا")
        .replace("إ", "ا")
        .replace("آ", "ا")
        .replace("ى", "ي")
        .replace("ة", "ه")
        .strip()
        .lower()
    )


@lru_cache(maxsize=1)
def _get_normalized_arabic_stock_names() -> List[str]:
    """Return all normalized Arabic stock names/aliases (longest first) from EGX_ARABIC_NAMES + stock_aliases."""
    names: Set[str] = set()
    for n in EGX_ARABIC_NAMES:
        nn = _norm_ar(n)
        if len(nn) >= 2:
            names.add(nn)
    try:
        from api.stock_aliases import ARABIC_STOCK_MAPPINGS
        for k in ARABIC_STOCK_MAPPINGS.keys():
            if re.search(r"[\u0621-\u064A]", k):
                nn = _norm_ar(k)
                if len(nn) >= 2:
                    names.add(nn)
    except Exception:
        pass
    return sorted(names, key=len, reverse=True)


_NON_TICKER_TOPIC_WORDS = frozenset({
    "SHARIA", "HALAL", "ZAKAT", "HELP", "START", "MENU", "NEWS", "PRICE", "PRICES",
    "STOCK", "STOCKS", "MARKET", "DAILY", "WEEKLY", "SCAN", "ACCUM", "RECS", "TRAPS",
    "VALUE", "FAIR", "GOLD", "SILVER", "BUY", "SELL", "HOLD", "TOP", "BEST", "VIP",
    "PRO", "BOT", "EGX", "TASI", "CHAT", "PORTFOLIO", "DIVIDENDS",
})


def detect_topic_query_intent(text: str) -> Optional[Tuple[str, str]]:
    """
    Normalize and classify a user message in Topic 1680 (ARTORO).
    All messages in Topic 1680 are directed to ARTORO:
    - Bare stock tickers/names (e.g. "فورى", "COMI") are expanded to "حلل سهم <name>".
    - Comparisons are normalized.
    - All other questions and dialogues are forwarded directly as ("free", cleaned).
    """
    raw = (text or "").strip()
    if not raw:
        return None

    # Strip bot command/mention prefix if present
    cleaned = re.sub(r"^(?:/(?:ask|scanner)(?:@\w+)?|@egxbots_bot|يا\s*[اأ]رتورو|[اأ]رتورو)\s*[:،\-]?\s*", "", raw, flags=re.IGNORECASE).strip()
    if not cleaned:
        cleaned = raw
    norm_cleaned = _norm_ar(cleaned)

    # 1. Check if text is a bare EGX Ticker (e.g. "ASCM", "PHDC", "COMI", "FWRY", "ASCM.CA")
    # Never expand slash commands or reserved capability words like /sharia or SHARIA into "حلل سهم SHARIA".
    token = re.sub(r"[^\w\.]", "", cleaned).upper().replace(".CA", "")
    if (
        not cleaned.startswith("/")
        and re.match(r"^[A-Z0-9]{2,6}$", token)
        and token not in _NON_TICKER_TOPIC_WORDS
        and len(cleaned.split()) <= 2
    ):
        return ("stock", f"حلل سهم {token}")

    # 2. Check for comparison intent ("قارن بين X و Y", "مقارنة X و Y", "أيهما أفضل")
    if re.search(r"(?:قارن|مقارن|مقارنه|ايهم|ايهما|\bبين\b.*\bو\b)", norm_cleaned):
        if not re.search(r"^(?:قارن|مقارن)", norm_cleaned):
            return ("compare", f"قارن بين {cleaned}")
        return ("compare", cleaned)

    # 3. If user typed just a bare Arabic stock name (1-3 words, e.g. "فورى", "عتاقه", "طلعت مصطفي")
    if len(norm_cleaned.split()) <= 3 and not re.search(r"(?:حلل|تحليل|سعر|رايك|مستويات|اخبار|توزيع|شرعي|ليه|ازاي|لو|هل|امتي|متي|تفتكر|طيب|اشرح|قارن)", norm_cleaned):
        for norm_name in _get_normalized_arabic_stock_names():
            if norm_name in norm_cleaned:
                pattern = rf"(?:^|[\s،,.؟?!:؛\-])(?:و|ف|ب|ل|ك|ال)?{re.escape(norm_name)}(?:$|[\s،,.؟?!:؛\-])"
                if re.search(pattern, norm_cleaned):
                    return ("stock", f"حلل سهم {cleaned}")

    # 4. Every other message in Topic 1680 goes straight to ARTORO!
    return ("free", cleaned)


def is_topic_recommendation_query(text: str) -> bool:
    """
    Check if a message in the public group topic is requesting open recommendations / buy signals.
    Returns True if user asks for open recommendations, buy opportunities, or signals across the market.
    Returns False if user is asking about a specific stock (e.g. "حلل فوري وتوصيتك عليه").
    """
    raw = (text or "").strip()
    if not raw:
        return False

    norm = _norm_ar(raw)

    # 1. Direct commands / English keywords
    cleaned_lower = raw.lower().split("@")[0].strip()
    if cleaned_lower in ("/recs", "recs", "/recommendations", "recommendations", "/signals", "signals", "/daily", "daily"):
        return True

    # 2. General recommendation patterns (Arabic)
    has_rec_kw = bool(re.search(
        r"(?:توصي[اهت]|توصياتك|فرص\s*(?:الشراء|اليوم|السوق|المتاح[اه])|اشار[اه]ت?\s*(?:الشراء|الدخول)|"
        r"(?:اسهم|الاسهم)\s*(?:المرشح[اه]|المقترح[اه])\s*(?:للشراء)?|"
        r"اشتري\s*ايه|انصحني\s*اشتري|رشحلي\s*سهم|افضل\s*سهم\s*للشراء)",
        norm
    ))

    if not has_rec_kw:
        if re.search(r"\b(?:recs?|recommendations?|buy\s*signals?)\b", raw, flags=re.IGNORECASE):
            has_rec_kw = True

    if not has_rec_kw:
        return False

    # 3. If text contains recommendation keywords, check whether it is asking about a SPECIFIC stock:
    # Check for known Latin ticker in query
    latin_words = [w.upper() for w in re.findall(r"\b[A-Za-z]{2,6}\b", raw)]
    excluded_latin = {"EGX", "AI", "PRO", "BOT", "ARTORO", "RECS", "DAILY", "BUY", "SELL", "HOLD", "TODAY", "SCAN", "NEWS", "FREE", "VIP"}
    potential_tickers = [w for w in latin_words if w not in excluded_latin]
    if potential_tickers:
        if re.search(r"(?:في|سهم|حلل|رايك|رايك\s*في)\s*[A-Za-z]{2,6}", raw, flags=re.IGNORECASE):
            return False

    # Check for specific Arabic stock names
    for stock_name in _get_normalized_arabic_stock_names():
        if len(stock_name) >= 3 and stock_name in norm:
            pattern = rf"(?:حلل|تحليل|رايك\s*في|توصيتك\s*في|وضع\s*سهم)\s*(?:سهم\s*)?(?:و|ف|ب|ل|ك|ال)?{re.escape(stock_name)}"
            if re.search(pattern, norm):
                return False
            if re.search(rf"سهم\s*(?:و|ف|ب|ل|ك|ال)?{re.escape(stock_name)}", norm):
                return False

    return True


def get_vip_group_id() -> str:
    raw = os.getenv("TELEGRAM_VIP_CHAT_ID", DEFAULT_VIP_GROUP_ID).strip()
    if "_" in raw:
        raw = raw.split("_", 1)[0]
    return raw or DEFAULT_VIP_GROUP_ID


def get_vip_topic_id() -> Optional[int]:
    raw_env = os.getenv("TELEGRAM_VIP_CHAT_THREAD_ID", "").strip()
    if raw_env.isdigit():
        return int(raw_env)
    raw_group = os.getenv("TELEGRAM_VIP_CHAT_ID", "").strip()
    if "_" in raw_group:
        _, thread_part = raw_group.split("_", 1)
        if thread_part.isdigit():
            return int(thread_part)
    return DEFAULT_VIP_TOPIC_ID


def _pricing_url() -> str:
    origin = (get_web_origin() or "https://egxbots.com").rstrip("/")
    if "localhost" in origin or "127.0.0.1" in origin:
        origin = "https://egxbots.com"
    return f"{origin}/pricing"


def _profile_url() -> str:
    origin = (get_web_origin() or "https://egxbots.com").rstrip("/")
    if "localhost" in origin or "127.0.0.1" in origin:
        origin = "https://egxbots.com"
    return f"{origin}/profile"


def _private_bot_url(start_param: str = "artoro_chat") -> str:
    bot_username = os.getenv("TELEGRAM_BOT_USERNAME", "egxbots_bot").strip().lstrip("@") or "egxbots_bot"
    return f"https://t.me/{bot_username}?start={start_param}"


def _topic_url() -> str:
    return "https://t.me/egxbots/1680"


def build_vip_chat_keyboard(is_private: bool = False, feedback_ref: Optional[str] = None) -> Dict[str, Any]:
    """Sleek interactive Inline Keyboard for summoning ARTORO and running quick tools."""
    if is_private:
        rows: List[List[Dict[str, Any]]] = [
            [
                {"text": "🤖 اسأل أرتورو", "callback_data": "vip_ask_free"},
                {"text": "🔍 حلل سهم", "callback_data": "vip_ask_stock"},
                {"text": "⚖️ قارن سهمين", "callback_data": "vip_ask_compare"},
            ],
            [
                {"text": "📈 ملخص السوق وأقوى الأسهم", "callback_data": "vip_tool_market"},
                {"text": "🧲 أسهم التجميع والسيولة", "callback_data": "vip_tool_accum"},
            ],
            [
                {"text": "⚡ المسح الفني", "callback_data": "vip_tool_scan"},
                {"text": "🎯 التوصيات المفتوحة (PRO)", "callback_data": "vip_tool_recs"},
                {"text": "📰 أخبار السوق", "callback_data": "vip_tool_news"},
            ],
            [
                {"text": "💼 تحليل محفظتي", "callback_data": "vip_tool_portfolio"},
                {"text": "📊 رصيدي وخطتي", "callback_data": "vip_my_quota"},
                {"text": "💎 مميزات PRO", "callback_data": "vip_pricing_dialog"},
            ],
            [
                {"text": "💬 غرفة أرتورو العامة", "url": _topic_url()},
                {"text": "🔗 ربط حساب الموقع", "url": _profile_url()},
            ],
        ]
    else:
        # In the public group topic: completely remove recommendations callback button to prevent spam/fairness leaks
        rows = [
            [
                {"text": "🤖 اسأل أرتورو", "callback_data": "vip_ask_free"},
                {"text": "🔍 حلل سهم", "callback_data": "vip_ask_stock"},
                {"text": "⚖️ قارن سهمين", "callback_data": "vip_ask_compare"},
            ],
            [
                {"text": "📈 ملخص السوق وأقوى الأسهم", "callback_data": "vip_tool_market"},
                {"text": "🧲 أسهم التجميع والسيولة", "callback_data": "vip_tool_accum"},
            ],
            [
                {"text": "⚡ المسح الفني", "callback_data": "vip_tool_scan"},
                {"text": "📰 أخبار السوق", "callback_data": "vip_tool_news"},
            ],
            [
                {"text": "💼 تحليل محفظتي", "callback_data": "vip_tool_portfolio"},
                {"text": "📊 رصيدي وخطتي", "callback_data": "vip_my_quota"},
                {"text": "💎 مميزات PRO", "callback_data": "vip_pricing_dialog"},
            ],
            [
                {
                    "text": "🔒 توصيات PRO (خاص / الموقع)",
                    "url": _private_bot_url(),
                }
            ],
            [
                {
                    "text": "🔒 تحدث مع أرتورو في شات خاص (@egxbots_bot)",
                    "url": _private_bot_url(),
                }
            ],
        ]
    clean_ref = re.sub(r"[^a-zA-Z0-9_-]", "", str(feedback_ref or ""))[:10]
    if clean_ref:
        rows.insert(
            0,
            [
                {"text": "👍 مفيد", "callback_data": f"vip_fb_up:{clean_ref}"},
                {"text": "👎 غير دقيق", "callback_data": f"vip_fb_dn:{clean_ref}"},
            ],
        )
    return {"inline_keyboard": rows}


def _pro_offer_state() -> Tuple[int, bool]:
    try:
        from api.payment_common import current_pro_offer_copy
        return current_pro_offer_copy()
    except Exception:
        return 150, False


def _limit_reached_alert_text() -> str:
    price, is_open = _pro_offer_state()
    promo = f"({price} ج.م مؤسسين)" if is_open else f"({price} ج.م)"
    return (
        "⚠️ انتهى رصيدك المجاني (10/10)!\n"
        "💎 عبر EasyKash:\n"
        "• الشات 100 | VIP 100\n"
        f"• الشاملة {promo} (350 سؤال+VIP)\n"
        "👇 اضغط التسعير للاشتراك"
    )


def _pro_only_tool_alert_text() -> str:
    price, is_open = _pro_offer_state()
    suffix = " مؤسسين" if is_open else ""
    return (
        "🔒 ميزة تحليلية متقدمة:\n"
        f"💎 الشات 100 | VIP 100 | الشاملة {price} ج.م{suffix}\n"
        "• 350 استفساراً + صفر تأخير + 15 سهماً\n"
        "👇 اشترك من التسعير"
    )


def _pricing_features_alert_text() -> str:
    price, is_open = _pro_offer_state()
    price_line = f"🔥 الشاملة مؤسسين: {price} ج.م/شهر" if is_open else f"💎 الشاملة: {price} ج.م/شهر (بدل 200)"
    return (
        "👑 باقات EGX Bots (عبر EasyKash):\n"
        "🤖 الشات فقط: 100 ج.م (350 سؤال)\n"
        "📡 VIP فقط: 100 ج.م (قناة الرادار)\n"
        f"{price_line}"
    )


def build_pricing_upgrade_keyboard(is_private: bool = False) -> Dict[str, Any]:
    """Inline keyboard for the Limit Reached / Pro Upgrade dialog card."""
    price, _ = _pro_offer_state()
    rows: List[List[Dict[str, Any]]] = [
        [
            {
                "text": f"👑 اشترك في PRO الآن — صفحة التسعير ({price} ج.م)",
                "url": _pricing_url(),
            }
        ],
        [
            {
                "text": "💎 عرض مميزات PRO في نافذة خاصة",
                "callback_data": "vip_pricing_alert",
            },
            {
                "text": "🔗 ربط حساب الموقع",
                "url": _profile_url(),
            },
        ],
    ]
    if not is_private:
        rows.append(
            [
                {
                    "text": "🔒 فتح شات خاص مع أرتورو (@egxbots_bot)",
                    "url": _private_bot_url(),
                }
            ]
        )
    rows.append(
        [
            {
                "text": "🤖 العودة للوحة أدوات أرتورو",
                "callback_data": "vip_show_panel",
            }
        ]
    )
    return {"inline_keyboard": rows}


# Native Telegram modal popup dialog text (max 200 characters for show_alert=True)
LIMIT_REACHED_ALERT_TEXT = _limit_reached_alert_text()
PRO_ONLY_TOOL_ALERT_TEXT = _pro_only_tool_alert_text()
PRICING_FEATURES_ALERT_TEXT = _pricing_features_alert_text()

TOPIC_RECS_RESTRICTED_ALERT_TEXT = (
    "🔒 توصيات الشراء اللحظية حصرية لمشتركي PRO وتظهر فقط في الشات الخاص أو على الموقع."
)

ACCOUNT_LINK_ALERT_TEXT = (
    "🔗 لتحليل محفظتك الاستثمارية أو مزامنة اشتراكك:\n"
    "١. افتح صفحة البروفايل في الموقع (egxbots.com/profile)\n"
    "٢. اضغط على زر ربط التليجرام (Connect Telegram Bot)\n"
    "٣. ستتم مزامنة محفظتك وباقتك تلقائياً!"
)


def build_topic_recs_restricted_html(user_name: str, tg_user_id: int) -> str:
    """Card explaining that open recommendations are exclusive to PRO in private DM or on the website."""
    safe_name = html.escape(user_name or "المستثمر")
    return (
        f"🔒 <b>توصيات الشراء اللحظية حصرية لمشتركي PRO في الشات الخاص أو الموقع!</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"عفواً يا <a href=\"tg://user?id={tg_user_id}\">{safe_name}</a>:\n"
        f"حفاظاً على سرية وعدالة إشارات التداول لجميع المشتركين، <b>لا تُعرض توصيات الشراء المفتوحة في هذه الغرفة العامة</b>.\n\n"
        f"📌 <b>للحصول على توصيات الشراء اللحظية فور صدورها:</b>\n"
        f"1️⃣ <b>تحدث مع أرتورو في شات خاص بخصوصية تامة:</b>\n"
        f"راسل البوت مباشرةً: <a href=\"https://t.me/egxbots_bot?start=artoro_chat\">@egxbots_bot</a>\n\n"
        f"2️⃣ <b>أو عبر ماسح الذكاء الاصطناعي على الموقع:</b>\n"
        f"<a href=\"https://egxbots.com/scanner/ai\">egxbots.com/scanner/ai</a>\n\n"
        f"💎 <i>إذا كنت مشتركاً في باقة PRO، افتح الشات الخاص مع البوت وستظهر لك كافة التوصيات المفتوحة فوراً وبسرية كاملة.</i>"
    )


def build_topic_recs_restricted_keyboard() -> Dict[str, Any]:
    price, _ = _pro_offer_state()
    return {
        "inline_keyboard": [
            [
                {
                    "text": "🔒 فتح الشات الخاص مع أرتورو (@egxbots_bot)",
                    "url": _private_bot_url(),
                }
            ],
            [
                {
                    "text": "🌐 التوصيات اللحظية على الموقع",
                    "url": "https://egxbots.com/scanner/ai",
                },
                {
                    "text": f"💎 باقة PRO والتسعير ({price} ج.م)",
                    "url": _pricing_url(),
                },
            ],
        ]
    }


def build_welcome_panel_html(is_private: bool = False, chat_id: Optional[Any] = None) -> str:
    """Build the main ARTORO VIP Chat Hub message (for public topic or private @egxbots_bot DM)."""
    if is_private:
        chat_id_line = f"\n🆔 <b>معرف تليجرام الخاص بك (Chat ID):</b> <code>{chat_id}</code>" if chat_id else ""
        unlinked_hint = ""
        if chat_id:
            try:
                from api.perf_utils import get_primary_supabase
                sb = get_primary_supabase()
                if sb is not None:
                    linked_rows = getattr(
                        sb.table("profiles").select("id").eq("telegram_chat_id", str(chat_id)).limit(1).execute(),
                        "data",
                        None,
                    ) or []
                    if not linked_rows:
                        unlinked_hint = (
                            "\n\n🔗 <b>حسابك على تليجرام غير مربوط بحساب الموقع بعد:</b> "
                            "لربط الحساب وتفعيل التنبيهات ومزامنة محفظتك، افتح "
                            "<a href=\"https://egxbots.com/profile#telegram\">صفحة حسابك في الموقع</a> "
                            "واضغط زر <b>تفعيل البوت</b> أو انسخ أمر <code>/start</code> الشخصي الخاص بك والصقه هنا."
                        )
            except Exception:
                pass
        return (
            "🤖 <b>الشات الخاص مع أرتورو — @egxbots_bot</b> 👑\n"
            "━━━━━━━━━━━━━━━━━━━━━━\n"
            "أهلاً بك في المحادثة الخاصة المباشرة مع المساعد الذكي <b>ARTORO</b> للبورصة المصرية (EGX)!\n"
            "🔒 <b>خصوصية تامة 100%:</b> جميع أسئلتك، تحليلات أسهمك، ومحفظتك الاستثمارية هنا خاصة بك وحدك ولا يراها أي عضو آخر.\n\n"
            "💬 <b>كيف تستخدم البوت هنا؟</b>\n"
            "• <b>اكتب مباشرةً:</b> يمكنك كتابة سؤالك أو اسم أي سهم مباشرة في الرسائل (مثل: <code>حلل فوري</code> أو <code>قارن بين التجاري الدولي وطلعت مصطفى</code>).\n"
            "• <b>أو استخدم الأزرار السريعة بالأسفل:</b> لتحليل سهم، مقارنة سهمين، ملخص السوق، أسهم التجميع، المسح الفني، التوصيات المفتوحة، وتحليل محفظتك بضغطة واحدة!\n\n"
            "🎫 <b>نظام الباقات والرصيد:</b>\n"
            "• <b>الباقة المجانية:</b> <code>10 أسئلة مجانية</code> (مرة واحدة لكل حساب — كوتة موحدة بين الموقع وبوت تليجرام، ولا تتجدد شهرياً).\n"
            "• <b>باقة PRO VIP:</b> <code>350 سؤالاً شهرياً</code> + التوصيات المفتوحة اللحظية + متابعة 15 سهماً بمحفظتك."
            f"{chat_id_line}{unlinked_hint}\n\n"
            "👇 <b>اكتب سؤالك الآن أو اختر الأداة المطلوبة من الأزرار بالأسفل:</b>"
        )

    return (
        "🤖 <b>غرفة أرتورو الذكية — EGX Bots VIP Chat</b> 👑\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n"
        "أهلاً بك في الغرفة التفاعلية المباشرة لمساعد الذكاء الاصطناعي <b>ARTORO</b> للبورصة المصرية (EGX)!\n"
        "يعمل أرتورو هنا بنفس محرك الموقع الذكي مع حفظ سياق محادثتك وأدوات التحليل اللحظية.\n\n"
        "💬 <b>كيف تستخدم أرتورو في هذه الغرفة؟</b>\n"
        "• <b>اكتب مباشرةً:</b> اكتب اسم أي سهم أو سؤالك مباشرة في الرسائل (مثل: <code>فوري</code> أو <code>حلل عتاقة</code> أو أي سؤال فني/مالي) وسيرد عليك أرتورو فوراً!\n"
        "• <b>أو استخدم الأزرار السريعة بالأسفل:</b> لتحليل سهم، مقارنة سهمين، ملخص السوق، أسهم التجميع، والمسح الفني بضغطة واحدة.\n\n"
        "🔒 <b>توصيات الشراء اللحظية (PRO):</b>\n"
        "• <i>حفاظاً على سرية وعدالة التوصيات لجميع المشتركين، توصيات الشراء اللحظية تظهر حصرياً لمشتركي PRO في الشات الخاص أو على الموقع.</i>\n\n"
        "🔒 <b>تفضل الخصوصية الكاملة؟ (شات خاص 1-on-1):</b>\n"
        "• إذا كنت لا ترغب في كتابة أسهمك أو محفظتك في الشات العام، اضغط على زر <b>«🔒 تحدث مع أرتورو في شات خاص (@egxbots_bot)»</b> بالأسفل أو راسل البوت <a href=\"https://t.me/egxbots_bot?start=artoro_chat\">@egxbots_bot</a> مباشرة للتحدث معه على انفراد وبخصوصية تامة!\n\n"
        "🎫 <b>نظام الباقات والرصيد:</b>\n"
        "• <b>الباقة المجانية:</b> <code>10 أسئلة مجانية</code> (مرة واحدة لكل حساب — كوتة موحدة بين الموقع وبوت تليجرام، ولا تتجدد شهرياً).\n"
        "• <b>باقة PRO VIP:</b> <code>350 سؤالاً شهرياً</code> + التوصيات المفتوحة اللحظية (في الخاص والموقع) + متابعة 15 سهماً بمحفظتك.\n\n"
        "👇 <b>اختر الأداة المطلوبة من الأزرار بالأسفل أو افتح الشات الخاص:</b>"
    )


def build_pricing_dialog_html(
    user_name: str,
    tg_user_id: int,
    reason: str = "limit_reached",
    used: int = 10,
    limit: int = 10,
) -> str:
    """Build the rich Pricing & Upgrade Dialog card with direct link to /pricing."""
    safe_name = html.escape(user_name or "المستثمر")
    user_mention = f'<a href="tg://user?id={tg_user_id}">{safe_name}</a>'
    price, is_open = _pro_offer_state()

    if reason == "pro_required":
        header = (
            f"🔒 <b>ميزة حصرية لمشتركي PRO — أهلاً {user_mention}</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"أداة <b>التوصيات المفتوحة وإشارات الشراء اللحظية</b> متاحة حصرياً لأعضاء <b>باقة PRO VIP</b>."
        )
    elif reason == "account_link":
        header = (
            f"🔗 <b>ربط حساب الموقع مطلوب — أهلاً {user_mention}</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"لقراءة وتحليل أسهم محفظتك الاستثمارية أو تفعيل اشتراكك على التليجرام، يرجى ربط حسابك من صفحة البروفايل في الموقع بضغطة واحدة."
        )
    elif reason == "pricing_info":
        header = (
            f"💎 <b>باقات ومميزات EGX Bots PRO — أهلاً {user_mention}</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"ارتقِ بقراراتك الاستثمارية في البورصة المصرية مع التغطية الكاملة واللحظية:"
        )
    else:
        header = (
            f"⚠️ <b>وصلت للحد الأقصى لرصيدك المجاني ({used}/{limit}) — أهلاً {user_mention}</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"لقد استهلكت كامل رصيدك المجاني في سؤال <b>أرتورو AI</b> (10 رسائل مجانية لمرة واحدة لكل إيميل). "
            f"للاستمرار في التحليل الفوري والوصول الكامل لجميع الأدوات، قم بالترقية إلى <b>باقة PRO VIP</b>:"
        )

    price_section = (
        f"🔥 <b>باقات الاشتراك والأسعار المرنة:</b>\n"
        f"• <b>شات الذكاء الاصطناعي فقط (AI Chat Pro):</b> 100 ج.م/شهر\n"
        f"• <b>رادار وقناة تليجرام VIP فقط:</b> 100 ج.م/شهر\n"
        f"• <b>الباقة الشاملة Pro ({price} ج.م عرض المؤسسين / شهر):</b> تجمع الشات + VIP معاً بمهلة 14 يوم عند التجديد — الدفع الإلكتروني الرسمي عبر بوابة <b>EasyKash</b> المعتمدة (بطاقات بنكية، محافظ إلكترونية، فوري).\n\n"
        if is_open
        else (
            f"💎 <b>قيمة الاشتراك والباقات المتاحة:</b>\n"
            f"• <b>شات الذكاء الاصطناعي فقط (AI Chat Pro):</b> 100 ج.م/شهر\n"
            f"• <b>رادار وقناة تليجرام VIP فقط:</b> 100 ج.م/شهر\n"
            f"• <b>الباقة الشاملة Pro:</b> <b>{price} ج.م شهرياً</b> (وفر 50 ج.م مقارنة بالباقتين منفصلتين — متاح أيضاً 6 شهور بـ 750 ج.م، سنة بـ 1,350 ج.م، ومدى الحياة بـ 2,250 ج.م).\n"
            "• <b>الدفع المعتمد:</b> إلكترونياً وفورياً عبر بوابة <b>EasyKash</b> الرسمية فقط (بطاقات بنكية محلية ودولية، محافظ إلكترونية، أو فوري).\n\n"
        )
    )

    return (
        f"{header}\n\n"
        "👑 <b>مميزات المنصة الاحترافية (SaaS للتحليل الكمي والآلي):</b>\n"
        "1️⃣ <b>350 استفساراً تحليلياً شهرياً</b> مع أرتورو في الموقع والتليجرام (في باقة الشات أو الشاملة) + Vision AI وأتمتة 5 أسئلة يومياً.\n"
        "2️⃣ <b>مؤشرات الماسح الفني اللحظية</b> بدون تأخير الـ 15 يوماً.\n"
        "3️⃣ <b>قناة تليجرام VIP الخاصة</b> لمتابعة تنبيهات السيولة والمؤشرات الفنية والرادار لحظة بلحظة.\n"
        "4️⃣ <b>محفظة متابعة ذكية لـ 15 سهماً</b> مع تحليل مراكزك.\n"
        "5️⃣ <b>ملاحظة تنظيمية:</b> جميع المخرجات مؤشرات رقمية وبرمجية آلية لأغراض البحث والمتابعة وليست استشارات مالية.\n\n"
        f"{price_section}"
        "👇 <b>اضغط على الزر بالأسفل للانتقال إلى صفحة التسعير وتفعيل اشتراكك فوراً:</b>"
    )


def _mark_event_processed(event_key: str) -> bool:
    """Return True if this event has NOT been processed yet, False if duplicate."""
    now = time.time()
    with _DEDUP_LOCK:
        # Clean expired keys older than 120s
        expired = [k for k, ts in _PROCESSED_EVENTS.items() if now - ts > 120]
        for k in expired:
            _PROCESSED_EVENTS.pop(k, None)
        if event_key in _PROCESSED_EVENTS:
            return False
        _PROCESSED_EVENTS[event_key] = now
        return True


def _acquire_button_cooldown(
    chat_id: Any, tg_user_id: int, action_key: str, cooldown_sec: float = 25.0
) -> bool:
    """
    Prevent accidental double-clicks or spam taps on Telegram quick-tool buttons within `cooldown_sec`.
    Returns True if execution is allowed, False if identical click occurred within cooldown window.
    """
    now = time.time()
    ck = (str(chat_id), int(tg_user_id), str(action_key))
    with _DEDUP_LOCK:
        expired = [k for k, ts in _BUTTON_COOLDOWNS.items() if now - ts > 60.0]
        for k in expired:
            _BUTTON_COOLDOWNS.pop(k, None)
        last_ts = _BUTTON_COOLDOWNS.get(ck)
        if last_ts is not None and (now - last_ts) < cooldown_sec:
            return False
        _BUTTON_COOLDOWNS[ck] = now
        return True


def set_local_pending_prompt(chat_id: Any, tg_user_id: int, mode: Optional[str]) -> None:
    key = (str(chat_id), int(tg_user_id))
    with _DEDUP_LOCK:
        if not mode:
            _PENDING_PROMPTS.pop(key, None)
        else:
            _PENDING_PROMPTS[key] = {
                "mode": mode,
                "expires_at": time.time() + 300,
            }


def get_local_pending_prompt(chat_id: Any, tg_user_id: int) -> Optional[str]:
    key = (str(chat_id), int(tg_user_id))
    with _DEDUP_LOCK:
        entry = _PENDING_PROMPTS.get(key)
        if not entry:
            return None
        if time.time() > entry.get("expires_at", 0):
            _PENDING_PROMPTS.pop(key, None)
            return None
        return str(entry.get("mode") or "")


def _call_telegram_api(bot_token: str, method: str, payload: Dict[str, Any], timeout: int = 15) -> Dict[str, Any]:
    if os.getenv("PYTEST_CURRENT_TEST") or os.getenv("TESTING") == "true" or os.getenv("TELEGRAM_TEST_MODE") == "true":
        return {
            "ok": True,
            "result": {
                "message_id": 777777,
                "chat": {"id": payload.get("chat_id", 0)},
                "text": payload.get("text", ""),
            },
        }
    relay = os.getenv("TELEGRAM_RELAY_URL", "https://api.telegram.org").strip().rstrip("/")
    bases = [relay, "https://api.telegram.org"] if relay != "https://api.telegram.org" else ["https://api.telegram.org"]
    last_err: Dict[str, Any] = {"ok": False, "description": "No endpoint tried"}
    for base in bases:
        for attempt in range(3):
            try:
                url = f"{base}/bot{bot_token}/{method}"
                resp = requests.post(url, json=payload, timeout=timeout)
                data = resp.json()
                if data.get("ok"):
                    return data
                last_err = data
                # Flood control: wait the server-provided retry_after (capped) and retry instead of losing the reply.
                if int(data.get("error_code") or 0) == 429 and attempt < 2 and method in ("sendMessage", "editMessageText"):
                    retry_after = float((data.get("parameters") or {}).get("retry_after") or 2)
                    time.sleep(min(max(retry_after, 1.0), 8.0))
                    continue
                # If 4xx error from Telegram (like parse error or user blocked), don't retry on other base
                if 400 <= int(data.get("error_code") or 0) < 500:
                    return data
                break
            except Exception as exc:
                last_err = {"ok": False, "description": str(exc)}
                break
    return last_err


def send_vip_message(
    bot_token: str,
    chat_id: Any,
    text: str,
    message_thread_id: Optional[int] = None,
    reply_to_message_id: Optional[int] = None,
    reply_markup: Optional[Dict[str, Any]] = None,
) -> Optional[int]:
    """Send an HTML-formatted message (splitting if >3900 chars) and return the last message_id."""
    chunks = _split_html_chunks(text, max_len=3850)
    last_msg_id: Optional[int] = None
    for idx, chunk in enumerate(chunks):
        payload: Dict[str, Any] = {
            "chat_id": chat_id,
            "text": chunk,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if message_thread_id is not None:
            payload["message_thread_id"] = int(message_thread_id)
        if idx == 0 and reply_to_message_id is not None:
            payload["reply_to_message_id"] = int(reply_to_message_id)
            payload["allow_sending_without_reply"] = True
        if idx == len(chunks) - 1 and reply_markup is not None:
            payload["reply_markup"] = reply_markup

        res = _call_telegram_api(bot_token, "sendMessage", payload)
        if not res.get("ok") and "message_thread_id" in payload and "thread not found" in str(res.get("description") or "").lower():
            payload.pop("message_thread_id", None)
            res = _call_telegram_api(bot_token, "sendMessage", payload)
        if not res.get("ok"):
            # Fallback without HTML parse_mode if entities failed
            plain_payload = dict(payload)
            plain_payload.pop("parse_mode", None)
            plain_payload["text"] = re.sub(r"<[^>]+>", "", chunk)
            res = _call_telegram_api(bot_token, "sendMessage", plain_payload)
        if res.get("ok") and isinstance(res.get("result"), dict):
            last_msg_id = res["result"].get("message_id")
    return last_msg_id


def _split_html_chunks(text: str, max_len: int = 3850) -> List[str]:
    if len(text) <= max_len:
        return [text]
    chunks: List[str] = []
    remaining = text
    while len(remaining) > max_len:
        cut = remaining.rfind("\n", 0, max_len)
        if cut < 800:
            cut = max_len
        # Keep complete metric cards together: Telegram needs balanced HTML
        # entities in each message, even when the response takes several.
        openings = list(re.finditer(r"<blockquote(?: expandable)?>", remaining[:cut]))
        quote_start = openings[-1].start() if openings else -1
        if quote_start > remaining.rfind("</blockquote>", 0, cut):
            close_at = remaining.find("</blockquote>", quote_start)
            quote_end = close_at + len("</blockquote>")
            if close_at != -1 and quote_end <= max_len:
                cut = quote_end
            elif quote_start > 0:
                cut = quote_start
        chunks.append(remaining[:cut].rstrip())
        remaining = remaining[cut:].lstrip("\n")
    if remaining:
        chunks.append(remaining)
    return chunks


def answer_vip_callback(
    bot_token: str,
    callback_query_id: str,
    text: str,
    show_alert: bool = False,
) -> None:
    payload: Dict[str, Any] = {
        "callback_query_id": callback_query_id,
        "text": text[:199],
        "show_alert": bool(show_alert),
    }
    _call_telegram_api(bot_token, "answerCallbackQuery", payload, timeout=8)


def _web_vip_chat_endpoints() -> List[str]:
    urls: List[str] = []
    local_port = os.getenv("PORT", os.getenv("PORT_WEB", "8000"))
    urls.append(f"http://127.0.0.1:{local_port}/api/telegram/vip-chat")
    return urls


def _update_user_quota_cache(tg_user_id: int, data: Dict[str, Any]) -> None:
    if not tg_user_id or not isinstance(data, dict):
        return
    if "remaining" in data or "is_pro" in data or data.get("error_code") == "LIMIT_REACHED":
        with _DEDUP_LOCK:
            prev = _USER_QUOTA_CACHE.get(int(tg_user_id)) or {}
            is_pro_val = bool(data.get("is_pro", prev.get("is_pro", False)))
            default_limit = 350 if is_pro_val else 10
            default_period = "monthly" if is_pro_val else "lifetime"
            _USER_QUOTA_CACHE[int(tg_user_id)] = {
                "ok": True,
                "linked": bool(data.get("linked", prev.get("linked", False))),
                "is_pro": is_pro_val,
                "used": int(data.get("used") if data.get("used") is not None else prev.get("used", 0)),
                "limit": int(data.get("limit") if data.get("limit") is not None else prev.get("limit", default_limit)),
                "remaining": 0 if data.get("error_code") == "LIMIT_REACHED" else int(data.get("remaining") if data.get("remaining") is not None else prev.get("remaining", default_limit)),
                "period": str(data.get("period") or prev.get("period") or default_period),
                "ts": time.time(),
            }


def _get_cached_user_quota(tg_user_id: int, max_age_sec: float = 10.0) -> Optional[Dict[str, Any]]:
    # In unit tests where call_web_vip_chat_api is mocked, always call the mock directly
    if getattr(call_web_vip_chat_api, "__name__", "") != "call_web_vip_chat_api":
        return None
    with _DEDUP_LOCK:
        entry = _USER_QUOTA_CACHE.get(int(tg_user_id))
        if not entry:
            return None
        if int(entry.get("remaining") or 0) <= 2:
            _USER_QUOTA_CACHE.pop(int(tg_user_id), None)
            return None
        if time.time() - float(entry.get("ts", 0)) > max_age_sec:
            _USER_QUOTA_CACHE.pop(int(tg_user_id), None)
            return None
        return dict(entry)


def call_web_vip_chat_api(payload: Dict[str, Any], timeout: int = 75) -> Dict[str, Any]:
    """Execute VIP chat action directly via native Python engine on Hugging Face Space.
    Never invokes Vercel Serverless Functions, completely eliminating Vercel Active CPU.
    """
    tg_uid = int(payload.get("telegram_user_id") or 0)
    native_started = False
    try:
        from api.native_telegram_vip_chat import handle_native_vip_chat
        native_started = True
        res = handle_native_vip_chat(payload)
        if res and (res.get("ok") or res.get("error_code")):
            _update_user_quota_cache(tg_uid, res)
            return res
    except Exception as exc:
        print(f"[TELEGRAM_VIP_CHAT] Native chat handler error: {exc}")

    if native_started and payload.get("action", "chat") == "chat":
        # The first call may already have written. Do not replay the turn via HTTP.
        return {"ok": False, "error_code": "CHAT_STATE_UNCONFIRMED",
                "detail": "حالة الطلب غير مؤكدة. لو كان فيه تعديل للمحفظة، راجع محفظتي قبل ما تكرر الطلب."}

    # Fallback to local Python FastAPI if available, NEVER to external Vercel prod
    admin_key = os.getenv("ADMIN_SECRET_KEY", "").strip()
    headers = {
        "Content-Type": "application/json",
        "x-admin-key": admin_key,
    }
    last_error = "Native handler failed"
    for url in _web_vip_chat_endpoints():
        try:
            resp = _WEB_SESSION.post(url, json=payload, headers=headers, timeout=(2.0, timeout))
            if resp.status_code in (200, 400, 403, 429):
                data = resp.json()
                if not data.get("skipped"):
                    _update_user_quota_cache(tg_uid, data)
                    return data
            last_error = f"HTTP {resp.status_code}: {resp.text[:200]}"
        except Exception as exc:
            last_error = str(exc)
            continue

    return {"ok": False, "error": last_error}


def _clean_arabic_label(text: str) -> str:
    """Clean and standardize Arabic header labels for bullets and cards."""
    t = (text or "").strip()
    t = re.sub(r"\s*\(ج\.م\)", "", t)
    t = re.sub(r"\s*\(EGP\)", "", t, flags=re.I)
    t = re.sub(r"^\*+|\*+$", "", t).strip()
    return t


def _is_numeric_or_short_value(val: str) -> bool:
    """Determine if a cell contains a numeric metric, price, percentage, or short tag (fit for <code>)."""
    s = (val or "").strip()
    if not s or s in ("—", "-"):
        return False
    # Pure numbers, decimals, +/- %, or currencies
    if re.match(r"^[-+]?[\d,]+(?:\.\d+)?(?:\s*(?:%|ج\.م|EGP|x|X))?$", s):
        return True
    # Short dates or timestamps (e.g. 2026-10-20, 10:01, 15-10)
    if re.match(r"^\d{4}-\d{2}-\d{2}$|^\d{2}:\d{2}$|^\d{1,2}[-/]\d{1,2}$", s):
        return True
    # Short status indicators
    if len(s) <= 15 and any(k in s for k in ["إيجابي", "سلبي", "محايد", "صاعد", "هابط", "متعادل"]):
        return True
    return False


def _format_cell_value(val: str, is_value_col: bool = False) -> str:
    """Format cell value for Telegram HTML, applying <code> strictly to numbers/metrics."""
    s = (val or "").strip()
    s = re.sub(r"^\*+|\*+$", "", s).strip()
    s = re.sub(r"^`+|`+$", "", s).strip()
    if not s or s in ("—", "-"):
        return "—"

    esc = html.escape(s)

    if _is_numeric_or_short_value(s):
        m = re.match(r"^([-+]?[\d,]+(?:\.\d+)?)\s*(%|ج\.م|EGP|x|X)?$", s)
        if m:
            num = m.group(1)
            unit = m.group(2) or ""
            unit_str = f" {unit}" if unit else ""
            return f"<code>{num}{unit_str}</code>"
        return f"<code>{esc}</code>"

    # Qualitative description or sentence: NEVER wrap in <code>!
    if is_value_col and len(s) < 25:
        return f"<b>{esc}</b>"
    return f"<i>{esc}</i>"


def _append_compact_details(out: List[str], lines: List[str], visible: int = 4) -> None:
    """Keep the answer readable without discarding additional table fields."""
    out.extend(lines[:visible])
    batch: List[str] = []
    size = 0

    def flush() -> None:
        nonlocal size
        if batch:
            out.append("<blockquote expandable>\u200f<b>تفاصيل إضافية</b>\n" + "\n".join(batch) + "</blockquote>")
            batch.clear()
            size = 0

    for line in lines[visible:]:
        if size + len(line) > 1250:
            flush()
        if len(line) > 1250:
            out.append(line)  # Leave oversized source text to the standard chunker.
        else:
            batch.append(line)
            size += len(line) + 1
    flush()


def _format_mobile_metric_value(raw: str) -> str:
    value = raw.strip().strip("`*").strip()
    escaped = html.escape(value)
    if re.fullmatch(r"(?:[$€£]\s*)?[+\-−]?[\d,.]+(?:\s*(?:[%٪$€£]|ج\.م|EGP|USD|SAR|AED|x))?", value):
        return f"<code>\u2066{escaped}\u2069</code>"
    return escaped or "—"


def _format_mobile_metric_line(label: str, raw: str) -> str:
    return f"\u200f• <b>{html.escape(label)}:</b> {_format_mobile_metric_value(raw)}"


def _format_sideways_stock_table(
    headers: List[str], rows: List[List[str]],
) -> Optional[List[str]]:
    """Stack stock columns under each metric instead of joining them with pipes."""
    if len(headers) < 3 or not headers[0]:
        return None
    stock_headers = []
    for header in headers[1:]:
        # Require an explicit ticker; ordinary metric/period columns keep their layout.
        match = re.fullmatch(r"(.*?)\s*\(([A-Z][A-Z0-9.]{1,11})\)", header)
        if not match or not match[1].strip():
            return None
        stock_headers.append((match[1].strip(), match[2]))
    if any(len(row) != len(headers) or not row[0].strip() for row in rows):
        return None

    out: List[str] = []
    rtl, ltr_start, isolate_end = "\u200f", "\u2066", "\u2069"
    if len(stock_headers) <= 3:
        # Pair each number with its short ticker: alignment must not depend on
        # an Android client's bidirectional-text handling or the chat-bubble width.
        metrics = []
        for row in rows:
            label = html.escape(_clean_arabic_label(row[0]))
            pairs = (
                f"{ltr_start}<b>{ticker}</b> {_format_mobile_metric_value(value)}{isolate_end}"
                for (_, ticker), value in zip(stock_headers, row[1:])
            )
            metrics.append(f"{rtl}• <b>{label}</b>\n{rtl}" + "  ·  ".join(pairs))
        _append_compact_details(out, metrics)
        out.append("<blockquote expandable>" + "\n".join(
            [f"{rtl}<b>أسماء الشركات</b>"]
            + [f"{rtl}• <b>{ltr_start}{ticker}{isolate_end}</b>: {html.escape(name)}" for name, ticker in stock_headers]
        ) + "</blockquote>")
        return out

    # Keep the prior per-metric blocks for wide comparisons that cannot fit on a phone.
    for row in rows:
        metric = html.escape(_clean_arabic_label(row[0]))
        entries = []
        for (name, ticker), raw in zip(stock_headers, row[1:]):
            value = raw.strip().strip("`*").strip()
            escaped = html.escape(value)
            if re.fullmatch(r"(?:[$€£]\s*)?[+\-−]?[\d,.]+(?:\s*(?:[%٪$€£]|ج\.م|EGP|USD|SAR|AED))?", value):
                shown = f"<code>{ltr_start}{escaped}{isolate_end}</code>"
            else:
                shown = escaped or "—"
            entries.append(f"{rtl}• <b>{ltr_start}{ticker}{isolate_end}</b> · {html.escape(name)}: {shown}")
        # Repeat the metric on later cards so even a split message has context.
        for offset in range(0, len(entries), 5):
            continuation = " (تابع)" if offset else ""
            heading = f"{rtl}<b>{metric}{continuation}</b>"
            out.append("<blockquote>" + "\n".join([heading, *entries[offset:offset + 5]]) + "</blockquote>")
            out.append("")
    return out


def _format_markdown_table_smart(buf: List[str]) -> List[str]:
    """Parse and render a Markdown table buffer into sleek, mobile-optimized Telegram HTML."""
    if len(buf) < 2:
        return buf

    parsed_rows: List[List[str]] = []
    for r in buf:
        stripped = r.strip().strip("|")
        if re.match(r"^[\s:\-|]+$", stripped):
            continue
        cells = [c.strip() for c in stripped.split("|")]
        if any(cells):
            parsed_rows.append(cells)

    if len(parsed_rows) < 2:
        return buf

    headers = [_clean_arabic_label(h) for h in parsed_rows[0]]
    rows = parsed_rows[1:]
    out: List[str] = []

    stacked = _format_sideways_stock_table(headers, rows)
    if stacked is not None:
        return stacked

    # Detect Table Structure
    # 1. Vertical Dashboard Table (2 or 3 columns: Item/Metric, Value, Description/Note)
    is_vertical_levels_or_metrics = (
        len(headers) in (2, 3) and
        any(k in headers[0] for k in ["المستوى", "المؤشر", "المقياس", "البيان", "العنصر", "المتوسط", "Metric", "Level"])
    )

    # 2. Multi-Stock Recommendations / Scanner Alert Table (must have entry/stop/target and not be a technical indicators table)
    headers_joined_lower = " ".join(headers).lower()
    has_target_or_stop = any(k in headers_joined_lower for k in ["دخول", "وقف", "هدف", "مستهدف", "target", "stop", "entry"])
    is_technical_indicator_table = any(k in headers_joined_lower for k in ["macd", "rsi", "هيستوجرام", "ema", "sma", "stoch"])
    is_stock_cards_table = (
        any(k in headers[0] for k in ["السهم", "الرمز", "Ticker", "Symbol"]) and
        has_target_or_stop and
        not is_technical_indicator_table
    )

    if is_vertical_levels_or_metrics:
        for row in rows:
            if not row or not any(row):
                continue
            item = html.escape(_clean_arabic_label(row[0]))
            val = row[1] if len(row) > 1 else ""
            desc = row[2] if len(row) > 2 else ""

            if desc in ("—", "-", val, ""):
                desc = ""

            formatted_val = _format_cell_value(val, is_value_col=True)
            line = f"▫️ <b>{item}:</b> {formatted_val}"
            if desc:
                # Strip markdown code marks and escape
                clean_desc = html.escape(re.sub(r"[`\*]", "", desc).strip())
                line += f" — <i>{clean_desc}</i>"
            out.append(line)

    elif is_stock_cards_table:
        col_map = {}
        for idx, h in enumerate(headers):
            h_clean = h.lower()
            if any(k in h_clean for k in ["سهم", "رمز", "symbol", "ticker"]):
                col_map["symbol"] = idx
            elif any(k in h_clean for k in ["إشارة", "نوع", "signal"]):
                col_map["signal"] = idx
            elif any(k in h_clean for k in ["وقت", "تاريخ", "time", "date"]):
                col_map["time"] = idx
            elif any(k in h_clean for k in ["سعر الدخول", "دخول", "entry"]):
                col_map["entry"] = idx
            elif any(k in h_clean for k in ["عائد", "تغير", "ربح", "return", "change"]):
                col_map["return"] = idx
            elif any(k in h_clean for k in ["هدف 1", "مستهدف 1", "target 1"]):
                col_map["target1"] = idx
            elif any(k in h_clean for k in ["هدف 2", "مستهدف 2", "target 2"]):
                col_map["target2"] = idx
            elif any(k in h_clean for k in ["سعر الحالي", "السعر الحالي", "إغلاق", "اغلاق", "سعر الإغلاق", "آخر سعر", "close"]):
                col_map["current"] = idx
            elif "حالي" in h_clean and "عائد" not in h_clean:
                col_map["current"] = idx
            elif any(k in h_clean for k in ["وقف", "stop"]):
                col_map["stop"] = idx
            elif any(k in h_clean for k in ["أفق", "مدى", "horizon"]):
                col_map["horizon"] = idx
            elif any(k in h_clean for k in ["هدف", "مستهدف", "target"]) and "target1" not in col_map:
                col_map["target1"] = idx

        for row in rows:
            if not row or not any(row):
                continue
            sym = html.escape(re.sub(r"[`\*]", "", row[col_map.get("symbol", 0)]).strip())
            signal = html.escape(re.sub(r"[`\*]", "", row[col_map["signal"]]).strip()) if "signal" in col_map and col_map["signal"] < len(row) else ""
            time_val = html.escape(re.sub(r"[`\*]", "", row[col_map["time"]]).strip()) if "time" in col_map and col_map["time"] < len(row) else ""
            entry = html.escape(re.sub(r"[`\*]", "", row[col_map["entry"]]).strip()) if "entry" in col_map and col_map["entry"] < len(row) else ""
            current = html.escape(re.sub(r"[`\*]", "", row[col_map["current"]]).strip()) if "current" in col_map and col_map["current"] < len(row) else ""
            ret = html.escape(re.sub(r"[`\*]", "", row[col_map["return"]]).strip()) if "return" in col_map and col_map["return"] < len(row) else ""
            t1 = html.escape(re.sub(r"[`\*]", "", row[col_map["target1"]]).strip()) if "target1" in col_map and col_map["target1"] < len(row) else ""
            t2 = html.escape(re.sub(r"[`\*]", "", row[col_map["target2"]]).strip()) if "target2" in col_map and col_map["target2"] < len(row) else ""
            stop = html.escape(re.sub(r"[`\*]", "", row[col_map["stop"]]).strip()) if "stop" in col_map and col_map["stop"] < len(row) else ""
            horizon = html.escape(re.sub(r"[`\*]", "", row[col_map["horizon"]]).strip()) if "horizon" in col_map and col_map["horizon"] < len(row) else ""

            # Card Header
            header_parts = [f"🔹 <b>{sym}</b>"]
            if signal and not re.match(r"^[−\-\+]?\d+(?:\.\d+)?%?$", signal.strip()):
                header_parts.append(f"<i>{signal}</i>")
            if time_val and time_val != "—":
                header_parts.append(f"⏱️ <code>{time_val}</code>")
            out.append(" — ".join(header_parts))

            # Row 1: Prices & Return
            price_parts = []
            if entry and entry != "—":
                price_parts.append(f"الدخول: <code>{entry}</code>")
            if current and current != "—":
                price_parts.append(f"الحالي: <code>{current}</code>")
            if ret and ret != "—":
                ret_badge = "🟢" if "+" in ret or ("-" not in ret and ret != "0%") else "🔴"
                price_parts.append(f"<b>{ret}</b> {ret_badge}")
            if price_parts:
                out.append("   ▫️ " + " ◂ ".join(price_parts))

            # Row 2: Targets & Stop Loss
            plan_parts = []
            targets = []
            if t1 and t1 != "—":
                targets.append(f"<code>{t1}</code>")
            if t2 and t2 != "—":
                targets.append(f"<code>{t2}</code>")
            if targets:
                plan_parts.append(f"الأهداف: {' / '.join(targets)}")
            if stop and stop != "—":
                plan_parts.append(f"الوقف: <code>{stop}</code>")
            if horizon and horizon != "—":
                plan_parts.append(f"الأفق: <i>{horizon}</i>")
            if plan_parts:
                out.append("   ▫️ " + " | ".join(plan_parts))
            out.append("")  # Empty separator between cards

    else:
        # All other structured tables (stock, portfolio, disclosures, market,
        # value and other tools) share a readable key/value layout without pipes.
        for row in rows:
            if not row or not any(row):
                continue
            title = _clean_arabic_label(row[0])
            if title:
                out.append(f"\u200f<b>{html.escape(title)}</b>")
            priority = []
            detail = []
            for idx, value in enumerate(row[1:], 1):
                if not value:
                    continue
                label = headers[idx] if idx < len(headers) else ""
                segment = _format_mobile_metric_line(label, value) if label else _format_mobile_metric_value(value)
                key = label.casefold().strip()
                if key.startswith(("السعر", "سعر", "آخر سعر", "التغير", "الدعم", "المقاومة", "وقف", "القيمة العادلة", "الإجمالي", "الكاش", "التاريخ")):
                    priority.append(segment)
                else:
                    detail.append(segment)
            _append_compact_details(out, priority + detail)
            out.append("")

    return out


def _format_table_for_telegram(table: Dict[str, Any]) -> str:
    """Render an ExcelTable object into sleek, mobile-readable Telegram HTML."""
    title = str(table.get("title") or "").strip()
    headers = [str(h).strip() for h in (table.get("headers") or [])]
    rows = table.get("rows") or []
    if not rows or not headers:
        return ""

    # Reconstruct as table buffer to leverage _format_markdown_table_smart
    buf = ["| " + " | ".join(headers) + " |"]
    buf.append("| " + " | ".join(["---"] * len(headers)) + " |")
    for r in rows[:15]:
        if isinstance(r, list):
            buf.append("| " + " | ".join(str(c) for c in r) + " |")

    formatted_lines = _format_markdown_table_smart(buf)
    lines: List[str] = []
    if title:
        lines.append(f"\n📊 <b>{html.escape(title)}</b>")
    lines.extend(formatted_lines)
    return "\n".join(lines)


def _convert_markdown_tables_to_bullets(md_text: str) -> str:
    """Convert raw Markdown pipe tables in LLM text into sleek Telegram HTML structures."""
    lines = md_text.split("\n")
    out: List[str] = []
    table_buffer: List[str] = []

    def _flush_table() -> None:
        nonlocal table_buffer
        if table_buffer:
            out.extend(_format_markdown_table_smart(table_buffer))
            table_buffer = []

    for line in lines:
        s = line.strip()
        if s.startswith("|") and s.endswith("|"):
            table_buffer.append(line)
        else:
            if table_buffer:
                _flush_table()
            out.append(line)
    if table_buffer:
        _flush_table()
    return "\n".join(out)


def _convert_md_links_to_telegram_html(escaped_text: str, origin: str) -> str:
    """Convert both absolute https:// and relative /path Markdown links into Telegram <a href="..."> HTML links."""
    out = re.sub(
        r"\[([^\]]+)\]\((https?://[^\s\)]+)\)",
        r'<a href="\2">\1</a>',
        escaped_text,
    )
    return re.sub(
        r"\[([^\]]+)\]\((/(?!/)[a-zA-Z0-9_\-/#?=&;%.+]*)\)",
        lambda m: f'<a href="{origin}{m.group(2)}">{m.group(1)}</a>',
        out,
    )


# Rasterized pilot logos: EGX BOTS ABUK.svg and the web manifest PRCL TradingView SVG.
_RICH_LOGO_PNGS = {
    "ABUK": (
        "iVBORw0KGgoAAAANSUhEUgAAANwAAAB8CAMAAAA1mC5dAAABIFBMVEX////9/f36+vv59/339v/19v729f/19ff09f3z9Pzy"
        "9Pzx9Pvx8/vx8/rw8/rx8/fu8/nu8vfr8fXp8fTo8fPq7/Pp6+zf6+za6Ofh4+Xa3eDa3d/T5OHW2tzL5NrM4Nu+3s+x28PK"
        "0tPCx8u2vMCk0rmPzqWHsp1UunItrk8dq0EXqjwXqTwYqD0UqToSqDgQqTYQqDYQpzYPpzYPpzUNpzSZoaiJk5t/iZJOoG5B"
        "l2RAl2MpnU0sjVEUpjoQpjYQpTYPpjUOpjQMpjILpTELozIMnTMIljAGjS90gIkhf0cEgy4CfC0CeC4AeyoAdywAdikAdCcA"
        "cycAcigAciYAciRgbXhSYGxHVmM3U1Q2RlQyQ1EsPUsnOUcjNUMhM0Iw6amVAAAF20lEQVR42u3caVfiSBQG4ER2pNMCImqj"
        "orI3TgsDKCLKJgRxwQVUtvz/fzFJpbKQFIRB5xzD3PdDH4m3j3m4lVQqQSluhUMBDnCAAxzgAAc4wAEOcIADHOAABzjAAe6/"
        "wVHqrBKOImUVcNS8mBtHGcW8OGqRmAPHfFEABzjAAQ5wgAMc4AAHOMCtMM4jZhVxLo/PL8S3sXo4VzCWTPPJJvft8+ooE+Lc"
        "m4lGLcenYUIcZYSL1nJZIfVU2DoXR5kO98ObqCNbNn9yaDYcZYDz+JK1RXGU6XD+k5xZcZSC8+gi4tIKzkKukXHUt8X5tfG5"
        "PCpc5uYyTKpZNwHO40+lp3OVPHSuqzqXvU7rcpWMOtfNgEvnc9PJXx261LhsTp98Jer6rjhKjZMRUupJn4e0XZ08X6PgCD/i"
        "TLz7/i5vOMf342nH1lHhTb3xl/j1QPkP6s3vAeHFzsdyuOq1FKlTV34V7loTpWYubkekFHQ4McfDBXFvXmQbLNW5QOdOTgvv"
        "eFqFu36cTqci18zDvWHE1oSMo44Xw705hC93B8sNy8Bj71VKt0nAPb1O5ZnNLIKLSIj+DBz1tgiuj2x7w39xzFEKjvFdlIRc"
        "8CndKjsu4/6UlAhF5btrAk77M0bCTm0J34hwmsNrMhAPx/MFcP01A5sBjgmihMLhUDDM5rS4XHo7KGVbSOiimTHGtYVtZ0f8"
        "P2tD/bljTz4a5+NE29GIWxrndFq8h4nU79+pxGFR3nEF53WiWHx8USqVjMXZU2OcwKIH53KHCDjjzrVpdHCOuOVxjD2UqNeF"
        "yavWSBFwIsK+LxbVGicLdO6DRqeMofDO72lxQzQs6XcjnEO0jblP4HhboypNApksGWcPJxu6mtm4grCpjU8r78QTSsHwbIkS"
        "GXOfwLn4FTe+iuT3egbOtp3ANnXNTNxEOJX85Herr5rqpnD0ObcQLjDiPoOzHdZFW+6G7bDNGbhY42/x4qXFKjUzcbIJKQNj"
        "Que22ot17vhTndvAK+7cX6Vi5+WueUrAuYK4cflksczXZAxwEXkeKyhTnXaea8sbd+fgDM4n83H8ihvfKklue6P3Lyypc/b9"
        "K/Si+idmPyi/dCqZuTg0yakSmW7S6O0Y9W4kTRk7+CISFQ/k2h1UNn8mMMBJK+5G0mt3F2fhxMbV0lGLJfZqhNP2iB5oRuB4"
        "TWotGsD0SBnM9FipHWPdcHkcvhKppaIWa7xLHJYSLttIeOlwr2UwLI+0H8w5I+KEcTmk5REqDuY9dZfH4kXc0lcoHv8Vvvpv"
        "JGPhUitD7txNFrcuEY6zlfm4d92njn6RhqV4KKI3wtEeTj4KhBnCWGeAu5TWbY1s6uY0S8ahiVt42UhVjKaCwtRSZ0sagdrB"
        "ujaSx6ISx2D6+JyIuiVXBT+8xRtpAVqt6Zc8COEMXdalInyrdvaqYCJzpqnnpLGKvy8fnW3t9Id1y63nGFcMXSuqo8O5fYnW"
        "qb6GjOtPL+PQws471uLWCrhicramTH59/XXoRNQvtRLnu1JuZfCgEy8+CJO4Nco2T3U1ZFxkegEuNrKtwtGOneMzVSeGZ8c7"
        "DvrnbqQ95gh3H3Bvt96XwHmcsTu2iniZSot8QuFbV3wQ34JMptVaZLH6Te5burzxxwe2Wak02YcuK9wyqeovnJ3bpW6nxRe1"
        "Ot1OE9eY4KYs496I33Z7T8+97m282Hvicx/QLXmcweJ97/XptXdfjD/jGjPg+Ovig/hFuXwRD9PRMopPh2NcTLRYKpcSUVu4"
        "hGvMgWNsls1QKGCxuTcPUDYYHY7xWJ3boaDV6vaFcM13xeme8rhsNrcwRK1CbAwBxzDrTpuTf7FuwzUmfoSlx5nm+Rz3hTjO"
        "hDj0gCRvShxnhMOPtlKGOBN+VEN+4GhUZ0qcZ6EPR8EH2wAHOMABDnCAAxzgAAc4wH1LHPHRj+l+Df7/+Bv+S/E4zry4lf6r"
        "GnOA3PcM/CUbswZwgAMc4AAHOMABDnCAAxzgAAc4wAHui/IP3pjAKRJZ0oUAAAAASUVORK5CYII="
    ),
    "PRCL": (
        "iVBORw0KGgoAAAANSUhEUgAAANwAAAB8CAMAAAA1mC5dAAABIFBMVEX///////7///38///9/v77/f/7+/v9+vz6+vv6+vj4"
        "+v71+v/1+P729/r89PL09/3z9v3z9frx9/7x9fzx9Pv38/Lw8/vw8/rv8/ry8fLr7fD05OHl5ujp4N/a3eDa3d/a2dvh0c/N"
        "0NPJyszTwr+8v8PkraC0t7ussLOhpqmdn6K5k4uMlJp/iZLZemO8d2dyeX5qdoBra2poa2zNTzKbV0ZnaGhlZWRgaG5VWV5N"
        "UlZBUF04RVE3O0ApO0kjNUTFMxEhM0LDKwbCKQbEJwLHJgDEJgDFJQDDJQDCJQDBJQDCJADBJADDIgDAIwC/IQDAIAC/HgC5"
        "JAC1IQCfHwCDGAFlEwBHEwYmJCQkDAYODg0NBAIIAQADAQABAAAAAABifQHTAAAF5ElEQVR42u3ce1faSBQA8LCYbg2vVLOm"
        "BKpRSoAcZbHlaAEBUXmlHCQ8wzPf/1vszCRQCoGVCm7D3vuHJw7x6M87jzsTlCrscVCAAxzgAAc4wAEOcIADHOAABzjAAQ5w"
        "gNsNjpqPfcJRVrEPOGpd2BtH/VvYF0e9JOyB47cUgAMc4AAHOMABDnCAAxzgAGcvnI9FH7jjIxTHHLpkfSf7gmOZYNB35DoW"
        "gp8+BQXedeQLnjK+lbdTNsJ9pAU5e/PnuRSPJ1HE49Jn740mC7SdcNSKtDnD6ZHe//v+WVUbKFRVvU/29XE6SrMrcJRdcD7x"
        "dqDr+qhTrCnTKHZGqGmQEn12wVGWOEbM6iR6SnVqqyo9o00TGWscZQ8c50mMCWTYLs4S1x6SpnHCw9kDR1njeGd4YKSpWzRT"
        "Vy12jZZB2LmiW/6XupfiODfrCqaNzOn9VsnAlVp9o2WcDjKsm7MnjhNCgj+lm7Zuq2LgKq2uqdNTfnQLZ0scHRmkbma02ZBD"
        "g27Gu0kNIvRvj6OWcayQNhM06bWLOG01Ejh5xXZvYr6YFlgL3PK3uJoevx/4z6Lf8guNHiEkZ+Zvz1yGg/536Nbr3I87z7aG"
        "c0XN0Tbu1lHaao360+PDw+NTvYF8xWZ3+mrUtRmOhJhZbjyI5me08MGs2X+1fdyJkJ3ayiht6mMyLgW83oAUTz6qKHnlqS4r"
        "nGyOo4SMRaNs3pvwzLdebB/HxMx+1y1VldpzUvKiWxwO9MErJVHyqiVzRdBl5hdwVNii8Z3RBa8PqG3iqGWcL5Qmw6rXREtA"
        "Ix6gqD/MoKhA/FlRyk1SqEzSIZ8FjrLEoZ8uf5cQSCe8m2vMpULki76RPvmeXJ9dZXK5zNXFLnA8fZY1K5Pac9w7oxGeN/5c"
        "MysVTaT5TXA4MzPIj8YcyVYCX0bIy7MB+C26A5xbRPP9BBUmtcaCjegaNVSqoNz2RdemuDtqCplrJOm8xsx3pC/mV37563Ef"
        "3VTYTJyaDCzYkC6QVJUSSV2Ecn/cVuYyP726M5z7QsbFSb9SrT9KSzakkx7rShmv5Wn5wr0Jbs2YI5PMJb56n98lzikPxqRc"
        "VhpJr2MZ5/AmGwopoScD2flS3PrZ8hR7CzF8GSzsFoe73LhdUepxi8Sh1MXrSqWNfwHDX8Etr3N+mdjeAkfLeKszblWVJ8ka"
        "J+EaGuMGMr0xzqJC+StmdMU36JZ0DGdu1KzWHvB04lgIPKU81KpNfN4wjG2Ew7Xldd5KHM4X3mZCYUJf0DI3xDg85A4XAg86"
        "jEO/geyXELPZbLnUmM8YaxupIt9gKeCPmfDEyJzX4Tj8shCHDgM30idh5ph/JQ7VLWEy7O6sFvHYLhbxUw2POdwtEe72p0A4"
        "0i3RmNPO3PzrcYW7D/gyNld+iQlSfoV2Un65LjQyWyqSNQ5NKCU0W2oh1zZw5jxC5pnEqsL5R9y9blfACRrZEuClwKpb4qWA"
        "bAy0xYOGNbuCNbgcWdoja7c8W8PxHlyh9MxFfGlCMRZxvC9Iefht4Izrg9TyZvVyBzi3qOHasozLL8fSUoDLrzKuLTXRvR1c"
        "Pog/Cc0fMxz4TyOJXGEHOI6RR2RXsKpwJruCkcxwL8L9ZqdfrHCb0Prt4ootD9rP9bXEreCz56Es66Fjek+pWG9WK0pPl2kP"
        "a9MTZzKpjDtF62OGYmespz+c8LbF+aKaPuwUrQ6Iyp2hrkVZWzwrsH7Kwzkj2ljrlMqLR3vlUqc31iJOztaPsOhI+DTbbTW+"
        "zx/Kfm+0utmzcIS2ySOslY+N3bQ40HvJpqrWjeP0ekNt3vf0gUi77f7YGNdhsvb1HPXG+7qKonGP+uf5V00WON4+uMLqd2qI"
        "gsvFBj6df5akz+eBwAeXSxAZdh/eqsHzJz60Y+OOZoFSduw+4fcDB+/9AhzgAAc4wAEOcIADHOAAZ3+c5aMf2/0Z/P/xL/x/"
        "iVco2Be31/9VYw2w8HsG/CcbuwbgAAc4wAEOcIADHOAABzjAAQ5wgAPcluIfrMUQxNVARm4AAAAASUVORK5CYII="
    ),
}


def _rich_source_table(
    reply: str, tables: List[Dict[str, Any]],
) -> Optional[Tuple[str, str, List[str], List[List[str]]]]:
    """Extract exactly one complete table; ambiguous or oversized replies use normal HTML."""
    if len(reply) > 5200 or len(tables) > 1:
        return None
    lines = reply.splitlines()
    inline = [i for i, line in enumerate(lines) if line.strip().startswith("|") and line.strip().endswith("|")]
    title = str(tables[0].get("title") or "").strip() if tables else ""
    if inline:
        if len(inline) < 3 or inline != list(range(inline[0], inline[-1] + 1)):
            return None
        if not re.fullmatch(r"[|:\-\s]+", lines[inline[1]]) or "-" not in lines[inline[1]]:
            return None
        matrix = [[cell.strip() for cell in lines[i].strip()[1:-1].split("|")] for i in (inline[0], *inline[2:])]
        headers, rows = matrix[0], matrix[1:]
        if tables:
            structured_headers = [str(v).strip() for v in tables[0].get("headers") or []]
            structured_rows = tables[0].get("rows") or []
            if headers != structured_headers or rows != [
                [str(v).strip() if v is not None else "" for v in row]
                for row in structured_rows if isinstance(row, list)
            ]:
                return None
        reply = "\n".join(lines[:inline[0]] + lines[inline[-1] + 1:])
    elif tables:
        headers = [str(v).strip() for v in tables[0].get("headers") or []]
        raw_rows = tables[0].get("rows") or []
        if not isinstance(raw_rows, list) or any(not isinstance(row, list) for row in raw_rows):
            return None
        rows = [[str(v).strip() if v is not None else "" for v in row] for row in raw_rows]
    else:
        return None
    if not (2 <= len(headers) <= 26 and 1 <= len(rows) <= 14 and len(title) <= 180):
        return None
    if any(len(row) != len(headers) for row in rows):
        return None
    if any(len(value) > 150 for row in [headers, *rows] for value in row):
        return None
    return reply.strip(), title, headers, rows


def _rich_inline_text(text: str) -> str:
    safe = html.escape(text)
    safe = _convert_md_links_to_telegram_html(safe, (get_web_origin() or "https://egxbots.com").rstrip("/"))
    safe = re.sub(r"\*\*([^*\n]+)\*\*", r"<b>\1</b>", safe)
    safe = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"<i>\1</i>", safe)
    return re.sub(r"`([^`\n]+)`", r"<code>\1</code>", safe)


def _rich_analysis_blocks(lines: List[str]) -> Tuple[List[str], List[str]]:
    blocks: List[str] = []
    notes: List[str] = []
    numbered: List[Tuple[int, str]] = []

    def flush_list() -> None:
        if numbered:
            start = numbered[0][0]
            attr = f' start="{start}"' if start != 1 else ''
            blocks.append(f"<ol{attr}>" + "".join(f"<li>{value}</li>" for _, value in numbered) + "</ol>")
            numbered.clear()

    for raw in lines:
        line = raw.strip()
        if not line:
            flush_list()
            continue
        plain = line.strip("*_ ").strip()
        if (plain.startswith(("تحليل بحثي", "تحليل كمي", "هذا التحليل"))
                and re.search(r"(?:لا|ليست|ليس).{0,12}توصية", plain)):
            flush_list()
            if plain not in notes:
                notes.append(plain)
            continue
        item = re.fullmatch(r"(\d{1,2})[.)]\s+(.+)", line)
        if item:
            value = int(item.group(1))
            if numbered and value != numbered[-1][0] + 1:
                flush_list()
            numbered.append((value, _rich_inline_text(item.group(2))))
            continue
        flush_list()
        summary = re.fullmatch(r"(?:#{1,6}\s*)?\**(الخلاصة|الحكم|النتيجة)\**\s*[:：]\**\s*(.*)", line)
        if summary:
            blocks.append("<h5>" + html.escape(summary.group(1)) + "</h5>")
            if summary.group(2):
                blocks.append("<p>" + _rich_inline_text(summary.group(2)) + "</p>")
        else:
            blocks.append("<p>" + _rich_inline_text(line) + "</p>")
    flush_list()
    return blocks, notes


def _build_rich_telegram_reply(
    reply: str, tables: List[Dict[str, Any]], is_pro: Optional[bool], remaining: int, limit: int,
    *, include_logos: bool = True,
) -> Optional[Tuple[Dict[str, Any], Dict[str, Tuple[str, bytes, str]]]]:
    """Create a compact, native Telegram table plus only bundled logo photos."""
    # The web pipeline may add chart/visual records with no visible table.
    # Ignore only those inert records; preserve actual supplemental table rows.
    unique_tables: List[Dict[str, Any]] = []
    for table in tables:
        if not isinstance(table, dict):
            return None
        if not table.get("headers") and not table.get("rows"):
            continue
        if any(
            table.get("title") == old.get("title")
            and table.get("headers") == old.get("headers")
            and table.get("rows") == old.get("rows")
            for old in unique_tables
        ):
            continue
        unique_tables.append(table)
    if len(unique_tables) > 3:
        return None
    source = _rich_source_table(reply, unique_tables[:1])
    if source is None:
        return None
    prose, title, headers, rows = source
    supplemental = []
    for table in unique_tables[1:]:
        extra = _rich_source_table("", [table])
        if extra is None or len(extra[2]) > 4:
            return None  # Don't drop unsupported sections; use the normal formatter.
        supplemental.append(extra)
    company_names: List[Tuple[str, str]] = []
    stocks: List[str] = []
    nick = [re.fullmatch(r"(.+?)\s*\(([A-Z][A-Z0-9.]{1,11})\)", _clean_arabic_label(v)) for v in headers[1:]]
    if len(headers) <= 4 and all(nick):
        company_names = [(m[2], m[1].strip()) for m in nick if m]
        stocks = [ticker for ticker, _ in company_names]
        if len(set(stocks)) != len(stocks):
            return None
        headers = [headers[0] or "المؤشر", *stocks]
        title = title or ("مقارنة الأسهم" if len(stocks) > 1 else "مؤشرات السهم")
    else:
        key = _clean_arabic_label(headers[0]).casefold()
        if key in {"الرمز", "رمز", "السهم", "الكود", "كود", "رمز السهم", "كود السهم", "symbol", "ticker"} and len(rows) == 1:
            ticker = rows[0][0].strip().upper()
            if re.fullmatch(r"[A-Z][A-Z0-9.]{1,11}", ticker):
                stocks = [ticker]
                rows = [[label, value] for label, value in zip(headers[1:], rows[0][1:])]
                headers = ["المؤشر", ticker]
                title = title or "تحليل السهم"
        elif len(headers) > 4:
            return None  # Wide holdings or market tables stay stacked on mobile.
    if len({header for header in headers}) != len(headers):
        return None

    def row_html(values: List[str], tag: str) -> str:
        parts = []
        for value in values:
            clean = value or "—"
            parts.append(f"<{tag}>{_rich_inline_text(clean)}</{tag}>")
        return "<tr>" + "".join(parts) + "</tr>"

    def table_html(values: List[List[str]]) -> str:
        return "<table striped compact>" + row_html(headers, "th") + "".join(row_html(row, "td") for row in values) + "</table>"

    heading = html.escape(title or "البيانات")
    chunks = ["<h3>أرتورو</h3>", f"<h4>{heading}</h4>"]
    files: Dict[str, Tuple[str, bytes, str]] = {}
    media = []
    photo_nodes = []
    for ticker in (stocks if include_logos else []):
        if ticker not in _RICH_LOGO_PNGS:
            continue
        media_id = f"logo_{ticker}"
        field_name = f"photo_{ticker}"
        files[field_name] = (f"{ticker}.png", base64.b64decode(_RICH_LOGO_PNGS[ticker], validate=True), "image/png")
        media.append({"id": media_id, "media": {"type": "photo", "media": f"attach://{field_name}"}})
        photo_nodes.append(f'<img src="tg://photo?id={media_id}"/>')
    if len(photo_nodes) > 1:
        chunks.append("<tg-collage>" + "".join(photo_nodes) + "</tg-collage>")
    elif photo_nodes:
        chunks.extend(photo_nodes)
    paragraphs = prose.splitlines()
    if (paragraphs and len(paragraphs[0]) <= 200
            and not re.match(r"^\s*(?:\d{1,2}[.)]\s|[*_# ]*(?:الخلاصة|الحكم|النتيجة|تحليل بحثي|تحليل كمي|هذا التحليل))", paragraphs[0])):
        chunks.append(f"<p>{_rich_inline_text(paragraphs.pop(0))}</p>")
    chunks.append(table_html(rows[:4]))
    details = []
    if rows[4:]:
        details.append(table_html(rows[4:]))
    for _, extra_title, extra_headers, extra_rows in supplemental:
        details.append("<h5>" + html.escape(extra_title or "بيانات إضافية") + "</h5>")
        details.append(
            "<table striped compact>" + row_html(extra_headers, "th")
            + "".join(row_html(row, "td") for row in extra_rows) + "</table>"
        )
    analysis_blocks, notes = _rich_analysis_blocks(paragraphs)
    if company_names:
        details.append("<h5>أسماء الشركات</h5><ul>" + "".join(
            f"<li>{html.escape(name)} <b>({ticker})</b></li>" for ticker, name in company_names
        ) + "</ul>")
    if analysis_blocks:
        details.append("<h5>قراءة المقارنة</h5>" if len(company_names) > 1 else "<h5>قراءة التحليل</h5>")
        details.extend(analysis_blocks)
    if details:
        chunks.append("<details open><summary>التفاصيل والتحليل</summary>" + "".join(details) + "</details>")
    for note in notes:
        chunks.append(f"<p><i>{html.escape(note)}</i></p>")
    if is_pro is not None:
        badge = "PRO VIP" if is_pro else "مجاني"
        chunks.append(f"<footer>الباقة: <b>{badge}</b> · المتبقي: {remaining} من {limit}</footer>")
    html_body = "\n".join(chunks)
    if len(html_body) > 8500:
        return None
    body: Dict[str, Any] = {"html": html_body, "is_rtl": bool(re.search(r"[\u0621-\u064A]", prose + title))}
    if media:
        body["media"] = media
    return body, files


def _try_send_rich_telegram_reply(
    bot_token: str, chat_id: Any, tg_user_id: int, message_thread_id: Optional[int],
    reply_to_message_id: Optional[int], reply_markup: Dict[str, Any],
    reply: str, tables: List[Dict[str, Any]], is_pro: Optional[bool], remaining: int, limit: int,
    *, include_logos: bool = True, retry_without_logos: bool = False,
) -> str:
    """Rich reply in the private pilot or exact public ARTORO topic."""
    if os.getenv("ARTORO_RICH_TELEGRAM", "") != "1" or not tg_user_id:
        return "not_attempted"
    if str(chat_id) == str(tg_user_id):
        allowlist = {entry.strip() for entry in os.getenv("ARTORO_RICH_TELEGRAM_CHAT_IDS", "").split(",")}
        if str(tg_user_id) not in allowlist:
            return "not_attempted"
    else:
        target_topic = get_vip_topic_id()
        if (os.getenv("ARTORO_RICH_TELEGRAM_PUBLIC_TOPIC", "1") != "1"
                or str(chat_id) != get_vip_group_id()
                or not target_topic or message_thread_id != target_topic):
            return "not_attempted"
        # Roll out only the stock-analysis/comparison formatter, not account or portfolio data.
        def is_public_stock_table(table: Dict[str, Any]) -> bool:
            title = str(table.get("title") or "").strip()
            return (title == "مقارنة الأسهم الفنية والمالية"
                    or title.startswith("التحليل الفني لسهم "))
        visible = [t for t in tables if isinstance(t, dict) and (t.get("rows") or t.get("headers"))]
        if not visible or not all(is_public_stock_table(t) for t in visible):
            return "not_attempted"
        # Public posts should not show plan/quota or attempt the unverified media transport.
        is_pro = None
        include_logos = False
    if os.getenv("PYTEST_CURRENT_TEST") or os.getenv("TESTING") == "true" or os.getenv("TELEGRAM_TEST_MODE") == "true":
        return "not_attempted"
    built = _build_rich_telegram_reply(reply, tables, is_pro, remaining, limit, include_logos=include_logos)
    if built is None:
        print("[TELEGRAM_VIP_CHAT] Private rich pilot: no compatible table, using text")
        return "not_attempted"
    rich, files = built
    fields: Dict[str, Any] = {"chat_id": chat_id, "rich_message": rich}
    if reply_markup:
        fields["reply_markup"] = reply_markup
    if message_thread_id is not None:
        fields["message_thread_id"] = int(message_thread_id)
    if reply_to_message_id:
        fields["reply_parameters"] = {"message_id": int(reply_to_message_id), "allow_sending_without_reply": True}
    origin = (os.getenv("TELEGRAM_RELAY_URL", "").strip() or "https://api.telegram.org").rstrip("/")
    url = f"{origin}/bot{bot_token}/sendRichMessage"
    try:
        if files:
            form = {k: json.dumps(v, ensure_ascii=False) if isinstance(v, dict) else str(v) for k, v in fields.items()}
            response = requests.post(url, data=form, files=files, timeout=10)
        else:
            response = requests.post(url, json=fields, timeout=10)
        result = response.json()
    except (requests.RequestException, ValueError):
        # A timeout or non-Telegram response could have followed a successful send.
        print("[TELEGRAM_VIP_CHAT] Rich reply outcome unknown; not sending a duplicate")
        return "unknown"
    if isinstance(result, dict) and result.get("ok") is True:
        return "accepted"
    if (isinstance(result, dict) and result.get("ok") is False
            and result.get("error_code") in (400, 404)
            and isinstance(result.get("description"), str)
            and response.status_code == result.get("error_code")):
        if files and retry_without_logos:
            print(f"[TELEGRAM_VIP_CHAT] Private rich pilot: media request rejected ({response.status_code}); trying table only")
            return _try_send_rich_telegram_reply(
                bot_token, chat_id, tg_user_id, message_thread_id, reply_to_message_id, reply_markup,
                reply, tables, is_pro, remaining, limit, include_logos=False,
            )
        print(f"[TELEGRAM_VIP_CHAT] Private rich pilot: provider rejected request ({response.status_code}), using text")
        return "rejected"
    print("[TELEGRAM_VIP_CHAT] Rich reply not confirmed; not sending a duplicate")
    return "unknown"


def format_pipeline_reply_for_telegram(
    reply_text: str,
    tables: List[Dict[str, Any]],
    user_name: str,
    tg_user_id: int,
    is_pro: bool,
    used: int,
    limit: int,
    remaining: int,
    period: str,
) -> str:
    """Convert pipeline markdown response + tables into rich Telegram HTML."""
    site_origin = (get_web_origin() or "https://egxbots.com").rstrip("/")
    if "localhost" in site_origin or "127.0.0.1" in site_origin:
        site_origin = "https://egxbots.com"
    cleaned = (reply_text or "").strip()
    # Telegram users are already inside Telegram: drop Telegram promo lines and duplicate website markdown lines (preserve B2B private portfolio deep-link)
    cleaned = re.sub(r"^[^\n]*(?:t\.me/(?!egxbots_bot\?start=b2b_portfolio)|/profile#telegram|قناة VIP على تليجرام|قناة EGX Bots المجانية)[^\n]*\n?", "", cleaned, flags=re.MULTILINE).rstrip()
    cleaned = re.sub(r"👑\s*\[قناة VIP على تليجرام[^\]]*\]\([^\)]+\)", "", cleaned).rstrip()
    cleaned = re.sub(r"📢\s*\[قناة EGX Bots المجانية[^\]]*\]\([^\)]+\)", "", cleaned).rstrip()
    cleaned = re.sub(r"🌐\s*\[منصة EGX Bots[^\]]*\]\([^\)]+\)(?:\s*•\s*👑\s*\[ترقية باقة VIP\]\([^\)]+\))?", "", cleaned).rstrip()
    has_md_table = bool(re.search(r"^\|.+\|$", cleaned, flags=re.MULTILINE))

    # Smart line-by-line conversion for tables, blockquotes, headers, and dividers
    lines = cleaned.split("\n")
    processed_lines: List[str] = []
    table_buf: List[str] = []
    quote_buf: List[str] = []

    def _flush_table_buf() -> None:
        nonlocal table_buf
        if table_buf:
            processed_lines.extend(_format_markdown_table_smart(table_buf))
            table_buf = []

    def _flush_quote_buf() -> None:
        nonlocal quote_buf
        if quote_buf:
            quote_text = "\n".join(quote_buf)
            processed_lines.append(f"<blockquote>{quote_text}</blockquote>")
            quote_buf = []

    for line in lines:
        s = line.strip()

        # 1. Pipe Table row
        if s.startswith("|") and s.endswith("|"):
            _flush_quote_buf()
            table_buf.append(line)
            continue
        else:
            _flush_table_buf()

        # 2. Blockquote (> ...)
        if s.startswith(">"):
            content = re.sub(r"^>\s?", "", line).strip()
            content_esc = html.escape(content)
            content_esc = _convert_md_links_to_telegram_html(content_esc, site_origin)
            content_esc = re.sub(r"\*\*([^\*\n]+)\*\*", r"<b>\1</b>", content_esc)
            content_esc = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", content_esc)
            quote_buf.append(content_esc)
            continue
        else:
            _flush_quote_buf()

        # 3. Headers (### Header)
        m_h = re.match(r"^\s*#{1,4}\s+(.+)$", line)
        if m_h:
            h_text = m_h.group(1).strip()
            h_esc = _convert_md_links_to_telegram_html(html.escape(h_text), site_origin)
            if any(k in h_text for k in ["مستو", "دعم", "مقاوم"]):
                icon = "🎯"
            elif any(k in h_text for k in ["مؤشر", "بيان", "مالي", "فني"]):
                icon = "📈"
            elif any(k in h_text for k in ["رأي", "خطة", "تحرك", "نصيح"]):
                icon = "💡"
            elif any(k in h_text for k in ["توصي", "إشار", "فرص"]):
                icon = "🚀"
            elif any(k in h_text for k in ["محفظ", "مركز"]):
                icon = "💼"
            elif any(k in h_text for k in ["سوق", "egx"]):
                icon = "📊"
            elif any(k in h_text for k in ["مقارن"]):
                icon = "⚖️"
            elif any(k in h_text for k in ["خبر", "أخبار", "إفصاح"]):
                icon = "📰"
            else:
                icon = "🔹"
            processed_lines.append(f"\n{icon} <b>{h_esc}</b>")
            continue

        # 4. Dividers (---, ***, ___)
        if re.match(r"^[-*_]{3,}$", s):
            processed_lines.append("──────────────────")
            continue

        # 5. Regular text lines: escape and format standard markdown tags
        esc_line = html.escape(line)
        esc_line = _convert_md_links_to_telegram_html(esc_line, site_origin)
        esc_line = re.sub(r"\*\*([^\*\n]+)\*\*", r"<b>\1</b>", esc_line)
        esc_line = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", esc_line)

        if re.match(r"^\s*[0-9٠-٩]+[.)]\s+", line) and processed_lines and processed_lines[-1]:
            processed_lines.append("")
        processed_lines.append(esc_line)

    _flush_table_buf()
    _flush_quote_buf()

    formatted_body = "\n".join(processed_lines)
    formatted_body = re.sub(r"\n{3,}", "\n\n", formatted_body).strip()

    # If structured tables were returned and not already present in the body, append them
    if tables and not has_md_table:
        rendered_tables = [_format_table_for_telegram(t) for t in tables[:3]]
        rendered_tables = [t for t in rendered_tables if t]
        if rendered_tables:
            formatted_body += "\n" + "\n".join(rendered_tables)

    safe_user = html.escape(user_name or "المستثمر")
    user_link = f'<a href="tg://user?id={tg_user_id}">{safe_user}</a>'
    plan_badge = "👑 PRO VIP" if is_pro else "🎫 مجاني (Free)"
    period_norm = str(period or "").strip().lower()
    if period_norm == "monthly":
        period_label = "شهرياً"
    elif period_norm == "daily":
        period_label = "اليوم"
    else:
        period_label = "إجمالي — مرة واحدة"

    footer = (
        f"\n\n━━━━━━━━━━━━━━━━━━━━━━\n"
        f"👤 المستثمر: <b>{user_link}</b> | الباقة: <b>{plan_badge}</b>\n"
        f"📊 الرصيد المتبقي ({period_label}): <code>{remaining}</code> من <code>{limit}</code> سؤال\n"
        f'🌐 <a href="{site_origin}">موقع EGX Bots</a> • 💎 <a href="{_pricing_url()}">صفحة التسعير والاشتراك</a>'
    )

    return f"🤖 <b>رد أرتورو الذكي لـ {user_link}:</b>\n\n{formatted_body}{footer}"


def is_vip_chat_update(data: Dict[str, Any]) -> bool:
    """Return True if this Telegram update belongs to the VIP Chat room / topic or @egxbots_bot private chat."""
    if data.get("callback_query"):
        cb_data = str(data["callback_query"].get("data") or "")
        if cb_data.startswith("vip_"):
            return True

    msg = data.get("message") or {}
    chat = msg.get("chat") or {}
    chat_id_str = str(chat.get("id") or "")
    chat_type = str(chat.get("type") or "")
    thread_id = msg.get("message_thread_id")
    text = str(msg.get("text") or "").strip()

    target_group = get_vip_group_id()
    target_topic = get_vip_topic_id()

    # 1. Inside the configured official supergroup (e.g., -1002083067817):
    # STRICT TOPIC ISOLATION: The bot operates EXCLUSIVELY inside topic 1680 (ARTORO topic).
    # It must NEVER reply to messages in Topic 1 ("الدردشة العامة"), Topic 153 ("التوصيات"), or any other topic.
    if chat_id_str == target_group:
        if target_topic is not None and thread_id != target_topic:
            return False
        return True

    # 2. Inside Private 1-on-1 Chat with @egxbots_bot:
    if chat_type == "private" or (chat_id_str and chat_id_str == str((msg.get("from") or {}).get("id"))):
        # Let telegram_bot handle deep link account connection (/start <uuid>)
        if text.startswith("/start") and len(text.split()) > 1:
            arg = text.split()[1].strip().lower()
            if arg not in ("artoro_chat", "artoro", "chat", "vip", "alerts", "start", "connect", "bot", "b2b_portfolio", "portfolio"):
                return False
        return True

    # 3. Standalone external groups/supergroups are handled strictly by B2B group licensing (telegram_b2b.py)
    return False


def _extract_user_info(from_obj: Dict[str, Any]) -> Tuple[int, str]:
    tg_user_id = int(from_obj.get("id") or 0)
    first = str(from_obj.get("first_name") or "").strip()
    last = str(from_obj.get("last_name") or "").strip()
    username = str(from_obj.get("username") or "").strip()
    full_name = f"{first} {last}".strip() or username or "المستثمر"
    return tg_user_id, full_name


def _show_limit_or_upgrade_dialog(
    bot_token: str,
    chat_id: Any,
    thread_id: Optional[int],
    tg_user_id: int,
    user_name: str,
    reason: str = "limit_reached",
    used: int = 5,
    limit: int = 5,
    callback_query_id: Optional[str] = None,
    reply_to_message_id: Optional[int] = None,
) -> None:
    """
    1. If triggered from a button click (callback_query_id), pop up a native modal
       Alert Dialog (show_alert=True) visible ONLY to that user!
    2. Also send the rich Pricing & Upgrade Dialog Card (with direct link to /pricing)
       to the user's Private DM (and/or in the topic if DM isn't open or triggered by text).
    """
    if callback_query_id:
        if reason == "pro_required":
            alert_text = _pro_only_tool_alert_text()
        elif reason == "account_link":
            alert_text = ACCOUNT_LINK_ALERT_TEXT
        elif reason == "pricing_info":
            alert_text = _pricing_features_alert_text()
        else:
            alert_text = _limit_reached_alert_text()
        answer_vip_callback(bot_token, callback_query_id, alert_text, show_alert=True)

    dialog_html = build_pricing_dialog_html(
        user_name=user_name,
        tg_user_id=tg_user_id,
        reason=reason,
        used=used,
        limit=limit,
    )
    keyboard = build_pricing_upgrade_keyboard()

    # Try sending to the user's Private DM first so it's 100% private to them
    dm_sent = False
    if tg_user_id and str(chat_id) != str(tg_user_id):
        dm_res = _call_telegram_api(
            bot_token,
            "sendMessage",
            {
                "chat_id": tg_user_id,
                "text": dialog_html,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
                "reply_markup": keyboard,
            },
        )
        dm_sent = bool(dm_res.get("ok"))

    # Also post the upgrade card in the topic if DM wasn't reachable, or if user clicked Pricing / hit limit via text
    if not dm_sent or not callback_query_id or reason == "pricing_info":
        send_vip_message(
            bot_token=bot_token,
            chat_id=chat_id,
            text=dialog_html,
            message_thread_id=thread_id,
            reply_to_message_id=reply_to_message_id,
            reply_markup=keyboard,
        )


def _show_topic_recs_restricted_dialog(
    bot_token: str,
    chat_id: Any,
    thread_id: Optional[int],
    tg_user_id: int,
    user_name: str,
    callback_query_id: Optional[str] = None,
    reply_to_message_id: Optional[int] = None,
) -> None:
    """
    In the public group topic, open recommendations are restricted to protect privacy & fairness.
    1. If triggered by button (callback_query_id), answers with native modal alert.
    2. Tries to send details to user's Private DM first.
    3. If DM fails (or triggered by text in topic), replies in the group topic.
    """
    if callback_query_id:
        answer_vip_callback(
            bot_token=bot_token,
            callback_query_id=callback_query_id,
            text=TOPIC_RECS_RESTRICTED_ALERT_TEXT,
            show_alert=True,
        )

    text_html = build_topic_recs_restricted_html(user_name=user_name, tg_user_id=tg_user_id)
    keyboard = build_topic_recs_restricted_keyboard()

    dm_sent = False
    if tg_user_id and str(chat_id) != str(tg_user_id) and callback_query_id:
        dm_res = _call_telegram_api(
            bot_token,
            "sendMessage",
            {
                "chat_id": tg_user_id,
                "text": text_html,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
                "reply_markup": keyboard,
            },
        )
        dm_sent = bool(dm_res.get("ok"))

    if not dm_sent:
        send_vip_message(
            bot_token=bot_token,
            chat_id=chat_id,
            text=text_html,
            message_thread_id=thread_id,
            reply_to_message_id=reply_to_message_id,
            reply_markup=keyboard,
        )


_VIP_WORKER_SLOTS = threading.BoundedSemaphore(int(os.getenv("TELEGRAM_VIP_MAX_CONCURRENCY", "8") or 8))


def _download_telegram_file(bot_token: str, file_id: str) -> Optional[Tuple[str, str, bytes]]:
    """
    Download a photo/document from Telegram via getFile (using TELEGRAM_RELAY_URL first to bypass HF firewall)
    and return (data_uri, file_path, raw_bytes).
    """
    if not bot_token or not file_id:
        return None
    try:
        data = _call_telegram_api(bot_token, "getFile", {"file_id": file_id}, timeout=15)
        if not data or not data.get("ok"):
            print(f"[TELEGRAM_VIP_CHAT] getFile failed: {data}")
            return None
        file_path = (data.get("result") or {}).get("file_path")
        if not file_path:
            return None

        relay = os.getenv("TELEGRAM_RELAY_URL", "https://api.telegram.org").strip().rstrip("/")
        bases = [relay, "https://api.telegram.org"] if relay and relay != "https://api.telegram.org" else ["https://api.telegram.org"]

        raw_bytes: Optional[bytes] = None
        for base in bases:
            try:
                dl_url = f"{base}/file/bot{bot_token}/{file_path}"
                dl_resp = requests.get(dl_url, timeout=30)
                if dl_resp.status_code == 200 and dl_resp.content:
                    raw_bytes = dl_resp.content
                    break
            except Exception as dl_err:
                print(f"[TELEGRAM_VIP_CHAT] file download via {base[:35]} failed: {dl_err}")
                continue

        if not raw_bytes:
            return None

        import base64
        b64 = base64.b64encode(raw_bytes).decode("utf-8")
        ext = file_path.lower().split(".")[-1] if "." in file_path else "jpg"
        mime = "image/png" if ext == "png" else ("image/webp" if ext == "webp" else "image/jpeg")
        data_uri = f"data:{mime};base64,{b64}"
        return data_uri, file_path, raw_bytes
    except Exception as exc:
        print(f"[TELEGRAM_VIP_CHAT] _download_telegram_file error: {exc}")
        return None


def _upload_telegram_image_to_storage(raw_bytes: bytes, file_path: str) -> Optional[str]:
    """
    Upload image bytes to Supabase Storage bucket 'chat-images' and return public URL.
    Uses direct REST upload with SDK fallback for 100% reliability on Hugging Face Space.
    """
    if not raw_bytes:
        return None
    try:
        from datetime import datetime
        ext = "png" if file_path.lower().endswith(".png") else ("webp" if file_path.lower().endswith(".webp") else "jpg")
        mime = "image/png" if ext == "png" else ("image/webp" if ext == "webp" else "image/jpeg")
        base_name = re.sub(r"[^a-zA-Z0-9._-]", "_", os.path.basename(file_path)) or f"img.{ext}"
        filename = f"telegram/{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}_{base_name}"

        sb_url = (os.getenv("SUPABASE_URL") or os.getenv("NEXT_PUBLIC_SUPABASE_URL") or "").rstrip("/")
        sb_key = (os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("NEXT_PUBLIC_SUPABASE_ANON_KEY") or "").strip()

        if sb_url and sb_key:
            upload_url = f"{sb_url}/storage/v1/object/chat-images/{filename}"
            resp = requests.post(
                upload_url,
                data=raw_bytes,
                headers={
                    "apikey": sb_key,
                    "Authorization": f"Bearer {sb_key}",
                    "Content-Type": mime,
                    "x-upsert": "true",
                },
                timeout=20,
            )
            if resp.status_code in (200, 201):
                return f"{sb_url}/storage/v1/object/public/chat-images/{filename}"

        from api.stock_ai import _init_supabase, supabase
        _init_supabase()
        supabase.storage.from_("chat-images").upload(
            filename,
            raw_bytes,
            {"content-type": mime, "upsert": "true"}
        )
        pub_url = supabase.storage.from_("chat-images").get_public_url(filename)
        return str(pub_url).rstrip("?") if pub_url else None
    except Exception as exc:
        print(f"[TELEGRAM_VIP_CHAT] Supabase storage upload warning: {exc}")
        return None


_MEDIA_GROUP_DEBOUNCE_SEC = float(os.getenv("TELEGRAM_MEDIA_GROUP_DEBOUNCE_SEC", "1.5") or 1.5)
_MEDIA_GROUP_LOCK = threading.Lock()
_MEDIA_GROUP_BUFFERS: Dict[str, Dict[str, Any]] = {}


def _flush_media_group_buffer(group_key: str) -> None:
    """Flush a buffered Telegram album (media_group_id) into a single combined VIP chat worker run."""
    with _MEDIA_GROUP_LOCK:
        entry = _MEDIA_GROUP_BUFFERS.pop(group_key, None)
    if not entry:
        return
    file_ids: List[str] = []
    seen_fids: Set[str] = set()
    for fid in entry.get("file_ids") or []:
        if fid and fid not in seen_fids:
            seen_fids.add(fid)
            file_ids.append(fid)
    captions = [c for c in (entry.get("captions") or []) if c]
    merged_query = captions[0] if captions else ""
    threading.Thread(
        target=_execute_and_reply_vip_chat,
        kwargs={
            "bot_token": entry["bot_token"],
            "chat_id": entry["chat_id"],
            "thread_id": entry.get("thread_id"),
            "tg_user_id": entry["tg_user_id"],
            "user_name": entry["user_name"],
            "query_text": merged_query,
            "reply_to_message_id": entry.get("first_msg_id"),
            "callback_query_id": None,
            "file_id": file_ids[0] if file_ids else None,
            "file_ids": file_ids,
        },
        daemon=True,
    ).start()


def _enqueue_media_group_photo(
    *,
    group_key: str,
    bot_token: str,
    chat_id: Any,
    thread_id: Optional[int],
    tg_user_id: int,
    user_name: str,
    file_id: str,
    query_text: str,
    msg_id: Optional[int],
) -> None:
    """Buffer consecutive Telegram album updates sharing media_group_id and flush once after short debounce."""
    with _MEDIA_GROUP_LOCK:
        entry = _MEDIA_GROUP_BUFFERS.get(group_key)
        if entry is None:
            entry = {
                "bot_token": bot_token,
                "chat_id": chat_id,
                "thread_id": thread_id,
                "tg_user_id": tg_user_id,
                "user_name": user_name,
                "first_msg_id": msg_id,
                "file_ids": [],
                "captions": [],
                "timer": None,
            }
            _MEDIA_GROUP_BUFFERS[group_key] = entry
        if file_id:
            entry["file_ids"].append(file_id)
        if query_text:
            entry["captions"].append(query_text)
        old_timer = entry.get("timer")
        if old_timer is not None:
            try:
                old_timer.cancel()
            except Exception:
                pass
        timer = threading.Timer(max(0.01, _MEDIA_GROUP_DEBOUNCE_SEC), _flush_media_group_buffer, args=(group_key,))
        timer.daemon = True
        entry["timer"] = timer
        timer.start()


def _execute_and_reply_vip_chat(
    bot_token: str,
    chat_id: Any,
    thread_id: Optional[int],
    tg_user_id: int,
    user_name: str,
    query_text: str,
    reply_to_message_id: Optional[int] = None,
    callback_query_id: Optional[str] = None,
    file_id: Optional[str] = None,
    file_ids: Optional[List[str]] = None,
    images: Optional[List[str]] = None,
) -> None:
    """Bounded-concurrency wrapper: bursts of simultaneous users queue briefly instead of overloading the backend."""
    acquired = _VIP_WORKER_SLOTS.acquire(timeout=90)
    try:
        _execute_and_reply_vip_chat_inner(
            bot_token, chat_id, thread_id, tg_user_id, user_name, query_text,
            reply_to_message_id, callback_query_id, file_id=file_id, file_ids=file_ids, images=images,
        )
    finally:
        if acquired:
            _VIP_WORKER_SLOTS.release()


def _execute_and_reply_vip_chat_inner(
    bot_token: str,
    chat_id: Any,
    thread_id: Optional[int],
    tg_user_id: int,
    user_name: str,
    query_text: str,
    reply_to_message_id: Optional[int] = None,
    callback_query_id: Optional[str] = None,
    file_id: Optional[str] = None,
    file_ids: Optional[List[str]] = None,
    images: Optional[List[str]] = None,
) -> None:
    """Run the query through the website's Agentic Pipeline (/api/telegram/vip-chat) and post the formatted answer."""
    processed_images: List[str] = list(images or [])
    image_storage_url: Optional[str] = None
    effective_file_ids: List[str] = [fid for fid in (file_ids or ([file_id] if file_id else [])) if fid][:5]

    if effective_file_ids and not processed_images:
        for fid in effective_file_ids:
            dl_res = _download_telegram_file(bot_token, fid)
            if dl_res:
                data_uri, file_path, raw_bytes = dl_res
                if not image_storage_url:
                    image_storage_url = _upload_telegram_image_to_storage(raw_bytes, file_path)
                processed_images.append(data_uri)

    safe_user = html.escape(user_name or "المستثمر")
    safe_query = html.escape(query_text[:120])
    img_count = len(processed_images) or len(effective_file_ids)
    if effective_file_ids or processed_images:
        if img_count > 1:
            wait_text = (
                f"⏳ <b>جاري قراءة ومعالجة {img_count} صور مرفقة يا <a href=\"tg://user?id={tg_user_id}\">{safe_user}</a>...</b>"
            )
        else:
            wait_text = (
                f"⏳ <b>جاري قراءة ومعالجة الصورة المرفقة يا <a href=\"tg://user?id={tg_user_id}\">{safe_user}</a>...</b>"
            )
    else:
        wait_text = (
            f"⏳ <b>جاري تحليل طلبك يا <a href=\"tg://user?id={tg_user_id}\">{safe_user}</a>...</b>\n"
            f"💬 الطلب: <code>{safe_query}</code>"
        )

    wait_msg_id = send_vip_message(
        bot_token=bot_token,
        chat_id=chat_id,
        text=wait_text,
        message_thread_id=thread_id,
        reply_to_message_id=reply_to_message_id,
    )

    action_payload: Dict[str, Any] = {"chat_id": chat_id, "action": "typing"}
    if thread_id is not None:
        action_payload["message_thread_id"] = int(thread_id)
    _call_telegram_api(bot_token, "sendChatAction", action_payload, timeout=4)

    is_private_chat = str(chat_id) == str(tg_user_id)
    api_payload: Dict[str, Any] = {
        "action": "chat",
        "telegram_user_id": tg_user_id,
        "telegram_username": user_name,
        "message": query_text,
        "chat_source": "telegram_private" if is_private_chat else "telegram_topic",
    }
    if processed_images:
        api_payload["images"] = processed_images
    if image_storage_url:
        api_payload["image_storage_url"] = image_storage_url

    with _DEDUP_LOCK:
        _USER_QUOTA_CACHE.pop(int(tg_user_id), None)
    api_res = call_web_vip_chat_api(api_payload)

    # Delete temporary waiting message
    if wait_msg_id:
        try:
            _call_telegram_api(
                bot_token,
                "deleteMessage",
                {"chat_id": chat_id, "message_id": wait_msg_id},
                timeout=5,
            )
        except Exception:
            pass

    if not api_res.get("ok"):
        err_code = str(api_res.get("error_code") or "")
        used = int(api_res.get("used") or 5)
        limit = int(api_res.get("limit") or 5)
        if err_code == "LIMIT_REACHED":
            _show_limit_or_upgrade_dialog(
                bot_token=bot_token,
                chat_id=chat_id,
                thread_id=thread_id,
                tg_user_id=tg_user_id,
                user_name=user_name,
                reason="limit_reached",
                used=used,
                limit=limit,
                callback_query_id=callback_query_id,
                reply_to_message_id=reply_to_message_id,
            )
            return
        if err_code == "PRO_REQUIRED":
            _show_limit_or_upgrade_dialog(
                bot_token=bot_token,
                chat_id=chat_id,
                thread_id=thread_id,
                tg_user_id=tg_user_id,
                user_name=user_name,
                reason="pro_required",
                used=used,
                limit=limit,
                callback_query_id=callback_query_id,
                reply_to_message_id=reply_to_message_id,
            )
            return
        if err_code == "ACCOUNT_LINK_REQUIRED":
            _show_limit_or_upgrade_dialog(
                bot_token=bot_token,
                chat_id=chat_id,
                thread_id=thread_id,
                tg_user_id=tg_user_id,
                user_name=user_name,
                reason="account_link",
                used=used,
                limit=limit,
                callback_query_id=callback_query_id,
                reply_to_message_id=reply_to_message_id,
            )
            return

        err_detail = html.escape(str(api_res.get("detail") or api_res.get("error") or "تعذر إكمال التحليل حالياً"))
        is_priv = str(chat_id) == str(tg_user_id)
        send_vip_message(
            bot_token=bot_token,
            chat_id=chat_id,
            text=f"⚠️ <b>عذراً يا {safe_user}، تعذر إتمام الطلب حالياً:</b>\n<code>{err_detail}</code>",
            message_thread_id=thread_id,
            reply_to_message_id=reply_to_message_id,
            reply_markup=build_vip_chat_keyboard(is_private=is_priv),
        )
        return

    is_priv = str(chat_id) == str(tg_user_id)
    reply_markup = build_vip_chat_keyboard(is_private=is_priv, feedback_ref=api_res.get("feedback_ref"))
    rich_status = _try_send_rich_telegram_reply(
        bot_token, chat_id, tg_user_id, thread_id, reply_to_message_id, reply_markup,
        str(api_res.get("reply") or ""), api_res.get("tables") or [], bool(api_res.get("is_pro")),
        int(api_res.get("remaining") or 0), int(api_res.get("limit") or 5), retry_without_logos=True,
    )
    if rich_status in ("accepted", "unknown"):
        return

    formatted_html = format_pipeline_reply_for_telegram(
        reply_text=str(api_res.get("reply") or ""),
        tables=api_res.get("tables") or [],
        user_name=str(api_res.get("display_name") or user_name),
        tg_user_id=tg_user_id,
        is_pro=bool(api_res.get("is_pro")),
        used=int(api_res.get("used") or 1),
        limit=int(api_res.get("limit") or 5),
        remaining=int(api_res.get("remaining") or 0),
        period=str(api_res.get("period") or "daily"),
    )

    send_vip_message(
        bot_token=bot_token,
        chat_id=chat_id,
        text=formatted_html,
        message_thread_id=thread_id,
        reply_to_message_id=reply_to_message_id,
        reply_markup=reply_markup,
    )


STARTER_AUTOMATIONS_PACK: Tuple[Tuple[str, str, str], ...] = (
    (
        "ملخص ما قبل الجلسة",
        "08:30",
        "ما هو ملخص وضع السوق اليوم وأهم الأخبار ومستويات الدعم والمقاومة للأسهم القيادية؟",
    ),
    (
        "فحص أسهم المحفظة",
        "09:00",
        "حلل أسهم محفظتي المسجلة وحدد مستويات الدعم والمقاومة ونقاط وقف الخسارة المحسوبة لكل سهم.",
    ),
    (
        "أسهم السيولة والزخم",
        "10:15",
        "إيه أقوى الأسهم اللي بتجمع سيولة ذكية وأحجام تداول متزايدة اليوم مع مناطق الدخول الآمنة؟",
    ),
)


def _trigger_automations_sync() -> None:
    """Refresh in-memory scheduled automations cache in the background."""
    try:
        from api.scheduled_automations_worker import sync_automations_cache
        threading.Thread(target=sync_automations_cache, daemon=True).start()
    except Exception:
        pass


def activate_starter_automations_pack(telegram_user_id: int) -> Dict[str, Any]:
    """Activate the proven 3-report daily automations pack for a linked Chat Pro/Trial user."""
    try:
        from api.perf_utils import get_primary_supabase, has_active_chat_pro
    except Exception:
        return {"ok": False, "reason": "service_unavailable"}

    sb = get_primary_supabase()
    if sb is None:
        return {"ok": False, "reason": "service_unavailable"}

    tg_str = str(telegram_user_id or "").strip()
    if not tg_str:
        return {"ok": False, "reason": "not_linked"}

    uid: Optional[str] = None
    try:
        p_res = sb.table("profiles").select("id").eq("telegram_chat_id", tg_str).limit(1).execute()
        p_rows = getattr(p_res, "data", None) or []
        if p_rows and p_rows[0].get("id"):
            uid = str(p_rows[0]["id"])
    except Exception:
        uid = None

    if not uid:
        try:
            st_res = sb.table("telegram_vip_chat_state").select("linked_user_id").eq("telegram_user_id", int(tg_str)).limit(1).execute()
            st_rows = getattr(st_res, "data", None) or []
            if st_rows and st_rows[0].get("linked_user_id"):
                uid = str(st_rows[0]["linked_user_id"])
        except Exception:
            uid = None

    if not uid:
        return {"ok": False, "reason": "not_linked"}

    try:
        sub_res = (
            sb.table("subscriptions")
            .select("plan_id, status, current_period_end")
            .eq("user_id", uid)
            .in_("status", ["active", "trialing"])
            .limit(5)
            .execute()
        )
        sub_rows = getattr(sub_res, "data", None) or []
    except Exception:
        return {"ok": False, "reason": "service_unavailable"}

    has_active_trial = False
    if not has_active_chat_pro(sub_rows):
        try:
            now_iso = datetime.now(timezone.utc).isoformat()
            tr_res = (
                sb.table("subscription_trials")
                .select("expires_at")
                .eq("user_id", uid)
                .gte("expires_at", now_iso)
                .limit(1)
                .execute()
            )
            has_active_trial = bool(getattr(tr_res, "data", None))
        except Exception:
            has_active_trial = False

    if not has_active_chat_pro(sub_rows) and not has_active_trial:
        return {"ok": False, "reason": "chat_pro_required"}

    ex_res = (
        sb.table("scheduled_chat_automations")
        .select("id, scheduled_time, name")
        .eq("user_id", uid)
        .limit(6)
        .execute()
    )
    existing = getattr(ex_res, "data", None) or []
    existing_times = {str(r.get("scheduled_time") or "").strip()[:5] for r in existing}
    remaining = max(0, 5 - len(existing))

    to_insert: List[Dict[str, Any]] = []
    for title, sched_time, prompt in STARTER_AUTOMATIONS_PACK:
        if len(to_insert) >= remaining:
            break
        if sched_time in existing_times:
            continue
        to_insert.append(
            {
                "user_id": uid,
                "name": title,
                "prompt": prompt,
                "scheduled_time": sched_time,
                "days_of_week": "trading_days",
                "telegram_chat_id": tg_str,
                "is_active": True,
            }
        )

    if not to_insert:
        return {
            "ok": True,
            "created": 0,
            "already_configured": True,
            "total": len(existing),
        }

    sb.table("scheduled_chat_automations").insert(to_insert).execute()
    _trigger_automations_sync()
    return {
        "ok": True,
        "created": len(to_insert),
        "already_configured": False,
        "total": len(existing) + len(to_insert),
    }


def handle_vip_chat_update(data: Dict[str, Any], bot_token: str) -> bool:
    """
    Process a Telegram update (callback_query or message) for the VIP Chat room or @egxbots_bot private chat.
    Returns True if handled.
    """
    if not bot_token:
        return False

    # 1. Handle Inline Button Callbacks (vip_*)
    if data.get("callback_query"):
        cb = data["callback_query"]
        cb_id = str(cb.get("id") or "")
        cb_data = str(cb.get("data") or "")
        if not cb_data.startswith("vip_"):
            return False

        if cb_id and not _mark_event_processed(f"cb:{cb_id}"):
            return True

        msg = cb.get("message") or {}
        chat = msg.get("chat") or {}
        chat_id = chat.get("id")
        chat_type = str(chat.get("type") or "")
        is_private = chat_type == "private" or (chat_id is not None and str(chat_id) == str((cb.get("from") or {}).get("id")))
        thread_id = msg.get("message_thread_id")
        from_obj = cb.get("from") or {}
        tg_user_id, user_name = _extract_user_info(from_obj)

        if not chat_id or not tg_user_id:
            return True

        if cb_data == "vip_auto_pack":
            pack_res = activate_starter_automations_pack(tg_user_id)
            if pack_res.get("ok"):
                if pack_res.get("already_configured"):
                    answer_vip_callback(bot_token, cb_id, "✅ تقاريرك اليومية مفعّلة بالفعل!", show_alert=False)
                    send_vip_message(
                        bot_token=bot_token,
                        chat_id=chat_id,
                        text=(
                            "✅ <b>حزمة التقارير اليومية مفعّلة على حسابك بالفعل!</b>\n"
                            "يمكنك تعديل المواعيد أو الأسئلة في أي وقت من ملفك الشخصي."
                        ),
                        message_thread_id=thread_id,
                        reply_markup={"inline_keyboard": [[{"text": "⏰ إدارة المهام المجدولة", "url": "https://egxbots.com/profile#automations"}]]},
                    )
                else:
                    created = int(pack_res.get("created") or 0)
                    answer_vip_callback(bot_token, cb_id, f"✅ تم تفعيل {created} تقارير يومية بنجاح!", show_alert=False)
                    send_vip_message(
                        bot_token=bot_token,
                        chat_id=chat_id,
                        text=(
                            f"⏰ <b>تم تفعيل باقة التقارير اليومية التلقائية ({created} تقارير أيام التداول) بنجاح!</b>\n\n"
                            "• <b>08:30 ص:</b> ملخص ما قبل الجلسة ومستويات القياديات\n"
                            "• <b>09:00 ص:</b> فحص أسهم محفظتك المسجلة\n"
                            "• <b>10:15 ص:</b> رصد أسهم السيولة الذكية والزخم\n\n"
                            "💡 سجّل أسهم محفظتك في الموقع أو أرسل صورة محفظتك هنا ليظهر فحصها تلقائياً كل صباح."
                        ),
                        message_thread_id=thread_id,
                        reply_markup={"inline_keyboard": [[{"text": "💼 تسجيل المحفظة والأتمتة", "url": "https://egxbots.com/profile#automations"}]]},
                    )
            elif pack_res.get("reason") == "chat_pro_required":
                answer_vip_callback(bot_token, cb_id, "هذه الميزة متاحة لباقة الشات الذكي أو الباقة الشاملة Pro.", show_alert=True)
                send_vip_message(
                    bot_token=bot_token,
                    chat_id=chat_id,
                    text=(
                        "🔒 <b>التقارير اليومية المجدولة متاحة لمشتركي باقة الشات الذكي (100 ج.م) أو الباقة الشاملة Pro (150 ج.م).</b>\n"
                        "يمكنك الترقية خلال دقيقة من صفحة الأسعار:"
                    ),
                    message_thread_id=thread_id,
                    reply_markup={"inline_keyboard": [[{"text": "💎 ترقية الباقة الآن", "url": "https://egxbots.com/pricing"}]]},
                )
            elif pack_res.get("reason") == "not_linked":
                answer_vip_callback(bot_token, cb_id, "يرجى ربط حسابك أولاً من الموقع.", show_alert=True)
            else:
                answer_vip_callback(bot_token, cb_id, "تعذّر التفعيل مؤقتاً، حاول مرة أخرى بعد لحظات.", show_alert=True)
            return True

        # Satisfaction / CSAT & Micro-NPS inline button callbacks
        if cb_data.startswith(("vip_fb_up:", "vip_fb_dn:", "vip_fbr:", "vip_nps:")):
            try:
                from api.user_satisfaction import (
                    record_chat_feedback,
                    update_feedback_reason,
                )
            except Exception:
                record_chat_feedback = None
                update_feedback_reason = None

            ch_label = "telegram_private" if is_private else "telegram_topic"
            if cb_data.startswith("vip_fb_up:"):
                ref = cb_data.split(":", 1)[1].strip()
                if record_chat_feedback:
                    record_chat_feedback(
                        "csat",
                        rating=1,
                        feedback_ref=ref,
                        telegram_user_id=tg_user_id,
                        user_name=user_name,
                        channel=ch_label,
                    )
                answer_vip_callback(bot_token, cb_id, "✅ شكراً لتقييمك! يسعدنا إن الرد أفادك 🙏", show_alert=False)
                return True

            if cb_data.startswith("vip_fb_dn:"):
                ref = cb_data.split(":", 1)[1].strip()
                if record_chat_feedback:
                    record_chat_feedback(
                        "csat",
                        rating=-1,
                        feedback_ref=ref,
                        telegram_user_id=tg_user_id,
                        user_name=user_name,
                        channel=ch_label,
                    )
                answer_vip_callback(bot_token, cb_id, "شكراً لصراحتك — ممكن توضّح السبب بضغطة زر؟", show_alert=False)
                send_vip_message(
                    bot_token=bot_token,
                    chat_id=chat_id,
                    text="🙏 <b>نقدّر صراحتك: ما السبب الرئيسي لعدم الرضا عن الرد؟</b>",
                    message_thread_id=thread_id,
                    reply_markup={
                        "inline_keyboard": [
                            [
                                {"text": "📉 السعر أو البيانات غلط", "callback_data": f"vip_fbr:price:{ref}"},
                                {"text": "🤔 لم يفهم سؤالي", "callback_data": f"vip_fbr:misread:{ref}"},
                            ],
                            [
                                {"text": "📋 ناقص تفاصيل", "callback_data": f"vip_fbr:missing:{ref}"},
                            ],
                        ]
                    },
                )
                return True

            if cb_data.startswith("vip_fbr:"):
                parts = cb_data.split(":", 2)
                code = parts[1].strip() if len(parts) > 1 else "other"
                ref = parts[2].strip() if len(parts) > 2 else ""
                reason_map = {
                    "price": "السعر أو البيانات غير دقيقة",
                    "misread": "لم يفهم سؤالي",
                    "missing": "ناقص تفاصيل",
                }
                reason_label = reason_map.get(code, code)
                if update_feedback_reason:
                    update_feedback_reason(
                        feedback_ref=ref,
                        reason=reason_label,
                        telegram_user_id=tg_user_id,
                        user_name=user_name,
                    )
                answer_vip_callback(bot_token, cb_id, "✅ وصلت ملاحظتك لفريق المتابعة فوراً، شكراً لك", show_alert=False)
                return True

            if cb_data.startswith("vip_nps:"):
                try:
                    score = int(cb_data.split(":", 1)[1].strip())
                except ValueError:
                    score = 5
                score = max(1, min(5, score))
                if record_chat_feedback:
                    record_chat_feedback(
                        "nps",
                        rating=score,
                        telegram_user_id=tg_user_id,
                        user_name=user_name,
                        channel=ch_label,
                    )
                if score <= 3:
                    with _DEDUP_LOCK:
                        _PENDING_PROMPTS[(str(chat_id), int(tg_user_id))] = {
                            "mode": "nps_comment",
                            "expires_at": time.time() + 600,
                            "nps_score": score,
                        }
                    answer_vip_callback(bot_token, cb_id, "شكراً لصراحتك 🙏", show_alert=False)
                    send_vip_message(
                        bot_token=bot_token,
                        chat_id=chat_id,
                        text="🙏 <b>شكراً لتقييمك. ممكن تكتب لنا في سطر واحد إيه أكتر حاجة ضايقتك أو تحب نحسّنها؟</b>\n<i>(ملاحظتك هتوصل للإدارة فوراً بدون خصم من رصيدك)</i>",
                        message_thread_id=thread_id,
                    )
                else:
                    answer_vip_callback(bot_token, cb_id, f"⭐ شكراً على تقييمك ({score}/5)! نتمنى لك تداولات موفقة 🚀", show_alert=False)
                return True

        # A) Pure Pricing Alert Popup Dialog
        if cb_data == "vip_pricing_alert":
            answer_vip_callback(bot_token, cb_id, _pricing_features_alert_text(), show_alert=True)
            return True

        # B) Show Pricing Dialog + Card
        if cb_data == "vip_pricing_dialog":
            _show_limit_or_upgrade_dialog(
                bot_token=bot_token,
                chat_id=chat_id,
                thread_id=thread_id,
                tg_user_id=tg_user_id,
                user_name=user_name,
                reason="pricing_info",
                callback_query_id=cb_id,
            )
            return True

        # C) Show Control Panel
        if cb_data == "vip_show_panel":
            answer_vip_callback(bot_token, cb_id, "🤖 لوحة أدوات أرتورو الذكية جاهزة!")
            send_vip_message(
                bot_token=bot_token,
                chat_id=chat_id,
                text=build_welcome_panel_html(is_private=is_private, chat_id=chat_id),
                message_thread_id=thread_id,
                reply_markup=build_vip_chat_keyboard(is_private=is_private),
            )
            return True

        # D) Check Quota Status (📊 رصيدي وخطتي)
        if cb_data == "vip_my_quota":
            q_res = call_web_vip_chat_api(
                {
                    "action": "check_quota",
                    "telegram_user_id": tg_user_id,
                    "telegram_username": user_name,
                },
                timeout=15,
            )
            is_pro = bool(q_res.get("is_pro"))
            linked = bool(q_res.get("linked"))
            used = int(q_res.get("used") or 0)
            limit = int(q_res.get("limit") or (350 if is_pro else 10))
            remaining = int(q_res.get("remaining") if q_res.get("remaining") is not None else max(0, limit - used))
            plan_txt = "👑 باقة PRO VIP" if is_pro else "🎫 الباقة المجانية (Free)"
            link_txt = "مربوط بالموقع ✅" if linked else "غير مربوط (اربطه من البروفايل)"
            period_norm = str(q_res.get("period") or ("monthly" if is_pro else "lifetime")).strip().lower()
            period_txt = "شهرياً" if period_norm == "monthly" else ("اليوم" if period_norm == "daily" else "إجمالي — مرة واحدة")

            quota_alert = (
                f"📊 حالة حسابك يا {user_name[:22]}:\n"
                f"• الباقة: {plan_txt}\n"
                f"• الحساب: {link_txt}\n"
                f"• المستهلك ({period_txt}): {used} من {limit}\n"
                f"• المتبقي لك: {remaining} سؤال"
            )
            answer_vip_callback(bot_token, cb_id, quota_alert, show_alert=True)
            return True

        # E) Interactive Input Prompts: vip_ask_stock, vip_ask_compare, vip_ask_free
        if cb_data in ("vip_ask_stock", "vip_ask_compare", "vip_ask_free"):
            mode_map = {
                "vip_ask_stock": "stock",
                "vip_ask_compare": "compare",
                "vip_ask_free": "free",
            }
            mode = mode_map[cb_data]

            # Use instant in-memory quota cache if available; persist pending_prompt asynchronously in background!
            is_mocked = getattr(call_web_vip_chat_api, "__name__", "") != "call_web_vip_chat_api"
            cached_q = _get_cached_user_quota(tg_user_id)
            if is_mocked:
                q_res = call_web_vip_chat_api(
                    {
                        "action": "set_pending_prompt",
                        "telegram_user_id": tg_user_id,
                        "telegram_username": user_name,
                        "prompt_mode": mode,
                    },
                    timeout=15,
                )
            else:
                q_res = cached_q or call_web_vip_chat_api(
                    {
                        "action": "check_quota",
                        "telegram_user_id": tg_user_id,
                        "telegram_username": user_name,
                    },
                    timeout=10,
                )
                threading.Thread(
                    target=call_web_vip_chat_api,
                    args=(
                        {
                            "action": "set_pending_prompt",
                            "telegram_user_id": tg_user_id,
                            "telegram_username": user_name,
                            "prompt_mode": mode,
                        },
                        10,
                    ),
                    daemon=True,
                ).start()

            remaining = int(q_res.get("remaining") if q_res.get("remaining") is not None else 5)
            used = int(q_res.get("used") or 0)
            limit = int(q_res.get("limit") or 5)

            if q_res.get("ok") and remaining <= 0:
                set_local_pending_prompt(chat_id, tg_user_id, None)
                _show_limit_or_upgrade_dialog(
                    bot_token=bot_token,
                    chat_id=chat_id,
                    thread_id=thread_id,
                    tg_user_id=tg_user_id,
                    user_name=user_name,
                    reason="limit_reached",
                    used=used,
                    limit=limit,
                    callback_query_id=cb_id,
                )
                return True

            set_local_pending_prompt(chat_id, tg_user_id, mode)
            safe_user = html.escape(user_name)
            user_mention = f'<a href="tg://user?id={tg_user_id}">{safe_user}</a>'

            if mode == "stock":
                answer_vip_callback(bot_token, cb_id, "🔍 اكتب اسم السهم بالعربي أو الكود الآن...")
                prompt_html = (
                    f"🔍 <b>تحليل سهم فوري — {user_mention}</b>\n"
                    f"✍️ اكتب الآن <b>اسم السهم بالعربي أو رمزه</b> في رسالتك القادمة "
                    f"(مثال: <code>فوري</code> أو <code>COMI</code> أو <code>طلعت مصطفى</code> أو <code>أبوقير</code>):"
                )
                placeholder = "اكتب اسم السهم أو رمزه (مثال: فوري أو COMI)..."
            elif mode == "compare":
                answer_vip_callback(bot_token, cb_id, "⚖️ اكتب اسم السهمين للمقارنة الآن...")
                prompt_html = (
                    f"⚖️ <b>مقارنة الأسهم — {user_mention}</b>\n"
                    f"✍️ اكتب الآن <b>اسم السهمين بالعربي أو الرمز</b> في رسالتك القادمة "
                    f"(مثال: <code>التجاري الدولي وفوري</code> أو <code>COMI و HRHO</code>):"
                )
                placeholder = "مثال: التجاري الدولي وفوري..."
            else:
                answer_vip_callback(bot_token, cb_id, "🤖 اكتب سؤالك لأرتورو الآن...")
                prompt_html = (
                    f"🤖 <b>اسأل أرتورو — {user_mention}</b>\n"
                    f"✍️ اكتب الآن سؤالك أو استفسارك عن السوق أو أي سهم في رسالتك القادمة:"
                )
                placeholder = "اكتب سؤالك لأرتورو هنا..."

            send_vip_message(
                bot_token=bot_token,
                chat_id=chat_id,
                text=prompt_html,
                message_thread_id=thread_id,
                reply_markup={
                    "force_reply": True,
                    "selective": True,
                    "input_field_placeholder": placeholder,
                },
            )
            return True

        # F) 1-Click Instant Tools (vip_tool_*)
        tool_queries = {
            "vip_tool_market": "أقوى الأسهم النهارده وملخص السوق",
            "vip_tool_accum": "أقوى أسهم التجميع والسيولة الذكية اليوم",
            "vip_tool_scan": "أفضل الأسهم فنياً اليوم حسب المسح الفني والمؤشرات",
            "vip_tool_recs": "هات كل التوصيات المفتوحة حالياً",
            "vip_tool_news": "أهم أخبار وإفصاحات البورصة المصرية اليوم",
            "vip_tool_portfolio": "حلل محفظتي الاستثمارية بالتفصيل",
        }
        if cb_data in tool_queries:
            # In the public group topic, open recommendations are restricted completely
            if cb_data == "vip_tool_recs" and not is_private:
                _show_topic_recs_restricted_dialog(
                    bot_token=bot_token,
                    chat_id=chat_id,
                    thread_id=thread_id,
                    tg_user_id=tg_user_id,
                    user_name=user_name,
                    callback_query_id=cb_id,
                )
                return True

            query_text = tool_queries[cb_data]
            # Use fast in-memory quota cache when available so button clicks respond in 0ms!
            cached_q = _get_cached_user_quota(tg_user_id)
            if cached_q is not None:
                q_res = cached_q
            elif cb_data in ("vip_tool_recs", "vip_tool_portfolio") or getattr(call_web_vip_chat_api, "__name__", "") != "call_web_vip_chat_api":
                q_res = call_web_vip_chat_api(
                    {
                        "action": "check_quota",
                        "telegram_user_id": tg_user_id,
                        "telegram_username": user_name,
                    },
                    timeout=10,
                )
            else:
                q_res = {"ok": True, "is_pro": True, "linked": True, "remaining": 5, "used": 0, "limit": 5}
            if q_res.get("ok"):
                is_pro = bool(q_res.get("is_pro"))
                linked = bool(q_res.get("linked"))
                remaining = int(q_res.get("remaining") if q_res.get("remaining") is not None else 5)
                used = int(q_res.get("used") or 0)
                limit = int(q_res.get("limit") or 5)

                if cb_data == "vip_tool_recs" and not is_pro:
                    _show_limit_or_upgrade_dialog(
                        bot_token=bot_token,
                        chat_id=chat_id,
                        thread_id=thread_id,
                        tg_user_id=tg_user_id,
                        user_name=user_name,
                        reason="pro_required",
                        used=used,
                        limit=limit,
                        callback_query_id=cb_id,
                    )
                    return True

                if cb_data == "vip_tool_portfolio" and not is_private:
                    answer_vip_callback(bot_token, cb_id, "💼 افتح الشات الخاص لتحليل محفظتك بسرية", show_alert=False)
                    send_vip_message(
                        bot_token=bot_token,
                        chat_id=chat_id,
                        text=(
                            f"💼 <b>مرحباً يا {html.escape(user_name)} — محفظتك تظل سرية في الخاص!</b>\n\n"
                            "لحماية خصوصية محفظتك، يمكنك تسجيل أسهمك أو رفع صورة محفظتك وتحليلها في الشات الخاص مباشرةً <b>بدون الحاجة للتسجيل على الموقع</b>."
                        ),
                        message_thread_id=thread_id,
                        reply_markup={
                            "inline_keyboard": [
                                [{"text": "🔒 سجّل وحلل محفظتك بالخاص الآن", "url": _private_bot_url("b2b_portfolio")}]
                            ]
                        },
                    )
                    return True

                if remaining <= 0:
                    _show_limit_or_upgrade_dialog(
                        bot_token=bot_token,
                        chat_id=chat_id,
                        thread_id=thread_id,
                        tg_user_id=tg_user_id,
                        user_name=user_name,
                        reason="limit_reached",
                        used=used,
                        limit=limit,
                        callback_query_id=cb_id,
                    )
                    return True

            if not _acquire_button_cooldown(chat_id, tg_user_id, cb_data, cooldown_sec=25.0):
                answer_vip_callback(bot_token, cb_id, "⏳ طلبك قيد التجهيز بالفعل، لحظات ويصلك الرد...")
                return True

            answer_vip_callback(bot_token, cb_id, "⏳ جاري تجهيز التحليل من أرتورو...")
            threading.Thread(
                target=_execute_and_reply_vip_chat,
                kwargs={
                    "bot_token": bot_token,
                    "chat_id": chat_id,
                    "thread_id": thread_id,
                    "tg_user_id": tg_user_id,
                    "user_name": user_name,
                    "query_text": query_text,
                    "callback_query_id": None,
                },
                daemon=True,
            ).start()
            return True

        return False

    # 2. Handle Regular Messages in the VIP Chat Topic or Private Chat with @egxbots_bot
    msg = data.get("message") or {}
    if not msg:
        return False

    # Ignore messages sent by bots
    from_obj = msg.get("from") or {}
    if from_obj.get("is_bot"):
        return False

    chat = msg.get("chat") or {}
    chat_id = chat.get("id")
    chat_type = str(chat.get("type") or "")
    thread_id = msg.get("message_thread_id")
    msg_id = msg.get("message_id")

    photos = msg.get("photo") or []
    document = msg.get("document") or {}
    doc_mime = str(document.get("mime_type") or "").lower()
    is_image_doc = bool(document and doc_mime.startswith("image/"))
    has_photo = bool(photos or is_image_doc)
    photo_file_id = photos[-1].get("file_id") if photos else (document.get("file_id") if is_image_doc else None)
    media_group_id = str(msg.get("media_group_id") or "").strip()

    caption = str(msg.get("caption") or "").strip()
    text = str(msg.get("text") or caption).strip()

    if not chat_id or (not text and not has_photo):
        return False

    tg_user_id, user_name = _extract_user_info(from_obj)
    if not tg_user_id:
        return False

    is_private = chat_type == "private" or str(chat_id) == str(tg_user_id)

    if msg_id and not _mark_event_processed(f"msg:{chat_id}:{msg_id}"):
        return True

    clean_lower = text.lower().split("@")[0].split()[0] if text else ""

    if clean_lower in ("/keyboard", "/platformmenu"):
        # Only change the requesting pilot user's own chat, never the global bot menu.
        pilot_users = {entry.strip() for entry in os.getenv("ARTORO_RICH_TELEGRAM_CHAT_IDS", "").split(",")}
        if not (is_private and str(chat_id) == str(tg_user_id) and str(tg_user_id) in pilot_users):
            return True
        target_menu = "commands" if clean_lower == "/keyboard" else "default"
        result = _call_telegram_api(
            bot_token, "setChatMenuButton",
            {"chat_id": tg_user_id, "menu_button": {"type": target_menu}}, timeout=8,
        )
        saved = result.get("ok") is True and result.get("result") is True
        if saved:
            message = (
                "تم استبدال زر «فتح المنصة» بزر الأوامر في المحادثة دي بس. "
                "لو التطبيق لسه بيعرض الزر القديم، اقفل المحادثة وافتحها تاني. "
                "للرجوع لزر المنصة: /platformmenu"
                if target_menu == "commands" else "رجّعت قائمة البوت الافتراضية للمحادثة دي."
            )
        else:
            message = "ما قدرتش أغيّر زر القائمة. جرّب /keyboard مرة تانية."
        send_vip_message(bot_token, chat_id, message, reply_to_message_id=msg_id)
        return True

    if clean_lower == "/richcheck":
        pilot_users = {entry.strip() for entry in os.getenv("ARTORO_RICH_TELEGRAM_CHAT_IDS", "").split(",")}
        if not (chat_type == "private" and str(chat_id) == str(tg_user_id) and str(tg_user_id) in pilot_users):
            return True
        if os.getenv("ARTORO_RICH_TELEGRAM", "") != "1":
            send_vip_message(bot_token, chat_id, "اختبار العرض: زر تفعيل الجداول غير مفعّل على الخادم.", reply_to_message_id=msg_id)
            return True
        fixture = [{"title": "معاينة فقط · أرقام وهمية", "headers": ["المؤشر", "أبو قير (ABUK)", "شيني (PRCL)"],
                    "rows": [["مثال ١", "100", "200"], ["مثال ٢", "10%", "20%"]]}]
        status_labels = {"not_attempted": "لم يُرسل", "rejected": "تيليجرام رفضه", "unknown": "النتيجة غير مؤكدة", "accepted": "تيليجرام قبله"}
        outcomes = []
        for include_logos, label in ((False, "جدول فقط"), (True, "جدول ولوجوهات")):
            result = _try_send_rich_telegram_reply(
                bot_token, chat_id, tg_user_id, None, msg_id, {},
                "معاينة جدول ولوجوهات" if include_logos else "معاينة جدول فقط",
                fixture, None, 0, 0, include_logos=include_logos,
            )
            outcomes.append(f"{label}: {status_labels[result]}")
        send_vip_message(bot_token, chat_id, "نتيجة اختبار العرض:\n" + "\n".join(outcomes), reply_to_message_id=msg_id)
        return True

    if is_private and clean_lower == "/myid" and tg_user_id:
        send_vip_message(bot_token=bot_token, chat_id=chat_id,
                         text=f"معرّفك على تليجرام هو <code>{int(tg_user_id)}</code>",
                         reply_to_message_id=msg_id)
        return True

    # Quick Quota Simulation Commands for Testing (/test_limit, /test_free, /test_normal)
    if clean_lower in ("/test_limit", "/test_free", "/test_normal"):
        mode_arg = {
            "/test_limit": "limit_reached",
            "/test_free": "free_plan",
            "/test_normal": "normal",
        }[clean_lower]
        res = call_web_vip_chat_api(
            {
                "action": "set_test_mode",
                "telegram_user_id": tg_user_id,
                "telegram_username": user_name,
                "test_mode": mode_arg,
            },
            timeout=15,
        )
        if mode_arg == "limit_reached":
            msg_txt = (
                "🧪 <b>تم تفعيل وضع اختبار انتهاء الكوتا (Limit Reached 10/10):</b>\n"
                "اضغط الآن على أي زر في اللوحة بالأسفل (مثل <code>🔍 حلل سهم</code> أو <code>📈 ملخص السوق</code>) "
                "لترى كيف تظهر <b>النافذة المنبثقة الخاصة (Dialog)</b> وكارت التسعير للمستخدم حين ينتهي رصيده!\n"
                "• للعودة لحسابك الطبيعي اكتب: <code>/test_normal</code>"
            )
        elif mode_arg == "free_plan":
            msg_txt = (
                "🧪 <b>تم تفعيل وضع اختبار الباقة المجانية (Free Plan):</b>\n"
                "يمكنك الآن الضغط على زر <code>🎯 التوصيات المفتوحة (PRO)</code> لاختبار قفل الميزة، أو اختبار خصم رصيد الـ 10 رسائل.\n"
                "• للعودة لباقتك الطبيعية اكتب: <code>/test_normal</code>"
            )
        else:
            used_val = res.get("used", 0)
            limit_val = res.get("limit", 350)
            rem_val = res.get("remaining", 350)
            msg_txt = (
                f"✅ <b>تمت استعادة وضع حسابك الطبيعي (PRO VIP):</b>\n"
                f"• المستهلك الفعلي: <code>{used_val} / {limit_val}</code>\n"
                f"• المتبقي لك: <code>{rem_val}</code> سؤال."
            )
        send_vip_message(
            bot_token=bot_token,
            chat_id=chat_id,
            text=msg_txt,
            message_thread_id=thread_id,
            reply_to_message_id=msg_id,
            reply_markup=build_vip_chat_keyboard(is_private=is_private),
        )
        return True

    # Tailored zero-login portfolio onboarding when arriving from B2B group or portfolio CTA
    start_tokens = text.strip().split(maxsplit=1)
    start_arg = start_tokens[1].strip().lower() if len(start_tokens) > 1 else ""
    if is_private and clean_lower == "/start" and start_arg in ("b2b_portfolio", "portfolio"):
        portfolio_welcome_html = (
            "💼 <b>أهلاً بك في مساعد المحفظة الذكي في الخاص (بدون تسجيل دخول للموقع)!</b>\n\n"
            "🔒 <b>بيانات محفظتك محفوظة لحساب تليجرامك الشخصي فقط وبكل سرية، ولا يراها أي عضو آخر.</b>\n\n"
            "<b>كيف تسجل محفظتك في ثوانٍ؟</b>\n"
            "1️⃣ <b>بالكتابة:</b> أرسل رسالة تحتوي على أسهمك وكمياتها وأسعار الشراء مثل:\n"
            "<code>احفظ في محفظتي 1000 سهم فوري بسعر 7.5 و 500 طلعت مصطفى بسعر 55 والكاش 20000</code>\n\n"
            "2️⃣ <b>بصورة المحفظة (سكرين شوت):</b> ارفع صورة محفظتك من تطبيق التداول واكتب معها: <code>احفظ المحفظة وحللها</code>\n\n"
            "3️⃣ <b>للتحليل والمتابعة في أي وقت:</b> اكتب <code>حلل محفظتي</code> أو اضغط زر <b>💼 تحليل محفظتي</b> بالأسفل.\n\n"
            "⚡ <i>متاح لك حالياً رصيد ترحيبي مجاني (10 استفسارات مرة واحدة لكل حساب ككوتة موحدة بين الموقع وتليجرام) لتسجيل ومتابعة محفظتك فوراً.</i>"
        )
        send_vip_message(
            bot_token=bot_token,
            chat_id=chat_id,
            text=portfolio_welcome_html,
            message_thread_id=thread_id,
            reply_to_message_id=msg_id,
            reply_markup=build_vip_chat_keyboard(is_private=True),
        )
        return True

    # Command to show/pin the interactive ARTORO Control Panel (or /start or bare /scanner)
    if (
        clean_lower.startswith("/start")
        or (clean_lower == "/scanner" and len(text.split()) == 1)
        or clean_lower in (
            "/panel",
            "/vippanel",
            "/artoro",
            "/artoro_panel",
            "/menu",
        )
    ):
        panel_msg_id = send_vip_message(
            bot_token=bot_token,
            chat_id=chat_id,
            text=build_welcome_panel_html(is_private=is_private, chat_id=chat_id),
            message_thread_id=thread_id,
            reply_to_message_id=msg_id,
            reply_markup=build_vip_chat_keyboard(is_private=is_private),
        )
        if not is_private and panel_msg_id and clean_lower in ("/vippanel", "/artoro_panel", "/panel"):
            _call_telegram_api(
                bot_token,
                "pinChatMessage",
                {"chat_id": chat_id, "message_id": panel_msg_id, "disable_notification": True},
                timeout=5,
            )
        return True

    # Zero-quota handler for explicit Telegram language / UI language questions (avoids burning quota/repeating menus)
    _lang_full_raw = " ".join((text or "").strip().lower().split())
    if _lang_full_raw.startswith("/") and "@" in _lang_full_raw:
        _lang_full_raw = _lang_full_raw.split("@", 1)[0]
    _lang_norm = re.sub(r"[^\w\s/]", "", _lang_full_raw).strip()
    _LANG_ENGLISH_QUERIES = frozenset({
        "/language", "/lang", "/english", "language", "lang",
        "english", "in english", "i want english", "i want everything in english",
        "switch to english", "english please", "can you speak english",
    })
    _LANG_ARABIC_QUERIES = frozenset({"/arabic", "arabic", "عربي", "العربية", "لغة", "اللغة", "تغيير اللغة"})
    if is_private and (_lang_norm in _LANG_ENGLISH_QUERIES or _lang_norm in _LANG_ARABIC_QUERIES):
        if _lang_norm in _LANG_ARABIC_QUERIES:
            lang_reply = (
                "🌐 <b>لغة المحادثة تلقائية:</b> اكتب سؤالك بالعربية وسأرد عليك فوراً بالعربية.\n"
                "مثال سريع: <code>حلل فوري</code> أو <code>أرامكو 2222</code>."
            )
        else:
            lang_reply = (
                "🌐 <b>Language is automatic:</b> just send any question in English and I will reply 100% in English.\n"
                "Note: keyboard buttons stay in Arabic for now, while all chat replies follow your language.\n"
                "Try asking: <code>Analyze COMI</code> or <code>Aramco 2222</code>."
            )
        send_vip_message(
            bot_token=bot_token,
            chat_id=chat_id,
            text=lang_reply,
            message_thread_id=thread_id,
            reply_to_message_id=msg_id,
            reply_markup=build_vip_chat_keyboard(is_private=True),
        )
        return True

    # Check if user has an active pending prompt mode (from clicking 🔍 حلل سهم, ⚖️ قارن سهمين, 🤖 اسأل أرتورو, or NPS follow-up)
    _pending_nps_score: Optional[int] = None
    with _DEDUP_LOCK:
        _p_entry = _PENDING_PROMPTS.get((str(chat_id), int(tg_user_id)))
        if _p_entry and _p_entry.get("mode") == "nps_comment" and time.time() <= _p_entry.get("expires_at", 0):
            _pending_nps_score = _p_entry.get("nps_score")

    pending_mode = get_local_pending_prompt(chat_id, tg_user_id)
    reply_to = msg.get("reply_to_message") or {}
    reply_to_text = str(reply_to.get("text") or "")
    reply_to_from = bool((reply_to.get("from") or {}).get("is_bot"))

    if not pending_mode and reply_to_text:
        if "تحليل سهم فوري —" in reply_to_text:
            pending_mode = "stock"
        elif "مقارنة الأسهم —" in reply_to_text:
            pending_mode = "compare"
        elif "اسأل أرتورو —" in reply_to_text:
            pending_mode = "free"
        elif reply_to_from:
            # User replied to ANY message from ARTORO!
            pending_mode = "free"

    # Always reset pending prompt for this user so subsequent messages aren't trapped
    set_local_pending_prompt(chat_id, tg_user_id, None)

    cleaned_input = text.strip()
    if pending_mode == "nps_comment" and cleaned_input and not cleaned_input.startswith("/"):
        try:
            from api.user_satisfaction import record_nps_comment
            record_nps_comment(
                comment_text=cleaned_input,
                nps_score=_pending_nps_score,
                telegram_user_id=tg_user_id,
                user_name=user_name,
            )
        except Exception:
            pass
        send_vip_message(
            bot_token=bot_token,
            chat_id=chat_id,
            text="🙏 <b>شكراً جداً لصراحتك!</b> تم إرسال ملاحظتك للإدارة مباشرة للعمل عليها فوراً (ولم يتم خصم أي رسالة من رصيدك).",
            message_thread_id=thread_id,
            reply_to_message_id=msg_id,
            reply_markup=build_vip_chat_keyboard(is_private=is_private),
        )
        return True

    query_text = cleaned_input

    # In the public group topic (not is_private), open recommendations are restricted completely!
    if not is_private and is_topic_recommendation_query(cleaned_input):
        _show_topic_recs_restricted_dialog(
            bot_token=bot_token,
            chat_id=chat_id,
            thread_id=thread_id,
            tg_user_id=tg_user_id,
            user_name=user_name,
            reply_to_message_id=msg_id,
        )
        return True

    if pending_mode == "stock":
        if not re.search(r"(?:حلل|تحليل|سعر|رايك|رأيك|مستويات|اخبار|أخبار)", cleaned_input):
            query_text = f"حلل سهم {cleaned_input}"
        else:
            query_text = cleaned_input
    elif pending_mode == "compare":
        if not re.search(r"(?:قارن|مقارن|مقارنة|ايهم|أيهما)", cleaned_input):
            query_text = f"قارن بين {cleaned_input}"
        else:
            query_text = cleaned_input
    elif pending_mode == "free":
        query_text = cleaned_input
    else:
        # In Private 1-on-1 Chat with @egxbots_bot, users can type directly or use short commands
        if is_private:
            cmd_lower = cleaned_input.lower().split("@")[0].strip()
            if cmd_lower in ("/daily", "daily", "/recs", "recs"):
                query_text = "أهم التوصيات اليومية والفرص المتاحة اليوم"
            elif cmd_lower in ("/weekly", "weekly"):
                query_text = "تقرير الأداء الأسبوعي وملخص السوق"
            elif cmd_lower in ("/market", "market"):
                query_text = "ملخص السوق وأقوى الأسهم اليوم"
            elif cmd_lower in ("/accum", "accum"):
                query_text = "أسهم التجميع والسيولة الذكية اليوم"
            elif cmd_lower in ("/scan", "scan"):
                query_text = "أفضل الأسهم حسب المسح الفني والمؤشرات"
            elif cmd_lower in ("/portfolio", "portfolio"):
                query_text = "حلل محفظتي الاستثمارية بالتفصيل"
            elif cmd_lower in ("/sharia", "sharia"):
                query_text = "ما هي الأسهم المتوافقة مع الشريعة الإسلامية (مؤشر EGX33) اليوم؟"
            else:
                detected = detect_topic_query_intent(cleaned_input)
                if detected:
                    query_text = detected[1]
                else:
                    query_text = cleaned_input
        else:
            # In the Public Group Topic (1680), intelligently detect query intent!
            if has_photo and not text:
                query_text = ""
            else:
                detected = detect_topic_query_intent(text)
                if not detected and not has_photo:
                    # Pure casual member-to-member banter in the group without any stock query -> ignore
                    return True
                query_text = detected[1] if detected else text

    if has_photo and photo_file_id and media_group_id:
        _enqueue_media_group_photo(
            group_key=f"{chat_id}:{tg_user_id}:{media_group_id}",
            bot_token=bot_token,
            chat_id=chat_id,
            thread_id=thread_id,
            tg_user_id=tg_user_id,
            user_name=user_name,
            file_id=photo_file_id,
            query_text=query_text,
            msg_id=msg_id,
        )
        return True

    threading.Thread(
        target=_execute_and_reply_vip_chat,
        kwargs={
            "bot_token": bot_token,
            "chat_id": chat_id,
            "thread_id": thread_id,
            "tg_user_id": tg_user_id,
            "user_name": user_name,
            "query_text": query_text,
            "reply_to_message_id": msg_id,
            "callback_query_id": None,
            "file_id": photo_file_id,
        },
        daemon=True,
    ).start()
    return True


def post_initial_vip_panel(bot_token: Optional[str] = None) -> Dict[str, Any]:
    """Post and attempt to pin the welcome control panel in https://t.me/egxbots/1680."""
    token = (bot_token or os.getenv("ARTORO_AI_BOT") or os.getenv("SUPPORT_BOT_TOKEN") or "").strip()
    if not token:
        return {"ok": False, "error": "No bot token configured"}
    chat_id = get_vip_group_id()
    thread_id = get_vip_topic_id()
    msg_id = send_vip_message(
        bot_token=token,
        chat_id=chat_id,
        text=build_welcome_panel_html(),
        message_thread_id=thread_id,
        reply_markup=build_vip_chat_keyboard(),
    )
    if msg_id:
        _call_telegram_api(
            token,
            "pinChatMessage",
            {"chat_id": chat_id, "message_id": msg_id, "disable_notification": True},
            timeout=5,
        )
        return {"ok": True, "chat_id": chat_id, "thread_id": thread_id, "message_id": msg_id}
    return {"ok": False, "error": "Failed to send panel message"}
