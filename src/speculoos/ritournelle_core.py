"""Versioned state interfaces for the Ritournelle reducer.

This module intentionally contains no filesystem or Git orchestration. It is
the stable seam shared by scheduling, execution, integration, and supervision
lanes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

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
    """One reducer lease binding a caller-supplied coordination label to one task."""

    lease_id: str
    owner: str
    expires_at: int
    task_id: str


@dataclass
class ReducerState:
    """Replayed reducer state reconstructed from the append-only journal."""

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

    def fingerprint(self) -> str:
        payload: dict[str, Any] = {
            "plan_sha256": self.plan_sha256,
            "paused": self.paused,
            "cancelled": self.cancelled,
            "manual_gate": self.manual_gate,
            "completed_task_ids": self.completed_task_ids,
            "lease_released_task_id": self.lease_released_task_id,
            "transition_count": self.transition_count,
            "last_sequence": self.last_sequence,
            "stop_reason": self.stop_reason,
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


__all__ = [
    "CORE_INTERFACE_VERSION",
    "ActiveLease",
    "ReducerState",
    "SelectedTask",
]
