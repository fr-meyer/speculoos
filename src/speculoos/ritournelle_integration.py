"""Versioned branch/integration boundary for feature-lane contracts."""

from __future__ import annotations

from dataclasses import dataclass

from .task_metadata import TASK_ID_RE

INTEGRATION_INTERFACE_VERSION = "1"


@dataclass(frozen=True)
class IntegrationBinding:
    """Stable branch binding used by execution and later integration lanes."""

    base_branch: str
    head_branch: str


def binding_for_task(task_id: str, *, base_branch: str = "dev") -> IntegrationBinding:
    """Return the canonical feature-to-dev branch binding for one task."""

    if (
        not isinstance(task_id, str)
        or not TASK_ID_RE.fullmatch(task_id)
        or ".." in task_id
        or task_id.endswith(".")
        or task_id.lower().endswith(".lock")
    ):
        raise ValueError("task_id must be safe for a canonical feature branch")
    if base_branch != "dev":
        raise ValueError("Ritournelle feature lanes integrate into dev")
    return IntegrationBinding(base_branch=base_branch, head_branch=f"speculoos/{task_id}")


__all__ = ["INTEGRATION_INTERFACE_VERSION", "IntegrationBinding", "binding_for_task"]
