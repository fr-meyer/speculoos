"""Stable pure state interfaces shared by Ritournelle execution lanes.

This module contains no filesystem, Git, provider, Workboard, or network
orchestration. It binds reducer state to the provider-neutral external action
reconciliation seam so a restart can be planned without repeating a write.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Iterable, Mapping

from .external_reconcile import (
    ExternalAction,
    ExternalJournalEvent,
    ReconciliationPlan,
    ReconciliationPolicy,
    RemoteObservation,
    ReplayCheckpoint,
    plan_reconciliation,
    replay_journal,
)
from .task_metadata import canonical_payload_sha256

CORE_INTERFACE_VERSION = "1"


@dataclass(frozen=True)
class SelectedTask:
    """One immutable task binding selected by the reducer."""

    task_id: str
    episode_id: str
    contract_sha256: str
    base_branch: str
    head_branch: str


@dataclass(frozen=True)
class ActiveLease:
    """One reducer lease binding an owner to one task."""

    lease_id: str
    owner: str
    expires_at: int
    task_id: str


@dataclass(frozen=True)
class ExternalActionState:
    """Compact latest external-action state retained in the reducer snapshot."""

    action_id: str
    idempotency_key: str
    kind: str
    status: str
    attempts: int = 0
    sequence: int = 0
    remote_id: str = ""

    @property
    def canonical_payload(self) -> dict[str, Any]:
        return {
            "action_id": self.action_id,
            "idempotency_key": self.idempotency_key,
            "kind": self.kind,
            "status": self.status,
            "attempts": self.attempts,
            "sequence": self.sequence,
            "remote_id": self.remote_id,
        }


@dataclass
class ReducerState:
    """Replayed reducer state with an immutable external-action resume view."""

    plan_sha256: str = ""
    paused: bool = False
    cancelled: bool = False
    manual_gate: str | None = None
    selected_task: SelectedTask | None = None
    completed_task_ids: list[str] = field(default_factory=list)
    lease_released_task_id: str | None = None
    lease: ActiveLease | None = None
    transition_count: int = 0
    last_sequence: int = 0
    stop_reason: str | None = None
    external_actions: tuple[ExternalActionState, ...] = ()
    external_last_sequence: int = 0
    external_journal_sha256: str = ""

    def fingerprint(self) -> str:
        payload: dict[str, Any] = {
            "plan_sha256": self.plan_sha256,
            "paused": self.paused,
            "cancelled": self.cancelled,
            "manual_gate": self.manual_gate,
            "completed_task_ids": list(self.completed_task_ids),
            "lease_released_task_id": self.lease_released_task_id,
            "transition_count": self.transition_count,
            "last_sequence": self.last_sequence,
            "stop_reason": self.stop_reason,
            "external_actions": [item.canonical_payload for item in self.external_actions],
            "external_last_sequence": self.external_last_sequence,
            "external_journal_sha256": self.external_journal_sha256,
        }
        if self.selected_task is not None:
            payload["selected_task"] = {
                "task_id": self.selected_task.task_id,
                "episode_id": self.selected_task.episode_id,
                "contract_sha256": self.selected_task.contract_sha256,
                "base_branch": self.selected_task.base_branch,
                "head_branch": self.selected_task.head_branch,
            }
        if self.lease is not None:
            payload["lease"] = {
                "lease_id": self.lease.lease_id,
                "owner": self.lease.owner,
                "expires_at": self.lease.expires_at,
                "task_id": self.lease.task_id,
            }
        return canonical_payload_sha256(payload)

    def with_external_checkpoint(self, checkpoint: ReplayCheckpoint) -> "ReducerState":
        """Return a copy whose external resume view is the supplied checkpoint."""

        actions = tuple(
            ExternalActionState(
                action_id=item.action_id,
                idempotency_key=item.idempotency_key,
                kind=item.kind or "unknown",
                status=item.outcome,
                attempts=item.attempts,
                sequence=item.sequence,
                remote_id=item.remote_id,
            )
            for item in checkpoint.actions
        )
        return replace(
            self,
            external_actions=actions,
            external_last_sequence=checkpoint.last_sequence,
            external_journal_sha256=checkpoint.journal_sha256,
        )


# A descriptive name for code that treats the reducer snapshot as a full core state.
RitournelleState = ReducerState


def replay_external_journal(
    events: Iterable[ExternalJournalEvent | Mapping[str, Any]],
) -> ReplayCheckpoint:
    """Replay the external journal through the stable core seam."""

    return replay_journal(events)


def apply_external_checkpoint(state: ReducerState, checkpoint: ReplayCheckpoint) -> ReducerState:
    """Purely project a replay checkpoint onto reducer state."""

    return state.with_external_checkpoint(checkpoint)


def plan_restart_reconciliation(
    state: ReducerState,
    actions: Iterable[ExternalAction | Mapping[str, Any]],
    *,
    journal_events: Iterable[ExternalJournalEvent | Mapping[str, Any]] = (),
    observations: Iterable[RemoteObservation | Mapping[str, Any]] = (),
    current_heads: Mapping[str, str] | None = None,
    policy: ReconciliationPolicy = ReconciliationPolicy(),
) -> ReconciliationPlan:
    """Build a no-write restart plan and verify journal identity against state.

    ``state`` is read-only input. The caller must explicitly persist any later
    reducer transition; this function never marks an action complete merely
    because a retry was proposed. First startup may omit persisted external
    identity. Once ``external_journal_sha256`` or ``external_last_sequence`` is
    present, the replayed journal must match both fields exactly.
    """

    plan = plan_reconciliation(
        actions,
        journal_events=journal_events,
        observations=observations,
        current_heads=current_heads,
        policy=policy,
    )
    persisted_sha = state.external_journal_sha256
    persisted_sequence = state.external_last_sequence
    if persisted_sha or persisted_sequence:
        checkpoint = plan.checkpoint
        if (
            persisted_sha != checkpoint.journal_sha256
            or persisted_sequence != checkpoint.last_sequence
        ):
            raise ValueError(
                "external reconciliation persisted journal identity does not match the replayed journal"
            )
    return plan


# Compatibility aliases for supervisor/execution lanes.
reconcile_restart = plan_restart_reconciliation
resume_external_state = apply_external_checkpoint


__all__ = [
    "CORE_INTERFACE_VERSION",
    "ActiveLease",
    "ExternalActionState",
    "ReducerState",
    "RitournelleState",
    "SelectedTask",
    "apply_external_checkpoint",
    "plan_restart_reconciliation",
    "reconcile_restart",
    "replay_external_journal",
    "resume_external_state",
]
