"""
scripts/portfolio_state_simulator.py
Multi-Channel Stateful Portfolio Lifecycle Simulator (Zero LLM / DB cost).

Exercises 14 sequential stateful operations across:
1. Website Auth Engine (`positions` + `profiles.cash_balance`)
2. Telegram Unlinked Private Engine (`telegram_vip_chat_state.portfolio_state`)
3. Telegram Group Privacy Shield (`_GROUP_PORTFOLIO_BLOCKED_CTX`)

Verifies weighted-average entry, EGP sell cash settlement, USD sell isolation,
Sharia rotation wealth preservation, cross-market separation, missing-price
fail-closed behavior, Smart DCA gates, and anti-injection write guards.
"""

from __future__ import annotations

import os
import sys
from typing import Any, Dict, List
from unittest import mock

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from api.agentic_chat.tools_execution import (
    _GROUP_PORTFOLIO_BLOCKED_CTX,
    _TG_PORTFOLIO_CTX,
    _sync_calculate_position,
    _sync_manage_portfolio,
    _sync_optimize_portfolio,
)


def _dates(n: int = 24) -> List[str]:
    return [f"2026-10-{d:02d}" for d in range(1, n + 1)]


class _StatefulInMemoryDB:
    """Transactional in-memory Supabase double for portfolio & market tables."""

    def __init__(self) -> None:
        self.tables: Dict[str, List[Dict[str, Any]]] = {
            "positions": [],
            "profiles": [{"id": "sim-web-1", "cash_balance": 10000.0}],
            "telegram_vip_chat_state": [{"telegram_user_id": 888777666, "portfolio_state": {"cash_balance": 5000.0, "positions": []}}],
            "stocks": [
                {"symbol": "TMGH", "name_ar": "طلعت مصطفى", "exchange": "EGX", "sector": "Real Estate"},
                {"symbol": "HDBK", "name_ar": "بنك التعمير والإسكان", "exchange": "EGX", "sector": "Banks"},
                {"symbol": "ABUK", "name_ar": "أبوقير للأسمدة", "exchange": "EGX", "sector": "Basic Resources"},
                {"symbol": "FAITA", "name_ar": "بنك فيصل دولار", "exchange": "EGX", "sector": "Banks"},
                {"symbol": "MPCO", "name_ar": "المنصورة للدواجن", "exchange": "EGX", "sector": "Food"},
                {"symbol": "2222", "name_ar": "أرامكو السعودية", "exchange": "TADAWUL", "sector": "Energy"},
            ],
            "stock_technical_indicators": [
                {"symbol": "TMGH", "close": 85.0, "rsi_14": 54.0, "ema_50": 80.0, "ema_200": 70.0, "r_vol": 1.3, "atr_14": 1.8, "bb_lower": 81.0, "bb_upper": 92.0, "king_ai_score": 0.72, "exchange": "EGX", "date": "2026-12-02"},
                {"symbol": "HDBK", "close": 52.0, "rsi_14": 56.0, "ema_50": 49.0, "ema_200": 44.0, "r_vol": 1.2, "atr_14": 1.0, "bb_lower": 49.5, "bb_upper": 56.0, "king_ai_score": 0.68, "exchange": "EGX", "date": "2026-12-02"},
                {"symbol": "ABUK", "close": 70.0, "rsi_14": 46.0, "ema_50": 72.0, "ema_200": 68.0, "r_vol": 1.1, "atr_14": 1.4, "bb_lower": 67.5, "bb_upper": 76.0, "king_ai_score": 0.64, "exchange": "EGX", "date": "2026-12-02"},
                {"symbol": "FAITA", "close": 1.05, "rsi_14": 52.0, "ema_50": 1.02, "ema_200": 0.99, "r_vol": 1.1, "atr_14": 0.02, "bb_lower": 1.01, "bb_upper": 1.10, "king_ai_score": 0.61, "exchange": "EGX", "date": "2026-12-02"},
                {"symbol": "MPCO", "close": 11.0, "rsi_14": 38.0, "ema_50": 12.2, "ema_200": 13.5, "r_vol": 0.9, "atr_14": 0.4, "bb_lower": 10.4, "bb_upper": 12.1, "king_ai_score": 0.30, "exchange": "EGX", "date": "2026-12-02"},
                {"symbol": "2222", "close": 28.0, "rsi_14": 53.0, "ema_50": 27.2, "ema_200": 26.0, "r_vol": 1.2, "atr_14": 0.4, "bb_lower": 27.0, "bb_upper": 29.5, "king_ai_score": 0.66, "exchange": "TADAWUL", "date": "2026-12-02"},
            ],
            "stock_fundamentals": [
                {"symbol": "TMGH", "exchange": "EGX", "fund_score": 82.0, "data": {"eps": 6.2, "peRatio": 13.7, "roe": 21.0}},
                {"symbol": "HDBK", "exchange": "EGX", "fund_score": 79.0, "data": {"eps": 12.0, "peRatio": 4.3, "roe": 26.0}},
                {"symbol": "ABUK", "exchange": "EGX", "fund_score": 76.0, "data": {"eps": 8.0, "peRatio": 8.8, "roe": 24.0}},
                {"symbol": "FAITA", "exchange": "EGX", "fund_score": 75.0, "data": {"eps": 0.21, "peRatio": 5.0, "roe": 18.0}},
                {"symbol": "MPCO", "exchange": "EGX", "fund_score": 32.0, "data": {"eps": -0.20, "peRatio": -55.0, "roe": -18.0}},
                {"symbol": "2222", "exchange": "TADAWUL", "fund_score": 84.0, "data": {"eps": 1.8, "peRatio": 15.5, "roe": 22.0}},
            ],
            "stock_scans_summary": [],
            "stock_prices": [],
        }
        dates = _dates(24)
        for row in self.tables["stock_technical_indicators"]:
            sym, px, ex = row["symbol"], row["close"], row["exchange"]
            for idx, d in enumerate(dates):
                c = round(px * (1.0 + ((idx % 4) - 1.5) * 0.004), 4)
                self.tables["stock_prices"].append({
                    "symbol": sym,
                    "exchange": ex,
                    "date": d,
                    "high": round(c * 1.01, 4),
                    "low": round(c * 0.99, 4),
                    "close": c,
                    "volume": 650000,
                })
        self._id_seq = 1

    def from_(self, name: str):
        db = self

        class _Q:
            def __init__(self) -> None:
                self._eqs: List[tuple] = []
                self._ins: List[tuple] = []
                self._op = "select"
                self._payload: Any = None
                self._limit: int = 1000

            def select(self, *_a, **_kw): return self
            def eq(self, col, val): self._eqs.append((col, val)); return self
            def in_(self, col, vals): self._ins.append((col, set(vals))); return self
            def gte(self, *_a, **_kw): return self
            def order(self, *_a, **_kw): return self
            def limit(self, n): self._limit = int(n); return self

            def insert(self, payload):
                self._op = "insert"
                self._payload = dict(payload)
                return self

            def update(self, payload):
                self._op = "update"
                self._payload = dict(payload)
                return self

            def upsert(self, payload, **_kw):
                self._op = "upsert"
                self._payload = dict(payload)
                return self

            def delete(self):
                self._op = "delete"
                return self

            def _matches(self, r: Dict[str, Any]) -> bool:
                for col, val in self._eqs:
                    if r.get(col) != val:
                        return False
                for col, vals in self._ins:
                    if r.get(col) not in vals:
                        return False
                return True

            def execute(self):
                rows = db.tables.setdefault(name, [])
                if self._op == "insert":
                    row = dict(self._payload)
                    if "id" not in row:
                        row["id"] = f"sim-{db._id_seq}"
                        db._id_seq += 1
                    rows.append(row)
                    return type("R", (), {"data": [row]})()
                if self._op == "update":
                    matched = []
                    for r in rows:
                        if self._matches(r):
                            r.update(self._payload)
                            matched.append(dict(r))
                    return type("R", (), {"data": matched})()
                if self._op == "upsert":
                    tid = self._payload.get("telegram_user_id")
                    for r in rows:
                        if tid is not None and r.get("telegram_user_id") == tid:
                            r.update(self._payload)
                            return type("R", (), {"data": [dict(r)]})()
                    rows.append(dict(self._payload))
                    return type("R", (), {"data": [dict(self._payload)]})()
                if self._op == "delete":
                    db.tables[name] = [r for r in rows if not self._matches(r)]
                    return type("R", (), {"data": []})()
                matched = [dict(r) for r in rows if self._matches(r)][:self._limit]
                return type("R", (), {"data": matched})()

        return _Q()


def run_simulation() -> int:
    db = _StatefulInMemoryDB()
    web_uid = "sim-web-1"
    tg_uid = 888777666

    with (
        mock.patch("api.agentic_chat.tools_execution._get_sb", return_value=db),
        mock.patch("api.agentic_chat.tools_execution._get_sb_for_market", return_value=db),
        mock.patch("api.agentic_chat.tools_execution._saudi_ti_select_and_order", return_value=("symbol,date,close,rsi_14,ema_50,ema_200,atr_14,exchange", "date")),
        mock.patch("api.routers.offload_public._get_fair_value", return_value={"stocks": []}),
    ):
        # 1. Data validation works (needs_clarification) + ZERO regex keyword blocking on cash/write ops
        nc = _sync_manage_portfolio(web_uid, "buy", symbol="TMGH", quantity=None, price=80.0, user_prompt="")
        assert nc["status"] == "needs_clarification", f"Step 1a failed: {nc}"

        dc = _sync_manage_portfolio(web_uid, "deduct_cash", cash_amount=3309.57, user_prompt="خصمو3309.57")
        assert dc["status"] == "success" and dc["cash_after"] == 6690.43, f"Step 1b failed: {dc}"

        ac = _sync_manage_portfolio(web_uid, "add_cash", cash_amount=3309.57, user_prompt="رجع السيولة")
        assert ac["status"] == "success" and ac["cash_after"] == 10000.0, f"Step 1c failed: {ac}"

        # 2. Website buys HDBK, atomic buy(deduct_from_cash=True), update warning & revert, TMGH, FAITA
        b1 = _sync_manage_portfolio(web_uid, "buy", symbol="HDBK", quantity=1000, price=50.0, user_prompt="سجل شراء 1000 سهم HDBK على 50")
        b1_cash = _sync_manage_portfolio(
            web_uid, "buy", symbol="HDBK", quantity=100, price=45.0, user_prompt="", deduct_from_cash=True
        )
        assert b1_cash["status"] == "success"
        assert b1_cash["trade_summary"]["cash_after"] == 5500.0
        assert b1_cash["trade_summary"]["cash_after_already_deducted"] is True
        assert b1_cash["trade_summary"]["avg_price_direction"] == "decreased"
        assert b1_cash["updated_portfolio_totals"]["cash_balance"] == 5500.0
        # Quantity-only update warns to also restore original price; then full revert restores clean state
        upd_warn = _sync_manage_portfolio(web_uid, "update", symbol="HDBK", quantity=1000, user_prompt="الغاء شراء اليوم")
        assert upd_warn["status"] == "success" and "note_ar" in upd_warn
        upd_fix = _sync_manage_portfolio(web_uid, "update", symbol="HDBK", quantity=1000, price=50.0, user_prompt="رجع المتوسط الأصلي")
        assert upd_fix["status"] == "success" and upd_fix["trade_summary"]["new_avg_price"] == 50.0
        _sync_manage_portfolio(web_uid, "add_cash", cash_amount=4500.0, user_prompt="")

        b2 = _sync_manage_portfolio(web_uid, "buy", symbol="TMGH", quantity=500, price=80.0, user_prompt="سجل شراء 500 سهم TMGH على 80")
        b3 = _sync_manage_portfolio(
            web_uid, "buy", symbol="FAITA", quantity=1000, price=1.00, user_prompt="من الكاش", deduct_from_cash=True
        )
        assert b1["status"] == "success" and b2["status"] == "success" and b3["status"] == "success"
        assert b3["currency"] == "$" and b3["trade_summary"]["cash_after"] == 10000.0
        assert b3["trade_summary"]["cash_after_already_deducted"] is False

        # 3. Website partial sell on TMGH increases EGP cash accurately (10,000 + 200*85 = 27,000)
        s1 = _sync_manage_portfolio(web_uid, "sell", symbol="TMGH", quantity=200, price=85.0, user_prompt="سجل بيع 200 سهم TMGH على 85")
        assert s1["status"] == "success"
        assert s1["trade_summary"]["cash_after"] == 27000.0
        assert s1["trade_summary"]["cash_after_already_includes_proceeds"] is True

        # 4. Website sell on USD FAITA does NOT pollute EGP cash (stays 27,000)
        s2 = _sync_manage_portfolio(web_uid, "sell", symbol="FAITA", quantity=200, price=1.05, user_prompt="سجل بيع 200 سهم FAITA على 1.05")
        assert s2["status"] == "success" and s2["currency"] == "$"
        assert s2["trade_summary"]["cash_after"] == 27000.0
        assert s2["trade_summary"]["cash_after_already_includes_proceeds"] is False

        # 5. Website multi-currency view separates EGX ($) cleanly from EGX (ج.م)
        vw = _sync_manage_portfolio(web_uid, "view")
        assert vw["totals"]["has_multi_currency"] is True
        assert "EGX ($)" in vw["totals_by_market"]
        assert abs(vw["totals_by_market"]["EGX ($)"]["market_value"] - (800 * 1.05)) < 0.2

        # 6. Saved portfolio Sharia optimization preserves HDBK (52,000) wealth & emits SELL
        opt_sh = _sync_optimize_portfolio(web_uid, use_my_portfolio=True, sharia_only=True, market="EGX")
        assert opt_sh["status"] == "success"
        assert "FAITA" in (opt_sh.get("excludedDifferentCurrency") or [])
        assert opt_sh["optimization"]["totalCapital"] > 95000.0
        assert "HDBK" in opt_sh["optimization"]["tradeSummary"]["sellSymbols"]

        # 7. Cross-market isolation on TMGH + 2222
        opt_cm = _sync_optimize_portfolio(None, symbols=["TMGH", "2222"], capital=80000.0)
        assert opt_cm["status"] == "success" and opt_cm["exchange"] == "EGX"
        assert [x["symbol"] for x in opt_cm["excludedCrossMarket"]] == ["2222"]

        # 8. Telegram unlinked private portfolio flow (set_cash, buy, partial sell, weighted avg)
        tok = _TG_PORTFOLIO_CTX.set(tg_uid)
        try:
            tg_b1 = _sync_manage_portfolio(None, "buy", symbol="ABUK", quantity=200, price=80.0, user_prompt="اشتريت 200 ABUK على 80")
            tg_b2 = _sync_manage_portfolio(None, "buy", symbol="ABUK", quantity=200, price=90.0, user_prompt="اشتريت 200 ABUK على 90")
            assert tg_b1["status"] == "success" and tg_b2["status"] == "success"
            tg_vw = _sync_manage_portfolio(None, "view")
            abuk_row = next(p for p in tg_vw["positions"] if p["symbol"] == "ABUK")
            assert abuk_row["quantity"] == 400.0 and abuk_row["entry_price"] == 85.0

            # Top-up optimization preserves TG cash (5000) + ABUK (400*70=28,000) + top-up (10,000) = 43,000
            tg_opt = _sync_optimize_portfolio(None, use_my_portfolio=True, capital=10000.0, objective="min_risk")
            assert tg_opt["status"] == "success"
            assert abs(tg_opt["optimization"]["totalCapital"] - 43000.0) < 1.0
        finally:
            _TG_PORTFOLIO_CTX.reset(tok)

        # 9. Telegram Group Privacy Shield blocks both manage_portfolio & optimize_portfolio(use_my_portfolio=True)
        grp_tok = _GROUP_PORTFOLIO_BLOCKED_CTX.set(True)
        try:
            g1 = _sync_manage_portfolio(web_uid, "view")
            g2 = _sync_optimize_portfolio(web_uid, use_my_portfolio=True)
            assert g1["status"] == "redirect_private" and g2["status"] == "redirect_private"
        finally:
            _GROUP_PORTFOLIO_BLOCKED_CTX.reset(grp_tok)

        # 10. calculate_position Smart DCA allowed on healthy ABUK, blocked on loss-making MPCO, error on ZZZX
        dca_ok = _sync_calculate_position("ABUK", quantity=400, entry_price=85.0, dca_budget=15000.0)
        assert dca_ok["status"] == "success" and dca_ok["smart_dca_plan"]["dca_allowed"] is True

        dca_bad = _sync_calculate_position("MPCO", quantity=1000, entry_price=16.0, dca_budget=10000.0)
        assert dca_bad["status"] == "success" and dca_bad["smart_dca_plan"]["dca_allowed"] is False

        missing_err = _sync_calculate_position("ZZZX", quantity=500, entry_price=40.0)
        assert missing_err["status"] == "error"

    print("[PASS] portfolio_state_simulator passed all 10 multi-channel stateful lifecycle stages.")
    return 0


if __name__ == "__main__":
    raise SystemExit(run_simulation())
