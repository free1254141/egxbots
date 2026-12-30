"""Adaptive/admin labeling cannot close a public EGX Medium trade."""
import ast
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd


def load_job(client, logs):
    # Isolate the actual admin function from StockAI/model artifacts, which
    # are irrelevant to the row-selection and writes exercised here.
    path=Path(__file__).resolve().parents[1]/"adaptive_learning.py"
    tree=ast.parse(path.read_text())
    function=next(node for node in tree.body if isinstance(node,ast.FunctionDef)
                  and node.name=="update_actuals")
    scope=dict(supabase=client,datetime=datetime,timedelta=timedelta,timezone=timezone,
               pd=pd,np=np,_log=lambda message,_callback:logs.append(message),
               telegram_recommendations_read_only=lambda:True)
    exec(compile(ast.Module(body=[function],type_ignores=[]),str(path),"exec"),scope)
    return scope["update_actuals"]


class Sandbox:
    def __init__(self):
        self.rows={
            "live":dict(id="live",symbol="LIVE",exchange="EGX",status="open",created_at="2026-01-01",is_public=True),
            "legacy":dict(id="legacy",symbol="LEG",exchange="EGX",status="open",created_at="2026-01-01",is_public=None),
            "private":dict(id="private",symbol="PRIV",exchange="EGX",status="open",created_at="2026-01-01",is_public=False),
            "promoting":dict(id="promoting",symbol="RACE",exchange="EGX",status="open",created_at="2026-01-01",is_public=False),
            "saudi":dict(id="saudi",symbol="1000",exchange="TASI",status="open",created_at="2026-01-01",is_public=True),
        }
        self.price_reads=[]
        self.adaptive_writes=[]
        self.guards=[]

    def table(self, name):
        return Query(self,name)


class Query:
    def __init__(self, sandbox,name):
        self.sandbox=sandbox
        self.name=name
        self.filters={}
        self.patch=None
        self.public_excluded=False

    @property
    def not_(self):
        return self

    def is_(self, field, value):
        assert (field,value)==("is_public","true")
        self.public_excluded=True
        self.sandbox.guards.append("write" if self.patch else "read")
        return self

    def eq(self, field, value):
        self.filters[field]=value
        return self

    def update(self, values):
        self.patch=values
        return self

    def select(self, _cols): return self

    def or_(self, _expr): return self

    def lte(self, *_parts): return self

    def gte(self, *_parts): return self

    def order(self, *_parts,**_opts): return self

    def execute(self):
        if self.name=="stock_prices":
            self.sandbox.price_reads.append(self.filters["symbol"])
            return SimpleNamespace(data=[
                {"date":"2026-01-01","open":100,"close":100,"low":99,"high":101},
                {"date":"2026-01-04","open":100,"close":104,"low":100,"high":105},
            ])
        if self.patch and self.filters.get("id")=="promoting":
            self.sandbox.rows["promoting"]["is_public"]=True
        matches=[row for row in self.sandbox.rows.values()
                 if all(row.get(key)==value for key,value in self.filters.items())
                 and not (self.public_excluded and row.get("is_public") is True)]
        if self.patch:
            for row in matches:
                row.update(self.patch)
                self.sandbox.adaptive_writes.append(row["id"])
        return SimpleNamespace(data=deepcopy(matches))


class AdaptiveIsolationTests(unittest.TestCase):
    def test_egx_public_and_concurrent_promotion_preserved_while_legacy_rows_label(self):
        sandbox=Sandbox()
        logs=[]
        with patch.dict(sys.modules,{"ta":SimpleNamespace()}):
            load_job(sandbox,logs)()
        self.assertNotIn("LIVE",sandbox.price_reads)
        self.assertEqual(sandbox.rows["live"]["status"],"open")
        self.assertEqual(sandbox.rows["promoting"]["status"],"open")
        self.assertEqual(sandbox.adaptive_writes,["legacy","private"])
        self.assertEqual(sandbox.guards,["read","write","write","write"])

    def test_non_egx_path_retains_preexisting_label_policy(self):
        sandbox=Sandbox()
        with patch.dict(sys.modules,{"ta":SimpleNamespace()}):
            load_job(sandbox,[])(exchange="TASI")
        self.assertEqual(sandbox.adaptive_writes,["saudi"])
        self.assertEqual(sandbox.rows["saudi"]["status"],"win")
        self.assertEqual(sandbox.guards,[])


if __name__=="__main__":
    unittest.main()
