"""
Automated post-close daily report dispatch (runs inside the scheduled ``close`` phase).

Sends, from VERIFIED market_cache snapshots only (no hardcoded numbers):
  1. VIP Telegram channel (TELEGRAM_PRO_CHAT_ID)      - detailed report + disclosures
  2. Free Telegram channel (TELEGRAM_FREE_CHAT_ID)    - promo report + Founder offer + disclosures
  3. Active free users by email (Resend)              - promo report + Founder offer

Safety guards:
  * Toggle ``auto_dispatch_daily_reports`` in daily_job_config.json (default true).
  * Snapshot ``asOf`` must equal today's Cairo date (skips holidays / stale data).
  * Idempotent per channel per day (marker rows in ``bot_states``, email log by message_type).
  * Any failure is isolated per channel and never fails the market-data job.
"""
from __future__ import annotations

import html as _html
import json
import os
import re
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import requests

VIP_CHAT_ID = "-1003906516349"
_RLM = "\u200f"  # Right-to-left mark for clean mixed Arabic/Latin/number rendering in Telegram.
LINK_PRICING = "https://egxbots.com/pricing?plan=pro"
LINK_TECHNICAL = "https://egxbots.com/scanner/technical"
LINK_FAIR_VALUE = "https://egxbots.com/fair-value"
LINK_DIVIDENDS = "https://egxbots.com/dividends"
LINK_DISCLOSURES = "https://egxbots.com/disclosures?market=egx"
LINK_SIMILARITY = "https://egxbots.com/scanner/backtests?tab=similarity"

_CONFIG_PATH = os.path.join(os.path.dirname(__file__), "..", "daily_job_config.json")


# ────────────────────────────── helpers ──────────────────────────────
def is_enabled() -> bool:
    try:
        with open(_CONFIG_PATH, "r", encoding="utf-8") as f:
            return bool(json.load(f).get("auto_dispatch_daily_reports", True))
    except Exception:
        return True


def _cairo_today() -> str:
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Africa/Cairo")).date().isoformat()
    except Exception:
        return datetime.now(timezone.utc).date().isoformat()


def _load_snapshots(client) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    def _get(key: str) -> Dict[str, Any]:
        rows = (client.table("market_cache").select("payload")
                .eq("cache_key", key).order("computed_at", desc=True).limit(1).execute().data or [])
        return (rows[0].get("payload") if rows else {}) or {}
    return _get("signal_performance_EGX"), _get("daily_traps_snapshot")


def _load_disclosures(client, limit: int = 5) -> List[Dict[str, Any]]:
    try:
        rows = (
            client.table("egx_disclosures")
            .select("id, symbol, company_name, disclosure_type, disclosure_date, title, action_type, shares_count, sentiment, metadata, source_url")
            .order("disclosure_date", desc=True)
            .order("created_at", desc=True)
            .limit(limit)
            .execute()
            .data
            or []
        )
        return rows
    except Exception as e:
        print(f"[REPORT_DISPATCH] Failed to fetch disclosures: {e}")
        return []


def _f(v: Any, nd: int = 2) -> str:
    try:
        return f"{float(v):.{nd}f}"
    except (TypeError, ValueError):
        return "-"


def _rtl_html(html: str) -> str:
    """Prefix every non-empty line with RLM so mixed Arabic/Latin/number lines align RTL in Telegram."""
    lines = []
    for line in (html or "").split("\n"):
        if line.strip() and not line.startswith(_RLM):
            lines.append(_RLM + line)
        else:
            lines.append(line)
    return "\n".join(lines)


def _load_upcoming_dividends_with_financials(client, limit: int = 8) -> List[Dict[str, Any]]:
    """Load upcoming/pending EGX dividends from market_cache and attach deterministic financial health."""
    try:
        rows = (
            client.table("market_cache")
            .select("payload")
            .eq("cache_key", "dividends_calendar_egx")
            .order("computed_at", desc=True)
            .limit(1)
            .execute()
            .data
            or []
        )
        payload = (rows[0].get("payload") if rows else {}) or {}
        all_divs = [
            d for d in (payload.get("dividends") or [])
            if isinstance(d, dict) and d.get("status") in ("upcoming", "pending_pay")
        ]
        if not all_divs:
            return []
        picked = all_divs[:limit]
        syms = [str(d.get("symbol") or "").upper() for d in picked if d.get("symbol")]
        fund_map: Dict[str, Dict[str, Any]] = {}
        if syms:
            f_rows = (
                client.table("stock_fundamentals")
                .select("symbol,data,fund_score")
                .eq("exchange", "EGX")
                .in_("symbol", syms)
                .limit(len(syms) + 5)
                .execute()
                .data
                or []
            )
            for fr in f_rows:
                if fr.get("symbol"):
                    fund_map[str(fr["symbol"]).upper()] = fr

        from api.agentic_chat.tools_execution import _extract_rich_fundamentals

        enriched: List[Dict[str, Any]] = []
        for d in picked:
            sym = str(d.get("symbol") or "").upper()
            fr = fund_map.get(sym) or {}
            rich = _extract_rich_fundamentals(
                fr.get("data") or {},
                fund_score=fr.get("fund_score"),
                close_price=d.get("close_price"),
                name=d.get("name_en") or d.get("name_ar") or sym,
            )
            diag = rich.get("fundamental_diagnosis") if isinstance(rich.get("fundamental_diagnosis"), dict) else {}
            enriched.append({
                **d,
                "verdict_ar": diag.get("verdict_ar") or "🟡 بيانات مالية قيد الاستكمال",
                "pe_ratio": rich.get("pe_ratio"),
                "roe_pct": rich.get("roe_pct"),
                "net_margin_pct": rich.get("net_margin_pct"),
                "debt_to_equity": rich.get("debt_to_equity"),
                "fund_score": rich.get("fund_score"),
            })
        return enriched
    except Exception as e:
        print(f"[REPORT_DISPATCH] Failed to load upcoming dividends: {e}")
        return []


def _dividends_lines(s: Dict[str, Any], limit: int = 6, detailed: bool = True) -> str:
    divs = s.get("dividends") or []
    if not divs:
        return "• لا توجد توزيعات كوبونات قادمة مسجلة حالياً."
    lines: List[str] = []
    for d in divs[:limit]:
        sym = _html.escape(str(d.get("symbol") or ""), quote=False)
        name_ar = _html.escape(str(d.get("name_ar") or sym), quote=False)
        amt = float(d.get("amount") or 0)
        amt_str = f"{amt:.3f}" if amt < 1 else f"{amt:.2f}"
        curr = _html.escape(str(d.get("currency_ar") or "ج.م"), quote=False)
        yld = d.get("yield_pct")
        yld_txt = f" (عائد <b>{float(yld):.2f}%</b>)" if yld is not None else ""
        ex_dt = _html.escape(str(d.get("ex_date") or "-"), quote=False)
        pay_dt = _html.escape(str(d.get("pay_date") or "يُعلن قريباً"), quote=False)
        verdict = _html.escape(str(d.get("verdict_ar") or "🟡 متوازن"), quote=False)
        short_verdict = verdict.split("—")[0].strip()

        if detailed:
            metrics_parts: List[str] = []
            if d.get("pe_ratio") is not None:
                metrics_parts.append(f"مكرر الربحية: {float(d['pe_ratio']):.1f}x")
            if d.get("roe_pct") is not None:
                metrics_parts.append(f"العائد على حقوق الملكية: {float(d['roe_pct']):.1f}%")
            if d.get("fund_score") is not None:
                metrics_parts.append(f"التقييم المالي: {int(round(float(d['fund_score'])))}/100")
            m_block = ("\n" + " | ".join(metrics_parts)) if metrics_parts else ""
            lines.append(
                f"<blockquote>💵 <b>{sym} — {name_ar}</b>\n"
                f"الكوبون: <b>{amt_str} {curr}</b>{yld_txt}\n"
                f"بدون كوبون: <code>{ex_dt}</code> | الصرف: <code>{pay_dt}</code>\n"
                f"<i>{verdict}</i>{m_block}</blockquote>"
            )
        else:
            lines.append(
                f"<blockquote>💵 <b>{sym} — {name_ar}</b>\n"
                f"<b>{amt_str} {curr}</b>{yld_txt} | بدون كوبون: <code>{ex_dt}</code>\n"
                f"<i>{short_verdict}</i></blockquote>"
            )
    return "\n".join(lines)


def build_stats(
    perf: Dict[str, Any],
    traps: Dict[str, Any],
    disclosures: Optional[List[Dict[str, Any]]] = None,
    dividends: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    review = perf.get("review") or {}
    unusual = [u for u in (review.get("unusual") or []) if isinstance(u, dict)]
    winners = [u for u in unusual if float(u.get("retPct") or 0) > 0]
    movers = sorted(unusual, key=lambda u: float(u.get("intradayHighPct") or 0), reverse=True)
    return {
        "as_of": perf.get("asOf") or traps.get("asOf") or _cairo_today(),
        "top": review.get("topMover") or (movers[0] if movers else {}),
        "movers": movers,
        "total": len(unusual),
        "winners": len(winners),
        "bear": [t for t in (traps.get("bearTraps") or []) if isinstance(t, dict)],
        "bull": [t for t in (traps.get("bullTraps") or []) if isinstance(t, dict)],
        "unusual_stat": perf.get("unusual") or {},
        "springs_stat": perf.get("springs") or {},
        "upthrusts_stat": perf.get("upthrusts") or {},
        "disclosures": disclosures or [],
        "dividends": dividends or [],
    }


_TICKER_LINK_RE = re.compile(r"^[A-Za-z0-9]{2,10}$")


def _stock_link_html(raw_sym: Any) -> str:
    sym_str = str(raw_sym or "EGX").strip()
    if sym_str.upper() != "EGX" and _TICKER_LINK_RE.match(sym_str):
        upper = sym_str.upper()
        return f'<a href="https://egxbots.com/stocks/{upper.lower()}"><b>{upper}</b></a>'
    return f"<b>{_html.escape(sym_str or 'EGX', quote=False)}</b>"


def _top_block(s: Dict[str, Any]) -> str:
    t = s["top"]
    if not t.get("symbol"):
        return ""
    return (
        f"⭐ <b>نجم الجلسة:</b> {_stock_link_html(t['symbol'])}\n"
        f"• سعر الإشارة: <b>{_f(t.get('signalClose'))} ج.م</b> | القمة: <b>{_f(t.get('nextHigh'))} ج (+{_f(t.get('intradayHighPct'))}%)</b>\n"
        f"• الإغلاق: <b>{_f(t.get('nextClose'))} ج (+{_f(t.get('retPct'))}%)</b> | حجم {_f(t.get('relativeVolume'), 1)}x\n"
    )


def _movers_lines(s: Dict[str, Any], limit: int = 4) -> str:
    top_sym = s["top"].get("symbol")
    lines = []
    for u in s["movers"]:
        if u.get("symbol") == top_sym or float(u.get("retPct") or 0) <= 0:
            continue
        lines.append(f"• {_stock_link_html(u['symbol'])}: قمة <b>+{_f(u.get('intradayHighPct'), 1)}%</b> "
                     f"(إغلاق +{_f(u.get('retPct'), 1)}% | حجم {_f(u.get('relativeVolume'), 1)}x)")
        if len(lines) >= limit:
            break
    return "\n".join(lines)


def _bear_lines(s: Dict[str, Any], limit: int = 4) -> str:
    return "\n".join(
        f"{i}. {_stock_link_html(t.get('symbol'))} | إغلاق {_f(t.get('close'))} | دعم {_f(t.get('keyLevel'))} | "
        f"ثقة {_f(t.get('conviction'), 0)}% | حجم {_f(t.get('relativeVolume'), 1)}x"
        for i, t in enumerate(s["bear"][:limit], 1)
    ) or "• لا توجد نماذج ارتداد مؤكدة اليوم."


def _bull_lines(s: Dict[str, Any], limit: int = 3) -> str:
    return "\n".join(
        f"{i}. {_stock_link_html(t.get('symbol'))} | إغلاق {_f(t.get('close'))} | مقاومة {_f(t.get('keyLevel'))} | "
        f"ثقة {_f(t.get('conviction'), 0)}%"
        for i, t in enumerate(s["bull"][:limit], 1)
    ) or "• لا توجد مصائد قمم نشطة اليوم."


def has_grounded_disclosure(disclosure: Dict[str, Any]) -> bool:
    metadata = disclosure.get("metadata")
    return isinstance(metadata, dict) and "grounded_disclosure" in metadata


def verified_disclosure_metadata(disclosure: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    metadata = disclosure.get("metadata")
    grounded = metadata.get("grounded_disclosure") if isinstance(metadata, dict) else None
    if not isinstance(grounded, dict) or grounded.get("status") != "verified":
        return None
    from scripts.disclosures.grounded_sources import official_url

    source = grounded.get("source_url") or disclosure.get("source_url")
    if not isinstance(source, str) or any(ch.isspace() or ord(ch) < 32 for ch in source):
        return None
    return grounded if official_url(source) else None


def use_legacy_disclosure_report(disclosure: Dict[str, Any]) -> bool:
    return (
        os.getenv("EGX_GROUNDED_DISCLOSURES_REPORT", "").strip().lower() != "verified"
        and not has_grounded_disclosure(disclosure)
    )


def legacy_disclosure_label(disclosure: Dict[str, Any], *, consensus: bool = False) -> str:
    action = disclosure.get("action_type")
    if action == "buy":
        label = "شراء داخلي لمجلس الإدارة" if consensus else "شراء داخلي"
    elif action == "sell":
        label = "بيع داخلي"
    elif consensus:
        label = "إفصاح رسمي للشركة"
    else:
        label = "إفصاح جوهري" if disclosure.get("disclosure_type") == "material_event" else "تعامل مساهمين"
    try:
        quantity = int(disclosure.get("shares_count")) if disclosure.get("shares_count") else 0
    except (TypeError, ValueError, OverflowError):
        quantity = 0
    return f"{label} ({quantity:,} سهم)" if quantity else label


def disclosure_report_view(disclosure: Dict[str, Any]) -> Tuple[bool, str, str]:
    """Return (positive vote, icon, fixed factual label) from the grounded record."""
    if use_legacy_disclosure_report(disclosure):
        action = disclosure.get("action_type")
        sentiment = disclosure.get("sentiment")
        icon = "🟢" if sentiment == "bullish" or action == "buy" else (
            "🔴" if sentiment == "bearish" or action == "sell" else "⚪"
        )
        return True, icon, legacy_disclosure_label(disclosure, consensus=True)
    grounded = verified_disclosure_metadata(disclosure)
    if grounded is None:
        return False, "⚪", "إفصاح غير متحقق منه — لا يُحتسب"

    action = disclosure.get("action_type")
    transaction_status = grounded.get("transaction_status")
    if action not in ("buy", "sell"):
        return False, "⚪", "إفصاح موثّق — للسياق فقط"
    direction = "شراء" if action == "buy" else "بيع"
    units = {"shares": "سهم", "egp": "ج.م", "percent": "%"}
    quantity = grounded.get("quantity")
    units_label = units.get(grounded.get("unit"))
    if quantity is None or units_label is None:
        quantity, units_label = disclosure.get("shares_count"), "سهم"
    size = f" ({quantity:,} {units_label})" if type(quantity) in (int, float) and 0 < quantity < float("inf") else ""
    if transaction_status != "executed":
        labels = {"requested": "طلب", "planned": "مخطط له", "cancelled": "ملغى"}
        state = labels.get(transaction_status, "التنفيذ غير مؤكد")
        return False, "⚪", f"{direction}{size} — {state}، للسياق فقط"
    label = f"{direction} منفّذ{size}"
    if action == "sell":
        return False, "⚠️", f"{label} — لا يُحتسب توافقًا إيجابيًا"
    if disclosure.get("sentiment") != "bullish":
        return False, "⚪", f"{label} — للسياق فقط"
    return True, "🟢", label


def disclosure_report_lines(
    disclosures: List[Dict[str, Any]], limit: int = 4, *, standalone: bool = False
) -> str:
    blocks = []
    for disclosure in disclosures[:limit]:
        symbol = str(disclosure.get("symbol") or "EGX")
        sym_html = f"<b>{_html.escape(symbol, quote=False)}</b>" if standalone else _stock_link_html(symbol)
        _, icon, label = disclosure_report_view(disclosure)
        if use_legacy_disclosure_report(disclosure):
            title = _html.escape(str(disclosure.get("title") or "")[:45], quote=False)
            label = legacy_disclosure_label(disclosure)
            blocks.append(f"<blockquote>{icon} {sym_html} — {label}\n<i>{title}...</i></blockquote>")
            continue
        title = _html.escape(str(disclosure.get("title") or "")[:65], quote=False)
        grounding = verified_disclosure_metadata(disclosure)
        # Never link users straight to beta.egx.com.eg: its WAF rejects
        # direct PDF opens (Request Rejected). Route through our own PDF
        # proxy, which fetches the official file server-side with the
        # reviewed mirror as fallback.
        disc_id = str(disclosure.get("id") or "").strip()
        source = f"https://egxbots.com/api/disclosures/pdf/{disc_id}" if (grounding and disc_id) else None
        source_html = f'\n<a href="{_html.escape(source, quote=True)}">المصدر الرسمي (PDF)</a>' if source else ""
        blocks.append(f"<blockquote>{icon} {sym_html} — {label}\n<i>{title}</i>{source_html}</blockquote>")
    return "\n\n".join(blocks)


def _disclosures_lines(s: Dict[str, Any], limit: int = 4) -> str:
    return disclosure_report_lines(s.get("disclosures") or [], limit) or "• لا توجد إفصاحات جديدة مسجلة في جلسة اليوم."


def _record_line(s: Dict[str, Any]) -> str:
    if s["total"] <= 0:
        return ""
    return f"🚀 <b>{s['winners']} رابح من أصل {s['total']} إشارة ({s['winners'] / s['total'] * 100:.0f}%)</b>\n\n"


def _offer_html() -> str:
    from api.payment_common import current_pro_offer_copy

    price, is_open = current_pro_offer_copy()
    if is_open:
        headline = f"👑 <b>عرض المؤسسين: الباقة الشاملة Pro بـ {price} ج.م شهرياً (وتبدأ الباقات المنفصلة من 100 ج.م)!</b>\n"
    else:
        headline = "👑 <b>باقات EGX BOTS تبدأ من 100 ج.م شهرياً!</b>\n"
    return (
        headline
        + "🤖 <b>الشات الذكي فقط:</b> 100 ج.م/شهر (350 رسالة تحليلية + Vision AI + محفظة 15 سهماً)\n"
        + "📡 <b>تليجرام VIP فقط:</b> 100 ج.م/شهر (تنبيهات EGX + TASI اللحظية)\n"
        + f"👑 <b>الباقة الشاملة Pro:</b> {price} ج.م/شهر (الشات الذكي + قنوات VIP معاً بتوفير 50 ج.م)\n"
        + "💳 <i>الدفع عبر بوابة EasyKash المعتمدة (بطاقات بنكية محلية ودولية / محافظ إلكترونية / فوري)</i>"
    )


_OFFER_HTML = _offer_html()


def _fair_value_lines(limit: int = 3) -> str:
    """Build dynamic fair-value lines from the live /fair-value platform data."""
    try:
        from api.routers.offload_public import _get_fair_value

        payload = _get_fair_value("egx") or {}
        stocks = list(payload.get("stocks") or [])
        candidates = []
        for row in stocks:
            if not isinstance(row, dict):
                continue
            if str(row.get("status") or "").lower() != "undervalued" or row.get("isLossMaking"):
                continue
            try:
                upside = float(row.get("upsidePct") or 0)
                mcap = float(row.get("marketCap") or 0)
            except (TypeError, ValueError):
                continue
            if upside <= 0:
                continue
            if mcap and mcap < 3_000_000_000:
                continue
            candidates.append((row, upside))
        # Prefer widely-followed names, then the largest upside.
        preferred = {
            "CIEB", "MFPC", "QNBE", "MASR", "CICH", "ORWE", "POUL", "FAIT",
            "HRHO", "PHDC", "EMFD", "OCDI", "ORHD", "GBCO", "COMI", "TMGH",
            "ETEL", "ABUK", "HELI", "UBEE", "SAUD", "SWDY",
        }
        candidates.sort(
            key=lambda item: (
                1 if str(item[0].get("symbol") or "").upper() in preferred else 0,
                item[1],
            ),
            reverse=True,
        )
        selected = candidates[:limit]
        if selected:
            lines: List[str] = []
            for row, upside in selected:
                sym = _html.escape(str(row.get("symbol") or "").upper(), quote=False)
                name_ar = _html.escape(str(row.get("nameAr") or sym), quote=False)
                close_px = _f(row.get("currentPrice"))
                fv_px = _f(row.get("fairValue"))
                lines.append(
                    f"<blockquote>💎 <b>{sym} — {name_ar}</b>\n"
                    f"السعر: {close_px} جنيه\n"
                    f"القيمة العادلة: {fv_px} جنيه\n"
                    f"الصعود المحتمل: <b>+{upside:.1f}%</b></blockquote>"
                )
            return "\n".join(lines)
        return "• لا توجد فرص تقييمية متاحة حالياً."
    except Exception:
        return "• بيانات القيمة العادلة غير متاحة حالياً."


def build_vip_html(s: Dict[str, Any]) -> str:
    from jobs.send_vip_telegram_daily_report import build_consensus_section
    us, sp, up = s["unusual_stat"], s["springs_stat"], s["upthrusts_stat"]
    consensus = build_consensus_section(
        s["as_of"],
        s.get("bear") or [],
        s.get("movers") or [],
        s.get("disclosures") or []
    )
    consensus_block = f"\n━━━━━━━━━━━━━━━━━━━\n\n{consensus}\n" if consensus else ""

    return _rtl_html(
        f"👑 <b>تقرير VIP الحصري | حصيلة الإشارات ومصائد الجلسة القادمة</b> 🇪🇬\n"
        f"📅 <b>جلسة التداول:</b> {s['as_of']}\n━━━━━━━━━━━━━━━━━━━\n\n"
        f"{_record_line(s)}{_top_block(s)}\n"
        f"📈 <b>أبرز الصاعدين من إشارات الرادار:</b>\n{_movers_lines(s, 4)}\n\n"
        f"━━━━━━━━━━━━━━━━━━━\n🟢 <b>مصائد الدببة (Spring) — ارتداد تجميعي:</b>\n{_bear_lines(s, 4)}\n\n"
        f"🔴 <b>مصائد الثيران (Upthrust) — تجنب الشراء عند القمم:</b>\n{_bull_lines(s, 3)}\n\n"
        f"━━━━━━━━━━━━━━━━━━━\n💎 <b>ثالثاً: فرص الأسهم بأقل من قيمتها العادلة:</b>\n"
        f"{_fair_value_lines(3)}\n\n"
        f"━━━━━━━━━━━━━━━━━━━\n📑 <b>رابعاً: رادار إفصاحات الشركات وتعاملات الداخليين:</b>\n"
        f"{_disclosures_lines(s, 4)}\n\n"
        f"━━━━━━━━━━━━━━━━━━━\n💰 <b>خامساً: نشرة الكوبونات القادمة والحالة المالية لكل سهم:</b>\n"
        f"{_dividends_lines(s, 6, detailed=True)}\n\n"
        f"━━━━━━━━━━━━━━━━━━━\n🎯 <b>السجل الموثق (40 جلسة):</b>\n"
        f"• انفجار 3 أيام: <b>{us.get('hitRate3d', '-')}%</b> ({us.get('events', '-')} إشارة)\n"
        f"• دقة Spring: <b>{sp.get('hitRate3d', '-')}%</b> | دقة Upthrust: <b>{up.get('winRate', '-')}%</b>\n\n"
        f"{consensus_block}"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"🔗 <b>روابط الأدوات على المنصة:</b>\n"
        f"• تقويم الكوبونات (4 أسواق): {LINK_DIVIDENDS}\n"
        f"• رادار الإفصاحات والـ PDF: {LINK_DISCLOSURES}\n"
        f"• الماسح الفني وكاشف المصائد: {LINK_TECHNICAL}\n"
        f"• كاشف القيمة العادلة: {LINK_FAIR_VALUE}\n"
        f"• النماذج المتكررة: {LINK_SIMILARITY}"
    )


def build_free_telegram_html(s: Dict[str, Any]) -> str:
    return _rtl_html(
        f"🔥 <b>تقرير اليوم | أرقام حقيقية من جلسة {s['as_of']}</b> 🇪🇬\n━━━━━━━━━━━━━━━━━━━\n\n"
        f"{_record_line(s)}{_top_block(s)}\n"
        f"📈 <b>نماذج أخرى صعدت من إشارات الرادار:</b>\n{_movers_lines(s, 5)}\n\n"
        f"🪤 <b>مصائد الغد:</b> رصد الكاشف <b>{len(s['bear'])}</b> نموذج ارتداد و<b>{len(s['bull'])}</b> مصيدة قمة.\n\n"
        f"📑 <b>إفصاحات اليوم:</b>\n{_disclosures_lines(s, 3)}\n\n"
        f"💰 <b>نشرة الكوبونات القريبة والحالة المالية:</b>\n{_dividends_lines(s, 4, detailed=False)}\n\n"
        f"━━━━━━━━━━━━━━━━━━━\n{_offer_html()}\n\n"
        f"🔗 <b>استكشف الأدوات مجاناً:</b>\n"
        f"• تقويم الكوبونات القادمة: {LINK_DIVIDENDS}\n"
        f"• رادار الإفصاحات: {LINK_DISCLOSURES}\n"
        f"• كاشف المصائد: {LINK_TECHNICAL}"
    )


def build_email_html(s: Dict[str, Any], unsub_url: str, app_url: str) -> str:
    from api.payment_common import current_pro_offer_copy

    price, is_open = current_pro_offer_copy()
    email_offer_title = (
        f"عرض المؤسسين: الباقة الشاملة Pro بـ {price} ج.م/شهر (أو باقات منفصلة من 100 ج.م)"
        if is_open
        else f"باقات EGX BOTS: 100 ج.م للشات أو VIP — والباقة الشاملة بـ {price} ج.م"
    )

    def br(text: str) -> str:
        return text.replace("\n", "<br>").replace("<b>", "<strong>").replace("</b>", "</strong>")

    return f"""<!DOCTYPE html><html dir="rtl" lang="ar"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0"><title>تقرير اليوم | EGX BOTS</title></head>
<body style="margin:0;padding:0;background:#07090e;font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif;color:#f3f4f6;text-align:right;">
<div style="max-width:620px;margin:0 auto;padding:24px 16px;">
<div style="text-align:center;padding-bottom:16px;border-bottom:2px solid #1f2937;">
<a href="{app_url}" style="text-decoration:none;color:#fff;font-size:24px;font-weight:900;">EGX <span style="color:#10b981;">BOTS</span> | ARTORO AI</a></div>
<h1 style="font-size:20px;color:#fff;margin:18px 0 6px;">📈 حصيلة جلسة {s['as_of']} بالأرقام</h1>
<div style="background:#0d1117;border:2px solid #10b981;border-radius:16px;padding:18px;margin:14px 0;font-size:13px;line-height:1.9;color:#d1d5db;">
{br(_record_line(s) + _top_block(s))}<br><strong>نماذج أخرى صعدت من إشارات الرادار:</strong><br>{br(_movers_lines(s, 8))}</div>
<div style="background:#0d1117;border:2px solid #374151;border-radius:16px;padding:18px;margin:14px 0;font-size:13px;line-height:1.9;color:#d1d5db;">
<strong style="color:#f59e0b;">🪤 كاشف المصائد لجلسة الغد</strong><br>
🟢 {len(s['bear'])} نموذج ارتداد تجميعي (Spring):<br>{br(_bear_lines(s, 4))}<br><br>
🔴 {len(s['bull'])} مصيدة قمة (Upthrust) — تجنب الشراء عند القمم.<br><br>
<strong style="color:#10b981;">📑 إفصاحات وتعاملات الداخليين اليوم:</strong><br>{br(_disclosures_lines(s, 4))}</div>
<div style="background:rgba(16,185,129,.12);border:2px solid #10b981;border-radius:16px;padding:22px;text-align:center;margin:18px 0;">
<div style="font-size:18px;font-weight:900;color:#fff;margin-bottom:10px;">{email_offer_title}</div>
<div style="font-size:13px;color:#d1d5db;margin-bottom:14px;line-height:1.8;">
🤖 <strong>الشات الذكي فقط:</strong> 100 ج.م/شهر (350 رسالة تحليلية + Vision AI + محفظة 15 سهماً)<br>
📡 <strong>تليجرام VIP فقط:</strong> 100 ج.م/شهر (تنبيهات EGX + TASI اللحظية + إشارات فورية)<br>
👑 <strong>الباقة الشاملة Pro:</strong> {price} ج.م/شهر (أو 750 ج.م/6 شهور • 1,350 ج.م/سنة — مع حفظ 50 / 100 ج.م للمؤسسين)<br>
💳 الدفع الآمن عبر بوابة EasyKash (بطاقات بنكية محلية ودولية مع 3D Secure / محافظ إلكترونية / فوري)</div>
<a href="{LINK_PRICING}" style="display:inline-block;background:#10b981;color:#000;font-weight:900;font-size:15px;padding:14px 30px;border-radius:12px;text-decoration:none;">⚡ استعراض الباقات والتفعيل عبر EasyKash ↗</a></div>
<div style="text-align:center;font-size:13px;">
<a href="{LINK_DISCLOSURES}" style="color:#10b981;margin:0 6px;">رادار الإفصاحات</a> |
<a href="{LINK_TECHNICAL}" style="color:#10b981;margin:0 6px;">الماسح الفني</a> |
<a href="{LINK_FAIR_VALUE}" style="color:#10b981;margin:0 6px;">القيمة العادلة</a></div>
<div style="border-top:1px solid #1f2937;margin-top:20px;padding-top:14px;font-size:11px;color:#6b7280;text-align:center;line-height:1.6;">
⚠️ المنصة أداة تحليل فني وكمي ولا تقدم توصيات استثمارية.<br><a href="{unsub_url}" style="color:#9ca3af;">إلغاء الاشتراك</a></div>
</div></body></html>"""


def build_subject(s: Dict[str, Any]) -> str:
    top = s["top"]
    if s["total"] and top.get("symbol"):
        return (f"🔥 {s['winners']} رابح من {s['total']} إشارة اليوم! {top['symbol']} "
                f"+{_f(top.get('intradayHighPct'), 1)}% وإفصاحات الشركات | EGX BOTS")
    return f"📊 تقرير جلسة {s['as_of']} وإفصاحات الشركات ومصائد الغد | EGX BOTS"


# ────────────────────────────── delivery ──────────────────────────────
# Telegram rejects a message whose HTML is unbalanced (400 "can't parse
# entities"), so splitting must never cut inside a tag and every chunk must
# close the tags it opened; tags still open at a cut are closed at the end of
# the chunk and re-opened at the start of the next one.
_TAG_RE = re.compile(r"</?([A-Za-z][A-Za-z0-9-]*)(?:\s[^<>]*)?/?>")


def _closing_tags(stack: List[Tuple[str, str]]) -> str:
    return "".join(f"</{name}>" for name, _ in reversed(stack))


def _split_html_balanced(
    text: str,
    max_len: int,
    initial_stack: Optional[List[Tuple[str, str]]] = None,
) -> Tuple[List[str], List[Tuple[str, str]]]:
    """Greedily pack HTML into <=max_len chunks, each with balanced tags.

    Returns (chunks, stack still logically open at the end of ``text``) so a
    following section can re-open those tags. Orphan closing tags are dropped
    and a single opening tag too long to ever fit is dropped (its closing tag
    then becomes an orphan) instead of emitting an over-limit chunk.
    """
    stack: List[Tuple[str, str]] = list(initial_stack or [])
    while stack and len("".join(raw for _, raw in stack)) + len(_closing_tags(stack)) >= max_len:
        stack.pop()
    chunks: List[str] = []
    buf = "".join(raw for _, raw in stack)
    has_content = False

    def flush() -> bool:
        nonlocal buf, has_content
        body = buf.rstrip()
        prefix = "".join(raw for _, raw in stack)
        if not has_content or not body[len(prefix):].strip(" \t\r\n"):
            buf = prefix
            has_content = False
            return False
        chunks.append(body + _closing_tags(stack))
        buf = prefix
        has_content = False
        return True

    pos = 0
    tokens: List[Tuple[bool, str]] = []  # (is_tag, raw)
    for match in _TAG_RE.finditer(text):
        if match.start() > pos:
            tokens.append((False, text[pos:match.start()]))
        tokens.append((True, match.group(0)))
        pos = match.end()
    if pos < len(text):
        tokens.append((False, text[pos:]))

    for is_tag, token in tokens:
        if not is_tag:
            rest = token
            while rest:
                avail = max_len - len(buf) - len(_closing_tags(stack))
                if avail <= 0:
                    if flush():
                        continue
                    if stack:  # only re-opened tags and still no room: drop innermost
                        stack.pop()
                        buf = "".join(raw for _, raw in stack)
                        continue
                    avail = max_len - len(buf)
                if len(rest) <= avail:
                    buf += rest
                    has_content = has_content or bool(rest.strip())
                    rest = ""
                    break
                piece = rest[:avail]
                cut = max(piece.rfind("\n"), piece.rfind(" "))
                if cut >= max(avail // 2, 1):
                    buf += piece[:cut]
                    has_content = has_content or bool(piece[:cut].strip())
                    rest = rest[cut + 1:]
                else:
                    cut = avail
                    amp, semi = piece.rfind("&"), piece.rfind(";")
                    if amp > semi > -1 or (amp > 0 and semi == -1):
                        cut = amp  # do not split an &entity; across chunks
                    buf += piece[:cut]
                    has_content = has_content or bool(piece[:cut].strip())
                    rest = rest[cut:]
                flush()
            continue

        name_match = _TAG_RE.match(token)
        name = name_match.group(1).lower() if name_match else ""
        if token.startswith("</"):
            names = [n for n, _ in stack]
            if name not in names:
                continue  # orphan closer: Telegram would reject the chunk
            idx = len(names) - 1 - names[::-1].index(name)
            closers = _closing_tags(stack[idx:])
            new_stack = stack[:idx]
            if len(buf) + len(closers) + len(_closing_tags(new_stack)) <= max_len:
                buf += closers
                stack = new_stack
            else:
                flush()  # closing everything already closes this tag
                stack = new_stack
                buf = "".join(raw for _, raw in stack)
                has_content = False
        elif token.endswith("/>"):
            if len(buf) + len(token) + len(_closing_tags(stack)) > max_len:
                flush()
            if len(buf) + len(token) + len(_closing_tags(stack)) <= max_len:
                buf += token
                has_content = True
        else:
            new_stack = stack + [(name, token)]
            if len(buf) + len(token) + len(_closing_tags(new_stack)) > max_len:
                flush()
            if len(buf) + len(token) + len(_closing_tags(new_stack)) <= max_len:
                buf += token
                stack = new_stack
            # else: tag alone cannot fit with its closers; drop it.
    flush()
    return chunks, stack


def _stack_after(text: str, stack: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
    """Open-tag stack after scanning ``text`` (orphan closers ignored)."""
    result = list(stack)
    for match in _TAG_RE.finditer(text):
        raw, name = match.group(0), match.group(1).lower()
        if raw.startswith("</"):
            names = [n for n, _ in result]
            if name in names:
                idx = len(names) - 1 - names[::-1].index(name)
                result = result[:idx]
        elif not raw.endswith("/>"):
            result.append((name, raw))
    return result


def _pack_section_lines(
    section: str,
    max_len: int,
    initial_stack: List[Tuple[str, str]],
) -> Tuple[List[str], List[Tuple[str, str]]]:
    """Pack whole lines into balanced chunks; only a line that cannot fit on
    its own falls back to the character-level balanced splitter."""
    chunks: List[str] = []
    stack = list(initial_stack)
    buf_lines: List[str] = []
    buf_stack = list(stack)  # stack at the start of buf_lines

    def flush_buf() -> None:
        nonlocal buf_lines, stack, buf_stack
        if buf_lines:
            packed, stack = _split_html_balanced("\n".join(buf_lines), max_len, buf_stack)
            chunks.extend(packed)
            buf_lines = []
        buf_stack = list(stack)

    for line in section.split("\n"):
        if not buf_lines and not line.strip():
            continue  # no leading blank line in a fresh chunk
        candidate_stack = _stack_after(line, _stack_after("\n".join(buf_lines), buf_stack)) if buf_lines else _stack_after(line, buf_stack)
        candidate_len = (
            len("".join(raw for _, raw in buf_stack))
            + len("\n".join(buf_lines + [line]))
            + len(_closing_tags(candidate_stack))
        )
        if candidate_len <= max_len:
            buf_lines.append(line)
            continue
        flush_buf()
        if not line.strip():
            continue
        line_stack = _stack_after(line, stack)
        line_len = (
            len("".join(raw for _, raw in stack)) + len(line) + len(_closing_tags(line_stack))
        )
        if line_len <= max_len:
            buf_lines = [line]
            buf_stack = list(stack)
        else:
            packed, stack = _split_html_balanced(line, max_len, stack)
            chunks.extend(packed)
            buf_stack = list(stack)
    flush_buf()
    return chunks, stack


def _split_telegram_html(message: str, split_marker: str, max_len: int = 4000) -> List[str]:
    """Split a long Telegram HTML message into balanced chunks under the 4096 cap.

    The semantic ``split_marker`` section still starts a new part; tags open
    at that boundary are closed in the previous part and re-opened in the next.
    """
    text = (message or "").strip()
    if not text:
        return []
    if len(text) <= max_len:
        chunks, _ = _split_html_balanced(text, max_len)
        return chunks or [text]

    sections: List[str] = []
    if split_marker and split_marker in text:
        head, tail = text.split(split_marker, 1)
        if head.strip():
            sections.append(head.strip())
        if tail.strip():
            sections.append((split_marker + tail).strip())
    else:
        sections.append(text)

    chunks: List[str] = []
    stack: List[Tuple[str, str]] = []
    for section in sections:
        section_chunks, stack = _pack_section_lines(section, max_len, stack)
        chunks.extend(section_chunks)
    return [c for c in chunks if c.strip()]


def _strip_telegram_html(text: str) -> str:
    """Plain-text version of a Telegram HTML chunk (links keep their URL)."""
    linked = re.sub(
        r'<a\s[^>]*href="([^"]*)"[^>]*>(.*?)</a>',
        r"\2 (\1)",
        text or "",
        flags=re.IGNORECASE | re.DOTALL,
    )
    return _html.unescape(re.sub(r"<[^>]+>", "", linked)).strip()


def _split_plain_text(text: str, max_len: int = 4000) -> List[str]:
    chunks: List[str] = []
    buf = ""
    for line in (text or "").splitlines():
        while len(line) > max_len:
            if buf:
                chunks.append(buf)
                buf = ""
            chunks.append(line[:max_len])
            line = line[max_len:]
        candidate = f"{buf}\n{line}" if buf else line
        if len(candidate) <= max_len:
            buf = candidate
        else:
            if buf.strip():
                chunks.append(buf)
            buf = line
    if buf.strip():
        chunks.append(buf)
    return [c for c in chunks if c.strip()]


def _is_telegram_parse_error(error_code: Optional[int], description: str) -> bool:
    lowered = (description or "").lower()
    return error_code == 400 and (
        "parse" in lowered or "entities" in lowered or "unsupported start tag" in lowered
    )


def _post_telegram_payload(
    token: str,
    bases: List[str],
    payload: Dict[str, Any],
    label: str,
) -> Tuple[bool, Optional[int], Optional[Dict[str, Any]]]:
    """Send once unless we know the request did not connect.

    Telegram sendMessage is not idempotent. A read timeout, relay 5xx or
    malformed acknowledgement may follow delivery; never replay that chunk.
    """
    chat_id = payload.get("chat_id")
    last_error: Optional[Dict[str, Any]] = None
    for attempt in range(3):
        for base in bases:
            try:
                resp = requests.post(f"{base}/bot{token}/sendMessage", json=payload, timeout=55, allow_redirects=False)
            except requests.exceptions.ConnectTimeout:
                # Requests defines ConnectTimeout as safe to retry.
                last_error = {"error_code": None, "description": "Telegram connection timed out"}
                continue
            except Exception as exc:
                error = {
                    "error_code": None,
                    "description": f"Unconfirmed Telegram delivery: {type(exc).__name__}",
                    "delivery_uncertain": True,
                }
                print(f"[REPORT_DISPATCH] {label}: {error['description']}")
                return False, None, error

            try:
                data = resp.json()
            except (TypeError, ValueError):
                data = {}
            if not isinstance(data, dict):
                data = {}
            status = resp.status_code
            result = data.get("result")
            msg_id = result.get("message_id") if isinstance(result, dict) else None
            if status == 200 and data.get("ok") is True and type(msg_id) is int and msg_id > 0:
                print(f"[REPORT_DISPATCH] Sent {label} to {chat_id} (msg_id: {msg_id})")
                return True, msg_id, None

            rejected = data.get("ok") is False and type(status) is int and 400 <= status < 500
            raw_code = data.get("error_code")
            error_code = raw_code if type(raw_code) is int else status if type(status) is int else None
            detail = data.get("description")
            description = detail if isinstance(detail, str) and detail else (
                f"Telegram rejected request: HTTP {status}" if rejected else f"Unconfirmed Telegram delivery: HTTP {status}"
            )
            description = description.replace(token, "***")[:300] if token else description[:300]
            last_error = {
                "error_code": error_code,
                "description": description,
                "is_parse_error": rejected and status == 400 and _is_telegram_parse_error(error_code, description),
                "delivery_uncertain": not rejected,
            }
            parameters = data.get("parameters")
            retry_after = parameters.get("retry_after") if isinstance(parameters, dict) else None
            if error_code == 429 and type(retry_after) is int and retry_after > 0:
                last_error["retry_after"] = retry_after
            print(f"[REPORT_DISPATCH] {label}: error_code={error_code} description={description}")
            # Deterministic errors and rate limits do not justify replaying on
            # another base. An unknown outcome requires reconciliation.
            return False, None, last_error
        if attempt < 2:
            time.sleep(2)
    return False, None, last_error


def _telegram_send(chat_raw: str, html: str, buttons: List[List[Dict[str, str]]]) -> Tuple[bool, Any]:
    """Send Telegram HTML in balanced chunks.

    Returns ``(True, last_message_id)`` or ``(False, error_dict)`` where the
    dict carries Telegram's own error text. On an HTML parse failure the
    chunk is re-sent once as plain text without ``parse_mode`` so the report
    still reaches the channel.
    """
    token = (
        os.getenv("ARTORO_AI_BOT")
        or os.getenv("TELEGRAM_BOT_TOKEN")
        or os.getenv("TELEGRAM_TOKEN")
        or os.getenv("SUPPORT_BOT_TOKEN")
        or ""
    ).strip().strip('"').strip("'")
    if not token or not chat_raw:
        print(f"[REPORT_DISPATCH] Skipped Telegram send: token_found={bool(token)}, chat_raw={bool(chat_raw)}")
        return False, {"error": "telegram token or chat id missing"}
    chat_id, _, thread = chat_raw.partition("_")

    relay_url = (os.getenv("TELEGRAM_RELAY_URL") or "https://api.telegram.org").rstrip("/")
    bases = [relay_url] if relay_url != "https://api.telegram.org" else ["https://api.telegram.org"]
    if "https://api.telegram.org" not in bases:
        bases.append("https://api.telegram.org")

    split_marker = "🎯 <b>سادساً: رادار الإجماع الخوارزمي"
    chunks = _split_telegram_html(html, split_marker, max_len=4000)
    if not chunks:
        return False, {"error": "empty telegram message"}

    def _payload(text: str, with_buttons: bool, parse_html: bool) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "disable_web_page_preview": True,
        }
        if parse_html:
            payload["parse_mode"] = "HTML"
        if with_buttons and buttons:
            payload["reply_markup"] = {"inline_keyboard": buttons}
        if thread.isdigit():
            payload["message_thread_id"] = int(thread)
        return payload

    accepted_message_ids: List[int] = []
    total = len(chunks)

    def _failed(error: Dict[str, Any], idx: int, **details: Any) -> Tuple[bool, Dict[str, Any]]:
        return False, {
            "error": error.get("description") or "unknown telegram error",
            "error_code": error.get("error_code"),
            "part": idx + 1,
            "parts": total,
            "accepted_message_ids": accepted_message_ids,
            "delivery_uncertain": bool(error.get("delivery_uncertain")),
            **({"retry_after": error["retry_after"]} if error.get("retry_after") else {}),
            **details,
        }

    for idx, chunk in enumerate(chunks):
        label = "single message" if total == 1 else f"part {idx + 1}/{total}"
        ok, msg_id, error = _post_telegram_payload(
            token, bases, _payload(chunk, idx == total - 1, parse_html=True), label
        )
        if ok:
            accepted_message_ids.append(msg_id)
            continue
        error = error or {}
        if not error.get("is_parse_error"):
            return _failed(error, idx)
        print(
            f"[REPORT_DISPATCH] HTML parse failed ({label}): {error.get('description')} "
            "— re-sending this part once as plain text"
        )
        plain_pieces = _split_plain_text(_strip_telegram_html(chunk), max_len=4000)
        if not plain_pieces:
            return _failed(error, idx, fallback="plain_empty")
        for piece_idx, piece in enumerate(plain_pieces):
            with_buttons = idx == total - 1 and piece_idx == len(plain_pieces) - 1
            ok, msg_id, plain_error = _post_telegram_payload(
                token, bases, _payload(piece, with_buttons, parse_html=False), f"{label} plain fallback"
            )
            if not ok:
                return _failed(plain_error or {}, idx, parse_error=error.get("description"), fallback="plain_failed")
            accepted_message_ids.append(msg_id)
    return True, accepted_message_ids[-1]


def _marker_id(channel: str, day: str) -> str:
    return f"daily_report_dispatch:{channel}:{day}"


def _delivery_marker(client, channel: str, day: str) -> Optional[Dict[str, Any]]:
    rows = client.table("bot_states").select("state").eq("bot_id", _marker_id(channel, day)).limit(1).execute().data
    if not rows:
        return None
    info = rows[0].get("state")
    return info if isinstance(info, dict) else {}


def _mark_done(client, channel: str, day: str, info: Dict[str, Any]) -> None:
    client.table("bot_states").upsert({
        "bot_id": _marker_id(channel, day), "state": info,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }, on_conflict="bot_id").execute()


def _engaged_free_recipients(client) -> List[Tuple[str, str]]:
    pro = client.table("subscriptions").select("user_id").in_("status", ["active", "trialing"]).execute().data or []
    pro_ids = {r["user_id"] for r in pro}
    found = set()

    events = client.table("marketing_events").select("message_id").in_("event_type", ["opened", "clicked"]).execute().data or []
    mids = list({e["message_id"] for e in events if e.get("message_id")})
    for i in range(0, len(mids), 100):
        for row in client.table("marketing_message_log").select("user_id,email").in_("id", mids[i:i + 100]).execute().data or []:
            em = (row.get("email") or "").strip().lower()
            if em and "@" in em and row.get("user_id") not in pro_ids:
                found.add((row["user_id"], em))
    recent = client.table("marketing_message_log").select("user_id,email").order("sent_at", desc=True).limit(200).execute().data or []
    for row in recent:
        em = (row.get("email") or "").strip().lower()
        if em and "@" in em and row.get("user_id") not in pro_ids:
            found.add((row["user_id"], em))
    return sorted(found, key=lambda x: x[1])


def _send_promo_emails(client, s: Dict[str, Any], day: str) -> Dict[str, int]:
    from api.marketing_lifecycle import (APP_URL, generate_unsub_token, is_user_unsubscribed,
                                         record_marketing_message, send_resend_email)
    message_type = f"active_free_promo_report_{day.replace('-', '_')}"
    sent_rows = client.table("marketing_message_log").select("email").eq("message_type", message_type).execute().data or []
    done = {(r.get("email") or "").strip().lower() for r in sent_rows}
    subject = build_subject(s)
    ok = failed = skipped = 0
    for uid, email in _engaged_free_recipients(client):
        if email in done or is_user_unsubscribed(uid, email):
            skipped += 1
            continue
        unsub = f"{APP_URL}/unsubscribe?uid={uid}&token={generate_unsub_token(uid, email)}&email={email}"
        meta: Dict[str, Any] = {}
        if send_resend_email(email, subject, build_email_html(s, unsub, APP_URL), out=meta):
            ok += 1
            record_marketing_message(user_id=uid, email=email, message_type=message_type,
                                     metadata={"is_pro": False, "is_promo": True, "auto_dispatch": True},
                                     provider_message_id=meta.get("provider_message_id"))
        else:
            failed += 1
        time.sleep(0.4)
    return {"sent": ok, "failed": failed, "skipped": skipped}


def run_daily_report_dispatch(client, dry_run: bool = False) -> Dict[str, Any]:
    """Entry point used by the scheduled close phase."""
    if not is_enabled():
        return {"status": "skipped", "reason": "auto_dispatch_daily_reports disabled"}
    today = _cairo_today()
    perf, traps = _load_snapshots(client)
    disclosures = _load_disclosures(client, limit=5)
    dividends = _load_upcoming_dividends_with_financials(client, limit=8)
    s = build_stats(perf, traps, disclosures, dividends)
    if s["as_of"] != today:
        return {"status": "skipped", "reason": f"snapshot asOf={s['as_of']} != today {today}"}
    if not s["bear"] and not s["movers"]:
        return {"status": "skipped", "reason": "snapshot empty"}

    result: Dict[str, Any] = {"status": "completed", "date": today, "channels": {}}
    vip_buttons = [
        [
            {"text": "📑 رادار الإفصاحات والـ PDF ↗", "url": LINK_DISCLOSURES},
            {"text": "📊 كاشف المصائد والماسح ↗", "url": LINK_TECHNICAL},
        ],
        [
            {"text": "💎 فحص القيمة العادلة ↗", "url": LINK_FAIR_VALUE},
            {"text": "💰 تقويم الكوبونات ↗", "url": LINK_DIVIDENDS},
        ],
    ]
    from api.payment_common import current_pro_offer_copy

    pro_price, _ = current_pro_offer_copy()
    free_buttons = [
        [{"text": f"⚡ الباقات تبدأ من 100 ج.م (والشاملة {pro_price} ج.م) ↗", "url": LINK_PRICING}],
        [
            {"text": "💰 تقويم الكوبونات ↗", "url": LINK_DIVIDENDS},
            {"text": "📑 رادار الإفصاحات ↗", "url": LINK_DISCLOSURES},
        ],
    ]
    free_chat = os.getenv("TELEGRAM_FREE_CHAT_ID", "-1002083067817_153").strip()

    plan = [
        ("vip_telegram", lambda: _telegram_send(VIP_CHAT_ID, build_vip_html(s), vip_buttons)),
        ("free_telegram", lambda: _telegram_send(free_chat, build_free_telegram_html(s), free_buttons)),
    ]
    if os.getenv("DAILY_PROMO_EMAILS_ENABLED", "").strip().lower() in ("1", "true", "yes"):
        plan.append(("active_free_email", lambda: (True, _send_promo_emails(client, s, today))))
    else:
        result["channels"]["active_free_email"] = "disabled"
    for channel, action in plan:
        try:
            marker = _delivery_marker(client, channel, today)
            if marker is not None:
                result["channels"][channel] = (
                    {"ok": False, "status": "delivery_review_required", "info": marker.get("info")}
                    if marker.get("status") == "delivery_review_required" else "already_sent"
                )
                continue
            if dry_run:
                result["channels"][channel] = "dry_run"
                continue
            ok, info = action()
            result["channels"][channel] = {"ok": ok, "info": info}
            if ok:
                _mark_done(client, channel, today, {"info": info if isinstance(info, (dict, int)) else None})
            elif isinstance(info, dict) and (info.get("accepted_message_ids") or info.get("delivery_uncertain")):
                # Preserve the partial receipt without claiming full delivery.
                # A repeated run of the same date must not repost accepted parts.
                _mark_done(client, channel, today, {"status": "delivery_review_required", "info": info})
        except Exception as exc:  # isolate per channel
            result["channels"][channel] = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
    try:
        from api.artoro_native_push import notify_daily_report
        native = notify_daily_report(client, today, dry_run=dry_run)
        if isinstance(native, dict) and native.get("status") != "disabled":
            result["channels"]["android_native"] = native
    except Exception as exc:
        result["channels"]["android_native"] = {"status": "failed", "error": type(exc).__name__}
    failed_channels = [
        ch for ch, info in result["channels"].items()
        if isinstance(info, dict) and info.get("ok") is False
    ]
    if failed_channels:
        result["status"] = "partial_failure"
        result["failed_channels"] = failed_channels
    return result


def send_upcoming_dividends_bulletin(client, dry_run: bool = False) -> Dict[str, Any]:
    """Send a dedicated Upcoming Cash Dividends + Financial Health bulletin to VIP & Free Telegram channels."""
    today = _cairo_today()
    divs = _load_upcoming_dividends_with_financials(client, limit=10)
    if not divs:
        return {"ok": False, "reason": "no_upcoming_dividends"}

    s = {"as_of": today, "dividends": divs}
    vip_html = (
        f"👑 <b>نشرة VIP | الكوبونات النقدية القريبة والحالة المالية لكل سهم</b> 🇪🇬\n"
        f"📅 <b>التحديث:</b> {today}\n"
        f"━━━━━━━━━━━━━━━━━━━\n\n"
        f"{_dividends_lines(s, limit=10, detailed=True)}\n\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"💡 <i>تنويه: تخضع توزيعات البورصة المصرية لضريبة توزيعات 5% عند الصرف. "
        f"تُضاف الكوبونات تلقائياً وتظهر تنبيهاتها في محفظتك على المنصة.</i>\n"
        f"🔗 تقويم الكوبونات الكامل (مصر + السعودية + قطر + الإمارات): {LINK_DIVIDENDS}\n"
        f"⚠️ <i>بيانات إحصائية وتحليلية لأغراض البحث والتعليم فقط وليست توصية استثمارية.</i>"
    )
    free_html = (
        f"💰 <b>نشرة الكوبونات النقدية القريبة في البورصة المصرية والحالة المالية</b> 🇪🇬\n"
        f"📅 <b>التحديث:</b> {today}\n"
        f"━━━━━━━━━━━━━━━━━━━\n\n"
        f"{_dividends_lines(s, limit=8, detailed=True)}\n\n"
        f"━━━━━━━━━━━━━━━━━━━\n"
        f"{_offer_html()}\n\n"
        f"🔗 <b>تقويم الكوبونات وحاسبة أرباحك مجاناً (4 أسواق):</b> {LINK_DIVIDENDS}\n"
        f"⚠️ <i>بيانات إحصائية وتحليلية لأغراض البحث والتعليم فقط وليست توصية استثمارية.</i>"
    )
    from api.payment_common import current_pro_offer_copy
    pro_price, _ = current_pro_offer_copy()
    vip_buttons = [
        [
            {"text": "💰 تقويم الكوبونات (4 أسواق) ↗", "url": LINK_DIVIDENDS},
            {"text": "💼 محفظتي وكوبوناتي ↗", "url": "https://egxbots.com/profile#portfolio"},
        ]
    ]
    free_buttons = [
        [{"text": "💰 تقويم الكوبونات وحاسبة أرباحك (4 أسواق) ↗", "url": LINK_DIVIDENDS}],
        [{"text": f"⚡ الباقات تبدأ من 100 ج.م (والشاملة {pro_price} ج.م) ↗", "url": LINK_PRICING}],
    ]
    free_chat = os.getenv("TELEGRAM_FREE_CHAT_ID", "-1002083067817_153").strip()

    if dry_run:
        return {"ok": True, "dry_run": True, "count": len(divs), "vip_preview": vip_html[:400]}

    vip_ok, vip_info = _telegram_send(VIP_CHAT_ID, vip_html, vip_buttons)
    free_ok, free_info = _telegram_send(free_chat, free_html, free_buttons)

    def _channel_result(ok: bool, chat_id: str, info: Any) -> Dict[str, Any]:
        result: Dict[str, Any] = {
            "ok": ok,
            "chat_id": chat_id,
            "msg_id": info if isinstance(info, int) else None,
        }
        if isinstance(info, dict):
            result["error"] = info
        return result

    return {
        "ok": bool(vip_ok and free_ok),
        "count": len(divs),
        "vip": _channel_result(vip_ok, VIP_CHAT_ID, vip_info),
        "free": _channel_result(free_ok, free_chat, free_info),
    }
