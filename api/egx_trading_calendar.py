"""Confirmed EGX closures; never infer exchange holidays from civil holidays.

Additional announced dates can be configured with EGX_HOLIDAY_DATES (CSV,
YYYY-MM-DD). Keep this local: scheduling must not fetch a calendar per tick.
"""
import os
from datetime import date, datetime, time, timedelta

# EGX announcement dated 2026-10-05: trading resumes Sunday, October 11.
# https://www.sigma-cap.com/main/news_page_exact?newsId=46118692&newsType=EGX
CONFIRMED_CLOSURES = {date(2026, 10, 8)}

EGX_SESSION_OPEN = time(10, 0)
# Official close is 14:30; keep a 5-minute settlement buffer for "next session" decisions.
EGX_SESSION_CLOSE = time(14, 35)


def is_egx_session(day):
    if hasattr(day, 'date'):
        day = day.date()
    closures = set(CONFIRMED_CLOSURES)
    for value in os.getenv('EGX_HOLIDAY_DATES', '').split(','):
        if value.strip():
            # Invalid configuration fails closed rather than silently trading.
            closures.add(date.fromisoformat(value.strip()))
    return day.weekday() not in {4, 5} and day not in closures


def next_egx_session(now: datetime) -> date:
    """Return the current session date if still trading, otherwise the next EGX session.

    This is deterministic and must be used instead of letting the LLM infer that a
    closed session always means "next Sunday". Examples (Cairo time):
      - Wednesday 09:00 -> Wednesday (opens today)
      - Wednesday 15:00 -> Thursday
      - Thursday 15:00  -> Sunday
      - Friday/Saturday -> Sunday
    """
    today = now.date()
    if is_egx_session(today) and now.time() < EGX_SESSION_CLOSE:
        return today
    candidate = today + timedelta(days=1)
    for _ in range(14):
        if is_egx_session(candidate):
            return candidate
        candidate += timedelta(days=1)
    return candidate

