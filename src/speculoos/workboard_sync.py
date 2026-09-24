"""Idempotent Workboard card-DAG planning with a guarded writer boundary.

Speculoos remains the source of truth. This module plans card creation/update
and reconciliation from exact task contracts; it never dispatches workers.
The optional writer boundary is intentionally abstract so a later adapter can
supply an approved Workboard client without changing the task contract.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Protocol, runtime_checkable

from .surface_registry import validate_surface_payload, verified_contract_payload_sha256
from .task_contracts import normalize_task_contract, validate_task_contract_claims
from .task_metadata import HEX_SHA256_RE, TASK_ID_RE, canonical_payload_sha256

WORKBOARD_SYNC_SCHEMA_VERSION = "0.1"
WORKBOARD_SYNC_ACTION = "workboard_card_sync"
_REPO_SLUG_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-")


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _safe_repo_slug(value: object) -> bool:
    text = _text(value)
    parts = text.split("/")
    return len(parts) == 2 and all(
        part and all(character in _REPO_SLUG_CHARS for character in part) for part in parts
    )


def _safe_external_id(value: object) -> bool:
    text = _text(value)
    return bool(
        text
        and len(text) <= 256
        and all(character.isalnum() or character in "._:-" for character in text)
    )


def _task_id(contract: Mapping[str, Any]) -> str:
    task_id = _text(contract.get("task_id") or contract.get("id"))
    if not TASK_ID_RE.fullmatch(task_id):
        raise ValueError("workboard sync task_id must be a safe id")
    return task_id


def _source_status(contract: Mapping[str, Any]) -> str:
    status = _text(contract.get("status")) or "planned"
    if not TASK_ID_RE.fullmatch(status):
        raise ValueError("workboard sync source status must be a safe id")
    return status


def _dependency_ids(contract: Mapping[str, Any]) -> tuple[str, ...]:
    normalized = normalize_task_contract(contract).payload
    dependencies = normalized.get("dependencies", [])
    if not isinstance(dependencies, list):
        raise ValueError("workboard sync dependencies must be a list")
    result: set[str] = set()
    for dependency in dependencies:
        if not isinstance(dependency, Mapping):
            raise ValueError("workboard sync dependencies must contain objects")
        dependency_id = _text(dependency.get("task_id"))
        if not TASK_ID_RE.fullmatch(dependency_id):
            raise ValueError("workboard sync dependency task_id must be a safe id")
        result.add(dependency_id)
    return tuple(sorted(result))


def idempotency_key(
    *, repo_slug: str, project_id: str, task_id: str, contract_sha256: str
) -> str:
    """Bind repository, project, task, and exact contract identity."""

    digest = canonical_payload_sha256(
        {
            "schema_version": WORKBOARD_SYNC_SCHEMA_VERSION,
            "repo_slug": repo_slug,
            "project_id": project_id,
            "task_id": task_id,
            "contract_sha256": contract_sha256,
        }
    )
    return f"workboard-sync-{digest}"


@dataclass(frozen=True)
class CardSpec:
    repo_slug: str
    project_id: str
    task_id: str
    contract_sha256: str
    idempotency_key: str
    parent_task_ids: tuple[str, ...]
    source_status: str

    @property
    def payload(self) -> dict[str, Any]:
        return {
            "repo_slug": self.repo_slug,
            "project_id": self.project_id,
            "task_id": self.task_id,
            "contract_sha256": self.contract_sha256,
            "idempotency_key": self.idempotency_key,
            "parent_task_ids": list(self.parent_task_ids),
            "source_status": self.source_status,
            "status_authority": "speculoos",
            "dispatch_allowed": False,
        }


@dataclass(frozen=True)
class ObservedCard:
    card_id: str
    idempotency_key: str
    parent_task_ids: tuple[str, ...]
    observed_status: str | None

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "ObservedCard":
        card_id = _text(value.get("card_id") or value.get("id"))
        key = _text(value.get("idempotency_key"))
        if not _safe_external_id(card_id):
            raise ValueError("observed Workboard card_id must be a safe replaceable id")
        if not key or len(key) > 512:
            raise ValueError("observed Workboard card idempotency_key is required")
        raw_parents = value.get("parent_task_ids", value.get("parents", []))
        if not isinstance(raw_parents, list):
            raise ValueError("observed Workboard parent_task_ids must be a list")
        parents = tuple(sorted({_text(item) for item in raw_parents if _text(item)}))
        if not all(TASK_ID_RE.fullmatch(parent) for parent in parents):
            raise ValueError("observed Workboard parent task ids must be safe ids")
        observed_status = _text(value.get("status")) or None
        if observed_status is not None and not TASK_ID_RE.fullmatch(observed_status):
            raise ValueError("observed Workboard status must be a safe id")
        return cls(card_id, key, parents, observed_status)


@dataclass(frozen=True)
class CardSyncOperation:
    action: str
    spec: CardSpec
    card_ids: tuple[str, ...]
    reason: str

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "spec": self.spec.payload,
            "card_ids": list(self.card_ids),
            "reason": self.reason,
        }


@dataclass(frozen=True)
class WorkboardSyncPlan:
    repo_slug: str
    project_id: str
    operations: tuple[CardSyncOperation, ...]
    unmanaged_card_ids: tuple[str, ...]
    duplicate_idempotency_keys: tuple[str, ...]
    mutation_performed: bool
    dispatch_allowed: bool
    plan_sha256: str

    @property
    def blocked(self) -> bool:
        return bool(self.duplicate_idempotency_keys)

    @property
    def creates(self) -> tuple[CardSyncOperation, ...]:
        return tuple(item for item in self.operations if item.action == "create")

    @property
    def updates(self) -> tuple[CardSyncOperation, ...]:
        return tuple(item for item in self.operations if item.action == "update")

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": WORKBOARD_SYNC_SCHEMA_VERSION,
            "repo_slug": self.repo_slug,
            "project_id": self.project_id,
            "operations": [item.canonical_payload for item in self.operations],
            "unmanaged_card_ids": list(self.unmanaged_card_ids),
            "duplicate_idempotency_keys": list(self.duplicate_idempotency_keys),
            "mutation_performed": self.mutation_performed,
            "dispatch_allowed": self.dispatch_allowed,
            "plan_sha256": self.plan_sha256,
        }


@dataclass(frozen=True)
class SyncResult:
    created_card_ids: tuple[str, ...]
    updated_card_ids: tuple[str, ...]
    mutation_performed: bool
    dispatch_performed: bool
    policy_digest: str
    plan_sha256: str
    indeterminate_operation: CardSyncOperation | None


class WorkboardSyncPartialFailure(RuntimeError):
    """The writer may have mutated Workboard before failing."""

    def __init__(self, result: SyncResult) -> None:
        self.result = result
        super().__init__("Workboard card sync failed after a possible external mutation")


@runtime_checkable
class WorkboardCardWriter(Protocol):
    """Minimal card-only writer; no dispatch method exists in this boundary."""

    def create_card(self, payload: Mapping[str, Any]) -> str:
        ...

    def update_card(self, card_id: str, payload: Mapping[str, Any]) -> None:
        ...


def _policy_digest(policy_authority: object) -> str:
    if isinstance(policy_authority, Mapping):
        digest = _text(policy_authority.get("policy_digest"))
    else:
        digest = _text(getattr(policy_authority, "policy_digest", None))
    if not HEX_SHA256_RE.fullmatch(digest):
        raise PermissionError("policy authority must expose a lowercase SHA-256 policy_digest")
    return digest


def card_sync_operation_authorization_digest(
    policy_digest: str, plan_sha256: str, operation: CardSyncOperation
) -> str:
    """Bind a card write to one exact operation in one exact plan."""

    if operation.action not in {"create", "update"}:
        raise ValueError("card sync operation is not mutating")
    if not HEX_SHA256_RE.fullmatch(policy_digest) or not HEX_SHA256_RE.fullmatch(plan_sha256):
        raise ValueError("card sync authorization requires lowercase SHA-256 digests")
    return canonical_payload_sha256(
        {
            "schema_version": WORKBOARD_SYNC_SCHEMA_VERSION,
            "action": WORKBOARD_SYNC_ACTION,
            "policy_digest": policy_digest,
            "plan_sha256": plan_sha256,
            "operation": operation.canonical_payload,
        }
    )


def _policy_allows_operation(
    authority: object, *, policy_digest: str, plan_sha256: str, operation: CardSyncOperation
) -> bool:
    authorization_digest = card_sync_operation_authorization_digest(
        policy_digest, plan_sha256, operation
    )
    allows = getattr(authority, "allows_operation", None)
    if callable(allows):
        return bool(
            allows(
                action=WORKBOARD_SYNC_ACTION,
                plan_sha256=plan_sha256,
                operation=operation.canonical_payload,
                authorization_digest=authorization_digest,
            )
        )
    if isinstance(authority, Mapping):
        actions = authority.get("allowed_actions", [])
        digests = authority.get("allowed_operation_digests", [])
        return (
            isinstance(actions, list)
            and WORKBOARD_SYNC_ACTION in actions
            and isinstance(digests, list)
            and authorization_digest in digests
        )
    return False


def _plan_digest(plan: WorkboardSyncPlan) -> str:
    return canonical_payload_sha256(
        {
            "schema_version": WORKBOARD_SYNC_SCHEMA_VERSION,
            "repo_slug": plan.repo_slug,
            "project_id": plan.project_id,
            "operations": [item.canonical_payload for item in plan.operations],
            "unmanaged_card_ids": list(plan.unmanaged_card_ids),
            "duplicate_idempotency_keys": list(plan.duplicate_idempotency_keys),
            "mutation_performed": plan.mutation_performed,
            "dispatch_allowed": plan.dispatch_allowed,
        }
    )


def plan_workboard_card_sync(
    *,
    repo_slug: str,
    project_id: str,
    contracts: Iterable[Mapping[str, Any]],
    observed_cards: Iterable[Mapping[str, Any]] = (),
) -> WorkboardSyncPlan:
    """Build a deterministic create/update/noop/duplicate plan without writes."""

    if not _safe_repo_slug(repo_slug):
        raise ValueError("repo_slug must be an owner/name slug")
    if not TASK_ID_RE.fullmatch(project_id):
        raise ValueError("project_id must be a safe id")
    specs: list[CardSpec] = []
    for contract in contracts:
        if not isinstance(contract, Mapping):
            raise ValueError("workboard sync contracts must be objects")
        errors = validate_task_contract_claims(contract)
        if errors:
            raise ValueError("; ".join(errors))
        task_id = _task_id(contract)
        digest = verified_contract_payload_sha256(contract)
        if not HEX_SHA256_RE.fullmatch(digest):
            raise ValueError(f"workboard sync contract digest is invalid for {task_id}")
        specs.append(
            CardSpec(
                repo_slug=repo_slug,
                project_id=project_id,
                task_id=task_id,
                contract_sha256=digest,
                idempotency_key=idempotency_key(
                    repo_slug=repo_slug,
                    project_id=project_id,
                    task_id=task_id,
                    contract_sha256=digest,
                ),
                parent_task_ids=_dependency_ids(contract),
                source_status=_source_status(contract),
            )
        )
    specs.sort(key=lambda item: item.task_id)
    if len({spec.task_id for spec in specs}) != len(specs):
        raise ValueError("workboard sync contracts must have unique task ids")

    task_ids = {spec.task_id for spec in specs}
    for spec in specs:
        missing = set(spec.parent_task_ids) - task_ids
        if missing:
            raise ValueError(
                f"workboard sync dependencies are missing from project: {spec.task_id}:{sorted(missing)}"
            )

    remaining = {spec.task_id: set(spec.parent_task_ids) for spec in specs}
    ordered_task_ids: list[str] = []
    while remaining:
        ready = sorted(task_id for task_id, parents in remaining.items() if not parents)
        if not ready:
            raise ValueError("workboard sync dependency graph contains a cycle")
        ordered_task_ids.extend(ready)
        for task_id in ready:
            del remaining[task_id]
        for parents in remaining.values():
            parents.difference_update(ready)
    task_order = {task_id: index for index, task_id in enumerate(ordered_task_ids)}
    specs.sort(key=lambda item: task_order[item.task_id])

    observed = tuple(ObservedCard.from_mapping(item) for item in observed_cards)
    card_ids = [card.card_id for card in observed]
    if len(set(card_ids)) != len(card_ids):
        raise ValueError("observed Workboard card ids must be unique")
    by_key: dict[str, list[ObservedCard]] = {}
    for card in observed:
        by_key.setdefault(card.idempotency_key, []).append(card)
    managed_keys = {spec.idempotency_key for spec in specs}
    if any(len(cards) > 1 and key not in managed_keys for key, cards in by_key.items()):
        raise ValueError("duplicate unmanaged Workboard idempotency keys block synchronization")

    operations: list[CardSyncOperation] = []
    matched_card_ids: set[str] = set()
    duplicate_keys: list[str] = []
    for spec in specs:
        matches = sorted(by_key.get(spec.idempotency_key, []), key=lambda item: item.card_id)
        if len(matches) > 1:
            duplicate_keys.append(spec.idempotency_key)
            operations.append(
                CardSyncOperation(
                    "duplicate",
                    spec,
                    tuple(item.card_id for item in matches),
                    "multiple Workboard cards share one idempotency key",
                )
            )
            matched_card_ids.update(item.card_id for item in matches)
            continue
        if not matches:
            operations.append(CardSyncOperation("create", spec, (), "missing card can be rebuilt"))
            continue
        match = matches[0]
        matched_card_ids.add(match.card_id)
        reasons: list[str] = []
        if match.parent_task_ids != spec.parent_task_ids:
            reasons.append("dependency parents differ")
        if match.observed_status != spec.source_status:
            reasons.append("status drift; Speculoos remains authoritative")
        action = "update" if reasons else "noop"
        operations.append(CardSyncOperation(action, spec, (match.card_id,), "; ".join(reasons) or "mapping is current"))

    unmanaged_card_ids = tuple(sorted(card.card_id for card in observed if card.card_id not in matched_card_ids))
    payload = {
        "schema_version": WORKBOARD_SYNC_SCHEMA_VERSION,
        "repo_slug": repo_slug,
        "project_id": project_id,
        "operations": [item.canonical_payload for item in operations],
        "unmanaged_card_ids": list(unmanaged_card_ids),
        "duplicate_idempotency_keys": sorted(duplicate_keys),
        "mutation_performed": False,
        "dispatch_allowed": False,
    }
    errors = validate_surface_payload(payload)
    if errors:
        raise ValueError("; ".join(errors))
    return WorkboardSyncPlan(
        repo_slug=repo_slug,
        project_id=project_id,
        operations=tuple(operations),
        unmanaged_card_ids=unmanaged_card_ids,
        duplicate_idempotency_keys=tuple(sorted(duplicate_keys)),
        mutation_performed=False,
        dispatch_allowed=False,
        plan_sha256=canonical_payload_sha256(payload),
    )


def apply_workboard_card_sync(
    plan: WorkboardSyncPlan,
    *,
    writer: WorkboardCardWriter,
    policy_authority: object,
    confirm: bool = False,
) -> SyncResult:
    """Apply only exact, policy-authorized card create/update operations."""

    if plan.dispatch_allowed:
        raise RuntimeError("Workboard card sync cannot dispatch workers")
    if plan.mutation_performed:
        raise RuntimeError("Workboard card sync plan must be no-write evidence")
    if confirm is not True:
        raise PermissionError("Workboard card sync requires explicit confirmation")
    if _plan_digest(plan) != plan.plan_sha256:
        raise RuntimeError("Workboard card sync plan integrity mismatch")
    policy_digest = _policy_digest(policy_authority)
    if plan.blocked or any(item.action == "duplicate" for item in plan.operations):
        raise RuntimeError("duplicate Workboard cards block synchronization")
    for operation in plan.operations:
        if operation.action not in {"create", "update", "noop"}:
            raise RuntimeError(f"unsupported sync operation: {operation.action}")
        if operation.action == "noop":
            continue
        if not _policy_allows_operation(
            policy_authority,
            policy_digest=policy_digest,
            plan_sha256=plan.plan_sha256,
            operation=operation,
        ):
            raise PermissionError(
                f"policy authority does not allow exact Workboard card sync operation: {operation.spec.task_id}"
            )
    if not isinstance(writer, WorkboardCardWriter):
        raise TypeError("writer must implement card-only create_card/update_card")
    created: list[str] = []
    updated: list[str] = []
    assigned_card_ids = set(plan.unmanaged_card_ids)
    assigned_card_ids.update(card_id for item in plan.operations for card_id in item.card_ids)
    mutation_performed = False
    current_operation: CardSyncOperation | None = None
    try:
        for operation in plan.operations:
            current_operation = operation
            if operation.action == "create":
                mutation_performed = True
                card_id = _text(writer.create_card(operation.spec.payload))
                if not _safe_external_id(card_id):
                    raise RuntimeError("Workboard writer returned an unsafe card id")
                if card_id in assigned_card_ids:
                    raise RuntimeError("Workboard writer returned a duplicate card id")
                assigned_card_ids.add(card_id)
                created.append(card_id)
            elif operation.action == "update":
                mutation_performed = True
                writer.update_card(operation.card_ids[0], operation.spec.payload)
                updated.append(operation.card_ids[0])
            elif operation.action == "noop":
                continue
            else:
                raise RuntimeError(f"unsupported sync operation: {operation.action}")
    except Exception as exc:
        if mutation_performed:
            result = SyncResult(
                tuple(created), tuple(updated), True, False, policy_digest, plan.plan_sha256,
                current_operation,
            )
            raise WorkboardSyncPartialFailure(result) from exc
        raise
    return SyncResult(
        tuple(created), tuple(updated), mutation_performed, False, policy_digest, plan.plan_sha256,
        None,
    )


__all__ = [
    "CardSpec",
    "CardSyncOperation",
    "ObservedCard",
    "SyncResult",
    "WORKBOARD_SYNC_ACTION",
    "WORKBOARD_SYNC_SCHEMA_VERSION",
    "WorkboardCardWriter",
    "WorkboardSyncPlan",
    "WorkboardSyncPartialFailure",
    "apply_workboard_card_sync",
    "card_sync_operation_authorization_digest",
    "idempotency_key",
    "plan_workboard_card_sync",
]
