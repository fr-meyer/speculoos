"""No-write proposal of dependency and conflict-aware parallel task stages.

This planner only rearranges declared schema-0.2 task contracts. Estimates affect
ranking, never scope or authority; every proposed serialization edge cites the
existing claim conflict that requires it.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import sys
from typing import Any, Iterable, Mapping

from .conflict_reservations import ConflictGraph, build_conflict_graph
from .task_metadata import (
    TASK_ID_RE,
    canonical_payload_sha256,
    task_contract_payload_sha256,
    validate_task_contract,
)


@dataclass(frozen=True)
class TaskEstimate:
    """Human-revisable scheduling hints, not permission to run a task."""

    estimated_minutes: int
    estimated_review_lines: int


@dataclass(frozen=True)
class ProposalEdge:
    before: str
    after: str
    kind: str
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class StageDelay:
    task_id: str
    after_stage: int
    reason: str
    blocked_by: tuple[str, ...]


@dataclass(frozen=True)
class DecompositionProposal:
    contract_digests: tuple[tuple[str, str], ...]
    conflict_graph_sha256: str
    completed_task_ids: tuple[str, ...]
    declared_edges: tuple[ProposalEdge, ...]
    serialization_edges: tuple[ProposalEdge, ...]
    stages: tuple[tuple[str, ...], ...]
    stage_delays: tuple[StageDelay, ...]
    critical_path_minutes: int
    projected_stage_minutes: int
    test_coupling: tuple[tuple[str, str, tuple[str, ...]], ...]
    proposal_sha256: str
    human_review_required: bool = True
    mutation_performed: bool = False


def _dependencies(contract: dict[str, Any], task_id: str) -> tuple[tuple[str, str], ...]:
    raw = contract.get("dependencies")
    if not isinstance(raw, list):
        raise ValueError(f"task {task_id} requires explicit dependencies")
    result: list[tuple[str, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError(f"task {task_id} dependency must be an object")
        episode_id, dependency_id = item.get("episode_id"), item.get("task_id")
        if not isinstance(episode_id, str) or not TASK_ID_RE.fullmatch(episode_id):
            raise ValueError(f"task {task_id} dependency episode_id is invalid")
        if not isinstance(dependency_id, str) or not TASK_ID_RE.fullmatch(dependency_id):
            raise ValueError(f"task {task_id} dependency task_id is invalid")
        result.append((episode_id, dependency_id))
    if len(result) != len(set(result)):
        raise ValueError(f"task {task_id} has duplicate dependency bindings")
    return tuple(sorted(result))


def _validation_commands(contract: dict[str, Any]) -> tuple[str, ...]:
    raw = contract.get("validation", [])
    if not isinstance(raw, list) or any(not isinstance(item, str) for item in raw):
        raise ValueError("task validation must be a string list")
    return tuple(sorted(set(raw)))


def _critical_tails(
    task_ids: tuple[str, ...],
    dependencies: Mapping[str, tuple[str, ...]],
    estimates: Mapping[str, TaskEstimate],
) -> dict[str, int]:
    dependents: dict[str, set[str]] = {task_id: set() for task_id in task_ids}
    for task_id, predecessors in dependencies.items():
        for predecessor in predecessors:
            dependents[predecessor].add(task_id)
    memo: dict[str, int] = {}
    visiting: set[str] = set()

    def tail(task_id: str) -> int:
        if task_id in visiting:
            raise ValueError("task dependencies contain a cycle")
        if task_id not in memo:
            visiting.add(task_id)
            memo[task_id] = estimates[task_id].estimated_minutes + max(
                (tail(child) for child in dependents[task_id]), default=0,
            )
            visiting.remove(task_id)
        return memo[task_id]

    for task_id in task_ids:
        tail(task_id)
    return memo


def _conflict_reasons(graph: ConflictGraph, left: str, right: str) -> tuple[str, ...]:
    return tuple(sorted({
        f"{item.kind}:{item.reason}:{item.left_claim}:{item.right_claim}"
        for item in graph.conflicts
        if {item.left_task_id, item.right_task_id} == {left, right}
    }))


def plan_parallel_decomposition(
    contracts: Iterable[dict[str, Any]],
    estimates: Mapping[str, TaskEstimate],
    *,
    max_parallel: int,
    resource_limits: Mapping[str, int] | None = None,
) -> DecompositionProposal:
    """Propose stages and explain every dependency and claim serialization edge.

    The caller may change the estimates and rerun, or reject this proposal.
    This function does not materialize dependencies, reserve paths, or dispatch.
    """
    if isinstance(max_parallel, bool) or not isinstance(max_parallel, int) or max_parallel < 1:
        raise ValueError("max_parallel must be a positive integer")
    items = tuple(contracts)
    if any(not isinstance(item, dict) for item in items):
        raise ValueError("task contracts must be objects")
    for item in items:
        errors = validate_task_contract(item)
        if errors or item.get("schema_version") != "0.2":
            raise ValueError(
                "planner requires valid source-bound schema-0.2 task contracts: "
                + "; ".join(errors or ("schema_version must be 0.2",))
            )
    graph = build_conflict_graph(items)
    task_ids = tuple(task.task_id for task in graph.tasks)
    limits = dict(resource_limits or {})
    if any(
        not isinstance(name, str)
        or not name
        or isinstance(limit, bool)
        or not isinstance(limit, int)
        or limit < 1
        for name, limit in limits.items()
    ):
        raise ValueError("resource limits must use names and positive integer capacities")
    shared_names = {
        resource.name
        for task in graph.tasks
        for resource in task.resource_claims
        if resource.mode == "shared"
    }
    if shared_names - set(limits):
        raise ValueError("shared resource claims require explicit capacity limits")
    by_id = {
        (item.get("task_id") or item.get("id")): item
        for item in items
    }
    if set(by_id) != set(task_ids) or len(by_id) != len(items):
        raise ValueError("task contract identities do not match their claims")
    if set(estimates) != set(task_ids):
        raise ValueError("estimates must cover exactly the proposed tasks")
    for task_id, estimate in estimates.items():
        if not isinstance(estimate, TaskEstimate):
            raise ValueError(f"task {task_id} estimate is invalid")
        if (
            isinstance(estimate.estimated_minutes, bool)
            or not isinstance(estimate.estimated_minutes, int)
            or not 1 <= estimate.estimated_minutes <= 10_080
            or isinstance(estimate.estimated_review_lines, bool)
            or not isinstance(estimate.estimated_review_lines, int)
            or not 0 <= estimate.estimated_review_lines <= 100_000
        ):
            raise ValueError(f"task {task_id} estimate is out of bounds")
    episode_ids = {
        task_id: by_id[task_id].get("episode_id") for task_id in task_ids
    }
    if any(
        not isinstance(value, str) or not TASK_ID_RE.fullmatch(value)
        for value in episode_ids.values()
    ):
        raise ValueError("every task requires a safe episode_id")
    statuses = {task_id: by_id[task_id].get("status", "planned") for task_id in task_ids}
    if any(value not in {"planned", "ready", "completed"} for value in statuses.values()):
        raise ValueError("proposal requires planned, ready, or completed task status")
    completed = {task_id for task_id, value in statuses.items() if value == "completed"}
    active_ids = tuple(task_id for task_id in task_ids if task_id not in completed)
    dependencies: dict[str, tuple[str, ...]] = {}
    declared_edges: list[ProposalEdge] = []
    for task_id in task_ids:
        bindings = _dependencies(by_id[task_id], task_id)
        for episode_id, predecessor in bindings:
            if predecessor not in episode_ids:
                raise ValueError(f"task {task_id} has an unknown dependency: {predecessor}")
            if episode_ids[predecessor] != episode_id:
                raise ValueError(f"task {task_id} dependency episode binding differs: {predecessor}")
            if predecessor == task_id:
                raise ValueError(f"task {task_id} depends on itself")
            declared_edges.append(ProposalEdge(
                predecessor, task_id, "declared_dependency",
                (f"episode:{episode_id}",),
            ))
        dependencies[task_id] = tuple(sorted(predecessor for _, predecessor in bindings))
    if any(
        predecessor not in completed
        for task_id in completed for predecessor in dependencies[task_id]
    ):
        raise ValueError("completed task depends on unfinished work")
    active_dependencies = {
        task_id: tuple(predecessor for predecessor in dependencies[task_id]
                       if predecessor not in completed)
        for task_id in active_ids
    }
    tails = _critical_tails(active_ids, active_dependencies, estimates)
    validation = {task_id: _validation_commands(by_id[task_id]) for task_id in task_ids}
    coupling = tuple(
        (left, right, shared)
        for index, left in enumerate(task_ids)
        for right in task_ids[index + 1:]
        if (shared := tuple(sorted(
            canonical_payload_sha256(command)
            for command in set(validation[left]) & set(validation[right])
        )))
    )
    pending = set(active_ids)
    staged: set[str] = set(completed)
    claims = {task.task_id: task for task in graph.tasks}
    risk_score = {
        "parallel_frontier": 0,
        "feature_to_dev": 1,
        "serial_train": 2,
        "manual_gate": 3,
    }
    stages: list[tuple[str, ...]] = []
    delays: list[StageDelay] = []
    while pending:
        ready = sorted(task_id for task_id in pending if set(dependencies[task_id]) <= staged)
        if not ready:
            raise ValueError("task dependencies contain a cycle")
        # Prefer the longest downstream path, then fewer immediate conflicts
        # and smaller review size. All safety edges still come from claims.
        ranked = sorted(
            ready,
            key=lambda task_id: (
                -tails[task_id],
                len(set(graph.neighbors(task_id)) & set(ready)),
                sum(
                    bool(set(validation[task_id]) & set(validation[other]))
                    for other in ready if other != task_id
                ),
                estimates[task_id].estimated_review_lines,
                risk_score.get(claims[task_id].integration_class, 4),
                task_id,
            ),
        )
        selected: list[str] = []
        resource_usage: dict[str, int] = {}
        for task_id in ranked:
            if selected and (
                claims[task_id].integration_class in {"serial_train", "manual_gate"}
                or any(
                    claims[item].integration_class in {"serial_train", "manual_gate"}
                    for item in selected
                )
            ):
                delays.append(StageDelay(
                    task_id, len(stages), "integration_class_serial", tuple(selected),
                ))
                continue
            if len(selected) >= max_parallel:
                delays.append(StageDelay(task_id, len(stages), "max_parallel", tuple(selected)))
                continue
            conflicts = tuple(
                selected_id for selected_id in selected
                if selected_id in graph.neighbors(task_id)
            )
            if conflicts:
                delays.append(StageDelay(task_id, len(stages), "claim_conflict", conflicts))
                continue
            shared = (
                resource.name
                for resource in claims[task_id].resource_claims
                if resource.mode == "shared"
            )
            shared_names_for_task = tuple(shared)
            at_capacity = tuple(
                sorted(name for name in shared_names_for_task
                       if resource_usage.get(name, 0) >= limits[name])
            )
            if at_capacity:
                delays.append(StageDelay(task_id, len(stages), "resource_capacity", at_capacity))
                continue
            selected.append(task_id)
            for name in shared_names_for_task:
                resource_usage[name] = resource_usage.get(name, 0) + 1
        stage = tuple(sorted(selected))
        if not stage:
            raise ValueError("no conflict-free task stage could be selected")
        stages.append(stage)
        pending.difference_update(stage)
        staged.update(stage)
    stage_index = {
        task_id: index for index, stage in enumerate(stages) for task_id in stage
    }
    serialization_edges: list[ProposalEdge] = []
    for left_index, left in enumerate(active_ids):
        for right in active_ids[left_index + 1:]:
            reasons = _conflict_reasons(graph, left, right)
            if not reasons:
                continue
            if stage_index[left] == stage_index[right]:
                raise ValueError("conflicting tasks were placed in one stage")
            before, after = (left, right) if stage_index[left] < stage_index[right] else (right, left)
            serialization_edges.append(ProposalEdge(before, after, "claim_serialization", reasons))
    declared = tuple(sorted(declared_edges, key=lambda edge: (edge.before, edge.after, edge.reasons)))
    serialized = tuple(sorted(serialization_edges, key=lambda edge: (edge.before, edge.after, edge.reasons)))
    candidate_dependencies = {
        task_id: set(active_dependencies[task_id]) for task_id in active_ids
    }
    for edge in serialized:
        candidate_dependencies[edge.after].add(edge.before)
    candidate_tails = _critical_tails(
        active_ids,
        {task_id: tuple(sorted(values)) for task_id, values in candidate_dependencies.items()},
        estimates,
    )
    contract_digests = tuple(
        (task_id, task_contract_payload_sha256(by_id[task_id])) for task_id in task_ids
    )
    payload = {
        "interface": "parallel-decomposition-proposal-v1",
        "contracts": contract_digests,
        "conflict_graph_sha256": graph.graph_sha256,
        "completed_task_ids": sorted(completed),
        "resource_limits": sorted(limits.items()),
        "estimates": [
            (task_id, estimates[task_id].estimated_minutes, estimates[task_id].estimated_review_lines)
            for task_id in task_ids
        ],
        "declared_edges": [vars(edge) for edge in declared],
        "serialization_edges": [vars(edge) for edge in serialized],
        "stages": stages,
        "stage_delays": [vars(item) for item in delays],
        "test_coupling": coupling,
    }
    return DecompositionProposal(
        contract_digests=contract_digests,
        conflict_graph_sha256=graph.graph_sha256,
        completed_task_ids=tuple(sorted(completed)),
        declared_edges=declared,
        serialization_edges=serialized,
        stages=tuple(stages),
        stage_delays=tuple(delays),
        critical_path_minutes=max(candidate_tails.values(), default=0),
        projected_stage_minutes=sum(
            max(estimates[task_id].estimated_minutes for task_id in stage)
            for stage in stages
        ),
        test_coupling=coupling,
        proposal_sha256=canonical_payload_sha256(payload),
    )


def plan_document(document: dict[str, Any]) -> dict[str, Any]:
    """Turn a JSON request into a reviewable, no-write proposal report."""
    if not isinstance(document, dict) or set(document) != {
        "contracts", "estimates", "max_parallel", "resource_limits",
    }:
        raise ValueError("planner request must have contracts, estimates, max_parallel, resource_limits")
    raw_estimates = document["estimates"]
    if not isinstance(raw_estimates, dict) or any(
        not isinstance(value, dict) or set(value) != {
            "estimated_minutes", "estimated_review_lines",
        }
        for value in raw_estimates.values()
    ):
        raise ValueError("planner estimates must contain bounded minutes and review lines")
    if not isinstance(document["contracts"], list) or not isinstance(document["resource_limits"], dict):
        raise ValueError("planner contracts and resource_limits must be structured")
    estimates = {
        task_id: TaskEstimate(**value) for task_id, value in raw_estimates.items()
    }
    proposal = plan_parallel_decomposition(
        document["contracts"], estimates,
        max_parallel=document["max_parallel"],
        resource_limits=document["resource_limits"],
    )
    return {
        "status": "proposal",
        **asdict(proposal),
    }


def main() -> int:
    try:
        document = json.load(sys.stdin)
        report = plan_document(document)
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "blocked", "reason": str(exc)}, sort_keys=True))
        return 2
    print(json.dumps(report, sort_keys=True))
    return 0


__all__ = [
    "TaskEstimate",
    "ProposalEdge",
    "StageDelay",
    "DecompositionProposal",
    "plan_parallel_decomposition",
    "plan_document",
    "main",
]


if __name__ == "__main__":
    raise SystemExit(main())
