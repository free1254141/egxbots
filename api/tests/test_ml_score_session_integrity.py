"""Offline ML score stage / persistence regression on the actual source."""
import ast
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Optional, Any, Dict, List
from unittest.mock import Mock
import math
import sys
import threading
import pytest

ROOT = Path(__file__).resolve().parents[2]
SESSION = "2026-12-29"
OLD = "2026-12-28"


def load_functions(file, names, env):
    nodes = [node for node in ast.parse((ROOT / file).read_text()).body
             if isinstance(node, ast.FunctionDef) and node.name in names]
    assert {n.name for n in nodes} == set(names)
    for node in nodes:
        node.decorator_list = []
    exec(compile(ast.Module(body=nodes, type_ignores=[]), file, "exec"), env)
    return env


class DB:
    def __init__(self, rows, missing=()):
        self.rows = [dict(x) for x in rows]
        self.missing = set(missing)
        self.writes = []
        self.lock = threading.Lock()

    def table(self, name):
        assert name == "stock_technical_indicators"
        return Query(self)


class Query:
    def __init__(self, db):
        self.db, self.filters, self.payload, self.batch = db, {}, None, None

    def select(self, *_): return self
    def eq(self, key, val): self.filters[key] = val; return self
    def in_(self, key, vals): self.filters[key] = list(vals); return self
    def order(self, *_, **__): return self
    def limit(self, *_): return self
    def update(self, payload): self.payload = payload; return self
    def upsert(self, batch): self.batch = batch; return self

    def execute(self):
        with self.db.lock:
            if self.batch is not None:
                self.db.writes.extend(dict(x) for x in self.batch)
                return SimpleNamespace(data=self.batch)
            rows = [r for r in self.db.rows if all(
                r.get(k) in v if isinstance(v, list) else r.get(k) == v
                for k, v in self.filters.items())]
            if self.payload is not None:
                rows = [r for r in rows if r["symbol"] not in self.db.missing]
                for r in rows:
                    r.update(self.payload)
                    self.db.writes.append((r["symbol"], dict(self.payload), dict(self.filters)))
            return SimpleNamespace(data=[dict(x) for x in rows])


def make_scores(n, **extra):
    return [{"symbol": f"S{i}", "exchange": "EGX", "date": SESSION, "precision": .51+i/10000,
             "last_close": 10., "last_volume": 5000, **extra} for i in range(n)]


def response(rows, expected, *, complete=True, reason=None, reported=None):
    return {"results": rows, "scanned_count": len(rows),
            "scan_health": {"complete": complete, "reason": reason, "expected_active": expected,
                            "model_evaluated": len(rows) if reported is None else reported,
                            "status_counts": {"evaluated": len(rows), "stale_history": expected-len(rows)}}}


def run(monkeypatch, king, egx, n, missing=(), rows=None):
    import api.recommendation_freshness as freshness
    monkeypatch.setattr(freshness, "expected_session", lambda: SESSION)
    monkeypatch.setenv("PRICE_SYNC_MIN_COVERAGE", "0.8")
    db = DB(rows if rows is not None else [{"symbol": f"S{i}", "exchange":"EGX","date":SESSION,
                                           "close":10., "volume":5000} for i in range(n)], missing)
    calls = []
    def fake_scan(**kwargs):
        calls.append(kwargs)
        return king if kwargs["model_name"] == "KING.bin" else egx
    env = load_functions("api/update_ml_scores.py", {"_number","update_all_scores"}, {
        "isfinite": math.isfinite, "Optional":Optional,"ThreadPoolExecutor":ThreadPoolExecutor,
        "_init_supabase":Mock(), "_get_thread_local_supabase":lambda:db, "fast_scan":fake_scan})
    result = env["update_all_scores"](120)
    assert len(calls)==2
    assert all(c["required_session"]==c["to_date"]==SESSION and c["return_raw_prob"]
               and c["buy_threshold"]==0 and c["bulk_cache_ttl_seconds"]==120 for c in calls)
    return result, db


def test_actual_close_ratio_replay(monkeypatch):
    # Exact observed numerator, conservatively use the full 277 listing universe.
    rows = make_scores(229)
    result, db = run(monkeypatch,response(rows,277),response(rows,277),229)
    assert result["success"] and result["updated"] == 229
    assert result["coverage"]["total"]==277
    assert result["coverage"]["status_counts"]["king"]["stale_history"]==48
    assert len(db.writes)==229
    assert all(set(payload)=={"king_ai_score","egx_ai_score"} and q["date"]==SESSION
               and q["close"]==10. and q["volume"]==5000 for _,payload,q in db.writes)


def test_insufficient_coverage_fails_but_preserves_valid_pairs(monkeypatch):
    rows=make_scores(6)
    result,db=run(monkeypatch,response(rows,10,complete=False,reason="score_coverage_incomplete"),
                  response(rows,10,complete=False,reason="score_coverage_incomplete"),6)
    assert not result["success"] and result["updated"]==6 and len(db.writes)==6


def test_mismatched_pair_not_written(monkeypatch):
    king,egx=make_scores(9),make_scores(9)
    egx[0]["last_close"]=11.
    egx[-1]["symbol"]="S9"
    result,db=run(monkeypatch,response(king,10),response(egx,10),10)
    assert not result["success"] and result["updated"]==7
    assert not {"S0","S8","S9"} & {x[0] for x in db.writes}


@pytest.mark.parametrize("bad", [{"date":OLD},{"exchange":"TASI"},{"precision":float("nan")},{"last_volume":-1},
                                {"precision":True},{"last_close":0.0}])
def test_reject_bad_result(monkeypatch,bad):
    king,egx=make_scores(9),make_scores(9)
    king[0].update(bad)
    result,db=run(monkeypatch,response(king,10),response(egx,10),10)
    assert not result["success"] and not db.writes


def test_missing_scan_health_refuses_writes(monkeypatch):
    rows=make_scores(9)
    result,db=run(monkeypatch,{"results":rows},response(rows,10),9)
    assert not result["success"] and not db.writes


def test_real_write_failure_not_hidden(monkeypatch):
    rows=make_scores(9)
    result,db=run(monkeypatch,response(rows,10),response(rows,10),9,missing={"S0"})
    assert not result["success"] and result["updated"]==8
    assert len(db.writes)==8


def test_stale_date_and_changed_quote_cannot_receive_new_score(monkeypatch):
    rows=make_scores(9)
    stored=[{"symbol":f"S{i}","exchange":"EGX","date":SESSION,"close":10.,"volume":5000} for i in range(9)]
    stored[0]["date"]=OLD
    stored[1]["volume"]=6000
    result,db=run(monkeypatch,response(rows,10),response(rows,10),9,rows=stored)
    assert not result["success"] and result["updated"]==7
    assert not {"S0","S1"} & {x[0] for x in db.writes}


def test_duplicate_output_refused(monkeypatch):
    rows=make_scores(9)
    result,db=run(monkeypatch,response(rows+[rows[0]],10),response(rows,10),9)
    assert not result["success"] and not db.writes


def test_indicator_refresh_never_redates_old_scores():
    prior=[{"symbol":s,"exchange":"EGX","date":date,"close":10.,"volume":5000,
            "king_ai_score":.89,"egx_ai_score":.91}
           for s,date in (("OLD",OLD),("SAME",SESSION),("CHANGED",SESSION))]
    records=[{"symbol":s,"exchange":"EGX","date":SESSION,"close":close,"volume":5000}
             for s,close in (("OLD",10.),("SAME",10.),("CHANGED",10.5))]
    db=DB(prior)
    env=load_functions("api/daily_bot_run.py", {"_batch_upsert_indicators"},
                       {"supabase":db,"List":List,"Dict":Dict,"Any":Any,"prune_technical_indicators_to_latest":lambda:None})
    env["_batch_upsert_indicators"](records)
    by_symbol={r["symbol"]:r for r in db.writes}
    assert by_symbol["OLD"]["king_ai_score"] is None and by_symbol["OLD"]["egx_ai_score"] is None
    assert by_symbol["CHANGED"]["king_ai_score"] is None
    assert by_symbol["SAME"]["king_ai_score"]==.89 and by_symbol["SAME"]["egx_ai_score"]==.91
