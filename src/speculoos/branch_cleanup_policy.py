"""Read-only branch cleanup policy reporting."""

from __future__ import annotations

from typing import Any

from .auto_merge_shared import auto_merge_config, check, release_like_base, stable_or_protected_ref


def _safe_text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _payload_repo(value: object) -> str:
    if isinstance(value, dict):
        return _safe_text(value.get("full_name") or value.get("repo") or value.get("name"))
    return _safe_text(value)


def _expected_actor_login(actor_name: str, profiles: dict[str, Any]) -> str:
    profile = profiles.get(actor_name)
    if not isinstance(profile, dict):
        return ""
    return _safe_text(profile.get("bot_login") or profile.get("expected_login"))


def _merged_by_login(payload: dict[str, Any]) -> str:
    merged_by = payload.get("merged_by")
    if isinstance(merged_by, dict):
        return _safe_text(merged_by.get("login"))
    return ""


def _branch_payload(payload: dict[str, Any], name: str) -> dict[str, Any]:
    branch = payload.get(name)
    return branch if isinstance(branch, dict) else {}


def branch_cleanup_report(
    *,
    branch_policy: dict[str, Any] | None,
    profiles: dict[str, Any],
    expected_pr_number: str | None,
    expected_base: str,
    expected_head_branch: str | None,
    expected_head_sha: str | None,
    live_state: dict[str, Any],
) -> dict[str, Any]:
    config, config_blockers = auto_merge_config(branch_policy)
    policy_name = str(branch_policy.get("name", "")) if branch_policy else "none"
    actor = str(config.get("actor", "")).strip()
    enabled = bool(config.get("delete_branch_after_merge"))
    blockers = list(config_blockers)
    checks: list[dict[str, str]] = []

    payload = live_state.get("state", {}) if isinstance(live_state.get("state"), dict) else {}
    base = _branch_payload(payload, "base")
    head = _branch_payload(payload, "head")
    live_head_branch = _safe_text(head.get("ref"))
    target_branch = _safe_text(expected_head_branch) or live_head_branch

    if not enabled:
        checks.append(check("branch_cleanup_enabled", "passed", "disabled by policy"))
        return {
            "policy": policy_name,
            "enabled": False,
            "eligible": False,
            "status": "blocked" if blockers else "disabled",
            "actor": actor,
            "target_branch": target_branch,
            "blockers": blockers or ["branch cleanup disabled by policy"],
            "checks": checks,
        }

    checks.append(check("branch_cleanup_enabled", "passed", "delete_branch_after_merge=true"))
    if not config.get("enabled"):
        blockers.append("branch cleanup requires auto_merge.enabled=true")
        checks.append(check("branch_cleanup_auto_merge_enabled", "blocked", "auto_merge disabled"))
    else:
        checks.append(check("branch_cleanup_auto_merge_enabled", "passed", "auto_merge enabled"))

    if release_like_base(expected_base):
        blockers.append(f"branch cleanup is hard-denied for target branch {expected_base}")
        checks.append(check("branch_cleanup_base_branch", "blocked", expected_base))
    else:
        checks.append(check("branch_cleanup_base_branch", "passed", expected_base))

    if live_state.get("status") not in {"ok", "blocked"} or not payload:
        blockers.append("branch cleanup needs post-merge live PR readback")
        checks.append(check("branch_cleanup_live_readback", "blocked", "missing"))
    else:
        checks.append(check("branch_cleanup_live_readback", "passed", "live PR state read"))

    number = _safe_text(payload.get("number"))
    if expected_pr_number and number != expected_pr_number:
        blockers.append(f"branch cleanup PR number mismatch: expected {expected_pr_number}, got {number or 'unknown'}")
        checks.append(check("branch_cleanup_pr_number", "blocked", number or "unknown"))
    elif expected_pr_number:
        checks.append(check("branch_cleanup_pr_number", "passed", f"PR #{number}"))

    live_base = _safe_text(base.get("ref"))
    if live_base and live_base != expected_base:
        blockers.append(f"branch cleanup base mismatch: expected {expected_base}, got {live_base}")
        checks.append(check("branch_cleanup_base_readback", "blocked", live_base))
    elif live_base:
        checks.append(check("branch_cleanup_base_readback", "passed", live_base))

    if not expected_head_branch:
        blockers.append("branch cleanup needs --expected-head-branch")
        checks.append(check("branch_cleanup_head_branch", "blocked", live_head_branch or "missing expected head"))
    elif live_head_branch != expected_head_branch:
        blockers.append(
            f"branch cleanup head branch mismatch: expected {expected_head_branch}, got {live_head_branch or 'unknown'}"
        )
        checks.append(check("branch_cleanup_head_branch", "blocked", live_head_branch or "unknown"))
    else:
        checks.append(check("branch_cleanup_head_branch", "passed", live_head_branch))

    live_head_sha = _safe_text(head.get("sha")).lower()
    expected_sha = _safe_text(expected_head_sha).lower()
    if not expected_sha:
        blockers.append("branch cleanup needs --expected-head-sha")
        checks.append(check("branch_cleanup_head_sha", "blocked", "missing"))
    elif live_head_sha != expected_sha:
        blockers.append(f"branch cleanup head SHA mismatch: expected {expected_sha}, got {live_head_sha or 'unknown'}")
        checks.append(check("branch_cleanup_head_sha", "blocked", live_head_sha or "unknown"))
    else:
        checks.append(check("branch_cleanup_head_sha", "passed", live_head_sha))

    if target_branch and stable_or_protected_ref(target_branch):
        blockers.append(f"branch cleanup is hard-denied for protected/stable head branch {target_branch}")
        checks.append(check("branch_cleanup_head_ref_safety", "blocked", target_branch))
    elif target_branch:
        checks.append(check("branch_cleanup_head_ref_safety", "passed", target_branch))
    else:
        blockers.append("branch cleanup needs a target head branch")
        checks.append(check("branch_cleanup_head_ref_safety", "blocked", "missing"))

    base_repo = _payload_repo(base.get("repo"))
    head_repo = _payload_repo(head.get("repo"))
    if not base_repo or not head_repo:
        blockers.append("branch cleanup needs same-repo head/base readback")
        checks.append(check("branch_cleanup_same_repo_head", "blocked", "missing repo readback"))
    elif base_repo != head_repo:
        blockers.append(f"branch cleanup is hard-denied for fork/cross-repo heads: {head_repo}")
        checks.append(check("branch_cleanup_same_repo_head", "blocked", head_repo))
    else:
        checks.append(check("branch_cleanup_same_repo_head", "passed", head_repo))

    if payload.get("state") != "closed" or payload.get("merged") is not True:
        blockers.append(f"branch cleanup needs merged PR readback, got state={payload.get('state')} merged={payload.get('merged')}")
        checks.append(check("branch_cleanup_merged", "blocked", f"state={payload.get('state')} merged={payload.get('merged')}"))
    else:
        checks.append(check("branch_cleanup_merged", "passed", "closed and merged"))

    expected_actor = _expected_actor_login(actor, profiles)
    merged_by = _merged_by_login(payload)
    if not expected_actor:
        blockers.append("branch cleanup needs configured expected merge actor login")
        checks.append(check("branch_cleanup_merge_actor", "blocked", actor or "missing actor"))
    elif merged_by != expected_actor:
        blockers.append(f"branch cleanup merge actor mismatch: expected {expected_actor}, got {merged_by or 'unknown'}")
        checks.append(check("branch_cleanup_merge_actor", "blocked", merged_by or "unknown"))
    else:
        checks.append(check("branch_cleanup_merge_actor", "passed", merged_by))

    eligible = not blockers
    return {
        "policy": policy_name,
        "enabled": True,
        "eligible": eligible,
        "status": "eligible" if eligible else "blocked",
        "actor": actor,
        "expected_actor_login": expected_actor or "unknown",
        "target_branch": target_branch,
        "blockers": blockers,
        "checks": checks,
    }
