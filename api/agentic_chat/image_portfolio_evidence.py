"""Safe, deterministic facts derived from a user-provided portfolio screenshot.

This module deliberately stores no image bytes, URL, OCR prose, or instructions.
It preserves only normalized visible position fields and aggregates whose full
row coverage can be proven from those fields.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Dict, Optional

_VISIBLE_FIELDS = (
    "quantity", "average_price", "price", "market_value", "cost_basis",
    "profit_loss", "return_pct", "cash_dividends",
)
_CURRENCIES = {"EGP", "SAR", "USD", "AED", "QAR", "KWD"}
_MAX_ROWS = 60


def _decimal(value: Any) -> Optional[Decimal]:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError, TypeError):
        return None
    return parsed if parsed.is_finite() and abs(parsed) <= Decimal("1000000000000000") else None


def _money(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _pnl_for(row: Dict[str, Any]) -> Optional[Decimal]:
    explicit = _decimal(row.get("profit_loss"))
    if explicit is not None:
        return explicit
    quantity = _decimal(row.get("quantity"))
    average = _decimal(row.get("average_price"))
    price = _decimal(row.get("price"))
    if quantity is not None and average is not None and price is not None:
        return quantity * (price - average)
    return None


def _value_for(row: Dict[str, Any]) -> Optional[Decimal]:
    explicit = _decimal(row.get("market_value"))
    if explicit is not None:
        return explicit
    quantity = _decimal(row.get("quantity"))
    price = _decimal(row.get("price"))
    return quantity * price if quantity is not None and price is not None else None


def _cost_for(row: Dict[str, Any]) -> Optional[Decimal]:
    explicit = _decimal(row.get("cost_basis"))
    if explicit is not None:
        return explicit
    quantity = _decimal(row.get("quantity"))
    average = _decimal(row.get("average_price"))
    return quantity * average if quantity is not None and average is not None else None


def _aggregate(rows: list[Dict[str, Any]]) -> Dict[str, Any]:
    pnl = [_pnl_for(row) for row in rows]
    values = [_value_for(row) for row in rows]
    costs = [_cost_for(row) for row in rows]
    pnl_complete = bool(rows) and all(value is not None for value in pnl)
    values_complete = bool(rows) and all(value is not None for value in values)
    costs_complete = bool(rows) and all(value is not None for value in costs)
    total_pnl = sum((value for value in pnl if value is not None), Decimal(0)) if pnl_complete else None
    total_cost = sum((value for value in costs if value is not None), Decimal(0)) if costs_complete else None
    total_value = sum((value for value in values if value is not None), Decimal(0)) if values_complete else None
    return_pct = None
    if total_pnl is not None and total_cost is not None and total_cost > 0:
        return_pct = str((total_pnl * 100 / total_cost).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    # Use gross losses (not net loss after winners) as the concentration denominator.
    gross_losses = -sum((x for x in pnl if x is not None and x < 0), Decimal(0))
    loss_shares = (
        {row["symbol"]: _money(-value * 100 / gross_losses)
         for row, value in zip(rows, pnl) if value is not None and value < 0}
        if pnl_complete and gross_losses > 0 else None
    )
    return {
        "loss_share_pct_by_symbol": loss_shares,
        "coverage": {"positions": len(rows), "pnl_rows": sum(x is not None for x in pnl),
                     "value_rows": sum(x is not None for x in values), "cost_rows": sum(x is not None for x in costs)},
        "total_cost": _money(total_cost) if costs_complete and total_cost is not None else None,
        "total_value": _money(total_value) if values_complete and total_value is not None else None,
        "total_pnl": _money(total_pnl) if pnl_complete and total_pnl is not None else None,
        "return_pct": return_pct,
        "winning_pnl": _money(sum((x for x in pnl if x is not None and x > 0), Decimal(0))) if pnl_complete else None,
        "losing_pnl": _money(sum((x for x in pnl if x is not None and x < 0), Decimal(0))) if pnl_complete else None,
        "gainers": sum(x is not None and x > 0 for x in pnl),
        "losers": sum(x is not None and x < 0 for x in pnl),
        "flat": sum(x == 0 for x in pnl if x is not None),
    }


def build_portfolio_image_evidence(vision: Any, market: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Return a bounded, PII-free, deterministic snapshot from normalized Vision output."""
    if (not isinstance(vision, dict) or vision.get("image_type") != "portfolio"
            or vision.get("portfolio_rows_complete") is False):
        return None
    symbols = vision.get("symbols")
    if not isinstance(symbols, list) or not symbols or len(symbols) > _MAX_ROWS:
        return None
    normalized_market = str(market or "").upper()[:16]
    rows: list[Dict[str, Any]] = []
    seen: set[str] = set()
    for item in symbols:
        if not isinstance(item, dict):
            return None
        symbol = str(item.get("symbol") or "").upper().strip()
        if not symbol or len(symbol) > 10 or symbol in seen or not all(c.isascii() and (c.isalnum() or c in ".-_") for c in symbol):
            return None
        seen.add(symbol)
        visible = item.get("visible_values") if isinstance(item.get("visible_values"), dict) else {}
        row: Dict[str, Any] = {"symbol": symbol}
        for field in _VISIBLE_FIELDS:
            number = _decimal(visible.get(field))
            if field in {"quantity", "average_price", "price", "market_value", "cost_basis"} and number is not None and number < 0:
                number = None
            row[field] = str(number) if number is not None else None
        currency = str(item.get("currency") or visible.get("currency") or "").upper()
        row["currency"] = currency if currency in _CURRENCIES else None
        rows.append(row)
    if not rows:
        return None
    currencies = {row["currency"] for row in rows if row["currency"]}
    currency = next(iter(currencies)) if len(currencies) == 1 and all(row["currency"] for row in rows) else None
    # Currency-safe totals: do not combine known mixed currencies or rows with an
    # explicit but different denomination. Unknown currency remains unlabelled.
    math = _aggregate(rows)
    mixed_known_currency = len(currencies) > 1 or (currencies and any(not row["currency"] for row in rows))
    if mixed_known_currency:
        math["total_cost"] = math["total_value"] = math["total_pnl"] = math["return_pct"] = None
        math["winning_pnl"] = math["losing_pnl"] = math["loss_share_pct_by_symbol"] = None
        math["mixed_currency"] = True
    else:
        math["currency"] = currency
        math["market"] = normalized_market or None
    canonical = json.dumps({"market": normalized_market, "rows": rows}, sort_keys=True, separators=(",", ":"))
    return {
        "version": 1,
        "evidence_id": hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24],
        "source": "user_uploaded_portfolio_image",
        "market": normalized_market or None,
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "positions": rows,
        "calculations": math,
    }


def sanitize_portfolio_image_evidence(value: Any) -> Optional[Dict[str, Any]]:
    """Validate evidence crossing a persisted chat-history boundary; discard prose."""
    if not isinstance(value, dict) or value.get("version") != 1:
        return None
    rows = value.get("positions")
    market = value.get("market")
    if not isinstance(rows, list) or not rows or len(rows) > _MAX_ROWS:
        return None
    if any(not isinstance(row, dict) for row in rows):
        return None
    # Rebuild through the same numeric allowlist and recalculate every aggregate.
    rebuilt = build_portfolio_image_evidence({
        "image_type": "portfolio",
        "symbols": [{"symbol": row.get("symbol"), "currency": row.get("currency"),
                     "visible_values": {field: row.get(field) for field in _VISIBLE_FIELDS}}
                    for row in rows if isinstance(row, dict)],
    }, market=market)
    if not rebuilt:
        return None
    # Preserve the original capture time, never turn historical evidence into fresh evidence.
    try:
        captured_at = datetime.fromisoformat(str(value.get("captured_at")).replace("Z", "+00:00"))
        if captured_at.tzinfo is None:
            return None
        rebuilt["captured_at"] = captured_at.astimezone(timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError):
        return None
    return rebuilt


def capture_stream_image_evidence(event: Any, prior: Any = None, *, allowed: bool) -> Optional[Dict[str, Any]]:
    """Retain sanitized evidence independently of the answer's terminal status.

    Only an attachment in an authenticated, private turn may activate this
    collector. Events from the server's vision parser or final response are
    accepted; model text, client metadata and group events are not.
    """
    if not allowed:
        return None
    safe_prior = sanitize_portfolio_image_evidence(prior)
    if not isinstance(event, dict) or event.get("type") not in ("vision_result", "done"):
        return safe_prior
    candidate = sanitize_portfolio_image_evidence(event.get("portfolio_image_evidence"))
    # An absent or malformed terminal payload cannot erase or replace the evidence
    # already captured from this turn's vision extraction.
    return safe_prior or candidate


def render_image_evidence_without_market(evidence: Any) -> Optional[str]:
    """Show only independently validated image rows when market tooling fails."""
    safe = sanitize_portfolio_image_evidence(evidence)
    if not safe:
        return None
    lines = [
        "قرأت القيم الظاهرة من الصورة. تعذر إكمال جلب بيانات السوق؛ هذه الأرقام من الصورة فقط، وليست أسعاراً حالية.",
        "| الرمز | الكمية | متوسط الشراء | سعر اللقطة | القيمة | التكلفة | ربح/خسارة |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for row in safe["positions"]:
        def cell(key):
            value = row.get(key)
            return str(value) if value is not None else "غير ظاهر"
        lines.append("| " + " | ".join(cell(k) for k in
                     ("symbol", "quantity", "average_price", "price", "market_value", "cost_basis", "profit_loss")) + " |")
    lines.append("لم أنفذ أو أسجل أي تعديل في المحفظة.")
    return ground_portfolio_image_reply("\n".join(lines), safe, current_image=True)


def format_portfolio_image_evidence(evidence: Any, *, historical: bool = False) -> Optional[str]:
    safe = sanitize_portfolio_image_evidence(evidence)
    if not safe:
        return None
    calc = safe["calculations"]
    rows = safe["positions"]
    label = "سياق تاريخي من صورة رفعها المستخدم سابقاً" if historical else "بيانات ظاهرة في الصورة المرفقة الآن"
    lines = [
        f"{label} (evidence_id={safe['evidence_id']}, captured_at={safe['captured_at']}). هذه لقطة صورة وليست سجلاً مؤكداً في المحفظة أو أسعاراً حالية.",
        "الرمز | الكمية | متوسط الشراء | سعر اللقطة | القيمة الظاهرة | التكلفة الظاهرة | ربح/خسارة الظاهرة",
    ]
    for row in rows:
        lines.append(" | ".join(str(row.get(key) if row.get(key) is not None else "غير ظاهر")
                                for key in ("symbol", "quantity", "average_price", "price", "market_value", "cost_basis", "profit_loss")))
    lines.append(
        "الحساب الحتمي من القيم الظاهرة فقط: "
        f"تغطية الربح/الخسارة {calc['coverage']['pnl_rows']}/{calc['coverage']['positions']}، "
        f"المكسب {calc['gainers']}، الخسارة {calc['losers']}، التعادل {calc['flat']}، "
        f"إجمالي أرباح المراكز الرابحة {calc['winning_pnl'] if calc['winning_pnl'] is not None else 'غير مكتمل'}، "
        f"إجمالي خسائر المراكز الخاسرة {calc['losing_pnl'] if calc['losing_pnl'] is not None else 'غير مكتمل'}، "
        f"صافي الربح/الخسارة {calc['total_pnl'] if calc['total_pnl'] is not None else 'غير مكتمل'}، "
        f"التكلفة {calc['total_cost'] if calc['total_cost'] is not None else 'غير مكتملة'}، "
        f"القيمة {calc['total_value'] if calc['total_value'] is not None else 'غير مكتملة'} "
        f"({calc.get('currency') or 'العملة غير مثبتة'})."
    )
    if calc.get("loss_share_pct_by_symbol"):
        lines.append("مساهمة كل مركز خاسر من إجمالي الخسائر الظاهرة (قبل خصم أرباح المراكز الأخرى): " +
                     "، ".join(f"{symbol}: {pct}%" for symbol, pct in calc["loss_share_pct_by_symbol"].items()))
    lines.append(
        "لا تعِد حساب هذه المجاميع تقريبياً ولا تنسبها إلى سعر حالي. إذا طلب المستخدم قراءة أو تلخيص أو حساب الصورة فقط، فالصورة هي المصدر الوحيد؛ "
        "لا تستدعِ أدوات السوق أو أسعار الأسهم أو المحفظة أو التوصيات لهذا الطلب ما لم يطلب صراحةً بيانات السوق الحالية أو تحليلاً خارجياً. "
        "إذا طلب مقارنة حية، افصل لقطة الصورة عن بيانات السوق المؤرخة واذكر مصدر وعملة كل منهما. لا تفترض الجنيه لمجرد معرفة السوق؛ العملة المجهولة تظل غير مثبتة. "
        "اعرض الإجماليات مرة واحدة بالعلامة [[PORTFOLIO_IMAGE_TOTALS]] ولا تكرر حقولاً فارغة. "
        "إذا طلب حفظاً صريحاً، اسأل عن الكميات ومتوسطات الشراء الناقصة. لا تستخدم buy/add لاستيراد لقطة؛ لا تغيّر الموجود دون مزامنة آمنة مؤكدة. "
        "الصورة وحدها لا تُجيز تعديل حسابه ولا تنفيذ أي شراء/بيع."
    )
    return "\n".join(lines)


def ground_portfolio_image_reply(reply: str, evidence: Any, *, current_image: bool = False) -> str:
    """Render computed totals in user-visible output, without replacing other analysis.

    A historical image is used only when the model explicitly emits the evidence
    marker or labels aggregate claims as screenshot figures. No query-intent parsing.
    """
    marker = "[[PORTFOLIO_IMAGE_TOTALS]]"
    raw = str(reply or "")
    safe = sanitize_portfolio_image_evidence(evidence)
    if not safe and not current_image:
        return raw.replace(marker, "لا يوجد إجمالي مؤكد للصورة؛ بعض الصفوف غير مقروءة أو مكررة.")
    explicit_image_cue = any(cue in raw.casefold() for cue in (
        "أرقام الصورة", "إجمالي الصورة", "إجماليات الصورة", "ملخص الصورة", "الظاهر بالصورة",
        "الظاهر في الصورة", "ظاهرة بالصورة", "image totals", "screenshot totals",
    ))
    if not (current_image or marker in raw or explicit_image_cue):
        return raw
    c = safe["calculations"] if safe else None
    def fmt(value: Any) -> str:
        return f"{Decimal(value):,.2f}" if value is not None else "غير مكتمل"
    unit = c.get("currency") or "العملة غير مثبتة" if c else ""
    coverage = c["coverage"] if c else {}
    heading = (
        "**حساب لقطة الصورة من القيم المقروءة (ليس سعراً حالياً أو مراكز مسجلة)**\n"
        f"- القيمة السوقية: {fmt(c['total_value'])} ({unit})؛ تغطية {coverage['value_rows']}/{coverage['positions']}.\n"
        f"- مجموع الأرباح: {fmt(c['winning_pnl'])} ({c['gainers']} مركز رابح)، "
        f"مجموع الخسائر: {fmt(c['losing_pnl'])} ({c['losers']} مركز خاسر).\n"
        f"- صافي الربح/الخسارة: {fmt(c['total_pnl'])}؛ تغطية {coverage['pnl_rows']}/{coverage['positions']}.\n"
        f"- التكلفة الظاهرة: {fmt(c['total_cost'])}."
    ) if c else "**لا يوجد إجمالي مؤكد للصورة**: بعض الصفوف غير مقروءة أو مكررة؛ سأعرض التحليل المتاح دون اختلاق مجموع."
    if c and c.get("loss_share_pct_by_symbol"):
        heading += "\n- توزيع الخسائر الظاهرة: " + "، ".join(
            f"{symbol}: {pct}%" for symbol, pct in c["loss_share_pct_by_symbol"].items()) + "."
    # This is a fact validator on labeled output, not an intent classifier: remove
    # competing aggregate statements for this screenshot, preserve stock analyses.
    prefixes = (
        "إجمالي القيم السوقية", "إجمالي القيمة السوقية", "إجمالي الربح/الخسارة",
        "إجمالي الربح والخسارة", "صافي الربح/الخسارة", "صافي الربح والخسارة",
        "إجمالي الأرباح", "إجمالي الخسائر", "إجمالي التكلفة:", "إجمالي القيمة:",
        "الرابحون:", "الخاسرون:",
        "أرقام الصورة:", "إجمالي الصورة:", "total market value", "net profit/loss",
        "total profit/loss", "total gains", "total losses",
    )
    retained = []
    for line in raw.splitlines():
        line = line.replace(marker, "")
        normalized = line.lstrip(" -*#0123456789.)").replace("**", "").casefold()
        live_value = any(cue in normalized for cue in ("السوق الحالية", "الأسعار الحالية", "آخر إغلاق", "المحفظة المسجلة"))
        is_aggregate = normalized.startswith(prefixes)
        if is_aggregate and not live_value:
            continue
        retained.append(line)
    body = "\n".join(retained).strip()
    return heading + ("\n\n" + body if body else "")
