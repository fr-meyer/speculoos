"""Replay-safe path and resource lease decisions for parallel task lanes.

The conflict graph owns claim comparison. This reducer owns the lease lifecycle
for one immutable graph and policy. It does not persist events, stop workers, or
treat a caller-supplied evidence digest as proof of a verified stop.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import re
from typing import Iterable

from .conflict_reservations import ConflictGraph
from .task_metadata import canonical_payload_sha256

_SAFE_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}\Z")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_KINDS = frozenset({"acquire", "renew", "expire", "release"})


def _safe_id(value: str, field: str) -> str:
    if not isinstance(value, str) or not _SAFE_ID.fullmatch(value):
        raise ValueError(f"reservation {field} must be a bounded safe id")
    return value


def _time(value: int, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"reservation {field} must be a nonnegative integer")
    return value


@dataclass(frozen=True)
class ReservationPolicy:
    resource_limits: tuple[tuple[str, int], ...] = ()
    max_ttl_seconds: int = 300

    def __post_init__(self) -> None:
        if not 1 <= _time(self.max_ttl_seconds, "max_ttl_seconds") <= 86_400:
            raise ValueError("reservation max_ttl_seconds must be between 1 and 86400")
        names: set[str] = set()
        for name, limit in self.resource_limits:
            _safe_id(name, "resource name")
            if name in names:
                raise ValueError("reservation resource limits contain a duplicate name")
            if not 1 <= _time(limit, "resource limit") <= 64:
                raise ValueError("reservation resource limits must be between 1 and 64")
            names.add(name)

    @property
    def digest(self) -> str:
        return canonical_payload_sha256({
            "interface": "parallel-reservation-policy-v1",
            "resource_limits": sorted(self.resource_limits),
            "max_ttl_seconds": self.max_ttl_seconds,
        })


@dataclass(frozen=True)
class ReservationLease:
    task_id: str
    reservation_id: str
    lease_id: str
    acquired_at: int
    expires_at: int
    status: str = "held"


@dataclass(frozen=True)
class ReservationEvent:
    event_id: str
    kind: str
    task_id: str
    reservation_id: str
    at: int
    lease_id: str | None = None
    expires_at: int | None = None
    stop_evidence_sha256: str | None = None

    @property
    def digest(self) -> str:
        return canonical_payload_sha256({
            "event_id": self.event_id,
            "kind": self.kind,
            "task_id": self.task_id,
            "reservation_id": self.reservation_id,
            "at": self.at,
            "lease_id": self.lease_id,
            "expires_at": self.expires_at,
            "stop_evidence_sha256": self.stop_evidence_sha256,
        })


@dataclass(frozen=True)
class ReservationLedger:
    graph_sha256: str
    policy_sha256: str
    leases: tuple[ReservationLease, ...] = ()
    event_digests: tuple[tuple[str, str], ...] = ()
    last_at: int = 0

    @property
    def state_sha256(self) -> str:
        return canonical_payload_sha256({
            "interface": "parallel-reservation-ledger-v1",
            "graph_sha256": self.graph_sha256,
            "policy_sha256": self.policy_sha256,
            "leases": [vars(lease) for lease in self.leases],
            "event_digests": list(self.event_digests),
            "last_at": self.last_at,
        })


def _check_graph_policy(graph: ConflictGraph, policy: ReservationPolicy) -> None:
    limits = dict(policy.resource_limits)
    claimed = {
        resource.name
        for task in graph.tasks
        for resource in task.resource_claims
        if resource.mode == "shared"
    }
    missing = claimed - set(limits)
    if missing:
        raise ValueError("reservation policy lacks resource limits: " + ", ".join(sorted(missing)))


def new_reservation_ledger(graph: ConflictGraph, policy: ReservationPolicy) -> ReservationLedger:
    _check_graph_policy(graph, policy)
    return ReservationLedger(graph_sha256=graph.graph_sha256, policy_sha256=policy.digest)


def _validate_event(event: ReservationEvent) -> None:
    _safe_id(event.event_id, "event_id")
    _safe_id(event.task_id, "task_id")
    if event.kind not in _KINDS:
        raise ValueError("reservation event kind is unsupported")
    if not isinstance(event.reservation_id, str) or not _SHA256.fullmatch(event.reservation_id):
        raise ValueError("reservation event reservation_id is invalid")
    _time(event.at, "event time")
    if event.lease_id is not None:
        _safe_id(event.lease_id, "lease_id")
    if event.expires_at is not None:
        _time(event.expires_at, "expiry")
    if event.stop_evidence_sha256 is not None and (
        not isinstance(event.stop_evidence_sha256, str)
        or not _SHA256.fullmatch(event.stop_evidence_sha256)
    ):
        raise ValueError("reservation stop evidence digest is invalid")


def _replace_lease(
    leases: tuple[ReservationLease, ...],
    replacement: ReservationLease | None,
    task_id: str,
) -> tuple[ReservationLease, ...]:
    remaining = [lease for lease in leases if lease.task_id != task_id]
    if replacement is not None:
        remaining.append(replacement)
    return tuple(sorted(remaining, key=lambda lease: lease.task_id))


def _available(
    graph: ConflictGraph,
    policy: ReservationPolicy,
    leases: tuple[ReservationLease, ...],
    task_id: str,
) -> None:
    occupied = {lease.task_id for lease in leases}
    blockers = sorted(set(graph.neighbors(task_id)) & occupied)
    if blockers:
        raise ValueError("reservation conflicts with held task: " + ", ".join(blockers))
    limits = dict(policy.resource_limits)
    tasks = {task.task_id: task for task in graph.tasks}
    usage: dict[str, int] = {}
    for lease in leases:
        for resource in tasks[lease.task_id].resource_claims:
            if resource.mode == "shared":
                usage[resource.name] = usage.get(resource.name, 0) + 1
    for resource in tasks[task_id].resource_claims:
        if resource.mode == "shared" and usage.get(resource.name, 0) >= limits[resource.name]:
            raise ValueError(f"reservation resource capacity exhausted: {resource.name}")


def reduce_reservation_event(
    graph: ConflictGraph,
    policy: ReservationPolicy,
    ledger: ReservationLedger,
    event: ReservationEvent,
) -> ReservationLedger:
    """Apply one event; duplicate identical events are no-ops, drift is rejected.

    Expiry marks a lease stale but keeps its ownership hold. A release requires
    a digest of externally verified stop evidence; the caller must validate
    that evidence through the worker owner before recording the release event.
    """
    _check_graph_policy(graph, policy)
    if ledger.graph_sha256 != graph.graph_sha256 or ledger.policy_sha256 != policy.digest:
        raise ValueError("reservation ledger graph or policy changed")
    _validate_event(event)
    prior = dict(ledger.event_digests).get(event.event_id)
    if prior is not None:
        if prior != event.digest:
            raise ValueError("reservation event_id was reused with different content")
        return ledger
    if event.at < ledger.last_at:
        raise ValueError("reservation event time moved backward")
    tasks = {task.task_id: task for task in graph.tasks}
    task = tasks.get(event.task_id)
    if task is None or event.reservation_id != task.reservation_id:
        raise ValueError("reservation event does not match current task claims")
    current = next((lease for lease in ledger.leases if lease.task_id == event.task_id), None)
    leases = ledger.leases

    if event.kind == "acquire":
        if current is not None or event.lease_id is not None or event.stop_evidence_sha256 is not None:
            raise ValueError("reservation acquire requires an unleased task")
        if event.expires_at is None or not event.at < event.expires_at <= event.at + policy.max_ttl_seconds:
            raise ValueError("reservation acquire expiry exceeds its bounded TTL")
        _available(graph, policy, leases, event.task_id)
        lease_id = "lease-" + canonical_payload_sha256({
            "graph": graph.graph_sha256,
            "task": event.task_id,
            "reservation": event.reservation_id,
            "event": event.event_id,
        })[:40]
        leases = _replace_lease(leases, ReservationLease(
            event.task_id, event.reservation_id, lease_id, event.at, event.expires_at,
        ), event.task_id)
    else:
        if current is None or event.lease_id != current.lease_id:
            raise ValueError("reservation event requires the live lease identity")
        if event.kind == "renew":
            if current.status != "held" or event.at >= current.expires_at:
                raise ValueError("reservation lease cannot renew after expiry")
            if (
                event.expires_at is None
                or event.expires_at <= current.expires_at
                or event.expires_at > event.at + policy.max_ttl_seconds
                or event.stop_evidence_sha256 is not None
            ):
                raise ValueError("reservation renewal requires a bounded extension")
            leases = _replace_lease(
                leases, replace(current, expires_at=event.expires_at), event.task_id,
            )
        elif event.kind == "expire":
            if current.status != "held" or event.at < current.expires_at:
                raise ValueError("reservation lease has not expired")
            if event.expires_at is not None or event.stop_evidence_sha256 is not None:
                raise ValueError("reservation expiry cannot alter evidence or deadline")
            leases = _replace_lease(
                leases, replace(current, status="expired"), event.task_id,
            )
        else:
            if event.expires_at is not None or event.stop_evidence_sha256 is None:
                raise ValueError("reservation release requires verified-stop evidence identity")
            leases = _replace_lease(leases, None, event.task_id)

    return ReservationLedger(
        graph_sha256=ledger.graph_sha256,
        policy_sha256=ledger.policy_sha256,
        leases=leases,
        event_digests=(*ledger.event_digests, (event.event_id, event.digest)),
        last_at=event.at,
    )


def replay_reservation_events(
    graph: ConflictGraph,
    policy: ReservationPolicy,
    events: Iterable[ReservationEvent],
) -> ReservationLedger:
    ledger = new_reservation_ledger(graph, policy)
    for event in events:
        ledger = reduce_reservation_event(graph, policy, ledger, event)
    return ledger


__all__ = [
    "ReservationEvent",
    "ReservationLease",
    "ReservationLedger",
    "ReservationPolicy",
    "new_reservation_ledger",
    "reduce_reservation_event",
    "replay_reservation_events",
]
