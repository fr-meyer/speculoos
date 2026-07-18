"""Repository branch-policy selection for task delivery intent."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .actors import load_actor_profiles, select_branch_policy
from .delivery_policy import collect_delivery_policy


def _text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def collect_repo_delivery_policy(
    repo: Path,
    task: dict[str, Any],
    *,
    extra_text: str = "",
    base_ref: str | None = None,
    head_ref: str | None = None,
) -> dict[str, Any]:
    actors, error = load_actor_profiles(repo)
    warnings: list[str] = []
    branch_policy = None
    if error:
        warnings.append(error)
    elif actors is not None:
        branch_policy = select_branch_policy(
            actors,
            base_ref=_text(base_ref) or _text(task.get("base_branch")) or _text(task.get("base")) or "dev",
            head_ref=_text(head_ref) or _text(task.get("branch")) or _text(task.get("working_branch")),
        )
    report = collect_delivery_policy(task=task, branch_policy=branch_policy, extra_text=extra_text)
    report["warnings"] = warnings + list(report["warnings"])
    return report
