"""Merge-plan integration for structured task delivery policy."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .delivery_policy import STOP_AFTER_REVIEW_MODE, collect_delivery_policy
from .task_metadata import load_task_metadata


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def collect_merge_delivery_policy(
    *,
    repo: Path,
    task: object,
    branch_policy: dict[str, Any] | None,
    auto_merge: dict[str, Any],
    pr_number: str | None,
    merge_method: str,
) -> dict[str, Any]:
    metadata = load_task_metadata(repo, str(task) if task else None)
    report = collect_delivery_policy(task=metadata.payload, branch_policy=branch_policy)
    if metadata.errors:
        report["blockers"] = list(metadata.errors) + list(report["blockers"])
        report["checks"].insert(
            0,
            _check("task_delivery_policy_metadata", "blocked", "; ".join(metadata.errors)[:300]),
        )
    elif metadata.exists:
        report["checks"].insert(
            0,
            _check("task_delivery_policy_metadata", "passed", metadata.relative_path or "loaded"),
        )
    stops_merge = report["facts"]["delivery_policy_mode"] == STOP_AFTER_REVIEW_MODE
    if stops_merge:
        report["blockers"].append(
            "task delivery_policy stops after exact-head review; merge execution is not authorized"
        )
        report["checks"].append(
            _check("task_delivery_policy_merge_gate", "blocked", STOP_AFTER_REVIEW_MODE)
        )
    else:
        report["checks"].append(
            _check("task_delivery_policy_merge_gate", "passed", "merge may follow branch policy")
        )
    if auto_merge["enabled"] and (report["blockers"] or stops_merge):
        auto_merge["eligible"] = False
        auto_merge["status"] = "blocked"
        auto_merge["blockers"] = list(auto_merge["blockers"]) + [
            "task delivery policy blocks branch-policy auto-merge"
        ]
        auto_merge["checks"] = list(auto_merge["checks"]) + [
            _check("auto_merge_task_delivery_policy", "blocked", report["facts"]["delivery_policy_mode"])
        ]
    if stops_merge or report["blockers"]:
        actions = ["stop; task delivery policy or metadata blocks merge execution"]
    elif auto_merge["eligible"]:
        actions = [
            "continue through the policy-gated integration merge",
            "perform configured cleanup only after exact post-merge readback",
        ]
    elif auto_merge["enabled"]:
        actions = ["wait for every exact-head auto-merge gate; no extra manual merge approval is implied"]
    else:
        actions = [
            f"stop at the explicit merge approval gate for PR #{pr_number or 'unknown'} and its exact head SHA",
            "resolve private actor credentials only after that approval",
            f"execute the GitHub merge API with method {merge_method} in a future write command",
        ]
    report["planned_actions"] = actions
    report["status"] = "blocked" if report["blockers"] else "ok"
    return report
