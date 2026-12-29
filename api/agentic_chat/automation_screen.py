"""Read-only structured market screens for scheduled ARTORO reports."""
from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
import re
from typing import Any

from api.agentic_chat.session_screen import bounded_count, positive, screen_market_stocks, strict_date


SCREEN_TOOL = {
    "type": "function",
    "function": {
        "name": "screen_scheduled_market",
        "description": (
            "For an entire market list filtered by a simple moving average over a specified number "
            "of completed trading sessions. Can AND that filter with lower/higher than the platform's "
            "fundamental fair-value estimate. Only call if this one screen covers the ENTIRE request "
            "(no personal holdings, index, extra filters, live/historical dates, unrelated tasks or requested sort). "
            "Do not assume the period or replace SMA with EMA. A separate renderer reports the calculated result."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "sessions": {"type": "integer", "minimum": 2, "maximum": 250},
                "direction": {"type": "string", "enum": ["below", "above"]},
                "fair_value": {"type": "string", "enum": ["none", "below", "above"],
                               "description": "Compare price against fair value only if explicitly requested."},
                "complete_request": {"type": "boolean", "enum": [True]},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100,
                          "description": "Optional explicit requested display count; never limits computation."},
            },
            "required": ["sessions", "direction", "fair_value", "complete_request"],
            "additionalProperties": False,
        },
    },
}

SCREEN_INSTRUCTIONS = (
    "\n20-أ. لا تحكم على السوق كله من عينة السوق المرفقة، ولا تستبدل متوسط SMA بمتوسط EMA، "
    "ولا تطبع قائمة مطابقة لشروط كمية بلا نتائج أداة حاسبة تغطيها. لمسح السوق كله بحسب متوسط بسيط "
    "محدد بعدد جلسات، ومع شرط القيمة العادلة إن طلب، استخدم الأداة screen_scheduled_market إلزامياً "
    "عندما تغطي الطلب كله، ولا تكتب جواباً موازياً لها. لا تستدعها لتغطية جزء فقط أو لتخمين فترة "
    "غير مذكورة. لأي شرط أو جزء غير مدعوم، اذكر ما تعذر بدقة وضع حالة عدم اكتمال؛ "
    "لا تقل إنه لا توجد نتائج لم تتحقق منها، ولا تستبدل المطلوب بأسهم صاعدة."
)
_VALUATION_AGE_DAYS = 90
_UNAVAILABLE = "⚠️ تعذر إكمال المسح المجدول بالبيانات الموثقة. لم نرسل أسماءً أو تقديرات غير متحققة."


# Evidence validation for a generated assertion, not detection of user intent.
# A claimed relation to a literal numerical SMA requires the typed tool.
_SMA_WINDOW = r"(?:\bSMA[\s_-]*[0-9٠-٩۰-۹]{1,3}\b|(?:المتوسط|متوسط)\s+(?:البسيط\s+)?(?:آخر\s+)?[0-9٠-٩۰-۹]{1,3}\s*(?:جلس|يوم))"
_SMA_COMPARISON = re.compile(
    rf"(?:\b(?:under|below|above)\b|أقل من|اقل من|أعلى من|اعلى من|فوق|تحت)\s*(?:الـ?\s*)?{_SMA_WINDOW}",
    re.IGNORECASE,
)


def claims_unverified_sma_relation(answer: str) -> bool:
    """Reject a complete-looking narrative asserting an SMA relation without its source."""
    return bool(_SMA_COMPARISON.search(answer))


def _read_object(pairs: list[tuple[str, Any]]) -> dict:
    result: dict = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate tool argument")
        result[key] = value
    return result


def _parse_tool(calls: Any) -> tuple[int, str, str, int, bool]:
    if not isinstance(calls, list) or len(calls) != 1 or not isinstance(calls[0], dict):
        raise ValueError("Expected one full-request tool call")
    call = calls[0]
    function = call.get("function")
    if call.get("type") != "function" or not isinstance(function, dict):
        raise ValueError("Invalid tool call")
    if function.get("name") != SCREEN_TOOL["function"]["name"]:
        raise ValueError("Unsupported scheduled tool")
    raw = function.get("arguments")
    if not isinstance(raw, str) or len(raw) > 512:
        raise ValueError("Invalid tool arguments")
    args = json.loads(raw, object_pairs_hook=_read_object)
    required = {"sessions", "direction", "fair_value", "complete_request"}
    if (not isinstance(args, dict) or not required <= args.keys()
            or args.keys() - (required | {"limit"}) or args["complete_request"] is not True):
        raise ValueError("Unverified scope")
    direction, fair_value = args["direction"], args["fair_value"]
    if direction not in ("below", "above") or fair_value not in ("none", "below", "above"):
        raise ValueError("Invalid comparison")
    return (bounded_count(args["sessions"], 2, 250), direction, fair_value,
            bounded_count(args.get("limit", 100), 1, 100), "limit" in args)


def _fair_values(as_of: str) -> dict[str, dict]:
    # Get the same valuation cohort as the platform, without guessing data for absent symbols.
    from api.routers.offload_public import _get_fair_value

    report = _get_fair_value("egx")
    if (not isinstance(report, dict) or report.get("market") != "egx"
            or report.get("latestSessionDate") != as_of):
        return {}
    rows = report.get("stocks")
    if not isinstance(rows, list):
        return {}
    seen: set[str] = set()
    result = {}
    from api.agentic_chat.market_registry import get_market_now
    market_tz = get_market_now("EGX").tzinfo
    close_day = strict_date(as_of)
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("symbol"), str):
            continue
        symbol = row["symbol"]
        if symbol in seen:
            result.pop(symbol, None)
            continue
        seen.add(symbol)
        if (row.get("price_session_date") != as_of or row.get("valuation_quality") != "fundamental"
                or row.get("valuation_basis_unverified") is not False):
            continue
        try:
            funding = datetime.fromisoformat(str(row.get("fundamentals_updated_at")).replace("Z", "+00:00"))
            if funding.tzinfo is None:
                continue
            published_day = funding.astimezone(market_tz).date()
            age = (close_day - published_day).days
            if not 0 <= age <= _VALUATION_AGE_DAYS:
                continue
        except (TypeError, ValueError, OverflowError):
            continue
        if positive(row.get("fairValue")) is None or positive(row.get("currentPrice")) is None:
            continue
        result[symbol] = {**row, "fundamental_date": published_day.isoformat(), "age_days": age}
    return result


def _number(value: Any) -> str:
    return f"{value:.6f}".rstrip("0").rstrip(".")


def _error() -> tuple[str, str]:
    return _UNAVAILABLE, "unavailable"


def run_scheduled_screen(calls: Any, *, market: str, now: datetime, personal: bool) -> tuple[str, str]:
    """Execute a validated complete-request plan. This path cannot read user data or place orders."""
    if personal:
        return _error()
    try:
        sessions, direction, fair_value, limit, explicit_limit = _parse_tool(calls)
    except (ValueError, TypeError):
        return _error()
    # Only EGX valuations currently have a validated exact-market/session contract in this route.
    if fair_value != "none" and market != "EGX":
        return _error()

    from api.agentic_chat.tools_execution import _get_sb, _get_sb_for_market
    sb = _get_sb() if market == "EGX" else _get_sb_for_market(market)
    if sb is None:
        return _error()
    result = screen_market_stocks(sb, market, sessions=sessions, direction=direction,
                                  limit=limit, export_all=True, now=now)
    if result.get("status") != "success":
        return _error()

    as_of = result["as_of"]
    matches = result["matches"]
    active = result["active_symbols"]
    complete = result["eligible_complete_history"]
    missing_history = result["eligible_missing_history"]
    if (result.get("truncated") is not False or result.get("total_matches") != len(matches)
            or type(active) is not int or type(complete) is not int or type(missing_history) is not int
            or not 0 <= len(matches) <= complete <= active or complete + missing_history != active):
        return _error()
    selected: list[tuple[dict, dict | None]] = []
    unavailable_fair = 0
    uncertain_rounding = 0
    valuations = _fair_values(as_of) if fair_value != "none" and matches else {}
    for row in matches:
        if row.get("market") != market or row.get("date") != as_of:
            return _error()
        if fair_value == "none":
            selected.append((row, None))
            continue

        value = valuations.get(row["symbol"])
        close = positive(row.get("close"))
        if (not value or close is None or row["currency"] != value.get("currencySymbol")
                # Public valuation report expresses its input price at two decimals.
                or round(float(close), 2) != float(value["currentPrice"])):
            unavailable_fair += 1
            continue
        fv = positive(value["fairValue"])
        # The platform valuation is rounded to two decimals. Do not assert a strict
        # comparison whose sign cannot be resolved at its source precision.
        if abs(close - fv) <= Decimal("0.005"):
            unavailable_fair += 1
            uncertain_rounding += 1
            continue
        if (fair_value == "below" and close < fv) or (fair_value == "above" and close > fv):
            selected.append((row, value))

    implicit_truncation = len(selected) > limit and not explicit_limit
    status = "complete" if result.get("coverage_complete") and not unavailable_fair and not implicit_truncation else "partial"
    direction_ar = "أقل من" if direction == "below" else "أعلى من"
    condition = f"الإغلاق {direction_ar} متوسط آخر {sessions} جلسة (SMA{sessions})"
    if fair_value != "none":
        fv_dir = "أقل من" if fair_value == "below" else "أعلى من"
        condition += f" **و** {fv_dir} تقدير القيمة العادلة الأساسي"
    lines = [
        f"📊 **مسح السوق المجدول — {market}**",
        f"آخر إغلاق مكتمل: **{as_of}** | من {result['first_session']}، وليست أسعاراً لحظية.",
        f"الشرط: {condition}.",
        f"تغطية الأسعار: **{complete}/{active}** سهماً بسجل مكتمل، و{missing_history} غير قابلة للحسم.",
    ]
    if fair_value != "none":
        lines.append(
            f"تغطية التقييم: **{len(matches)-unavailable_fair}/{len(matches)}** ممن اجتازوا شرط المتوسط؛ "
            f"{unavailable_fair} لم يُحسم لها الشرط من تقدير أساسي متسق ومؤرخ لنفس جلسة السعر."
            + (f" منها {uncertain_rounding} ضمن دقة تقريب التقييم." if uncertain_rounding else "")
        )
    if status == "partial":
        lines.append("⚠️ **تغطية جزئية:** العدد التالي للمطابقات المثبتة فقط؛ المفقود لا يعني عدم المطابقة.")
    lines.append(f"**المطابقات المثبتة: {len(selected)}.**")
    if not selected and status == "partial":
        lines.append("لا يمكن الجزم بعدم وجود أسهم مطابقة خارج البيانات المكتملة.")
    elif len(selected) > limit:
        lines.append(f"المعروض {limit} من {len(selected)}، بالترتيب حسب فجوة المتوسط.")
    for i, (row, value) in enumerate(selected[:limit], 1):
        prices = f"إغلاق {_number(row['close'])} | SMA{sessions}: {_number(row['sma'])} {row['currency']}"
        if value is not None:
            prices += (
                f" | قيمة عادلة {_number(value['fairValue'])} {row['currency']}"
                f" (بيانات الأساس {value['fundamental_date']}، أقدم بـ{value['age_days']} يوم)"
            )
        lines.append(f"{i}. **{row['symbol']}** — {prices}")
    lines.append("الإغلاق من البيانات اليومية المخزنة. "
                 + ("القيمة العادلة تقدير بحثي وليست توصية." if fair_value != "none" else "هذا مسح بحثي وليس توصية."))
    return "\n".join(lines), status
