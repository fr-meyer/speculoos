"""Dry-run merge planning."""

from __future__ import annotations

import re
from argparse import Namespace
from pathlib import Path
from typing import Any

from .actors import ACTORS_FILE, load_actor_profiles, select_branch_policy
from .auto_merge_policy import auto_merge_report
from .branch_cleanup_policy import branch_cleanup_report
from .closeout_contract import collect_post_merge_contract
from .delivery_merge_plan import collect_merge_delivery_policy
from .github_pr_state import collect_github_pr_state
from .promotion_identity import promotion_identity
from .reporting import emit_report
from .review_evidence import collect_review_evidence
from .status import collect_status
from .validation import commit_identity, metadata_closeout_residue_gate

MERGE_ACTOR_ROLE = "merge_actor"
SHA_RE = re.compile(r"[0-9a-fA-F]{40}")
REQUIRED_REVIEWER_NAMES = {"mergeguez_review", "pullfrog_review"}


def _check(name: str, status: str, detail: str = "") -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _pr_number(value: object) -> tuple[str | None, str | None]:
    if _blank(value):
        return None, "merge-plan needs --pr"
    text = str(value).strip().removeprefix("#")
    if not text.isdigit() or int(text) <= 0:
        return None, "invalid --pr: expected a positive integer"
    return text, None


def _head_sha(value: object) -> tuple[str | None, str | None]:
    if _blank(value):
        return None, "merge-plan needs --expected-head-sha"
    text = str(value).strip()
    if not SHA_RE.fullmatch(text):
        return None, "invalid --expected-head-sha: expected a 40-character hex commit SHA"
    return text.lower(), None


def _required_reviewers(evidence_sources: list[dict[str, Any]]) -> list[str]:
    reviewers: list[str] = []
    for source in evidence_sources:
        name = str(source.get("name", "")).strip()
        policy = str(source.get("policy", "")).strip().lower()
        if name in REQUIRED_REVIEWER_NAMES and policy == "required":
            reviewers.append(name)
    return reviewers


def _required_primary_reviewers(reviewer_groups: list[dict[str, Any]]) -> list[str]:
    reviewers: list[str] = []
    for group in reviewer_groups:
        if not group.get("required"):
            continue
        primary = group.get("primary", [])
        if not isinstance(primary, list):
            continue
        for reviewer in primary:
            name = str(reviewer).strip()
            if name in REQUIRED_REVIEWER_NAMES and name not in reviewers:
                reviewers.append(name)
    return reviewers


def _primary_reviewer_group_gate(reviewer_groups: list[dict[str, Any]]) -> tuple[list[str], list[dict[str, str]]]:
    blockers: list[str] = []
    checks: list[dict[str, str]] = []
    for group in reviewer_groups:
        if not group.get("required"):
            continue
        primary = group.get("primary", [])
        if not isinstance(primary, list) or not REQUIRED_REVIEWER_NAMES.intersection(primary):
            continue
        reviewer = "pullfrog_review" if "pullfrog_review" in primary else "mergeguez_review"
        group_name = str(group.get("name", "unknown"))
        primary_ready = group.get("primary_ready_sources", [])
        if isinstance(primary_ready, list) and reviewer in primary_ready:
            checks.append(_check(f"reviewer_group_primary:{group_name}", "passed", reviewer))
            continue
        member_statuses = group.get("member_statuses", {})
        if not isinstance(member_statuses, dict):
            member_statuses = {}
        review_status = str(member_statuses.get(reviewer, "missing")).strip().lower()
        detail = f"{reviewer}={review_status or 'missing'}"
        fallback_ready = group.get("fallback_ready_sources", [])
        if isinstance(fallback_ready, list) and fallback_ready:
            detail = f"{detail}; fallback_ready={','.join(str(item) for item in fallback_ready)}"
        blockers.append(
            f"required reviewer group {group_name} needs primary {reviewer} evidence before merge: {detail}"
        )
        checks.append(_check(f"reviewer_group_primary:{group_name}", "blocked", detail))
    return blockers, checks


def collect_merge_plan(args: Namespace) -> dict[str, Any]:
    status = collect_status(args.repo, args.base, args.repo_slug)
    repo = Path(status["repo"])
    facts = dict(status["facts"])
    warnings = list(status["warnings"])
    blockers = list(status["blockers"])
    checks: list[dict[str, str]] = []

    pr_number, pr_error = _pr_number(args.pr)
    expected_head_sha, sha_error = _head_sha(args.expected_head_sha)
    if pr_error:
        blockers.append(pr_error)
        checks.append(_check("pr_number", "blocked", pr_error))
    else:
        checks.append(_check("pr_number", "passed", f"PR #{pr_number}"))
    if sha_error:
        blockers.append(sha_error)
        checks.append(_check("expected_head_sha", "blocked", sha_error))
    else:
        checks.append(_check("expected_head_sha", "passed", expected_head_sha or ""))

    data, actors_error = load_actor_profiles(repo)
    if actors_error:
        blockers.append(actors_error)
        checks.append(_check("actor_profiles_file", "blocked", actors_error))
        data = {"defaults": {}, "profiles": {}}
    else:
        checks.append(_check("actor_profiles_file", "passed", ACTORS_FILE))

    defaults = data["defaults"]
    profiles = data["profiles"]
    actor_source = "argument" if not _blank(args.actor) else "defaults.merge_actor"
    actor_name = str(args.actor).strip() if not _blank(args.actor) else str(defaults.get(MERGE_ACTOR_ROLE, "")).strip()
    selected_profile: dict[str, Any] = {}

    if not actor_name:
        message = "merge-plan needs --actor or defaults.merge_actor"
        blockers.append(message)
        checks.append(_check("merge_actor_profile", "blocked", message))
    elif actor_name not in profiles:
        message = f"unknown merge actor profile: {actor_name}"
        blockers.append(message)
        checks.append(_check("merge_actor_profile", "blocked", message))
    else:
        profile = profiles[actor_name]
        selected_profile = profile if isinstance(profile, dict) else {}
        roles = selected_profile.get("roles", [])
        if MERGE_ACTOR_ROLE not in roles:
            message = f"profile {actor_name} does not support {MERGE_ACTOR_ROLE}"
            blockers.append(message)
            checks.append(_check("merge_actor_profile", "blocked", message))
        else:
            checks.append(_check("merge_actor_profile", "passed", actor_name))
            if selected_profile.get("credential_location") == "private_host_config":
                warnings.append("live execution requires private host config; no credential lookup was performed")

    expected_base = args.expected_base or args.base
    if str(expected_base).strip().lower() in {"main", "master"}:
        closeout_check, closeout_blockers = metadata_closeout_residue_gate(repo)
        checks.append(closeout_check)
        blockers.extend(closeout_blockers)
    live_state = collect_github_pr_state(args, pr_number, expected_head_sha, expected_base)
    blockers.extend(live_state["blockers"])
    warnings.extend(live_state["warnings"])
    checks.extend(live_state["checks"])
    policy_head_branch = (
        live_state["facts"].get("live_pr_head_branch")
        if isinstance(live_state.get("facts"), dict)
        else None
    ) or args.expected_head_branch or ""
    branch_policy = select_branch_policy(data, base_ref=expected_base, head_ref=str(policy_head_branch))
    if getattr(args, "release_pr", False):
        identity_checks, identity_blockers = promotion_identity(
            repo, args, expected_base, expected_head_sha, actor_name, branch_policy, live_state
        )
    else:
        identity_checks, identity_blockers = commit_identity(repo, str(expected_base))
    checks.extend(identity_checks)
    blockers.extend(identity_blockers)

    evidence = collect_review_evidence(
        repo,
        status_overrides=live_state["review_evidence_overrides"],
        expected_head_sha=expected_head_sha,
        self_review_artifacts=getattr(args, "self_review_artifact", None),
    )
    required_reviewers = _required_reviewers(evidence["sources"])
    required_primary_reviewers = _required_primary_reviewers(evidence.get("reviewer_groups", []))
    live_required_reviewers = list(dict.fromkeys(required_reviewers + required_primary_reviewers))
    if live_required_reviewers and not args.live_check:
        reviewers = ", ".join(live_required_reviewers)
        blockers.append(f"required reviewer evidence needs --live-check: {reviewers}")
        checks.append(_check("required_reviewer_live_check", "blocked", reviewers))
    elif live_required_reviewers:
        checks.append(_check("required_reviewer_live_check", "passed", ", ".join(live_required_reviewers)))
    primary_group_blockers, primary_group_checks = _primary_reviewer_group_gate(evidence.get("reviewer_groups", []))
    blockers.extend(primary_group_blockers)
    checks.extend(primary_group_checks)
    blockers.extend(evidence["blockers"])
    warnings.extend(evidence["warnings"])
    checks.extend(evidence["checks"])
    auto_merge = auto_merge_report(
        branch_policy=branch_policy,
        profiles=profiles,
        expected_base=expected_base,
        expected_head_sha=expected_head_sha,
        live_state=live_state,
        evidence=evidence,
    )
    branch_cleanup = branch_cleanup_report(
        branch_policy=branch_policy,
        profiles=profiles,
        expected_pr_number=pr_number,
        expected_base=expected_base,
        expected_head_branch=args.expected_head_branch,
        expected_head_sha=expected_head_sha,
        live_state=live_state,
    )
    delete_branch_after_merge = bool(
        getattr(args, "delete_branch", False)
        or auto_merge.get("delete_branch_after_merge")
        or branch_cleanup.get("enabled")
    )
    post_merge_contract = collect_post_merge_contract(
        repo=repo,
        task=getattr(args, "task", None),
        pr_number=pr_number,
        expected_base=expected_base,
        expected_head_branch=args.expected_head_branch or "",
        expected_head_sha=expected_head_sha,
        merge_actor=actor_name or "unknown",
        delete_branch_after_merge=delete_branch_after_merge,
    )
    blockers.extend(post_merge_contract["blockers"])
    warnings.extend(post_merge_contract["warnings"])
    checks.extend(post_merge_contract["checks"])

    delivery = collect_merge_delivery_policy(
        repo=repo,
        task=post_merge_contract.get("task") or getattr(args, "task", None),
        branch_policy=branch_policy,
        auto_merge=auto_merge,
        pr_number=pr_number,
        merge_method=args.merge_method,
    )
    blockers.extend(delivery["blockers"])
    warnings.extend(delivery["warnings"])
    checks.extend(delivery["checks"])

    facts.update(
        {
            "pr_number": pr_number or "unknown",
            "expected_base_branch": expected_base,
            "expected_head_branch": args.expected_head_branch or "not-supplied",
            "expected_head_sha": expected_head_sha or "unknown",
            "merge_actor": actor_name or "unknown",
            "merge_actor_source": actor_source,
            "branch_policy": str(branch_policy.get("name", "")) if branch_policy else "none",
            "branch_policy_pr_actor": str(branch_policy.get("pr_actor", "")) if branch_policy else "none",
            "branch_policy_review_actor": str(branch_policy.get("review_actor", "")) if branch_policy else "none",
            "branch_policy_merge_actor": str(branch_policy.get("merge_actor", "")) if branch_policy else "none",
            "merge_method": args.merge_method,
            "review_evidence": evidence["facts"]["review_evidence_status"],
            "review_evidence_required_count": evidence["facts"]["review_evidence_required_count"],
            "review_evidence_optional_count": evidence["facts"]["review_evidence_optional_count"],
            "reviewer_group_required_count": evidence["facts"].get("reviewer_group_required_count", "0"),
            "required_reviewers": ",".join(required_reviewers) if required_reviewers else "none",
            "required_primary_reviewers": ",".join(required_primary_reviewers)
            if required_primary_reviewers
            else "none",
            "required_reviewer_groups": ",".join(
                group["name"] for group in evidence.get("reviewer_groups", []) if group.get("required")
            )
            or "none",
            "auto_merge_enabled": "true" if auto_merge["enabled"] else "false",
            "auto_merge_eligible": "true" if auto_merge["eligible"] else "false",
            "auto_merge_status": str(auto_merge["status"]),
            "auto_merge_actor": str(auto_merge.get("actor") or "none"),
            "auto_merge_delete_branch": "true" if auto_merge.get("delete_branch") else "false",
            "auto_merge_delete_branch_after_merge": "true"
            if auto_merge.get("delete_branch_after_merge")
            else "false",
            "branch_cleanup_enabled": "true" if branch_cleanup["enabled"] else "false",
            "branch_cleanup_eligible": "true" if branch_cleanup["eligible"] else "false",
            "branch_cleanup_status": str(branch_cleanup["status"]),
            "branch_cleanup_target_branch": str(branch_cleanup.get("target_branch") or "none"),
            "post_merge_contract": str(post_merge_contract["status"]),
            "post_merge_contract_task": str(post_merge_contract["task"] or "none"),
            "post_merge_delete_branch_after_merge": "true" if delete_branch_after_merge else "false",
            "auth_setup": "not-performed",
            "dry_run": "true",
        }
    )
    facts.update(
        {
            key: value
            for key, value in evidence["facts"].items()
            if key.startswith("reviewer_group_")
        }
    )
    facts.update(live_state["facts"])
    facts.update(post_merge_contract["facts"])
    facts.update(delivery["facts"])

    continuation_actions = delivery["planned_actions"]
    planned_actions = [
        "read live PR state through the approved broker path",
        "verify PR number, base branch, head branch when supplied, and exact head SHA",
        "verify the original PR task post_merge_expected contract when task metadata is present",
        "verify normalized reviewer, checks, and local validation evidence",
        *continuation_actions,
    ]
    if not delivery["blockers"]:
        planned_actions.extend(
            [
                "after a completed approved merge write, read post-merge PR state through the broker and verify merge commit plus branch deletion evidence",
                "optionally create a strict .speculoos-only metadata commit after local dev is exactly at the merge commit",
            ]
        )

    report = {
        "command": "merge-plan",
        "repo": status["repo"],
        "repo_slug": args.repo_slug,
        "status": "blocked" if blockers else "ok",
        "facts": facts,
        "warnings": warnings,
        "blockers": blockers,
        "checks": checks
        + [
            _check("auth_boundary", "passed", "no credential setup or lookup performed"),
            _check("write_boundary", "passed", "no merge or metadata writes performed"),
            _check("dry_run_boundary", "passed", "no writes performed"),
        ],
        "actor_profile": {
            "name": actor_name or None,
            "details": selected_profile,
        },
        "review_evidence": evidence["sources"],
        "reviewer_groups": evidence.get("reviewer_groups", []),
        "auto_merge": auto_merge,
        "branch_cleanup": branch_cleanup,
        "post_merge_contract": post_merge_contract["contract"],
        "live_pr_state": live_state["state"],
        "planned_actions": planned_actions,
    }
    return report


def merge_plan_command(args: Namespace) -> int:
    report = collect_merge_plan(args)
    emit_report(report, args.json)
    return 1 if report["blockers"] else 0
