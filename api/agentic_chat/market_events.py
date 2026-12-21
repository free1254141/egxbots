"""Dated EGX market events the assistant must know (short selling, CBE rates, sell-off).

Why this module exists
----------------------
Between 29 Nov and 11 Dec 2026 the Egyptian market changed in ways that are not in
any price table:

* FRA decision 155/2026 activated securities lending / short selling, launching
  **Thursday 17 December 2026** with 10 licensed brokers.
* The CBE Monetary Policy Committee meets the **same day (17 Dec 2026)** after
  raising rates 100 bps on 29 October (20% deposit / 21% lending / 20.5% main).
* EGX30 fell from 51,325.3 (7 Dec) to 50,725.2 (10 Dec) — about −1.2% in three
  sessions — after a ~10% fuel-price increase and a 25 bps Fed hike.

The model must explain these events without inventing numbers, without calling
short selling "live" before 17 Dec, and without presenting market expectations as
decisions. This module is the single dated source for that context; keep it
updated and delete stale entries instead of letting them rot.

Everything here is deliberately small (~1 KB of prompt text) to protect latency.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence
from zoneinfo import ZoneInfo

__all__ = [
    "MarketEvent",
    "EGX_EVENTS",
    "build_market_events_context",
    "days_until",
]

CAIRO = ZoneInfo("Africa/Cairo")


@dataclass(frozen=True)
class MarketEvent:
    event_id: str
    date: str  # ISO date in Cairo time
    title_ar: str
    status_before_ar: str
    status_on_ar: str
    facts_ar: Sequence[str]

    @property
    def event_date(self) -> dt.date:
        return dt.date.fromisoformat(self.date)


EGX_EVENTS: List[MarketEvent] = [
    MarketEvent(
        event_id="egx_short_selling_launch",
        date="2026-12-17",
        title_ar="إطلاق الشورت سيلينج (اقتراض الأوراق المالية بغرض البيع)",
        status_before_ar="لم تبدأ بعد",
        status_on_ar="مفعلة رسمياً",
        facts_ar=(
            "قرار الهيئة العامة للرقابة المالية رقم 155 لسنة 2026، والإطلاق الرسمي الخميس 17 ديسمبر 2026.",
            "10 شركات سمسرة مرخّصة فقط (منها هيرميس، بلتون، الأهلي فاروس، نعيم، تايكون)؛ لا يجوز الاقتراض خارجها.",
            "سقف 40% من أسهم الشركة حرة التداول، وبحد أقصى 2% لكل عميل وأشخاصه المرتبطة.",
            "هامش ضمان نقدي لا يقل عن 50% من القيمة السوقية للأوراق المقترضة قبل التنفيذ.",
            "شرط سعري: سعر بيع الورقة المقترضة أعلى من آخر سعر تداول، أو مساوٍ له بشرط أن يكون آخر تغيير بالزيادة.",
            "نداء هامش عند انخفاض الضمان إلى 140%، وإغلاق إجباري عند 130%، مع إمكانية الرد في نفس الجلسة (بحد أدنى عمولة إقراض يومي عمل).",
        ),
    ),
    MarketEvent(
        event_id="cbe_mpc_2026_12_17",
        date="2026-12-17",
        title_ar="اجتماع لجنة السياسة النقدية بالبنك المركزي المصري",
        status_before_ar="لم ينعقد بعد",
        status_on_ar="ينعقد اليوم",
        facts_ar=(
            "آخر قرار: 29 أكتوبر 2026 برفع 100 نقطة أساس إلى 20% إيداع و21% إقراض و20.5% للعملية الرئيسية.",
            "توقعات السوق منقسمة بين التثبيت ورفع 50–100 نقطة أساس — وهي توقعات وليست قراراً.",
            "خلفية ضاغطة: رفع أسعار الوقود نحو 10% ورفع الفيدرالي الأمريكي 25 نقطة أساس إلى 4.00–4.25%.",
        ),
    ),
]

# This fixed index snapshot is historical. Do not inject it into current prompts after its brief validity window.
_EGX_MACRO_INDEX_DATE = dt.date(2026, 12, 10)
_EGX_MACRO_TTL_DAYS = 3
_EGX_MACRO_CONTEXT = (
    "سياق EGX المؤرخ (حتى 11 ديسمبر 2026): EGX30 أغلق 50,725.2 في 10 ديسمبر مقابل 51,325.3 في 7 ديسمبر "
    "(−1.17% في ثلاث جلسات). لا تنسب الحركة لسبب غير موجود في البيانات، واذكر الفترة الزمنية بدقة."
)


def _as_cairo_date(now: Optional[dt.datetime]) -> dt.date:
    if now is None:
        return dt.datetime.now(CAIRO).date()
    if now.tzinfo is None:
        return now.date()
    return now.astimezone(CAIRO).date()


def days_until(event_date: str, now: Optional[dt.datetime] = None) -> int:
    """Signed day difference from Cairo 'today' to the event date."""
    return (dt.date.fromisoformat(event_date) - _as_cairo_date(now)).days


def _status_line(event: MarketEvent, delta_days: int) -> str:
    if delta_days > 0:
        if delta_days == 1:
            when = "غداً"
        elif delta_days == 2:
            when = "بعد يومين"
        else:
            when = f"بعد {delta_days} أيام"
        return f"{event.title_ar} — {event.status_before_ar} ({when}، {event.date})."
    if delta_days == 0:
        return f"{event.title_ar} — {event.status_on_ar} ({event.date})."
    return f"{event.title_ar} — بدأت/انعقدت في {event.date} (مرجع تاريخي)."


def build_market_events_context(
    now: Optional[dt.datetime] = None,
    market: str = "EGX",
    *,
    include_facts: bool = True,
    max_facts_per_event: int = 6,
    include_historical_index_snapshot: bool = True,
) -> str:
    """Return a compact Arabic prompt block for EGX events, or ``""`` for other markets.

    Only events within a 10-day window are described in detail so the block stays
    small and never claims that a future launch already happened.
    """
    if str(market or "").strip().upper() != "EGX":
        return ""

    lines: List[str] = ["🗓️ مستجدات سوق مؤرخة (لا تخترع أرقاماً خارجها):"]
    for event in EGX_EVENTS:
        delta = days_until(event.date, now)
        if delta > 10 or delta < -3:
            continue
        lines.append("- " + _status_line(event, delta))
        if not include_facts:
            continue
        for fact in list(event.facts_ar)[:max_facts_per_event]:
            lines.append(f"  • {fact}")

    index_age = (_as_cairo_date(now) - _EGX_MACRO_INDEX_DATE).days
    if include_historical_index_snapshot and 0 <= index_age <= _EGX_MACRO_TTL_DAYS:
        lines.append("- " + _EGX_MACRO_CONTEXT)
    lines.append(
        "قواعد الإلزام: لا تقل إن الشورت سيلينج متاح قبل 17 ديسمبر 2026؛ ولا تقدّم توقعات الفائدة كقرار؛ "
        "ولا تنسب حركة السوق لسبب غير مذكور هنا أو في الأدوات."
    )
    return "\n".join(lines)


def event_by_id(event_id: str) -> Optional[Dict[str, object]]:
    """Test helper: return an event as a plain dict."""
    for event in EGX_EVENTS:
        if event.event_id == event_id:
            return {
                "event_id": event.event_id,
                "date": event.date,
                "title_ar": event.title_ar,
                "facts_ar": list(event.facts_ar),
            }
    return None
