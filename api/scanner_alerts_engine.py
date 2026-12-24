"""
Native Python Scanner Alerts Engine for EGX BOTS.
Runs directly on Hugging Face Spaces / Python Backend without triggering Vercel Serverless Functions.
Evaluates EGX market breadth, volume surge, breakout, and RSI oversold bounces,
manages active swing signal trade plans, and dispatches alerts to Telegram VIP Channel.
"""
import os
import sys
import math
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

from api.agentic_chat.intraday_volume import resolve_intraday_r_vol
from api.recommendation_policy import (
    corporate_action_confirmed,
    corporate_action_rebase_factor,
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
    is_trading_day = day in {6, 0, 1, 2, 3}
    total_min = now_cairo.hour * 60 + now_cairo.minute
    is_trading_hours = is_trading_day and (600 <= total_min <= 875)  # 10:00 to 14:35
    time_str = now_cairo.strftime("%H:%M")
    date_str = now_cairo.strftime("%Y-%m-%d")
    return {
        "day": day,
        "hour": now_cairo.hour,
        "minute": now_cairo.minute,
        "is_trading_day": is_trading_day,
        "is_trading_hours": is_trading_hours,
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
    force_bypass: bool = False
) -> Tuple[bool, Optional[str]]:
    """
    Guarantees idempotency and prevents duplicate alerts at database level.
    Rejects duplicate batch hashes and enforces a 5-minute cooldown.
    """
    if force_bypass:
        return True, None
    try:
        clean_chat = str(chat_id).strip().split("_")[0]
        sorted_syms = sorted(list(set([str(s).upper() for s in symbols])))
        batch_raw = f"{clean_chat}_{date_str}_{category}_{','.join(sorted_syms)}"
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
                return True, res.get("dispatch_id")
            else:
                logger.info(f"[SCANNER_LOCK] Blocked duplicate dispatch: {res.get('reason')} (cat={category}, syms={sorted_syms})")
                return False, None
    except Exception as e:
        logger.warning(f"[SCANNER_LOCK] acquire_dispatch_slot error: {e}")
    return True, None


def confirm_dispatch_slot(dispatch_id: Optional[str], message_id: Optional[int]):
    if not dispatch_id:
        return
    try:
        payload = {"p_dispatch_id": dispatch_id}
        # `True`/`False` are ints in Python; sending them would persist message_id=1.
        # Only a real Telegram message id is meaningful here.
        if message_id is not None and not isinstance(message_id, bool) and int(message_id) > 0:
            payload["p_message_id"] = int(message_id)
        supabase_rpc("confirm_scanner_dispatch", payload)
    except Exception as e:
        logger.warning(f"[SCANNER_LOCK] confirm_dispatch_slot error: {e}")


def _message_id_of(send_result: Any) -> Optional[int]:
    """Extract a real Telegram message id from send_telegram_alert's return value."""
    if isinstance(send_result, bool) or send_result is None:
        return None
    try:
        value = int(send_result)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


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


def send_telegram_alert(chat_id: str, text: str, timeout: int = 15, *, push_service_type: str = "scanner_alert") -> Any:
    """Send a Telegram message. Returns True on success, the real message id when the
    provider returns one, and False on failure. Callers must use `_message_id_of`."""
    if not chat_id:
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
        if close < 1.5 or (open_p > 0 and close < open_p * 0.995):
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
        if (
            not market_downtrend
            and r_vol >= min_vol_rvol
            and vol >= 50_000
            and turnover >= min_vol_turnover
            and 1.5 <= ch_pct <= 7.5
            and is_uptrend
            and not_extended_vol
            and dist_from_open_pct <= max_distance_from_open_pct
            and (candle_range <= 0 or close_pos >= 0.55)
            and 35.0 <= rsi <= 72.0
        ):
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
        if (
            not market_downtrend
            and bb_ok
            and r_vol >= 2.0
            and vol >= 50_000
            and turnover >= 500_000.0
            and min_bo_change <= ch_pct <= 7.5
            and is_uptrend
            and not_extended_bo
            and dist_from_open_pct <= max_distance_from_open_pct
            and (open_p <= 0 or close > open_p)
            and (candle_range <= 0 or close_pos >= 0.60)
            and rsi <= 72.0
        ):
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
        if (
            0.0 < rsi <= max_os_rsi
            and ch_pct >= min_os_chg
            and not_crashing
            and vol >= 50_000
            and turnover >= 250_000.0
        ):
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

    def _pick(cands: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        picked: List[Dict[str, Any]] = []
        for s in cands:
            sym = s["symbol"]
            if sym in seen_fresh_symbols or _norm_scanner_symbol(sym) in blocked_set:
                continue
            if not force and (
                f"{sym}:volume_surge" in sent
                or f"{sym}:breakout" in sent
                or f"{sym}:rsi_oversold" in sent
            ):
                continue
            picked.append(s)
            seen_fresh_symbols.add(sym)
            if len(picked) >= effective_limit:
                break
        return picked

    return {
        "final_vol": _pick(volume_matches),
        "final_bo": _pick(breakout_matches),
        "final_os": _pick(oversold_matches),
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
        if corporate_action_confirmed(action_date, sym_dates):
            continue
        if is_corporate_action_gap(
            prior_ref,
            bar_open_raw if bar_open_raw > 0 else None,
            curr_price,
            confirmed=False,
        ):
            try:
                verified = verify_symbol_corporate_action_live(sb_client, sym_clean, exchange, action_date)
                if verified and verified.get("confirmed"):
                    v_date = str(verified.get("date") or action_date)[:10]
                    if v_date not in sym_dates:
                        sym_dates.append(v_date)
            except Exception:
                pass
    return confirmed_action_dates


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

        prev_highest = float(sig.get("highest_price") or sig.get("entry_price") or curr_price)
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

        bar_open_raw = float(p.get("open") or 0.0) if (p and use_daily_ohlc) else 0.0
        prior_ref = float(sig.get("current_price") or entry_price)
        sym_clean = str(sym or "").upper().split(".")[0]
        is_confirmed = corporate_action_confirmed(
            action_date, (confirmed_action_dates or {}).get(sym_clean, ())
        )
        if (
            p
            and is_price_current
            and not same_entry_day
            and is_corporate_action_gap(
                prior_ref,
                bar_open_raw if bar_open_raw > 0 else None,
                curr_price,
                confirmed=is_confirmed,
            )
        ):
            if is_confirmed:
                factor = corporate_action_rebase_factor(
                    prior_ref,
                    bar_open_raw if bar_open_raw > 0 else None,
                    curr_price,
                )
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
                if elapsed_sessions >= max_s:
                    frozen.update({
                        "status": "expired",
                        "exit_price": curr_price,
                        "return_pct": return_pct,
                        "exit_date": action_date,
                        "exit_time": action_time,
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
        be_reference_high = prev_highest if strict_causal_be else highest_price
        has_breakeven = be_reference_high >= entry_price * 1.025
        effective_stop = max(float(sig.get("stop_loss", 0.0)), be_stop_floor) if has_breakeven else float(sig.get("stop_loss", 0.0))

        if highest_price >= entry_price * 1.025 and (not strict_causal_be or has_breakeven):
            updated_sig["stop_loss"] = max(float(sig.get("stop_loss", 0.0)), be_stop_floor)
            updated_sig["stop_loss_pct"] = 0.0
        elif strict_causal_be and highest_price >= entry_price * 1.025:
            # Arm for the next tick/session once today survives without stopping out
            updated_sig["be_armed_next"] = True

        bar_open = float(p.get("open") or 0.0) if (p and use_daily_ohlc) else 0.0
        hit_stop = (bar_low <= effective_stop) or (curr_price <= effective_stop)
        target_1 = float(sig.get("target_1") or entry_price * 1.04)
        gapped_to_target = bar_open > 0 and bar_open >= target_1

        is_runner = str(sig.get("exit_mode") or "") == "runner"
        if hit_stop and is_price_current and not gapped_to_target:
            if use_daily_ohlc and bar_open > 0 and bar_open <= effective_stop:
                exit_price = round(min(bar_open, effective_stop), 3 if entry_price < 20 else 2)
            else:
                exit_price = effective_stop
            realized_return = round(((exit_price - entry_price) / entry_price) * 100, 2)
            is_be = has_breakeven and (exit_price >= entry_price)
            is_flat_be = is_be and (realized_return <= 0.0)
            sig_patch = {
                "status": "breakeven" if is_flat_be else ("target_hit" if is_be else "stopped_out"),
                "exit_price": exit_price,
                "return_pct": realized_return,
                "exit_date": action_date,
                "exit_time": action_time,
                "exit_reason": (
                    "خروج آمن بتفعيل وقف التعادل 🛡️"
                    if is_flat_be
                    else ("حماية الأرباح / تفعيل وقف التعادل 🛡️" if is_be else "ضرب وقف الخسارة 🛑")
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
            if p:
                ema_ref = float(p.get("ema_10") or 0.0) or float(p.get("ema_20") or 0.0)
            t1_reached = bool(sig.get("t1_reached")) or highest_price >= target_1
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
                    "exit_time": action_time,
                    "exit_reason": (
                        "إنهاء مطاردة الترند بكسر EMA10 بعد تأمين المركز 📉"
                        if realized_return > 0
                        else "كسر EMA10 قبل تحقيق ربح — إنهاء المطاردة 📉"
                    ),
                })
                current_closed.insert(0, updated_sig)
            elif updated_sig["sessions_count"] >= int(sig.get("max_sessions", TREND_MAX_SESSIONS)):
                max_s = int(sig.get("max_sessions", TREND_MAX_SESSIONS))
                exit_price = curr_price
                realized_return = round(((exit_price - entry_price) / entry_price) * 100, 2)
                updated_sig.update({
                    "status": "target_hit" if realized_return > 0 else "expired",
                    "exit_price": exit_price,
                    "return_pct": realized_return,
                    "exit_date": action_date,
                    "exit_time": action_time,
                    "exit_reason": (
                        f"انتهاء أفق مطاردة الترند ({max_s} جلسة) بعائد {realized_return:+.1f}% ⏳"
                    ),
                })
                current_closed.insert(0, updated_sig)
            else:
                if (causal_be_prev_only or intraday_live) and updated_sig.pop("be_armed_next", False):
                    updated_sig["stop_loss"] = max(float(updated_sig.get("stop_loss", 0.0)), be_stop_floor)
                    updated_sig["stop_loss_pct"] = 0.0
                still_active_signals.append(updated_sig)
        elif highest_price >= target_1:
            exit_price = max(target_1, bar_open) if gapped_to_target else target_1
            realized_return = round(((exit_price - entry_price) / entry_price) * 100, 2)
            updated_sig.update({
                "status": "target_hit",
                "exit_price": exit_price,
                "return_pct": realized_return,
                "exit_date": action_date,
                "exit_time": action_time,
                "exit_reason": "تحقق الهدف الأول بنجاح 🎯",
            })
            hit_target_signals.append(updated_sig)
            current_closed.insert(0, updated_sig)
        elif updated_sig["sessions_count"] >= int(sig.get("max_sessions", 5)):
            max_s = int(sig.get("max_sessions", 5))
            exit_price = curr_price
            realized_return = round(((exit_price - entry_price) / entry_price) * 100, 2)
            updated_sig.update({
                "status": "target_hit" if realized_return > 0 else "expired",
                "exit_price": exit_price,
                "return_pct": realized_return,
                "exit_date": action_date,
                "exit_time": action_time,
                "exit_reason": "تحقق هدف جزئي 🎯" if realized_return > 0 else f"انتهاء مدة الاحتفاظ ({max_s} جلسات) ⏱️",
            })
            current_closed.insert(0, updated_sig)
        else:
            if (causal_be_prev_only or intraday_live) and updated_sig.pop("be_armed_next", False):
                updated_sig["stop_loss"] = max(float(updated_sig.get("stop_loss", 0.0)), be_stop_floor)
                updated_sig["stop_loss_pct"] = 0.0
            still_active_signals.append(updated_sig)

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
                if plan.get("be_lock_pct", 0.0) > 0:
                    new_sig["be_lock_pct"] = plan["be_lock_pct"]
                still_active_signals.append(new_sig)

    # Net (post-slippage) return for every closed signal, including legacy rows.
    # Gross `return_pct` stays untouched for audit.
    for sig in current_closed:
        if sig.get("return_pct") is not None:
            sig["net_return_pct"] = round(float(sig.get("return_pct") or 0.0) - SLIPPAGE_PCT, 2)

    return still_active_signals, current_closed, hit_target_signals, stopped_out_signals


def compute_scanner_signals_kpis(
    final_closed: List[Dict[str, Any]],
    final_active: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Compute exact Fast Scanner portfolio KPIs matching EGX UI contract.

    Two families of numbers are published:
    - gross: raw signal price vs exit price (audit, comparable to the old UI);
    - net: gross minus `SLIPPAGE_PCT` on every round trip (what a user could keep).

    Signals that provably never reached the channel (`delivered is False`) are not
    counted, so the published performance is not inflated by invisible signals.
    """
    counted = [s for s in final_closed if s.get("delivered") is not False]
    excluded_undelivered = len(final_closed) - len(counted)
    legacy_unknown = sum(1 for s in counted if s.get("delivered") is None)

    def _rets(signals: List[Dict[str, Any]], net: bool) -> List[float]:
        out: List[float] = []
        for s in signals:
            gross = float(s.get("return_pct") or 0.0)
            if net:
                explicit = s.get("net_return_pct")
                out.append(float(explicit) if explicit is not None else gross - SLIPPAGE_PCT)
            else:
                out.append(gross)
        return out

    def _summarize(rets: List[float]) -> Dict[str, float]:
        wins = [r for r in rets if r > 0]
        losses = [r for r in rets if r < 0]
        decided = len(wins) + len(losses)
        sum_wins = sum(wins)
        sum_losses = abs(sum(losses))
        return {
            "win_rate_pct": round((len(wins) / decided) * 100, 1) if decided > 0 else 0.0,
            "strict_win_rate_pct": round((len(wins) / len(rets)) * 100, 1) if rets else 0.0,
            "avg_return_pct": round(sum(rets) / len(rets), 2) if rets else 0.0,
            "avg_win_pct": round(sum_wins / len(wins), 1) if wins else 0.0,
            "avg_loss_pct": round(sum_losses / len(losses), 1) if losses else 0.0,
            "profit_factor": round(sum_wins / sum_losses, 2) if sum_losses > 0 else (round(sum_wins, 2) if sum_wins > 0 else 0.0),
            "top_win_pct": max(rets, default=0.0),
        }

    gross = _summarize(_rets(counted, net=False))
    net = _summarize(_rets(counted, net=True))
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
        empty_kpis = compute_scanner_signals_kpis([], [])
        return {
            "ok": True,
            "is_pro": True,
            "market": "TASI" if is_saudi else "EGX",
            "currency": "SAR" if is_saudi else "EGP",
            "as_of": None,
            "computed_at": now_str,
            "active_signals": [],
            "closed_signals": [],
            "signals_kpis": empty_kpis,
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
            assume_delivered=True,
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
                "recipients_count": 1,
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

    signals_kpis = compute_scanner_signals_kpis(final_closed, final_active)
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
        "signals_kpis": signals_kpis,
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

def _is_egx_market_downtrend() -> bool:
    """Read EGX market regime so System 3 aligns with System 1 market_status_Egypt."""
    try:
        rows = supabase_get(
            "market_cache?cache_key=eq.market_status_Egypt&country=eq.Egypt&select=payload&limit=1"
        )
        if rows and isinstance(rows[0].get("payload"), dict):
            payload = rows[0]["payload"]
            regime = str(payload.get("regime") or "").strip().lower()
            if bool(payload.get("reject_buys")) or regime in {"bear", "bearish", "panic", "stressed", "downtrend"}:
                return True
            return False
    except Exception as exc:
        logger.warning(f"[SCANNER_PY] market_status_Egypt check failed: {exc}")

    try:
        from api.market_status_gate import load_market_status_cache

        status = load_market_status_cache(max_age_hours=72)
        regime = str(status.get("regime") or "").strip().lower()
        return bool(status.get("reject_buys")) or regime in {"bear", "bearish", "panic", "stressed", "downtrend"}
    except Exception:
        return False


def _load_egx_cross_system_open_symbols() -> Set[str]:
    """Collect symbols currently open in EGX System 1 (scan_results) or System 2 (Short Swings)."""
    blocked: Set[str] = set()
    try:
        rows = supabase_get(
            "scan_results?exchange=eq.EGX&is_public=eq.true&status=eq.open&select=symbol&limit=50"
        )
        for row in rows or []:
            sym = _norm_scanner_symbol(row.get("symbol"))
            if sym:
                blocked.add(sym)
    except Exception as exc:
        logger.warning(f"[SCANNER_PY] cross-system scan_results check skipped: {exc}")

    try:
        from api.short_swings_engine import get_cached_short_swings

        swings = get_cached_short_swings(exchange="EGX")
        for t in (swings or {}).get("active_trades") or []:
            sym = _norm_scanner_symbol(t.get("symbol"))
            if sym:
                blocked.add(sym)
    except Exception as exc:
        logger.warning(f"[SCANNER_PY] cross-system short_swings check skipped: {exc}")
    return blocked


def _safe_finite_float(val: Any, default: Optional[float] = None) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return default
    try:
        num = float(val)
    except (TypeError, ValueError):
        return default
    return num if math.isfinite(num) else default


def _build_cairo_datetime(cairo: Dict[str, Any]) -> datetime:
    """Build a Cairo-timezone-aware datetime from get_cairo_now() fields."""
    date_str = str(cairo.get("date_str") or "")
    hour = int(cairo.get("hour") or 0)
    minute = int(cairo.get("minute") or 0)
    try:
        base_dt = datetime.strptime(date_str[:10], "%Y-%m-%d")
        return datetime(base_dt.year, base_dt.month, base_dt.day, hour, minute, tzinfo=CAIRO_TZ)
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


def _tv_price_as_of(lp_time: Any, now_dt: datetime, delay_seconds: int) -> datetime:
    """Best-effort timestamp of the last provider price update (UTC)."""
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
    return now_dt - timedelta(seconds=delay_seconds)


def _fetch_live_tv_market_snapshot(
    market: str,
    limit: int = 350,
    meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Dict[str, float]]:
    """Fetch a single batch live snapshot (price, OHLC, volume, RSI, MAs) from TradingView Screener.

    EGX and TADAWUL feeds report delayed streaming (`update_mode=delayed_streaming_900`),
    so callers must disclose `data_delay_seconds` and `price_as_of` on published entries.
    """
    if "pytest" in sys.modules or os.getenv("PYTEST_CURRENT_TEST"):
        return {}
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
    now_utc = datetime.now(timezone.utc)
    try:
        from tradingview_screener import Query
    except Exception as exc:
        logger.warning(f"[SCANNER_PY] tradingview_screener unavailable: {exc}")
        return {}

    df = None
    used_meta_columns = False
    for columns in (base_columns + delay_meta_columns, base_columns):
        try:
            q = Query().set_markets(market).select(*columns).limit(max(50, int(limit)))
            _, df = q.get_scanner_data()
            used_meta_columns = columns is not base_columns
            break
        except Exception as exc:
            logger.warning(f"[SCANNER_PY] Live batch market snapshot ({market}) columns {len(columns)} skipped: {exc}")
            df = None
    if df is None or df.empty:
        return {}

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
    if meta is not None:
        meta.update({
            "provider": TV_PROVIDER,
            "update_mode": update_mode or f"delayed_streaming_{delay_seconds}",
            "data_delay_seconds": delay_seconds,
            "price_as_of": price_as_of.isoformat(),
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
            open_px = _safe_finite_float(row.get("open"), close_px)
            high_px = _safe_finite_float(row.get("high"), close_px)
            low_px = _safe_finite_float(row.get("low"), close_px)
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
            snap: Dict[str, float] = {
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
            out[sym] = snap
        return out
    except Exception as exc:
        logger.warning(f"[SCANNER_PY] Live batch market snapshot ({market}) skipped: {exc}")
        return {}


def _fetch_live_egx_market_snapshot(
    limit: int = 350,
    meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Dict[str, float]]:
    """Fetch a single batch live EGX snapshot (price, OHLC, volume, RSI, MAs) from TradingView Screener.

    The EGX feed is delayed (`update_mode=delayed_streaming_900`), so the snapshot
    also reports how old the price really is. Callers must disclose that delay.
    """
    return _fetch_live_tv_market_snapshot("egypt", limit=limit, meta=meta)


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
) -> Tuple[Dict[str, Dict[str, Any]], int]:
    """Overlay live TradingView quotes/volume onto baseline DB indicators with Bayesian intraday volume pacing."""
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
                eff_today,
                exchange=exchange,
                prev_r_vol=None,
                now_dt=eff_now,
            )
            if paced.get("r_vol_mode") == "intraday_paced" and paced.get("effective_r_vol") is not None:
                eff_r_vol = float(paced["effective_r_vol"])
                r_vol_mode = "intraday_paced"

        row["raw_r_vol"] = raw_r_vol
        row["r_vol"] = eff_r_vol
        row["r_vol_mode"] = r_vol_mode
        row["is_live_overlay"] = True
        row["data_delay_seconds"] = int(data_delay_seconds or 0)
        row["price_as_of"] = price_as_of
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
    config: Dict[str, Any] = {}
    if bot_state_row and len(bot_state_row) > 0:
        config = bot_state_row[0].get("state") or {}

    is_active = config.get("is_active", True)
    market_hours_only = config.get("market_hours_only", True)

    if not is_active and not force:
        return {"ok": False, "skipped": True, "reason": "scanner disabled in config"}

    if market_hours_only and not cairo["is_trading_hours"] and not force:
        return {"ok": False, "skipped": True, "reason": "outside market hours", "cairo_time": cairo}

    # Fetch latest available trading date in stock_technical_indicators
    latest_date_rows = supabase_get("stock_technical_indicators?exchange=eq.EGX&select=date&order=date.desc&limit=1")
    as_of_date = latest_date_rows[0].get("date") if latest_date_rows else cairo["date_str"]

    # Fetch indicators and price OHLC for the asOfDate
    ind_rows = supabase_get(
        f"stock_technical_indicators?exchange=eq.EGX&date=eq.{as_of_date}"
        "&select=symbol,close,change_pct,volume,vol_sma20,r_vol,rsi_14,bb_upper,ema_20,ema_50&limit=300"
    )
    if not ind_rows:
        return {"ok": False, "error": f"No technical indicators found for date {as_of_date}"}

    price_rows = supabase_get(f"stock_prices?exchange=eq.EGX&date=eq.{as_of_date}&select=symbol,open,high,low,close,volume&limit=300") or []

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

    # Overlay live TradingView batch quotes & volume during trading hours (or forced scans)
    live_snapshot: Dict[str, Dict[str, float]] = {}
    live_meta: Dict[str, Any] = {}
    live_overlay_count = 0
    if cairo["is_trading_hours"] or force:
        live_snapshot = _fetch_live_egx_market_snapshot(meta=live_meta)
        if live_snapshot:
            latest_by_symbol, live_overlay_count = _merge_live_egx_snapshot_into_latest(
                latest_by_symbol,
                live_snapshot,
                cairo_now=_build_cairo_datetime(cairo),
                today_str=cairo["date_str"],
                is_trading_hours=bool(cairo["is_trading_hours"]),
                data_delay_seconds=int(live_meta.get("data_delay_seconds") or TV_DATA_DELAY_SECONDS),
                price_as_of=live_meta.get("price_as_of"),
            )

    min_live_required = 50 if len(latest_by_symbol) >= 80 else max(1, len(latest_by_symbol) // 2)
    live_overlay_applied = bool(live_snapshot and live_overlay_count >= min_live_required)
    effective_as_of_date = cairo["date_str"] if live_overlay_applied else as_of_date
    data_source = TV_PRICE_SOURCE if live_overlay_applied else "supabase_indicators"
    data_delay_seconds = int(live_meta.get("data_delay_seconds") or TV_DATA_DELAY_SECONDS)
    price_as_of = live_meta.get("price_as_of")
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

    egx_downtrend = _is_egx_market_downtrend()
    cross_open_syms = _load_egx_cross_system_open_symbols()

    # Evaluate Scanners via shared helper (exact EGX rules + unified regime & cross-system dedup)
    allow_new_entries = bool(force or cairo["time_str"] < "14:25")
    if allow_new_entries and not force and effective_as_of_date != cairo["date_str"]:
        logger.info(
            f"[SCANNER_PY] Holding new intraday entries until today's sync completes "
            f"(indicators as_of_date={as_of_date} != cairo_today={cairo['date_str']})"
        )
        allow_new_entries = False

    # Prevent unmatched stale prior-day rows from triggering fresh entries when unblocking via live overlay
    if live_overlay_applied and as_of_date != cairo["date_str"]:
        eval_universe = {sym: row for sym, row in latest_by_symbol.items() if row.get("is_live_overlay")}
    else:
        eval_universe = latest_by_symbol

    eval_res = evaluate_scanner_candidates(
        eval_universe,
        sent_keys=sent_keys,
        force=force,
        limit_per_category=2,
        exchange="EGX",
        blocked_symbols=cross_open_syms,
        market_downtrend=egx_downtrend,
    )
    final_vol = eval_res["final_vol"] if allow_new_entries else []
    final_bo = eval_res["final_bo"] if allow_new_entries else []
    final_os = eval_res["final_os"] if allow_new_entries else []
    if allow_new_entries and not force and (final_vol or final_bo or final_os):
        cand_syms = [c["symbol"] for c in (final_vol + final_bo + final_os) if c.get("symbol")]
        if live_overlay_applied:
            live_quotes = {sym: float(live_snapshot[sym]["close"]) for sym in cand_syms if sym in live_snapshot}
        else:
            live_quotes = _fetch_live_egx_quotes_map(cand_syms)
        final_vol = _filter_runaway_live_gap_candidates(final_vol, live_quotes, latest_by_symbol)
        final_bo = _filter_runaway_live_gap_candidates(final_bo, live_quotes, latest_by_symbol)
        final_os = _filter_runaway_live_gap_candidates(final_os, live_quotes, latest_by_symbol)
    positive_stocks = eval_res["positive_stocks"]
    negative_stocks = eval_res["negative_stocks"]
    neutral_stocks = eval_res["neutral_stocks"]

    # ── Tracked Signals Lifecycle & Targets/Stop-Loss Management ──────
    current_active: List[Dict[str, Any]] = list(config.get("active_signals", []))
    current_closed: List[Dict[str, Any]] = list(config.get("closed_signals", []))
    confirmed_action_dates: Dict[str, List[str]] = {}
    if current_active:
        try:
            import api.stock_ai as stock_ai
            if stock_ai.supabase is None:
                stock_ai._init_supabase()
            confirmed_action_dates = resolve_confirmed_action_dates_for_active(
                stock_ai.supabase,
                current_active,
                latest_by_symbol,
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
        latest_by_symbol,
        final_vol=final_vol,
        final_bo=final_bo,
        final_os=final_os,
        as_of_date=effective_as_of_date,
        action_date=cairo["date_str"],
        action_time=cairo["time_str"],
        now_iso=datetime.now(timezone.utc).isoformat(),
        causal_be_prev_only=False,
        intraday_live=True,
        allow_new_entries=allow_new_entries,
        exchange="EGX",
        confirmed_action_dates=confirmed_action_dates,
        blocked_symbols=cross_open_syms,
        data_delay_seconds=data_delay_seconds,
        price_as_of=price_as_of,
        price_source=data_source,
    )

    # Send Follow-Up Target Hit Alerts (VIP & Free channels)
    # Strictly filter hits so we ONLY alert if:
    # 1. Signal exited TODAY (exit_date == cairo["date_str"])
    # 2. Signal was opened within the valid swing lifecycle (<= 5 sessions)
    recent_hits = [
        s for s in hit_target_signals
        if s.get("exit_date") == cairo["date_str"] and count_elapsed_sessions(s.get("entry_date", cairo["date_str"]), cairo["date_str"]) <= 5
    ]
    recent_stops = [
        s for s in stopped_out_signals
        if s.get("exit_date") == cairo["date_str"] and count_elapsed_sessions(s.get("entry_date", cairo["date_str"]), cairo["date_str"]) <= 5
    ]

    dedup_hits = list({s["symbol"]: s for s in recent_hits}.values())
    dedup_stops = list({s["symbol"]: s for s in recent_stops}.values())

    if dedup_hits:
        hit_symbols = [s["symbol"] for s in dedup_hits]
        allowed_hits, lock_hits_id = acquire_dispatch_slot(
            chat_id=vip_channel,
            date_str=cairo["date_str"],
            symbols=hit_symbols,
            category="target_hit",
            cooldown_seconds=300,
            force_bypass=force_dispatch
        )
        if allowed_hits:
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
                        f"🛡️ <b>#{s['symbol']}</b> — <b>خروج آمن بتأمين الأرباح / وقف التعادل ({ret_str})</b>\n"
                        f"   • سعر الدخول: <b>{entry_price:.2f} ج.م</b>  ←  الإغلاق: <b>{exit_price:.2f} ج.م</b>\n"
                        f"   • أعلى قمة وصلها السهم: <b>{peak_str}</b> (تم تأمين رأس المال بالكامل)"
                    )
                else:
                    runner_exit = str(s.get("exit_mode") or "") == "runner"
                    headline = (
                        "إنهاء مطاردة الترند بربح 🏁"
                        if runner_exit
                        else "تحقق الهدف الأول بنجاح! 🎉"
                    )
                    hit_lines.append(
                        f"✅ <b>#{s['symbol']}</b> — <b>{headline}</b>\n"
                        f"   • سعر الدخول: <b>{entry_price:.2f} ج.م</b>  ←  الإغلاق: <b>{exit_price:.2f} ج.م</b>\n"
                        f"   • العائد المحقق: <b>{ret_str}</b>  (أعلى قمة: <b>{peak_str}</b>)"
                    )
            hit_lines.append("━━━━━━━━━━━━━━━━━━━━")
            hit_lines.append("💡 <i>إدارة المحفظة: متابعة المستهدفات الفنية وتأمين نقطة الدخول سر استدامة النمو.</i>")
            hit_lines.append("📲 <a href=\"https://egxbots.com/scanner/backtests?tab=fast_scanner\">عرض الشارت التفاعلي للإشارات المغلقة بلوحة الرصد اللحظي</a>")
            sent_hits_res = send_telegram_alert(vip_channel, "\n".join(hit_lines), push_service_type="scanner_alert_exit")
            if sent_hits_res:
                confirm_dispatch_slot(lock_hits_id, _message_id_of(sent_hits_res))
            else:
                release_dispatch_slot(lock_hits_id)
        else:
            logger.info(f"[SCANNER_PY] Target hit Telegram dispatch skipped by Supabase lock (symbols={hit_symbols})")

        # Social Proof for Free Channel (full targets only, never breakeven stops)
        winning_hits = [
            s for s in dedup_hits
            if float(s.get("return_pct", 0.0)) > 0 and not s.get("is_breakeven")
        ]
        if winning_hits and free_channel:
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
                    f"✅ <b>#{s['symbol']}</b> — <b>حقق المستهدف الفني بنجاح! 🎉</b>\n"
                    f"   • سعر رصد الإشارة: <b>{entry_price:.2f} ج.م</b>\n"
                    f"   • سعر الإغلاق / المستهدف: <b>{exit_price:.2f} ج.م</b>\n"
                    f"   • <b>صافي العائد المحقق: {ret_str}</b> 📈 (أعلى قمة وصلها: <b>{peak_str}</b>)"
                )
            from api.payment_common import format_pro_cta_sentence

            free_lines.append("━━━━━━━━━━━━━━━━━━━━")
            free_lines.append("⚡ <i>تم رصد هذه الإشارة الفنية الخوارزمية لحظياً لمشتركي VIP وقت انطلاق السهم بمستويات الرصد والوقف المحسوبة آلياً.</i>\n")
            free_lines.append(format_pro_cta_sentence(is_html=True))
            free_lines.append("👉 <b>اشترك الآن وفعل اشتراكك الفوري:</b> https://egxbots.com/pricing")
            send_telegram_alert(free_channel, "\n".join(free_lines), push_service_type="scanner_alert_exit")

    if dedup_stops:
        stop_symbols = [s["symbol"] for s in dedup_stops]
        allowed_stops, lock_stops_id = acquire_dispatch_slot(
            chat_id=vip_channel,
            date_str=cairo["date_str"],
            symbols=stop_symbols,
            category="stop_loss",
            cooldown_seconds=300,
            force_bypass=force_dispatch
        )
        if allowed_stops:
            sl_lines = [
                "🛡️ <b>تقرير إدارة المخاطر وحماية السيولة — EGX BOTS VIP</b>",
                "━━━━━━━━━━━━━━━━━━━━",
            ]
            for s in dedup_stops:
                ret_str = f"{s['return_pct']:.1f}%"
                exit_price = float(s.get("exit_price") or s.get("stop_loss", 0.0))
                entry_price = float(s.get("entry_price", 0.0))
                sl_lines.append(
                    f"🛑 <b>#{s['symbol']}</b> — <b>تفعيل وقف الخسارة الصارم</b>\n"
                    f"   • سعر الرصد: <b>{entry_price:.2f} ج.م</b>  ←  الإغلاق: <b>{exit_price:.2f} ج.م</b>\n"
                    f"   • صافي التراجع المحدود: <b>{ret_str}</b> (تحرير السيولة لفرصة أقوى)"
                )
            sl_lines.append("━━━━━━━━━━━━━━━━━━━━")
            sl_lines.append("⚖️ <i>قاعدة ذهبية: قطع الخسارة مبكراً عند -2.5% / -3.0% يحمي المحفظة من أي تصحيح عنيف.</i>")
            sl_lines.append("📲 <a href=\"https://egxbots.com/scanner/backtests?tab=fast_scanner\">مراجعة سجل الإشارات والشارت اللحظي بلوحة الرصد</a>")
            sent_stops_res = send_telegram_alert(vip_channel, "\n".join(sl_lines), push_service_type="scanner_alert_exit")
            if sent_stops_res:
                confirm_dispatch_slot(lock_stops_id, _message_id_of(sent_stops_res))
            else:
                release_dispatch_slot(lock_stops_id)
        else:
            logger.info(f"[SCANNER_PY] Stop loss Telegram dispatch skipped by Supabase lock (symbols={stop_symbols})")

    # Deduplicate active & closed signals
    active_by_sym = {s["symbol"]: s for s in still_active_signals}
    final_active = list(active_by_sym.values())[:40]

    closed_dedup: Dict[str, Dict[str, Any]] = {}
    for c in current_closed:
        key = f"{c.get('symbol')}_{c.get('exit_date')}_{c.get('scanner_type')}"
        if key not in closed_dedup:
            closed_dedup[key] = c
    final_closed = list(closed_dedup.values())[:1000]

    # Calculate Signals KPIs
    signals_kpis = compute_scanner_signals_kpis(final_closed, final_active)

    # Dispatch Fresh Signal Alerts to VIP
    alerts_dispatched = 0
    total_candidates = len(final_vol) + len(final_bo) + len(final_os)


    if total_candidates > 0 or force_dispatch:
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
            f"📊 <b>حالة السوق:</b> {regime_badge}",
            f"📈 الصاعد: <b>{positive_stocks}</b>  |  📉 الهابط: <b>{negative_stocks}</b>  |  ⚪ الثابت: <b>{neutral_stocks}</b>",
            f"🕒 <b>مصدر السعر:</b> TradingView — متأخر ~{delay_minutes} دقيقة"
            + (f" (آخر تحديث {price_as_of_txt} بتوقيت القاهرة)" if price_as_of_txt else ""),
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
                    f"   📊 حجم التداول: <b>{s['r_vol']:.1f}x</b> الضعف عن المتوسط\n"
                    f"   🎯 الهدف الأول: <b>{p['target_1']:.2f} ج.م</b> (+{p['target_1_pct']:.1f}%)\n"
                    f"   🚀 الهدف الممتد: <b>{p['target_2']:.2f} ج.م</b> (+{p['target_2_pct']:.1f}%)\n"
                    f"   🛑 وقف الخسارة: <b>{p['stop_loss']:.2f} ج.م</b> (-{p['stop_loss_pct']:.1f}%)"
                )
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
                    f"   📊 سيولة الاختراق: <b>{b['r_vol']:.1f}x</b>\n"
                    f"   🎯 الهدف الأول: <b>{p['target_1']:.2f} ج.م</b> (+{p['target_1_pct']:.1f}%)\n"
                    f"   🚀 الهدف الممتد: <b>{p['target_2']:.2f} ج.م</b> (+{p['target_2_pct']:.1f}%)\n"
                    f"   🛑 وقف الخسارة: <b>{p['stop_loss']:.2f} ج.م</b> (-{p['stop_loss_pct']:.1f}%)"
                )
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

        batch_symbols = [s["symbol"] for s in final_vol + final_bo + final_os]
        allowed_batch, lock_batch_id = acquire_dispatch_slot(
            chat_id=vip_channel,
            date_str=cairo["date_str"],
            symbols=batch_symbols,
            category="intraday_scan",
            cooldown_seconds=300,
            force_bypass=force_dispatch
        )
        if allowed_batch:
            text = "\n".join(lines)
            sent_batch_res = send_telegram_alert(vip_channel, text)
            if sent_batch_res:
                alerts_dispatched = 1
                batch_msg_id = _message_id_of(sent_batch_res)
                confirm_dispatch_slot(lock_batch_id, batch_msg_id)
                delivered_at = datetime.now(timezone.utc).isoformat()
                batch_norm = {_norm_scanner_symbol(b) for b in batch_symbols}
                for s in still_active_signals:
                    if (
                        s.get("entry_date") == cairo["date_str"]
                        and _norm_scanner_symbol(s.get("symbol")) in batch_norm
                    ):
                        # Only signals that actually reached the channel count in KPIs.
                        s["delivered"] = True
                        s["delivered_at"] = delivered_at
                        if batch_msg_id:
                            s["delivered_message_id"] = batch_msg_id
                for s in final_vol + final_bo + final_os:
                    sym = s["symbol"]
                    sent_keys.add(f"{sym}:volume_surge")
                    sent_keys.add(f"{sym}:breakout")
                    sent_keys.add(f"{sym}:rsi_oversold")
            else:
                release_dispatch_slot(lock_batch_id)
                logger.warning("[SCANNER_PY] VIP alert dispatch failed; signals NOT marked as sent so next scan will retry.")
        else:
            logger.info(f"[SCANNER_PY] Intraday radar dispatch skipped by Supabase lock (symbols={batch_symbols})")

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
        "effective_as_of_date": effective_as_of_date,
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
        "triggered_by": "Python Native Scheduler",
        "stage_results": stage_results,
    }

    past_history = config.get("history") or []
    config["history"] = [history_entry] + past_history[:99]
    config["active_signals"] = final_active
    config["closed_signals"] = final_closed
    config["signals_kpis"] = signals_kpis

    supabase_upsert("bot_states", {
        "bot_id": BOT_STATE_KEY,
        "state": config,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }, on_conflict="bot_id")

    return {
        "ok": True,
        "alerts_dispatched": alerts_dispatched,
        "duration_ms": duration_ms,
        "data_source": data_source,
        "provider": TV_PROVIDER,
        "update_mode": live_meta.get("update_mode"),
        "data_delay_seconds": data_delay_seconds,
        "price_as_of": price_as_of,
        "live_overlay_count": live_overlay_count,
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
