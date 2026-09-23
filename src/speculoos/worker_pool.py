"""Deterministic worker-pool admission, backpressure, and recovery planning.

This module is intentionally pure. It turns a ready-frontier plan into a
bounded admission plan, but never acquires a lease, starts a worker, sends a
heartbeat, or calls Workboard. Speculoos remains authoritative for admission;
external execution surfaces can consume the resulting evidence later.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Iterable, Mapping

from .ritournelle_scheduler import SchedulerPlan
from .task_contracts import RESOURCE_CLAIM_MODES, normalize_parallel_task_contract
from .task_metadata import HEX_SHA256_RE, canonical_payload_sha256

WORKER_POOL_INTERFACE_VERSION = "10"
VALID_ATTEMPT_STATUSES = {"running", "completed", "failed", "cancelled"}
VALID_DECISION_ACTIONS = {"admit", "queued", "blocked", "already_running", "recover"}


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _non_negative_int(value: object, *, field: str, default: int = 0) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"worker pool {field} must be a non-negative integer")
    return value


def _positive_int(value: object, *, field: str, default: int | None = None) -> int:
    if value is None and default is not None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"worker pool {field} must be a positive integer")
    return value


def _sorted_names(value: object, *, field: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"worker pool {field} must be a sequence")
    names: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str):
            raise ValueError(f"worker pool {field} entries must be strings")
        name = item.strip()
        if not name:
            raise ValueError(f"worker pool {field} entries must be non-empty strings")
        if name in seen:
            raise ValueError(f"worker pool {field} entries must be unique: {name}")
        seen.add(name)
        names.append(name)
    return tuple(sorted(names))


def _parse_resource_claims(value: object, *, task_id: str) -> tuple[tuple[str, str], ...]:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"worker pool resources must be a sequence for {task_id}")
    claims: dict[str, str] = {}
    for item in value:
        if isinstance(item, Mapping):
            name = _text(item.get("name"))
            mode = _text(item.get("mode")) or "exclusive"
        elif isinstance(item, str):
            name = _text(item)
            mode = "exclusive"
        else:
            raise ValueError(f"worker pool resource claim is unsupported for {task_id}")
        if not name:
            raise ValueError(f"worker pool resource claim name is required for {task_id}")
        if mode not in RESOURCE_CLAIM_MODES:
            raise ValueError(f"worker pool resource claim mode is unsupported for {task_id}")
        if name in claims:
            if claims[name] != mode:
                raise ValueError(
                    f"worker pool resource claim mode is conflicting for {task_id}: {name}"
                )
            raise ValueError(
                f"worker pool resource claim is duplicated for {task_id}: {name}"
            )
        claims[name] = mode
    return tuple(sorted(claims.items()))


def _validated_resource_claims(
    value: Iterable[tuple[object, object]],
    *,
    task_id: str,
) -> tuple[tuple[str, str], ...]:
    claims: dict[str, str] = {}
    for raw_name, raw_mode in value:
        name = _text(raw_name)
        mode = _text(raw_mode)
        if not name:
            raise ValueError(f"worker pool resource claim name is required for {task_id}")
        if mode not in RESOURCE_CLAIM_MODES:
            raise ValueError(f"worker pool resource claim mode is unsupported for {task_id}")
        if name in claims:
            if claims[name] != mode:
                raise ValueError(
                    f"worker pool resource claim mode is conflicting for {task_id}: {name}"
                )
            raise ValueError(
                f"worker pool resource claim is duplicated for {task_id}: {name}"
            )
        claims[name] = mode
    return tuple(sorted(claims.items()))


def _claim_mode_for(candidate: "AdmissionCandidate", resource: str) -> str:
    for name, mode in candidate.resource_claims:
        if name == resource:
            return mode
    return "exclusive"


def _resource_admission_blockers(
    candidate: "AdmissionCandidate",
    *,
    resource_slots: Mapping[str, int],
    exclusive_occupied: set[str],
    policy: "WorkerPoolPolicy",
) -> list[str]:
    blockers: list[str] = []
    for name, mode in candidate.resource_claims:
        capacity = policy.capacity_for(name)
        used = resource_slots.get(name, 0)
        exclusive = name in exclusive_occupied
        if mode == "exclusive":
            if used > 0:
                if used + 1 > capacity:
                    blockers.append(f"resource:{name}:{used}/{capacity}")
                else:
                    blockers.append(f"resource:{name}:exclusive")
        elif exclusive:
            blockers.append(f"resource:{name}:exclusive")
        elif used + 1 > capacity:
            blockers.append(f"resource:{name}:{used}/{capacity}")
    return blockers


def _occupy_resource(
    resource: str,
    mode: str,
    *,
    resource_slots: dict[str, int],
    exclusive_occupied: set[str],
) -> None:
    resource_slots[resource] = resource_slots.get(resource, 0) + 1
    if mode == "exclusive":
        exclusive_occupied.add(resource)


@dataclass(frozen=True)
class WorkerPoolPolicy:
    """Admission limits and time/retry controls for one deterministic plan."""

    max_workers: int
    resource_capacities: tuple[tuple[str, int], ...] = ()
    default_resource_capacity: int = 1
    lease_ttl_seconds: int = 300
    heartbeat_timeout_seconds: int = 120
    retry_budget: int = 2
    backoff_base_seconds: int = 30
    backoff_max_seconds: int = 3_600
    starvation_threshold: int = 3

    def __post_init__(self) -> None:
        _positive_int(self.max_workers, field="max_workers")
        _positive_int(self.default_resource_capacity, field="default_resource_capacity")
        _positive_int(self.lease_ttl_seconds, field="lease_ttl_seconds")
        _positive_int(self.heartbeat_timeout_seconds, field="heartbeat_timeout_seconds")
        if self.heartbeat_timeout_seconds > self.lease_ttl_seconds:
            raise ValueError(
                "worker pool heartbeat_timeout_seconds cannot exceed lease_ttl_seconds"
            )
        _non_negative_int(self.retry_budget, field="retry_budget")
        _non_negative_int(self.backoff_base_seconds, field="backoff_base_seconds")
        _positive_int(self.backoff_max_seconds, field="backoff_max_seconds")
        _positive_int(self.starvation_threshold, field="starvation_threshold")
        seen: set[str] = set()
        capacities: list[tuple[str, int]] = []
        for name, capacity in self.resource_capacities:
            canonical = _text(name)
            if not canonical:
                raise ValueError("worker pool resource capacity names must be non-empty")
            if name != canonical:
                raise ValueError("worker pool resource capacity names must be canonical")
            if canonical in seen:
                raise ValueError(f"worker pool resource capacity is duplicated: {canonical}")
            seen.add(canonical)
            _positive_int(capacity, field=f"resource capacity for {canonical}")
            capacities.append((canonical, capacity))
        object.__setattr__(self, "resource_capacities", tuple(capacities))

    def capacity_for(self, resource: str) -> int:
        for name, capacity in self.resource_capacities:
            if name == resource:
                return capacity
        return self.default_resource_capacity

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "max_workers": self.max_workers,
            "resource_capacities": [
                {"name": name, "capacity": capacity}
                for name, capacity in sorted(self.resource_capacities)
            ],
            "default_resource_capacity": self.default_resource_capacity,
            "lease_ttl_seconds": self.lease_ttl_seconds,
            "heartbeat_timeout_seconds": self.heartbeat_timeout_seconds,
            "retry_budget": self.retry_budget,
            "backoff_base_seconds": self.backoff_base_seconds,
            "backoff_max_seconds": self.backoff_max_seconds,
            "starvation_threshold": self.starvation_threshold,
        }


@dataclass(frozen=True)
class AdmissionCandidate:
    task_id: str
    priority: int
    critical_path: int
    wait_cycles: int
    budget_cost: int
    resources: tuple[str, ...] = ()
    resource_claims: tuple[tuple[str, str], ...] = ()
    queue_position: int = 0
    retry_count: int = 0
    retry_after: int | None = None
    contract_sha256: str = ""
    normalized_contract_sha256: str = ""

    def __post_init__(self) -> None:
        task_id = _text(self.task_id)
        if not task_id:
            raise ValueError("worker pool candidate task_id is required")
        priority = _priority(self.priority)
        critical_path = _non_negative_int(
            self.critical_path, field=f"critical_path for {task_id}"
        )
        wait_cycles = _non_negative_int(
            self.wait_cycles, field=f"wait_cycles for {task_id}"
        )
        budget_cost = _positive_int(
            self.budget_cost, field=f"budget_cost for {task_id}"
        )
        queue_position = _non_negative_int(
            self.queue_position, field=f"queue_position for {task_id}"
        )
        retry_count = _non_negative_int(
            self.retry_count, field=f"retry_count for {task_id}"
        )
        retry_after = self.retry_after
        if retry_after is not None:
            retry_after = _non_negative_int(
                retry_after, field=f"retry_after for {task_id}"
            )
        object.__setattr__(self, "task_id", task_id)
        object.__setattr__(self, "priority", priority)
        object.__setattr__(self, "critical_path", critical_path)
        object.__setattr__(self, "wait_cycles", wait_cycles)
        object.__setattr__(self, "budget_cost", budget_cost)
        object.__setattr__(self, "queue_position", queue_position)
        object.__setattr__(self, "retry_count", retry_count)
        object.__setattr__(self, "retry_after", retry_after)

        contract_sha256 = _text(self.contract_sha256)
        if contract_sha256 and not HEX_SHA256_RE.fullmatch(contract_sha256):
            raise ValueError(f"worker pool contract_sha256 is invalid for {self.task_id}")
        object.__setattr__(self, "contract_sha256", contract_sha256)
        normalized_contract_sha256 = _text(self.normalized_contract_sha256)
        if normalized_contract_sha256 and not HEX_SHA256_RE.fullmatch(
            normalized_contract_sha256
        ):
            raise ValueError(
                f"worker pool normalized_contract_sha256 is invalid for {self.task_id}"
            )
        object.__setattr__(self, "normalized_contract_sha256", normalized_contract_sha256)
        if self.resource_claims:
            claims = _validated_resource_claims(self.resource_claims, task_id=self.task_id)
            names = tuple(name for name, _mode in claims)
            if len(names) != len(set(names)):
                raise ValueError(
                    f"worker pool resource claims must have unique names for {self.task_id}"
                )
            expected = tuple(sorted(names))
            if self.resources and self.resources != expected:
                raise ValueError(
                    f"worker pool resources do not match resource claims for {self.task_id}"
                )
            object.__setattr__(self, "resources", expected)
            object.__setattr__(self, "resource_claims", claims)
        elif self.resources:
            claims = _validated_resource_claims(
                ((name, "exclusive") for name in self.resources),
                task_id=self.task_id,
            )
            object.__setattr__(self, "resources", tuple(name for name, _mode in claims))
            object.__setattr__(self, "resource_claims", claims)
        derived_contract_sha256 = self.admission_claims_sha256
        if contract_sha256 and contract_sha256 != derived_contract_sha256:
            raise ValueError(
                f"worker pool contract_sha256 is not bound to admission claims for {self.task_id}"
            )
        object.__setattr__(self, "contract_sha256", derived_contract_sha256)

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "AdmissionCandidate":
        task_id = _text(value.get("task_id") or value.get("id"))
        if not task_id:
            raise ValueError("worker pool candidate task_id is required")
        raw_claims = value.get("resource_claims")
        raw_resources = value.get("resources")
        if raw_claims is not None:
            claims = _parse_resource_claims(raw_claims, task_id=task_id)
            if raw_resources is not None:
                resource_names = tuple(
                    name for name, _mode in _parse_resource_claims(raw_resources, task_id=task_id)
                )
                claim_names = tuple(name for name, _mode in claims)
                if resource_names != claim_names:
                    raise ValueError(
                        f"worker pool resources do not match resource claims for {task_id}"
                    )
        elif raw_resources is not None:
            claims = _parse_resource_claims(raw_resources, task_id=task_id)
        else:
            claims = ()
        retry_after = value.get("retry_after")
        if retry_after is not None:
            retry_after = _non_negative_int(retry_after, field=f"retry_after for {task_id}")
        supplied_contract_sha256 = _text(value.get("contract_sha256"))
        candidate = cls(
            task_id=task_id,
            priority=_priority(value.get("priority")),
            critical_path=_non_negative_int(
                value.get("critical_path", value.get("critical_path_length")),
                field=f"critical_path for {task_id}",
            ),
            wait_cycles=_non_negative_int(value.get("wait_cycles"), field=f"wait_cycles for {task_id}"),
            budget_cost=max(
                1,
                _non_negative_int(value.get("budget_cost"), field=f"budget_cost for {task_id}", default=1),
            ),
            resources=tuple(name for name, _mode in claims),
            resource_claims=claims,
            queue_position=_non_negative_int(
                value.get("queue_position"), field=f"queue_position for {task_id}"
            ),
            retry_count=_non_negative_int(value.get("retry_count"), field=f"retry_count for {task_id}"),
            retry_after=retry_after,
        )
        derived_contract_sha256 = candidate.admission_claims_sha256
        if supplied_contract_sha256 and not HEX_SHA256_RE.fullmatch(supplied_contract_sha256):
            raise ValueError(f"worker pool contract_sha256 is invalid for {task_id}")
        if supplied_contract_sha256 and supplied_contract_sha256 != derived_contract_sha256:
            raise ValueError(
                f"worker pool contract_sha256 is not bound to admission claims for {task_id}"
            )
        supplied_normalized = _text(value.get("normalized_contract_sha256"))
        if supplied_normalized and not HEX_SHA256_RE.fullmatch(supplied_normalized):
            raise ValueError(
                f"worker pool normalized_contract_sha256 is invalid for {task_id}"
            )
        if supplied_normalized:
            raise ValueError(
                f"worker pool normalized_contract_sha256 requires verified scheduler contracts for {task_id}"
            )
        return replace(candidate, contract_sha256=derived_contract_sha256)

    @classmethod
    def from_contract(cls, contract: Mapping[str, Any], *, queue_position: int = 0) -> "AdmissionCandidate":
        normalization = normalize_parallel_task_contract(dict(contract))
        normalized = normalization.payload
        claims = normalized.get("resource_claims", [])
        candidate = cls.from_mapping(
            {
                "task_id": normalized.get("task_id") or normalized.get("id"),
                "priority": contract.get("priority", 0),
                "critical_path": contract.get("critical_path", contract.get("critical_path_length", 0)),
                "wait_cycles": contract.get("wait_cycles", 0),
                "budget_cost": contract.get("budget_cost", 1),
                "resource_claims": claims,
                "queue_position": contract.get("queue_position", queue_position),
                "retry_count": contract.get("retry_count", 0),
                "retry_after": contract.get("retry_after"),
            }
        )
        return replace(
            candidate,
            normalized_contract_sha256=normalization.normalized_sha256,
        )

    def admission_claims_payload(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "priority": self.priority,
            "critical_path": self.critical_path,
            "budget_cost": self.budget_cost,
            "resources": list(self.resources),
            "resource_claims": [
                {"name": name, "mode": mode} for name, mode in self.resource_claims
            ],
        }

    @property
    def admission_claims_sha256(self) -> str:
        """Digest the immutable execution contract, excluding queue/retry metadata."""

        return canonical_payload_sha256(self.admission_claims_payload())

    def canonical_payload(self) -> dict[str, Any]:
        payload = {
            **self.admission_claims_payload(),
            "wait_cycles": self.wait_cycles,
            "queue_position": self.queue_position,
            "retry_count": self.retry_count,
            "retry_after": self.retry_after,
            "contract_sha256": self.contract_sha256,
        }
        if self.normalized_contract_sha256:
            payload["normalized_contract_sha256"] = self.normalized_contract_sha256
        return payload


@dataclass(frozen=True)
class WorkerAttempt:
    """Observed execution state; constructing one never claims a lease."""

    task_id: str
    worker_id: str
    lease_id: str
    attempt: int
    acquired_at: int
    lease_expires_at: int
    last_heartbeat_at: int
    status: str = "running"
    resources: tuple[str, ...] = ()
    contract_sha256: str = ""

    def __post_init__(self) -> None:
        task_id = _text(self.task_id)
        worker_id = _text(self.worker_id)
        lease_id = _text(self.lease_id)
        if not task_id or not worker_id or not lease_id:
            raise ValueError("worker pool attempts require task_id, worker_id, and lease_id")
        status = _text(self.status) or "running"
        if status not in VALID_ATTEMPT_STATUSES:
            raise ValueError(f"worker pool attempt status is unsupported: {status}")
        attempt = _positive_int(self.attempt, field=f"attempt for {task_id}")
        acquired_at = _non_negative_int(self.acquired_at, field=f"acquired_at for {task_id}")
        lease_expires_at = _positive_int(self.lease_expires_at, field=f"lease_expires_at for {task_id}")
        last_heartbeat_at = _non_negative_int(self.last_heartbeat_at, field=f"last_heartbeat_at for {task_id}")
        if not acquired_at <= last_heartbeat_at <= lease_expires_at or lease_expires_at <= acquired_at:
            raise ValueError(f"worker pool attempt timestamps are inconsistent for {task_id}")
        contract_sha256 = _text(self.contract_sha256)
        if contract_sha256 and not HEX_SHA256_RE.fullmatch(contract_sha256):
            raise ValueError(f"worker pool contract_sha256 is invalid for {task_id}")
        object.__setattr__(self, "task_id", task_id)
        object.__setattr__(self, "worker_id", worker_id)
        object.__setattr__(self, "lease_id", lease_id)
        object.__setattr__(self, "attempt", attempt)
        object.__setattr__(self, "acquired_at", acquired_at)
        object.__setattr__(self, "lease_expires_at", lease_expires_at)
        object.__setattr__(self, "last_heartbeat_at", last_heartbeat_at)
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "resources", _sorted_names(self.resources, field=f"resources for {task_id}"))
        object.__setattr__(self, "contract_sha256", contract_sha256)

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "WorkerAttempt":
        task_id = _text(value.get("task_id"))
        worker_id = _text(value.get("worker_id"))
        lease_id = _text(value.get("lease_id"))
        if not task_id or not worker_id or not lease_id:
            raise ValueError("worker pool attempts require task_id, worker_id, and lease_id")
        status = _text(value.get("status")) or "running"
        if status not in VALID_ATTEMPT_STATUSES:
            raise ValueError(f"worker pool attempt status is unsupported: {status}")
        acquired_at = _non_negative_int(value.get("acquired_at"), field=f"acquired_at for {task_id}")
        lease_expires_at = _positive_int(
            value.get("lease_expires_at"), field=f"lease_expires_at for {task_id}"
        )
        last_heartbeat_at = _non_negative_int(
            value.get("last_heartbeat_at"), field=f"last_heartbeat_at for {task_id}"
        )
        if not acquired_at <= last_heartbeat_at <= lease_expires_at or lease_expires_at <= acquired_at:
            raise ValueError(f"worker pool attempt timestamps are inconsistent for {task_id}")
        return cls(
            task_id=task_id,
            worker_id=worker_id,
            lease_id=lease_id,
            attempt=_positive_int(value.get("attempt"), field=f"attempt for {task_id}"),
            acquired_at=acquired_at,
            lease_expires_at=lease_expires_at,
            last_heartbeat_at=last_heartbeat_at,
            status=status,
            resources=_sorted_names(value.get("resources", []), field=f"resources for {task_id}"),
            contract_sha256=_text(value.get("contract_sha256")),
        )

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "worker_id": self.worker_id,
            "lease_id": self.lease_id,
            "attempt": self.attempt,
            "acquired_at": self.acquired_at,
            "lease_expires_at": self.lease_expires_at,
            "last_heartbeat_at": self.last_heartbeat_at,
            "status": self.status,
            "resources": list(self.resources),
            "contract_sha256": self.contract_sha256,
        }


@dataclass(frozen=True)
class RecoveryProposal:
    task_id: str
    worker_id: str
    lease_id: str
    action: str
    reason: str
    safe_to_retry: bool
    retry_after: int | None

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "worker_id": self.worker_id,
            "lease_id": self.lease_id,
            "action": self.action,
            "reason": self.reason,
            "safe_to_retry": self.safe_to_retry,
            "retry_after": self.retry_after,
        }


@dataclass(frozen=True)
class AdmissionDecision:
    task_id: str
    action: str
    reason: str
    blockers: tuple[str, ...]
    starvation_risk: bool
    attempt: int | None = None
    lease_id: str | None = None
    lease_expires_at: int | None = None
    heartbeat_deadline: int | None = None
    retry_after: int | None = None

    def __post_init__(self) -> None:
        if self.action not in VALID_DECISION_ACTIONS:
            raise ValueError(f"worker pool decision action is unsupported: {self.action}")

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "action": self.action,
            "reason": self.reason,
            "blockers": list(self.blockers),
            "starvation_risk": self.starvation_risk,
            "attempt": self.attempt,
            "lease_id": self.lease_id,
            "lease_expires_at": self.lease_expires_at,
            "heartbeat_deadline": self.heartbeat_deadline,
            "retry_after": self.retry_after,
        }


@dataclass(frozen=True)
class WorkerPoolPlan:
    decisions: tuple[AdmissionDecision, ...]
    recovery_proposals: tuple[RecoveryProposal, ...]
    admitted_task_ids: tuple[str, ...]
    admitted_contract_sha256: tuple[tuple[str, str], ...]
    worker_slots_used: int
    resource_slots_used: tuple[tuple[str, int], ...]
    policy: WorkerPoolPolicy
    frontier_sha256: str
    plan_sha256: str
    mutation_performed: bool = False
    dispatch_performed: bool = False

    @property
    def queued_task_ids(self) -> tuple[str, ...]:
        return tuple(item.task_id for item in self.decisions if item.action == "queued")

    @property
    def blocked_task_ids(self) -> tuple[str, ...]:
        return tuple(item.task_id for item in self.decisions if item.action == "blocked")

    @property
    def stale_task_ids(self) -> tuple[str, ...]:
        return tuple(item.task_id for item in self.decisions if item.action == "recover")

    def decision_for(self, task_id: str) -> AdmissionDecision:
        for item in self.decisions:
            if item.task_id == task_id:
                return item
        raise KeyError(task_id)

    def contract_sha256_for(self, task_id: str) -> str:
        for candidate_task_id, digest in self.admitted_contract_sha256:
            if candidate_task_id == task_id:
                return digest
        raise KeyError(task_id)

    def as_dict(self) -> dict[str, Any]:
        return {
            "interface_version": WORKER_POOL_INTERFACE_VERSION,
            "decisions": [item.canonical_payload for item in self.decisions],
            "recovery_proposals": [item.canonical_payload for item in self.recovery_proposals],
            "admitted_task_ids": list(self.admitted_task_ids),
            "admitted_contract_sha256": [
                {"task_id": task_id, "contract_sha256": digest}
                for task_id, digest in self.admitted_contract_sha256
            ],
            "worker_slots_used": self.worker_slots_used,
            "resource_slots_used": [
                {"name": name, "used": used} for name, used in self.resource_slots_used
            ],
            "policy": self.policy.canonical_payload,
            "frontier_sha256": self.frontier_sha256,
            "plan_sha256": self.plan_sha256,
            "mutation_performed": self.mutation_performed,
            "dispatch_performed": self.dispatch_performed,
        }


def _priority(value: object) -> int:
    if isinstance(value, bool):
        raise ValueError("worker pool priority cannot be boolean")
    if isinstance(value, int) and value >= 0:
        return value
    names = {"low": 1, "normal": 2, "high": 3, "urgent": 4, "critical": 4}
    name = _text(value).lower()
    if name in names:
        return names[name]
    if value is None:
        return 0
    raise ValueError(f"worker pool priority is unsupported: {value}")


def _frontier_candidates(
    frontier: SchedulerPlan | Iterable[Mapping[str, Any]],
    contracts: Iterable[Mapping[str, Any]] | None,
) -> tuple[AdmissionCandidate, ...]:
    if isinstance(frontier, SchedulerPlan):
        if contracts is None:
            raise ValueError("worker pool scheduler plans require contracts")
        contracts_by_id = {}
        for contract in contracts:
            candidate = AdmissionCandidate.from_contract(contract)
            if candidate.task_id in contracts_by_id:
                raise ValueError(f"worker pool contracts have duplicate task_id: {candidate.task_id}")
            contracts_by_id[candidate.task_id] = candidate
        scheduler_positions = {item.task_id: index for index, item in enumerate(frontier.decisions)}
        expected_task_ids = {decision.task_id for decision in frontier.decisions}
        supplied_task_ids = set(contracts_by_id)
        if supplied_task_ids != expected_task_ids:
            missing = sorted(expected_task_ids - supplied_task_ids)
            unexpected = sorted(supplied_task_ids - expected_task_ids)
            raise ValueError(
                "worker pool scheduler contract set mismatch: "
                f"missing={missing}, unexpected={unexpected}"
            )
        result: list[AdmissionCandidate] = []
        for decision in frontier.decisions:
            candidate = contracts_by_id[decision.task_id]
            if candidate.normalized_contract_sha256 != decision.contract_sha256:
                raise ValueError(
                    "worker pool scheduler contract digest mismatch for "
                    f"{decision.task_id}"
                )
            if not decision.selected:
                continue
            result.append(
                AdmissionCandidate(
                    task_id=candidate.task_id,
                    priority=decision.priority,
                    critical_path=decision.critical_path,
                    wait_cycles=decision.wait_cycles,
                    budget_cost=decision.budget_cost,
                    resources=candidate.resources,
                    resource_claims=candidate.resource_claims,
                    queue_position=scheduler_positions[decision.task_id],
                    retry_count=candidate.retry_count,
                    retry_after=candidate.retry_after,
                    contract_sha256=candidate.contract_sha256,
                    normalized_contract_sha256=candidate.normalized_contract_sha256,
                )
            )
        return tuple(result)
    if contracts is not None:
        raise ValueError("worker pool iterable frontiers cannot also receive contracts")
    return tuple(AdmissionCandidate.from_mapping(value) for value in frontier)


def _frontier_digest(frontier: SchedulerPlan | Iterable[Mapping[str, Any]], candidates: tuple[AdmissionCandidate, ...]) -> str:
    if isinstance(frontier, SchedulerPlan):
        return frontier.plan_sha256
    return canonical_payload_sha256({"candidates": [item.canonical_payload() for item in sorted(candidates, key=lambda x: x.task_id)]})


def _failure_anchor_for_task(attempts: Iterable[WorkerAttempt]) -> int | None:
    anchors: list[int] = []
    for attempt in attempts:
        if attempt.status in {"failed", "cancelled"}:
            anchors.append(attempt.last_heartbeat_at)
    return max(anchors) if anchors else None


def _terminal_retry_count(attempts: Iterable[WorkerAttempt]) -> int:
    terminal_attempts = [
        attempt.attempt
        for attempt in attempts
        if attempt.status in {"failed", "cancelled"}
    ]
    return max(terminal_attempts) if terminal_attempts else 0


def _next_attempt_number(
    candidate: AdmissionCandidate,
    *,
    historical_attempts: Mapping[str, int],
    stale_attempt: int | None = None,
) -> int:
    next_attempt = max(
        candidate.retry_count + 1,
        historical_attempts.get(candidate.task_id, 0) + 1,
    )
    if stale_attempt is not None:
        next_attempt = max(next_attempt, stale_attempt + 1)
    return next_attempt


def _retry_budget_exhausted(
    candidate: AdmissionCandidate,
    *,
    policy: WorkerPoolPolicy,
    attempt_number: int,
) -> bool:
    return (
        candidate.retry_count > policy.retry_budget
        or attempt_number > policy.retry_budget + 1
    )


def _authoritative_contract_sha256(candidate: AdmissionCandidate) -> str:
    """Dispatch identity prefers the scheduler-verified normalized contract."""

    digest = _text(candidate.normalized_contract_sha256)
    if digest:
        return digest
    return candidate.contract_sha256


def _attempt_bound_to_candidate(
    attempt: WorkerAttempt,
    candidate: AdmissionCandidate | None,
) -> bool:
    if candidate is None:
        return False
    digest = _text(attempt.contract_sha256)
    expected = _authoritative_contract_sha256(candidate)
    return bool(HEX_SHA256_RE.fullmatch(digest)) and digest == expected


def _contract_identity_reason(
    attempt: WorkerAttempt,
    candidate: AdmissionCandidate,
) -> str:
    digest = _text(attempt.contract_sha256)
    if not digest:
        return "contract_identity_missing"
    return "contract_identity_mismatch"


def _effective_retry_count(
    candidate: AdmissionCandidate,
    attempts: Iterable[WorkerAttempt],
) -> int:
    return max(candidate.retry_count, _terminal_retry_count(attempts))


def _retry_after(
    candidate: AdmissionCandidate,
    *,
    policy: WorkerPoolPolicy,
    failure_anchor: int | None = None,
    retry_count: int | None = None,
) -> int | None:
    if candidate.retry_after is not None:
        return candidate.retry_after
    effective_retry_count = (
        candidate.retry_count if retry_count is None else retry_count
    )
    if effective_retry_count <= 0 or policy.backoff_base_seconds == 0:
        return None
    if failure_anchor is None:
        return None
    delay = min(
        policy.backoff_max_seconds,
        policy.backoff_base_seconds * (2 ** min(effective_retry_count - 1, 20)),
    )
    return failure_anchor + delay


def _stale_reason(attempt: WorkerAttempt, *, now: int, policy: WorkerPoolPolicy) -> str | None:
    if attempt.status != "running":
        return None
    if now >= attempt.lease_expires_at:
        return "lease_expired"
    if now - attempt.last_heartbeat_at >= policy.heartbeat_timeout_seconds:
        return "heartbeat_timeout"
    return None


def _lease_id(
    frontier_sha256: str,
    candidate: AdmissionCandidate,
    *,
    attempt: int,
    issued_at: int,
    lease_expires_at: int,
    heartbeat_deadline: int,
) -> str:
    digest = canonical_payload_sha256(
        {
            "interface_version": WORKER_POOL_INTERFACE_VERSION,
            "frontier_sha256": frontier_sha256,
            "task_id": candidate.task_id,
            "contract_sha256": candidate.contract_sha256,
            "normalized_contract_sha256": candidate.normalized_contract_sha256,
            "attempt": attempt,
            "issued_at": issued_at,
            "lease_expires_at": lease_expires_at,
            "heartbeat_deadline": heartbeat_deadline,
        }
    )
    return digest


def _decision(
    candidate: AdmissionCandidate,
    action: str,
    reason: str,
    blockers: Iterable[str],
    *,
    policy: WorkerPoolPolicy,
    now: int,
    attempt: int | None = None,
    lease_id: str | None = None,
    retry_after: int | None = None,
) -> AdmissionDecision:
    return AdmissionDecision(
        task_id=candidate.task_id,
        action=action,
        reason=reason,
        blockers=tuple(sorted(set(blockers))),
        starvation_risk=candidate.wait_cycles >= policy.starvation_threshold,
        attempt=attempt,
        lease_id=lease_id,
        lease_expires_at=(now + policy.lease_ttl_seconds) if action == "admit" else None,
        heartbeat_deadline=(now + policy.heartbeat_timeout_seconds) if action == "admit" else None,
        retry_after=retry_after,
    )


def plan_worker_admission(
    frontier: SchedulerPlan | Iterable[Mapping[str, Any]],
    *,
    policy: WorkerPoolPolicy,
    now: int,
    contracts: Iterable[Mapping[str, Any]] | None = None,
    active_attempts: Iterable[WorkerAttempt | Mapping[str, Any]] = (),
) -> WorkerPoolPlan:
    """Return a bounded, replay-stable admission and recovery proposal."""

    now = _non_negative_int(now, field="now")
    candidates = _frontier_candidates(frontier, contracts)
    by_task: dict[str, AdmissionCandidate] = {}
    for candidate in candidates:
        if candidate.task_id in by_task:
            raise ValueError(f"worker pool frontier has duplicate task_id: {candidate.task_id}")
        by_task[candidate.task_id] = candidate
    attempts = tuple(
        item if isinstance(item, WorkerAttempt) else WorkerAttempt.from_mapping(item)
        for item in active_attempts
    )
    attempts_by_task: dict[str, list[WorkerAttempt]] = {}
    seen_leases: set[str] = set()
    duplicate_tasks: set[str] = set()
    duplicate_leases: set[str] = set()
    for attempt in attempts:
        if attempt.lease_id in seen_leases:
            duplicate_leases.add(attempt.lease_id)
        seen_leases.add(attempt.lease_id)
        attempts_by_task.setdefault(attempt.task_id, []).append(attempt)
    active_attempts_by_task = {
        task_id: [item for item in items if item.status == "running"]
        for task_id, items in attempts_by_task.items()
    }
    active_attempts_by_task = {
        task_id: items for task_id, items in active_attempts_by_task.items() if items
    }
    duplicate_tasks = {
        task_id for task_id, items in active_attempts_by_task.items() if len(items) > 1
    }
    # Terminal history is meaningful only for the exact contract currently at
    # the frontier. A prior contract may reuse a task_id, but its failures must
    # not consume this contract's retry budget, backoff, or attempt sequence.
    bound_attempts_by_task = {
        task_id: [
            item
            for item in attempts_by_task.get(task_id, ())
            if _attempt_bound_to_candidate(item, candidate)
        ]
        for task_id, candidate in by_task.items()
    }
    conflicting_observation_tasks: set[str] = set()
    for task_id, all_task_attempts in attempts_by_task.items():
        task_attempts = (
            bound_attempts_by_task.get(task_id, [])
            if task_id in by_task
            else all_task_attempts
        )
        ordered_attempts = sorted(
            task_attempts,
            key=lambda item: (item.attempt, item.acquired_at, item.lease_id),
        )
        if len({item.attempt for item in ordered_attempts}) != len(ordered_attempts):
            conflicting_observation_tasks.add(task_id)
            continue
        for prior_attempt, next_attempt in zip(ordered_attempts, ordered_attempts[1:]):
            if (
                prior_attempt.status not in {"failed", "cancelled"}
                or next_attempt.acquired_at < prior_attempt.last_heartbeat_at
            ):
                conflicting_observation_tasks.add(task_id)
                break
    conflicting_observation_tasks.difference_update(duplicate_tasks)
    for task_id, task_attempts in attempts_by_task.items():
        if any(attempt.lease_id in duplicate_leases for attempt in task_attempts):
            conflicting_observation_tasks.discard(task_id)
    frontier_sha256 = _frontier_digest(frontier, candidates)
    recovery: list[RecoveryProposal] = []
    decisions: dict[str, AdmissionDecision] = {}
    worker_slots_used = 0
    resource_slots: dict[str, int] = {}
    exclusive_occupied: set[str] = set()
    historical_attempts = {
        task_id: max(item.attempt for item in items)
        for task_id, items in bound_attempts_by_task.items()
        if items
    }
    for attempt in attempts:
        if attempt.acquired_at > now or attempt.last_heartbeat_at > now:
            raise ValueError(
                f"worker pool attempt timestamps are inconsistent for {attempt.task_id}"
            )
        if attempt.status == "running":
            candidate = by_task.get(attempt.task_id)
            if candidate is not None and _attempt_bound_to_candidate(attempt, candidate):
                if attempt.resources != candidate.resources:
                    raise ValueError(
                        "worker pool active attempt resources do not match frontier claims "
                        f"for {attempt.task_id}"
                    )
            worker_slots_used += 1
            bound = candidate is not None and _attempt_bound_to_candidate(attempt, candidate)
            for resource in attempt.resources:
                mode = _claim_mode_for(candidate, resource) if bound and candidate is not None else "exclusive"
                _occupy_resource(
                    resource,
                    mode,
                    resource_slots=resource_slots,
                    exclusive_occupied=exclusive_occupied,
                )
        stale_reason = _stale_reason(attempt, now=now, policy=policy)
        if stale_reason:
            candidate = by_task.get(attempt.task_id)
            frontier_authorized = _attempt_bound_to_candidate(attempt, candidate)
            candidate = candidate or AdmissionCandidate(
                task_id=attempt.task_id,
                priority=0,
                critical_path=0,
                wait_cycles=0,
                budget_cost=1,
                resources=attempt.resources,
                retry_count=attempt.attempt,
            )
            attempt_number = _next_attempt_number(
                candidate,
                historical_attempts=historical_attempts,
                stale_attempt=attempt.attempt,
            )
            safe_to_retry = frontier_authorized and not _retry_budget_exhausted(
                candidate,
                policy=policy,
                attempt_number=attempt_number,
            )
            retry_after = now if safe_to_retry else None
            recovery.append(
                RecoveryProposal(
                    task_id=attempt.task_id,
                    worker_id=attempt.worker_id,
                    lease_id=attempt.lease_id,
                    action="reclaim_lease",
                    reason=stale_reason,
                    safe_to_retry=safe_to_retry,
                    retry_after=retry_after,
                )
            )
            decisions[attempt.task_id] = _decision(
                candidate,
                "recover",
                stale_reason,
                (
                    f"lease:{attempt.lease_id}",
                    "capacity_recovery_pending",
                    *(("frontier_admission_missing",) if not frontier_authorized else ()),
                ),
                policy=policy,
                now=now,
                attempt=attempt_number,
                lease_id=attempt.lease_id,
                retry_after=retry_after,
            )
        elif attempt.status == "running" and attempt.task_id in by_task:
            candidate = by_task[attempt.task_id]
            if _attempt_bound_to_candidate(attempt, candidate):
                decisions[attempt.task_id] = _decision(
                    candidate,
                    "already_running",
                    "active_attempt",
                    (f"lease:{attempt.lease_id}",),
                    policy=policy,
                    now=now,
                    attempt=attempt.attempt,
                    lease_id=attempt.lease_id,
                )
            else:
                decisions[attempt.task_id] = _decision(
                    candidate,
                    "blocked",
                    _contract_identity_reason(attempt, candidate),
                    (
                        f"lease:{attempt.lease_id}",
                        f"attempt_contract:{attempt.contract_sha256 or 'missing'}",
                        f"frontier_contract:{_authoritative_contract_sha256(candidate)}",
                    ),
                    policy=policy,
                    now=now,
                    attempt=attempt.attempt,
                    lease_id=attempt.lease_id,
                )

    for task_id in sorted(by_task):
        if task_id in decisions or task_id in conflicting_observation_tasks:
            continue
        candidate = by_task[task_id]
        completed_attempts = [
            item
            for item in attempts_by_task.get(task_id, ())
            if item.status == "completed"
            and item.lease_id not in duplicate_leases
            and _attempt_bound_to_candidate(item, candidate)
        ]
        if not completed_attempts:
            continue
        chosen = max(completed_attempts, key=lambda item: (item.attempt, item.lease_id))
        decisions[task_id] = _decision(
            candidate,
            "blocked",
            "successful_attempt_observed",
            (f"attempt:{chosen.attempt}", f"lease:{chosen.lease_id}"),
            policy=policy,
            now=now,
            attempt=chosen.attempt,
        )

    for task_id in sorted(attempts_by_task):
        task_attempts = active_attempts_by_task.get(task_id, [])
        if not task_attempts:
            continue
        duplicate_lease_for_task = any(item.lease_id in duplicate_leases for item in task_attempts)
        if task_id not in by_task or (len(task_attempts) < 2 and not duplicate_lease_for_task):
            continue
        candidate = by_task[task_id]
        lease_blockers = tuple(sorted({f"lease:{item.lease_id}" for item in task_attempts}))
        stale = any(_stale_reason(item, now=now, policy=policy) for item in task_attempts)
        decisions[task_id] = _decision(
            candidate,
            "recover" if stale else "blocked",
            "duplicate_claim",
            lease_blockers + (("capacity_recovery_pending",) if stale else ()),
            policy=policy,
            now=now,
            attempt=_next_attempt_number(
                candidate,
                historical_attempts=historical_attempts,
            ),
        )

    for task_id in sorted(conflicting_observation_tasks & by_task.keys()):
        candidate = by_task[task_id]
        decisions[task_id] = _decision(
            candidate,
            "blocked",
            "mixed_attempt_observations",
            tuple(
                sorted(
                    f"status:{item.status}"
                    for item in bound_attempts_by_task[task_id]
                )
            ),
            policy=policy,
            now=now,
            attempt=_next_attempt_number(
                candidate,
                historical_attempts=historical_attempts,
            ),
        )

    observed_capacity_blockers: list[str] = []
    if worker_slots_used > policy.max_workers:
        observed_capacity_blockers.append(f"workers:{worker_slots_used}/{policy.max_workers}")
    for resource, used in sorted(resource_slots.items()):
        capacity = policy.capacity_for(resource)
        if used > capacity:
            observed_capacity_blockers.append(f"resource:{resource}:{used}/{capacity}")

    ranked = sorted(
        candidates,
        key=lambda item: (
            -(1 if item.wait_cycles >= policy.starvation_threshold else 0),
            -item.priority,
            -item.critical_path,
            -item.wait_cycles,
            item.queue_position,
            item.task_id,
        ),
    )
    admitted: list[str] = []
    for candidate in ranked:
        if candidate.task_id in decisions:
            continue
        if candidate.task_id in conflicting_observation_tasks:
            decisions[candidate.task_id] = _decision(
                candidate,
                "blocked",
                "mixed_attempt_observations",
                tuple(
                    sorted(
                        f"status:{item.status}"
                        for item in bound_attempts_by_task[candidate.task_id]
                    )
                ),
                policy=policy,
                now=now,
                attempt=_next_attempt_number(
                    candidate,
                    historical_attempts=historical_attempts,
                ),
            )
            continue
        blockers: list[str] = []
        attempt_number = _next_attempt_number(
            candidate,
            historical_attempts=historical_attempts,
        )
        task_attempts = bound_attempts_by_task.get(candidate.task_id, ())
        effective_retry_count = _effective_retry_count(candidate, task_attempts)
        failure_anchor = _failure_anchor_for_task(task_attempts)
        retry_anchor_missing = (
            effective_retry_count > 0
            and policy.backoff_base_seconds > 0
            and candidate.retry_after is None
            and failure_anchor is None
        )
        retry_after = _retry_after(
            candidate,
            policy=policy,
            failure_anchor=failure_anchor,
            retry_count=effective_retry_count,
        )
        if _retry_budget_exhausted(
            candidate,
            policy=policy,
            attempt_number=attempt_number,
        ):
            decisions[candidate.task_id] = _decision(
                candidate,
                "blocked",
                "retry_budget_exhausted",
                (
                    f"retry_budget:{policy.retry_budget}",
                    f"attempt:{attempt_number}",
                ),
                policy=policy,
                now=now,
                attempt=attempt_number,
            )
            continue
        if observed_capacity_blockers:
            decisions[candidate.task_id] = _decision(
                candidate,
                "blocked",
                "observed_capacity_exceeded",
                tuple(observed_capacity_blockers),
                policy=policy,
                now=now,
                attempt=attempt_number,
            )
            continue
        if retry_anchor_missing:
            decisions[candidate.task_id] = _decision(
                candidate,
                "blocked",
                "retry_anchor_missing",
                (
                    f"retry_count:{effective_retry_count}",
                    "retry_after_or_failure_timestamp_required",
                ),
                policy=policy,
                now=now,
                attempt=attempt_number,
            )
            continue
        if retry_after is not None and retry_after > now:
            decisions[candidate.task_id] = _decision(
                candidate,
                "queued",
                "retry_backoff",
                (f"retry_after:{retry_after}",),
                policy=policy,
                now=now,
                attempt=attempt_number,
                retry_after=retry_after,
            )
            continue
        historical_task_attempts = attempts_by_task.get(candidate.task_id, [])
        if candidate.task_id in duplicate_tasks or any(
            attempt.lease_id in duplicate_leases
            for attempt in historical_task_attempts
        ):
            decisions[candidate.task_id] = _decision(
                candidate,
                "blocked",
                "duplicate_claim",
                tuple(
                    sorted(
                        {f"lease:{attempt.lease_id}" for attempt in historical_task_attempts}
                        | {f"duplicate_lease:{lease_id}" for lease_id in duplicate_leases}
                    )
                ),
                policy=policy,
                now=now,
                attempt=attempt_number,
            )
            continue
        if worker_slots_used >= policy.max_workers:
            decisions[candidate.task_id] = _decision(
                candidate,
                "queued",
                "worker_capacity",
                (f"workers:{worker_slots_used}/{policy.max_workers}",),
                policy=policy,
                now=now,
                attempt=attempt_number,
            )
            continue
        blockers.extend(
            _resource_admission_blockers(
                candidate,
                resource_slots=resource_slots,
                exclusive_occupied=exclusive_occupied,
                policy=policy,
            )
        )
        if blockers:
            exclusive = any(blocker.endswith(":exclusive") for blocker in blockers)
            decisions[candidate.task_id] = _decision(
                candidate,
                "queued",
                "resource_exclusive" if exclusive else "resource_capacity",
                blockers,
                policy=policy,
                now=now,
                attempt=attempt_number,
            )
            continue
        lease_expires_at = now + policy.lease_ttl_seconds
        heartbeat_deadline = now + policy.heartbeat_timeout_seconds
        lease_id = _lease_id(
            frontier_sha256,
            candidate,
            attempt=attempt_number,
            issued_at=now,
            lease_expires_at=lease_expires_at,
            heartbeat_deadline=heartbeat_deadline,
        )
        decisions[candidate.task_id] = _decision(
            candidate,
            "admit",
            "capacity_available",
            (),
            policy=policy,
            now=now,
            attempt=attempt_number,
            lease_id=lease_id,
        )
        admitted.append(candidate.task_id)
        worker_slots_used += 1
        for name, mode in candidate.resource_claims:
            _occupy_resource(
                name,
                mode,
                resource_slots=resource_slots,
                exclusive_occupied=exclusive_occupied,
            )

    resource_slots_used = tuple(sorted(resource_slots.items()))
    ordered_decisions = tuple(decisions[task_id] for task_id in sorted(decisions))
    unsafe_retry_tasks: set[str] = set(conflicting_observation_tasks)
    unsafe_retry_tasks.update(duplicate_tasks)
    for task_id, items in attempts_by_task.items():
        if any(item.lease_id in duplicate_leases for item in items):
            unsafe_retry_tasks.add(task_id)
    for task_id, decision in decisions.items():
        if decision.reason in {
            "mixed_attempt_observations",
            "duplicate_claim",
            "successful_attempt_observed",
        }:
            unsafe_retry_tasks.add(task_id)
    if unsafe_retry_tasks:
        recovery = [
            RecoveryProposal(
                task_id=item.task_id,
                worker_id=item.worker_id,
                lease_id=item.lease_id,
                action=item.action,
                reason=item.reason,
                safe_to_retry=False,
                retry_after=None,
            )
            if item.task_id in unsafe_retry_tasks
            else item
            for item in recovery
        ]
    recovery = sorted(recovery, key=lambda item: (item.task_id, item.lease_id))
    admitted_contract_sha256 = tuple(
        (task_id, _authoritative_contract_sha256(by_task[task_id]))
        for task_id in sorted(admitted)
    )
    payload = {
        "interface_version": WORKER_POOL_INTERFACE_VERSION,
        "decisions": [item.canonical_payload for item in ordered_decisions],
        "recovery_proposals": [item.canonical_payload for item in recovery],
        "admitted_task_ids": admitted,
        "admitted_contract_sha256": [
            {"task_id": task_id, "contract_sha256": digest}
            for task_id, digest in admitted_contract_sha256
        ],
        "worker_slots_used": worker_slots_used,
        "resource_slots_used": [{"name": name, "used": used} for name, used in resource_slots_used],
        "policy": policy.canonical_payload,
        "frontier_sha256": frontier_sha256,
        "mutation_performed": False,
        "dispatch_performed": False,
    }
    return WorkerPoolPlan(
        decisions=ordered_decisions,
        recovery_proposals=tuple(recovery),
        admitted_task_ids=tuple(admitted),
        admitted_contract_sha256=admitted_contract_sha256,
        worker_slots_used=worker_slots_used,
        resource_slots_used=resource_slots_used,
        policy=policy,
        frontier_sha256=frontier_sha256,
        plan_sha256=canonical_payload_sha256(payload),
    )


__all__ = [
    "AdmissionCandidate",
    "AdmissionDecision",
    "RecoveryProposal",
    "WORKER_POOL_INTERFACE_VERSION",
    "WorkerAttempt",
    "WorkerPoolPlan",
    "WorkerPoolPolicy",
    "plan_worker_admission",
]
