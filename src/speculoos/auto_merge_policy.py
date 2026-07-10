"""Read-only auto-merge policy reporting."""

from __future__ import annotations

from typing import Any

from .auto_merge_gates import actor_gate, evidence_gate, live_gate
from .auto_merge_native import native_review_gate
from .auto_merge_shared import (
    auto_merge_config,
    check,
    release_like_base,
)


def auto_merge_report(
    *,
    branch_policy: dict[str, Any] | None,
    profiles: dict[str, Any],
    expected_base: str,
    expected_head_sha: str | None,
    live_state: dict[str, Any],
    evidence: dict[str, Any],
) -> dict[str, Any]:
    config, blockers = auto_merge_config(branch_policy)
    policy_name = str(branch_policy.get("name", "")) if branch_policy else "none"
    actor = str(config.get("actor", "")).strip()
    checks: list[dict[str, str]] = []
    enabled = bool(config.get("enabled"))
    delete_branch_after_merge = bool(config.get("delete_branch_after_merge"))
    if not enabled:
        checks.append(check("auto_merge_enabled", "passed", "disabled by policy"))
        return {
            "policy": policy_name,
            "enabled": False,
            "eligible": False,
            "status": "blocked" if blockers else "disabled",
            "actor": actor,
            "delete_branch": delete_branch_after_merge,
            "delete_branch_after_merge": delete_branch_after_merge,
            "blockers": blockers or ["auto_merge disabled by policy"],
            "checks": checks,
        }

    checks.append(check("auto_merge_enabled", "passed", "enabled by branch policy"))
    if release_like_base(expected_base):
        blockers.append(f"auto_merge is hard-denied for target branch {expected_base}")
        checks.append(check("auto_merge_target_branch", "blocked", expected_base))
    else:
        checks.append(check("auto_merge_target_branch", "passed", expected_base))
    checks.append(
        check(
            "auto_merge_branch_deletion",
            "warning" if delete_branch_after_merge else "passed",
            "delete_branch_after_merge requested separately"
            if delete_branch_after_merge
            else "delete_branch_after_merge=false",
        )
    )

    _, actor_blockers, actor_checks = actor_gate(actor, profiles)
    live_blockers, live_checks = live_gate(live_state)
    evidence_blockers, evidence_checks = evidence_gate(evidence)
    review_actor = str((branch_policy or {}).get("review_actor", ""))
    review_profile = profiles.get(review_actor)
    native_blockers, native_checks = native_review_gate(
        live_state=live_state.get("state", {}) if isinstance(live_state.get("state"), dict) else {},
        expected_head_sha=expected_head_sha,
        actor_name=review_actor,
        actor_profile=review_profile if isinstance(review_profile, dict) else {},
    )
    blockers.extend(actor_blockers + live_blockers + evidence_blockers + native_blockers)
    checks.extend(actor_checks + live_checks + evidence_checks + native_checks)
    eligible = not blockers
    return {
        "policy": policy_name,
        "enabled": True,
        "eligible": eligible,
        "status": "eligible" if eligible else "blocked",
        "actor": actor,
        "delete_branch": delete_branch_after_merge,
        "delete_branch_after_merge": delete_branch_after_merge,
        "blockers": blockers,
        "checks": checks,
    }
