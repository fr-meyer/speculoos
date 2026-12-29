"""One local Reprise attempt. No publication, reviewer or merge capabilities."""

from __future__ import annotations

import re
from collections.abc import Callable
from copy import deepcopy
from pathlib import Path
from typing import Any

from .artifacts import validate_artifact
from .lane_execution import LaneError, _git, _in_scope, execute_lane
from .reprise import _finding_selected_for_reprise
from .task_contracts import _canonical_repo_path
from .task_metadata import (
    GIT_OID_RE,
    HEX_SHA256_RE,
    canonical_payload_sha256,
    validate_task_contract,
)


def _scope(
    contract: dict[str, Any], epingles: dict[str, Any], decisions: dict[str, str],
) -> dict[str, tuple[str, ...]]:
    if (
        validate_task_contract(contract) or validate_artifact(epingles, "epingles")["blockers"]
        or epingles["task_id"] != contract["id"] or epingles["status"] != "reviewed"
    ):
        raise LaneError("Reprise requires reviewed findings for the exact task")
    selected = {item["id"]: item for item in epingles["findings"] if _finding_selected_for_reprise(item)}
    if not selected or set(decisions) != set(selected):
        raise LaneError("each selected finding needs exactly one disposition")
    allowed = tuple(contract["scope"]["allowed_paths"])
    repairs = {}
    for key, finding in selected.items():
        paths = finding.get("affected_paths")
        if (
            not isinstance(paths, list) or not paths
            or finding["status"] not in {"open", "selected", "selected-for-fix", "still-failing"}
            or finding.get("selected_for_reprise") is False
        ):
            raise LaneError("selected finding must be actionable and path-bound")
        affected = tuple(_canonical_repo_path(path) for path in paths)
        intersection = tuple(sorted(
            {path for path in affected if _in_scope(path, allowed)}
            | {path for path in allowed if _in_scope(path, affected)}
        ))
        decision = decisions[key]
        if decision == "fix" and intersection:
            repairs[key] = intersection
        elif (
            (decision == "out_of_scope" and not intersection)
            or (decision == "dispositioned" and finding.get("evidence_refs"))
        ):
            continue
        else:
            raise LaneError("finding disposition lacks scope or evidence")
    if not repairs:
        raise LaneError("no in-scope fixes selected for execution")
    return repairs


def execute_reprise(
    repo: Path, contract: dict[str, Any], *,
    read_verified_review: Callable[[], dict[str, Any]],
    decisions: dict[str, str], fixer: str,
    workspace: Path, lease_id: str, expires_at: int,
    worker_argv: tuple[str, ...], authorize: Callable[[str, tuple[str, ...]], bool],
    policy_digest: str, executor_profile: str, model_profile: str,
    auto_commit: bool = False, timeout_seconds: int = 300,
    on_started: Callable[[str], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Apply an operator-approved fixer to an independently read, exact-head review.

    read_verified_review is supplied by the review owner. It must return a
    fresh snapshot binding the exact head, reviewer, reviewed Épingles and
    current budget counters. The supervisor owns approval of the fixer argv,
    task reservations, actor identity, profile, expiry and resource budget.
    """
    if (
        not isinstance(policy_digest, str) or not HEX_SHA256_RE.fullmatch(policy_digest)
        or not callable(read_verified_review) or not callable(authorize)
    ):
        raise LaneError("Reprise requires policy approval and current review readers")
    task = deepcopy(contract)
    decisions = deepcopy(decisions)
    review = deepcopy(read_verified_review())
    if not isinstance(review, dict) or set(review) != {
        "reviewer", "head_sha", "epingles", "prior_fixes", "max_fixes"
    }:
        raise LaneError("missing verified Reprise review binding")
    head, reviewer = review["head_sha"], review["reviewer"]
    prior, limit = review["prior_fixes"], review["max_fixes"]
    if (
        type(prior) is not int or type(limit) is not int or not 0 <= prior < limit
        or not isinstance(head, str) or not GIT_OID_RE.fullmatch(head)
        or not all(isinstance(actor, str) and re.fullmatch(r"[A-Za-z0-9][\w.-]{0,127}(?:\[bot\])?", actor, re.ASCII)
                   for actor in (reviewer, fixer))
        or reviewer.casefold() == fixer.casefold()
        or not isinstance(review["epingles"], dict) or not isinstance(decisions, dict)
    ):
        raise LaneError("stale review, conflicting actors or exhausted Reprise budget")
    try:
        repairs = _scope(task, review["epingles"], decisions)
    except (TypeError, ValueError, KeyError) as error:
        raise LaneError("Reprise requires a valid, scoped Épingles selection") from error
    narrowed = tuple(sorted({path for paths in repairs.values() for path in paths}))
    review_digest = canonical_payload_sha256(review)
    attempt_digest = canonical_payload_sha256([review_digest, fixer, decisions])
    branch = task["branch"] + (f"-reprise-{prior}" if prior else "")

    def approval(action: str, paths: tuple[str, ...]) -> bool:
        if (
            canonical_payload_sha256(read_verified_review()) != review_digest
            or _git(repo, "rev-parse", "refs/heads/" + branch).strip() != head.encode()
            or not all(_in_scope(path, narrowed) for path in paths)
        ):
            return False
        if action in {"validate", "commit"} and not all(
            any(_in_scope(path, affected) for path in paths) for affected in repairs.values()
        ):
            return False
        return authorize(action, paths) is True

    # Attempt one belongs to the original feature worker. Each subsequent
    # counter can be spent at most once, even after an interrupted start.
    result = execute_lane(
        repo, task, workspace=workspace, lease_id=lease_id, attempt=prior + 2,
        expires_at=expires_at, worker_argv=worker_argv, authorize=approval,
        auto_commit=auto_commit, start_head=head, timeout_seconds=timeout_seconds,
        executor_profile=executor_profile, model_profile=model_profile,
        policy_digest=policy_digest, repair_paths=narrowed, repair_digest=attempt_digest,
        on_started=on_started, should_stop=should_stop,
    )
    return {
        **result, "reviewed_head_sha": head, "review_sha256": review_digest,
        "fix_attempt": prior + 1, "repair_sha256": attempt_digest,
        "findings": {key: "fixed-pending-verify" if key in repairs else decisions[key]
                     for key in sorted(decisions)},
        "fresh_review_required": True, "publication_authorized": False,
        "review_approved": False, "merge_authorized": False,
    }
