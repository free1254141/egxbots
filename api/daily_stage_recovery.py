"""Resume failed stages once and catch up derivatives on verified price gains."""
import asyncio
import json
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from api.daily_recovery_state import read_checkpoint, replace_checkpoint, utc_now, parse_timestamp
from api.daily_job_outcome import summarise_daily_steps, effective_daily_steps, executed_recovery_stages, is_withheld_recovery

_FINISHED = set()
ORDER = ('sync_prices', 'calculate_indicators', 'ml_scores_update', 'precompute_heatmap',
         'refresh_market_status_for_gate', 'update_positions', 'evaluate_recommendations',
         'generate_recommendations', 'short_swings_daily')
MIDDAY = set(ORDER) - {'update_positions', 'evaluate_recommendations', 'generate_recommendations'}
PRICE_DERIVATIVES = {'calculate_indicators', 'ml_scores_update'}
EGX_JOB_TYPES = {'morning': 'daily_morning', 'midday': 'daily_midday', 'close': 'daily_bot'}

# Short-swings can safely operate on the usable subset when a provider leaves
# a few symbols without prices. It still requires a successful indicator pass;
# gating it on an all-symbol price sync made valid intraday recommendations
# disappear whenever a small provider subset failed.
REQUIRES_PRICES = {'calculate_indicators', 'ml_scores_update', 'precompute_heatmap',
                   'refresh_market_status_for_gate', 'update_positions',
                   'evaluate_recommendations', 'generate_recommendations'}
REQUIRES_INDICATORS = {'ml_scores_update', 'precompute_heatmap', 'short_swings_daily',
                       'evaluate_recommendations', 'generate_recommendations'}


def clear_egx_candle_cache():
    import sys
    router = sys.modules.get('api.routers.bot')
    cache = getattr(router, 'candle_cache', {})
    for key in list(cache):
        if len(key) >= 4 and str(key[3]).upper() == 'EGX':
            cache.pop(key, None)


def _price_ready_for_phase(step, phase):
    from api.price_sync_policy import price_sync_usable
    from api.daily_continuation import phase_min_coverage
    return price_sync_usable(step, min_coverage=phase_min_coverage(phase))


def merge_exchange_price_recovery(previous, result, selected, session, *, full_universe=False):
    """Reconcile verified symbol identities, never substitute a retry denominator."""
    from api.price_sync_policy import price_sync_coverage
    selected = set(selected)
    original = set(previous.get("failed_symbols") or [])
    original_details = dict(previous.get("failure_details") or {})
    retry_results = result.get("results") or {}
    recovered = {symbol for symbol in selected if (retry_results.get(symbol) or {}).get("success") is True}
    retry_failures = {symbol: (result.get("failure_details") or {}).get(symbol, {"reason": "unverified_recovery", "retryable": True})
                      for symbol in selected - recovered}
    original_coverage = price_sync_coverage(previous)
    previous_session = (previous.get("coverage") or {}).get("session")
    if original_coverage and len(original) == original_coverage[1] - original_coverage[0] and selected <= original and (not previous_session or previous_session == session):
        total = original_coverage[1]
        unresolved = original - recovered
        failures = {symbol: retry_failures.get(symbol, original_details.get(symbol, {"reason":"unresolved_original_failure","retryable":True}))
                    for symbol in unresolved}
        done = total - len(unresolved)
    elif full_universe and selected and (not original_coverage or original_coverage[1] == len(selected)):
        total = len(selected)
        unresolved = selected - recovered
        failures = retry_failures
        done = len(recovered)
    else:
        # Cannot certify full coverage from this subset. Preserve initial
        # effective exchange result; don't publish a misleading n/m fraction.
        return {"success": False, "count": len(recovered),
                "details": f"Recovered {len(recovered)}/{len(selected)} prices; full exchange coverage unverified",
                "recovery_coverage": {"scope":"subset","success":len(recovered),"total":len(selected),"session":session},
                "failed_symbols": sorted(original | (selected-recovered)), "failure_details": {**original_details, **retry_failures}}
    # Merge independently verified exact row versions, never infer success
    # from coverage or the absence of failure identities.
    evidence = dict(previous.get("verified_quotes") or {}) if previous_session == session and not full_universe else {}
    for ticker in selected:
        evidence.pop(ticker.rsplit(".", 1)[0], None)
    retry_evidence = result.get("verified_quotes") or {}
    new_versions = {symbol: retry_evidence[symbol] for symbol in
                    (ticker.rsplit(".", 1)[0] for ticker in recovered) if symbol in retry_evidence}
    evidence.update(new_versions)
    # "Recovered count" is not enough to authorize recomputation. Persist the
    # exact new identities and verified timestamps so a restart can continue
    # after the price audit without another provider request.
    retry_coverage = result.get("coverage") or {}
    verified_after = retry_coverage.get("verified_after") if retry_coverage.get("session") == session else None
    recovered_versions = {ticker.rsplit(".", 1)[0]: new_versions[ticker.rsplit(".", 1)[0]]
                          for ticker in recovered
                          if ticker.rsplit(".", 1)[0] in new_versions
                          and (ticker in original or not original_coverage)}
    coverage = {"scope":"exchange","success":done,"total":total,"session":session,
                "recovered_symbols":len(recovered),"retry_total":len(selected),
                "verified_after":verified_after}
    return {"success": bool(total) and done == total, "count": done,
            "details": f"Synced {done}/{total} symbols (recovered {len(recovered)}/{len(selected)})",
            "coverage": coverage, "failed_symbols": sorted(unresolved), "failure_details": failures,
            "verified_quotes": evidence, "recovered_verified_quotes": recovered_versions}


def _repaired_quote_versions(step):
    """Require authoritative, same-session evidence from the bounded price repair."""
    from api.price_sync_policy import price_sync_coverage
    from api.recommendation_freshness import _stamp
    step = step or {}
    coverage = step.get("coverage") or {}
    since = _stamp(coverage.get("verified_after")) if isinstance(coverage, dict) else None
    if not isinstance(coverage, dict) or not price_sync_coverage(step) or not since or not coverage.get("session"):
        return {}
    try:
        day = since.astimezone(ZoneInfo("Africa/Cairo")).date().isoformat()
    except (OverflowError, ValueError):
        return {}
    if day != coverage["session"]:
        return {}
    verified = step.get("verified_quotes") or {}
    repaired = step.get("recovered_verified_quotes") or {}
    if not isinstance(verified, dict) or not isinstance(repaired, dict):
        return {}
    failed = {ticker.rsplit(".", 1)[0] for ticker in (step.get("failed_symbols") or [])}
    now = utc_now()
    return {symbol: version for symbol, version in repaired.items()
            if isinstance(symbol, str) and symbol and "." not in symbol
            and symbol not in failed and verified.get(symbol) == version
            and (stamp := _stamp(version)) is not None and since <= stamp <= now}


def plan_recovery(steps, phase):
    latest = {s['step']: s for s in effective_daily_steps(steps)}
    allowed = MIDDAY if phase in {'morning','midday'} else set(ORDER)
    failed = {name for name, s in latest.items()
              if s.get('status') in {'failed', 'started'} and name in allowed}
    price_failures = latest.get('sync_prices', {}).get('failure_details')
    if isinstance(price_failures, dict) and price_failures and not any(
            failure.get('retryable', True) for failure in price_failures.values()):
        failed.discard('sync_prices')  # Both sources exhausted for this phase.
    # Refresh derived data after repairing incomplete prices; otherwise old
    # indicators can be tagged as fresh alongside the repaired price snapshot.
    # A small provider gap leaves dependents valid; only cascade when prices
    # were unusable, otherwise successful stages would be falsely re-failed.
    if 'sync_prices' in failed and not _price_ready_for_phase(latest.get('sync_prices'), phase):
        failed.update({'calculate_indicators', 'ml_scores_update', 'precompute_heatmap',
                       'refresh_market_status_for_gate', 'short_swings_daily'} & allowed)
        if phase == 'close':
            failed.add('evaluate_recommendations')
    if 'calculate_indicators' in failed:
        failed.update({'ml_scores_update', 'precompute_heatmap', 'short_swings_daily'} & allowed)
        if phase == 'close':
            failed.update({'evaluate_recommendations', 'generate_recommendations'} & allowed)
    price = latest.get('sync_prices')
    if _price_ready_for_phase(price, phase) and _repaired_quote_versions(price):
        failed.update(PRICE_DERIVATIVES)
    return [name for name in ORDER if name in failed]


def _same_close_volume(left, right):
    from math import isfinite
    try:
        values = tuple(float(row[key]) for row in (left, right) for key in ("close", "volume"))
        return all(isfinite(value) for value in values) and values[:2] == values[2:]
    except (KeyError, TypeError, ValueError, OverflowError):
        return False


def _calculate_recovery_indicators(bot, symbols, session, verified, *, bind_quotes):
    from concurrent.futures import ThreadPoolExecutor
    from api.daily_price_verification import _read
    from api.recommendation_freshness import _stamp

    bulk = bot.stock_ai._get_exchange_bulk_data('EGX', bypass_min_limit=True, cache_ttl_seconds=7200)
    rows, failures, no_history = [], [], []
    def calculate(symbol):
        try:
            history = bulk.get(symbol.upper())
            # No per-symbol fallback in recovery when the shared read failed
            # to provide evidence. Do not amplify a provider/Supabase outage.
            if bind_quotes and (history is None or history.empty):
                return [], "missing_bulk_history"
            return bot.calculate_indicators_for_symbol(symbol, 'EGX', history), None
        except Exception as error:
            return [], type(error).__name__

    with ThreadPoolExecutor(max_workers=min(4, max(2, os.cpu_count() or 2))) as pool:
        for symbol, (records, error) in zip(symbols, pool.map(calculate, symbols)):
            if error:
                failures.append(symbol)
            elif records:
                rows.extend(records)
            else:
                no_history.append(symbol)

    if bind_quotes and rows:
        # Read back only selected session rows, never infer an exact quote
        # from a symbol/count. A newer snapshot is not the repaired snapshot.
        source = _read(bot.stock_ai.supabase, symbols, session)
        current_rows = []
        for row in rows:
            symbol = row.get("symbol")
            price_row = source.get(symbol)
            stamp = _stamp((price_row or {}).get("updated_at"))
            if (row.get("exchange") != "EGX" or row.get("date") != session
                    or not stamp or stamp != _stamp((verified or {}).get(symbol))
                    or not _same_close_volume(row, price_row)):
                failures.append(symbol)
                continue
            current_rows.append(row)
        rows = current_rows
    if rows:
        bot._batch_upsert_indicators(rows, batch_size=200)
    return rows, failures, no_history


def execute_stage(name, phase, job_id, previous):
    """Reuse production operations; each runner is an offline-mockable boundary."""
    from api import daily_bot_run as bot
    if name == 'sync_prices':
        symbols = bot._filter_active_symbols(bot._fetch_egx_symbols())
        universe = list(dict.fromkeys(f'{s}.EGX' for s in symbols))
        selected = list(dict.fromkeys(previous.get('failed_symbols') or universe))
        failures = previous.get('failure_details')
        if isinstance(failures, dict):
            selected = [symbol for symbol in selected if failures.get(symbol, {}).get('retryable', True)]
        if not selected:
            return {'success': False, 'count': 0,
                    'details': 'Recovery withheld: no retryable symbols remain; revisit next phase',
                    'execution_started': False, 'withheld': True,
                    'failed_symbols': previous.get('failed_symbols', [])}
        verification_start = datetime.now(timezone.utc)
        result = bot.get_smart_sync().sync_exchange_prices('EGX', selected, max_days=365, refresh_latest=True)
        from api.daily_price_verification import verify_daily_prices
        from api.recommendation_freshness import expected_session
        session = expected_session()
        # Reuse only the verified free-provider result. Never invoke EODHD.
        result = verify_daily_prices(bot.stock_ai.supabase, result, session, verification_start, fallback=False, expected_tickers=selected)
        bot.stock_ai.clear_exchange_bulk_cache('EGX')
        clear_egx_candle_cache()
        return merge_exchange_price_recovery(previous, result, selected, session,
                                             full_universe=set(selected) == set(universe))
    if name == 'calculate_indicators':
        from api.recommendation_freshness import current_indicator_symbols, expected_session
        session = expected_session()
        verified = previous.get("verified_quotes")
        repaired = previous.get("recovered_verified_quotes") or {}
        audited = previous.get("coverage") or {}
        baseline = audited.get("current_symbols")
        scoped = bool(repaired and previous.get("status") == "success"
                      and audited.get("scope") == "indicators" and audited.get("session") == session
                      and isinstance(baseline, list) and len(set(baseline)) == previous.get("count"))
        if scoped:
            # An already successful indicator pass is still valid for its
            # original symbols. Repair only the newly verified rows.
            verified = repaired
            symbols = sorted(repaired)
        else:
            symbols = bot._filter_active_symbols(bot._fetch_egx_symbols())
            if repaired:
                # Legacy audits (and initially failed runs) have no proven
                # baseline. Recompute from the current verified inventory.
                symbols = [sym for sym in symbols if sym in (verified or {})]
        rows, failures, no_history = _calculate_recovery_indicators(
            bot, symbols, session, verified, bind_quotes=bool(repaired))
        current = current_indicator_symbols(rows, symbols, session, verified)
        if scoped:
            current.update(set(baseline) & set(previous.get("verified_quotes") or {}))
        return {'success': bool(current) and not failures, 'count': len(current),
                'coverage': {'scope': 'indicators', 'session': session, 'current_symbols': sorted(current)},
                'details': f'{len(rows)} indicator records; {len(failures)} failures; '
                           f'{len(no_history)} without usable history; {len(current)} current-session symbols',
                'recovered_indicator_symbols': sorted(current_indicator_symbols(rows, symbols, session, repaired)) if repaired else [],
                'failed_symbols': sorted(failures), 'without_usable_history': sorted(no_history)}
    if name == 'ml_scores_update':
        from api.update_ml_scores import update_all_scores
        result = update_all_scores(bulk_cache_ttl_seconds=7200)
        return {'success': bool(result.get('success')), 'details': result.get('message', 'ML score update unavailable'), 'count': result.get('updated', 0), 'coverage': result.get('coverage')}
    elif name == 'precompute_heatmap':
        ok, message = bot.update_market_heatmap()
        return {'success': ok, 'details': message, 'count': 0}
    elif name == 'refresh_market_status_for_gate':
        ok, message = bot._refresh_market_status_cache()
        return {'success': ok, 'details': message, 'count': 0}
    elif name == 'update_positions':
        result = bot.update_open_portfolio_positions(verified_quotes=previous.get('verified_quotes'))
        return {'success': not (result['blocked'] or result['errors']),
                'details': json.dumps(result, ensure_ascii=False), 'count': result['updated'] + result['closed']}
    elif name == 'evaluate_recommendations':
        result = bot.evaluate_old_recommendations(return_report=True, verified_quotes=previous.get('verified_quotes'))
        return {'success': not (result['blocked'] or result['errors']),
                'details': json.dumps(result, ensure_ascii=False), 'count': result['evaluated']}
    elif name == 'generate_recommendations':
        from api.daily_job_scheduler import get_scheduler_state
        gate = bot.should_reject_new_buys()
        count = asyncio.run(bot.generate_daily_recommendations(model_name=get_scheduler_state().get('model_filter', 'adaptive'),
                           bulk_cache_ttl_seconds=7200, run_context=gate, verified_quotes=previous.get("verified_quotes")))
        # Never report a technical/data failure as a completed recovered stage;
        # the bounded retry budget must reflect that the decision was not made.
        technical = bool(not count and bot.is_technical_no_buy(gate.get('no_buy_reason_code')))
        details = gate.get('no_buy_reason') or f'Recovered generation: {count} recommendations'
        return {'success': not technical, 'details': details, 'count': count or 0}
    elif name == 'short_swings_daily':
        from api.short_swings_daily import run_daily_short_swings
        result = run_daily_short_swings(trigger='retry', phase=phase, job_run_id=job_id,
                                        verified_quotes=previous.get('verified_quotes') if phase == 'close' else None)
        return {'success': result.get('success', False), 'details': result.get('message',''), 'count': result.get('count',0)}
    else:
        raise ValueError('Unsupported recovery stage')


def append_step(client, job, step):
    # Keep the completion time intact; JSONB equality creates a huge PostgREST
    # URL. Durable stage checkpoints prevent duplicate workers, and read-back
    # detects the rare concurrent audit append before one bounded retry.
    for _ in range(2):
        current = (client.table('daily_job_runs').select('steps')
                   .eq('id', job['id']).limit(1).execute())
        row = (current.data or [None])[0]
        if not row:
            raise RuntimeError('Daily recovery job disappeared')
        raw = row.get('steps')
        if raw is None:
            raw = '[]'
        steps = json.loads(raw) if isinstance(raw, str) else list(raw)
        marker = {**step, 'sequence': len(steps)+1, 'timestamp': utc_now().isoformat(), 'recovery_attempt': 1}
        steps.append(marker)
        encoded = json.dumps(steps)
        health = summarise_daily_steps(steps)
        client.table('daily_job_runs').update({'steps': encoded, 'error': health['error']}).eq('id', job['id']).execute()
        verified = (client.table('daily_job_runs').select('steps')
                    .eq('id', job['id']).limit(1).execute())
        saved = (verified.data or [None])[0]
        saved_raw = saved.get('steps') if saved else None
        saved_steps = json.loads(saved_raw) if isinstance(saved_raw, str) else saved_raw or []
        if any(isinstance(item, dict) and item.get('timestamp') == marker['timestamp'] for item in saved_steps):
            job['steps'] = json.dumps(saved_steps)
            job['error'] = health['error']
            return saved_steps
    raise RuntimeError('Daily recovery audit write lost to a concurrent update')


def retry_failed_daily_stages(now):
    """One durable attempt per failed stage/job; only the currently due phase."""
    from api.daily_job_scheduler import _due_phase
    from api import stock_ai
    phase = _due_phase(now)
    if phase not in EGX_JOB_TYPES:
        return None
    stock_ai._init_supabase()
    client = stock_ai.supabase
    if not client:
        return None
    start = now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    query = (client.table('daily_job_runs').select('id,status,steps,started_at')
             .eq('job_type', EGX_JOB_TYPES[phase])
             .gte('started_at', start.isoformat()).lt('started_at', (start+timedelta(days=1)).isoformat())
             .order('started_at', desc=True).limit(1).execute())
    job = (query.data or [None])[0]
    if not job or job.get('status') == 'running':
        return None
    identity = f"{job['id']}:{phase}"
    if identity in _FINISHED:
        return None

    steps = json.loads(job['steps']) if isinstance(job.get('steps'), str) else job.get('steps') or []
    from api.daily_continuation import interrupted_job
    if interrupted_job(job, steps, phase):
        key = 'daily_continuation_' + job['id']
        existing = read_checkpoint(client, key)
        if existing:
            return {'phase': phase, 'continuation': 'already_claimed'}
        claim = replace_checkpoint(client, key, {'status': 'running', 'phase': phase, 'attempts': 1}, None)
        if not claim:
            return None
        from api.daily_bot_run import run_daily_job
        from api.daily_job_scheduler import get_scheduler_state
        try:
            result = asyncio.run(run_daily_job(trigger='scheduled', phase=phase,
                model_filter=get_scheduler_state().get('model_filter', 'adaptive'), resume_job_id=job['id']))
            replace_checkpoint(client, key, {'status': result.get('status', 'failed'), 'phase': phase, 'attempts': 1}, claim)
            _FINISHED.add(identity)
            return {'phase': phase, 'continuation': result}
        except Exception as error:
            replace_checkpoint(client, key, {'status': 'failed', 'phase': phase, 'attempts': 1,
                                           'error': type(error).__name__}, claim)
            raise
    planned = plan_recovery(steps, phase)
    if not planned:
        _FINISHED.add(identity)
        return None

    latest = {s.get('step'): s for s in effective_daily_steps(steps)}
    attempted_stages = executed_recovery_stages(steps)
    last_attempt = {s.get('step'): s for s in steps if s.get('recovery_attempt')}
    changed = []
    # Price repair's saved evidence can make successful earlier derivatives
    # incomplete. Re-evaluate this only after the authoritative price result.
    # Iterate the fixed order, so ML cannot run ahead of new indicators.
    planned = set(planned)
    for name in ORDER:
        if name not in planned:
            continue
        # Also survives restarts through both the job audit and durable CAS.
        if name in attempted_stages:
            marker = last_attempt.get(name, {})
            started = parse_timestamp(marker.get('timestamp'))
            if (name in {'sync_prices', 'calculate_indicators'} and marker.get('status') == 'started'
                    and started and utc_now() - started <= timedelta(minutes=15)):
                return {'phase': phase, 'waiting_for': name}
            continue
        key = f"daily_stage_retry_{job['id']}_{name}"
        existing = read_checkpoint(client, key)
        if existing:
            existing_payload = existing.get('payload') or {}
            # Older workers claimed a lease then failed before recording the
            # started step (JSONB/string CAS bug). No operation was executed:
            # repair that lease without spending the user's one actual retry.
            repair_audit = is_withheld_recovery(latest.get(name)) or existing_payload.get('status') == 'blocked' or existing_payload.get('status') == 'audit_failed' or (
                existing_payload.get('status') == 'failed'
                and existing_payload.get('error') == 'Stale recovery checkpoint')
            if repair_audit and name not in attempted_stages:
                claim = replace_checkpoint(client, key,
                    {'status':'running','stage':name,'phase':phase,'attempts':1,'audit_repaired':True}, existing)
                if not claim:
                    continue
            else:
                if existing_payload.get('status') == 'running':
                    comp = parse_timestamp(existing.get('computed_at'))
                    if comp and (utc_now() - comp) > timedelta(minutes=15):
                        replace_checkpoint(client, key, {**existing_payload, 'status': 'failed', 'error': 'Stale recovery checkpoint'}, existing)
                if name in {'sync_prices', 'calculate_indicators'} and existing_payload.get('status') == 'running':
                    # Another worker is changing the snapshot. Do not consume
                    # the dependent retry on the old inputs, or mark it done.
                    return {'phase': phase, 'waiting_for': name}
                continue
        else:
            claim = replace_checkpoint(client, key, {'status': 'running', 'stage': name, 'phase': phase, 'attempts': 1}, None)
        if not claim:
            if name in {'sync_prices', 'calculate_indicators'}:
                return {'phase': phase, 'waiting_for': name}
            continue
        try:
            append_step(client, job, {'step': name, 'status': 'started', 'details': 'Independent one-time stage recovery'})
        except Exception:
            replace_checkpoint(client, key, {'status':'audit_failed','stage':name,'phase':phase,
                                           'attempts':0,'execution_started':False}, claim)
            raise
        # Market-data consumers must not run over a still-incomplete price sync or indicator calculation.
        if name in REQUIRES_PRICES and not _price_ready_for_phase(latest.get('sync_prices'), phase):
            result = {'success': False, 'details': 'Price sync incomplete; dependent recovery withheld', 'count': 0, 'execution_started':False, 'withheld':True}
        elif name in REQUIRES_INDICATORS and latest.get('calculate_indicators', {}).get('status') != 'success':
            result = {'success': False, 'details': 'Indicators incomplete; dependent recovery withheld', 'count': 0, 'execution_started':False, 'withheld':True}
        else:
            try:
                previous = latest.get(name, {})
                if (phase == 'close' and name in {'update_positions', 'evaluate_recommendations', 'generate_recommendations', 'short_swings_daily'}) or (
                        name == 'calculate_indicators' and latest.get('sync_prices',{}).get('verified_quotes') is not None):
                    from api.recommendation_freshness import evidence_from_steps
                    previous = {**previous, 'verified_quotes': evidence_from_steps(list(latest.values()))}
                if name == 'calculate_indicators':
                    price = latest.get('sync_prices', {})
                    previous = {**previous, 'recovered_verified_quotes': _repaired_quote_versions(price)}
                result = execute_stage(name, phase, job['id'], previous)
            except Exception as error:
                result = {'success': False, 'details': str(error)[:400], 'count': 0}
        status = 'success' if result.get('success') else 'failed'
        append_step(client, job, {'step': name, 'status': status, **{k: v for k, v in result.items() if k != 'success'}})
        previous_step = latest.get(name, {})
        if name != 'sync_prices' or (result.get("coverage") or {}).get("scope") == "exchange":
            # Full exchange reconciliation is authoritative even if some prices
            # remain unavailable. Keep coverage and unresolved identities.
            latest[name] = {"step": name, "status": status,
                            "sequence": max((s.get("sequence", 0) for s in latest.values()), default=0) + 1,
                            **{k:v for k,v in result.items() if k!="success"}}
        if name == 'sync_prices' and _price_ready_for_phase(latest.get(name), phase) and _repaired_quote_versions(latest.get(name)):
            planned.update(PRICE_DERIVATIVES)
        if status == 'success' or (name == 'sync_prices' and result.get("coverage")
                                  and _price_ready_for_phase(latest.get(name), phase)
                                  and int(result["coverage"].get("success",0)) > int((previous_step.get("coverage") or {}).get("success",0))):
            changed.append(name)
        withheld = bool(result.get('withheld') or result.get('execution_started') is False)
        replace_checkpoint(client, key, {'status': 'blocked' if withheld else status,
                                          'attempts': 0 if withheld else 1, 'stage': name, 'phase': phase,
                                          'execution_started': not withheld}, claim)
    if changed:
        from api.cache_invalidation import select_cache_tags, invalidate_cache_tags
        all_steps = json.loads(job['steps']) if isinstance(job['steps'], str) else job['steps']
        tags = select_cache_tags(all_steps, changed_steps=changed)
        inv_result = invalidate_cache_tags(tags)
        if inv_result.get('error'):
            print(f"[DAILY-RECOVERY] Cache invalidation failed: {inv_result['error']}")
    _FINISHED.add(identity)
    return {'phase': phase, 'recovered': changed, 'planned': [name for name in ORDER if name in planned]}


_SAUDI_EXPECTED_STAGES = {
    'morning': ('saudi_price_sync', 'saudi_intraday_refresh', 'saudi_short_swings', 'saudi_telegram_vip', 'saudi_news_sync', 'saudi_disclosures_sync', 'cache_revalidation'),
    'midday': ('saudi_price_sync', 'saudi_intraday_refresh', 'saudi_short_swings', 'saudi_telegram_vip', 'saudi_news_sync', 'saudi_disclosures_sync', 'cache_revalidation'),
    'close': ('saudi_price_sync', 'saudi_pipeline_bootstrap', 'saudi_systems_backtests', 'saudi_telegram_vip', 'saudi_news_sync', 'saudi_disclosures_sync', 'cache_revalidation'),
}


def retry_failed_saudi_stages(now_riyadh):
    """Automatically resume an interrupted/incomplete Saudi phase using only its missing stages."""
    from api.daily_job_scheduler import _due_saudi_phase
    from api.saudi_daily_runner import run_saudi_daily_job, saudi_job_type_for_phase
    from api import stock_ai

    phase = _due_saudi_phase(now_riyadh)
    if not phase:
        return None
    stock_ai._init_supabase()
    client = stock_ai.supabase
    if not client:
        return None

    start = now_riyadh.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    job_type = saudi_job_type_for_phase(phase)
    query = (
        client.table('daily_job_runs')
        .select('id,status,steps,started_at')
        .eq('job_type', job_type)
        .gte('started_at', start.isoformat())
        .lt('started_at', (start + timedelta(days=1)).isoformat())
        .order('started_at', desc=True)
        .limit(1)
        .execute()
    )
    job = (query.data or [None])[0]
    if not job or job.get('status') == 'running':
        return None
    identity = f"saudi:{job['id']}:{phase}"
    if identity in _FINISHED:
        return None

    steps = json.loads(job['steps']) if isinstance(job.get('steps'), str) else job.get('steps') or []
    completed = {s.get('step') for s in steps if isinstance(s, dict) and s.get('status') == 'success'}
    missing = [s for s in _SAUDI_EXPECTED_STAGES[phase] if s not in completed]
    if not missing:
        _FINISHED.add(identity)
        return None

    key = f"saudi_continuation_{job['id']}"
    existing = read_checkpoint(client, key)
    if existing:
        _FINISHED.add(identity)
        return {'phase': phase, 'continuation': 'already_claimed'}
    claim = replace_checkpoint(client, key, {'status': 'running', 'phase': phase, 'missing': missing, 'attempts': 1}, None)
    if not claim:
        return None
    try:
        result = run_saudi_daily_job(phase=phase, trigger='scheduled', resume_job_id=job['id'])
        replace_checkpoint(client, key, {'status': result.get('status', 'failed'), 'phase': phase, 'attempts': 1}, claim)
        _FINISHED.add(identity)
        return {'phase': phase, 'missing': missing, 'continuation': result.get('status')}
    except Exception as error:
        replace_checkpoint(client, key, {'status': 'failed', 'phase': phase, 'attempts': 1, 'error': type(error).__name__}, claim)
        raise
