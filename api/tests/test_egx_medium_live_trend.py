"""Offline, synthetic regression tests for live EGX Medium management."""
import ast
from copy import deepcopy
import datetime as dt
from datetime import datetime
import importlib
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from api import recommendation_freshness
from api.manual_medium_intraday import MODE, PROVIDER, VERSION, compare_same_day_verified_point
from api.manual_medium_observed_exit import _close_decision, _persist_point
from api.manual_medium_observed_lifecycle import evaluate_observed_next_day
from api.recommendation_policy import LIVE_MEDIUM_TREND_VERSION, evaluate_bars

ENTRY = "2026-12-27"
NEXT = "2026-12-28"
THIRD = "2026-12-29"
PLAN_ID = "2c8887d7-5982-475f-95cf-6cf8ccd187b1"
BATCH_ID = "22b8292c-4bcb-49d0-af77-d7d52910dc44"


def stamp(value):
    return datetime.fromisoformat(value + "+00:00")


def daily(day, opening=100, high=103, low=96, close=100, volume=1000):
    return dict(date=day, symbol="TEST", exchange="EGX", open=opening, high=high, low=low,
                close=close, volume=volume, updated_at=f"{day}T13:00:00+00:00")


def evaluate(bars, *, latest=NEXT, target=110, stop=95, cursor=ENTRY, **kwargs):
    return evaluate_bars(entry=100, target=target, stop=stop, bars=bars,
                         entry_date=ENTRY, cursor=cursor, live_medium_trend_session=latest, **kwargs)


def record():
    receipt = dict(version=VERSION,source=PROVIDER,exchange="EGX",symbol="TEST",price="100",
                   as_of=f"{ENTRY}T08:10:00+00:00",recorded_at=f"{ENTRY}T08:25:00+00:00",
                   execution="observed_price_not_broker_fill",quote_delay_seconds=900,update_mode=MODE)
    src = dict(kind="manual", watch_plan_id=PLAN_ID)
    snap = dict(price_date=ENTRY, entry_price=100, stop_loss=95, target_price=110, quote_receipt=receipt)
    rec = dict(id="12", status="open", is_public=True, signal="BUY", exchange="EGX", model_name="manual_reviewed",
               symbol="TEST", batch_id=BATCH_ID, precision=None,risk_adjusted_return=None,
               entry_price=100, stop_loss=95,target_price=110, created_at=f"{ENTRY}T08:26:00+00:00",
               updated_at=f"{ENTRY}T08:26:00",
               rich_details=dict(recommendation_source=src, entry_snapshot=snap,
                                 recommendation_policy={"max_sessions":1}, evaluation={"last_evaluated_date":ENTRY}))
    claim = dict(status="confirmed", row_id=rec["id"], batch_id=BATCH_ID, plan_id=PLAN_ID,
                 proposed=dict(rich_details=deepcopy(rec["rich_details"])),quote_receipt=receipt)
    return rec, claim


def intraday_point(mark, market_time="09:00:00", rec=None):
    rec = rec or record()[0]
    return compare_same_day_verified_point(
        rec["rich_details"]["entry_snapshot"]["quote_receipt"],
        dict(observation_provider=PROVIDER,update_mode=MODE,data_delay_seconds=900,
             price_as_of_verified=True,ohlc_verified=True,symbol="TEST",exchange="EGX",
             price_as_of=f"{ENTRY}T{market_time}+00:00", open=100, high=150, low=80,close=mark,volume=2000),
        stamp(f"{ENTRY}T09:15:00"), published_at=rec["created_at"], target=rec["target_price"],
        stop=rec["stop_loss"], stop_only=True,
        last_seen=rec["rich_details"]["evaluation"].get("last_intraday_observed_at"),
    )


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        at=stamp(f"{THIRD}T13:30:00")
        return at.astimezone(tz) if tz else at.replace(tzinfo=None)


class MemoryTable:
    """In-memory version-aware query; no external client or delivery."""
    def __init__(self, row):
        self.row = row
        self.filters = {}
        self.pending = None

    def select(self, _fields):
        return self

    def update(self, values):
        self.pending = deepcopy(values)
        return self

    def eq(self, field, value):
        self.filters[field] = value
        return self

    def limit(self, _count):
        return self

    def execute(self):
        if not all(self.row.get(k)==v for k,v in self.filters.items()):
            return SimpleNamespace(data=[])
        if self.pending:
            self.row.update(self.pending)
        return SimpleNamespace(data=[deepcopy(self.row)])


class LiveMediumTrendTests(unittest.TestCase):
    def test_next_session_max_duration_and_weak_sector_never_close(self):
        out=evaluate([daily(ENTRY),daily(NEXT)],max_sessions=1,
            sector_risk_by_date={NEXT:{"Real Estate":{"stress":True}}},
            recommendation_sector="Real Estate",recommendation_symbol="TEST",
            weak_symbols_by_date={NEXT:{"TEST"}})
        self.assertEqual(out["status"],"open")
        self.assertEqual(out["cursor"],NEXT)
        self.assertIsNone(out["exit_reason"])
        self.assertEqual(out["adjustments"],[])

    def test_reaches_target_ratchets_both_and_ignores_earlier_low(self):
        out=evaluate([daily(ENTRY),daily(NEXT,100,113,96,112)])
        self.assertEqual(out["status"],"open")
        self.assertEqual(out["target_price"],118.65)
        self.assertEqual(out["stop_loss"],106)
        self.assertEqual(out["adjustments"][0]["policy_version"],LIVE_MEDIUM_TREND_VERSION)
        self.assertEqual(out["adjustments"][0]["effective_after"],NEXT)

    def test_target_high_does_not_raise_stop_from_price_already_given_back(self):
        out=evaluate([daily(ENTRY),daily(NEXT,100,113,96,100)])
        self.assertEqual(out["status"],"open")
        self.assertEqual(out["target_price"],118.65)
        self.assertEqual(out["stop_loss"],95)

    def test_stop_never_retracted_and_touch_does_not_break(self):
        bars = [daily(ENTRY),daily(NEXT,100,113,96,112),daily(THIRD,108,109,106,107)]
        out=evaluate(bars,latest=THIRD,target=118.65,stop=106,cursor=NEXT)
        self.assertEqual(out["status"],"open")
        self.assertEqual(out["stop_loss"],106)
        self.assertEqual(out["target_price"],118.65)
        self.assertEqual(out["adjustments"],[])

    def test_verified_stop_breach_wins_even_if_open_above_target(self):
        out=evaluate([daily(ENTRY),daily(NEXT,111,115,94,100)])
        self.assertEqual(out["exit_reason"],"stop_hit")
        self.assertEqual(out["status"],"loss")
        self.assertEqual(out["exit_price"],95)
        self.assertEqual(out["adjustments"],[])

    def test_verified_gap_below_stop_uses_gap_not_fake_stop_fill(self):
        out=evaluate([daily(ENTRY),daily(NEXT,93,101,90,97)])
        self.assertEqual(out["exit_reason"],"stop_hit")
        self.assertEqual(out["exit_price"],93)

    def test_entry_day_and_uncertified_backfill_cannot_close_or_ratchet(self):
        bars=[daily(ENTRY,100,160,80,100),daily(NEXT,101,150,80,100),daily(THIRD,100,103,96,100)]
        out=evaluate(bars,latest=THIRD)
        self.assertEqual(out["status"],"open")
        self.assertEqual(out["adjustments"],[])
        self.assertEqual(out["stop_loss"],95)
        self.assertEqual(out["target_price"],110)

    def test_replay_same_session_and_zero_volume_cannot_update(self):
        for out in (evaluate([daily(ENTRY),daily(NEXT,100,130,90,115)],cursor=NEXT),
                    evaluate([daily(ENTRY),daily(NEXT,100,130,90,115,volume=0)])):
            self.assertIsNone(out["last_close"])
            self.assertEqual(out["adjustments"],[])
            self.assertIsNone(out["exit_reason"])

    def test_offline_replay_still_uses_original_target_policy(self):
        out=evaluate([daily(ENTRY),daily(NEXT,100,113,96,112)],latest=None)
        self.assertEqual(out["exit_reason"],"target_hit")
        self.assertEqual(out["exit_price"],110)

    def test_entry_day_valid_later_point_ratchets_persists_and_next_point_can_stop(self):
        rec,_claim=record()
        saved=deepcopy(rec)
        client=SimpleNamespace(table=lambda _name:MemoryTable(saved))
        decision=intraday_point(112,rec=rec)
        self.assertEqual(decision["status"],"holding")
        result=_persist_point(client,rec,decision,stamp(f"{ENTRY}T09:15:01"))
        self.assertEqual(result["reason"],"verified_trend_levels_raised")
        self.assertEqual(saved["status"],"open")
        self.assertEqual(saved["target_price"],117.6)
        self.assertEqual(saved["stop_loss"],106)
        self.assertEqual(saved["rich_details"]["entry_snapshot"],rec["rich_details"]["entry_snapshot"])
        self.assertEqual(intraday_point(105,rec=saved)["reason"],"same_or_pre_publication_quote")
        later=compare_same_day_verified_point(saved["rich_details"]["entry_snapshot"]["quote_receipt"],
          dict(observation_provider=PROVIDER,update_mode=MODE,data_delay_seconds=900,price_as_of_verified=True,
               ohlc_verified=True,price_as_of=f"{ENTRY}T09:05:00+00:00",close=105,open=100,low=80,high=150,volume=100),
          stamp(f"{ENTRY}T09:20:00"),published_at=saved["created_at"],target=saved["target_price"],
          stop=saved["stop_loss"],last_seen=f"{ENTRY}T09:00:00+00:00",stop_only=True)
        self.assertEqual(later["status"],"verified_exit_point")
        self.assertEqual(later["reason"],"observed_stop_hit")
        with patch("api.recommendation_events.record_event",return_value={"id":"offline-event"}) as event:
            closed=_persist_point(client,deepcopy(saved),later,stamp(f"{ENTRY}T09:20:01"))
        self.assertEqual(closed["status"],"closed_observed")
        self.assertEqual(saved["exit_price"],105)
        self.assertEqual(saved["rich_details"]["evaluation"]["execution"],"observed_exit_price_not_broker_fill")
        self.assertEqual(event.call_args.kwargs["initial_status"],"blocked_read_only")

    def test_entry_day_authoritative_close_not_session_high_or_low(self):
        rec,_claim=record()
        bar=daily(ENTRY,100,150,80,112)
        with patch.object(recommendation_freshness,"datetime",Clock):
            decision=_close_decision(rec,bar,{"TEST":bar["updated_at"]},stamp(f"{ENTRY}T13:15:00"),ENTRY)
            invalid=_close_decision(rec,bar,{},stamp(f"{ENTRY}T13:15:00"),ENTRY)
        self.assertEqual(decision["status"],"holding")
        self.assertEqual(decision["observation"]["price"],"112")
        self.assertEqual(invalid["reason"],"same_day_close_unverified")
        self.assertEqual(intraday_point(95)["status"],"holding")

    def test_manual_next_day_checks_immutable_receipt_and_exact_close(self):
        rec,claim=record()
        bars=[daily(ENTRY,100,130,80,100),daily(NEXT,100,113,96,112)]
        with patch.object(recommendation_freshness,"datetime",Clock):
            held=evaluate_observed_next_day(rec,claim,bars,NEXT,{"TEST":bars[1]["updated_at"]})
            stale=evaluate_observed_next_day(rec,claim,bars,NEXT,{"TEST":bars[0]["updated_at"]})
            bad=evaluate_observed_next_day(rec,{**claim,"status":"attempt_claimed"},bars,NEXT,{})
        self.assertEqual(held["status"],"open")
        self.assertEqual(held["stop_loss"],106)
        self.assertEqual(stale["reason"],"waiting_for_verified_daily_close")
        self.assertEqual(bad["reason"],"invalid_observed_lifecycle_evidence")

    def test_live_runner_persists_ratchet_then_recovered_low_closes_at_old_stop(self):
        # Execute the production evaluator body without importing the complete
        # live scheduler/StockAI (which load secrets and external clients).
        import pandas as pd
        from api import corporate_actions_engine, recommendation_events
        # Avoid loading the chat/ML/router tree through the snapshot's optional
        # single-flight cache; the actual snapshot merge still runs.
        with patch.dict(sys.modules):
            sys.modules.setdefault("api.perf_utils",SimpleNamespace(SingleFlight=object))
            hf_history_cache=importlib.import_module("api.hf_history_cache")
        path=Path(__file__).resolve().parents[1]/"daily_bot_run.py"
        tree=ast.parse(path.read_text())
        function=next(node for node in tree.body if isinstance(node,ast.FunctionDef)
                      and node.name=="evaluate_old_recommendations")
        archive=pd.DataFrame([daily(ENTRY)])
        archive["date"]=pd.to_datetime(archive["date"])
        current=NEXT
        prices=[daily(NEXT,100,113,96,112),daily(THIRD,108,111,104,109)]
        row=dict(id="rec-live",symbol="TEST",exchange="EGX",status="open",is_public=True,entry_price=100,
                 target_price=110,stop_loss=95,last_close=100,rich_details={"evaluation":{"last_evaluated_date":ENTRY},
                 "recommendation_policy":{"max_sessions":1}},adjustments=[],created_at=f"{ENTRY}T13:00:00",
                 updated_at=f"{ENTRY}T13:00:00")
        self_time=iter((datetime.fromisoformat(NEXT+"T13:20:00"),datetime.fromisoformat(THIRD+"T13:20:00")))
        runner_clock=SimpleNamespace(now=Clock.now,strptime=datetime.strptime,utcnow=lambda:next(self_time))

        class Quotes:
            def select(self, _fields): return self
            def eq(self, *_parts): return self
            def gte(self, *_parts): return self
            def order(self, *_parts, **_options): return self
            def limit(self, _count): return self
            def execute(self): return SimpleNamespace(data=deepcopy(prices))

        client=SimpleNamespace(table=lambda name:{"scan_results":lambda:MemoryTable(row),"stock_prices":Quotes}[name]())
        namespace=dict(pd=pd,dt=SimpleNamespace(datetime=runner_clock,date=dt.date,timedelta=dt.timedelta),os=os,
                       json=json,supabase=client,_mark_daily_cache_payload=lambda *_:None,
                       _profit_protection_policy=lambda:{},_telegram_recommendation_writes_enabled=lambda:False)
        exec(compile(ast.Module(body=[function],type_ignores=[]),str(path),"exec"),namespace)
        with patch.object(hf_history_cache,"load_history_snapshot",return_value=archive), \
             patch.dict(sys.modules,{"api.hf_history_cache":hf_history_cache}), \
             patch.object(corporate_actions_engine,"load_price_adjusting_action_dates",return_value={}), \
             patch.object(recommendation_freshness,"datetime",Clock), \
             patch.object(recommendation_freshness,"expected_session",side_effect=lambda:current), \
             patch.object(recommendation_events,"record_event",return_value={"id":"fake-event"}) as events:
            run=namespace["evaluate_old_recommendations"]
            missing=run(return_report=True,verified_quotes={})
            self.assertEqual(missing["closed"],0)
            self.assertEqual(missing["adjusted"],0)
            held=run(return_report=True,verified_quotes={"TEST":prices[0]["updated_at"]})
            self.assertEqual(held["closed"],0)
            self.assertEqual(held["adjusted"],1)
            self.assertEqual(row["target_price"],118.65)
            self.assertEqual(row["stop_loss"],106)
            current=THIRD
            exit_run=run(return_report=True,verified_quotes={"TEST":prices[1]["updated_at"]})
        self.assertEqual(exit_run["closed"],1)
        self.assertEqual(row["status"],"win")
        self.assertEqual(row["exit_price"],106)
        self.assertEqual(row["rich_details"]["evaluation"]["execution"],"modeled_daily_reference_not_broker_fill")
        self.assertEqual([call.args[2] for call in events.call_args_list],
                         ["target_or_stop_adjusted","recommendation_closed"])


if __name__ == "__main__":
    unittest.main()
