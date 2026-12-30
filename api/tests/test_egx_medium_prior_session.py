"""Offline proof for a bounded nowcast of the public Medium stop."""
from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from api.manual_medium_intraday import MODE, PROVIDER
from api.manual_medium_observed_exit import _prior_stop_decision, review_active_same_day_observed_watches

DAY="2026-12-28"
PREVIOUS="2026-12-27"
NOW=datetime.fromisoformat(DAY+"T08:16:30+00:00")


def position(**overrides):
    row=dict(id="1",status="open",exchange="EGX",is_public=True,signal="BUY",symbol="TEST",model_name="EGX",
             created_at=f"{PREVIOUS}T13:10:00+00:00",updated_at=f"{PREVIOUS}T13:20:00",entry_price=100,
             last_close=108,stop_loss=105,target_price=113,profit_loss_pct=8,exit_price=None,
             rich_details=dict(evaluation={"last_evaluated_date":PREVIOUS},data_health={"reason":"verified"}))
    return {**row,**overrides}


def quote(**kwargs):
    snap=dict(price_as_of=f"{DAY}T08:01:00+00:00",price_as_of_verified=True,ohlc_verified=True,volume=40000,
              open=108,high=111,low=92,close=104,observation_provider=PROVIDER,update_mode=MODE,data_delay_seconds=900)
    return {**snap,**kwargs}


class Database:
    def __init__(self,rows,*,veto=False):
        self.rows=rows
        self.veto=veto
        self.reads=[]
        self.writes=[]
    def table(self,name):
        self.reads.append(name)
        return Query(self,name)


class Query:
    def __init__(self,db,name):
        self.db,self.name=db,name
        self.filter=[]
        self.cap=len(db.rows)
        self.patch=None
    def select(self,_fields): return self
    def eq(self,f,v): self.filter.append(lambda r:r.get(f)==v);return self
    def lt(self,f,v): self.filter.append(lambda r:r.get(f)<v);return self
    def gte(self,f,v): self.filter.append(lambda r:r.get(f)>=v);return self
    def order(self,*_args,**_opts): return self
    def in_(self,*_args): return self
    def or_(self,*_args): return self
    def limit(self,n): self.cap=n;return self
    def update(self,values): self.patch=values;return self
    def execute(self):
        if self.name=="corporate_actions":
            return SimpleNamespace(data=[{"symbol":"TEST"}] if self.db.veto else [])
        rows=[r for r in self.db.rows if all(fn(r) for fn in self.filter)][:self.cap]
        if self.patch:
            for row in rows:
                row.update(deepcopy(self.patch))
                self.db.writes.append(row["id"])
        return SimpleNamespace(data=deepcopy(rows))


class PriorSessionStopTests(TestCase):
    def test_does_not_use_low_or_raise_older_stop_in_morning(self):
        self.assertEqual(_prior_stop_decision(position(),quote(close=109),NOW,PREVIOUS),
                         {"status":"holding","reason":"prior_stop_intact"})
        self.assertEqual(_prior_stop_decision(position(),quote(close=105),NOW,PREVIOUS)["status"],"holding")

    def test_stale_quote_or_revised_stop_or_missing_previous_basis_never_closes(self):
        for row,snap in ((position(),quote(price_as_of=PREVIOUS+"T08:01:00+00:00")),
                         (position(updated_at=DAY+"T08:10:00"),quote()),
                         (position(rich_details={}),quote()),
                         (position(is_public=False),quote()),
                         (position(exchange="TASI"),quote())):
            with self.subTest(row=row["updated_at"]):
                self.assertEqual(_prior_stop_decision(row,snap,NOW,PREVIOUS)["status"],"unchanged")

    def test_gap_warning_defers_for_corporate_action_and_certified_close(self):
        self.assertEqual(_prior_stop_decision(position(),quote(open=80,close=80,low=79),NOW,PREVIOUS)["reason"],
                         "possible_corporate_action_gap_wait_for_certified_close")

    def test_actual_later_point_closes_at_104_not_stop_or_low_with_manual_flag_off(self):
        db=Database([position()])
        with patch("api.manual_medium_activate.lifecycle_ready",return_value=False), \
             patch("api.recommendation_events.record_event",return_value={"id":"mock"}):
            out=review_active_same_day_observed_watches(db,"morning",clock=lambda:NOW,
                    quote_fetch=lambda syms,now,diag:{"TEST":quote()})
        self.assertEqual(out["prior_reviews"]["1"]["status"],"closed_observed")
        row=db.rows[0]
        self.assertEqual(row["status"],"win")
        self.assertEqual(row["exit_price"],104)
        self.assertEqual(row["stop_loss"],105)
        ev=row["rich_details"]["evaluation"]
        self.assertEqual(ev["prior_stop_basis"]["session"],PREVIOUS)
        self.assertEqual(ev["execution"],"observed_exit_price_not_broker_fill")
        self.assertEqual(db.writes,["1"])

    def test_corporate_action_veto_retains_open_and_no_write(self):
        db=Database([position()],veto=True)
        with patch("api.manual_medium_activate.lifecycle_ready",return_value=False):
            out=review_active_same_day_observed_watches(db,"midday",clock=lambda:NOW,
                    quote_fetch=lambda syms,now,diag:{"TEST":quote()})
        self.assertEqual(out["prior_reviews"]["1"]["reason"],"price_adjusting_action_review_required")
        self.assertEqual(db.rows[0]["status"],"open")
        self.assertEqual(db.writes,[])

    def test_one_bounded_quote_batch_for_both_groups(self):
        prior=[position(id=str(n+1),symbol=f"O{n}") for n in range(35)]
        same=[position(id=str(n+101),symbol=f"C{n}",model_name="manual_reviewed",
              created_at=DAY+"T08:10:00+00:00",updated_at=DAY+"T08:10:00",rich_details={
                "entry_snapshot":{"quote_receipt":{}}}) for n in range(20)]
        seen=[]
        db=Database(prior+same)
        with patch("api.manual_medium_activate.lifecycle_ready",return_value=True), \
             patch("api.manual_medium_observed_exit.load_observed_entry_claim",return_value=(DAY,100)):
            out=review_active_same_day_observed_watches(db,"morning",clock=lambda:NOW,
                    quote_fetch=lambda syms,now,diag:seen.append(syms) or {})
        self.assertEqual(len(seen),1)
        self.assertEqual(len(seen[0]),50)
        self.assertTrue(out["prior_capacity_reached"])
        self.assertEqual(len(out["prior_reviews"]),30)
        self.assertEqual(db.writes,[])
