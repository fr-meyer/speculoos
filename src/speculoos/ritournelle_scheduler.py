"""Versioned scheduling seam for Ritournelle task selection."""

from __future__ import annotations

from typing import Any

SCHEDULER_INTERFACE_VERSION = "1"


def select_next_contract(
    contracts: list[Any],
    completed_task_ids: list[str],
    requested_task_id: str = "",
) -> dict[str, Any] | None:
    """Select the first immutable contract eligible for the current frontier.

    Contract ordering is intentionally preserved from the exact-head materialized
    plan. Dependency readiness is validated before materialization; this seam
    only applies completion and optional operator binding filters.
    """

    completed = set(completed_task_ids)
    for contract in contracts:
        if not isinstance(contract, dict):
            continue
        task_id = str(contract.get("task_id") or "").strip()
        if not task_id or task_id in completed:
            continue
        if requested_task_id and task_id != requested_task_id:
            continue
        return contract
    return None


__all__ = ["SCHEDULER_INTERFACE_VERSION", "select_next_contract"]
