"""Bounded fix/review cycle accounting with replayable sanitized evidence.

This module owns accounting only. It does not sleep, invoke a provider,
publish a review, push a branch, or send a notification.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Iterable

MAX_ALLOWED_CYCLES = 2
TERMINAL_STATUSES = frozenset({"completed", "failed", "blocked", "exhausted"})
RETRYABLE_STATUSES = frozenset({"ready", "retry_wait"})
SAFE_RUN_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,180}$")
SAFE_REASON = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


class CycleLedgerError(ValueError):
    """Base error for invalid or unsafe ledger transitions."""


class LeaseConflict(CycleLedgerError):
    """Raised when a different or expired lease attempts a mutation."""


class BackoffActive(CycleLedgerError):
    """Raised when a retry is attempted before its deterministic deadline."""


class TerminalStateError(CycleLedgerError):
    """Raised when a terminal run is mutated."""


class CycleBudgetExceeded(CycleLedgerError):
    """Raised when a cycle, attempt, or budget boundary is reached."""


@dataclass(frozen=True)
class LedgerPolicy:
    """Immutable safety limits for one fix/review run."""

    max_cycles: int = MAX_ALLOWED_CYCLES
    max_attempts_per_cycle: int = 2
    max_budget_units: int = 4
    backoff_base_seconds: int = 5
    backoff_max_seconds: int = 300
    lease_seconds: int = 300

    def __post_init__(self) -> None:
        if not 1 <= self.max_cycles <= MAX_ALLOWED_CYCLES:
            raise ValueError(f"max_cycles must be between 1 and {MAX_ALLOWED_CYCLES}")
        if self.max_attempts_per_cycle < 1:
            raise ValueError("max_attempts_per_cycle must be positive")
        if self.max_budget_units < 1:
            raise ValueError("max_budget_units must be positive")
        if self.backoff_base_seconds < 0 or self.backoff_max_seconds < self.backoff_base_seconds:
            raise ValueError("backoff limits are invalid")
        if self.lease_seconds < 1:
            raise ValueError("lease_seconds must be positive")

    def backoff_seconds(self, attempt: int) -> int:
        exponent = max(0, attempt - 1)
        return min(self.backoff_max_seconds, self.backoff_base_seconds * (2**exponent))


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def _evidence_digest(value: object) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return _digest(encoded)


def _safe_reason(value: object, default: str = "unspecified_failure") -> str:
    candidate = str(value or "").strip().lower().replace("-", "_")
    return candidate if SAFE_REASON.fullmatch(candidate) else default


class CycleLedger:
    """Deterministic state machine for one bounded repair run.

    ``now`` is supplied by the caller so replay does not depend on wall-clock
    time. Lease identifiers and optional evidence are represented only by
    digests; raw tokens, prompts, and worker output never enter snapshots.
    """

    schema_version = "0.1"
    kind = "speculoos.cycle-ledger"

    def __init__(self, run_key: str, policy: LedgerPolicy | None = None) -> None:
        if not SAFE_RUN_KEY.fullmatch(run_key):
            raise ValueError("run_key must be a bounded safe identifier")
        self.run_key = run_key
        self.policy = policy or LedgerPolicy()
        self.status = "ready"
        self.cycle = 0
        self.attempt_in_cycle = 0
        self.attempts_total = 0
        self.budget_spent = 0
        self.next_retry_at: int | None = None
        self.reason_code: str | None = None
        self.recovery_count = 0
        self._lease_digest: str | None = None
        self._lease_expires_at: int | None = None
        self._events: list[dict[str, Any]] = []
        self._notifications: list[dict[str, Any]] = []

    @classmethod
    def replay(
        cls,
        run_key: str,
        events: Iterable[dict[str, Any]],
        policy: LedgerPolicy | None = None,
    ) -> "CycleLedger":
        """Rebuild a ledger from its sanitized event stream."""

        ledger = cls(run_key, policy)
        for event in events:
            if not isinstance(event, dict):
                raise CycleLedgerError("ledger events must be objects")
            ledger._apply_event(event)
            ledger._events.append(dict(event))
        return ledger

    def snapshot(self) -> dict[str, Any]:
        """Return sanitized durable run evidence."""

        return {
            "schema_version": self.schema_version,
            "kind": self.kind,
            "run_key": self.run_key,
            "status": self.status,
            "cycle": self.cycle,
            "max_cycles": self.policy.max_cycles,
            "attempt_in_cycle": self.attempt_in_cycle,
            "attempts_total": self.attempts_total,
            "max_attempts_per_cycle": self.policy.max_attempts_per_cycle,
            "budget": {
                "spent_units": self.budget_spent,
                "max_units": self.policy.max_budget_units,
                "remaining_units": self.policy.max_budget_units - self.budget_spent,
            },
            "retry": {
                "next_retry_at": self.next_retry_at,
                "backoff_base_seconds": self.policy.backoff_base_seconds,
                "backoff_max_seconds": self.policy.backoff_max_seconds,
            },
            "lease": {
                "active": self._lease_digest is not None,
                "digest": self._lease_digest,
                "expires_at": self._lease_expires_at,
            },
            "lease_seconds": self.policy.lease_seconds,
            "recovery_count": self.recovery_count,
            "reason_code": self.reason_code,
            "notifications": [dict(item) for item in self._notifications],
            "events": [dict(event) for event in self._events],
        }

    @property
    def events(self) -> tuple[dict[str, Any], ...]:
        return tuple(dict(event) for event in self._events)

    def start_cycle(self, cycle: int, *, now: int) -> dict[str, Any]:
        """Start exactly the next cycle, failing closed beyond the budget."""

        self._ensure_mutable()
        if cycle > self.policy.max_cycles:
            self._terminal(
                "blocked",
                reason_code="out_of_scope_cycle",
                now=now,
                notification="blocked_out_of_scope_cycle",
                requested_cycle=cycle,
            )
            raise CycleBudgetExceeded("requested cycle is outside the bounded cycle budget")
        if cycle != self.cycle + 1:
            raise CycleLedgerError(f"expected cycle {self.cycle + 1}, received {cycle}")
        self.cycle = cycle
        self.attempt_in_cycle = 0
        self.next_retry_at = None
        self.reason_code = None
        self.status = "ready"
        self._record("cycle_started", now=now, cycle=cycle)
        return self.snapshot()

    def claim(self, lease_id: str, *, now: int) -> dict[str, Any]:
        """Claim one attempt, recovering an expired lease before admission."""

        self._ensure_mutable()
        if self.cycle == 0:
            raise CycleLedgerError("start a cycle before claiming an attempt")
        if self.status == "claimed":
            if self._lease_expires_at is not None and self._lease_expires_at <= now:
                self.recover(now=now)
            else:
                raise LeaseConflict("an unexpired lease already owns this run")
        if self.status not in RETRYABLE_STATUSES:
            raise CycleLedgerError(f"cannot claim from status {self.status}")
        if self.next_retry_at is not None and now < self.next_retry_at:
            raise BackoffActive("retry backoff is still active")
        if self.attempt_in_cycle >= self.policy.max_attempts_per_cycle:
            self._terminal("failed", reason_code="retry_budget_exhausted", now=now, notification="run_failed")
            raise CycleBudgetExceeded("attempt budget for the cycle is exhausted")
        if not str(lease_id).strip():
            raise LeaseConflict("lease_id is required")
        self.attempt_in_cycle += 1
        self.attempts_total += 1
        self.status = "claimed"
        self.next_retry_at = None
        self._lease_digest = _digest(str(lease_id))
        self._lease_expires_at = now + self.policy.lease_seconds
        self._record(
            "claim_acquired",
            now=now,
            cycle=self.cycle,
            attempt_in_cycle=self.attempt_in_cycle,
            attempts_total=self.attempts_total,
            lease_digest=self._lease_digest,
            lease_expires_at=self._lease_expires_at,
        )
        return self.snapshot()

    def reserve_budget(self, lease_id: str, units: int, *, now: int) -> dict[str, Any]:
        """Reserve budget units before provider work begins."""

        self._require_lease(lease_id, now=now)
        if units < 1:
            raise CycleLedgerError("budget units must be positive")
        proposed = self.budget_spent + units
        if proposed > self.policy.max_budget_units:
            self._terminal(
                "exhausted",
                reason_code="budget_exhausted",
                now=now,
                notification="budget_exhausted",
                requested_units=units,
            )
            raise CycleBudgetExceeded("run budget is exhausted")
        self.budget_spent = proposed
        self._record(
            "budget_reserved",
            now=now,
            cycle=self.cycle,
            attempt_in_cycle=self.attempt_in_cycle,
            reserved_units=units,
            spent_units=self.budget_spent,
        )
        return self.snapshot()

    def record_failure(
        self,
        lease_id: str,
        *,
        reason_code: str,
        retryable: bool,
        now: int,
    ) -> dict[str, Any]:
        """Record failure and schedule a same-cycle retry when allowed."""

        self._require_lease(lease_id, now=now)
        reason = _safe_reason(reason_code)
        self._clear_lease()
        if retryable and self.attempt_in_cycle < self.policy.max_attempts_per_cycle:
            delay = self.policy.backoff_seconds(self.attempt_in_cycle)
            self.next_retry_at = now + delay
            self.status = "retry_wait"
            self.reason_code = reason
            self._record(
                "retry_scheduled",
                now=now,
                cycle=self.cycle,
                attempt_in_cycle=self.attempt_in_cycle,
                reason_code=reason,
                retry_after=self.next_retry_at,
                backoff_seconds=delay,
                notification="retry_scheduled",
            )
            return self.snapshot()
        terminal_reason = "retry_budget_exhausted" if retryable else reason
        self._terminal("failed", reason_code=terminal_reason, now=now, notification="run_failed")
        return self.snapshot()

    def review_changes_requested(self, lease_id: str, *, now: int) -> dict[str, Any]:
        """Request the next bounded fix/review cycle."""

        self._require_lease(lease_id, now=now)
        next_cycle = self.cycle + 1
        self._clear_lease()
        if next_cycle > self.policy.max_cycles:
            self._terminal(
                "exhausted",
                reason_code="cycle_budget_exhausted",
                now=now,
                notification="cycle_budget_exhausted",
                requested_cycle=next_cycle,
            )
            return self.snapshot()
        self.start_cycle(next_cycle, now=now)
        self._record("review_changes_requested", now=now, cycle=self.cycle, requested_cycle=next_cycle)
        return self.snapshot()

    def complete(self, lease_id: str, *, now: int, evidence: object | None = None) -> dict[str, Any]:
        """Complete the run while retaining only an evidence digest."""

        self._require_lease(lease_id, now=now)
        evidence_digest = _evidence_digest(evidence) if evidence is not None else None
        self._clear_lease()
        self.status = "completed"
        self.reason_code = None
        self._record(
            "run_completed",
            now=now,
            cycle=self.cycle,
            attempt_in_cycle=self.attempt_in_cycle,
            evidence_digest=evidence_digest,
        )
        return self.snapshot()

    def recover(self, *, now: int) -> dict[str, Any]:
        """Recover an expired lease after a crash or worker restart."""

        if self.status != "claimed" or self._lease_expires_at is None:
            return self.snapshot()
        if self._lease_expires_at > now:
            raise LeaseConflict("active lease has not expired")
        expired_digest = self._lease_digest
        self._clear_lease()
        self.recovery_count += 1
        if self.attempt_in_cycle < self.policy.max_attempts_per_cycle:
            self.status = "retry_wait"
            self.next_retry_at = now
            self.reason_code = "lease_expired"
            self._record(
                "lease_recovered",
                now=now,
                cycle=self.cycle,
                attempt_in_cycle=self.attempt_in_cycle,
                expired_lease_digest=expired_digest,
                notification="run_recovered",
            )
        else:
            self._terminal("failed", reason_code="retry_budget_exhausted", now=now, notification="run_failed")
        return self.snapshot()

    def block(self, *, reason_code: str, now: int) -> dict[str, Any]:
        """Record an explicit fail-closed blocker without side effects."""

        self._ensure_mutable()
        self._terminal("blocked", reason_code=_safe_reason(reason_code), now=now, notification="run_blocked")
        return self.snapshot()

    def _ensure_mutable(self) -> None:
        if self.status in TERMINAL_STATUSES:
            raise TerminalStateError(f"run is terminal: {self.status}")

    def _require_lease(self, lease_id: str, *, now: int) -> None:
        self._ensure_mutable()
        if self.status != "claimed" or self._lease_digest is None:
            raise LeaseConflict("run does not have an active lease")
        if self._lease_expires_at is not None and self._lease_expires_at <= now:
            raise LeaseConflict("lease has expired; recover before mutating the run")
        if _digest(str(lease_id)) != self._lease_digest:
            raise LeaseConflict("lease does not own this run")

    def _clear_lease(self) -> None:
        self._lease_digest = None
        self._lease_expires_at = None

    def _terminal(self, status: str, *, reason_code: str, now: int, notification: str, **extra: Any) -> None:
        self.status = status
        self.reason_code = _safe_reason(reason_code)
        self.next_retry_at = None
        self._clear_lease()
        self._record(
            "terminal_transition",
            now=now,
            status=status,
            cycle=self.cycle,
            attempt_in_cycle=self.attempt_in_cycle,
            reason_code=self.reason_code,
            notification=_safe_reason(notification),
            **extra,
        )

    def _record(self, event: str, *, now: int, **payload: Any) -> None:
        record: dict[str, Any] = {
            "schema_version": self.schema_version,
            "seq": len(self._events) + 1,
            "event": event,
            "at": int(now),
        }
        record.update(payload)
        notification = record.get("notification")
        if notification:
            self._notifications.append(
                {
                    "seq": record["seq"],
                    "kind": _safe_reason(notification),
                    "cycle": self.cycle,
                    "attempt": self.attempt_in_cycle,
                    "reason_code": self.reason_code,
                }
            )
        self._events.append(record)

    def _apply_event(self, event: dict[str, Any]) -> None:
        if event.get("schema_version") != self.schema_version:
            raise CycleLedgerError("unsupported ledger event schema")
        if event.get("seq") != len(self._events) + 1:
            raise CycleLedgerError("ledger event sequence is not contiguous")
        name = event.get("event")
        if name == "cycle_started":
            self.cycle = int(event["cycle"])
            self.attempt_in_cycle = 0
            self.status = "ready"
            self.next_retry_at = None
            self.reason_code = None
        elif name == "claim_acquired":
            self.status = "claimed"
            self.cycle = int(event["cycle"])
            self.attempt_in_cycle = int(event["attempt_in_cycle"])
            self.attempts_total = int(event["attempts_total"])
            self._lease_digest = str(event["lease_digest"])
            self._lease_expires_at = int(event["lease_expires_at"])
            self.next_retry_at = None
        elif name == "budget_reserved":
            self.budget_spent = int(event["spent_units"])
        elif name == "retry_scheduled":
            self.status = "retry_wait"
            self.reason_code = _safe_reason(event.get("reason_code"))
            self.next_retry_at = int(event["retry_after"])
            self._clear_lease()
        elif name == "review_changes_requested":
            self.cycle = int(event["cycle"])
            self.status = "ready"
            self.attempt_in_cycle = 0
            self.next_retry_at = None
            self.reason_code = None
        elif name == "lease_recovered":
            self.recovery_count += 1
            self.status = "retry_wait"
            self.reason_code = "lease_expired"
            self.next_retry_at = int(event["at"])
            self._clear_lease()
        elif name == "terminal_transition":
            self.status = str(event["status"])
            self.cycle = int(event["cycle"])
            self.attempt_in_cycle = int(event["attempt_in_cycle"])
            self.reason_code = _safe_reason(event.get("reason_code"))
            self.next_retry_at = None
            self._clear_lease()
        elif name == "run_completed":
            self.status = "completed"
            self.cycle = int(event["cycle"])
            self.attempt_in_cycle = int(event["attempt_in_cycle"])
            self.reason_code = None
            self.next_retry_at = None
            self._clear_lease()
        else:
            raise CycleLedgerError(f"unsupported ledger event: {name}")
        notification = event.get("notification")
        if notification:
            self._notifications.append(
                {
                    "seq": event["seq"],
                    "kind": _safe_reason(notification),
                    "cycle": self.cycle,
                    "attempt": self.attempt_in_cycle,
                    "reason_code": self.reason_code,
                }
            )


__all__ = [
    "BackoffActive",
    "CycleBudgetExceeded",
    "CycleLedger",
    "CycleLedgerError",
    "LedgerPolicy",
    "LeaseConflict",
    "TerminalStateError",
]
