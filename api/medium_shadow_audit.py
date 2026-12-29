"""Opt-in private, bounded medium EGX decision tape. Not a publication input."""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import json
import math
import os
import re
import tempfile
import uuid

_CAPTURE = ContextVar("medium_shadow_capture", default=None)
MAX_ROWS = 600
MAX_BYTES = 1_000_000
MAX_FILES = 90
NAME = re.compile(r"^medium-\d{4}-\d{2}-\d{2}-[0-9a-f]{32}\.json$")
SECTION = "_medium_shadow"
DIAGNOSTIC_KEYS = ("status","reason","rejection","reason_code","rejection_detail","probability",
                   "model_buy","recently_active","confirmed_inactive")

def make_tape(preview=False):
    if preview or os.getenv("EGX_MEDIUM_SHADOW_CAPTURE", "").strip().lower() not in ("1","true","yes","on"):
        return None
    return {"schema":1,"started_at":datetime.now(timezone.utc).isoformat(),
            "scope":"observed_stages_only_not_point_in_time_certified",
            "scan_attempted":False,"rows":[],"stages":{}}

@contextmanager
def capture_scan(tape):
    token = _CAPTURE.set(tape)
    try:
        yield
    finally:
        _CAPTURE.reset(token)

def active_tape():
    return _CAPTURE.get()

def clean(value, depth=0):
    """Bounded JSON conversion. Unknown/native missing values become null."""
    if depth > 5:
        return None
    if value is None or type(value) is bool:
        return value
    if isinstance(value, str):
        return value[:180]
    if isinstance(value, dict):
        return {str(k)[:100]:clean(v,depth+1) for k,v in list(value.items())[:100]}
    if isinstance(value, (list,tuple)):
        return [clean(v,depth+1) for v in value[:100]]
    try:
        n=float(value)
        return n if math.isfinite(n) else None
    except (TypeError,ValueError,OverflowError):
        return None

def sample(diagnostic, section, payload):
    if diagnostic is None or SECTION not in diagnostic:
        return
    try:
        diagnostic[SECTION][section] = clean(payload)
    except Exception:
        # Research capture never influences a recommendation.
        diagnostic[SECTION]["capture_error"] = True

def features(diagnostic, candidate, section="features"):
    if diagnostic is None or SECTION not in diagnostic:
        return
    try:
        row=candidate.iloc[-1]
        keys=("Close","Open","High","Low","Volume","EMA_50_Ratio","SMA_50_Ratio","RSI",
              "ADX_14","feat_52w_position","CMF_20","MM_Distribution","R_VOL","feat_rel_strength","ATR_14",
              "sector","industry","peRatio","eps","dividendYield","marketCap","fund_score")
        values={k:row.get(k) for k in keys}
        sample(diagnostic,section,values)
        quality_keys=keys[5:15]
        unavailable=[k for k in quality_keys if clean(values[k]) is None or isinstance(values[k],str)]
        sample(diagnostic,"quality_feature_data", {"missing_or_nonfinite":unavailable,
               "complete":not unavailable})
        sample(diagnostic,section+"_bar_date" if section != "features" else "feature_bar_date",str(candidate.index[-1])[:10])
    except Exception:
        diagnostic[SECTION]["capture_error"] = True

def valid_primary_score(value):
    return (not isinstance(value,bool) and isinstance(value,(int,float))
            and math.isfinite(value) and 0.0 <= value <= 1.0)

def artifact_disk_fingerprint(path):
    """File observed on disk only, not proof of the cached loaded model identity."""
    try:
        p=Path(path)
        if not p.is_file() or not 0 < p.stat().st_size <= 64*1024*1024:
            return None
        with p.open("rb") as f:
            h=sha256()
            for chunk in iter(lambda:f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except Exception:
        return None

def collect_scan(tape, diagnostics, health, metadata):
    if tape is None:
        return
    try:
        tape["scan_attempted"]=True
        tape["scan_metadata"]=clean(metadata)
        tape["scan_health"]={k:clean(health.get(k)) for k in (
            "complete","scanned","expected_active","inventory_count","model_evaluated",
            "filtered_before_model","status_counts","rejection_counts","inventory","reason",
            "decision_input_coverage","invalid_quality_data_count","stale_feature_data_count")}
        tape["diagnostic_count"]=len(diagnostics)
        rows=[]
        for symbol,row in sorted(diagnostics.items())[:MAX_ROWS]:
            row_out={k:clean(row[k]) for k in DIAGNOSTIC_KEYS if k in row}
            rows.append({"symbol":symbol[:30],"exchange":"EGX",**row_out,
                         "observations":clean(row.get(SECTION,{}))})
        tape["rows"]=rows
        tape["all_diagnostic_rows_captured"]=(len(rows)==len(diagnostics)==health.get("inventory_count"))
    except Exception:
        tape["capture_error"]=True

def stage(tape, name, symbol, payload):
    if tape is None:
        return
    try:
        table=tape["stages"].setdefault(name,{})
        key=str(symbol).upper()[:30]
        if key in table or len(table)<MAX_ROWS:
            table[key]=clean(payload)
        else:
            tape["stage_truncated"]=True
    except Exception:
        tape["capture_error"]=True

def save(tape, audit, session, verified_quotes=None):
    """Single atomic local file per attempt. No network, RPC, secrets or PII."""
    if tape is None:
        return False
    if tape.get("_write_attempted"):
        return bool(tape.get("_saved"))
    tape["_write_attempted"] = True
    tmp=None
    try:
        tape["session"]=session
        tape["finished_at"]=datetime.now(timezone.utc).isoformat()
        tape["run_decision"]={k:clean(audit.get(k)) for k in (
            "date","reason_code","technical_block","market_mode","market_gate_reason",
            "model","model_card_provenance","market_context","published","dormant_council_voters",
            "council_aggregation","sector_rejected","publication_confirmation")}
        # Preserve actual gate assessments, no new scans and no implied passes.
        for key in ("data_rejected","candidates","council_rejected","structure_checks"):
            rows=audit.get(key) or []
            tape["run_decision"][key]=[clean({k:r.get(k) for k in
               ("symbol","reason","entry","target","stop","accepted","risk_reward","stop_distance_pct",
                "score","threshold","council_score","council_confirmed","entry_liquidity")
               if k in r}) for r in rows[:MAX_ROWS] if isinstance(r,dict)]
        for row in tape["rows"]:
            stamp=(verified_quotes or {}).get(row["symbol"])
            row["verified_quote_observed_at"]=clean(stamp) if isinstance(stamp,str) else None
        tape["limitations"]=[
            "Rejected early rows never enter later gates; absent evidence is NOT evaluated.",
            "Feature timestamps are source bar dates and run observations, not immutable historical revision proof.",
            "Disk hashes do not prove cached model identity; no future data reconstruction or replay approval.",
            "Local files may disappear on HF restart and are not stored in public market_cache."
        ]
        payload=json.dumps(tape,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode()
        if len(payload)>MAX_BYTES:
            return False
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}",str(session)):
            return False
        directory=Path(os.getenv("EGX_MEDIUM_SHADOW_DIR","/tmp/egxbots-medium-shadow"))
        directory.mkdir(parents=True,exist_ok=True,mode=0o700)
        if directory.is_symlink() or directory.stat().st_mode & 0o077:
            return False
        final=directory/f"medium-{session}-{uuid.uuid4().hex}.json"
        with tempfile.NamedTemporaryFile(dir=directory,prefix=".pending-",delete=False) as f:
            tmp=Path(f.name)
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp,final);tmp=None
        tape["_saved"] = True
        # Bounded retention only for our own names; no unrelated files touched.
        files=sorted((p for p in directory.iterdir() if NAME.fullmatch(p.name) and p.is_file() and not p.is_symlink()),
                     key=lambda p:p.stat().st_mtime,reverse=True)
        for p in files[MAX_FILES:]:
            p.unlink(missing_ok=True)
        return True
    except Exception:
        return False
    finally:
        if tmp is not None:
            try:tmp.unlink(missing_ok=True)
            except OSError:pass
