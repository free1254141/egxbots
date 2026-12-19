"""Shared paid-expiry ledger adapter. No client is created here.

Inject a service-role client explicitly. Do not substitute this adapter for
the local ledger until the migration and production rollout are approved.
"""
from datetime import datetime, timezone


class PostgresLedger:
    def __init__(self, service_client):
        self._client = service_client

    def claim(self, key: str, now: datetime, max_attempts: int) -> int:
        """Reserve once using the database clock, never a caller's clock."""
        result = self._client.rpc(
            "claim_paid_expiry_delivery",
            {"p_delivery_key": key, "p_max_attempts": max_attempts},
        ).execute().data
        if type(result) is not int or not 0 <= result <= max_attempts:
            raise RuntimeError("Paid-expiry claim returned an invalid outcome")
        return result

    def finish(
        self, key: str, attempt: int, state: str, retry_after: datetime | None = None,
    ) -> None:
        if retry_after is not None:
            if retry_after.utcoffset() is None:
                raise ValueError("Retry timestamp must be timezone-aware")
            retry_after = retry_after.astimezone(timezone.utc).isoformat()
        result = self._client.rpc(
            "finish_paid_expiry_delivery",
            {
                "p_delivery_key": key,
                "p_attempt": attempt,
                "p_state": state,
                "p_retry_after": retry_after,
            },
        ).execute().data
        if result is not True:
            raise RuntimeError("No matching pending paid-expiry delivery claim")

