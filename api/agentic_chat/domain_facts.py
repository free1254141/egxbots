"""
api/agentic_chat/domain_facts.py
Single Canonical Domain Truth for ARTORO AI Chat & Scheduled Automations.

Shared, pure, zero-I/O helpers eliminating recurring cross-module drift:
1. Profitability classification (`classify_company_profitability`): never conflates
   a low fundamental score on a profitable company with a loss-making company.
2. Corporate split-adjusted EMA resolution (`resolve_effective_emas`): keeps already
   split-adjusted DB EMAs (e.g. ORHD) intact while still rebasing truly unadjusted pre-split EMAs.
3. Deterministic price-level sequence formatting (`format_ordered_levels_ar`): sorts downside
   levels strictly descending (`S1 > Stop > S2`) and upside hurdles strictly ascending.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Dict, List, Optional, Tuple


def _to_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
        return num if math.isfinite(num) else None
    except (TypeError, ValueError):
        return None


def profitability_basis(net_income: Any, revenue: Any, eps: Any, margin_pct: Any) -> Dict[str, Any]:
    """Report contradictory provider facts without asserting a common reporting period."""
    ni, rev, eps_f, margin = map(_to_float, (net_income, revenue, eps, margin_pct))
    implied = ni / rev * 100 if ni is not None and rev is not None and rev > 0 else None
    conflicts = []
    if ni is not None and eps_f is not None and ni * eps_f < 0:
        conflicts.append("net_income_vs_eps")
    if implied is not None and margin is not None and abs(implied - margin) > 2:
        conflicts.append("net_income_revenue_vs_reported_margin")
    return {
        "implied_net_margin_pct": round(implied, 4) if implied is not None else None,
        "conflicts": conflicts,
        "status": "conflicting" if conflicts else "no_detected_conflict",
        "note_ar": (
            "صافي الربح والإيرادات يعطيان هامشاً حسابياً مختلفاً عن الهامش المعلن أو إشارة EPS. "
            "الفترات وأساس القوائم غير مؤكدة؛ اعرض القيم منفصلة ولا تجزم بربحية أو خسارة الشركة حالياً."
            if conflicts else None
        ),
    }


def long_trade_math(entry: Any, target: Any, stop: Any) -> Dict[str, Any]:
    """Long scenario arithmetic, explicitly tied to entry rather than support."""
    e, t, s = map(_to_float, (entry, target, stop))
    if e is None or t is None or s is None or not (0 < s < e < t):
        return {"status": "invalid", "reason": "requires_0_lt_stop_lt_entry_lt_target"}
    return {"status": "success", "entry": e, "target": t, "stop": s,
            "risk_pct": round((e-s)/e*100, 2), "reward_pct": round((t-e)/e*100, 2),
            "reward_to_risk": round((t-e)/(e-s), 2)}


def cash_target_amount(equity: Any, cash: Any, percentage: Any) -> Dict[str, Any]:
    e, c, p = map(_to_float, (equity, cash, percentage))
    if e is None or c is None or p is None or e <= 0 or c < 0 or not 0 <= p <= 100:
        return {"status": "invalid"}
    target = round(e*p/100, 2)
    return {"status": "success", "equity": e, "cash": c, "target_pct": p,
            "target_cash": target, "additional_cash_required": round(max(0, target-c),2),
            "indicative_only": True}


@dataclass(frozen=True)
class ProfitabilityClassification:
    is_loss_making: bool
    is_low_score: bool
    is_profitable_low_score: bool
    label_ar: str
    automation_badge_ar: Optional[str]


def classify_company_profitability(
    fund_score: Any = None,
    eps: Any = None,
    net_income: Any = None,
    roe: Any = None,
    revenue: Any = None,
    margin_pct: Any = None,
) -> ProfitabilityClassification:
    """
    Distinguish genuinely loss-making companies (EPS < 0 or net_income < 0) from
    profitable companies that merely carry a low fundamental score (< 40/100).
    """
    fs_f = _to_float(fund_score)
    eps_f = _to_float(eps)
    ni_f = _to_float(net_income)
    roe_f = _to_float(roe)

    is_loss_making = bool(
        (eps_f is not None and eps_f < 0)
        or (ni_f is not None and ni_f < 0)
        or (eps_f is None and ni_f is None and roe_f is not None and roe_f < 0)
    )
    is_low_score = bool(fs_f is not None and fs_f < 40.0)
    is_profitable_low_score = bool((not is_loss_making) and is_low_score)

    basis = profitability_basis(net_income, revenue, eps, margin_pct)
    if basis["conflicts"]:
        return ProfitabilityClassification(
            is_loss_making=is_loss_making, is_low_score=is_low_score,
            is_profitable_low_score=False,
            label_ar="بيانات ربحية غير متسقة — لا يمكن الجزم",
            automation_badge_ar=basis["note_ar"],
        )

    if is_loss_making:
        fs_txt = f"{fs_f:.1f}/100" if fs_f is not None else "ضعيف"
        return ProfitabilityClassification(
            is_loss_making=True,
            is_low_score=is_low_score,
            is_profitable_low_score=False,
            label_ar="شركة خاسرة حالياً",
            automation_badge_ar=f"⚠️ تحذير مالي: شركة خاسرة حالياً (EPS سلبي | التقييم المالي {fs_txt})",
        )

    if is_low_score:
        profit_note = (
            "شركة رابحة بربحية سهم موجبة"
            if (eps_f is not None and eps_f > 0)
            else "بدون خسارة صافية مسجلة"
        )
        return ProfitabilityClassification(
            is_loss_making=False,
            is_low_score=True,
            is_profitable_low_score=True,
            label_ar=f"تقييم مالي منخفض ({profit_note})",
            automation_badge_ar=f"⚠️ ملاحظة مالية: تقييم مالي منخفض ({fs_f:.1f}/100 — {profit_note})",
        )

    return ProfitabilityClassification(
        is_loss_making=False,
        is_low_score=False,
        is_profitable_low_score=False,
        label_ar="ربحية مستقرة",
        automation_badge_ar=None,
    )


def resolve_effective_emas(
    desc_rows: List[Dict[str, Any]],
    ema_50: Optional[float],
    ema_200: Optional[float],
    close: Optional[float],
) -> Tuple[Optional[float], Optional[float], Optional[float], bool]:
    """Detect unadjusted overnight corporate splits (<0.45x) and rebase stale DB EMAs without clobbering already-adjusted DB EMAs."""
    if not close or close <= 0 or not desc_rows:
        return ema_50, ema_200, None, False
    asc_closes = [
        float(r["close"])
        for r in reversed(list(desc_rows))
        if isinstance(r, dict) and r.get("close") and float(r["close"]) > 0
    ]
    if len(asc_closes) < 5:
        return ema_50, ema_200, None, False

    split_factor = 1.0
    had_split_jump = False
    for idx_c in range(1, len(asc_closes)):
        prev_v = asc_closes[idx_c - 1]
        cur_v = asc_closes[idx_c]
        if prev_v > 0 and cur_v / prev_v < 0.45:
            sp_ratio = cur_v / prev_v
            asc_closes[:idx_c] = [c * sp_ratio for c in asc_closes[:idx_c]]
            split_factor *= sp_ratio
            had_split_jump = True

    out_split_factor: Optional[float] = (
        round(split_factor, 4) if (had_split_jump and split_factor < 0.45) else None
    )
    recent_25 = asc_closes[-25:]
    max_25 = max(recent_25) if recent_25 else close
    stale_ema = bool(
        (ema_50 and max_25 > 0 and ema_50 > max_25 * 1.85)
        or (ema_200 and max_25 > 0 and ema_200 > max_25 * 1.85)
    )
    db_ema_unadjusted = bool(
        (ema_50 is None and ema_200 is None)
        or (ema_50 and max_25 > 0 and ema_50 > max_25 * 1.10)
        or (ema_200 and max_25 > 0 and ema_200 > max_25 * 1.10)
    )
    if ((had_split_jump and db_ema_unadjusted) or stale_ema) and len(asc_closes) >= 20:
        def _ewm_span(vals: List[float], span: int) -> float:
            alpha = 2.0 / (span + 1.0)
            cur = vals[0]
            for v_c in vals[1:]:
                cur = alpha * v_c + (1.0 - alpha) * cur
            return round(cur, 4)

        return _ewm_span(asc_closes, 50), _ewm_span(asc_closes, 200), out_split_factor, True
    return ema_50, ema_200, out_split_factor, False


def _fmt_price(val: float) -> str:
    return f"{val:.4f}".rstrip("0").rstrip(".")


def format_ordered_levels_ar(
    close: Optional[float],
    *,
    support_1: Optional[float] = None,
    stop_loss: Optional[float] = None,
    support_2: Optional[float] = None,
    resistance_1: Optional[float] = None,
    resistance_2: Optional[float] = None,
    ema_50: Optional[float] = None,
    ema_200: Optional[float] = None,
    tactical_support: Optional[float] = None,
    tactical_stop_loss: Optional[float] = None,
) -> Dict[str, str]:
    """
    Build deterministically ordered Arabic downside/upside price sequences and collective
    EMA relationship text so LLM outputs do not invert stops vs supports or EMAs vs resistances.
    """
    c_val = _to_float(close)
    if not c_val or c_val <= 0:
        return {}

    out: Dict[str, str] = {}

    # 1. Downside levels strictly below close -> strictly descending (highest first)
    downside_candidates: List[Tuple[str, float]] = []
    for label, raw in (
        ("الدعم العملي", tactical_support),
        ("وقف الخسارة العملي", tactical_stop_loss),
        ("الدعم الأول", support_1),
        ("وقف الخسارة", stop_loss),
        ("الدعم الثاني", support_2),
    ):
        lv = _to_float(raw)
        if lv is not None and 0 < lv < c_val:
            downside_candidates.append((label, lv))

    downside_dedup: List[Tuple[str, float]] = []
    for label, lv in sorted(downside_candidates, key=lambda x: x[1], reverse=True):
        if any(abs(lv - prev_v) < 0.0005 for _, prev_v in downside_dedup):
            continue
        downside_dedup.append((label, lv))

    if downside_dedup:
        joined_down = " ← ".join(f"{lbl} {_fmt_price(lv)}" for lbl, lv in downside_dedup)
        out["downside_sequence_ar"] = f"ترتيب الكسر الهابط (تنازلياً): {joined_down}"

    # 2. Upside hurdles strictly above close -> strictly ascending (lowest first)
    upside_candidates: List[Tuple[str, float]] = []
    for label, raw in (
        ("EMA50", ema_50),
        ("EMA200", ema_200),
        ("المقاومة الأولى", resistance_1),
        ("المقاومة الثانية", resistance_2),
    ):
        lv = _to_float(raw)
        if lv is not None and lv > c_val:
            upside_candidates.append((label, lv))

    upside_dedup: List[Tuple[str, float]] = []
    for label, lv in sorted(upside_candidates, key=lambda x: x[1]):
        if any(abs(lv - prev_v) < 0.0005 for _, prev_v in upside_dedup):
            continue
        upside_dedup.append((label, lv))

    if upside_dedup:
        joined_up = " ← ".join(f"{lbl} ({_fmt_price(lv)})" for lbl, lv in upside_dedup)
        out["upside_sequence_ar"] = f"ترتيب العقبات الصاعدة (تصاعدياً): {joined_up}"

    # 3. Collective EMA directional summary (prevents 'تحت السعر' vs 'فوق السعر' inversion)
    e50_f = _to_float(ema_50)
    e200_f = _to_float(ema_200)
    if e50_f and e200_f:
        if c_val < e50_f and c_val < e200_f:
            out["ema_collective_position_ar"] = (
                f"السعر أسفل المتوسطات الرئيسية (EMA50 عند {_fmt_price(e50_f)} وEMA200 عند {_fmt_price(e200_f)} فوق السعر)"
            )
        elif c_val >= e50_f and c_val >= e200_f:
            out["ema_collective_position_ar"] = (
                f"السعر أعلى المتوسطات الرئيسية (EMA50 عند {_fmt_price(e50_f)} وEMA200 عند {_fmt_price(e200_f)} تحت السعر)"
            )
        else:
            p50 = "تحت السعر" if c_val >= e50_f else "فوق السعر"
            p200 = "تحت السعر" if c_val >= e200_f else "فوق السعر"
            out["ema_collective_position_ar"] = (
                f"موقع مختلط: EMA50 ({_fmt_price(e50_f)}) {p50} وEMA200 ({_fmt_price(e200_f)}) {p200}"
            )

    return out
