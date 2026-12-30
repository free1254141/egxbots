import asyncio
import json
import logging
import os
import threading
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any, Optional

import requests
from dotenv import load_dotenv

_base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(_base_dir, ".env"))
load_dotenv(os.path.join(_base_dir, "web", ".env.local"), override=True)

from api.web_origin import get_web_origin

# Configure logging
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)
logger = logging.getLogger(__name__)

logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("telegram").setLevel(logging.WARNING)


def _telegram_trial_expiry(db, uid, chat_id):
    """One activation attempt. A wrapped/lost RPC result must not trigger another write."""
    import ast

    def timestamp(value):
        if not isinstance(value, str):
            return None
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else None
        except ValueError:
            return None

    attempted = datetime.now(timezone.utc)
    try:
        result = db.rpc("start_pro_trial", {
            "p_user_id": uid, "p_canonical_email": None, "p_ip_hash": None,
            "p_device_hash": None, "p_telegram_chat_id": str(chat_id),
        }).execute().data
    except Exception as exc:
        result = exc.args[0] if exc.args else None
        logger.warning("Telegram trial RPC response interrupted (%s)", type(exc).__name__)
    if isinstance(result, str) and len(result) <= 4096:
        try:
            result = json.loads(result)
        except ValueError:
            try:
                result = ast.literal_eval(result)
            except (SyntaxError, ValueError, RecursionError):
                result = None
    if isinstance(result, dict) and result.get("success") is False:
        return None
    expiry = timestamp(result.get("expires_at")) if isinstance(result, dict) and result.get("success") is True else None
    source = "telegram_auto_trial"
    if not expiry or expiry <= datetime.now(timezone.utc):
        # Require a new, active trial for this owner. Do not attribute a concurrent
        # web activation to a Telegram click when the response was ambiguous.
        rows = (db.table("subscription_trials").select("started_at,expires_at")
                .eq("user_id", uid).gte("started_at", attempted.isoformat()).limit(1).execute().data or [])
        started = timestamp(rows[0].get("started_at")) if rows else None
        expiry = timestamp(rows[0].get("expires_at")) if rows else None
        now = datetime.now(timezone.utc)
        if not started or not expiry or not attempted <= started <= now < expiry:
            logger.warning("Telegram trial activation could not be confirmed")
            return None
        source = "telegram_trial_reconciled"
    try:
        from api.routers.offload_user import invalidate_trial_entitlements
        invalidate_trial_entitlements(uid)
    except Exception as exc:
        logger.warning("Telegram trial cache refresh failed (%s)", type(exc).__name__)
    try:
        db.table("user_activity_events").insert({
            "user_id": uid, "event_name": "trial_started", "path": "/telegram-bot",
            "metadata": {"source": source},
        }).execute()
    except Exception as exc:
        logger.warning("Telegram trial event unavailable (%s)", type(exc).__name__)
    return expiry.isoformat()


class TelegramBot:
    _DIRECT_API = "https://api.telegram.org"
    DEFAULT_CHANNEL_ID = "-1002083067817"
    DEFAULT_THREAD_ID = 153
    # Optional historical VIP target used only for explicit direct sends.
    # Public messages are not mirrored into it.
    VIP_CHANNEL_ID = (os.getenv("TELEGRAM_VIP_CHANNEL_ID") or "-1003906516349").strip()
    LEGACY_BAD_CHAT_IDS = {"8805346788"}
    MAX_MESSAGE_LENGTH = 3900

    @property
    def API(self) -> str:
        relay = os.getenv("TELEGRAM_RELAY_URL", "").strip().rstrip("/")
        # Only use relay if it points to an external non-Telegram service
        if relay and "telegram.org" not in relay:
            return relay
        return self._DIRECT_API

    def __init__(self, token: str, bot_instance=None):
        self.token = token
        self.bot_instance = bot_instance
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self.thread: Optional[threading.Thread] = None
        self.chat_id: Optional[Any] = None
        self.bot_username: Optional[str] = None
        self._ready = False
        # Keep public-channel traffic isolated from subscriber traffic. A blocked
        # subscriber must never hold a channel announcement behind it.
        self._channel_queue: deque = deque(maxlen=200)
        self._queue: deque = deque(maxlen=200)  # subscriber/interactive queue
        self._net_ok = False  # last-known network status
        self._polling = False  # True when using long-polling
        self._poll_offset = 0  # getUpdates offset
        # Synchronous recommendation sends expose Telegram acknowledgements so
        # lifecycle events can retain the exact posts created in each channel.
        self._delivery_context = threading.local()
        self._load_chat_id()

    # ── helpers ──────────────────────────────────────────────────────

    def _load_chat_id(self):
        if self.bot_instance and getattr(
            self.bot_instance.config, "telegram_chat_id", None
        ):
            self.chat_id = self.bot_instance.config.telegram_chat_id
            self._log(f"Loaded chat_id from bot config: {self.chat_id}")
        else:
            env_chat_id = os.getenv("TELEGRAM_CHAT_ID")
            if env_chat_id:
                try:
                    self.chat_id = self._normalize_chat_target(env_chat_id)
                    self._log(f"Loaded chat_id from environment: {self.chat_id}")
                except Exception:
                    pass
            if not self.chat_id:
                self.chat_id = self.DEFAULT_CHANNEL_ID
                self._log(f"Loaded default fallback chat_id: {self.chat_id}")

        if str(self.chat_id).strip() in self.LEGACY_BAD_CHAT_IDS:
            self.chat_id = self.DEFAULT_CHANNEL_ID
            self._log(f"Replaced legacy bad chat_id with default channel: {self.chat_id}")

    def _normalize_chat_target(self, target: Any) -> Any:
        target_str = str(target).strip()
        if not target_str or target_str.startswith("@") or "_" in target_str:
            return target_str
        return int(float(target_str))

    def _build_send_payload(self, text: str, chat_id: Any, message_thread_id: Optional[int] = None) -> Optional[dict]:
        target_str = str(chat_id).strip()
        local_thread_id = message_thread_id

        if target_str in self.LEGACY_BAD_CHAT_IDS:
            target_str = self.DEFAULT_CHANNEL_ID

        if not target_str.startswith("@") and "_" in target_str:
            chat_part, thread_part = target_str.split("_", 1)
            target_str = chat_part
            try:
                local_thread_id = int(float(thread_part))
            except ValueError:
                pass

        if target_str == self.DEFAULT_CHANNEL_ID and local_thread_id is None:
            local_thread_id = self.DEFAULT_THREAD_ID

        payload = {"text": text}
        if local_thread_id is not None:
            payload["message_thread_id"] = local_thread_id

        if target_str.startswith("@"):
            payload["chat_id"] = target_str
            return payload

        try:
            payload["chat_id"] = int(float(target_str))
            return payload
        except ValueError:
            self._log(f"Invalid target chat ID: {chat_id}")
            return None

    def _channel_root(self, target: Any) -> str:
        """Return the bare chat ID of a target, stripping any topic suffix."""
        target_str = str(target).strip()
        if "_" in target_str:
            target_str = target_str.split("_", 1)[0]
        if target_str in self.LEGACY_BAD_CHAT_IDS:
            target_str = self.DEFAULT_CHANNEL_ID
        return target_str

    def _is_public_channel_target(self, target: Any) -> bool:
        target_str = self._channel_root(target)
        if target_str == self.DEFAULT_CHANNEL_ID:
            return True
        return bool(self.VIP_CHANNEL_ID) and target_str == self.VIP_CHANNEL_ID

    def _vip_mirror_enabled(self) -> bool:
        """Mirroring is on only when a valid VIP channel is configured."""
        vip = self.VIP_CHANNEL_ID
        return bool(vip) and vip not in self.LEGACY_BAD_CHAT_IDS and vip != self.DEFAULT_CHANNEL_ID

    def _append_vip_mirror(self, targets: list) -> list:
        """Do not mirror free-channel messages into the paid VIP channel.

        VIP delivery is explicit and must be authorized by the subscription
        flow; copying the public target would bypass that entitlement.
        """
        return targets

    def _split_message(self, text: str) -> list[str]:
        """Split long Telegram messages without cutting a line in half."""
        if len(text) <= self.MAX_MESSAGE_LENGTH:
            return [text]
        chunks: list[str] = []
        remaining = text
        while len(remaining) > self.MAX_MESSAGE_LENGTH:
            cut = remaining.rfind("\n", 0, self.MAX_MESSAGE_LENGTH)
            if cut < 1000:
                cut = self.MAX_MESSAGE_LENGTH
            chunks.append(remaining[:cut].rstrip())
            remaining = remaining[cut:].lstrip("\n")
        if remaining:
            chunks.append(remaining)
        return chunks

    def _mark_blocked_target(self, target: Any) -> None:
        """Best-effort removal of a Telegram chat that blocked the bot."""
        if self._is_public_channel_target(target):
            return
        try:
            from api.stock_ai import supabase
            if supabase:
                supabase.table("profiles").update({"telegram_chat_id": None}).eq(
                    "telegram_chat_id", str(target)
                ).execute()
                self._log(f"Disabled blocked subscriber target {target}")
        except Exception as exc:
            self._log(f"Could not disable blocked subscriber target {target}: {exc}")

    def _save_chat_id(self, chat_id: int):
        self.chat_id = chat_id
        if self.bot_instance:
            self.bot_instance.config.telegram_chat_id = chat_id
            try:
                from api.live_bot import bot_manager

                bot_manager.save_bots()
            except Exception:
                pass
            self._log(f"Saved chat_id: {chat_id}")

    def _log(self, msg: str):
        try:
            print(f"[TELEGRAM] {msg}")
        except UnicodeEncodeError:
            try:
                print(
                    f"[TELEGRAM] {msg.encode('utf-8', errors='replace').decode('ascii', errors='ignore')}"
                )
            except Exception:
                pass

    def _call_api(self, method: str, payload: dict = None, timeout: int = 30) -> dict:
        """Single Telegram Bot API call — via relay or direct. No retries, fast fail."""
        if os.getenv("PYTEST_CURRENT_TEST") or os.getenv("TESTING") == "true" or os.getenv("TELEGRAM_TEST_MODE") == "true":
            fake_id = 999999
            if method == "sendMessage":
                return {
                    "ok": True,
                    "result": {
                        "message_id": fake_id,
                        "chat": {"id": (payload or {}).get("chat_id", 0)},
                        "text": (payload or {}).get("text", ""),
                    },
                }
            return {"ok": True, "result": {"test_mock": True}}

        api_base = self.API
        is_relay = "telegram.org" not in api_base

        try:
            # Both direct and relay expect f"{api_base}/bot{token}/{method}"
            # where the relay acts as a path-based HTTP proxy.
            url = f"{api_base.rstrip('/')}/bot{self.token}/{method}"
            resp = requests.post(url, json=payload or {}, timeout=timeout)

            data = resp.json()
            if not data.get("ok") and "description" not in data:
                data["description"] = f"HTTP {resp.status_code} — empty response"
            return data
        except requests.exceptions.Timeout:
            return {"ok": False, "description": f"Timeout after {timeout}s"}
        except requests.exceptions.ConnectionError as e:
            return {"ok": False, "description": f"ConnectionError: {e}"}
        except json.JSONDecodeError:
            return {"ok": False, "description": "Non-JSON response"}
        except Exception as e:
            return {"ok": False, "description": str(e)}

    # ── DNS fix ──────────────────────────────────────────────────────

    def _fix_telegram_dns(self):
        import socket
        import urllib.request

        def _doh(hostname):
            for api_url in [
                f"https://cloudflare-dns.com/dns-query?name={hostname}&type=A",
                f"https://dns.google/resolve?name={hostname}&type=A",
            ]:
                try:
                    req = urllib.request.Request(
                        api_url, headers={"Accept": "application/dns-json"}
                    )
                    with urllib.request.urlopen(req, timeout=10) as resp:
                        data = json.loads(resp.read().decode())
                        for ans in data.get("Answer", []):
                            if ans.get("type") == 1:
                                return ans["data"]
                except Exception:
                    pass
            return None

        try:
            socket.gethostbyname("api.telegram.org")
            self._log("DNS OK for api.telegram.org")
        except Exception:
            self._log("Local DNS failed — trying DoH...")
            ip = _doh("api.telegram.org")
            if ip:
                self._log(f"DoH resolved -> {ip}")
                try:
                    with open("/etc/hosts", "r") as f:
                        if "api.telegram.org" not in f.read():
                            with open("/etc/hosts", "a") as fw:
                                fw.write(f"\n{ip} api.telegram.org\n")
                            self._log(f"Wrote to /etc/hosts: {ip} api.telegram.org")
                except Exception as e:
                    self._log(f"/etc/hosts write failed: {e}")

    # ── outbound messaging (queued) ──────────────────────────────────

    def send_notification(
        self,
        message: str,
        chat_id: Optional[Any] = None,
        message_thread_id: Optional[int] = None,
        wait_for_delivery: bool = False,
        retry_failed: bool = True,
        mirror_to_vip: bool = False,
        parse_mode: Optional[str] = None,
    ) -> bool:
        """Send immediately when requested, otherwise enqueue for background delivery.

        Returns ``True`` only when the request was accepted by Telegram in
        synchronous mode, or when all message chunks were queued successfully.
        """
        self._delivery_context.receipts = []
        self._delivery_context.last_error = None
        targets = []
        if chat_id:
            primary = str(chat_id).strip()
            if primary:
                targets.append(primary)
        else:
            # 1. Global chat_id (admin channel)
            if self.bot_instance and getattr(
                self.bot_instance.config, "telegram_chat_id", None
            ):
                self.chat_id = self.bot_instance.config.telegram_chat_id
            if self.chat_id:
                fallback = str(self.chat_id).strip()
                if fallback:
                    targets.append(fallback)

        # 2. Subscribers chat IDs (Now handled dynamically with custom TP/SL inside live_bot.py)
        # We only send the central admin-formatted logs/notifications to the admin chat
        pass

        # Mirror free-channel deliveries to the VIP channel (appended last).
        if mirror_to_vip:
            targets = self._append_vip_mirror(targets)

        # Send to all unique target chat IDs
        if not targets or not self.token:
            self._log("Cannot send: no targets or token.")
            return False

        queued = 0
        queue = self._channel_queue if any(self._is_public_channel_target(t) for t in targets) else self._queue
        vip_mirror = self.VIP_CHANNEL_ID if self._vip_mirror_enabled() else None
        for target in targets:
            is_mirror = bool(vip_mirror and target == vip_mirror)
            payload = self._build_send_payload(message, target, message_thread_id)
            if payload:
                # Automatically choose HTML when message contains HTML tags (e.g. <b>, <i>, <a>),
                # otherwise default to Markdown.
                if parse_mode:
                    target_mode = parse_mode
                elif any(tag in message for tag in ("<b>", "</b>", "<i>", "</i>", "<a ", "<code>", "</code>", "<u>", "</u>", "<s>", "</s>", "<pre>", "</pre>")):
                    target_mode = "HTML"
                else:
                    target_mode = "Markdown"

                payload["parse_mode"] = target_mode
                chunks = self._split_message(message)
                for chunk_index, chunk in enumerate(chunks):
                    chunk_payload = dict(payload)
                    chunk_payload["text"] = chunk
                    if wait_for_delivery:
                        result = self._call_api("sendMessage", chunk_payload)
                        if not result.get("ok"):
                            desc = str(result.get("description", "")).lower()
                            if ("can't parse" in desc or "parse_mode" in desc or "entities" in desc) and chunk_payload.get("parse_mode"):
                                plain_payload = dict(chunk_payload)
                                is_html = (chunk_payload.get("parse_mode") == "HTML")
                                plain_payload.pop("parse_mode", None)
                                if is_html:
                                    import re as _re
                                    plain_payload["text"] = _re.sub(r"<[^>]+>", "", str(plain_payload.get("text", "")))
                                else:
                                    plain_payload["text"] = (
                                        str(plain_payload.get("text", ""))
                                        .replace("*", "")
                                        .replace("`", "")
                                        .replace("_", "")
                                        .replace("[", "")
                                        .replace("]", "")
                                    )
                                result = self._call_api("sendMessage", plain_payload)
                        if not result.get("ok"):
                            self._delivery_context.last_error = dict(result) if isinstance(result, dict) else {"description": str(result)}
                            desc = str(result.get("description", "")).lower()
                            if is_mirror:
                                # A VIP mirror failure must never fail the main
                                # channel delivery — log it and keep going.
                                self._log(
                                    f"VIP mirror delivery failed for {target}: {result.get('description', result)}"
                                )
                                break
                            if "forbidden" in desc or result.get("error_code") in {400, 403}:
                                self._mark_blocked_target(target)
                            elif retry_failed:
                                # Preserve the failed chunk and every chunk
                                # after it for the background retry worker.
                                # This prevents a transient timeout in a long
                                # announcement from losing its tail.
                                for remaining_chunk in chunks[chunk_index:]:
                                    retry_payload = dict(payload)
                                    retry_payload["text"] = remaining_chunk
                                    queue.append(retry_payload)
                            self._log(f"Immediate delivery failed for {target}: {result.get('description', result)}")
                            return False
                        self._record_delivery_receipt(result, chunk_payload)
                    else:
                        queue.append(chunk_payload)
                    queued += 1
        self._log(
            f"{'Delivered' if wait_for_delivery else 'Queued'} notification to {queued} message(s) ({len(self._channel_queue) + len(self._queue)} queued)"
        )
        return queued > 0

    def _record_delivery_receipt(self, result: dict, payload: dict) -> None:
        message = result.get("result") if isinstance(result, dict) else None
        message_id = message.get("message_id") if isinstance(message, dict) else None
        if type(message_id) is not int or message_id <= 0:
            return
        receipt = {
            "chat_id": payload.get("chat_id"),
            "message_id": message_id,
        }
        if type(message.get("date")) is int and message["date"] > 0:
            receipt["message_date"] = message["date"]  # Telegram UTC epoch seconds
        if payload.get("message_thread_id") is not None:
            receipt["message_thread_id"] = payload.get("message_thread_id")
        receipts = getattr(self._delivery_context, "receipts", None)
        if receipts is None:
            receipts = []
            self._delivery_context.receipts = receipts
        receipts.append(receipt)

    def get_last_delivery_receipts(self) -> list[dict]:
        """Return a defensive copy of acknowledgements from the latest sync send."""
        return [
            dict(receipt)
            for receipt in getattr(self._delivery_context, "receipts", [])
        ]

    def get_last_delivery_error(self) -> Optional[dict]:
        """Return the last Telegram API error from a synchronous send attempt."""
        err = getattr(self._delivery_context, "last_error", None)
        return dict(err) if isinstance(err, dict) else None

    def send_message_with_keyboard(
        self,
        text: str,
        chat_id: Any,
        buttons: list[list[dict]],
        parse_mode: str = None,  # Changed default to None to avoid formatting issues
        message_thread_id: Optional[int] = None
    ):
        """Queue a message with an inline keyboard markup for delivery.

        Args:
            text: The message content.
            chat_id: Telegram chat ID (integer) or channel username (e.g. '@egxbots_channel').
                     Can also be a composite ID like '-1002083067817_153' representing chat_id and message_thread_id.
            buttons: A list of rows, where each row is a list of button dicts.
                     Example: [[{"text": "Open Web", "url": "https://egxbots.com"}]]
            parse_mode: Markdown or HTML parsing mode (None for plain text).
            message_thread_id: Optional message thread/topic ID for forum/supergroups.
        """
        payload = self._build_send_payload(text, chat_id, message_thread_id)
        if not payload:
            return
        payload["reply_markup"] = {"inline_keyboard": buttons}
        if parse_mode:
            payload["parse_mode"] = parse_mode

        queue = self._channel_queue if self._is_public_channel_target(chat_id) else self._queue
        queue.append(payload)
        self._log(f"Queued keyboard message to {payload['chat_id']} (thread: {payload.get('message_thread_id')})")

    def _sender_loop(self):
        """Background loop: drain the queue whenever the network is up."""
        self._log("Sender thread started.")
        backoff = 5
        while True:
            if not self._channel_queue and not self._queue:
                time.sleep(1)
                backoff = 5  # reset when idle
                continue

            # Always drain public-channel messages first. Subscriber failures
            # must not delay market announcements.
            active_queue = self._channel_queue if self._channel_queue else self._queue
            payload = active_queue[0]
            retry_count = payload.get("_retry_count", 0) + 1
            payload["_retry_count"] = retry_count

            api_payload = {key: value for key, value in payload.items() if not key.startswith("_")}
            result = self._call_api("sendMessage", api_payload)
            if result.get("ok"):
                active_queue.popleft()
                self._net_ok = True
                backoff = 5
                self._log(f"Sent to {payload.get('chat_id')} ({len(self._channel_queue) + len(self._queue)} left)")
            else:
                desc = str(result.get('description', '')).lower()
                err_code = result.get('error_code')
                
                # Check for formatting failure -> retry as plain text immediately
                if ("can't parse" in desc or "parse_mode" in desc or "entities" in desc) and payload.get("parse_mode"):
                    self._log("Retrying message as plain text fallback...")
                    payload_plain = payload.copy()
                    is_html = (payload_plain.get("parse_mode") == "HTML")
                    payload_plain.pop("parse_mode", None)
                    if "text" in payload_plain:
                        if is_html:
                            import re as _re
                            payload_plain["text"] = _re.sub(r"<[^>]+>", "", str(payload_plain.get("text", "")))
                        else:
                            payload_plain["text"] = payload_plain["text"].replace("*", "").replace("`", "").replace("_", "").replace("[", "").replace("]", "")
                    result_plain = self._call_api("sendMessage", {key: value for key, value in payload_plain.items() if not key.startswith("_")})
                    if result_plain.get("ok"):
                        active_queue.popleft()
                        self._net_ok = True
                        self._log(f"Sent plain text fallback to {payload.get('chat_id')} ({len(self._channel_queue) + len(self._queue)} left)")
                        continue

                # Permanent failure cases or max retries reached (>= 2)
                if retry_count >= 2 or "bad request" in desc or "chat not found" in desc or "forbidden" in desc or err_code == 400:
                    self._log(f"Permanent/max-retry send failure (discarding message after {retry_count} tries): {desc or result}")
                    active_queue.popleft()
                    if "forbidden" in desc or err_code in {400, 403}:
                        self._mark_blocked_target(payload.get("chat_id"))
                    backoff = 5
                else:
                    self._net_ok = False
                    self._log(
                        f"Send failed ({backoff}s backoff, try {retry_count}): {result.get('error', result.get('description', '?'))}"
                    )
                    time.sleep(backoff)
                    backoff = min(backoff * 2, 30)  # max 30s backoff

    # ── long-polling loop ────────────────────────────────────────────

    def _polling_loop(self):
        """Background loop: poll getUpdates when no webhook is configured."""
        self._log("Long-polling started.")
        consecutive_errors = 0
        while self._polling:
            try:
                # Client timeout MUST be longer than the long-poll timeout
                # to avoid racing: Telegram waits up to 30s, we wait up to 35s
                result = self._call_api(
                    "getUpdates",
                    {
                        "offset": self._poll_offset,
                        "timeout": 30,
                        "allowed_updates": ["message", "callback_query"],
                    },
                    timeout=35,
                )
                if result.get("ok"):
                    consecutive_errors = 0
                    updates = result.get("result", [])
                    for update in updates:
                        self._poll_offset = update["update_id"] + 1

                        # ── ANTI-SPAM GUARD: Auto-detect & delete Russian spam / ban bot ──
                        p_msg = update.get("message") or update.get("edited_message")
                        if p_msg:
                            try:
                                from api.telegram_antispam import check_and_handle_spam
                                if check_and_handle_spam(p_msg, self.token):
                                    continue
                            except Exception:
                                pass

                        from api.telegram_vip_chat import is_vip_chat_update, handle_vip_chat_update
                        if is_vip_chat_update(update):
                            handle_vip_chat_update(update, self.token)
                            continue
                        msg = update.get("message", {})
                        chat_id = msg.get("chat", {}).get("id")
                        migrate_to = msg.get("migrate_to_chat_id")
                        if chat_id and migrate_to:
                            try:
                                from api.telegram_b2b import handle_b2b_chat_migration
                                handle_b2b_chat_migration(int(chat_id), int(migrate_to))
                            except Exception:
                                pass
                            continue
                        text = msg.get("text") or msg.get("caption") or ""
                        if chat_id and text:
                            self._dispatch_command(chat_id, text, msg, raw_update=update)
                else:
                    consecutive_errors += 1
                    err = result.get("description", result.get("error", "unknown"))
                    self._log(f"Polling error ({consecutive_errors}): {err}")
                    time.sleep(min(consecutive_errors * 2, 30))
            except Exception as e:
                consecutive_errors += 1
                self._log(f"Polling exception ({consecutive_errors}): {e}")
                time.sleep(min(consecutive_errors * 2, 30))

    # ── webhook update handling ──────────────────────────────────────

    async def handle_webhook_update(self, data: dict):
        """Process incoming update — parse JSON manually, reply via queue."""
        try:
            uid = data.get("update_id", "?")
            self._log(f"Processing update: {uid}")

            # ── ANTI-SPAM GUARD: Auto-detect & delete Russian spam / ban bot ──
            msg = data.get("message") or data.get("edited_message")
            if msg:
                try:
                    from api.telegram_antispam import check_and_handle_spam
                    if check_and_handle_spam(msg, self.token):
                        self._log(f"Anti-spam shield intercepted and handled update: {uid}")
                        return
                except Exception as spam_exc:
                    self._log(f"Anti-spam check error: {spam_exc}")

            from api.telegram_vip_chat import is_vip_chat_update, handle_vip_chat_update
            if is_vip_chat_update(data):
                handle_vip_chat_update(data, self.token)
                self._log(f"Processed VIP chat update: {uid}")
                return

            if data.get("my_chat_member"):
                try:
                    from api.telegram_b2b import handle_b2b_my_chat_member
                    handle_b2b_my_chat_member(self.token, data["my_chat_member"])
                except Exception as mcm_err:
                    self._log(f"B2B my_chat_member error: {mcm_err}")
                return

            msg = data.get("message", {})
            chat_id = msg.get("chat", {}).get("id")
            if not chat_id:
                return

            migrate_to = msg.get("migrate_to_chat_id")
            if migrate_to:
                try:
                    from api.telegram_b2b import handle_b2b_chat_migration
                    handle_b2b_chat_migration(int(chat_id), int(migrate_to))
                except Exception as mig_err:
                    self._log(f"B2B chat migration error: {mig_err}")
                return

            text = msg.get("text") or msg.get("caption") or ""
            self._dispatch_command(chat_id, text, msg, raw_update=data)
            self._log(f"Processed update: {uid}")
        except Exception as e:
            self._log(f"Webhook error: {e}")
            import traceback

            traceback.print_exc()

    def _dispatch_command(self, chat_id: int, text: str, msg: dict = None, raw_update: dict = None):
        """Route text commands or private @egxbots_bot chat messages to the correct handler."""
        from api.telegram_vip_chat import (
            handle_vip_chat_update,
            send_vip_message,
            build_welcome_panel_html,
            build_vip_chat_keyboard,
        )

        is_priv = self._is_private_chat(msg)

        if not is_priv:
            # Fallback anti-spam check
            try:
                from api.telegram_antispam import check_and_handle_spam
                if check_and_handle_spam(msg, self.token):
                    return
            except Exception:
                pass

            # B2B Telegram Group Bot Licensing Handler
            try:
                from api.telegram_b2b import handle_b2b_group_message
                if handle_b2b_group_message(self.token, chat_id, text, msg, raw_update):
                    return
            except Exception as _b2b_err:
                self._log(f"B2B group handler error: {_b2b_err}")

            # STRICT GROUP SILENCE: All group topics outside Topic 1680 (ARTORO) must be 100% silent.
            # Topic 1680 is handled exclusively by is_vip_chat_update before reaching here.
            # Suppress all commands (/daily, /weekly, /help, /start) and any messages in public groups/topics.
            self._log(f"Silently ignored non-private message/command from chat {chat_id}: {text[:35]}")
            return

        # --- Private 1-on-1 Chat with @egxbots_bot ---
        if text.startswith("/start"):
            parts = text.split()
            if len(parts) > 1:
                user_id_param = parts[1].strip()
                if user_id_param.lower().startswith(("activate_", "trial_")):
                    bot_username = (os.getenv("TELEGRAM_BOT_USERNAME") or "egxbots_bot").lstrip("@")
                    group_url = f"https://t.me/{bot_username}?startgroup={user_id_param}&admin=delete_messages+pin_messages"
                    clean_code = user_id_param.split("_", 1)[1] if "_" in user_id_param else user_id_param
                    send_vip_message(
                        bot_token=self.token,
                        chat_id=chat_id,
                        text=(
                            "🏢 <b>ربط رخصة B2B بمجموعتك على تليجرام</b>\n\n"
                            "هذا الرابط مخصص لربط البوت <b>داخل مجموعة/جروب تليجرام</b> وليس في المحادثة الخاصة.\n\n"
                            "👇 اضغط الزر بالأسفل لاختيار مجموعتك ورفع البوت كمشرف، أو انسخ هذا الأمر وأرسله داخل الجروب:\n"
                            f"<code>/activate {clean_code}</code>"
                        ),
                        reply_markup={
                            "inline_keyboard": [
                                [{"text": "🚀 اختيار المجموعة وربط البوت الآن", "url": group_url}],
                                [{"text": "📊 لوحة تحكم B2B", "url": "https://egxbots.com/b2b/dashboard"}],
                            ]
                        },
                    )
                    return
                if user_id_param.lower() not in ("artoro_chat", "artoro", "chat", "vip", "alerts", "start", "connect", "bot", "b2b_portfolio", "portfolio"):
                    self._handle_start_with_user_id(chat_id, user_id_param, msg)
                    send_vip_message(
                        bot_token=self.token,
                        chat_id=chat_id,
                        text=build_welcome_panel_html(is_private=True, chat_id=chat_id),
                        reply_markup=build_vip_chat_keyboard(is_private=True),
                    )
                    return
            if raw_update:
                handle_vip_chat_update(raw_update, self.token)
            else:
                self._handle_start(chat_id)
        elif text.startswith("/help"):
            self._handle_help(chat_id)
        elif raw_update:
            # Any other message/command in private chat (/daily, /weekly, bare tickers, questions)
            # goes straight to ARTORO AI!
            handle_vip_chat_update(raw_update, self.token)

    # ── command handlers ─────────────────────────────────────────────

    def _reply(self, chat_id, text):
        self._queue.appendleft(
            {"chat_id": chat_id, "text": text, "parse_mode": "Markdown"}
        )

    def _is_admin(self, chat_id):
        # 1. Check environment variable TELEGRAM_ADMIN_CHAT_ID
        env_admin = os.getenv("TELEGRAM_ADMIN_CHAT_ID")
        if env_admin and str(chat_id) == str(self._normalize_chat_target(env_admin)):
            return True

        # 2. Check support system registered admin ID
        try:
            from api.support_chat import load_admin_chat_id
            support_admin = load_admin_chat_id()
            if support_admin and str(chat_id) == str(support_admin):
                return True
        except Exception:
            pass

        # 3. Fallback to telegram_chat_id (cleaned of thread suffix)
        admin_chat_id = None
        if self.bot_instance and getattr(
            self.bot_instance.config, "telegram_chat_id", None
        ):
            admin_chat_id = self.bot_instance.config.telegram_chat_id
        if not admin_chat_id:
            admin_chat_id = self.chat_id

        if admin_chat_id:
            admin_chat_str = str(admin_chat_id).strip()
            # Clean of thread suffix if present (e.g. -1002083067817_153 -> -1002083067817)
            if "_" in admin_chat_str:
                admin_chat_str = admin_chat_str.split("_")[0]
            if str(chat_id) == admin_chat_str:
                return True

        return False

    def _is_private_chat(self, msg: dict = None):
        chat = (msg or {}).get("chat", {})
        return chat.get("type") == "private"

    def _handle_start_with_user_id(self, chat_id, user_id_param, msg: dict = None):
        import uuid

        try:
            if not self._is_private_chat(msg):
                self._reply(
                    chat_id,
                    "❌ *لا يمكن ربط الحساب من جروب*\n\n"
                    "افتح محادثة خاصة مع البوت واضغط رابط الربط مرة أخرى\\.\n\n"
                    "❌ *Account linking must be done in a private chat*\n\n"
                    "Please open a direct chat with the bot and use the link again\\.",
                )
                return

            # Validate UUID format
            uid = str(uuid.UUID(user_id_param))
            from api.stock_ai import supabase

            if supabase:
                # Fetch user profile to get display name (avoid .maybe_single() on postgrest 0.16.11)
                profile_res = (
                    supabase.table("profiles")
                    .select("display_name, username")
                    .eq("id", uid)
                    .limit(1)
                    .execute()
                )
                profile_rows = getattr(profile_res, "data", None) or []
                profile = profile_rows[0] if profile_rows else {}
                display_name = (
                    profile.get("display_name") or profile.get("username") or "المستثمر"
                )

                # Check if this Telegram chat ID was already linked/used for bonus on another account
                prior_tg_uid = None
                try:
                    prev_prof = (
                        supabase.table("profiles")
                        .select("id")
                        .eq("telegram_chat_id", str(chat_id))
                        .neq("id", uid)
                        .limit(1)
                        .execute()
                    )
                    if prev_prof and prev_prof.data:
                        prior_tg_uid = prev_prof.data[0].get("id")
                    if not prior_tg_uid:
                        prev_ev = (
                            supabase.table("user_activity_events")
                            .select("user_id")
                            .in_("event_name", ["telegram_linked", "trial_started"])
                            .contains("metadata", {"telegram_chat_id": str(chat_id)})
                            .neq("user_id", uid)
                            .limit(1)
                            .execute()
                        )
                        if prev_ev and prev_ev.data:
                            prior_tg_uid = prev_ev.data[0].get("user_id")
                except Exception as e:
                    self._log(f"Could not check prior telegram_chat_id links: {e}")

                # Unlink any other profiles with this telegram_chat_id (preserving audit trail first)
                try:
                    if prior_tg_uid:
                        supabase.table("user_activity_events").insert({
                            "user_id": prior_tg_uid,
                            "event_name": "telegram_linked",
                            "path": "/telegram-bot",
                            "metadata": {"telegram_chat_id": str(chat_id), "source": "unlink_preserve"},
                        }).execute()
                    supabase.table("profiles").update({"telegram_chat_id": None}).eq("telegram_chat_id", str(chat_id)).neq("id", uid).execute()
                except Exception as e:
                    self._log(f"Could not clear duplicate telegram_chat_id: {e}")

                # Update profiles table with telegram_chat_id (upsert fallback if profile row wasn't provisioned yet)
                res = (
                    supabase.table("profiles")
                    .update({"telegram_chat_id": str(chat_id)})
                    .eq("id", uid)
                    .execute()
                )
                if not getattr(res, "data", None):
                    try:
                        res = (
                            supabase.table("profiles")
                            .upsert({"id": uid, "telegram_chat_id": str(chat_id)}, on_conflict="id")
                            .execute()
                        )
                    except Exception as up_err:
                        self._log(f"Could not upsert missing profile for {uid}: {up_err}")
                if getattr(res, "data", None):
                    # Persist permanent link audit event so unlinking cannot bypass trial/bonus anti-abuse
                    try:
                        supabase.table("user_activity_events").insert({
                            "user_id": uid,
                            "event_name": "telegram_linked",
                            "path": "/telegram-bot",
                            "metadata": {"telegram_chat_id": str(chat_id)},
                        }).execute()
                    except Exception as e:
                        self._log(f"Could not record telegram_linked event: {e}")

                    # Strict 10-message unified lifetime cap across Website + Telegram:
                    # 1. Never grant or retain telegram_link bonus credits.
                    try:
                        supabase.table("chat_bonus_credits").delete().eq("user_id", uid).eq("source", "telegram_link").execute()
                    except Exception as e:
                        self._log(f"Could not revoke telegram_link bonus: {e}")

                    # 2. Carry over any prior unlinked Telegram chat usage into ai_chatbot_limits
                    #    and bind telegram_vip_chat_state.linked_user_id = uid so unlinked + linked
                    #    cannot double-dip (10 unlinked + 10 website).
                    try:
                        tg_uid_int = int(chat_id)
                        st_res = (
                            supabase.table("telegram_vip_chat_state")
                            .select("linked_user_id, daily_count")
                            .eq("telegram_user_id", tg_uid_int)
                            .limit(1)
                            .execute()
                        )
                        st_rows = getattr(st_res, "data", None) or []
                        if st_rows:
                            st_row = st_rows[0]
                            prior_unlinked = int(st_row.get("daily_count") or 0)
                            if not st_row.get("linked_user_id"):
                                if prior_unlinked > 0:
                                    from api.agentic_chat.auth_guard import get_cairo_date_string
                                    today_cairo = get_cairo_date_string()
                                    cur_lim = (
                                        supabase.table("ai_chatbot_limits")
                                        .select("chat_count")
                                        .eq("user_id", uid)
                                        .eq("date", today_cairo)
                                        .limit(1)
                                        .execute()
                                    )
                                    cur_rows = getattr(cur_lim, "data", None) or []
                                    existing_today = int(cur_rows[0].get("chat_count") or 0) if cur_rows else 0
                                    supabase.table("ai_chatbot_limits").upsert(
                                        {
                                            "user_id": uid,
                                            "date": today_cairo,
                                            "chat_count": existing_today + prior_unlinked,
                                        },
                                        on_conflict="user_id,date",
                                    ).execute()
                                supabase.table("telegram_vip_chat_state").update(
                                    {"linked_user_id": uid}
                                ).eq("telegram_user_id", tg_uid_int).execute()
                    except Exception as e:
                        self._log(f"Could not carry over unlinked telegram quota: {e}")

                    # Invalidate in-memory user/quota caches so the unified limit applies immediately
                    try:
                        from api.native_telegram_vip_chat import _USER_RESOLVE_CACHE, _USER_RESOLVE_LOCK
                        with _USER_RESOLVE_LOCK:
                            _USER_RESOLVE_CACHE.pop(int(chat_id), None)
                    except Exception:
                        pass
                    try:
                        from api.routers.offload import _QUOTA_CACHE
                        _QUOTA_CACHE.delete(uid)
                    except Exception:
                        pass
                    try:
                        supabase.table("bot_subscriptions").update(
                            {"telegram_chat_id": str(chat_id)}
                        ).eq("user_id", uid).is_("telegram_chat_id", "null").execute()
                    except Exception as e:
                        self._log(f"Could not sync subscription telegram_chat_id: {e}")

                    # Check if user has active paid/trial subscription (Full Pro, Chat Only, or VIP Only)
                    is_pro = False
                    has_vip = False
                    has_chat = False
                    sub_end = None
                    active_plan_id = ""
                    try:
                        sub_res = (
                            supabase.table("subscriptions")
                            .select("plan_id, status, current_period_end")
                            .eq("user_id", uid)
                            .in_("plan_id", ["pro", "pro_6m", "pro_1y", "lifetime", "pro_lifetime", "chat_only", "vip_only"])
                            .in_("status", ["active", "trialing"])
                            .order("current_period_end", desc=True)
                            .limit(1)
                            .execute()
                        )
                        sub_rows = getattr(sub_res, "data", None) or []
                        if sub_rows:
                            from api.perf_utils import (
                                has_active_chat_pro,
                                has_active_pro_subscription,
                                has_active_vip_telegram,
                            )
                            if has_active_pro_subscription([sub_rows[0]]):
                                sub_end = sub_rows[0].get("current_period_end")
                                active_plan_id = str(sub_rows[0].get("plan_id") or "").lower()
                                is_pro = True
                                has_vip = has_active_vip_telegram([sub_rows[0]])
                                has_chat = has_active_chat_pro([sub_rows[0]])
                    except Exception as e:
                        self._log(f"Error checking user subscription: {e}")

                    plan_label = (
                        "الشات الذكي (AI Chat)"
                        if active_plan_id == "chat_only"
                        else ("رادار تليجرام VIP" if active_plan_id == "vip_only" else "Pro")
                    )
                    # Auto-activate 3-day Pro trial upon Telegram link if user is eligible and hasn't used a trial/paid plan before
                    if not is_pro and not prior_tg_uid:
                        try:
                            prev_trial = supabase.table("subscription_trials").select("user_id").eq("user_id", uid).limit(1).execute()
                            # Telegram is never a rejection reason (2026-12-11): a shared
                            # Telegram account must not block a legitimate trial. Only the
                            # IP guard inside start_pro_trial can refuse activation.
                            prev_ord = supabase.table("local_payment_orders").select("id").eq("user_id", uid).eq("status", "approved").limit(1).execute()
                            prev_fnd = supabase.table("founders_offer_members").select("user_id").eq("user_id", uid).limit(1).execute()
                            if not (prev_trial and prev_trial.data) and not (prev_ord and prev_ord.data) and not (prev_fnd and prev_fnd.data):
                                trial_end = _telegram_trial_expiry(supabase, uid, chat_id)
                                if trial_end:
                                    is_pro = True
                                    has_vip = True
                                    has_chat = True
                                    sub_end = trial_end
                                    plan_label = "تجربة Pro المجانية (3 أيام)"
                        except Exception as auto_trial_err:
                            self._log(f"Auto trial activation on Telegram link skipped: {type(auto_trial_err).__name__}")

                    if is_pro:
                        try:
                            from api.telegram_pro_invites import send_pro_welcome_to_user_telegram
                            sent = send_pro_welcome_to_user_telegram(
                                user_id=uid,
                                plan_name=plan_label,
                                subscription_end=str(sub_end) if sub_end else "",
                                include_vip_invite=has_vip,
                            )
                            if sent and has_vip:
                                try:
                                    recent_order = supabase.table("local_payment_orders").select("id, customer_note").eq("user_id", uid).eq("status", "approved").order("created_at", desc=True).limit(1).execute()
                                    recent_rows = getattr(recent_order, "data", None) or []
                                    if recent_rows:
                                        ord_id = recent_rows[0].get("id")
                                        ord_note = str(recent_rows[0].get("customer_note") or "")
                                        if "tg_welcomed" not in ord_note:
                                            supabase.table("local_payment_orders").update({"customer_note": f"{ord_note} | tg_welcomed".strip(" |")}).eq("id", ord_id).execute()
                                except Exception as mark_err:
                                    self._log(f"Could not record tg_welcomed on order: {mark_err}")
                            if not sent:
                                vip_hint = (
                                    "تابع قناة VIP لمشاهدة التنبيهات الفنية وتصفح الموقع من هنا:\n"
                                    if has_vip
                                    else "استخدم المساعد الذكي هنا أو تصفح حسابك من هنا:\n"
                                )
                                self._reply(
                                    chat_id,
                                    f"🎉 *أهلاً وسهلاً، {display_name}\\!*\n\n"
                                    "✅ *تم ربط حسابك في تليجرام بنجاح\\!*\n"
                                    f"⭐ *باقة {plan_label} مفعّلة ونشطة الآن* 🚀\n\n"
                                    + vip_hint
                                    + "https://egxbots\\.com/profile",
                                )
                        except Exception as e:
                            self._log(f"Error in pro welcome dispatch: {e}")
                            self._reply(chat_id, f"🎉 *أهلاً وسهلاً، {display_name}\\!*\n\n✅ *تم ربط حساب تليجرام بنجاح\\!*")
                    else:
                        self._reply(
                            chat_id,
                            f"🎉 *أهلاً وسهلاً، {display_name}\\!*\n\n"
                            "✅ *تم ربط حساب تليجرام بنجاح\\!*\n\n"
                            "━━━━━━━━━━━━━━━━━━━━\n"
                            "🤖 *EGX Bots* جاهز لإرسال إشارات التداول إليك فور حدوثها\\!\n\n"
                            "📊 *ستتلقى تنبيهات عن:*\n"
                            "• 🟢 إشارات الشراء الجديدة\n"
                            "• 🎯 الوصول للأهداف السعرية\n"
                            "• 🛡️ تفعيل وقف الخسارة\n\n"
                            "━━━━━━━━━━━━━━━━━━━━\n\n"
                            f"🎉 *Welcome, {display_name}\\!*\n\n"
                            "✅ *Telegram successfully linked\\!*\n\n"
                            "Your account is now connected to *EGX Bots*\\. "
                            "You'll receive real\\-time buy signals and risk alerts directly here\\.\n\n"
                            "📌 Use /help to see available commands\\.",
                        )
                else:
                    self._reply(
                        chat_id,
                        "❌ *لم يتم العثور على الحساب*\n\n"
                        "تأكد من استخدام رابط الربط الصحيح من صفحة الإعدادات في الموقع\\.\n\n"
                        "❌ *Account not found*\n\n"
                        "Please use the connection link from your profile settings page\\.",
                    )
            else:
                self._reply(
                    chat_id,
                    "❌ *خطأ في الاتصال بقاعدة البيانات*\n\n"
                    "حاول مرة أخرى بعد قليل\\.\n\n"
                    "❌ *Database connection error*\n\n"
                    "Please try again later\\.",
                )
        except ValueError:
            self._reply(
                chat_id,
                "❌ *رابط التفعيل غير صالح*\n\n"
                "يرجى الدخول إلى صفحة حسابك في الموقع والضغط على زر *تفعيل البوت في الخاص* لربط حسابك تلقائياً\\.\n\n"
                "❌ *Invalid activation link*\n\n"
                "Please click *Activate Bot* from your profile settings on the website\\.",
            )
        except Exception as e:
            self._log(f"Error handling start parameter: {e}")
            self._reply(
                chat_id,
                "❌ *حدث خطأ غير متوقع*\n\n"
                "حاول مرة أخرى\\. إذا استمرت المشكلة، تواصل مع الدعم\\.\n\n"
                "❌ *Unexpected error*\n\n"
                "Please try again\\.",
            )

    def _handle_start(self, chat_id):
        self._reply(
            chat_id,
            "👋 *أهلاً بك في EGX Bots\\!*\n\n"
            "🤖 هذا البوت يرسل إشارات تداول ذكية للبورصة المصرية \\(EGX\\) مدعومة بالذكاء الاصطناعي\\.\n\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "🔗 *لربط حسابك:*\n"
            "اذهب إلى صفحة الإعدادات في الموقع واضغط على زر *CONNECT TELEGRAM BOT*\n\n"
            "━━━━━━━━━━━━━━━━━━━━\n\n"
            "👋 *Welcome to EGX Bots\\!*\n\n"
            "🤖 This bot delivers AI\\-powered trading signals for the Egyptian Exchange \\(EGX\\)\\.\n\n"
            "🔗 *To link your account:*\n"
            "Go to your profile settings on the website and click *CONNECT TELEGRAM BOT*\n\n"
            f"💬 *Your Chat ID:* `{chat_id}`\n"
            "_You can also enter this ID manually in your profile settings\\._",
        )

    def _handle_weekly(self, chat_id):
        # Allow admins or registered profiles
        is_admin = self._is_admin(chat_id)
        is_subscriber = False
        
        from api.stock_ai import supabase
        if supabase:
            try:
                # Check if chat_id matches any registered profile
                res = (
                    supabase.table("profiles")
                    .select("id")
                    .eq("telegram_chat_id", str(chat_id))
                    .execute()
                )
                if res.data:
                    is_subscriber = True
            except Exception as e:
                self._log(f"Error checking subscriber profiles: {e}")
                
        if not is_admin and not is_subscriber:
            self._reply(
                chat_id,
                "❌ *غير مصرح:* هذا الأمر متاح فقط للمشتركين المسجلين في المنصة.\n"
                "يرجى ربط حساب التليجرام الخاص بك أولاً عبر صفحة الإعدادات في الموقع باستخدام /start.\n\n"
                "❌ *Unauthorized:* This command is only available to registered platform users.\n"
                "Please link your Telegram account in the settings page first.",
            )
            return

        try:
            from api.daily_bot_run import generate_weekly_performance_report
            generate_weekly_performance_report(trigger="manual", chat_id=chat_id)
        except Exception as e:
            self._reply(chat_id, f"❌ حدث خطأ أثناء توليد التقرير: {e}")

    def _handle_daily(self, chat_id):
        # Allow admins or registered profiles
        is_admin = self._is_admin(chat_id)
        is_subscriber = False
        
        from api.stock_ai import supabase
        if supabase:
            try:
                # Check if chat_id matches any registered profile
                res = (
                    supabase.table("profiles")
                    .select("id")
                    .eq("telegram_chat_id", str(chat_id))
                    .execute()
                )
                if res.data:
                    is_subscriber = True
            except Exception as e:
                self._log(f"Error checking subscriber profiles: {e}")
                
        if not is_admin and not is_subscriber:
            self._reply(
                chat_id,
                "❌ *غير مصرح:* هذا الأمر متاح فقط للمشتركين المسجلين في المنصة.\n"
                "يرجى ربط حساب التليجرام الخاص بك أولاً عبر صفحة الإعدادات في الموقع باستخدام /start.\n\n"
                "❌ *Unauthorized:* This command is only available to registered platform users.\n"
                "Please link your Telegram account in the settings page first.",
            )
            return

        try:
            import asyncio
            from api.daily_bot_run import generate_daily_recommendations
            from api.recommendation_freshness import load_current_close_quote_evidence
            verified_quotes = load_current_close_quote_evidence(supabase)
            if not verified_quotes:
                self._reply(chat_id, "⌛ لم يكتمل التحقق من أسعار إغلاق جلسة البورصة المصرية. لم تُنشأ توصيات على أسعار غير مؤكدة.")
                return
            
            # Run the async function silently (no status messages sent to Telegram)
            try:
                loop = asyncio.get_event_loop()
                if loop.is_running():
                    import concurrent.futures
                    with concurrent.futures.ThreadPoolExecutor() as executor:
                        future = executor.submit(asyncio.run, generate_daily_recommendations(verified_quotes=verified_quotes))
                        future.result()
                else:
                    asyncio.run(generate_daily_recommendations(verified_quotes=verified_quotes))
            except RuntimeError:
                import concurrent.futures
                with concurrent.futures.ThreadPoolExecutor() as executor:
                    future = executor.submit(asyncio.run, generate_daily_recommendations(verified_quotes=verified_quotes))
                    future.result()
        except Exception as e:
            self._log(f"[/daily] Error generating daily recommendations: {e}")

    def _handle_help(self, chat_id):
        self._reply(
            chat_id,
            "🤖 *مساعد أرتورو الذكي — EGX BOTS*\n\n"
            "يمكنك التحدث معي مباشرةً في هذا الشات الخاص وكتابة أي سؤال عن البورصة المصرية:\n"
            "• اكتب اسم أي سهم لتحليله (مثال: `حلل فوري` أو `COMI`)\n"
            "• اكتب للمقارنة: `قارن بين التجاري الدولي وفوري`\n"
            "• اطلب ملخص السوق: `ملخص السوق وأقوى الأسهم`\n"
            "• اطلب التوصيات: `التوصيات اليومية المفتوحة`\n"
            "• أو اضغط الأزرار بالأسفل لاستخدام الأدوات بضغطة واحدة!\n\n"
            "🔗 /start — إعادة فتح لوحة التحكم الرئيسية",
        )

    # ── bot menu setup ───────────────────────────────────────────────

    def _setup_bot_menu(self):
        """Register bot commands strictly for private chats and clear from group chats."""
        # 1. Clear any commands registered for group chats, administrators, and default/all
        try:
            self._call_api("deleteMyCommands", {"scope": {"type": "all_group_chats"}})
            self._call_api("deleteMyCommands", {"scope": {"type": "all_chat_administrators"}})
            self._call_api("deleteMyCommands", {})
            self._log("Successfully cleared bot commands from all group chats and default scope.")
        except Exception as e:
            self._log(f"Error clearing group commands: {e}")

        # 2. Register commands strictly for private 1-on-1 chats only
        private_commands = [
            {"command": "start", "description": "🤖 بدء محادثة أرتورو / Start ARTORO"},
            {"command": "help", "description": "❓ مساعدة / Help"},
        ]
        self._call_api(
            "setMyCommands",
            {
                "commands": private_commands,
                "scope": {"type": "all_private_chats"},
            },
        )
        self._log(f"Commands registered for private chats only: {[c['command'] for c in private_commands]}")

        # Set menu button — use WebApp if WEB_ORIGIN is set, otherwise default to commands
        web_origin = get_web_origin()
        if web_origin:
            result = self._call_api(
                "setChatMenuButton",
                {
                    "menu_button": {
                        "type": "web_app",
                        "text": "🚀 فتح المنصة",
                        "web_app": {"url": web_origin},
                    }
                },
            )
            if result.get("ok"):
                self._log(f"Menu button set to WebApp: {web_origin} ✅")
            else:
                self._log(
                    f"WebApp menu button failed: {result.get('description', '?')} — falling back to commands"
                )
                self._call_api(
                    "setChatMenuButton", {"menu_button": {"type": "commands"}}
                )
        else:
            # Show the commands list as the menu button (default Telegram behaviour)
            self._call_api("setChatMenuButton", {"menu_button": {"type": "commands"}})
            self._log("Menu button set to commands list (no WEB_ORIGIN configured)")

    # ── lifecycle ────────────────────────────────────────────────────

    def stop(self):
        self._ready = False
        self._polling = False

    def run(self):
        """Background thread: DNS fix → webhook OR polling → idle."""
        try:
            self.loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.loop)
            self._log("Starting Telegram Bot bridge...")
            self._log(f"API endpoint: {self.API}")

            # 1. DNS
            self._fix_telegram_dns()

            # 2. Start the sender thread (drains queue in background)
            sender = threading.Thread(target=self._sender_loop, daemon=True)
            sender.start()

            # 3. Wait for network to stabilise
            self._log("Waiting 5s for network baseline...")
            time.sleep(5)

            # 4. Resolve bot username (retry up to 5 times)
            for _get_me_attempt in range(1, 6):
                me = self._call_api("getMe")
                if me.get("ok") and isinstance(me.get("result"), dict):
                    self.bot_username = me["result"].get("username", "")
                    self._log(f"Bot is @{self.bot_username}")
                    break
                else:
                    err = me.get("description", "no result key")
                    self._log(f"getMe attempt {_get_me_attempt}/5 failed: {err}")
                    time.sleep(5 * _get_me_attempt)
            else:
                self._log("getMe failed after 5 attempts — continuing without bot username")

            webhook_url = os.getenv("WEBHOOK_URL")
            polling_enabled = os.getenv("TELEGRAM_POLLING", "").strip().lower() in {
                "1",
                "true",
                "yes",
                "on",
            }
            if webhook_url:
                # ── WEBHOOK MODE (production) ──
                hook = f"{webhook_url.rstrip('/')}/tg-webhook/{self.token}"
                self._log(f"Setting webhook to: {webhook_url.rstrip('/')}/tg-webhook/<redacted>")
                backoff = 10
                # Cap at 10 attempts — if HF blocks Telegram, run in outbound-only mode
                for attempt in range(1, 11):
                    self._log(f"Webhook attempt {attempt}...")
                    r = self._call_api(
                        "setWebhook",
                        {
                            "url": hook,
                            "allowed_updates": ["message", "callback_query", "chat_member", "my_chat_member"],
                        },
                    )
                    if r.get("ok"):
                        self._log("SUCCESS: Webhook set! ✅")
                        self._setup_bot_menu()
                        self._ready = True
                        self._net_ok = True
                        break
                    else:
                        err_desc = r.get("description", r.get("error", "?"))
                        self._log(f"Webhook failed: {err_desc}  (next in {backoff}s)")
                        time.sleep(backoff)
                        backoff = min(backoff * 1.5, 120)
                else:
                    self._log("Webhook setup failed after 10 attempts — outbound-only mode (sender still active). ✅")
                    self._ready = True
                    self._net_ok = True
            elif polling_enabled:
                # ── LONG-POLLING MODE (explicit opt-in for local development) ──
                self._log(
                    "No WEBHOOK_URL and TELEGRAM_POLLING enabled — starting Long-Polling mode for local dev ✅"
                )
                # Delete any existing webhook first
                self._call_api("deleteWebhook", {"drop_pending_updates": False})
                self._setup_bot_menu()
                self._ready = True
                self._net_ok = True
                self._polling = True
                # Run polling in this thread (blocks)
                self._polling_loop()
                return  # polling_loop runs forever
            else:
                # ── OUTBOUND-ONLY MODE (default when WEBHOOK_URL is unset) ──
                # Must not deleteWebhook or getUpdates here: either would
                # collide with the production webhook and burn API requests.
                self._log(
                    "No WEBHOOK_URL and TELEGRAM_POLLING not enabled — outbound-only mode (sender active, production webhook preserved) ✅"
                )
                self._ready = True
                self._net_ok = True

            # Keep thread alive (webhook mode)
            self.loop.run_forever()
        except Exception as e:
            self._log(f"Fatal: {e}")
        finally:
            self._log("Thread exiting.")

    def start_in_thread(self):
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()


# ── Global bot reference ─────────────────────────────────────────────
_telegram_bot_instance: Optional[TelegramBot] = None


def get_telegram_bot() -> Optional[TelegramBot]:
    """Get the global TelegramBot instance (if initialized), or auto-initialize if token exists in environment."""
    global _telegram_bot_instance
    if _telegram_bot_instance is None:
        token = os.getenv("ARTORO_AI_BOT") or os.getenv("TELEGRAM_BOT_TOKEN")
        if token:
            try:
                live_bot = None
                try:
                    from api.live_bot import bot_instance
                    live_bot = bot_instance
                except Exception:
                    pass
                bridge = TelegramBot(token, live_bot)
                bridge.start_in_thread()
                _telegram_bot_instance = bridge
                print("[TELEGRAM] Auto-initialized Telegram bot bridge for background/daily job operation.")
            except Exception as exc:
                print(f"[TELEGRAM] Failed to auto-initialize Telegram bot bridge: {exc}")
    return _telegram_bot_instance


def start_telegram_bridge(token: str, bot_instance):
    global _telegram_bot_instance
    bridge = TelegramBot(token, bot_instance)
    bridge.start_in_thread()
    _telegram_bot_instance = bridge
    return bridge
