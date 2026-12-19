"""Dormant account transaction bridge for the paid-expiry accept gate.

No connection factory, scheduler, HTTP sender or config is supplied here.
Only a provider whose acceptance is a local action in this transaction can
use this as a strict fence. Never wrap a call to an external sender in it.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
from contextvars import ContextVar
from typing import Any, Callable
from uuid import UUID

from api.paid_expiry_journey import process_paid_expiry


_LOCK_SQL = (
    "SELECT pg_catalog.pg_advisory_xact_lock("
    "pg_catalog.hashtextextended((%s::uuid)::text, 0))"
)


def canonical_account(value: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("A customer UUID is required")
    return str(UUID(value))


class PostgresAccountFence:
    """Use a fresh, non-autocommit DB-API connection to the primary database.

    The factory must return an owned, idle connection, never a shared session.
    The locked reader and acceptance action may issue SQL on that connection;
    neither may commit, roll back, or start another transaction.
    """

    def __init__(self, connect: Callable[[], Any], *, lock_timeout_ms: int):
        if type(lock_timeout_ms) is not int or not 1 <= lock_timeout_ms <= 10_000:
            raise ValueError("An explicit bounded account lock timeout is required")
        self._connect = connect
        self._lock_timeout = f"{lock_timeout_ms}ms"
        self._bound: ContextVar[tuple[str, Any] | None] = ContextVar(
            "paid_expiry_locked_account", default=None,
        )

    @contextmanager
    def __call__(self, customer_key: str):
        canonical = canonical_account(customer_key)
        if self._bound.get() is not None:
            raise RuntimeError("Cannot nest a paid-expiry account transaction")
        with closing(self._connect()) as conn:
            if getattr(conn, "autocommit", None) is not False:
                raise RuntimeError("Account lock requires a transaction, not autocommit")
            try:
                with closing(conn.cursor()) as cur:
                    # DB-API starts the transaction implicitly. READ COMMITTED
                    # ensures a read after waiting for the lock observes the
                    # renewal/opt-out committed by the previous lock owner.
                    cur.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                    cur.execute(
                        "SELECT pg_catalog.set_config('lock_timeout', %s, true)",
                        (self._lock_timeout,),
                    )
                    cur.execute(_LOCK_SQL, (canonical,))
                token = self._bound.set((canonical, conn))
                try:
                    yield
                finally:
                    self._bound.reset(token)
                conn.commit()
            except BaseException:
                conn.rollback()
                raise

    def connection_for(self, customer_key: str):
        """Return the same connection, only while this account's lock is held."""
        bound = self._bound.get()
        if bound is None or bound[0] != canonical_account(customer_key):
            raise RuntimeError("No locked transaction for this account")
        return bound[1]

    def opt_out_preverified(self, customer_key: str, email: str) -> None:
        """Dormant write path; caller must verify the existing signed opt-out link."""
        canonical = canonical_account(customer_key)
        if not isinstance(email, str) or not email.strip():
            raise ValueError("A verified email address is required")
        # The RPC also acquires this exact transaction lock, so clients using
        # the RPC directly serialize even without this Python wrapper.
        with self(canonical), closing(self.connection_for(canonical).cursor()) as cur:
            cur.execute(
                "SELECT public.marketing_opt_out_under_account_lock(%s::uuid, %s)",
                (canonical, email.strip().lower()),
            )
            row = cur.fetchone()
            if row is None or row[0] is not True:
                raise RuntimeError("Could not persist signed opt-out")

    def bind_reader(self, read_unlocked, read_locked):
        """Force the final state read onto the locked connection, not an RPC."""
        def read_state(customer_key: str, channel: str):
            canonical = canonical_account(customer_key)
            if self._bound.get() is None:
                return read_unlocked(canonical, channel)
            return read_locked(self.connection_for(canonical), canonical, channel)
        return read_state


def process_transactional_expiry(
    customer_key: str,
    *,
    fence: PostgresAccountFence,
    read_unlocked,
    read_locked,
    accept_transactionally,
    policy,
    render_approved,
    ledger,
    clock,
):
    """Explicit test/staging entry point; `accept_transactionally` must be local.

    The acceptance callback receives the locked connection and can persist an
    accepted fixture/result in that transaction. There is no transport that
    sends email or Telegram, and this function is not wired to runtime.
    """
    if policy is None:
        return "not_configured"
    canonical = canonical_account(customer_key)

    def transaction_local_provider(customer, channel, payload, key, accept_once):
        return accept_once(
            lambda: accept_transactionally(
                fence.connection_for(customer), customer, channel, payload, key,
            )
        )

    return process_paid_expiry(
        canonical,
        policy=policy,
        read_state=fence.bind_reader(read_unlocked, read_locked),
        render_approved=render_approved,
        send=transaction_local_provider,
        ledger=ledger,
        clock=clock,
        account_fence=fence,
    )

