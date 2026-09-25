"""Fail-closed, digest-pinned policy envelopes for bounded autonomy.

The envelope is a pure scope description. It never performs an action;
callers must obtain trusted approval and journal readback before every action.
"""

from __future__ import annotations

import re
import time
import unicodedata
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from .task_metadata import canonical_payload_sha256

POLICY_SCHEMA_VERSION = "0.1"
REQUIRED_FIELDS = (
    "schema_version",
    "repository",
    "base_branch",
    "base_head_sha",
    "project_plan_sha256",
    "allowed_actions",
    "allowed_paths",
    "max_parallel",
    "budgets",
    "expires_at",
    "manual_stop_gates",
    "model_profile",
    "executor_profile",
)
SUPPORTED_ACTIONS = frozenset(
    {
        "read",
        "validate",
        "commit",
        "push",
        "open_pr",
        "request_review",
        "merge_dev",
        "dispatch_worker",
        "acquire_lease",
        "renew_lease",
        "collect_proof",
        "cleanup_worktree",
        "advance_project",
        "sync_workboard_card",
        "reconcile_workboard",
        "prepare_lane",
        "execute_worker",
        "delete_merged_feature_branch",
    }
)
MANUAL_ONLY_ACTIONS = frozenset(
    {
        "stable_promotion",
        "release",
        "deployment",
        "credentials",
        "rulesets",
        "broad_deletion",
        "model_route",
        "app_permissions",
        "destructive_cleanup",
    }
)
REQUIRED_MANUAL_STOP_GATES = frozenset(MANUAL_ONLY_ACTIONS)
REQUIRED_BUDGETS = ("max_tasks", "max_attempts", "max_minutes")
_REPOSITORY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*$")
_ACTION_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_PROFILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")


class PolicyValidationError(ValueError):
    """Raised when a policy cannot be safely materialized."""

    def __init__(self, errors: tuple[str, ...]):
        self.errors = errors
        super().__init__("; ".join(errors))


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _safe_repo_path(value: object) -> bool:
    text = _text(value)
    if (
        not isinstance(value, str)
        or text != value
        or not text
        or text.startswith("/")
        or "\\" in text
        or any(unicodedata.category(char).startswith("C") for char in text)
    ):
        return False
    return all(part not in {"", ".", ".."} for part in text.split("/"))


def _safe_profile(value: object) -> bool:
    text = _text(value)
    return bool(
        isinstance(value, str)
        and text == value
        and text
        and _PROFILE_RE.fullmatch(text)
        and not any(part in {"", ".", ".."} for part in text.split("/"))
    )


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _path_in_scope(path: str, allowed_paths: tuple[str, ...]) -> bool:
    return any(path == allowed or path.startswith(allowed + "/") for allowed in allowed_paths)


def _canonical_policy_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": payload["schema_version"],
        "repository": payload["repository"],
        "base_branch": payload["base_branch"],
        "base_head_sha": payload["base_head_sha"],
        "project_plan_sha256": payload["project_plan_sha256"],
        "allowed_actions": sorted(payload["allowed_actions"]),
        "allowed_paths": sorted(payload["allowed_paths"]),
        "max_parallel": payload["max_parallel"],
        "budgets": {key: payload["budgets"][key] for key in REQUIRED_BUDGETS},
        "expires_at": payload["expires_at"],
        "manual_stop_gates": sorted(payload["manual_stop_gates"]),
        "model_profile": payload["model_profile"],
        "executor_profile": payload["executor_profile"],
    }


def validate_policy_payload(
    payload: Mapping[str, Any], *, now: int | None = None
) -> tuple[str, ...]:
    """Return deterministic validation errors; no implicit defaults are added."""

    errors: list[str] = []
    if not isinstance(payload, Mapping):
        return ("policy must be an object",)
    if any(not isinstance(key, str) for key in payload):
        return ("policy keys must be strings",)
    if now is not None and (not _is_int(now) or now < 0):
        return ("policy now must be a nonnegative Unix timestamp",)
    missing = [field for field in REQUIRED_FIELDS if field not in payload]
    errors.extend(f"policy is missing required field {field}" for field in missing)
    unexpected = sorted(set(payload) - set(REQUIRED_FIELDS) - {"policy_digest"})
    errors.extend(f"policy contains unsupported field {field}" for field in unexpected)
    if missing:
        return tuple(errors)

    if payload.get("schema_version") != POLICY_SCHEMA_VERSION:
        errors.append(f"policy schema_version must be {POLICY_SCHEMA_VERSION}")
    repository = payload.get("repository")
    if not isinstance(repository, str) or not _REPOSITORY_RE.fullmatch(repository):
        errors.append("policy repository must be an owner/name slug")
    if payload.get("base_branch") != "dev":
        errors.append("policy base_branch must be dev")
    if (
        not isinstance(payload.get("base_head_sha"), str)
        or not re.fullmatch(r"[0-9a-f]{40}", payload["base_head_sha"])
    ):
        errors.append("policy base_head_sha must be a Git commit SHA")
    if (
        not isinstance(payload.get("project_plan_sha256"), str)
        or not re.fullmatch(r"[0-9a-f]{64}", payload["project_plan_sha256"])
    ):
        errors.append("policy project_plan_sha256 must be a lowercase SHA-256")

    actions = payload.get("allowed_actions")
    if not isinstance(actions, list) or not actions:
        errors.append("policy allowed_actions must be a non-empty list")
    else:
        normalized_actions = [item.strip() if isinstance(item, str) else "" for item in actions]
        if len(set(normalized_actions)) != len(normalized_actions):
            errors.append("policy allowed_actions must not contain duplicates")
        for original, action in zip(actions, normalized_actions):
            if original != action or not _ACTION_RE.fullmatch(action):
                errors.append(f"policy action is not safe: {action or 'missing'}")
            elif action in MANUAL_ONLY_ACTIONS:
                errors.append(f"policy action remains manual-only: {action}")
            elif action not in SUPPORTED_ACTIONS:
                errors.append(f"policy action is unsupported: {action}")

    paths = payload.get("allowed_paths")
    if not isinstance(paths, list) or not paths:
        errors.append("policy allowed_paths must be a non-empty list")
    else:
        normalized_paths = [item.strip() if isinstance(item, str) else "" for item in paths]
        if len(set(normalized_paths)) != len(normalized_paths):
            errors.append("policy allowed_paths must not contain duplicates")
        for path in normalized_paths:
            if not _safe_repo_path(path):
                errors.append(f"policy allowed_paths contains an unsafe path: {path or 'missing'}")

    max_parallel = payload.get("max_parallel")
    if not _is_int(max_parallel) or not 1 <= max_parallel <= 64:
        errors.append("policy max_parallel must be an integer from 1 through 64")

    budgets = payload.get("budgets")
    if not isinstance(budgets, Mapping):
        errors.append("policy budgets must be an object")
    elif any(not isinstance(key, str) for key in budgets):
        errors.append("policy budget keys must be strings")
    else:
        missing_budgets = [key for key in REQUIRED_BUDGETS if key not in budgets]
        errors.extend(f"policy budgets is missing {key}" for key in missing_budgets)
        unexpected_budgets = sorted(set(budgets) - set(REQUIRED_BUDGETS))
        errors.extend(f"policy budget is unsupported: {key}" for key in unexpected_budgets)
        for key in REQUIRED_BUDGETS:
            value = budgets.get(key)
            if not _is_int(value) or value < 1:
                errors.append(f"policy budget {key} must be a positive integer")

    expires_at = payload.get("expires_at")
    if not _is_int(expires_at) or expires_at < 1:
        errors.append("policy expires_at must be a positive Unix timestamp")
    elif now is not None and expires_at <= now:
        errors.append("policy has expired")

    gates = payload.get("manual_stop_gates")
    if not isinstance(gates, list):
        errors.append("policy manual_stop_gates must be a list")
    else:
        normalized_gates = [item.strip() if isinstance(item, str) else "" for item in gates]
        if len(set(normalized_gates)) != len(normalized_gates):
            errors.append("policy manual_stop_gates must not contain duplicates")
        missing_gates = sorted(REQUIRED_MANUAL_STOP_GATES - set(normalized_gates))
        errors.extend(f"policy manual_stop_gates is missing {gate}" for gate in missing_gates)
        for original, gate in zip(gates, normalized_gates):
            if original != gate or not _ACTION_RE.fullmatch(gate):
                errors.append(f"policy manual stop gate is not safe: {gate or 'missing'}")

    if not _safe_profile(payload.get("model_profile")):
        errors.append("policy model_profile must be a safe profile id")
    if not _safe_profile(payload.get("executor_profile")):
        errors.append("policy executor_profile must be a safe profile id")

    supplied_digest = payload.get("policy_digest")
    if supplied_digest is not None:
        if not isinstance(supplied_digest, str) or len(supplied_digest) != 64 or any(
            char not in "0123456789abcdef" for char in supplied_digest
        ):
            errors.append("policy_digest must be a lowercase SHA-256 digest")
        elif not errors:
            expected_digest = canonical_payload_sha256(_canonical_policy_payload(payload))
            if supplied_digest != expected_digest:
                errors.append("policy_digest does not match the canonical policy payload")
    return tuple(errors)


@dataclass(frozen=True)
class AutonomyPolicy:
    schema_version: str
    repository: str
    base_branch: str
    base_head_sha: str
    project_plan_sha256: str
    allowed_actions: tuple[str, ...]
    allowed_paths: tuple[str, ...]
    max_parallel: int
    budgets: tuple[tuple[str, int], ...]
    expires_at: int
    manual_stop_gates: tuple[str, ...]
    model_profile: str
    executor_profile: str
    policy_digest: str

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "repository": self.repository,
            "base_branch": self.base_branch,
            "base_head_sha": self.base_head_sha,
            "project_plan_sha256": self.project_plan_sha256,
            "allowed_actions": list(self.allowed_actions),
            "allowed_paths": list(self.allowed_paths),
            "max_parallel": self.max_parallel,
            "budgets": dict(self.budgets),
            "expires_at": self.expires_at,
            "manual_stop_gates": list(self.manual_stop_gates),
            "model_profile": self.model_profile,
            "executor_profile": self.executor_profile,
        }

    def declares_action(self, action: str) -> bool:
        """Check scope only; this does not authorize the action."""

        return (
            isinstance(action, str)
            and action in self.allowed_actions
            and action not in MANUAL_ONLY_ACTIONS
        )

    def declares_path(self, path: str) -> bool:
        """Check scope only; the current approval and usage still need readback."""

        return _safe_repo_path(path) and _path_in_scope(path, self.allowed_paths)

    def is_expired(self, now: int) -> bool:
        return self.expires_at <= now

    def budget(self, name: str) -> int:
        return dict(self.budgets)[name]


def materialize_policy(payload: Mapping[str, Any], *, now: int | None = None) -> AutonomyPolicy:
    """Validate and materialize a policy with a deterministic digest."""

    errors = validate_policy_payload(payload, now=now)
    if errors:
        raise PolicyValidationError(errors)
    canonical = _canonical_policy_payload(payload)
    return AutonomyPolicy(
        schema_version=payload["schema_version"],
        repository=payload["repository"],
        base_branch=payload["base_branch"],
        base_head_sha=payload["base_head_sha"],
        project_plan_sha256=payload["project_plan_sha256"],
        allowed_actions=tuple(sorted(payload["allowed_actions"])),
        allowed_paths=tuple(sorted(payload["allowed_paths"])),
        max_parallel=payload["max_parallel"],
        budgets=tuple((key, payload["budgets"][key]) for key in REQUIRED_BUDGETS),
        expires_at=payload["expires_at"],
        manual_stop_gates=tuple(sorted(payload["manual_stop_gates"])),
        model_profile=payload["model_profile"],
        executor_profile=payload["executor_profile"],
        policy_digest=canonical_payload_sha256(canonical),
    )


@dataclass(frozen=True)
class VerifiedApproval:
    """Evidence returned by the trusted approval owner, never by a task contract."""

    policy_digest: str
    approval_ref: str
    approved_at: int
    expires_at: int


@dataclass(frozen=True)
class PolicyUsage:
    """Current project-journal counters read immediately before an action."""

    policy_digest: str
    initial_base_head_sha: str
    base_head_sha: str
    base_lineage_verified: bool
    project_plan_sha256: str
    sequence: int
    tasks_started: int
    attempts_started: int
    active_workers: int
    elapsed_minutes: int
    active_stop_gates: tuple[str, ...] = ()


@dataclass(frozen=True)
class ActionIntent:
    """Exact action and source identity proposed by a caller."""

    action: str
    repository: str
    base_branch: str
    base_head_sha: str
    project_plan_sha256: str
    expected_source_sha256: str
    paths: tuple[str, ...]
    model_profile: str
    executor_profile: str


@dataclass(frozen=True)
class VerifiedActionScope:
    """Actual action paths read from the task owner or live external diff."""

    action: str
    paths: tuple[str, ...]
    source_sha256: str
    effect_classes: tuple[str, ...]


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    blockers: tuple[str, ...]
    policy_digest: str
    observed_sequence: int | None
    verified_scope_sha256: str | None = None


def _valid_counter(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def authorize_action(
    policy: AutonomyPolicy,
    intent: ActionIntent,
    *,
    read_verified_approval: Callable[[str], VerifiedApproval | None],
    read_project_usage: Callable[[str], PolicyUsage | None],
    read_verified_scope: Callable[[ActionIntent], VerifiedActionScope | None],
    clock: Callable[[], int] = lambda: int(time.time()),
) -> PolicyDecision:
    """Recheck one bounded action against trusted approval and journal readers.

    This produces a decision, never an irrevocable bearer token. The writer must
    recheck the observed journal sequence at its mutation boundary and use an
    intent receipt for external writes whose result may be indeterminate.
    """

    if not isinstance(policy, AutonomyPolicy):
        return PolicyDecision(False, ("policy_invalid_or_expired",), "", None)
    if not isinstance(intent, ActionIntent) or not all(
        isinstance(value, str)
        for value in (
            intent.action, intent.repository, intent.base_branch,
            intent.base_head_sha, intent.project_plan_sha256,
            intent.expected_source_sha256, intent.model_profile,
            intent.executor_profile,
        )
    ) or not isinstance(intent.paths, tuple) or any(
        not isinstance(path, str) for path in intent.paths
    ):
        return PolicyDecision(False, ("action_intent_invalid",), policy.policy_digest, None)
    blockers: list[str] = []
    try:
        now = clock()
        if not _valid_counter(now):
            raise ValueError("clock must return a nonnegative integer")
        validated = materialize_policy(policy.canonical_payload, now=now)
        if validated.policy_digest != policy.policy_digest:
            raise ValueError("policy digest drifted")
    except Exception:
        return PolicyDecision(False, ("policy_invalid_or_expired",), policy.policy_digest, None)

    if intent.repository != policy.repository:
        blockers.append("repository_mismatch")
    if intent.base_branch != policy.base_branch:
        blockers.append("base_branch_mismatch")
    if intent.project_plan_sha256 != policy.project_plan_sha256:
        blockers.append("project_plan_mismatch")
    if not re.fullmatch(r"[0-9a-f]{64}", intent.expected_source_sha256):
        blockers.append("expected_source_invalid")
    if intent.action in MANUAL_ONLY_ACTIONS:
        blockers.append("manual_only_action")
    elif intent.action not in policy.allowed_actions or intent.action not in SUPPORTED_ACTIONS:
        blockers.append("action_not_declared")
    if intent.model_profile != policy.model_profile:
        blockers.append("model_profile_mismatch")
    if intent.executor_profile != policy.executor_profile:
        blockers.append("executor_profile_mismatch")
    scope_required = intent.action not in {"read", "validate"}
    if scope_required and not intent.paths:
        blockers.append("write_scope_missing")
    if (
        not isinstance(intent.paths, tuple)
        or any(not isinstance(path, str) for path in intent.paths)
        or len(intent.paths) != len(set(intent.paths))
        or any(
            not _safe_repo_path(path) or not _path_in_scope(path, policy.allowed_paths)
            for path in intent.paths
        )
    ):
        blockers.append("path_outside_policy")

    try:
        approval = read_verified_approval(policy.policy_digest)
    except Exception:
        approval = None
    if (
        not isinstance(approval, VerifiedApproval)
        or approval.policy_digest != policy.policy_digest
        or not isinstance(approval.approval_ref, str)
        or not 1 <= len(approval.approval_ref) <= 256
        or approval.approval_ref != approval.approval_ref.strip()
        or any(unicodedata.category(char).startswith("C") for char in approval.approval_ref)
        or not _valid_counter(approval.approved_at)
        or not _valid_counter(approval.expires_at)
        or approval.approved_at > now
        or approval.expires_at <= now
    ):
        blockers.append("verified_approval_missing_or_stale")

    try:
        usage = read_project_usage(policy.policy_digest)
    except Exception:
        usage = None
    if not isinstance(usage, PolicyUsage):
        blockers.append("project_usage_unavailable")
        return PolicyDecision(False, tuple(sorted(set(blockers))), policy.policy_digest, None)

    observed_sequence = usage.sequence if _valid_counter(usage.sequence) else None
    if (
        usage.policy_digest != policy.policy_digest
        or usage.initial_base_head_sha != policy.base_head_sha
        or not isinstance(usage.base_head_sha, str)
        or not re.fullmatch(r"[0-9a-f]{40}", usage.base_head_sha)
        or usage.base_lineage_verified is not True
        or usage.project_plan_sha256 != policy.project_plan_sha256
        or observed_sequence is None
        or not all(
            _valid_counter(value)
            for value in (
                usage.tasks_started, usage.attempts_started,
                usage.active_workers, usage.elapsed_minutes,
            )
        )
        or not isinstance(usage.active_stop_gates, tuple)
        or any(not isinstance(gate, str) for gate in usage.active_stop_gates)
    ):
        blockers.append("project_usage_binding_invalid")
        return PolicyDecision(False, tuple(sorted(set(blockers))), policy.policy_digest, observed_sequence)

    if intent.base_head_sha != usage.base_head_sha:
        blockers.append("base_head_mismatch")
    if usage.active_stop_gates:
        blockers.append("manual_stop_gate_active")
    if usage.elapsed_minutes >= policy.budget("max_minutes"):
        blockers.append("time_budget_exhausted")
    if intent.action in {"acquire_lease", "dispatch_worker", "prepare_lane"}:
        if usage.tasks_started >= policy.budget("max_tasks"):
            blockers.append("task_budget_exhausted")
        if usage.active_workers >= policy.max_parallel:
            blockers.append("parallel_limit_reached")
    if intent.action in {"dispatch_worker", "execute_worker"}:
        if usage.attempts_started >= policy.budget("max_attempts"):
            blockers.append("attempt_budget_exhausted")
    verified_scope_sha256: str | None = None
    if scope_required and not blockers:
        try:
            scope = read_verified_scope(intent)
        except Exception:
            scope = None
        if (
            not isinstance(scope, VerifiedActionScope)
            or not isinstance(scope.action, str)
            or scope.action != intent.action
            or not isinstance(scope.paths, tuple)
            or any(not isinstance(path, str) for path in scope.paths)
            or len(scope.paths) != len(set(scope.paths))
            or not isinstance(scope.source_sha256, str)
            or not re.fullmatch(r"[0-9a-f]{64}", scope.source_sha256)
            or not isinstance(scope.effect_classes, tuple)
            or not scope.effect_classes
            or any(not isinstance(value, str) for value in scope.effect_classes)
            or len(scope.effect_classes) != len(set(scope.effect_classes))
            or any(
                value not in MANUAL_ONLY_ACTIONS and value != "bounded_task_mutation"
                for value in scope.effect_classes
            )
        ):
            blockers.append("verified_scope_unavailable")
        else:
            if any(value in MANUAL_ONLY_ACTIONS for value in scope.effect_classes):
                blockers.append("manual_only_effect")
            if (
                not scope.paths
                or scope.source_sha256 != intent.expected_source_sha256
                or set(scope.paths) != set(intent.paths)
                or any(
                    not _safe_repo_path(path)
                    or not _path_in_scope(path, policy.allowed_paths)
                    for path in scope.paths
                )
            ):
                blockers.append("verified_scope_mismatch")
            else:
                verified_scope_sha256 = scope.source_sha256

    return PolicyDecision(
        not blockers, tuple(sorted(set(blockers))), policy.policy_digest,
        observed_sequence, verified_scope_sha256,
    )


__all__ = [
    "AutonomyPolicy",
    "ActionIntent",
    "PolicyDecision",
    "PolicyUsage",
    "VerifiedApproval",
    "VerifiedActionScope",
    "authorize_action",
    "MANUAL_ONLY_ACTIONS",
    "POLICY_SCHEMA_VERSION",
    "PolicyValidationError",
    "REQUIRED_BUDGETS",
    "REQUIRED_MANUAL_STOP_GATES",
    "SUPPORTED_ACTIONS",
    "materialize_policy",
    "validate_policy_payload",
]
