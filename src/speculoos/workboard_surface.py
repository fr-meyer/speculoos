"""No-write Workboard surface mapping for Speculoos task contracts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from .surface_registry import (
    SurfaceBinding,
    SurfaceRegistry,
    build_surface_registry,
    stable_surface_key,
    validate_surface_payload,
    verified_contract_payload_sha256,
)
from .task_metadata import HEX_SHA256_RE, TASK_ID_RE, canonical_payload_sha256

WORKBOARD_SURFACE_NAME = "workboard"


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _task_id(contract: Mapping[str, Any]) -> str:
    task_id = _text(contract.get("task_id") or contract.get("id"))
    if not TASK_ID_RE.fullmatch(task_id):
        raise ValueError("workboard surface task_id must be a safe id")
    return task_id


def _status(contract: Mapping[str, Any]) -> str:
    status = _text(contract.get("status")) or "planned"
    if not TASK_ID_RE.fullmatch(status):
        raise ValueError("workboard surface source status must be a safe id")
    return status


def _replaceable_card_id(value: object) -> str | None:
    card_id = _text(value)
    if not card_id:
        return None
    if len(card_id) > 256 or not all(character.isalnum() or character in "._:-" for character in card_id):
        raise ValueError("workboard card id is not replaceable-safe")
    return card_id


@dataclass(frozen=True)
class SurfaceReconciliation:
    task_id: str
    action: str
    source_status: str
    observed_status: str | None
    reason: str

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "action": self.action,
            "source_status": self.source_status,
            "observed_status": self.observed_status,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class WorkboardSurfacePlan:
    project_id: str
    registry: SurfaceRegistry
    reconciliations: tuple[SurfaceReconciliation, ...]
    mutation_performed: bool
    authority: str
    plan_sha256: str

    @property
    def bindings(self) -> tuple[SurfaceBinding, ...]:
        return self.registry.bindings

    @property
    def mapped_task_ids(self) -> tuple[str, ...]:
        return tuple(binding.task_id for binding in self.bindings if binding.replaceable_id)

    @property
    def unmapped_task_ids(self) -> tuple[str, ...]:
        return tuple(binding.task_id for binding in self.bindings if not binding.replaceable_id)

    def as_dict(self) -> dict[str, Any]:
        return {
            "surface": "workboard",
            "project_id": self.project_id,
            "authority": self.authority,
            "mutation_performed": self.mutation_performed,
            "registry_sha256": self.registry.registry_sha256,
            "plan_sha256": self.plan_sha256,
            "bindings": [binding.canonical_payload for binding in self.bindings],
            "reconciliations": [item.canonical_payload for item in self.reconciliations],
        }


def plan_workboard_surface(
    *,
    project_id: str,
    contracts: Iterable[Mapping[str, Any]],
    existing_card_ids: Mapping[str, str] | None = None,
    observed_statuses: Mapping[str, str] | None = None,
) -> WorkboardSurfacePlan:
    """Build a no-write card mapping/reconciliation plan.

    `existing_card_ids` is an optional replaceable local observation keyed by
    task id or stable mapping key. It is never written back. The source
    contract status remains authoritative over any observed Workboard status.
    """

    if not TASK_ID_RE.fullmatch(project_id):
        raise ValueError("project_id must be a safe id")
    existing_card_ids = existing_card_ids or {}
    if observed_statuses is None:
        observed_statuses = {}
    if not isinstance(observed_statuses, Mapping):
        raise ValueError("observed Workboard statuses must be a task-to-status mapping")
    safe_observed_statuses: dict[str, str] = {}
    for task_id, value in observed_statuses.items():
        if not isinstance(task_id, str) or not TASK_ID_RE.fullmatch(task_id):
            raise ValueError("observed Workboard status task_id must be a safe id")
        if value is None:
            continue
        status = _text(value)
        if len(status) > 128 or not TASK_ID_RE.fullmatch(status):
            raise ValueError("observed Workboard status must be a safe id")
        safe_observed_statuses[task_id] = status
    parsed: list[tuple[str, str, str, str | None]] = []
    for contract in contracts:
        if not isinstance(contract, Mapping):
            raise ValueError("workboard surface contracts must be objects")
        task_id = _task_id(contract)
        digest = verified_contract_payload_sha256(contract)
        if not HEX_SHA256_RE.fullmatch(digest):
            raise ValueError(f"workboard surface contract digest is invalid for {task_id}")
        source_status = _status(contract)
        mapping_key = stable_surface_key(
            surface_name=WORKBOARD_SURFACE_NAME,
            project_id=project_id,
            task_id=task_id,
            contract_sha256=digest,
        )
        card_id = _replaceable_card_id(existing_card_ids.get(mapping_key) or existing_card_ids.get(task_id))
        parsed.append((task_id, digest, source_status, card_id))
    if len({item[0] for item in parsed}) != len(parsed):
        raise ValueError("workboard surface contracts must have unique task ids")
    card_ids = [item[3] for item in parsed if item[3] is not None]
    if len(set(card_ids)) != len(card_ids):
        raise ValueError("workboard surface card ids must be unique")

    bindings = tuple(
        SurfaceBinding(
            surface_name=WORKBOARD_SURFACE_NAME,
            project_id=project_id,
            task_id=task_id,
            contract_sha256=digest,
            stable_key=stable_surface_key(
                surface_name=WORKBOARD_SURFACE_NAME,
                project_id=project_id,
                task_id=task_id,
                contract_sha256=digest,
            ),
            replaceable_id=card_id,
            source_status=source_status,
        )
        for task_id, digest, source_status, card_id in sorted(parsed)
    )
    registry = build_surface_registry(
        surface_name=WORKBOARD_SURFACE_NAME,
        project_id=project_id,
        bindings=bindings,
    )
    reconciliations: list[SurfaceReconciliation] = []
    for binding in registry.bindings:
        observed = safe_observed_statuses.get(binding.task_id)
        if binding.replaceable_id is None:
            action, reason = "create_plan", "no local card identity is recorded"
        elif observed is None:
            action, reason = "status_unknown", "card identity exists but status was not observed"
        elif observed == binding.source_status:
            action, reason = "noop", "observed status agrees with Speculoos source"
        else:
            action, reason = "report_status_drift", "Speculoos source remains authoritative"
        reconciliations.append(
            SurfaceReconciliation(
                task_id=binding.task_id,
                action=action,
                source_status=binding.source_status,
                observed_status=observed,
                reason=reason,
            )
        )
    payload = {
        "surface": "workboard",
        "project_id": project_id,
        "authority": "speculoos",
        "mutation_performed": False,
        "registry_sha256": registry.registry_sha256,
        "reconciliations": [item.canonical_payload for item in reconciliations],
    }
    errors = validate_surface_payload(payload)
    if errors:
        raise ValueError("; ".join(errors))
    return WorkboardSurfacePlan(
        project_id=project_id,
        registry=registry,
        reconciliations=tuple(reconciliations),
        mutation_performed=False,
        authority="speculoos",
        plan_sha256=canonical_payload_sha256(payload),
    )


def status_workboard_surface(plan: WorkboardSurfacePlan) -> dict[str, Any]:
    """Return a read-only status report suitable for a CLI or UI surface."""

    return {
        "surface": "workboard",
        "project_id": plan.project_id,
        "authority": plan.authority,
        "mutation_performed": False,
        "registry_sha256": plan.registry.registry_sha256,
        "plan_sha256": plan.plan_sha256,
        "mapped_count": len(plan.mapped_task_ids),
        "unmapped_count": len(plan.unmapped_task_ids),
        "reconciliation_counts": {
            action: sum(1 for item in plan.reconciliations if item.action == action)
            for action in sorted({item.action for item in plan.reconciliations})
        },
    }


__all__ = [
    "SurfaceReconciliation",
    "WORKBOARD_SURFACE_NAME",
    "WorkboardSurfacePlan",
    "plan_workboard_surface",
    "status_workboard_surface",
]
