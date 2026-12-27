"""
api/agentic_chat/deterministic_calc.py
=======================================

محرك الحسابات المحددة (Deterministic Calculation Engine) للشات بوت.

فلسفة التصميم:
- كل عملية حسابية مالية تُجرى هنا بلغة بايثون، وليس بواسطة LLM.
- LLM encarg只 بالتنسيق والشرح، لا بالحساب.
- كل دالة ترجع نتيجة حتمية يمكن التحقق منها رياضياً.
- إذا كانت المدخلات ناقصة أو غير صالحة، تُرجع None مع رمز خطأ واضح، بدلاً من تخمين.

الوحدات المدعومة:
1. حساب وقف الخسارة (stop loss) من سعر الدخول والنسبة
2. حساب حجم المركز (position size) من الكاش المتاح والنسبة المئوية
3. مطابقة الميزانية (budget reconciliation): رأس المال = مشتريات + كاش غير مستثمر
4. حساب الربح/الخسارة المحققة والورقية (P&L)
5. تحديد تسمية RSI الحتمية (<30 تشبع بيعي، >70 تشبع شرائي، 30-70 قوة/ضعف نسبي)
6. التحقق من تطابق رمز العائد مع رمز الطلب (symbol-result binding)
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, DecimalException, ROUND_HALF_UP
from math import isfinite
from typing import Any, Dict, Optional, Tuple

__all__ = [
    "CalcError",
    "CalcResult",
    "calculate_stop_loss",
    "calculate_position_size",
    "calculate_budget_reconciliation",
    "calculate_pnl",
    "determine_rsi_label",
    "validate_symbol_returned",
    "format_currency",
]


class CalcError(ValueError):
    """تُرفع عندما تكون المدخلات غير صالحة للحساب الحتمي."""


@dataclass(frozen=True)
class CalcResult:
    """نتيجة حساب حتمية مع رمز حالة وتفاصيل."""
    ok: bool
    value: Any = None
    error: Optional[str] = None
    details: Optional[Dict[str, Any]] = None

    @classmethod
    def success(cls, value: Any, details: Optional[Dict[str, Any]] = None) -> "CalcResult":
        return cls(ok=True, value=value, details=details)

    @classmethod
    def failure(cls, error: str) -> "CalcResult":
        return cls(ok=False, error=error)


def _to_float(value: Any, field_name: str) -> Optional[float]:
    """تحويل القيمة إلى عدد عشري، أو إرجاع None إذا لم تكن صالحة."""
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_int(value: Any, field_name: str) -> Optional[int]:
    """تحويل القيمة إلى عدد صحيح، أو إرجاع None إذا لم تكن صالحة."""
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def format_currency(value: Optional[float], currency: str = "ج.م", decimals: int = 2) -> str:
    """تنسيق قيمة مالية بعملة محددة."""
    if value is None:
        return "غير متاح"
    try:
        val = float(value)
    except (TypeError, ValueError):
        return "غير متاح"
    sign = "−" if val < 0 else ""
    return f"{sign}{abs(val):,.{decimals}f} {currency}"


# ════════════════════════════════════════════════════════════════════════════
# 1. حساب وقف الخسارة (Stop Loss)
# ════════════════════════════════════════════════════════════════════════════

def calculate_stop_loss(
    entry_price: Any,
    stop_pct: Any,
    currency: str = "ج.م",
) -> CalcResult:
    """
    حساب سعر وقف الخسارة حتمياً.

    الصيغة: stop_loss = entry_price × (1 − stop_pct / 100)

    المدخلات:
    - entry_price: سعر الدخول
    - stop_pct: نسبة وقف الخسارة (مثال: 5 تعني 5%)
    - currency: عملة السهم

    المخرج: سعر الوقف المحسوب حتمياً.
    """
    entry = _to_float(entry_price, "entry_price")
    pct = _to_float(stop_pct, "stop_pct")
    if entry is None or entry <= 0:
        return CalcResult.failure("سعر الدخول غير صالح أو يساوي صفر")
    if pct is None or pct <= 0 or pct >= 100:
        return CalcResult.failure("نسبة وقف الخسارة يجب أن تكون بين 0 و 100")

    stop_loss = entry * (1.0 - pct / 100.0)
    loss_per_share = entry - stop_loss
    return CalcResult.success(
        value=round(stop_loss, 4),
        details={
            "entry_price": round(entry, 4),
            "stop_pct": round(pct, 2),
            "stop_loss": round(stop_loss, 4),
            "loss_per_share": round(loss_per_share, 4),
            "currency": currency,
        },
    )


# ════════════════════════════════════════════════════════════════════════════
# 2. حساب حجم المركز (Position Size)
# ════════════════════════════════════════════════════════════════════════════

def calculate_position_size(
    cash_available: Any,
    price_per_share: Any,
    max_risk_pct: Any,
    currency: str = "ج.م",
    *,
    fee_rate: Any = 0,
) -> CalcResult:
    """
    حساب عدد الأسهم القصوى التي يمكن شراؤها من الكاش المتاح.

    أكبر كمية تغطي الميزانية قيمتها وعمولتها بعد التقريب لأقرب قرش.
    fee_rate نسبة عشرية (مثلاً 0.0018).
    الحد الأقصى للنسبة: max_risk_pct من الكاش المتاح.

    المدخلات:
    - cash_available: الكاش المتاح
    - price_per_share: سعر السهم
    - max_risk_pct: النسبة القصوى من الكاش المخصصة لهذا السهم (0-100)

    المخرج: عدد الأسهم والقيمة الإجمالية.
    """
    try:
        cash, price, pct, rate = (
            Decimal(str(x)) for x in (cash_available, price_per_share, max_risk_pct, fee_rate)
        )
    except (DecimalException, ValueError):
        return CalcResult.failure("مدخلات حساب الكمية غير صالحة")
    if not cash.is_finite() or cash <= 0:
        return CalcResult.failure("الكاش المتاح غير صالح أو يساوي صفر")
    if not price.is_finite() or price <= 0 or not isfinite(float(price)):
        return CalcResult.failure("سعر السهم غير صالح أو يساوي صفر")
    if not pct.is_finite() or pct <= 0 or pct > 100:
        return CalcResult.failure("النسبة يجب أن تكون بين 0 و 100")
    if not rate.is_finite() or rate < 0 or rate > 1:
        return CalcResult.failure("نسبة العمولة غير صالحة")

    cent = Decimal("0.01")

    def order_cost(qty: int) -> Tuple[Decimal, Decimal, Decimal]:
        gross = (price * qty).quantize(cent, rounding=ROUND_HALF_UP)
        fee = (gross * rate).quantize(cent, rounding=ROUND_HALF_UP)
        return gross, fee, gross + fee

    try:
        max_invest = cash * pct / 100
        # Find the largest affordable order using the same rounded fee as the receipt.
        # Never increase the budget by an epsilon to compensate for float errors.
        low, high = 0, int(max_invest // price)
        while low < high:
            mid = (low + high + 1) // 2
            if order_cost(mid)[2] <= max_invest:
                low = mid
            else:
                high = mid - 1
        shares = low
        total_value, fees, total_cost = order_cost(shares)
        remaining_cash = (cash - total_cost).quantize(cent, rounding=ROUND_HALF_UP)
        quoted_price = price.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    except DecimalException:
        return CalcResult.failure("القيمة خارج نطاق حساب الكمية")

    return CalcResult.success(
        value=shares,
        details={
            "cash_available": float(round(cash, 2)),
            "price_per_share": float(quoted_price),
            "max_risk_pct": float(round(pct, 2)),
            "max_investment": float(round(max_invest, 2)),
            "shares": shares,
            "total_value": float(total_value),
            "estimated_fees": float(fees),
            "total_cost": float(total_cost),
            "remaining_cash": float(remaining_cash),
            "currency": currency,
        },
    )


# ════════════════════════════════════════════════════════════════════════════
# 3. مطابقة الميزانية (Budget Reconciliation)
# ════════════════════════════════════════════════════════════════════════════

def calculate_budget_reconciliation(
    capital: Any,
    buy_value: Any,
    sell_value: Any = 0,
    fees: Any = 0,
    currency: str = "ج.م",
) -> CalcResult:
    """
    مطابقة الميزانية حتمياً.

    الصيغة: capital + sell_value = buy_value + leftover_cash + fees
    أو: leftover_cash = capital + sell_value − buy_value − fees
    cash_after_fees = leftover_cash

    المدخلات:
    - capital: رأس المال المتاح
    - buy_value: قيمة المشتريات
    - sell_value: قيمة المبيعات (افتراضي 0)
    - fees: العمولة التقديرية (افتراضي 0)

    المخرج: الكاش غير المستثمر، الكاش بعد العمولة، ومطابقة الميزانية.
    """
    cap = _to_float(capital, "capital")
    buy = _to_float(buy_value, "buy_value")
    sell = _to_float(sell_value, "sell_value") if sell_value is not None else 0.0
    fee = _to_float(fees, "fees") if fees is not None else 0.0

    if cap is None or not isfinite(cap) or cap < 0:
        return CalcResult.failure("رأس المال غير صالح")
    if buy is None or not isfinite(buy) or buy < 0:
        return CalcResult.failure("قيمة المشتريات غير صالحة")
    if sell is None or not isfinite(sell) or sell < 0:
        return CalcResult.failure("قيمة المبيعات غير صالحة")
    if fee is None or not isfinite(fee) or fee < 0:
        return CalcResult.failure("العمولة غير صالحة")

    leftover_cash = cap + sell - buy - fee
    # leftover_cash already deducts fees.
    cash_after_fees = leftover_cash
    budget_match = abs((cap + sell) - (buy + leftover_cash + fee)) < 0.01

    return CalcResult.success(
        value=round(leftover_cash, 2),
        details={
            "capital": round(cap, 2),
            "buy_value": round(buy, 2),
            "sell_value": round(sell, 2),
            "fees": round(fee, 2),
            "leftover_cash": round(leftover_cash, 2),
            "cash_after_fees": round(cash_after_fees, 2),
            "budget_match": budget_match,
            "currency": currency,
            "reconciliation_ar": (
                f"مطابقة الميزانية حتمياً: رأس المال {round(cap, 2):,.2f} + مبيعات {round(sell, 2):,.2f} = "
                f"مشتريات {round(buy, 2):,.2f} + كاش غير مستثمر {round(leftover_cash, 2):,.2f} + عمولة {round(fee, 2):,.2f}"
            ),
        },
    )


# ════════════════════════════════════════════════════════════════════════════
# 4. حساب الربح/الخسارة (P&L)
# ════════════════════════════════════════════════════════════════════════════

def calculate_pnl(
    entry_price: Any,
    current_price: Any,
    quantity: Any,
    currency: str = "ج.م",
) -> CalcResult:
    """
    حساب الربح/الخسارة حتمياً.

    الصيغة: pnl = (current_price − entry_price) × quantity
    pnl_pct = (current_price − entry_price) / entry_price × 100

    المخرج: قيمة الربح/الخسارة والنسبة المئوية.
    """
    entry = _to_float(entry_price, "entry_price")
    current = _to_float(current_price, "current_price")
    qty = _to_int(quantity, "quantity")

    if entry is None or entry <= 0:
        return CalcResult.failure("سعر الدخول غير صالح")
    if current is None or current < 0:
        return CalcResult.failure("السعر الحالي غير صالح")
    if qty is None or qty <= 0:
        return CalcResult.failure("الكمية غير صالحة")

    pnl = (current - entry) * qty
    pnl_pct = ((current - entry) / entry) * 100.0

    return CalcResult.success(
        value=round(pnl, 2),
        details={
            "entry_price": round(entry, 4),
            "current_price": round(current, 4),
            "quantity": qty,
            "pnl": round(pnl, 2),
            "pnl_pct": round(pnl_pct, 2),
            "is_profit": pnl > 0,
            "currency": currency,
        },
    )


# ════════════════════════════════════════════════════════════════════════════
# 5. تحديد تسمية RSI حتمياً
# ════════════════════════════════════════════════════════════════════════════

def determine_rsi_label(rsi_value: Any) -> CalcResult:
    """
    تحديد تسمية RSI حتمياً بناءً على القيمة العددية.

    القواعد:
    - RSI < 30: تشبع بيعي
    - RSI > 70: تشبع شرائي
    - 30 ≤ RSI ≤ 70: قوة/ضعف نسبي (ليس تشبع)

    المخرج: التسمية الحتمية بالعربية.
    """
    rsi = _to_float(rsi_value, "rsi_value")
    if rsi is None or rsi < 0 or rsi > 100:
        return CalcResult.failure("قيمة RSI غير صالحة (يجب أن تكون بين 0 و 100)")

    if rsi < 30:
        label = "تشبع بيعي"
    elif rsi > 70:
        label = "تشبع شرائي"
    else:
        label = "قوة/ضعف نسبي"

    return CalcResult.success(
        value=label,
        details={
            "rsi": round(rsi, 2),
            "label": label,
            "is_extreme": rsi < 30 or rsi > 70,
        },
    )


# ════════════════════════════════════════════════════════════════════════════
# 6. التحقق من تطابق رمز العائد مع رمز الطلب
# ════════════════════════════════════════════════════════════════════════════

def validate_symbol_returned(
    requested_symbols: list[str],
    returned_symbols: list[str],
) -> Tuple[bool, Optional[str]]:
    """
    التحقق من أن الرموز المرجعة تطابق الرموز المطلوبة.

    العائد: (is_valid, error_message)
    - إذا كان هناك تطابق جزئي أو كلي: (True, None)
    - إذا كان هناك تضارب كامل: (False, رسالة خطأ)
    """
    req_set = {str(s).strip().upper() for s in (requested_symbols or []) if s}
    ret_set = {str(s).strip().upper() for s in (returned_symbols or []) if s}

    if not req_set:
        return True, None
    if not ret_set:
        return False, "لم تُرجع أي بيانات للأسهم المطلوبة"
    if not (ret_set & req_set):
        return False, (
            f"تضارب في الرموز: طُلب {'/'.join(sorted(req_set))} "
            f"ولكن البيانات المسترجعة تخص {'/'.join(sorted(ret_set))}"
        )
    return True, None
