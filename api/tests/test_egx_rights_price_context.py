"""Regression for raw share-price comparisons across an EGX rights detachment."""
from datetime import date
from types import SimpleNamespace
import asyncio

import pytest

from api.agentic_chat import rights_issue_evidence as evidence, tools_execution as tools
from api import scheduled_automations_worker as worker

EVENT = date(2026, 12, 30)
DAY = EVENT.isoformat()
PREV = "2026-12-29"
SOURCE = "https://beta.egx.com.eg/ar/news/299629"

TI = [
    {"symbol": "ELEC", "exchange": "EGX", "date": DAY, "close": .94, "change_pct": -39.74,
     "volume": 6436741, "rsi_14": 19.39, "ema_50": 1.5, "ema_200": 1.58, "r_vol": 2.1},
    {"symbol": "FWRY", "exchange": "EGX", "date": DAY, "close": 17.80, "change_pct": -.39,
     "volume": 3000000, "rsi_14": 39.5, "ema_50": 17.86, "ema_200": 18.01, "r_vol": 1.3},
]
PRICES = [
    {"symbol": "ELEC", "exchange": "EGX", "date": DAY, "close": .94, "high": .96, "low": .89, "volume": 6436741},
    {"symbol": "ELEC", "exchange": "EGX", "date": PREV, "close": 1.56, "high": 1.58, "low": 1.53, "volume": 44031223},
    {"symbol": "FWRY", "exchange": "EGX", "date": DAY, "close": 17.8, "high": 17.87, "low": 17.80, "volume": 3000000},
    {"symbol": "FWRY", "exchange": "EGX", "date": PREV, "close": 17.87, "high": 17.89, "low": 17.67, "volume": 1824604},
]
POSITIONS = [
    {"symbol": "ELEC", "quantity": 30000, "entry_price": 1.633},
    {"symbol": "FWRY", "quantity": 10, "entry_price": 16},
]

def filing(symbol="ELEC", **kwargs):
    return {"status": "verified", "symbol": symbol, "record_date": PREV,
            "published_date": "2026-12-17", "source_url": SOURCE, **kwargs}


class FakeQuery:
    def __init__(self, tables, name):
        self.rows = [dict(row) for row in tables.get(name, [])]

    def select(self, *args): return self
    def eq(self, field, value):
        self.rows = [row for row in self.rows if row.get(field) == value]
        return self
    def in_(self, field, values):
        self.rows = [row for row in self.rows if row.get(field) in values]
        return self
    def gte(self, field, value):
        self.rows = [row for row in self.rows if row.get(field) is not None and row[field] >= value]
        return self
    def or_(self, *args): return self
    def limit(self, n):
        self.rows = self.rows[:n]
        return self
    def order(self, field, desc=False, **kwargs):
        self.rows.sort(key=lambda row: row.get(field) or 0, reverse=desc)
        return self
    @property
    def not_(self): return self
    def is_(self, *args): return self
    def execute(self): return SimpleNamespace(data=self.rows)


class FakeDB:
    def __init__(self, extra=None):
        self.tables = {"stock_prices": PRICES, "stock_technical_indicators": TI, **(extra or {})}
    def from_(self, name):
        return FakeQuery(self.tables, name)


@pytest.fixture
def sources(monkeypatch):
    hits = []
    cls = evidence.datetime
    class Clock(cls):
        @classmethod
        def now(cls_, tz=None):
            return cls(2026, 12, 30, 10, 40, tzinfo=tz)
    def resolve(symbol, today):
        hits.append((symbol, today))
        return filing() if symbol == "ELEC" else {"status": "unavailable"}
    monkeypatch.setattr(evidence, "datetime", Clock)
    monkeypatch.setattr(evidence, "resolve_egx_rights_terms", resolve)
    return hits


def test_verified_case_requires_exact_source_session_no_adjusted_return(sources):
    out = evidence.rights_price_contexts(TI)
    assert sources == [("ELEC", EVENT)]
    ctx = out["ELEC"]
    assert ctx["status"] == "verified_rights_basis_change"
    assert ctx["source_url"] == SOURCE
    assert ctx["raw_change_at_break_pct"] == -39.74
    assert ctx["adjusted_change_pct"] is None
    assert ctx["eligibility_verified"] is False
    assert "FWRY" not in out
    assert not evidence.rights_price_contexts(TI, market="TADAWUL")


def test_record_day_and_other_market_cannot_assert_detachment(sources):
    ctx = evidence.rights_price_contexts([{**TI[0], "date": PREV}])["ELEC"]
    assert ctx["status"] == "price_basis_unverified"
    assert ctx["source_url"] is None
    assert evidence.rights_price_contexts([{**TI[0], "exchange":"TADAWUL"}]) == {}


def test_only_two_official_calls_even_for_many_raw_gaps(sources):
    rows = [{**TI[0], "symbol": sym} for sym in ["ELEC", "ZZZE", "ZZZD", "ZZZC", "ZZZB", "ZZZA"]]
    out = evidence.rights_price_contexts(rows)
    assert len(sources) == 2
    assert len(out) == 6
    assert all(row["adjusted_change_pct"] is None for row in out.values())
    assert all(row["source_url"] is None for sym, row in out.items() if sym != "ELEC")


def test_dated_history_keeps_portfolio_warning_but_not_next_session_return(sources):
    later = date(2026, 12, 31)
    prices = [{**PRICES[0], "date": later.isoformat(), "close": .96}, *PRICES[:2]]
    out = evidence.rights_price_contexts(
        [{**TI[0], "date": later.isoformat(), "change_pct": 2.13}],
        today=later, bars_by_symbol={"ELEC": prices},
    )
    assert out["ELEC"]["event_session_comparison_withheld"] is False
    assert out["ELEC"]["position_profit_comparable"] is False
    row = evidence.apply_rights_price_context({"symbol":"ELEC", "change_pct":2.13}, out["ELEC"])
    assert row["change_pct"] == 2.13


def test_market_and_scan_exclude_raw_drop_from_rank_but_keep_notice(sources, monkeypatch):
    data = FakeDB({"stock_prices":[*PRICES, {"symbol":"EGX30","exchange":"INDX","close":50832.3,"date":DAY}]})
    monkeypatch.setattr(tools, "_get_sb", lambda: data)
    monkeypatch.setattr(tools, "_get_latest_table_date", lambda *args, **kwargs: DAY)
    monkeypatch.setattr(tools, "get_exchange_session_state", lambda m: {"today_str":DAY, "is_live_session":True})
    market = asyncio.run(tools.dispatch_tool("get_market", {"market":"EGX"}))
    assert [r["symbol"] for r in market["top_losers"]] == ["FWRY"]
    assert market["corporate_action_price_contexts"][0]["source_url"] == SOURCE
    scan = asyncio.run(tools.dispatch_tool("get_technical_scan", {"market":"EGX","preset":"top_losers"}))
    assert [r["symbol"] for r in scan["stocks"]] == ["FWRY"]
    assert scan["corporate_action_price_contexts"][0]["source_url"] == SOURCE


def test_portfolio_view_keeps_quote_and_unaffected_position_but_no_synthetic_pnl(sources, monkeypatch):
    monkeypatch.setattr(tools, "_resolve_symbol_and_market", lambda sym, *a: (sym, "EGX"))
    result = tools._build_portfolio_view_payload(FakeDB(), POSITIONS, [], 100.0)
    by_sym = {p["symbol"]:p for p in result["positions"]}
    assert by_sym["ELEC"]["last_price"] == .94
    assert by_sym["ELEC"]["market_value"] == 28200
    assert by_sym["ELEC"]["profit_pct"] is None
    assert by_sym["ELEC"]["change_pct"] is None
    assert by_sym["ELEC"]["corporate_action_price_context"]["source_url"] == SOURCE
    assert by_sym["FWRY"]["profit_pct"] == 11.25
    assert result["totals"]["profit_value"] is None
    assert result["totals"]["incomparable_profit_positions_count"] == 1
    assert result["totals"]["losing_positions_count"] == 0


def test_automation_snapshot_not_report_raw_portfolio_loss(sources, monkeypatch):
    def req(uri, **kwargs):
        table = uri.split("?", 1)[0]
        return {"positions": POSITIONS, "stock_technical_indicators": TI, "stock_prices": PRICES}.get(table, [])
    monkeypatch.setattr(worker, "_supabase_request", req)
    monkeypatch.setattr(worker, "_market_supabase_request", req)
    monkeypatch.setattr(worker, "_extract_symbols_from_text", lambda *args, **kwargs: ([], {}))
    snapshot = worker._build_automation_snapshot_context(
        [], prompt="حلل محفظتي", user_id="fake-isolated-qa-account", in_trading_hours=True, market="EGX"
    )
    assert SOURCE in snapshot.brief_text
    assert "ربح أو خسارة المركز غير قابلة للحسم" in snapshot.brief_text
    assert "خاسر -42.4" not in snapshot.brief_text
    assert "ملخص القيمة والأوزان" not in snapshot.brief_text
    elems = snapshot.grounded_payloads[0]["stocks"]
    assert next(row for row in elems if row["symbol"] == "ELEC")["change_pct"] is None
    assert next(row for row in elems if row["symbol"] == "FWRY")["change_pct"] == -.39



def test_stock_tool_neither_relabels_nor_quantifies_the_raw_break_as_return(sources, monkeypatch):
    data = FakeDB()
    monkeypatch.setattr(tools, "_get_sb", lambda: data)
    monkeypatch.setattr(tools, "_egx_session_quotes", lambda symbols: {})
    monkeypatch.setattr(tools, "_lookup_upcoming_dividend", lambda *args: None)
    monkeypatch.setattr(tools, "_get_tool_cached", lambda key: None)
    monkeypatch.setattr(tools, "_set_tool_cached", lambda *args: None)
    result = asyncio.run(tools.dispatch_tool("get_stock", {"market":"EGX","symbols":["ELEC","FWRY"]}))
    rows = {r["symbol"]: r for r in result["stocks"]}
    assert rows["ELEC"]["close"] == .94
    assert rows["ELEC"]["change_pct"] is None
    assert rows["ELEC"]["change_pct_rankable"] is False
    assert rows["ELEC"]["corporate_action_price_context"]["source_url"] == SOURCE
    assert rows["ELEC"]["indicator_price_basis_verified"] is False
    assert "quant_intelligence" not in rows["ELEC"]
    assert rows["FWRY"]["change_pct"] == -.39


def test_cold_perf_utils_import_does_not_cycle_into_rights_context(tmp_path):
    """Production imports perf_utils before agentic_chat's router; test fresh interpreter."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    dummy = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJyb2xlIjoiYW5vbiJ9.dW51c2Vk"
    env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": str(root),
        "SUPABASE_URL": "https://qa.invalid",
        "SUPABASE_KEY": dummy,
        "SUPABASE_SERVICE_ROLE_KEY": dummy,
        "DEEPSEEK_API_KEY": "qa-only",
        "HOME": str(tmp_path),
        "USERPROFILE": str(tmp_path),
        "TEMP": str(tmp_path),
        "TMP": str(tmp_path),
    }
    # Windows DLL loading needs these OS paths. Inherit no app secrets.
    for key in ("SystemRoot", "WINDIR"):
        if os.name == "nt" and key in os.environ:
            env[key] = os.environ[key]
    script = """
import socket
def deny(*args, **kwargs):
    raise RuntimeError('external network blocked')
socket.socket.connect = socket.socket.connect_ex = socket.socket.sendto = deny
from api.perf_utils import SingleFlight
from api.agentic_chat import rights_issue_evidence
first = rights_issue_evidence._rights_price_single_flight()
assert isinstance(first, SingleFlight)
assert first is rights_issue_evidence._rights_price_single_flight()
"""
    proc = subprocess.run([sys.executable, "-c", script], cwd=root, env=env, capture_output=True, text=True, timeout=25)
    assert proc.returncode == 0, proc.stderr
