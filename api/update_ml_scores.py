from concurrent.futures import ThreadPoolExecutor
import os
import sys
from typing import Optional

project_root = os.path.abspath(os.path.dirname(__file__) + '/..')
if project_root not in sys.path:
    sys.path.insert(0, project_root)

from dotenv import load_dotenv
load_dotenv(os.path.join(project_root, '.env'))
load_dotenv(os.path.join(project_root, 'web', '.env.local'), override=True)

from api.stock_ai import _init_supabase, _get_thread_local_supabase
from api.routers.scan_ai_fast import fast_scan

def update_all_scores(bulk_cache_ttl_seconds: Optional[int] = None):
    """Write only the actual evaluated EGX session; report verified symbol counts."""
    from math import isfinite
    from api.recommendation_freshness import expected_session
    session = expected_session()
    _init_supabase(force=True)
    maps, errors, invalid, scanned = {}, [], {}, {}
    for label, model in (("king", "KING.bin"), ("egx", "model_EGX.bin")):
        scores, skipped = {}, 0
        try:
            response = fast_scan(country="Egypt", limit=500, min_precision=0.0, buy_threshold=0.0,
                                 model_name=model, return_raw_prob=True, to_date=session,
                                 bulk_cache_ttl_seconds=bulk_cache_ttl_seconds)
            scanned[label] = response.get("scanned_count") or 0
            for row in (response.get("results") or []):
                try:
                    symbol = str(row.get("symbol") or "").strip().upper()
                    score = float(row["precision"])
                    if not symbol or str(row.get("exchange") or "").upper() != "EGX" or str(row.get("date"))[:10] != session or not isfinite(score) or not 0 <= score <= 1:
                        skipped += 1
                        continue
                    scores[symbol] = round(score, 4)
                except (AttributeError, TypeError, ValueError, KeyError):
                    skipped += 1
            if not scores:
                errors.append(f"{label}: no current-session scores")
        except Exception as exc:
            errors.append(f"{label}: {type(exc).__name__}")
        maps[label], invalid[label] = scores, skipped

    all_symbols = sorted(set(maps["king"]) | set(maps["egx"]))
    def update_symbol(sym):
        payload = {}
        for label, field in (("king","king_ai_score"),("egx","egx_ai_score")):
            if sym in maps[label]:
                payload[field] = maps[label][sym]
        if not payload:
            return False
        try:
            sb = _get_thread_local_supabase()
            if sb is None:
                _init_supabase()
                sb = _get_thread_local_supabase()
            if sb is None:
                return False
            res = (sb.table("stock_technical_indicators").update(payload)
                   .eq("symbol",sym).eq("exchange","EGX").eq("date",session).execute())
            # Do not count provider acceptance or multiple historical rows as one verified write.
            rows = res.data or []
            return len(rows)==1 and str(rows[0].get("symbol","")).upper()==sym and str(rows[0].get("exchange","")).upper()=="EGX" and str(rows[0].get("date",""))[:10]==session and all(abs(float(rows[0].get(field))-value)<=1e-6 for field,value in payload.items())
        except Exception:
            return False
    with ThreadPoolExecutor(max_workers=4) as executor:
        written = sum(bool(ok) for ok in executor.map(update_symbol, all_symbols))
    complete_pair = len(set(maps["king"]) & set(maps["egx"]))
    success = bool(all_symbols) and written==len(all_symbols) and complete_pair==len(all_symbols) and not errors and not any(invalid.values())
    result = {"success": success,"updated":written,"requested":len(all_symbols),"paired":complete_pair,
              "session":session,"king_scores":len(maps["king"]),"egx_scores":len(maps["egx"]),
              "invalid_or_stale":invalid,"scanned":scanned,"errors":errors,
              "message":f"Verified ML writes {written}/{len(all_symbols)} symbols; paired KING/EGX {complete_pair}; rejected stale/invalid {sum(invalid.values())}"}
    print(f"[ML_SCORES] {result['message']}; success={success}")
    return result

if __name__ == '__main__':
    update_all_scores()
