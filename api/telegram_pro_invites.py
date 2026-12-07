"""Pro Telegram VIP invite links and channel membership tracking."""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Set

import requests

from api.stock_ai import _init_supabase, supabase


ACTIVE_PRO_PLAN_IDS = ["pro", "pro_6m", "pro_1y", "lifetime", "vip_only"]
SAUDI_VIP_TELEGRAM_WEB_URL = "https://web.telegram.org/a/#-1004397045436"


def pro_chat_id() -> str:
    return os.getenv("TELEGRAM_PRO_CHAT_ID", "").strip()


def saudi_pro_chat_id() -> str:
    return os.getenv("SAUDI_TELEGRAM_PRO_CHAT_ID", "").strip()


def _bot_token() -> str:
    return os.getenv("SUPPORT_BOT_TOKEN", "").strip()


def _telegram_bases() -> list[str]:
    """Return the relay and official API once each, in preference order."""
    bases: list[str] = []
    for raw in (os.getenv("TELEGRAM_RELAY_URL", "https://api.telegram.org"), "https://api.telegram.org"):
        base = raw.rstrip("/")
        if base and base not in bases:
            bases.append(base)
    return bases


def telegram_api(method: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    token = _bot_token()
    if not token:
        raise RuntimeError("SUPPORT_BOT_TOKEN is not configured")
    try:
        attempts = max(1, min(int(os.getenv("TELEGRAM_INVITE_HTTP_ATTEMPTS", "2")), 3))
    except ValueError:
        attempts = 2
    try:
        connect_timeout = max(1.0, float(os.getenv("TELEGRAM_CONNECT_TIMEOUT_SECONDS", "3")))
        read_timeout = max(1.0, float(os.getenv("TELEGRAM_READ_TIMEOUT_SECONDS", "12")))
    except ValueError:
        connect_timeout, read_timeout = 3.0, 12.0

    last_error: Exception | None = None
    for _ in range(attempts):
        for base in _telegram_bases():
            try:
                response = requests.post(
                    f"{base}/bot{token}/{method}",
                    json=payload,
                    timeout=(connect_timeout, read_timeout),
                )
                data = response.json()
                if data.get("ok"):
                    return data
                last_error = RuntimeError(f"Telegram {method} failed: {data.get('description', 'unknown error')}")
                # A Telegram 4xx is a deterministic configuration/permission
                # error (for example, the bot is not in the VIP channel).
                # Retrying it through another endpoint only delays the user.
                if 400 <= int(data.get("error_code") or 0) < 500:
                    raise last_error
            except Exception as exc:
                if isinstance(exc, RuntimeError) and "Telegram " in str(exc):
                    raise
                last_error = exc
    raise RuntimeError(f"Telegram {method} failed after {attempts} attempt(s): {last_error}") from last_error


def _parse_dt(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def _is_postgrest_no_content(error: Exception) -> bool:
    """Recognize successful/no-row PostgREST responses rejected by old clients."""
    text = str(error).lower()
    code = str(getattr(error, "code", "")).strip()
    return code == "204" or ("missing response" in text and "204" in text)


def _is_missing_invites_table(error: Exception) -> bool:
    """Support a safe transition while the optional invite migration is pending."""
    return str(getattr(error, "code", "")).strip() == "PGRST205" or "pro_telegram_invites" in str(error)


def _execute_write(query: Any) -> Any:
    """Execute a write while accepting HTTP 204 as a successful empty response."""
    try:
        return query.execute()
    except Exception as error:
        if _is_postgrest_no_content(error) or _is_missing_invites_table(error):
            return None
        raise


def create_invite_link(user_id: str, subscription_end: str) -> str:
    chat_id = pro_chat_id()
    if not chat_id:
        return ""
    expires_at = _parse_dt(subscription_end) or datetime.now(timezone.utc)
    now = datetime.now(timezone.utc)
    max_expire = now + timedelta(days=365)
    
    payload: Dict[str, Any] = {
        "chat_id": chat_id,
        "name": f"Pro {user_id[:8]}",
        "member_limit": 1,
    }
    # Only send expire_date if within Telegram's allowed 365-day maximum window
    if now < expires_at <= max_expire:
        payload["expire_date"] = int(expires_at.timestamp())
        
    result = telegram_api("createChatInviteLink", payload)
    return str((result.get("result") or {}).get("invite_link") or "")


def _load_invite_row(user_id: str) -> Optional[Dict[str, Any]]:
    _init_supabase()
    if not supabase:
        return None
    try:
        res = (
            supabase.table("pro_telegram_invites")
            .select("user_id,invite_link,invite_expires_at,vip_telegram_user_id")
            .eq("user_id", user_id)
            .maybe_single()
            .execute()
        )
    except Exception as error:
        # Some deployed postgrest-py versions raise on a legitimate 204 when
        # maybe_single() finds no row. Treat that as "missing", not an outage.
        if _is_postgrest_no_content(error):
            return None
        raise
    return res.data if res else None


def _sync_order_invite(user_id: str, invite_link: str, invite_expires_at: str) -> None:
    if not supabase:
        return
    orders = (
        supabase.table("local_payment_orders")
        .select("id")
        .eq("user_id", user_id)
        .eq("status", "approved")
        .order("created_at", desc=True)
        .limit(1)
        .execute()
        .data
        or []
    )
    if not orders:
        return
    _execute_write(
        supabase.table("local_payment_orders").update(
            {"telegram_invite_link": invite_link, "telegram_invite_expires_at": invite_expires_at}
        ).eq("id", orders[0]["id"])
    )


def save_invite(user_id: str, invite_link: str, invite_expires_at: str) -> Dict[str, Any]:
    _init_supabase()
    if not supabase:
        raise RuntimeError("Supabase is not initialized")
    now = datetime.now(timezone.utc).isoformat()
    row = {
        "user_id": user_id,
        "invite_link": invite_link,
        "invite_expires_at": invite_expires_at,
        "updated_at": now,
    }
    try:
        _execute_write(
            supabase.table("pro_telegram_invites").upsert(row, on_conflict="user_id")
        )
    except Exception as error:
        # local_payment_orders is the durable compatibility store created by
        # the earlier payment migration. Keep issuing a valid user-scoped link
        # until the optional dedicated invite table is applied to production.
        if not _is_missing_invites_table(error):
            raise
    _sync_order_invite(user_id, invite_link, invite_expires_at)
    return row


def ensure_pro_invite(user_id: str, subscription_end: str) -> Dict[str, Any]:
    """Return a valid invite for an active Pro user, creating one if needed."""
    end_dt = _parse_dt(subscription_end)
    now = datetime.now(timezone.utc)
    if not end_dt or end_dt <= now:
        return {"invite_link": "", "invite_expires_at": None}

    existing = _load_invite_row(user_id)
    if existing:
        invite_end = _parse_dt(existing.get("invite_expires_at"))
        link = str(existing.get("invite_link") or "").strip()
        # A link can still be technically valid while belonging to a shorter
        # plan (for example, a 30-day link left after a 180-day renewal).
        # Reuse it only when it covers the complete current subscription.
        if link and invite_end and invite_end > now:
            one_year_ahead = now + timedelta(days=365)
            if end_dt > one_year_ahead or invite_end >= end_dt - timedelta(seconds=60):
                return {
                    "invite_link": link,
                    "invite_expires_at": existing.get("invite_expires_at"),
                }

    invite = create_invite_link(user_id, subscription_end)
    if not invite:
        return {"invite_link": "", "invite_expires_at": None}
    saved = save_invite(user_id, invite, subscription_end)
    return {
        "invite_link": saved["invite_link"],
        "invite_expires_at": saved["invite_expires_at"],
    }


def record_vip_channel_join(telegram_user_id: int, invite_link: Optional[str] = None) -> None:
    """Persist Telegram user id for Pro VIP revocations after channel join."""
    _init_supabase()
    if not supabase or not telegram_user_id:
        return
    tg_id = int(telegram_user_id)
    user_id: Optional[str] = None

    if invite_link:
        by_link = (
            supabase.table("pro_telegram_invites")
            .select("user_id")
            .eq("invite_link", invite_link.strip())
            .maybe_single()
            .execute()
        )
        if by_link and by_link.data:
            user_id = str(by_link.data.get("user_id") or "")
        if not user_id:
            order = (
                supabase.table("local_payment_orders")
                .select("user_id")
                .eq("telegram_invite_link", invite_link.strip())
                .order("created_at", desc=True)
                .limit(1)
                .execute()
                .data
                or []
            )
            if order:
                user_id = str(order[0].get("user_id") or "")

    if not user_id:
        prof = (
            supabase.table("profiles")
            .select("id")
            .eq("telegram_chat_id", str(tg_id))
            .maybe_single()
            .execute()
        )
        if prof and prof.data:
            user_id = str(prof.data.get("id") or "")

    if not user_id:
        return

    sub = (
        supabase.table("subscriptions")
        .select("current_period_end")
        .eq("user_id", user_id)
        .in_("plan_id", ACTIVE_PRO_PLAN_IDS)
        .in_("status", ["active", "trialing"])
        .order("current_period_end", desc=True)
        .limit(1)
        .maybe_single()
        .execute()
    )
    end = _parse_dt((sub.data or {}).get("current_period_end") if sub else None)
    if not end or end <= datetime.now(timezone.utc):
        try:
            trial_res = (
                supabase.table("subscription_trials")
                .select("expires_at")
                .eq("user_id", user_id)
                .order("expires_at", desc=True)
                .limit(1)
                .maybe_single()
                .execute()
            )
            trial_end = _parse_dt((trial_res.data or {}).get("expires_at") if trial_res else None)
            if trial_end and (not end or trial_end > end):
                end = trial_end
        except Exception:
            pass
    existing = _load_invite_row(user_id)
    bound_id = (existing or {}).get("vip_telegram_user_id")
    # A one-member invite can be reused after its first member leaves. Bind it
    # to the first joined Telegram account and reject later sharing.
    unauthorized = not end or end <= datetime.now(timezone.utc)
    if bound_id is not None and int(bound_id) != tg_id:
        unauthorized = True
    if unauthorized:
        try:
            telegram_api("banChatMember", {"chat_id": pro_chat_id(), "user_id": tg_id, "until_date": int(datetime.now(timezone.utc).timestamp()) + 60})
            telegram_api("unbanChatMember", {"chat_id": pro_chat_id(), "user_id": tg_id, "only_if_banned": True})
        except Exception as exc:
            print(f"[TELEGRAM_PRO] failed to remove unauthorized VIP join: {exc}")
        return

    now = datetime.now(timezone.utc).isoformat()
    if existing:
        supabase.table("pro_telegram_invites").update(
            {"vip_telegram_user_id": tg_id, "updated_at": now}
        ).eq("user_id", user_id).execute()
    elif invite_link:
        save_invite(user_id, invite_link.strip(), end.isoformat())
        supabase.table("pro_telegram_invites").update(
            {"vip_telegram_user_id": tg_id, "updated_at": now}
        ).eq("user_id", user_id).execute()

    try:
        supabase.table("profiles").update({"telegram_chat_id": str(tg_id)}).eq("id", user_id).execute()
    except Exception:
        pass


def _expired_pro_subscriptions() -> Dict[str, datetime]:
    _init_supabase()
    if not supabase:
        return {}
    rows = (
        supabase.table("subscriptions")
        .select("user_id,plan_id,status,current_period_end")
        .in_("plan_id", ACTIVE_PRO_PLAN_IDS)
        .execute()
        .data
        or []
    )
    now = datetime.now(timezone.utc)
    latest: Dict[str, datetime] = {}
    entitled: Set[str] = set()
    for row in rows:
        uid = str(row.get("user_id") or "")
        if not uid:
            continue
        plan_id = str(row.get("plan_id") or "").strip().lower()
        end = _parse_dt(row.get("current_period_end")) or datetime.fromtimestamp(0, timezone.utc)
        if uid not in latest or end > latest[uid]:
            latest[uid] = end
        if str(row.get("status") or "").lower() in {"active", "trialing"} and (
            plan_id in {"lifetime", "pro_lifetime"} or end > now
        ):
            entitled.add(uid)

    # Active 3-day Free Trial users live in subscription_trials (and get a VIP invite in pro_telegram_invites).
    # Never classify active trial users as expired!
    try:
        trial_rows = (
            supabase.table("subscription_trials")
            .select("user_id,expires_at")
            .gt("expires_at", now.isoformat())
            .execute()
            .data
            or []
        )
        for tr in trial_rows:
            uid = str(tr.get("user_id") or "")
            if not uid or "expires_at" not in tr:
                continue
            tr_end = _parse_dt(tr.get("expires_at"))
            if tr_end and tr_end > now:
                entitled.add(uid)
    except Exception:
        pass

    # Also catch users who previously received a VIP invite (e.g. had Pro) and later
    # downgraded/switched to chat_only so they no longer appear in ACTIVE_PRO_PLAN_IDS.
    try:
        invite_rows = (
            supabase.table("pro_telegram_invites")
            .select("user_id,invite_expires_at")
            .execute()
            .data
            or []
        )
        for inv in invite_rows:
            uid = str(inv.get("user_id") or "")
            if not uid or uid in entitled or uid in latest:
                continue
            # Ignore mock rows from tests that don't represent pro_telegram_invites
            if "invite_expires_at" not in inv and "vip_telegram_user_id" not in inv:
                continue
            inv_end = _parse_dt(inv.get("invite_expires_at")) or now
            latest[uid] = inv_end
    except Exception:
        pass

    return {uid: end for uid, end in latest.items() if uid not in entitled}


def _expired_pro_user_ids() -> Set[str]:
    return set(_expired_pro_subscriptions())


def sync_expired_subscriptions_status() -> int:
    """Transition any subscription with past current_period_end to 'canceled' in Supabase."""
    _init_supabase()
    if not supabase:
        return 0
    now_iso = datetime.now(timezone.utc).isoformat()
    try:
        res = (
            supabase.table("subscriptions")
            .update({"status": "canceled", "updated_at": now_iso})
            .in_("status", ["active", "trialing"])
            .lt("current_period_end", now_iso)
            .execute()
        )
        updated = len(res.data or [])
        if updated > 0:
            print(f"[SUBSCRIPTIONS] Marked {updated} expired subscription(s) as canceled.")
        return updated
    except Exception as exc:
        print(f"[SUBSCRIPTIONS] Failed to sync expired subscriptions: {exc}")
        return 0


def revoke_expired_pro_members() -> int:
    """Remove users whose Pro/VIP entitlement expired from both EGX & Saudi VIP Telegram chats."""
    sync_expired_subscriptions_status()
    target_chats: list[str] = []
    for cid in (pro_chat_id(), saudi_pro_chat_id()):
        if cid and cid not in target_chats:
            target_chats.append(cid)
    if not target_chats:
        return 0
    expired = _expired_pro_subscriptions()
    if not expired:
        return 0

    telegram_targets: Dict[str, Set[int]] = {uid: set() for uid in expired}
    _init_supabase()
    if not supabase:
        return 0

    profiles = (
        supabase.table("profiles")
        .select("id,telegram_chat_id")
        .in_("id", list(expired))
        .execute()
        .data
        or []
    )
    for profile in profiles:
        raw = str(profile.get("telegram_chat_id") or "").strip()
        if raw.lstrip("-").isdigit():
            telegram_targets[str(profile["id"])].add(int(raw))

    invites = (
        supabase.table("pro_telegram_invites")
        .select("user_id,vip_telegram_user_id")
        .in_("user_id", list(expired))
        .execute()
        .data
        or []
    )
    for row in invites:
        vip_id = row.get("vip_telegram_user_id")
        uid_key = str(row.get("user_id") or "")
        if vip_id is not None and uid_key in telegram_targets:
            telegram_targets[uid_key].add(int(vip_id))

    already_revoked: Dict[tuple[str, int], datetime] = {}
    try:
        markers = (
            supabase.table("pro_telegram_revocations")
            .select("user_id,telegram_user_id,subscription_end")
            .in_("user_id", list(expired))
            .execute()
            .data
            or []
        )
        for row in markers:
            end = _parse_dt(row.get("subscription_end"))
            if end:
                already_revoked[(str(row["user_id"]), int(row["telegram_user_id"]))] = end
    except Exception as exc:
        print(f"[TELEGRAM_PRO] revocation tracking unavailable: {exc}")

    removed = 0
    unreachable_chats: Set[str] = set()
    until = int(datetime.now(timezone.utc).timestamp()) + 60
    for uid, member_ids in telegram_targets.items():
        for member_id in member_ids:
            if already_revoked.get((uid, member_id), datetime.fromtimestamp(0, timezone.utc)) >= expired[uid]:
                continue
            all_succeeded = True
            for chat_id in target_chats:
                if chat_id in unreachable_chats:
                    continue
                try:
                    member = telegram_api("getChatMember", {"chat_id": chat_id, "user_id": member_id})
                    status = str((member.get("result") or {}).get("status") or "")
                    if status not in {"left", "kicked"}:
                        telegram_api(
                            "banChatMember",
                            {"chat_id": chat_id, "user_id": member_id, "until_date": until},
                        )
                        telegram_api(
                            "unbanChatMember",
                            {"chat_id": chat_id, "user_id": member_id, "only_if_banned": True},
                        )
                        removed += 1
                except Exception as exc:
                    err_low = str(exc).lower()
                    if any(tok in err_low for tok in ("member not found", "user not found", "participant_id_invalid")):
                        continue
                    if "chat not found" in err_low and len(target_chats) > 1 and chat_id != pro_chat_id():
                        unreachable_chats.add(chat_id)
                        print(f"[TELEGRAM_PRO] skipping unreachable secondary VIP chat {chat_id}: {exc}")
                        continue
                    all_succeeded = False
                    print(f"[TELEGRAM_PRO] failed to revoke VIP access for {member_id} in {chat_id}: {exc}")
            if all_succeeded:
                try:
                    supabase.table("pro_telegram_revocations").upsert({
                        "user_id": uid,
                        "telegram_user_id": member_id,
                        "subscription_end": expired[uid].isoformat(),
                        "revoked_at": datetime.now(timezone.utc).isoformat(),
                    }, on_conflict="user_id,telegram_user_id").execute()
                except Exception as exc:
                    print(f"[TELEGRAM_PRO] failed to record revocation for {member_id}: {exc}")
    return removed


def handle_chat_member_update(payload: Dict[str, Any]) -> None:
    """Track Pro VIP joins from Telegram chat_member updates."""
    chat_id = pro_chat_id()
    if not chat_id:
        return
    for key in ("chat_member", "my_chat_member"):
        update = payload.get(key)
        if not update:
            continue
        chat = update.get("chat") or {}
        if str(chat.get("id")) != str(chat_id):
            continue
        new_member = update.get("new_chat_member") or {}
        if new_member.get("status") not in {"member", "administrator", "creator"}:
            continue
        member_user = new_member.get("user") or {}
        tg_user_id = member_user.get("id")
        if not tg_user_id:
            continue
        invite_payload = update.get("invite_link") or {}
        invite_link = invite_payload.get("invite_link") if isinstance(invite_payload, dict) else None
        record_vip_channel_join(int(tg_user_id), invite_link)
        return


import os
from datetime import datetime, timezone
import requests

def send_pro_welcome_to_user_telegram(
    user_id: str,
    invite_link: str = "",
    plan_name: str = "Pro",
    subscription_end: str = "",
    include_vip_invite: bool = True,
) -> bool:
    """Send a compliant Pro/plan welcome message directly to the user's Telegram if linked."""
    from api.stock_ai import _init_supabase, supabase
    _init_supabase()
    if not supabase:
        return False
    try:
        profile = (
            supabase.table("profiles")
            .select("telegram_chat_id, display_name, username")
            .eq("id", user_id)
            .maybe_single()
            .execute()
        )
        if not profile or not profile.data:
            return False
        tg_id_raw = profile.data.get("telegram_chat_id")
        if not tg_id_raw:
            return False
        try:
            tg_id = int(str(tg_id_raw).strip())
        except (ValueError, TypeError):
            return False

        import html
        raw_name = profile.data.get("display_name") or profile.data.get("username") or "المستثمر"
        display_name = html.escape(str(raw_name))

        if include_vip_invite and not invite_link:
            invite = ensure_pro_invite(user_id, subscription_end or datetime.now(timezone.utc).isoformat())
            invite_link = str((invite or {}).get("invite_link") or "").strip()

        is_trial_plan = ("تجربة" in plan_name) or ("trial" in plan_name.lower())
        buttons = []
        if include_vip_invite and invite_link:
            buttons.append([{"text": "💎 الانضمام لقناة VIP", "url": invite_link}])
        is_vip_only_plan = bool(include_vip_invite and "رادار" in plan_name)
        if not is_vip_only_plan:
            auto_label = "⏰ فعّل 3 تقارير يومية مجاناً الآن" if is_trial_plan else "⏰ فعّل 3 تقارير يومية بضغطة زر"
            buttons.append([{"text": auto_label, "callback_data": "vip_auto_pack"}])
        if is_trial_plan:
            buttons.append([{"text": "💬 ابدأ الشات الذكي الآن", "url": "https://egxbots.com/chat?from=tg_trial_welcome"}])
        buttons.append([{"text": "🌐 فتح حسابك والتقارير", "url": "https://egxbots.com/reports"}])

        header_line = (
            f"🎁 <b>تم تفعيل {html.escape(plan_name)} بنجاح — جميع مزايا Pro مفتوحة لك الآن!</b> 🚀\n\n"
            if is_trial_plan
            else f"✅ <b>تم تأكيد دفع اشتراكك وتفعيل باقة {html.escape(plan_name)} بنجاح!</b> 🚀\n\n"
        )
        msg = (
            f"🎉 <b>أهلاً وسهلاً بك يا {display_name}!</b>\n\n"
            f"{header_line}"
            "━━━━━━━━━━━━━━━━━━━━\n"
        )
        if include_vip_invite and invite_link:
            msg += (
                "💎 <b>رابط انضمامك الخاص لقناة التنبيهات الفنية الآلية VIP:</b>\n"
                f"{invite_link}\n"
                "<i>(هذا الرابط شخصي وخاص بحسابك للدخول المباشر)</i>\n\n"
            )
        if include_vip_invite and "رادار" in plan_name:
            msg += (
                "📊 <b>مزايا باقتك المفعّلة الآن:</b>\n"
                "• تنبيهات فنية وخوارزمية للمؤشرات والسيولة لحظياً على قناة VIP\n"
                "• إزالة تأخير الإشارات داخل الماسح الفني على الموقع\n\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                "💡 <b>كيف تبدأ؟</b>\n"
                "اضغط زر <b>الانضمام لقناة VIP</b> أدناه لمتابعة التنبيهات الفنية أولاً بأول.\n\n"
                "تنويه: المؤشرات والتنبيهات آلية لأغراض البحث والمتابعة ولا تمثل توصية استثمارية."
            )
        elif not include_vip_invite:
            msg += (
                "🤖 <b>مزايا باقة الشات الذكي المفعّلة الآن:</b>\n"
                "• 350 استفساراً تحليلياً بالذكاء الاصطناعي شهرياً عبر الموقع وبوت تليجرام الخاص\n"
                "• تحليل صور المحفظة والشارت (Vision AI) + 15 سهماً في المحفظة\n"
                "• أتمتة التنبيهات والاستفسارات التحليلية المجدولة يومياً\n\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                "💡 <b>كيف تبدأ؟</b>\n"
                "اسألني هنا مباشرة عن أي سهم (مثل: <code>COMI</code> أو <code>TMGH</code>) أو افتح الماسح الذكي على الموقع."
            )
        else:
            msg += (
                "📊 <b>مزايا باقتك المفعّلة الآن:</b>\n"
                "• قراءة صور المحافظ والشارت بالذكاء الاصطناعي (Vision AI)\n"
                "• 3 تقارير يومية مجدولة تصلك تلقائياً على تليجرام\n"
                "• مساعد الذكاء الاصطناعي ARTORO + تنبيهات قناة VIP بدون تأخير\n\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                "🚀 <b>خطوتان لتفعيل حسابك في 30 ثانية:</b>\n"
                "1️⃣ <b>📸 حلّل محفظتك بصورة:</b> أرسل هنا الآن سكرين شوت لمحفظتك (من ثاندر أو أي سمسار) وسأقرأها وأحلّل مخاطرها لك فوراً.\n"
                "2️⃣ <b>⏰ فعّل التنبيهات اليومية:</b> اضغط زر «فعّل 3 تقارير يومية» بالأسفل ليصلك تقرير صباحي تلقائي كل يوم تداول.\n\n"
                "<i>تنويه: جميع المؤشرات والتحليلات رقمية لأغراض البحث الشخصي والتعليم فقط وليست نصيحة استثمارية.</i>"
            )

        token = os.getenv("ARTORO_AI_BOT") or os.getenv("TELEGRAM_BOT_TOKEN") or os.getenv("SUPPORT_BOT_TOKEN")
        if not token:
            return False

        from api.telegram_pro_invites import _telegram_bases
        for base in _telegram_bases():
            try:
                resp = requests.post(
                    f"{base}/bot{token}/sendMessage",
                    json={
                        "chat_id": tg_id,
                        "text": msg,
                        "parse_mode": "HTML",
                        "reply_markup": {"inline_keyboard": buttons}
                    },
                    timeout=10
                )
                if resp.status_code == 200 and resp.json().get("ok"):
                    return True
            except Exception:
                continue
        return False
    except Exception as e:
        print(f"[TELEGRAM_PRO] Error sending pro welcome: {e}")
        return False
