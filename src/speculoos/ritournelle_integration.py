"""Versioned branch/integration boundary for feature-lane contracts."""

from __future__ import annotations

from dataclasses import dataclass

INTEGRATION_INTERFACE_VERSION = "1"


@dataclass(frozen=True)
class IntegrationBinding:
    """Stable branch binding used by execution and later integration lanes."""

    base_branch: str
    head_branch: str


def binding_for_task(task_id: str, *, base_branch: str = "dev") -> IntegrationBinding:
    """Return the canonical feature-to-dev branch binding for one task."""

    normalized = task_id.strip()
    if not normalized:
        raise ValueError("task_id must be non-empty")
    if base_branch != "dev":
        raise ValueError("Ritournelle feature lanes integrate into dev")
    return IntegrationBinding(base_branch=base_branch, head_branch=f"speculoos/{normalized}")


__all__ = ["INTEGRATION_INTERFACE_VERSION", "IntegrationBinding", "binding_for_task"]
