"""Test the actual shared provider cache and its use at the daily entry point."""
import ast
from pathlib import Path
from unittest import TestCase, main

PATH=Path(__file__).resolve().parents[1]/"api"/"daily_bot_run.py"
TREE=ast.parse(PATH.read_text())
NODE=next(n for n in TREE.body if isinstance(n,ast.FunctionDef) and n.name=="_daily_medium_quote_cache")
scope={}
exec(compile(ast.Module(body=[NODE],type_ignores=[]),str(PATH),"exec"),scope)
cache_factory=scope["_daily_medium_quote_cache"]


class DailyQuoteReuse(TestCase):
    def test_three_reviews_fetch_symbols_only_once(self):
        calls=[]
        quote={"price_as_of":"2026-12-31T08:15:00+00:00","close":25.11}
        def provider(syms, now, diag):
            calls.append(syms)
            return {s:quote for s in syms if s!="UNKNOWN"}
        fetch=cache_factory(provider)
        self.assertEqual(fetch(["EFIH","UNKNOWN"],None,{}),{"EFIH":quote})
        self.assertEqual(fetch(["MHOT","EFIH","QNBE","UNKNOWN"],None,{}),{"MHOT":quote,"EFIH":quote,"QNBE":quote})
        self.assertEqual(fetch(["MHOT","EFIH","QNBE"],None,{}),{"MHOT":quote,"EFIH":quote,"QNBE":quote})
        self.assertEqual(calls,[["EFIH","UNKNOWN"],["MHOT","QNBE"]])

    def test_provider_rejection_never_retries_or_fetches_further_symbols(self):
        calls=[]
        def provider(syms, now, diag):
            calls.append(syms)
            diag["quote_error"]="HTTP_429"
            return {}
        fetch=cache_factory(provider)
        self.assertEqual(fetch(["EFIH"],None,{}),{})
        self.assertEqual(fetch(["MHOT","EFIH","QNBE"],None,{}),{})
        self.assertEqual(calls,[["EFIH"]])

    def test_actual_daily_routine_shares_cache(self):
        routine=next(n for n in ast.walk(TREE) if isinstance(n,ast.AsyncFunctionDef) and n.name=="_check_reviewed_pending_watches")
        for name in ["review_active_same_day_observed_watches","run_approved_intraday_activation","audit_reviewed_watch_phase"]:
            call=next(n for n in ast.walk(routine) if isinstance(n,ast.Call) and any(isinstance(a,ast.Name) and a.id==name for a in n.args))
            self.assertTrue(any(k.arg=="quote_fetch" and isinstance(k.value,ast.Name) and k.value.id=="shared_quote" for k in call.keywords))


if __name__=="__main__":
    main()
