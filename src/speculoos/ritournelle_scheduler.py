"""Deterministic ready-frontier scheduler for Ritournelle contracts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from .conflict_reservations import build_conflict_graph
from .decomposition_planner import plan_ready_frontier
from .task_contracts import normalize_parallel_task_contract
from .task_metadata import canonical_payload_sha256

SCHEDULER_INTERFACE_VERSION = "1"
READY_FRONTIER_SCHEDULER_INTERFACE_VERSION = "4"
_PRIORITY_NAMES = {"critical": 4, "urgent": 4, "high": 3, "normal": 2, "low": 1}


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _positive_int(value: object, *, field: str, default: int = 0) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"scheduler {field} must be a non-negative integer")
    return value


def _priority(value: object) -> int:
    if value is None:
        return 0
    if isinstance(value, bool):
        raise ValueError("scheduler priority must be an integer or known name")
    if isinstance(value, int):
        return value
    name = _text(value).lower()
    if name in _PRIORITY_NAMES:
        return _PRIORITY_NAMES[name]
    raise ValueError(f"scheduler priority is unsupported: {name or 'missing'}")


@dataclass(frozen=True)
class SchedulerPolicy:
    max_parallel: int
    budget_remaining: int | None = None
    available_resources: tuple[str, ...] | None = None
    allow_manual_gate: bool = False
    starvation_threshold: int = 3

    def __post_init__(self) -> None:
        if self.max_parallel < 1:
            raise ValueError("scheduler max_parallel must be positive")
        if self.budget_remaining is not None and self.budget_remaining < 0:
            raise ValueError("scheduler budget_remaining must be non-negative")
        if self.starvation_threshold < 1:
            raise ValueError("scheduler starvation_threshold must be positive")
        if self.available_resources is not None and any(
            not _text(resource) for resource in self.available_resources
        ):
            raise ValueError("scheduler available_resources must contain non-empty names")

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "max_parallel": self.max_parallel,
            "budget_remaining": self.budget_remaining,
            "available_resources": (
                None
                if self.available_resources is None
                else sorted(self.available_resources)
            ),
            "allow_manual_gate": self.allow_manual_gate,
            "starvation_threshold": self.starvation_threshold,
        }


@dataclass(frozen=True)
class SchedulingFacts:
    task_id: str
    priority: int
    critical_path: int
    wait_cycles: int
    budget_cost: int
    resources: tuple[str, ...]
    integration_class: str
    contract_sha256: str

    @classmethod
    def from_contract(cls, contract: Mapping[str, Any]) -> "SchedulingFacts":
        normalization = normalize_parallel_task_contract(dict(contract))
        normalized = normalization.payload
        task_id = _text(normalized.get("task_id") or normalized.get("id"))
        resources = normalized.get("resource_claims", [])
        if not isinstance(resources, list):
            raise ValueError(f"scheduler resource_claims must be a list for {task_id}")
        resource_names: set[str] = set()
        for resource in resources:
            if not isinstance(resource, Mapping):
                raise ValueError(f"scheduler resource claim must be an object for {task_id}")
            name = _text(resource.get("name"))
            if not name:
                raise ValueError(f"scheduler resource claim name is required for {task_id}")
            resource_names.add(name)
        return cls(
            task_id=task_id,
            priority=_priority(contract.get("priority")),
            critical_path=_positive_int(
                contract.get("critical_path_length", contract.get("critical_path")),
                field="critical_path",
            ),
            wait_cycles=_positive_int(contract.get("wait_cycles"), field="wait_cycles"),
            budget_cost=max(1, _positive_int(contract.get("budget_cost"), field="budget_cost", default=1)),
            resources=tuple(sorted(resource_names)),
            integration_class=_text(normalized.get("integration_class")) or "feature_to_dev",
            contract_sha256=normalization.normalized_sha256,
        )


@dataclass(frozen=True)
class SchedulerDecision:
    task_id: str
    selected: bool
    reason: str
    blockers: tuple[str, ...]
    priority: int
    critical_path: int
    wait_cycles: int
    budget_cost: int
    starvation_risk: bool
    contract_sha256: str

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "selected": self.selected,
            "reason": self.reason,
            "blockers": list(self.blockers),
            "priority": self.priority,
            "critical_path": self.critical_path,
            "wait_cycles": self.wait_cycles,
            "budget_cost": self.budget_cost,
            "starvation_risk": self.starvation_risk,
            "contract_sha256": self.contract_sha256,
        }


@dataclass(frozen=True)
class SchedulerPlan:
    decisions: tuple[SchedulerDecision, ...]
    selected_task_ids: tuple[str, ...]
    budget_used: int
    policy: SchedulerPolicy
    graph_sha256: str
    plan_sha256: str
    mutation_performed: bool = False
    dispatch_allowed: bool = False

    @property
    def starvation_risk_task_ids(self) -> tuple[str, ...]:
        return tuple(item.task_id for item in self.decisions if item.starvation_risk)

    @property
    def blocked_task_ids(self) -> tuple[str, ...]:
        return tuple(item.task_id for item in self.decisions if not item.selected)

    def decision_for(self, task_id: str) -> SchedulerDecision:
        for decision in self.decisions:
            if decision.task_id == task_id:
                return decision
        raise KeyError(task_id)

    def as_dict(self) -> dict[str, Any]:
        return {
            "interface_version": READY_FRONTIER_SCHEDULER_INTERFACE_VERSION,
            "selected_task_ids": list(self.selected_task_ids),
            "budget_used": self.budget_used,
            "policy": self.policy.canonical_payload,
            "graph_sha256": self.graph_sha256,
            "plan_sha256": self.plan_sha256,
            "mutation_performed": self.mutation_performed,
            "dispatch_allowed": self.dispatch_allowed,
            "decisions": [item.canonical_payload for item in self.decisions],
        }


def _blocked_decision(
    facts: SchedulingFacts,
    reason: str,
    blockers: Iterable[str] = (),
    *,
    threshold: int,
) -> SchedulerDecision:
    blocker_tuple = tuple(sorted(set(blockers)))
    return SchedulerDecision(
        task_id=facts.task_id,
        selected=False,
        reason=reason,
        blockers=blocker_tuple,
        priority=facts.priority,
        critical_path=facts.critical_path,
        wait_cycles=facts.wait_cycles,
        budget_cost=facts.budget_cost,
        starvation_risk=facts.wait_cycles >= threshold,
        contract_sha256=facts.contract_sha256,
    )


def _selected_decision(facts: SchedulingFacts, *, threshold: int) -> SchedulerDecision:
    return SchedulerDecision(
        task_id=facts.task_id,
        selected=True,
        reason="selected",
        blockers=(),
        priority=facts.priority,
        critical_path=facts.critical_path,
        wait_cycles=facts.wait_cycles,
        budget_cost=facts.budget_cost,
        starvation_risk=facts.wait_cycles >= threshold,
        contract_sha256=facts.contract_sha256,
    )


def select_ready_frontier(
    contracts: Iterable[Mapping[str, Any]],
    *,
    policy: SchedulerPolicy,
) -> SchedulerPlan:
    """Select a replay-stable dependency-ready, conflict-free frontier."""

    contract_list = [dict(contract) for contract in contracts]
    facts_by_id: dict[str, SchedulingFacts] = {}
    for contract in contract_list:
        facts = SchedulingFacts.from_contract(contract)
        if facts.task_id in facts_by_id:
            raise ValueError(f"scheduler contracts must have unique task_id values: {facts.task_id}")
        facts_by_id[facts.task_id] = facts
    dependency_plan = plan_ready_frontier(
        contract_list,
        max_parallel=None,
        allow_manual_gate=policy.allow_manual_gate,
        enforce_serial_frontier=False,
    )
    dependency_decisions = {item.task_id: item for item in dependency_plan.decisions}
    graph = build_conflict_graph(contract_list)
    eligible = [
        facts
        for task_id, facts in facts_by_id.items()
        if dependency_decisions[task_id].selected
    ]
    eligible.sort(key=lambda item: (-item.priority, -item.critical_path, -item.wait_cycles, item.task_id))
    selected: list[str] = []
    decisions: dict[str, SchedulerDecision] = {}
    budget_used = 0
    serial_selected = False
    preferred_serial_id = next(
        (
            item.task_id
            for item in eligible
            if item.integration_class in {"serial_train", "manual_gate"}
            and (
                policy.budget_remaining is None
                or item.budget_cost <= policy.budget_remaining
            )
            and (
                policy.available_resources is None
                or set(item.resources).issubset(policy.available_resources)
            )
        ),
        None,
    )
    for facts in eligible:
        if preferred_serial_id is not None and facts.task_id != preferred_serial_id:
            decisions[facts.task_id] = _blocked_decision(
                facts,
                "serial_frontier",
                (preferred_serial_id,),
                threshold=policy.starvation_threshold,
            )
            continue
        if len(selected) >= policy.max_parallel:
            decisions[facts.task_id] = _blocked_decision(
                facts, "max_parallel", threshold=policy.starvation_threshold
            )
            continue
        if policy.budget_remaining is not None and budget_used + facts.budget_cost > policy.budget_remaining:
            decisions[facts.task_id] = _blocked_decision(
                facts, "budget_exhausted", threshold=policy.starvation_threshold
            )
            continue
        if policy.available_resources is not None:
            missing_resources = tuple(
                sorted(set(facts.resources) - set(policy.available_resources))
            )
            if missing_resources:
                decisions[facts.task_id] = _blocked_decision(
                    facts,
                    "resource_unavailable",
                    (f"resource:{resource}" for resource in missing_resources),
                    threshold=policy.starvation_threshold,
                )
                continue
        conflict_blockers = tuple(sorted(set(graph.neighbors(facts.task_id)).intersection(selected)))
        if conflict_blockers:
            decisions[facts.task_id] = _blocked_decision(
                facts, "conflict", conflict_blockers, threshold=policy.starvation_threshold
            )
            continue
        is_serial = facts.integration_class in {"serial_train", "manual_gate"}
        if serial_selected or (is_serial and selected):
            decisions[facts.task_id] = _blocked_decision(
                facts, "serial_frontier", selected, threshold=policy.starvation_threshold
            )
            continue
        selected.append(facts.task_id)
        budget_used += facts.budget_cost
        if is_serial:
            serial_selected = True
        decisions[facts.task_id] = _selected_decision(facts, threshold=policy.starvation_threshold)

    for task_id, dependency_decision in dependency_decisions.items():
        if task_id in decisions:
            continue
        facts = facts_by_id[task_id]
        decisions[task_id] = _blocked_decision(
            facts,
            dependency_decision.reason,
            dependency_decision.blockers,
            threshold=policy.starvation_threshold,
        )
    ordered_decisions = tuple(decisions[task_id] for task_id in sorted(decisions))
    payload = {
        "interface_version": READY_FRONTIER_SCHEDULER_INTERFACE_VERSION,
        "policy": policy.canonical_payload,
        "graph_sha256": graph.graph_sha256,
        "selected_task_ids": selected,
        "budget_used": budget_used,
        "decisions": [item.canonical_payload for item in ordered_decisions],
        "mutation_performed": False,
        "dispatch_allowed": False,
    }
    return SchedulerPlan(
        decisions=ordered_decisions,
        selected_task_ids=tuple(selected),
        budget_used=budget_used,
        policy=policy,
        graph_sha256=graph.graph_sha256,
        plan_sha256=canonical_payload_sha256(payload),
    )


def select_next_contract(
    contracts: list[Any],
    completed_task_ids: list[str],
    requested_task_id: str = "",
) -> dict[str, Any] | None:
    """Backward-compatible single-contract selector for the legacy CLI seam."""

    completed = set(completed_task_ids)
    for contract in contracts:
        if not isinstance(contract, dict):
            continue
        task_id = str(contract.get("task_id") or "").strip()
        if not task_id or task_id in completed:
            continue
        if requested_task_id and task_id != requested_task_id:
            continue
        dependencies = contract.get("dependencies") or ()
        dependency_ids: list[str] = []
        for dependency in dependencies:
            if isinstance(dependency, Mapping):
                dependency_id = str(
                    dependency.get("task_id") or dependency.get("episode_id") or ""
                ).strip()
            else:
                dependency_id = str(dependency).strip()
            if dependency_id:
                dependency_ids.append(dependency_id)
        if any(dependency_id not in completed for dependency_id in dependency_ids):
            continue
        return contract
    return None


__all__ = [
    "READY_FRONTIER_SCHEDULER_INTERFACE_VERSION",
    "SCHEDULER_INTERFACE_VERSION",
    "SchedulerDecision",
    "SchedulerPlan",
    "SchedulerPolicy",
    "SchedulingFacts",
    "select_next_contract",
    "select_ready_frontier",
]
