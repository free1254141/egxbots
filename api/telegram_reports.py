"""Persist Telegram report texts as website reports.

The daily outlook, weekly performance report and buy-hold notice are sent to
Telegram; the same text is stored in ``daily_social_reports`` so the website
serves it at ``/reports/{date}/{kind}`` and app notifications deep-link to
that page instead of a generic tool page.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)

TELEGRAM_REPORT_KINDS = ("outlook", "weekly", "no_buy")
_TITLES = {
    "outlook": "نظرة السوق اليومية",
    "weekly": "التقرير الأسبوعي للأداء",
    "no_buy": "امتناع فني عن توصيات شراء جديدة",
}


def save_telegram_report(db: Any, kind: str, session_date: str, content: str) -> bool:
    """Upsert one Telegram report text; never raise into the daily job."""
    if kind not in TELEGRAM_REPORT_KINDS:
        return False
    text = str(content or "").strip()
    if not text or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(session_date or "")):
        return False
    try:
        db.table("daily_social_reports").upsert({
            "session_date": session_date,
            "kind": kind,
            "job_run_id": None,
            "symbol": None,
            "status": "ready",
            "question": f"{_TITLES[kind]} — {session_date}",
            "content": text,
            "evidence": [],
            "validation": {"ok": True, "source": "telegram"},
            "error": None,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }, on_conflict="session_date,kind").execute()
    except Exception as exc:
        logger.warning("[TG_REPORT] save %s failed (%s)", kind, type(exc).__name__)
        return False
    try:
        from api.cache_invalidation import invalidate_cache_tags
        invalidate_cache_tags(["daily-public-reports"], force=True)
    except Exception as exc:
        logger.warning("[TG_REPORT] cache invalidation failed (%s)", type(exc).__name__)
    return True
