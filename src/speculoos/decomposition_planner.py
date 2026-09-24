"""Pure, deterministic dependency-frontier planning for task contracts.

The planner owns no leases and dispatches no workers. It explains why a task
is ready or serialized so a later scheduler can combine this DAG result with
policy, resource, and path reservations.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from .task_contracts import normalize_parallel_task_contract, validate_task_contract_claims
from .task_metadata import TASK_ID_RE, canonical_payload_sha256

TERMINAL_SUCCESS_STATUSES = {"completed"}
TERMINAL_NON_SUCCESS_STATUSES = {"blocked", "skipped"}
SELECTABLE_STATUSES = {"planned", "ready"}
PENDING_STATUSES = SELECTABLE_STATUSES | {"in_progress"}
VALID_STATUSES = TERMINAL_SUCCESS_STATUSES | TERMINAL_NON_SUCCESS_STATUSES | PENDING_STATUSES


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


@dataclass(frozen=True)
class PlannedTask:
    task_id: str
    episode_id: str
    status: str
    dependencies: tuple[tuple[str, str], ...]
    integration_class: str

    @classmethod
    def from_contract(cls, contract: dict[str, Any]) -> "PlannedTask":
        if not isinstance(contract, dict):
            raise ValueError("task contract must be an object")
        errors = validate_task_contract_claims(contract)
        if errors:
            raise ValueError("; ".join(errors))
        normalized = normalize_parallel_task_contract(contract).payload
        task_id = _text(normalized.get("task_id") or normalized.get("id"))
        episode_id = _text(normalized.get("episode_id") or normalized.get("id") or task_id)
        status = _text(normalized.get("status")) or "planned"
        if not TASK_ID_RE.fullmatch(task_id):
            raise ValueError("task contract task_id must be a path-safe id")
        if not TASK_ID_RE.fullmatch(episode_id):
            raise ValueError(f"task {task_id} episode_id must be a path-safe id")
        if status not in VALID_STATUSES:
            raise ValueError(f"task {task_id} status is unsupported: {status}")
        dependencies = normalized.get("dependencies", [])
        if not isinstance(dependencies, list):
            raise ValueError(f"task {task_id} dependencies must be a list")
        dependency_bindings: set[tuple[str, str]] = set()
        for dependency in dependencies:
            if not isinstance(dependency, dict):
                raise ValueError(f"task {task_id} dependencies must contain objects")
            dependency_id = _text(dependency.get("task_id"))
            dependency_episode = _text(dependency.get("episode_id"))
            if not TASK_ID_RE.fullmatch(dependency_id):
                raise ValueError(f"task {task_id} has an unsafe dependency task_id")
            if not TASK_ID_RE.fullmatch(dependency_episode):
                raise ValueError(f"task {task_id} has an unsafe dependency episode_id")
            dependency_bindings.add((dependency_episode, dependency_id))
        return cls(
            task_id=task_id,
            episode_id=episode_id,
            status=status,
            dependencies=tuple(sorted(dependency_bindings)),
            integration_class=_text(normalized.get("integration_class")) or "feature_to_dev",
        )

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "episode_id": self.episode_id,
            "status": self.status,
            "dependencies": [
                {"episode_id": episode_id, "task_id": dependency_id}
                for episode_id, dependency_id in self.dependencies
            ],
            "integration_class": self.integration_class,
        }


@dataclass(frozen=True)
class FrontierDecision:
    task_id: str
    status: str
    selected: bool
    reason: str
    blockers: tuple[str, ...] = ()


@dataclass(frozen=True)
class FrontierPlan:
    tasks: tuple[PlannedTask, ...]
    decisions: tuple[FrontierDecision, ...]
    errors: tuple[str, ...]
    graph_sha256: str
    plan_sha256: str

    @property
    def ready_task_ids(self) -> tuple[str, ...]:
        return tuple(item.task_id for item in self.decisions if item.selected)

    @property
    def blocked_task_ids(self) -> tuple[str, ...]:
        return tuple(item.task_id for item in self.decisions if not item.selected)

    def decision_for(self, task_id: str) -> FrontierDecision:
        for decision in self.decisions:
            if decision.task_id == task_id:
                return decision
        raise KeyError(task_id)


def _cycle_nodes(tasks: dict[str, PlannedTask]) -> set[str]:
    # Kahn's residual set also contains every descendant of a cycle. Walk the
    # dependency graph with an explicit recursion stack so only nodes that are
    # members of a directed cycle receive cycle status.
    state: dict[str, int] = {task_id: 0 for task_id in tasks}
    stack: list[str] = []
    cycles: set[str] = set()

    def visit(task_id: str) -> None:
        if state[task_id] == 2:
            return
        if state[task_id] == 1:
            try:
                start = stack.index(task_id)
            except ValueError:
                start = 0
            cycles.update(stack[start:])
            return
        state[task_id] = 1
        stack.append(task_id)
        for _, dependency_id in sorted(tasks[task_id].dependencies):
            if dependency_id in tasks:
                visit(dependency_id)
        stack.pop()
        state[task_id] = 2

    for task_id in sorted(tasks):
        visit(task_id)
    return cycles


def _dependency_blockers(task: PlannedTask, tasks: dict[str, PlannedTask], cycles: set[str]) -> tuple[str, ...]:
    blockers: list[str] = []
    for dependency_episode, dependency_id in task.dependencies:
        dependency = tasks.get(dependency_id)
        if dependency is None:
            blockers.append(f"unknown:{dependency_id}")
        elif dependency_episode != dependency.episode_id:
            blockers.append(
                f"episode:{dependency_id}:{dependency_episode}!={dependency.episode_id}"
            )
        elif dependency_id in cycles:
            blockers.append(f"cycle:{dependency_id}")
        elif dependency.status in TERMINAL_SUCCESS_STATUSES:
            continue
        elif dependency.status in TERMINAL_NON_SUCCESS_STATUSES:
            blockers.append(f"failed:{dependency_id}:{dependency.status}")
        else:
            blockers.append(f"pending:{dependency_id}:{dependency.status}")
    return tuple(sorted(blockers))


def _decision_for_blocked(task: PlannedTask, blockers: tuple[str, ...]) -> FrontierDecision:
    if not blockers:
        return FrontierDecision(task.task_id, task.status, False, f"task_status:{task.status}")
    if any(item.startswith("unknown:") for item in blockers):
        reason = "unknown_dependency"
    elif any(item.startswith("episode:") for item in blockers):
        reason = "dependency_episode_mismatch"
    elif any(item.startswith("cycle:") for item in blockers):
        reason = "dependency_cycle"
    elif any(item.startswith("failed:") for item in blockers):
        reason = "dependency_failed"
    else:
        reason = "dependency_pending"
    return FrontierDecision(task.task_id, task.status, False, reason, blockers)


def plan_ready_frontier(
    contracts: Iterable[dict[str, Any] | PlannedTask],
    *,
    max_parallel: int | None = None,
    allow_manual_gate: bool = False,
    serial_only_task_ids: Iterable[str] = (),
    enforce_serial_frontier: bool = True,
) -> FrontierPlan:
    """Return the largest deterministic dependency-ready frontier.

    Tasks are considered in task-id order. Completed tasks are retained in the
    output as non-selected evidence; planned tasks with unsatisfied, unknown,
    or cyclic dependencies receive explicit blockers. `manual_gate` tasks stay
    blocked unless explicitly allowed. `serial_train` tasks and policy-listed
    serial tasks occupy the frontier alone, making the serialization visible
    rather than silently shrinking the result. Policy-aware callers can set
    `enforce_serial_frontier=False` to receive dependency-only readiness and
    apply stricter budget, resource, and capacity checks before serialization.
    """

    if max_parallel is not None and max_parallel < 1:
        raise ValueError("max_parallel must be positive when provided")
    task_list = tuple(
        sorted(
            (
                task if isinstance(task, PlannedTask) else PlannedTask.from_contract(task)
                for task in contracts
            ),
            key=lambda item: item.task_id,
        )
    )
    task_ids = [task.task_id for task in task_list]
    if len(set(task_ids)) != len(task_ids):
        raise ValueError("task contracts must have unique task_id values")
    tasks = {task.task_id: task for task in task_list}
    serial_policy = set(serial_only_task_ids)
    invalid_serial = sorted(serial_policy - set(tasks))
    errors = tuple(f"unknown serial_only_task_id:{task_id}" for task_id in invalid_serial)
    cycles = _cycle_nodes(tasks)
    graph_payload = {"tasks": [task.canonical_payload for task in task_list]}
    graph_sha256 = canonical_payload_sha256(graph_payload)

    preferred_serial_task_id = (
        next(
            (
                task.task_id
                for task in task_list
                if (
                    task.task_id in serial_policy
                    or task.integration_class in {"serial_train", "manual_gate"}
                )
                and task.status in SELECTABLE_STATUSES
                and (task.integration_class != "manual_gate" or allow_manual_gate)
                and not _dependency_blockers(task, tasks, cycles)
            ),
            None,
        )
        if enforce_serial_frontier
        else None
    )
    decisions: list[FrontierDecision] = []
    selected: list[str] = []
    serial_selected = False
    for task in task_list:
        if task.status in TERMINAL_SUCCESS_STATUSES:
            decisions.append(FrontierDecision(task.task_id, task.status, False, "completed"))
            continue
        blockers = _dependency_blockers(task, tasks, cycles)
        if task.task_id in cycles and not any(item.startswith("cycle:") for item in blockers):
            blockers = tuple(sorted((*blockers, f"cycle:{task.task_id}")))
        if blockers:
            decisions.append(_decision_for_blocked(task, blockers))
            continue
        if task.status in TERMINAL_NON_SUCCESS_STATUSES:
            decisions.append(FrontierDecision(task.task_id, task.status, False, f"task_status:{task.status}"))
            continue
        if task.status not in SELECTABLE_STATUSES:
            decisions.append(
                FrontierDecision(task.task_id, task.status, False, f"task_status:{task.status}")
            )
            continue
        if task.integration_class == "manual_gate" and not allow_manual_gate:
            decisions.append(
                FrontierDecision(task.task_id, task.status, False, "manual_gate_required")
            )
            continue
        is_serial = enforce_serial_frontier and (
            task.task_id in serial_policy
            or task.integration_class in {"serial_train", "manual_gate"}
        )
        if preferred_serial_task_id is not None:
            if task.task_id == preferred_serial_task_id:
                selected.append(task.task_id)
                serial_selected = True
                decisions.append(FrontierDecision(task.task_id, task.status, True, "ready"))
            else:
                decisions.append(
                    FrontierDecision(
                        task.task_id, task.status, False, "serial_frontier", (preferred_serial_task_id,)
                    )
                )
            continue
        if serial_selected:
            decisions.append(
                FrontierDecision(task.task_id, task.status, False, "serial_frontier", (selected[0],))
            )
            continue
        if is_serial and selected:
            decisions.append(
                FrontierDecision(task.task_id, task.status, False, "serial_frontier", tuple(selected))
            )
            continue
        if max_parallel is not None and len(selected) >= max_parallel:
            decisions.append(FrontierDecision(task.task_id, task.status, False, "max_parallel"))
            continue
        selected.append(task.task_id)
        if is_serial:
            serial_selected = True
        decisions.append(FrontierDecision(task.task_id, task.status, True, "ready"))

    plan_payload = {
        "interface": "decomposition-planner-v1",
        "graph_sha256": graph_sha256,
        "max_parallel": max_parallel,
        "allow_manual_gate": allow_manual_gate,
        "serial_only_task_ids": sorted(serial_policy),
        "enforce_serial_frontier": enforce_serial_frontier,
        "errors": list(errors),
        "decisions": [
            {
                "task_id": item.task_id,
                "status": item.status,
                "selected": item.selected,
                "reason": item.reason,
                "blockers": list(item.blockers),
            }
            for item in decisions
        ],
    }
    return FrontierPlan(
        tasks=task_list,
        decisions=tuple(decisions),
        errors=errors,
        graph_sha256=graph_sha256,
        plan_sha256=canonical_payload_sha256(plan_payload),
    )


__all__ = [
    "FrontierDecision",
    "FrontierPlan",
    "PENDING_STATUSES",
    "SELECTABLE_STATUSES",
    "PlannedTask",
    "TERMINAL_NON_SUCCESS_STATUSES",
    "TERMINAL_SUCCESS_STATUSES",
    "VALID_STATUSES",
    "plan_ready_frontier",
]
