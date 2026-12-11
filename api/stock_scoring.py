"""Deterministic EGX composite deal score (0–100), the Python twin of

``web/src/lib/ai/stock-scoring.ts::calculateStockCompositeScore``.

The web app scores a stock across five weighted axes:

1. Technical momentum / trend (30)
2. KING AI confidence (25)
3. Financial valuation: P/E and EPS (20)
4. Wyckoff accumulation + relative volume (15)
5. Sharia compliance + market depth (10)

This module exists so scheduled automations and the agentic tools can answer
«سكور شامل» with the exact same number the dashboard shows. Keep the two
implementations in lock-step; ``api/tests/test_stock_composite_score.py`` pins
the boundary behaviour.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional

__all__ = [
    "StockCompositeScore",
    "calculate_stock_composite_score",
    "normalize_king_ai_pct",
]


@dataclass(frozen=True)
class StockCompositeScore:
    total_score: int
    grade: str
    verdict_label: str
    technical_momentum: int
    king_ai_confidence: int
    financial_valuation: int
    wyckoff_accumulation: int
    sharia_and_liquidity: int
    summary_ar: str

    def as_dict(self) -> Dict[str, Any]:
        return {
            "composite_score": self.total_score,
            "composite_grade": self.grade,
            "composite_verdict": self.verdict_label,
            "composite_breakdown": self.summary_ar,
            "composite_parts": {
                "technical": self.technical_momentum,
                "king_ai": self.king_ai_confidence,
                "valuation": self.financial_valuation,
                "wyckoff": self.wyckoff_accumulation,
                "sharia": self.sharia_and_liquidity,
            },
        }


def _num(value: Any) -> Optional[float]:
    """Best-effort numeric coercion; ``None`` for blanks and booleans."""
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num != num:  # NaN
        return None
    return num


def normalize_king_ai_pct(value: Any) -> Optional[float]:
    """Normalise a KING AI reading onto a 0–1 ratio (accepts 0.67, 67.2 or 6.72)."""
    num = _num(value)
    if num is None:
        return None
    if num > 1.0:
        if num <= 10.0:
            return num / 10.0
        return num / 100.0
    return num


def _grade_for(total: int) -> tuple[str, str]:
    if total >= 80:
        return "A+", "فرصة استثمارية ممتازة"
    if total >= 68:
        return "A", "إيجابي واعد للمتابعة"
    if total >= 52:
        return "B", "حيادي للمراقبة المشروطة"
    if total >= 38:
        return "C", "حذر / أداء فني ضعيف"
    return "D", "سلبي / مخاطرة مرتفعة"


def calculate_stock_composite_score(data: Mapping[str, Any]) -> StockCompositeScore:
    """Compute the 0–100 composite score from a stock snapshot mapping.

    Accepted keys intentionally match both the database columns and the web
    payload aliases (``macd_histogram``/``macd_hist``, ``r_vol``/``relative_volume``,
    ``acc_score``/``accumulation_score``, ``pe_ratio``/``trailingPE``,
    ``eps``/``trailingEps``).
    """
    close = _num(data.get("close"))
    rsi = _num(data.get("rsi_14"))
    macd = _num(data.get("macd"))
    macd_signal = _num(data.get("macd_signal"))
    ema_50 = _num(data.get("ema_50"))
    ema_200 = _num(data.get("ema_200"))
    king_ai = data.get("king_ai_score")
    acc_days = _num(data.get("consecutive_acc_days"))
    pe_ratio = _num(data.get("pe_ratio"))
    if pe_ratio is None:
        pe_ratio = _num(data.get("trailingPE"))
    eps = _num(data.get("eps"))
    if eps is None:
        eps = _num(data.get("trailingEps"))
    sharia = data.get("is_sharia_compliant")

    macd_hist = _num(data.get("macd_histogram"))
    if macd_hist is None:
        macd_hist = _num(data.get("macd_hist"))
    if macd_hist is None and macd is not None and macd_signal is not None:
        macd_hist = macd - macd_signal

    rvol = _num(data.get("r_vol"))
    if rvol is None:
        rvol = _num(data.get("relative_volume"))

    acc_score = _num(data.get("acc_score"))
    if acc_score is None:
        acc_score = _num(data.get("accumulation_score"))

    # ── 1) Technical momentum (30) ────────────────────────────────────
    tech = 0
    if close is not None and close > 0:
        if ema_50 is not None and ema_50 > 0:
            if close >= ema_50:
                tech += 8
        else:
            tech += 4
        if ema_200 is not None and ema_200 > 0:
            if close >= ema_200:
                tech += 8
        else:
            tech += 4
    else:
        tech += 8

    if rsi is not None:
        if 45 <= rsi <= 65:
            tech += 7
        elif rsi < 35:
            tech += 5
        elif rsi > 70:
            tech += 2
        else:
            tech += 4
    else:
        tech += 4

    if macd_hist is not None:
        if macd_hist > 0:
            tech += 7
        elif macd_hist >= -0.05:
            tech += 4
        else:
            tech += 1
    else:
        tech += 4
    tech = max(0, min(30, tech))

    # ── 2) KING AI confidence (25) ───────────────────────────────────
    norm_king = normalize_king_ai_pct(king_ai)
    if norm_king is None:
        king = 13
    elif norm_king >= 0.65:
        king = 25
    elif norm_king >= 0.58:
        king = 21
    elif norm_king >= 0.50:
        king = 15
    elif norm_king >= 0.42:
        king = 9
    else:
        king = 4

    # ── 3) Valuation: P/E + EPS (20) ─────────────────────────────────
    val = 0
    if pe_ratio is not None:
        if 0 < pe_ratio <= 9:
            val += 10
        elif 9 < pe_ratio <= 16:
            val += 7
        elif 16 < pe_ratio <= 25:
            val += 4
        else:
            val += 1
    else:
        val += 5
    if eps is not None:
        if eps > 0:
            val += 10
    else:
        val += 5
    val = max(0, min(20, val))

    # ── 4) Wyckoff accumulation + relative volume (15) ───────────────
    wyck = 0
    if acc_score is not None:
        if acc_score >= 80:
            wyck += 8
        elif acc_score >= 60:
            wyck += 6
        elif acc_score >= 40:
            wyck += 4
        else:
            wyck += 2
    else:
        wyck += 4
    if acc_days is not None and acc_days >= 2:
        wyck += 2
    if rvol is not None:
        if rvol >= 2.0:
            wyck += 5
        elif rvol >= 1.2:
            wyck += 4
        elif rvol >= 0.8:
            wyck += 3
        else:
            wyck += 1
    else:
        wyck += 3
    wyck = max(0, min(15, wyck))

    # ── 5) Sharia compliance + market depth (10) ─────────────────────
    sharia_s = 4
    if sharia is True:
        sharia_s += 6
    elif sharia is None:
        sharia_s += 3
    sharia_s = max(0, min(10, sharia_s))

    total = max(0, min(100, tech + king + val + wyck + sharia_s))
    grade, verdict = _grade_for(total)

    summary = (
        f"سكور تقييم السهم الإجمالي: {total}/100 ({grade} — {verdict}). "
        f"زخم فني: {tech}/30، نموذج KING AI: {king}/25، تقييم مالي: {val}/20، "
        f"تجميع وايكوف: {wyck}/15، والتوافق الشرعي: {sharia_s}/10."
    )

    return StockCompositeScore(
        total_score=total,
        grade=grade,
        verdict_label=verdict,
        technical_momentum=tech,
        king_ai_confidence=king,
        financial_valuation=val,
        wyckoff_accumulation=wyck,
        sharia_and_liquidity=sharia_s,
        summary_ar=summary,
    )
