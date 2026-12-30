"""Validated EODHD inventory, atomically replaced once per scheduled week."""
import json
import os
from pathlib import Path
import tempfile
import time
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

CACHE_KEY = 'egx_inventory_eodhd'
_restored_at = {}


def _validated_snapshot(snapshot):
    metadata = snapshot['metadata']
    rows = normalize_inventory(snapshot['rows'])
    if metadata.get('source') != 'EODHD' or metadata.get('count') != len(rows):
        raise ValueError('Invalid persisted inventory metadata')
    observed = datetime.fromisoformat(metadata['fetched_at'])
    if observed.tzinfo is None:
        raise ValueError('Inventory timestamp must include timezone')
    return rows, metadata, observed


def restore_inventory(directory, client, *, force=False):
    """Restore a newer weekly snapshot after HF rebuilds its ephemeral files."""
    if client is None:
        return
    directory = Path(directory).resolve()
    key = str(directory)
    if not force and time.monotonic() - _restored_at.get(key, -3600) < 3600:
        return
    result = (client.table('market_cache').select('payload')
              .eq('cache_key', CACHE_KEY).eq('country', 'Egypt').limit(1).execute()).data or []
    if result:
        rows, metadata, observed = _validated_snapshot(result[0]['payload'])
        local = directory / 'Egypt_inventory_source.json'
        current = None
        try:
            current = datetime.fromisoformat(json.loads(local.read_text(encoding='utf-8'))['fetched_at'])
        except (OSError, ValueError, KeyError):
            pass
        if current is None or observed > current or not (directory / 'Egypt_all_symbols.json').exists():
            _atomic_json(directory / 'Egypt_all_symbols.json', rows)
            _atomic_json(local, metadata)
    _restored_at[key] = time.monotonic()


def persist_inventory(client, rows, metadata):
    normalized, metadata, _ = _validated_snapshot({'rows': rows, 'metadata': metadata})
    client.table('market_cache').upsert({'cache_key': CACHE_KEY, 'country': 'Egypt',
        'payload': {'metadata': metadata, 'rows': normalized},
        'computed_at': datetime.now(ZoneInfo('UTC')).isoformat()}).execute()
    try:
        now_iso = datetime.now(ZoneInfo('UTC')).isoformat()
        records = [
            {
                'symbol': r['Symbol'],
                'exchange': 'EGX',
                'data': {
                    'symbol': r['Symbol'],
                    'name': r.get('Name') or r['Symbol'],
                    'country': 'Egypt',
                    'currency': r.get('Currency') or 'EGP',
                    'type': r.get('Type') or 'Common Stock',
                    'isin': r.get('Isin'),
                    'isListed': True,
                    'listingStatus': 'listed',
                },
                'updated_at': now_iso,
            }
            for r in normalized
        ]
        for i in range(0, len(records), 100):
            # Inventory rows are bootstrap metadata, not a fundamentals refresh.
            # On conflict retain existing analytical JSON (industry, sector,
            # valuation, ratios and their timestamps). Listing flags are
            # reconciled separately by the daily runner against this inventory.
            client.table('stock_fundamentals').upsert(
                records[i:i+100], on_conflict='symbol,exchange', ignore_duplicates=True).execute()
    except Exception as e:
        print(f"[INVENTORY] Warning: could not seed fundamentals for inventory symbols: {e}")


def normalize_inventory(rows):
    if not isinstance(rows, list) or len(rows) < 100:
        raise ValueError('EODHD returned an empty/incomplete EGX inventory')
    unique = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('Invalid inventory row')
        code = str(row.get('Code') or row.get('Symbol') or '').strip().upper()
        if not code or not row.get('Name'):
            raise ValueError('Inventory row is missing its code/name')
        unique[code] = dict(Symbol=code,Name=row['Name'],Exchange='EGX',Country='Egypt',
                            Type=row.get('Type'),Currency=row.get('Currency'),Isin=row.get('Isin'),
                            InventorySource='EODHD')
    if len(unique) < 100:
        raise ValueError('Incomplete unique inventory')
    return [unique[s] for s in sorted(unique)]


def _atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,suffix='.tmp',delete=False) as handle:
        json.dump(value,handle,ensure_ascii=False,indent=2)
        name=handle.name
    try:
        os.replace(name,path)
    finally:
        if os.path.exists(name):
            os.remove(name)


def refresh_egx_inventory(directory, *, trigger='manual', rows=None, client=None, now=None):
    directory=Path(directory).resolve()
    target=directory/'Egypt_all_symbols.json'
    metadata_path=directory/'Egypt_inventory_source.json'
    now=(now or datetime.now(timezone.utc)).astimezone(ZoneInfo('Africa/Cairo'))
    week=_inventory_week_start(now)
    try:
        restore_inventory(directory, client, force=True)
        if trigger=='scheduled' and target.exists() and metadata_path.exists():
            metadata=json.loads(metadata_path.read_text(encoding='utf-8'))
            if metadata.get('source')=='EODHD' and metadata.get('week_start')==week:
                previous=json.loads(target.read_text(encoding='utf-8'))
                return True,[r['Symbol'] for r in previous],'Skipped - EODHD inventory already refreshed this week'
        if rows is None:
            import requests
            token=os.getenv('EODHD_API_KEY') or os.getenv('EODHD_API_TOKEN')
            if not token:
                return False,[],'EODHD API key not configured; existing inventory retained'
            response=requests.get('https://eodhd.com/api/exchange-symbol-list/EGX',
                params={'api_token':token,'fmt':'json','delisted':0},timeout=30)
            if response.status_code!=200:
                return False,[],f'EODHD returned HTTP {response.status_code}; existing inventory retained'
            rows=response.json()
        normalized=normalize_inventory(rows)
        if target.exists():
            old=json.loads(target.read_text(encoding='utf-8'))
            if len(normalized)<len(old)*0.7:
                return False,[],'Unexpected inventory shrink; existing inventory retained for review'
        metadata = dict(source='EODHD',exchange='EGX',delisted=0,count=len(normalized),
                        fetched_at=now.isoformat(),week_start=week)
        if client is not None:
            # Save before replacing the files: a failed durable write retains
            # the previous valid list and cannot falsely claim weekly success.
            persist_inventory(client, normalized, metadata)
        _atomic_json(target,normalized)
        _atomic_json(metadata_path,metadata)
        return True,[r['Symbol'] for r in normalized],f'Updated EODHD EGX inventory with {len(normalized)} symbols'
    except Exception as error:
        # Request exception strings may contain the API token; only report type.
        return False,[],f'Inventory refresh failed ({type(error).__name__}); existing inventory retained'


# Separate the weekly provider operation from the market close pipeline:
# EODHD resets its daily allowance at 00:00 UTC, independent of Cairo DST.
INVENTORY_START_UTC_MINUTE = 5
INVENTORY_END_UTC_MINUTE = 6 * 60
INVENTORY_MAX_WEEKLY_ATTEMPTS = 2


def _inventory_week_start(now):
    day = now.astimezone(ZoneInfo("Africa/Cairo")).date()
    return (day - timedelta(days=(day.weekday() + 1) % 7)).isoformat()


def early_inventory_slot(now, active_days=(0, 1, 2, 3, 6)):
    """Sunday pre-market; one bounded Monday catch-up if Sunday did not finish."""
    if now.tzinfo is None:
        raise ValueError("Inventory scheduler requires timezone-aware time")
    utc = now.astimezone(timezone.utc)
    local = utc.astimezone(ZoneInfo("Africa/Cairo"))
    minute = utc.hour * 60 + utc.minute
    if local.weekday() not in (6, 0) or local.weekday() not in active_days:
        return None
    if not INVENTORY_START_UTC_MINUTE <= minute < INVENTORY_END_UTC_MINUTE:
        return None
    return _inventory_week_start(local), utc.date().isoformat()


def fetch_eodhd_quota(token, now=None, *, request_get=None):
    """Zero-cost account usage endpoint; return only bounded numeric diagnostics."""
    now = now or datetime.now(timezone.utc)
    if not token:
        return {"available": False, "reason": "missing_api_key"}
    try:
        if request_get is None:
            import requests
            request_get = requests.get
        response = request_get("https://eodhd.com/api/user",
                               params={"api_token": token, "fmt": "json"}, timeout=12)
        if response.status_code != 200:
            return {"available": False, "reason": "usage_http_error", "http_status": response.status_code}
        data = response.json()
        usage_date = date.fromisoformat(str(data["apiRequestsDate"])[:10])
        utc_day = now.astimezone(timezone.utc).date()
        used = int(data["apiRequests"])
        limit = int(data["dailyRateLimit"])
        extra = int(data.get("extraLimit") or 0)
        if min(used, limit, extra) < 0 or usage_date > utc_day:
            raise ValueError("Invalid quota response")
        # The provider resets lazily on the first paid call after UTC midnight.
        effective_used = used if usage_date == utc_day else 0
        return {
            "available": True,
            "usage_date": usage_date.isoformat(),
            "used_today": effective_used,
            "daily_limit": limit,
            "remaining_daily": max(0, limit - effective_used),
            "extra_calls": extra,
            "lazy_utc_reset": usage_date < utc_day,
        }
    except Exception as exc:
        # Never leak the token, raw account response, or exception URL.
        return {"available": False, "reason": "usage_unavailable", "error_type": type(exc).__name__}


def _read_durable_inventory(client, now):
    if client is None:
        raise RuntimeError("inventory database unavailable")
    result = (client.table("market_cache").select("payload")
              .eq("cache_key", CACHE_KEY).eq("country", "Egypt").limit(1).execute()).data or []
    if not result:
        return [], {}, False
    rows, meta, observed = _validated_snapshot(result[0]["payload"])
    local_date = observed.astimezone(ZoneInfo("Africa/Cairo")).date()
    current = (meta.get("week_start") == _inventory_week_start(now)
               and _inventory_week_start(observed) == _inventory_week_start(now)
               and local_date <= now.astimezone(ZoneInfo("Africa/Cairo")).date()
               and observed <= now)
    return rows, meta, current


def _inventory_checkpoint_key(week):
    return f"egx_inventory_weekly:{week}"


def weekly_inventory_status(client, now=None):
    """After-close audit only. Never calls EODHD or rewrites the list."""
    from api.daily_recovery_state import read_checkpoint
    now = now or datetime.now(timezone.utc)
    try:
        rows, meta, current = _read_durable_inventory(client, now)
        cp = read_checkpoint(client, _inventory_checkpoint_key(_inventory_week_start(now)))
        state = (cp or {}).get("payload") or {}
        if current and state.get("status") == "completed":
            return True, len(rows), "Verified weekly early inventory refresh and listing reconciliation"
        if current and not state:
            return True, len(rows), "Current authoritative inventory exists (early scheduler receipt unavailable)"
        if current:
            return False, len(rows), "Current inventory saved; listing reconciliation not confirmed"
        status = state.get("status", "no_early_attempt")
        return False, len(rows), f"Weekly inventory not verified; early status={status}; last fetch={meta.get('fetched_at', 'missing')}"
    except Exception as exc:
        return False, 0, f"Weekly inventory status unavailable ({type(exc).__name__})"


def run_early_inventory_refresh(directory, client, reconcile, *, now=None, active_days=(0, 1, 2, 3, 6)):
    """At most one attempt per UTC day and two per week, fenced durably.

    Uses the existing private checkpoint ledger; a lost response never permits
    another process to spend quota on the same day. A successful provider write
    followed by failed reconciliation is recovered without another provider call.
    No EODHD extra-call buffer is spent, no customer messages or trading.
    """
    from api.daily_recovery_state import read_checkpoint, replace_checkpoint
    now = now or datetime.now(timezone.utc)
    slot = early_inventory_slot(now, active_days)
    if slot is None:
        return {"status": "outside_window"}
    week, today = slot
    key = _inventory_checkpoint_key(week)
    try:
        # Read and validate the existing row before claiming; unknown state fails closed.
        previous = read_checkpoint(client, key)
        state = (previous or {}).get("payload") or {}
        attempts = state.get("attempts", 0)
        if not isinstance(attempts, int) or isinstance(attempts, bool) or attempts < 0:
            return {"status": "invalid_checkpoint"}
        if state.get("status") == "completed":
            return {"status": "already_completed"}
        if attempts >= INVENTORY_MAX_WEEKLY_ATTEMPTS or state.get("attempt_date") == today:
            return {"status": "attempt_already_reserved"}
        rows, _, current = _read_durable_inventory(client, now)
        claim = {
            "week_start": week, "attempt_date": today, "attempts": attempts + 1,
            "status": "claimed",
        }
        owned = replace_checkpoint(client, key, claim, previous)
        if not owned:
            return {"status": "claim_unconfirmed"}
    except Exception as exc:
        return {"status": "storage_unavailable", "error_type": type(exc).__name__}

    report = {**claim}
    try:
        if not current:
            token = os.getenv("EODHD_API_KEY") or os.getenv("EODHD_API_TOKEN")
            quota = fetch_eodhd_quota(token, now)
            report["quota"] = quota
            if not quota.get("available"):
                report["status"] = "quota_unavailable"
            elif quota.get("remaining_daily", 0) < 1:
                report["status"] = "quota_exhausted"
            else:
                # Weekly restore/validation/shrink guard stays canonical.
                ok, _, detail = refresh_egx_inventory(directory, trigger="scheduled", client=client, now=now)
                report.update(status="inventory_refresh_failed" if not ok else "inventory_saved",
                              detail=detail)
                if ok:
                    rows, _, current = _read_durable_inventory(client, now)
        if current:
            ok, _, count = reconcile([r["Symbol"] for r in rows])
            report.update(status="completed" if ok else "listing_reconciliation_failed",
                          count=len(rows), listing_changes=count)
        elif report.get("status") == "inventory_saved":
            report["status"] = "inventory_write_unverified"
    except Exception as exc:
        report.update(status="attempt_failed", error_type=type(exc).__name__)
    try:
        saved = replace_checkpoint(client, key, report, owned)
        if not saved:
            return {**report, "status": "result_unconfirmed", "attempt_outcome": report["status"]}
    except Exception as exc:
        return {**report, "status": "result_unconfirmed", "attempt_outcome": report["status"],
                "error_type": type(exc).__name__}
    return report


# A history bootstrap lane, not a change to the daytime price/ML universes.
# Current EODHD listing is proof of listing, not proof of an available quote.
ROSTER_HISTORY_CHECKPOINT = "egx_roster_history_bootstrap_v1"
ROSTER_HISTORY_LIMIT = 2
ROSTER_HISTORY_LOOKBACK = 260
ROSTER_HISTORY_COOLDOWN = timedelta(days=28)


def roster_history_slot(now, active_days=(0, 1, 2, 3, 6)):
    """One early window per Egypt trading day, well before either market opens."""
    from api.egx_trading_calendar import is_egx_session
    if now.utcoffset() is None:
        return None
    local = now.astimezone(ZoneInfo("Africa/Cairo"))
    return local.date() if local.hour == 4 and local.weekday() in active_days and is_egx_session(local) else None


def _last_closed_roster(client, day):
    """Read the prior trading day's audited price roster (successes plus failures)."""
    from api.daily_job_outcome import effective_daily_steps
    from api.egx_trading_calendar import is_egx_session
    from api.price_sync_policy import price_sync_coverage
    for offset in range(1, 15):
        prior = day - timedelta(days=offset)
        if is_egx_session(prior):
            break
    else:
        return None, set()
    start = datetime.combine(prior, datetime.min.time(), ZoneInfo("Africa/Cairo"))
    rows = (client.table("daily_job_runs").select("steps").eq("job_type", "daily_bot")
            .eq("status", "completed").gte("started_at", start.astimezone(timezone.utc).isoformat())
            .lt("started_at", (start + timedelta(days=1)).astimezone(timezone.utc).isoformat())
            .order("started_at", desc=True).limit(1).execute()).data or []
    if not rows:
        return prior, set()
    steps = rows[0].get("steps")
    steps = json.loads(steps) if isinstance(steps, str) else steps
    price = next((s for s in effective_daily_steps(steps or ()) if s.get("step") == "sync_prices"), {})
    coverage = price_sync_coverage(price)
    if not coverage or (price.get("coverage") or {}).get("session") != prior.isoformat():
        return prior, set()
    ok = set(price.get("verified_quotes") or {})
    failed = set(price.get("failed_symbols") or ())
    if any(not ticker.endswith(".EGX") for ticker in failed):
        return prior, set()
    failed = {ticker.rsplit(".", 1)[0] for ticker in failed}
    if len(ok) != coverage[0] or ok & failed or len(ok | failed) != coverage[1]:
        return prior, set()
    return prior, ok | failed


def _roster_candidates(client, symbols, now, prior_attempts):
    """Use positive listing evidence, local status and bounded indexed history probes."""
    if not symbols or len(symbols) > 64:
        return []
    funds = (client.table("stock_fundamentals").select("symbol,data").eq("exchange", "EGX")
             .in_("symbol", sorted(symbols)).limit(len(symbols)).execute()).data or []
    listed = {row["symbol"] for row in funds if
              (data := row.get("data") or {}).get("isListed") is True
              and str(data.get("listingStatus") or "").lower() == "listed"}
    stocks = (client.table("stocks").select("symbol,is_active,created_at").eq("exchange", "EGX")
              .in_("symbol", sorted(symbols)).limit(len(symbols)).execute()).data or []
    old_enough = now - timedelta(days=14)
    today = now.astimezone(ZoneInfo("Africa/Cairo")).date()
    eligible = []
    for row in stocks:
        symbol = row["symbol"]
        if (symbol not in listed or row.get("is_active") is False or not symbol.isascii()
                or not 1 <= len(symbol) <= 20 or not symbol.replace("_", "").replace("-", "").isalnum()):
            continue
        try:
            created = datetime.fromisoformat(str(row.get("created_at") or "").replace("Z", "+00:00"))
            attempted = date.fromisoformat(prior_attempts[symbol]) if symbol in prior_attempts else date.min
            if created > old_enough or today - attempted < ROSTER_HISTORY_COOLDOWN:
                continue
        except (TypeError, ValueError):
            continue
        eligible.append((attempted, symbol))
    # Probe no more than six indexed identities even if another writer has
    # just supplied history. The next ordinary phase readily picks those up.
    selected = []
    for _, symbol in sorted(eligible)[:3 * ROSTER_HISTORY_LIMIT]:
        present = (client.table("stock_prices").select("symbol").eq("symbol", symbol)
                   .eq("exchange", "EGX").limit(1).execute()).data or []
        if not present:
            selected.append(symbol)
            if len(selected) == ROSTER_HISTORY_LIMIT:
                break
    return selected


def _validated_roster_history(frame, symbol, prior, stamp):
    """Accept only exact TradingView EGX identity and coherent real daily bars."""
    from math import isfinite
    from api.egx_trading_calendar import is_egx_session
    from api.recommendation_freshness import quote_health
    if frame is None or frame.empty or len(frame) > ROSTER_HISTORY_LOOKBACK or "symbol" not in frame:
        return []
    source_id = f"EGX:{symbol}"
    if not all(value == source_id for value in frame["symbol"]):
        return []
    rows = {}
    earliest = prior - timedelta(days=550)
    for index, values in frame.iterrows():
        try:
            session = index.date()
            if not earliest <= session <= prior or not is_egx_session(session):
                continue
            if session in rows:
                return []
            if any(type(values[field]).__name__ in {"bool", "bool_"}
                   for field in ("open", "high", "low", "close", "volume")):
                continue
            volume = float(values["volume"])
            if not isfinite(volume) or not volume.is_integer() or volume <= 0:
                continue
            row = {field: float(values[field]) for field in ("open", "high", "low", "close")}
            row.update(symbol=symbol, exchange="EGX", date=session.isoformat(), volume=int(volume), updated_at=stamp)
            if quote_health(row, row["date"], require_trading=True) == "verified":
                rows[session] = row
        except (AttributeError, TypeError, ValueError, KeyError, OverflowError):
            continue
    if len(rows) < 20 or prior not in rows:
        return []
    return [rows[session] for session in sorted(rows)]


def _fetch_roster_history(symbol):
    """Exactly one attempt with the existing TradingView deadline. No paid fallback."""
    from tvDatafeed import Interval, TvDatafeed
    from api.price_sync_policy import configure_tradingview_client, fetch_tradingview_history
    tv = configure_tradingview_client(TvDatafeed())
    return fetch_tradingview_history(tv, symbol=symbol, exchange="EGX", interval=Interval.in_daily,
                                     n_bars=ROSTER_HISTORY_LOOKBACK)


def run_roster_history_bootstrap(client, *, now=None, active_days=(0, 1, 2, 3, 6)):
    """Renew at most two no-history identities outside the trading day, no model runs."""
    from api.daily_recovery_state import read_checkpoint, replace_checkpoint, utc_now
    from api.recommendation_freshness import quote_health
    now = now or utc_now()
    today = roster_history_slot(now, active_days)
    if today is None:
        return {"status": "outside_window"}
    key = ROSTER_HISTORY_CHECKPOINT
    reserved = read_checkpoint(client, key)
    state = (reserved or {}).get("payload") or {}
    if state.get("attempt_date") == today.isoformat():
        return {"status": "already_reserved"}
    attempts = state.get("attempted", {})
    if not isinstance(attempts, dict):
        return {"status": "invalid_checkpoint"}
    inventory, _, current = _read_durable_inventory(client, now)
    if not current:
        return {"status": "current_inventory_unverified"}
    prior, roster = _last_closed_roster(client, today)
    if not roster:
        return {"status": "previous_roster_unverified"}
    registry = {row["Symbol"] for row in inventory}
    # Keep only current-inventory lease history; no personal data or provider tokens.
    attempts = {sym: day for sym, day in attempts.items() if sym in registry}
    selected = _roster_candidates(client, registry - roster, now, attempts)
    if not selected:
        return {"status": "no_eligible_symbols"}
    lease = {"attempt_date": today.isoformat(), "status": "reserved",
             "attempted": {**attempts, **dict.fromkeys(selected, today.isoformat())}}
    owned = replace_checkpoint(client, key, lease, reserved)
    if not owned:
        return {"status": "reservation_unconfirmed"}
    reports = {}
    for symbol in selected:
        if roster_history_slot(utc_now(), active_days) != today:
            break
        try:
            frame = _fetch_roster_history(symbol)
            stamp = utc_now()
            if roster_history_slot(stamp, active_days) != today:
                reports[symbol] = "window_ended_before_write"
                break
            rows = _validated_roster_history(frame, symbol, prior, stamp.isoformat())
            if not rows:
                reports[symbol] = "history_unverified"
                continue
            # One bounded atomic insert; never overwrite a concurrently added price.
            client.table("stock_prices").upsert(rows, on_conflict="symbol,exchange,date",
                                                ignore_duplicates=True, returning="minimal").execute()
            reply = (client.table("stock_prices").select("date,open,high,low,close,volume", count="exact")
                     .eq("symbol", symbol).eq("exchange", "EGX").lte("date", prior.isoformat())
                     .order("date", desc=True).limit(1).execute())
            saved = (reply.data or [{}])[0]
            reports[symbol] = ("history_verified" if (reply.count or 0) >= 20
                               and quote_health(saved, prior.isoformat(), require_trading=True) == "verified"
                               and all(float(saved[field]) == rows[-1][field]
                                       for field in ("open", "high", "low", "close", "volume"))
                               else "history_write_unconfirmed")
        except Exception as exc:
            error = str(exc).lower()
            reports[symbol] = "provider_throttled" if "429" in error or "rate limit" in error else type(exc).__name__
            if reports[symbol] == "provider_throttled":
                break
    # Already reserved for crash safety; remove only positively unstarted work.
    attempted = {**attempts, **dict.fromkeys(reports, today.isoformat())}
    final = {**lease, "status": "finished", "attempted": attempted, "results": reports}
    saved = replace_checkpoint(client, key, final, owned)
    return {"status": "finished" if saved else "result_unconfirmed", "attempts": len(reports),
            "verified": sum(value == "history_verified" for value in reports.values())}
