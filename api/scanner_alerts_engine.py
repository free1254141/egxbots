"""
Native Python Scanner Alerts Engine for EGX BOTS.
Runs directly on Hugging Face Spaces / Python Backend without triggering Vercel Serverless Functions.
Evaluates EGX market breadth, volume surge, breakout, and RSI oversold bounces,
manages active swing signal trade plans, and dispatches alerts to Telegram VIP Channel.
"""
import os
import sys
import math
import random
import time
import json
import logging
import urllib.request
import urllib.error
import requests
import re
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from typing import Dict, Any, List, Optional, Tuple, Set
import hashlib
import uuid
from copy import deepcopy
from urllib.parse import urlencode

from api.agentic_chat.intraday_volume import resolve_intraday_r_vol
from api.recommendation_policy import (
    corporate_action_factor_matches_gap,
    corporate_action_verified_factor,
    is_corporate_action_gap,
)

logger = logging.getLogger("scanner_alerts_engine")
logger.setLevel(logging.INFO)

try:
    from dotenv import load_dotenv
    load_dotenv()
    base_env = os.path.join(os.path.dirname(__file__), "..", ".env")
    if os.path.exists(base_env):
        load_dotenv(base_env)
except Exception:
    pass

CAIRO_TZ = ZoneInfo("Africa/Cairo")
BOT_STATE_KEY = "scanner_alerts"
DEFAULT_VIP_CHANNEL_CHAT_ID = "-1003906516349"
DEFAULT_FREE_CHANNEL_CHAT_ID = "-1002083067817_153"

# TradingView's EGX feed reports update_mode=delayed_streaming_900 for every sampled
# symbol, so the price shown is ~15 minutes behind the exchange. Never present it as
# a tick-by-tick quote; disclose the delay next to every published entry.
TV_PROVIDER = "tradingview_screener"
TV_DATA_DELAY_SECONDS = 900
TV_PRICE_SOURCE = "tradingview_delayed_900"
EGX_SESSION_OPEN_MIN = 10 * 60
EGX_SESSION_CLOSE_MIN = 14 * 60 + 30
# Drain the delayed closing feed with one extra scan interval.
EGX_OBSERVATION_DRAIN_MIN = EGX_SESSION_CLOSE_MIN + 20
MAX_OBSERVATION_EXTRA_LAG_SECONDS = 10 * 60
OBSERVATION_EVIDENCE_VERSION = "egx_provider_observation_v1"

# Execution realism: entries are published at the signal price but the user cannot
# reliably fill there. 0.5% covers the observed bid/ask + reaction slippage, and it
# is also the widest price that still preserves the advertised R:R.
SLIPPAGE_PCT = 0.5
MAX_ENTRY_PCT = 0.5

# Signals fired after this Cairo time cannot realistically be acted on before the
# close, so they are published as "watch next session" instead of fresh entries.
LATE_SIGNAL_CUTOFF = "13:30"
# A stock already this far above the day open is extended; warn instead of "enter now".
EXTENDED_FROM_OPEN_PCT = 3.0
# Measured on 168/169 delivered EGX signals (2026-11-01..2026-12-03, net of 0.5% slippage,
# paired with causal prior-day EMA20 caps 5% volume / 8% breakout; in-sample):
#   - open <= 1.0%: blocked flat-open stocks in volume_surge (requires >= +1.5%) & breakout (>= +2.2%),
#     leaving volume_surge n=12, avg=-0.18%, PF=0.88; momentum n=17, avg=+0.64%, PF=1.49.
#   - open <= 2.5%: volume_surge flips to n=19, avg=+0.45%, win=42.1%, PF=1.37; breakout preserves
#     n=5, avg=+2.61%, win=80.0%, PF=4.28; combined momentum n=24 (+41%), avg=+0.90%, win=50.0%, PF=1.80
#     (ALL with unchanged rsi_oversold: n=62, avg=+0.67%, PF=1.61). Stays below EXTENDED_FROM_OPEN_PCT (3.0%).
# Requires forward validation via signals_kpis before treating threshold as confirmed.
MAX_DISTANCE_FROM_OPEN_PCT = 2.5

# Measured on 169 delivered scanner signals (2026-11-01..2026-12-03, net of the
# 0.5% slippage): momentum entries already >5% (volume) / >8% (breakout) above
# EMA20 gave the edge back. Tightening the old 12% cap lifted volume_surge
# PF 1.00 -> 1.65 (n 76 -> 35) and breakout PF 0.75 -> 1.65 (n 55 -> 23).
MAX_DIST_FROM_EMA20_PCT_VOL = 5.0
MAX_DIST_FROM_EMA20_PCT_BO = 8.0

# Exit style per scanner type. Only RSI mean-reversion rewarded trend riding on the
# measured history (fixed +4% target: +1.47%/trade vs EMA10 trail: +4.83%, n=18),
# while momentum signals gave their edge back when held. Runner mode therefore:
# never closes at T1, protects capital once T1 prints, and trails until EMA10 breaks.
EXIT_MODE_BY_TYPE = {"rsi_oversold": "runner"}
TREND_MAX_SESSIONS = 15

SCANNER_PROFILES = {
    "volume_surge": {
        "t1_pct": 4.5,
        "t2_pct": 7.5,
        "sl_pct": 3.0,
        "max_sessions": 4,
        "be_lock_pct": 0.5,
        "title_ar": "السيولة الفائقة",
    },
    "breakout": {
        "t1_pct": 6.0,
        "t2_pct": 9.5,
        "sl_pct": 3.5,
        "max_sessions": 5,
        "be_lock_pct": 0.5,
        "title_ar": "اختراق فني",
    },
    "rsi_oversold": {
        "t1_pct": 4.0,
        "t2_pct": 6.5,
        "sl_pct": 2.8,
        "max_sessions": 3,
        "be_lock_pct": 0.5,
        "title_ar": "تشبع بيعي",
    },
}

SAUDI_SCANNER_PROFILES = {
    "volume_surge": {
        "t1_pct": 3.8,
        "t2_pct": 6.0,
        "sl_pct": 3.5,
        "max_sessions": 6,
        "be_lock_pct": 0.5,
        "title_ar": "السيولة الفائقة",
    },
    "breakout": {
        "t1_pct": 4.5,
        "t2_pct": 7.0,
        "sl_pct": 3.5,
        "max_sessions": 6,
        "be_lock_pct": 0.5,
        "title_ar": "اختراق فني",
    },
    "rsi_oversold": {
        "t1_pct": 3.5,
        "t2_pct": 5.5,
        "sl_pct": 3.0,
        "max_sessions": 5,
        "be_lock_pct": 0.5,
        "title_ar": "تشبع بيعي",
    },
}


def _is_saudi_exchange(exchange: Optional[str]) -> bool:
    ex = (exchange or "EGX").strip().upper()
    return ex in ("TASI", "TADAWUL", "SA", "SAUDI")

def get_cairo_now():
    now_cairo = datetime.now(CAIRO_TZ)
    day = now_cairo.weekday()  # Mon=0, Tue=1, Wed=2, Thu=3, Fri=4, Sat=5, Sun=6
    # EGX trading days: Sun(6), Mon(0), Tue(1), Wed(2), Thu(3)
    from api.egx_trading_calendar import is_egx_session
    is_trading_day = is_egx_session(now_cairo)
    total_min = now_cairo.hour * 60 + now_cairo.minute
    is_trading_hours = is_trading_day and (EGX_SESSION_OPEN_MIN <= total_min <= EGX_SESSION_CLOSE_MIN)
    is_observation_window = is_trading_day and (EGX_SESSION_OPEN_MIN <= total_min <= EGX_OBSERVATION_DRAIN_MIN)
    time_str = now_cairo.strftime("%H:%M")
    date_str = now_cairo.strftime("%Y-%m-%d")
    return {
        "day": day,
        "hour": now_cairo.hour,
        "minute": now_cairo.minute,
        "second": now_cairo.second,
        "is_trading_day": is_trading_day,
        "is_trading_hours": is_trading_hours,
        "is_observation_window": is_observation_window,
        "time_str": time_str,
        "date_str": date_str,
    }

def get_supabase_config():
    url = (os.getenv("SUPABASE_URL") or os.getenv("NEXT_PUBLIC_SUPABASE_URL") or "").rstrip("/")
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY") or os.getenv("NEXT_PUBLIC_SUPABASE_ANON_KEY") or ""
    if not url or not key:
        return None, None
    return url, key

def supabase_get(endpoint: str, timeout: int = 15) -> Optional[Any]:
    url, key = get_supabase_config()
    if not url or not key:
        return None
    full_url = f"{url}/rest/v1/{endpoint}"
    req = urllib.request.Request(
        full_url,
        headers={
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        }
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        logger.warning(f"[SCANNER_PY] GET {endpoint} failed: {e}")
        return None

def supabase_upsert(table: str, payload: Dict[str, Any], on_conflict: str = "bot_id", timeout: int = 15) -> bool:
    url, key = get_supabase_config()
    if not url or not key:
        return False
    full_url = f"{url}/rest/v1/{table}?on_conflict={on_conflict}"
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        full_url,
        data=data,
        method="POST",
        headers={
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Prefer": "resolution=merge-duplicates",
        }
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status in (200, 201, 204)
    except Exception as e:
        logger.warning(f"[SCANNER_PY] UPSERT {table} failed: {e}")
        return False

# Same-row compare-and-set checkpoint: unlike an upsert, the write succeeds
# only against the exact revision read, including cross-process contenders.
# The lease is persisted beside scanner state so a crashed worker cannot
# overwrite a newer owner's state or send a second claim.
SCANNER_LEASE_SECONDS = 300
SCANNER_LEASE_KEY = "_scanner_write_lease"

def _cas_scanner_state(expected, state):
    url, key = get_supabase_config()
    if not url or not key:
        return None
    revision = datetime.now(timezone.utc).isoformat()
    body = {"bot_id": BOT_STATE_KEY, "state": state, "updated_at": revision}
    headers = {"apikey": key, "Authorization": f"Bearer {key}",
               "Content-Type": "application/json", "Prefer": "return=representation"}
    if expected is None:
        method = "POST"
        endpoint = "bot_states?on_conflict=bot_id"
        headers["Prefer"] += ",resolution=ignore-duplicates"
    else:
        if "updated_at" not in expected:
            return None
        method = "PATCH"
        old = expected["updated_at"]
        endpoint = "bot_states?" + urlencode({"bot_id": f"eq.{BOT_STATE_KEY}",
                                               "updated_at": f"eq.{old}" if old else "is.null"})
    req = urllib.request.Request(f"{url}/rest/v1/{endpoint}",
        data=json.dumps(body).encode("utf-8"), method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            rows = json.loads(resp.read().decode("utf-8"))
        if isinstance(rows, list) and len(rows) == 1:
            returned = rows[0]
            if returned.get("bot_id") == BOT_STATE_KEY and returned.get("state") == state and returned.get("updated_at"):
                return returned
    except Exception as exc:
        logger.warning("[SCANNER_CAS] write unconfirmed: %s", type(exc).__name__)
    return None


class _ScannerStateLease:
    def __init__(self, row):
        self.row = row
        self.owner = uuid.uuid4().hex
        self.deadline = None
        self.owned = False

    def acquire(self):
        state = dict((self.row or {}).get("state") or {})
        current = state.get(SCANNER_LEASE_KEY)
        now = datetime.now(timezone.utc)
        if current:
            deadline = _parse_observation_time(current.get("expires_at")) if isinstance(current, dict) else None
            if not deadline or deadline > now:
                return False
        return self._write(state)

    def _write(self, state, release=False):
        now = datetime.now(timezone.utc)
        if self.owned and (not self.deadline or now >= self.deadline):
            self.owned = False
            return False
        candidate = dict(state)
        expiry = now + timedelta(seconds=SCANNER_LEASE_SECONDS)
        if release:
            candidate.pop(SCANNER_LEASE_KEY, None)
        else:
            candidate[SCANNER_LEASE_KEY] = {"owner": self.owner, "expires_at": expiry.isoformat()}
        saved = _cas_scanner_state(self.row, candidate)
        if saved is None:
            self.owned = False
            return False
        self.row = saved
        self.deadline = expiry
        self.owned = not release
        return True

    def save(self, state):
        return self.owned and self._write(state)

    def release(self):
        # Use the last VERIFIED state, never a stale caller snapshot.
        if self.owned:
            return self._write(self.row.get("state") or {}, release=True)
        return False


def supabase_rpc(func_name: str, payload: Dict[str, Any], timeout: int = 15) -> Optional[Any]:
    url, key = get_supabase_config()
    if not url or not key:
        return None
    full_url = f"{url}/rest/v1/rpc/{func_name}"
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        full_url,
        data=data,
        method="POST",
        headers={
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        }
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            content = resp.read().decode("utf-8")
            return json.loads(content) if content else {}
    except Exception as e:
        logger.warning(f"[SCANNER_PY] RPC {func_name} failed: {e}")
        return None


def acquire_dispatch_slot(
    chat_id: str,
    date_str: str,
    symbols: List[str],
    category: str = "intraday_scan",
    cooldown_seconds: int = 300,
    force_bypass: bool = False,
    identity_keys: Optional[List[str]] = None,
    require_lock: bool = False,
) -> Tuple[bool, Optional[str]]:
    """
    Guarantees idempotency and prevents duplicate alerts at database level.
    Rejects duplicate batch hashes and enforces a 5-minute cooldown.
    """
    if force_bypass and not require_lock:
        return True, None
    try:
        clean_chat = str(chat_id).strip().split("_")[0]
        sorted_syms = sorted(list(set([str(s).upper() for s in symbols])))
        identity = sorted(set(str(x) for x in identity_keys)) if identity_keys else sorted_syms
        batch_raw = f"{clean_chat}_{date_str}_{category}_{','.join(identity)}"
        batch_hash = hashlib.sha256(batch_raw.encode("utf-8")).hexdigest()[:16]
        res = supabase_rpc("acquire_scanner_dispatch_lock", {
            "p_chat_id": clean_chat,
            "p_date": date_str,
            "p_batch_hash": batch_hash,
            "p_symbols": sorted_syms,
            "p_category": category,
            "p_worker": "huggingface",
            "p_cooldown_seconds": cooldown_seconds,
        })
        if res and isinstance(res, dict):
            if res.get("allowed") is True:
                dispatch_id = res.get("dispatch_id")
                return (bool(dispatch_id) or not require_lock), dispatch_id
            else:
                logger.info(f"[SCANNER_LOCK] Blocked duplicate dispatch: {res.get('reason')} (cat={category}, syms={sorted_syms})")
                return False, None
    except Exception as e:
        logger.warning(f"[SCANNER_LOCK] acquire_dispatch_slot error: {e}")
    return (False, None) if require_lock else (True, None)


def confirm_dispatch_slot(dispatch_id: Optional[str], message_id: Optional[int]):
    message_id = _message_id_of(message_id)
    if not dispatch_id or message_id is None:
        return
    try:
        supabase_rpc("confirm_scanner_dispatch", {"p_dispatch_id":dispatch_id,"p_message_id":message_id})
    except Exception as e:
        logger.warning(f"[SCANNER_LOCK] confirm_dispatch_slot error: {e}")


def _message_id_of(send_result: Any) -> Optional[int]:
    """Telegram's JSON receipt is a positive integer; no boolean/string/float coercion."""
    return send_result if type(send_result) is int and send_result > 0 else None


def release_dispatch_slot(dispatch_id: Optional[str]):
    if not dispatch_id:
        return
    try:
        supabase_rpc("delete_pending_dispatch", {
            "p_dispatch_id": dispatch_id,
        })
    except Exception as e:
        logger.warning(f"[SCANNER_LOCK] release_dispatch_slot error: {e}")


def _mirror_scanner_alert_push(chat_id: str, text: str, service_type: str = "scanner_alert") -> None:
    try:
        from api.artoro_native_push import _database, _settings, notify_from_telegram_delivery
        if not _settings():
            return
        target = str(chat_id or "").split("_", 1)[0].strip()
        vip = str(os.getenv("TELEGRAM_PRO_CHAT_ID") or "-1003906516349").split("_", 1)[0].strip()
        free = str(os.getenv("TELEGRAM_FREE_CHAT_ID") or os.getenv("TELEGRAM_CHAT_ID") or "-1002083067817").split("_", 1)[0].strip()
        if target == vip:
            label = "VIP_NOTIFY"
        elif target == free:
            label = "TELEGRAM_FREE"
        else:
            return
        notify_from_telegram_delivery(_database(), text, service_type, label)
    except Exception:
        pass


def send_telegram_alert(chat_id: str, text: str, timeout: int = 15, *, push_service_type: str = "scanner_alert", single_attempt: bool = False) -> Any:
    """Send a Telegram message. Returns True on success, the real message id when the
    provider returns one, and False on failure. Callers must use `_message_id_of`."""
    if not chat_id:
        return False

    if single_attempt:
        # A timeout can occur after Telegram accepted a send. Never fall back
        # to another relay in that case; the caller retains the exact ID claim.
        token = os.getenv("ARTORO_AI_BOT") or os.getenv("TELEGRAM_BOT_TOKEN") or os.getenv("TELEGRAM_TOKEN")
        if not token:
            return False
        target = str(chat_id).strip()
        thread_id = None
        if "_" in target and not target.startswith("@"):
            target, raw_thread = target.split("_", 1)
            try:
                thread_id = int(raw_thread)
            except ValueError:
                return False
        base = (os.getenv("TELEGRAM_RELAY_URL") or "https://api.telegram.org").rstrip("/")
        payload = {"chat_id": int(target) if target.lstrip("-").isdigit() else target,
                   "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
        if thread_id is not None:
            payload["message_thread_id"] = thread_id
        try:
            response = requests.post(f"{base}/bot{token}/sendMessage", json=payload, timeout=timeout)
            result = response.json()
            # Only an explicit Telegram parse rejection permits a safe plain-text retry.
            desc = str(result.get("description") or "").lower()
            if response.status_code == 400 and result.get("ok") is False and (
                "can't parse" in desc or "parse_mode" in desc or "entities" in desc
            ):
                payload.pop("parse_mode", None)
                payload["text"] = re.sub(r"<[^>]+>", "", text)
                response = requests.post(f"{base}/bot{token}/sendMessage", json=payload, timeout=timeout)
                result = response.json()
            if response.status_code == 200 and result.get("ok") is True:
                msg_id = _message_id_of((result.get("result") or {}).get("message_id"))
                if msg_id:
                    _mirror_scanner_alert_push(chat_id, text, push_service_type)
                    return msg_id
        except Exception as exc:
            logger.warning("[SCANNER_PY] Single-attempt delivery unconfirmed (%s); no fallback", type(exc).__name__)
        return False

    # 1. First attempt: use established TelegramBot singleton bridge with reliable Supabase Relay
    try:
        from api.telegram_bot import get_telegram_bot
        bot = get_telegram_bot()
        if bot and bot.token:
            target_chat_id = str(chat_id).strip()
            thread_id = None
            if "_" in target_chat_id and not target_chat_id.startswith("@"):
                parts = target_chat_id.split("_", 1)
                target_chat_id = parts[0]
                try:
                    thread_id = int(parts[1])
                except ValueError:
                    pass
            sent = bot.send_notification(
                text,
                chat_id=target_chat_id,
                message_thread_id=thread_id,
                wait_for_delivery=True,
            )
            if sent:
                _mirror_scanner_alert_push(chat_id, text, push_service_type)
                return True
    except Exception as e:
        logger.warning(f"[SCANNER_PY] get_telegram_bot delivery failed: {e}")

    # 2. Direct HTTP fallback (using ARTORO_AI_BOT with relay fallback and HTML error recovery)
    token = os.getenv("ARTORO_AI_BOT") or os.getenv("TELEGRAM_BOT_TOKEN") or os.getenv("TELEGRAM_TOKEN")
    if not token:
        logger.warning(f"[SCANNER_PY] Skipped Telegram dispatch (no token found in env: ARTORO_AI_BOT/TELEGRAM_BOT_TOKEN)")
        return False

    target_chat_id = str(chat_id).strip()
    thread_id = None
    if "_" in target_chat_id and not target_chat_id.startswith("@"):
        parts = target_chat_id.split("_", 1)
        target_chat_id = parts[0]
        try:
            thread_id = int(parts[1])
        except ValueError:
            pass

    relay_url = (os.getenv("TELEGRAM_RELAY_URL") or "https://api.telegram.org").rstrip("/")
    for base in [relay_url, "https://api.telegram.org"]:
        try:
            url = f"{base}/bot{token}/sendMessage"
            payload: Dict[str, Any] = {
                "chat_id": int(target_chat_id) if target_chat_id.lstrip("-").isdigit() else target_chat_id,
                "text": text,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            }
            if thread_id is not None:
                payload["message_thread_id"] = thread_id

            resp = requests.post(url, json=payload, timeout=timeout)
            try:
                res_json = resp.json()
            except Exception:
                res_json = {}

            if resp.status_code == 200 and res_json.get("ok"):
                msg_id = res_json.get("result", {}).get("message_id")
                _mirror_scanner_alert_push(chat_id, text, push_service_type)
                return msg_id if msg_id else True

            # If HTML parse error or rejected, retry without parse_mode
            desc = str(res_json.get("description", "")).lower()
            if "can't parse" in desc or "parse_mode" in desc or "entities" in desc or resp.status_code == 400:
                plain_payload = dict(payload)
                plain_payload.pop("parse_mode", None)
                plain_payload["text"] = re.sub(r"<[^>]+>", "", text)
                resp2 = requests.post(url, json=plain_payload, timeout=timeout)
                if resp2.status_code == 200 and resp2.json().get("ok"):
                    msg_id = resp2.json().get("result", {}).get("message_id")
                    _mirror_scanner_alert_push(chat_id, text, push_service_type)
                    return msg_id if msg_id else True
        except Exception as e:
            logger.warning(f"[SCANNER_PY] Telegram send failed from {base}: {e}")
            if base == relay_url:
                continue

    return False

def calculate_trade_plan(close: float, scanner_type: str, exchange: str = "EGX") -> Dict[str, Any]:
    profiles = SAUDI_SCANNER_PROFILES if _is_saudi_exchange(exchange) else SCANNER_PROFILES
    prof = profiles.get(scanner_type, profiles["volume_surge"])
    decimals = 3 if close < 20 else 2
    t1 = round(close * (1 + prof["t1_pct"] / 100.0), 2)
    t2 = round(close * (1 + prof["t2_pct"] / 100.0), 2)
    sl = round(close * (1 - prof["sl_pct"] / 100.0), 2)
    # Widest fill that still keeps the advertised reward/risk intact. Levels are
    # percentage-based (T1/SL are re-anchored to the user's actual fill), so paying
    # up to +0.5% does not shrink the reward/risk ratio.
    max_entry = round(close * (1 + MAX_ENTRY_PCT / 100.0), decimals)
    rr = round(prof["t1_pct"] / max(0.1, prof["sl_pct"]), 2)
    return {
        "target_1": t1,
        "target_1_pct": prof["t1_pct"],
        "target_2": t2,
        "target_2_pct": prof["t2_pct"],
        "stop_loss": sl,
        "stop_loss_pct": prof["sl_pct"],
        "max_sessions": prof["max_sessions"],
        "be_lock_pct": float(prof.get("be_lock_pct") or 0.0),
        "risk_reward_ratio": rr,
        "max_entry_price": max_entry,
        "max_entry_pct": MAX_ENTRY_PCT,
        # Levels implied by filling at the max entry, keeping the same percentages.
        "max_entry_stop_loss": round(max_entry * (1 - prof["sl_pct"] / 100.0), decimals),
        "max_entry_target_1": round(max_entry * (1 + prof["t1_pct"] / 100.0), decimals),
        "risk_reward_at_max_entry": rr,
    }

def count_elapsed_sessions(entry_date: str, current_date: str) -> int:
    try:
        start_d = datetime.strptime(entry_date, "%Y-%m-%d").date()
        end_d = datetime.strptime(current_date, "%Y-%m-%d").date()
        if end_d < start_d:
            return 1
        count = 0
        curr = start_d
        while curr <= end_d:
            # Mon=0, Tue=1, Wed=2, Thu=3, Sun=6
            if curr.weekday() in {6, 0, 1, 2, 3}:
                count += 1
            curr += timedelta(days=1)
        return max(1, count)
    except Exception:
        return 1


MAX_PORTFOLIO_ACTIVE = 8


def _norm_scanner_symbol(sym: Any) -> str:
    return (
        str(sym or "")
        .upper()
        .replace(".CA", "")
        .replace(".EGX", "")
        .replace(".SR", "")
        .replace(".TADAWUL", "")
        .strip()
    )


def evaluate_scanner_candidates(
    latest_by_symbol: Dict[str, Dict[str, Any]],
    *,
    sent_keys: Optional[Set[str]] = None,
    force: bool = True,
    limit_per_category: int = 2,
    exchange: str = "EGX",
    blocked_symbols: Optional[Set[str]] = None,
    market_downtrend: bool = False,
    max_distance_from_open_pct: float = MAX_DISTANCE_FROM_OPEN_PCT,
    audit: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Scanner classification, breadth-adaptive sniper gate, regime guard, and deduplication per exchange."""
    is_saudi = _is_saudi_exchange(exchange)
    sent = sent_keys or set()
    blocked_set = {_norm_scanner_symbol(s) for s in (blocked_symbols or set()) if s}
    volume_matches: List[Dict[str, Any]] = []
    breakout_matches: List[Dict[str, Any]] = []
    oversold_matches: List[Dict[str, Any]] = []

    positive_stocks = 0
    negative_stocks = 0
    neutral_stocks = 0

    valid_rows = [r for r in latest_by_symbol.values() if float(r.get("close") or 0.0) > 0]
    ema_rows = [r for r in valid_rows if float(r.get("ema_20") or 0.0) > 0]
    if len(valid_rows) >= 5 and len(ema_rows) >= 3:
        above_ema20_count = sum(
            1
            for r in valid_rows
            if float(r.get("ema_20") or 0.0) > 0 and float(r.get("close") or 0.0) >= float(r.get("ema_20") or 0.0)
        )
        green_count = sum(1 for r in valid_rows if float(r.get("change_pct") or 0.0) > 0)
        avg_chg = sum(float(r.get("change_pct") or 0.0) for r in valid_rows) / len(valid_rows)
        breadth_above_ema20_pct = (above_ema20_count / len(valid_rows)) * 100.0
        green_ratio_pct = (green_count / len(valid_rows)) * 100.0
        is_market_healthy = breadth_above_ema20_pct >= 30.0 and green_ratio_pct >= 25.0 and avg_chg > -1.2
    else:
        is_market_healthy = True

    if market_downtrend:
        is_market_healthy = False

    if is_saudi:
        effective_limit = min(limit_per_category, 1)
    else:
        effective_limit = min(limit_per_category, 1) if (not is_market_healthy or market_downtrend) else limit_per_category

    # Audit points to the same predicates as selection; no copy of filter policy.
    audit_rows = audit.setdefault("rows", {}) if audit is not None and not is_saudi else None
    if audit_rows is not None:
        audit["market"] = {"is_market_healthy": is_market_healthy, "effective_limit": effective_limit, "valid_symbols": len(valid_rows), "ema_symbols": len(ema_rows)}
    def record(sym, kind, checks):
        if audit_rows is not None:
            audit_rows.setdefault(sym, {})[kind] = {
                "failed": [name for name, passed in checks if not passed],
                "selection": "not_qualified" if not all(passed for _, passed in checks) else "qualified",
            }

    for sym, row in latest_by_symbol.items():
        close = float(row.get("close") or 0.0)
        open_p = float(row.get("open") or close)
        high_p = float(row.get("high") or close)
        low_p = float(row.get("low") or close)
        ch_pct = float(row.get("change_pct") or 0.0)
        vol = float(row.get("volume") or 0.0)
        rsi = float(row.get("rsi_14") or 50.0)
        r_vol = float(row.get("r_vol") or 0.0)
        ema_20 = float(row.get("ema_20") or 0.0)
        ema_50 = float(row.get("ema_50") or 0.0)
        bb_upper = float(row.get("bb_upper") or 0.0)
        has_bb_upper = "bb_upper" in row
        turnover = close * vol

        if close <= 0:
            for kind in ("volume_surge", "breakout", "rsi_oversold"):
                record(sym, kind, (("invalid_close", False),))
            continue

        if ch_pct > 0.1:
            positive_stocks += 1
        elif ch_pct < -0.1:
            negative_stocks += 1
        else:
            neutral_stocks += 1

        if is_saudi:
            if market_downtrend:
                continue
            candle_range = high_p - low_p
            close_pos = (close - low_p) / candle_range if candle_range > 0 else 1.0
            sniper_mode = len(valid_rows) >= 50
            min_saudi_turnover = 3_000_000.0 if is_market_healthy else 5_000_000.0
            min_vol_rvol = (2.2 if sniper_mode else 1.8) if is_market_healthy else (2.4 if sniper_mode else 2.0)
            min_bo_rvol = (2.2 if sniper_mode else 1.6) if is_market_healthy else (2.4 if sniper_mode else 1.8)
            min_ch_pct = 2.5 if sniper_mode else 2.0
            max_ch_pct = 6.5 if sniper_mode else 7.5
            max_vol_rsi = 66.0 if sniper_mode else 70.0
            max_bo_rsi = 66.0 if sniper_mode else 72.0
            # TADAWUL institutional quality gate: >= 10 SAR, green strong-close candle, rising EMA20/EMA50 alignment.
            if (
                close < 10.0
                or turnover < min_saudi_turnover
                or vol < 50_000
                or (open_p > 0 and close <= open_p)
                or (candle_range > 0 and close_pos < 0.70)
            ):
                continue
            is_uptrend = (ema_20 <= 0 or close > ema_20) and (ema_50 <= 0 or close > ema_50)
            if (
                r_vol >= min_vol_rvol
                and min_ch_pct <= ch_pct <= max_ch_pct
                and is_uptrend
                and 35.0 <= rsi <= max_vol_rsi
            ):
                volume_matches.append({
                    "symbol": sym,
                    "close": close,
                    "change_pct": ch_pct,
                    "r_vol": r_vol,
                    "rsi_14": rsi,
                })

            bb_ok = (bb_upper > 0 and close >= bb_upper * 0.998) if has_bb_upper else True
            if (
                bb_ok
                and r_vol >= min_bo_rvol
                and min_ch_pct <= ch_pct <= max_ch_pct
                and is_uptrend
                and rsi <= max_bo_rsi
            ):
                breakout_matches.append({
                    "symbol": sym,
                    "close": close,
                    "change_pct": ch_pct,
                    "r_vol": r_vol,
                    "rsi_14": rsi,
                })
            # Disable RSI oversold knife-catching on TADAWUL.
            continue

        # Exclude penny stock traps (< 1.50) and red distribution candles (EGX)
        common_checks = (("minimum_price", close >= 1.5),
                         ("distribution_candle", not (open_p > 0 and close < open_p * 0.995)))
        if not all(passed for _, passed in common_checks):
            for kind in ("volume_surge", "breakout", "rsi_oversold"):
                record(sym, kind, common_checks)
            continue

        candle_range = high_p - low_p
        close_pos = (close - low_p) / candle_range if candle_range > 0 else 1.0
        # How far the price already travelled from the session open. Entries above
        # +1% gave back the whole edge in the measured history.
        dist_from_open_pct = ((close / open_p) - 1.0) * 100.0 if open_p > 0 else 0.0
        is_uptrend = (ema_20 <= 0 or close >= ema_20) and (ema_50 <= 0 or close >= ema_50)
        not_extended_vol = ema_20 <= 0 or close <= ema_20 * (1.0 + MAX_DIST_FROM_EMA20_PCT_VOL / 100.0)
        not_extended_bo = ema_20 <= 0 or close <= ema_20 * (1.0 + MAX_DIST_FROM_EMA20_PCT_BO / 100.0)

        # 1. Volume Surge (disabled in confirmed market downtrend; requires uptrend & solid candle close)
        min_vol_rvol = 2.0 if is_market_healthy else 2.2
        min_vol_turnover = 400_000.0 if is_market_healthy else 500_000.0
        volume_checks = (
            ("momentum_regime", not market_downtrend),
            ("relative_volume", r_vol >= min_vol_rvol),
            ("absolute_volume", vol >= 50_000),
            ("turnover", turnover >= min_vol_turnover),
            ("change_range", 1.5 <= ch_pct <= 7.5),
            ("ema_trend", is_uptrend), ("ema20_distance", not_extended_vol),
            ("opening_distance", dist_from_open_pct <= max_distance_from_open_pct),
            ("strong_close", candle_range <= 0 or close_pos >= 0.55),
            ("rsi_range", 35.0 <= rsi <= 72.0),
        )
        record(sym, "volume_surge", volume_checks)
        if all(passed for _, passed in volume_checks):
            volume_matches.append({
                "symbol": sym,
                "close": close,
                "change_pct": ch_pct,
                "r_vol": r_vol,
                "rsi_14": rsi,
            })

        # 2. Breakout (disabled in confirmed market downtrend; strict green strong-close above EMA20 & EMA50)
        min_bo_change = 2.2 if is_market_healthy else 2.5
        bb_ok = (bb_upper > 0 and close >= bb_upper * 0.998) if has_bb_upper else True
        breakout_checks = (
            ("momentum_regime", not market_downtrend), ("bollinger", bb_ok),
            ("relative_volume", r_vol >= 2.0), ("absolute_volume", vol >= 50_000),
            ("turnover", turnover >= 500_000.0),
            ("change_range", min_bo_change <= ch_pct <= 7.5),
            ("ema_trend", is_uptrend), ("ema20_distance", not_extended_bo),
            ("opening_distance", dist_from_open_pct <= max_distance_from_open_pct),
            ("green_candle", open_p <= 0 or close > open_p),
            ("strong_close", candle_range <= 0 or close_pos >= 0.60),
            ("rsi_range", rsi <= 72.0),
        )
        record(sym, "breakout", breakout_checks)
        if all(passed for _, passed in breakout_checks):
            breakout_matches.append({
                "symbol": sym,
                "close": close,
                "change_pct": ch_pct,
                "r_vol": r_vol,
                "rsi_14": rsi,
            })

        # 3. RSI Oversold Rebound (allowed in downtrends only for deep oversold + strong reversal)
        not_crashing = ema_20 <= 0 or close >= ema_20 * 0.85
        max_os_rsi = 26.0 if (not is_market_healthy or market_downtrend) else 28.0
        min_os_chg = 1.5 if market_downtrend else 1.0
        oversold_checks = (
            ("rsi_range", 0.0 < rsi <= max_os_rsi),
            ("minimum_reversal", ch_pct >= min_os_chg),
            ("ema20_crash_guard", not_crashing),
            ("absolute_volume", vol >= 50_000),
            ("turnover", turnover >= 250_000.0),
        )
        record(sym, "rsi_oversold", oversold_checks)
        if all(passed for _, passed in oversold_checks):
            oversold_matches.append({
                "symbol": sym,
                "close": close,
                "change_pct": ch_pct,
                "r_vol": r_vol,
                "rsi_14": rsi,
            })

    volume_matches.sort(key=lambda x: x["r_vol"], reverse=True)
    breakout_matches.sort(key=lambda x: x["change_pct"], reverse=True)
    oversold_matches.sort(key=lambda x: x["rsi_14"])

    seen_fresh_symbols: Set[str] = set()

    def _pick(cands: List[Dict[str, Any]], kind: str) -> List[Dict[str, Any]]:
        picked: List[Dict[str, Any]] = []
        def selection(sym, reason):
            if audit_rows is not None:
                audit_rows[sym][kind]["selection"] = reason
        for idx, s in enumerate(cands):
            sym = s["symbol"]
            if sym in seen_fresh_symbols:
                selection(sym, "preceding_strategy")
                continue
            if _norm_scanner_symbol(sym) in blocked_set:
                selection(sym, "blocked_symbol")
                continue
            if not force and (
                f"{sym}:volume_surge" in sent
                or f"{sym}:breakout" in sent
                or f"{sym}:rsi_oversold" in sent
            ):
                selection(sym, "already_sent")
                continue
            picked.append(s)
            seen_fresh_symbols.add(sym)
            selection(sym, "selected_pre_lifecycle")
            if len(picked) >= effective_limit:
                if audit_rows is not None:
                    for remaining in cands[idx+1:]:
                        selection(remaining["symbol"], "category_limit")
                break
        return picked

    return {
        "final_vol": _pick(volume_matches, "volume_surge"),
        "final_bo": _pick(breakout_matches, "breakout"),
        "final_os": _pick(oversold_matches, "rsi_oversold"),
        "positive_stocks": positive_stocks,
        "negative_stocks": negative_stocks,
        "neutral_stocks": neutral_stocks,
        "is_market_healthy": is_market_healthy,
        "market_downtrend": bool(market_downtrend),
    }


def resolve_confirmed_action_dates_for_active(
    sb_client: Any,
    current_active: List[Dict[str, Any]],
    latest_by_symbol: Dict[str, Dict[str, Any]],
    *,
    as_of_date: str,
    action_date: str,
    exchange: str = "EGX",
) -> Dict[str, List[str]]:
    """Load confirmed corporate-action dates and run on-demand live verification for active scanner gaps."""
    confirmed_action_dates: Dict[str, List[str]] = {}
    if not current_active:
        return confirmed_action_dates
    try:
        from api.corporate_actions_engine import (
            load_price_adjusting_action_dates,
            verify_symbol_corporate_action_live,
        )
    except Exception:
        return confirmed_action_dates

    if sb_client is not None:
        try:
            confirmed_action_dates = load_price_adjusting_action_dates(sb_client, exchange)
        except Exception:
            confirmed_action_dates = {}

    for sig in current_active:
        sym = sig.get("symbol", "")
        sym_clean = str(sym or "").upper().split(".")[0]
        p = latest_by_symbol.get(sym) or latest_by_symbol.get(sym_clean)
        entry_date = sig.get("entry_date", "")
        if not p or not entry_date or not (as_of_date > entry_date):
            continue
        curr_price = float(p.get("close", sig.get("current_price", sig.get("entry_price", 0.0))))
        bar_open_raw = float(p.get("open") or 0.0)
        prior_ref = float(sig.get("current_price") or sig.get("entry_price") or curr_price)
        sym_dates = confirmed_action_dates.setdefault(sym_clean, [])
        existing_factor = corporate_action_verified_factor(action_date, sym_dates)
        if existing_factor is not None and corporate_action_factor_matches_gap(
            existing_factor, prior_ref, bar_open_raw if bar_open_raw > 0 else None, curr_price
        ):
            continue
        if is_corporate_action_gap(
            prior_ref,
            bar_open_raw if bar_open_raw > 0 else None,
            curr_price,
            confirmed=False,
        ):
            try:
                verified = verify_symbol_corporate_action_live(sb_client, sym_clean, exchange, action_date)
                verified_factor = corporate_action_verified_factor(action_date, [verified]) if verified else None
                if verified_factor is not None and corporate_action_factor_matches_gap(
                    verified_factor, prior_ref, bar_open_raw if bar_open_raw > 0 else None, curr_price
                ):
                    if verified not in sym_dates:
                        sym_dates.append(verified)
            except Exception:
                pass
    return confirmed_action_dates


def _attach_protection_exit_dispatch(current_closed: List[Dict[str, Any]], vip_channel: str, now_iso: str) -> List[Dict[str, Any]]:
    """Queue a newly observed flat exit, never retroactively message archive rows."""
    queued = []
    for sig in current_closed:
        if (sig.get("status") != "breakeven" or sig.get("delivered") is not True
                or not sig.get("id") or not sig.get("entry_date")):
            continue
        dispatch = sig.get("exit_dispatch") or {}
        event = dispatch.get("protection_exit_v2")
        if event is None:
            if (sig.get("exit_recorded_at") != now_iso
                    or sig.get("outcome_evidence") != "provider_observed_model_exit_not_actual_fill"
                    or not sig.get("exit_observed_at") or not sig.get("exit_observation_quote")):
                continue
            dispatch = sig.setdefault("exit_dispatch", {})
            event = dispatch.setdefault("protection_exit_v2", {"state": "pending", "channel": vip_channel})
        # An existing durable pending event may be retried after a worker restart;
        # claimed/accepted/unknown events retain their existing dedup semantics.
        if event.get("state") == "pending" and event.get("channel") == vip_channel:
            queued.append(sig)
    return queued


def step_scanner_lifecycle(
    current_active: List[Dict[str, Any]],
    current_closed: List[Dict[str, Any]],
    latest_by_symbol: Dict[str, Dict[str, Any]],
    *,
    final_vol: List[Dict[str, Any]],
    final_bo: List[Dict[str, Any]],
    final_os: List[Dict[str, Any]],
    as_of_date: str,
    action_date: str,
    action_time: str,
    now_iso: str,
    causal_be_prev_only: bool = False,
    intraday_live: bool = False,
    allow_new_entries: bool = True,
    exchange: str = "EGX",
    confirmed_action_dates: Optional[Dict[str, List[str]]] = None,
    blocked_symbols: Optional[Set[str]] = None,
    data_delay_seconds: int = TV_DATA_DELAY_SECONDS,
    price_as_of: Optional[str] = None,
    price_source: str = "unknown",
    assume_delivered: bool = False,
    late_signal_cutoff: str = LATE_SIGNAL_CUTOFF,
    strict_observations: bool = False,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Advance tracked scanner signals using exchange-calibrated breakeven, target, stop, and expiry rules."""
    is_saudi = _is_saudi_exchange(exchange)
    blocked_set = {_norm_scanner_symbol(s) for s in (blocked_symbols or set()) if s}
    hit_target_signals: List[Dict[str, Any]] = []
    stopped_out_signals: List[Dict[str, Any]] = []
    still_active_signals: List[Dict[str, Any]] = []

    for sig in current_active:
        sym = sig.get("symbol", "")
        p = latest_by_symbol.get(sym)
        observation = None
        cursor = None
        new_observation_session = False
        observed_event_time = action_time
        if strict_observations:
            clock = _parse_observation_time(now_iso)
            observation = _valid_egx_observation(p or {}, clock) if clock else None
            cursor = _parse_observation_time(sig.get("last_observation_at"))
            if observation is None or sig.get("delivered") is not True or (cursor is not None and observation < cursor):
                # No fresh provider evidence: do not change extrema, stops,
                # sessions, prices, expire or issue an exit.
                # No invented fill when the horizon is due: flag missing evidence.
                if sig.get("delivered") is True and sig.get("entry_state") != "pending_observation" and clock:
                    from api.egx_trading_calendar import is_egx_session
                    try:
                        day = datetime.fromisoformat(str(sig.get("entry_observation_session") or sig.get("entry_date"))).date()
                        today = clock.astimezone(CAIRO_TZ).date()
                        elapsed = sum(is_egx_session(day + timedelta(days=i)) for i in range(max(0,(today-day).days)+1))
                        if elapsed >= int(sig.get("max_sessions", 5)) and clock.astimezone(CAIRO_TZ).hour*60+clock.astimezone(CAIRO_TZ).minute >= EGX_SESSION_CLOSE_MIN:
                            sig = {**sig, "expiry_evidence": "pending_valid_terminal_observation"}
                    except (TypeError, ValueError):
                        pass
                still_active_signals.append(sig)
                continue
            observed_event_time = observation.astimezone(CAIRO_TZ).strftime("%H:%M")
            obs_session = observation.astimezone(CAIRO_TZ).date().isoformat()
            try:
                prior_entry_day = datetime.fromisoformat(str(sig.get("entry_date"))).date()
                if prior_entry_day.isoformat() > obs_session:
                    raise ValueError("future entry date")
            except (TypeError, ValueError):
                still_active_signals.append(sig)
                continue
            new_observation_session = bool(cursor and cursor.astimezone(CAIRO_TZ).date().isoformat() != obs_session)
            repeated_observation = bool(cursor and cursor == observation)
            if repeated_observation:
                # A previously validated terminal quote can establish horizon
                # expiration after the delay drain; don't re-evaluate extrema.
                local_clock = clock.astimezone(CAIRO_TZ)
                local_obs = observation.astimezone(CAIRO_TZ)
                if (sig.get("entry_state") != "pending_observation"
                    and int(sig.get("sessions_count", 1)) >= int(sig.get("max_sessions", TREND_MAX_SESSIONS if sig.get("exit_mode") == "runner" else 5))
                    and _safe_finite_float(p.get("close")) == _safe_finite_float(sig.get("current_price"))
                    and local_clock.hour * 60 + local_clock.minute >= EGX_SESSION_CLOSE_MIN + 15
                    and local_obs.hour * 60 + local_obs.minute >= EGX_SESSION_CLOSE_MIN - 5):
                    ref = float(sig.get("entry_price") or 0)
                    quote = float(p["close"])
                    ret = round((quote/ref-1)*100, 2)
                    expired = {**sig, "status": "target_hit" if ret > 0 else "expired",
                        "exit_date": obs_session, "exit_time": observed_event_time,
                        "exit_price": quote, "return_pct": ret, "net_return_pct": round(ret-SLIPPAGE_PCT,2),
                        "expiry_evidence": "observed_terminal_quote_after_delay_not_official_close",
                        "exit_reason": "انتهاء مدة الاحتفاظ عند آخر سعر مرصود قرب الإغلاق",
                        "outcome_evidence": "provider_observed_model_exit_not_actual_fill",
                        "exit_observed_at": observation.isoformat(), "exit_recorded_at": now_iso,
                        "exit_observation_quote": quote}
                    if sig.get("entry_state") != "reference_eligible":
                        expired["entry_evidence"] = "legacy_reference_entry_unverified"
                    (hit_target_signals if ret > 0 else stopped_out_signals).append(expired)
                    current_closed.insert(0, expired)
                else:
                    still_active_signals.append(sig)
                continue
            if sig.get("entry_state") == "pending_observation":
                notified = _parse_observation_time(sig.get("delivered_at"))
                if notified is None or observation <= notified or (
                    sig.get("is_late_session") and obs_session <= str(sig.get("entry_date"))
                ):
                    still_active_signals.append(sig)
                    continue
                # The threshold is a reference price, not a brokerage fill.
                # Do not consume extrema from before entry eligibility.
                ref = float(sig.get("entry_price") or 0)
                quote = float(p.get("close") or 0)
                planned_session = str(sig.get("entry_date") or obs_session)
                if sig.get("is_late_session"):
                    from api.egx_trading_calendar import next_egx_session, EGX_SESSION_CLOSE
                    signal_day = datetime.combine(datetime.fromisoformat(planned_session).date(), EGX_SESSION_CLOSE, tzinfo=CAIRO_TZ)
                    planned_session = next_egx_session(signal_day).isoformat()
                cap = float(sig.get("max_entry_price") or ref)
                pending_result = dict(sig)
                pending_result.update({
                    "entry_observation_price": quote,
                    "entry_observed_at": observation.isoformat(),
                    "entry_observation_session": obs_session,
                    "last_observation_at": observation.isoformat(),
                    "last_observation_session": obs_session,
                    "session_observed_high": float(p["high"]),
                    "session_observed_low": float(p["low"]),
                    "causal_highest_price": quote,
                    "current_price": quote,
                    "updated_at": now_iso,
                })
                if obs_session != planned_session or quote > cap or quote <= float(sig.get("stop_loss") or 0):
                    pending_result.update({
                        "status": "cancelled", "entry_state": "not_eligible",
                        "exit_date": obs_session, "exit_time": observed_event_time,
                        "exit_observed_at": observation.isoformat(), "exit_recorded_at": now_iso,
                        "exit_price": None, "return_pct": None, "net_return_pct": None,
                        "exit_reason": "لم يُرصد سعر دخول مؤهل بعد نشر الإشارة",
                        "outcome_evidence": "no_eligible_entry_observed", "kpi_counted": False,
                    })
                    current_closed.insert(0, pending_result)
                else:
                    pending_result.update({
                        "entry_state": "reference_eligible",
                        "sessions_count": 1,
                        "entry_evidence": "post_publication_provider_quote_not_actual_fill",
                        "return_pct": round(((quote - ref) / ref)*100, 2),
                        "net_return_pct": round(((quote - ref) / ref)*100 - SLIPPAGE_PCT, 2),
                        "highest_price": max(ref, quote), "lowest_price": min(ref, quote),
                    })
                    still_active_signals.append(pending_result)
                continue
        curr_price = (
            float(p.get("close", sig.get("current_price", sig.get("entry_price", 0.0))))
            if p
            else float(sig.get("current_price", sig.get("entry_price", 0.0)))
        )

        entry_date = sig.get("entry_date", "")
        is_price_current = as_of_date >= entry_date
        same_entry_day = bool(entry_date and as_of_date == entry_date)
        # In live intraday runs, `p["high"]`/`p["low"]` come from full-day OHLC starting at 10:00 AM
        # (before an intraday signal was issued). Never use pre-signal session lows/highs on entry day.
        use_daily_ohlc = bool(p and is_price_current and not (intraday_live and same_entry_day))
        bar_high = max(float(p.get("high", curr_price)), curr_price) if use_daily_ohlc else curr_price
        bar_low = min(float(p.get("low", curr_price)), curr_price) if use_daily_ohlc else curr_price
        if strict_observations:
            # A daily snapshot's extrema include earlier observations. On first
            # valid observation after rollout / eligibility only its close is usable.
            # On a new observed session the entire elapsed session range is causal
            # for a position already eligible in the previous session.
            use_daily_ohlc = new_observation_session
            bar_high = bar_low = curr_price
            if new_observation_session:
                bar_high = max(float(p["high"]), curr_price)
                bar_low = min(float(p["low"]), curr_price)
            elif cursor is not None:
                old_h = _safe_finite_float(sig.get("session_observed_high"))
                old_l = _safe_finite_float(sig.get("session_observed_low"))
                if old_h is not None and float(p["high"]) > old_h:
                    bar_high = max(float(p["high"]), curr_price)
                if old_l is not None and float(p["low"]) < old_l:
                    bar_low = min(float(p["low"]), curr_price)

        prev_highest = float(sig.get("highest_price") or sig.get("entry_price") or curr_price)
        # Do not newly arm a stop using historical extrema lacking provenance.
        causal_prev_highest = (
            float(sig.get("causal_highest_price") or sig.get("entry_price") or curr_price)
            if strict_observations else prev_highest
        )
        causal_highest = max(causal_prev_highest, bar_high)
        highest_price = max(prev_highest, bar_high)
        lowest_price = min(float(sig.get("lowest_price") or sig.get("entry_price") or curr_price), bar_low)
        entry_price = float(sig.get("entry_price") or curr_price or 1.0)
        return_pct = round(((curr_price - entry_price) / entry_price) * 100, 2)
        max_gain_pct = round(((highest_price - entry_price) / entry_price) * 100, 2)

        if causal_be_prev_only:
            elapsed_sessions = int(sig.get("sessions_count", 1)) + (1 if p and as_of_date > entry_date else 0)
        else:
            elapsed_sessions = count_elapsed_sessions(sig.get("entry_date", action_date), action_date)
            elapsed_sessions = max(int(sig.get("sessions_count", 1)), elapsed_sessions)

        if strict_observations:
            observed_local = observation.astimezone(CAIRO_TZ)
            from api.egx_trading_calendar import is_egx_session
            start_session = datetime.fromisoformat(str(sig.get("entry_observation_session") or entry_date or action_date)).date()
            elapsed_sessions = sum(
                is_egx_session(start_session + timedelta(days=d))
                for d in range(max(0, (observed_local.date() - start_session).days) + 1)
            ) or 1
            max_sessions = int(sig.get("max_sessions", TREND_MAX_SESSIONS if sig.get("exit_mode") == "runner" else 5))
            wall_local = clock.astimezone(CAIRO_TZ)
            obs_minutes = observed_local.hour * 60 + observed_local.minute
            wall_minutes = wall_local.hour * 60 + wall_local.minute
            expiry_basis = None
            if obs_minutes >= EGX_SESSION_CLOSE_MIN:
                expiry_basis = "observed_session_close_quote"
            elif obs_minutes >= EGX_SESSION_CLOSE_MIN - 5 and wall_minutes >= EGX_SESSION_CLOSE_MIN + 15:
                expiry_basis = "observed_terminal_quote_after_delay_not_official_close"
            elif elapsed_sessions > max_sessions:
                expiry_basis = "first_valid_later_session_quote_after_missing_terminal_observation"
            expiry_observed = bool(expiry_basis)
        else:
            expiry_observed = True
        updated_sig = dict(sig)
        updated_sig.update({
            "current_price": curr_price,
            "highest_price": highest_price,
            "lowest_price": lowest_price,
            "return_pct": return_pct,
            "net_return_pct": round(return_pct - SLIPPAGE_PCT, 2),
            "max_gain_pct": max(float(sig.get("max_gain_pct") or 0.0), max_gain_pct),
            "sessions_count": elapsed_sessions,
            "updated_at": now_iso,
        })
        if strict_observations:
            updated_sig.update({
                "last_observation_at": observation.isoformat(),
                "last_observation_session": observation.astimezone(CAIRO_TZ).date().isoformat(),
                "session_observed_high": max(float(p["high"]), float(sig.get("session_observed_high") or p["high"])) if cursor and not new_observation_session else float(p["high"]),
                "session_observed_low": min(float(p["low"]), float(sig.get("session_observed_low") or p["low"])) if cursor and not new_observation_session else float(p["low"]),
                "causal_highest_price": causal_highest,
                "observation_evidence_version": OBSERVATION_EVIDENCE_VERSION,
                "last_observation_provider": p.get("observation_provider") or TV_PROVIDER,
            })

        bar_open_raw = float(p.get("open") or 0.0) if (p and use_daily_ohlc) else 0.0
        prior_ref = float(sig.get("current_price") or entry_price)
        sym_clean = str(sym or "").upper().split(".")[0]
        verified_factor = corporate_action_verified_factor(
            action_date, (confirmed_action_dates or {}).get(sym_clean, ())
        )
        if verified_factor is not None and not corporate_action_factor_matches_gap(
            verified_factor, prior_ref, bar_open_raw if bar_open_raw > 0 else None, curr_price
        ):
            verified_factor = None
        is_confirmed = verified_factor is not None
        if (
            p
            and is_price_current
            and not same_entry_day
            and (is_confirmed or is_corporate_action_gap(
                prior_ref,
                bar_open_raw if bar_open_raw > 0 else None,
                curr_price,
                confirmed=is_confirmed,
            ))
        ):
            if verified_factor is not None:
                factor = verified_factor
                decimals = 3 if (entry_price * factor) < 20 else 2
                old_entry = entry_price
                old_stop = float(sig.get("stop_loss", 0.0))
                old_t1 = float(sig.get("target_1") or entry_price * 1.04)
                old_t2 = float(sig.get("target_2") or entry_price * 1.065)

                entry_price = round(entry_price * factor, decimals)
                prev_highest = round(prev_highest * factor, decimals)
                lowest_prev = round(float(sig.get("lowest_price") or old_entry) * factor, decimals)
                new_stop = round(old_stop * factor, decimals)
                new_t1 = round(old_t1 * factor, decimals)
                new_t2 = round(old_t2 * factor, decimals)

                highest_price = max(prev_highest, bar_high)
                causal_prev_highest = round(causal_prev_highest * factor, decimals)
                causal_highest = max(causal_prev_highest, bar_high)
                if strict_observations:
                    updated_sig["causal_highest_price"] = causal_highest
                lowest_price = min(lowest_prev, bar_low)
                return_pct = round(((curr_price - entry_price) / entry_price) * 100, 2)
                max_gain_pct = round(((highest_price - entry_price) / entry_price) * 100, 2)

                sig = {
                    **sig,
                    "entry_price": entry_price,
                    "stop_loss": new_stop,
                    "target_1": new_t1,
                    "target_2": new_t2,
                }
                updated_sig.update({
                    "entry_price": entry_price,
                    "stop_loss": new_stop,
                    "target_1": new_t1,
                    "target_2": new_t2,
                    "highest_price": highest_price,
                    "lowest_price": lowest_price,
                    "return_pct": return_pct,
                    "max_gain_pct": max(round(float(sig.get("max_gain_pct") or 0.0) * 1.0, 2), max_gain_pct),
                    "rebased_factor": round(factor, 6),
                })
                logger.info(
                    f"[SCANNER_ALERTS] Auto-rebased {sym} on {action_date} (factor={factor:.4f}): "
                    f"entry {old_entry}->{entry_price}, t1 {old_t1}->{new_t1}, sl {old_stop}->{new_stop}"
                )
            else:
                max_s = int(sig.get("max_sessions", 5))
                logger.info(
                    f"[SCANNER_ALERTS] Froze {sym} on {action_date}: unconfirmed corporate action gap "
                    f"(prior={prior_ref}, open={bar_open_raw}, close={curr_price}); keeping barriers unchanged."
                )
                frozen = dict(sig)
                frozen["sessions_count"] = elapsed_sessions
                frozen["updated_at"] = now_iso
                frozen["unconfirmed_gap_date"] = action_date
                if elapsed_sessions >= max_s and not strict_observations:
                    frozen.update({
                        "status": "expired",
                        "exit_price": curr_price,
                        "return_pct": return_pct,
                        "exit_date": action_date,
                        "exit_time": observed_event_time,
                        "exit_reason": f"انتهاء مدة الاحتفاظ ({max_s} جلسات) بعد فجوة سعرية غير مؤكدة ⏱️",
                    })
                    current_closed.insert(0, frozen)
                else:
                    still_active_signals.append(frozen)
                continue

        # Breakeven Trail: If stock reached >= +2.5% gain, raise stop loss to entry (or +0.5% net lock on TADAWUL).
        # In daily OHLC replay (causal_be_prev_only=True) and live intraday ticks (intraday_live=True),
        # only arm BE from prior observations so intra-bar/pre-entry high/low never creates false breakevens.
        be_lock_pct = (
            float(sig.get("be_lock_pct"))
            if sig.get("be_lock_pct") is not None
            else (0.5 if is_saudi else 0.0)
        )
        be_stop_floor = (
            round(entry_price * (1.0 + be_lock_pct / 100.0), 3 if entry_price < 20 else 2)
            if be_lock_pct > 0
            else entry_price
        )
        strict_causal_be = causal_be_prev_only or intraday_live
        be_reference_high = causal_prev_highest if strict_causal_be else highest_price
        has_breakeven = be_reference_high >= entry_price * 1.025
        effective_stop = max(float(sig.get("stop_loss", 0.0)), be_stop_floor) if has_breakeven else float(sig.get("stop_loss", 0.0))

        if causal_highest >= entry_price * 1.025 and (not strict_causal_be or has_breakeven):
            updated_sig["stop_loss"] = max(float(sig.get("stop_loss", 0.0)), be_stop_floor)
            updated_sig["stop_loss_pct"] = 0.0
        elif strict_causal_be and causal_highest >= entry_price * 1.025:
            # Arm for the next tick/session once today survives without stopping out
            updated_sig["be_armed_next"] = True

        bar_open = float(p.get("open") or 0.0) if (p and use_daily_ohlc) else 0.0
        hit_stop = (bar_low <= effective_stop) or (curr_price <= effective_stop)
        target_1 = float(sig.get("target_1") or entry_price * 1.04)
        is_runner = str(sig.get("exit_mode") or "") == "runner"
        # For fixed-target signals, an opening gap above T1 can establish the
        # target before the day's later low. T1 is not an exit for runners,
        # however, so it must never suppress a valid runner stop.
        gapped_to_target = (not is_runner) and bar_open > 0 and bar_open >= target_1
        if hit_stop and is_price_current and not gapped_to_target:
            if use_daily_ohlc and bar_open > 0 and bar_open <= effective_stop:
                exit_price = round(min(bar_open, effective_stop), 3 if entry_price < 20 else 2)
            else:
                exit_price = min(effective_stop, curr_price) if strict_observations else effective_stop
            realized_return = round(((exit_price - entry_price) / entry_price) * 100, 2)
            is_be = (has_breakeven or (strict_observations and effective_stop >= entry_price)) and (exit_price >= entry_price)
            is_flat_be = is_be and (realized_return <= 0.0)
            sig_patch = {
                "status": "breakeven" if is_flat_be else ("target_hit" if is_be else "stopped_out"),
                "exit_price": exit_price,
                "return_pct": realized_return,
                "exit_date": action_date,
                "exit_time": observed_event_time,
                "exit_reason": (
                    "خروج مرجعي بتفعيل وقف التعادل 🛡️"
                    if is_flat_be
                    else ("حماية الأرباح / تفعيل وقف التعادل 🛡️" if is_be else ("رصد تجاوز وقف الخسارة 🛑" if strict_observations else "ضرب وقف الخسارة 🛑"))
                ),
            }
            if is_be:
                sig_patch["is_breakeven"] = True
            updated_sig.update(sig_patch)
            if is_be and not is_flat_be:
                hit_target_signals.append(updated_sig)
            elif not is_be:
                stopped_out_signals.append(updated_sig)
            current_closed.insert(0, updated_sig)
        elif is_runner:
            # Ride the trend: T1 is a capital-protection trigger, not an exit.
            ema_ref = 0.0
            if p and (not strict_observations or p.get("has_prior_indicators") is not False):
                ema_ref = float(p.get("ema_10") or 0.0) or float(p.get("ema_20") or 0.0)
                if strict_observations and p.get("live_features_verified") is False:
                    ema_ref = 0.0  # no contemporaneous technical evidence for a trend exit
            if strict_observations:
                updated_sig["ema_trail_evidence"] = "available" if ema_ref > 0 else "missing_valid_indicator_baseline"
            t1_reached = bool(sig.get("t1_reached")) or causal_highest >= target_1
            if t1_reached:
                updated_sig["t1_reached"] = True
                updated_sig["stop_loss"] = max(float(updated_sig.get("stop_loss") or 0.0), entry_price)
                updated_sig["stop_loss_pct"] = 0.0
            # Oversold entries start below EMA10, so trailing only arms after the price
            # reclaims the average; otherwise every trade would "break" it on day one.
            ema_trail_active = bool(sig.get("ema_trail_active"))
            if ema_ref > 0 and curr_price > ema_ref:
                ema_trail_active = True
            if ema_trail_active:
                updated_sig["ema_trail_active"] = True
            ema_break = bool(
                ema_trail_active
                and ema_ref > 0
                and is_price_current
                and as_of_date > entry_date
                and curr_price < ema_ref
            )
            if ema_break:
                exit_price = curr_price
                realized_return = round(((exit_price - entry_price) / entry_price) * 100, 2)
                updated_sig.update({
                    "status": "target_hit" if realized_return > 0 else "expired",
                    "exit_price": exit_price,
                    "return_pct": realized_return,
                    "exit_date": action_date,
                    "exit_time": observed_event_time,
                    "exit_reason": (
                        "إنهاء مطاردة الترند بكسر EMA10 بعد تأمين المركز 📉"
                        if realized_return > 0
                        else "كسر EMA10 قبل تحقيق ربح — إنهاء المطاردة 📉"
                    ),
                })
                if strict_observations:
                    (hit_target_signals if realized_return > 0 else stopped_out_signals).append(updated_sig)
                current_closed.insert(0, updated_sig)
            elif expiry_observed and updated_sig["sessions_count"] >= int(sig.get("max_sessions", TREND_MAX_SESSIONS)):
                max_s = int(sig.get("max_sessions", TREND_MAX_SESSIONS))
                exit_price = curr_price
                realized_return = round(((exit_price - entry_price) / entry_price) * 100, 2)
                updated_sig.update({
                    "status": "target_hit" if realized_return > 0 else "expired",
                    "exit_price": exit_price,
                    "return_pct": realized_return,
                    "exit_date": action_date,
                    "exit_time": observed_event_time,
                    "exit_reason": (
                        f"انتهاء أفق مطاردة الترند ({max_s} جلسة) بعائد {realized_return:+.1f}% ⏳"
                    ),
                })
                if strict_observations:
                    (hit_target_signals if realized_return > 0 else stopped_out_signals).append(updated_sig)
                current_closed.insert(0, updated_sig)
            else:
                if (causal_be_prev_only or intraday_live) and updated_sig.pop("be_armed_next", False):
                    updated_sig["stop_loss"] = max(float(updated_sig.get("stop_loss", 0.0)), be_stop_floor)
                    updated_sig["stop_loss_pct"] = 0.0
                still_active_signals.append(updated_sig)
        elif causal_highest >= target_1:
            exit_price = max(target_1, bar_open) if gapped_to_target else target_1
            realized_return = round(((exit_price - entry_price) / entry_price) * 100, 2)
            updated_sig.update({
                "status": "target_hit",
                "exit_price": exit_price,
                "return_pct": realized_return,
                "exit_date": action_date,
                "exit_time": observed_event_time,
                "exit_reason": "تحقق الهدف الأول بنجاح 🎯",
            })
            hit_target_signals.append(updated_sig)
            current_closed.insert(0, updated_sig)
        elif expiry_observed and updated_sig["sessions_count"] >= int(sig.get("max_sessions", 5)):
            max_s = int(sig.get("max_sessions", 5))
            exit_price = curr_price
            realized_return = round(((exit_price - entry_price) / entry_price) * 100, 2)
            updated_sig.update({
                "status": "target_hit" if realized_return > 0 else "expired",
                "exit_price": exit_price,
                "return_pct": realized_return,
                "exit_date": action_date,
                "exit_time": observed_event_time,
                "exit_reason": "تحقق هدف جزئي 🎯" if realized_return > 0 else f"انتهاء مدة الاحتفاظ ({max_s} جلسات) ⏱️",
            })
            if strict_observations:
                (hit_target_signals if realized_return > 0 else stopped_out_signals).append(updated_sig)
            current_closed.insert(0, updated_sig)
        else:
            if (causal_be_prev_only or intraday_live) and updated_sig.pop("be_armed_next", False):
                updated_sig["stop_loss"] = max(float(updated_sig.get("stop_loss", 0.0)), be_stop_floor)
                updated_sig["stop_loss_pct"] = 0.0
            still_active_signals.append(updated_sig)

        if strict_observations and elapsed_sessions >= max_sessions:
            if updated_sig.get("status") == "active" and not expiry_observed:
                updated_sig["expiry_evidence"] = "pending_valid_terminal_observation"
            elif updated_sig.get("status") in {"target_hit", "expired"} and expiry_observed and (
                "انتهاء" in str(updated_sig.get("exit_reason") or "") or updated_sig.get("exit_reason") == "تحقق هدف جزئي 🎯"
            ):
                updated_sig["expiry_evidence"] = expiry_basis
                if expiry_basis == "first_valid_later_session_quote_after_missing_terminal_observation":
                    updated_sig["exit_reason"] = "انتهاء الأفق؛ الإغلاق المرجعي بأول سعر مرصود لاحقاً لغياب سعر نهاية الجلسة"
        if strict_observations and updated_sig.get("status") in {"target_hit","stopped_out","breakeven","expired"}:
            updated_sig.update({
                "outcome_evidence": "provider_observed_model_exit_not_actual_fill",
                "exit_observed_at": observation.isoformat(),
                "exit_recorded_at": now_iso,
                "exit_observation_quote": curr_price,
                "exit_observation_open": bar_open if use_daily_ohlc else None,
                "exit_observation_high": bar_high,
                "exit_observation_low": bar_low,
            })
            if sig.get("entry_state") != "reference_eligible":
                updated_sig["entry_evidence"] = "legacy_reference_entry_unverified"

    def _is_symbol_active_or_closed_today(symbol: str) -> bool:
        norm_sym = _norm_scanner_symbol(symbol)
        if norm_sym in blocked_set:
            return True
        if any(_norm_scanner_symbol(s.get("symbol")) == norm_sym for s in still_active_signals):
            return True
        if any(_norm_scanner_symbol(s.get("symbol")) == norm_sym and s.get("entry_date") == action_date for s in current_closed):
            return True
        return False

    if allow_new_entries:
        for scanner_type, picks in (("volume_surge", final_vol), ("breakout", final_bo), ("rsi_oversold", final_os)):
            for cand in picks:
                if len(still_active_signals) >= MAX_PORTFOLIO_ACTIVE:
                    break
                if _is_symbol_active_or_closed_today(cand["symbol"]):
                    continue
                plan = calculate_trade_plan(cand["close"], scanner_type, exchange=exchange)
                bar = latest_by_symbol.get(cand["symbol"]) or {}
                entry_observation = None
                if strict_observations:
                    clock = _parse_observation_time(now_iso)
                    entry_observation = _valid_egx_observation(bar, clock) if clock else None
                    if entry_observation is None:
                        continue
                bar_open = float(bar.get("open") or 0.0)
                close_px = float(cand["close"] or 0.0)
                dist_from_open = (
                    round(((close_px - bar_open) / bar_open) * 100.0, 2)
                    if bar_open > 0 and close_px > 0
                    else 0.0
                )
                is_late_session = action_time >= late_signal_cutoff
                exit_mode = EXIT_MODE_BY_TYPE.get(scanner_type, "target")
                new_sig = {
                    "id": f"{cand['symbol']}_{action_date}_{scanner_type}",
                    "symbol": cand["symbol"],
                    "scanner_type": scanner_type,
                    "entry_price": cand["close"],
                    # Raw signal price is kept immutable for audit; entry_price is the
                    # same number, and max_entry_price is what the user may actually pay.
                    "signal_price": cand["close"],
                    "entry_date": action_date,
                    "entry_time": action_time,
                    "target_1": plan["target_1"],
                    "target_1_pct": plan["target_1_pct"],
                    "target_2": plan["target_2"],
                    "target_2_pct": plan["target_2_pct"],
                    "stop_loss": plan["stop_loss"],
                    "stop_loss_pct": plan["stop_loss_pct"],
                    "max_entry_price": plan["max_entry_price"],
                    "max_entry_pct": plan["max_entry_pct"],
                    "risk_reward_at_max_entry": plan["risk_reward_at_max_entry"],
                    "distance_from_open_pct": dist_from_open,
                    "is_extended_from_open": dist_from_open > EXTENDED_FROM_OPEN_PCT,
                    "is_late_session": is_late_session,
                    "session_note": "للمتابعة في الجلسة القادمة" if is_late_session else None,
                    "current_price": cand["close"],
                    "highest_price": cand["close"],
                    "lowest_price": cand["close"],
                    "return_pct": 0.0,
                    "net_return_pct": round(-SLIPPAGE_PCT, 2),
                    "max_gain_pct": 0.0,
                    "status": "active",
                    "sessions_count": 1,
                    "max_sessions": TREND_MAX_SESSIONS if exit_mode == "runner" else plan["max_sessions"],
                    "exit_mode": exit_mode,
                    "t1_reached": False,
                    "ema_trail_active": False,
                    "data_delay_seconds": int(data_delay_seconds or 0),
                    "price_as_of": price_as_of,
                    "price_source": price_source,
                    "delivered": bool(assume_delivered),
                    "delivered_at": now_iso if assume_delivered else None,
                    "updated_at": now_iso,
                }
                if strict_observations:
                    new_sig.update({
                        "price_as_of": entry_observation.isoformat(),
                        "data_delay_seconds": int(bar.get("data_delay_seconds") or data_delay_seconds),
                        "price_source": TV_PRICE_SOURCE,
                        "observation_provider": bar.get("observation_provider") or TV_PROVIDER,
                        "observation_evidence_version": OBSERVATION_EVIDENCE_VERSION,
                        "entry_state": "pending_observation",
                        "return_pct": None,
                        "net_return_pct": None,
                        "entry_evidence": "provider_signal_reference_not_actual_fill",
                        "dispatch_state": "pending",
                    })
                if plan.get("be_lock_pct", 0.0) > 0:
                    new_sig["be_lock_pct"] = plan["be_lock_pct"]
                still_active_signals.append(new_sig)

    # Net (post-slippage) return for every closed signal, including legacy rows.
    # Gross `return_pct` stays untouched for audit.
    for sig in current_closed:
        if sig.get("return_pct") is not None and (
            not strict_observations or sig.get("exit_recorded_at") == now_iso
        ):
            sig["net_return_pct"] = round(float(sig.get("return_pct") or 0.0) - SLIPPAGE_PCT, 2)

    return still_active_signals, current_closed, hit_target_signals, stopped_out_signals


def compute_scanner_signals_kpis(
    final_closed: List[Dict[str, Any]],
    final_active: List[Dict[str, Any]],
    *, historical_simulation: bool = False,
) -> Dict[str, Any]:
    """Compute exact Fast Scanner portfolio KPIs matching EGX UI contract.

    Two families of numbers are published:
    - gross: raw signal price vs exit price (audit, comparable to the old UI);
    - net: gross minus `SLIPPAGE_PCT` on every round trip (what a user could keep).

    Only explicitly accepted delivery and numeric recorded outcomes count.
    Legacy unverified observations are reported separately; no historical
    customer brokerage fills are inferred.
    """
    if historical_simulation:
        final_closed = [row for row in final_closed if row.get("price_source") == "simulation"]
        final_active = [row for row in final_active if row.get("price_source") == "simulation"]

    def identity(s):
        if s.get("id"):
            return ("id", str(s["id"]))
        if s.get("symbol") and s.get("entry_date") and s.get("scanner_type"):
            return ("id", f"{_norm_scanner_symbol(s['symbol'])}_{s['entry_date']}_{s['scanner_type']}")
        return None  # ambiguous historical rows are never merged by price alone

    fields = ("symbol","entry_date","scanner_type","status","delivered","kpi_counted","is_unverified",
              "return_pct","net_return_pct","entry_price","exit_price","entry_evidence","outcome_evidence",
              "delivered_at","entry_observed_at","exit_observed_at","exit_recorded_at",
              "entry_observation_price","exit_observation_quote","entry_state","delivered_message_id")
    groups = {}
    unique = []
    for s in final_closed:
        key = identity(s)
        if key is None:
            unique.append(s)
        else:
            groups.setdefault(key, []).append(s)
    excluded_duplicate_or_conflict = 0
    for group in groups.values():
        if len(group) == 1:
            unique.append(group[0])
        elif all(all(x.get(k) == group[0].get(k) for k in fields) for x in group[1:]):
            unique.append(group[0])
            excluded_duplicate_or_conflict += len(group)-1
        else:
            # Conflicting records have no justified winner; preserve rows in
            # archival storage, exclude the entire identity from metrics.
            excluded_duplicate_or_conflict += len(group)

    def valid_gross(s):
        value = _safe_finite_float(s.get("return_pct"))
        if value is None or value < -100:
            return False  # long-only price return cannot lose more than 100%
        values = [_safe_finite_float(s.get(k)) for k in ("entry_price","exit_price")]
        if any(s.get(k) is not None and (v is None or v <= 0)
               for k,v in zip(("entry_price","exit_price"),values)):
            return False
        entry, exit_ = values
        if entry is not None and exit_ is not None:
            implied = (exit_/entry-1)*100
            if not math.isfinite(implied) or abs(implied-value) > .011:
                return False  # two-decimal return rounding only; no arbitrary upper cap
        return True

    eligible = [s for s in unique if (s.get("price_source") == "simulation" if historical_simulation else s.get("delivered") is True)
                and s.get("kpi_counted") is not False and s.get("is_unverified") is not True
                and s.get("outcome_evidence") in (None, "", "provider_observed_model_exit_not_actual_fill")
                and s.get("status") in (None, "target_hit", "stopped_out", "expired", "breakeven", "win", "loss")]
    counted = [s for s in eligible if valid_gross(s)]
    excluded_undelivered = 0 if historical_simulation else sum(1 for s in final_closed if s.get("delivered") is False)
    legacy_unknown = 0 if historical_simulation else sum(1 for s in final_closed if s.get("delivered") is None)
    excluded_without_outcome = len(final_closed) - len(counted) - excluded_undelivered - legacy_unknown
    def claims_observed(s):
        return s.get("outcome_evidence") == "provider_observed_model_exit_not_actual_fill" and s.get("entry_evidence") == "post_publication_provider_quote_not_actual_fill"

    def verified_provenance(s):
        clocks = [_parse_observation_time(s.get(k)) for k in
                  ("delivered_at","entry_observed_at","exit_observed_at","exit_recorded_at")]
        received, entry, exit_, recorded = clocks
        prices = [_safe_finite_float(s.get(k)) for k in
                  ("entry_price","exit_price","entry_observation_price","exit_observation_quote","max_entry_price")]
        if (not claims_observed(s) or s.get("entry_state") != "reference_eligible"
            or not _message_id_of(s.get("delivered_message_id"))
            or not all(clocks) or not received < entry <= exit_ <= recorded
            or not all(v is not None and v > 0 for v in prices)):
            return False
        ref, exit_price, entry_quote, exit_quote, cap = prices
        if ref > cap or entry_quote > cap:
            return False
        high = _safe_finite_float(s.get("exit_observation_high"))
        low = _safe_finite_float(s.get("exit_observation_low"))
        # A fixed target reference may lie *below* the next observed price,
        # since scanner ticks only retain new causal extrema, not a trade tape.
        # Validate the documented lifecycle rule, never claim exact target fill.
        tol = .00005
        has_range = s.get("exit_observation_high") is not None or s.get("exit_observation_low") is not None
        if has_range and (high is None or low is None or not 0 < low <= exit_quote <= high):
            return False
        if math.isclose(exit_price, exit_quote, rel_tol=0, abs_tol=tol):
            return True
        if not has_range:
            return False
        if s.get("status") in {"stopped_out","breakeven"} or s.get("is_breakeven") is True:
            return low-tol <= exit_price <= high+tol
        target = _safe_finite_float(s.get("target_1"))
        opening = _safe_finite_float(s.get("exit_observation_open"))
        if s.get("status") == "target_hit" and s.get("exit_mode") != "runner" and target is not None:
            return bool(0 < target <= exit_price+tol <= high+2*tol
                        and (math.isclose(exit_price,target,rel_tol=0,abs_tol=tol)
                             or (opening is not None and opening >= target
                                 and math.isclose(exit_price,opening,rel_tol=0,abs_tol=tol))))
        return False

    verified = [s for s in counted if verified_provenance(s)]

    def valid_net(s):
        explicit = _safe_finite_float(s.get("net_return_pct"))
        # This KPI explicitly models one fixed round-trip cost, not arbitrary
        # legacy fees. A contradictory stored net is not evidence; recompute
        # from the verified/recorded gross using the documented cost.
        modeled = float(s["return_pct"]) - SLIPPAGE_PCT
        return explicit if explicit is not None and abs(explicit-modeled) <= .011 else None

    def _rets(signals: List[Dict[str, Any]], net: bool) -> List[float]:
        out: List[float] = []
        for s in signals:
            gross = float(s.get("return_pct") or 0.0)
            if net:
                explicit = valid_net(s)
                out.append(explicit if explicit is not None else gross - SLIPPAGE_PCT)
            else:
                out.append(gross)
        return out

    def _summarize(rets: List[float]) -> Dict[str, float]:
        wins = [r for r in rets if r > 0]
        losses = [r for r in rets if r < 0]
        decided = len(wins) + len(losses)
        # Scale sums before division so even several finite giant legacy values
        # cannot create non-finite JSON. No invented maximum return. PF which
        # cannot be represented (or lacks a loss denominator) is unknown.
        scale = max((abs(r) for r in rets), default=0.0) or 1.0
        sum_wins = math.fsum(r/scale for r in wins)
        sum_losses = math.fsum(-r/scale for r in losses)
        pf = sum_wins / sum_losses if sum_losses > 0 else None
        if pf is not None and not math.isfinite(pf):
            pf = None
        from statistics import mean
        def finite_mean(values):
            return mean(values) if values else 0.0
        return {
            "win_rate_pct": round((len(wins) / decided) * 100, 1) if decided > 0 else 0.0,
            "strict_win_rate_pct": round((len(wins) / len(rets)) * 100, 1) if rets else 0.0,
            "avg_return_pct": round(finite_mean(rets), 2),
            "avg_win_pct": round(finite_mean(wins), 1),
            "avg_loss_pct": round(-finite_mean(losses), 1),
            "profit_factor": round(pf, 2) if pf is not None else None,
            "top_win_pct": max(wins, default=0.0),
        }

    gross = _summarize(_rets(counted, net=False))
    net = _summarize(_rets(counted, net=True))
    verified_net = _summarize(_rets(verified, net=True))
    breakeven_count = sum(1 for s in counted if float(s.get("return_pct") or 0.0) == 0.0)

    return {
        # gross (audit) numbers
        "win_rate_pct": gross["win_rate_pct"],
        "strict_win_rate_pct": gross["strict_win_rate_pct"],
        "breakeven_count": breakeven_count,
        "total_closed": len(final_closed),
        "total_active": len(final_active),
        "avg_win_pct": gross["avg_win_pct"],
        "avg_loss_pct": gross["avg_loss_pct"],
        "profit_factor": gross["profit_factor"],
        "top_win_pct": gross["top_win_pct"],
        "avg_return_pct": gross["avg_return_pct"],
        # net (realistic) numbers
        "slippage_pct": SLIPPAGE_PCT,
        "counted_closed": len(counted),
        "excluded_undelivered": excluded_undelivered,
        "legacy_unknown_delivery": legacy_unknown,
        "excluded_without_outcome": excluded_without_outcome,
        "net_fallback_missing_or_invalid": sum(1 for x in counted if valid_net(x) is None),
        "excluded_duplicate_or_conflict": excluded_duplicate_or_conflict,
        "invalid_return_evidence": len(eligible)-len(counted),
        "incomplete_observation_provenance": sum(1 for x in counted if claims_observed(x) and not verified_provenance(x)),
        "verified_observed_model_closed": len(verified),
        "legacy_recorded_unverified_closed": 0 if historical_simulation else len(counted) - len(verified),
        "verified_observed_model_net_avg_return_pct": verified_net["avg_return_pct"] if verified else None,
        "verified_observed_model_net_profit_factor": verified_net["profit_factor"] if verified else None,
        "performance_basis": "historical_simulation_not_published" if historical_simulation else "explicit_delivery_recorded_reference_returns_not_customer_fills",
        "net_win_rate_pct": net["win_rate_pct"],
        "net_strict_win_rate_pct": net["strict_win_rate_pct"],
        "net_avg_return_pct": net["avg_return_pct"],
        "net_avg_win_pct": net["avg_win_pct"],
        "net_avg_loss_pct": net["avg_loss_pct"],
        "net_profit_factor": net["profit_factor"],
        "net_top_win_pct": net["top_win_pct"],
    }


def run_scanner_alerts_simulation(
    bars_by_symbol: Dict[str, Any],
    *,
    meta: Optional[Dict[str, Dict[str, Any]]] = None,
    exchange: str = "TADAWUL",
    start_date: str = "2024-01-01",
    now_iso: Optional[str] = None,
    causal_be_prev_only: bool = True,
    confirmed_action_dates: Optional[Dict[str, List[str]]] = None,
) -> Dict[str, Any]:
    """
    Deterministic multi-session simulation calling the exact EGX candidate filter
    and lifecycle rules over historical daily OHLCV bars (`bars_by_symbol`).
    """
    import numpy as np
    import pandas as pd

    t0 = time.time()
    meta_map = meta or {}
    now_str = now_iso or datetime.now(timezone.utc).isoformat()
    ex_norm = (exchange or "EGX").strip().upper()
    is_saudi = ex_norm in ("TASI", "TADAWUL", "SA", "SAUDI")

    daily_rows: List[pd.DataFrame] = []
    for sym, bdf in bars_by_symbol.items():
        if bdf is None or len(bdf) < 25:
            continue
        frame = bdf.copy()
        cols_lower = {c.lower(): c for c in frame.columns}
        open_col = cols_lower.get("open")
        close_s = pd.to_numeric(frame[cols_lower["close"]], errors="coerce")
        open_s = pd.to_numeric(frame[open_col], errors="coerce") if open_col else close_s
        high_s = pd.to_numeric(frame[cols_lower["high"]], errors="coerce")
        low_s = pd.to_numeric(frame[cols_lower["low"]], errors="coerce")
        vol_s = pd.to_numeric(frame[cols_lower["volume"]], errors="coerce")

        prev_c = close_s.shift(1)
        ch_pct = ((close_s - prev_c) / prev_c.replace(0, np.nan)) * 100.0
        vol_sma20 = vol_s.rolling(20, min_periods=20).mean()
        r_vol = vol_s / vol_sma20.replace(0, np.nan)
        ema20 = close_s.ewm(span=20, adjust=False).mean()
        ema50 = close_s.ewm(span=50, adjust=False).mean()
        sma20 = close_s.rolling(20, min_periods=20).mean()
        std20 = close_s.rolling(20, min_periods=20).std()
        bb_upper = (sma20 + 2.0 * std20).fillna(0.0)

        delta = close_s.diff()
        gain = delta.clip(lower=0.0).ewm(alpha=1.0 / 14.0, min_periods=14, adjust=False).mean()
        loss = (-delta.clip(upper=0.0)).ewm(alpha=1.0 / 14.0, min_periods=14, adjust=False).mean()
        rs = gain / loss.replace(0, np.nan)
        rsi14 = 100.0 - (100.0 / (1.0 + rs))
        rsi14 = rsi14.where(~((gain == 0) & (loss == 0)), 50.0).fillna(50.0)

        idx_dates = pd.to_datetime(frame.index, errors="coerce").strftime("%Y-%m-%d")
        part = pd.DataFrame({
            "date": idx_dates,
            "symbol": str(sym).upper().split(".")[0],
            "open": open_s.values,
            "close": close_s.values,
            "high": high_s.values,
            "low": low_s.values,
            "volume": vol_s.values,
            "vol_sma20": vol_sma20.values,
            "change_pct": ch_pct.values,
            "r_vol": r_vol.values,
            "rsi_14": rsi14.values,
            "ema_20": ema20.values,
            "ema_50": ema50.values,
            "bb_upper": bb_upper.values,
        })
        part = part[part["date"] >= start_date].dropna(subset=["close", "change_pct", "r_vol"])
        if not part.empty:
            daily_rows.append(part)

    if not daily_rows:
        empty_kpis = compute_scanner_signals_kpis([], [], historical_simulation=is_saudi)
        return {
            "ok": True,
            "is_pro": True,
            "market": "TASI" if is_saudi else "EGX",
            "currency": "SAR" if is_saudi else "EGP",
            "as_of": None,
            "computed_at": now_str,
            "active_signals": [],
            "closed_signals": [],
            **({"historical_simulation_kpis": empty_kpis, "performance_basis": "historical_simulation_not_published"} if is_saudi else {"signals_kpis": empty_kpis}),
            "history": [],
            "last_scan": None,
        }

    all_df = pd.concat(daily_rows, ignore_index=True)
    dates_sorted = sorted(all_df["date"].unique())
    by_date = {d: sub for d, sub in all_df.groupby("date", sort=False)}

    current_active: List[Dict[str, Any]] = []
    current_closed: List[Dict[str, Any]] = []
    history_entries: List[Dict[str, Any]] = []
    last_stage_results: Dict[str, Any] = {}
    last_date = dates_sorted[-1]
    action_time = "15:10" if is_saudi else "14:30"

    for d_str in dates_sorted:
        sub = by_date[d_str]
        latest_by_symbol: Dict[str, Dict[str, Any]] = {}
        for r in sub.itertuples(index=False):
            latest_by_symbol[r.symbol] = {
                "symbol": r.symbol,
                "open": float(r.open),
                "close": round(float(r.close), 3 if float(r.close) < 2 else 2),
                "change_pct": round(float(r.change_pct), 2),
                "volume": float(r.volume),
                "vol_sma20": float(r.vol_sma20),
                "r_vol": round(float(r.r_vol), 2),
                "rsi_14": round(float(r.rsi_14), 1),
                "ema_20": float(r.ema_20),
                "ema_50": float(r.ema_50),
                "bb_upper": float(r.bb_upper),
                "high": float(r.high),
                "low": float(r.low),
            }

        cands = evaluate_scanner_candidates(
            latest_by_symbol,
            force=True,
            limit_per_category=1 if is_saudi else 2,
            exchange=ex_norm,
        )
        final_vol = cands["final_vol"]
        final_bo = cands["final_bo"]
        final_os = cands["final_os"]

        current_active, current_closed, _, _ = step_scanner_lifecycle(
            current_active,
            current_closed,
            latest_by_symbol,
            final_vol=final_vol,
            final_bo=final_bo,
            final_os=final_os,
            as_of_date=d_str,
            action_date=d_str,
            action_time=action_time,
            now_iso=now_str,
            causal_be_prev_only=causal_be_prev_only,
            exchange=ex_norm,
            confirmed_action_dates=confirmed_action_dates,
            price_source="simulation",
            assume_delivered=not is_saudi,
        )

        last_stage_results = {
            "volume_surge": [{"symbol": s["symbol"], "close": s["close"], "change_pct": s["change_pct"], "r_vol": s["r_vol"]} for s in final_vol],
            "breakout": [{"symbol": s["symbol"], "close": s["close"], "change_pct": s["change_pct"], "r_vol": s["r_vol"]} for s in final_bo],
            "rsi_oversold": [{"symbol": s["symbol"], "close": s["close"], "change_pct": s["change_pct"], "rsi_14": s["rsi_14"]} for s in final_os],
            "disclosures": [],
        }
        if final_vol or final_bo or final_os:
            history_entries.append({
                "timestamp": f"{d_str}T{action_time}:00+03:00" if is_saudi else f"{d_str}T{action_time}:00+02:00",
                "duration_ms": 120,
                "volume_count": len(final_vol),
                "breakout_count": len(final_bo),
                "oversold_count": len(final_os),
                "disclosures_count": 0,
                "recipients_count": 0 if is_saudi else 1,
                "triggered_by": "Saudi Native Simulation" if is_saudi else "Python Native Scheduler",
                "stage_results": last_stage_results,
            })

    def _enrich(sig_list: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        enriched: List[Dict[str, Any]] = []
        for s in sig_list:
            m = meta_map.get(str(s.get("symbol", "")).upper().split(".")[0], {})
            item = dict(s)
            if m:
                item.setdefault("name_ar", m.get("name_ar", s.get("symbol")))
                item.setdefault("name_en", m.get("name_en", s.get("symbol")))
                item.setdefault("sector", m.get("sector", "عام"))
            enriched.append(item)
        return enriched

    active_by_sym = {s["symbol"]: s for s in _enrich(current_active)}
    final_active = list(active_by_sym.values())[:40]

    closed_dedup: Dict[str, Dict[str, Any]] = {}
    for c in _enrich(current_closed):
        key = f"{c.get('symbol')}_{c.get('exit_date')}_{c.get('scanner_type')}"
        if key not in closed_dedup:
            closed_dedup[key] = c
    final_closed = list(closed_dedup.values())

    signals_kpis = compute_scanner_signals_kpis(final_closed, final_active, historical_simulation=is_saudi)
    duration_ms = int((time.time() - t0) * 1000)

    return {
        "ok": True,
        "is_pro": True,
        "market": "TASI" if is_saudi else "EGX",
        "currency": "SAR" if is_saudi else "EGP",
        "as_of": last_date,
        "computed_at": now_str,
        "active_signals": final_active,
        "closed_signals": final_closed[:1000],
        **({"historical_simulation_kpis": signals_kpis, "performance_basis": "historical_simulation_not_published"} if is_saudi else {"signals_kpis": signals_kpis}),
        "history": list(reversed(history_entries))[:60],
        "last_scan": {
            "timestamp": now_str,
            "duration_ms": duration_ms,
            "total_symbols_scanned": len(by_date.get(last_date, [])),
            "stage_results": last_stage_results,
            "alerts_dispatched": 0,
            "runner": "python-saudi-engine" if is_saudi else "python-huggingface",
        },
    }

# Optional observability, *not* a signal/fill archive. Default disabled.
_EGX_SHADOW_MAX_BYTES = 16 * 1024 * 1024
_EGX_SHADOW_MAX_RECORD = 1024 * 1024
_EGX_SHADOW_MAX_SYMBOLS = 1000


def _build_egx_shadow_audit(*, decision_at, validation_at, live_meta, live_snapshot, latest_by_symbol,
                            eval_universe, baseline, baseline_current, benchmark_gate,
                            allow_new_entries, entry_overlay_required, blocked_symbols,
                            candidate_audit, cross_system_exposure_verified=True):
    """Capture only already-consumed market evidence and actual filter decisions.

    The upper bound on availability is the fetch completion, not an imputed
    quote time. Baseline and regime retrieval are known by decision, but their
    original historical publication timestamps are unavailable here. The record
    cannot be mistaken for independent execution tape or verified market fills.
    """
    decision = decision_at.astimezone(timezone.utc)
    fetched = _parse_observation_time(live_meta.get("fetched_at"))
    symbols = sorted(set(live_snapshot) | set(latest_by_symbol))
    if len(symbols) > _EGX_SHADOW_MAX_SYMBOLS:
        raise ValueError("shadow symbol limit exceeded")
    rows = []
    fields = ("open", "high", "low", "close", "volume", "change_pct", "r_vol",
              "raw_r_vol", "rsi_14", "ema_10", "ema_20", "ema_50", "bb_upper", "vol_sma20")
    for sym in symbols:
        quote = live_snapshot.get(sym) or {}
        row = eval_universe.get(sym)
        valid_at = _valid_egx_observation(quote, validation_at) if quote else None
        reported = _parse_observation_time(quote.get("price_as_of"))
        exclusion = None
        if not quote:
            exclusion = "no_provider_row"
        elif valid_at is None:
            exclusion = _egx_observation_rejection(quote, validation_at)
        elif not latest_by_symbol.get(sym, {}).get("has_prior_indicators"):
            exclusion = "no_verified_prior_indicators"
        elif row is None:
            exclusion = "not_in_verified_evaluation_universe"
        # Keep both event time and true upper bound on receipt, or null if
        # not available. Do not infer a historical provider event from clock.
        known = fetched if fetched and valid_at and valid_at <= fetched <= decision else None
        delay = _safe_finite_float(quote.get("data_delay_seconds"))
        timestamp_usable = bool(known and delay == TV_DATA_DELAY_SECONDS
                                and (known-valid_at).total_seconds() >= TV_DATA_DELAY_SECONDS)
        item = {
            "symbol": sym, "evaluated": row is not None, "exclusion": exclusion,
            "event_at": valid_at.isoformat() if valid_at else None,
            "reported_event_at": reported.isoformat() if reported else None,
            "provider": quote.get("observation_provider") if quote.get("observation_provider") == TV_PROVIDER else None,
            "known_at_upper_bound": known.isoformat() if known else None,
            "delay_seconds": delay, "timestamp_replay_usable": timestamp_usable,
            "quote_values": {k: _safe_finite_float(quote.get(k)) for k in
                             ("open", "high", "low", "close", "volume", "change_pct")} if valid_at else None,
            "evaluated_values": {k: _safe_finite_float(row.get(k)) for k in fields} if row is not None else None,
            "feature_match_mode": quote.get("feature_match_mode") if quote.get("feature_match_mode") in ("bracket","exact") else None,
            "filters": candidate_audit.get("rows", {}).get(sym) if row is not None else None,
        }
        rows.append(item)
    return {
        "schema": "egx_scanner_shadow_observation_v1", "basis": "market_observation_not_execution",
        "decision_at": decision.isoformat(), "production_validation_at": validation_at.astimezone(timezone.utc).isoformat(),
        "snapshot_fetch_complete_at": fetched.isoformat() if fetched and fetched <= decision else None,
        "baseline_session": baseline.get("session"), "baseline_current": bool(baseline_current),
        "baseline_count": len(baseline.get("indicators") or []), "expected_symbols": baseline.get("expected_symbols"),
        "baseline_known_by": decision.isoformat() if baseline_current else None,
        "regime": benchmark_gate.get("regime"), "benchmark_available": bool(benchmark_gate.get("available")),
        "benchmark_date": benchmark_gate.get("date"), "market_downtrend": bool(benchmark_gate.get("downtrend")),
        "regime_known_by": decision.isoformat() if benchmark_gate.get("available") else None,
        "allow_new_entries": bool(allow_new_entries), "entry_overlay_required": entry_overlay_required,
        "eligible_count": len(eval_universe), "captured_symbols": len(rows),
        "timestamp_usable_count": sum(r["timestamp_replay_usable"] for r in rows),
        "blocked_symbols": sorted(blocked_symbols),
        "cross_system_exposure_verified": bool(cross_system_exposure_verified),
        "blocked_known_by": decision.isoformat() if cross_system_exposure_verified else None,
        "market_filter_context": candidate_audit.get("market"), "rows": rows,
        "lifecycle_or_delivery_verified": False,
        "independent_execution_tape": False,
    }


def _write_egx_shadow_audit(directory, record):
    """Opt-in local ring: at most two 16MiB files, no DB or provider calls.

    Directory must already be explicitly set by the operator; no default path,
    no automatic directory creation, no public state changes. Existing scanner
    CAS lease serializes writers. A missing/full/unwritable plant is audit-only.
    """
    from pathlib import Path
    root = Path(directory)
    if not root.is_absolute() or not root.is_dir():
        raise ValueError("shadow directory must be existing absolute path")
    line = (json.dumps(record, ensure_ascii=False, allow_nan=False,
                       separators=(",", ":")) + "\n").encode("utf-8")
    if len(line) > _EGX_SHADOW_MAX_RECORD or len(line) > _EGX_SHADOW_MAX_BYTES:
        raise ValueError("shadow record too large")
    active = root / "egx-scanner-shadow.jsonl"
    old = root / "egx-scanner-shadow.previous.jsonl"
    for path in (active, old):
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError("invalid audit output")
    if active.exists() and active.stat().st_size + len(line) > _EGX_SHADOW_MAX_BYTES:
        # A pre-existing oversize file is not retained and cannot grow the ring.
        if active.stat().st_size > _EGX_SHADOW_MAX_BYTES:
            raise ValueError("oversized pre-existing audit file")
        os.replace(active, old)
    if old.exists() and old.stat().st_size > _EGX_SHADOW_MAX_BYTES:
        raise ValueError("oversized previous audit file")
    fd = os.open(active, os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        with os.fdopen(fd, "ab") as fp:
            fd = None
            fp.write(line)
    finally:
        if fd is not None:
            os.close(fd)



def _egx_market_benchmark_gate(session: str) -> Dict[str, Any]:
    """Distinguish genuine bearish context from unavailable benchmark evidence."""
    from api.egx_index_identity import normalize_egx_market_status
    unavailable = {"available": False, "downtrend": False, "reason": "benchmark_context_unavailable"}
    try:
        rows = supabase_get(
            "market_cache?cache_key=eq.market_status_Egypt&country=eq.Egypt&select=payload&limit=1"
        )
        if not rows or not isinstance(rows[0].get("payload"), dict):
            return unavailable
        payload = rows[0]["payload"]
        payload = normalize_egx_market_status(payload, session=session)
        if not payload["available"]:
            return {**unavailable, "reason": "benchmark_context_stale_or_incomplete"}
        regime = str(payload.get("regime") or "").strip().lower()
        bearish = {"bear", "bearish", "panic", "stressed", "downtrend"}
        if regime not in bearish | {"bull", "bullish", "sideways", "neutral", "range"}:
            return {**unavailable, "reason": "benchmark_regime_unknown"}
        # Preserve policy for a *verified* bearish market, including the stricter
        # oversold opportunity path. Missing evidence is not a bearish regime.
        return {"available": True, "downtrend": bool(payload.get("reject_buys")) or regime in bearish,
                "reason": "benchmark_context_verified", "date": session, "regime": regime}
    except Exception as exc:
        logger.warning(f"[SCANNER_PY] market_status_Egypt check failed: {type(exc).__name__}")
        return unavailable


def _allows_egx_scanner_entries(baseline_current, live_overlay_applied, cairo, benchmark_gate):
    return bool(baseline_current and live_overlay_applied and cairo["is_trading_hours"]
                and cairo["time_str"] < "14:25" and benchmark_gate.get("available")
                # market_strategy defines panic separately (one-day or broad five-day selloff).
                # Ordinary verified bear/stressed retains the existing stricter RSI path.
                and benchmark_gate.get("regime") != "panic")


# Separate bounded snapshot: daily indicators intentionally contain only the
# latest row. Never use mutable intraday indicators as the previous close.
EGX_SCANNER_BASELINE_KEY = "scanner_egx_completed_baseline_v1"
EGX_SCANNER_BASELINE_MIN_COVERAGE = 0.75
EGX_SCANNER_BASELINE_MIN_SYMBOLS = 80
_SCANNER_BASELINE_FIELDS = ("symbol", "exchange", "date", "close", "volume",
                           "change_pct", "vol_sma20", "r_vol", "rsi_14",
                           "bb_upper", "ema_20", "ema_50")


def _previous_egx_session(day):
    from api.egx_trading_calendar import is_egx_session
    expected = day - timedelta(days=1)
    while not is_egx_session(expected):
        expected -= timedelta(days=1)
    return expected.isoformat()


def _scanner_baseline_cache(session):
    rows = supabase_get(
        f"market_cache?cache_key=eq.{EGX_SCANNER_BASELINE_KEY}&country=eq.Egypt&select=payload&limit=1"
    )
    payload = rows[0].get("payload") if isinstance(rows, list) and rows else None
    if not isinstance(payload, dict) or payload.get("session") != session:
        return None
    return payload if _scanner_baseline_complete(payload) else None


def _scanner_baseline_complete(payload):
    if not isinstance(payload, dict) or payload.get("version") != 1:
        return False
    rows = payload.get("indicators")
    prices = payload.get("prices")
    expected = payload.get("expected_symbols")
    if not isinstance(rows, list) or not isinstance(prices, list) or not isinstance(expected, int):
        return False
    if not EGX_SCANNER_BASELINE_MIN_SYMBOLS <= expected <= 500:
        return False
    session = payload.get("session")
    if not isinstance(session, str):
        return False
    by_price = {r.get("symbol"): r for r in prices if isinstance(r, dict)}
    seen = set()
    for r in rows:
        if not isinstance(r, dict):
            return False
        symbol = r.get("symbol")
        if not symbol or symbol in seen or not _baseline_indicator_matches(r, by_price.get(symbol), session):
            return False
        seen.add(symbol)
    return (len(rows) == len(prices) == len(by_price)
            and len(seen) >= max(EGX_SCANNER_BASELINE_MIN_SYMBOLS,
                                math.ceil(expected * EGX_SCANNER_BASELINE_MIN_COVERAGE)))


def _baseline_indicator_matches(row, quote, session):
    if not quote or row.get("exchange") != "EGX" or quote.get("exchange") != "EGX":
        return False
    if row.get("date") != session or quote.get("date") != session or row.get("symbol") != quote.get("symbol"):
        return False
    close, volume = _safe_finite_float(row.get("close")), _safe_finite_float(row.get("volume"))
    pclose, pvol = _safe_finite_float(quote.get("close")), _safe_finite_float(quote.get("volume"))
    if not all(v is not None and v > 0 for v in (close, volume, pclose, pvol)):
        return False
    if not math.isclose(close, pclose, rel_tol=0, abs_tol=0.00005) or volume != pvol:
        return False
    opening, high, low = (_safe_finite_float(quote.get(k)) for k in ("open","high","low"))
    if not all(v is not None and v > 0 for v in (opening,high,low)):
        return False
    if high < max(opening,pclose) or low > min(opening,pclose):
        return False
    if any((_safe_finite_float(row.get(k)) or 0) <= 0 for k in ("vol_sma20", "ema_20", "ema_50", "bb_upper")):
        return False
    rsi = _safe_finite_float(row.get("rsi_14"))
    return rsi is not None and 0 <= rsi <= 100


def load_egx_scanner_baseline(session, *, price_history=None, calculate=None):
    """Load the exact prior completed session once; warm/recover from daily bulk history.

    The scanner never downloads full history per polling cycle. A daily worker
    can recover missing rows using its already-loaded history, cut off at the
    previous close. Only close-job-verified price row versions qualify.
    """
    cached = _scanner_baseline_cache(session)
    if cached is not None:
        return cached
    from api.recommendation_freshness import close_quote_health, evidence_from_steps
    # Read the close job ledger, not raw logs. Its expected universe prevents
    # twelve surviving rows declaring themselves 100% complete.
    start = datetime.combine(datetime.fromisoformat(session).date(), datetime.min.time(), CAIRO_TZ)
    end = start + timedelta(days=1)
    params = urlencode({"job_type":"eq.daily_bot", "status":"eq.completed",
                        "started_at":"gte."+start.astimezone(timezone.utc).isoformat(),
                        "and":"(started_at.lt."+end.astimezone(timezone.utc).isoformat()+")",
                        "select":"steps,total_symbols", "order":"started_at.desc", "limit":"1"})
    jobs = supabase_get("daily_job_runs?"+params)
    empty = {"version":1, "session":session, "indicators":[], "prices":[],
             "expected_symbols":0, "reason":"verified_close_job_missing"}
    if not isinstance(jobs, list) or not jobs:
        return empty
    try:
        job = jobs[0]
        steps = job.get("steps")
        steps = json.loads(steps) if isinstance(steps,str) else steps
        if not isinstance(steps,list):
            return empty
        evidence = evidence_from_steps(steps)
        expected = int(job.get("total_symbols") or 0)
    except (ValueError, TypeError, AttributeError):
        return empty
    if not EGX_SCANNER_BASELINE_MIN_SYMBOLS <= expected <= 500:
        return {**empty,"reason":"expected_universe_missing"}
    price_rows = supabase_get(
        f"stock_prices?exchange=eq.EGX&date=eq.{session}"
        "&select=symbol,exchange,date,open,high,low,close,volume,updated_at&limit=500"
    )
    if not isinstance(price_rows,list):
        return {**empty, "expected_symbols":expected, "reason":"baseline_price_read_failed"}
    # Exact saved version, not merely a matching date or a morning quote.
    verified = {r["symbol"]:r for r in price_rows if r.get("symbol")
                and close_quote_health(r, r["symbol"], session, evidence, require_trading=True) == "verified"}
    expected = max(expected, len(verified))
    ind_rows = supabase_get(
        f"stock_technical_indicators?exchange=eq.EGX&date=eq.{session}&select="
        + ",".join(_SCANNER_BASELINE_FIELDS) + "&limit=500"
    ) or []
    selected = {r["symbol"]:{k:r.get(k) for k in _SCANNER_BASELINE_FIELDS}
                for r in ind_rows if r.get("symbol")
                and _baseline_indicator_matches(r,verified.get(r["symbol"]),session)}
    # Recovery from historical bars only in the daily worker (already loaded).
    # Keep the exact production indicator maths; do not fill missing values.
    if price_history is not None and calculate is not None:
        for symbol, quote in verified.items():
            if symbol in selected:
                continue
            try:
                hist = price_history.get(symbol)
                if hist is None or hist.empty:
                    continue
                hist = hist.loc[hist.index <= session].sort_index()
                if hist.empty or hist.index[-1].strftime("%Y-%m-%d") != session:
                    continue
                records = calculate(symbol,"EGX",hist)
                row = records[-1] if records else None
                if row and _baseline_indicator_matches(row,quote,session):
                    selected[symbol] = {k:row.get(k) for k in _SCANNER_BASELINE_FIELDS}
            except Exception as exc:
                logger.warning("[SCANNER_PY] Prior baseline recovery for %s failed: %s", symbol, type(exc).__name__)
    result = {"version":1, "session":session, "expected_symbols":expected,
              "indicators":list(selected.values()),
              "prices":[verified[sym] for sym in selected],
              "reason":"baseline_coverage_insufficient"}
    if _scanner_baseline_complete(result):
        result["reason"] = "verified_prior_close"
        # Re-read before replacing the one bounded cache row; no historical
        # accumulation and no incomplete snapshot can clobber a valid one.
        concurrent = _scanner_baseline_cache(session)
        if concurrent is not None:
            return concurrent
        stored = supabase_upsert("market_cache", {"cache_key":EGX_SCANNER_BASELINE_KEY,
                 "country":"Egypt", "payload":result,
                 "computed_at":datetime.now(timezone.utc).isoformat()}, "cache_key,country")
        if not stored:
            logger.warning("[SCANNER_PY] Could not persist valid prior close baseline")
    return result


def _load_egx_cross_system_open_symbols(now=None) -> Optional[Set[str]]:
    """Known complete cross-system exposure; None means unknown, not empty.

    Short uses internal carried exposure from the same existing snapshot
    loader, not the display view that hides yesterday's active inventory.
    A bounded medium result hitting the read limit may be truncated.
    """
    blocked: Set[str] = set()
    try:
        rows = supabase_get(
            "scan_results?exchange=eq.EGX&is_public=eq.true&status=eq.open&select=symbol&limit=50"
        )
        if not isinstance(rows,list) or len(rows)>=50:
            return None
        for row in rows:
            if not isinstance(row,dict):
                return None
            sym = _norm_scanner_symbol(row.get("symbol"))
            if not sym:
                return None
            blocked.add(sym)
        from api.short_swings_engine import get_internal_carried_short_exposure
        short = get_internal_carried_short_exposure(now=now)
        if not isinstance(short,set) or any(not isinstance(sym,str) or not sym for sym in short):
            return None
        blocked.update(_norm_scanner_symbol(sym) for sym in short)
    except Exception as exc:
        logger.warning("[SCANNER_PY] cross-system exposure unavailable: %s", type(exc).__name__)
        return None
    return blocked


def _safe_finite_float(val: Any, default: Optional[float] = None) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return default
    try:
        num = float(val)
    except (TypeError, ValueError, OverflowError):
        return default
    return num if math.isfinite(num) else default


def _build_cairo_datetime(cairo: Dict[str, Any]) -> datetime:
    """Build a Cairo-timezone-aware datetime from get_cairo_now() fields."""
    date_str = str(cairo.get("date_str") or "")
    hour = int(cairo.get("hour") or 0)
    minute = int(cairo.get("minute") or 0)
    second = int(cairo.get("second") or 0)
    try:
        base_dt = datetime.strptime(date_str[:10], "%Y-%m-%d")
        return datetime(base_dt.year, base_dt.month, base_dt.day, hour, minute, second, tzinfo=CAIRO_TZ)
    except Exception:
        return datetime.now(CAIRO_TZ)


def _tv_delay_seconds_from_update_mode(update_mode: Any) -> int:
    """Derive the documented delay from TradingView's `update_mode` field."""
    match = re.search(r"_(\d+)\s*$", str(update_mode or "").strip())
    if match:
        try:
            value = int(match.group(1))
            if 0 < value <= 3600:
                return value
        except ValueError:
            pass
    return TV_DATA_DELAY_SECONDS


def _tv_price_as_of(lp_time: Any, now_dt: datetime, delay_seconds: int) -> Optional[datetime]:
    """Last provider price update, or None. Delay is not an actual timestamp."""
    epoch = _safe_finite_float(lp_time)
    if epoch and epoch > 0:
        if epoch > 1e11:  # milliseconds
            epoch = epoch / 1000.0
        try:
            candidate = datetime.fromtimestamp(epoch, tz=timezone.utc)
            # Reject impossible clock skew; a feed can lag but cannot be in the future.
            if candidate <= now_dt + timedelta(minutes=2):
                return candidate
        except (OverflowError, OSError, ValueError):
            pass
    return None


def _parse_observation_time(value: Any) -> Optional[datetime]:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.astimezone(timezone.utc) if parsed.tzinfo else None
    except (TypeError, ValueError, OverflowError):
        return None


def _egx_observation_rejection(row: Dict[str, Any], now_dt: datetime) -> Optional[str]:
    """Classify rejection without ever inventing a provider timestamp."""
    if row.get("price_as_of_verified") is not True:
        return "missing_provider_timestamp"
    if row.get("ohlc_verified") is not True:
        return "invalid_ohlc"
    observed = _parse_observation_time(row.get("price_as_of"))
    if observed is None or now_dt.tzinfo is None:
        return "invalid_timestamp"
    local = observed.astimezone(CAIRO_TZ)
    now_local = now_dt.astimezone(CAIRO_TZ)
    mins = local.hour * 60 + local.minute
    if local.date() != now_local.date():
        return "wrong_session_date"
    if not EGX_SESSION_OPEN_MIN <= mins <= EGX_SESSION_CLOSE_MIN:
        return "outside_session"
    from api.egx_trading_calendar import is_egx_session
    if not is_egx_session(local):
        return "non_trading_date"
    age = (now_dt.astimezone(timezone.utc) - observed).total_seconds()
    # The provider parser only admits a positive delay up to 3600 seconds.
    # Never let malformed caller metadata enlarge the freshness window.
    delay = _safe_finite_float(row.get("data_delay_seconds", TV_DATA_DELAY_SECONDS))
    if delay is None or not 0 < delay <= 3600 or delay != int(delay):
        return "invalid_provider_delay"
    if age < 0:
        return "future_timestamp"
    if age > delay + MAX_OBSERVATION_EXTRA_LAG_SECONDS:
        return "stale_timestamp"
    close, opening, high, low = (_safe_finite_float(row.get(k)) for k in ("close","open","high","low"))
    if not all(v is not None and v > 0 for v in (close, opening, high, low)):
        return "invalid_ohlc"
    if high < max(opening, close) or low > min(opening, close) or high < low:
        return "invalid_ohlc"
    volume = _safe_finite_float(row.get("volume"))
    if volume is None or volume <= 0:
        return "no_trading_volume"
    return None


def _valid_egx_observation(row: Dict[str, Any], now_dt: datetime) -> Optional[datetime]:
    return None if _egx_observation_rejection(row, now_dt) else _parse_observation_time(row["price_as_of"])


_TV_EGX_QUOTE_FIELDS = ("pro_name","short_name","exchange","update_mode","lp",
                        "lp_time","open_price","high_price","low_price","volume","chp")


def _fetch_egx_timestamped_quotes(symbols, now_utc, diagnostics, *, allow_egx_benchmark_indices=False):
    """One bounded, unauthenticated TradingView quote snapshot request.

    Quote-cache provides the actual last-price timestamp along with
    same-response daily OHLCV. Never stamp a different observation.
    """
    requested = list(dict.fromkeys("EGX:"+sym for sym in symbols if re.fullmatch(r"[A-Z0-9_-]{1,24}",sym)))[:350]
    if not requested:
        return {}
    url = "https://quotes.tradingview.com/quote_cache_http/snapshot?" + urlencode({"fields":",".join(_TV_EGX_QUOTE_FIELDS)})
    diagnostics["quote_requested"] = len(requested)
    diagnostics["quote_batches_ok"] = 0
    quotes = []
    # A 231-symbol request was rejected; a 50-symbol batch succeeded.
    # No retries; bounded to seven calls per existing scanner cycle.
    for offset in range(0,len(requested),50):
        batch = requested[offset:offset+50]
        req = urllib.request.Request(url, data=json.dumps(batch).encode(), method="POST",
            headers={"Content-Type":"application/json","Origin":"https://www.tradingview.com",
                     "User-Agent":"Mozilla/5.0"})
        try:
            with urllib.request.urlopen(req, timeout=8) as response:
                raw = response.read(500_001)
            if len(raw) > 500_000:
                diagnostics["quote_error"] = "response_too_large"
                break
            response_quotes = json.loads(raw)
            if not isinstance(response_quotes,list):
                diagnostics["quote_error"] = "invalid_response"
                break
            # Reject a response for a different request batch.
            quotes.extend(q for q in response_quotes if isinstance(q,dict) and q.get("symbol") in batch)
            diagnostics["quote_batches_ok"] += 1
        except urllib.error.HTTPError as exc:
            diagnostics["quote_error"] = f"HTTP_{exc.code}"
            break
        except Exception as exc:
            diagnostics["quote_error"] = type(exc).__name__
            break
    out = {}
    duplicates = set()
    for quote in quotes:
        if not isinstance(quote,dict) or quote.get("s") != "ok":
            continue
        identity = quote.get("symbol")
        data = quote.get("data")
        if identity not in requested or not isinstance(data,dict) or data.get("pro_name") != identity or data.get("exchange") != "EGX":
            continue
        symbol = identity.split(":",1)[1]
        if symbol in out:
            duplicates.add(symbol)
            continue
        is_index = allow_egx_benchmark_indices is True and symbol in {"EGX30","EGX100EWI"}
        mode = str(data.get("update_mode") or "")
        if mode != "delayed_streaming_900":
            continue
        delay = _tv_delay_seconds_from_update_mode(mode)
        observed = _tv_price_as_of(data.get("lp_time"), now_utc, delay)
        close, opening, high, low, volume, change = (
            _safe_finite_float(data.get(key,0) if is_index and key=="volume" else data.get(key)) for key in
            ("lp","open_price","high_price","low_price","volume","chp"))
        if not observed or any(v is None for v in (close,opening,high,low,volume,change)):
            continue
        valid_ohlc = bool(close>0 and opening>0 and low>0 and high>=max(opening,close)
                          and low<=min(opening,close) and (volume>=0 if is_index else volume>0))
        if not valid_ohlc:
            continue
        out[symbol] = {"close":close,"open":opening,"high":high,"low":low,"volume":volume,
                       "change_pct":change,"price_as_of":observed.isoformat(),"price_as_of_verified":True,
                       "ohlc_verified":True,"data_delay_seconds":delay,"update_mode":mode,
                       "observation_provider":"tradingview_quote_cache","live_features_verified":False}
        if is_index:
            out[symbol]["instrument"]="index"
    for symbol in duplicates:
        out.pop(symbol,None)
    diagnostics["quote_timestamped"] = len(out)
    return out


def _scanner_live_features_complete(row):
    rsi = _safe_finite_float(row.get("rsi_14"))
    ema10 = _safe_finite_float(row.get("ema_10"))
    return bool(rsi is not None and 0 < rsi < 100 and ema10 is not None and ema10 > 0)


_FEATURE_MATCH_FIELDS = ("close", "open", "high", "low", "volume")
_FEATURE_MATCH_TOL = 0.000001
# Quote chp has two decimal places; screener gives full precision.
_FEATURE_MATCH_CHANGE_TOL = 0.005001


def _quote_feature_match(before, after, q):
    """Decide whether screener features may attach to a quote observation.

    The screener snapshot and the quote_cache snapshot are fetched
    sequentially, so cumulative volume (and close/high/low) legitimately move
    between the two requests. Requiring literal OHLCV equality with a single
    screener snapshot made entry eligibility a fetch-timing race. Instead the
    caller fetches a screener snapshot before AND after the quotes, and the
    quote matches when every field lies inside the bracket spanned by the two
    snapshots (volume/high non-decreasing, low non-increasing, open fixed).
    With only one snapshot the bracket degenerates to the previous exact
    match. If the two snapshots violate session monotonicity (a data
    correction/reset), only an exact match with either snapshot counts.

    Returns (matched, exact, source_row, failing_fields). ``exact`` means the
    quote equals the feature-source row literally; bracket-only matches keep
    the quote's own change_pct instead of the screener's.
    """
    rows = [row for row in (before, after) if row]
    if not rows:
        return False, False, None, ["missing_screener_row"]

    def bounds_row(row):
        return bool(row.get("ohlc_verified")
                    and row.get("data_delay_seconds") == q.get("data_delay_seconds")
                    and all(_safe_finite_float(row.get(k)) is not None
                            for k in _FEATURE_MATCH_FIELDS))

    bounds = [row for row in rows if bounds_row(row)]
    candidates = [row for row in bounds if _scanner_live_features_complete(row)]
    if not candidates:
        failing = []
        if not any(row.get("ohlc_verified") for row in rows):
            failing.append("ohlc_unverified")
        if not any(_scanner_live_features_complete(row) for row in rows):
            failing.append("features_incomplete")
        if not any(row.get("data_delay_seconds") == q.get("data_delay_seconds") for row in rows):
            failing.append("delay_mismatch")
        if not failing:
            failing.append("ohlc_unverified")
        return False, False, None, failing
    def exact_vs(row):
        return bool(all(math.isclose(float(row[k]), float(q[k]), rel_tol=0,
                                     abs_tol=_FEATURE_MATCH_TOL)
                        for k in _FEATURE_MATCH_FIELDS)
                    and _safe_finite_float(row.get("change_pct")) is not None
                    and math.isclose(float(row["change_pct"]), float(q["change_pct"]),
                                     rel_tol=0, abs_tol=_FEATURE_MATCH_CHANGE_TOL))

    # Carry features only from the row that actually matched. In particular,
    # when the session rolls over, a quote matching the later Screener row
    # must never inherit RSI/EMA from the previous bar merely because it was
    # fetched first.
    exact_source = next((row for row in candidates if exact_vs(row)), None)
    if exact_source is not None:
        return True, True, exact_source, []
    if len(bounds) == 2:
        first, second = bounds
        monotonic = bool(
            float(second["volume"]) >= float(first["volume"]) - _FEATURE_MATCH_TOL
            and float(second["high"]) >= float(first["high"]) - _FEATURE_MATCH_TOL
            and float(second["low"]) <= float(first["low"]) + _FEATURE_MATCH_TOL
            and math.isclose(float(second["open"]), float(first["open"]),
                             rel_tol=0, abs_tol=_FEATURE_MATCH_TOL))
        if not monotonic:
            failing = [k for k in _FEATURE_MATCH_FIELDS
                       if not any(math.isclose(float(row[k]), float(q[k]), rel_tol=0,
                                               abs_tol=_FEATURE_MATCH_TOL)
                                  for row in bounds)]
            changes = [_safe_finite_float(row.get("change_pct")) for row in bounds]
            if not any(c is not None and math.isclose(c, float(q["change_pct"]), rel_tol=0,
                                                      abs_tol=_FEATURE_MATCH_CHANGE_TOL)
                       for c in changes):
                failing.append("change_pct")
            return False, False, None, failing or ["incoherent_screener_bracket"]

    failing = []
    for k in ("close", "high", "low", "volume"):
        values = [float(row[k]) for row in bounds]
        if not min(values) - _FEATURE_MATCH_TOL <= float(q[k]) <= max(values) + _FEATURE_MATCH_TOL:
            failing.append(k)
    # The session open does not drift; it must equal a snapshot's open.
    if not any(math.isclose(float(row["open"]), float(q["open"]), rel_tol=0,
                            abs_tol=_FEATURE_MATCH_TOL) for row in bounds):
        failing.append("open")
    changes = [c for c in (_safe_finite_float(row.get("change_pct")) for row in bounds)
               if c is not None]
    if not changes or not (min(changes) - _FEATURE_MATCH_CHANGE_TOL
                           <= float(q["change_pct"])
                           <= max(changes) + _FEATURE_MATCH_CHANGE_TOL):
        failing.append("change_pct")
    if failing:
        return False, False, None, failing
    # For an inexact bracket, only the pre-quote features are causal; the
    # later row supplies bounds but cannot supply a future feature.
    if before is None or not any(row is before for row in candidates):
        return False, False, None, ["pre_quote_features_unverified"]
    return True, False, before, []


def _combine_egx_quote_and_features(screener, quotes, now_utc, screener_after=None,
                                    diagnostics=None):
    """Use quote OHLCV, retaining screener features only on a bracketed match.

    ``screener`` is the snapshot fetched before the quotes and
    ``screener_after`` the one fetched after them; see ``_quote_feature_match``.
    Mismatches remain usable for price-based risk management but cannot open
    new positions or supply an unverified EMA10 exit. When ``diagnostics`` is
    given, per-field mismatch counts land in ``mismatch_by_field`` (a symbol
    can count under several fields) alongside exact/bracket match counts.
    """
    out = dict(screener)
    after_map = screener_after or {}
    mismatch_by_field: Dict[str, int] = {}
    attempted = matched_exact = matched_bracket = 0
    for sym, q in quotes.items():
        if _egx_observation_rejection(q, now_utc):
            continue
        source = screener.get(sym) or {}
        existing = _valid_egx_observation(source, now_utc)
        if existing is not None:
            continue
        attempted += 1
        matched, exact, feature_row, failing = _quote_feature_match(
            screener.get(sym), after_map.get(sym), q)
        if matched:
            if exact:
                matched_exact += 1
            else:
                matched_bracket += 1
            out[sym] = {**feature_row, **q,
                        # Exact match: screener change_pct is full precision.
                        # Bracket-only: the quote's own change is the honest one.
                        "change_pct": feature_row["change_pct"] if exact else q["change_pct"],
                        "live_features_verified": True,
                        "feature_match_mode": "exact" if exact else "bracket"}
        else:
            for field in failing:
                mismatch_by_field[field] = mismatch_by_field.get(field, 0) + 1
            out[sym] = q
    if diagnostics is not None:
        diagnostics["mismatch_by_field"] = mismatch_by_field
        diagnostics["feature_match_attempted"] = attempted
        diagnostics["feature_matched_exact"] = matched_exact
        diagnostics["feature_matched_bracket"] = matched_bracket
    return out


def _fetch_egx_bracketed_snapshot(before, targets, diagnostics, *, fetch_quotes,
                                  fetch_after, now_fn, entry_symbols=(),
                                  required_entry_overlay=0, fetch_recovery_quotes=None,
                                  fetch_recovery_after=None):
    """Bracket the quote fetch between two screener snapshots.

    ``fetch_quotes(symbols)`` and ``fetch_after()`` are injected so the fetch
    order (screener -> quotes -> screener) is testable offline. A symbol whose
    pre-quote row was unusable but whose post-quote row carries its own valid
    provider timestamp is recovered from that row directly.
    """
    now_utc = now_fn()
    missing = [sym for sym in targets
               if _egx_observation_rejection(before.get(sym) or {}, now_utc)]
    if not missing:
        return before
    quotes = fetch_quotes(missing) or {}
    after = fetch_after()
    now_utc = now_fn()
    out = dict(before)
    if after:
        diagnostics["screener_after_rows"] = len(after)
        diagnostics["screener_after_timestamped"] = sum(
            bool(r.get("price_as_of_verified")) for r in after.values())
        recovered = 0
        for sym, row in after.items():
            if (_egx_observation_rejection(out.get(sym) or {}, now_utc)
                    and not _egx_observation_rejection(row, now_utc)):
                out[sym] = row
                recovered += 1
        diagnostics["screener_after_recovered"] = recovered
    else:
        diagnostics.setdefault("screener_after_rows", 0)
    combined = _combine_egx_quote_and_features(out, quotes, now_utc,
                                               screener_after=after,
                                               diagnostics=diagnostics)
    if fetch_recovery_quotes is not None and fetch_recovery_after is not None:
        combined = _recover_egx_entry_overlay(
            combined, after, entry_symbols, required_entry_overlay, diagnostics,
            fetch_quotes=fetch_recovery_quotes, fetch_after=fetch_recovery_after,
            now_fn=now_fn)
    return combined


def _recover_egx_entry_overlay(snapshot, before, entry_symbols, required, diagnostics,
                               *, fetch_quotes, fetch_after, now_fn):
    """One short re-bracket when verified prices are plentiful but features lag.

    Reuse the first pass's post-quote Screener map and fetch new timestamped
    quotes before the final Screener map. An old or mismatched quote cannot
    become an entry, and this path does not alter the quorum or make it a
    guarantee: both upstream views may still disagree.
    """
    if not required or not before:
        return snapshot
    now_utc = now_fn()
    local = now_utc.astimezone(CAIRO_TZ)
    minute = local.hour * 60 + local.minute
    first_delayed = EGX_SESSION_OPEN_MIN + TV_DATA_DELAY_SECONDS // 60
    # No recovery on the post-close/exit-only drain, before delayed session
    # evidence can exist, or in the final minute before close.
    if not first_delayed <= minute < EGX_SESSION_CLOSE_MIN - 1:
        return snapshot
    if diagnostics.get("quote_error") or diagnostics.get("screener_after_error"):
        return snapshot

    eligible = sorted(set(entry_symbols))
    fresh = [sym for sym in eligible
             if not _egx_observation_rejection(snapshot.get(sym) or {}, now_utc)]
    verified = sum(snapshot[sym].get("live_features_verified") is True for sym in fresh)
    diagnostics["entry_overlay_initial"] = verified
    if verified >= required or len(fresh) < required:
        return snapshot

    targets = [sym for sym in fresh if sym in before
               and snapshot[sym].get("live_features_verified") is not True]
    deficit = required - verified
    # Favor rows where the session-open prices already agree. At the session
    # rollover the market-wide Screener can still be on yesterday's bar, so
    # do not exclude rows with different opens: the final map may catch up.
    def priority(sym):
        opening = _safe_finite_float(before[sym].get("open"))
        return (opening is None or not math.isclose(opening, snapshot[sym]["open"],
                                                     rel_tol=0, abs_tol=_FEATURE_MATCH_TOL), sym)

    # At most three extra 50-symbol quote batches just after open and two
    # once the session has settled; later small deficits use one batch.
    cap = 150 if minute <= first_delayed + 10 else 100
    targets = sorted(targets, key=priority)[:min(cap, max(50, deficit * 2))]
    if len(targets) < deficit:
        return snapshot

    attempt: Dict[str, Any] = {"requested": len(targets), "recovered": 0}
    diagnostics["entry_overlay_recovery"] = attempt
    quotes = fetch_quotes(targets, attempt) or {}
    if not quotes or attempt.get("quote_error"):
        return snapshot
    after = fetch_after(attempt)
    if not after:
        return snapshot

    quotes = {sym: quotes[sym] for sym in targets if sym in quotes}
    now_utc = now_fn()
    # Only merge the requested symbols, preserve the original observations for
    # all other symbols, and never downgrade trusted EMA/RSI to quote-only.
    retried = _combine_egx_quote_and_features(
        {sym: before[sym] for sym in quotes}, quotes, now_utc,
        screener_after=after, diagnostics=attempt)
    recovered = dict(snapshot)
    for sym, quote in quotes.items():
        old = _valid_egx_observation(snapshot[sym], now_utc)
        new = _valid_egx_observation(quote, now_utc)
        row = retried.get(sym) or {}
        if (row.get("live_features_verified") is True and new is not None
                and row.get("price_as_of") == quote.get("price_as_of")
                and (old is None or new >= old)):
            recovered[sym] = row
            attempt["recovered"] += 1
    return recovered


def _egx_delay_window_diagnostics(now_utc, validated_count, diagnostics):
    """Label a zero-overlay scan that the 900s provider delay fully explains.

    The first in-session delayed observation cannot exist before
    session_open + TV_DATA_DELAY_SECONDS (10:15 Cairo), and the freshness gate
    already tolerates MAX_OBSERVATION_EXTRA_LAG_SECONDS beyond the delay.
    Inside that window a zero validated count means "delayed feed has not
    reached the session yet", not a scanner failure. This only labels the
    scan; it never opens entries on unverified data and does not touch the
    lp_time freshness gate.
    """
    diagnostics["validated_rows"] = int(validated_count)
    diagnostics.setdefault("mismatch_by_field", {})
    local = now_utc.astimezone(CAIRO_TZ)
    minutes = local.hour * 60 + local.minute
    window_end_min = EGX_SESSION_OPEN_MIN + (
        TV_DATA_DELAY_SECONDS + MAX_OBSERVATION_EXTRA_LAG_SECONDS) // 60
    pending = bool(validated_count == 0
                   and EGX_SESSION_OPEN_MIN <= minutes <= window_end_min)
    diagnostics["delay_window_pending"] = pending
    if pending:
        open_dt = local.replace(hour=EGX_SESSION_OPEN_MIN // 60,
                                minute=EGX_SESSION_OPEN_MIN % 60,
                                second=0, microsecond=0)
        diagnostics["delay_window_expected_from"] = (
            open_dt + timedelta(seconds=TV_DATA_DELAY_SECONDS)).isoformat()


def _fetch_tv_screener_snapshot(market, limit, diagnostics, *, error_key="screener_error",
                                metadata_error_key="screener_metadata_error"):
    """One TradingView screener snapshot; (rows, info), rows None on failure.

    ``info["failure"]`` is None, "unavailable", "empty" or "parse" so callers
    can preserve their existing fallback behaviour per failure kind.
    """
    base_columns = (
        "name",
        "close",
        "open",
        "high",
        "low",
        "change",
        "volume",
        "RSI",
        "EMA10",
        "EMA20",
        "EMA50",
        "BB.upper",
        "relative_volume_10d_calc",
    )
    delay_meta_columns = ("update_mode", "lp_time")
    info: Dict[str, Any] = {"failure": None, "update_mode": None,
                            "data_delay_seconds": TV_DATA_DELAY_SECONDS,
                            "price_as_of": None, "delay_verified": False}
    try:
        from tradingview_screener import Query
    except Exception as exc:
        diagnostics[error_key] = "library_unavailable"
        logger.warning(f"[SCANNER_PY] tradingview_screener unavailable: {exc}")
        info["failure"] = "unavailable"
        return None, info

    df = None
    used_meta_columns = False
    for columns in (base_columns + delay_meta_columns, base_columns):
        # A transient provider denial/rate-limit/server error must not zero a
        # whole scan (2026-12-31 14:38: one HTTP_403 -> overlay 0). Retry the
        # identical same-session request a bounded number of times; entries
        # stay fail-closed if every attempt fails.
        for attempt in range(3):
            try:
                q = Query().set_markets(market).select(*columns).limit(max(50, int(limit)))
                _, df = q.get_scanner_data()
                used_meta_columns = columns is not base_columns
                if attempt:
                    diagnostics[f"{error_key}_attempts"] = attempt + 1
                    diagnostics.pop(error_key, None)
                    diagnostics.pop(metadata_error_key, None)
                break
            except Exception as exc:
                response = getattr(exc, "response", None)
                status = getattr(response, "status_code", None)
                error = f"HTTP_{status}" if isinstance(status, int) else type(exc).__name__
                diagnostics[metadata_error_key if columns is not base_columns else error_key] = error
                if isinstance(status, int) and (status in (401, 403, 429) or status >= 500):
                    diagnostics[error_key] = error
                diagnostics[f"{error_key}_attempts"] = attempt + 1
                logger.warning(f"[SCANNER_PY] Live batch market snapshot ({market}) columns {len(columns)} attempt {attempt + 1}/3 skipped: {exc}")
                df = None
                transient = isinstance(status, int) and (status in (403, 429) or status >= 500)
                if transient and attempt < 2:
                    retry_after = None
                    headers = getattr(response, "headers", None) or {}
                    try:
                        retry_after = float(headers.get("Retry-After") or headers.get("retry-after"))
                    except (TypeError, ValueError):
                        retry_after = None
                    delay = min(retry_after, 8.0) if retry_after and retry_after > 0 else 0.8 * (2 ** attempt)
                    time.sleep(delay + random.uniform(0, 0.4))
                    continue
                break
        if df is not None:
            break
        # Missing optional columns can justify the legacy request shape,
        # but access denial/rate limiting is not a schema problem.
        last_error = str(diagnostics.get(error_key) or "")
        if market == "egypt" and (last_error in ("HTTP_401", "HTTP_403", "HTTP_429")
                                  or last_error.startswith("HTTP_5")):
            break
    if df is None or df.empty:
        diagnostics[error_key] = diagnostics.get(error_key) or "empty_response"
        info["failure"] = "empty"
        return None, info

    now_utc = datetime.now(timezone.utc)
    delay_seconds = TV_DATA_DELAY_SECONDS
    update_mode = None
    lp_time = None
    if used_meta_columns and "update_mode" in df.columns:
        modes = [m for m in df["update_mode"].dropna().unique().tolist() if str(m).strip()]
        if modes:
            update_mode = str(modes[0])
            delay_seconds = _tv_delay_seconds_from_update_mode(update_mode)
    if used_meta_columns and "lp_time" in df.columns:
        lp_series = df["lp_time"].dropna()
        if not lp_series.empty:
            lp_time = _safe_finite_float(lp_series.max())

    price_as_of = _tv_price_as_of(lp_time, now_utc, delay_seconds)
    info.update({
        "update_mode": update_mode or f"delayed_streaming_{delay_seconds}",
        "data_delay_seconds": delay_seconds,
        "price_as_of": price_as_of.isoformat() if price_as_of else None,
        "delay_verified": used_meta_columns and update_mode is not None,
    })

    try:
        out: Dict[str, Dict[str, float]] = {}
        for _, row in df.iterrows():
            sym = _norm_scanner_symbol(row.get("name"))
            if not sym:
                continue
            close_px = _safe_finite_float(row.get("close"))
            if close_px is None or close_px <= 0:
                continue
            raw_open = _safe_finite_float(row.get("open"))
            raw_high = _safe_finite_float(row.get("high"))
            raw_low = _safe_finite_float(row.get("low"))
            ohlc_verified = bool(raw_open and raw_high and raw_low and raw_open > 0 and raw_low > 0
                                 and raw_high >= max(raw_open, close_px) and raw_low <= min(raw_open, close_px))
            open_px = raw_open if raw_open is not None else close_px
            high_px = raw_high if raw_high is not None else close_px
            low_px = raw_low if raw_low is not None else close_px
            if open_px is None or open_px <= 0:
                open_px = close_px
            if high_px is None or high_px <= 0:
                high_px = close_px
            if low_px is None or low_px <= 0:
                low_px = close_px
            change_pct = _safe_finite_float(row.get("change"), 0.0) or 0.0
            volume = _safe_finite_float(row.get("volume"), 0.0) or 0.0
            if volume < 0:
                volume = 0.0
            row_delay = _tv_delay_seconds_from_update_mode(row.get("update_mode")) if used_meta_columns else delay_seconds
            row_observation = _tv_price_as_of(row.get("lp_time"), now_utc, row_delay) if used_meta_columns else None
            snap: Dict[str, Any] = {
                "price_as_of": row_observation.isoformat() if row_observation else None,
                "price_as_of_verified": bool(row_observation is not None),
                "observation_provider": "tradingview_screener",
                "live_features_verified": bool(row_observation is not None),
                "ohlc_verified": ohlc_verified,
                "data_delay_seconds": row_delay,
                "close": close_px,
                "open": open_px,
                "high": max(high_px, close_px),
                "low": min(low_px, close_px),
                "change_pct": change_pct,
                "volume": volume,
                "ema_20": _safe_finite_float(row.get("EMA20"), 0.0) or 0.0,
                "ema_50": _safe_finite_float(row.get("EMA50"), 0.0) or 0.0,
                "ema_10": _safe_finite_float(row.get("EMA10"), 0.0) or 0.0,
                "bb_upper": _safe_finite_float(row.get("BB.upper"), 0.0) or 0.0,
                "tv_r_vol_10d": _safe_finite_float(row.get("relative_volume_10d_calc"), 0.0) or 0.0,
            }
            rsi_val = _safe_finite_float(row.get("RSI"))
            if rsi_val is not None and 0.0 < rsi_val < 100.0:
                snap["rsi_14"] = rsi_val
            if market == "egypt":
                snap["live_features_verified"] = bool(row_observation and _scanner_live_features_complete(snap))
            out[sym] = snap
        return out, info
    except Exception as exc:
        logger.warning(f"[SCANNER_PY] Live batch market snapshot ({market}) skipped: {exc}")
        info["failure"] = "parse"
        return None, info


def _fetch_live_tv_market_snapshot(
    market: str,
    limit: int = 350,
    meta: Optional[Dict[str, Any]] = None,
    *, quote_symbols=None, fallback_symbols=None, entry_symbols=(), required_entry_overlay=0,
) -> Dict[str, Dict[str, float]]:
    """Fetch a single batch live snapshot (price, OHLC, volume, RSI, MAs) from TradingView Screener.

    EGX and TADAWUL feeds report delayed streaming (`update_mode=delayed_streaming_900`),
    so callers must disclose `data_delay_seconds` and `price_as_of` on published entries.
    For EGX symbols whose screener row lacks a usable provider timestamp, the
    quote_cache fetch is bracketed between two screener snapshots so feature
    matching tolerates volume/price movement between the sequential requests
    (see ``_quote_feature_match``) instead of demanding literal equality.
    """
    if "pytest" in sys.modules or os.getenv("PYTEST_CURRENT_TEST"):
        return {}
    diagnostics = {}
    if meta is not None:
        meta["diagnostics"] = diagnostics
    priority = sorted({_norm_scanner_symbol(sym) for sym in (fallback_symbols or []) if sym})
    if quote_symbols is not None:
        priority = sorted({_norm_scanner_symbol(sym) for sym in quote_symbols if sym})

    def quote_only_on_failure():
        if market != "egypt" or not priority:
            return {}
        rows = _fetch_egx_timestamped_quotes(priority, datetime.now(timezone.utc), diagnostics)
        fetched = datetime.now(timezone.utc)
        if meta is not None:
            meta["fetched_at"] = fetched.isoformat()
            meta["update_mode"] = "delayed_streaming_900"
            meta["data_delay_seconds"] = TV_DATA_DELAY_SECONDS
        return rows

    out, info = _fetch_tv_screener_snapshot(market, limit, diagnostics)
    if out is None:
        return quote_only_on_failure() if info["failure"] in ("unavailable", "empty") else {}
    if meta is not None:
        meta.update({
            "provider": TV_PROVIDER,
            "update_mode": info["update_mode"],
            "data_delay_seconds": info["data_delay_seconds"],
            "price_as_of": info["price_as_of"],
            "delay_verified": info["delay_verified"],
        })

    if market == "egypt":
        now_utc = datetime.now(timezone.utc)
        diagnostics["screener_rows"] = len(out)
        diagnostics["screener_timestamped"] = sum(bool(r.get("price_as_of_verified")) for r in out.values())
        targets = priority if quote_symbols is not None else list(dict.fromkeys(priority + sorted(out)))

        def fetch_after():
            after, _after_info = _fetch_tv_screener_snapshot(
                market, limit, diagnostics,
                error_key="screener_after_error",
                metadata_error_key="screener_after_metadata_error")
            return after

        def fetch_recovery_after(attempt):
            after, _info = _fetch_tv_screener_snapshot(market, limit, attempt)
            return after

        out = _fetch_egx_bracketed_snapshot(
            out, targets, diagnostics,
            fetch_quotes=lambda missing: _fetch_egx_timestamped_quotes(
                missing, datetime.now(timezone.utc), diagnostics),
            fetch_after=fetch_after,
            now_fn=lambda: datetime.now(timezone.utc),
            entry_symbols=entry_symbols, required_entry_overlay=required_entry_overlay,
            fetch_recovery_quotes=lambda missing, attempt: _fetch_egx_timestamped_quotes(
                missing, datetime.now(timezone.utc), attempt),
            fetch_recovery_after=fetch_recovery_after)
        now_utc = datetime.now(timezone.utc)
        rejections = {}
        for row in out.values():
            reason = _egx_observation_rejection(row, now_utc)
            if reason:
                rejections[reason] = rejections.get(reason, 0) + 1
        diagnostics["rejections"] = rejections
        diagnostics["feature_matched"] = sum(bool(r.get("live_features_verified"))
                                              for r in out.values() if r.get("price_as_of_verified"))
        _egx_delay_window_diagnostics(now_utc, len(out) - sum(rejections.values()), diagnostics)
        if meta is not None:
            meta["fetched_at"] = now_utc.isoformat()
    return out


def _fetch_live_egx_market_snapshot(
    limit: int = 350,
    meta: Optional[Dict[str, Any]] = None,
    *, fallback_symbols=None, entry_symbols=(), required_entry_overlay=0,
) -> Dict[str, Dict[str, float]]:
    """Fetch a single batch live EGX snapshot (price, OHLC, volume, RSI, MAs) from TradingView Screener.

    The EGX feed is delayed (`update_mode=delayed_streaming_900`), so the snapshot
    also reports how old the price really is. Callers must disclose that delay.
    """
    return _fetch_live_tv_market_snapshot(
        "egypt", limit=limit, meta=meta, fallback_symbols=fallback_symbols,
        entry_symbols=entry_symbols, required_entry_overlay=required_entry_overlay)


def _merge_live_tv_snapshot_into_latest(
    latest_by_symbol: Dict[str, Dict[str, Any]],
    live_snapshot: Dict[str, Dict[str, float]],
    *,
    exchange: str = "EGX",
    now_dt: Optional[datetime] = None,
    today_str: Optional[str] = None,
    is_trading_hours: bool = False,
    data_delay_seconds: int = TV_DATA_DELAY_SECONDS,
    price_as_of: Optional[str] = None,
    require_observation: bool = False,
) -> Tuple[Dict[str, Dict[str, Any]], int]:
    """Overlay provider observations; strict EGX validates row timestamps and OHLC."""
    tz = ZoneInfo("Asia/Riyadh") if _is_saudi_exchange(exchange) else CAIRO_TZ
    eff_now = now_dt or datetime.now(tz)
    eff_today = today_str or eff_now.strftime("%Y-%m-%d")
    merged: Dict[str, Dict[str, Any]] = {}
    matched_count = 0

    for sym, base_row in (latest_by_symbol or {}).items():
        row = dict(base_row)
        snap = (live_snapshot or {}).get(sym)
        if not snap or float(snap.get("close") or 0.0) <= 0:
            row["is_live_overlay"] = False
            merged[sym] = row
            continue

        observation = _valid_egx_observation(snap, eff_now) if require_observation else None
        if require_observation and (observation is None or snap.get("ohlc_verified") is False):
            row["is_live_overlay"] = False
            merged[sym] = row
            continue
        matched_count += 1
        live_close = float(snap["close"])
        live_open = float(snap.get("open") or live_close)
        live_high = float(snap.get("high") or live_close)
        live_low = float(snap.get("low") or live_close)
        live_change = float(snap.get("change_pct") or 0.0)
        live_vol = float(snap.get("volume") or 0.0)

        row["close"] = live_close
        row["open"] = live_open if live_open > 0 else live_close
        row["high"] = max(live_high, live_close)
        row["low"] = min(live_low, live_close) if live_low > 0 else live_close
        row["change_pct"] = live_change
        row["volume"] = live_vol

        live_rsi = _safe_finite_float(snap.get("rsi_14"))
        if live_rsi is not None and 0.0 < live_rsi < 100.0:
            row["rsi_14"] = live_rsi

        if float(row.get("ema_20") or 0.0) <= 0 and float(snap.get("ema_20") or 0.0) > 0:
            row["ema_20"] = float(snap["ema_20"])
        if float(row.get("ema_50") or 0.0) <= 0 and float(snap.get("ema_50") or 0.0) > 0:
            row["ema_50"] = float(snap["ema_50"])
        # EMA10 is not stored in stock_technical_indicators; always take it from the feed.
        if float(snap.get("ema_10") or 0.0) > 0:
            row["ema_10"] = float(snap["ema_10"])
        if float(row.get("bb_upper") or 0.0) <= 0 and float(snap.get("bb_upper") or 0.0) > 0:
            row["bb_upper"] = float(snap["bb_upper"])

        vol_sma20 = float(row.get("vol_sma20") or 0.0)
        tv_r_vol_10d = float(snap.get("tv_r_vol_10d") or 0.0)
        if vol_sma20 > 0 and live_vol > 0:
            raw_r_vol = round(live_vol / vol_sma20, 4)
        elif tv_r_vol_10d > 0 and live_vol > 0:
            raw_r_vol = round(tv_r_vol_10d, 4)
        else:
            raw_r_vol = 0.0

        eff_r_vol = raw_r_vol
        r_vol_mode = "eod"
        if is_trading_hours and raw_r_vol >= 0.20 and live_vol >= 25_000:
            paced = resolve_intraday_r_vol(
                raw_r_vol,
                observation.astimezone(CAIRO_TZ).date().isoformat() if observation else eff_today,
                exchange=exchange,
                prev_r_vol=None,
                now_dt=observation if observation else eff_now,
            )
            if paced.get("r_vol_mode") == "intraday_paced" and paced.get("effective_r_vol") is not None:
                eff_r_vol = float(paced["effective_r_vol"])
                r_vol_mode = "intraday_paced"

        row["raw_r_vol"] = raw_r_vol
        row["r_vol"] = eff_r_vol
        row["r_vol_mode"] = r_vol_mode
        row["is_live_overlay"] = True
        row["live_features_verified"] = bool(snap.get("live_features_verified", True))
        row["observation_provider"] = snap.get("observation_provider")
        row["data_delay_seconds"] = int(snap.get("data_delay_seconds") or data_delay_seconds or 0)
        row["price_as_of"] = observation.isoformat() if observation else price_as_of
        row["price_as_of_verified"] = bool(observation is not None)
        row["ohlc_verified"] = bool(observation is not None)
        if observation:
            row["observation_session_date"] = observation.astimezone(CAIRO_TZ).date().isoformat()
            row["observation_evidence_version"] = OBSERVATION_EVIDENCE_VERSION
        merged[sym] = row

    return merged, matched_count


def _merge_live_egx_snapshot_into_latest(
    latest_by_symbol: Dict[str, Dict[str, Any]],
    live_snapshot: Dict[str, Dict[str, float]],
    *,
    cairo_now: Optional[datetime] = None,
    today_str: Optional[str] = None,
    is_trading_hours: bool = False,
    data_delay_seconds: int = TV_DATA_DELAY_SECONDS,
    price_as_of: Optional[str] = None,
    require_observation: bool = False,
) -> Tuple[Dict[str, Dict[str, Any]], int]:
    """Overlay live TradingView quotes/volume onto baseline EGX DB indicators with intraday pacing."""
    return _merge_live_tv_snapshot_into_latest(
        latest_by_symbol,
        live_snapshot,
        exchange="EGX",
        now_dt=cairo_now,
        today_str=today_str,
        is_trading_hours=is_trading_hours,
        data_delay_seconds=data_delay_seconds,
        price_as_of=price_as_of,
        require_observation=require_observation,
    )


def _fetch_live_egx_quotes_map(symbols: List[str]) -> Dict[str, float]:
    """Fetch current EGX screen prices from TradingView screener for live runaway/gap checks."""
    clean_syms = sorted({_norm_scanner_symbol(s) for s in (symbols or []) if _norm_scanner_symbol(s)})
    if not clean_syms:
        return {}
    if "pytest" in sys.modules or os.getenv("PYTEST_CURRENT_TEST"):
        return {}
    try:
        from tradingview_screener import Query, Column
        q = Query().set_markets("egypt").select("name", "close").where(Column("name").isin(clean_syms)).limit(len(clean_syms))
        _, df = q.get_scanner_data()
        if df is None or df.empty:
            return {}
        out: Dict[str, float] = {}
        for _, row in df.iterrows():
            sym = _norm_scanner_symbol(row.get("name"))
            px = float(row.get("close") or 0.0)
            if sym and px > 0:
                out[sym] = px
        return out
    except Exception as exc:
        logger.warning(f"[SCANNER_PY] Live quote lookup skipped: {exc}")
        return {}


def _filter_runaway_live_gap_candidates(
    cands: List[Dict[str, Any]],
    live_quotes: Dict[str, float],
    latest_by_symbol: Optional[Dict[str, Dict[str, Any]]] = None,
    max_gap_pct: float = MAX_ENTRY_PCT,
) -> List[Dict[str, Any]]:
    """Drop fresh candidates whose price already left the published max entry.

    A signal is only useful if the user can still fill near the published price while
    the advertised reward/risk holds. Anything more than `MAX_ENTRY_PCT` above the
    signal price is no longer that trade, so it is not published as a fresh entry.
    """
    if not cands:
        return []
    kept: List[Dict[str, Any]] = []
    symbol_map = latest_by_symbol or {}
    for cand in cands:
        sym = _norm_scanner_symbol(cand.get("symbol"))
        sig_close = float(cand.get("close") or 0.0)
        if sig_close <= 0:
            continue
        live_px = float(live_quotes.get(sym) or 0.0)
        if live_px > 0 and ((live_px - sig_close) / sig_close) * 100.0 > max_gap_pct:
            logger.info(
                f"[SCANNER_PY] Skipping #{sym}: price already above max entry "
                f"(signal={sig_close:.2f}, live={live_px:.2f}, limit=+{max_gap_pct:.1f}%)"
            )
            continue
        bar = symbol_map.get(sym) or {}
        bar_open = float(bar.get("open") or 0.0)
        if bar_open > 0 and sig_close > bar_open * 1.055:
            # Hard guard against publishing a vertical spike that is about to mean-revert.
            logger.info(
                f"[SCANNER_PY] Skipping #{sym}: +{((sig_close / bar_open) - 1) * 100:.1f}% above the day open"
            )
            continue
        kept.append(cand)
    return kept


def _entry_guidance_lines(
    symbol: str,
    signal_price: float,
    plan: Dict[str, Any],
    bar_open: float,
    *,
    is_late_session: bool,
    exit_mode: str = "target",
) -> List[str]:
    """Execution guardrails published next to every fresh signal."""
    out: List[str] = [
        f"   ⛔ أقصى سعر دخول: <b>{plan['max_entry_price']:.2f} ج.م</b> "
        f"(+{plan['max_entry_pct']:.1f}% فوق سعر الرصد، عائد/مخاطرة 1:{plan['risk_reward_at_max_entry']:.2f})",
        f"   📐 لو دخلت عند الحد الأقصى: الوقف <b>{plan['max_entry_stop_loss']:.2f}</b> "
        f"والهدف <b>{plan['max_entry_target_1']:.2f}</b> (نفس النسب من سعر تنفيذك)",
    ]
    if bar_open > 0 and signal_price > 0:
        dist = ((signal_price / bar_open) - 1.0) * 100.0
        if dist > EXTENDED_FROM_OPEN_PCT:
            out.append(
                f"   ⚠️ السهم ممتد <b>+{dist:.1f}%</b> عن افتتاح الجلسة — لا تطارده، "
                f"انتظر ارتداداً إلى سعر الدخول"
            )
    if is_late_session:
        out.append("   🌙 إشارة متأخرة: <b>للمتابعة في الجلسة القادمة</b> (لا تُنفَّذ قبل إغلاق اليوم)")
    if exit_mode == "runner":
        out.append(
            f"   🏇 <b>مطاردة ترند:</b> لا تُغلق عند الهدف الأول — يُرفع الوقف للتعادل عند "
            f"+2.5%، وتستمر حتى كسر <b>EMA10</b> (حتى {TREND_MAX_SESSIONS} جلسة)."
        )
    return out


def execute_scanner_alerts_native(force: bool = False, force_dispatch: bool = False) -> Dict[str, Any]:
    start_time = time.time()
    cairo = get_cairo_now()

    vip_channel = os.getenv("TELEGRAM_PRO_CHAT_ID") or os.getenv("VIP_CHANNEL_CHAT_ID") or DEFAULT_VIP_CHANNEL_CHAT_ID
    free_channel = os.getenv("TELEGRAM_FREE_CHAT_ID") or os.getenv("TELEGRAM_CHAT_ID") or DEFAULT_FREE_CHANNEL_CHAT_ID

    bot_state_row = supabase_get(f"bot_states?bot_id=eq.{BOT_STATE_KEY}&select=*")
    if not isinstance(bot_state_row, list):
        return {"ok": False, "skipped": True, "reason": "scanner_state_read_failed"}
    lease = _ScannerStateLease(bot_state_row[0] if bot_state_row else None)
    if not lease.acquire():
        return {"ok": False, "skipped": True, "reason": "scanner_state_lease_unavailable"}
    try:
        return _execute_scanner_alerts_leased(lease, start_time, cairo, vip_channel, free_channel, force)
    finally:
        lease.release()


def _execute_scanner_alerts_leased(lease, start_time, cairo, vip_channel, free_channel, force):
    config: Dict[str, Any] = deepcopy(lease.row.get("state") or {})
    config.pop(SCANNER_LEASE_KEY, None)
    from api.scanner_history_evidence import apply_reviewed_scanner_evidence
    config["active_signals"], config["closed_signals"] = apply_reviewed_scanner_evidence(
        config.get("active_signals") or [], config.get("closed_signals") or [],
    )

    is_active = config.get("is_active", True)
    market_hours_only = config.get("market_hours_only", True)

    if not is_active and not force:
        return {"ok": False, "skipped": True, "reason": "scanner disabled in config"}

    if market_hours_only and not cairo.get("is_observation_window", cairo["is_trading_hours"]) and not force:
        return {"ok": False, "skipped": True, "reason": "outside market hours", "cairo_time": cairo}

    # A prior completed indicator baseline avoids current-day values that could
    # have been calculated after the delayed observation being evaluated.
    wall_now = _build_cairo_datetime(cairo)
    expected_baseline_date = _previous_egx_session(wall_now.date())
    baseline = load_egx_scanner_baseline(expected_baseline_date)
    baseline_current = _scanner_baseline_complete(baseline)
    actual_baseline_date = baseline.get("session") if baseline_current else None
    as_of_date = expected_baseline_date
    ind_rows = baseline.get("indicators", []) if baseline_current else []
    price_rows = baseline.get("prices", []) if baseline_current else []

    # Map prices
    price_map: Dict[str, Dict[str, float]] = {}
    for p in price_rows:
        sym = p.get("symbol")
        if sym:
            clean_sym = _norm_scanner_symbol(sym)
            c = float(p.get("close") or 0.0)
            price_map[clean_sym] = {
                "open": float(p.get("open") or c),
                "high": float(p.get("high") or c),
                "low": float(p.get("low") or c),
                "close": c,
                "volume": float(p.get("volume") or 0.0),
            }

    # Combine into latest_by_symbol
    latest_by_symbol: Dict[str, Dict[str, Any]] = {}
    for r in ind_rows:
        sym = r.get("symbol")
        if not sym:
            continue
        clean_sym = _norm_scanner_symbol(sym)
        p_info = price_map.get(clean_sym, {})
        close_val = float(r.get("close") or p_info.get("close") or 0.0)
        vol_val = float(r.get("volume") or p_info.get("volume") or 0.0)
        vol_sma20_val = float(r.get("vol_sma20") or 0.0)
        raw_r_vol = float(r.get("r_vol") or 0.0)
        if raw_r_vol <= 0 and vol_sma20_val > 0 and vol_val > 0:
            raw_r_vol = round(vol_val / vol_sma20_val, 4)
        latest_by_symbol[clean_sym] = {
            "has_prior_indicators": True,
            "symbol": clean_sym,
            "close": close_val,
            "change_pct": float(r.get("change_pct") or 0.0),
            "volume": vol_val,
            "vol_sma20": vol_sma20_val,
            "r_vol": raw_r_vol,
            "rsi_14": float(r.get("rsi_14") or 50.0),
            "ema_10": 0.0,
            "ema_20": float(r.get("ema_20") or 0.0),
            "ema_50": float(r.get("ema_50") or 0.0),
            "bb_upper": float(r.get("bb_upper") or 0.0),
            "open": p_info.get("open", close_val),
            "high": p_info.get("high", close_val),
            "low": p_info.get("low", close_val),
        }

    # Existing positions absent from the prior indicator catalogue can still
    # receive valid provider snapshots for lifecycle only.
    for held in config.get("active_signals") or []:
        held_symbol = _norm_scanner_symbol(held.get("symbol"))
        if held_symbol and held_symbol not in latest_by_symbol:
            latest_by_symbol[held_symbol] = {"symbol": held_symbol, "has_prior_indicators": False}
    # Overlay live TradingView batch quotes & volume during trading hours (or forced scans)
    live_snapshot: Dict[str, Dict[str, float]] = {}
    live_meta: Dict[str, Any] = {}
    live_overlay_count = 0
    min_live_required = max(50, math.ceil(len(ind_rows) * 0.5))
    if cairo.get("is_observation_window", cairo["is_trading_hours"]) or force:
        held_symbols = [_norm_scanner_symbol(h.get("symbol")) for h in config.get("active_signals") or []]
        live_snapshot = _fetch_live_egx_market_snapshot(
            meta=live_meta, fallback_symbols=held_symbols,
            entry_symbols=[sym for sym, row in latest_by_symbol.items() if row.get("has_prior_indicators")],
            required_entry_overlay=min_live_required if cairo["is_trading_hours"] else 0)
        fetched = _parse_observation_time(live_meta.get("fetched_at"))
        if fetched is not None and fetched.astimezone(CAIRO_TZ) >= wall_now:
            wall_now = fetched.astimezone(CAIRO_TZ)
            minutes = wall_now.hour*60+wall_now.minute
            same_day = wall_now.date().isoformat() == cairo["date_str"]
            cairo = {**cairo,"hour":wall_now.hour,"minute":wall_now.minute,"second":wall_now.second,
                     "time_str":wall_now.strftime("%H:%M"),
                     "is_trading_hours":bool(same_day and cairo["is_trading_hours"]
                         and EGX_SESSION_OPEN_MIN <= minutes <= EGX_SESSION_CLOSE_MIN)}
        if live_snapshot:
            latest_by_symbol, live_overlay_count = _merge_live_egx_snapshot_into_latest(
                latest_by_symbol,
                live_snapshot,
                cairo_now=wall_now,
                today_str=cairo["date_str"],
                is_trading_hours=bool(cairo["is_trading_hours"]),
                data_delay_seconds=int(live_meta.get("data_delay_seconds") or TV_DATA_DELAY_SECONDS),
                price_as_of=live_meta.get("price_as_of"),
                require_observation=True,
            )

    entry_overlay_count = sum(bool(row.get("has_prior_indicators") and row.get("is_live_overlay")
                             and row.get("live_features_verified", True))
                              for row in latest_by_symbol.values())
    live_overlay_applied = bool(live_snapshot and entry_overlay_count >= min_live_required)
    effective_as_of_date = cairo["date_str"] if live_overlay_count else as_of_date
    data_source = TV_PRICE_SOURCE if live_overlay_applied else ("tradingview_partial_observation" if live_overlay_count else "no_fresh_provider_observation")
    data_delay_seconds = int(live_meta.get("data_delay_seconds") or TV_DATA_DELAY_SECONDS)
    accepted_times = [
        str(r["price_as_of"]) for r in latest_by_symbol.values()
        if r.get("is_live_overlay") and r.get("price_as_of_verified") and r.get("price_as_of")
    ]
    price_as_of = min(accepted_times) if accepted_times else None
    if live_overlay_applied:
        logger.info(
            f"[SCANNER_PY] Live TradingView overlay active: {live_overlay_count}/{len(latest_by_symbol)} "
            f"EGX symbols updated (db_date={as_of_date}, effective_date={effective_as_of_date}, "
            f"delay={data_delay_seconds}s, price_as_of={price_as_of})"
        )

    # Load sent_today tracking
    sent_today = config.get("sent_today") or {}
    if sent_today.get("date") != cairo["date_str"]:
        sent_today = {"date": cairo["date_str"], "sent_keys": []}
    sent_keys = set(sent_today.get("sent_keys", []))

    benchmark_gate = _egx_market_benchmark_gate(cairo["date_str"])
    egx_downtrend = benchmark_gate["downtrend"]
    cross_open_syms = _load_egx_cross_system_open_symbols(now=wall_now)
    cross_system_exposure_verified = cross_open_syms is not None
    cross_open_syms = cross_open_syms or set()

    # Only actually current per-symbol observations qualify. Force is a run
    # override, NEVER a freshness, duplicate, or execution override.
    current_active: List[Dict[str, Any]] = list(config.get("active_signals", []))
    current_closed: List[Dict[str, Any]] = list(config.get("closed_signals", []))
    # Recover an accepted dispatch only when the existing per-ID ledger confirms
    # it. Unknown pending claims are never automatically resent.
    for held in current_active:
        if held.get("delivered") is False and held.get("dispatch_state") == "pending":
            held["dispatch_state"] = "claim_unconfirmed"
        if held.get("dispatch_state") != "claimed" or held.get("delivered") is not False:
            continue
        dispatch_id = str(held.get("dispatch_id") or "")
        if not re.fullmatch(r"[0-9a-fA-F-]{36}", dispatch_id):
            continue
        rows = supabase_get(f"scanner_dispatch_log?id=eq.{dispatch_id}&select=status,message_id,created_at&limit=1") or []
        if rows and rows[0].get("status") == "delivered" and _message_id_of(rows[0].get("message_id")):
            # created_at is claim acquisition, not confirmed send time. Use
            # recovery observation time as a conservative lower bound for entry.
            held.update({"delivered": True, "dispatch_state": "delivery_accepted_recovered",
                         "delivered_at": wall_now.astimezone(timezone.utc).isoformat()})
            if rows[0].get("message_id"):
                held["delivered_message_id"] = rows[0]["message_id"]
        elif rows and rows[0].get("status") == "pending" and str(held.get("entry_date")) < cairo["date_str"]:
            held["dispatch_state"] = "delivery_unknown"
    for held in current_closed:
        if held.get("status") != "delivery_unconfirmed" or held.get("delivered") is not False:
            continue
        slot = str(held.get("dispatch_id") or "")
        if not re.fullmatch(r"[0-9a-fA-F-]{36}", slot):
            continue
        rows = supabase_get(f"scanner_dispatch_log?id=eq.{slot}&select=status,message_id&limit=1") or []
        if rows and rows[0].get("status") == "delivered" and _message_id_of(rows[0].get("message_id")):
            held.update({"delivered": True, "dispatch_state": "delivery_accepted_recovered",
                         "delivered_message_id": rows[0]["message_id"],
                         "outcome_evidence": "publication_recovered_entry_unverified",
                         "kpi_counted": False})
    observation_universe = {
        sym: row for sym, row in latest_by_symbol.items()
        if row.get("is_live_overlay") and row.get("price_as_of_verified")
    }
    eval_universe = {sym: row for sym, row in observation_universe.items() if row.get("has_prior_indicators") and row.get("live_features_verified", True)}
    closed_ids = {str(x["id"]) for x in current_closed if x.get("id")}
    current_active = [x for x in current_active if not x.get("id") or str(x["id"]) not in closed_ids]
    blocked_fresh = set(cross_open_syms)
    blocked_fresh.update(_norm_scanner_symbol(x.get("symbol")) for x in current_active)
    blocked_fresh.update(
        _norm_scanner_symbol(x.get("symbol")) for x in current_closed
        if x.get("entry_date") == cairo["date_str"]
    )
    allow_new_entries = bool(cross_system_exposure_verified and
                             _allows_egx_scanner_entries(baseline_current, live_overlay_applied, cairo, benchmark_gate))
    shadow_dir = os.getenv("EGX_SCANNER_SHADOW_AUDIT_DIR")
    candidate_audit = {} if shadow_dir else None
    eval_res = evaluate_scanner_candidates(
        eval_universe,
        sent_keys=sent_keys,
        force=False,
        limit_per_category=2,
        exchange="EGX",
        blocked_symbols=blocked_fresh,
        market_downtrend=egx_downtrend,
        **({"audit": candidate_audit} if candidate_audit is not None else {}),
    )
    if candidate_audit is not None:
        try:
            _write_egx_shadow_audit(shadow_dir, _build_egx_shadow_audit(
                decision_at=datetime.now(timezone.utc), validation_at=wall_now,
                live_meta=live_meta, live_snapshot=live_snapshot,
                latest_by_symbol=latest_by_symbol, eval_universe=eval_universe,
                baseline=baseline, baseline_current=baseline_current, benchmark_gate=benchmark_gate,
                allow_new_entries=allow_new_entries, entry_overlay_required=min_live_required,
                blocked_symbols=blocked_fresh, candidate_audit=candidate_audit,
                cross_system_exposure_verified=cross_system_exposure_verified,
            ))
        except Exception as exc:
            # Optional, bounded, local study only. Never block live state or alerts.
            logger.warning("[SCANNER_PY] optional shadow audit unavailable: %s", type(exc).__name__)
    final_vol = eval_res["final_vol"] if allow_new_entries else []
    final_bo = eval_res["final_bo"] if allow_new_entries else []
    final_os = eval_res["final_os"] if allow_new_entries else []
    # The provider is delayed, so comparing the same quote twice would be a
    # meaningless "live gap check". Eligibility is checked at first actual
    # post-publication observation in the lifecycle.
    positive_stocks = eval_res["positive_stocks"]
    negative_stocks = eval_res["negative_stocks"]
    neutral_stocks = eval_res["neutral_stocks"]

    # ── Tracked Signals Lifecycle & Targets/Stop-Loss Management ──────
    confirmed_action_dates: Dict[str, List[str]] = {}
    if current_active:
        try:
            import api.stock_ai as stock_ai
            if stock_ai.supabase is None:
                stock_ai._init_supabase()
            confirmed_action_dates = resolve_confirmed_action_dates_for_active(
                stock_ai.supabase,
                current_active,
                observation_universe,
                as_of_date=effective_as_of_date,
                action_date=cairo["date_str"],
                exchange="EGX",
            )
        except Exception:
            confirmed_action_dates = {}
    (
        still_active_signals,
        current_closed,
        hit_target_signals,
        stopped_out_signals,
    ) = step_scanner_lifecycle(
        current_active,
        current_closed,
        observation_universe,
        final_vol=final_vol,
        final_bo=final_bo,
        final_os=final_os,
        as_of_date=effective_as_of_date,
        action_date=cairo["date_str"],
        action_time=cairo["time_str"],
        now_iso=wall_now.astimezone(timezone.utc).isoformat(),
        causal_be_prev_only=False,
        intraday_live=True,
        allow_new_entries=allow_new_entries,
        exchange="EGX",
        confirmed_action_dates=confirmed_action_dates,
        blocked_symbols=cross_open_syms,
        data_delay_seconds=data_delay_seconds,
        price_as_of=price_as_of,
        price_source=data_source,
        strict_observations=True,
    )

    # Persist accepted lifecycle state BEFORE any publication; no phantom alert
    # when a position was skipped by dedup/cap or the state write failed.
    prior_ids = {str(x.get("id")) for x in current_active}
    accepted_new = {
        str(x["id"]): x for x in still_active_signals
        if x.get("id") and str(x["id"]) not in prior_ids and x.get("dispatch_state") == "pending"
    }
    accepted_by_symbol_type = {
        (_norm_scanner_symbol(x.get("symbol")), x.get("scanner_type")): x
        for x in accepted_new.values()
    }
    final_vol = [c for c in final_vol if (_norm_scanner_symbol(c.get("symbol")), "volume_surge") in accepted_by_symbol_type]
    final_bo = [c for c in final_bo if (_norm_scanner_symbol(c.get("symbol")), "breakout") in accepted_by_symbol_type]
    final_os = [c for c in final_os if (_norm_scanner_symbol(c.get("symbol")), "rsi_oversold") in accepted_by_symbol_type]
    cancelled_entries = [
        x for x in current_closed if x.get("status") == "cancelled"
        and x.get("outcome_evidence") == "no_eligible_entry_observed"
        and x.get("exit_recorded_at") == wall_now.astimezone(timezone.utc).isoformat()
        and x.get("delivered") is True
    ]
    protection_exits = _attach_protection_exit_dispatch(current_closed, vip_channel, wall_now.astimezone(timezone.utc).isoformat())
    for event, signals in (("entry_cancelled_v2", cancelled_entries), ("target_hit_v2", hit_target_signals), ("stop_loss_v2", stopped_out_signals), ("protection_exit_v2", protection_exits)):
        for sig in signals:
            if sig.get("delivered") is True and sig.get("id"):
                sig.setdefault("exit_dispatch", {}).setdefault(event, {"state": "pending", "channel": vip_channel})
    def pending_events(event, channel):
        return [sig for sig in current_closed
                if sig.get("exit_dispatch", {}).get(event, {}).get("state") == "pending"
                and sig["exit_dispatch"][event].get("channel") == channel]
    # Previously claimed sends are not retried. Recover only actual ledger-confirmed
    # message IDs; missing/ambiguous provider outcomes remain explicit.
    for sig in current_closed:
        for event in (sig.get("exit_dispatch") or {}).values():
            if event.get("state") not in {"claimed", "delivery_unknown"}:
                continue
            slot = str(event.get("dispatch_id") or "")
            if not re.fullmatch(r"[0-9a-fA-F-]{36}", slot):
                continue
            rows = supabase_get(f"scanner_dispatch_log?id=eq.{slot}&select=status,message_id&limit=1") or []
            if rows and rows[0].get("status") == "delivered" and _message_id_of(rows[0].get("message_id")):
                event.update({"state":"accepted", "message_id":rows[0]["message_id"]})
    config["active_signals"] = still_active_signals
    config["closed_signals"] = current_closed
    if not lease.save(config):
        return {"ok": False, "error": "scanner_state_persist_failed_before_dispatch"}

    def claim_exits(signals, channel, event):
        claimed = []
        for sig in signals:
            if not sig.get("id") or not sig.get("entry_date"):
                continue
            allowed, slot = acquire_dispatch_slot(
                chat_id=channel, date_str=str(sig["entry_date"]),
                symbols=[str(sig["symbol"])], category=event,
                cooldown_seconds=0, identity_keys=[f"{channel}:{sig['id']}"], require_lock=True,
            )
            if allowed and slot:
                sig["exit_dispatch"][event].update({"state": "claimed", "dispatch_id": slot})
                claimed.append((sig, slot))
            else:
                identity = f"{channel}:{sig['id']}"
                raw = f"{str(channel).strip().split('_')[0]}_{sig['entry_date']}_{event}_{identity}"
                digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
                query = urlencode({"chat_id": f"eq.{str(channel).strip().split('_')[0]}",
                    "dispatch_date": f"eq.{sig['entry_date']}", "batch_hash": f"eq.{digest}",
                    "select":"id,status,message_id", "limit":"1"})
                rows = supabase_get(f"scanner_dispatch_log?{query}") or []
                if rows:
                    rec = rows[0]
                    message_id = _message_id_of(rec.get("message_id"))
                    accepted = rec.get("status") == "delivered" and bool(message_id)
                    sig["exit_dispatch"][event].update({
                        "state": "accepted" if accepted else "delivery_unknown",
                        "dispatch_id": rec.get("id"), "message_id": message_id if accepted else None})
        return claimed

    def confirm_exits(claims, result):
        message_id = _message_id_of(result)
        for sig, slot in claims:
            for event in sig["exit_dispatch"].values():
                if event.get("dispatch_id") == slot:
                    event.update({"state": "accepted" if message_id else "delivery_unknown", "message_id": message_id})
            if message_id:
                confirm_dispatch_slot(slot, message_id)
        return message_id

    # An observed invalid entry is a cancellation, not a losing executed trade.
    # Notify only persisted published signals, using the same exact-ID ledger.
    for cancelled in pending_events("entry_cancelled_v2", vip_channel):
        cancel_claims = claim_exits([cancelled], vip_channel, "entry_cancelled_v2")
        if not cancel_claims:
            continue
        if not lease.save(config):
            return {"ok": False, "error": "scanner_lease_lost_before_cancellation"}
        cancel_result = send_telegram_alert(
            vip_channel,
            f"⚠️ إلغاء أهلية دخول الإشارة #{cancelled['symbol']} ({cancelled.get('exit_date')}) — "
            "لم يرصد النظام سعرًا مؤهلًا داخل نافذة الدخول بعد النشر؛ "
            f"آخر سعر مرصود {cancelled.get('entry_observation_price')} ج.م. "
            "لا يُحسب هذا كصفقة منفذة أو خسارة.",
            push_service_type="scanner_alert_cancelled", single_attempt=True,
        )
        confirm_exits(cancel_claims, cancel_result)

    # A flat breakeven/protection exit is not a target win or free-channel
    # promotion. Deliver one factual VIP closure notice through the same
    # exact-ID claim/receipt ledger used by all other terminal events.
    protection_claims = claim_exits(
        pending_events("protection_exit_v2", vip_channel), vip_channel, "protection_exit_v2"
    )
    if protection_claims:
        if not lease.save(config):
            return {"ok": False, "error": "scanner_lease_lost_before_protection_exit"}
        protection_lines = [
            "🛡️ <b>إغلاق وقائي عند نقطة الدخول — رادار EGX BOTS VIP</b>",
            "━━━━━━━━━━━━━━━━━━━━",
        ]
        for sig, _slot in protection_claims:
            entry_price = float(sig.get("entry_price") or 0.0)
            exit_price = float(sig.get("exit_price") or 0.0)
            ret = float(sig.get("return_pct") or 0.0)
            protection_lines.append(
                f"• <b>#{sig.get('symbol')}</b> ({sig.get('exit_date')}) — "
                f"دخول مرجعي {entry_price:.2f} ← خروج مرصود {exit_price:.2f} ج.م؛ "
                f"العائد المرجعي {ret:+.2f}% بعد تفعيل وقف نقطة الدخول."
            )
        protection_lines.extend([
            "━━━━━━━━━━━━━━━━━━━━",
            "هذا إشعار حماية وإغلاق مرجعي، وليس تحقيق هدف أو ربح مضمون.",
            '📲 <a href="https://egxbots.com/scanner/backtests?tab=fast_scanner">مراجعة سجل الإشارات</a>',
        ])
        protection_result = send_telegram_alert(
            vip_channel, "\n".join(protection_lines),
            push_service_type="scanner_alert_protection_exit", single_attempt=True,
        )
        if not confirm_exits(protection_claims, protection_result):
            logger.warning("[SCANNER_PY] Protection-exit delivery unconfirmed; retain dispatch lock.")

    # Send Follow-Up Target Hit Alerts (VIP & Free channels)
    # Strictly filter hits so we ONLY alert if:
    # 1. Signal exited TODAY (exit_date == cairo["date_str"])
    # 2. Signal was opened within the valid swing lifecycle (<= 5 sessions)
    recent_hits = pending_events("target_hit_v2", vip_channel)
    recent_stops = pending_events("stop_loss_v2", vip_channel)

    dedup_hits = list({s["id"]: s for s in recent_hits if s.get("id")}.values())
    dedup_stops = list({s["id"]: s for s in recent_stops if s.get("id")}.values())

    if dedup_hits:
        sent_hits_res = False
        hit_symbols = [s["symbol"] for s in dedup_hits]
        hit_claims = claim_exits(dedup_hits, vip_channel, "target_hit_v2")
        dedup_hits = [x for x, _ in hit_claims]
        if hit_claims:
            if not lease.save(config):
                return {"ok": False, "error": "scanner_lease_lost_before_target"}
            hit_lines = [
                "🎯 <b>حصاد أهداف رادار التدفقات اللحظي — EGX BOTS VIP</b>",
                "━━━━━━━━━━━━━━━━━━━━",
            ]
            for s in dedup_hits:
                is_be = bool(s.get("is_breakeven")) or abs(float(s.get("return_pct", 0.0))) < 0.6
                ret_str = f"+{s['return_pct']:.1f}%" if s['return_pct'] >= 0 else f"{s['return_pct']:.1f}%"
                exit_price = float(s.get("exit_price") or s.get("target_1", 0.0))
                entry_price = float(s.get("entry_price", 0.0))
                peak_str = f"+{s.get('max_gain_pct', 0.0):.1f}%"
                if is_be:
                    hit_lines.append(
                        f"🛡️ <b>#{s['symbol']}</b> — <b>خروج مرجعي / وقف الحماية ({ret_str})</b>\n"
                        f"   • سعر الدخول: <b>{entry_price:.2f} ج.م</b>  ←  الإغلاق: <b>{exit_price:.2f} ج.م</b>\n"
                        f"   • أعلى قمة مرصودة: <b>{peak_str}</b> (ليس تأكيدًا لتنفيذ فعلي)"
                    )
                else:
                    runner_exit = str(s.get("exit_mode") or "") == "runner"
                    headline = str(s.get("exit_reason") or (
                        "إنهاء مطاردة الترند بربح مرجعي 🏁" if runner_exit else "خروج مرجعي"
                    ))
                    hit_lines.append(
                        f"✅ <b>#{s['symbol']}</b> ({s.get('exit_date')}) — <b>{headline}</b>\n"
                        f"   • سعر الدخول: <b>{entry_price:.2f} ج.م</b>  ←  الإغلاق: <b>{exit_price:.2f} ج.م</b>\n"
                        f"   • العائد المرجعي الإجمالي: <b>{ret_str}</b>  (أعلى قمة مرصودة: <b>{peak_str}</b>)"
                    )
            hit_lines.append("━━━━━━━━━━━━━━━━━━━━")
            hit_lines.append("💡 <i>إدارة المحفظة: متابعة المستهدفات الفنية وتأمين نقطة الدخول سر استدامة النمو.</i>")
            hit_lines.append("📲 <a href=\"https://egxbots.com/scanner/backtests?tab=fast_scanner\">عرض الشارت التفاعلي للإشارات المغلقة بلوحة الرصد اللحظي</a>")
            sent_hits_res = send_telegram_alert(vip_channel, "\n".join(hit_lines), push_service_type="scanner_alert_target_exit", single_attempt=True)
            if not confirm_exits(hit_claims, sent_hits_res):
                logger.warning("[SCANNER_PY] Exit delivery unconfirmed; retain dispatch lock.")
        else:
            logger.info(f"[SCANNER_PY] Target hit Telegram dispatch skipped by Supabase lock (symbols={hit_symbols})")

    # Social Proof for Free Channel (full targets only, never breakeven stops)
    winning_hits = [
        s for s in current_closed
        if s.get("exit_dispatch", {}).get("target_hit_v2", {}).get("state") == "accepted"
        and float(s.get("return_pct", 0.0)) > 0 and not s.get("is_breakeven")
        and "تحقق الهدف الأول" in str(s.get("exit_reason") or "")
        and s.get("entry_evidence") == "post_publication_provider_quote_not_actual_fill"
        and s.get("exit_dispatch", {}).get("free_target_promotion_v2", {}).get("state", "pending") == "pending"
    ]
    if winning_hits and free_channel:
        for sig in winning_hits:
            sig["exit_dispatch"].setdefault("free_target_promotion_v2", {"state": "pending", "channel": free_channel})
        if not lease.save(config):
            return {"ok": False, "error": "scanner_lease_lost_before_free_claim"}
        free_claims = claim_exits(pending_events("free_target_promotion_v2", free_channel), free_channel, "free_target_promotion_v2")
        winning_hits = [x for x, _ in free_claims]
        if free_claims and not lease.save(config):
            return {"ok": False, "error": "scanner_lease_lost_before_free_target"}
        free_lines = [
            "🎯 <b>تحقيق مستهدف فني في إشارات الرصد اللحظي — EGX BOTS</b> 🚀",
            "━━━━━━━━━━━━━━━━━━━━",
        ]
        for s in winning_hits:
            ret_str = f"+{s['return_pct']:.1f}%"
            exit_price = float(s.get("exit_price") or s.get("target_1", 0.0))
            entry_price = float(s.get("entry_price", 0.0))
            peak_str = f"+{s.get('max_gain_pct', 0.0):.1f}%"
            free_lines.append(
                f"✅ <b>#{s['symbol']}</b> ({s.get('exit_date')}) — <b>حقق المستهدف الفني بنجاح! 🎉</b>\n"
                f"   • سعر رصد الإشارة: <b>{entry_price:.2f} ج.م</b>\n"
                f"   • سعر الإغلاق / المستهدف: <b>{exit_price:.2f} ج.م</b>\n"
                f"   • <b>العائد المرجعي الإجمالي: {ret_str}</b> 📈 (أعلى قمة مرصودة: <b>{peak_str}</b>)"
            )
        from api.payment_common import format_pro_cta_sentence

        free_lines.append("━━━━━━━━━━━━━━━━━━━━")
        free_lines.append("⚡ <i>تم رصد هذه الإشارة الفنية الخوارزمية لحظياً لمشتركي VIP وقت انطلاق السهم بمستويات الرصد والوقف المحسوبة آلياً.</i>\n")
        free_lines.append(format_pro_cta_sentence(is_html=True))
        free_lines.append("👉 <b>اشترك الآن وفعل اشتراكك الفوري:</b> https://egxbots.com/pricing")
        if free_claims:
            free_result = send_telegram_alert(free_channel, "\n".join(free_lines), push_service_type="scanner_alert_target_promotion", single_attempt=True)
            confirm_exits(free_claims, free_result)

    if dedup_stops:
        stop_symbols = [s["symbol"] for s in dedup_stops]
        stop_claims = claim_exits(dedup_stops, vip_channel, "stop_loss_v2")
        dedup_stops = [x for x, _ in stop_claims]
        if stop_claims:
            if not lease.save(config):
                return {"ok": False, "error": "scanner_lease_lost_before_stop"}
            sl_lines = [
                "🛡️ <b>تقرير إدارة المخاطر وحماية السيولة — EGX BOTS VIP</b>",
                "━━━━━━━━━━━━━━━━━━━━",
            ]
            for s in dedup_stops:
                ret_str = f"{s['return_pct']:.1f}%"
                exit_price = float(s.get("exit_price") or s.get("stop_loss", 0.0))
                entry_price = float(s.get("entry_price", 0.0))
                sl_lines.append(
                    f"🛑 <b>#{s['symbol']}</b> ({s.get('exit_date')}) — <b>إغلاق مرجعي للإشارة</b>\n"
                    f"   • سعر الرصد: <b>{entry_price:.2f} ج.م</b>  ←  الإغلاق: <b>{exit_price:.2f} ج.م</b>\n"
                    f"   • العائد المرجعي الإجمالي: <b>{ret_str}</b> | {s.get('exit_reason') or 'خروج مرصود'}"
                )
            sl_lines.append("━━━━━━━━━━━━━━━━━━━━")
            sl_lines.append("⚖️ <i>قاعدة ذهبية: قطع الخسارة مبكراً عند -2.5% / -3.0% يحمي المحفظة من أي تصحيح عنيف.</i>")
            sl_lines.append("📲 <a href=\"https://egxbots.com/scanner/backtests?tab=fast_scanner\">مراجعة سجل الإشارات والشارت اللحظي بلوحة الرصد</a>")
            sent_stops_res = send_telegram_alert(vip_channel, "\n".join(sl_lines), push_service_type="scanner_alert_stop_exit", single_attempt=True)
            if not confirm_exits(stop_claims, sent_stops_res):
                logger.warning("[SCANNER_PY] Exit delivery unconfirmed; retain dispatch lock.")
        else:
            logger.info(f"[SCANNER_PY] Stop loss Telegram dispatch skipped by Supabase lock (symbols={stop_symbols})")

    # Deduplicate active & closed signals
    active_by_sym = {s["symbol"]: s for s in still_active_signals}
    final_active = list(active_by_sym.values())[:40]

    # Existing closed records are audit history; do not deduplicate/trim them
    # as part of a new live scan. New accepted IDs cannot duplicate old entries.
    final_closed = current_closed

    # Calculate Signals KPIs
    signals_kpis = compute_scanner_signals_kpis(final_closed, final_active)

    # Dispatch Fresh Signal Alerts to VIP
    alerts_dispatched = 0
    claims = []
    claimed_ids = set()
    for kind, group in (("volume_surge", final_vol), ("breakout", final_bo), ("rsi_oversold", final_os)):
        for candidate in group:
            sig = accepted_by_symbol_type[(_norm_scanner_symbol(candidate["symbol"]), kind)]
            allowed, dispatch_id = acquire_dispatch_slot(
                chat_id=vip_channel, date_str=cairo["date_str"],
                symbols=[str(sig["symbol"])], category="intraday_scan", cooldown_seconds=0,
                identity_keys=[str(sig["id"])], require_lock=True,
            )
            if allowed:
                claims.append((sig, dispatch_id))
                claimed_ids.add(str(sig["id"]))
                sig["dispatch_state"] = "claimed"
                sig["dispatch_id"] = dispatch_id
            else:
                sig["dispatch_state"] = "claim_unconfirmed"
    final_vol = [c for c in final_vol if str(accepted_by_symbol_type[(_norm_scanner_symbol(c["symbol"]), "volume_surge")]["id"]) in claimed_ids]
    final_bo = [c for c in final_bo if str(accepted_by_symbol_type[(_norm_scanner_symbol(c["symbol"]), "breakout")]["id"]) in claimed_ids]
    final_os = [c for c in final_os if str(accepted_by_symbol_type[(_norm_scanner_symbol(c["symbol"]), "rsi_oversold")]["id"]) in claimed_ids]
    total_candidates = len(claims)
    if claims and not lease.save(config):
        return {"ok": False, "error": "scanner_claim_persist_failed_before_dispatch"}

    if total_candidates > 0:
        net_adv = positive_stocks - negative_stocks
        if net_adv >= 15:
            regime_badge = "🟢 سيطرة شرائية قوية (Bullish Dominance)"
        elif net_adv <= -15:
            regime_badge = "🔴 ضغط بيعي تصحيحي (Bearish Pressure)"
        else:
            regime_badge = "⚖️ توازن وتدوير سيولة (Balanced Rotation)"

        delay_minutes = max(1, int(round(data_delay_seconds / 60.0)))
        price_as_of_txt = ""
        if price_as_of:
            try:
                price_as_of_txt = (
                    datetime.fromisoformat(str(price_as_of).replace("Z", "+00:00"))
                    .astimezone(CAIRO_TZ)
                    .strftime("%H:%M")
                )
            except Exception:
                price_as_of_txt = ""
        is_late_session = cairo["time_str"] >= LATE_SIGNAL_CUTOFF

        lines = [
            "⚡ <b>رادار التدفقات والسيولة — EGX BOTS VIP</b>",
            f"📊 <b>اتساع الأسهم المرصودة:</b> {regime_badge}",
            f"📈 الصاعد: <b>{positive_stocks}</b>  |  📉 الهابط: <b>{negative_stocks}</b>  |  ⚪ الثابت: <b>{neutral_stocks}</b>",
            f"🕒 <b>مصدر السعر:</b> TradingView — متأخر ~{delay_minutes} دقيقة (أوقات الرصد أدناه).",
            "السعر المرجعي ليس تنفيذًا فعليًا؛ تُتابع أهلية الدخول من أول قراءة مؤرخة بعد النشر.",
            f"🎯 <b>فلتر الانطلاق:</b> لا نرشّح إلا سعراً قريباً من افتتاح الجلسة (≤ +{MAX_DISTANCE_FROM_OPEN_PCT:g}%) لتفادي مطاردة الحركة.",
            "━━━━━━━━━━━━━━━━━━━━",
        ]
        if is_late_session:
            lines.append(
                f"🌙 <b>إشارات ما بعد {LATE_SIGNAL_CUTOFF}:</b> للمتابعة في الجلسة القادمة، "
                "وليست دعوة دخول فوري قبل الإغلاق."
            )
            lines.append("")

        if final_vol:
            lines.append("🔥 <b>تدفق سيولة غير اعتيادية (High Relative Volume)</b>")
            for s in final_vol:
                p = calculate_trade_plan(s["close"], "volume_surge")
                ch_str = f"{'+' if s['change_pct'] >= 0 else ''}{s['change_pct']:.1f}%"
                lines.append(
                    f"📌 <b>#{s['symbol']}</b>  |  <b>{s['close']:.2f} ج.م</b>  (<b>{ch_str}</b>)\n"
                    f"   📊 الحجم النسبي المقدر حسب وقت الرصد: <b>{s['r_vol']:.1f}x</b>\n"
                    f"   🎯 الهدف الأول: <b>{p['target_1']:.2f} ج.م</b> (+{p['target_1_pct']:.1f}%)\n"
                    f"   🚀 الهدف الممتد: <b>{p['target_2']:.2f} ج.م</b> (+{p['target_2_pct']:.1f}%)\n"
                    f"   🛑 وقف الخسارة: <b>{p['stop_loss']:.2f} ج.م</b> (-{p['stop_loss_pct']:.1f}%)"
                )
                observation_display = _parse_observation_time((latest_by_symbol.get(s["symbol"]) or {}).get("price_as_of"))
                if observation_display:
                    lines.append(f"   🕒 رصد المزود: {observation_display.astimezone(CAIRO_TZ).strftime('%H:%M')} القاهرة")
                lines.extend(_entry_guidance_lines(
                    s["symbol"], float(s["close"]), p,
                    float((latest_by_symbol.get(s["symbol"]) or {}).get("open") or 0.0),
                    is_late_session=is_late_session,
                ))
            lines.append("")

        if final_bo:
            lines.append("🚀 <b>اختراق فني مؤكد بالسيولة (Price Breakout)</b>")
            for b in final_bo:
                p = calculate_trade_plan(b["close"], "breakout")
                ch_str = f"{'+' if b['change_pct'] >= 0 else ''}{b['change_pct']:.1f}%"
                lines.append(
                    f"⚡ <b>#{b['symbol']}</b>  |  <b>{b['close']:.2f} ج.م</b>  (<b>{ch_str}</b>)\n"
                    f"   📊 الحجم النسبي المقدر حسب وقت الرصد: <b>{b['r_vol']:.1f}x</b>\n"
                    f"   🎯 الهدف الأول: <b>{p['target_1']:.2f} ج.م</b> (+{p['target_1_pct']:.1f}%)\n"
                    f"   🚀 الهدف الممتد: <b>{p['target_2']:.2f} ج.م</b> (+{p['target_2_pct']:.1f}%)\n"
                    f"   🛑 وقف الخسارة: <b>{p['stop_loss']:.2f} ج.م</b> (-{p['stop_loss_pct']:.1f}%)"
                )
                observation_display = _parse_observation_time((latest_by_symbol.get(b["symbol"]) or {}).get("price_as_of"))
                if observation_display:
                    lines.append(f"   🕒 رصد المزود: {observation_display.astimezone(CAIRO_TZ).strftime('%H:%M')} القاهرة")
                lines.extend(_entry_guidance_lines(
                    b["symbol"], float(b["close"]), p,
                    float((latest_by_symbol.get(b["symbol"]) or {}).get("open") or 0.0),
                    is_late_session=is_late_session,
                ))
            lines.append("")

        if final_os:
            lines.append("💎 <b>ارتداد فني من تشبع بيعي عميق (RSI Technical Rebound)</b>")
            for o in final_os:
                p = calculate_trade_plan(o["close"], "rsi_oversold")
                ch_str = f"{'+' if o['change_pct'] >= 0 else ''}{o['change_pct']:.1f}%"
                lines.append(
                    f"🟢 <b>#{o['symbol']}</b>  |  <b>{o['close']:.2f} ج.م</b>  (<b>{ch_str}</b>)\n"
                    f"   📈 مؤشر RSI: <b>{round(o['rsi_14'])}</b> (ارتداد فني)\n"
                    f"   🎯 الهدف الأول: <b>{p['target_1']:.2f} ج.م</b> (+{p['target_1_pct']:.1f}%)\n"
                    f"   🚀 الهدف الممتد: <b>{p['target_2']:.2f} ج.م</b> (+{p['target_2_pct']:.1f}%)\n"
                    f"   🛑 وقف الخسارة: <b>{p['stop_loss']:.2f} ج.م</b> (-{p['stop_loss_pct']:.1f}%)"
                )
                observation_display = _parse_observation_time((latest_by_symbol.get(o["symbol"]) or {}).get("price_as_of"))
                if observation_display:
                    lines.append(f"   🕒 رصد المزود: {observation_display.astimezone(CAIRO_TZ).strftime('%H:%M')} القاهرة")
                lines.extend(_entry_guidance_lines(
                    o["symbol"], float(o["close"]), p,
                    float((latest_by_symbol.get(o["symbol"]) or {}).get("open") or 0.0),
                    is_late_session=is_late_session,
                    exit_mode=EXIT_MODE_BY_TYPE.get("rsi_oversold", "target"),
                ))
            lines.append("")

        lines.append("━━━━━━━━━━━━━━━━━━━━")
        lines.append(
            "⚠️ <b>قاعدة تنفيذ:</b> لا تشترِ فوق «أقصى سعر دخول» — فوقه تنهار نسبة المخاطرة/العائد."
        )
        lines.append(
            "⏳ <b>أفق الخطة:</b> الإشارة تُدار على مدى جلسات (هدف/وقف محددان)؛ الإغلاق السريع في نفس "
            "اليوم بعد دخول متأخر يلغي ميزتها."
        )
        lines.append(
            f"🕒 <b>توقيت الرصد:</b> {cairo['time_str']} بتوقيت القاهرة — "
            f"والسعر من مزود TradingView متأخر ~{delay_minutes} دقيقة، فقد يكون السعر الحالي مختلفاً."
        )
        lines.append("📲 <a href=\"https://egxbots.com/scanner/backtests?tab=fast_scanner\">فتح شارت وإشارات الرصد</a>")

        sent_batch_res = send_telegram_alert(vip_channel, "\n".join(lines), push_service_type="scanner_alert_entry", single_attempt=True)
        msg_id = _message_id_of(sent_batch_res)
        if msg_id:
            alerts_dispatched = 1
            delivered_at = datetime.now(timezone.utc).isoformat()
            for sig, dispatch_id in claims:
                confirm_dispatch_slot(dispatch_id, msg_id)
                sig["delivered"] = True
                sig["delivered_at"] = delivered_at
                sig["dispatch_state"] = "delivery_accepted"
                sig["delivered_message_id"] = msg_id
                for k in ("volume_surge", "breakout", "rsi_oversold"):
                    sent_keys.add(f"{sig['symbol']}:{k}")
        else:
            for sig, _ in claims:
                sig["dispatch_state"] = "delivery_unknown"
            logger.warning("[SCANNER_PY] Entry send unconfirmed; retain per-ID claims.")

    # Update config and bot_states
    sent_today["sent_keys"] = list(sent_keys)[-200:]
    config["sent_today"] = sent_today
    duration_ms = int((time.time() - start_time) * 1000)

    stage_results = {
        "volume_surge": [
            {
                "symbol": s["symbol"],
                "close": s["close"],
                "change_pct": s["change_pct"],
                "r_vol": s["r_vol"],
                **({"raw_r_vol": s["raw_r_vol"]} if s.get("raw_r_vol") is not None else {}),
                **({"r_vol_mode": s["r_vol_mode"]} if s.get("r_vol_mode") else {}),
            }
            for s in final_vol
        ],
        "breakout": [
            {
                "symbol": s["symbol"],
                "close": s["close"],
                "change_pct": s["change_pct"],
                "r_vol": s["r_vol"],
                **({"raw_r_vol": s["raw_r_vol"]} if s.get("raw_r_vol") is not None else {}),
                **({"r_vol_mode": s["r_vol_mode"]} if s.get("r_vol_mode") else {}),
            }
            for s in final_bo
        ],
        "rsi_oversold": [
            {
                "symbol": s["symbol"],
                "close": s["close"],
                "change_pct": s["change_pct"],
                "rsi_14": s["rsi_14"],
            }
            for s in final_os
        ],
        "disclosures": [],
    }

    new_scan = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "duration_ms": duration_ms,
        "total_symbols_scanned": len(ind_rows),
        "live_overlay_count": live_overlay_count,
        "data_source": data_source,
        "provider": TV_PROVIDER,
        "update_mode": live_meta.get("update_mode"),
        "data_delay_seconds": data_delay_seconds,
        "price_as_of": price_as_of,
        "effective_as_of_date": effective_as_of_date if live_overlay_count else actual_baseline_date,
        "indicator_baseline_date": actual_baseline_date,
        "required_indicator_baseline_date": expected_baseline_date,
        "indicator_baseline_current": bool(baseline_current),
        "baseline_expected_symbols": baseline.get("expected_symbols",0),
        "baseline_available_symbols": len(baseline.get("indicators") or []),
        "baseline_reason": baseline.get("reason"),
        "entry_overlay_count": entry_overlay_count,
        "entry_overlay_required": min_live_required,
        "provider_diagnostics": live_meta.get("diagnostics", {}),
        "mismatch_by_field": (live_meta.get("diagnostics") or {}).get("mismatch_by_field", {}),
        "validated_symbol_count": len(observation_universe),
        "market_benchmark_gate": benchmark_gate,
        "new_entries_allowed": allow_new_entries,
        "cross_system_exposure_verified": cross_system_exposure_verified,
        "observation_evidence_version": OBSERVATION_EVIDENCE_VERSION,
        "stage_results": stage_results,
        "alerts_dispatched": alerts_dispatched,
        "runner": "python-huggingface",
    }
    config["last_scan"] = new_scan

    history_entry = {
        "timestamp": new_scan["timestamp"],
        "duration_ms": duration_ms,
        "volume_count": len(final_vol),
        "breakout_count": len(final_bo),
        "oversold_count": len(final_os),
        "disclosures_count": 0,
        "recipients_count": alerts_dispatched,
        "baseline_reason": baseline.get("reason"),
        "baseline_expected_symbols": baseline.get("expected_symbols",0),
        "baseline_available_symbols": len(baseline.get("indicators") or []),
        "entry_overlay_count": entry_overlay_count,
        "entry_overlay_required": min_live_required,
        "provider_diagnostics": live_meta.get("diagnostics", {}),
        "mismatch_by_field": (live_meta.get("diagnostics") or {}).get("mismatch_by_field", {}),
        "triggered_by": "Python Native Scheduler",
        "stage_results": stage_results,
        "market_benchmark_gate": benchmark_gate,
    }

    past_history = config.get("history") or []
    config["history"] = [history_entry] + past_history[:99]
    # Do not leave unconfirmed publication attempts occupying active slots
    # forever. Keep their original IDs and explicit unresolved delivery state
    # in closed history; no inferred trade, exit, or performance.
    unconfirmed_attempts = [sig for sig in final_active
                            if sig.get("delivered") is False and sig.get("dispatch_state") in {
                                "delivery_unknown", "claim_unconfirmed"
                            }]
    if unconfirmed_attempts:
        unconfirmed_ids = {str(x.get("id")) for x in unconfirmed_attempts}
        final_active = [x for x in final_active if str(x.get("id")) not in unconfirmed_ids]
        for sig in unconfirmed_attempts:
            sig.update({"status": "delivery_unconfirmed", "return_pct": None,
                        "net_return_pct": None, "kpi_counted": False,
                        "outcome_evidence": "publication_not_verified"})
            final_closed.insert(0, sig)
        signals_kpis = compute_scanner_signals_kpis(final_closed, final_active)
    config["active_signals"] = final_active
    config["closed_signals"] = final_closed
    config["signals_kpis"] = signals_kpis

    saved_final = lease.save(config)

    return {
        "ok": bool(saved_final),
        "alerts_dispatched": alerts_dispatched,
        "duration_ms": duration_ms,
        "data_source": data_source,
        "market_benchmark_gate": benchmark_gate,
        "new_entries_allowed": allow_new_entries,
        "cross_system_exposure_verified": cross_system_exposure_verified,
        "provider": TV_PROVIDER,
        "update_mode": live_meta.get("update_mode"),
        "data_delay_seconds": data_delay_seconds,
        "price_as_of": price_as_of,
        "live_overlay_count": live_overlay_count,
        "entry_overlay_count": entry_overlay_count,
        "entry_overlay_required": min_live_required,
        "provider_diagnostics": live_meta.get("diagnostics", {}),
        "mismatch_by_field": (live_meta.get("diagnostics") or {}).get("mismatch_by_field", {}),
        "matches": {
            "volume_surge": len(final_vol),
            "breakout": len(final_bo),
            "rsi_oversold": len(final_os),
        },
        "portfolio": {
            "active": len(final_active),
            "closed": len(final_closed),
            "win_rate": signals_kpis["win_rate_pct"],
            "net_win_rate": signals_kpis.get("net_win_rate_pct"),
            "net_avg_return_pct": signals_kpis.get("net_avg_return_pct"),
        },
        "runner": "python-native",
    }
