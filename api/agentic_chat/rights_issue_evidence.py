"""Read typed rights-issue terms from the EGX's public News Center.

The model chooses the action; this module parses the exchange's labelled data
fields, never classifies user intent or infers terms from headlines/traded rights.
No user identifiers, portfolio data, model calls or database writes.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_FLOOR, ROUND_HALF_UP
from html.parser import HTMLParser
import json
import re
import time
import threading
from urllib.request import Request, build_opener, HTTPRedirectHandler
from zoneinfo import ZoneInfo

_URL = "https://beta.egx.com.eg/api/bff/egx/news-search"
_CAIRO = ZoneInfo("Africa/Cairo")
_MAX_BYTES = 1_500_000
_CACHE = {}
_LOCK = threading.Lock()
_TRANSLATION = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹أإآ٫٬", "01234567890123456789ااا.,")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _Lines(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.skip += 1
        if not self.skip and tag in {"br", "p", "div", "li", "tr"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style"}:
            self.skip = max(0, self.skip - 1)
        if not self.skip and tag in {"p", "div", "li", "tr"}:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def _norm(s):
    return " ".join(s.translate(_TRANSLATION).replace("ـ", "").split())


def _positive(raw):
    try:
        if isinstance(raw, bool):
            return None
        n = Decimal(str(raw))
        return n if n.is_finite() and n > 0 else None
    except (ValueError, InvalidOperation, TypeError):
        return None


def _number_field(raw, *, integral=False):
    # Only the first number in an explicitly labelled field, never a title.
    raw = _norm(raw)
    match = re.fullmatch(r"([0-9][0-9,.]*)(?:\s+(?:سهم|اسهم|جنيه|جنيهات|جنيه مصري|جنيهات مصرية|ج\.م))?", raw)
    if not match:
        return None
    n = _positive(match.group(1).replace(",", ""))
    if n is None or (integral and n != n.to_integral_value()):
        return None
    return n


def _date_field(raw):
    try:
        return datetime.strptime(_norm(raw), "%d/%m/%Y").date()
    except (ValueError, TypeError):
        return None


def _parse(row, symbol, today):
    if not isinstance(row, dict):
        return None
    code = row.get("code")
    isin = str(row.get("isin") or "").upper()
    if type(code) is not int or not 0 < code < 10**10 or not re.fullmatch(r"EGS[A-Z0-9]{9}", isin):
        return None
    stamp = datetime.fromisoformat(str(row.get("dateStamp") or ""))
    published = (stamp.astimezone(_CAIRO) if stamp.tzinfo else stamp).date()
    if published > today:
        return None
    raw = row.get("contentArabic")
    if not isinstance(raw, str) or len(raw) > 100_000:
        return None
    parser = _Lines()
    parser.feed(raw)
    fields = {}
    for line in "".join(parser.parts).splitlines():
        label, sep, value = _norm(line).partition(":")
        label = label.strip()
        if sep and label and value:
            value = value.strip()
            if label in fields and fields[label] != value:
                return None  # Ambiguous duplicate fields
            fields[label] = value
    if fields.get("كود رويترز", "").upper() != symbol + ".CA":
        return None
    if fields.get("كود الترقيم الدولي", "").upper() != isin:
        return None
    price = _number_field(fields.get("سعر الاكتتاب", ""))
    old = _number_field(fields.get("عدد الاسهم قبل الاكتتاب", ""), integral=True)
    added = _number_field(fields.get("عدد اسهم الزيادة", ""), integral=True)
    after = _number_field(fields.get("عدد الاسهم بعد الاكتتاب", ""), integral=True)
    record = _date_field(fields.get("تاريخ الحق حتى نهاية جلسة تداول يوم", ""))
    start = _date_field(fields.get("تاريخ بداية الاكتتاب", ""))
    end = _date_field(fields.get("تاريخ غلق باب الاكتتاب", ""))
    if not all((price, old, added, after, record, start, end)):
        return None
    if old > Decimal("1e14") or added > Decimal("1e14") or price > Decimal("1e8"):
        return None
    if old + added != after or not published <= record < start <= end or end < today:
        return None
    return {
        "symbol": symbol, "isin": isin, "source_url": f"https://beta.egx.com.eg/ar/news/{code}",
        "published_date": published.isoformat(), "record_date": record.isoformat(),
        "subscription_start": start.isoformat(), "subscription_end": end.isoformat(),
        "ratio_new": int(added), "ratio_for": int(old), "shares_after_issue": int(after),
        "subscription_price": str(price), "fee_status": "not_stated_in_this_notice",
    }


def _fetch(symbol, today):
    payload = {"marketSessionNews": False, "secIds": [3,4,5,6,7,8,16,11,12,13],
               "interval": 50, "pageNumber": 1, "pageSize": 50, "count": 50,
               "searchText": symbol + ".CA", "dateFrom": (today-timedelta(days=60)).isoformat(),
               "dateTo": today.isoformat()}
    req = Request(_URL, data=json.dumps(payload).encode(), method="POST",
                  headers={"Content-Type": "application/json", "Accept": "application/json", "x-egx-bff-request": "1"})
    deadline = time.monotonic() + 8
    with build_opener(_NoRedirect()).open(req, timeout=7) as response:
        if response.status != 200 or "application/json" not in response.headers.get("Content-Type", ""):
            raise ValueError("official_news_unavailable")
        data = bytearray()
        while True:
            chunk = response.read(65536)
            if len(data)+len(chunk) > _MAX_BYTES or time.monotonic() > deadline:
                raise ValueError("official_news_limit")
            if not chunk:
                break
            data.extend(chunk)
    return json.loads(data)


def resolve_egx_rights_terms(symbol, *, today=None, fetch=None):
    """One bounded symbol search; require complete results and consistent active terms."""
    today = today or datetime.now(_CAIRO).date()
    symbol = str(symbol or "").strip().upper()
    if not re.fullmatch(r"[A-Z][A-Z0-9]{0,11}", symbol):
        return {"status": "unavailable", "reason": "invalid_symbol"}
    key = (symbol, today)
    if fetch is None:
        with _LOCK:
            cached = _CACHE.get(key)
            if cached and time.monotonic() < cached[0]:
                return dict(cached[1])
    try:
        page = (fetch or _fetch)(symbol, today)
        rows = page.get("data")
        total = page.get("totalCount")
        if (page.get("success") is not True or page.get("pageNumber") != 1
            or page.get("pageSize") != 50 or type(total) is not int or not 0 <= total <= 50
            or page.get("totalPages") not in ({0,1} if total == 0 else {1})
            or not isinstance(rows,list) or len(rows) != total):
            raise ValueError("incomplete_official_results")
        candidates = []
        for row in rows:
            try:
                terms = _parse(row, symbol, today)
            except (ValueError, TypeError, InvalidOperation):
                terms = None
            if terms:
                candidates.append(terms)
        keys = {tuple(x[k] for k in ("isin","record_date","subscription_start","subscription_end","ratio_new","ratio_for","subscription_price")) for x in candidates}
        if len(keys) == 1:
            result = {"status": "verified", **max(candidates, key=lambda x: (x["published_date"], int(x["source_url"].rsplit("/",1)[1])))}
        else:
            result = {"status": "unavailable", "reason": "conflicting_active_terms" if keys else "no_complete_current_filing"}
    except Exception:
        result = {"status": "unavailable", "reason": "official_news_unavailable"}
    if fetch is None:
        with _LOCK:
            if len(_CACHE) >= 64:
                _CACHE.pop(next(iter(_CACHE)))
            _CACHE[key] = (time.monotonic() + (900 if result["status"] == "verified" else 120), dict(result))
    return result


def hypothetical_rights_terms(symbol, ratio_new, ratio_for, subscription_price):
    """A user-supplied scenario never acquires official-source provenance."""
    rn, rf, price = map(_positive, (ratio_new, ratio_for, subscription_price))
    if not all((rn, rf, price)):
        return {"status":"unavailable","reason":"incomplete_user_scenario"}
    if rn > Decimal("1e14") or rf > Decimal("1e14") or price > Decimal("1e8"):
        return {"status":"unavailable","reason":"invalid_user_scenario"}
    return {"status":"scenario","symbol":symbol,"ratio_new":str(rn),"ratio_for":str(rf),
            "subscription_price":str(price),"fee_status":"not_supplied","source_url":None}


def calculate_verified_rights(terms, shares, avg_buy_price, *, pre_ex_price=None):
    """Compute independently of market price/portfolio; avoid inventing a rounding rule/fee."""
    qty, avg = _positive(shares), _positive(avg_buy_price)
    out = {"status": "needs_input", "action_type": "rights_issue", "used_portfolio_position": False,
           "eligibility_verified": False, "terms": terms}
    if qty is None or qty > Decimal("1e12") or qty != qty.to_integral_value():
        return {**out, "message": "حدد عدد الأسهم الصحيحة التي كانت مستحقة في نهاية جلسة تاريخ الحق."}
    avg = avg if avg is not None and avg <= Decimal("1e8") else None
    old_cost = qty * avg if avg is not None else None
    out.update({"old_shares": int(qty), "old_avg_cost": float(avg) if avg is not None else None,
                "old_total_cost": float(old_cost) if old_cost is not None else None})
    if terms.get("status") not in ("verified", "scenario"):
        return {**out,"message":"لم نجد شروط إصدار سارية مكتملة في نتائج البورصة. لا تستخدم سعر تداول الحق كسعر إصدار."}
    ratio = Decimal(terms["ratio_new"])/Decimal(terms["ratio_for"])
    price = Decimal(terms["subscription_price"])
    fractional = qty * ratio
    whole = int(fractional.to_integral_value(rounding=ROUND_FLOOR))
    cash = Decimal(whole)*price
    money = lambda n: float(n.quantize(Decimal(".01"), rounding=ROUND_HALF_UP))
    price_context = {}
    pre = _positive(pre_ex_price)
    if pre is not None and pre <= Decimal("1e8"):
        terp = (pre + ratio*price)/(1+ratio)
        price_context = {
            "assumed_pre_ex_price":float(pre),
            "theoretical_ex_price_if_input_valid":float(terp.quantize(Decimal(".0001"))),
            "theoretical_right_value_per_new_share":float(max(Decimal(0),terp-price).quantize(Decimal(".0001"))),
        }
    return {**out, **price_context, "status":"success", "terms_verified":terms["status"]=="verified", "symbol":terms["symbol"], "exchange":"EGX", "currency":"EGP",
            "ratio_percent":float((100*ratio).quantize(Decimal(".0001"))),
            "theoretical_added_shares":float(fractional.quantize(Decimal(".0001"))),
            "whole_shares_floor_example":whole, "total_shares_floor_example":int(qty)+whole,
            "subscription_price":float(price), "subscription_cost_before_fees":money(cash),
            "theoretical_cost_before_fees":money(fractional*price),
            "old_total_cost":money(old_cost) if old_cost is not None else None,
            "new_avg_cost_before_fees_floor_example":float(((old_cost+cash)/(qty+whole)).quantize(Decimal(".0001"))) if old_cost is not None else None,
            "fee_status":terms["fee_status"],
            "message":"الأرقام مشروطة بملكية الأسهم المستحقة بنهاية جلسة تاريخ الحق. العدد النظري قد يتضمن كسر سهم؛ العدد الصحيح لأسفل مثال حسابي وليس قاعدة تخصيص مؤكدة. المبلغ قبل أي مصاريف غير مذكورة في هذا الإعلان. لا يثبت امتلاك الأسهم اليوم الاستحقاق، ولا تختلط تكلفة تداول الحق بسعر الاكتتاب."}

# Raw moves beyond this level are candidates for a basis check, not evidence
# that a corporate action exists. The official dated filing must confirm it.
_LARGE_RAW_DECLINE = Decimal("-20")
_MAX_PRICE_CONTEXT_LOOKUPS = 2
_RIGHTS_PRICE_SINGLE_FLIGHT = None
_RIGHTS_PRICE_FLIGHT_LOCK = threading.Lock()


def _rights_price_single_flight():
    # perf_utils imports agentic_chat.auth_guard during application bootstrap.
    # Importing its class here at module load would re-enter perf_utils before
    # SingleFlight is defined. Construct once on the first actual price lookup.
    global _RIGHTS_PRICE_SINGLE_FLIGHT
    with _RIGHTS_PRICE_FLIGHT_LOCK:
        if _RIGHTS_PRICE_SINGLE_FLIGHT is None:
            from api.perf_utils import SingleFlight
            _RIGHTS_PRICE_SINGLE_FLIGHT = SingleFlight()
        return _RIGHTS_PRICE_SINGLE_FLIGHT
_RIGHTS_PRICE_LOOKBACK_DAYS = 30


def _day(value):
    try:
        return date.fromisoformat(str(value))
    except (ValueError, TypeError):
        return None


def _next_trading_day(day):
    from api.egx_trading_calendar import is_egx_session
    if not is_egx_session(day):
        return None
    for n in range(1, 15):
        candidate = day + timedelta(days=n)
        if is_egx_session(candidate):
            return candidate
    return None


def _large_raw_decline(value):
    try:
        v = Decimal(str(value))
        return v if v.is_finite() and Decimal("-100") < v <= _LARGE_RAW_DECLINE else None
    except (ValueError, InvalidOperation, TypeError):
        return None


def rights_price_contexts(rows, *, market="EGX", bars_by_symbol=None, today=None):
    """Check at most two anomalous symbols against typed official filings.

    The saved percentage and any historical price gap are raw, not total
    returns. A qualifying event is a suspension of comparisons, never a
    position adjustment. On later sessions only an evidenced historical gap
    can suppress position P&L; never infer entitlement from account holdings.
    """
    if market != "EGX":
        return {}
    today = today or datetime.now(_CAIRO).date()
    bars_by_symbol = bars_by_symbol or {}
    candidates = []
    for row in rows:
        if not isinstance(row, dict) or row.get("exchange", market) != "EGX":
            continue
        symbol = str(row.get("symbol") or "").strip().upper()
        quote_day = _day(row.get("date"))
        if (not re.fullmatch(r"[A-Z][A-Z0-9]{0,11}", symbol)
                or not quote_day or not 0 <= (today - quote_day).days <= _RIGHTS_PRICE_LOOKBACK_DAYS):
            continue
        try:
            if not _next_trading_day(quote_day):
                continue
        except ValueError:  # invalid local market calendar cannot confirm an event
            continue

        raw_decline = _large_raw_decline(row.get("change_pct"))
        if raw_decline is not None:
            candidates.append((symbol, quote_day, quote_day, raw_decline))
            continue
        # Only dated, adjacent sessions; never compare a suspended quotation
        # with a many-sessions-old baseline as though it were a daily move.
        bars = {}
        conflicted = set()
        for bar in bars_by_symbol.get(symbol, ()):
            if not isinstance(bar, dict):
                continue
            day, close = _day(bar.get("date")), _positive(bar.get("close"))
            if day and close and 0 <= (quote_day - day).days <= _RIGHTS_PRICE_LOOKBACK_DAYS:
                if day in bars and bars[day] != close:
                    conflicted.add(day)
                bars[day] = close
        for day in conflicted:
            bars.pop(day, None)
        days = sorted(bars, reverse=True)
        for cur, prev in zip(days, days[1:]):
            try:
                consecutive = _next_trading_day(prev) == cur
            except ValueError:
                consecutive = False
            if not consecutive:
                continue
            decline = _large_raw_decline((bars[cur] / bars[prev] - 1) * 100)
            if decline is not None:
                candidates.append((symbol, quote_day, cur, decline))
                break

    # Current-session breaks first, then the largest raw gaps. Shop around
    # neither providers nor alternate endpoints; use the existing short cache.
    candidates.sort(key=lambda r: (r[1] != r[2], r[3], r[0]))
    result, checked = {}, set()
    for symbol, quote_day, event_day, raw_decline in candidates:
        if symbol in checked:
            continue
        checked.add(symbol)
        same_session = quote_day == event_day
        terms = (
            _rights_price_single_flight().do(
                f"{symbol}:{event_day}", lambda: resolve_egx_rights_terms(symbol, today=event_day)
            )
            if len(checked) <= _MAX_PRICE_CONTEXT_LOOKUPS else {}
        )
        record = _day(terms.get("record_date"))
        published = _day(terms.get("published_date"))
        source = str(terms.get("source_url") or "")
        try:
            verified = (
                terms.get("status") == "verified" and terms.get("symbol") == symbol
                and published and record and published <= record
                and _next_trading_day(record) == event_day
                and re.fullmatch(r"https://beta\.egx\.com\.eg/ar/news/[0-9]{1,10}", source)
            )
        except ValueError:
            verified = False
        if not verified and not same_session:
            continue
        note = (
            f"انتهى حق الاكتتاب بنهاية جلسة {record} بحسب إعلان البورصة، "
            f"و{event_day} أول جلسة بعدها حسب التقويم. "
            "فرق السعر الخام عند الفصل ليس عائداً معدلاً ولا خسارة مؤكدة. "
            "لا يتوفر سعر مرجعي معدل مؤكد؛ لا تفترض إضافة الحقوق أو استحقاق أي حساب."
            if verified else
            "فرق سعري خام كبير يحتاج تحققاً من أساس المقارنة والإفصاحات؛ "
            "لم يتأكد أثر إجراء رأسمالي أو عائد معدل، فلا تعرضه كخسارة مؤكدة."
        )
        result[symbol] = {
            "symbol": symbol,
            "exchange": "EGX",
            "status": "verified_rights_basis_change" if verified else "price_basis_unverified",
            "snapshot_date": quote_day.isoformat(),
            "break_session": event_day.isoformat(),
            "event_session_comparison_withheld": same_session,
            "raw_change_at_break_pct": float(round(raw_decline, 2)),
            "adjusted_change_pct": None,
            "eligibility_verified": False,
            "position_profit_comparable": False,
            "record_date": record.isoformat() if verified else None,
            "source_url": source if verified else None,
            "note_ar": note,
        }
    return result


def apply_rights_price_context(row, context):
    """Protect downstream response builders without discarding the price."""
    if not context:
        return row
    row["corporate_action_price_context"] = context
    if context["event_session_comparison_withheld"]:
        row["change_pct"] = None
        row["change_pct_rankable"] = False
    return row

