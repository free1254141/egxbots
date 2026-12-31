"""
Daily EGX Disclosures Automation Job (grounded official-filings pipeline only).

The legacy Google-News RSS sync was removed. Each Cairo day this job runs the
grounded pipeline:
  - live   (default): discover official EGX filings, read the official PDF,
                      analyze it, and publish only verified rows through the
                      service-role revision RPC.
  - shadow          : read/analyze without publishing (used for previews/tests).
"""
import os
import sys
import io
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from dotenv import load_dotenv
from supabase import create_client

if sys.stdout.encoding.lower() != 'utf-8':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except AttributeError:
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

# Ensure root dir in path
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

load_dotenv(os.path.join(ROOT_DIR, '.env'))

from scripts.disclosures.sync_egx_disclosures import GULF_EXCLUDE_KEYWORDS as EXCLUDE_KEYWORDS

SUPABASE_URL = os.environ.get('SUPABASE_URL')
SUPABASE_KEY = os.environ.get('SUPABASE_SERVICE_ROLE_KEY')

EXTRA_NON_EGX_KEYWORDS = [
    'السعودي', 'تداول', 'أرامكو', 'الراجحي', 'دبي', 'أبوظبي', 'أبو ظبي', 'الكويت', 'قطر', 'البحرين',
    'مسقط', 'عمان', 'وول ستريت', 'ناسداك', 'الفيدرالي', 'النفط', 'الذهب', 'بيتكوين', 'عملات',
    'الروبية', 'الريال', 'الدرهم', 'الدينار', 'أوروبا', 'آسيا', 'الصين', 'اليابان', 'الأمريكي',
    'الأمريكية', 'البريطاني', 'تركيا', 'الهند', 'عطاء التعليمية', 'الخليج للكيماويات',
    'بوبيان للبتروكيماويات', 'إنفيديا', 'انفيديا', 'آبل', 'مايكروسوفت', 'تسلا', 'أمازون',
    'ميتا', 'جوجل', 'ألفابت', 'سهم صادرات', 'أعيان للإجارة', 'كهرباء ومياه دبي', 'تبريد',
    'بيتك', 'إعمار', 'أدنوك', 'سالك', 'الدار العقارية', 'طيران الجزيرة', 'زين الكويت',
    'بورصة الكويت', 'سوق دبي', 'سوق أبوظبي'
]


def extract_shares_from_title(title: str):
    if not title:
        return None
    m = re.search(r'(\d+(?:[.,]\d+)?)\s*(مليون|ألف|الف)\s*سهم', title)
    if m:
        num = float(m.group(1).replace(',', '.'))
        mult = 1_000_000 if m.group(2) == 'مليون' else 1_000
        return int(round(num * mult))
    m2 = re.search(r'بعدد\s*(\d[\d,]*)\s*سهم', title)
    if m2:
        return int(m2.group(1).replace(',', ''))
    return None


def clean_rss_title(title: str) -> str:
    """Strip trailing publisher attribution from RSS disclosure headlines (legacy helper)."""
    if not title:
        return ""
    cleaned = re.sub(
        r"\s*[-–|]\s*(?:معلومات مباشر|Mubasher|اليوم السابع|جريدة المال|جريدة حابي|أموال الغد|اقتصاد الشرق|بوابة الأهرام|المصري اليوم|investing\.com).*$",
        "",
        title,
        flags=re.IGNORECASE,
    )
    return cleaned.strip()


def classify_disclosure_headline(clean_t: str):
    """Legacy headline classifier kept for backward-compatible imports only.

    The daily job no longer calls this function; grounded extraction never infers
    direction or quantities from headlines.
    """
    shares_cnt = extract_shares_from_title(clean_t)
    t_str = clean_t or ""

    if any(
        k in t_str
        for k in (
            "تعاملات الداخليين",
            "يرفع حصته",
            "يخفض حصته",
            "رفع حصته",
            "خفض حصته",
            "يبيع حصة",
            "يشتري حصة",
            "مساهم يبيع",
            "مساهم يشتري",
        )
    ):
        d_type = "insider_trading"
    elif any(k in t_str for k in ("هيكل المساهمين", "كبار الملاك", "كبار المساهمين")):
        d_type = "major_shareholders"
    elif "مجلس إدارة" in t_str:
        d_type = "board_resolution"
    else:
        d_type = "material_event"

    is_stake_trade = (
        d_type in ("insider_trading", "major_shareholders")
        or (
            shares_cnt is not None
            and shares_cnt > 0
            and any(k in t_str for k in ("خفض حصته", "رفع حصته", "شراء داخلي", "بيع داخلي"))
        )
    )
    action_type = "general"
    if is_stake_trade:
        if any(
            k in t_str
            for k in (
                "خفض حصته",
                "يخفض حصته",
                "يبيع حصة",
                "مساهم يبيع",
                "بيع",
                "تقليص",
                "تخارج",
                "خروج من قائمة كبار الملاك",
            )
        ):
            action_type = "sell"
        elif any(
            k in t_str
            for k in (
                "رفع حصته",
                "يرفع حصته",
                "يشتري حصة",
                "مساهم يشتري",
                "شراء",
                "زيادة حصة",
                "تجميع",
            )
        ):
            action_type = "buy"
    return d_type, action_type, shares_cnt


def _stored_context_client(timeout=7):
    if not SUPABASE_URL or not SUPABASE_KEY:
        raise RuntimeError("No Supabase credentials for stored disclosure context")
    from supabase import ClientOptions
    return create_client(SUPABASE_URL, SUPABASE_KEY, options=ClientOptions(
        postgrest_client_timeout=timeout, auto_refresh_token=False, persist_session=False,
    ))


def run_daily_sync():
    mode = os.getenv("EGX_GROUNDED_DISCLOSURES_MODE", "live").strip().lower()
    from scripts.disclosures.grounded_sources import run_shadow, run_grounded_live
    if mode == "shadow":
        db = None
        if os.getenv("EGX_GROUNDED_DISCLOSURE_CONTEXT", "local") == "stored":
            db = _stored_context_client(timeout=7)
        return run_shadow(db)
    if mode == "live":
        if not SUPABASE_URL or not SUPABASE_KEY:
            return {"status": "error", "message": "Missing Supabase credentials", "added": 0, "published": 0}
        db = _stored_context_client(timeout=25)
        return run_grounded_live(db)
    raise ValueError("Unsupported EGX_GROUNDED_DISCLOSURES_MODE; use live or shadow (legacy RSS sync removed)")


def disclosure_step_result(result, *, utc_now=None):
    """Translate sync outcomes into truthful daily-job status and compact metrics."""
    if not isinstance(result, dict):
        return False, "Invalid disclosure sync result", 0, {}
    status = str(result.get("status") or "unknown")
    keys = ("discovered", "reviewed", "verified", "published", "deferred", "source_unavailable",
            "publish_failed", "already_published", "needs_review", "discovered_without_attachment")
    counts = {k: result[k] for k in keys if type(result.get(k)) is int and result[k] >= 0}
    added = result.get("added", 0)
    added = added if type(added) is int and added >= 0 else 0
    detail = f"{status}; added={added}; " + "; ".join(f"{k}={v}" for k, v in counts.items())
    evidence = {"sync_status": status, **counts}
    for key in ("queue_states", "outcome_reasons", "source_failures", "feed_error", "paid_claim_released", "claim_reason", "diagnostic_codes",
                "feed_checked_at", "feed_cairo_day", "latest_discovered_date", "today_discovered",
                "selected_latest_date", "selected_today_count", "processed_published_latest_date", "processed_published_today_count",
                "live_source_passes_today"):
        if key in result:
            evidence[key] = result[key]
    usage = result.get("usage")
    if isinstance(usage, dict):
        # Only aggregate, bounded numeric counters from the run; not prompts or replies.
        evidence["usage"] = {
            key: usage[key] for key in ("calls", "prompt_tokens", "prompt_cache_hit_tokens",
                                       "prompt_cache_miss_tokens", "completion_tokens",
                                       "unmetered_calls", "reserved_tokens")
            if type(usage.get(key)) is int and 0 <= usage[key] <= 100_000_000
        }
    day_usage = result.get("daily_usage")
    if isinstance(day_usage, dict):
        evidence["daily_usage"] = {
            key: day_usage[key] for key in ("calls", "prompt_tokens", "prompt_cache_hit_tokens",
                "prompt_cache_miss_tokens", "completion_tokens", "reserved_tokens", "unmetered_calls", "max_calls", "max_tokens")
            if type(day_usage.get(key)) is int and 0 <= day_usage[key] <= 100_000_000
        }
    queue = result.get("queue_states")
    unresolved = isinstance(queue, dict) and any(
        type(queue.get(k)) is int and queue[k] > 0
        for k in ("queued", "reserved", "source_unavailable", "publish_retry", "needs_review", "multiple_attachments")
    )
    unresolved = unresolved or counts.get("discovered_without_attachment", 0) > 0
    evidence["queue_incomplete"] = bool(unresolved)
    if status == "shadow":
        return True, "Skipped: " + detail, added, evidence
    if status in {"live_daily_run_already_claimed", "live_no_new_documents"}:
        checked = False
        try:
            stamp = datetime.fromisoformat(result["feed_checked_at"])
            now = utc_now or datetime.now(timezone.utc)
            cairo = ZoneInfo("Africa/Cairo")
            checked = (stamp.tzinfo is not None and now.tzinfo is not None and stamp <= now
                       and stamp.astimezone(cairo).date().isoformat() == result.get("feed_cairo_day")
                       == now.astimezone(cairo).date().isoformat())
        except (KeyError, TypeError, ValueError, OverflowError):
            pass
        known_states = {"queued", "reserved", "source_unavailable", "publish_retry",
                        "needs_review", "multiple_attachments", "no_attachment", "verified", "published"}
        valid_queue = isinstance(queue, dict) and all(
            key in known_states and type(value) is int and value >= 0 for key, value in queue.items())
        return checked and valid_queue and not unresolved, "Skipped: " + detail, added, evidence
    if status != "live":
        return False, detail, added, evidence
    # A completed invocation is not necessarily a successful ingestion.
    incomplete = any(counts.get(k, 0) for k in ("needs_review", "source_unavailable", "publish_failed", "deferred"))
    complete = counts.get("reviewed", 0) == added + counts.get("already_published", 0)
    return not incomplete and not unresolved and complete and counts.get("reviewed", 0) > 0, detail, added, evidence


def run_incremental_sync():
    """Alias for daily bot run pipeline compatibility."""
    return run_daily_sync()


if __name__ == '__main__':
    run_daily_sync()
