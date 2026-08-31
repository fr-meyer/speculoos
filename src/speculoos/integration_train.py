"""Deterministic, no-write integration-train planning.

The train is a proposal layer between reviewed feature lanes and a future
integration executor.  It never merges, rebases, runs tests, or calls an
external surface.  Speculoos remains authoritative for lane identity and
validation gates; a consumer may only execute a plan after the exact reviewed
heads and final validation gates are rechecked.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from .ritournelle_integration import binding_for_task
from .task_metadata import GIT_OID_RE, TASK_ID_RE, canonical_payload_sha256

INTEGRATION_TRAIN_INTERFACE_VERSION = "1"
_VALID_ACTIONS = {"batched", "blocked"}
_VALID_STATUSES = {"accepted", "reviewed", "ready"}
_VALID_REVIEW_STATUSES = {"approved", "passed", "completed", "reviewed"}
_VALID_LANE_CLASSES = {"parallel", "serial"}


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _non_negative(value: object, *, field: str, default: int = 0) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"integration train {field} must be a non-negative integer")
    return value


def _positive(value: object, *, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"integration train {field} must be positive")
    return value


def _sha(value: object, *, field: str, required: bool = False) -> str:
    text = _text(value).lower()
    if not text:
        if required:
            raise ValueError(f"integration train {field} is required")
        return ""
    if not GIT_OID_RE.fullmatch(text):
        raise ValueError(f"integration train {field} must be a full Git object id")
    return text


def _paths(value: object, *, field: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple, set, frozenset)):
        raise ValueError(f"integration train {field} must be a sequence")
    result: set[str] = set()
    for item in value:
        path = _text(item)
        if not path or path.startswith("/") or "\\" in path or "\x00" in path:
            raise ValueError(f"integration train {field} contains an unsafe path")
        if any(part in {"", ".", ".."} for part in path.split("/")):
            raise ValueError(f"integration train {field} contains an unsafe path")
        result.add(path)
    return tuple(sorted(result))


def _names(value: object, *, field: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple, set, frozenset)):
        raise ValueError(f"integration train {field} must be a sequence")
    names: set[str] = set()
    for item in value:
        name = _text(item)
        if not isinstance(item, str) or not name:
            raise ValueError(f"integration train {field} contains empty or non-string values")
        if "\x00" in name or "\n" in name:
            raise ValueError(f"integration train {field} contains unsafe values")
        names.add(name)
    return tuple(sorted(names))


def _commands(value: object, *, field: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"integration train {field} must be a sequence")
    commands: set[str] = set()
    for item in value:
        command = _text(item)
        if not isinstance(item, str) or not command:
            raise ValueError(f"integration train {field} contains empty or non-string values")
        if "\n" in command or "\x00" in command:
            raise ValueError(f"integration train {field} contains unsafe commands")
        commands.add(command)
    return tuple(sorted(commands))


def _path_overlap(left: str, right: str) -> bool:
    """Treat a file/directory ancestor relationship as a conflict."""

    return left == right or left.startswith(right + "/") or right.startswith(left + "/")


@dataclass(frozen=True)
class IntegrationTrainPolicy:
    """Bound the proposed train without granting integration authority."""

    max_batch_size: int = 4
    require_exact_review: bool = True
    require_full_validation: bool = True
    full_validation_commands: tuple[str, ...] = ("full-suite",)

    def __post_init__(self) -> None:
        _positive(self.max_batch_size, field="max_batch_size")
        if not isinstance(self.require_exact_review, bool):
            raise ValueError("integration train require_exact_review must be boolean")
        if not isinstance(self.require_full_validation, bool):
            raise ValueError("integration train require_full_validation must be boolean")
        if not self.full_validation_commands:
            raise ValueError("integration train full_validation_commands must not be empty")
        if any(not _text(item) for item in self.full_validation_commands):
            raise ValueError("integration train full_validation_commands must be non-empty")

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "max_batch_size": self.max_batch_size,
            "require_exact_review": self.require_exact_review,
            "require_full_validation": self.require_full_validation,
            "full_validation_commands": list(self.full_validation_commands),
        }


@dataclass(frozen=True)
class IntegrationLane:
    """The reviewed, immutable facts needed to place one feature lane."""

    task_id: str
    base_branch: str
    head_branch: str
    base_sha256: str
    head_sha256: str
    review_status: str
    reviewed_head_sha256: str
    changed_paths: tuple[str, ...]
    shared_barriers: tuple[str, ...]
    impacted_tests: tuple[str, ...]
    validation_commands: tuple[str, ...]
    integration_class: str
    status: str = ""
    priority: int = 0

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "IntegrationLane":
        task_id = _text(value.get("task_id") or value.get("id"))
        if not TASK_ID_RE.fullmatch(task_id):
            raise ValueError("integration train task_id must be a path-safe id")
        base_branch = _text(value.get("base_branch")) or "dev"
        head_branch = _text(value.get("head_branch") or value.get("branch"))
        binding = binding_for_task(task_id, base_branch=base_branch)
        if head_branch != binding.head_branch:
            raise ValueError(f"integration train head_branch does not match task binding: {task_id}")
        base_sha = _sha(value.get("base_sha256") or value.get("base_sha"), field=f"base_sha256 for {task_id}", required=True)
        head_sha = _sha(value.get("head_sha256") or value.get("head_sha"), field=f"head_sha256 for {task_id}", required=True)
        review_status = _text(value.get("review_status") or value.get("review"))
        if value.get("reviewed") is True and not review_status:
            review_status = "approved"
        reviewed_head = _sha(
            value.get("reviewed_head_sha256") or value.get("reviewed_head_sha"),
            field=f"reviewed_head_sha256 for {task_id}",
        )
        if reviewed_head and reviewed_head != head_sha:
            raise ValueError(f"integration train review head is stale for {task_id}")
        lane_class = _text(value.get("integration_class") or value.get("lane_class")) or "parallel"
        if lane_class not in _VALID_LANE_CLASSES:
            raise ValueError(f"integration train integration_class is unsupported for {task_id}")
        raw_paths = value.get("changed_paths", value.get("write_paths", value.get("exclusive_write_paths", [])))
        raw_barriers = value.get("shared_barriers", value.get("barriers", []))
        raw_tests = value.get("impacted_tests", value.get("tests", []))
        raw_commands = value.get("validation_commands", value.get("validation", []))
        return cls(
            task_id=task_id,
            base_branch=base_branch,
            head_branch=head_branch,
            base_sha256=base_sha,
            head_sha256=head_sha,
            review_status=review_status,
            reviewed_head_sha256=reviewed_head,
            changed_paths=_paths(raw_paths, field=f"changed_paths for {task_id}"),
            shared_barriers=_names(raw_barriers, field=f"shared_barriers for {task_id}"),
            impacted_tests=_names(raw_tests, field=f"impacted_tests for {task_id}"),
            validation_commands=_commands(raw_commands, field=f"validation_commands for {task_id}"),
            integration_class=lane_class,
            status=_text(value.get("status") or value.get("lifecycle_status")),
            priority=_non_negative(value.get("priority"), field=f"priority for {task_id}"),
        )

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "base_branch": self.base_branch,
            "head_branch": self.head_branch,
            "base_sha256": self.base_sha256,
            "head_sha256": self.head_sha256,
            "review_status": self.review_status,
            "reviewed_head_sha256": self.reviewed_head_sha256,
            "changed_paths": list(self.changed_paths),
            "shared_barriers": list(self.shared_barriers),
            "impacted_tests": list(self.impacted_tests),
            "validation_commands": list(self.validation_commands),
            "integration_class": self.integration_class,
            "status": self.status,
            "priority": self.priority,
        }


@dataclass(frozen=True)
class IntegrationDecision:
    task_id: str
    action: str
    reason: str
    blockers: tuple[str, ...] = ()
    batch_id: str | None = None
    batch_position: int | None = None

    def __post_init__(self) -> None:
        if self.action not in _VALID_ACTIONS:
            raise ValueError(f"integration train action is unsupported: {self.action}")

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "action": self.action,
            "reason": self.reason,
            "blockers": list(self.blockers),
            "batch_id": self.batch_id,
            "batch_position": self.batch_position,
        }


@dataclass(frozen=True)
class IntegrationBatch:
    batch_id: str
    task_ids: tuple[str, ...]
    changed_paths: tuple[str, ...]
    shared_barriers: tuple[str, ...]
    impacted_tests: tuple[str, ...]
    validation_commands: tuple[str, ...]
    serial: bool

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "task_ids": list(self.task_ids),
            "changed_paths": list(self.changed_paths),
            "shared_barriers": list(self.shared_barriers),
            "impacted_tests": list(self.impacted_tests),
            "validation_commands": list(self.validation_commands),
            "serial": self.serial,
        }


@dataclass(frozen=True)
class IntegrationTrainPlan:
    decisions: tuple[IntegrationDecision, ...]
    batches: tuple[IntegrationBatch, ...]
    policy: IntegrationTrainPolicy
    train_base_sha256: str
    plan_sha256: str
    final_validation_required: bool
    final_validation_commands: tuple[str, ...]
    mutation_performed: bool = False
    integration_performed: bool = False

    @property
    def accepted_task_ids(self) -> tuple[str, ...]:
        return tuple(item.task_id for item in self.decisions if item.action == "batched")

    @property
    def blocked_task_ids(self) -> tuple[str, ...]:
        return tuple(item.task_id for item in self.decisions if item.action == "blocked")

    @property
    def blocked(self) -> tuple[IntegrationDecision, ...]:
        return tuple(item for item in self.decisions if item.action == "blocked")

    def decision_for(self, task_id: str) -> IntegrationDecision:
        for item in self.decisions:
            if item.task_id == task_id:
                return item
        raise KeyError(task_id)

    def as_dict(self) -> dict[str, Any]:
        return {
            "interface_version": INTEGRATION_TRAIN_INTERFACE_VERSION,
            "decisions": [item.canonical_payload for item in self.decisions],
            "batches": [item.canonical_payload for item in self.batches],
            "policy": self.policy.canonical_payload,
            "train_base_sha256": self.train_base_sha256,
            "plan_sha256": self.plan_sha256,
            "final_validation_required": self.final_validation_required,
            "final_validation_commands": list(self.final_validation_commands),
            "mutation_performed": self.mutation_performed,
            "integration_performed": self.integration_performed,
        }


def _conflict(lane: IntegrationLane, batch: list[IntegrationLane]) -> tuple[str, ...]:
    blockers: set[str] = set()
    for other in batch:
        overlap = sorted(
            {
                left
                for left in lane.changed_paths
                for right in other.changed_paths
                if _path_overlap(left, right)
            }
            | {
                right
                for left in lane.changed_paths
                for right in other.changed_paths
                if _path_overlap(left, right)
            }
        )
        barriers = sorted(set(lane.shared_barriers) & set(other.shared_barriers))
        blockers.update(f"path_overlap:{path}" for path in overlap)
        blockers.update(f"shared_barrier:{barrier}" for barrier in barriers)
        if lane.integration_class == "serial" or other.integration_class == "serial":
            blockers.add("serial_lane")
    return tuple(sorted(blockers))


def plan_integration_train(
    lanes: Iterable[IntegrationLane | Mapping[str, Any]],
    *,
    train_base_sha256: str,
    policy: IntegrationTrainPolicy | None = None,
) -> IntegrationTrainPlan:
    """Build a deterministic proposal; do not integrate or run validation."""

    policy = policy or IntegrationTrainPolicy()
    train_base_sha = _sha(train_base_sha256, field="train_base_sha256", required=True)
    normalized = tuple(item if isinstance(item, IntegrationLane) else IntegrationLane.from_mapping(item) for item in lanes)
    if len({item.task_id for item in normalized}) != len(normalized):
        raise ValueError("integration train lanes must have unique task_id values")
    ordered = tuple(sorted(normalized, key=lambda item: (-item.priority, item.task_id)))
    decisions: list[IntegrationDecision] = []
    mutable_batches: list[list[IntegrationLane]] = []
    last_serial_batch: int | None = None
    for lane in ordered:
        blockers: list[str] = []
        if lane.base_sha256 != train_base_sha:
            blockers.append("stale_base")
        if lane.status not in _VALID_STATUSES:
            blockers.append("lane_status_ineligible")
        if lane.review_status not in _VALID_REVIEW_STATUSES:
            blockers.append("review_missing")
        if policy.require_exact_review and lane.reviewed_head_sha256 != lane.head_sha256:
            blockers.append("exact_head_review_required")
        if blockers:
            decisions.append(IntegrationDecision(lane.task_id, "blocked", "lane_not_eligible", tuple(sorted(set(blockers)))))
            continue
        selected_index: int | None = None
        placement_blockers: set[str] = set()
        search_from = (last_serial_batch + 1) if last_serial_batch is not None else 0
        if lane.integration_class != "serial":
            for index in range(search_from, len(mutable_batches)):
                batch = mutable_batches[index]
                conflict_reasons = _conflict(lane, batch)
                placement_blockers.update(conflict_reasons)
                if len(batch) < policy.max_batch_size and not conflict_reasons:
                    selected_index = index
                    placement_blockers.clear()
                    break
        if selected_index is None:
            selected_index = len(mutable_batches)
            mutable_batches.append([])
        mutable_batches[selected_index].append(lane)
        if lane.integration_class == "serial":
            last_serial_batch = selected_index
        if placement_blockers:
            reason = "serialization_required"
        else:
            reason = "eligible"
        decisions.append(IntegrationDecision(lane.task_id, "batched", reason, tuple(sorted(placement_blockers)), f"batch-{selected_index + 1}", len(mutable_batches[selected_index])))

    batches: list[IntegrationBatch] = []
    for index, batch in enumerate(mutable_batches, start=1):
        batches.append(
            IntegrationBatch(
                batch_id=f"batch-{index}",
                task_ids=tuple(item.task_id for item in batch),
                changed_paths=tuple(sorted({path for item in batch for path in item.changed_paths})),
                shared_barriers=tuple(sorted({barrier for item in batch for barrier in item.shared_barriers})),
                impacted_tests=tuple(sorted({test for item in batch for test in item.impacted_tests})),
                validation_commands=tuple(sorted({command for item in batch for command in item.validation_commands})),
                serial=any(item.integration_class == "serial" for item in batch),
            )
        )
    payload = {
        "interface_version": INTEGRATION_TRAIN_INTERFACE_VERSION,
        "decisions": [item.canonical_payload for item in decisions],
        "batches": [item.canonical_payload for item in batches],
        "policy": policy.canonical_payload,
        "train_base_sha256": train_base_sha,
        "final_validation_required": policy.require_full_validation,
        "final_validation_commands": list(policy.full_validation_commands),
    }
    return IntegrationTrainPlan(
        decisions=tuple(decisions),
        batches=tuple(batches),
        policy=policy,
        train_base_sha256=train_base_sha,
        plan_sha256=canonical_payload_sha256(payload),
        final_validation_required=policy.require_full_validation,
        final_validation_commands=tuple(policy.full_validation_commands),
    )


plan_integration = plan_integration_train

__all__ = [
    "INTEGRATION_TRAIN_INTERFACE_VERSION",
    "IntegrationBatch",
    "IntegrationDecision",
    "IntegrationLane",
    "IntegrationTrainPlan",
    "IntegrationTrainPolicy",
    "plan_integration",
    "plan_integration_train",
]
