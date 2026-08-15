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
SAFE_DIGEST = re.compile(r"^[0-9a-f]{16}$")
SAFE_REASON = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
SAFE_REPOSITORY = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
SAFE_HEAD_SHA = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")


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


def _event_int(event: dict[str, Any], field: str, *, minimum: int = 0) -> int:
    value = event.get(field)
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise CycleLedgerError(f"ledger event {field} must be an integer >= {minimum}")
    return value


def _event_reason(event: dict[str, Any], field: str) -> str:
    value = event.get(field)
    if not isinstance(value, str) or not SAFE_REASON.fullmatch(value):
        raise CycleLedgerError(f"ledger event {field} must be a safe reason code")
    return value


def _event_digest(event: dict[str, Any], field: str, *, optional: bool = False) -> str | None:
    value = event.get(field)
    if optional and value is None:
        return None
    if not isinstance(value, str) or not SAFE_DIGEST.fullmatch(value):
        raise CycleLedgerError(f"ledger event {field} must be a sanitized digest")
    return value


class CycleLedger:
    """Deterministic state machine for one bounded repair run.

    ``now`` is supplied by the caller so replay does not depend on wall-clock
    time. Lease identifiers and optional evidence are represented only by
    digests; raw tokens, prompts, and worker output never enter snapshots.
    """

    schema_version = "0.1"
    kind = "speculoos.cycle-ledger"

    def __init__(
        self,
        run_key: str,
        policy: LedgerPolicy | None = None,
        *,
        repository: str = "",
        pull_request: int | None = None,
        head_sha: str = "",
    ) -> None:
        if not SAFE_RUN_KEY.fullmatch(run_key):
            raise ValueError("run_key must be a bounded safe identifier")
        repository = str(repository).strip()
        head_sha = str(head_sha).strip().lower()
        identity_supplied = bool(repository or pull_request is not None or head_sha)
        repository_parts = repository.split("/")
        if identity_supplied and (
            not SAFE_REPOSITORY.fullmatch(repository)
            or any(part in {".", ".."} for part in repository_parts)
        ):
            raise ValueError("repository must be a canonical owner/repository slug")
        if identity_supplied and (
            isinstance(pull_request, bool) or not isinstance(pull_request, int) or pull_request < 1
        ):
            raise ValueError("pull_request must be a positive integer")
        if identity_supplied and not SAFE_HEAD_SHA.fullmatch(head_sha):
            raise ValueError("head_sha must be an exact 40- or 64-character SHA")
        self.run_key = run_key
        self.repository = repository
        self.pull_request = pull_request
        self.head_sha = head_sha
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

        records: list[dict[str, Any]] = []
        for event in events:
            if not isinstance(event, dict):
                raise CycleLedgerError("ledger events must be objects")
            records.append(dict(event))
        first = records[0] if records else {}
        ledger = cls(
            run_key,
            policy,
            repository=str(first.get("repository") or ""),
            pull_request=first.get("pull_request"),
            head_sha=str(first.get("head_sha") or ""),
        )
        for event in records:
            ledger._apply_event(event)
            ledger._events.append(dict(event))
        return ledger

    def snapshot(self) -> dict[str, Any]:
        """Return sanitized durable run evidence."""

        snapshot = {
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
        if self.repository:
            snapshot.update(
                repository=self.repository,
                pull_request=self.pull_request,
                head_sha=self.head_sha,
            )
        return snapshot

    @property
    def events(self) -> tuple[dict[str, Any], ...]:
        return tuple(dict(event) for event in self._events)

    def start_cycle(self, cycle: int, *, now: int) -> dict[str, Any]:
        """Start the initial cycle, failing closed beyond the bounded policy."""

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
        if self.cycle:
            raise CycleLedgerError("later cycles must be entered through review_changes_requested")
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
        if isinstance(units, bool) or not isinstance(units, int) or units < 1:
            raise CycleLedgerError("budget units must be a positive integer")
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
        if next_cycle > self.policy.max_cycles:
            self._terminal(
                "exhausted",
                reason_code="cycle_budget_exhausted",
                now=now,
                notification="cycle_budget_exhausted",
                requested_cycle=next_cycle,
            )
            return self.snapshot()
        self._record(
            "review_changes_requested",
            now=now,
            cycle=self.cycle,
            requested_cycle=next_cycle,
        )
        self.cycle = next_cycle
        self.attempt_in_cycle = 0
        self.next_retry_at = None
        self.reason_code = None
        self.status = "ready"
        self._clear_lease()
        self._record("cycle_started", now=now, cycle=next_cycle)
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
        if self.repository:
            record.update(
                repository=self.repository,
                pull_request=self.pull_request,
                head_sha=self.head_sha,
            )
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
        event_has_identity = any(
            field in event for field in ("repository", "pull_request", "head_sha")
        )
        if self.repository:
            if (
                event.get("repository") != self.repository
                or event.get("pull_request") != self.pull_request
                or event.get("head_sha") != self.head_sha
            ):
                raise CycleLedgerError("ledger event identity binding mismatch")
        elif event_has_identity:
            raise CycleLedgerError("ledger event contains an incomplete identity binding")
        sequence = _event_int(event, "seq", minimum=1)
        if sequence != len(self._events) + 1:
            raise CycleLedgerError("ledger event sequence is not contiguous")
        if self.status in TERMINAL_STATUSES:
            raise CycleLedgerError("ledger event follows a terminal transition")
        at = _event_int(event, "at")
        if self._events and at < _event_int(self._events[-1], "at"):
            raise CycleLedgerError("ledger event timestamps are not monotonic")
        name = event.get("event")
        notification = event.get("notification")
        if notification is not None:
            _event_reason(event, "notification")
        if name in {
            "cycle_started",
            "claim_acquired",
            "budget_reserved",
            "review_changes_requested",
            "run_completed",
        } and notification is not None:
            raise CycleLedgerError(f"{name} cannot emit a notification")

        if name == "cycle_started":
            cycle = _event_int(event, "cycle", minimum=1)
            if cycle != self.cycle + 1 or cycle > self.policy.max_cycles:
                raise CycleLedgerError("cycle_started violates the bounded sequential cycle policy")
            previous = self._events[-1] if self._events else {}
            if cycle == 1:
                if self._events or self.cycle != 0 or self.status != "ready" or self.attempts_total != 0:
                    raise CycleLedgerError("initial cycle_started is not the first ledger transition")
            elif (
                self.status != "claimed"
                or self._lease_digest is None
                or self._lease_expires_at is None
                or at >= self._lease_expires_at
                or previous.get("event") != "review_changes_requested"
                or previous.get("cycle") != self.cycle
                or previous.get("requested_cycle") != cycle
                or previous.get("at") != at
            ):
                raise CycleLedgerError("later cycle_started is not paired with a live review request")
            self.cycle = cycle
            self.attempt_in_cycle = 0
            self.status = "ready"
            self.next_retry_at = None
            self.reason_code = None
            self._clear_lease()
        elif name == "claim_acquired":
            cycle = _event_int(event, "cycle", minimum=1)
            attempt = _event_int(event, "attempt_in_cycle", minimum=1)
            attempts_total = _event_int(event, "attempts_total", minimum=1)
            lease_digest = _event_digest(event, "lease_digest")
            lease_expires_at = _event_int(event, "lease_expires_at", minimum=1)
            if cycle != self.cycle or self.cycle == 0:
                raise CycleLedgerError("claim_acquired does not match the active cycle")
            if self.status not in RETRYABLE_STATUSES or self._lease_digest is not None:
                raise CycleLedgerError("claim_acquired is invalid for the current ledger status")
            if self.next_retry_at is not None and at < self.next_retry_at:
                raise CycleLedgerError("claim_acquired bypasses retry backoff")
            if attempt != self.attempt_in_cycle + 1 or attempt > self.policy.max_attempts_per_cycle:
                raise CycleLedgerError("claim_acquired violates the per-cycle attempt budget")
            if attempts_total != self.attempts_total + 1:
                raise CycleLedgerError("claim_acquired attempts_total is not contiguous")
            if attempts_total > self.policy.max_cycles * self.policy.max_attempts_per_cycle:
                raise CycleLedgerError("claim_acquired exceeds the total bounded attempt budget")
            if lease_expires_at != at + self.policy.lease_seconds:
                raise CycleLedgerError("claim_acquired lease expiry does not match policy")
            self.status = "claimed"
            self.attempt_in_cycle = attempt
            self.attempts_total = attempts_total
            self._lease_digest = lease_digest
            self._lease_expires_at = lease_expires_at
            self.next_retry_at = None
        elif name == "budget_reserved":
            cycle = _event_int(event, "cycle", minimum=1)
            attempt = _event_int(event, "attempt_in_cycle", minimum=1)
            reserved = _event_int(event, "reserved_units", minimum=1)
            spent = _event_int(event, "spent_units", minimum=1)
            if (
                self.status != "claimed"
                or self._lease_digest is None
                or self._lease_expires_at is None
                or at >= self._lease_expires_at
            ):
                raise CycleLedgerError("budget_reserved is not backed by a live claim")
            if cycle != self.cycle or attempt != self.attempt_in_cycle:
                raise CycleLedgerError("budget_reserved does not match the active attempt")
            if spent != self.budget_spent + reserved or spent > self.policy.max_budget_units:
                raise CycleLedgerError("budget_reserved violates the bounded budget accounting")
            self.budget_spent = spent
        elif name == "retry_scheduled":
            cycle = _event_int(event, "cycle", minimum=1)
            attempt = _event_int(event, "attempt_in_cycle", minimum=1)
            reason = _event_reason(event, "reason_code")
            backoff = _event_int(event, "backoff_seconds")
            retry_after = _event_int(event, "retry_after")
            if (
                self.status != "claimed"
                or self._lease_digest is None
                or self._lease_expires_at is None
                or at >= self._lease_expires_at
            ):
                raise CycleLedgerError("retry_scheduled is not backed by a live claim")
            if cycle != self.cycle or attempt != self.attempt_in_cycle:
                raise CycleLedgerError("retry_scheduled does not match the active attempt")
            if attempt >= self.policy.max_attempts_per_cycle:
                raise CycleLedgerError("retry_scheduled exceeds the per-cycle attempt budget")
            expected_backoff = self.policy.backoff_seconds(attempt)
            if backoff != expected_backoff or retry_after != at + expected_backoff:
                raise CycleLedgerError("retry_scheduled does not match deterministic backoff")
            if notification != "retry_scheduled":
                raise CycleLedgerError("retry_scheduled notification is missing or invalid")
            self.status = "retry_wait"
            self.reason_code = reason
            self.next_retry_at = retry_after
            self._clear_lease()
        elif name == "review_changes_requested":
            cycle = _event_int(event, "cycle", minimum=1)
            requested_cycle = _event_int(event, "requested_cycle", minimum=1)
            if (
                self.status != "claimed"
                or self._lease_digest is None
                or self._lease_expires_at is None
                or at >= self._lease_expires_at
                or cycle != self.cycle
                or requested_cycle != self.cycle + 1
                or requested_cycle > self.policy.max_cycles
            ):
                raise CycleLedgerError("review_changes_requested is not backed by a live bounded claim")
        elif name == "lease_recovered":
            cycle = _event_int(event, "cycle", minimum=1)
            attempt = _event_int(event, "attempt_in_cycle", minimum=1)
            expired_digest = _event_digest(event, "expired_lease_digest")
            if (
                self.status != "claimed"
                or self._lease_digest is None
                or self._lease_expires_at is None
                or at < self._lease_expires_at
            ):
                raise CycleLedgerError("lease_recovered is not backed by an expired claim")
            if cycle != self.cycle or attempt != self.attempt_in_cycle:
                raise CycleLedgerError("lease_recovered does not match the active attempt")
            if expired_digest != self._lease_digest:
                raise CycleLedgerError("lease_recovered digest does not match the active lease")
            if attempt >= self.policy.max_attempts_per_cycle:
                raise CycleLedgerError("lease_recovered should have produced a terminal failure")
            if notification != "run_recovered":
                raise CycleLedgerError("lease_recovered notification is missing or invalid")
            self.recovery_count += 1
            self.status = "retry_wait"
            self.reason_code = "lease_expired"
            self.next_retry_at = at
            self._clear_lease()
        elif name == "terminal_transition":
            status = event.get("status")
            cycle = _event_int(event, "cycle")
            attempt = _event_int(event, "attempt_in_cycle")
            reason = _event_reason(event, "reason_code")
            if status not in {"failed", "blocked", "exhausted"}:
                raise CycleLedgerError("terminal_transition has an unsupported terminal status")
            if cycle != self.cycle or attempt != self.attempt_in_cycle:
                raise CycleLedgerError("terminal_transition does not match the current ledger state")
            if notification is None:
                raise CycleLedgerError("terminal_transition notification is required")
            if reason == "out_of_scope_cycle":
                requested_cycle = _event_int(event, "requested_cycle", minimum=1)
                if (
                    status != "blocked"
                    or notification != "blocked_out_of_scope_cycle"
                    or requested_cycle <= self.policy.max_cycles
                ):
                    raise CycleLedgerError("out_of_scope_cycle terminal evidence is inconsistent")
            elif reason == "cycle_budget_exhausted":
                requested_cycle = _event_int(event, "requested_cycle", minimum=1)
                if (
                    status != "exhausted"
                    or notification != "cycle_budget_exhausted"
                    or self.status != "claimed"
                    or self._lease_digest is None
                    or self._lease_expires_at is None
                    or at >= self._lease_expires_at
                    or self.cycle != self.policy.max_cycles
                    or requested_cycle != self.cycle + 1
                ):
                    raise CycleLedgerError("cycle_budget_exhausted terminal evidence is inconsistent")
            elif reason == "budget_exhausted":
                requested_units = _event_int(event, "requested_units", minimum=1)
                if (
                    status != "exhausted"
                    or notification != "budget_exhausted"
                    or self.status != "claimed"
                    or self._lease_digest is None
                    or self._lease_expires_at is None
                    or at >= self._lease_expires_at
                    or self.budget_spent + requested_units <= self.policy.max_budget_units
                ):
                    raise CycleLedgerError("budget_exhausted terminal evidence is inconsistent")
            elif reason == "retry_budget_exhausted":
                if (
                    status != "failed"
                    or notification != "run_failed"
                    or self.status != "claimed"
                    or self._lease_digest is None
                    or self._lease_expires_at is None
                    or self.attempt_in_cycle < self.policy.max_attempts_per_cycle
                ):
                    raise CycleLedgerError("retry_budget_exhausted terminal evidence is inconsistent")
            elif status == "blocked":
                if notification != "run_blocked":
                    raise CycleLedgerError("blocked terminal evidence has an invalid notification")
            elif status == "failed":
                if (
                    notification != "run_failed"
                    or self.status != "claimed"
                    or self._lease_digest is None
                    or self._lease_expires_at is None
                    or at >= self._lease_expires_at
                ):
                    raise CycleLedgerError("failed terminal evidence is not backed by a live claim")
            else:
                raise CycleLedgerError("terminal_transition status and reason are inconsistent")
            self.status = str(status)
            self.reason_code = reason
            self.next_retry_at = None
            self._clear_lease()
        elif name == "run_completed":
            cycle = _event_int(event, "cycle", minimum=1)
            attempt = _event_int(event, "attempt_in_cycle", minimum=1)
            _event_digest(event, "evidence_digest", optional=True)
            if (
                self.status != "claimed"
                or self._lease_digest is None
                or self._lease_expires_at is None
                or at >= self._lease_expires_at
            ):
                raise CycleLedgerError("run_completed is not backed by a live claim")
            if cycle != self.cycle or attempt != self.attempt_in_cycle:
                raise CycleLedgerError("run_completed does not match the active attempt")
            self.status = "completed"
            self.reason_code = None
            self.next_retry_at = None
            self._clear_lease()
        else:
            raise CycleLedgerError(f"unsupported ledger event: {name}")

        if not 0 <= self.cycle <= self.policy.max_cycles:
            raise CycleLedgerError("replayed cycle exceeds policy")
        if not 0 <= self.attempt_in_cycle <= self.policy.max_attempts_per_cycle:
            raise CycleLedgerError("replayed attempt exceeds policy")
        if self.attempts_total < self.attempt_in_cycle:
            raise CycleLedgerError("replayed attempts_total is inconsistent")
        if not 0 <= self.budget_spent <= self.policy.max_budget_units:
            raise CycleLedgerError("replayed budget exceeds policy")
        if self.status == "claimed" and (self._lease_digest is None or self._lease_expires_at is None):
            raise CycleLedgerError("claimed replay state is missing its lease")
        if self.status != "claimed" and (self._lease_digest is not None or self._lease_expires_at is not None):
            raise CycleLedgerError("non-claimed replay state retained a lease")
        if self.status == "retry_wait" and self.next_retry_at is None:
            raise CycleLedgerError("retry_wait replay state is missing its deadline")
        if self.status != "retry_wait" and self.next_retry_at is not None:
            raise CycleLedgerError("non-retry replay state retained a retry deadline")

        if notification:
            self._notifications.append(
                {
                    "seq": sequence,
                    "kind": str(notification),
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
