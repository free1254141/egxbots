"""Dormant paid-expiry delivery policy. No scheduler, account reader or sender.

All authorization, copy, audience and provider adapters must be injected.
SQLite is a durable ledger for local use only, not shared production storage.
"""
from __future__ import annotations

from contextlib import AbstractContextManager, closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from threading import Lock
from typing import Callable, Protocol
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo


_TERM_PLANS = frozenset({"pro", "pro_6m", "pro_1y", "chat_only", "vip_only"})
_PAID_PLANS = _TERM_PLANS | frozenset({"lifetime", "pro_lifetime"})
_PERIOD_STATUSES = frozenset({"active", "canceled"})


def _utc(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Timestamp must be timezone-aware")
    return value.astimezone(timezone.utc)


@dataclass(frozen=True)
class ApprovedPolicy:
    campaign: str
    template_revision: str
    channel: str
    plans: frozenset[str]
    min_age: timedelta
    max_age: timedelta
    retry_delay: timedelta
    max_attempts: int

    def __post_init__(self):
        if not all(isinstance(v, str) and v.strip() for v in (self.campaign, self.template_revision)):
            raise ValueError("Explicit campaign and approved template required")
        if self.channel not in {"email", "telegram"}:
            raise ValueError("Explicit channel required")
        if not self.plans or not self.plans <= _TERM_PLANS:
            raise ValueError("Explicit finite paid-plan audience required")
        if not timedelta(0) <= self.min_age < self.max_age:
            raise ValueError("Explicit non-negative minimum age must precede maximum age")
        if not timedelta(0) < self.retry_delay < self.max_age or not 1 <= self.max_attempts <= 5:
            raise ValueError("Invalid retry/expiry policy")


@dataclass(frozen=True)
class SubscriptionPeriod:
    plan_id: str
    status: str
    current_period_end: datetime | None
    # The adapter must verify positive approved payment for THIS term.
    verified_paid: bool
    # Production trial rows reuse plan_id="pro" + status="canceled" (provider="trial");
    # they must never be selected as an expired paid term, even if verified_paid is mis-set.
    provider: str | None = None


@dataclass(frozen=True)
class CustomerState:
    subscriptions: tuple[SubscriptionPeriod, ...]
    channel_allowed: bool | None
    renewal_pending: bool | None


class SendResult(Enum):
    ACCEPTED = "sent"
    NOT_ACCEPTED_RETRYABLE = "retryable"
    NOT_ACCEPTED_FINAL = "rejected"
    UNKNOWN = "unknown"
    BLOCKED_BY_FENCE = "blocked"
    FENCE_UNAVAILABLE = "fence_unavailable"


_PROVIDER_RESULTS = frozenset({
    SendResult.ACCEPTED, SendResult.NOT_ACCEPTED_RETRYABLE,
    SendResult.NOT_ACCEPTED_FINAL, SendResult.UNKNOWN,
})
AcceptOnce = Callable[[Callable[[], SendResult]], SendResult]
AccountFence = Callable[[str], AbstractContextManager[None]]


class DeliveryLedger(Protocol):
    def claim(self, key: str, now: datetime, max_attempts: int) -> int: ...
    def finish(self, key: str, attempt: int, state: str, retry_after: datetime | None = None) -> None: ...


class LocalLedger:
    """One persistent claim per customer and paid expiry, not per channel/copy.

    A claim that still shows 'pending' after a crash must not be reclaimed.
    The crash may have occurred after the external sender accepted the message.
    """

    def __init__(self, path: Path):
        self.path = Path(path)
        with closing(self._connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS paid_expiry_delivery ("
                "delivery_key TEXT PRIMARY KEY, attempts INTEGER NOT NULL, "
                "state TEXT NOT NULL, retry_after TEXT)"
            )

    def _connect(self):
        import sqlite3
        return sqlite3.connect(self.path, timeout=5)

    def claim(self, key: str, now: datetime, max_attempts: int) -> int:
        """Atomic across concurrent local callers; returns the attempt number."""
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT attempts, state, retry_after FROM paid_expiry_delivery WHERE delivery_key=?",
                (key,),
            ).fetchone()
            if row is None:
                db.execute("INSERT INTO paid_expiry_delivery VALUES (?,1,'pending',NULL)", (key,))
                return 1
            attempts, state, retry_after = row
            if (
                state != "retryable"
                or not retry_after
                or now < datetime.fromisoformat(retry_after)
                or attempts >= max_attempts
            ):
                return 0
            db.execute(
                "UPDATE paid_expiry_delivery SET attempts=?, state='pending', retry_after=NULL WHERE delivery_key=?",
                (attempts + 1, key),
            )
            return attempts + 1

    def finish(self, key: str, attempt: int, state: str, retry_after: datetime | None = None):
        with closing(self._connect()) as db, db:
            cursor = db.execute(
                "UPDATE paid_expiry_delivery SET state=?, retry_after=? "
                "WHERE delivery_key=? AND state='pending' AND attempts=?",
                (state, retry_after.isoformat() if retry_after else None, key, attempt),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("No matching pending delivery claim")


def _eligible_end(state: CustomerState, policy: ApprovedPolicy, now: datetime) -> datetime | None:
    if state.channel_allowed is not True or state.renewal_pending is not False:
        return None
    # The documented marketing window is 10:00–20:00 Cairo, not UTC.
    if not 10 <= now.astimezone(ZoneInfo("Africa/Cairo")).hour < 20:
        return None
    expired = []
    for row in state.subscriptions:
        if row.plan_id not in _PAID_PLANS:
            continue
        if row.status == "trialing":
            # A current trial also means the customer has access today.
            if row.current_period_end is None or _utc(row.current_period_end) > now:
                return None
            continue
        if row.status not in _PERIOD_STATUSES:
            continue
        if row.current_period_end is None:
            if row.status == "active":
                return None  # An active plan with unknown expiry may still grant access.
            continue
        end = _utc(row.current_period_end)
        # Cancellation may stop renewal without ending access today. Never
        # select an older expiry while a newer paid-plan period is still open.
        if end > now or (row.status == "active" and row.plan_id not in _TERM_PLANS):
            return None
        # Trial rows can share plan_id="pro"/status="canceled" with paid terms;
        # they are never a paid expiry candidate (see SubscriptionPeriod.provider).
        if isinstance(row.provider, str) and row.provider.strip().lower() == "trial":
            continue
        if row.plan_id in _TERM_PLANS and end <= now:
            expired.append((end, row))
    if not expired:
        return None
    latest = max(end for end, _ in expired)
    if not policy.min_age <= now - latest <= policy.max_age:
        return None
    latest_rows = [row for end, row in expired if end == latest]
    if not all(row.plan_id in policy.plans and row.verified_paid is True for row in latest_rows):
        return None
    return latest


def process_paid_expiry(
    customer_key: str,
    *,
    policy: ApprovedPolicy | None,
    read_state: Callable[[str, str], CustomerState],
    render_approved: Callable[[str, str, str, str, datetime], object],
    send: Callable[[str, str, object, str, AcceptOnce], SendResult],
    ledger: DeliveryLedger,
    clock: Callable[[], datetime],
    account_fence: AccountFence | None = None,
) -> str:
    """Process one candidate; all side effects beyond SQLite are injected.

    The sender has to use the supplied gate at its own acceptance boundary.
    A same-account fence shared with renewal and preference writers is required.
    No network sender or production fence is wired. A timeout is not rejection.
    """
    if policy is None:
        return "not_configured"
    if not customer_key:
        return "ineligible"
    if account_fence is None:
        return "fence_unavailable"
    try:
        now = _utc(clock())
        expiry = _eligible_end(read_state(customer_key, policy.channel), policy, now)
    except Exception:
        return "state_unavailable"
    if expiry is None:
        return "ineligible"

    # Stable without depending on a historical subscription row, template or route.
    key = str(uuid5(NAMESPACE_URL, f"egxbots/paid-expiry/{customer_key}/{expiry.isoformat()}"))
    try:
        payload = render_approved(policy.campaign, policy.template_revision, policy.channel, customer_key, expiry)
    except Exception:
        return "template_unavailable"
    if not payload:
        return "template_unavailable"
    try:
        attempt = ledger.claim(key, now, policy.max_attempts)
    except Exception:
        return "ledger_unavailable"
    if not attempt:
        return "duplicate_or_deferred"

    # Re-read at the last safe decision point; a later renewal can still race a send.
    latest_now = now
    try:
        latest_now = _utc(clock())
        current_expiry = _eligible_end(read_state(customer_key, policy.channel), policy, latest_now)
    except Exception:
        # Nothing left the system; a temporarily unavailable snapshot can be
        # checked again. This is different from an ambiguous provider result.
        retry_at = latest_now + policy.retry_delay
        can_retry = attempt < policy.max_attempts and retry_at <= expiry + policy.max_age
        try:
            ledger.finish(key, attempt, "retryable" if can_retry else "blocked", retry_at if can_retry else None)
        except Exception:
            return "ledger_unavailable"
        return "state_retryable" if can_retry else "state_unavailable"
    if expiry != current_expiry:
        try:
            ledger.finish(key, attempt, "blocked")
        except Exception:
            return "ledger_unavailable"
        return "blocked"

    # The boundary-aware sender must call accept_once around its own final
    # acceptance transition, not around a network request to a separate system.
    # The account fence must also be used by relevant subscription/preference
    # writes and read_state must see those committed writes.
    gate_mutex = Lock()
    gate_open = True
    gate_used = False
    boundary_result = None
    acceptance_at = latest_now

    def accept_once(accept: Callable[[], SendResult]) -> SendResult:
        nonlocal gate_used, boundary_result, acceptance_at
        with gate_mutex:
            if not gate_open or gate_used:
                return SendResult.UNKNOWN
            gate_used = True
            invoked = False
            try:
                with account_fence(customer_key):
                    acceptance_at = _utc(clock())
                    fresh_expiry = _eligible_end(
                        read_state(customer_key, policy.channel), policy, acceptance_at,
                    )
                    if expiry != fresh_expiry:
                        boundary_result = SendResult.BLOCKED_BY_FENCE
                    else:
                        # A throw after this point may follow acceptance.
                        invoked = True
                        decision = accept()
                        boundary_result = decision if decision in _PROVIDER_RESULTS else SendResult.UNKNOWN
            except Exception:
                boundary_result = SendResult.UNKNOWN if invoked else SendResult.FENCE_UNAVAILABLE
            return boundary_result if isinstance(boundary_result, SendResult) else SendResult.UNKNOWN

    try:
        reported = send(customer_key, policy.channel, payload, key, accept_once)
    except Exception:
        reported = SendResult.UNKNOWN
    finally:
        with gate_mutex:
            gate_open = False

    # Do not trust an unsupported provider that skips the gate or contradicts
    # the observed decision. Quarantine the claim instead of resending.
    result = reported if gate_used and isinstance(reported, SendResult) and reported is boundary_result else SendResult.UNKNOWN
    if result is SendResult.BLOCKED_BY_FENCE:
        try:
            ledger.finish(key, attempt, "blocked")
        except Exception:
            return "needs_reconciliation"
        return "blocked"
    if result is SendResult.FENCE_UNAVAILABLE:
        # A failure before the guarded acceptance action is safely retryable.
        retry_at = acceptance_at + policy.retry_delay
        can_retry = attempt < policy.max_attempts and retry_at <= expiry + policy.max_age
        try:
            ledger.finish(key, attempt, "retryable" if can_retry else "blocked", retry_at if can_retry else None)
        except Exception:
            return "needs_reconciliation"
        return "state_retryable" if can_retry else "state_unavailable"
    state = result.value
    retry_at = None
    if result is SendResult.NOT_ACCEPTED_RETRYABLE:
        retry_at = acceptance_at + policy.retry_delay
        if attempt >= policy.max_attempts or retry_at > expiry + policy.max_age:
            state, retry_at = "rejected", None
    try:
        ledger.finish(key, attempt, state, retry_at)
    except Exception:
        # Original claim stays pending (not retryable).
        return "needs_reconciliation"
    return state

