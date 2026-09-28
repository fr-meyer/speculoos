"""Policy-gated Workboard dispatch and evidence reconciliation planning.

Speculoos owns the task frontier and worker-pool admission. Workboard is a
subordinate operational surface. This module converts an admitted plan plus
replaceable card/workspace mappings and observed attempts into deterministic
proposals. It never calls Workboard during planning; application is a separate,
explicitly confirmed adapter boundary.
"""

from __future__ import annotations

import os
import posixpath
import re
import stat
import subprocess
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping, Protocol, runtime_checkable

from .task_metadata import HEX_SHA256_RE, TASK_ID_RE, canonical_payload_sha256
from .worker_pool import WorkerPoolPlan
from .parallel_reservation_journal import collect_parallel_launch_binding
from .parallel_reservations import ReservationPolicy
from .workboard_readback import inspect_workboard_launch
from .workboard_gateway_reader import VerifiedGatewayRunsReader
from .workboard_receipt import (
    DispatchReceiptContext, persist_dispatch_intent, read_dispatch_intent,
)

WORKBOARD_DISPATCH_INTERFACE_VERSION = "6"
WORKBOARD_DISPATCH_ACTION = "workboard_dispatch"
WORKBOARD_RECONCILE_ACTION = "workboard_dispatch_reconcile"
_VALID_ATTEMPT_STATUSES = {"running", "completed", "failed", "cancelled"}
_VALID_PROOF_STATUSES = {"missing", "pending", "passed", "failed"}
_VALID_OPERATION_ACTIONS = {"dispatch", "reconcile", "blocked", "noop"}
_SAFE_ID_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._:-")


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _non_negative_int(value: object, *, field: str, default: int = 0) -> int:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"Workboard dispatch {field} must be a non-negative integer")
    return value


def _safe_external_id(value: object, *, field: str) -> str:
    text = _text(value)
    if not text or len(text) > 256 or not all(char in _SAFE_ID_CHARS for char in text):
        raise ValueError(f"Workboard dispatch {field} is unsafe")
    return text


def _safe_task_id(value: object, *, field: str = "task_id") -> str:
    text = _text(value)
    if not TASK_ID_RE.fullmatch(text):
        raise ValueError(f"Workboard dispatch {field} must be a path-safe id")
    return text


def _workspace_path(value: object) -> str:
    if not isinstance(value, str) or value != value.strip():
        raise ValueError("Workboard dispatch workspace must be a canonical string")
    if (
        not value.startswith("/")
        or "\\" in value
        or any(unicodedata.category(char).startswith("C") for char in value)
    ):
        raise ValueError("Workboard dispatch workspace must be a safe absolute path")
    normalized = posixpath.normpath(value)
    parts = value.split("/")[1:]
    if normalized != value or not parts or any(part in {"", ".", ".."} for part in parts):
        raise ValueError("Workboard dispatch workspace must use canonical path syntax")
    return normalized


@dataclass(frozen=True)
class WorkboardDispatchPolicy:
    max_dispatch: int
    allow_dispatch: bool = False
    require_existing_workspace: bool = True
    heartbeat_timeout_seconds: int = 120
    require_proof_for_closeout: bool = True

    def __post_init__(self) -> None:
        if isinstance(self.max_dispatch, bool) or not isinstance(self.max_dispatch, int) or self.max_dispatch < 1:
            raise ValueError("Workboard dispatch max_dispatch must be positive")
        for field_name in (
            "allow_dispatch",
            "require_existing_workspace",
            "require_proof_for_closeout",
        ):
            if not isinstance(getattr(self, field_name), bool):
                raise ValueError(f"Workboard dispatch {field_name} must be boolean")
        if isinstance(self.heartbeat_timeout_seconds, bool) or not isinstance(self.heartbeat_timeout_seconds, int) or self.heartbeat_timeout_seconds < 1:
            raise ValueError("Workboard dispatch heartbeat_timeout_seconds must be positive")

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "max_dispatch": self.max_dispatch,
            "allow_dispatch": self.allow_dispatch,
            "require_existing_workspace": self.require_existing_workspace,
            "heartbeat_timeout_seconds": self.heartbeat_timeout_seconds,
            "require_proof_for_closeout": self.require_proof_for_closeout,
        }


@dataclass(frozen=True)
class WorkboardCardMapping:
    task_id: str
    card_id: str
    idempotency_key: str
    contract_sha256: str
    workspace: str
    workspace_owner: str = "speculoos"

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "WorkboardCardMapping":
        task_id = _safe_task_id(value.get("task_id"))
        card_id = _safe_external_id(value.get("card_id") or value.get("id"), field="card_id")
        key = _text(value.get("idempotency_key"))
        if not key or len(key) > 512:
            raise ValueError(f"Workboard dispatch idempotency_key is required for {task_id}")
        digest = _text(value.get("contract_sha256"))
        if not HEX_SHA256_RE.fullmatch(digest):
            raise ValueError(f"Workboard dispatch contract_sha256 is invalid for {task_id}")
        owner = _safe_external_id(value.get("workspace_owner") or "speculoos", field="workspace_owner")
        raw_workspace = _text(value.get("workspace"))
        workspace = _workspace_path(raw_workspace) if raw_workspace else ""
        return cls(
            task_id=task_id,
            card_id=card_id,
            idempotency_key=key,
            contract_sha256=digest,
            workspace=workspace,
            workspace_owner=owner,
        )

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "card_id": self.card_id,
            "idempotency_key": self.idempotency_key,
            "contract_sha256": self.contract_sha256,
            "workspace": self.workspace,
            "workspace_owner": self.workspace_owner,
        }


@dataclass(frozen=True)
class ObservedWorkboardAttempt:
    task_id: str
    card_id: str
    attempt_id: str
    attempt: int
    worker_id: str
    lease_id: str
    status: str
    session_id: str | None
    started_at: int
    last_heartbeat_at: int
    proof_status: str
    closeout_status: str | None

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "ObservedWorkboardAttempt":
        task_id = _safe_task_id(value.get("task_id"))
        status = _text(value.get("status")) or "running"
        if status not in _VALID_ATTEMPT_STATUSES:
            raise ValueError(f"Workboard dispatch attempt status is unsupported: {status}")
        proof_status = _text(value.get("proof_status")) or "missing"
        if proof_status not in _VALID_PROOF_STATUSES:
            raise ValueError(f"Workboard dispatch proof status is unsupported: {proof_status}")
        closeout = _text(value.get("closeout_status")) or None
        if closeout is not None and closeout not in {"pending", "ready", "blocked", "closed"}:
            raise ValueError(f"Workboard dispatch closeout status is unsupported: {closeout}")
        started_at = _non_negative_int(value.get("started_at"), field="started_at")
        last_heartbeat_at = _non_negative_int(
            value.get("last_heartbeat_at"), field="last_heartbeat_at"
        )
        if started_at > last_heartbeat_at:
            raise ValueError("Workboard dispatch attempt timestamps are inconsistent")
        attempt_number = _non_negative_int(value.get("attempt"), field="attempt", default=1)
        if attempt_number < 1:
            raise ValueError("Workboard dispatch attempt must be positive")
        return cls(
            task_id=task_id,
            card_id=_safe_external_id(value.get("card_id"), field="attempt card_id"),
            attempt_id=_safe_external_id(value.get("attempt_id"), field="attempt_id"),
            attempt=attempt_number,
            worker_id=_safe_external_id(value.get("worker_id"), field="worker_id"),
            lease_id=_safe_external_id(value.get("lease_id"), field="lease_id"),
            status=status,
            session_id=(
                _safe_external_id(value.get("session_id"), field="session_id")
                if _text(value.get("session_id"))
                else None
            ),
            started_at=started_at,
            last_heartbeat_at=last_heartbeat_at,
            proof_status=proof_status,
            closeout_status=closeout,
        )

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "card_id": self.card_id,
            "attempt_id": self.attempt_id,
            "attempt": self.attempt,
            "worker_id": self.worker_id,
            "lease_id": self.lease_id,
            "status": self.status,
            "session_id": self.session_id,
            "started_at": self.started_at,
            "last_heartbeat_at": self.last_heartbeat_at,
            "proof_status": self.proof_status,
            "closeout_status": self.closeout_status,
        }


@dataclass(frozen=True)
class DispatchOperation:
    task_id: str
    action: str
    reason: str
    blockers: tuple[str, ...]
    card_id: str | None = None
    attempt_id: str | None = None
    idempotency_key: str | None = None
    payload: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        if self.action not in _VALID_OPERATION_ACTIONS:
            raise ValueError(f"Workboard dispatch operation action is unsupported: {self.action}")

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "action": self.action,
            "reason": self.reason,
            "blockers": list(self.blockers),
            "card_id": self.card_id,
            "attempt_id": self.attempt_id,
            "idempotency_key": self.idempotency_key,
            "payload": self.payload,
        }


@dataclass(frozen=True)
class WorkboardDispatchPlan:
    operations: tuple[DispatchOperation, ...]
    policy: WorkboardDispatchPolicy
    frontier_sha256: str
    plan_sha256: str
    dispatch_allowed: bool
    mutation_performed: bool = False
    dispatch_performed: bool = False

    @property
    def dispatches(self) -> tuple[DispatchOperation, ...]:
        return tuple(item for item in self.operations if item.action == "dispatch")

    @property
    def blocked(self) -> tuple[DispatchOperation, ...]:
        return tuple(item for item in self.operations if item.action == "blocked")

    @property
    def reconciliations(self) -> tuple[DispatchOperation, ...]:
        return tuple(item for item in self.operations if item.action == "reconcile")

    def operation_for(self, task_id: str) -> DispatchOperation:
        for item in self.operations:
            if item.task_id == task_id:
                return item
        raise KeyError(task_id)

    def as_dict(self) -> dict[str, Any]:
        return {
            "interface_version": WORKBOARD_DISPATCH_INTERFACE_VERSION,
            "operations": [item.canonical_payload for item in self.operations],
            "policy": self.policy.canonical_payload,
            "frontier_sha256": self.frontier_sha256,
            "plan_sha256": self.plan_sha256,
            "dispatch_allowed": self.dispatch_allowed,
            "mutation_performed": self.mutation_performed,
            "dispatch_performed": self.dispatch_performed,
        }


@dataclass(frozen=True)
class DispatchResult:
    dispatched_attempt_ids: tuple[str, ...]
    reconciled_attempt_ids: tuple[str, ...]
    mutation_performed: bool
    dispatch_performed: bool
    policy_digest: str
    plan_sha256: str


class WorkboardDispatchPartialFailure(RuntimeError):
    """A later writer operation failed after earlier mutations succeeded."""

    def __init__(self, result: DispatchResult) -> None:
        self.result = result
        super().__init__(
            "Workboard dispatch stopped after partial writer success: "
            f"dispatched={list(result.dispatched_attempt_ids)} "
            f"reconciled={list(result.reconciled_attempt_ids)}"
        )


@dataclass(frozen=True)
class VerifiedWorkspace:
    """Live no-follow directory identity held across one dispatch call."""

    requested_path: str
    descriptor_path: str
    directory_fd: int
    device: int
    inode: int
    root_device: int
    root_inode: int

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "requested_path": self.requested_path,
            "descriptor_path": self.descriptor_path,
            "device": self.device,
            "inode": self.inode,
            "root_device": self.root_device,
            "root_inode": self.root_inode,
        }


@dataclass(frozen=True)
class _WorkspaceRoot:
    path: str
    directory_fd: int
    device: int
    inode: int
    owner_uid: int


@runtime_checkable
class WorkboardDispatchWriter(Protocol):
    """External boundary consuming a live workspace descriptor before return."""

    def dispatch_card(
        self,
        payload: Mapping[str, Any],
        *,
        workspace: VerifiedWorkspace | None,
    ) -> str:
        ...

    def reconcile_attempt(self, attempt_id: str, payload: Mapping[str, Any]) -> None:
        ...


@runtime_checkable
class WorkboardRunsReader(Protocol):
    """Operational read seam; its implementation must authenticate the Gateway.

    This protocol is not an authenticated transport implementation. Saved JSON
    belongs to offline inspection and cannot substitute for a fresh reader call.
    """

    def read_card_runs(self, card_id: str) -> Mapping[str, Any] | None:
        ...


def reconcile_workboard_dispatch(
    repo: Path,
    *,
    project_id: str,
    reservation_policy: ReservationPolicy,
    reservation_lease_id: str,
    receipt_directory_fd: int,
    run_id: str,
    reader: WorkboardRunsReader,
    apply: bool = False,
    confirmation: str | None = None,
) -> dict[str, Any]:
    """Correlate an existing intent on restart without invoking a dispatch writer.

    Every call obtains a fresh operational read, then uses the canonical private
    journal CAS. Only exact prepared/accepted launch association is persisted.
    The installed Gateway reader is available; physical resource fencing remains pending.
    """
    if not isinstance(reader, WorkboardRunsReader):
        raise TypeError("Workboard reconciliation requires an operational runs reader")
    receipt_fd = os.dup(receipt_directory_fd)
    try:
        receipt = read_dispatch_intent(directory_fd=receipt_fd, run_id=run_id)

        def verify_receipt() -> None:
            current = read_dispatch_intent(directory_fd=receipt_fd, run_id=run_id)
            if current != receipt:
                raise ValueError("Workboard dispatch intent changed during readback")

        transport_evidence = None

        def read_launch():
            nonlocal transport_evidence
            if isinstance(reader, VerifiedGatewayRunsReader):
                runs, transport_evidence = reader.read_card_runs_with_evidence(
                    receipt.payload["card_id"],
                )
            else:
                runs = reader.read_card_runs(receipt.payload["card_id"])
            verify_receipt()
            return inspect_workboard_launch(receipt, runs)

        result = collect_parallel_launch_binding(
            repo, project_id, reservation_policy,
            receipt=receipt, reservation_lease_id=reservation_lease_id,
            read_launch=read_launch, verify_receipt=verify_receipt,
            apply=apply, confirmation=confirmation,
        )
        if isinstance(reader, VerifiedGatewayRunsReader):
            if transport_evidence is None:
                raise RuntimeError("Authenticated Gateway readback has no transport proof")
            evidence = transport_evidence
            return {
                **result,
                "authenticated_transport_implemented": True,
                "gateway_readback": {
                    "boot_id": evidence.boot_id,
                    "worker_namespace": evidence.worker_namespace,
                    "auth_method": evidence.auth_method,
                    "image_id": evidence.image_id,
                    "started_at": evidence.started_at,
                },
            }
        return result
    finally:
        os.close(receipt_fd)


def _policy_digest(policy_authority: object) -> str:
    digest = _text(
        policy_authority.get("policy_digest")
        if isinstance(policy_authority, Mapping)
        else getattr(policy_authority, "policy_digest", None)
    )
    if not HEX_SHA256_RE.fullmatch(digest):
        raise PermissionError("Workboard dispatch policy authority must expose a lowercase SHA-256 policy_digest")
    return digest


def _operation_policy_action(operation: DispatchOperation) -> str:
    if operation.action == "dispatch":
        return WORKBOARD_DISPATCH_ACTION
    if operation.action == "reconcile":
        return WORKBOARD_RECONCILE_ACTION
    raise ValueError(f"Workboard operation is not mutating: {operation.action}")


def workboard_operation_authorization_digest(
    policy_digest: str,
    plan_sha256: str,
    operation: DispatchOperation,
) -> str:
    """Bind authority to one immutable operation in one immutable plan."""

    digest = _text(policy_digest)
    if not HEX_SHA256_RE.fullmatch(digest):
        raise ValueError("Workboard operation authority policy_digest must be a lowercase SHA-256")
    plan_digest = _text(plan_sha256)
    if not HEX_SHA256_RE.fullmatch(plan_digest):
        raise ValueError("Workboard operation authority plan_sha256 must be a lowercase SHA-256")
    return canonical_payload_sha256(
        {
            "interface_version": WORKBOARD_DISPATCH_INTERFACE_VERSION,
            "policy_digest": digest,
            "plan_sha256": plan_digest,
            "action": _operation_policy_action(operation),
            "operation": operation.canonical_payload,
        }
    )


def _policy_allows_operation(
    policy_authority: object,
    *,
    policy_digest: str,
    plan_sha256: str,
    operation: DispatchOperation,
) -> bool:
    action = _operation_policy_action(operation)
    authorization_digest = workboard_operation_authorization_digest(
        policy_digest, plan_sha256, operation
    )
    allows = getattr(policy_authority, "allows_operation", None)
    if callable(allows):
        return bool(
            allows(
                action=action,
                plan_sha256=plan_sha256,
                operation=operation.canonical_payload,
                authorization_digest=authorization_digest,
            )
        )
    if isinstance(policy_authority, Mapping):
        actions = policy_authority.get("allowed_actions", [])
        operation_digests = policy_authority.get("allowed_operation_digests", [])
        return (
            isinstance(actions, list)
            and action in actions
            and isinstance(operation_digests, list)
            and authorization_digest in operation_digests
        )
    return False


def _candidate_ids(plan: WorkerPoolPlan) -> tuple[str, ...]:
    return tuple(plan.admitted_task_ids)


def _plan_digest(plan: WorkboardDispatchPlan) -> str:
    return canonical_payload_sha256(
        {
            "interface_version": WORKBOARD_DISPATCH_INTERFACE_VERSION,
            "operations": [item.canonical_payload for item in plan.operations],
            "policy": plan.policy.canonical_payload,
            "frontier_sha256": plan.frontier_sha256,
            "dispatch_allowed": plan.dispatch_allowed,
            "mutation_performed": False,
            "dispatch_performed": False,
        }
    )


def plan_workboard_dispatch(
    pool_plan: WorkerPoolPlan,
    *,
    card_mappings: Iterable[WorkboardCardMapping | Mapping[str, Any]],
    observed_attempts: Iterable[ObservedWorkboardAttempt | Mapping[str, Any]] = (),
    policy: WorkboardDispatchPolicy,
    now: int,
) -> WorkboardDispatchPlan:
    """Build dispatch/reconciliation proposals without any Workboard call."""

    now = _non_negative_int(now, field="now")
    mappings = tuple(
        item if isinstance(item, WorkboardCardMapping) else WorkboardCardMapping.from_mapping(item)
        for item in card_mappings
    )
    by_task: dict[str, WorkboardCardMapping] = {}
    by_card: dict[str, WorkboardCardMapping] = {}
    by_idempotency: dict[str, WorkboardCardMapping] = {}
    for mapping in mappings:
        if mapping.task_id in by_task:
            raise ValueError(f"Workboard dispatch has duplicate task mapping: {mapping.task_id}")
        if mapping.card_id in by_card:
            raise ValueError(f"Workboard dispatch has duplicate card mapping: {mapping.card_id}")
        if mapping.idempotency_key in by_idempotency:
            raise ValueError(
                f"Workboard dispatch has duplicate idempotency mapping: {mapping.idempotency_key}"
            )
        by_task[mapping.task_id] = mapping
        by_card[mapping.card_id] = mapping
        by_idempotency[mapping.idempotency_key] = mapping
    attempts = tuple(
        item if isinstance(item, ObservedWorkboardAttempt) else ObservedWorkboardAttempt.from_mapping(item)
        for item in observed_attempts
    )
    for attempt in attempts:
        if attempt.started_at > now or attempt.last_heartbeat_at > now:
            raise ValueError(
                f"Workboard dispatch attempt timestamps cannot be in the future: {attempt.task_id}"
            )
    by_task_attempts: dict[str, list[ObservedWorkboardAttempt]] = {}
    by_attempt_id: dict[str, ObservedWorkboardAttempt] = {}
    attempts_by_lease: dict[str, list[ObservedWorkboardAttempt]] = {}
    for attempt in attempts:
        if attempt.attempt_id in by_attempt_id:
            raise ValueError(f"Workboard dispatch has duplicate attempt_id: {attempt.attempt_id}")
        by_attempt_id[attempt.attempt_id] = attempt
        by_task_attempts.setdefault(attempt.task_id, []).append(attempt)
        attempts_by_lease.setdefault(attempt.lease_id, []).append(attempt)
    duplicate_leases = {
        lease_id for lease_id, lease_attempts in attempts_by_lease.items() if len(lease_attempts) > 1
    }
    admitted_contracts = dict(pool_plan.admitted_contract_sha256)
    reconciliation_decisions = {
        decision.task_id: decision
        for decision in pool_plan.decisions
        if decision.action in {"already_running", "recover"}
    }
    recovery_leases = {
        (proposal.task_id, proposal.lease_id)
        for proposal in pool_plan.recovery_proposals
        if proposal.action == "reclaim_lease"
    }

    operations: list[DispatchOperation] = []
    dispatched = 0
    for task_id in sorted(set(_candidate_ids(pool_plan)) | set(by_task_attempts)):
        mapping = by_task.get(task_id)
        task_attempts = sorted(
            by_task_attempts.get(task_id, []), key=lambda item: (item.attempt, item.started_at, item.attempt_id)
        )
        task_duplicate_leases = tuple(
            sorted({item.lease_id for item in task_attempts if item.lease_id in duplicate_leases})
        )
        if task_duplicate_leases:
            operations.append(
                DispatchOperation(
                    task_id,
                    "blocked",
                    "duplicate_lease",
                    tuple(f"duplicate_lease:{lease_id}" for lease_id in task_duplicate_leases),
                    card_id=mapping.card_id if mapping is not None else None,
                )
            )
            continue
        if mapping is None:
            operations.append(
                DispatchOperation(task_id, "blocked", "missing_card_mapping", ("card_mapping_required",))
            )
            continue
        expected_contract_sha256 = admitted_contracts.get(task_id)
        if task_id in pool_plan.admitted_task_ids and (
            not expected_contract_sha256
            or mapping.contract_sha256 != expected_contract_sha256
        ):
            operations.append(
                DispatchOperation(
                    task_id,
                    "blocked",
                    "contract_identity_mismatch",
                    (
                        f"expected_contract:{expected_contract_sha256 or 'missing'}",
                        f"mapping_contract:{mapping.contract_sha256}",
                    ),
                    card_id=mapping.card_id,
                )
            )
            continue
        mismatched_cards = tuple(
            sorted({attempt.card_id for attempt in task_attempts if attempt.card_id != mapping.card_id})
        )
        if mismatched_cards:
            operations.append(
                DispatchOperation(
                    task_id,
                    "blocked",
                    "card_identity_mismatch",
                    tuple([f"expected_card:{mapping.card_id}"] + [f"observed_card:{item}" for item in mismatched_cards]),
                    card_id=mapping.card_id,
                )
            )
            continue
        history_blockers: list[str] = []
        attempt_numbers = tuple(item.attempt for item in task_attempts)
        if len(set(attempt_numbers)) != len(attempt_numbers):
            history_blockers.append("duplicate_attempt_number")
        if attempt_numbers and attempt_numbers != tuple(range(1, len(attempt_numbers) + 1)):
            history_blockers.append("non_sequential_attempt_numbers")
        for prior_attempt, next_attempt in zip(task_attempts, task_attempts[1:]):
            if prior_attempt.status not in {"failed", "cancelled"}:
                history_blockers.append(
                    f"prior_attempt_not_retryable:{prior_attempt.attempt_id}:{prior_attempt.status}"
                )
            if next_attempt.started_at < prior_attempt.last_heartbeat_at:
                history_blockers.append(
                    f"overlapping_attempts:{prior_attempt.attempt_id}:{next_attempt.attempt_id}"
                )
        if history_blockers:
            operations.append(
                DispatchOperation(
                    task_id,
                    "blocked",
                    "duplicate_attempt",
                    tuple(
                        sorted(
                            {f"attempt:{item.attempt_id}" for item in task_attempts}
                            | set(history_blockers)
                        )
                    ),
                    card_id=mapping.card_id,
                )
            )
            continue
        current = task_attempts[-1] if task_attempts else None
        if (
            current is not None
            and current.status == "running"
            and task_id in pool_plan.admitted_task_ids
        ):
            admission_decision = pool_plan.decision_for(task_id)
            if (
                admission_decision.attempt != current.attempt
                or admission_decision.lease_id != current.lease_id
            ):
                operations.append(
                    DispatchOperation(
                        task_id,
                        "blocked",
                        "admitted_attempt_identity_mismatch",
                        (
                            f"admitted_attempt:{admission_decision.attempt or 'missing'}",
                            f"admitted_lease:{admission_decision.lease_id or 'missing'}",
                            f"observed_attempt:{current.attempt}",
                            f"observed_lease:{current.lease_id}",
                        ),
                        card_id=mapping.card_id,
                        attempt_id=current.attempt_id,
                    )
                )
                continue
        if current is not None and task_id not in pool_plan.admitted_task_ids:
            reconciliation_decision = reconciliation_decisions.get(task_id)
            exact_reconciliation_authority = (
                reconciliation_decision is not None
                and reconciliation_decision.lease_id == current.lease_id
                and (
                    (
                        reconciliation_decision.action == "already_running"
                        and reconciliation_decision.attempt == current.attempt
                    )
                    or (
                        reconciliation_decision.action == "recover"
                        and (task_id, current.lease_id) in recovery_leases
                    )
                )
            )
            if not exact_reconciliation_authority:
                operations.append(
                    DispatchOperation(
                        task_id,
                        "noop",
                        "attempt_observed_without_reconcile_authority",
                        (),
                        card_id=mapping.card_id,
                        attempt_id=current.attempt_id,
                    )
                )
                continue
        if current is not None:
            if current.status == "running" and now - current.last_heartbeat_at > policy.heartbeat_timeout_seconds:
                operations.append(
                    DispatchOperation(
                        task_id,
                        "blocked",
                        "stale_attempt_requires_verified_stop",
                        (
                            f"heartbeat_timeout:{policy.heartbeat_timeout_seconds}",
                            "workboard_task_run_session_and_claim_readback_required",
                            "verified_worker_stop_required",
                        ),
                        card_id=mapping.card_id,
                        attempt_id=current.attempt_id,
                    )
                )
            elif current.status == "completed":
                if policy.require_proof_for_closeout and current.proof_status != "passed":
                    reason = "proof_missing" if current.proof_status in {"missing", "pending"} else "proof_failed"
                    operations.append(
                        DispatchOperation(
                            task_id,
                            "blocked",
                            reason,
                            (f"proof_status:{current.proof_status}",),
                            card_id=mapping.card_id,
                            attempt_id=current.attempt_id,
                        )
                    )
                else:
                    operations.append(
                        DispatchOperation(
                            task_id,
                            "blocked",
                            "admission_required_before_closeout",
                            ("manege_admit_worker_readback_required",),
                            card_id=mapping.card_id,
                            attempt_id=current.attempt_id,
                        )
                    )
            elif current.status in {"failed", "cancelled"}:
                decision = (
                    pool_plan.decision_for(task_id)
                    if task_id in pool_plan.admitted_task_ids
                    else None
                )
                expected_attempt = current.attempt + 1
                if (
                    decision is not None
                    and decision.attempt == expected_attempt
                    and decision.lease_id
                ):
                    operations.append(
                        DispatchOperation(
                            task_id,
                            "blocked",
                            "retry_requires_verified_stop",
                            (
                                "workboard_task_run_session_and_claim_readback_required",
                                "verified_worker_stop_required",
                            ),
                            card_id=mapping.card_id,
                            attempt_id=current.attempt_id,
                        )
                    )
                elif (
                    decision is not None
                    and decision.attempt is not None
                    and decision.attempt > current.attempt
                ):
                    operations.append(
                        DispatchOperation(
                            task_id,
                            "blocked",
                            "retry_identity_mismatch",
                            (
                                f"expected_attempt:{expected_attempt}",
                                f"admitted_attempt:{decision.attempt}",
                                f"admitted_lease:{decision.lease_id or 'missing'}",
                            ),
                            card_id=mapping.card_id,
                            attempt_id=current.attempt_id,
                        )
                    )
                else:
                    operations.append(
                        DispatchOperation(
                            task_id,
                            "noop",
                            "terminal_attempt",
                            (f"attempt_status:{current.status}",),
                            card_id=mapping.card_id,
                            attempt_id=current.attempt_id,
                        )
                    )
            elif task_id not in pool_plan.admitted_task_ids:
                operations.append(
                    DispatchOperation(task_id, "noop", "attempt_observed_not_admitted", (), card_id=mapping.card_id, attempt_id=current.attempt_id)
                )
            else:
                operations.append(
                    DispatchOperation(task_id, "reconcile", "attempt_running", (), card_id=mapping.card_id, attempt_id=current.attempt_id, idempotency_key=mapping.idempotency_key)
                )
            continue
        if task_id not in pool_plan.admitted_task_ids:
            continue
        decision = pool_plan.decision_for(task_id)
        attempt_number = decision.attempt
        if attempt_number is None or not decision.lease_id:
            operations.append(
                DispatchOperation(task_id, "blocked", "admission_identity_missing", (), card_id=mapping.card_id)
            )
            continue
        if dispatched >= policy.max_dispatch:
            operations.append(
                DispatchOperation(
                    task_id,
                    "blocked",
                    "dispatch_capacity",
                    (f"dispatches:{dispatched}/{policy.max_dispatch}",),
                    card_id=mapping.card_id,
                )
            )
            continue
        blockers: list[str] = []
        if not mapping.workspace or (policy.require_existing_workspace and mapping.workspace_owner != "speculoos"):
            blockers.append("existing_workspace_required")
        if not policy.allow_dispatch:
            blockers.append("policy_dispatch_denied")
        if blockers:
            operations.append(
                DispatchOperation(task_id, "blocked", "dispatch_gate", blockers, card_id=mapping.card_id, idempotency_key=mapping.idempotency_key)
            )
            continue
        dispatch_idempotency_key = mapping.idempotency_key
        if attempt_number > 1:
            dispatch_idempotency_key = canonical_payload_sha256(
                {
                    "interface_version": WORKBOARD_DISPATCH_INTERFACE_VERSION,
                    "base_idempotency_key": mapping.idempotency_key,
                    "task_id": task_id,
                    "attempt": attempt_number,
                    "lease_id": decision.lease_id,
                }
            )
        operations.append(
            DispatchOperation(
                task_id,
                "dispatch",
                "admitted_and_gated",
                (),
                card_id=mapping.card_id,
                idempotency_key=dispatch_idempotency_key,
                payload={
                    "task_id": task_id,
                    "card_id": mapping.card_id,
                    "workspace": mapping.workspace,
                    "attempt": attempt_number,
                    "lease_id": decision.lease_id,
                    "workspace_owner": mapping.workspace_owner,
                    "contract_sha256": mapping.contract_sha256,
                    "idempotency_key": dispatch_idempotency_key,
                },
            )
        )
        dispatched += 1

    operations = sorted(operations, key=lambda item: (item.task_id, item.attempt_id or "", item.action))
    canonical = [item.canonical_payload for item in operations]
    payload = {
        "interface_version": WORKBOARD_DISPATCH_INTERFACE_VERSION,
        "operations": canonical,
        "policy": policy.canonical_payload,
        "frontier_sha256": pool_plan.frontier_sha256,
        "dispatch_allowed": policy.allow_dispatch,
        "mutation_performed": False,
        "dispatch_performed": False,
    }
    return WorkboardDispatchPlan(
        operations=tuple(operations),
        policy=policy,
        frontier_sha256=pool_plan.frontier_sha256,
        plan_sha256=canonical_payload_sha256(payload),
        dispatch_allowed=policy.allow_dispatch,
    )


def _directory_open_flags() -> int:
    required = ("O_DIRECTORY", "O_NOFOLLOW")
    if any(not hasattr(os, name) for name in required):
        raise PermissionError("Workboard dispatch requires no-follow directory descriptors")
    return (
        os.O_RDONLY
        | os.O_DIRECTORY
        | os.O_NOFOLLOW
        | getattr(os, "O_CLOEXEC", 0)
    )


def _duplicate_workspace_roots(
    workspace_root_fds: Iterable[int],
) -> tuple[_WorkspaceRoot, ...]:
    if isinstance(workspace_root_fds, (str, bytes)):
        raise PermissionError("Workboard dispatch workspace roots must be directory descriptors")
    roots: list[_WorkspaceRoot] = []
    identities: set[tuple[int, int]] = set()
    try:
        for value in workspace_root_fds:
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise PermissionError("Workboard dispatch workspace root descriptor is invalid")
            duplicate = os.dup(value)
            metadata = os.fstat(duplicate)
            if not stat.S_ISDIR(metadata.st_mode):
                os.close(duplicate)
                raise PermissionError("Workboard dispatch workspace root must be a directory")
            descriptor_path = f"/proc/self/fd/{duplicate}"
            try:
                root_path = os.readlink(descriptor_path)
                if root_path.endswith(" (deleted)"):
                    raise OSError("workspace root was deleted")
                root_path = _workspace_path(root_path)
            except (OSError, ValueError) as exc:
                os.close(duplicate)
                raise PermissionError(
                    "Workboard dispatch cannot resolve workspace root descriptor"
                ) from exc
            identity = (metadata.st_dev, metadata.st_ino)
            if identity in identities:
                os.close(duplicate)
                continue
            identities.add(identity)
            roots.append(
                _WorkspaceRoot(
                    root_path,
                    duplicate,
                    metadata.st_dev,
                    metadata.st_ino,
                    metadata.st_uid,
                )
            )
    except Exception:
        for root in roots:
            os.close(root.directory_fd)
        raise
    return tuple(sorted(roots, key=lambda item: item.path))


def _open_dispatch_workspace(
    operation: DispatchOperation,
    *,
    workspace_roots: tuple[_WorkspaceRoot, ...],
) -> VerifiedWorkspace:
    payload = operation.payload if isinstance(operation.payload, Mapping) else {}
    try:
        workspace = _workspace_path(payload.get("workspace"))
    except ValueError as exc:
        raise PermissionError(
            f"Workboard dispatch workspace is invalid for {operation.task_id}"
        ) from exc
    if _text(payload.get("workspace_owner")) != "speculoos":
        raise PermissionError(
            f"Workboard dispatch workspace owner is unauthorized for {operation.task_id}"
        )
    matching_roots = tuple(
        root
        for root in workspace_roots
        if os.path.commonpath((root.path, workspace)) == root.path
    )
    if not matching_roots:
        raise PermissionError(
            f"Workboard dispatch workspace is outside every authorized root for {operation.task_id}"
        )
    last_error: Exception | None = None
    for root in sorted(matching_roots, key=lambda item: len(item.path), reverse=True):
        current_fd = os.dup(root.directory_fd)
        try:
            relative = os.path.relpath(workspace, root.path)
            if relative != ".":
                for component in relative.split("/"):
                    next_fd = os.open(
                        component,
                        _directory_open_flags(),
                        dir_fd=current_fd,
                    )
                    os.close(current_fd)
                    current_fd = next_fd
            metadata = os.fstat(current_fd)
            if not stat.S_ISDIR(metadata.st_mode) or metadata.st_uid != root.owner_uid:
                raise PermissionError("workspace identity or ownership is invalid")
            return VerifiedWorkspace(
                requested_path=workspace,
                descriptor_path=f"/proc/self/fd/{current_fd}",
                directory_fd=current_fd,
                device=metadata.st_dev,
                inode=metadata.st_ino,
                root_device=root.device,
                root_inode=root.inode,
            )
        except (OSError, PermissionError) as exc:
            last_error = exc
            try:
                os.close(current_fd)
            except OSError:
                pass
    raise PermissionError(
        f"Workboard dispatch workspace could not be opened without symlinks for {operation.task_id}"
    ) from last_error


def _trusted_git_executable() -> str:
    """Use a root-owned Git binary reached only through trusted directories."""

    for candidate in ("/usr/bin/git", "/bin/git"):
        try:
            executable = os.path.realpath(candidate, strict=True)
            metadata = os.stat(executable)
            if (
                not stat.S_ISREG(metadata.st_mode)
                or metadata.st_uid != 0
                or metadata.st_mode & 0o022
                or not metadata.st_mode & 0o111
            ):
                continue
            directory = os.path.dirname(executable)
            while True:
                parent = os.stat(directory)
                if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != 0 or parent.st_mode & 0o022:
                    break
                if directory == "/":
                    return executable
                directory = os.path.dirname(directory)
        except (OSError, ValueError):
            continue
    raise PermissionError("Workboard dispatch requires a trusted system Git executable")


def _workspace_git_head(workspace: VerifiedWorkspace) -> str:
    """Read HEAD through the held directory descriptor with Git overrides removed."""

    git_executable = _trusted_git_executable()
    environment = {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}
    try:
        result = subprocess.run(
            [git_executable, "rev-parse", "--verify", "HEAD"],
            cwd=workspace.descriptor_path,
            pass_fds=(workspace.directory_fd,),
            env=environment,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PermissionError("Workboard dispatch cannot verify live workspace HEAD") from exc
    head = result.stdout.strip()
    if result.returncode != 0 or not re.fullmatch(r"[0-9a-f]{40}", head):
        raise PermissionError("Workboard dispatch requires a valid live Git HEAD")
    try:
        top_level = subprocess.run(
            [git_executable, "rev-parse", "--show-toplevel"],
            cwd=workspace.descriptor_path,
            pass_fds=(workspace.directory_fd,),
            env=environment,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        top_stat = os.stat(top_level.stdout.strip()) if top_level.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PermissionError("Workboard dispatch cannot verify workspace Git root") from exc
    if top_stat is None or (top_stat.st_dev, top_stat.st_ino) != (workspace.device, workspace.inode):
        raise PermissionError("Workboard dispatch workspace must be the exact Git worktree root")
    return head


def apply_workboard_dispatch(
    plan: WorkboardDispatchPlan,
    *,
    writer: WorkboardDispatchWriter,
    policy_authority: object,
    workspace_root_fds: Iterable[int] = (),
    receipt_directory_fd: int | None = None,
    receipt_contexts: Mapping[str, DispatchReceiptContext] | None = None,
    confirm: bool = False,
) -> DispatchResult:
    """Apply dispatch/reconciliation only after explicit policy confirmation."""

    if confirm is not True:
        raise PermissionError("Workboard dispatch requires explicit confirmation")
    if _plan_digest(plan) != plan.plan_sha256:
        raise RuntimeError("Workboard dispatch plan integrity mismatch")
    policy_digest = _policy_digest(policy_authority)
    if not plan.dispatch_allowed and plan.dispatches:
        raise PermissionError("dispatch plan is policy-disabled")
    for operation in plan.operations:
        if operation.action not in {"dispatch", "reconcile"}:
            continue
        action = _operation_policy_action(operation)
        if not _policy_allows_operation(
            policy_authority,
            policy_digest=policy_digest,
            plan_sha256=plan.plan_sha256,
            operation=operation,
        ):
            authorization_digest = workboard_operation_authorization_digest(
                policy_digest, plan.plan_sha256, operation
            )
            raise PermissionError(
                "policy authority does not allow exact Workboard operation: "
                f"{action}:{operation.task_id}:{authorization_digest}"
            )
    if not isinstance(writer, WorkboardDispatchWriter):
        raise TypeError("writer must implement dispatch_card/reconcile_attempt")
    if plan.dispatches:
        dispatch_tasks = {operation.task_id for operation in plan.dispatches}
        if not plan.policy.require_existing_workspace:
            raise PermissionError("Workboard dispatch requires a verified existing Manège workspace")
        if (
            receipt_directory_fd is None
            or not isinstance(receipt_contexts, Mapping)
            or set(receipt_contexts) != dispatch_tasks
            or any(not isinstance(item, DispatchReceiptContext) for item in receipt_contexts.values())
        ):
            raise PermissionError("Workboard dispatch requires exact durable receipt contexts")
    dispatched: list[str] = []
    reconciled: list[str] = []
    mutation_performed = False
    dispatch_performed = False
    roots: tuple[_WorkspaceRoot, ...] = ()
    verified_workspaces: dict[str, VerifiedWorkspace] = {}
    receipt_fd: int | None = None
    launch_fds: list[int] = []
    stable_contexts: dict[str, DispatchReceiptContext] = {}
    apply_error: Exception | None = None
    apply_traceback = None
    try:
        if plan.dispatches:
            assert receipt_directory_fd is not None and receipt_contexts is not None
            receipt_fd = os.dup(receipt_directory_fd)
            for task_id, context in receipt_contexts.items():
                launch_fd = os.dup(context.launch_evidence_fd)
                launch_fds.append(launch_fd)
                stable_contexts[task_id] = DispatchReceiptContext(
                    context.project_id,
                    context.reservation_id,
                    launch_fd,
                )
        if plan.dispatches and plan.policy.require_existing_workspace:
            roots = _duplicate_workspace_roots(workspace_root_fds)
            for operation in plan.dispatches:
                verified_workspaces[operation.task_id] = _open_dispatch_workspace(
                    operation,
                    workspace_roots=roots,
                )
        for operation in plan.operations:
            if operation.action == "dispatch":
                workspace = verified_workspaces.get(operation.task_id)
                dispatch_payload = dict(operation.payload or {})
                if workspace is None or receipt_fd is None:
                    raise PermissionError("Workboard dispatch has no verified receipt workspace")
                receipt = persist_dispatch_intent(
                    directory_fd=receipt_fd,
                    plan_sha256=plan.plan_sha256,
                    policy_digest=policy_digest,
                    operation=operation.canonical_payload,
                    workspace=workspace.canonical_payload,
                    context=stable_contexts[operation.task_id],
                    actual_head_sha=_workspace_git_head(workspace),
                )
                dispatch_payload["workspace"] = workspace.descriptor_path
                dispatch_payload["workspace_identity"] = workspace.canonical_payload
                dispatch_payload["run_id"] = receipt.run_id
                dispatch_payload["intentRunId"] = receipt.run_id
                dispatch_payload["dispatch_receipt_sha256"] = receipt.sha256
                dispatch_payload["launch_evidence_sha256"] = receipt.payload["launch_sha256"]
                dispatch_payload["launch_head_sha"] = receipt.payload["launch_head_sha"]
                dispatch_payload["runtime_profile_sha256"] = receipt.payload["runtime_profile_sha256"]
                # Crossing into the writer is the external-mutation boundary.
                # If it raises, the remote write may still have completed (for
                # example, a timeout or response-decoding failure after submit),
                # so fail closed with indeterminate mutation evidence.
                mutation_performed = True
                dispatch_performed = True
                raw_attempt_id = writer.dispatch_card(
                    dispatch_payload,
                    workspace=workspace,
                )
                attempt_id = _safe_external_id(raw_attempt_id, field="writer attempt_id")
                dispatched.append(attempt_id)
                if workspace is not None:
                    metadata = os.fstat(workspace.directory_fd)
                    if (metadata.st_dev, metadata.st_ino) != (
                        workspace.device,
                        workspace.inode,
                    ):
                        raise RuntimeError("Workboard writer changed workspace identity")
            elif operation.action == "reconcile":
                if not operation.attempt_id:
                    raise RuntimeError("reconciliation operation has no attempt_id")
                # Reconciliation is also externally mutating; an exception after
                # invocation cannot prove that no write occurred.
                mutation_performed = True
                writer.reconcile_attempt(operation.attempt_id, operation.payload or {})
                reconciled.append(operation.attempt_id)
            elif operation.action in {"blocked", "noop"}:
                continue
            else:
                raise RuntimeError(
                    f"unsupported Workboard dispatch operation: {operation.action}"
                )
    except Exception as exc:
        apply_error = exc
        apply_traceback = exc.__traceback__
    finally:
        for launch_fd in launch_fds:
            try:
                os.close(launch_fd)
            except OSError:
                pass
        if receipt_fd is not None:
            try:
                os.close(receipt_fd)
            except OSError:
                pass
        for workspace in verified_workspaces.values():
            try:
                os.close(workspace.directory_fd)
            except OSError:
                pass
        for root in roots:
            try:
                os.close(root.directory_fd)
            except OSError:
                pass
    result = DispatchResult(
        tuple(dispatched),
        tuple(reconciled),
        mutation_performed,
        dispatch_performed,
        policy_digest,
        plan.plan_sha256,
    )
    if apply_error is not None:
        if mutation_performed:
            raise WorkboardDispatchPartialFailure(result) from apply_error
        raise apply_error.with_traceback(apply_traceback)
    return result


__all__ = [
    "DispatchOperation",
    "DispatchResult",
    "ObservedWorkboardAttempt",
    "WorkboardDispatchPartialFailure",
    "WORKBOARD_DISPATCH_ACTION",
    "WORKBOARD_RECONCILE_ACTION",
    "WORKBOARD_DISPATCH_INTERFACE_VERSION",
    "WorkboardCardMapping",
    "WorkboardDispatchPlan",
    "WorkboardDispatchPolicy",
    "WorkboardDispatchWriter",
    "VerifiedWorkspace",
    "apply_workboard_dispatch",
    "reconcile_workboard_dispatch",
    "WorkboardRunsReader",
    "plan_workboard_dispatch",
    "workboard_operation_authorization_digest",
]
