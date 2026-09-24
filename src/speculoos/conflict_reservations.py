"""Deterministic conflict graphs and replay-safe lane reservations.

This module is intentionally pure: it reads normalized task-contract claims,
builds a pre-execution conflict graph, and greedily reserves a deterministic
conflict-free frontier. It does not create worktrees, acquire external leases,
or dispatch workers.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
from typing import Any, Iterable

from .task_contracts import normalize_parallel_task_contract, validate_task_contract_claims
from .task_metadata import TASK_ID_RE, canonical_payload_sha256

CLAIM_KINDS = ("read", "write", "generated")


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _safe_path(value: object) -> bool:
    text = _text(value)
    if not text or text.startswith("/") or "\\" in text:
        return False
    return all(part not in {"", ".", ".."} for part in text.split("/"))


def _path_overlap(left: str, right: str) -> bool:
    return left == right or left.startswith(right + "/") or right.startswith(left + "/")


def _sorted_unique(values: Iterable[str]) -> tuple[str, ...]:
    return tuple(sorted({value for value in values if value}))


@dataclass(frozen=True)
class ResourceClaim:
    name: str
    mode: str


@dataclass(frozen=True)
class TaskClaims:
    """Canonical claims used for conflict detection and reservation identity."""

    task_id: str
    read_paths: tuple[str, ...]
    exclusive_write_paths: tuple[str, ...]
    generated_namespaces: tuple[str, ...]
    resource_claims: tuple[ResourceClaim, ...]
    integration_class: str

    def __post_init__(self) -> None:
        resource_names = [item.name for item in self.resource_claims]
        if len(resource_names) != len(set(resource_names)):
            raise ValueError("task claims must have unique resource names")

    @classmethod
    def from_contract(cls, contract: dict[str, Any]) -> "TaskClaims":
        errors = validate_task_contract_claims(contract)
        if errors:
            raise ValueError("; ".join(errors))
        normalized = normalize_parallel_task_contract(contract).payload
        task_id = _text(normalized.get("task_id") or normalized.get("id"))
        if not TASK_ID_RE.fullmatch(task_id):
            raise ValueError("task contract task_id must be a path-safe id")
        paths = {
            "read_paths": normalized.get("read_paths", []),
            "exclusive_write_paths": normalized.get("exclusive_write_paths", []),
            "generated_namespaces": normalized.get("generated_namespaces", []),
        }
        invalid = [
            f"{field} contains an unsafe path"
            for field, values in paths.items()
            if not isinstance(values, list) or not all(_safe_path(value) for value in values)
        ]
        if invalid:
            raise ValueError("; ".join(invalid))
        resources = normalized.get("resource_claims", [])
        if not isinstance(resources, list):
            raise ValueError("resource_claims must be a list")
        resource_claims: list[ResourceClaim] = []
        for item in resources:
            if not isinstance(item, dict):
                raise ValueError("resource_claims must contain objects")
            name, mode = _text(item.get("name")), _text(item.get("mode"))
            if not name or not mode:
                raise ValueError("resource claims require name and mode")
            resource_claims.append(ResourceClaim(name=name, mode=mode))
        resource_claims.sort(key=lambda item: (item.name, item.mode))
        return cls(
            task_id=task_id,
            read_paths=_sorted_unique(paths["read_paths"]),
            exclusive_write_paths=_sorted_unique(paths["exclusive_write_paths"]),
            generated_namespaces=_sorted_unique(paths["generated_namespaces"]),
            resource_claims=tuple(resource_claims),
            integration_class=_text(normalized.get("integration_class")) or "feature_to_dev",
        )

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "read_paths": list(self.read_paths),
            "exclusive_write_paths": list(self.exclusive_write_paths),
            "generated_namespaces": list(self.generated_namespaces),
            "resource_claims": [
                {"name": item.name, "mode": item.mode} for item in self.resource_claims
            ],
            "integration_class": self.integration_class,
        }

    @property
    def reservation_id(self) -> str:
        """Stable identity for this task's claims across replayed planning."""

        return canonical_payload_sha256(
            {"interface": "conflict-reservations-v1", "claims": self.canonical_payload}
        )


@dataclass(frozen=True)
class ClaimConflict:
    left_task_id: str
    right_task_id: str
    kind: str
    key: str
    left_claim: str
    right_claim: str
    reason: str

    @property
    def identity(self) -> tuple[str, str, str, str, str, str, str]:
        return (
            self.left_task_id,
            self.right_task_id,
            self.kind,
            self.key,
            self.left_claim,
            self.right_claim,
            self.reason,
        )


@dataclass(frozen=True)
class ConflictGraph:
    tasks: tuple[TaskClaims, ...]
    conflicts: tuple[ClaimConflict, ...]
    adjacency: tuple[tuple[str, tuple[str, ...]], ...]
    graph_sha256: str

    def conflicts_for(self, task_id: str) -> tuple[ClaimConflict, ...]:
        return tuple(
            conflict
            for conflict in self.conflicts
            if task_id in {conflict.left_task_id, conflict.right_task_id}
        )

    def neighbors(self, task_id: str) -> tuple[str, ...]:
        for candidate, neighbors in self.adjacency:
            if candidate == task_id:
                return neighbors
        return ()


@dataclass(frozen=True)
class ReservationDecision:
    task_id: str
    reservation_id: str
    reserved: bool
    reason: str
    blocked_by: tuple[str, ...] = ()


@dataclass(frozen=True)
class ReservationPlan:
    decisions: tuple[ReservationDecision, ...]
    graph_sha256: str
    plan_sha256: str

    @property
    def reserved_task_ids(self) -> tuple[str, ...]:
        return tuple(item.task_id for item in self.decisions if item.reserved)

    @property
    def rejected_task_ids(self) -> tuple[str, ...]:
        return tuple(item.task_id for item in self.decisions if not item.reserved)


def _path_conflicts(left: TaskClaims, right: TaskClaims) -> list[ClaimConflict]:
    left_sources = [(path, "read") for path in left.read_paths]
    left_sources += [(path, "write") for path in left.exclusive_write_paths]
    left_sources += [(path, "generated") for path in left.generated_namespaces]
    right_sources = [(path, "read") for path in right.read_paths]
    right_sources += [(path, "write") for path in right.exclusive_write_paths]
    right_sources += [(path, "generated") for path in right.generated_namespaces]
    conflicts: list[ClaimConflict] = []
    for left_path, left_kind in left_sources:
        for right_path, right_kind in right_sources:
            if not _path_overlap(left_path, right_path):
                continue
            if left_kind == right_kind == "read":
                continue
            reason = "write-read" if {left_kind, right_kind} == {"read", "write"} else "path-exclusive"
            conflicts.append(
                ClaimConflict(
                    left_task_id=left.task_id,
                    right_task_id=right.task_id,
                    kind="path",
                    key=min(left_path, right_path),
                    left_claim=f"{left_kind}:{left_path}",
                    right_claim=f"{right_kind}:{right_path}",
                    reason=reason,
                )
            )
    return conflicts


def _resource_conflicts(left: TaskClaims, right: TaskClaims) -> list[ClaimConflict]:
    conflicts: list[ClaimConflict] = []
    right_by_name = {item.name: item for item in right.resource_claims}
    for left_resource in left.resource_claims:
        right_resource = right_by_name.get(left_resource.name)
        if right_resource is None or left_resource.mode == right_resource.mode == "shared":
            continue
        conflicts.append(
            ClaimConflict(
                left_task_id=left.task_id,
                right_task_id=right.task_id,
                kind="resource",
                key=left_resource.name,
                left_claim=f"{left_resource.mode}:{left_resource.name}",
                right_claim=f"{right_resource.mode}:{right_resource.name}",
                reason="resource-exclusive",
            )
        )
    return conflicts


def build_conflict_graph(contracts: Iterable[dict[str, Any] | TaskClaims]) -> ConflictGraph:
    """Build a deterministic pre-execution graph from task contracts."""

    task_claims = tuple(
        sorted(
            (
                contract
                if isinstance(contract, TaskClaims)
                else TaskClaims.from_contract(contract)
                for contract in contracts
            ),
            key=lambda item: item.task_id,
        )
    )
    task_ids = [item.task_id for item in task_claims]
    if len(set(task_ids)) != len(task_ids):
        raise ValueError("task contracts must have unique task_id values")
    conflicts: list[ClaimConflict] = []
    for left, right in combinations(task_claims, 2):
        conflicts.extend(_path_conflicts(left, right))
        conflicts.extend(_resource_conflicts(left, right))
    conflicts = sorted(set(conflicts), key=lambda item: item.identity)
    adjacency = tuple(
        (
            task.task_id,
            tuple(
                sorted(
                    {
                        conflict.right_task_id
                        if conflict.left_task_id == task.task_id
                        else conflict.left_task_id
                        for conflict in conflicts
                        if task.task_id in {conflict.left_task_id, conflict.right_task_id}
                    }
                )
            ),
        )
        for task in task_claims
    )
    graph_payload = {
        "tasks": [task.canonical_payload for task in task_claims],
        "conflicts": [conflict.identity for conflict in conflicts],
        "adjacency": adjacency,
    }
    return ConflictGraph(
        tasks=task_claims,
        conflicts=tuple(conflicts),
        adjacency=adjacency,
        graph_sha256=canonical_payload_sha256(graph_payload),
    )


def reserve_conflict_free(
    graph: ConflictGraph,
    candidate_task_ids: Iterable[str] | None = None,
    *,
    max_parallel: int | None = None,
    already_reserved: Iterable[str] = (),
) -> ReservationPlan:
    """Greedily reserve the largest deterministic conflict-free prefix.

    The task-id order is the tie-breaker. A caller can replay the same graph,
    candidate set, and existing reservations to obtain byte-identical plan
    identity; this function itself performs no external lease mutation.
    """

    known = {task.task_id: task for task in graph.tasks}
    candidates = sorted(set(candidate_task_ids) if candidate_task_ids is not None else known)
    unknown = sorted(set(candidates) - set(known))
    if unknown:
        raise ValueError("unknown candidate task_id values: " + ", ".join(unknown))
    if max_parallel is not None and max_parallel < 1:
        raise ValueError("max_parallel must be positive when provided")
    existing = set(already_reserved)
    unknown_existing = sorted(existing - set(known))
    if unknown_existing:
        raise ValueError("unknown already_reserved task_id values: " + ", ".join(unknown_existing))
    accepted: list[str] = []
    occupied = set(existing)
    decisions: list[ReservationDecision] = []
    for task_id in candidates:
        task = known[task_id]
        if task_id in existing:
            decisions.append(
                ReservationDecision(task_id, task.reservation_id, False, "already_reserved")
            )
            continue
        if max_parallel is not None and len(accepted) >= max_parallel:
            decisions.append(
                ReservationDecision(task_id, task.reservation_id, False, "max_parallel")
            )
            continue
        blocked_by = tuple(sorted(set(graph.neighbors(task_id)).intersection(occupied)))
        if blocked_by:
            decisions.append(
                ReservationDecision(
                    task_id,
                    task.reservation_id,
                    False,
                    "conflict",
                    blocked_by,
                )
            )
            continue
        accepted.append(task_id)
        occupied.add(task_id)
        decisions.append(ReservationDecision(task_id, task.reservation_id, True, "reserved"))
    payload = {
        "interface": "conflict-reservations-v1",
        "graph_sha256": graph.graph_sha256,
        "candidate_task_ids": candidates,
        "max_parallel": max_parallel,
        "already_reserved": sorted(existing),
        "decisions": [
            {
                "task_id": item.task_id,
                "reservation_id": item.reservation_id,
                "reserved": item.reserved,
                "reason": item.reason,
                "blocked_by": list(item.blocked_by),
            }
            for item in decisions
        ],
    }
    return ReservationPlan(
        decisions=tuple(decisions),
        graph_sha256=graph.graph_sha256,
        plan_sha256=canonical_payload_sha256(payload),
    )


__all__ = [
    "CLAIM_KINDS",
    "ClaimConflict",
    "ConflictGraph",
    "ReservationDecision",
    "ReservationPlan",
    "ResourceClaim",
    "TaskClaims",
    "build_conflict_graph",
    "reserve_conflict_free",
]
