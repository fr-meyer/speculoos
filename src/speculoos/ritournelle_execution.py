"""Versioned execution/lease seam for Ritournelle."""

from __future__ import annotations

from typing import Any

from .ritournelle_core import ReducerState
from .task_metadata import canonical_payload_sha256

EXECUTION_INTERFACE_VERSION = "1"


def propose_lease_transition(
    state: ReducerState,
    *,
    plan_sha256: str,
    owner: str,
    now: int,
    lease_ttl_seconds: int,
) -> dict[str, Any] | None:
    """Propose one lease acquire/release transition without writing state."""

    if state.selected_task is None:
        return None
    if state.lease is None and state.lease_released_task_id == state.selected_task.task_id:
        return None
    if state.lease is None:
        lease_binding = canonical_payload_sha256(
            {
                "plan_sha256": plan_sha256,
                "task_id": state.selected_task.task_id,
                "owner": owner,
                "transition_sequence": state.transition_count + 1,
            }
        )
        return {
            "event": "lease_acquired",
            "lease_id": lease_binding[:16],
            "owner": owner,
            "expires_at": now + lease_ttl_seconds,
            "task_id": state.selected_task.task_id,
        }
    if state.lease.owner == owner and state.lease.expires_at > now:
        return {
            "event": "lease_released",
            "lease_id": state.lease.lease_id,
            "owner": state.lease.owner,
            "reason": "step_complete",
        }
    return None


__all__ = ["EXECUTION_INTERFACE_VERSION", "propose_lease_transition"]
