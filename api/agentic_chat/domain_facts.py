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
            "؛ ".join(
                note for key, note in (
                    ("net_income_vs_eps", "إشارة صافي الربح تختلف عن إشارة ربحية السهم EPS"),
                    ("net_income_revenue_vs_reported_margin", "الهامش المحسوب من صافي الربح والإيرادات يختلف عن الهامش المعلن"),
                ) if key in conflicts
            ) + ". الفترات وأساس القوائم غير مؤكدة؛ اعرض القيم منفصلة ولا تجزم بربحية أو خسارة الشركة حالياً."
            if conflicts else None
        ),
    }


# Each recorded holding belongs to exactly one group. Watchlist items are excluded
# by the caller; coincident prices, invalid data and corporate-action ambiguity
# are never silently assigned to a directional group.
def portfolio_ma_buckets(positions: List[Dict[str, Any]]) -> Dict[str, Any]:
    labels = {
        "above_both": "فوق EMA50 وEMA200",
        "above50_below200": "فوق EMA50 وتحت EMA200",
        "below50_above200": "تحت EMA50 وفوق EMA200",
        "below_both": "تحت EMA50 وEMA200",
        "at_boundary": "عند أحد المتوسطين",
        "unknown": "غير قابل للتصنيف من البيانات المتاحة",
    }
    groups = {key: [] for key in labels}
    dates = set()
    for p in positions:
        price, e50, e200 = map(_to_float, (p.get("last_price", p.get("close")), p.get("ema_50"), p.get("ema_200")))
        day = str(p.get("price_as_of") or p.get("date") or "")[:10]
        ind_day = str(p.get("ema_as_of") or p.get("date") or "")[:10]
        if day:
            dates.add(day)
        if (any(n is None or n <= 0 for n in (price, e50, e200))
                or p.get("indicator_price_basis_verified") is False
                or p.get("profit_comparable") is False
                or not day or not ind_day or day != ind_day):
            key = "unknown"
        elif price == e50 or price == e200:
            key = "at_boundary"
        elif price > e50:
            key = "above_both" if price > e200 else "above50_below200"
        else:
            key = "below50_above200" if price > e200 else "below_both"
        groups[key].append(str(p.get("symbol") or "غير معروف"))
    buckets = {key: {"count": len(syms), "symbols": syms} for key, syms in groups.items()}
    lines = [f"{labels[k]}: {len(v)}" + (f" ({'، '.join(v)})" if v else "")
             for k, v in groups.items()]
    return {
        "positions_count": len(positions), "buckets": buckets,
        "price_dates": sorted(dates),
        "summary_ar": f"توزيع مراكز المحفظة المسجلة ({len(positions)} مركزاً): " + "؛ ".join(lines)
            + ". مقارنة أحدث سعر وكل متوسط من نفس تاريخ القراءة لكل مركز؛ ليست بالضرورة لقطة لحظية موحدة.",
    }


def technical_scan_scope(rows: List[Dict[str, Any]] | int, results: List[Dict[str, Any]],
                         preset: str, sharia_only: bool) -> Dict[str, Any]:
    candidate_count = rows if isinstance(rows, int) else len(rows)
    dates = sorted({str(r["date"])[:10] for r in results if r.get("date")})
    return {
        "preset": preset, "sharia_requested": sharia_only,
        "candidate_rows": candidate_count, "returned_stocks": len(results), "dates": dates,
        "whole_market_verified": False,
        "note_ar": f"نتائج مسح محدد ({len(results)} سهم معروض من {candidate_count} صف مرشح)، "
            "وليست تعداداً كاملاً للسوق أو ترتيباً لكل أسهمه أو تجميعاً قطاعياً. "
            "تُراعى الفلاتر وتواريخ كل قراءة؛ لا يستنتج من غياب السهم أنها لم تحقق الشرط.",
    }


def sector_volume_snapshot(rows: List[Dict[str, Any]], date: str) -> Optional[Dict[str, Any]]:
    """Rank reported positive share volume in ONE atomic captured cohort, never net flows."""
    if not rows:
        return None
    latest = max((str(r.get("captured_at") or "") for r in rows), default="")
    if not latest or latest[:10] != str(date)[:10]:
        return None
    cohort = [r for r in rows if r.get("captured_at") == latest]
    # Daily producer inserts an entire <=500-row batch. Fail closed on a
    # truncated, duplicated or otherwise ambiguous latest timestamp.
    symbols = [str(r.get("symbol") or "").strip().upper() for r in cohort]
    if len(cohort) > 500 or not all(symbols) or len(set(symbols)) != len(symbols):
        return None
    totals: Dict[str, float] = {}
    positive, unclassified = 0, 0
    for row in cohort:
        vol = _to_float(row.get("volume"))
        if vol is None or vol <= 0:
            continue
        positive += 1
        sector = str(row.get("sector") or "").strip()
        if not sector or sector.casefold() in {"speculative sector", "unknown", "n/a", "none", "-", "غير مصنف"}:
            unclassified += 1
            continue
        totals[sector] = totals.get(sector, 0.0) + vol
    if not totals:
        return None
    ranked = sorted(totals.items(), key=lambda p: (-p[1],p[0]))
    maximum = ranked[0][1]
    leaders = [name for name, vol in ranked if vol == maximum]
    return {
        "captured_at": latest, "observed_symbols": len(cohort), "positive_volume_symbols": positive,
        "unclassified_positive_volume_symbols": unclassified, "whole_market_verified": False,
        "metric": "reported_share_volume",
        "leaders": leaders, "leader_volume": maximum,
        "top_sectors": [{"sector": name, "reported_share_volume": vol} for name, vol in ranked[:5]],
        "note_ar": "ترتيب بالكمية المتداولة المسجلة (عدد الوحدات لا قيمة التداول ولا تدفق سيولة)، "
            f"ضمن لقطة القطاعات {latest} فقط: {len(cohort)} رمزاً، {positive} بحجم موجب، "
            f"{unclassified} منها دون قطاع موثق؛ بيانات المصدر قد تكون غير مكتملة وليست تغطية سوق كاملة.",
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
