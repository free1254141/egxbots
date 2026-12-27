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
