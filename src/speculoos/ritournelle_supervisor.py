"""Pure, bounded Ritournelle supervisor planning.

The supervisor coordinates ready task lanes but deliberately does not launch
workers or call Git, GitHub, Workboard, or another external service. A future
adapter may consume the machine-readable report; this module remains the
restart-safe policy and state boundary.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Iterable, Mapping

from .task_metadata import canonical_payload_sha256

SUPERVISOR_INTERFACE_VERSION = "2"
STOP_REASONS = frozenset(
    {
        "exhausted",
        "blocked",
        "pending",
        "paused",
        "cancelled",
        "kill_switch",
        "max_steps",
        "max_attempts",
        "max_external_calls",
        "wall_time",
        "lease_expired",
    }
)
LANE_RESULTS = frozenset({"completed", "blocked", "pending", "failed"})


@dataclass(frozen=True)
class StopPolicy:
    """Compatibility policy for the replay-safe reducer boundary."""

    max_transitions: int
    deadline_unix: int | None = None


def stop_reasons(policy: StopPolicy, *, transition_count: int, now: int) -> list[str]:
    """Return the legacy deterministic reducer stop reasons."""

    reasons: list[str] = []
    if transition_count >= policy.max_transitions:
        reasons.append("ritournelle reducer transition limit is exhausted")
    if policy.deadline_unix is not None and now > policy.deadline_unix:
        reasons.append("ritournelle reducer deadline has elapsed")
    return reasons


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _safe(value: object, *, field: str, max_length: int = 512) -> str:
    text = _text(value)
    if (
        not text
        or len(text) > max_length
        or any(char.isspace() or ord(char) < 32 for char in text)
        or ".." in text
        or "//" in text
    ):
        raise ValueError(f"ritournelle supervisor {field} is unsafe")
    return text


def _identity_sequence(value: object, *, field: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"ritournelle supervisor {field}s must be a sequence")
    return tuple(_safe(item, field=field) for item in value)


def _non_negative(value: object, *, field: str, default: int = 0) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"ritournelle supervisor {field} must be a non-negative integer")
    return value


def _positive(value: object, *, field: str, default: int) -> int:
    result = _non_negative(value, field=field, default=default)
    if result < 1:
        raise ValueError(f"ritournelle supervisor {field} must be positive")
    return result


def _paths(values: Iterable[object]) -> tuple[str, ...]:
    return tuple(sorted({_safe(value, field="path", max_length=1024) for value in values if _text(value)}))


def _overlap(left: Iterable[str], right: Iterable[str]) -> bool:
    return any(
        left_path == right_path
        or left_path.startswith(right_path + "/")
        or right_path.startswith(left_path + "/")
        for left_path in left
        for right_path in right
    )


@dataclass(frozen=True)
class TaskLane:
    """Immutable ready-queue contract consumed by the supervisor."""

    task_id: str
    dependencies: tuple[str, ...] = ()
    read_paths: tuple[str, ...] = ()
    write_paths: tuple[str, ...] = ()
    resource_class: str = "default"
    priority: int = 0
    external_actions: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "task_id", _safe(self.task_id, field="task_id"))
        object.__setattr__(self, "dependencies", tuple(sorted({_safe(item, field="dependency") for item in self.dependencies})))
        object.__setattr__(self, "read_paths", _paths(self.read_paths))
        object.__setattr__(self, "write_paths", _paths(self.write_paths))
        object.__setattr__(self, "resource_class", _safe(self.resource_class, field="resource_class"))
        object.__setattr__(self, "priority", _non_negative(self.priority, field="priority"))
        object.__setattr__(self, "external_actions", _non_negative(self.external_actions, field="external_actions"))

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "TaskLane":
        if not isinstance(value, Mapping):
            raise ValueError("ritournelle supervisor lane must be a mapping")
        return cls(
            task_id=_text(value.get("task_id") or value.get("id")),
            dependencies=tuple(value.get("dependencies") or ()),
            read_paths=tuple(value.get("read_paths") or value.get("reads") or ()),
            write_paths=tuple(value.get("write_paths") or value.get("writes") or ()),
            resource_class=_text(value.get("resource_class") or value.get("resource") or "default"),
            priority=_non_negative(value.get("priority"), field="priority"),
            external_actions=_non_negative(value.get("external_actions"), field="external_actions"),
        )

    @property
    def identity(self) -> str:
        return f"lane:{self.task_id}:{canonical_payload_sha256(self.canonical_payload)}"

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "dependencies": list(self.dependencies),
            "read_paths": list(self.read_paths),
            "write_paths": list(self.write_paths),
            "resource_class": self.resource_class,
            "priority": self.priority,
            "external_actions": self.external_actions,
        }


@dataclass(frozen=True)
class SupervisorPolicy:
    max_parallel: int = 4
    max_steps: int = 100
    max_attempts: int = 3
    max_external_calls: int = 0
    max_wall_time_seconds: int = 3600
    lease_ttl_seconds: int = 300
    resource_limits: tuple[tuple[str, int], ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "max_parallel", _positive(self.max_parallel, field="max_parallel", default=4))
        object.__setattr__(self, "max_steps", _positive(self.max_steps, field="max_steps", default=100))
        object.__setattr__(self, "max_attempts", _positive(self.max_attempts, field="max_attempts", default=3))
        object.__setattr__(self, "max_external_calls", _non_negative(self.max_external_calls, field="max_external_calls"))
        object.__setattr__(self, "max_wall_time_seconds", _positive(self.max_wall_time_seconds, field="max_wall_time_seconds", default=3600))
        object.__setattr__(self, "lease_ttl_seconds", _positive(self.lease_ttl_seconds, field="lease_ttl_seconds", default=300))
        limits: list[tuple[str, int]] = []
        seen: set[str] = set()
        for resource, limit in self.resource_limits:
            name = _safe(resource, field="resource_limit")
            if name in seen:
                raise ValueError("ritournelle supervisor resource_limits contains duplicate resource names")
            seen.add(name)
            limits.append((name, _positive(limit, field="resource_limit_value", default=1)))
        object.__setattr__(self, "resource_limits", tuple(sorted(limits)))

    @property
    def resource_limit_map(self) -> dict[str, int]:
        return dict(self.resource_limits)

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "max_parallel": self.max_parallel,
            "max_steps": self.max_steps,
            "max_attempts": self.max_attempts,
            "max_external_calls": self.max_external_calls,
            "max_wall_time_seconds": self.max_wall_time_seconds,
            "lease_ttl_seconds": self.lease_ttl_seconds,
            "resource_limits": [list(item) for item in self.resource_limits],
        }


@dataclass(frozen=True)
class SupervisorState:
    completed_task_ids: tuple[str, ...] = ()
    blocked_task_ids: tuple[str, ...] = ()
    attempts: tuple[tuple[str, int], ...] = ()
    active_leases: tuple[tuple[str, str], ...] = ()
    lease_expirations: tuple[tuple[str, int], ...] = ()
    steps: int = 0
    external_calls: int = 0
    elapsed_seconds: int = 0
    lease_renewals: int = 0
    event_ids: tuple[str, ...] = ()
    history: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        completed = tuple(self.completed_task_ids)
        blocked = tuple(self.blocked_task_ids)
        event_ids = tuple(self.event_ids)
        if len(completed) != len(set(completed)):
            raise ValueError("ritournelle supervisor completed_task_ids contains duplicate task ids")
        if len(blocked) != len(set(blocked)):
            raise ValueError("ritournelle supervisor blocked_task_ids contains duplicate task ids")
        if len(event_ids) != len(set(event_ids)):
            raise ValueError("ritournelle supervisor event_ids contains duplicate event ids")
        for field, pairs in (
            ("attempts", self.attempts),
            ("active_leases", self.active_leases),
            ("lease_expirations", self.lease_expirations),
        ):
            task_ids = [task_id for task_id, _ in pairs]
            if len(task_ids) != len(set(task_ids)):
                raise ValueError(
                    f"ritournelle supervisor {field} contains duplicate task ids"
                )
        lease_tasks = {task_id for task_id, _ in self.active_leases}
        lease_tokens = [token for _, token in self.active_leases]
        expiry_tasks = {task_id for task_id, _ in self.lease_expirations}
        terminal_tasks = set(completed) | set(blocked)
        if len(lease_tokens) != len(set(lease_tokens)):
            raise ValueError("ritournelle supervisor state contains duplicate lease tokens")
        if lease_tasks != expiry_tasks:
            raise ValueError("ritournelle supervisor lease expirations must match active leases")
        if lease_tasks & terminal_tasks:
            raise ValueError("ritournelle supervisor state cannot lease a terminal task")
        if set(completed) & set(blocked):
            raise ValueError("ritournelle supervisor state cannot mark a task completed and blocked")
        for _, expiry in self.lease_expirations:
            _non_negative(expiry, field="lease_expiration")
        for _, amount in self.attempts:
            _non_negative(amount, field="attempts")
        object.__setattr__(self, "steps", _non_negative(self.steps, field="steps"))
        object.__setattr__(self, "external_calls", _non_negative(self.external_calls, field="external_calls"))
        object.__setattr__(self, "elapsed_seconds", _non_negative(self.elapsed_seconds, field="elapsed_seconds"))
        object.__setattr__(self, "lease_renewals", _non_negative(self.lease_renewals, field="lease_renewals"))
        object.__setattr__(self, "completed_task_ids", tuple(sorted(completed)))
        object.__setattr__(self, "blocked_task_ids", tuple(sorted(blocked)))
        object.__setattr__(self, "attempts", tuple(sorted(self.attempts)))
        object.__setattr__(self, "active_leases", tuple(sorted(self.active_leases)))
        object.__setattr__(self, "lease_expirations", tuple(sorted(self.lease_expirations)))
        object.__setattr__(self, "event_ids", tuple(sorted(event_ids)))

    @property
    def completed(self) -> frozenset[str]:
        return frozenset(self.completed_task_ids)

    @property
    def blocked(self) -> frozenset[str]:
        return frozenset(self.blocked_task_ids)

    @property
    def attempt_map(self) -> dict[str, int]:
        return dict(self.attempts)

    @property
    def lease_map(self) -> dict[str, str]:
        return dict(self.active_leases)

    @property
    def lease_expiry_map(self) -> dict[str, int]:
        return dict(self.lease_expirations)

    @property
    def fingerprint(self) -> str:
        return canonical_payload_sha256(self.canonical_payload)

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "completed_task_ids": list(self.completed_task_ids),
            "blocked_task_ids": list(self.blocked_task_ids),
            "attempts": [list(item) for item in self.attempts],
            "active_leases": [list(item) for item in self.active_leases],
            "lease_expirations": [list(item) for item in self.lease_expirations],
            "steps": self.steps,
            "external_calls": self.external_calls,
            "elapsed_seconds": self.elapsed_seconds,
            "lease_renewals": self.lease_renewals,
            "event_ids": list(self.event_ids),
            "history": list(self.history),
        }

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any] | None) -> "SupervisorState":
        if value is None:
            return cls()
        if not isinstance(value, Mapping):
            raise ValueError("ritournelle supervisor state must be a mapping")
        completed = _identity_sequence(value.get("completed_task_ids", ()), field="completed_task_id")
        blocked = _identity_sequence(value.get("blocked_task_ids", ()), field="blocked_task_id")
        def pairs(raw: object, *, field: str) -> tuple[tuple[str, object], ...]:
            if raw is None:
                return ()
            if isinstance(raw, Mapping):
                return tuple((str(key), item) for key, item in raw.items())
            if not isinstance(raw, (list, tuple)):
                raise ValueError(f"ritournelle supervisor {field} must be a mapping or pair sequence")
            result: list[tuple[str, object]] = []
            for item in raw:
                if not isinstance(item, (list, tuple)) or len(item) != 2:
                    raise ValueError(f"ritournelle supervisor {field} must contain key/value pairs")
                result.append((str(item[0]), item[1]))
            if len({key for key, _ in result}) != len(result):
                raise ValueError(f"ritournelle supervisor {field} contains duplicate task ids")
            return tuple(result)

        attempts = tuple(sorted((_safe(key, field="attempt_task_id"), _non_negative(amount, field="attempts")) for key, amount in pairs(value.get("attempts"), field="attempts")))
        leases = tuple(sorted((_safe(key, field="lease_task_id"), _safe(token, field="lease_token")) for key, token in pairs(value.get("active_leases"), field="active_leases")))
        expirations = tuple(sorted((_safe(key, field="lease_expiry_task_id"), _non_negative(expiry, field="lease_expiration")) for key, expiry in pairs(value.get("lease_expirations"), field="lease_expirations")))
        lease_tasks = {key for key, _ in leases}
        if lease_tasks != {key for key, _ in expirations}:
            raise ValueError("ritournelle supervisor lease expirations must match active leases")
        if set(completed) & set(blocked):
            raise ValueError("ritournelle supervisor state cannot mark a task completed and blocked")
        if lease_tasks & (set(completed) | set(blocked)):
            raise ValueError("ritournelle supervisor state cannot lease a terminal task")
        event_ids = _identity_sequence(value.get("event_ids", ()), field="event_id")
        history = tuple(_safe(item, field="history_event", max_length=2048) for item in value.get("history", ()))
        return cls(
            completed_task_ids=completed,
            blocked_task_ids=blocked,
            attempts=attempts,
            active_leases=leases,
            lease_expirations=expirations,
            steps=_non_negative(value.get("steps"), field="steps"),
            external_calls=_non_negative(value.get("external_calls"), field="external_calls"),
            elapsed_seconds=_non_negative(value.get("elapsed_seconds"), field="elapsed_seconds"),
            lease_renewals=_non_negative(value.get("lease_renewals"), field="lease_renewals"),
            event_ids=event_ids,
            history=history,
        )


@dataclass(frozen=True)
class SupervisorReport:
    status: str
    stop_reason: str
    next_safe_action: str
    state: SupervisorState
    selected_task_ids: tuple[str, ...]
    skipped_conflicts: tuple[str, ...]
    plan_sha256: str
    external_call_performed: bool = False
    mutation_performed: bool = False

    @property
    def dispatched_task_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self.state.attempt_map))

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "interface_version": SUPERVISOR_INTERFACE_VERSION,
            "status": self.status,
            "stop_reason": self.stop_reason,
            "next_safe_action": self.next_safe_action,
            "state": self.state.canonical_payload,
            "selected_task_ids": list(self.selected_task_ids),
            "dispatched_task_ids": list(self.dispatched_task_ids),
            "skipped_conflicts": list(self.skipped_conflicts),
            "plan_sha256": self.plan_sha256,
            "external_call_performed": self.external_call_performed,
            "mutation_performed": self.mutation_performed,
        }

    def as_dict(self) -> dict[str, Any]:
        return self.canonical_payload


def _normalize_lanes(lanes: Iterable[TaskLane | Mapping[str, Any]]) -> tuple[TaskLane, ...]:
    parsed = tuple(item if isinstance(item, TaskLane) else TaskLane.from_mapping(item) for item in lanes)
    if len({item.task_id for item in parsed}) != len(parsed):
        raise ValueError("ritournelle supervisor lanes must have unique task ids")
    return tuple(sorted(parsed, key=lambda item: (-item.priority, item.task_id)))


def _ready_lanes(lanes: tuple[TaskLane, ...], state: SupervisorState) -> tuple[TaskLane, ...]:
    # A blocked dependency is not a successful prerequisite. Treating it as
    # terminal would allow a dependent lane to dispatch after its prerequisite
    # failed, which is unsafe even though the supervisor is no-write today.
    terminal = state.completed
    return tuple(
        item
        for item in lanes
        if item.task_id not in (state.completed | state.blocked | set(state.lease_map))
        and set(item.dependencies) <= terminal
    )


def _occupied_lanes(lanes: tuple[TaskLane, ...], state: SupervisorState) -> tuple[TaskLane, ...]:
    by_id = {lane.task_id: lane for lane in lanes}
    occupied: list[TaskLane] = []
    for task_id in sorted(state.lease_map):
        lane = by_id.get(task_id)
        if lane is None:
            raise ValueError(
                f"ritournelle supervisor active lease cannot be matched to lane claims: {task_id}"
            )
        occupied.append(lane)
    return tuple(occupied)


def _select_lanes(
    lanes: tuple[TaskLane, ...],
    state: SupervisorState,
    policy: SupervisorPolicy,
) -> tuple[tuple[TaskLane, ...], tuple[str, ...]]:
    occupied = _occupied_lanes(lanes, state)
    selected: list[TaskLane] = []
    skipped: list[str] = []
    resources: dict[str, int] = {}
    reads: list[str] = []
    writes: list[str] = []
    for lane in occupied:
        reads.extend(lane.read_paths)
        writes.extend(lane.write_paths)
        resources[lane.resource_class] = resources.get(lane.resource_class, 0) + 1
    occupied_count = len(occupied)
    for lane in _ready_lanes(lanes, state):
        if occupied_count + len(selected) >= policy.max_parallel:
            skipped.append(f"parallel_limit:{lane.task_id}")
            continue
        limit = policy.resource_limit_map.get(lane.resource_class)
        if limit is not None and resources.get(lane.resource_class, 0) >= limit:
            skipped.append(f"resource_limit:{lane.task_id}:{lane.resource_class}")
            continue
        if _overlap(writes, lane.write_paths):
            skipped.append(f"write_conflict:{lane.task_id}")
            continue
        if _overlap(writes, lane.read_paths) or _overlap(reads, lane.write_paths):
            skipped.append(f"read_write_conflict:{lane.task_id}")
            continue
        selected.append(lane)
        reads.extend(lane.read_paths)
        writes.extend(lane.write_paths)
        resources[lane.resource_class] = resources.get(lane.resource_class, 0) + 1
    return tuple(selected), tuple(skipped)


def _report(
    *,
    status: str,
    reason: str,
    next_action: str,
    state: SupervisorState,
    selected: tuple[str, ...],
    skipped: tuple[str, ...],
    lanes: tuple[TaskLane, ...],
    policy: SupervisorPolicy,
) -> SupervisorReport:
    digest = canonical_payload_sha256(
        {
            "lanes": [item.canonical_payload for item in lanes],
            "policy": policy.canonical_payload,
            "state": state.canonical_payload,
            "status": status,
            "stop_reason": reason,
            "next_safe_action": next_action,
            "selected_task_ids": list(selected),
            "skipped_conflicts": list(skipped),
        }
    )
    return SupervisorReport(
        status=status,
        stop_reason=reason,
        next_safe_action=next_action,
        state=state,
        selected_task_ids=selected,
        skipped_conflicts=skipped,
        plan_sha256=digest,
        external_call_performed=False,
        mutation_performed=False,
    )


def _reconcile_active_results(
    lanes: tuple[TaskLane, ...],
    state: SupervisorState,
    result_statuses: Mapping[str, str],
    result_evidence: Mapping[str, tuple[int, str]],
) -> SupervisorState:
    active_result_ids = sorted(set(state.lease_map) & set(result_evidence))
    if not active_result_ids:
        return state

    lanes_by_id = {lane.task_id: lane for lane in lanes}
    attempts = state.attempt_map
    leases = state.lease_map
    expirations = state.lease_expiry_map
    completed = set(state.completed)
    blocked = set(state.blocked)
    history = list(state.history)
    for task_id in active_result_ids:
        observed_attempt, observed_lease = result_evidence[task_id]
        expected_attempt = attempts.get(task_id)
        expected_lease = leases.get(task_id)
        if (
            expected_attempt is None
            or observed_attempt != expected_attempt
            or not observed_lease
            or observed_lease != expected_lease
        ):
            raise ValueError(
                f"ritournelle supervisor active result identity mismatch for {task_id}"
            )
        result = result_statuses[task_id]
        if result == "pending":
            continue
        if result == "completed":
            completed.add(task_id)
        elif result == "blocked":
            blocked.add(task_id)
        # failed keeps attempt history and stays eligible for retry.
        leases.pop(task_id, None)
        expirations.pop(task_id, None)
        event_id = f"{lanes_by_id[task_id].identity}:attempt:{expected_attempt}"
        history.append(f"{event_id}:reconciled:{result}")

    return SupervisorState(
        completed_task_ids=tuple(sorted(completed)),
        blocked_task_ids=tuple(sorted(blocked)),
        attempts=state.attempts,
        active_leases=tuple(sorted(leases.items())),
        lease_expirations=tuple(sorted(expirations.items())),
        steps=state.steps,
        external_calls=state.external_calls,
        elapsed_seconds=state.elapsed_seconds,
        lease_renewals=state.lease_renewals,
        event_ids=state.event_ids,
        history=tuple(history),
    )


def _is_exact_terminal_replay(
    lane: TaskLane,
    state: SupervisorState,
    status: str,
    evidence: tuple[int, str],
) -> bool:
    """Recognize only the exact terminal result already recorded in state."""

    observed_attempt, observed_lease = evidence
    expected_attempt = state.attempt_map.get(lane.task_id)
    if expected_attempt is None or observed_attempt != expected_attempt:
        return False
    if status == "completed" and lane.task_id not in state.completed:
        return False
    if status == "blocked" and lane.task_id not in state.blocked:
        return False
    if status == "failed" and lane.task_id in (state.completed | state.blocked):
        return False
    event_id = f"{lane.identity}:attempt:{expected_attempt}"
    return (
        observed_lease == f"lease:{lane.identity}:{expected_attempt}"
        and event_id in state.event_ids
        and f"{event_id}:reconciled:{status}" in state.history
    )


def _reject_unleased_terminal_results(
    lanes: tuple[TaskLane, ...],
    state: SupervisorState,
    result_statuses: Mapping[str, str],
    result_evidence: Mapping[str, tuple[int, str]],
) -> None:
    """Pending or terminal evidence must bind an active lease or replay it exactly."""

    leased = set(state.lease_map)
    lanes_by_id = {lane.task_id: lane for lane in lanes}
    for task_id, status in result_statuses.items():
        if task_id not in result_evidence:
            raise ValueError(
                f"ritournelle supervisor terminal result for {task_id} "
                "requires attempt and lease evidence"
            )
        if task_id in leased:
            continue
        if _is_exact_terminal_replay(
            lanes_by_id[task_id],
            state,
            status,
            result_evidence[task_id],
        ):
            continue
        raise ValueError(
            f"ritournelle supervisor terminal result for {task_id} requires an active lease"
        )


def _expire_elapsed_leases(state: SupervisorState) -> SupervisorState:
    expired_tasks = {
        task_id
        for task_id, expiry in state.lease_expiry_map.items()
        if expiry <= state.elapsed_seconds
    }
    if not expired_tasks:
        return state
    return SupervisorState(
        completed_task_ids=state.completed_task_ids,
        blocked_task_ids=state.blocked_task_ids,
        attempts=state.attempts,
        active_leases=tuple(
            item for item in state.active_leases if item[0] not in expired_tasks
        ),
        lease_expirations=tuple(
            item for item in state.lease_expirations if item[0] not in expired_tasks
        ),
        steps=state.steps,
        external_calls=state.external_calls,
        elapsed_seconds=state.elapsed_seconds,
        lease_renewals=state.lease_renewals,
        event_ids=state.event_ids,
        history=state.history,
    )


def run_supervisor(
    lanes: Iterable[TaskLane | Mapping[str, Any]],
    *,
    state: SupervisorState | Mapping[str, Any] | None = None,
    policy: SupervisorPolicy = SupervisorPolicy(),
    controls: Iterable[str] = (),
    results: Mapping[str, str | Mapping[str, Any]] | None = None,
    cycle_seconds: int = 1,
    observed_elapsed_seconds: int | None = None,
) -> SupervisorReport:
    """Run bounded local supervisor transitions without launching any worker.

    ``results`` is an optional deterministic test/adaptor input. When omitted,
    selected lanes receive pending leases and no terminal result is inferred;
    no external action is performed. A resumed state skips completed/blocked
    task ids and therefore cannot create a second completion event.

    ``observed_elapsed_seconds`` is an optional caller-supplied monotonic clock
    observation. Resumed adapters use it to expire saved leases without any
    hidden wall-clock read inside this pure planner.
    """

    lane_items = _normalize_lanes(lanes)
    current = state if isinstance(state, SupervisorState) else SupervisorState.from_mapping(state)
    if cycle_seconds < 0:
        raise ValueError("ritournelle supervisor cycle_seconds must be non-negative")
    observed_elapsed = (
        current.elapsed_seconds
        if observed_elapsed_seconds is None
        else _non_negative(observed_elapsed_seconds, field="observed_elapsed_seconds")
    )
    if observed_elapsed < current.elapsed_seconds:
        raise ValueError("ritournelle supervisor observed_elapsed_seconds cannot regress")
    if observed_elapsed != current.elapsed_seconds:
        current = replace(current, elapsed_seconds=observed_elapsed)
    current = _expire_elapsed_leases(current)
    control_set = {_text(item).lower() for item in controls if _text(item)}
    if control_set - {"pause", "cancel", "kill_switch"}:
        raise ValueError("ritournelle supervisor control is unsupported")
    result_map = dict(results or {})
    result_statuses: dict[str, str] = {}
    result_evidence: dict[str, tuple[int, str]] = {}
    last_skipped: tuple[str, ...] = ()
    for task_id, result in result_map.items():
        if task_id not in {item.task_id for item in lane_items}:
            raise ValueError(f"ritournelle supervisor result references unknown task: {task_id}")
        if isinstance(result, Mapping):
            status = _text(result.get("status") or result.get("result"))
            result_evidence[task_id] = (
                _non_negative(result.get("attempt"), field=f"result attempt for {task_id}"),
                _text(result.get("lease_id")),
            )
        else:
            status = _text(result)
        if status not in LANE_RESULTS:
            raise ValueError(f"ritournelle supervisor lane result is unsupported: {status}")
        result_statuses[task_id] = status
    _reject_unleased_terminal_results(
        lane_items,
        current,
        result_statuses,
        result_evidence,
    )

    if "kill_switch" in control_set:
        return _report(status="blocked", reason="kill_switch", next_action="clear kill-switch before resuming", state=current, selected=(), skipped=(), lanes=lane_items, policy=policy)
    if "cancel" in control_set:
        return _report(status="cancelled", reason="cancelled", next_action="start a new run after cancellation review", state=current, selected=(), skipped=(), lanes=lane_items, policy=policy)
    if "pause" in control_set:
        return _report(status="paused", reason="paused", next_action="resume with the same state fingerprint", state=current, selected=(), skipped=(), lanes=lane_items, policy=policy)

    current = _reconcile_active_results(lane_items, current, result_statuses, result_evidence)

    while True:
        if current.steps >= policy.max_steps:
            return _report(status="blocked", reason="max_steps", next_action="raise max_steps only after reviewing the state", state=current, selected=(), skipped=last_skipped, lanes=lane_items, policy=policy)
        if current.elapsed_seconds >= policy.max_wall_time_seconds:
            return _report(status="blocked", reason="wall_time", next_action="resume from the saved state after a bounded restart", state=current, selected=(), skipped=last_skipped, lanes=lane_items, policy=policy)

        selected, skipped = _select_lanes(lane_items, current, policy)
        last_skipped = skipped
        if not selected:
            ready = _ready_lanes(lane_items, current)
            unfinished = [item for item in lane_items if item.task_id not in current.completed and item.task_id not in current.blocked]
            if not unfinished:
                if current.blocked:
                    return _report(status="blocked", reason="blocked", next_action="resolve blocked lane evidence", state=current, selected=(), skipped=skipped, lanes=lane_items, policy=policy)
                return _report(status="ok", reason="exhausted", next_action="none", state=current, selected=(), skipped=skipped, lanes=lane_items, policy=policy)
            if not ready:
                if current.lease_map:
                    return _report(status="blocked", reason="pending", next_action="inspect active leased lanes before the next transition", state=current, selected=(), skipped=skipped, lanes=lane_items, policy=policy)
                return _report(status="blocked", reason="blocked", next_action="resolve dependency or write conflict blockers", state=current, selected=(), skipped=skipped, lanes=lane_items, policy=policy)
            return _report(status="blocked", reason="blocked", next_action="resolve resource or write conflicts", state=current, selected=(), skipped=skipped, lanes=lane_items, policy=policy)

        if current.elapsed_seconds + cycle_seconds > policy.max_wall_time_seconds:
            return _report(status="blocked", reason="wall_time", next_action="resume from the saved state after a bounded restart", state=current, selected=(), skipped=skipped, lanes=lane_items, policy=policy)

        attempts = current.attempt_map
        external_delta = sum(item.external_actions for item in selected)
        if current.external_calls + external_delta > policy.max_external_calls:
            return _report(status="blocked", reason="max_external_calls", next_action="obtain an explicit external-call budget before resuming", state=current, selected=tuple(item.task_id for item in selected), skipped=skipped, lanes=lane_items, policy=policy)
        if any(attempts.get(item.task_id, 0) >= policy.max_attempts for item in selected):
            return _report(status="blocked", reason="max_attempts", next_action="inspect failed lane evidence before retrying", state=current, selected=tuple(item.task_id for item in selected), skipped=skipped, lanes=lane_items, policy=policy)

        selected_ids = tuple(item.task_id for item in selected)
        next_attempts = dict(attempts)
        next_leases = current.lease_map
        next_expirations = current.lease_expiry_map
        next_events = set(current.event_ids)
        next_history = list(current.history)
        for lane in selected:
            attempt = next_attempts.get(lane.task_id, 0) + 1
            next_attempts[lane.task_id] = attempt
            event_id = f"{lane.identity}:attempt:{attempt}"
            if event_id in next_events:
                raise ValueError(
                    "ritournelle supervisor selected attempt event already "
                    f"exists without an active lease for {lane.task_id}"
                )
            next_events.add(event_id)
            # Planning only issues a lease. Terminal evidence is consumed on a
            # later call by _reconcile_active_results against that saved lease.
            next_leases[lane.task_id] = f"lease:{lane.identity}:{attempt}"
            next_expirations[lane.task_id] = current.elapsed_seconds + policy.lease_ttl_seconds
            next_history.append(f"{event_id}:pending")

        current = SupervisorState(
            completed_task_ids=current.completed_task_ids,
            blocked_task_ids=current.blocked_task_ids,
            attempts=tuple(sorted(next_attempts.items())),
            active_leases=tuple(sorted(next_leases.items())),
            lease_expirations=tuple(sorted(next_expirations.items())),
            steps=current.steps + 1,
            external_calls=current.external_calls + external_delta,
            elapsed_seconds=current.elapsed_seconds + cycle_seconds,
            lease_renewals=current.lease_renewals + len(selected),
            event_ids=tuple(sorted(next_events)),
            history=tuple(next_history),
        )
        if any(item.task_id in current.lease_map for item in selected):
            return _report(status="blocked", reason="pending", next_action="inspect pending lanes before the next transition", state=current, selected=selected_ids, skipped=skipped, lanes=lane_items, policy=policy)
        if current.blocked and not current.completed >= frozenset(item.task_id for item in lane_items):
            remaining = [item for item in lane_items if item.task_id not in current.completed and item.task_id not in current.blocked]
            if not remaining:
                return _report(status="blocked", reason="blocked", next_action="resolve blocked lane evidence", state=current, selected=selected_ids, skipped=skipped, lanes=lane_items, policy=policy)
        # Continue to queue selection after every locally completed cycle.


def collect_supervisor_run(args: Any) -> dict[str, Any]:
    """Build a CLI report from bound task contracts; never writes a repo."""

    task_ids = tuple(dict.fromkeys(_safe(item, field="task_id") for item in (getattr(args, "task_ids", None) or ())))
    raw_lanes = tuple(getattr(args, "lanes", None) or ())
    if not raw_lanes and not task_ids:
        raise ValueError("ritournelle run requires at least one --task-id or --lane contract")
    if raw_lanes:
        lanes = tuple(
            item if isinstance(item, TaskLane) else TaskLane.from_mapping(item)
            for item in raw_lanes
        )
        if task_ids:
            wanted = set(task_ids)
            lanes = tuple(item for item in lanes if item.task_id in wanted)
            missing = wanted.difference(item.task_id for item in lanes)
            if missing:
                raise ValueError("ritournelle run task ids are missing bound contracts")
    elif len(task_ids) > 1:
        raise ValueError(
            "ritournelle run requires bound task contracts before selecting multiple lanes"
        )
    else:
        lanes = tuple(TaskLane(task_id=item) for item in task_ids)
    policy = SupervisorPolicy(
        max_parallel=getattr(args, "max_parallel", 4),
        max_steps=getattr(args, "max_steps", 100),
        max_attempts=getattr(args, "max_attempts", 3),
        max_external_calls=getattr(args, "max_external_calls", 0),
        max_wall_time_seconds=getattr(args, "max_wall_time_seconds", 3600),
        lease_ttl_seconds=getattr(args, "lease_ttl_seconds", 300),
    )
    controls = []
    if getattr(args, "pause", False):
        controls.append("pause")
    if getattr(args, "cancel", False):
        controls.append("cancel")
    if getattr(args, "kill_switch", False):
        controls.append("kill_switch")
    report = run_supervisor(lanes, policy=policy, controls=controls)
    payload = report.as_dict()
    payload.update(
        {
            "command": "ritournelle run",
            "project_id": getattr(args, "project_id", None),
            "policy_path": getattr(args, "policy", None),
            "writes": False,
            "workers_started": False,
        }
    )
    return payload


def supervisor_command(args: Any) -> int:
    from .ritournelle import emit_report

    if any(getattr(args, key, None) for key in ("local_run", "control", "apply", "confirmation", "priority_task")):
        from .local_supervisor import local_command
        return local_command(args)
    report = collect_supervisor_run(args)
    if not getattr(args, "json", False):
        report.update(repo=getattr(args, "repo", "."), facts={
            key: report[key] for key in ("stop_reason", "next_safe_action", "selected_task_ids") if key in report
        })
    emit_report(report, bool(getattr(args, "json", False)))
    return 1 if report["status"] in {"blocked", "cancelled", "paused"} else 0


__all__ = [
    "LANE_RESULTS",
    "STOP_REASONS",
    "SUPERVISOR_INTERFACE_VERSION",
    "StopPolicy",
    "SupervisorPolicy",
    "stop_reasons",
    "SupervisorReport",
    "SupervisorState",
    "TaskLane",
    "collect_supervisor_run",
    "run_supervisor",
    "supervisor_command",
]
