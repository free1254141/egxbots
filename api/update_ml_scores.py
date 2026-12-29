"""Refresh verified paired model scores without relabeling stale values."""
from concurrent.futures import ThreadPoolExecutor
from math import isfinite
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


def _number(value):
    if isinstance(value, bool):
        raise ValueError("Boolean is not a model value")
    result = float(value)
    if not isfinite(result):
        raise ValueError("Nonfinite model value")
    return result


def update_all_scores(bulk_cache_ttl_seconds: Optional[int] = None):
    """Use the audited universe, pair same-session outputs, and verify writes.

    Stock-local unavailable histories stay visible in coverage. They are not
    scored, and a small known gap is not a market-wide inference failure.
    Missing audit evidence, model errors and unconfirmed writes remain failures.
    """
    from api.recommendation_freshness import expected_session
    from api.price_sync_policy import bounded_setting
    session = expected_session()
    min_cov = bounded_setting("PRICE_SYNC_MIN_COVERAGE", 0.8, 0.05, 1.0)
    _init_supabase(force=True)
    maps, errors, invalid, scanned, health = {}, [], {}, {}, {}
    for label, model in (("king", "KING.bin"), ("egx", "model_EGX.bin")):
        scores, rejected = {}, set()
        skipped = 0
        try:
            response = fast_scan(country="Egypt", limit=500, min_precision=0.0, buy_threshold=0.0,
                                 model_name=model, return_raw_prob=True, required_session=session,
                                 to_date=session, bulk_cache_ttl_seconds=bulk_cache_ttl_seconds)
            report = response.get("scan_health") or {}
            health[label] = report
            scanned[label] = response.get("scanned_count") or 0
            for row in (response.get("results") or []):
                try:
                    symbol = str(row.get("symbol") or "").strip().upper()
                    score = _number(row["precision"])
                    close = _number(row["last_close"])
                    volume = _number(row["last_volume"])
                    if (not symbol or str(row.get("exchange") or "").upper() != "EGX"
                            or str(row.get("date"))[:10] != session or not 0 <= score <= 1
                            or close <= 0 or volume < 0 or not volume.is_integer()):
                        raise ValueError("Invalid score record")
                    if symbol in scores or symbol in rejected:
                        scores.pop(symbol, None)
                        rejected.add(symbol)
                        raise ValueError("Duplicate symbol")
                    scores[symbol] = (round(score, 4), close, int(volume))
                except (AttributeError, TypeError, ValueError, KeyError, OverflowError):
                    skipped += 1
            if report.get("complete") is not True:
                errors.append(f"{label}: {report.get('reason') or 'missing_scan_health'}")
            if report.get("model_evaluated") != len(scores):
                errors.append(f"{label}: evaluated/result mismatch")
            if not scores:
                errors.append(f"{label}: no current-session scores")
        except Exception as exc:
            errors.append(f"{label}: {type(exc).__name__}")
        maps[label], invalid[label] = scores, skipped

    all_symbols = set(maps["king"]) | set(maps["egx"])
    paired = sorted(set(maps["king"]) & set(maps["egx"]))
    # Require the exact same observed price/volume across models. Never combine
    # an earlier probability with one from a changed intraday snapshot.
    verified_pairs = [sym for sym in paired if maps["king"][sym][1:] == maps["egx"][sym][1:]]
    if len(verified_pairs) != len(all_symbols):
        errors.append("unmatched model scores or quote snapshots")
    denominators = [health.get(label, {}).get("expected_active") for label in ("king", "egx")]
    valid_denominator = (len(denominators) == 2 and all(type(n) is int and n > 0 for n in denominators)
                         and denominators[0] == denominators[1] and len(all_symbols) <= denominators[0])
    expected = denominators[0] if valid_denominator else 0
    if not valid_denominator:
        errors.append("unverified or inconsistent market universe")
    if not expected or len(verified_pairs) / expected < min_cov:
        errors.append("paired score coverage incomplete")

    def update_symbol(sym):
        king, close, volume = maps["king"][sym]
        egx = maps["egx"][sym][0]
        payload = {"king_ai_score": king, "egx_ai_score": egx}
        try:
            sb = _get_thread_local_supabase()
            if sb is None:
                _init_supabase()
                sb = _get_thread_local_supabase()
            if sb is None:
                return False
            res = (sb.table("stock_technical_indicators").update(payload)
                   .eq("symbol", sym).eq("exchange", "EGX").eq("date", session)
                   .eq("close", close).eq("volume", volume).execute())
            rows = res.data or []
            return (len(rows) == 1 and str(rows[0].get("symbol", "")).upper() == sym
                    and str(rows[0].get("exchange", "")).upper() == "EGX"
                    and str(rows[0].get("date", ""))[:10] == session
                    and _number(rows[0].get("close")) == close
                    and _number(rows[0].get("volume")) == volume
                    and all(abs(_number(rows[0].get(field)) - value) <= 1e-6
                            for field, value in payload.items()))
        except Exception:
            return False

    # A verified pair is useful even if another symbol was unavailable or
    # the overall coverage was insufficient. Keep the stage failed in those
    # cases, but do not discard otherwise valid current-session scores.
    # Missing universe/scan evidence is different: no writes are authorized.
    audited = valid_denominator and all(
        isinstance(health.get(label, {}).get("status_counts"), dict)
        and health[label].get("model_evaluated") == len(maps[label])
        for label in ("king", "egx")
    )
    written = 0
    if audited:
        with ThreadPoolExecutor(max_workers=4) as executor:
            written = sum(bool(ok) for ok in executor.map(update_symbol, verified_pairs))
    if written != len(verified_pairs):
        errors.append("paired writes unconfirmed or withheld")
    success = bool(verified_pairs) and written == len(verified_pairs) and not errors and not any(invalid.values())
    excluded = {label: (health.get(label, {}).get("status_counts") or {}) for label in ("king", "egx")}
    coverage = {"scope": "ml_scores", "session": session, "success": written, "total": expected,
                "paired": len(verified_pairs), "minimum": min_cov, "evaluated": {label: len(scores) for label, scores in maps.items()},
                "status_counts": excluded, "rejected_records": invalid, "errors": errors}
    result = {"success": success, "updated": written, "requested": len(all_symbols), "paired": len(verified_pairs),
              "session": session, "king_scores": len(maps["king"]), "egx_scores": len(maps["egx"]),
              "invalid_or_stale": invalid, "scanned": scanned, "errors": errors, "coverage": coverage,
              "message": f"Verified paired ML writes {written}/{expected or '?'} expected; candidates {len(verified_pairs)}; "
                         f"excluded per model {excluded}; malformed {sum(invalid.values())}; errors {'; '.join(errors) or 'none'}"}
    print(f"[ML_SCORES] {result['message']}; success={success}")
    return result


if __name__ == '__main__':
    update_all_scores()
