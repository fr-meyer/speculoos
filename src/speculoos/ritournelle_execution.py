"""Versioned execution/lease seam for Ritournelle."""

from __future__ import annotations

from typing import Any

from .ritournelle_core import ReducerState
from .task_metadata import HEX_SHA256_RE, TASK_ID_RE, canonical_payload_sha256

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

    if not isinstance(plan_sha256, str) or not HEX_SHA256_RE.fullmatch(plan_sha256):
        raise ValueError("plan_sha256 must be a lowercase SHA-256 digest")
    if state.plan_sha256 != plan_sha256:
        raise ValueError("plan_sha256 must match the replayed reducer state")
    if not isinstance(owner, str) or not TASK_ID_RE.fullmatch(owner):
        raise ValueError("lease owner must be a safe non-empty coordination label")
    if isinstance(now, bool) or not isinstance(now, int) or now < 0:
        raise ValueError("now must be a non-negative integer")
    if (
        isinstance(lease_ttl_seconds, bool)
        or not isinstance(lease_ttl_seconds, int)
        or lease_ttl_seconds <= 0
    ):
        raise ValueError("lease_ttl_seconds must be a positive integer")
    if state.selected_task is None:
        return None
    if state.lease is not None and state.lease.task_id != state.selected_task.task_id:
        raise ValueError("active lease must match the selected task")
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
